"""Entity-relationship diagrams drawn natively (no external service): SVG for pages and PNG (Pillow) for Word and PDF.

Two levels: `conceptual` (entity names only, short) and `logical` (attributes with keys). The layout is a plain grid ordered by subject area,
relationships are straight lines between box edges with their cardinality at each end. At most MAX_DRAWN entities are drawn; the caller says so.
"""
from __future__ import annotations

import io
import math
from typing import Any, Dict, List, Tuple
from xml.sax.saxutils import escape

MAX_DRAWN = 40
MAX_ATTR_ROWS = 12
PAD = 28
GAP_X, GAP_Y = 70, 60
COL_W = 230
HEAD_H = 28
ROW_H = 17
INK = "#14213d"
HEAD = "#2f5d8a"
HEAD_REF = "#4a7c59"
LINE = "#5b6b7f"
FILL = "#f6f9fc"
KEYCOL = "#9a6a00"


def layout(model: Dict[str, Any], level: str = "logical") -> Dict[str, Any]:
    ents = sorted(model.get("entities", []), key=lambda e: (e.get("subject_area") or "", e["name"]))[:MAX_DRAWN]
    cols = max(1, math.ceil(math.sqrt(len(ents))))
    boxes: Dict[str, Dict[str, Any]] = {}
    row_h: Dict[int, int] = {}
    placed: List[Tuple[int, int, Dict[str, Any], int]] = []
    for i, e in enumerate(ents):
        n_rows = 0 if level == "conceptual" else min(len(e["attributes"]), MAX_ATTR_ROWS) + (1 if len(e["attributes"]) > MAX_ATTR_ROWS else 0)
        h = HEAD_H + (10 if level == "conceptual" else n_rows * ROW_H + 8)
        r, c = divmod(i, cols)
        placed.append((r, c, e, h))
        row_h[r] = max(row_h.get(r, 0), h)
    ys, y = {}, PAD
    for r in sorted(row_h):
        ys[r] = y
        y += row_h[r] + GAP_Y
    for r, c, e, h in placed:
        boxes[e["name"]] = {"x": PAD + c * (COL_W + GAP_X), "y": ys[r], "w": COL_W, "h": h, "e": e}
    W = PAD * 2 + cols * COL_W + (cols - 1) * GAP_X
    H = y - GAP_Y + PAD
    return {"boxes": boxes, "w": W, "h": max(H, 80), "drawn": len(ents), "total": len(model.get("entities", [])), "level": level}


def _edge(a: Dict[str, Any], b: Dict[str, Any]) -> Tuple[float, float, float, float]:
    ax, ay, bx, by = a["x"] + a["w"] / 2, a["y"] + a["h"] / 2, b["x"] + b["w"] / 2, b["y"] + b["h"] / 2
    def clip(box, tx, ty, cx, cy):
        dx, dy = tx - cx, ty - cy
        if dx == 0 and dy == 0:
            return cx, cy
        sx = (box["w"] / 2) / abs(dx) if dx else 1e9
        sy = (box["h"] / 2) / abs(dy) if dy else 1e9
        s = min(sx, sy)
        return cx + dx * s, cy + dy * s
    x1, y1 = clip(a, bx, by, ax, ay)
    x2, y2 = clip(b, ax, ay, bx, by)
    return x1, y1, x2, y2


def _label(a: Dict[str, Any]) -> str:
    k = {"pk": "PK ", "fk": "FK ", "bk": "BK "}.get(a.get("key"), "")
    t = str(a.get("type") or "")
    return f"{k}{a['name']}  {t}"[:36]


def svg(model: Dict[str, Any], level: str = "logical") -> str:
    L = layout(model, level)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {L["w"]} {L["h"]}" width="{L["w"]}" height="{L["h"]}" role="img" aria-label="Entity relationship diagram: {escape(model.get("name", "model"))}" font-family="Helvetica, Arial, sans-serif" font-size="11">',
           f'<rect width="100%" height="100%" fill="#ffffff"/>']
    for r in model.get("relationships", []):
        a, b = L["boxes"].get(r["from"]), L["boxes"].get(r["to"])
        if not a or not b:
            continue
        x1, y1, x2, y2 = _edge(a, b)
        dash = ' stroke-dasharray="5 4"' if r.get("inferred") else ""
        out.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{LINE}" stroke-width="1.4"{dash}/>')
        out.append(f'<text x="{x1 + (x2 - x1) * 0.12:.1f}" y="{y1 + (y2 - y1) * 0.12 - 3:.1f}" fill="{LINE}" font-size="10">{escape(r.get("from_card", "1"))}</text>')
        out.append(f'<text x="{x1 + (x2 - x1) * 0.88:.1f}" y="{y1 + (y2 - y1) * 0.88 - 3:.1f}" fill="{LINE}" font-size="10">{escape(r.get("to_card", "0..*"))}</text>')
    for name, b in L["boxes"].items():
        e = b["e"]
        head = HEAD_REF if e.get("kind") == "reference" else HEAD
        out.append(f'<g><rect x="{b["x"]}" y="{b["y"]}" width="{b["w"]}" height="{b["h"]}" rx="6" fill="{FILL}" stroke="{head}" stroke-width="1.4"/>'
                   f'<path d="M{b["x"]} {b["y"] + HEAD_H} V{b["y"] + 6} Q{b["x"]} {b["y"]} {b["x"] + 6} {b["y"]} H{b["x"] + b["w"] - 6} Q{b["x"] + b["w"]} {b["y"]} {b["x"] + b["w"]} {b["y"] + 6} V{b["y"] + HEAD_H} Z" fill="{head}"/>'
                   f'<text x="{b["x"] + 10}" y="{b["y"] + 18}" fill="#ffffff" font-weight="700" font-size="12">{escape(name[:30])}</text>')
        if level != "conceptual":
            for i, a in enumerate(e["attributes"][:MAX_ATTR_ROWS]):
                col = KEYCOL if a.get("key") in ("pk", "bk") else INK
                wt = "700" if a.get("key") == "pk" else "400"
                out.append(f'<text x="{b["x"] + 10}" y="{b["y"] + HEAD_H + 14 + i * ROW_H}" fill="{col}" font-weight="{wt}">{escape(_label(a))}</text>')
            if len(e["attributes"]) > MAX_ATTR_ROWS:
                out.append(f'<text x="{b["x"] + 10}" y="{b["y"] + HEAD_H + 14 + MAX_ATTR_ROWS * ROW_H}" fill="{LINE}">… {len(e["attributes"]) - MAX_ATTR_ROWS} more</text>')
        out.append("</g>")
    if L["total"] > L["drawn"]:
        out.append(f'<text x="{PAD}" y="{L["h"] - 8}" fill="{LINE}">Showing {L["drawn"]} of {L["total"]} entities.</text>')
    out.append("</svg>")
    return "".join(out)


def png(model: Dict[str, Any], level: str = "logical", scale: float = 1.6) -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    L = layout(model, level)
    s = scale
    img = Image.new("RGB", (int(L["w"] * s), int(L["h"] * s)), "white")
    d = ImageDraw.Draw(img)
    try:
        f_b = ImageFont.load_default(size=int(12 * s))
        f = ImageFont.load_default(size=int(10 * s))
    except TypeError:                                                  # Pillow without sized default fonts
        f_b = f = ImageFont.load_default()
    for r in model.get("relationships", []):
        a, b = L["boxes"].get(r["from"]), L["boxes"].get(r["to"])
        if not a or not b:
            continue
        x1, y1, x2, y2 = (v * s for v in _edge(a, b))
        d.line([(x1, y1), (x2, y2)], fill=LINE, width=max(1, int(1.4 * s)))
        d.text((x1 + (x2 - x1) * 0.12, y1 + (y2 - y1) * 0.12 - 12 * s), r.get("from_card", "1"), fill=LINE, font=f)
        d.text((x1 + (x2 - x1) * 0.88, y1 + (y2 - y1) * 0.88 - 12 * s), r.get("to_card", "0..*"), fill=LINE, font=f)
    for name, b in L["boxes"].items():
        e = b["e"]
        head = HEAD_REF if e.get("kind") == "reference" else HEAD
        x, y, w, h = b["x"] * s, b["y"] * s, b["w"] * s, b["h"] * s
        d.rounded_rectangle([x, y, x + w, y + h], radius=6 * s, fill=FILL, outline=head, width=max(1, int(1.4 * s)))
        d.rounded_rectangle([x, y, x + w, y + HEAD_H * s], radius=6 * s, fill=head)
        d.text((x + 10 * s, y + 6 * s), name[:30], fill="white", font=f_b)
        if level != "conceptual":
            for i, a in enumerate(e["attributes"][:MAX_ATTR_ROWS]):
                d.text((x + 10 * s, y + (HEAD_H + 3 + i * ROW_H) * s), _label(a), fill=KEYCOL if a.get("key") in ("pk", "bk") else INK, font=f)
            if len(e["attributes"]) > MAX_ATTR_ROWS:
                d.text((x + 10 * s, y + (HEAD_H + 3 + MAX_ATTR_ROWS * ROW_H) * s), f"… {len(e['attributes']) - MAX_ATTR_ROWS} more", fill=LINE, font=f)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
