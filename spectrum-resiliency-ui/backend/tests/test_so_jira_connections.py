"""Insight Agent: per-user Jira token (encrypted, write-only, read-only Jira) and per-user connection switch
(only admin-onboarded connections, every query still read-only through the guard)."""
import json
import os

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"

PW = "Spectrum!Demo2026"
TOKEN = "ATATT3xFfGF0-demo-personal-token-7Q2k"


@pytest.fixture(scope="module")
def app_ctx(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-jira"))
    from fastapi.testclient import TestClient
    from app.platform import secrets, store
    store._PATH = None
    secrets.reset_cache()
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


def _ask(c, h, q, ctx=None):
    evs = []
    with c.stream("POST", "/api/v1/copilot/ask", json={"question": q, "context": ctx or {}}, headers=h) as r:
        if r.status_code != 200:
            return r.status_code, []
        for line in r.iter_lines():
            if line.startswith("data: "):
                evs.append(json.loads(line[6:]))
    return 200, evs


def _answer(evs):
    return next(e for e in evs if e["type"] == "answer")["answer"]


# ------------------------------------------------------------------ Jira token

def test_jira_token_is_encrypted_write_only_and_per_user(app_ctx):
    app, _ = app_ctx
    from app.platform import store
    a, ha = client(app, "editor@cox.com")
    assert a.get("/api/v1/jira/status", headers=ha).json()["connected"] is False
    r = a.put("/api/v1/jira/token", json={"token": TOKEN}, headers=ha)
    assert r.status_code == 200, r.text
    body = r.text
    assert TOKEN not in body and r.json()["connected"] and r.json()["hint"] == "…" + TOKEN[-4:] and r.json()["read_only"]
    assert TOKEN not in a.get("/api/v1/jira/status", headers=ha).text
    raw = store.one("SELECT secret_enc FROM so_user_secrets WHERE owner = ?", ("editor@cox.com",))["secret_enc"]
    assert TOKEN.encode() not in bytes(raw)
    for row in store.rows("SELECT * FROM so_audit"):                     # never in the audit trail either
        assert TOKEN not in json.dumps(dict(row), default=str)
    b, hb = client(app, "viewer@cox.com")                              # another user does not inherit it
    assert b.get("/api/v1/jira/status", headers=hb).json()["connected"] is False
    code, evs = _ask(b, hb, "Which Jira tickets are open?")
    assert code == 200 and not any(e["type"] == "tool_result" and e.get("ok") for e in evs)
    assert "isn't connected" in "".join(e.get("delta", "") for e in evs)


def test_jira_rejects_short_token_and_requires_csrf(app_ctx):
    app, _ = app_ctx
    c, h = client(app, "admin@cox.com")
    assert c.put("/api/v1/jira/token", json={"token": "short"}, headers=h).status_code in (400, 422)
    no_csrf = {k: v for k, v in h.items() if k != "X-CSRF-Token"}
    assert c.put("/api/v1/jira/token", json={"token": TOKEN}, headers=no_csrf).status_code in (401, 403)


def test_jira_client_is_get_only_with_allowlist():
    from app.jira.client import JiraDenied, _allowed, ReadOnlyJira, JiraError
    _allowed("GET", "/rest/api/2/search")
    _allowed("GET", "/rest/api/2/issue/DATA-412")
    for m, p in [("POST", "/rest/api/2/issue"), ("PUT", "/rest/api/2/issue/DATA-412"), ("DELETE", "/rest/api/2/issue/DATA-412"),
                 ("POST", "/rest/api/2/issue/DATA-412/transitions"), ("GET", "/rest/api/2/issue/DATA-412/transitions"),
                 ("GET", "/rest/api/2/user/search"), ("GET", "/rest/api/2/../admin")]:
        with pytest.raises(JiraDenied):
            _allowed(m, p)
    with pytest.raises(JiraError):
        ReadOnlyJira("http://jira.example.com", TOKEN, auth="server")          # https only
    with pytest.raises(JiraError):
        ReadOnlyJira("https://u:p@jira.example.com", TOKEN, auth="server")     # no credentials in URL
    assert not hasattr(ReadOnlyJira, "post") and not hasattr(ReadOnlyJira, "transition")


def test_agent_answers_from_jira_with_citations(app_ctx):
    app, _ = app_ctx
    from app.platform import store
    a, ha = client(app, "editor@cox.com")
    a.put("/api/v1/jira/token", json={"token": TOKEN}, headers=ha)
    code, evs = _ask(a, ha, "Which Jira tickets mention contact dictionary?")
    ans = _answer(evs)
    assert any(e["type"] == "tool_result" and e["name"] == "jira_search" and e["ok"] for e in evs)
    jids = [p["query_id"] for p in ans["provenance"]]
    assert jids and all(j.startswith("J-") for j in jids)
    assert any("DATA-412" in f["text"] for f in ans["facts"]) and "DEMO" in ans["data_source"]
    row = store.one("SELECT * FROM so_query_log WHERE query_id = ?", (jids[0],))
    assert row["source"] == "jira" and row["actor"] == "editor@cox.com" and row["status"] == "OK"
    code, evs = _ask(a, ha, "Summarise DATA-409")
    ans = _answer(evs)
    assert any(e.get("name") == "jira_issue" and e.get("ok") for e in evs)
    assert any("Blocked" in f["text"] for f in ans["facts"])
    code, evs = _ask(a, ha, "Which jira tickets are open?")
    keys = {r[0] for t in _answer(evs)["tables"] for r in t["rows"]}
    assert "DATA-412" in keys and "DATA-380" not in keys                 # Done excluded
    assert a.delete("/api/v1/jira/token", headers=ha).json()["connected"] is False


# ------------------------------------------------------------------ connection switch

def test_connections_list_is_admin_onboarded_and_read_only(app_ctx):
    app, _ = app_ctx
    c, h = client(app, "viewer@cox.com")
    d = c.get("/api/v1/so/connections", headers=h).json()
    names = [i["name"] for i in d["items"]]
    assert d["read_only"] is True and d["env"] == "DEV" and "CHARTER_DEDW" in names
    assert sum(1 for i in d["items"] if i["default"]) == 1
    assert all("password" not in json.dumps(i).lower() and "dsn" not in i for i in d["items"])


def test_unknown_connection_is_refused_everywhere(app_ctx):
    app, _ = app_ctx
    c, h = client(app, "editor@cox.com")
    r = c.post("/api/v1/so/sql", json={"sql": "SELECT 1 FROM DUAL", "connection": "ROGUE_DB"}, headers=h)
    assert r.status_code in (400, 403) and "not onboarded" in r.text
    code, _ = _ask(c, h, "Give me today's health summary", {"connection": "ROGUE_DB"})
    assert code == 400


@pytest.mark.parametrize("sql", ["DELETE FROM CHARTER_HR.EMPLOYEE", "UPDATE CHARTER_HR.EMPLOYEE SET X = 1", "DROP TABLE CHARTER_HR.EMPLOYEE",
                                 "INSERT INTO CHARTER_HR.EMPLOYEE VALUES (1)", "MERGE INTO CHARTER_HR.EMPLOYEE t USING DUAL ON (1=1) WHEN MATCHED THEN UPDATE SET X=1",
                                 "SELECT * FROM CHARTER_HR.EMPLOYEE FOR UPDATE", "BEGIN NULL; END;", "TRUNCATE TABLE CHARTER_HR.EMPLOYEE"])
def test_selected_connection_is_still_read_only(app_ctx, sql):
    from app.resiliency import guarded_sql
    with pytest.raises(guarded_sql.QueryDenied):
        guarded_sql.run(sql, env="DEV", actor="t@cox.com", connection="CHARTER_HR_DODS")


def test_selected_connection_narrows_schemas_and_is_logged(app_ctx):
    app, _ = app_ctx
    from app.platform import store
    from app.resiliency import guarded_sql
    with pytest.raises(guarded_sql.QueryDenied):          # CHARTER is not a schema of the HR connection
        guarded_sql.authorize("SELECT * FROM CHARTER.ACCOUNT", "DEV", "CHARTER_HR_DODS")
    c, h = client(app, "editor@cox.com")
    r = c.post("/api/v1/so/sql", json={"sql": "DELETE FROM CHARTER_HR.EMPLOYEE", "connection": "CHARTER_HR_DODS"}, headers=h)
    assert r.status_code in (400, 403)
    row = store.one("SELECT * FROM so_query_log WHERE actor = 'editor@cox.com' ORDER BY at DESC LIMIT 1")
    assert row["status"] == "DENIED" and row["connection"] == "CHARTER_HR_DODS"
    code, evs = _ask(c, h, "SELECT * FROM CHARTER.ACCOUNT", {"connection": "CHARTER_HR_DODS"})
    assert code == 200 and any(e["type"] == "tool_result" and e["name"] == "run_sql" and not e["ok"] and "not allowed" in e.get("error", "") for e in evs)
    assert _answer(evs)["connection"] == "CHARTER_HR_DODS"
    row = store.one("SELECT * FROM so_query_log WHERE actor = 'editor@cox.com' ORDER BY at DESC LIMIT 1")
    assert row["status"] == "DENIED" and row["connection"] == "CHARTER_HR_DODS"
