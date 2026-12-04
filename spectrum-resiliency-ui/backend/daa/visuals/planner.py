"""
The planning engine for single visuals: which visual answers the request, by which route, bound to which columns.

Route decision (native first -- it is the cheapest and prints in reports; scripted when the native types cannot say
it; custom only when no template fits either):
  native    bar, horizontal_bar, stacked_bar, line, area, scatter, pie, doughnut, radar, mixed, heatmap, treemap,
            sunburst, sankey, funnel, gauge, histogram, boxplot, candlestick (render_chart)
  scripted  the D3 templates in static/visual-templates.js (TEMPLATES below: data contract + options)
  custom    bespoke HTML/JS from Claude against window.__DAA_DATA__ (animated, linked, annotated, anything else)
Questions are asked only when the wording leaves a real choice open: which measure (several candidates, none
named), which of two readings (e.g. "distribution" of one measure -> histogram, violin, boxplot), interactive or
picture when the visual is going into a document.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .. import datasets
from ..dashboard.planner import _profile_dataset

NATIVE = ("bar", "horizontal_bar", "stacked_bar", "line", "area", "scatter", "pie", "doughnut", "radar", "mixed", "heatmap", "treemap", "sunburst", "sankey", "funnel", "gauge", "histogram", "boxplot", "candlestick")

# template -> contract. shape: how the handoff prepares rows from the dataset
#   category_value: [{category, value, group?}]           time_value: same with a time x
#   ranges:         [{category, start, end, group?}]       pairs: [{source, target, value}]
#   distribution:   [{group, values: [numbers]}]           multi: [{facet, category, value}]
#   bullet:         [{category, value, target, ranges: [..]}]
TEMPLATES: Dict[str, Dict[str, Any]] = {
    "waterfall": {"label": "Waterfall / bridge: how a total moves step by step (start, +/- deltas, end)", "shape": "category_value", "lib": "d3",
                  "words": r"\b(waterfall|bridge|walk|step[- ]by[- ]step (?:change|movement)|from .+ to .+ (?:explained|breakdown))\b", "options": {"total_label": "Total", "show_totals": True, "format": "compact"}},
    "bullet": {"label": "Bullet chart: actual vs target with qualitative bands (one row per KPI)", "shape": "bullet", "lib": "d3",
               "words": r"\b(bullet (?:chart|graph)|actual vs\.? target|against (?:the )?target|target bands?)\b", "options": {"format": "compact"}},
    "calendar_heatmap": {"label": "Calendar heatmap: one cell per day, weeks as columns (loads, incidents, volumes per day)", "shape": "time_value", "lib": "d3",
                         "words": r"\b(calendar (?:heat ?map|view|chart)|per day (?:as|in) a calendar|github[- ]style|day[- ]by[- ]day grid|daily grid)\b", "options": {"format": "compact"}},
    "bump": {"label": "Bump chart: rank of each category over time (who overtook whom)", "shape": "time_value", "lib": "d3",
             "words": r"\b(bump (?:chart|plot)|rank(?:ing)?s? over time|rank(?:ing)? (?:by|per) (?:month|week|year|period)|position over time)\b", "options": {"top": 10}},
    "slope": {"label": "Slope chart: before vs after for each category (two periods, one line each)", "shape": "category_value", "lib": "d3",
              "words": r"\b(slope (?:chart|graph)|before (?:and|vs\.?) after|then vs\.? now|two[- ]period comparison)\b", "options": {"format": "compact"}},
    "dumbbell": {"label": "Dumbbell: two values per category with the gap between them (start/end, this year/last year)", "shape": "ranges", "lib": "d3",
                 "words": r"\b(dumb ?bell|gap chart|range per category|min[- ]max per|from[- ]to per)\b", "options": {"format": "compact", "sort": "end_desc"}},
    "lollipop": {"label": "Lollipop: ranked categories as stems with a dot (a cleaner bar chart for long lists)", "shape": "category_value", "lib": "d3",
                 "words": r"\b(lollipop|stem (?:chart|plot)|ranked list chart)\b", "options": {"format": "compact", "top": 30}},
    "small_multiples": {"label": "Small multiples: the same mini chart repeated per category (one panel per region / product)", "shape": "multi", "lib": "d3",
                        "words": r"\b(small multiples?|one (?:mini |small )?(?:chart|panel|graph) per|facet(?:ed|s)?|grid of (?:charts|panels)|trellis|panel per)\b", "options": {"columns": 4, "kind": "line"}},
    "network": {"label": "Network / force graph: nodes and links (table dependencies, lineage, who talks to whom)", "shape": "pairs", "lib": "d3",
                "words": r"\b(network (?:graph|diagram|chart)|force[- ]directed|node[- ]link|graph of (?:dependencies|relationships|connections)|dependency graph|relationship map)\b", "options": {"directed": True}},
    "chord": {"label": "Chord diagram: flows between categories in a circle (migrations, transfers, cross-sell)", "shape": "pairs", "lib": "d3",
              "words": r"\b(chord (?:diagram|chart)|circular flow|flows? between .+ in a circle)\b", "options": {"format": "compact"}},
    "gantt": {"label": "Gantt / timeline bars: tasks or loads with start and end", "shape": "ranges", "lib": "d3",
              "words": r"\b(gantt|timeline bars?|schedule chart|start (?:and|to) end (?:per|of each)|duration bars?|job (?:timeline|schedule) chart)\b", "options": {"group": ""}},
    "radial_bar": {"label": "Radial bar / circular bar: categories as bars around a circle", "shape": "category_value", "lib": "d3",
                   "words": r"\b(radial bar|circular bar|polar bar|bars? (?:around|in) a circle)\b", "options": {"format": "compact", "top": 24}},
    "beeswarm": {"label": "Beeswarm: every data point as a dot along one axis, grouped (distribution without binning)", "shape": "distribution", "lib": "d3",
                 "words": r"\b(bee ?swarm|swarm plot|dot distribution|every (?:point|row) as a dot|strip plot|jitter plot)\b", "options": {"format": "compact"}},
    "streamgraph": {"label": "Streamgraph: stacked flowing areas over time (mix over time, organic look)", "shape": "time_value", "lib": "d3",
                    "words": r"\b(stream ?graph|flowing (?:stacked )?areas?|theme ?river)\b", "options": {"offset": "wiggle"}},
    "violin": {"label": "Violin plot: distribution shape per group (density), with the median", "shape": "distribution", "lib": "d3",
               "words": r"\b(violin|density per (?:group|category)|distribution shape)\b", "options": {"bandwidth": 0, "format": "compact"}},
    "ridgeline": {"label": "Ridgeline / joy plot: stacked density curves per group (distribution over many groups)", "shape": "distribution", "lib": "d3",
                  "words": r"\b(ridge ?line|joy ?plot|stacked densit(?:y|ies)|overlapping densit(?:y|ies))\b", "options": {"overlap": 0.7}},
    "arc": {"label": "Arc diagram: nodes on a line, links as arcs (sequences, dependencies in order)", "shape": "pairs", "lib": "d3",
            "words": r"\b(arc diagram|arcs? between)\b", "options": {}},
    "marimekko": {"label": "Marimekko / mosaic: bar widths and heights both carry a measure (share of share)", "shape": "multi", "lib": "d3",
                  "words": r"\b(marimekko|mekko|mosaic (?:chart|plot)|variable[- ]width (?:bars?|columns?))\b", "options": {"format": "percent"}},
}
NATIVE_WORDS = {
    "line": r"\b(line (?:chart|graph)|trend(?: line)?|over time|time series|timeseries)\b", "area": r"\b(area (?:chart|graph)|stacked area)\b",
    "bar": r"\b(bar (?:chart|graph)|column chart|bars?\b.*\b(?:by|per))\b", "horizontal_bar": r"\b(horizontal bars?|bars? horizontal|ranked bars?)\b", "stacked_bar": r"\b(stacked (?:bar|column)s?|composition over|stack(?:ed)? by)\b",
    "scatter": r"\b(scatter(?: ?plot)?|x ?y plot|correlation (?:chart|plot)|against each other|vs\.? .+ (?:plot|chart))\b", "pie": r"\bpie (?:chart)?\b", "doughnut": r"\b(dough?nut|ring chart)\b",
    "radar": r"\b(radar|spider (?:chart|web)|star chart)\b", "heatmap": r"\b(heat ?map|matrix of|grid of values|cross[- ]tab(?:ulation)? chart)\b", "treemap": r"\b(tree ?map|nested rectangles)\b",
    "sunburst": r"\b(sunburst|hierarchy ring|nested (?:pie|rings?))\b", "sankey": r"\b(sankey|flow diagram|alluvial|flows? from .+ to)\b", "funnel": r"\b(funnel|conversion stages?|stage drop[- ]?off)\b",
    "gauge": r"\b(gauge|dial|speedometer|percent of target)\b", "histogram": r"\b(histogram|frequency distribution|binned|buckets? of)\b", "boxplot": r"\b(box ?plot|box[- ]and[- ]whisker|quartiles?)\b",
    "candlestick": r"\b(candlestick|ohlc|open[- ]high[- ]low[- ]close)\b", "mixed": r"\b(bars? (?:and|with|plus) (?:a )?line|combo chart|dual axis|secondary axis)\b",
}
CUSTOM_WORDS = r"\b(animated?|animation|transition|linked (?:views?|charts?)|brush(?:ing)?|zoomable (?:tree|map)|custom (?:legend|annotation|tooltip|interaction)|annotat(?:e|ed|ions?)|interactive (?:legend|annotation)|hover (?:to|shows)|click (?:to|on) .+ (?:to )?(?:highlight|show|reveal)|story ?telling|scroll(?:y|ytelling)|bespoke|hand[- ]made|d3 (?:script|code)|javascript|tailor[- ]made)\b"
DISTRIBUTION_WORDS = r"\b(distribution|distributed|spread|variance|variation|outliers?)\b"


def visual_signal(low: str) -> Dict[str, Any]:
    """Is a chart / visual being asked for (as opposed to a number, a table or a document)?"""
    m = re.search(r"\b(chart|graph|plot|visuali[sz]e|visuali[sz]ation|visual|diagram of|draw|show (?:me )?(?:a |the )?(?:trend|breakdown|comparison|distribution)|heat ?map|sankey|treemap|waterfall|gantt|network graph)\b", low)
    return {"explicit": bool(m), "evidence": m.group(0) if m else ""}


def _detect_type(low: str) -> Dict[str, Any]:
    for name, meta in TEMPLATES.items():
        m = re.search(meta["words"], low)
        if m:
            return {"route": "scripted", "template": name, "evidence": m.group(0)}
    hits = []
    for t, pat in NATIVE_WORDS.items():
        m = re.search(pat, low)
        if m:
            hits.append((t, m.group(0)))
    if hits:
        # a specific word beats a generic one ("stacked bar" before "bar"; "horizontal bars" before "bar")
        order = ["candlestick", "stacked_bar", "horizontal_bar", "mixed", "doughnut", "sunburst", "treemap", "heatmap", "sankey", "funnel", "gauge", "histogram", "boxplot", "radar", "scatter", "pie", "area", "line", "bar"]
        hits.sort(key=lambda h: order.index(h[0]) if h[0] in order else 99)
        return {"route": "native", "type": hits[0][0], "evidence": hits[0][1]}
    if re.search(CUSTOM_WORDS, low):
        return {"route": "custom", "evidence": re.search(CUSTOM_WORDS, low).group(0)}
    return {"route": "", "evidence": ""}


def _mentioned_columns(low: str, cols: List[str]) -> List[str]:
    out = []
    for c in cols:
        cl = c.lower()
        if len(cl) >= 3 and (re.search(r"\b" + re.escape(cl) + r"\b", low) or re.search(r"\b" + re.escape(cl.replace("_", " ")) + r"\b", low)):
            out.append(c)
    return out


def analyze(request: str, user_id: int, conversation_id: int, dataset: str = "", understanding: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    low = (request or "").lower()
    metas = datasets.list_all(user_id, conversation_id)
    meta = None
    if dataset:
        meta = next((m for m in metas if m["name"].lower() == dataset.lower()), None)
    if not meta and metas:
        named = [m for m in metas if m["name"].lower() in low]
        meta = named[0] if named else metas[-1]                     # the newest dataset is usually the one just extracted for this
    prof = _profile_dataset(meta) if meta else None
    det = _detect_type(low)
    cols = (meta or {}).get("columns") or []
    mentioned = _mentioned_columns(low, cols)
    measures = [m["name"] for m in (prof or {}).get("measures", [])]
    dims = [d["name"] for d in (prof or {}).get("dims", [])]
    times = [t["name"] for t in (prof or {}).get("times", [])]
    want_measures = [c for c in mentioned if c in measures]
    want_dims = [c for c in mentioned if c in dims or c in times]
    wants_distribution = bool(re.search(DISTRIBUTION_WORDS, low))
    custom_signal = bool(re.search(CUSTOM_WORDS, low))
    # the recommendation when no type was named: from the data shape
    rec = dict(det)
    reasons: List[str] = []
    if not rec.get("route"):
        if prof:
            if wants_distribution and measures:
                rec = {"route": "native", "type": "histogram", "evidence": "distribution of one measure"}
                reasons.append("distribution asked: histogram (per-group -> boxplot / violin / beeswarm)")
            elif times and measures:
                rec = {"route": "native", "type": "line", "evidence": "time column + measure"}
            elif times and not measures:
                rec = {"route": "native", "type": "line", "evidence": "time column (row counts)"}
            elif len(dims) >= 2 and measures:
                rec = {"route": "native", "type": "heatmap", "evidence": "two dimensions + measure"}
            elif dims and measures:
                rec = {"route": "native", "type": "horizontal_bar" if (next((d for d in prof["dims"] if d["name"] == dims[0]), {}).get("distinct") or 0) > 8 else "bar", "evidence": "dimension + measure"}
            elif len(measures) >= 2:
                rec = {"route": "native", "type": "scatter", "evidence": "two measures"}
            else:
                rec = {"route": "native", "type": "bar", "evidence": "default"}
        else:
            rec = {"route": "native", "type": "bar", "evidence": "no dataset yet"}
    if custom_signal and rec.get("route") != "custom":
        reasons.append(f"custom scripting signal: {re.search(CUSTOM_WORDS, low).group(0)} -> route custom if the template/native options cannot do it")
        rec["custom_signal"] = True
    # encoding
    enc: Dict[str, Any] = {}
    if prof:
        timed = rec.get("type") in ("line", "area") or rec.get("template") in ("bump", "streamgraph", "calendar_heatmap") or (rec.get("template") == "small_multiples" and times)
        want_times = [c for c in want_dims if c in times]
        want_cats = [c for c in want_dims if c not in times]
        if timed and times:
            x = want_times[0] if want_times else times[0]
            rest = want_cats
        else:
            x = want_dims[0] if want_dims else (dims[0] if dims else (times[0] if times else (cols[0] if cols else "")))
            rest = [c for c in want_dims if c != x]
        y = want_measures[:3] or measures[:1]
        if rec.get("type") == "scatter":
            y = (want_measures or measures)[:2]
            x = y[0] if y else x
            y = y[1:] or y
        series_by = ""
        if rest and (rec.get("type") in ("line", "area", "stacked_bar", "bar", "horizontal_bar") or rec.get("template") in ("bump", "streamgraph", "small_multiples", "lollipop", "radial_bar")):
            series_by = rest[0]
        elif rec.get("template") in ("bump", "streamgraph", "small_multiples") and dims:
            series_by = next((d for d in dims if d != x), "")
        enc = {"dataset": meta["name"], "x": x, "y": y, "series_by": series_by}
        if rec.get("template") in ("network", "chord", "arc") and len(dims) >= 2:
            enc = {"dataset": meta["name"], "source": dims[0], "target": dims[1], "value": measures[0] if measures else ""}
        if rec.get("template") in ("dumbbell", "gantt"):
            enc = {"dataset": meta["name"], "x": dims[0] if dims else x, "start": times[0] if times else (measures[0] if measures else ""), "end": times[1] if len(times) > 1 else (measures[1] if len(measures) > 1 else "")}
        if rec.get("template") in ("violin", "ridgeline", "beeswarm") or rec.get("type") in ("boxplot", "histogram"):
            enc = {"dataset": meta["name"], "x": dims[0] if dims and rec.get("type") != "histogram" else "", "y": (want_measures or measures)[:1]}
        if rec.get("template") == "bullet":
            enc = {"dataset": meta["name"], "x": dims[0] if dims else x, "y": (want_measures or measures)[:1], "target_value": next((m for m in measures if re.search(r"target|goal|plan|budget", m, re.I)), measures[1] if len(measures) > 1 else "")}
    # questions only when a real choice is open
    qs: List[Dict[str, Any]] = []
    if prof and len(measures) > 1 and not want_measures and rec.get("type") not in ("scatter",) and rec.get("template") not in ("network", "chord", "arc"):
        qs.append({"id": "measure", "question": f"Which measure should the chart show from {meta['name']}?", "why": "Several numeric columns qualify and the request does not name one.",
                   "options": [{"text": m, "recommended": i == 0} for i, m in enumerate(measures[:5])]})
    if wants_distribution and not det.get("route") and prof and dims:
        qs.append({"id": "reading", "question": "How should the distribution be shown?", "why": "One measure can be shown binned, per group, or point by point.",
                   "options": [{"text": "Histogram (binned counts of the measure)", "recommended": True}, {"text": f"Boxplot per {dims[0]} (quartiles and outliers)"}, {"text": f"Violin per {dims[0]} (density shape)"}, {"text": f"Beeswarm per {dims[0]} (every point as a dot)"}]})
    if re.search(r"\b(for|in|into) (?:the |my |a )?(?:report|document|pdf|word|deck|slide|email)\b", low) and rec.get("route") in ("scripted", "custom"):
        qs.append({"id": "medium", "question": "The visual goes into a document: picture or interactive page?", "why": "Scripted visuals are interactive HTML; a document needs a PNG snapshot of it (Chromium) or a native chart instead.",
                   "options": [{"text": "PNG snapshot in the document (and the interactive HTML in the chat)", "recommended": True}, {"text": "Only the interactive HTML in the chat"}, {"text": "Use a native chart type that prints natively"}]})
    vision = {"request": (request or "")[:500], "dataset": meta["name"] if meta else "", "profile": {"measures": measures[:12], "dims": dims[:12], "times": times, "rows": (meta or {}).get("row_count")} if prof else None,
              "recommendation": rec, "reasons": reasons, "encoding": enc, "mentioned_columns": mentioned, "questions": qs,
              "alternatives": _alternatives(rec, prof), "gaps": ([] if meta else ["No dataset in this conversation: extract the data first (one dataset at the grain the chart needs), then plan."]) + (["The dataset has more than 5000 rows: aggregate it (analyze) before a scripted visual."] if meta and int(meta.get("row_count") or 0) > 5000 and rec.get("route") != "native" else [])}
    return vision


def _alternatives(rec: Dict[str, Any], prof: Optional[Dict[str, Any]]) -> List[str]:
    t = rec.get("type") or rec.get("template")
    alts = {"line": ["area", "bump (ranks)", "small_multiples (one per category)", "streamgraph (mix over time)"], "bar": ["horizontal_bar", "lollipop", "radial_bar", "treemap (share)"],
            "horizontal_bar": ["lollipop", "dumbbell (two periods)", "slope (before/after)"], "heatmap": ["calendar_heatmap (per day)", "small_multiples"], "scatter": ["beeswarm", "bubble (scatter with size)"],
            "histogram": ["boxplot", "violin", "ridgeline", "beeswarm"], "sankey": ["chord", "network", "arc"], "waterfall": ["bar with running total", "slope"], "pie": ["doughnut", "treemap", "stacked_bar (100%)"]}
    return alts.get(t, [])[:4]


def plan_from(vision: Dict[str, Any], answers: Optional[Dict[str, Any]] = None, title: str = "", overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    a = answers or {}
    rec = dict(vision.get("recommendation") or {})
    enc = dict(vision.get("encoding") or {})

    def pick(qid: str) -> List[str]:
        v = a.get(qid)
        if v is None:
            return []
        if isinstance(v, dict):
            v = v.get("choice") or v.get("choices") or v.get("text") or v.get("other") or []
        return [v] if isinstance(v, str) else [str(x) for x in v]
    for m in pick("measure"):
        prof = vision.get("profile") or {}
        hit = next((x for x in prof.get("measures", []) if x.lower() == m.strip().lower()), None)
        if hit:
            enc["y"] = [hit]
    for r in pick("reading"):
        rl = r.lower()
        dims = (vision.get("profile") or {}).get("dims") or []
        if rl.startswith("boxplot"):
            rec = {"route": "native", "type": "boxplot"}; enc["x"] = dims[0] if dims else enc.get("x")
        elif rl.startswith("violin"):
            rec = {"route": "scripted", "template": "violin"}; enc["x"] = dims[0] if dims else enc.get("x")
        elif rl.startswith("beeswarm"):
            rec = {"route": "scripted", "template": "beeswarm"}; enc["x"] = dims[0] if dims else enc.get("x")
        else:
            rec = {"route": "native", "type": "histogram"}; enc["x"] = ""
    medium = "chat"
    for m in pick("medium"):
        if m.lower().startswith("png"):
            medium = "png"
        elif m.lower().startswith("use a native"):
            rec = {"route": "native", "type": {"waterfall": "bar", "bump": "line", "slope": "line", "streamgraph": "area", "lollipop": "horizontal_bar", "radial_bar": "bar", "calendar_heatmap": "heatmap", "small_multiples": "line", "violin": "boxplot", "ridgeline": "boxplot", "beeswarm": "scatter"}.get(rec.get("template"), "bar")}
    ttl = title or _title(vision, rec, enc)
    plan: Dict[str, Any] = {"title": ttl, "route": rec.get("route") or "native", "theme": {}, "size": {"height": 480}, "medium": medium}
    if plan["route"] == "native":
        spec = {"type": rec.get("type") or "bar", "title": ttl}
        if enc.get("dataset"):
            spec["dataset"] = enc["dataset"]
            if spec["type"] == "heatmap":
                prof = vision.get("profile") or {}
                dims = prof.get("dims") or []
                spec.update({"x": enc.get("x") or (dims[0] if dims else ""), "y": dims[1] if len(dims) > 1 else (prof.get("times") or [""])[0], "value": (enc.get("y") or [""])[0]})
            elif spec["type"] == "scatter":
                spec.update({"x": enc.get("x"), "y": enc.get("y")})
            elif spec["type"] == "histogram":
                spec.update({"y": (enc.get("y") or [""])[:1]})
            else:
                spec.update({"x": enc.get("x"), "y": enc.get("y")})
                if enc.get("series_by"):
                    spec["series_by"] = enc["series_by"]; spec["y"] = (enc.get("y") or [""])[:1]
        plan["spec"] = {k: v for k, v in spec.items() if v not in ("", [], None)}
    elif plan["route"] == "scripted":
        tpl = rec.get("template") or "lollipop"
        plan["template"] = tpl
        plan["data"] = {k: v for k, v in enc.items() if v not in ("", [], None)}
        plan["options"] = dict(TEMPLATES[tpl]["options"])
    else:
        plan["html"] = ""
        plan["libs"] = ["d3"]
        plan["data"] = {"dataset": enc.get("dataset", "")}
        plan["note"] = "custom route: write the HTML/JS against window.__DAA_DATA__ ({columns, rows, theme}) and pass it as html"
    for k, v in (overrides or {}).items():
        if isinstance(v, dict) and isinstance(plan.get(k), dict):
            plan[k].update(v)
        else:
            plan[k] = v
    return plan


def _title(vision: Dict[str, Any], rec: Dict[str, Any], enc: Dict[str, Any]) -> str:
    req = (vision.get("request") or "").strip()
    m = re.search(r"(?:chart|graph|plot|visual(?:i[sz]ation)?|show|draw|of|for) (?:of |for |the |a |me )?(.{4,60}?)(?:[.,;]| by | per | over |$)", req, re.I)
    y = (enc.get("y") or [""])[0]
    x = enc.get("x") or ""
    if y and x:
        return f"{y.replace('_', ' ').title()} by {x.replace('_', ' ').title()}"
    if m:
        t = m.group(1).strip()
        return (t[0].upper() + t[1:])[:80]
    return (rec.get("type") or rec.get("template") or "Visual").replace("_", " ").title()
