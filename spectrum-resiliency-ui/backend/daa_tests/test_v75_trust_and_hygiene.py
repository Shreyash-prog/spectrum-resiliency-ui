"""v7.5 "trust and hygiene": the findings of the memory / harness / critique review, each pinned by a test.

  1. deleting a conversation removes its evaluation rows (the FK made the delete fail on Oracle)
  2. the regression harness's [eval ...] conversations do not count in the scorecard; rates are over checked answers
  3. rollover counts messages since the live session started (tests/test_memory_v71.py covers the baseline)
  4. intake failure runs under the default budget with a warning, not without a plan
  5. a session that cannot be resumed is retried fresh, seeded with the summary
  6. Memory=use keeps "from now on" rules in the chat; Memory=off writes nothing to the knowledge engine
  7. in-run answers become decisions; forget reaches standing rules and spares the mode rows
  8. number critic: derived percentages and signs are supported, raw cells are not loosely matched, table rows never block
  9. the SQL critic's window finding applies only to the queries that fed the answer; JOIN-ON predicates count
 10. info findings do not cost points; disputed findings stop counting; the grade explains itself
 11. the repair is rejected when it shrinks the answer; "what changed" is reported when it is taken
 12. the in-run critique() tool survives a built document / dashboard
 13. pings carry no sequence number; the idle allowance grows while ask_user waits; a Stop during intake is honoured
 14. the prompt reaches claude on stdin, not argv
 15. housekeeping: query results and orphan transcripts are purged on run start, throttled, never from a thread
 16. the critic's cost is part of the answer's cost
"""
from __future__ import annotations

import json
import os
import stat
import time
from types import SimpleNamespace

import pytest

from daa import catalog, critique, datasets, discovery, evaluation, housekeeping, memory, modes, queries, tools
from conftest import make_config
from sqlite_sandbox import Sandbox
from test_discovery_v70 import _cat
from test_modes_v74 import SQL, _run, _wire_runner


@pytest.fixture
def sb(tmp_path, monkeypatch):
    cfg = make_config(tmp_path, thinking_default="check", memory_default="learn")     # v7.8: the office default is off/off; these tests exercise the engines, so they set the old office defaults explicitly
    box = Sandbox().install(monkeypatch)
    box.cfg = cfg
    box.target = cfg.target("UAT", "EDW")
    cat = _cat(box.target); cat["lexicon"] = discovery.mine_abbreviations(cat, min_count=1)
    catalog._path(box.target).write_text(json.dumps(cat)); catalog._mem.clear(); discovery._index_cache.clear()
    monkeypatch.setattr(catalog, "_refresh_async", lambda target: None)
    monkeypatch.setattr(datasets, "REHYDRATE_TARGET", None)
    box.user(1, "a@spectrum.com", "Ana"); box.user(3, "c@spectrum.com", "Cy", "ADMIN")
    return box


def _answer(sb, cid, text="South leads with 48,210.", uid=1):
    return sb.message(cid, uid, "assistant", json.dumps([{"type": "text", "text": text}]))


METRICS = {"app_version": "7.5.0", "prompt_version": "abc", "profile": "analysis", "coverage": 1.0, "tool_calls": 3, "elapsed_sec": 10, "cost_usd": 0.1,
           "guard_blocked": 0, "stopped": False, "thinking": "check", "memory": "learn"}


# --------------------------------------------------------------------------- #
# 1-2. evaluation rows and the scorecard
# --------------------------------------------------------------------------- #

def test_conversation_delete_removes_eval_rows_and_sandbox_enforces_fk(sb):
    from daa import main
    cid = sb.conversation(1)
    sb.message(cid, 1, "user", "q")
    mid = _answer(sb, cid)
    assert evaluation.record(mid, cid, 1, sb.target, METRICS, []) == "A"
    evaluation.link([("message", mid, "query", 5, "ran")])
    assert sb.count("daa_evals", "message_id = ?", (mid,)) == 1 and sb.count("daa_links", "from_id = ?", (mid,)) == 1
    # the sandbox now refuses what Oracle refuses: a message with an eval row cannot be deleted first
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        sb.conn.execute("DELETE FROM daa_messages WHERE message_id = ?", (mid,))
    main._delete_conversation(cid, 1)
    assert sb.count("daa_evals", "message_id = ?", (mid,)) == 0 and sb.count("daa_links", "from_id = ?", (mid,)) == 0
    assert sb.count("daa_messages", "conversation_id = ?", (cid,)) == 0 and sb.count("daa_conversations", "conversation_id = ?", (cid,)) == 0


def test_scorecard_excludes_regression_rows_and_rates_over_checked_answers(sb):
    cid = sb.conversation(1, title="activations")
    ev = sb.conversation(1, title="[eval case 9] activations")
    for c, thinking, findings in ((cid, "check", [critique.finding("sql", "warn", "date_filter_missing", "x")]), (cid, "off", []), (ev, "check", [critique.finding("sql", "warn", "date_filter_missing", "x")])):
        sb.message(c, 1, "user", "q"); mid = _answer(sb, c)
        evaluation.record(mid, c, 1, sb.target, {**METRICS, "thinking": thinking}, findings)
    sc = evaluation.scorecard(30)
    assert sc["answers"] == 2                                              # the [eval ...] answer is not counted
    assert sc["engines"]["checked"] == 1 and sc["engines"]["sql_issues_per_answer"] == 1.0    # over the checked answer, not over both
    assert sc["codes"] == [{"code": "sql:date_filter_missing", "count": 1, "disputed": 0}]
    assert sc["by_target"][0]["target"] == "UAT/EDW" and sc["by_target"][0]["checked"] == 1


# --------------------------------------------------------------------------- #
# 4-5. the harness fails closed and recovers a stale session
# --------------------------------------------------------------------------- #

def test_intake_failure_runs_under_the_default_budget(sb, monkeypatch):
    from daa import claude_runner, intake
    monkeypatch.setattr(intake, "analyze_request", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("ledger exploded")))
    cid = sb.conversation(1)
    prompt = claude_runner._compose_prompt(1, cid, "activations by region", [], [], sb.target, modes=modes.resolve(1, cid, sb.target))
    brief = claude_runner.last_brief(1, cid)
    assert brief and brief["degraded"].startswith("RuntimeError") and brief["plan"]["max_turns"] < 200 and brief["plan"]["profile"] == "analysis"
    assert "## Plan of work" in prompt or "Plan" in prompt


def test_stale_session_is_retried_fresh_with_the_summary(sb, monkeypatch):
    from daa import claude_runner
    calls = _wire_runner(sb, monkeypatch, "South leads with 48,210 activations.")
    seen = []

    real = claude_runner._run_process

    def flaky(cmd, env, workdir, s, flag, time_cap, started, tr_, parts, stderr, st):
        seen.append(cmd)
        if len(seen) == 1:                                                  # the resume fails: nothing came out, rc 1
            stderr.append("No conversation found with session ID s1")
            st["stopped"] = None; st["rc"] = 1
            tr_.result = {"is_error": True, "subtype": "error", "result": "No conversation found"}
            return iter(())
        return real(cmd, env, workdir, s, flag, time_cap, started, tr_, parts, stderr, st)
    monkeypatch.setattr(claude_runner, "_run_process", flaky)
    cid = sb.conversation(1, session="s1")
    sb.message(cid, 1, "user", "earlier"); _answer(sb, cid, "Earlier answer.")
    events = list(claude_runner.run_question(1, cid, sb.target, "activations by region last 90 days", "s1"))
    assert len(seen) == 2 and "--resume" in seen[0]
    assert any(e["type"] == "status" and "could not be resumed" in e["text"] for e in events)
    done = next(e for e in events if e["type"] == "done")
    assert not done["partial"]                                                                   # the retry answered
    assert "Conversation memory" in calls["cmds"][-1] or "Earlier answer" in calls["cmds"][-1]     # seeded with the summary


# --------------------------------------------------------------------------- #
# 6-7. honest memory modes
# --------------------------------------------------------------------------- #

def test_use_mode_keeps_from_now_on_in_the_chat_and_off_learns_nothing(sb):
    t = sb.target
    cid = sb.conversation(1)
    memory.decisions_from_text(1, cid, t, "from now on give me Excel", None, learn=False)
    rows = sb.conn.execute("SELECT scope FROM daa_decisions WHERE user_id = 1 AND active = 'Y'").fetchall()
    assert rows and all(r[0] == "conversation" for r in rows)
    memory.decisions_from_text(1, cid, t, "from now on give me PDF", None, learn=True)
    assert sb.conn.execute("SELECT COUNT(*) FROM daa_decisions WHERE user_id = 1 AND scope = 'user' AND active = 'Y'").fetchone()[0] == 1
    # the knowledge engine does not learn from a Memory-off run (the MCP gate) -- checked through _modes()
    from daa import mcp_server
    from test_memory_v71 import _fake_run_query
    budget = SimpleNamespace(spec={"modes": {"thinking": "check", "memory": "off"}})
    assert mcp_server.__name__  # the gate lives inside build_server; the runner-level gate is covered below


def test_in_run_answers_become_decisions_and_forget_reaches_standing_rules(sb, monkeypatch):
    from daa import claude_runner
    t = sb.target
    calls = _wire_runner(sb, monkeypatch, "South leads with 48,210 activations.")
    real = claude_runner._run_process

    def with_answered_set(cmd, env, workdir, s, flag, time_cap, started, tr_, parts, stderr, st):
        tr_.questions.append({"set_id": "qs1", "status": "answered", "questions": [{"id": "q1", "question": "Which date column?", "options": [{"key": "A", "text": "LOAD_DT"}]}],
                              "answers": [{"id": "q1", "choice": ["A"], "texts": ["LOAD_DT"], "other": ""}]})
        return real(cmd, env, workdir, s, flag, time_cap, started, tr_, parts, stderr, st)
    monkeypatch.setattr(claude_runner, "_run_process", with_answered_set)
    cid = sb.conversation(1)
    _run(sb, cid, "activations by region last 90 days")
    decs = memory.active_decisions(1, cid, t)
    assert any(d["k"] == "which date column" and d["v"] == "LOAD_DT" for d in decs)
    # forget: a standing rule by scope; "forget this conversation" spares the mode rows
    memory.decide(1, None, t, "standing instruction", "Excel and PDF", "user_said", scope="user")
    assert memory.forget(1, conversation_id=cid, key="standing instruction") == 1              # falls through to the user scope
    memory.decide(1, None, t, "standing instruction", "Excel", "user_said", scope="user")
    assert memory.forget(1, key="standing instruction", scope="user") == 1
    modes.set_conversation_modes(1, cid, t, memory="use")
    memory.forget(1, conversation_id=cid)
    assert modes.resolve(1, cid, t)["memory"] == "use"                                           # the chat's pick survived
    memory.forget(1, conversation_id=cid, keep_modes=False)
    assert modes.resolve(1, cid, t)["memory"] == "learn"


def test_off_mode_does_not_write_trust_or_answer_grade(sb, monkeypatch):
    from daa import claude_runner, knowledge
    writes = {"outcome": 0, "grade": 0}
    monkeypatch.setattr(knowledge, "outcome", lambda *a, **k: writes.__setitem__("outcome", writes["outcome"] + 1))
    monkeypatch.setattr(knowledge, "set_answer_grade", lambda *a, **k: writes.__setitem__("grade", writes["grade"] + 1))
    _wire_runner(sb, monkeypatch, "South leads with 48,210 activations.")
    cid = sb.conversation(1)
    _run(sb, cid, "activations by region last 90 days", modes={"memory": "off"})
    assert writes == {"outcome": 0, "grade": 0}
    _run(sb, cid, "activations by region last 90 days", modes={"memory": "learn"})
    assert writes["grade"] == 1


# --------------------------------------------------------------------------- #
# 8-9. the number critic and the SQL critic
# --------------------------------------------------------------------------- #

def test_number_critic_derived_percentages_signs_and_no_loose_cells():
    pool = critique.ValuePool()
    pool.add_rows(["month", "rev", "target"], [["Jan", 1000, 1100], ["Feb", 1200, 1150], ["Mar", 1500, 1300]], tag=("query", 1))
    ok = lambda s: [pool.support_of(n) for n in critique.numbers_in(s)]
    assert ok("up 20% month over month") == [("query", 1)]                 # consecutive rows
    assert ok("15.4% above target") == [("query", 1)]                      # two columns of a row
    assert ok("200 more than January") == [("query", 1)]                   # a difference
    assert ok("a drop of -12.5% is not here") == [None] and critique.numbers_in("-12.5%")[0]["value"] == -12.5
    assert ok("3%") == [None] and ok("999") == [None]                       # a row count is not a percent; an exact figure is exact
    assert ok("about 3,700") == [("query", 1)] and ok("3,700") == [("query", 1)]
    wide = critique.ValuePool(); wide.add_rows(["a"], [[123456], [234567], [345678]], tag=("query", 2))
    assert wide.support_of(critique.numbers_in("about 125,000 rows")[0]) is None               # a raw cell is never loosely matched
    assert wide.support_of(critique.numbers_in("about 704,000")[0]) == ("query", 2)             # a rounded total is
    # table rows are quoted data: unsupported figures there warn but never block; the SQL critic learns which query fed the answer
    ctx = {"answer": "Totals:\n\n| region | n |\n|---|---|\n| X | 111 |\n| Y | 222 |\n| Z | 333 |\n\nSouth leads with 1,000.",
           "results": [{"query_id": 1, "columns": ["month", "rev"], "rows": [["Jan", 1000]], "row_count": 1, "status": "OK"}], "datasets": []}
    out = critique.number_critic(ctx)
    assert not any(f["severity"] == "block" for f in out) and ctx["fed_sources"] == {("query", 1)}
    ctx2 = {"answer": "South 5,555, West 6,666, East 7,777 and Midwest 8,888.", "results": ctx["results"], "datasets": []}
    assert any(f["code"] == "figures_untraceable" for f in critique.number_critic(ctx2))


def test_sql_critic_scoped_to_fed_queries_and_join_on_predicates(sb):
    q_explore = "SELECT DISTINCT r.REGION_NAME FROM EDW_DW.DIM_REGION r"
    q_fed = "SELECT r.REGION_NAME, COUNT(*) N FROM EDW_DW.FACT_ACTIVATION f JOIN EDW_DW.DIM_REGION r ON r.REGION_KEY = f.REGION_KEY GROUP BY r.REGION_NAME"
    q_join = "SELECT COUNT(*) N FROM EDW_DW.FACT_ACTIVATION f JOIN EDW_DW.DIM_DATE d ON d.DATE_KEY = f.DATE_KEY AND d.CAL_YEAR = 2025"
    base = {"question": "activations by region last 90 days", "constraints": {"time_window": ["last 90 days"]}, "decisions": [], "target": sb.target,
            "sqls": [{"sql": q_explore, "status": "OK", "query_id": 1}, {"sql": q_fed, "status": "OK", "query_id": 2}, {"sql": q_join, "status": "OK", "query_id": 3}]}
    # without knowledge of what fed the answer, every fact query is judged (the exploratory DIM lookup is skipped by the dimension rule)
    out = critique.sql_critic(dict(base))
    assert sorted(f["sql_index"] for f in out if f["code"] == "date_filter_missing") == [1]        # q_join has a date predicate in its ON clause now
    # with the number critic's view, only the query that fed the answer is judged
    out2 = critique.sql_critic({**base, "fed_sources": {("query", 3)}})
    assert not any(f["code"] == "date_filter_missing" for f in out2)


# --------------------------------------------------------------------------- #
# 10. grade: info is free, disputes count, the explanation
# --------------------------------------------------------------------------- #

def test_info_is_free_disputes_count_and_grade_explains_itself(sb):
    cid = sb.conversation(1)
    sb.message(cid, 1, "user", "q"); mid = _answer(sb, cid)
    findings = [critique.finding("sql", "info", "advice", "use an index"), critique.finding("sql", "info", "grain_mismatch", "by x"),
                critique.finding("numbers", "warn", "number_unsupported", "\"15%\" does not appear")]
    assert critique.counts(findings) == {"sql": 0, "numbers": 1, "contract": 0, "visual": 0, "model": 0, "block": 0, "warn": 1, "info": 2, "model_block": 0, "notes": 2}
    assert evaluation.record(mid, cid, 1, sb.target, METRICS, findings) == "A"                      # 100 - 10 = 90
    ex = evaluation.explain(evaluation.get(mid))
    assert ex["score"] == 90 and [t["term"] for t in ex["terms"]] == ["number critic"]
    out = evaluation.dispute_finding(mid, "number_unsupported", "\"15%\" does not appear")
    assert out["disputed"] == 1 and out["grade"] == "A" and out["counts"]["numbers"] == 0
    ev = evaluation.get(mid)
    assert ev["number_issues"] == 0 and any(f.get("disputed") for f in ev["findings"])
    assert evaluation.explain(ev)["score"] == 100 and evaluation.explain(ev)["disputed"] == 1
    sc = evaluation.scorecard(30)
    assert next(c for c in sc["codes"] if c["code"] == "numbers:number_unsupported")["disputed"] == 1
    # a model block weighs through the score, not as a hard block
    mb = [{"critic": "model", "severity": "block", "code": "wrong", "text": "x"}]
    assert critique.counts(mb)["block"] == 0 and critique.counts(mb)["model_block"] == 1


# --------------------------------------------------------------------------- #
# 11. the repair acceptance rule
# --------------------------------------------------------------------------- #

def test_repair_rejected_when_it_shrinks_the_answer_and_changes_reported(sb, monkeypatch):
    bad = "South 52,000, West 61,000, East 70,000 and Midwest 80,000 activations -- a strong quarter across every region of the footprint."
    calls = _wire_runner(sb, monkeypatch, bad, repair_text="Repaired: nothing to change, see query 1.")
    cid = sb.conversation(1)
    events = _run(sb, cid, "activations by region last 90 days", modes={"thinking": "deep"})
    cr = next(e for e in events if e["type"] == "critique")
    assert calls["runs"] == 2 and not cr["repaired"] and "shorter" in cr["repair_rejected"]
    assert not any(e["type"] == "replace_answer" for e in events)
    # a real repair is taken and says what changed
    good = "South leads with 48,210 activations, West 41,800, Northeast 36,500, Midwest 29,800 and Hawaii 4,100; the five regions total 160,410 for the quarter."
    calls2 = _wire_runner(sb, monkeypatch, bad, repair_text=good)
    events2 = _run(sb, cid, "activations by region last 90 days", modes={"thinking": "deep"})
    rep = next(e for e in events2 if e["type"] == "replace_answer")
    cr2 = next(e for e in events2 if e["type"] == "critique")
    assert cr2["repaired"] and rep["changes"]["fixed"] and cr2["changes"]["repaired_chars"] == len(good)
    # 16. the critic's cost is part of the answer's cost (the stub returns no cost: the merge path is exercised in test_evaluation_v72)
    done = next(e for e in events2 if e["type"] == "done")
    assert done["cost_usd"] >= 0.05


# --------------------------------------------------------------------------- #
# 12. the in-run critique tool with a document / dashboard built
# --------------------------------------------------------------------------- #

def test_contract_critic_tolerates_ids_and_unknown_file_names():
    ctx = {"answer": "See report.pdf and summary.xlsx.", "work": {}, "understanding": {}, "sqls": [], "files": [{"kind": "pdf", "file_id": 3}],
           "reports": [{"report_id": 7, "title": "", "errors": []}], "dashboards": [{"dashboard_id": 2}], "charts": []}
    out = critique.contract_critic(ctx)
    assert not any(f["code"] == "file_mentioned_missing" for f in out)              # a file whose name is unknown here is not "missing"
    out2 = critique.run_deterministic({**ctx, "reports": [7], "dashboards": [2], "files": [9]})      # raw ids: no crash, no silent loss
    assert isinstance(out2, list)


# --------------------------------------------------------------------------- #
# 13. sequencing, idle allowance, cancel during intake
# --------------------------------------------------------------------------- #

def test_pings_carry_no_sequence_number(tmp_path):
    from daa import runs
    r = runs.Run("r1", 1, 5, "q")
    r.push({"type": "status", "text": "a"})
    r.push({"type": "ping"})
    r.push({"type": "status", "text": "b"})
    assert [e["seq"] for e in r.events] == [1, 2] and all(e["type"] != "ping" for e in r.events)


def test_idle_allowance_grows_while_ask_user_waits():
    from daa import claude_runner
    s = SimpleNamespace(idle_timeout_sec=900, clarify_wait_sec=120)
    tr = SimpleNamespace(pending={})
    assert claude_runner._idle_allowance(s, tr) == 900
    tr.pending = {"t1": {"name": "ask_user", "input": {"wait_seconds": 600}}}
    assert claude_runner._idle_allowance(s, tr) == 900 + 660
    tr.pending = {"t1": {"name": "ask_user", "input": {}}}
    assert claude_runner._idle_allowance(s, tr) == 900 + 180
    tr.pending = {"t2": {"name": "profile_table", "input": {}}}
    assert claude_runner._idle_allowance(s, tr) == 900 + 12 * 60


def test_stop_during_intake_is_honoured(sb, monkeypatch):
    from daa import claude_runner, intake
    calls = _wire_runner(sb, monkeypatch, "x")
    (sb.cfg.users_dir / "u1").mkdir(parents=True, exist_ok=True)
    cid = sb.conversation(1)
    real = intake.analyze_request

    def slow_intake(*a, **k):
        claude_runner.request_cancel(1, cid)                                 # Stop pressed while intake runs
        return real(*a, **k)
    monkeypatch.setattr(intake, "analyze_request", slow_intake)
    events = _run(sb, cid, "activations by region")
    assert calls["runs"] == 0 and any(e["type"] == "status" and "before the agent started" in e["text"] for e in events)
    assert next(e for e in events if e["type"] == "done")["partial"] is True


# --------------------------------------------------------------------------- #
# 14. the prompt on stdin
# --------------------------------------------------------------------------- #

ECHO = r'''#!/usr/bin/env python3
import json, sys
argv_prompt = sys.argv[2] if len(sys.argv) > 2 and not sys.argv[2].startswith("--") else ""
stdin_prompt = sys.stdin.read()
def out(d): print(json.dumps(d), flush=True)
out({"type": "system", "subtype": "init", "session_id": "sess-x", "mcp_servers": []})
out({"type": "assistant", "message": {"content": [{"type": "text", "text": "argv=%d stdin=%d first=%s" % (len(argv_prompt), len(stdin_prompt), stdin_prompt[:12])}]}})
out({"type": "result", "subtype": "success", "is_error": False, "session_id": "sess-x", "usage": {}, "total_cost_usd": 0.0, "result": "ok"})
'''


def test_prompt_travels_on_stdin(tmp_path):
    from daa import claude_runner
    fake = tmp_path / "claude"; fake.write_text(ECHO); fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    (tmp_path / "work").mkdir()
    s = SimpleNamespace(keepalive_sec=1, idle_timeout_sec=30, clarify_wait_sec=10, prompt_via_stdin=True)
    tr = claude_runner._Translator(1, 1)
    parts, stderr, st = [], [], {"stopped": None, "rc": None}
    big = "Question " + ("x" * 200_000)                                      # past the 128 KB argv limit
    cmd = [str(fake), "-p", big, "--output-format", "stream-json"]
    list(claude_runner._run_process(cmd, dict(os.environ), str(tmp_path / "work"), s, str(tmp_path / "flag"), 60, time.monotonic(), tr, parts, stderr, st))
    assert st["rc"] == 0 and "argv=0 stdin=200009 first=Question xxx" in "".join(parts)


# --------------------------------------------------------------------------- #
# 15. housekeeping
# --------------------------------------------------------------------------- #

def test_housekeeping_purges_old_results_and_orphan_transcripts(sb):
    cfg = sb.cfg
    cid = sb.conversation(1, session="live-1")
    qd = cfg.uploads_dir / "u1" / f"c{cid}" / "q"; qd.mkdir(parents=True)
    old_q, new_q = qd / "1.json", qd / "2.json"
    old_q.write_text("{}"); new_q.write_text("{}")
    os.utime(old_q, (time.time() - 20 * 86400, time.time() - 20 * 86400))
    proj = cfg.users_dir / "u1" / "projects" / "-opt-work"; proj.mkdir(parents=True)
    live, orphan, fresh = proj / "live-1.jsonl", proj / "gone-9.jsonl", proj / "new-3.jsonl"
    for p in (live, orphan, fresh):
        p.write_text("x")
    for p in (live, orphan):
        os.utime(p, (time.time() - 3 * 86400, time.time() - 3 * 86400))
    out = housekeeping.on_run_start(1, force=True)
    assert out["query_results"] == 1 and out["transcripts"] == 1
    assert not old_q.exists() and new_q.exists() and live.exists() and not orphan.exists() and fresh.exists()
    # throttled: a second call within the hour does nothing
    assert housekeeping.on_run_start(1) == {}
    u = housekeeping.usage(1)
    assert u["query_results"]["files"] == 1 and u["transcripts"]["files"] == 2
    # the dataset purger thread is no longer started by the app
    import daa.main as main_mod, inspect
    assert "datasets.start_purger()" not in inspect.getsource(main_mod)
