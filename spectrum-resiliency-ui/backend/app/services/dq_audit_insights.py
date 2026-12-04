"""
Audit Insights — service layer (Step 3u).
audit-insights-step3u

Step 3u: simplify the records-sums filter to "only `_eh` mappings".
The user provided this canonical shape:

    SELECT SUM(target_count + reject_count)
      FROM INFA_PROCESS_EXEC_AUDIT
     WHERE LOWER(mapping_nm) LIKE '%_eh%';

We apply that filter inside SUM(CASE WHEN ... THEN ... ELSE 0 END) so the
existing single-pass aggregate query is preserved. The `latest_audit`
dedup CTE is kept (so retries don't double-count). The wf_dual CTE
introduced in step 3t is no longer needed and the dedup expression
simplifies to a single mapping-name test:

    UPPER(MAPPING_NM) LIKE '%\\_EH%' ESCAPE '\\'

The ESCAPE clause makes the underscore a LITERAL — otherwise '_' is a
single-char wildcard in LIKE and would match names like 'WEH'.

Applied to:
  - get_overview_kpis: TOTAL_TARGET_RECORDS, TOTAL_REJECT_RECORDS,
    TOTAL_PROCESSED_RECORDS, OVERALL_REJECT_PCT
  - get_scorecard (Query A): TARGETS, REJECTS, TOTAL_RECORDS, REJECT_PCT
    on all 5 UNION ALL branches.

Counts that are NOT records-based (WORKFLOW_RUNS, SUCCESS/FAILED status
counts, success-rate %, DISTINCT counts, NON_SUCCESS from Query B) stay
unchanged.

Edge cases:
  - Workflow with ONLY _s3 (no _eh) → contributes 0 to records sums.
    If you ever want those to count too, loosen the filter.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from ..database import get_connection, metadata_table_for  # eh-audit-schema-per-conn-v3c
from ..utils.logger import get_logger

log = get_logger("audit-insights")


# ---------------------------------------------------------------------------
# Connection helpers
# ---------------------------------------------------------------------------

def _conn(connection: Optional[str] = None):
    return get_connection(connection=connection or None)


def _run(sql: str, params: Dict[str, Any] | None = None,
         connection: Optional[str] = None) -> Tuple[List[str], List[tuple]]:
    with _conn(connection) as cn, cn.cursor() as cur:
        cur.execute(sql, params or {})
        cols = [d[0] for d in (cur.description or [])]
        rows = cur.fetchall()
    return cols, rows


# eh-audit-schema-per-conn-v3c: schema resolver
_SCHEMA_ID_RE = None
def _audit_schema(connection):
    import re as _re
    global _SCHEMA_ID_RE
    if _SCHEMA_ID_RE is None:
        _SCHEMA_ID_RE = _re.compile(r'^[A-Z_][A-Z0-9_]*$')
    try:
        mt = metadata_table_for(connection=connection)
        s = (mt or {}).get('schema')
        if isinstance(s, str):
            su = s.upper()
            if _SCHEMA_ID_RE.match(su):
                return su
    except Exception:
        pass
    return 'CHARTER'


def _as_dicts(cols: List[str], rows: List[tuple]) -> List[Dict[str, Any]]:
    import datetime as _dt
    import decimal as _dec
    out: List[Dict[str, Any]] = []
    for r in rows:
        d: Dict[str, Any] = {}
        for i, c in enumerate(cols):
            v = r[i]
            if isinstance(v, (_dt.datetime, _dt.date)):
                d[c] = v.isoformat()
            elif isinstance(v, _dec.Decimal):
                d[c] = float(v)
            else:
                d[c] = v
        out.append(d)
    return out


def _time_clause(hours: Optional[int]) -> Tuple[str, Dict[str, Any]]:
    """Return (where-snippet, params) for filtering by CREATED_DTTM.
    Returns ('', {}) when hours is None (lifetime).
    Snippet starts with ' AND ' so it can be appended to an existing WHERE.
    """
    if hours is None or hours <= 0:
        return "", {}
    return (
        " AND CREATED_DTTM >= SYSTIMESTAMP - NUMTODSINTERVAL(:hours, 'HOUR')",
        {"hours": hours},
    )


# ---------------------------------------------------------------------------
# Shared CTE
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Workflow name normalization
# ---------------------------------------------------------------------------
# Two known rename pairs: collapse the historical name and the current name
# into a single canonical identifier. Used by:
#   - get_overview_kpis  (Workflow Runs KPI)
#   - get_scorecard      (Workflow Runs column)
#   - get_scorecard_drilldown when filter='workflow_runs'
#
# To add another pair, just add another WHEN clause. Keep the same
# expression in both this constant AND the PARTITION BY expression in the
# drilldown (Oracle doesn't allow column aliases in PARTITION BY).
_NORMALIZE_WORKFLOW_EXPR = """CASE
    WHEN UPPER(a.WORKFLOW_NM) IN (
        'WF_CHARTER_CDM_CONTACT_DICTIONARY_INC_LOAD',
        'WF_CDM_CHARTER_CONTACT_DICTIONARY_INC_LOAD'
    ) THEN 'WF_CHARTER_CDM_CONTACT_DICTIONARY_INC_LOAD'
    WHEN UPPER(a.WORKFLOW_NM) IN (
        'WF_CHARTER_CDM_LABOR_INC',
        'WF_CHARTER_CDM_LABOR'
    ) THEN 'WF_CHARTER_CDM_LABOR_INC'
    ELSE UPPER(a.WORKFLOW_NM)
END"""

# For aggregate queries (get_overview_kpis, get_scorecard) we don't have
# the `a.` qualifier — same logic but referencing the bare column.
_NORMALIZE_WORKFLOW_EXPR_BARE = """CASE
    WHEN UPPER(WORKFLOW_NM) IN (
        'WF_CHARTER_CDM_CONTACT_DICTIONARY_INC_LOAD',
        'WF_CDM_CHARTER_CONTACT_DICTIONARY_INC_LOAD'
    ) THEN 'WF_CHARTER_CDM_CONTACT_DICTIONARY_INC_LOAD'
    WHEN UPPER(WORKFLOW_NM) IN (
        'WF_CHARTER_CDM_LABOR_INC',
        'WF_CHARTER_CDM_LABOR'
    ) THEN 'WF_CHARTER_CDM_LABOR_INC'
    ELSE UPPER(WORKFLOW_NM)
END"""

# Expression to count distinct workflow executions:
#   one row per (normalized_workflow, run_date).
_WORKFLOW_RUN_KEY = (
    f"COUNT(DISTINCT {_NORMALIZE_WORKFLOW_EXPR_BARE} "
    "|| '|' || TO_CHAR(TRUNC(CAST(CREATED_DTTM AS DATE)), 'YYYY-MM-DD'))"
)


# ---------------------------------------------------------------------------
# audit-insights-v2: framework post-load stages, optional columns, dedup
# ---------------------------------------------------------------------------
# The EH framework writes two extra audit rows per job besides the load row:
#   STAGE='VOLUME_CHECK'  TARGET_COUNT = job's total target count,
#                         TARGETNAME   = '<tgt> [VOLUME_CHECK][BASELINE=n]'
#   STAGE='ANALYZE'       TARGET_COUNT = tables gathered, REJECT_COUNT = failures,
#                         TARGETNAME   = '<tgt> [ANALYZE]'
# They are not loads. The framework's own baseline query excludes them
# (STAGE IS NULL OR UPPER(TRIM(STAGE)) NOT IN ('ANALYZE','VOLUME_CHECK'));
# we do the same, plus a TARGETNAME marker check as a belt-and-braces.
FRAMEWORK_STAGES = ("ANALYZE", "VOLUME_CHECK")


def _load_rows_filter(alias: str = "a") -> str:
    p = f"{alias}." if alias else ""
    return (
        f"({p}STAGE IS NULL OR UPPER(TRIM({p}STAGE)) NOT IN ('ANALYZE', 'VOLUME_CHECK')) "
        f"AND NVL({p}TARGETNAME, ' ') NOT LIKE '%[VOLUME\\_CHECK]%' ESCAPE '\\' "
        f"AND NVL({p}TARGETNAME, ' ') NOT LIKE '%[ANALYZE]%'"
    )


_COL_CACHE: Dict[tuple, frozenset] = {}


def _audit_columns(audit_schema: str, connection: Optional[str]) -> frozenset:
    """Columns of <schema>.INFA_PROCESS_EXEC_AUDIT, read once per
    (env, connection, schema) and cached. Empty set if unreadable."""
    try:
        from ..database import get_current_env
        env = get_current_env()
    except Exception:                                         # noqa: BLE001
        env = ""
    key = (env, (connection or "").upper(), audit_schema)
    if key in _COL_CACHE:
        return _COL_CACHE[key]
    try:
        _, rows = _run(
            "SELECT COLUMN_NAME FROM ALL_TAB_COLUMNS "
            "WHERE OWNER = :o AND TABLE_NAME = 'INFA_PROCESS_EXEC_AUDIT'",
            {"o": audit_schema}, connection)
        cols = frozenset(r[0] for r in rows if r and r[0])
    except Exception as exc:                                  # noqa: BLE001
        log.warning("audit column discovery failed: %s", exc)
        return frozenset()
    if cols:
        _COL_CACHE[key] = cols
    return cols


def _latest_cte(audit_schema="CHARTER", hours: Optional[int] = None,
                has_file_size: bool = False):
    """Latest attempt per (WORKFLOW, MAPPING, JOB, RUN_ID, START, END),
    framework post-load stages excluded, optional time window applied
    *before* the dedup (equivalent, because the window is on CREATED_DTTM
    and the dedup keeps the newest CREATED_DTTM). STATUS is upper-cased.
    Binds :hours when ``hours`` is set."""
    file_size = "a.FILE_SIZE" if has_file_size else "CAST(NULL AS NUMBER)"
    time_pred = ("\n      AND a.CREATED_DTTM >= SYSTIMESTAMP - NUMTODSINTERVAL(:hours, 'HOUR')"
                 if hours else "")
    return f"""\
WITH latest_audit AS (
    SELECT WORKFLOW_NM, MAPPING_NM, JOB_NM, RUN_ID, START_DTTM, END_DTTM,
           STATUS, STAGE, TARGETNAME, DATASET_NM, REJECT_COUNT, TARGET_COUNT,
           TOTAL_COUNT, FILE_SIZE, ERROR_MSG, CREATED_DTTM, UPDATED_DTTM,
           DURATION_SECONDS
    FROM (
        SELECT
            a.WORKFLOW_NM, a.MAPPING_NM, a.JOB_NM, a.RUN_ID, a.START_DTTM, a.END_DTTM,
            UPPER(TRIM(a.STATUS)) AS STATUS, a.STAGE, a.TARGETNAME,
            REGEXP_REPLACE(a.TARGETNAME, '^[^.]+\\.', '') AS DATASET_NM,
            NVL(a.REJECT_COUNT, 0) AS REJECT_COUNT,
            NVL(a.TARGET_COUNT, 0) AS TARGET_COUNT,
            NVL(a.REJECT_COUNT, 0) + NVL(a.TARGET_COUNT, 0) AS TOTAL_COUNT,
            {file_size} AS FILE_SIZE, a.ERROR_MSG, a.CREATED_DTTM, a.UPDATED_DTTM,
            CAST(
                (CAST(a.UPDATED_DTTM AS DATE) - CAST(a.CREATED_DTTM AS DATE)) * 86400
                AS NUMBER(18,3)
            ) AS DURATION_SECONDS,
            ROW_NUMBER() OVER (
                PARTITION BY a.WORKFLOW_NM, a.MAPPING_NM, a.JOB_NM, a.RUN_ID,
                             a.START_DTTM, a.END_DTTM
                ORDER BY a.CREATED_DTTM DESC, a.ROWID DESC
            ) AS RN__
        FROM {audit_schema}.INFA_PROCESS_EXEC_AUDIT a
        WHERE {_load_rows_filter("a")}{time_pred}
    )
    WHERE RN__ = 1
)
"""
_LATEST_CTE = _latest_cte("CHARTER")


def _cte_for(connection: Optional[str], hours: Optional[int]) -> Tuple[str, str, Dict[str, Any]]:
    """(audit_schema, cte_sql, params) for a time-windowed query."""
    audit_schema = _audit_schema(connection)
    has_fs = "FILE_SIZE" in _audit_columns(audit_schema, connection)
    h = hours if hours and hours > 0 else None
    return audit_schema, _latest_cte(audit_schema, h, has_fs), ({"hours": h} if h else {})


# ---------------------------------------------------------------------------
# Step 3u: records-sums filter — count only `_eh` mappings.
# This is the SQL pattern provided by the user:
#
#     SELECT SUM(target_count + reject_count)
#       FROM INFA_PROCESS_EXEC_AUDIT
#      WHERE LOWER(mapping_nm) LIKE '%_eh%';
#
# Inlined as CASE WHEN inside the existing aggregate queries so we don't
# need a separate query/merge step. ESCAPE '\' forces literal underscore.
# ---------------------------------------------------------------------------
_EH_ONLY_FILTER = "UPPER(MAPPING_NM) LIKE '%\\_EH%' ESCAPE '\\'"


# ===========================================================================
# Section 1 — Headline KPIs (with optional hours filter)
# ===========================================================================
def get_overview_kpis(connection: Optional[str] = None,
                      hours: Optional[int] = None) -> Dict[str, Any]:
    # Query 1 — the main audit aggregates. Must succeed.
    # Step 3u: records sums wrapped in CASE WHEN {_EH_ONLY_FILTER} so
    # only _eh mapping rows contribute. Other status/run counts unchanged.
    audit_schema, cte, params = _cte_for(connection, hours)
    where = "1=1"
    sql = cte + f"""
SELECT
    COUNT(DISTINCT {_NORMALIZE_WORKFLOW_EXPR_BARE}
        || '|' || TO_CHAR(TRUNC(CAST(CREATED_DTTM AS DATE)), 'YYYY-MM-DD'))  AS WORKFLOW_RUNS,
    SUM(CASE WHEN UPPER(STATUS) = 'SUCCESS' THEN 1 ELSE 0 END)              AS SUCCESS_RUNS,
    SUM(CASE WHEN UPPER(STATUS) IN ('FAILED','FAILURE') THEN 1 ELSE 0 END)  AS FAILED_RUNS,
    SUM(CASE WHEN UPPER(STATUS) = 'ABORTED' THEN 1 ELSE 0 END)              AS ABORTED_RUNS,
    -- Success rate is computed over TERMINAL outcomes only
    -- (success + failed/failure). Aborted / NULL / transient states are
    -- intentionally excluded from the denominator.
    ROUND(
        100 * SUM(CASE WHEN UPPER(STATUS) = 'SUCCESS' THEN 1 ELSE 0 END)
            / NULLIF(SUM(CASE WHEN UPPER(STATUS) IN ('SUCCESS','FAILED','FAILURE')
                              THEN 1 ELSE 0 END), 0),
        4
    )                                                                       AS SUCCESS_RATE_PCT,
    -- Records sums count only _eh mapping rows (see _EH_ONLY_FILTER).
    SUM(CASE WHEN {_EH_ONLY_FILTER} THEN TARGET_COUNT ELSE 0 END)              AS TOTAL_TARGET_RECORDS,
    SUM(CASE WHEN {_EH_ONLY_FILTER} THEN REJECT_COUNT ELSE 0 END)              AS TOTAL_REJECT_RECORDS,
    SUM(CASE WHEN {_EH_ONLY_FILTER} THEN TARGET_COUNT + REJECT_COUNT ELSE 0 END) AS TOTAL_PROCESSED_RECORDS,
    ROUND(100 * SUM(CASE WHEN {_EH_ONLY_FILTER} THEN REJECT_COUNT ELSE 0 END)
              / NULLIF(SUM(CASE WHEN {_EH_ONLY_FILTER} THEN TARGET_COUNT + REJECT_COUNT ELSE 0 END), 0),
          6)                                                                AS OVERALL_REJECT_PCT,
    COUNT(DISTINCT WORKFLOW_NM)                                             AS DISTINCT_WORKFLOWS,
    COUNT(DISTINCT JOB_NM)                                                  AS DISTINCT_JOBS,
    COUNT(DISTINCT DATASET_NM)                                              AS DISTINCT_DATASETS,
    MIN(CREATED_DTTM)                                                       AS FIRST_RUN_AT,
    MAX(UPDATED_DTTM)                                                       AS LATEST_RUN_AT
FROM latest_audit
WHERE {where}
"""
    cols, rows = _run(sql, params, connection)
    items = _as_dicts(cols, rows)
    result = items[0] if items else {}

    # Query 2 — configured-jobs count from the cfg table.
    # Run separately and swallow errors so the main KPIs always render.
    try:
        _, cfg_rows = _run(
            f"SELECT COUNT(*) FROM {audit_schema}.INFA_PROCESS_METADATA_CFG",
            connection=connection,
        )
        result["TOTAL_CONFIGURED_JOBS"] = (
            int(cfg_rows[0][0]) if cfg_rows and cfg_rows[0] else None
        )
    except Exception as exc:                                  # noqa: BLE001
        log.warning("INFA_PROCESS_METADATA_CFG count failed: %s", exc)
        result["TOTAL_CONFIGURED_JOBS"] = None

    return result


# ===========================================================================
# Section 20 — Scorecard (unfiltered — shows its own native windows)
# ===========================================================================
_SCORECARD_WINDOWS = (
    ("Last 24 hours", "SYSTIMESTAMP - INTERVAL '24' HOUR"),
    ("Last 48 hours", "SYSTIMESTAMP - INTERVAL '48' HOUR"),
    ("Last 7 days",   "SYSTIMESTAMP - INTERVAL '7' DAY"),
    ("Last 30 days",  "SYSTIMESTAMP - INTERVAL '30' DAY"),
    ("Lifetime",      None),
)


def get_scorecard(connection: Optional[str] = None) -> List[Dict[str, Any]]:
    """One row per window. audit-insights-v2: a single pass over the
    deduped CTE with conditional aggregates (was 5 UNION ALL scans)."""
    audit_schema, cte, _ = _cte_for(connection, None)
    wf_key = (f"{_NORMALIZE_WORKFLOW_EXPR_BARE} "
              "|| '|' || TO_CHAR(TRUNC(CAST(CREATED_DTTM AS DATE)), 'YYYY-MM-DD')")
    sel: List[str] = []
    for k, (_label, since) in enumerate(_SCORECARD_WINDOWS):
        in_win = f"CREATED_DTTM >= {since}" if since else "1=1"
        sel.append(f"COUNT(DISTINCT CASE WHEN {in_win} THEN {wf_key} END) AS WR{k}")
        sel.append(f"SUM(CASE WHEN {in_win} AND {_EH_ONLY_FILTER} THEN TARGET_COUNT ELSE 0 END) AS TG{k}")
        sel.append(f"SUM(CASE WHEN {in_win} AND {_EH_ONLY_FILTER} THEN REJECT_COUNT ELSE 0 END) AS RJ{k}")
        sel.append(f"SUM(CASE WHEN {in_win} AND {_EH_ONLY_FILTER} THEN TOTAL_COUNT ELSE 0 END) AS TT{k}")
    sql_sums = cte + "SELECT " + ",\n       ".join(sel) + "\nFROM latest_audit\n"
    cols_a, rows_a = _run(sql_sums, connection=connection)
    row = dict(zip(cols_a, rows_a[0])) if rows_a else {}
    items = scorecard_rows_from_aggregates(row)

    # -- Query B: failure counts per window, from raw audit (no dedup).
    # If this fails, NON_SUCCESS is reported as None per row; the main
    # scorecard still renders.
    period_to_key = {
        "Last 24 hours": "FAIL_24H",
        "Last 48 hours": "FAIL_48H",
        "Last 7 days":   "FAIL_7D",
        "Last 30 days":  "FAIL_30D",
        "Lifetime":      "FAIL_LT",
    }
    fail_dict: Dict[str, int] = {}
    try:
        sql_fails = f"""
SELECT
  SUM(CASE WHEN CREATED_DTTM >= SYSTIMESTAMP - INTERVAL '24' HOUR
            AND UPPER(STATUS) IN ('FAILED','FAILURE') THEN 1 ELSE 0 END) AS FAIL_24H,
  SUM(CASE WHEN CREATED_DTTM >= SYSTIMESTAMP - INTERVAL '48' HOUR
            AND UPPER(STATUS) IN ('FAILED','FAILURE') THEN 1 ELSE 0 END) AS FAIL_48H,
  SUM(CASE WHEN CREATED_DTTM >= SYSTIMESTAMP - INTERVAL '7' DAY
            AND UPPER(STATUS) IN ('FAILED','FAILURE') THEN 1 ELSE 0 END) AS FAIL_7D,
  SUM(CASE WHEN CREATED_DTTM >= SYSTIMESTAMP - INTERVAL '30' DAY
            AND UPPER(STATUS) IN ('FAILED','FAILURE') THEN 1 ELSE 0 END) AS FAIL_30D,
  SUM(CASE WHEN UPPER(STATUS) IN ('FAILED','FAILURE') THEN 1 ELSE 0 END) AS FAIL_LT
FROM {audit_schema}.INFA_PROCESS_EXEC_AUDIT
WHERE {_load_rows_filter("")}
"""
        cols_b, rows_b = _run(sql_fails, connection=connection)
        if rows_b and rows_b[0]:
            fail_dict = {c: (int(v) if v is not None else 0)
                         for c, v in zip(cols_b, rows_b[0])}
    except Exception as exc:                                  # noqa: BLE001
        log.warning("scorecard failure-counts query failed: %s", exc)

    # Merge: attach NON_SUCCESS to each period row.
    for item in items:
        key = period_to_key.get(item.get("PERIOD"))
        item["NON_SUCCESS"] = fail_dict.get(key) if key else None

    return items


def scorecard_rows_from_aggregates(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Unpivot the single-pass aggregates into the legacy row shape."""
    def num(v):
        if v is None:
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            return v
    items: List[Dict[str, Any]] = []
    for k, (label, _since) in enumerate(_SCORECARD_WINDOWS):
        tg, rj, tt = num(row.get(f"TG{k}")), num(row.get(f"RJ{k}")), num(row.get(f"TT{k}"))
        items.append({
            "PERIOD": label,
            "WORKFLOW_RUNS": num(row.get(f"WR{k}")) or 0,
            "TARGETS": tg,
            "REJECTS": rj,
            "TOTAL_RECORDS": tt,
            "REJECT_PCT": (round(100.0 * rj / tt, 6) if tt and rj is not None else None),
        })
    return items


# ===========================================================================
# Scorecard drill-down — raw audit rows for period + filter
# ===========================================================================
_PERIOD_INTERVALS: Dict[str, Optional[str]] = {
    "24h":       "INTERVAL '24' HOUR",
    "48h":       "INTERVAL '48' HOUR",
    "7d":        "INTERVAL '7' DAY",
    "30d":       "INTERVAL '30' DAY",
    "lifetime":  None,
}

_FILTER_CLAUSES: Dict[str, str] = {
    "all":      "",
    "failures": " AND UPPER(STATUS) IN ('FAILED','FAILURE')",
    "rejects":  " AND NVL(REJECT_COUNT, 0) > 0",
    # workflow_runs is handled with a completely different SQL shape
    # (ROW_NUMBER() dedup per normalized_workflow + run_date); the value
    # below is unused but present so validation passes.
    "workflow_runs": "",
}


def get_scorecard_drilldown(
    period: str = "lifetime",
    filter_: str = "all",
    connection: Optional[str] = None,
    limit: int = 500,
) -> List[Dict[str, Any]]:
    """Return raw audit rows for a given period + filter, capped at `limit`."""
    audit_schema = _audit_schema(connection)  # eh-audit-schema-drilldown-fix-v1
    if period not in _PERIOD_INTERVALS:
        raise ValueError(f"unknown period: {period!r}")
    if filter_ not in _FILTER_CLAUSES:
        raise ValueError(f"unknown filter: {filter_!r}")

    interval_expr = _PERIOD_INTERVALS[period]
    time_clause = "" if interval_expr is None \
        else f" AND CREATED_DTTM >= SYSTIMESTAMP - {interval_expr}"

    try:
        limit_int = max(1, min(int(limit), 5000))
    except Exception:                                         # noqa: BLE001
        limit_int = 500

    # ----------------------------------------------------------------------
    # workflow_runs: one row per (normalized_workflow_nm, run_date), picking
    # the latest audit row in that group via ROW_NUMBER().
    # ----------------------------------------------------------------------
    if filter_ == "workflow_runs":
        sql = f"""
SELECT *
FROM (
    SELECT
        WORKFLOW_NM,
        RUN_DATE,
        RUN_ID,
        STATUS,
        STAGE,
        CREATED_DTTM,
        UPDATED_DTTM,
        DURATION_MIN,
        ERROR_MSG_SNIPPET
    FROM (
        SELECT
            {_NORMALIZE_WORKFLOW_EXPR} AS WORKFLOW_NM,
            TRUNC(CAST(a.CREATED_DTTM AS DATE)) AS RUN_DATE,
            a.RUN_ID,
            UPPER(a.STATUS) AS STATUS,
            UPPER(a.STAGE) AS STAGE,
            a.CREATED_DTTM,
            a.UPDATED_DTTM,
            ROUND(
                (CAST(a.UPDATED_DTTM AS DATE) - CAST(a.CREATED_DTTM AS DATE)) * 86400 / 60,
                2
            ) AS DURATION_MIN,
            SUBSTR(a.ERROR_MSG, 1, 500) AS ERROR_MSG_SNIPPET,
            ROW_NUMBER() OVER (
                PARTITION BY
                    {_NORMALIZE_WORKFLOW_EXPR},
                    TRUNC(CAST(a.CREATED_DTTM AS DATE))
                ORDER BY
                    a.CREATED_DTTM DESC,
                    a.UPDATED_DTTM DESC,
                    a.RUN_ID         DESC
            ) AS rn
        FROM {audit_schema}.INFA_PROCESS_EXEC_AUDIT a
        WHERE {_load_rows_filter("a")}{time_clause}
    )
    WHERE rn = 1
    ORDER BY RUN_DATE DESC, CREATED_DTTM DESC, WORKFLOW_NM
)
WHERE ROWNUM <= :limit
"""
        cols, rows = _run(sql, {"limit": limit_int}, connection)
        return _as_dicts(cols, rows)

    # ----------------------------------------------------------------------
    # all / failures / rejects: raw audit rows in window with optional filter.
    # ----------------------------------------------------------------------
    filter_clause = _FILTER_CLAUSES[filter_]

    sql = f"""
SELECT *
FROM (
    SELECT
        a.WORKFLOW_NM,
        a.MAPPING_NM,
        a.JOB_NM,
        a.RUN_ID,
        a.STATUS,
        a.STAGE,
        a.TARGETNAME,
        REGEXP_REPLACE(a.TARGETNAME, '^[^.]+\\.', '') AS DATASET_NM,
        NVL(a.REJECT_COUNT, 0) AS REJECT_COUNT,
        NVL(a.TARGET_COUNT, 0) AS TARGET_COUNT,
        NVL(a.REJECT_COUNT, 0) + NVL(a.TARGET_COUNT, 0) AS TOTAL_COUNT,
        a.START_DTTM,
        a.END_DTTM,
        a.CREATED_DTTM,
        a.UPDATED_DTTM,
        ROUND(
            (CAST(a.UPDATED_DTTM AS DATE) - CAST(a.CREATED_DTTM AS DATE)) * 86400 / 60,
            2
        ) AS DURATION_MIN,
        SUBSTR(a.ERROR_MSG, 1, 500) AS ERROR_MSG_SNIPPET
    FROM {audit_schema}.INFA_PROCESS_EXEC_AUDIT a
    WHERE {_load_rows_filter("a")}{time_clause}{filter_clause}
    ORDER BY a.CREATED_DTTM DESC
)
WHERE ROWNUM <= :limit
"""
    cols, rows = _run(sql, {"limit": limit_int}, connection)
    return _as_dicts(cols, rows)


# ===========================================================================
# Section 2 — Dataset throughput
# ===========================================================================
def get_dataset_throughput(connection: Optional[str] = None,
                           hours: Optional[int] = None) -> List[Dict[str, Any]]:
    tc, params = "", {}
    audit_schema, cte, params = _cte_for(connection, hours)
    sql = cte + f"""
SELECT
    DATASET_NM,
    MAX(TARGETNAME)                                                                  AS TARGETNAME,
    COUNT(*)                                                                         AS RUN_CNT,
    ROUND(AVG(TOTAL_COUNT), 0)                                                       AS AVG_RECORDS_PROCESSED,
    ROUND(AVG(DURATION_SECONDS) / 60, 2)                                             AS AVG_PROCESSING_TIME_MIN,
    ROUND(AVG(TOTAL_COUNT) / NULLIF(AVG(DURATION_SECONDS) / 60, 0), 0)               AS THROUGHPUT_RECORDS_PER_MIN,
    SUM(TARGET_COUNT)                                                                AS TOTAL_TARGET_RECORDS,
    SUM(REJECT_COUNT)                                                                AS TOTAL_REJECT_RECORDS,
    ROUND(100 * SUM(REJECT_COUNT) / NULLIF(SUM(TOTAL_COUNT), 0), 6)                  AS REJECT_PCT,
    MAX(TOTAL_COUNT)                                                                 AS MAX_RECORDS_IN_SINGLE_RUN,
    ROUND(MAX(DURATION_SECONDS) / 60, 2)                                             AS MAX_DURATION_MIN
FROM latest_audit
WHERE STATUS = 'SUCCESS'{tc}
GROUP BY DATASET_NM
ORDER BY AVG_RECORDS_PROCESSED DESC NULLS LAST
"""
    cols, rows = _run(sql, params, connection)
    return _as_dicts(cols, rows)


# ===========================================================================
# Section 4 — Top rejects
# ===========================================================================
def get_top_rejects(connection: Optional[str] = None,
                    hours: Optional[int] = None) -> List[Dict[str, Any]]:
    tc, params = "", {}
    audit_schema, cte, params = _cte_for(connection, hours)
    sql = cte + f"""
SELECT
    DATASET_NM,
    SUM(REJECT_COUNT)                                                       AS TOTAL_REJECTS,
    SUM(TARGET_COUNT)                                                       AS TOTAL_TARGETS,
    SUM(TOTAL_COUNT)                                                        AS TOTAL_PROCESSED,
    ROUND(100 * SUM(REJECT_COUNT) / NULLIF(SUM(TOTAL_COUNT), 0), 6)         AS REJECT_PCT,
    COUNT(*)                                                                AS RUN_CNT,
    SUM(CASE WHEN REJECT_COUNT > 0 THEN 1 ELSE 0 END)                       AS RUNS_WITH_REJECTS,
    MAX(REJECT_COUNT)                                                       AS WORST_SINGLE_RUN_REJECTS
FROM latest_audit
WHERE STATUS = 'SUCCESS'{tc}
GROUP BY DATASET_NM
HAVING SUM(REJECT_COUNT) > 0
ORDER BY TOTAL_REJECTS DESC
"""
    cols, rows = _run(sql, params, connection)
    return _as_dicts(cols, rows)


# ===========================================================================
# Section 17 — Compute budget
# ===========================================================================
def get_compute_budget(connection: Optional[str] = None,
                       hours: Optional[int] = None) -> List[Dict[str, Any]]:
    tc, params = "", {}
    audit_schema, cte, params = _cte_for(connection, hours)
    sql = cte + f"""
, totals AS (
    SELECT SUM(DURATION_SECONDS) AS GRAND_TOTAL_SEC
    FROM latest_audit
    WHERE STATUS = 'SUCCESS'{tc}
)
SELECT
    v.DATASET_NM,
    COUNT(*)                                                                AS RUN_CNT,
    ROUND(SUM(v.DURATION_SECONDS) / 60, 2)                                  AS TOTAL_COMPUTE_MIN,
    ROUND(SUM(v.DURATION_SECONDS) / 3600, 2)                                AS TOTAL_COMPUTE_HR,
    ROUND(100 * SUM(v.DURATION_SECONDS)
              / NULLIF(t.GRAND_TOTAL_SEC, 0), 2)                            AS PCT_OF_TOTAL_COMPUTE,
    SUM(v.TOTAL_COUNT)                                                      AS TOTAL_RECORDS,
    ROUND(SUM(v.TOTAL_COUNT)
              / NULLIF(SUM(v.DURATION_SECONDS) / 60, 0), 0)                 AS AGGREGATE_RPM
FROM latest_audit v
CROSS JOIN totals t
WHERE v.STATUS = 'SUCCESS'{tc}
GROUP BY v.DATASET_NM, t.GRAND_TOTAL_SEC
ORDER BY TOTAL_COMPUTE_MIN DESC NULLS LAST
"""
    cols, rows = _run(sql, params, connection)
    return _as_dicts(cols, rows)


# ===========================================================================
# Section 9 — Duration percentiles
# ===========================================================================
def get_duration_percentiles(connection: Optional[str] = None,
                             hours: Optional[int] = None) -> List[Dict[str, Any]]:
    tc, params = "", {}
    audit_schema, cte, params = _cte_for(connection, hours)
    sql = cte + f"""
SELECT
    DATASET_NM,
    COUNT(*)                                                                                 AS RUN_CNT,
    ROUND(MIN(DURATION_SECONDS) / 60, 2)                                                     AS MIN_MIN,
    ROUND(PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY DURATION_SECONDS) / 60, 2)            AS P50_MIN,
    ROUND(PERCENTILE_CONT(0.90) WITHIN GROUP (ORDER BY DURATION_SECONDS) / 60, 2)            AS P90_MIN,
    ROUND(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY DURATION_SECONDS) / 60, 2)            AS P95_MIN,
    ROUND(PERCENTILE_CONT(0.99) WITHIN GROUP (ORDER BY DURATION_SECONDS) / 60, 2)            AS P99_MIN,
    ROUND(MAX(DURATION_SECONDS) / 60, 2)                                                     AS MAX_MIN,
    ROUND(AVG(DURATION_SECONDS) / 60, 2)                                                     AS AVG_MIN
FROM latest_audit
WHERE STATUS = 'SUCCESS'{tc}
GROUP BY DATASET_NM
ORDER BY P95_MIN DESC NULLS LAST
"""
    cols, rows = _run(sql, params, connection)
    return _as_dicts(cols, rows)


# ===========================================================================
# Section 10 — Volume percentiles
# ===========================================================================
def get_volume_percentiles(connection: Optional[str] = None,
                           hours: Optional[int] = None) -> List[Dict[str, Any]]:
    tc, params = "", {}
    audit_schema, cte, params = _cte_for(connection, hours)
    sql = cte + f"""
SELECT
    DATASET_NM,
    COUNT(*)                                                                                 AS RUN_CNT,
    MIN(TOTAL_COUNT)                                                                         AS MIN_TOTAL,
    PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY TOTAL_COUNT)                                AS P50_TOTAL,
    PERCENTILE_CONT(0.90) WITHIN GROUP (ORDER BY TOTAL_COUNT)                                AS P90_TOTAL,
    PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY TOTAL_COUNT)                                AS P95_TOTAL,
    PERCENTILE_CONT(0.99) WITHIN GROUP (ORDER BY TOTAL_COUNT)                                AS P99_TOTAL,
    MAX(TOTAL_COUNT)                                                                         AS MAX_TOTAL,
    ROUND(AVG(TOTAL_COUNT), 0)                                                               AS AVG_TOTAL
FROM latest_audit
WHERE STATUS = 'SUCCESS'{tc}
GROUP BY DATASET_NM
ORDER BY AVG_TOTAL DESC NULLS LAST
"""
    cols, rows = _run(sql, params, connection)
    return _as_dicts(cols, rows)


# ===========================================================================
# Section 3 — Per-job detail
# ===========================================================================
def get_job_detail(connection: Optional[str] = None,
                   hours: Optional[int] = None) -> List[Dict[str, Any]]:
    audit_schema, cte, params = _cte_for(connection, hours)
    where = "1=1"
    sql = cte + f"""
SELECT
    WORKFLOW_NM, MAPPING_NM, JOB_NM, DATASET_NM,
    COUNT(*)                                                                AS RUN_CNT,
    SUM(CASE WHEN STATUS = 'SUCCESS' THEN 1 ELSE 0 END)                     AS SUCCESS_CNT,
    SUM(CASE WHEN NVL(STATUS, '?') != 'SUCCESS' THEN 1 ELSE 0 END)          AS NON_SUCCESS_CNT,
    ROUND(100 * SUM(CASE WHEN STATUS = 'SUCCESS' THEN 1 ELSE 0 END)
              / NULLIF(COUNT(*), 0), 2)                                     AS SUCCESS_RATE_PCT,
    SUM(TARGET_COUNT)                                                       AS TOTAL_TARGETS,
    SUM(REJECT_COUNT)                                                       AS TOTAL_REJECTS,
    ROUND(100 * SUM(REJECT_COUNT) / NULLIF(SUM(TOTAL_COUNT), 0), 6)         AS REJECT_PCT,
    ROUND(AVG(TOTAL_COUNT), 0)                                              AS AVG_TOTAL_RECORDS,
    ROUND(AVG(DURATION_SECONDS) / 60, 2)                                    AS AVG_DURATION_MIN,
    ROUND(MAX(DURATION_SECONDS) / 60, 2)                                    AS MAX_DURATION_MIN
FROM latest_audit
WHERE {where}
GROUP BY WORKFLOW_NM, MAPPING_NM, JOB_NM, DATASET_NM
ORDER BY TOTAL_TARGETS DESC NULLS LAST
"""
    cols, rows = _run(sql, params, connection)
    return _as_dicts(cols, rows)


# ===========================================================================
# Section 7 — Re-runs (reads full audit, NOT latest_audit)
# ===========================================================================
def get_reruns(connection: Optional[str] = None,
               hours: Optional[int] = None) -> List[Dict[str, Any]]:
    tc, params = _time_clause(hours)
    where = _load_rows_filter("") + tc
    audit_schema = _audit_schema(connection)
    sql = f"""
SELECT * FROM (
SELECT
    WORKFLOW_NM, MAPPING_NM, JOB_NM, START_DTTM, END_DTTM,
    COUNT(*)                                                                AS ATTEMPT_CNT,
    MIN(CREATED_DTTM)                                                       AS FIRST_ATTEMPT_AT,
    MAX(CREATED_DTTM)                                                       AS LAST_ATTEMPT_AT,
    SUBSTR(LISTAGG(SUBSTR(STATUS, 1, 20), ' -> ') WITHIN GROUP (ORDER BY CREATED_DTTM), 1, 1000) AS STATUS_PROGRESSION
FROM {audit_schema}.INFA_PROCESS_EXEC_AUDIT
WHERE {where}
GROUP BY WORKFLOW_NM, MAPPING_NM, JOB_NM, START_DTTM, END_DTTM
HAVING COUNT(*) > 1
ORDER BY ATTEMPT_CNT DESC, JOB_NM
) WHERE ROWNUM <= 2000
"""
    cols, rows = _run(sql, params, connection)
    return _as_dicts(cols, rows)


# ===========================================================================
# Section 30 — Charter file transfer summary
# ===========================================================================
def get_charter_file_transfers(
    connection: Optional[str] = None,
    hours: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Summarize Charter S3 uploads (ct-prod:*) within the selected window.

    One row per logical extract — multi-part filenames matching
    '..._<N>.txt.gz.gpg' are collapsed back to '.txt.gz.gpg'. Status is
    'ALERT' if any part failed, else the latest status by updated_dttm.
    """
    # Time filter on UPDATED_DTTM (when the upload finished). Replaces the
    # original 'TRUNC(updated_dttm) = TRUNC(SYSDATE-1)' hardcode with the
    # caller-supplied window.
    if hours is None or int(hours) <= 0:
        time_clause = ""
        params: Dict[str, Any] = {}
    else:
        time_clause = (
            " AND UPDATED_DTTM >= SYSTIMESTAMP - NUMTODSINTERVAL(:hours, 'HOUR')"
        )
        params = {"hours": int(hours)}

    audit_schema = _audit_schema(connection)
    sql = f"""
SELECT
    REGEXP_REPLACE(
        REGEXP_REPLACE(LOWER(TARGETNAME), '^ct-prod:', ''),
        '_[0-9]+\\.txt\\.gz\\.gpg$', '.txt.gz.gpg'
    ) AS EXTRACT_NAME,
    COUNT(*)                                 AS PART_COUNT,
    SUM(NVL(TARGET_COUNT, 0))                AS TARGET_COUNT,
    TO_CHAR(MAX(UPDATED_DTTM), 'YYYY-MM-DD HH24:MI:SS') AS CHARTER_UPLOAD_DTTM,
    CASE
        WHEN SUM(CASE WHEN UPPER(STATUS) IN ('FAILED','FAILURE') THEN 1 ELSE 0 END) > 0
        THEN 'ALERT'
        ELSE MAX(STATUS) KEEP (DENSE_RANK LAST ORDER BY UPDATED_DTTM)
    END                                      AS CHARTER_S3_UPLOAD_STATUS
FROM {audit_schema}.INFA_PROCESS_EXEC_AUDIT
WHERE LOWER(TARGETNAME) LIKE '%ct-prod%'
  AND LOWER(TARGETNAME) NOT LIKE '%.done%'{time_clause}
GROUP BY
    REGEXP_REPLACE(
        REGEXP_REPLACE(LOWER(TARGETNAME), '^ct-prod:', ''),
        '_[0-9]+\\.txt\\.gz\\.gpg$', '.txt.gz.gpg'
    )
ORDER BY MAX(UPDATED_DTTM) DESC
"""
    cols, rows = _run(sql, params, connection)
    return _as_dicts(cols, rows)
