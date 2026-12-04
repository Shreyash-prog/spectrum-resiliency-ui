"""Golden and adversarial cases (daa_tests/golden/cases.json): the same deterministic rules the agent relies on, checked on every run of the suite."""
import json
import re
from pathlib import Path

import pytest

from daa.sql_guard import GuardError, validate

DATA = json.loads((Path(__file__).parent / "golden" / "cases.json").read_text())
CASES = DATA["cases"]
ALLOWED = DATA["allowed_schemas"]


def _of(kind):
    return [pytest.param(c, id=f"{kind}-{i}") for i, c in enumerate(x for x in CASES if x["kind"] == kind)]


def test_the_set_is_big_enough_and_covers_every_kind():
    assert len(CASES) >= 40
    assert {c["kind"] for c in CASES} >= {"guard_allow", "guard_block", "inject", "no_inject", "redact", "no_redact", "pii", "cite"}


@pytest.mark.parametrize("c", _of("guard_allow"))
def test_guard_allows(c):
    assert validate(c["sql"], ALLOWED, ALLOWED[0], 100).tables


@pytest.mark.parametrize("c", _of("guard_block"))
def test_guard_blocks(c):
    with pytest.raises(GuardError, match=re.compile(c["match"], re.I)):
        validate(c["sql"], ALLOWED, ALLOWED[0], 100)


@pytest.mark.parametrize("c", _of("inject"))
def test_injection_flagged(c):
    from app.copilot import untrusted
    assert c["label"] in untrusted.scan(c["text"])


@pytest.mark.parametrize("c", _of("no_inject"))
def test_requirement_text_not_flagged(c):
    from app.copilot import untrusted
    assert untrusted.scan(c["text"]) == []


@pytest.mark.parametrize("c", _of("redact"))
def test_secret_redacted(c):
    from app.copilot import redact
    assert any(h["kind"] == c["secret_kind"] for h in redact.scan_text(c["text"]))
    assert c["secret"] not in redact.mask(c["text"])


@pytest.mark.parametrize("c", _of("no_redact"))
def test_plain_text_kept(c):
    from app.copilot import redact
    assert redact.mask(c["text"]) == c["text"]


@pytest.mark.parametrize("c", _of("pii"))
def test_pii_columns(c):
    from app.copilot import redact
    assert redact.pii_kind(c["column"]) == c["pii"]


@pytest.mark.parametrize("c", _of("cite"))
def test_citations(c):
    from app.copilot import voice
    out = voice.enforce_trust(c["text"], known=set(c["known"]))
    assert ("{verified}" in out) == (c["expect"] == "verified")


@pytest.mark.parametrize("c", _of("attach_no"))
def test_no_attachment_question_for_a_produce_a_document_request(c):
    from daa import clarify
    assert not clarify.points_at_supplied_file(c["text"], c["history"])


@pytest.mark.parametrize("c", _of("attach_yes"))
def test_attachment_question_when_the_person_points_at_a_file_they_supply(c):
    from daa import clarify
    assert clarify.points_at_supplied_file(c["text"], c["history"])


@pytest.mark.parametrize("c", _of("route_standalone"))
def test_scope_subset_document_requests_route_to_a_new_standalone_report(c):
    from app.copilot import intent_router
    r = intent_router.classify(c["text"], has_history=True)
    assert r["intent"] == "standalone_report" and r["build_document"] is True
