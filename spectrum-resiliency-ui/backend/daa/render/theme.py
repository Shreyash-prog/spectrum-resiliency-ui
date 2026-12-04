"""
Document theme: the presentation choices a user can ask for ("landscape", "letter size", "our blue", "Calibri 11pt",
"logo top-left", "no cover page") normalised once and applied by every renderer (Typst PDF, HTML, DOCX, Excel).

normalize(raw) accepts the loose shapes the model writes and returns a complete theme; flat(theme) gives the
renderer-friendly key/value view; resolve_logo() loads the logo bytes from an uploaded document or a generated file.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")
NAMED = {"blue": "#0076BC", "navy": "#032A50", "spectrum blue": "#0076BC", "cox blue": "#0076BC", "charter blue": "#0076BC", "green": "#1B7F4F", "red": "#D94444",
         "orange": "#E8622A", "purple": "#6A55D9", "teal": "#0E9AA7", "grey": "#5B6B82", "gray": "#5B6B82", "black": "#16233A", "white": "#FFFFFF", "gold": "#E6A100"}

DEFAULT: Dict[str, Any] = {
    "page": {"size": "a4", "orientation": "portrait", "margins_mm": 18},
    "font": {"family": "", "size_pt": 10, "heading_family": ""},
    "colors": {"accent": "#0076BC", "heading": "#032A50", "text": "#16233A", "muted": "#5B6B82", "table_header_bg": "#DCEBFA", "table_zebra": "#F2F8FE", "rule": "#D7E3EF"},
    "logo": None,                       # {"source": "file:12" | "doc:3", "width_mm": 28, "position": "cover" | "header" | "both"}
    "brand_line": "SPECTRUM DATA ANALYSIS AGENT",
    "header_text": "",                  # right side of the running header (default: brand name)
    "footer_text": "",                  # left side of the footer (default: env / date / audience)
    "cover": True,
    "toc": True,
    "number_headings": True,
    "wide_tables": "landscape",         # or "shrink"
    "chart_style": [],                  # default style words for charts in this document
    "table_font_pt": 0,                 # 0 = automatic from the table width
    # v5.8 brand assets (resolved by resolve_assets): colours from images, pictures in the page furniture
    "palette_from": [],                 # ["doc:3", "file:12"] -> accent / heading / table colours derived from the images
    "watermark": None,                  # {"source": "doc:3"} or {"text": "DRAFT"}, "opacity": 0.08, "angle": -30, "width_mm": 120
    "cover_image": None,                # {"source": ..., "width_mm": 80 | "full": true, "position": "top|center|bottom"}
    "header_image": None,               # {"source": ..., "position": "left|right|center", "height_mm": 8}
    "footer_image": None,               # {"source": ..., "position": "left|right|center", "height_mm": 6}
    "heading_image": None,              # {"source": ..., "height_mm": 10}  -> a small mark before level-1 headings (Word/PDF/HTML)
    "callout_color": "",                # accent for callout boxes (default: accent)
}


def color(v: Any, default: str) -> str:
    if v is None or v == "":
        return default
    s = str(v).strip().lower()
    if s in NAMED:
        return NAMED[s]
    m = HEX.match(str(v).strip())
    return "#" + m.group(1).upper() if m else default


def normalize(raw: Any) -> Dict[str, Any]:
    import copy
    import json
    th = copy.deepcopy(DEFAULT)
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip().startswith("{") else {"preset": raw}
        except json.JSONDecodeError:
            raw = {"preset": raw}
    if not isinstance(raw, dict):
        return th
    # flat keys are accepted too ("orientation": "landscape", "accent": "#...")
    page = raw.get("page") if isinstance(raw.get("page"), dict) else {}
    orient = str(page.get("orientation") or raw.get("orientation") or ("landscape" if raw.get("landscape") else "")).lower()
    if orient in ("landscape", "portrait"):
        th["page"]["orientation"] = orient
    size = str(page.get("size") or raw.get("paper") or raw.get("page_size") or "").lower().replace(" ", "")
    if size in ("a4", "letter", "legal", "a3", "tabloid"):
        th["page"]["size"] = size
    for k in ("margins_mm", "margin_mm", "margins"):
        v = page.get(k) if page else raw.get(k)
        if v is not None:
            try:
                th["page"]["margins_mm"] = max(6, min(float(v), 40))
            except (TypeError, ValueError):
                pass
    font = raw.get("font") if isinstance(raw.get("font"), dict) else {}
    fam = font.get("family") or raw.get("font_family") or (raw.get("font") if isinstance(raw.get("font"), str) else "")
    if fam:
        th["font"]["family"] = str(fam)[:60]
    sz = font.get("size") or font.get("size_pt") or raw.get("font_size") or raw.get("base_font_size")
    if sz:
        try:
            th["font"]["size_pt"] = max(7, min(float(sz), 16))
        except (TypeError, ValueError):
            pass
    if font.get("heading_family"):
        th["font"]["heading_family"] = str(font["heading_family"])[:60]
    colors = raw.get("colors") if isinstance(raw.get("colors"), dict) else {}
    for key in th["colors"]:
        v = colors.get(key) if colors else None
        if v is None:
            v = raw.get(key) or raw.get(key + "_color")
        th["colors"][key] = color(v, th["colors"][key])
    if raw.get("primary") or colors.get("primary"):
        th["colors"]["accent"] = color(raw.get("primary") or colors.get("primary"), th["colors"]["accent"])
    if raw.get("brand") or colors.get("brand"):
        c = color(raw.get("brand") or colors.get("brand"), th["colors"]["accent"])
        th["colors"]["accent"] = c
        th["colors"]["heading"] = _darken(c)
        th["colors"]["table_header_bg"] = _tint(c)
    logo = raw.get("logo")
    if isinstance(logo, (int, str)) and str(logo).strip():
        logo = {"source": str(logo)}
    if isinstance(logo, dict):
        src = logo.get("source") or (f"file:{logo['file_id']}" if logo.get("file_id") else f"doc:{logo['doc_id']}" if logo.get("doc_id") else "")
        if src:
            if re.fullmatch(r"\d+", str(src)):
                src = f"file:{src}"
            th["logo"] = {"source": str(src)[:40], "width_mm": max(8, min(float(logo.get("width_mm") or logo.get("width") or 28), 120)),
                          "position": str(logo.get("position") or "both").lower() if str(logo.get("position") or "both").lower() in ("cover", "header", "both") else "both"}
    for k in ("brand_line", "header_text", "footer_text"):
        if raw.get(k) is not None:
            th[k] = str(raw[k])[:120]
    for k in ("cover", "toc", "number_headings"):
        if raw.get(k) is not None:
            th[k] = bool(raw[k])
    if str(raw.get("wide_tables") or "").lower() in ("landscape", "shrink"):
        th["wide_tables"] = str(raw["wide_tables"]).lower()
    cs = raw.get("chart_style")
    if cs:
        from .. import filegen
        th["chart_style"] = filegen.chart_style(cs)
    if raw.get("table_font_pt") or raw.get("table_font_size"):
        try:
            th["table_font_pt"] = max(5, min(float(raw.get("table_font_pt") or raw.get("table_font_size")), 12))
        except (TypeError, ValueError):
            pass
    th["palette_from"] = [str(x)[:40] for x in _as_list(raw.get("palette_from") or raw.get("brand_from") or raw.get("colors_from"))][:6]
    th["accent_explicit"] = bool(raw.get("accent") or raw.get("primary") or raw.get("brand") or (isinstance(raw.get("colors"), dict) and raw["colors"].get("accent")))
    wm = raw.get("watermark")
    if isinstance(wm, str) and wm.strip():
        wm = {"source": wm} if re.match(r"^(doc|file):\d+$|^\d+$", wm.strip().lower()) else {"text": wm}
    if isinstance(wm, dict) and (wm.get("source") or wm.get("text")):
        th["watermark"] = {"source": str(wm.get("source") or "")[:40] or None, "text": str(wm.get("text") or "")[:60] or None,
                           "opacity": _num(wm.get("opacity"), 0.08, 0.02, 0.5), "angle": _num(wm.get("angle"), -30, -90, 90), "width_mm": _num(wm.get("width_mm") or wm.get("width"), 120, 20, 300)}
        if th["watermark"]["source"] and re.fullmatch(r"\d+", th["watermark"]["source"]):
            th["watermark"]["source"] = "file:" + th["watermark"]["source"]
    for key, default_mm, poskeys in (("cover_image", 90, ("top", "center", "bottom", "full")), ("header_image", 8, ("left", "right", "center")), ("footer_image", 6, ("left", "right", "center")), ("heading_image", 8, ("left",))):
        v = raw.get(key)
        if isinstance(v, str) and v.strip():
            v = {"source": v}
        if isinstance(v, dict) and v.get("source"):
            src = str(v["source"])[:40]
            if re.fullmatch(r"\d+", src):
                src = "file:" + src
            pos = str(v.get("position") or poskeys[0]).lower()
            th[key] = {"source": src, "position": pos if pos in poskeys else poskeys[0],
                       ("width_mm" if key == "cover_image" else "height_mm"): _num(v.get("width_mm") or v.get("height_mm") or v.get("width") or v.get("height"), default_mm, 4, 200)}
            if key == "cover_image" and (v.get("full") or pos == "full"):
                th[key]["position"] = "full"
    if raw.get("callout_color"):
        th["callout_color"] = color(raw["callout_color"], th["colors"]["accent"])
    preset = str(raw.get("preset") or "").lower()
    if preset in ("minimal", "plain"):
        th["cover"] = False; th["toc"] = False; th["brand_line"] = ""
    elif preset in ("dark",):
        th["colors"].update({"accent": "#3FA9F5", "heading": "#0F1B2D", "table_header_bg": "#DCE8F5"})
    return th


def merge(current: Optional[Dict[str, Any]], raw: Dict[str, Any]) -> Dict[str, Any]:
    """A follow-up request ("now landscape", "logo top-left") layered over an existing normalised theme: the
    new keys win, everything else is kept. Returns a raw dict for normalize()."""
    import copy
    base = copy.deepcopy(current or {})
    flat_to_nested = {"orientation": ("page", "orientation"), "paper": ("page", "size"), "page_size": ("page", "size"), "margins_mm": ("page", "margins_mm"),
                      "margin_mm": ("page", "margins_mm"), "margins": ("page", "margins_mm"), "font_family": ("font", "family"), "font_size": ("font", "size_pt"),
                      "base_font_size": ("font", "size_pt"), "heading_family": ("font", "heading_family")}
    for k, v in (raw or {}).items():
        if k == "landscape":
            base.setdefault("page", {})["orientation"] = "landscape" if v else "portrait"
        elif k in flat_to_nested and not isinstance(v, dict):
            sec, key = flat_to_nested[k]
            base.setdefault(sec, {})[key] = v
        elif k == "font" and isinstance(v, str):
            base.setdefault("font", {})["family"] = v
        elif k in ("accent", "heading", "text", "muted", "table_header_bg", "table_zebra", "rule") or k.endswith("_color"):
            base.setdefault("colors", {})[k[:-6] if k.endswith("_color") else k] = v
        elif k == "logo" and not isinstance(v, dict):
            base["logo"] = {"source": str(v)} if v else None
        elif isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k].update(v)
        else:
            base[k] = v
    return base


def _as_list(v: Any) -> list:
    if v is None or v == "":
        return []
    if isinstance(v, str):
        return [x.strip() for x in v.strip("[]").replace('"', "").split(",") if x.strip()]
    return list(v) if isinstance(v, (list, tuple)) else [v]


def _num(v: Any, default: float, lo: float, hi: float) -> float:
    try:
        return max(lo, min(float(v), hi))
    except (TypeError, ValueError):
        return default


def resolve_assets(user_id: int, conversation_id: int, theme: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Everything a renderer needs from the user's images: bytes for logo / watermark / cover / header / footer /
    heading images, and a palette derived from palette_from (applied to the colours unless an accent was set
    explicitly). Returns {"theme": theme-with-colours, "assets": {key: (bytes, ext)}, "palette": {...}|None, "issues": [...]}."""
    import copy
    from .. import images
    th = copy.deepcopy(theme or DEFAULT)
    assets: Dict[str, Any] = {}
    issues: list = []
    pals = []
    for src in th.get("palette_from") or []:
        try:
            data, ext = images.load_source(user_id, conversation_id, src)
            pal = images.palette(data, ext)
            if pal["colors"]:
                pals.append(pal)
            else:
                issues.append(f"palette image {src}: only greys/white, no colours taken")
        except Exception as exc:  # noqa: BLE001
            issues.append(f"palette image {src}: {str(exc)[:100]}")
    if pals:
        merged = images.merge_palettes(pals)
        if not th.get("accent_explicit"):
            th["colors"]["accent"] = merged["accent"]
            th["colors"]["heading"] = merged.get("heading") or _darken(merged["accent"])
            th["colors"]["table_header_bg"] = merged.get("surface_tint") or _tint(merged["accent"])
        th["chart_colors"] = merged["colors"]
        th["brand"] = merged
    for key in ("logo", "watermark", "cover_image", "header_image", "footer_image", "heading_image"):
        item = th.get(key)
        src = (item or {}).get("source") if isinstance(item, dict) else None
        if key == "watermark" and isinstance(item, dict) and not src and item.get("text"):
            # text watermark: one faded, rotated PNG shared by every renderer
            try:
                assets[key] = (images.text_watermark_png(item["text"], th["colors"]["accent"], item.get("opacity", 0.08), item.get("angle", -30)), "png")
            except Exception as exc:  # noqa: BLE001
                issues.append(f"watermark text: {str(exc)[:100]}")
            continue
        if not src:
            continue
        try:
            data, ext = images.resolve(user_id, conversation_id, src)
            if key == "watermark":
                data, ext = images.with_opacity(data, ext, item.get("opacity", 0.08))
            elif key in ("header_image", "footer_image", "heading_image"):
                data, ext = images.bounded(data, ext, 900)
            assets[key] = (data, ext)
        except Exception as exc:  # noqa: BLE001
            issues.append(f"{key} {src}: {str(exc)[:100]}")
    return {"theme": th, "assets": assets, "palette": th.get("brand"), "issues": issues}


def capabilities(fmt: str, theme: Optional[Dict[str, Any]]) -> list:
    """What a format cannot show of the theme's brand assets (plain warnings for the handoff / build result)."""
    th = theme or {}
    asks = [k for k in ("watermark", "cover_image", "header_image", "footer_image", "heading_image") if th.get(k)]
    if th.get("logo"):
        asks.append("logo")
    if th.get("palette_from"):
        asks.append("palette_from")
    unsupported = {"md": {"watermark", "cover_image", "header_image", "footer_image", "heading_image", "logo", "palette_from"},
                   "xlsx": {"watermark", "cover_image", "header_image", "footer_image", "heading_image"},
                   "html": {"cover_image"} if (th.get("cover_image") or {}).get("position") == "full" else set(),
                   "pdf": set(), "docx": set()}.get(fmt, set())
    names = {"watermark": "the watermark", "cover_image": "the cover image", "header_image": "the header image", "footer_image": "the footer image",
             "heading_image": "the heading mark", "logo": "the logo", "palette_from": "colours from images"}
    return [f"{fmt}: {names[k]} is not shown in this format" + (" (full-bleed cover is top-aligned instead)" if fmt == "html" and k == "cover_image" else "")
            for k in asks if k in unsupported]


def _darken(hex_: str, f: float = 0.55) -> str:
    r, g, b = int(hex_[1:3], 16), int(hex_[3:5], 16), int(hex_[5:7], 16)
    return "#%02X%02X%02X" % (int(r * f), int(g * f), int(b * f))


def _tint(hex_: str, f: float = 0.88) -> str:
    r, g, b = int(hex_[1:3], 16), int(hex_[3:5], 16), int(hex_[5:7], 16)
    return "#%02X%02X%02X" % (int(r + (255 - r) * f), int(g + (255 - g) * f), int(b + (255 - b) * f))


def flat(theme: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    th = theme or DEFAULT
    out = {"accent": th["colors"]["accent"], "heading": th["colors"]["heading"], "text": th["colors"]["text"], "muted": th["colors"]["muted"],
           "table_header_bg": th["colors"]["table_header_bg"], "table_zebra": th["colors"]["table_zebra"], "rule": th["colors"]["rule"],
           "page_size": th["page"]["size"], "landscape": th["page"]["orientation"] == "landscape", "margins_mm": th["page"]["margins_mm"],
           "font_family": th["font"]["family"], "font_size": th["font"]["size_pt"], "heading_family": th["font"]["heading_family"] or th["font"]["family"],
           "logo": th.get("logo"), "brand_line": th.get("brand_line", ""), "header_text": th.get("header_text", ""), "footer_text": th.get("footer_text", ""),
           "cover": th.get("cover", True), "toc": th.get("toc", True), "number_headings": th.get("number_headings", True),
           "wide_tables": th.get("wide_tables", "landscape"), "chart_style": th.get("chart_style") or [], "table_font_pt": th.get("table_font_pt") or 0,
           "watermark": th.get("watermark"), "cover_image": th.get("cover_image"), "header_image": th.get("header_image"), "footer_image": th.get("footer_image"),
           "heading_image": th.get("heading_image"), "callout_color": th.get("callout_color") or th["colors"]["accent"], "chart_colors": th.get("chart_colors") or [],
           "brand": th.get("brand")}
    return out


def resolve_logo(user_id: int, conversation_id: int, theme: Optional[Dict[str, Any]]) -> Optional[Tuple[bytes, str]]:
    """(bytes, ext) of the theme's logo, from a generated file (file:N) or an uploaded document (doc:N)."""
    lg = (theme or {}).get("logo")
    if not lg or not lg.get("source"):
        return None
    try:
        from .. import images
        return images.load_source(user_id, conversation_id, lg["source"])
    except Exception:  # noqa: BLE001
        return None
