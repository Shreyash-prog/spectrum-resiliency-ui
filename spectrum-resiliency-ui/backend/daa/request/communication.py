"""
Communication: one brief per work package, written the way its engine understands it.

Every engine in the tool has an entry point that reads the request in words (dashboard_questions, document_questions,
visual_plan, dashboard_feedback, document_feedback, etl_plan ...). When one message carries several asks, each engine
must get ITS ask -- standalone, with the subject, the window and the constraints that were said once for the whole
message filled in -- and the exact tool sequence with the inputs that are already known (doc ids, dataset names,
report / dashboard / visual ids, formats). That is what this module writes; the brief carries it to Claude, which
relays the text into the tools verbatim.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from . import ledger as _ledger

ENGINE_NAMES = {"dashboard": "dashboard engine (autonomous dashboard generator)", "report": "Document Studio", "visualize": "Visual Studio", "file": "file engine (create_file)",
                "qa_sql": "QA SQL recipe", "etl_build": "ETL build recipe (etl_plan / etl_step / informatica_spec)", "sql_review": "SQL review recipe", "change_impact": "change-impact recipe",
                "profile": "profiling engine (profile_table / detect_anomalies)", "lineage": "lineage recipe (sql_lineage / related_tables)", "compare": "comparison recipe",
                "analysis": "data analysis (extract / analyze / render_chart)", "lookup": "direct lookup (run_query)", "explain": "explanation (documents / catalog)", "sql_write": "query writing recipe"}


def engine_briefs(inf: Dict[str, Any], work: Dict[str, Any], understanding: Optional[Dict[str, Any]], constraints: Dict[str, Any],
                  docs: List[Dict[str, Any]], led: Dict[str, Any]) -> List[Dict[str, Any]]:
    asks = {a["n"]: a for a in inf["asks"]}
    datasets = _ledger.by_kind(led, "dataset")
    out: List[Dict[str, Any]] = []
    for p in work.get("packages") or []:
        if p["type"] == "data":
            out.append({"package": p["id"], "asks": p["asks"], "engine": "data", "text": _data_brief(p, [asks[n] for n in p["asks"] if n in asks], datasets)})
        elif p["type"] == "build" and p["asks"][0] in asks:
            a = asks[p["asks"][0]]
            out.append({"package": p["id"], "asks": p["asks"], "engine": a["kind"], "text": _build_brief(a, p, datasets, understanding, inf.get("multi", False))})
        elif p["type"] == "edit" and p["asks"][0] in asks:
            a = asks[p["asks"][0]]
            out.append({"package": p["id"], "asks": p["asks"], "engine": a["kind"], "text": _edit_brief(a, p)})
    return out


# --------------------------------------------------------------------------- #
# Standalone request text
# --------------------------------------------------------------------------- #

def standalone(a: Dict[str, Any]) -> str:
    """The ask rewritten so an engine that sees nothing else understands it."""
    s = a["subjects"]
    bits = [a["text"].strip().rstrip(".")]
    subj = []
    if s.get("tables"):
        subj.append("tables " + ", ".join(s["tables"]))
    if s.get("uploads"):
        subj.append("the attached " + ", ".join(f"{u['name']} (doc_id {u['doc_id']})" for u in s["uploads"][:4]))
    if subj and not any(t in a["text"].lower() for t in [x.lower() for x in s.get("tables") or []]):
        bits.append("-- about " + " and ".join(subj))
    elif subj and s.get("uploads") and not any(u["name"].lower().split(".")[0][:8] in a["text"].lower() for u in s["uploads"]):
        bits.append("-- about " + " and ".join(subj))
    if a.get("window"):
        bits.append(f"-- window: {a['window']}")
    c = a.get("constraints") or {}
    cons = []
    if c.get("formats"):
        cons.append("formats: " + ", ".join(c["formats"]))
    if c.get("chart_types"):
        cons.append("chart type: " + ", ".join(c["chart_types"]))
    if c.get("colors"):
        cons.append("colours: " + ", ".join(c["colors"]) + (" as shades" if c.get("shades") else ""))
    if c.get("style"):
        cons.append("style: " + ", ".join(c["style"]))
    if c.get("top_n"):
        cons.append(f"top {c['top_n']}")
    if c.get("columns_named"):
        cons.append("columns: " + ", ".join(c["columns_named"][:8]))
    if cons:
        bits.append("-- " + "; ".join(cons))
    return " ".join(bits)


def _dataset_hint(a: Dict[str, Any], datasets: List[Dict[str, Any]]) -> str:
    """Datasets already in the conversation whose name matches the ask's subject (reuse instead of re-extracting)."""
    words = set(_ledger.tokens(a["text"])) | {t.split(".")[-1] for t in a["subjects"].get("tables") or []} | {w for u in a["subjects"].get("uploads") or [] for w in _ledger.tokens(u["name"])}
    hits = [d for d in datasets if set(d.get("tokens") or []) & words]
    return ", ".join(f"'{d['id']}' ({d.get('rows')} rows)" for d in hits[:4])


# --------------------------------------------------------------------------- #
# Package briefs
# --------------------------------------------------------------------------- #

def _data_brief(p: Dict[str, Any], asks: List[Dict[str, Any]], datasets: List[Dict[str, Any]]) -> str:
    s = p["subjects"]
    lines = [f"### Data package {p['id']} -- serves ask{'s' if len(p['asks']) > 1 else ''} {', '.join(map(str, p['asks']))}" + (" (do it ONCE; every ask on this subject reuses it)" if p.get("once") else "")]
    if "documents" in p["needs"] and s.get("uploads"):
        lines.append("Documents: document_outline(doc_id) for " + ", ".join(f"{u['name']} (doc_id {u['doc_id']})" for u in s["uploads"][:4]) +
                     "; document_sql for the statements and the tables they touch; read_part only for the parts the asks need (rules, mappings, versions); load_table_part turns a sheet into a dataset when numbers are needed.")
    if "extract" in p["needs"] or "profile" in p["needs"]:
        if s.get("tables"):
            lines.append("Database: describe_table on " + ", ".join(s["tables"]) + "; ONE extract per subject at the grain the asks need (time column + 1-4 measures + 1-3 low-cardinality dimensions, <= 50k rows); analyze for derived measures.")
        elif s.get("uploads") and "documents" not in p["needs"]:
            lines.append("Data behind the attachment(s): the tables the document names (document_outline -> entities.tables; check_objects) -> extract at the grain needed; or load_table_part when the sheet itself is the data.")
        elif s.get("terms"):
            lines.append("No table named: search_schema for " + ", ".join(f"'{t}'" for t in s["terms"]) + " (and related_tables / search_past_queries), name the choice in the answer, then extract once.")
        else:
            lines.append("Subject from the conversation so far (the previous question's tables / datasets); extract once if nothing usable exists.")
        if "profile" in p["needs"]:
            lines.append("Profiling: profile_table does the exploration in one call (partitions, time axis, rows per period, column health); detect_anomalies / compare_distributions on the suspicious columns.")
    if "catalog" in p["needs"]:
        lines.append("Catalog: describe_table / related_tables / sql_lineage / search_schema; no extract needed unless numbers are asked.")
    hint = ", ".join(sorted({h for a in asks for h in [_dataset_hint(a, datasets)] if h}))
    if hint:
        lines.append("Datasets already here that match (reuse, do not re-extract): " + hint)
    lines.append("Check: totals reconcile with a direct COUNT/SUM; the window matches; capped extracts are flagged.")
    return "\n".join(lines)


def _build_brief(a: Dict[str, Any], p: Dict[str, Any], datasets: List[Dict[str, Any]], understanding: Optional[Dict[str, Any]], multi: bool) -> str:
    from .. import intent
    k = a["kind"]
    req = standalone(a)
    lines = [f"### Ask {a['n']} -> {ENGINE_NAMES.get(k, k)}", f"Request to pass to the engine (verbatim): \"{req}\""]
    ds = _dataset_hint(a, datasets)
    doc_ids = [str(u["doc_id"]) for u in a["subjects"].get("uploads") or []]
    fmts = list((a.get("constraints") or {}).get("formats") or [])
    if k == "dashboard":
        lines += ["Steps: (data package first) -> dashboard_questions(request=<the request above>, dataset_names=[<the datasets of its data package" + (f"; existing: {ds}" if ds else "") + ">])"
                  " -> its questions go into the ONE ask_user round -> propose_dashboard(request, answers) -> review titles / measures / filters -> plan_dashboard -> fix handoff issues (update_dashboard) -> build_dashboard(dashboard_id).",
                  "Hand back: dashboard_id + version, the page (shown automatically), 2-4 lines on what it shows and the assumptions. Later feedback: dashboard_feedback(dashboard_id, the user's words) -> build_dashboard."]
    elif k == "report":
        lines += ["Steps: (data package first) -> document_questions(request=<the request above>" + (", sample_doc='doc:<id>' if a template was attached" if doc_ids else "") + ")"
                  " -> its questions go into the ONE ask_user round -> propose_document(request, answers) -> plan_document(spec) -> write_section for EVERY section against its brief (+ add_kpis / add_chart / add_table / add_image) -> build_document(report_id" + (f", formats='{','.join(fmts)}'" if fmts else "") + ").",
                  "Hand back: report_id + version, the file(s) (download cards appear automatically), what is inside each file. Later feedback: document_feedback(report_id, the user's words) / update_document(ops) -> build_document."]
    elif k == "visualize":
        lines += ["Steps: (data package first) -> visual_plan(request=<the request above>, dataset='<dataset>') decides native (render_chart type) / D3 template / custom script and the encoding -> build_visual (or render_chart for a quick native one)"
                  + ("; the chart type(s) asked: " + ", ".join(a["constraints"]["chart_types"]) if (a.get("constraints") or {}).get("chart_types") else "") + ".",
                  "Hand back: the visual in the answer with a one-paragraph reading (the number behind the picture). Later feedback: update_visual(visual_id, ops) / render_chart again."]
    elif k == "file":
        kinds = ", ".join(fmts) if fmts else "xlsx for data, sql for SQL, csv for one flat list"
        lines += [f"Steps: (data package first) -> create_file(kind=<{kinds}>, content={{\"dataset\": ...}} or {{\"sheets\": [...]}} / the SQL text, file_name=<descriptive>) -- only the file(s) asked; a multi-section document goes through Document Studio instead.",
                  "Hand back: the download card (automatic) + one line naming the file and what is in it (row counts; capped extracts say so)."]
    elif k == "qa_sql":
        lines += ["Steps: document_sql / read_part on " + (f"doc_id {', '.join(doc_ids)}" if doc_ids else "the attached mapping (or the catalog when none)") + " -> one read-only check per rule / CR line (counts, nulls, referential, grain, before/after totals) -> validate_sql on EVERY query -> run_query with FETCH FIRST to prove each runs"
                  " -> create_file(kind='sql', file_name='QA_<subject>.sql') with a comment per check -> a check matrix in the answer (check, expected result, what a failure means).",
                  "Hand back: the .sql file + the matrix; queries that cannot run here are marked with the reason."]
    elif k == "etl_build":
        lines += ["Steps: etl_plan(" + (f"doc_ids={','.join(doc_ids)}" if doc_ids else "the attached mapping documents") + ") -> walk the steps in dependency order with etl_step(n) -> validate_sql read-only on every SELECT body -> create_file(kind='sql') per final table (DDL + load SQL + validation SQL)"
                  " -> informatica_spec(step=0, save_as='<project>') then per step -> lineage diagram.",
                  "Hand back: the SQL file(s), the Informatica spec file(s), the step list with load types; objects not visible here are flagged, never guessed."]
    else:
        ctx = {"subjects": list(a["subjects"].get("tables") or []), "search_terms": list(a["subjects"].get("terms") or []), "docs": bool(doc_ids), "window": a.get("window"),
               "formats": fmts, "no_files": False, "audience": (understanding or {}).get("audience") if understanding else None, "facet": None, "question_short": a["text"][:120]}
        for d in intent.deliverables_for(k, ctx)[:3]:
            lines.append(f"- {d['what']} | how: {d['how']} | output: {d['output']} | check: {d['check']}")
        if ds:
            lines.append("Datasets already here that match: " + ds)
    if a.get("also"):
        lines.append("Also asked with it: " + ", ".join({"visualize": "a visual (render_chart / build_visual from the same dataset)", "file": "a file (create_file from the same dataset)", "report": "a document (Document Studio)"}.get(x, x) for x in a["also"]))
    if a.get("missing_reference"):
        lines.append("Note: the ask refers to something that does not exist in this conversation; build it new and say so in the answer.")
    return "\n".join(lines)


def _edit_brief(a: Dict[str, Any], p: Dict[str, Any]) -> str:
    t = a["edit"]["resolved"]
    words = a["text"].strip()
    lines = [f"### Ask {a['n']} -> change to {t['describe']} (reference confidence {a['edit']['confidence']}: {a['edit']['why']})", f"The user's words (pass verbatim to the feedback tool): \"{words}\""]
    if t["kind"] == "document":
        lines += [f"Steps: get_document({t['id']}) -> document_feedback(report_id={t['id']}, text=<the words>) maps them to ops and applies them (rename / move / add / remove sections, rewrite, brand, formats, theme, revert); update_document(ops) for what it could not map -> build_document({t['id']}" + (f", formats='{','.join(t['formats'])}'" if t.get("formats") else "") + ").",
                  "Hand back: the new version number, 'what changed', the rebuilt file(s). Only what was asked changes."]
    elif t["kind"] == "dashboard":
        lines += [f"Steps: get_dashboard({t['id']}) -> dashboard_feedback(dashboard_id={t['id']}, text=<the words>) -> update_dashboard for anything NOT mapped -> build_dashboard({t['id']}).",
                  "Hand back: the new version, the diff ('what changed'), the page. Only what was asked changes."]
    elif t["kind"] == "visual":
        lines += [f"Steps: get_visual({t['id']}) -> update_visual(visual_id={t['id']}, ops=[...]) with the change (type, encoding, theme, title, size, template options) -> it re-renders.",
                  "Hand back: the new version and the visual."]
    elif t["kind"] == "chart":
        lines += [f"Steps: list_charts -> take the spec of {t['id']} (\"{t.get('title', '')}\") -> apply exactly the change (type / colors / palette / style / legend / title_style / axes / series_style) -> render_chart again with the same data.",
                  "Hand back: the re-rendered chart and one line on what changed."]
    elif t["kind"] == "file":
        if t.get("report_id"):
            lines += [f"The file belongs to document report_id {t['report_id']}: document_feedback / update_document on it, then build_document."]
        else:
            lines += [f"Files are immutable: list_files -> create_file again with the change applied (same content, new theme / layout / name), then say which file supersedes file_id {t['id']}."]
    else:
        lines += ["Steps: find it with list_files / list_charts / get_document, apply the change, re-render once."]
    if a["edit"].get("candidates") and len(a["edit"]["candidates"]) > 1 and a["edit"]["confidence"] != "high":
        lines.append("Other candidates (in case another was meant): " + "; ".join(c["describe"][:70] for c in a["edit"]["candidates"][:3] if c["id"] != t["id"]))
    return "\n".join(lines)
