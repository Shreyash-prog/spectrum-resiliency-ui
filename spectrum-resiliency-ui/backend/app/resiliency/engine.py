"""
Data-product status engine: judges each product against its agreed contract (calendar, time zone,
window, deadline, grace, load type, expected-zero days, export completeness), not against
"was there a row today".

Statuses (precedence top to bottom):
  SUPPRESSED   an active planned-maintenance / known-condition suppression; never paged
  RECOVERING   an incident on the product is in RECOVERING
  NO DATA      no load is expected for this business date (calendar), or a header-only day that the
               calendar says is normal - reported, not a failure
  FAILED       the latest attempt failed and no later attempt succeeded
  IN PROGRESS  a run is executing and the deadline + grace has not passed
  LATE         deadline + grace passed and the load is not complete (missing or still running)
  ZERO VOLUME  completed, wrote 0 rows, and zero is NOT expected for this calendar day
  COMPLETED    completed (``slo_met`` false when it finished after deadline + grace)
  NOT STARTED  no run yet and deadline + grace has not passed (normal; before/inside the window)
  RECOVERED    completed now after an incident was resolved in the last 24 h

Times: schedules are evaluated in the product's IANA zone (zoneinfo -> DST-correct); comparisons
are in UTC. A truncate/reload product reading 0 rows while its run is IN PROGRESS is not ZERO VOLUME.
"""
from __future__ import annotations

import datetime as dt
import re
import os
import time
from typing import Tuple, Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from ..services.target_load_trending import _clean_baseline, _compute_baseline_stats   # reuse Studio's band logic
from . import warehouse as wh

STATUSES = ["NOT STARTED", "IN PROGRESS", "COMPLETED", "LATE", "ZERO VOLUME", "NO DATA", "FAILED",
            "SUPPRESSED", "RECOVERING", "RECOVERED"]
SEVERITY_OF = {"FAILED": "critical", "LATE": "critical", "ZERO VOLUME": "warning", "RECOVERING": "warning",
               "IN PROGRESS": "info", "NOT STARTED": "info", "COMPLETED": "healthy", "RECOVERED": "healthy",
               "NO DATA": "info", "SUPPRESSED": "info"}


def business_date(p: Dict[str, Any], at: dt.datetime) -> dt.date:
    return at.astimezone(ZoneInfo(p["schedule"]["tz"])).date()


def deadlines(p: Dict[str, Any], d: dt.date) -> Dict[str, dt.datetime]:
    s = p["schedule"]
    tz = ZoneInfo(s["tz"])

    def at(hhmm: str) -> dt.datetime:
        h, m = (int(x) for x in hhmm.split(":"))
        return dt.datetime.combine(d, dt.time(h, m), tz).astimezone(dt.timezone.utc)
    dl = at(s["deadline"])
    return {"window_open": at(s["window_open"]), "deadline": dl, "late_after": dl + dt.timedelta(minutes=int(s.get("grace_min", 0)))}


def _utc(v) -> Optional[dt.datetime]:
    if v is None:
        return None
    if isinstance(v, str):
        v = dt.datetime.fromisoformat(v)
    return v.replace(tzinfo=dt.timezone.utc) if v.tzinfo is None else v


def _env() -> str:
    """The environment the request is signed into (DEV in demo and outside a request)."""
    if wh.is_demo():
        return "DEV"
    try:
        from ..database import get_current_env
        return (get_current_env() or "DEV").upper()
    except Exception:  # noqa: BLE001
        return "DEV"


def _day(v: Any) -> Any:
    """Oracle returns a DATE column as datetime (midnight); the engine compares business dates as dates."""
    return v.date() if isinstance(v, dt.datetime) else v


def _q(sql: str, params: list) -> List[Dict[str, Any]]:
    """Trusted internal evidence query (fixed SQL, bound parameters, read-only connection)."""
    ex = wh.executor_for(_env())
    try:
        cols, rows = ex.query(sql, params)
    except wh.EvidenceUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - one safe type for callers, never the raw driver error
        raise wh.EvidenceUnavailable(f"The evidence query failed on this warehouse: {wh.safe_error(exc)}. " + wh.evidence_hint()) from exc
    dates = [i for i, c in enumerate(cols) if str(c).upper().endswith("_DT")]
    return [dict(zip(cols, [_day(v) if i in dates else v for i, v in enumerate(r)])) for r in rows]


# ---------------------------------------------------------------- bulk evaluation
# A page that judges every product (Status, Data products, Incidents, lineage) used to run 2-4 queries per product:
# hundreds of Oracle round trips on a real catalog. Inside bulk_begin()/bulk_end() the engine fetches each evidence
# table ONCE for all products (the three tables in parallel) and answers runs_for / DQ / delivery look-ups from memory.
# The fetches are also cached per environment (runs 45 s, deliveries 60 s, DQ 300 s: the error tables are the heavy
# scans) and concurrent pages share one fetch, so the polling of several open pages costs one query set.
import concurrent.futures as _cf
import contextvars as _cv
import threading as _threading

_BULK = _threading.local()
_TTL_CACHE: Dict[Tuple[str, str], Tuple[float, Any]] = {}
_TTL_LOCKS: Dict[Tuple[str, str], _threading.Lock] = {}
_TTL_GUARD = _threading.Lock()
TTL_SEC = {"runs": float(os.environ.get("SO_CACHE_RUNS_SEC") or 45), "s3": float(os.environ.get("SO_CACHE_S3_SEC") or 60), "dq": float(os.environ.get("SO_CACHE_DQ_SEC") or 300)}


def _ttl_fetch(kind: str, fn):
    """fn() once per (env, kind) per TTL; callers arriving during a fetch wait for it. Demo never caches (it is local and mutable)."""
    if wh.is_demo():
        return fn()
    key = (_env(), kind)
    with _TTL_GUARD:
        lock = _TTL_LOCKS.setdefault(key, _threading.Lock())
    with lock:
        hit = _TTL_CACHE.get(key)
        if hit and time.time() - hit[0] < TTL_SEC[kind]:
            return hit[1]
        val = fn()
        _TTL_CACHE[key] = (time.time(), val)
        return val


def reset_cache() -> None:
    _TTL_CACHE.clear()


def _group(rows: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    g: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        g.setdefault(str(r["PRODUCT_ID"]), []).append(r)
    return g


def _fetch_runs(days: int):
    return _ttl_fetch("runs", lambda: _group(_q("SELECT * FROM ETL_AUDIT.LOAD_RUN_AUDIT WHERE BUSINESS_DT >= ? ORDER BY BUSINESS_DT, START_DTTM_UTC", [dt.date.today() - dt.timedelta(days=days + 1)])))


def _fetch_dq():
    return _ttl_fetch("dq", lambda: _group(_q("SELECT PRODUCT_ID, BUSINESS_DT, SUM(ERR_CNT) AS N FROM ETL_AUDIT.DQ_ERROR_DAILY WHERE BUSINESS_DT >= ? "
                                              "GROUP BY PRODUCT_ID, BUSINESS_DT ORDER BY BUSINESS_DT", [dt.date.today() - dt.timedelta(days=30)])))


def _fetch_s3():
    return _ttl_fetch("s3", lambda: _group(_q("SELECT * FROM ETL_AUDIT.S3_DELIVERY WHERE BUSINESS_DT >= ? ORDER BY BUSINESS_DT, PART_NO", [dt.date.today() - dt.timedelta(days=16)])))


def bulk_begin(days: int = 60) -> None:
    _BULK.on, _BULK.days = True, days
    ex = _cf.ThreadPoolExecutor(max_workers=3, thread_name_prefix="so-bulk")
    # each fetch runs in its own copy of this request's context (the signed-in environment) on its own connection
    _BULK.futs = {"runs": ex.submit(_cv.copy_context().run, _fetch_runs, days), "dq": ex.submit(_cv.copy_context().run, _fetch_dq),
                  "s3": ex.submit(_cv.copy_context().run, _fetch_s3)}
    ex.shutdown(wait=False)


def bulk_end() -> None:
    _BULK.on = False
    futs = getattr(_BULK, "futs", None) or {}
    for f in futs.values():
        f.cancel()
    _BULK.futs = {}


def _bulk_on() -> bool:
    return bool(getattr(_BULK, "on", False))


def _bulk_runs() -> Dict[str, List[Dict[str, Any]]]:
    return _BULK.futs["runs"].result()


def _bulk_dq() -> Dict[str, List[Dict[str, Any]]]:
    return _BULK.futs["dq"].result()


def _bulk_s3() -> Dict[str, List[Dict[str, Any]]]:
    return _BULK.futs["s3"].result()


def runs_for(pid: str, days: int = 60) -> List[Dict[str, Any]]:
    since = dt.date.today() - dt.timedelta(days=days + 1)
    if _bulk_on() and days <= _BULK.days:
        return [r for r in _bulk_runs().get(pid, []) if r["BUSINESS_DT"] is None or r["BUSINESS_DT"] >= since]
    # evidence SQL is plain Oracle with ? markers: OracleExecutor binds them as :1.., the demo translates to DuckDB
    return _q("SELECT * FROM ETL_AUDIT.LOAD_RUN_AUDIT WHERE PRODUCT_ID = ? AND BUSINESS_DT >= ? "
              "ORDER BY BUSINESS_DT, START_DTTM_UTC", [pid, since])


def baseline(p: Dict[str, Any], d: dt.date, history: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Same-weekday baseline over the last 8 scheduled occurrences (Studio's cleaning + band), excluding
    expected-zero days. Returns expected, lower, upper and the points used."""
    by_day: Dict[dt.date, int] = {}
    for r in history:
        if r["RUN_STATUS"] == "SUCCEEDED" and r["BUSINESS_DT"] < d:
            by_day[r["BUSINESS_DT"]] = int(r["TGT_ROW_CNT"] or 0)
    pts = [(day, v) for day, v in sorted(by_day.items()) if day.weekday() == d.weekday() and not wh.expected_zero(p, day)][-8:]
    if len(pts) < 4:   # monthly / sparse products: fall back to all scheduled days
        pts = [(day, v) for day, v in sorted(by_day.items()) if not wh.expected_zero(p, day)][-12:]
    cleaned, excluded = _clean_baseline([v for _, v in pts])
    stats = _compute_baseline_stats(cleaned, 2.0)
    return {"expected": stats["expected"], "lower": stats["lower_bound"], "upper": stats["upper_bound"],
            "points": [{"date": str(day), "value": v} for day, v in pts], "excluded": len(excluded),
            "method": "same weekday, last 8 occurrences; Studio load-trending cleaning + mean +/- 2 sd"}


def evaluate_all(products: List[Dict[str, Any]], incidents: Optional[List[Dict[str, Any]]] = None, on_error=None) -> List[Tuple[Dict[str, Any], Optional[Dict[str, Any]]]]:
    """Judge every product with one query per evidence table (bulk mode). `on_error(exc)` is called once when the
    evidence is unavailable; the remaining products get None."""
    out: List[Tuple[Dict[str, Any], Optional[Dict[str, Any]]]] = []
    bulk_begin()
    failed: Optional[Exception] = None
    try:
        for p in products:
            if failed is not None:
                out.append((p, None)); continue
            try:
                out.append((p, evaluate(p, incidents=incidents)))
            except wh.EvidenceUnavailable as exc:
                failed = exc
                if on_error:
                    on_error(exc)
                else:
                    raise
                out.append((p, None))
    finally:
        bulk_end()
    return out


def evaluate(p: Dict[str, Any], at: Optional[dt.datetime] = None, incidents: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    at = at or wh.now()
    d = business_date(p, at)
    if p.get("kind") == "export":
        return evaluate_export(p, at, incidents)
    sched = deadlines(p, d)
    hist = runs_for(p["id"])
    today_runs = [r for r in hist if r["BUSINESS_DT"] == d]
    base = baseline(p, d, hist)
    out: Dict[str, Any] = {"product_id": p["id"], "business_dt": str(d), "tz": p["schedule"]["tz"],
                           "window_open": sched["window_open"].isoformat(), "deadline": sched["deadline"].isoformat(),
                           "late_after": sched["late_after"].isoformat(), "baseline": base, "runs_today": [_run_view(r) for r in today_runs],
                           "slo_met": None, "rows": None, "rejects": None, "reasons": []}
    inc = [i for i in (incidents or []) if i["product_id"] == p["id"]]
    supp = _active_suppression(p, at)

    latest = today_runs[-1] if today_runs else None
    succeeded = [r for r in today_runs if r["RUN_STATUS"] == "SUCCEEDED"]
    last_ok = succeeded[-1] if succeeded else None
    if last_ok:
        out["rows"] = int(last_ok["TGT_ROW_CNT"] or 0)
        out["rejects"] = int(last_ok["REJECT_ROW_CNT"] or 0)
        out["completed_at"] = _utc(last_ok["END_DTTM_UTC"]).isoformat()
        out["slo_met"] = _utc(last_ok["END_DTTM_UTC"]) <= sched["late_after"]

    if supp:
        st = "SUPPRESSED"; out["reasons"].append(supp["reason"])
    elif any(i["state"] == "RECOVERING" for i in inc):
        st = "RECOVERING"; out["reasons"].append("Recovery action in progress")
    elif not wh.is_scheduled(p, d):
        st = "NO DATA"; out["expected_today"] = False
        out["reasons"].append(f"Not scheduled on {d:%a %d %b} ({p['schedule']['calendar']} calendar)")
    elif latest and latest["RUN_STATUS"] == "FAILED" and not last_ok:
        st = "FAILED"; out["reasons"].append(f"Run {latest['RUN_ID']} failed: {latest.get('ERROR_MSG') or 'no message'}")
    elif latest and latest["RUN_STATUS"] == "RUNNING" and not last_ok:
        if at > sched["late_after"]:
            st = "LATE"; out["reasons"].append("Still running after deadline + grace")
        else:
            st = "IN PROGRESS"; out["reasons"].append(f"Running since {_utc(latest['START_DTTM_UTC']):%H:%M} UTC")
    elif last_ok:
        rows = out["rows"]
        if rows == 0 and not wh.expected_zero(p, d) and base["expected"] > 0:
            st = "ZERO VOLUME"; out["reasons"].append(f"Completed with 0 rows; expected ~{base['expected']:,.0f} (band {base['lower']:,.0f}-{base['upper']:,.0f})")
        elif rows == 0 and wh.expected_zero(p, d):
            st = "NO DATA"; out["reasons"].append("Zero rows is normal on this calendar day")
        else:
            st = "COMPLETED"
            if not out["slo_met"]:
                out["reasons"].append("Completed after deadline + grace (SLO missed)")
            if base["expected"] and not (base["lower"] <= rows <= base["upper"]):
                out["reasons"].append(f"Volume {rows:,} outside expected band {base['lower']:,.0f}-{base['upper']:,.0f}")
        recent = [i for i in inc if i["state"] in ("VERIFIED", "CLOSED") and i.get("resolved_at") and (at.timestamp() - i["resolved_at"]) < 86400]
        if st == "COMPLETED" and recent:
            st = "RECOVERED"
    else:
        if at > sched["late_after"]:
            st = "LATE"; out["reasons"].append(f"No run started; due by {sched['deadline']:%H:%M} UTC + {p['schedule'].get('grace_min', 0)} min grace")
        else:
            st = "NOT STARTED"
            out["reasons"].append("Window not open yet" if at < sched["window_open"] else "Inside the load window; not yet due")
    # video viewership: yesterday's late run is a resolved situation -> show RECOVERED when an incident says so
    out["status"] = st
    out["severity"] = SEVERITY_OF[st]
    if st == "COMPLETED" and out["rejects"] and out["rows"]:
        out.update(_dq_check(p, d))
        if out.get("dq_spike"):
            out["severity"] = "warning"
    return out


def _dq_check(p: Dict[str, Any], d: dt.date) -> Dict[str, Any]:
    since = d - dt.timedelta(days=28)
    if _bulk_on():
        rows = [r for r in _bulk_dq().get(p["id"], []) if r["BUSINESS_DT"] >= since]
    else:
        rows = _q("SELECT BUSINESS_DT, SUM(ERR_CNT) AS N FROM ETL_AUDIT.DQ_ERROR_DAILY WHERE PRODUCT_ID = ? AND BUSINESS_DT >= ? "
                  "GROUP BY BUSINESS_DT ORDER BY BUSINESS_DT", [p["id"], since])
    hist = [int(r["N"]) for r in rows if r["BUSINESS_DT"] < d]
    today = next((int(r["N"]) for r in rows if r["BUSINESS_DT"] == d), 0)
    if len(hist) < 7:
        return {}
    srt = sorted(hist)
    med = srt[len(srt) // 2]
    mad = sorted(abs(x - med) for x in hist)[len(hist) // 2] or 1
    z = (today - med) / (1.4826 * mad)
    return {"dq_errors": today, "dq_median": med, "dq_robust_z": round(z, 1), "dq_spike": z > 6 and today > 3 * med}


_PART = re.compile(r"_(\d{1,4})\.")


def _part_no(key: Optional[str]) -> int:
    """The part number in a delivered file name (name_20260327_3.txt.gz.gpg is part 3); 1 when the name carries none (a single, unsplit file)."""
    m = _PART.search(key or "")
    return int(m.group(1)) if m else 1


def evaluate_export(p: Dict[str, Any], at: dt.datetime, incidents=None) -> Dict[str, Any]:
    d = business_date(p, at)
    sched = deadlines(p, d)
    exp = p["export"]
    if _bulk_on():
        allf = _bulk_s3().get(p["id"], [])
        files = sorted([f for f in allf if f["BUSINESS_DT"] == d], key=lambda f: (f["PART_NO"] or 0))
        by_day: Dict[Any, int] = {}
        for f in allf:
            if f["BUSINESS_DT"] < d and f["IS_DONE_FILE"] == "N":
                by_day[f["BUSINESS_DT"]] = by_day.get(f["BUSINESS_DT"], 0) + int(f["ROW_CNT_EXCL_HEADER"] or 0)
        hist = [{"BUSINESS_DT": k, "N": v} for k, v in sorted(by_day.items(), reverse=True)[:8]]
    else:
        files = _q("SELECT * FROM ETL_AUDIT.S3_DELIVERY WHERE PRODUCT_ID = ? AND BUSINESS_DT = ? ORDER BY PART_NO", [p["id"], d])
        hist = _q("SELECT BUSINESS_DT, SUM(ROW_CNT_EXCL_HEADER) AS N FROM ETL_AUDIT.S3_DELIVERY WHERE PRODUCT_ID = ? AND BUSINESS_DT < ? AND IS_DONE_FILE = 'N' "
                  "GROUP BY BUSINESS_DT ORDER BY BUSINESS_DT DESC FETCH FIRST 8 ROWS ONLY", [p["id"], d])
    # Deliveries are matched per destination: an export may write the same parts to several buckets (cx-prod and ct-prod), each with its
    # own done file, so a part or done file that reached one destination says nothing about the other. The Split rows (BUCKET '~split')
    # are the parts the export produced: they say how many parts to expect (1 GB each, so it varies by day).
    files = [{**f, "PART_NO": f["PART_NO"] if f["PART_NO"] is not None else _part_no(f["OBJECT_KEY"])} for f in files]
    produced = {int(f["PART_NO"] or 0) for f in files if f["BUCKET"] == "~split" and f["PART_NO"]}
    files = [f for f in files if f["BUCKET"] != "~split"]
    dests: Dict[str, Dict[str, Any]] = {}
    for f in files:
        x = dests.setdefault(f["BUCKET"], {"parts": {}, "done": None, "failed": []})
        if f["IS_DONE_FILE"] == "F":
            x["failed"].append(f)
        elif f["IS_DONE_FILE"] == "Y":
            x["done"] = f
        else:
            x["parts"][f["OBJECT_KEY"]] = f          # a re-upload of the same file replaces the earlier row
    want = list(exp.get("destination_names") or []) or sorted(dests) or [exp["bucket"]]
    seen_max = max((len(x["parts"]) for x in dests.values()), default=0)
    expected_parts = len(produced) or int(exp.get("expected_parts") or 0) or seen_max or 1
    need_done = exp.get("done_file", True)
    per_dest = []
    for name in want:
        x = dests.get(name) or {"parts": {}, "done": None, "failed": []}
        drows = sum(int(r["ROW_CNT_EXCL_HEADER"] or 0) for r in x["parts"].values())
        per_dest.append({"name": name, "parts": len(x["parts"]), "expected_parts": expected_parts, "done_file": x["done"] is not None, "rows": drows,
                         "done_rows": int(x["done"]["ROW_CNT_EXCL_HEADER"] or 0) if x["done"] is not None else None, "failed": len(x["failed"]),
                         "complete": len(x["parts"]) >= expected_parts and (x["done"] is not None or not need_done),
                         "missing_parts": sorted(set(range(1, expected_parts + 1)) - {int(r["PART_NO"] or 0) for r in x["parts"].values()}) if produced else []})
    parts = [r for x in dests.values() for r in x["parts"].values()]
    done = bool(per_dest) and all(x["done_file"] for x in per_dest)
    rows = max((x["rows"] for x in per_dest), default=0)
    parts_arrived = min((x["parts"] for x in per_dest), default=0)
    files = sorted(files, key=lambda f: (f["BUCKET"], f["PART_NO"] or 0))
    hv = [int(h["N"]) for h in hist if h["N"]]
    expected = sum(hv) / len(hv) if hv else 0
    source_rows = None
    up = (p.get("upstream") or [None])[0]
    if up:
        upr = [r for r in runs_for(up, 1) if r["BUSINESS_DT"] == d and r["RUN_STATUS"] == "SUCCEEDED"]
        source_rows = int(upr[-1]["TGT_ROW_CNT"]) if upr else None
    out = {"product_id": p["id"], "business_dt": str(d), "tz": p["schedule"]["tz"], "window_open": sched["window_open"].isoformat(),
           "deadline": sched["deadline"].isoformat(), "late_after": sched["late_after"].isoformat(),
           "delivery": {"bucket": exp["bucket"], "prefix": exp["prefix"], "expected_parts": expected_parts, "parts_arrived": parts_arrived,
                        "destinations": per_dest,
                        "done_file_expected": need_done, "done_file": done, "rows_excl_header": rows,
                        "header_rows_per_file": exp.get("header_rows", 1), "source_rows": source_rows,
                        "files": [{"key": f["OBJECT_KEY"], "destination": f["BUCKET"], "part": f["PART_NO"], "done": f["IS_DONE_FILE"] == "Y", "failed": f["IS_DONE_FILE"] == "F", "rows": f["ROW_CNT_EXCL_HEADER"],
                                   "bytes": f["BYTES"], "at": _utc(f["DELIVERED_DTTM_UTC"]).isoformat()} for f in files]},
           "baseline": {"expected": expected, "lower": expected * 0.8, "upper": expected * 1.2, "points": [{"date": str(h["BUSINESS_DT"]), "value": int(h["N"])} for h in reversed(hist)]},
           "rows": rows, "reasons": [], "slo_met": None}
    inc = [i for i in (incidents or []) if i["product_id"] == p["id"]]
    complete = bool(per_dest) and all(x["complete"] for x in per_dest)
    failed_up = [x for x in per_dest if x["failed"]]
    if any(i["state"] == "RECOVERING" for i in inc):
        st = "RECOVERING"
    elif not files:
        st = "LATE" if at > sched["late_after"] else "NOT STARTED"
        if st == "LATE":
            out["reasons"].append("No files delivered by deadline + grace")
    elif complete and rows == 0 and expected > 0:
        st = "ZERO VOLUME"; out["reasons"].append(f"All {expected_parts} parts and the done file arrived, but every file is header-only (0 data rows)")
    elif complete:
        st = "COMPLETED"
        last = max(_utc(f["DELIVERED_DTTM_UTC"]) for f in files if f["IS_DONE_FILE"] != "F")
        out["slo_met"] = last <= sched["late_after"]
        if source_rows is not None and rows != source_rows:
            out["reasons"].append(f"Delivered {rows:,} rows vs {source_rows:,} in the source table")
        for x in per_dest:
            if x["done_rows"] and x["done_rows"] != x["rows"]:
                out["reasons"].append(f"{x['name']}: the done file says {x['done_rows']:,} rows, the parts add up to {x['rows']:,}")
        if [i for i in inc if i["state"] in ("VERIFIED", "CLOSED")]:
            st = "RECOVERED"
    else:
        st = "FAILED" if failed_up and at > sched["late_after"] else "LATE" if at > sched["late_after"] else "IN PROGRESS"
        for x in per_dest:
            if x["failed"]:
                out["reasons"].append(f"Upload to {x['name']} failed ({x['failed']} file{'s' if x['failed'] != 1 else ''})")
            if x["parts"] < expected_parts:
                gone = f": part {', '.join(str(n) for n in x['missing_parts'][:6])}" if x["missing_parts"] else ""
                out["reasons"].append(f"{x['name']}: {x['parts']} of {expected_parts} parts arrived{gone}")
            if need_done and not x["done_file"]:
                out["reasons"].append(f"Done file not written for {x['name']}")
        if source_rows is not None:
            out["reasons"].append(f"{rows:,} rows delivered (header excluded) vs {source_rows:,} in source")
    out["status"] = st
    out["severity"] = SEVERITY_OF[st]
    return out


def _active_suppression(p: Dict[str, Any], at: dt.datetime) -> Optional[Dict[str, Any]]:
    for s in wh.catalog().get("suppressions", []) or []:
        if s.get("product") != p["id"]:
            continue
        a, b = s.get("hours_from_clock", [0, 0])
        start, end = wh.now() + dt.timedelta(hours=a), wh.now() + dt.timedelta(hours=b)
        if start <= at <= end:
            return {"reason": s.get("reason", "Suppressed"), "until": end.isoformat()}
    return None


def _run_view(r: Dict[str, Any]) -> Dict[str, Any]:
    return {"run_id": r["RUN_ID"], "status": r["RUN_STATUS"], "start": _iso(r["START_DTTM_UTC"]), "end": _iso(r["END_DTTM_UTC"]),
            "src_rows": r["SRC_ROW_CNT"], "rows": r["TGT_ROW_CNT"], "rejects": r["REJECT_ROW_CNT"], "error": r.get("ERROR_MSG"),
            "rerun": r.get("IS_RERUN") == "Y", "job": r.get("JOB_NM"), "workflow": r.get("WORKFLOW_NM")}


def _iso(v) -> Optional[str]:
    u = _utc(v)
    return u.isoformat() if u else None
