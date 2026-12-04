"""Kiro as the Analyst's AI provider. EVERYTHING HERE IS OFFLINE AND SYNTHETIC: a fake `kiro-cli` script stands in for the real CLI, and its
stream-json lines are fixtures built from what the Kiro docs say exists (a stream-json mode on the V2/V3 engine, KIRO_API_KEY, custom agents with
mcpServers, `--list-models --format json`). Kiro does not publish the event schema, so the fixtures are a guess at its shape, not a capture:
nothing here proves the real CLI behaves this way. The parser is written to ignore what it does not recognise."""
import json
import os
import stat

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"
os.environ["SO_HOUSEKEEPING"] = "0"
PW = "Spectrum!Demo2026"
KEY = "ksk_" + "Z9y8" * 10

FAKE = r'''#!/usr/bin/env python3
# SYNTHETIC stand-in for kiro-cli. Not a capture of the real tool.
import json, os, stat, sys
args = sys.argv[1:]
if "--list-models" in args:
    assert os.environ.get("KIRO_API_KEY", "").startswith("ksk_"), "key not passed"
    if os.environ["KIRO_API_KEY"].endswith("BAD0"):
        sys.stderr.write("error: invalid API key " + os.environ["KIRO_API_KEY"] + "\n"); raise SystemExit(1)
    print(json.dumps({"models": [{"model_id": "auto", "credit_multiplier": 1.0}, {"model_id": "claude-haiku-4.5", "credit_multiplier": 0.4},
                                 {"model_id": "claude-sonnet-4.5", "credit_multiplier": 1.3}, {"model_id": "claude-opus-4.6", "credit_multiplier": 2.2},
                                 {"model_id": "claude-opus-4.6-1m"}]}))
    raise SystemExit(0)
assert args[:2] == ["chat", "--no-interactive"], args
assert "--trust-all-tools" not in args and not any(a == "-a" for a in args), "never trust everything"
env = os.environ
assert env.get("KIRO_API_KEY", "").startswith("ksk_") and not any(k.startswith(("ANTHROPIC", "CLAUDE", "SO_", "COX_")) for k in env), "env not clean"
name = args[args.index("--agent") + 1]
agent_file = os.path.join(env["HOME"], ".kiro", "agents", name + ".json")
cfg = json.load(open(agent_file))
assert oct(stat.S_IMODE(os.stat(agent_file).st_mode)) == "0o600", "agent file must be private"
tools = cfg["tools"]
prompt = sys.stdin.read()
assert prompt.strip(), "prompt must arrive on stdin"
model = args[args.index("--model") + 1] if "--model" in args else ""
open("__LOG__", "a").write(json.dumps({"model": model, "tools": tools, "args": args, "agent": cfg.get("name"), "prompt_has_ops": "[Operating instructions]" in prompt}) + "\n")
if "BOOM" in prompt:
    sys.stderr.write("fatal: request failed for key " + env["KIRO_API_KEY"] + "\n"); raise SystemExit(2)
if tools:
    assert "Question:" in prompt
    srv = cfg["mcpServers"]["spectrum"]
    assert cfg["includeMcpJson"] is False and tools == ["@spectrum"] and srv["args"] == ["-m", "app.copilot.mcp_server"] and srv["env"]["SO_MCP_ACTOR"]
    if "ONLYTEXT" not in prompt:
        with open(srv["env"]["SO_MCP_EVENTS"], "a") as ev:
            ev.write(json.dumps({"kind": "query", "query_id": "Q-SIDE1", "sql": "SELECT 1 FROM DUAL", "columns": ["X"], "rows": [[1]], "row_count": 1, "elapsed_ms": 2, "source": "Oracle (live)", "purpose": "side"}) + "\n")
        def out(o): print(json.dumps(o)); sys.stdout.flush()
        out({"type": "tool_use", "id": "t0", "name": "@spectrum/plan", "input": {"steps": ["Check today's run"], "intent": "zero rows"}})
        out({"type": "tool_result", "tool_use_id": "t0", "content": json.dumps({"ok": True})})
        out({"type": "tool_use", "id": "t1", "name": "@spectrum/run_query", "input": {"sql": "SELECT COUNT(*) AS N FROM CHARTER.CONTACT_DICTIONARY", "purpose": "Count today's rows"}})
        out({"type": "tool_result", "tool_use_id": "t1", "content": json.dumps({"query_id": "Q-KIRO1", "sql": "SELECT COUNT(*) AS N FROM CHARTER.CONTACT_DICTIONARY", "columns": ["N"], "rows": [[0]], "row_count": 1, "elapsed_ms": 3})})
        out({"type": "tool_use", "id": "t2", "name": "@spectrum/describe_table", "input": {"schema": "CHARTER", "table": "NOPE"}})
        out({"type": "tool_result", "tool_use_id": "t2", "is_error": True, "content": json.dumps({"error": "CHARTER.NOPE was not found"})})
        out({"type": "mystery_event", "x": 1})
        for w in ["**Most likely cause** the feed was header-only [Q-KIRO1]. ", "**What to check next** the arrival log."]:
            out({"type": "text_delta", "text": w})
        out({"type": "result", "status": "success", "metering": {"credits_used": 0.37}, "usage": {"input_tokens": 900, "output_tokens": 120}})
        raise SystemExit(0)
print("plain answer from the fake CLI, no JSON events\nsecond line")
'''


@pytest.fixture(scope="module")
def app_ctx(tmp_path_factory):
    d = tmp_path_factory.mktemp("sodata-kiro")
    os.environ["SO_DATA_DIR"] = str(d)
    fake = d / "kiro-cli"
    fake.write_text(FAKE.replace("__LOG__", str(d / "fake.log")))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    os.environ["SO_KIRO_BIN"] = str(fake)
    os.environ["FAKE_LOG"] = str(d / "fake.log")
    from fastapi.testclient import TestClient
    from app.platform import secrets, store
    from app.copilot import kiro_direct
    store._PATH = None
    secrets.reset_cache()
    kiro_direct.reset_tables_cache()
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
    from app.copilot import claude_direct, kiro_direct, providers
    from app.copilot import router as r, kiro_router
    for m in (claude_direct, kiro_direct, providers, r, kiro_router):
        monkeypatch.setattr(m.wh, "is_demo", lambda: False)


# ---------------------------------------------------------------- models and the Auto routing table (no server needed)
LIVE = [{"id": i, "label": i, "credit_multiplier": None, "context": None, "verified": True}
        for i in ("auto", "claude-haiku-4.5", "claude-sonnet-4.5", "claude-opus-4.6", "claude-opus-4.6-1m")]


@pytest.fixture()
def km():
    from app.copilot import kiro_models
    kiro_models.forget_live("t@x.com")
    kiro_models.remember_live("t@x.com", LIVE)
    yield kiro_models
    kiro_models.forget_live("t@x.com")


def test_parse_models_tolerates_shapes(km):
    assert [m["id"] for m in km.parse_models('["auto", "claude-sonnet-4.5"]')] == ["auto", "claude-sonnet-4.5"]
    got = km.parse_models('banner\n{"models": [{"modelId": "m-1", "credit_multiplier": 0.4, "contextWindow": 200000}, {"name": "bad id!"}, {"id": "m-1"}]}')
    assert got == [{"id": "m-1", "label": "m-1", "credit_multiplier": 0.4, "context": 200000, "verified": True}]
    assert km.parse_models("not json") == [] and km.parse_models("") == []


def test_routing_table_cheapest_adequate_model(km):
    r = lambda **k: km.route(owner="t@x.com", **k)          # noqa: E731
    assert r(intent="lookup")["model"] == "claude-haiku-4.5" and r(intent="followup")["tier"] == "small"
    assert r(intent="changed")["model"] == "claude-sonnet-4.5"
    assert r(intent="why")["model"] == "claude-opus-4.6" and r(intent="report")["tier"] == "strong"
    assert r(intent="")["model"] == "claude-sonnet-4.5"                               # unknown kind -> default tier
    assert r(intent="why", mode="fast")["tier"] == "standard" and r(intent="lookup", mode="fast")["tier"] == "small"    # fast moves down, clamped
    assert r(intent="lookup", mode="deep")["tier"] == "standard" and r(intent="why", mode="deep")["tier"] == "strong"   # deep moves up, clamped
    long = r(intent="lookup", prompt_chars=90000)
    assert long["tier"] == "long" and long["model"] == "claude-opus-4.6-1m"
    assert r(intent="why")["model"] != "claude-opus-4.6-1m"                           # normal tiers do not pick the 1M variant
    assert r(intent="why")["auto"] is True and "why" in r(intent="why")["reason"]


def test_routing_respects_choice_and_falls_back(km):
    pick = km.route(intent="lookup", selected="claude-opus-4.6", owner="t@x.com")
    assert pick == {"model": "claude-opus-4.6", "tier": "chosen", "auto": False, "reason": "You chose this model"}
    gone = km.route(intent="lookup", selected="claude-retired-1", owner="t@x.com")
    assert gone["auto"] and gone["model"] == "claude-haiku-4.5" and "not in Kiro's list" in gone["reason"]
    km.forget_live("t@x.com")                                                         # no live list: the configured fallback ids apply
    assert km.route(intent="lookup", owner="t@x.com")["model"] == "claude-haiku-4.5"
    km.remember_live("t@x.com", [LIVE[0]])                                           # only Auto is listed: no model flag at all, Kiro decides
    nothing = km.route(intent="why", owner="t@x.com")
    assert nothing["model"] == "" and "Kiro's own Auto" in nothing["reason"]


def test_routing_table_is_editable_in_config(tmp_path, monkeypatch, km):
    (tmp_path / "kiro_models.yaml").write_text("routing:\n  intent_tier:\n    lookup: strong\n  long_input_chars: 10\ntiers:\n  strong: {label: S, match: [sonnet], id: ''}\n")
    monkeypatch.setenv("COX_EH_CONFIG_DIR", str(tmp_path))
    km._CFG, km._CFG_MTIME = {}, 0.0
    try:
        assert km.route(intent="lookup", owner="t@x.com")["model"] == "claude-sonnet-4.5"       # the edited table, no code change
        assert km.route(intent="lookup", prompt_chars=11, owner="t@x.com")["tier"] == "long"
        assert km.routing_table()["intent_tier"]["lookup"] == "strong"
    finally:
        monkeypatch.undo()
        km._CFG, km._CFG_MTIME = {}, 0.0
    assert km.routing_table()["intent_tier"]["lookup"] == "small"


# ---------------------------------------------------------------- event mapping from (synthetic) sample output
def _feed(lines):
    from app.copilot import kiro_direct
    m = kiro_direct.Mapper({"env": "DEV"})
    evs = []
    for ln in lines:
        o = kiro_direct.parse_line(ln)
        if o:
            evs += m.feed(o)
    return m, evs


def test_mapper_events_from_synthetic_sample():
    sample = [
        '\x1b[0m{"type": "tool_use", "id": "a", "name": "@spectrum/plan", "input": {"steps": ["one", "two"], "intent": "why"}}',
        '{"type": "tool_result", "tool_use_id": "a", "content": "{\\"ok\\": true}"}',
        '{"type": "tool_use", "id": "b", "name": "@spectrum/run_query", "input": {"sql": "SELECT 1 FROM DUAL", "purpose": "p"}}',
        '{"type": "tool_result", "tool_use_id": "b", "content": [{"type": "text", "text": "{\\"query_id\\": \\"Q-1\\", \\"sql\\": \\"SELECT 1 FROM DUAL\\", \\"columns\\": [\\"X\\"], \\"rows\\": [[1]]}"}]}',
        '{"type": "tool_use", "id": "c", "name": "mcp__spectrum__write_report", "input": {}}',
        '{"type": "tool_result", "tool_use_id": "c", "content": "{\\"report_id\\": \\"RPT-1\\", \\"title\\": \\"T\\", \\"format\\": \\"pdf\\", \\"url\\": \\"/u\\", \\"bytes\\": 5}"}',
        '{"type": "tool_use", "id": "d", "name": "spectrum___describe_table", "input": {}}',
        '{"type": "tool_result", "tool_use_id": "d", "is_error": true, "content": "{\\"error\\": \\"not found\\"}"}',
        '{"type": "something_new", "x": 1}',
        'a plain log line',
        '{"type": "text_delta", "text": "Hello "}', '{"type": "message_delta", "delta": "world"}',
        '{"type": "assistant", "message": {"content": [{"type": "text", "text": "Hello world (full, must not repeat)"}]}}',
        '{"type": "result", "result": "ignored once text exists", "metering": {"credits_used": "0.25"}, "usage": {"inputTokens": 10, "outputTokens": 4}}']
    m, evs = _feed(sample)
    kinds = [e["type"] for e in evs]
    assert kinds[0] == "plan" and evs[0]["steps"] == ["one", "two"] and evs[0]["provider"] == "kiro"
    starts = [e["name"] for e in evs if e["type"] == "tool_start"]
    assert starts == ["run_query", "write_report", "describe_table"]                 # plan is its own event; the server prefix is stripped in every spelling
    q = next(e for e in evs if e["type"] == "tool_result" and e.get("query"))
    assert q["query"]["query_id"] == "Q-1" and q["ok"] and "Q-1" in m.seen
    assert next(e for e in evs if e["type"] == "file")["file"]["report_id"] == "RPT-1"
    bad = next(e for e in evs if e["type"] == "tool_result" and not e["ok"])
    assert bad["error"] == "not found"
    assert "".join(e["delta"] for e in evs if e["type"] == "text") == "Hello world"
    assert m.ignored == 1 and m.usage == {"amount": 0.25, "input_tokens": 10, "output_tokens": 4} and m.final and m.tools == 3


def test_usage_not_reported_is_none_not_zero():
    from app.copilot import kiro_direct
    assert kiro_direct.extract_usage({"type": "result", "usage": {"input_tokens": 5}})["amount"] is None
    assert kiro_direct.extract_usage({"a": {"b": {"credits": 1.5}}})["amount"] == 1.5
    assert kiro_direct.extract_usage({"credits": True})["amount"] is None


# ---------------------------------------------------------------- the key: shape, vault, masking
def test_key_shape_and_scrub():
    from app.copilot import kiro_direct
    assert kiro_direct.validate_shape("  " + KEY + "  ") == KEY
    for bad in ("short", "has space " + "x" * 30, "ksk_" + "é" * 30):
        with pytest.raises(kiro_direct.KiroError):
            kiro_direct.validate_shape(bad)
    assert KEY not in kiro_direct.safe(f"failed for {KEY} and ksk_other123", KEY) and "ksk_…" in kiro_direct.safe("ksk_abc123def")


def test_connect_toggle_model_and_disconnect(app_ctx, monkeypatch, caplog):
    live(monkeypatch)
    app, _ = app_ctx
    c, h = client(app, "editor@cox.com")
    ai = c.get("/api/v1/copilot/ai-provider", headers=h).json()
    assert ai["provider"] == "claude" and ai["kiro_connected"] is False and ai["kiro_installed"] is True
    # cannot switch to Kiro without a key
    assert c.put("/api/v1/copilot/ai-provider", json={"provider": "kiro"}, headers=h).status_code == 400
    assert c.put("/api/v1/copilot/ai-provider", json={"provider": "bogus"}, headers=h).status_code == 422
    assert c.put("/api/v1/copilot/kiro/token", json={"token": "short"}, headers=h).status_code == 422
    assert c.put("/api/v1/copilot/kiro/token", json={"token": "has spaces in the key 1234567890"}, headers=h).status_code == 400
    # a key the (fake) CLI rejects: refused, nothing stored, and the key is not echoed in the error
    badkey = "ksk_" + "A" * 20 + "BAD0"
    r = c.put("/api/v1/copilot/kiro/token", json={"token": badkey}, headers=h)
    assert r.status_code == 400 and badkey not in r.text and "invalid API key" in r.text
    assert c.get("/api/v1/copilot/kiro/status", headers=h).json()["connected"] is False
    with caplog.at_level("DEBUG"):
        ok = c.put("/api/v1/copilot/kiro/token", json={"token": KEY}, headers=h)
    assert ok.status_code == 200, ok.text
    st = ok.json()
    assert st["connected"] and st["hint"] == "…" + KEY[-4:] and KEY not in json.dumps(st) and KEY[:-4] not in json.dumps(st)
    assert st["models"]["source"] == "kiro-cli" and [m["id"] for m in st["models"]["items"]][:2] == ["auto", "claude-haiku-4.5"] and st["models"]["selected"] == "auto"
    # the vault holds ciphertext only (same store as the Claude token)
    from app.platform import store
    row = store.one("SELECT secret_enc, hint, meta FROM so_user_secrets WHERE owner = ? AND kind = 'kiro'", ("editor@cox.com",))
    assert KEY.encode() not in bytes(row["secret_enc"]) and KEY not in str(row["meta"]) and row["hint"] == "…" + KEY[-4:]
    # toggle
    assert c.put("/api/v1/copilot/ai-provider", json={"provider": "kiro"}, headers=h).json()["effective"] == "kiro"
    assert c.get("/api/v1/copilot/budget", headers=h).json()["claude_engine"] == "kiro_direct"
    # model picker: only listed ids, Auto default
    assert c.put("/api/v1/copilot/kiro/model", json={"model": "gpt-not-listed"}, headers=h).status_code == 400
    assert c.put("/api/v1/copilot/kiro/model", json={"model": "claude-opus-4.6"}, headers=h).json()["selected"] == "claude-opus-4.6"
    assert c.put("/api/v1/copilot/kiro/model", json={"model": "auto"}, headers=h).json()["selected"] == "auto"
    assert c.post("/api/v1/copilot/kiro/models/refresh", headers=h).json()["source"] == "kiro-cli"
    rt = c.get("/api/v1/copilot/kiro/routing", headers=h).json()
    assert rt["intent_tier"]["lookup"] == "small" and rt["editable_in"] == "config/kiro_models.yaml"
    # test connection: one tiny prompt on the smallest model, usage labelled (the fake CLI prints plain text and no credits -> not reported)
    t = c.post("/api/v1/copilot/kiro/test", headers=h); assert t.status_code == 200, t.text; t = t.json()
    assert t["ok"] and t["model"] == "claude-haiku-4.5" and t["usage"] == {"unit": "credits", "amount": None}
    # another person sees none of this
    c2, h2 = client(app, "viewer@cox.com")
    assert c2.get("/api/v1/copilot/ai-provider", headers=h2).json()["kiro_connected"] is False
    # disconnect: key deleted, provider falls back to Claude, model list dropped
    gone = c.delete("/api/v1/copilot/kiro/token", headers=h).json()
    assert gone["connected"] is False and gone["provider"] == "claude" and gone["models"]["source"] == "config"
    assert store.one("SELECT 1 AS x FROM so_user_secrets WHERE owner = ? AND kind = 'kiro'", ("editor@cox.com",)) is None
    assert KEY not in caplog.text
    aud = store.rows("SELECT detail FROM so_audit")
    assert not any(KEY in str(a) for a in aud)


# ---------------------------------------------------------------- the run: same event shape as the Claude path
def _ctx(**kw):
    return {"actor": "editor@cox.com", "env": "DEV", "limits": {"max_turns": 12, "time_budget_sec": 60}, "recent_turns": [], "evidence": [{"text": "Run 123 loaded 0 rows", "query_ids": ["Q-1"]}], **kw}


def _run(question, **ctxkw):
    from app.copilot import kiro_direct
    ctx = _ctx(**ctxkw)
    return ctx, list(kiro_direct.run(question, ctx, lambda: False))


def test_run_streams_events_attaches_mcp_and_records_credits(app_ctx, monkeypatch):
    live(monkeypatch)
    from app.platform import secrets, store
    from app.copilot import kiro_direct, kiro_models
    secrets.put("editor@cox.com", "kiro", KEY, account="Kiro API key")
    kiro_models.remember_live("editor@cox.com", LIVE)
    kiro_direct.set_prefs("editor@cox.com", provider="kiro", model="auto")
    open(os.environ["FAKE_LOG"], "w").close()
    ctx, evs = _run("Why did Contact Dictionary load zero rows?", pick={"mode": "auto"})
    types = [e["type"] for e in evs]
    assert types[0] == "route" and "status" in types and types[-1] == "done"
    status = next(e for e in evs if e["type"] == "status")["text"]
    assert "claude-opus-4.6" in status and "why" in status                             # Auto: a why question gets the strong tier
    plan = next(e for e in evs if e["type"] == "plan")
    assert plan["steps"] == ["Check today's run"] and plan["provider"] == "kiro"
    assert [e["name"] for e in evs if e["type"] == "tool_start"] == ["run_query", "describe_table"]
    res = {e["id"]: e for e in evs if e["type"] == "tool_result"}
    assert res["t1"]["query"]["query_id"] == "Q-KIRO1" and res["t2"]["ok"] is False and "NOPE" in res["t2"]["error"]
    assert any(e["type"] == "query" and e["query"]["query_id"] == "Q-SIDE1" for e in evs)    # the tools' side channel, as with Claude
    assert "[Q-KIRO1]" in "".join(e.get("delta", "") for e in evs if e["type"] == "text")
    done = evs[-1]
    assert done["cost_usd"] == 0.0 and done["usage"] == {"input_tokens": 900, "output_tokens": 120}
    assert done["kiro_usage"] == {"unit": "credits", "amount": 0.37, "reported": True, "model": "claude-opus-4.6", "tier": "strong"}
    # the CLI saw: a private agent file with only the Spectrum server, trust limited to it, the model Auto chose, the method on stdin
    seen = [json.loads(x) for x in open(os.environ["FAKE_LOG"]).read().splitlines()]
    assert len(seen) == 1 and seen[0]["tools"] == ["@spectrum"] and seen[0]["model"] == "claude-opus-4.6" and seen[0]["prompt_has_ops"] is True
    assert "--trust-tools=@spectrum" in seen[0]["args"] and "--output-format" in seen[0]["args"]
    # run files are cleaned up
    home = kiro_direct.person_home("editor@cox.com")
    assert os.listdir(os.path.join(home, ".kiro", "agents")) == []
    # usage recorded in Kiro's own unit; the summary does not invent dollars
    u = kiro_direct.usage_summary("editor@cox.com")
    row = next(r for r in u["by_model"] if r["model"] == "claude-opus-4.6")
    assert row["unit"] == "credits" and row["amount"] == pytest.approx(0.37) and u["usd"] is None and "does not convert" in u["note"]
    assert store.one("SELECT COUNT(*) AS n FROM so_kiro_usage WHERE actor = 'editor@cox.com'")["n"] >= 1


def test_deny_list_reaches_the_tool_server_and_user_choice_wins(app_ctx, monkeypatch):
    live(monkeypatch)
    from app.copilot import kiro_direct
    seen_cfg = {}
    real = kiro_direct.write_agent

    def spy(home, name, cfg):
        seen_cfg.update(cfg)
        return real(home, name, cfg)
    monkeypatch.setattr(kiro_direct, "write_agent", spy)
    kiro_direct.set_prefs("editor@cox.com", model="claude-sonnet-4.5")
    _, evs = _run("how many rows are in the contact table today ONLYTEXT?")
    deny = seen_cfg["mcpServers"]["spectrum"]["env"].get("SO_MCP_DENY", "")
    assert "write_report" in deny and "executive_report" in deny                         # no document unless the message asks for one
    assert "claude-sonnet-4.5" in next(e for e in evs if e["type"] == "status")["text"] and "You chose" in next(e for e in evs if e["type"] == "status")["text"]
    # the fake CLI printed plain text and no JSON events: that is the answer, and credits are 'not reported', not zero
    assert "plain answer from the fake CLI" in "".join(e.get("delta", "") for e in evs if e["type"] == "text")
    assert evs[-1]["kiro_usage"]["reported"] is False and evs[-1]["kiro_usage"]["amount"] is None
    kiro_direct.set_prefs("editor@cox.com", model="auto")


def test_no_tools_mode_is_labelled_and_attaches_nothing(app_ctx, monkeypatch):
    live(monkeypatch)
    monkeypatch.setenv("SO_KIRO_TOOLS", "0")
    from app.copilot import kiro_direct
    open(os.environ["FAKE_LOG"], "w").close()
    ctx, evs = _run("explain the evidence")
    seen = json.loads(open(os.environ["FAKE_LOG"]).read().splitlines()[0])
    assert seen["tools"] == [] and "--trust-tools=@spectrum" not in seen["args"] and kiro_direct.status("editor@cox.com")["agent_tools"] is False


def test_failure_never_echoes_the_key(app_ctx, monkeypatch, caplog):
    live(monkeypatch)
    with caplog.at_level("DEBUG"):
        _, evs = _run("BOOM please")
    err = next(e for e in evs if e["type"] == "error")["text"]
    assert KEY not in err and "fatal: request failed" in err and "…" in err
    assert KEY not in json.dumps(evs, default=str) and KEY not in caplog.text
    from app.platform import store
    assert not any(KEY in str(a) for a in store.rows("SELECT detail FROM so_audit"))


def test_chat_end_to_end_with_kiro_selected(app_ctx, monkeypatch):
    live(monkeypatch)
    monkeypatch.setenv("SO_ANALYST_ENGINE", "spectrum")
    app, _ = app_ctx
    from app.copilot import kiro_direct, kiro_models
    kiro_models.remember_live("editor@cox.com", LIVE)
    c, h = client(app, "editor@cox.com")
    assert c.put("/api/v1/copilot/kiro/token", json={"token": KEY}, headers=h).status_code == 200
    assert c.put("/api/v1/copilot/ai-provider", json={"provider": "kiro"}, headers=h).status_code == 200
    evs = []
    with c.stream("POST", "/api/v1/copilot/ask", json={"question": "Why did Contact Dictionary load zero rows?", "context": {"deep": True}}, headers=h) as r:
        for line in r.iter_lines():
            if line.startswith("data:"):
                evs.append(json.loads(line[5:]))
    text = "".join(e.get("delta", "") for e in evs if e.get("type") == "text")
    ans = next(e for e in evs if e.get("type") == "answer")["answer"]
    assert "Kiro is investigating with Spectrum's tools" in text and "Claude is investigating" not in text and "[Q-KIRO1]" in text
    eng = ans["engine"]
    assert eng["provider"] == "kiro" and eng["usage_unit"] == "credits" and eng["usage_amount"] == 0.37 and eng["model"].startswith("claude-")
    assert KEY not in json.dumps(evs)
    # no dollars were charged against the Claude cap, but the usage row exists and says Kiro
    from app.platform import store
    r = store.one("SELECT engine, cost_usd FROM so_llm_usage WHERE actor = 'editor@cox.com' ORDER BY usage_id DESC LIMIT 1")
    assert r["engine"] == "kiro" and r["cost_usd"] == 0.0
    # switching back restores the Claude path
    assert c.put("/api/v1/copilot/ai-provider", json={"provider": "claude"}, headers=h).json()["effective"] == "claude"
    assert c.get("/api/v1/copilot/budget", headers=h).json()["claude_engine"] != "kiro_direct"
    c.delete("/api/v1/copilot/kiro/token", headers=h)


def test_mcp_server_withholds_denied_tools(app_ctx, monkeypatch):
    import asyncio
    from app.copilot import mcp_server
    monkeypatch.setenv("SO_MCP_ACTOR", "editor@cox.com")
    monkeypatch.setenv("SO_MCP_ENV", "DEV")
    names = {t.name for t in asyncio.run(mcp_server.build_server().list_tools())}
    assert {"run_query", "write_report"} <= names
    monkeypatch.setenv("SO_MCP_DENY", "write_report, executive_report")
    names = {t.name for t in asyncio.run(mcp_server.build_server().list_tools())}
    assert "run_query" in names and "write_report" not in names and "executive_report" not in names
