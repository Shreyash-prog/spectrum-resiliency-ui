"""
Intake: turns a raw question (+ attached documents + the target database) into a structured BRIEF before Claude
starts, so the run begins with the shape of the task instead of discovering it one tool call at a time.

No model calls here; everything is deterministic and fast:
  * task types from the wording (lookup, analysis, visualize / visualize_open, file, report, change_impact,
    sql_review, qa_sql, explain, compare) -- several can apply
  * explicit constraints: chart types, colours / palettes, top-N, formats, sort order, date windows, columns named
  * specificity: "precise" (the user said how) vs "open" (the tool decides and explains)
  * document manifest: per document the kind, parts, SQL statements, entities (tables, change ids, versions)
  * subject objects: schema.table names the documents and the question point at, cross-checked against the
    current database (exists? queryable? rows?) through the catalog cache
  * playbooks to attach (see playbooks.py)
The brief is rendered as text for the prompt and kept as JSON on the message for the UI/audit.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import docmodel, documents, playbooks
from .config import TargetConfig

log = logging.getLogger("daa.intake")

CHART_WORDS = {"line": ["line chart", "line graph", "trend line", "as a line"], "bar": ["bar chart", "bar graph", "bars"], "stacked_bar": ["stacked"],
               "horizontal_bar": ["horizontal bar"], "area": ["area chart"], "pie": ["pie"], "doughnut": ["doughnut", "donut"], "scatter": ["scatter"],
               "heatmap": ["heatmap", "heat map"], "treemap": ["treemap", "tree map"], "sunburst": ["sunburst"], "sankey": ["sankey", "flow diagram"],
               "funnel": ["funnel"], "gauge": ["gauge", "dial"], "histogram": ["histogram", "distribution of"], "boxplot": ["box plot", "boxplot"],
               "candlestick": ["candlestick"], "radar": ["radar", "spider chart"], "mixed": ["bar and line", "bars with a line", "combo chart"]}
COLOR_WORDS = ["purple", "violet", "blue", "navy", "green", "orange", "red", "teal", "grey", "gray", "pink", "magenta", "yellow", "gold", "black", "monochrome", "spectrum"]
FORMAT_WORDS = {"pdf": ["pdf"], "xlsx": ["excel", "xlsx", "spreadsheet", "workbook"], "csv": ["csv"], "md": ["markdown", ".md"], "html": ["html", "web page", "interactive page"],
                "sql": ["sql file", ".sql", "sql script"], "txt": ["text file", ".txt"], "json": ["json file", ".json"], "png": ["png"], "jpeg": ["jpeg", "jpg"], "svg": ["svg"]}
TASK_WORDS = {
    "etl_build": ["sql to load", "sqls to load", "load the final table", "load data into", "load the data into", "staging table", "intermediate table",
                  "informatica", "powercenter", "idmc", "mapping to sql", "build the etl", "build the mapping", "develop the extract", "develop the etl",
                  "etl design", "load plan", "load logic", "workflow", "sessions", "implementation sql", "develop this", "how do i load", "how to load"],
    "profile": ["profile", "profiling", "data quality", "dq check", "health check", "anomal", "outlier", "drift", "null count", "null rate", "nulls",
                "zero count", "zeros", "loaded into", "load volume", "row count over", "rows per day", "rows per week", "rows per month", "unusual", "spike",
                "metadata exploration", "explore the table", "looks wrong", "look right", "sanity check", "data looks", "missing data", "gaps in",
                "level shift", "change point", "trend in the volume", "volume trend", "partition columns"],
    "change_impact": ["impact", "affect", "affected", "downstream", "upstream", "dependen", "cr ", "cr-", "change request", "chgid", "what changes", "ripple", "blast radius", "consumers", "break"],
    "sql_review": ["make sense", "review the sql", "review this sql", "validate the logic", "logic correct", "is the sql", "does the sql", "mapping document", "mapping sql", "transformation rule", "business sense", "code review"],
    "qa_sql": ["qa sql", "qa queries", "test sql", "test queries", "test cases", "validation sql", "validation queries", "how to test", "once implemented", "regression", "audit sql", "data quality checks", "dq checks", "unit test"],
    "report": ["report", "write-up", "writeup", "document the", "assessment", "briefing", "deck", "summary document", "one-pager", "memo"],
    "file": ["export", "download", "file", "spreadsheet", "excel", "csv", "pdf", "markdown", "save as"],
    "dashboard": ["dashboard", "dash board", "dashboards"],
    "visualize": ["chart", "graph", "plot", "visuali", "heatmap", "treemap", "trend"],
    "compare": ["compare", "difference between", "vs ", "versus", "diff ", "reconcile", "match"],
    "explain": ["explain", "what is", "what does", "how does", "describe", "walk me through", "meaning of"],
    "lookup": ["how many", "count", "list", "which", "what are", "top ", "largest", "latest", "show me the rows"],
    "analysis": ["why", "analy", "breakdown", "break down", "by region", "by month", "over time", "driver", "contribut", "growth", "decline", "share of"],
}


def analyze_request(question: str, document_ids: List[int], user_id: int, conversation_id: int, target: TargetConfig,
                    context_ids: Optional[List[int]] = None, answers: Optional[Dict[str, Any]] = None,
                    history_messages: int = 0, prior: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The brief for one question. `answers` is the answered question set when this message answers clarification
    questions from the previous turn (the task is then the original question's; nothing is re-asked). `prior` is
    the previous question's brief in this conversation (follow-ups inherit its intent and subjects)."""
    from . import clarify, intent
    q = (question or "").strip()
    origin_q = ((answers or {}).get("origin") or {}).get("question") if answers else None
    low = (origin_q or q).lower() if answers else q.lower()
    task_types = _task_types(low)
    constraints = _constraints(origin_q or q if answers else q, low)
    constraints["no_questions"] = clarify.no_questions_requested(q) or clarify.no_questions_requested(origin_q or "")
    docs = _document_manifest(document_ids, user_id, conversation_id) if document_ids else []
    if "etl_build" in task_types and not docs and not any(w in low for w in ("informatica", "powercenter", "idmc", "etl", "load plan", "staging")):
        task_types.remove("etl_build")          # "lineage of table X" without documents is a database question
    if "etl_build" in task_types and "change_impact" in task_types and not any(w in low for w in ("load", "build", "develop", "informatica", "staging", "etl")):
        task_types.remove("etl_build")
    if docs and not any(t in task_types for t in ("etl_build", "change_impact", "sql_review", "qa_sql", "report", "file", "visualize", "lookup", "analysis")):
        task_types.append("explain")
    restyle = _restyle_request(low, bool(history_messages))
    understanding: Optional[Dict[str, Any]] = None
    if restyle:
        task_types.insert(0, "restyle")
        constraints["restyle"] = restyle
    else:
        # the intent engine: explicit keywords, paraphrases and context -> intent, action items, assumptions, questions
        try:
            understanding = intent.infer(origin_q or q if answers else q, low, docs, constraints, task_types, prior, bool(history_messages))
            merged = list(understanding["task_types"])
            for t in task_types:                       # keep every keyword-detected type as well (playbooks, clarify checks)
                if t not in merged:
                    merged.append(t)
            task_types = merged
        except Exception as exc:  # noqa: BLE001
            log.warning("intent inference failed: %s", exc)
    # the request engines (v6.0): every ask in the message, its subject, the artifact it refers back to, the work plan,
    # one brief per engine and the answer contract -- resolved against the conversation ledger
    request_map: Optional[Dict[str, Any]] = None
    brief_note = ""
    try:
        from . import request as _request
        request_map = _request.analyze(origin_q or q if answers else q, understanding, constraints, task_types, docs, user_id, conversation_id, history_messages, prior)
        if answers:
            request_map["questions"] = []                 # this message answers the questions; nothing is re-asked
        for a in request_map["asks"]:                      # every ask's task types count (playbooks, orchestrator budget, clarify checks)
            for t in a.get("task_types") or []:
                if t not in task_types and (t in TASK_WORDS or t in ("lineage", "sql_write")):
                    task_types.append(t)
        # a design change on one artifact next to new work ("...and make the title of the PDF bold") is not a restyle run
        if restyle and request_map.get("multi") and any(not a.get("edit") for a in request_map["asks"]):
            task_types = [t for t in task_types if t != "restyle"]
            constraints.pop("restyle", None)
            understanding = intent.infer(origin_q or q if answers else q, low, docs, constraints, [t for t in task_types if t != "restyle"], prior, bool(history_messages))
            for t in understanding["task_types"]:
                if t not in task_types:
                    task_types.append(t)
            brief_note = "design change folded into the work plan"
    except Exception as exc:  # noqa: BLE001
        log.warning("request engines failed: %s", exc)
    specificity = "precise" if (constraints["chart_types"] or constraints["colors"] or constraints["style"] or constraints["formats"] or constraints["top_n"] or constraints["columns_named"]) else "open"
    if "visualize" in task_types and not constraints["chart_types"]:
        task_types.append("visualize_open")
    subjects = _subjects(low, docs, target)
    brief = {"question": q, "task_types": task_types, "specificity": specificity, "constraints": constraints,
             "documents": docs, "subjects": subjects, "target": {"env": target.env, "db": target.db, "schemas": target.allowed_schemas},
             "playbooks": playbooks.select(task_types, bool(docs), generic=bool(understanding and understanding.get("mode") != "explicit"), multi=bool(request_map and request_map.get("multi"))),
             "understanding": understanding, "request": request_map, **({"note": brief_note} if brief_note else {})}
    if understanding and not understanding.get("subjects") and subjects.get("in_this_database"):
        understanding["subjects"] = [o["name"] for o in subjects["in_this_database"][:6]]
    if "etl_build" in task_types and docs:
        brief["etl_preview"] = _etl_preview(user_id, conversation_id, [int(d["doc_id"]) for d in docs])
    # discrepancies between the request and what is actually there
    all_docs = documents.list_for_conversation(conversation_id, user_id)
    try:
        items = clarify.discrepancies(origin_q or q if answers else q, docs, all_docs, constraints, task_types, target,
                                      list(context_ids or []), history_messages, is_answer=bool(answers))
        named = constraints.get("tables_named") or []
        missing_here = [n for n in named if n.lower() in {m.lower() for m in (subjects.get("not_visible") or [])}]
        if named and missing_here and len(missing_here) == len(named):
            elsewhere = clarify.tables_elsewhere(missing_here, target)
            if elsewhere:
                items.append({"code": "tables_elsewhere", "severity": "note",
                              "text": "The table(s) named are not visible in " + target.code + " but exist in " + ", ".join(sorted({e["target"] for e in elsewhere})) + ": " +
                                      ", ".join(f"{e['name']} ({e['target']} as {e['as']})" for e in elsewhere[:5]) + ".",
                              "suggestion": "Say so and suggest switching the environment (left panel) if that is what the user meant."})
    except Exception as exc:  # noqa: BLE001
        log.warning("discrepancy check failed: %s", exc)
        items = []
    brief["discrepancies"] = items
    brief["hard_stop"] = any(it["severity"] == "stop" for it in items)
    if answers:
        brief["answers"] = {"set_id": answers.get("set_id"), "text": clarify.answers_text(answers), "origin_question": origin_q}
    return brief


def _etl_preview(user_id: int, conversation_id: int, doc_ids: List[int]) -> Optional[Dict[str, Any]]:
    try:
        from . import etlplan
        plan = etlplan.build(user_id, conversation_id, doc_ids)
    except Exception as exc:  # noqa: BLE001
        log.warning("etl preview failed: %s", exc)
        return None
    if plan.get("error"):
        return None
    order = [f"step {s['step']}: {s['object']}" + (f" ({s['stage']})" if s.get("stage") else "") + f" — {s['kind'].replace('_', ' ')}, {s['load_type']}"
             + (f"; depends on {', '.join(d.split('.')[-1] for d in s['depends_on'])}" if s["depends_on"] else "") for s in plan["steps"]]
    return {"steps": len(plan["steps"]), "statements": plan.get("statements", 0), "external": len(plan.get("external_sources") or []),
            "final_tables": [t["table"] for t in plan.get("final_tables") or []], "order": order[:16]}


# --------------------------------------------------------------------------- #
# Pieces
# --------------------------------------------------------------------------- #

_OBJECT_NAME = re.compile(r"\b[a-z][a-z0-9$#]*\.[a-z][a-z0-9_$#]*\b|\b[a-z][a-z0-9$#]*_[a-z0-9_$#]+\b|\bcharter\b")


def _task_types(low: str) -> List[str]:
    # Words inside an object name are not the ask: CHARTER.CUSTOMER_MART is not a request for a "chart", ACCOUNT_REPORT_FILE not for a "report" or a "file".
    # (Real schema: CHARTER. Every question that named one of its tables was tagged as a chart request.)
    low = _OBJECT_NAME.sub(" object ", low)
    found: List[str] = []
    for t, words in TASK_WORDS.items():
        if any(w in low for w in words):
            found.append(t)
    if not found:
        found.append("lookup" if "?" in low or low.split(" ")[0] in ("how", "what", "which", "who", "when", "where", "is", "are", "do", "does") else "analysis")
    return found


DESIGN_WORDS = [r"panel", r"tile", r"kpi", r"filter", r"widget", r"static", r"interactive", r"dynamic", r"snapshot", r"pages?", r"tabs?", r"split", r"merge", r"combine", r"compress", r"palette", r"watermark", r"legend", r"bold", r"italic", r"font", r"colou?rs?", r"recolou?r", r"palette", r"shade", r"title", r"axis", r"axes", r"label",
                r"gridlines?", r"landscape", r"portrait", r"letter size", r"a4", r"margin", r"logo", r"header", r"footer", r"cover page",
                r"table of contents", r"page numbers?", r"bigger", r"smaller", r"larger", r"wider", r"taller", r"thicker", r"thinner", r"dashed",
                r"dotted", r"markers?", r"background", r"transparent", r"dark", r"light", r"theme", r"style", r"look", r"layout", r"spacing",
                r"orientation", r"resize", r"rotate", r"align", r"centre", r"center", r"left", r"right", r"top", r"bottom", r"move the", r"swap",
                r"rename", r"caption", r"annotat", r"highlight", r"percent", r"format", r"decimal", r"thousands", r"currency", r"sort", r"order",
                r"stack", r"horizontal", r"vertical", r"pie", r"bar", r"line", r"area", r"heatmap", r"professional", r"cleaner", r"polish",
                r"branded", r"brand", r"corporate", r"match the", r"same colou?rs? as", r"consistent"]
REFER_WORDS = [r"that (?:chart|graph|plot|visual|pdf|report|document|doc|file|image|table|heatmap|dashboard|word doc|panel|tile|kpi)",
               r"the (?:chart|graph|plot|visual|pdf|report|document|doc|file|image|table|heatmap|dashboard|word doc)s? (?:you|we|from|above|before|earlier|just|i)",
               r"(?:previous|earlier|last|above|existing|same|generated|created|built) (?:chart|graph|plot|visual|pdf|report|document|doc|file|image|table|heatmap|dashboard|one)",
               r"(?:in|on|of|to|for|from) the (?:chart|graph|plot|visual|pdf|report|document|doc|file|image|table|heatmap|dashboard)\b",
               r"\b(?:first|second|third|fourth|last|top|bottom|left|right|upper|lower)[- ](?:chart|panel|tile|kpi|graph|table|visual|row)\b",
               r"\b(?:this|these|the) (?:image|images|logo|logos|picture|pictures|png|jpe?g)s?\b", r"\b(?:the|these|those|both|all|two|three) (?:pages?|tabs?|panels)\b",
               r"\b(?:it|this|that|them|those)\b (?:in|with|to|but|into|onto)\b", r"\b(?:redo|regenerate|rebuild|re-?render|re-?create|update|change|modify|tweak|adjust|fix|make)\b",
               r"^(?:also|and|now|then|but)\b", r"\bagain\b", r"\binstead\b", r"\bsame (?:chart|graph|report|data|thing)\b"]
NEW_WORK_WORDS = [r"\bhow many\b", r"\bcount\b", r"\bwhich\b", r"\bwhy\b", r"\bselect\b", r"\bfrom [a-z_]+\.[a-z_]+", r"\bnew (?:chart|report|analysis|query|file)\b",
                  r"\b(?:chart|graph|plot|visual|report|pdf|document|heatmap) (?:of|for|showing|with the)\b", r"\bprofile\b", r"\bexport\b"]


def _restyle_request(low: str, has_history: bool) -> Optional[Dict[str, Any]]:
    """Design-change wording about something already produced: which design words were used and how the
    request refers back. None when it reads like a fresh analysis question."""
    design = [w for w in DESIGN_WORDS if re.search(r"\b" + w, low)]
    refers = [w for w in REFER_WORDS if re.search(w, low)]
    if not design or not refers or not has_history:
        return None
    explicit = any(re.search(w, low) for w in REFER_WORDS[:4] + [r"\bagain\b", r"\binstead\b", r"\bmake (?:it|this|that|them|those)\b",
                                                                r"\b(?:it|this|that) (?:looks?|seems|is|needs)\b", r"\bthe (?:uploaded|attached) (?:logo|image|picture|png|jpe?g|icon)\b",
                                                                r"\b(?:redo|regenerate|rebuild|re-?render|re-?create|restyle|reformat|recolou?r)\b"])
    new_work = any(re.search(w, low) for w in NEW_WORK_WORDS)
    if new_work and not explicit:
        return None
    verb = any(re.search(w, low) for w in [r"\b(?:update|change|modify|tweak|adjust|fix|resize|rotate|crop|move|swap|rename|add|remove|drop|replace|hide|show|widen|shrink|reorder|enlarge|bigger|smaller|split|merge|combine|compress|collapse|separate)\b",
                                           r"\bmake (?:the \w+)\b", r"\b(?:put|bring) (?:the |these |both |all )?(?:\w+ )?(?:pages|tabs|panels) together\b"])
    if not explicit and not verb:
        return None
    specific = any(re.search(r"\b" + w, low) for w in (r"legend", r"bold", r"font", r"colou?r", r"landscape", r"portrait", r"logo", r"title", r"axis", r"label",
                                                       r"dashed", r"marker", r"gridline", r"header", r"footer", r"margin", r"percent", r"decimal", r"caption", r"size"))
    return {"design_words": design[:8], "specific": specific,
            "kind": ("dashboard" if re.search(r"\b(dash-?boards?|panels?|tiles?|kpis?|widgets?|tabs?)\b", low) or (re.search(r"\bpages?\b", low) and re.search(r"\b(split|merge|combine|compress|collapse|separate|tabs?)\b", low)) else "chart" if re.search(r"\b(chart|graph|plot|heatmap|visual|legend|axis|axes|gridline|marker)s?\b", low) else
                     "document" if re.search(r"\b(pdf|report|document|doc|word|docx|page|cover|header|footer|margin|table of contents|landscape|portrait)s?\b", low) else
                     "image" if re.search(r"\b(image|logo|picture|png|jpe?g|icon)s?\b", low) else "output")}


def _constraints(q: str, low: str) -> Dict[str, Any]:
    chart_types = [t for t, words in CHART_WORDS.items() if any(w in low for w in words)]
    if "stacked_bar" in chart_types and "bar" in chart_types:
        chart_types.remove("bar")
    colors = [c for c in COLOR_WORDS if re.search(r"\b" + c + r"s?\b", low)]
    shades = bool(re.search(r"\b(shades?|tones?|tints?|gradient|monochrome)\b", low))
    formats = [f for f, words in FORMAT_WORDS.items() if any(w in low for w in words)]
    m = re.search(r"\btop\s+(\d{1,4})\b|\b(\d{1,4})\s+(?:largest|biggest|highest|lowest|smallest|most|best|worst)\b|\bfirst\s+(\d{1,4})\b", low)
    top_n = int(next(g for g in m.groups() if g)) if m else None
    sort = "ascending" if re.search(r"\b(ascending|lowest first|smallest first)\b", low) else ("descending" if re.search(r"\b(descending|highest first|largest first)\b", low) else None)
    window = re.findall(r"\b(last|past|previous)\s+(\d{1,3})\s+(day|week|month|quarter|year)s?\b", low)
    dates = re.findall(r"\b(20\d{2}-\d{2}-\d{2}|20\d{2}q[1-4]|q[1-4]\s*20\d{2}|20\d{2})\b", low)
    cols = sorted({c for c in re.findall(r"\b([A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+)\b", q) if len(c) <= 40})
    tables = sorted({m.lower() for m in re.findall(r"\b([A-Za-z_][\w$]*\.[A-Za-z_][\w$]*)\b", q) if not m.lower().endswith((".xlsx", ".docx", ".pdf", ".csv", ".sql", ".zip", ".txt", ".md", ".png", ".jpg"))})
    counts = {"charts": _number_before(low, ("chart", "graph", "visual")), "files": _number_before(low, ("file", "export"))}
    style = [k for k, words in STYLE_WORDS.items() if any(re.search(r"\b" + w + r"\b", low) for w in words)]
    return {"chart_types": chart_types, "colors": colors, "shades": shades, "style": style, "formats": formats, "top_n": top_n, "sort": sort,
            "time_window": [f"{n} {u}{'s' if int(n) != 1 else ''}" for _, n, u in window][:3], "dates_mentioned": dates[:6],
            "columns_named": cols[:30], "tables_named": tables[:20], "counts": {k: v for k, v in counts.items() if v},
            "no_files": bool(re.search(r"\b(no files?|without (?:a )?file|chat only|in the chat only|don't create (?:a )?file)\b", low)),
            "chat_only_charts": bool(re.search(r"\b(in the chat|inline)\b", low))}


STYLE_WORDS = {
    "dark": ["dark (?:theme|mode|background)", "dark"], "minimal": ["minimal(?:ist)?", "clean", "simple look", "no clutter"],
    "pastel": ["pastel", "soft colou?rs", "muted"], "vivid": ["vivid", "bright", "bold colou?rs", "high contrast", "saturated"],
    "monochrome": ["monochrome", "single colou?r", "one colou?r", "greyscale", "grayscale", "black and white"],
    "no_gridlines": ["no grid ?lines", "without grid ?lines", "remove the grid"], "no_legend": ["no legend", "without (?:a )?legend", "hide the legend"],
    "labels": ["data labels", "show (?:the )?values", "label (?:each|the) (?:bar|point|slice)", "with values", "annotate"],
    "smooth": ["smooth(?:ed)?", "curved"], "gradient": ["gradient"], "percent": ["percent(?:age)?s?", "as a share", "share of total", "in %"],
    "large_fonts": ["large(?:r)? fonts?", "big(?:ger)? (?:text|labels)", "readable from a distance", "for a slide", "presentation(?:-| )ready", "slide(?:-| )ready"],
    "sorted": ["sorted", "in order", "ranked", "largest first", "smallest first"], "horizontal": ["horizontal"], "stacked": ["stacked"],
    "thin_lines": ["thin lines?"], "thick_lines": ["thick lines?", "bold lines?"], "no_markers": ["no markers?", "without (?:dots|markers|points)"],
    "corporate": ["corporate", "brand colou?rs", "company colou?rs", "cox (?:blue|colou?rs)", "charter (?:blue|colou?rs)", "spectrum (?:blue|colou?rs)"],
    "colorblind": ["colou?r-?blind", "accessible", "cvd"], "transparent": ["transparent background"], "square": ["square"], "wide": ["wide", "banner"],
}

_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "a single": 1, "single": 1}


def _number_before(low: str, nouns: tuple) -> Optional[int]:
    for n in nouns:
        m = re.search(r"\b(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|single)\s+(?:\w+\s+){0,2}" + n + r"s?\b", low)
        if m:
            g = m.group(1)
            return int(g) if g.isdigit() else _NUM.get(g)
    return None


def _document_manifest(document_ids: List[int], user_id: int, conversation_id: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for d in documents.list_for_conversation(conversation_id, user_id):
        if int(d["doc_id"]) not in document_ids:
            continue
        row = documents.get_doc(int(d["doc_id"]), user_id)
        model = docmodel.load(Path(str(row["storage_path"]))) if row else None
        src = str(d.get("mime_type") or "")
        item: Dict[str, Any] = {"doc_id": int(d["doc_id"]), "file_name": d["file_name"], "size_bytes": d["size_bytes"], "status": d["extract_status"],
                                "from_archive": src[4:] if src.startswith("zip:") else None}
        if model:
            parts = model.get("parts", [])
            item.update({"kind": model.get("kind"), "parts": len(parts),
                         "part_summary": [f"{p['id']} {p['kind']} '{p['title'][:40]}'" + (f" {p.get('rows')} rows" if p.get("rows") is not None else (f" {p.get('chars')} chars" if p.get("chars") else "")) for p in parts[:14]]
                                         + ([f"… {len(parts) - 14} more"] if len(parts) > 14 else []),
                         "sql_statements": len(model.get("sql_statements", [])),
                         "tables": (model.get("entities") or {}).get("tables", [])[:25],
                         "change_ids": (model.get("entities") or {}).get("change_ids", [])[:20],
                         "versions": (model.get("entities") or {}).get("versions", [])[-5:],
                         "ddl_tables": []})
            if model.get("kind") == "sql" and any(s["kind"] == "create_table" for s in model.get("sql_statements", [])):
                try:
                    code = docmodel.part_text(Path(str(row["storage_path"])), "p1") or ""
                    item["ddl_tables"] = [{"table": t["table"], "columns": t["column_count"], "pk": t["primary_key"]} for t in docmodel.parse_ddl(code)][:10]
                except Exception:  # noqa: BLE001
                    pass
        else:
            item.update({"kind": "image" if d["extract_status"] == "IMAGE" else "other", "parts": 0})
        out.append(item)
    return out


def _subjects(low: str, docs: List[Dict[str, Any]], target: TargetConfig) -> Dict[str, Any]:
    """Tables the question/documents are about, with their status in the current database."""
    from . import sqlintel
    counts: Dict[str, int] = {}
    for d in docs:
        for t in d.get("ddl_tables", []):
            counts[t["table"].lower()] = counts.get(t["table"].lower(), 0) + 50
        for i, t in enumerate(d.get("tables", [])[:25]):
            counts[t.lower()] = counts.get(t.lower(), 0) + max(1, 25 - i)
        # the file name usually carries the subject (SALES_PERFORMANCE_...): keep it as a hint
    for m in re.findall(r"\b([a-z_][\w$]*\.[a-z_][\w$]*)\b", low):
        if not m.endswith((".xlsx", ".docx", ".pdf", ".csv", ".sql", ".zip", ".txt", ".md", ".png", ".jpg")):
            counts[m] = counts.get(m, 0) + 40
    hints = []
    for d in docs:
        base = Path(d["file_name"]).stem.split("__")[-1]          # zip members carry their folder as prefix__
        stem = re.sub(r"[_\s\-]+v?\d+(\.\d+)*.*$", "", base, flags=re.I)
        stem = re.split(r"[_\s\-](?:horizon|data|mapping|model|dictionary|blueprint|ddl|folder)\b", stem, flags=re.I)[0]
        stem = stem.strip(" _-").replace(" ", "_").lower()
        if 3 <= len(stem) <= 40 and stem not in hints:
            hints.append(stem)
    ranked = [k for k, _ in sorted(counts.items(), key=lambda kv: -kv[1])][:30]
    checked: List[Dict[str, Any]] = []
    try:
        if ranked:
            res = sqlintel.check_objects(target, ranked)
            checked = res["objects"]
    except Exception as exc:  # noqa: BLE001
        log.warning("subject check failed: %s", exc)
    # names not found under their documented schema may exist here under another schema (DDL says CHARTER.X,
    # the read-only account sees EDW_DW.X); and document-name hints are matched by bare table name
    hint_hits: List[Dict[str, Any]] = []
    try:
        from . import catalog
        cat = catalog.get(target) or {"tables": []}
        by_table: Dict[str, List[Dict[str, Any]]] = {}
        for t in cat.get("tables", []):
            by_table.setdefault(t["table"].lower(), []).append(t)
        missing = [c["name"] for c in checked if c["exists"] is False]
        for name in missing[:30]:
            bare = name.split(".")[-1].lower()
            for t in by_table.get(bare, [])[:2]:
                hint_hits.append({"name": f"{t['schema']}.{t['table']}", "rows": t.get("rows"), "columns": len(t.get("columns") or []),
                                  "from_hint": name.lower(), "note": f"documented as {name}; here it is {t['schema']}.{t['table']}"})
        for h in hints[:5]:
            for key, ts in by_table.items():
                if key == h or key.startswith(h + "_"):
                    for t in ts[:1]:
                        full = f"{t['schema']}.{t['table']}"
                        if not any(x["name"] == full for x in hint_hits):
                            hint_hits.append({"name": full, "rows": t.get("rows"), "columns": len(t.get("columns") or []), "from_hint": h})
                if len(hint_hits) >= 16:
                    break
    except Exception as exc:  # noqa: BLE001
        log.warning("hint lookup failed: %s", exc)
    return {"candidates": ranked, "in_this_database": [c for c in checked if c["exists"]], "not_visible": [c["name"] for c in checked if not c["exists"]],
            "name_hints": hints[:5], "hint_matches": hint_hits}


# --------------------------------------------------------------------------- #
# Rendering the brief for the prompt
# --------------------------------------------------------------------------- #

def render_brief(brief: Dict[str, Any]) -> str:
    c = brief["constraints"]
    lines: List[str] = ["## Brief (prepared by the intake stage; the question itself follows at the end)"]
    lines.append(f"Task type(s): {', '.join(brief['task_types'])}. Specificity: {brief['specificity']}"
                 + (" (the user said how they want it: follow the constraints exactly)." if brief["specificity"] == "precise"
                    else " (the user left the how to you: choose, do it, and say in one line what you chose and why)."))
    cons = []
    if c["chart_types"]:
        cons.append("chart type(s): " + ", ".join(c["chart_types"]))
    if c["colors"]:
        cons.append("colours: " + ", ".join(c["colors"]) + (" as shades of one hue (use palette: '<colour>')" if c["shades"] else " (use colors/palette in the chart spec)"))
    if c.get("style"):
        cons.append("visual style: " + ", ".join(c["style"]) + ' (pass as "style": [...] in every chart spec; see the visual playbook)')
    if c["formats"]:
        cons.append("file formats: " + ", ".join(c["formats"]) + " (only these)")
    if c["top_n"]:
        cons.append(f"top {c['top_n']}")
    if c["sort"]:
        cons.append(f"sort {c['sort']}")
    if c["time_window"]:
        cons.append("window: " + ", ".join(c["time_window"]))
    if c["dates_mentioned"]:
        cons.append("dates mentioned: " + ", ".join(c["dates_mentioned"]))
    if c["columns_named"]:
        cons.append("columns named: " + ", ".join(c["columns_named"][:12]))
    if c["tables_named"]:
        cons.append("tables named: " + ", ".join(c["tables_named"]))
    if c["counts"]:
        cons.append("counts asked: " + ", ".join(f"{v} {k}" for k, v in c["counts"].items()))
    if c["no_files"]:
        cons.append("no files: everything in the chat")
    if c.get("no_questions"):
        cons.append("NO QUESTIONS: the user asked you not to ask anything — decide, proceed, and list your assumptions")
    if c.get("restyle"):
        r = c["restyle"]
        cons.append(f"DESIGN CHANGE to an existing {r['kind']} (" + ("specific: " if r["specific"] else "generic: ") + ", ".join(r["design_words"]) +
                    "): find it with list_charts / list_files / get_report, change only what was asked, re-render once, say what changed")
    lines.append("Explicit constraints: " + ("; ".join(cons) if cons else "none stated"))
    if brief.get("understanding"):
        from . import intent as _intent
        lines.append("")
        lines.append(_intent.render(brief["understanding"], bool(c.get("no_questions"))))
        lines.append("")
    req = brief.get("request") or {}
    if req.get("asks"):
        from .request import communication as _comm, curation as _cur, planning as _plan
        asks = req["asks"]
        edits = [a for a in asks if a.get("edit")]
        show_plan = bool(req.get("multi") or edits or req.get("questions") or any(a.get("missing_reference") for a in asks))
        lines.append("")
        if req.get("multi"):
            lines.append(f"THIS MESSAGE CARRIES {len(asks)} ASKS ({req.get('summary')}). The request understanding above describes the primary one; every ask below must be delivered (see the work plan, the engine briefs and the answer contract).")
        if show_plan:
            lines.append(_plan.render(req["work"], asks))
            for b in req.get("engine_briefs") or []:
                lines.append("")
                lines.append(b["text"])
        else:
            for b in req.get("engine_briefs") or []:
                if b.get("engine") in ("dashboard", "report", "visualize", "file"):
                    lines.append(b["text"])
                    break
        if req.get("questions"):
            if c.get("no_questions"):
                lines.append("Open references / subjects (NO QUESTIONS is set: take the recommended option and say so): " +
                             "; ".join(f"{q_['question']} -> {next((o['text'] for o in q_['options'] if o.get('recommended')), q_['options'][0]['text'])}" for q_ in req["questions"]))
            else:
                lines.append("Open references / subjects -- add these to the ONE ask_user round (recommended option marked; if the user does not answer, take it):")
                for q_ in req["questions"]:
                    lines.append(f"- {q_['question']} [{' | '.join(o['text'] + (' (recommended)' if o.get('recommended') else '') for o in q_['options'])}] -- {q_['why']}")
        con_text = _cur.render(req.get("contract") or {}, bool(req.get("multi")))
        if con_text:
            lines.append("")
            lines.append(con_text)
        lines.append("")
    if brief.get("answers"):
        lines.append("This message answers the clarification questions you asked in the previous turn. Original question: "
                     + (brief["answers"].get("origin_question") or "(see below)"))
        lines.append("Answers:")
        lines.append(brief["answers"]["text"])
        lines.append("Continue from where you stopped (the session is resumed; your earlier findings and datasets are still there); do not repeat discovery and do not re-ask.")
    if brief.get("discrepancies"):
        from . import clarify as _cl
        lines.append(_cl.render(brief["discrepancies"]))
    docs = brief.get("documents") or []
    if docs:
        lines.append(f"Documents attached to this question ({len(docs)}):")
        for d in docs:
            shown = d["file_name"].replace("__", "/") if d.get("from_archive") else d["file_name"]
            head = f"- doc_id {d['doc_id']}: {shown} [{d.get('kind', 'other')}, {d['size_bytes']:,} bytes" + (f", from archive {d['from_archive'].split(':')[0]}" if d.get("from_archive") else "") + "]"
            lines.append(head)
            if d.get("part_summary"):
                lines.append("    parts: " + "; ".join(d["part_summary"]))
            if d.get("ddl_tables"):
                lines.append("    DDL defines: " + "; ".join(f"{t['table']} ({t['columns']} cols, PK {', '.join(t['pk']) or '-'})" for t in d["ddl_tables"]))
            if d.get("sql_statements"):
                lines.append(f"    SQL statements: {d['sql_statements']} (document_sql lists them with the tables they touch)")
            if d.get("tables"):
                lines.append("    tables mentioned: " + ", ".join(d["tables"][:14]) + (" …" if len(d["tables"]) > 14 else ""))
            if d.get("change_ids"):
                lines.append("    change ids: " + ", ".join(d["change_ids"][:14]))
            if d.get("versions"):
                lines.append("    versions: " + ", ".join(d["versions"]))
            if d.get("kind") == "image":
                lines.append("    image: use view_image(doc_id) to look at it")
    subj = brief.get("subjects") or {}
    if subj.get("in_this_database") or subj.get("not_visible") or subj.get("hint_matches"):
        lines.append(f"Subject objects cross-checked against {brief['target']['env']}/{brief['target']['db']}:")
        for o in subj.get("in_this_database", [])[:15]:
            lines.append(f"- {o['name']}: exists" + (f", ~{o['rows']:,} rows" if o.get("rows") else "") + (f", {o['columns']} columns" if o.get("columns") else "")
                         + ("" if o.get("queryable") else " (outside the allowed schemas: not queryable here)"))
        shown_names = {o["name"] for o in subj.get("in_this_database", [])}
        merged: Dict[str, Dict[str, Any]] = {}
        for h in subj.get("hint_matches", []):
            if h["name"] in shown_names:
                continue
            m = merged.setdefault(h["name"], {**h, "notes": []})
            m["notes"].append(h.get("note") or f"matched the document name {h['from_hint']!r}")
        for h in list(merged.values())[:10]:
            lines.append(f"- {h['name']}: exists ({'; '.join(h['notes'][:3])})" + (f", ~{h['rows']:,} rows" if h.get("rows") else ""))
        if subj.get("not_visible"):
            lines.append("- not visible from this database account: " + ", ".join(subj["not_visible"][:20]) + (" …" if len(subj["not_visible"]) > 20 else "")
                         + " (upstream objects often live in another database or environment; say so rather than guessing)")
    if brief.get("etl_preview"):
        ep = brief["etl_preview"]
        lines.append(f"ETL plan pre-computed from the documents ({ep['steps']} steps, {ep['statements']} SQL statements, {ep['external']} external sources"
                     + (f", final table {', '.join(ep['final_tables'])}" if ep.get("final_tables") else "") + "):")
        for st in ep["order"]:
            lines.append("- " + st)
        lines.append("Call etl_plan for the details, etl_step(n) for each step's SQL, informatica_spec(step=0, save_as='<name>') and informatica_spec(step=n, save_as=...) for the deliverables.")
    lines.append("Method notes attached: " + ", ".join(brief.get("playbooks", [])))
    lines.append("")
    lines.append(playbooks.text_for(brief.get("playbooks", [])))
    return "\n".join(lines)


def to_json(brief: Dict[str, Any]) -> str:
    """JSON kept with the message (daa_messages.brief); trimmed in stages so it always stays valid JSON."""
    slim = {k: v for k, v in brief.items() if k not in ("question", "plan", "memory_block", "skill")}
    slim["question"] = str(brief.get("question") or "")[:300]
    if slim.get("request"):
        r = slim["request"]
        slim["request"] = {"summary": r.get("summary"), "multi": r.get("multi"), "questions": r.get("questions"), "unresolved": r.get("unresolved"), "ledger": r.get("ledger"),
                           "asks": [{k: v for k, v in a.items() if k not in ("evidence",)} | {"edit": ({"resolved": a["edit"]["resolved"], "confidence": a["edit"]["confidence"], "why": a["edit"]["why"]} if a.get("edit") else None)} for a in r.get("asks") or []],
                           "order": (r.get("work") or {}).get("order")}
    out = json.dumps(slim, default=str)
    if len(out) <= 20000:
        return out
    if slim.get("request"):
        slim["request"] = {"summary": slim["request"].get("summary"), "multi": slim["request"].get("multi"), "order": slim["request"].get("order"),
                           "asks": [{"n": a["n"], "kind": a["kind"], "text": a["text"][:140], "edit": a.get("edit")} for a in slim["request"]["asks"]]}
        out = json.dumps(slim, default=str)
        if len(out) <= 20000:
            return out
    u = dict(slim.get("understanding") or {})
    if u:
        u["deliverables"] = [{"n": d.get("n"), "what": d.get("what")} for d in u.get("deliverables") or []]
        u.pop("done_when", None)
        slim["understanding"] = u
    slim["documents"] = [{k: v for k, v in d.items() if k in ("doc_id", "file_name", "kind", "tables", "change_ids")} for d in slim.get("documents") or []]
    slim.pop("etl_preview", None)
    out = json.dumps(slim, default=str)
    if len(out) <= 20000:
        return out
    slim = {k: slim[k] for k in ("task_types", "specificity", "constraints", "understanding", "question", "discrepancies") if k in slim}
    return json.dumps(slim, default=str)[:20000]
