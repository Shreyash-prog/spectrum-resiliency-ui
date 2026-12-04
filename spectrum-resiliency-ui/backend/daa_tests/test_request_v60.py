"""v6.0 request engines: inference (asks, subjects, references), planning (order, budget), communication (engine
briefs), curation (contract, audit, continuation) and the document feedback interpreter; wired through intake, the
orchestrator, the MCP server (curate / document_feedback) and the runner (one bounded continuation)."""
import json
import os
import pathlib
import stat
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from conftest import make_config  # noqa: E402
from test_mcp_tools import call, server  # noqa: E402,F401  (fixture reused)

from daa import claude_runner, intake, intent, orchestrator  # noqa: E402
from daa.docs import planner as dplanner  # noqa: E402
from daa.request import communication, curation, inference, ledger, planning  # noqa: E402


def _led(items=(), turns=()):
    items = [dict(x) for x in items]
    for kind in {x["kind"] for x in items}:
        same = sorted([x for x in items if x["kind"] == kind], key=lambda x: x["when"], reverse=True)
        for i, x in enumerate(same):
            x["order"] = i
    return {"items": items, "turns": list(turns)}


T = ledger.tokens
LEDGER = _led([
    {"kind": "upload", "id": 3, "title": "SALES_A_extract.xlsx", "tokens": T("SALES_A_extract.xlsx"), "when": "2026-10-01 10:00", "doc_kind": "spreadsheet", "tables": ["edw_dw.fact_sales"]},
    {"kind": "upload", "id": 4, "title": "RETURNS_B_extract.xlsx", "tokens": T("RETURNS_B_extract.xlsx"), "when": "2026-10-01 10:01", "doc_kind": "spreadsheet", "tables": ["edw_dw.fact_returns"]},
    {"kind": "document", "id": 7, "title": "Q3 activations review", "tokens": T("Q3 activations review"), "when": "2026-10-02", "version": 2, "doc_kind": "report", "formats": ["pdf"], "built": True, "sections": ["Summary", "Findings"]},
    {"kind": "dashboard", "id": 2, "title": "Activations overview", "tokens": T("Activations overview"), "when": "2026-10-03", "version": 1, "panels": 5, "built": True, "datasets": ["activations_daily"], "panel_titles": ["By region"]},
    {"kind": "chart", "id": "m12#1", "title": "Activations by month", "tokens": T("Activations by month"), "when": "2026-10-02 11:00", "chart_type": "bar", "message_id": 12},
    {"kind": "chart", "id": "m14#1", "title": "Returns by region", "tokens": T("Returns by region"), "when": "2026-10-03 11:00", "chart_type": "pie", "message_id": 14},
], turns=[{"message_id": 11, "text": "earlier", "task_types": ["analysis"], "primary": "analysis", "when": "x"}])
DOCS = [{"doc_id": 3, "file_name": "SALES_A_extract.xlsx", "kind": "spreadsheet"}, {"doc_id": 4, "file_name": "RETURNS_B_extract.xlsx", "kind": "spreadsheet"}]
MULTI = "Give me the QA check SQLs, load logic SQLs for the SALES_A extract and a dashboard for the other extract. Also make the title of the PDF from earlier bold."


def _infer(q, docs=DOCS, led=LEDGER):
    low = q.lower()
    cons = intake._constraints(q, low)
    tt = intake._task_types(low)
    u = intent.infer(q, low, docs, cons, tt, None, True)
    return inference.infer(q, u, cons, tt, docs, led, None), u, cons


# --------------------------------------------------------------------------- inference

@pytest.mark.parametrize("text,kinds", [
    (MULTI, ["qa_sql", "etl_build", "dashboard", "report"]),
    ("1. QA sql for CR-1234\n2. impact of the CR on downstream tables\n3. a one-pager for my manager", ["qa_sql", "change_impact", "report"]),
    ("compare prod and uat for the customer table, then put the differences in excel", ["compare", "file"]),
    ("show me activations by month as a bar and line chart for the last 90 days", ["visualize"]),                 # 'bar and line' is one chart
    ("profile EDW_DW.FACT_SALES by LOAD_DT with null counts per partition and a heatmap", ["profile"]),           # 'a heatmap' is its output
    ("how many customers do we have in texas?", ["lookup"]),
])
def test_segmentation_and_classification(text, kinds):
    got = [inference.classify(c["text"].lower())["kind"] for c in inference.segment(text)]
    assert got == kinds, got


def test_multi_ask_subjects_placeholders_and_reference():
    r, _, _ = _infer(MULTI)
    assert r["multi"] and len(r["asks"]) == 4
    a1, a2, a3, a4 = r["asks"]
    assert a1["kind"] == "qa_sql" and [u["doc_id"] for u in a1["subjects"]["uploads"]] == [3] and a1["subjects"]["inherited_from"] == 2   # forward fill in the sentence
    assert a2["kind"] == "etl_build" and [u["doc_id"] for u in a2["subjects"]["uploads"]] == [3]
    assert a3["kind"] == "dashboard" and a3["engine"] == "dashboard" and [u["doc_id"] for u in a3["subjects"]["uploads"]] == [4]            # "the other extract"
    assert a4["edit"]["resolved"]["kind"] == "document" and a4["edit"]["resolved"]["id"] == 7 and a4["engine"] == "document"
    assert not r["questions"]
    groups = r["shared"]["data_groups"]
    assert [g["asks"] for g in groups] == [[1, 2], [3]] and r["shared"]["reused_data"] == 1
    assert "4 asks" in r["summary"]


def test_references_named_and_unnamed():
    r, _, _ = _infer("add a section on returns", [])                      # no artifact noun: 'section' can only be the document
    assert not r["multi"] and r["asks"][0]["edit"]["resolved"]["id"] == 7 and r["asks"][0]["kind"] == "report"
    r, _, _ = _infer("make the pie chart a bar chart", [])                # chart type picks the chart
    assert r["asks"][0]["edit"]["resolved"]["id"] == "m14#1" and not r["questions"]
    r, _, _ = _infer("fix the typo in the second chart title", [])        # ordinal
    assert r["asks"][0]["edit"]["resolved"]["id"] == "m14#1" and r["asks"][0]["edit"]["confidence"] == "high"
    r, _, _ = _infer("make it dark", [])                                  # pronoun over several kinds -> question, newest taken by default
    assert r["asks"][0]["edit"] and r["asks"][0]["edit"]["confidence"] == "low" and r["questions"] and r["questions"][0]["id"] == "ref_1"
    r, _, _ = _infer("update the dashboard: drop the pie and add a filter on channel", [])
    assert len(r["asks"]) == 1 and r["asks"][0]["edit"]["resolved"]["id"] == 2 and "filter" in r["asks"][0]["text"]       # one feedback round, merged
    r, _, _ = _infer("rebuild dashboard with dark theme", [])
    assert r["asks"][0]["edit"]["resolved"]["kind"] == "dashboard"
    r, _, _ = _infer("put the differences in excel", [])                  # 'in excel' is an output format, not a reference
    assert r["asks"][0]["edit"] is None and r["asks"][0]["kind"] == "file"


def test_missing_reference_builds_new_and_single_ask_follows_intent():
    r, u, _ = _infer("edit the dashboard to show returns", [], _led())
    assert r["asks"][0]["edit"] is None and r["asks"][0]["missing_reference"] and r["asks"][0]["kind"] == "dashboard"
    r, u, _ = _infer("I need something for my manager on last month's activations", [], _led())
    assert r["asks"][0]["kind"] == u["primary"] == "report" and r["asks"][0]["window"] == "the previous calendar month"
    r, _, _ = _infer("QA sqls and load sqls for each extract, plus a one-pager for my manager comparing them")
    assert [a["kind"] for a in r["asks"]] == ["qa_sql", "etl_build", "report"]
    assert all(len(a["subjects"]["uploads"]) == 2 for a in r["asks"])      # 'each extract' -> both attachments
    fb = inference.fallback("q", {"primary": "lookup"}, {"tables_named": []}, ["lookup"], [])
    assert fb["asks"][0]["kind"] == "lookup" and not fb["multi"]


def test_ambiguous_other_extract_asks_once():
    led = _led([{"kind": "upload", "id": i, "title": f"EXTRACT_{i}.xlsx", "tokens": T(f"EXTRACT_{i}.xlsx"), "when": f"2026-10-0{i} 10:00", "doc_kind": "spreadsheet", "tables": []} for i in (1, 2, 3)])
    docs = [{"doc_id": i, "file_name": f"EXTRACT_{i}.xlsx", "kind": "spreadsheet"} for i in (1, 2, 3)]
    r, _, _ = _infer("a dashboard for the other extract", docs, led)
    assert r["questions"] and r["questions"][0]["id"] == "subject_1" and len(r["questions"][0]["options"]) == 4
    assert r["unresolved"] and r["asks"][0]["subjects"]["unresolved"]


# --------------------------------------------------------------------------- planning / communication / curation

def test_planning_order_budget_and_compact(tmp_path):
    cfg = make_config(tmp_path)
    r, u, cons = _infer(MULTI)
    work = planning.plan(r, u, cons, DOCS)
    ids = [p["id"] for p in work["packages"]]
    assert "data:1" in ids and "data:2" in ids and "questions" in ids and "edit:4" in ids and "curate" in ids
    assert work["order"][0] == ["edit:4"] and work["order"][1] == ["data:1", "data:2"] and work["order"][2] == ["questions"]
    assert sorted(work["order"][3]) == ["build:1", "build:2", "build:3"] and work["order"][-1] == ["curate"]
    q = next(p for p in work["packages"] if p["id"] == "questions")
    assert q["engine_questions"][0]["tool"] == "dashboard_questions"
    base = {"profile": "etl_build", "effort": "high", "max_turns": 100, "time_budget_sec": 60 * 60, "phases": {"documents": 10, "deliver": 10}, "guidance": "g"}
    wide = planning.widen(base, work, cfg.settings, orchestrator.PROFILES)
    assert wide["max_turns"] > 100 and wide["time_budget_sec"] > 3600 and wide["phases"]["deliver"] > 10 and "4 asks" in wide["guidance"]
    comp = planning.compact(work, r["asks"])
    assert len(json.dumps(comp)) < 2500 and comp["asks"][3]["edit"] == {"kind": "document", "id": 7} and comp["asks"][0]["expects"] == ["file:sql|code"]
    text = planning.render(work, r["asks"])
    assert "ONCE, reused" in text and "[edit] ask 4" in text and "accuracy > time > cost" in text
    # dependencies: the file comes after the comparison
    r2, u2, c2 = _infer("compare prod and uat for the customer table, then put the differences in excel", [])
    assert r2["asks"][1]["depends_on"] == [1]
    w2 = planning.plan(r2, u2, c2, [])
    order = [pid for grp in w2["order"] for pid in grp]
    assert order.index("build:1") < order.index("build:2")


def test_engine_briefs_and_contract():
    r, u, cons = _infer(MULTI)
    work = planning.plan(r, u, cons, DOCS)
    briefs = communication.engine_briefs(r, work, u, cons, DOCS, LEDGER)
    by = {b["package"]: b["text"] for b in briefs}
    assert "doc_id 3" in by["build:1"] and "QA_" in by["build:1"] and "document_sql" in by["build:1"]
    assert "etl_plan(doc_ids=3)" in by["build:2"]
    assert "dashboard_questions" in by["build:3"] and "doc_id 4" in by["build:3"]
    assert "document_feedback(report_id=7" in by["edit:4"] and "make the title of the PDF from earlier bold" in by["edit:4"]
    assert "ONCE" in by["data:1"]
    st = communication.standalone(r["asks"][0])
    assert st.startswith("Give me the QA check SQLs") and "doc_id 3" in st
    con = curation.contract(r, work)
    assert len(con["expected"]) == 4 and con["expected"][3]["edit"] and "curate()" in " ".join(con["rules"])
    assert "Every ask must leave an artifact" in curation.render(con, True)


def test_curation_audit_and_continuation():
    work = {"asks": [{"n": 1, "kind": "qa_sql", "expects": ["file:sql|code"], "text": "QA"}, {"n": 2, "kind": "dashboard", "expects": ["dashboard"], "text": "dash"},
                     {"n": 3, "kind": "report", "expects": ["report"], "text": "pdf", "edit": {"kind": "document", "id": 7}}, {"n": 4, "kind": "lookup", "expects": ["text"], "text": "count"}], "multi": True}
    produced = {"charts": 0, "dashboards": [], "reports": [], "files": [{"kind": "sql"}], "diagrams": 0, "text": "x" * 100, "edits": {"document": [7]}, "pending_questions": False}
    aud = curation.audit(work, produced)
    st = {r["ask"]: r["status"] for r in aud["results"]}
    assert st == {1: "covered", 2: "missing", 3: "partial", 4: "covered"} and aud["coverage"] == 0.5
    prompt = curation.continuation_prompt(aud)
    assert "ask 2 (dashboard)" in prompt and "ask 3" in prompt and "do not re-ask" in prompt
    # SQL in a code block counts for a QA ask; a built document covers the edit
    aud2 = curation.audit(work, {**produced, "files": [], "text": "```sql\nSELECT COUNT(*) FROM t\n```", "dashboards": [9], "reports": [7]})
    assert {r["ask"]: r["status"] for r in aud2["results"]} == {1: "covered", 2: "covered", 3: "covered", 4: "covered"}


# --------------------------------------------------------------------------- document feedback interpreter

def test_document_interpret_feedback():
    rep = {"version": 3, "formats": ["pdf"], "sections": [{"id": "s1", "title": "Executive summary", "brief": "x"}, {"id": "s2", "title": "Findings", "brief": "y"}, {"id": "s3", "title": "Method"}, {"id": "s4", "title": "Appendix"}]}
    r = dplanner.interpret_feedback("rename the Findings section to 'Key results' and move the Method section after the appendix", rep)
    assert r["ops"] == [{"op": "rename_section", "section": "s2", "title": "Key results"}, {"op": "move_section", "section": "s3", "after": "s4"}]
    r = dplanner.interpret_feedback("add a section on returns after the findings; also give it to me as word too", rep)
    assert r["ops"][0]["op"] == "add_section" and r["ops"][0]["after"] == "s2" and r["ops"][1] == {"op": "set_outputs", "formats": ["pdf", "docx"]} and r["needs_writing"]
    r = dplanner.interpret_feedback("shorten the executive summary", rep)
    assert r["ops"][0]["op"] == "set_brief" and r["needs_writing"][0]["section"] == "s1"
    r = dplanner.interpret_feedback("make it landscape with navy headings, number the headings and add a watermark saying DRAFT", rep)
    th = {k: v for o in r["ops"] for k, v in o["theme"].items()}
    assert th["orientation"] == "landscape" and th["accent"] == "#032A50" and th["number_headings"] is True and th["watermark"] == {"text": "DRAFT"}
    assert dplanner.interpret_feedback("go back to version 2", rep)["ops"] == [{"op": "revert", "version": 2}]
    assert dplanner.interpret_feedback("undo", rep)["ops"] == [{"op": "revert", "version": 2}]
    assert dplanner.interpret_feedback("drop the pdf, markdown only", rep)["ops"] == [{"op": "set_outputs", "formats": ["md"]}]
    r = dplanner.interpret_feedback("put the logo in the header top right and use its colours", rep, ["doc:9"])
    assert r["ops"][0] == {"op": "brand", "sources": "doc:9", "use": "header,logo", "header_position": "right"} and r["ops"][1]["use"] == "palette"
    assert dplanner.interpret_feedback("remove the appendix", rep)["ops"] == [{"op": "remove_section", "section": "s4"}]
    assert dplanner.interpret_feedback('retitle the document "Q3 Activations Review"', rep)["ops"] == [{"op": "set", "title": "Q3 Activations Review"}]
    r = dplanner.interpret_feedback("make the chart on page 3 purple", rep)
    assert not r["ops"] and r["unclear"]


# --------------------------------------------------------------------------- intake / orchestrator integration

def _stub_sources(monkeypatch):
    from daa import clarify, documents, report
    monkeypatch.setattr(intake, "_subjects", lambda low, docs, target: {"candidates": [], "in_this_database": [], "not_visible": [], "name_hints": [], "hint_matches": []})
    monkeypatch.setattr(documents, "list_for_conversation", lambda c, u=None: [{"doc_id": 3, "file_name": "SALES_A_extract.xlsx", "mime_type": "x", "size_bytes": 1000, "extract_status": "READY", "message_id": 1, "created_at": "2026-10-01"},
                                                                               {"doc_id": 4, "file_name": "RETURNS_B_extract.xlsx", "mime_type": "x", "size_bytes": 1000, "extract_status": "READY", "message_id": 1, "created_at": "2026-10-01"}])
    monkeypatch.setattr(documents, "get_doc", lambda d, u: None)
    monkeypatch.setattr(documents, "outline", lambda d, u: {"entities": {"tables": ["EDW_DW.FACT_SALES"] if d == 3 else ["EDW_DW.FACT_RETURNS"]}, "kind": "spreadsheet"})
    monkeypatch.setattr(report, "list_for_conversation", lambda u, c: [{"report_id": 7, "title": "Q3 activations review", "kind": "report", "formats": ["pdf"], "version": 2, "updated_at": "2026-10-02", "sections": [{"title": "Summary"}], "last_build": {"files": [{"file_id": 55, "kind": "pdf"}]}}])
    monkeypatch.setattr(ledger, "_messages", lambda u, c: {"charts": [], "files": [], "turns": [{"message_id": 11, "text": "earlier", "task_types": ["analysis"], "primary": "analysis", "when": "x"}]})
    monkeypatch.setattr(ledger, "_files", lambda u, c: [])
    monkeypatch.setattr(clarify, "discrepancies", lambda *a, **k: [])


def test_brief_carries_request_map_plan_and_contract(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    _stub_sources(monkeypatch)
    b = intake.analyze_request(MULTI, [3, 4], 1, 5, cfg.target("UAT", "EDW"), history_messages=3)
    assert b["request"]["multi"] and len(b["request"]["asks"]) == 4
    assert "restyle" not in b["task_types"] and b["understanding"] is not None          # the design change is folded into the plan
    assert {"qa_sql", "etl_build", "dashboard", "report"} <= set(b["task_types"]) and b["playbooks"][0] == "multi_ask"
    b["plan"] = orchestrator.plan(b, cfg.settings)
    assert b["plan"]["work"]["multi"] and len(b["plan"]["work"]["asks"]) == 4 and b["plan"]["phases"]["deliver"] >= 60
    text = intake.render_brief(b)
    for needle in ("THIS MESSAGE CARRIES 4 ASKS", "## Work plan", "[edit] ask 4", "### Ask 3 -> dashboard engine", "## Answer contract", "document_feedback(report_id=7", "## Several asks in one message"):
        assert needle in text, needle
    js = json.loads(intake.to_json(b))
    assert len(intake.to_json(b)) <= 20000 and js["request"]["asks"][3]["edit"]["resolved"]["id"] == 7
    # a single plain lookup: no plan section, a one-line contract only
    b2 = intake.analyze_request("how many customers do we have in texas?", [], 1, 5, cfg.target("UAT", "EDW"))
    assert not b2["request"]["multi"] and "multi_ask" not in b2["playbooks"]
    t2 = intake.render_brief(b2)
    assert "## Work plan" not in t2 and "Expected: 1. Answer" in t2
    b2["plan"] = orchestrator.plan(b2, cfg.settings)
    assert b2["plan"]["work"]["asks"][0]["kind"] == "lookup" and b2["plan"]["profile"] == "lookup"


# --------------------------------------------------------------------------- MCP server: curate + document_feedback

def test_mcp_curate_and_document_feedback(server, monkeypatch):
    from daa import mcp_server
    monkeypatch.setenv("DAA_BUDGET", json.dumps({"max_turns": 50, "phases": {}, "work": {"multi": True, "asks": [
        {"n": 1, "kind": "visualize", "engine": "visual", "text": "a chart", "expects": ["chart"]},
        {"n": 2, "kind": "report", "engine": "document", "text": "a memo", "expects": ["report"]}]}}))
    srv = mcp_server.build_server(claude_runner.get_config().target("UAT", "EDW"))
    names = {t.name for t in __import__("asyncio").run(srv.list_tools())}
    assert {"curate", "document_feedback"} <= names
    c0 = call(srv, "curate")
    assert c0["coverage"] == 0.0 and [r["ask"] for r in c0["missing"]] == [1, 2] and "NOT yet delivered" in c0["message"]
    call(srv, "render_chart", spec=json.dumps({"type": "bar", "title": "T", "labels": ["a"], "series": [{"name": "s", "values": [1]}]}))
    c1 = call(srv, "curate")
    assert c1["covered"] == 1 and [r["ask"] for r in c1["missing"]] == [2]
    # a planned document, feedback in words, then the build covers ask 2
    plan = call(srv, "plan_document", spec=json.dumps({"title": "Memo", "kind": "memo", "formats": ["md"], "sections": [{"title": "Summary", "brief": "b"}, {"title": "Details", "brief": "d"}]}))
    rid = plan["report_id"]
    call(srv, "write_section", report_id=rid, section="s1", markdown="Summary text here.")
    call(srv, "write_section", report_id=rid, section="s2", markdown="Details text here.")
    fb = call(srv, "document_feedback", report_id=rid, text="rename the Details section to 'Findings' and add a section on risks; also as html too")
    assert fb["version"] == plan["version"] + 3 and any(o["op"] == "rename_section" for o in fb["ops"]) and "html" in fb["formats"] and fb["needs_writing"]
    assert [s["title"] for s in fb["sections"]][:2] == ["Summary", "Findings"] and fb["sections"][2]["title"].lower() == "risks"
    pv = call(srv, "document_feedback", report_id=rid, text="go back to version 1", apply=False)
    assert pv["ops"] == [{"op": "revert", "version": 1}] and "Preview" in pv["message"]
    assert call(srv, "get_document", report_id=rid)["version"] == fb["version"]                      # preview changed nothing
    call(srv, "write_section", report_id=rid, section="s3", markdown="Risks text.")
    built = call(srv, "build_document", report_id=rid, formats="md")
    assert built["ok"]
    c2 = call(srv, "curate", answer_draft="done")
    assert c2["coverage"] == 1.0 and "Every ask is covered" in c2["message"] and c2["produced"]["edits"] == {"document": 1}


# --------------------------------------------------------------------------- runner: one bounded continuation

FAKE2 = r'''#!/usr/bin/env python3
import json, sys
def out(d): print(json.dumps(d), flush=True)
resumed = "--resume" in sys.argv
prompt = sys.argv[2] if not sys.argv[2].startswith("--") else sys.stdin.read()    # v7.5: the prompt arrives on stdin
out({"type": "system", "subtype": "init", "session_id": "sess-9", "mcp_servers": [{"name": "oracle", "status": "connected"}]})
if not resumed:
    out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "mcp__oracle__render_chart", "input": {}}]}})
    out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": json.dumps({"ok": True, "chart": {"type": "bar", "title": "T", "labels": ["a"], "series": [{"name": "s", "values": [1]}]}})}]}})
    out({"type": "assistant", "message": {"content": [{"type": "text", "text": "Here is the chart."}]}})
else:
    assert "Continuation" in prompt and "ask 2" in prompt
    out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t2", "name": "mcp__oracle__create_file", "input": {"kind": "sql"}}]}})
    out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t2", "content": json.dumps({"ok": True, "file": {"file_id": 5, "file_name": "QA.sql", "kind": "sql", "size_bytes": 10}})}]}})
    out({"type": "assistant", "message": {"content": [{"type": "text", "text": "And the QA SQL file."}]}})
out({"type": "result", "subtype": "success", "is_error": False, "session_id": "sess-9", "usage": {"input_tokens": 10, "output_tokens": 5}, "total_cost_usd": 0.01, "result": "x"})
'''


def test_runner_continues_once_for_missing_ask(tmp_path, monkeypatch):
    from daa import db, vault, filegen
    cfg = make_config(tmp_path, keepalive_sec=1, idle_timeout_sec=10, question_timeout_sec=300)
    fake = tmp_path / "claude"
    fake.write_text(FAKE2)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    cfg.settings.claude_bin = str(fake)
    saved = []
    work = {"multi": True, "asks": [{"n": 1, "kind": "visualize", "engine": "visual", "text": "a chart", "expects": ["chart"]},
                                    {"n": 2, "kind": "qa_sql", "engine": "data", "text": "qa sql", "expects": ["file:sql|code"]}]}
    monkeypatch.setattr(vault, "load_token", lambda uid: "sk-ant-oat01-" + "x" * 40)
    monkeypatch.setattr(vault, "mark_token_ok", lambda uid: None)
    monkeypatch.setattr(claude_runner, "check_daily_budget", lambda uid: None)
    monkeypatch.setattr(claude_runner, "build_append_prompt", lambda t, sw="": "PROMPT")
    monkeypatch.setattr(claude_runner, "_save_message", lambda *a, **k: saved.append((a, k)) or len(saved))
    monkeypatch.setattr(claude_runner, "_save_brief", lambda *a, **k: None)
    monkeypatch.setattr(claude_runner, "_maybe_title", lambda c, q, **kw: None)
    monkeypatch.setattr(claude_runner, "_message_count", lambda c: 0)
    monkeypatch.setattr(claude_runner, "previous_brief", lambda c, m=None: None)
    monkeypatch.setattr(filegen, "attach_to_message", lambda *a, **k: None)

    def fake_compose(*a, **k):
        claude_runner._last_brief[(1, 5)] = {"task_types": ["visualize", "qa_sql"], "constraints": {}, "plan": {"profile": "visualize", "max_turns": 60, "time_budget_sec": 600, "phases": {}, "work": work}}
        return "Q"
    monkeypatch.setattr(claude_runner, "_compose_prompt", fake_compose)

    class FakeCtx:
        def __enter__(self): return object()
        def __exit__(self, *a): return False
    monkeypatch.setattr(db, "app_conn", lambda: FakeCtx())
    monkeypatch.setattr(db, "execute", lambda c, s, p=None: 1)
    events = list(claude_runner.run_question(1, 5, cfg.target("UAT", "EDW"), "a chart and qa sql", None))
    statuses = [e["text"] for e in events if e["type"] == "status"]
    assert any(s.startswith("Curation: ask 2") for s in statuses)
    cov = next(e for e in events if e["type"] == "coverage")
    assert cov["coverage"] == 1.0 and cov["continued"] is True and not cov["missing"]
    done = events[-1]
    assert done["type"] == "done" and not done["partial"] and done["coverage"]["covered"] == 2
    blocks = saved[-1][0][4]
    assert [b["type"] for b in blocks] == ["text", "chart", "file"] and "Here is the chart." in blocks[0]["text"] and "QA SQL file" in blocks[0]["text"]
    # with auto_continue off nothing is resumed and the coverage event reports the gap
    cfg.settings.auto_continue = False
    events = list(claude_runner.run_question(1, 5, cfg.target("UAT", "EDW"), "a chart and qa sql", None))
    cov = next(e for e in events if e["type"] == "coverage")
    assert cov["coverage"] == 0.5 and cov["missing"][0]["ask"] == 2 and not cov["continued"]
