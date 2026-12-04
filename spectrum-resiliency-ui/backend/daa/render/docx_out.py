"""
Word (.docx) output with python-docx: the same report model / light markdown the PDF uses, as a document people
can edit, comment on and paste into their own templates.

What the document gets
  * cover block (brand line, logo, title, subtitle, meta line) or a compact title band when the theme says no cover
  * a real Word table of contents field (Word fills it on open / F9) when the theme asks for one
  * styled headings in the theme colours, numbered headings when requested, body font / size from the theme
  * running header (title | brand or logo) and footer (meta | "Page X of Y") built from Word fields
  * tables with a coloured header row, zebra striping, right-aligned numbers, repeat-header rows, autofit;
    very wide tables go into a landscape section of their own
  * charts and images as PNG (charts are rendered server side, the same picture the PDF shows), with captions
  * KPI cards as a one-row table, code in a monospace shaded paragraph, quotes, bullet/numbered lists,
    inline bold / italic / code / links
  * an appendix of the queries behind the numbers (same as the PDF)

Entry points: render_markdown_docx (create_file kind=docx) and render_report_docx (build_report formats=docx).
"""
from __future__ import annotations

import datetime as dt
import io
import logging
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..config import get_config
from . import common, normalise

log = logging.getLogger("daa.render.docx")

PAGE_MM = {"a4": (210, 297), "letter": (215.9, 279.4), "legal": (215.9, 355.6), "a3": (297, 420), "tabloid": (279.4, 431.8)}
MONO = "Consolas"


def _rgb(hex_: str):
    from docx.shared import RGBColor
    h = (hex_ or "#000000").lstrip("#")
    return RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _shade(cell, hex_: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear"); shd.set(qn("w:color"), "auto"); shd.set(qn("w:fill"), (hex_ or "#FFFFFF").lstrip("#"))
    tcPr.append(shd)


def _cell_margins(table, top: int = 40, bottom: int = 40, left: int = 80, right: int = 80) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    tblPr = table._tbl.tblPr
    mar = OxmlElement("w:tblCellMar")
    for side, val in (("top", top), ("left", left), ("bottom", bottom), ("right", right)):
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:w"), str(val)); el.set(qn("w:type"), "dxa")
        mar.append(el)
    tblPr.append(mar)


def _borders(table, color: str, inner: str = "E3EBF3") -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    tblPr = table._tbl.tblPr
    b = OxmlElement("w:tblBorders")
    for side, col, sz in (("top", color, 8), ("bottom", color, 8), ("left", "FFFFFF", 0), ("right", "FFFFFF", 0), ("insideH", inner, 4), ("insideV", "FFFFFF", 0)):
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:val"), "single" if sz else "nil"); el.set(qn("w:sz"), str(sz)); el.set(qn("w:space"), "0"); el.set(qn("w:color"), col.lstrip("#"))
        b.append(el)
    tblPr.append(b)


def _repeat_header(row) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    trPr = row._tr.get_or_add_trPr()
    el = OxmlElement("w:tblHeader")
    el.set(qn("w:val"), "true")
    trPr.append(el)


def _field(paragraph, instr: str, placeholder: str = "") -> None:
    """A Word field (PAGE, NUMPAGES, TOC ...) that Word evaluates on open."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    run = paragraph.add_run()
    b = OxmlElement("w:fldChar"); b.set(qn("w:fldCharType"), "begin"); b.set(qn("w:dirty"), "true")
    it = OxmlElement("w:instrText"); it.set(qn("xml:space"), "preserve"); it.text = f" {instr} "
    s = OxmlElement("w:fldChar"); s.set(qn("w:fldCharType"), "separate")
    t = OxmlElement("w:t"); t.text = placeholder
    e = OxmlElement("w:fldChar"); e.set(qn("w:fldCharType"), "end")
    for el in (b, it, s, t, e):
        run._r.append(el)


def _para_shading(paragraph, hex_: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    pPr = paragraph._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear"); shd.set(qn("w:color"), "auto"); shd.set(qn("w:fill"), hex_.lstrip("#"))
    pPr.append(shd)


def _para_border_left(paragraph, hex_: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    pPr = paragraph._p.get_or_add_pPr()
    pb = OxmlElement("w:pBdr")
    el = OxmlElement("w:left")
    el.set(qn("w:val"), "single"); el.set(qn("w:sz"), "18"); el.set(qn("w:space"), "8"); el.set(qn("w:color"), hex_.lstrip("#"))
    pb.append(el)
    pPr.append(pb)


def _para_border_bottom(paragraph, hex_: str, sz: int = 8) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    pPr = paragraph._p.get_or_add_pPr()
    pb = OxmlElement("w:pBdr")
    el = OxmlElement("w:bottom")
    el.set(qn("w:val"), "single"); el.set(qn("w:sz"), str(sz)); el.set(qn("w:space"), "2"); el.set(qn("w:color"), hex_.lstrip("#"))
    pb.append(el)
    pPr.append(pb)


def _anchor_picture(paragraph, png: bytes, width_mm: float, behind: bool = True, h_align: str = "center", v_align: str = "center") -> None:
    """A floating picture anchored to the page (behind the text when `behind`): the Word watermark. Built from the
    inline picture python-docx creates, re-parented into a wp:anchor so it repeats wherever the paragraph does (headers)."""
    from docx.oxml import parse_xml
    from docx.shared import Mm
    run = paragraph.add_run()
    shape = run.add_picture(io.BytesIO(png), width=Mm(width_mm))
    inline = shape._inline
    extent = inline.extent
    doc_pr = inline.docPr
    ns = ('xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
          'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
    anchor = parse_xml(
        f'<wp:anchor {ns} distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="251658240" behindDoc="{1 if behind else 0}" '
        f'locked="0" layoutInCell="1" allowOverlap="1"><wp:simplePos x="0" y="0"/>'
        f'<wp:positionH relativeFrom="page"><wp:align>{h_align}</wp:align></wp:positionH>'
        f'<wp:positionV relativeFrom="page"><wp:align>{v_align}</wp:align></wp:positionV>'
        f'<wp:extent cx="{extent.cx}" cy="{extent.cy}"/><wp:effectExtent l="0" t="0" r="0" b="0"/><wp:wrapNone/>'
        f'<wp:docPr id="{doc_pr.id}" name="{doc_pr.name}"/><wp:cNvGraphicFramePr/></wp:anchor>')
    anchor.append(inline.graphic)
    inline.getparent().replace(inline, anchor)


def _hyperlink(paragraph, url: str, text: str, color: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    part = paragraph.part
    r_id = part.relate_to(url, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink", is_external=True)
    link = OxmlElement("w:hyperlink"); link.set(qn("r:id"), r_id)
    r = OxmlElement("w:r"); rPr = OxmlElement("w:rPr")
    c = OxmlElement("w:color"); c.set(qn("w:val"), color.lstrip("#")); rPr.append(c)
    u = OxmlElement("w:u"); u.set(qn("w:val"), "single"); rPr.append(u)
    r.append(rPr)
    t = OxmlElement("w:t"); t.text = text; t.set(qn("xml:space"), "preserve"); r.append(t)
    link.append(r)
    paragraph._p.append(link)


class _Doc:
    def __init__(self, theme: Optional[Dict[str, Any]], table_max_rows: int) -> None:
        from docx import Document
        from docx.enum.section import WD_ORIENT
        from docx.shared import Mm, Pt
        from . import theme as _theme
        self.th = theme or _theme.flat(None)
        self.table_max_rows = table_max_rows
        self.doc = Document()
        self.images: Dict[str, Tuple[bytes, str]] = {}
        self.image_loader: Optional[Callable[[str], Optional[Tuple[bytes, str]]]] = None
        self.logo: Optional[Tuple[bytes, str]] = None
        self.assets: Dict[str, Tuple[bytes, str]] = {}      # watermark / cover_image / header_image / footer_image / heading_image
        self.figures = 0
        self.tables = 0
        th = self.th
        # page
        sec = self.doc.sections[0]
        w, h = PAGE_MM.get(str(th.get("page_size") or "a4"), PAGE_MM["a4"])
        if th.get("landscape"):
            sec.orientation = WD_ORIENT.LANDSCAPE
            w, h = h, w
        sec.page_width, sec.page_height = Mm(w), Mm(h)
        mm = float(th.get("margins_mm") or 18)
        sec.left_margin = sec.right_margin = Mm(mm)
        sec.top_margin, sec.bottom_margin = Mm(mm + 4), Mm(mm + 2)
        sec.header_distance = sec.footer_distance = Mm(8)
        self.body_width_mm = w - 2 * mm
        # styles
        normal = self.doc.styles["Normal"]
        normal.font.name = th.get("font_family") or "Calibri"
        normal.font.size = Pt(float(th.get("font_size") or 10) + 0.5)
        normal.font.color.rgb = _rgb(th["text"])
        normal.paragraph_format.space_after = Pt(5)
        normal.paragraph_format.line_spacing = 1.12
        self._east_asia(normal, normal.font.name)
        hfont = th.get("heading_family") or normal.font.name
        base = float(th.get("font_size") or 10)
        for lvl, size, color in ((1, base + 7, th["heading"]), (2, base + 3.5, th["heading"]), (3, base + 1.5, th["accent"]), (4, base + 0.5, th["text"])):
            st = self.doc.styles[f"Heading {lvl}"]
            st.font.name = hfont; st.font.size = Pt(size); st.font.bold = True; st.font.color.rgb = _rgb(color)
            st.font.italic = False
            st.paragraph_format.space_before = Pt(14 if lvl == 1 else 9 if lvl == 2 else 6)
            st.paragraph_format.space_after = Pt(4 if lvl <= 2 else 2)
            st.paragraph_format.keep_with_next = True
            self._east_asia(st, hfont)
        for name in ("List Bullet", "List Number"):
            try:
                self.doc.styles[name].paragraph_format.space_after = Pt(2)
            except KeyError:
                pass
        cap = self.doc.styles["Caption"]
        cap.font.size = Pt(max(7.5, base - 1)); cap.font.italic = True; cap.font.bold = False; cap.font.color.rgb = _rgb(th["muted"])
        cap.paragraph_format.space_after = Pt(8)
        self.heading_counters = [0, 0, 0, 0]

    @staticmethod
    def _east_asia(style, font_name: str) -> None:
        from docx.oxml.ns import qn
        rpr = style.element.get_or_add_rPr()
        rfonts = rpr.find(qn("w:rFonts"))
        if rfonts is None:
            from docx.oxml import OxmlElement
            rfonts = OxmlElement("w:rFonts"); rpr.append(rfonts)
        rfonts.set(qn("w:eastAsia"), font_name)

    # ------------------------------------------------------------------ images
    def set_assets(self, assets: Optional[Dict[str, Tuple[bytes, str]]]) -> None:
        for key, got in (assets or {}).items():
            if not got:
                continue
            if key == "logo":
                self.logo = got
            else:
                self.assets[key] = got

    def _asset_png(self, key: str) -> Optional[bytes]:
        got = self.assets.get(key)
        return self._png_bytes(*got) if got else None

    def load_image(self, source: str) -> Optional[Tuple[bytes, str]]:
        src = str(source or "").strip()
        if src.isdigit():
            src = f"file:{src}"
        hit = self.images.get(src) or self.images.get(src.lower())
        if hit:
            return hit
        if self.image_loader:
            try:
                got = self.image_loader(src)
                if got:
                    self.images[src] = got
                return got
            except Exception as exc:  # noqa: BLE001
                log.info("image %s not loaded: %s", src, exc)
        return None

    def _png_bytes(self, data: bytes, ext: str) -> Optional[bytes]:
        """python-docx embeds png/jpeg/gif/bmp/tiff; svg and webp are rasterised first."""
        from .. import images as _images
        data, ext = _images.embed_ready(data, ext)
        if ext in ("png", "jpeg", "jpg", "gif", "bmp", "tiff"):
            return data
        if ext == "svg":
            return _images.rasterize_svg(data)
        try:
            im = _images._open(data).convert("RGBA")
            buf = io.BytesIO(); im.save(buf, format="PNG")
            return buf.getvalue()
        except Exception:  # noqa: BLE001
            return None

    def picture(self, data: bytes, ext: str, caption: str = "", width: str = "", align: str = "center") -> None:
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Mm
        png = self._png_bytes(data, ext)
        if not png:
            self.para(f"[image not embeddable: {ext}]")
            return
        pct = int(re.sub(r"[^\d]", "", width or "") or 92)
        pct = max(5, min(pct, 100))
        w_mm = self.body_width_mm * pct / 100
        # don't upscale small logos past their natural size (96 dpi equivalent)
        try:
            from .. import images as _images
            im = _images._open(png)
            natural_mm = im.width / 96 * 25.4
            if natural_mm < w_mm and pct >= 90 and natural_mm < self.body_width_mm * 0.5:
                w_mm = natural_mm
        except Exception:  # noqa: BLE001
            pass
        p = self.doc.add_paragraph()
        p.alignment = {"left": WD_ALIGN_PARAGRAPH.LEFT, "right": WD_ALIGN_PARAGRAPH.RIGHT}.get(align, WD_ALIGN_PARAGRAPH.CENTER)
        p.paragraph_format.keep_with_next = bool(caption)
        p.paragraph_format.space_after = Mm(1)
        p.add_run().add_picture(io.BytesIO(png), width=Mm(w_mm))
        if caption:
            self.figures += 1
            c = self.doc.add_paragraph(style="Caption")
            c.alignment = p.alignment
            c.add_run(f"Figure {self.figures}. ").bold = True
            self._runs(c, caption)

    def image_ref(self, source: str, caption: str = "", width: str = "", align: str = "center") -> None:
        got = self.load_image(source)
        if not got:
            self.para(f"[image {source} not available]")
            return
        self.picture(got[0], got[1], caption, width or "80%", align)

    # ------------------------------------------------------------------ text
    def _runs(self, paragraph, text: str, size: Optional[float] = None, color: Optional[str] = None) -> None:
        from docx.shared import Pt
        for kind, t in common.inline_runs(text):
            if kind == "link":
                label, url = t.split("\t", 1)
                if url.startswith(("http://", "https://", "mailto:")):
                    _hyperlink(paragraph, url, label, self.th["accent"])
                else:
                    paragraph.add_run(label)
                continue
            if kind == "badge":
                word, _, extra = t.partition("\t")
                fill = {"Verified": "0B6B3A", "Inferred": "9A4A06", "Open": "1E3A8A"}.get(word, "334155")
                glyph = {"Verified": "\u2713 ", "Inferred": "~ ", "Open": "? "}.get(word, "")
                r = paragraph.add_run(" " + glyph + word.upper() + ((" \u00b7 " + extra) if extra else "") + " ")
                r.bold = True
                r.font.size = Pt(8)
                r.font.color.rgb = _rgb("FFFFFF")
                from docx.oxml import OxmlElement
                from docx.oxml.ns import qn
                shd = OxmlElement("w:shd")
                shd.set(qn("w:val"), "clear"); shd.set(qn("w:color"), "auto"); shd.set(qn("w:fill"), fill)
                r._r.get_or_add_rPr().append(shd)
                continue
            r = paragraph.add_run(t)
            if kind == "bold":
                r.bold = True
            elif kind == "italic":
                r.italic = True
            elif kind == "code":
                r.font.name = MONO; r.font.size = Pt((size or float(self.th.get("font_size") or 10)) - 0.5)
                r.font.color.rgb = _rgb(self.th["heading"])
            if size and kind != "code":
                r.font.size = Pt(size)
            if color:
                r.font.color.rgb = _rgb(color)

    def heading(self, level: int, text: str) -> None:
        level = max(1, min(level, 4))
        if self.th.get("number_headings"):
            self.heading_counters[level - 1] += 1
            for i in range(level, 4):
                self.heading_counters[i] = 0
            text = ".".join(str(c) for c in self.heading_counters[:level]) + "  " + text
        h = self.doc.add_heading(level=level)
        if level == 1 and self.assets.get("heading_image"):
            png = self._asset_png("heading_image")
            if png:
                from docx.shared import Mm
                h.add_run().add_picture(io.BytesIO(png), height=Mm(float((self.th.get("heading_image") or {}).get("height_mm") or 8)))
                h.add_run("  ")
        self._runs(h, text)
        if level == 1:
            _para_border_bottom(h, self.th["accent"], 10)
        if level <= 2:
            self._bookmark(h, level, text)

    def _bookmark(self, h, level: int, text: str) -> None:
        """A _Toc bookmark around the heading, so the contents list can link to it and ask Word for its page."""
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        n = len(self.__dict__.setdefault("_toc_entries", [])) + 1
        name = f"_Toc{900000 + n}"
        bs = OxmlElement("w:bookmarkStart"); bs.set(qn("w:id"), str(n)); bs.set(qn("w:name"), name)
        be = OxmlElement("w:bookmarkEnd"); be.set(qn("w:id"), str(n))
        ppr = h._p.find(qn("w:pPr"))
        if ppr is not None:
            ppr.addnext(bs)
        else:
            h._p.insert(0, bs)
        h._p.append(be)
        self._toc_entries.append((level, text, name))

    def _fill_toc(self) -> None:
        """The contents list as real entries (text, dot leader, PAGEREF field) in front of the placeholder paragraph. Word fills in the page numbers on open
        (updateFields); a reader that does not evaluate fields still sees every heading, linked."""
        anchor = self.__dict__.get("_toc_anchor")
        entries = self.__dict__.get("_toc_entries") or []
        if anchor is None:
            return
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        from docx.shared import Mm, Pt
        from docx.enum.text import WD_TAB_ALIGNMENT, WD_TAB_LEADER
        for level, text, name in entries:
            p = self.doc.add_paragraph()
            pf = p.paragraph_format
            pf.space_after = Pt(2); pf.space_before = Pt(0)
            pf.left_indent = Mm(0 if level == 1 else 6)
            pf.tab_stops.add_tab_stop(Mm(self.body_width_mm), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
            hl = OxmlElement("w:hyperlink"); hl.set(qn("w:anchor"), name); hl.set(qn("w:history"), "1")

            def run(txt=None, tab=False, level=level):
                r = OxmlElement("w:r")
                rpr = OxmlElement("w:rPr")
                if level == 1:
                    rpr.append(OxmlElement("w:b"))
                sz = OxmlElement("w:sz"); sz.set(qn("w:val"), "19" if level == 1 else "18"); rpr.append(sz)
                r.append(rpr)
                if tab:
                    r.append(OxmlElement("w:tab"))
                if txt is not None:
                    t = OxmlElement("w:t"); t.set(qn("xml:space"), "preserve"); t.text = txt; r.append(t)
                return r
            hl.append(run(re.sub(r"\s{2,}", " ", text)))
            hl.append(run(tab=True))
            for kind, val in (("begin", None), ("instr", " PAGEREF %s \\h " % name), ("separate", None), ("text", ""), ("end", None)):
                r = run()
                if kind == "instr":
                    it = OxmlElement("w:instrText"); it.set(qn("xml:space"), "preserve"); it.text = val; r.append(it)
                elif kind == "text":
                    t = OxmlElement("w:t"); t.text = val; r.append(t)
                else:
                    fc = OxmlElement("w:fldChar"); fc.set(qn("w:fldCharType"), kind)
                    if kind == "begin":
                        fc.set(qn("w:dirty"), "true")
                    r.append(fc)
                hl.append(r)
            p._p.append(hl)
            anchor._p.addprevious(p._p)
        anchor._p.getparent().remove(anchor._p)

    def para(self, text: str) -> None:
        p = self.doc.add_paragraph()
        self._runs(p, text)

    def list_(self, items: List[str], numbered: bool) -> None:
        style = "List Number" if numbered else "List Bullet"
        num_id = self._fresh_numbering() if numbered else None
        for it in items:
            p = self.doc.add_paragraph(style=style)
            if num_id is not None:
                p._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = num_id
            self._runs(p, it)

    def _fresh_numbering(self) -> Optional[int]:
        """A new w:num instance of the List Number definition so each numbered list restarts at 1."""
        try:
            style = self.doc.styles["List Number"]
            num_id = style.element.pPr.numPr.numId.val
            numbering = self.doc.part.numbering_part.numbering_definitions._numbering
            abstract_id = numbering.num_having_numId(num_id).abstractNumId.val
            new = numbering.add_num(abstract_id)
            new.add_lvlOverride(ilvl=0).add_startOverride(1)
            return new.numId
        except Exception as exc:  # noqa: BLE001
            log.debug("numbering restart unavailable: %s", exc)
            return None

    def code(self, code: str, lang: str = "") -> None:
        from docx.shared import Pt
        p = self.doc.add_paragraph()
        p.paragraph_format.space_after = Pt(8)
        p.paragraph_format.left_indent = Pt(4)
        _para_shading(p, "F4F8FC")
        _para_border_left(p, self.th["rule"])
        lines = (code or "").replace("\t", "    ").split("\n")
        for i, line in enumerate(lines[:400]):
            r = p.add_run(line)
            r.font.name = MONO; r.font.size = Pt(8.5); r.font.color.rgb = _rgb(self.th["text"])
            if i < len(lines) - 1:
                r.add_break()
        if len(lines) > 400:
            r = p.add_run(f"… {len(lines) - 400} more lines"); r.italic = True

    def quote(self, text: str) -> None:
        p = self.doc.add_paragraph()
        _para_border_left(p, self.th["accent"])
        from docx.shared import Pt as _Pt
        p.paragraph_format.left_indent = _Pt(10)
        self._runs(p, text, color=self.th["muted"])
        for r in p.runs:
            r.italic = True

    def rule(self) -> None:
        p = self.doc.add_paragraph()
        _para_border_bottom(p, self.th["rule"], 6)

    def muted(self, text: str, size: float = 8.5) -> None:
        p = self.doc.add_paragraph()
        self._runs(p, text, size=size, color=self.th["muted"])

    # ------------------------------------------------------------------ tables
    def table(self, table: Dict[str, Any], caption: str = "") -> None:
        from docx.enum.section import WD_ORIENT, WD_SECTION
        from docx.enum.table import WD_TABLE_ALIGNMENT
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Mm, Pt
        table = common.clean_table(table)
        caption = normalise.clean_text(caption)
        cols = table["columns"]
        rows = table["rows"][: self.table_max_rows]
        if not cols:
            return
        ncol = len(cols)
        numeric = set(common.numeric_columns(table))
        texts = [[common.fmt_value(r[i]) if i < len(r) else "" for i in range(ncol)] for r in rows]
        longest = [max([int(len(str(c)) * 1.2)] + [len(t[i]) for t in texts[:300]]) for i, c in enumerate(cols)]
        weights = [max(6, min(32, n + 2)) for n in longest]
        total = sum(weights)
        landscape = (self.th.get("wide_tables", "landscape") == "landscape") and not self.th.get("landscape") and (total > 120 or ncol >= 9)
        body_mm = self.body_width_mm
        if landscape:
            prev = self.doc.paragraphs[-1] if self.doc.paragraphs else None
            sec = self.doc.add_section(WD_SECTION.NEW_PAGE)
            try:                                                # the section heading travels with its table, never alone on the page before
                if prev is not None and prev.style.name.startswith("Heading") and prev._p.getnext() is not None:
                    body = self.doc.element.body
                    body.remove(prev._p); body[-1].addprevious(prev._p)
            except Exception:  # noqa: BLE001
                pass
            sec.orientation = WD_ORIENT.LANDSCAPE
            sec.page_width, sec.page_height = sec.page_height, sec.page_width
            body_mm = sec.page_width.mm - sec.left_margin.mm - sec.right_margin.mm
        eff = total * self.body_width_mm / body_mm          # how crowded the table is on the page it gets
        font_pt = float(self.th.get("table_font_pt") or 0) or (9.0 if eff <= 70 else 8.0 if eff <= 110 else 7.0 if eff <= 160 else 6.5)
        if caption:
            self.tables += 1
            c = self.doc.add_paragraph(style="Caption")
            c.paragraph_format.keep_with_next = True
            c.add_run(f"Table {self.tables}. ").bold = True
            self._runs(c, caption)
        t = self.doc.add_table(rows=1, cols=ncol)
        t.alignment = WD_TABLE_ALIGNMENT.LEFT
        t.autofit = False
        _cell_margins(t)
        _borders(t, self.th["accent"])
        widths_mm = [body_mm * w / total for w in weights]
        hdr = t.rows[0]
        _repeat_header(hdr)
        for i, c in enumerate(cols):
            cell = hdr.cells[i]
            cell.width = Mm(widths_mm[i])
            _shade(cell, self.th["table_header_bg"])
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if i in numeric else WD_ALIGN_PARAGRAPH.LEFT
            r = p.add_run(str(c)); r.bold = True; r.font.size = Pt(font_pt); r.font.color.rgb = _rgb(self.th["heading"])
        for ri, row in enumerate(texts):
            cells = t.add_row().cells
            for i in range(ncol):
                cell = cells[i]
                cell.width = Mm(widths_mm[i])
                if ri % 2 == 1:
                    _shade(cell, self.th["table_zebra"])
                p = cell.paragraphs[0]
                p.paragraph_format.space_after = Pt(0)
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if i in numeric else WD_ALIGN_PARAGRAPH.LEFT
                r = p.add_run(row[i]); r.font.size = Pt(font_pt)
                if ri in set(table.get("bold_rows") or []):            # a Total row: bold on a tinted band
                    r.bold = True
                    _shade(cell, self.th["table_header_bg"])
        if table.get("truncated"):
            self.muted("Showing the first %s of %s rows; the full data is in the Excel file." % (f"{len(rows):,}", f"{int(table.get('total_rows', 0)):,}"), 8)
        else:
            self.doc.add_paragraph().paragraph_format.space_after = Pt(2)
        if landscape:
            sec = self.doc.add_section(WD_SECTION.NEW_PAGE)
            sec.orientation = WD_ORIENT.PORTRAIT
            sec.page_width, sec.page_height = sec.page_height, sec.page_width

    def kpis(self, items: List[Dict[str, Any]]) -> None:
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Pt
        tone = {"good": "#1B7F4F", "bad": "#B3261E", "neutral": self.th["muted"]}
        items = items[:8]
        if not items:
            return
        n = min(4, len(items))
        rows = (len(items) + n - 1) // n
        t = self.doc.add_table(rows=rows, cols=n)
        t.autofit = True
        _cell_margins(t, 90, 90, 120, 120)
        for k, it in enumerate(items):
            cell = t.cell(k // n, k % n)
            _shade(cell, "F4F8FC")
            p = cell.paragraphs[0]; p.paragraph_format.space_after = Pt(0); p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            r = p.add_run(str(it.get("label", ""))); r.font.size = Pt(8); r.font.color.rgb = _rgb(self.th["muted"])
            p2 = cell.add_paragraph(); p2.paragraph_format.space_after = Pt(0)
            r = p2.add_run(str(it.get("value", ""))); r.bold = True; r.font.size = Pt(15); r.font.color.rgb = _rgb(self.th["heading"])
            if it.get("delta"):
                p3 = cell.add_paragraph(); p3.paragraph_format.space_after = Pt(0)
                r = p3.add_run(str(it["delta"])); r.font.size = Pt(8); r.font.color.rgb = _rgb(tone.get(it.get("tone"), tone["neutral"]))
        self.doc.add_paragraph().paragraph_format.space_after = Pt(2)

    # ------------------------------------------------------------------ markdown
    def markdown(self, text: str, charts: Optional[List[Dict[str, Any]]] = None, placed: Optional[set] = None, demote: int = 0) -> None:
        for node in common.parse_markdown(text):
            t = node["type"]
            if t == "heading":
                self.heading(node["level"] + demote, node["text"])
            elif t == "para":
                self.para(node["text"])
            elif t == "bullets":
                self.list_(node["items"], False)
            elif t == "numbered":
                self.list_(node["items"], True)
            elif t == "table":
                self.table(common.clean_table({"columns": node["columns"], "rows": node["rows"], "truncated": False}, group=True))
            elif t == "code":
                self.code(node["code"], node["language"])
            elif t == "quote":
                self.quote(node["text"])
            elif t == "rule":
                self.rule()
            elif t == "chartref" and charts is not None and placed is not None:
                idx = node["index"]
                if 0 <= idx < len(charts) and idx not in placed:
                    placed.add(idx)
                    self.picture(charts[idx]["png"], "png", charts[idx].get("title", ""), "92%")
            elif t == "imageref":
                self.image_ref(node["source"], node.get("caption", ""), node.get("width", ""), node.get("align", "center"))

    # ------------------------------------------------------------------ front matter / running parts
    def front(self, title: str, subtitle: str, meta_line: str, toc: bool) -> None:
        from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
        from docx.shared import Mm, Pt
        th = self.th
        cover = th.get("cover", True)
        toc = toc and th.get("toc", True)
        lg = th.get("logo") or {}
        if cover:
            for _ in range(5):
                self.doc.add_paragraph()
        ci = th.get("cover_image") or {}
        cov_png = self._asset_png("cover_image") if self.assets.get("cover_image") else None
        cpos = ci.get("position") or "top"
        if cpos == "full":
            cpos = "top"
            cov_w = self.body_width_mm
        else:
            cov_w = min(float(ci.get("width_mm") or 90), self.body_width_mm)

        def cover_pic() -> None:
            if cov_png:
                p = self.doc.add_paragraph(); p.paragraph_format.space_after = Pt(8)
                p.add_run().add_picture(io.BytesIO(cov_png), width=Mm(cov_w))
        if cpos == "top":
            cover_pic()
        if self.logo and (lg.get("position") or "both") in ("cover", "both"):
            png = self._png_bytes(*self.logo)
            if png:
                p = self.doc.add_paragraph(); p.paragraph_format.space_after = Pt(6)
                p.add_run().add_picture(io.BytesIO(png), width=Mm(float(lg.get("width_mm") or 28)))
        if th.get("brand_line"):
            p = self.doc.add_paragraph(); p.paragraph_format.space_after = Pt(4)
            r = p.add_run(th["brand_line"]); r.bold = True; r.font.size = Pt(9 if cover else 8); r.font.color.rgb = _rgb(th["accent"])
        p = self.doc.add_paragraph(); p.paragraph_format.space_after = Pt(4)
        r = p.add_run(title); r.bold = True; r.font.size = Pt(26 if cover else 20); r.font.color.rgb = _rgb(th["heading"])
        if th.get("heading_family"):
            r.font.name = th["heading_family"]
        if subtitle:
            p = self.doc.add_paragraph(); p.paragraph_format.space_after = Pt(6)
            r = p.add_run(subtitle); r.font.size = Pt(13 if cover else 11); r.font.color.rgb = _rgb(th["muted"])
        if cpos == "center":
            cover_pic()
        p = self.doc.add_paragraph(); p.paragraph_format.space_after = Pt(4)
        _para_border_bottom(p, th["accent"], 16 if cover else 10)
        p = self.doc.add_paragraph(); p.paragraph_format.space_after = Pt(10)
        r = p.add_run(meta_line); r.font.size = Pt(9); r.font.color.rgb = _rgb(th["muted"])
        if cpos == "bottom":
            cover_pic()
        if toc:
            h = self.doc.add_paragraph(); h.paragraph_format.space_before = Pt(16)
            r = h.add_run("Contents"); r.bold = True; r.font.size = Pt(12); r.font.color.rgb = _rgb(th["heading"])
            self._toc_anchor = self.doc.add_paragraph()
        if cover:
            self.doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        self._header_footer(title, meta_line)

    def _header_footer(self, title: str, meta_line: str) -> None:
        from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
        from docx.shared import Mm, Pt
        th = self.th
        lg = th.get("logo") or {}
        wm_png = self._asset_png("watermark") if self.assets.get("watermark") else None
        wm_w = min(float((th.get("watermark") or {}).get("width_mm") or 120), 260)
        hdr_png = self._asset_png("header_image") if self.assets.get("header_image") else None
        hdr_h = float((th.get("header_image") or {}).get("height_mm") or 8)
        hdr_pos = (th.get("header_image") or {}).get("position") or "right"
        ftr_png = self._asset_png("footer_image") if self.assets.get("footer_image") else None
        ftr_h = float((th.get("footer_image") or {}).get("height_mm") or 6)
        ftr_pos = (th.get("footer_image") or {}).get("position") or "left"
        for idx, sec in enumerate(self.doc.sections):
            if idx == 0 and th.get("cover", True):
                sec.different_first_page_header_footer = True
                sec.first_page_header.is_linked_to_previous = False
                sec.first_page_footer.is_linked_to_previous = False
                sec.first_page_header.paragraphs[0].text = ""
                sec.first_page_footer.paragraphs[0].text = ""
                if wm_png:
                    _anchor_picture(sec.first_page_header.paragraphs[0], wm_png, wm_w)
            hp = sec.header.paragraphs[0]
            hp.text = ""
            if wm_png:
                _anchor_picture(hp, wm_png, wm_w)                     # behind the text of every page of the section
            hp.paragraph_format.tab_stops.add_tab_stop(Mm(self.body_width_mm / 2), WD_TAB_ALIGNMENT.CENTER)
            hp.paragraph_format.tab_stops.add_tab_stop(Mm(self.body_width_mm), WD_TAB_ALIGNMENT.RIGHT)
            if hdr_png and hdr_pos == "left":
                hp.add_run().add_picture(io.BytesIO(hdr_png), height=Mm(hdr_h)); hp.add_run("   ")
            r = hp.add_run(title); r.font.size = Pt(8); r.font.color.rgb = _rgb(th["muted"])
            hp.add_run("\t")
            if hdr_png and hdr_pos == "center":
                hp.add_run().add_picture(io.BytesIO(hdr_png), height=Mm(hdr_h))
            hp.add_run("\t")
            if hdr_png and hdr_pos == "right":
                hp.add_run().add_picture(io.BytesIO(hdr_png), height=Mm(hdr_h))
            elif self.logo and (lg.get("position") or "both") in ("header", "both"):
                png = self._png_bytes(*self.logo)
                if png:
                    hp.add_run().add_picture(io.BytesIO(png), height=Mm(6))
            else:
                r = hp.add_run(th.get("header_text") or "Spectrum Data Analysis Agent"); r.font.size = Pt(8); r.font.color.rgb = _rgb(th["muted"])
            _para_border_bottom(hp, th["rule"], 4)
            fp = sec.footer.paragraphs[0]
            fp.text = ""
            fp.paragraph_format.tab_stops.add_tab_stop(Mm(self.body_width_mm / 2), WD_TAB_ALIGNMENT.CENTER)
            fp.paragraph_format.tab_stops.add_tab_stop(Mm(self.body_width_mm), WD_TAB_ALIGNMENT.RIGHT)
            if ftr_png and ftr_pos == "left":
                fp.add_run().add_picture(io.BytesIO(ftr_png), height=Mm(ftr_h)); fp.add_run("   ")
            r = fp.add_run(th.get("footer_text") or meta_line); r.font.size = Pt(8); r.font.color.rgb = _rgb(th["muted"])
            fp.add_run("\t")
            if ftr_png and ftr_pos == "center":
                fp.add_run().add_picture(io.BytesIO(ftr_png), height=Mm(ftr_h))
            fp.add_run("\t")
            if ftr_png and ftr_pos == "right":
                fp.add_run().add_picture(io.BytesIO(ftr_png), height=Mm(ftr_h)); fp.add_run("   ")
            r = fp.add_run("Page "); r.font.size = Pt(8); r.font.color.rgb = _rgb(th["muted"])
            _field(fp, "PAGE", "1")
            r = fp.add_run(" of "); r.font.size = Pt(8); r.font.color.rgb = _rgb(th["muted"])
            _field(fp, "NUMPAGES", "1")
            for run in fp.runs:
                run.font.size = Pt(8); run.font.color.rgb = _rgb(th["muted"])

    def finish(self) -> bytes:
        try:
            self._fill_toc()
        except Exception:  # noqa: BLE001
            log.exception("docx contents list")
        # sections added for landscape tables need the same header/footer; python-docx links them by default
        try:
            from docx.oxml import OxmlElement
            from docx.oxml.ns import qn
            settings = self.doc.settings.element
            if settings.find(qn("w:updateFields")) is None:
                uf = OxmlElement("w:updateFields"); uf.set(qn("w:val"), "true")
                settings.append(uf)
        except Exception:  # noqa: BLE001
            pass
        core = self.doc.core_properties
        core.author = "Spectrum Data Analysis Agent"
        core.created = dt.datetime.now()
        buf = io.BytesIO()
        self.doc.save(buf)
        return buf.getvalue()


def _meta_line(env: str, dbn: str, extra: str = "") -> str:
    when = dt.datetime.now().strftime("%d %b %Y %H:%M")
    bits = [" / ".join(x for x in (env, dbn) if x), when, extra]          # no dangling "DEV / " when the database is not named
    return "  ·  ".join(b for b in bits if b)


# --------------------------------------------------------------------------- #
# Public entry points
# --------------------------------------------------------------------------- #

def render_markdown_docx(content: str, title: Optional[str], charts: Optional[List[Dict[str, Any]]], env: str = "", dbn: str = "",
                         theme: Optional[Dict[str, Any]] = None, logo: Optional[tuple] = None, images: Optional[Dict[str, tuple]] = None,
                         image_loader=None, assets: Optional[Dict[str, tuple]] = None) -> bytes:
    """create_file kind=docx: light markdown with [[chart:N]] / [[image:source]] placeholders; charts = [{"title", "png"}];
    `assets` are the brand pictures from theme.resolve_assets."""
    from . import theme as _theme
    s = get_config().settings
    flat = _theme.flat(theme) if theme else _theme.flat(None)
    if not theme:
        flat["cover"] = len(content or "") > 6000
        flat["toc"] = len(content or "") > 8000
    doc = _Doc(flat, s.report_table_max_rows)
    doc.logo = logo
    doc.set_assets(assets)
    doc.images = dict(images or {})
    doc.image_loader = image_loader
    doc.front(title or "Report", "", _meta_line(env, dbn), toc=flat.get("toc", False))
    placed: set = set()
    doc.markdown(content or "", charts or [], placed)
    rest = [i for i in range(len(charts or [])) if i not in placed]
    if rest:
        doc.heading(1, "Charts")
        for i in rest:
            doc.picture(charts[i]["png"], "png", charts[i].get("title", ""), "92%")
    return doc.finish()


def render_report_docx(user_id: int, conversation_id: int, rep: Dict[str, Any], appendix: List[Dict[str, Any]]) -> bytes:
    """build_report formats=docx: the full report model with the appendix of queries."""
    from . import theme as _theme
    from .. import images as _images
    s = get_config().settings
    theme = rep.get("theme")
    resolved = _theme.resolve_assets(user_id, conversation_id, theme) if theme else {"theme": None, "assets": {}}
    flat = _theme.flat(resolved["theme"]) if theme else _theme.flat(None)
    doc = _Doc(flat, s.report_table_max_rows)
    doc.set_assets(resolved["assets"])
    doc.image_loader = lambda src: _images.load_source(user_id, conversation_id, src)
    meta_line = _meta_line(rep.get("env", ""), rep.get("db", ""), rep.get("audience", ""))
    doc.front(rep["title"], rep.get("subtitle", ""), meta_line, toc=True)
    for sec in rep["sections"]:
        if not sec["blocks"]:
            continue
        doc.heading(1, sec["title"])
        for b in sec["blocks"]:
            _emit_block(doc, user_id, conversation_id, b, s.report_table_max_rows)
    if appendix:
        from docx.enum.text import WD_BREAK
        doc.doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        doc.heading(1, "Appendix: queries behind this report")
        doc.para("Every Oracle query and local analysis step that produced the numbers above, in the order they ran.")
        for q in appendix:
            doc.heading(3, f"Query {q['query_id']}" + (f" — {q['purpose']}" if q.get("purpose") else ""))
            meta = ", ".join(x for x in [f"{q.get('env', '')} / {q.get('db', '')}".strip(" /"), f"{q.get('row_count', 0):,} rows" if q.get("row_count") is not None else "",
                                         f"{q.get('elapsed_ms', 0)} ms" if q.get("elapsed_ms") else "", q.get("executed_at", "")] if x)
            if meta:
                doc.muted(meta, 8)
            doc.code(q.get("sql", ""), "sql")
    return doc.finish()


def _emit_block(doc: _Doc, user_id: int, conversation_id: int, b: Dict[str, Any], max_rows: int) -> None:
    t = b["type"]
    cap = b.get("caption", "")
    if t == "markdown":
        doc.markdown(b["text"], demote=1)
    elif t == "table":
        try:
            table = common.materialise_table(user_id, conversation_id, b, max_rows)
        except Exception as exc:  # noqa: BLE001
            doc.para(f"[table unavailable: {exc}]")
            return
        doc.table(table, cap)
    elif t == "chart":
        try:
            spec_ = b["spec"]
            if spec_.get("title") and (not cap or normalise.same_text(cap, spec_["title"])):   # the title becomes the figure caption instead of repeating inside the picture
                cap = cap or spec_["title"]; spec_ = dict(spec_, title="")
            png = common.chart_png(spec_)
        except Exception as exc:  # noqa: BLE001
            doc.para(f"[chart unavailable: {exc}]")
            return
        doc.picture(png, "png", cap or b["spec"].get("title", ""), "92%")
    elif t == "diagram":
        png = common.diagram_png(b["code"])
        if png:
            doc.picture(png, "png", cap, "80%")
        else:
            if cap:
                doc.para(cap)
            doc.code(b["code"], "")
    elif t == "code":
        if cap:
            doc.para(cap)
        doc.code(b["code"], b.get("language", ""))
    elif t == "kpis":
        doc.kpis(b["items"])
    elif t == "image":
        doc.image_ref(b.get("source") or f"file:{b.get('file_id')}", cap, b.get("width") or "92%", b.get("align") or "center")
