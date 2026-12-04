"""
Oracle metadata helpers.

Every helper accepts an optional `connection` argument naming which Oracle
connection to query (DEDW, DODS, etc.). When omitted, falls back to the
current env's metadata connection — sufficient for legacy single-connection
configs.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..database import get_connection
from ..utils.logger import get_logger


log = get_logger("oracle_meta")


# ============================================================================ schemas/tables/columns

def list_schemas(connection: Optional[str] = None, env: Optional[str] = None) -> List[str]:
    # eh-schemas-env-v1: env passed to get_connection so QA-only connections
    # (TODS) resolve when the user is in QA env. None defaults to current_env.
    sql = """
        SELECT USERNAME
        FROM ALL_USERS
        WHERE USERNAME NOT IN (
            'SYS','SYSTEM','DBSNMP','OUTLN','XDB','CTXSYS','MDSYS','ORDSYS',
            'WMSYS','XS$NULL','ORDDATA','ORACLE_OCM','GSMADMIN_INTERNAL',
            'LBACSYS','AUDSYS','APPQOSSYS','DVSYS','DVF','GGSYS','OJVMSYS',
            'SYSKM','SYSBACKUP','SYSDG','SYSRAC','REMOTE_SCHEDULER_AGENT',
            'DIP','GSMCATUSER','GSMROOTUSER','GSMUSER','MDDATA','OLAPSYS',
            'ANONYMOUS','PDBADMIN','SI_INFORMTN_SCHEMA'
        )
        AND USERNAME NOT LIKE 'APEX\_%' ESCAPE '\\'
        AND USERNAME NOT LIKE 'FLOWS\_%' ESCAPE '\\'
        AND USERNAME NOT LIKE 'SPATIAL\_%' ESCAPE '\\'
        ORDER BY USERNAME
    """  # eh-list-schemas-all-users-v1
    with get_connection(env=env, connection=connection) as conn, conn.cursor() as cur:
        cur.execute(sql)
        return [r[0] for r in cur.fetchall()]


def list_tables(schema: str, connection: Optional[str] = None, env: Optional[str] = None) -> List[str]:
    # eh-schemas-env-v1
    sql = "SELECT TABLE_NAME FROM ALL_TABLES WHERE OWNER = :o ORDER BY TABLE_NAME"
    with get_connection(env=env, connection=connection) as conn, conn.cursor() as cur:
        cur.execute(sql, {"o": schema.upper()})
        return [r[0] for r in cur.fetchall()]


def get_columns(schema: str, table: str,
                connection: Optional[str] = None,
                env: Optional[str] = None) -> List[Dict[str, Any]]:
    # eh-schemas-env-v1
    sql = (
        "SELECT COLUMN_NAME, DATA_TYPE, NULLABLE, DATA_LENGTH, DATA_PRECISION, DATA_SCALE "
        "FROM ALL_TAB_COLUMNS "
        "WHERE OWNER = :o AND TABLE_NAME = :t "
        "ORDER BY COLUMN_ID"
    )
    with get_connection(env=env, connection=connection) as conn, conn.cursor() as cur:
        cur.execute(sql, {"o": schema.upper(), "t": table.upper()})
        out = []
        for name, dtype, nullable, length, precision, scale in cur.fetchall():
            out.append({
                "column_name": name,
                "data_type": dtype,
                "nullable": nullable == "Y",
                "data_length": length,
                "data_precision": precision,
                "data_scale": scale,
            })
        return out


def get_primary_keys(schema: str, table: str,
                     connection: Optional[str] = None) -> List[str]:
    sql = (
        "SELECT cc.COLUMN_NAME "
        "FROM ALL_CONSTRAINTS c "
        "JOIN ALL_CONS_COLUMNS cc "
        "  ON c.OWNER = cc.OWNER AND c.CONSTRAINT_NAME = cc.CONSTRAINT_NAME "
        "WHERE c.OWNER = :o AND c.TABLE_NAME = :t AND c.CONSTRAINT_TYPE = 'P' "
        "ORDER BY cc.POSITION"
    )
    with get_connection(connection=connection) as conn, conn.cursor() as cur:
        cur.execute(sql, {"o": schema.upper(), "t": table.upper()})
        return [r[0] for r in cur.fetchall()]


def list_partitions(schema: str, table: str,
                    connection: Optional[str] = None) -> List[str]:
    sql = (
        "SELECT PARTITION_NAME FROM ALL_TAB_PARTITIONS "
        "WHERE TABLE_OWNER = :o AND TABLE_NAME = :t "
        "ORDER BY PARTITION_POSITION"
    )
    try:
        with get_connection(connection=connection) as conn, conn.cursor() as cur:
            cur.execute(sql, {"o": schema.upper(), "t": table.upper()})
            return [r[0] for r in cur.fetchall()]
    except Exception as exc:                         # noqa: BLE001
        log.warning("Partition listing failed: %s", exc)
        return []


def _safe_call_with_env(fn, *args, **kwargs):
    """eh-schemas-env-v1: forward env= to helpers that accept it; otherwise
    call without env. Defensive bridge so describe_table works whether or
    not get_primary_keys / list_partitions support env yet.
    Helpers WITHOUT env support will fall back to current_env behavior,
    which is the same as before this patch -- no regression."""
    if "env" in kwargs:
        try:
            return fn(*args, **kwargs)
        except TypeError as e:
            if "unexpected keyword argument 'env'" in str(e):
                kwargs.pop("env", None)
                return fn(*args, **kwargs)
            raise
    return fn(*args, **kwargs)


def describe_table(schema: str, table: str,
                   connection: Optional[str] = None,
                   env: Optional[str] = None) -> Dict[str, Any]:
    # eh-schemas-env-v1: env threaded through to children. Children that
    # don't yet accept env are called via _safe_call_with_env, which
    # falls back to the no-env signature gracefully.
    return {
        "schema": schema.upper(),
        "table": table.upper(),
        "connection": (connection or "").upper() or None,
        "columns":      get_columns(schema, table, connection=connection, env=env),
        "primary_keys": _safe_call_with_env(get_primary_keys, schema, table, connection=connection, env=env),
        "partitions":   _safe_call_with_env(list_partitions, schema, table, connection=connection, env=env),
    }


# ============================================================================ AI recommendations

# Heuristic patterns for suggesting validations from column names/types.
_DUP_KEY_HINTS = {"_KEY", "_NBR", "_ID"}
_INDICATOR_SUFFIX = "_IND"
_DATE_TYPES = {"DATE", "TIMESTAMP", "TIMESTAMP(6)"}
_NUMERIC_TYPES = {"NUMBER", "INTEGER", "FLOAT", "BINARY_DOUBLE", "BINARY_FLOAT"}
_VARCHAR_TYPES = {"VARCHAR2", "VARCHAR", "CHAR", "NVARCHAR2", "NCHAR"}

_AMOUNT_HINTS = {"_AMT", "_AMOUNT", "_PRICE", "_COST", "_REVENUE", "_BALANCE"}
_COUNT_HINTS  = {"_CNT", "_COUNT", "_QTY", "_QUANTITY"}
_EMAIL_HINTS  = {"EMAIL", "_MAIL"}
_PHONE_HINTS  = {"PHONE", "PHN", "MOBILE", "TELEPHONE", "_TEL"}


def _matches_any(name: str, hints) -> bool:
    return any(h in name for h in hints)


def recommend_validations(
    schema: str,
    table: str,
    target_schema: Optional[str] = None,
    target_table: Optional[str] = None,
    source_connection: Optional[str] = None,
    target_connection: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Heuristic recommender for the AI panel.

    Inspects the SOURCE table for natural-language signals (NOT NULL columns,
    *_IND, *_DT, *_AMT, EMAIL, PHONE, etc.) and — if a TARGET table is given —
    additionally suggests datatype-fit rules so the source values won't blow up
    when written to the target.

    `source_connection` / `target_connection` route the lookups to the right
    Oracle DB. Source and target may live on different connections (e.g.
    source DODS, target DEDW).
    """
    cols = get_columns(schema, table, connection=source_connection)
    pks  = set(get_primary_keys(schema, table, connection=source_connection))
    suggestions: List[Dict[str, Any]] = []
    seen: set = set()                                   # de-dup by (rule_id, col)

    def add(s: Dict[str, Any]) -> None:
        key = (s["rule_id"], s.get("column") or tuple(s.get("columns") or ()))
        if key in seen:
            return
        seen.add(key)
        suggestions.append(s)

    # ----- 1. PK → DUPLICATE_CHECK ----------------------------------------
    if len(pks) >= 1:
        add({
            "rule_id":    "DUPLICATE_CHECK",
            "columns":    sorted(pks),
            "reason":     "Detected via Oracle PRIMARY KEY constraint",
            "confidence": 0.95,
        })

    # ----- 2. Per-column source heuristics --------------------------------
    for c in cols:
        name  = c["column_name"]
        dtype = (c.get("data_type") or "").upper()

        # NOT NULL columns
        if not c["nullable"]:
            add({
                "rule_id":    "NOT_NULL",
                "column":     name,
                "reason":     "Column is NOT NULL in Oracle data dictionary",
                "confidence": 0.90,
            })

        # Indicator columns *_IND → 0/1
        if name.endswith(_INDICATOR_SUFFIX):
            add({
                "rule_id":    "INVALID_VALUE_CHECK",
                "column":     name,
                "values":     [0, 1],
                "reason":     "Indicator column — typically 0/1 only",
                "confidence": 0.75,
            })

        # *_DT date columns → not in future
        if dtype in _DATE_TYPES and (name.endswith("_DT") or name.endswith("_DATE")):
            add({
                "rule_id":    "FUTURE_DATE_CHECK",
                "column":     name,
                "reason":     "Date column — flag future-dated rows as anomalous",
                "confidence": 0.55,
            })

        # Money / amount columns → non-negative
        if dtype in _NUMERIC_TYPES and _matches_any(name, _AMOUNT_HINTS):
            add({
                "rule_id":    "NEGATIVE_VALUE_CHECK",
                "column":     name,
                "reason":     "Amount column — should not be negative",
                "confidence": 0.70,
            })

        # Count / quantity → positive
        if dtype in _NUMERIC_TYPES and _matches_any(name, _COUNT_HINTS):
            add({
                "rule_id":    "POSITIVE_VALUE_CHECK",
                "column":     name,
                "reason":     "Count/quantity column — should be > 0",
                "confidence": 0.55,
            })

        # Email columns
        if dtype in _VARCHAR_TYPES and _matches_any(name, _EMAIL_HINTS):
            add({
                "rule_id":    "EMAIL_FORMAT_CHECK",
                "column":     name,
                "reason":     "Column name suggests email — verify RFC format",
                "confidence": 0.80,
            })

        # Phone columns
        if dtype in _VARCHAR_TYPES and _matches_any(name, _PHONE_HINTS):
            add({
                "rule_id":    "PHONE_FORMAT_CHECK",
                "column":     name,
                "reason":     "Column name suggests phone number",
                "confidence": 0.65,
            })

        # VARCHAR columns → no leading/trailing spaces
        if dtype in _VARCHAR_TYPES and (c.get("data_length") or 0) >= 5:
            add({
                "rule_id":    "NO_LEADING_TRAILING_SPACES",
                "column":     name,
                "reason":     "VARCHAR columns commonly carry untrimmed input",
                "confidence": 0.40,
            })

    # ----- 3. Cross-field date order pairs --------------------------------
    date_cols = [c["column_name"] for c in cols
                 if (c.get("data_type") or "").upper() in _DATE_TYPES]
    pair_hints = [
        ("START_DT", "END_DT"),
        ("EFFECTIVE_DT", "EXPIRATION_DT"),
        ("CREATE_DTTM", "UPDATE_DTTM"),
        ("CREATED_DT", "MODIFIED_DT"),
        ("FROM_DT", "TO_DT"),
    ]
    for a, b in pair_hints:
        if a in date_cols and b in date_cols:
            add({
                "rule_id":    "CROSS_FIELD_DATE_ORDER",
                "column":     a,
                "column_b":   b,
                "reason":     f"{a} should precede {b}",
                "confidence": 0.90,
            })

    # ----- 4. Target-table datatype-fit rules -----------------------------
    if target_schema and target_table:
        try:
            tgt_cols = get_columns(target_schema, target_table,
                                   connection=target_connection)
            tgt_by_name = {c["column_name"]: c for c in tgt_cols}
            for sc in cols:
                tgt = tgt_by_name.get(sc["column_name"])
                if not tgt:
                    continue
                src_dtype = (sc.get("data_type") or "").upper()
                tgt_dtype = (tgt.get("data_type") or "").upper()
                tgt_len   = tgt.get("data_length")

                # 4a. Target VARCHAR length is shorter than source → fit check
                if tgt_dtype in _VARCHAR_TYPES and tgt_len:
                    src_len = sc.get("data_length") or 0
                    if src_len > tgt_len:
                        add({
                            "rule_id":    "DATATYPE_LENGTH_FIT",
                            "column":     sc["column_name"],
                            "length":     tgt_len,
                            "reason":     f"Source VARCHAR2({src_len}) wider than target VARCHAR2({tgt_len})",
                            "confidence": 0.85,
                        })

                # 4b. Source VARCHAR going into NUMBER target → numeric check
                if src_dtype in _VARCHAR_TYPES and tgt_dtype in _NUMERIC_TYPES:
                    add({
                        "rule_id":    "DATATYPE_NUMERIC_CHECK",
                        "column":     sc["column_name"],
                        "reason":     f"Source {src_dtype} loads into target {tgt_dtype}",
                        "confidence": 0.80,
                    })

                # 4c. Source nullable but target NOT NULL → NOT_NULL check
                if sc["nullable"] and not tgt["nullable"]:
                    add({
                        "rule_id":    "NOT_NULL",
                        "column":     sc["column_name"],
                        "reason":     "Source is NULLABLE but target column is NOT NULL",
                        "confidence": 0.95,
                    })

                # 4d. Date target — if source is VARCHAR, suggest date validation
                if tgt_dtype in _DATE_TYPES and src_dtype in _VARCHAR_TYPES:
                    add({
                        "rule_id":    "DATE_VALIDATION",
                        "column":     sc["column_name"],
                        "reason":     f"Source {src_dtype} loads into target {tgt_dtype}",
                        "confidence": 0.75,
                    })

                # 4e. Target NUMBER(p,s) → suggest precision-fit with exact params
                if tgt_dtype == "NUMBER" and tgt.get("data_precision"):
                    add({
                        "rule_id":    "DATATYPE_PRECISION_FIT",
                        "column":     sc["column_name"],
                        "precision":  tgt["data_precision"],
                        "scale":      tgt.get("data_scale") or 0,
                        "reason":     f"Target is NUMBER({tgt['data_precision']},{tgt.get('data_scale') or 0}) — value must fit",
                        "confidence": 0.78,
                    })

                # 4f. Target INTEGER / NUMBER(p,0) → integer-only check
                if tgt_dtype == "INTEGER" or (
                    tgt_dtype == "NUMBER" and (tgt.get("data_scale") or 0) == 0
                    and tgt.get("data_precision")
                ):
                    add({
                        "rule_id":    "DATATYPE_INTEGER_CHECK",
                        "column":     sc["column_name"],
                        "reason":     f"Target {tgt_dtype}{'(' + str(tgt.get('data_precision') or '') + ',0)' if tgt_dtype == 'NUMBER' else ''} accepts integers only",
                        "confidence": 0.72,
                    })

                # 4g. Target TIMESTAMP — suggest format check
                if tgt_dtype.startswith("TIMESTAMP") and src_dtype in _VARCHAR_TYPES:
                    add({
                        "rule_id":    "DATATYPE_TIMESTAMP_CHECK",
                        "column":     sc["column_name"],
                        "reason":     f"Target {tgt_dtype} requires valid timestamp format",
                        "confidence": 0.78,
                    })

                # 4h. Target CHAR(n) — exact length
                if tgt_dtype in ("CHAR", "NCHAR") and tgt_len:
                    add({
                        "rule_id":    "DATATYPE_CHAR_FIT",
                        "column":     sc["column_name"],
                        "length":     tgt_len,
                        "reason":     f"Target is CHAR({tgt_len}) — fixed-width",
                        "confidence": 0.70,
                    })

                # 4i. Target CLOB — size cap
                if tgt_dtype in ("CLOB", "NCLOB"):
                    add({
                        "rule_id":    "DATATYPE_CLOB_SIZE_CHECK",
                        "column":     sc["column_name"],
                        "max":        1_000_000,
                        "reason":     "Target is CLOB — guard against runaway content size",
                        "confidence": 0.50,
                    })

                # 4j. Target BINARY_FLOAT / BINARY_DOUBLE — finite check
                if tgt_dtype in ("BINARY_FLOAT", "BINARY_DOUBLE", "FLOAT"):
                    add({
                        "rule_id":    "DATATYPE_FLOAT_FINITE",
                        "column":     sc["column_name"],
                        "reason":     f"Target {tgt_dtype} can store NaN/Inf — reject those upstream",
                        "confidence": 0.65,
                    })
        except Exception as exc:                       # noqa: BLE001
            log.warning("Could not inspect target table %s.%s: %s",
                        target_schema, target_table, exc)

    # Highest-confidence first so the UI shows the strongest suggestions on top
    suggestions.sort(key=lambda s: s.get("confidence", 0.0), reverse=True)
    return suggestions
