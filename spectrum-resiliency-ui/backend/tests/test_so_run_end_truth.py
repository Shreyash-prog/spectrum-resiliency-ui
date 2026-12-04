"""Every way a run can end is recorded and said once, in plain words.

Real server: two long runs showed 'Claude sonnet - 0 tokens' and the month meter did not move because the run crashed before usage was saved; the final
text read '_Claude stopped: Unexpected error running Claude: FileNotFoundError_- Billing_GP_...xlsx' (the error glued to the answer's file list)."""
import json
import os
import stat
import sys

import pytest

PW = "Spectrum!Demo2026"
os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"


@pytest.fixture(scope="module")
def app_ctx(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-runend"))
    from fastapi.testclient import TestClient
    from app.platform import store
    store._PATH = None
    from app.unified import app
    with TestClient(app) as c:
        yield app, c


class Engine:
    """Stands in for the Data Analysis Agent engine: emits what `script` says, then (optionally) raises."""
    name = "claude_cli"

    def __init__(self):
        self.script, self.boom, self.calls = [], None, []

    def available(self, email):
        return None

    def describe(self):
        return "fake"

    def answer(self, question, ctx, cancelled):
        self.calls.append({"q": question, "limits": ctx.get("limits")})
        for ev in self.script:
            yield ev
        if self.boom:
            raise self.boom


@pytest.fixture()
def eng(monkeypatch, app_ctx):
    from app.copilot import providers
    from app.platform import store
    store.exec_("DELETE FROM so_llm_usage")
    store.exec_("DELETE FROM so_llm_cache")
    e = Engine()
    monkeypatch.setitem(providers._PROVIDERS, "claude_cli", e)
    monkeypatch.setenv("SO_CLAUDE_MONTHLY_BUDGET_USD", "25")
    return e


def client(app, email="admin@cox.com"):
    from fastapi.testclient import TestClient
    c = TestClient(app)
    h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
    assert c.post("/api/v1/auth/login", json={"email": email, "password": PW}, headers=h).status_code == 200
    h["X-CSRF-Token"] = c.cookies.get("so_csrf")
    return c, h


def ask(c, h, q, ctx=None):
    evs = []
    with c.stream("POST", "/api/v1/copilot/ask", json={"question": q, "context": ctx or {}}, headers=h) as r:
        assert r.status_code == 200
        for line in r.iter_lines():
            if line.startswith("data: "):
                evs.append(json.loads(line[6:]))
    return evs, "".join(e.get("delta", "") for e in evs if e["type"] == "text")


def last_row():
    from app.platform import store
    return store.one("SELECT * FROM so_llm_usage WHERE engine = 'claude' ORDER BY usage_id DESC LIMIT 1")


Q = "What seasonal pattern do weekend volumes follow across regions?"
USAGE = {"input_tokens": 41000, "output_tokens": 2600, "cache_read_input_tokens": 300000}


def test_an_error_after_usage_was_seen_records_the_real_tokens_and_shows_them_on_the_answer(app_ctx, eng):
    eng.script = [{"type": "text", "delta": "Files are in the answer:\n\n- Billing_GP_Third_Pass.xlsx\n"}, {"type": "usage", "usage": USAGE, "cost_usd": None, "reason": "error"},
                  {"type": "error", "text": "The run stopped because a working folder on the server was missing. What was found so far is kept; ask again to finish (the folder is recreated)."}]
    c, h = client(app_ctx[0])
    evs, text = ask(c, h, Q)
    ans = next(e for e in evs if e["type"] == "answer")["answer"]
    assert ans["engine"]["used"] == "claude" and ans["engine"]["tokens"]["input_tokens"] == 41000 and ans["engine"]["ended"] == "error" and "estimated" not in ans["engine"]
    row = last_row()
    assert row["input_tokens"] == 41000 and row["output_tokens"] == 2600 and row["cache_read_tokens"] == 300000 and row["route"].endswith("(error)")
    assert row["cost_usd"] > 0 and "stopped early; usage from the stream" in row["reason"]              # priced from the real tokens: the month meter moves
    # the error: once, on a line of its own, in plain words, never glued to the file list
    assert text.count("working folder on the server was missing") == 1 and "FileNotFoundError" not in text and "Unexpected error" not in text
    line = next(ln for ln in text.split("\n") if "working folder" in ln)
    assert line.startswith("_The run stopped because") and line.endswith("_")
    i = text.index(line)
    assert text[:i].endswith("\n\n") and text[i + len(line):].startswith("\n\n")
    assert "- Billing_GP_Third_Pass.xlsx\n" in text and "_- " not in text
    stopped = [e for e in evs if e["type"] == "stopped"]
    assert len(stopped) == 1 and stopped[0]["reason"] == "error" and not [e for e in evs if e["type"] == "error"]
    assert [e["type"] for e in evs[-2:]] == ["done", "end"]                                           # the stream still ends properly


def test_an_exception_in_the_engine_is_recorded_too_and_never_shows_its_name(app_ctx, eng):
    eng.script = [{"type": "text", "delta": "Partial findings."}, {"type": "usage", "usage": USAGE, "cost_usd": 0.31, "reason": "live"}]
    eng.boom = FileNotFoundError(2, "No such file", "/data/u2/work")
    c, h = client(app_ctx[0])
    evs, text = ask(c, h, Q + " second")
    row = last_row()
    assert row["input_tokens"] == 41000 and abs(row["cost_usd"] - 0.31) < 1e-6 and row["route"].endswith("(error)")
    assert "FileNotFoundError" not in text and "/data/u2" not in text and "working folder on the server was missing" in text
    ans = next(e for e in evs if e["type"] == "answer")["answer"]
    assert ans["engine"]["tokens"]["output_tokens"] == 2600 and ans["engine"]["ended"] == "error"


def test_a_run_that_never_reported_usage_is_estimated_from_the_reservation_and_labelled(app_ctx, eng):
    eng.script = [{"type": "error", "text": "Claude Code reported an error: the process exited early"}]
    c, h = client(app_ctx[0])
    evs, text = ask(c, h, Q + " third")
    row = last_row()
    assert row["cost_usd"] > 0 and row["input_tokens"] is None and "cost estimated" in row["reason"] and row["route"].endswith("(error)")
    ans = next(e for e in evs if e["type"] == "answer")["answer"]
    assert ans["engine"]["estimated"] is True and ans["engine"]["ended"] == "error"
    assert text.count("Claude Code reported an error") == 1 and "Claude stopped: Claude Code" not in text


def test_a_done_with_stream_usage_after_a_stop_is_recorded_as_stopped(app_ctx, eng):
    eng.script = [{"type": "text", "delta": "So far."}, {"type": "done", "cost_usd": 0.0, "usage": USAGE, "ended": "stopped", "usage_from_stream": True}]
    c, h = client(app_ctx[0])
    evs, _ = ask(c, h, Q + " fourth")
    row = last_row()
    assert row["input_tokens"] == 41000 and row["cost_usd"] > 0 and row["route"].endswith("(stopped)")


def test_a_clean_run_is_recorded_exactly_as_before(app_ctx, eng):
    eng.script = [{"type": "text", "delta": "Deeper analysis."}, {"type": "done", "cost_usd": 0.2, "usage": {"input_tokens": 1200, "output_tokens": 300}}]
    c, h = client(app_ctx[0])
    evs, _ = ask(c, h, Q + " fifth")
    row = last_row()
    assert row["cost_usd"] == 0.2 and row["route"] in ("claude:fast", "claude:deep", "claude:standard") and "(" not in row["route"]
    assert not [e for e in evs if e["type"] == "stopped"]


def test_the_bridge_sends_the_held_tail_of_the_answer_before_the_error(monkeypatch):
    """The cause of '..._Claude stopped: ..._- Billing_GP.xlsx': the last, unfinished line of the answer was held back and sent after the error."""
    from app.daa_bridge import engine, runtime
    from daa import claude_runner

    class T:
        env, db, code = "DEV", "EDW", "DEV/EDW"

    def fake_run(*a, **k):
        yield {"type": "text", "delta": "Files are in the answer:\n\n- Billing_GP_Third_Pass.xlsx"}            # no newline yet: the scrubber holds this line
        yield {"type": "usage", "usage": {"input_tokens": 5}, "cost_usd": None, "reason": "error"}
        yield {"type": "error", "text": "The run stopped because a working folder on the server was missing."}
    monkeypatch.setattr(runtime, "install", lambda: None)
    monkeypatch.setattr(runtime, "provision_user", lambda *a: 2)
    monkeypatch.setattr(runtime, "target_for", lambda *a: T)
    monkeypatch.setattr(runtime, "conversation_for", lambda *a: {"conversation_id": 9, "claude_session_id": None})
    monkeypatch.setattr(runtime, "conversation_has_document", lambda *a: False)
    monkeypatch.setattr(runtime, "cleanup_configs", lambda *a: None)
    monkeypatch.setattr(claude_runner, "run_question", fake_run)
    monkeypatch.setattr(claude_runner, "cancel_flag", lambda u, c: os.devnull + ".none")
    out = list(engine.run("why did the load drop?", {"actor": "u@cox.com", "env": "DEV", "conversation_id": 1}, lambda: False))
    kinds = [e["type"] for e in out]
    last_text = max(i for i, k in enumerate(kinds) if k == "text")
    assert last_text < kinds.index("error") and "Billing_GP_Third_Pass.xlsx" in "".join(e.get("delta", "") for e in out if e["type"] == "text")
    assert any(e["type"] == "usage" and e["usage"] == {"input_tokens": 5} for e in out)


def test_stop_line_is_one_paragraph_and_does_not_repeat_the_engine_name():
    from app.copilot import providers
    evs = list(providers.stop_line("Claude Code reported an error: rate limited"))
    assert evs[0] == {"type": "text", "delta": "\n\n_Claude Code reported an error: rate limited_\n\n"} and evs[1]["type"] == "stopped"
    assert list(providers.stop_line("rate limited", "Kiro"))[0]["delta"] == "\n\n_Kiro stopped: rate limited_\n\n"


def test_the_run_manager_ends_a_crashed_run_with_a_plain_terminal_error(tmp_path, monkeypatch):
    from daa import runs

    def factory():
        yield {"type": "text", "delta": "x"}
        raise FileNotFoundError("gone")
    monkeypatch.setattr(runs, "_run_dir", lambda uid: tmp_path)
    m = runs.RunManager()
    run = m.start(1, 77, "q", factory)
    evs = [e for e in m.attach(run, 0, keepalive_sec=0.2) if e.get("type") != "ping"]
    assert evs[-1]["type"] == "error" and evs[-1]["terminal"] is True and "FileNotFoundError" not in evs[-1]["text"] and "working folder" in evs[-1]["text"]


# ---------------------------------------------------------------- Spectrum's own Claude agent: a fake CLI that reports usage, then dies

FAKE = r'''#!/usr/bin/env python3
import json, sys
sys.stdin.read()
def out(d): print(json.dumps(d), flush=True)
out({"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 3000, "output_tokens": 90, "cache_read_input_tokens": 12000},
                                       "content": [{"type": "tool_use", "id": "t1", "name": "mcp__spectrum__run_query", "input": {"sql": "SELECT 1", "purpose": "count"}}]}})
out({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Half an answer"}}})
sys.exit(9)
'''


def test_spectrums_claude_agent_reports_stream_usage_when_the_cli_dies(tmp_path, monkeypatch):
    import subprocess
    import time
    from app.copilot import claude_direct
    fake = tmp_path / "claude"
    fake.write_text(FAKE.replace("#!/usr/bin/env python3", f"#!{sys.executable}"))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(claude_direct.store, "audit", lambda *a, **k: None)
    proc = subprocess.Popen([str(fake)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    ctx = {"actor": "u@cox.com", "env": "DEV", "limits": {"time_budget_sec": 30}}
    evs = list(claude_direct._stream(proc, "Q", ctx, "sonnet", lambda: False, True, time.time()))
    done = evs[-1]
    assert done["type"] == "done" and done["usage"] == {"input_tokens": 3000, "output_tokens": 90, "cache_read_input_tokens": 12000} and done["usage_from_stream"] is True
    assert ctx["_usage"]["input_tokens"] == 3000                                                 # also left for a caller that never sees `done`
    closed = [e for e in evs if e["type"] == "tool_result"]
    assert closed and closed[0]["interrupted"] is True and closed[0]["ok"] is False             # the open step is closed as interrupted


# ---------------------------------------------------------------- the free checks, and Fast limits enforced in code

def test_the_checks_flag_an_invented_figure_a_bad_chart_and_a_false_file_claim():
    from app.copilot import answer_checks
    q = [{"query_id": "Q-1", "columns": ["REGION", "ROWS_LOADED"], "rows": [["East", 120450], ["West", 98210]], "row_count": 2}]
    ok = answer_checks.run("East loaded 120,450 rows and West 98,210 (Q-1).", queries=q)
    assert not ok
    bad = answer_checks.run("East loaded 777,123 rows, West 555,001 and North 431,999 in total.", queries=q,
                            charts=[{"kind": "bar", "title": "Rows", "x": ["East", "West"], "series": [{"name": "rows", "data": [1]}]}])
    codes = {f["code"] for f in bad}
    assert {"number_unsupported", "figures_untraceable", "chart_data_mismatch"} <= codes and answer_checks.blocking(bad)
    assert not answer_checks.run("East loaded 777,123 rows.", queries=q, numbers=[777123.0])           # a number a tool result showed the model is traceable
    ev = answer_checks.event(bad, "kiro")
    assert ev["type"] == "findings" and ev["engine"] == "kiro" and ev["items"][0]["severity"] == "block"
    assert answer_checks.event([], "kiro") is None
    assert "Must fix:" in answer_checks.repair_prompt("q", "draft", bad) and "[numbers]" in answer_checks.repair_prompt("q", "draft", bad)


def test_thinking_off_turns_the_checks_off(monkeypatch):
    from app.copilot import answer_checks
    assert answer_checks.enabled({"thinking": "check"}) and answer_checks.enabled({"thinking": "deep"}) and not answer_checks.enabled({"thinking": "off"})
    monkeypatch.setenv("SO_DAA_THINKING", "off")
    assert not answer_checks.enabled({})


def test_findings_are_shown_and_a_repair_runs_once_only_when_deep_was_chosen():
    from app.copilot import providers
    q = [{"query_id": "Q-1", "columns": ["N"], "rows": [[120450]], "row_count": 1}]
    text = "East loaded 777,123 rows, West 555,001 and North 431,999 in total."
    runs = []

    def again(prompt):
        runs.append(prompt)
        yield {"type": "text", "delta": "East loaded 120,450 rows (Q-1)."}
    base = dict(queries=q, numbers=[], charts=[], files=[], engine="kiro", failed=False, again=again, cost_word="Kiro credits", cancelled=lambda: False)
    ctx = {"actor": "u@cox.com", "thinking": "check"}
    auto = list(providers.checked_answer(text, "q", ctx, {"mode": "deep", "asked": "auto"}, **base))
    assert not runs and [e["type"] for e in auto] == ["findings"] and any(i["severity"] == "block" for i in auto[0]["items"])      # Auto chose Deep: report only
    deep = list(providers.checked_answer(text, "q", ctx, {"mode": "deep", "asked": "deep"}, **base))
    assert len(runs) == 1 and "Must fix:" in runs[0]
    status = next(e for e in deep if e["type"] == "status")
    assert "one repair pass" in status["text"] and "extra Kiro credits" in status["text"]
    f = deep[-1]
    assert f["type"] == "findings" and f["repaired"] is True and all(i.get("fixed") for i in f["items"])
    assert list(providers.checked_answer(text, "q", {"actor": "u", "thinking": "off"}, {"mode": "deep", "asked": "deep"}, **base)) == [] and len(runs) == 1


def test_fast_means_the_same_numbers_for_every_engine_and_reaches_the_tool_server(monkeypatch, tmp_path):
    from app.copilot import kiro_cli, mcp_server, modes
    assert modes.fast_limits() == {"max_turns": 8, "time_budget_sec": 240}
    assert modes.apply({"max_turns": 30, "time_budget_sec": 600, "model": "sonnet"}, {"mode": "fast", "model": "sonnet"})["max_turns"] == 8
    deep = modes.apply({"max_turns": 30, "time_budget_sec": 600, "model": "sonnet"}, {"mode": "deep", "model": "sonnet"})
    assert deep["max_turns"] == 30 and deep["time_budget_sec"] == 600                                   # Deep and Auto-as-Deep are unchanged
    seen = {}

    def fake_cfg(actor, env, connection, **kw):
        seen.update(kw)
        return {"mcpServers": {mcp_server.SERVER_NAME: {"command": "python", "args": [], "cwd": "/x", "env": {"SO_MCP_MAX_CALLS": str(kw.get("max_calls")), "SO_MCP_BUDGET_SEC": str(kw.get("budget_sec"))}}}}
    monkeypatch.setattr(mcp_server, "mcp_config", fake_cfg)
    ctx = {"actor": "u@cox.com", "env": "DEV", "route": {"intent": "lookup", "build_document": False}}
    t = kiro_cli.build_tools({**ctx, "limits": modes.fast_limits()})
    assert seen["max_calls"] == 8 and seen["budget_sec"] == 240
    assert t["config"]["mcpServers"][mcp_server.SERVER_NAME]["env"]["SO_MCP_MAX_CALLS"] == "8"
    kiro_cli.build_tools({**ctx, "limits": {"max_turns": kiro_cli.max_calls(), "time_budget_sec": kiro_cli.run_timeout()}})
    assert seen["max_calls"] == kiro_cli.max_calls() and seen["budget_sec"] == kiro_cli.run_timeout()   # Auto / Deep: the configured budget
    kiro_cli.build_tools(ctx)
    assert seen["max_calls"] == kiro_cli.max_calls()


def test_the_tool_server_config_carries_the_fast_budget_for_spectrums_claude_agent():
    from app.copilot import mcp_server, modes
    fl = modes.fast_limits()
    env = mcp_server.mcp_config("u@cox.com", "DEV", None, max_calls=fl["max_turns"], budget_sec=fl["time_budget_sec"])["mcpServers"][mcp_server.SERVER_NAME]["env"]
    assert env["SO_MCP_MAX_CALLS"] == "8" and env["SO_MCP_BUDGET_SEC"] == "240"
