"""
Images the user uploads (PNG, JPEG, GIF, WebP, BMP, TIFF, SVG) and images the agent makes: understanding them and
reshaping them so they can go into documents, reports and charts.

  load_source(user, conv, "doc:3" | "file:12")   -> (bytes, ext)
  info(data)                                      -> what the picture is: size, format, alpha, DPI, colour count,
                                                     dominant colours, monochrome?, background, likely kind
                                                     (logo / icon / diagram / screenshot / photo), aspect
  transform(data, ops)                            -> new PNG/JPEG bytes after a list of operations:
       recolor {to}           monochrome artwork (a one-colour logo) takes the target colour, keeping the shading
       tint {to, strength}    push every colour towards the target (for multi-colour artwork)
       remove_background {}   make the (near-)white or uniform-corner background transparent
       trim {}                crop away the uniform border
       resize {max_width, max_height, width, height}
       crop {left, top, right, bottom}  (pixels)
       grayscale {} | invert {} | opacity {value} | pad {px, color} | rotate {degrees} | flip {horizontal|vertical}
       convert {format: png|jpeg|webp}
  data_url(data, ext)                             -> "data:image/...;base64,..." for charts and HTML

Big pictures are fine: Pillow's decompression-bomb guard is raised to 120 Mpx (not disabled), and anything longer
than EMBED_MAX_PX on its longest side is downscaled when embedded, while the stored output keeps the size asked.
"""
from __future__ import annotations

import base64
import io
import logging
import math
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("daa.images")

EMBED_MAX_PX = 4000
MAX_PIXELS = 120_000_000
RASTER_EXT = ("png", "jpg", "jpeg", "gif", "webp", "bmp", "tif", "tiff")


def _pil():
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    return Image


def load_source(user_id: int, conversation_id: int, source: str) -> Tuple[bytes, str]:
    """Bytes and extension for 'doc:N' (uploaded) or 'file:N' (generated)."""
    from . import documents, filegen
    src = str(source or "").strip().lower()
    kind, _, num = src.partition(":")
    if not num.isdigit():
        if src.isdigit():
            kind, num = "file", src
        else:
            raise ValueError("source must be 'doc:<id>' for an uploaded image or 'file:<id>' for a generated image")
    if kind in ("doc", "document", "upload"):
        data, fmt, err = documents.image_bytes(int(num), user_id)
        if err or data is None:
            raise ValueError(err or "image not available")
        return data, ("jpeg" if fmt == "jpg" else fmt)
    if kind in ("file", "f"):
        info = filegen.get_file(int(num), user_id)
        if not info:
            raise ValueError(f"No file with id {num}")
        if info["kind"] not in ("png", "jpeg", "jpg", "svg", "webp", "gif"):
            raise ValueError(f"file {num} is a {info['kind']}, not an image")
        from pathlib import Path
        return Path(str(info["storage_path"])).read_bytes(), ("jpeg" if info["kind"] == "jpg" else info["kind"])
    raise ValueError("source must be 'doc:<id>' or 'file:<id>'")


def data_url(data: bytes, ext: str) -> str:
    mime = {"png": "image/png", "jpeg": "image/jpeg", "jpg": "image/jpeg", "svg": "image/svg+xml", "webp": "image/webp", "gif": "image/gif"}.get(ext, "application/octet-stream")
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


def _open(data: bytes):
    Image = _pil()
    im = Image.open(io.BytesIO(data))
    im.load()
    return im


def info(data: bytes, ext: str = "") -> Dict[str, Any]:
    if ext == "svg" or data[:200].lstrip().startswith(b"<svg") or b"<svg" in data[:500]:
        text = data[:4000].decode("utf-8", "replace")
        import re
        w = re.search(r'width="([\d.]+)', text); h = re.search(r'height="([\d.]+)', text)
        colors = sorted(set(c.upper() for c in re.findall(r"#[0-9a-fA-F]{6}", data.decode("utf-8", "replace"))))
        return {"format": "svg", "vector": True, "width": float(w.group(1)) if w else None, "height": float(h.group(1)) if h else None,
                "colors_found": colors[:12], "monochrome": len(colors) <= 2, "kind": "logo or diagram (vector)",
                "note": "SVG is embedded as-is in HTML/PDF/DOCX; recolouring an SVG replaces its fill colours"}
    im = _open(data)
    w, h = im.size
    mode = im.mode
    has_alpha = "A" in mode or (im.info.get("transparency") is not None)
    dpi = im.info.get("dpi")
    rgba = im.convert("RGBA")
    # work on a thumbnail for colour statistics
    th = rgba.copy()
    th.thumbnail((256, 256))
    px = [tuple(p) for p in (th.get_flattened_data() if hasattr(th, 'get_flattened_data') else th.getdata())]
    opaque = [(r, g, b) for r, g, b, a in px if a > 40]
    transparent_share = 1 - len(opaque) / max(1, len(px))
    q = [(r // 16 * 16, g // 16 * 16, b // 16 * 16) for r, g, b in opaque]
    counts = Counter(q)
    total = max(1, len(q))
    dominant = [{"hex": "#%02X%02X%02X" % c, "share": round(n / total, 3)} for c, n in counts.most_common(6)]
    # background: the four corners
    corners = [rgba.getpixel((0, 0)), rgba.getpixel((w - 1, 0)), rgba.getpixel((0, h - 1)), rgba.getpixel((w - 1, h - 1))]
    bg = None
    if all(c[3] < 40 for c in corners):
        bg = "transparent"
    elif all(abs(c[i] - corners[0][i]) <= 12 for c in corners for i in range(3)):
        c0 = corners[0]
        bg = "#%02X%02X%02X" % (c0[0], c0[1], c0[2])
        bg = "white" if all(v >= 243 for v in c0[:3]) else bg
    # non-background colours
    fg = [c for c in q if not (bg and bg != "transparent" and _near(c, _hex_rgb(bg if bg != "white" else "#FFFFFF"), 40))]
    fg_counts = Counter(fg)
    distinct = len(fg_counts)
    sat = [_saturation(c) for c in fg[:20000]]
    mean_sat = sum(sat) / max(1, len(sat))
    hues = [_hue(c) for c in fg[:20000] if _saturation(c) > 0.2]
    hue_spread = _circ_std(hues) if hues else 0.0
    monochrome = distinct <= 3 or (mean_sat > 0.15 and hue_spread < 18 and distinct <= 40) or (mean_sat < 0.08)
    main = None
    if fg_counts:
        c, _ = fg_counts.most_common(1)[0]
        main = "#%02X%02X%02X" % c
    if distinct <= 6 and w * h < 2_000_000:
        kind = "logo or icon"
    elif distinct <= 40:
        kind = "diagram or chart"
    elif mean_sat < 0.12 and distinct > 60:
        kind = "screenshot or document scan"
    else:
        kind = "photo or rich graphic"
    return {"format": (im.format or ext or "").lower(), "vector": False, "width": w, "height": h, "megapixels": round(w * h / 1e6, 2), "mode": mode,
            "has_alpha": bool(has_alpha), "transparent_share": round(transparent_share, 3), "dpi": list(dpi) if dpi else None,
            "background": bg or "mixed", "distinct_colors_quantised": distinct, "dominant_colors": dominant, "main_color": main,
            "mean_saturation": round(mean_sat, 3), "monochrome": bool(monochrome), "kind": kind, "aspect": round(w / h, 3) if h else None,
            "embed_note": (f"longest side {max(w, h)} px > {EMBED_MAX_PX}: downscaled when embedded" if max(w, h) > EMBED_MAX_PX else "embedded at native size"),
            "suggested": ["recolor" if monochrome else "tint", "remove_background" if bg == "white" else "", "trim"]}


def _hex_rgb(hex_: str) -> Tuple[int, int, int]:
    h = hex_.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _near(a: Tuple[int, int, int], b: Tuple[int, int, int], tol: int) -> bool:
    return all(abs(a[i] - b[i]) <= tol for i in range(3))


def _saturation(c: Tuple[int, int, int]) -> float:
    mx, mn = max(c), min(c)
    return 0.0 if mx == 0 else (mx - mn) / mx


def _hue(c: Tuple[int, int, int]) -> float:
    r, g, b = [v / 255 for v in c]
    mx, mn = max(r, g, b), min(r, g, b)
    if mx == mn:
        return 0.0
    d = mx - mn
    if mx == r:
        h = (g - b) / d % 6
    elif mx == g:
        h = (b - r) / d + 2
    else:
        h = (r - g) / d + 4
    return h * 60


def _circ_std(hues: List[float]) -> float:
    if not hues:
        return 0.0
    s = sum(math.sin(math.radians(h)) for h in hues) / len(hues)
    c = sum(math.cos(math.radians(h)) for h in hues) / len(hues)
    r = math.hypot(s, c)
    return math.degrees(math.sqrt(-2 * math.log(max(r, 1e-9))))


# --------------------------------------------------------------------------- transforms

def transform(data: bytes, ops: List[Dict[str, Any]], ext: str = "", theme_accent: str = "#0076BC") -> Tuple[bytes, str, List[str]]:
    """Apply ops in order; returns (bytes, ext, notes). SVG supports recolor/convert only (fill replacement)."""
    notes: List[str] = []
    if ext == "svg" or (b"<svg" in data[:500]):
        return _transform_svg(data, ops, theme_accent)
    Image = _pil()
    im = _open(data).convert("RGBA")
    out_fmt = "png"
    for op in ops:
        name = str(op.get("op") or op.get("type") or "").lower().replace("-", "_")
        if name == "recolor":
            to = _hex_rgb(_color(op.get("to"), theme_accent))
            im = _recolor(im, to, keep_shading=op.get("keep_shading", True))
            notes.append(f"recoloured to #{to[0]:02X}{to[1]:02X}{to[2]:02X}")
        elif name == "tint":
            to = _hex_rgb(_color(op.get("to"), theme_accent)); k = max(0.0, min(float(op.get("strength", 0.6)), 1.0))
            im = _tint(im, to, k)
            notes.append(f"tinted {int(k * 100)}% towards #{to[0]:02X}{to[1]:02X}{to[2]:02X}")
        elif name == "remove_background":
            im = _remove_background(im, int(op.get("tolerance", 28)))
            notes.append("background made transparent")
        elif name == "trim":
            im = _trim(im)
            notes.append("uniform border trimmed")
        elif name == "resize":
            im = _resize(im, op)
            notes.append(f"resized to {im.width}x{im.height}")
        elif name == "crop":
            box = tuple(int(op.get(k, d)) for k, d in (("left", 0), ("top", 0), ("right", im.width), ("bottom", im.height)))
            im = im.crop(box)
            notes.append(f"cropped to {im.width}x{im.height}")
        elif name == "grayscale":
            g = im.convert("LA").convert("RGBA")
            im = g
            notes.append("converted to grayscale")
        elif name == "invert":
            from PIL import ImageOps
            rgb = ImageOps.invert(im.convert("RGB"))
            rgb.putalpha(im.getchannel("A"))
            im = rgb
            notes.append("colours inverted")
        elif name == "opacity":
            v = max(0.0, min(float(op.get("value", 1.0)), 1.0))
            a = im.getchannel("A").point(lambda p: int(p * v))
            im.putalpha(a)
            notes.append(f"opacity {int(v * 100)}%")
        elif name == "pad":
            px = int(op.get("px", 16)); col = op.get("color")
            canvas = Image.new("RGBA", (im.width + 2 * px, im.height + 2 * px), (*_hex_rgb(_color(col, "#FFFFFF")), 255) if col else (0, 0, 0, 0))
            canvas.paste(im, (px, px), im)
            im = canvas
            notes.append(f"padded {px}px")
        elif name == "rotate":
            im = im.rotate(-float(op.get("degrees", 90)), expand=True)
            notes.append("rotated")
        elif name == "flip":
            from PIL import ImageOps
            im = ImageOps.mirror(im) if str(op.get("direction", "horizontal")).startswith("h") else ImageOps.flip(im)
            notes.append("flipped")
        elif name == "convert":
            fmt = str(op.get("format", "png")).lower()
            out_fmt = "jpeg" if fmt in ("jpg", "jpeg") else fmt if fmt in ("png", "webp") else "png"
        else:
            notes.append(f"unknown op {name!r} ignored")
    buf = io.BytesIO()
    if out_fmt == "jpeg":
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.getchannel("A"))
        bg.save(buf, format="JPEG", quality=92)
    else:
        im.save(buf, format=out_fmt.upper())
    return buf.getvalue(), out_fmt, notes


def _color(v: Any, default: str) -> str:
    from .render import theme as th
    if v in (None, "", "accent", "theme", "brand", "report"):
        return default
    return th.color(v, default)


def _recolor(im, to: Tuple[int, int, int], keep_shading: bool = True):
    """Every opaque pixel takes the target hue/saturation; its luminance (shading, anti-aliasing) is kept."""
    Image = _pil()
    r, g, b, a = im.split()
    lum = im.convert("L")
    tr, tg, tb = to
    # map luminance so that the darkest foreground pixel becomes the target colour and lighter pixels lighten towards white;
    # only opaque pixels count (transparent pixels are black in the luminance channel and would skew the range)
    mask = a.point(lambda p: 255 if p > 40 else 0)
    hist = lum.histogram(mask=mask)
    present = [i for i, n in enumerate(hist) if n]
    lo, hi = (present[0], present[-1]) if present else (0, 255)
    if hi - lo < 24:                          # a flat one-colour mark: no shading to keep, paint it solid
        keep_shading = False
    span = max(1, hi - lo)

    def chan(t: int):
        return lum.point(lambda p: int(t + (255 - t) * ((p - lo) / span) * 0.85) if keep_shading else t)
    out = Image.merge("RGBA", (chan(tr), chan(tg), chan(tb), a))
    return out


def _tint(im, to: Tuple[int, int, int], k: float):
    Image = _pil()
    r, g, b, a = im.split()
    tr, tg, tb = to
    rr = r.point(lambda p: int(p * (1 - k) + tr * k)); gg = g.point(lambda p: int(p * (1 - k) + tg * k)); bb = b.point(lambda p: int(p * (1 - k) + tb * k))
    return Image.merge("RGBA", (rr, gg, bb, a))


def _remove_background(im, tol: int):
    corners = [im.getpixel((0, 0)), im.getpixel((im.width - 1, 0)), im.getpixel((0, im.height - 1)), im.getpixel((im.width - 1, im.height - 1))]
    base = tuple(sum(c[i] for c in corners) // 4 for i in range(3))
    px = im.load()
    for y in range(im.height):
        for x in range(im.width):
            r, g, b, a = px[x, y]
            if a and abs(r - base[0]) <= tol and abs(g - base[1]) <= tol and abs(b - base[2]) <= tol:
                px[x, y] = (r, g, b, 0)
    return im


def _trim(im):
    from PIL import ImageChops
    bg_px = im.getpixel((0, 0))
    Image = _pil()
    bg = Image.new("RGBA", im.size, bg_px)
    diff = ImageChops.difference(im, bg)
    bbox = diff.getbbox()
    return im.crop(bbox) if bbox else im


def _resize(im, op: Dict[str, Any]):
    w, h = im.size
    if op.get("width") and op.get("height"):
        nw, nh = int(op["width"]), int(op["height"])
    elif op.get("width"):
        nw = int(op["width"]); nh = max(1, round(h * nw / w))
    elif op.get("height"):
        nh = int(op["height"]); nw = max(1, round(w * nh / h))
    else:
        mw, mh = int(op.get("max_width") or EMBED_MAX_PX), int(op.get("max_height") or EMBED_MAX_PX)
        scale = min(1.0, mw / w, mh / h)
        nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
    from PIL import Image as _I
    return im.resize((nw, nh), _I.LANCZOS)


def embed_ready(data: bytes, ext: str) -> Tuple[bytes, str]:
    """Downscale very large rasters for embedding (documents, charts); vectors pass through."""
    if ext == "svg":
        return data, ext
    try:
        im = _open(data)
    except Exception:  # noqa: BLE001
        return data, ext
    if max(im.size) <= EMBED_MAX_PX:
        return data, ext
    im = im.convert("RGBA") if ext == "png" else im.convert("RGB")
    scale = EMBED_MAX_PX / max(im.size)
    from PIL import Image as _I
    im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), _I.LANCZOS)
    buf = io.BytesIO()
    if ext in ("jpeg", "jpg"):
        im.save(buf, format="JPEG", quality=90)
        return buf.getvalue(), "jpeg"
    im.save(buf, format="PNG")
    return buf.getvalue(), "png"


def rasterize_svg(data: bytes, width: int = 1600) -> Optional[bytes]:
    """SVG -> PNG via headless Chromium; None when no browser is available."""
    try:
        from . import browser
        if not browser.available():
            return None
        return browser.svg_png(data, max(64, min(int(width), 4000)))
    except Exception as exc:  # noqa: BLE001
        log.info("svg rasterise failed: %s", exc)
        return None


def for_document(data: bytes, ext: str) -> Tuple[bytes, str]:
    """embed_ready + formats every renderer accepts (Typst/DOCX take png/jpeg/svg only): webp/gif -> png."""
    data, ext = embed_ready(data, "jpeg" if ext == "jpg" else ext)
    if ext in ("png", "jpeg", "svg"):
        return data, ext
    try:
        im = _open(data).convert("RGBA")
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue(), "png"
    except Exception:  # noqa: BLE001
        return data, ext


def resolve(user_id: int, conversation_id: int, source: str) -> Tuple[bytes, str]:
    """load_source + for_document in one step: the (bytes, ext) a renderer can embed directly."""
    data, ext = load_source(user_id, conversation_id, source)
    return for_document(data, ext)


def _transform_svg(data: bytes, ops: List[Dict[str, Any]], accent: str) -> Tuple[bytes, str, List[str]]:
    import re
    text = data.decode("utf-8", "replace")
    notes: List[str] = []
    for op in ops:
        name = str(op.get("op") or op.get("type") or "").lower()
        if name in ("recolor", "tint"):
            to = _color(op.get("to"), accent)
            text = re.sub(r"#[0-9a-fA-F]{6}\b", to, text)
            text = re.sub(r"(fill|stroke)=\"(?!none|url)[^\"]+\"", lambda m: f'{m.group(1)}="{to}"', text)
            notes.append(f"SVG fills set to {to}")
        elif name == "convert":
            to = str(op.get("to") or op.get("format") or "png").lower()
            if to in ("png", "jpeg", "jpg"):
                png = rasterize_svg(text.encode("utf-8"), int(op.get("width") or 1600))
                if png:
                    if to in ("jpeg", "jpg"):
                        im = _open(png).convert("RGB")
                        buf = io.BytesIO(); im.save(buf, format="JPEG", quality=92)
                        return buf.getvalue(), "jpeg", notes + ["SVG rasterised to JPEG"]
                    return png, "png", notes + ["SVG rasterised to PNG"]
                notes.append("SVG kept as vector (rasterising needs Chromium on the server)")
            else:
                notes.append("SVG kept as vector")
        else:
            notes.append(f"{name} is not applied to SVG")
    return text.encode("utf-8"), "svg", notes


# --------------------------------------------------------------------------- #
# Brand palette from images (dashboards, reports)
# --------------------------------------------------------------------------- #

def _rgb_hsl(c: Tuple[int, int, int]) -> Tuple[float, float, float]:
    import colorsys
    h, l, s = colorsys.rgb_to_hls(c[0] / 255, c[1] / 255, c[2] / 255)
    return h * 360, s, l


def _hex(c: Tuple[int, int, int]) -> str:
    return "#%02X%02X%02X" % c


def _contrast_text(bg_hex: str) -> str:
    r, g, b = _hex_rgb(bg_hex)
    lum = 0.2126 * (r / 255) ** 2.2 + 0.7152 * (g / 255) ** 2.2 + 0.0722 * (b / 255) ** 2.2
    return "#16233A" if lum > 0.35 else "#FFFFFF"


def palette(data: bytes, ext: str = "", max_colors: int = 8) -> Dict[str, Any]:
    """A usable colour scheme from an image (logo, screenshot of a brand page, photo): ordered categorical palette
    (distinct hues, saturated, readable on white), an accent (the most prominent saturated colour), a dark colour for
    headings, a light tint for surfaces, and what was skipped (greys, near-white, near-black)."""
    if ext == "svg" or b"<svg" in data[:500]:
        import re
        found = [c.upper() for c in re.findall(r"#[0-9a-fA-F]{6}", data.decode("utf-8", "replace"))]
        counts = Counter(found)
        cands = [(_hex_rgb(h), n) for h, n in counts.most_common(40)]
    else:
        im = _open(data).convert("RGBA")
        th = im.copy(); th.thumbnail((200, 200))
        px = [tuple(p) for p in (th.get_flattened_data() if hasattr(th, "get_flattened_data") else th.getdata())]
        opaque = [(r, g, b) for r, g, b, a in px if a > 60]
        buckets: Dict[Tuple[int, int, int], List[int]] = {}
        for r, g, b in opaque:
            k = (r // 16, g // 16, b // 16)
            acc = buckets.setdefault(k, [0, 0, 0, 0])
            acc[0] += r; acc[1] += g; acc[2] += b; acc[3] += 1
        # the mean colour of each bucket, so brand colours come back exact rather than snapped to a grid
        cands = sorted([((a[0] // a[3], a[1] // a[3], a[2] // a[3]), a[3]) for a in buckets.values()], key=lambda x: -x[1])[:80]
    total = max(1, sum(n for _, n in cands))
    keep: List[Tuple[Tuple[int, int, int], float, float, float, float]] = []     # (rgb, share, hue, sat, light)
    skipped = {"neutral": 0, "near_white": 0, "near_black": 0}
    for c, n in cands:
        h, s, l = _rgb_hsl(c)
        share = n / total
        if l > 0.93:
            skipped["near_white"] += n; continue
        if l < 0.08:
            skipped["near_black"] += n; continue
        if s < 0.18:
            skipped["neutral"] += n; continue
        keep.append((c, share, h, s, l))
    # readability on white first (very light picks are darkened), then distinct hues: greedy, most prominent
    # first, at least 22 degrees apart unless the lightness clearly differs; faint anti-aliasing shades are dropped
    import colorsys
    adjusted = []
    for c, share, h, s_, l in keep:
        if l > 0.72:
            r, g, b = colorsys.hls_to_rgb(h / 360, 0.55, min(1.0, s_))
            c = (int(r * 255), int(g * 255), int(b * 255)); l = 0.55
        adjusted.append((c, share, h, s_, l))
    ordered = sorted(adjusted, key=lambda x: -(x[1] * (0.5 + x[3])))
    chosen: List[Tuple[Tuple[int, int, int], float, float, float, float]] = []
    for item in ordered:
        if len(chosen) >= max_colors:
            break
        near = [o for o in chosen if min(abs(item[2] - o[2]), 360 - abs(item[2] - o[2])) < 22]
        if near and (item[1] < 0.02 or all(abs(item[4] - o[4]) <= 0.28 for o in near)):
            continue
        chosen.append(item)
    out_colors = [{"hex": _hex(c), "share": round(share, 3), "hue": round(h), "saturation": round(s_, 2), "lightness": round(l, 2)} for c, share, h, s_, l in chosen]
    accent = out_colors[0]["hex"] if out_colors else "#0076BC"
    # heading colour: the darkest saturated pick, else a darkened accent
    dark = [c for c in out_colors if c["lightness"] < 0.4]
    heading = dark[0]["hex"] if dark else _darken_hex(accent, 0.55)
    tint = _tint_hex(accent, 0.88)
    neutral_share = round(sum(skipped.values()) / total, 3)
    return {"colors": [c["hex"] for c in out_colors], "detail": out_colors, "accent": accent, "heading": heading, "surface_tint": tint,
            "on_accent_text": _contrast_text(accent), "neutral_share": neutral_share,
            "note": ("mostly neutral image: only %d usable colour(s), the rest are greys/white/black" % len(out_colors)) if neutral_share > 0.85 else
                    ("%d distinct brand colours" % len(out_colors))}


def _darken_hex(hex_: str, f: float) -> str:
    r, g, b = _hex_rgb(hex_)
    return "#%02X%02X%02X" % (int(r * f), int(g * f), int(b * f))


def _tint_hex(hex_: str, f: float) -> str:
    r, g, b = _hex_rgb(hex_)
    return "#%02X%02X%02X" % (int(r + (255 - r) * f), int(g + (255 - g) * f), int(b + (255 - b) * f))


def merge_palettes(pals: List[Dict[str, Any]], max_colors: int = 10) -> Dict[str, Any]:
    """Several images -> one scheme: colours in order of prominence across images, distinct hues kept."""
    if not pals:
        return {"colors": [], "accent": "#0076BC", "heading": "#032A50", "surface_tint": "#E8F1F9", "on_accent_text": "#FFFFFF", "note": "no colours"}
    if len(pals) == 1:
        return pals[0]
    allc: List[Dict[str, Any]] = []
    for i, p in enumerate(pals):
        for c in p.get("detail") or []:
            allc.append({**c, "rank": (i, -c["share"])})
    allc.sort(key=lambda c: (-c["share"] * (0.5 + c["saturation"])))
    chosen: List[Dict[str, Any]] = []
    for c in allc:
        if len(chosen) >= max_colors:
            break
        if all(min(abs(c["hue"] - o["hue"]), 360 - abs(c["hue"] - o["hue"])) >= 20 or abs(c["lightness"] - o["lightness"]) > 0.28 for o in chosen):
            chosen.append(c)
    accent = pals[0].get("accent") or (chosen[0]["hex"] if chosen else "#0076BC")
    chosen.sort(key=lambda c: 0 if c["hex"] == accent else 1)              # the first image's accent leads
    return {"colors": [c["hex"] for c in chosen], "detail": chosen, "accent": accent, "heading": pals[0].get("heading") or _darken_hex(accent, 0.55),
            "surface_tint": _tint_hex(accent, 0.88), "on_accent_text": _contrast_text(accent), "note": f"{len(chosen)} colours merged from {len(pals)} images"}


# --------------------------------------------------------------------------- #
# v5.8 brand assets for documents: faded watermarks, text watermarks, bounded sizes
# --------------------------------------------------------------------------- #

def with_opacity(data: bytes, ext: str, opacity: float, max_px: int = 1600) -> Tuple[bytes, str]:
    """A PNG copy of the image with its alpha multiplied by `opacity` (0..1), bounded to max_px on the long side.
    SVGs are rasterised first (Chromium) and fall back to the original when no browser is available."""
    opacity = max(0.02, min(float(opacity or 0.08), 1.0))
    if ext == "svg":
        png = rasterize_svg(data, max_px)
        if not png:
            return data, ext
        data, ext = png, "png"
    try:
        Image = _pil()
        im = _open(data).convert("RGBA")
        if max(im.size) > max_px:
            scale = max_px / max(im.size)
            im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
        alpha = im.getchannel("A").point(lambda a: int(a * opacity))
        im.putalpha(alpha)
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue(), "png"
    except Exception as exc:  # noqa: BLE001
        log.info("with_opacity failed: %s", exc)
        return data, ext


def text_watermark_png(text: str, color: str = "#0076BC", opacity: float = 0.08, angle: float = -30, width_px: int = 1400) -> bytes:
    """A transparent PNG with the text (e.g. DRAFT / CONFIDENTIAL) drawn large, faded and rotated: the same picture
    is placed behind the page by the PDF, Word and HTML renderers so the three outputs match."""
    from PIL import ImageDraw, ImageFont
    Image = _pil()
    text = (text or "DRAFT").strip()[:40]
    opacity = max(0.02, min(float(opacity or 0.08), 1.0))
    r, g, b = _hex_rgb(color if str(color).startswith("#") and len(color) == 7 else "#0076BC")
    font = None
    for cand in ("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                 "/usr/share/fonts/liberation/LiberationSans-Bold.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"):
        try:
            font = ImageFont.truetype(cand, 160)
            break
        except OSError:
            continue
    if font is None:
        font = ImageFont.load_default()
    probe = Image.new("RGBA", (10, 10))
    bbox = ImageDraw.Draw(probe).textbbox((0, 0), text, font=font)
    tw, th = max(1, bbox[2] - bbox[0]), max(1, bbox[3] - bbox[1])
    scale = min(width_px / tw, 1.0) if tw > width_px else 1.0
    if scale < 1.0:
        size = max(24, int(160 * scale))
        try:
            font = ImageFont.truetype(font.path, size)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
        bbox = ImageDraw.Draw(probe).textbbox((0, 0), text, font=font)
        tw, th = max(1, bbox[2] - bbox[0]), max(1, bbox[3] - bbox[1])
    im = Image.new("RGBA", (tw + 40, th + 40), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((20 - bbox[0], 20 - bbox[1]), text, font=font, fill=(r, g, b, int(255 * opacity)))
    if angle:
        im = im.rotate(float(angle), expand=True, resample=Image.BICUBIC)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def bounded(data: bytes, ext: str, max_px: int) -> Tuple[bytes, str]:
    """Downscale a raster to max_px on its long side (vectors pass through); for header/footer/heading marks."""
    if ext == "svg":
        return data, ext
    try:
        Image = _pil()
        im = _open(data)
        if max(im.size) <= max_px:
            return data, ext
        has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
        im = im.convert("RGBA" if has_alpha else "RGB")
        scale = max_px / max(im.size)
        im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
        buf = io.BytesIO()
        if has_alpha or ext == "png":
            im.save(buf, format="PNG"); return buf.getvalue(), "png"
        im.save(buf, format="JPEG", quality=90); return buf.getvalue(), "jpeg"
    except Exception:  # noqa: BLE001
        return data, ext
