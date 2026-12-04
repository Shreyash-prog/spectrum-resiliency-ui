"""A detailed brief is accepted: the Analyst takes questions up to 32,000 characters, says plainly when a message is longer,
and hands the WHOLE text to the engine (Claude on stdin, Kiro as one command-line argument that never overflows).
Offline: SYNTHETIC stand-ins for the kiro-cli and claude command-line tools (not captures)."""
import json
import os
import stat as _stat

import pytest

from app.copilot import claude_direct, kiro_cli, providers

PW = "Spectrum!Demo2026"
LIMIT = claude_direct.MAX_QUESTION
TAIL = " Finish with the word ZEBRA-TAIL-7781."
ARG_MAX = 131072                 # Linux MAX_ARG_STRLEN: one argv entry, in bytes


def brief(n: int) -> str:
    """A question of exactly n characters whose last words matter."""
    head = "Why did Contact Dictionary load zero rows? "
    return head + "Consider the audit history and the upstream file. " * ((n - len(head) - len(TAIL)) // 50 + 1)


def exact(n: int) -> str:
    b = brief(n)[: n - len(TAIL)]
    return b + TAIL


def test_the_limit_is_32000_and_helpers_build_exact_lengths():
    assert LIMIT == 32_000 and len(exact(31_999)) == 31_999 and exact(4_001).endswith(TAIL)


def _env(tmp_path, monkeypatch, engine=None):
    for k, v in (("SO_DEMO", "1"), ("COX_EH_DEMO", "1"), ("SO_COOKIE_SECURE", "0"), ("SO_HOUSEKEEPING", "0"), ("SO_KIRO_TOOLS", "0")):
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("SO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SO_KIRO_ROOT", str(tmp_path / "kiro"))
    monkeypatch.delenv("SO_INSIGHT_ENGINE_LOCK", raising=False)
    if engine:
        monkeypatch.setenv("SO_INSIGHT_ENGINE", engine)
    else:
        monkeypatch.delenv("SO_INSIGHT_ENGINE", raising=False)
    from app.platform import secrets, store
    store._PATH = None
    secrets.reset_cache()
    kiro_cli.reset_engine_cache()


@pytest.fixture()
def demo_app(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    from fastapi.testclient import TestClient
    from app.unified import app
    with TestClient(app):
        yield app
    from app.platform import store
    store._PATH = None


def _client(app, email="editor@cox.com"):
    from fastapi.testclient import TestClient
    c = TestClient(app)
    h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
    assert c.post("/api/v1/auth/login", json={"email": email, "password": PW}, headers=h).status_code == 200
    h["X-CSRF-Token"] = c.cookies.get("so_csrf")
    return c, h


def _ask(c, h, q, deep=False):
    evs = []
    with c.stream("POST", "/api/v1/copilot/ask", json={"question": q, "context": {"deep": deep}}, headers=h) as r:
        assert r.status_code == 200, r.read()
        for line in r.iter_lines():
            if line.startswith("data:"):
                evs.append(json.loads(line[5:]))
    return evs


@pytest.mark.parametrize("n", [4_001, 31_999, 32_000])
def test_a_long_question_is_accepted_end_to_end_in_demo(demo_app, n):
    c, h = _client(demo_app)
    q = exact(n)
    evs = _ask(c, h, q)
    assert any(e.get("type") == "answer" for e in evs), [e for e in evs if e.get("type") != "text"][:5]
    cid = next(e for e in evs if e.get("type") == "conversation")["conversation_id"]
    conv = c.get(f"/api/v1/copilot/conversations/{cid}", headers=h).json()
    stored = next(m for m in conv["messages"] if m["role"] == "user")["content"]
    assert stored == q                                                      # the whole message is kept, tail included
    title = next(x for x in c.get("/api/v1/copilot/conversations", headers=h).json()["items"] if x["conversation_id"] == cid)["title"]
    assert len(title) <= 90                                                 # only the chat title is a short label


def test_over_the_limit_is_refused_in_plain_words(demo_app):
    c, h = _client(demo_app)
    r = c.post("/api/v1/copilot/ask", json={"question": exact(32_001), "context": {}}, headers=h)
    assert r.status_code == 422
    d = r.json()
    assert d["detail"] == "This message is 32,001 characters; the limit is 32,000. Shorten it, or attach the long text as a file."
    assert d["code"] == "question_too_long" and d["limit"] == 32_000 and d["retryable"] is False
    assert "ZEBRA" not in r.text                                            # the text itself is never echoed
    r = c.post("/api/v1/copilot/ask", json={"question": "", "context": {}}, headers=h)
    assert r.status_code == 422 and "empty" in r.json()["detail"]
    r = c.put("/api/v1/copilot/engine", json={}, headers=h)                 # every other route keeps the generic answer
    assert r.status_code == 422 and r.json()["detail"] == "Request validation failed"


# ---------------------------------------------------------------- the engines get the whole text

FAKE_KIRO = r'''#!/usr/bin/env python3
# SYNTHETIC stand-in for kiro-cli (not a capture of the real tool).
import json, sys
a = sys.argv[1:]
open("__LOG__", "a").write(json.dumps(a) + "\n")
if a[:1] == ["whoami"]:
    print(json.dumps({"email": "editor@cox.com"}))
elif "/usage" in a:
    print("120 of 1000 credits covered\n resets on 2026-12-01")
else:
    print("The feed was header-only.")
'''


def test_kiro_gets_the_whole_question_as_one_argument_within_the_system_limit(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch, engine="kiro")
    log = tmp_path / "args.log"
    fake = tmp_path / "kiro-cli"
    fake.write_text(FAKE_KIRO.replace("__LOG__", str(log)))
    fake.chmod(fake.stat().st_mode | _stat.S_IEXEC)
    monkeypatch.setenv("SO_KIRO_BIN", str(fake))
    kiro_cli._USAGE_CACHE.clear()
    from fastapi.testclient import TestClient
    from app.platform import secrets, store
    from app.resiliency import warehouse as wh
    from app.unified import app
    with TestClient(app):
        monkeypatch.setattr(wh, "is_demo", lambda: False)
        secrets.put("editor@cox.com", kiro_cli.KIND, "connected", account="editor@cox.com", meta={})
        c, h = _client(app)
        q = exact(31_999)
        evs = _ask(c, h, q, deep=True)
        ans = next(e for e in evs if e.get("type") == "answer")["answer"]
        assert ans["engine"]["used"] == "kiro"
    chat = [json.loads(x) for x in log.read_text().splitlines()]
    chat = [a for a in chat if a[:1] == ["chat"] and "/usage" not in a]
    assert len(chat) == 1
    prompt = chat[0][-1]
    assert prompt.rstrip().endswith(q) and q in prompt                      # nothing was dropped from the person's instructions
    assert all(len(a.encode()) < ARG_MAX for a in chat[0])
    store._PATH = None


def test_kiro_prompt_fitting_shortens_the_context_never_the_question():
    q = "Question: " + exact(31_999)
    small = "rules\n" + q
    assert providers.fit_kiro_prompt(small) == (small, None)
    big = "[instructions]\n" + "evidence line\n" * 12_000 + q                # about 200 KB before fitting
    out, note = providers.fit_kiro_prompt(big)
    assert len(out.encode()) <= providers.KIRO_ARG_BYTES < ARG_MAX and out.endswith(q)
    assert "shortened to fit" in out and note and "in full" in note
    wide = "ctx\n" * 20_000 + "Question: " + "数据" * 15_000                   # multi-byte text: the limit is bytes, not characters
    out, note = providers.fit_kiro_prompt(wide)
    assert len(out.encode()) <= providers.KIRO_ARG_BYTES and out.endswith("数据" * 15_000) and note
    huge = "Question: " + "数" * 40_000                                      # cannot fit by itself: cut at the end, and the person is told
    out, note = providers.fit_kiro_prompt(huge)
    assert len(out.encode()) <= providers.KIRO_ARG_BYTES and "Attach the long text as a file" in note
    assert providers.KIRO_ARG_BYTES <= kiro_cli.MAX_PROMPT                   # kiro_cli's own character cut never bites after fitting


FAKE_CLAUDE = r'''#!/usr/bin/env python3
# SYNTHETIC stand-in for the claude command-line tool (not a capture of the real tool).
import json, sys
prompt = sys.stdin.read()                       # the prompt arrives on stdin, never in argv
json.dump({"stdin": prompt, "argv": sys.argv[1:]}, open("__LOG__", "w"))
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok", "total_cost_usd": 0.01, "usage": {"input_tokens": 9, "output_tokens": 1}}))
'''


def test_claude_gets_the_whole_question_on_stdin(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    monkeypatch.setenv("SO_CLAUDE_TOOLS", "0")
    log = tmp_path / "claude.json"
    fake = tmp_path / "claude"
    fake.write_text(FAKE_CLAUDE.replace("__LOG__", str(log)))
    fake.chmod(fake.stat().st_mode | _stat.S_IEXEC)
    monkeypatch.setenv("SO_CLAUDE_BIN", str(fake))
    from app.platform import secrets, store
    store.init()
    secrets.put("ann@example.com", claude_direct.KIND, "sk-ant-oat01-" + "a" * 60)
    monkeypatch.setattr(claude_direct, "tools_enabled", lambda: False)
    q = exact(31_999)
    ctx = {"actor": "ann@example.com", "env": "DEV", "conversation_id": 1, "evidence": [], "limits": {"model": "sonnet"}}
    evs = list(claude_direct._run_raw(q, ctx, lambda: False))
    assert not [e for e in evs if e.get("type") == "error"], evs
    seen = json.loads(log.read_text())
    assert seen["stdin"].rstrip().endswith(q)                               # the whole brief, tail included
    assert not any("ZEBRA" in a for a in seen["argv"]) and all(len(a.encode()) < ARG_MAX for a in seen["argv"])
    assert claude_direct.build_prompt(q, ctx, [], {}, True).rstrip().endswith(q)   # agent mode too
    store._PATH = None


# ---------------------------------------------------------------- a bare "continue" with nothing to continue never starts a model

def test_bare_continuation_words():
    from app.copilot import router as r
    for w in ("continue", "Continue.", " go on ", "proceed", "carry on", "resume", "next", "keep going", "please continue", "continue please!", "ok, continue", "Go on..."):
        assert r.is_bare_continue(w), w
    for w in ("continue the audit for Contact Dictionary", "next week's loads", "resume", "what is next for this table?", "go on with QA", ""):
        assert r.is_bare_continue(w) == (w == "resume"), w


def _kiro_live(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch, engine="kiro")
    log = tmp_path / "args.log"
    fake = tmp_path / "kiro-cli"
    fake.write_text(FAKE_KIRO.replace("__LOG__", str(log)))
    fake.chmod(fake.stat().st_mode | _stat.S_IEXEC)
    monkeypatch.setenv("SO_KIRO_BIN", str(fake))
    kiro_cli._USAGE_CACHE.clear()
    return lambda: [a for a in ([json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []) if a[:1] == ["chat"] and "/usage" not in a]


def test_bare_continue_in_an_empty_chat_is_answered_locally_and_a_real_one_goes_to_the_engine(tmp_path, monkeypatch):
    chats = _kiro_live(tmp_path, monkeypatch)
    marker = tmp_path / "claude-was-run"
    fake_claude = tmp_path / "claude"
    fake_claude.write_text(f"#!/bin/sh\ntouch {marker}\nexit 1\n")
    fake_claude.chmod(0o755)
    monkeypatch.setenv("SO_CLAUDE_BIN", str(fake_claude))
    from fastapi.testclient import TestClient
    from app.platform import secrets, store
    from app.resiliency import warehouse as wh
    from app.unified import app
    with TestClient(app):
        monkeypatch.setattr(wh, "is_demo", lambda: False)
        secrets.put("editor@cox.com", kiro_cli.KIND, "connected", account="editor@cox.com", meta={})
        secrets.put("editor@cox.com", claude_direct.KIND, "sk-ant-oat01-" + "a" * 60)
        c, h = _client(app)
        for engine in ("kiro", "claude"):                                   # both engines: the check runs before either is chosen
            assert c.put("/api/v1/copilot/engine", json={"engine": engine}, headers=h).status_code == 200
            evs = _ask(c, h, "continue", deep=True)
            ans = next(e for e in evs if e.get("type") == "answer")["answer"]
            text = "".join(e.get("delta", "") for e in evs if e.get("type") == "text")
            assert ans["engine"]["used"] == "local" and not ans["engine"].get("cost_usd") and not ans["engine"].get("tokens")
            assert "nothing to continue" in text and "32,000" in text and "attach the long text as a file" in text
            assert chats() == [] and not marker.exists()                    # no CLI process was started
        assert c.put("/api/v1/copilot/engine", json={"engine": "kiro"}, headers=h).status_code == 200
        evs = _ask(c, h, "Why did Contact Dictionary load zero rows?", deep=True)
        cid = next(e for e in evs if e.get("type") == "conversation")["conversation_id"]
        assert len(chats()) == 1
        evs = []
        with c.stream("POST", "/api/v1/copilot/ask", json={"question": "continue", "conversation_id": cid, "context": {"deep": True}}, headers=h) as r:
            assert r.status_code == 200
            evs = [json.loads(line[5:]) for line in r.iter_lines() if line.startswith("data:")]
        ans = next(e for e in evs if e.get("type") == "answer")["answer"]
        assert ans["engine"]["used"] == "kiro" and len(chats()) == 2       # there IS something to continue: unchanged, the engine answers
    store._PATH = None
