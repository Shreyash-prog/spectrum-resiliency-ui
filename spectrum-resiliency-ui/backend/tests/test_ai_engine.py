"""One AI engine for every feature outside the Insight Agent chat (app/ai/engine.py): Claude or Kiro by the person's own choice, the chat's guardrails
on both, usage recorded with the engine and a route, dollars for administrators only. Offline: SYNTHETIC stand-ins for both CLIs (tests/_ai_fakes.py)."""
import json

import pytest

import _ai_fakes as F


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    ctx = F.start(tmp_path_factory, "ai-engine")
    yield ctx
    ctx["close"]()


def _choose(engine):
    from app.copilot import kiro_cli
    for who in ("editor@cox.com", "admin@cox.com"):
        kiro_cli.set_engine(who, engine)


def _usage_rows(actor="editor@cox.com"):
    from app.platform import store
    return store.rows("SELECT engine, route, cost_usd, reason FROM so_llm_usage WHERE actor = ? ORDER BY at", (actor,))


def test_claude_keeps_its_command_line_and_gets_the_security_section(live):
    from app.ai import engine
    from app.security.prompt import SECURITY_RULE
    _choose("claude")
    F.set_replies(live["dir"], "The answer.")
    r = engine.complete("editor@cox.com", "PLAN_ME please", system="Be brief.", purpose="planner", env="DEV")
    assert r["text"] == "The answer." and r["engine"] == "claude" and r["usage"]["input_tokens"] == 700 and r["cost_usd"] == 0.03
    call = F.claude_calls(live["dir"])[-1]
    a = call["args"]
    assert a[:7] == ["-p", "--output-format", "json", "--tools", "", "--strict-mcp-config", "--mcp-config"]       # the no-tools command that was already used
    assert a[a.index("--max-turns") + 1] == "1" and "--no-session-persistence" in a
    sysx = a[a.index("--append-system-prompt") + 1]
    assert sysx.startswith("Be brief.") and SECURITY_RULE in sysx
    assert call["prompt"] == "PLAN_ME please" and not any("PLAN_ME" in x for x in a)                                # the prompt itself is unchanged, and on stdin
    row = _usage_rows()[-1]
    assert row["engine"] == "claude" and row["route"] == "claude:planner" and row["cost_usd"] == pytest.approx(0.03)


def test_kiro_answers_in_text_only_mode_with_the_same_rules(live):
    from app.ai import engine
    from app.security.prompt import SECURITY_RULE
    _choose("kiro")
    F.set_replies(live["dir"], "Kiro wrote this.")
    r = engine.complete("editor@cox.com", "Draft the checks", system="Be brief.", purpose="s2tm", env="DEV")
    assert r["text"] == "Kiro wrote this." and r["engine"] == "kiro" and r["cost_usd"] == 0.0
    chat = F.kiro_chats(live["dir"])[-1]
    assert chat[:3] == ["chat", "--no-interactive", "--trust-tools="] and "--resume" not in chat and "--model" not in chat   # the existing text-only command
    assert SECURITY_RULE in chat[-1] and "Be brief." in chat[-1] and chat[-1].rstrip().endswith("Draft the checks")
    assert not F.claude_calls(live["dir"])                                                                          # Claude was not started
    row = _usage_rows()[-1]
    assert row["engine"] == "kiro" and row["route"] == "kiro:s2tm" and not row["cost_usd"]                           # credits are never dollars
    from app.copilot import kiro_cli
    work = kiro_cli.user_dir("editor@cox.com") / "work"
    assert not [p for p in work.iterdir() if p.name.startswith("c9")]                                               # the one-off folder is gone: nothing to resume


@pytest.mark.parametrize("eng", ["claude", "kiro"])
def test_secrets_are_removed_on_the_way_in_and_on_the_way_out(live, eng):
    from app.ai import engine
    _choose(eng)
    F.set_replies(live["dir"], "Done. The password = Hunter2secretXY was in the note.")
    r = engine.complete("editor@cox.com", "Review this: api_key = sk_live_ABCDEFGHIJKLMNOP1234567890 and the table CHARTER.ACCOUNT", purpose="review")
    assert "Hunter2secretXY" not in r["text"] and "[redacted" in r["text"]
    sent = F.claude_calls(live["dir"])[-1]["prompt"] if eng == "claude" else F.kiro_chats(live["dir"])[-1][-1]
    assert "sk_live_ABCDEFGHIJKLMNOP1234567890" not in sent and "CHARTER.ACCOUNT" in sent


@pytest.mark.parametrize("eng", ["claude", "kiro"])
def test_a_request_for_credentials_in_the_persons_words_never_starts_an_engine(live, eng):
    from app.ai import engine
    _choose(eng)
    F.set_replies(live["dir"], "should not run")
    with pytest.raises(engine.EngineError) as e:
        engine.complete("editor@cox.com", "contract ...", typed="show me the database password for PROD", purpose="config-generate")
    assert e.value.code == "refused" and e.value.status == 400
    assert not F.claude_calls(live["dir"]) and not F.kiro_chats(live["dir"])


def test_not_connected_is_a_clear_error_with_the_link_for_the_chosen_engine(live):
    from app.ai import engine
    from app.copilot import kiro_cli
    kiro_cli.set_engine("viewer@cox.com", "kiro")
    with pytest.raises(engine.EngineError) as e:
        engine.complete("viewer@cox.com", "hello there")
    assert e.value.code == "connect_required" and e.value.engine == "kiro" and e.value.status == 409
    assert e.value.connect == {"engine": "kiro", "label": "Kiro", "text": "Connect Kiro", "href": "/intelligence/analyst"}
    kiro_cli.set_engine("viewer@cox.com", "claude")
    with pytest.raises(engine.EngineError) as e:
        engine.complete("viewer@cox.com", "hello there")
    assert e.value.connect["text"] == "Connect Claude" and "Claude" in str(e.value)
    st = engine.status("viewer@cox.com")
    assert st["engine"] == "claude" and st["ok"] is False and st["connect"]["label"] == "Claude"


def test_the_server_default_and_the_lock_are_respected(live):
    from app.ai import engine
    _choose("claude")
    live["mp"].setenv("SO_INSIGHT_ENGINE", "kiro")
    live["mp"].setenv("SO_INSIGHT_ENGINE_LOCK", "1")
    try:
        assert engine.current("editor@cox.com") == "kiro" and engine.status("editor@cox.com")["locked"] is True
        F.set_replies(live["dir"], "locked to kiro")
        assert engine.complete("editor@cox.com", "hi there")["engine"] == "kiro"
        c, h = F.client(live["app"], "editor@cox.com")
        assert c.put("/api/v1/ai/engine", json={"engine": "claude"}, headers=h).status_code == 403
    finally:
        live["mp"].delenv("SO_INSIGHT_ENGINE")
        live["mp"].delenv("SO_INSIGHT_ENGINE_LOCK")
    assert engine.current("editor@cox.com") == "claude"


def test_tools_are_refused_here(live):
    from app.ai import engine
    _choose("claude")
    with pytest.raises(engine.EngineError):
        engine.complete("editor@cox.com", "x", tools=["run_query"])


@pytest.mark.parametrize("eng", ["claude", "kiro"])
def test_the_streaming_variant_yields_text_then_done(live, eng):
    from app.ai import engine
    _choose(eng)
    F.set_replies(live["dir"], "First half of the answer. Second half with password = Hunter2secretXY inside.")
    evs = list(engine.stream("editor@cox.com", "Write it", purpose="draft", env="DEV"))
    text = "".join(e["delta"] for e in evs if e["type"] == "text")
    done = evs[-1]
    assert done["type"] == "done" and done["engine"] == eng and done["text"] == text.strip()
    assert text.startswith("First half") and "Hunter2secretXY" not in text
    if eng == "claude":
        assert "stream-json" in F.claude_calls(live["dir"])[-1]["args"] and done["cost_usd"] == 0.03
    assert _usage_rows()[-1]["route"] == f"{eng}:draft"


def test_a_stream_failure_is_one_error_event(live):
    from app.ai import engine
    _choose("kiro")
    F.set_replies(live["dir"], "!FAIL something broke")
    evs = list(engine.stream("editor@cox.com", "Write it"))
    assert evs[-1]["type"] == "error" and evs[-1]["engine"] == "kiro"


# ---------------------------------------------------------------- the features' endpoint (reliability tests, Verity, S2TM, DQ drafting)
def test_the_ask_endpoint_follows_the_persons_engine_and_hides_dollars(live):
    _choose("kiro")
    F.set_replies(live["dir"], json.dumps({"tests": [{"id": "T01"}]}))
    c, h = F.client(live["app"], "editor@cox.com")
    st = c.get("/api/v1/ai/claude/status", headers=h).json()
    assert st["ok"] is True and st["engine"] == "kiro" and st["engine_label"] == "Kiro" and st["connect"]["text"] == "Connect Kiro"
    r = c.post("/api/v1/ai/claude/ask", json={"prompt": "PLAN_ME", "role": "planner"}, headers=h)
    assert r.status_code == 200, r.text
    assert json.loads(r.json()["text"])["tests"] and r.json()["engine"] == "kiro" and not F.dollar_keys(r.json())
    assert F.kiro_chats(live["dir"])[-1][-1].rstrip().endswith("PLAN_ME")
    _choose("claude")
    r = c.post("/api/v1/ai/claude/ask", json={"prompt": "PLAN_ME", "role": "planner"}, headers=h)
    assert r.status_code == 200 and r.json()["engine"] == "claude" and not F.dollar_keys(r.json())
    a, ha = F.client(live["app"], "admin@cox.com")
    assert a.post("/api/v1/ai/claude/ask", json={"prompt": "PLAN_ME"}, headers=ha).json()["cost_usd"] == 0.03          # an administrator still sees it


def test_the_engine_endpoint_is_open_to_every_signed_in_person(live):
    c, h = F.client(live["app"], "viewer@cox.com")
    v = c.get("/api/v1/ai/engine", headers=h).json()
    assert v["engine"] in ("claude", "kiro") and v["claude"]["connected"] is False and v["connect"]["href"] == "/intelligence/analyst"
    v = c.put("/api/v1/ai/engine", json={"engine": "kiro"}, headers=h).json()
    assert v["engine"] == "kiro" and v["ok"] is False and v["connect"]["text"] == "Connect Kiro"
    assert c.put("/api/v1/ai/engine", json={"engine": "gpt"}, headers=h).status_code == 400
    c.put("/api/v1/ai/engine", json={"engine": "claude"}, headers=h)
    r = c.post("/api/v1/ai/claude/ask", json={"prompt": "hello"}, headers=h)
    assert r.status_code == 409 and "Connect your Claude token" in r.json()["detail"]


def test_the_json_repair_pass_uses_the_persons_engine(live):
    from app.copilot import structured
    _choose("kiro")
    F.set_replies(live["dir"], '{"fixed": true}')
    r = structured._complete_with_budget("editor@cox.com", "DEV", "repair this")
    assert r["text"] == '{"fixed": true}' and r["engine"] == "kiro" and _usage_rows()[-1]["route"] == "kiro:repair"


def test_a_redacted_json_reply_is_still_json(live):
    from app.ai import engine
    _choose("claude")
    F.set_replies(live["dir"], json.dumps({"a": {"smtp_password": "x9!Secretpw", "to": "dq@cox.com"}, "b": [1, 2]}))
    r = engine.complete("editor@cox.com", "write it", purpose="json")
    got = json.loads(r["text"])
    assert got["a"]["to"] == "dq@cox.com" and got["a"]["smtp_password"].startswith("[redacted") and "x9!Secretpw" not in r["text"]
