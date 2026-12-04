"""Jira search results stay small and useful; a tool can never end the tool server; Jira reads count as evidence queries."""
import json
import os
import sys
import time

import pytest

os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")
from app.copilot import mcp_server as m  # noqa: E402
from app.jira import compact  # noqa: E402


class _Res:
    def __init__(self, n, total):
        self.query_id, self.sql, self.source, self.tables, self.env = "J-abc123", 'JQL: text ~ "HUB_CLLI"', "Jira (jira.example.com)", ["JIRA"], "DEV"
        self.elapsed_ms, self.retrieved_at, self.purpose = 812, time.time(), "Search Jira"
        issues = [{"key": f"DATA-{i}", "summary": ("Premises load failed on partition %d " % i) * 12, "status": "Open", "assignee": "Pat", "priority": "High", "type": "Bug",
                   "created": "2026-11-01T10:00:00.000-0500", "updated": "2026-11-06T10:10:00.000-0500", "resolution": "", "labels": ["x"] * 30,
                   "components": ["a"] * 20, "description": "d" * 4000} for i in range(n)]
        self.jira = {"total": total, "issues": issues}


def test_551_issue_search_is_compact_and_pageable():
    env = compact.compact_search(_Res(50, 551), 'text ~ "HUB_CLLI"', 0, "https://jira.example.com/browse/")
    text = json.dumps(env)
    assert len(text) <= compact.MAX_CHARS + 200
    assert env["total"] == 551 and env["shown"] == len(env["issues"]) >= 15 and env["truncated"] is True
    assert env["next_start_at"] == env["shown"] and "start_at" in env["note"]
    assert set(env["issues"][0]) >= {"key", "summary", "status", "assignee", "priority", "type", "created", "updated", "resolution", "url"}
    assert "description" not in env["issues"][0] and "labels" not in env["issues"][0]
    assert len(env["issues"][0]["summary"]) <= 160 and env["issues"][0]["created"] == "2026-11-01"
    assert env["query_id"].startswith("J-") and env["columns"]            # so it is recorded as a query


def test_a_small_result_is_not_marked_truncated():
    env = compact.compact_search(_Res(3, 3), "project = DATA", 0, "")
    assert env["shown"] == 3 and env["truncated"] is False and env["next_start_at"] is None and "hint" not in env


def test_broad_text_queries_get_a_hint_and_narrow_ones_do_not():
    assert "Broad query" in compact.broad_hint('text ~ "HUB_CLLI"')
    assert compact.broad_hint('text ~ "HIVE_CANNOT_OPEN_SPLIT" AND text ~ "docsis_topology" AND updated >= -30d ORDER BY updated DESC') is None
    assert compact.broad_hint('project = DATA AND text ~ "x"') is None
    assert "too many" in compact.broad_hint("project = DATA", 551)


def test_any_oversize_tool_result_is_trimmed_not_dropped():
    big = {"query_id": "Q-1", "columns": ["A"], "items": [{"k": i, "v": "x" * 300} for i in range(400)], "other": {"keep": 1}}
    out = json.loads(m.to_json(big))
    assert len(json.dumps(out)) <= m.MAX_CHARS + 400
    assert out["truncated"] is True and out["other"] == {"keep": 1} and 0 < len(out["items"]) < 400
    assert "showing" in out["note"] and "of 400" in out["note"]


def test_a_tool_that_raises_or_exits_returns_an_error_and_the_process_survives():
    def boom():
        raise RuntimeError("ORA-12541: no listener")

    def quits():
        raise SystemExit("bye")

    def fine():
        return json.dumps({"ok": True})
    for f in (boom, quits):
        out = json.loads(m.robust(f)())
        assert out["error"] and out["recoverable"] is True
    assert json.loads(m.robust(fine)()) == {"ok": True}
    assert "stopped" in m._safe(quits)["error"]


def test_a_tool_that_hangs_is_stopped_waiting_for(monkeypatch):
    monkeypatch.setenv("SO_MCP_TOOL_TIMEOUT", "0.3")

    def slow():
        time.sleep(2)
        return "{}"
    t0 = time.time()
    out = json.loads(m.robust(slow)())
    assert time.time() - t0 < 1.5 and "longer than" in out["error"]


def test_the_robust_wrapper_keeps_the_signature_the_server_reads():
    import inspect

    def t(jql: str, purpose: str = "", max_results: int = 25, start_at: int = 0) -> str:
        return "{}"
    assert list(inspect.signature(m.robust(t)).parameters) == ["jql", "purpose", "max_results", "start_at"]


def test_the_dao_runner_hands_over_jira_queries_and_disconnects():
    from app.daa_bridge import engine

    class T:
        env, db, code = "DEV", "EDW", "DEV/EDW"
    state = {}
    q = {"query_id": "J-1", "sql": "JQL: x", "columns": ["KEY"], "row_count": 25, "total": 551, "elapsed_ms": 9, "source": "Jira (x)", "tables": ["JIRA"], "purpose": "Search Jira"}
    outs = list(engine.map_event({"type": "tool_result", "id": "1", "name": "jira_search", "ok": True, "external_query": q}, T(), state))
    card = [o for o in outs if o.get("type") == "tool_result"][0]["query"]
    assert card["query_id"] == "J-1" and card["total"] == 551 and card["source"] == "Jira (x)" and len(state["queries"]) == 1
    outs = list(engine.map_event({"type": "tool_result", "id": "2", "name": "jira_search", "ok": False, "error": "MCP error -32000: Connection closed", "mcp_down": True}, T(), state))
    assert any(o.get("code") == "tools_disconnected" for o in outs) and state["mcp_down"] is True


def test_the_runner_recognises_a_dead_tool_server():
    from daa import claude_runner as cr
    for text in ("MCP error -32000: Connection closed", "The tools were disconnected", "server disconnected"):
        assert cr._MCP_DOWN_RX.search(text)
    assert not cr._MCP_DOWN_RX.search("ORA-00942: table or view does not exist")


def test_the_new_skill_is_in_the_registry():
    from app.copilot import skills
    r = skills.load("jira-triage-search")
    assert r["ok"] and "AND" in r["skill"] and "never" in r["skill"].lower()
