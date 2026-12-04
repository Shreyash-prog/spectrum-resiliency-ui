"""Housekeeping keeps storage bounded: old rows and files go, recent ones and open incidents stay, the log rotates,
the database file shrinks, only administrators can see or trigger it, and only one process runs it at a time."""
import os
import time
from pathlib import Path

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"
os.environ["SO_HOUSEKEEPING"] = "0"          # no background thread during tests; we call run() directly
PW = "Spectrum!Demo2026"
DAY = 86400


@pytest.fixture(scope="module")
def app_ctx(tmp_path_factory):
    d = tmp_path_factory.mktemp("sodata-hk")
    os.environ["SO_DATA_DIR"] = str(d)
    os.environ["SO_LOGS_DIR"] = str(tmp_path_factory.mktemp("logs-hk"))
    from fastapi.testclient import TestClient
    from app.platform import store
    store._PATH = None
    from app.unified import app
    with TestClient(app) as c:
        yield app, c, d


def client(app, email):
    from fastapi.testclient import TestClient
    c = TestClient(app)
    h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
    assert c.post("/api/v1/auth/login", json={"email": email, "password": PW}, headers=h).status_code == 200
    h["X-CSRF-Token"] = c.cookies.get("so_csrf")
    return c, h


def seed(d: Path, now: float):
    from app.platform import store
    old, new = now - 1000 * DAY, now - 1 * DAY
    for t, tag in ((old, "old"), (new, "new")):
        store.exec_("INSERT INTO so_audit (at, actor, category, action) VALUES (?,?,?,?)", (t, f"hk-{tag}", "test", "SEED"))
        store.exec_("INSERT INTO so_query_log (query_id, at, actor, status) VALUES (?,?,?,?)", (f"Q-hk-{tag}", t, "hk", "OK"))
        store.exec_("INSERT INTO so_llm_usage (at, month, actor, engine, cost_usd) VALUES (?,?,?,?,?)", (t, "2000-01", f"hk-{tag}", "local", 0))
        cid = store.exec_("INSERT INTO so_conversations (owner, title, env, created_at, updated_at) VALUES (?,?,?,?,?)", ("hk@cox.com", f"hk-{tag}", "DEV", t, t))
        store.exec_("INSERT INTO so_messages (conversation_id, owner, role, content, created_at) VALUES (?,?,?,?,?)", (cid, "hk@cox.com", "user", "q", t))
    # a chat its owner deleted two days ago goes after 1 day
    gone = store.exec_("INSERT INTO so_conversations (owner, title, env, created_at, updated_at, deleted) VALUES (?,?,?,?,?,1)", ("hk@cox.com", "hk-deleted", "DEV", now - 2 * DAY, now - 2 * DAY))
    store.exec_("INSERT INTO so_messages (conversation_id, owner, role, content, created_at) VALUES (?,?,?,?,?)", (gone, "hk@cox.com", "user", "q", now - 2 * DAY))
    # incidents: old CLOSED (goes, with timeline and action), old but still OPEN (stays), recent CLOSED (stays)
    for iid, state, t in (("INC-hk-closed-old", "CLOSED", old), ("INC-hk-open-old", "DETECTED", old), ("INC-hk-closed-new", "CLOSED", new)):
        store.exec_("INSERT INTO so_incidents (incident_id, product_id, env, kind, severity, title, state, detected_at, closed_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (iid, "p", "DEV", "LATE", "SEV3", iid, state, t, t if state == "CLOSED" else None, t))
        store.exec_("INSERT INTO so_incident_events (incident_id, at, kind) VALUES (?,?,?)", (iid, t, "NOTE"))
        store.exec_("INSERT INTO so_actions (action_id, incident_id, kind, title, status) VALUES (?,?,?,?,?)", (f"A-{iid}", iid, "rerun", "x", "PROPOSED"))
    # reports: an old one with its file, a recent one, and a stray old file nobody references
    rdir = d / "reports" / "hk"
    rdir.mkdir(parents=True, exist_ok=True)
    for tag, t in (("old", old), ("new", new)):
        f = rdir / f"r-{tag}.pdf"
        f.write_bytes(b"%PDF-1.4 test")
        os.utime(f, (t, t))
        store.exec_("INSERT INTO so_reports (report_id, owner, title, kind, path, created_at) VALUES (?,?,?,?,?,?)", (f"RPT-hk-{tag}", "hk@cox.com", tag, "pdf", str(f), t))
    stray = rdir / "stray.xlsx"
    stray.write_bytes(b"x")
    os.utime(stray, (old, old))
    # run journals: one stale, one fresh
    j = d / "copilot" / "users" / "u99" / "runs"
    j.mkdir(parents=True, exist_ok=True)
    (j / "c1.jsonl").write_text("{}\n")
    os.utime(j / "c1.jsonl", (now - 3 * DAY, now - 3 * DAY))
    (j / "c2.jsonl").write_text("{}\n")


def test_old_data_goes_recent_and_open_stay(app_ctx):
    app, _, d = app_ctx
    from app.platform import housekeeping, store
    now = time.time()
    seed(d, now)
    res = housekeeping.run(now=now)
    r = res["removed"]
    assert r["audit"] >= 1 and r["query_log"] >= 1 and r["llm_usage"] >= 1
    assert store.one("SELECT COUNT(*) n FROM so_audit WHERE actor = 'hk-new'")["n"] == 1 and store.one("SELECT COUNT(*) n FROM so_audit WHERE actor = 'hk-old'")["n"] == 0
    assert store.one("SELECT COUNT(*) n FROM so_query_log WHERE query_id = 'Q-hk-new'")["n"] == 1
    titles = {x["title"] for x in store.rows("SELECT title FROM so_conversations WHERE owner = 'hk@cox.com'")}
    assert titles == {"hk-new"} and r["conversations"] >= 2 and r["messages"] >= 2
    left = {x["incident_id"] for x in store.rows("SELECT incident_id FROM so_incidents WHERE incident_id LIKE 'INC-hk-%'")}
    assert left == {"INC-hk-open-old", "INC-hk-closed-new"}                      # open incidents are never removed
    assert store.one("SELECT COUNT(*) n FROM so_incident_events WHERE incident_id = 'INC-hk-closed-old'")["n"] == 0
    assert store.one("SELECT COUNT(*) n FROM so_actions WHERE incident_id = 'INC-hk-closed-old'")["n"] == 0
    assert not (d / "reports" / "hk" / "r-old.pdf").exists() and (d / "reports" / "hk" / "r-new.pdf").exists() and not (d / "reports" / "hk" / "stray.xlsx").exists()
    assert store.one("SELECT COUNT(*) n FROM so_reports WHERE report_id = 'RPT-hk-new'")["n"] == 1
    assert not (d / "copilot" / "users" / "u99" / "runs" / "c1.jsonl").exists() and (d / "copilot" / "users" / "u99" / "runs" / "c2.jsonl").exists()
    assert (d / "housekeeping.json").exists()
    assert any(a["action"] == "HOUSEKEEPING" for a in store.rows("SELECT action FROM so_audit WHERE category = 'system'"))


def test_server_log_rotates_and_keeps_n_copies(app_ctx, monkeypatch):
    from app.platform import housekeeping
    logs = Path(os.environ["SO_LOGS_DIR"])
    monkeypatch.setenv("SO_LOG_MAX_MB", "0.01")      # 10 KB for the test
    monkeypatch.setenv("SO_LOG_KEEP", "2")
    for i in range(4):
        (logs / "so.out").write_bytes(b"x" * 20_000 + str(i).encode())
        assert housekeeping.run()["log_rotated"]
        assert (logs / "so.out").stat().st_size == 0
    assert (logs / "so.out.1").exists() and (logs / "so.out.2").exists() and not (logs / "so.out.3").exists()
    assert (logs / "so.out.1").read_bytes().endswith(b"3")                       # newest copy is .1


def test_database_file_shrinks_after_a_big_purge(app_ctx):
    from app.platform import housekeeping, store
    old = time.time() - 1000 * DAY
    with store.conn() as c:
        c.executemany("INSERT INTO so_audit (at, actor, category, action, detail) VALUES (?,?,?,?,?)",
                      [(old, "bulk", "test", "BULK", "x" * 400) for _ in range(60_000)])
    big = housekeeping.sizes()["database_bytes"]
    t0 = time.time()
    res = housekeeping.run()
    assert res["removed"]["audit"] >= 60_000 and res["db_compacted"]
    assert housekeeping.sizes()["database_bytes"] < big / 3
    assert time.time() - t0 < 30


def test_only_admins_and_one_process_at_a_time(app_ctx):
    app, _, d = app_ctx
    v, hv = client(app, "viewer@cox.com")
    assert v.get("/api/v1/so/housekeeping", headers=hv).status_code == 403
    assert v.post("/api/v1/so/housekeeping/run", headers=hv).status_code == 403
    a, ha = client(app, "admin@cox.com")
    st = a.get("/api/v1/so/housekeeping", headers=ha).json()
    assert st["settings"]["audit_days"] == 365 and "database_bytes" in st["sizes"] and st["last_run"]
    assert "removed" in a.post("/api/v1/so/housekeeping/run", headers=ha).json()
    import fcntl
    from app.platform import housekeeping
    with open(d / ".housekeeping.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert housekeeping.run().get("skipped")
