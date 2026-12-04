# glean-uniform-v2
"""
Uniform Claude prompt: the single source of truth for every prompt the
Studio sends to Claude (AI data reliability and S2TM), the parser for what
comes back, and the report builder that turns executed tests into a
reasoned, colour-coded run report.

Public API
----------
PROMPT_VERSION                       -- bump on any wording/contract change
describe()                           -- version, sections, schema, enums (for the UI "Prompt" drawer)
render_prompt(mode, context)         -- mode "table" (profile) or "s2tm" (mapping workbook)
parse_response(text)                 -- new fenced JSON object + legacy JSON array + legacy ---START--- blocks
test_to_scenario(test)               -- uniform test -> persisted scenario shape
explain(test, result)                -- (observed_text, reasoning) plain-English line per executed test
merge_discrepancies(glean, tests)    -- Glean-reported + execution-confirmed discrepancies
build_report(entries, ...)           -- full report (summary, breakdowns, tests, discrepancies)
report_from_run(run, scenarios, ...) -- report for a persisted run
"""
from __future__ import annotations

import datetime as _dt
import json
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

PROMPT_VERSION = "2.0.0"
PROMPT_ID = "glean-uniform-v2"
END_MARKER = "===MAPPING_VALIDATION_SUMMARY_END==="

CATEGORIES = [
    "completeness", "uniqueness", "validity", "consistency", "referential",
    "timeliness", "reconciliation", "business_rule", "s2t_mapping",
]
DISCREPANCY_TYPES = [
    "mapping_mismatch", "type_mismatch", "length_truncation", "null_handling",
    "transformation_logic", "missing_column", "extra_column", "key_mismatch",
    "data_drift",
]
SEVERITIES = ["critical", "high", "medium", "low"]
SEVERITY_WEIGHT = {"critical": 4, "high": 3, "medium": 2, "low": 1}

CATEGORY_LABEL = {
    "completeness": "Completeness", "uniqueness": "Uniqueness", "validity": "Validity",
    "consistency": "Consistency", "referential": "Referential integrity",
    "timeliness": "Timeliness", "reconciliation": "Reconciliation",
    "business_rule": "Business rule", "s2t_mapping": "Source-to-target mapping",
}

# legacy scenario `type` -> uniform category
TYPE_TO_CATEGORY = {
    "NOT_NULL": "completeness", "NULL": "completeness", "NULLS": "completeness",
    "COMPLETENESS": "completeness", "MISSING": "completeness",
    "UNIQUE": "uniqueness", "PK": "uniqueness", "DUPLICATE": "uniqueness",
    "UNIQUENESS": "uniqueness",
    "DOMAIN": "validity", "RANGE": "validity", "REGEX": "validity", "FORMAT": "validity",
    "VALIDITY": "validity", "PATTERN": "validity",
    "CONSISTENCY": "consistency", "CROSS_FIELD": "consistency",
    "REFERENTIAL": "referential", "FK": "referential", "ORPHAN": "referential",
    "LOOKUP": "referential",
    "FRESHNESS": "timeliness", "TIMELINESS": "timeliness", "LATENCY": "timeliness",
    "VOLUME": "reconciliation", "RECONCILIATION": "reconciliation", "COUNT": "reconciliation",
    "ROW_COUNT": "reconciliation",
    "CUSTOM": "business_rule", "BUSINESS_RULE": "business_rule", "BUSINESS": "business_rule",
    "S2T_MAPPING": "s2t_mapping", "MAPPING": "s2t_mapping", "TRANSFORMATION": "s2t_mapping",
    "DIRECT_MAPPING": "s2t_mapping", "DIRECT_MOVE": "s2t_mapping", "DEFAULT_VALUE": "s2t_mapping",
}
# uniform category -> legacy severity / type the persistence layer accepts
_SEV_TO_LEGACY = {"critical": "CRITICAL", "high": "WARNING", "medium": "WARNING", "low": "INFO"}
_LEGACY_TO_SEV = {"CRITICAL": "critical", "ERROR": "high", "HIGH": "high", "WARNING": "medium",
                  "WARN": "medium", "MEDIUM": "medium", "INFO": "low", "LOW": "low"}


# =============================================================================
# 1. Prompt template
# =============================================================================
_ROLE = (
    "You are a senior data quality engineer for an Oracle data warehouse. You design\n"
    "executable validation tests and find discrepancies, and you explain every finding\n"
    "with evidence a reviewer can check."
)

_GROUNDING = [
    "Use ONLY the evidence in CONTEXT (schemas, column statistics, comments, sample rows,"
    " the attached mapping). Do not invent tables, columns, codes or thresholds.",
    "Every test rationale and every discrepancy evidence must cite the fact it relies on"
    " (e.g. 'SITE_KEY nulls=1,284 of 181,244 rows', 'mapping row 14 says VARCHAR2(50)').",
    "When the evidence is not enough to decide something, write 'insufficient evidence: <what"
    " is missing>' in `assumptions` instead of guessing. Never fabricate a number.",
    "Copy identifiers exactly as shown (UPPER_CASE with underscores). Never apply markdown"
    " formatting to identifiers.",
]

_SQL_RULES = [
    "Dialect: Oracle 19c SQL. Exactly ONE SELECT or WITH statement per test.",
    "Read-only: no INSERT/UPDATE/DELETE/MERGE/DDL/GRANT, no PL/SQL blocks, no database links,"
    " no DBA_/V$ views, no sequences.",
    "Bind-safe: no bind placeholders (:x), no substitution variables (&x). Use literals:"
    " DATE 'YYYY-MM-DD', TIMESTAMP 'YYYY-MM-DD HH24:MI:SS', single-quoted strings with"
    " embedded quotes doubled.",
    "No trailing ';' and no SQL*Plus '/' line (they raise ORA-00933).",
    "Always fully qualify tables as SCHEMA.TABLE.",
    "Null-safe comparisons: use DECODE(a, b, 0, 1) = 1 or (a <> b OR (a IS NULL AND b IS NOT"
    " NULL) OR (a IS NOT NULL AND b IS NULL)) for 'values differ'.",
    "Row-limit: a test either returns the violating rows (key columns + offending values,"
    " GROUP BY where it helps) ending with FETCH FIRST 200 ROWS ONLY, or ONE row with ONE"
    " numeric column aliased FAIL_COUNT, DIFF_COUNT or ROW_CNT. Prefer COUNT(*) AS FAIL_COUNT"
    " on tables above 10 million rows.",
    "Reconciliation: compute the difference inside the SQL (e.g. ABS(src.cnt - tgt.cnt) AS"
    " DIFF_COUNT) so the expected result can be '= 0'.",
    "`expected` must be machine-checkable, one of: '0 rows', '= N', '<= N', '>= N',"
    " 'between N and M', 'within N days', 'within N hours'.",
]

_TEST_DESIGN = [
    "completeness: NOT NULL on primary-key and NOT NULL columns, and on columns whose null %"
    " is unexpectedly high for their meaning.",
    "uniqueness: primary key and natural keys (one row per key per snapshot/date).",
    "validity: domains and ranges taken from column comments, codes seen in the sample,"
    " numeric signs (negative/zero counts), formats for patterned strings.",
    "consistency: cross-column rules (start <= end, part <= total, status vs dates).",
    "referential: *_KEY / *_ID columns that should resolve to a parent table named in CONTEXT.",
    "timeliness: the latest load date for date/snapshot columns.",
    "reconciliation: row counts and amount totals between source and target, or day-over-day"
    " volume bands derived from the row count.",
    "business_rule: rules stated in comments or the mapping that fit no category above.",
    "s2t_mapping: one test per mapping rule (direct move, default, lookup, transformation),"
    " comparing target to source with the mapping's transformation applied.",
]

_DISCREPANCY_RULES = [
    "Compare the mapping/specification with the target metadata and statistics and report"
    " each difference as a discrepancy:",
    "mapping_mismatch (target column fed from a different source than the mapping says),"
    " type_mismatch, length_truncation (target shorter than source), null_handling (NOT NULL"
    " target fed by a nullable source without a default, or unexpected nulls),"
    " transformation_logic (rule is ambiguous, contradictory or not implementable),"
    " missing_column / extra_column, key_mismatch (keys differ or are not unique),"
    " data_drift (statistics contradict the documented meaning).",
    "Each discrepancy needs: evidence (exact facts), impact (what breaks downstream),"
    " recommendation (a concrete fix), severity.",
    "If a test can prove or disprove a discrepancy, list the discrepancy id in that test's"
    " `verifies` array.",
]

_SELF_CHECK = [
    "Every identifier appears in CONTEXT exactly as written.",
    "Every `sql` is one read-only SELECT/WITH with no terminator and no binds.",
    "Every `expected` uses one of the allowed forms.",
    "Every category, type and severity value is from the allowed lists.",
    "Nothing was invented; gaps are listed in `assumptions` as 'insufficient evidence: ...'.",
    "The JSON parses: double quotes, no comments, no trailing commas.",
]


def _schema_block() -> str:
    return "\n".join([
        "{",
        '  "summary": "2-4 sentences: what was analysed and the most important risks",',
        '  "tests": [',
        "    {",
        '      "id": "T01",',
        f'      "category": "{"|".join(CATEGORIES)}",',
        '      "title": "short sentence-case title",',
        '      "rationale": "why this test matters, citing the evidence",',
        '      "sql": "SELECT ... (Oracle, one statement, no terminator)",',
        '      "expected": "0 rows",',
        f'      "severity": "{"|".join(SEVERITIES)}",',
        '      "columns": ["COLUMN_NAME"],',
        '      "mapping_ref": "sheet/row or rule id from the mapping, or null",',
        '      "verifies": ["D01"],',
        '      "confidence": 0.9',
        "    }",
        "  ],",
        '  "discrepancies": [',
        "    {",
        '      "id": "D01",',
        f'      "type": "{"|".join(DISCREPANCY_TYPES)}",',
        '      "source": "SCHEMA.TABLE.COLUMN or mapping reference",',
        '      "target": "SCHEMA.TABLE.COLUMN",',
        '      "evidence": "exact facts from CONTEXT",',
        '      "impact": "what breaks downstream",',
        '      "recommendation": "concrete fix",',
        f'      "severity": "{"|".join(SEVERITIES)}"',
        "    }",
        "  ],",
        '  "assumptions": ["insufficient evidence: ..."],',
        '  "coverage": {',
        '    "columns_total": 0, "columns_tested": 0,',
        '    "mapping_rows_total": 0, "mapping_rows_tested": 0,',
        '    "by_category": {"completeness": 0},',
        '    "not_covered": ["COLUMN or mapping row and why"]',
        "  }",
        "}",
    ])


def _output_contract(end_marker: Optional[str]) -> List[str]:
    lines = [
        "Return ONE JSON object inside a markdown code fence: open with ```json on its own",
        "line, close with ``` on its own line. Nothing before the fence. The fence keeps",
        "underscores in identifiers intact (without it CUSTOMER_NAME_DIM renders as italics",
        "and the SQL breaks).",
    ]
    if end_marker:
        lines.append(f"After the closing fence print exactly one line: {end_marker}")
    else:
        lines.append("Nothing after the closing fence.")
    lines += ["", "JSON SCHEMA (all keys required; use [] or null when empty):", _schema_block()]
    return lines


def describe() -> Dict[str, Any]:
    """Static description of the template for the UI and docs."""
    return {
        "id": PROMPT_ID,
        "version": PROMPT_VERSION,
        "end_marker": END_MARKER,
        "categories": CATEGORIES,
        "category_labels": CATEGORY_LABEL,
        "discrepancy_types": DISCREPANCY_TYPES,
        "severities": SEVERITIES,
        "sections": [
            {"key": "role", "title": "Role", "body": _ROLE},
            {"key": "grounding", "title": "Grounding rules", "body": "\n".join(f"- {x}" for x in _GROUNDING)},
            {"key": "context", "title": "Context", "body": "Filled per request: table profile (columns, types, null %, distinct counts, comments, sample rows, date window) or the attached S2T mapping workbook summary."},
            {"key": "test_design", "title": "Test design", "body": "\n".join(f"- {x}" for x in _TEST_DESIGN)},
            {"key": "sql_rules", "title": "Oracle SQL rules", "body": "\n".join(f"- {x}" for x in _SQL_RULES)},
            {"key": "discrepancies", "title": "Discrepancy analysis", "body": "\n".join(f"- {x}" for x in _DISCREPANCY_RULES)},
            {"key": "output", "title": "Output contract", "body": "\n".join(_output_contract(END_MARKER))},
            {"key": "self_check", "title": "Self-check", "body": "\n".join(f"- {x}" for x in _SELF_CHECK)},
        ],
        "schema": _schema_block(),
    }


# --------------------------------------------------------------- context
_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#]*$")
_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _ident(v: Any) -> str:
    s = str(v or "").strip().upper()
    return s if _ID_RE.match(s) else ""


def _fmt_type(c: Dict[str, Any]) -> str:
    dt = c.get("data_type") or ""
    ln, prec, scale = c.get("data_length"), c.get("data_precision"), c.get("data_scale")
    if dt in ("VARCHAR2", "VARCHAR", "CHAR", "NVARCHAR2", "NCHAR"):
        return f"{dt}({ln})" if ln else dt
    if dt == "NUMBER" and prec:
        return f"NUMBER({prec},{scale})" if scale else f"NUMBER({prec})"
    return dt


def _cell(v: Any, width: int = 32) -> str:
    if v is None:
        return "NULL"
    s = str(v).replace("\n", " ").replace("|", "/")
    return s if len(s) <= width else s[: width - 1] + "…"


def _fmt_int(v: Any) -> str:
    try:
        return f"{int(v):,}"
    except (TypeError, ValueError):
        return "?"


def _table_context(md: Dict[str, Any], max_cols: int = 80, sample_rows: int = 5) -> List[str]:
    schema, table = _ident(md.get("schema")), _ident(md.get("table"))
    fqn = f"{schema}.{table}" if schema else table
    cols: List[Dict[str, Any]] = md.get("columns") or []
    pks: List[str] = [str(p).upper() for p in (md.get("primary_keys") or [])]
    stats: Dict[str, Dict[str, Any]] = md.get("column_stats") or {}
    nulls: Dict[str, Any] = md.get("null_counts") or {}
    distinct: Dict[str, Any] = md.get("distinct_counts_approx") or {}
    comments: Dict[str, str] = md.get("column_comments") or {}
    df = md.get("date_filter") or {}
    df_col = _ident(df.get("column") or md.get("date_filter_column"))
    df_start = str(df.get("start") or md.get("date_filter_start") or "")
    df_end = str(df.get("end") or md.get("date_filter_end") or "")
    df_active = bool(df_col and _ISO_RE.match(df_start[:10]) and _ISO_RE.match(df_end[:10]))

    out = [f"TABLE: {fqn}"]
    rc = md.get("row_count_approx")
    if rc is not None:
        out.append(f"ROW COUNT (approx{', in date window' if df_active else ''}): {_fmt_int(rc)}")
    out.append(f"PRIMARY KEY: {', '.join(pks) if pks else '(none declared - infer natural keys from names and distinct counts, and say so in assumptions)'}")
    if md.get("null_counts_sampled_pct"):
        out.append("NOTE: null counts come from a 1% sample (multiply by ~100 for the full table).")
    if df_active:
        out += [
            "",
            "DATE WINDOW (mandatory in every test, including subqueries and GROUP BY queries):",
            f"  {df_col} >= DATE '{df_start[:10]}' AND {df_col} < DATE '{df_end[:10]}' + 1",
        ]
    out += ["", "COLUMNS (name type nullability [stats]  -- comment):"]
    ordered = [c for c in cols if str(c.get("column_name", "")).upper() in pks] + \
              [c for c in cols if str(c.get("column_name", "")).upper() not in pks]
    for c in ordered[:max_cols]:
        name = str(c.get("column_name") or "")
        st = stats.get(name) or {}
        bits = []
        if name.upper() in pks:
            bits.append("PK")
        np_ = st.get("null_pct")
        if np_ is not None:
            bits.append(f"null%={np_}")
        elif nulls.get(name) is not None:
            bits.append(f"nulls={_fmt_int(nulls.get(name))}")
        if distinct.get(name) is not None:
            bits.append(f"distinct~={_fmt_int(distinct.get(name))}")
        if st.get("is_numeric"):
            if st.get("negative_count") is not None:
                bits.append(f"neg={_fmt_int(st.get('negative_count'))}")
            if st.get("zero_count") is not None:
                bits.append(f"zero={_fmt_int(st.get('zero_count'))}")
        line = f"  {name} {_fmt_type(c)} {'NULL' if c.get('nullable') else 'NOT NULL'}"
        if bits:
            line += f" [{' '.join(bits)}]"
        cmt = (comments.get(name) or "").strip()
        if cmt:
            line += f"  -- {cmt[:240]}"
        out.append(line)
    if len(ordered) > max_cols:
        out.append(f"  ... {len(ordered) - max_cols} more columns not shown (list them in coverage.not_covered)")

    sample = md.get("sample") or []
    if sample and isinstance(sample, list) and isinstance(sample[0], dict):
        show = [str(c.get("column_name")) for c in ordered[:12]]
        out += ["", f"SAMPLE ROWS ({min(sample_rows, len(sample))} of {len(sample)}, first {len(show)} columns, values truncated):",
                "  " + " | ".join(show)]
        for row in sample[:sample_rows]:
            out.append("  " + " | ".join(_cell(row.get(k)) for k in show))
    return out


def _spec_lines(spec: Optional[Dict[str, Any]]) -> List[str]:
    """What the reviewer decided about access, removed tables, date ranges and keys. Claude must follow it; every statement is checked against it afterwards."""
    if not spec:
        return []
    out = ["", "REVIEWER DECISIONS (binding; statements that break them are marked unverified):"]
    acc = spec.get("access") or {}
    if acc:
        out.append("TABLE ACCESS MAP (use exactly this path for each table):")
        for n, a in sorted(acc.items()):
            out.append(f"  {n}: " + (f"through database link @{a['via']}" if a.get("via") else "direct (no link)") + (" [link used without a passed check]" if a.get("forced") else ""))
    if spec.get("removed"):
        out.append("REMOVED FROM THIS TEST (write no test that reads or writes these): " + ", ".join(spec["removed"]))
    rng = spec.get("date_ranges") or []
    if rng:
        out.append("DATE RANGES (verified WHERE fragments; include them in the SQL for that table exactly as written):")
        for r in rng:
            out.append(f"  {r.get('table')} ({r.get('side')} side): {r.get('where')}")
    keys = {k: v for k, v in (spec.get("keys") or {}).items() if v}
    if keys:
        out.append("KEYS: " + "; ".join(f"{k} = {', '.join(v)}" for k, v in sorted(keys.items())))
    if spec.get("ctes"):
        out += ["FILTER_SPEC: one CTE per table, filter applied on the remote side. Reuse each CTE text unchanged; never rewrite its WHERE.", "<<<FILTER_SPEC", json.dumps({k: spec[k] for k in ("period", "ctes", "rules") if k in spec}, indent=1), "FILTER_SPEC>>>"]
    return out


def _s2tm_context(ctx: Dict[str, Any]) -> List[str]:
    summary = ctx.get("summary") or {}
    dialect = str(ctx.get("dialect") or "Oracle")
    prefix = str(ctx.get("schema_prefix") or "").strip()
    out = [
        "ATTACHED FILE: a source-to-target mapping (S2TM) workbook. Read every sheet; each",
        "mapping row is one rule (target column, source expression, transformation, default).",
        f"TARGET DIALECT: {dialect}"
        + ("" if dialect.lower().startswith("oracle") else
           " (write tests in this dialect; the Oracle-specific rules below still apply where they make sense)"),
        f"SCHEMA PREFIX FOR TABLES: {prefix or '(use the schema named in the workbook)'}",
    ]
    if summary:
        out.append(f"MAPPING ROWS: {_fmt_int(summary.get('total_mappings'))} across {len(summary.get('sheet_names') or [])} sheet(s)")
        rc = summary.get("sheet_row_counts") or {}
        for name in (summary.get("sheet_names") or [])[:40]:
            out.append(f"  sheet '{name}': {_fmt_int(rc.get(name))} mapping rows")
        tt = summary.get("target_tables") or []
        if tt:
            out.append("TARGET TABLES FOUND IN THE WORKBOOK:")
            for t in tt[:60]:
                out.append(f"  {t.get('schema')}.{t.get('table')} (sheet '{t.get('source_sheet')}')")
    out += _spec_lines(ctx.get("spec"))
    if ctx.get("metadata"):
        out += ["", "TARGET TABLE PROFILE (from the database):"] + _table_context(ctx["metadata"])
    return out


def _skill_lines(mode: str) -> List[str]:
    """In-house skill excerpts for the reliability / S2TM prompt (guidance only). Never raises."""
    try:
        from ..copilot import skills
        b = skills.prompt_block(role="s2tm" if mode == "s2tm" else "planner")
        return [b, ""] if b else []
    except Exception:                                                  # noqa: BLE001
        return []


def render_prompt(mode: str = "table", context: Optional[Dict[str, Any]] = None) -> str:
    """Render the uniform prompt. mode = 'table' | 's2tm'."""
    ctx = context or {}
    mode = (mode or "table").lower()
    if mode == "s2tm":
        mission = [
            "Validate the attached source-to-target mapping. Write tests that prove each mapping",
            "rule holds in the target, and list every discrepancy between the mapping, the",
            "source and the target. Aim for one s2t_mapping test per mapping row (group rows",
            "that share a rule when there are more than 60), plus key, completeness and",
            "reconciliation tests per target table.",
        ]
        context_lines = _s2tm_context(ctx)
        end_marker: Optional[str] = END_MARKER
    else:
        md = ctx.get("metadata") or ctx
        fqn = f"{_ident(md.get('schema'))}.{_ident(md.get('table'))}"
        mission = [
            f"Design 10 to 20 detailed reliability tests for {fqn} that cover the categories",
            "below where the evidence supports them, and report every discrepancy the profile",
            "reveals (for example a documented NOT NULL rule contradicted by null counts, a",
            "domain in a comment contradicted by sample values, a key that cannot be unique).",
        ]
        context_lines = _table_context(md)
        end_marker = None

    lines: List[str] = [
        f"SPECTRUM RELIABILITY PROMPT {PROMPT_ID} v{PROMPT_VERSION} (mode: {mode})",
        "",
        "ROLE", _ROLE, "",
        "MISSION", *mission, "",
        "GROUNDING RULES", *[f"- {x}" for x in _GROUNDING], "",
        "CONTEXT", *context_lines, "",
        "TEST DESIGN (categories)", *[f"- {x}" for x in _TEST_DESIGN], "",
        "ORACLE SQL RULES", *[f"- {x}" for x in _SQL_RULES], "",
        *_skill_lines(mode),
        "DISCREPANCY ANALYSIS", *[f"- {x}" for x in _DISCREPANCY_RULES], "",
        "OUTPUT CONTRACT", *_output_contract(end_marker), "",
        "SELF-CHECK BEFORE ANSWERING", *[f"- {x}" for x in _SELF_CHECK],
    ]
    return "\n".join(lines)


# =============================================================================
# 2. Parser
# =============================================================================
_FENCE_RE = re.compile(r"```[ \t]*(?:json|JSON)?[ \t]*\n?([\s\S]*?)```")
_BLOCK_RE = re.compile(r"---START---([\s\S]*?)---END---")


def _loose_json(body: str) -> Any:
    s = body.strip().replace("“", '"').replace("”", '"').replace("’", "'")
    s = re.sub(r",\s*([}\]])", r"\1", s)
    return json.loads(s)


def _as_list(v: Any) -> List[str]:
    if v is None:
        return []
    if isinstance(v, str):
        return [x.strip() for x in re.split(r"[,\s]+", v) if x.strip()]
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()]
    return [str(v)]


def _norm_severity(v: Any) -> str:
    s = str(v or "").strip()
    if s.lower() in SEVERITIES:
        return s.lower()
    return _LEGACY_TO_SEV.get(s.upper(), "medium")


def category_of(value: Any, fallback: str = "business_rule") -> str:
    s = str(value or "").strip()
    if s.lower() in CATEGORIES:
        return s.lower()
    key = re.sub(r"[\s\-/]+", "_", s.upper())
    if key in TYPE_TO_CATEGORY:
        return TYPE_TO_CATEGORY[key]
    for k, cat in TYPE_TO_CATEGORY.items():
        if k in key:
            return cat
    return fallback


def _norm_dtype(v: Any) -> str:
    s = re.sub(r"[\s\-]+", "_", str(v or "").strip().lower())
    if s in DISCREPANCY_TYPES:
        return s
    for t in DISCREPANCY_TYPES:
        if t.split("_")[0] in s:
            return t
    return "data_drift" if "drift" in s or "stat" in s else "transformation_logic"


def _clean_sql(sql: Any) -> str:
    s = str(sql or "").strip()
    s = re.sub(r"^```(?:sql)?\s*|```$", "", s).strip()
    s = re.sub(r"\s*\n\s*/\s*$", "", s)
    while s.endswith(";"):
        s = s[:-1].rstrip()
    return s


def _norm_test(x: Dict[str, Any], i: int, default_category: str = "business_rule") -> Dict[str, Any]:
    raw_type = x.get("category") or x.get("type") or x.get("validation_type")
    title = str(x.get("title") or x.get("name") or x.get("rule_id") or f"Test {i + 1}").strip()
    try:
        conf = float(x.get("confidence")) if x.get("confidence") is not None else None
    except (TypeError, ValueError):
        conf = None
    return {
        "id": str(x.get("id") or x.get("rule_id") or f"T{i + 1:02d}"),
        "category": category_of(raw_type, default_category),
        "type": str(x.get("type") or raw_type or "").upper() or None,
        "title": title,
        "rationale": str(x.get("rationale") or x.get("purpose") or x.get("description") or x.get("business_logic") or "").strip(),
        "sql": _clean_sql(x.get("sql") or x.get("query")),
        "expected": str(x.get("expected") or x.get("expected_result") or "0 rows").strip(),
        "severity": _norm_severity(x.get("severity")),
        "columns": [c.upper() for c in _as_list(x.get("columns") or x.get("column") or x.get("validates"))],
        "mapping_ref": (str(x.get("mapping_ref")).strip() or None) if x.get("mapping_ref") else None,
        "verifies": _as_list(x.get("verifies")),
        "target": (str(x.get("target")).strip() or None) if x.get("target") else None,
        "confidence": conf,
    }


def _norm_disc(x: Dict[str, Any], i: int) -> Dict[str, Any]:
    return {
        "id": str(x.get("id") or f"D{i + 1:02d}"),
        "type": _norm_dtype(x.get("type")),
        "source": str(x.get("source") or "").strip() or None,
        "target": str(x.get("target") or "").strip() or None,
        "evidence": str(x.get("evidence") or "").strip(),
        "impact": str(x.get("impact") or "").strip(),
        "recommendation": str(x.get("recommendation") or "").strip(),
        "severity": _norm_severity(x.get("severity")),
    }


def _parse_blocks(text: str) -> List[Dict[str, Any]]:
    out = []
    for i, b in enumerate(_BLOCK_RE.findall(text)):
        def get(k: str) -> str:
            m = re.search(rf"{k}\s*:\s*([\s\S]*?)(?=\n[A-Z][A-Za-z_]+\s*:|$)", b)
            return m.group(1).strip() if m else ""
        sql = get("SQL")
        if not _clean_sql(sql):
            continue
        out.append(_norm_test({
            "rule_id": get("Rule_ID") or get("Validation_Type"), "type": get("Validation_Type"),
            "validates": get("Validates"), "business_logic": get("Business_Logic"), "sql": sql,
            "target": get("Target"), "mapping_ref": (f"{get('Sheet')} / {get('Rule_ID')}".strip(" /") or None),
        }, i, default_category="s2t_mapping"))
    return out


def parse_response(text: str) -> Dict[str, Any]:
    """Parse Claude's answer. Returns {format, summary, tests, discrepancies,
    assumptions, coverage, warnings}. format: uniform | legacy_json | legacy_blocks | none."""
    text = text or ""
    candidates = [m.group(1) for m in _FENCE_RE.finditer(text)]
    if "{" in text:
        candidates.append(text[text.index("{"): text.rindex("}") + 1])
    if "[" in text:
        candidates.append(text[text.index("["): text.rindex("]") + 1])
    doc: Any = None
    for c in candidates:
        try:
            doc = _loose_json(c)
        except (ValueError, TypeError):
            continue
        if isinstance(doc, (dict, list)):
            break
        doc = None

    result: Dict[str, Any] = {"format": "none", "summary": "", "tests": [], "discrepancies": [],
                              "assumptions": [], "coverage": {}, "warnings": []}
    if isinstance(doc, dict) and ("tests" in doc or "discrepancies" in doc):
        result.update(
            format="uniform",
            summary=str(doc.get("summary") or ""),
            tests=[_norm_test(t, i) for i, t in enumerate(doc.get("tests") or []) if isinstance(t, dict)],
            discrepancies=[_norm_disc(d, i) for i, d in enumerate(doc.get("discrepancies") or []) if isinstance(d, dict)],
            assumptions=[str(a) for a in (doc.get("assumptions") or [])],
            coverage=doc.get("coverage") if isinstance(doc.get("coverage"), dict) else {},
        )
    elif isinstance(doc, list):
        result.update(format="legacy_json",
                      tests=[_norm_test(t, i) for i, t in enumerate(doc) if isinstance(t, dict)])
    else:
        blocks = _parse_blocks(text)
        if blocks:
            result.update(format="legacy_blocks", tests=blocks)

    # sanity warnings (does not drop tests: the runner reports them as errors)
    try:
        from .sql_safety import SqlSafetyError, guard_select_only
    except Exception:                                            # noqa: BLE001
        guard_select_only = None                                 # type: ignore
    kept = []
    seen_ids = set()
    for t in result["tests"]:
        if not t["sql"]:
            result["warnings"].append(f"{t['id']} '{t['title']}' has no SQL and was skipped")
            continue
        if t["id"] in seen_ids:
            t["id"] = f"{t['id']}_{len(seen_ids) + 1}"
        seen_ids.add(t["id"])
        if guard_select_only is not None:
            try:
                guard_select_only(t["sql"])
            except SqlSafetyError as exc:                        # type: ignore[misc]
                t["blocked"] = str(exc)
                result["warnings"].append(f"{t['id']} will not run: {exc}")
        kept.append(t)
    result["tests"] = kept
    return result


def test_to_scenario(t: Dict[str, Any]) -> Dict[str, Any]:
    """Uniform test -> scenario shape accepted by POST /ai-reliability/scenarios."""
    purpose = t.get("rationale") or ""
    if t.get("mapping_ref"):
        purpose = f"{purpose} [mapping: {t['mapping_ref']}]".strip()
    return {
        "name": (t.get("title") or t.get("id") or "Unnamed test")[:200],
        "type": (t.get("category") or "business_rule").upper(),
        "columns": t.get("columns") or [],
        "purpose": purpose,
        "sql": t.get("sql") or "",
        "expected_result": t.get("expected") or "0 rows",
        "severity": _SEV_TO_LEGACY.get(t.get("severity") or "medium", "WARNING"),
        "confidence": t.get("confidence") if t.get("confidence") is not None else 0.7,
    }


# =============================================================================
# 3. Reasoning
# =============================================================================
_DATE_COL_RE = re.compile(r"(_DT|_DATE|_DTTM|_TS|_TIME|DATE)$", re.I)
_COUNT_COL_RE = re.compile(r"(CNT|COUNT|DUP)", re.I)
_ZERO_EXP_RE = re.compile(r"^(0|zero|no)\b|(^|\s)=\s*0\b|no rows|0 rows|empty|no (duplicates|nulls|violations)", re.I)

_FAIL_CONCLUSION = {
    "completeness": "required values are missing, so joins and roll-ups will drop or misattribute these rows",
    "uniqueness": "the key is not unique on target, so aggregates will double count",
    "validity": "values fall outside the documented domain or range",
    "consistency": "related columns contradict each other",
    "referential": "rows point to parent keys that do not exist (orphans)",
    "timeliness": "the data is late against the freshness expectation",
    "reconciliation": "counts or totals do not reconcile",
    "business_rule": "the business rule is violated",
    "s2t_mapping": "target values do not follow the mapping rule",
}
_PASS_CONCLUSION = {
    "completeness": "no missing values",
    "uniqueness": "the key is unique",
    "validity": "all values are within the allowed domain",
    "consistency": "related columns agree",
    "referential": "every key resolves to its parent",
    "timeliness": "the data is fresh",
    "reconciliation": "counts reconcile",
    "business_rule": "the rule holds",
    "s2t_mapping": "target matches the mapping rule",
}
_ERROR_HINTS = [
    (re.compile(r"ORA-00942"), "table or view not found: check the schema prefix, the table name or grants", "missing_column"),
    (re.compile(r"ORA-00904"), "invalid column: the column may not exist on target, which itself is a possible missing_column discrepancy", "missing_column"),
    (re.compile(r"ORA-01722"), "invalid number: a text column holds non-numeric values but is compared as a number (type mismatch)", "type_mismatch"),
    (re.compile(r"ORA-01843|ORA-01861|ORA-01858"), "date format mismatch: a value does not match the date format used in the test", "type_mismatch"),
    (re.compile(r"ORA-00933|ORA-00911"), "statement not properly ended: remove a trailing ';' or '/'", None),
    (re.compile(r"ORA-01013|DPY-4024|timeout|timed out", re.I), "the query timed out after 60 seconds: add a date filter or aggregate", None),
    (re.compile(r"ORA-00936|ORA-00907|ORA-00923"), "SQL syntax error in the generated test", None),
    (re.compile(r"Only one statement|Only SELECT|Forbidden keyword|Not allowed in ad-hoc SQL|is not allowed|SQL is empty|Unterminated", re.I), "blocked by the read-only guard: only one SELECT or WITH statement is allowed", None),
]


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", ""))
    except ValueError:
        return None


def _fmt(v: Any) -> str:
    n = _num(v)
    if n is None:
        return str(v)
    return f"{int(n):,}" if float(n).is_integer() else f"{n:,.4g}"


def _load_sample(sample: Any) -> Dict[str, Any]:
    if isinstance(sample, str):
        try:
            sample = json.loads(sample)
        except ValueError:
            sample = None
    if not isinstance(sample, dict):
        return {"columns": [], "rows": [], "truncated": False}
    return {"columns": list(sample.get("columns") or []), "rows": list(sample.get("rows") or []),
            "truncated": bool(sample.get("truncated"))}


def _spread(sample: Dict[str, Any], scalar: bool, rows_returned: Any = None) -> str:
    """'across 12 SNAPSHOT_DT values, affecting 74 rows' from violating rows."""
    if scalar or not sample["rows"]:
        return ""
    n_s = len(sample["rows"])
    partial = sample["truncated"] or (_num(rows_returned) or 0) > n_s
    least = "at least " if partial else ""
    bits = []
    date_cols = [c for c in sample["columns"] if _DATE_COL_RE.search(str(c))]
    if date_cols:
        c = date_cols[0]
        vals = {str(r.get(c))[:10] for r in sample["rows"] if r.get(c) is not None}
        if vals:
            bits.append(f"across {least}{len(vals)} {c} value{'s' if len(vals) != 1 else ''}")
    cnt_cols = [c for c in sample["columns"] if _COUNT_COL_RE.search(str(c))]
    if cnt_cols:
        tot = sum(_num(r.get(cnt_cols[0])) or 0 for r in sample["rows"])
        if tot > n_s:
            bits.append(f"affecting {least}{_fmt(tot)} rows")
    if not bits:
        return ""
    return " " + ", ".join(bits) + (f" (from {n_s} sampled rows)" if partial else "")


def _plural(n: Any, unit: str) -> str:
    if _num(n) == 1:
        return unit
    if " with " in unit:
        head, rest = unit.split(" with ", 1)
        return f"{head}s with {rest}"
    return unit + ("es" if unit.endswith("s") else "s")


def explain(test: Dict[str, Any], result: Dict[str, Any]) -> Tuple[str, str]:
    """Plain-English (observed, reasoning) for one executed test."""
    status = str(result.get("result") or "").upper()
    cat = test.get("category") or "business_rule"
    cols = test.get("columns") or []
    col_txt = ", ".join(cols) if cols else "the tested columns"
    expected = str(test.get("expected") or "0 rows")
    zero_exp = bool(_ZERO_EXP_RE.search(expected.strip()))
    sample = _load_sample(result.get("result_sample"))
    rows = result.get("rows_returned")
    fc = result.get("fail_count")
    first_col = str(sample["columns"][0]) if sample["columns"] else ""
    scalar = rows == 1 and (len(sample["columns"]) == 1 or (
        bool(_COUNT_COL_RE.search(first_col))
        and not any(_DATE_COL_RE.search(str(c)) for c in sample["columns"])))
    capped = "+" if result.get("rows_capped") else ""

    if status == "ERROR":
        msg = str(result.get("error_message") or "unknown error").strip().splitlines()[0][:300]
        hint = next((h for rx, h, _ in _ERROR_HINTS if rx.search(msg)), "check the SQL against the table definition")
        return "error", f"Could not evaluate: {msg}. Likely cause: {hint}."

    if cat == "timeliness" and sample["rows"] and not zero_exp:
        first = sample["rows"][0]
        ts = next((v for k, v in first.items() if _DATE_COL_RE.search(str(k)) and v), None)
        if ts is not None:
            observed = f"latest {next(k for k, v in first.items() if v == ts)} = {str(ts)[:19]}"
            verdict = _PASS_CONCLUSION[cat] if status == "PASSED" else _FAIL_CONCLUSION[cat]
            return observed, f"Expected the latest load {expected}; {observed} — {verdict}."

    if zero_exp:
        n = fc if fc is not None else rows
        unit = "row"
        if cat == "uniqueness" and not scalar:
            unit = "duplicate key group"
        elif cat == "completeness":
            unit = f"row with NULL {col_txt}" if cols else "row with missing values"
        elif cat == "referential":
            unit = "orphan row"
        elif cat == "s2t_mapping":
            unit = "mismatched row"
        elif cat in ("validity", "business_rule", "consistency"):
            has_cnt = any(_COUNT_COL_RE.search(str(c)) for c in sample["columns"][1:])
            unit = "offending value" if (has_cnt and not scalar) else "violating row"
        elif cat == "reconciliation":
            unit = "difference"
        observed = f"{_fmt(n)}{capped} {_plural(n, unit)}"
        exp_h = {
            "uniqueness": f"no duplicate ({col_txt}) keys",
            "completeness": f"no NULL {col_txt}",
            "referential": "no orphan rows",
            "s2t_mapping": "0 mismatched rows",
            "reconciliation": "a difference of 0",
        }.get(cat, f"0 violating rows ({expected})")
        if status == "PASSED":
            return observed, f"Expected {exp_h}; found none — {_PASS_CONCLUSION.get(cat, 'the check holds')}."
        ref = f" ({test['mapping_ref']})" if cat == "s2t_mapping" and test.get("mapping_ref") else ""
        return observed, (f"Expected {exp_h}; found {observed}{_spread(sample, bool(scalar), rows)} — "
                          f"{_FAIL_CONCLUSION.get(cat, 'the check failed')}{ref}.")

    observed = f"{_fmt(fc if fc is not None else rows)}{capped}"
    if status == "PASSED":
        return observed, f"Expected {expected}; observed {observed}, which is within the expectation — {_PASS_CONCLUSION.get(cat, 'the check holds')}."
    if status == "FAILED":
        return observed, f"Expected {expected}; observed {observed}, which is outside the expectation — {_FAIL_CONCLUSION.get(cat, 'the check failed')}."
    return observed, f"Expected {expected}; observed {observed}, but the result could not be classified automatically. Review the sample rows."


# =============================================================================
# 4. Discrepancy merge
# =============================================================================
_TOKEN_RE = re.compile(r"[A-Z][A-Z0-9_$#]{2,}")
_CAT_TO_DTYPE = {
    "completeness": "null_handling", "uniqueness": "key_mismatch", "validity": "data_drift",
    "consistency": "transformation_logic", "referential": "key_mismatch",
    "timeliness": "data_drift", "reconciliation": "data_drift",
    "business_rule": "transformation_logic", "s2t_mapping": "mapping_mismatch",
}
_CAT_TO_FIX = {
    "completeness": "Default or reject NULLs at load time and trace the source rows that arrive empty.",
    "uniqueness": "Deduplicate on the key in the load (ROW_NUMBER over the key) and add a unique constraint or merge key.",
    "validity": "Add the allowed domain/range to the load validation and quarantine out-of-range rows.",
    "consistency": "Enforce the cross-column rule in the transformation and correct the affected rows.",
    "referential": "Load the parent first or route orphans to an error table; add an FK check to the pipeline.",
    "timeliness": "Check the upstream schedule and the last successful workflow run.",
    "reconciliation": "Compare the source extract and the target load for the window and replay the missing slice.",
    "business_rule": "Confirm the rule with the data owner and fix the transformation.",
    "s2t_mapping": "Align the transformation with the mapping row (or update the mapping if the code is right).",
}
_SEV_IMPACT = {
    "critical": "Blocks trustworthy reporting on this table until fixed.",
    "high": "Materially skews downstream metrics.",
    "medium": "Affects a subset of rows or reports.",
    "low": "Cosmetic or low-volume; fix when convenient.",
}
_SEV_ORDER = {s: i for i, s in enumerate(SEVERITIES)}


def _tokens(*parts: Any) -> set:
    out = set()
    for p in parts:
        for tok in _TOKEN_RE.findall(str(p or "").upper()):
            out.add(tok)
            out.update(x for x in tok.split(".") if x)
    return out


def merge_discrepancies(glean: Iterable[Dict[str, Any]], tests: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Mark each Claude discrepancy confirmed / not_reproduced / unverified by
    the executed tests, and add execution-only discrepancies for failures
    Claude did not report. `tests` are report test entries (status, columns, ...)."""
    out: List[Dict[str, Any]] = []
    linked_tests: set = set()
    seen: set = set()
    for d in glean or []:
        d = _norm_disc(d, len(out)) if "evidence" not in d or "type" not in d else dict(d)
        if d["id"] in seen:
            d["id"] = f"{d['id']}_{len(out) + 1}"
        seen.add(d["id"])
        toks = _tokens(d.get("source"), d.get("target"))
        related = []
        for t in tests:
            by_ref = d["id"] in (t.get("verifies") or [])
            by_col = bool(toks & {c.upper() for c in (t.get("columns") or [])})
            if by_ref or by_col:
                related.append(t)
        failed = [t for t in related if t["status"] == "fail"]
        passed = [t for t in related if t["status"] == "pass"]
        errored = [t for t in related if t["status"] == "error"]
        if failed:
            ver, conf = "confirmed", True
            note = "Confirmed by " + "; ".join(f"{t['id']} ({t['observed']})" for t in failed[:3])
        elif passed and not errored:
            ver, conf = "not_reproduced", False
            note = "Not reproduced: " + ", ".join(t["id"] for t in passed[:3]) + " passed"
        elif errored:
            ver, conf = "unverified", False
            note = "Unverified: the verifying test errored (" + ", ".join(t["id"] for t in errored[:3]) + ")"
        else:
            ver, conf = "unverified", False
            note = "Unverified: no executed test covers this discrepancy"
        linked_tests.update(t["id"] for t in failed)
        out.append({**d, "origin": "glean", "confirmed": conf, "verification": ver,
                    "verification_note": note, "test_ids": [t["id"] for t in related]})

    # errors that themselves reveal a structural discrepancy (ORA-00904 / ORA-01722)
    for t in tests:
        if t["status"] == "error":
            dtype = next((dt for rx, _, dt in _ERROR_HINTS if dt and rx.search(t.get("error") or "")), None)
            if dtype and t["id"] not in linked_tests:
                out.append({
                    "id": f"X-{t['id']}", "type": dtype, "source": None,
                    "target": ", ".join(t.get("columns") or []) or None,
                    "evidence": t["reasoning"], "impact": _SEV_IMPACT.get(t["severity"], ""),
                    "recommendation": "Confirm the column definition on target against the specification, then fix the test or the table.",
                    "severity": t["severity"], "origin": "execution", "confirmed": False,
                    "verification": "unverified",
                    "verification_note": f"Raised by an execution error in {t['id']}",
                    "test_ids": [t["id"]],
                })
    for t in tests:
        if t["status"] != "fail" or t["id"] in linked_tests:
            continue
        cat = t.get("category") or "business_rule"
        out.append({
            "id": f"X-{t['id']}", "type": _CAT_TO_DTYPE.get(cat, "data_drift"),
            "source": t.get("mapping_ref"),
            "target": ", ".join(t.get("columns") or []) or None,
            "evidence": t["reasoning"], "impact": _SEV_IMPACT.get(t["severity"], ""),
            "recommendation": _CAT_TO_FIX.get(cat, "Investigate the failing rows."),
            "severity": t["severity"], "origin": "execution", "confirmed": True,
            "verification": "confirmed", "verification_note": f"Found by {t['id']} ({t['observed']})",
            "test_ids": [t["id"]],
        })
    rank = {"confirmed": 0, "unverified": 1, "not_reproduced": 2}
    out.sort(key=lambda d: (_SEV_ORDER.get(d["severity"], 9), rank.get(d["verification"], 9)))
    return out


# =============================================================================
# 5. Report
# =============================================================================
_STATUS = {"PASSED": "pass", "FAILED": "fail", "ERROR": "error"}


# what each kind of test is for, in plain words (shown with every test in the page and the reports)
KIND_TEXT = {
    "completeness": ("Completeness", "Checks that columns which should always hold a value are filled (no NULLs or blanks).",
                     "Missing values break joins, totals and anything downstream that filters on the column."),
    "uniqueness": ("Uniqueness", "Checks that the key identifies exactly one row: no two rows share the same key values.",
                   "Duplicate keys double-count rows in every report and join built on this table."),
    "validity": ("Validity", "Checks that values are allowed: sensible ranges, no negatives where impossible, flags only 0/1, codes from the expected set.",
                 "Impossible values (negative durations, unknown flags) silently skew averages and business rules."),
    "consistency": ("Consistency", "Checks that related columns agree with each other, e.g. a start time is not after its end time.",
                    "Rows that contradict themselves cannot be trusted for timing or state analysis."),
    "referential": ("Referential integrity", "Checks that reference keys point at real parent rows and are not placeholders such as -1, 0 or negative numbers.",
                    "Orphaned or placeholder keys drop rows from joins to dimension tables, so totals by site, customer or agent come out short."),
    "timeliness": ("Timeliness", "Checks that dates are plausible: inside the expected window, not in the future, and aligned with the snapshot date.",
                   "Late, future-dated or misaligned rows land in the wrong period of every time-based report."),
    "reconciliation": ("Reconciliation", "Checks that volumes add up: row counts per day are complete and agree across related measures.",
                       "Missing or doubled days change trends and totals without any error being raised."),
    "business_rule": ("Business rule", "Checks a rule specific to this data, e.g. an abandoned call cannot also be handled.",
                      "Rule breaks usually point to a load or logic defect upstream."),
    "s2t_mapping": ("Source-to-target mapping", "Checks that the target column holds what the mapping says it should, given its source.",
                    "A mapping defect copies wrong values into the target for every row."),
}


def explain_test(test: Dict[str, Any]) -> Dict[str, str]:
    """Plain-English 'what it checks / why it matters / how to read the result' for one test."""
    kind, checks, matters = KIND_TEXT.get(str(test.get("category") or ""), ("Check", "Checks a rule on this table.", ""))
    cols = [str(c) for c in test.get("columns") or []]
    if cols:
        checks += f" Columns: {', '.join(cols[:12])}{f' and {len(cols) - 12} more' if len(cols) > 12 else ''}."
    why = str(test.get("rationale") or test.get("why") or "").strip()
    sql = str(test.get("sql") or "").upper()
    exp = re.sub(r"^\s*(=|==)\s*", "", str(test.get("expected") or "").strip())
    # one number back (COUNT ... AS FAIL_COUNT etc.) vs a list of offending rows
    scalar = bool(re.search(r"\bAS\s+(FAIL_COUNT|DIFF_COUNT|ROW_CNT|VIOLATIONS?|BAD_ROWS|CNT)\b", sql)) or \
        (bool(re.match(r"^\s*SELECT\s+(COUNT|SUM|ABS)\s*\(", sql)) and "GROUP BY" not in sql)
    if "GROUP BY" in sql and "HAVING" in sql:
        read = "The query lists every key value that appears more than once. No rows means the key is unique; each row returned is a duplicated key."
    elif "DIFF_COUNT" in sql or str(test.get("category")) == "reconciliation" and scalar:
        read = f"The query returns one number: the gap between totals that should match (expected {exp or '0'}). A non-zero gap means rows are missing or doubled."
    elif scalar:
        read = f"The query returns one number: how many rows break the rule (expected {exp or '0'}). Anything other than the expected value is a failure."
    else:
        read = f"The query lists rows that break the rule (expected {exp or '0 rows'}). No rows means the data passed; every row returned is an example of the problem."
    return {"kind": kind, "checks": checks, "matters": (why + (" " if why and matters else "") + matters).strip(), "read": read}


def make_entry(test: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
    """One report row from a uniform test + a raw execution result."""
    status = _STATUS.get(str(result.get("result") or "").upper(), "unknown")
    observed, reasoning = explain(test, result)
    return {
        "id": test.get("id"),
        "scenario_id": result.get("scenario_id") if isinstance(result.get("scenario_id"), int) else test.get("scenario_id"),
        "title": test.get("title") or test.get("id"),
        "category": test.get("category") or "business_rule",
        "severity": test.get("severity") or "medium",
        "status": status,
        "expected": test.get("expected") or "0 rows",
        "observed": observed,
        "observed_value": result.get("fail_count"),
        "rows_returned": result.get("rows_returned"),
        "rows_capped": bool(result.get("rows_capped")),
        "runtime_ms": int(result.get("runtime_ms") or 0),
        "reasoning": reasoning,
        "rationale": test.get("rationale") or "",
        "sql": test.get("sql") or "",
        "columns": test.get("columns") or [],
        "mapping_ref": test.get("mapping_ref"),
        "verifies": test.get("verifies") or [],
        "sample": _load_sample(result.get("result_sample")),
        "error": result.get("error_message"),
        "about": explain_test(test),
    }


def build_report(entries: List[Dict[str, Any]],
                 discrepancies: Optional[Iterable[Dict[str, Any]]] = None,
                 glean: Optional[Dict[str, Any]] = None,
                 scope: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    glean = glean or {}
    seen_ids: Dict[str, int] = {}
    for e in entries:                                   # ids must be unique for linking and UI keys
        k = str(e.get("id") or "T")
        if k in seen_ids:
            seen_ids[k] += 1
            e["id"] = f"{k}_{seen_ids[k]}"
        else:
            seen_ids[k] = 1
    counts = {"total": len(entries), "passed": 0, "failed": 0, "errored": 0, "unknown": 0}
    key = {"pass": "passed", "fail": "failed", "error": "errored"}
    by_sev = {s: {"total": 0, "passed": 0, "failed": 0, "errored": 0} for s in SEVERITIES}
    by_cat: Dict[str, Dict[str, int]] = {}
    w_all = w_pass = 0
    for e in entries:
        k = key.get(e["status"], "unknown")
        counts[k] += 1
        sv = by_sev.setdefault(e["severity"], {"total": 0, "passed": 0, "failed": 0, "errored": 0})
        sv["total"] += 1
        if k != "unknown":
            sv[k] += 1
        c = by_cat.setdefault(e["category"], {"total": 0, "passed": 0, "failed": 0, "errored": 0, "unknown": 0})
        c["total"] += 1
        c[k] += 1
        if e["status"] in ("pass", "fail", "error"):
            w = SEVERITY_WEIGHT.get(e["severity"], 2)
            w_all += w
            w_pass += w if e["status"] == "pass" else 0
    evaluated = counts["passed"] + counts["failed"] + counts["errored"]
    pass_rate = round(100.0 * counts["passed"] / evaluated, 1) if evaluated else 0.0
    score = round(100.0 * w_pass / w_all) if w_all else 0
    crit_fail = [e for e in entries if e["severity"] == "critical" and e["status"] == "fail"]
    if not evaluated:
        verdict = "no_data"
    elif crit_fail or score < 60:
        verdict = "failing"
    elif score >= 90 and counts["failed"] == 0:
        verdict = "healthy"
    else:
        verdict = "at_risk"
    merged = merge_discrepancies(discrepancies or [], entries)
    headline = f"{counts['passed']} of {counts['total']} tests passed"
    if crit_fail:
        headline += f"; {len(crit_fail)} critical failure{'s' if len(crit_fail) != 1 else ''}: " + \
            "; ".join(e["title"] for e in crit_fail[:3])
    if counts["errored"]:
        headline += f"; {counts['errored']} could not run"
    conf = sum(1 for d in merged if d["verification"] == "confirmed")
    if merged:
        headline += f". {len(merged)} discrepanc{'ies' if len(merged) != 1 else 'y'} ({conf} confirmed)."
    else:
        headline += "."
    order = {"fail": 0, "error": 1, "unknown": 2, "pass": 3}
    entries_sorted = sorted(entries, key=lambda e: (order.get(e["status"], 9), _SEV_ORDER.get(e["severity"], 9)))
    return {
        "prompt_version": PROMPT_VERSION,
        "generated_at": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "scope": scope or {},
        "summary": {**counts, "pass_rate": pass_rate, "score": score, "verdict": verdict,
                    "headline": headline, "runtime_ms": sum(e["runtime_ms"] for e in entries),
                    "discrepancies": len(merged), "confirmed_discrepancies": conf},
        "by_severity": by_sev,
        "by_category": [{"category": k, "label": CATEGORY_LABEL.get(k, k), **v}
                        for k, v in sorted(by_cat.items(), key=lambda kv: -kv[1]["total"])],
        "tests": entries_sorted,
        "discrepancies": merged,
        "glean_summary": glean.get("summary") or "",
        "assumptions": list(glean.get("assumptions") or []),
        "coverage": glean.get("coverage") or {},
    }


def _match_meta(name: str, metas: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    n = (name or "").strip().lower()
    for m in metas:
        if n and n in {str(m.get("title") or "").strip().lower(), str(m.get("id") or "").strip().lower()}:
            return m
    return None


def scenario_to_test(sc: Dict[str, Any], meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Saved scenario (+ optional Claude test metadata) -> uniform test."""
    meta = meta or {}
    purpose = sc.get("purpose") or ""
    m = re.search(r"\[mapping:\s*([^\]]+)\]", purpose)
    return {
        "id": meta.get("id") or f"S{sc.get('id')}",
        "scenario_id": sc.get("id"),
        "title": sc.get("name") or meta.get("title"),
        "category": meta.get("category") or category_of(sc.get("type")),
        "severity": meta.get("severity") or _norm_severity(sc.get("severity")),
        "expected": sc.get("expected_result") or meta.get("expected") or "0 rows",
        "rationale": meta.get("rationale") or re.sub(r"\s*\[mapping:[^\]]*\]", "", purpose),
        "sql": sc.get("sql") or meta.get("sql") or "",
        "columns": [str(c).upper() for c in (sc.get("columns") or meta.get("columns") or [])],
        "mapping_ref": meta.get("mapping_ref") or (m.group(1).strip() if m else None),
        "verifies": meta.get("verifies") or [],
    }


def report_from_run(run: Dict[str, Any], scenarios: List[Dict[str, Any]],
                    tests_meta: Optional[List[Dict[str, Any]]] = None,
                    discrepancies: Optional[List[Dict[str, Any]]] = None,
                    glean: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    by_id = {int(s["id"]): s for s in scenarios if s.get("id") is not None}
    metas = tests_meta or []
    entries = []
    for r in run.get("results") or []:
        sc = by_id.get(int(r.get("scenario_id") or -1)) or {
            "id": r.get("scenario_id"), "name": r.get("scenario_name"), "type": r.get("type"),
            "severity": r.get("severity"), "columns": [], "sql": "", "expected_result": ""}
        sc = {**sc, "name": sc.get("name") or r.get("scenario_name")}
        test = scenario_to_test(sc, _match_meta(sc.get("name") or "", metas))
        entries.append(make_entry(test, r))
    h = run.get("header") or {}
    scope = {"source": "run", "run_id": h.get("id"), "env": h.get("env"), "connection": h.get("connection"),
             "schema": h.get("schema"), "table": h.get("table"), "started_at": h.get("started_at"),
             "triggered_by": h.get("triggered_by"), "status": h.get("status")}
    return build_report(entries, discrepancies, glean, scope)
