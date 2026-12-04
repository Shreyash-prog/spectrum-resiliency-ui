"""
Documents users attach to a conversation, and the text Claude can read from them.

Storage: <uploads_dir>/u<user>/c<conversation>/in/<doc_id>_<safe name>   (the original)
         <same path>.txt                                                   (extracted text)

Extraction (best effort, never executes anything in the file):
  txt md csv tsv sql json log xml yaml yml html   -> as-is (decoded as UTF-8, errors replaced)
  pdf                                             -> pypdf page text
  docx                                            -> python-docx paragraphs and tables
  xlsx xlsm                                       -> openpyxl, every sheet as CSV-like lines (capped)
  anything else                                   -> stored, marked UNSUPPORTED (Claude is told it exists)

The MCP tools list_documents / read_document / search_documents read the .txt files;
the originals are only served back to their owner for download.
"""
from __future__ import annotations

import csv
import io
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import db
from .config import get_config

log = logging.getLogger("daa.documents")

TEXT_EXT = {"txt", "md", "csv", "tsv", "sql", "json", "log", "xml", "yaml", "yml", "html", "htm", "ini", "cfg", "py"}
IMAGE_EXT = {"png", "jpg", "jpeg", "gif", "webp", "bmp"}
SUPPORTED_EXT = TEXT_EXT | {"pdf", "docx", "xlsx", "xlsm"} | IMAGE_EXT | {"zip"}


class DocumentError(ValueError):
    """Safe to show."""


@dataclass
class StoredDoc:
    doc_id: int
    file_name: str
    size_bytes: int
    text_chars: int
    extract_status: str


def _safe_name(name: str) -> str:
    name = os.path.basename(name or "document").strip() or "document"
    name = re.sub(r"[^\w.\-() ]+", "_", name)[:120]
    return name


def conversation_dir(user_id: int, conversation_id: int, sub: str) -> Path:
    d = get_config().uploads_dir / f"u{user_id}" / f"c{conversation_id}" / sub
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


# --------------------------------------------------------------------------- #
# Text extraction
# --------------------------------------------------------------------------- #

def extract_text(path: Path, ext: str, max_chars: int) -> Tuple[str, str]:
    """Returns (text, status) with status READY / UNSUPPORTED / FAILED."""
    try:
        if ext in TEXT_EXT:
            text = path.read_bytes().decode("utf-8", errors="replace")
        elif ext == "pdf":
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            parts = []
            for i, page in enumerate(reader.pages):
                parts.append(f"--- page {i + 1} ---\n{page.extract_text() or ''}")
                if sum(len(p) for p in parts) > max_chars:
                    break
            text = "\n".join(parts)
        elif ext == "docx":
            import docx
            d = docx.Document(str(path))
            parts = [p.text for p in d.paragraphs]
            for t in d.tables:
                for row in t.rows:
                    parts.append(" | ".join(c.text.strip() for c in row.cells))
            text = "\n".join(parts)
        elif ext in ("xlsx", "xlsm"):
            from openpyxl import load_workbook
            wb = load_workbook(str(path), read_only=True, data_only=True)
            parts = []
            total = 0
            for ws in wb.worksheets:
                parts.append(f"=== sheet {ws.title} ===")
                buf = io.StringIO()
                w = csv.writer(buf)
                for row in ws.iter_rows(values_only=True):
                    w.writerow(["" if v is None else v for v in row])
                    total += 1
                    if buf.tell() > max_chars:
                        break
                parts.append(buf.getvalue())
                if sum(len(p) for p in parts) > max_chars:
                    break
            text = "\n".join(parts)
        elif ext in IMAGE_EXT:
            return "", "IMAGE"
        else:
            return "", "UNSUPPORTED"
    except Exception as exc:  # noqa: BLE001
        log.warning("extract failed for %s: %s", path.name, exc)
        return "", "FAILED"
    text = text.replace("\x00", "")
    try:                                                              # credentials in a connection tab must not travel to the model
        from app.copilot import redact
        text = redact.mask(text, where="document")
    except Exception:  # noqa: BLE001
        pass
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n... [truncated: document has more than {max_chars} characters]"
    return text, "READY"


# --------------------------------------------------------------------------- #
# Store / list / read
# --------------------------------------------------------------------------- #

def store(user_id: int, conversation_id: int, file_name: str, mime_type: str, data: bytes) -> StoredDoc:
    """Store one uploaded file. A .zip is expanded and every member stored as its own document (see store_many)."""
    docs = store_many(user_id, conversation_id, file_name, mime_type, data)
    return docs[0]


def store_many(user_id: int, conversation_id: int, file_name: str, mime_type: str, data: bytes,
               notes_out: Optional[List[str]] = None) -> List[StoredDoc]:
    """Store an upload; a zip archive becomes one document per member (folder names kept in the file name).
    notes_out (when given) receives what the archive walk had to say: an incomplete download, skipped members."""
    s = get_config().settings
    if len(data) > s.upload_max_mb * 1024 * 1024:
        raise DocumentError(f"{file_name} is larger than the {s.upload_max_mb} MB limit")
    if not data:
        raise DocumentError(f"{file_name} is empty")
    safe = _safe_name(file_name)
    ext = safe.rsplit(".", 1)[-1].lower() if "." in safe else ""
    if ext == "zip":
        from . import docmodel
        kind = docmodel.ooxml_kind(data)
        if kind in ("docx", "xlsx"):           # a Word / Excel package under a .zip name: one document, not its internals
            log.info("upload %s is a %s package, stored as the document itself", file_name, kind)
            return [_store_one(user_id, conversation_id, safe[:-4] + "." + kind, mime_type, data)]
        if kind == "pptx":
            raise DocumentError(f"{file_name} is a PowerPoint file under a .zip name; PowerPoint is not supported -- export it to PDF")
        members, notes = docmodel.expand_zip(data)
        if notes_out is not None:
            notes_out.extend(notes)
        if notes:
            log.warning("zip %s: %s", file_name, "; ".join(notes))
        if not members:
            raise DocumentError(f"{file_name}: the archive has no readable files" + (f" ({'; '.join(notes[:3])})" if notes else ""))
        out: List[StoredDoc] = []
        for rel, blob in members:
            flat = rel.replace("/", "__")
            try:
                out.append(_store_one(user_id, conversation_id, flat, "", blob, source=f"{safe}:{rel}"))
            except DocumentError as exc:
                log.warning("zip member skipped: %s", exc)
        if not out:
            raise DocumentError(f"{file_name}: no member could be stored")
        return out
    return [_store_one(user_id, conversation_id, safe, mime_type, data)]


def _store_one(user_id: int, conversation_id: int, safe: str, mime_type: str, data: bytes, source: str = "") -> StoredDoc:
    from . import docmodel
    s = get_config().settings
    ext = safe.rsplit(".", 1)[-1].lower() if "." in safe else ""
    with db.app_conn() as conn:
        row = db.fetch_one(conn, "SELECT COUNT(*) AS n FROM daa_documents WHERE conversation_id = :c", {"c": conversation_id})
        if row and int(row["n"]) >= s.max_docs_per_conversation:
            raise DocumentError(f"This conversation already has {s.max_docs_per_conversation} documents; start a new one")
    folder = conversation_dir(user_id, conversation_id, "in")
    mime = (mime_type or "")[:120]
    if source:
        mime = ("zip:" + source)[:120]           # remembers which archive and path a member came from
    with db.app_conn() as conn:
        doc_id = db.insert_returning_id(
            conn, "INSERT INTO daa_documents (user_id, conversation_id, file_name, mime_type, size_bytes, storage_path) "
                  "VALUES (:u, :c, :n, :m, :s, 'pending')",
            {"u": user_id, "c": conversation_id, "n": safe, "m": mime, "s": len(data)}, "doc_id")
    path = folder / f"{doc_id}_{safe}"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    text, status = extract_text(path, ext, s.document_text_max_chars)
    try:
        model = docmodel.build(path, ext, doc_id, safe)
        # the structured model's text (code sheets, tables) is the better search text when it exists
        if model["parts"] and status in ("READY", "UNSUPPORTED") and ext not in TEXT_EXT:
            joined = []
            for part in model["parts"]:
                t = docmodel.part_text(path, part["id"])
                if t:
                    joined.append(f"=== {part['title']} ({part['id']}) ===\n{t}")
            if joined:
                text = "\n".join(joined)[: s.document_text_max_chars * 4]
                status = "READY"
    except Exception as exc:  # noqa: BLE001
        log.warning("document model failed for %s: %s", safe, exc)
    (path.parent / (path.name + ".txt")).write_text(text, encoding="utf-8")
    with db.app_conn() as conn:
        db.execute(conn, "UPDATE daa_documents SET storage_path = :p, text_chars = :t, extract_status = :st WHERE doc_id = :d",
                   {"p": str(path), "t": len(text), "st": status, "d": doc_id})
    log.info("Stored document %s (%s, %d bytes, %s) for user %s conv %s", doc_id, safe, len(data), status, user_id, conversation_id)
    return StoredDoc(doc_id, safe, len(data), len(text), status)


def list_for_conversation(conversation_id: int, user_id: Optional[int] = None) -> List[Dict[str, Any]]:
    with db.app_conn() as conn:
        rows = db.fetch_all(conn, "SELECT doc_id, file_name, mime_type, size_bytes, text_chars, extract_status, message_id, created_at "
                                  "FROM daa_documents WHERE conversation_id = :c" + (" AND user_id = :u" if user_id else "") +
                                  " ORDER BY doc_id", {"c": conversation_id, **({"u": user_id} if user_id else {})})
    return [{**r, "created_at": str(r["created_at"])} for r in rows]


def get_doc(doc_id: int, user_id: int) -> Optional[Dict[str, Any]]:
    with db.app_conn() as conn:
        row = db.fetch_one(conn, "SELECT doc_id, user_id, conversation_id, file_name, mime_type, size_bytes, storage_path, "
                                 "text_chars, extract_status FROM daa_documents WHERE doc_id = :d", {"d": doc_id})
    if not row or int(row["user_id"]) != user_id:
        return None
    return row


def read_text(doc_id: int, user_id: int, offset: int = 0, length: int = 20_000) -> Dict[str, Any]:
    row = get_doc(doc_id, user_id)
    if not row:
        return {"error": f"No document with id {doc_id} in this conversation"}
    if row["extract_status"] != "READY":
        return {"error": f"{row['file_name']} could not be read as text ({row['extract_status'].lower()}); "
                         f"only its name and size are known"}
    path = Path(str(row["storage_path"]) + ".txt")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {"error": "The document's text is no longer on the server"}
    offset = max(0, int(offset or 0)); length = max(1, min(int(length or 20_000), 60_000))
    chunk = text[offset:offset + length]
    return {"doc_id": doc_id, "file_name": row["file_name"], "offset": offset, "returned_chars": len(chunk),
            "total_chars": len(text), "has_more": offset + length < len(text), "text": chunk}


def outline(doc_id: int, user_id: int) -> Dict[str, Any]:
    """Structure of a document: parts (sheets, sections, tables, code), detected entities, SQL statements."""
    from . import docmodel
    row = get_doc(doc_id, user_id)
    if not row:
        return {"error": f"No document with id {doc_id} in this conversation"}
    model = docmodel.load(Path(str(row["storage_path"])))
    if not model:
        return {"doc_id": doc_id, "file_name": row["file_name"], "kind": "other", "parts": [], "entities": {},
                "note": "No structure available; use read_document" if row["extract_status"] == "READY" else "Not readable"}
    src = str(row.get("mime_type") or "")
    out = {"doc_id": doc_id, "file_name": row["file_name"], "kind": model["kind"], "size_bytes": row["size_bytes"],
           "from_archive": src[4:] if src.startswith("zip:") else None,
           "parts": model["parts"], "entities": model.get("entities", {}),
           "sql_statements": [{k: v for k, v in st.items() if k != "head"} | {"head": st["head"]} for st in model.get("sql_statements", [])][:120]}
    out["usage"] = ("read_part(doc_id, part_id) reads a section/sheet/code; load_table_part(doc_id, part_id, name) turns a table part "
                    "into a dataset for analyze/charts; document_sql lists SQL statements with the tables they touch; view_image shows images.")
    return out


def read_part(doc_id: int, user_id: int, part_id: str, offset: int = 0, length: int = 20_000) -> Dict[str, Any]:
    from . import docmodel
    row = get_doc(doc_id, user_id)
    if not row:
        return {"error": f"No document with id {doc_id} in this conversation"}
    path = Path(str(row["storage_path"]))
    model = docmodel.load(path) or {"parts": []}
    part = next((p for p in model["parts"] if p["id"] == part_id), None)
    if not part:
        return {"error": f"No part {part_id!r} in {row['file_name']}; parts: " + ", ".join(p["id"] + " " + p["title"] for p in model["parts"][:40])}
    if part["kind"] == "image":
        return {"error": "This part is an image; use view_image(doc_id)"}
    text = docmodel.part_text(path, part_id) or ""
    offset = max(0, int(offset or 0)); length = max(1, min(int(length or 20_000), 60_000))
    chunk = text[offset:offset + length]
    return {"doc_id": doc_id, "file_name": row["file_name"], "part_id": part_id, "title": part["title"], "kind": part["kind"],
            "offset": offset, "returned_chars": len(chunk), "total_chars": len(text), "has_more": offset + length < len(text), "text": chunk}


def table_part(doc_id: int, user_id: int, part_id: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """(table {columns, rows}, error) for a table part."""
    from . import docmodel
    row = get_doc(doc_id, user_id)
    if not row:
        return None, f"No document with id {doc_id} in this conversation"
    path = Path(str(row["storage_path"]))
    model = docmodel.load(path) or {"parts": []}
    part = next((p for p in model["parts"] if p["id"] == part_id), None)
    if not part:
        return None, f"No part {part_id!r}; parts: " + ", ".join(p["id"] + " " + p["title"] for p in model["parts"][:40])
    if part["kind"] != "table":
        return None, f"Part {part_id} ({part['title']}) is {part['kind']}, not a table"
    t = docmodel.part_table(path, part_id)
    return (t, None) if t else (None, "Table content missing on the server")


def image_bytes(doc_id: int, user_id: int) -> Tuple[Optional[bytes], str, str]:
    """(bytes, format, error) for an image document."""
    row = get_doc(doc_id, user_id)
    if not row:
        return None, "", f"No document with id {doc_id} in this conversation"
    ext = str(row["file_name"]).rsplit(".", 1)[-1].lower()
    if ext not in IMAGE_EXT:
        return None, "", f"{row['file_name']} is not an image"
    try:
        data = Path(str(row["storage_path"])).read_bytes()
    except OSError:
        return None, "", "Image missing on the server"
    return data, ("jpeg" if ext == "jpg" else ext), ""


def search_text(conversation_id: int, user_id: int, query: str, max_hits: int = 20) -> Dict[str, Any]:
    q = (query or "").strip()
    if len(q) < 2:
        return {"error": "Give at least two characters to search for"}
    hits = []
    for d in list_for_conversation(conversation_id, user_id):
        if d["extract_status"] != "READY":
            continue
        row = get_doc(int(d["doc_id"]), user_id)
        if not row:
            continue
        try:
            text = Path(str(row["storage_path"]) + ".txt").read_text(encoding="utf-8")
        except OSError:
            continue
        low = text.lower(); ql = q.lower(); start = 0
        while len(hits) < max_hits:
            i = low.find(ql, start)
            if i < 0:
                break
            hits.append({"doc_id": d["doc_id"], "file_name": d["file_name"], "offset": i,
                         "snippet": text[max(0, i - 120): i + len(q) + 120].replace("\n", " ")})
            start = i + len(q)
    return {"query": q, "hits": hits, "count": len(hits)}


def attach_to_message(doc_ids: List[int], message_id: int, conversation_id: int, user_id: int) -> None:
    if not doc_ids:
        return
    with db.app_conn() as conn:
        for d in doc_ids:
            db.execute(conn, "UPDATE daa_documents SET message_id = :m WHERE doc_id = :d AND conversation_id = :c AND user_id = :u",
                       {"m": message_id, "d": d, "c": conversation_id, "u": user_id})


def delete(doc_id: int, user_id: int) -> None:
    row = get_doc(doc_id, user_id)
    if not row:
        raise DocumentError("Document not found")
    import shutil
    for p in (Path(str(row["storage_path"])), Path(str(row["storage_path"]) + ".txt"), Path(str(row["storage_path"]) + ".parts.json")):
        try:
            p.unlink()
        except OSError:
            pass
    shutil.rmtree(str(row["storage_path"]) + ".parts", ignore_errors=True)
    with db.app_conn() as conn:
        db.execute(conn, "DELETE FROM daa_documents WHERE doc_id = :d", {"d": doc_id})
