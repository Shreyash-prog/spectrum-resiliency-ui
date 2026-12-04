"""Lineage questions answered from the attached workbook, as a table, with workbook / sheet / row and the SQL cell cited. No document is built.

One path for both engines: the router calls `try_answer()` before the question reaches the Data Analysis Agent engine or Spectrum's agent, and the
parse is `app.services.workbook_lineage` (the same module the S2TM screen uses), so there is one parser and one set of rules.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterator, List, Optional, Tuple

from ..services import req_doc, workbook_lineage as wl

_CACHE: Dict[Tuple[str, float], List[Dict[str, Any]]] = {}
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_$#]{2,}")
_STOP = {"which", "what", "where", "does", "from", "this", "that", "the", "and", "for", "column", "table", "mapping", "lineage", "source", "target", "populated", "first",
         "updated", "loaded", "derived", "comes", "come", "data", "flow", "sheet", "workbook", "sql", "how", "show", "tell", "about", "with", "into", "upstream", "downstream"}


def rows_from_file(path: str, name: str) -> List[Dict[str, Any]]:
    """Mapping rows of one workbook / document, each row's `where` prefixed with the file name. Parsed once per file version."""
    key = (path, os.path.getmtime(path))
    if key not in _CACHE:
        with open(path, "rb") as f:
            rows = req_doc.mappings(req_doc.extract(name, f.read()))
        for r in rows:
            r["where"] = f"{name} · {r.get('where', '')}"
            r["workbook"] = name
        _CACHE.clear() if len(_CACHE) > 20 else None
        _CACHE[key] = rows
    return [dict(r) for r in _CACHE[key]]


def _terms(question: str) -> List[str]:
    return [w.upper() for w in _WORD.findall(question or "") if w.lower() not in _STOP]


def match(question: str, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Rows whose target column / table or source column / table is named in the question (a column name wins over a table name)."""
    terms = _terms(question)
    if not terms:
        return []
    cols = [r for r in rows if r.get("target_column", "") in terms or r.get("source_column", "") in terms]
    if cols:
        # narrow by a table named alongside the column
        tabs = [r for r in cols if r.get("target_table", "") in terms or r.get("source_table", "") in terms]
        return tabs or cols
    return [r for r in rows if r.get("target_table", "") in terms or r.get("source_table", "") in terms]


def _cell(s: Any) -> str:
    return str(s or "").replace("|", "\\|").replace("\n", " ")[:160]


def answer(question: str, rows: List[Dict[str, Any]]) -> Optional[str]:
    """The markdown answer, or None when the workbook has nothing on what was asked."""
    hits = match(question, rows)
    if not hits:
        return None
    cells = {c["id"]: c for c in wl.sql_cells(hits)}
    lines = ["| Target | Populated from | Logic | Where in the workbook |", "|---|---|---|---|"]
    for r in hits[:40]:
        tgt = ".".join(x for x in (r.get("target_schema"), r.get("target_table"), r.get("target_column")) if x)
        src = ".".join(x for x in (r.get("source_schema"), r.get("source_table"), r.get("source_column")) if x) or "no source in the workbook"
        logic = f"`{_cell(r['logic_sql'])}`" if r.get("logic_sql") else _cell(r.get("transformation")) or "direct move"
        lines.append(f"| {_cell(tgt)} | {_cell(src)} | {logic} | {_cell(r.get('where'))} |")
    out = [f"The workbook maps this in {len(hits)} row{'s' if len(hits) != 1 else ''}, as written in the document. {{inferred}}", "", *lines]
    if len(hits) > 40:
        out.append(f"\n{len(hits) - 40} more rows match; ask about one table to narrow it.")
    sql = [c for c in cells.values() if c["parsed"] and c["tables"]]
    if sql:
        out += ["", "SQL cells read these tables: " + "; ".join(f"{', '.join(c['tables'])} ({c['target']}, {next(r['where'] for r in hits if r['id'] == c['id'])})" for c in sql[:6]) + "."]
    chain = wl.upstream(rows, ".".join(x for x in (hits[0].get("target_table"), hits[0].get("target_column")) if x), depth=4) if hits[0].get("target_column") else []
    deeper = [e for e in chain if e["id"] not in {h["id"] for h in hits}]
    if deeper:
        out += ["", "Further upstream: " + "; ".join(f"{e['from']} → {e['to']} ({e['sheet']} row {e['row']})" for e in deeper[:5]) + "."]
    out += ["", "Taken from the workbook as written; not checked against the database. {inferred}"]
    return "\n".join(out)


def try_answer(question: str, ctx: Dict[str, Any], route: Dict[str, Any]) -> Optional[Iterator[Dict[str, Any]]]:
    """Events for a lineage question that an attached workbook can answer, else None (the engine answers as before)."""
    if route.get("intent") != "lineage":
        return None
    rows = ctx.get("workbook_rows")
    if rows is None:
        rows = []
        try:
            from daa import documents
            from ..daa_bridge import runtime
            runtime.install()
            uid = runtime.provision_user(ctx["actor"], "", "")
            for a in ctx.get("attachments") or []:
                d = documents.get_doc(int(a["doc_id"]), uid)
                if d and a.get("readable") and os.path.exists(str(d["storage_path"])):
                    rows += rows_from_file(str(d["storage_path"]), a["name"])
        except Exception:                                                 # noqa: BLE001 - no workbook readable: the engine answers
            return None
    text = answer(ctx.get("_question") or "", rows) if rows else None
    if not text:
        return None
    return iter([{"type": "route", "intent": "lineage", "build_document": False}, {"type": "text", "delta": text}])
