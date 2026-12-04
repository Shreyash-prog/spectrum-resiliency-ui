"""The intent router and the voice rules: a lineage question is answered in chat and no document tool is offered, a report request gets them; the question
the DAA sees is the person's own words; internal vocabulary never reaches the person."""
import os

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"

import pytest

from app.copilot import intent_router as ir, voice


@pytest.mark.parametrize("q,intent,doc", [
    ("which column is updated, from which table, and where was it first populated", "lineage", False),
    ("Why is August MRC overstated?", "why", False),
    ("give end to end analysis", "lookup", False),
    ("how many customers in September", "lookup", False),
    ("what changed since the last version", "changed", False),
    ("compare August with the backup table", "compare", False),
    ("build a PDF report of this", "report", True),
    ("Export this as Excel", "report", True),
    ("rebuild the report with the new numbers", "report", True),
])
def test_router_kinds_and_only_a_report_builds_a_document(q, intent, doc):
    r = ir.classify(q, has_history=True, has_report=True)
    assert r["intent"] == intent and r["build_document"] is doc


def test_a_short_message_leaning_on_the_answer_is_a_followup():
    assert ir.classify("and for October?", has_history=True)["intent"] == "followup"
    assert ir.classify("and for October?", has_history=False)["intent"] != "followup"


def test_scrub_removes_internal_vocabulary_everywhere():
    t = ("Reading this as a request to finish the analysis: delivering a PDF.\n## Conclusion (ask 6)\nAsks 1, 3 and 5: the end-to-end analysis\n"
         "The PDF is report 7, version 8, and (report 7) was rebuilt.\n_Claude budget: $29.86 of $25.00 used this month._\nKept: SERVICE_RT = 32.")
    out = voice.scrub_text(t)
    for bad in ("Reading this as", "ask 6", "Asks 1", "report 7", "version 8", "Claude budget"):
        assert bad.lower() not in out.lower(), (bad, out)
    assert "Conclusion" in out and "SERVICE_RT = 32" in out                      # code identifiers and numbers stay


def test_streaming_scrub_holds_a_partial_line_until_it_is_whole():
    s = voice.Scrubber()
    out = s.feed("Reading this as a request") + s.feed(" to analyse.\nThe answer is 42.\nTail with (ask 2)") + s.flush()
    assert "Reading this as" not in out and "42" in out and "ask 2" not in out


def test_document_tools_are_withheld_unless_a_report_is_asked_for(monkeypatch):
    from daa import claude_runner, critique, playbooks
    from app.daa_bridge import routing
    monkeypatch.setattr(routing, "_DONE", {"installed": False})
    monkeypatch.setattr(claude_runner, "build_command", lambda *a, **k: ["claude", "-p", a[0]])
    monkeypatch.setattr(claude_runner, "build_append_prompt", lambda *a, **k: "BASE")
    monkeypatch.setattr(claude_runner, "_save_message", lambda cid, uid, tg, role, content, *a, **k: content)
    monkeypatch.setattr(critique, "contract_critic", lambda ctx: [{"code": "reading_missing"}, {"code": "ask_heading_missing"}, {"code": "other"}])
    routing.install()
    tok = routing.set_route(ir.classify("which column is updated and from which table"), "page=copilot; mode=deep")
    try:
        cmd = claude_runner.build_command("q")
        assert "--disallowedTools" in cmd and "mcp__oracle__build_report" in cmd[cmd.index("--disallowedTools") + 1] and "mcp__oracle__create_file" in cmd[cmd.index("--disallowedTools") + 1]
        sp = claude_runner.build_append_prompt()
        assert "SESSION NOTES" in sp and "page=copilot; mode=deep" in sp and "not a request for a document" in sp and "Never write a budget" in sp
    finally:
        routing.reset_route(tok)
    tok = routing.set_route(ir.classify("build a PDF report of this"), "")
    try:
        cmd = claude_runner.build_command("q")                       # a report may use every document tool; only the code-delivery tools stay withheld
        deny = cmd[cmd.index("--disallowedTools") + 1].split(",") if "--disallowedTools" in cmd else []
        assert "mcp__oracle__build_report" not in deny and "mcp__oracle__write_section" not in deny and "mcp__oracle__deliver_project" in deny
        assert "not a request for a document" not in claude_runner.build_append_prompt()
    finally:
        routing.reset_route(tok)
    assert claude_runner._save_message(1, 1, None, "assistant", [{"type": "text", "text": "Conclusion (ask 6) in report 7, version 8"}])[0]["text"] == "Conclusion in the report"
    assert [f["code"] for f in critique.contract_critic({})] == ["other"]


def test_a_verified_claim_without_a_query_is_downgraded_to_inferred():
    t = ("- August is overstated by $618K {verified} (Q-12)\n- The patch list included customers who already had the surcharge {verified}\n"
         "- The SBPP4 figure cannot be checked here {open}")
    out = voice.scrub_text(t).split("\n")
    assert out[0].endswith("{verified} (Q-12)") and out[1].endswith("{inferred}") and out[2].endswith("{open}")


def test_asking_for_a_downloadable_file_builds_a_document_even_after_a_question():
    from app.copilot.intent_router import classify
    q = "Can you please tell in a tabular format for every column what is the Business requirement and give a document which I can download"
    r = classify(q)
    assert r["build_document"] is True and r["intent"] == "report"
    assert classify("give me a downloadable file of the failed jobs")["build_document"] is True
    # plain questions stay questions
    assert classify("what is the business requirement for every column?")["build_document"] is False


def test_a_specific_rca_brief_listing_an_executive_summary_is_not_the_portfolio_report():
    """Real server: an RCA request for one customer and product (with 'Executive Summary' as a section of the wanted HTML report) was answered with the fixed
    portfolio executive PDF by the evidence engine, with 0 tokens."""
    from app.copilot import investigator, providers
    from app.copilot.intent_router import classify
    brief = ("/detailed Please perform a detailed root cause analysis for the customer and product listed below to understand why the surcharge exists in the ICOMS source "
             "data (ALL_CUSTOMER_SERVICES@PSTAGE.WORLD) but is not reflected in EDW.CUSTOMER_PRODUCT_FACT. Customer Key: 3508509 Product Key: 15592. Expected Deliverable: "
             "A detailed HTML report focused exclusively on this customer and product, including: Executive Summary Source-to-Target Data Lineage Historical Trend Analysis")
    assert investigator.understand(brief, {})["want"] != "report"
    r = classify(brief)
    assert r["build_document"] is True and r["intent"] == "report"
    # the short plain request still gets the fixed playbook
    assert investigator.understand("create an executive report", {})["want"] == "report"
    assert investigator.understand("Give me the executive summary report", {})["want"] == "report"


def test_follow_up_asking_for_the_html_or_pdf_builds_the_document():
    """Real server: 'I want the html with all the answers it gave a detailed html document' came back with build tools stripped ('No such tool available')."""
    from app.copilot.intent_router import classify
    for q in ["I want the html with all the answers it gave a detailed html document", "I want the html", "give me the html of this", "send me the pdf",
              "Please provide the excel of all the numbers above"]:
        for hist in (False, True):
            r = classify(q, has_history=hist, has_report=hist)
            assert r["build_document"] is True, (q, hist, r)
    for q in ["what is an html report?", "can you explain how the pdf export works?", "why is the excel download slow?"]:
        assert classify(q, has_history=True)["build_document"] is False, q


def test_a_long_brief_that_mentions_sql_is_an_investigation_not_the_show_sql_shortcut():
    """Real request (CPE_MOVEMENT equipment returns, six tasks): 'Print the exact SQL you ran ... for each task give the SQL' matched the follow-up shortcut and the
    evidence engine answered 'There is no previous answer with SQL in this conversation yet' in one second."""
    from app.copilot import investigator
    brief = ("/detailed You have read-only Oracle access to the Cox EDW. Investigate how equipment returns are recorded in CHARTER.CPE_MOVEMENT. "
             "RULES: always return grouped rows with counts, never a single scalar. Print the exact SQL you ran and the number of rows returned beside every result. "
             "TASKS T1 GRAIN. Group CHARTER.CPE_MOVEMENT by COUNT(DISTINCT SNAPSHOT_DT) per serial and report the distribution. T2 DAILY VOLUME for the last 30 snapshots. "
             "T3 STATUS DOMAIN. T4 TRANSITION MATRIX. OUTPUT: for each task give the SQL, the full result grid, and one plain sentence saying what it shows. "
             "Explain anomalies you see and give a health summary of the load at the end, with a chart if it helps.")
    assert investigator.understand(brief, {})["want"] == "investigate"
    assert investigator.understand("show source SQL", {})["want"] == "show_sql"                 # the short follow-up still works
    assert investigator.understand("SELECT 1 FROM dual", {})["want"] == "sql"
