"""Claude's part of the S2TM review (s2tm-v2): extra discrepancies, improvement
recommendations and logic SQL for rows without it. Everything Claude returns is
checked against the document rows before it is shown as fact."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List

from . import req_doc

END = "===S2TM_REVIEW_END==="


def _skill_lines() -> List[str]:
    try:
        from ..copilot import skills
        b = skills.prompt_block(role="s2tm")
        return [b, ""] if b else []
    except Exception:                                                  # noqa: BLE001
        return []


def build_prompt(rows: List[Dict[str, Any]], findings: List[Dict[str, Any]], *, logic_for: str = "missing",
                 logic_style: str = "expression", dialect: str = "Oracle", doc_name: str = "", spec: Dict[str, Any] | None = None) -> str:
    compact = [{k: r.get(k) for k in ("id", "where", "target_schema", "target_table", "target_column", "target_type", "source_schema",
                                      "source_table", "source_column", "source_type", "transformation", "logic_sql", "nullable", "key", "default") if r.get(k)} for r in rows[:600]]
    want = {"missing": "for rows whose transformation is described in words but has no logic_sql",
            "all": "for every row (also re-check existing logic_sql and correct it when wrong)", "none": "for no rows"}[logic_for]
    style = "a single SQL expression over the source columns (no SELECT)" if logic_style == "expression" else "a full SELECT from the source table that returns the key columns and the derived value"
    return "\n".join([
        f"ROLE: You are a senior data analyst reviewing a source-to-target mapping document ({doc_name}) for a {dialect} warehouse.",
        "The Studio has already parsed the document into MAPPING_JSON and run automatic checks (FINDINGS_JSON). Add what those checks cannot see.",
        "",
        "RULES",
        "- Refer to rows ONLY by their id (M001, M002, ...). Use only table and column names that appear in MAPPING_JSON.",
        "- Do not repeat a finding already in FINDINGS_JSON.",
        "- If something is unclear, say what is unclear; do not invent business rules, values or thresholds.",
        f"- Logic: write it {want}, as {style}, in {dialect} SQL, read-only. Put assumptions in 'explanation'.",
        "",
        "OUTPUT: exactly one JSON object, then the end marker on its own line:",
        '{"discrepancies": [{"rows": ["M003"], "type": "' + "|".join(["mapping_mismatch", "type_mismatch", "length_truncation", "null_handling", "transformation_logic",
                                                                         "missing_column", "duplicate", "key_mismatch", "data_drift"]) + '", "severity": "critical|high|medium|low",'
        ' "message": "...", "recommendation": "..."}], "improvements": ["document-level suggestions"],'
        ' "logic": [{"row": "M003", "logic_sql": "...", "explanation": "..."}]}',
        END, "",
        *_skill_lines(),
        "<<<FINDINGS_JSON", json.dumps([{k: f[k] for k in ("type", "severity", "where", "message")} for f in findings[:200]], indent=1), "FINDINGS_JSON>>>",
        "<<<MAPPING_JSON", json.dumps(compact, indent=1), "MAPPING_JSON>>>",
    ] + (["", "FILTER_SPEC: one CTE per table, with the date filter already applied on the remote side. Reuse each CTE text unchanged; never rewrite its WHERE.",
          "<<<FILTER_SPEC", json.dumps(spec, indent=1), "FILTER_SPEC>>>"] if spec and spec.get("ctes") else []))


def parse(text: str, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    from .qa_agents import _json_object
    obj = _json_object((text or "").split(END)[0])
    by_id = {r["id"]: r for r in rows}
    disc, logic = [], []
    for i, d in enumerate(obj.get("discrepancies") or []):
        ids = [str(x).upper() for x in (d.get("rows") or ([d["row"]] if d.get("row") else []))]
        unknown = [x for x in ids if x not in by_id]
        names = set(re.findall(r"\b[A-Z][A-Z0-9_]{3,}\b", str(d.get("message", ""))))
        known_names = {str(r.get(k) or "") for r in rows for k in ("target_table", "target_column", "source_table", "source_column", "target_schema", "source_schema")}
        made_up = sorted(n for n in names if n not in known_names and not re.fullmatch(r"M\d{3}|NULL|NOT|SQL|VARCHAR2?|NUMBER|DATE|CHAR|TIMESTAMP|ORACLE|SELECT", n))
        disc.append({"id": f"G{i + 1:03d}", "rows": ids, "where": ", ".join(by_id[x]["where"] for x in ids if x in by_id) or "document",
                     "target": next((f"{by_id[x].get('target_schema')}.{by_id[x].get('target_table')}" for x in ids if x in by_id), ""),
                     "type": str(d.get("type") or "transformation_logic"), "severity": str(d.get("severity") or "medium").lower(),
                     "message": str(d.get("message") or ""), "evidence": "", "recommendation": str(d.get("recommendation") or ""), "source": "glean",
                     "verified": not unknown and not made_up,
                     "why_unverified": ("cites rows that are not in the document: " + ", ".join(unknown)) if unknown else ("names not in the document: " + ", ".join(made_up[:5])) if made_up else ""})
    for lg in obj.get("logic") or []:
        rid = str(lg.get("row") or "").upper()
        r = by_id.get(rid)
        expr = str(lg.get("logic_sql") or "").strip()
        cols, err = req_doc.logic_columns(expr) if expr else (None, "empty")
        srcs = {str(x.get("source_column") or "") for x in rows if r and x.get("source_table") == r.get("source_table")}
        unknown = [c for c in (cols or []) if srcs and c not in srcs and c not in (r.get("target_column") if r else "")]
        logic.append({"row": rid, "where": r["where"] if r else "?", "target_column": r.get("target_column") if r else "", "logic_sql": expr,
                      "explanation": str(lg.get("explanation") or ""), "valid": bool(r) and not err and not unknown,
                      "issue": "row not in the document" if not r else err if err else ("uses columns not in the source: " + ", ".join(unknown)) if unknown else ""})
    return {"discrepancies": disc, "improvements": [str(x) for x in obj.get("improvements") or []], "logic": logic}


def demo_reply(prompt: str) -> str:
    m = re.search(r"<<<MAPPING_JSON\n(.*?)\nMAPPING_JSON>>>", prompt, re.S)
    rows = json.loads(m.group(1)) if m else []
    disc, logic = [], []
    for r in rows:
        tr = str(r.get("transformation") or "").lower()
        if "active" in tr and not r.get("logic_sql"):
            logic.append({"row": r["id"], "logic_sql": f"CASE UPPER(TRIM({r.get('source_column')})) WHEN 'ACTIVE' THEN 'A' WHEN 'INACTIVE' THEN 'I' END",
                          "explanation": "Only Active and Inactive are named; other values become NULL until the business lists them."})
            disc.append({"rows": [r["id"]], "type": "transformation_logic", "severity": "medium",
                         "message": f"{r.get('target_column')} lists only two status values; 'etc' leaves the rest undefined.",
                         "recommendation": "List every source status and its target code, including unknowns."})
        if r.get("target_type", "").upper().startswith("DATE") and "CHAR" in str(r.get("source_type", "")).upper():
            logic.append({"row": r["id"], "logic_sql": f"TO_DATE({r.get('source_column')}, 'YYYY-MM-DD')", "explanation": "Assumes the text is ISO formatted; confirm the format."})
    if rows:
        disc.append({"rows": ["M999"], "type": "data_drift", "severity": "low", "message": "Historic loads may contain BILLING_REGION values.", "recommendation": "Check history."})
    return json.dumps({"discrepancies": disc, "improvements": ["Add a version and owner to the document header.", "Give every target table a business key column."],
                       "logic": logic}, indent=1) + "\n" + END
