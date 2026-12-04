"""
Structured document model: what the engine knows about an attached file beyond its flat text.

For every stored document we write <storage_path>.parts.json:
  {"doc_id", "file_name", "kind": "spreadsheet|document|pdf|sql|text|table|image|archive|other",
   "parts": [{"id": "p1", "kind": "text|table|code|image", "title", "chars", "rows", "columns", "preview"}],
   "entities": {"tables": [...], "columns": [...], "change_ids": [...], "versions": [...], "dates": [...]},
   "sql_statements": [{"part": "p3", "kind": "select|insert|create_table|create_view|comment|other",
                       "tables": [...], "target": "schema.table" | null, "chars": n}]}
and the parts' content in <storage_path>.parts/<id>.(txt|json). The flat .txt stays for search.

Spreadsheets: every sheet is a part. A sheet that is mostly one column of SQL-looking lines becomes a *code*
part (mapping workbooks keep whole ETL scripts that way); otherwise it is a *table* part with a detected header
row. Word: headings split the text into sections; every table is its own part titled by the nearest heading.
PDF: one text part per page group. SQL/text: one code/text part, statements parsed. Images: one image part.

Nothing here executes content. Limits keep hostile files harmless (cell counts, part counts, nesting).
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("daa.docmodel")

IMAGE_EXT = {"png", "jpg", "jpeg", "gif", "webp", "bmp"}
MAX_PARTS = 120
MAX_TABLE_ROWS = 20_000
MAX_TABLE_COLS = 120
MAX_PART_CHARS = 400_000
ZIP_MAX_FILES = 60
ZIP_MAX_TOTAL = 300 * 1024 * 1024
ZIP_SKIP_DIRS = ("__macosx/", ".git/")
ZIP_SKIP_EXT = {"exe", "dll", "bat", "cmd", "sh", "ps1", "msi", "jar", "com", "scr", "vbs", "js"}

SQL_KEYWORDS = re.compile(r"\b(select|from|where|join|insert|update|delete|create|alter|drop|with|union|group by|order by|case when|merge|truncate)\b", re.I)
IDENT = r"[A-Za-z_][A-Za-z0-9_$#]*"
TABLE_REF = re.compile(r"\b(" + IDENT + r")\.(" + IDENT + r")\b")
CHANGE_ID = re.compile(r"\b((?:BIDAY1?CHGID|CHGID|CHG|CR|DEFECT|DEFECTID|INC|JIRA|BIDAY)[\s\-_#:]*\d{2,7})\b", re.I)
VERSION = re.compile(r"(?<![A-Za-z])[vV](?:ersion)?[\s:_]?(\d+\.\d+(?:\.\d+)?)(?![\d.]*\d\.\d)")
DATE = re.compile(r"\b(20\d{2}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/20\d{2}|\d{1,2}-[A-Za-z]{3}-20\d{2})\b")
STOP_SCHEMAS = {"www", "e", "g", "i", "vs", "no", "ie", "etc", "dr", "mr", "ms", "st", "sys", "dual"}


# --------------------------------------------------------------------------- #
# ZIP expansion
# --------------------------------------------------------------------------- #

OOXML_KIND = {"word/document.xml": "docx", "xl/workbook.xml": "xlsx", "ppt/presentation.xml": "pptx"}


def ooxml_kind(data: bytes) -> Optional[str]:
    """A .docx / .xlsx / .pptx is itself a zip. When one arrives under a .zip name (a renamed file, a download that
    kept the package extension off), its members (word/document.xml, [Content_Types].xml, ...) must not be stored as
    forty separate documents: return the real kind so the caller stores the package as that document."""
    try:
        names = set(n.replace("\\", "/") for n in zipfile.ZipFile(io.BytesIO(data)).namelist())
    except Exception:  # noqa: BLE001
        return None
    if "[Content_Types].xml" not in names:
        return None
    for marker, kind in OOXML_KIND.items():
        if marker in names:
            return kind
    return None


def scan_zip_stream(data: bytes, max_total: int = ZIP_MAX_TOTAL) -> Tuple[List[Tuple[str, bytes, bool]], Optional[str]]:
    """Walk an archive by its LOCAL file headers, from the first byte, instead of trusting the central directory.

    Why: SharePoint / OneDrive and other servers stream a folder download as a zip -- every member is written with a
    data descriptor (sizes unknown up front) and the central directory comes last. If the download is cut off, the
    central directory is missing; what the file then ends with is the central directory of the LAST COMPLETE OFFICE
    MEMBER (a .docx / .xlsx is a zip itself, stored uncompressed), and zipfile.ZipFile happily opens the archive as
    that document's internals. Walking the local headers recovers every member that is actually in the file.

    Returns ([(name, bytes, complete)], problem) -- `complete` is False for the member the cut-off landed in;
    `problem` describes a truncated / unfinished archive (None when the walk ended cleanly at a central directory)."""
    import struct
    import zlib
    out: List[Tuple[str, bytes, bool]] = []
    pos, total, n = 0, 0, len(data)
    while pos + 30 <= n and data[pos:pos + 4] == b"PK\x03\x04":
        _ver, flag, comp, _mt, _md, _crc, csize, usize, nlen, elen = struct.unpack("<HHHHHIIIHH", data[pos + 4:pos + 30])
        name = data[pos + 30:pos + 30 + nlen].decode("utf-8" if flag & 0x800 else "cp437", "replace").replace("\\", "/")
        start = pos + 30 + nlen + elen
        body: Optional[bytes] = None
        complete = True
        nxt = None
        if flag & 0x8:                                  # streamed: sizes are in a data descriptor AFTER the data
            if comp == 0:
                probe = start
                while True:
                    i = data.find(b"PK\x07\x08", probe)
                    if i < 0 or i + 16 > n:
                        break
                    d_csize, d_usize = struct.unpack("<II", data[i + 8:i + 16])
                    if d_csize == i - start and d_usize == d_csize:
                        body, nxt = data[start:i], i + 16; break
                    probe = i + 4
                if body is None:
                    body, complete, nxt = data[start:], False, n
            elif comp == 8:
                z = zlib.decompressobj(-15)
                try:
                    body = z.decompress(data[start:])
                    if z.eof:
                        used = n - start - len(z.unused_data)
                        rest = data[start + used:]
                        nxt = start + used + (16 if rest[:4] == b"PK\x07\x08" else 12)
                    else:
                        complete, nxt = False, n
                except zlib.error:
                    body, complete, nxt = b"", False, n
            else:
                body, complete, nxt = b"", False, n
        else:
            if start + csize > n:
                body, complete, nxt = data[start:], False, n
                if comp == 8:
                    try:
                        body = zlib.decompressobj(-15).decompress(body)
                    except zlib.error:
                        body = b""
            else:
                raw = data[start:start + csize]
                try:
                    body = zlib.decompress(raw, -15) if comp == 8 else (raw if comp == 0 else b"")
                except zlib.error:
                    body, complete = b"", False
                nxt = start + csize
        if comp not in (0, 8) and complete:
            complete = False                            # unsupported method: cannot be read here
        if not name.endswith("/"):
            total += len(body or b"")
            if total > max_total:
                return out, f"archive exceeds {max_total // (1024 * 1024)} MB uncompressed"
            out.append((name, body or b"", complete))
        if not complete or nxt is None:
            return out, "the archive is incomplete: the download stopped inside a member (no central directory at the end)"
        pos = nxt
    if pos + 4 <= n and data[pos:pos + 4] == b"PK\x01\x02":
        return out, None                                # a central directory follows: the archive is whole
    if not out:
        return out, "not a zip archive"
    return out, "the archive is incomplete: it ends without a central directory (the download was cut off)"


def _central_matches_locals(data: bytes) -> bool:
    """True when zipfile's view (the central directory) describes the same first member as the local headers.
    False for a streamed download whose outer central directory never arrived (zipfile then sees a nested package)."""
    import struct
    if data[:4] != b"PK\x03\x04" or len(data) < 30:
        return True
    flag, nlen = struct.unpack("<H", data[6:8])[0], struct.unpack("<H", data[26:28])[0]
    first = data[30:30 + nlen].decode("utf-8" if flag & 0x800 else "cp437", "replace").replace("\\", "/")
    try:
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    except Exception:  # noqa: BLE001
        return False
    return first in names


def expand_zip(data: bytes, max_files: int = ZIP_MAX_FILES, max_total: int = ZIP_MAX_TOTAL) -> Tuple[List[Tuple[str, bytes]], List[str]]:
    """Return ([(relative_name, bytes)], notes). Nested zips are expanded one level. Executables, hidden
    and macOS resource files are skipped; size and count limits stop zip bombs. A streamed or truncated archive
    (SharePoint folder download cut off: no central directory) is walked by its local headers instead, and the
    notes say which members were recovered and that the archive was incomplete."""
    out: List[Tuple[str, bytes]] = []
    notes: List[str] = []
    total = 0

    def walk(blob: bytes, prefix: str, depth: int) -> None:
        nonlocal total
        if depth == 0 and not _central_matches_locals(blob):
            members, problem = scan_zip_stream(blob, max_total)
            if problem:
                notes.append(f"INCOMPLETE ARCHIVE: {problem}. Recovered {sum(1 for m in members if m[2])} complete member(s)"
                             + (f"; partial: {', '.join(m[0] for m in members if not m[2])}" if any(not m[2] for m in members) else "")
                             + ". Re-download or re-create the zip, or attach the files directly.")
            for name, body, complete in members:
                if len(out) >= max_files:
                    notes.append(f"stopped after {max_files} files"); return
                low = name.lower()
                if any(low.startswith(d) or f"/{d}" in low for d in ZIP_SKIP_DIRS) or os.path.basename(low).startswith(".") or ".." in name.split("/"):
                    continue
                ext = low.rsplit(".", 1)[-1] if "." in low else ""
                if ext in ZIP_SKIP_EXT or not complete or not body:
                    if not complete:
                        notes.append(f"skipped {name}: cut off by the incomplete download")
                    continue
                total += len(body)
                out.append((f"{prefix}{name}", body))
            return
        try:
            zf = zipfile.ZipFile(io.BytesIO(blob))
        except zipfile.BadZipFile:
            notes.append(f"{prefix or 'archive'}: not a valid zip"); return
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            low = name.lower()
            if any(low.startswith(d) or f"/{d}" in low for d in ZIP_SKIP_DIRS) or os.path.basename(low).startswith("."):
                continue
            if ".." in name.split("/"):
                notes.append(f"skipped {name}: unsafe path"); continue
            ext = low.rsplit(".", 1)[-1] if "." in low else ""
            if ext in ZIP_SKIP_EXT:
                notes.append(f"skipped {name}: executable"); continue
            if len(out) >= max_files:
                notes.append(f"stopped after {max_files} files"); return
            if info.file_size > max_total or total + info.file_size > max_total:
                notes.append(f"skipped {name}: archive exceeds {max_total // (1024 * 1024)} MB uncompressed"); continue
            try:
                blob2 = zf.read(info)
            except Exception as exc:  # noqa: BLE001
                notes.append(f"skipped {name}: {exc}"); continue
            total += len(blob2)
            rel = f"{prefix}{name}"
            if ext == "zip" and depth < 1:
                walk(blob2, rel + "/", depth + 1)
            elif ext == "zip":
                notes.append(f"skipped nested archive {rel}")
            else:
                out.append((rel, blob2))
    walk(data, "", 0)
    return out, notes


# --------------------------------------------------------------------------- #
# Building the model
# --------------------------------------------------------------------------- #

def build(path: Path, ext: str, doc_id: int, file_name: str) -> Dict[str, Any]:
    """Create the parts model for a stored file; writes <path>.parts.json and <path>.parts/*. Returns the model."""
    parts_dir = Path(str(path) + ".parts")
    parts_dir.mkdir(exist_ok=True, mode=0o700)
    kind, parts = "other", []
    try:
        if ext in ("xlsx", "xlsm"):
            kind, parts = "spreadsheet", _xlsx_parts(path)
        elif ext == "docx":
            kind, parts = "document", _docx_parts(path)
        elif ext == "pdf":
            kind, parts = "pdf", _pdf_parts(path)
        elif ext in ("csv", "tsv"):
            kind, parts = "table", _csv_parts(path, ext)
        elif ext == "sql":
            kind, parts = "sql", [_text_part("p1", file_name, path.read_bytes().decode("utf-8", errors="replace"), "code")]
        elif ext in IMAGE_EXT:
            kind, parts = "image", [{"id": "p1", "kind": "image", "title": file_name, "content": None}]
        else:
            text = path.read_bytes().decode("utf-8", errors="replace")
            kind, parts = "text", [_text_part("p1", file_name, text, "code" if ext in ("json", "xml", "yaml", "yml", "py") else "text")]
    except Exception as exc:  # noqa: BLE001
        log.warning("docmodel build failed for %s: %s", file_name, exc)
        parts = []
    parts = parts[:MAX_PARTS]
    # persist part contents; keep only metadata in the index
    index_parts = []
    all_text: List[str] = []
    for p in parts:
        meta = {k: v for k, v in p.items() if k not in ("content", "rows_data")}
        if p["kind"] == "table":
            (parts_dir / f"{p['id']}.json").write_text(json.dumps({"columns": p["columns"], "rows": p["rows_data"]}, default=str, ensure_ascii=False), encoding="utf-8")
            sample = "\n".join(" | ".join("" if v is None else str(v) for v in r) for r in p["rows_data"][:3])
            meta["preview"] = (" | ".join(p["columns"]) + "\n" + sample)[:300]
            all_text.append(" ".join(p["columns"]) + "\n" + "\n".join(" ".join("" if v is None else str(v) for v in r) for r in p["rows_data"][:500]))
        elif p["kind"] in ("text", "code"):
            (parts_dir / f"{p['id']}.txt").write_text(p["content"], encoding="utf-8")
            meta["preview"] = p["content"][:200].replace("\n", " ")
            all_text.append(p["content"])
        index_parts.append(meta)
    text_blob = "\n".join(all_text)
    model = {"doc_id": doc_id, "file_name": file_name, "kind": kind, "parts": index_parts,
             "entities": extract_entities(text_blob, file_name), "sql_statements": _sql_statements(parts)}
    Path(str(path) + ".parts.json").write_text(json.dumps(model, default=str, ensure_ascii=False), encoding="utf-8")
    return model


def load(path: Path) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(Path(str(path) + ".parts.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def part_text(path: Path, part_id: str) -> Optional[str]:
    p = Path(str(path) + ".parts") / f"{part_id}.txt"
    try:
        return p.read_text(encoding="utf-8")
    except OSError:
        pj = Path(str(path) + ".parts") / f"{part_id}.json"
        try:
            data = json.loads(pj.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        lines = [" | ".join(data["columns"])] + [" | ".join("" if v is None else str(v) for v in r) for r in data["rows"]]
        return "\n".join(lines)


def part_table(path: Path, part_id: str) -> Optional[Dict[str, Any]]:
    pj = Path(str(path) + ".parts") / f"{part_id}.json"
    try:
        return json.loads(pj.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


# --------------------------------------------------------------------------- #
# Per-type extraction
# --------------------------------------------------------------------------- #

def _text_part(pid: str, title: str, content: str, kind: str = "text") -> Dict[str, Any]:
    content = content.replace("\x00", "")[:MAX_PART_CHARS]
    return {"id": pid, "kind": kind, "title": title[:120], "content": content, "chars": len(content)}


def _table_part(pid: str, title: str, columns: List[str], rows: List[List[Any]], note: str = "") -> Dict[str, Any]:
    cols = [str(c) if c not in (None, "") else f"col{i + 1}" for i, c in enumerate(columns[:MAX_TABLE_COLS])]
    seen: Dict[str, int] = {}
    for i, c in enumerate(cols):
        if c in seen:
            seen[c] += 1; cols[i] = f"{c}_{seen[c]}"
        else:
            seen[c] = 1
    data = [list(r[: len(cols)]) + [None] * max(0, len(cols) - len(r)) for r in rows[:MAX_TABLE_ROWS]]
    return {"id": pid, "kind": "table", "title": title[:120], "columns": cols, "rows": len(data), "rows_data": data,
            "truncated": len(rows) > MAX_TABLE_ROWS, "note": note}


def _looks_like_code(lines: List[str]) -> bool:
    """SQL scripts have long column lists, so keyword density is low: 5+ keyword lines and >8% is enough
    when the text also has a SELECT and a FROM."""
    blob = "\n".join(lines[:4000]).lower()
    if re.search(r"\b(insert\s+into|create\s+(or\s+replace\s+)?(view|table)|merge\s+into)\b", blob) and re.search(r"\bselect\b", blob):
        return True            # a DDL/DML script, however short
    if len(lines) < 8:
        return False
    hits = sum(1 for ln in lines if SQL_KEYWORDS.search(ln) or ln.strip().startswith(("--", "/*", "*/")))
    return hits >= 5 and hits / max(1, len(lines)) > 0.08 and ("select" in blob and "from" in blob)


def _xlsx_parts(path: Path) -> List[Dict[str, Any]]:
    import warnings
    from openpyxl import load_workbook
    warnings.filterwarnings("ignore", module="openpyxl")
    wb = load_workbook(str(path), read_only=True, data_only=True)
    parts: List[Dict[str, Any]] = []
    for si, ws in enumerate(wb.worksheets):
        if si >= MAX_PARTS:
            break
        raw: List[List[Any]] = []
        for r in ws.iter_rows(values_only=True, max_row=MAX_TABLE_ROWS + 20, max_col=MAX_TABLE_COLS):
            vals = [(_clean(v)) for v in r]
            if any(v is not None for v in vals):
                raw.append(vals)
        pid = f"p{si + 1}"
        if not raw:
            parts.append({"id": pid, "kind": "text", "title": ws.title, "content": "(empty sheet)", "chars": 13})
            continue
        widths = [sum(v is not None for v in r) for r in raw]
        # code sheet: almost every row has one populated cell and the text reads like SQL
        single = sum(1 for w in widths if w == 1)
        if single / len(raw) > 0.85:
            lines = [" ".join(str(v) for v in r if v is not None) for r in raw]
            if _looks_like_code(lines):
                parts.append(_text_part(pid, ws.title, "\n".join(lines), "code")); continue
            parts.append(_text_part(pid, ws.title, "\n".join(lines), "text")); continue
        # table sheet: header = first row among the first 10 that is about as wide as the widest
        head = 0
        target = max(2, int(max(widths[:10]) * 0.6))
        for i, w in enumerate(widths[:10]):
            if w >= target:
                head = i; break
        notes = [" ".join(str(v) for v in r if v is not None) for r in raw[:head]]
        header = raw[head]
        body = raw[head + 1:]
        # drop trailing all-empty columns (openpyxl pads rows to the sheet's max column)
        hlast = max((j for j, v in enumerate(header) if v is not None), default=-1) + 1
        blast = max([max((j for j, v in enumerate(r) if v is not None), default=-1) + 1 for r in body] or [0])
        last = max(1, hlast, min(blast, hlast + 3))
        parts.append(_table_part(pid, ws.title, [("" if v is None else str(v)) for v in header[:last]], [r[:last] for r in body],
                                 " / ".join(notes)[:300]))
    wb.close()
    return parts


def _clean(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, str):
        s = v.replace("\x00", "").replace("_x000d_", "\n").replace("_x000D_", "\n").strip()
        return s if s else None
    if hasattr(v, "isoformat"):
        return v.isoformat(sep=" ")[:19]
    return v


def _docx_parts(path: Path) -> List[Dict[str, Any]]:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    d = docx.Document(str(path))
    parts: List[Dict[str, Any]] = []
    section_title, buf = "Front matter", []
    tcount = 0

    def flush() -> None:
        text = "\n".join(buf).strip()
        if text:
            parts.append(_text_part(f"p{len(parts) + 1}", section_title, text))
        buf.clear()

    body = d.element.body
    for child in body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, d)
            txt = p.text.strip()
            if not txt:
                continue
            style = (p.style.name if p.style is not None else "") or ""
            if style.lower().startswith(("heading", "title")) and not style.lower().startswith("toc"):
                flush()
                section_title = re.sub(r"^[\d.\s\t]+", "", txt)[:120] or txt[:120]
                buf.append(f"# {txt}")
            elif style.lower().startswith("toc"):
                continue
            else:
                buf.append(txt)
        elif tag == "tbl":
            t = Table(child, d)
            rows = [[c.text.strip().replace("\n", " ") for c in r.cells] for r in t.rows]
            rows = [r for r in rows if any(r)]
            if not rows:
                continue
            tcount += 1
            flush()
            header, body_rows = rows[0], rows[1:]
            # merged cells repeat the same text; collapse duplicates in the header row
            dedup: List[str] = []
            for c in header:
                if not dedup or dedup[-1] != c:
                    dedup.append(c)
            if len(dedup) == len(header):
                parts.append(_table_part(f"p{len(parts) + 1}", f"{section_title}: table {tcount}", header, body_rows))
            else:
                parts.append(_table_part(f"p{len(parts) + 1}", f"{section_title}: table {tcount}", header, body_rows, "merged header cells"))
        if len(parts) >= MAX_PARTS:
            break
    flush()
    parts = _merge_small_text_parts(parts)
    imgs = len(d.inline_shapes)
    if imgs:
        parts.append({"id": f"p{len(parts) + 1}", "kind": "text", "title": "Embedded images", "chars": 60,
                      "content": f"The document embeds {imgs} image(s) (diagrams/screenshots); they are not readable as text."})
    return parts


def _merge_small_text_parts(parts: List[Dict[str, Any]], min_chars: int = 600) -> List[Dict[str, Any]]:
    """Consecutive short text sections (a heading with one line under it) merge into one part; tables stay separate."""
    out: List[Dict[str, Any]] = []
    for p in parts:
        if p["kind"] == "text" and out and out[-1]["kind"] == "text" and (out[-1]["chars"] < min_chars or p["chars"] < min_chars):
            prev = out[-1]
            prev["content"] = prev["content"] + "\n\n" + p["content"]
            prev["chars"] = len(prev["content"])
            if prev["chars"] > min_chars * 4:
                prev["title"] = prev["title"] if len(prev["title"]) > 60 else f"{prev['title']} … {p['title']}"[:120]
            continue
        out.append(p)
    for i, p in enumerate(out):
        p["id"] = f"p{i + 1}"
    return out


def _pdf_parts(path: Path) -> List[Dict[str, Any]]:
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    parts: List[Dict[str, Any]] = []
    n = len(reader.pages)
    group = 1 if n <= 40 else (5 if n <= 200 else 20)
    for start in range(0, n, group):
        texts = []
        for i in range(start, min(n, start + group)):
            try:
                texts.append(f"--- page {i + 1} ---\n{reader.pages[i].extract_text() or ''}")
            except Exception:  # noqa: BLE001
                texts.append(f"--- page {i + 1} --- (unreadable)")
        title = f"page {start + 1}" if group == 1 else f"pages {start + 1}-{min(n, start + group)}"
        parts.append(_text_part(f"p{len(parts) + 1}", title, "\n".join(texts)))
        if len(parts) >= MAX_PARTS:
            break
    return parts


def _csv_parts(path: Path, ext: str) -> List[Dict[str, Any]]:
    import csv
    text = path.read_bytes().decode("utf-8-sig", errors="replace")
    if ext == "tsv":
        dialect = csv.excel_tab
    else:
        try:
            dialect = csv.Sniffer().sniff(text[:5000], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
    rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    if not rows:
        return [_text_part("p1", path.name, text)]
    return [_table_part("p1", path.name, rows[0], [[_num(c) for c in r] for r in rows[1:]])]


def _num(x: str) -> Any:
    t = (x or "").strip()
    if t == "":
        return None
    u = t.replace(",", "")
    try:
        return int(u) if re.fullmatch(r"-?\d+", u) else (float(u) if re.fullmatch(r"-?\d*\.\d+(e-?\d+)?", u, re.I) else t)
    except ValueError:
        return t


# --------------------------------------------------------------------------- #
# Entities and SQL statements
# --------------------------------------------------------------------------- #

def extract_entities(text: str, file_name: str = "") -> Dict[str, List[str]]:
    # tables: schema.table names in FROM / JOIN / INTO / TABLE position (aliases like swodf.col never qualify)
    tables: Dict[str, int] = {}
    for m in re.finditer(r"\b(?:from|join|into|update|table|using|on\s+table|on\s+column)\s+(" + IDENT + r")\.(" + IDENT + r")\b", _strip_comments(text[:2_000_000]), re.I):
        sch, tab = m.group(1).lower(), m.group(2).lower()
        if sch in STOP_SCHEMAS or len(sch) < 2 or tab.isdigit():
            continue
        key = f"{sch}.{tab}"
        tables[key] = tables.get(key, 0) + 1
    # also bare schema.table mentions in prose when the same pair appears at least twice (mapping sheets list sources this way)
    prose: Dict[str, int] = {}
    for m in TABLE_REF.finditer(text[:2_000_000]):
        sch, tab = m.group(1).lower(), m.group(2).lower()
        key = f"{sch}.{tab}"
        if key in tables or sch in STOP_SCHEMAS or len(sch) < 3 or len(tab) < 4 or tab.isdigit():
            continue
        if key.endswith(tuple(f".{e}" for e in ("txt", "docx", "xlsx", "csv", "sql", "pdf", "zip", "jpg", "png", "py", "json"))):
            continue
        prose[key] = prose.get(key, 0) + 1
    for key, n in prose.items():
        if key.split(".")[1].endswith(("_fact", "_dim", "_stg", "_vw", "_rpt", "_tbl", "_lkp", "_hist", "_snapshot", "_log", "_ctl")) or n >= 4:
            tables[key] = 0
    ranked = [k for k, n in sorted(tables.items(), key=lambda kv: -kv[1])][:150]
    change_ids = sorted({re.sub(r"[\s\-_#:]+", "", m.group(1)).upper() for m in CHANGE_ID.finditer(text)})
    versions = sorted({m.group(1) for m in VERSION.finditer(text + " " + file_name)}, key=lambda v: [int(x) for x in v.split(".")])
    dates = []
    for m in DATE.finditer(text):
        if m.group(1) not in dates:
            dates.append(m.group(1))
        if len(dates) >= 40:
            break
    cols = sorted({c for c in re.findall(r"\b([A-Z][A-Z0-9]+(?:_[A-Z0-9]+){1,6})\b", text[:1_000_000])
                   if not c.startswith(("BIDAY", "CHGID")) and len(c) <= 40})[:400]
    return {"tables": ranked[:120], "columns": cols, "change_ids": change_ids[:60], "versions": versions[:30], "dates": dates}


_STMT_SPLIT = re.compile(r";\s*(?:\n|$)")     # legacy; use split_statements()


def split_statements(text: str) -> List[str]:
    """Split SQL text on ';' outside comments and string literals (a ';' at the end of a '--' comment line
    inside a 50 KB view must not cut the statement). Comments stay with their statement."""
    out: List[str] = []
    buf: List[str] = []
    i, n = 0, len(text)
    in_line = in_block = in_str = False
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_line:
            buf.append(ch)
            if ch == "\n":
                in_line = False
        elif in_block:
            buf.append(ch)
            if ch == "*" and nxt == "/":
                buf.append(nxt); i += 1; in_block = False
        elif in_str:
            buf.append(ch)
            if ch == "'":
                if nxt == "'":
                    buf.append(nxt); i += 1
                else:
                    in_str = False
        else:
            if ch == "-" and nxt == "-":
                in_line = True; buf.append(ch)
            elif ch == "/" and nxt == "*":
                in_block = True; buf.append(ch)
            elif ch == "'":
                in_str = True; buf.append(ch)
            elif ch == ";":
                out.append("".join(buf)); buf = []
            elif ch == "/" and (not buf or "".join(buf).strip() == "") and (nxt == "\n" or nxt == ""):
                pass            # SQL*Plus statement terminator on its own line
            else:
                buf.append(ch)
        i += 1
    if "".join(buf).strip():
        out.append("".join(buf))
    return [x for x in out if len(_strip_comments(x).strip()) >= 12]


def _sql_statements(parts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for p in parts:
        if p["kind"] != "code":
            continue
        text = p.get("content") or ""
        if not SQL_KEYWORDS.search(text):
            continue
        for i, raw in enumerate(split_statements(text)):
            stmt = _strip_comments(raw).strip()
            kind, target = classify_sql(stmt)
            if kind == "other" and not SQL_KEYWORDS.search(stmt):
                continue
            tables = referenced_tables(stmt)
            out.append({"part": p["id"], "n": len(out) + 1, "kind": kind, "target": target, "tables": tables, "chars": len(stmt),
                        "head": re.sub(r"\s+", " ", stmt[:140])})
            if len(out) >= 400:
                return out
    return out


def _strip_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"--[^\n]*", " ", sql)


def classify_sql(stmt: str) -> Tuple[str, Optional[str]]:
    s = stmt.lstrip().lower()
    m = re.match(r"(create\s+(?:or\s+replace\s+)?(?:global\s+temporary\s+)?(table|view|materialized\s+view|index|sequence|procedure|function|package|trigger))\s+(?:if\s+not\s+exists\s+)?((?:" + IDENT + r"\.)?" + IDENT + ")", s, re.I)
    if m:
        return f"create_{m.group(2).replace(' ', '_')}", m.group(3)
    for kw, kind in (("insert into", "insert"), ("merge into", "merge"), ("update", "update"), ("delete from", "delete"),
                     ("truncate table", "truncate"), ("drop table", "drop_table"), ("drop view", "drop_view"), ("alter table", "alter_table"),
                     ("comment on", "comment"), ("grant", "grant")):
        if s.startswith(kw):
            m2 = re.match(re.escape(kw) + r"\s+((?:" + IDENT + r"\.)?" + IDENT + ")", s, re.I)
            return kind, (m2.group(1) if m2 else None)
    if s.startswith(("select", "with")):
        return "select", None
    return "other", None


def referenced_tables(sql: str) -> List[str]:
    """schema.table names after FROM/JOIN/INTO/UPDATE/TABLE (deduplicated, lowercase); CTE names excluded."""
    s = _strip_comments(sql)
    ctes = {m.group(1).lower() for m in re.finditer(r"(?:with|,)\s*(" + IDENT + r")\s+as\s*\(", s, re.I)}
    found: List[str] = []
    for m in re.finditer(r"\b(?:from|join|into|update|table|using)\s+((?:" + IDENT + r"\.)?" + IDENT + r")", s, re.I):
        name = m.group(1).lower()
        if name in ctes or name in ("dual", "select", "lateral", "table", "only"):
            continue
        if name not in found:
            found.append(name)
    return found[:80]


# --------------------------------------------------------------------------- #
# DDL parsing (CREATE TABLE text -> columns)
# --------------------------------------------------------------------------- #

def parse_ddl(sql: str) -> List[Dict[str, Any]]:
    """[{"table", "columns": [{"name", "type", "nullable"}], "primary_key": [...], "comment", "column_comments": {}}]"""
    out: List[Dict[str, Any]] = []
    text = _strip_comments(sql)
    for m in re.finditer(r"create\s+table\s+((?:" + IDENT + r"\.)?" + IDENT + r")\s*\((.*?)\)\s*(?:;|$|tablespace|partition|organization)", text, re.I | re.S):
        name, body = m.group(1).lower(), m.group(2)
        cols, pk = [], []
        depth, cur, items = 0, "", []
        for ch in body:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            if ch == "," and depth == 0:
                items.append(cur); cur = ""
            else:
                cur += ch
        if cur.strip():
            items.append(cur)
        for it in items:
            it = it.strip()
            pm = re.search(r"primary\s+key\s*\(([^)]*)\)", it, re.I)
            if pm:
                pk = [c.strip().lower() for c in pm.group(1).split(",")]
                continue
            cm = re.match(r"(" + IDENT + r")\s+([A-Za-z0-9_]+(?:\s*\([^)]*\))?)(.*)$", it, re.S)
            if cm and cm.group(1).lower() not in ("constraint", "primary", "unique", "foreign", "check"):
                cols.append({"name": cm.group(1).lower(), "type": re.sub(r"\s+", "", cm.group(2)).upper(),
                             "nullable": "not null" not in cm.group(3).lower()})
        out.append({"table": name, "columns": cols, "primary_key": pk, "column_count": len(cols)})
    comments: Dict[str, Dict[str, str]] = {}
    for m in re.finditer(r"comment\s+on\s+column\s+((?:" + IDENT + r"\.)?" + IDENT + r")\.(" + IDENT + r")\s+is\s+'((?:[^']|'')*)'", sql, re.I | re.S):
        comments.setdefault(m.group(1).lower(), {})[m.group(2).lower()] = m.group(3).replace("''", "'").strip()
    tcomments = {m.group(1).lower(): m.group(2).replace("''", "'").strip()
                 for m in re.finditer(r"comment\s+on\s+table\s+((?:" + IDENT + r"\.)?" + IDENT + r")\s+is\s+'((?:[^']|'')*)'", sql, re.I | re.S)}
    for t in out:
        t["comment"] = tcomments.get(t["table"], "")
        cc = comments.get(t["table"], {})
        for c in t["columns"]:
            c["comment"] = cc.get(c["name"], "")
    return out
