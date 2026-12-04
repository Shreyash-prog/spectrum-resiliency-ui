# phase3-execution-v1
# hotfix-binds-v1: renamed reserved-word bind variables
"""
AI Reliability execution service.

Executes accepted scenario SQLs against their target connection and
persists run results to two tables:
  - INFA_AI_RELIABILITY_RUNS         (run header)
  - INFA_AI_RELIABILITY_RUN_RESULTS  (per-scenario result)

Safety:
  - SELECT-only allow-list (or WITH ... that resolves to a SELECT).
  - No semicolons. Strips block + line comments before validation.
  - Forbidden keywords: DROP ALTER CREATE TRUNCATE GRANT REVOKE
    DELETE INSERT UPDATE MERGE EXEC BEGIN DECLARE COMMIT ROLLBACK.
  - Result rows capped at 1000 to avoid OOM.
  - 60 s call_timeout per scenario statement (ai-rel-exec-v2).
  - The SQL guard is app.services.sql_safety.guard_select_only.

Pass / fail semantics:
  - If expected_result is "0 rows" (or similar):
      * Query is treated as "returns failing rows or a FAIL_COUNT".
      * FAILED if either:
          - any rows returned (and rows are NOT a single COUNT row), OR
          - a single COUNT-shaped row returned with non-zero value.
      * PASSED otherwise.
  - If expected_result mentions "count between N and M":
      * Parse N and M; query must return one numeric scalar.
      * PASSED if N <= scalar <= M; FAILED otherwise.
  - For anything else: UNKNOWN (record the row count + sample; user
    decides).
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from . import ai_reliability_service as scn_svc
from .ai_reliability_service import catalog_connection, data_connection
from .sql_safety import SqlSafetyError, clear_call_timeout, guard_select_only, set_call_timeout

log = logging.getLogger("cox_eh.ai_reliability_exec")

# ---------- table / sequence DDL ---------------------------------------------
_T_RUN = "INFA_AI_RELIABILITY_RUNS"
_T_RES = "INFA_AI_RELIABILITY_RUN_RESULTS"
_S_RUN = "SEQ_INFA_AI_REL_RUNS"
_S_RES = "SEQ_INFA_AI_REL_RUN_RES"

_DDL_T_RUN = f"""
CREATE TABLE {_T_RUN} (
  ID                NUMBER(19) PRIMARY KEY,
  ENV               VARCHAR2(20)   NOT NULL,
  CONNECTION_NAME   VARCHAR2(100)  NOT NULL,
  SCHEMA_NAME       VARCHAR2(100)  NOT NULL,
  TABLE_NAME        VARCHAR2(200)  NOT NULL,
  TOTAL_TESTS       NUMBER(10),
  PASSED            NUMBER(10),
  FAILED            NUMBER(10),
  ERRORED           NUMBER(10),
  UNKNOWN_RESULT    NUMBER(10),
  STATUS            VARCHAR2(20)   NOT NULL,
  TRIGGERED_BY      VARCHAR2(200)  NOT NULL,
  STARTED_AT        TIMESTAMP DEFAULT SYSTIMESTAMP,
  COMPLETED_AT      TIMESTAMP,
  RUNTIME_MS        NUMBER(19)
)
"""
_DDL_T_RES = f"""
CREATE TABLE {_T_RES} (
  ID                NUMBER(19) PRIMARY KEY,
  RUN_ID            NUMBER(19) NOT NULL,
  SCENARIO_ID       NUMBER(19) NOT NULL,
  SCENARIO_NAME     VARCHAR2(200),
  TEST_TYPE         VARCHAR2(50),
  SEVERITY          VARCHAR2(20),
  RESULT            VARCHAR2(20) NOT NULL,
  FAIL_COUNT        NUMBER(19),
  ROWS_RETURNED     NUMBER(19),
  RUNTIME_MS        NUMBER(10),
  ERROR_MESSAGE     CLOB,
  RESULT_SAMPLE     CLOB,
  EXECUTED_AT       TIMESTAMP DEFAULT SYSTIMESTAMP
)
"""
_DDL_S_RUN = f"CREATE SEQUENCE {_S_RUN} START WITH 1 INCREMENT BY 1 NOCACHE"
_DDL_S_RES = f"CREATE SEQUENCE {_S_RES} START WITH 1 INCREMENT BY 1 NOCACHE"
_DDL_IX_RES = (
    f"CREATE INDEX IDX_AI_REL_RUN_RES ON {_T_RES} (RUN_ID, SCENARIO_ID)"
)
_DDL_IX_RUN = (
    f"CREATE INDEX IDX_AI_REL_RUN_LOOKUP ON {_T_RUN} "
    f"(ENV, SCHEMA_NAME, TABLE_NAME, STARTED_AT)"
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


def ensure_storage() -> None:
    """Create run / result tables + sequences if absent."""
    try:
        with catalog_connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT USER FROM DUAL")
            owner = cur.fetchone()[0]
            if not _table_exists(cur, owner, _T_RUN):
                log.info("Creating %s.%s", owner, _T_RUN)
                cur.execute(_DDL_T_RUN)
                try: cur.execute(_DDL_IX_RUN)
                except Exception: pass
            if not _table_exists(cur, owner, _T_RES):
                log.info("Creating %s.%s", owner, _T_RES)
                cur.execute(_DDL_T_RES)
                try: cur.execute(_DDL_IX_RES)
                except Exception: pass
            if not _seq_exists(cur, owner, _S_RUN):
                cur.execute(_DDL_S_RUN)
            if not _seq_exists(cur, owner, _S_RES):
                cur.execute(_DDL_S_RES)
            conn.commit()
    except Exception as exc:                                     # noqa: BLE001
        log.warning("ensure_storage failed (will retry): %s", exc)


# =============================================================================
# 1. SQL safety (shared guard, see services/sql_safety.py)
# =============================================================================
SCENARIO_CALL_TIMEOUT_MS = 60_000


def validate_sql_safe(sql: str) -> Tuple[bool, Optional[str]]:
    """(ok, reason). Thin wrapper over sql_safety.guard_select_only."""
    try:
        guard_select_only(sql)
        return True, None
    except SqlSafetyError as exc:
        return False, str(exc)


# eh-semi-v1: strip SQL terminators that oracledb rejects (kept for callers;
# guard_select_only already returns terminator-free SQL).
def _clean_sql_for_oracle(sql: str) -> str:
    s = (sql or "").strip()
    s = re.sub(r"\s*\n\s*/\s*$", "", s)
    while s.endswith(";"):
        s = s[:-1].rstrip()
    return s


# =============================================================================
# 2. Result interpretation
# eh-classify-v1 / ai-rel-classify-v2: every test resolves to PASSED or FAILED.
# v2 fixes: "no more than N" / "not less than N" are no longer inverted;
# a single numeric cell is read as the scalar whatever its column alias;
# decimals and percentages are compared as numbers; FRESHNESS checks with
# "within N days/hours" compare the returned timestamp's age; an all-NULL
# single row (e.g. MAX(dt) on an empty window) counts as "no data".
# =============================================================================
_NUM = r"([0-9][0-9_,]*(?:\.[0-9]+)?)"
_NUMERIC_PAIR = re.compile(r"between\s*" + _NUM + r"\s*%?\s*(?:and|to|-)\s*" + _NUM, re.IGNORECASE)
_EXACT = re.compile(r"(?:exactly|equal\s*to|equals|(?<![<>!])=\s*)\s*" + _NUM, re.IGNORECASE)
_GREATER = re.compile(
    r"(?:>=?|greater\s*than|at\s*least|more\s*than|above|min(?:imum)?\s*(?:of\s*)?)\s*" + _NUM,
    re.IGNORECASE)
_LESS = re.compile(
    r"(?:<=?|less\s*than|at\s*most|fewer\s*than|below|under|max(?:imum)?\s*(?:of\s*)?)\s*" + _NUM,
    re.IGNORECASE)
_NEGATED_MORE = re.compile(r"\b(?:no|not)\s+(?:more|greater|higher)\s+than\b", re.IGNORECASE)
_NEGATED_LESS = re.compile(r"\b(?:no|not)\s+(?:less|fewer|lower)\s+than\b", re.IGNORECASE)
_WITHIN = re.compile(r"within\s+(?:the\s+)?(?:last\s+|past\s+)?(\d+)\s*(hour|hr|day|week)s?", re.IGNORECASE)

_ZERO_PHRASES = (
    "0 rows", "zero rows", "no rows", "no rows returned",
    "empty result", "empty resultset", "empty",
    "fail_count = 0", "count = 0", "count is 0", "count of 0",
    "0 records", "no records",
    "no violations", "no fails", "no failures",
    "no duplicates", "no nulls", "no missing",
    "should be 0", "should equal 0", "= 0",
)
_PRESENCE_PHRASES = (
    "rows present", "any rows", "data exists", "data should exist",
    "non-empty", "non empty", "not empty",
    "at least 1", "at least one",
    "should exist", "must exist",
    "should have data", "must have rows", "has rows", "rows exist",
    "fresh data", "recent data",
    "> 0", ">= 1", "count > 0", "count >= 1",
    "count must be positive", "positive count",
)
_PRESENCE_TYPES = {"FRESHNESS", "VOLUME"}
_VIOLATION_TYPES = {
    "NOT_NULL", "UNIQUE", "PK", "REFERENTIAL", "FK", "DUPLICATE",
    "DOMAIN", "RANGE", "REGEX", "CUSTOM",
}


def _parse_num(s: str) -> float:
    return float(s.replace(",", "").replace("_", ""))


_parse_int = _parse_num   # backwards-compatible name


def _num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        import decimal
        if isinstance(v, decimal.Decimal):
            return float(v)
    except Exception:                                            # noqa: BLE001
        pass
    if isinstance(v, str):
        try:
            return float(v.strip().replace(",", ""))
        except ValueError:
            return None
    return None


def _out(v: Optional[float]) -> Optional[Any]:
    """Return ints for integral numbers (keeps FAIL_COUNT tidy)."""
    if v is None:
        return None
    return int(v) if float(v).is_integer() else round(float(v), 6)


def _looks_count(col_names: List[str]) -> bool:
    if not col_names:
        return False
    first = (col_names[0] or "").upper()
    return ("COUNT" in first or "CNT" in first or "TOTAL" in first or
            "ROW_COUNT" in first or "FAIL_COUNT" in first)


def _looks_violation_col(col_names: List[str]) -> bool:
    if not col_names:
        return False
    first = (col_names[0] or "").upper()
    return any(kw in first for kw in ("FAIL", "VIOL", "BAD", "DUP", "ERR", "INVALID",
                                      "MISSING", "ORPHAN", "NULL_"))


def _infer_semantics(test_type: str, col_names: List[str]) -> str:
    tt = (test_type or "").upper().strip()
    if tt in _PRESENCE_TYPES:
        return "presence"
    if tt in _VIOLATION_TYPES:
        return "violation"
    if _looks_violation_col(col_names):
        return "violation"
    if _looks_count(col_names):
        first = (col_names[0] or "").upper()
        if "ROW" in first or "TOTAL" in first:
            return "presence"
    return "violation"


def _extract_scalar(rows: List[Tuple[Any, ...]], col_names: List[str]) -> Optional[float]:
    """A single-row result whose first cell is numeric is a scalar when the
    row has one column, or the first column is count-shaped."""
    if len(rows) != 1 or not rows[0]:
        return None
    if len(rows[0]) != 1 and not _looks_count(col_names):
        return None
    return _num(rows[0][0])


def _first_datetime(rows: List[Tuple[Any, ...]]):
    import datetime as _dt
    if len(rows) != 1 or not rows[0]:
        return None
    for v in rows[0]:
        if isinstance(v, (_dt.datetime, _dt.date)):
            return v
    return None


def _normalize_expectation(exp: str) -> str:
    exp = _NEGATED_MORE.sub("<=", exp)
    exp = _NEGATED_LESS.sub(">=", exp)
    return exp


def _classify(expected_result: str,
              rows: List[Tuple[Any, ...]],
              col_names: List[str],
              test_type: str = "",
              now=None) -> Tuple[str, Optional[Any], Optional[int]]:
    """Return (result, fail_count/actual, rows_returned)."""
    import datetime as _dt
    rows_returned = len(rows)
    exp = _normalize_expectation((expected_result or "").lower().strip())
    tt = (test_type or "").upper().strip()

    scalar = _extract_scalar(rows, col_names)
    all_null_single_row = (rows_returned == 1 and rows[0] is not None
                           and len(rows[0]) > 0 and all(v is None for v in rows[0]))
    is_pct = "%" in exp or "percent" in exp
    # A percentage can only be compared against a returned value, never
    # against the number of rows.
    numeric_ok = not (is_pct and scalar is None)
    actual = scalar if scalar is not None else float(rows_returned)

    # ---- FRESHNESS "within N days/hours" against a returned timestamp ----
    m_w = _WITHIN.search(exp)
    ts = _first_datetime(rows)
    if m_w and (ts is not None or all_null_single_row or rows_returned == 0):
        if ts is None:
            return "FAILED", 0, rows_returned
        n = int(m_w.group(1))
        unit = m_w.group(2).lower()
        delta = {"hour": _dt.timedelta(hours=n), "hr": _dt.timedelta(hours=n),
                 "day": _dt.timedelta(days=n), "week": _dt.timedelta(weeks=n)}[unit]
        now = now or _dt.datetime.now()
        if not isinstance(ts, _dt.datetime):
            ts = _dt.datetime(ts.year, ts.month, ts.day)
        if ts.tzinfo is not None:
            ts = ts.replace(tzinfo=None)
        age_ok = (now - ts) <= delta
        return ("PASSED" if age_ok else "FAILED"), 1, rows_returned

    if numeric_ok:
        m = _NUMERIC_PAIR.search(exp)
        if m:
            lo, hi = _parse_num(m.group(1)), _parse_num(m.group(2))
            return ("PASSED" if lo <= actual <= hi else "FAILED"), _out(actual), rows_returned

        m_gt = _GREATER.search(exp)
        m_lt = _LESS.search(exp)
        if m_gt and m_lt:
            lo, hi = _parse_num(m_gt.group(1)), _parse_num(m_lt.group(1))
            lo_strict = bool(re.match(r">(?!=)|greater|more|above", m_gt.group(0).strip(), re.I))
            hi_strict = bool(re.match(r"<(?!=)|less|fewer|below|under", m_lt.group(0).strip(), re.I))
            ok = (actual > lo if lo_strict else actual >= lo) and (actual < hi if hi_strict else actual <= hi)
            return ("PASSED" if ok else "FAILED"), _out(actual), rows_returned
        if m_gt:
            threshold = _parse_num(m_gt.group(1))
            strict = bool(re.match(r">(?!=)|greater|more|above", m_gt.group(0).strip(), re.I))
            ok = (actual > threshold) if strict else (actual >= threshold)
            return ("PASSED" if ok else "FAILED"), _out(actual), rows_returned
        if m_lt:
            threshold = _parse_num(m_lt.group(1))
            strict = bool(re.match(r"<(?!=)|less|fewer|below|under", m_lt.group(0).strip(), re.I))
            ok = (actual < threshold) if strict else (actual <= threshold)
            return ("PASSED" if ok else "FAILED"), _out(actual), rows_returned

        m_eq = _EXACT.search(exp)
        if m_eq:
            target = _parse_num(m_eq.group(1))
            return ("PASSED" if actual == target else "FAILED"), _out(actual), rows_returned

    if any(p in exp for p in _ZERO_PHRASES):
        return ("PASSED" if actual == 0 else "FAILED"), _out(actual), rows_returned

    presence_actual = 0.0 if all_null_single_row else actual
    if any(p in exp for p in _PRESENCE_PHRASES):
        return ("PASSED" if presence_actual > 0 else "FAILED"), _out(presence_actual), rows_returned

    semantics = _infer_semantics(tt, col_names)
    if semantics == "presence":
        return ("PASSED" if presence_actual > 0 else "FAILED"), _out(presence_actual), rows_returned
    return ("PASSED" if actual == 0 else "FAILED"), _out(actual), rows_returned


def _stringify(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, (str, int, float, bool)):
        return v
    try:
        return str(v)
    except Exception:                                            # noqa: BLE001
        return "<unprintable>"


def _safe_clob(v: Any) -> str:
    if v is None:
        return ""
    if hasattr(v, "read"):
        try:
            return v.read() or ""
        except Exception:                                        # noqa: BLE001
            return ""
    return str(v)


# =============================================================================
# 3. Run one scenario
# =============================================================================
MAX_ROWS_RETURNED = 1000


def run_one_scenario(scenario: Dict[str, Any]) -> Dict[str, Any]:
    """Execute a single saved scenario; do NOT persist. Caller persists."""
    sql_raw = scenario.get("sql") or ""
    started = time.time()
    try:
        clean_sql = guard_select_only(sql_raw, scenario.get("db_links"))
    except SqlSafetyError as exc:
        return {
            "scenario_id": scenario["id"], "result": "ERROR",
            "fail_count": None, "rows_returned": None, "runtime_ms": 0,
            "error_message": str(exc), "result_sample": None,
        }

    conn_name = scenario.get("connection") or None
    try:
        # eh-run-env-forward-v1: the scenario's own env/connection
        with data_connection(scenario.get("env"), conn_name) as conn:
            if scenario.get("on_connection"):             # lets a job register conn.cancel() for Cancel (additive)
                scenario["on_connection"](conn)
            set_call_timeout(conn, SCENARIO_CALL_TIMEOUT_MS)
            try:
                with conn.cursor() as cur:
                    cur.arraysize = 200
                    cur.execute(clean_sql)
                    col_names = [d[0] for d in (cur.description or [])]
                    fetched = cur.fetchmany(MAX_ROWS_RETURNED + 1)
            finally:
                clear_call_timeout(conn)
        truncated = len(fetched) > MAX_ROWS_RETURNED
        rows = fetched[:MAX_ROWS_RETURNED]
        runtime_ms = int((time.time() - started) * 1000)

        result, fail_count, rows_returned = _classify(
            scenario.get("expected_result") or "", rows, col_names,
            scenario.get("type") or "",
        )
        sample_rows = []
        for r in rows[:20]:
            sample_rows.append({
                col_names[i] if i < len(col_names) else f"col_{i}": _stringify(v)
                for i, v in enumerate(r)
            })
        return {
            "scenario_id": scenario["id"],
            "result": result,
            "fail_count": fail_count,
            "rows_returned": rows_returned,
            "rows_capped": truncated,          # additive: true => "1000+"
            "runtime_ms": runtime_ms,
            "error_message": None,
            "result_sample": json.dumps({
                "columns": col_names, "rows": sample_rows, "truncated": truncated,
            }, default=str),
        }
    except Exception as exc:                                     # noqa: BLE001
        runtime_ms = int((time.time() - started) * 1000)
        return {
            "scenario_id": scenario["id"], "result": "ERROR",
            "fail_count": None, "rows_returned": None, "runtime_ms": runtime_ms,
            "error_message": str(exc)[:4000], "result_sample": None,
        }


# =============================================================================
# 4. Persistence
# =============================================================================
def _insert_run_header(env: str, connection: str, schema: str, table: str,
                       triggered_by: str) -> int:
    ensure_storage()
    with catalog_connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {_S_RUN}.NEXTVAL FROM DUAL")
        new_id = int(cur.fetchone()[0])
        cur.execute(
            f"INSERT INTO {_T_RUN} ("
            f"ID, ENV, CONNECTION_NAME, SCHEMA_NAME, TABLE_NAME, "
            f"TOTAL_TESTS, PASSED, FAILED, ERRORED, UNKNOWN_RESULT, "
            f"STATUS, TRIGGERED_BY"
            f") VALUES (:id, :env, :conn, :b_schema, :b_table, 0, 0, 0, 0, 0, 'RUNNING', :who)",
            {
                "id": new_id,
                "env": (env or "").upper(),
                "conn": (connection or "").upper(),
                "b_schema": (schema or "").upper(),
                "b_table": (table or "").upper(),
                "who": (triggered_by or "unknown")[:200],
            },
        )
        conn.commit()
    return new_id


def _finalize_run_header(run_id: int, totals: Dict[str, int],
                         runtime_ms: int, status: str) -> None:
    with catalog_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"UPDATE {_T_RUN} SET "
            f"TOTAL_TESTS = :t, PASSED = :p, FAILED = :f, "
            f"ERRORED = :e, UNKNOWN_RESULT = :u, STATUS = :s, "
            f"COMPLETED_AT = SYSTIMESTAMP, RUNTIME_MS = :rt "
            f"WHERE ID = :id",
            {
                "t": int(totals.get("total", 0)),
                "p": int(totals.get("passed", 0)),
                "f": int(totals.get("failed", 0)),
                "e": int(totals.get("errored", 0)),
                "u": int(totals.get("unknown", 0)),
                "s": status,
                "rt": int(runtime_ms),
                "id": int(run_id),
            },
        )
        conn.commit()


def _insert_result(run_id: int, scenario: Dict[str, Any],
                   result: Dict[str, Any]) -> None:
    with catalog_connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {_S_RES}.NEXTVAL FROM DUAL")
        new_id = int(cur.fetchone()[0])
        cur.execute(
            f"INSERT INTO {_T_RES} ("
            f"ID, RUN_ID, SCENARIO_ID, SCENARIO_NAME, TEST_TYPE, SEVERITY, "
            f"RESULT, FAIL_COUNT, ROWS_RETURNED, RUNTIME_MS, "
            f"ERROR_MESSAGE, RESULT_SAMPLE"
            f") VALUES ("
            f":id, :run, :sid, :sname, :ttype, :sev, "
            f":res, :fc, :rr, :rt, :err, :samp)",
            {
                "id": new_id,
                "run": int(run_id),
                "sid": int(scenario["id"]),
                "sname": (scenario.get("name") or "")[:200],
                "ttype": (scenario.get("type") or "")[:50],
                "sev": (scenario.get("severity") or "")[:20],
                "res": result["result"][:20],
                "fc": result.get("fail_count"),
                "rr": result.get("rows_returned"),
                "rt": int(result.get("runtime_ms") or 0),
                "err": (result.get("error_message") or "")[:4000] or None,
                "samp": result.get("result_sample"),
            },
        )
        conn.commit()


# =============================================================================
# 5. Public API
# =============================================================================
def _tally(totals: Dict[str, int], result: Dict[str, Any]) -> None:
    totals["total"] += 1
    key = {"PASSED": "passed", "FAILED": "failed", "ERROR": "errored"}.get(result.get("result"), "unknown")
    totals[key] += 1


def _execute_run(run_id: int, scenarios: List[Dict[str, Any]],
                 default_connection: Optional[str] = None) -> Dict[str, Any]:
    """Run scenarios under an existing header. The header always leaves
    RUNNING: COMPLETED on success, FAILED if anything escapes (ai-rel-exec-v2)."""
    started = time.time()
    totals = {"total": 0, "passed": 0, "failed": 0, "errored": 0, "unknown": 0}
    results: List[Dict[str, Any]] = []
    status = "FAILED"
    try:
        for sc in scenarios:
            sc_with_conn = dict(sc)
            if not sc_with_conn.get("connection") and default_connection:
                sc_with_conn["connection"] = default_connection
            result = run_one_scenario(sc_with_conn)
            _insert_result(run_id, sc_with_conn, result)
            _tally(totals, result)
            results.append({
                "scenario_id": int(sc["id"]),
                "scenario_name": sc.get("name"),
                "type": sc.get("type"),
                "severity": sc.get("severity"),
                **result,
            })
        status = "COMPLETED"
    finally:
        runtime_ms = int((time.time() - started) * 1000)
        try:
            _finalize_run_header(run_id, totals, runtime_ms, status)
        except Exception as exc:                                 # noqa: BLE001
            log.error("could not finalize run %s as %s: %s", run_id, status, exc)
    return {"run_id": run_id, "totals": totals, "runtime_ms": runtime_ms,
            "results": results, "status": status}


def run_scenarios_for_table(env: str,
                            connection: Optional[str],
                            schema: str,
                            table: str,
                            triggered_by: str,
                            scenario_ids: Optional[List[int]] = None) -> Dict[str, Any]:
    """Run all ACCEPTED scenarios for the given table (or the explicit
    list of scenario IDs if provided). Returns the run_id + summary."""
    scenarios = scn_svc.list_scenarios(env=env, schema=schema, table=table,
                                       status="ACCEPTED", limit=1000)
    if scenario_ids:
        wanted = {int(s) for s in scenario_ids}
        scenarios = [s for s in scenarios if int(s["id"]) in wanted]

    if not scenarios:
        return {
            "run_id": None,
            "totals": {"total": 0, "passed": 0, "failed": 0,
                       "errored": 0, "unknown": 0},
            "results": [],
            "message": "No accepted scenarios to run for this table.",
        }

    run_id = _insert_run_header(env, connection, schema, table, triggered_by)
    return _execute_run(run_id, scenarios, connection)


def run_one_scenario_by_id(scenario_id: int, triggered_by: str,
                           scenario: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Run a single scenario by ID (read from the catalog, i.e. the same
    save-target DB the scenarios were written to). Records a 1-test run."""
    sc = scenario or scn_svc.get_scenario(scenario_id)
    if not sc:
        raise ValueError(f"scenario {scenario_id} not found")
    run_id = _insert_run_header(sc["env"], sc["connection"], sc["schema"],
                                sc["table"], triggered_by)
    return _execute_run(run_id, [sc])


def list_runs(env: Optional[str] = None,
              schema: Optional[str] = None,
              table: Optional[str] = None,
              limit: int = 100) -> List[Dict[str, Any]]:
    ensure_storage()
    where: List[str] = []
    params: Dict[str, Any] = {}
    if env: where.append("ENV = :env"); params["env"] = env.upper()
    if schema: where.append("SCHEMA_NAME = :b_schema"); params["b_schema"] = schema.upper()
    if table: where.append("TABLE_NAME = :b_table"); params["b_table"] = table.upper()
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    sql = (
        f"SELECT ID, ENV, CONNECTION_NAME, SCHEMA_NAME, TABLE_NAME, "
        f"TOTAL_TESTS, PASSED, FAILED, ERRORED, UNKNOWN_RESULT, "
        f"STATUS, TRIGGERED_BY, "
        f"TO_CHAR(STARTED_AT, 'YYYY-MM-DD HH24:MI:SS'), "
        f"TO_CHAR(COMPLETED_AT, 'YYYY-MM-DD HH24:MI:SS'), "
        f"RUNTIME_MS "
        f"FROM {_T_RUN}{where_sql} "
        f"ORDER BY ID DESC FETCH FIRST :lim ROWS ONLY"
    )
    params["lim"] = max(1, min(int(limit or 100), 500))
    out: List[Dict[str, Any]] = []
    with catalog_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        for r in cur.fetchall():
            out.append({
                "id": int(r[0]), "env": r[1], "connection": r[2],
                "schema": r[3], "table": r[4],
                "total_tests": int(r[5] or 0), "passed": int(r[6] or 0),
                "failed": int(r[7] or 0), "errored": int(r[8] or 0),
                "unknown_result": int(r[9] or 0),
                "status": r[10], "triggered_by": r[11],
                "started_at": r[12], "completed_at": r[13],
                "runtime_ms": int(r[14] or 0),
            })
    return out


def get_run_details(run_id: int) -> Optional[Dict[str, Any]]:
    ensure_storage()
    with catalog_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT ID, ENV, CONNECTION_NAME, SCHEMA_NAME, TABLE_NAME, "
            f"TOTAL_TESTS, PASSED, FAILED, ERRORED, UNKNOWN_RESULT, "
            f"STATUS, TRIGGERED_BY, "
            f"TO_CHAR(STARTED_AT, 'YYYY-MM-DD HH24:MI:SS'), "
            f"TO_CHAR(COMPLETED_AT, 'YYYY-MM-DD HH24:MI:SS'), "
            f"RUNTIME_MS "
            f"FROM {_T_RUN} WHERE ID = :id",
            {"id": int(run_id)},
        )
        row = cur.fetchone()
        if not row:
            return None
        header = {
            "id": int(row[0]), "env": row[1], "connection": row[2],
            "schema": row[3], "table": row[4],
            "total_tests": int(row[5] or 0), "passed": int(row[6] or 0),
            "failed": int(row[7] or 0), "errored": int(row[8] or 0),
            "unknown_result": int(row[9] or 0),
            "status": row[10], "triggered_by": row[11],
            "started_at": row[12], "completed_at": row[13],
            "runtime_ms": int(row[14] or 0),
        }
        cur.execute(
            f"SELECT ID, RUN_ID, SCENARIO_ID, SCENARIO_NAME, TEST_TYPE, "
            f"SEVERITY, RESULT, FAIL_COUNT, ROWS_RETURNED, RUNTIME_MS, "
            f"ERROR_MESSAGE, RESULT_SAMPLE, "
            f"TO_CHAR(EXECUTED_AT, 'YYYY-MM-DD HH24:MI:SS') "
            f"FROM {_T_RES} WHERE RUN_ID = :id ORDER BY ID",
            {"id": int(run_id)},
        )
        results = []
        for r in cur.fetchall():
            results.append({
                "id": int(r[0]),
                "run_id": int(r[1]),
                "scenario_id": int(r[2]),
                "scenario_name": r[3],
                "type": r[4],
                "severity": r[5],
                "result": r[6],
                "fail_count": int(r[7]) if r[7] is not None else None,
                "rows_returned": int(r[8]) if r[8] is not None else None,
                "runtime_ms": int(r[9] or 0),
                "error_message": _safe_clob(r[10]) or None,
                "result_sample": _safe_clob(r[11]) or None,
                "executed_at": r[12],
            })
    return {"header": header, "results": results}


def latest_run_for_table(env: str, schema: str,
                         table: str) -> Optional[Dict[str, Any]]:
    runs = list_runs(env=env, schema=schema, table=table, limit=1)
    if not runs:
        return None
    return get_run_details(runs[0]["id"])



# =============================================================================
# 6. Evaluate unsaved tests (glean-uniform-v2)
# =============================================================================
MAX_EVALUATE_TESTS = 60


def evaluate_tests(env: str, connection: Optional[str],
                   tests: List[Dict[str, Any]], db_links: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Execute uniform tests (parsed from a Claude answer) without persisting
    them. Each goes through the same guard, timeout and classifier as a saved
    scenario. Returns raw results in run_one_scenario's shape, in input order."""
    out: List[Dict[str, Any]] = []
    for i, t in enumerate(tests[:MAX_EVALUATE_TESTS]):
        out.append(run_one_scenario({
            "id": i,
            "env": env,
            "connection": connection,
            "sql": t.get("sql") or "",
            "expected_result": t.get("expected") or "0 rows",
            "type": (t.get("category") or t.get("type") or "").upper(),
            "db_links": db_links,
        }))
    return out
