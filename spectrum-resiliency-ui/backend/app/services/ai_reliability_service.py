# ai-reliability-backend-v1
# hotfix-binds-v1: renamed reserved-word bind variables
# prompt-tuning-v1
# date-filter-v1: column comments + applied-everywhere date range filter
"""
AI Reliability service.

discover_table(...) now:
  - Pulls column comments from ALL_COL_COMMENTS so prompts include
    business context (column means).
  - Honors date_filter_column / date_filter_start / date_filter_end so
    the sample, null counts, distinct counts, and row count are all
    computed within the chosen date window.

build_prompt(...) now:
  - Renders column comments inline under each column listing.
  - When a date filter is set, injects a DATE RANGE DIRECTIVE telling
    Claude to apply BETWEEN ... AND ... to every test query.
"""
from __future__ import annotations

# SENTINEL: EH_SAVE_TO_DEV_V1
from app.auth_env import has_env_role as _eh_has_env_role  # noqa: F401
from app.config_loaders.save_target_loader import (
    load_save_target as _eh_load_save_target,
    build_dsn as _eh_build_save_dsn,
    SaveTargetConfigError as _EHSaveTargetError,
)
import oracledb as _eh_oracledb
import logging
import re
import threading
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

from ..database import get_connection as _db_get_connection
from . import oracle_metadata
from .sql_safety import SqlSafetyError, assert_not_sensitive, set_call_timeout, validate_identifier

import hashlib

log = logging.getLogger("cox_eh.ai_reliability")

# =============================================================================
# Connections (ai-rel-conn-v2)
#
# Two kinds of connection, always chosen explicitly (no monkey-patching):
#   * data_connection(env, connection) - the source/target data being tested
#     (pooled, from database.py). env=None means the request env.
#   * catalog_connection() - where scenarios / runs are stored: the
#     save-target DB from save_target.yml (own small pool). Falls back to the
#     request env's metadata connection when save_target.yml is absent.
# =============================================================================
DISCOVER_CALL_TIMEOUT_MS = 120_000


@contextmanager
def _bind_env(env: Optional[str]) -> Iterator[None]:
    """Bind ``env`` as the request env for nested helpers that only read
    the ContextVar (e.g. oracle_metadata.get_primary_keys)."""
    if not env:
        yield
        return
    from ..request_context import reset_request_env, set_request_env
    token = set_request_env(env)
    try:
        yield
    finally:
        reset_request_env(token)


@contextmanager
def data_connection(env: Optional[str], connection: Optional[str]) -> Iterator[Any]:
    with _db_get_connection(env=(env or None), connection=(connection or None)) as conn:
        yield conn


_SAVE_POOL_LOCK = threading.Lock()
_SAVE_POOLS: Dict[tuple, Any] = {}


def _save_target_pool(cfg: Dict[str, Any]):
    dsn = _eh_build_save_dsn(cfg)
    key = (dsn, cfg["username"], cfg["password"])
    with _SAVE_POOL_LOCK:
        pool = _SAVE_POOLS.get(key)
        if pool is None:
            pool = _eh_oracledb.create_pool(user=cfg["username"], password=cfg["password"],
                                            dsn=dsn, min=1, max=4, increment=1)
            _SAVE_POOLS[key] = pool
        return pool


@contextmanager
def save_target_connection(cfg: Optional[Dict[str, Any]] = None) -> Iterator[Any]:
    """Connection to the save-target DB. Commits on success, rolls back on
    error, always releases. Raises SaveTargetConfigError if unconfigured."""
    cfg = cfg or _eh_load_save_target()
    try:
        pool = _save_target_pool(cfg)
        conn = pool.acquire()
        release = lambda: pool.release(conn)               # noqa: E731
    except Exception as exc:                               # noqa: BLE001
        log.warning("save-target pool unavailable (%s); using a direct connection", exc)
        conn = _eh_oracledb.connect(user=cfg["username"], password=cfg["password"],
                                    dsn=_eh_build_save_dsn(cfg))
        release = conn.close
    try:
        yield conn
        try:
            conn.commit()
        except Exception:                                  # noqa: BLE001
            pass
    except Exception:
        try:
            conn.rollback()
        except Exception:                                  # noqa: BLE001
            pass
        raise
    finally:
        try:
            release()
        except Exception:                                  # noqa: BLE001
            pass


@contextmanager
def catalog_connection() -> Iterator[Any]:
    """Where INFA_AI_RELIABILITY_* tables live (see module notes)."""
    try:
        cfg = _eh_load_save_target()
    except _EHSaveTargetError:
        with _db_get_connection() as conn:
            yield conn
        return
    with save_target_connection(cfg) as conn:
        yield conn

# ---------- table / sequence DDL (auto-created on first save) ----------------
_TABLE_NAME = "INFA_AI_RELIABILITY_SCENARIOS"
_SEQ_NAME = "SEQ_INFA_AI_RELIABILITY"

_DDL_TABLE = f"""
CREATE TABLE {_TABLE_NAME} (
  ID                NUMBER(19) PRIMARY KEY,
  ENV               VARCHAR2(20)   NOT NULL,
  CONNECTION_NAME   VARCHAR2(100)  NOT NULL,
  SCHEMA_NAME       VARCHAR2(100)  NOT NULL,
  TABLE_NAME        VARCHAR2(200)  NOT NULL,
  SCENARIO_NAME     VARCHAR2(200)  NOT NULL,
  TEST_TYPE         VARCHAR2(50)   NOT NULL,
  COLUMNS_INVOLVED  VARCHAR2(1000),
  PURPOSE           VARCHAR2(2000),
  GENERATED_SQL     CLOB,
  EXPECTED_RESULT   VARCHAR2(500),
  SEVERITY          VARCHAR2(20),
  CONFIDENCE_SCORE  NUMBER(5,2),
  STATUS            VARCHAR2(20)   NOT NULL,
  CREATED_BY        VARCHAR2(200)  NOT NULL,
  CREATED_AT        TIMESTAMP DEFAULT SYSTIMESTAMP,
  UPDATED_AT        TIMESTAMP DEFAULT SYSTIMESTAMP
)
"""

_DDL_SEQ = f"CREATE SEQUENCE {_SEQ_NAME} START WITH 1 INCREMENT BY 1 NOCACHE"
_DDL_IDX = (
    f"CREATE INDEX IDX_INFA_AI_REL_LOOKUP "
    f"ON {_TABLE_NAME} (ENV, SCHEMA_NAME, TABLE_NAME)"
)


def _table_exists(cur, owner: str, name: str) -> bool:
    cur.execute(
        "SELECT COUNT(*) FROM ALL_TABLES WHERE OWNER = :o AND TABLE_NAME = :t",
        {"o": owner.upper(), "t": name.upper()},
    )
    return cur.fetchone()[0] > 0


def _seq_exists(cur, owner: str, name: str) -> bool:
    cur.execute(
        "SELECT COUNT(*) FROM ALL_SEQUENCES WHERE SEQUENCE_OWNER = :o AND SEQUENCE_NAME = :n",
        {"o": owner.upper(), "n": name.upper()},
    )
    return cur.fetchone()[0] > 0


def ensure_storage(conn=None) -> None:
    try:
        if conn is not None:
            with conn.cursor() as cur:
                _ensure_storage_cur(conn, cur)
            return
        with catalog_connection() as conn2, conn2.cursor() as cur:
            _ensure_storage_cur(conn2, cur)
    except Exception as exc:                                     # noqa: BLE001
        log.warning("ensure_storage failed (will retry on next call): %s", exc)


def _ensure_storage_cur(conn, cur) -> None:
    cur.execute("SELECT USER FROM DUAL")
    owner = cur.fetchone()[0]
    if not _table_exists(cur, owner, _TABLE_NAME):
        log.info("Creating %s.%s", owner, _TABLE_NAME)
        cur.execute(_DDL_TABLE)
        try:
            cur.execute(_DDL_IDX)
        except Exception:                                # noqa: BLE001
            pass
    if not _seq_exists(cur, owner, _SEQ_NAME):
        log.info("Creating sequence %s.%s", owner, _SEQ_NAME)
        cur.execute(_DDL_SEQ)
    conn.commit()


# =============================================================================
# Helpers
# =============================================================================
_SAFE_COL_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _sanitize_col(name: Optional[str]) -> Optional[str]:
    if not name:
        return None
    name = name.strip()
    return name.upper() if _SAFE_COL_RE.fullmatch(name) else None


def _sanitize_iso(d: Optional[str]) -> Optional[str]:
    if not d:
        return None
    d = d.strip()
    return d if _ISO_DATE_RE.fullmatch(d) else None


def _build_date_filter(date_filter_column: Optional[str],
                       date_filter_start: Optional[str],
                       date_filter_end: Optional[str]) -> Dict[str, Any]:
    """Return {clause, params, active} for the date-range filter."""
    col = _sanitize_col(date_filter_column)
    start = _sanitize_iso(date_filter_start)
    end = _sanitize_iso(date_filter_end)
    if not col or not start or not end:
        return {"clause": "", "params": {}, "active": False, "column": col,
                "start": start, "end": end}
    clause = (
        f' "{col}" >= TO_DATE(:dfstart, \'YYYY-MM-DD\') '
        f'AND "{col}" < TO_DATE(:dfend, \'YYYY-MM-DD\') + 1'
    )
    return {
        "clause": clause,
        "params": {"dfstart": start, "dfend": end},
        "active": True,
        "column": col,
        "start": start,
        "end": end,
    }


def _fetch_column_comments(schema: str, table: str,
                           connection: Optional[str],
                           env: Optional[str] = None) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        with data_connection(env, connection) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT COLUMN_NAME, COMMENTS FROM ALL_COL_COMMENTS "
                "WHERE OWNER = :o AND TABLE_NAME = :t AND COMMENTS IS NOT NULL",
                {"o": schema.upper(), "t": table.upper()},
            )
            for col, cmt in cur.fetchall():
                if cmt is None:
                    continue
                # cmt could be a CLOB
                if hasattr(cmt, "read"):
                    try:
                        cmt = cmt.read()
                    except Exception:                            # noqa: BLE001
                        cmt = ""
                cmt = (cmt or "").strip()
                if cmt:
                    out[col] = cmt
    except Exception as exc:                                     # noqa: BLE001
        log.warning("ALL_COL_COMMENTS read failed for %s.%s: %s",
                    schema, table, exc)
    return out


# =============================================================================
# 1. Discovery
# =============================================================================
def discover_table(env: Optional[str],
                   connection: Optional[str],
                   schema: str,
                   table: str,
                   sample_size: int = 100,
                   date_filter_column: Optional[str] = None,
                   date_filter_start: Optional[str] = None,
                   date_filter_end: Optional[str] = None,
                   compute_deep_stats: bool = True,
    # eh-ai-reliability-metadata-v1
    include_distinct: bool = False,
    numeric_cast_columns=None,) -> Dict[str, Any]:
    schema = validate_identifier(schema, "schema")
    table = validate_identifier(table, "table")
    assert_not_sensitive(schema, table)
    if date_filter_column:
        validate_identifier(date_filter_column, "date filter column")
    with _bind_env(env):
        return _discover_table(env, connection, schema, table, sample_size,
                               date_filter_column, date_filter_start, date_filter_end,
                               compute_deep_stats, include_distinct, numeric_cast_columns)


def _discover_table(env, connection, schema, table, sample_size,
                    date_filter_column, date_filter_start, date_filter_end,
                    compute_deep_stats, include_distinct, numeric_cast_columns) -> Dict[str, Any]:
    sample_size = max(1, min(int(sample_size or 100), 500))

    desc = oracle_metadata.describe_table(schema, table, connection=connection, env=env)
    cols: List[Dict[str, Any]] = desc.get("columns") or []
    col_names = [c["column_name"] for c in cols]
    column_comments = _fetch_column_comments(schema, table, connection, env)
    date_filter = _build_date_filter(date_filter_column, date_filter_start,
                                     date_filter_end)

    out: Dict[str, Any] = {
        "env": (env or "").upper() or None,
        "connection": (connection or "").upper() or None,
        "schema": schema,
        "table": table,
        "columns": cols,
        "column_comments": column_comments,
        "primary_keys": desc.get("primary_keys") or [],
        "row_count_approx": None,
        "sample": [],
        "null_counts": {},
        "distinct_counts_approx": {},
        "date_filter": {
            "column": date_filter["column"],
            "start": date_filter["start"],
            "end": date_filter["end"],
            "active": date_filter["active"],
        },
    }

    if not cols:
        return out

    fqn = f'"{schema}"."{table}"'
    where_filter = (" WHERE " + date_filter["clause"]) if date_filter["active"] else ""
    and_filter = (" AND " + date_filter["clause"]) if date_filter["active"] else ""
    filter_params = dict(date_filter["params"])

    # ----- row count -------------------------------------------------------
    if date_filter["active"]:
        # filtered count via COUNT(*) within the date window
        try:
            sql = f"SELECT COUNT(*) FROM {fqn}{where_filter}"
            with data_connection(env, connection) as conn, conn.cursor() as cur:
                cur.execute(sql, filter_params)
                row = cur.fetchone()
                out["row_count_approx"] = int(row[0]) if row else 0
        except Exception as exc:                                 # noqa: BLE001
            log.warning("filtered row_count failed for %s.%s: %s",
                        schema, table, exc)
    else:
        try:
            with data_connection(env, connection) as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT NUM_ROWS FROM ALL_TABLES WHERE OWNER = :o AND TABLE_NAME = :t",
                    {"o": schema, "t": table},
                )
                row = cur.fetchone()
                if row and row[0] is not None:
                    out["row_count_approx"] = int(row[0])
        except Exception as exc:                                 # noqa: BLE001
            log.warning("row_count_approx failed for %s.%s: %s",
                        schema, table, exc)

    # ----- sample data -----------------------------------------------------
    try:
        col_list = ", ".join(f'"{c}"' for c in col_names)
        if date_filter["active"]:
            sample_sql = (
                f"SELECT {col_list} FROM {fqn}{where_filter}"
                f" AND ROWNUM <= :n"
            )
        else:
            sample_sql = f"SELECT {col_list} FROM {fqn} WHERE ROWNUM <= :n"
        params = dict(filter_params)
        params["n"] = sample_size
        with data_connection(env, connection) as conn, conn.cursor() as cur:
            cur.execute(sample_sql, params)
            rows = cur.fetchall()
            sample: List[Dict[str, Any]] = []
            for r in rows:
                row_dict: Dict[str, Any] = {}
                for name, val in zip(col_names, r):
                    if val is None:
                        row_dict[name] = None
                    elif isinstance(val, (str, int, float, bool)):
                        row_dict[name] = val
                    else:
                        try:
                            row_dict[name] = str(val)
                        except Exception:                        # noqa: BLE001
                            row_dict[name] = "<unprintable>"
                sample.append(row_dict)
            out["sample"] = sample
    except Exception as exc:                                     # noqa: BLE001
        log.warning("sample fetch failed for %s.%s: %s", schema, table, exc)

    # ----- null counts -----------------------------------------------------
    try:
        sel_parts = [
            f'SUM(CASE WHEN "{c}" IS NULL THEN 1 ELSE 0 END) AS NULLS_{i}'
            for i, c in enumerate(col_names)
        ]
        if date_filter["active"]:
            sql = f"SELECT {', '.join(sel_parts)} FROM {fqn}{where_filter}"
        else:
            sql = f"SELECT {', '.join(sel_parts)} FROM {fqn}"
            rc = out["row_count_approx"]
            if rc and rc > 5_000_000:
                sql = sql + " SAMPLE(1)"
                out["null_counts_sampled_pct"] = 1
        with data_connection(env, connection) as conn, conn.cursor() as cur:
            set_call_timeout(conn, DISCOVER_CALL_TIMEOUT_MS)
            cur.execute(sql, filter_params)
            row = cur.fetchone()
            if row:
                out["null_counts"] = {
                    col_names[i]: int(v or 0) for i, v in enumerate(row)
                }
    except Exception as exc:                                     # noqa: BLE001
        log.warning("null_counts failed for %s.%s: %s", schema, table, exc)

    # ----- distinct counts (eh-ai-reliability-metadata-v1: opt-in) --------
    # Expensive on wide tables. Skipped unless include_distinct=True in request.
    if include_distinct:
        try:
            if date_filter["active"]:
                sample_clause = ""
            else:
                rc = out["row_count_approx"] or 0
                sample_clause = (" SAMPLE(1)" if rc > 5_000_000
                                 else (" SAMPLE(10)" if rc > 500_000 else ""))
            sel_parts = [
                f'APPROX_COUNT_DISTINCT("{c}") AS D_{i}'
                for i, c in enumerate(col_names)
            ]
            if date_filter["active"]:
                sql = f"SELECT {', '.join(sel_parts)} FROM {fqn}{where_filter}"
            else:
                sql = f"SELECT {', '.join(sel_parts)} FROM {fqn}{sample_clause}"
            with data_connection(env, connection) as conn, conn.cursor() as cur:
                cur.execute(sql, filter_params)
                row = cur.fetchone()
                if row:
                    out["distinct_counts_approx"] = {
                        col_names[i]: int(v or 0) for i, v in enumerate(row)
                    }
        except Exception as exc:                                     # noqa: BLE001
            log.warning("distinct_counts_approx failed for %s.%s: %s",
                        schema, table, exc)

    # ----- deep column stats: null/negative/zero counts + pct (eh-deepstats-v1)
    # Appended additively. Any failure here is swallowed so the existing
    # discover payload is always returned intact.
    if compute_deep_stats:
        try:
            def _eh_is_numeric_type(dt):
                dt = (dt or "").upper()
                return any(dt.startswith(p) for p in (
                    "NUMBER", "FLOAT", "INTEGER", "INT", "DECIMAL", "NUMERIC",
                    "BINARY_FLOAT", "BINARY_DOUBLE", "REAL", "SMALLINT", "DEC", "DOUBLE",
                ))
            _eh_col_types = {}
            for _eh_c in cols:
                _eh_cn = _eh_c.get("column_name")
                _eh_ct = (_eh_c.get("data_type") or _eh_c.get("dataType")
                          or _eh_c.get("type") or "")
                if _eh_cn:
                    _eh_col_types[_eh_cn] = _eh_ct
            _eh_sel = ["COUNT(*) AS TOTAL_CNT"]
            _eh_meta = []
            # eh-ai-reliability-metadata-v1: user-selected VARCHARs treated as numeric via safe cast
            _eh_cast_set = {str(c).strip().upper() for c in (numeric_cast_columns or [])} & set(col_names)
            for _eh_i, _eh_name in enumerate(col_names):
                _eh_sel.append(
                    f'SUM(CASE WHEN "{_eh_name}" IS NULL THEN 1 ELSE 0 END) AS NUL_{_eh_i}')
                _eh_meta.append((_eh_name, "null"))
                _eh_natively_numeric = _eh_is_numeric_type(_eh_col_types.get(_eh_name))
                _eh_cast_requested = _eh_name in _eh_cast_set
                if _eh_natively_numeric or _eh_cast_requested:
                    # For cast-requested cols, use TO_NUMBER(... DEFAULT NULL ON CONVERSION ERROR)
                    # (Oracle 12.2+). Non-numeric strings silently become NULL — they won't
                    # count toward negs or zeros.
                    if _eh_cast_requested and not _eh_natively_numeric:
                        _eh_expr = f'TO_NUMBER("{_eh_name}" DEFAULT NULL ON CONVERSION ERROR)'
                    else:
                        _eh_expr = f'"{_eh_name}"'
                    _eh_sel.append(
                        f'SUM(CASE WHEN {_eh_expr} < 0 THEN 1 ELSE 0 END) AS NEG_{_eh_i}')
                    _eh_meta.append((_eh_name, "negative"))
                    _eh_sel.append(
                        f'SUM(CASE WHEN {_eh_expr} = 0 THEN 1 ELSE 0 END) AS ZER_{_eh_i}')
                    _eh_meta.append((_eh_name, "zero"))
            if date_filter["active"]:
                _eh_stats_sql = f"SELECT {', '.join(_eh_sel)} FROM {fqn}{where_filter}"
            else:
                _eh_stats_sql = f"SELECT {', '.join(_eh_sel)} FROM {fqn}"
                rc = out["row_count_approx"]
                if rc and rc > 5_000_000:
                    # same sampling rule as null_counts so both agree
                    _eh_stats_sql += " SAMPLE(1)"
                    out["stats_sampled"] = True
            with data_connection(env, connection) as conn, conn.cursor() as cur:
                set_call_timeout(conn, DISCOVER_CALL_TIMEOUT_MS)
                cur.execute(_eh_stats_sql, filter_params)
                _eh_row = cur.fetchone()
            if _eh_row:
                _eh_vals = list(_eh_row)
                _eh_total = int(_eh_vals[0] or 0)
                _eh_av = {}
                for _eh_idx, (_eh_cn2, _eh_kind) in enumerate(_eh_meta, start=1):
                    _eh_av[(_eh_cn2, _eh_kind)] = int(_eh_vals[_eh_idx] or 0)
                def _eh_pct(n, d):
                    return round((n / d) * 100.0, 2) if d else 0.0
                _eh_stats = {}
                for _eh_name in col_names:
                    _eh_isnum = _eh_is_numeric_type(_eh_col_types.get(_eh_name))
                    _eh_nullc = _eh_av.get((_eh_name, "null"), 0)
                    # eh-ai-reliability-metadata-v1: include cast-requested cols
                    _eh_cast_requested_here = _eh_name in _eh_cast_set
                    _eh_entry = {
                        "data_type": _eh_col_types.get(_eh_name) or None,
                        "is_numeric": _eh_isnum,
                        "numeric_cast_applied": _eh_cast_requested_here and not _eh_isnum,
                        "total_rows": _eh_total,
                        "null_count": _eh_nullc,
                        "null_pct": _eh_pct(_eh_nullc, _eh_total),
                        "negative_count": None, "negative_pct": None,
                        "zero_count": None, "zero_pct": None,
                    }
                    if _eh_isnum or _eh_cast_requested_here:
                        _eh_negc = _eh_av.get((_eh_name, "negative"), 0)
                        _eh_zeroc = _eh_av.get((_eh_name, "zero"), 0)
                        _eh_entry["negative_count"] = _eh_negc
                        _eh_entry["negative_pct"] = _eh_pct(_eh_negc, _eh_total)
                        _eh_entry["zero_count"] = _eh_zeroc
                        _eh_entry["zero_pct"] = _eh_pct(_eh_zeroc, _eh_total)
                    _eh_stats[_eh_name] = _eh_entry
                out["column_stats"] = _eh_stats
        except Exception as exc:  # noqa: BLE001
            log.warning("deep column_stats failed for %s.%s: %s", schema, table, exc)
    return out


# =============================================================================
# 2. Prompt builder
# =============================================================================
def build_prompt(metadata: Dict[str, Any]) -> str:
    """glean-uniform-v2: the uniform, versioned Claude prompt (single source of
    truth in services/glean_prompt.py). The previous wording is kept as
    build_prompt_legacy for reference / rollback."""
    from . import glean_prompt
    return glean_prompt.render_prompt("table", {"metadata": metadata})


def build_prompt_legacy(metadata: Dict[str, Any]) -> str:
    """date-filter-v1: comments-aware prompt with date-range directive."""
    schema = metadata.get("schema") or ""
    table = metadata.get("table") or ""
    cols: List[Dict[str, Any]] = metadata.get("columns") or []
    pks: List[str] = metadata.get("primary_keys") or []
    rc = metadata.get("row_count_approx")
    nulls: Dict[str, int] = metadata.get("null_counts") or {}
    distincts: Dict[str, int] = metadata.get("distinct_counts_approx") or {}
    comments: Dict[str, str] = metadata.get("column_comments") or {}

    # Date filter -- either embedded in the metadata payload OR passed at
    # the top level by the frontend (we accept both).
    df = metadata.get("date_filter") or {}
    df_col = _sanitize_col(df.get("column") or metadata.get("date_filter_column"))
    df_start = _sanitize_iso(df.get("start") or metadata.get("date_filter_start"))
    df_end = _sanitize_iso(df.get("end") or metadata.get("date_filter_end"))
    df_active = bool(df_col and df_start and df_end)

    fqn = f"{schema}.{table}"
    pk_str = ", ".join(pks) if pks else "(none)"

    pk_cols = [c for c in cols if c.get("column_name") in pks]
    other_cols = [c for c in cols if c.get("column_name") not in pks]
    # When comments exist, show all columns (comments are the main value).
    # Without comments, cap at 30 to keep prompt compact.
    cap = 60 if comments else 30
    selected = (pk_cols + other_cols)[:cap]
    truncated = len(cols) > len(selected)

    def fmt_type(c):
        dt = c.get("data_type") or ""
        ln = c.get("data_length")
        prec = c.get("data_precision")
        scale = c.get("data_scale")
        if dt in ("VARCHAR2", "VARCHAR", "CHAR", "NVARCHAR2"):
            return f"{dt}({ln})" if ln else dt
        if dt == "NUMBER" and prec:
            return f"NUMBER({prec},{scale})" if scale else f"NUMBER({prec})"
        return dt

    lines: List[str] = []

    # ----- strict format at the top -----
    # eh-fences-v1: require a fenced code block. Without the fence the
    # viewer's markdown renderer applies italics to _word_ patterns and
    # silently strips underscores from identifiers like CUSTOMER_NAME_DIM.
    # Inside a code fence, markdown does not process the content, so
    # underscores survive intact. The frontend parser already accepts
    # fenced blocks (AIReliability.tsx parseScenarios step 3).
    lines.append("OUTPUT FORMAT (STRICT):")
    lines.append("  Return ONLY a JSON array, wrapped in a markdown code fence.")
    lines.append("  Open with three backticks followed by `json` on its own line.")
    lines.append("  Close with three backticks on its own line.")
    lines.append("  Nothing before the opening fence. Nothing after the closing fence.")
    lines.append("  No prose, no reasoning, no narration.")
    lines.append("")
    lines.append("EXAMPLE OF THE REQUIRED SHAPE:")
    lines.append("```json")
    lines.append("[")
    lines.append("  { ...scenario 1... },")
    lines.append("  { ...scenario 2... }")
    lines.append("]")
    lines.append("```")
    lines.append("")
    lines.append("WHY THE FENCE IS REQUIRED:")
    lines.append("  The viewer renders markdown. Without a fence, _NAME_ becomes italics")
    lines.append("  and the underscores disappear from rendered text -- corrupting column")
    lines.append("  names like CUSTOMER_NAME_DIM into CUSTOMERNAMEDIM and breaking the SQL.")
    lines.append("  A code fence prevents markdown processing inside it. Always use the fence.")
    lines.append("")

    # eh-classify-v1: identifier preservation. The viewer applies markdown
    # rendering and treats _word_ as italics, which silently drops the
    # underscores from CUSTOMER_NAME_DIM-style identifiers. Multiple
    # explicit instructions plus the warning block below mitigate this.
    lines.append("IDENTIFIER PRESERVATION (CRITICAL):")
    lines.append("  Table and column names in the COLUMNS section below contain underscores (_).")
    lines.append("  Every underscore is part of the name. Emit them EXACTLY as shown.")
    lines.append("  WRONG: CUSTOMERNAMEDIM, CUSTOMER NAME DIM, *CUSTOMER_NAME_DIM*")
    lines.append("  RIGHT: CUSTOMER_NAME_DIM")
    lines.append("  Do not apply bold (**...**), italic (*...*), or any markdown formatting")
    lines.append("  to identifiers. Do not omit, replace, or merge underscores in any field")
    lines.append("  ('name', 'columns', 'sql', 'purpose'). Identifier corruption is the #1")
    lines.append("  cause of test failure -- a single dropped underscore turns a valid SQL")
    lines.append("  into an ORA-00942 'table or view does not exist' error.")
    lines.append("")

    # ----- task -----
    lines.append("TASK: Generate 8 to 12 data reliability test scenarios for this Oracle table.")
    lines.append("")
    lines.append(f"TABLE: {fqn}")
    if rc is not None:
        lines.append(f"ROW COUNT (approx{' in date window' if df_active else ''}): {rc:,}")
    lines.append(f"PRIMARY KEY: {pk_str}")
    if metadata.get("null_counts_sampled_pct"):
        lines.append("NOTE: the nulls= figures below come from a 1% SAMPLE of the table "
                     "(multiply by ~100 for a full-table estimate).")
    lines.append("")

    # ----- date range directive -----
    if df_active:
        lines.append("DATE RANGE DIRECTIVE (MANDATORY):")
        lines.append(f"  Every SQL you generate MUST restrict its result set to the window")
        lines.append(f"  where {df_col} >= DATE '{df_start}' AND {df_col} < DATE '{df_end}' + 1")
        lines.append(f"  (the end date is inclusive: '+ 1' keeps rows timestamped later that day).")
        lines.append(f"  Append this filter to the WHERE clause of every test, including")
        lines.append(f"  aggregations and subqueries. For PK uniqueness and duplicate checks,")
        lines.append(f"  apply the filter inside the GROUP BY query. For volume checks, count")
        lines.append(f"  rows within this window only. Use TO_DATE() if necessary.")
        lines.append(f"  Example WHERE fragment: WHERE {df_col} >= DATE '{df_start}' AND {df_col} < DATE '{df_end}' + 1")
        lines.append("")

    # ----- column listing with comments -----
    lines.append("COLUMNS:")
    for c in selected:
        name = c.get("column_name") or ""
        nullable = "NULL" if c.get("nullable") else "NOT NULL"
        pk_tag = " (PK)" if name in pks else ""
        d = distincts.get(name)
        n = nulls.get(name)
        extras = []
        if d is not None:
            extras.append(f"distinct~={d}")
        if n is not None:
            extras.append(f"nulls={n}")
        extra_str = ("  [" + " ".join(extras) + "]") if extras else ""
        lines.append(f"  {name} {fmt_type(c)} {nullable}{pk_tag}{extra_str}")
        cmt = comments.get(name)
        if cmt:
            # Truncate very long comments to keep prompt within reason
            if len(cmt) > 240:
                cmt = cmt[:237] + "..."
            lines.append(f"    -- {cmt}")
    if truncated:
        lines.append(f"  ... ({len(cols) - len(selected)} more columns omitted)")
    lines.append("")

    # ----- guidance -----
    lines.append("GUIDANCE:")
    lines.append("  - PRIORITIZE column comments (lines starting with '--') for inferring")
    lines.append("    business rules. A comment like 'must be between 1 and 31' tells you")
    lines.append("    exactly what RANGE test to write.")
    lines.append("  - If a column has no comment, use its name and data_type plus the sample")
    lines.append("    data shape to infer reasonable tests.")
    lines.append("  - Mix tests across these categories:")
    lines.append("      NOT_NULL on required columns, UNIQUE on natural keys, PK uniqueness,")
    lines.append("      DOMAIN/RANGE checks, FRESHNESS for date cols, REGEX for patterned")
    lines.append("      strings, VOLUME bounds, CUSTOM relational/business rules.")
    # eh-semi-v1: prevent ORA-00933 by telling Claude not to emit terminators
    lines.append("  - SQL TERMINATORS: each `sql` field must be a SINGLE SELECT or WITH")
    lines.append("    statement with NO trailing terminator. Do NOT include a final ';'.")
    lines.append("    Do NOT include a SQL*Plus '/' on the last line. Oracle's driver")
    lines.append("    rejects ';' with ORA-00933 'SQL command not properly ended'.")
    lines.append("")

    # ----- shape -----
    lines.append("EACH SCENARIO IS AN OBJECT WITH KEYS:")
    lines.append('  "name" (string, snake_case)')
    lines.append('  "type" (NOT_NULL|UNIQUE|PK|DOMAIN|RANGE|REGEX|FRESHNESS|REFERENTIAL|VOLUME|CUSTOM)')
    lines.append('  "columns" (array of column names from above)')
    lines.append('  "purpose" (string, one sentence; reference the column comment when relevant)')
    lines.append(f'  "sql" (complete Oracle SELECT against {fqn} that returns failing rows or a count)')
    lines.append('  "expected_result" (e.g. "0 rows" or "count between 1000 and 10000")')
    lines.append('  "severity" (CRITICAL|WARNING|INFO)')
    lines.append('  "confidence" (number between 0.0 and 1.0)')
    lines.append("")

    # ----- example -----
    example_pk_col = pks[0] if pks else (selected[0]["column_name"] if selected else "ID")
    if df_active:
        ex_sql = (
            f'SELECT COUNT(*) AS FAIL_COUNT FROM {fqn} '
            f"WHERE {example_pk_col} IS NULL "
            f"AND {df_col} >= DATE '{df_start}' AND {df_col} < DATE '{df_end}' + 1"
        )
    else:
        ex_sql = f'SELECT COUNT(*) AS FAIL_COUNT FROM {fqn} WHERE {example_pk_col} IS NULL'
    lines.append("EXAMPLE OF A SINGLE SCENARIO OBJECT (just one element of the array):")
    lines.append(
        '{"name":"' + table.lower() + '_pk_not_null","type":"NOT_NULL","columns":["'
        + example_pk_col + '"],"purpose":"Primary key columns must always be populated.",'
        '"sql":"' + ex_sql + '","expected_result":"0 rows","severity":"CRITICAL","confidence":0.95}'
    )
    lines.append("")

    # ----- final enforcement (eh-fences-v1) -----
    lines.append("NOW OUTPUT THE FENCED JSON ARRAY.")
    lines.append("Open with three backticks + the language tag `json` on its own line.")
    lines.append("Close with three backticks on its own line.")
    lines.append("Nothing outside the fence -- no prose, no narration, no 'Here is'.")
    lines.append("The fence is what keeps your underscores intact. Do not omit it.")
    if df_active:
        lines.append("REMINDER: every SQL must include the DATE RANGE filter above.")

    return chr(10).join(lines)


# =============================================================================
# 3. Persistence (unchanged)
# =============================================================================
def _coerce_scenario(s: Dict[str, Any]) -> Dict[str, Any]:
    name = (s.get("name") or "").strip()
    test_type = (s.get("type") or "").strip().upper()
    if not name or not test_type:
        raise ValueError("scenario missing 'name' or 'type'")
    cols = s.get("columns") or []
    if isinstance(cols, str):
        cols = [c.strip() for c in cols.split(",") if c.strip()]
    severity = (s.get("severity") or "WARNING").strip().upper()
    # glean-uniform-v2: map the uniform 4-level scale onto the stored 3 levels
    severity = {"HIGH": "WARNING", "MEDIUM": "WARNING", "LOW": "INFO", "ERROR": "WARNING"}.get(severity, severity)
    if severity not in ("CRITICAL", "WARNING", "INFO"):
        severity = "WARNING"
    status = (s.get("status") or "PENDING").strip().upper()
    if status not in ("PENDING", "ACCEPTED", "REJECTED"):
        status = "PENDING"
    try:
        confidence = float(s.get("confidence") or 0.0)
    except Exception:                                            # noqa: BLE001
        confidence = 0.0
    return {
        "name": name[:200],
        "test_type": test_type[:50],
        "columns_involved": (",".join(cols))[:1000],
        "purpose": (s.get("purpose") or "")[:2000],
        "generated_sql": s.get("sql") or s.get("generated_sql") or "",
        "expected_result": (s.get("expected_result") or "")[:500],
        "severity": severity,
        "confidence_score": max(0.0, min(1.0, confidence)),
        "status": status,
    }


# eh-save-dedup-v1: upsert helpers ===========================================
_HASH_COLUMN_ENSURED = False


def _sql_hash(sql: Any) -> str:
    """Return SHA-256 hex digest of a normalized SQL string.

    Normalization: strip whitespace, drop trailing ';' or '/', collapse
    internal whitespace runs to a single space. Case is NOT lowered --
    Oracle string literals are case-sensitive so 'English' must hash
    differently from 'english'.
    """
    if not sql:
        return ""
    s = str(sql).strip()
    while s and s[-1] in (";", "/"):
        s = s[:-1].strip()
    s = " ".join(s.split())
    if not s:
        return ""
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _ensure_hash_column(cur) -> None:
    """One-shot per process: ensure SQL_HASH column exists on the scenarios
    table and backfill any NULL values from GENERATED_SQL. Idempotent and
    race-safe (re-checks column existence after a failed ALTER in case
    another worker added it first)."""
    global _HASH_COLUMN_ENSURED
    if _HASH_COLUMN_ENSURED:
        return
    cur.execute(
        "SELECT COUNT(*) FROM USER_TAB_COLUMNS "
        "WHERE TABLE_NAME = :t AND COLUMN_NAME = 'SQL_HASH'",
        {"t": _TABLE_NAME.upper()},
    )
    column_exists = cur.fetchone()[0] > 0
    if not column_exists:
        try:
            cur.execute(f"ALTER TABLE {_TABLE_NAME} ADD (SQL_HASH VARCHAR2(64))")
            log.info("added SQL_HASH column to %s", _TABLE_NAME)
        except Exception as e:
            # Another worker may have added it. Re-check.
            cur.execute(
                "SELECT COUNT(*) FROM USER_TAB_COLUMNS "
                "WHERE TABLE_NAME = :t AND COLUMN_NAME = 'SQL_HASH'",
                {"t": _TABLE_NAME.upper()},
            )
            if cur.fetchone()[0] == 0:
                log.error("could not add SQL_HASH column: %s", e)
                raise
    # Backfill any rows with NULL hash. Materialize CLOB during fetch so
    # subsequent cur.execute calls don't invalidate the LOB handle.
    cur.execute(f"SELECT COUNT(*) FROM {_TABLE_NAME} WHERE SQL_HASH IS NULL")
    null_count = cur.fetchone()[0]
    if null_count > 0:
        cur.execute(f"SELECT ID, GENERATED_SQL FROM {_TABLE_NAME} WHERE SQL_HASH IS NULL")
        rows_data = []
        for row in cur.fetchall():
            row_id, sql_clob = row
            sql_text = ""
            try:
                if sql_clob is not None:
                    if hasattr(sql_clob, "read"):
                        sql_text = sql_clob.read()
                    else:
                        sql_text = str(sql_clob)
            except Exception:
                sql_text = ""
            rows_data.append((row_id, sql_text))
        for row_id, sql_text in rows_data:
            h = _sql_hash(sql_text)
            if not h:
                continue
            try:
                cur.execute(
                    f"UPDATE {_TABLE_NAME} SET SQL_HASH = :h WHERE ID = :id",
                    {"h": h, "id": row_id},
                )
            except Exception as e:
                log.warning("backfill failed for ID %s: %s", row_id, e)
        log.info("backfilled SQL_HASH for %d rows", len(rows_data))
    _HASH_COLUMN_ENSURED = True
# end eh-save-dedup-v1 helpers ================================================


def _save_scenarios_impl(conn,
                         env: str,
                         connection: Optional[str],
                         schema: str,
                         table: str,
                         scenarios: List[Dict[str, Any]],
                         user_email: str) -> Dict[str, Any]:
    """Upsert scenarios on the given (save-target) connection.

    eh-save-dedup-v1: match by (ENV, SCHEMA, TABLE, SQL_HASH), then by name.
    ai-rel-save-status-v2: the STATUS chosen in "Save decisions" is always
    written; a status change alone counts as "updated". CONNECTION_NAME keeps
    the scenario's *source* connection (the save target is fixed by
    save_target.yml, so it never needs to be stored per row).
    """
    if not scenarios:
        return {"saved": 0, "ids": [], "statuses": []}

    ensure_storage(conn)
    cleaned = [_coerce_scenario(s) for s in scenarios]
    env_u = (env or "").upper()
    conn_u = (connection or "").upper()
    schema_u = (schema or "").upper()
    table_u = (table or "").upper()

    ids: List[int] = []
    statuses: List[str] = []  # "created" | "updated" | "unchanged"
    with conn.cursor() as cur:
        _ensure_hash_column(cur)
        for c in cleaned:
            sql_text = c["generated_sql"] or ""
            h = _sql_hash(sql_text)
            scenario_name = c["name"] or ""

            existing_id = None
            existing_name = None
            existing_status = None
            existing_conn = None
            matched_by_hash = False

            # First, try to match by SQL hash within the same (env, schema, table).
            if h:
                cur.execute(
                    f"SELECT ID, SCENARIO_NAME, STATUS, CONNECTION_NAME FROM {_TABLE_NAME} "
                    f"WHERE ENV = :env AND SCHEMA_NAME = :b_schema "
                    f"AND TABLE_NAME = :b_table AND SQL_HASH = :h "
                    f"FETCH FIRST 1 ROWS ONLY",
                    {"env": env_u, "b_schema": schema_u, "b_table": table_u, "h": h},
                )
                row = cur.fetchone()
                if row:
                    existing_id = int(row[0])
                    existing_name = (row[1] or "")
                    existing_status = (row[2] or "").upper()
                    existing_conn = (row[3] or "").upper()
                    matched_by_hash = True

            # Otherwise try to match by scenario name.
            if existing_id is None and scenario_name:
                cur.execute(
                    f"SELECT ID, SCENARIO_NAME, STATUS, CONNECTION_NAME FROM {_TABLE_NAME} "
                    f"WHERE ENV = :env AND SCHEMA_NAME = :b_schema "
                    f"AND TABLE_NAME = :b_table AND SCENARIO_NAME = :n "
                    f"FETCH FIRST 1 ROWS ONLY",
                    {"env": env_u, "b_schema": schema_u, "b_table": table_u, "n": scenario_name},
                )
                row = cur.fetchone()
                if row:
                    existing_id = int(row[0])
                    existing_name = (row[1] or "")
                    existing_status = (row[2] or "").upper()
                    existing_conn = (row[3] or "").upper()

            if existing_id is not None:
                # Match found. If hash AND name match, nothing changed.
                if (matched_by_hash and existing_name == scenario_name
                        and existing_status == c["status"]
                        and (existing_conn == conn_u or not conn_u)):
                    ids.append(existing_id)
                    statuses.append("unchanged")
                    continue
                # Otherwise UPDATE the existing row keeping its ID.
                cur.execute(
                    f"""
                    UPDATE {_TABLE_NAME} SET
                        CONNECTION_NAME = NVL(:conn, CONNECTION_NAME),
                        SCENARIO_NAME = :name,
                        TEST_TYPE = :ttype,
                        COLUMNS_INVOLVED = :cols,
                        PURPOSE = :purpose,
                        GENERATED_SQL = :b_sql,
                        EXPECTED_RESULT = :expected,
                        SEVERITY = :sev,
                        CONFIDENCE_SCORE = :conf,
                        SQL_HASH = :h,
                        STATUS = :b_status,
                        UPDATED_AT = SYSTIMESTAMP
                    WHERE ID = :id
                    """,
                    {
                        "id": existing_id,
                        "conn": conn_u or None,
                        "name": c["name"],
                        "ttype": c["test_type"],
                        "cols": c["columns_involved"],
                        "purpose": c["purpose"],
                        "b_sql": c["generated_sql"],
                        "expected": c["expected_result"],
                        "sev": c["severity"],
                        "conf": c["confidence_score"],
                        "h": h,
                        "b_status": c["status"],
                    },
                )
                ids.append(existing_id)
                statuses.append("updated")
            else:
                # No match -- fresh insert.
                cur.execute(f"SELECT {_SEQ_NAME}.NEXTVAL FROM DUAL")
                new_id = int(cur.fetchone()[0])
                cur.execute(
                    f"""
                    INSERT INTO {_TABLE_NAME} (
                        ID, ENV, CONNECTION_NAME, SCHEMA_NAME, TABLE_NAME,
                        SCENARIO_NAME, TEST_TYPE, COLUMNS_INVOLVED, PURPOSE,
                        GENERATED_SQL, EXPECTED_RESULT, SEVERITY, CONFIDENCE_SCORE,
                        STATUS, CREATED_BY, SQL_HASH
                    ) VALUES (
                        :id, :env, :conn, :b_schema, :b_table,
                        :name, :ttype, :cols, :purpose,
                        :b_sql, :expected, :sev, :conf,
                        :b_status, :who, :h
                    )
                    """,
                    {
                        "id": new_id,
                        "env": env_u,
                        "conn": conn_u,
                        "b_schema": schema_u,
                        "b_table": table_u,
                        "name": c["name"],
                        "ttype": c["test_type"],
                        "cols": c["columns_involved"],
                        "purpose": c["purpose"],
                        "b_sql": c["generated_sql"],
                        "expected": c["expected_result"],
                        "sev": c["severity"],
                        "conf": c["confidence_score"],
                        "b_status": c["status"],
                        "who": (user_email or "unknown")[:200],
                        "h": h,
                    },
                )
                ids.append(new_id)
                statuses.append("created")
        conn.commit()
    return {"saved": len(ids), "ids": ids, "statuses": statuses}


def list_scenarios(env: Optional[str] = None,
                   schema: Optional[str] = None,
                   table: Optional[str] = None,
                   status: Optional[str] = None,
                   limit: int = 200) -> List[Dict[str, Any]]:
    ensure_storage()
    where: List[str] = []
    params: Dict[str, Any] = {}
    if env:
        where.append("ENV = :env")
        params["env"] = env.upper()
    if schema:
        where.append("SCHEMA_NAME = :b_schema")
        params["b_schema"] = schema.upper()
    if table:
        where.append("TABLE_NAME = :b_table")
        params["b_table"] = table.upper()
    if status:
        where.append("STATUS = :b_status")
        params["b_status"] = status.upper()
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    sql = (
        f"SELECT ID, ENV, CONNECTION_NAME, SCHEMA_NAME, TABLE_NAME, "
        f"SCENARIO_NAME, TEST_TYPE, COLUMNS_INVOLVED, PURPOSE, "
        f"GENERATED_SQL, EXPECTED_RESULT, SEVERITY, CONFIDENCE_SCORE, "
        f"STATUS, CREATED_BY, "
        f"TO_CHAR(CREATED_AT, 'YYYY-MM-DD HH24:MI:SS'), "
        f"TO_CHAR(UPDATED_AT, 'YYYY-MM-DD HH24:MI:SS') "
        f"FROM {_TABLE_NAME}{where_sql} "
        f"ORDER BY ID DESC FETCH FIRST :lim ROWS ONLY"
    )
    params["lim"] = max(1, min(int(limit or 200), 1000))

    out: List[Dict[str, Any]] = []
    with catalog_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        for row in cur.fetchall():
            sql_clob = row[9]
            sql_str = sql_clob.read() if hasattr(sql_clob, "read") else (sql_clob or "")
            out.append({
                "id": int(row[0]),
                "env": row[1],
                "connection": row[2],
                "schema": row[3],
                "table": row[4],
                "name": row[5],
                "type": row[6],
                "columns": (row[7] or "").split(",") if row[7] else [],
                "purpose": row[8],
                "sql": sql_str,
                "expected_result": row[10],
                "severity": row[11],
                "confidence": float(row[12]) if row[12] is not None else None,
                "status": row[13],
                "created_by": row[14],
                "created_at": row[15],
                "updated_at": row[16],
            })
    return out


def update_scenario_status(scenario_id: int, status: str, user_email: str) -> bool:
    status = (status or "").strip().upper()
    if status not in ("ACCEPTED", "REJECTED", "PENDING"):
        raise ValueError(f"invalid status: {status}")
    with catalog_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"UPDATE {_TABLE_NAME} SET STATUS = :s, UPDATED_AT = SYSTIMESTAMP "
            f"WHERE ID = :id",
            {"s": status, "id": int(scenario_id)},
        )
        rows = cur.rowcount
        conn.commit()
    return rows > 0


# ============================================================================
# Save Decisions (EH_SAVE_TO_DEV_V1, ai-rel-conn-v2)
#
# Scenarios are written to the save-target DB from save_target.yml through an
# explicit connection. The old implementation swapped this module's
# get_connection *and oracledb.connect* process-wide for the duration of the
# save, which leaked the save-target connection into concurrent requests;
# that is gone.
# ============================================================================
def get_scenario(scenario_id: int) -> Optional[Dict[str, Any]]:
    """One scenario by id from the catalog, or None."""
    ensure_storage()
    with catalog_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT ID, ENV, CONNECTION_NAME, SCHEMA_NAME, TABLE_NAME, "
            f"SCENARIO_NAME, TEST_TYPE, COLUMNS_INVOLVED, PURPOSE, "
            f"GENERATED_SQL, EXPECTED_RESULT, SEVERITY, CONFIDENCE_SCORE, STATUS "
            f"FROM {_TABLE_NAME} WHERE ID = :id",
            {"id": int(scenario_id)},
        )
        row = cur.fetchone()
        if not row:
            return None
        sql_val = row[9].read() if hasattr(row[9], "read") else (row[9] or "")
        return {
            "id": int(row[0]), "env": row[1], "connection": row[2],
            "schema": row[3], "table": row[4], "name": row[5], "type": row[6],
            "columns": (row[7] or "").split(",") if row[7] else [],
            "purpose": row[8], "sql": sql_val, "expected_result": row[10],
            "severity": row[11],
            "confidence": float(row[12]) if row[12] is not None else None,
            "status": row[13],
        }


def save_scenarios(env: str,
                   connection: Optional[str],
                   schema: str,
                   table: str,
                   scenarios: List[Dict[str, Any]],
                   user_email: str) -> Dict[str, Any]:
    try:
        cfg = _eh_load_save_target()
    except _EHSaveTargetError as exc:
        from fastapi import HTTPException as _EH_HTTPException
        raise _EH_HTTPException(status_code=503, detail=str(exc))
    with save_target_connection(cfg) as conn:
        return _save_scenarios_impl(conn, env, connection, schema, table,
                                    scenarios, user_email)
