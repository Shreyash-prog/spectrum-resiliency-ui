"""End-to-end runner behaviour with a fake `claude` binary: keep-alive pings, cancel, idle timeout,
partial answers kept with charts, and query results loaded from the files the MCP server writes."""
import json
import os
import pathlib
import stat
import time

import pytest

from daa import claude_runner, queries, vault
from conftest import make_config

FAKE = r'''#!/usr/bin/env python3
import json, os, sys, time
try:
    mode = open(os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "fake_mode")).read().strip()
except OSError:
    mode = "ok"
def out(d): print(json.dumps(d), flush=True)
out({"type": "system", "subtype": "init", "session_id": "sess-1", "mcp_servers": [{"name": "oracle", "status": "connected"}]})
out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "mcp__oracle__run_query", "input": {"sql": "SELECT 1", "purpose": "p1"}}]}})
out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": '{"query_id": 77, "columns": ["X"], "rows": [[1]], "row_count": 1, "truncated": false, "elapsed_ms": 3, "sql": "SELECT 1", "purpose": "p1", "status": "OK"}... [truncated]'}]}})
out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t2", "name": "mcp__oracle__render_chart", "input": {}}]}})
out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t2", "content": json.dumps({"ok": True, "chart": {"type": "bar", "title": "T", "labels": ["a"], "series": [{"name": "s", "values": [1]}]}})}]}})
if mode == "hang":
    time.sleep(30)
out({"type": "assistant", "message": {"content": [{"type": "text", "text": "Answer text."}]}})
out({"type": "result", "subtype": "success", "is_error": False, "session_id": "sess-1", "usage": {"input_tokens": 10, "output_tokens": 5}, "total_cost_usd": 0.01, "result": "Answer text."})
'''


@pytest.fixture
def rig(tmp_path, monkeypatch):
    cfg = make_config(tmp_path, keepalive_sec=1, idle_timeout_sec=3, question_timeout_sec=60)
    fake = tmp_path / "claude"
    fake.write_text(FAKE)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    cfg.settings.claude_bin = str(fake)
    saved = []
    monkeypatch.setattr(vault, "load_token", lambda uid: "sk-ant-oat01-" + "x" * 40)
    monkeypatch.setattr(vault, "mark_token_ok", lambda uid: None)
    monkeypatch.setattr(claude_runner, "check_daily_budget", lambda uid: None)
    monkeypatch.setattr(claude_runner, "build_append_prompt", lambda t, sw="": "PROMPT")
    monkeypatch.setattr(claude_runner, "_save_message", lambda *a, **k: saved.append((a, k)) or len(saved))
    monkeypatch.setattr(claude_runner, "_maybe_title", lambda c, q, **kw: None)
    monkeypatch.setattr(claude_runner, "_compose_prompt", lambda *a, **k: "Q")

    class FakeCtx:
        def __enter__(self): return object()
        def __exit__(self, *a): return False
    from daa import db
    monkeypatch.setattr(db, "app_conn", lambda: FakeCtx())
    monkeypatch.setattr(db, "execute", lambda c, s, p=None: 1)
    # the MCP server would have written this file for query 77
    queries.save_result(1, 5, 77, cfg.target("UAT", "EDW"),
                        type("QR", (), {"sql": "SELECT 1", "status": "OK", "error": None, "columns": ["X"], "rows": [[1]],
                                        "row_count": 1, "truncated": False, "elapsed_ms": 3})(), "p1")
    return cfg, saved


def run(mode):
    cfg = claude_runner.get_config()
    (pathlib.Path(cfg.settings.claude_bin).parent / "fake_mode").write_text(mode)
    return list(claude_runner.run_question(1, 5, cfg.target("UAT", "EDW"), "q", None))


def test_success_loads_query_rows_from_file_and_keeps_chart(rig):
    cfg, saved = rig
    events = run("ok")
    types = [e["type"] for e in events]
    assert "done" in types and not events[-1].get("partial")
    q = next(e for e in events if e["type"] == "tool_result" and e.get("query"))["query"]
    assert q["rows"] == [[1]] and q["query_id"] == 77        # from the file, despite the truncated relay
    assert any(e.get("chart") for e in events)
    blocks = saved[-1][0][4]
    assert [b["type"] for b in blocks] == ["text", "chart"]


def test_idle_timeout_keeps_partial_results(rig):
    cfg, saved = rig
    t0 = time.monotonic()
    events = run("hang")
    assert time.monotonic() - t0 < 20                          # stopped by idle timeout, not by the 30 s sleep
    assert any(e["type"] == "ping" for e in events)            # keep-alives were sent while waiting
    done = events[-1]
    assert done["type"] == "done" and done["partial"] is True
    blocks = saved[-1][0][4]
    assert any(b["type"] == "chart" for b in blocks) and "incomplete" in blocks[0]["text"]


def test_cancel_request_stops_run(rig, monkeypatch):
    cfg, saved = rig
    import threading
    def cancel_soon():
        time.sleep(1.5)
        claude_runner.request_cancel(1, 5)
    threading.Thread(target=cancel_soon, daemon=True).start()
    t0 = time.monotonic()
    events = run("hang")
    assert time.monotonic() - t0 < 10
    assert any("your request" in e.get("text", "") for e in events if e["type"] == "status")
    assert events[-1]["type"] == "done" and events[-1]["partial"]
