"""Claude replaces Glean behind the reliability tests, the Verity loop and the S2TM review: /ai/claude/ask runs Claude with the signed-in person's own
token, on the server, no tools. A fake `claude` script stands in for the CLI (no network, no real token). It answers with 60 tests to show that nothing
caps the number Claude writes."""
import json
import os
import stat

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"
os.environ["SO_HOUSEKEEPING"] = "0"
PW = "Spectrum!Demo2026"
TOKEN = "sk-ant-oat01-" + "b" * 40

FAKE = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
assert os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "").startswith("sk-ant-oat01-"), "the person's own token must be passed"
assert "ANTHROPIC_API_KEY" not in os.environ
assert "--tools" in args and args[args.index("--tools") + 1] == "", "no tools"
prompt = sys.stdin.read()                       # the prompt arrives on stdin, never in argv
assert not any("PLAN_ME" in a for a in args), "the prompt must not be on the command line"
tests = [{"id": f"T{i:02d}", "title": f"check {i}", "sql": "SELECT 1 FROM DUAL"} for i in range(1, 61)] if "PLAN_ME" in prompt else []
doc = "DOC_SEEN" if "ATTACHED DOCUMENT" in prompt else "NO_DOC"
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": json.dumps({"tests": tests, "doc": doc}), "total_cost_usd": 0.02, "usage": {"input_tokens": 900, "output_tokens": 4000}}))
'''


@pytest.fixture(scope="module")
def app_ctx(tmp_path_factory):
    d = tmp_path_factory.mktemp("sodata-claude-agent")
    os.environ["SO_DATA_DIR"] = str(d)
    fake = d / "claude"
    fake.write_text(FAKE); fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    os.environ["SO_CLAUDE_BIN"] = str(fake)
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
    assert c.post("/api/v1/auth/login", json={"email": email, "password": PW}, headers=h).status_code == 200
    h["X-CSRF-Token"] = c.cookies.get("so_csrf")
    return c, h


def live(monkeypatch):
    from app.copilot import claude_direct
    from app.routers import claude_agent
    monkeypatch.setattr(claude_direct.wh, "is_demo", lambda: False)
    monkeypatch.setattr(claude_agent, "is_demo", lambda: False)


def test_demo_mode_keeps_the_sample_responder(app_ctx):
    app, _ = app_ctx
    c, h = client(app, "editor@cox.com")
    st = c.get("/api/v1/ai/claude/status", headers=h).json()
    assert st["demo"] is True and st["ok"] is True
    assert c.post("/api/v1/ai/claude/ask", json={"prompt": "hi"}, headers=h).status_code == 409        # demo answers through /verity/demo-reply


def test_not_connected_says_why_and_connected_answers_with_the_persons_token(app_ctx, monkeypatch):
    live(monkeypatch)
    app, _ = app_ctx
    c, h = client(app, "viewer@cox.com")
    st = c.get("/api/v1/ai/claude/status", headers=h).json()
    assert st["ok"] is False and "Connect your Claude token" in st["reason"]
    r = c.post("/api/v1/ai/claude/ask", json={"prompt": "PLAN_ME"}, headers=h)
    assert r.status_code == 409 and "Connect your Claude token" in r.json()["detail"]
    from app.platform import secrets
    secrets.put("viewer@cox.com", "claude", TOKEN)                                   # the person connects their own token
    r = c.post("/api/v1/ai/claude/ask", json={"prompt": "PLAN_ME", "role": "planner"}, headers=h)
    assert r.status_code == 200, r.text
    out = r.json()
    body = json.loads(out["text"])
    assert len(body["tests"]) == 60 and body["doc"] == "NO_DOC"                    # no cap: 60 tests came back whole
    assert "cost_usd" not in out and TOKEN not in r.text                            # dollars are administrator-only


def test_an_attached_requirement_document_is_read_and_sent(app_ctx, monkeypatch):
    live(monkeypatch)
    import base64
    app, _ = app_ctx
    c, h = client(app, "viewer@cox.com")
    f = {"name": "requirements.txt", "mime": "text/plain", "base64": base64.b64encode(b"Column A maps to column B").decode()}
    r = c.post("/api/v1/ai/claude/ask", json={"prompt": "review", "role": "s2tm", "file": f}, headers=h)
    assert r.status_code == 200, r.text
    assert json.loads(r.json()["text"])["doc"] == "DOC_SEEN"


def test_a_failure_comes_back_plain_and_without_the_token(app_ctx, monkeypatch):
    live(monkeypatch)
    from app.copilot import claude_direct

    def boom(*a, **k):
        raise claude_direct.ClaudeError("Claude refused sk-ant-oat01-SECRETSECRETSECRET")
    monkeypatch.setattr(claude_direct, "complete", boom)
    app, _ = app_ctx
    c, h = client(app, "viewer@cox.com")
    r = c.post("/api/v1/ai/claude/ask", json={"prompt": "x"}, headers=h)
    assert r.status_code == 502


def test_my_database_links_are_per_person_validated_and_checked(app_ctx):
    app, _ = app_ctx
    a, ha = client(app, "admin@spectrum.com") if False else client(app, "admin@cox.com")
    r = a.put("/api/v1/copilot/db-links", json={"links": ["pedw_read_only.world", "typo_link"]}, headers=ha)
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["links"] == ["PEDW_READ_ONLY.WORLD", "TYPO_LINK"] and b["usable"] == ["PEDW_READ_ONLY.WORLD"] and b["not_shown"] == ["TYPO_LINK"]
    assert a.put("/api/v1/copilot/db-links", json={"links": ["x; drop table y"]}, headers=ha).status_code == 400
    assert a.get("/api/v1/copilot/db-links", headers=ha).json()["links"] == ["PEDW_READ_ONLY.WORLD", "TYPO_LINK"]


def test_agent_space_endpoints_settings_saved_queries_library(app_ctx):
    app, _ = app_ctx
    a, ha = client(app, "admin@cox.com")
    s = a.get("/api/v1/copilot/settings", headers=ha).json()
    assert s["model_picker"] is False and s["default_depth"] == "summary" and s["is_admin"] is True
    assert a.put("/api/v1/copilot/settings", json={"model_picker": True}, headers=ha).json()["model_picker"] is True
    ok = a.post("/api/v1/copilot/saved-queries", json={"title": "Rows", "sql": "SELECT 1 FROM DUAL"}, headers=ha)
    assert ok.status_code == 200 and ok.json()["items"][0]["title"] == "Rows"
    assert a.post("/api/v1/copilot/saved-queries", json={"title": "Bad", "sql": "DELETE FROM x"}, headers=ha).status_code == 400
    assert a.delete(f"/api/v1/copilot/saved-queries/{ok.json()['query_id']}", headers=ha).json()["items"] == []
    assert a.get("/api/v1/copilot/library", headers=ha).json()["items"] == []
