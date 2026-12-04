"""route(): which engine answers a request for a report, with Claude leading and not leading (F9)."""
import os

os.environ.setdefault("COX_EH_DEMO", "1")

import pytest

from app.copilot import budget, investigator, providers


SUBJECT_REPORTS = ["create a report on failed jobs", "make a report for the CFO", "generate a report of ETL failures yesterday", "build a report of incidents for Acme last month"]
EXEC_REPORTS = ["Create an executive report", "give me the executive summary report", "generate an executive summary", "build the portfolio report"]


@pytest.mark.parametrize("q", SUBJECT_REPORTS)
def test_a_report_on_a_subject_is_not_the_fixed_portfolio_pdf(q):
    assert investigator.understand(q, {})["want"] != "report"


@pytest.mark.parametrize("q", EXEC_REPORTS)
def test_an_executive_report_request_is_the_fixed_playbook(q):
    assert investigator.understand(q, {})["want"] == "report"


def test_a_long_brief_that_lists_an_executive_summary_is_an_investigation():
    brief = ("Please perform a root cause analysis for customer 3508509 and product 15592 on EDW.CUSTOMER_PRODUCT_FACT. Expected Deliverable: A detailed HTML report including: "
             "Executive Summary, Lineage, Trend Analysis.")
    assert investigator.understand(brief, {})["want"] != "report"


@pytest.mark.parametrize("leads", [True, False])
@pytest.mark.parametrize("auto", [True, False])
def test_route_never_answers_a_subject_report_with_the_executive_playbook(monkeypatch, leads, auto):
    monkeypatch.setattr(providers, "claude_leads", lambda ctx: leads)
    real = budget.settings
    monkeypatch.setattr(budget, "settings", lambda: {**real(), "auto_escalate": auto})
    for q in SUBJECT_REPORTS:
        r = providers.route(q, {"actor": "u@x.com", "env": "DEV"})
        assert "playbook for this (report)" not in r["reason"] and "executive report is a fixed playbook" not in r["reason"], (q, r)
        if leads or auto:
            assert r["engine"] == "claude", (q, leads, auto, r)
        else:
            assert r["engine"] == "local" and "does not build the fixed executive report" in r["reason"], (q, r)


@pytest.mark.parametrize("leads", [True, False])
def test_route_keeps_the_executive_report_local_in_both_modes(monkeypatch, leads):
    monkeypatch.setattr(providers, "claude_leads", lambda ctx: leads)
    for q in EXEC_REPORTS:
        r = providers.route(q, {"actor": "u@x.com", "env": "DEV"})
        assert r["engine"] == "local", (q, leads, r)
