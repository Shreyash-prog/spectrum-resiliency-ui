"""
build_report orchestration: quality gates -> appendix of queries -> render each requested format -> daa_files rows.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any, Dict, List

from .. import datasets, db, filegen, queries, report, report_diff
from ..config import get_config
from . import common, docx_out, gate, html_report, markdown_out, typst_pdf, xlsx_native

log = logging.getLogger("daa.render.build")


def appendix(user_id: int, conversation_id: int, rep: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every Oracle query cited (dataset lineage + manual cites), then the DuckDB analysis steps used."""
    out: List[Dict[str, Any]] = []
    for qid in report.all_query_ids(rep):
        q = queries.load_result(user_id, conversation_id, qid)
        if q:
            out.append({"query_id": qid, "purpose": q.get("purpose", ""), "sql": q.get("sql", ""), "env": q.get("env", ""), "db": q.get("db", ""),
                        "row_count": q.get("row_count"), "elapsed_ms": q.get("elapsed_ms"), "executed_at": ""})
            continue
        row = None
        try:
            with db.app_conn() as conn:
                row = db.fetch_one(conn, "SELECT query_id, purpose, sql_text, env_code, db_code, row_count, elapsed_ms, executed_at "
                                         "FROM daa_query_log WHERE query_id = :q AND user_id = :u", {"q": qid, "u": user_id})
        except Exception as exc:  # noqa: BLE001
            log.warning("appendix lookup failed for %s: %s", qid, exc)
        if row:
            out.append({"query_id": qid, "purpose": row.get("purpose") or "", "sql": row.get("sql_text") or "", "env": row.get("env_code") or "",
                        "db": row.get("db_code") or "", "row_count": row.get("row_count"), "elapsed_ms": row.get("elapsed_ms"),
                        "executed_at": str(row.get("executed_at") or "")[:19]})
        else:
            out.append({"query_id": qid, "purpose": "(not found)", "sql": "-- query not found in this conversation", "env": "", "db": "",
                        "row_count": None, "elapsed_ms": None, "executed_at": ""})
    # local analysis steps (DuckDB) behind datasets used in the report
    seen: set = set()
    for sec in rep["sections"]:
        for b in sec["blocks"]:
            name = b.get("dataset")
            if not name:
                continue
            for ds in _analysis_chain(user_id, conversation_id, name, seen):
                out.append({"query_id": f"local:{ds['name']}", "purpose": f"Local analysis -> dataset {ds['name']}" + (f": {ds.get('purpose')}" if ds.get("purpose") else ""),
                            "sql": ds.get("sql", ""), "env": "LOCAL", "db": "DUCKDB", "row_count": ds.get("row_count"), "elapsed_ms": ds.get("elapsed_ms"), "executed_at": ""})
    return out


def _analysis_chain(user_id: int, conversation_id: int, name: str, seen: set) -> List[Dict[str, Any]]:
    meta = datasets.get_meta(user_id, conversation_id, name)
    if not meta or name in seen:
        return []
    seen.add(name)
    out: List[Dict[str, Any]] = []
    for inp in meta.get("inputs") or []:
        out += _analysis_chain(user_id, conversation_id, inp, seen)
    if meta.get("kind") == "analyze":
        out.append(meta)
    return out


def _safe_base(name: str, title: str) -> str:
    base = re.sub(r"\.(pdf|xlsx|html|md|docx)$", "", (name or "").strip(), flags=re.I) or re.sub(r"[^\w-]+", "_", title).strip("_") or "report"
    return re.sub(r"[^\w.-]+", "_", base)[:80]


def build(user_id: int, conversation_id: int, env: str, dbn: str, report_id: int, formats: Any, file_name: str = "") -> Dict[str, Any]:
    s = get_config().settings
    rep = report.load(user_id, conversation_id, report_id)
    fmts = _formats(formats)
    warnings = report.gates(user_id, conversation_id, rep)
    _prepare_charts(user_id, conversation_id, rep)
    app = appendix(user_id, conversation_id, rep)
    blocked = gate.check(rep, app, queries_ran=bool(report.all_query_ids(rep)), draw_diagram=common.diagram_png)
    if blocked:                                                          # nothing ships with a broken picture or raw markup in it
        return {"ok": False, "report_id": report_id, "title": rep["title"], "files": [], "warnings": warnings, "errors": blocked, "queries_in_appendix": len(app),
                "message": "The report was not built: " + " ".join(blocked)}
    snap = report_diff.snapshot(rep)
    prev = rep.get("snapshot")
    if prev:                                                             # a rebuilt report opens with what changed since the last version
        changes = report_diff.diff(prev, snap)
        rep = {**rep, "sections": [{"id": 0, "title": "What changed", "blocks": [report_diff.what_changed_block(changes)]}, *rep["sections"]]}
    base = _safe_base(file_name, rep["title"])
    files: List[Dict[str, Any]] = []
    errors: List[str] = []
    deadline = time.monotonic() + s.render_timeout_sec
    for fmt in fmts:
        if time.monotonic() > deadline:
            errors.append(f"{fmt}: skipped, build time limit reached"); continue
        try:
            data = _render(fmt, user_id, conversation_id, rep, app, s.render_timeout_sec)
            info = filegen.store_file(user_id, conversation_id, env, dbn, fmt, f"{base}.{fmt}", data)
            files.append(info)
        except Exception as exc:  # noqa: BLE001
            log.exception("build_report %s failed", fmt)
            errors.append(f"{fmt}: {type(exc).__name__}: {str(exc)[:200]}")
    if files:
        rep = {**rep, "sections": [x for x in rep["sections"] if x.get("id") != 0], "snapshot": snap}      # the next build compares with this one
        report.record_build(user_id, conversation_id, rep, files, warnings)
    return {"ok": bool(files), "report_id": report_id, "title": rep["title"], "files": files, "warnings": warnings, "errors": errors,
            "queries_in_appendix": len(app),
            "message": ("Files are ready and appear in the answer with download buttons; mention them by name. " if files else "No file could be built. ")
                       + ("Address the warnings and build again if they matter. " if warnings else "")}


def _prepare_charts(user_id: int, conversation_id: int, rep: Dict[str, Any]) -> None:
    """Theme chart style words and image overlays (doc:N / file:N -> data_url) applied to every chart block."""
    th = rep.get("theme") or {}
    style = th.get("chart_style") or []
    specs = [b["spec"] for sec in rep["sections"] for b in sec["blocks"] if b["type"] == "chart" and isinstance(b.get("spec"), dict)]
    for sp in specs:
        if style:
            sp["style"] = sorted(set((sp.get("style") or []) + list(style)))
    filegen.resolve_chart_images(user_id, conversation_id, specs)


def _formats(formats: Any) -> List[str]:
    if isinstance(formats, str):
        raw = re.split(r"[,\s]+", formats.strip().strip("[]").replace('"', "").replace("'", ""))
    else:
        raw = list(formats or [])
    out = []
    for f in raw:
        f = str(f).lower().strip(". ")
        f = {"doc": "docx", "word": "docx", "excel": "xlsx", "markdown": "md", "htm": "html"}.get(f, f)
        if f in report.FORMATS and f not in out:
            out.append(f)
    return out or ["pdf"]


def _render(fmt: str, user_id: int, conversation_id: int, rep: Dict[str, Any], app: List[Dict[str, Any]], timeout: int) -> bytes:
    result: Dict[str, Any] = {}

    def run() -> None:
        try:
            if fmt == "pdf":
                result["data"] = typst_pdf.render_report_pdf(user_id, conversation_id, rep, app)
            elif fmt == "xlsx":
                rep_x = rep
                if (rep.get("theme") or {}).get("palette_from"):
                    from . import theme as _theme
                    rep_x = dict(rep); rep_x["theme"] = _theme.resolve_assets(user_id, conversation_id, rep["theme"])["theme"]
                result["data"] = xlsx_native.render_report_xlsx(user_id, conversation_id, rep_x, app)
            elif fmt == "html":
                result["data"] = html_report.render_report_html(user_id, conversation_id, rep, app)
            elif fmt == "md":
                result["data"] = markdown_out.render_report_md(user_id, conversation_id, rep, app)
            elif fmt == "docx":
                result["data"] = docx_out.render_report_docx(user_id, conversation_id, rep, app)
        except Exception as exc:  # noqa: BLE001
            result["error"] = exc
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise TimeoutError(f"rendering {fmt} took longer than {timeout}s")
    if "error" in result:
        raise result["error"]
    return result["data"]
