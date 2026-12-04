"""
The communicator between the planner and the frontend engine.

prepare(user_id, conversation_id, dashboard) resolves every KPI, panel and filter of a plan against the datasets of
the conversation (DuckDB over the parquet files) and returns a BUILD MANIFEST:
  * per panel: a data "cube" -- rows aggregated at the finest grain the page needs (the panel's own dimensions plus
    every filter / cross-filter dimension that exists in its dataset) so the browser can re-aggregate when the user
    filters or clicks, without a server; plus the chart keys (type, x, series, look) validated with the same
    validator render_chart uses
  * per KPI: value, previous-period value, delta, target, sparkline series
  * per filter: the option list (or min/max) from the data
  * cross-filter dimensions shared between panels
  * ISSUES: errors (the build must not proceed: missing dataset/column, nothing resolvable) and warnings (capped
    rows, non-numeric measure switched to count, a filter column no panel has...) that go back to the planner
Nothing here touches Oracle: datasets were extracted read-only earlier; the manifest is pure derived data.
"""
from __future__ import annotations

import datetime as dt
import logging
import math
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from .. import datasets
from ..config import get_config
from . import spec as dspec

log = logging.getLogger("daa.dashboard.handoff")

CUBE_MAX_ROWS = 20000
TABLE_MAX_ROWS = 2000
SCATTER_MAX_ROWS = 5000
OPTIONS_MAX = 200
TOTAL_ROWS_SOFT_CAP = 120000          # across all panels: beyond this the page gets heavy; warn and cap top categories
NUMERIC = ("INT", "DOUBLE", "DECIMAL", "FLOAT", "HUGEINT", "REAL", "NUMERIC")
TIMEY = ("DATE", "TIMESTAMP")


class _DS:
    """One dataset: columns (case-insensitive lookup), types, DuckDB relation."""

    def __init__(self, user_id: int, conversation_id: int, name: str) -> None:
        self.meta = datasets.get_meta(user_id, conversation_id, name)
        if not self.meta:
            raise dspec.DashboardError(f"No dataset named {name!r} in this conversation")
        self.name = self.meta["name"]
        self.columns: List[str] = list(self.meta["columns"])
        self.types: Dict[str, str] = {c: str(t).upper() for c, t in zip(self.meta["columns"], self.meta.get("types") or [])}
        self.lower = {c.lower(): c for c in self.columns}
        pq, _ = datasets._paths(user_id, conversation_id, self.name)
        self.path = str(pq)
        self.rows = int(self.meta.get("row_count") or 0)

    def col(self, name: str) -> Optional[str]:
        return self.lower.get(str(name or "").strip().lower())

    def is_num(self, c: str) -> bool:
        return any(k in self.types.get(c, "") for k in NUMERIC)

    def is_time(self, c: str) -> bool:
        t = self.types.get(c, "")
        if any(k in t for k in TIMEY):
            return True
        # yyyymmdd / yyyy-mm / ISO text keys count as time axes (checked on the stats min or the sample values)
        return looks_like_time(c, self.meta)

    def time_expr(self, c: str, grain: str) -> str:
        q = f'"{c}"'
        if any(k in self.types.get(c, "") for k in TIMEY):
            base = f"CAST({q} AS TIMESTAMP)"
        else:
            base = f"COALESCE(TRY_STRPTIME(CAST({q} AS VARCHAR), '%Y%m%d'), TRY_STRPTIME(CAST({q} AS VARCHAR), '%Y-%m-%d'), TRY_STRPTIME(CAST({q} AS VARCHAR), '%Y-%m'), TRY_STRPTIME(CAST({q} AS VARCHAR), '%Y%m'))"
        if grain in ("day", "week", "month", "quarter", "year"):
            return f"strftime(date_trunc('{grain}', {base}), " + ("'%Y-%m-%d'" if grain in ("day", "week") else "'%Y-%m'" if grain == "month" else "'%Y-%m'" if grain == "quarter" else "'%Y'") + ")"
        return f"strftime({base}, '%Y-%m-%d')"


DATE_RE = re.compile(r"^(\d{4}-\d{2}(-\d{2})?([T ]\d{2}:\d{2})?|\d{8}|\d{6})$")


def looks_like_time(c: str, meta: Dict[str, Any]) -> bool:
    """A text/number column whose values are dates (ISO, yyyymmdd, yyyymm) -- judged on stats min or the sample."""
    st = next((s for s in meta.get("stats") or [] if s.get("name") == c), {})
    mn = str(st.get("min") or "")
    if mn:
        return bool(DATE_RE.match(mn[:19])) and not (mn.isdigit() and len(mn) not in (6, 8))
    try:
        i = list(meta.get("columns") or []).index(c)
    except ValueError:
        return False
    vals = [str(r[i]) for r in (meta.get("sample") or []) if i < len(r) and r[i] not in (None, "")]
    return bool(vals) and all(DATE_RE.match(v[:19]) for v in vals[:8]) and not any(v.isdigit() and len(v) not in (6, 8) for v in vals[:8])


def _agg_sql(agg: str, col: Optional[str], time_col: Optional[str] = None) -> str:
    q = f'"{col}"' if col else None
    if agg == "count" or not q:
        return f"COUNT({q})" if q else "COUNT(*)"
    if agg == "count_distinct":
        return f"COUNT(DISTINCT {q})"
    if agg == "avg":
        return f"AVG({q})"
    if agg == "min":
        return f"MIN({q})"
    if agg == "max":
        return f"MAX({q})"
    if agg == "last":
        return f"arg_max({q}, \"{time_col}\")" if time_col else f"LAST({q})"
    if agg == "none":
        return f"ANY_VALUE({q})"
    return f"SUM({q})"


def _js(v: Any) -> Any:
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    return datasets._js(v)


def _where(ds: _DS, extra: str) -> str:
    """A small, read-only WHERE fragment from the plan ("REGION = 'SOUTH'"); rejected when it is not a plain predicate."""
    w = (extra or "").strip().rstrip(";")
    if not w:
        return ""
    if re.search(r"\b(select|insert|update|delete|drop|alter|create|union|;|--|/\*)", w, re.I):
        raise dspec.DashboardError(f"filter {w!r} is not a plain predicate")
    return " WHERE " + w


def _grain_for(ds: _DS, x: str, requested: str, con) -> str:
    if requested in ("day", "week", "month", "quarter", "year"):
        return requested
    try:
        mn, mx = con.execute(f'SELECT MIN({ds.time_expr(x, "")}), MAX({ds.time_expr(x, "")}) FROM read_parquet(?)', [ds.path]).fetchone()
        if mn and mx:
            d0 = dt.datetime.fromisoformat(str(mn)[:10]); d1 = dt.datetime.fromisoformat(str(mx)[:10])
            span = (d1 - d0).days
            return "day" if span <= 120 else "week" if span <= 400 else "month" if span <= 1500 else "quarter" if span <= 4000 else "year"
    except Exception:  # noqa: BLE001
        pass
    return "day"


WINDOW_RE = re.compile(r"^(?:last|past|previous)\s+(\d{1,3})\s+(day|week|month|quarter|year)s?$")


def window_bounds(ds: "_DS", tcol: str, window: str, con) -> Optional[Dict[str, str]]:
    """{start, end, prev_start} ISO dates for a window spec ("last 90 days", "year to date", "current month",
    "previous month") relative to the newest date in the dataset; None when no window / not parseable."""
    w = (window or "").strip().lower()
    if not w or w in ("all", "everything", "all data", "full"):
        return None
    try:
        mn, mx = con.execute(f'SELECT MIN({ds.time_expr(tcol, "")}), MAX({ds.time_expr(tcol, "")}) FROM read_parquet(?)', [ds.path]).fetchone()
        if not mx:
            return None
        end = dt.date.fromisoformat(str(mx)[:10])
    except Exception:  # noqa: BLE001
        return None
    m = WINDOW_RE.match(w)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        days = {"day": 1, "week": 7, "month": 30, "quarter": 91, "year": 365}[unit] * n
        start = end - dt.timedelta(days=days - 1)
        return {"start": start.isoformat(), "end": end.isoformat(), "prev_start": (start - dt.timedelta(days=days)).isoformat(), "label": f"last {n} {unit}{'s' if n != 1 else ''}"}
    if w in ("ytd", "year to date", "this year"):
        start = end.replace(month=1, day=1)
        return {"start": start.isoformat(), "end": end.isoformat(), "prev_start": start.replace(year=start.year - 1).isoformat(), "label": "year to date"}
    if w in ("this month", "current month", "mtd", "month to date"):
        start = end.replace(day=1)
        prev = (start - dt.timedelta(days=1)).replace(day=1)
        return {"start": start.isoformat(), "end": end.isoformat(), "prev_start": prev.isoformat(), "label": "current month"}
    if w in ("last month", "previous month"):
        first_this = end.replace(day=1)
        last_prev = first_this - dt.timedelta(days=1)
        start = last_prev.replace(day=1)
        prev = (start - dt.timedelta(days=1)).replace(day=1)
        return {"start": start.isoformat(), "end": last_prev.isoformat(), "prev_start": prev.isoformat(), "label": "previous month"}
    if w in ("this quarter", "current quarter", "qtd"):
        q0 = ((end.month - 1) // 3) * 3 + 1
        start = end.replace(month=q0, day=1)
        prev_m = q0 - 3
        prev = start.replace(month=prev_m) if prev_m >= 1 else start.replace(year=start.year - 1, month=prev_m + 12)
        return {"start": start.isoformat(), "end": end.isoformat(), "prev_start": prev.isoformat(), "label": "current quarter"}
    return None


def _window_pred(ds: "_DS", tcol: str, wb: Dict[str, str], include_prev: bool) -> str:
    lo = wb["prev_start"] if include_prev else wb["start"]
    return f"({ds.time_expr(tcol, 'day')} >= '{lo}' AND {ds.time_expr(tcol, 'day')} <= '{wb['end']}')"


def _and(where: str, pred: str) -> str:
    if not pred:
        return where
    return (where + " AND " + pred) if where else (" WHERE " + pred)


def highlights(manifest: Dict[str, Any], max_items: int = 6) -> List[str]:
    """Deterministic findings from the manifest numbers (KPI deltas, dominant categories, trend direction):
    the 'Highlights' panel text. Nothing is invented -- every line quotes a number that is on the page."""
    out: List[Tuple[float, str]] = []

    def fmt(v: Any, kind: str = "number") -> str:
        if not isinstance(v, (int, float)):
            return str(v)
        if kind == "percent":
            return f"{v:.1f}%"
        a = abs(v)
        if a >= 1e9:
            return f"{v / 1e9:.2f}B"
        if a >= 1e6:
            return f"{v / 1e6:.2f}M"
        if a >= 1e4:
            return f"{v / 1e3:.1f}K"
        if a < 1:
            return f"{v:.3g}"
        return f"{v:,.0f}" if float(v).is_integer() else f"{v:,.2f}"
    for k in manifest.get("kpis") or []:
        if isinstance(k.get("delta_pct"), (int, float)) and k.get("compare") not in (None, "none"):
            d = k["delta_pct"]
            word = "up" if d > 0 else "down" if d < 0 else "flat"
            good = k.get("good_when", "up")
            tone = "" if good == "none" or d == 0 else (" (good)" if (d > 0) == (good == "up") else " (worth a look)")
            out.append((abs(d) + 100, f"**{k['label']}** is {word} {abs(d):.1f}% {k.get('compare_note') or ''} at {fmt(k.get('value'), k.get('format') or 'number')}{tone}".replace("  ", " ")))
        elif isinstance(k.get("delta"), (int, float)) and k.get("compare") == "target":
            out.append((50 + abs(k.get("delta_pct") or 0), f"**{k['label']}** is {fmt(k.get('value'))}, {'above' if k['delta'] >= 0 else 'below'} the target by {fmt(abs(k['delta']))}" + (f" ({abs(k['delta_pct']):.1f}%)" if isinstance(k.get("delta_pct"), (int, float)) else "")))
    for p in manifest.get("panels") or []:
        cube = p.get("cube") or {}
        if not cube.get("rows") or p.get("type") in ("table", "text", "scatter", "histogram", "boxplot", "heatmap"):
            continue
        x, meas = cube.get("x"), (cube.get("measures") or [None])[0]
        if not x or not meas:
            continue
        xi, mi = cube["columns"].index(x), cube["columns"].index(meas)
        totals: Dict[str, float] = {}
        for r in cube["rows"]:
            v = r[mi]
            if isinstance(v, (int, float)):
                totals[str(r[xi])] = totals.get(str(r[xi]), 0.0) + v
        if not totals:
            continue
        if cube.get("time"):
            keys = sorted(totals)
            win = p.get("window") or {}
            if win.get("start"):
                keys = [k_ for k_ in keys if k_ >= win["start"]]
            grain = cube["time"]["grain"]
            partial = False
            if len(keys) >= 3 and grain in ("week", "month", "quarter", "year") and win.get("end"):
                # the last bucket is partial when it does not reach the window end (a week cut on Tuesday, a month on the 12th)
                try:
                    last_d = dt.date.fromisoformat(keys[-1][:10] if grain in ("week", "day") else keys[-1][:7] + "-01")
                    span = {"week": 6, "month": 27, "quarter": 89, "year": 364}[grain]
                    partial = (last_d + dt.timedelta(days=span)) > dt.date.fromisoformat(win["end"])
                except ValueError:
                    partial = False
            if len(keys) >= 3 and grain in ("week", "month", "quarter", "year") and not win.get("end"):
                med = sorted(totals[k_] for k_ in keys[:-1])[len(keys[:-1]) // 2]
                partial = med and totals[keys[-1]] < 0.4 * med
            use = keys[:-1] if partial else keys
            if len(use) >= 2:
                last, prev = totals[use[-1]], totals[use[-2]]
                if prev:
                    ch = (last - prev) / abs(prev) * 100
                    out.append((abs(ch) + 20, f"**{p['title']}**: latest {'complete ' if partial else ''}{grain} ({use[-1]}) is {fmt(last)}, {'up' if ch >= 0 else 'down'} {abs(ch):.1f}% vs the {grain} before"))
                peak = max(use, key=lambda kk: totals[kk])
                if peak != use[-1]:
                    out.append((10, f"**{p['title']}** peaked at {fmt(totals[peak])} in {peak}"))
        else:
            tot = sum(totals.values())
            if tot:
                top = max(totals, key=lambda kk: totals[kk])
                share = totals[top] / tot * 100
                out.append((share, f"**{p['title']}**: {top} leads with {fmt(totals[top])} ({share:.0f}% of the total across {len(totals)} {str(x).replace('_', ' ').lower()} values)"))
                if len(totals) >= 3:
                    low = min(totals, key=lambda kk: totals[kk])
                    out.append((5, f"**{p['title']}**: {low} is lowest at {fmt(totals[low])}"))
    out.sort(key=lambda t: -t[0])
    seen: set = set(); lines: List[str] = []
    for _, line in out:
        if line not in seen:
            seen.add(line); lines.append(line)
    return lines[:max_items]


def _luma(hex_: str) -> float:
    try:
        h = hex_.lstrip("#"); r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    except (ValueError, IndexError):
        return 128.0


def static_qa(manifest: Dict[str, Any]) -> List[Dict[str, str]]:
    """Checks that need no browser: empty panels, null KPIs, duplicate panels, crowded series, contrast, size."""
    issues: List[Dict[str, str]] = []
    seen: Dict[str, str] = {}
    for p in manifest.get("panels") or []:
        cube = p.get("cube")
        if p.get("type") == "text":
            continue
        if cube is not None and not cube.get("rows"):
            issues.append({"level": "warning", "where": p["id"], "text": f"panel \"{p.get('title')}\" has no rows (empty after the window / filter)", "fix": "widen the window or check the filter"})
        sig = f"{p.get('type')}|{p.get('dataset')}|{(cube or {}).get('x')}|{(cube or {}).get('y')}|{(cube or {}).get('series_by')}"
        if sig in seen:
            issues.append({"level": "info", "where": p["id"], "text": f"same data and type as panel {seen[sig]}", "fix": "remove one or change the breakdown"})
        seen[sig] = p["id"]
        sb = (cube or {}).get("series_by")
        if sb and cube and sb in cube["columns"]:
            si = cube["columns"].index(sb)
            n = len({str(r[si]) for r in cube["rows"]})
            if n > 12:
                issues.append({"level": "info", "where": p["id"], "text": f"{n} series by {sb}; the page keeps the 12 largest", "fix": "use top N or a treemap"})
        if p.get("type") in ("pie", "doughnut") and cube and cube.get("x") in cube["columns"]:
            xi = cube["columns"].index(cube["x"])
            n = len({str(r[xi]) for r in cube["rows"]})
            if n > 8:
                issues.append({"level": "info", "where": p["id"], "text": f"{n} slices in a {p['type']}; consider a bar or set limit", "fix": "set_panel_type bar or set_panel_dimension limit"})
    for k in manifest.get("kpis") or []:
        if k.get("value") is None:
            issues.append({"level": "warning", "where": k["id"], "text": f"KPI \"{k.get('label')}\" has no value (null)", "fix": "check the measure / filter / window"})
    th = (manifest.get("dashboard") or {}).get("theme") or {}
    acc, preset = th.get("accent") or "#0076BC", th.get("preset")
    if preset == "dark" and _luma(acc) < 70:
        issues.append({"level": "warning", "where": "theme", "text": f"accent {acc} is very dark on the dark theme (low contrast)", "fix": "use a lighter accent"})
    if preset != "dark" and _luma(acc) > 215:
        issues.append({"level": "warning", "where": "theme", "text": f"accent {acc} is very light on a light theme (low contrast)", "fix": "use a darker accent"})
    return issues


# --------------------------------------------------------------------------- #
# prepare
# --------------------------------------------------------------------------- #

def prepare(user_id: int, conversation_id: int, dash: Dict[str, Any]) -> Dict[str, Any]:
    import duckdb
    try:
        from ..datasets import _ensure_cwd
        _ensure_cwd()
    except Exception:  # noqa: BLE001
        pass
    issues: List[Dict[str, str]] = []
    t0 = time.time()
    con = duckdb.connect(database=":memory:")
    cache: Dict[str, _DS] = {}

    def ds_for(name: str, where: str) -> Optional[_DS]:
        try:
            if name not in cache:
                cache[name] = _DS(user_id, conversation_id, name)
            return cache[name]
        except dspec.DashboardError as exc:
            issues.append({"level": "error", "where": where, "text": str(exc), "fix": "extract/analyze the dataset first or point the panel at an existing one (list_datasets)"})
            return None

    try:
        static = (dash.get("interactivity") or {}).get("mode") == "static"
        filters = [] if static else _resolve_filters(dash, ds_for, con, issues)
        cross = _cross_dims(dash, ds_for) if ((dash.get("interactivity") or {}).get("cross_filter") and not static) else {}
        panels = []
        total_rows = 0
        for p in dash.get("panels", []):
            try:
                m = _panel_manifest(p, dash, ds_for, con, filters, cross, issues)
            except dspec.DashboardError as exc:
                issues.append({"level": "error", "where": p["id"], "text": str(exc), "fix": "fix the panel's dataset/columns with update_panel or remove it"})
                m = None
            except Exception as exc:  # noqa: BLE001
                log.exception("panel %s failed", p.get("id"))
                issues.append({"level": "error", "where": p["id"], "text": f"{type(exc).__name__}: {str(exc)[:200]}", "fix": "simplify the panel (fewer dimensions) or change its type"})
                m = None
            if m:
                total_rows += len(m.get("cube", {}).get("rows") or [])
                panels.append(m)
        if total_rows > TOTAL_ROWS_SOFT_CAP:
            issues.append({"level": "warning", "where": "page", "text": f"the page carries {total_rows:,} cube rows; it will load slowly", "fix": "aggregate datasets to a coarser grain or add limit (top N) to the widest panels"})
        kpis = []
        for k in dash.get("kpis", []):
            try:
                kpis.append(_kpi_manifest(k, dash, ds_for, con, issues))
            except dspec.DashboardError as exc:
                issues.append({"level": "error", "where": k["id"], "text": str(exc), "fix": "fix the KPI's dataset/measure with update_kpi or remove it"})
            except Exception as exc:  # noqa: BLE001
                log.exception("kpi %s failed", k.get("id"))
                issues.append({"level": "error", "where": k["id"], "text": f"{type(exc).__name__}: {str(exc)[:200]}", "fix": "simplify the KPI"})
    finally:
        con.close()
    if not panels and not kpis:
        issues.append({"level": "error", "where": "dashboard", "text": "nothing could be resolved: no panel or KPI has usable data", "fix": "check list_datasets and the column names"})
    errors = [i for i in issues if i["level"] == "error"]
    theme_out = _resolve_brand(user_id, conversation_id, dash.get("theme") or {}, issues)
    # the Highlights panel: computed findings from the numbers that are on the page
    pre = {"kpis": kpis, "panels": panels}
    for p in panels:
        if p.get("type") == "text" and p.get("highlights"):
            lines = highlights(pre, int(p.get("max_items") or 6))
            p["text"] = ("\n".join("- " + ln for ln in lines) if lines else "_Nothing stands out yet: add KPIs with a comparison or panels with a breakdown._")
            p["highlight_lines"] = lines
    issues += static_qa({"panels": panels, "kpis": kpis, "dashboard": {"theme": theme_out}})
    resolved_ids = {p["id"] for p in panels}
    resolved_k = {k["id"] for k in kpis}
    pages = [{"id": pg["id"], "title": pg["title"], "note": pg.get("note", ""), "panels": [x for x in pg["panels"] if x in resolved_ids], "kpis": [x for x in pg["kpis"] if x in resolved_k]}
             for pg in (dash.get("pages") or [{"id": "pg1", "title": "Overview", "panels": [p["id"] for p in dash.get("panels", [])], "kpis": [k["id"] for k in dash.get("kpis", [])]}])]
    pages = [pg for pg in pages if pg["panels"] or pg["kpis"]] or pages[:1]
    manifest = {"dashboard": {**{k: dash.get(k) for k in ("dashboard_id", "version", "title", "subtitle", "purpose", "audience", "notes", "layout", "interactivity", "time", "env", "db")}, "theme": theme_out},
                "pages": pages,
                "panels": panels, "kpis": kpis, "filters": filters, "cross_dims": sorted({d for ds in cross.values() for d in ds}),
                "sources": _sources(dash, cache), "issues": issues, "ok": not errors,
                "stats": {"panels": len(panels), "kpis": len(kpis), "cube_rows": total_rows, "datasets": sorted(cache.keys()), "elapsed_ms": int((time.time() - t0) * 1000)}}
    return manifest


def _resolve_brand(user_id: int, conversation_id: int, theme: Dict[str, Any], issues: List[Dict[str, str]]) -> Dict[str, Any]:
    """Theme for the page: colours derived from palette_from images (unless an accent was set explicitly) and the
    header / footer / watermark images embedded as data URLs."""
    from .. import images
    out = dict(theme)
    pals = []
    for src in theme.get("palette_from") or []:
        try:
            data, ext = images.load_source(user_id, conversation_id, src)
            pal = images.palette(data, ext)
            if not pal["colors"]:
                issues.append({"level": "warning", "where": "theme", "text": f"{src} has no usable colours (greys/white only); palette unchanged", "fix": "use another image or set accent/palette directly"})
                continue
            pals.append(pal)
        except Exception as exc:  # noqa: BLE001
            issues.append({"level": "warning", "where": "theme", "text": f"palette image {src}: {str(exc)[:120]}", "fix": "check list_files / list_documents for the source"})
    if pals:
        merged = images.merge_palettes(pals)
        out["palette"] = merged["colors"]
        if not theme.get("accent_explicit"):
            out["accent"] = merged["accent"]
        out["brand"] = {"accent": merged["accent"], "heading": merged.get("heading"), "surface_tint": merged.get("surface_tint"), "on_accent_text": merged.get("on_accent_text"),
                        "colors": merged["colors"], "sources": list(theme.get("palette_from") or []), "note": merged.get("note", "")}
    for key, max_px in (("header_image", 600), ("footer_image", 400), ("watermark", 1200)):
        item = theme.get(key)
        if not item:
            continue
        try:
            data, ext = images.resolve(user_id, conversation_id, item["source"])
            data, ext = _shrink(data, ext, max_px)
            out[key] = {**item, "data_url": images.data_url(data, ext)}
        except Exception as exc:  # noqa: BLE001
            issues.append({"level": "warning", "where": "theme", "text": f"{key} {item.get('source')}: {str(exc)[:120]}", "fix": "check the image source (list_files / list_documents)"})
            out[key] = None
    for key, max_px in (("title_mark", 200), ("favicon", 64), ("background_image", 1600)):
        item = theme.get(key)
        if not item:
            continue
        try:
            data, ext = images.resolve(user_id, conversation_id, item["source"])
            data, ext = _shrink(data, ext, max_px)
            if key == "background_image":
                data, ext = images.with_opacity(data, ext, item.get("opacity", 0.08), max_px)
            out[key] = {**item, "data_url": images.data_url(data, ext)}
        except Exception as exc:  # noqa: BLE001
            issues.append({"level": "warning", "where": "theme", "text": f"{key} {item.get('source')}: {str(exc)[:120]}", "fix": "check the image source (list_files / list_documents)"})
            out[key] = None
    if theme.get("logo") and not out.get("header_image"):
        try:
            data, ext = images.resolve(user_id, conversation_id, theme["logo"])
            data, ext = _shrink(data, ext, 600)
            out["logo_data_url"] = images.data_url(data, ext)
        except Exception as exc:  # noqa: BLE001
            issues.append({"level": "warning", "where": "theme", "text": f"logo {theme['logo']}: {str(exc)[:120]}", "fix": ""})
    return out


def _shrink(data: bytes, ext: str, max_px: int):
    if ext == "svg":
        return data, ext
    from .. import images
    try:
        im = images._open(data)
        if max(im.size) <= max_px:
            return data, ext
        from PIL import Image as _I
        import io as _io
        scale = max_px / max(im.size)
        im = im.convert("RGBA").resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), _I.LANCZOS)
        buf = _io.BytesIO(); im.save(buf, format="PNG")
        return buf.getvalue(), "png"
    except Exception:  # noqa: BLE001
        return data, ext


def _sources(dash: Dict[str, Any], cache: Dict[str, _DS]) -> List[Dict[str, Any]]:
    out = []
    for name, ds in cache.items():
        m = ds.meta
        out.append({"dataset": name, "kind": m.get("kind"), "rows": m.get("row_count"), "query_id": m.get("query_id"), "purpose": m.get("purpose", ""),
                    "sql": (m.get("sql") or "")[:4000], "inputs": m.get("inputs") or [], "created_at": m.get("created_at")})
    return out


def _resolve_filters(dash, ds_for, con, issues) -> List[Dict[str, Any]]:
    out = []
    inter = dash.get("interactivity") or {}
    names = [p["dataset"] for p in dash.get("panels", []) if p.get("dataset")] + [k["dataset"] for k in dash.get("kpis", []) if k.get("dataset")]
    for f in inter.get("filters") or []:
        # which datasets carry the column
        carriers = []
        for n in dict.fromkeys(([f["dataset"]] if f.get("dataset") else []) + names):
            ds = ds_for(n, f["id"])
            if ds and ds.col(f["column"]):
                carriers.append(ds)
        if not carriers:
            issues.append({"level": "warning", "where": f["id"], "text": f"filter column {f['column']} is in none of the panel datasets; filter dropped", "fix": "add the column to the datasets or remove the filter"})
            continue
        ds = carriers[0]
        c = ds.col(f["column"])
        item = {**f, "column": c, "datasets": [d.name for d in carriers]}
        try:
            if f["type"] in ("daterange", "range"):
                if ds.is_time(c) and f["type"] == "daterange":
                    mn, mx = con.execute(f'SELECT MIN({ds.time_expr(c, "")}), MAX({ds.time_expr(c, "")}) FROM read_parquet(?)', [ds.path]).fetchone()
                else:
                    mn, mx = con.execute(f'SELECT MIN("{c}"), MAX("{c}") FROM read_parquet(?)', [ds.path]).fetchone()
                    if f["type"] == "daterange":
                        item["type"] = "range" if ds.is_num(c) else "select"
                item["min"], item["max"] = _js(mn), _js(mx)
            if item["type"] in ("select", "multiselect", "search"):
                rows = con.execute(f'SELECT "{c}", COUNT(*) AS n FROM read_parquet(?) GROUP BY 1 ORDER BY n DESC NULLS LAST LIMIT {OPTIONS_MAX + 1}', [ds.path]).fetchall()
                opts = [_js(r[0]) for r in rows if r[0] is not None][:OPTIONS_MAX]
                if len(rows) > OPTIONS_MAX and item["type"] != "search":
                    issues.append({"level": "warning", "where": f["id"], "text": f"{f['column']} has more than {OPTIONS_MAX} values; the filter became a search box", "fix": ""})
                    item["type"] = "search"
                item["options"] = sorted(opts, key=lambda v: (str(v).lower()))
                if ds.is_time(c) and item["type"] == "select":
                    item["options"] = sorted(opts, key=str)
        except Exception as exc:  # noqa: BLE001
            issues.append({"level": "warning", "where": f["id"], "text": f"filter options unavailable: {str(exc)[:120]}", "fix": ""})
        out.append(item)
    return out


def _cross_dims(dash, ds_for) -> Dict[str, List[str]]:
    """panel id -> dimension columns that other panels share (click a bar -> filter the rest)."""
    panels = dash.get("panels", [])
    dims_by_panel: Dict[str, List[str]] = {}
    for p in panels:
        ds = ds_for(p["dataset"], p["id"]) if p.get("dataset") else None
        if not ds:
            continue
        cands = [p.get("cross_filter_dim"), p.get("x"), p.get("series_by")]
        dims = []
        for c in cands:
            cc = ds.col(c) if c else None
            if cc and not ds.is_time(cc) and cc not in dims and p["type"] not in ("scatter", "histogram", "table", "text", "boxplot"):
                dims.append(cc)
        dims_by_panel[p["id"]] = dims
    # a dimension is cross-filterable when at least two panels' datasets carry it (same column name)
    carriers: Dict[str, int] = {}
    for p in panels:
        ds = ds_for(p["dataset"], p["id"]) if p.get("dataset") else None
        if not ds:
            continue
        for d in {d for dims in dims_by_panel.values() for d in dims}:
            if ds.col(d):
                carriers[d] = carriers.get(d, 0) + 1
    return {pid: [d for d in dims if carriers.get(d, 0) >= 2] for pid, dims in dims_by_panel.items()}


def _panel_manifest(p, dash, ds_for, con, filters, cross, issues) -> Optional[Dict[str, Any]]:
    ptype = p["type"]
    base = {k: p.get(k) for k in ("id", "title", "subtitle", "type", "w", "h", "note", "chart", "sort", "limit", "filters_apply", "y2",
                                  "annotations", "compare", "format", "decimals", "totals", "heat", "color_by_sign", "divider", "highlights", "max_items", "target")}
    if ptype == "text":
        base["text"] = p.get("text", "")
        return base
    ds = ds_for(p["dataset"], p["id"])
    if not ds:
        return None
    base["dataset"] = ds.name
    where = _where(ds, p.get("filter", ""))
    grain = (dash.get("time") or {}).get("grain") or "auto"
    # the dashboard's time window (and the previous window when the panel compares periods)
    tconf = dash.get("time") or {}
    tcol_global = ds.col(tconf.get("column")) if tconf.get("column") else None
    x_is_time = bool(p.get("x") and ds.col(p["x"]) and ds.is_time(ds.col(p["x"])))
    wcol = ds.col(p["x"]) if x_is_time else (tcol_global or next((c for c in ds.columns if ds.is_time(c)), None))
    wb = window_bounds(ds, wcol, tconf.get("window", ""), con) if (wcol and tconf.get("window")) else None
    compare = p.get("compare") == "previous_period" and x_is_time
    if wb:
        where = _and(where, _window_pred(ds, wcol, wb, include_prev=compare))
        base["window"] = {**wb, "column": wcol, "compare": compare}
        if x_is_time:
            g_ = _grain_for(ds, wcol, grain, con)
            span = {"week": 6, "month": 27, "quarter": 89, "year": 364}.get(g_)
            if span:
                try:
                    end_d = dt.date.fromisoformat(wb["end"])
                    bucket_start = {"week": end_d - dt.timedelta(days=end_d.weekday()), "month": end_d.replace(day=1), "quarter": end_d.replace(month=((end_d.month - 1) // 3) * 3 + 1, day=1), "year": end_d.replace(month=1, day=1)}[g_]
                    base["window"]["partial_last"] = (bucket_start + dt.timedelta(days=span)) > end_d
                except (ValueError, KeyError):
                    pass
    elif compare:
        base["window"] = {"compare": True, "column": wcol}                        # no window: the page splits the series in two halves
    # drill-through path: every level must be a column of the dataset; the levels join the cube's dimensions
    drill_cols: List[str] = []
    for c in p.get("drill_path") or []:
        cc = ds.col(c)
        if cc:
            drill_cols.append(cc)
        else:
            issues.append({"level": "warning", "where": p["id"], "text": f"drill level {c!r} is not a column of {ds.name}; skipped", "fix": "set_drill with existing columns"})
    base["drill_path"] = drill_cols
    # extra dimensions the page needs for filtering / cross-filtering (only those the dataset has)
    extra_dims: List[str] = []
    if p.get("filters_apply", True):
        for f in filters:
            c = ds.col(f["column"])
            if c and f["type"] != "daterange":
                extra_dims.append(c)
            elif c and f["type"] == "daterange":
                extra_dims.append(c)
    for d in cross.get(p["id"], []):
        c = ds.col(d)
        if c:
            extra_dims.append(c)
    for pid, dims in cross.items():
        if pid != p["id"]:
            for d in dims:
                c = ds.col(d)
                if c:
                    extra_dims.append(c)
    for c in drill_cols:
        if c not in extra_dims:
            extra_dims.append(c)
    if ptype == "table":
        cols = [ds.col(c) for c in (p.get("columns") or []) if ds.col(c)] or ds.columns[:12]
        missing = [c for c in (p.get("columns") or []) if not ds.col(c)]
        if missing:
            issues.append({"level": "warning", "where": p["id"], "text": "columns not in the dataset: " + ", ".join(missing), "fix": "check list_datasets for the names"})
        sel = ", ".join(f'"{c}"' for c in dict.fromkeys(cols + [d for d in extra_dims if d not in cols]))
        rows = con.execute(f"SELECT {sel} FROM read_parquet(?){where} LIMIT {TABLE_MAX_ROWS + 1}", [ds.path]).fetchall()
        if len(rows) > TABLE_MAX_ROWS:
            issues.append({"level": "warning", "where": p["id"], "text": f"table shows the first {TABLE_MAX_ROWS:,} of {ds.rows:,} rows", "fix": "aggregate or filter the dataset for a complete table"})
            rows = rows[:TABLE_MAX_ROWS]
        allcols = list(dict.fromkeys(cols + [d for d in extra_dims if d not in cols]))
        base["cube"] = {"columns": allcols, "rows": [[_js(v) for v in r] for r in rows], "dims": [d for d in extra_dims if d not in cols], "measures": [], "show": cols,
                        "types": [ds.types.get(c, "") for c in allcols]}
        base["dims_filter"] = sorted(set(extra_dims))
        heat = p.get("heat") or []
        if heat == ["*"] or heat is True:
            base["heat"] = [c for c in cols if ds.is_num(c)]
        else:
            base["heat"] = [ds.col(c) for c in heat if ds.col(c) and ds.is_num(ds.col(c))]
        return base
    x = ds.col(p.get("x")) if p.get("x") else None
    if p.get("x") and not x:
        raise dspec.DashboardError(f"x column {p['x']!r} is not in dataset {ds.name}; columns: {', '.join(ds.columns[:20])}")
    ys = []
    for y in p.get("y") or []:
        c = ds.col(y)
        if not c:
            raise dspec.DashboardError(f"measure {y!r} is not in dataset {ds.name}; columns: {', '.join(ds.columns[:20])}")
        ys.append(c)
    sb = ds.col(p.get("series_by")) if p.get("series_by") else None
    if p.get("series_by") and not sb:
        raise dspec.DashboardError(f"series_by column {p['series_by']!r} is not in dataset {ds.name}")
    agg = p.get("agg") or "sum"
    if ptype in ("scatter",):
        if len(ys) < 1 and not x:
            raise dspec.DashboardError("scatter needs x and y numeric columns")
        yc = ys[0] if ys else None
        if not x or not yc or not ds.is_num(x) or not ds.is_num(yc):
            raise dspec.DashboardError("scatter needs numeric x and y columns")
        dims = [d for d in dict.fromkeys(([sb] if sb else []) + extra_dims)]
        sel = ", ".join([f'"{x}"', f'"{yc}"'] + [f'"{d}"' for d in dims])
        rows = con.execute(f"SELECT {sel} FROM read_parquet(?){where} LIMIT {SCATTER_MAX_ROWS + 1}", [ds.path]).fetchall()
        if len(rows) > SCATTER_MAX_ROWS:
            issues.append({"level": "warning", "where": p["id"], "text": f"scatter sampled to {SCATTER_MAX_ROWS:,} points", "fix": "aggregate first for a complete picture"})
            rows = rows[:SCATTER_MAX_ROWS]
        base["cube"] = {"columns": [x, yc] + dims, "rows": [[_js(v) for v in r] for r in rows], "dims": dims, "measures": [x, yc], "x": x, "y": [yc], "series_by": sb, "raw": True,
                        "types": [ds.types.get(c, "") for c in [x, yc] + dims]}
        base["dims_filter"] = sorted(set(extra_dims))
        return base
    if ptype in ("histogram", "boxplot"):
        yc = ys[0] if ys else (x if x and ds.is_num(x) else None)
        if not yc or not ds.is_num(yc):
            raise dspec.DashboardError(f"{ptype} needs one numeric column in y")
        dims = [d for d in dict.fromkeys(([sb] if sb else []) + ([x] if x and x != yc and ptype == "boxplot" else []) + extra_dims)]
        sel = ", ".join([f'"{yc}"'] + [f'"{d}"' for d in dims])
        rows = con.execute(f"SELECT {sel} FROM read_parquet(?){where} WHERE \"{yc}\" IS NOT NULL LIMIT {CUBE_MAX_ROWS + 1}" if not where else f"SELECT {sel} FROM read_parquet(?){where} AND \"{yc}\" IS NOT NULL LIMIT {CUBE_MAX_ROWS + 1}", [ds.path]).fetchall()
        if len(rows) > CUBE_MAX_ROWS:
            issues.append({"level": "warning", "where": p["id"], "text": f"{ptype} sampled to {CUBE_MAX_ROWS:,} values", "fix": ""})
            rows = rows[:CUBE_MAX_ROWS]
        base["cube"] = {"columns": [yc] + dims, "rows": [[_js(v) for v in r] for r in rows], "dims": dims, "measures": [yc], "x": x if ptype == "boxplot" else None, "y": [yc], "series_by": sb, "raw": True,
                        "types": [ds.types.get(c, "") for c in [yc] + dims]}
        base["dims_filter"] = sorted(set(extra_dims))
        return base
    # aggregated panels: bar/line/area/pie/heatmap/treemap/funnel/gauge
    if not x and ptype not in ("gauge",):
        raise dspec.DashboardError(f"panel {p['id']} needs x (the dimension or time column)")
    if not ys:
        ys = []
        agg = "count" if agg not in ("count", "count_distinct") else agg
    dims: List[str] = []
    selects: List[str] = []
    time_dim = None
    if x:
        if ds.is_time(x):
            g = _grain_for(ds, x, grain, con)
            selects.append(f'{ds.time_expr(x, g)} AS "{x}"'); time_dim = {"column": x, "grain": g}
        else:
            selects.append(f'"{x}"')
        dims.append(x)
    y_dim = ds.col(p.get("y_dim")) if ptype == "heatmap" and p.get("y_dim") else None
    if ptype == "heatmap":
        if not y_dim:
            y_dim = sb or (ys[0] if len(ys) > 1 and not ds.is_num(ys[0]) else None)
        if not y_dim:
            raise dspec.DashboardError("heatmap needs x, y_dim (rows) and a value measure")
        if y_dim in ys:
            ys = [c for c in ys if c != y_dim]
        if y_dim not in dims:
            dims.append(y_dim); selects.append(f'"{y_dim}"' if not ds.is_time(y_dim) else f'{ds.time_expr(y_dim, "day")} AS "{y_dim}"')
    if sb and sb not in dims and ptype != "heatmap":
        dims.append(sb); selects.append(f'"{sb}"')
    for d in extra_dims:
        if d not in dims:
            dims.append(d); selects.append(f'"{d}"' if not (ds.is_time(d) and d != x) else f'{ds.time_expr(d, "day")} AS "{d}"')
    measures: List[str] = []
    mexprs: List[str] = []
    aggs: Dict[str, str] = {}
    if not ys:
        measures.append("count"); mexprs.append('COUNT(*) AS "count"'); aggs["count"] = "count"
    for yc in ys:
        a = agg
        if a in ("sum", "avg", "min", "max") and not ds.is_num(yc):
            issues.append({"level": "warning", "where": p["id"], "text": f"{yc} is not numeric; counted instead of {a}", "fix": "pick a numeric measure or agg=count_distinct"})
            a = "count"
        measures.append(yc); mexprs.append(f'{_agg_sql(a, yc, x if time_dim else None)} AS "{yc}"'); aggs[yc] = a
    sql = f"SELECT {', '.join(selects + mexprs)} FROM read_parquet(?){where} GROUP BY {', '.join(str(i + 1) for i in range(len(selects)))}"
    rows = con.execute(sql + f" LIMIT {CUBE_MAX_ROWS + 1}", [ds.path]).fetchall()
    capped = False
    if len(rows) > CUBE_MAX_ROWS:
        capped = True
        # keep the top categories of x by the first measure so the page stays light
        topn = 500
        top_sql = f'SELECT "{x}" FROM ({sql}) GROUP BY 1 ORDER BY SUM("{measures[0]}") DESC NULLS LAST LIMIT {topn}' if x else None
        if top_sql:
            keep = {r[0] for r in con.execute(top_sql, [ds.path]).fetchall()}
            rows = [r for r in rows if r[0] in keep][:CUBE_MAX_ROWS]
        else:
            rows = rows[:CUBE_MAX_ROWS]
        issues.append({"level": "warning", "where": p["id"], "text": f"panel data capped at {CUBE_MAX_ROWS:,} rows (top {topn} {x} values kept)", "fix": "coarsen the grain or add limit"})
    base["cube"] = {"columns": dims + measures, "rows": [[_js(v) for v in r] for r in rows], "dims": dims, "measures": measures, "aggs": aggs, "x": x, "y": measures if ys else ["count"],
                    "series_by": sb if ptype != "heatmap" else None, "y_dim": y_dim, "time": time_dim, "capped": capped, "types": [ds.types.get(c, "") for c in dims + measures]}
    base["dims_filter"] = sorted({d for d in extra_dims if d in dims})
    base["cross"] = [d for d in cross.get(p["id"], []) if d in dims]
    # validate the chart look keys with the chat's validator on a tiny sample (so a bad "options" is caught here, not in the browser)
    try:
        from .. import filegen
        sample_spec = {"type": ptype if ptype != "gauge" else "bar", "title": p["title"], "labels": ["a", "b"], "series": [{"name": m, "values": [1, 2]} for m in measures[:1]], **(p.get("chart") or {})}
        if ptype == "heatmap":
            sample_spec.update({"y_labels": ["r1"], "series": [{"name": "v", "values": [[1, 2]]}]})
        if ptype == "treemap":
            sample_spec = {"type": "treemap", "title": p["title"], "data": [{"name": "a", "value": 1}], **(p.get("chart") or {})}
        v = filegen.validate_chart(sample_spec)
        base["chart"] = {k: v[k] for k in ("style", "colors", "legend", "title_style", "x_axis", "y_axis", "font", "series_style", "options", "x_label", "y_label", "note", "image", "percent", "bins") if k in v}
    except Exception as exc:  # noqa: BLE001
        issues.append({"level": "warning", "where": p["id"], "text": f"chart look keys ignored: {str(exc)[:120]}", "fix": "fix the panel's chart keys"})
        base["chart"] = {}
    return base


def _kpi_manifest(k, dash, ds_for, con, issues) -> Dict[str, Any]:
    out = {kk: k.get(kk) for kk in ("id", "label", "format", "compare", "good_when", "sparkline", "note", "decimals", "agg", "measure", "dataset", "target")}
    if k.get("static_value") is not None and not k.get("dataset"):
        out["value"] = k["static_value"]
        return out
    ds = ds_for(k["dataset"], k["id"])
    if not ds:
        raise dspec.DashboardError(f"KPI {k['label']}: dataset {k['dataset']!r} not found")
    where = _where(ds, k.get("filter", ""))
    m = ds.col(k.get("measure")) if k.get("measure") else None
    if k.get("measure") and not m:
        raise dspec.DashboardError(f"KPI {k['label']}: measure {k['measure']!r} is not in dataset {ds.name}; columns: {', '.join(ds.columns[:20])}")
    agg = k.get("agg") or ("count" if not m else "sum")
    if agg in ("sum", "avg", "min", "max") and m and not ds.is_num(m):
        issues.append({"level": "warning", "where": k["id"], "text": f"{m} is not numeric; counted instead of {agg}", "fix": ""}); agg = "count"
    tcol = ds.col(k.get("time_column")) if k.get("time_column") else (ds.col((dash.get("time") or {}).get("column")) if (dash.get("time") or {}).get("column") else None)
    if not tcol:
        tcol = next((c for c in ds.columns if ds.is_time(c)), None)
    out["thresholds"] = k.get("thresholds")
    out["prefix"], out["suffix"] = k.get("prefix"), k.get("suffix")
    wb = window_bounds(ds, tcol, (dash.get("time") or {}).get("window", ""), con) if tcol and (dash.get("time") or {}).get("window") else None
    base_where = where
    if wb:
        where = _and(base_where, _window_pred(ds, tcol, wb, include_prev=False))
        out["window"] = {**wb, "column": tcol}
    out["value"] = _js(con.execute(f"SELECT {_agg_sql(agg, m, tcol)} FROM read_parquet(?){where}", [ds.path]).fetchone()[0])
    out["dims_filter"] = []
    if wb and k.get("compare") == "previous_period":
        # the whole previous window of the same length, not the last grain period
        prev_where = _and(base_where, f"({ds.time_expr(tcol, 'day')} >= '{wb['prev_start']}' AND {ds.time_expr(tcol, 'day')} < '{wb['start']}')")
        prev = _js(con.execute(f"SELECT {_agg_sql(agg, m, tcol)} FROM read_parquet(?){prev_where}", [ds.path]).fetchone()[0])
        cur = out["value"]
        out["previous"] = prev
        out["delta"] = (cur - prev) if isinstance(cur, (int, float)) and isinstance(prev, (int, float)) else None
        out["delta_pct"] = ((cur - prev) / prev * 100) if isinstance(cur, (int, float)) and isinstance(prev, (int, float)) and prev else None
        out["compare_note"] = f"vs previous {wb['label']}"
        out["value_note"] = f"{wb['label']} ({wb['start']} to {wb['end']})"
    if tcol and (k.get("sparkline", True) or (k.get("compare") in ("previous_period", "first_period") and not wb)):
        grain = (dash.get("time") or {}).get("grain") or "auto"
        g = _grain_for(ds, tcol, grain, con)
        if g == "day":
            try:
                ndays = con.execute(f'SELECT COUNT(DISTINCT {ds.time_expr(tcol, "day")}) FROM read_parquet(?)', [ds.path]).fetchone()[0]
            except Exception:  # noqa: BLE001
                ndays = 0
            g = "week" if (ndays or 0) > 45 else "day"             # day-over-day deltas are noise once there are weeks of data
        rows = con.execute(f'SELECT {ds.time_expr(tcol, g)} AS p, {_agg_sql(agg if agg != "last" else "max", m, tcol)} AS v FROM read_parquet(?){where} GROUP BY 1 ORDER BY 1', [ds.path]).fetchall()
        periods = [(str(r[0]), _js(r[1])) for r in rows if r[0] is not None][-36:]
        out["periods"] = [p_ for p_, _ in periods]
        out["spark"] = [v for _, v in periods]
        out["grain"] = g
        if agg in ("sum", "count", "count_distinct") and not wb:
            out["value_note"] = f"total over the data; latest {g}: {periods[-1][0] if periods else ''}"
        if wb and k.get("compare") == "previous_period":
            pass                                                             # window-over-window delta already computed above
        elif k.get("compare") == "previous_period" and len(periods) >= 2:
            cur, prev = periods[-1][1], periods[-2][1]
            out["current_period"] = {"label": periods[-1][0], "value": cur}
            out["previous"] = prev
            out["delta"] = (cur - prev) if isinstance(cur, (int, float)) and isinstance(prev, (int, float)) else None
            out["delta_pct"] = ((cur - prev) / prev * 100) if isinstance(cur, (int, float)) and isinstance(prev, (int, float)) and prev else None
            if agg in ("sum", "count", "count_distinct"):
                out["compare_note"] = f"latest {g} vs previous {g}"
        elif k.get("compare") == "first_period" and len(periods) >= 2:
            cur, first = periods[-1][1], periods[0][1]
            out["previous"] = first
            out["delta"] = (cur - first) if isinstance(cur, (int, float)) and isinstance(first, (int, float)) else None
            out["delta_pct"] = ((cur - first) / first * 100) if isinstance(cur, (int, float)) and isinstance(first, (int, float)) and first else None
            out["compare_note"] = f"latest {g} vs first {g}"
    if k.get("compare") == "target" and k.get("target") is not None and isinstance(out["value"], (int, float)):
        out["delta"] = out["value"] - float(k["target"])
        out["delta_pct"] = (out["delta"] / float(k["target"]) * 100) if float(k["target"]) else None
        out["compare_note"] = f"vs target {k['target']:,}" if isinstance(k["target"], (int, float)) else "vs target"
    # KPI filter dims: the filters whose column the KPI dataset has -> the page recomputes the KPI from a small cube
    filt_cols = [ds.col(f["column"]) for f in (dash.get("interactivity") or {}).get("filters") or [] if ds.col(f["column"])]
    filt_cols = list(dict.fromkeys([c for c in filt_cols if c]))
    if filt_cols and agg in ("sum", "count", "min", "max"):
        sel = ", ".join(f'"{c}"' for c in filt_cols)
        rows = con.execute(f"SELECT {sel}, {_agg_sql(agg, m, tcol)} AS v FROM read_parquet(?){where} GROUP BY {', '.join(str(i + 1) for i in range(len(filt_cols)))} LIMIT {CUBE_MAX_ROWS}", [ds.path]).fetchall()
        out["cube"] = {"columns": filt_cols + ["v"], "rows": [[_js(v) for v in r] for r in rows], "dims": filt_cols, "agg": agg}
        out["dims_filter"] = filt_cols
    return out


# --------------------------------------------------------------------------- #
# Record
# --------------------------------------------------------------------------- #

def record(user_id: int, conversation_id: int, dash: Dict[str, Any], manifest: Dict[str, Any]) -> None:
    dash.setdefault("handoffs", []).append({"version": dash.get("version"), "at": time.time(), "ok": manifest["ok"], "panels": manifest["stats"]["panels"], "kpis": manifest["stats"]["kpis"],
                                            "cube_rows": manifest["stats"]["cube_rows"], "issues": [f"[{i['level']}] {i['where']}: {i['text']}" for i in manifest["issues"]][:20]})
    dash["handoffs"] = dash["handoffs"][-12:]
    dspec.save(user_id, conversation_id, dash)


def issues_text(manifest: Dict[str, Any]) -> str:
    if not manifest["issues"]:
        return "no issues"
    return "; ".join(f"[{i['level']}] {i['where']}: {i['text']}" + (f" -> {i['fix']}" if i.get("fix") else "") for i in manifest["issues"])
