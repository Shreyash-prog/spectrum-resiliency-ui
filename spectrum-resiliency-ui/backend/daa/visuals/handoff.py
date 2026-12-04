"""
The communicator for visuals: from the planned visual to what the frontend draws.

  * theme: colours from palette_from images (accent + series colours), dark flag, style words
  * native: dataset -> labels/series through datasets.chart_data, validate_chart, image overlays resolved
  * scripted: dataset rows -> the template's data contract (category_value / time_value / ranges / pairs /
    distribution / multi / bullet): column checks, numeric coercion, aggregation (sum/avg/count) over duplicates,
    sorting and caps, with every adjustment reported as an issue
  * custom: the dataset as {columns, rows} (capped) for window.__DAA_DATA__, libs checked
  * QA after rendering (Chromium when available): page errors / console errors, something drawn (svg or canvas
    with a size), reported back so Claude fixes the script instead of showing a blank frame
"""
from __future__ import annotations

import re
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

from .. import datasets, filegen
from . import spec as vspec
from .planner import TEMPLATES

MAX_ROWS = 5000
MAX_POINTS = {"category_value": 400, "time_value": 4000, "ranges": 300, "pairs": 1500, "distribution": 20000, "multi": 4000, "bullet": 40}


def _issue(issues: List[Dict[str, str]], level: str, text: str, fix: str = "") -> None:
    issues.append({"level": level, "where": "data", "text": text, "fix": fix})


def _num(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _theme(user_id: int, conversation_id: int, th: Dict[str, Any], issues: List[Dict[str, str]]) -> Dict[str, Any]:
    out = {"accent": th.get("accent") or "#0076BC", "colors": list(th.get("colors") or []), "dark": bool(th.get("dark")), "font": th.get("font") or "", "style": list(th.get("style") or []), "palette": th.get("palette") or ""}
    pals = []
    for src in th.get("palette_from") or []:
        try:
            from .. import images
            data, ext = images.load_source(user_id, conversation_id, src)
            pal = images.palette(data, ext)
            if pal["colors"]:
                pals.append(pal)
            else:
                issues.append({"level": "warning", "where": "theme", "text": f"{src}: only greys/white, no colours taken", "fix": "use another image or set colors directly"})
        except Exception as exc:  # noqa: BLE001
            issues.append({"level": "warning", "where": "theme", "text": f"palette image {src}: {str(exc)[:100]}", "fix": "check list_files / list_documents"})
    if pals:
        from .. import images
        merged = images.merge_palettes(pals)
        out["colors"] = merged["colors"]
        if not th.get("accent_explicit"):
            out["accent"] = merged["accent"]
        out["brand"] = merged
    if not out["colors"]:
        out["colors"] = filegen.chart_colors(None, out["palette"] or ("spectrum" if not out["dark"] else "spectrum"), 8) or ["#0076BC", "#E8730C", "#2E9E5B", "#8A94A6", "#30B0C7", "#E6A100", "#D94444", "#5B6B82"]
    if "colorblind" in out["style"]:
        out["colors"] = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#F0E442", "#000000"]
    elif "monochrome" in out["style"]:
        out["colors"] = filegen.shades("blue", 8)
    return out


def prepare(user_id: int, conversation_id: int, v: Dict[str, Any]) -> Dict[str, Any]:
    issues: List[Dict[str, str]] = []
    man: Dict[str, Any] = {"route": v["route"], "title": v.get("title", ""), "subtitle": v.get("subtitle", ""), "note": v.get("note", ""), "size": v.get("size") or {"height": 480},
                           "theme": _theme(user_id, conversation_id, v.get("theme") or {}, issues), "stats": {}}
    try:
        if v["route"] == "native":
            spec = dict(v["spec"])
            if spec.get("dataset"):
                spec = datasets.chart_data(user_id, conversation_id, spec)
            spec = filegen.validate_chart(spec)
            filegen.resolve_chart_images(user_id, conversation_id, [spec])
            if man["theme"].get("brand") and not v["spec"].get("colors"):
                spec["colors"] = man["theme"]["colors"][:12]
            if man["theme"]["dark"] and "dark" not in (spec.get("style") or []):
                spec["style"] = sorted(set((spec.get("style") or []) + ["dark"]))
            man["chart"] = spec
            man["stats"] = {"series": len(spec.get("series") or []), "points": sum(len(s.get("values") or []) for s in (spec.get("series") or []))}
        elif v["route"] == "scripted":
            tpl = TEMPLATES[v["template"]]
            rows = _rows(user_id, conversation_id, v.get("data") or {}, issues)
            data = _shape(tpl["shape"], rows, v.get("data") or {}, issues)
            man.update({"template": v["template"], "lib": tpl["lib"], "shape": tpl["shape"], "data": data, "options": {**tpl["options"], **(v.get("options") or {})}})
            man["stats"] = {"rows_in": len(rows["rows"]), "items": len(data) if isinstance(data, list) else 0}
            if isinstance(data, list) and not data:
                _issue(issues, "error", "no data points after preparation", "check x / y / series_by columns and the dataset rows")
        else:
            rows = _rows(user_id, conversation_id, v.get("data") or {}, issues, required=False)
            man.update({"html": v["html"], "libs": v.get("libs") or ["d3"], "data": {"columns": rows["columns"], "rows": rows["rows"][:MAX_ROWS]}})
            man["stats"] = {"rows": len(rows["rows"]), "html_chars": len(v["html"])}
            if re.search(r"<script[^>]+src=|https?://", v["html"], re.I):
                issues.append({"level": "warning", "where": "html", "text": "external script / URL references are stripped (the page runs offline and sandboxed)", "fix": "use libs=d3|echarts|mermaid and inline data"})
    except (datasets.DatasetError, filegen.FileError, vspec.VisualError, KeyError, ValueError) as exc:
        _issue(issues, "error", str(exc)[:300], "fix the spec / data with update_visual")
    man["issues"] = issues
    man["ok"] = not any(i["level"] == "error" for i in issues)
    return man


# --------------------------------------------------------------------------- #
# Rows and shapes
# --------------------------------------------------------------------------- #

def _rows(user_id: int, conversation_id: int, d: Dict[str, Any], issues: List[Dict[str, str]], required: bool = True) -> Dict[str, Any]:
    if d.get("rows"):
        rows = d["rows"]
        if rows and isinstance(rows[0], dict):
            cols = list(OrderedDict((k, None) for r in rows[:50] for k in r.keys()).keys())
            rows = [[r.get(c) for c in cols] for r in rows]
        else:
            cols = d.get("columns") or [f"c{i + 1}" for i in range(len(rows[0]) if rows else 0)]
        return {"columns": [str(c) for c in cols], "rows": rows[:MAX_ROWS]}
    if not d.get("dataset"):
        if required:
            raise vspec.VisualError("data needs a dataset or inline rows")
        return {"columns": [], "rows": []}
    meta = datasets.get_meta(user_id, conversation_id, d["dataset"])
    if not meta:
        raise datasets.DatasetError(f"No dataset named {d['dataset']!r} in this conversation")
    n = int(meta.get("row_count") or 0)
    if n > MAX_ROWS:
        _issue(issues, "warning", f"dataset {meta['name']} has {n:,} rows; the first {MAX_ROWS:,} are used", "aggregate with analyze to the grain the visual needs")
    cols, rows = datasets.columns_rows(user_id, conversation_id, meta["name"], max_rows=MAX_ROWS)
    return {"columns": cols, "rows": rows}


def _col(cols: List[str], name: str, what: str, required: bool = True) -> Optional[int]:
    if not name:
        if required:
            raise vspec.VisualError(f"data.{what} is required for this template")
        return None
    idx = {c.lower(): i for i, c in enumerate(cols)}
    i = idx.get(str(name).lower())
    if i is None:
        raise vspec.VisualError(f"column {name!r} ({what}) is not in the data; columns: {', '.join(cols)}")
    return i


def _agg(values: List[float], how: str) -> float:
    if not values:
        return 0.0
    if how == "avg":
        return sum(values) / len(values)
    if how == "count":
        return float(len(values))
    if how == "max":
        return max(values)
    if how == "min":
        return min(values)
    if how == "last":
        return values[-1]
    return sum(values)


def _shape(shape: str, table: Dict[str, Any], d: Dict[str, Any], issues: List[Dict[str, str]]) -> Any:
    cols, rows = table["columns"], table["rows"]
    agg = d.get("agg") or "sum"
    ys = d.get("y") or []
    if shape in ("category_value", "time_value", "multi"):
        xi = _col(cols, d.get("x"), "x")
        gi = _col(cols, d.get("series_by"), "series_by", required=(shape == "multi"))
        yi = _col(cols, ys[0], "y", required=False) if ys else None
        acc: "OrderedDict[tuple, List[float]]" = OrderedDict()
        bad = 0
        for r in rows:
            key = (str(r[xi]) if r[xi] is not None else "", str(r[gi]) if gi is not None and r[gi] is not None else "")
            val = _num(r[yi]) if yi is not None else 1.0
            if val is None:
                bad += 1; continue
            acc.setdefault(key, []).append(val)
        if bad:
            _issue(issues, "warning", f"{bad} rows had a non-numeric / empty {ys[0] if ys else 'value'} and were skipped")
        if yi is None:
            agg = "count"
        out = [{"category": k[0], "group": k[1], "value": _agg(vals, agg)} for k, vals in acc.items()]
        if shape == "multi":
            out = [{"facet": o["group"], "category": o["category"], "value": o["value"]} for o in out]
        if any(len(vals) > 1 for vals in acc.values()) and yi is not None:
            _issue(issues, "info", f"duplicate {d.get('x')} values were aggregated with {agg}")
        srt = (d.get("sort") or "").lower()
        if srt in ("value_desc", "desc"):
            out.sort(key=lambda o: -o["value"])
        elif srt in ("value_asc", "asc"):
            out.sort(key=lambda o: o["value"])
        limit = int(d.get("limit") or 0) or MAX_POINTS[shape]
        if len(out) > limit:
            _issue(issues, "warning", f"{len(out)} points capped to {limit}" + (" (largest first)" if shape == "category_value" else " (first in order)"), "set data.limit or aggregate")
            if shape == "category_value" and not srt:
                out.sort(key=lambda o: -o["value"])
            out = out[:limit]
        return out
    if shape == "ranges":
        xi = _col(cols, d.get("x"), "x")
        si = _col(cols, d.get("start") or (ys[0] if ys else ""), "start")
        ei = _col(cols, d.get("end") or (ys[1] if len(ys) > 1 else ""), "end")
        gi = _col(cols, d.get("series_by"), "series_by", required=False)
        out = []
        for r in rows[: MAX_POINTS["ranges"]]:
            out.append({"category": str(r[xi]), "start": r[si] if not isinstance(r[si], (int, float)) else float(r[si]), "end": r[ei] if not isinstance(r[ei], (int, float)) else float(r[ei]), "group": str(r[gi]) if gi is not None and r[gi] is not None else ""})
        if len(rows) > MAX_POINTS["ranges"]:
            _issue(issues, "warning", f"{len(rows)} rows capped to {MAX_POINTS['ranges']}")
        return out
    if shape == "pairs":
        si = _col(cols, d.get("source") or d.get("x"), "source")
        ti = _col(cols, d.get("target") or (ys[0] if ys else ""), "target")
        vi = _col(cols, d.get("value"), "value", required=False)
        acc2: "OrderedDict[tuple, List[float]]" = OrderedDict()
        for r in rows:
            k = (str(r[si]), str(r[ti]))
            val = _num(r[vi]) if vi is not None else 1.0
            if val is None:
                continue
            acc2.setdefault(k, []).append(val)
        out = [{"source": k[0], "target": k[1], "value": _agg(vals, "count" if vi is None else agg)} for k, vals in acc2.items()]
        if len(out) > MAX_POINTS["pairs"]:
            out.sort(key=lambda o: -o["value"])
            _issue(issues, "warning", f"{len(out)} links capped to {MAX_POINTS['pairs']} (largest first)")
            out = out[: MAX_POINTS["pairs"]]
        return out
    if shape == "distribution":
        yi = _col(cols, ys[0] if ys else d.get("value"), "y")
        gi = _col(cols, d.get("x") or d.get("series_by"), "x (group)", required=False)
        groups: "OrderedDict[str, List[float]]" = OrderedDict()
        bad = 0
        for r in rows:
            val = _num(r[yi])
            if val is None:
                bad += 1; continue
            groups.setdefault(str(r[gi]) if gi is not None and r[gi] is not None else "all", []).append(val)
        if bad:
            _issue(issues, "warning", f"{bad} non-numeric / empty values skipped")
        out = [{"group": g, "values": vals[: MAX_POINTS["distribution"]]} for g, vals in groups.items()]
        if len(out) > 40:
            _issue(issues, "warning", f"{len(out)} groups capped to 40 (largest first)")
            out.sort(key=lambda o: -len(o["values"])); out = out[:40]
        return out
    if shape == "bullet":
        xi = _col(cols, d.get("x"), "x")
        yi = _col(cols, ys[0] if ys else d.get("value"), "y (actual)")
        ti = _col(cols, d.get("target_value") or d.get("target"), "target_value", required=False)
        acc3: "OrderedDict[str, Dict[str, List[float]]]" = OrderedDict()
        for r in rows:
            val = _num(r[yi])
            if val is None:
                continue
            slot = acc3.setdefault(str(r[xi]), {"v": [], "t": []})
            slot["v"].append(val)
            if ti is not None and _num(r[ti]) is not None:
                slot["t"].append(_num(r[ti]))
        if any(len(sl["v"]) > 1 for sl in acc3.values()):
            _issue(issues, "info", f"several rows per {d.get('x')} were aggregated with {agg} (actual and target)")
        out = []
        for cat, sl in acc3.items():
            val = _agg(sl["v"], agg)
            tgt = _agg(sl["t"], agg) if sl["t"] else None
            out.append({"category": cat, "value": val, "target": tgt, "ranges": [tgt * 0.6, tgt * 0.9, max(tgt * 1.2, val * 1.05)] if tgt else [val * 0.5, val * 0.8, val * 1.2]})
        if len(out) > MAX_POINTS["bullet"]:
            _issue(issues, "warning", f"{len(out)} rows capped to {MAX_POINTS['bullet']} (largest first)")
            out.sort(key=lambda o: -o["value"]); out = out[: MAX_POINTS["bullet"]]
        if ti is None:
            _issue(issues, "info", "no target column: bands are derived from the actual values; set data.target_value for real targets")
        return out
    raise vspec.VisualError(f"unknown shape {shape}")


# --------------------------------------------------------------------------- #
# QA of the rendered page
# --------------------------------------------------------------------------- #

def qa_render(html: bytes, height: int = 600) -> Dict[str, Any]:
    """Load the page in headless Chromium: page errors, console errors, and whether an svg/canvas with a real size exists."""
    try:
        from .. import browser
        if not browser.available():
            return {"checked": False, "reason": "no Chromium on the server"}
    except Exception as exc:  # noqa: BLE001
        return {"checked": False, "reason": str(exc)[:100]}
    # errors thrown while the page loads happen before any handler can be attached, so a probe script placed
    # first in the document records window errors and console.error calls into window.__DAA_ERRORS__
    probe = ("<script>window.__DAA_ERRORS__=[];window.addEventListener('error',function(e){window.__DAA_ERRORS__.push('page error: '+String(e.message||e).slice(0,200));});"
             "window.addEventListener('unhandledrejection',function(e){window.__DAA_ERRORS__.push('rejection: '+String(e.reason).slice(0,200));});"
             "(function(c){var o=c.error;c.error=function(){try{window.__DAA_ERRORS__.push('console error: '+Array.prototype.map.call(arguments,String).join(' ').slice(0,200));}catch(x){}o.apply(c,arguments);};})(console);</script>")
    doc = html.decode("utf-8", "ignore")
    low = doc.lower()
    if "<head>" in low:
        i = low.index("<head>") + 6
        doc = doc[:i] + probe + doc[i:]
    elif "<html" in low:
        i = low.index(">", low.index("<html")) + 1
        doc = doc[:i] + probe + doc[i:]
    else:
        doc = probe + doc

    def fn(page):
        page.wait_for_timeout(700)
        return page.evaluate("""() => {
            const els = Array.from(document.querySelectorAll('svg, canvas'));
            const drawn = els.filter(e => { const r = e.getBoundingClientRect(); return r.width > 40 && r.height > 40; });
            const marks = document.querySelectorAll('svg path, svg rect, svg circle, svg line, svg text').length;
            return {elements: els.length, drawn: drawn.length, marks: marks, errors: (window.__DAA_ERRORS__ || []).slice(0, 10), text: (document.body.innerText || '').slice(0, 200)};
        }""")
    try:
        from .. import browser
        res = browser._run(fn, doc, 1100, max(400, int(height) + 80))
    except Exception as exc:  # noqa: BLE001
        return {"checked": False, "reason": f"{type(exc).__name__}: {str(exc)[:160]}"}
    errors = list(res.get("errors") or [])
    out = {"checked": True, "errors": errors[:10], "drawn": res.get("drawn", 0), "elements": res.get("elements", 0), "marks": res.get("marks", 0)}
    out["ok"] = not errors and (res.get("drawn", 0) > 0 or res.get("marks", 0) > 0)
    return out


def record(user_id: int, conversation_id: int, v: Dict[str, Any], man: Dict[str, Any]) -> None:
    v.setdefault("handoffs", []).append({"version": v.get("version"), "at": time.time(), "ok": man["ok"], "stats": man.get("stats"),
                                         "issues": [f"[{i['level']}] {i['where']}: {i['text']}" for i in man["issues"]][:12]})
    v["handoffs"] = v["handoffs"][-10:]
    vspec.save(user_id, conversation_id, v)


def issues_text(man: Dict[str, Any]) -> str:
    items = [i for i in man["issues"] if i["level"] != "info"]
    if not items:
        return "no issues"
    return "; ".join(f"[{i['level']}] {i['where']}: {i['text']}" + (f" -> {i['fix']}" if i.get("fix") else "") for i in items)
