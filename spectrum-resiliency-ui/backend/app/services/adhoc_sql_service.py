# ai-reliability-interactive-v1
# adhoc-sql-hardening-v2
"""
Ad-hoc SQL execution service (POST /ai-reliability/exec-sql).

Hard rules:
  - The SQL must pass ``sql_safety.guard_select_only``: a single SELECT /
    WITH statement, no DML / DDL / PL/SQL / DBMS_* / database links, no
    reference to the app's auth tables.
  - Rows are capped (default 1000, max 5000).
  - ``conn.call_timeout`` is 60 s so a runaway query cannot pin a pooled
    connection.
  - Every execution is logged with the caller's e-mail, env, connection,
    a SHA-256 of the SQL, runtime and row count.
  - Runtime errors are returned in ``error_message``; no exception escapes.

Authorisation (EDITOR in the target env) is enforced by the router.
"""
from __future__ import annotations

import datetime as dt
import decimal
import hashlib
import logging
import time
from typing import Any, Dict, List, Optional

from ..database import get_connection
from .sql_safety import SqlSafetyError, clear_call_timeout, guard_select_only, set_call_timeout

log = logging.getLogger("cox_eh.adhoc_sql")
audit_log = logging.getLogger("cox_eh.audit.adhoc_sql")

DEFAULT_LIMIT = 1000
HARD_CAP_ROWS = 5000
CALL_TIMEOUT_MS = 60_000


def _serialize_value(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (str, int, float)):
        return v
    if isinstance(v, decimal.Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray)):
        return v.hex()
    if hasattr(v, "read"):           # LOB
        try:
            data = v.read()
            return data.hex() if isinstance(data, (bytes, bytearray)) else data
        except Exception:            # noqa: BLE001
            return str(v)
    try:
        return str(v)
    except Exception:                # noqa: BLE001
        return repr(v)


def clamp_limit(fetch_limit: Optional[int]) -> int:
    try:
        limit = int(fetch_limit) if fetch_limit else DEFAULT_LIMIT
    except (TypeError, ValueError):
        limit = DEFAULT_LIMIT
    return max(1, min(limit, HARD_CAP_ROWS))


def _sql_hash(sql: str) -> str:
    return hashlib.sha256((sql or "").encode("utf-8")).hexdigest()[:16]


def exec_adhoc_sql(
    env: str,
    connection: str,
    schema: str,
    sql: str,
    fetch_limit: int = DEFAULT_LIMIT,
    user_email: Optional[str] = None,
    _get_connection=None,
) -> Dict[str, Any]:
    """Run one guarded SELECT and return ``{ok, columns, rows, row_count,
    truncated, runtime_ms, error_message}``."""
    started_at = time.time()
    who = user_email or "unknown"
    try:
        clean_sql = guard_select_only(sql)
    except SqlSafetyError as exc:
        audit_log.warning("exec-sql REJECTED user=%s env=%s conn=%s sql_hash=%s reason=%s",
                          who, env, connection, _sql_hash(sql or ""), exc)
        return _err(str(exc), 0)

    limit = clamp_limit(fetch_limit)
    getter = _get_connection or get_connection
    rows: List[Dict[str, Any]] = []
    cols: List[str] = []
    truncated = False
    try:
        with getter(env=env, connection=connection) as conn:
            set_call_timeout(conn, CALL_TIMEOUT_MS)
            try:
                with conn.cursor() as cur:
                    try:
                        cur.arraysize = min(1000, limit + 1)
                    except Exception:            # noqa: BLE001
                        pass
                    cur.execute(clean_sql)
                    if cur.description:
                        cols = [d[0] for d in cur.description]
                        fetched = cur.fetchmany(limit + 1)
                        truncated = len(fetched) > limit
                        for row in fetched[:limit]:
                            rows.append({c: _serialize_value(row[j]) for j, c in enumerate(cols)})
            finally:
                clear_call_timeout(conn)
    except Exception as exc:                                     # noqa: BLE001
        runtime = int((time.time() - started_at) * 1000)
        log.warning("[adhoc_sql] execution failed: %s", exc)
        audit_log.info("exec-sql ERROR user=%s env=%s conn=%s schema=%s sql_hash=%s runtime_ms=%d err=%s",
                       who, env, connection, schema, _sql_hash(clean_sql), runtime, str(exc)[:200])
        return _err(str(exc), runtime)

    runtime = int((time.time() - started_at) * 1000)
    audit_log.info("exec-sql OK user=%s env=%s conn=%s schema=%s sql_hash=%s rows=%d truncated=%s runtime_ms=%d",
                   who, env, connection, schema, _sql_hash(clean_sql), len(rows), truncated, runtime)
    return {
        "ok": True,
        "columns": cols,
        "rows": rows,
        "row_count": len(rows),
        "truncated": truncated,
        "runtime_ms": runtime,
        "error_message": None,
        "row_limit": limit,
    }


def _err(msg: str, runtime_ms: int) -> Dict[str, Any]:
    return {
        "ok": False,
        "columns": [],
        "rows": [],
        "row_count": 0,
        "truncated": False,
        "runtime_ms": runtime_ms,
        "error_message": msg,
    }
