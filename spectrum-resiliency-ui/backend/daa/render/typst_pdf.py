"""
PDF renderer built on Typst (pip `typst`, compiler bundled, no system packages).

Used for build_report (full report model) and for create_file kind=pdf (markdown + optional charts).
Everything user-controlled goes into Typst as string literals (#text("..."), #raw("...")), never as markup,
so Claude's content cannot inject Typst code. Images are written to a private temp directory and referenced
relative to it (Typst's root).
"""
from __future__ import annotations

import datetime as dt
import logging
import re
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import filegen
from ..config import get_config
from . import common, normalise

log = logging.getLogger("daa.render.pdf")

FONTS = '("Liberation Sans", "DejaVu Sans", "Libertinus Serif")'
MONO = '("DejaVu Sans Mono", "Liberation Mono")'


def _s(text: Any) -> str:
    """Typst string literal."""
    out = []
    for ch in str(text if text is not None else ""):
        o = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("  ")
        elif o < 32 or o == 0x7F:
            out.append(f"\\u{{{o:x}}}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _breakable(text: str, min_len: int = 10) -> str:
    """Give long identifiers (SNAKE_CASE, dotted.names, paths, 1,234 numbers) places to wrap. A zero-width space
    after _ . / , - is the normal break opportunity; a hair space is added as well because some font/engine
    combinations ignore U+200B, and runs of 14+ characters without any separator get a soft break too."""
    t = str(text)
    if len(t) <= min_len or " " in t:
        return t
    t = re.sub(r"([_./\\,-])", "\\1\u200b\u200a", t)
    return re.sub(r"([A-Za-z0-9]{14})(?=[A-Za-z0-9])", "\\1\u200b", t)


def _inline(text: str) -> str:
    """Inline markdown -> Typst content expression (code mode)."""
    parts = []
    for kind, t in common.inline_runs(text):
        if kind == "bold":
            parts.append(f"strong(text({_s(t)}))")
        elif kind == "italic":
            parts.append(f"emph(text({_s(t)}))")
        elif kind == "code":
            parts.append(f"raw({_s(t)})")
        elif kind == "badge":
            word, _, extra = t.partition("\t")
            fill = {"Verified": "#0B6B3A", "Inferred": "#9A4A06", "Open": "#1E3A8A"}.get(word, "#334155")
            glyph = {"Verified": "\u2713 ", "Inferred": "~ ", "Open": "? "}.get(word, "")
            label = glyph + word.upper() + ((" \u00b7 " + extra) if extra else "")
            parts.append(f"box(fill: rgb({_s(fill)}), inset: (x: 3.5pt, y: 1.5pt), radius: 2.5pt, baseline: 1pt, text(fill: white, size: 7.2pt, weight: \"bold\", {_s(label)}))")
        elif kind == "link":
            label, url = t.split("\t", 1)
            parts.append(f"link({_s(url)}, text({_s(label)}))" if url.startswith(("http://", "https://", "mailto:")) else f"text({_s(label)})")
        else:
            parts.append(f"text({_s(t)})")
    return "[" + "".join("#" + p + ";" for p in parts) + "]" if parts else "[]"


class _Doc:
    def __init__(self, tmp: Path, table_max_rows: int, theme: Optional[Dict[str, Any]] = None) -> None:
        self.tmp = tmp
        self.lines: List[str] = []
        self.images = 0
        self.table_max_rows = table_max_rows
        self.theme = theme or {}
        self.logo_file: Optional[str] = None
        self.image_refs: Dict[str, tuple] = {}            # "doc:3" / "file:12" -> (bytes, ext), pre-resolved
        self.image_loader = None                           # callable(source) -> (bytes, ext) for anything not pre-resolved
        self.asset_files: Dict[str, str] = {}             # watermark / cover_image / header_image / footer_image / heading_image -> file name

    def set_assets(self, assets: Optional[Dict[str, tuple]]) -> None:
        """Brand assets from theme.resolve_assets: written next to the source so the page furniture can use them."""
        for key, got in (assets or {}).items():
            if not got:
                continue
            data, ext = got
            if key == "logo":
                self.set_logo(data, ext)
                continue
            ext = "jpg" if ext == "jpeg" else ext
            if ext not in ("png", "jpg", "svg", "gif"):
                continue
            name = f"asset_{key}.{ext}"
            (self.tmp / name).write_bytes(data)
            self.asset_files[key] = name

    def load_image(self, source: str) -> Optional[tuple]:
        src = str(source or "").strip()
        if src.isdigit():
            src = f"file:{src}"
        hit = self.image_refs.get(src) or self.image_refs.get(src.lower())
        if hit:
            return hit
        if self.image_loader:
            try:
                got = self.image_loader(src)
                if got:
                    self.image_refs[src] = got
                return got
            except Exception as exc:  # noqa: BLE001
                log.info("image %s not loaded: %s", src, exc)
        return None

    def image_ref(self, source: str, caption: str = "", width: str = "", align: str = "center") -> None:
        got = self.load_image(source)
        if not got:
            self.para(f"[image {source} not available]")
            return
        data, ext = got
        from .. import images as _images
        data, ext = _images.for_document(data, ext)
        self.image(data, "jpg" if ext == "jpeg" else ext, caption, width or "80%", align)

    def set_logo(self, data: Optional[bytes], ext: str) -> None:
        if not data:
            return
        name = f"logo.{'jpg' if ext == 'jpeg' else ext}"
        (self.tmp / name).write_bytes(data)
        self.logo_file = name

    def add(self, s: str) -> None:
        self.lines.append(s)

    def image(self, data: bytes, ext: str, caption: str = "", width: str = "100%", align: str = "center") -> None:
        self.images += 1
        name = f"img{self.images}.{ext}"
        (self.tmp / name).write_bytes(data)
        cap = f", caption: {_inline(caption)}" if caption else ""
        if align in ("left", "right"):
            # not a figure: the figure show-rule centres images, so a side-aligned image is a plain box with its caption below
            muted = (self.theme or {}).get("muted", "#5B6B82")
            cap_txt = f" #v(2pt) #text(size: 8.5pt, fill: rgb({_s(muted)}), style: \"italic\", {_s(caption)})" if caption else ""
            self.add(f"#align({align})[#box(width: {width})[#image({_s(name)}, width: 100%){cap_txt}]]")
            return
        self.add(f"#figure(image({_s(name)}, width: {width}){cap})")

    def heading(self, level: int, text: str) -> None:
        self.add(f"#heading(level: {max(1, min(level, 4))}, {_inline(text)})")

    def para(self, text: str) -> None:
        self.add(f"#par({_inline(text)})")

    def list_(self, items: List[str], numbered: bool) -> None:
        fn = "enum" if numbered else "list"
        self.add(f"#{fn}(" + ", ".join(_inline(i) for i in items) + ")")

    def code(self, code: str, lang: str) -> None:
        lang_arg = f", lang: {_s(lang)}" if lang and lang.isalnum() else ""
        self.add(f"#block(width: 100%, fill: rgb(\"#F4F8FC\"), stroke: 0.5pt + rgb(\"#D7E3EF\"), radius: 4pt, inset: 8pt, "
                 f"breakable: true, text(size: 8.2pt, font: {MONO}, raw({_s(code)}{lang_arg}, block: true)))")

    def quote(self, text: str) -> None:
        self.add(f"#block(inset: (left: 10pt, y: 4pt), stroke: (left: 2pt + rgb(\"#0076BC\")), text(fill: rgb(\"#5B6B82\"), {_inline(text)}))")

    def rule(self) -> None:
        self.add("#line(length: 100%, stroke: 0.5pt + rgb(\"#D7E3EF\"))")

    def table(self, table: Dict[str, Any], caption: str = "") -> None:
        table = common.clean_table(table)
        caption = normalise.clean_text(caption)
        cols = table["columns"]
        rows = table["rows"][: self.table_max_rows]
        if not cols:
            return
        ncol = len(cols)
        numeric = set(common.numeric_columns(table))
        texts = [[common.fmt_value(r[i]) if i < len(r) else "" for i in range(ncol)] for r in rows]
        # Column widths: fractions of the page width proportional to the longest content (capped), so wide
        # tables shrink to fit and long identifiers wrap instead of running into the next column.
        longest = [max([int(len(str(c)) * 1.3)] + [len(t[i]) for t in texts[:300]]) for i, c in enumerate(cols)]
        weights = [max(7, min(30, n + 3)) for n in longest]          # +3 ~ cell inset; bold headers count 1.3x
        widths = "(" + ", ".join(f"{w}fr" for w in weights) + ("," if ncol == 1 else "") + ")"
        align = "(" + ", ".join("right" if i in numeric else "left" for i in range(ncol)) + ("," if ncol == 1 else "") + ")"
        total = sum(weights)
        size = "8.5pt" if total <= 70 else ("7.5pt" if total <= 110 else ("6.8pt" if total <= 160 else "6pt"))
        # a very wide table gets its own landscape page(s); the header/footer keep the document settings
        landscape = (self.theme or {}).get("wide_tables", "landscape") == "landscape" and (total > 120 or ncol >= 9)
        cells = [f"table.header({', '.join('[#strong(text(' + _s(_breakable(c, 0)) + '))]' for c in cols)})"]
        bold = set(table.get("bold_rows") or [])
        tot_bg = (self.theme or {}).get("table_header_bg", "#E8F1F9")
        for ri, t in enumerate(texts):
            if ri in bold:                                      # a Total row: bold on a tinted band
                cells.append(", ".join(f"table.cell(fill: rgb({_s(tot_bg)}))[#strong(text({_s(_breakable(v))}))]" for v in t))
            else:
                cells.append(", ".join(f"[#text({_s(_breakable(v))})]" for v in t))
        body = ",\n".join(cells)
        note = ""
        if table.get("truncated"):
            msg = "Showing the first %s of %s rows; the full data is in the Excel file." % (f"{len(rows):,}", f"{int(table.get('total_rows', 0)):,}")
            note = "#text(size: 7.5pt, fill: rgb(\"#5B6B82\"), %s)" % _s(msg)
        cap = f", caption: {_inline(caption)}" if caption else ""
        th = self.theme or {}
        head_bg, head_line, zebra = th.get("table_header_bg", "#E8F1F9"), th.get("accent", "#032A50"), th.get("table_zebra", "#FAFCFE")
        fig = f"""#figure(block(width: 100%, breakable: true, text(size: {size}, table(columns: {widths}, align: {align}, inset: 4pt, stroke: (x, y) => if y == 0 {{ (bottom: 0.8pt + rgb({_s(head_line)})) }} else {{ (bottom: 0.4pt + rgb("#E3EBF3")) }},
  fill: (x, y) => if y == 0 {{ rgb({_s(head_bg)}) }} else if calc.odd(y) {{ white }} else {{ rgb({_s(zebra)}) }},
  {body}
))){cap}, kind: table)
{note}"""
        if landscape:
            head = self.lines.pop() + "\n" if self.lines and self.lines[-1].startswith("#heading(") else ""    # the section heading travels with its table, never alone on the page before
            self.add("#page(flipped: true)[" + head + fig + "]")
        else:
            self.add(fig)

    def kpis(self, items: List[Dict[str, Any]]) -> None:
        tone = {"good": "#1B7F4F", "bad": "#C0302F", "neutral": "#5B6B82"}
        tint = {"good": "#E7F4EC", "bad": "#FCE8E6", "neutral": "#F1F5FA"}
        cycle = ["#0076BC", "#14A38B", "#E8795A", "#D99A1C"]
        boxes = []
        for i, it in enumerate(items):
            t = it.get("tone") if it.get("tone") in tone else "neutral"
            rule = tone[t] if t != "neutral" else cycle[i % len(cycle)]
            delta = f"#text(size: 8pt, weight: \"bold\", fill: rgb({_s(tone[t])}), {_s(it.get('delta', ''))})" if it.get("delta") else ""
            boxes.append(f"box(width: 100%, fill: rgb({_s(tint[t])}), stroke: (top: 2.5pt + rgb({_s(rule)}), rest: 0.5pt + rgb(\"#D7E3EF\")), radius: 6pt, inset: 9pt)["
                         f"#text(size: 7.5pt, fill: rgb(\"#5B6B82\"), {_s(it.get('label', ''))}) \\ "
                         f"#text(size: 16pt, weight: \"bold\", fill: rgb(\"#032A50\"), {_s(it.get('value', ''))}) \\ {delta}]")
        n = min(4, max(1, len(boxes)))
        self.add(f"#grid(columns: {n}, gutter: 8pt, " + ", ".join(boxes) + ")")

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
                    self.image(charts[idx]["png"], "png", charts[idx]["title"], "80%")
            elif t == "imageref":
                self.image_ref(node["source"], node.get("caption", ""), node.get("width", ""), node.get("align", "center"))

    def source(self, title: str, subtitle: str, meta_line: str, toc: bool, cover: bool = True) -> str:
        th = self.theme
        accent, heading, text_c, muted, rule = th.get("accent", "#0076BC"), th.get("heading", "#032A50"), th.get("text", "#16233A"), th.get("muted", "#5B6B82"), th.get("rule", "#D7E3EF")
        fonts = FONTS if not th.get("font_family") else f'({_s(th["font_family"])}, "Liberation Sans", "DejaVu Sans", "Libertinus Serif")'
        hfonts = fonts if not th.get("heading_family") else f'({_s(th["heading_family"])}, "Liberation Sans", "DejaVu Sans")'
        base_pt = float(th.get("font_size") or 10)
        paper = {"a4": "a4", "letter": "us-letter", "legal": "us-legal", "a3": "a3", "tabloid": "us-tabloid"}.get(str(th.get("page_size") or "a4"), "a4")
        flipped = "true" if th.get("landscape") else "false"
        mm = float(th.get("margins_mm") or 18)
        brand = th.get("brand_line", "SPECTRUM DATA ANALYSIS AGENT")
        header_right = th.get("header_text") or "Spectrum Data Analysis Agent"
        footer_left = th.get("footer_text") or meta_line
        cover = cover if th.get("cover", True) else False
        toc = toc and th.get("toc", True)
        logo_cover = logo_header = ""
        lg = th.get("logo") or {}
        if self.logo_file:
            wmm = float(lg.get("width_mm") or 28)
            where = lg.get("position") or "both"
            if where in ("cover", "both"):
                logo_cover = f"#image({_s(self.logo_file)}, width: {wmm}mm) #v(8pt)"
            if where in ("header", "both"):
                logo_header = f"image({_s(self.logo_file)}, height: 7mm)"
        header_right_expr = logo_header or f'text(size: 8pt, fill: rgb({_s(muted)}), {_s(header_right)})'
        numbering = '"1.1"' if th.get("number_headings") else "none"
        af = self.asset_files
        # running header: the image goes where the theme says (left | right | center); the right slot otherwise shows the logo / brand text
        header_cells = f'grid(columns: (1fr, auto), align: (left + horizon, right + horizon), text(size: 8pt, fill: rgb({_s(muted)}), {_s(title)}), {header_right_expr})'
        if af.get("header_image"):
            hi = th.get("header_image") or {}
            h_img = f'image({_s(af["header_image"])}, height: {float(hi.get("height_mm") or 8)}mm)'
            pos = hi.get("position") or "right"
            if pos == "left":
                header_cells = f'grid(columns: (auto, 1fr, auto), gutter: 8pt, align: (left + horizon, left + horizon, right + horizon), {h_img}, text(size: 8pt, fill: rgb({_s(muted)}), {_s(title)}), {header_right_expr})'
            elif pos == "center":
                header_cells = f'grid(columns: (1fr, auto, 1fr), align: (left + horizon, center + horizon, right + horizon), text(size: 8pt, fill: rgb({_s(muted)}), {_s(title)}), {h_img}, {header_right_expr})'
            else:
                header_cells = f'grid(columns: (1fr, auto), align: (left + horizon, right + horizon), text(size: 8pt, fill: rgb({_s(muted)}), {_s(title)}), {h_img})'
        pages_expr = f'text(size: 8pt, fill: rgb({_s(muted)}), "Page " + str(counter(page).get().first()) + " of " + str(counter(page).final().first()))'
        footer_cells = f'grid(columns: (1fr, auto), align: (left + horizon, right + horizon), text(size: 8pt, fill: rgb({_s(muted)}), {_s(footer_left)}), {pages_expr})'
        if af.get("footer_image"):
            fi = th.get("footer_image") or {}
            f_img = f'image({_s(af["footer_image"])}, height: {float(fi.get("height_mm") or 6)}mm)'
            pos = fi.get("position") or "left"
            if pos == "right":
                footer_cells = f'grid(columns: (1fr, auto, auto), gutter: 8pt, align: (left + horizon, right + horizon, right + horizon), text(size: 8pt, fill: rgb({_s(muted)}), {_s(footer_left)}), {pages_expr}, {f_img})'
            elif pos == "center":
                footer_cells = f'grid(columns: (1fr, auto, 1fr), align: (left + horizon, center + horizon, right + horizon), text(size: 8pt, fill: rgb({_s(muted)}), {_s(footer_left)}), {f_img}, {pages_expr})'
            else:
                footer_cells = f'grid(columns: (auto, 1fr, auto), gutter: 8pt, align: (left + horizon, left + horizon, right + horizon), {f_img}, text(size: 8pt, fill: rgb({_s(muted)}), {_s(footer_left)}), {pages_expr})'
        # page background: faded watermark on every page, full-bleed cover picture on page 1
        bg_parts = []
        ci = th.get("cover_image") or {}
        if af.get("cover_image") and ci.get("position") == "full" and cover:
            bg_parts.append(f'if counter(page).get().first() == 1 {{ place(top + left, image({_s(af["cover_image"])}, width: 100%, height: 100%, fit: "cover")) }}')
        if af.get("watermark"):
            wm = th.get("watermark") or {}
            bg_parts.append(f'place(center + horizon, rotate({float(wm.get("angle") or -30) if not (wm.get("text") and not wm.get("source")) else 0}deg, image({_s(af["watermark"])}, width: {float(wm.get("width_mm") or 120)}mm)))')
        background = (", background: context { " + " ; ".join(bg_parts) + " }") if bg_parts else ""
        h1_body = "it.body"
        if af.get("heading_image"):
            hm = float((th.get("heading_image") or {}).get("height_mm") or 8)
            h1_body = f'grid(columns: (auto, 1fr), gutter: 6pt, align: horizon, image({_s(af["heading_image"])}, height: {hm}mm), it.body)'
        sub_part = (f"#v(4pt) #text(size: {base_pt + 3}pt, fill: rgb({_s(muted)}), {_s(subtitle)})") if subtitle else ""
        toc_part = (f"#v(16pt) #block(text(size: 12pt, weight: \"bold\", fill: rgb({_s(heading)}), \"Contents\")) #v(2pt) "
                    "#outline(title: none, depth: 2, indent: 1em)") if toc else ""
        head = f"""#set page(paper: "{paper}", flipped: {flipped}, margin: (top: {mm + 4}mm, bottom: {mm + 2}mm, x: {mm}mm),
  header: context {{ if counter(page).get().first() > 1 {{ {header_cells} ; v(-4pt); line(length: 100%, stroke: 0.4pt + rgb({_s(rule)})) }} }},
  footer: context {{ if not ({str(bool(af.get('cover_image') and ci.get('position') == 'full' and cover)).lower()} and counter(page).get().first() == 1) {{ {footer_cells} }} }}{background})
#set text(font: {fonts}, size: {base_pt}pt, fill: rgb({_s(text_c)}), lang: "en")
#set par(justify: false, leading: 0.62em, spacing: 0.9em)
#set text(costs: (orphan: 100%, widow: 100%, runt: 100%))
#set heading(numbering: {numbering})
#let secno = counter("secno")
#show heading.where(level: 1): it => {{ v(10pt); secno.step(); block(sticky: true, grid(columns: (auto, 1fr), gutter: 9pt, align: horizon, box(fill: rgb({_s(accent)}), radius: 7pt, inset: (x: 8pt, y: 5pt), text(font: {hfonts}, size: {base_pt + 2}pt, weight: "bold", fill: white, context secno.display())), text(font: {hfonts}, size: {base_pt + 6}pt, weight: "bold", fill: rgb({_s(heading)}), {h1_body}))); v(-1pt); block(sticky: true, above: 0pt, below: 0pt, line(length: 100%, stroke: 1.2pt + rgb({_s(accent)}))); v(5pt) }}
#show heading.where(level: 2): it => {{ v(6pt); block(sticky: true, text(font: {hfonts}, size: {base_pt + 2.5}pt, weight: "bold", fill: rgb({_s(heading)}), it.body)); v(2pt) }}
#show heading.where(level: 3): it => {{ v(4pt); block(sticky: true, text(font: {hfonts}, size: {base_pt + 1}pt, weight: "bold", fill: rgb({_s(accent)}), it.body)); v(1pt) }}
#show heading.where(level: 4): it => block(sticky: true, text(size: {base_pt}pt, weight: "bold", it.body))
#show figure.caption: it => text(size: 8.5pt, fill: rgb({_s(muted)}), style: "italic", it.body)
#show figure: set block(breakable: true)
#show figure.where(kind: table): set figure.caption(position: top)
#show figure.where(kind: table): set align(left)
#show figure.where(kind: image): set align(center)
#show link: set text(fill: rgb({_s(accent)}))
#show raw.where(block: false): it => box(fill: rgb("#F0F4F8"), inset: (x: 3pt, y: 0pt), outset: (y: 3pt), radius: 2pt, text(font: {MONO}, size: 8.5pt, it))
#set list(marker: text(fill: rgb({_s(accent)}), "•"), indent: 6pt)
#set table(stroke: none)
"""
        brand_part = f'#text(size: 9pt, fill: rgb({_s(accent)}), weight: "bold", tracking: 1.2pt, {_s(brand)})' if brand else ""
        cov_top = cov_mid = cov_bottom = ""
        if af.get("cover_image"):
            cpos = ci.get("position") or "top"
            cw = float(ci.get("width_mm") or 90)
            c_img = f'#image({_s(af["cover_image"])}, width: {cw}mm)'
            if cpos == "top":
                cov_top = c_img + " #v(10pt)"
            elif cpos == "bottom":
                cov_bottom = "#v(14pt) " + c_img
            elif cpos == "center":
                cov_mid = "#v(10pt) " + c_img
        full_cover = bool(af.get("cover_image") and ci.get("position") == "full" and cover)
        cover_fill = 'fill: rgb("#FFFFFFE0"), inset: 14pt, radius: 6pt' if full_cover else "inset: (left: 0pt)"
        if cover:
            head += f"""// ---- cover ----
#v(28mm)
#block(width: 100%, {cover_fill})[
  {cov_top}
  {logo_cover}
  {brand_part}
  #v(6pt)
  #text(font: {hfonts}, size: 26pt, weight: "bold", fill: rgb({_s(heading)}), {_s(title)})
  {sub_part}
  {cov_mid}
  #v(10pt)
  #line(length: 40%, stroke: 2pt + rgb({_s(accent)}))
  #v(6pt)
  #text(size: 9.5pt, fill: rgb({_s(muted)}), {_s(meta_line)})
  {cov_bottom}
]
{toc_part}
#pagebreak()
"""
        else:
            brand_small = f'#text(size: 8pt, fill: rgb({_s(accent)}), weight: "bold", tracking: 1.2pt, {_s(brand)})' if brand else ""
            head += f"""#block(width: 100%)[
  {cov_top}{cov_mid}{cov_bottom}
  {logo_cover}
  {brand_small}
  #v(2pt)
  #text(font: {hfonts}, size: 20pt, weight: "bold", fill: rgb({_s(heading)}), {_s(title)})
  {sub_part}
  #v(2pt)
  #text(size: 8.5pt, fill: rgb({_s(muted)}), {_s(meta_line)})
  #v(2pt)
  #line(length: 100%, stroke: 1.2pt + rgb({_s(accent)}))
]
{toc_part}
#v(6pt)
"""
        return head + "\n".join(self.lines) + "\n"


def _compile(src: str, tmp: Path) -> bytes:
    import typst
    main = tmp / "main.typ"
    main.write_text(src, encoding="utf-8")
    try:
        return typst.compile(str(main), root=str(tmp), format="pdf")
    except Exception as exc:  # noqa: BLE001
        log.error("Typst compile failed: %s\n--- source head ---\n%s", exc, src[:1500])
        raise filegen.FileError(f"PDF rendering failed: {str(exc).splitlines()[0][:200]}")


def _meta_line(env: str, dbn: str, extra: str = "") -> str:
    when = dt.datetime.now().strftime("%d %b %Y %H:%M")
    bits = [" / ".join(x for x in (env, dbn) if x), when, extra]          # no dangling "DEV / " when the database is not named
    return "  ·  ".join(b for b in bits if b)


# --------------------------------------------------------------------------- #
# Public entry points
# --------------------------------------------------------------------------- #

def render_markdown_pdf(content: str, title: Optional[str], charts: Optional[List[Dict[str, Any]]], env: str = "", dbn: str = "",
                        theme: Optional[Dict[str, Any]] = None, logo: Optional[tuple] = None, images: Optional[Dict[str, tuple]] = None,
                        image_loader=None, assets: Optional[Dict[str, tuple]] = None) -> bytes:
    """create_file kind=pdf: light markdown with [[chart:N]] and [[image:source]] placeholders; charts = [{"title", "png"}].
    `images` pre-resolves sources ({"doc:3": (bytes, ext)}); `image_loader(source)` resolves anything else;
    `assets` are the brand pictures from theme.resolve_assets (watermark, cover/header/footer/heading images)."""
    from . import theme as _theme
    s = get_config().settings
    with tempfile.TemporaryDirectory(prefix="daa_pdf_") as td:
        tmp = Path(td)
        os.chmod(tmp, 0o700)
        doc = _Doc(tmp, s.report_table_max_rows, _theme.flat(theme) if theme else None)
        if logo:
            doc.set_logo(logo[0], logo[1])
        doc.set_assets(assets)
        doc.image_refs = dict(images or {})
        doc.image_loader = image_loader
        placed: set = set()
        doc.markdown(content, charts or [], placed)
        rest = [i for i in range(len(charts or [])) if i not in placed]
        if rest:
            doc.heading(1, "Charts")
            for i in rest:
                doc.image(charts[i]["png"], "png", charts[i]["title"], "80%")
        src = doc.source(title or "Report", "", _meta_line(env, dbn), toc=len(content) > 8000, cover=bool(theme and theme.get("cover")))
        return _compile(src, tmp)


def render_report_pdf(user_id: int, conversation_id: int, rep: Dict[str, Any], appendix: List[Dict[str, Any]]) -> bytes:
    """build_report: the full report model with an appendix of the SQL behind it."""
    from . import theme as _theme
    s = get_config().settings
    theme = rep.get("theme")
    with tempfile.TemporaryDirectory(prefix="daa_rep_") as td:
        tmp = Path(td)
        os.chmod(tmp, 0o700)
        resolved = _theme.resolve_assets(user_id, conversation_id, theme) if theme else {"theme": None, "assets": {}}
        doc = _Doc(tmp, s.report_table_max_rows, _theme.flat(resolved["theme"]) if theme else None)
        doc.set_assets(resolved["assets"])
        from .. import images as _images
        doc.image_loader = lambda src: _images.load_source(user_id, conversation_id, src)
        for sec in rep["sections"]:
            if not sec["blocks"]:
                continue
            doc.heading(1, sec["title"])
            for b in sec["blocks"]:
                _emit_block(doc, user_id, conversation_id, b, s.report_table_max_rows)
        if appendix:
            doc.add("#pagebreak()")
            doc.heading(1, "Appendix: queries behind this report")
            doc.para("Every Oracle query and local analysis step that produced the numbers above, in the order they ran.")
            for q in appendix:
                doc.heading(3, f"Query {q['query_id']}" + (f" — {q['purpose']}" if q.get("purpose") else ""))
                meta = ", ".join(x for x in [f"{q.get('env', '')} / {q.get('db', '')}".strip(" /"), f"{q.get('row_count', 0):,} rows" if q.get("row_count") is not None else "",
                                             f"{q.get('elapsed_ms', 0)} ms" if q.get("elapsed_ms") else "", q.get("executed_at", "")] if x)
                if meta:
                    doc.add(f"#text(size: 8pt, fill: rgb(\"#5B6B82\"), {_s(meta)})")
                doc.code(q.get("sql", ""), "sql")
        meta_line = _meta_line(rep.get("env", ""), rep.get("db", ""), rep.get("audience", ""))
        src = doc.source(rep["title"], rep.get("subtitle", ""), meta_line, toc=True)
        return _compile(src, tmp)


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
        doc.image(png, "png", cap or b["spec"].get("title", ""), "80%")
    elif t == "diagram":
        png = common.diagram_png(b["code"])
        if png:
            doc.image(png, "png", cap, "80%")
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
