"""
The vision / planning engine.

Reads the request, the intake's understanding and the data at hand (datasets of the conversation: columns, types,
cardinalities, time axes) and produces
  * a VISION: purpose, audience, the measures / dimensions / time axes the data offers, suggested KPIs and panels
  * the QUESTIONS a dashboard needs answered before it is built -- data scope, content & layout, look & feel,
    interactivity, purpose -- each multiple choice with the recommended option marked, skipping what the request
    already settles ("dark", "static", "for the CFO", "last 12 months")
  * a PLAN (dashboard spec for spec.normalize) from the vision + the answers (or the recommended defaults)
No model calls, no database calls: datasets were extracted earlier; everything here is deterministic.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from .. import datasets

NUMERIC = ("INT", "DOUBLE", "DECIMAL", "FLOAT", "HUGEINT", "REAL", "NUMERIC")
TIMEY = ("DATE", "TIMESTAMP")
ID_LIKE = re.compile(r"(_id|_key|_sk|_cd$|_code$|_num$|_no$|zip|phone|ssn|_hash)", re.I)
MEASURE_HINT = re.compile(r"(amount|amt|total|count|cnt|qty|quantity|revenue|sales|cost|price|rate|pct|percent|score|duration|minutes|hours|days|rows|volume|value|balance|usage|sum|avg|num_|orders|units|calls|tickets|events|sessions|active|churn|gross|net)", re.I)
TIME_HINT = re.compile(r"(date|_dt$|_dt_|_day|_month|_week|_year|period|snapshot|load_|created|updated|timestamp|_ts$|yyyymm|month$|week$|year$)", re.I)

PURPOSES = {
    "operational": {"label": "Operational monitoring: is the data/load/process healthy today?", "layout": "kpi_top", "density": "comfortable", "theme": "spectrum", "mode": "interactive"},
    "executive": {"label": "Executive overview: a few big numbers and the trends behind them", "layout": "kpi_top", "density": "comfortable", "theme": "executive", "mode": "interactive"},
    "quality": {"label": "Data-quality / load health: volumes, nulls, anomalies over time", "layout": "kpi_top", "density": "compact", "theme": "spectrum", "mode": "interactive"},
    "analysis": {"label": "Analytical deep-dive: breakdowns, comparisons, distributions to explore", "layout": "charts", "density": "compact", "theme": "minimal", "mode": "interactive"},
    "print": {"label": "A fixed snapshot to print / attach (no filters)", "layout": "kpi_top", "density": "comfortable", "theme": "paper", "mode": "static"},
}
THEMES = {"spectrum": "Spectrum light (corporate blue, white cards)", "dark": "Dark (navy background, bright accents)", "minimal": "Minimal / clean (white, thin lines, no shadows)",
          "executive": "Executive (gradient header, big numbers)", "paper": "Paper (warm tones, serif, print-friendly)"}
LAYOUTS = {"kpi_top": "KPI strip on top, then 4-6 charts in a 2-per-row grid", "charts": "Charts only, 2 per row, no KPI strip", "dense": "Dense: KPI strip + 6-9 small panels (3 per row)",
           "hero": "One hero chart full width, KPIs beside it, detail table below", "pages": "Multiple pages (tabs): one page per subject / dataset, KPIs on the first"}
MODES = {"interactive": "Interactive: global filters + click-to-cross-filter + drill tables + light/dark", "filters_only": "Interactive filters only (no cross-filter clicks)",
         "static": "Static snapshot: no controls; opens anywhere, prints cleanly"}


# --------------------------------------------------------------------------- #
# Data profile -> vision
# --------------------------------------------------------------------------- #

def _profile_dataset(m: Dict[str, Any]) -> Dict[str, Any]:
    cols = m.get("columns") or []
    types = [str(t).upper() for t in (m.get("types") or [])]
    stats = {s.get("name"): s for s in (m.get("stats") or [])}
    n = int(m.get("row_count") or 0)
    measures, dims, times, ids = [], [], [], []
    for c, t in zip(cols, types):
        st = stats.get(c, {})
        distinct = int(st.get("distinct") or 0)
        if any(k in t for k in TIMEY) or ((TIME_HINT.search(c) or "VARCHAR" in t) and _looks_like_time(c, m)):
            times.append({"name": c, "min": st.get("min"), "max": st.get("max"), "distinct": distinct})
        elif any(k in t for k in NUMERIC):
            if ID_LIKE.search(c) and distinct > max(50, n * 0.5):
                ids.append(c)
            elif distinct <= 12 and n > 50 and not MEASURE_HINT.search(c):
                dims.append({"name": c, "distinct": distinct, "top": [v for v, _ in (st.get("top_values") or [])][:8]})
            else:
                measures.append({"name": c, "min": st.get("min"), "max": st.get("max"), "hint": bool(MEASURE_HINT.search(c))})
        else:
            if distinct and distinct <= max(60, n * 0.2) and not ID_LIKE.search(c):
                dims.append({"name": c, "distinct": distinct, "top": [v for v, _ in (st.get("top_values") or [])][:8]})
            elif distinct > 0:
                ids.append(c)
    measures.sort(key=lambda x: (not x["hint"], bool(re.search(r"(rate|pct|percent|ratio|avg|score)", x["name"], re.I)), x["name"]))
    dims.sort(key=lambda x: x["distinct"])
    return {"name": m["name"], "rows": n, "purpose": m.get("purpose", ""), "kind": m.get("kind"), "measures": measures, "dims": dims, "times": times, "ids": ids, "columns": cols}


def _looks_like_time(c: str, m: Dict[str, Any]) -> bool:
    from .handoff import looks_like_time
    return looks_like_time(c, m)


def analyze(request: str, user_id: int, conversation_id: int, understanding: Optional[Dict[str, Any]] = None, dataset_names: Optional[List[str]] = None) -> Dict[str, Any]:
    """The vision: what the data offers and what the dashboard should probably contain."""
    low = (request or "").lower()
    metas = [m for m in datasets.list_all(user_id, conversation_id) if not dataset_names or m["name"] in dataset_names]
    profiles = [_profile_dataset(m) for m in metas]
    purpose = _purpose(low, understanding)
    audience = _audience(low)
    theme = _theme_from_words(low)
    mode = "static" if re.search(r"\b(static|snapshot|print(?:able)?|pdf|email it|attach)\b", low) else ("interactive" if re.search(r"\b(interactive|filter|drill|click|explore|live)\b", low) else None)
    window = _window(low)
    suggested = _suggest(profiles, purpose, low)
    vision = {"request": request[:500], "purpose": purpose, "audience": audience, "theme": theme, "mode": mode, "window": window,
              "datasets": [{k: p[k] for k in ("name", "rows", "purpose", "kind")} | {"measures": [m["name"] for m in p["measures"]][:12], "dims": [d["name"] for d in p["dims"]][:12],
                           "times": [t["name"] for t in p["times"]], "ids": p["ids"][:6]} for p in profiles],
              "suggested": suggested, "gaps": _gaps(profiles, low)}
    return vision


def _purpose(low: str, u: Optional[Dict[str, Any]]) -> str:
    if re.search(r"\b(monitor|daily|ops|operational|health|status|sla|on[- ]?call|alert)\b", low):
        return "operational"
    if re.search(r"\b(exec|executive|leadership|cfo|cio|vp|director|board|steerco|one[- ]page|summary)\b", low):
        return "executive"
    if re.search(r"\b(quality|dq|null|anomal|load volume|loads?|freshness|completeness|profile)\b", low) or (u or {}).get("primary") == "profile":
        return "quality"
    if re.search(r"\b(print|static|snapshot|pdf|attach)\b", low):
        return "print"
    if re.search(r"\b(explore|deep[- ]dive|breakdown|drill|analy)\b", low):
        return "analysis"
    return "executive" if (u or {}).get("audience") else "operational"


def _audience(low: str) -> str:
    m = re.search(r"\b(for|to) (?:my |the |our )?(manager|boss|director|vp|leadership|leaders|stakeholders?|team|exec(?:utive)?s?|cio|cfo|the business|business users?|ops team|operations|analysts?|developers?|engineers?|auditors?)\b", low)
    return m.group(2) if m else ""


def _theme_from_words(low: str) -> Optional[str]:
    if re.search(r"\bdark\b", low):
        return "dark"
    if re.search(r"\b(minimal|clean|simple|plain)\b", low):
        return "minimal"
    if re.search(r"\b(exec|executive|leadership|board)\b", low):
        return "executive"
    if re.search(r"\b(paper|print|serif)\b", low):
        return "paper"
    if re.search(r"\b(corporate|brand|spectrum|cox|charter)\b", low):
        return "spectrum"
    return None


def _window(low: str) -> str:
    m = re.search(r"\b(last|past|previous)\s+(\d{1,3})\s+(day|week|month|quarter|year)s?\b", low)
    if m:
        return f"last {m.group(2)} {m.group(3)}{'s' if int(m.group(2)) != 1 else ''}"
    for k, v in (("ytd", "year to date"), ("year to date", "year to date"), ("this year", "year to date"), ("this month", "current month"), ("last month", "previous month"), ("this quarter", "current quarter")):
        if k in low:
            return v
    return ""


def _suggest(profiles: List[Dict[str, Any]], purpose: str, low: str) -> Dict[str, Any]:
    kpis: List[Dict[str, Any]] = []
    panels: List[Dict[str, Any]] = []
    filters: List[Dict[str, Any]] = []
    time_col = ""
    for p in profiles:
        t = p["times"][0]["name"] if p["times"] else ""
        if t and not time_col:
            time_col = t
        meas = [m["name"] for m in p["measures"]][:4]
        dims = [d["name"] for d in p["dims"] if d["name"] != t][:3]
        for m in meas[:2]:
            agg = "sum" if not re.search(r"(rate|pct|percent|avg|average|score|ratio)", m, re.I) else "avg"
            kpis.append({"label": m.replace("_", " ").title(), "dataset": p["name"], "measure": m, "agg": agg, "format": "percent" if re.search(r"(pct|percent|rate$)", m, re.I) else "compact",
                         "compare": "previous_period" if t else "none", "time_column": t, "sparkline": bool(t)})
        if not meas:
            kpis.append({"label": "Rows", "dataset": p["name"], "measure": "", "agg": "count", "format": "compact", "compare": "previous_period" if t else "none", "time_column": t})
        m0 = meas[0] if meas else ""
        if t:
            panels.append({"title": f"{(m0 or 'Rows').replace('_', ' ').title()} over time", "type": "line" if purpose != "quality" else "area", "dataset": p["name"], "x": t, "y": [m0] if m0 else [], "agg": "sum" if m0 else "count", "w": 8 if dims else 12,
                           "series_by": dims[0] if dims and purpose == "analysis" else ""})
        if dims:
            panels.append({"title": f"{(m0 or 'Rows').replace('_', ' ').title()} by {dims[0].replace('_', ' ').title()}", "type": "horizontal_bar" if purpose != "executive" else "bar", "dataset": p["name"], "x": dims[0], "y": [m0] if m0 else [], "agg": "sum" if m0 else "count", "w": 4 if t else 6, "sort": "value_desc", "limit": 12})
        if len(dims) > 1:
            d1 = next((d for d in p["dims"] if d["name"] == dims[1]), None)
            if d1 and d1["distinct"] <= 8:
                panels.append({"title": f"Share by {dims[1].replace('_', ' ').title()}", "type": "doughnut", "dataset": p["name"], "x": dims[1], "y": [m0] if m0 else [], "agg": "sum" if m0 else "count", "w": 4})
            else:
                panels.append({"title": f"{(m0 or 'Rows').replace('_', ' ').title()} by {dims[1].replace('_', ' ').title()}", "type": "bar", "dataset": p["name"], "x": dims[1], "y": [m0] if m0 else [], "agg": "sum" if m0 else "count", "w": 4, "limit": 15})
        if t and dims and purpose in ("quality", "analysis"):
            panels.append({"title": f"{(m0 or 'Rows').replace('_', ' ').title()}: {dims[0].replace('_', ' ').title()} × time", "type": "heatmap", "dataset": p["name"], "x": t, "y_dim": dims[0], "y": [m0] if m0 else [], "agg": "sum" if m0 else "count", "w": 8})
        if len(meas) > 1 and purpose == "analysis":
            panels.append({"title": f"{meas[0]} vs {meas[1]}", "type": "scatter", "dataset": p["name"], "x": meas[0], "y": [meas[1]], "w": 4, "series_by": dims[0] if dims else ""})
        for d in dims[:2]:
            filters.append({"label": d.replace("_", " ").title(), "column": d, "type": "multiselect" if purpose == "analysis" else "select"})
        if t and purpose != "print":
            filters.append({"label": "Period" if len(profiles) == 1 else f"Period ({t})", "column": t, "type": "daterange"})
        if purpose in ("analysis", "quality"):
            panels.append({"title": f"Detail: {p['name']}", "type": "table", "dataset": p["name"], "columns": p["columns"][:10], "w": 12})
    # uniqueness of filters by column
    seen = set(); fl = []
    for f in filters:
        if f["column"].lower() not in seen:
            seen.add(f["column"].lower()); fl.append(f)
    return {"kpis": kpis[:6], "panels": panels[:9], "filters": fl[:5], "time_column": time_col}


def _gaps(profiles: List[Dict[str, Any]], low: str) -> List[str]:
    g = []
    if not profiles:
        g.append("No datasets yet: extract the data the dashboard needs first (one dataset per subject, at the grain the panels need), then plan.")
    if profiles and not any(p["times"] for p in profiles):
        g.append("No time column in the datasets: trends and period comparisons need one (extract with the date column, or TRUNC(dt,'MM') AS MONTH).")
    if profiles and not any(p["measures"] for p in profiles):
        g.append("No numeric measure found: panels will count rows unless a measure is extracted.")
    if any(p["rows"] > 50000 for p in profiles):
        g.append("A dataset is large (>50k rows): aggregate it (analyze) to the grain the panels need so the page stays light.")
    return g


# --------------------------------------------------------------------------- #
# Questions
# --------------------------------------------------------------------------- #

def questions(vision: Dict[str, Any], constraints: Optional[Dict[str, Any]] = None, max_questions: int = 5) -> Dict[str, Any]:
    """The MCQ set to put in front of the user before building; what the request already settles is skipped."""
    c = constraints or {}
    qs: List[Dict[str, Any]] = []
    skipped: List[str] = []
    low = (vision.get("request") or "").lower()
    # 1. purpose
    p = vision.get("purpose") or "operational"
    if not re.search(r"\b(monitor|operational|exec|executive|leadership|quality|dq|deep[- ]dive|explore|print|static|snapshot)\b", low):
        qs.append({"id": "purpose", "question": "What is the dashboard for? (this sets the KPIs, layout and look)", "why": "Operational, executive, quality and analytical dashboards differ in what goes on top and how dense they are.",
                   "options": [{"text": PURPOSES[k]["label"], "recommended": k == p} for k in ("operational", "executive", "quality", "analysis", "print")]})
    else:
        skipped.append(f"purpose: {p} (from the wording)")
    # 2. data scope
    ds = vision.get("datasets") or []
    if len(ds) > 1:
        names = ", ".join(d["name"] for d in ds[:6])
        qs.append({"id": "data", "question": "Which data goes on the dashboard?", "why": "Several datasets exist in this conversation.",
                   "options": [{"text": f"All of them ({names})", "recommended": True}] + [{"text": f"Only {d['name']}" + (f" — {d['purpose'][:50]}" if d.get("purpose") else "")} for d in ds[:4]]})
    elif ds:
        d0 = ds[0]
        meas = d0.get("measures") or []
        if len(meas) > 3:
            qs.append({"id": "measures", "question": f"Which measures matter most in {d0['name']}? (up to 4 become KPIs)", "why": "KPI tiles and chart series come from these.", "multi": True,
                       "options": [{"text": m, "recommended": i < 2} for i, m in enumerate(meas[:6])]})
        elif not vision.get("window") and d0.get("times"):
            qs.append({"id": "window", "question": "Which period should the dashboard cover?", "why": "It sets the trend charts and the period-over-period deltas.",
                       "options": [{"text": "Everything in the data (recommended)", "recommended": True}, {"text": "Last 90 days"}, {"text": "Last 12 months"}, {"text": "Year to date"}]})
    else:
        qs.append({"id": "data", "question": "Which data should the dashboard be built on?", "why": "No dataset has been extracted yet; the choice sets what can be shown.",
                   "options": [{"text": "The tables named in the request (extract them first, aggregated by day/month)", "recommended": True}, {"text": "A specific table I will name in the next message"},
                               {"text": "The datasets from an earlier conversation (carry context)"}]})
    # 3. content & layout
    lay = {"operational": "kpi_top", "executive": "kpi_top", "quality": "dense", "analysis": "charts", "print": "kpi_top"}.get(p, "kpi_top")
    many = len(ds) > 1 or len((vision.get("suggested") or {}).get("panels") or []) > 6
    if re.search(r"\b(pages?|tabs?|multi-?page)\b", low):
        lay = "pages"
    elif len(ds) > 1 and sum(1 for d in ds if d.get("measures")) > 1:
        lay = "pages"
    if not re.search(r"\b(kpi|tiles?|grid|per row|columns?|layout|hero|dense|pages?|tabs?|one page|single page)\b", low):
        keys = ("kpi_top", "charts", "dense", "hero") + (("pages",) if many else ())
        qs.append({"id": "layout", "question": "Content and layout?", "why": "It decides how many panels, how they are arranged, and whether they sit on one page or several tabs.",
                   "options": [{"text": LAYOUTS[k], "recommended": k == lay} for k in keys]})
    else:
        skipped.append("layout: from the wording")
    # 4. look
    th = vision.get("theme") or (c.get("style") and ("dark" if "dark" in c["style"] else "minimal" if "minimal" in c["style"] else None))
    if not th:
        rec = PURPOSES[p]["theme"]
        qs.append({"id": "theme", "question": "Look and feel?", "why": "Theme, palette and density; everything can be changed afterwards (\"make it dark\").",
                   "options": [{"text": THEMES[k], "recommended": k == rec} for k in ("spectrum", "dark", "minimal", "executive", "paper")]})
    else:
        skipped.append(f"theme: {th} (from the wording)")
    # 5. interactivity
    if not vision.get("mode"):
        rec = PURPOSES[p]["mode"]
        qs.append({"id": "mode", "question": "Interactive or static?", "why": "Interactive pages re-filter in the browser; static ones are for printing and e-mail.",
                   "options": [{"text": MODES[k], "recommended": k == rec} for k in ("interactive", "filters_only", "static")]})
    else:
        skipped.append(f"mode: {vision['mode']} (from the wording)")
    return {"questions": qs[:max_questions], "skipped": skipped, "gaps": vision.get("gaps") or []}


# --------------------------------------------------------------------------- #
# Answers -> plan
# --------------------------------------------------------------------------- #

def _pick(answers: Dict[str, Any], qid: str) -> List[str]:
    v = answers.get(qid)
    if v is None:
        return []
    if isinstance(v, dict):
        v = v.get("choice") or v.get("choices") or v.get("text") or v.get("other") or []
    if isinstance(v, str):
        return [v]
    return [str(x) for x in v]


def plan_from(vision: Dict[str, Any], answers: Optional[Dict[str, Any]] = None, title: str = "", overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A dashboard spec (for spec.normalize) from the vision and the user's answers (recommended defaults when absent)."""
    a = answers or {}
    p = vision.get("purpose") or "operational"
    for k, meta in PURPOSES.items():
        if any(meta["label"].split(":")[0].lower() in x.lower() for x in _pick(a, "purpose")):
            p = k
    layout_key = {"operational": "kpi_top", "executive": "kpi_top", "quality": "dense", "analysis": "charts", "print": "kpi_top"}.get(p, "kpi_top")
    for k, lab in LAYOUTS.items():
        if any(lab.split(":")[0].lower() in x.lower() or lab[:12].lower() in x.lower() for x in _pick(a, "layout")):
            layout_key = k
    theme = vision.get("theme") or PURPOSES[p]["theme"]
    for k, lab in THEMES.items():
        if any(lab.split(" (")[0].lower() in x.lower() for x in _pick(a, "theme")):
            theme = k
    mode = vision.get("mode") or PURPOSES[p]["mode"]
    cross = True
    for x in _pick(a, "mode"):
        xl = x.lower()
        if "static" in xl:
            mode = "static"
        elif "filters only" in xl or "no cross" in xl:
            mode = "interactive"; cross = False
        elif "interactive" in xl:
            mode = "interactive"
    sug = vision.get("suggested") or {}
    chosen_ds = None
    for x in _pick(a, "data"):
        m = re.match(r"only (\S+)", x.lower())
        if m:
            chosen_ds = m.group(1)
    kpis = [k for k in sug.get("kpis", []) if not chosen_ds or k["dataset"] == chosen_ds]
    panels = [pp for pp in sug.get("panels", []) if not chosen_ds or pp["dataset"] == chosen_ds]
    filters = [f for f in sug.get("filters", [])]
    wanted = _pick(a, "measures")
    if wanted:
        ds0 = (vision.get("datasets") or [{}])[0].get("name")
        kpis = [{"label": m.replace("_", " ").title(), "dataset": ds0, "measure": m, "agg": "avg" if re.search(r"(rate|pct|percent|avg|score|ratio)", m, re.I) else "sum",
                 "format": "percent" if re.search(r"(pct|percent|rate$)", m, re.I) else "compact", "compare": "previous_period" if sug.get("time_column") else "none", "time_column": sug.get("time_column", "")}
                for m in wanted[:4]] or kpis
        for pp in panels:
            if pp.get("y") and pp["type"] not in ("scatter", "table") and wanted:
                old = pp["y"][0]
                pp["y"] = [wanted[0]]
                pp["title"] = pp["title"].replace(old.replace("_", " ").title(), wanted[0].replace("_", " ").title())
    window = vision.get("window") or ""
    for x in _pick(a, "window"):
        if "90" in x:
            window = "last 90 days"
        elif "12" in x:
            window = "last 12 months"
        elif "year to date" in x.lower():
            window = "year to date"
    pages = None
    if layout_key == "pages" or re.search(r"\b(pages|tabs|multi-?page|one page per)\b", (vision.get("request") or "").lower()):
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for pp in panels:
            groups.setdefault(pp.get("dataset") or "notes", []).append(pp)
        if len(groups) > 1 or len(panels) > 6:
            pages = []
            for i, (dsn, pps) in enumerate(groups.items()):
                pages.append({"id": f"pg{i + 1}", "title": dsn.replace("_", " ").title(), "panels": [], "kpis": [k.get("id") for k in kpis if k.get("dataset") == dsn]})
                for pp in pps:
                    pp.setdefault("id", f"p{len(pages) * 10 + len(pages[-1]['panels']) + 1}")
                    pages[-1]["panels"].append(pp["id"])
            for i, k in enumerate(kpis):
                k.setdefault("id", f"k{i + 1}")
            for pg in pages:
                pg["kpis"] = [k["id"] for k in kpis if any(pp.get("dataset") == k.get("dataset") for pp in panels if pp["id"] in pg["panels"])]
        layout_key = "kpi_top" if layout_key == "pages" else layout_key
    if layout_key == "charts":
        kpis = []
    elif layout_key == "dense":
        for pp in panels:
            pp["w"] = 4 if pp["type"] != "table" else 12
    elif layout_key == "hero" and panels:
        panels[0]["w"] = 12; panels[0]["h"] = 2
        for pp in panels[1:]:
            pp["w"] = 6
    if mode == "static":
        filters = []
    panels = _balance(panels)
    plan = {"title": title or _title(vision), "subtitle": vision.get("request", "")[:140] if not title else "", "purpose": PURPOSES[p]["label"], "audience": vision.get("audience") or "",
            "theme": {"preset": theme, "density": PURPOSES[p]["density"]}, "layout": {"columns": 12, "kpi_row": bool(kpis)},
            "interactivity": {"mode": mode, "cross_filter": cross and mode == "interactive", "drill": mode == "interactive", "filters": filters},
            "time": {"column": sug.get("time_column", ""), "grain": "auto", "window": window}, "kpis": kpis, "panels": panels}
    if pages:
        plan["pages"] = pages
    brand = (overrides or {}).pop("brand", None) if isinstance(overrides, dict) else None
    if brand:
        plan["theme"]["palette_from"] = brand.get("palette_from") or brand.get("sources") or []
        for k in ("header_image", "footer_image", "watermark"):
            if brand.get(k):
                plan["theme"][k] = brand[k]
    for k, v in (overrides or {}).items():
        if isinstance(v, dict) and isinstance(plan.get(k), dict):
            plan[k].update(v)
        else:
            plan[k] = v
    return plan


def _balance(panels: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Fill each 12-column row: a panel left alone on the last row is widened so no row ends ragged."""
    rows: List[List[Dict[str, Any]]] = [[]]
    used = 0
    for p in panels:
        w = int(p.get("w") or 6)
        if used + w > 12 and rows[-1]:
            rows.append([]); used = 0
        rows[-1].append(p); used += w
    # a lone pie/doughnut/gauge on the last row: borrow the previous row's last panel so both sit side by side
    if len(rows) >= 2 and len(rows[-1]) == 1 and rows[-1][0].get("type") in ("pie", "doughnut", "gauge", "funnel") and len(rows[-2]) >= 2:
        moved = rows[-2].pop()
        rows[-1].insert(0, moved)
        for p in rows[-1]:
            p["w"] = 6
    for row in rows:
        total = sum(int(p.get("w") or 6) for p in row)
        if row and total < 12:
            extra = 12 - total
            for p in row:
                p["w"] = int(p.get("w") or 6) + extra // len(row)
            row[-1]["w"] += extra - (extra // len(row)) * len(row)
    return [p for row in rows for p in row]


def _title(vision: Dict[str, Any]) -> str:
    req = (vision.get("request") or "").strip()
    m = re.search(r"dashboard (?:for|of|on|about|showing) (.{4,60}?)(?:[.,;]|$)", req, re.I)
    if m:
        return m.group(1).strip().title()[:80]
    ds = vision.get("datasets") or []
    if ds:
        return ds[0]["name"].replace("_", " ").title() + " dashboard"
    return "Dashboard"


# --------------------------------------------------------------------------- #
# Confirmation when the word was not used
# --------------------------------------------------------------------------- #

DASHBOARD_LIKE = [
    (r"\b(one|single) (?:page|screen|view|place)\b.*\b(?:all|every|the key|the main|several|multiple|a few)\b", 3.0), (r"\b(?:all|everything|the key numbers?|the main numbers?) (?:in|on|at) one (?:page|screen|view|place|glance)\b", 3.0),
    (r"\bat a glance\b", 2.0), (r"\b(?:several|multiple|a few|a set of|bunch of) (?:charts|graphs|visuals|panels|tiles|widgets)\b", 2.5), (r"\b(?:kpi|kpis|scorecard|score card|cockpit|control (?:panel|tower)|command cent(?:er|re))\b", 3.0),
    (r"\b(?:monitor|keep an eye on|track|watch)\b.*\b(?:daily|every day|over time|going forward|regularly|each morning)\b", 2.5), (r"\b(?:something|a page|a view) (?:i|we|the team) can (?:keep open|refresh|check (?:daily|every day|each morning)|filter|click (?:through|around))\b", 3.0),
    (r"\boverview (?:page|screen|view)\b", 2.5), (r"\b(?:status|health|ops|operations) (?:page|board|view|screen)\b", 2.5), (r"\b(?:tiles?|widgets?|cards?) (?:for|with|showing)\b", 2.0), (r"\bboard\b", 1.0),
]


BUILD_VERBS = re.compile(r"\b(build|create|make|generate|design|put together|assemble|need|want|give me|i'd like|would like|set ?up|produce|develop|draft|prepare|can you|could you|please)\b")
REFERENCE = re.compile(r"\b(?:on|in|from|of|at|behind|under|the|this|that|our|my|existing|current|old|legacy|tableau|power ?bi|looker) dash-?boards?\b")


def dashboard_signal(low: str) -> Dict[str, Any]:
    """Explicit (the user asks for a dashboard) vs implied (dashboard-like wording without the word) vs none.
    "the number on the dashboard" is a reference to an existing one, not a request."""
    if re.search(r"\bdash-?boards?\b", low):
        if BUILD_VERBS.search(low) or re.match(r"^\s*(?:a |an |new |interactive |static |ops |kpi )*dash-?board\b", low) or not REFERENCE.search(low):
            return {"explicit": True, "score": 10.0, "evidence": ["the word dashboard"]}
        return {"explicit": False, "score": 0.0, "evidence": ["'dashboard' refers to an existing one"], "implied": False, "reference": True}
    total, ev = 0.0, []
    for pat, w in DASHBOARD_LIKE:
        m = re.search(pat, low)
        if m:
            total += w; ev.append(m.group(0)[:40])
    return {"explicit": False, "score": total, "evidence": ev[:4], "implied": total >= 2.5}


def confirm_question(evidence: List[str]) -> Dict[str, Any]:
    return {"id": "dashboard_confirm", "question": "This sounds like a dashboard (several live panels on one page). Is that what you want?",
            "why": "The wording suggests it (" + ", ".join(evidence[:2]) + "); a dashboard is built differently from charts in the chat or a report.",
            "options": [{"text": "Yes, build a dashboard (I will then answer a few design questions)", "recommended": True}, {"text": "No, charts in the chat are enough"}, {"text": "No, make it a report / document instead"}]}


# --------------------------------------------------------------------------- #
# v5.9: feedback interpreter -- plain words about an existing dashboard -> patch ops
# --------------------------------------------------------------------------- #

ORDINALS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5, "sixth": 6, "6th": 6, "seventh": 7, "7th": 7, "eighth": 8, "8th": 8, "ninth": 9, "9th": 9, "tenth": 10, "10th": 10}
TYPE_WORDS = {"pie": "pie", "doughnut": "doughnut", "donut": "doughnut", "table": "table", "heatmap": "heatmap", "heat map": "heatmap", "treemap": "treemap", "scatter": "scatter", "funnel": "funnel", "gauge": "gauge",
              "histogram": "histogram", "boxplot": "boxplot", "box plot": "boxplot", "line chart": "line", "line": "line", "trend": "line", "area chart": "area", "area": "area", "stacked bar": "stacked_bar", "stacked": "stacked_bar",
              "horizontal bar": "horizontal_bar", "bar chart": "bar", "bars": "bar", "bar": "bar", "column chart": "bar", "text": "text", "note": "text"}
STYLE_PHRASES = [(r"\b(data )?labels? (on|shown|visible)|show (the )?(values|numbers|labels)|with values\b", "labels"), (r"\bno legend|hide (the )?legend|remove (the )?legend\b", "no_legend"), (r"\bno grid ?lines?|hide (the )?grid\b", "no_gridlines"),
                 (r"\bhorizontal\b", "horizontal"), (r"\bsmooth(ed)?\b|curved", "smooth"), (r"\bthick(er)? lines?\b", "thick_lines"), (r"\bthin(ner)? lines?\b", "thin_lines"), (r"\bno markers?|no dots\b", "no_markers"),
                 (r"\bpastel\b", "pastel"), (r"\bvivid|bright(er)? colou?rs?\b", "vivid"), (r"\bmonochrome|shades of one colou?r\b", "monochrome"), (r"\bcolou?r ?blind|accessible palette\b", "colorblind"),
                 (r"\bas percent(age)?s?|in percent|percent of total|share of total\b", "percent"), (r"\b(large|big|bigger|larger) fonts?\b", "large_fonts"), (r"\bsorted|ranked\b", "sorted"), (r"\bgradient\b", "gradient")]
PRESET_WORDS = {"presentation": r"\b(presentation|slide|deck)[- ]?(ready|mode|friendly)?\b", "print": r"\bprint[- ]?(ready|friendly|version)\b|\bfor print(ing)?\b", "executive": r"\bexecutive (polish|look|style|version)|\bmake it executive\b|\bfor (the )?(exec|board|leadership)\b",
                "ops": r"\bops (look|style|mode)|operations (look|style)|noc style|control[- ]room\b", "minimal": r"\bminimal(ist)?( look| style)?\b|\bclean(er)? look\b", "mobile": r"\bmobile|phone[- ]friendly|on (my|a) phone\b"}


def _clauses(text: str) -> List[str]:
    t = re.sub(r"\s+", " ", (text or "").strip())
    verbs = r"drop|remove|delete|move|make|add|swap|show|rename|put|use|set|split|merge|format|sort|hide|turn|change|switch|go|undo|revert|tidy|colou?r|bring|take|give|include|default|compare|drill|stack|group|resize|apply|restore|enable|disable|label|number"
    parts = re.split(r"(?:[.;\n]|\bthen\b|,\s*and\b|\band also\b|\balso\b|,\s*(?=(?:" + verbs + r")\b)|\band\s+(?=(?:" + verbs + r")\b))\s*", t)
    return [p.strip(" ,") for p in parts if p and p.strip(" ,")]


def _resolve_panels(clause: str, dash: Dict[str, Any]) -> Tuple[List[str], str]:
    """Panel ids a clause refers to and how they were resolved ('ordinal' | 'type' | 'title' | 'all' | '')."""
    low = clause.lower()
    panels = [p for p in dash.get("panels", [])]
    charts = [p for p in panels if p.get("type") != "text"]
    if re.search(r"\b(all|every|each) (charts?|panels?|graphs?|tiles?|visuals?)\b", low):
        return [p["id"] for p in charts], "all"
    m = re.search(r"\b(?:the )?(" + "|".join(ORDINALS) + r"|last) (?:chart|panel|graph|visual|one|tile)\b", low) or re.search(r"\b(?:chart|panel|graph|visual) ?#?(\d{1,2})\b", low)
    if m:
        word = m.group(1)
        n = len(charts) if word == "last" else (ORDINALS.get(word) or int(word))
        if 1 <= n <= len(charts):
            return [charts[n - 1]["id"]], "ordinal"
    for p in panels:                                             # exact id
        if re.search(r"\b" + re.escape(p["id"]) + r"\b", low):
            return [p["id"]], "id"
    # by title words: the panel whose title shares the most words with the clause
    best, score = None, 0
    cw = set(re.findall(r"[a-z0-9]{3,}", low)) - {"the", "and", "for", "chart", "panel", "graph", "make", "with", "into", "from", "show", "that", "this", "swap", "change", "turn"}
    for p in panels:
        tw = set(re.findall(r"[a-z0-9]{3,}", str(p.get("title") or "").lower()))
        s = len(cw & tw)
        if s > score:
            best, score = p, s
    if best and score >= max(1, min(2, len(set(re.findall(r"[a-z0-9]{3,}", str(best.get("title") or "").lower()))) // 2)):
        return [best["id"]], "title"
    for word, t in sorted(TYPE_WORDS.items(), key=lambda kv: -len(kv[0])):        # "the pie", "the table"
        if re.search(r"\b(?:the |that |this )" + re.escape(word) + r"s?\b", low):
            same = {"pie": ("pie", "doughnut"), "doughnut": ("pie", "doughnut"), "bar": ("bar", "horizontal_bar", "stacked_bar"), "line": ("line", "area")}.get(t, (t,))
            hits = [p["id"] for p in panels if p.get("type") in same]
            if len(hits) == 1:
                return hits, "type"
            if len(hits) > 1:
                return hits, "type_many"
    return [], ""


def _resolve_kpi(clause: str, dash: Dict[str, Any]) -> Optional[str]:
    low = clause.lower()
    kpis = dash.get("kpis", [])
    m = re.search(r"\b(" + "|".join(ORDINALS) + r"|last) (?:kpi|tile|number|metric)\b", low)
    if m:
        n = len(kpis) if m.group(1) == "last" else ORDINALS[m.group(1)]
        if 1 <= n <= len(kpis):
            return kpis[n - 1]["id"]
    best, score = None, 0
    cw = set(re.findall(r"[a-z0-9]{3,}", low))
    for k in kpis:
        tw = set(re.findall(r"[a-z0-9]{3,}", str(k.get("label") or "").lower()) + re.findall(r"[a-z0-9]{3,}", str(k.get("measure") or "").lower().replace("_", " ")))
        s = len(cw & tw)
        if s > score:
            best, score = k, s
    return best["id"] if best and score >= 1 else None


def _column(word: str, columns: List[str]) -> str:
    """The dataset column a phrase names: exact name, then the earliest word / word pair of the phrase that is a
    column, then a substring match; else the phrase itself as an identifier."""
    w = str(word or "").strip().strip("'\"")
    low = w.lower()
    for c in columns or []:
        if c.lower() == low or c.lower().replace("_", " ") == low:
            return c
    toks = re.findall(r"[a-z0-9_]+", low)
    cands = [" ".join(toks[i:i + n]) for n in (2, 1) for i in range(len(toks) - n + 1)]
    best, pos = None, 10 ** 6
    for c in columns or []:
        cl = c.lower().replace("_", " ")
        for n in (2, 1):
            for i in range(len(toks) - n + 1):
                if " ".join(toks[i:i + n]) == cl and i < pos:
                    best, pos = c, i
    if best:
        return best
    for c in columns or []:
        if low in c.lower().replace("_", " ") or c.lower().replace("_", " ") in low:
            return c
    return w.upper().replace(" ", "_")


def interpret_feedback(text: str, dash: Dict[str, Any], columns: Optional[List[str]] = None, images: Optional[List[str]] = None) -> Dict[str, Any]:
    """Plain feedback about an existing dashboard -> ops for spec.apply_ops. Deterministic; what cannot be mapped is
    returned under 'unclear' so the caller (Claude) composes those ops itself or asks."""
    ops: List[Dict[str, Any]] = []
    understood: List[str] = []
    unclear: List[str] = []
    columns = columns or []
    for clause in _clauses(text):
        low = clause.lower()
        before = len(ops)
        # ---- undo / versions
        m = re.search(r"\b(?:go back to|revert to|restore|back to) (?:version |v)(\d+)\b", low)
        if m:
            ops.append({"op": "revert", "version": int(m.group(1))}); understood.append(clause); continue
        if re.search(r"\b(undo|revert that|go back|previous version|as it was)\b", low):
            ops.append({"op": "undo"}); understood.append(clause); continue
        # ---- presets
        for key, pat in PRESET_WORDS.items():
            if re.search(pat, low):
                ops.append({"op": "apply_preset", "preset": key}); break
        if len(ops) > before:
            understood.append(clause); continue
        if re.search(r"\b(tidy|clean(?: it)? up|polish|neaten|straighten)\b", low):
            ops.append({"op": "tidy"}); understood.append(clause); continue
        # ---- mode / theme / density / fonts
        if re.search(r"\bmake it (static|a snapshot|non[- ]interactive|printable)\b|\bstatic (version|dashboard)\b", low):
            ops.append({"op": "set_mode", "mode": "static"})
        elif re.search(r"\bmake it (interactive|live|dynamic)\b|\binteractive (again|version)\b", low):
            ops.append({"op": "set_mode", "mode": "interactive"})
        for preset in ("dark", "minimal", "executive", "paper", "spectrum"):
            if re.search(r"\b(make it |switch to |use |go )?(the )?" + preset + r"( theme| mode| look)?\b", low) and re.search(r"\b(theme|mode|look|make it|switch|go|use)\b", low):
                ops.append({"op": "set_theme", "preset": preset}); break
        if re.search(r"\blight (theme|mode)\b|\bmake it light\b", low):
            ops.append({"op": "set_theme", "preset": "spectrum"})
        if re.search(r"\b(more )?compact|denser|tighter|less (white )?space\b", low):
            ops.append({"op": "set_theme", "density": "compact"})
        elif re.search(r"\bmore (space|spacing|breathing room|air)|roomier|less dense|comfortable\b", low):
            ops.append({"op": "set_theme", "density": "comfortable"})
        if re.search(r"\bsquare corners|sharp corners|no rounded\b", low):
            ops.append({"op": "set_theme", "corners": "square"})
        elif re.search(r"\brounded corners|rounder\b", low):
            ops.append({"op": "set_theme", "corners": "rounded"})
        m = re.search(r"\b(bigger|larger|increase the) (?:fonts?|text|type)\b|\bfonts? (bigger|larger)\b", low)
        if m:
            ops.append({"op": "set_theme", "font_scale": 1.2})
        elif re.search(r"\b(smaller|reduce the) (?:fonts?|text)\b|\bfonts? smaller\b", low):
            ops.append({"op": "set_theme", "font_scale": 0.9})
        if re.search(r"\b(bigger|larger|huge) (numbers|kpis?|tiles?)\b|\bkpis? bigger\b", low):
            ops.append({"op": "set_theme", "kpi_style": "cards", "font_scale": 1.15})
        if re.search(r"\b(plain|flat|simple) (kpis?|tiles?)\b", low):
            ops.append({"op": "set_theme", "kpi_style": "plain"})
        m = re.search(r"\b(?:accent|primary|main|brand) colou?r (?:to |of |= ?)?(#[0-9a-f]{6}|[a-z]+)\b", low) or re.search(r"\buse (#[0-9a-f]{6}) as (?:the )?(?:accent|main colou?r)\b", low)
        if m:
            ops.append({"op": "set_theme", "accent": m.group(1)})
        m = re.search(r"\b(?:palette|colou?rs?) (?:of |in )?(blue|green|purple|orange|teal|grey|gray|spectrum) ?(shades|tones|palette)?\b|\b(blue|green|purple|orange|teal|grey|gray) (shades|tones|palette)\b", low)
        if m and not re.search(r"\b(logo|image|picture|upload)", low):
            ops.append({"op": "set_theme", "palette": (m.group(1) or m.group(3))})
        if re.search(r"\b(colou?rs?|palette) (of|from) (the |this |that |our )?(logo|image|picture|upload|attachment|brand)", low) or re.search(r"\b(brand|match) (?:the |our )?(?:colou?rs|logo)\b", low):
            if images:
                ops.append({"op": "brand", "sources": ",".join(images[:2]), "use": "palette"})
            else:
                unclear.append(clause + " (no image attached: list_documents / list_files for a source, then brand {sources, use: palette})")
        if re.search(r"\b(logo|image|picture) (in|on|to) (the )?(header|top)\b", low):
            if images:
                ops.append({"op": "brand", "sources": images[0], "use": "header", "header_position": "left" if "left" in low else "center" if re.search(r"\bcent(er|re)\b", low) else "right"})
            else:
                unclear.append(clause + " (no image attached)")
        if re.search(r"\b(logo|image|picture) (in|on|to) (the )?footer\b", low):
            if images:
                ops.append({"op": "brand", "sources": images[0], "use": "footer", "footer_position": "right" if "right" in low else "left"})
            else:
                unclear.append(clause + " (no image attached)")
        if re.search(r"\bwater ?mark", low):
            if images:
                ops.append({"op": "brand", "sources": images[0], "use": "watermark"})
            else:
                unclear.append(clause + " (no image attached)")
        if re.search(r"\b(hide|remove|drop|no) (the )?(header|title bar)\b", low):
            ops.append({"op": "set_grid", "header": "none"})
        elif re.search(r"\b(compact|smaller|slim) header\b", low):
            ops.append({"op": "set_grid", "header": "compact"})
        if re.search(r"\b(hide|remove|drop|no) (the )?(sources|data sources|sql|queries)( section| footer)?\b", low):
            ops.append({"op": "set_grid", "sources": False})
        if re.search(r"\bnumber (the )?panels|panel numbers\b", low):
            ops.append({"op": "set_grid", "panel_numbers": True})
        m = re.search(r"\b(one|two|three|four|1|2|3|4) (?:charts?|panels?) (?:per|a|in each|to a) row\b|\b(one|two|three|four|1|2|3|4) per row\b", low)
        if m:
            n = {"one": 1, "two": 2, "three": 3, "four": 4}.get(m.group(1) or m.group(2), None) or int(m.group(1) or m.group(2))
            ops.append({"op": "auto_layout", "per_row": n})
        if re.search(r"\b(taller|shorter) (panels|charts|rows)\b", low):
            ops.append({"op": "set_grid", "row_height": 380 if "taller" in low else 240})
        # ---- filters / time
        m = re.search(r"\badd (?:a |an )?(?:global |date |multi[- ]?select |dropdown )?filter (?:for|on|by) ([a-z0-9_ ]{2,40}?)(?:\s*$|\s+(?:and|with|,))", low)
        if m:
            col = _column(m.group(1), columns)
            ftype = "multiselect" if "multi" in low else "daterange" if re.search(r"\bdate|period|time", m.group(1)) else "select"
            ops.append({"op": "add_filter", "column": col, "type": ftype, "label": col.replace("_", " ").title()})
        m = re.search(r"\b(?:remove|drop|delete) (?:the )?([a-z0-9_ ]{2,40}?) filter\b", low)
        if m:
            ops.append({"op": "remove_filter", "column": _column(m.group(1), columns)})
        m = re.search(r"\bdefault (?:the )?([a-z0-9_ ]{2,40}?) (?:filter )?to ['\"]?([a-z0-9_ -]{1,40}?)['\"]?(?:\s*$|,)", low)
        if m:
            ops.append({"op": "set_default_filter", "column": _column(m.group(1), columns), "value": m.group(2).upper() if m.group(2).islower() and len(m.group(2)) <= 12 else m.group(2)})
        if re.search(r"\b(no|remove|drop|without) (the )?(cross[- ]?filter(ing)?|click[- ]to[- ]filter)\b", low):
            ops.append({"op": "set_interactivity", "cross_filter": False})
        elif re.search(r"\b(enable|turn on|add) (the )?cross[- ]?filter(ing)?\b", low):
            ops.append({"op": "set_interactivity", "cross_filter": True})
        if re.search(r"\b(no|remove|drop|without) (the )?drill(ing| ?down|[- ]?through)?\b", low):
            ops.append({"op": "set_interactivity", "drill": False})
        m = re.search(r"\b(last|past|previous) (\d{1,3}) (day|week|month|quarter|year)s?\b", low)
        if m:
            ops.append({"op": "set_window", "window": f"last {m.group(2)} {m.group(3)}{'s' if int(m.group(2)) != 1 else ''}"})
        elif re.search(r"\b(year to date|ytd)\b", low):
            ops.append({"op": "set_window", "window": "year to date"})
        m = re.search(r"\b(daily|weekly|monthly|quarterly|yearly|by day|by week|by month|by quarter|by year|per day|per week|per month)\b(?: grain| granularity| buckets)?", low)
        if m and re.search(r"\b(grain|granularity|buckets|aggregate|roll ?up|switch|make|show|instead)\b", low):
            g = {"daily": "day", "weekly": "week", "monthly": "month", "quarterly": "quarter", "yearly": "year"}.get(m.group(1), m.group(1).split()[-1])
            ops.append({"op": "set_window", "grain": g})
        # ---- pages
        if re.search(r"\b(merge|combine|compress|collapse) (the )?(pages|tabs)\b|\b(one|single) page\b", low):
            ops.append({"op": "merge_pages"})
        m = re.search(r"\bsplit (?:it |the dashboard |into pages )?(?:by|per) (dataset|type|chart type|source)\b", low) or re.search(r"\b(?:one|a) (?:page|tab) per (dataset|type|chart type|source)\b", low)
        if m:
            ops.append({"op": "split_pages", "by": "type" if "type" in m.group(1) else "dataset"})
        m = re.search(r"\b(?:split|pages? of|tabs? of) (?:into )?(?:groups? of |every )?(\d) (?:panels|charts)\b", low)
        if m:
            ops.append({"op": "split_pages", "by": f"count:{m.group(1)}"})
        # ---- KPIs
        if re.search(r"\badd (?:a |an )?(?:kpi|tile|headline number|big number) (?:for|of|on) ([a-z0-9_ ]{2,40})", low):
            mk = re.search(r"\badd (?:a |an )?(?:kpi|tile|headline number|big number) (?:for|of|on) ([a-z0-9_ ]{2,40}?)(?:\s*$|,| with| from)", low)
            meas = _column(mk.group(1), columns)
            ds = next((p.get("dataset") for p in dash.get("panels", []) if p.get("dataset")), "")
            ops.append({"op": "add_kpi", "label": meas.replace("_", " ").title(), "dataset": ds, "measure": meas, "agg": "avg" if re.search(r"rate|pct|percent|avg|score", meas, re.I) else "sum"})
        m = re.search(r"\b(?:remove|drop|delete|hide) (?:the )?([a-z0-9_ ]{2,40}?) (?:kpi|tile|number)\b", low)
        if m:
            kid = _resolve_kpi(m.group(1), dash)
            if kid:
                ops.append({"op": "remove_kpi", "id": kid})
            else:
                unclear.append(clause + " (which KPI?)")
        m = re.search(r"\btarget (?:of |= ?|at )?([\d.,]+[kmb]?)\b", low)
        if m and re.search(r"\b(kpi|tile|number|metric)\b", low) and not re.search(r"\b(line|chart|panel|graph)\b", low):
            kid = _resolve_kpi(clause, dash)
            if kid:
                ops.append({"op": "set_kpi_target", "id": kid, "target": _numword(m.group(1))})
            else:
                unclear.append(clause + " (which KPI?)")
        # ---- panels: remove / add / type / move / size / look / annotations / compare / drill / format / title
        pids, how = _resolve_panels(clause, dash)
        wants_panel = bool(re.search(r"\b(chart|panel|graph|visual|pie|table|heatmap|treemap|scatter|line|bar|area|gauge|funnel|histogram|boxplot)\b", low))
        if re.search(r"\b(remove|drop|delete|get rid of|take out|hide)\b", low) and wants_panel and not re.search(r"\b(filter|kpi|tile|legend|grid|header|sources|cross)\b", low):
            if pids:
                for pid in pids:
                    ops.append({"op": "remove_panel", "id": pid})
            else:
                unclear.append(clause + " (which panel? say its number, title or type)")
        m = re.search(r"\badd (?:a |an )?(?:new )?(pie|doughnut|donut|table|heatmap|treemap|scatter|funnel|gauge|histogram|boxplot|line|area|stacked bar|horizontal bar|bar|text|note)(?: chart| panel| graph)?(?: (?:of|for|showing|with) ([a-z0-9_ ]{2,60}?))?(?: by ([a-z0-9_ ]{2,40}?))?(?:\s*$|,| at| on the| to the)", low)
        if m and not re.search(r"\bfilter|kpi|tile|target line|average line|reference line\b", low):
            t = TYPE_WORDS.get(m.group(1), m.group(1))
            ds = next((p.get("dataset") for p in dash.get("panels", []) if p.get("dataset")), "")
            if t == "text":
                ops.append({"op": "add_text", "title": "", "text": m.group(2) or "", "w": 12})
            elif t == "table":
                ops.append({"op": "add_table", "dataset": ds, "title": f"Detail: {ds}" if ds else "Detail"})
            else:
                y = _column(m.group(2), columns) if m.group(2) else ""
                x = _column(m.group(3), columns) if m.group(3) else ""
                if ds and (y or x):
                    ops.append({"op": "add_panel", "type": t, "title": (f"{y.replace('_', ' ').title()}" if y else "Rows") + (f" by {x.replace('_', ' ').title()}" if x else ""), "dataset": ds, "x": x, "y": [y] if y else [], "w": 6})
                else:
                    unclear.append(clause + " (say the measure and the dimension, e.g. 'revenue by region')")
        m = (re.search(r"\b(?:swap|change|turn|convert|make|switch)\b.*?\b(?:to|into|for|as) (?:a |an )?(pie|doughnut|donut|table|heatmap|heat map|treemap|scatter|funnel|gauge|histogram|boxplot|box plot|line chart|line|area chart|area|stacked bar|horizontal bar|bar chart|bars|bar)\b(?: (?:by|per|over) ([a-z0-9_ ]{2,40}?))?(?:\s*$|,)", low)
             or re.search(r"\bmake\b.*?\b(?:a|an) (pie|doughnut|donut|table|heatmap|heat map|treemap|scatter|funnel|gauge|histogram|boxplot|box plot|line|area|stacked bar|horizontal bar|bar)(?: chart| graph)?(?: (?:by|per|over) ([a-z0-9_ ]{2,40}?))?(?:\s*$|,)", low))
        if m and pids and not re.search(r"\badd (a|an)\b", low):
            t = TYPE_WORDS.get(m.group(1), m.group(1))
            op = {"op": "set_panel_type", "ids": pids, "type": t}
            if m.group(2):
                word = m.group(2).strip()
                if word in ("month", "week", "day", "quarter", "year", "months", "weeks", "days", "quarters", "years"):
                    tcol = (dash.get("time") or {}).get("column") or next((c for c in columns if TIME_HINT.search(c)), "")
                    cur = next((p_ for p_ in dash.get("panels", []) if p_["id"] == pids[0]), {})
                    if tcol:
                        op["x"] = tcol
                        if t == "heatmap":
                            op["y_dim"] = cur.get("x") if cur.get("x") and cur.get("x") != tcol else cur.get("series_by") or ""
                    ops.append({"op": "set_window", "grain": word.rstrip("s")})
                else:
                    col = _column(word, columns)
                    if t == "heatmap":
                        op["y_dim"] = col
                    else:
                        op["x"] = col
            ops.append(op)
        if re.search(r"\bhero|full width|span the (whole|full) width|across the top|make .* the main chart\b", low) and pids:
            ops.append({"op": "hero", "id": pids[0]})
        elif re.search(r"\b(wider|bigger|larger)\b", low) and pids and wants_panel and not re.search(r"\bfonts?|numbers|kpis?\b", low):
            ops.append({"op": "resize_panel", "id": pids[0], "w": 12 if re.search(r"\bfull\b", low) else 8})
        elif re.search(r"\b(narrower|smaller|half width)\b", low) and pids and wants_panel and not re.search(r"\bfonts?\b", low):
            ops.append({"op": "resize_panel", "id": pids[0], "w": 4 if "third" in low else 6})
        if re.search(r"\btaller\b", low) and pids:
            ops.append({"op": "resize_panel", "id": pids[0], "h": 2})
        m = re.search(r"\bmove\b.*\b(to the (top|end|bottom|first|last)|first|last|up|down)\b", low)
        if m and pids and wants_panel:
            where = m.group(2) or m.group(1)
            ops.append({"op": "move_panel", "id": pids[0], "to": "top" if where in ("top", "first", "up") else "end"})
        m = re.search(r"\bmove\b.*\b(after|before|next to|beside) (?:the )?(.+?)(?:\s*$|,)", low)
        if m and pids and wants_panel and not re.search(r"\b(to the (top|end|bottom))\b", low):
            others, _ = _resolve_panels(m.group(2) + " chart", dash)
            others = [o for o in others if o not in pids]
            if others:
                ops.append({"op": "move_panel", "id": pids[0], ("before" if m.group(1) == "before" else "after"): others[0]})
        m = re.search(r"\bswap\b.*\b(?:with|and)\b", low)
        if m and len(pids) >= 2 and not re.search(r"\b(to|into|for) (a|an)\b", low):
            ops.append({"op": "swap_panels", "a": pids[0], "b": pids[1]})
        words = [w for pat, w in STYLE_PHRASES if re.search(pat, low)]
        if words:
            ops.append({"op": "set_panel_look", "ids": pids or "all", "style": words})
        m = re.search(r"\blegend (?:at the |to the |on the |at |to |on )?(top|bottom|left|right)\b", low)
        if m:
            ops.append({"op": "set_panel_look", "ids": pids or "all", "legend": {"position": m.group(1)}})
        m = re.search(r"\b(?:add |draw |show |put )?(?:a |the )?(target|goal|threshold|reference|budget|limit|average|avg|mean|median) (?:line )?(?:at |of |= ?)?([\d.,]+[kmb]?)?\b", low)
        if m and re.search(r"\b(line|band)\b", low) and pids:
            kind = m.group(1)
            label = {"average": "Average", "avg": "Average", "mean": "Average", "median": "Median"}.get(kind, kind.title())
            if kind in ("average", "avg", "mean", "median"):
                ops.append({"op": "annotate", "ids": pids, "type": "line", "stat": "avg" if kind != "median" else "median", "label": label})
            elif m.group(2):
                ops.append({"op": "annotate", "ids": pids, "type": "line", "value": _numword(m.group(2)), "label": label})
            else:
                unclear.append(clause + " (at which value?)")
        m = re.search(r"\b(?:band|range|zone) (?:from |between )?([\d.,]+[kmb]?) (?:to|and|-) ([\d.,]+[kmb]?)\b", low)
        if m and pids:
            ops.append({"op": "annotate", "ids": pids, "type": "band", "from": _numword(m.group(1)), "to": _numword(m.group(2)), "label": "range"})
        if re.search(r"\b(remove|clear|drop) (the )?(annotations?|reference lines?|target lines?|lines? and bands?)\b", low) and pids:
            ops.append({"op": "remove_annotations", "ids": pids})
        if re.search(r"\b(compare|comparison) (with|to|against) (the )?(previous|prior|last) (period|month|week|year)|\bprevious[- ]period (overlay|comparison|line)|\bvs\.? (previous|prior|last) (period|month|year)\b|\bperiod[- ]over[- ]period\b|\b(show|overlay|add) (the )?(previous|prior|last) (period|month|week|year)\b", low):
            ops.append({"op": "set_compare", "compare": "previous_period", **({"ids": pids} if pids else {})})
        elif re.search(r"\b(no|remove|drop) (the )?(previous[- ]period|comparison) (line|overlay)?\b", low):
            ops.append({"op": "set_compare", "compare": "none", **({"ids": pids} if pids else {})})
        m = re.search(r"\bdrill(?:[- ]?down|[- ]?through)? (?:from |into |by |path |hierarchy )?(.+?)(?: (?:on|in|for) (?:the )?[a-z0-9_ ]*?(?:chart|panel|graph)\b|\s*$|,)", low)
        if m and pids and not re.search(r"\b(no|remove|drop|without) (the )?drill", low):
            parts = [x.strip() for x in re.split(r"\b(?:then|to|into|and)\b|>|->|,", m.group(1)) if x.strip()]
            path = [_column(x, columns) for x in parts][:4]
            if path:
                ops.append({"op": "set_drill", "ids": pids, "path": path})
        m = re.search(r"\b(?:format(?:ted)?|show(?:n)?|display(?:ed)?) (?:it |them |the numbers |the values )?(?:as|in) (percent(?:age)?s?|currency|dollars|compact|short form|thousands|decimals?|whole numbers)\b|\b(?:as|in) (percent(?:age)?s?|dollars|currency)\b", low)
        if m:
            w = (m.group(1) or m.group(2))
            fmt = "percent" if w.startswith("percent") else "currency" if w in ("currency", "dollars") else "compact" if w in ("compact", "short form", "thousands") else "decimal" if w.startswith("decimal") else "number"
            kid = _resolve_kpi(clause, dash) if re.search(r"\b(kpi|tile|headline)\b", low) else None
            if kid:
                ops.append({"op": "update_kpi", "id": kid, "format": fmt})
            else:
                ops.append({"op": "set_format", "format": fmt, **({"ids": pids} if pids else {}), "kpis": not pids})
        m = re.search(r"\b(\d) decimals?\b", low)
        if m:
            ops.append({"op": "set_format", "decimals": int(m.group(1)), **({"ids": pids} if pids else {})})
        m = re.search(r"\btop (\d{1,3})\b", low)
        if m and pids:
            ops.append({"op": "set_panel_dimension", "ids": pids, "limit": int(m.group(1)), "sort": "value_desc"})
        if re.search(r"\bsort(?:ed)? (?:by|on) (?:value|size|amount|largest|biggest)\b|\blargest first\b", low) and pids:
            ops.append({"op": "set_panel_dimension", "ids": pids, "sort": "value_desc"})
        elif re.search(r"\bsort(?:ed)? (?:by|on) (?:name|label|category|alphabet)|\balphabetical(?:ly)?\b|\bin (?:date|time) order\b", low) and pids:
            ops.append({"op": "set_panel_dimension", "ids": pids, "sort": "x"})
        m = re.search(r"\b(?:rename|retitle|call|title|name)\b.*?\b(?:to|as|it) ['\"“]([^'\"”]{2,80})['\"”]", clause, re.I)
        if m:
            if pids and wants_panel:
                ops.append({"op": "set_panel_note", "ids": pids, "title": m.group(1)})
            elif re.search(r"\b(dashboard|page title|the title)\b", low) and not pids:
                ops.append({"op": "set", "title": m.group(1)})
            elif pids:
                ops.append({"op": "set_panel_note", "ids": pids, "title": m.group(1)})
        m = re.search(r"\b(?:subtitle|caption|note)\b.*?['\"“]([^'\"”]{2,160})['\"”]", clause, re.I)
        if m and pids:
            ops.append({"op": "set_panel_note", "ids": pids, "subtitle" if "subtitle" in low or "caption" in low else "note": m.group(1)})
        if re.search(r"\b(colou?r|flag|highlight) (the )?(negatives?|negative values|declines?|drops?) (in )?red\b|\bred for negatives?\b|\bcolou?r by sign\b", low):
            for i_ in (pids or [p["id"] for p in dash.get("panels", []) if p.get("type") in ("bar", "horizontal_bar", "table")]):
                ops.append({"op": "update_panel", "id": i_, "color_by_sign": True})
        if re.search(r"\b(heat ?map|colou?r[- ]scale|conditional format(?:ting)?|shade) (the )?(table|cells|columns|values)\b|\btable (with )?heat\b", low):
            tabs = [p["id"] for p in dash.get("panels", []) if p.get("type") == "table"]
            for i_ in (pids if pids and all(any(p["id"] == x and p["type"] == "table" for p in dash.get("panels", [])) for x in pids) else tabs):
                ops.append({"op": "update_panel", "id": i_, "heat": True})
        if re.search(r"\b(totals?|sum) row\b|\bwith totals\b|\badd totals\b", low):
            for i_ in (pids or [p["id"] for p in dash.get("panels", []) if p.get("type") == "table"]):
                ops.append({"op": "update_panel", "id": i_, "totals": True})
        if re.search(r"\b(highlights?|insights?|key takeaways?|findings|summary panel|what stands out)\b", low) and re.search(r"\b(add|include|put|with|show|give)\b", low):
            ops.append({"op": "add_highlights"})
        m = re.search(r"\b(?:change|set|switch|use) (?:the )?(?:measure|metric|value) (?:of .*? )?(?:to|=) ([a-z0-9_ ]{2,40}?)(?:\s*$|,)", low) or re.search(r"\bshow ([a-z0-9_ ]{2,40}?) instead(?: of [a-z0-9_ ]{2,40})?\b", low)
        if m and pids and not re.search(r"\b(by|per|it|them)\b", m.group(1)):
            ops.append({"op": "set_panel_measure", "ids": pids, "y": [_column(m.group(1), columns)]})
        m = re.search(r"\b(?:by|per|split by|broken down by|grouped by|coloured by|colored by) ([a-z0-9_ ]{2,40}?)(?: instead(?: of [a-z0-9_ ]{2,40})?)?(?=\s+(?:on|in|for)\b|\s*$|,)", low)
        if m and pids and not any(o.get("op") in ("set_panel_type", "add_panel", "set_drill", "add_filter") and set(o.get("ids") or [o.get("id")]) & set(pids) for o in ops[before:]):
            col = _column(m.group(1), columns)
            if re.search(r"\b(coloured by|colored by|split by|series by|stack(?:ed)? by)\b", low):
                ops.append({"op": "set_panel_dimension", "ids": pids, "series_by": col})
            elif re.search(r"\b(by|per|broken down by|grouped by)\b", low) and re.search(r"\b(instead|rather|change|switch|make|show|group|break)\b", low):
                ops.append({"op": "set_panel_dimension", "ids": pids, "x": col})
        if len(ops) == before:
            if any(u.startswith(clause) for u in unclear):
                pass
            elif how == "type_many" or (wants_panel and not pids and re.search(r"\b(the|that|this) (chart|panel|graph)\b", low)):
                unclear.append(clause + " (which panel? several match -- say its number or title)")
            else:
                unclear.append(clause)
        else:
            understood.append(clause)
    # de-duplicate identical ops
    seen = set(); uniq = []
    for o in ops:
        key = json.dumps(o, sort_keys=True, default=str)
        if key not in seen:
            seen.add(key); uniq.append(o)
    return {"ops": uniq, "understood": understood, "unclear": unclear}


def _numword(s: str) -> float:
    s = str(s).lower().replace(",", "")
    mult = 1000 if s.endswith("k") else 1_000_000 if s.endswith("m") else 1_000_000_000 if s.endswith("b") else 1
    try:
        return float(s.rstrip("kmb")) * mult
    except ValueError:
        return 0.0
