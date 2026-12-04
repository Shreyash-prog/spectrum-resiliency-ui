"""
The frontend engine for documents: renders the requested formats through the renderers (render/build.py: Typst
PDF, python-docx, HTML, Markdown, XlsxWriter -- all theme-aware, brand assets included) after the communicator's
check, then opens every file that came out and reports what is in it (pages, headings, tables, pictures, header /
footer / watermark present) so the answer describes the document as it is, not as it was planned.
"""
from __future__ import annotations

import io
import logging
import re
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import filegen, report
from ..render import build as _build
from . import handoff, spec as dspec

log = logging.getLogger("daa.docs.frontend")


def build(user_id: int, conversation_id: int, env: str, dbn: str, report_id: int, formats: Any = "", file_name: str = "") -> Dict[str, Any]:
    rep = report.load(user_id, conversation_id, report_id)
    fmts = dspec._formats(formats) or list(rep.get("formats") or []) or ["pdf"]
    man = handoff.prepare(user_id, conversation_id, rep, fmts)
    handoff.record(user_id, conversation_id, rep, man)
    if not man["ok"]:
        return {"ok": False, "error": "handoff has errors; fix them first: " + handoff.issues_text(man, ("error",))[:900], "issues": man["issues"], "stats": man["stats"]}
    res = _build.build(user_id, conversation_id, env, dbn, report_id, fmts, file_name or rep.get("file_name") or "")
    rep = report.load(user_id, conversation_id, report_id)                       # record_build saved it
    qa = [check_file(f, rep, user_id) for f in res.get("files") or []]
    warnings = list(res.get("warnings") or []) + [f"{i['where']}: {i['text']}" for i in man["issues"] if i["level"] == "warning"]
    for q in qa:
        warnings += [f"{q['kind']}: {w}" for w in q.get("warnings") or []]
    if rep.get("builds"):
        rep["builds"][-1]["qa"] = qa
        rep["builds"][-1]["version"] = rep.get("version")
        report.save(user_id, conversation_id, rep)
    document = {"report_id": report_id, "version": rep.get("version"), "title": rep["title"], "kind": rep.get("kind"), "formats": [f["kind"] for f in res.get("files") or []],
                "files": res.get("files") or [], "sections": [s["title"] for s in rep["sections"] if s.get("blocks")], "stats": man["stats"]}
    infos = [i["text"] for i in man["issues"] if i["level"] == "info"]
    return {"ok": bool(res.get("files")), "files": res.get("files") or [], "errors": res.get("errors") or [], "warnings": warnings, "notes": infos, "qa": qa,
            "document": document, "capabilities": man["capabilities"], "palette": man.get("palette"),
            "message": (f"Document '{rep['title']}' v{rep.get('version')} built as " + ", ".join(f["file_name"] for f in res.get("files") or []) +
                        ". Describe what is inside from the QA summary (pages, sections, tables, charts, pictures), list the notes, and invite changes "
                        "('rename section 2', 'move the method after the findings', 'add the logo to the footer', 'use the colours of the image', 'go back to version 2').")
                       if res.get("files") else "No file could be built: " + "; ".join(res.get("errors") or [])}


# --------------------------------------------------------------------------- #
# QA of the produced files
# --------------------------------------------------------------------------- #

def _bytes(info: Dict[str, Any], user_id: int) -> Optional[bytes]:
    try:
        f = filegen.get_file(int(info["file_id"]), user_id)
        return Path(str(f["storage_path"])).read_bytes() if f else None
    except Exception as exc:  # noqa: BLE001
        log.info("qa: file %s not readable: %s", info.get("file_id"), exc)
        return None


def check_file(info: Dict[str, Any], rep: Dict[str, Any], user_id: int) -> Dict[str, Any]:
    kind = info.get("kind")
    out: Dict[str, Any] = {"file_id": info.get("file_id"), "file_name": info.get("file_name"), "kind": kind, "size_bytes": info.get("size_bytes"), "warnings": []}
    data = _bytes(info, user_id)
    if data is None:
        out["warnings"].append("file could not be re-opened for checking")
        return out
    titles = [s["title"] for s in rep["sections"] if s.get("blocks")]
    th = rep.get("theme") or {}
    try:
        if kind == "pdf":
            out.update(_check_pdf(data, titles))
        elif kind == "docx":
            out.update(_check_docx(data, titles, th))
        elif kind == "html":
            out.update(_check_html(data, titles, th))
        elif kind == "md":
            out.update(_check_md(data, titles))
        elif kind == "xlsx":
            out.update(_check_xlsx(data))
    except Exception as exc:  # noqa: BLE001
        out["warnings"].append(f"check failed: {type(exc).__name__}: {str(exc)[:120]}")
    return out


def _check_pdf(data: bytes, titles: List[str]) -> Dict[str, Any]:
    res: Dict[str, Any] = {"warnings": []}
    text = ""
    try:
        from pypdf import PdfReader
        rd = PdfReader(io.BytesIO(data))
        res["pages"] = len(rd.pages)
        text = "\n".join((pg.extract_text() or "") for pg in rd.pages[:60])
        res["images"] = sum(len(pg.images) for pg in rd.pages[:60])
    except Exception:  # noqa: BLE001
        res["pages"] = len(re.findall(rb"/Type\s*/Page[^s]", data))
    if text:
        low = re.sub(r"\s+", " ", text.lower())
        missing = [t for t in titles if re.sub(r"\s+", " ", t.lower())[:40] not in low]
        if missing:
            res["warnings"].append("section titles not found in the PDF text: " + ", ".join(missing[:4]))
        res["words"] = len(low.split())
    return res


def _check_docx(data: bytes, titles: List[str], th: Dict[str, Any]) -> Dict[str, Any]:
    from docx import Document
    res: Dict[str, Any] = {"warnings": []}
    d = Document(io.BytesIO(data))
    heads = [p.text.strip() for p in d.paragraphs if p.style.name.lower().startswith("heading") and p.text.strip()]
    res["headings"] = len(heads)
    res["paragraphs"] = sum(1 for p in d.paragraphs if p.text.strip())
    res["tables"] = len(d.tables)
    res["pictures"] = len(d.inline_shapes)
    z = zipfile.ZipFile(io.BytesIO(data))
    hdr_xml = "".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.startswith("word/header"))
    ftr_xml = "".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.startswith("word/footer"))
    res["header_has_picture"] = "<pic:pic" in hdr_xml
    res["footer_has_picture"] = "<pic:pic" in ftr_xml
    res["watermark"] = "wp:anchor" in hdr_xml
    res["media_files"] = sum(1 for n in z.namelist() if n.startswith("word/media/"))
    low = [h.lower() for h in heads]
    missing = [t for t in titles if not any(t.lower()[:40] in h for h in low)]
    if missing:
        res["warnings"].append("section headings not found: " + ", ".join(missing[:4]))
    if th.get("watermark") and not res["watermark"]:
        res["warnings"].append("watermark asked for but not present in the header")
    if th.get("header_image") and not res["header_has_picture"]:
        res["warnings"].append("header image asked for but no picture in the header")
    if th.get("footer_image") and not res["footer_has_picture"]:
        res["warnings"].append("footer image asked for but no picture in the footer")
    return res


def _check_html(data: bytes, titles: List[str], th: Dict[str, Any]) -> Dict[str, Any]:
    s = data.decode("utf-8", "ignore")
    res: Dict[str, Any] = {"warnings": []}
    res["sections"] = len(re.findall(r'<section class="sec"', s))
    res["charts"] = len(re.findall(r'class="chart"', s))
    res["tables"] = len(re.findall(r'class="tbl-wrap"', s))
    res["embedded_images"] = len(re.findall(r"data:image/", s))
    res["watermark"] = 'class="watermark"' in s
    res["header_image"] = "hdr-img" in s
    res["footer_image"] = "ftr-img" in s
    res["external_refs"] = len(re.findall(r'(?:src|href)="https?://', s))
    if res["external_refs"]:
        res["warnings"].append(f"{res['external_refs']} external references (the file should be self-contained)")
    low = s.lower()
    missing = [t for t in titles if t.lower()[:40] not in low]
    if missing:
        res["warnings"].append("section titles not found: " + ", ".join(missing[:4]))
    return res


def _check_md(data: bytes, titles: List[str]) -> Dict[str, Any]:
    s = data.decode("utf-8", "ignore")
    heads = re.findall(r"^#{1,4}\s+(.+)$", s, re.M)
    res: Dict[str, Any] = {"warnings": [], "headings": len(heads), "tables": len(re.findall(r"^\|.*\|\s*$", s, re.M)) and len(re.findall(r"^\|-{2,}", s, re.M)), "fences": len(re.findall(r"^```", s, re.M)) // 2,
                           "words": len(s.split())}
    low = [h.lower() for h in heads]
    missing = [t for t in titles if not any(t.lower()[:40] in h for h in low)]
    if missing:
        res["warnings"].append("section headings not found: " + ", ".join(missing[:4]))
    return res


def _check_xlsx(data: bytes) -> Dict[str, Any]:
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True)
    sheets = wb.sheetnames
    rows = {}
    for n in sheets[:12]:
        try:
            rows[n] = wb[n].max_row
        except Exception:  # noqa: BLE001
            rows[n] = None
    return {"warnings": [], "sheets": sheets, "rows_per_sheet": rows}
