"""v7.2 evaluation layer and harness: grades, eval rows, implicit signals, feedback and auto-promotion, links and blame,
the scorecard over many answers, golden cases and compare(), the manual regression driver (fake runner), the trace,
journal purge, shadow engines, tool contracts, replay, the runner glue (_critique_phase / _evaluate_run with a fake
repair process), the API and the UI wiring. The app schema is the SQLite sandbox."""
import asyncio
import json
import os
import time
from types import SimpleNamespace

import pytest

from daa import catalog, critique, datasets, discovery, evaluation, harness, knowledge, memory, tools
from conftest import make_config
from sqlite_sandbox import Sandbox
from test_discovery_v70 import _cat


@pytest.fixture
def sb(tmp_path, monkeypatch):
    cfg = make_config(tmp_path, journal_keep_sec=1800, eval_max_cost_usd=1.0, eval_max_cases=20)
    box = Sandbox().install(monkeypatch)
    box.cfg = cfg
    box.target = cfg.target("UAT", "EDW")
    cat = _cat(box.target); cat["lexicon"] = discovery.mine_abbreviations(cat, min_count=1)
    catalog._path(box.target).write_text(json.dumps(cat)); catalog._mem.clear(); discovery._index_cache.clear()
    monkeypatch.setattr(catalog, "_refresh_async", lambda target: None)
    monkeypatch.setattr(datasets, "REHYDRATE_TARGET", None)
    monkeypatch.setattr(evaluation, "_RUNNING", {"thread": None, "run_id": None, "stop": False, "progress": {}})
    box.user(1); box.user(2, "b@spectrum.com")
    return box


FINDINGS_CLEAN: list = []
FINDINGS_BAD = [critique.finding("numbers", "block", "figures_untraceable", "3 of 4 figures cannot be traced"), critique.finding("sql", "warn", "date_filter_missing", "no date predicate"),
                critique.finding("contract", "info", "reading_missing", "no reading line"), critique.finding("visual", "warn", "pie_over_time", "pie over months")]


def _answer(sb, cid, text="The South leads with 48,210 activations.", uid=1):
    return sb.message(cid, uid, "assistant", json.dumps([{"type": "text", "text": text}, {"type": "chart", "chart": {"type": "bar"}}]))


# --------------------------------------------------------------------------- #
# grade, record, feedback, implicit signals
# --------------------------------------------------------------------------- #

def test_grade_formula():
    assert evaluation.grade_of({}) == ("A", 100)
    assert evaluation.grade_of({"blocking": 1})[0] == "B" and evaluation.grade_of({"blocking": 2})[0] == "C"
    assert evaluation.grade_of({"sql_issues": 10})[1] == 76                                   # capped at 24
    assert evaluation.grade_of({"coverage": 0.5})[1] == 85
    assert evaluation.grade_of({"feedback": 1})[1] == 100 and evaluation.grade_of({"feedback": -1})[0] == "B"
    assert evaluation.grade_of({"corrected": True, "stopped": True})[0] == "C"
    assert evaluation.grade_of({"blocking": 1, "repaired": True})[1] == 85
    assert evaluation.grade_of({"critic_score": 0.0})[1] == 70 and evaluation.grade_of({"blocking": 4})[0] == "D"


def test_record_feedback_and_implicit(sb):
    t = sb.target
    cid = sb.conversation(1)
    sb.message(cid, 1, "user", "activations by region last quarter")
    mid = _answer(sb, cid)
    metrics = {"app_version": "7.2.0", "prompt_version": "abc123", "profile": "analysis", "coverage": 1.0, "tool_calls": 12, "elapsed_sec": 40, "cost_usd": 0.12,
               "guard_blocked": 0, "budget_fit": 0.1, "discover_hit": 1, "questions_asked": 2, "questions_answered": 2, "memory_reused": 1, "stopped": False}
    assert evaluation.record(mid, cid, 1, t, metrics, FINDINGS_CLEAN) == "A"
    ev = evaluation.get(mid)
    assert ev["grade"] == "A" and ev["prompt_version"] == "abc123" and ev["findings"] == [] and ev["discover_hit"] == 1
    mid2 = _answer(sb, cid, "wrong")
    assert evaluation.record(mid2, cid, 1, t, {**metrics, "coverage": 0.5}, FINDINGS_BAD) == "D"      # 100 - 25 - 8 - 10 - 5 - 15 = 37
    ev2 = evaluation.get(mid2)
    # v7.5: an info note (the contract "reading_missing") is not an issue any more -- it no longer costs 5 points
    assert ev2["blocking"] == 1 and ev2["sql_issues"] == 1 and ev2["visual_issues"] == 1 and ev2["contract_issues"] == 0 and len(ev2["findings"]) == 4
    assert evaluation.blame(ev2["findings"]) == {"agent": 2, "presentation": 1, "communication": 1}
    # the thumbs move the grade; thumbs-down on a D stays D
    assert evaluation.set_feedback(mid, -1) == "B" and evaluation.set_feedback(mid, 1) == "A"
    assert evaluation.set_feedback(999999, 1) is None
    # implicit: the next message corrects the previous answer / re-asks the same question
    r = evaluation.implicit_from_next(cid, "No, that's wrong -- the South figure should be lower", "activations by region last quarter")
    assert r["corrected"] and not r["reasked"] and r["message_id"] == mid2
    assert evaluation.get(mid2)["corrected"] == "Y" and evaluation.get(mid2)["grade"] == "D" and evaluation.get(mid2)["implicit"] == 0.0
    r = evaluation.implicit_from_next(cid, "activations by region for last quarter", "activations by region last quarter")
    assert r["reasked"] and evaluation.get(mid2)["reasked"] == "Y"
    r = evaluation.implicit_from_next(cid, "now by channel", "activations by region last quarter")
    assert not r["corrected"] and not r["reasked"]
    assert evaluation.last_user_question(cid) == "activations by region last quarter"
    for_conv = evaluation.for_conversation(cid)
    assert for_conv[mid]["grade"] == "A" and for_conv[mid2]["corrected"] is True


# --------------------------------------------------------------------------- #
# links, cases, compare, auto-promotion, stale retirement
# --------------------------------------------------------------------------- #

def test_links_cases_promote_compare(sb):
    t = sb.target
    cid = sb.conversation(1)
    sb.message(cid, 1, "user", "Show me the top 10 customers by revenue in 2025")
    q1 = sb.query(1, cid, "SELECT ACCT_NBR, SUM(REV_AMT) FROM EDW_DW.FACT_ACTIVATION WHERE LOAD_DT >= DATE '2025-01-01' GROUP BY ACCT_NBR ORDER BY 2 DESC FETCH FIRST 10 ROWS ONLY")
    q2 = sb.query(1, cid, "DELETE FROM X", status="GUARD_BLOCKED", rows=0)
    mid = _answer(sb, cid, "The top customer is 1001 with $4.2M; the ten together make 61.5% of revenue.")
    assert evaluation.link([("message", mid, "query", q1, "ran"), ("message", mid, "query", q2, "ran"), ("message", mid, "query", q1, "ran")]) == 2      # duplicates ignored
    assert {l["to_id"] for l in evaluation.links_of("message", mid) if l["to_kind"] == "query"} == {q1, q2}
    memory.decide(1, cid, t, "date column", "LOAD_DT", "answer")
    evaluation.record(mid, cid, 1, t, {"coverage": 1.0, "tool_calls": 5}, FINDINGS_CLEAN)
    # not promoted before a thumbs-up; promoted after
    assert evaluation.maybe_promote(mid, 1) is None
    evaluation.set_feedback(mid, 1)
    case_id = evaluation.maybe_promote(mid, 1)
    assert case_id and evaluation.maybe_promote(mid, 1) == case_id                         # idempotent per target + fingerprint
    cases = evaluation.list_cases("UAT", "EDW")
    assert len(cases) == 1 and cases[0]["origin"] == "auto" and cases[0]["status"] == "active"
    exp = json.loads(sb.conn.execute("SELECT expected FROM daa_eval_cases WHERE case_id=?", (case_id,)).fetchone()[0])
    assert exp["tables"] == ["EDW_DW.FACT_ACTIVATION"] and exp["artifacts"]["charts"] == 1 and 4200000.0 in exp["figures"] and exp["decisions"] == [{"k": "date column", "v": "LOAD_DT"}]
    assert sb.count("daa_links", "from_kind='message' AND to_kind='case'") == 1
    # a thumbs-up on an answer with warnings is not promoted; a one-word question cannot be a case
    cid2 = sb.conversation(1); sb.message(cid2, 1, "user", "revenue by channel last month")
    mid2 = _answer(sb, cid2); evaluation.link([("message", mid2, "query", q1, "ran")])
    evaluation.record(mid2, cid2, 1, t, {}, [critique.finding("sql", "warn", "date_filter_missing", "x")])
    evaluation.set_feedback(mid2, 1)
    assert evaluation.maybe_promote(mid2, 1) is None
    cid3 = sb.conversation(1); sb.message(cid3, 1, "user", "revenue"); mid3 = _answer(sb, cid3)
    assert evaluation.promote(mid3, 1, "promoted") is None
    assert evaluation.promote(mid, 2, "promoted") is None                                     # not the owner
    # compare(): shape, not raw figures
    ok = evaluation.compare(exp, {"tables": ["EDW_DW.FACT_ACTIVATION", "EDW_DW.DIM_REGION"], "artifacts": {"charts": 1, "files": []}, "blocking": 0, "coverage": 1.0, "figures": [4200000.0, 61.5]})
    assert ok["pass"] and ok["checks"]["figures_matched"] == "2/3" and ok["checks"]["tables_jaccard"] == 0.5
    bad = evaluation.compare(exp, {"tables": ["EDW_DW.FACT_SALES"], "artifacts": {"charts": 0}, "blocking": 1, "coverage": 1.0, "figures": []})
    assert not bad["pass"] and bad["checks"]["tables"] is False and bad["checks"]["charts"] is False and bad["checks"]["no_blocking"] is False
    # retire by hand and automatically when the tables leave the catalog
    assert evaluation.retire(case_id, "by test") == 1 and evaluation.list_cases("UAT", "EDW")[0]["status"] == "retired"
    evaluation.promote(mid, 1, "promoted")
    assert evaluation.list_cases("UAT", "EDW")[0]["status"] == "active" and evaluation.list_cases("UAT", "EDW")[0]["origin"] == "promoted"
    cat = _cat(t); cat["tables"] = [x for x in cat["tables"] if x["table"] != "FACT_ACTIVATION"]
    catalog._path(t).write_text(json.dumps(cat)); catalog._mem.clear()
    assert evaluation.retire_stale_cases(t) == 1 and "no longer in the catalog" in evaluation.list_cases("UAT", "EDW")[0]["retired_why"]


# --------------------------------------------------------------------------- #
# the scorecard over 100+ answers and the trust weights
# --------------------------------------------------------------------------- #

def test_scorecard_and_trust(sb):
    t = sb.target
    cid = sb.conversation(1)
    for i in range(120):
        mid = _answer(sb, cid, f"answer {i}")
        bad = i % 4 == 0
        metrics = {"prompt_version": "v1" if i < 60 else "v2", "coverage": 0.5 if bad else 1.0, "tool_calls": 10 + i % 7, "elapsed_sec": 30, "cost_usd": 0.1, "guard_blocked": 1 if i % 10 == 0 else 0,
                   "budget_fit": 0.2 if i % 5 else 1.2, "discover_hit": (1 if i % 3 else 0) if i % 2 else None, "questions_asked": 1 if i % 6 == 0 else 0, "questions_answered": 1 if i % 12 == 0 else 0,
                   "memory_reused": i % 2, "stopped": i % 15 == 0}
        evaluation.record(mid, cid, 1, t, metrics, FINDINGS_BAD if bad else FINDINGS_CLEAN)
        if i % 8 == 0:
            evaluation.set_feedback(mid, 1 if i % 16 else -1)
    sc = evaluation.scorecard(30)
    e = sc["engines"]
    assert sc["answers"] == 120 and set(sc["grades"]) <= {"A", "B", "C", "D"} and sum(sc["grades"].values()) == 120
    assert 0 < e["grade_a_rate"] < 1 and e["discover_called_rate"] == 0.5 and abs(e["discover_hit_rate"] - 2 / 3) < 0.05
    assert e["guard_blocked_per_100"] == 10.0 and e["overrun_rate"] == 0.2 and e["blocking_rate"] == 0.25 and e["sql_issues_per_answer"] == 0.25
    assert e["feedback_up"] == 7 and e["feedback_down"] == 8 and e["questions_answered_rate"] == 0.5
    assert [r["prompt_version"] for r in sc["by_prompt_version"]] == ["v1", "v2"] and sc["by_prompt_version"][0]["answers"] == 60
    assert sc["blame"] == {"agent": 60, "presentation": 30, "communication": 30} and sc["by_target"][0]["target"] == "UAT/EDW"
    assert evaluation.scorecard(30, "DEV", "EDW")["answers"] == 0
    # trust: bad outcomes pull a table's boost down, good ones up; answer memory remembers its grade
    assert knowledge.outcome(t, ["FACT_SALES", "EDW_DW.DIM_REGION"], False) == 2
    assert knowledge.outcome(t, ["FACT_SALES"], False) == 1 and knowledge.outcome(t, ["DIM_REGION"], True) == 1 and knowledge.outcome(t, ["DIM_REGION"], True) == 1
    w = knowledge.trust_weights(t, ["EDW_DW.FACT_SALES", "EDW_DW.DIM_REGION", "EDW_DW.DIM_CHANNEL"])
    assert w["EDW_DW.FACT_SALES"] < 1.0 < w["EDW_DW.DIM_REGION"] and "EDW_DW.DIM_CHANNEL" not in w
    sql = "SELECT * FROM EDW_DW.FACT_SALES"
    knowledge.learn_answer(t, "sales amount by product", [sql], "x")
    assert knowledge.set_answer_grade(t, "sales amount by product", "D") and knowledge.recall_answers(t, "sales amount by product") == []
    assert knowledge.set_answer_grade(t, "sales amount by product", "B") and knowledge.recall_answers(t, "sales amount by product")[0]["grade"] == "B"
    assert not knowledge.set_answer_grade(t, "never asked this", "A")


# --------------------------------------------------------------------------- #
# the trace, journal purge, shadow engines, contracts
# --------------------------------------------------------------------------- #

def test_trace_and_journals(sb, tmp_path):
    tr = harness.Trace()
    tr.mark("brief", "analysis")
    tr.call("t1", "discover", {"question": "activations by region"})
    tr.result("t1", True, "5 tables", {"tables": [{"table": "EDW_DW.FACT_ACTIVATION"}, {"table": "EDW_DW.DIM_REGION"}], "answered_before": [1], "shadow": {"engine": "discovery", "variants": {"no_knowledge": {"agree": 1.0}}}})
    tr.call("t2", "run_query", {"sql": "SELECT 1\nFROM DUAL", "purpose": "p"})
    tr.result("t2", True, "1 row", {"query_id": 77, "status": "OK", "row_count": 1, "reused": True})
    tr.call("t3", "run_query", {"sql": "DELETE X"})
    tr.result("t3", False, "", {"query_id": 78, "status": "GUARD_BLOCKED"}, "rejected")
    tr.call("t4", "extract", {"name": "ds1"}); tr.result("t4", True, "", {"name": "ds1", "row_count": 5})
    tr.call("t5", "render_chart", {"title": "x"}); tr.interrupted("stopped")
    data = json.loads(tr.to_json())
    assert [c["tool"] for c in data["calls"]] == ["discover", "run_query", "run_query", "extract", "render_chart"] and data["calls"][1]["a"].startswith("sql=SELECT 1 FROM DUAL")
    assert data["calls"][4]["ok"] is False and data["calls"][4]["e"].startswith("interrupted") and data["shadow"][0]["engine"] == "discovery" and data["discover_top"] == ["EDW_DW.FACT_ACTIVATION", "EDW_DW.DIM_REGION"]
    assert tr.query_ids() == [77, 78] and tr.datasets() == ["ds1"] and tr.guard_blocked() == 1 and tr.reused() == 2
    assert tr.discover_hit(["EDW_DW.FACT_ACTIVATION"]) == 1 and tr.discover_hit(["EDW_DW.FACT_SALES"]) == 0 and tr.discover_hit([]) is None and harness.Trace().discover_hit(["X"]) is None
    # capped: many calls with long arguments still fit
    big = harness.Trace()
    for i in range(700):
        big.call(f"c{i}", "run_query", {"sql": "SELECT " + "x" * 300 + str(i)}); big.result(f"c{i}", True, "s" * 150, {"query_id": i})
    text = big.to_json()
    assert len(text) <= harness.TRACE_MAX_CHARS and json.loads(text)["dropped"] >= 100
    # saved with the message
    cid = sb.conversation(1); mid = _answer(sb, cid)
    harness.save_trace(mid, tr)
    assert harness.load_trace(mid)["calls"][0]["tool"] == "discover" and harness.load_trace(999999) is None
    # journals: finished long ago -> deleted; live / recent -> kept; orphan jsonl -> deleted
    d = sb.cfg.users_dir / "u1" / "runs"; d.mkdir(parents=True)
    now = time.time()
    (d / "c1.meta.json").write_text(json.dumps({"done": True, "finished_at": now - 4000})); (d / "c1.jsonl").write_text("x")
    (d / "c2.meta.json").write_text(json.dumps({"done": True, "finished_at": now - 100})); (d / "c2.jsonl").write_text("x")
    (d / "c3.meta.json").write_text(json.dumps({"done": False})); (d / "c3.jsonl").write_text("x")
    (d / "c4.jsonl").write_text("orphan"); os.utime(d / "c4.jsonl", (now - 4000, now - 4000))
    (d / "c5.meta.json").write_text(json.dumps({"done": False})); (d / "c5.jsonl").write_text("x"); os.utime(d / "c5.meta.json", (now - 9000, now - 9000))
    removed = harness.purge_journals(1, 1800, now)
    assert removed == 5 and not (d / "c1.jsonl").exists() and (d / "c2.jsonl").exists() and (d / "c3.jsonl").exists() and not (d / "c4.jsonl").exists() and not (d / "c5.jsonl").exists()
    assert harness.purge_journals(2, 1800) == 0


def test_shadow_and_contracts(sb, monkeypatch):
    t = sb.target
    assert harness.shadow_discovery(t, "activations by region", ["EDW_DW.FACT_ACTIVATION"]) is None
    monkeypatch.setattr(sb.cfg.settings, "shadow_engines", ["discovery:no_knowledge", "discovery:no_lexicon", "discovery:bogus"])
    sh = harness.shadow_discovery(t, "activations by region", ["EDW_DW.FACT_ACTIVATION", "EDW_DW.DIM_REGION"])
    assert sh["engine"] == "discovery" and sh["variants"]["no_knowledge"]["agree"] > 0 and "top" in sh["variants"]["no_lexicon"] and "error" in sh["variants"]["bogus"]
    assert discovery.search_variant(t, "activations", "no_lexicon")["matches"][0]["table"] == "EDW_DW.FACT_ACTIVATION"
    # contracts
    assert harness.check_contract("run_query", {"query_id": 1, "columns": [], "rows": [], "row_count": 0, "status": "OK", "sql": "x"}) is None
    assert harness.check_contract("run_query", {"columns": []}) == "missing query_id, rows, row_count, status, sql"
    assert harness.check_contract("run_query", {"error": "boom"}) is None and harness.check_contract("unknown_tool", {}) is None and harness.check_contract("discover", "text") == "result is not an object"
    assert harness.check_contract("recall", {"term_tables": {}}) is None
    # in the MCP server: a violation raises under DAA_STRICT_CONTRACTS, is only logged otherwise
    from daa import mcp_server
    from test_memory_v71 import _fake_run_query
    cid = sb.conversation(1)
    monkeypatch.setenv("DAA_USER_ID", "1"); monkeypatch.setenv("DAA_CONVERSATION_ID", str(cid)); monkeypatch.setenv("DAA_STRICT_CONTRACTS", "1")
    monkeypatch.setattr(tools, "run_query", _fake_run_query)
    srv = mcp_server.build_server(t)
    broken = {"run_query": ("query_id", "nonexistent_key")}
    monkeypatch.setattr(harness, "TOOL_CONTRACTS", {**harness.TOOL_CONTRACTS, **broken})

    def call(_tool, **args):
        async def go():
            res = await srv.call_tool(_tool, args)
            return json.loads("".join(getattr(c, "text", "") for c in res.content)), res
        return asyncio.run(go())
    with pytest.raises(Exception):                                            # the violation surfaces as a tool error under strict mode
        call("run_query", sql="SELECT 1 FROM DUAL", purpose="p")
    monkeypatch.setenv("DAA_STRICT_CONTRACTS", "0")
    out, res = call("run_query", sql="SELECT 2 FROM DUAL", purpose="p")
    assert out.get("status") == "OK"
    # the shadow result rides in the discover tool result
    out, _ = call("discover", question="activations by region")
    assert out["shadow"]["variants"]["no_knowledge"]["top"]


# --------------------------------------------------------------------------- #
# the runner glue: critique phase with a fake repair process, and the eval record
# --------------------------------------------------------------------------- #

def _tr(**kw):
    tr = SimpleNamespace(charts=[], visuals=[], dashboards=[], reports=[], files=[], diagrams=[], questions=[], edits={}, last_tool="run_query", ok_sqls=[], session_id="s1",
                         sql_log=[], tool_calls=8, result={"usage": {"input_tokens": 10}, "total_cost_usd": 0.05}, mcp_failed=None, streamed_text="", trace=harness.Trace(), continued=False)
    for k, v in kw.items():
        setattr(tr, k, v)
    return tr


def test_runner_critique_phase_and_evaluate(sb, monkeypatch):
    from daa import claude_runner, queries
    t = sb.target
    cid = sb.conversation(1)
    sb.message(cid, 1, "user", "activations by region last 90 days")
    qr = tools.QueryResult(columns=["REGION", "N"], rows=[["South", 48210], ["West", 41800]], row_count=2, truncated=False, elapsed_ms=3,
                           sql="SELECT r.REGION_NAME, COUNT(*) N FROM EDW_DW.FACT_ACTIVATION f JOIN EDW_DW.DIM_REGION r ON r.REGION_KEY = f.REGION_KEY WHERE f.LOAD_DT >= SYSDATE - 90 GROUP BY r.REGION_NAME")
    qid = sb.query(1, cid, qr.sql)
    queries.save_result(1, cid, qid, t, qr, "by region")
    tr = _tr(sql_log=[{"sql": qr.sql, "status": "OK", "row_count": 2, "truncated": False, "query_id": qid}], files=[{"file_name": "a.xlsx", "kind": "xlsx", "size_bytes": 0}])
    tr.trace.call("a", "discover", {"question": "x"}); tr.trace.result("a", True, "", {"tables": [{"table": "EDW_DW.FACT_ACTIVATION"}]})
    tr.trace.call("b", "run_query", {"sql": qr.sql}); tr.trace.result("b", True, "", {"query_id": qid, "status": "OK", "row_count": 2})
    brief = {"constraints": {"time_window": ["90 days"]}, "understanding": {"mode": "explicit"}, "memory_block": {"decisions": [{"decision_id": 5, "k": "date column", "v": "LOAD_DT", "scope": "conversation"}]}, "prompt_version": "pv1"}
    plan = {"profile": "analysis", "max_turns": 80, "work": {"asks": [{"n": 1, "kind": "analysis", "engine": "analysis", "text": "activations by region", "expects": ["text"]}]}}
    # 1. a draft with a wrong figure and an empty file: blocking -> a (fake) repair process replaces it
    draft = "South leads with 52,000 activations, West 61,000 and Northeast 70,000; see a.xlsx."
    repair_events = [{"type": "text", "delta": "Reading this as: activations by region. South leads with 48,210 activations and West has 41,800; a.xlsx is attached. Repaired: figures re-derived."}]

    def fake_process(cmd, env, workdir, s, flag, time_cap, started, tr_, parts, stderr, st):
        assert "--resume" in cmd and "Repair (critique layer)" in cmd[2]
        for ev in repair_events:
            parts.append(ev["delta"]); yield ev
        st["stopped"] = None; st["rc"] = 0
        tr_.files[0]["size_bytes"] = 1200                                   # the repair rebuilt the file
    monkeypatch.setattr(claude_runner, "_run_process", fake_process)
    monkeypatch.setattr(claude_runner, "build_command", lambda q, *a, **k: ["claude", "-p", q, "--resume", "s1"])
    monkeypatch.setattr(claude_runner, "_child_env", lambda token, uid: {})
    monkeypatch.setattr(claude_runner, "user_config_dir", lambda uid: str(sb.cfg.users_dir / "u1"))
    monkeypatch.setattr(claude_runner, "_acquire_slot", lambda timeout=0: True); monkeypatch.setattr(claude_runner, "_release_slot", lambda: None)
    state = {}
    events = list(claude_runner._critique_phase(state, 1, cid, t, "activations by region last 90 days", brief, plan, tr, draft, None, False, "tok", "", False, "s1", 600, deep=True))   # v7.4: the repair run belongs to Thinking
    res = state["result"]
    assert res["repaired"] and res["answer"].startswith("Reading this as") and any(e["type"] == "replace_answer" for e in events)
    assert all(f["fixed"] for f in res["findings"] if f["code"] in ("figures_untraceable", "empty_file")) and not any(f["severity"] == "block" and not f["fixed"] for f in res["findings"])
    assert any(e["type"] == "status" and "repairing once" in e["text"] for e in events)
    # 2. the eval row, the trace and the links
    mid = _answer(sb, cid, res["answer"])
    grade = claude_runner._evaluate_run(1, cid, t, "activations by region last 90 days", brief, plan, tr, res["answer"], None, False, mid, 42.0, {"input_tokens": 10}, 0.05, res, brief["memory_block"], None)
    ev = evaluation.get(mid)
    assert grade in ("A", "B") and ev["repaired"] == "Y" and ev["discover_hit"] == 1 and ev["prompt_version"] == "pv1" and ev["profile"] == "analysis" and ev["budget_fit"] == 0.1 and ev["memory_reused"] == 1
    assert harness.load_trace(mid)["calls"][0]["tool"] == "discover"
    links = evaluation.links_of("message", mid)
    assert any(l["to_kind"] == "query" and l["to_id"] == qid for l in links) and any(l["from_kind"] == "decision" and l["from_id"] == 5 for l in links)
    assert knowledge.trust_weights(t, ["EDW_DW.FACT_ACTIVATION"])["EDW_DW.FACT_ACTIVATION"] > 1.0
    # 3. a stopped run: no repair, findings kept, eval marks stopped
    tr2 = _tr(sql_log=[{"sql": qr.sql, "status": "OK", "row_count": 2, "truncated": False, "query_id": qid}])
    state2 = {}
    events2 = list(claude_runner._critique_phase(state2, 1, cid, t, "q", brief, plan, tr2, "South 52,000, West 61,000, East 70,000 and Midwest 80,000.", "Stopped by the user", True, "tok", "", False, "s1", 600, deep=True))
    assert not state2["result"]["repaired"] and any("no repair: the run was stopped" in e.get("text", "") for e in events2)
    mid2 = _answer(sb, cid, "partial")
    g2 = claude_runner._evaluate_run(1, cid, t, "q", brief, plan, tr2, "partial", "Stopped by the user", True, mid2, 5.0, {}, None, state2["result"], {}, None)
    assert g2 in ("C", "D") and evaluation.get(mid2)["stopped"] == "Y"
    # 4. the model critic subprocess: output parsed from Claude Code's json envelope
    import subprocess
    class _P:                                                   # v7.5: the critic is a polled Popen (cancellable), not subprocess.run
        returncode = 0
        def communicate(self, timeout=None):
            return json.dumps({"result": '{"score": 0.4, "findings": [{"severity": "block", "code": "wrong", "text": "says 52,000"}]}', "total_cost_usd": 0.011}), ""
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: _P())
    parsed = claude_runner.run_critic("prompt", "tok", 1, "haiku")
    assert parsed["score"] == 0.4 and parsed["findings"][0]["critic"] == "model" and parsed["findings"][0]["severity"] == "block" and parsed["cost_usd"] == 0.011


# --------------------------------------------------------------------------- #
# the manual regression driver (fake runner), replay, API, UI
# --------------------------------------------------------------------------- #

def test_manual_regression_run(sb, monkeypatch):
    from daa import claude_runner
    t = sb.target
    cid = sb.conversation(1)
    sb.message(cid, 1, "user", "top 10 customers by revenue 2025")
    q = sb.query(1, cid, "SELECT ACCT_NBR, SUM(REV_AMT) FROM EDW_DW.FACT_ACTIVATION GROUP BY ACCT_NBR")
    mid = _answer(sb, cid, "Top customer 1001 with $4.2M.")
    evaluation.link([("message", mid, "query", q, "ran")])
    evaluation.record(mid, cid, 1, t, {"coverage": 1.0}, [])
    case_id = evaluation.promote(mid, 1, "promoted")
    cid_b = sb.conversation(1); sb.message(cid_b, 1, "user", "revenue by channel last quarter please"); mid_b = _answer(sb, cid_b); evaluation.record(mid_b, cid_b, 1, t, {}, []); evaluation.promote(mid_b, 1, "promoted")
    calls = []

    def fake_run_question(user_id, conv_id, target, question, sess, **kw):
        calls.append(question)
        yield {"type": "status", "text": "x"}
        new_mid = sb.message(conv_id, user_id, "assistant", json.dumps([{"type": "text", "text": "Top customer 1001 with $4.2M."}, {"type": "chart", "chart": {"type": "bar"}}]))
        nq = sb.query(user_id, conv_id, "SELECT ACCT_NBR, SUM(REV_AMT) FROM EDW_DW.FACT_ACTIVATION GROUP BY ACCT_NBR ORDER BY 2 DESC")
        evaluation.link([("message", new_mid, "query", nq, "ran")])
        evaluation.record(new_mid, conv_id, user_id, target, {"coverage": 1.0}, [] if "customers" in question else [critique.finding("numbers", "block", "figures_untraceable", "x")])
        yield {"type": "done", "message_id": new_mid, "cost_usd": 0.6, "usage": {}}
    monkeypatch.setattr(claude_runner, "run_question", fake_run_question)
    deleted = []
    from daa import main as main_mod
    monkeypatch.setattr(main_mod, "_delete_conversation", lambda c, u: deleted.append(c))
    res = evaluation.start_run(1, "UAT", "EDW", None, max_cost_usd=0.5)
    assert res["ok"] and res["cases"] == 2
    assert evaluation.start_run(1, "UAT", "EDW")["error"].startswith("a regression run is already")
    evaluation._RUNNING["thread"].join(timeout=30)
    # newest case first (the channel one, which fails on a blocking finding); the second hits the cost ceiling and is skipped
    run = sb.conn.execute("SELECT status, cases, passed, failed, skipped, cost_usd, summary FROM daa_eval_runs WHERE run_id=?", (res["run_id"],)).fetchone()
    assert run[0] == "stopped" and run[1] == 2 and run[2] == 0 and run[3] == 1 and run[4] == 1 and abs(run[5] - 0.6) < 1e-6
    summ = json.loads(run[6])
    assert summ["results"][0]["result"] == "fail" and summ["results"][0]["checks"]["no_blocking"] is False and summ["results"][1]["result"] == "skipped" and len(calls) == 1 and len(deleted) == 1
    cs = {c["question"][:5]: c for c in evaluation.list_cases("UAT", "EDW")}
    assert cs["reven"]["last_result"] == "fail" and cs["top 1"]["last_result"] is None
    assert not evaluation.run_status()["running"] and evaluation.stop_run() is False
    # the eval conversation rows are gone with the fake delete; a second run with a higher ceiling runs both
    res2 = evaluation.start_run(1, "UAT", "EDW", None, max_cost_usd=5.0)
    evaluation._RUNNING["thread"].join(timeout=30)
    run2 = sb.conn.execute("SELECT status, passed, failed FROM daa_eval_runs WHERE run_id=?", (res2["run_id"],)).fetchone()
    assert run2[0] == "done" and run2[1] == 1 and run2[2] == 1
    assert evaluation.start_run(1, "DEV", "EDW")["error"].startswith("no active cases")


def test_replay_and_prompt_version(sb, monkeypatch):
    from daa import context
    t = sb.target
    pv = context.prompt_version()
    assert len(pv) == 12 and pv == context.prompt_version()
    cid = sb.conversation(1)
    brief = json.dumps({"task_types": ["analysis"], "constraints": {"time_window": ["90 days"]}, "understanding": {"mode": "explicit"}, "plan": {"work": {"asks": []}}})
    sb.message(cid, 1, "user", "activations by region last 90 days", brief)
    q = sb.query(1, cid, "SELECT r.REGION_NAME, COUNT(*) FROM EDW_DW.FACT_ACTIVATION f JOIN EDW_DW.DIM_REGION r ON r.REGION_KEY = f.REGION_KEY GROUP BY r.REGION_NAME")
    mid = _answer(sb, cid, "South leads.")
    evaluation.link([("message", mid, "query", q, "ran")])
    evaluation.record(mid, cid, 1, t, {"discover_hit": 0}, [critique.finding("sql", "warn", "date_filter_missing", "x")])
    tr = harness.Trace(); harness.save_trace(mid, tr)
    sb.message(cid, 1, "user", "list the sales channels", json.dumps({"task_types": ["lookup"], "constraints": {}}))
    mid2 = _answer(sb, cid, "Six channels."); evaluation.record(mid2, cid, 1, t, {}, [])
    rep = harness.replay("UAT", "EDW", ("discovery", "intent", "critics"), 30, 100)
    assert rep["questions"] == 2
    d = rep["engines"]["discovery"]
    assert d["questions_with_queries"] == 1 and d["hit_at_5_now"] == 1.0 and d["hit_at_5_recorded"] == 0.0 and d["changed"][0]["now"] == 1    # the ranking improved since the record
    assert rep["engines"]["intent"]["questions"] == 2 and rep["engines"]["intent"]["agree_rate"] == 1.0
    c = rep["engines"]["critics"]
    assert c["answers"] == 2 and c["findings_per_answer_recorded"] == 0.5 and c["findings_per_answer_now"] >= 0.5
    text = harness.render_replay(rep)
    assert text.startswith("Replay on UAT/EDW: 2 stored questions") and "- discovery:" in text
    rid = evaluation.record_replay(1, "UAT", "EDW", rep)
    assert rid and tuple(sb.conn.execute("SELECT kind, status FROM daa_eval_runs WHERE run_id=?", (rid,)).fetchone()) == ("replay", "done")
    assert evaluation.scorecard(30)["runs"][0]["kind"] == "replay"


def test_api_and_ui(sb, monkeypatch):
    from fastapi.testclient import TestClient
    from daa import main as main_mod, auth, vault
    t = sb.target
    cid = sb.conversation(1)
    sb.message(cid, 1, "user", "activations by region last quarter")
    q = sb.query(1, cid, "SELECT COUNT(*) FROM EDW_DW.FACT_ACTIVATION")
    mid = _answer(sb, cid)
    evaluation.link([("message", mid, "query", q, "ran")])
    evaluation.record(mid, cid, 1, t, {"coverage": 1.0}, [critique.finding("sql", "warn", "date_filter_missing", "no date predicate")])
    harness.save_trace(mid, harness.Trace())
    admin = auth.User(1, "a@spectrum.com", "A", True, False, role="ADMIN")
    other = auth.User(2, "b@spectrum.com", "B", True, False)
    monkeypatch.setattr(auth, "user_from_token", lambda tok: {"tok": admin, "tok2": other}.get(tok))
    monkeypatch.setattr(vault, "load_token", lambda uid: "x")
    monkeypatch.setattr(evaluation, "start_run", lambda *a, **k: {"ok": True, "run_id": 1, "cases": 1})
    client = TestClient(main_mod.app); client.cookies.set(main_mod.COOKIE, "tok")
    conv = client.get(f"/api/conversations/{cid}").json()
    msg = next(m for m in conv["messages"] if m["role"] == "assistant")
    assert msg["eval"]["grade"] == "A" and msg["eval"]["count"] == 1 and msg["eval"]["findings"][0]["code"] == "date_filter_missing"
    assert client.get(f"/api/messages/{mid}/eval").json()["blame"] == {"agent": 1}
    assert client.get(f"/api/messages/{mid}/trace").json()["trace"]["calls"] == []
    fb = client.post("/api/feedback", json={"message_id": mid, "rating": 1, "comment": None}).json()
    assert fb["ok"] and fb["grade"] == "A" and fb["promoted_case"] is None                      # a warning blocks auto-promotion
    sc = client.get("/api/admin/scorecard?days=7&env=UAT&db=EDW").json()
    assert sc["answers"] == 1 and sc["engines"]["feedback_up"] == 1
    assert client.post("/api/admin/eval/promote", json={"message_id": mid}).json()["ok"]
    cases = client.get("/api/admin/eval/cases?env=UAT&db=EDW").json()["cases"]
    assert len(cases) == 1 and cases[0]["origin"] == "promoted"
    assert client.post("/api/admin/eval/run", json={"env": "UAT", "db": "EDW"}).json()["cases"] == 1
    assert client.get("/api/admin/eval/run/status").json()["running"] is False
    assert client.post(f"/api/admin/eval/cases/{cases[0]['case_id']}/retire").json()["ok"]
    rep = client.post("/api/admin/replay", json={"env": "UAT", "db": "EDW", "engines": ["intent"], "days": 30, "limit": 50}).json()
    assert rep["questions"] == 1 and rep["run_id"]
    assert client.get(f"/api/admin/eval/runs/{rep['run_id']}").json()["kind"] == "replay"
    assert client.get("/api/admin/eval/runs/999").status_code == 404
    # not the owner / not an admin
    client2 = TestClient(main_mod.app); client2.cookies.set(main_mod.COOKIE, "tok2")
    assert client2.get(f"/api/messages/{mid}/eval").status_code == 404 and client2.get("/api/admin/scorecard").status_code == 403
    # UI wiring
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "daa_home" / "static"
    html = (root / "index.html").read_text(encoding="utf-8"); js = (root / "app.js").read_text(encoding="utf-8"); sprite = (root / "vendor" / "icons.svg").read_text(encoding="utf-8")
    assert 'id="scorecard"' in html and 'id="regression"' in html and 'id="help-critique"' in html and 'id="btn-reg-run"' in html and 'id="btn-replay"' in html
    assert "renderCritique" in js and 'case "replace_answer"' in js and 'case "critique"' in js and "/api/admin/eval/promote" in js and "/api/admin/scorecard" in js
    for ic in ("star", "flask-conical", "play"):
        assert f'id="i-{ic}"' in sprite
    from daa.orchestrator import PHASE_OF
    assert PHASE_OF["critique"] == "other" and '"critique"' in (root / "flow.js").read_text(encoding="utf-8")
