"""
The dashboard contract: the model both engines speak, its normalisation, the patch operations the feedback loop
applies, versions and storage.

Dashboard model (stored as <uploads_dir>/u<user>/c<conversation>/dashboards/<id>.json)
{
  "dashboard_id": 3, "version": 2, "title": "...", "subtitle": "...", "purpose": "...", "audience": "...",
  "status": "DRAFT" | "BUILT",
  "theme": {"preset": "spectrum|dark|minimal|executive|paper", "accent": "#0076BC", "palette": "spectrum|blue|green|...|[hex..]",
            "font": "", "density": "comfortable|compact", "logo": "doc:3"|"file:12"|null, "corners": "rounded|square"},
  "layout": {"columns": 12, "kpi_row": true, "row_height": 300, "header": "full|compact|none", "footer": true, "order": "as_listed"},
  "interactivity": {"mode": "interactive|static", "cross_filter": true, "drill": true, "export": true, "theme_toggle": true,
                    "filters": [{"id": "f1", "label": "Region", "column": "REGION", "type": "select|multiselect|daterange|search|range",
                                 "dataset": "", "default": null, "apply_to": "all"}]},
  "time": {"column": "LOAD_DT", "grain": "day|week|month|quarter|year", "window": "last 90 days"},
  "kpis": [{"id": "k1", "label": "Orders", "dataset": "orders", "measure": "ORDERS", "agg": "sum|count|count_distinct|avg|min|max|last",
            "format": "number|compact|percent|currency|decimal", "compare": "previous_period|first_period|target|none", "target": 0,
            "time_column": "", "good_when": "up|down|none", "sparkline": true, "note": ""}],
  "panels": [{"id": "p1", "title": "...", "subtitle": "", "type": "bar|horizontal_bar|stacked_bar|line|area|pie|doughnut|heatmap|treemap|scatter|funnel|table|text|histogram",
              "dataset": "orders", "x": "ORDER_MONTH", "y": ["ORDERS"], "series_by": "CHANNEL", "agg": "sum", "sort": "x|value_desc|value_asc",
              "limit": 0, "w": 6, "h": 1, "chart": {... extra render_chart keys: style, colors, legend, ...}, "note": "", "text": "",
              "columns": [..] (table), "cross_filter_dim": "CHANNEL", "filters_apply": true}],
  "notes": "", "sources": [query ids], "history": [{"version", "at", "change"}], "handoffs": [{"version", "at", "issues": [...], "panels": n}],
  "builds": [{"version", "at", "file": {...}, "warnings": [...]}]
}
"""
from __future__ import annotations

import copy
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..config import get_config

PANEL_TYPES = ("bar", "horizontal_bar", "stacked_bar", "line", "area", "pie", "doughnut", "heatmap", "treemap", "scatter", "funnel",
               "table", "text", "histogram", "gauge", "boxplot")
AGGS = ("sum", "count", "count_distinct", "avg", "min", "max", "last", "none")
KPI_FORMATS = ("number", "compact", "percent", "currency", "decimal", "duration")
FILTER_TYPES = ("select", "multiselect", "daterange", "search", "range")
THEME_PRESETS = ("spectrum", "dark", "minimal", "executive", "paper")
GRAINS = ("day", "week", "month", "quarter", "year", "auto")
MAX_PANELS = 24
MAX_KPIS = 10
MAX_FILTERS = 8
KPI_STYLES = ("cards", "plain", "accent", "bars")
ANNOTATION_TYPES = ("line", "band", "point")
PANEL_FORMATS = ("number", "compact", "percent", "currency", "decimal", "duration")
TYPE_ALIASES = {"column": "bar", "bars": "bar", "hbar": "horizontal_bar", "stacked": "stacked_bar", "stacked_column": "stacked_bar", "lines": "line", "trend": "line",
                "areachart": "area", "donut": "doughnut", "pie_chart": "pie", "heat_map": "heatmap", "tree_map": "treemap", "xy": "scatter", "grid": "table", "datatable": "table",
                "markdown": "text", "note": "text", "kpi": "gauge", "number": "gauge", "box": "boxplot", "hist": "histogram"}


class DashboardError(ValueError):
    pass


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #

def _dir(user_id: int, conversation_id: int) -> Path:
    d = get_config().uploads_dir / f"u{user_id}" / f"c{conversation_id}" / "dashboards"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def _path(user_id: int, conversation_id: int, dashboard_id: int) -> Path:
    return _dir(user_id, conversation_id) / f"{int(dashboard_id)}.json"


def new_id(user_id: int, conversation_id: int) -> int:
    ids = [int(p.stem) for p in _dir(user_id, conversation_id).glob("*.json") if p.stem.isdigit()]
    return (max(ids) + 1) if ids else 1


def save(user_id: int, conversation_id: int, dash: Dict[str, Any]) -> None:
    dash["updated_at"] = time.time()
    path = _path(user_id, conversation_id, dash["dashboard_id"])
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(dash, fh, default=str, ensure_ascii=False)
    os.replace(tmp, path)
    # keep the previous versions for "go back to version 2"
    vdir = path.parent / f"{dash['dashboard_id']}_versions"
    vdir.mkdir(exist_ok=True, mode=0o700)
    (vdir / f"v{dash['version']}.json").write_text(json.dumps(dash, default=str, ensure_ascii=False), encoding="utf-8")


def load(user_id: int, conversation_id: int, dashboard_id: int, version: Optional[int] = None) -> Dict[str, Any]:
    path = _path(user_id, conversation_id, dashboard_id)
    if version:
        path = path.parent / f"{int(dashboard_id)}_versions" / f"v{int(version)}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise DashboardError(f"No dashboard with id {dashboard_id}" + (f" version {version}" if version else "") + " in this conversation (plan_dashboard first)")


def list_for_conversation(user_id: int, conversation_id: int) -> List[Dict[str, Any]]:
    out = []
    d = get_config().uploads_dir / f"u{user_id}" / f"c{conversation_id}" / "dashboards"
    if not d.exists():
        return out
    for p in sorted(d.glob("*.json"), key=lambda x: x.stat().st_mtime):
        try:
            out.append(outline(json.loads(p.read_text(encoding="utf-8"))))
        except (OSError, json.JSONDecodeError):
            continue
    return out


def list_for_user(user_id: int) -> List[Dict[str, Any]]:
    out = []
    base = get_config().uploads_dir / f"u{user_id}"
    if not base.exists():
        return out
    for p in base.glob("c*/dashboards/*.json"):
        try:
            dash = json.loads(p.read_text(encoding="utf-8"))
            o = outline(dash)
            o["conversation_id"] = int(p.parent.parent.name[1:])
            out.append(o)
        except (OSError, json.JSONDecodeError, ValueError):
            continue
    return sorted(out, key=lambda o: o.get("updated_at") or 0, reverse=True)


# --------------------------------------------------------------------------- #
# Normalisation (what the planner writes, what the handoff reads)
# --------------------------------------------------------------------------- #

def _color(v: Any, default: str) -> str:
    from ..render import theme as _theme
    return _theme.color(v, default)


def _str(v: Any, n: int = 200) -> str:
    return str(v or "").strip()[:n]


def _list(v: Any) -> List[Any]:
    if v is None or v == "":
        return []
    if isinstance(v, str):
        s = v.strip()
        if s.startswith("["):
            try:
                v = json.loads(s)
            except json.JSONDecodeError:
                v = [x.strip() for x in s.strip("[]").split(",")]
        else:
            v = [x.strip() for x in s.split(",")]
    return [x for x in (v if isinstance(v, list) else [v]) if x not in (None, "")]


def normalize(raw: Any, existing: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Validate + fill defaults. `existing` keeps ids/history when a plan is replaced wholesale."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise DashboardError(f"dashboard spec is not valid JSON: {exc}")
    if not isinstance(raw, dict):
        raise DashboardError("dashboard spec must be a JSON object")
    d: Dict[str, Any] = {}
    d["title"] = _str(raw.get("title") or (existing or {}).get("title"), 160)
    if not d["title"]:
        raise DashboardError("title is required")
    d["subtitle"] = _str(raw.get("subtitle"), 240)
    d["purpose"] = _str(raw.get("purpose"), 600)
    d["audience"] = _str(raw.get("audience"), 200)
    d["notes"] = _str(raw.get("notes"), 2000)
    d["theme"] = _theme(raw.get("theme") or {})
    d["layout"] = _layout(raw.get("layout") or {})
    d["interactivity"] = _interactivity(raw.get("interactivity") or {}, raw)
    d["time"] = _time(raw.get("time") or {})
    kpis = raw.get("kpis") or []
    if isinstance(kpis, str):
        kpis = _list(kpis)
    d["kpis"] = [_kpi(k, i) for i, k in enumerate(kpis[:MAX_KPIS]) if isinstance(k, dict)]
    panels = raw.get("panels") or raw.get("charts") or []
    if isinstance(panels, str):
        panels = _list(panels)
    d["panels"] = [_panel(p, i) for i, p in enumerate(panels[:MAX_PANELS]) if isinstance(p, dict)]
    if not d["panels"] and not d["kpis"]:
        raise DashboardError("a dashboard needs at least one panel or KPI")
    ids = [p["id"] for p in d["panels"]]
    if len(set(ids)) != len(ids):
        raise DashboardError("panel ids must be unique")
    d["sources"] = [int(x) for x in _list(raw.get("sources")) if str(x).isdigit()][:40]
    d["pages"] = _pages(raw.get("pages"), d["panels"], d["kpis"])
    return d


def _pages(raw_pages: Any, panels: List[Dict[str, Any]], kpis: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Pages (tabs) of the dashboard. One page holding everything when none is given; panels/KPIs not placed on
    any page go to the first page; ids that no longer exist are dropped."""
    pids = [p["id"] for p in panels]
    kids = [k["id"] for k in kpis]
    if isinstance(raw_pages, str):
        raw_pages = _list(raw_pages)
    pages: List[Dict[str, Any]] = []
    for i, pg in enumerate(raw_pages or []):
        if isinstance(pg, str):
            pg = {"title": pg}
        if not isinstance(pg, dict):
            continue
        pages.append({"id": _str(pg.get("id") or f"pg{i + 1}", 24), "title": _str(pg.get("title") or f"Page {i + 1}", 80),
                      "panels": [str(x) for x in _list(pg.get("panels") or pg.get("panel_ids")) if str(x) in pids],
                      "kpis": [str(x) for x in _list(pg.get("kpis") or pg.get("kpi_ids")) if str(x) in kids], "note": _str(pg.get("note"), 300)})
    if not pages:
        return [{"id": "pg1", "title": "Overview", "panels": list(pids), "kpis": list(kids), "note": ""}]
    seen_p = {x for pg in pages for x in pg["panels"]}
    seen_k = {x for pg in pages for x in pg["kpis"]}
    for pg in pages:                                                   # no duplicates across pages (first wins)
        pass
    dup: set = set()
    for pg in pages:
        pg["panels"] = [x for x in pg["panels"] if not (x in dup or dup.add(x))]
    dupk: set = set()
    for pg in pages:
        pg["kpis"] = [x for x in pg["kpis"] if not (x in dupk or dupk.add(x))]
    pages[0]["panels"] += [x for x in pids if x not in seen_p]
    if not any(pg["kpis"] for pg in pages):
        pages[0]["kpis"] = list(kids)                                 # KPIs default to the first page
    else:
        pages[0]["kpis"] += [x for x in kids if x not in seen_k]
    pages = [pg for pg in pages if pg["panels"] or pg["kpis"]] or pages[:1]
    ids = [pg["id"] for pg in pages]
    if len(set(ids)) != len(ids):
        for i, pg in enumerate(pages):
            pg["id"] = f"pg{i + 1}"
    return pages[:12]


def _theme(t: Any) -> Dict[str, Any]:
    if isinstance(t, str):
        t = {"preset": t}
    t = t if isinstance(t, dict) else {}
    preset = str(t.get("preset") or t.get("name") or "spectrum").lower()
    if preset in ("corporate", "brand", "light", "default"):
        preset = "spectrum"
    if preset not in THEME_PRESETS:
        preset = "spectrum"
    accent_default = {"spectrum": "#0076BC", "dark": "#3FA9F5", "minimal": "#16233A", "executive": "#032A50", "paper": "#6A55D9"}[preset]
    out = {"preset": preset, "accent": _color(t.get("accent") or t.get("primary") or t.get("brand"), accent_default), "font": _str(t.get("font") or t.get("font_family"), 60),
           "density": "compact" if str(t.get("density") or "").lower() in ("compact", "dense", "tight") else "comfortable",
           "corners": "square" if str(t.get("corners") or "").lower() in ("square", "sharp") else "rounded", "logo": None}
    pal = t.get("palette") or t.get("colors")
    if isinstance(pal, list):
        out["palette"] = [_color(c, "#0076BC") for c in pal[:12]]
    elif pal:
        out["palette"] = str(pal)[:30]
    else:
        out["palette"] = ""
    lg = t.get("logo")
    if lg:
        src = lg.get("source") if isinstance(lg, dict) else str(lg)
        if src:
            out["logo"] = str(src)[:40]
    if t.get("background"):
        out["background"] = _color(t["background"], "")
    # v5.9 renderer keys: colours, type scale, KPI style, pictures in the chrome, extra CSS (sanitised)
    if t.get("panel_bg") or t.get("panel_color"):
        out["panel_bg"] = _color(t.get("panel_bg") or t.get("panel_color"), "")
    if t.get("text_color") or t.get("ink"):
        out["text_color"] = _color(t.get("text_color") or t.get("ink"), "")
    if t.get("heading_color") or t.get("navy"):
        out["heading_color"] = _color(t.get("heading_color") or t.get("navy"), "")
    try:
        fs = float(t.get("font_scale") or 0)
        if fs:
            out["font_scale"] = max(0.75, min(fs, 1.6))
    except (TypeError, ValueError):
        pass
    if t.get("heading_font"):
        out["heading_font"] = _str(t["heading_font"], 60)
    ks = str(t.get("kpi_style") or "").lower()
    if ks in KPI_STYLES:
        out["kpi_style"] = ks
    nf = str(t.get("number_format") or "").lower()
    if nf in PANEL_FORMATS:
        out["number_format"] = nf
    for key, default_h in (("title_mark", 28), ("favicon", 32)):
        v = t.get(key)
        if isinstance(v, str) and v.strip():
            v = {"source": v}
        if isinstance(v, dict) and v.get("source"):
            out[key] = {"source": str(v["source"])[:40], "height": max(12, min(int(v.get("height") or default_h), 96)) if str(v.get("height") or "").isdigit() else default_h}
    bi = t.get("background_image")
    if isinstance(bi, str) and bi.strip():
        bi = {"source": bi}
    if isinstance(bi, dict) and bi.get("source"):
        try:
            op = max(0.02, min(float(bi.get("opacity") or 0.08), 0.6))
        except (TypeError, ValueError):
            op = 0.08
        out["background_image"] = {"source": str(bi["source"])[:40], "opacity": op, "fit": "cover" if str(bi.get("fit") or "cover") == "cover" else "contain"}
    for key in ("header_text", "footer_text"):
        if t.get(key):
            out[key] = _str(t[key], 160)
    if t.get("custom_css"):
        out["custom_css"] = _safe_css(str(t["custom_css"]))
    if t.get("chart_palette_kind") in ("categorical", "sequential"):
        out["chart_palette_kind"] = t["chart_palette_kind"]
    # brand from images: palette_from = image sources whose colours drive accent + palette; header/footer images; watermark
    pf = t.get("palette_from") or t.get("brand_from") or t.get("colors_from")
    out["palette_from"] = [str(x)[:40] for x in _list(pf)][:6]
    out["accent_explicit"] = bool(t.get("accent") or t.get("primary") or t.get("brand"))
    for key in ("header_image", "footer_image", "watermark"):
        v = t.get(key)
        if isinstance(v, str) and v.strip():
            v = {"source": v}
        if isinstance(v, dict) and v.get("source"):
            pos = str(v.get("position") or ("right" if key == "header_image" else "left")).lower()
            item = {"source": str(v["source"])[:40], "position": pos if pos in ("left", "right", "center") else "right",
                    "height": max(16, min(int(v.get("height") or (44 if key == "header_image" else 28)), 160)) if str(v.get("height") or "").isdigit() else (44 if key == "header_image" else 28)}
            if key == "watermark":
                try:
                    item["opacity"] = max(0.02, min(float(v.get("opacity") or 0.06), 0.4))
                except (TypeError, ValueError):
                    item["opacity"] = 0.06
            out[key] = item
        else:
            out[key] = None
    return out


def _safe_css(css: str) -> str:
    """Extra CSS the user asked for ("rounder corners", "a thin border around panels"): no markup, no URLs, no
    imports, no expressions -- it can only style the page it sits in."""
    css = re.sub(r"</?\s*(script|style|iframe|object|embed|link)[^>]*>", "", css, flags=re.I)
    css = re.sub(r"(url\s*\(|@import|expression\s*\(|javascript:|behavior\s*:|-moz-binding)", "", css, flags=re.I)
    return css[:4000]


def _layout(l: Any) -> Dict[str, Any]:
    l = l if isinstance(l, dict) else {}
    cols = l.get("columns") or l.get("grid") or 12
    try:
        cols = int(cols)
    except (TypeError, ValueError):
        cols = 12
    if cols in (2, 3, 4):              # "a 3-column layout" -> 12-grid with w=4
        cols = 12
    cols = 12 if cols not in (6, 8, 12) else cols
    rh = l.get("row_height") or l.get("panel_height") or 300
    try:
        rh = max(200, min(int(rh), 640))
    except (TypeError, ValueError):
        rh = 300
    header = str(l.get("header") or "full").lower()
    kpc = l.get("kpi_columns")
    try:
        kpc = max(0, min(int(kpc), 8)) if kpc not in (None, "") else 0
    except (TypeError, ValueError):
        kpc = 0
    return {"columns": cols, "kpi_row": bool(l.get("kpi_row", True)), "row_height": rh, "header": header if header in ("full", "compact", "none") else "full",
            "footer": bool(l.get("footer", True)), "default_w": int(l.get("default_w") or 6) if str(l.get("default_w") or "").isdigit() else 6,
            "kpi_columns": kpc, "sources": bool(l.get("sources", True)), "panel_numbers": bool(l.get("panel_numbers", False))}


def _interactivity(i: Any, raw: Dict[str, Any]) -> Dict[str, Any]:
    if isinstance(i, str):
        i = {"mode": i}
    i = i if isinstance(i, dict) else {}
    mode = str(i.get("mode") or raw.get("mode") or "interactive").lower()
    mode = "static" if mode in ("static", "snapshot", "print", "fixed") else "interactive"
    filters = []
    for k, f in enumerate((i.get("filters") or raw.get("filters") or [])[:MAX_FILTERS]):
        if isinstance(f, str):
            f = {"column": f}
        if not isinstance(f, dict) or not f.get("column"):
            continue
        ftype = str(f.get("type") or "select").lower()
        ftype = {"dropdown": "select", "multi": "multiselect", "multi_select": "multiselect", "date": "daterange", "dates": "daterange", "date_range": "daterange",
                 "text": "search", "slider": "range"}.get(ftype, ftype)
        if ftype not in FILTER_TYPES:
            ftype = "select"
        filters.append({"id": _str(f.get("id") or f"f{k + 1}", 24), "label": _str(f.get("label") or str(f["column"]).replace("_", " ").title(), 60),
                        "column": _str(f["column"], 80), "type": ftype, "dataset": _str(f.get("dataset"), 80), "default": f.get("default"),
                        "apply_to": "all" if not f.get("apply_to") or f.get("apply_to") == "all" else _list(f.get("apply_to"))})
    # the last definition of a column wins (a later add_filter replaces an earlier one)
    by_col: Dict[str, Dict[str, Any]] = {}
    for f in filters:
        by_col[f["column"].lower()] = f
    filters = list(by_col.values())
    # cross_filter / drill / theme_toggle keep their intended values even in static mode (the page ignores them while
    # static), so switching back to interactive restores the behaviour the user chose
    return {"mode": mode, "cross_filter": bool(i.get("cross_filter", True)), "drill": bool(i.get("drill", True)), "export": bool(i.get("export", True)),
            "theme_toggle": bool(i.get("theme_toggle", True)), "filters": filters}     # filters stay defined in static mode (hidden), so switching back restores them


def _time(t: Any) -> Dict[str, Any]:
    t = t if isinstance(t, dict) else {}
    grain = str(t.get("grain") or "auto").lower()
    return {"column": _str(t.get("column"), 80), "grain": grain if grain in GRAINS else "auto", "window": _str(t.get("window"), 60)}


def _agg(v: Any, default: str = "sum") -> str:
    a = str(v or default).lower().replace(" ", "_")
    a = {"total": "sum", "average": "avg", "mean": "avg", "distinct": "count_distinct", "nunique": "count_distinct", "latest": "last", "cnt": "count", "n": "count"}.get(a, a)
    return a if a in AGGS else default


def _kpi(k: Dict[str, Any], i: int) -> Dict[str, Any]:
    label = _str(k.get("label") or k.get("title") or k.get("measure"), 60)
    if not label:
        raise DashboardError(f"kpi {i + 1} needs a label")
    fmt = str(k.get("format") or "number").lower()
    fmt = {"int": "number", "integer": "number", "pct": "percent", "%": "percent", "money": "currency", "$": "currency", "float": "decimal", "short": "compact", "k": "compact"}.get(fmt, fmt)
    comp = str(k.get("compare") or ("target" if k.get("target") not in (None, "") else "previous_period")).lower()
    comp = {"previous": "previous_period", "prior": "previous_period", "pop": "previous_period", "first": "first_period", "goal": "target", "vs_target": "target", "off": "none", "no": "none"}.get(comp, comp)
    gw = str(k.get("good_when") or ("down" if re.search(r"\b(null|error|exception|defect|churn|cost|latency|fail|miss|delay)", label.lower()) else "up")).lower()
    out = {"id": _str(k.get("id") or f"k{i + 1}", 24), "label": label, "dataset": _str(k.get("dataset"), 80), "measure": _str(k.get("measure") or k.get("column") or k.get("value"), 80),
           "agg": _agg(k.get("agg"), "sum"), "format": fmt if fmt in KPI_FORMATS else "number", "compare": comp if comp in ("previous_period", "first_period", "target", "none") else "none",
           "time_column": _str(k.get("time_column"), 80), "good_when": gw if gw in ("up", "down", "none") else "up", "sparkline": bool(k.get("sparkline", True)),
           "note": _str(k.get("note") or k.get("description"), 160), "decimals": int(k.get("decimals")) if str(k.get("decimals") or "").isdigit() else None,
           "filter": _str(k.get("filter") or k.get("where"), 300)}
    if k.get("target") not in (None, ""):
        try:
            out["target"] = float(k["target"])
        except (TypeError, ValueError):
            pass
    th = {}
    for key in ("bad_below", "warn_below", "warn_above", "bad_above"):
        if k.get(key) not in (None, ""):
            try:
                th[key] = float(k[key])
            except (TypeError, ValueError):
                pass
    if isinstance(k.get("thresholds"), dict):
        for key in ("bad_below", "warn_below", "warn_above", "bad_above"):
            if k["thresholds"].get(key) not in (None, ""):
                try:
                    th[key] = float(k["thresholds"][key])
                except (TypeError, ValueError):
                    pass
    if th:
        out["thresholds"] = th
    for key in ("prefix", "suffix"):
        if k.get(key):
            out[key] = _str(k[key], 12)
    if k.get("value") is not None and not out["dataset"]:
        out["static_value"] = k["value"]          # a literal KPI (e.g. "as of" text or a number computed in the chat)
    return out


def _panel(p: Dict[str, Any], i: int) -> Dict[str, Any]:
    ptype = str(p.get("type") or p.get("chart_type") or "bar").lower().replace("-", "_").replace(" ", "_")
    ptype = TYPE_ALIASES.get(ptype, ptype)
    if ptype not in PANEL_TYPES:
        raise DashboardError(f"panel {i + 1}: type {ptype!r} is not one of {', '.join(PANEL_TYPES)}")
    title = _str(p.get("title") or p.get("name"), 120)
    if not title and ptype != "text":
        raise DashboardError(f"panel {i + 1} needs a title")
    ys = _list(p.get("y") or p.get("measures") or p.get("values") or p.get("measure") or p.get("value"))
    out: Dict[str, Any] = {"id": _str(p.get("id") or f"p{i + 1}", 24), "title": title, "subtitle": _str(p.get("subtitle"), 160), "type": ptype,
                           "dataset": _str(p.get("dataset") or p.get("source"), 80), "x": _str(p.get("x") or p.get("dimension") or p.get("category") or p.get("name_column"), 80),
                           "y": [str(y)[:80] for y in ys][:8], "series_by": _str(p.get("series_by") or p.get("group_by") or p.get("color_by") or p.get("split_by"), 80),
                           "agg": _agg(p.get("agg"), "sum"), "sort": str(p.get("sort") or ("x" if ptype in ("line", "area", "heatmap", "scatter") else "value_desc")).lower(),
                           "limit": max(0, min(int(p.get("limit") or p.get("top") or 0), 5000)) if str(p.get("limit") or p.get("top") or "0").lstrip("-").isdigit() else 0,
                           "w": _w(p.get("w") or p.get("width") or p.get("span")), "h": max(1, min(int(p.get("h") or p.get("height") or 1), 3)) if str(p.get("h") or p.get("height") or "1").isdigit() else 1,
                           "note": _str(p.get("note") or p.get("description") or p.get("caption"), 300), "text": str(p.get("text") or p.get("markdown") or "")[:6000],
                           "columns": [str(c)[:80] for c in _list(p.get("columns"))][:30], "filters_apply": bool(p.get("filters_apply", True)),
                           "cross_filter_dim": _str(p.get("cross_filter_dim") or p.get("crossfilter"), 80), "filter": _str(p.get("filter") or p.get("where"), 300),
                           "y2": _str(p.get("y2") or p.get("secondary"), 80), "value": _str(p.get("value") or p.get("v"), 80)}
    if out["sort"] not in ("x", "value_desc", "value_asc", "none"):
        out["sort"] = "value_desc" if out["sort"] in ("desc", "value", "descending", "largest") else ("value_asc" if out["sort"] in ("asc", "ascending", "smallest") else "x")
    chart = p.get("chart") or p.get("style_spec") or {}
    if isinstance(chart, str):
        try:
            chart = json.loads(chart)
        except json.JSONDecodeError:
            chart = {"style": [s.strip() for s in chart.split(",") if s.strip()]}
    extra = {k: v for k, v in (chart if isinstance(chart, dict) else {}).items() if k in ("style", "colors", "palette", "legend", "title_style", "x_axis", "y_axis", "font", "series_style",
                                                                                           "options", "note", "x_label", "y_label", "stacked", "smooth", "percent", "bins", "image", "band", "marks")}
    for k in ("style", "colors", "palette", "x_label", "y_label", "stacked", "legend", "bins"):
        if k in p and k not in extra:
            extra[k] = p[k]
    out["chart"] = extra
    # v5.9: annotations (reference lines / bands / points), period comparison, drill path, number format, table extras
    out["annotations"] = _annotations(p.get("annotations") or p.get("reference_lines") or p.get("marks_ref"))
    cmp_ = str(p.get("compare") or "none").lower()
    out["compare"] = "previous_period" if cmp_ in ("previous_period", "previous", "prior", "pop", "yoy", "last_period", "true", "1") else "none"
    out["drill_path"] = [str(c)[:80] for c in _list(p.get("drill_path") or p.get("drill") or p.get("hierarchy"))][:4]
    fmt_ = str(p.get("format") or p.get("number_format") or "").lower()
    out["format"] = fmt_ if fmt_ in PANEL_FORMATS else ""
    out["decimals"] = int(p.get("decimals")) if str(p.get("decimals") or "").isdigit() else None
    out["totals"] = bool(p.get("totals"))
    heat = p.get("heat") or p.get("heatmap_columns") or p.get("conditional")
    out["heat"] = [str(c)[:80] for c in _list(heat)][:12] if heat not in (None, "", False) and heat is not True else (["*"] if heat is True else [])
    out["color_by_sign"] = bool(p.get("color_by_sign") or p.get("sign_colors"))
    out["divider"] = bool(p.get("divider") or p.get("section")) if ptype == "text" else False
    out["highlights"] = bool(p.get("highlights")) if ptype == "text" else False
    out["max_items"] = max(2, min(int(p.get("max_items") or 6), 12)) if str(p.get("max_items") or "").isdigit() else 6
    out["target"] = None
    if p.get("target") not in (None, ""):
        try:
            out["target"] = float(p["target"])
        except (TypeError, ValueError):
            pass
    if ptype == "heatmap":
        out["y_dim"] = _str(p.get("y_dim") or p.get("rows") or (ys[0] if ys and len(ys) > 1 else ""), 80)
        if not out["value"] and ys:
            out["value"] = ys[-1]
    if ptype == "text" and not out["text"] and not out["divider"] and not out["highlights"]:
        raise DashboardError(f"panel {out['id']}: text panels need 'text' (markdown)")
    if ptype not in ("text",) and not out["dataset"]:
        raise DashboardError(f"panel {out['id']} ({title}): dataset is required")
    return out


def _annotations(raw: Any) -> List[Dict[str, Any]]:
    """[{type: line|band|point, value | from,to | x, axis: y|x, label, color, style: dashed|solid|dotted}]; numbers only."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return []
    out = []
    for a in (raw or [])[:12]:
        if not isinstance(a, dict):
            continue
        t = str(a.get("type") or ("band" if a.get("from") is not None or a.get("to") is not None else "point" if a.get("x") is not None and a.get("value") is None else "line")).lower()
        if t not in ANNOTATION_TYPES:
            continue
        item: Dict[str, Any] = {"type": t, "label": _str(a.get("label") or a.get("text") or a.get("name"), 60), "axis": "x" if str(a.get("axis") or "y").lower() == "x" else "y",
                                "color": _color(a.get("color"), "") , "style": str(a.get("style") or "dashed").lower() if str(a.get("style") or "dashed").lower() in ("dashed", "solid", "dotted") else "dashed"}
        try:
            if t == "line":
                v = a.get("value") if a.get("value") is not None else a.get("y")
                st_ = str(a.get("stat") or (v if isinstance(v, str) else "")).lower()
                if st_ in ("avg", "average", "mean", "median", "max", "min"):
                    item["stat"] = "avg" if st_ in ("avg", "average", "mean") else st_
                else:
                    item["value"] = float(v)
            elif t == "band":
                item["from"] = float(a["from"]) if a.get("from") is not None else None
                item["to"] = float(a["to"]) if a.get("to") is not None else None
                if item["from"] is None and item["to"] is None:
                    continue
            else:
                item["x"] = _str(a.get("x") or a.get("at"), 80)
                if not item["x"]:
                    continue
        except (TypeError, ValueError, KeyError):
            continue
        out.append(item)
    return out


def _w(v: Any) -> int:
    try:
        w = int(v)
    except (TypeError, ValueError):
        s = str(v or "").lower()
        w = {"full": 12, "wide": 8, "half": 6, "third": 4, "quarter": 3, "small": 3, "medium": 6, "large": 8}.get(s, 6)
    return max(2, min(w, 12))


# --------------------------------------------------------------------------- #
# Lifecycle
# --------------------------------------------------------------------------- #

def create(user_id: int, conversation_id: int, raw: Any, env: str, dbn: str, brief: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    d = normalize(raw)
    d.update({"dashboard_id": new_id(user_id, conversation_id), "version": 1, "status": "DRAFT", "env": env, "db": dbn, "created_at": time.time(),
              "history": [{"version": 1, "at": time.time(), "change": "planned"}], "handoffs": [], "builds": [], "planning": brief or {}})
    save(user_id, conversation_id, d)
    return d


def replace(user_id: int, conversation_id: int, dashboard_id: int, raw: Any, change: str = "replanned") -> Dict[str, Any]:
    old = load(user_id, conversation_id, dashboard_id)
    d = normalize(raw, old)
    keep = {k: old[k] for k in ("dashboard_id", "env", "db", "created_at", "history", "handoffs", "builds", "planning") if k in old}
    d.update(keep)
    d["version"] = int(old.get("version", 1)) + 1
    d["status"] = "DRAFT"
    d["history"].append({"version": d["version"], "at": time.time(), "change": change[:300]})
    save(user_id, conversation_id, d)
    return d


# --- patch operations: the feedback loop ("make p2 a bar", "add a region filter", "dark theme") ---
OPS = ("set", "add_panel", "remove_panel", "replace_panel", "update_panel", "move_panel", "resize_panel", "add_kpi", "remove_kpi", "update_kpi",
       "add_filter", "remove_filter", "set_theme", "set_layout", "set_interactivity", "set_time", "reorder", "retitle",
       "set_mode", "brand", "add_page", "remove_page", "rename_page", "set_pages", "split_pages", "merge_pages", "move_to_page",
       # v5.9 feedback loop to perfection
       "set_panel_look", "set_panel_type", "set_panel_measure", "set_panel_dimension", "annotate", "remove_annotations", "duplicate_panel", "swap_panels",
       "set_panel_note", "hero", "auto_layout", "set_grid", "add_text", "add_table", "add_highlights", "set_compare", "set_drill", "set_format",
       "set_kpi_target", "set_kpi_thresholds", "reorder_kpis", "set_window", "set_default_filter", "apply_preset", "tidy", "rename_all",
       "revert", "undo")
# polish presets: several ops at once ("make it presentation ready")
PRESETS: Dict[str, Dict[str, Any]] = {
    "executive": {"label": "Executive: big numbers, few panels, gradient header, comfortable spacing", "theme": {"preset": "executive", "density": "comfortable", "kpi_style": "cards", "font_scale": 1.1}, "layout": {"header": "full"}, "max_panels": 6},
    "presentation": {"label": "Presentation ready: larger fonts, labels on, no gridlines, no filters bar", "theme": {"density": "comfortable", "font_scale": 1.2}, "panel_style": ["large_fonts", "labels", "no_gridlines"], "mode": "static"},
    "print": {"label": "Print ready: paper theme, static, compact, sources on", "theme": {"preset": "paper", "density": "compact"}, "mode": "static", "layout": {"sources": True}},
    "ops": {"label": "Operations: dark, compact, dense grid, interactive", "theme": {"preset": "dark", "density": "compact", "kpi_style": "accent"}, "mode": "interactive", "layout": {"row_height": 260}},
    "minimal": {"label": "Minimal: white, thin lines, no shadows, square corners", "theme": {"preset": "minimal", "corners": "square", "kpi_style": "plain"}, "panel_style": ["minimal"]},
    "mobile": {"label": "Mobile: one panel per row, compact KPIs", "layout": {"kpi_columns": 2}, "all_w": 12, "theme": {"density": "compact"}},
}


def apply_ops(user_id: int, conversation_id: int, dashboard_id: int, ops: Any, change: str = "") -> Tuple[Dict[str, Any], List[str]]:
    """Apply patch operations and save a new version. Returns (dashboard, notes)."""
    if isinstance(ops, str):
        try:
            ops = json.loads(ops)
        except json.JSONDecodeError as exc:
            raise DashboardError(f"ops is not valid JSON: {exc}")
    if isinstance(ops, dict):
        ops = [ops]
    if not isinstance(ops, list) or not ops:
        raise DashboardError('ops must be a JSON list of operations, e.g. [{"op": "update_panel", "id": "p2", "type": "bar"}]')
    old = load(user_id, conversation_id, dashboard_id)
    d = copy.deepcopy(old)
    notes: List[str] = []
    for op in ops[:40]:
        if not isinstance(op, dict):
            continue
        name = str(op.get("op") or op.get("action") or "").lower()
        if name not in OPS:
            raise DashboardError(f"unknown op {name!r}; ops: {', '.join(OPS)}")
        if name in ("revert", "undo"):
            target_v = int(op.get("version") or 0) if name == "revert" else int(old.get("version", 1)) - 1
            if target_v < 1:
                raise DashboardError("nothing to undo: this is the first version")
            prev = load(user_id, conversation_id, dashboard_id, target_v)
            for k in ("title", "subtitle", "purpose", "audience", "notes", "theme", "layout", "interactivity", "time", "kpis", "panels", "sources", "pages"):
                if k in prev:
                    d[k] = copy.deepcopy(prev[k])
            notes.append(f"{'reverted' if name == 'revert' else 'undo'}: back to version {target_v}")
            continue
        notes.append(_apply_one(d, name, op))
    # re-normalise the whole thing (defaults, aliases, validation) keeping ids
    nd = normalize({k: d[k] for k in ("title", "subtitle", "purpose", "audience", "notes", "theme", "layout", "interactivity", "time", "kpis", "panels", "sources", "pages") if k in d}, old)
    for k in ("dashboard_id", "env", "db", "created_at", "history", "handoffs", "builds", "planning"):
        if k in old:
            nd[k] = old[k]
    nd["version"] = int(old.get("version", 1)) + 1
    nd["status"] = "DRAFT"
    nd["history"].append({"version": nd["version"], "at": time.time(), "change": (change or "; ".join(notes))[:300], "diff": diff(old, nd)[:12]})
    save(user_id, conversation_id, nd)
    return nd, notes


def diff(a: Dict[str, Any], b: Dict[str, Any]) -> List[str]:
    """Human lines: what differs between two versions (panels, KPIs, filters, pages, theme, layout, mode, time)."""
    out: List[str] = []
    pa = {p["id"]: p for p in a.get("panels") or []}
    pb = {p["id"]: p for p in b.get("panels") or []}
    for pid in pb:
        if pid not in pa:
            out.append(f"panel {pid} \"{pb[pid].get('title')}\" added ({pb[pid].get('type')})")
    for pid in pa:
        if pid not in pb:
            out.append(f"panel {pid} \"{pa[pid].get('title')}\" removed")
    for pid in pb:
        if pid in pa and pa[pid] != pb[pid]:
            ch = [k for k in sorted(set(pa[pid]) | set(pb[pid])) if pa[pid].get(k) != pb[pid].get(k)]
            out.append(f"panel {pid} changed: " + ", ".join(ch[:8]))
    if [p["id"] for p in a.get("panels") or []] != [p["id"] for p in b.get("panels") or []] and set(pa) == set(pb):
        out.append("panel order changed")
    ka = {k["id"]: k for k in a.get("kpis") or []}
    kb = {k["id"]: k for k in b.get("kpis") or []}
    for kid in kb:
        if kid not in ka:
            out.append(f"kpi {kid} \"{kb[kid].get('label')}\" added")
        elif ka[kid] != kb[kid]:
            out.append(f"kpi {kid} changed: " + ", ".join(k for k in sorted(set(ka[kid]) | set(kb[kid])) if ka[kid].get(k) != kb[kid].get(k))[:120])
    for kid in ka:
        if kid not in kb:
            out.append(f"kpi {kid} \"{ka[kid].get('label')}\" removed")
    fa = {f["column"]: f for f in (a.get("interactivity") or {}).get("filters") or []}
    fb = {f["column"]: f for f in (b.get("interactivity") or {}).get("filters") or []}
    for c in fb:
        if c not in fa:
            out.append(f"filter on {c} added")
    for c in fa:
        if c not in fb:
            out.append(f"filter on {c} removed")
    ia, ib = a.get("interactivity") or {}, b.get("interactivity") or {}
    for k in ("mode", "cross_filter", "drill"):
        if ia.get(k) != ib.get(k):
            out.append(f"{k}: {ia.get(k)} -> {ib.get(k)}")
    ta, tb = a.get("theme") or {}, b.get("theme") or {}
    tch = [k for k in sorted(set(ta) | set(tb)) if ta.get(k) != tb.get(k)]
    if tch:
        out.append("theme changed: " + ", ".join(tch[:10]))
    la, lb = a.get("layout") or {}, b.get("layout") or {}
    lch = [k for k in sorted(set(la) | set(lb)) if la.get(k) != lb.get(k)]
    if lch:
        out.append("layout changed: " + ", ".join(lch))
    if (a.get("time") or {}) != (b.get("time") or {}):
        out.append(f"time: {a.get('time')} -> {b.get('time')}")
    if len(a.get("pages") or []) != len(b.get("pages") or []) or [pg["title"] for pg in a.get("pages") or []] != [pg["title"] for pg in b.get("pages") or []]:
        out.append(f"pages: {[pg['title'] for pg in a.get('pages') or []]} -> {[pg['title'] for pg in b.get('pages') or []]}")
    for k in ("title", "subtitle"):
        if a.get(k) != b.get(k):
            out.append(f"{k}: \"{a.get(k)}\" -> \"{b.get(k)}\"")
    return out or ["no change"]


def _find(items: List[Dict[str, Any]], key: Any, what: str) -> int:
    k = str(key or "").strip().lower()
    for i, it in enumerate(items):
        if it.get("id", "").lower() == k or (it.get("title") or it.get("label") or "").lower() == k:
            return i
    if k.isdigit() and 1 <= int(k) <= len(items):
        return int(k) - 1
    for i, it in enumerate(items):
        if k and k in (it.get("title") or it.get("label") or "").lower():
            return i
    raise DashboardError(f"no {what} {key!r}; have: " + ", ".join(f"{it.get('id')} \"{it.get('title') or it.get('label')}\"" for it in items))


def _apply_one(d: Dict[str, Any], name: str, op: Dict[str, Any]) -> str:
    if name == "set":
        for k in ("title", "subtitle", "purpose", "audience", "notes"):
            if k in op:
                d[k] = op[k]
        return "set " + ", ".join(k for k in ("title", "subtitle", "purpose", "audience", "notes") if k in op)
    if name == "retitle":
        d["title"] = op.get("title") or d["title"]; d["subtitle"] = op.get("subtitle", d.get("subtitle"))
        return "retitled"
    if name == "add_panel":
        p = op.get("panel") or {k: v for k, v in op.items() if k not in ("op", "after", "before")}
        p = dict(p); p.setdefault("id", f"p{len(d['panels']) + 1}")
        while any(x["id"] == p["id"] for x in d["panels"]):
            p["id"] = p["id"] + "x"
        idx = len(d["panels"])
        if op.get("after"):
            idx = _find(d["panels"], op["after"], "panel") + 1
        elif op.get("before"):
            idx = _find(d["panels"], op["before"], "panel")
        d["panels"].insert(idx, p)
        if op.get("page") and d.get("pages"):
            try:
                d["pages"][_find(d["pages"], op["page"], "page")]["panels"].append(p["id"])
            except DashboardError:
                pass
        return f"added panel {p['id']}"
    if name == "remove_panel":
        i = _find(d["panels"], op.get("id") or op.get("panel"), "panel"); removed = d["panels"].pop(i)
        return f"removed panel {removed['id']}"
    if name == "replace_panel":
        i = _find(d["panels"], op.get("id") or op.get("panel"), "panel")
        p = dict(op.get("panel") or {}); p["id"] = d["panels"][i]["id"]
        d["panels"][i] = p
        return f"replaced panel {p['id']}"
    if name == "update_panel":
        i = _find(d["panels"], op.get("id") or op.get("panel"), "panel")
        patch = {k: v for k, v in (op.get("patch") or op).items() if k not in ("op", "id", "panel", "patch")}
        if "chart" in patch and isinstance(patch["chart"], dict):
            merged = dict(d["panels"][i].get("chart") or {}); merged.update(patch.pop("chart")); d["panels"][i]["chart"] = merged
        d["panels"][i].update(patch)
        return f"updated panel {d['panels'][i]['id']}: " + ", ".join(patch.keys())
    if name == "move_panel":
        i = _find(d["panels"], op.get("id") or op.get("panel"), "panel"); p = d["panels"].pop(i)
        pos = op.get("to") or op.get("position")
        if str(pos).isdigit():
            d["panels"].insert(max(0, int(pos) - 1), p)
        elif op.get("after"):
            d["panels"].insert(_find(d["panels"], op["after"], "panel") + 1, p)
        elif op.get("before"):
            d["panels"].insert(_find(d["panels"], op["before"], "panel"), p)
        else:
            d["panels"].insert(0 if str(pos).lower() in ("top", "first") else len(d["panels"]), p)
        return f"moved panel {p['id']}"
    if name == "resize_panel":
        i = _find(d["panels"], op.get("id") or op.get("panel"), "panel")
        if op.get("w") is not None:
            d["panels"][i]["w"] = op["w"]
        if op.get("h") is not None:
            d["panels"][i]["h"] = op["h"]
        return f"resized panel {d['panels'][i]['id']}"
    if name == "reorder":
        order = [str(x) for x in _list(op.get("order") or op.get("ids"))]
        by = {p["id"]: p for p in d["panels"]}
        new = [by[x] for x in order if x in by] + [p for p in d["panels"] if p["id"] not in order]
        d["panels"] = new
        return "reordered panels"
    if name == "add_kpi":
        k = op.get("kpi") or {kk: v for kk, v in op.items() if kk != "op"}
        k = dict(k); k.setdefault("id", f"k{len(d['kpis']) + 1}")
        d["kpis"].append(k)
        return f"added kpi {k['id']}"
    if name == "remove_kpi":
        i = _find(d["kpis"], op.get("id") or op.get("kpi"), "kpi"); removed = d["kpis"].pop(i)
        return f"removed kpi {removed['id']}"
    if name == "update_kpi":
        i = _find(d["kpis"], op.get("id") or op.get("kpi"), "kpi")
        patch = {k: v for k, v in (op.get("patch") or op).items() if k not in ("op", "id", "kpi", "patch")}
        d["kpis"][i].update(patch)
        return f"updated kpi {d['kpis'][i]['id']}"
    if name == "add_filter":
        f = op.get("filter") or {k: v for k, v in op.items() if k != "op"}
        d["interactivity"].setdefault("filters", []).append(dict(f))
        return f"added filter on {f.get('column')}"
    if name == "remove_filter":
        key = str(op.get("id") or op.get("column") or "").lower()
        before = len(d["interactivity"].get("filters") or [])
        d["interactivity"]["filters"] = [f for f in d["interactivity"].get("filters") or [] if f.get("id", "").lower() != key and f.get("column", "").lower() != key]
        return f"removed {before - len(d['interactivity']['filters'])} filter(s)"
    if name == "set_theme":
        t = op.get("theme") or {k: v for k, v in op.items() if k != "op"}
        if isinstance(t, str):
            t = {"preset": t}
        d["theme"] = {**(d.get("theme") or {}), **t}
        return "theme: " + ", ".join(f"{k}={v}" for k, v in t.items())
    if name == "set_layout":
        l = op.get("layout") or {k: v for k, v in op.items() if k != "op"}
        d["layout"] = {**(d.get("layout") or {}), **l}
        return "layout: " + ", ".join(f"{k}={v}" for k, v in l.items())
    if name == "set_interactivity":
        i_ = op.get("interactivity") or {k: v for k, v in op.items() if k != "op"}
        d["interactivity"] = {**(d.get("interactivity") or {}), **i_}
        return "interactivity: " + ", ".join(f"{k}={v}" for k, v in i_.items() if k != "filters")
    if name == "set_time":
        t = op.get("time") or {k: v for k, v in op.items() if k != "op"}
        d["time"] = {**(d.get("time") or {}), **t}
        return "time: " + ", ".join(f"{k}={v}" for k, v in t.items())
    if name == "set_mode":                                    # static <-> interactive, any time; filters are kept either way
        mode = str(op.get("mode") or "").lower()
        mode = "static" if mode in ("static", "snapshot", "print", "fixed") else "interactive"
        inter = dict(d.get("interactivity") or {})
        inter["mode"] = mode
        if mode == "interactive":
            inter["cross_filter"] = bool(op.get("cross_filter", inter.get("cross_filter", True)))
            inter["drill"] = bool(op.get("drill", inter.get("drill", True)))
            inter["theme_toggle"] = bool(op.get("theme_toggle", True))
        d["interactivity"] = inter
        return f"mode: {mode}"
    if name == "brand":                                       # colours and/or images from uploaded pictures
        th = dict(d.get("theme") or {})
        srcs = [str(x) for x in _list(op.get("sources") or op.get("source") or op.get("palette_from"))]
        use = {u.strip().lower() for u in _list(op.get("use") or "palette")}
        if "palette" in use or "colors" in use or "colours" in use:
            th["palette_from"] = srcs
            th.pop("accent", None); th.pop("palette", None)       # derived at handoff from the images
        if ("header" in use or "logo" in use) and srcs:
            th["header_image"] = {"source": srcs[0], "position": op.get("header_position") or op.get("position") or "right", "height": op.get("height") or 44}
        if "footer" in use and srcs:
            th["footer_image"] = {"source": srcs[-1] if len(srcs) > 1 and "header" in use else srcs[0], "position": op.get("footer_position") or "left", "height": 28}
        if "watermark" in use and srcs:
            th["watermark"] = {"source": srcs[0], "opacity": op.get("opacity") or 0.06}
        if "none" in use or op.get("clear"):
            for k in ("palette_from", "header_image", "footer_image", "watermark"):
                th.pop(k, None)
        d["theme"] = th
        return "brand from " + ", ".join(srcs) + " (" + ", ".join(sorted(use)) + ")"
    if name == "add_page":
        pg = {"id": op.get("id") or f"pg{len(d.get('pages') or []) + 1}", "title": op.get("title") or f"Page {len(d.get('pages') or []) + 1}",
              "panels": _list(op.get("panels")), "kpis": _list(op.get("kpis")), "note": op.get("note") or ""}
        d.setdefault("pages", _pages(None, d["panels"], d["kpis"]))
        # panels moved here leave their old page
        for other in d["pages"]:
            other["panels"] = [x for x in other["panels"] if x not in pg["panels"]]
            other["kpis"] = [x for x in other["kpis"] if x not in pg["kpis"]]
        d["pages"].append(pg)
        return f"added page {pg['title']}"
    if name in ("remove_page", "rename_page", "move_to_page"):
        d.setdefault("pages", _pages(None, d["panels"], d["kpis"]))
        if name == "remove_page":
            i = _find(d["pages"], op.get("id") or op.get("page"), "page")
            gone = d["pages"].pop(i)
            if d["pages"]:
                d["pages"][0]["panels"] += gone["panels"]; d["pages"][0]["kpis"] += gone["kpis"]
            else:
                d["pages"] = [{"id": "pg1", "title": "Overview", "panels": gone["panels"], "kpis": gone["kpis"], "note": ""}]
            return f"removed page {gone['title']} (its panels moved to {d['pages'][0]['title']})"
        if name == "rename_page":
            i = _find(d["pages"], op.get("id") or op.get("page"), "page")
            d["pages"][i]["title"] = str(op.get("title") or d["pages"][i]["title"])[:80]
            return f"renamed page {d['pages'][i]['id']}"
        i = _find(d["pages"], op.get("page") or op.get("to"), "page")
        ids = [str(x) for x in _list(op.get("ids") or op.get("id") or op.get("panels"))]
        kids = [str(x) for x in _list(op.get("kpis"))]
        # accept titles/numbers for panels too
        resolved, unknown = [], []
        for x in ids:
            try:
                resolved.append(d["panels"][_find(d["panels"], x, "panel")]["id"])
            except DashboardError:
                unknown.append(x)
        for pg in d["pages"]:
            pg["panels"] = [x for x in pg["panels"] if x not in resolved]
            pg["kpis"] = [x for x in pg["kpis"] if x not in kids]
        d["pages"][i]["panels"] += resolved
        d["pages"][i]["kpis"] += kids
        return f"moved {len(resolved)} panel(s) to page {d['pages'][i]['title']}" + (f" (unknown: {', '.join(unknown)})" if unknown else "")
    if name == "set_pages":
        d["pages"] = list(op.get("pages") or [])
        return f"pages set ({len(d['pages'])})"
    if name == "merge_pages":
        d["pages"] = [{"id": "pg1", "title": op.get("title") or "Overview", "panels": [p["id"] for p in d["panels"]], "kpis": [k["id"] for k in d["kpis"]], "note": ""}]
        return "merged into one page"
    if name == "split_pages":
        by = str(op.get("by") or "dataset").lower()
        panels = d["panels"]
        groups: List[Tuple[str, List[str]]] = []
        if op.get("pages"):                                    # explicit: [{"title", "panels": [ids|titles]}]
            for pg in op["pages"]:
                ids = []
                for x in _list(pg.get("panels")):
                    try:
                        ids.append(panels[_find(panels, x, "panel")]["id"])
                    except DashboardError:
                        pass
                groups.append((str(pg.get("title") or f"Page {len(groups) + 1}"), ids))
        elif by.startswith("count") or by.startswith("every"):
            n = int(re.sub(r"\D", "", by) or 4) or 4
            for i in range(0, len(panels), n):
                groups.append((f"Page {len(groups) + 1}", [p["id"] for p in panels[i:i + n]]))
        elif by == "type":
            kinds = {"line": "Trends", "area": "Trends", "bar": "Breakdowns", "horizontal_bar": "Breakdowns", "stacked_bar": "Breakdowns", "pie": "Composition", "doughnut": "Composition",
                     "treemap": "Composition", "funnel": "Composition", "heatmap": "Patterns", "scatter": "Patterns", "histogram": "Distributions", "boxplot": "Distributions",
                     "table": "Detail", "text": "Notes", "gauge": "KPIs"}
            order: Dict[str, List[str]] = {}
            for p_ in panels:
                order.setdefault(kinds.get(p_["type"], "Other"), []).append(p_["id"])
            groups = list(order.items())
        else:                                                  # by dataset (default)
            order2: Dict[str, List[str]] = {}
            for p_ in panels:
                order2.setdefault(p_.get("dataset") or "Notes", []).append(p_["id"])
            groups = [(k.replace("_", " ").title(), v) for k, v in order2.items()]
        kpis = [k["id"] for k in d["kpis"]]
        d["pages"] = [{"id": f"pg{i + 1}", "title": t, "panels": ids, "kpis": kpis if i == 0 and not op.get("kpis_per_page") else [], "note": ""} for i, (t, ids) in enumerate(groups) if ids]
        if op.get("kpis_per_page"):
            # KPIs follow their dataset when split by dataset
            for pg in d["pages"]:
                pg["kpis"] = [k["id"] for k in d["kpis"] if any(p_["id"] in pg["panels"] and p_.get("dataset") == k.get("dataset") for p_ in panels)]
        return f"split into {len(d['pages'])} pages by {by}" if not op.get("pages") else f"split into {len(d['pages'])} pages"
    # ------------------------------------------------------------------ v5.9: feedback loop to perfection
    if name == "set_panel_look":                              # style words / colours / legend / axes / fonts merged into chart keys
        ids = _targets(d, op)
        look = op.get("look") or op.get("chart") or {k: v for k, v in op.items() if k in ("style", "colors", "palette", "legend", "title_style", "x_axis", "y_axis", "font", "series_style", "options", "x_label", "y_label", "stacked", "smooth", "percent", "bins", "image")}
        if isinstance(look, str):
            look = {"style": [w.strip() for w in look.split(",") if w.strip()]}
        for i in ids:
            cur = dict(d["panels"][i].get("chart") or {})
            if "style" in look:
                words = look["style"] if isinstance(look["style"], list) else [w.strip() for w in str(look["style"]).split(",")]
                cur["style"] = sorted(set((cur.get("style") or []) + [w for w in words if w]))
                if op.get("replace_style"):
                    cur["style"] = sorted(set(w for w in words if w))
            for k, v in look.items():
                if k == "style":
                    continue
                if isinstance(v, dict) and isinstance(cur.get(k), dict):
                    cur[k] = {**cur[k], **v}
                else:
                    cur[k] = v
            d["panels"][i]["chart"] = cur
            if "horizontal" in (cur.get("style") or []) and d["panels"][i]["type"] == "bar":
                d["panels"][i]["type"] = "horizontal_bar"
        return f"look of {len(ids)} panel(s): " + ", ".join(look.keys())
    if name == "set_panel_type":
        ids = _targets(d, op)
        t = str(op.get("type") or "").lower().replace("-", "_").replace(" ", "_")
        t = TYPE_ALIASES.get(t, t)
        if t not in PANEL_TYPES:
            raise DashboardError(f"type {t!r} is not one of {', '.join(PANEL_TYPES)}")
        for i in ids:
            p_ = d["panels"][i]
            p_["type"] = t
            if t == "heatmap" and not p_.get("y_dim"):
                p_["y_dim"] = op.get("y_dim") or p_.get("series_by") or ""
            if t in ("pie", "doughnut", "funnel", "treemap"):
                p_["sort"] = "value_desc"
            if t in ("line", "area") and p_.get("sort") == "value_desc":
                p_["sort"] = "x"
            for k in ("x", "y", "series_by", "y_dim"):
                if op.get(k) is not None:
                    p_[k] = op[k]
        return f"type {t} on {len(ids)} panel(s)"
    if name == "set_panel_measure":
        ids = _targets(d, op)
        ys = _list(op.get("y") or op.get("measure") or op.get("measures"))
        if not ys:
            raise DashboardError("set_panel_measure needs y (the measure column[s])")
        for i in ids:
            p_ = d["panels"][i]
            old = (p_.get("y") or [""])[0]
            p_["y"] = ys
            if op.get("agg"):
                p_["agg"] = op["agg"]
            if old and p_.get("title") and old.replace("_", " ").title() in p_["title"] and not op.get("keep_title"):
                p_["title"] = p_["title"].replace(old.replace("_", " ").title(), ys[0].replace("_", " ").title())
            if op.get("title"):
                p_["title"] = op["title"]
        return f"measure {', '.join(ys)} on {len(ids)} panel(s)"
    if name == "set_panel_dimension":
        ids = _targets(d, op)
        x = op.get("x") or op.get("dimension")
        for i in ids:
            p_ = d["panels"][i]
            old = p_.get("x") or ""
            if x:
                p_["x"] = x
                if old and p_.get("title") and old.replace("_", " ").title() in p_["title"] and not op.get("keep_title"):
                    p_["title"] = p_["title"].replace(old.replace("_", " ").title(), str(x).replace("_", " ").title())
            if op.get("series_by") is not None:
                p_["series_by"] = op["series_by"]
            if op.get("limit") is not None:
                p_["limit"] = op["limit"]
            if op.get("sort"):
                p_["sort"] = op["sort"]
        return f"dimension on {len(ids)} panel(s): " + ", ".join(f"{k}={op[k]}" for k in ("x", "series_by", "limit", "sort") if op.get(k) is not None)
    if name == "annotate":
        ids = _targets(d, op)
        ann = op.get("annotation") or {k: v for k, v in op.items() if k in ("type", "value", "from", "to", "x", "axis", "label", "text", "color", "style", "stat")}
        for i in ids:
            d["panels"][i]["annotations"] = (d["panels"][i].get("annotations") or []) + [ann]
        return f"annotation ({ann.get('type') or 'line'} {ann.get('label') or ann.get('value') or ann.get('stat') or ''}) on {len(ids)} panel(s)"
    if name == "remove_annotations":
        ids = _targets(d, op)
        for i in ids:
            d["panels"][i]["annotations"] = []
        return f"annotations cleared on {len(ids)} panel(s)"
    if name == "duplicate_panel":
        i = _find(d["panels"], op.get("id") or op.get("panel"), "panel")
        p_ = copy.deepcopy(d["panels"][i])
        p_["id"] = p_["id"] + "c"
        while any(x["id"] == p_["id"] for x in d["panels"]):
            p_["id"] += "c"
        for k, v in (op.get("patch") or {}).items():
            p_[k] = v
        if op.get("title"):
            p_["title"] = op["title"]
        elif not (op.get("patch") or {}).get("title"):
            p_["title"] = p_.get("title", "") + " (copy)"
        d["panels"].insert(i + 1, p_)
        for pg in d.get("pages") or []:
            if d["panels"][i]["id"] in pg["panels"]:
                pg["panels"].insert(pg["panels"].index(d["panels"][i]["id"]) + 1, p_["id"])
        return f"duplicated panel {d['panels'][i]['id']} as {p_['id']}"
    if name == "swap_panels":
        a = _find(d["panels"], op.get("a") or op.get("id"), "panel"); b = _find(d["panels"], op.get("b") or op.get("with"), "panel")
        d["panels"][a], d["panels"][b] = d["panels"][b], d["panels"][a]
        return f"swapped panels {d['panels'][a]['id']} and {d['panels'][b]['id']}"
    if name == "set_panel_note":
        ids = _targets(d, op)
        for i in ids:
            if op.get("note") is not None:
                d["panels"][i]["note"] = op["note"]
            if op.get("subtitle") is not None:
                d["panels"][i]["subtitle"] = op["subtitle"]
            if op.get("title") is not None:
                d["panels"][i]["title"] = op["title"]
        return f"note/title on {len(ids)} panel(s)"
    if name == "hero":                                        # one panel full width first, the rest half width
        i = _find(d["panels"], op.get("id") or op.get("panel"), "panel")
        p_ = d["panels"].pop(i)
        p_["w"] = 12; p_["h"] = int(op.get("h") or 2)
        d["panels"].insert(0, p_)
        for other in d["panels"][1:]:
            if other.get("type") != "table":
                other["w"] = 6 if int(other.get("w") or 6) > 6 else other.get("w", 6)
        for pg in d.get("pages") or []:
            if p_["id"] in pg["panels"]:
                pg["panels"].remove(p_["id"]); pg["panels"].insert(0, p_["id"])
        return f"hero panel {p_['id']}"
    if name == "auto_layout":
        from .planner import _balance
        per_row = int(op.get("per_row") or 0)
        if per_row in (1, 2, 3, 4):
            for p_ in d["panels"]:
                p_["w"] = 12 // per_row if p_.get("type") != "table" else 12
        d["panels"] = _balance(d["panels"])
        return "layout balanced" + (f" ({per_row} per row)" if per_row else "")
    if name == "set_grid":
        lay = dict(d.get("layout") or {})
        for k in ("row_height", "kpi_columns", "header", "footer", "sources", "panel_numbers", "kpi_row"):
            if op.get(k) is not None:
                lay[k] = op[k]
        if op.get("per_row") in (1, 2, 3, 4, "1", "2", "3", "4"):
            n = int(op["per_row"])
            for p_ in d["panels"]:
                p_["w"] = 12 // n if p_.get("type") != "table" else 12
        d["layout"] = lay
        return "grid: " + ", ".join(f"{k}={op[k]}" for k in ("row_height", "kpi_columns", "header", "footer", "sources", "panel_numbers", "per_row") if op.get(k) is not None)
    if name in ("add_text", "add_table"):
        if name == "add_text":
            p_ = {"id": f"p{len(d['panels']) + 1}", "type": "text", "title": op.get("title") or "", "text": op.get("text") or op.get("markdown") or "", "w": int(op.get("w") or 12), "divider": bool(op.get("divider") or op.get("section"))}
        else:
            p_ = {"id": f"p{len(d['panels']) + 1}", "type": "table", "title": op.get("title") or f"Detail: {op.get('dataset')}", "dataset": op.get("dataset"), "columns": _list(op.get("columns")), "w": int(op.get("w") or 12),
                  "totals": bool(op.get("totals")), "heat": op.get("heat") or []}
        while any(x["id"] == p_["id"] for x in d["panels"]):
            p_["id"] += "x"
        pos = op.get("position") or op.get("to")
        if str(pos).lower() in ("top", "first") or op.get("before"):
            idx = 0 if not op.get("before") else _find(d["panels"], op["before"], "panel")
        elif op.get("after"):
            idx = _find(d["panels"], op["after"], "panel") + 1
        else:
            idx = len(d["panels"])
        d["panels"].insert(idx, p_)
        if d.get("pages"):
            target = d["pages"][_find(d["pages"], op["page"], "page")] if op.get("page") else d["pages"][0]
            target["panels"].insert(min(idx, len(target["panels"])), p_["id"])
        return f"added {p_['type']} panel {p_['id']}"
    if name == "add_highlights":                               # a text panel the build fills with computed findings
        p_ = {"id": "highlights", "type": "text", "title": op.get("title") or "Highlights", "text": "{{highlights}}", "w": int(op.get("w") or 12), "highlights": True,
              "max_items": int(op.get("max_items") or 6)}
        d["panels"] = [x for x in d["panels"] if x["id"] != "highlights"]
        idx = 0 if str(op.get("position") or "top").lower() in ("top", "first") else len(d["panels"])
        d["panels"].insert(idx, p_)
        if d.get("pages"):
            for pg in d["pages"]:
                pg["panels"] = [x for x in pg["panels"] if x != "highlights"]
            d["pages"][0]["panels"].insert(0 if idx == 0 else len(d["pages"][0]["panels"]), "highlights")
        return "highlights panel added (filled at build from the KPIs and panels)"
    if name == "set_compare":
        ids = _targets(d, op) if (op.get("id") or op.get("panel") or op.get("ids")) else [i for i, p_ in enumerate(d["panels"]) if p_["type"] in ("line", "area", "bar")]
        on = str(op.get("compare", op.get("mode", "previous_period"))).lower() not in ("none", "off", "false", "0")
        for i in ids:
            d["panels"][i]["compare"] = "previous_period" if on else "none"
        return f"period comparison {'on' if on else 'off'} for {len(ids)} panel(s)"
    if name == "set_drill":
        ids = _targets(d, op)
        path = _list(op.get("path") or op.get("drill_path") or op.get("columns"))
        for i in ids:
            d["panels"][i]["drill_path"] = path
        return f"drill path {' > '.join(path) or '(cleared)'} on {len(ids)} panel(s)"
    if name == "set_format":
        fmt = str(op.get("format") or "").lower()
        ids = _targets(d, op) if (op.get("id") or op.get("panel") or op.get("ids")) else list(range(len(d["panels"])))
        for i in ids:
            if fmt:
                d["panels"][i]["format"] = fmt
            if op.get("decimals") is not None:
                d["panels"][i]["decimals"] = op["decimals"]
        if op.get("kpis") or not (op.get("id") or op.get("panel") or op.get("ids")):
            for k in d["kpis"]:
                if fmt and (op.get("kpis") or not k.get("format") or k.get("format") == "number"):
                    k["format"] = fmt
                if op.get("decimals") is not None:
                    k["decimals"] = op["decimals"]
        return f"number format {fmt or ''}{(' decimals=' + str(op['decimals'])) if op.get('decimals') is not None else ''}"
    if name == "set_kpi_target":
        i = _find(d["kpis"], op.get("id") or op.get("kpi"), "kpi")
        d["kpis"][i]["target"] = op.get("target")
        d["kpis"][i]["compare"] = "target" if op.get("target") not in (None, "") else d["kpis"][i].get("compare", "previous_period")
        if op.get("good_when"):
            d["kpis"][i]["good_when"] = op["good_when"]
        return f"target {op.get('target')} on kpi {d['kpis'][i]['id']}"
    if name == "set_kpi_thresholds":
        i = _find(d["kpis"], op.get("id") or op.get("kpi"), "kpi")
        th = {k: op[k] for k in ("bad_below", "warn_below", "warn_above", "bad_above") if op.get(k) is not None}
        d["kpis"][i]["thresholds"] = th or None
        return f"thresholds on kpi {d['kpis'][i]['id']}: " + ", ".join(f"{k}={v}" for k, v in th.items())
    if name == "reorder_kpis":
        order = [str(x) for x in _list(op.get("order") or op.get("ids"))]
        by = {k["id"]: k for k in d["kpis"]}
        resolved = []
        for x in order:
            try:
                resolved.append(d["kpis"][_find(d["kpis"], x, "kpi")]["id"])
            except DashboardError:
                pass
        d["kpis"] = [by[x] for x in resolved if x in by] + [k for k in d["kpis"] if k["id"] not in resolved]
        return "kpis reordered"
    if name == "set_window":
        t = dict(d.get("time") or {})
        if op.get("window") is not None:
            t["window"] = op["window"]
        if op.get("grain"):
            t["grain"] = op["grain"]
        if op.get("column"):
            t["column"] = op["column"]
        d["time"] = t
        return "time window: " + ", ".join(f"{k}={op[k]}" for k in ("window", "grain", "column") if op.get(k) is not None)
    if name == "set_default_filter":
        key = str(op.get("column") or op.get("filter") or "").lower()
        hit = False
        for f in d["interactivity"].get("filters") or []:
            if f.get("column", "").lower() == key or f.get("id", "").lower() == key or f.get("label", "").lower() == key:
                f["default"] = op.get("value") if op.get("value") not in ("", "all", "All") else None; hit = True
        if not hit:
            raise DashboardError(f"no filter on {key!r}; add_filter first")
        return f"default {op.get('value')} on filter {key}"
    if name == "apply_preset":
        key = str(op.get("preset") or op.get("name") or "").lower()
        pre = PRESETS.get(key)
        if not pre:
            raise DashboardError(f"unknown preset {key!r}; presets: {', '.join(PRESETS)}")
        if pre.get("theme"):
            d["theme"] = {**(d.get("theme") or {}), **pre["theme"]}
        if pre.get("layout"):
            d["layout"] = {**(d.get("layout") or {}), **pre["layout"]}
        if pre.get("mode"):
            d["interactivity"] = {**(d.get("interactivity") or {}), "mode": pre["mode"]}
        if pre.get("panel_style"):
            for p_ in d["panels"]:
                cur = dict(p_.get("chart") or {}); cur["style"] = sorted(set((cur.get("style") or []) + pre["panel_style"])); p_["chart"] = cur
        if pre.get("all_w"):
            for p_ in d["panels"]:
                p_["w"] = pre["all_w"]
        if pre.get("max_panels") and len(d["panels"]) > pre["max_panels"] and op.get("trim", True):
            keep = [p_ for p_ in d["panels"] if p_.get("type") != "table"][: pre["max_panels"]]
            d["panels"] = keep
        return f"preset {key}: {pre['label']}"
    if name == "tidy":                                       # consistent titles, palette, notes, order of KPIs by importance
        import re as _re
        for p_ in d["panels"]:
            t = str(p_.get("title") or "")
            if t and (t.isupper() or t.islower()):
                p_["title"] = t.title()
            p_["title"] = _re.sub(r"\s+", " ", p_.get("title") or "").strip()
            cur = dict(p_.get("chart") or {})
            cur.pop("colors", None)                         # one palette (the theme's) across panels
            p_["chart"] = cur
        for k in d["kpis"]:
            t = str(k.get("label") or "")
            if t and (t.isupper() or t.islower()):
                k["label"] = t.title()
        from .planner import _balance
        d["panels"] = _balance(d["panels"])
        return "tidied: title case, one palette, balanced rows"
    if name == "rename_all":
        mapping = op.get("map") or op.get("titles") or {}
        n = 0
        for p_ in d["panels"]:
            for k, v in mapping.items():
                if p_["id"] == k or (p_.get("title") or "").lower() == str(k).lower():
                    p_["title"] = str(v); n += 1
        for kk in d["kpis"]:
            for k, v in mapping.items():
                if kk["id"] == k or (kk.get("label") or "").lower() == str(k).lower():
                    kk["label"] = str(v); n += 1
        return f"renamed {n} item(s)"
    return name


def _targets(d: Dict[str, Any], op: Dict[str, Any]) -> List[int]:
    """Panel indexes an op applies to: id/ids/panel (id, number, title) or all / by type."""
    keys = _list(op.get("ids") or op.get("panels") or op.get("id") or op.get("panel"))
    if not keys or any(str(k).lower() in ("all", "*") for k in keys):
        typ = str(op.get("type_filter") or op.get("of_type") or "").lower()
        return [i for i, p_ in enumerate(d["panels"]) if (not typ or p_.get("type") == typ) and p_.get("type") != "text"]
    out = []
    for k in keys:
        if str(k).lower().startswith("type:"):
            out += [i for i, p_ in enumerate(d["panels"]) if p_.get("type") == str(k)[5:].lower()]
        else:
            out.append(_find(d["panels"], k, "panel"))
    return sorted(set(out))


# --------------------------------------------------------------------------- #
# Views
# --------------------------------------------------------------------------- #

def outline(d: Dict[str, Any]) -> Dict[str, Any]:
    last = d["builds"][-1] if d.get("builds") else None
    return {"dashboard_id": d["dashboard_id"], "version": d.get("version"), "title": d["title"], "subtitle": d.get("subtitle", ""), "status": d.get("status"),
            "env": d.get("env"), "db": d.get("db"), "theme": d.get("theme", {}).get("preset"), "mode": (d.get("interactivity") or {}).get("mode"),
            "kpis": [{"id": k["id"], "label": k["label"], "dataset": k.get("dataset"), "measure": k.get("measure"), "agg": k.get("agg")} for k in d.get("kpis", [])],
            "panels": [{"id": p["id"], "title": p["title"], "type": p["type"], "dataset": p.get("dataset"), "x": p.get("x"), "y": p.get("y"), "series_by": p.get("series_by"), "w": p.get("w"), "h": p.get("h")} for p in d.get("panels", [])],
            "filters": [{"id": f["id"], "label": f["label"], "column": f["column"], "type": f["type"]} for f in (d.get("interactivity") or {}).get("filters", [])],
            "pages": [{"id": pg["id"], "title": pg["title"], "panels": pg["panels"], "kpis": pg["kpis"]} for pg in (d.get("pages") or [])],
            "brand": {k: d.get("theme", {}).get(k) for k in ("palette_from", "header_image", "footer_image", "watermark") if d.get("theme", {}).get(k)},
            "time": d.get("time"), "layout": d.get("layout"), "created_at": d.get("created_at"), "updated_at": d.get("updated_at"),
            "annotations": {p["id"]: len(p.get("annotations") or []) for p in d.get("panels", []) if p.get("annotations")},
            "compare_panels": [p["id"] for p in d.get("panels", []) if p.get("compare") == "previous_period"],
            "drill_paths": {p["id"]: p.get("drill_path") for p in d.get("panels", []) if p.get("drill_path")},
            "history": (d.get("history") or [])[-6:], "last_build": {"version": last["version"], "file": last["file"], "warnings": last.get("warnings", []), "qa": last.get("qa")} if last else None,
            "usage": "update_dashboard(ops) changes it (new version), build_dashboard renders the HTML (and a PNG preview); get_dashboard(version=N) reads an older version."}
