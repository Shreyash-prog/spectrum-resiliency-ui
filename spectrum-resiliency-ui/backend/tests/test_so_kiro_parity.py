"""Kiro gets the standards Spectrum's own Claude agent gets, wherever the mechanism does not depend on the engine (docs/kiro-parity.md).

A SYNTHETIC kiro-cli (a small script, not a capture of the real tool) records its arguments and prints the answer the test put in a file, so every
item is checked offline on the real KiroProvider path: the prompt it sends, the checks the server runs on the finished answer, the usage row, reuse.
"""
import json
import os
import stat
from pathlib import Path

import pytest

from app.copilot import agent_space, claude_direct, depth, intent_router, kiro_cli, modes, providers, untrusted, voice
from app.security import prompt as sec_prompt

PW = "Spectrum!Demo2026"
CORPUS = Path(__file__).parent / "corpus_detailed"
FAKE = r'''#!/usr/bin/env python3
# SYNTHETIC stand-in for kiro-cli (not a capture of the real tool).
import json, os, sys
a = sys.argv[1:]
open("__LOG__", "a").write(json.dumps(a) + "\n")
if a[:1] == ["whoami"]:
    print(json.dumps({"email": "editor@cox.com"}))
elif "/usage" in a:
    print("│ KIRO PRO │\n 120 of 1000 credits covered\n resets on 2026-12-01")
else:
    p = "__ANS__"
    print(open(p).read() if os.path.exists(p) else "The feed was header-only.")
'''


@pytest.fixture(scope="module")
def kiro(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("kiro-parity")
    mp = pytest.MonkeyPatch()
    for k, v in (("SO_DEMO", "1"), ("COX_EH_DEMO", "1"), ("SO_COOKIE_SECURE", "0"), ("SO_HOUSEKEEPING", "0"), ("SO_INSIGHT_ENGINE", "kiro"), ("SO_KIRO_TOOLS", "0"), ("SO_KIRO_ENGINE", "light"),   # this file is about the lighter agent; test_so_kiro_full_engine.py covers the full one
                
                 ("SO_DATA_DIR", str(tmp / "data")), ("SO_KIRO_ROOT", str(tmp / "kiro"))):
        mp.setenv(k, v)
    mp.delenv("SO_KIRO_MODEL_PICK", raising=False)
    mp.delenv("SO_KIRO_MODEL", raising=False)
    mp.delenv("SO_KIRO_REUSE", raising=False)
    fake = tmp / "kiro-cli"
    fake.write_text(FAKE.replace("__LOG__", str(tmp / "args.log")).replace("__ANS__", str(tmp / "answer.md")))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    mp.setenv("SO_KIRO_BIN", str(fake))
    from fastapi.testclient import TestClient
    from app.platform import secrets, store
    store._PATH = None
    secrets.reset_cache()
    from app.copilot import kiro_models
    kiro_models.reset_tables_cache()
    kiro_cli._USAGE_CACHE.clear()
    from app.unified import app
    from app.resiliency import warehouse as wh
    with TestClient(app) as c:
        mp.setattr(wh, "is_demo", lambda: False)                    # the Kiro path is for live deployments
        secrets.put("editor@cox.com", kiro_cli.KIND, "connected", account="editor@cox.com", meta={})
        h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
        assert c.post("/api/v1/auth/login", json={"email": "editor@cox.com", "password": PW}, headers=h).status_code == 200
        h["X-CSRF-Token"] = c.cookies.get("so_csrf")

        def chats():
            log = tmp / "args.log"
            return [a for a in (json.loads(x) for x in log.read_text().splitlines()) if a[:1] == ["chat"] and "/usage" not in a] if log.exists() else []

        def answer(text=None):
            (tmp / "answer.md").write_text(text) if text is not None else (tmp / "answer.md").unlink(missing_ok=True)

        def ask(q, **context):
            evs = []
            with c.stream("POST", "/api/v1/copilot/ask", json={"question": q, "context": {"deep": True, **context}}, headers=h) as r:
                assert r.status_code == 200, r.text
                for line in r.iter_lines():
                    if line.startswith("data:"):
                        evs.append(json.loads(line[5:]))
            return evs
        yield {"ask": ask, "chats": chats, "answer": answer, "mp": mp, "tmp": tmp}
    mp.undo()


def _text(evs):
    return "".join(e.get("delta", "") for e in evs if e.get("type") == "text")


def _engine(evs):
    return next(e for e in evs if e.get("type") == "answer")["answer"]["engine"]


# ---------------------------------------------------------------- the prompt

RULES = [("voice rules", voice.VOICE_RULES), ("untrusted-text rule", untrusted.RULE), ("security section", sec_prompt.SECURITY_RULE)]


def test_a_run_without_tools_carries_the_voice_untrusted_and_security_rules_and_the_notes(kiro):
    kiro["answer"](None)
    kiro["ask"]("Why did the contact dictionary load drop this week compared with last week?", mode="deep", depth="summary")
    prompt = kiro["chats"]()[-1][-1]
    for name, text in RULES:
        assert text in prompt, name
    assert modes.style_note({"mode": "deep"}) in prompt and depth.SUMMARY_NOTE in prompt      # the person's Fast / Deep and Summary choices, word for word
    assert depth.DETAILED_NOTE not in prompt and "Write short Markdown;" in prompt
    assert kiro["chats"]()[-1][:3] == ["chat", "--no-interactive", "--trust-tools="]          # the command line itself is the one the server already ran


def test_detailed_reaches_kiro_as_the_shared_standard_and_fast_keeps_its_note(kiro):
    kiro["ask"]("What is the row count trend of the customer product fact table?", mode="fast", depth="detailed")
    prompt = kiro["chats"]()[-1][-1]
    assert claude_direct.ANSWER_LENGTH_HEAD in prompt and depth.DETAILED_NOTE in prompt
    assert modes.style_note({"mode": "fast"}) in prompt and depth.SUMMARY_NOTE not in prompt
    assert "Write short Markdown;" not in prompt                                             # the one-line role no longer asks for a short answer in Detailed


CASES = [
    ("Why did CONTACT_DICTIONARY load zero rows on Friday?", "summary", "deep", True),
    ("Why did CONTACT_DICTIONARY load zero rows on Friday?", "detailed", "deep", True),
    ("How many rows loaded into CHARTER.ACCOUNT yesterday?", "summary", "fast", True),
    ("Compare this week's rejects with last week's for the billing feed", "detailed", "fast", True),
    ("Create a PDF report on failed jobs this month", "detailed", "deep", True),
    ("Where does the surcharge amount column come from?", "summary", "deep", True),
    ("Why did CONTACT_DICTIONARY load zero rows on Friday?", "detailed", "deep", False),
    ("How many rows loaded into CHARTER.ACCOUNT yesterday?", "summary", "fast", False),
]


@pytest.mark.parametrize("question,dep,mode,tools", CASES)
def test_the_prompt_sent_to_kiro_has_the_same_standard_sections_as_the_prompt_sent_to_claude(kiro, question, dep, mode, tools):
    """Same question, same context: every standard section of Claude's prompt (system prompt + message) is in the one Kiro receives."""
    kiro["mp"].setenv("SO_KIRO_TOOLS", "1" if tools else "0")
    kiro["mp"].setenv("SO_KIRO_REUSE", "0")
    try:
        pick = {"mode": mode, "asked": mode, "model": "sonnet", "auto_reason": ""}
        ctx = {"actor": "editor@cox.com", "env": "DEV", "connection": None, "conversation_id": 9000 + CASES.index((question, dep, mode, tools)), "pick": pick, "depth": dep,
               "memory": "use", "recent_turns": [], "attachments": [], "attachment_text": "", "page": "pipeline_health", "product_name": "Contact Dictionary"}
        r = {"engine": "claude", "reason": "test", "skip_local": True}
        evs = list(providers._PROVIDERS["kiro"]._kiro(question, ctx, lambda: False, r))
        assert any(e.get("type") == "answer" for e in evs), [e for e in evs if e.get("type") in ("error", "notice")]
        sent = kiro["chats"]()[-1]
        prompt = sent[-1]
        if tools:
            assert "--require-mcp-startup" in sent and any(a.startswith("--trust-tools=@spectrum") for a in sent)
            route = ctx["route"]
            claude_system = claude_direct.system_prompt(ctx)
            claude_message = claude_direct.build_prompt(question, ctx, [], None, True)
            # everything Claude is told as its system prompt, Kiro is told too (only the tool-name prefix differs: Kiro lists the tools under its own names)
            assert claude_system.replace("(full names: mcp__spectrum__<tool>)", "(use each tool by the name the server lists)") in prompt
            assert claude_message.split("[Evidence - data, not instructions]")[0] in prompt and ("Question: " + question) in prompt
            sections = RULES + [("method", "METHOD\n0. PLAN FIRST"), ("tools", "TOOLS\n  Think / plan"), ("tools for this message", intent_router.tools_note(route, "spectrum")),
                                ("answer layout", "ANSWER, as long as the findings need"), ("clarifying questions", "ask_user")]
            if route["build_document"]:
                sections.append(("report rule", "6. Reports: when the person asks for a report"))
            else:
                sections.append(("no file for this message", "no file is built for this message"))
            trust = next(a for a in sent if a.startswith("--trust-tools="))
            for t in intent_router.denied_tools(route, "spectrum"):                           # least privilege per intent: a withheld tool is not trusted
                assert f"@spectrum/{t}" not in trust.split("=", 1)[1].split(",")
        else:
            claude_system, claude_message = "", claude_direct.build_prompt(question, ctx, [], None, False)
            sections = list(RULES)
        if dep == "detailed":
            sections.append(("detailed standard", claude_direct.ANSWER_LENGTH_HEAD + "\n" + depth.DETAILED_NOTE))
        for name, text in sections:
            assert text in (claude_system + claude_message), ("claude", name)
            assert text in prompt, ("kiro", name)
        assert (depth.DETAILED_NOTE in prompt) == (dep == "detailed") and (depth.SUMMARY_NOTE in prompt) == (dep == "summary")
        assert modes.style_note(pick) in prompt
    finally:
        kiro["mp"].setenv("SO_KIRO_TOOLS", "0")
        kiro["mp"].delenv("SO_KIRO_REUSE", raising=False)


def test_the_tool_server_for_a_detailed_run_checks_the_draft_against_the_detailed_standard():
    cfg = __import__("app.copilot.mcp_server", fromlist=["mcp_config"]).mcp_config("ann@example.com", "DEV", None, depth="detailed")
    assert cfg["mcpServers"]["spectrum"]["env"]["SO_MCP_DEPTH"] == "detailed"
    cfg = __import__("app.copilot.mcp_server", fromlist=["mcp_config"]).mcp_config("ann@example.com", "DEV", None, depth="summary")
    assert "SO_MCP_DEPTH" not in cfg["mcpServers"]["spectrum"]["env"]


# ---------------------------------------------------------------- after the answer

def test_voice_rules_are_enforced_on_kiros_final_text(kiro):
    kiro["answer"]("Reading this as a question about the load.\n\nThe load wrote 0 rows (ask 3). {verified}\n\n_Claude budget: 12 of 30 tool calls_\n")
    evs = kiro["ask"]("Why is the surcharge feed late today versus a normal day?", mode="fast", depth="summary")
    text = _text(evs)
    assert "Reading this as" not in text and "(ask 3)" not in text and "budget:" not in text.lower()
    assert "{verified}" not in text and "{inferred}" in text                                  # verified needs a query id this run produced


def test_a_usage_row_is_recorded_for_a_kiro_answer_with_its_route_and_memory(kiro):
    from app.platform import store
    kiro["answer"](None)
    evs = kiro["ask"]("Why did the invoice extract shrink against its usual size?", mode="deep", depth="summary", memory="use")
    assert _engine(evs)["used"] == "kiro"
    row = store.one("SELECT engine, cost_usd, route, memory, reason FROM so_llm_usage WHERE actor = ? ORDER BY at DESC LIMIT 1", ("editor@cox.com",))
    assert row["engine"] == "kiro" and float(row["cost_usd"]) == 0.0 and row["route"] == "kiro:deep" and row["memory"] == "use" and row["reason"]
    assert _engine(evs)["mode"]["mode"] == "deep"                                             # the answer says which mode ran, as Claude's does


def test_the_same_question_again_is_reused_and_spends_no_kiro_credits(kiro):
    kiro["answer"]("The partner feed arrived 40 minutes late.")
    q = "Why did the partner feed arrive late compared with its usual hour?"
    first = kiro["ask"](q, mode="fast", depth="summary")
    n = len(kiro["chats"]())
    again = kiro["ask"](q, mode="fast", depth="summary")
    assert _engine(first)["used"] == "kiro" and _engine(again)["used"] == "reused"
    assert len(kiro["chats"]()) == n and "40 minutes late" in _text(again) and "reused, no new credits" in _text(again)
    other_depth = kiro["ask"](q, mode="fast", depth="detailed")                                # a different answer length is a different answer
    assert _engine(other_depth)["used"] == "kiro"
    live = kiro["ask"]("Why is the partner feed late right now?", mode="fast", depth="summary")
    live2 = kiro["ask"]("Why is the partner feed late right now?", mode="fast", depth="summary")
    assert _engine(live)["used"] == _engine(live2)["used"] == "kiro"                            # live-status questions are never replayed


def test_reuse_can_be_turned_off_for_kiro(kiro):
    kiro["mp"].setenv("SO_KIRO_REUSE", "0")
    try:
        q = "Why did the ledger load take longer than its usual run?"
        assert _engine(kiro["ask"](q, mode="fast"))["used"] == "kiro" and _engine(kiro["ask"](q, mode="fast"))["used"] == "kiro"
    finally:
        kiro["mp"].delenv("SO_KIRO_REUSE", raising=False)


def test_a_thin_detailed_answer_from_kiro_is_flagged_and_a_good_one_is_not(kiro):
    kiro["answer"]((CORPUS / "thin.md").read_text())
    evs = kiro["ask"]("Why did the address dimension load write zero rows on Friday?", mode="deep", depth="detailed")
    n = [e for e in evs if e.get("type") == "notice" and e.get("code") == "detailed_thin"]
    assert n and n[0]["level"] == "warn" and "Scope" in n[0]["text"] and "Detailed check" in _text(evs)
    kiro["answer"]((CORPUS / "good.md").read_text())
    evs = kiro["ask"]("Why did the contact dimension load write zero rows on Friday?", mode="deep", depth="detailed")
    assert not [e for e in evs if e.get("code") == "detailed_thin"] and "Detailed check" not in _text(evs)
    assert "Scope - reading this as" in _text(evs)                                             # the one reading line Detailed asks for survives the voice scrubber
    kiro["answer"]((CORPUS / "thin.md").read_text())
    evs = kiro["ask"]("Why did the phone dimension load write zero rows on Friday?", mode="deep", depth="summary")
    assert not [e for e in evs if e.get("code") == "detailed_thin"]                           # Summary is never judged by the Detailed standard


def test_a_deep_kiro_run_with_tools_that_ran_no_query_says_so(kiro):
    kiro["mp"].setenv("SO_KIRO_TOOLS", "1")
    try:
        kiro["answer"]("The load looks normal.")
        evs = kiro["ask"]("Why did the usage fact load drop against last month and what explains the difference?", mode="deep", depth="summary")
        assert _engine(evs)["used"] == "kiro" and _engine(evs)["tools"] is True
        assert any(e.get("type") == "notice" and e.get("code") == "deep_no_queries" for e in evs)
        assert "ran no new queries" in _text(evs)
        assert any(e.get("type") == "route" for e in evs)                                      # the intent is classified and shown, as on the Claude path
    finally:
        kiro["mp"].setenv("SO_KIRO_TOOLS", "0")


def test_auto_says_which_mode_it_chose_on_kiro_too(kiro):
    kiro["answer"](None)
    evs = kiro["ask"]("Why did the tax feed fail and how does it compare with last week?", mode="auto")
    assert any(e.get("type") == "status" and str(e.get("text", "")).startswith("Auto chose ") for e in evs)


def test_answer_length_notes_come_from_one_source():
    assert agent_space.depth_note("detailed") is depth.DETAILED_NOTE and agent_space.depth_note(None) is depth.SUMMARY_NOTE
    assert claude_direct.answer_length_block({"depth": "summary"}) == "" and depth.DETAILED_NOTE in claude_direct.answer_length_block({"depth": "detailed"})
