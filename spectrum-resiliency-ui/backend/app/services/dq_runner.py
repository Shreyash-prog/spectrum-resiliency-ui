"""
DQ Sample Runner
================

Executes a generated DQ SQL against the live Oracle DB with strict safety
caps so the user can see, *before* persisting a config:

  1. How many rows in the source window pass / fail
  2. Which error codes dominate the failures
  3. A sample of failing rows (with ERROR_CODE / ERROR_MSG)
  4. A sample of passing rows

Safety guarantees
-----------------
- ROWNUM cap on the inner query (default 5000) so we never scan unbounded
- Statement-level timeout (default 30 seconds) via OracleDB call_timeout
- Read-only: no DML, no DDL — we only run the user's generated SELECT
- Bound parameters for :window_start / :window_end (no string concat)
- Sample rows are JSON-serialised with type coercion (CLOB → str, etc.)
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

import oracledb

from ..database import get_connection
from ..utils.logger import get_logger

log = get_logger("dq_runner")


# -------------------------------------------------------------------- helpers

def _coerce(v: Any) -> Any:
    """Coerce Oracle-returned values to JSON-safe primitives."""
    if v is None:
        return None
    if isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    # CLOB / LOB
    try:
        return str(v.read()) if hasattr(v, "read") else str(v)
    except Exception:                                       # noqa: BLE001
        return str(v)


def _wrap_with_rownum_cap(dq_sql: str, sample_size: int) -> str:
    """
    Wrap the generated DQ SQL so we cap source rows at `sample_size`.

    The generated SQL has shape:
       SELECT outer.*, CASE WHEN ERROR_CODE IS NOT NULL THEN 'F' ELSE 'S' END AS DQ_STATUS
       FROM (... FROM CHARTER.SRC a WHERE SNAPSHOT_DT BETWEEN :ws AND :we) outer

    We re-inject a ROWNUM cap on the WHERE clause of the innermost subquery.
    Falls back to outer ROWNUM if shape doesn't match.
    """
    cap = f" AND ROWNUM <= {int(sample_size)})"
    # Most reliable: insert AND ROWNUM <= N before the closing paren of the
    # innermost subquery. The generator always closes with a single ')' before
    # the outer alias.
    if "WHERE" in dq_sql.upper() and dq_sql.rstrip().endswith(")"):
        # Conservative — wrap the whole thing
        return (
            f"SELECT * FROM ({dq_sql.rstrip().rstrip(')')}\n"
            f"  AND ROWNUM <= {int(sample_size)})"
        )
    # Worst case: outer ROWNUM cap
    return f"SELECT * FROM ({dq_sql}) WHERE ROWNUM <= {int(sample_size)}"


# ---------------------------------------------------------------- main entry

def run_sample(
    dq_sql: str,
    *,
    window_start: Optional[str] = None,
    window_end: Optional[str] = None,
    sample_size: int = 5000,
    max_failed_rows: int = 50,
    max_passed_rows: int = 10,
    timeout_seconds: int = 30,
    connection: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Execute the generated DQ SQL on a sample window and return summary +
    sample rows. Read-only — never mutates Oracle state.
    """
    # Default window: last 7 days if not supplied
    if not window_end:
        window_end = (date.today() + timedelta(days=1)).isoformat()
    if not window_start:
        window_start = (date.today() - timedelta(days=7)).isoformat()

    try:
        from .sql_safety import guard_select_only
        dq_sql = guard_select_only(dq_sql)
    except ValueError as exc:
        return {"ok": False, "error": f"DQ SQL rejected: {exc}",
                "sql_attempted": None, "elapsed_ms": 0}
    capped_sql = _wrap_with_rownum_cap(dq_sql, sample_size)

    started = datetime.now()
    error_dist: Dict[str, int] = {}
    failed_rows: List[Dict[str, Any]] = []
    passed_rows: List[Dict[str, Any]] = []
    total = 0
    failed = 0

    try:
        with get_connection(connection=connection) as conn:
            try:
                conn.call_timeout = int(timeout_seconds * 1000)
            except Exception:                               # noqa: BLE001
                pass
            with conn.cursor() as cur:
                cur.arraysize = 500
                cur.execute(capped_sql, {
                    "window_start": _to_date(window_start),
                    "window_end":   _to_date(window_end),
                })
                cols = [d[0] for d in cur.description] if cur.description else []
                ec_idx = cols.index("ERROR_CODE")  if "ERROR_CODE"  in cols else -1
                em_idx = cols.index("ERROR_MSG")   if "ERROR_MSG"   in cols else -1
                st_idx = cols.index("DQ_STATUS")   if "DQ_STATUS"   in cols else -1

                for raw in cur:
                    total += 1
                    row = {c: _coerce(v) for c, v in zip(cols, raw)}

                    err_code = raw[ec_idx] if ec_idx >= 0 else None
                    is_failed = (
                        (st_idx >= 0 and raw[st_idx] == "F")
                        or (st_idx < 0 and err_code is not None)
                    )

                    if is_failed:
                        failed += 1
                        # Histogram of error codes (split on '|' to count tokens)
                        if err_code:
                            code_str = str(err_code)
                            for token in code_str.split("|"):
                                token = token.strip()
                                if token:
                                    error_dist[token] = error_dist.get(token, 0) + 1
                        if len(failed_rows) < max_failed_rows:
                            failed_rows.append(row)
                    else:
                        if len(passed_rows) < max_passed_rows:
                            passed_rows.append(row)
    except oracledb.DatabaseError as exc:                   # noqa: BLE001
        # Surface a friendly error envelope
        log.warning("DQ sample failed: %s", exc)
        return {
            "ok": False,
            "error": str(exc).split("\n")[0],
            "sql_attempted": capped_sql,
            "elapsed_ms": int((datetime.now() - started).total_seconds() * 1000),
        }
    except Exception as exc:                                # noqa: BLE001
        log.exception("DQ sample crashed")
        return {
            "ok": False,
            "error": f"Unexpected: {exc}",
            "sql_attempted": capped_sql,
            "elapsed_ms": int((datetime.now() - started).total_seconds() * 1000),
        }

    elapsed_ms = int((datetime.now() - started).total_seconds() * 1000)
    pct_failed = round(100.0 * failed / total, 2) if total else 0.0
    pct_passed = round(100.0 * (total - failed) / total, 2) if total else 0.0

    # Sort error distribution descending and keep top 20
    top_errors = sorted(error_dist.items(), key=lambda kv: kv[1], reverse=True)[:20]

    return {
        "ok": True,
        "window_start": window_start,
        "window_end":   window_end,
        "sample_size_cap": sample_size,
        "total_rows":   total,
        "failed_rows":  failed,
        "passed_rows":  total - failed,
        "pct_failed":   pct_failed,
        "pct_passed":   pct_passed,
        "elapsed_ms":   elapsed_ms,
        "error_distribution": [
            {"error_code": k, "count": v} for k, v in top_errors
        ],
        "sample_failed": failed_rows,
        "sample_passed": passed_rows,
        "truncated":    total >= sample_size,
    }


def _to_date(s):
    """Convert 'YYYY-MM-DD' string into a date so oracledb binds it as DATE,
    avoiding ORA-01861 from NLS_DATE_FORMAT-driven implicit conversion."""
    if s is None or s == "":
        return None
    if hasattr(s, "year") and hasattr(s, "month"):
        return s
    from datetime import datetime
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
                "%d-%b-%Y", "%d-%b-%y", "%m/%d/%Y"):
        try:
            return datetime.strptime(str(s), fmt).date()
        except ValueError:
            continue
    return s
