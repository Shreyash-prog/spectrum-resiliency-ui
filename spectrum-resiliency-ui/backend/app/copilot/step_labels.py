"""Readable one-line labels for the steps an agent run shows ("How was this determined?").

A tool call's raw arguments are never a label: a JSON patch, a block of HTML or a chunk of code is not something a person can read.
`label(tool, args)` turns the call into a short sentence from a table of known tools, and falls back to the tool's name plus, at most,
one short plain value (a title, a name, a format). Nothing in a label is JSON, markup or code, and a label is at most ~100 characters.
`technical(tool, args)` is the raw call, escaped and capped at 2 KB, for a collapsed "Technical details" line only.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List

MAX_LABEL = 100
MAX_TECH = 2048

_TAG = re.compile(r"<[^>]*>")
_WS = re.compile(r"\s+")
_OPS = {
    "set_theme": "theme", "update_block": "a block", "update_section": "a section", "rename_section": "a section title", "remove_block": "removed a block",
    "add_section": "added a section", "add_block": "added a block", "reorder": "section order", "set_title": "the title", "set_font": "fonts", "set_colors": "colours",
    "replace_text": "wording", "add_table": "added a table", "add_chart": "added a chart", "style_chart": "chart styling", "restyle_block": "styling",
}


def clean(v: Any, n: int = MAX_LABEL) -> str:
    """One plain line: tags stripped, whitespace collapsed, capped with an ellipsis. Anything that looks like JSON or code collapses to ''."""
    s = _WS.sub(" ", _TAG.sub(" ", str(v if v is not None else ""))).strip()
    if not s or s[0] in "[{" or re.search(r"<!doctype|<html|function\s*\(|=>\s*\{|\bimport\s+\w+\s+from\b", s, re.I):
        return ""
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _title(a: Dict[str, Any], *keys: str) -> str:
    for k in keys:
        t = clean(a.get(k), 70)
        if t:
            return t
    return ""


def _ops(v: Any) -> List[str]:
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return []
    out: List[str] = []
    for o in v if isinstance(v, list) else []:
        name = str((o or {}).get("op") or "") if isinstance(o, dict) else ""
        w = _OPS.get(name) or name.replace("_", " ")
        if w and w not in out:
            out.append(w)
    return out


def _update_document(a: Dict[str, Any]) -> str:
    ops = _ops(a.get("ops") or a.get("operations") or a.get("changes") or a.get("edits"))
    return "Updated the report" + (": " + ", ".join(ops[:4]) if ops else "")


def _fmt(a: Dict[str, Any]) -> str:
    f = clean(a.get("format") or a.get("fmt"), 12).upper()
    return f" ({f})" if f else ""


_TABLE: Dict[str, Callable[[Dict[str, Any]], str]] = {
    "update_document": _update_document,
    "build_document": lambda a: "Built the report" + _fmt(a) + (": " + _title(a, "title", "name", "filename") if _title(a, "title", "name", "filename") else ""),
    "build_report": lambda a: "Built the report" + _fmt(a) + (": " + _title(a, "title", "name", "filename") if _title(a, "title", "name", "filename") else ""),
    "plan_document": lambda a: "Planned the report" + (": " + _title(a, "title", "name") if _title(a, "title", "name") else ""),
    "plan_report": lambda a: "Planned the report" + (": " + _title(a, "title", "name") if _title(a, "title", "name") else ""),
    "propose_document": lambda a: "Proposed the report outline",
    "get_document": lambda a: "Read the report back",
    "get_report": lambda a: "Read the report back",
    "create_file": lambda a: "Created file" + (" " + _title(a, "filename", "name", "path") if _title(a, "filename", "name", "path") else "") + (_fmt(a) if not _title(a, "filename", "name", "path") else ""),
    "file_info": lambda a: "Read back " + (_title(a, "file", "name") or "a file") + " to check what it contains",
    "render_chart": lambda a: "Drew chart" + (": " + _title(a, "title", "name") if _title(a, "title", "name") else ""),
    "add_chart": lambda a: "Added a chart" + (": " + _title(a, "title", "name") if _title(a, "title", "name") else ""),
    "add_table": lambda a: "Added a table" + (": " + _title(a, "title", "name", "caption") if _title(a, "title", "name", "caption") else ""),
    "add_diagram": lambda a: "Added a diagram" + (": " + _title(a, "title", "name") if _title(a, "title", "name") else ""),
    "add_image": lambda a: "Added an image",
    "add_code": lambda a: "Added a code block",
    "add_kpis": lambda a: "Added key figures",
    "write_section": lambda a: "Wrote a section" + (": " + _title(a, "title", "heading", "name") if _title(a, "title", "heading", "name") else ""),
    "add_section": lambda a: "Added a section" + (": " + _title(a, "title", "heading", "name") if _title(a, "title", "heading", "name") else ""),
    "set_report_theme": lambda a: "Set the report theme",
    "restyle_block": lambda a: "Changed a block's styling",
    "remove_block": lambda a: "Removed a block",
    "cite": lambda a: "Added a citation",
    "build_visual": lambda a: "Built a visual" + (": " + _title(a, "title", "name") if _title(a, "title", "name") else ""),
    "update_visual": lambda a: "Updated a visual",
    "create_image": lambda a: "Created an image",
    "propose_dashboard": lambda a: "Proposed a dashboard",
    "plan_dashboard": lambda a: "Planned a dashboard",
    "build_dashboard": lambda a: "Built the dashboard" + (": " + _title(a, "title", "name") if _title(a, "title", "name") else ""),
    "update_dashboard": lambda a: "Updated the dashboard",
    "describe_table": lambda a: "Looked at the columns of " + (_title(a, "table", "name") or "a table"),
    "find_tables": lambda a: "Searched the catalog" + (" for " + _title(a, "query", "search", "keywords") if _title(a, "query", "search", "keywords") else ""),
    "profile_table": lambda a: "Profiled " + (_title(a, "table", "name") or "a table"),
    "sample_values": lambda a: "Looked at sample values" + (" of " + _title(a, "column", "table") if _title(a, "column", "table") else ""),
    "validate_sql": lambda a: "Checked the SQL",
    "extract": lambda a: "Saved a dataset" + (": " + _title(a, "name") if _title(a, "name") else ""),
    "analyze": lambda a: "Analysed a dataset" + (": " + _title(a, "purpose", "name") if _title(a, "purpose", "name") else ""),
    "search_documents": lambda a: "Searched the documents" + (" for " + _title(a, "query") if _title(a, "query") else ""),
    "read_document": lambda a: "Read a document",
    "read_part": lambda a: "Read part of a document",
    "document_outline": lambda a: "Read a document's outline",
    "list_skills": lambda a: "Looked up the available skills",
    "ask_user": lambda a: "Asked you a question",
    "load_skill": lambda a: "Loaded the skill " + (_title(a, "name") or ""),
    "convert_sql": lambda a: "Converted SQL" + (" to " + _title(a, "target", "to") if _title(a, "target", "to") else ""),
    "deliver_project": lambda a: "Packaged the generated project",
    "export_model": lambda a: "Exported the model" + (" as " + _title(a, "format") if _title(a, "format") else ""),
    "update_requirement_document": lambda a: "Updated a copy of the requirement document",
    "etl_lineage": lambda a: "Traced ETL lineage" + (" of " + _title(a, "table") if _title(a, "table") else "") + (" (" + clean(a.get("direction"), 12) + ")" if clean(a.get("direction"), 12) in ("upstream", "downstream") else ""),
    "lineage_view": lambda a: "Built the interactive lineage view" + (" of " + _title(a, "table") if _title(a, "table") else ""),
    "etl_column_lineage": lambda a: "Traced column lineage of " + (_title(a, "table") or "the table") + ("." + _title(a, "column") if _title(a, "column") else ""),
    "etl_rca_pack": lambda a: "Read the upstream path, load logic and run log of " + (_title(a, "table") or "the table") + " for the root-cause analysis",
    "etl_load_logic": lambda a: "Read the load logic of " + (_title(a, "table") or "the table") + " from the ETL repository",
    "etl_run_stats": lambda a: "Read the run log of " + (_title(a, "table") or "the table") + " in the ETL repository",
    "find_data": lambda a: "Searched the catalog by meaning" + (" for " + _title(a, "words") if _title(a, "words") else ""),
    "etl_readers": lambda a: "Looked up what reads " + (_title(a, "table") or "the table") + " in the ETL repository",
    "etl_writers": lambda a: "Looked up what loads " + (_title(a, "table") or "the table") + " in the ETL repository",
    "etl_workflow": lambda a: "Read the sources and targets of workflow " + (_title(a, "workflow") or ""),
    "lineage_notes": lambda a: {"add": "Saved a lineage note", "remove": "Removed a lineage note", "delete": "Removed a lineage note"}.get(str(a.get("action") or "list").lower(), "Read your saved lineage notes"),
    "jira_search": lambda a: "Searched Jira",
    "jira_issue": lambda a: "Read a Jira issue" + (" " + _title(a, "key") if _title(a, "key") else ""),
}


def label(tool: str, args: Any) -> str:
    a = args if isinstance(args, dict) else {}
    if tool == "run_query":
        return clean(a.get("purpose"), MAX_LABEL) or clean(a.get("sql"), MAX_LABEL) or "Ran a query"
    fn = _TABLE.get(tool)
    if fn:
        try:
            t = clean(fn(a).strip(), MAX_LABEL)
            if t:
                return t
        except Exception:                                              # noqa: BLE001
            pass
    nice = (tool or "step").replace("_", " ").strip()
    nice = nice[:1].upper() + nice[1:]
    extra = ""
    for k in ("title", "name", "purpose", "filename", "format"):
        extra = clean(a.get(k), 50)
        if extra:
            break
    return clean(nice + (": " + extra if extra else ""), MAX_LABEL) or "Step"


def technical(tool: str, args: Any) -> str:
    """The raw call for a collapsed details line: text only (escaped when shown), never more than 2 KB."""
    try:
        raw = json.dumps(args, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        raw = str(args)
    raw = f"{tool}({raw})"
    return raw if len(raw) <= MAX_TECH else raw[: MAX_TECH - 1] + "…"
