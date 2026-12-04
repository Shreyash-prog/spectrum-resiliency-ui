"""
recommend_visuals: data-driven chart proposals for a dataset (used when the user leaves the "how" open).

Looks at the dataset profile (types, distinct counts, nulls) and proposes 1-3 chart specs with a reason each,
following the form rules in playbooks.visual_choice: time -> line, few categories -> bar, two dims x measure ->
heatmap, two measures -> scatter, parts of a whole -> stacked bar / treemap, one row of KPIs -> kpis. Every proposal
is a ready {"dataset", "x", "y", ...} spec that render_chart / add_chart accept (aggregating first when needed).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from . import datasets

TIME_HINT = re.compile(r"(date|_dt$|_dt_|time|month|week|year|quarter|period|day|snapshot)", re.I)
ID_HINT = re.compile(r"(_id$|_key$|_nbr$|_no$|number|^id$|_cd$|_code$)", re.I)


def recommend(user_id: int, conversation_id: int, name: str, max_charts: int = 3) -> Dict[str, Any]:
    meta = datasets.get_meta(user_id, conversation_id, name)
    if not meta:
        return {"error": f"No dataset named {name!r} in this conversation"}
    cols = meta["columns"]; types = meta.get("types", []); stats = {s["name"]: s for s in meta.get("stats", [])}
    n = int(meta.get("row_count", 0))
    kinds: Dict[str, str] = {}
    for c, t in zip(cols, types):
        tl = (t or "").upper(); st = stats.get(c, {})
        distinct = st.get("distinct") or 0
        if "DATE" in tl or "TIME" in tl or (TIME_HINT.search(c) and distinct > 1 and "VARCHAR" in tl and _looks_temporal(st)):
            kinds[c] = "time"
        elif any(k in tl for k in ("INT", "DECIMAL", "DOUBLE", "FLOAT", "NUMERIC", "HUGEINT")):
            kinds[c] = "id" if (ID_HINT.search(c) and distinct > max(20, n * 0.5)) else ("flag" if distinct <= 2 else "measure")
        else:
            kinds[c] = "category" if distinct <= max(2, min(60, n)) else ("text_id" if distinct > n * 0.8 else "category_many")
    times = [c for c in cols if kinds[c] == "time"]
    cats = sorted([c for c in cols if kinds[c] == "category"], key=lambda c: stats.get(c, {}).get("distinct") or 0)
    measures = [c for c in cols if kinds[c] == "measure"]
    flags = [c for c in cols if kinds[c] == "flag"]
    props: List[Dict[str, Any]] = []

    def add(spec: Dict[str, Any], why: str, agg: Optional[str] = None) -> None:
        if len(props) < max_charts:
            props.append({"spec": {"dataset": meta["name"], **spec}, "why": why, **({"aggregate_first": agg} if agg else {})})

    small = n <= 2000
    if times and measures:
        t = times[0]; m = measures[0]
        if cats and (stats.get(cats[0], {}).get("distinct") or 0) <= 6 and small:
            add({"type": "line", "title": f"{_nice(m)} over {_nice(t)} by {_nice(cats[0])}", "x": t, "y": m, "series_by": cats[0], "y_label": _nice(m)},
                f"{t} is temporal and {cats[0]} has few values: one line per {cats[0]} shows the trend and the mix.")
        else:
            add({"type": "line", "title": f"{_nice(m)} over {_nice(t)}", "x": t, "y": m, "y_label": _nice(m)},
                f"{t} is temporal: a line shows how {m} moves over time." if small else
                f"{t} is temporal; aggregate to one row per period first (analyze: GROUP BY date_trunc('month', {t})).",
                None if small else f"SELECT date_trunc('month', CAST(\"{t}\" AS TIMESTAMP)) AS period, SUM(\"{m}\") AS \"{m}\" FROM {meta['name']} GROUP BY 1 ORDER BY 1")
    if cats and measures:
        c = cats[0]; m = measures[0]; d = stats.get(c, {}).get("distinct") or 0
        if d <= 12:
            add({"type": "horizontal_bar" if _long_labels(stats.get(c)) else "bar", "title": f"{_nice(m)} by {_nice(c)}", "x": c, "y": m, "y_label": _nice(m)},
                f"{c} has {d} values: a bar per value ranks them; sorted bars read fastest.",
                f"SELECT \"{c}\", SUM(\"{m}\") AS \"{m}\" FROM {meta['name']} GROUP BY 1 ORDER BY 2 DESC" if n > d else None)
        elif d <= 60:
            add({"type": "treemap", "title": f"Share of {_nice(m)} by {_nice(c)}", "x": c, "y": m},
                f"{c} has {d} values: a treemap shows the big ones and folds the long tail.",
                f"SELECT \"{c}\", SUM(\"{m}\") AS \"{m}\" FROM {meta['name']} GROUP BY 1 ORDER BY 2 DESC")
        if len(cats) >= 2 and len(props) < max_charts:
            c2 = cats[1]; d2 = stats.get(c2, {}).get("distinct") or 0
            if d <= 12 and d2 <= 12:
                add({"type": "stacked_bar", "title": f"{_nice(m)} by {_nice(c)} and {_nice(c2)}", "x": c, "y": m, "series_by": c2},
                    f"Two short categorical columns ({c}, {c2}): stacked bars show the split inside each {c}.",
                    f"SELECT \"{c}\", \"{c2}\", SUM(\"{m}\") AS \"{m}\" FROM {meta['name']} GROUP BY 1, 2")
            elif d <= 30 and d2 <= 30:
                add({"type": "heatmap", "title": f"{_nice(m)} by {_nice(c)} × {_nice(c2)}", "x": c, "y": m, "series_by": c2},
                    f"Two categorical dimensions with up to 30 values each: a heatmap shows where {m} concentrates.",
                    f"SELECT \"{c}\", \"{c2}\", SUM(\"{m}\") AS \"{m}\" FROM {meta['name']} GROUP BY 1, 2")
    if len(measures) >= 2 and len(props) < max_charts and small:
        add({"type": "scatter", "title": f"{_nice(measures[0])} vs {_nice(measures[1])}", "x": measures[0], "y": measures[1], "x_label": _nice(measures[0]), "y_label": _nice(measures[1])},
            f"Two numeric measures: a scatter shows whether {measures[1]} moves with {measures[0]}.")
    if measures and not props:
        m = measures[0]
        add({"type": "histogram", "title": f"Distribution of {_nice(m)}", "x": m, "y": m, "bins": 20},
            f"Only numeric columns: a histogram shows how {m} is distributed.")
    if not props and cats:
        c = cats[0]
        add({"type": "bar", "title": f"Rows by {_nice(c)}", "x": c, "y": "n"}, f"Count rows per {c}.", f"SELECT \"{c}\", COUNT(*) AS n FROM {meta['name']} GROUP BY 1 ORDER BY 2 DESC")
    return {"dataset": meta["name"], "rows": n, "column_roles": kinds, "recommendations": props,
            "note": "Specs with aggregate_first need an analyze step with that SQL (name the result and chart it); "
                    "the others can go straight to render_chart. Adjust titles to the question being answered."}


def _looks_temporal(st: Dict[str, Any]) -> bool:
    for v, _ in st.get("top_values", [])[:3]:
        if re.match(r"^\d{4}-\d{2}(-\d{2})?|^\d{4}Q[1-4]|^\d{4}[/-]\d{2}$", str(v)):
            return True
    return False


def _long_labels(st: Optional[Dict[str, Any]]) -> bool:
    if not st:
        return False
    return any(len(str(v)) > 14 for v, _ in st.get("top_values", [])[:8])


def _nice(c: str) -> str:
    return re.sub(r"_+", " ", c).strip().lower().capitalize()
