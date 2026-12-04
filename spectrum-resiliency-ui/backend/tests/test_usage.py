"""Usage analytics + unified audit trail (usage-analytics-v1).

Pure-function tests for session derivation / presence, plus API tests on the
real app in demo mode (in-memory activity seeded with ~60 days of usage).
"""
import os
import time

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

from fastapi.testclient import TestClient  # noqa: E402

PW = "Spectrum!Demo2026"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as c:
        yield c


def token(c, email="admin@cox.com"):
    r = c.post("/api/v1/auth/login", json={"email": email, "password": PW})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def H(tok, env="DEV"):
    return {"Authorization": f"Bearer {tok}", "X-EH-Env": env}


# ----------------------------------------------------------------- pure logic

def _b(user, minute, feat="Config editor", env="DEV", sid="s1", req=1, w=0, f=0):
    return (user, minute, feat, env, sid, req, w, f, 50)


def test_sessions_split_on_30_minute_gap():
    from app.services.usage_analytics import derive_sessions
    t0 = 1_700_000_040 // 60 * 60
    bs = [_b("a", t0), _b("a", t0 + 60 * 10, w=1), _b("a", t0 + 60 * 40),     # 30 min gap: same session
          _b("a", t0 + 60 * 71, feat="SQL studio", env="QA", sid="s2"),        # 31 min gap: new session
          _b("a", t0 + 60 * 72, env="QA", f=1)]
    s = derive_sessions(bs)
    assert len(s) == 2
    assert s[0]["minutes"] == 41 and s[0]["requests"] == 3 and s[0]["writes"] == 1
    assert s[0]["active_minutes"] == 3
    assert s[1]["minutes"] == 2 and s[1]["failures"] == 1
    assert s[1]["features"][0] == "SQL studio" and s[1]["envs"] == ["QA"]


def test_single_request_counts_as_one_minute_and_order_does_not_matter():
    from app.services.usage_analytics import derive_sessions
    t0 = 1_700_000_000 // 60 * 60
    assert derive_sessions([_b("a", t0)])[0]["minutes"] == 1
    shuffled = [_b("a", t0 + 120), _b("a", t0), _b("a", t0 + 60)]
    s = derive_sessions(shuffled)
    assert len(s) == 1 and s[0]["minutes"] == 3


def test_presence_windows():
    from app.services.usage_analytics import presence
    now = 1_760_000_000.0                      # a fixed instant
    assert presence(None, now) == "never"
    assert presence(now - 60, now) == "now"
    assert presence(now - 299, now) == "now"
    assert presence(now - 301, now, tz=0) in ("today", "week")
    assert presence(now - 3 * 86400, now) == "week"
    assert presence(now - 10 * 86400, now) == "idle"
    # "today" follows the viewer's midnight, not UTC's
    from app.services.usage_analytics import _local_midnight
    mid = _local_midnight(now, tz=-300)
    assert presence(mid + 10, now + 0, tz=-300) in ("today", "now")
    assert presence(mid - 10, now, tz=-300) == "week"


def test_feature_and_write_classification():
    from app.services.activity_log import feature_for, is_failure, is_write
    assert feature_for("/studio/configs/bulk", "/studio/multi-create") == "Multi-create"
    assert feature_for("/studio/configs/bulk", "/configs/eh/edit") == "Config editor"
    assert feature_for("/studio/configs/patch") == "Bulk update"
    assert feature_for("/dq-trending/series") == "DQ trending"
    assert feature_for("/admin/users") == "Admin"
    assert is_write("POST", "/studio/configs/bulk") and is_write("PATCH", "/admin/users/{email}/role")
    assert not is_write("POST", "/studio/lint") and not is_write("POST", "/studio/configs/fetch")
    assert not is_write("GET", "/studio/configs")
    assert is_failure(500) and is_failure(403) and not is_failure(401) and not is_failure(200)


# ----------------------------------------------------------------- API

def test_usage_endpoints_are_admin_only(client):
    ed = token(client, "editor@cox.com")
    for path in ("/usage/overview", "/usage/active", "/usage/users", "/usage/users/admin@cox.com",
                 "/usage/audit", "/usage/audit.csv"):
        assert client.get("/api/v1" + path, headers=H(ed)).status_code == 403, path
        assert client.get("/api/v1" + path).status_code == 401, path


def test_overview_shape_and_seeded_story(client):
    admin = token(client)
    o = client.get("/api/v1/usage/overview?days=30", headers=H(admin)).json()
    k = o["kpis"]
    assert "admin@cox.com" in k["active_now"]["users"]
    assert k["active_today"]["value"] >= k["active_now"]["value"]
    assert k["weekly_active"]["value"] >= 3
    assert k["active_hours"]["value"] > 0 and k["active_hours"]["prev"] > 0
    assert 0 <= k["failure_rate"]["value"] < 100
    assert len(o["heatmap"]["matrix"]) == 7 and all(len(r) == 24 for r in o["heatmap"]["matrix"])
    assert len(o["daily"]) == 31
    assert {f["feature"] for f in o["features"]} >= {"Config editor", "Multi-create", "DQ trending"}
    assert {e["env"] for e in o["envs"]} >= {"DEV", "QA"}
    assert o["insights"] and all({"severity", "title", "body"} <= set(i) for i in o["insights"])


def test_auth_me_refresh_does_not_count_as_activity(client):
    from app.services.activity_log import STORE
    STORE.last_seen()                                            # warm
    vt = token(client, "viewer@cox.com")
    admin = token(client)
    for _ in range(5):
        assert client.get("/api/v1/auth/me", headers=H(vt)).status_code == 200
    act = client.get("/api/v1/usage/active", headers=H(admin)).json()
    assert "viewer@cox.com" not in {r["email"] for r in act["now"]}
    assert client.get("/health").status_code == 200
    # a real request does make them active
    assert client.get("/api/v1/studio/configs?lint=false", headers=H(vt)).status_code == 200
    act = client.get("/api/v1/usage/active", headers=H(admin)).json()
    row = next(r for r in act["now"] if r["email"] == "viewer@cox.com")
    assert row["env"] == "DEV" and row["feature"] == "Config list"
    last = STORE.last_seen()["viewer@cox.com"]
    assert last["route"] == "/studio/configs" and last["status"] == 200 and last["sid"]


def test_people_and_person_detail(client):
    admin = token(client)
    p = client.get("/api/v1/usage/users", headers=H(admin)).json()
    by = {u["email"]: u for u in p["users"]}
    assert by["admin@cox.com"]["presence"] == "now"
    assert by["pending.user@cox.com"]["presence"] == "never"
    assert by["disabled.user@cox.com"]["active_minutes_7d"] == 0
    assert by["editor@cox.com"]["sessions_30d"] > 5 and by["editor@cox.com"]["top_feature"]
    d = client.get("/api/v1/usage/users/editor@cox.com?days=30", headers=H(admin)).json()
    assert d["sessions"] and d["timeline"] and d["features"]
    s = d["sessions"][0]
    assert {"start", "end", "minutes", "requests", "writes", "failures", "features", "ip", "browser"} <= set(s)
    assert d["sessions"][0]["start"] >= d["sessions"][-1]["start"]          # newest first
    assert client.get("/api/v1/usage/users/nobody@nowhere.com", headers=H(admin)).status_code == 404


def test_audit_filters_pagination_and_csv(client):
    admin = token(client)
    base = client.get("/api/v1/usage/audit", headers=H(admin)).json()
    assert base["page_size"] == 10 and len(base["items"]) == 10 and base["total"] > 50
    cats = {f["value"] for f in base["facets"]["categories"]}
    assert {"Config change", "Bulk operation", "Sign-in", "Failed sign-in", "User admin"} <= cats

    r = client.get("/api/v1/usage/audit?category=Failed sign-in", headers=H(admin)).json()
    assert r["total"] >= 1 and all(e["category"] == "Failed sign-in" and e["outcome"] == "failure" for e in r["items"])

    r = client.get("/api/v1/usage/audit?user=editor@cox.com,qa.editor@spectrum.com&env=DEV&page_size=50",
                   headers=H(admin)).json()
    assert r["items"] and all(e["user"] in ("editor@cox.com", "qa.editor@spectrum.com") and e["env"] == "DEV"
                              for e in r["items"])

    r = client.get("/api/v1/usage/audit?action=STUDIO_PATCH&action=STUDIO_UPDATE", headers=H(admin)).json()
    assert r["items"] and all(e["action"] in ("STUDIO_PATCH", "STUDIO_UPDATE") for e in r["items"])
    with_diff = [e for e in r["items"] if e["has_diff"]]
    assert with_diff and "before" in with_diff[0] and "after" in with_diff[0]

    target = r["items"][0]["target"]["mapping_nm"]
    r2 = client.get("/api/v1/usage/audit", params={"q": target.lower()}, headers=H(admin)).json()
    assert r2["total"] >= 1 and all(target.lower() in (e["target_text"] + e["details"] + e["label"] + e["user"]).lower()
                                    for e in r2["items"])

    r = client.get("/api/v1/usage/audit?outcome=failure&page_size=200", headers=H(admin)).json()
    assert all(e["outcome"] == "failure" for e in r["items"])

    p2 = client.get("/api/v1/usage/audit?page=2", headers=H(admin)).json()
    assert p2["page"] == 2 and {e["id"] for e in p2["items"]}.isdisjoint({e["id"] for e in base["items"]})

    today = time.strftime("%Y-%m-%d", time.gmtime())
    old = client.get("/api/v1/usage/audit?end=2000-01-01", headers=H(admin)).json()
    assert old["total"] == 0
    recent = client.get(f"/api/v1/usage/audit?start={today}&end={today}", headers=H(admin)).json()
    assert recent["total"] <= base["total"]

    csv = client.get("/api/v1/usage/audit.csv?category=User admin", headers=H(admin))
    assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv")
    lines = csv.text.strip().splitlines()
    assert lines[0].startswith("ts,user,category,action") and len(lines) >= 2
    assert all(",User admin," in ln for ln in lines[1:])


def test_failed_write_shows_up_in_audit_trail(client):
    from app.services import usage_analytics
    vt = token(client, "viewer@cox.com")
    admin = token(client)
    r = client.post("/api/v1/studio/configs/patch", json={"keys": [], "ops": []}, headers=H(vt))
    assert r.status_code in (403, 422)
    usage_analytics.invalidate_cache()
    a = client.get("/api/v1/usage/audit?category=Failed request&user=viewer@cox.com", headers=H(admin)).json()
    assert a["total"] >= 1 and "/studio/configs/patch" in a["items"][0]["details"]


def test_file_store_appends_and_reads_incrementally(tmp_path, monkeypatch):
    from app.services.activity_log import ActivityStore
    monkeypatch.setenv("COX_EH_STATE_DIR", str(tmp_path))
    st = ActivityStore()
    now = time.time()
    for i in range(3):
        st.append({"ts": now - 600 + i * 60, "user": "x@cox.com", "method": "GET", "route": "/studio/configs",
                   "page": "/configs/eh", "env": "DEV", "status": 200, "ms": 10, "sid": "j1", "ip": "", "ua": ""})
    files = list((tmp_path / "activity").glob("activity-*.jsonl"))
    assert files and sum(len(f.read_text().splitlines()) for f in files) == 3
    assert sum(b[5] for b in st.buckets()) == 3
    st._last_refresh = 0
    st.append({"ts": now, "user": "x@cox.com", "method": "POST", "route": "/studio/configs/bulk",
               "page": "/studio/multi-create", "env": "QA", "status": 500, "ms": 10, "sid": "j1", "ip": "", "ua": ""})
    st._last_refresh = 0
    bs = st.buckets()
    assert sum(b[5] for b in bs) == 4 and sum(b[7] for b in bs) == 1
    assert st.failed_writes()[0]["feature"] == "Multi-create"
    assert [r["route"] for r in st.raw_for_user("x@cox.com", now - 3600)][0] == "/studio/configs/bulk"
