"""Analysis methods: short, named playbooks the agent follows for a kind of question, so a "why" is a structured diagnosis and not a tour of tables.

Chosen by what the person asked and added to the prompt as a [Method] block (about 150-250 words each, at most two per question). The set follows the
common ground of the open-source analytics skill packs reviewed for this release (root-cause investigation, data-quality audit, metric reconciliation,
time-series analysis, analysis QA checklist, insight synthesis): the playbooks here are written for Spectrum's tools and rules and copy none of their text.
"""
from __future__ import annotations

import re
from typing import Dict, List, Tuple

METHODS: Dict[str, Tuple[str, str]] = {
    "root_cause": ("Root-cause investigation", (
        "1. State the change precisely: which measure, which grain, from what to what, and when it started (first bad day, not the day noticed).\n"
        "2. Rule out measurement first: late data, a partial day, a changed filter or calendar, a re-run that doubled or dropped rows.\n"
        "3. Decompose before theorising: split the change by source, schema, status, day, owner or job (extract once, then analyze; if extract is not available for this message, use run_query with GROUP BY), and find the slice that carries most of it.\n"
        "4. Line the slice up against what changed: loads and their times, upstream feeds, rejects and DQ codes, deployments or tickets (Jira), in that order.\n"
        "5. Name the most likely cause and one alternative, with what would tell them apart; say what is not established.\n"
        "6. Close with who or what is affected downstream and the safest next step.")),
    "quality_audit": ("Data-quality audit", (
        "1. Profile first: row count, key uniqueness, null share per column, distinct counts, min and max dates, and what is always empty.\n"
        "2. Test the rules the data should obey: keys, referential links, domains and formats, start before end, no negatives where none belong.\n"
        "3. Compare with the table's own history (same weekday), not with a round number; flag only what leaves its normal band.\n"
        "4. Separate defects (wrong) from risks (suspicious) from facts (just unusual); rank by how many rows and consumers they touch.\n"
        "5. For each finding give the evidence query, the size, a likely cause and a check that would confirm it.")),
    "reconciliation": ("Source-to-target reconciliation", (
        "1. Pin down both sides: table, filter, date window and time zone, and whether counts include headers or rejects.\n"
        "2. Compare totals first, then by day, then by key; stop at the first level where they differ.\n"
        "3. Classify differences: missing in target, extra in target, same key with different values, duplicates.\n"
        "4. Explain each class with a sample of keys and the rule or load that produces it; quantify the unexplained remainder.\n"
        "5. Report the tolerance you used and whether the gap is within it.")),
    "time_series": ("Trend and anomaly reading", (
        "1. Use the same weekday (or month-end) as the baseline; exclude days that are expected to be empty.\n"
        "2. Judge a day against its band (robust spread), not against the previous day; say how far outside it is.\n"
        "3. Tell a level shift (new normal from a date) from a spike (one day) from drift (slow slope) and a gap (missing days).\n"
        "4. Check partial periods and late arrivals before calling a drop real.\n"
        "5. Show the series with the band drawn and the flagged days marked; the caption says what to look at.")),
    "qa_gate": ("Check before you answer", (
        "Before the final answer: every figure traces to a tool result or is marked as your calculation; the window, filters and time zone are stated; "
        "the same number was cross-checked a second way if the decision depends on it; sample sizes are shown next to percentages; "
        "an alternative explanation was considered; what is not established is written down.")),
    "insight": ("Turn findings into an answer", (
        "Lead with the answer and its biggest number. Then the three facts that carry it, each with its source id. Then what it means for the reader's job, "
        "and what to do next in order of value. Keep detail in tables and charts, not in paragraphs; define a term the first time it appears.")),
}

METHODS.update({
    "generate_pipeline": ("Requirement to pipeline code", (
        "1. Read the requirement completely: requirement_extract (doc_id of the attachment, or the pasted text) gives mapping rows, rules, tables, defects. Jira: jira_deep_dive.\n"
        "2. Name the target platform. If the person did not, ask ONE question. Call platform_template for its layout and conventions, and follow them.\n"
        "3. Check the source and target tables and columns with describe_table / find_tables before writing logic that depends on them; say which you could not check.\n"
        "4. Write the code: logic SQL first, then the platform pieces (mapping spec, dbt models + schema.yml tests, Delta MERGE + Workflows JSON, DAG, Glue job...). Parameterise dates; no hard-coded environment names.\n"
        "5. Run validate_generated_sql on each SQL file in the target dialect and fix what it reports. Then deliver_project with the platform so the files are checked and zipped.\n"
        "6. In the answer: what you built, the requirement rows each part implements (cite sheet and row), assumptions, and open questions. The code was never run: say so. Never run generated DML or DDL.")),
    "convert_sql": ("SQL conversion", (
        "1. Use convert_sql for the mechanical part; it returns `unconverted`. Finish EVERY listed item (rewrite CONNECT BY as a recursive CTE, (+) as a join, ROWNUM as ROW_NUMBER or LIMIT, packages and unknown functions with the target's equivalent) and name each one in the answer. Never drop a hint, function or clause silently.\n"
        "2. Run validate_generated_sql on your final SQL in the target dialect.\n"
        "3. Show the converted SQL, then a table: construct, what you did, confidence, and what to test. State semantic differences that matter (NULL and empty-string handling, date arithmetic, integer division, case sensitivity, rounding).\n"
        "4. If the SQL reads tables you can reach, offer to compare row counts source vs target with read-only queries; do not run anything against the target platform.")),
    "update_requirement": ("Update a requirement document", (
        "1. requirement_extract the attached document (doc_id) to see its sheets, rows and headers. 2. Turn the person's instruction into exact edits (docx: find/replace/insert/delete; xlsx: cell or header-match edits), each with a short `why`.\n"
        "3. If an instruction is ambiguous or matches several places, ask that ONE question and stop; do not guess. 4. Call update_requirement_document. It writes a NEW file with the changes tracked; the original is untouched. "
        "5. Reply with the change summary (a table: where, before, after, why) and the download link. Say which requested edits you did not make and why.")),
    "jira_solution": ("Solution for a Jira requirement", (
        "1. jira_deep_dive: read the issue, its comments and history, and the issues it links to. Quote acceptance criteria exactly. 2. Understand before designing: restate the need in your words, list assumptions and open questions.\n"
        "3. Check the data it touches with describe_table / find_tables / profile_table (read-only). 4. Give options (at least two where a real choice exists) with trade-offs, then ONE recommendation and why.\n"
        "5. Design: tables and columns, load pattern, keys, error handling, volumes; then the SQL or code for the platform the person works on (platform_template, validate_generated_sql, deliver_project). 6. Test plan (reconciliation checks, edge cases), risks, rollout, open questions.\n"
        "Label each finding {verified} (measured, cite Q-id or the Jira key), {inferred} or {open}. Jira is read-only: never create, edit or comment on an issue.")),
})
METHODS.update({
    "model_design": ("Data model design", (
        "1. Source: requirement_extract for an attached document (doc_id) or model_from_catalog for tables you can read; model_from_requirements builds the model JSON from a requirement. Ask ONE question if the target style is unclear (3NF, star, Data Vault).\n"
        "2. Subject areas first, then entities, keys and grain, then attributes with types, nullability and classification. Load senior-domain-modeler and the domain pack that fits (domain-telco, domain-financial-services, domain-insurance, domain-healthcare).\n"
        "3. Present the model as tables in the chat (entities, keys, relationships with cardinality), say which parts are inferred, then export_model in the formats asked for (mermaid, dbml, ddl for the platform, xlsx data dictionary, docx specification, powerdesigner or erwin pack, s2tm workbook). Say exactly what each file imports into.\n"
        "4. DDL and files are output only: never run. List open questions for the business owner. Label findings {verified}, {inferred} or {open}.")),
    "domain_categorise": ("Domain and sensitivity categorisation", (
        "1. Read the catalog read-only (find_tables, describe_table, search_columns); load domain-categorisation and the matching domain pack.\n"
        "2. model_from_catalog gives a subject area and a sensitivity class per table and column with evidence words and confidence. Add profile or sample_values only when names and comments are not enough, and never print raw sensitive values.\n"
        "3. Answer as two tables: tables (area, evidence, confidence) and sensitive columns (class, tags, handling). Label {verified} only when a comment states it; otherwise {inferred}; unknown {open}.\n"
        "4. Offer export_model xlsx for the inventory and list what the data owner must confirm.")),
})
METHODS["standalone_report"] = ("Standalone report from an earlier analysis", (
    "1. Do NOT ask for an attachment: the source is your own earlier work in this conversation (the last answer, the document you built, its datasets, charts and queries). 2. Work out from the person's words which topic is IN and which is OUT; if unclear, ask ONE short question naming the sections you found.\n"
    "3. Build a NEW document (a new id) with only the in-scope sections; leave the earlier document untouched. 4. Reuse the evidence you already have; run a new query only if an in-scope figure has no source. 5. Title it for the subset.\n"
    "6. Reply with the new document's link, the sections kept and dropped, the evidence reused (query ids) and what is diagnosis versus measurement ({verified} only with a cited query id; reasoning from error text or logs is {inferred})."))
CODE_INTENTS = ("generate_pipeline", "convert_sql", "update_requirement", "jira_solution", "model_design", "domain_categorise")

_RULES: List[Tuple[str, str]] = [
    ("root_cause", r"\b(why|cause|root cause|reason for|what happened|dropped|spiked|jumped)\b"),
    ("quality_audit", r"\b(quality|audit|profile|profiling|null|duplicate|duplicates|orphan|invalid|completeness|uniqueness|validity|clean|anomal\w*|health of)\b"),
    ("reconciliation", r"\b(reconcil\w*|compare|comparison|source to target|s2t|match|mismatch|difference|differ|diff|versus|vs\.?)\b"),
    ("time_series", r"\b(trend|trending|over time|seasonal\w*|forecast|baseline|week over week|day over day|month over month|weekday|history)\b"),
]


def select(question: str, limit: int = 2) -> List[str]:
    q = (question or "").lower()
    hits = [k for k, rx in _RULES if re.search(rx, q)]
    return hits[:limit]


def block(question: str, intent: str = "", engine: str = "") -> str:
    """The [Method] block for a question: the matching playbooks, then the check-before-you-answer gate. Empty for a plain lookup.
    A code intent (generate_pipeline, convert_sql, update_requirement, jira_solution) gets its own playbook first."""
    keys = ([intent] if intent in CODE_INTENTS or intent == "standalone_report" else []) + select(question)
    keys = keys[:2]
    if not keys and len((question or "").split()) < 6:
        return ""
    keys = keys + ["qa_gate"] if keys else ["insight", "qa_gate"]
    out = ["[Method - how to work this kind of question; guidance, not data]"]
    for k in keys:
        title, text = METHODS[k]
        out.append(f"{title}:\n{text}")
    out.append("[End of method]")
    text = "\n".join(out)
    if engine:
        from . import tool_registry
        text = tool_registry.localise(text, engine)             # the playbooks are written with Spectrum's tool names; the other engine has the same abilities under other names
    return text
