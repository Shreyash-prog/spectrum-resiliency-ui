"""
The communicator between the planned document and the renderers.

prepare() walks the document and says, before anything is rendered: what is missing (empty sections, a section
whose brief is not fulfilled), what cannot be resolved (a dataset that is gone, a chart spec that does not validate,
an image source that does not load, a brand asset that failed), what each requested format will NOT show
(capability matrix: Markdown has no watermark, Excel has no cover picture ...), whether the structure still matches
the template it was planned from, plus the quality gates (captions, citations, narrative). Errors block the build;
warnings go to the user as notes; infos are for Claude's description of the result.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List

from .. import datasets, filegen, report
from ..render import theme as _theme

FORMAT_NOTES = {
    "pdf": "fixed layout: cover, contents, page numbers, landscape pages for wide tables, watermark / header / footer / heading pictures",
    "docx": "editable Word: same layout as the PDF (headings, tables, pictures, header/footer, watermark); contents field updates on open",
    "html": "one interactive file: live charts, sortable/filterable tables, sticky contents; header / footer / cover pictures and watermark as page furniture",
    "md": "plain Markdown: headings, pipe tables, chart data as tables, mermaid fences; no pictures in the page furniture",
    "xlsx": "one sheet per table with native charts and a Queries sheet; narrative is not exported",
}


def prepare(user_id: int, conversation_id: int, rep: Dict[str, Any], formats: List[str]) -> Dict[str, Any]:
    issues: List[Dict[str, str]] = []
    stats = {"sections": len(rep["sections"]), "written": 0, "empty": 0, "tables": 0, "charts": 0, "images": 0, "kpis": 0, "diagrams": 0, "code": 0, "words": 0}

    def add(level: str, where: str, text: str, fix: str = "") -> None:
        issues.append({"level": level, "where": where, "text": text, "fix": fix})

    if not rep["sections"]:
        add("error", "document", "no sections", "plan_document with sections")
    for sec in rep["sections"]:
        blocks = sec.get("blocks") or []
        if not blocks:
            stats["empty"] += 1
            add("warning" if len(rep["sections"]) > 1 else "error", f"section {sec['id']} \"{sec['title']}\"", "empty (it is dropped from the output)" + (f"; brief: {sec['brief'][:120]}" if sec.get("brief") else ""),
                "write_section / add_table / add_chart, or remove_section")
            continue
        if any(b["type"] == "markdown" for b in blocks):
            stats["written"] += 1
        elif sec.get("brief"):
            add("warning", f"section {sec['id']} \"{sec['title']}\"", "has tables/charts but no narrative; the brief asked for text", "write_section with the finding, the number and what it means")
        for b in blocks:
            t = b["type"]
            if t == "markdown":
                stats["words"] += len(str(b.get("text") or "").split())
            elif t == "table":
                stats["tables"] += 1
                if b.get("dataset") and not datasets.get_meta(user_id, conversation_id, b["dataset"]):
                    add("error", f"block {b.get('id')} in {sec['id']}", f"dataset {b['dataset']} no longer exists", "extract it again or remove_block")
            elif t == "chart":
                stats["charts"] += 1
                try:
                    filegen.validate_chart(b.get("spec") or {})
                except Exception as exc:  # noqa: BLE001
                    add("error", f"block {b.get('id')} in {sec['id']}", f"chart spec invalid: {str(exc)[:160]}", "update_block with a corrected spec")
                if b.get("dataset") and not datasets.get_meta(user_id, conversation_id, b["dataset"]):
                    add("error", f"block {b.get('id')} in {sec['id']}", f"dataset {b['dataset']} no longer exists", "extract it again or remove_block")
            elif t == "image":
                stats["images"] += 1
                src = b.get("source") or (f"file:{b.get('file_id')}" if b.get("file_id") else "")
                try:
                    from .. import images as _images
                    _images.load_source(user_id, conversation_id, src)
                except Exception as exc:  # noqa: BLE001
                    add("error", f"block {b.get('id')} in {sec['id']}", f"image {src}: {str(exc)[:120]}", "check list_files / list_documents, or remove_block")
            elif t == "kpis":
                stats["kpis"] += 1
            elif t == "diagram":
                stats["diagrams"] += 1
            elif t == "code":
                stats["code"] += 1
    # theme / brand assets
    th = rep.get("theme")
    assets_ok: Dict[str, bool] = {}
    palette = None
    if th:
        try:
            resolved = _theme.resolve_assets(user_id, conversation_id, th)
            for msg in resolved["issues"]:
                add("warning", "theme", msg, "image_info the source; set the asset again or remove it")
            assets_ok = {k: True for k in resolved["assets"]}
            palette = resolved.get("palette")
        except Exception as exc:  # noqa: BLE001
            add("warning", "theme", f"brand assets could not be resolved: {str(exc)[:120]}")
    # capability matrix
    capabilities: Dict[str, Dict[str, Any]] = {}
    for fmt in formats:
        notes = _theme.capabilities(fmt, th) if th else []
        capabilities[fmt] = {"shows": FORMAT_NOTES.get(fmt, ""), "not_shown": notes}
        for n in notes:
            add("info", f"format {fmt}", n)
        if fmt == "xlsx" and stats["tables"] == 0 and stats["charts"] == 0:
            add("warning", "format xlsx", "no tables or charts: the Excel file would only hold the Queries sheet", "add_table from the datasets or drop xlsx")
        if fmt == "md" and stats["images"]:
            add("info", "format md", "images are written as a placeholder line in Markdown")
    # structure adherence
    st = rep.get("structure") or {}
    if st.get("sections"):
        have = [s["title"].strip().lower() for s in rep["sections"]]
        want = [str(t).strip().lower() for t in st["sections"]]
        missing = [t for t in want if t not in have]
        extra = [t for t in have if t not in want]
        if missing:
            add("warning", "structure", f"sections from the template missing: {', '.join(missing[:6])}", "add_section / rename_section, or apply_structure again")
        if extra:
            add("info", "structure", f"sections not in the template: {', '.join(extra[:6])}")
        if [t for t in have if t in want] != [t for t in want if t in have]:
            add("warning", "structure", "sections are not in the template's order", "move_section")
    # quality gates (the report's own)
    for w in report.gates(user_id, conversation_id, rep):
        if not w.startswith("Empty sections"):
            add("warning", "quality", w)
    if stats["words"] and stats["words"] < 120 and (rep.get("depth") or "standard") != "short":
        add("warning", "quality", f"only {stats['words']} words of narrative for a {rep.get('depth') or 'standard'} document", "write each section out: finding, number, comparison, meaning")
    ok = not any(i["level"] == "error" for i in issues)
    return {"ok": ok, "issues": issues, "stats": stats, "formats": formats, "capabilities": capabilities, "assets": assets_ok, "palette": palette}


def record(user_id: int, conversation_id: int, rep: Dict[str, Any], manifest: Dict[str, Any]) -> None:
    rep.setdefault("handoffs", []).append({"version": rep.get("version"), "at": time.time(), "ok": manifest["ok"], "formats": manifest["formats"], "stats": manifest["stats"],
                                           "issues": [f"[{i['level']}] {i['where']}: {i['text']}" for i in manifest["issues"] if i["level"] != "info"][:20]})
    rep["handoffs"] = rep["handoffs"][-12:]
    report.save(user_id, conversation_id, rep)


def issues_text(manifest: Dict[str, Any], levels=("error", "warning")) -> str:
    items = [i for i in manifest["issues"] if i["level"] in levels]
    if not items:
        return "no issues"
    return "; ".join(f"[{i['level']}] {i['where']}: {i['text']}" + (f" -> {i['fix']}" if i.get("fix") else "") for i in items)
