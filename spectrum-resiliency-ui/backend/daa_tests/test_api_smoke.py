"""API smoke test with the database and Claude Code stubbed out."""
import json

import pytest
from fastapi.testclient import TestClient

from daa import auth, claude_runner, db, main, vault
from conftest import make_config


@pytest.fixture
def client(tmp_path, monkeypatch):
    make_config(tmp_path)
    monkeypatch.setattr(db, "init_app_pool", lambda cfg=None: None)
    monkeypatch.setattr(db, "close_pools", lambda: None)
    monkeypatch.setattr(main, "_sync_targets", lambda cfg: None)
    monkeypatch.setattr(main, "_setup_logging", lambda d: None)
    monkeypatch.setattr(main.catalog, "get", lambda t, wait=False: None)
    monkeypatch.setattr(claude_runner, "claude_binary", lambda: "/usr/bin/claude")

    def fake_login(email, password, ip):
        if email == "a@cox.com" and password == "correct horse battery":
            return "tok123"
        raise auth.AuthError(auth.GENERIC_LOGIN_ERROR)

    monkeypatch.setattr(auth, "login", fake_login)
    monkeypatch.setattr(auth, "user_from_token", lambda t: auth.User(1, "a@cox.com", "A", True, False) if t == "tok123" else None)
    monkeypatch.setattr(auth, "logout", lambda t: None)

    state = {"token": None}
    monkeypatch.setattr(vault, "status", lambda uid: vault.TokenStatus(state["token"] is not None, None, None, None, 365, False))
    monkeypatch.setattr(vault, "store_token", lambda uid, tok: state.__setitem__("token", tok))
    monkeypatch.setattr(vault, "delete_token", lambda uid: state.__setitem__("token", None))
    monkeypatch.setattr(vault, "mark_token_ok", lambda uid: None)
    monkeypatch.setattr(claude_runner, "validate_token_live",
                        lambda uid, tok: {"ok": tok.endswith("good"), "detail": "ok" if tok.endswith("good") else "Login expired"})

    class FakeCtx:
        def __enter__(self): return object()
        def __exit__(self, *a): return False
    monkeypatch.setattr(db, "app_conn", lambda: FakeCtx())
    monkeypatch.setattr(db, "fetch_all", lambda c, s, p=None: [])
    monkeypatch.setattr(db, "fetch_one", lambda c, s, p=None: {"conversation_id": 7, "user_id": 1, "env_code": "UAT",
                                                                 "db_code": "EDW", "title": None, "claude_session_id": None})
    monkeypatch.setattr(db, "execute", lambda c, s, p=None: 1)
    monkeypatch.setattr(db, "insert_returning_id", lambda c, s, p, col: 7)

    def fake_run(user_id, cid, target, q, sess, **kw):
        assert target.code == kw.get('expect', 'UAT/EDW')
        yield {"type": "status", "text": "Thinking"}
        yield {"type": "text", "delta": "There are "}
        yield {"type": "text", "delta": "12 tables."}
        yield {"type": "done", "message_id": 99, "usage": {}, "cost_usd": 0.01, "tool_calls": 1, "elapsed_sec": 1.0}
    monkeypatch.setattr(claude_runner, "run_question", fake_run)

    with TestClient(main.app) as c:
        yield c


def login(client):
    r = client.post("/api/auth/login", json={"email": "a@cox.com", "password": "correct horse battery"})
    assert r.status_code == 200
    return r


def test_unauthenticated(client):
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/targets").status_code == 401


def test_login_bad(client):
    r = client.post("/api/auth/login", json={"email": "a@cox.com", "password": "nope"})
    assert r.status_code == 400 and r.json()["detail"] == auth.GENERIC_LOGIN_ERROR


def test_targets_grouped_by_env(client):
    login(client)
    t = client.get("/api/targets").json()
    assert [x["env"] for x in t] == ["DEV", "UAT"]
    assert [d["db"] for d in t[1]["databases"]] == ["EDW", "ODS"]
    assert not any(x["env"] == "PROD" for x in t)                 # disabled target hidden


def test_token_flow_never_echoes_token(client):
    login(client)
    assert client.get("/api/me").json()["claude"]["connected"] is False
    r = client.put("/api/me/claude-token", json={"token": "sk-ant-oat01-abcdefghijklmnopqrstuvwxyz-bad"})
    assert r.status_code == 400 and "Login expired" in r.json()["detail"]
    r = client.put("/api/me/claude-token", json={"token": "sk-ant-oat01-abcdefghijklmnopqrstuvwxyz-good"})
    assert r.status_code == 200 and r.json()["claude"]["connected"] is True
    assert "sk-ant" not in r.text
    assert "sk-ant" not in client.get("/api/me").text
    assert client.delete("/api/me/claude-token").status_code == 200
    assert client.get("/api/me").json()["claude"]["connected"] is False


def test_new_conversation_rejects_unknown_target(client):
    login(client)
    assert client.post("/api/conversations", json={"env": "PROD", "db": "EDW"}).status_code == 400
    r = client.post("/api/conversations", json={"env": "uat", "db": "edw"})
    assert r.status_code == 200 and r.json()["env_code"] == "UAT" and r.json()["db_code"] == "EDW"


def test_ask_streams_sse(client):
    login(client)
    with client.stream("POST", "/api/ask", json={"conversation_id": 7, "question": "how many tables?"}) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        body = "".join(r.iter_text())
    events = [json.loads(l[6:]) for l in body.split("\n") if l.startswith("data: ")]
    assert [e["type"] for e in events] == ["run", "status", "text", "text", "done", "end"]
    assert events[0]["run_id"]
    # the run is attachable afterwards: status, then replay from a sequence number
    st = client.get("/api/conversations/7/run").json()
    assert st["running"] is False and st["seq"] >= 5
    with client.stream("GET", "/api/conversations/7/run/stream?from_seq=3") as r2:
        body2 = "".join(r2.iter_text())
    replay = [json.loads(l[6:]) for l in body2.split("\n") if l.startswith("data: ")]
    assert [e["type"] for e in replay] == ["run", "done", "end"] and replay[1]["seq"] == 4
    assert client.get("/api/runs").json()["running"] == []
    # another worker would not have the run in memory: status and replay come from the journal
    from daa import runs as _runs
    _runs.manager._runs.clear()
    st2 = client.get("/api/conversations/7/run").json()
    assert st2["running"] is False and st2["seq"] == st["seq"] and st2["run_id"] == events[0]["run_id"]
    with client.stream("GET", "/api/conversations/7/run/stream?from_seq=3") as r3:
        body3 = "".join(r3.iter_text())
    replay2 = [json.loads(l[6:]) for l in body3.split("\n") if l.startswith("data: ")]
    assert [e["type"] for e in replay2] == ["run", "done", "end"] and replay2[0]["run_id"] == events[0]["run_id"]


def test_questions_routes(client):
    from daa import clarify
    login(client)
    qs = clarify.normalize([{"id": "w", "question": "Which window should I use?", "options": [{"text": "snapshot_dt", "recommended": True}, "time_key"]}])["questions"]
    qset = clarify.post(1, 7, qs, source="claude")
    assert client.get("/api/conversations/7/questions/pending").json()["pending"]["set_id"] == qset["set_id"]
    r = client.post(f"/api/conversations/7/questions/{qset['set_id']}/answers", json={"answers": [{"id": "w", "choice": ["B"], "other": ""}]})
    assert r.status_code == 200 and r.json()["status"] == "answered" and r.json()["run_waiting"] is False and "time_key" in r.json()["answers_text"]
    assert client.get("/api/conversations/7/questions/pending").json()["pending"] is None
    assert client.post("/api/conversations/7/questions/0000/answers", json={"answers": []}).status_code == 404
    # a new question without answers_for supersedes a pending set
    q2 = clarify.post(1, 7, clarify.normalize([{"question": "Exclude test accounts?", "options": ["yes", "no"]}])["questions"])
    with client.stream("POST", "/api/ask", json={"conversation_id": 7, "question": "something else"}) as r2:
        "".join(r2.iter_text())
    assert clarify.load(1, 7, q2["set_id"])["status"] == "superseded"


def test_index_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "Data Analysis Agent" in r.text and "claude setup-token" in r.text


def test_file_inline_preview_is_sandboxed(client, tmp_path, monkeypatch):
    from daa import filegen
    login(client)
    html = tmp_path / "r.html"; html.write_text("<html><body>hi</body></html>")
    pdf = tmp_path / "r.pdf"; pdf.write_bytes(b"%PDF-1.4")
    rows = {1: {"file_id": 1, "user_id": 1, "file_name": "r.html", "kind": "html", "size_bytes": 10, "storage_path": str(html)},
            2: {"file_id": 2, "user_id": 1, "file_name": "r.pdf", "kind": "pdf", "size_bytes": 8, "storage_path": str(pdf)}}
    monkeypatch.setattr(filegen, "get_file", lambda fid, uid: rows.get(fid))
    r = client.get("/api/files/1?inline=1")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert r.headers["content-security-policy"].startswith("sandbox allow-scripts") and "connect-src 'none'" in r.headers["content-security-policy"]
    assert r.headers["content-disposition"].startswith("inline") and r.headers["x-content-type-options"] == "nosniff"
    r = client.get("/api/files/1")
    assert r.headers["content-disposition"].startswith("attachment") and "content-security-policy" not in r.headers
    r = client.get("/api/files/2?inline=1")
    assert r.headers["content-type"] == "application/pdf" and "content-security-policy" not in r.headers
    assert client.get("/api/files/3").status_code == 404
    # sandboxed frames send no cookie: a short-lived preview token stands in for it, for that one file only
    p = client.get("/api/files/1/preview-url").json()
    assert p["kind"] == "html" and p["url"].startswith("/api/files/1?inline=1&t=")
    tok = p["url"].split("t=", 1)[1]
    from urllib.parse import unquote
    bare = client.get("/api/files/1?inline=1&t=" + tok, cookies={})
    anon = TestClient(main.app)
    assert anon.get(p["url"]).status_code == 200
    assert anon.get("/api/files/2?inline=1&t=" + tok).status_code == 401      # token is bound to file 1
    assert anon.get("/api/files/1").status_code == 401                        # downloads still need the session
    assert anon.get("/api/files/1?inline=1&t=garbage").status_code == 401
    assert client.get("/api/files/2/preview-url").json()["mode"] == "native"
    assert client.get("/api/files/9/preview-url").status_code == 404
    csvf = tmp_path / "r.csv"; csvf.write_text("a,b\n1,2\n")
    rows[3] = {"file_id": 3, "user_id": 1, "file_name": "r.csv", "kind": "csv", "size_bytes": 8, "storage_path": str(csvf)}
    p3 = client.get("/api/files/3/preview-url").json()
    assert p3["mode"] == "sandbox" and p3["url"].startswith("/api/files/3/preview?t=")
    r = anon.get(p3["url"])
    assert r.status_code == 200 and "sandbox allow-scripts" in r.headers["content-security-policy"] and '"columns": ["a", "b"]' in r.text
    assert anon.get("/api/files/3/preview?t=bad").status_code == 401
    void = (bare, unquote)


def test_reports_listing(client, monkeypatch):
    from daa import db as _db
    login(client)
    def fetch_all(c, s, p=None):
        if "FROM daa_reports r" in s:
            return [{"report_id": 3, "conversation_id": 7, "title": "R", "status": "BUILT", "env_code": "UAT", "db_code": "EDW", "created_at": "t", "updated_at": "t", "built_at": "t2", "conversation_title": "conv"}]
        if "report_id IS NOT NULL" in s:
            return [{"file_id": 9, "file_name": "r.html", "kind": "html", "size_bytes": 1, "message_id": None, "created_at": "t", "report_id": 3}]
        return []
    monkeypatch.setattr(_db, "fetch_all", fetch_all)
    data = client.get("/api/reports").json()
    assert data["count"] == 1 and data["reports"][0]["files"][0]["preview_url"] == "/api/files/9?inline=1"


def test_missing_file_is_reported_not_404_json(client, tmp_path, monkeypatch):
    """v6.0.1: a daa_files row whose file is gone from the server -> a readable notice in previews, a clear detail
    on downloads, and available=false on the conversation's file list."""
    from daa import filegen
    login(client)
    gone = tmp_path / "gone.html"
    rows = {7: {"file_id": 7, "user_id": 1, "file_name": "gone.html", "kind": "html", "size_bytes": 10, "storage_path": str(gone)},
            8: {"file_id": 8, "user_id": 1, "file_name": "gone.sql", "kind": "sql", "size_bytes": 10, "storage_path": str(tmp_path / "gone.sql")}}
    monkeypatch.setattr(filegen, "get_file", lambda fid, uid: rows.get(fid))
    r = client.get("/api/files/7?inline=1")
    assert r.status_code == 404 and r.headers["content-type"].startswith("text/html") and "no longer on the server" in r.text
    assert r.headers["content-security-policy"].startswith("sandbox")
    r = client.get("/api/files/7")
    assert r.status_code == 404 and "no longer on the server" in r.json()["detail"]
    r = client.get("/api/files/7/preview-url")
    assert r.status_code == 404 and "no longer on the server" in r.json()["detail"]
    r = client.get("/api/files/8/preview")
    assert r.status_code == 404 and "gone.sql" in r.text and "no longer on the server" in r.text
    assert main._file_out({"file_id": 7, "file_name": "gone.html", "kind": "html", "size_bytes": 10, "storage_path": str(gone)})["available"] is False
    (tmp_path / "there.txt").write_text("x")
    assert main._file_out({"file_id": 9, "file_name": "there.txt", "kind": "txt", "size_bytes": 1, "storage_path": str(tmp_path / "there.txt")})["available"] is True
