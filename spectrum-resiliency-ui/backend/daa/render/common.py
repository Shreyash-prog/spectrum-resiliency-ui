"""
Shared pieces for every renderer:

  * a small Markdown parser (headings, paragraphs, bullet / numbered lists, pipe tables, fenced code,
    block quotes, horizontal rules, inline bold / italic / code / links) producing a list of nodes
    that typst_pdf / html_report / markdown_out consume
  * chart images (ECharts screenshot through headless Chromium when available, matplotlib otherwise)
  * diagram images (Mermaid through Chromium; None when no browser, callers then show the code)
  * table materialisation from datasets with row caps
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from .. import browser, datasets, filegen
from . import normalise

log = logging.getLogger("daa.render")

BRAND = {"navy": "#032A50", "blue": "#0076BC", "sky": "#3FA9F5", "ink": "#16233A", "muted": "#5B6B82",
         "line": "#D7E3EF", "panel": "#E8F1F9", "bg": "#FFFFFF", "ok": "#1B7F4F", "warn": "#B35C00", "bad": "#B3261E"}


# --------------------------------------------------------------------------- #
# Markdown -> nodes
# --------------------------------------------------------------------------- #

def parse_markdown(text: str) -> List[Dict[str, Any]]:
    """Return nodes: heading(level,text) | para(text) | bullets(items) | numbered(items) | table(columns,rows)
    | code(language, code) | quote(text) | rule | chartref(index). Inline markup stays in `text`."""
    nodes: List[Dict[str, Any]] = []
    lines = (text or "").replace("\r\n", "\n").split("\n")
    i, n = 0, len(lines)
    para: List[str] = []

    def flush() -> None:
        if para:
            nodes.append({"type": "para", "text": normalise.fix_prose(" ".join(s.strip() for s in para))})
            para.clear()

    while i < n:
        line = lines[i]
        s = line.strip()
        if s.startswith("```"):
            flush()
            lang = s[3:].strip().lower()
            buf = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                buf.append(lines[i]); i += 1
            i += 1
            nodes.append({"type": "code", "language": lang, "code": "\n".join(buf)})
            continue
        if not s:
            flush(); i += 1; continue
        m = re.match(r"^(#{1,4})\s+(.*)$", s)
        if m:
            flush(); nodes.append({"type": "heading", "level": len(m.group(1)), "text": re.sub(r"\s+#+$", "", m.group(2).strip())}); i += 1; continue
        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", s):
            flush(); nodes.append({"type": "rule"}); i += 1; continue
        cm = re.match(r"^\[\[chart:(\d+)\]\]$", s)
        if cm:
            flush(); nodes.append({"type": "chartref", "index": int(cm.group(1)) - 1}); i += 1; continue
        im = re.match(r"^\[\[image:([^\]|]+?)(?:\|([^\]]*))?\]\]$", s)
        if im:
            flush(); nodes.append(_imageref(im.group(1), im.group(2) or "")); i += 1; continue
        if s.startswith("|") and i + 1 < n and re.match(r"^\|?[\s:|\-]+\|?\s*$", lines[i + 1].strip()) and "-" in lines[i + 1]:
            flush()
            cols = _cells(s)
            i += 2
            rows = []
            while i < n and lines[i].strip().startswith("|"):
                rows.append(_cells(lines[i].strip())); i += 1
            nodes.append({"type": "table", "columns": cols, "rows": rows})
            continue
        if re.match(r"^[-*+]\s+", s):
            flush()
            items = []
            while i < n and re.match(r"^\s*[-*+]\s+", lines[i]):
                items.append(re.sub(r"^\s*[-*+]\s+", "", lines[i]).strip()); i += 1
                while i < n and lines[i].startswith("  ") and lines[i].strip() and not re.match(r"^\s*[-*+]\s+", lines[i]):
                    items[-1] += " " + lines[i].strip(); i += 1
            nodes.append({"type": "bullets", "items": [normalise.fix_prose(it) for it in items]})
            continue
        if re.match(r"^\d+[.)]\s+", s):
            flush()
            items = []
            while i < n and re.match(r"^\s*\d+[.)]\s+", lines[i]):
                items.append(re.sub(r"^\s*\d+[.)]\s+", "", lines[i]).strip()); i += 1
            nodes.append({"type": "numbered", "items": [normalise.fix_prose(it) for it in items]})
            continue
        if s.startswith(">"):
            flush()
            buf = []
            while i < n and lines[i].strip().startswith(">"):
                buf.append(lines[i].strip()[1:].strip()); i += 1
            nodes.append({"type": "quote", "text": normalise.fix_prose(" ".join(buf))})
            continue
        para.append(line); i += 1
    flush()
    return nodes


def _cells(line: str) -> List[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _imageref(source: str, opts: str) -> Dict[str, Any]:
    """[[image:file:12]] / [[image:doc:3 | width=60% | align=left | My caption]] -> imageref node.
    Options are '|'-separated; key=value pairs are width/align, anything else is the caption."""
    node: Dict[str, Any] = {"type": "imageref", "source": source.strip(), "width": "", "align": "center", "caption": ""}
    src = node["source"]
    if re.fullmatch(r"\d+", src):
        node["source"] = f"file:{src}"
    for part in [p.strip() for p in opts.split("|") if p.strip()]:
        kv = re.match(r"^(width|align|caption)\s*=\s*(.+)$", part, re.I)
        if kv:
            k, v = kv.group(1).lower(), kv.group(2).strip()
            if k == "width":
                node["width"] = normalise_width(v)
            elif k == "align" and v.lower() in ("left", "center", "centre", "right"):
                node["align"] = "center" if v.lower() == "centre" else v.lower()
            else:
                node["caption"] = v
        else:
            node["caption"] = part
    return node


def normalise_width(v: Any, default: str = "") -> str:
    """'60%', '60', '0.6', '80mm', '120px' -> a percentage string the renderers understand ('' = natural/default)."""
    if v is None or v == "":
        return default
    s = str(v).strip().lower()
    m = re.match(r"^(\d+(?:\.\d+)?)\s*(%|mm|cm|px|in)?$", s)
    if not m:
        return default
    num, unit = float(m.group(1)), m.group(2) or ""
    if unit == "mm":
        pct = num / 1.8
    elif unit == "cm":
        pct = num / 0.18
    elif unit == "in":
        pct = num / 0.07
    elif unit == "px":
        pct = num / 7.0
    elif unit == "%" or num > 1:
        pct = num
    else:
        pct = num * 100
    pct = max(5, min(round(pct), 100))
    return f"{pct}%"


BADGE = re.compile(r"\[(Verified|Inferred|Open)(?:,\s*([^\]]*))?\]")
_INLINE = re.compile(r"(\[(?:Verified|Inferred|Open)(?:,\s*[^\]]*)?\]|\*\*[^*]+\*\*|`[^`]+`|\*[^*\n]+\*|(?<![\w])_[^_\n]+_(?![\w])|\[[^\]]+\]\([^)]+\))")


def inline_runs(text: str) -> List[Tuple[str, str]]:
    """Split inline markup into (kind, text) runs: text | bold | italic | code | link(text\turl)."""
    out: List[Tuple[str, str]] = []
    pos = 0
    for m in _INLINE.finditer(text or ""):
        if m.start() > pos:
            out.append(("text", text[pos:m.start()]))
        tok = m.group(0)
        if BADGE.fullmatch(tok):
            bm = BADGE.fullmatch(tok)
            out.append(("badge", bm.group(1) + (("\t" + bm.group(2).strip()) if bm.group(2) else "")))
        elif tok.startswith("**"):
            out.append(("bold", tok[2:-2]))
        elif tok.startswith("`"):
            out.append(("code", tok[1:-1]))
        elif tok.startswith("["):
            lm = re.match(r"\[([^\]]+)\]\(([^)]+)\)", tok)
            out.append(("link", f"{lm.group(1)}\t{lm.group(2)}"))
        else:
            out.append(("italic", tok[1:-1]))
        pos = m.end()
    if pos < len(text or ""):
        out.append(("text", text[pos:]))
    return out


def plain(text: str) -> str:
    return "".join((t.split("\t")[0] if k == "link" else (t.replace("\t", ", ") if k == "badge" else t)) for k, t in inline_runs(text))


# --------------------------------------------------------------------------- #
# Images
# --------------------------------------------------------------------------- #

CHART_W, CHART_H = 1200, 650           # every chart in a report is drawn on this canvas: two charts side by side in a document are the same size


def uniform_png(png: bytes, w: int = CHART_W, h: int = CHART_H) -> bytes:
    """Put a chart on the standard canvas: scaled to fit, centred, padded with the chart's own background colour."""
    import io
    from PIL import Image
    im = Image.open(io.BytesIO(png)).convert("RGBA")
    if im.size == (w, h):
        return png
    bg = im.getpixel((0, 0))
    bg = (255, 255, 255, 255) if bg[3] < 16 else bg
    k = min(w / im.width, h / im.height)
    im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)
    canvas = Image.new("RGBA", (w, h), bg)
    canvas.paste(im, ((w - im.width) // 2, (h - im.height) // 2), im)
    out = io.BytesIO()
    canvas.convert("RGB").save(out, "PNG", optimize=True)
    return out.getvalue()


def optimise_png(png: bytes, colors: int = 160) -> bytes:
    """Smaller PNGs for exports: flat-colour charts survive an adaptive palette (no dithering) unchanged to the eye, at a fraction of the size.
    Keeps the original when the result would not be smaller. Metadata chunks are dropped."""
    import io
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(png)).convert("RGB")
        q = im.quantize(colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        out = io.BytesIO()
        q.save(out, "PNG", optimize=True)
        return out.getvalue() if len(out.getvalue()) < len(png) else png
    except Exception:                                                  # noqa: BLE001
        return png


def chart_png(spec: Dict[str, Any], width: int = 960, height: int = 520) -> bytes:
    """ECharts screenshot when Chromium works, matplotlib otherwise, always on the standard canvas. spec must be validated."""
    if browser.available():
        try:
            return uniform_png(browser.chart_png(spec, width, height))
        except Exception as exc:  # noqa: BLE001
            log.warning("Chromium chart render failed, using matplotlib: %s", exc)
    return uniform_png(filegen.chart_png(spec, width_in=width / 120, height_in=height / 120, dpi=150))


def chart_svg(spec: Dict[str, Any], width: int = 960, height: int = 520) -> bytes:
    if browser.available():
        try:
            return browser.chart_svg(spec, width, height)
        except Exception as exc:  # noqa: BLE001
            log.warning("Chromium SVG render failed, using matplotlib: %s", exc)
    return filegen.chart_image(spec, "svg", width_in=width / 120, height_in=height / 120)


def chart_jpeg(spec: Dict[str, Any], width: int = 960, height: int = 520) -> bytes:
    png = chart_png(spec, width, height)
    return png_to_jpeg(png)


def png_to_jpeg(png: bytes, quality: int = 92) -> bytes:
    import io
    from PIL import Image
    im = Image.open(io.BytesIO(png)).convert("RGB")
    out = io.BytesIO()
    im.save(out, "JPEG", quality=quality, optimize=True)
    return out.getvalue()


def _readable_orientation(code: str) -> str:
    """A wide left-to-right flowchart with many nodes shrinks to unreadable text on a portrait page: draw it top-down (the source the reader may copy is untouched)."""
    m = re.match(r"^\s*(flowchart|graph)\s+(LR|RL)\b", code or "")
    if not m:
        return code
    nodes = set(re.findall(r"(?m)(?:^|[;\s])([A-Za-z_][\w]*)\s*(?:\[|\(|\{|-->|---|-\.|==)", code))
    if len(nodes) >= 6:
        return re.sub(r"^(\s*(?:flowchart|graph)\s+)(?:LR|RL)\b", r"\1TB", code, count=1)
    return code


def diagram_png(code: str) -> Optional[bytes]:
    """Mermaid -> PNG via Chromium when there is one; otherwise (a server without a browser) flowcharts are drawn natively. None only when the
    diagram is of a kind the native drawer does not know (callers then fall back to the code)."""
    code = _readable_orientation(code)
    if browser.available():
        try:
            return browser.mermaid_png(code)
        except Exception as exc:  # noqa: BLE001
            log.warning("Mermaid render failed, drawing it natively: %s", exc)
    try:
        from . import flowchart
        return flowchart.render_png(code)
    except Exception as exc:  # noqa: BLE001
        log.warning("Native diagram failed: %s", exc)
        return None


# --------------------------------------------------------------------------- #
# Tables
# --------------------------------------------------------------------------- #

def materialise_table(user_id: int, conversation_id: int, block: Dict[str, Any], max_rows: Optional[int]) -> Dict[str, Any]:
    """Resolve a table block ({"dataset": name, "columns": [...]} or inline columns/rows) into
    {"columns", "rows", "total_rows", "truncated", "types"}."""
    if block.get("dataset"):
        meta = datasets.get_meta(user_id, conversation_id, block["dataset"])
        if not meta:
            raise datasets.DatasetError(f"No dataset named {block['dataset']!r}")
        cap = block.get("max_rows") or max_rows
        cols, rows = datasets.columns_rows(user_id, conversation_id, meta["name"], cap)
        want = block.get("columns")
        types = dict(zip(meta.get("columns", []), meta.get("types", [])))
        if want:
            idx = [cols.index(c) for c in want if c in cols]
            cols = [cols[i] for i in idx]
            rows = [[r[i] for i in idx] for r in rows]
        total = int(meta.get("row_count", len(rows)))
        return {"columns": cols, "rows": rows, "total_rows": total, "truncated": cap is not None and total > cap,
                "types": [types.get(c, "") for c in cols]}
    cols = [str(c) for c in block.get("columns") or []]
    rows = [list(r) for r in block.get("rows") or []]
    cap = block.get("max_rows") or max_rows
    total = len(rows)
    if cap is not None:
        rows = rows[:cap]
    return {"columns": cols, "rows": rows, "total_rows": total, "truncated": cap is not None and total > cap,
            "types": ["" for _ in cols], "bold_rows": [i for i in (block.get("bold_rows") or []) if isinstance(i, int) and i < len(rows)]}


def clean_table(table: Dict[str, Any], group: bool = False) -> Dict[str, Any]:
    """The same table with model-written text tidied: no ** / __ / backticks or repeated spaces in a header or a cell. With group=True (a table
    typed in the narrative, where every cell is text) plain numbers of four digits or more get thousands separators, except in id-like and year columns."""
    cols = [normalise.clean_text(c, glue=False) for c in table.get("columns") or []]
    rows = [[normalise.clean_cell(v) for v in r] for r in table.get("rows") or []]
    if group:
        for ci in numeric_columns({"columns": cols, "rows": rows}):
            if normalise.groupable(cols[ci], [r[ci] for r in rows if ci < len(r)]):
                for r in rows:
                    if ci < len(r) and isinstance(r[ci], str):
                        r[ci] = normalise.group_digits(r[ci])
    return {**table, "columns": cols, "rows": rows}


def is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def fmt_value(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        if v != v:  # nan
            return ""
        if abs(v) >= 1e15:
            return f"{v:.3e}"
        return f"{v:,.2f}" if abs(v - round(v)) > 1e-9 else f"{int(round(v)):,}"
    return str(v)


_NUMERIC_TEXT = re.compile(r"^\(?[-+]?[$\u20ac\u00a3]?\s?\d[\d,]*(?:\.\d+)?\s?(?:%|[KMBkmb]|pp|ms|s)?\)?$")


def _looks_numeric(v: Any) -> bool:
    """A cell written as text ('48,784', '$32', '1.56M', '41.17', '12%') still aligns as a number."""
    return isinstance(v, str) and bool(_NUMERIC_TEXT.match(v.strip()))


def numeric_columns(table: Dict[str, Any]) -> List[int]:
    cols = []
    for ci in range(len(table["columns"])):
        vals = [r[ci] for r in table["rows"][:200] if ci < len(r) and r[ci] is not None]
        if not vals:
            continue
        num = sum(1 for v in vals if is_number(v) or _looks_numeric(v))
        words = [v for v in vals if not (is_number(v) or _looks_numeric(v))]
        # 'new in Q3', 'flat', 'n/a' among figures do not turn a column of numbers into text
        if num == len(vals) or (num >= 0.7 * len(vals) and all(isinstance(v, str) and len(v.strip()) <= 14 for v in words)):
            cols.append(ci)
    return cols
