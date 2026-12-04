"""The prompts the model sees must tell the truth about its tools (F10).

For every kind of message (intent) and both engines (the Data Analysis Agent 'daa' and Spectrum's own agent 'spectrum'), the tools the harness lets the model call are
computed from the same deny list that builds --disallowedTools. The notes, playbooks and skills built for that message must not instruct the model to use a tool it cannot
call. Real run: 'No such tool available: mcp__oracle__update_document' eight times in one answer.
"""
import os
import re

os.environ.setdefault("COX_EH_DEMO", "1")

import pytest

from app.copilot import claude_direct, intent_router as ir, methods, skills, tool_registry as tr
from app.daa_bridge import routing

INTENTS_ALL = list(ir.INTENTS) + ["model_design", "domain_categorise"]
ENGINES = ("daa", "spectrum")
PROBES = ["why did the load drop", "generate a dbt model from the attached mapping", "design a data model for churn", "which columns are PII", "tell me the status", "write the report"]


def _routes():
    for intent in INTENTS_ALL:
        for doc in (False, True):
            yield {"intent": intent, "build_document": doc}
            if not doc:
                yield {"intent": intent, "build_document": False, "has_document": True}       # a report already exists in the conversation


def _unconditional_unavailable(text: str, route, engine: str):
    """Tools named, and not available, on a line that does not make the step conditional ('if X is not available', 'when it is available')."""
    out = []
    for line in text.splitlines():
        if re.search(r"\bavailable\b|\bif you have\b|\bif you only have\b", line, re.I):
            continue
        out += tr.unavailable_mentions(line, route, engine)
    return sorted(set(out))


def _without_note(text: str, route, engine: str) -> str:
    return text.replace(ir.tools_note(route, engine), "")


@pytest.mark.parametrize("engine", ENGINES)
def test_every_tool_the_registry_knows_is_real_and_the_deny_lists_name_real_tools(engine):
    assert len(tr.tools(engine)) > 40
    assert set(ir.DAA_DOCUMENT_TOOLS) <= tr.tools("daa") and set(ir.SPECTRUM_DOCUMENT_TOOLS) <= tr.tools("spectrum")
    for names in ir.TOOL_DENY.values():
        assert set(names) <= tr.every_tool()


@pytest.mark.parametrize("engine", ENGINES)
def test_playbooks_never_name_a_tool_the_message_cannot_call(engine):
    bad = []
    for route in _routes():
        for q in PROBES:
            text = methods.block(q, route["intent"], engine)
            miss = _unconditional_unavailable(text, route, engine)
            if miss:
                bad.append((route["intent"], route["build_document"], q[:30], miss))
    assert not bad, bad[:8]


def test_the_data_analysis_agent_gets_its_own_tool_names_in_guidance():
    t = tr.localise("Check the tables with describe_table / find_tables, then find_tables, search_columns", "daa")
    assert "find_tables" not in t and "search_columns" not in t and "search_schema" in t
    assert "detect_anomalies" in tr.localise("detect_load_anomalies", "spectrum")


@pytest.mark.parametrize("engine", ENGINES)
def test_skills_are_loaded_with_a_list_of_the_tools_they_name_that_cannot_be_called(engine):
    for name in [r["name"] for r in skills.registry()]:
        for route in (None, {"intent": "lookup", "build_document": False}):
            r = skills.load(name, engine=engine, route=route)
            assert r["ok"]
            text = r["skill"]
            body, _, footer = text.partition("\n\n---\nTools named above that you cannot call")
            miss = tr.unavailable_mentions(body, route, engine)
            if miss:
                assert footer, (name, engine, route, miss)
                assert all(m in footer for m in miss), (name, miss, footer[:200])
            else:
                assert not footer


@pytest.mark.parametrize("engine", ENGINES)
def test_a_playbook_none_of_whose_tools_can_be_called_is_not_offered(engine):
    have = skills._load_all()
    for route in _routes():
        for intent_skill in skills.INTENT_SKILLS.get(route["intent"], []):
            if intent_skill not in have:
                continue
            offered = skills.select(intent=route["intent"], question="", surface="agent", engine=engine, route=route)
            if tr.none_available(have[intent_skill]["body"], route, engine):
                assert intent_skill not in offered
            else:
                assert intent_skill in offered or len(offered) >= 3


def test_the_spectrum_agent_is_only_promised_the_report_tools_when_a_document_is_asked_for():
    for route in _routes():
        sp = _without_note(claude_direct.system_prompt({"env": "DEV", "route": route, "limits": {}}), route, "spectrum")
        if route["build_document"] or route.get("has_document"):
            assert "write_report" in sp
        else:
            assert "write_report" not in sp and "executive_report" not in sp and "You do have that tool" not in sp, route
            assert "no file is built for this message" in sp


@pytest.mark.parametrize("engine", ENGINES)
def test_every_message_gets_the_truth_about_its_tools(engine):
    for route in _routes():
        if engine == "daa":
            text = "\n\n".join(routing.preamble_extra({**route, "question": "probe", "skills": [], "notes": ""}))
        else:
            text = claude_direct.system_prompt({"env": "DEV", "route": route, "limits": {}})
        assert "TOOLS FOR THIS MESSAGE" in text and "No such tool available" in text, (route, engine)
        denied = ir.denied_tools(route, engine)
        docs = ir.DAA_DOCUMENT_TOOLS if engine == "daa" else ir.SPECTRUM_DOCUMENT_TOOLS
        if all(t in denied for t in docs):                      # nothing open
            # no document tool open: the model is told so plainly and not to attempt or fake a file
            assert "No file can be built for this message" in text and "Do not try to write the file by hand" in text, (route, engine)
        else:
            assert "Document tools are open for this message" in text or "edit tools are open" in text


@pytest.mark.parametrize("engine", ENGINES)
def test_code_intent_notes_only_name_file_tools_that_are_open(engine):
    if engine != "daa":
        pytest.skip("the delivery note is the Data Analysis Agent engine's")
    for intent in methods.CODE_INTENTS:
        route = {"intent": intent, "build_document": False, "question": "probe", "skills": []}
        denied = set(ir.denied_tools(route, "daa"))
        note = "\n".join(routing.preamble_extra(route))
        note_wo = note.replace(ir.tools_note(route, "daa"), "")
        for t in ("deliver_project", "update_requirement_document"):
            if t in denied:
                assert t not in note_wo, (intent, t)


def test_a_document_request_without_document_tools_is_told_to_say_so_not_to_try():
    n = ir.tools_note({"intent": "lookup", "build_document": False}, "daa")
    assert "do not retry it or try similar names" in n and "say in one sentence" in n


def test_no_internal_vocabulary_in_text_shown_to_people():
    """The prompts may use any word, but the notes people can read in the answer card must not: the words below never appear in tool notes or skill text."""
    banned = re.compile(r"\bpremium\b|command center|\bcopilot\b", re.I)
    texts = [ir.tools_note(r, e) for r in _routes() for e in ENGINES] + [s["text"] for s in skills._load_all().values()] + [claude_direct._AGENT_PROMPT]
    assert not [t[:60] for t in texts if banned.search(t)]


def test_conversation_with_a_report_and_an_edit_follow_up_exposes_update_document():
    """(d) the real failure: 'add a section ...' in a conversation that already built a report."""
    for engine, tool in (("daa", "update_document"), ("spectrum", "write_report")):
        for q in ("add a section on lineage", "can you update the report with the new numbers", "why is the second chart empty?"):          # even a question keeps the edit tools
            route = ir.classify(q, has_history=True, has_report=True, engine=engine)
            assert tool in tr.exposed(route, engine), (engine, q, route["intent"], route["build_document"])
        note = ir.tools_note(ir.classify("why is the second chart empty?", has_history=True, has_report=True), engine)
        assert "Document tools are open" in note or "edit tools are open" in note or engine == "spectrum"
    # and nothing leaks the other way: without a report a plain question has no document tools
    assert "update_document" not in tr.exposed(ir.classify("why is the second chart empty?", has_history=True, has_report=False), "daa")


def test_a_partial_document_note_says_what_is_open_and_what_to_do_instead():
    n = ir.tools_note({"intent": "followup", "build_document": False, "has_document": True}, "daa")
    assert "edit tools are open" in n and "update_document" in n and "brand-new document" in n and "do not retry it or try similar names" in n
