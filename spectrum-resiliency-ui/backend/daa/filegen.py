"""
Files Claude generates for download, and chart specifications the browser renders.

create_file(kind, file_name, content, title, charts):
  txt               header + text (markdown is flattened to readable text; a JSON table becomes a fixed-width table)
  md json           content as is (json pretty-printed)
  sql               documented, formatted script: plain SQL, {"query_ids": [...]} or {"queries": [{"purpose", "sql"}]}
  csv               content is text, or JSON {"columns": [...], "rows": [[...], ...]}
  xlsx              JSON {"columns", "rows"} or {"sheets": [...]}; styled Excel tables + NATIVE Excel charts
  pdf               light markdown rendered with Typst (Spectrum template, [[chart:N]] placeholders)
  html              self-contained interactive page (markdown + live ECharts), or Claude-authored HTML kept as is
create_image(spec, format): standalone png / jpeg / svg of a chart.
Full multi-section reports with an appendix of the SQL behind them: see report.py + render/build.py.

Files land in <uploads_dir>/u<user>/c<conversation>/out/<file_id>_<name> and a row in DAA_FILES.
Nothing here executes content; it is all data rendering. HTML files are only ever served sandboxed.

Charts are not files: validate_chart() checks a spec; the UI draws it with Apache ECharts (static/echarts-spec.js)
and the same spec drives PDF/Excel/HTML renderers. The spec is stored with the answer so history re-renders.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import db
from .config import get_config
from .documents import conversation_dir

log = logging.getLogger("daa.filegen")

KINDS = ("txt", "md", "sql", "json", "csv", "xlsx", "pdf", "html", "docx")
IMAGE_KINDS = ("png", "jpeg", "svg")
PREVIEW_KINDS = ("html", "png", "jpeg", "svg", "pdf", "xlsx", "docx", "csv", "txt", "md", "sql", "json")
RENDERED_PREVIEW_KINDS = ("xlsx", "docx", "csv", "txt", "md", "sql", "json")   # server renders an HTML view of these
CHART_TYPES = ("bar", "horizontal_bar", "stacked_bar", "line", "area", "scatter", "pie", "doughnut", "radar", "mixed",
               "heatmap", "treemap", "sunburst", "sankey", "funnel", "gauge", "histogram", "boxplot", "candlestick")
SERIES_TYPES = ("bar", "horizontal_bar", "stacked_bar", "line", "area", "scatter", "pie", "doughnut", "radar", "mixed",
                "funnel", "candlestick", "boxplot", "histogram")
MAX_SERIES = 12
MAX_POINTS = 2000


class FileError(ValueError):
    """Safe to show (to Claude and to the user)."""


def _safe_name(name: str, kind: str) -> str:
    base = os.path.basename(name or "").strip() or f"result.{kind}"
    base = re.sub(r"[^\w.\-() ]+", "_", base)[:100]
    if not base.lower().endswith("." + kind):
        base = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", base) + "." + kind
    return base


def _norm_sheet(sh: Any) -> Any:
    """One sheet in the shapes a model plausibly writes -> {name, columns, rows}: headers/header for columns, data/records for rows, rows as a list
    of dicts, title/sheet/sheet_name for the name. Anything else is returned unchanged (the renderer reports it)."""
    if not isinstance(sh, dict):
        return sh
    out = dict(sh)
    for alt in ("headers", "header", "cols", "fields"):
        if "columns" not in out and isinstance(out.get(alt), list):
            out["columns"] = out.pop(alt)
    for alt in ("data", "records", "values", "table"):
        if "rows" not in out and isinstance(out.get(alt), list):
            out["rows"] = out.pop(alt)
    for alt in ("title", "sheet", "sheet_name", "sheetName"):
        if "name" not in out and isinstance(out.get(alt), str):
            out["name"] = out[alt]
    rows = out.get("rows")
    if isinstance(rows, list) and rows and all(isinstance(r, dict) for r in rows):
        cols = out.get("columns") if isinstance(out.get("columns"), list) else list(dict.fromkeys(k for r in rows for k in r))
        out["columns"], out["rows"] = cols, [[r.get(c) for c in cols] for r in rows]
    return out


def table_problem(content: Any) -> str:
    """Why `content` is not a table/workbook, in words the model can act on ('' when it is fine)."""
    data = content
    if isinstance(content, str):
        t = content.strip()
        if not t:
            return "content is empty"
        if t[0] not in "{[":
            return "content must be JSON (it starts with %r); pass an object, not text or markdown" % t[:20]
        try:
            data = json.loads(t)
        except json.JSONDecodeError as exc:
            return (f"content is not valid JSON: {exc.msg} at character {exc.pos} of {len(t)} "
                    f"(near {t[max(0, exc.pos - 30):exc.pos + 30]!r}); a very large workbook is safer built from datasets or in several smaller sheets")
    if isinstance(data, list):
        data = {"sheets": data}
    if not isinstance(data, dict):
        return "content must be a JSON object"
    if isinstance(data.get("sheets"), list):
        for i, sh in enumerate(data["sheets"]):
            sh = _norm_sheet(sh)
            if not isinstance(sh, dict):
                return f"sheets[{i}] is not an object"
            if not isinstance(sh.get("columns"), list) or not isinstance(sh.get("rows"), list):
                return f"sheets[{i}] ({sh.get('name') or 'unnamed'}) needs \"columns\": [...] and \"rows\": [[...], ...]; it has keys {sorted(sh)[:8]}"
        return "" if data["sheets"] else "\"sheets\" is empty"
    d = _norm_sheet(data)
    if isinstance(d.get("columns"), list) and isinstance(d.get("rows"), list):
        return ""
    return f"content needs \"columns\" and \"rows\", or \"sheets\": [{{name, columns, rows}}]; it has keys {sorted(data)[:8]}"


def _table_from(content: Any) -> Optional[Dict[str, Any]]:
    """Accepts a dict or a JSON string with columns/rows or sheets (and the common variants: a top-level list of sheets, headers/data, rows as
    objects). Returns None if it is not that shape; table_problem() says why."""
    if table_problem(content):
        return None
    data = json.loads(content.strip()) if isinstance(content, str) else content
    if isinstance(data, list):
        data = {"sheets": data}
    if isinstance(data.get("sheets"), list):
        return {**data, "sheets": [_norm_sheet(sh) for sh in data["sheets"]]}
    return _norm_sheet(data)


# --------------------------------------------------------------------------- #
# Chart images (matplotlib, Spectrum palette) for PDF and Excel
# --------------------------------------------------------------------------- #

# one palette for every chart in the product (mirrors static/echarts-spec.js): Spectrum blue, then Apple's system hues
# One colour contract across every chart: blue = current / correct, orange = defect, grey = baseline (drawn hatched), then neutral extras. No purple or violet.
CONTRACT = {"current": "#0076BC", "defect": "#E8730C", "baseline": "#8A94A6", "ok": "#2E9E5B"}
PALETTE = ["#0076BC", "#E8730C", "#2E9E5B", "#8A94A6", "#30B0C7", "#E6A100", "#A2845E", "#00A39B", "#D94444", "#5B6B82", "#6FA8DC", "#C98A4B"]


def compact(v: float, prefix: str = "") -> str:
    """3500000 -> $3.5M style tick labels; small numbers stay whole."""
    a = abs(v)
    for div, suf in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= div:
            n = v / div
            return f"{prefix}{n:.1f}".rstrip("0").rstrip(".") + suf
    return f"{prefix}{v:,.0f}" if float(v).is_integer() else f"{prefix}{v:,.2f}".rstrip("0").rstrip(".")


def _wrap_label(text: Any, width: int, lines: int = 2) -> str:
    """A category label on at most `lines` lines of `width` characters; what does not fit ends in an ellipsis (the data keeps the full label)."""
    import textwrap
    width = max(6, int(width))
    parts = textwrap.wrap(str(text), width=width, break_long_words=True) or [""]
    if len(parts) > lines:
        parts = parts[:lines]
        parts[-1] = parts[-1][: max(1, width - 1)].rstrip() + "\u2026"
    return "\n".join(parts)


def category_ticks(labels: List[str], horizontal: bool, width_in: float, fscale: float = 1.0) -> Dict[str, Any]:
    """How the category labels of a PNG chart are drawn: {labels, fontsize, rotation, ha, step}. Rows: the gutter follows the longest label up to
    about 40% of the width, two lines before anything is cut. Columns: plain when they fit, two lines when that fits, otherwise rotated in a
    smaller font down to a floor of 6.5pt (validate_chart already turned bar charts with labels longer than that into rows)."""
    n = len(labels)
    longest = max((len(str(l)) for l in labels), default=0)
    if horizontal:
        fs = (8.0 if n <= 20 else 7.0 if n <= 32 else 6.5) * fscale
        budget = int(width_in * 72 * 0.40 / (fs * 0.55))
        if longest <= min(budget, 34):
            shown = [str(l) for l in labels]
        elif n <= 16:
            shown = [_wrap_label(l, min(budget, max(30, (longest + 1) // 2 + 3)), 2) for l in labels]
        else:
            shown = [_wrap_label(l, min(budget, 44), 1) for l in labels]
        return {"labels": shown, "fontsize": fs, "rotation": 0, "ha": "right", "step": 1}
    fs = 8.0 * fscale
    slot = int((width_in * 72 * 0.86 / max(1, n)) / (fs * 0.55))
    word = max((len(w) for l in labels for w in (str(l).split() or [""])), default=0)
    if longest <= slot:
        return {"labels": [str(l) for l in labels], "fontsize": fs, "rotation": 0, "ha": "center", "step": 1}
    if word <= slot and (longest + 1) // 2 + 2 <= slot:
        return {"labels": [_wrap_label(l, slot, 2) for l in labels], "fontsize": fs, "rotation": 0, "ha": "center", "step": 1}
    fs = (8.0 if n <= 16 else 7.0 if n <= 40 else 6.5) * fscale
    step = max(1, -(-n // 30))                                            # a very long axis shows every k-th label
    return {"labels": [_wrap_label(l, 26, 1) for l in labels], "fontsize": fs, "rotation": 40, "ha": "right", "step": step}


def chart_png(spec: Dict[str, Any], width_in: float = 8.0, height_in: float = 4.2, dpi: int = 150) -> bytes:
    """Render a validated chart spec (validate_chart output) to PNG bytes."""
    return chart_image(spec, "png", width_in, height_in, dpi)


def chart_image(spec: Dict[str, Any], fmt: str = "png", width_in: float = 8.0, height_in: float = 4.2, dpi: int = 150) -> bytes:
    """Render a validated chart spec with matplotlib to png / jpeg / svg bytes."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    if spec.get("type") == "custom":
        return _custom_placeholder(spec, fmt, width_in, height_in, dpi)
    from .render import normalise as _norm
    if not spec.get("axis_norm"):                                             # a spec that skipped validate_chart gets the same axis and number rules
        import copy
        spec = _norm.chart(copy.deepcopy(spec))
    spec = _apply_style_data(spec)
    vf = _norm.value_format(spec) if (spec.get("_percent") or not spec.get("value_format")) else spec["value_format"]
    style = set(spec.get("style") or [])
    ctype = spec["type"]; labels = spec.get("labels") or []; series = spec.get("series") or []
    sstyle = {str(st.get("name")): st for st in (spec.get("series_style") or []) if st.get("name") is not None}
    sindex = {int(st["index"]): st for st in (spec.get("series_style") or []) if "index" in st}
    global PALETTE
    saved_palette = PALETTE
    base_pal = (_CVD if "colorblind" in style else _VIVID if "vivid" in style else [_mix(c, "#FFFFFF", 0.45) for c in saved_palette] if "pastel" in style
                else _MONO if "monochrome" in style else saved_palette)
    PALETTE = (list(spec["colors"]) + [c for c in base_pal if c not in spec["colors"]]) if spec.get("colors") else base_pal
    dark = "dark" in style
    bg, ink, muted, grid_c = ("#1C1C1E", "#F5F5F7", "#98989D", "#3A3A3C") if dark else ("white", "#1D1D1F", "#6E6E73", "#E5E5EA")
    fscale = 1.35 if "large_fonts" in style else 1.0
    plt.rcParams.update({"text.color": ink, "axes.labelcolor": ink, "xtick.color": muted, "ytick.color": muted, "axes.edgecolor": grid_c if dark else "#D1D1D6",
                         "font.size": 10 * fscale, "legend.fontsize": 8 * fscale, "axes.titlesize": 11 * fscale})
    fig, ax = plt.subplots(figsize=(width_in, height_in), dpi=dpi)
    fig.patch.set_facecolor(bg); ax.set_facecolor(bg)
    legend_rows = 0
    if ctype in ("heatmap", "treemap", "sunburst", "sankey", "funnel", "gauge", "boxplot", "candlestick"):
        _special_chart(fig, ax, spec)
    elif ctype in ("pie", "doughnut"):
        vals = [v or 0 for v in series[0]["values"]]
        wedges, _ = ax.pie(vals, colors=PALETTE[: len(vals)], startangle=90, wedgeprops={"width": 0.45} if ctype == "doughnut" else None)
        tot_ = sum(vals) or 1
        ax.legend(wedges, [f"{_wrap_label(l, 30, 1)}  {_norm.fmt_value(v, {'unit': 1})} ({v / tot_ * 100:.1f}%)" for l, v in zip(labels, vals)], loc="center left", bbox_to_anchor=(1, 0.5),
                  frameon=False, fontsize=8 if len(vals) <= 12 else 7 if len(vals) <= 20 else 6.5, ncol=1 if len(vals) <= 20 else 2)
        ax.set_aspect("equal")
    elif ctype == "scatter":
        for i, sr in enumerate(series):
            pts = sr["values"]
            ax.scatter([p_["x"] for p_ in pts], [p_["y"] for p_ in pts], s=14, color=PALETTE[i % len(PALETTE)], label=sr["name"])
        from matplotlib.ticker import FuncFormatter as _SF
        for axis_, lab_ in ((ax.xaxis, spec.get("x_label")), (ax.yaxis, spec.get("y_label"))):          # named axes, readable numbers
            axis_.set_major_formatter(_SF(lambda v, _p: compact(v)))
            if lab_:
                axis_.set_label_text(lab_, fontsize=9)
        ax.grid(color=grid_c); ax.set_axisbelow(True)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        if len(series) > 1:
            ax.legend(frameon=False, fontsize=8, loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=min(len(series), 5), borderaxespad=0.3); legend_rows = 1
    elif ctype == "radar":
        n = len(labels); ang = np.linspace(0, 2 * np.pi, n, endpoint=False).tolist(); ang += ang[:1]
        plt.close(fig); fig = plt.figure(figsize=(height_in, height_in), dpi=dpi); ax = fig.add_subplot(111, polar=True)
        for i, sr in enumerate(series):
            v = [x or 0 for x in sr["values"]] + [sr["values"][0] or 0]
            ax.plot(ang, v, color=PALETTE[i % len(PALETTE)], label=sr["name"]); ax.fill(ang, v, color=PALETTE[i % len(PALETTE)], alpha=0.15)
        ax.set_xticks(ang[:-1]); ax.set_xticklabels(labels, fontsize=8)
    else:
        x = np.arange(len(labels))
        bars = [sr for sr in series if not (ctype == "mixed" and sr.get("type") == "line")]
        lines = [sr for sr in series if ctype in ("line", "area") or (ctype == "mixed" and sr.get("type") == "line")]
        if ctype in ("line", "area"):
            bars = []
        width = 0.8 / max(1, len(bars)) if not spec.get("stacked") else 0.7
        bottom = np.zeros(len(labels))
        for i, sr in enumerate(bars):
            vals = np.array([v if v is not None else 0 for v in sr["values"]], dtype=float)
            color = (sstyle.get(sr["name"]) or sindex.get(i) or {}).get("color") or PALETTE[i % len(PALETTE)]
            if spec.get("horizontal"):
                ax.barh(x if spec.get("stacked") else x + (i - (len(bars) - 1) / 2) * width, vals, height=width, left=bottom if spec.get("stacked") else None, color=color, label=sr["name"])
            else:
                ax.bar(x if spec.get("stacked") else x + (i - (len(bars) - 1) / 2) * width, vals, width=width, bottom=bottom if spec.get("stacked") else None, color=color, label=sr["name"])
            if spec.get("stacked"):
                bottom = bottom + vals
        for j, sr in enumerate(lines):
            vals = [v if v is not None else float("nan") for v in sr["values"]]
            st = sstyle.get(sr["name"]) or sindex.get(len(bars) + j) or {}
            color = st.get("color") or PALETTE[(len(bars) + j) % len(PALETTE)]
            ax.plot(x, vals, marker=("" if st.get("marker") in (False, "none") else "o"), markersize=3, linewidth=float(st.get("width") or 1.8), color=color, label=sr["name"],
                    linestyle=("--" if st.get("dashed") or st.get("line_type") == "dashed" else ":" if st.get("line_type") == "dotted" else "-"))
            if ctype == "area":
                ax.fill_between(x, [0 if v != v else v for v in vals], color=color, alpha=0.18)
        band = spec.get("band")
        if band and not spec.get("horizontal"):
            lo = np.array([np.nan if v is None else float(v) for v in band["lower"]], dtype=float)
            hi = np.array([np.nan if v is None else float(v) for v in band["upper"]], dtype=float)
            ax.fill_between(x[: len(lo)], lo, hi, color="#032A50", alpha=0.10, linewidth=0, label=band.get("name") or "expected range")
            if band.get("expected"):
                ex = [np.nan if v is None else float(v) for v in band["expected"]]
                ax.plot(x[: len(ex)], ex, color="#032A50", alpha=0.55, linewidth=1, linestyle="--", label="expected")
        for m in spec.get("marks") or []:
            if m["x"] not in labels:
                continue
            xi = labels.index(m["x"]); sr = (bars + lines)[min(m.get("series", 0), max(0, len(bars + lines) - 1))] if (bars + lines) else None
            yv = sr["values"][xi] if sr and xi < len(sr["values"]) else None
            if yv is None:
                continue
            colr = "#D94444" if m["kind"] == "anomaly" else "#E6A100" if m["kind"] == "change" else "#5B6B82"
            if spec.get("horizontal"):
                ax.scatter([yv], [xi], s=70, color=colr, zorder=5, edgecolors="white")
            else:
                ax.scatter([xi], [yv], s=70, color=colr, zorder=5, edgecolors="white")
                if m.get("text"):
                    ax.annotate(m["text"], (xi, yv), textcoords="offset points", xytext=(0, 9), ha="center", fontsize=7 * fscale, color=colr)
                if m["kind"] == "change":
                    ax.axvline(xi, color=colr, linestyle="--", linewidth=1, alpha=0.8)
        if not spec.get("horizontal") and bars and len(labels) <= 3:              # one or two bars do not fill the whole plot
            pad_ = (4 - len(labels)) * 0.5
            ax.set_xlim(-0.5 - pad_, len(labels) - 0.5 + pad_)
        ct = category_ticks(labels, bool(spec.get("horizontal")), width_in, fscale)
        if spec.get("horizontal"):
            ax.set_yticks(x); ax.set_yticklabels(ct["labels"], fontsize=ct["fontsize"], linespacing=1.05); ax.invert_yaxis()
        else:
            ax.set_xticks(x[::ct["step"]]); ax.set_xticklabels(ct["labels"][::ct["step"]], fontsize=ct["fontsize"], rotation=ct["rotation"], ha=ct["ha"], linespacing=1.05,
                                                               rotation_mode="anchor" if ct["rotation"] else None)
        if "no_gridlines" in style or "minimal" in style:
            ax.grid(False)
        else:
            ax.grid(axis="x" if spec.get("horizontal") else "y", color=grid_c); ax.set_axisbelow(True)
        for sp in (("top", "right", "left", "bottom") if "minimal" in style else ("top", "right")):
            ax.spines[sp].set_visible(False)
        few = len(bars) == 1 and not lines and len(labels) <= 12 and "minimal" not in style          # as on screen: every bar is labelled when there are few
        if ("labels" in style or few) and bars and not spec.get("stacked"):
            for cont in ax.containers:
                try:
                    ax.bar_label(cont, labels=[("" if v == 0 and not few else _norm.fmt_value(float(v), vf)) for v in cont.datavalues], fontsize=7 * fscale, color=ink, padding=2)
                except Exception:  # noqa: BLE001
                    pass
            if spec.get("horizontal"):                                    # room for the label beside the longest bar
                lo_, hi_ = ax.get_xlim(); ax.set_xlim(lo_, hi_ + (hi_ - lo_) * 0.07)
            else:
                lo_, hi_ = ax.get_ylim(); ax.set_ylim(lo_, hi_ + (hi_ - lo_) * 0.05)
        if spec.get("x_label"):
            (ax.set_ylabel if spec.get("horizontal") else ax.set_xlabel)(spec["x_label"], fontsize=9)
        if spec.get("y_label"):
            (ax.set_xlabel if spec.get("horizontal") else ax.set_ylabel)(spec["y_label"], fontsize=9)
        ax.ticklabel_format(axis="x" if spec.get("horizontal") else "y", style="plain")
        try:                                                                  # readable value axis: 3,500,000 reads $3.5M, never a run of zeros
            from matplotlib.ticker import FuncFormatter
            _pre = "$" if re.search(r"\$|usd|revenue|amount|cost|price|spend", f"{spec.get('y_label', '')} {spec.get('title', '')}", re.I) else ""
            (ax.xaxis if spec.get("horizontal") else ax.yaxis).set_major_formatter(FuncFormatter(lambda v, _p, pre=_pre: compact(v, pre)))
        except Exception:                                                     # noqa: BLE001
            pass
        if vf.get("kind") == "percent":                                       # 0%, 25% ... and a share axis that stops at 100
            from matplotlib.ticker import FuncFormatter as _FF
            vax = ax.xaxis if spec.get("horizontal") else ax.yaxis
            vax.set_major_formatter(_FF(lambda v, _p: _norm.fmt_tick(v, vf)))
            if vf.get("axis_max"):
                lo_, hi_ = (ax.get_xlim() if spec.get("horizontal") else ax.get_ylim())
                hi_ = max(float(vf["axis_max"]), min(hi_, float(vf["axis_max"]) * 1.09))       # the tick scale ends at 100; the sliver beyond it is room for a value label
                (ax.set_xlim if spec.get("horizontal") else ax.set_ylim)(0, hi_)
                vax.set_ticks([t_ for t_ in range(0, 101, 20)])
        lg = spec.get("legend") or {}
        if (len(series) > 1 or ctype == "mixed") and "no_legend" not in style and "minimal" not in style and lg.get("show") is not False:
            loc = {"right": "center left", "left": "center right", "bottom": "upper center", "top": "upper center"}.get(str(lg.get("position") or ""), "best")
            kw = {"loc": loc}
            if lg.get("position") == "right":
                kw["bbox_to_anchor"] = (1.01, 0.5)
            elif lg.get("position") == "bottom":
                kw["bbox_to_anchor"] = (0.5, -0.18); kw["ncol"] = min(4, len(series))
            elif not lg.get("position"):                                      # above the plot, under the title: a legend never sits on the data
                n_items = len(series) + (1 if spec.get("band") else 0) + (1 if (spec.get("band") or {}).get("expected") else 0)
                kw = {"loc": "lower left", "bbox_to_anchor": (0.0, 1.0), "ncol": min(n_items, 4 if max(len(str(sr["name"])) for sr in series) > 14 else 6),
                      "borderaxespad": 0.3, "handlelength": 1.2, "columnspacing": 1.4, "handletextpad": 0.5}
                legend_rows = -(-n_items // kw["ncol"])
            leg = ax.legend(frameon=False, fontsize=float(lg.get("font_size") or 8 * fscale), **kw)
            if lg.get("bold"):
                for t_ in leg.get_texts():
                    t_.set_fontweight("bold")
    if spec.get("title"):
        ts = spec.get("title_style") or {}
        import textwrap as _tw
        t_fs = float(ts.get("font_size") or 11 * fscale)
        t_lines = _tw.wrap(str(spec["title"]), width=max(20, int(width_in * 72 * 0.62 / (t_fs * 0.6)))) or [""]
        if len(t_lines) > 3:
            t_lines = t_lines[:3]; t_lines[-1] = t_lines[-1].rstrip(" .,;:") + "\u2026"
        (fig.axes[0] if fig.axes else ax).set_title("\n".join(t_lines), pad=6 + 14 * fscale * legend_rows, fontsize=t_fs, color=ts.get("color") or ("#DCE8F5" if dark else "#032A50"),
                                                    loc={"center": "center", "right": "right"}.get(str(ts.get("align") or ""), "left"), fontweight="normal" if ts.get("bold") is False else "bold")
    img = spec.get("image") or {}
    if img.get("data_url"):
        try:
            import base64
            from PIL import Image as _PI
            raw = base64.b64decode(img["data_url"].split(",", 1)[1])
            logo = _PI.open(io.BytesIO(raw)).convert("RGBA")
            wpx = int(img.get("width") or 90) * dpi // 96
            logo = logo.resize((wpx, max(1, int(logo.height * wpx / logo.width))))
            fw, fh = int(width_in * dpi), int(height_in * dpi)
            p_ = str(img.get("position") or "top-right"); m_ = int(img.get("margin") or 8)
            xo = m_ if "left" in p_ else fw - logo.width - m_ if "right" in p_ else (fw - logo.width) // 2
            yo = fh - logo.height - m_ if "top" in p_ else m_ if "bottom" in p_ else (fh - logo.height) // 2
            fig.figimage(logo, xo=xo, yo=yo, alpha=float(img.get("opacity") or 1.0), zorder=10)
        except Exception:  # noqa: BLE001
            pass
    try:
        fig.tight_layout()
    except Exception:  # noqa: BLE001
        pass
    buf = io.BytesIO()
    fmt = "jpg" if fmt == "jpeg" else fmt
    fig.savefig(buf, format=fmt, dpi=dpi, facecolor=("none" if "transparent" in style else bg), transparent="transparent" in style)
    plt.close(fig)
    plt.rcdefaults()
    PALETTE = saved_palette
    return buf.getvalue()


def _custom_placeholder(spec: Dict[str, Any], fmt: str, width_in: float, height_in: float, dpi: int) -> bytes:
    """A custom (raw ECharts) chart has no matplotlib equivalent: without Chromium it becomes a labelled placeholder."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(width_in, height_in), dpi=dpi)
    ax.axis("off")
    ax.text(0.5, 0.55, spec.get("title") or "Custom chart", ha="center", va="center", fontsize=13, color="#032A50", fontweight="bold")
    ax.text(0.5, 0.42, "This chart is interactive (custom ECharts) and is shown in the HTML version; install Chromium on the server to embed it as an image.",
            ha="center", va="center", fontsize=8, color="#5B6B82", wrap=True)
    buf = io.BytesIO()
    fig.savefig(buf, format="jpg" if fmt == "jpeg" else fmt, dpi=dpi, facecolor="white")
    plt.close(fig)
    return buf.getvalue()


_CVD = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#F0E442", "#000000"]
_VIVID = ["#0066FF", "#FF5A1F", "#00B36B", "#FFB300", "#E6007E", "#00A3A3", "#7A3CFF", "#E60000", "#003F8A", "#00B8D9", "#9C6B00", "#6B7A90"]
_MONO = ["#032A50", "#004F86", "#0076BC", "#3F93CE", "#7DB6DF", "#B9D8EE"]


def _mix(hex1: str, hex2: str, t: float) -> str:
    a, b = int(hex1[1:], 16), int(hex2[1:], 16)
    ch = [round(((a >> sh) & 255) * (1 - t) + ((b >> sh) & 255) * t) for sh in (16, 8, 0)]
    return "#%02X%02X%02X" % tuple(ch)


def _apply_style_data(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Data-side style effects shared with echarts-spec.js prepare(): sorted, percent (series charts only)."""
    style = set(spec.get("style") or [])
    if not style or spec["type"] not in ("bar", "horizontal_bar", "stacked_bar", "line", "area", "mixed"):
        return spec
    sp = json.loads(json.dumps(spec))
    labels = sp.get("labels") or []; series = sp.get("series") or []
    if "sorted" in style and sp["type"] in ("bar", "horizontal_bar", "stacked_bar") and labels and series:
        tot = [sum(float(sr["values"][i] or 0) for sr in series) for i in range(len(labels))]
        idx = sorted(range(len(labels)), key=lambda i: -tot[i])
        sp["labels"] = [labels[i] for i in idx]
        for sr in series:
            sr["values"] = [sr["values"][i] for i in idx]
    if "percent" in style and series:
        if sp.get("stacked") or sp["type"] == "stacked_bar":
            col = [sum(float(sr["values"][i] or 0) for sr in series) for i in range(len(labels))]
            for sr in series:
                sr["values"] = [round(float(v or 0) / col[i] * 100, 1) if col[i] else 0 for i, v in enumerate(sr["values"])]
        else:
            for sr in series:
                st = sum(float(v or 0) for v in sr["values"])
                sr["values"] = [round(float(v or 0) / st * 100, 1) if st else 0 for v in sr["values"]]
        sp["y_label"] = ((sp.get("y_label") or "") + " (% of total)").strip()
        sp["_percent"] = True
    return sp


def _special_chart(fig, ax, spec: Dict[str, Any]) -> None:
    """matplotlib versions of the non-series chart types (used when Chromium is not available)."""
    import matplotlib.pyplot as plt
    import numpy as np
    ctype = spec["type"]
    if ctype == "heatmap":
        m = np.array([[np.nan if v is None else v for v in row] for row in spec["series"][0]["values"]], dtype=float)
        im = ax.imshow(m, cmap="Blues", aspect="auto")
        ax.set_xticks(range(len(spec["labels"]))); ax.set_xticklabels([_wrap_label(l, 22, 1) for l in spec["labels"]], fontsize=7, rotation=45, ha="right", rotation_mode="anchor")
        ax.set_yticks(range(len(spec["y_labels"]))); ax.set_yticklabels([_wrap_label(l, 34, 1) for l in spec["y_labels"]], fontsize=7)
        if m.size <= 400:
            for i in range(m.shape[0]):
                for j in range(m.shape[1]):
                    if not np.isnan(m[i, j]):
                        ax.text(j, i, f"{m[i, j]:,.0f}" if abs(m[i, j]) >= 10 else f"{m[i, j]:.2g}", ha="center", va="center", fontsize=6,
                                color="white" if m[i, j] > np.nanmax(m) * 0.6 else "#16233A")
        fig.colorbar(im, ax=ax, fraction=0.03, pad=0.02)
    elif ctype == "funnel":
        vals = [v or 0 for v in spec["series"][0]["values"]]; n = len(vals); mx = max(vals) or 1
        for i, (lab, v) in enumerate(zip(spec["labels"], vals)):
            w = v / mx
            ax.barh(n - i, w, left=(1 - w) / 2, height=0.8, color=PALETTE[i % len(PALETTE)])
            ax.text(0.5, n - i, f"{lab}: {v:,.0f}", ha="center", va="center", fontsize=8, color="white" if w > 0.35 else "#16233A")
        ax.set_xlim(0, 1); ax.axis("off")
    elif ctype == "gauge":
        v, lo, hi = spec["value"], spec["min"], spec["max"]
        frac = 0 if hi == lo else max(0.0, min(1.0, (v - lo) / (hi - lo)))
        theta = np.linspace(np.pi, 0, 200)
        ax.plot(np.cos(theta), np.sin(theta), color="#E8F1F9", linewidth=22, solid_capstyle="butt")
        t2 = np.linspace(np.pi, np.pi - np.pi * frac, max(2, int(200 * frac)))
        ax.plot(np.cos(t2), np.sin(t2), color="#0076BC", linewidth=22, solid_capstyle="butt")
        ax.text(0, 0.15, f"{v:,.4g}{spec.get('unit', '')}", ha="center", fontsize=20, color="#032A50", fontweight="bold")
        ax.text(-1, -0.15, f"{lo:,.4g}", ha="center", fontsize=8, color="#5B6B82"); ax.text(1, -0.15, f"{hi:,.4g}", ha="center", fontsize=8, color="#5B6B82")
        ax.set_xlim(-1.25, 1.25); ax.set_ylim(-0.3, 1.2); ax.set_aspect("equal"); ax.axis("off")
    elif ctype == "boxplot":
        groups = spec["series"][0]["values"]
        bp = ax.boxplot(groups, patch_artist=True, widths=0.55, medianprops={"color": "#032A50"})
        ax.set_xticks(range(1, len(spec["labels"]) + 1)); ax.set_xticklabels(spec["labels"])
        for i, b in enumerate(bp["boxes"]):
            b.set_facecolor(PALETTE[i % len(PALETTE)]); b.set_alpha(0.75)
        ax.tick_params(axis="x", labelsize=8); ax.grid(axis="y", color="#E8F1F9"); ax.set_axisbelow(True)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
    elif ctype == "candlestick":
        for i, (o, c, lo, hi) in enumerate(spec["series"][0]["values"]):
            up = c >= o; color = "#1B7F4F" if up else "#B3261E"
            ax.plot([i, i], [lo, hi], color=color, linewidth=1)
            ax.add_patch(plt.Rectangle((i - 0.3, min(o, c)), 0.6, max(abs(c - o), 1e-9), color=color))
        ax.set_xticks(range(len(spec["labels"]))); ax.set_xticklabels(spec["labels"], fontsize=7, rotation=45, ha="right")
        ax.grid(axis="y", color="#E8F1F9"); ax.set_axisbelow(True)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
    elif ctype == "treemap":
        flat = _flatten_tree(spec["data"])
        rects = _squarify([v for _, v in flat], 0, 0, 100, 60)
        for i, ((name, v), (x, y, w, h)) in enumerate(zip(flat, rects)):
            ax.add_patch(plt.Rectangle((x, y), w, h, facecolor=PALETTE[i % len(PALETTE)], edgecolor="white", linewidth=1.5))
            if w > 8 and h > 5:
                room = max(4, int(w * 1.9))                                 # characters that fit across this rectangle at 7pt
                short = name if len(name) <= room else name.split(" / ")[-1]
                ax.text(x + w / 2, y + h / 2, f"{_wrap_label(short, room, 1)}\n{v:,.4g}", ha="center", va="center", fontsize=7, color="white")
        ax.set_xlim(0, 100); ax.set_ylim(0, 60); ax.invert_yaxis(); ax.axis("off")
    elif ctype == "sunburst":
        levels: List[List[tuple]] = []
        def walk(nodes, depth, parent_angle_scale):
            if depth >= len(levels):
                levels.append([])
            for n in nodes:
                levels[depth].append((n["name"], n["value"]))
                if n.get("children"):
                    walk(n["children"], depth + 1, None)
        walk(spec["data"], 0, None)
        radius = 0.35
        for depth, items in enumerate(levels[:4]):
            vals = [v for _, v in items]
            wedges, _ = ax.pie(vals, radius=radius + 0.22 * (depth + 1), startangle=90, counterclock=False,
                               colors=[PALETTE[i % len(PALETTE)] for i in range(len(vals))],
                               wedgeprops={"width": 0.22, "edgecolor": "white"},
                               labels=[n if depth == 0 else "" for n, _ in items], textprops={"fontsize": 7})
        ax.set_aspect("equal")
    elif ctype == "sankey":
        links = spec["links"]; nodes = spec["nodes"]
        sources = [n for n in nodes if any(l["source"] == n for l in links)]
        targets = [n for n in nodes if any(l["target"] == n for l in links) and n not in sources] or [n for n in nodes if n not in sources]
        def positions(names):
            tot = sum(sum(l["value"] for l in links if l["source"] == n or l["target"] == n) for n in names) or 1
            y, pos = 0.0, {}
            for n in names:
                h = sum(l["value"] for l in links if l["source"] == n or l["target"] == n) / tot
                pos[n] = (y, h); y += h + 0.02
            return pos
        lp, rp = positions(sources), positions(targets)
        for i, n in enumerate(sources):
            y, h = lp[n]; ax.add_patch(plt.Rectangle((0.02, y), 0.04, h, color=PALETTE[i % len(PALETTE)])); ax.text(0.0, y + h / 2, n, ha="right", va="center", fontsize=7)
        for i, n in enumerate(targets):
            y, h = rp[n]; ax.add_patch(plt.Rectangle((0.94, y), 0.04, h, color=PALETTE[(i + 3) % len(PALETTE)])); ax.text(1.0, y + h / 2, n, ha="left", va="center", fontsize=7)
        total = sum(l["value"] for l in links) or 1
        offs_l = {n: lp[n][0] for n in sources}; offs_r = {n: rp[n][0] for n in targets}
        for l in links:
            if l["source"] not in lp or l["target"] not in rp:
                continue
            w = l["value"] / total * 0.9
            y0, y1 = offs_l[l["source"]], offs_r[l["target"]]
            offs_l[l["source"]] += w; offs_r[l["target"]] += w
            xs = np.linspace(0.06, 0.94, 50); ys = y0 + (y1 - y0) * (1 - np.cos(np.linspace(0, np.pi, 50))) / 2
            ax.fill_between(xs, ys, ys + w, color="#3FA9F5", alpha=0.35, linewidth=0)
        ax.set_xlim(-0.25, 1.25); ax.set_ylim(1.1, -0.05); ax.axis("off")


def _flatten_tree(nodes: List[Dict[str, Any]], prefix: str = "") -> List[tuple]:
    out = []
    for n in nodes:
        if n.get("children"):
            out.extend(_flatten_tree(n["children"], prefix + n["name"] + " / "))
        else:
            out.append((prefix + n["name"], n.get("value", 0) or 0))
    out.sort(key=lambda t: -t[1])
    return out[:60]


def _squarify(values: List[float], x: float, y: float, w: float, h: float) -> List[tuple]:
    """Squarified treemap layout (Bruls et al.), returns rectangles in input order."""
    total = sum(values) or 1
    scaled = [v / total * w * h for v in values]
    rects: List[tuple] = []

    def worst(row, length):
        s = sum(row); mx, mn = max(row), min(row)
        return max((length ** 2) * mx / (s ** 2), (s ** 2) / ((length ** 2) * mn)) if s and mn else float("inf")

    def layout(row, x, y, w, h):
        s = sum(row)
        if w >= h:
            rw = s / h if h else 0
            yy = y
            for r in row:
                rh = r / rw if rw else 0
                rects.append((x, yy, rw, rh)); yy += rh
            return x + rw, y, w - rw, h
        rh = s / w if w else 0
        xx = x
        for r in row:
            rw = r / rh if rh else 0
            rects.append((xx, y, rw, rh)); xx += rw
        return x, y + rh, w, h - rh

    row: List[float] = []
    for v in scaled:
        length = min(w, h)
        if not row or worst(row + [v], length) <= worst(row, length):
            row.append(v)
        else:
            x, y, w, h = layout(row, x, y, w, h); row = [v]
    if row:
        layout(row, x, y, w, h)
    return rects


# --------------------------------------------------------------------------- #
# Renderers
# --------------------------------------------------------------------------- #

def _render_csv(content: Any) -> bytes:
    table = _table_from(content)
    if table is None:
        return str(content).encode("utf-8")
    if "sheets" in table:
        table = table["sheets"][0]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(table["columns"])
    for r in table["rows"]:
        w.writerow(["" if v is None else v for v in r])
    return buf.getvalue().encode("utf-8")


def _render_xlsx(content: Any, charts: Optional[List[Dict[str, Any]]] = None, theme: Optional[Dict[str, Any]] = None) -> bytes:
    """XlsxWriter workbook: styled Excel tables per sheet + native Excel charts (see render/xlsx_native.py)."""
    from .render import xlsx_native
    table = _table_from(content)
    if table is None:
        raise FileError('xlsx content was not usable: ' + (table_problem(content) or 'unknown shape') +
                        '. Expected {"sheets": [{"name": "Summary", "columns": ["A", "B"], "rows": [[1, 2]]}]} (or one sheet as {"columns", "rows"}); '
                        'a cell that starts with "=" becomes a live formula only when it is a plain calculation over cells of this workbook (SUM, ROUND, IF, IFERROR, AVERAGE ...), otherwise it stays text; charts go in the separate `charts` argument.')
    return xlsx_native.render_sheets(table, charts, theme)


def _render_pdf(content: Any, title: Optional[str], charts: Optional[List[Dict[str, Any]]] = None, env: str = "", dbn: str = "",
                theme: Optional[Dict[str, Any]] = None, ctx: Optional[Dict[str, Any]] = None) -> bytes:
    """Typst PDF from light markdown (see render/typst_pdf.py); charts = [{"title", "png"}] placed at [[chart:N]]."""
    from .render import typst_pdf
    text = content if isinstance(content, str) else json.dumps(content, indent=2, default=str)
    ctx = ctx or {}
    return typst_pdf.render_markdown_pdf(text, title, charts, env, dbn, theme=ctx.get("theme") or theme, logo=ctx.get("logo"), images=ctx.get("images"),
                                         image_loader=ctx.get("loader"), assets=ctx.get("assets"))


def _render_html(content: Any, title: Optional[str], charts: Optional[List[Dict[str, Any]]], env: str, dbn: str,
                 theme: Optional[Dict[str, Any]] = None, ctx: Optional[Dict[str, Any]] = None, libs: Optional[List[str]] = None) -> bytes:
    from .render import html_report
    text = content if isinstance(content, str) else json.dumps(content, indent=2, default=str)
    ctx = ctx or {}
    uid, cid = ctx.get("user_id") or 0, ctx.get("conversation_id") or 0
    if re.search(r"<(html|body|div|table|h1|p|section|script|style|svg|canvas)\b", text, re.I):
        return html_report.wrap_authored_html(text, charts, theme=ctx.get("theme") or theme, images=ctx.get("images"), user_id=uid, conversation_id=cid, libs=libs)
    return html_report.render_markdown_html(text, title, charts, env, dbn, theme=ctx.get("theme") or theme, logo=ctx.get("logo"), images=ctx.get("images"),
                                            user_id=uid, conversation_id=cid, assets=ctx.get("assets") if uid else None)


def _render_docx(content: Any, title: Optional[str], charts: Optional[List[Dict[str, Any]]], env: str, dbn: str,
                 theme: Optional[Dict[str, Any]] = None, ctx: Optional[Dict[str, Any]] = None) -> bytes:
    """Word document from light markdown (see render/docx_out.py); charts = [{"title", "png"}] placed at [[chart:N]]."""
    from .render import docx_out
    text = content if isinstance(content, str) else json.dumps(content, indent=2, default=str)
    ctx = ctx or {}
    return docx_out.render_markdown_docx(text, title, charts, env, dbn, theme=ctx.get("theme") or theme, logo=ctx.get("logo"), images=ctx.get("images"),
                                         image_loader=ctx.get("loader"), assets=ctx.get("assets"))


def resolve_chart_images(user_id: Optional[int], conversation_id: Optional[int], specs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Fill spec.image.data_url from spec.image.source (doc:N / file:N) so every renderer (browser, matplotlib,
    Chromium) can draw the overlay without reaching back to the server."""
    if not user_id:
        return specs
    from . import images as _images
    for sp in specs:
        img = sp.get("image") if isinstance(sp, dict) else None
        if isinstance(img, dict) and img.get("source") and not img.get("data_url"):
            try:
                data, ext = _images.load_source(user_id, conversation_id or 0, img["source"])
                data, ext = _images.embed_ready(data, ext)
                img["data_url"] = _images.data_url(data, ext)
            except Exception as exc:  # noqa: BLE001
                log.info("chart image %s not resolved: %s", img.get("source"), exc)
    return specs


def _image_context(user_id: Optional[int], conversation_id: Optional[int], theme: Optional[Dict[str, Any]], content: Any) -> Dict[str, Any]:
    """Logo bytes, pre-resolved [[image:...]] sources and a loader for the renderers."""
    ctx: Dict[str, Any] = {"user_id": user_id or 0, "conversation_id": conversation_id or 0, "images": {}, "logo": None, "loader": None, "assets": {}, "theme": theme}
    if not user_id:
        return ctx
    from . import images as _images
    from .render import theme as _theme
    ctx["loader"] = lambda src: _images.load_source(user_id, conversation_id or 0, src)
    if theme:
        resolved = _theme.resolve_assets(user_id, conversation_id or 0, theme)   # logo, watermark, cover/header/footer/heading images, palette colours
        ctx["theme"] = resolved["theme"]
        ctx["assets"] = resolved["assets"]
        ctx["logo"] = resolved["assets"].get("logo")
        ctx["asset_issues"] = resolved["issues"]
    text = content if isinstance(content, str) else ""
    for m in re.finditer(r"\[\[image:([^\]|]+?)(?:\|[^\]]*)?\]\]", text):
        src = m.group(1).strip()
        if src.isdigit():
            src = f"file:{src}"
        if src not in ctx["images"]:
            try:
                ctx["images"][src] = _images.load_source(user_id, conversation_id or 0, src)
            except Exception as exc:  # noqa: BLE001
                log.info("image %s not resolved: %s", src, exc)
    return ctx


def _chart_specs(charts: Any) -> List[Dict[str, Any]]:
    if not charts:
        return []
    if isinstance(charts, str):
        try:
            charts = json.loads(charts)
        except json.JSONDecodeError as exc:
            raise FileError(f"charts is not valid JSON: {exc}")
    if isinstance(charts, dict):
        charts = [charts]
    return [validate_chart(c) for c in charts[:20]]


def render(kind: str, content: Any, title: Optional[str], charts: Any = None, env: str = "", dbn: str = "",
           user_id: Optional[int] = None, conversation_id: Optional[int] = None, theme: Any = None, libs: Any = None) -> bytes:
    from .render import textfiles
    try:                                                              # no credential reaches a generated file (app/security/files.py)
        from app.security import files as _sec_files
        content, title, charts = _sec_files.scrub_content(content, "file"), _sec_files.scrub_content(title, "file"), _sec_files.scrub_content(charts, "file")
    except ImportError:
        pass
    specs = _chart_specs(charts) if kind in ("pdf", "xlsx", "html", "docx") else []
    if specs:
        resolve_chart_images(user_id, conversation_id, specs)
    th = None
    if theme and kind in ("pdf", "xlsx", "html", "docx"):
        from .render import theme as _theme
        th = _theme.normalize(theme)
        if th.get("chart_style"):
            for sp in specs:
                sp["style"] = sorted(set((sp.get("style") or []) + th["chart_style"]))
    if kind == "csv":
        return _render_csv(content)
    if kind == "xlsx":
        if th and th.get("palette_from") and user_id:
            from .render import theme as _theme
            th = _theme.resolve_assets(user_id, conversation_id or 0, th)["theme"]
        return _render_xlsx(content, specs, th)
    ctx = _image_context(user_id, conversation_id, th, content) if kind in ("pdf", "html", "docx") else {}
    if kind in ("pdf", "docx"):
        from .render import common as rcommon
        images = [{"title": sp.get("title") or f"Chart {i + 1}", "png": rcommon.chart_png(sp)} for i, sp in enumerate(specs)]
        if kind == "docx":
            return _render_docx(content, title, images, env, dbn, th, ctx)
        return _render_pdf(content, title, images, env, dbn, th, ctx)
    if kind == "html":
        if isinstance(libs, str):
            libs = [x.strip() for x in re.split(r"[,\s]+", libs) if x.strip()]
        return _render_html(content, title, specs, env, dbn, th, ctx, libs if isinstance(libs, list) else None)
    if kind == "sql":
        return textfiles.render_sql(content, title, env, dbn, user_id, conversation_id)
    if kind == "txt":
        return textfiles.render_txt(content, title, env, dbn)
    if kind == "json":
        if isinstance(content, str):
            try:
                content = json.loads(content)
            except json.JSONDecodeError:
                return content.encode("utf-8")
        return json.dumps(content, indent=2, default=str, ensure_ascii=False).encode("utf-8")
    return (content if isinstance(content, str) else json.dumps(content, indent=2, default=str)).encode("utf-8")


# --------------------------------------------------------------------------- #
# Create / fetch
# --------------------------------------------------------------------------- #

def store_file(user_id: int, conversation_id: int, env: str, dbn: str, kind: str, file_name: str, data: bytes) -> Dict[str, Any]:
    """Write bytes under the conversation's out/ folder and register the daa_files row."""
    s = get_config().settings
    try:                                                              # text outputs are scanned once more as written; HTML loses external references (app/security/files.py)
        from app.security import files as _sec_files
        data = _sec_files.scrub_bytes(kind, data, "file")
    except ImportError:
        pass
    if len(data) > s.generated_file_max_mb * 1024 * 1024:
        raise FileError(f"The file would be larger than {s.generated_file_max_mb} MB; reduce the content")
    name = _safe_name(file_name, kind)
    with db.app_conn() as conn:
        file_id = db.insert_returning_id(
            conn, "INSERT INTO daa_files (user_id, conversation_id, env_code, db_code, file_name, kind, size_bytes, storage_path) "
                  "VALUES (:u, :c, :e, :d, :n, :k, :s, 'pending')",
            {"u": user_id, "c": conversation_id, "e": env, "d": dbn, "n": name, "k": kind, "s": len(data)}, "file_id")
    folder = conversation_dir(user_id, conversation_id, "out")
    path = folder / f"{file_id}_{name}"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    with db.app_conn() as conn:
        db.execute(conn, "UPDATE daa_files SET storage_path = :p WHERE file_id = :f", {"p": str(path), "f": file_id})
    log.info("Generated file %s (%s, %d bytes) for user %s conv %s", file_id, name, len(data), user_id, conversation_id)
    info = {"file_id": file_id, "file_name": name, "kind": kind, "size_bytes": len(data),
            "download_url": f"/api/files/{file_id}", **({"preview_url": f"/api/files/{file_id}?inline=1"} if kind in PREVIEW_KINDS else {})}
    if kind in MANIFEST_KINDS:                                        # what was REALLY written, read back from the file on disk (never from the request)
        try:
            from . import manifest as _manifest
            info["manifest"] = _manifest.manifest_of_path(str(path), kind)
        except Exception as exc:  # noqa: BLE001 - the file exists; only its description is missing
            log.info("manifest of %s not read: %s", name, exc)
    return info


MANIFEST_KINDS = ("xlsx", "docx", "pptx", "pdf", "html", "csv")


def file_info(user_id: int, conversation_id: Optional[int], ref: Any) -> Dict[str, Any]:
    """The manifest of a file this conversation produced, read from disk. `ref` is a file id (12, "12", "file:12") or a file name (the newest file of
    that name in the conversation; the extension may be left out)."""
    from . import manifest as _manifest
    ref_s = str(ref if ref is not None else "").strip()
    m = re.match(r"^(?:file:|daa-)?(\d+)$", ref_s, re.I)
    with db.app_conn() as conn:
        if m:
            rows = db.fetch_all(conn, "SELECT file_id, user_id, conversation_id, file_name, kind, size_bytes, storage_path FROM daa_files WHERE file_id = :f", {"f": int(m.group(1))})
        else:
            rows = db.fetch_all(conn, "SELECT file_id, user_id, conversation_id, file_name, kind, size_bytes, storage_path FROM daa_files "
                                      "WHERE conversation_id = :c AND user_id = :u ORDER BY file_id DESC", {"c": conversation_id, "u": user_id})
    rows = [r for r in rows if int(r["user_id"]) == int(user_id) and (conversation_id is None or int(r["conversation_id"] or 0) == int(conversation_id))]
    if not m:
        want = os.path.basename(ref_s).lower()
        exact = [r for r in rows if str(r["file_name"]).lower() == want]
        rows = exact or [r for r in rows if re.sub(r"\.[a-z0-9]{1,5}$", "", str(r["file_name"]).lower()) == re.sub(r"\.[a-z0-9]{1,5}$", "", want)]
    if not rows:
        raise FileError(f"No file {ref_s!r} was produced in this conversation; list_files shows the ids and names")
    r = rows[0]
    man = _manifest.manifest_of_path(str(r["storage_path"]), str(r["kind"]))
    return {"file_id": int(r["file_id"]), "file_name": r["file_name"], "kind": r["kind"], "size_bytes": r.get("size_bytes"), "manifest": man,
            "summary": _manifest.summary(man)}


def _count_requested(charts: Any) -> int:
    if not charts:
        return 0
    if isinstance(charts, str):
        try:
            charts = json.loads(charts)
        except json.JSONDecodeError:
            return 0
    return 1 if isinstance(charts, dict) else (len(charts) if isinstance(charts, list) else 0)


def create_file(user_id: int, conversation_id: int, env: str, dbn: str, kind: str, file_name: str,
                content: Any, title: Optional[str] = None, charts: Any = None, theme: Any = None, libs: Any = None,
                chart_problems: Optional[List[str]] = None, charts_requested: Optional[int] = None, raw_content: Any = None) -> Dict[str, Any]:
    """Render and store one file. The returned info carries `manifest`: what the stored file really holds (read back from disk), with
    charts_requested / charts_written and `warnings` when the request and the file differ. `chart_problems` are charts the caller had to drop
    (a dataset that does not exist); `raw_content` is the content as the model wrote it, before dataset references were resolved."""
    kind = (kind or "").lower().strip(".")
    kind = {"htm": "html", "doc": "docx", "word": "docx", "markdown": "md", "text": "txt", "excel": "xlsx"}.get(kind, kind)
    if kind not in KINDS:
        raise FileError(f"kind must be one of {', '.join(KINDS)}")
    data = render(kind, content, title, charts, env, dbn, user_id, conversation_id, theme, libs)
    info = store_file(user_id, conversation_id, env, dbn, kind, file_name, data)
    if isinstance(info.get("manifest"), dict):
        from . import manifest as _manifest
        asked = charts_requested if charts_requested is not None else _count_requested(charts)
        info["manifest"] = _manifest.with_request(info["manifest"], kind, raw_content if raw_content is not None else content, asked, chart_problems)
    return info


def create_image(user_id: int, conversation_id: int, env: str, dbn: str, spec: Any, fmt: str, file_name: str,
                 width: int = 1200, height: int = 650) -> Dict[str, Any]:
    """Standalone chart image: png (default), jpeg or svg. Uses the ECharts look when Chromium is available."""
    from .render import common as rcommon
    fmt = (fmt or "png").lower().strip(".")
    fmt = "jpeg" if fmt == "jpg" else fmt
    if fmt not in IMAGE_KINDS:
        raise FileError("format must be png, jpeg or svg")
    s = validate_chart(spec)
    width = max(320, min(int(width or 1200), 3000)); height = max(240, min(int(height or 650), 2000))
    if fmt == "svg":
        data = rcommon.chart_svg(s, width, height)
    elif fmt == "jpeg":
        data = rcommon.chart_jpeg(s, width, height)
    else:
        data = rcommon.chart_png(s, width, height)
    name = file_name or (s.get("title") or "chart")
    return store_file(user_id, conversation_id, env, dbn, fmt, name, data)


def get_file(file_id: int, user_id: int) -> Optional[Dict[str, Any]]:
    with db.app_conn() as conn:
        row = db.fetch_one(conn, "SELECT file_id, user_id, conversation_id, message_id, file_name, kind, size_bytes, storage_path "
                                 "FROM daa_files WHERE file_id = :f", {"f": file_id})
    if not row or int(row["user_id"]) != user_id:
        return None
    return row


def attach_to_message(file_ids: List[int], message_id: int) -> None:
    if not file_ids:
        return
    with db.app_conn() as conn:
        for f in file_ids:
            db.execute(conn, "UPDATE daa_files SET message_id = :m WHERE file_id = :f", {"m": message_id, "f": f})


# --------------------------------------------------------------------------- #
# Charts
# --------------------------------------------------------------------------- #

STYLE_KEYS = ("dark", "minimal", "pastel", "vivid", "monochrome", "no_gridlines", "no_legend", "labels", "smooth", "gradient", "percent",
              "large_fonts", "sorted", "horizontal", "stacked", "thin_lines", "thick_lines", "no_markers", "corporate", "colorblind",
              "transparent", "square", "wide")
STYLE_ALIASES = {"dark_mode": "dark", "dark_theme": "dark", "night": "dark", "clean": "minimal", "simple": "minimal", "soft": "pastel", "muted": "pastel",
                 "bright": "vivid", "bold": "vivid", "high_contrast": "vivid", "mono": "monochrome", "greyscale": "monochrome", "grayscale": "monochrome",
                 "no_grid": "no_gridlines", "nogrid": "no_gridlines", "gridless": "no_gridlines", "no_grid_lines": "no_gridlines", "without_gridlines": "no_gridlines",
                 "no_gridline": "no_gridlines", "without_grid_lines": "no_gridlines", "hide_legend": "no_legend", "data_labels": "labels",
                 "show_values": "labels", "values": "labels", "annotate": "labels", "curved": "smooth", "percentage": "percent", "share": "percent",
                 "big_fonts": "large_fonts", "slide": "large_fonts", "presentation": "large_fonts", "sort": "sorted", "ranked": "sorted",
                 "thin": "thin_lines", "thick": "thick_lines", "no_dots": "no_markers", "no_points": "no_markers", "brand": "corporate",
                 "cvd": "colorblind", "accessible": "colorblind", "color_blind": "colorblind", "colour_blind": "colorblind"}


def chart_style(value: Any) -> List[str]:
    """Normalise a style request ("dark, no gridlines", ["minimal", "labels"]) to the known style keys."""
    if not value:
        return []
    items = value if isinstance(value, list) else re.split(r"[,;/|]+", str(value))
    out: List[str] = []
    for it in items:
        k = re.sub(r"[\s-]+", "_", str(it).strip().lower())
        k = STYLE_ALIASES.get(k, k)
        if k in STYLE_KEYS and k not in out:
            out.append(k)
    return out[:8]


OPTIONS_MAX_CHARS = 60_000


def _normalise_aliases(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Accept the shapes people naturally write and map them to the canonical spec (never guess data)."""
    sp = dict(spec)
    t = str(sp.get("type") or "bar").lower().replace(" ", "_").replace("-", "_")
    aliases = {"column": "bar", "columns": "bar", "vertical_bar": "bar", "barh": "horizontal_bar", "hbar": "horizontal_bar", "stacked": "stacked_bar",
               "stackedbar": "stacked_bar", "lines": "line", "linechart": "line", "areachart": "area", "donut": "doughnut", "ring": "doughnut",
               "piechart": "pie", "box": "boxplot", "box_plot": "boxplot", "hist": "histogram", "heat_map": "heatmap", "tree_map": "treemap",
               "sun_burst": "sunburst", "candle": "candlestick", "ohlc": "candlestick", "combo": "mixed", "bar_line": "mixed", "echarts": "custom", "option": "custom"}
    sp["type"] = aliases.get(t, t)
    if "x_labels" in sp and "labels" not in sp:
        sp["labels"] = sp.pop("x_labels")
    if "categories" in sp and "labels" not in sp:
        sp["labels"] = sp.pop("categories")
    if sp["type"] == "heatmap":
        for alt in ("rows", "y", "y_categories", "row_labels"):
            if alt in sp and "y_labels" not in sp and isinstance(sp[alt], list) and all(isinstance(r, (str, int, float)) for r in sp[alt]):
                sp["y_labels"] = [str(v) for v in sp.pop(alt)]
        for alt in ("columns", "x", "x_categories", "column_labels"):
            if alt in sp and "labels" not in sp and isinstance(sp[alt], list) and all(isinstance(r, (str, int, float)) for r in sp[alt]):
                sp["labels"] = [str(v) for v in sp.pop(alt)]
        for alt in ("matrix", "z", "grid", "cells"):
            if alt in sp and "series" not in sp and isinstance(sp[alt], list) and sp[alt] and isinstance(sp[alt][0], (list, tuple)):
                sp["series"] = [{"name": sp.get("value_name") or "value", "values": sp.pop(alt)}]
        if "values" in sp and "series" not in sp and isinstance(sp["values"], list) and sp["values"] and isinstance(sp["values"][0], list):
            sp["series"] = [{"name": "value", "values": sp.pop("values")}]
        # inline triples: "data": [[y, x, value], ...] or [{"x", "y", "value"}] -> pivot
        d = sp.get("data")
        if "series" not in sp and isinstance(d, list) and d and (isinstance(d[0], (list, tuple)) and len(d[0]) == 3 or isinstance(d[0], dict) and "value" in d[0]):
            trip = [(str(t.get("y")), str(t.get("x")), t.get("value")) if isinstance(t, dict) else (str(t[0]), str(t[1]), t[2]) for t in d]
            ys = sp.get("y_labels") or list(dict.fromkeys(y for y, _, _ in trip))
            xs = sp.get("labels") or list(dict.fromkeys(x for _, x, _ in trip))
            cell = {(y, x): v for y, x, v in trip}
            sp["y_labels"], sp["labels"] = [str(y) for y in ys], [str(x) for x in xs]
            sp["series"] = [{"name": sp.get("value_name") or "value", "values": [[cell.get((y, x)) for x in sp["labels"]] for y in sp["y_labels"]]}]
            sp.pop("data", None)
        # one series per row ({"name": row label, "values": [...]}) -> matrix
        ser = sp.get("series")
        if isinstance(ser, list) and len(ser) >= 1 and all(isinstance(x, dict) for x in ser) and "y_labels" not in sp \
                and all(isinstance(x.get("values", x.get("data")), list) and x.get("values", x.get("data")) and not isinstance(x.get("values", x.get("data"))[0], (list, tuple)) for x in ser):
            sp["y_labels"] = [str(x.get("name") or x.get("label") or f"row {i + 1}") for i, x in enumerate(ser)]
            sp["series"] = [{"name": "value", "values": [list(x.get("values", x.get("data"))) for x in ser]}]
    ser = sp.get("series")
    if isinstance(ser, dict):                                   # {"Video": [..], "Data": [..]}
        sp["series"] = [{"name": str(k), "values": v} for k, v in ser.items()]
    elif isinstance(ser, list) and ser and all(isinstance(v, (int, float)) or v is None for v in ser):
        sp["series"] = [{"name": sp.get("y_label") or "value", "values": ser}]      # a bare list of numbers
    elif isinstance(ser, list) and ser and all(isinstance(v, dict) and "values" not in v and "value" in v for v in ser):
        sp["labels"] = sp.get("labels") or [str(v.get("label") or v.get("name") or v.get("x")) for v in ser]
        sp["series"] = [{"name": sp.get("y_label") or "value", "values": [v.get("value") for v in ser]}]
    if "values" in sp and "series" not in sp and isinstance(sp["values"], list) and sp["type"] not in ("heatmap",):
        sp["series"] = [{"name": sp.get("y_label") or "value", "values": sp.pop("values")}]
    if "data" in sp and "series" not in sp and sp["type"] not in ("treemap", "sunburst", "custom"):
        d = sp["data"]
        if isinstance(d, list) and d and isinstance(d[0], dict) and ("value" in d[0] or "y" in d[0]):
            sp["labels"] = sp.get("labels") or [str(x.get("label") or x.get("name") or x.get("x")) for x in d]
            sp["series"] = [{"name": sp.get("y_label") or "value", "values": [x.get("value", x.get("y")) for x in d]}]
        elif isinstance(d, list) and d and isinstance(d[0], (list, tuple)) and len(d[0]) == 2 and sp["type"] != "scatter":
            sp["labels"] = sp.get("labels") or [str(x[0]) for x in d]
            sp["series"] = [{"name": sp.get("y_label") or "value", "values": [x[1] for x in d]}]
        elif isinstance(d, dict):
            sp["labels"] = sp.get("labels") or list(map(str, d.keys()))
            sp["series"] = [{"name": sp.get("y_label") or "value", "values": list(d.values())}]
    # per-series aliases: {"name"|"label"|"title", "values"|"data"|"y"|"points"}
    ser = sp.get("series")
    if isinstance(ser, list):
        fixed = []
        for s_ in ser:
            if isinstance(s_, dict):
                s_ = dict(s_)
                if "values" not in s_:
                    for alt in ("data", "y", "points", "value"):
                        if alt in s_ and isinstance(s_[alt], list):
                            s_["values"] = s_.pop(alt); break
                if "name" not in s_:
                    for alt in ("label", "title", "series", "key"):
                        if alt in s_ and isinstance(s_[alt], (str, int, float)):
                            s_["name"] = str(s_.pop(alt)); break
            fixed.append(s_)
        sp["series"] = fixed
    # series with [label, value] pairs and no labels
    ser = sp.get("series")
    if isinstance(ser, list) and ser and isinstance(ser[0], dict) and not sp.get("labels") and sp["type"] not in ("scatter", "histogram", "boxplot", "candlestick", "heatmap"):
        vals = ser[0].get("values")
        if isinstance(vals, list) and vals and isinstance(vals[0], (list, tuple)) and len(vals[0]) == 2:
            sp["labels"] = [str(v[0]) for v in vals]
            sp["series"] = [{**s_, "values": [v[1] if isinstance(v, (list, tuple)) else v for v in s_.get("values", [])]} for s_ in ser]
    return sp


def _json_size_ok(obj: Any, limit: int) -> bool:
    try:
        return len(json.dumps(obj)) <= limit
    except (TypeError, ValueError):
        return False


def _validate_custom(spec: Dict[str, Any]) -> Dict[str, Any]:
    """type=custom: a full Apache ECharts option written by the model (JSON only; formatter strings allowed)."""
    opt = spec.get("option")
    if isinstance(opt, str):
        try:
            opt = json.loads(opt)
        except json.JSONDecodeError as exc:
            raise FileError(f"custom chart option is not valid JSON: {exc}")
    if not isinstance(opt, dict) or not opt.get("series"):
        raise FileError('custom chart needs "option": a full ECharts option object with at least "series"')
    if not _json_size_ok(opt, OPTIONS_MAX_CHARS * 4):
        raise FileError(f"custom chart option is too large (max {OPTIONS_MAX_CHARS * 4} characters)")
    out: Dict[str, Any] = {"type": "custom", "title": str(spec.get("title") or (opt.get("title") or {}).get("text", "") if isinstance(opt.get("title"), dict) else spec.get("title") or "")[:120],
                           "option": opt, "note": str(spec.get("note") or "")[:300], "labels": None, "series": []}
    if spec.get("style"):
        out["style"] = chart_style(spec.get("style"))
    return out


def _validate_options(spec: Dict[str, Any], out: Dict[str, Any]) -> None:
    """Presentation controls that go beyond the style words: an ECharts option overlay (deep-merged last),
    per-series styling, legend/axis/title/font settings."""
    opts = spec.get("options") or spec.get("echarts")
    if isinstance(opts, str):
        try:
            opts = json.loads(opts)
        except json.JSONDecodeError as exc:
            raise FileError(f"options is not valid JSON: {exc}")
    if isinstance(opts, dict) and opts:
        if not _json_size_ok(opts, OPTIONS_MAX_CHARS):
            raise FileError(f"options overlay is too large (max {OPTIONS_MAX_CHARS} characters)")
        out["options"] = opts
    ss = spec.get("series_style")
    if isinstance(ss, dict):
        ss = [{"name": k, **(v if isinstance(v, dict) else {})} for k, v in ss.items()]
    if isinstance(ss, list):
        clean = []
        for item in ss[:24]:
            if not isinstance(item, dict):
                continue
            e: Dict[str, Any] = {}
            if item.get("name") is not None:
                e["name"] = str(item["name"])[:80]
            if "index" in item:
                e["index"] = int(item["index"])
            for k in ("color", "line_type", "width", "marker", "area", "opacity", "bar_width", "label", "smooth", "dashed", "type", "y_axis"):
                if k in item:
                    e[k] = item[k]
            if e:
                clean.append(e)
        if clean:
            out["series_style"] = clean
    for key in ("legend", "title_style", "x_axis", "y_axis", "font", "background"):
        v = spec.get(key)
        if isinstance(v, dict) and v and _json_size_ok(v, 4000):
            out[key] = v
        elif isinstance(v, str) and v and key in ("legend", "background"):
            out[key] = {"position": v} if key == "legend" else {"color": v}
    img = spec.get("image") or spec.get("logo")
    if isinstance(img, dict) and (img.get("source") or img.get("file_id") or img.get("doc_id") or img.get("data_url")):
        out["image"] = {"source": img.get("source") or (f"file:{img['file_id']}" if img.get("file_id") else f"doc:{img['doc_id']}" if img.get("doc_id") else ""),
                        "position": str(img.get("position") or "top-right")[:16], "width": max(16, min(int(img.get("width") or 90), 600)),
                        "opacity": max(0.05, min(float(img.get("opacity") or 1.0), 1.0)), "margin": max(0, min(int(img.get("margin") or 8), 200))}
        if img.get("data_url"):
            out["image"]["data_url"] = str(img["data_url"])[:4_000_000]


def _chart_aliases(spec: Any) -> Any:
    """The shapes a model plausibly sends for the same chart: kind for type, x / categories / xAxis for labels, `data` for a series' values (the app's own chart shape
    is {x, series: [{data}]}). Only fills what is missing; a spec that already uses labels / values is returned untouched."""
    if not isinstance(spec, dict):
        return spec
    sp = dict(spec)
    if not sp.get("type") and sp.get("kind"):
        sp["type"] = sp["kind"]
    if not sp.get("labels"):
        for k in ("x", "categories", "x_values", "xAxis"):
            v = sp.get(k)
            if isinstance(v, dict) and isinstance(v.get("data"), list):
                v = v["data"]
            if isinstance(v, list) and v and not isinstance(v[0], dict):
                sp["labels"] = v
                break
    if isinstance(sp.get("series"), list):
        ser = []
        for it in sp["series"]:
            if isinstance(it, dict) and "values" not in it and isinstance(it.get("data"), list):
                it = {**{k: v for k, v in it.items() if k != "data"}, "values": it["data"]}
            ser.append(it)
        sp["series"] = ser
    return sp


def chart_has_data(spec: Any) -> bool:
    """False when a validated chart holds nothing a reader could see: no points, or only empty values. A full ECharts option ('custom') is not judged."""
    if not isinstance(spec, dict):
        return False
    if str(spec.get("type")) == "custom" or spec.get("option"):
        return True
    if spec.get("data") or spec.get("links"):
        return True
    if str(spec.get("type")) == "gauge":
        return spec.get("value") is not None

    def seen(v: Any) -> bool:
        if isinstance(v, dict):
            return any(seen(x) for x in v.values())
        if isinstance(v, (list, tuple)):
            return any(seen(x) for x in v)
        return v is not None and v != ""
    return any(seen(s_.get("values")) for s_ in (spec.get("series") or []) if isinstance(s_, dict))


def validate_chart(spec: Any) -> Dict[str, Any]:
    """Normalise a chart spec from Claude (see _validate_chart_inner); presentation options are attached last."""
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except json.JSONDecodeError as exc:
            raise FileError(f"spec is not valid JSON: {exc}")
    spec = _chart_aliases(spec)
    out = _validate_chart_inner(spec)
    if isinstance(spec, dict) and out.get("type") != "custom":
        _validate_options(spec, out)
        for k in ("axis_norm", "auto_rows"):                      # a spec that was normalised before is not second-guessed
            if spec.get(k):
                out[k] = spec[k]
        if spec.get("unit") and "unit" not in out:
            out["unit"] = str(spec["unit"])[:12]
        if spec.get("subtitle") and "subtitle" not in out:
            out["subtitle"] = str(spec["subtitle"])[:200]
        from .render import normalise as _norm
        _norm.chart(out)                                          # clean text, axis titles on the right axis, percent / count format
    try:                                                          # v7 presentation engine: the room this chart needs
        from . import presentation
        if isinstance(spec, dict) and spec.get("height"):
            out["height"] = int(spec["height"])
        out["layout"] = presentation.chart_layout(out)
    except Exception as exc:  # noqa: BLE001
        log.info("chart layout skipped: %s", exc)
    return out


def _validate_chart_inner(spec: Any) -> Dict[str, Any]:
    """Normalise a chart spec from Claude. Raises FileError with a message Claude can act on.

    Series charts: {"type", "title", "labels": [...], "series": [{"name", "values": [...]}]}
      scatter: values are [x, y] pairs, no labels.   mixed: each series has "type": bar|line.
      candlestick: labels = dates, one series with values [[open, close, low, high], ...].
      boxplot: labels = groups, one series with values = list of raw-number lists (one per group).
      histogram: one series with raw numbers, optional "bins" (default 20); no labels.
    heatmap: {"labels": x categories, "y_labels": y categories, "series": [{"values": matrix rows (one per y)}]}
    treemap / sunburst: {"data": [{"name", "value", "children": [...]}]}
    sankey: {"nodes": ["a", "b"], "links": [{"source": "a", "target": "b", "value": 3}]}
    gauge: {"value": 72, "min": 0, "max": 100, "unit": "%"}
    """
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except json.JSONDecodeError as exc:
            raise FileError(f"spec is not valid JSON: {exc}")
    if not isinstance(spec, dict):
        raise FileError("spec must be a JSON object")
    spec = _normalise_aliases(spec)
    ctype = str(spec.get("type", "bar")).lower()
    if ctype == "custom":
        return _validate_custom(spec)
    if ctype not in CHART_TYPES:
        raise FileError(f"type must be one of {', '.join(CHART_TYPES)} or custom (a full ECharts option)")
    out: Dict[str, Any] = {"type": ctype, "title": str(spec.get("title") or "")[:200],
                           "x_label": str(spec.get("x_label") or "")[:60], "y_label": str(spec.get("y_label") or "")[:60],
                           "labels": None, "series": [], "stacked": bool(spec.get("stacked")) or ctype == "stacked_bar",
                           "horizontal": bool(spec.get("horizontal")) or ctype == "horizontal_bar",
                           "number_format": str(spec.get("number_format") or "")[:20], "note": str(spec.get("note") or "")[:300]}
    colors = chart_colors(spec.get("colors"), spec.get("palette"), spec.get("shades"))
    if colors:
        out["colors"] = colors
    style = chart_style(spec.get("style"))
    if style:
        out["style"] = style
        if "horizontal" in style and ctype in ("bar", "stacked_bar"):
            out["horizontal"] = True
        if "stacked" in style and ctype in ("bar", "horizontal_bar"):
            out["stacked"] = True
    labels = spec.get("labels")

    if ctype == "gauge":
        value = _num(spec.get("value", spec.get("series", [{}])[0].get("values", [None])[0] if spec.get("series") else None))
        out.update({"value": value, "min": _num(spec.get("min", 0)), "max": _num(spec.get("max", 100)),
                    "unit": str(spec.get("unit") or "")[:12], "series": [{"name": out["title"] or "value", "values": [value]}]})
        return out

    if ctype in ("treemap", "sunburst"):
        data = spec.get("data")
        if not isinstance(data, list) or not data:
            raise FileError('treemap/sunburst need "data": [{"name", "value", "children": [...]}]')
        out["data"] = _clean_tree(data, depth=0)
        return out

    if ctype == "sankey":
        nodes = spec.get("nodes"); links = spec.get("links")
        if not isinstance(links, list) or not links:
            raise FileError('sankey needs "links": [{"source", "target", "value"}] (and optionally "nodes")')
        clean_links = []
        names: List[str] = []
        for l in links[:500]:
            if not isinstance(l, dict) or "source" not in l or "target" not in l:
                raise FileError("each sankey link needs source, target, value")
            src, tgt = str(l["source"])[:60], str(l["target"])[:60]
            if src == tgt:
                continue
            clean_links.append({"source": src, "target": tgt, "value": _num(l.get("value", 1))})
            for n in (src, tgt):
                if n not in names:
                    names.append(n)
        if isinstance(nodes, list):
            for n in nodes:
                nm = str(n if not isinstance(n, dict) else n.get("name", ""))[:60]
                if nm and nm not in names:
                    names.append(nm)
        out.update({"nodes": names[:200], "links": clean_links})
        return out

    if ctype == "heatmap":
        ylabels = spec.get("y_labels")
        series = spec.get("series")
        if not isinstance(labels, list) or not labels or not isinstance(ylabels, list) or not ylabels:
            raise FileError('heatmap needs "labels" (x categories) and "y_labels" (y categories) plus "series": [{"values": matrix rows, one per y label}]. '
                            'From a dataset: {"type": "heatmap", "dataset": name, "x": col, "y": col, "value": col} pivots it for you.')
        if not isinstance(series, list) or not series or not isinstance(series[0].get("values"), list):
            raise FileError('heatmap needs "series": [{"values": matrix}] with one row per y label (or "dataset" + x/y/value)')
        matrix = series[0]["values"]
        if len(matrix) != len(ylabels):
            raise FileError(f"heatmap matrix has {len(matrix)} rows but {len(ylabels)} y_labels")
        rows = []
        for r in matrix:
            if not isinstance(r, list) or len(r) != len(labels):
                raise FileError(f"each heatmap row needs {len(labels)} values (one per label)")
            rows.append([None if v is None else _num(v) for v in r])
        out.update({"labels": [str(x)[:60] for x in labels[:400]], "y_labels": [str(y)[:60] for y in ylabels[:400]],
                    "series": [{"name": str(series[0].get("name") or "value")[:80], "values": rows}]})
        return out

    series = spec.get("series")
    if not isinstance(series, list) or not series:
        raise FileError('series must be a non-empty list of {"name", "values"}')
    if len(series) > MAX_SERIES:
        raise FileError(f"at most {MAX_SERIES} series")
    out_series = []
    for s_ in series:
        if not isinstance(s_, dict) or not isinstance(s_.get("values"), list):
            raise FileError('each series needs "values" (a list)')
        vals = s_["values"][:MAX_POINTS] if ctype not in ("histogram", "boxplot") else s_["values"][:50_000]
        if ctype == "scatter":
            pts = []
            for v in vals:
                if isinstance(v, dict) and "x" in v and "y" in v:
                    pts.append({"x": _num(v["x"]), "y": _num(v["y"])})
                elif isinstance(v, (list, tuple)) and len(v) >= 2:
                    pts.append({"x": _num(v[0]), "y": _num(v[1])})
                else:
                    raise FileError("scatter values must be [x, y] pairs")
            vals = pts
        elif ctype == "candlestick":
            pts = []
            for v in vals:
                if not isinstance(v, (list, tuple)) or len(v) < 4:
                    raise FileError("candlestick values must be [open, close, low, high] lists")
                pts.append([_num(v[0]), _num(v[1]), _num(v[2]), _num(v[3])])
            vals = pts
        elif ctype == "boxplot":
            groups = []
            for g in vals:
                if not isinstance(g, list):
                    raise FileError("boxplot values must be a list of number lists, one per label")
                groups.append([_num(x) for x in g if x is not None][:20_000])
            vals = groups
        elif ctype == "histogram":
            nums = [_num(x) for x in vals if x is not None]
            vals = nums
        else:
            vals = [None if v is None else _num(v) for v in vals]
        entry = {"name": str(s_.get("name") or f"Series {len(out_series) + 1}")[:80], "values": vals}
        if ctype == "mixed":
            entry["type"] = "line" if str(s_.get("type", "bar")).lower() == "line" else "bar"
        out_series.append(entry)
    if ctype == "histogram":
        bins = max(3, min(int(spec.get("bins") or 20), 200))
        out["bins"] = bins
        out["series"] = out_series
        out["labels"], out["series"] = _histogram(out_series, bins)
        return out
    if ctype not in ("scatter",):
        if not isinstance(labels, list) or not labels:
            raise FileError('labels (the x-axis categories) are required for this chart type')
        labels = [str(x)[:60] for x in labels[:MAX_POINTS]]
        if ctype == "boxplot" and len(out_series[0]["values"]) != len(labels):
            raise FileError("boxplot needs one list of values per label")
    else:
        labels = None
    out["labels"] = labels
    out["series"] = out_series
    # annotations for line/bar/area charts: an expected band and point marks (anomalies, change points)
    if labels and ctype in ("line", "area", "bar", "mixed"):
        band = spec.get("band")
        if isinstance(band, dict) and isinstance(band.get("lower"), list) and isinstance(band.get("upper"), list):
            lo = [None if v is None else _num(v) for v in band["lower"][:len(labels)]]
            hi = [None if v is None else _num(v) for v in band["upper"][:len(labels)]]
            if len(lo) == len(labels) and len(hi) == len(labels):
                out["band"] = {"lower": lo, "upper": hi, "name": str(band.get("name") or "expected range")[:40]}
                if isinstance(band.get("expected"), list) and len(band["expected"]) == len(labels):
                    out["band"]["expected"] = [None if v is None else _num(v) for v in band["expected"]]
        marks = spec.get("marks")
        if isinstance(marks, list) and marks:
            clean_marks = []
            for m in marks[:40]:
                if not isinstance(m, dict):
                    continue
                x = str(m.get("x") if m.get("x") is not None else m.get("label", ""))[:60]
                if x not in labels:
                    continue
                kind = str(m.get("kind") or "anomaly").lower()
                clean_marks.append({"x": x, "text": str(m.get("text") or "")[:60], "kind": kind if kind in ("anomaly", "change", "note") else "note",
                                    "series": int(m.get("series") or 0)})
            if clean_marks:
                out["marks"] = clean_marks
    return out


# ---- colour requests ("shades of purple", explicit hex lists) --------------------------------------------
HUES = {"purple": 272, "violet": 278, "blue": 212, "navy": 215, "green": 150, "orange": 28, "red": 4, "teal": 180, "pink": 340,
        "magenta": 320, "yellow": 48, "gold": 42, "grey": 212, "gray": 212, "black": 212}


def _hsl_hex(h: float, s_: float, l: float) -> str:
    import colorsys
    r, g, b = colorsys.hls_to_rgb((h % 360) / 360.0, l, s_)
    return "#%02X%02X%02X" % (round(r * 255), round(g * 255), round(b * 255))


def shades(name: str, n: int) -> List[str]:
    """n shades of one hue, light to dark, evenly spaced in lightness (grey/black are desaturated)."""
    key = (name or "").lower().strip()
    if key == "spectrum":
        return PALETTE[:max(1, n)]
    hue = HUES.get(key, 272)
    sat = 0.08 if key in ("grey", "gray", "black") else (0.62 if key in ("purple", "violet", "blue", "navy") else 0.7)
    n = max(1, min(n, 24))
    if n == 1:
        return [_hsl_hex(hue, sat, 0.42)]
    lo, hi = 0.30, 0.74
    return [_hsl_hex(hue, sat, hi - (hi - lo) * i / (n - 1)) for i in range(n)]


def chart_colors(colors: Any, palette: Any, shade_count: Any = None) -> Optional[List[str]]:
    """Explicit hex colours win; otherwise a named palette ("purple", "shades of blue", "spectrum") makes a ramp."""
    out: List[str] = []
    if isinstance(colors, str):
        colors = [c.strip() for c in re.split(r"[,\s]+", colors) if c.strip()]
    if isinstance(colors, list):
        for c in colors[:24]:
            c = str(c).strip()
            if re.fullmatch(r"#?[0-9a-fA-F]{6}", c):
                out.append("#" + c.lstrip("#").upper())
            elif c.lower() in HUES or c.lower() == "spectrum":
                out.extend(shades(c, 1))
    if out:
        return out
    if palette:
        name = re.sub(r"\b(shades?|tones?|tints?|of|monochrome|gradient)\b", " ", str(palette).lower()).strip()
        if name in HUES or name == "spectrum":
            n = int(shade_count) if str(shade_count or "").isdigit() else 8
            return shades(name, n)
        raise FileError(f"palette must be one of {', '.join(sorted(HUES))}, spectrum, or give colors as hex values")
    return None


def _clean_tree(nodes: Any, depth: int) -> List[Dict[str, Any]]:
    if depth > 6:
        return []
    out = []
    for n in nodes[:300]:
        if not isinstance(n, dict) or "name" not in n:
            raise FileError('each tree node needs "name" and "value" (children optional)')
        item: Dict[str, Any] = {"name": str(n["name"])[:60]}
        if n.get("children"):
            item["children"] = _clean_tree(n["children"], depth + 1)
            item["value"] = _num(n["value"]) if n.get("value") is not None else sum(c.get("value", 0) for c in item["children"])
        else:
            item["value"] = _num(n.get("value", 0))
        out.append(item)
    return out


def _histogram(series: List[Dict[str, Any]], bins: int):
    """Bin raw values server-side so every renderer draws the same bars."""
    allv = [v for s_ in series for v in s_["values"]]
    if not allv:
        raise FileError("histogram needs at least one number")
    lo, hi = min(allv), max(allv)
    if hi == lo:
        hi = lo + 1
    width = (hi - lo) / bins
    def edge(x: float) -> str:        # short bin edges: integers when the bin width allows, else 3 significant digits
        return f"{int(round(x)):,}" if width >= 2 else f"{x:.3g}"
    labels = [f"{edge(lo + i * width)}–{edge(lo + (i + 1) * width)}" for i in range(bins)]
    out = []
    for s_ in series:
        counts = [0] * bins
        for v in s_["values"]:
            idx = min(int((v - lo) / width), bins - 1)
            counts[idx] += 1
        out.append({"name": s_["name"], "values": counts})
    return labels, out


def _num(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        raise FileError(f"value {v!r} is not a number")
