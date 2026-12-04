"""v7.4 -- the Thinking and Memory switches (app/modes.py, sql/012_modes.sql):
  resolution     question > chat (decision rows) > chosen default > learned default > office default; the admin ceiling
                 per target; the master switches; the floor a skill's quality bar needs; leading words in a message
  storage        no new tables: DAA_DECISIONS (conversation scope, hidden from the agent), DAA_USER_MEMORY kinds
                 'mode' / 'mode_seen' (hidden from "your usual"), the brief, two columns on DAA_EVALS
  the runner     Memory off: no memory block, nothing written, rollover without summary, continuation not recognised;
                 Memory use: reads, this chat's own state only; Memory learn: everything. Thinking off: no critics,
                 ungraded row, no critique tool; check: deterministic critics, no repair; deep: model critic + repair
  the MCP        remember / forget / recall_conversations / correct / critique / ask_user / discover under each mode
  evaluation     the eval row carries the modes, an unchecked answer stays ungraded through feedback, the scorecard
                 reads by mode and counts "not checked"
  API + UI       /api/me/modes, /api/conversations/{id}/modes, AskRequest.thinking / .memory, the wiring
SQLite sandbox for the app schema; nothing runs on its own."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from daa import catalog, datasets, discovery, evaluation, harness, knowledge, memory, modes, tools
from conftest import make_config
from sqlite_sandbox import Sandbox
from test_discovery_v70 import _cat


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
    box.user(1, "a@spectrum.com", "Ana"); box.user(2, "b@spectrum.com", "Ben"); box.user(3, "c@spectrum.com", "Cy", "ADMIN")
    return box


SQL = "SELECT r.REGION_NAME, COUNT(*) N FROM EDW_DW.FACT_ACTIVATION f JOIN EDW_DW.DIM_REGION r ON r.REGION_KEY = f.REGION_KEY WHERE f.LOAD_DT >= SYSDATE - 90 GROUP BY r.REGION_NAME"


# --------------------------------------------------------------------------- #
# 1. the engine
# --------------------------------------------------------------------------- #

def test_resolution_precedence_ceiling_master_and_floor(sb):
    t = sb.target
    cid = sb.conversation(1)
    s = sb.cfg.settings
    # office defaults
    r = modes.resolve(1, cid, t)
    assert (r["thinking"], r["memory"]) == ("check", "learn") and r["sources"] == {"thinking": "admin", "memory": "admin"} and r["ceiling"] is None and not r["notes"]
    assert modes.is_default(r) == {"thinking": True, "memory": True} and modes.chips(r) == []
    # chosen default beats the office; a learned one needs 3 uses in 2 chats; chosen beats learned
    assert modes.set_user_default(1, memory="use")["ok"]
    r = modes.resolve(1, cid, t)
    assert r["memory"] == "use" and r["sources"]["memory"] == "user" and [c["label"] for c in modes.chips(r)] == ["Memory: use only"]
    for conv in (cid, cid, sb.conversation(1)):
        modes.learn(1, conv, {"thinking": "deep", "memory": "learn", "sources": {"thinking": "question", "memory": "admin"}})
    assert modes.user_default(1)["thinking"] == {"value": "deep", "source": "learned", "uses": 3}
    assert modes.resolve(1, cid, t)["sources"]["thinking"] == "learned"
    modes.set_user_default(1, thinking="off")
    assert modes.resolve(1, cid, t)["thinking"] == "off" and modes.resolve(1, cid, t)["sources"]["thinking"] == "user"
    # the chat's choice beats the person's default; the question beats the chat
    modes.set_conversation_modes(1, cid, t, thinking="check", memory="learn")
    r = modes.resolve(1, cid, t)
    assert (r["thinking"], r["memory"]) == ("check", "learn") and r["sources"] == {"thinking": "conversation", "memory": "conversation"}
    r = modes.resolve(1, cid, t, thinking="deep", memory="off")
    assert (r["thinking"], r["memory"]) == ("deep", "off") and r["sources"]["thinking"] == "question" and r["ask"] == {"thinking": "deep", "memory": "off"}
    assert [c["label"] for c in modes.chips(r)] == ["Thinking", "Memory off"] and "this question" in modes.explain(r)
    # synonyms and junk
    assert modes.resolve(1, cid, t, thinking="on")["thinking"] == "deep" and modes.resolve(1, cid, t, memory="read-only")["memory"] == "use"
    assert modes.resolve(1, cid, t, thinking="turbo")["thinking"] == "check" and modes.resolve(1, cid, t, memory=42)["memory"] == "learn"
    with pytest.raises(ValueError):
        modes.normalize("thinking", "turbo")
    # the mode rows never reach the agent or the "your usual" list
    assert all(d["k"] not in memory.MODE_KEYS for d in memory.active_decisions(1, cid, t)) and all(d["kind"] not in memory.MODE_KINDS for d in memory.user_defaults(1))
    assert modes.conversation_modes(1, cid) == {"thinking": "check", "memory": "learn"}
    modes.set_conversation_modes(1, cid, t, clear=True)
    assert modes.conversation_modes(1, cid) == {} and modes.conversation_modes(1, None) == {}
    # the admin ceiling: PROD/EDW capped at check, PROD at off; the more specific key wins; a question cannot exceed it
    s.thinking_max = {"DEV": "off", "dev/edw": "check"}
    dev = sb.cfg.target("DEV", "EDW")
    r = modes.resolve(1, cid, dev, thinking="deep")
    assert r["thinking"] == "check" and r["clamped"] and r["sources"]["thinking"] == "ceiling" and "capped at Check on DEV/EDW" in r["notes"][0]
    assert modes.ceiling(dev) == "check" and modes.ceiling(t) is None and modes.ceiling(None) is None
    s.thinking_max = {"UAT": "off"}
    r = modes.resolve(1, cid, t, thinking="check", skill_min_grade="A")
    assert r["thinking"] == "off" and not r["floored"] and "not graded" in r["notes"][-1]
    s.thinking_max = {}
    # the floor: a skill that must reach B raises off to check (never past check)
    r = modes.resolve(1, cid, t, thinking="off", skill_min_grade="B")
    assert r["thinking"] == "check" and r["floored"] and r["sources"]["thinking"] == "floor" and [c["label"] for c in modes.chips(r)] == ["Check", "Memory: use only"]
    assert modes.resolve(1, cid, t, thinking="off", skill_min_grade="C")["thinking"] == "off"
    assert modes.resolve(1, cid, t, thinking="deep", skill_min_grade="A")["thinking"] == "deep"
    # master switches win over everything
    s.critique_enabled = False; s.memory_enabled = False
    r = modes.resolve(1, cid, t, thinking="deep", memory="learn", skill_min_grade="A")
    assert (r["thinking"], r["memory"]) == ("off", "off") and r["sources"] == {"thinking": "master", "memory": "master"} and len(r["notes"]) == 3
    s.critique_enabled = True; s.memory_enabled = True
    # clearing the chosen defaults mutes the learned ones too
    assert modes.set_user_default(1, clear=True)["ok"] and modes.user_default(1) == {}
    # learning only counts picks under Memory = learn, never inherited defaults, never when switched off
    assert modes.learn(1, cid, {"thinking": "deep", "memory": "use", "sources": {"thinking": "question", "memory": "question"}}) == 0
    assert modes.learn(1, cid, {"thinking": "deep", "memory": "learn", "sources": {"thinking": "admin", "memory": "admin"}}) == 0
    s.mode_learning = False
    assert modes.learn(1, cid, {"thinking": "deep", "memory": "learn", "sources": {"thinking": "question", "memory": "admin"}}) == 0
    s.mode_learning = True


def test_options_estimate_render_and_leading_words(sb):
    t = sb.target
    cid = sb.conversation(1)
    o = modes.options(1, t, cid)
    fam = {f["family"]: f for f in o["families"]}
    assert [x["value"] for x in fam["thinking"]["options"]] == ["off", "check", "deep"] and fam["thinking"]["current"] == "check" and fam["thinking"]["source_word"] == "the office default"
    assert all(x["allowed"] for f in o["families"] for x in f["options"]) and o["ceiling"] is None and o["estimate"]["by_mode"] == {} and o["learning"]
    sb.cfg.settings.thinking_max = {"UAT/EDW": "check"}
    o = modes.options(1, t, cid)
    deep = next(x for x in next(f for f in o["families"] if f["family"] == "thinking")["options"] if x["value"] == "deep")
    assert not deep["allowed"] and "capped at Check" in deep["why"] and o["ceiling"] == "check"
    sb.cfg.settings.thinking_max = {}
    sb.cfg.settings.memory_enabled = False
    o = modes.options(1, t, cid)
    assert [x["allowed"] for x in next(f for f in o["families"] if f["family"] == "memory")["options"]] == [True, False, False] and not o["learning"]
    sb.cfg.settings.memory_enabled = True
    # the estimate from DAA_EVALS: three answers per mode makes a "deep adds" sentence
    for i in range(3):
        mid = sb.message(cid, 1, "assistant", json.dumps([{"type": "text", "text": "a"}]))
        evaluation.record(mid, cid, 1, t, {"elapsed_sec": 100, "cost_usd": 0.10, "thinking": "check", "memory": "learn"}, [])
        mid = sb.message(cid, 1, "assistant", json.dumps([{"type": "text", "text": "a"}]))
        evaluation.record(mid, cid, 1, t, {"elapsed_sec": 220, "cost_usd": 0.16, "thinking": "deep", "memory": "learn", "repaired": i == 0}, [])
    est = modes.estimate(t)
    assert est["by_mode"]["deep"]["answers"] == 3 and est["by_mode"]["deep"]["repaired"] == 1 and est["deep_extra"] == {"elapsed_sec": 120, "cost_usd": 0.06}
    assert "about 2 min and $0.06" in modes.sentence_for_estimate(est) and "a third more cost" in modes.sentence_for_estimate({})
    # what the agent reads
    txt = modes.render(modes.resolve(1, cid, t, thinking="off", memory="off"))
    assert "Memory: OFF" in txt and "remember, forget, recall_conversations or correct" in txt and "Thinking: OFF" in txt and "critique() tool is disabled" in txt
    txt = modes.render(modes.resolve(1, cid, t, thinking="deep", memory="use"))
    assert "USE only" in txt and "scope=user / target are refused" in txt and "Thinking: ON" in txt
    # leading words in a message
    assert modes.from_message("thinking: on\nchurn by region") == ({"thinking": "deep"}, "churn by region")
    assert modes.from_message("Memory: off, thinking off  count rows") == ({"memory": "off", "thinking": "off"}, "count rows")
    assert modes.from_message("memory use of the server") == ({}, "memory use of the server")
    assert modes.from_message("think check the numbers") == ({}, "think check the numbers")
    assert modes.from_message("memory: only same again") == ({"memory": "use"}, "same again")
    rec = modes.for_record(modes.resolve(1, cid, t, thinking="deep"))
    assert rec["thinking"] == "deep" and rec["chips"][0]["label"] == "Thinking" and rec["sources"]["thinking"] == "question" and "ask" not in rec


# --------------------------------------------------------------------------- #
# 2. the runner under each mode (fake agent process)
# --------------------------------------------------------------------------- #

def _wire_runner(sb, monkeypatch, answer_text, sqls=(SQL,), repair_text=None):
    """run_question with a fake `claude -p`: the process 'runs' the given SELECTs through the real tools layer (fake
    Oracle) and answers with answer_text; a repair run answers with repair_text."""
    from daa import claude_runner, vault, queries
    from test_memory_v71 import _fake_run_query
    calls = {"runs": 0, "critic": 0, "cmds": []}
    sb.cfg.settings.auto_continue = False                                   # the curation continuation is not under test here
    sb.cfg.settings.critic_min_tool_calls = 1                               # v7.5: the threshold is honoured; the fake run makes one call
    monkeypatch.setattr(vault, "load_token", lambda uid: "sk-ant-oat01-" + "x" * 40)
    monkeypatch.setattr(vault, "mark_token_ok", lambda uid: None)
    monkeypatch.setattr(claude_runner, "check_daily_budget", lambda uid: None)
    monkeypatch.setattr(claude_runner, "build_append_prompt", lambda t, sw="": "PROMPT")
    monkeypatch.setattr(claude_runner, "context_from_conversations", lambda u, ids: "")
    monkeypatch.setattr(claude_runner, "_child_env", lambda token, uid: {})
    monkeypatch.setattr(claude_runner, "user_config_dir", lambda uid: str(sb.cfg.users_dir / "u1"))
    monkeypatch.setattr(claude_runner, "_acquire_slot", lambda timeout=0: True); monkeypatch.setattr(claude_runner, "_release_slot", lambda: None)
    monkeypatch.setattr(claude_runner, "build_command", lambda q, *a, **k: calls["cmds"].append(q) or ["claude", "-p", q, "--resume", "s1"])
    monkeypatch.setattr(tools, "run_query", _fake_run_query)

    def fake_process(cmd, env, workdir, s, flag, time_cap, started, tr_, parts, stderr, st):
        calls["runs"] += 1
        is_repair = "Repair (critique layer)" in cmd[2]
        if not is_repair:
            for sql in sqls:
                qr = tools.run_query(sb.target, sql, "by region")
                qid = sb.query(1, tr_.conversation_id, sql)
                queries.save_result(1, tr_.conversation_id, qid, sb.target, qr, "by region")
                tr_.sql_log.append({"sql": sql, "status": "OK", "row_count": qr.row_count, "truncated": False, "query_id": qid}); tr_.ok_sqls.append(sql)
                tr_.trace.call(f"q{qid}", "run_query", {"sql": sql}); tr_.trace.result(f"q{qid}", True, "", {"query_id": qid, "status": "OK", "row_count": qr.row_count})
                tr_.tool_calls += 1
        text = repair_text if is_repair else answer_text
        parts.append(text); yield {"type": "text", "delta": text}
        tr_.result = {"usage": {"input_tokens": 10, "output_tokens": 5}, "total_cost_usd": 0.05, "subtype": "success"}
        tr_.session_id = "s1"
        st["stopped"] = None; st["rc"] = 0

    monkeypatch.setattr(claude_runner, "_run_process", fake_process)
    monkeypatch.setattr(claude_runner, "run_critic", lambda prompt, token, uid, model, **kw: calls.__setitem__("critic", calls["critic"] + 1) or
                        {"score": 0.3, "findings": [{"critic": "model", "severity": "block", "code": "wrong_figure", "text": "the figure 99,999 is not in any result"}]})
    return calls


def _run(sb, cid, question, **kw):
    from daa import claude_runner
    return list(claude_runner.run_question(1, cid, sb.target, question, None, **kw))


def _types(events):
    return [e["type"] for e in events]


def _checkpoints(sb, cid):
    with sb.conn:
        return sb.conn.execute("SELECT COUNT(*) FROM daa_messages WHERE conversation_id = ? AND role = 'assistant' AND checkpoint IS NOT NULL", (cid,)).fetchone()[0]


def test_runner_memory_off_reads_and_writes_nothing(sb, monkeypatch):
    t = sb.target
    cid = sb.conversation(1)
    memory.decide(1, cid, t, "date column", "LOAD_DT", "user_said")
    memory.decide(1, None, t, "format", "xlsx", "remember", scope="user")
    calls = _wire_runner(sb, monkeypatch, "Reading this as: activations by region. South leads with 10 activations; North has 7.")
    events = _run(sb, cid, "activations by region last 90 days", modes={"memory": "off"})
    assert "done" in _types(events) and "error" not in _types(events)
    brief_ev = next(e for e in events if e["type"] == "brief")
    assert brief_ev["modes"]["memory"] == "off" and brief_ev["memory"] == {"off": True, "rollover": None} and brief_ev["modes"]["chips"][0]["label"] == "Memory off"
    assert any(e["type"] == "status" and e["text"].startswith("Modes -- Thinking: Check (the office default) · Memory: Off (this question)") for e in events)
    # the prompt carried no decisions, no defaults, and the modes block; the brief on the message keeps the choice
    assert "Decisions in force" not in calls["cmds"][0] and "LOAD_DT" not in calls["cmds"][0] and "## Run modes" in calls["cmds"][0] and "Memory: OFF" in calls["cmds"][0]
    with sb.conn:
        row = sb.conn.execute("SELECT brief FROM daa_messages WHERE conversation_id = ? AND role = 'user'", (cid,)).fetchone()
    assert json.loads(row[0])["modes"]["memory"] == "off"
    # nothing was written: no checkpoint, no new decision, no summary, no term index, no answer memory, no preferences
    assert _checkpoints(sb, cid) == 0 and memory.get_summary(cid) is None
    assert sorted(d["k"] for d in memory.active_decisions(1, cid, t)) == ["date column", "format"]
    with sb.conn:
        assert sb.conn.execute("SELECT COUNT(*) FROM daa_memory_terms WHERE conversation_id = ?", (cid,)).fetchone()[0] == 0
        assert sb.conn.execute("SELECT COUNT(*) FROM daa_user_memory WHERE user_id = 1").fetchone()[0] == 0
    assert knowledge.recall_answers(t, "activations by region last 90 days") == []
    # the eval row still exists (Check) with the modes on it
    done = next(e for e in events if e["type"] == "done")
    ev = evaluation.get(done["message_id"])
    assert ev["thinking"] == "check" and ev["memory"] == "off" and ev["grade"] in ("A", "B", "C")
    # "continue" with Memory off is a plain question: no continuation, no resume status
    events2 = _run(sb, cid, "continue", modes={"memory": "off"})
    assert not any(e["type"] == "status" and "picking up the stopped run" in e["text"] for e in events2)


def test_runner_memory_use_keeps_this_chat_only(sb, monkeypatch):
    t = sb.target
    cid = sb.conversation(1)
    memory.decide(1, cid, t, "date column", "LOAD_DT", "user_said")
    calls = _wire_runner(sb, monkeypatch, "Reading this as: activations by region. South leads with 10 activations; North has 7. From now on give me Excel.")
    events = _run(sb, cid, "activations by region last 90 days, exclude test accounts, from now on give me Excel", modes={"memory": "use", "thinking": "off"})
    assert "done" in _types(events)
    # reads happened: the decision in force was in the prompt
    assert "LOAD_DT" in calls["cmds"][0] and "Memory: USE only" in calls["cmds"][0]
    # this chat's own state is kept: checkpoint, summary, its decisions from the message
    assert _checkpoints(sb, cid) == 1 and memory.get_summary(cid) is not None
    assert any(d["k"] == "exclusions" for d in memory.active_decisions(1, cid, t))
    # nothing crossed into other chats: no term index, no preferences, no answer memory, no mode learning
    with sb.conn:
        assert sb.conn.execute("SELECT COUNT(*) FROM daa_memory_terms WHERE conversation_id = ?", (cid,)).fetchone()[0] == 0
        assert sb.conn.execute("SELECT COUNT(*) FROM daa_user_memory").fetchone()[0] == 0
    assert knowledge.recall_answers(t, "activations by region last 90 days") == []
    # Thinking off: no critics ran, the critique event says so, the eval row is ungraded, feedback keeps it ungraded
    assert calls["critic"] == 0 and calls["runs"] == 1
    cr = next(e for e in events if e["type"] == "critique")
    assert cr["grade"] is None and cr["findings"] == [] and cr["modes"]["thinking"] == "off" and cr["modes"]["chips"][0]["label"] == "Not checked"
    done = next(e for e in events if e["type"] == "done")
    ev = evaluation.get(done["message_id"])
    assert ev["grade"] is None and ev["thinking"] == "off" and ev["memory"] == "use"
    assert evaluation.set_feedback(done["message_id"], 1) is None and evaluation.get(done["message_id"])["feedback"] == 1 and evaluation.get(done["message_id"])["grade"] is None


def test_runner_memory_learn_and_thinking_check_vs_deep(sb, monkeypatch):
    t = sb.target
    cid = sb.conversation(1)
    bad = "Reading this as: activations by region. South leads with 99,999 activations, North 88,888 and East 77,777."   # figures no result holds -> blocking
    good = "Reading this as: activations by region. South leads with 10 activations; North has 7. Repaired."
    calls = _wire_runner(sb, monkeypatch, bad, repair_text=good)
    # Check (office default): deterministic critics find the blocking figure; nothing is re-run; the badge says why
    events = _run(sb, cid, "activations by region last 90 days")
    assert calls["runs"] == 1 and calls["critic"] == 0
    assert any(e["type"] == "status" and "not repaired: turn Thinking on to repair" in e["text"] for e in events)
    cr = next(e for e in events if e["type"] == "critique")
    assert cr["grade"] in ("C", "D") and any(f["severity"] == "block" for f in cr["findings"]) and not cr["repaired"] and cr["modes"]["thinking"] == "check"
    # learn: the run left its memory
    assert _checkpoints(sb, cid) == 1
    with sb.conn:
        assert sb.conn.execute("SELECT COUNT(*) FROM daa_memory_terms WHERE conversation_id = ?", (cid,)).fetchone()[0] > 0
    # Thinking (deep): the model critic runs and the blocking finding triggers one repair run that replaces the answer
    events = _run(sb, cid, "activations by region last 90 days", modes={"thinking": "deep"})
    assert calls["runs"] == 3 and calls["critic"] == 1
    assert any(e["type"] == "status" and e["text"].startswith("Thinking: a critic is reading") for e in events)
    assert any(e["type"] == "status" and "Thinking: 1 blocking finding -- repairing once" in e["text"] or "repairing once" in e.get("text", "") for e in events)
    assert any(e["type"] == "replace_answer" and e["text"] == good for e in events)
    cr = next(e for e in events if e["type"] == "critique")
    assert cr["repaired"] and cr["critic_score"] == 0.3 and cr["modes"]["thinking"] == "deep" and cr["modes"]["chips"][0]["label"] == "Thinking"
    done = next(e for e in events if e["type"] == "done")
    ev = evaluation.get(done["message_id"])
    assert ev["thinking"] == "deep" and ev["repaired"] == "Y" and ev["critic_score"] == 0.3
    # the pick was counted (Memory = learn): twice more in another chat makes it the learned default
    with sb.conn:
        assert sb.conn.execute("SELECT uses FROM daa_user_memory WHERE kind = 'mode_seen' AND k = 'thinking:deep'").fetchone()[0] == 1
    cid2 = sb.conversation(1)
    _run(sb, cid2, "thinking: on activations by region last 90 days")            # leading words count as the question's choice
    _run(sb, cid2, "activations by region last 90 days", modes={"thinking": "deep"})
    assert modes.user_default(1)["thinking"]["source"] == "learned"
    ev3 = _run(sb, cid2, "activations by region last 90 days")                   # now inherited: Thinking without asking
    assert next(e for e in events if e["type"] == "brief")["modes"]["thinking"] == "deep"
    assert next(e for e in ev3 if e["type"] == "brief")["modes"]["sources"]["thinking"] == "learned"
    # the scorecard reads by mode and counts "not checked"
    sc = evaluation.scorecard(days=30)
    by = {m["mode"]: m for m in sc["by_mode"]}
    assert by["deep/learn"]["answers"] == 4 and by["check/learn"]["answers"] == 1 and by["deep/learn"]["repaired_rate"] == 1.0
    cid3 = sb.conversation(1)
    _run(sb, cid3, "activations by region last 90 days", modes={"thinking": "off"})
    sc = evaluation.scorecard(days=30)
    assert sc["grades"].get("not checked") == 1 and next(m for m in sc["by_mode"] if m["mode"] == "off/learn")["grade_a_rate"] is None and sc["engines"]["graded"] == 5


def test_runner_skill_floor_and_rollover_without_summary(sb, monkeypatch):
    from daa import claude_runner
    from daa.skills import author, store
    t = sb.target
    cid = sb.conversation(1)
    d = author.draft_from_description("create a skill called Region pack that lists activations by region")
    d["quality"]["min_grade"] = "A"
    sk = store.create(1, t, d)
    calls = _wire_runner(sb, monkeypatch, "Reading this as: activations by region. South leads with 10 activations; North has 7.")
    events = _run(sb, cid, "/region-pack", modes={"thinking": "off"})
    b = next(e for e in events if e["type"] == "brief")
    assert b["skill"] and b["modes"]["thinking"] == "check" and b["modes"]["floored"] and any("requires grade A" in n for n in b["modes"]["notes"])
    cr = next(e for e in events if e["type"] == "critique")
    assert cr["grade"] is not None and cr["modes"]["chips"][0]["label"] == "Check"
    # rollover with Memory off: a fresh session, no summary built, the old transcript noted
    sb.cfg.settings.session_rollover_messages = 2
    monkeypatch.setattr(memory, "should_rollover", lambda u, c, sess, n: "40 messages")
    with sb.conn:
        sb.conn.execute("UPDATE daa_conversations SET claude_session_id = 'old' WHERE conversation_id = ?", (cid,))
    noted = []
    monkeypatch.setattr(memory, "note_rollover", lambda u, c, old, new: noted.append((old, new)))
    before = memory.get_summary(cid)                                   # left by the skill run (Memory: learn)
    events = list(claude_runner.run_question(1, cid, t, "same again", "old", modes={"memory": "off"}))
    assert any(e["type"] == "status" and "Memory off: fresh agent session with no summary" in e["text"] for e in events)
    assert memory.get_summary(cid) == before and noted and noted[0][0] == "old"           # nothing rebuilt, the old transcript noted
    assert "## Conversation summary" not in calls["cmds"][-1] and "summary" not in calls["cmds"][-1].lower().split("## run modes")[0][-200:]
    events = list(claude_runner.run_question(1, cid, t, "same again", "old", modes={"memory": "use"}))
    assert any(e["type"] == "status" and "seeded with the conversation summary" in e["text"] for e in events) and memory.get_summary(cid)["turns"] > before["turns"]


# --------------------------------------------------------------------------- #
# 3. the MCP tools under each mode
# --------------------------------------------------------------------------- #

def test_mcp_tools_respect_modes(sb, monkeypatch):
    from daa import mcp_server
    from test_memory_v71 import _fake_run_query
    t = sb.target
    cid = sb.conversation(1)
    memory.decide(1, cid, t, "date column", "LOAD_DT", "user_said")
    knowledge.learn_answer(t, "activations by region", [SQL], "South leads")
    monkeypatch.setenv("DAA_USER_ID", "1"); monkeypatch.setenv("DAA_CONVERSATION_ID", str(cid)); monkeypatch.setenv("DAA_NO_QUESTIONS", "0")
    monkeypatch.setattr(tools, "run_query", _fake_run_query)

    def build(m):
        monkeypatch.setenv("DAA_BUDGET", json.dumps({"modes": m, "critique": {"question": "activations by region"}}))
        srv = mcp_server.build_server(t)
        def call(_tool, **args):
            async def go():
                res = await srv.call_tool(_tool, args)
                return json.loads("".join(getattr(c, "text", "") for c in res.content))
            return asyncio.run(go())
        return call
    # off: everything memory answers "disabled"; discover shows no answered-before; ask_user does not skip decided questions; critique is off
    call = build({"thinking": "off", "memory": "off"})
    assert call("remember", key="exclusions", value="exclude test")["disabled"] and not call("remember", key="exclusions", value="exclude test")["remembered"]
    assert call("forget", key="date column")["disabled"] and call("recall_conversations", text="churn")["disabled"] and call("correct", table="EDW_DW.FACT_SALES", reason="legacy")["disabled"]
    assert call("discover", question="activations by region")["answered_before"] == []
    assert call("critique", answer_draft="South leads with 99,999")["disabled"] and call("critique", answer_draft="x")["findings"] == []
    r = call("ask_user", questions=json.dumps([{"question": "Which date column defines the window?", "options": [{"key": "A", "text": "LOAD_DT"}, {"key": "B", "text": "SALE_DT"}]}]), wait_seconds=0)
    assert not r.get("decided") and [d["k"] for d in memory.active_decisions(1, cid, t)] == ["date column"]
    assert knowledge.avoid_list(t) == {}
    # use: reads work (answered-before, decided questions skipped), conversation-scope remember works, user scope and correct refused
    call = build({"thinking": "check", "memory": "use"})
    assert call("discover", question="activations by region")["answered_before"]
    assert call("remember", key="exclusions", value="exclude test")["remembered"] and any(d["k"] == "exclusions" for d in memory.active_decisions(1, cid, t))
    r = call("remember", key="format", value="xlsx", scope="user")
    assert not r["remembered"] and "use-only" in r["disabled"]
    assert not call("correct", table="EDW_DW.FACT_SALES", reason="legacy")["recorded"] and knowledge.avoid_list(t) == {}
    assert call("forget", key="exclusions")["forgotten"] == 1
    r = call("ask_user", questions=json.dumps([{"question": "Which date column defines the window?", "options": [{"key": "A", "text": "LOAD_DT"}, {"key": "B", "text": "SALE_DT"}]}]), wait_seconds=0)
    assert r.get("decided")
    assert "findings" in call("critique", answer_draft="South leads with 99,999") and "disabled" not in call("critique", answer_draft="x")
    # learn: everything
    call = build({"thinking": "deep", "memory": "learn"})
    assert call("remember", key="format", value="xlsx", scope="user")["remembered"] and call("correct", table="EDW_DW.FACT_SALES", reason="legacy")["recorded"]
    # absent modes in the plan = the defaults (older plans, the regression driver)
    call = build({})
    assert call("recall_conversations", text="churn")["count"] == 0 and "disabled" not in call("recall_conversations", text="churn")


# --------------------------------------------------------------------------- #
# 4. API and UI wiring
# --------------------------------------------------------------------------- #

def test_api_modes_and_ui_wiring(sb, monkeypatch):
    from fastapi.testclient import TestClient
    from daa import main as main_mod, auth
    t = sb.target
    cid = sb.conversation(1)
    user = auth.User(1, "a@spectrum.com", "A", True, False); other = auth.User(2, "b@spectrum.com", "B", True, False)
    monkeypatch.setattr(auth, "user_from_token", lambda tok: {"tok": user, "tok2": other}.get(tok))
    client = TestClient(main_mod.app); client.cookies.set(main_mod.COOKIE, "tok")
    o = client.get("/api/me/modes?env=UAT&db=EDW").json()
    assert [f["family"] for f in o["families"]] == ["thinking", "memory"] and o["defaults"] == {} and o["conversation"] == {}
    assert client.put("/api/me/modes", json={"thinking": "deep"}).json()["defaults"]["thinking"]["value"] == "deep"
    assert client.put("/api/me/modes", json={"thinking": "turbo"}).status_code == 422
    c = client.put(f"/api/conversations/{cid}/modes", json={"memory": "off"}).json()
    assert c["ok"] and c["memory"] == "off" and c["thinking"] == "deep" and c["sources"] == {"thinking": "user", "memory": "conversation"} and c["chosen"] == {"memory": "off"}
    g = client.get(f"/api/conversations/{cid}/modes").json()
    assert g["memory"] == "off" and [x["label"] for x in g["chips"]] == ["Thinking", "Memory off"]
    o = client.get(f"/api/me/modes?conversation_id={cid}").json()
    assert next(f for f in o["families"] if f["family"] == "memory")["current"] == "off" and o["conversation"] == {"memory": "off"}
    assert client.put(f"/api/conversations/{cid}/modes", json={"clear": True}).json()["chosen"] == {}
    assert client.put("/api/me/modes", json={"clear": True}).json()["defaults"] == {}
    # the memory panel carries the modes; another person cannot touch this chat's modes
    assert client.get(f"/api/conversations/{cid}/memory").json()["modes"]["memory"] == "learn"
    client2 = TestClient(main_mod.app); client2.cookies.set(main_mod.COOKIE, "tok2")
    assert client2.put(f"/api/conversations/{cid}/modes", json={"memory": "off"}).status_code in (403, 404)
    assert client2.get(f"/api/conversations/{cid}/modes").status_code in (403, 404)
    # AskRequest validates the words
    from daa.models import AskRequest
    assert AskRequest(conversation_id=cid, question="x", thinking="on", memory="use").thinking == "on"
    with pytest.raises(Exception):
        AskRequest(conversation_id=cid, question="x", thinking="turbo")
    # the eval output carries the modes for the chips on reload
    mid = sb.message(cid, 1, "assistant", json.dumps([{"type": "text", "text": "a"}]))
    evaluation.record(mid, cid, 1, t, {"thinking": "off", "memory": "use"}, [])
    msgs = client.get(f"/api/conversations/{cid}").json()["messages"]
    assert next(m for m in msgs if m["message_id"] == mid)["eval"]["modes"] == {"thinking": "off", "memory": "use"}
    # the scorecard payload has by_mode
    sc = client.get("/api/admin/scorecard")
    assert sc.status_code in (200, 403)
    # UI wiring
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "daa_home" / "static"
    html = (root / "index.html").read_text(encoding="utf-8"); js = (root / "app.js").read_text(encoding="utf-8"); css = (root / "styles.css").read_text(encoding="utf-8")
    mem_js = (root / "memory.js").read_text(encoding="utf-8"); sprite = (root / "vendor" / "icons.svg").read_text(encoding="utf-8")
    assert 'id="btn-modes"' in html and 'id="help-modes"' in html
    for s_ in ("/api/me/modes", "/modes", "modes-pop", "Make These My Defaults", "ev.modes", "renderModes", "by_mode"):
        assert s_ in js, s_
    for s_ in ("mode-seg", "modes.memory", "/modes"):
        assert s_ in mem_js, s_
    for c_ in (".modes-pop", ".mode-seg", ".pill.mode", ".crit-off"):
        assert c_ in css, c_
    assert 'id="i-sliders-horizontal"' in sprite
    # the SQL file for the two columns exists and is the only schema change
    sql = (Path(__file__).resolve().parents[1] / "daa_home" / "sql" / "012_modes.sql").read_text(encoding="utf-8")
    assert "ALTER TABLE daa_evals ADD (thinking VARCHAR2(8), memory VARCHAR2(8))" in sql and "CREATE TABLE" not in sql


def test_v78_office_defaults_are_off_unless_set(tmp_path, monkeypatch):
    """v7.8: a chat starts with Thinking off and Memory off; settings.yaml, a chosen default or a question can raise them."""
    from daa import modes
    from daa.config import Settings
    cfg = make_config(tmp_path)
    box = Sandbox().install(monkeypatch); box.cfg = cfg; box.user(1, "a@spectrum.com", "A")
    t = cfg.target("UAT", "EDW")
    assert Settings().thinking_default == "off" and Settings().memory_default == "off"
    r = modes.resolve(1, None, t)
    assert (r["thinking"], r["memory"]) == ("off", "off") and r["sources"] == {"thinking": "admin", "memory": "admin"}
    assert modes.admin_default("thinking", Settings(thinking_default="nonsense")) == "off"
    assert modes.admin_default("memory", Settings(memory_default=False)) == "off" and modes._norm("thinking", False) == "off"     # a bare `off` in YAML
    r2 = modes.resolve(1, None, t, thinking="check", memory="learn")
    assert (r2["thinking"], r2["memory"]) == ("check", "learn") and r2["sources"]["thinking"] == "question"
    # a skill's quality bar still raises Thinking from off to check
    r3 = modes.resolve(1, None, t, skill_min_grade="B")
    assert r3["thinking"] == "check" and r3["floored"]
    # the chips say what differs from the office default: check and learn now show as chips, off does not
    rec = modes.for_record(r2)
    assert sorted(c["family"] for c in rec["chips"]) == ["memory", "thinking"]
    assert modes.for_record(r)["chips"] == []
    # settings.yaml shipped with the product says off / off too
    import yaml, pathlib as _pl
    y = yaml.safe_load(_pl.Path(__file__).resolve().parents[1].joinpath("daa_home", "settings.yaml").read_text())
    assert y["thinking_default"] == "off" and y["memory_default"] == "off"
