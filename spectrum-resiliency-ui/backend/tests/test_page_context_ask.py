"""Regression: a page's "Ask why" facts reach the agent, and a message with no attachment never talks about one."""
from app.copilot import claude_direct
from app.copilot.router import page_context


def test_page_context_keeps_the_page_facts_and_bounds_them():
    ctx = page_context({"page": "horizon", "product_name": "Account", "status": "LATE", "reasons": ["a", "b"], "facts": ["SLO today: 8 of 10"] + ["x"] * 30,
                        "connection": "evil", "attachments": [1], "target": "X" * 500})
    assert ctx["product_name"] == "Account" and ctx["status"] == "LATE" and ctx["reasons"] == ["a", "b"]
    assert len(ctx["facts"]) == 12 and len(ctx["target"]) == 200
    assert "connection" not in ctx and "attachments" not in ctx
    assert page_context(None) == {} and page_context("x") == {}


def test_prompt_carries_page_facts_and_forbids_phantom_attachments_and_empty_choices():
    ctx = {"page": "horizon", "facts": ["SLO today: 8 of 10 due products on time with data (80%)"], "attachments": [], "recent_turns": []}
    p = claude_direct.build_prompt("What is the SLO today?", ctx)
    assert "SLO today: 8 of 10" in p
    assert "Nothing is attached" in p and "pick from options you cannot list" in p


def test_no_attachment_note_when_something_is_attached():
    p = claude_direct.build_prompt("q", {"attachments": [{"doc_id": 1, "name": "a.xlsx"}], "attachment_text": "data"})
    assert "Nothing is attached" not in p
