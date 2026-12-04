"""Resiliency APIs: Command Center, data products, lineage, incidents, approvals, guarded SQL, diagnostics."""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..auth import ROLE_RANK, current_user
from ..platform import store, timing
from . import engine, guarded_sql, incidents as inc_mod, warehouse as wh

router = APIRouter(prefix="/so", tags=["resiliency"])


def require_cap(cap: str):
    need = inc_mod.CAPABILITIES[cap]

    def dep(user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        rank = ROLE_RANK.get((user.get("env_role") or "VIEWER").upper(), 0)
        if rank < need:
            store.audit("authz", "DENIED", actor=user["email"], env=user.get("env"), object_type="capability", object_id=cap, outcome="DENIED")
            raise HTTPException(403, detail=f"Your role in {user.get('env')} is {user.get('env_role')}; '{cap}' needs "
                                             f"{[k for k, v in ROLE_RANK.items() if v == need][0]} or higher")
        return user
    return dep


def caps_for(role: str) -> List[str]:
    r = ROLE_RANK.get((role or "VIEWER").upper(), 0)
    return [c for c, need in inc_mod.CAPABILITIES.items() if r >= need]


def _incs(env: str) -> List[Dict[str, Any]]:
    return inc_mod.list_incidents(env)


# A page that judges the whole catalog is served from a per-environment cache: fresh for SO_STATUS_CACHE_SEC (default 30 s
# live, 0 in demo); after that the previous result is served at once while ONE background refresh recomputes it (stale up
# to 10x the TTL), so a page never waits on Oracle except for the very first load of an environment.
_PAGE_CACHE: Dict[Tuple[str, str], Tuple[float, Any]] = {}
_REFRESHING: set = set()
_PAGE_LOCK = threading.Lock()


def _cache_sec() -> float:
    return float(os.environ.get("SO_STATUS_CACHE_SEC") or (0 if wh.is_demo() else 30))


def _with_env(env: str, build):
    from ..request_context import set_request_env
    set_request_env(env)
    return build()


_FLIGHT: Dict[Tuple[str, str], threading.Lock] = {}
_WARM: Dict[Tuple[str, str], List[Any]] = {}          # page key -> [build, last time a person asked for it]
_WARM_STATE = {"thread": None}


def _warm_loop() -> None:
    """Keep the pages people are using warm: a page nobody asked for in 15 minutes is dropped, a used one is rebuilt just before its cache
    expires. With millions of audit rows behind a page, the first person of the day waits once; everyone after that gets the cached copy."""
    while True:
        time.sleep(float(os.environ.get("SO_WARM_TICK_SEC") or 5))
        ttl = _cache_sec()
        now = time.time()
        for key, (build, last) in list(_WARM.items()):
            if now - last > float(os.environ.get("SO_WARM_IDLE_SEC") or 900):
                _WARM.pop(key, None)
                continue
            with _PAGE_LOCK:
                hit = _PAGE_CACHE.get(key)
                due = (hit is None or now - hit[0] > ttl * 0.7) and key not in _REFRESHING
                if due:
                    _REFRESHING.add(key)
            if not due:
                continue
            try:
                _store(key, _with_env(key[1], build))
            except Exception:  # noqa: BLE001 - keep the previous copy; the next tick retries
                pass
            finally:
                with _PAGE_LOCK:
                    _REFRESHING.discard(key)


def _register_warm(key: Tuple[str, str], build) -> None:
    if os.environ.get("SO_WARM") == "0":
        return
    _WARM[key] = [build, time.time()]
    if _WARM_STATE["thread"] is None:
        with _PAGE_LOCK:
            if _WARM_STATE["thread"] is None:
                t = threading.Thread(target=_warm_loop, name="so-warm", daemon=True)
                _WARM_STATE["thread"] = t
                t.start()


_LAST = threading.local()          # how the last page on this thread was served: hit | stale | snapshot | built | forced


def _src_note(v: str) -> None:
    _LAST.source = v


def last_source() -> str:
    return getattr(_LAST, "source", "built")


def _snap_path(key: Tuple[str, str]):
    import hashlib
    from ..services.field_registry import state_dir
    d = state_dir() / "status_snapshots"
    return d / (hashlib.sha1(f"{key[0]}|{key[1]}".encode()).hexdigest()[:20] + ".json")


def _snap_save(key: Tuple[str, str], val: Any) -> None:
    """The last built copy of a page, kept on disk (small, status only, no secrets): a restart or a long-idle page then opens on it at
    once and refreshes behind it, instead of making the first person of the day wait for every query."""
    try:
        txt = json.dumps({"at": time.time(), "key": list(key), "val": val}, default=str)
        if len(txt) > 4_000_000:
            return
        p = _snap_path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(txt)
        os.replace(tmp, p)
    except Exception:  # noqa: BLE001 - a snapshot is a convenience, never a reason to fail a page
        pass


def _snap_load(key: Tuple[str, str], max_age: float = 86400.0):
    try:
        d = json.loads(_snap_path(key).read_text())
        if time.time() - float(d.get("at", 0)) <= max_age and list(d.get("key") or []) == list(key):
            return float(d["at"]), d["val"]
    except Exception:  # noqa: BLE001
        pass
    return None


def _store(key: Tuple[str, str], val: Any) -> None:
    with _PAGE_LOCK:
        _PAGE_CACHE[key] = (time.time(), val)
    _snap_save(key, val)


def _page_cached(key: Tuple[str, str], build, warm: bool = True, force: bool = False):
    """`force` is the Refresh button: the evidence is read again now (not from the cache, not stale-while-refresh) and the cache is renewed."""
    ttl = _cache_sec()
    if ttl <= 0:
        _src_note("built")
        return build()
    if force:
        engine.reset_cache()
        val = _with_env(key[1], build)
        _store(key, val)
        _src_note("forced")
        return val
    if warm:
        _register_warm(key, build)
    now = time.time()
    with _PAGE_LOCK:
        hit = _PAGE_CACHE.get(key)
        if hit and now - hit[0] < ttl:
            _src_note("hit")
            return hit[1]
        if hit and now - hit[0] < ttl * 10:                       # stale: serve it, refresh once in the background
            if key not in _REFRESHING:
                _REFRESHING.add(key)

                def refresh():
                    try:
                        val = _with_env(key[1], build)
                        _store(key, val)
                    except Exception:  # noqa: BLE001 - keep serving the stale copy; the next request retries
                        pass
                    finally:
                        with _PAGE_LOCK:
                            _REFRESHING.discard(key)
                threading.Thread(target=refresh, name="so-refresh", daemon=True).start()
            _src_note("stale")
            return hit[1]
    # cold in this process: the last copy kept on disk opens the page at once (marked stale) while ONE background refresh rebuilds it
    snap = _snap_load(key)
    if snap:
        with _PAGE_LOCK:
            _PAGE_CACHE[key] = (snap[0], snap[1])
            go = key not in _REFRESHING
            if go:
                _REFRESHING.add(key)
        if go:
            def refresh_snap():
                try:
                    _store(key, _with_env(key[1], build))
                except Exception:  # noqa: BLE001
                    pass
                finally:
                    with _PAGE_LOCK:
                        _REFRESHING.discard(key)
            threading.Thread(target=refresh_snap, name="so-refresh", daemon=True).start()
        _src_note("snapshot")
        return snap[1]
    # cold: one request builds it, the others wait for that result (single-flight) instead of all running the same heavy queries
    with _PAGE_LOCK:
        flight = _FLIGHT.setdefault(key, threading.Lock())
    with flight:
        with _PAGE_LOCK:
            hit = _PAGE_CACHE.get(key)
            if hit and time.time() - hit[0] < ttl * 10:
                _src_note("hit")
                return hit[1]
        val = _with_env(key[1], build)
        _store(key, val)
        _src_note("built")
        return val





def _src() -> str:
    return "DEMO warehouse (synthetic)" if wh.is_demo() else "Oracle (live)"


# ------------------------------------------------------------------ meta / command center

@router.get("/meta")
def meta(user=Depends(current_user)):
    return {"demo": wh.is_demo(), "clock": wh.now().isoformat(), "env": user["env"], "role": user["env_role"],
            "capabilities": caps_for(user["env_role"]), "source": _src(), "products": len(wh.products()),
            "copilot_provider": _provider_name()}


def _provider_name() -> str:
    from ..copilot import providers
    return providers.active().describe()


@router.get("/command-center")
def command_center(response: Response, fresh: bool = Query(False), user=Depends(require_cap("data.view"))):
    t = timing.Timer()
    out = _page_cached(("cc", user["env"]), lambda: _command_center(user["env"]), force=fresh)
    t.mark("page")
    response.headers["Server-Timing"] = t.header(last_source())
    return out


def _command_center(env: str):
    t0 = time.time()
    incs = _incs(env)
    evals = []
    fw = wh.frameworks()
    for p, e in engine.evaluate_all(wh.products(), incidents=incs):
        if e is None:
            continue
        e.update(name=p["name"], domain=p["domain"], tier=p.get("tier"), owner=p.get("owner"), kind=p.get("kind", "table"), target=p.get("target"),
                 framework=fw[p["id"]]["framework"])
        rt = e.pop("runs_today", None) or []
        if rt:
            e["run"] = {"start": rt[-1]["start"], "end": rt[-1]["end"], "status": rt[-1]["status"], "attempts": len(rt)}
        elif e.get("delivery") and e["delivery"]["files"]:
            fs = e["delivery"]["files"]
            e["run"] = {"start": min(f["at"] for f in fs), "end": max(f["at"] for f in fs) if e["status"] in ("COMPLETED", "RECOVERED", "ZERO VOLUME") else None,
                        "status": "DELIVERY", "attempts": 1}
        e.pop("delivery_files", None)
        b = e.get("baseline") or {}
        e["baseline"] = {k: b.get(k) for k in ("expected", "lower", "upper")}
        evals.append(e)
    counts: Dict[str, int] = {}
    for e in evals:
        counts[e["status"]] = counts.get(e["status"], 0) + 1
    due = [e for e in evals if e["status"] not in ("NO DATA", "SUPPRESSED", "NOT STARTED", "IN PROGRESS")]
    met = [e for e in due if e["status"] in ("COMPLETED", "RECOVERED") and e.get("slo_met") is not False]
    sev = {"critical": 0, "warning": 0, "healthy": 0, "info": 0}
    for e in evals:
        sev[e["severity"]] += 1
    open_incs = [i for i in incs if i["state"] != "CLOSED"]
    exports = [e for e in evals if e["kind"] == "export"]
    dq = [{"product_id": e["product_id"], "name": e["name"], "errors": e.get("dq_errors"), "median": e.get("dq_median"), "z": e.get("dq_robust_z"), "spike": e.get("dq_spike")}
          for e in evals if e.get("dq_errors") is not None]
    recent = store.rows("SELECT at, actor, category, action, object_type, object_id, outcome FROM so_audit WHERE category IN ('incident','action','approval','config') "
                        "ORDER BY audit_id DESC LIMIT 12")
    return {"generated_at": wh.now().isoformat(), "env": env, "source": _src(), "demo": wh.is_demo(), "elapsed_ms": int((time.time() - t0) * 1000),
            "health_score": round(100 * (sev["healthy"] + sev["info"] * 0.9 + sev["warning"] * 0.5) / max(1, len(evals))),
            "slo": {"due": len(due), "met": len(met), "pct": round(100 * len(met) / len(due), 1) if due else None},
            "counts": counts, "severity": sev, "products": evals,
            "incidents": {"open": len(open_incs), "sev1": sum(1 for i in open_incs if i["severity"] == "SEV1"),
                          "unacknowledged": sum(1 for i in open_incs if not i.get("acknowledged_at")), "items": open_incs[:10]},
            "approvals_pending": len(inc_mod.pending_approvals(env)), "exports": exports, "dq": dq, "recent_changes": recent}


# ------------------------------------------------------------------ live push (server-sent events)

_LIVE = {"n": 0}
_LIVE_LOCK = threading.Lock()


def _fingerprint(cc: Dict[str, Any]) -> str:
    """What a person would notice changing on the status page (not timings or timestamps)."""
    import hashlib
    key = [cc.get("health_score"), cc.get("counts"), cc.get("incidents", {}).get("open"), cc.get("incidents", {}).get("unacknowledged"), cc.get("approvals_pending"),
           sorted((p.get("product_id"), p.get("status"), p.get("severity")) for p in cc.get("products", []))]
    return hashlib.sha1(json.dumps(key, sort_keys=True, default=str).encode()).hexdigest()[:12]


_FP_MEMO: Dict[Tuple[str, str], Tuple[float, str]] = {}


def _live_acquire() -> None:
    with _LIVE_LOCK:
        if _LIVE["n"] >= int(os.environ.get("SO_LIVE_MAX") or 400):
            raise HTTPException(429, "Too many live connections; the page falls back to polling")
        _LIVE["n"] += 1


def _live_release() -> None:
    with _LIVE_LOCK:
        _LIVE["n"] = max(0, _LIVE["n"] - 1)


def _live_peek(env: str) -> Optional[Dict[str, Any]]:
    """The status page as last cached (a dictionary read: no query, no thread). The page warmer keeps it fresh while anyone uses the page."""
    hit = _PAGE_CACHE.get(("cc", env))
    return hit[1] if hit else None


def _live_fp(env: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    hit = _PAGE_CACHE.get(("cc", env))
    if not hit:
        return None
    memo = _FP_MEMO.get(("cc", env))
    if memo and memo[0] == hit[0]:
        return memo[1], hit[1]                                  # same cached copy: the fingerprint is already known
    fp = _fingerprint(hit[1])
    _FP_MEMO[("cc", env)] = (hit[0], fp)
    return fp, hit[1]


async def _live_stream(env: str):
    """No thread per connection: one asyncio task that sleeps and compares fingerprints, so hundreds of open pages cost almost nothing."""
    import asyncio
    last = None
    beat = 0.0
    while True:
        got = _live_fp(env)
        if got is None:
            # nobody has built the page yet: build it once in the thread pool (single-flight through the page cache), then compare
            from starlette.concurrency import run_in_threadpool
            try:
                await run_in_threadpool(lambda: _page_cached(("cc", env), lambda: _command_center(env)))
            except Exception:  # noqa: BLE001
                yield ": retry\n\n"
            got = _live_fp(env)
        now = time.time()
        if got and got[0] != last:
            fp, cc = got
            first, last, beat = last is None, fp, now
            yield "event: status\ndata: " + json.dumps({"fingerprint": fp, "health_score": cc.get("health_score"), "open_incidents": cc.get("incidents", {}).get("open"),
                                                      "at": now, "first": first}) + "\n\n"
        elif now - beat > 20:
            beat = now
            yield ": heartbeat\n\n"
        await asyncio.sleep(float(os.environ.get("SO_LIVE_TICK_SEC") or 8))


@router.get("/live")
async def live(request: Request, user=Depends(require_cap("data.view"))):
    """Push channel for the status pages: one event when the portfolio changes (health score, counts, incidents), a heartbeat otherwise.
    The browser refetches on an event; the poll stays as the fallback. It reads the cached page, so it adds no query load and holds no thread."""
    _live_acquire()

    async def gen():
        try:
            async for chunk in _live_stream(user["env"]):
                if await request.is_disconnected():
                    break
                yield chunk
        finally:
            _live_release()
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------ first-party UX events (funnels, retention) - stays on this server

class UxEvent(BaseModel):
    name: str = Field(..., pattern=r"^[a-z_]{2,32}$")
    path: str = Field("", max_length=200)


_UX_NAMES = {"page_view", "filter_used", "report_download", "theme_switch", "ask_analyst"}


@router.post("/ux-event")
def ux_event(body: UxEvent, user=Depends(current_user)):
    """A page view or UI action, written to this product's own audit trail (category 'ux'): no third-party analytics, nothing leaves the server.
    Only a fixed list of event names is accepted and the path is reduced to its route (no query string, so no filter text or tokens)."""
    if body.name not in _UX_NAMES:
        raise HTTPException(400, "Unknown event")
    path = body.path.split("?")[0].split("#")[0][:120]
    store.audit("ux", body.name.upper(), actor=user["email"], env=user.get("env"), object_type="route", object_id=path, detail=None)
    return {"ok": True}


# ------------------------------------------------------------------ products

@router.get("/products")
def list_products(response: Response, fresh: bool = Query(False), user=Depends(require_cap("data.view"))):
    t = timing.Timer()
    out = _page_cached(("products", user["env"]), lambda: _list_products(user["env"]), force=fresh)
    t.mark("page")
    response.headers["Server-Timing"] = t.header(last_source())
    return out


def _list_products(env: str):
    incs = _incs(env)
    out, errs = [], []
    fw = wh.frameworks()
    for p, e in engine.evaluate_all(wh.products(), incidents=incs, on_error=lambda exc: errs.append(str(exc))):   # no evidence: keep the catalog, mark every product
        unavailable = errs[0] if errs else None
        if e is None:
            e = {"status": "NO EVIDENCE", "severity": "info", "reasons": [], "business_dt": None, "deadline": None, "baseline": {}}
        out.append({"id": p["id"], "name": p["name"], "domain": p["domain"], "tier": p.get("tier"), "owner": p.get("owner"), "kind": p.get("kind", "table"),
                    "framework": fw[p["id"]]["framework"], "framework_partner": fw[p["id"]]["partner"],
                    "target": p.get("target"), "schedule": p["schedule"], "status": e["status"], "severity": e["severity"], "rows": e.get("rows"),
                    "expected": (e.get("baseline") or {}).get("expected"), "reasons": e["reasons"], "upstream": p.get("upstream", []), "consumers": p.get("consumers", []),
                    "rejects": e.get("rejects"), "dq_errors": e.get("dq_errors"), "dq_median": e.get("dq_median"), "dq_spike": e.get("dq_spike"),
                    "delivery": e.get("delivery"), "business_dt": e["business_dt"], "deadline": e["deadline"], "tz": p["schedule"]["tz"]})
    cat = wh.catalog()
    unavailable = errs[0] if errs else None
    return {"items": out, "source": _src(), "evidence_unavailable": unavailable, "catalog_is_demo": bool(cat.get("demo_catalog")) and not wh.is_demo(),
            "real": bool(cat.get("real")), "catalog_source": cat.get("source"), "real_error": cat.get("real_error")}


@router.get("/pipeline")
def pipeline_overview(response: Response, period: str = Query("24h"), date_from: Optional[str] = Query(None, alias="from"), date_to: Optional[str] = Query(None, alias="to"),
                      fresh: bool = Query(False), user=Depends(require_cap("data.view"))):
    """Pipeline Health over a period (24h by default): SLO alerts, KPIs, delivery by SLO wave, usual end, delay reasons, 7-day trend."""
    from . import pipeline
    key = ("pipeline:" + period + ":" + str(date_from) + ":" + str(date_to), user["env"])
    t = timing.Timer()
    out = _page_cached(key, lambda: pipeline.overview(user["env"], period, date_from, date_to, _incs(user["env"])), warm=False, force=fresh)
    t.mark("page")
    response.headers["Server-Timing"] = t.header(last_source())
    return out


@router.get("/products/{pid}")
def product_detail(pid: str, days: int = Query(45, ge=7, le=120), user=Depends(require_cap("data.view"))):
    if not wh.product(pid):
        raise HTTPException(404, detail="Unknown data product")
    # cached like the status page (not kept warm: only the products people open are built, once per cache window, shared by everyone)
    return _page_cached((f"pd:{pid}:{days}", user["env"]), lambda: _product_detail(user["env"], pid, days), warm=False)


def _product_detail(env: str, pid: str, days: int):
    p = wh.product(pid)
    incs = _incs(env)
    e = engine.evaluate(p, incidents=incs)
    hist = engine.runs_for(pid, days) if p.get("kind") != "export" else []
    series = {}
    for r in hist:
        if r["RUN_STATUS"] == "SUCCEEDED":
            series[str(r["BUSINESS_DT"])] = {"date": str(r["BUSINESS_DT"]), "rows": int(r["TGT_ROW_CNT"] or 0), "rejects": int(r["REJECT_ROW_CNT"] or 0),
                                             "end": engine._iso(r["END_DTTM_UTC"]), "rerun": r.get("IS_RERUN") == "Y",
                                             "expected_zero": wh.expected_zero(p, r["BUSINESS_DT"])}
    for r in hist:     # days with only failures
        if str(r["BUSINESS_DT"]) not in series:
            series[str(r["BUSINESS_DT"])] = {"date": str(r["BUSINESS_DT"]), "rows": None, "rejects": None, "status": r["RUN_STATUS"]}
    # completion time vs deadline per day (minutes after window open, in the product's tz)
    dq = engine._q("SELECT BUSINESS_DT, ERROR_CD, SUM(ERR_CNT) AS N FROM ETL_AUDIT.DQ_ERROR_DAILY WHERE PRODUCT_ID = ? AND BUSINESS_DT >= ? "
                   "GROUP BY BUSINESS_DT, ERROR_CD ORDER BY BUSINESS_DT", [pid, dt.date.today() - dt.timedelta(days=days)])
    feeds = []
    for up in p.get("upstream") or []:
        if up.startswith("feed-"):
            feeds += engine._q("SELECT * FROM ETL_AUDIT.FEED_ARRIVAL WHERE FEED_ID = ? ORDER BY ARRIVED_DTTM_UTC DESC FETCH FIRST 6 ROWS ONLY", [up])
    samples = engine._q("SELECT * FROM ETL_AUDIT.DQ_REJECT_SAMPLE WHERE PRODUCT_ID = ? AND BUSINESS_DT = ? FETCH FIRST 50 ROWS ONLY", [pid, dt.date.fromisoformat(e["business_dt"])])
    return {"product": p, "evaluation": e, "series": sorted(series.values(), key=lambda x: x["date"]),
            "dq": [{"date": str(r["BUSINESS_DT"]), "code": r["ERROR_CD"], "n": int(r["N"])} for r in dq],
            "feeds": [{"feed": f["FEED_ID"], "file": f["FILE_NM"], "date": str(f["BUSINESS_DT"]), "arrived": engine._iso(f["ARRIVED_DTTM_UTC"]),
                       "bytes": f["FILE_BYTES"], "rows": f["ROW_CNT_EXCL_HEADER"], "header_rows": f["HEADER_ROWS"]} for f in feeds],
            "reject_samples": samples, "impact": inc_mod.impact(pid), "incidents": [i for i in incs if i["product_id"] == pid],
            "upstream": [{"id": u, "name": (wh.product(u) or {}).get("name") or next((f["name"] for f in wh.catalog().get("feeds", []) if f["id"] == u), u)} for u in p.get("upstream", [])],
            "source": _src()}


@router.get("/products/{pid}/monthly")
def product_monthly(pid: str, user=Depends(require_cap("data.view"))):
    rows = engine._q("SELECT TRUNC(BUSINESS_DT, 'MM') AS M, SUM(TGT_ROW_CNT) AS ROWS_LOADED, COUNT(*) AS RUNS, "
                     "SUM(CASE WHEN RUN_STATUS = 'FAILED' THEN 1 ELSE 0 END) AS FAILURES FROM ETL_AUDIT.LOAD_RUN_AUDIT WHERE PRODUCT_ID = ? "
                     "GROUP BY TRUNC(BUSINESS_DT, 'MM') ORDER BY M", [pid])
    today = wh.now().astimezone(wh.OPS_TZ).date()
    return {"items": [{"month": str(r["M"])[:7], "rows": int(r["ROWS_LOADED"] or 0), "runs": int(r["RUNS"]), "failures": int(r["FAILURES"]),
                       "partial": str(r["M"])[:7] == f"{today:%Y-%m}"} for r in rows], "note": "The current month is incomplete (partial) and is flagged, not compared."}


@router.get("/products/{pid}/anomalies")
def product_anomalies(pid: str, days: int = Query(60, ge=14, le=120), user=Depends(require_cap("data.view"))):
    """The Data Analysis Agent's anomaly engine (robust stats, change points, CUSUM) over the product's daily volumes.
    Expected-zero days are excluded, so a quiet Sunday is never called an anomaly."""
    from daa import anomaly
    p = wh.product(pid)
    if not p or p.get("kind") == "export":
        raise HTTPException(404, detail="Unknown table product")
    rows = engine.runs_for(pid, days)
    pts = {}
    for r in rows:
        if r["RUN_STATUS"] == "SUCCEEDED" and not wh.expected_zero(p, r["BUSINESS_DT"]):
            pts[str(r["BUSINESS_DT"])] = float(r["TGT_ROW_CNT"] or 0)
    series = sorted(pts.items())
    det = anomaly.detect_series(series, kind="count", sensitivity="medium", name=p["name"])
    def clean(v):
        if isinstance(v, (list, tuple)):
            return [clean(x) for x in v]
        return v if isinstance(v, (int, float, str, bool, type(None))) else str(v)
    return {"product_id": pid, "points": len(series), "methods": det.get("methods", []), "band": det.get("band"),
            "anomalies": [{k: clean(v) for k, v in a.items()} for a in (det.get("anomalies") or [])],
            "change_points": [clean(c) for c in (det.get("change_points") or [])], "trend": det.get("trend"),
            "assumptions": det.get("assumptions", []), "engine": "daa.anomaly.detect_series", "source": _src()}


@router.get("/lineage")
def lineage(user=Depends(require_cap("data.view"))):
    return _page_cached(("lineage", user["env"]), lambda: _lineage(user["env"]))


def _lineage(env: str):
    incs = _incs(env)
    nodes, edges = [], []
    for f in wh.catalog().get("feeds", []):
        nodes.append({"id": f["id"], "label": f["name"], "kind": "feed", "status": "COMPLETED", "severity": "healthy"})
    for p, e in engine.evaluate_all(wh.products(), incidents=incs):
        nodes.append({"id": p["id"], "label": p["name"], "kind": p.get("kind", "table"), "status": e["status"], "severity": e["severity"],
                      "tier": p.get("tier"), "target": p.get("target"), "domain": p["domain"]})
        for u in p.get("upstream") or []:
            edges.append({"source": u, "target": p["id"]})
        for c in p.get("consumers") or []:
            cid = "consumer:" + c
            if not any(n["id"] == cid for n in nodes):
                nodes.append({"id": cid, "label": c, "kind": "consumer", "status": None, "severity": None})
            edges.append({"source": p["id"], "target": cid})
    return {"nodes": nodes, "edges": edges, "standard": "Node/edge model maps 1:1 to OpenLineage Dataset/Job facets (see ARCHITECTURE.md)"}


# ------------------------------------------------------------------ incidents

class TransitionBody(BaseModel):
    to: str
    note: str = ""


class NoteBody(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class ProposeBody(BaseModel):
    kind: Optional[str] = None


class DecideBody(BaseModel):
    approve: bool
    comment: str = ""


def _wrap(fn, *a, **k):
    try:
        return fn(*a, **k)
    except KeyError:
        raise HTTPException(404, detail="Not found")
    except inc_mod.LifecycleError as exc:
        raise HTTPException(409, detail=str(exc))


@router.get("/incidents")
def incidents(state: Optional[str] = None, user=Depends(require_cap("data.view"))):
    return {"items": inc_mod.list_incidents(user["env"], state), "states": inc_mod.STATES}


@router.post("/incidents/scan")
def scan(user=Depends(require_cap("incident.triage"))):
    return inc_mod.scan(user["env"], actor=user["email"])


def _owned(iid: str, user) -> Dict[str, Any]:
    i = _wrap(inc_mod.get, iid)
    if i["env"] != user["env"]:
        raise HTTPException(404, detail="Not found in this environment")
    return i


@router.get("/incidents/{iid}")
def incident(iid: str, user=Depends(require_cap("data.view"))):
    i = _owned(iid, user)
    p = wh.product(i["product_id"])
    i["product_evaluation"] = engine.evaluate(p, incidents=_incs(user["env"]))
    return i


@router.post("/incidents/{iid}/transition")
def transition(iid: str, body: TransitionBody, user=Depends(require_cap("incident.triage"))):
    _owned(iid, user)
    return _wrap(inc_mod.transition, iid, body.to, user["email"], body.note)


@router.post("/incidents/{iid}/notes")
def add_note(iid: str, body: NoteBody, user=Depends(require_cap("incident.triage"))):
    _owned(iid, user)
    _wrap(inc_mod.note, iid, user["email"], body.text)
    return inc_mod.get(iid)


@router.post("/incidents/{iid}/propose")
def propose(iid: str, body: ProposeBody, user=Depends(require_cap("action.propose"))):
    _owned(iid, user)
    return _wrap(inc_mod.propose, iid, user["email"], body.kind)


@router.post("/actions/{aid}/decide")
def decide(aid: str, body: DecideBody, user=Depends(require_cap("action.approve"))):
    a = store.one("SELECT env FROM so_actions WHERE action_id = ?", (aid,))
    if not a or a["env"] != user["env"]:
        raise HTTPException(404, detail="Not found")
    return _wrap(inc_mod.decide, aid, user["email"], body.approve, body.comment)


@router.post("/incidents/{iid}/execute")
def execute(iid: str, user=Depends(require_cap("action.propose"))):
    _owned(iid, user)
    return _wrap(inc_mod.execute, iid, user["email"])


@router.post("/incidents/{iid}/verify")
def verify(iid: str, user=Depends(require_cap("incident.triage"))):
    _owned(iid, user)
    try:
        return _wrap(inc_mod.verify, iid, user["email"])
    except guarded_sql.QueryDenied as exc:
        raise HTTPException(400, detail=str(exc))


@router.get("/approvals")
def approvals(user=Depends(require_cap("data.view"))):
    return {"items": inc_mod.pending_approvals(user["env"]), "can_approve": "action.approve" in caps_for(user["env_role"]), "me": user["email"]}


# ------------------------------------------------------------------ SQL / audit / diagnostics

class SqlBody(BaseModel):
    sql: str = Field(min_length=1, max_length=20000)
    purpose: str = ""
    connection: Optional[str] = Field(default=None, max_length=128)


@router.get("/connections")
def analysis_connections(user=Depends(require_cap("analysis.run"))):
    """Connections an administrator onboarded for the caller's environment; every query on them is read-only."""
    return {"env": user["env"], "items": guarded_sql.connections_for(user["env"]), "read_only": True}


@router.post("/sql")
def run_sql(body: SqlBody, user=Depends(require_cap("analysis.run"))):
    try:
        res = guarded_sql.run(body.sql, env=user["env"], actor=user["email"], purpose=body.purpose, source="sql-analysis", connection=body.connection)
    except guarded_sql.QueryDenied as exc:
        raise HTTPException(400, detail=str(exc))
    store.audit("query", "SQL_RUN", actor=user["email"], env=user["env"], object_type="query", object_id=res.query_id, detail={"rows": res.row_count, "connection": body.connection})
    return res.as_dict(500)


@router.get("/queries")
def query_log(limit: int = Query(50, le=500), user=Depends(require_cap("data.view"))):
    mine = ROLE_RANK.get(user["env_role"], 0) < 3
    q = "SELECT * FROM so_query_log WHERE env = ?" + (" AND actor = ?" if mine else "") + " ORDER BY at DESC LIMIT ?"
    args = [user["env"]] + ([user["email"]] if mine else []) + [limit]
    return {"items": store.rows(q, args), "scope": "mine" if mine else "all users (admin)"}


@router.get("/audit")
def audit(category: Optional[str] = None, limit: int = Query(200, le=2000), user=Depends(require_cap("incident.triage"))):
    q, args = "SELECT * FROM so_audit WHERE 1 = 1", []
    if category:
        q += " AND category = ?"
        args.append(category)
    q += " ORDER BY audit_id DESC LIMIT ?"
    args.append(limit)
    return {"items": [{**r, "detail": store.jload(r.get("detail"), r.get("detail"))} for r in store.rows(q, args)]}


@router.get("/housekeeping")
def housekeeping_status(user=Depends(require_cap("users.admin"))):
    """Retention settings, current sizes and the last clean-up (administrators)."""
    from ..platform import housekeeping
    return {"settings": housekeeping.settings(), "sizes": housekeeping.sizes(), "last_run": housekeeping.last_run()}


@router.post("/housekeeping/run")
def housekeeping_run(user=Depends(require_cap("users.admin"))):
    from ..platform import housekeeping
    return housekeeping.run(actor=user["email"])


@router.get("/system/health")
def system_health(user=Depends(current_user)):
    from ..copilot import providers, runs as cruns
    checks = []

    def chk(name, fn):
        t = time.time()
        try:
            detail = fn()
            checks.append({"name": name, "ok": True, "detail": detail, "ms": int((time.time() - t) * 1000)})
        except Exception as exc:  # noqa: BLE001
            checks.append({"name": name, "ok": False, "detail": wh.safe_error(exc), "ms": int((time.time() - t) * 1000)})

    chk("App state store (SQLite)", lambda: f"{store.one('SELECT COUNT(*) AS n FROM so_incidents')['n']} incidents")
    chk("Evidence warehouse", lambda: f"{_src()}: {wh.executor_for(user['env']).query('SELECT COUNT(*) FROM ETL_AUDIT.LOAD_RUN_AUDIT')[1][0][0]:,} audit rows")
    chk("SQL guard (DAA sql_guard + Studio sql_safety)", lambda: _guard_selftest())
    chk("DAA engines (intent, intake, anomaly)", lambda: _daa_selftest())
    chk("Analyst engine", lambda: providers.active().describe())
    chk("Analyst runs", lambda: f"{cruns.active_count()} active, journal folder …/{cruns.journal_dir().name}")
    chk("Claude Code CLI (per-user seats, LIVE only)", lambda: shutil.which(os.environ.get("SO_CLAUDE_BIN", "claude")) or "not installed on this host")
    du = shutil.disk_usage(str(store.data_dir()))
    chk("Data folder disk", lambda: f"{du.free / 1e9:.1f} GB free of {du.total / 1e9:.0f} GB")
    return {"ok": all(c["ok"] for c in checks if "LIVE only" not in c["name"]), "checks": checks, "demo": wh.is_demo(), "clock": wh.now().isoformat()}


def _guard_selftest() -> str:
    bad = ["DELETE FROM CHARTER.ACCOUNT", "SELECT * FROM CHARTER.ACCOUNT@PRODLINK", "SELECT * FROM SYS.USER$", "BEGIN NULL; END;"]
    for s in bad:
        try:
            guarded_sql.authorize(s, "DEV")
            raise RuntimeError(f"guard accepted: {s}")
        except guarded_sql.QueryDenied:
            pass
    guarded_sql.authorize("SELECT COUNT(*) FROM ETL_AUDIT.LOAD_RUN_AUDIT", "DEV")
    return f"{len(bad)} unsafe statements rejected, 1 safe accepted"


def _daa_selftest() -> str:
    from daa import intake, intent
    q = "why did contact dictionary load zero rows"
    u = intent.infer(q, q, [], intake._constraints(q, q), intake._task_types(q))
    return f"intent primary='{u.get('primary')}'"
