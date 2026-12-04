"""
Server-rendered previews of generated files for the side viewer (served sandboxed, like generated HTML):

  xlsx  -> one tab per sheet; sortable, filterable tables (first rows_cap rows per sheet); native charts are
           listed with a note (Excel draws them); formulas shown as their cached values
  csv   -> one sortable, filterable table
  md    -> rendered markdown (headings, tables, code, mermaid fences as code)
  sql   -> highlighted SQL
  txt / json -> monospaced text (json pretty-printed)

Everything is escaped by the same helpers as the HTML report; the page is self-contained (CSS + a little JS)
and carries no scripts of its own beyond the table/tab helpers.
"""
from __future__ import annotations

import csv
import html
import io
import json
import logging
from typing import Any, Dict, List

from . import common, html_report

log = logging.getLogger("daa.render.preview")

ROWS_CAP = 2000
SHEETS_CAP = 30

CSS = html_report.CSS + """
body{background:#fff}.pv{max-width:1400px;margin:0 auto;padding:16px 18px}
.pv-head{display:flex;align-items:baseline;justify-content:space-between;gap:12px;margin-bottom:12px;flex-wrap:wrap}
.pv-head h1{margin:0;font-size:17px;color:var(--navy)}.pv-head .meta{font-size:12.5px;color:var(--muted)}
.tabs{display:flex;gap:4px;flex-wrap:wrap;margin-bottom:10px;border-bottom:1px solid var(--line)}
.tabs button{border:0;background:transparent;padding:8px 12px;font-size:13px;color:var(--muted);cursor:pointer;border-bottom:2px solid transparent;margin-bottom:-1px}
.tabs button.on{color:var(--navy);font-weight:600;border-bottom-color:var(--blue)}
.sheet{display:none}.sheet.on{display:block}
.note{font-size:12.5px;color:var(--muted);margin:6px 0 10px}
pre.plain{background:#F7FAFD;border:1px solid var(--line);border-radius:8px;padding:12px 14px;font-size:12.8px;line-height:1.5;white-space:pre-wrap;word-break:break-word}
.tbl-scroll{max-height:none}
"""

JS = html_report.JS + """
(function(){ document.addEventListener('DOMContentLoaded', function(){
  var tabs = document.querySelectorAll('.tabs button'), sheets = document.querySelectorAll('.sheet');
  tabs.forEach(function(b, i){ b.addEventListener('click', function(){ tabs.forEach(function(x){ x.classList.remove('on'); }); sheets.forEach(function(s){ s.classList.remove('on'); }); b.classList.add('on'); sheets[i].classList.add('on'); window.dispatchEvent(new Event('resize')); }); });
}); })();
"""


def _page(title: str, meta: str, body: str) -> bytes:
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{html.escape(title)}</title><style>{CSS}</style></head><body><div class='pv'>"
            f"<div class='pv-head'><h1>{html.escape(title)}</h1><span class='meta'>{html.escape(meta)}</span></div>{body}</div>"
            f"<script>{JS}</script></body></html>").encode("utf-8")


def _table(name: str, cols: List[str], rows: List[List[Any]], total: int) -> str:
    return html_report.table_html(name, {"columns": cols, "rows": rows, "truncated": total > len(rows), "total_rows": total})


def render_xlsx(data: bytes, file_name: str) -> bytes:
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    names = wb.sheetnames[:SHEETS_CAP]
    tabs, sheets = [], []
    for i, name in enumerate(names):
        ws = wb[name]
        raw = [list(r) for r in ws.iter_rows(values_only=True, max_row=min(ws.max_row or 0, ROWS_CAP + 12))]
        raw = [r for r in raw if any(v is not None for v in r)]
        # header = first row among the first eight that is about as wide as the widest of them (captions above
        # a table are single cells and become a note)
        head_idx = 0
        widths = [sum(v is not None for v in r) for r in raw[:8]]
        if widths:
            target = max(2, int(max(widths) * 0.6))
            head_idx = next((i for i, w in enumerate(widths) if w >= target), 0)
        notes = [" ".join(str(v) for v in r if v is not None) for r in raw[:head_idx]]
        header: List[str] = []
        rows: List[List[Any]] = []
        total = 0
        if raw[head_idx:]:
            hv = raw[head_idx]
            header = [str(v) if v is not None else f"col{j + 1}" for j, v in enumerate(hv)]
            body_rows = raw[head_idx + 1:]
            total = len(body_rows)
            for vals in body_rows[:ROWS_CAP]:
                rows.append([_cell(v) for v in vals[: len(header)]] + [None] * max(0, len(header) - len(vals)))
        if name.lower() == "chartdata":
            continue
        tabs.append(f"<button type='button' class='{'on' if not tabs else ''}'>{html.escape(name)}</button>")
        if name.lower() == "charts":
            body = ("<p class='note'>This sheet holds native Excel charts (and any images). Open the file in Excel to see them; "
                    "the data behind them is on the other sheets.</p>" + ("".join(f"<p class='note'>{html.escape(n)}</p>" for n in notes)))
        elif not header:
            body = "<p class='note'>Empty sheet.</p>"
        else:
            body = "".join(f"<p class='note'>{html.escape(n)}</p>" for n in notes) + _table(name, header, rows, total)
        sheets.append(f"<div class='sheet {'on' if len(sheets) == 0 else ''}'>{body}</div>")
    wb.close()
    meta = f"{len(names)} sheet{'s' if len(names) != 1 else ''} · first {ROWS_CAP:,} rows per sheet shown"
    return _page(file_name, meta, f"<div class='tabs'>{''.join(tabs)}</div>{''.join(sheets)}")


def _cell(v: Any) -> Any:
    if v is None or isinstance(v, (int, float, str, bool)):
        return v
    return str(v)


def render_csv(data: bytes, file_name: str) -> bytes:
    text = data.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    cols: List[str] = []
    rows: List[List[Any]] = []
    total = 0
    for r in reader:
        if not cols:
            cols = [c or f"col{i + 1}" for i, c in enumerate(r)]
            continue
        total += 1
        if len(rows) < ROWS_CAP:
            rows.append([_num(x) for x in r[: len(cols)]] + [None] * max(0, len(cols) - len(r)))
    return _page(file_name, f"{total:,} rows", _table("csv", cols, rows, total))


def _num(x: str) -> Any:
    if x is None or x == "":
        return None
    t = x.replace(",", "")
    try:
        return int(t) if t.lstrip("-").isdigit() else float(t)
    except ValueError:
        return x


def render_text(data: bytes, file_name: str, kind: str) -> bytes:
    text = data.decode("utf-8", errors="replace")
    if kind == "md":
        body = html_report.markdown_html(text)
        meta = "Markdown"
    elif kind == "sql":
        body = f"<pre class='code'>{html_report.sql_html(text)}</pre>"
        meta = f"{text.count(';')} statement(s)" if ";" in text else "SQL"
    elif kind == "json":
        try:
            text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
        except ValueError:
            pass
        body = f"<pre class='plain'>{html.escape(text)}</pre>"; meta = "JSON"
    else:
        body = f"<pre class='plain'>{html.escape(text)}</pre>"; meta = f"{len(text.splitlines()):,} lines"
    return _page(file_name, meta, body)


def render_docx(data: bytes, file_name: str) -> bytes:
    """Structure-preserving HTML view of a Word file (headings, paragraphs with bold/italic, lists, tables, images).
    The download is the real document; this is what the viewer pane shows."""
    import base64
    import io
    import docx
    from docx.oxml.ns import qn
    d = docx.Document(io.BytesIO(data))
    parts: List[str] = ['<div class="md">']
    body = d.element.body
    rels = d.part.rels
    n_par = n_tbl = 0

    def runs_html(p) -> str:
        out = []
        for r in p.runs:
            t = html.escape(r.text or "")
            if not t and r._r.findall(".//" + qn("w:drawing")):
                for blip in r._r.iter(qn("a:blip")):
                    rid = blip.get(qn("r:embed"))
                    if rid in rels:
                        img = rels[rid].target_part
                        mime = img.content_type
                        out.append(f'<img style="max-width:100%;border:1px solid var(--line);border-radius:8px;margin:6px 0" src="data:{mime};base64,{base64.b64encode(img.blob).decode()}">')
                continue
            if r.bold:
                t = f"<strong>{t}</strong>"
            if r.italic:
                t = f"<em>{t}</em>"
            if r.font.name and "consol" in r.font.name.lower():
                t = f"<code>{t}</code>"
            out.append(t)
        return "".join(out).replace("\n", "<br>")

    open_list = ""                                         # "ul" / "ol" while consecutive list paragraphs are being emitted

    def close_list() -> None:
        nonlocal open_list
        if open_list:
            parts.append(f"</{open_list}>"); open_list = ""

    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            p = docx.text.paragraph.Paragraph(child, d)
            n_par += 1
            style = (p.style.name if p.style is not None else "") or ""
            text = runs_html(p)
            if not text.strip():
                continue
            if style.startswith("List"):
                tag = "ol" if "Number" in style else "ul"
                if open_list != tag:
                    close_list(); parts.append(f"<{tag}>"); open_list = tag
                parts.append(f"<li>{text}</li>")
                continue
            close_list()
            if style.startswith("Heading"):
                lvl = min(4, int(style.split()[-1]) + 1) if style.split()[-1].isdigit() else 2
                parts.append(f"<h{lvl}>{text}</h{lvl}>")
            elif style == "Caption":
                parts.append(f'<p style="color:var(--muted);font-style:italic;font-size:12.5px">{text}</p>')
            else:
                parts.append(f"<p>{text}</p>")
        elif child.tag == qn("w:tbl"):
            close_list()
            t = docx.table.Table(child, d)
            n_tbl += 1
            rows = [[c.text for c in r.cells] for r in t.rows]
            if rows:
                parts.append(html_report._small_table(rows[0], rows[1:400]))
    close_list()
    parts.append("</div>")
    return _page(file_name, f"Word document · {n_par} paragraphs · {n_tbl} tables · download to edit", "".join(parts))


def render(kind: str, data: bytes, file_name: str) -> bytes:
    if kind == "xlsx":
        return render_xlsx(data, file_name)
    if kind == "csv":
        return render_csv(data, file_name)
    if kind == "docx":
        return render_docx(data, file_name)
    return render_text(data, file_name, kind)
