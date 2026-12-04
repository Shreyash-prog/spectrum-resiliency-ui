"""The false 'nothing is attached' stop, scope-subset documents, the Deep notice on no-op turns, and readable step labels."""
import pytest

from app.copilot import agent_space, intent_router, modes, skills, step_labels
from daa import clarify


def _discrepancies(q, history=0, docs=None):
    from types import SimpleNamespace
    return clarify.discrepancies(q, docs or [], docs or [], {"no_questions": False}, ["report"], SimpleNamespace(code="DEV"), [], history)


@pytest.mark.parametrize("q", [
    "just give me the document for athena issue no need to relate it with null issue",
    "Give me the pdf document for the document for athena issue no need to relate it with hub null issue of premises",
    "create a PDF report of this analysis"])
def test_producing_a_document_never_asks_for_an_attachment(q):
    for history in (0, 1, 4):
        assert not any(d["code"].startswith("attachment") for d in _discrepancies(q, history))


@pytest.mark.parametrize("q", ["summarise the attached file", "check the zip I uploaded", "see attached mapping"])
def test_pointing_at_an_upload_with_none_still_asks(q):
    assert any(d["code"] == "attachment_missing" and d["severity"] == "stop" for d in _discrepancies(q, 0))


def test_a_plain_reading_request_with_earlier_turns_is_not_an_upload_reference():
    assert not clarify.points_at_supplied_file("summarise the document", 3)
    assert clarify.points_at_supplied_file("summarise the document", 0)


@pytest.mark.parametrize("q", [
    "just give me the document for athena issue no need to relate it with null issue",
    "Give me the pdf document for the document for athena issue no need to relate it with hub null issue of premises",
    "only the athena part as a separate pdf"])
def test_scope_subset_requests_make_a_new_standalone_report(q):
    r = intent_router.classify(q, has_history=True)
    assert r["intent"] == "standalone_report" and r["build_document"] is True
    assert "standalone-report-from-prior-analysis" in r["skills"]
    denied = intent_router.denied_tools(r, "daa")
    assert "build_document" not in denied and "update_document" not in denied and "run_query" not in denied


def test_a_plain_report_request_and_a_question_keep_their_routes():
    assert intent_router.classify("create a PDF report of this analysis", has_history=True)["intent"] == "report"
    assert intent_router.classify("why was the spec updated yesterday?", has_history=True)["intent"] == "why"
    assert intent_router.classify("just give me the document for athena issue", has_history=False)["intent"] == "report"


def test_the_standalone_skill_exists_and_the_playbook_is_in_the_prompt_block():
    assert any(s["name"] == "standalone-report-from-prior-analysis" for s in skills.registry())
    from app.copilot import methods
    assert "Do NOT ask for an attachment" in methods.block("give me the document for athena", "standalone_report")


def test_followups_for_a_standalone_report_offer_only_a_rebuild():
    labels = [f["label"] for f in agent_space.followups("standalone_report", 0)]
    assert labels == ["Rebuild with the latest data"]


# ------------------------------------------------------------------ the Deep notice
def test_a_clarification_or_a_free_no_op_gets_no_deep_warning():
    assert modes.deep_check("deep", 0, asked=True) is None
    assert modes.deep_check("deep", 0, cost=0.0) is None


def test_a_document_built_from_earlier_evidence_gets_a_neutral_line():
    n = modes.deep_check("deep", 0, built_file=True, evidence_date="2026-11-08")
    assert n["code"] == "built_from_earlier" and n["level"] == "info" and "no new queries" in n["text"] and "2026-11-08" in n["text"]
    assert modes.deep_check("deep", 0, intent="standalone_report")["code"] == "built_from_earlier"


def test_a_deep_data_answer_still_gets_the_warning():
    assert modes.deep_check("deep", 0)["code"] == "deep_no_queries"
    assert modes.deep_check("deep", 1)["code"] == "deep_no_crosscheck"
    assert modes.deep_check("deep", 3) is None and modes.deep_check("fast", 0) is None


# ------------------------------------------------------------------ step labels (the exact strings from the user's screenshot)
def test_labels_are_sentences_not_raw_arguments():
    ops = '[{"op":"set_theme","accent":"#0B5CAD","font":{"family":"Inter"}}]'
    assert step_labels.label("update_document", {"document": 8, "ops": ops}) == "Updated the report: theme"
    assert step_labels.label("update_document", {"document": 8, "ops": [{"op": "update_block", "id": "b649528261", "spec_patch": {"color": "x"}}]}) == "Updated the report: a block"
    assert step_labels.label("build_document", {"document": 8, "format": "html", "filename": "PREMISES_HUB_blank_RCA_2026-11-08"}) == "Built the report (HTML): PREMISES_HUB_blank_RCA_2026-11-08"
    assert step_labels.label("render_chart", {"type": "line", "title": "HUB_NM / HUB_CLLI blank % jumped from 9% to 67%"}).startswith("Drew chart: HUB_NM")
    assert step_labels.label("run_query", {"purpose": "Daily blank rate", "sql": "select 1"}) == "Daily blank rate"


def test_html_and_json_never_leak_into_a_label():
    html = '<!DOCTYPE html> <html lang="en"><head><meta charset="utf-8"><style>body{}</style>'
    lab = step_labels.label("create_file", {"format": "html", "filename": "RCA.html", "title": "RCA", "content": html})
    assert lab == "Created file RCA.html" and "<" not in lab and "DOCTYPE" not in lab
    assert "<" not in step_labels.label("create_file", {"filename": html}) and "DOCTYPE" not in step_labels.label("create_file", {"filename": html})
    for tool, arg in (("some_new_tool", {"payload": '[{"a":1}]'}), ("x", {"title": '{"a": 1}'}), ("y", {"title": "<b>bold</b> title"})):
        t = step_labels.label(tool, arg)
        assert not t.startswith(("[", "{")) and "<" not in t and len(t) <= 100


def test_labels_are_capped_and_technical_details_are_bounded_text():
    assert len(step_labels.label("run_query", {"purpose": "x" * 500})) <= 100
    assert len(step_labels.technical("update_document", {"ops": "y" * 10000})) <= 2048
