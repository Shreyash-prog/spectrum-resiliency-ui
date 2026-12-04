"""
Incident lifecycle, impact analysis, remediation actions with dry-run / four-eyes approval, and
(DEMO only) recovery simulation.

    DETECTED -> TRIAGED -> ACKNOWLEDGED -> INVESTIGATING -> REMEDIATION_PROPOSED -> APPROVAL
             -> RECOVERING -> VERIFIED -> CLOSED

Every transition is validated here (not in the UI), written to so_incident_events with actor and
correlation id, and mirrored in the unified audit trail.
"""
from __future__ import annotations

import datetime as dt
import threading
import time
from typing import Any, Dict, List, Optional

from ..platform import store
from . import engine, warehouse as wh

STATES = ["DETECTED", "TRIAGED", "ACKNOWLEDGED", "INVESTIGATING", "REMEDIATION_PROPOSED", "APPROVAL",
          "RECOVERING", "VERIFIED", "CLOSED"]
OPEN_STATES = STATES[:7]
# allowed forward moves (plus CLOSED from any state as "closed - no action / false positive", reason required)
NEXT = {"DETECTED": ["TRIAGED", "ACKNOWLEDGED"], "TRIAGED": ["ACKNOWLEDGED"], "ACKNOWLEDGED": ["INVESTIGATING"],
        "INVESTIGATING": ["REMEDIATION_PROPOSED"], "REMEDIATION_PROPOSED": ["APPROVAL", "RECOVERING", "INVESTIGATING"],
        "APPROVAL": ["RECOVERING", "REMEDIATION_PROPOSED"], "RECOVERING": ["VERIFIED", "INVESTIGATING"],
        "VERIFIED": ["CLOSED"], "CLOSED": []}

# capability -> minimum role rank in the request's environment (VIEWER=1, EDITOR=2, ADMIN=3)
CAPABILITIES = {"data.view": 1, "analysis.run": 1, "incident.triage": 2, "action.propose": 2, "config.edit": 2,
                "action.approve": 3, "users.admin": 3, "credentials.manage": 3}

KIND_OF = {"ZERO VOLUME": "ZERO_VOLUME", "LATE": "LATE", "FAILED": "FAILED"}


def _ts() -> float:
    """Event time: the demo clock in DEMO (it ticks in real time), wall clock otherwise."""
    return wh.now().timestamp()


class LifecycleError(ValueError):
    pass


def severity(p: Dict[str, Any], kind: str) -> str:
    tier = int(p.get("tier", 3))
    if kind in ("ZERO_VOLUME", "LATE", "FAILED", "EXPORT_INCOMPLETE"):
        return {1: "SEV1", 2: "SEV2"}.get(tier, "SEV3")
    return "SEV2" if tier == 1 else "SEV3"


def downstream(pid: str) -> List[Dict[str, Any]]:
    """Every product that (transitively) depends on pid, with hop count."""
    out, frontier, seen = [], [(pid, 0)], {pid}
    while frontier:
        cur, hop = frontier.pop(0)
        for p in wh.products():
            if cur in (p.get("upstream") or []) and p["id"] not in seen:
                seen.add(p["id"])
                out.append({"product_id": p["id"], "name": p["name"], "hops": hop + 1, "tier": p.get("tier"), "consumers": p.get("consumers", [])})
                frontier.append((p["id"], hop + 1))
    return out


def impact(pid: str) -> Dict[str, Any]:
    p = wh.product(pid) or {}
    ds = downstream(pid)
    consumers = list(dict.fromkeys((p.get("consumers") or []) + [c for d in ds for c in d["consumers"]]))
    return {"downstream_products": ds, "consumers": consumers, "external": [c for c in consumers if "external" in c.lower()]}


# ------------------------------------------------------------------ detection

def list_incidents(env: str = "DEV", state: Optional[str] = None, include_closed: bool = True) -> List[Dict[str, Any]]:
    q = "SELECT * FROM so_incidents WHERE env = ?"
    args: list = [env]
    if state:
        q += " AND state = ?"
        args.append(state)
    elif not include_closed:
        q += " AND state != 'CLOSED'"
    q += " ORDER BY CASE severity WHEN 'SEV1' THEN 1 WHEN 'SEV2' THEN 2 ELSE 3 END, detected_at DESC"
    return [_view(r) for r in store.rows(q, args)]


def _view(r: Dict[str, Any]) -> Dict[str, Any]:
    r = dict(r)
    r["impact"] = store.jload(r.get("impact"), {})
    r["evidence"] = store.jload(r.get("evidence"), {})
    now = wh.now().timestamp()
    r["age_min"] = int((now - r["detected_at"]) / 60)
    r["ack_min"] = int((r["acknowledged_at"] - r["detected_at"]) / 60) if r.get("acknowledged_at") else None
    p = wh.product(r["product_id"]) or {}
    r["product_name"] = p.get("name")
    r["tier"] = p.get("tier")
    r["runbook"] = (wh.catalog().get("runbooks") or {}).get(r["kind"] if r["kind"] != "FAILED" else "LATE")
    return r


def get(incident_id: str) -> Dict[str, Any]:
    r = store.one("SELECT * FROM so_incidents WHERE incident_id = ?", (incident_id,))
    if not r:
        raise KeyError(incident_id)
    v = _view(r)
    v["events"] = [{**e, "data": store.jload(e.get("data"), None)} for e in
                   store.rows("SELECT * FROM so_incident_events WHERE incident_id = ? ORDER BY event_id", (incident_id,))]
    v["actions"] = [_action_view(a) for a in store.rows("SELECT * FROM so_actions WHERE incident_id = ? ORDER BY proposed_at", (incident_id,))]
    v["allowed_next"] = NEXT.get(v["state"], [])
    return v


def scan(env: str = "DEV", actor: str = "system:detector") -> Dict[str, Any]:
    """Evaluate every product and open/refresh incidents. Idempotent (fingerprint per product/kind/business date)."""
    incs = list_incidents(env)
    created, evaluated = [], []
    for p, ev in engine.evaluate_all(wh.products(), incidents=incs):
        evaluated.append(ev)
        kind = None
        if ev["status"] in KIND_OF:
            kind = KIND_OF[ev["status"]]
            if p.get("kind") == "export" and ev["status"] == "LATE":
                kind = "EXPORT_INCOMPLETE"
        elif ev.get("dq_spike"):
            kind = "DQ_SPIKE"
        if not kind:
            continue
        fp = f"{env}|{p['id']}|{kind}|{ev['business_dt']}"
        if store.one("SELECT 1 AS x FROM so_incidents WHERE fingerprint = ?", (fp,)):
            continue
        title = {"ZERO_VOLUME": f"{p['name']}: zero rows loaded", "LATE": f"{p['name']}: load missing past SLO",
                 "FAILED": f"{p['name']}: load failed", "DQ_SPIKE": f"{p['name']}: DQ rejection spike",
                 "EXPORT_INCOMPLETE": f"{p['name']}: delivery incomplete"}[kind]
        iid = "INC-" + store.new_id("x")[2:]
        detected = wh.now().timestamp()
        store.exec_("INSERT INTO so_incidents (incident_id, product_id, env, kind, severity, title, state, owner, business_dt, impact, evidence, fingerprint, "
                    "detected_at, updated_at, is_demo) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (iid, p["id"], env, kind, severity(p, kind), title, "DETECTED", p.get("owner"), ev["business_dt"], store.jdump(impact(p["id"])),
                     store.jdump({"status": ev["status"], "reasons": ev["reasons"], "rows": ev.get("rows"), "baseline": ev.get("baseline"),
                                  "delivery": ev.get("delivery"), "dq": {k: ev.get(k) for k in ("dq_errors", "dq_median", "dq_robust_z")}}),
                     fp, detected, detected, 1 if wh.is_demo() else 0))
        _event(iid, actor, "DETECTED", None, "DETECTED", "; ".join(ev["reasons"]) or ev["status"])
        store.audit("incident", "DETECTED", actor=actor, env=env, object_type="incident", object_id=iid, detail={"product": p["id"], "kind": kind})
        created.append(iid)
    return {"created": created, "evaluated": len(evaluated)}


def _event(iid: str, actor: str, kind: str, frm: Optional[str], to: Optional[str], note: str = "", data: Any = None) -> None:
    from ..platform.context import correlation_id
    store.exec_("INSERT INTO so_incident_events (incident_id, at, actor, kind, from_state, to_state, note, data, correlation_id) VALUES (?,?,?,?,?,?,?,?,?)",
                (iid, _ts(), actor, kind, frm, to, note, store.jdump(data) if data is not None else None, correlation_id()))


def transition(iid: str, to: str, actor: str, note: str = "", owner: Optional[str] = None) -> Dict[str, Any]:
    inc = get(iid)
    frm = inc["state"]
    to = to.upper()
    if to == "CLOSED" and frm != "VERIFIED":
        if not note.strip():
            raise LifecycleError("Closing without verification needs a reason (e.g. false positive, duplicate)")
    elif to not in NEXT.get(frm, []):
        raise LifecycleError(f"Cannot move from {frm} to {to}. Allowed: {', '.join(NEXT.get(frm, [])) or 'none'}")
    if to == "RECOVERING" and frm == "REMEDIATION_PROPOSED":
        pend = [a for a in inc["actions"] if a["requires_approval"] and a["status"] not in ("APPROVED", "EXECUTED", "REJECTED")]
        if pend:
            raise LifecycleError("A proposed action needs approval before recovery can start")
    now = _ts()
    sets = ["state = ?", "updated_at = ?"]
    args: list = [to, now]
    if to == "ACKNOWLEDGED":
        sets.append("acknowledged_at = ?"); args.append(now)
        sets.append("owner = ?"); args.append(owner or actor)
    if to == "VERIFIED":
        sets.append("resolved_at = ?"); args.append(now)
    if to == "CLOSED":
        sets.append("closed_at = ?"); args.append(now)
    store.exec_(f"UPDATE so_incidents SET {', '.join(sets)} WHERE incident_id = ?", (*args, iid))
    _event(iid, actor, "STATE", frm, to, note)
    store.audit("incident", f"STATE_{to}", actor=actor, env=inc["env"], object_type="incident", object_id=iid, detail={"from": frm, "note": note[:300]})
    return get(iid)


def note(iid: str, actor: str, text: str, data: Any = None) -> None:
    get(iid)
    _event(iid, actor, "NOTE", None, None, text[:2000], data)


# ------------------------------------------------------------------ actions

ACTION_TEMPLATES = {
    "ZERO_VOLUME": [
        {"kind": "notify_source", "title": "Request a re-send of today's upstream file from the source owner", "risk": "low", "requires_approval": False},
        {"kind": "rerun_load", "title": "Re-run the load for the business date after the re-send arrives", "risk": "medium", "requires_approval": True},
        {"kind": "redeliver_downstream", "title": "Re-deliver downstream exports that shipped empty", "risk": "low", "requires_approval": False},
    ],
    "LATE": [{"kind": "rerun_upstream", "title": "Re-run the failed upstream staging load, then this load in dependency order", "risk": "medium", "requires_approval": True}],
    "FAILED": [{"kind": "rerun_load", "title": "Re-run the failed load after the blocking error is cleared", "risk": "medium", "requires_approval": True}],
    "EXPORT_INCOMPLETE": [{"kind": "redeliver_parts", "title": "Re-deliver the missing part(s), then write the done file last", "risk": "low", "requires_approval": True}],
    "DQ_SPIKE": [{"kind": "source_ticket", "title": "Raise a source-data defect for the dominant error code with sample rows", "risk": "low", "requires_approval": False},
                 {"kind": "config_change", "title": "Propose an EH configuration change (dry-run + approval)", "risk": "high", "requires_approval": True}],
}


def _action_view(a: Dict[str, Any]) -> Dict[str, Any]:
    a = dict(a)
    for k in ("dry_run", "params", "result"):
        a[k] = store.jload(a.get(k), None)
    a["requires_approval"] = bool(a["requires_approval"])
    return a


def dry_run(inc: Dict[str, Any], kind: str) -> Dict[str, Any]:
    """Deterministic, evidence-based preview of what the action would change. Nothing is executed."""
    p = wh.product(inc["product_id"]) or {}
    eh = p.get("eh_config") or {}
    steps, checks = [], []
    if kind in ("rerun_load", "rerun_upstream"):
        target = p.get("target")
        d = inc["business_dt"]
        runs = [r for r in engine.runs_for(inc["product_id"], 2) if str(r["BUSINESS_DT"]) == d]
        loaded = sum(int(r["TGT_ROW_CNT"] or 0) for r in runs if r["RUN_STATUS"] == "SUCCEEDED")
        if kind == "rerun_upstream":
            up = (p.get("upstream") or [None])[0]
            steps.append(f"Re-run {up} (EH job for {up}) for business date {d}")
        steps.append(f"Re-run {eh.get('job', 'the load job')} (workflow {eh.get('workflow', '?')}) for business date {d}")
        checks.append({"check": f"Rows already loaded in {target} for {d}", "value": loaded,
                       "ok": loaded == 0 or p.get("load_type") == "TRUNCATE_RELOAD",
                       "why": "0 rows -> an APPEND re-run cannot create duplicates" if loaded == 0 else "rows exist: a re-run must truncate the partition first"})
        checks.append({"check": "Load type", "value": p.get("load_type"), "ok": True, "why": "APPEND reloads only the business date partition"})
        checks.append({"check": "Downstream products to refresh after", "value": [x["name"] for x in downstream(inc["product_id"])], "ok": True})
    elif kind in ("redeliver_parts", "redeliver_downstream"):
        steps.append("Regenerate the extract from the (re)loaded source table")
        steps.append("Upload all parts, verify header-excluded row counts equal the source, then write _DONE last")
        checks.append({"check": "Partner pickup window", "value": "until 12:00 local", "ok": True})
    elif kind == "notify_source":
        steps.append("Open a source ticket with the header-only file name, size and arrival time as evidence")
    elif kind == "config_change":
        steps.append("Create a draft EH config change; Studio lint + dry-run validation; approval by an ADMIN; apply in DEV first")
    else:
        steps.append("Raise a ticket with evidence")
    return {"steps": steps, "checks": checks, "env": inc["env"], "executes_sql": False,
            "writes": ["EH job trigger (scheduler API)"] if kind.startswith("rerun") else [],
            "generated_at": wh.now().isoformat(), "mode": "DEMO simulation" if wh.is_demo() else "LIVE (requires scheduler integration)"}


def propose(iid: str, actor: str, kind: Optional[str] = None) -> Dict[str, Any]:
    inc = get(iid)
    tmpl = ACTION_TEMPLATES.get(inc["kind"], [])
    chosen = [t for t in tmpl if (kind is None or t["kind"] == kind)]
    if not chosen:
        raise LifecycleError(f"No action '{kind}' for a {inc['kind']} incident")
    existing = {a["kind"] for a in inc["actions"]}
    tier = int(wh.product(inc["product_id"]).get("tier", 3))
    for t in chosen:
        if t["kind"] in existing:
            continue
        aid = "ACT-" + store.new_id("x")[2:]
        req = t["requires_approval"] or (tier == 1 and t["risk"] != "low")
        store.exec_("INSERT INTO so_actions (action_id, incident_id, kind, title, risk, requires_approval, status, proposed_by, proposed_at, dry_run, env) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (aid, iid, t["kind"], t["title"], t["risk"], 1 if req else 0, "PROPOSED", actor, _ts(),
                     store.jdump(dry_run(inc, t["kind"])), inc["env"]))
        _event(iid, actor, "ACTION_PROPOSED", None, None, t["title"], {"action_id": aid, "requires_approval": req})
        store.audit("action", "PROPOSED", actor=actor, env=inc["env"], object_type="action", object_id=aid, detail={"incident": iid, "kind": t["kind"]})
    inc = get(iid)
    if inc["state"] == "INVESTIGATING":
        inc = transition(iid, "REMEDIATION_PROPOSED", actor, "Remediation proposed")
    if any(a["requires_approval"] and a["status"] == "PROPOSED" for a in inc["actions"]) and inc["state"] == "REMEDIATION_PROPOSED":
        for a in inc["actions"]:
            if a["requires_approval"] and a["status"] == "PROPOSED":
                store.exec_("UPDATE so_actions SET status = 'PENDING_APPROVAL' WHERE action_id = ?", (a["action_id"],))
        inc = transition(iid, "APPROVAL", actor, "Waiting for approver")
    return inc


def decide(action_id: str, actor: str, approve: bool, comment: str = "") -> Dict[str, Any]:
    a = store.one("SELECT * FROM so_actions WHERE action_id = ?", (action_id,))
    if not a:
        raise KeyError(action_id)
    if a["status"] != "PENDING_APPROVAL":
        raise LifecycleError(f"Action is {a['status']}, not waiting for approval")
    if a["proposed_by"] == actor:
        raise LifecycleError("Four-eyes rule: the person who proposed an action cannot approve it")
    st = "APPROVED" if approve else "REJECTED"
    store.exec_("UPDATE so_actions SET status = ?, approved_by = ?, approved_at = ? WHERE action_id = ?", (st, actor, _ts(), action_id))
    _event(a["incident_id"], actor, f"ACTION_{st}", None, None, comment or a["title"], {"action_id": action_id})
    store.audit("approval", st, actor=actor, env=a["env"], object_type="action", object_id=action_id, detail={"incident": a["incident_id"], "comment": comment[:300]})
    inc = get(a["incident_id"])
    if not approve and inc["state"] == "APPROVAL":
        inc = transition(inc["incident_id"], "REMEDIATION_PROPOSED", actor, "Action rejected")
    return inc


def pending_approvals(env: str) -> List[Dict[str, Any]]:
    rows = store.rows("SELECT a.*, i.title AS incident_title, i.severity, i.product_id FROM so_actions a JOIN so_incidents i ON i.incident_id = a.incident_id "
                      "WHERE a.env = ? AND a.status = 'PENDING_APPROVAL' ORDER BY a.proposed_at", (env,))
    return [_action_view(r) for r in rows]


def execute(iid: str, actor: str) -> Dict[str, Any]:
    """Start recovery: every approval-required action must be APPROVED. DEMO: simulate the re-send, the
    re-run and the re-delivery against the synthetic warehouse; LIVE: would hand off to the scheduler."""
    inc = get(iid)
    if inc["state"] not in ("APPROVAL", "REMEDIATION_PROPOSED"):
        raise LifecycleError(f"Recovery can start from APPROVAL or REMEDIATION_PROPOSED, not {inc['state']}")
    blocked = [a for a in inc["actions"] if a["requires_approval"] and a["status"] != "APPROVED"]
    if blocked:
        raise LifecycleError(f"Waiting for approval: {', '.join(a['title'] for a in blocked)}")
    if not wh.is_demo():
        raise LifecycleError("Execution needs the scheduler integration (not configured). Run the approved steps in the scheduler and record them here.")
    inc = transition(iid, "RECOVERING", actor, "Recovery started (DEMO simulation)")
    for a in inc["actions"]:
        if a["status"] in ("APPROVED", "PROPOSED"):
            store.exec_("UPDATE so_actions SET status = 'EXECUTING', executed_at = ? WHERE action_id = ?", (_ts(), a["action_id"]))
    threading.Thread(target=_simulate, args=(inc, actor), daemon=True, name=f"recover-{iid}").start()
    return inc


def _simulate(inc: Dict[str, Any], actor: str) -> None:
    pid = inc["product_id"]
    p = wh.product(pid)
    d = dt.date.fromisoformat(inc["business_dt"])
    clock = wh.now().replace(tzinfo=None)
    try:
        if inc["kind"] == "ZERO_VOLUME":
            # the re-sent file is a normal day's volume for the business date: the demo baseline is weekday-seasonal, so a weekend date
            # re-sends the weekend factor of a weekday (a fixed 61,904 failed 'rows vs expected band' whenever the demo was opened on a weekend)
            n = int(61_904 * (wh.BASE.get(pid, (0, 0, 0, 1.0))[3] if d.weekday() >= 5 else 1.0))
            time.sleep(1.5)
            feed = (p.get("upstream") or ["feed"])[0]
            wh.DemoSimulator.write([("INSERT INTO ETL_AUDIT.FEED_ARRIVAL VALUES (?,?,?,?,?,?,?,?)",
                                     [feed, f"{feed.replace('feed-', '')}_{d:%Y%m%d}_resend.dat", d, clock + dt.timedelta(minutes=2), n * 180 + 118, n, 1, "RECEIVED"])])
            _event(inc["incident_id"], "system:recovery", "RECOVERY_STEP", None, None, f"Source re-sent the file: {n:,} data rows (header excluded)")
            time.sleep(1.5)
            run_id = f"R9{int(time.time()) % 100000:05d}"
            wh.DemoSimulator.write([("INSERT INTO ETL_AUDIT.LOAD_RUN_AUDIT VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                     [run_id, pid, p["eh_config"]["workflow"], p["eh_config"]["job"], p["target"], d, clock + dt.timedelta(minutes=4), None, "RUNNING", n, 0, 0, p.get("load_type"), None, "Y"])])
            _event(inc["incident_id"], "system:recovery", "RECOVERY_STEP", None, None, f"Re-run {run_id} of {p['eh_config']['job']} started")
            time.sleep(2.5)
            rejects = 37
            wh.DemoSimulator.write([
                ("UPDATE ETL_AUDIT.LOAD_RUN_AUDIT SET RUN_STATUS = 'SUCCEEDED', END_DTTM_UTC = ?, TGT_ROW_CNT = ?, REJECT_ROW_CNT = ? WHERE RUN_ID = ?",
                 [clock + dt.timedelta(minutes=11), n - rejects, rejects, run_id]),
                ("INSERT INTO CHARTER.CONTACT_DICTIONARY SELECT 7000000 + i, 'ACCT-' || (10000000 + (i * 7919) % 90000000), "
                 "CASE i % 3 WHEN 0 THEN 'EMAIL' WHEN 1 THEN 'PHONE' ELSE 'SMS' END, CASE i % 9 WHEN 0 THEN 'ES' ELSE 'EN' END, ?::DATE FROM range(?) t(i)", [d, n - rejects]),
            ])
            _event(inc["incident_id"], "system:recovery", "RECOVERY_STEP", None, None, f"Re-run {run_id} succeeded: {n - rejects:,} rows loaded, {rejects} rejected")
            for ds in downstream(pid):
                dp = wh.product(ds["product_id"])
                if dp and dp.get("kind") == "export":
                    time.sleep(1.0)
                    parts = dp["export"]["expected_parts"]
                    per = (n - rejects) // parts
                    stm = [("DELETE FROM ETL_AUDIT.S3_DELIVERY WHERE PRODUCT_ID = ? AND BUSINESS_DT = ?", [dp["id"], d])]
                    for k in range(1, parts + 1):
                        rows = per if k < parts else (n - rejects) - per * (parts - 1)
                        stm.append(("INSERT INTO ETL_AUDIT.S3_DELIVERY VALUES (?,?,?,?,?,?,?,?,?)",
                                    [dp["id"], dp["export"]["bucket"], f"{dp['export']['prefix']}{d:%Y%m%d}/part-{k:04d}.csv", d, k, "N", clock + dt.timedelta(minutes=14 + k), rows, rows * 90 + 96]))
                    stm.append(("INSERT INTO ETL_AUDIT.S3_DELIVERY VALUES (?,?,?,?,?,?,?,?,?)",
                                [dp["id"], dp["export"]["bucket"], f"{dp['export']['prefix']}{d:%Y%m%d}/_DONE", d, 0, "Y", clock + dt.timedelta(minutes=17), 0, 0]))
                    wh.DemoSimulator.write(stm)
                    _event(inc["incident_id"], "system:recovery", "RECOVERY_STEP", None, None, f"Re-delivered {dp['name']}: {parts} parts + _DONE, {n - rejects:,} rows")
        elif inc["kind"] in ("EXPORT_INCOMPLETE",):
            time.sleep(2)
            exp = p["export"]
            wh.DemoSimulator.write([
                ("INSERT INTO ETL_AUDIT.S3_DELIVERY VALUES (?,?,?,?,?,?,?,?,?)", [pid, exp["bucket"], f"{exp['prefix']}{d:%Y%m%d}/part-0008.txt.gz.gpg", d, 8, "N", clock, 25_397, 2_100_000]),
                ("UPDATE ETL_AUDIT.S3_DELIVERY SET ROW_CNT_EXCL_HEADER = 22_773 WHERE PRODUCT_ID = ? AND BUSINESS_DT = ? AND PART_NO = 7", [pid, d]),
                ("INSERT INTO ETL_AUDIT.S3_DELIVERY VALUES (?,?,?,?,?,?,?,?,?)", [pid, exp["bucket"], f"{exp['prefix']}{d:%Y%m%d}/_DONE", d, 0, "Y", clock + dt.timedelta(minutes=1), 0, 0])])
            _event(inc["incident_id"], "system:recovery", "RECOVERY_STEP", None, None, "Part 0008 re-delivered, part 0007 completed, _DONE written")
        else:
            time.sleep(2)
            _event(inc["incident_id"], "system:recovery", "RECOVERY_STEP", None, None, "Simulated scheduler hand-off complete")
        store.exec_("UPDATE so_actions SET status = 'EXECUTED', result = ? WHERE incident_id = ? AND status = 'EXECUTING'",
                    (store.jdump({"ok": True, "simulated": True}), inc["incident_id"]))
        _event(inc["incident_id"], "system:recovery", "RECOVERY_DONE", None, None, "Recovery steps finished - verify the values to resolve")
    except Exception as exc:  # noqa: BLE001
        _event(inc["incident_id"], "system:recovery", "RECOVERY_FAILED", None, None, wh.safe_error(exc))


def verify(iid: str, actor: str) -> Dict[str, Any]:
    """Re-evaluate the product and reconcile the target table against the audit row count with guarded SQL."""
    from . import guarded_sql
    inc = get(iid)
    if inc["state"] != "RECOVERING":
        raise LifecycleError("Only a RECOVERING incident can be verified")
    if any(e["kind"] == "RECOVERY_DONE" for e in inc["events"]) is False:
        raise LifecycleError("Recovery is still running")
    p = wh.product(inc["product_id"])
    checks: List[Dict[str, Any]] = []
    # 1. status engine (pretend the incident is no longer RECOVERING)
    others = [i for i in list_incidents(inc["env"]) if i["incident_id"] != iid]
    ev = engine.evaluate(p, incidents=others)
    band = ev.get("baseline") or {}
    ok_status = ev["status"] in ("COMPLETED", "RECOVERED")
    checks.append({"check": "Status engine", "value": ev["status"], "ok": ok_status, "detail": "; ".join(ev["reasons"])})
    rows = ev.get("rows") or 0
    in_band = band.get("expected") and band["lower"] * 0.85 <= rows <= band["upper"] * 1.15
    checks.append({"check": "Rows vs expected band", "value": rows, "ok": bool(in_band), "detail": f"band {band.get('lower', 0):,.0f}-{band.get('upper', 0):,.0f}"})
    evidence = []
    if p.get("kind") != "export" and p["target"] == "CHARTER.CONTACT_DICTIONARY":
        q = guarded_sql.run(f"SELECT INSERT_DT, COUNT(*) AS ROW_CNT FROM CHARTER.CONTACT_DICTIONARY WHERE INSERT_DT = DATE '{inc['business_dt']}' GROUP BY INSERT_DT",
                            env=inc["env"], actor=actor, purpose=f"Verify {iid}: reconcile target rows with the audit", source="verification")
        cnt = int(q.rows[0][1]) if q.rows else 0
        checks.append({"check": "Target table rows = audit TGT_ROW_CNT", "value": f"{cnt:,} = {rows:,}", "ok": cnt == rows, "query_id": q.query_id})
        evidence.append(q.as_dict())
    for ds in downstream(inc["product_id"]):
        dp = wh.product(ds["product_id"])
        if dp and dp.get("kind") == "export":
            e2 = engine.evaluate(dp, incidents=others)
            checks.append({"check": f"Downstream {dp['name']}", "value": e2["status"], "ok": e2["status"] in ("COMPLETED", "RECOVERED"), "detail": "; ".join(e2["reasons"])})
    passed = all(c["ok"] for c in checks)
    _event(iid, actor, "VERIFICATION", None, None, "Verification passed" if passed else "Verification failed", {"checks": checks, "queries": evidence})
    store.audit("incident", "VERIFY", actor=actor, env=inc["env"], object_type="incident", object_id=iid, outcome="OK" if passed else "FAILED", detail={"checks": checks})
    if passed:
        res = transition(iid, "VERIFIED", actor, "All verification checks passed")
        _resolve_linked(inc, actor, others)
        return {**res, "verification": checks}
    return {**get(iid), "verification": checks}


def _resolve_linked(parent: Dict[str, Any], actor: str, others: List[Dict[str, Any]]) -> None:
    """Downstream incidents of the same business date whose product now evaluates healthy are resolved
    by the parent's recovery (recorded as such - not silently closed)."""
    ds = {d["product_id"] for d in downstream(parent["product_id"])}
    for o in others:
        if o["product_id"] in ds and o["business_dt"] == parent["business_dt"] and o["state"] not in ("VERIFIED", "CLOSED"):
            ev = engine.evaluate(wh.product(o["product_id"]), incidents=[x for x in others if x["incident_id"] != o["incident_id"]])
            if ev["status"] in ("COMPLETED", "RECOVERED"):
                now = _ts()
                store.exec_("UPDATE so_incidents SET state = 'VERIFIED', resolved_at = ?, updated_at = ? WHERE incident_id = ?", (now, now, o["incident_id"]))
                _event(o["incident_id"], actor, "STATE", o["state"], "VERIFIED", f"Resolved by the verified recovery of {parent['incident_id']} (status now {ev['status']})")
                store.audit("incident", "STATE_VERIFIED", actor=actor, env=o["env"], object_type="incident", object_id=o["incident_id"], detail={"linked_to": parent["incident_id"]})


def seed_demo(env: str = "DEV") -> None:
    """Demo history: yesterday's late Video Viewership load, resolved this morning (-> RECOVERED)."""
    if store.one("SELECT 1 AS x FROM so_incidents WHERE product_id = 'video-viewership'"):
        return
    now = wh.now().timestamp()
    iid = "INC-" + store.new_id("x")[2:]
    y = (wh.now() - dt.timedelta(days=1)).astimezone(wh.OPS_TZ).date().isoformat()
    store.exec_("INSERT INTO so_incidents (incident_id, product_id, env, kind, severity, title, state, owner, business_dt, impact, evidence, fingerprint, "
                "detected_at, acknowledged_at, resolved_at, closed_at, updated_at, is_demo) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
                (iid, "video-viewership", env, "LATE", "SEV3", "Video Viewership Daily: load missing past SLO", "CLOSED", "BI Video Team", y,
                 store.jdump(impact("video-viewership")), store.jdump({"status": "LATE", "reasons": ["Started 3h30 late: upstream content feed delayed"]}),
                 f"{env}|video-viewership|LATE|{y}", now - 30 * 3600, now - 29.5 * 3600, now - 5 * 3600, now - 4.8 * 3600, now - 4.8 * 3600))
    for k, frm, to, off, nt in (("DETECTED", None, "DETECTED", 30, "No run by 07:30 ET"), ("STATE", "DETECTED", "ACKNOWLEDGED", 29.5, "Ack by video on-call"),
                                ("STATE", "ACKNOWLEDGED", "INVESTIGATING", 29, "Upstream content feed delayed by vendor"),
                                ("STATE", "INVESTIGATING", "RECOVERING", 26, "Feed arrived; load running"),
                                ("STATE", "RECOVERING", "VERIFIED", 5, "Rows within band"), ("STATE", "VERIFIED", "CLOSED", 4.8, "Closed")):
        store.exec_("INSERT INTO so_incident_events (incident_id, at, actor, kind, from_state, to_state, note) VALUES (?,?,?,?,?,?,?)",
                    (iid, now - off * 3600, "video-bi-oncall", k, frm, to, nt))
