"""The AI engine is a per-person choice: SO_INSIGHT_ENGINE is the server default, SO_INSIGHT_ENGINE_LOCK=1 pins it for everyone,
and switching never deletes the other engine's stored connection. Offline: a SYNTHETIC stand-in for kiro-cli (not a capture)."""
import json
import os
import stat as _stat
import sys
import time

import pytest

from app.copilot import kiro_cli

PW = "Spectrum!Demo2026"
FAKE = r'''#!/usr/bin/env python3
# SYNTHETIC stand-in for kiro-cli (not a capture of the real tool).
import json, sys
a = sys.argv[1:]
open("__LOG__", "a").write(json.dumps(a) + "\n")
if a[:1] == ["whoami"]:
    print(json.dumps({"email": "editor@cox.com"}))
elif "/usage" in a:
    print("│ KIRO PRO │\n 120 of 1000 credits covered\n resets on 2026-12-01")
else:
    print("The feed was header-only.")
'''


def _reset(tmp_path, monkeypatch):
    monkeypatch.setenv("SO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SO_KIRO_ROOT", str(tmp_path / "kiro"))
    monkeypatch.delenv("SO_INSIGHT_ENGINE", raising=False)
    monkeypatch.delenv("SO_INSIGHT_ENGINE_LOCK", raising=False)
    from app.platform import secrets, store
    store._PATH = None
    secrets.reset_cache()
    kiro_cli.reset_engine_cache()
    return store


@pytest.fixture()
def prefs(tmp_path, monkeypatch):
    store = _reset(tmp_path, monkeypatch)
    store.init()
    yield
    store._PATH = None
    kiro_cli.reset_engine_cache()


def test_default_comes_from_the_environment(prefs, monkeypatch):
    assert kiro_cli.engine_for("ann@example.com") == "claude" and kiro_cli.engine_choice("ann@example.com") is None
    monkeypatch.setenv("SO_INSIGHT_ENGINE", "kiro")
    assert kiro_cli.engine_for("ann@example.com") == "kiro" and kiro_cli.insight_engine() == "kiro"
    assert kiro_cli.engine_for("") == "kiro"                                # no person: the server default


def test_a_persons_choice_overrides_the_default_for_them_only(prefs, monkeypatch):
    monkeypatch.setenv("SO_INSIGHT_ENGINE", "kiro")
    assert kiro_cli.set_engine("Ann@Example.com ", "Claude") == "claude"
    assert kiro_cli.engine_for("ann@example.com") == "claude"
    assert kiro_cli.engine_for("bob@example.com") == "kiro"                 # nobody else is affected
    assert kiro_cli.insight_engine() == "kiro"                              # the server default is unchanged
    kiro_cli.set_engine("ann@example.com", "kiro")
    assert kiro_cli.engine_for("ann@example.com") == "kiro"
    with pytest.raises(ValueError):
        kiro_cli.set_engine("ann@example.com", "gpt")


def test_lock_pins_the_server_default_for_everyone(prefs, monkeypatch):
    kiro_cli.set_engine("ann@example.com", "kiro")
    monkeypatch.setenv("SO_INSIGHT_ENGINE_LOCK", "1")
    assert kiro_cli.engine_locked() and kiro_cli.engine_for("ann@example.com") == "claude"
    with pytest.raises(PermissionError):
        kiro_cli.set_engine("ann@example.com", "kiro")
    monkeypatch.delenv("SO_INSIGHT_ENGINE_LOCK")
    assert kiro_cli.engine_for("ann@example.com") == "kiro"                 # the saved choice comes back when the lock is lifted


def test_a_store_problem_falls_back_to_the_default(prefs, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("store down")
    monkeypatch.setattr(kiro_cli.store, "one", boom)
    assert kiro_cli.engine_for("ann@example.com") == "claude"


# ---------------------------------------------------------------- endpoints and the answer path

@pytest.fixture()
def app_for(tmp_path, monkeypatch):
    """app_for("kiro" | "claude") -> (app, calls): the server default engine, with a fake kiro-cli and both people signed in to Kiro."""
    def make(default):
        for k, v in (("SO_DEMO", "1"), ("COX_EH_DEMO", "1"), ("SO_COOKIE_SECURE", "0"), ("SO_HOUSEKEEPING", "0"), ("SO_KIRO_TOOLS", "0")):
            monkeypatch.setenv(k, v)
        _reset(tmp_path, monkeypatch)
        if default == "kiro":
            monkeypatch.setenv("SO_INSIGHT_ENGINE", "kiro")
        log = tmp_path / "args.log"
        fake = tmp_path / "kiro-cli"
        fake.write_text(FAKE.replace("__LOG__", str(log)))
        fake.chmod(fake.stat().st_mode | _stat.S_IEXEC)
        monkeypatch.setenv("SO_KIRO_BIN", str(fake))
        from fastapi.testclient import TestClient
        from app.platform import secrets
        from app.copilot import kiro_models
        kiro_models.reset_tables_cache()
        kiro_cli._USAGE_CACHE.clear()
        from app.unified import app
        from app.resiliency import warehouse as wh
        ctx = TestClient(app)
        ctx.__enter__()
        made.append(ctx)
        monkeypatch.setattr(wh, "is_demo", lambda: False)
        secrets.put("editor@cox.com", kiro_cli.KIND, "connected", account="editor@cox.com", meta={})
        return app, lambda: [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
    made = []
    yield make
    for ctx in made:
        ctx.__exit__(None, None, None)
    from app.platform import store
    store._PATH = None
    kiro_cli.reset_engine_cache()


def _client(app, email):
    from fastapi.testclient import TestClient
    c = TestClient(app)
    h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
    assert c.post("/api/v1/auth/login", json={"email": email, "password": PW}, headers=h).status_code == 200
    h["X-CSRF-Token"] = c.cookies.get("so_csrf")
    return c, h


def _ask(c, h, q="Why did Contact Dictionary load zero rows?"):
    evs = []
    with c.stream("POST", "/api/v1/copilot/ask", json={"question": q, "context": {"deep": True}}, headers=h) as r:
        assert r.status_code == 200
        for line in r.iter_lines():
            if line.startswith("data:"):
                evs.append(json.loads(line[5:]))
    return evs


def _chats(calls):
    return [a for a in calls() if a[:1] == ["chat"] and "/usage" not in a]


def test_engine_endpoints(app_for):
    app, _ = app_for("kiro")
    c, h = _client(app, "editor@cox.com")
    d = c.get("/api/v1/copilot/engine", headers=h).json()
    assert d["engine"] == "kiro" and d["default"] == "kiro" and d["locked"] is False and d["choice"] is None
    assert d["kiro"]["connected"] is True and d["claude"]["connected"] is False
    assert "token" not in json.dumps(d).lower()
    d = c.put("/api/v1/copilot/engine", json={"engine": "claude"}, headers=h).json()
    assert d["engine"] == "claude" and d["choice"] == "claude" and d["default"] == "kiro"
    assert d["kiro"]["connected"] is True                                   # switching away never removes the Kiro sign-in
    assert c.get("/api/v1/copilot/kiro/status", headers=h).json()["connected"] is True
    assert c.get("/api/v1/copilot/budget", headers=h).json()["insight_engine"] == "claude"
    assert c.get("/api/v1/copilot/usage/details", headers=h).json()["engine"] == "claude"
    assert c.put("/api/v1/copilot/engine", json={"engine": "gpt"}, headers=h).status_code == 400
    c2, h2 = _client(app, "admin@cox.com")                                  # another person still gets the server default
    assert c2.get("/api/v1/copilot/engine", headers=h2).json()["engine"] == "kiro"
    assert c2.get("/api/v1/copilot/budget", headers=h2).json()["insight_engine"] == "kiro"


def test_lock_refuses_a_switch_and_applies_the_default(app_for, monkeypatch):
    app, _ = app_for("kiro")
    c, h = _client(app, "editor@cox.com")
    assert c.put("/api/v1/copilot/engine", json={"engine": "claude"}, headers=h).status_code == 200
    monkeypatch.setenv("SO_INSIGHT_ENGINE_LOCK", "1")
    d = c.get("/api/v1/copilot/engine", headers=h).json()
    assert d["locked"] is True and d["engine"] == "kiro"
    assert c.put("/api/v1/copilot/engine", json={"engine": "claude"}, headers=h).status_code == 403
    assert c.get("/api/v1/copilot/budget", headers=h).json()["insight_engine"] == "kiro"


def test_a_person_on_claude_gets_the_claude_path_when_the_server_default_is_kiro(app_for):
    app, calls = app_for("kiro")
    c, h = _client(app, "editor@cox.com")
    assert c.put("/api/v1/copilot/engine", json={"engine": "claude"}, headers=h).status_code == 200
    evs = _ask(c, h)
    ans = next(e for e in evs if e.get("type") == "answer")["answer"]
    assert ans["engine"]["used"] != "kiro"
    assert _chats(calls) == []                                              # Kiro was never run for this person
    from app.copilot import providers
    assert providers._PROVIDERS["hybrid"].claude_engine("editor@cox.com") in ("claude_direct", "claude_cli")
    assert providers._PROVIDERS["hybrid"].claude_engine("admin@cox.com") == "kiro"
    c.put("/api/v1/copilot/engine", json={"engine": "kiro"}, headers=h)     # and back: the stored Kiro sign-in is used again, no new sign-in
    ans = next(e for e in _ask(c, h, "Why did Contact Dictionary load zero rows today?") if e.get("type") == "answer")["answer"]
    assert ans["engine"]["used"] == "kiro" and len(_chats(calls)) == 1


def test_a_person_on_kiro_gets_the_kiro_path_when_the_server_default_is_claude(app_for):
    app, calls = app_for("claude")
    c, h = _client(app, "editor@cox.com")
    assert c.get("/api/v1/copilot/engine", headers=h).json()["engine"] == "claude"
    ans = next(e for e in _ask(c, h) if e.get("type") == "answer")["answer"]
    assert ans["engine"]["used"] != "kiro" and _chats(calls) == []
    assert c.put("/api/v1/copilot/engine", json={"engine": "kiro"}, headers=h).json()["engine"] == "kiro"
    ans = next(e for e in _ask(c, h, "Why did Contact Dictionary load zero rows today?") if e.get("type") == "answer")["answer"]
    assert ans["engine"]["used"] == "kiro" and len(_chats(calls)) == 1
    b = c.get("/api/v1/copilot/budget", headers=h).json()
    assert b["insight_engine"] == "kiro" and b["kiro_available"] is True


# ---------------------------------------------------------------- the sign-in state is visible to every worker

@pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX")
def test_sign_in_state_is_shared_between_workers(tmp_path, monkeypatch):
    _reset(tmp_path, monkeypatch)
    fake = tmp_path / "kiro-login"
    fake.write_text("#!/usr/bin/env python3\nimport sys, time\nprint('Open https://device.sso.us-east-1.amazonaws.com/?user_code=ABCD-EFGH and enter ABCD-EFGH', flush=True)\ntime.sleep(30)\n")
    fake.chmod(fake.stat().st_mode | _stat.S_IEXEC)
    monkeypatch.setenv("SO_KIRO_BIN", str(fake))
    email = "ann@example.com"
    try:
        kiro_cli.start_login(email)
        for _ in range(100):
            if kiro_cli.login_status(email)["state"] == "waiting":
                break
            time.sleep(0.05)
        mine = kiro_cli.login_status(email)
        assert mine["state"] == "waiting" and mine["code"] == "ABCD-EFGH"
        with kiro_cli._LL:
            owned = kiro_cli._LOGINS.pop(kiro_cli.person_key(email))      # what a second worker sees: no sign-in of its own
        other = kiro_cli.login_status(email)
        assert other == mine                                                # the same link and code on every poll, whichever worker answers
        assert kiro_cli.start_login(email) == mine                          # and no second sign-in is started
        assert stat_mode(kiro_cli._login_file(email)) == 0o600
        assert kiro_cli.cancel_login(email)["state"] == "cancelled"         # cancel from the other worker
        for _ in range(100):
            if owned.proc.poll() is not None:
                break
            time.sleep(0.05)
        assert owned.proc.poll() is not None and owned.state == "cancelled"
    finally:
        with kiro_cli._LL:
            kiro_cli._LOGINS.clear()
        try:
            kiro_cli._kill(owned.proc)
        except Exception:
            pass


def stat_mode(p):
    return _stat.S_IMODE(os.stat(p).st_mode)
