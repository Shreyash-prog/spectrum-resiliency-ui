"""Pipeline Health overview: the feed delivery monitor, over a chosen period.

Modelled on the BI Reporting "Feed Delivery Monitor" e-mail (SLO alert banner, KPI strip, delivery by SLO wave, usual end and delay
reason, 7-day trend) and made generic: no feed, table or source names live here, everything is read from the product catalog and the
same evidence the status engine uses.

  period   24h (default: today's business day) | 7d | 30d | 60d | custom (from / to, at most 60 days back: the evidence window)
  per product and day, engine.evaluate() gives the status; this module adds the SLO view on top of it:
    SLO MET        delivered by the deadline (+ grace)
    SLO BREACHED   delivered late, failed, or not delivered once the deadline has passed
    AT RISK        not delivered and the deadline is at most AT_RISK_MIN away (or an approved recovery is running)
    ON TRACK       running or not started with time left
    N/A            not scheduled that day, or suppressed
  DELAYED (independent of the SLO) compares the finish time with the feed's own usual finish, learned from its previous
  LOOKBACK scheduled completions (median time of day): later than usual by more than the grace, or still unfinished past usual + grace.
"""
from __future__ import annotations

import datetime as dt
import statistics
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from . import engine, warehouse as wh

AT_RISK_MIN = 30          # "at risk": not delivered and the deadline is this close
LOOKBACK = 7              # previous scheduled completions used to learn the usual finish
MIN_HISTORY = 3           # fewer than this: "learning", never judged delayed
TOL_MIN = 20              # grace before a feed counts as delayed ...
TOL_PCT = 25              # ... or this % of its usual run time, whichever is larger
MAX_DAYS = 60             # the evidence window the engine reads
PERIODS = {"24h": 1, "7d": 7, "30d": 30, "60d": 60}


def _resolve(period: str, date_from: Optional[str], date_to: Optional[str], today: dt.date) -> Dict[str, Any]:
    period = period if period in PERIODS or period == "custom" else "24h"
    if period == "custom":
        try:
            a, b = dt.date.fromisoformat(date_from or ""), dt.date.fromisoformat(date_to or "")
        except ValueError:
            period, a, b = "24h", today, today
        else:
            earliest = today - dt.timedelta(days=MAX_DAYS - 1)           # the evidence window: nothing older is read
            b = max(min(b, today), earliest)
            a = max(min(a, b), earliest)
    if period != "custom":
        n = PERIODS[period]
        a, b = today - dt.timedelta(days=n - 1), today
    days = [a + dt.timedelta(days=i) for i in range((b - a).days + 1)]
    label = {"24h": "Last 24 hours", "7d": "Last 7 days", "30d": "Last 30 days", "60d": "Last 2 months"}.get(period, f"{a:%d %b} to {b:%d %b %Y}")
    return {"key": period, "from": str(a), "to": str(b), "days": days, "label": label}


def _local(iso: Optional[str], tz: str) -> Optional[dt.datetime]:
    return dt.datetime.fromisoformat(iso).astimezone(ZoneInfo(tz)) if iso else None


def _hm(v: Optional[dt.datetime]) -> Optional[str]:
    return f"{v:%H:%M}" if v else None


def _minutes(v: Optional[dt.datetime]) -> Optional[int]:
    return v.hour * 60 + v.minute if v else None


def _slo_label(deadline_local: dt.datetime) -> str:
    h, m = deadline_local.hour, deadline_local.minute
    return f"{(h % 12) or 12}{'' if m == 0 else f':{m:02d}'} {'AM' if h < 12 else 'PM'}"


def _span(e: Dict[str, Any], tz: str) -> Dict[str, Any]:
    """Start, end (when it finished) and records of one product-day, whichever kind of product it is."""
    if e.get("delivery"):
        at = sorted(f["at"] for f in e["delivery"]["files"] if not f.get("failed"))
        done = e["status"] in ("COMPLETED", "RECOVERED", "ZERO VOLUME")
        return {"start": at[0] if at else None, "end": at[-1] if at and done else None, "records": e["delivery"]["rows_excl_header"] if at else None}
    runs = e.get("runs_today") or []
    ok = [r for r in runs if r["status"] == "SUCCEEDED"]
    return {"start": runs[0]["start"] if runs else None, "end": ok[-1]["end"] if ok else None, "records": e.get("rows")}


def _slo_status(e: Dict[str, Any], at: dt.datetime) -> str:
    st = e["status"]
    if st in ("NO DATA", "SUPPRESSED", "NO EVIDENCE"):
        return "NA"
    if st in ("FAILED", "LATE"):
        return "BREACHED"
    if st in ("COMPLETED", "RECOVERED", "ZERO VOLUME"):
        return "BREACHED" if e.get("slo_met") is False else "MET"
    if st == "RECOVERING":
        return "AT_RISK"
    deadline = engine._utc(e["deadline"])
    return "AT_RISK" if (deadline - at).total_seconds() <= AT_RISK_MIN * 60 else "ON_TRACK"


def _usual(history: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Usual finish (median minute of the day) and usual run length from the previous completed days."""
    ends = [h["end_min"] for h in history if h["end_min"] is not None][-LOOKBACK:]
    if len(ends) < MIN_HISTORY:
        return None
    runs = [h["runtime"] for h in history if h["runtime"] is not None][-LOOKBACK:]
    return {"end_min": int(statistics.median(ends)), "runtime": statistics.median(runs) if runs else None}


def _delay(day_status: str, end_min: Optional[int], now_min: Optional[int], is_today: bool, usual: Optional[Dict[str, Any]]) -> Optional[str]:
    if not usual:
        return None
    tol = max(TOL_MIN, (usual["runtime"] or 0) * TOL_PCT / 100)
    limit = usual["end_min"] + tol
    if end_min is not None:
        return f"Finished {int(end_min - usual['end_min'])} min later than usual" if end_min > limit else None
    if is_today and day_status in ("IN PROGRESS", "NOT STARTED", "LATE") and now_min is not None and now_min > limit:
        return f"Not finished, usually done by {usual['end_min'] // 60:02d}:{usual['end_min'] % 60:02d}"
    return None


def overview(env: str, period: str = "24h", date_from: Optional[str] = None, date_to: Optional[str] = None,
             incidents: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    now = wh.now()
    prods = wh.products()
    fw = wh.frameworks(prods)
    tz0 = prods[0]["schedule"]["tz"] if prods else "America/New_York"
    today = now.astimezone(ZoneInfo(tz0)).date()
    win = _resolve(period, date_from, date_to, today)
    trend_days = sorted({*win["days"], *[today - dt.timedelta(days=i) for i in range(7)]})          # the trend always shows at least a week
    first = min(trend_days) - dt.timedelta(days=LOOKBACK + 6)                                           # history for the usual finish (scheduled days only)
    all_days = [first + dt.timedelta(days=i) for i in range((today - first).days + 1)]
    cells: Dict[str, Dict[dt.date, Dict[str, Any]]] = {}
    engine.bulk_begin(days=MAX_DAYS + 20)
    try:
        for p in prods:
            tz = p["schedule"]["tz"]
            per: Dict[dt.date, Dict[str, Any]] = {}
            hist: List[Dict[str, Any]] = []
            for d in all_days:
                is_today = d == today
                at = now if is_today else dt.datetime.combine(d, dt.time(23, 59), ZoneInfo(tz)).astimezone(dt.timezone.utc)
                try:
                    e = engine.evaluate(p, at, incidents)
                except wh.EvidenceUnavailable:
                    raise
                sp = _span(e, tz)
                st, en = _local(sp["start"], tz), _local(sp["end"], tz)
                end_min = _minutes(en)
                runtime = (en - st).total_seconds() / 60 if st and en else None
                usual = _usual(hist)
                slo = _slo_status(e, at)
                delay = _delay(e["status"], end_min, _minutes(now.astimezone(ZoneInfo(tz))), is_today, usual)
                dl = _local(e["deadline"], tz)
                per[d] = {"date": str(d), "status": e["status"], "slo": slo, "delayed": bool(delay), "delay_reason": delay, "reasons": e.get("reasons") or [],
                          "sched": p["schedule"]["window_open"], "deadline": _hm(dl), "slo_label": _slo_label(dl), "start": _hm(st), "end": _hm(en),
                          "usual_end": f"~{usual['end_min'] // 60:02d}:{usual['end_min'] % 60:02d}" if usual else None, "learning": usual is None,
                          "runtime_min": round(runtime) if runtime is not None else None, "records": sp["records"],
                          "median_records": round((e.get("baseline") or {}).get("expected") or 0) or None,
                          "late_by_min": max(0, int(((en or at.astimezone(ZoneInfo(tz))) - dl).total_seconds() // 60)) if dl and slo == "BREACHED" else None}
                if en and e["status"] in ("COMPLETED", "RECOVERED", "ZERO VOLUME") and not wh.expected_zero(p, d):
                    hist.append({"end_min": end_min, "runtime": runtime})
            cells[p["id"]] = per
    finally:
        engine.bulk_end()

    byid = {p["id"]: p for p in prods}

    def row(p: Dict[str, Any], d: dt.date) -> Dict[str, Any]:
        c = cells[p["id"]][d]
        return {"id": p["id"], "name": p["name"], "framework": fw[p["id"]]["framework"], "kind": p.get("kind", "table"), "domain": p.get("domain"), "owner": p.get("owner"), **c}

    focus = win["days"][-1]
    todays = [row(p, focus) for p in prods]
    due = [r for r in todays if r["slo"] != "NA"]
    breached_ids = {r["id"] for r in todays if r["slo"] == "BREACHED"}
    for r in todays:                       # impact: waiting on a late or missed upstream feed
        ups = [byid[u]["name"] for u in (byid[r["id"]].get("upstream") or []) if u in breached_ids and u in byid]
        r["impacted_by"] = ups
    waves: Dict[str, Dict[str, Any]] = {}
    for r in sorted(due, key=lambda r: (r["deadline"] or "", r["end"] or "99:99")):
        w = waves.setdefault(r["slo_label"], {"label": r["slo_label"], "deadline": r["deadline"], "rows": []})
        w["rows"].append(r)
    wave_list = sorted(waves.values(), key=lambda w: w["deadline"] or "")
    for w in wave_list:
        w["delivered"] = sum(1 for r in w["rows"] if r["end"])
        w["total"] = len(w["rows"])
        w["breached"] = sum(1 for r in w["rows"] if r["slo"] == "BREACHED")

    # the period: every product-day in the window
    pd = [(p, d, cells[p["id"]][d]) for p in prods for d in win["days"] if cells[p["id"]][d]["slo"] != "NA"]
    n_met = sum(1 for _, _, c in pd if c["slo"] == "MET")
    kp = {"feeds": len(due), "delivered": sum(1 for r in due if r["end"]), "in_progress": sum(1 for r in due if r["status"] == "IN PROGRESS"),
          "not_started": sum(1 for r in due if r["status"] == "NOT STARTED"), "breached": sum(1 for r in due if r["slo"] == "BREACHED"),
          "at_risk": sum(1 for r in due if r["slo"] == "AT_RISK"), "delayed": sum(1 for r in due if r["delayed"]),
          "impacted": sum(1 for r in todays if r["impacted_by"]), "slo_pct": round(100 * sum(1 for r in due if r["slo"] == "MET") / len(due), 1) if due else None}
    period_kp = {"product_days": len(pd), "met": n_met, "breached": sum(1 for _, _, c in pd if c["slo"] == "BREACHED"), "delayed": sum(1 for _, _, c in pd if c["delayed"]),
                 "slo_pct": round(100 * n_met / len(pd), 1) if pd else None}

    alerts = []
    for r in sorted((r for r in todays if r["slo"] == "BREACHED" or r["delayed"]), key=lambda r: (r["slo"] != "BREACHED", r["name"])):
        kids = [byid[c]["name"] for c in (byid[r["id"]].get("consumers") or []) if c in byid]
        alerts.append({"id": r["id"], "name": r["name"], "kind": "breached" if r["slo"] == "BREACHED" else "delayed", "slo_label": r["slo_label"], "late_by_min": r["late_by_min"],
                       "reason": ". ".join(x for x in ((r["reasons"][0] if r["reasons"] else ""), r["delay_reason"] or "") if x), "downstream": kids})

    trend = []
    for d in trend_days:
        cs = [cells[p["id"]][d] for p in prods if cells[p["id"]][d]["slo"] != "NA"]
        met = sum(1 for c in cs if c["slo"] == "MET")
        trend.append({"date": str(d), "due": len(cs), "met": met, "breached": sum(1 for c in cs if c["slo"] == "BREACHED"), "delayed": sum(1 for c in cs if c["delayed"]),
                      "slo_pct": round(100 * met / len(cs), 1) if cs else None})
    code = {"MET": "met", "BREACHED": "breached", "AT_RISK": "risk", "ON_TRACK": "pending", "NA": "na"}
    heat = [{"id": p["id"], "name": p["name"], "framework": fw[p["id"]]["framework"],
             "cells": [("delayed" if cells[p["id"]][d]["delayed"] and cells[p["id"]][d]["slo"] == "MET" else code[cells[p["id"]][d]["slo"]]) for d in trend_days]} for p in prods]
    products = []
    for p in prods:
        cs = [cells[p["id"]][d] for d in win["days"] if cells[p["id"]][d]["slo"] != "NA"]
        if not cs:
            continue
        met = sum(1 for c in cs if c["slo"] == "MET")
        products.append({"id": p["id"], "name": p["name"], "framework": fw[p["id"]]["framework"], "days_due": len(cs), "met": met, "breached": sum(1 for c in cs if c["slo"] == "BREACHED"),
                         "delayed": sum(1 for c in cs if c["delayed"]), "slo_pct": round(100 * met / len(cs), 1), "last": cs[-1]["status"], "slo_label": cs[-1]["slo_label"],
                         "records": sum(int(c["records"] or 0) for c in cs)})
    products.sort(key=lambda x: (x["slo_pct"], -x["breached"], x["name"]))
    return {"period": {k: win[k] for k in ("key", "from", "to", "label")} | {"days": len(win["days"])}, "focus_date": str(focus), "now": now.isoformat(), "kpis": kp, "period_kpis": period_kp,
            "alerts": alerts, "waves": wave_list, "today": todays, "trend": trend, "heatmap": {"days": [str(d) for d in trend_days], "rows": heat}, "products": products,
            "settings": {"at_risk_min": AT_RISK_MIN, "lookback_days": LOOKBACK, "tolerance_min": TOL_MIN, "tolerance_pct": TOL_PCT, "min_history": MIN_HISTORY, "max_days": MAX_DAYS}}
