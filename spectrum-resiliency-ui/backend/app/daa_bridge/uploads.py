"""Attachments for the Analyst: documents of any kind, pasted screenshots, zips.

Storage and reading use the Data Analysis Agent's own document intake (daa.documents: PDF, Word, Excel, text and code, images, zip archives,
with outline / search / table loading / image viewing tools the agent calls). This module adds what that intake does not cover so that
"anything" is read where it can be: PowerPoint, RTF, OpenDocument, e-mail (.eml), and any file that is really text whatever its extension.
A file that cannot be read (a scanned PDF with no text layer, an unknown binary) is still stored and the person is told plainly.

Everything is per person: files live in the person's own folder (0700), only the owner can read, download or delete them.
"""
from __future__ import annotations

import io
import logging
import re
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("so.daa.uploads")
_PATCHED = {"done": False}

KIND = {"pdf": "PDF", "docx": "Word", "doc": "Word", "xlsx": "Excel", "xlsm": "Excel", "xls": "Excel", "csv": "CSV", "tsv": "CSV", "pptx": "PowerPoint",
        "png": "Image", "jpg": "Image", "jpeg": "Image", "gif": "Image", "webp": "Image", "bmp": "Image", "zip": "Archive", "json": "JSON", "sql": "SQL",
        "txt": "Text", "md": "Text", "log": "Text", "xml": "XML", "html": "HTML", "htm": "HTML", "yaml": "YAML", "yml": "YAML", "eml": "E-mail", "rtf": "RTF",
        "odt": "OpenDocument", "ods": "OpenDocument", "odp": "OpenDocument"}


def kind_of(name: str) -> str:
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return KIND.get(ext, ext.upper() or "File")


def _looks_like_text(data: bytes) -> Optional[str]:
    """Decoded text when the bytes are text in some common encoding (so .conf, .properties, .ddl, .sh, .java and friends are read)."""
    if not data or b"\x00" in data[:4096]:
        return None
    sample = data[:20000]
    for enc in ("utf-8", "utf-16"):
        try:
            txt = sample.decode(enc)
            if sum(c.isprintable() or c in "\r\n\t" for c in txt) / max(1, len(txt)) > 0.95:
                return data.decode(enc, errors="replace")
        except UnicodeDecodeError:
            continue
    try:
        import chardet
        g = chardet.detect(sample)
        if g.get("encoding") and (g.get("confidence") or 0) > 0.8:
            txt = data.decode(g["encoding"], errors="replace")
            if sum(c.isprintable() or c in "\r\n\t" for c in txt[:20000]) / max(1, len(txt[:20000])) > 0.95:
                return txt
    except Exception:  # noqa: BLE001
        pass
    return None


def _pptx(path: Path) -> str:
    from pptx import Presentation
    out: List[str] = []
    for i, slide in enumerate(Presentation(str(path)).slides, 1):
        out.append(f"--- slide {i} ---")
        for shp in slide.shapes:
            if getattr(shp, "has_text_frame", False) and shp.text_frame.text.strip():
                out.append(shp.text_frame.text)
            if getattr(shp, "has_table", False) and shp.has_table:
                for row in shp.table.rows:
                    out.append(" | ".join(c.text.strip() for c in row.cells))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip():
            out.append("[notes] " + slide.notes_slide.notes_text_frame.text)
    return "\n".join(out)


def _rtf(data: bytes) -> str:
    t = data.decode("latin-1", errors="replace")
    t = re.sub(r"\\'([0-9a-fA-F]{2})", lambda m: bytes.fromhex(m.group(1)).decode("cp1252", errors="replace"), t)
    t = re.sub(r"\\(par|line)\b", "\n", t)
    t = re.sub(r"\{\\\*[^{}]*\}", "", t)
    t = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", t)
    return re.sub(r"[{}]", "", t).strip()


def _odf(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("content.xml").decode("utf-8", errors="replace")
    xml = re.sub(r"</text:(p|h)>|<table:table-row[^>]*>", "\n", xml)
    xml = re.sub(r"</table:table-cell>", " | ", xml)
    return re.sub(r"<[^>]+>", "", xml).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")


def _eml(data: bytes) -> str:
    from email import policy
    from email.parser import BytesParser
    m = BytesParser(policy=policy.default).parsebytes(data)
    head = "\n".join(f"{k}: {m[k]}" for k in ("From", "To", "Cc", "Date", "Subject") if m[k])
    body = m.get_body(preferencelist=("plain", "html"))
    text = body.get_content() if body else ""
    atts = [p.get_filename() for p in m.iter_attachments() if p.get_filename()]
    return head + "\n\n" + re.sub(r"<[^>]+>", "", text) + (("\n\n[attachments: " + ", ".join(atts) + "]") if atts else "")


def extended_extract(orig):
    """Wraps daa.documents.extract_text: the DAA's own readers first; for what it leaves unsupported, the extras above, then a text sniff."""
    def extract(path: Path, ext: str, max_chars: int) -> Tuple[str, str]:
        text, status = orig(path, ext, max_chars)
        if status == "READY" and text.strip():
            return text, status
        try:
            if ext == "pdf" and status == "READY" and not text.strip().replace("--- page", "").strip("0123456789 -\n"):
                return "", "NO_TEXT"                           # a scanned PDF: pages are images, there is no text layer to read
            if status in ("UNSUPPORTED", "FAILED"):
                data = path.read_bytes()
                got = None
                if ext == "pptx":
                    got = _pptx(path)
                elif ext == "rtf":
                    got = _rtf(data)
                elif ext in ("odt", "ods", "odp"):
                    got = _odf(data)
                elif ext == "eml":
                    got = _eml(data)
                if got is None and status == "UNSUPPORTED":
                    got = _looks_like_text(data)
                if got and got.strip():
                    got = got.replace("\x00", "")
                    return (got[:max_chars] + f"\n... [truncated: more than {max_chars} characters]" if len(got) > max_chars else got), "READY"
        except Exception as exc:  # noqa: BLE001
            log.warning("extended extract failed for %s: %s", path.name, exc)
        return text, status
    return extract


def guarded_model(orig):
    """daa.docmodel.build treats every unknown extension as text (garbage for a binary). A binary of an unknown type gets no structured model, so it
    stays "stored, cannot be read" instead of looking read."""
    from daa import documents
    known = documents.TEXT_EXT | {"pdf", "docx", "xlsx", "xlsm", "zip"} | documents.IMAGE_EXT

    def build(path: Path, ext: str, doc_id: int, file_name: str):
        if ext not in known and _looks_like_text(path.read_bytes()) is None:
            raise ValueError("binary file of an unknown type")
        return orig(path, ext, doc_id, file_name)
    return build


def install() -> None:
    if _PATCHED["done"]:
        return
    from daa import docmodel, documents
    documents.extract_text = extended_extract(documents.extract_text)
    docmodel.build = guarded_model(docmodel.build)
    _PATCHED["done"] = True


STATUS_TEXT = {"READY": "Read", "IMAGE": "Image", "UNSUPPORTED": "Saved, but this file type can't be read",
               "FAILED": "Saved, but reading failed", "NO_TEXT": "Saved, but it has no text to read (a scan?)"}


def card(d: Dict[str, Any]) -> Dict[str, Any]:
    name = d.get("file_name") or d.get("name") or ""
    st = d.get("extract_status") or ""
    return {"doc_id": int(d["doc_id"]), "name": name, "kind": kind_of(name), "size": int(d.get("size_bytes") or 0), "chars": int(d.get("text_chars") or 0),
            "status": st, "status_text": STATUS_TEXT.get(st, st.title()), "image": st == "IMAGE", "readable": st in ("READY", "IMAGE")}


def store_files(user_id: int, daa_conversation_id: int, files: List[Tuple[str, str, bytes]], per_message_cap: int) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Store uploads for one chat; returns (cards, warnings). A zip becomes one document per member."""
    from daa import documents
    install()
    if len(files) > per_message_cap:
        raise documents.DocumentError(f"At most {per_message_cap} files at a time")
    cards: List[Dict[str, Any]] = []
    warns: List[str] = []
    for name, mime, data in files:
        notes: List[str] = []
        for d in documents.store_many(user_id, daa_conversation_id, name, mime, data, notes_out=notes):
            cards.append(card({"doc_id": d.doc_id, "file_name": d.file_name, "size_bytes": d.size_bytes, "text_chars": d.text_chars, "extract_status": d.extract_status}))
        warns += [f"{name}: {n}" for n in notes]
    return cards, warns


def target_codes(env: str, db: str = "") -> Any:
    return SimpleNamespace(env=env.upper(), db=(db or "ANALYSIS").upper())
