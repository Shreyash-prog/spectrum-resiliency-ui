"""
DQ Trending - service layer.

Three responsibilities:
  1. List ERR_* tables under a connection's accessible schemas.
  2. Build a daily series of (total / errors / loaded) across a window with
     std-dev banding so outliers visibly pop.
  3. Sample error rows for a given day for drill-down.

dq-trending-hardening-v2:
  * every schema / table / column that reaches SQL text is validated with
    sql_safety.validate_identifier and (for columns) checked against
    ALL_TAB_COLUMNS; values are always bound;
  * the app's auth tables can never be sampled;
  * ERROR_CODE is a CLOB on framework err tables: grouping and filtering use
    DBMS_LOB.SUBSTR(col, 4000, 1) and pipe-aware matching;
  * date-axis candidates include ERR_CREATED_DTTM (written by the framework)
    and the configured target.partition_key;
  * the config row is looked up on the env's metadata connection(s) and
    configured metadata table, not a hard-coded CHARTER table on the data
    connection;
  * no unbounded COUNT(*) on every call: describe uses optimizer stats
    (or a capped count) and internal callers skip it;
  * index-friendly range predicates instead of TRUNC(col) BETWEEN.
"""

from __future__ import annotations
import math as _math
import os
import re
import time
import threading

from typing import Any, Dict, List, Optional, Tuple
from datetime import date, datetime, timedelta

from ..database import get_connection
from ..utils.logger import get_logger
from .sql_safety import SqlSafetyError, assert_not_sensitive, validate_identifier

log = get_logger("dq-trending")


# Candidate columns ranked by preference for inferring the date axis.
# ERR_CREATED_DTTM is what the EH framework stamps on every err row.
_DATE_COL_CANDIDATES = (
    "LOAD_DATE", "LOAD_DT", "INSERT_DT", "INSERT_DATE",
    "SNAPSHOT_DT", "ERROR_DT", "CREATED_DT", "CREATE_DT",
    "ERR_CREATED_DTTM",
)
_GROUP_COL_CANDIDATES = ("ERROR_CODE", "RULE_NAME", "ERROR_TYPE", "ERROR_DESC")
_LOB_TYPES = {"CLOB", "NCLOB"}
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
COUNT_CAP = 1_000_000


# ---------------------------------------------------------------------------
# Connection helpers
# ---------------------------------------------------------------------------

def _conn(connection: Optional[str] = None):
    """Pooled connection for the request env (connection=None -> metadata DB)."""
    return get_connection(connection=connection or None)


def _run(sql: str, params: Dict[str, Any] | None = None,
         connection: Optional[str] = None) -> Tuple[List[str], List[tuple]]:
    """Execute a SELECT and return (columns, rows)."""
    with _conn(connection) as cn, cn.cursor() as cur:
        cur.execute(sql, params or {})
        cols = [d[0] for d in (cur.description or [])]
        rows = cur.fetchall()
    return cols, rows


def _scalar(sql: str, params: Dict[str, Any] | None = None,
            connection: Optional[str] = None) -> Any:
    _, rows = _run(sql, params, connection)
    return rows[0][0] if rows and rows[0] else None


def _ident_pair(schema: str, table: str) -> Tuple[str, str]:
    return validate_identifier(schema, "schema"), validate_identifier(table, "table")


def _validate_day(day: str) -> str:
    if not day or not _DAY_RE.match(str(day).strip()):
        raise ValueError("day must be YYYY-MM-DD")
    try:
        datetime.strptime(day.strip(), "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("day must be a valid YYYY-MM-DD date") from exc
    return day.strip()


def _today(tz: Optional[str] = None) -> date:
    from .target_load_trending import now_in_tz
    return now_in_tz(tz).date()


# ---------------------------------------------------------------------------
# Column metadata (one ALL_TAB_COLUMNS read per table, cached briefly)
# ---------------------------------------------------------------------------
_COLS_CACHE: Dict[tuple, Tuple[float, Dict[str, str]]] = {}
_CFG_CACHE: Dict[tuple, Tuple[float, Optional[Dict[str, Any]]]] = {}
_CACHE_LOCK = threading.Lock()
_CACHE_TTL = 300.0


def _cache_get(cache, key):
    with _CACHE_LOCK:
        hit = cache.get(key)
        if hit and time.time() - hit[0] < _CACHE_TTL:
            return True, hit[1]
    return False, None


def _cache_put(cache, key, value):
    with _CACHE_LOCK:
        cache[key] = (time.time(), value)


def _env_key() -> str:
    try:
        from ..database import get_current_env
        return get_current_env()
    except Exception:                                         # noqa: BLE001
        return ""


def _table_columns(schema: str, table: str,
                   connection: Optional[str]) -> Dict[str, str]:
    """{COLUMN_NAME: DATA_TYPE} for the table ({} on failure)."""
    key = (_env_key(), (connection or "").upper(), schema, table)
    ok, val = _cache_get(_COLS_CACHE, key)
    if ok:
        return val
    try:
        _, rows = _run(
            "SELECT COLUMN_NAME, DATA_TYPE FROM ALL_TAB_COLUMNS "
            "WHERE OWNER = :s AND TABLE_NAME = :t ORDER BY COLUMN_ID",
            {"s": schema, "t": table}, connection)
        out = {r[0]: (r[1] or "").upper() for r in rows if r and r[0]}
    except Exception as exc:                                  # noqa: BLE001
        log.warning("ALL_TAB_COLUMNS read failed for %s.%s: %s", schema, table, exc)
        return {}
    _cache_put(_COLS_CACHE, key, out)
    return out


def _is_date_type(dtype: str) -> bool:
    return dtype == "DATE" or dtype.startswith("TIMESTAMP")


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def list_err_tables(connection: Optional[str] = None,
                    schema: Optional[str] = None) -> List[Dict[str, Any]]:
    """All ERR_* tables visible to the connection user, optionally schema-scoped."""
    sql = (
        "SELECT OWNER, TABLE_NAME FROM ALL_TABLES "
        "WHERE TABLE_NAME LIKE 'ERR\\_%' ESCAPE '\\' "
    )
    params: Dict[str, Any] = {}
    if schema:
        sql += "AND OWNER = :schema "
        params["schema"] = schema.upper()
    sql += "ORDER BY OWNER, TABLE_NAME"

    try:
        _, rows = _run(sql, params, connection)
    except Exception as exc:                                  # noqa: BLE001
        log.warning("list_err_tables failed: %s", exc)
        return []
    return [
        {"schema": r[0], "table": r[1], "fqdn": f"{r[0]}.{r[1]}"}
        for r in rows
    ]


def _pick_first_existing(schema: str, table: str, candidates: Tuple[str, ...],
                         connection: Optional[str]) -> Optional[str]:
    """First matching column from `candidates` that exists in the table."""
    cols = _table_columns(schema.upper(), table.upper(), connection)
    for c in candidates:
        if c and c in cols:
            return c
    return None


# ---------------------------------------------------------------------------
# Config lookup (metadata connection, configured metadata table)
# ---------------------------------------------------------------------------

def _metadata_targets() -> List[Tuple[Optional[str], str]]:
    """[(metadata_connection, 'SCHEMA.TABLE'), ...] for the request env."""
    from ..config import settings
    from ..database import list_metadata_connections, metadata_table_for
    out: List[Tuple[Optional[str], str]] = []
    try:
        conns = list_metadata_connections() or [None]
    except Exception:                                         # noqa: BLE001
        conns = [None]
    tt = settings.target_table or {}
    default_fq = f'{tt.get("schema") or "CHARTER"}.{tt.get("table") or "INFA_PROCESS_METADATA_CFG"}'
    for cn in conns:
        fq = default_fq
        try:
            mt = metadata_table_for(connection=cn) if cn else None
            if mt:
                fq = f'{mt["schema"]}.{mt["table"]}'
        except Exception:                                     # noqa: BLE001
            pass
        try:
            s_, t_ = fq.split(".", 1)
            fq = f"{validate_identifier(s_, 'schema')}.{validate_identifier(t_, 'table')}"
        except (ValueError, SqlSafetyError):
            continue
        out.append((cn, fq))
    return out


def _lookup_config_by_err_table(err_schema: str, err_table: str,
                                connection: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Parsed CONFIG_JSON of the config row whose error block is this table.

    `connection` (the data connection) is ignored on purpose: config rows
    live on the env's metadata connection(s). Cached for 5 minutes.
    """
    import json as _json
    err_schema_u = (err_schema or "").upper()
    err_table_u = (err_table or "").upper()
    if not err_table_u:
        return None
    key = (_env_key(), err_schema_u, err_table_u)
    ok, cached = _cache_get(_CFG_CACHE, key)
    if ok:
        return cached
    marker = '"' + err_table_u + '"'
    found: Optional[Dict[str, Any]] = None
    for meta_conn, fq in _metadata_targets():
        sql = (f"SELECT CONFIG_JSON FROM {fq} "
               "WHERE DBMS_LOB.INSTR(CONFIG_JSON, :marker) > 0 AND ROWNUM <= 25")
        try:
            with _conn(meta_conn) as cn, cn.cursor() as cur:
                cur.execute(sql, {"marker": marker})
                rows = cur.fetchall()
                texts = []
                for (clob,) in rows:
                    t = clob.read() if hasattr(clob, "read") else clob
                    if isinstance(t, (bytes, bytearray)):
                        t = t.decode("utf-8", errors="replace")
                    texts.append(t)
        except Exception as exc:                              # noqa: BLE001
            log.warning("config lookup on %s/%s failed for %s.%s: %s",
                        meta_conn, fq, err_schema_u, err_table_u, exc)
            continue
        for t in texts:
            try:
                cfg = _json.loads(t)
            except Exception:                                 # noqa: BLE001
                continue
            if not isinstance(cfg, dict):
                continue
            eb = cfg.get("error") or {}
            if ((eb.get("schema") or "").upper() == err_schema_u
                    and (eb.get("table") or "").upper() == err_table_u):
                found = cfg
                break
        if found:
            break
    _cache_put(_CFG_CACHE, key, found)
    return found


def _lookup_target_from_config_json(err_schema: str, err_table: str,
                                    connection: Optional[str] = None) -> Optional[str]:
    cfg = _lookup_config_by_err_table(err_schema, err_table, connection)
    if not cfg:
        return None
    tb = cfg.get("target") or {}
    ts, tt = (tb.get("schema") or "").upper(), (tb.get("table") or "").upper()
    if ts and tt:
        try:
            return f"{validate_identifier(ts, 'schema')}.{validate_identifier(tt, 'table')}"
        except ValueError:
            return None
    return None


def _config_partition_key(err_schema: str, err_table: str) -> Optional[str]:
    cfg = _lookup_config_by_err_table(err_schema, err_table)
    if not cfg:
        return None
    pk = (cfg.get("target") or {}).get("partition_key") or cfg.get("partition_key")
    try:
        return validate_identifier(pk, "partition key") if pk else None
    except ValueError:
        return None


def _infer_source_table(err_schema: str, err_table: str,
                        connection: Optional[str]) -> Optional[str]:
    """ERR_ACCOUNT -> ACCOUNT in the same schema, if it exists."""
    if not err_table.upper().startswith("ERR_"):
        return None
    candidate = err_table[4:].upper()
    sql = (
        "SELECT 1 FROM ALL_TABLES "
        "WHERE OWNER = :s AND TABLE_NAME = :t AND ROWNUM = 1"
    )
    try:
        _, rows = _run(sql, {"s": err_schema.upper(), "t": candidate}, connection)
    except Exception:                                         # noqa: BLE001
        return None
    return f"{err_schema.upper()}.{candidate}" if rows else None


def _list_date_columns(schema: str, table: str,
                       connection: Optional[str] = None) -> List[str]:
    """All DATE / TIMESTAMP columns (UI time-axis picker). Never raises."""
    cols = _table_columns(schema.upper(), table.upper(), connection)
    return [c for c, t in cols.items() if _is_date_type(t)]


def _date_candidates(schema: str, table: str) -> Tuple[str, ...]:
    pk = None
    try:
        pk = _config_partition_key(schema, table)
    except Exception:                                         # noqa: BLE001
        pk = None
    return ((pk,) if pk else ()) + _DATE_COL_CANDIDATES


def _pick_date_column(schema: str, table: str, connection: Optional[str]) -> Optional[str]:
    cols = _table_columns(schema, table, connection)
    for c in _date_candidates(schema, table):
        if c in cols and (not cols[c] or _is_date_type(cols[c])):
            return c
    return None


def _approx_count(schema: str, table: str, connection: Optional[str]) -> Tuple[Optional[int], bool]:
    """(count, is_estimate). Optimizer NUM_ROWS when gathered, else a
    COUNT capped at COUNT_CAP rows so huge tables never full-scan."""
    try:
        n = _scalar("SELECT NUM_ROWS FROM ALL_TABLES WHERE OWNER = :s AND TABLE_NAME = :t",
                    {"s": schema, "t": table}, connection)
        if n is not None:
            return int(n), True
    except Exception:                                         # noqa: BLE001
        pass
    try:
        n = _scalar(f"SELECT COUNT(*) FROM (SELECT 1 FROM {schema}.{table} WHERE ROWNUM <= :cap)",
                    {"cap": COUNT_CAP}, connection)
        return (int(n) if n is not None else None), (n is not None and int(n) >= COUNT_CAP)
    except Exception:                                         # noqa: BLE001
        return None, False


def describe_err_table(schema: str, table: str,
                       connection: Optional[str] = None,
                       include_columns: bool = True,
                       include_count: bool = True) -> Dict[str, Any]:
    """Report what the trender can do with this table."""
    schema, table = _ident_pair(schema, table)
    # dq-target-lookup-v1: authoritative lookup via config_json first
    src = _lookup_target_from_config_json(schema, table, connection)
    if not src:
        src = _infer_source_table(schema, table, connection)
    date_col = _pick_date_column(schema, table, connection)
    group_col = _pick_first_existing(schema, table, _GROUP_COL_CANDIDATES, connection)
    cnt, is_est = (_approx_count(schema, table, connection) if include_count else (None, False))
    return {
        "schema": schema,
        "table": table,
        "source_table": src,
        "date_column": date_col,
        "group_column": group_col,
        "total_errors": cnt,
        "total_errors_is_estimate": is_est,           # additive (v2)
        "partition_key": _config_partition_key(schema, table),   # additive (v2)
        # dq-date-column-picker-v1
        "date_columns": (_list_date_columns(schema, table, connection)
                         if include_columns else []),
    }


def _group_expr(schema: str, table: str, group_col: Optional[str],
                connection: Optional[str]) -> Optional[str]:
    """SQL expression for the error-code column (CLOB-safe)."""
    if not group_col:
        return None
    dtype = _table_columns(schema, table, connection).get(group_col, "")
    if dtype.startswith(("VARCHAR", "NVARCHAR", "CHAR", "NCHAR")):
        return group_col
    # CLOB (framework default) or unknown: DBMS_LOB.SUBSTR also accepts
    # VARCHAR2 via implicit conversion, so it is the safe default.
    return f"DBMS_LOB.SUBSTR({group_col}, 4000, 1)"


def _resolve_date_override(schema: str, table: str, date_column: str,
                           connection: Optional[str]) -> str:
    col = validate_identifier(date_column, "date column")
    cols = _table_columns(schema, table, connection)
    if cols and col not in cols:
        raise ValueError(f"{col} is not a column of {schema}.{table}")
    if cols and not _is_date_type(cols[col]):
        raise ValueError(f"{col} is not a DATE/TIMESTAMP column")
    return col


# ---------------------------------------------------------------------------
# Trend series
# ---------------------------------------------------------------------------

def alert_threshold(alert_pct: Optional[float] = None) -> Tuple[float, str]:
    """Reject % above which a day is critical: the page's own value, else the server's."""
    if alert_pct is not None:
        v = float(alert_pct)
        if not (0 <= v <= 100):
            raise ValueError("alert_pct must be between 0 and 100")
        return v, "page"
    return (float(os.getenv("COX_EH_ERROR_THRESHOLD_PCT", "5.0")),
            "env" if "COX_EH_ERROR_THRESHOLD_PCT" in os.environ else "default")


def classify_days(series: List[Dict[str, Any]], threshold_pct: float) -> Tuple[int, int, int]:
    """Set status/err_pct on each day; return (healthy, warning, critical)."""
    healthy_days = warning_days = critical_days = 0
    for s in series:
        _total = s.get("total")
        _errors = s["errors"]
        if _errors == 0:
            s["status"] = "healthy"
            s["err_pct"] = 0.0 if isinstance(_total, int) and _total > 0 else None
            healthy_days += 1
        elif not isinstance(_total, int) or _total <= 0:
            # errors exist but total unknown -- never healthy, can't be critical
            s["status"] = "warning"
            s["err_pct"] = None
            warning_days += 1
        else:
            _pct = (_errors / _total) * 100.0
            s["err_pct"] = round(_pct, 3)
            if _pct <= threshold_pct:
                s["status"] = "warning"
                warning_days += 1
            else:
                s["status"] = "critical"
                critical_days += 1
    return healthy_days, warning_days, critical_days


def build_trend_series(
    schema: str, table: str,
    days: int = 30,
    error_code: Optional[str] = None,
    connection: Optional[str] = None,
    date_column: Optional[str] = None,
    tz: Optional[str] = None,
    method: Optional[str] = None,
    metric: Optional[str] = None,
    k: Optional[float] = None,
    baseline_days: Optional[int] = None,
    pct: Optional[float] = None,
    compare: Optional[str] = None,
    lam: Optional[float] = None,
    alert_pct: Optional[float] = None) -> Dict[str, Any]:
    # dq-date-column-picker-v1
    schema, table = _ident_pair(schema, table)
    # dq-trend-methods-v1: validate before touching the database
    tparams = validate_trend_params(method, metric, k, baseline_days, pct, compare, lam)
    alert = alert_threshold(alert_pct)
    desc = describe_err_table(schema, table, connection, include_columns=False,
                              include_count=False)
    date_col = desc["date_column"]
    # dq-date-column-picker-v1: allow caller to override the auto-pick
    if date_column:
        date_col = _resolve_date_override(schema, table, date_column, connection)
    src_table = desc["source_table"]
    if not date_col:
        raise ValueError(
            f"Could not infer a date column on {schema}.{table}. "
            "Expected one of: " + ", ".join(_date_candidates(schema, table))
        )

    end_dt = _today(tz)
    start_dt = end_dt - timedelta(days=max(1, days) - 1)

    params: Dict[str, Any] = {
        "start_dt": start_dt.strftime("%Y-%m-%d"),
        "end_dt": end_dt.strftime("%Y-%m-%d"),
    }
    range_pred = (f"{date_col} >= TO_DATE(:start_dt, 'YYYY-MM-DD') "
                  f"AND {date_col} < TO_DATE(:end_dt, 'YYYY-MM-DD') + 1")
    group_expr = _group_expr(schema, table, desc.get("group_column"), connection)
    where_extra = ""
    if error_code and group_expr:
        # pipe-aware match: 'DUP_A|NULL_B' matches either code
        where_extra = (f" AND INSTR('|' || {group_expr} || '|', '|' || :group_val || '|') > 0 ")
        params["group_val"] = str(error_code).strip()

    err_sql = (
        f"SELECT TO_CHAR(TRUNC({date_col}), 'YYYY-MM-DD') AS day, "
        f"       COUNT(*) AS errors "
        f"FROM   {schema}.{table} "
        f"WHERE  {range_pred} "
        f"{where_extra}"
        f"GROUP BY TRUNC({date_col}) "
        f"ORDER BY TRUNC({date_col})"
    )
    _, err_rows = _run(err_sql, params, connection)
    err_by_day = {r[0]: int(r[1]) for r in err_rows}

    # Best-effort source totals
    total_by_day: Dict[str, int] = {}
    src_date_col: Optional[str] = None
    if src_table:
        try:
            s_schema, s_table = _ident_pair(*src_table.split(".", 1))
            src_cands = ((date_col,) if date_col else ()) + _DATE_COL_CANDIDATES
            pk = desc.get("partition_key")
            if pk:
                src_cands = (pk,) + src_cands
            src_date_col = _pick_first_existing(s_schema, s_table, src_cands, connection)
        except ValueError:
            src_date_col = None
        if src_date_col:
            try:
                src_sql = (
                    f"SELECT TO_CHAR(TRUNC({src_date_col}), 'YYYY-MM-DD') AS day, "
                    f"       COUNT(*) AS total "
                    f"FROM   {s_schema}.{s_table} "
                    f"WHERE  {src_date_col} >= TO_DATE(:start_dt, 'YYYY-MM-DD') "
                    f"  AND  {src_date_col} <  TO_DATE(:end_dt, 'YYYY-MM-DD') + 1 "
                    f"GROUP BY TRUNC({src_date_col}) "
                    f"ORDER BY TRUNC({src_date_col})"
                )
                _, src_rows = _run(
                    src_sql,
                    {"start_dt": params["start_dt"], "end_dt": params["end_dt"]},
                    connection,
                )
                total_by_day = {r[0]: int(r[1]) for r in src_rows}
            except Exception as exc:                          # noqa: BLE001
                log.warning("source totals query failed: %s", exc)

    # Stitch the series -- fill missing days with 0
    series: List[Dict[str, Any]] = []
    err_counts: List[int] = []
    cur = start_dt
    while cur <= end_dt:
        day = cur.strftime("%Y-%m-%d")
        errors = err_by_day.get(day, 0)
        total = total_by_day.get(day) if total_by_day else None
        loaded = max(0, total - errors) if isinstance(total, int) else None
        series.append({"day": day, "errors": errors, "total": total,
                       "loaded": loaded, "is_outlier": False})
        err_counts.append(errors)
        cur += timedelta(days=1)
    out = _finish_series(desc, schema, table, src_table, date_col, src_date_col,
                         start_dt, end_dt, series, err_counts, group_expr,
                         range_pred, params, connection, alert)
    # dq-trend-methods-v1: history ahead of the window feeds the baselines
    history = _history_points(schema, table, date_col, where_extra, params,
                              start_dt, tparams["baseline_days"], src_table, src_date_col,
                              tparams["metric"] == "err_pct", connection)
    out["analysis"] = analyze_trend(out["series"], history, **tparams)
    merge_analysis_into_series(out["series"], out["analysis"])
    return out


def _history_points(schema, table, date_col, where_extra, params, start_dt, n_days,
                    src_table, src_date_col, want_totals, connection) -> List[Dict[str, Any]]:
    """Daily error counts for the ``n_days`` before the window (best effort;
    [] on failure so the trend still renders, just with a shorter baseline)."""
    if n_days <= 0:
        return []
    h_start = start_dt - timedelta(days=n_days)
    hp: Dict[str, Any] = {"h_start": h_start.strftime("%Y-%m-%d"),
                          "h_end": start_dt.strftime("%Y-%m-%d")}
    if "group_val" in params:
        hp["group_val"] = params["group_val"]
    try:
        _, rows = _run(
            f"SELECT TO_CHAR(TRUNC({date_col}), 'YYYY-MM-DD') AS day, COUNT(*) AS errors "
            f"FROM {schema}.{table} "
            f"WHERE {date_col} >= TO_DATE(:h_start, 'YYYY-MM-DD') "
            f"AND {date_col} < TO_DATE(:h_end, 'YYYY-MM-DD') "
            f"{where_extra}"
            f"GROUP BY TRUNC({date_col})", hp, connection)
    except Exception as exc:                                  # noqa: BLE001
        log.warning("history query failed: %s", exc)
        return []
    errs = {r[0]: int(r[1]) for r in rows}
    totals: Dict[str, int] = {}
    if want_totals and src_table and src_date_col:
        try:
            s_schema, s_table = _ident_pair(*src_table.split(".", 1))
            _, trows = _run(
                f"SELECT TO_CHAR(TRUNC({src_date_col}), 'YYYY-MM-DD') AS day, COUNT(*) AS total "
                f"FROM {s_schema}.{s_table} "
                f"WHERE {src_date_col} >= TO_DATE(:h_start, 'YYYY-MM-DD') "
                f"AND {src_date_col} < TO_DATE(:h_end, 'YYYY-MM-DD') "
                f"GROUP BY TRUNC({src_date_col})",
                {"h_start": hp["h_start"], "h_end": hp["h_end"]}, connection)
            totals = {r[0]: int(r[1]) for r in trows}
        except Exception as exc:                              # noqa: BLE001
            log.warning("history totals query failed: %s", exc)
    out: List[Dict[str, Any]] = []
    cur = h_start
    while cur < start_dt:
        d = cur.strftime("%Y-%m-%d")
        out.append({"day": d, "errors": errs.get(d, 0), "total": totals.get(d)})
        cur += timedelta(days=1)
    return out


def _finish_series(desc, schema, table, src_table, date_col, src_date_col,
                   start_dt, end_dt, series, err_counts, group_expr,
                   range_pred, params, connection, alert=None) -> Dict[str, Any]:
    if err_counts:
        avg = sum(err_counts) / len(err_counts)
        var = sum((x - avg) ** 2 for x in err_counts) / len(err_counts)
        stddev = var ** 0.5
    else:
        avg = stddev = 0.0
    threshold = avg + 2 * stddev
    for s in series:
        if stddev > 0 and s["errors"] > threshold:
            s["is_outlier"] = True

    # dq-alert-classification-v1
    threshold_pct, threshold_source = alert or alert_threshold()
    healthy_days, warning_days, critical_days = classify_days(series, threshold_pct)
    current_status = series[-1]["status"] if series else "healthy"
    insights = _insights(series, threshold_pct, healthy_days, warning_days, critical_days)

    # dq-error-code-table-v1: split pipe-separated codes and count each
    error_code_stats: List[Dict[str, Any]] = []
    if group_expr:
        try:
            _ec_sql = (
                f"SELECT {group_expr} AS code, COUNT(*) AS cnt "
                f"FROM {schema}.{table} "
                f"WHERE {range_pred} AND {desc['group_column']} IS NOT NULL "
                f"GROUP BY {group_expr} "
                f"ORDER BY 2 DESC"
            )
            _, _ec_rows = _run(
                _ec_sql, {"start_dt": params["start_dt"], "end_dt": params["end_dt"]},
                connection,
            )
            error_code_stats = split_code_counts(_ec_rows)
        except Exception as _exc:                                # noqa: BLE001
            log.warning("error code distribution failed: %s", _exc)

    return {
        "schema": desc["schema"],
        "table": desc["table"],
        "source_table": src_table,
        "date_column": date_col,
        "source_date_column": src_date_col,
        "group_column": desc["group_column"],
        "window_start": start_dt.strftime("%Y-%m-%d"),
        "window_end": end_dt.strftime("%Y-%m-%d"),
        "stats": {
            "avg_errors": round(avg, 2),
            "stddev": round(stddev, 2),
            "outlier_threshold": round(threshold, 2),
            "total_errors": sum(err_counts),
            "outlier_days": sum(1 for s in series if s["is_outlier"]),
            "healthy_days": healthy_days,
            "warning_days": warning_days,
            "critical_days": critical_days,
            "current_status": current_status,
            "threshold_pct": threshold_pct,
            "threshold_source": threshold_source,
        },
        "series": series,
        "insights": insights,
        "error_code_stats": error_code_stats,
    }


def split_code_counts(rows) -> List[Dict[str, Any]]:
    """[(code_string, count)] -> [{code, count, pct}] with pipe splitting.
    pct is the share of code occurrences (a multi-code row counts once per code)."""
    individual: Dict[str, int] = {}
    for r in rows:
        code_str = str(r[0]) if r[0] is not None else ""
        cnt = int(r[1])
        parts = [c.strip() for c in code_str.split("|") if c.strip()]
        for c in (parts or ["(no code)"]):
            individual[c] = individual.get(c, 0) + cnt
    total = sum(individual.values()) or 1
    out = [{"code": c, "count": n, "pct": round(n / total * 100.0, 2)}
           for c, n in individual.items()]
    out.sort(key=lambda r: r["count"], reverse=True)
    return out


def _insights(series, threshold_pct, healthy_days, warning_days, critical_days) -> List[str]:
    insights: List[str] = []
    if critical_days > 0:
        _latest = next((s for s in reversed(series) if s.get("status") == "critical"), None)
        if _latest and _latest.get("err_pct") is not None:
            _excess = _latest["err_pct"] - threshold_pct
            insights.append(
                "Critical threshold breach: error rate {pct:.2f}% exceeded the "
                "{thr:.1f}% threshold by {ex:+.1f} percentage points on {day}".format(
                    pct=_latest["err_pct"], thr=threshold_pct, ex=_excess, day=_latest["day"]))
        insights.append(
            "{n} day{s} exceeded the configured {thr:.1f}% error threshold".format(
                n=critical_days, s=("s" if critical_days != 1 else ""), thr=threshold_pct))
    if warning_days > 0:
        _total_warn = sum(s["errors"] for s in series if s.get("status") == "warning")
        insights.append(
            "{n:,} error{s} detected across {d} day{ds}, within configured {thr:.1f}% tolerance".format(
                n=_total_warn, s=("s" if _total_warn != 1 else ""), d=warning_days,
                ds=("s" if warning_days != 1 else ""), thr=threshold_pct))
    if len(series) >= 2:
        _last_err = series[-1]["errors"]
        _prev_err = series[-2]["errors"]
        if _last_err > _prev_err and _last_err > 0:
            insights.append("Error count increased to {n:,} (up from {p:,}) compared to previous day"
                            .format(n=_last_err, p=_prev_err))
        elif _last_err < _prev_err and _prev_err > 0:
            insights.append("Error count decreased to {n:,} (down from {p:,}) compared to previous day"
                            .format(n=_last_err, p=_prev_err))
    if not insights and healthy_days == len(series) and len(series) > 0:
        insights.append("All {n} days healthy -- no errors detected".format(n=len(series)))
    return insights


# ---------------------------------------------------------------------------
# Drill-down sample
# ---------------------------------------------------------------------------

def sample_errors_for_day(schema: str, table: str, day: str,
                          limit: int = 100,
                          connection: Optional[str] = None,
                          date_column: Optional[str] = None) -> Dict[str, Any]:
    schema, table = _ident_pair(schema, table)
    assert_not_sensitive(schema, table)
    day = _validate_day(day)
    limit = max(1, min(int(limit or 100), 1000))
    if date_column:
        date_col = _resolve_date_override(schema, table, date_column, connection)
    else:
        date_col = _pick_date_column(schema, table, connection)
    if not date_col:
        raise ValueError(f"No date column on {schema}.{table}")

    sql = (
        f"SELECT * FROM ("
        f"  SELECT t.* FROM {schema}.{table} t "
        f"  WHERE {date_col} >= TO_DATE(:day, 'YYYY-MM-DD') "
        f"    AND {date_col} <  TO_DATE(:day, 'YYYY-MM-DD') + 1 "
        f"  ORDER BY {date_col} DESC"
        f") WHERE ROWNUM <= :lim"
    )
    cols, rows = _run(sql, {"day": day, "lim": limit}, connection)

    items: List[Dict[str, Any]] = []
    for r in rows:
        item: Dict[str, Any] = {}
        for col, val in zip(cols, r):
            if hasattr(val, "read"):
                try:
                    val = val.read()
                except Exception:                             # noqa: BLE001
                    val = None
            if hasattr(val, "isoformat"):
                item[col] = val.isoformat()
            elif isinstance(val, (bytes, bytearray)):
                item[col] = val.hex()
            else:
                item[col] = val
        items.append(item)

    return {
        "schema": schema,
        "table": table,
        "day": day,
        "row_count": len(items),
        "columns": cols,
        "items": items,
    }


# ---------------------------------------------------------------------------
# Distinct error codes (for the filter dropdown)
# ---------------------------------------------------------------------------

def list_error_codes(schema: str, table: str,
                     connection: Optional[str] = None) -> List[Dict[str, Any]]:
    """Individual codes (pipe-split) with counts, top 50. CLOB-safe."""
    schema, table = _ident_pair(schema, table)
    group_col = _pick_first_existing(schema, table, _GROUP_COL_CANDIDATES, connection)
    expr = _group_expr(schema, table, group_col, connection)
    if not expr:
        return []
    sql = (
        f"SELECT * FROM ("
        f"  SELECT {expr} AS code, COUNT(*) AS cnt "
        f"  FROM {schema}.{table} "
        f"  WHERE {group_col} IS NOT NULL "
        f"  GROUP BY {expr} "
        f"  ORDER BY COUNT(*) DESC"
        f") WHERE ROWNUM <= 500"
    )
    try:
        _, rows = _run(sql, {}, connection)
    except Exception as exc:                                  # noqa: BLE001
        log.warning("list_error_codes failed for %s.%s: %s", schema, table, exc)
        return []
    return [{"code": r["code"], "count": r["count"]} for r in split_code_counts(rows)[:50]]


# ---------------------------------------------------------------------------
# dq-rules-summary-v1: DQ rule introspection
# ---------------------------------------------------------------------------
import re as _re_rules


def _extract_dq_block(dq_sql: str, name: str) -> str:
    """Extract the OR'd CASE-chain inside TRIM(BOTH '|' FROM <chain>)) AS <name>.

    The chain is `(CASE WHEN ... THEN '<v>|' END) || (CASE WHEN ... END) || ...`.
    Walk paren depth from *inside* the TRIM open so the close-paren we stop on
    is TRIM's closer, not the close of the first individual CASE.
    """
    after_name = _re_rules.search(rf"\)\s*AS\s+{_re_rules.escape(name)}\b", dq_sql, _re_rules.IGNORECASE)
    if not after_name:
        return ""
    text_before = dq_sql[:after_name.start()]
    m_trim = list(_re_rules.finditer(
        r"TRIM\s*\(\s*BOTH\s+'\|'\s+FROM\s+",
        text_before, _re_rules.IGNORECASE,
    ))
    if not m_trim:
        return ""
    start = m_trim[-1].end()
    depth = 1
    i = start
    while i < len(dq_sql):
        ch = dq_sql[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return dq_sql[start:i]
        i += 1
    return ""


def _extract_dq_cases(block: str) -> List[Dict[str, str]]:
    """Return [{condition, value}] for every `CASE WHEN ... THEN '<v>|' END`."""
    out: List[Dict[str, str]] = []
    for m_case in _re_rules.finditer(r"\bCASE\s+WHEN\b", block, _re_rules.IGNORECASE):
        depth = 0
        i = m_case.end()
        then_pos = -1
        while i < len(block):
            ch = block[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth < 0:
                    break
            elif (depth == 0 and block[i:i+4].upper() == "THEN"
                  and (i == 0 or not block[i-1].isalnum())
                  and (i + 4 < len(block) and not block[i+4].isalnum())):
                then_pos = i
                break
            i += 1
        if then_pos == -1:
            continue
        condition = block[m_case.end():then_pos].strip()
        v_match = _re_rules.search(r"'([^']*)'", block[then_pos + 4:])
        if not v_match:
            continue
        value = v_match.group(1).rstrip("|").strip()
        out.append({"condition": condition, "value": value})
    return out


def _classify_dq_rule(condition: str, code: str, message: str) -> Dict[str, Any]:
    """Map one CASE-condition to a structured rule entry."""
    cond = condition.strip()

    # DUPLICATE: COUNT(*) OVER (PARTITION BY ...) > 1
    m = _re_rules.search(
        r"COUNT\s*\(\s*\*\s*\)\s+OVER\s*\(\s*PARTITION\s+BY\s+(.+?)\s*\)\s*>\s*1",
        cond, _re_rules.IGNORECASE | _re_rules.DOTALL,
    )
    if m:
        cols_raw = m.group(1)
        cols = [c.split(".")[-1].strip() for c in cols_raw.split(",")]
        return {
            "code": code,
            "message": message,
            "rule_type": "DUPLICATE",
            "columns": cols,
            "description": f"Combination of {', '.join(cols)} must be unique",
        }

    # DOMAIN_VALUE: <col> IS NOT NULL AND <col> NOT IN (vals)
    m = _re_rules.search(
        r"(?:\w+\.)?(\w+)\s+IS\s+NOT\s+NULL\s+AND\s+(?:\w+\.)?\1\s+NOT\s+IN\s*\(([^)]+)\)",
        cond, _re_rules.IGNORECASE,
    )
    if m:
        col = m.group(1)
        values = [v.strip().strip("'") for v in m.group(2).split(",")]
        return {
            "code": code,
            "message": message,
            "rule_type": "DOMAIN_VALUE",
            "columns": [col],
            "values": values,
            "description": f"{col} must be one of ({', '.join(values)})",
        }

    # NOT_NULL: <col> IS NULL
    m = _re_rules.search(r"(?:\w+\.)?(\w+)\s+IS\s+NULL", cond, _re_rules.IGNORECASE)
    if m:
        col = m.group(1)
        return {
            "code": code,
            "message": message,
            "rule_type": "NOT_NULL",
            "columns": [col],
            "description": f"{col} must not be null",
        }

    return {
        "code": code,
        "message": message,
        "rule_type": "CUSTOM",
        "columns": [],
        "description": message or code,
        "raw_condition": cond[:250],
    }


def _parse_dq_sql(dq_sql: str) -> List[Dict[str, Any]]:
    """Top-level: parse a generated dq_sql into structured rule entries."""
    if not dq_sql:
        return []
    ec_cases = _extract_dq_cases(_extract_dq_block(dq_sql, "ERROR_CODE"))
    em_cases = _extract_dq_cases(_extract_dq_block(dq_sql, "ERROR_MSG"))
    rules: List[Dict[str, Any]] = []
    for i, ec in enumerate(ec_cases):
        msg = em_cases[i]["value"] if i < len(em_cases) else ""
        rules.append(_classify_dq_rule(ec["condition"], ec["value"], msg))
    return rules


def _normalize_dq_rules_meta(meta: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """When dq_rules_meta IS present in cfg, normalize each entry to the same
    shape produced by _parse_dq_sql so the UI can render either source."""
    out: List[Dict[str, Any]] = []
    for r in meta or []:
        rule_id = (r.get("rule_id") or "").upper() or "CUSTOM"
        col = r.get("column")
        cols = r.get("columns") or ([col] if col else [])
        values = r.get("values")
        # Translate common rule_ids onto rule_type for consistent badges.
        rt_map = {
            "NOT_NULL": "NOT_NULL",
            "DUPLICATE": "DUPLICATE",
            "UNIQUE":    "DUPLICATE",
            "DOMAIN_VALUE": "DOMAIN_VALUE",
            "VALUES":      "DOMAIN_VALUE",
            "IN_LIST":     "DOMAIN_VALUE",
        }
        rule_type = rt_map.get(rule_id, "CUSTOM")
        if rule_type == "NOT_NULL":
            desc = f"{cols[0] if cols else 'Column'} must not be null"
        elif rule_type == "DUPLICATE":
            desc = f"Combination of {', '.join(cols)} must be unique" if cols else "Duplicate check"
        elif rule_type == "DOMAIN_VALUE" and values:
            desc = f"{cols[0]} must be one of ({', '.join(str(v) for v in values)})"
        else:
            desc = r.get("description") or rule_id
        out.append({
            "code": r.get("error_code") or rule_id,
            "message": r.get("error_msg") or desc,
            "rule_type": rule_type,
            "columns": cols,
            **({"values": [str(v) for v in values]} if values else {}),
            "description": desc,
        })
    return out


def get_dq_rules(err_schema: str, err_table: str,
                 connection: Optional[str] = None) -> Dict[str, Any]:
    """
    Public API used by /dq-trending/rules. Looks up the config row for the
    given err table, then returns a structured rule list either from the
    stored dq_rules_meta (preferred) or by parsing dq_sql (fallback).
    """
    err_schema, err_table = _ident_pair(err_schema, err_table)
    cfg = _lookup_config_by_err_table(err_schema, err_table, connection)
    if not cfg:
        return {
            "rules": [], "source": "not_found",
            "target_table": None, "source_table": None,
            "summary": {"total": 0, "by_type": {}},
        }

    target_block = cfg.get("target") or {}
    source_block = cfg.get("source") or {}
    target_full = (
        f"{(target_block.get('schema') or '').upper()}."
        f"{(target_block.get('table')  or '').upper()}"
        if target_block.get("schema") and target_block.get("table") else None
    )
    source_full = (
        f"{(source_block.get('schema') or '').upper()}."
        f"{(source_block.get('table')  or '').upper()}"
        if source_block.get("schema") and source_block.get("table") else None
    )

    meta = cfg.get("dq_rules_meta")
    if meta:
        rules = _normalize_dq_rules_meta(meta)
        source = "dq_rules_meta"
    else:
        rules = _parse_dq_sql(cfg.get("dq_sql") or "")
        source = "dq_sql_parsed"

    by_type: Dict[str, int] = {}
    for r in rules:
        by_type[r["rule_type"]] = by_type.get(r["rule_type"], 0) + 1

    return {
        "rules": rules,
        "source": source,
        "target_table": target_full,
        "source_table": source_full,
        "summary": {"total": len(rules), "by_type": by_type},
    }


# ---------------------------------------------------------------------------
# dq-trend-methods-v1: user-selectable change / anomaly detection
# ---------------------------------------------------------------------------
# Pure Python (no numpy). Each method scores every day of the visible window
# against a reference built only from data *before* that day (plus an
# optional history lookback fetched ahead of the window), and returns per-day
# flags with direction, severity, the expected band and a plain reason.
#
# Polarity: for DQ error counts / reject rates a *rise* is bad and a *fall* is
# good. The service only reports direction; the UI maps rise -> bad colour,
# fall -> ok colour, inside band -> brand colour.

TREND_METHODS: List[Dict[str, Any]] = [
    {
        "id": "robust_z",
        "label": "Robust z-score (median / MAD)",
        "short": "Robust z-score",
        "summary": "Compares each day with the median of the previous days, scaled by the "
                   "median absolute deviation, so one huge spike in the history doesn't hide the next one.",
        "how_to_read": "The dashed line is the trailing median; the shaded band is median ± k × robust σ "
                       "(1.4826 × MAD). Bars outside the band are flagged. A robust z above 3.5 is the "
                       "classic Iglewicz-Hoaglin outlier cut-off.",
        "best_for": "Default choice. Noisy data with occasional big spikes.",
        "params": ["k", "baseline_days"], "k_options": [2.5, 3.5], "k_default": 3.5,
    },
    {
        "id": "rolling_sigma",
        "label": "Rolling mean ± kσ",
        "short": "Rolling mean ± kσ",
        "summary": "Compares each day with the average of the previous days; flags days more than k "
                   "standard deviations away.",
        "how_to_read": "The dashed line is the trailing mean; the band is mean ± k × σ. k = 2 catches more "
                       "(about 1 day in 20 by chance), k = 3 only the clear breaks (about 1 in 370). "
                       "Big past spikes widen the band, so later spikes can slip through.",
        "best_for": "Fairly stable series without extreme outliers.",
        "params": ["k", "baseline_days"], "k_options": [2.0, 3.0], "k_default": 3.0,
    },
    {
        "id": "iqr",
        "label": "IQR / Tukey fences",
        "short": "IQR fences",
        "summary": "Uses the middle 50% of recent days (Q1 to Q3). Days beyond 1.5 × IQR outside that "
                   "range are flagged; beyond 3 × IQR is severe.",
        "how_to_read": "The band runs from Q1 − 1.5 × IQR to Q3 + 1.5 × IQR (Tukey's fences, as in a box "
                       "plot). The dashed line is the median. No assumption that the data is bell-shaped.",
        "best_for": "Skewed counts where a few days are much larger than the rest.",
        "params": ["k", "baseline_days"], "k_options": [1.5, 3.0], "k_default": 1.5,
    },
    {
        "id": "ewma",
        "label": "EWMA control chart",
        "short": "EWMA",
        "summary": "Smooths the series with an exponentially weighted moving average and flags when the "
                   "smoothed level leaves its control limits. Good at small but lasting shifts.",
        "how_to_read": "The solid line is the smoothed level (EWMA, λ weights today vs the past). The band is "
                       "the control limits around the centre line. One wild day barely moves it; a "
                       "persistent change walks it out of the band. Days more than 6σ out are capped "
                       "before smoothing so a single extreme day can't dominate for weeks.",
        "best_for": "Spotting a gradual drift or a new, slightly higher normal.",
        "params": ["k", "lam"], "k_options": [2.7, 3.0], "k_default": 3.0,
    },
    {
        "id": "seasonal",
        "label": "Day-of-week baseline",
        "short": "Day of week",
        "summary": "Compares each day with the median of the same weekday in previous weeks, so quiet "
                   "weekends and busy Mondays aren't flagged just for being themselves.",
        "how_to_read": "The dashed line is what that weekday usually looks like (median of the last 4 "
                       "same weekdays); the band is ± k × their spread. A Monday is only flagged when it "
                       "is unusual for a Monday.",
        "best_for": "Data with a weekly rhythm (weekend dips, Monday catch-up loads).",
        "params": ["k"], "k_options": [2.0, 3.0], "k_default": 3.0,
    },
    {
        "id": "pct_change",
        "label": "Percent change",
        "short": "Percent change",
        "summary": "Flags days that moved more than a set percentage versus the previous day or versus "
                   "the recent median. Simple and easy to explain.",
        "how_to_read": "The dashed line is the comparison value (previous day or trailing median); the band "
                       "is ± the threshold. Small absolute moves (a handful of rows) are ignored even if "
                       "the percentage is large.",
        "best_for": "Business thresholds such as \"tell me when errors double\".",
        "params": ["pct", "compare", "baseline_days"], "k_options": [], "k_default": None,
    },
    {
        "id": "spc",
        "label": "SPC rules (Western Electric / Nelson)",
        "short": "SPC rules",
        "summary": "An individuals control chart with the standard run rules: one point beyond 3σ, 2 of 3 "
                   "beyond 2σ, 4 of 5 beyond 1σ, 8 in a row on one side, 6 in a row trending.",
        "how_to_read": "The dashed line is the centre (mean of the baseline period); dotted lines mark 1σ and "
                       "2σ, the band edge is 3σ (σ from the average moving range). Each flagged day names "
                       "the rule that fired, which tells you whether it is a one-off or a sustained shift.",
        "best_for": "Separating one-off blips from real process changes.",
        "params": ["baseline_days"], "k_options": [], "k_default": None,
    },
]
DEFAULT_METHOD = "robust_z"
_METHODS_BY_ID = {m["id"]: m for m in TREND_METHODS}
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MIN_REF = 7                      # days of reference needed before a day is scored


def list_trend_methods() -> List[Dict[str, Any]]:
    """Catalogue for the UI method picker (GET /dq-trending/methods)."""
    return [dict(m) for m in TREND_METHODS]


def validate_trend_params(method: Optional[str] = None, metric: Optional[str] = None,
                          k: Optional[float] = None, baseline_days: Optional[int] = None,
                          pct: Optional[float] = None, compare: Optional[str] = None,
                          lam: Optional[float] = None) -> Dict[str, Any]:
    """Normalise + validate method parameters; ValueError on bad input."""
    m = (method or DEFAULT_METHOD).strip().lower()
    if m not in _METHODS_BY_ID:
        raise ValueError(f"Unknown method '{method}'. Use one of: " + ", ".join(_METHODS_BY_ID))
    met = (metric or "errors").strip().lower()
    if met not in ("errors", "err_pct"):
        raise ValueError("metric must be 'errors' or 'err_pct'")
    cmp_ = (compare or "baseline").strip().lower()
    if cmp_ not in ("previous", "baseline"):
        raise ValueError("compare must be 'previous' or 'baseline'")
    kk = _METHODS_BY_ID[m]["k_default"] if k is None else float(k)
    if kk is not None and not (0.5 <= kk <= 10):
        raise ValueError("k must be between 0.5 and 10")
    bd = 28 if baseline_days is None else int(baseline_days)
    if not (7 <= bd <= 180):
        raise ValueError("baseline_days must be between 7 and 180")
    pp = 50.0 if pct is None else float(pct)
    if not (1 <= pp <= 1000):
        raise ValueError("pct must be between 1 and 1000")
    ll = 0.25 if lam is None else float(lam)
    if not (0.05 <= ll <= 1.0):
        raise ValueError("lam must be between 0.05 and 1")
    return {"method": m, "metric": met, "k": kk, "baseline_days": bd,
            "pct": pp, "compare": cmp_, "lam": ll}


# ----------------------------------------------------------------- stats helpers

def _median(xs: List[float]) -> float:
    s = sorted(xs)
    n = len(s)
    if n == 0:
        return 0.0
    mid = n // 2
    return float(s[mid]) if n % 2 else (s[mid - 1] + s[mid]) / 2.0


def _quantile(xs: List[float], q: float) -> float:
    """Linear-interpolated quantile (same as numpy's default)."""
    s = sorted(xs)
    if not s:
        return 0.0
    pos = (len(s) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def _mean(xs: List[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _stdev(xs: List[float]) -> float:
    """Sample standard deviation (n - 1)."""
    n = len(xs)
    if n < 2:
        return 0.0
    m = _mean(xs)
    return (sum((x - m) ** 2 for x in xs) / (n - 1)) ** 0.5


def _robust_sd(xs: List[float]) -> float:
    """1.4826 × MAD; falls back to 1.2533 × mean absolute deviation when the
    MAD is 0 (more than half the values identical, e.g. many zero days)."""
    if not xs:
        return 0.0
    med = _median(xs)
    dev = [abs(x - med) for x in xs]
    mad = _median(dev)
    if mad > 0:
        return 1.4826 * mad
    return 1.2533 * _mean(dev)


def _mr_sigma(xs: List[float]) -> float:
    """σ for an individuals chart: average moving range / d2 (1.128)."""
    mrs = [abs(b - a) for a, b in zip(xs, xs[1:])]
    return (_mean(mrs) / 1.128) if mrs else 0.0


def _floor(metric: str) -> float:
    """Smallest spread we allow (1 row, or 0.01 percentage points)."""
    return 0.01 if metric == "err_pct" else 1.0


def _fmt_val(v: Optional[float], metric: str) -> str:
    if v is None:
        return "-"
    if metric == "err_pct":
        return f"{v:.2f}%"
    if abs(v - round(v)) < 1e-9 or abs(v) >= 100:
        return f"{int(round(v)):,}"
    return f"{v:,.1f}"


def _metric_value(p: Dict[str, Any], metric: str) -> Optional[float]:
    if metric == "err_pct":
        v = p.get("err_pct")
        if v is None:
            t, e = p.get("total"), p.get("errors")
            if isinstance(t, (int, float)) and t > 0 and isinstance(e, (int, float)):
                v = e / t * 100.0
        return None if v is None else float(v)
    v = p.get("errors")
    return None if v is None else float(v)


def _noun(metric: str) -> str:
    return "Reject rate" if metric == "err_pct" else "Errors"


def _vs(x: float, e: Optional[float], ref: str, metric: str) -> str:
    """'3.4× the 28-day median of 250' / '72% below the ...'."""
    if e is None:
        return ""
    ev = _fmt_val(e, metric)
    if e > 0:
        r = x / e
        if r >= 1.5:
            return f"{r:.1f}× the {ref} of {ev}"
        if x == 0:
            return f"none against the {ref} of {ev}"
        if r <= 0.67:
            return f"{(1 - r) * 100:.0f}% below the {ref} of {ev}"
        return f"{(r - 1) * 100:+.0f}% vs the {ref} of {ev}"
    return f"against a {ref} of 0"


def _band_clause(flag: Optional[str], lower: Optional[float], upper: Optional[float],
                 metric: str) -> str:
    if flag == "rise" and upper is not None:
        return f" — above the upper band {_fmt_val(upper, metric)}"
    if flag == "fall" and lower is not None:
        return f" — below the lower band {_fmt_val(lower, metric)}"
    if lower is not None and upper is not None:
        return f" — inside the expected band {_fmt_val(lower, metric)}–{_fmt_val(upper, metric)}"
    return ""


def _pt(day: str, x: Optional[float]) -> Dict[str, Any]:
    return {"day": day, "value": x, "expected": None, "lower": None, "upper": None,
            "stat": None, "flag": None, "severity": None, "score": None,
            "rule": None, "reason": None}


def _r(v: Optional[float], nd: int = 3) -> Optional[float]:
    if v is None or (isinstance(v, float) and (_math.isnan(v) or _math.isinf(v))):
        return None
    return round(v, nd)


# ----------------------------------------------------------------- the methods

def _band_method(vals, days, start, metric, W, center_spread, ref_label, score_label,
                 clip_low=True):
    """Shared engine for trailing-reference band methods.

    center_spread(ref) -> (expected, lower, upper, score_fn) or None.
    """
    out = []
    for j in range(start, len(vals)):
        x = vals[j]
        p = _pt(days[j], x)
        out.append(p)
        if x is None:
            p["reason"] = "No value for this day."
            continue
        ref = [v for v in vals[max(0, j - W):j] if v is not None]
        if len(ref) < MIN_REF:
            p["reason"] = (f"Not enough history before this day to set a baseline "
                           f"(need {MIN_REF} days, have {len(ref)}).")
            continue
        res = center_spread(ref, x)
        expected, lower, upper, score, high_lo, high_hi = res
        if clip_low and lower is not None:
            lower = max(0.0, lower)
        flag = "rise" if x > upper else ("fall" if x < lower else None)
        sev = None
        if flag == "rise":
            sev = "high" if x > high_hi else "medium"
        elif flag == "fall":
            sev = "high" if (x < high_lo) or (high_lo <= 0 < expected and x <= 0) else "medium"
        p.update(expected=_r(expected), lower=_r(lower), upper=_r(upper),
                 score=_r(score, 2), flag=flag, severity=sev)
        p["reason"] = (f"{_noun(metric)} {_fmt_val(x, metric)}, "
                       f"{_vs(x, expected, ref_label, metric)} "
                       f"({score_label} = {score:+.1f}){_band_clause(flag, lower, upper, metric)}.")
    return out


def _m_rolling_sigma(vals, days, start, metric, P):
    k, W, fl = P["k"], P["baseline_days"], _floor(metric)

    def cs(ref, x):
        m, sd = _mean(ref), max(_stdev(ref), fl)
        z = (x - m) / sd
        return m, m - k * sd, m + k * sd, z, m - 1.5 * k * sd, m + 1.5 * k * sd
    return _band_method(vals, days, start, metric, W, cs, f"{W}-day mean", "z")


def _m_robust_z(vals, days, start, metric, P):
    k, W, fl = P["k"], P["baseline_days"], _floor(metric)

    def cs(ref, x):
        med, rsd = _median(ref), max(_robust_sd(ref), fl)
        z = (x - med) / rsd
        return med, med - k * rsd, med + k * rsd, z, med - 1.5 * k * rsd, med + 1.5 * k * rsd
    return _band_method(vals, days, start, metric, W, cs, f"{W}-day median", "robust z")


def _m_iqr(vals, days, start, metric, P):
    k, W, fl = P["k"], P["baseline_days"], _floor(metric)

    def cs(ref, x):
        q1, q3, med = _quantile(ref, 0.25), _quantile(ref, 0.75), _median(ref)
        iqr = max(q3 - q1, fl)
        score = (x - q3) / iqr if x > q3 else ((x - q1) / iqr if x < q1 else 0.0)
        far = max(3.0, 2 * k)
        return med, q1 - k * iqr, q3 + k * iqr, score, q1 - far * iqr, q3 + far * iqr
    return _band_method(vals, days, start, metric, W, cs, f"{W}-day median",
                        "IQR distance")


def _m_seasonal(vals, days, start, metric, P):
    k, fl = P["k"], _floor(metric)
    out = []
    for j in range(start, len(vals)):
        x = vals[j]
        p = _pt(days[j], x)
        out.append(p)
        if x is None:
            p["reason"] = "No value for this day."
            continue
        same = [vals[j - 7 * w] for w in range(1, 5) if j - 7 * w >= 0 and vals[j - 7 * w] is not None]
        try:
            wd = _WEEKDAYS[datetime.strptime(days[j][:10], "%Y-%m-%d").weekday()]
        except ValueError:
            wd = "weekday"
        if len(same) < 2:
            p["reason"] = (f"Not enough earlier {wd}s to compare with "
                           f"(need 2, have {len(same)}).")
            continue
        exp = _median(same)
        spread = max(_robust_sd(same), 0.1 * abs(exp), fl)
        lower, upper = max(0.0, exp - k * spread), exp + k * spread
        z = (x - exp) / spread
        flag = "rise" if x > upper else ("fall" if x < lower else None)
        sev = None
        if flag:
            sev = "high" if abs(z) >= 1.5 * k or (flag == "fall" and x == 0) else "medium"
        p.update(expected=_r(exp), lower=_r(lower), upper=_r(upper), score=_r(z, 2),
                 flag=flag, severity=sev)
        p["reason"] = (f"{wd} {_noun(metric).lower()} {_fmt_val(x, metric)}, "
                       f"{_vs(x, exp, f'usual {wd} (median of last {len(same)})', metric)} "
                       f"(z = {z:+.1f}){_band_clause(flag, lower, upper, metric)}.")
    return out


def _m_pct_change(vals, days, start, metric, P):
    pct, W, cmp_ = P["pct"], P["baseline_days"], P["compare"]
    min_delta = 0.05 if metric == "err_pct" else 5.0
    out = []
    for j in range(start, len(vals)):
        x = vals[j]
        p = _pt(days[j], x)
        out.append(p)
        if x is None:
            p["reason"] = "No value for this day."
            continue
        if cmp_ == "previous":
            prev = next((vals[i] for i in range(j - 1, -1, -1) if vals[i] is not None), None)
            ref, ref_label = prev, "previous day"
            if ref is None:
                p["reason"] = "No previous day to compare with."
                continue
        else:
            refs = [v for v in vals[max(0, j - W):j] if v is not None]
            if len(refs) < MIN_REF:
                p["reason"] = (f"Not enough history before this day to set a baseline "
                               f"(need {MIN_REF} days, have {len(refs)}).")
                continue
            ref, ref_label = _median(refs), f"{W}-day median"
        lower, upper = max(0.0, ref * (1 - pct / 100.0)), ref * (1 + pct / 100.0)
        delta = x - ref
        change = (delta / ref * 100.0) if ref > 0 else (_math.inf if x > 0 else 0.0)
        flag = None
        if abs(delta) >= min_delta:
            if change > pct:
                flag = "rise"
            elif change < -pct:
                flag = "fall"
        sev = None
        if flag == "rise":
            sev = "high" if change >= 2 * pct else "medium"
        elif flag == "fall":
            sev = "high" if change <= -min(2 * pct, 90.0) else "medium"
        p.update(expected=_r(ref), lower=_r(lower), upper=_r(upper),
                 score=_r(change, 1), flag=flag, severity=sev)
        ch_txt = "up from zero" if _math.isinf(change) else f"{change:+.0f}%"
        if flag:
            tail = f" — beyond the ±{pct:g}% threshold"
        elif abs(delta) < min_delta and abs(change) > pct:
            tail = f" — a change of only {_fmt_val(abs(delta), metric)}, ignored as noise"
        else:
            tail = f" — within the ±{pct:g}% threshold"
        p["reason"] = (f"{_noun(metric)} {_fmt_val(x, metric)}, {ch_txt} vs the {ref_label} "
                       f"({_fmt_val(ref, metric)}){tail}.")
    return out


def _phase_one(vals, start, metric):
    """(values, basis text) used to set fixed limits for EWMA / SPC."""
    hist = [v for v in vals[:start] if v is not None]
    if len(hist) >= 8:
        return hist, f"limits set from the {len(vals[:start])} days before the window"
    allv = [v for v in vals if v is not None]
    return allv, "limits set from the window itself (no earlier history available)"


def _m_ewma(vals, days, start, metric, P):
    lam, L, fl = P["lam"], P["k"], _floor(metric)
    base, basis = _phase_one(vals, start, metric)
    out = []
    if len(base) < 4:
        for j in range(start, len(vals)):
            p = _pt(days[j], vals[j])
            p["reason"] = "Not enough data to set control limits (need 4 days)."
            out.append(p)
        return out, basis, None
    mu = _mean(base)
    sigma = max(_mr_sigma(base), fl)
    z = mu
    t = 0
    for j, x in enumerate(vals):
        if x is not None:
            t += 1
            # cap extreme days at ±6σ before smoothing so one 30× spike can't
            # hold the EWMA outside its limits for weeks (robust EWMA)
            xc = min(max(x, mu - 6 * sigma), mu + 6 * sigma)
            z = lam * xc + (1 - lam) * z
        if j < start:
            continue
        p = _pt(days[j], x)
        out.append(p)
        if x is None or t == 0:
            p["reason"] = "No value for this day."
            continue
        half = L * sigma * (lam / (2 - lam) * (1 - (1 - lam) ** (2 * t))) ** 0.5
        lower, upper = max(0.0, mu - half), mu + half
        asym = sigma * (lam / (2 - lam)) ** 0.5
        score = (z - mu) / asym if asym > 0 else 0.0
        flag = "rise" if z > upper else ("fall" if z < lower else None)
        sev = None
        if flag:
            sev = "high" if abs(z - mu) >= 1.5 * half else "medium"
        p.update(expected=_r(mu), lower=_r(lower), upper=_r(upper), stat=_r(z),
                 score=_r(score, 2), flag=flag, severity=sev)
        where = (f"above the upper control limit {_fmt_val(upper, metric)}" if flag == "rise" else
                 f"below the lower control limit {_fmt_val(lower, metric)}" if flag == "fall" else
                 f"inside the control limits {_fmt_val(lower, metric)}–{_fmt_val(upper, metric)}")
        p["reason"] = (f"Smoothed level {_fmt_val(z, metric)} (EWMA, λ = {lam:g}) is {where}; "
                       f"centre line {_fmt_val(mu, metric)}, today's raw value {_fmt_val(x, metric)} "
                       f"(EWMA z = {score:+.1f}).")
    return out, basis, {"center": _r(mu), "sigma": _r(sigma)}


_SPC_RULES = {
    "R1": "Rule 1: one point beyond 3σ",
    "R2": "Rule 2: 2 of 3 points beyond 2σ on the same side",
    "R3": "Rule 3: 4 of 5 points beyond 1σ on the same side",
    "R4": "Rule 4: 8 points in a row on one side of the centre line",
    "R5": "Trend rule: 6 points in a row steadily {dir}",
}


def _m_spc(vals, days, start, metric, P):
    fl = _floor(metric)
    base, basis = _phase_one(vals, start, metric)
    out = []
    if len(base) < 4:
        for j in range(start, len(vals)):
            p = _pt(days[j], vals[j])
            p["reason"] = "Not enough data to set control limits (need 4 days)."
            out.append(p)
        return out, basis, None
    mu = _mean(base)
    sd = max(_mr_sigma(base), fl)

    def zone(v):
        return (v - mu) / sd

    for j in range(start, len(vals)):
        x = vals[j]
        p = _pt(days[j], x)
        out.append(p)
        if x is None:
            p["reason"] = "No value for this day."
            continue
        zx = zone(x)
        side = 1 if zx > 0 else (-1 if zx < 0 else 0)
        fired: List[Tuple[str, int]] = []

        def last(n):
            w = vals[max(0, j - n + 1):j + 1]
            return w if len(w) == n and all(v is not None for v in w) else None

        if abs(zx) > 3:
            fired.append(("R1", side))
        w3 = last(3)
        if w3 and abs(zx) > 2 and sum(1 for v in w3 if zone(v) * side > 2) >= 2:
            fired.append(("R2", side))
        w5 = last(5)
        if w5 and abs(zx) > 1 and sum(1 for v in w5 if zone(v) * side > 1) >= 4:
            fired.append(("R3", side))
        w8 = last(8)
        if w8 and side != 0 and all(zone(v) * side > 0 for v in w8):
            fired.append(("R4", side))
        w6 = last(6)
        if w6:
            if all(b > a for a, b in zip(w6, w6[1:])):
                fired.append(("R5", 1))
            elif all(b < a for a, b in zip(w6, w6[1:])):
                fired.append(("R5", -1))
        lower, upper = max(0.0, mu - 3 * sd), mu + 3 * sd
        p.update(expected=_r(mu), lower=_r(lower), upper=_r(upper), score=_r(zx, 2))
        if not fired:
            p["reason"] = (f"{_noun(metric)} {_fmt_val(x, metric)} is {abs(zx):.1f}σ "
                           f"{'above' if zx >= 0 else 'below'} the centre line "
                           f"{_fmt_val(mu, metric)}; no SPC rule fired.")
            continue
        code, d = fired[0]
        p["flag"] = "rise" if d > 0 else "fall"
        p["severity"] = "high" if code == "R1" or len(fired) >= 2 else "medium"
        names = [(_SPC_RULES[c].format(dir="rising" if dd > 0 else "falling")) for c, dd in fired]
        p["rule"] = names[0]
        p["rules"] = names
        p["reason"] = (f"{_noun(metric)} {_fmt_val(x, metric)} ({zx:+.1f}σ from the centre line "
                       f"{_fmt_val(mu, metric)}). " + "; ".join(names) + ".")
    return out, basis, {"center": _r(mu), "sigma": _r(sd),
                        "lines": [{"y": _r(mu + s * sd), "label": f"{'+' if s > 0 else '−'}{abs(s)}σ"}
                                  for s in (-2, -1, 1, 2) if mu + s * sd >= 0]}


# ----------------------------------------------------------------- summary

def _what_to_do(method: str, pts: List[Dict[str, Any]], rises, falls, latest,
                weekday_cluster: Optional[str]) -> List[str]:
    tips: List[str] = []
    if latest and latest.get("flag") == "rise":
        tips.append("The latest day is above the expected band. Click its bar to open sample rows, "
                    "see which error code leads the breakdown, and look for an upstream change "
                    "(new source file, schema change, late reference data).")
    elif rises:
        tips.append("Earlier rises have settled back into the band. Open those days' sample rows to "
                    "confirm whether they were one-offs (a re-run, a backfill, a bad file) and note the cause.")
    if any((p.get("rule") or "").startswith(("Rule 4", "Trend")) for p in rises):
        tips.append("A run rule fired, which points to a sustained change rather than a blip: compare "
                    "the first flagged day with recent deployments or config changes.")
    if weekday_cluster and method != "seasonal":
        tips.append(f"Most flags fall on {weekday_cluster}s. Switch to the day-of-week method to see "
                    "whether those days are unusual for that weekday or just normal weekly rhythm.")
    if falls:
        tips.append("Falls are usually good news (a fix or a cleaner source). Make sure a drop isn't "
                    "caused by a disabled rule or a smaller load: check Load trending for the same days.")
    if not rises and not falls:
        tips.append("Nothing unusual for this method and setting. If you expected a change, try a "
                    "more sensitive setting (a lower k) or a method that suits the data's shape.")
    return tips[:3]


def _summarise(method: str, metric: str, pts: List[Dict[str, Any]]) -> Dict[str, Any]:
    rises = [p for p in pts if p["flag"] == "rise"]
    falls = [p for p in pts if p["flag"] == "fall"]
    flagged = rises + falls
    scored = [p for p in pts if p["expected"] is not None]

    def strength(p):
        return (1 if p["severity"] == "high" else 0,
                abs(p["score"]) if p["score"] is not None else 1e9)
    strongest = max(flagged, key=strength) if flagged else None
    latest = next((p for p in reversed(pts) if p["value"] is not None), None)

    # weekday clustering
    wd_counts: Dict[str, int] = {}
    for p in flagged:
        try:
            wd = _WEEKDAYS[datetime.strptime(p["day"][:10], "%Y-%m-%d").weekday()]
        except ValueError:
            continue
        wd_counts[wd] = wd_counts.get(wd, 0) + 1
    cluster = None
    if len(flagged) >= 3 and wd_counts:
        wd, n = max(wd_counts.items(), key=lambda kv: kv[1])
        if n >= 2 and n / len(flagged) >= 0.5:
            cluster = wd

    # overall direction: last-7 median vs first-7 median of the window
    vals = [p["value"] for p in pts if p["value"] is not None]
    trend = {"direction": "flat", "pct": 0.0, "text": "Not enough days to judge the overall direction."}
    if len(vals) >= 14:
        a, b = _median(vals[:7]), _median(vals[-7:])
        chg = ((b - a) / a * 100.0) if a > 0 else (100.0 if b > 0 else 0.0)
        direction = "rising" if chg > 10 else ("falling" if chg < -10 else "flat")
        word = {"rising": "trending up (worse)", "falling": "trending down (better)",
                "flat": "broadly flat"}[direction]
        trend = {"direction": direction, "pct": round(chg, 1),
                 "text": (f"{_noun(metric)} are {word}: the last 7 days' median "
                          f"({_fmt_val(b, metric)}) is {abs(chg):.0f}% "
                          f"{'above' if chg >= 0 else 'below'} the first 7 days' ({_fmt_val(a, metric)}).")}

    n = len(pts)
    if flagged:
        parts = []
        if rises:
            parts.append(f"{len(rises)} rise{'s' if len(rises) != 1 else ''}")
        if falls:
            parts.append(f"{len(falls)} fall{'s' if len(falls) != 1 else ''}")
        headline = f"{' and '.join(parts)} flagged in {n} days"
    else:
        headline = f"No unusual days in {n} days"

    reasoning: List[str] = []
    if strongest:
        reasoning.append(f"Strongest finding ({strongest['day']}): {strongest['reason']}")
    if latest:
        if latest["flag"]:
            reasoning.append(f"The latest day ({latest['day']}) is flagged as a {latest['flag']}.")
        elif latest["expected"] is not None:
            reasoning.append(f"The latest day ({latest['day']}) is inside the expected band.")
    if cluster:
        reasoning.append(f"{wd_counts[cluster]} of {len(flagged)} flagged days fall on a {cluster}.")
    if len(scored) < n:
        reasoning.append(f"{n - len(scored)} day(s) could not be scored for lack of history.")
    reasoning.append(trend["text"])

    return {
        "rises": len(rises), "falls": len(falls), "flagged": len(flagged),
        "high": sum(1 for p in flagged if p["severity"] == "high"),
        "scored_days": len(scored), "days": n,
        "headline": headline,
        "strongest": strongest,
        "latest": latest,
        "weekday_cluster": cluster,
        "trend": trend,
        "reasoning": reasoning,
        "what_to_do": _what_to_do(method, pts, rises, falls, latest, cluster),
    }


def analyze_trend(series: List[Dict[str, Any]],
                  history: Optional[List[Dict[str, Any]]] = None,
                  method: Optional[str] = None, metric: Optional[str] = None,
                  k: Optional[float] = None, baseline_days: Optional[int] = None,
                  pct: Optional[float] = None, compare: Optional[str] = None,
                  lam: Optional[float] = None) -> Dict[str, Any]:
    """Run one detection method over ``series`` (the visible window).

    ``history`` is the run of days immediately before the window (same point
    shape: day/errors/total[/err_pct]); it only feeds baselines and is never
    flagged. Returns the ``analysis`` block (see module notes) and does not
    mutate its inputs.
    """
    P = validate_trend_params(method, metric, k, baseline_days, pct, compare, lam)
    m, met = P["method"], P["metric"]
    hist = list(history or [])
    allp = hist + list(series)
    vals = [_metric_value(p, met) for p in allp]
    days = [str(p.get("day")) for p in allp]
    start = len(hist)
    basis = None
    extra = None
    if m == "rolling_sigma":
        pts = _m_rolling_sigma(vals, days, start, met, P)
    elif m == "robust_z":
        pts = _m_robust_z(vals, days, start, met, P)
    elif m == "iqr":
        pts = _m_iqr(vals, days, start, met, P)
    elif m == "seasonal":
        pts = _m_seasonal(vals, days, start, met, P)
    elif m == "pct_change":
        pts = _m_pct_change(vals, days, start, met, P)
    elif m == "ewma":
        pts, basis, extra = _m_ewma(vals, days, start, met, P)
    else:
        pts, basis, extra = _m_spc(vals, days, start, met, P)
    if basis is None:
        basis = ("each day compared with the same weekday in the previous 4 weeks" if m == "seasonal"
                 else "each day compared with the previous day" if (m == "pct_change" and P["compare"] == "previous")
                 else f"each day compared with the {P['baseline_days']} days before it")
    meta = _METHODS_BY_ID[m]
    params = {"k": P["k"], "baseline_days": P["baseline_days"]}
    if m == "pct_change":
        params = {"pct": P["pct"], "compare": P["compare"], "baseline_days": P["baseline_days"]}
    elif m == "ewma":
        params = {"lam": P["lam"], "k": P["k"]}
    elif m == "spc":
        params = {"baseline_days": P["baseline_days"]}
    elif m == "seasonal":
        params = {"k": P["k"]}
    return {
        "method": m,
        "method_label": meta["label"],
        "method_summary": meta["summary"],
        "how_to_read": meta["how_to_read"],
        "metric": met,
        "metric_label": "reject rate (%)" if met == "err_pct" else "rejected rows",
        "polarity": "higher_is_worse",
        "colour_semantics": {
            "rise": "bad — more rejected rows than expected",
            "fall": "good — fewer rejected rows than expected",
            "inside": "neutral — inside the expected band",
        },
        "params": params,
        "basis": basis,
        "history_days": start,
        "has_stat_line": m == "ewma",
        "control": extra,
        "points": pts,
        "summary": _summarise(m, met, pts),
    }


def merge_analysis_into_series(series: List[Dict[str, Any]], analysis: Dict[str, Any]) -> None:
    """Copy per-day method fields onto the series points (additive keys)."""
    by_day = {p["day"]: p for p in analysis.get("points", [])}
    for s in series:
        a = by_day.get(s.get("day"))
        if not a:
            continue
        for key in ("expected", "lower", "upper", "stat", "flag", "severity",
                    "score", "rule", "reason"):
            s[key] = a.get(key)
