"""A native drawer for Mermaid flowcharts, for servers without a browser: the diagram appears in the PDF and Word file as a picture, not as source text.

Reads the common subset: `flowchart|graph LR|TD|TB|RL|BT`, nodes `A[text]`, `A(text)`, `A([text])`, `A[(text)]`, `A{text}`, `A((text))`, edges `-->`, `---`, `-.->`,
`==>` with `|label|` or `-- label -->`, chains, `subgraph` / `end` (ignored: the nodes still draw), `style X fill:#hex,stroke:#hex` and `classDef` + `class`. Layered layout
(longest path), two barycenter sweeps to cut crossings, matplotlib drawing in the report palette. Other diagram kinds return None.
"""
from __future__ import annotations

import io
import re
from typing import Dict, List, Optional, Tuple

PALETTE = ["#0076BC", "#14A38B", "#E8795A", "#D99A1C", "#2F6FED"]
_NODE = re.compile(r"""\s*([A-Za-z0-9_\-]+)\s*(?:\[\(\s*(.*?)\s*\)\]|\(\[\s*(.*?)\s*\]\)|\(\(\s*(.*?)\s*\)\)|\{\{\s*(.*?)\s*\}\}|\{\s*(.*?)\s*\}|\[\s*(.*?)\s*\]|\(\s*(.*?)\s*\))?\s*""", re.S)
_EDGE = re.compile(r"\s*(?:-->|---|-\.->|-\.-|==>|===|--[xo]|<-->)\s*(?:\|\s*(.*?)\s*\|\s*)?|\s*--\s+([^->|]+?)\s+-->\s*")


def _clean(t: Optional[str]) -> str:
    import textwrap
    t = (t or "").strip().strip('"').strip("'")
    t = re.sub(r"<br\s*/?>", "\n", t, flags=re.I)
    return "\n".join("\n".join(textwrap.wrap(p, 24, break_long_words=False) or [""]) for p in t.split("\n"))     # long names wrap, so boxes stay compact


def parse(code: str) -> Optional[Dict]:
    lines = [l.strip() for l in code.replace(";", "\n").splitlines() if l.strip() and not l.strip().startswith("%%")]
    if not lines or not re.match(r"^(flowchart|graph)\b", lines[0], re.I):
        return None
    m = re.match(r"^(?:flowchart|graph)\s+([A-Za-z]{2})?", lines[0], re.I)
    direction = (m.group(1) or "TD").upper() if m else "TD"
    nodes: Dict[str, Dict] = {}
    edges: List[Tuple[str, str, str, str]] = []
    styles: Dict[str, Dict[str, str]] = {}
    classes: Dict[str, Dict[str, str]] = {}
    assign: Dict[str, str] = {}

    def node(text: str) -> Optional[str]:
        mm = _NODE.match(text)
        if not mm:
            return None
        nid = mm.group(1)
        g = mm.groups()
        shape = "cyl" if g[1] is not None else "stadium" if g[2] is not None else "circle" if g[3] is not None else "hex" if g[4] is not None else "diamond" if g[5] is not None else "rect" if g[6] is not None else "round" if g[7] is not None else None
        label = next((x for x in g[1:] if x is not None), None)
        n = nodes.setdefault(nid, {"id": nid, "label": nid, "shape": "rect"})
        if label is not None:
            n["label"], n["shape"] = _clean(label), shape or "rect"
        return nid

    for ln in lines[1:]:
        low = ln.lower()
        if low.startswith(("subgraph", "end", "direction", "click", "linkstyle")):
            continue
        if low.startswith("style "):
            parts = ln.split(None, 2)
            if len(parts) == 3:
                styles[parts[1]] = dict(kv.split(":", 1) for kv in parts[2].replace(" ", "").split(",") if ":" in kv)
            continue
        if low.startswith("classdef "):
            parts = ln.split(None, 2)
            if len(parts) == 3:
                classes[parts[1]] = dict(kv.split(":", 1) for kv in parts[2].replace(" ", "").split(",") if ":" in kv)
            continue
        if low.startswith("class "):
            parts = ln.split()
            if len(parts) >= 3:
                for nid in parts[1].split(","):
                    assign[nid] = parts[2]
            continue
        # a chain: node edge node edge node ...
        pos, prev = 0, None
        text = ln.replace("&", " ")
        while pos < len(text):
            mm = _NODE.match(text, pos)
            if not mm or not mm.group(1):
                break
            nid = node(text[pos:mm.end()])
            pos = mm.end()
            if nid is None:
                break
            if prev is not None:
                edges.append((prev[0], nid, prev[1], prev[2]))
            em = _EDGE.match(text, pos)
            if not em:
                prev = None
                break
            kind = em.group(0).strip()
            prev = (nid, (em.group(1) or em.group(2) or "").strip(), "dash" if ("-." in kind) else "thick" if "==" in kind else "line")
            pos = em.end()
    if not nodes:
        return None
    for nid, cls in assign.items():
        if nid in nodes and cls in classes:
            nodes[nid].setdefault("style", {}).update(classes[cls])
    for nid, st in styles.items():
        if nid in nodes:
            nodes[nid].setdefault("style", {}).update(st)
    return {"direction": direction, "nodes": nodes, "edges": edges}


def _layers(g: Dict) -> Dict[str, int]:
    out: Dict[str, List[str]] = {n: [] for n in g["nodes"]}
    for a, b, *_ in g["edges"]:
        out[a].append(b)
    state: Dict[str, int] = {}
    back = set()

    def dfs(u: str) -> None:                       # find back edges so cycles do not break the layering
        state[u] = 1
        for v in out[u]:
            if state.get(v) == 1:
                back.add((u, v))
            elif v not in state:
                dfs(v)
        state[u] = 2
    for n in g["nodes"]:
        if n not in state:
            dfs(n)
    layer = {n: 0 for n in g["nodes"]}
    for _ in range(len(layer) + 1):
        moved = False
        for a, b, *_ in g["edges"]:
            if (a, b) in back or a == b:
                continue
            if layer[b] < layer[a] + 1:
                layer[b] = layer[a] + 1
                moved = True
        if not moved:
            break
    return layer


def render_png(code: str, dpi: int = 160) -> Optional[bytes]:
    g = parse(code)
    if g is None:
        return None
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Polygon, Ellipse
    nodes, edges = g["nodes"], g["edges"]
    for n_ in nodes.values():                                         # a long table name is set on two or three lines, not squeezed into a box it does not fit
        n_["label"] = wrap_label(n_["label"])
    layer = _layers(g)
    rows: Dict[int, List[str]] = {}
    for n, l in layer.items():
        rows.setdefault(l, []).append(n)
    order = {n: i for l in rows.values() for i, n in enumerate(l)}
    for _ in range(2):                                              # barycenter sweeps
        for l in sorted(rows):
            def key(n: str) -> float:
                nb = [order[a] for a, b, *_ in edges if b == n and layer[a] < layer[n]] + [order[b] for a, b, *_ in edges if a == n and layer[b] > layer[n]]
                return sum(nb) / len(nb) if nb else order[n]
            rows[l].sort(key=key)
            for i, n in enumerate(rows[l]):
                order[n] = i
    horiz = g["direction"] in ("LR", "RL")
    if not horiz:
        # A top-down drawing whose widest rank does not fit the page (six source tables above one mapping) is drawn left to right instead: the rank is then a
        # column, every name is readable and no arrow runs behind a box. (The boxes used to overlap, with their names cut off.)
        def _w(n: Dict) -> float:
            return max(1.5, 0.118 * max(len(x) for x in n["label"].split("\n")) + 0.5)
        if max(sum(_w(nodes[n]) + 0.5 for n in r) for r in rows.values()) > 10.5:
            g["direction"], horiz = "LR", True

    def size(n: Dict) -> Tuple[float, float]:
        ls = n["label"].split("\n")
        return max(1.5, 0.118 * max(len(x) for x in ls) + 0.5), 0.5 + 0.2 * len(ls)      # bold 8.5 pt: about 0.118 in per character
    gap_l, gap_n = (0.8, 0.3) if horiz else (0.75, 0.5)
    pos: Dict[str, Tuple[float, float]] = {}
    span = {l: sum((size(nodes[n])[1] if horiz else size(nodes[n])[0]) + gap_n for n in rows[l]) - gap_n for l in rows}
    widest = max(span.values())
    cur = 0.0
    for l in sorted(rows):
        along = max((size(nodes[n])[0] if horiz else size(nodes[n])[1]) for n in rows[l])
        c = cur + along / 2
        start = (widest - span[l]) / 2
        for n in rows[l]:
            w, h = size(nodes[n])
            ext = h if horiz else w
            mid = start + ext / 2
            pos[n] = (c, mid) if horiz else (mid, c)
            start += ext + gap_n
        cur += along + gap_l
    if not horiz:
        pos = {n: (x, -y) for n, (x, y) in pos.items()}
    else:
        pos = {n: (x, -y) for n, (x, y) in pos.items()}
    if g["direction"] in ("RL", "BT"):
        pos = {n: (-x, y) if horiz else (x, -y) for n, (x, y) in pos.items()}
    xs = [p[0] - size(nodes[n])[0] / 2 for n, p in pos.items()] + [p[0] + size(nodes[n])[0] / 2 for n, p in pos.items()]
    ys = [p[1] - size(nodes[n])[1] / 2 for n, p in pos.items()] + [p[1] + size(nodes[n])[1] / 2 for n, p in pos.items()]
    x0, x1, y0, y1 = min(xs) - 0.4, max(xs) + 0.4, min(ys) - 0.4, max(ys) + 0.4
    fig_w = min(12.0, max(4.5, x1 - x0))                          # one data unit is about one inch; wider diagrams shrink their text with the drawing
    fs = min(1.0, fig_w / (x1 - x0))
    fig, ax = plt.subplots(figsize=(fig_w, max(2.0, fig_w * (y1 - y0) / (x1 - x0))), dpi=dpi)
    ax.set_xlim(x0, x1); ax.set_ylim(y0, y1); ax.axis("off"); ax.set_aspect("equal")
    fig.patch.set_facecolor("white")
    first = {n: i for i, n in enumerate(nodes)}

    def colours(n: Dict) -> Tuple[str, str, str]:
        st = n.get("style") or {}
        base = PALETTE[min(layer[n["id"]], len(PALETTE) - 1) % len(PALETTE)] if False else PALETTE[0]
        fill = st.get("fill") or _tint(base, 0.88)
        stroke = st.get("stroke") or base
        txt = st.get("color") or "#032A50"
        return fill, stroke, txt
    for a, b, label, kind in edges:
        if a not in pos or b not in pos:
            continue
        (xa, ya), (xb, yb) = pos[a], pos[b]
        wa, ha = size(nodes[a]); wb, hb = size(nodes[b])
        if horiz:
            p0, p1 = (xa + (wa / 2 if xb >= xa else -wa / 2), ya), (xb + (-wb / 2 if xb >= xa else wb / 2), yb)
        else:
            p0, p1 = (xa, ya + (-ha / 2 if yb <= ya else ha / 2)), (xb, yb + (hb / 2 if yb <= ya else -hb / 2))
        skip = abs(layer[a] - layer[b]) > 1
        arrow = FancyArrowPatch(p0, p1, arrowstyle="-|>", mutation_scale=11 * fs, lw=2.0 if kind == "thick" else 1.3, color="#5B6B82",
                                linestyle=(0, (4, 3)) if kind == "dash" else "-", connectionstyle="arc3,rad=0.32" if skip else "arc3,rad=0", zorder=1, shrinkA=0, shrinkB=0)
        ax.add_patch(arrow)
        if label:
            lx, ly = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
            if skip:                                      # the label rides the curve (its midpoint is offset by half the control offset), not the straight line
                lx, ly = lx + 0.5 * 0.32 * (p1[1] - p0[1]), ly - 0.5 * 0.32 * (p1[0] - p0[0])
            ax.text(lx, ly, label, fontsize=7.5 * fs, ha="center", va="center", color="#032A50", zorder=3,
                    bbox=dict(boxstyle="round,pad=0.18", fc="white", ec="#D7E3EF", lw=0.6))
    for nid, n in nodes.items():
        x, y = pos[nid]; w, h = size(n)
        fill, stroke, txt = colours(n)
        shape = n["shape"]
        if shape == "diamond":
            p = Polygon([(x - w / 2, y), (x, y + h / 2 + 0.12), (x + w / 2, y), (x, y - h / 2 - 0.12)], closed=True, fc=fill, ec=stroke, lw=1.4, zorder=2)
        elif shape == "hex":
            p = Polygon([(x - w / 2, y), (x - w / 2 + 0.25, y + h / 2), (x + w / 2 - 0.25, y + h / 2), (x + w / 2, y), (x + w / 2 - 0.25, y - h / 2), (x - w / 2 + 0.25, y - h / 2)], closed=True, fc=fill, ec=stroke, lw=1.4, zorder=2)
        elif shape == "circle":
            p = Ellipse((x, y), w * 0.8, h * 1.3, fc=fill, ec=stroke, lw=1.4, zorder=2)
        else:
            rad = h / 2 if shape in ("stadium", "cyl") else 0.12
            p = FancyBboxPatch((x - w / 2, y - h / 2), w, h, boxstyle=f"round,pad=0,rounding_size={rad}", fc=fill, ec=stroke, lw=1.4, zorder=2)
        ax.add_patch(p)
        if shape == "cyl":
            ax.add_patch(Ellipse((x, y + h / 2 - 0.06), w * 0.92, 0.16, fc="none", ec=stroke, lw=0.9, zorder=3))
        ax.text(x, y, n["label"], ha="center", va="center", fontsize=8.5 * fs, color=txt, fontweight="bold", zorder=4, linespacing=1.25)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, facecolor="white", bbox_inches="tight", pad_inches=0.12)
    plt.close(fig)
    return buf.getvalue()


def wrap_label(label: str, width: int = 24) -> str:
    """Break each line longer than `width` at a dot, underscore, space or slash nearest its middle (EDW.COMM_PROD_CODE_DAILY_FACT -> two lines)."""
    out: List[str] = []
    for ln in str(label or "").split("\n"):
        while len(ln) > width:
            cuts = [m.end() for m in re.finditer(r"[._/ ]", ln) if 4 <= m.end() <= len(ln) - 4]
            if not cuts:
                break
            cut = min(cuts, key=lambda c: abs(c - min(width, len(ln) / 2)))
            out.append(ln[:cut].rstrip())
            ln = ln[cut:].lstrip()
        out.append(ln)
    return "\n".join(out[:4])


def _tint(hexc: str, k: float) -> str:
    h = hexc.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return "#%02X%02X%02X" % tuple(round(c + (255 - c) * k) for c in (r, g, b))
