"""v7.1: the memory engine -- checkpoints and continuation, decisions, rolling summary and session rollover, dataset
recipes (re-hydration, pins), learned defaults, cross-conversation recall, answer / negative memory, the runner glue,
the MCP tools and the API. The app schema is a SQLite sandbox running the real SQL (tests/sqlite_sandbox.py); the
recall and decision tests use 100+ conversations per user."""
import asyncio
import json
import os
import time
from types import SimpleNamespace

import pytest

from daa import catalog, datasets, discovery, knowledge, memory, tools
from daa.orchestrator import PHASE_OF
from conftest import make_config
from sqlite_sandbox import Sandbox, translate
from test_discovery_v70 import _cat


@pytest.fixture
def sb(tmp_path, monkeypatch):
    cfg = make_config(tmp_path, dataset_ttl_hours=24, pin_days=7, session_rollover_messages=40, session_rollover_mb=6.0)
    box = Sandbox().install(monkeypatch)
    box.cfg = cfg
    box.target = cfg.target("UAT", "EDW")
    catalog._mem.clear(); discovery._index_cache.clear()          # no catalog cached from an earlier test module
    monkeypatch.setattr(catalog, "_refresh_async", lambda target: None)
    monkeypatch.setattr(datasets, "REHYDRATE_TARGET", None)       # only the MCP server process re-hydrates
    box.user(1); box.user(2, "b@spectrum.com")
    return box


# --------------------------------------------------------------------------- #
# 1. checkpoint + continuation
# --------------------------------------------------------------------------- #

WORK = {"asks": [{"n": 1, "kind": "qa_sql", "engine": "sql", "text": "QA SQL for the activations extract", "expects": ["code"]},
                 {"n": 2, "kind": "dashboard", "engine": "dashboard", "text": "a dashboard for the sales extract", "expects": ["dashboard"]},
                 {"n": 3, "kind": "file", "engine": "file", "text": "export the result to Excel", "expects": ["file:xlsx"]}],
        "order": [["1"], ["2"], ["3"]], "multi": True}


def _audit(done):
    from daa.request import curation
    produced = {"charts": 0, "visuals": 0, "dashboards": [7] if 2 in done else [], "reports": [], "files": [{"kind": "xlsx"}] if 3 in done else [],
                "diagrams": 0, "text": "```sql\nSELECT 1\n```" if 1 in done else "short", "edits": {}, "pending_questions": False}
    return curation.audit(WORK, produced)


def test_checkpoint_and_continuation(sb):
    cid = sb.conversation(1, title="activations")
    aud = _audit({1})
    cp = memory.build_checkpoint(WORK, aud, {"charts": 0, "dashboards": [], "files": [], "reports": [], "visuals": 0, "diagrams": 0}, "Stopped by the user",
                                 [{"name": "activations", "row_count": 1200, "query_id": 5}], [{"k": "date column", "v": "LOAD_DT"}], 83.4, "extract")
    assert cp["resumable"] and cp["stopped_by"] == "Stopped by the user" and cp["last_tool"] == "extract"
    assert [a["status"] for a in cp["asks"]] == ["done", "not_started", "not_started"]
    mid = sb.message(cid, 1, "assistant", "[partial]")
    memory.save_checkpoint(mid, cp)
    loaded = memory.last_checkpoint(cid)
    assert loaded and loaded["message_id"] == mid and len(loaded["asks"]) == 3
    # continuation forms
    assert memory.continuation("continue", loaded)["mode"] == "continue"
    assert memory.continuation("Go on.", loaded)["mode"] == "continue"
    c2 = memory.continuation("continue but use UAT instead of PROD", loaded)
    assert c2["mode"] == "continue_with" and "UAT" in c2["instruction"] and len(c2["left"]) == 2
    assert memory.continuation("Resume, and make the Excel a PDF", loaded)["mode"] == "continue_with"
    assert memory.continuation("also add a chart by region", loaded)["mode"] == "additional"
    assert memory.continuation("What is the total revenue for 2025?", loaded) is None       # a new question, not a continuation
    assert memory.continuation("continue", None) is None
    text = memory.render_resume(loaded, c2)
    assert "ask 1 [qa_sql] DONE" in text and "NOT STARTED" in text and "activations (1200 rows)" in text and "UAT" in text
    # a finished run leaves a non-resumable checkpoint, which hides the old one
    done_cp = memory.build_checkpoint(WORK, _audit({1, 2, 3}), {}, None, [], [], 10)
    assert not done_cp["resumable"]
    memory.save_checkpoint(sb.message(cid, 1, "assistant", "[done]"), done_cp)
    assert memory.last_checkpoint(cid) is None
    # the runner glue: the plan's work becomes the asks left, plus the additional request
    from daa import claude_runner
    brief = {"plan": {"work": {"asks": [{"n": 1, "kind": "visualize", "engine": "chart", "text": "a chart by region", "expects": ["chart"]}], "order": [["1"]], "multi": False}, "max_turns": 40}}
    claude_runner._apply_continuation(brief, {"continuation": {"mode": "additional", "instruction": "also add a chart by region", "left": []}, "checkpoint": loaded})
    asks = brief["plan"]["work"]["asks"]
    assert [a["n"] for a in asks] == [2, 3, 4] and asks[-1]["kind"] == "visualize" and brief["plan"]["work"]["continuation"] == "additional"
    assert brief["plan"]["max_turns"] >= 60


# --------------------------------------------------------------------------- #
# 2. decisions
# --------------------------------------------------------------------------- #

def test_decisions_precedence_replace_forget(sb):
    t = sb.target
    c1, c2 = sb.conversation(1), sb.conversation(1)
    assert memory.decide(1, c1, t, "Date column", "ACTV_DT", "answer")
    assert memory.decide(1, None, t, "date column", "LOAD_DT", "remember", scope="user")
    assert memory.decide(1, None, t, "currency", "USD", "remember", scope="target")
    # conversation beats user for the same key; the user rule applies in another conversation; target facts everywhere
    d1 = {d["k"]: d for d in memory.active_decisions(1, c1, t)}
    assert d1["date column"]["v"] == "ACTV_DT" and d1["date column"]["scope"] == "conversation" and d1["currency"]["v"] == "USD"
    d2 = {d["k"]: d for d in memory.active_decisions(1, c2, t)}
    assert d2["date column"]["v"] == "LOAD_DT" and d2["date column"]["scope"] == "user"
    # another user sees nothing of it; another database does not get the target fact
    assert memory.active_decisions(2, c1, t) == []
    assert "currency" not in {d["k"] for d in memory.active_decisions(1, c2, sb.cfg.target("UAT", "ODS"))}
    # latest wins and the old one is kept, inactive, linked
    new_id = memory.decide(1, c1, t, "date column", "SNAPSHOT_DT", "correction")
    assert {d["k"]: d["v"] for d in memory.active_decisions(1, c1, t)}["date column"] == "SNAPSHOT_DT"
    assert sb.count("daa_decisions", "k='date column' AND scope='conversation'") == 2
    assert sb.count("daa_decisions", "active='N' AND replaced_by=?", (new_id,)) == 1
    # the same value again is not duplicated
    assert memory.decide(1, c1, t, "date column", "snapshot_dt", "answer") == new_id
    # forget one / all
    memory.forget(1, conversation_id=c1, key="date column")
    assert {d["k"]: d["v"] for d in memory.active_decisions(1, c1, t)}["date column"] == "LOAD_DT"   # falls back to the user rule
    memory.forget(1, conversation_id=c1)
    assert memory.forget(1, decision_id=999999) == 0
    # empty values are refused
    assert memory.decide(1, c1, t, "", "x", "answer") is None and memory.decide(1, c1, t, "k", "   ", "answer") is None


def test_decisions_from_answers_text_and_catalog(sb, monkeypatch):
    t = sb.target
    cid = sb.conversation(1)
    qset = {"questions": [{"id": "q1", "question": "Which date column should define the month?", "options": [{"key": "a", "text": "LOAD_DT"}, {"key": "b", "text": "ACTV_DT"}]},
                          {"id": "q2", "question": "Include test accounts?", "options": [{"key": "a", "text": "No"}, {"key": "b", "text": "Yes"}]}],
            "answers": [{"id": "q1", "choice": ["b"], "texts": ["ACTV_DT"]}, {"id": "q2", "choice": ["a"], "texts": [], "other": "only the TEST_ prefix ones"}]}
    assert memory.decisions_from_answers(1, cid, t, qset, message_id=3) == 2
    decs = memory.active_decisions(1, cid, t)
    byk = {d["k"]: d for d in decs}
    assert byk["which date column should define the month"]["v"] == "ACTV_DT" and byk["which date column should define the month"]["source"] == "answer"
    assert byk["include test accounts"]["v"] == "No — only the TEST_ prefix ones"
    # the same question later is answered from memory
    hit = memory.covers_question(decs, "Which date column defines the month?")
    assert hit and hit["v"] == "ACTV_DT"
    assert memory.covers_question(decs, "Which region should the dashboard focus on?") is None
    # rules in plain text
    n = memory.decisions_from_text(1, cid, t, "Use LOAD_DT as the load date. Exclude accounts with ACCT_TYPE = 'TEST'. From now on give me Excel and PDF. Don't ask me questions.", 4)
    assert n == 4
    byk = {d["k"]: d for d in memory.active_decisions(1, cid, t)}
    assert byk["load date"]["v"] == "LOAD_DT" and byk["exclusions"]["v"].startswith("exclude accounts with ACCT_TYPE")
    assert byk["standing instruction"]["scope"] == "user" and "Excel" in byk["standing instruction"]["v"]
    assert byk["questions"]["v"].startswith("do not ask")
    # a decision naming a column that is not in the catalog is flagged stale, one naming a real column is not
    cat = _cat(t); catalog._path(t).write_text(json.dumps(cat)); catalog._mem.clear()
    monkeypatch.setattr(catalog, "_refresh_async", lambda target: None)
    memory.decide(1, cid, t, "measure", "GHOST_AMT", "remember")
    decs = memory.active_decisions(1, cid, t)
    byk = {d["k"]: d for d in decs}
    assert byk["measure"].get("stale") and "GHOST_AMT" in byk["measure"]["stale"]
    assert not byk["load date"].get("stale")
    text = memory.render_decisions(decs)
    assert "(stale, not applied) measure" in text and "load date: LOAD_DT" in text


# --------------------------------------------------------------------------- #
# 3. summary + rollover
# --------------------------------------------------------------------------- #

def test_summary_and_rollover(sb, tmp_path, monkeypatch):
    t = sb.target
    cid = sb.conversation(1, title="activations by region", session="sess-old")
    brief = json.dumps({"task_types": ["analysis", "visualize"], "subjects": {"in_this_database": [{"name": "EDW_DW.FACT_ACTIVATION"}]}})
    sb.message(cid, 1, "user", "activations by region last quarter", brief)
    sb.message(cid, 1, "assistant", json.dumps([{"type": "text", "text": "The South leads with 41%..."}]))
    sb.message(cid, 1, "user", "now by channel", brief)
    sb.message(cid, 1, "assistant", json.dumps([{"type": "text", "text": "Retail is 55% of activations"}]))
    sb.conn.execute("INSERT INTO daa_query_log (user_id, conversation_id, env_code, db_code, sql_text, status, kind) VALUES (1, ?, 'UAT', 'EDW', ?, 'OK', 'QUERY')",
                    (cid, "SELECT r.REGION_NAME, COUNT(*) FROM EDW_DW.FACT_ACTIVATION f JOIN EDW_DW.DIM_REGION r ON r.REGION_KEY = f.REGION_KEY WHERE f.LOAD_DT >= DATE '2025-07-01' GROUP BY r.REGION_NAME"))
    memory.decide(1, cid, t, "date column", "LOAD_DT", "answer")
    monkeypatch.setattr("daa.request.ledger.collect", lambda u, c, h=None: {"items": [{"kind": "chart", "title": "Activations by region"}, {"kind": "file", "name": "activations.xlsx"}], "turns": []})
    s = memory.build_summary(1, cid, t)
    assert s["turns"] == 2 and "EDW_DW.FACT_ACTIVATION" in s["objects"]["tables"] and "EDW_DW.DIM_REGION" in s["objects"]["tables"]
    assert s["objects"]["date_columns"] == ["LOAD_DT"] and s["task_types"][0] == "analysis"
    assert s["decisions"] == [{"k": "date column", "v": "LOAD_DT"}] and s["artifacts"]["chart"] == ["Activations by region"]
    assert s["last"]["question"] == "now by channel" and s["last"]["answer"].startswith("Retail is 55%")
    memory.save_summary(cid, s)
    got = memory.get_summary(cid)
    assert got["upto_message_id"] == s["upto_message_id"]
    text = memory.render_summary(got)
    assert "Tables used: EDW_DW.FACT_ACTIVATION" in text and "Decisions: date column = LOAD_DT" in text and "Last question: now by channel" in text
    # rollover: by message count, by transcript size, by a missing transcript (when the layout is known); never without a session
    proj = sb.cfg.users_dir / "u1" / "projects" / "-opt-app-work"
    proj.mkdir(parents=True)
    (proj / "sess-old.jsonl").write_text("x" * 1024)
    assert memory.should_rollover(1, cid, None, 5) is None
    assert memory.should_rollover(1, cid, "sess-old", 5) is None
    # v7.5: the count that matters is the messages the live session has seen (since summary_upto_message_id), not the total
    assert memory.should_rollover(1, cid, "sess-old", 40) is None                       # the summary just covered everything
    (proj / "sess-old.jsonl").write_bytes(b"x" * (6 * 1024 * 1024 + 1))
    assert "MB" in memory.should_rollover(1, cid, "sess-old", 5)
    assert "no longer on the server" in memory.should_rollover(1, cid, "sess-gone", 5)
    # a session whose last step already read a large context starts afresh: every further step would read it again (a real follow-up used 645k tokens for two queries)
    import json as _json
    step = lambda n: _json.dumps({"type": "assistant", "message": {"usage": {"input_tokens": 10, "cache_creation_input_tokens": 990, "cache_read_input_tokens": n, "output_tokens": 5}}})
    (proj / "sess-old.jsonl").write_text(step(20_000) + "\n" + step(89_000) + "\n" + _json.dumps({"type": "user", "message": {"content": "x"}}) + "\n")
    assert memory.context_tokens(proj / "sess-old.jsonl") == 90_000
    assert "90k tokens per step" in memory.should_rollover(1, cid, "sess-old", 5)
    monkeypatch.setenv("SO_SESSION_ROLLOVER_TOKENS", "0")
    assert memory.should_rollover(1, cid, "sess-old", 5) is None
    monkeypatch.delenv("SO_SESSION_ROLLOVER_TOKENS")
    (proj / "sess-old.jsonl").write_text(step(20_000) + "\n")
    assert memory.should_rollover(1, cid, "sess-old", 5) is None
    assert "Earlier questions and answers" in text and "Asked:" in text       # the fresh session is seeded with the findings, not only the last line
    (proj / "sess-old.jsonl").write_text("x" * 1024)
    for i in range(40):
        sb.message(cid, 1, "user" if i % 2 == 0 else "assistant", f"turn {i}")
    assert "since the session started" in memory.should_rollover(1, cid, "sess-old", 44)
    # after the fresh session answered: counted, session id swapped, old transcript gone
    memory.note_rollover(1, cid, "sess-old", "sess-new")
    row = sb.conn.execute("SELECT session_rollovers, claude_session_id, summary_upto_message_id FROM daa_conversations WHERE conversation_id=?", (cid,)).fetchone()
    assert row[0] == 1 and row[1] == "sess-new" and not (proj / "sess-old.jsonl").exists()
    # the baseline moved to the latest message: the next turn does not roll over again (the v7.4 bug: every turn past 40 did)
    assert row[2] == sb.conn.execute("SELECT MAX(message_id) FROM daa_messages WHERE conversation_id=?", (cid,)).fetchone()[0]
    (proj / "sess-new.jsonl").write_text("x" * 1024)
    assert memory.should_rollover(1, cid, "sess-new", 46) is None


# --------------------------------------------------------------------------- #
# 4. learned defaults
# --------------------------------------------------------------------------- #

def test_user_defaults_gate_and_mute(sb):
    cons = {"formats": ["xlsx"], "style": ["dark"], "no_questions": True, "colors": [], "time_window": ["last 90 days"]}
    assert set(memory.preferences_from_constraints(cons)) == {("format", "xlsx"), ("style", "dark"), ("questions", "no_questions"), ("window", "last 90 days")}
    c1, c2 = sb.conversation(1), sb.conversation(1)
    memory.learn_preferences(1, c1, cons); memory.learn_preferences(1, c1, cons)
    memory.learn_preferences(1, c1, {"formats": ["xlsx"]})
    # 3 uses but one conversation: not yet a default
    d = {x["k"]: x for x in memory.user_defaults(1)}
    assert d["xlsx"]["uses"] == 3 and d["xlsx"]["conversations"] == 1 and not d["xlsx"]["default"]
    memory.learn_preferences(1, c2, {"formats": ["xlsx"]})
    d = {x["k"]: x for x in memory.user_defaults(1)}
    assert d["xlsx"]["default"] and d["xlsx"]["conversations"] == 2 and not d["dark"]["default"]
    # rendered only when the request does not already say it
    assert "also produce: xlsx" in memory.render_defaults(memory.user_defaults(1), {"formats": []})
    assert memory.render_defaults(memory.user_defaults(1), {"formats": ["xlsx"]}) == ""
    # muted: no longer a default, still listed; restored again
    assert memory.mute_preference(1, "format", "xlsx") == 1
    assert not {x["k"]: x for x in memory.user_defaults(1)}["xlsx"]["default"]
    memory.mute_preference(1, "format", "xlsx", muted=False)
    assert {x["k"]: x for x in memory.user_defaults(1)}["xlsx"]["default"]
    assert memory.user_defaults(2) == []


# --------------------------------------------------------------------------- #
# 5. cross-conversation recall over 100+ conversations
# --------------------------------------------------------------------------- #

TOPICS = ["churn dashboard by region", "activations by channel", "revenue trend monthly", "ETL load plan for ACCT_SNAPSHOT", "data quality profile of orders",
          "top 10 products by sales", "QA SQL for the billing extract", "customer lifetime value analysis", "network outage counts", "payment failures by gateway"]


def test_recall_across_conversations(sb):
    t = sb.target
    ids = []
    for i in range(120):
        topic = TOPICS[i % len(TOPICS)]
        cid = sb.conversation(1, title=f"{topic} #{i}")
        memory.index_conversation(1, cid, [f"Please build {topic} for Q{(i % 4) + 1}", f"answer about {topic.split()[0]} with tables"])
        ids.append(cid)
    # a specific one gets extra, distinctive words
    special = ids[0]
    memory.index_conversation(1, special, ["churn dashboard with the SNAPSHOT_DT fix for the South region, tenure buckets"])
    memory.save_summary(special, {"v": 1, "objects": {"tables": ["EDW_DW.FACT_CHURN"], "date_columns": ["SNAPSHOT_DT"]}, "task_types": ["dashboard"], "decisions": [{"k": "date column", "v": "SNAPSHOT_DT"}],
                                  "artifacts": {"dashboard": ["Churn by region"]}, "open": [], "last": {"question": "churn dashboard", "answer": "Built the churn dashboard with tenure buckets"}, "turns": 3})
    # the other user's conversations never appear
    other = sb.conversation(2, title="churn dashboard of someone else")
    memory.index_conversation(2, other, ["churn dashboard tenure buckets South"])
    assert sb.count("daa_memory_terms") > 120
    hits = memory.recall_conversations(1, "the churn dashboard from last month with tenure buckets", exclude=ids[5])
    assert hits and hits[0]["conversation_id"] == special and "churn" in hits[0]["matched"]
    assert all(h["conversation_id"] != other for h in hits) and len(hits) <= 3
    assert hits[0]["summary"]["decisions"][0]["v"] == "SNAPSHOT_DT"
    text = memory.render_recall(hits)
    assert f"conversation {special}" in text and "SNAPSHOT_DT" in text and "dashboard x1" in text
    # exclusion of the current conversation; unrelated words find nothing useful
    assert all(h["conversation_id"] != special for h in memory.recall_conversations(1, "churn dashboard tenure", exclude=special))
    assert memory.recall_conversations(1, "zzqx") == []
    # cue detection decides whether recall runs at all
    assert memory.CROSS_CUES.search("like we did last month for churn") and memory.CROSS_CUES.search("same as before but for UAT")
    assert memory.CROSS_CUES.search("the dashboard we built in my other chat") and not memory.CROSS_CUES.search("activations by region for 2025")
    # the block gathers everything the brief needs, cheaply
    # v7.5: a time window ("last month", "the revenue from September") is not a reference to earlier work
    assert not memory.CROSS_CUES.search("revenue last month by region") and not memory.CROSS_CUES.search("the activations from september")
    blk = memory.memory_block(1, ids[5], t, "the churn dashboard we built, same decisions", {}, messages=3)
    assert blk["recall"] and blk["recall"][0]["conversation_id"] == special and blk["continuation"] is None
    view = memory.brief_view(blk)
    assert view["recall"][0]["conversation_id"] == special and view["resuming"] is False
    # 120 conversations: the index stays bounded (<= 40 terms per conversation per indexing call)
    assert sb.count("daa_memory_terms", "conversation_id=?", (ids[1],)) <= 40


# --------------------------------------------------------------------------- #
# 6. dataset recipes: re-hydration and pins
# --------------------------------------------------------------------------- #

def _fake_run_query(target, sql, purpose, row_cap=None, timeout_sec=None, raw_values=False, **kw):
    return tools.QueryResult(columns=["REGION", "N"], rows=[["South", 10], ["North", 7]], row_count=2, truncated=False, elapsed_ms=3, sql=sql, purpose=purpose)


def test_rehydrate_and_pin(sb, monkeypatch):
    t = sb.target
    cid = sb.conversation(1)
    monkeypatch.setattr(tools, "run_query", _fake_run_query)
    out = datasets.extract(1, cid, t, "regions", "SELECT REGION, COUNT(*) N FROM EDW_DW.FACT_ACTIVATION GROUP BY REGION", "regions count")
    assert out["row_count"] == 2 and out["query_id"]
    pq, meta = datasets._paths(1, cid, "regions")
    assert pq.exists() and meta.exists()
    r = datasets.recipe(1, cid, "regions")
    assert r and r["sql"].startswith("SELECT REGION") and r["env"] == "UAT" and not r["pinned"]
    # the files expire; without a target nothing is re-hydrated (the API process), with one the rows come back from the SQL
    pq.unlink(); meta.unlink()
    assert datasets.get_meta(1, cid, "regions") is None
    monkeypatch.setattr(datasets, "REHYDRATE_TARGET", t)
    m = datasets.get_meta(1, cid, "regions")
    assert m and m["row_count"] == 2 and pq.exists()
    assert sb.count("daa_query_log", "dataset_name='regions' AND kind='EXTRACT'") == 2        # the re-extraction is logged too
    # a recipe from another database is never silently reused
    res = datasets.rehydrate_dataset(1, cid, sb.cfg.target("UAT", "ODS"), "regions")
    assert res and "not UAT/ODS" in res["error"]
    # pins
    p = datasets.pin(1, cid, "regions", True)
    assert p["pinned"] and p["kept_for"] == "7 days" and p["recipe_rows"] == 2
    assert datasets.pinned_conversations() == {(1, cid): {"regions"}}
    assert json.loads(meta.read_text())["pinned"] is True
    # purge: an unpinned dataset older than the TTL goes, the pinned one stays until pin_days
    datasets.from_rows(1, cid, "scratch", ["A"], [[1]], "temp")
    old = time.time() - 48 * 3600
    for path in datasets._dir(1, cid).iterdir():
        os.utime(path, (old, old))
    removed = datasets.purge_stale()
    assert removed == 2 and pq.exists() and not datasets._paths(1, cid, "scratch")[0].exists()
    older = time.time() - 8 * 86400
    for path in datasets._dir(1, cid).iterdir():
        os.utime(path, (older, older))
    assert datasets.purge_stale() == 2 and not pq.exists()
    # ... and once asked for again it is re-hydrated and stays pinned
    m = datasets.get_meta(1, cid, "regions")
    assert m and m["row_count"] == 2
    assert datasets.pin(1, cid, "nope", True)["error"].startswith("No dataset")
    assert datasets.pin(1, cid, "regions", False)["pinned"] is False


# --------------------------------------------------------------------------- #
# 7. answer memory and negative memory in the knowledge / discovery engines
# --------------------------------------------------------------------------- #

def test_answer_and_negative_memory(sb, monkeypatch):
    t = sb.target
    cat = _cat(t); cat["lexicon"] = discovery.mine_abbreviations(cat, min_count=1)
    catalog._path(t).write_text(json.dumps(cat)); catalog._mem.clear(); discovery._index_cache.clear()
    monkeypatch.setattr(catalog, "_refresh_async", lambda target: None)
    fp = knowledge.question_fingerprint("Show me the top 10 customers by revenue in 2025")
    assert fp == knowledge.question_fingerprint("2025: top-10 customers by revenue, please") and "10" in fp.split()
    assert knowledge.question_fingerprint("top 5 customers by revenue 2025") != fp
    sql = "SELECT ACCT_NBR, SUM(REV_AMT) FROM EDW_DW.FACT_ACTIVATION WHERE LOAD_DT >= DATE '2025-01-01' GROUP BY ACCT_NBR ORDER BY 2 DESC FETCH FIRST 10 ROWS ONLY"
    assert knowledge.learn_answer(t, "Show me the top 10 customers by revenue in 2025", [sql], "The top customer is 1001 with $4.2M")
    assert knowledge.learn_answer(t, "Show me the top 10 customers by revenue in 2025", [sql], "The top customer is 1001 with $4.2M")   # again: uses += 1
    assert sb.count("daa_knowledge", "kind='answer'") == 1
    hits = knowledge.recall_answers(t, "top 10 customers by revenue 2025")
    assert hits and hits[0]["exact"] and hits[0]["uses"] == 2 and hits[0]["tables"] == ["EDW_DW.FACT_ACTIVATION"] and hits[0]["sql"][0].startswith("SELECT ACCT_NBR")
    assert knowledge.recall_answers(t, "top 10 customers by revenue")                       # near miss still found (similarity >= .6)
    assert knowledge.recall_answers(t, "network outages by hour") == []
    assert not knowledge.learn_answer(t, "revenue", [sql], "x")                              # one word: too generic to remember
    # discover() surfaces the earlier answer
    d = discovery.discover(t, "top 10 customers by revenue 2025")
    assert d["answered_before"] and d["answered_before"][0]["exact"] and d["next"].startswith("ANSWERED BEFORE")
    # negative memory: FACT_SALES is corrected -> ranked down with the reason
    before = discovery.search(t, "sales amount by product")["matches"]
    assert before[0]["table"] == "EDW_DW.FACT_SALES"
    assert knowledge.avoid(t, "FACT_SALES", "sales live in FACT_ACTIVATION.REV_AMT here, FACT_SALES is a legacy copy")
    assert knowledge.avoid_list(t)["EDW_DW.FACT_SALES"]["times"] == 1
    after = discovery.search(t, "sales amount by product")["matches"]
    sales = next(m for m in after if m["table"] == "EDW_DW.FACT_SALES")
    sales_before = next(m for m in before if m["table"] == "EDW_DW.FACT_SALES")
    assert sales["score"] < sales_before["score"] * 0.5 and sales["why"][0].startswith("corrected before: sales live in")
    assert knowledge.unavoid(t, "FACT_SALES") == 1 and knowledge.avoid_list(t) == {}


# --------------------------------------------------------------------------- #
# 8. the runner's after-run bookkeeping, and the MCP tools
# --------------------------------------------------------------------------- #

def test_remember_run_glue(sb, monkeypatch):
    from daa import claude_runner
    t = sb.target
    cid = sb.conversation(1, title="activations", session="s1")
    sb.message(cid, 1, "user", "activations by region, exclude test accounts, give me Excel", json.dumps({"task_types": ["analysis"]}))
    mid = sb.message(cid, 1, "assistant", "[answer]")
    monkeypatch.setattr("daa.request.ledger.collect", lambda u, c, h=None: {"items": [], "turns": []})
    tr = SimpleNamespace(charts=[{"type": "bar"}], visuals=[], dashboards=[], reports=[], files=[{"kind": "xlsx", "title": "activations.xlsx"}], diagrams=[], questions=[],
                         edits={}, last_tool="create_file", ok_sqls=["SELECT REGION_KEY, COUNT(*) FROM EDW_DW.FACT_ACTIVATION GROUP BY REGION_KEY"], session_id="s1")
    work = {"asks": [{"n": 1, "kind": "analysis", "engine": "analysis", "text": "activations by region", "expects": ["chart"]},
                     {"n": 2, "kind": "file", "engine": "file", "text": "Excel", "expects": ["file:xlsx"]}], "order": [["1"], ["2"]], "multi": True}
    brief = {"constraints": {"formats": ["xlsx"], "style": [], "colors": [], "time_window": []}, "memory_block": {"decisions": []}}
    answers = {"questions": [{"id": "q1", "question": "Which date column?", "options": [{"key": "a", "text": "LOAD_DT"}]}], "answers": [{"id": "q1", "choice": ["a"], "texts": ["LOAD_DT"]}]}
    claude_runner._remember_run(1, cid, t, "activations by region, exclude test accounts, give me Excel", brief, {"work": work}, tr, "The South leads.\n\nDetails...", None, False, mid, 42.0, answers, None, "s1", "s1")
    # checkpoint saved (complete -> not resumable), decisions from the answer and from the text, preference counted, summary + index written, answer remembered
    cp = json.loads(sb.conn.execute("SELECT checkpoint FROM daa_messages WHERE message_id=?", (mid,)).fetchone()[0])
    assert not cp["resumable"] and [a["status"] for a in cp["asks"]] == ["done", "done"] and cp["last_tool"] == "create_file"
    byk = {d["k"]: d["v"] for d in memory.active_decisions(1, cid, t)}
    assert byk["which date column"] == "LOAD_DT" and byk["exclusions"].startswith("exclude test accounts")
    assert sb.count("daa_user_memory", "kind='format' AND k='xlsx'") == 1
    assert memory.get_summary(cid)["turns"] == 1 and sb.count("daa_memory_terms", "conversation_id=?", (cid,)) > 0
    assert sb.count("daa_knowledge", "kind='answer'") == 1
    # a stopped run: resumable checkpoint, nothing remembered as an answer
    mid2 = sb.message(cid, 1, "assistant", "[partial]")
    tr2 = SimpleNamespace(charts=[], visuals=[], dashboards=[], reports=[], files=[], diagrams=[], questions=[], edits={}, last_tool="extract", ok_sqls=["SELECT 1 FROM DUAL"], session_id="s1")
    claude_runner._remember_run(1, cid, t, "now by channel", {"constraints": {}}, {"work": work}, tr2, "partial text", "Stopped by the user", True, mid2, 9.0, None, "40 messages", "s1", "s2")
    cp2 = memory.last_checkpoint(cid)
    assert cp2 and cp2["resumable"] and cp2["stopped_by"] == "Stopped by the user" and cp2["message_id"] == mid2
    assert sb.count("daa_knowledge", "kind='answer'") == 1
    row = sb.conn.execute("SELECT session_rollovers, claude_session_id FROM daa_conversations WHERE conversation_id=?", (cid,)).fetchone()
    assert row[0] == 1 and row[1] == "s2"
    # the next message "continue" is recognised and the brief carries the resume block
    blk = memory.memory_block(1, cid, t, "continue", {}, messages=4)
    assert blk["continuation"]["mode"] == "continue" and "## Resume" in memory.render_memory(blk, {})
    assert "Decisions in force" in memory.render_memory(blk, {})


def test_mcp_memory_tools(sb, monkeypatch):
    from daa import mcp_server
    t = sb.target
    cid = sb.conversation(1)
    monkeypatch.setenv("DAA_USER_ID", "1"); monkeypatch.setenv("DAA_CONVERSATION_ID", str(cid))
    monkeypatch.setattr(tools, "run_query", _fake_run_query)
    cat = _cat(t); catalog._path(t).write_text(json.dumps(cat)); catalog._mem.clear(); discovery._index_cache.clear()
    monkeypatch.setattr(catalog, "_refresh_async", lambda target: None)
    srv = mcp_server.build_server(t)
    assert datasets.REHYDRATE_TARGET is t

    def call(_tool, **args):
        async def go():
            res = await srv.call_tool(_tool, args)
            return json.loads("".join(getattr(c, "text", "") for c in res.content))
        return asyncio.run(go())

    names = {x.name for x in asyncio.run(srv.list_tools())}
    for n in ("remember", "forget", "pin_dataset", "recall_conversations", "correct"):
        assert n in names and PHASE_OF[n] == "other"
    r = call("remember", key="Date column", value="LOAD_DT", scope="conversation")
    assert r["remembered"] and r["key"] == "date column"
    assert call("remember", key="x", value="y", scope="galaxy")["error"].startswith("scope must be")
    assert call("remember", key="x", value="y" * 2001, scope="user")["error"].startswith("value too long")
    # ask_user: a question already settled is not posted
    q = json.dumps([{"id": "q1", "question": "Which date column should I use?", "options": [{"text": "LOAD_DT", "recommended": True}, {"text": "ACTV_DT"}]}])
    res = call("ask_user", questions=q, wait_seconds=0)
    assert res["mode"] == "already_decided" and res["decided"][0]["decided"] == "date column: LOAD_DT" and not res["posted"]
    assert call("forget", key="date column")["forgotten"] == 1
    res = call("ask_user", questions=q, wait_seconds=0)
    assert res["posted"] is True
    # pins through the tool, correction, recall
    call("extract", name="regions", sql="SELECT REGION, COUNT(*) N FROM EDW_DW.FACT_ACTIVATION GROUP BY REGION", purpose="regions")
    assert call("pin_dataset", name="regions")["pinned"] is True
    c = call("correct", table="FACT_SALES", reason="legacy copy")
    assert c["recorded"] and c["table"] == "EDW_DW.FACT_SALES"
    memory.index_conversation(1, sb.conversation(1, title="old churn"), ["churn dashboard tenure buckets"])
    rc = call("recall_conversations", text="churn dashboard tenure")
    assert rc["count"] == 1 and rc["matches"][0]["title"] == "old churn"


# --------------------------------------------------------------------------- #
# 9. API + UI wiring
# --------------------------------------------------------------------------- #

def test_memory_api(sb, monkeypatch):
    from fastapi.testclient import TestClient
    from daa import main as main_mod, auth
    t = sb.target
    cid = sb.conversation(1, title="activations")
    memory.decide(1, cid, t, "date column", "LOAD_DT", "answer")
    memory.learn_preferences(1, cid, {"formats": ["xlsx"]}); memory.learn_preferences(1, sb.conversation(1), {"formats": ["xlsx"]}); memory.learn_preferences(1, cid, {"formats": ["xlsx"]})
    memory.save_checkpoint(sb.message(cid, 1, "assistant", "[p]"), memory.build_checkpoint(WORK, _audit({1}), {}, "Stopped by the user", [], [], 5))
    knowledge.avoid(t, "FACT_SALES", "legacy")
    monkeypatch.setattr(catalog, "_refresh_async", lambda target: None)
    user = auth.User(1, "a@spectrum.com", "A", True, False)
    monkeypatch.setattr(auth, "user_from_token", lambda tok: user if tok == "tok" else None)
    client = TestClient(main_mod.app)
    client.cookies.set(main_mod.COOKIE, "tok")
    try:
        m = client.get(f"/api/conversations/{cid}/memory").json()
        assert m["enabled"] and m["checkpoint"]["left"] == 2 and m["decisions"][0]["v"] == "LOAD_DT"
        assert m["defaults"][0]["default"] and m["avoided"][0]["table"] == "EDW_DW.FACT_SALES" and m["settings"]["pin_days"] == 7
        did = m["decisions"][0]["decision_id"]
        assert client.delete(f"/api/conversations/{cid}/memory/decisions/{did}").json()["ok"]
        assert client.delete(f"/api/conversations/{cid}/memory/decisions/{did}").status_code == 404
        assert client.delete("/api/me/memory/format/xlsx").json()["muted"] is True
        assert client.get("/api/me/memory").json()["defaults"][0]["muted"] is True
        assert client.delete("/api/me/memory/format/xlsx?restore=true").json()["muted"] is False
        assert client.delete(f"/api/conversations/{cid}/memory/avoid/EDW_DW.FACT_SALES").json()["removed"] == 1
        assert client.delete(f"/api/conversations/{cid}/memory").json()["ok"]
        m = client.get(f"/api/conversations/{cid}/memory").json()
        assert m["checkpoint"] is None and m["decisions"] == [] and m["summary"] is None
        # someone else's conversation
        assert client.get(f"/api/conversations/{sb.conversation(2)}/memory").status_code == 404
    finally:
        pass


def test_ui_wiring():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "daa_home" / "static"
    html = (root / "index.html").read_text(encoding="utf-8")
    sprite = (root / "vendor" / "icons.svg").read_text(encoding="utf-8")
    flow = (root / "flow.js").read_text(encoding="utf-8")
    mem = (root / "memory.js").read_text(encoding="utf-8")
    assert 'id="btn-memory"' in html and "/static/memory.js" in html and 'id="help-memory"' in html and "Alt</kbd>+<kbd>M" in html
    for ic in ("brain", "pin", "pin-off", "history"):
        assert f'id="i-{ic}"' in sprite
    assert '["memory", 104, 490, "brain"' in flow and '"e_dashboard_memory"' in flow
    for n in ("remember", "forget", "pin_dataset", "recall_conversations", "correct"):
        assert f'"{n}"' in flow
    for path in ("/memory/decisions/", "/api/me/memory/", "/memory/datasets/", "/memory/avoid/"):
        assert path in mem


def test_sqlite_translation():
    assert translate("SELECT a FROM t ORDER BY x DESC FETCH FIRST 5 ROWS ONLY") == "SELECT a FROM t ORDER BY x DESC LIMIT 5"
    assert translate("SELECT m, c FROM (SELECT m, c FROM t WHERE x = :c ORDER BY m DESC) WHERE ROWNUM = 1") == "SELECT m, c FROM t WHERE x = :c ORDER BY m DESC LIMIT 1"
    assert translate("UPDATE t SET n = NVL(n, 0) + 1, at = SYSTIMESTAMP") == "UPDATE t SET n = COALESCE(n, 0) + 1, at = CURRENT_TIMESTAMP"
    assert translate("SELECT DBMS_LOB.SUBSTR(content, 1500, 1) AS c FROM t") == "SELECT SUBSTR(content, 1, 1500) AS c FROM t"
