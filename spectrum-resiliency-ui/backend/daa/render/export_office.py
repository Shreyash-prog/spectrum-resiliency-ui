"""PowerPoint, Excel, Word and PDF for the standalone export: coloured with the chosen palette, native charts wherever the format has them, small.

* pptx - python-pptx native (editable) charts; one slide per chart plus a data slide, a title slide, a themed background. Charts the format
  cannot draw natively (heat maps, treemaps, Sankey, funnels, gauges, box plots, candlesticks, mixed bar+line) become one quantised PNG.
* xlsx - xlsxwriter native Excel charts on a Charts sheet, a Data sheet per chart (coloured header, banding, data bars), table sheets with
  colour scales, a Queries sheet and a Palette sheet. Text goes in with write_string, so a cell that starts with "=" is never a formula.
* docx / pdf - the existing Word and Typst writers, fed palette-coloured chart images that are quantised before they are embedded.
Everything is built in memory; rendering never leaves a file behind (the Typst writer uses a temp directory it removes itself).
"""
from __future__ import annotations

import io
import re
from typing import Any, Dict, List, Optional, Tuple

from . import common, export_model, palettes

PPT_NATIVE = ("bar", "horizontal_bar", "stacked_bar", "line", "area", "pie", "doughnut", "scatter", "radar")
XLS_NATIVE = PPT_NATIVE + ("mixed", "histogram")


# ------------------------------------------------------------------------------------------------------------------------ helpers
def _mix(a: str, b: str, t: float) -> str:
    ra, rb = palettes._rgb(a), palettes._rgb(b)
    return "#%02X%02X%02X" % tuple(round((x * (1 - t) + y * t) * 255) for x, y in zip(ra, rb))


def _tint(h: str, t: float = 0.88) -> str:
    return _mix(h, "#FFFFFF", t)


def _ink(bg: str) -> str:
    return "#111827" if palettes.luminance(bg) > 0.32 else "#FFFFFF"


def _plain(text: Any) -> str:
    t = re.sub(r"\{(verified|inferred|open)\}", lambda m: f"[{m.group(1).capitalize()}]", str(text or ""), flags=re.I)
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
    t = re.sub(r"`(.+?)`", r"\1", t)
    return re.sub(r"\[(.+?)\]\((.+?)\)", r"\1", t)


def _spec_for(m: "export_model.Model", spec: Dict[str, Any], theme: str = "light") -> Dict[str, Any]:
    """The chart spec with the palette's colours and no style words that would override them."""
    sp = dict(spec)
    cat = m.cat(theme)
    sp["colors"] = list(cat) + [_mix(c, "#000000" if theme == "light" else "#FFFFFF", 0.18) for c in cat]
    if isinstance(sp.get("style"), list):
        sp["style"] = [w for w in sp["style"] if not re.fullmatch(r"(?i)dark|light|vivid|pastel|colorblind|monochrome", str(w))]
    return sp


def _png(m: "export_model.Model", spec: Dict[str, Any], theme: str = "light") -> bytes:
    return common.optimise_png(common.chart_png(_spec_for(m, spec, theme)))


def _series_rows(spec: Dict[str, Any]) -> Tuple[List[str], List[List[Any]]]:
    """Header and rows of the numbers behind a chart (shared by the data slide, the data sheet and the tests)."""
    t, s, L = spec.get("type"), spec.get("series") or [], spec.get("labels") or []
    if t == "heatmap":
        ys = spec.get("y_labels") or []
        return [""] + [str(x) for x in L], [[ys[k] if k < len(ys) else k + 1] + list(row) for k, row in enumerate(s[0]["values"] if s else [])]
    if t == "scatter":
        return ["series", spec.get("x_label") or "x", spec.get("y_label") or "y"], [[x["name"], *_pt(p)] for x in s for p in x.get("values", [])]
    if t in ("treemap", "sunburst"):
        out: List[List[Any]] = []

        def walk(nodes: List[Dict[str, Any]], path: List[str]) -> None:
            for n in nodes or []:
                p = path + [str(n.get("name"))]
                out.append([" > ".join(p), n.get("value")])
                walk(n.get("children") or [], p)
        walk(spec.get("data") or [], [])
        return ["path", "value"], out
    if t == "sankey":
        return ["source", "target", "value"], [[l["source"], l["target"], l.get("value")] for l in spec.get("links") or []]
    if t == "gauge":
        return ["name", "value"], [[spec.get("title") or "value", spec.get("value")]]
    if t in ("candlestick", "boxplot"):
        return ["label", t], [[L[i], str(s[0]["values"][i])] for i in range(min(len(L), len(s[0]["values"]) if s else 0))]
    if t == "histogram":
        vals = [v for v in (s[0]["values"] if s else []) if isinstance(v, (int, float))]
        if not vals:
            return ["bin", "count"], []
        n = max(1, min(int(spec.get("bins") or 20), 60)); lo, hi = min(vals), max(vals); w = (hi - lo) / n or 1.0
        counts = [0] * n
        for v in vals:
            counts[min(n - 1, int((v - lo) / w))] += 1
        return ["bin", "count"], [[f"{lo + i * w:,.4g}", counts[i]] for i in range(n)]
    cols = [spec.get("x_label") or "label"] + [x["name"] for x in s]
    return cols, [[L[i] if i < len(L) else i + 1] + [x["values"][i] if i < len(x["values"]) else None for x in s] for i in range(len(L))]


def _pt(p: Any) -> Tuple[Any, Any]:
    """A scatter point is {"x": .., "y": ..} once validated; [x, y] is accepted too."""
    if isinstance(p, dict):
        return p.get("x"), p.get("y")
    return (p[0], p[1]) if isinstance(p, (list, tuple)) and len(p) >= 2 else (None, None)


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


# ------------------------------------------------------------------------------------------------------------------------ PowerPoint
def render_pptx(m: "export_model.Model") -> bytes:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData, XyChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Inches, Pt

    th = m.theme
    cat = m.cat(th)
    bg = "#121923" if th == "dark" else "#F7F9FC"
    ink = "#E8EDF3" if th == "dark" else "#16233A"
    muted = "#A9B4C1" if th == "dark" else "#5B6B82"
    grid = "#2E3A4B" if th == "dark" else "#DDE3EA"
    card = "#1F2937" if th == "dark" else "#FFFFFF"

    def rgb(h: str) -> "RGBColor":
        return RGBColor.from_string(h.lstrip("#").upper())

    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    blank = prs.slide_layouts[6]

    def slide(title: str = "", kicker: str = "") -> Any:
        s = prs.slides.add_slide(blank)
        s.background.fill.solid(); s.background.fill.fore_color.rgb = rgb(bg)
        band = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, Inches(0.14)); band.fill.solid(); band.fill.fore_color.rgb = rgb(cat[0]); band.line.fill.background()
        for i, c in enumerate(cat[1:5]):                      # a short run of palette colours on the band: the deck is colourful, not just blue
            sw = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(11.4 + i * 0.4), 0, Inches(0.4), Inches(0.14)); sw.fill.solid(); sw.fill.fore_color.rgb = rgb(c); sw.line.fill.background()
        if kicker:
            text(s, kicker.upper(), 0.6, 0.3, 9, 0.3, 11, True, cat[0])
        if title:
            text(s, title, 0.6, 0.55, 12.1, 0.9, 28, True, ink)
        return s

    def text(s: Any, t: str, x: float, y: float, w: float, h: float, size: int = 16, bold: bool = False, color: str = ink, align: Any = PP_ALIGN.LEFT, font: str = "") -> Any:
        tb = s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h)); tf = tb.text_frame; tf.word_wrap = True
        p = tf.paragraphs[0]; p.alignment = align; r = p.add_run(); r.text = _plain(t); r.font.size = Pt(size); r.font.bold = bold; r.font.color.rgb = rgb(color)
        if font:
            r.font.name = font
        return tb

    def lines(s: Any, items: List[Tuple[str, str]], x: float, y: float, w: float, h: float, size: int = 16) -> None:
        tb = s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h)); tf = tb.text_frame; tf.word_wrap = True
        for i, (kind, t) in enumerate(items):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            r = p.add_run(); r.text = ("•  " if kind == "bullet" else "") + _plain(t); r.font.size = Pt(size + (3 if kind == "head" else 0))
            r.font.bold = kind == "head"; r.font.color.rgb = rgb(cat[0] if kind == "head" else ink); p.space_after = Pt(8)

    def table(s: Any, cols: List[str], rows: List[List[Any]], x: float, y: float, w: float, size: int = 11) -> None:
        cols = cols[:8]; rows = [r[:8] for r in rows]
        gs = s.shapes.add_table(len(rows) + 1, len(cols), Inches(x), Inches(y), Inches(w), Inches(0.38 * (len(rows) + 1)))
        tbl = gs.table
        for ci, c in enumerate(cols):
            cell = tbl.cell(0, ci); cell.text = _plain(c)[:40]; cell.fill.solid(); cell.fill.fore_color.rgb = rgb(cat[0])
            for p in cell.text_frame.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(size); r.font.bold = True; r.font.color.rgb = rgb(_ink(cat[0]))
        for ri, row in enumerate(rows, start=1):
            for ci in range(len(cols)):
                v = row[ci] if ci < len(row) else ""
                cell = tbl.cell(ri, ci); cell.text = (f"{v:,.4g}" if isinstance(v, float) else f"{v:,}" if isinstance(v, int) and not isinstance(v, bool) else _plain(v))[:48]
                fill = _mix(cat[0], bg, 0.9) if ri % 2 == 0 else card
                cell.fill.solid(); cell.fill.fore_color.rgb = rgb(fill)
                for p in cell.text_frame.paragraphs:
                    if isinstance(v, (int, float)):
                        p.alignment = PP_ALIGN.RIGHT
                    for r in p.runs:
                        r.font.size = Pt(size); r.font.color.rgb = rgb(ink)

    def data_slide(title: str, cols: List[str], rows: List[List[Any]], total: Optional[int] = None) -> None:
        shown = rows[:12]
        s = slide(title + " · data", "Data")
        table(s, cols, shown, 0.6, 1.6, 12.1)
        n = total if total is not None else len(rows)
        if n > len(shown):
            text(s, f"First {len(shown)} of {n:,} rows. The Excel export has every row.", 0.6, 6.7, 12, 0.4, 12, False, muted)

    # title slide
    s = prs.slides.add_slide(blank)
    s.background.fill.solid(); s.background.fill.fore_color.rgb = rgb(_mix(cat[0], "#000000", 0.55) if th == "light" else "#0F1A2B")
    for i in range(6):
        b = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(i * 13.333 / 6), Inches(6.9), Inches(13.333 / 6), Inches(0.6)); b.fill.solid(); b.fill.fore_color.rgb = rgb(cat[i % len(cat)]); b.line.fill.background()
    text(s, m.title, 0.9, 2.2, 11.5, 1.6, 40, True, "#FFFFFF")
    if m.subtitle:
        text(s, m.subtitle, 0.9, 3.9, 11.5, 0.8, 20, False, "#DCE6F2")
    text(s, " · ".join(x for x in (f"{m.env} / {m.db}".strip(" /"), m.palette["name"] + " colours") if x), 0.9, 5.0, 11.5, 0.4, 13, False, "#B8C7DA")

    if m.what_changed.strip():
        s = slide("What changed", "Rebuilt report")
        items = [("bullet", re.sub(r"^[-*]\s+", "", ln)) for ln in m.what_changed.splitlines() if ln.strip()]
        lines(s, items[:9], 0.6, 1.7, 12.1, 5, 16)
    if m.kpis:
        for k0 in range(0, len(m.kpis), 6):
            s = slide("Key figures" if k0 == 0 else "Key figures (continued)", "Summary")
            for i, k in enumerate(m.kpis[k0:k0 + 6]):
                col, row = i % 3, i // 3
                x, y = 0.6 + col * 4.1, 1.8 + row * 2.4
                box = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y), Inches(3.9), Inches(2.1))
                tone = cat[i % 4]
                box.fill.solid(); box.fill.fore_color.rgb = rgb(_mix(tone, bg, 0.82) if th == "light" else _mix(tone, bg, 0.7)); box.line.color.rgb = rgb(tone); box.line.width = Pt(1.5)
                text(s, k["label"], x + 0.2, y + 0.15, 3.5, 0.4, 13, False, muted)
                text(s, k["value"], x + 0.2, y + 0.6, 3.5, 0.9, 34, True, ink)
                if k.get("delta"):
                    text(s, k["delta"], x + 0.2, y + 1.55, 3.5, 0.4, 13, True, m.palette["status"]["good" if k["tone"] == "good" else "bad" if k["tone"] == "bad" else "info"] if th == "light" else ink)
    if m.markdown.strip():
        items: List[Tuple[str, str]] = []
        for node in common.parse_markdown(m.markdown):
            t = node["type"]
            if t == "heading":
                items.append(("head", node["text"]))
            elif t == "para":
                items.append(("para", node["text"]))
            elif t in ("bullets", "numbered"):
                items += [("bullet", i) for i in node["items"]]
            elif t == "quote":
                items.append(("para", node["text"]))
        for k0 in range(0, len(items), 8):
            s = slide("Summary" if k0 == 0 else "Summary (continued)", "Narrative")
            lines(s, items[k0:k0 + 8], 0.6, 1.6, 12.1, 5.4, 16)

    for spec in m.charts:
        s = slide(spec.get("title") or "Chart", spec.get("type", "chart").replace("_", " "))
        kind = spec.get("type")
        placed = False
        if kind in PPT_NATIVE and spec.get("series"):
            try:
                ser = spec["series"]
                horizontal = bool(spec.get("horizontal"))
                if kind == "scatter":
                    cd = XyChartData()
                    for x in ser:
                        sr = cd.add_series(str(x["name"]))
                        for p in x.get("values", [])[:2000]:
                            px, py = _pt(p)
                            if _num(px) is not None and _num(py) is not None:
                                sr.add_data_point(px, py)
                    ctype = XL_CHART_TYPE.XY_SCATTER
                else:
                    cd = CategoryChartData(); cd.categories = [str(v) for v in (spec.get("labels") or [])]
                    for x in ser[:24]:
                        cd.add_series(str(x["name"]), [_num(v) for v in x.get("values", [])][:len(cd.categories)])
                    ctype = {"bar": XL_CHART_TYPE.BAR_CLUSTERED if horizontal else XL_CHART_TYPE.COLUMN_CLUSTERED,
                             "horizontal_bar": XL_CHART_TYPE.BAR_STACKED if spec.get("stacked") else XL_CHART_TYPE.BAR_CLUSTERED,
                             "stacked_bar": XL_CHART_TYPE.BAR_STACKED if horizontal else XL_CHART_TYPE.COLUMN_STACKED,
                             "line": XL_CHART_TYPE.LINE_MARKERS if len(cd.categories) <= 40 else XL_CHART_TYPE.LINE,
                             "area": XL_CHART_TYPE.AREA_STACKED if spec.get("stacked") else XL_CHART_TYPE.AREA,
                             "pie": XL_CHART_TYPE.PIE, "doughnut": XL_CHART_TYPE.DOUGHNUT, "radar": XL_CHART_TYPE.RADAR_MARKERS}[kind]
                gf = s.shapes.add_chart(ctype, Inches(0.6), Inches(1.5), Inches(12.1), Inches(5.4), cd); ch = gf.chart
                ch.font.size = Pt(12); ch.font.color.rgb = rgb(ink)
                ch.has_legend = len(ser) > 1 or kind in ("pie", "doughnut")
                if ch.has_legend:
                    ch.legend.position = XL_LEGEND_POSITION.BOTTOM; ch.legend.include_in_layout = False; ch.legend.font.color.rgb = rgb(ink)
                plot = ch.plots[0]
                if kind in ("pie", "doughnut"):
                    for pi, pt in enumerate(plot.series[0].points):
                        pt.format.fill.solid(); pt.format.fill.fore_color.rgb = rgb(cat[pi % len(cat)])
                else:
                    for si, sr in enumerate(plot.series):
                        c = cat[si % len(cat)]
                        if kind in ("line", "radar", "scatter"):
                            sr.format.line.color.rgb = rgb(c); sr.format.line.width = Pt(2.5)
                            try:
                                sr.smooth = False; sr.marker.format.fill.solid(); sr.marker.format.fill.fore_color.rgb = rgb(c); sr.marker.format.line.color.rgb = rgb(c)
                            except Exception:                              # noqa: BLE001
                                pass
                        else:
                            sr.format.fill.solid(); sr.format.fill.fore_color.rgb = rgb(c)
                    try:
                        va = ch.value_axis; va.has_major_gridlines = True; va.major_gridlines.format.line.color.rgb = rgb(grid)
                        va.tick_labels.font.color.rgb = rgb(muted); va.format.line.fill.background()
                        ca = ch.category_axis; ca.tick_labels.font.color.rgb = rgb(muted); ca.format.line.color.rgb = rgb(grid)
                    except Exception:                                      # noqa: BLE001
                        pass
                    try:                                                   # the same axis rules as the page: % on a share and a scale that stops at 100, separators on counts, named axes, rows top-down
                        vf = spec.get("value_format") or {}
                        va = ch.value_axis
                        va.tick_labels.number_format = '0.##"%"' if vf.get("kind") == "percent" else "#,##0.##"
                        va.tick_labels.number_format_is_linked = False
                        if vf.get("axis_max"):
                            va.minimum_scale, va.maximum_scale, va.major_unit = 0, float(vf["axis_max"]), float(vf["axis_max"]) / 4
                        if kind != "scatter":
                            for axis_, name_ in ((ch.category_axis, spec.get("x_label")), (va, spec.get("y_label"))):
                                if name_:
                                    axis_.has_title = True; axis_.axis_title.text_frame.text = str(name_)
                                    axis_.axis_title.text_frame.paragraphs[0].runs[0].font.size = Pt(11); axis_.axis_title.text_frame.paragraphs[0].runs[0].font.color.rgb = rgb(muted)
                            if horizontal:
                                from pptx.enum.chart import XL_AXIS_CROSSES
                                ch.category_axis.reverse_order = True; ch.category_axis.crosses = XL_AXIS_CROSSES.MAXIMUM
                    except Exception:                                      # noqa: BLE001
                        pass
                placed = True
            except Exception:                                              # noqa: BLE001
                placed = False
                s = slide(spec.get("title") or "Chart", spec.get("type", "chart").replace("_", " "))   # a clean slide for the picture
        if not placed:
            png = _png(m, spec, "light")
            s.shapes.add_picture(io.BytesIO(png), Inches(1.6), Inches(1.45), height=Inches(5.5))
        if spec.get("note"):
            text(s, spec["note"], 0.6, 6.95, 12.1, 0.4, 11, False, muted)
        cols, rows = _series_rows(spec)
        if rows:
            data_slide(spec.get("title") or "Chart", cols, rows)
    for t in m.tables:
        for k0 in range(0, max(1, len(t["rows"])), 12):
            if k0 and k0 >= 36:
                break
            s = slide(t["name"] + (" (continued)" if k0 else ""), "Table")
            table(s, t["columns"], t["rows"][k0:k0 + 12], 0.6, 1.6, 12.1)
        if len(t["rows"]) > 36:
            text(s, f"First 36 of {t['total_rows']:,} rows. The Excel export has every row.", 0.6, 6.7, 12, 0.4, 12, False, muted)
    for q in m.queries[:12]:
        s = slide(f"Query {q['query_id']}", "Behind the numbers")
        text(s, q.get("purpose") or "", 0.6, 1.5, 12.1, 0.5, 14, False, muted)
        text(s, (q.get("sql") or "")[:1100], 0.6, 2.1, 12.1, 4.6, 11, False, ink, font="Consolas")

    cp = prs.core_properties
    cp.author = cp.last_modified_by = cp.comments = cp.keywords = cp.category = ""
    cp.title = m.title
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------------------------------------------------------------ Excel
def _sheet_name(base: str, used: set) -> str:
    n = re.sub(r"[\[\]:*?/\\]", " ", base).strip()[:28] or "Sheet"
    k, cand = 2, n
    while cand.lower() in used:
        cand = f"{n[:25]} {k}"; k += 1
    used.add(cand.lower())
    return cand


def render_xlsx(m: "export_model.Model") -> bytes:
    import xlsxwriter

    cat, tone = m.cat("light"), m.tone("light")
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True, "nan_inf_to_errors": True, "strings_to_formulas": False, "strings_to_urls": False})
    wb.set_properties({"title": m.title, "author": "", "company": "", "comments": ""})
    f_title = wb.add_format({"bold": True, "font_size": 20, "font_color": cat[0]})
    f_sub = wb.add_format({"font_size": 12, "font_color": "#5B6B82"})
    f_hdr = wb.add_format({"bold": True, "font_color": _ink(cat[0]), "bg_color": cat[0], "border": 1, "border_color": _tint(cat[0], .5), "text_wrap": True, "valign": "vcenter"})
    f_txt = wb.add_format({"text_wrap": True, "valign": "top"})
    f_num = wb.add_format({"num_format": "#,##0.##"})
    f_band = wb.add_format({"bg_color": _tint(cat[0], .9)})
    used: set = {"overview", "charts", "queries", "palette"}
    ov = wb.add_worksheet("Overview"); chs = wb.add_worksheet("Charts")
    ov.hide_gridlines(2); ov.set_column(0, 0, 3); ov.set_column(1, 1, 34); ov.set_column(2, 3, 26); ov.set_column(4, 4, 70)
    ov.write_string(0, 1, m.title, f_title)
    if m.subtitle:
        ov.write_string(1, 1, m.subtitle, f_sub)
    ov.write_string(2, 1, " · ".join(x for x in (f"{m.env} / {m.db}".strip(" /"), m.palette["name"] + " colours") if x), f_sub)
    r = 4
    if m.what_changed.strip():
        ov.write_string(r, 1, "What changed", wb.add_format({"bold": True, "font_size": 14, "font_color": cat[1]})); r += 1
        for ln in m.what_changed.splitlines():
            if ln.strip():
                ov.merge_range(r, 1, r, 4, _plain(re.sub(r"^[-*]\s+", "• ", ln)), f_txt); r += 1
        r += 1
    if m.kpis:
        ov.write_string(r, 1, "Key figures", wb.add_format({"bold": True, "font_size": 14, "font_color": cat[0]})); r += 1
        for i, k in enumerate(m.kpis):
            tc = cat[i % 4]
            fl = wb.add_format({"bold": True, "bg_color": _tint(tc, .85), "left": 5, "left_color": tc, "valign": "vcenter"})
            fv = wb.add_format({"bold": True, "font_size": 14, "bg_color": _tint(tc, .85), "align": "right", "valign": "vcenter"})
            fd = wb.add_format({"bg_color": _tint(tc, .85), "font_color": m.palette["status"]["good" if k["tone"] == "good" else "bad" if k["tone"] == "bad" else "info"], "bold": True})
            ov.write_string(r, 1, k["label"], fl); ov.write_string(r, 2, k["value"], fv); ov.write_string(r, 3, k.get("delta", ""), fd); r += 1
        r += 1
    if m.markdown.strip():
        ov.write_string(r, 1, "Summary", wb.add_format({"bold": True, "font_size": 14, "font_color": cat[0]})); r += 1
        for node in common.parse_markdown(m.markdown):
            t = node["type"]
            if t == "heading":
                ov.write_string(r, 1, _plain(node["text"]), wb.add_format({"bold": True, "font_color": cat[2]})); r += 1
            elif t in ("para", "quote"):
                ov.merge_range(r, 1, r, 4, _plain(node["text"]), f_txt); ov.set_row(r, 15 * max(1, len(node["text"]) // 110 + 1)); r += 1
            elif t in ("bullets", "numbered"):
                for it in node["items"]:
                    ov.merge_range(r, 1, r, 4, "• " + _plain(it), f_txt); ov.set_row(r, 15 * max(1, len(it) // 110 + 1)); r += 1
        r += 1
    chs.hide_gridlines(2)
    chs.write_string(0, 0, "Charts are native Excel charts: click one to change its colours or type. The numbers are on the Data sheets.", f_sub)

    cx, cy, placed_n = 0, 2, 0
    for ci, spec in enumerate(m.charts):
        cols, rows = _series_rows(spec)
        name = _sheet_name(f"Data {ci + 1} {spec.get('title') or ''}", used)
        ws = wb.add_worksheet(name); ws.freeze_panes(1, 0)
        for j, c in enumerate(cols):
            ws.write_string(0, j, _plain(c), f_hdr)
        ws.set_row(0, 22)
        for i, row in enumerate(rows, start=1):
            for j, v in enumerate(row):
                n = _num(v)
                if n is not None:
                    ws.write_number(i, j, n, f_num)
                elif v is not None:
                    ws.write_string(i, j, str(v)[:2000])
        last = len(rows)
        for j in range(len(cols)):
            ws.set_column(j, j, 18 if j else 26)
        if last:
            ws.conditional_format(1, 0, last, max(0, len(cols) - 1), {"type": "formula", "criteria": "=MOD(ROW(),2)=0", "format": f_band})
            if spec.get("type") == "heatmap":
                ws.conditional_format(1, 1, last, len(cols) - 1, {"type": "3_color_scale", "min_color": tone["seq"][0], "mid_color": tone["seq"][3], "max_color": tone["seq"][-1]})
            elif len(cols) > 1 and last <= 2000:
                ws.conditional_format(1, 1, last, 1, {"type": "data_bar", "bar_color": _mix(cat[0], "#FFFFFF", .45), "bar_solid": True})
        ws.autofilter(0, 0, max(last, 1), max(0, len(cols) - 1))
        # the native chart
        kind = spec.get("type")
        chart = None
        if last and kind in XLS_NATIVE and kind != "scatter" or (last and kind == "scatter"):
            n = len(spec.get("series") or []) if kind not in ("histogram",) else 1
            sub = None
            base = {"bar": "column", "horizontal_bar": "bar", "stacked_bar": "bar" if spec.get("horizontal") else "column", "line": "line", "area": "area", "pie": "pie",
                    "doughnut": "doughnut", "scatter": "scatter", "radar": "radar", "mixed": "column", "histogram": "column"}[kind]
            if kind == "bar" and spec.get("horizontal"):
                base = "bar"
            if kind in ("stacked_bar",) or (kind in ("bar", "horizontal_bar") and spec.get("stacked")):
                sub = "stacked"
            chart = wb.add_chart({"type": base, **({"subtype": sub} if sub else {})})
            if kind == "scatter":
                for k in range(len(spec.get("series") or [])):
                    pts = [i for i, rw in enumerate(rows, start=1) if rw[0] == spec["series"][k]["name"]]
                    if pts:
                        chart.add_series({"name": str(spec["series"][k]["name"]), "categories": [name, pts[0], 1, pts[-1], 1], "values": [name, pts[0], 2, pts[-1], 2],
                                          "marker": {"type": "circle", "size": 7, "fill": {"color": cat[k % len(cat)]}, "border": {"color": cat[k % len(cat)]}}})
            elif kind in ("pie", "doughnut"):
                chart.add_series({"name": cols[1] if len(cols) > 1 else "", "categories": [name, 1, 0, last, 0], "values": [name, 1, 1, last, 1],
                                  "points": [{"fill": {"color": cat[i % len(cat)]}} for i in range(last)]})
            else:
                line = wb.add_chart({"type": "line"}) if kind == "mixed" else None
                for k in range(1, len(cols)):
                    c = cat[(k - 1) % len(cat)]
                    sr = {"name": [name, 0, k], "categories": [name, 1, 0, last, 0], "values": [name, 1, k, last, k]}
                    is_line = kind == "mixed" and (spec["series"][k - 1].get("type") == "line")
                    if base in ("line", "radar") or is_line:
                        sr.update({"line": {"color": c, "width": 2.5}, "marker": {"type": "circle", "size": 6, "fill": {"color": c}, "border": {"color": c}}})
                    else:
                        sr.update({"fill": {"color": c}, "border": {"none": True}, "gap": 80})
                    (line if is_line else chart).add_series(sr)
                if line is not None:
                    chart.combine(line)
            chart.set_title({"name": spec.get("title") or "", "name_font": {"size": 13, "color": "#16233A"}})
            chart.set_legend({"position": "bottom"} if (n > 1 or kind in ("pie", "doughnut")) else {"none": True})
            if kind not in ("pie", "doughnut", "radar"):
                vf = spec.get("value_format") or {}
                y_opts = {"major_gridlines": {"visible": True, "line": {"color": "#E3E8EE"}}, "num_format": '0.##"%"' if vf.get("kind") == "percent" else "#,##0",
                          "name": spec.get("y_label") or "", "name_font": {"size": 9, "bold": False}}
                if vf.get("axis_max"):
                    y_opts.update({"min": 0, "max": vf["axis_max"], "major_unit": vf["axis_max"] / 4})
                chart.set_y_axis(y_opts)
                if spec.get("x_label") and kind != "scatter":
                    chart.set_x_axis({"name": spec["x_label"], "name_font": {"size": 9, "bold": False}})
            chart.set_chartarea({"border": {"none": True}}); chart.set_size({"width": 640, "height": 360})
            chs.insert_chart(cy, cx * 11, chart)
            placed_n += 1
            cx += 1
            if cx == 2:
                cx = 0; cy += 20
        elif last:
            chs.write_string(cy, cx * 11, f"“{spec.get('title') or kind}” ({kind}) has no native Excel chart: its numbers are on sheet “{name}”.", f_sub)
            cy += 2
    for t in m.tables:
        name = _sheet_name(t["name"], used)
        ws = wb.add_worksheet(name); ws.freeze_panes(1, 0)
        for j, c in enumerate(t["columns"]):
            ws.write_string(0, j, c, f_hdr); ws.set_column(j, j, max(12, min(40, len(c) + 4)))
        for i, row in enumerate(t["rows"], start=1):
            for j, v in enumerate(row):
                n = _num(v)
                if n is not None:
                    ws.write_number(i, j, n, f_num)
                elif v is not None:
                    ws.write_string(i, j, str(v)[:2000])
        last = len(t["rows"])
        if last:
            ws.conditional_format(1, 0, last, max(0, len(t["columns"]) - 1), {"type": "formula", "criteria": "=MOD(ROW(),2)=0", "format": f_band})
            for j in range(len(t["columns"])):
                if any(isinstance(rw[j] if j < len(rw) else None, (int, float)) for rw in t["rows"][:50]):
                    ws.conditional_format(1, j, last, j, {"type": "2_color_scale", "min_color": "#FFFFFF", "max_color": _mix(cat[0], "#FFFFFF", .55)})
        ws.autofilter(0, 0, max(last, 1), max(0, len(t["columns"]) - 1))
    if m.queries:
        ws = wb.add_worksheet("Queries"); ws.set_column(0, 0, 14); ws.set_column(1, 1, 40); ws.set_column(2, 2, 100)
        for j, c in enumerate(("Query", "Purpose", "SQL")):
            ws.write_string(0, j, c, f_hdr)
        for i, q in enumerate(m.queries, start=1):
            ws.write_string(i, 0, q["query_id"]); ws.write_string(i, 1, q.get("purpose", "")); ws.write_string(i, 2, q.get("sql", "")[:30000], wb.add_format({"font_name": "Consolas", "text_wrap": True, "valign": "top"}))
    pl = wb.add_worksheet("Palette"); pl.set_column(0, 0, 22); pl.set_column(1, 1, 14); pl.set_column(2, 2, 60)
    pl.write_string(0, 0, f"Colours: {m.palette['name']}", f_title); pl.write_string(1, 0, m.palette.get("note", ""), f_sub)
    rr = 3
    for label, items in (("Categories", cat), ("Sequential (low to high)", tone["seq"]), ("Diverging", tone["div"]), ("Status", list(m.palette["status"].values()))):
        pl.write_string(rr, 0, label, wb.add_format({"bold": True})); rr += 1
        for i, c in enumerate(items):
            pl.write_string(rr, 0, "", wb.add_format({"bg_color": c})); pl.write_string(rr, 1, c); rr += 1
        rr += 1
    pl.write_string(rr, 0, "Change the palette by asking for another export (palette parameter); charts here are native and can also be recoloured in Excel.", f_sub)
    wb.close()
    return buf.getvalue()


# ------------------------------------------------------------------------------------------------------------------------ Word and PDF
def _md_cell(v: Any) -> str:
    return (f"{v:,.4g}" if isinstance(v, float) else f"{v:,}" if isinstance(v, int) and not isinstance(v, bool) else str(v if v is not None else "")).replace("|", "¦").replace("\n", " ")[:80]


def _document_parts(m: "export_model.Model") -> Tuple[str, List[Dict[str, Any]]]:
    # the figure caption carries the chart's title, so the picture does not repeat it; a chart whose title is the document's title is captioned
    # with what its axes show instead (the title is already the headline)
    from . import normalise
    charts: List[Dict[str, Any]] = []
    for c in m.charts:
        cap = c.get("title", "")
        if normalise.same_text(cap, m.title):
            cap = normalise.axis_subtitle(c)
        charts.append({"title": cap, "png": _png(m, dict(c, title="") if c.get("title") else c, "light")})
    md: List[str] = []
    if m.what_changed.strip():
        md.append("# What changed\n\n" + m.what_changed.strip())
    if m.kpis:
        md.append("# Key figures\n\n| Measure | Value | Change |\n|---|---|---|\n" + "\n".join(f"| {_md_cell(k['label'])} | {_md_cell(k['value'])} | {_md_cell(k.get('delta', ''))} |" for k in m.kpis))
    text = m.markdown.strip()
    placed = {int(x) - 1 for x in re.findall(r"\[\[chart:(\d+)\]\]", text)}
    rest = [f"[[chart:{i + 1}]]" for i in range(len(charts)) if i not in placed]
    if text:
        md.append(text)
    if rest:
        md.append(("# Charts\n\n" if not text and (len(rest) > 1 or m.tables or m.kpis or m.queries) else "") + "\n\n".join(rest))
    for t in m.tables:
        rows = t["rows"][:200]
        md.append(f"# {t['name']}\n\n" + (t["caption"] + "\n\n" if t.get("caption") and not normalise.same_text(t["caption"], t["name"]) else "") + "| " + " | ".join(_md_cell(c) for c in t["columns"]) + " |\n|" + "---|" * len(t["columns"]) + "\n"
                  + "\n".join("| " + " | ".join(_md_cell(v) for v in r) + " |" for r in rows) + (f"\n\nFirst {len(rows)} of {t['total_rows']:,} rows." if t["total_rows"] > len(rows) else ""))
    if m.queries:
        md.append("# Queries behind this\n\n" + "\n\n".join(f"**{q['query_id']}**" + (f" — {q['purpose']}" if q.get("purpose") else "") + f"\n\n```sql\n{q.get('sql', '')[:6000]}\n```" for q in m.queries))
    return "\n\n".join(md), charts


def _doc_theme(m: "export_model.Model", cover: bool) -> Dict[str, Any]:
    from . import theme
    th = theme.normalize({"brand": m.cat("light")[0]})
    th["cover"] = cover
    th["toc"] = False
    return th


def render_docx(m: "export_model.Model") -> bytes:
    from . import docx_out
    md, charts = _document_parts(m)
    return docx_out.render_markdown_docx(md, m.title, charts, m.env, m.db, theme=_doc_theme(m, cover=False))


def render_pdf(m: "export_model.Model") -> bytes:
    from . import typst_pdf
    md, charts = _document_parts(m)
    return typst_pdf.render_markdown_pdf(md, m.title, charts, m.env, m.db, theme=_doc_theme(m, cover=False))
