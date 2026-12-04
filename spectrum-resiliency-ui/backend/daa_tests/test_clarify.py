"""v5.2 hardening: clarification questions (ask_user tool, panel flow, resume with answers), discrepancy checks with
hard stops, and tool calls that never return (never a 'Running' card after the run ends)."""
import asyncio
import json
import os
import pathlib
import stat
import threading
import time

import pytest

from daa import clarify, claude_runner, db, documents, intake, mcp_server, playbooks, queries, vault
from conftest import make_config
from test_engine import env  # noqa: F401


# --------------------------------------------------------------------------- normalise / store / answer --
def test_normalize_and_answer_roundtrip(tmp_path):
    make_config(tmp_path)
    raw = json.dumps([
        {"id": "win", "question": "Which date defines the daily window?", "why": "counts differ", "recommendation": "snapshot_dt",
         "options": ["snapshot_dt = job-control date", {"text": "time_key last 3 days", "recommended": True}, "both"]},
        {"question": "Anything else I should know about the labor lookup?"},          # no options -> open question
        "short",
        {"question": "Exclude test accounts?", "options": ["Yes", "No"], "recommended": "A", "allow_other": False},
    ])
    n = clarify.normalize(raw)
    assert [q["id"] for q in n["questions"]] == ["win", "q4"] and len(n["open"]) == 1 and n["errors"] == ["question 3 has no text"]
    assert n["questions"][0]["options"][1]["recommended"] and n["questions"][0]["options"][0]["key"] == "A"
    assert n["questions"][1]["options"][0]["recommended"] and n["questions"][1]["allow_other"] is False
    sid = clarify.set_id_for(n["questions"])
    assert sid == clarify.set_id_for(json.loads(json.dumps(n["questions"])))          # deterministic across processes
    qset = clarify.post(1, 5, n["questions"], source="claude")
    assert qset["set_id"] == sid and qset["status"] == "pending" and clarify.pending(1, 5)["set_id"] == sid
    assert clarify.post(1, 5, n["questions"])["created_at"] == qset["created_at"]        # reused, not duplicated
    assert clarify.wait_for_answers(1, 5, sid, 0.2) is None
    ans = clarify.answer(1, 5, sid, [{"id": "win", "choice": ["b"]}, {"id": "q4", "choice": ["Z"], "other": "depends on the run"}, {"id": "nope", "choice": ["A"]}])
    assert ans["status"] == "answered" and ans["answers"][0]["texts"] == ["time_key last 3 days"]
    assert ans["answers"][1] == {"id": "q4", "choice": [], "texts": [], "other": "depends on the run"}
    assert "time_key last 3 days" in clarify.answers_text(ans) and "other: depends on the run" in clarify.answers_text(ans)
    assert clarify.pending(1, 5) is None
    assert clarify.recommended_answers(qset)[0]["choice"] == ["B"]
    skipped = clarify.answer(1, 5, sid, [], skipped=True)
    assert skipped["status"] == "skipped" and "no answers given" in clarify.answers_text(skipped)
    assert clarify.answer(1, 5, "deadbeef", []) is None
    assert "questions is not valid JSON" in clarify.normalize("{nope")["errors"][0]
    assert clarify.normalize({"questions": [{"question": "A question with options?", "options": ["x", "y"]}]})["questions"][0]["id"] == "q1"


def test_no_questions_phrases():
    yes = ["don't ask me any questions, just analyze it", "no questions please", "use your own judgement", "just do it",
           "make reasonable assumptions and proceed", "do not ask for clarification", "proceed without asking"]
    no = ["how many questions were logged yesterday?", "which tables ask for a review", "what is the question count by region"]
    assert all(clarify.no_questions_requested(t) for t in yes), [t for t in yes if not clarify.no_questions_requested(t)]
    assert not any(clarify.no_questions_requested(t) for t in no), [t for t in no if clarify.no_questions_requested(t)]


# --------------------------------------------------------------------------- discrepancies --
def test_discrepancies(env):  # noqa: F811
    t = env.target("UAT", "EDW")
    base = {"no_questions": False, "formats": [], "no_files": False, "chart_types": [], "counts": {}, "tables_named": []}
    # attachment mentioned, nothing attached anywhere -> stop with an MCQ that carries actions
    d = clarify.discrepancies("Using the attached zip, how does the CR affect downstream tables?", [], [], base, ["change_impact"], t, [])
    assert d[0]["code"] == "attachment_missing" and d[0]["severity"] == "stop"
    acts = [o["action"]["type"] for o in d[0]["question"]["options"]]
    assert acts == ["attach", "resend", "cancel"] and d[0]["question"]["options"][0]["recommended"]
    # ... but with documents earlier in the conversation it is only a note
    d2 = clarify.discrepancies("as per the attached mapping document, list the rules", [], [{"file_name": "m.xlsx", "mime_type": "x"}], base, ["explain"], t, [])
    assert [x["code"] for x in d2] == ["attachment_earlier"] and d2[0]["severity"] == "note"
    # no-questions mode never stops for a non-document task
    noq = {**base, "no_questions": True}
    d3 = clarify.discrepancies("see attached, how many rows?", [], [], noq, ["lookup"], t, [])
    assert d3[0]["severity"] == "note"
    # type and count mismatch
    docs = [{"file_name": "notes.docx", "mime_type": "application/x", "status": "READY"}]
    d4 = clarify.discrepancies("compare both excel files attached", docs, docs, base, ["compare"], t, [])
    assert {x["code"] for x in d4} == {"attachment_type", "attachment_count"}
    # unreadable documents -> stop (note in no-questions mode)
    bad = [{"file_name": "scan.pdf", "mime_type": "application/pdf", "status": "FAILED"}]
    assert clarify.discrepancies("summarise the attached pdf", bad, bad, base, ["explain"], t, [])[0]["severity"] == "stop"
    assert clarify.discrepancies("summarise the attached pdf", bad, bad, noq, ["explain"], t, [])[0]["severity"] == "note"
    # environment named differs from the selected one -> stop with a switch option (DEV/EDW exists in the config)
    d5 = clarify.discrepancies("how many rows in sales_performance in dev edw?", [], [], base, ["lookup"], t, [])
    e = next(x for x in d5 if x["code"] == "env_mismatch")
    assert e["severity"] == "stop" and e["question"]["options"][0]["action"] == {"type": "resend", "env": "DEV", "db": "EDW"}
    # "developer" is not an environment; PROD/EDW is disabled in the test config -> note only
    assert not [x for x in clarify.discrepancies("the developer wants a count", [], [], base, ["lookup"], t, []) if x["code"].startswith("env")]
    p = clarify.discrepancies("run this in production", [], [], base, ["lookup"], t, [])
    assert p[0]["code"] == "env_not_available"
    # history reference without context; conflicting constraints
    d6 = clarify.discrepancies("like last time, top 5 and top 10 regions, no files but export to excel", [], [], {**base, "no_files": True, "formats": ["xlsx"]}, ["lookup"], t, [], history_messages=0)
    assert {x["code"] for x in d6} == {"history_reference", "conflicting_files", "conflicting_top_n"}
    # answers message: attachment words are not re-checked
    assert clarify.discrepancies("Answers: continue without the attachment", [], [], base, ["lookup"], t, [], is_answer=True) == []
    # render + stop message
    text = clarify.stop_message(d5)
    assert "needs your decision" in text and "Nothing was run" in text
    assert "Discrepancies noticed" in clarify.render(d6)


def test_tables_elsewhere_uses_cached_catalogs_only(env):  # noqa: F811
    from daa import catalog
    t = env.target("UAT", "EDW"); d = env.target("DEV", "EDW")
    catalog._path(d).write_text(json.dumps({"target": d.code, "built_at": time.time(), "schemas": d.allowed_schemas, "table_count": 1,
                                            "tables": [{"schema": "EDW_DW", "table": "SALES_HIST", "kind": "TABLE", "columns": [], "pk": [], "fks": []}]}))
    hits = clarify.tables_elsewhere(["edw_dw.sales_hist", "x.nope"], t)
    assert hits == [{"name": "edw_dw.sales_hist", "target": "DEV/EDW", "as": "edw_dw.sales_hist"}]
    b = intake.analyze_request("how many rows in edw_dw.sales_hist?", [], 1, 5, t)
    assert any(x["code"] == "tables_elsewhere" and "DEV/EDW" in x["text"] for x in b["discrepancies"]) and not b["hard_stop"]


def test_intake_integrates_discrepancies_and_answers(env):  # noqa: F811
    t = env.target("UAT", "EDW")
    b = intake.analyze_request("Using the attached CR package, what changes downstream? Don't ask questions, use your judgement.", [], 1, 5, t)
    assert b["constraints"]["no_questions"] is True and b["hard_stop"] is True          # document task + nothing attached = cannot proceed
    txt = intake.render_brief(b)
    assert "NO QUESTIONS" in txt and "Discrepancies noticed" in txt and "clarify" in b["playbooks"]
    b2 = intake.analyze_request("how many rows in sales_performance in dev?", [], 1, 5, t)
    assert b2["hard_stop"] and b2["discrepancies"][0]["code"] == "env_mismatch"
    b3 = intake.analyze_request("how many rows in EDW_DW.SALES_PERFORMANCE", [], 1, 5, t)
    assert not b3["hard_stop"] and b3["discrepancies"] == []
    # an answers message inherits the original question's task shape and carries the answers block
    qset = clarify.post(1, 5, clarify.normalize([{"question": "Which window?", "options": ["A", "B"]}])["questions"], source="claude",
                        origin={"question": "plot monthly orders as a line chart in shades of purple"})
    qset = clarify.answer(1, 5, qset["set_id"], [{"id": "q1", "choice": ["B"]}])
    b4 = intake.analyze_request("Answers to your questions:\n- Which window? → B", [], 1, 5, t, answers=qset)
    assert "visualize" in b4["task_types"] and b4["constraints"]["chart_types"] == ["line"] and b4["answers"]["set_id"] == qset["set_id"]
    r = intake.render_brief(b4)
    assert "answers the clarification questions" in r and "Which window? → B. B" in r and "do not re-ask" in r
    assert "Open questions and discrepancies" in playbooks.text_for(["clarify"])


# --------------------------------------------------------------------------- the MCP tool --
def test_ask_user_tool(env, monkeypatch):  # noqa: F811
    srv = mcp_server.build_server(env.target("UAT", "EDW"))

    def call(_tool, **args):
        async def go():
            return await srv.call_tool(_tool, args)
        return asyncio.run(go())

    def js(res):
        return json.loads("".join(getattr(c, "text", "") for c in res.content))
    env.settings.clarify_wait_sec = 1
    qs = json.dumps([{"id": "w", "question": "Which window should I use?", "options": [{"text": "snapshot_dt", "recommended": True}, "time_key"]},
                     {"question": "Any other constraint I should know?"}])
    # 1. nobody answers within the wait -> wrap-up instruction, set stays pending
    r = js(call("ask_user", questions=qs))
    assert r["posted"] and r["answered"] is False and "Finish this turn now" in r["instruction"] and "1 question(s) had no options" in r["instruction"]
    assert clarify.pending(1, 5)["set_id"] == r["set_id"]
    # 2. answered during the wait -> answers returned
    sid = r["set_id"]
    threading.Timer(0.3, lambda: clarify.answer(1, 5, sid, [{"id": "w", "choice": ["B"]}])).start()
    clarify.mark(1, 5, sid, "pending")
    q = clarify.load(1, 5, sid); q["status"] = "pending"; clarify._write(1, 5, q)
    r2 = js(call("ask_user", questions=qs, wait_seconds=5))
    assert r2["answered"] and r2["answers"][0]["texts"] == ["time_key"] and "do not ask them again" in r2["instruction"]
    # 3. open-only questions are not posted
    r3 = js(call("ask_user", questions=json.dumps([{"question": "Tell me about the business rule for churn?"}])))
    assert r3["mode"] == "open_only" and r3["posted"] is False
    # 4. no-questions mode
    monkeypatch.setenv("DAA_NO_QUESTIONS", "1")
    r4 = js(call("ask_user", questions=qs))
    assert r4["mode"] == "no_questions" and "Decide using your recommendation" in r4["instruction"]
    monkeypatch.delenv("DAA_NO_QUESTIONS")
    assert "error" in js(call("ask_user", questions="not json"))


# --------------------------------------------------------------------------- runner: events, interrupted tools, hard stop --
FAKE = r'''#!/usr/bin/env python3
import json, sys, time, pathlib
mode = pathlib.Path(__file__).with_name("fake_mode").read_text().strip()
def out(d): print(json.dumps(d), flush=True)
out({"type": "system", "subtype": "init", "session_id": "sess-9", "mcp_servers": [{"name": "oracle", "status": "connected"}]})
qs = json.dumps([{"id": "w", "question": "Which window should I use for the counts?", "options": [{"text": "snapshot_dt", "recommended": True}, "time_key"]}])
out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "ta", "name": "mcp__oracle__ask_user", "input": {"questions": qs, "wait_seconds": 1}}]}})
if mode == "answered":
    out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "ta", "content": json.dumps({"posted": True, "set_id": "SETID", "answered": True, "answers": [{"id": "w", "choice": ["B"], "texts": ["time_key"]}], "instruction": "continue"})}]}})
else:
    out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "ta", "content": json.dumps({"posted": True, "set_id": "SETID", "answered": False, "waited_sec": 1, "instruction": "wrap up"})}]}})
out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "mcp__oracle__run_query", "input": {"sql": "SELECT 1", "purpose": "slow one"}}]}})
if mode == "tool_timeout":
    out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": "MCP error -32001: Request timed out"}]}})
elif mode == "die":
    sys.exit(0)
else:
    out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": json.dumps({"query_id": 1, "columns": ["X"], "rows": [[1]], "row_count": 1, "truncated": False, "elapsed_ms": 1, "sql": "SELECT 1", "purpose": "slow one", "status": "OK"})}]}})
out({"type": "assistant", "message": {"content": [{"type": "text", "text": "Interim answer."}]}})
out({"type": "result", "subtype": "success", "is_error": False, "session_id": "sess-9", "usage": {"input_tokens": 1, "output_tokens": 1}, "total_cost_usd": 0.001, "result": "Interim answer."})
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
    monkeypatch.setattr(claude_runner, "_message_count", lambda c: 0)

    class FakeCtx:
        def __enter__(self): return object()
        def __exit__(self, *a): return False
    monkeypatch.setattr(db, "app_conn", lambda: FakeCtx())
    monkeypatch.setattr(db, "execute", lambda c, s, p=None: 1)
    monkeypatch.setattr(db, "fetch_one", lambda c, s, p=None: {"n": 0} if "COUNT(*)" in s else None)
    monkeypatch.setattr(db, "fetch_all", lambda c, s, p=None: [])
    monkeypatch.setattr(documents, "list_for_conversation", lambda cid, uid=None: [])
    from daa import catalog, sqlintel
    monkeypatch.setattr(sqlintel, "_lookup_all_objects", lambda target, keys: {})
    t = cfg.target("UAT", "EDW")
    catalog._path(t).write_text(json.dumps({"target": t.code, "built_at": time.time(), "schemas": t.allowed_schemas, "table_count": 0, "tables": []})); catalog._mem.clear()
    return cfg, saved


def _run(cfg, mode, question="q", **kw):
    (pathlib.Path(cfg.settings.claude_bin).parent / "fake_mode").write_text(mode)
    return list(claude_runner.run_question(1, 5, cfg.target("UAT", "EDW"), question, None, **kw))


def test_runner_question_events_and_pending(rig):
    cfg, saved = rig
    events = _run(cfg, "unanswered", "how many rows are there in sales_performance?")
    qev = next(e for e in events if e["type"] == "questions")
    assert qev["questions"][0]["id"] == "w" and qev["wait_sec"] == 1 and qev["status"] == "pending"
    sid = qev["set_id"]
    done = events[-1]
    assert done["type"] == "done" and done["pending_questions"] == sid            # the panel stays; answers come as the next message
    blocks = saved[-1][0][4]
    qb = next(b for b in blocks if b["type"] == "questions")
    assert qb["questions"]["set_id"] == sid and qb["questions"]["status"] == "pending"
    assert any(e["type"] == "status" and e["text"] == "Asking you a question" for e in events)
    # the tool result summary explains what happened
    tr = next(e for e in events if e["type"] == "tool_result" and e["name"] == "ask_user")
    assert "no answer within 1 s" in tr["summary"]
    # MCP timeout and wait are part of the child environment
    envd = claude_runner._child_env("tok", 1)
    assert int(envd["MCP_TOOL_TIMEOUT"]) >= 600000


def test_runner_answered_in_wait(rig):
    cfg, saved = rig
    events = _run(cfg, "answered")
    tr = next(e for e in events if e["type"] == "tool_result" and e["name"] == "ask_user")
    qev = next(e for e in events if e["type"] == "questions")
    assert tr["questions_answered"]["set_id"] == qev["set_id"] and tr["summary"] == "answered"     # matched by tool id, not by the relayed text
    assert events[-1]["pending_questions"] is None
    qb = next(b for b in saved[-1][0][4] if b["type"] == "questions")["questions"]
    assert qb["status"] == "answered" and qb["answers"][0]["texts"] == ["time_key"]


def test_tool_timeout_closes_the_query_card(rig):
    cfg, saved = rig
    events = _run(cfg, "tool_timeout")
    tr = next(e for e in events if e["type"] == "tool_result" and e["name"] == "run_query")
    assert tr["ok"] is False and tr["query"]["status"] == "TOOL_ERROR" and "timed out" in tr["query"]["error"] and tr["query"]["sql"] == "SELECT 1"


def test_run_dies_mid_tool_call_gets_synthetic_results(rig):
    cfg, saved = rig
    events = _run(cfg, "die")
    tr = [e for e in events if e["type"] == "tool_result" and e["name"] == "run_query"]
    assert tr and tr[-1]["interrupted"] and tr[-1]["query"]["status"] == "INTERRUPTED"
    assert events[-1]["type"] == "error" and "without producing an answer" in events[-1]["text"]


def test_hard_stop_asks_without_running_claude(rig, monkeypatch):
    cfg, saved = rig
    called = []
    monkeypatch.setattr(claude_runner, "build_command", lambda *a, **k: called.append(1) or ["false"])
    events = _run(cfg, "answered", "Using the attached zip, what does the CR change downstream?")
    assert not called                                             # Claude never started
    types = [e["type"] for e in events]
    assert "questions" in types and types[-1] == "done" and events[-1]["hard_stop"] and events[-1]["cost_usd"] == 0.0
    qev = next(e for e in events if e["type"] == "questions")
    assert qev["source"] == "intake" and qev["origin"]["question"].startswith("Using the attached zip")
    assert [o["action"]["type"] for o in qev["questions"][0]["options"]] == ["attach", "resend", "cancel"]
    assert "needs your decision" in next(e for e in events if e["type"] == "text")["delta"]
    blocks = saved[-1][0][4]
    assert [b["type"] for b in blocks] == ["text", "questions"]
    # in no-questions mode the same request is a plain stop message (no panel) because nothing can be analysed
    events2 = _run(cfg, "answered", "Using the attached zip, what does the CR change downstream? Do not ask me questions.")
    assert "questions" not in [e["type"] for e in events2] and events2[-1]["hard_stop"]
    # an answer message with the "continue without" note runs normally
    qset = clarify.pending(1, 5)
    qset = clarify.answer(1, 5, qset["set_id"], [{"id": "attachment", "choice": ["B"]}])
    events3 = _run(cfg, "answered", "Using the attached zip, what does the CR change downstream?\n\n(Continue without the attachment; use the database only.)", answers=qset)
    assert called and events3[-1]["type"] == "done" and not events3[-1].get("hard_stop")
    brief = next(e for e in events3 if e["type"] == "brief")
    assert brief["discrepancies"] == []


def test_compose_prompt_carries_answers(env, monkeypatch):  # noqa: F811
    qset = clarify.post(1, 5, clarify.normalize([{"question": "Which window?", "options": ["snapshot_dt", "time_key"]}])["questions"],
                        origin={"question": "count rows in EDW_DW.SALES_PERFORMANCE by month"})
    qset = clarify.answer(1, 5, qset["set_id"], [{"id": "q1", "choice": ["A"]}])
    p = claude_runner._compose_prompt(1, 5, "Answers to your questions:\n- Which window? → A", [], [], env.target("UAT", "EDW"), answers=qset)
    assert "Answers:" in p and "Which window? → A. snapshot_dt" in p and "## Question" in p and p.rstrip().endswith("→ A")


# --------------------------------------------------------------------------- v7.9: answers are never lost --

def test_set_flags_picked_up_and_undelivered(env):  # noqa: F811
    srv = mcp_server.build_server(env.target("UAT", "EDW"))

    def call(_tool, **args):
        async def go():
            return await srv.call_tool(_tool, args)
        return asyncio.run(go())

    def js(res):
        return json.loads("".join(getattr(c, "text", "") for c in res.content))
    env.settings.clarify_wait_sec = 1
    qs = json.dumps([{"id": "w", "question": "Which window should I use?", "options": [{"text": "snapshot_dt", "recommended": True}, "time_key"]}])
    # the tool writes the deadline when it posts, and marks the set deferred when it gives up
    r = js(call("ask_user", questions=qs))
    q = clarify.load(1, 5, r["set_id"])
    assert q["wait_sec"] == 1 and q["wait_until"] and q["deferred"] is True and not q.get("delivered")
    # late answers: not picked up (deferred), carried by the next message, and only once
    a = clarify.answer(1, 5, r["set_id"], [{"id": "w", "choice": ["B"]}])
    assert clarify.picked_up(a, running=True) is False
    late = clarify.undelivered(1, 5)
    assert late and late["set_id"] == r["set_id"]
    clarify.set_flags(1, 5, r["set_id"], delivered=True)
    assert clarify.undelivered(1, 5) is None
    # answers inside the wait: picked up (while running, before the deadline, not deferred), the tool marks delivered
    q2 = clarify.load(1, 5, r["set_id"]); q2.update({"status": "pending", "deferred": False, "delivered": False, "answers": []}); clarify._write(1, 5, q2)
    threading.Timer(0.3, lambda: clarify.answer(1, 5, r["set_id"], [{"id": "w", "choice": ["A"]}])).start()
    r2 = js(call("ask_user", questions=qs, wait_seconds=5))
    assert r2["answered"] and clarify.load(1, 5, r["set_id"])["delivered"] is True
    fresh = clarify.load(1, 5, r["set_id"])
    assert clarify.picked_up(fresh, running=True, now=fresh["wait_until"] - 1) is True
    assert clarify.picked_up(fresh, running=False) is False and clarify.picked_up(fresh, running=True, now=fresh["wait_until"] + 1) is False
    # posted_since: the set file the runner looks for after it sees the ask_user call
    assert clarify.posted_since(1, 5, time.time() + 100) is None
    q3 = clarify.load(1, 5, r["set_id"]); q3["status"] = "pending"; clarify._write(1, 5, q3)
    assert clarify.posted_since(1, 5, q3["created_at"] - 1)["set_id"] == r["set_id"]


def test_runner_uses_the_posted_set_file(rig):
    """The MCP server drops questions the memory engine has already settled and caps the rest, so the id it posts can
    differ from the id computed from the raw call: the panel must show the posted set, or the answers hit a 404."""
    cfg, saved = rig
    posted = clarify.post(1, 5, [{"id": "w", "question": "Which window should I use for the counts?", "why": "", "options": [{"key": "A", "text": "snapshot_dt", "recommended": True}], "multi": False, "allow_other": True, "recommendation": ""}], source="claude")
    clarify.set_flags(1, 5, posted["set_id"], wait_sec=1, wait_until=time.time() + 1)
    events = _run(cfg, "unanswered", "how many rows are there in sales_performance?")
    qev = next(e for e in events if e["type"] == "questions")
    assert qev["set_id"] == posted["set_id"] and len(qev["questions"]) == 1 and qev["questions"][0]["options"][0]["text"] == "snapshot_dt"
    assert abs(qev["deadline"] - (time.time() + 1)) < 5
    assert events[-1]["pending_questions"] == posted["set_id"]
    qb = next(b for b in saved[-1][0][4] if b["type"] == "questions")["questions"]
    assert qb["set_id"] == posted["set_id"]


def test_api_answers_report_what_happens(env, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient
    from daa import main as main_mod, auth, runs
    user = auth.User(1, "a@spectrum.com", "A", True, False)
    monkeypatch.setattr(auth, "user_from_token", lambda tok: user if tok == "tok" else None)
    monkeypatch.setattr(main_mod, "_owned_conversation", lambda conn, cid, uid: {"conversation_id": cid, "env_code": "UAT", "db_code": "EDW"})

    class FakeCtx:
        def __enter__(self): return object()
        def __exit__(self, *a): return False
    monkeypatch.setattr(main_mod.db, "app_conn", lambda: FakeCtx())
    client = TestClient(main_mod.app); client.cookies.set(main_mod.COOKIE, "tok")
    qs = [{"id": "w", "question": "Which window should I use?", "why": "", "options": [{"key": "A", "text": "snapshot_dt", "recommended": True}, {"key": "B", "text": "time_key", "recommended": False}], "multi": False, "allow_other": True, "recommendation": ""}]
    running = {"on": True}
    monkeypatch.setattr(runs.manager, "current", lambda cid: None)
    monkeypatch.setattr(runs.manager, "file_status", lambda uid, cid: {"running": running["on"]})
    # 1. inside the wait, run running -> picked up, delivered
    sid = clarify.post(1, 5, qs)["set_id"]; clarify.set_flags(1, 5, sid, wait_sec=120, wait_until=time.time() + 120)
    r = client.post(f"/api/conversations/5/questions/{sid}/answers", json={"answers": [{"id": "w", "choice": ["B"]}]}).json()
    assert r["picked_up"] is True and r["run_running"] is True and clarify.load(1, 5, sid)["delivered"] is True
    # 2. after the tool gave up, run still running -> not picked up, the browser queues them
    q = clarify.load(1, 5, sid); q.update({"status": "pending", "deferred": True, "delivered": False, "answers": []}); clarify._write(1, 5, q)
    r2 = client.post(f"/api/conversations/5/questions/{sid}/answers", json={"answers": [{"id": "w", "choice": ["A"]}]}).json()
    assert r2["picked_up"] is False and r2["run_running"] is True and "snapshot_dt" in r2["answers_text"]
    assert clarify.undelivered(1, 5)["set_id"] == sid
    # 3. run over -> not picked up, the browser sends them as the next message
    running["on"] = False
    q = clarify.load(1, 5, sid); q.update({"status": "pending", "deferred": False, "delivered": False, "answers": [], "wait_until": time.time() + 100}); clarify._write(1, 5, q)
    r3 = client.post(f"/api/conversations/5/questions/{sid}/answers", json={"answers": [{"id": "w", "choice": ["A"]}]}).json()
    assert r3["picked_up"] is False and r3["run_running"] is False
    # 4. a set that does not exist is a plain 404 the browser explains
    assert client.post("/api/conversations/5/questions/deadbeef/answers", json={"answers": []}).status_code == 404
    # 5. skipping inside the wait is picked up too
    q = clarify.load(1, 5, sid); q.update({"status": "pending", "deferred": False, "delivered": False, "answers": [], "wait_until": time.time() + 100}); clarify._write(1, 5, q); running["on"] = True
    r5 = client.post(f"/api/conversations/5/questions/{sid}/answers", json={"answers": [], "skipped": True}).json()
    assert r5["status"] == "skipped" and r5["picked_up"] is True
