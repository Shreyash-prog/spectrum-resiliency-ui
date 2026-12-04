"""
Presentation engine (v7), server side: the layout contract for everything the chat window renders.

The engines produce content; this module decides how much room it needs so nothing is clipped, squashed or crowded
in the thread, the side viewer or a report:

  chart_layout(spec)   -> {"height", "aspect", "reason", "label_mode", "legend_rows", "suggest": {...}}
                          the canvas height a chart needs from its own data: number and length of category labels,
                          number of series (legend rows), chart type (pies, gauges, treemaps, heatmap rows), horizontal
                          bars (one row per category), the person's own style words ("square", "wide", "tall").
  table_layout(cols, rows) -> {"mode": "inline" | "scroll" | "wide", "columns": n, "numeric": [...]}

The person's request always wins: an explicit height / aspect in the spec is kept; style words are honoured; the
layout only fills what the request left open. The UI (static/present.js) applies the contract; the dashboard and
report builders read the same numbers so a chart has one size everywhere.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

MIN_H, MAX_H = 240, 720
BASE = {"bar": 340, "stacked_bar": 340, "horizontal_bar": 320, "line": 320, "area": 320, "mixed": 340, "histogram": 300,
        "scatter": 340, "pie": 320, "doughnut": 320, "radar": 360, "gauge": 260, "treemap": 400, "sunburst": 420,
        "sankey": 420, "funnel": 340, "heatmap": 320, "boxplot": 320, "candlestick": 340, "custom": 360}


def chart_layout(spec: Dict[str, Any], container_width: int = 820) -> Dict[str, Any]:
    t = str(spec.get("type") or "bar")
    style = set(spec.get("style") or [])
    labels = spec.get("labels") or []
    series = spec.get("series") or []
    n = len(labels)
    s = len(series)
    longest = max((len(str(x)) for x in labels), default=0)
    out: Dict[str, Any] = {"label_mode": "normal", "legend_rows": 0, "suggest": {}}
    explicit = spec.get("height") or (spec.get("layout") or {}).get("height")
    if explicit:
        out.update({"height": int(max(MIN_H, min(MAX_H, int(explicit)))), "reason": "height given in the request"})
        return out
    h = BASE.get(t, 340)
    reasons: List[str] = []
    horizontal = bool(spec.get("horizontal")) or t == "horizontal_bar" or "horizontal" in style
    if horizontal and n:
        h = 90 + 26 * n + (6 * (s - 1) * n if t != "stacked_bar" and s > 1 and not spec.get("stacked") else 0)
        reasons.append(f"{n} categories as rows")
    elif t in ("bar", "stacked_bar", "line", "area", "mixed", "histogram", "boxplot", "candlestick") and n:
        if longest > 12 or n > 8:
            out["label_mode"] = "rotated"
            h += min(90, int(longest * 2.6))
            reasons.append("rotated category labels")
        if n > 30:
            h += 30
            reasons.append("zoom slider for a long axis")
        if t == "bar" and n >= 24 and s == 1 and not style and not spec.get("horizontal"):
            out["suggest"]["horizontal"] = True          # not applied: the request decides; the agent may re-render
    elif t == "heatmap":
        rows = len(spec.get("y_labels") or [])
        h = 120 + 24 * max(rows, 4)
        reasons.append(f"{rows} heatmap rows")
    elif t in ("pie", "doughnut"):
        if n > 8:
            h += min(120, 14 * (n - 8))
            reasons.append("long legend")
    if s > 1 and t not in ("pie", "doughnut", "treemap", "sunburst", "sankey", "gauge"):
        per_row = max(1, container_width // 140)
        rows = (s + per_row - 1) // per_row
        out["legend_rows"] = rows
        if rows > 1:
            h += 22 * (rows - 1)
            reasons.append(f"{s} series in the legend")
    if spec.get("title"):
        h += 0                                          # the figure caption carries the title in the chat
    if spec.get("subtitle"):
        h += 16
    if "tall" in style:
        h = int(h * 1.35); reasons.append("tall, as asked")
    if "wide" in style:
        h = max(MIN_H, int(h * 0.75)); reasons.append("wide, as asked")
    if "square" in style:
        out["aspect"] = 1.0
    h = int(max(MIN_H, min(MAX_H, h)))
    out["height"] = h
    out["reason"] = ", ".join(reasons) or "default for the chart type"
    return out


def table_layout(columns: Optional[List[str]], rows: Optional[List[List[Any]]]) -> Dict[str, Any]:
    cols = list(columns or [])
    sample = (rows or [])[:50]
    numeric = []
    for i, c in enumerate(cols):
        vals = [r[i] for r in sample if i < len(r) and r[i] is not None]
        if vals and all(isinstance(v, (int, float)) for v in vals):
            numeric.append(c)
    width = sum(max(len(str(c)), max((len(str(r[i])) for r in sample if i < len(r)), default=0)) for i, c in enumerate(cols))
    mode = "inline" if len(cols) <= 6 and width <= 90 else ("scroll" if len(cols) <= 14 else "wide")
    return {"mode": mode, "columns": len(cols), "numeric": numeric, "chars": width}
