"""Document quality harness: turn a real analysis (markdown fixture) into PDF, HTML, Word, Excel (the real build path, offline, no Claude: the converter path) and
PowerPoint (the export service), check the files mechanically, and render the pages to PNG so a person can LOOK at them.

  python backend/tools/render_check.py                      # every fixture in backend/tests/fixtures/analyses, files and PNGs in docs/screenshots-final/documents
  python backend/tools/render_check.py surcharge_rca.md      # one fixture
  python backend/tools/render_check.py --no-render           # checks only

The pytest wrapper is backend/daa_tests/test_document_quality.py. Needs pdftotext / pdftoppm / pdffonts (poppler); Chromium (playwright) for the HTML screenshots.
"""
from __future__ import annotations

import io
import itertools
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

BACKEND = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BACKEND), str(BACKEND / "daa_tests")]

FIXTURES = BACKEND / "tests" / "fixtures" / "analyses"
OUT_ROOT = BACKEND.parent / "docs" / "screenshots-final" / "documents"
FORMATS = ("pdf", "html", "docx", "xlsx")
LEAKS = ("Rewrite s", "TODO", "mermaid", "{verified", "{inferred", "{open", "<?", "undefined", "NaN", "None", "[object")


class Harness:
    """A stubbed conversation (no database, no Claude): the same stubs the DAA tool tests use."""

    _PATCHED = (("daa.datasets", "log_query"), ("daa.report", "_new_id"), ("daa.report", "_db_update"), ("daa.report", "record_build"),
                ("daa.filegen", "store_file"), ("daa.filegen", "get_file"), ("daa.queries", "load_result"))

    def __enter__(self) -> "Harness":
        return self

    def __exit__(self, *exc: Any) -> None:
        """Put every patched function back: the stubs must not leak into other tests."""
        import importlib
        for (mod, name), orig in self._orig.items():
            setattr(importlib.import_module(mod), name, orig)

    def __init__(self, tmp: Path):
        import importlib
        from conftest import make_config
        from daa import datasets, filegen, queries, report
        self._orig = {(m, n): getattr(importlib.import_module(m), n) for m, n in self._PATCHED}
        self.tmp = tmp
        self.cfg = make_config(tmp, report_table_max_rows=500)
        rids = itertools.count(1)
        fids = itertools.count(1)
        self.stored: Dict[int, Dict[str, Any]] = {}
        datasets.log_query = lambda *a, **k: 1
        report._new_id = lambda *a, **k: next(rids)
        report._db_update = lambda *a, **k: None

        def record_build(u, c, rep, files, warnings):
            rep["builds"].append({"built_at": 1, "formats": [f["kind"] for f in files], "files": files, "warnings": warnings})
            rep["status"] = "BUILT"
            report.save(u, c, rep)
        report.record_build = record_build

        def store(user_id, conversation_id, env, dbn, kind, file_name, data):
            fid = next(fids)
            p = tmp / f"out_{fid}_{filegen._safe_name(file_name, kind)}"
            p.write_bytes(data)
            self.stored[fid] = {"file_id": fid, "user_id": user_id, "conversation_id": conversation_id, "file_name": p.name, "kind": kind, "size_bytes": len(data), "storage_path": str(p)}
            return {"file_id": fid, "file_name": p.name, "kind": kind, "size_bytes": len(data), "download_url": f"/api/files/{fid}"}
        filegen.store_file = store
        filegen.get_file = lambda fid, uid: self.stored.get(fid)
        queries.load_result = lambda u, c, q: {"query_id": q, "sql": f"SELECT /* result of Q{q} */ 1 FROM dual", "purpose": f"query {q}", "env": "UAT", "db": "EDW", "row_count": 1, "elapsed_ms": 3}

    def build(self, text: str, formats=FORMATS, title: str = "") -> Dict[str, Path]:
        from daa import answer_doc, report
        from daa.render import build as rbuild
        msgs = [{"message_id": 1, "blocks": [{"type": "text", "text": text}], "text": text}]
        out = answer_doc.build_from_answer(1, 5, "UAT", "EDW", msgs, title, "full", ",".join(formats))
        res = rbuild.build(1, 5, "UAT", "EDW", out["report_id"], ",".join(formats), "doc")
        self.report_id = out["report_id"]
        self.outline = out
        self.warnings = res.get("warnings") or []
        files: Dict[str, Path] = {}
        for f in res.get("files") or []:
            files[f["kind"]] = Path(self.stored[f["file_id"]]["storage_path"])
        return files

    def pptx(self, text: str) -> Path:
        """PowerPoint comes from the export service (the same one the in-chat Download uses)."""
        from daa import answer_doc
        from daa.render import export, export_model
        els = answer_doc.parse_markdown(answer_doc.label_text(text))
        tables = [{"name": e.get("caption") or "Table", "caption": e.get("caption") or "", "columns": e["columns"], "rows": e["rows"]} for e in els if e["k"] == "table"]
        body = {"title": next((e["text"] for e in els if e["k"] == "h" and e["level"] == 1), "Analysis"), "markdown": text, "tables": tables[:20]}
        data = export.render("pptx", export_model.build(body, "UAT", "EDW"))
        p = self.tmp / "analysis.pptx"
        p.write_bytes(data)
        return p


# --------------------------------------------------------------------------- #
# text out of each format
# --------------------------------------------------------------------------- #

def _run(cmd: List[str]) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=120).stdout


def pdf_text(p: Path) -> str:
    return _run(["pdftotext", "-layout", str(p), "-"])


def pdf_pages(p: Path) -> List[str]:
    return pdf_text(p).split("\f")[:-1] or [pdf_text(p)]


def docx_text(p: Path) -> str:
    import docx
    d = docx.Document(str(p))
    parts = [para.text for para in d.paragraphs]
    for t in d.tables:
        for r in t.rows:
            parts.append(" ".join(c.text for c in r.cells))
    return "\n".join(parts)


def html_text(p: Path) -> str:
    h = p.read_text(encoding="utf-8", errors="ignore")
    h = re.sub(r"<(script|style)\b.*?</\1>", " ", h, flags=re.S | re.I)
    import html as _h
    return _h.unescape(re.sub(r"<[^>]+>", " ", h))


def xlsx_text(p: Path) -> str:
    import openpyxl
    wb = openpyxl.load_workbook(str(p))
    out = []
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            cells = []
            for c in row:
                v = c.value
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    fmt = c.number_format or ""
                    if "%" in fmt:                       # shown as 63.3% -> the reader sees 63.3
                        dec = len(fmt.split(".")[1].rstrip("%")) if "." in fmt else 0
                        cells.append(f"{v * 100:,.{dec}f}")
                        continue
                cells.append("" if v is None else str(v))
            out.append(" ".join(cells))
    return "\n".join(out)


def pptx_text(p: Path) -> str:
    from pptx import Presentation
    out = []
    for s in Presentation(str(p)).slides:
        for sh in s.shapes:
            if sh.has_text_frame:
                out.append(sh.text_frame.text)
            if getattr(sh, "has_table", False) and sh.has_table:
                for r in sh.table.rows:
                    out.append(" ".join(c.text for c in r.cells))
    return "\n".join(out)


READERS = {"pdf": pdf_text, "html": html_text, "docx": docx_text, "xlsx": xlsx_text, "pptx": pptx_text}


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace(" ", " ")).strip().lower()


def source_tokens(text: str) -> Dict[str, List[str]]:
    from daa import answer_doc
    src = answer_doc.label_text(text)
    nums = [n for n in dict.fromkeys(answer_doc._norm_num(x) for x in answer_doc._NUM.findall(src)) if len(n) >= 2 or "." in n]
    ids = list(dict.fromkeys(m for m in answer_doc._IDENT.findall(src)))
    return {"numbers": nums, "identifiers": ids}


# --------------------------------------------------------------------------- #
# the checks (each returns a list of problems; empty = pass)
# --------------------------------------------------------------------------- #

def check_content(fmt: str, path: Path, source: str, limit: float = 0.97) -> List[str]:
    txt = READERS[fmt](path)
    flat = _norm(txt).replace(",", "")
    tok = source_tokens(source)
    miss_n = [n for n in tok["numbers"] if n not in flat]
    miss_i = [i for i in tok["identifiers"] if i.lower() not in flat and i.lower().replace("_", " ") not in flat]
    total = len(tok["numbers"]) + len(tok["identifiers"])
    cov = 1.0 if not total else 1 - (len(miss_n) + len(miss_i)) / total
    probs = []
    if cov < limit:
        probs.append(f"{fmt}: holds {cov * 100:.0f}% of the source numbers and identifiers (need {limit * 100:.0f}%); missing numbers {miss_n[:12]}, identifiers {miss_i[:12]}")
    always = ("{verified", "{inferred", "{open", "Rewrite s", "<?", "[object", "undefined", "NaN")
    leaked = [w for w in LEAKS if w.lower() in txt.lower() and (w in always or w.lower() not in source.lower())]
    if leaked:
        probs.append(f"{fmt}: leaked internal text {leaked}")
    return probs


def check_pdf(path: Path, expected_pages: int = 3) -> List[str]:
    from pypdf import PdfReader
    probs: List[str] = []
    r = PdfReader(str(path))
    n = len(r.pages)
    if n < expected_pages:
        probs.append(f"pdf: {n} pages, expected at least {expected_pages}")
    pages = pdf_pages(path)
    for i, t in enumerate(pages, 1):
        if len(t.strip()) < 20:
            probs.append(f"pdf: page {i} is empty")
    fonts = _run(["pdffonts", str(path)]).strip().split("\n")[2:]
    unembedded = [f for f in fonts if f.strip() and not re.search(r"\byes\s+(yes|no)\s+(yes|no)\s+\d+", f)]
    if unembedded:
        probs.append("pdf: fonts not embedded: " + "; ".join(u.split()[0] for u in unembedded[:4]))
    # clipping at the right margin: words whose box leaves the page
    xml = _run(["pdftotext", "-bbox", str(path), "-"])
    for pm in re.finditer(r'<page width="([\d.]+)" height="([\d.]+)">(.*?)</page>', xml, re.S):
        w = float(pm.group(1))
        for wm in re.finditer(r'xMax="([\d.]+)"[^>]*>([^<]*)</word>', pm.group(3)):
            if float(wm.group(1)) > w - 12:
                probs.append(f"pdf: text reaches the right edge ({wm.group(2)!r}, x={wm.group(1)} of {w})")
                break
    # a heading alone at the bottom of a page
    for i, t in enumerate(pages[:-1], 1):
        lines = [ln for ln in t.split("\n") if ln.strip()]
        if lines and re.match(r"^\s*(\d+(\.\d+)*[.)]?\s+)?[A-Z][^.!?]{3,70}$", lines[-1]) and len(lines[-1].split()) <= 9 and not lines[-1].strip().endswith((".", ":", ")")):
            nxt = [ln for ln in pages[i].split("\n") if ln.strip()]
            if nxt and len(nxt[0].split()) > 9:
                probs.append(f"pdf: a heading may be alone at the bottom of page {i}: {lines[-1].strip()[:60]!r}")
    return probs


def check_html(path: Path) -> List[str]:
    h = path.read_text(encoding="utf-8", errors="ignore")
    probs = []
    if re.search(r"(?:src|href)=[\"']https?://", h, re.I) or re.search(r"@import\s+url\(\s*[\"']?https?://", h, re.I):
        probs.append("html: loads something from the network (not self-contained)")
    if "prefers-color-scheme" not in h and "data-theme" not in h:
        probs.append("html: no light/dark support")
    if "@media print" not in h:
        probs.append("html: no print stylesheet")
    if "<table" not in h.lower():
        probs.append("html: no real tables")
    return probs


def check_docx(path: Path, tables_expected: int, images_expected: int = 0) -> List[str]:
    import docx
    d = docx.Document(str(path))
    probs = []
    if len(d.tables) < tables_expected:
        probs.append(f"docx: {len(d.tables)} real tables, expected at least {tables_expected}")
    if len(d.inline_shapes) < images_expected:
        probs.append(f"docx: {len(d.inline_shapes)} pictures, expected at least {images_expected}")
    heads = [p.text for p in d.paragraphs if p.style.name.lower().startswith("heading") and p.text.strip()]
    if not heads:
        probs.append("docx: no heading styles (no navigable structure)")
    else:
        numbered = [bool(re.match(r"^\d+(\.\d+)*[.)]?\s", h)) for h in heads if p_is_h2(h, d)]
        if numbered and any(numbered) and not all(numbered):
            probs.append("docx: headings are numbered inconsistently")
    return probs


def p_is_h2(text: str, d: Any) -> bool:
    for p in d.paragraphs:
        if p.text == text and p.style.name.lower() in ("heading 1", "heading 2"):
            return True
    return False


def check_xlsx(path: Path, tables_expected: int) -> List[str]:
    import openpyxl
    wb = openpyxl.load_workbook(str(path))
    probs = []
    narrative = {"summary", "overview", "palette", "queries", "charts"}
    data_sheets = [ws for ws in wb.worksheets if ws.max_row >= 2 and ws.max_column >= 2 and ws.title.lower() not in narrative and ws.sheet_state == "visible"]
    if len(data_sheets) < max(1, tables_expected // 2):
        probs.append(f"xlsx: {len(data_sheets)} data sheets for {tables_expected} source tables")
    for ws in data_sheets[:12]:
        head = [c for c in ws[1]] if ws.max_row else []
        styled = any(c.font and c.font.bold for c in head) or any(c.fill and c.fill.fgColor and c.fill.fgColor.rgb not in (None, "00000000") for c in head)
        if not styled and not getattr(ws, "tables", None):      # an Excel table carries its own header style
            probs.append(f"xlsx: sheet {ws.title!r} header is not styled")
        if ws.max_row > 5 and not ws.freeze_panes:
            probs.append(f"xlsx: sheet {ws.title!r} has no frozen header")
    return probs


def check_pptx(path: Path) -> List[str]:
    from pptx import Presentation
    pr = Presentation(str(path))
    return [] if len(pr.slides) >= 3 else [f"pptx: only {len(pr.slides)} slides"]


# --------------------------------------------------------------------------- #
# rendering to PNG
# --------------------------------------------------------------------------- #

def render_pdf(path: Path, out: Path, stem: str, dpi: int = 60, first: int = 12) -> List[Path]:
    out.mkdir(parents=True, exist_ok=True)
    subprocess.run(["pdftoppm", "-r", str(dpi), "-f", "1", "-l", str(first), "-png", str(path), str(out / stem)], check=False, timeout=180)
    return sorted(out.glob(stem + "*.png"))


def render_html(path: Path, out: Path, stem: str) -> List[Path]:
    out.mkdir(parents=True, exist_ok=True)
    made: List[Path] = []
    try:
        import asyncio
        from playwright.async_api import async_playwright

        async def go():
            async with async_playwright() as pw:
                b = await pw.chromium.launch(executable_path="/opt/pw-browsers/chromium", args=["--no-sandbox"])
                for scheme, w in (("light", 1280), ("dark", 1280), ("light", 390)):
                    ctx = await b.new_context(viewport={"width": w, "height": 900}, color_scheme=scheme)
                    pg = await ctx.new_page()
                    await pg.goto(path.resolve().as_uri())
                    await pg.wait_for_timeout(1500)
                    f = out / f"{stem}-{scheme}-{w}.png"
                    await pg.screenshot(path=str(f), full_page=True)
                    made.append(f)
                    await ctx.close()
                await b.close()
        asyncio.run(go())
    except Exception as exc:  # noqa: BLE001
        print("html render skipped:", exc)
    return made


def render_office(path: Path, out: Path, stem: str) -> List[Path]:
    """docx / xlsx / pptx -> pdf (LibreOffice) -> PNG, for a look at what Office users see."""
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp())
    subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(tmp), str(path)], capture_output=True, timeout=180)
    pdf = tmp / (path.stem + ".pdf")
    return render_pdf(pdf, out, stem, 50, 8) if pdf.exists() else []


# --------------------------------------------------------------------------- #

def run(fixture: Path, render: bool = True, outdir: Optional[Path] = None) -> Dict[str, Any]:
    text = fixture.read_text(encoding="utf-8")
    tmp = Path(tempfile.mkdtemp())
    with Harness(tmp) as h:
        return _run_with(h, fixture, text, tmp, render, outdir)


def _run_with(h: "Harness", fixture: Path, text: str, tmp: Path, render: bool, outdir: Optional[Path]) -> Dict[str, Any]:
    files = h.build(text)
    try:
        files["pptx"] = h.pptx(text)
    except Exception as exc:  # noqa: BLE001
        print("pptx export failed:", exc)
    tables_expected = len(re.findall(r"^\s*\|[\s:|-]+\|\s*$", text, re.M))
    probs: List[str] = []
    for fmt, p in files.items():
        if fmt in READERS:
            try:
                probs += check_content(fmt, p, text, 0.95 if fmt != "pdf" else 0.9)
            except Exception as exc:  # noqa: BLE001
                probs.append(f"{fmt}: could not be read: {type(exc).__name__}: {exc}")
    if "pdf" in files:
        probs += check_pdf(files["pdf"], 3)
    if "html" in files:
        probs += check_html(files["html"])
    if "docx" in files:
        probs += check_docx(files["docx"], tables_expected)
    if "xlsx" in files:
        probs += check_xlsx(files["xlsx"], tables_expected)
    if "pptx" in files:
        probs += check_pptx(files["pptx"])
    shots: List[Path] = []
    if render:
        base = (outdir or OUT_ROOT) / fixture.stem
        for fmt, p in files.items():
            keep = base / f"{fixture.stem}.{fmt}"
            base.mkdir(parents=True, exist_ok=True)
            shutil.copy(p, keep)
        if "pdf" in files:
            shots += render_pdf(files["pdf"], base, "pdf")
        if "html" in files:
            shots += render_html(files["html"], base, "html")
        for fmt in ("docx", "xlsx", "pptx"):
            if fmt in files:
                shots += render_office(files[fmt], base, fmt)
    return {"fixture": fixture.name, "files": {k: str(v) for k, v in files.items()}, "problems": probs, "warnings": h.warnings, "screenshots": [str(s) for s in shots]}


def main(argv: List[str]) -> int:
    render = "--no-render" not in argv
    names = [a for a in argv if not a.startswith("--")]
    fixtures = [FIXTURES / n for n in names] if names else sorted(FIXTURES.glob("*.md"))
    bad = 0
    for f in fixtures:
        r = run(f, render)
        print(f"\n== {r['fixture']}: {len(r['problems'])} problem(s)")
        for p in r["problems"]:
            print("  -", p)
        for w in r["warnings"][:6]:
            print("  warning:", w[:200])
        if r["screenshots"]:
            print("  screenshots:", len(r["screenshots"]), "in", Path(r["screenshots"][0]).parent)
        bad += len(r["problems"])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
