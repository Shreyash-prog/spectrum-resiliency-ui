"""Spectrum One: status semantics, guard, lifecycle + four-eyes, session/CSRF, isolation, reports.

Runs the real unified app (DEMO mode, synthetic warehouse, temp data dir) through TestClient.
"""
import datetime as dt
import json
import os
import time
from zoneinfo import ZoneInfo

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"

PW = "Spectrum!Demo2026"


@pytest.fixture(scope="module")
def app_ctx(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata"))
    from fastapi.testclient import TestClient
    from app.platform import store
    store._PATH = None
    from app.unified import app
    with TestClient(app) as c:
        yield app, c


def client(app, email):
    from fastapi.testclient import TestClient
    c = TestClient(app)
    h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
    r = c.post("/api/v1/auth/login", json={"email": email, "password": PW}, headers=h)
    assert r.status_code == 200, r.text
    h["X-CSRF-Token"] = c.cookies.get("so_csrf")
    return c, h


# ------------------------------------------------------------------ status semantics

def test_engine_distinguishes_operational_statuses(app_ctx):
    from app.resiliency import engine, warehouse as wh
    got = {p["id"]: engine.evaluate(p)["status"] for p in wh.products()}
    assert got["contact-dictionary"] in ("ZERO VOLUME", "RECOVERING", "RECOVERED", "COMPLETED")
    assert got["work-order-fact"] == "LATE"              # no run, past deadline + grace
    assert got["work-order-staging"] == "FAILED"
    assert got["billing-revenue"] == "IN PROGRESS"       # running inside its window
    assert got["mobile-activations"] == "NOT STARTED"    # window not open yet: NOT a failure
    assert got["network-usage"] == "SUPPRESSED"          # planned maintenance
    assert got["subscriber-monthly"] == "NO DATA"        # month-end calendar: not expected today
    assert got["labor-snapshot"] == "COMPLETED"


def test_expected_zero_day_is_no_data_not_zero_volume(app_ctx):
    from app.resiliency import warehouse as wh
    p = wh.product("contact-dictionary")
    sunday = dt.date(2026, 11, 8)
    assert sunday.weekday() == 6 and wh.expected_zero(p, sunday)
    assert not wh.expected_zero(p, sunday - dt.timedelta(days=3))


def test_month_end_calendar(app_ctx):
    from app.resiliency import warehouse as wh
    p = wh.product("subscriber-monthly")
    assert wh.is_scheduled(p, dt.date(2026, 11, 30)) and not wh.is_scheduled(p, dt.date(2026, 11, 29))


def test_deadline_is_dst_aware(app_ctx):
    """06:30 America/Chicago is 11:30 UTC in CDT (31 Oct 2026) and 12:30 UTC in CST (2 Nov 2026)."""
    from app.resiliency import engine, warehouse as wh
    p = wh.product("work-order-fact")
    before = engine.deadlines(p, dt.date(2026, 10, 31))["deadline"]
    after = engine.deadlines(p, dt.date(2026, 11, 2))["deadline"]
    assert (before.hour, after.hour) == (11, 12)
    assert engine.deadlines(p, dt.date(2026, 11, 2))["late_after"] - after == dt.timedelta(minutes=30)


def test_late_vs_not_started_depends_on_grace(app_ctx):
    from app.resiliency import engine, warehouse as wh
    p = wh.product("work-order-fact")
    d = wh.now().astimezone(ZoneInfo(p["schedule"]["tz"])).date()
    dl = engine.deadlines(p, d)
    try:
        wh.set_clock(dl["deadline"] + dt.timedelta(minutes=10))        # inside grace
        assert engine.evaluate(p)["status"] == "NOT STARTED"
        wh.set_clock(dl["late_after"] + dt.timedelta(minutes=1))       # grace over
        assert engine.evaluate(p)["status"] == "LATE"
    finally:
        wh.set_clock(None)


def test_export_completeness_reasons(app_ctx):
    from app.resiliency import engine, warehouse as wh
    e = engine.evaluate(wh.product("labor-extract-s3"))
    assert e["delivery"]["parts_arrived"] == 7 and e["delivery"]["done_file"] is False
    assert any("Done file" in r for r in e["reasons"])


# ------------------------------------------------------------------ SQL guard

@pytest.mark.parametrize("sql", [
    "DELETE FROM CHARTER.ACCOUNT", "UPDATE CHARTER.ACCOUNT SET X = 1", "DROP TABLE CHARTER.ACCOUNT",
    "SELECT * FROM CHARTER.ACCOUNT@PRODLINK", "SELECT * FROM SYS.USER$", "BEGIN NULL; END;",
    "SELECT 1 FROM DUAL; DELETE FROM CHARTER.ACCOUNT", "SELECT DBMS_RANDOM.VALUE FROM DUAL",
    "SELECT * FROM HR.EMPLOYEES", "SELECT * FROM CHARTER.ACCOUNT FOR UPDATE",
])
def test_guard_rejects_unsafe(app_ctx, sql):
    from app.resiliency import guarded_sql
    with pytest.raises(guarded_sql.QueryDenied):
        guarded_sql.authorize(sql, "DEV")


def test_guard_logs_and_caps(app_ctx):
    from app.platform import store
    from app.resiliency import guarded_sql
    r = guarded_sql.run("SELECT * FROM ETL_AUDIT.LOAD_RUN_AUDIT", env="PROD", actor="t@cox.com", purpose="cap test")
    assert r.row_count == 200 and r.truncated            # PROD row cap
    row = store.one("SELECT * FROM so_query_log WHERE query_id = ?", (r.query_id,))
    assert row["status"] == "OK" and row["actor"] == "t@cox.com"
    with pytest.raises(guarded_sql.QueryDenied):
        guarded_sql.run("DELETE FROM CHARTER.ACCOUNT", env="DEV", actor="t@cox.com")
    assert store.one("SELECT COUNT(*) AS n FROM so_query_log WHERE status = 'DENIED'")["n"] >= 1


def test_oracle_date_arithmetic_translates_for_demo(app_ctx):
    from app.resiliency import guarded_sql
    r = guarded_sql.run("SELECT COUNT(*) AS N FROM ETL_AUDIT.LOAD_RUN_AUDIT WHERE BUSINESS_DT >= TRUNC(SYSDATE) - 3", env="DEV", actor="t@cox.com")
    assert r.rows[0][0] > 0


# ------------------------------------------------------------------ session / CSRF / authz

def test_cookie_session_csrf_and_logout_revocation(app_ctx):
    app, _ = app_ctx
    c, h = client(app, "editor@cox.com")
    r = c.post("/api/v1/auth/login", json={"email": "editor@cox.com", "password": PW}, headers={"X-SO-Client": "web"})
    assert "token" not in r.json() and r.json()["session_cookie"] is True
    stale = h["X-CSRF-Token"]
    h["X-CSRF-Token"] = c.cookies.get("so_csrf")              # a new sign-in rotates the CSRF token
    assert c.post("/api/v1/so/incidents/scan", headers={**h, "X-CSRF-Token": stale}).status_code == 403
    no_csrf = {k: v for k, v in h.items() if k != "X-CSRF-Token"}
    assert c.post("/api/v1/so/incidents/scan", headers=no_csrf).status_code == 403
    assert c.post("/api/v1/so/incidents/scan", headers=h).status_code == 200
    stolen = c.cookies.get("so_session")
    c.post("/api/v1/auth/logout", headers=h)
    from fastapi.testclient import TestClient
    thief = TestClient(app)
    thief.cookies.set("so_session", stolen)
    assert thief.get("/api/v1/so/meta", headers={"X-EH-Env": "DEV"}).status_code == 401


def test_bearer_clients_still_work(app_ctx):
    app, c = app_ctx
    r = c.post("/api/v1/auth/login", json={"email": "viewer@cox.com", "password": PW})
    tok = r.json()["token"]                                   # non-web client: token returned as before
    assert c.get("/api/v1/so/meta", headers={"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"}).status_code == 200


def test_viewer_cannot_triage_or_propose(app_ctx):
    app, _ = app_ctx
    c, h = client(app, "viewer@cox.com")
    inc = c.get("/api/v1/so/incidents", headers=h).json()["items"][0]["incident_id"]
    assert c.post(f"/api/v1/so/incidents/{inc}/transition", json={"to": "ACKNOWLEDGED"}, headers=h).status_code == 403
    assert c.post(f"/api/v1/so/incidents/{inc}/propose", json={}, headers=h).status_code == 403
    assert c.get("/api/v1/so/command-center", headers=h).status_code == 200


def test_environment_isolation(app_ctx):
    app, _ = app_ctx
    c, h = client(app, "qa.editor@spectrum.com")              # DEV:EDITOR, QA:VIEWER, no PROD
    assert c.get("/api/v1/so/meta", headers={**h, "X-EH-Env": "PROD"}).status_code == 403
    assert c.get("/api/v1/so/meta", headers={**h, "X-EH-Env": "QA"}).json()["role"] == "VIEWER"


def test_security_headers_and_no_stack_traces(app_ctx):
    _, c = app_ctx
    r = c.get("/api/ready")
    assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["X-Frame-Options"] == "DENY" and r.headers.get("X-Request-ID")
    assert c.get("/api/v1/so/incidents/INC-NOPE", headers={"X-EH-Env": "DEV"}).status_code == 401


# ------------------------------------------------------------------ lifecycle

def test_full_lifecycle_four_eyes_recovery_verification(app_ctx):
    app, _ = app_ctx
    ed, he = client(app, "editor@cox.com")
    ad, ha = client(app, "admin@cox.com")
    items = ed.get("/api/v1/so/incidents", headers=he).json()["items"]
    iid = next(i["incident_id"] for i in items if i["product_id"] == "contact-dictionary")
    assert ed.post(f"/api/v1/so/incidents/{iid}/transition", json={"to": "VERIFIED"}, headers=he).status_code == 409   # no skipping
    for to in ("ACKNOWLEDGED", "INVESTIGATING"):
        assert ed.post(f"/api/v1/so/incidents/{iid}/transition", json={"to": to}, headers=he).status_code == 200
    j = ed.post(f"/api/v1/so/incidents/{iid}/propose", json={}, headers=he).json()
    assert j["state"] == "APPROVAL"
    act = next(a for a in j["actions"] if a["status"] == "PENDING_APPROVAL")
    assert act["dry_run"]["checks"][0]["value"] == 0           # idempotency check: nothing loaded yet
    assert ed.post(f"/api/v1/so/incidents/{iid}/execute", headers=he).status_code == 409
    # admin proposes on another incident and may not approve their own action
    other = next(i["incident_id"] for i in items if i["product_id"] == "labor-extract-s3")
    for to in ("ACKNOWLEDGED", "INVESTIGATING"):
        ad.post(f"/api/v1/so/incidents/{other}/transition", json={"to": to}, headers=ha)
    oj = ad.post(f"/api/v1/so/incidents/{other}/propose", json={}, headers=ha).json()
    own = next(a for a in oj["actions"] if a["status"] == "PENDING_APPROVAL")
    r = ad.post(f"/api/v1/so/actions/{own['action_id']}/decide", json={"approve": True}, headers=ha)
    assert r.status_code == 409 and "Four-eyes" in r.json()["detail"]
    assert ad.post(f"/api/v1/so/actions/{act['action_id']}/decide", json={"approve": True}, headers=ha).status_code == 200
    assert ed.post(f"/api/v1/so/incidents/{iid}/execute", headers=he).json()["state"] == "RECOVERING"
    for _ in range(40):
        ev = ed.get(f"/api/v1/so/incidents/{iid}", headers=he).json()["events"]
        if any(e["kind"] == "RECOVERY_DONE" for e in ev):
            break
        time.sleep(0.5)
    v = ed.post(f"/api/v1/so/incidents/{iid}/verify", headers=he).json()
    assert v["state"] == "VERIFIED" and all(c["ok"] for c in v["verification"])
    assert ed.post(f"/api/v1/so/incidents/{iid}/transition", json={"to": "CLOSED"}, headers=he).json()["state"] == "CLOSED"
    cc = ed.get("/api/v1/so/command-center", headers=he).json()
    st = {p["product_id"]: p["status"] for p in cc["products"]}
    assert st["contact-dictionary"] == "RECOVERED" and st["partner-outbound"] in ("RECOVERED", "COMPLETED")
    audit = ad.get("/api/v1/so/audit", headers=ha).json()["items"]
    assert {"PROPOSED", "APPROVED", "STATE_RECOVERING", "VERIFY"} <= {a["action"] for a in audit}


# ------------------------------------------------------------------ copilot

def _ask(c, h, q, cid=None, ctx=None):
    evs = []
    with c.stream("POST", "/api/v1/copilot/ask", json={"question": q, "conversation_id": cid, "context": ctx or {}}, headers=h) as r:
        assert r.status_code == 200
        for line in r.iter_lines():
            if line.startswith("data: "):
                evs.append(json.loads(line[6:]))
    return evs


def test_copilot_answer_is_cited_and_isolated(app_ctx):
    app, _ = app_ctx
    a, ha = client(app, "editor@cox.com")
    evs = _ask(a, ha, "Why is Work Order Fact late?")
    ans = next(e for e in evs if e["type"] == "answer")["answer"]
    assert ans["causes"] and ans["provenance"] and all(p["query_id"].startswith("Q-") for p in ans["provenance"])
    assert any("ORA-01652" in f["text"] or "TEMP" in c["text"] for f in ans["facts"] for c in ans["causes"])
    cid = next(e for e in evs if e["type"] == "conversation")["conversation_id"]
    b, hb = client(app, "viewer@cox.com")
    assert b.get(f"/api/v1/copilot/conversations/{cid}", headers=hb).status_code == 404
    assert b.get(f"/api/v1/copilot/conversations/{cid}/run/stream", headers=hb).status_code == 404
    assert cid not in [x["conversation_id"] for x in b.get("/api/v1/copilot/conversations", headers=hb).json()["items"]]


def test_copilot_refuses_dml_and_env_without_role(app_ctx):
    app, _ = app_ctx
    c, h = client(app, "qa.editor@spectrum.com")
    evs = _ask(c, h, "DELETE FROM CHARTER.ACCOUNT")       # not a SELECT -> routed to investigate, never executed
    assert not any(e.get("name") == "run_sql" and e.get("ok") for e in evs)
    evs = _ask(c, h, "SELECT * FROM CHARTER.ACCOUNT@PRODLINK")
    assert any(e["type"] == "tool_result" and e["name"] == "run_sql" and not e["ok"] for e in evs)
    first = _ask(c, h, "Why did contact dictionary load zero rows?")
    cid = next(e for e in first if e["type"] == "conversation")["conversation_id"]
    evs = _ask(c, h, "same for PROD", cid)
    assert "do not hold a role in **PROD**" in "".join(e.get("delta", "") for e in evs)


def test_copilot_followups_use_context(app_ctx):
    app, _ = app_ctx
    c, h = client(app, "editor@cox.com")
    first = _ask(c, h, "Why is the Labor Extract to S3 delivery incomplete?")
    cid = next(e for e in first if e["type"] == "conversation")["conversation_id"]
    off = "".join(e.get("delta", "") for e in _ask(c, h, "show source SQL", cid, {"memory": "off"}))           # Memory off: nothing carried over (the default is Learn since 1.31.19)
    assert "Memory is off" in off
    sql = "".join(e.get("delta", "") for e in _ask(c, h, "show source SQL", cid, {"memory": "use"}))
    assert "ETL_AUDIT.S3_DELIVERY" in sql
    an = _ask(c, h, "explain anomalies in labor snapshot")
    assert any(e["type"] == "tool_result" and e["name"] == "detect_anomalies" and e["ok"] for e in an)


def test_reports_owner_only(app_ctx):
    app, _ = app_ctx
    a, ha = client(app, "editor@cox.com")
    r = a.post("/api/v1/so/reports?fmt=pdf", headers=ha).json()
    pdf = a.get(r["url"], headers=ha)
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    b, hb = client(app, "admin@cox.com")
    assert b.get(r["url"], headers=hb).status_code == 404
    x = a.post("/api/v1/so/reports?fmt=xlsx", headers=ha).json()
    assert a.get(x["url"], headers=ha).content[:2] == b"PK"


def test_lineage_and_health(app_ctx):
    app, _ = app_ctx
    c, h = client(app, "viewer@cox.com")
    lg = c.get("/api/v1/so/lineage", headers=h).json()
    assert {"source": "contact-dictionary", "target": "partner-outbound"} in lg["edges"]
    hs = c.get("/api/v1/so/system/health", headers=h).json()
    assert hs["ok"], [x for x in hs["checks"] if not x["ok"]]


def _file(dest, key, part, kind="N", rows=1000, bucket=None):
    import datetime as _dt
    return {"PRODUCT_ID": "labor-extract-s3", "BUCKET": dest, "OBJECT_KEY": key, "BUSINESS_DT": None, "PART_NO": part, "IS_DONE_FILE": kind,
            "DELIVERED_DTTM_UTC": _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None), "ROW_CNT_EXCL_HEADER": rows, "BYTES": None}


def test_delivery_is_checked_per_destination_against_the_split_parts(app_ctx, monkeypatch):
    """Two destinations get the same parts and each its own done file. The Split rows say how many parts exist, so a part that reached
    only one destination, or a done file written for only one, shows as a gap instead of passing on the other destination's files."""
    from app.resiliency import engine, warehouse as wh
    p = dict(wh.product("labor-extract-s3"))
    p["export"] = {**p["export"], "destination_names": ["cx-prod", "ct-prod"], "expected_parts": 0, "done_file": True}
    split = [_file("~split", f"labor_{i}.txt", i) for i in (1, 2, 3)]

    def run(rows):
        def fake_q(sql, params=None):
            return rows if "S3_DELIVERY" in sql and "SUM(" not in sql else []
        monkeypatch.setattr(engine, "_q", fake_q)
        return engine.evaluate(p)

    ok = [_file(d, f"labor_{i}.txt.gz", i) for d in ("cx-prod", "ct-prod") for i in (1, 2, 3)] + [_file(d, "labor.txt.done", 0, "Y", 3000) for d in ("cx-prod", "ct-prod")]
    e = run(split + ok)
    dv = e["delivery"]
    assert dv["expected_parts"] == 3 and dv["parts_arrived"] == 3 and dv["done_file"] is True
    assert dv["rows_excl_header"] == 3000                              # not doubled by the second destination
    assert {x["name"]: x["complete"] for x in dv["destinations"]} == {"cx-prod": True, "ct-prod": True}
    # part 3 and the done file missing at ct-prod only
    gap = [r for r in split + ok if not (r["BUCKET"] == "ct-prod" and (r["PART_NO"] == 3 or r["IS_DONE_FILE"] == "Y"))]
    e = run(gap)
    assert e["delivery"]["parts_arrived"] == 2 and e["delivery"]["done_file"] is False
    assert any("ct-prod: 2 of 3 parts arrived: part 3" in r for r in e["reasons"]) and any("Done file not written for ct-prod" in r for r in e["reasons"])
    assert not any("cx-prod" in r and "parts arrived" in r for r in e["reasons"])
    # a destination that received nothing at all
    e = run(split + [r for r in ok if r["BUCKET"] == "cx-prod"])
    assert [x["complete"] for x in e["delivery"]["destinations"]] == [True, False]


def test_products_say_which_framework_runs_them(app_ctx):
    from app.resiliency import warehouse as wh
    fw = wh.frameworks([
        {"id": "ACC", "kind": "table", "target": "CHARTER.ACCOUNT", "upstream": []},
        {"id": "ACC-S3", "kind": "export", "upstream": ["CHARTER.ACCOUNT"]},
        {"id": "LONE_LOAD", "kind": "table", "target": "CHARTER.X", "upstream": []},
        {"id": "LONE_EXPORT", "kind": "export", "upstream": ["CHARTER.OTHER"]},
    ])
    assert fw["ACC"] == {"framework": "EH + Ora2S3", "partner": "ACC-S3"} and fw["ACC-S3"] == {"framework": "EH + Ora2S3", "partner": "ACC"}
    assert fw["LONE_LOAD"]["framework"] == "EH" and fw["LONE_EXPORT"]["framework"] == "Ora2S3" and fw["LONE_EXPORT"]["partner"] is None


def test_pipeline_overview_period_and_slo_view(app_ctx):
    """Pipeline Health: 24h by default (today only), longer periods add product-days; every feed is in exactly one SLO state and the waves cover the due feeds."""
    from app.resiliency import pipeline
    o = pipeline.overview("DEV")
    assert o["period"]["key"] == "24h" and o["period"]["days"] == 1 and o["focus_date"] == o["period"]["to"]
    k = o["kpis"]
    assert k["feeds"] == sum(w["total"] for w in o["waves"]) and k["breached"] == sum(w["breached"] for w in o["waves"])
    assert k["delivered"] + k["in_progress"] + k["not_started"] <= k["feeds"] + k["breached"]
    assert len(o["trend"]) >= 7 and o["heatmap"]["days"] == [t["date"] for t in o["trend"]]
    week = pipeline.overview("DEV", "7d")
    assert week["period"]["days"] == 7 and week["period_kpis"]["product_days"] > o["period_kpis"]["product_days"]
    custom = pipeline.overview("DEV", "custom", week["period"]["from"], week["period"]["from"])
    assert custom["period"]["days"] == 1 and custom["focus_date"] == week["period"]["from"]
    long_ago = pipeline.overview("DEV", "custom", "2001-01-01", "2001-01-31")           # clamped to the evidence window, never an error
    assert long_ago["period"]["days"] >= 1
    for a in o["alerts"]:
        assert a["kind"] in ("breached", "delayed") and a["reason"]
