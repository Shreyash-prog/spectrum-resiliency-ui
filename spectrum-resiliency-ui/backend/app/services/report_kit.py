"""Report kit (reports-v3): one report model, four formats.

model = {
  "title", "subtitle", "kind",
  "banner": {"text": str, "tone": "ok|warn|bad|info"},
  "kpis": [(label, value, hex)],
  "sections": [{"title", "intro", "blocks": [
      {"type": "text", "text"} | {"type": "bullets", "items", "tone"} | {"type": "code", "text"}
      | {"type": "table", "columns", "rows", "tone_col": int|None, "sheet": str}
      | {"type": "cases", "items": [{"id","title","label","color","meta","expected","observed","sql","original","notes","columns","rows"}]}
      | {"type": "image", "svg": bytes, "png": bytes, "caption"}]}]}
build(model, fmt) -> bytes
"""
from __future__ import annotations

import html
import io
import re
from typing import Any, Dict, List

B = {"navy": "0B1F3A", "blue": "0B66C3", "violet": "7C3AED", "cyan": "06B6D4", "ok": "059669", "bad": "DC2626", "warn": "D97706",
     "info": "0B66C3", "muted": "64748B", "ink": "0F172A", "line": "E2E8F0", "soft": "F1F5F9"}
TONE_WORDS = {"pass": B["ok"], "match": B["ok"], "approved": B["ok"], "ok": B["ok"], "valid": B["ok"], "low": B["ok"],
              "fail": B["bad"], "critical": B["bad"], "missing": B["bad"], "differs": B["bad"], "high": B["bad"], "blocked": B["bad"], "rejected": B["bad"],
              "error": B["warn"], "medium": B["warn"], "warn": B["warn"], "unverified": B["warn"], "corrected": B["blue"], "pending": B["muted"]}


def tone_for(v: Any) -> str:
    s = str(v or "").strip().lower()
    return next((c for k, c in TONE_WORDS.items() if s == k or s.startswith(k + " ")), "")


# ------------------------------------------------------------------ HTML
def _html(m: Dict[str, Any]) -> bytes:
    e = lambda x: html.escape(str(x if x is not None else ""))            # noqa: E731

    def block(b):
        t = b["type"]
        if t == "text":
            return f"<p>{e(b['text'])}</p>"
        if t == "bullets":
            col = {"bad": B["bad"], "warn": B["warn"], "ok": B["ok"]}.get(b.get("tone", ""), B["ink"])
            return f"<ul style='color:#{col}'>" + "".join(f"<li>{e(i)}</li>" for i in b["items"]) + "</ul>"
        if t == "code":
            return f"<pre>{e(b['text'])}</pre>"
        if t == "image":
            svg = (b.get("svg") or b"").decode("utf-8", "replace").split("?>", 1)[-1]
            return f"<div class=chart>{svg}</div>" + (f"<p class=sub>{e(b.get('caption'))}</p>" if b.get("caption") else "")
        if t == "table":
            tc = b.get("tone_col")
            head = "".join(f"<th>{e(c)}</th>" for c in b["columns"])
            rows = []
            for r in b["rows"]:
                cells = []
                for i, c in enumerate(r):
                    col = tone_for(c) if tc is not None and i == tc else ""
                    cells.append(f"<td><span class=pill style='background:#{col}1a;color:#{col};border-color:#{col}55'>{e(c)}</span></td>" if col else f"<td>{e(c)}</td>")
                rows.append("<tr>" + "".join(cells) + "</tr>")
            return f"<div class=tw><table><tr>{head}</tr>{''.join(rows)}</table></div>"
        if t == "cases":
            out = []
            for c in b["items"]:
                smp = ("<table class=smp><tr>" + "".join(f"<th>{e(h)}</th>" for h in c.get("columns") or []) + "</tr>" +
                       "".join("<tr>" + "".join(f"<td>{e(x)}</td>" for x in r) + "</tr>" for r in (c.get("rows") or [])[:5]) + "</table>") if c.get("rows") else ""
                orig = f"<details><summary>Before review</summary><pre>{e(c['original'])}</pre></details>" if c.get("original") else ""
                notes = "".join(f"<div class=sub>{e(n)}</div>" for n in c.get("notes") or [])
                out.append(f"<div class=case style='border-left-color:#{c['color']}'><div class=ch><span class=big style='background:#{c['color']}'>{e(c['label'])}</span>"
                           f"<div><b>{e(c['id'])} · {e(c['title'])}</b><div class=sub>{e(c.get('meta'))}</div></div></div>"
                           f"<div class=eo><div><span class=sub>Expected</span><br><b>{e(c.get('expected') or '-')}</b></div><div><span class=sub>Observed</span><br><b>{e(c.get('observed') or '-')}</b></div></div>"
                           f"{notes}<div class=sub>SQL that ran</div><pre>{e(c.get('sql'))}</pre>{smp}{orig}</div>")
            return "".join(out)
        return ""
    kpis = "".join(f"<div class=kpi style='border-top-color:#{c}'><div class=k>{e(k)}</div><div class=v style='color:#{c}'>{e(v)}</div></div>" for k, v, c in m.get("kpis") or [])
    ban = m.get("banner") or {}
    secs = "".join(f"<section><h2>{e(s['title'])}</h2>{('<p class=sub>' + e(s['intro']) + '</p>') if s.get('intro') else ''}{''.join(block(b) for b in s['blocks'])}</section>" for s in m["sections"])
    css = f"""body{{font:14px/1.55 'Segoe UI',system-ui,sans-serif;color:#{B['ink']};margin:0;background:#F4F7FB}}.wrap{{max-width:1180px;margin:0 auto;padding:0 24px 48px}}
header{{background:radial-gradient(120% 140% at 0% 0%,#0B66C3 0%,#0B1F3A 45%,#071226 100%);color:#fff;padding:30px 24px 26px;margin-bottom:22px;border-top:4px solid #06B6D4}}
header .eyebrow{{color:#67E8F9;font-weight:700;font-size:12px}}header h1{{margin:4px 0 0;font-size:28px;letter-spacing:-.01em}}header p{{margin:6px 0 0;opacity:.8}}
.banner{{margin-top:14px;padding:10px 14px;border-radius:12px;background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.15)}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:18px}}.kpi{{background:#fff;border:1px solid #{B['line']};border-top:4px solid;border-radius:14px;padding:12px}}
.k{{font-size:12px;color:#{B['muted']}}}.v{{font-size:26px;font-weight:800}}section{{background:#fff;border:1px solid #{B['line']};border-radius:16px;padding:18px 20px;margin-bottom:16px;box-shadow:0 1px 2px rgb(15 23 42/.04)}}
h2{{font-size:17px;margin:0 0 8px}}.tw{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;font-size:12.5px}}th{{text-align:left;color:#{B['muted']};font-weight:600;border-bottom:1px solid #{B['line']};padding:6px}}
td{{border-bottom:1px solid #{B['soft']};padding:6px;vertical-align:top}}tr:nth-child(even) td{{background:#FAFBFF}}.sub{{font-size:12px;color:#{B['muted']}}}
.pill{{display:inline-block;padding:1px 9px;border-radius:999px;border:1px solid;font-size:11.5px;font-weight:700;white-space:nowrap}}pre{{background:#{B['soft']};padding:10px;border-radius:10px;overflow:auto;font-size:12px;white-space:pre-wrap}}
.case{{border:1px solid #{B['line']};border-left:6px solid;border-radius:12px;padding:12px 14px;margin:10px 0}}.ch{{display:flex;gap:12px;align-items:center}}
.big{{color:#fff;font-weight:800;border-radius:8px;padding:6px 12px;font-size:12.5px;white-space:nowrap}}.eo{{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:10px 0;padding:8px 10px;background:#{B['soft']};border-radius:10px}}
.smp{{font-size:11.5px;margin-top:6px}}details summary{{cursor:pointer;color:#{B['blue']};font-size:12.5px;margin-top:6px}}.chart svg{{width:100%;height:auto}}"""
    body = (f"<header><div class=wrap style='padding:0'><div class=eyebrow>Spectrum · {e(m.get('kind', ''))}</div><h1>{e(m['title'])}</h1><p>{e(m.get('subtitle', ''))}</p>"
            + (f"<div class=banner>{e(ban.get('text'))}</div>" if ban else "") + f"</div></header><div class=wrap><div class=kpis>{kpis}</div>{secs}"
            f"<p class=sub style='text-align:center'>Spectrum Resiliency Studio · {e(m.get('kind', ''))}</p></div>")
    return f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>{e(m['title'])}</title><style>{css}</style></head><body>{body}</body></html>".encode()


# ------------------------------------------------------------------ PDF
def _pdf(m: Dict[str, Any]) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, KeepTogether, Paragraph, Preformatted, SimpleDocTemplate, Spacer, Table, TableStyle

    C = lambda h: colors.HexColor("#" + h)                                 # noqa: E731
    e = lambda x: html.escape(str(x if x is not None else ""))            # noqa: E731
    page = landscape(A4)
    W = page[0] - 28 * mm
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], fontSize=20, textColor=C(B["navy"]), alignment=0, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=13, textColor=C(B["blue"]), spaceBefore=10, spaceAfter=4)
    p = ParagraphStyle("p", parent=ss["BodyText"], fontSize=8.8, leading=11.5)
    small = ParagraphStyle("s", parent=p, fontSize=7.4, leading=9.2, textColor=C(B["muted"]))
    code = ParagraphStyle("c", parent=p, fontName="Courier", fontSize=7, leading=8.4, backColor=C(B["soft"]), borderPadding=4)

    def tbl(data, widths=None, tone_col=None, header=B["navy"]):
        rows = [[Paragraph(f"<b>{e(c)}</b>", ParagraphStyle("th", parent=small, textColor=colors.white)) for c in data[0]]]
        for r in data[1:]:
            cells = []
            for i, c in enumerate(r):
                col = tone_for(c) if tone_col is not None and i == tone_col else ""
                cells.append(Paragraph(f"<font color='#{col}'><b>{e(c)}</b></font>" if col else e(c), small))
            rows.append(cells)
        t = Table(rows, colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), C(header)), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, C("F5F8FF")]), ("LINEBELOW", (0, 0), (-1, -1), .25, C(B["line"]))]))
        return t
    story = [Paragraph(e(m["title"]), h1), Paragraph(e(m.get("subtitle", "")), small), Spacer(1, 6)]
    if m.get("banner"):
        story.append(Paragraph(e(m["banner"]["text"]), p))
    if m.get("kpis"):
        k = m["kpis"]
        kt = Table([[Paragraph(f"<font color='#{c}' size=17><b>{e(v)}</b></font><br/><font size=7.5 color='#{B['muted']}'>{e(lbl)}</font>", p) for lbl, v, c in k]], colWidths=[W / len(k)] * len(k))
        kt.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), .5, C(B["line"])), ("INNERGRID", (0, 0), (-1, -1), .5, C(B["line"])), ("BACKGROUND", (0, 0), (-1, -1), C("FAFBFF")), ("TOPPADDING", (0, 0), (-1, -1), 7)]))
        story += [Spacer(1, 6), kt]
    for s in m["sections"]:
        story.append(Paragraph(e(s["title"]), h2))
        if s.get("intro"):
            story.append(Paragraph(e(s["intro"]), small))
        for b in s["blocks"]:
            t = b["type"]
            if t == "text":
                story.append(Paragraph(e(b["text"]), p))
            elif t == "bullets":
                story += [Paragraph("• " + e(i), p) for i in b["items"]]
            elif t == "code":
                story.append(Preformatted(b["text"], code, maxLineLength=160))
            elif t == "image" and b.get("png"):
                from reportlab.lib.utils import ImageReader
                ir = ImageReader(io.BytesIO(b["png"]))
                iw, ih = ir.getSize()
                hgt = min(80 * mm, W * ih / iw)
                story.append(Image(io.BytesIO(b["png"]), width=hgt * iw / ih, height=hgt))
            elif t == "table" and b["rows"]:
                n = len(b["columns"])
                story.append(tbl([b["columns"]] + [[str(c) if c is not None else "" for c in r] for r in b["rows"][:400]], [W / n] * n, b.get("tone_col")))
            elif t == "cases":
                for c in b["items"]:
                    head = Table([[Paragraph(f"<font color='white'><b>{e(c['label'])}</b></font>", p), Paragraph(f"<b>{e(c['id'])} · {e(c['title'])}</b>  <font size=7 color='#{B['muted']}'>{e(c.get('meta'))}</font>", p)]],
                                 colWidths=[32 * mm, W - 32 * mm])
                    head.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, 0), C(c["color"])), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BOX", (0, 0), (-1, -1), .5, C(B["line"]))]))
                    parts = [head, Paragraph(f"<b>Expected:</b> {e(c.get('expected') or '-')}   <b>Observed:</b> {e(c.get('observed') or '-')}", p)]
                    parts += [Paragraph(e(n), small) for n in c.get("notes") or []]
                    parts.append(Preformatted(str(c.get("sql") or ""), code, maxLineLength=160))
                    if c.get("rows"):
                        cols = c.get("columns") or [f"c{i + 1}" for i in range(len(c["rows"][0]))]
                        parts.append(tbl([[str(x)[:24] for x in cols]] + [[str(x)[:24] for x in r] for r in c["rows"][:5]], None, None, B["muted"]))
                    parts.append(Spacer(1, 7))
                    story.append(KeepTogether(parts))
    buf = io.BytesIO()

    def deco(cv, d):
        cv.saveState()
        cv.setFillColor(C(B["blue"]))
        cv.rect(0, page[1] - 5, page[0], 5, fill=1, stroke=0)
        cv.setFont("Helvetica", 7)
        cv.setFillColor(C(B["muted"]))
        cv.drawString(14 * mm, 6 * mm, f"Spectrum Resiliency Studio · {m.get('kind', '')}")
        cv.drawRightString(page[0] - 14 * mm, 6 * mm, f"Page {d.page}")
        cv.restoreState()
    SimpleDocTemplate(buf, pagesize=page, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=13 * mm, bottomMargin=12 * mm, title=m["title"]).build(story, onFirstPage=deco, onLaterPages=deco)
    return buf.getvalue()


# ------------------------------------------------------------------ Excel
def _xlsx(m: Dict[str, Any]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = m["title"]
    ws["A1"].font = Font(size=16, bold=True, color=B["navy"])
    ws["A2"] = m.get("subtitle", "")
    ws["A2"].font = Font(color=B["muted"])
    if m.get("banner"):
        ws["A3"] = m["banner"]["text"]
    for i, (k, v, c) in enumerate(m.get("kpis") or []):
        ws.cell(row=5, column=1 + i, value=k).font = Font(size=9, color=B["muted"])
        ws.cell(row=6, column=1 + i, value=v).font = Font(size=18, bold=True, color=c)
        ws.column_dimensions[get_column_letter(1 + i)].width = 22
    r = 8
    used = {"Summary"}
    for s in m["sections"]:
        for b in s["blocks"]:
            if b["type"] in ("text", "bullets"):
                for line in ([b["text"]] if b["type"] == "text" else b["items"]):
                    ws.cell(row=r, column=1, value=s["title"]).font = Font(bold=True)
                    ws.cell(row=r, column=2, value=line)
                    r += 1
            elif b["type"] in ("table", "cases"):
                name = re.sub(r"[\[\]:*?/\\]", "", b.get("sheet") or s["title"])[:31] or "Sheet"
                base, k = name, 2
                while name in used:
                    name = f"{base[:28]} {k}"
                    k += 1
                used.add(name)
                sh = wb.create_sheet(name)
                if b["type"] == "cases":
                    cols = ["ID", "Test", "Result", "Expected", "Observed", "Details", "SQL that ran", "Before review", "Sample rows"]
                    rows = [[c["id"], c["title"], c["label"], c.get("expected"), c.get("observed"), c.get("meta"), c.get("sql"), c.get("original") or "",
                             "\n".join(" | ".join(str(x) for x in rr) for rr in (c.get("rows") or [])[:5])] for c in b["items"]]
                    tone_col = 2
                else:
                    cols, rows, tone_col = b["columns"], b["rows"], b.get("tone_col")
                sh.append(cols)
                for c in sh[1]:
                    c.fill, c.font = PatternFill("solid", fgColor=B["navy"]), Font(color="FFFFFF", bold=True)
                for row in rows:
                    sh.append(["" if x is None else x for x in row])
                for i in range(1, len(cols) + 1):
                    sh.column_dimensions[get_column_letter(i)].width = 16 if i > 1 else 12
                    for cell in sh[get_column_letter(i)]:
                        cell.alignment = Alignment(vertical="top", wrap_text=True)
                if tone_col is not None:
                    for row in sh.iter_rows(min_row=2):
                        col = tone_for(row[tone_col].value)
                        if col:
                            row[tone_col].fill = PatternFill("solid", fgColor=col)
                            row[tone_col].font = Font(color="FFFFFF", bold=True)
                for i, cname in enumerate(cols, 1):
                    if re.search(r"sql|message|recommend|observed|logic|before", str(cname), re.I):
                        sh.column_dimensions[get_column_letter(i)].width = 60
                sh.freeze_panes = "B2"
                if rows:
                    sh.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{len(rows) + 1}"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------ PowerPoint
def _pptx(m: Dict[str, Any]) -> bytes:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches, Pt
    R = lambda h: RGBColor.from_string(h)                                  # noqa: E731
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    blank = prs.slide_layouts[6]

    def text(s, x, y, w, h, lines, size=14, color=B["ink"], bold=False):
        tb = s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tf = tb.text_frame
        tf.word_wrap = True
        for i, line in enumerate(lines if isinstance(lines, list) else [lines]):
            pa = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            pa.text = str(line)
            pa.font.size, pa.font.bold, pa.font.color.rgb = Pt(size), bold, R(color)

    def band(s, title):
        for y, h, c in ((0, 1.0, B["navy"]), (1.0, .06, B["cyan"])):
            sh = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, Inches(y), prs.slide_width, Inches(h))
            sh.fill.solid()
            sh.fill.fore_color.rgb = R(c)
            sh.line.fill.background()
        text(s, .5, .22, 12.3, .6, title, 26, "FFFFFF", True)
    s = prs.slides.add_slide(blank)
    bg = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, prs.slide_height)
    bg.fill.gradient()
    bg.fill.gradient_angle = 30
    bg.fill.gradient_stops[0].color.rgb = R(B["navy"])
    bg.fill.gradient_stops[1].color.rgb = R("0B66C3")
    bg.line.fill.background()
    text(s, .8, 2.0, 11.8, .5, f"Spectrum · {m.get('kind', '')}", 16, "67E8F9", True)
    text(s, .8, 2.5, 11.8, 1.3, m["title"], 34, "FFFFFF", True)
    text(s, .8, 3.9, 11.8, .8, m.get("subtitle", ""), 15, "BAE6FD")
    if m.get("banner"):
        text(s, .8, 4.8, 11.8, 1.2, m["banner"]["text"], 15, "FFFFFF")
    if m.get("kpis"):
        s = prs.slides.add_slide(blank)
        band(s, "At a glance")
        k = m["kpis"][:5]
        for i, (lbl, v, c) in enumerate(k):
            box = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(.5 + i * 2.5), Inches(1.5), Inches(2.3), Inches(1.6))
            box.fill.solid()
            box.fill.fore_color.rgb = R("F8FAFC")
            box.line.color.rgb = R(c)
            box.line.width = Pt(2)
            text(s, .65 + i * 2.5, 1.6, 2.0, .8, str(v), 34, c, True)
            text(s, .65 + i * 2.5, 2.45, 2.0, .5, lbl, 14, B["muted"])
    for sec in m["sections"]:
        for b in sec["blocks"]:
            if b["type"] in ("text", "bullets"):
                s = prs.slides.add_slide(blank)
                band(s, sec["title"])
                text(s, .6, 1.4, 12.1, 5.7, [b["text"]] if b["type"] == "text" else [f"• {x}" for x in b["items"][:12]], 16)
            elif b["type"] == "image" and b.get("png"):
                s = prs.slides.add_slide(blank)
                band(s, sec["title"])
                s.shapes.add_picture(io.BytesIO(b["png"]), Inches(.5), Inches(1.3), width=Inches(12.3))
            elif b["type"] == "table" and b["rows"]:
                for k in range(0, min(len(b["rows"]), 48), 12):
                    s = prs.slides.add_slide(blank)
                    band(s, sec["title"] + (f" ({k + 1}-{min(k + 12, len(b['rows']))} of {len(b['rows'])})" if len(b["rows"]) > 12 else ""))
                    chunk = b["rows"][k:k + 12]
                    cols = b["columns"][:7]
                    t = s.shapes.add_table(len(chunk) + 1, len(cols), Inches(.4), Inches(1.3), Inches(12.5), Inches(.4 * (len(chunk) + 1))).table
                    for j, c in enumerate(cols):
                        cell = t.cell(0, j)
                        cell.text = str(c)
                        cell.fill.solid()
                        cell.fill.fore_color.rgb = R(B["navy"])
                        cell.text_frame.paragraphs[0].font.color.rgb, cell.text_frame.paragraphs[0].font.size, cell.text_frame.paragraphs[0].font.bold = R("FFFFFF"), Pt(11), True
                    for i, row in enumerate(chunk, 1):
                        for j in range(len(cols)):
                            v = row[j] if j < len(row) else ""
                            cell = t.cell(i, j)
                            cell.text = str(v if v is not None else "")[:160]
                            pa = cell.text_frame.paragraphs[0]
                            pa.font.size = Pt(10)
                            cell.fill.solid()
                            cell.fill.fore_color.rgb = R("FFFFFF" if i % 2 else "F1F5F9")
                            col = tone_for(v) if b.get("tone_col") == j else ""
                            if col:
                                pa.font.color.rgb, pa.font.bold = R(col), True
            elif b["type"] == "cases":
                items = b["items"]
                for k in range(0, min(len(items), 60), 3):
                    s = prs.slides.add_slide(blank)
                    band(s, f"{sec['title']} ({k + 1}-{min(k + 3, len(items))} of {len(items)})")
                    for j, c in enumerate(items[k:k + 3]):
                        top = 1.3 + j * 2.0
                        bd = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(.4), Inches(top), Inches(1.7), Inches(.5))
                        bd.fill.solid()
                        bd.fill.fore_color.rgb = R(c["color"])
                        bd.line.fill.background()
                        bd.text_frame.text = c["label"]
                        bp = bd.text_frame.paragraphs[0]
                        bp.font.size, bp.font.bold, bp.font.color.rgb = Pt(12), True, R("FFFFFF")
                        text(s, 2.25, top - .05, 10.7, .4, f"{c['id']} · {c['title']}"[:120], 15, B["ink"], True)
                        text(s, 2.25, top + .33, 10.7, .35, f"Expected {c.get('expected') or '-'} · Observed {c.get('observed') or '-'}"[:180], 11, B["muted"])
                        box = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(.4), Inches(top + .72), Inches(12.5), Inches(1.15))
                        box.fill.solid()
                        box.fill.fore_color.rgb = R("F1F5F9")
                        box.line.fill.background()
                        box.text_frame.word_wrap = True
                        box.text_frame.text = re.sub(r"\s+", " ", str(c.get("sql") or ""))[:420]
                        tp = box.text_frame.paragraphs[0]
                        tp.font.size, tp.font.name, tp.font.color.rgb = Pt(10), "Consolas", R(B["ink"])
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


MEDIA = {"html": "text/html; charset=utf-8", "pdf": "application/pdf",
         "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation"}


def build(model: Dict[str, Any], fmt: str) -> bytes:
    return {"html": _html, "pdf": _pdf, "xlsx": _xlsx, "pptx": _pptx}[fmt](model)


def case_label(status: str) -> tuple:
    return {"pass": ("PASS", B["ok"]), "fail": ("FAIL", B["bad"]), "error": ("COULD NOT RUN", B["warn"])}.get(status, ("NOT RUN", B["muted"]))
