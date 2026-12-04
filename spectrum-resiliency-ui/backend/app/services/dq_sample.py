"""
DQ Sample runner — execute the saved CONFIG_JSON.dq_sql against a window of
source data, capped to a sample size, and aggregate the failures by
ERROR_CODE.

Why use the saved dq_sql rather than re-evaluating rules in Python:
  - The dq_sql is already the canonical, production-equivalent SQL that
    runs at scheduled execution time. Testing against it gives an exact
    preview of what the real run will produce.
  - It supports rule types (uniqueness via window functions, multi-column
    duplicate detection, complex CASE expressions) that are awkward to
    re-implement row-by-row in Python.

Trade-off: if the saved CONFIG_JSON has no dq_sql (config was never saved),
we return a 400 with a clear "save first" message. The router translates
that to the user.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, List, Optional

from ..database import get_connection
from ..utils.logger import get_logger
from .sql_safety import (
    SqlSafetyError, assert_not_sensitive, clear_call_timeout, guard_select_only,
    set_call_timeout, validate_identifier,
)

log = get_logger("dq-sample")

SYNC_CALL_TIMEOUT_MS = 120_000       # POST /dq-sample (proxy times out ~60-120 s anyway)
JOB_CALL_TIMEOUT_MS = 15 * 60_000    # background job


def _conn(connection: Optional[str] = None):
    return get_connection(connection=connection or None)


def _parse_date(v) -> Optional[dt.date]:
    if v is None or v == "":
        return None
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y-%m-%dT%H:%M:%S"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Cannot parse date: {v!r}")



# v43-date-column: surgical rewrite of the saved dq_sql's WHERE-clause
# window column. The dq_sql_generator emits exactly this pattern:
#     WHERE <alias>.<window_col> >= :window_start
#       AND <alias>.<window_col> < :window_end
# We rewrite ONLY the bound-parameter sites so CASE-WHEN predicates
# inside the inner SELECT (which compare the data being validated)
# are never touched.
_WIN_START_RE = re.compile(
    r"(\b[A-Z_][A-Z0-9_]*)\.([A-Z_][A-Z0-9_]*)(\s*>=\s*:window_start\b)",
    re.IGNORECASE,
)
_WIN_END_RE = re.compile(
    r"(\b[A-Z_][A-Z0-9_]*)\.([A-Z_][A-Z0-9_]*)(\s*<\s*:window_end\b)",
    re.IGNORECASE,
)


def _rewrite_window_column(sql: str, new_col):
    """Swap window column at the binds. No-op if new_col is falsy or matches."""
    if not new_col:
        return sql
    nc = str(new_col).strip().upper()
    if not nc:
        return sql
    m = _WIN_START_RE.search(sql)
    if m and m.group(2).upper() == nc:
        return sql
    sql = _WIN_START_RE.sub(lambda m: f"{m.group(1)}.{nc}{m.group(3)}", sql)
    sql = _WIN_END_RE.sub(lambda m: f"{m.group(1)}.{nc}{m.group(3)}", sql)
    return sql

def _json_value(val: Any) -> Any:
    if hasattr(val, "read"):
        try:
            val = val.read()
        except Exception:                                     # noqa: BLE001
            return None
    if hasattr(val, "isoformat"):
        return val.isoformat()
    if isinstance(val, (bytes, bytearray)):
        try:
            return val.decode("utf-8", errors="replace")
        except Exception:                                     # noqa: BLE001
            return val.hex()
    return val


def _fetch_rows(connection: Optional[str], sql: str, params: Dict[str, Any],
                call_timeout_ms: int) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with _conn(connection) as cn:
        set_call_timeout(cn, call_timeout_ms)
        try:
            with cn.cursor() as cur:
                cur.execute(sql, params)
                cols = [d[0] for d in (cur.description or [])]
                for r in cur.fetchall():
                    rows.append({c: _json_value(v) for c, v in zip(cols, r)})
        finally:
            clear_call_timeout(cn)
    return rows


def run_dq_on_sample(
    payload: Dict[str, Any],
    window_start: Optional[str] = None,
    window_end: Optional[str] = None,
    sample_size: int = 1000,
    connection: Optional[str] = None,
    date_column: Optional[str] = None,    # v34
    call_timeout_ms: int = SYNC_CALL_TIMEOUT_MS,
) -> Dict[str, Any]:
    """
    Execute payload['dq_sql'] over [window_start, window_end] capped at
    sample_size rows. Aggregate by ERROR_CODE.

    dq-sample-hardening-v2: source schema/table/date column are validated,
    the auth tables are refused, the final SQL (generated or supplied) must
    pass sql_safety.guard_select_only, and the statement has a call timeout.
    """
    # v30 — accept both nested `source.*` (Ora2S3-style payloads) and the
    # flat `source_schema` / `source_table` / `source_system` shape used by
    # the EH form. Prefer nested when present, fall back to flat.
    src = payload.get("source") or {}
    src_schema = (src.get("schema") or payload.get("source_schema") or "").upper()
    src_table  = (src.get("table")  or payload.get("source_table")  or "").upper()
    # v32 — Source has TWO related fields on EH configs:
    #   source_connection : the actual Oracle connection name (e.g. DEDW)
    #   source_system     : a logical label (e.g. EDW) — does NOT map to YAML
    # Use ONLY source_connection. source_system is informational and was
    # being mis-used by v27/v30 as a connection lookup, producing
    # 'Unknown connection EDW in env DEV' errors. If no connection is set,
    # get_connection(None) falls back to the current env's metadata DB.
    src_system = (
        src.get("connection")
        or payload.get("source_connection")
        or None
    )

    if not src_schema or not src_table:
        raise ValueError("Source schema and source table are required")
    src_schema = validate_identifier(src_schema, "source schema")
    src_table = validate_identifier(src_table, "source table")
    assert_not_sensitive(src_schema, src_table)
    if date_column:
        date_column = validate_identifier(date_column, "date column")

    # v31 — Generate DQ SQL fresh from current rules so preview reflects
    # what would actually be saved. No need to save first. Falls back to
    # saved dq_sql only if no rules are present (legacy round-trip).
    rules = payload.get("dq_rules") or []
    dq_sql = ""
    if rules:
        from . import dq_sql_generator
        # Match the exact call config_json_builder.py uses for save.
        src_alias = (
            payload.get("src_alias")
            or (payload.get("sp_load") or {}).get("src_alias")
            or "A"
        )
        target_obj = payload.get("target") or {}
        partition_key = (
            date_column                           # v34 — explicit override wins
            or payload.get("partition_key")
            or target_obj.get("partition_key")
            or "SNAPSHOT_DT"
        )
        # Rules may arrive as Pydantic objects or raw dicts (form vs API).
        rules_dump = []
        for r in rules:
            if isinstance(r, dict):
                rules_dump.append(r)
            elif hasattr(r, "model_dump"):
                rules_dump.append(r.model_dump())
            elif hasattr(r, "dict"):
                rules_dump.append(r.dict())
            elif hasattr(r, "__dict__"):
                rules_dump.append(dict(r.__dict__))
            else:
                rules_dump.append(r)
        try:
            dq_sql = dq_sql_generator.generate_dq_sql(
                source_schema=src_schema,
                source_table=src_table,
                src_alias=src_alias,
                rules=rules_dump,
                window_column=str(partition_key).upper(),
            )
        except Exception as exc:                                # noqa: BLE001
            log.exception("DQ SQL generation failed during preview")
            raise ValueError(
                f"Could not build DQ SQL from your current rules: {exc}. "
                f"Make sure each rule has its required fields filled in."
            )
    else:
        # No rules in the payload — last resort: use saved dq_sql if present.
        dq_sql = (payload.get("dq_sql") or "").strip()
        if not dq_sql:
            raise ValueError(
                "Add at least one DQ rule before previewing the sample."
            )

    # Strip any trailing semicolon: Oracle prepared statements reject them
    dq_sql = dq_sql.rstrip().rstrip(";").rstrip()

    # v43-date-column: if the user picked a different date column in
    # the dialog, swap the WHERE-clause window column. CASE-WHEN
    # predicates inside the inner SELECT are untouched.
    if date_column:
        dq_sql = _rewrite_window_column(dq_sql, date_column)

    # Wrap with ROWNUM cap. Oracle's optimiser can use this as a row-source
    # stop for simple plans; for plans with window functions (the common
    # uniqueness check pattern) it still scans the window first, but at
    # least we don't drag back millions of rows over the wire.
    sample_size = max(100, min(int(sample_size or 1000), 50_000))
    try:
        dq_sql = guard_select_only(dq_sql)
    except SqlSafetyError as exc:
        raise ValueError(f"DQ SQL rejected: {exc}") from exc
    wrapped = f"SELECT * FROM (\n{dq_sql}\n) WHERE ROWNUM <= :sample_size"

    # Default window: last 7 days. Frontend usually supplies one, but be
    # defensive — too-wide windows kill the query.
    end = _parse_date(window_end) or dt.date.today()
    start = _parse_date(window_start) or (end - dt.timedelta(days=7))
    if start > end:
        start, end = end, start

    params = {
        "window_start": start,
        "window_end":   end + dt.timedelta(days=1),     # exclusive upper bound
        "sample_size":  sample_size,
    }

    use_conn = connection or src_system

    try:
        rows = _fetch_rows(use_conn, wrapped, params, call_timeout_ms)
    except Exception:                                         # noqa: BLE001
        log.exception("DQ sample query failed")
        raise   # router turns this into a clean 500 with the Oracle error

    total = len(rows)
    failing_rows = [r for r in rows
                    if str(r.get("DQ_STATUS", "")).upper() == "F"]
    failing = len(failing_rows)
    passing = total - failing

    # Aggregate failures by error code. error_code is pipe-separated when
    # multiple checks fail on the same row.
    bucket_count: Dict[str, int] = {}
    bucket_example: Dict[str, str] = {}
    for r in failing_rows:
        code = r.get("ERROR_CODE") or "UNKNOWN"
        msg  = r.get("ERROR_MSG")  or ""
        for c in str(code).split("|"):
            c = c.strip()
            if not c:
                continue
            bucket_count[c] = bucket_count.get(c, 0) + 1
            if c not in bucket_example and msg:
                # First example message for this code
                first_msg_chunk = str(msg).split("|")[0].strip()
                bucket_example[c] = first_msg_chunk[:300]

    errors_by_code = sorted(
        ({"code": c, "count": n, "example": bucket_example.get(c)}
         for c, n in bucket_count.items()),
        key=lambda d: -d["count"],
    )

    # Cap the sample-failing-rows we return so the response stays small.
    sample_failing = failing_rows[:25]

    # v46-sample-passing: also return up to 25 passing rows so the UI's
    # 'Passed Rows' tab can show real samples, not just a count.
    passing_rows = [r for r in rows
                    if str(r.get("DQ_STATUS", "")).upper() != "F"]
    sample_passing = passing_rows[:25]
    return {
        "source": f"{src_schema}.{src_table}",
        "connection_used": use_conn,
        "window": {
            "start": start.isoformat(),
            "end":   end.isoformat(),
        },
        "sample_size_requested": sample_size,
        "rows_returned":         total,
        "failing":               failing,
        "passing":               passing,
        "fail_rate_pct":         round(failing / total * 100, 2) if total else 0.0,
        "errors_by_code":        errors_by_code,
        "sample_failing_rows":   sample_failing,
        "sample_passing_rows":   sample_passing,
    }
