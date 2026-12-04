"""
What a generated file REALLY contains, read back from its bytes (never from the request that produced it).

  manifest(kind, data)                         sheets / rows x columns / formulas / native charts / conditional formats for xlsx; the cheap, reliable counts
                                               for docx, pptx, pdf, html, csv, zip and text
  with_request(m, kind, content, charts_requested, chart_problems)
                                               adds charts_requested, charts_written and plain-word `warnings` when what was asked and what was
                                               written differ (a "charts" key inside a sheet, a sheet named Charts with no chart, a chart whose dataset
                                               does not exist)
  summary(m)                                   one line for a status / tool summary
  claim_findings(answer, files)                the deterministic check: the answer says "a Charts sheet", "3 charts", "5 sheets" about a file of this run
                                               and the manifest disagrees

Pure functions over bytes and text: no database, no runner state, no network. Both engines use it (the Data Analysis Agent's create_file / file_info and
Spectrum's write_report / file_info), and so do the critics that run after an answer.

A real run wrote "The charts were written to a Charts sheet" about a workbook that held no chart at all, and then "no tool here reads a generated workbook
back". The tool result now carries this manifest and file_info reads any file of the conversation back.
"""
from __future__ import annotations

import html as _html
import io
import json
import posixpath
import re
import zipfile
from typing import Any, Dict, List, Optional, Tuple

MAX_SHEETS = 40
MAX_PART_BYTES = 80 * 1024 * 1024          # one zip member read into memory at most
_ATTR = re.compile(r'([\w:.-]+)\s*=\s*"([^"]*)"')
_TAG = lambda name: re.compile(r"<(?:\w+:)?" + name + r"\b([^>]*)>")           # noqa: E731 - a tag with any namespace prefix
_NUM_WORDS = {"no": 0, "zero": 0, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
              "eleven": 11, "twelve": 12}


def _attrs(s: str) -> Dict[str, str]:
    return {k: _html.unescape(v) for k, v in _ATTR.findall(s or "")}


def _read(z: zipfile.ZipFile, name: str) -> str:
    try:
        info = z.getinfo(name)
    except KeyError:
        return ""
    if info.file_size > MAX_PART_BYTES:
        return ""
    return z.read(name).decode("utf-8", "replace")


def _rels(z: zipfile.ZipFile, part: str) -> Dict[str, Dict[str, str]]:
    """Relationship id -> {target (resolved zip path), type (last path element)} for one part."""
    d, b = posixpath.split(part)
    out: Dict[str, Dict[str, str]] = {}
    for m in _TAG("Relationship").finditer(_read(z, posixpath.join(d, "_rels", b + ".rels"))):
        a = _attrs(m.group(1))
        tgt = a.get("Target") or ""
        if a.get("TargetMode") == "External":
            continue
        path = tgt.lstrip("/") if tgt.startswith("/") else posixpath.normpath(posixpath.join(d, tgt))
        out[a.get("Id") or ""] = {"target": path, "type": (a.get("Type") or "").rsplit("/", 1)[-1]}
    return out


def _col_no(ref: str) -> int:
    n = 0
    for ch in re.sub(r"[^A-Za-z]", "", ref).upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def _dimension(xml: str) -> Tuple[int, int]:
    """(rows, columns) of the used range of one worksheet."""
    m = _TAG("dimension").search(xml[:4000])
    ref = _attrs(m.group(1)).get("ref", "") if m else ""
    mm = re.match(r"^\$?([A-Za-z]+)\$?(\d+)(?::\$?([A-Za-z]+)\$?(\d+))?$", ref)
    if mm and mm.group(3):
        return int(mm.group(4)) - int(mm.group(2)) + 1, _col_no(mm.group(3)) - _col_no(mm.group(1)) + 1
    rows = len(re.findall(r"<(?:\w+:)?row\b", xml))
    if not rows:
        return 0, 0
    cols = 0
    for r in re.finditer(r"<(?:\w+:)?c\b[^>]*\br=\"([A-Za-z]+)\d+\"", xml[:2_000_000]):
        cols = max(cols, _col_no(r.group(1)))
    return rows, cols or 1


def _chart_info(z: zipfile.ZipFile, path: str) -> Dict[str, Any]:
    xml = _read(z, path)
    kinds = [k for k in dict.fromkeys(re.findall(r"<(?:\w+:)?(\w+Chart)\b", xml)) if k != "plotVisOnly"]
    title = ""
    t = re.search(r"<(?:\w+:)?title\b.*?</(?:\w+:)?title>", xml, re.S)
    if t:
        title = _html.unescape("".join(re.findall(r"<(?:\w+:)?t\b[^>]*>([^<]*)</", t.group(0)))).strip()
    return {"title": title[:120], "type": "+".join(k[:-5] for k in kinds)[:60] or "chart", "series": len(re.findall(r"<(?:\w+:)?ser\b", xml))}


def _xlsx(data: bytes) -> Dict[str, Any]:
    z = zipfile.ZipFile(io.BytesIO(data))
    wb_rels = _rels(z, "xl/workbook.xml")
    sheets: List[Dict[str, Any]] = []
    totals = {"formulas": 0, "charts": 0, "images": 0, "conditional_formats": 0, "tables": 0}
    all_sheets = list(_TAG("sheet").finditer(_read(z, "xl/workbook.xml")))
    for m in all_sheets[:MAX_SHEETS]:
        a = _attrs(m.group(1))
        rel = wb_rels.get(a.get("r:id") or a.get("id") or "", {})
        path = rel.get("target") or ""
        sh: Dict[str, Any] = {"name": a.get("name") or "", "rows": 0, "columns": 0, "formulas": 0, "charts": 0, "images": 0, "conditional_formats": 0}
        if a.get("state") in ("hidden", "veryHidden"):
            sh["hidden"] = True
        xml = _read(z, path) if path else ""
        chart_parts: List[str] = []
        if rel.get("type") == "chartsheet":
            sh["chartsheet"] = True
        else:
            sh["rows"], sh["columns"] = _dimension(xml)
            sh["formulas"] = len(re.findall(r"<(?:\w+:)?f[\s>/]", xml))
            sh["conditional_formats"] = len(re.findall(r"<(?:\w+:)?conditionalFormatting\b", xml))
            n_tables = len(re.findall(r"<(?:\w+:)?tablePart\b", xml))
            if n_tables:
                sh["tables"] = n_tables
                totals["tables"] += n_tables
            if sh["conditional_formats"]:
                scales = len(re.findall(r"<(?:\w+:)?colorScale\b", xml))
                if scales:
                    sh["color_scales"] = scales
        for rid, r in _rels(z, path).items() if path else []:
            if r["type"] != "drawing":
                continue
            dxml = _read(z, r["target"])
            sh["images"] += len(re.findall(r"<(?:\w+:)?pic\b", dxml))
            for cr in _rels(z, r["target"]).values():
                if cr["type"] == "chart":
                    chart_parts.append(cr["target"])
        sh["charts"] = len(chart_parts)
        if chart_parts:
            sh["chart_list"] = [_chart_info(z, p) for p in chart_parts[:12]]
        for k in ("formulas", "charts", "images", "conditional_formats"):
            totals[k] += sh[k]
        sheets.append(sh)
    out: Dict[str, Any] = {"kind": "xlsx", "sheet_count": len(all_sheets), "sheets": sheets, **totals}
    if len(all_sheets) > MAX_SHEETS:
        out["note"] = f"the first {MAX_SHEETS} of {len(all_sheets)} sheets are listed"
    return out


def _docx(data: bytes) -> Dict[str, Any]:
    z = zipfile.ZipFile(io.BytesIO(data))
    xml = _read(z, "word/document.xml")
    names = z.namelist()
    heads = re.findall(r"<w:pStyle\b[^>]*w:val=\"(?:Heading|Title)[^\"]*\"", xml)
    out: Dict[str, Any] = {"kind": "docx", "paragraphs": len(re.findall(r"<w:p[\s>]", xml)), "headings": len(heads), "tables": len(re.findall(r"<w:tbl>", xml)),
                           "images": len(re.findall(r"<(?:\w+:)?pic\b", xml)), "charts": sum(1 for n in names if re.match(r"word/charts/chart\d+\.xml$", n)),
                           "sections": max(1, len(re.findall(r"<w:sectPr\b", xml))), "tracked_changes": len(re.findall(r"<w:(?:ins|del)\b", xml))}
    app = _read(z, "docProps/app.xml")
    m = re.search(r"<Pages>(\d+)</Pages>", app)
    if m and int(m.group(1)) > 0:
        out["pages_recorded"] = int(m.group(1))                      # what the writing program recorded; Word recounts on open
    return out


def _pptx(data: bytes) -> Dict[str, Any]:
    z = zipfile.ZipFile(io.BytesIO(data))
    names = z.namelist()
    slides = sorted((n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=lambda n: int(re.findall(r"\d+", n)[-1]))
    tables = images = charts = 0
    for n in slides:
        xml = _read(z, n)
        tables += len(re.findall(r"<a:tbl>", xml))
        images += len(re.findall(r"<p:pic\b", xml))
        charts += sum(1 for r in _rels(z, n).values() if r["type"] == "chart")
    return {"kind": "pptx", "slides": len(slides), "tables": tables, "images": images, "charts": charts}


def _pdf(data: bytes) -> Dict[str, Any]:
    out: Dict[str, Any] = {"kind": "pdf"}
    try:
        from pypdf import PdfReader
        rd = PdfReader(io.BytesIO(data))
        out["pages"] = len(rd.pages)
        images = 0
        for p in rd.pages[:200]:
            try:
                xo = (p.get("/Resources") or {}).get("/XObject") or {}
                images += sum(1 for k in xo if (xo[k].get("/Subtype") if hasattr(xo[k], "get") else None) == "/Image")
            except Exception:  # noqa: BLE001
                continue
        out["images"] = images
    except Exception:  # noqa: BLE001 - no reader or an unusual file: count the page objects
        out["pages"] = len(re.findall(rb"/Type\s*/Page(?![s\w])", data))
        out["images"] = len(re.findall(rb"/Subtype\s*/Image\b", data))
    return out


def _html_m(data: bytes) -> Dict[str, Any]:
    t = data.decode("utf-8", "replace")
    charts = len(re.findall(r"echarts\.init\s*\(", t)) or len(re.findall(r"data-chart\b|class=\"[^\"]*\bchart\b", t))
    return {"kind": "html", "sections": len(re.findall(r"<h[12]\b", t, re.I)), "headings": len(re.findall(r"<h[1-6]\b", t, re.I)), "tables": len(re.findall(r"<table\b", t, re.I)),
            "images": len(re.findall(r"<img\b", t, re.I)), "svg": len(re.findall(r"<svg\b", t, re.I)), "canvas": len(re.findall(r"<canvas\b", t, re.I)), "charts": charts,
            "scripts": len(re.findall(r"<script\b", t, re.I))}


def _csv(data: bytes) -> Dict[str, Any]:
    import csv
    t = data.decode("utf-8", "replace")
    rows = cols = 0
    for r in csv.reader(io.StringIO(t)):
        rows += 1
        cols = max(cols, len(r))
    return {"kind": "csv", "rows": max(0, rows - 1), "columns": cols, "header_row": bool(rows)}


def _zip(data: bytes) -> Dict[str, Any]:
    z = zipfile.ZipFile(io.BytesIO(data))
    names = [i.filename for i in z.infolist() if not i.is_dir()]
    return {"kind": "zip", "files": len(names), "names": names[:60]}


_READERS = {"xlsx": _xlsx, "xlsm": _xlsx, "docx": _docx, "pptx": _pptx, "pdf": _pdf, "html": _html_m, "htm": _html_m, "csv": _csv, "zip": _zip}


def manifest(kind: str, data: bytes) -> Dict[str, Any]:
    """What is in these bytes. Never raises: an unreadable file says so in `error`."""
    kind = (kind or "").lower().strip(".")
    out: Dict[str, Any]
    try:
        if kind in _READERS:
            out = _READERS[kind](data)
        elif kind in ("png", "jpeg", "jpg", "svg", "gif", "webp"):
            out = {"kind": kind, "image": True}
        else:
            t = data[:4_000_000].decode("utf-8", "replace")
            out = {"kind": kind or "file", "lines": t.count("\n") + (1 if t and not t.endswith("\n") else 0), "characters": len(t)}
            if kind == "md":
                out["headings"] = len(re.findall(r"^#{1,6}\s", t, re.M))
                out["tables"] = len(re.findall(r"^\|?\s*:?-{3,}:?\s*\|", t, re.M))
    except Exception as exc:  # noqa: BLE001
        out = {"kind": kind or "file", "error": f"the file could not be read back: {type(exc).__name__}: {str(exc)[:160]}"}
    out["size_bytes"] = len(data)
    out["read_back"] = True
    return out


def manifest_of_path(path: str, kind: str = "") -> Dict[str, Any]:
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        return {"kind": kind or "file", "error": f"the file is not on disk any more ({type(exc).__name__}); build it again", "read_back": False}
    return manifest(kind or str(path).rsplit(".", 1)[-1], data)


# --------------------------------------------------------------------------- #
# Asked versus written
# --------------------------------------------------------------------------- #

_CHARTISH_KEYS = ("charts", "chart", "graphs", "graph", "visuals", "plots", "plot", "figures")
CHARTS_HINT = ("Native charts are not part of `content`: pass them in the separate `charts` argument as a JSON list of chart specs "
               "(the render_chart format, {\"dataset\": name} allowed) and build the file again.")


def _load(content: Any) -> Any:
    if isinstance(content, str):
        t = content.strip()
        if t[:1] in "{[":
            try:
                return json.loads(t)
            except ValueError:
                return None
        return None
    return content


def ignored_chart_keys(content: Any) -> List[str]:
    """Where the request carried chart-like keys the workbook renderer does not read: 'content.charts', 'sheets[2] (Trend).chart'."""
    data = _load(content)
    out: List[str] = []
    if isinstance(data, list):
        data = {"sheets": data}
    if not isinstance(data, dict):
        return out
    for k in _CHARTISH_KEYS:
        if data.get(k):
            out.append(f"content.{k}")
    for i, sh in enumerate(data.get("sheets") or [] if isinstance(data.get("sheets"), list) else []):
        if isinstance(sh, dict):
            for k in _CHARTISH_KEYS:
                if sh.get(k):
                    out.append(f"sheets[{i}] ({sh.get('name') or sh.get('title') or 'unnamed'}).{k}")
    return out


def formula_like_cells(content: Any) -> int:
    """Cells of the requested workbook content that start with '=' (what a model writes when it means a formula)."""
    data = _load(content)
    if isinstance(data, list):
        data = {"sheets": data}
    if not isinstance(data, dict):
        return 0
    n = 0
    for sh in (data.get("sheets") if isinstance(data.get("sheets"), list) else [data]):
        rows = sh.get("rows") or sh.get("data") or sh.get("records") or [] if isinstance(sh, dict) else []
        for r in rows[:20000] if isinstance(rows, list) else []:
            for v in (r.values() if isinstance(r, dict) else r if isinstance(r, list) else []):
                if isinstance(v, str) and v.startswith("=") and len(v) > 1:
                    n += 1
    return n


def charts_written(m: Dict[str, Any]) -> int:
    """Charts a reader would see: native charts, plus pictures and colour-scaled matrices on the renderer's own Charts sheet (how a chart type Excel has
    no native form for is drawn). For the other kinds, the charts / images the file holds."""
    if m.get("kind") == "xlsx":
        n = int(m.get("charts") or 0)
        for sh in m.get("sheets") or []:
            if str(sh.get("name") or "").lower().startswith("charts"):
                n += int(sh.get("images") or 0) + int(sh.get("color_scales") or 0)
        return n
    if m.get("kind") == "html":
        return max(int(m.get("charts") or 0), 0) or int(m.get("svg") or 0) + int(m.get("canvas") or 0) + int(m.get("images") or 0)
    if m.get("kind") in ("docx", "pptx", "pdf"):
        return int(m.get("charts") or 0) + int(m.get("images") or 0)
    return 0


def with_request(m: Dict[str, Any], kind: str, content: Any = None, charts_requested: int = 0, chart_problems: Optional[List[str]] = None) -> Dict[str, Any]:
    """The manifest plus what was asked: charts_requested, charts_written and `warnings` in plain words when they differ."""
    out = dict(m)
    kind = (kind or "").lower()
    warnings: List[str] = list(out.get("warnings") or [])
    if kind in ("xlsx", "pdf", "docx", "html", "pptx"):
        written = charts_written(out)
        out["charts_requested"], out["charts_written"] = int(charts_requested or 0), written
        if kind == "xlsx":
            out["native_charts"] = int(out.get("charts") or 0)
        for p in chart_problems or []:
            warnings.append(str(p)[:300])
        if charts_requested and written < charts_requested:
            warnings.append(f"{charts_requested} chart{'s' if charts_requested != 1 else ''} requested but {written} written to the file. Do not tell the person the missing "
                            f"chart{'s are' if charts_requested - written != 1 else ' is'} in the file; fix the spec and build the file again, or say plainly that it is missing.")
        if kind == "xlsx":
            ignored = ignored_chart_keys(content)
            if ignored:
                warnings.append(f"Chart definitions inside the content were IGNORED ({', '.join(ignored[:4])}): no chart was drawn from them. " + CHARTS_HINT)
            native = int(out.get("charts") or 0)
            for sh in out.get("sheets") or []:
                nm = str(sh.get("name") or "")
                if re.match(r"^(charts?|graphs?|visuals?|plots?)\b", nm, re.I) and not sh.get("chartsheet") and not (sh.get("charts") or sh.get("images") or sh.get("color_scales")):
                    warnings.append(f"The sheet named '{nm}' holds NO chart (only cells: {sh.get('rows')} rows x {sh.get('columns')} columns). The workbook has {native} native "
                                    f"chart{'s' if native != 1 else ''} in all. " + CHARTS_HINT)
            typed = formula_like_cells(content)
            if typed and int(out.get("formulas") or 0) < typed:
                warnings.append(f"{typed} cell{'s' if typed != 1 else ''} in the content start with \"=\" but the workbook holds {int(out.get('formulas') or 0)} formulas: such cells are written as "
                                "TEXT: only plain calculations over cells of this workbook (SUM, ROUND, IF, IFERROR, AVERAGE ...) become live formulas. Do not tell the person those cells are live formulas; fix the formula or write the numbers.")
    if out.get("error"):
        warnings.append(str(out["error"]))
    if warnings:
        out["warnings"] = list(dict.fromkeys(warnings))[:8]
    return out


def summary(m: Dict[str, Any]) -> str:
    """One line: 'xlsx: 3 sheets (Summary 12x4, Detail 400x9, Charts), 2 native charts, 14 formulas'."""
    k = m.get("kind")
    if m.get("error"):
        return f"{k}: {m['error']}"
    if k == "xlsx":
        parts = []
        for sh in (m.get("sheets") or [])[:8]:
            if sh.get("hidden"):
                continue
            parts.append(f"{sh.get('name')} {sh.get('rows')}x{sh.get('columns')}" + (f" +{sh['charts']} chart{'s' if sh['charts'] != 1 else ''}" if sh.get("charts") else ""))
        n = int(m.get("sheet_count") or 0)
        c = int(m.get("charts") or 0)
        return (f"xlsx: {n} sheet{'s' if n != 1 else ''} ({', '.join(parts)}), {c} native chart{'s' if c != 1 else ''}, {m.get('formulas') or 0} formula{'s' if (m.get('formulas') or 0) != 1 else ''}"
                + (f", {m['conditional_formats']} conditional format{'s' if m['conditional_formats'] != 1 else ''}" if m.get("conditional_formats") else ""))
    if k == "docx":
        return f"docx: {m.get('headings', 0)} headings, {m.get('tables', 0)} tables, {m.get('images', 0)} images"
    if k == "pptx":
        return f"pptx: {m.get('slides', 0)} slides, {m.get('tables', 0)} tables, {m.get('images', 0)} images, {m.get('charts', 0)} charts"
    if k == "pdf":
        return f"pdf: {m.get('pages', 0)} pages, {m.get('images', 0)} images"
    if k == "html":
        return f"html: {m.get('sections', 0)} sections, {m.get('tables', 0)} tables, {m.get('charts', 0)} charts"
    if k == "csv":
        return f"csv: {m.get('rows', 0)} rows x {m.get('columns', 0)} columns"
    if k == "zip":
        return f"zip: {m.get('files', 0)} files"
    return f"{k}: {m.get('size_bytes', 0)} bytes"


# --------------------------------------------------------------------------- #
# The answer's claims about a file, checked against its manifest
# --------------------------------------------------------------------------- #

_N = r"(\d{1,3}|" + "|".join(k for k in _NUM_WORDS if k not in ("a", "an")) + r")"
_CLAIM_CHARTS_N = re.compile(r"\b" + _N + r"\s+(?:native\s+|excel\s+|embedded\s+)*(charts?|graphs?)\b", re.I)
_CLAIM_SHEETS_N = re.compile(r"\b" + _N + r"\s+(?:work)?(sheets?|tabs?)\b", re.I)
_CLAIM_SLIDES_N = re.compile(r"\b" + _N + r"\s+slides?\b", re.I)
_Q = r'(?:(?<!\w)"([^"\n]{1,31})"|(?<!\w)\'([^\'\n]{1,31})\'|`([^`\n]{1,31})`|\*\*([^*\n]{1,31})\*\*|“([^”\n]{1,31})”|‘([^’\n]{1,31})’)'
_SHEET_WORD = r"(?:work)?(?:sheet|tab)\b"
_CLAIM_SHEET_QUOTED = re.compile(_Q + r"\s+" + _SHEET_WORD + r"|\b" + _SHEET_WORD + r"\s+(?:named\s+|called\s+|titled\s+)?" + _Q, re.I)
_CLAIM_SHEET_BARE = re.compile(r"\b(?:[Aa]n?|[Tt]he)\s+([A-Z][\w&-]{1,30}(?:\s[A-Z][\w&-]{1,30})?)\s+(?:work)?(?:sheet|tab)\b")
_NOT_A_SHEET_NAME = {"excel", "google", "first", "second", "third", "last", "new", "same", "separate", "single", "hidden", "this", "that", "each", "every", "one", "summary sheet"}
_CLAIM_HAS_CHART = re.compile(r"\b(?:charts?|graphs?)\b[^.\n]{0,60}\b(?:(?:were|was|are|is|have been|has been)\s+(?:written|added|placed|included|embedded|drawn|built|put)|(?:on|in)\s+(?:the|a)\s+[\"'`*_]{0,3}charts?[\"'`*_]{0,3}\s+(?:sheet|tab))"
                              r"|\b(?:includes?|contains?|with|has|adds?|added|embedded|wrote)\b[^.\n]{0,40}\b(?:native\s+|excel\s+)?(?:charts?|graphs?)\b|\bnative (?:excel )?charts?\b", re.I)
_NEGATED = re.compile(r"\b(?:no|not|without|could not|couldn't|cannot|can't|unable|did not|didn't|does not|doesn't|missing|failed|instead of|rather than|n't|none|zero)\b", re.I)
_FILE_WORD = re.compile(r"\b(?:workbook|spreadsheet|excel|xlsx|file|deck|presentation|document|report)\b", re.I)


def _to_int(tok: str) -> Optional[int]:
    tok = tok.lower()
    return int(tok) if tok.isdigit() else _NUM_WORDS.get(tok)


def _sentences(text: str) -> List[str]:
    text = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    out: List[str] = []
    for para in re.split(r"\n+", text):
        out.extend(s.strip() for s in re.split(r"(?<=[.!?;])\s+", para) if s.strip())
    return out


def _finding(severity: str, code: str, text: str) -> Dict[str, Any]:
    return {"critic": "contract", "severity": severity, "code": code, "text": text[:400], "ask": None, "sql_index": None, "fixed": False}


def claim_findings(answer: str, files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Findings (critique.finding shape) for claims the answer makes about files of this run that their manifests contradict. A sentence is tied to a file
    when it names it, or when the run produced exactly one file of that kind; a negated sentence ("no chart could be added") is never a claim.
    severity block: a chart or a sheet that is claimed and does not exist. warn: a count that is off."""
    cand = [(str(f.get("file_name") or f.get("title") or ""), f["manifest"]) for f in files or []
            if isinstance(f, dict) and isinstance(f.get("manifest"), dict) and not f["manifest"].get("error")]
    latest: Dict[str, Tuple[str, Dict[str, Any]]] = {}
    for name, m in cand:                                               # a rebuild with the same name replaces the earlier build
        latest[name.lower() or f"#{len(latest)}"] = (name, m)
    cand = list(latest.values())
    if not cand or not (answer or "").strip():
        return []
    out: List[Dict[str, Any]] = []
    books = [(n, m) for n, m in cand if m.get("kind") == "xlsx"]
    decks = [(n, m) for n, m in cand if m.get("kind") == "pptx"]

    def target(sentence: str, pool: List[Tuple[str, Dict[str, Any]]]) -> Optional[Tuple[str, Dict[str, Any]]]:
        low = sentence.lower()
        named = [(n, m) for n, m in pool if n and (n.lower() in low or re.sub(r"\.[a-z0-9]{2,5}$", "", n.lower()) in low)]
        if len(named) == 1:
            return named[0]
        return pool[0] if len(pool) == 1 else None

    for s in _sentences(answer):
        if _NEGATED.search(s):
            continue
        low = s.lower()
        if books:
            hit = target(s, books)
            mentions_book = bool(_FILE_WORD.search(s)) or bool(re.search(r"\b(?:sheets?|tabs?)\b", low))
            if hit and mentions_book:
                name, m = hit
                real = [str(sh.get("name") or "") for sh in m.get("sheets") or []]
                visible = [str(sh.get("name") or "") for sh in m.get("sheets") or [] if not sh.get("hidden")]
                reals = {r.lower() for r in real}
                native, seen = int(m.get("charts") or 0), charts_written(m)
                for mm in _CLAIM_SHEETS_N.finditer(s):
                    n = _to_int(mm.group(1))
                    if n is not None and n not in (len(real), len(visible)) and len(real) <= MAX_SHEETS:
                        out.append(_finding("warn", "file_sheet_count", f"the answer says {name} has {n} {mm.group(2).lower()} but it has {len(visible)}: {', '.join(visible[:10])}"))
                names = [next((g for g in mm.groups() if g), "").strip() for mm in _CLAIM_SHEET_QUOTED.finditer(s)]
                names += [mm.group(1).strip() for mm in _CLAIM_SHEET_BARE.finditer(s) if mm.group(1).strip().lower() not in _NOT_A_SHEET_NAME]
                for nm in dict.fromkeys(n for n in names if n):
                    if len(real) > MAX_SHEETS:
                        break
                    if nm.lower() not in reals and not (len(nm) >= 25 and any(r.startswith(nm.lower()[:25]) for r in reals)):
                        out.append(_finding("block", "file_sheet_missing", f"the answer names a '{nm}' sheet in {name} but the workbook has no such sheet; its sheets are: {', '.join(visible[:10])}"))
                    elif nm.lower() in ("charts", "chart") and not seen:
                        out.append(_finding("block", "file_chart_missing", f"the answer says the charts are on the '{nm}' sheet of {name} but that sheet holds no chart; the workbook has {native} native charts"))
                for mm in _CLAIM_CHARTS_N.finditer(s):
                    n = _to_int(mm.group(1))
                    if n is None or n in (native, seen):
                        continue
                    sev = "block" if n > 0 and seen == 0 else "warn"
                    out.append(_finding(sev, "file_chart_count" if seen else "file_chart_missing", f"the answer says {name} has {n} {mm.group(2).lower()} but the workbook holds {native} native chart{'s' if native != 1 else ''}"
                                        + (f" ({seen} with pictures)" if seen != native else "")))
                if seen == 0 and _CLAIM_HAS_CHART.search(s) and not any(f["code"] == "file_chart_missing" for f in out):
                    out.append(_finding("block", "file_chart_missing", f"the answer says {name} contains a chart but the workbook holds no chart at all (0 native charts, 0 pictures); "
                                        "pass the chart specs in the `charts` argument and build it again, or remove the claim"))
        if decks:
            hit = target(s, decks)
            if hit:
                name, m = hit
                for mm in _CLAIM_SLIDES_N.finditer(s):
                    n = _to_int(mm.group(1))
                    if n is not None and n != int(m.get("slides") or 0):
                        out.append(_finding("warn", "file_slide_count", f"the answer says {name} has {n} slides but it has {m.get('slides')}"))
    seen_keys = set()
    uniq = []
    for f in out:
        if (f["code"], f["text"]) not in seen_keys:
            seen_keys.add((f["code"], f["text"]))
            uniq.append(f)
    return uniq[:8]
