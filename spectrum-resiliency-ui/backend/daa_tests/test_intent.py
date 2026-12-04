"""v5.5 intent engine: generic requests translated into intents, action items, assumptions; specific ones kept exact."""
import json

import pytest

from daa import intake, intent, orchestrator, playbooks
from conftest import make_config


def _u(q, docs=None, prior=None, history=False):
    low = q.lower()
    return intent.infer(q, low, docs or [], intake._constraints(q, low), intake._task_types(low), prior, history)


GENERIC = [
    ("have a look at this table and tell me if anything is off", "profile"),
    ("can we trust the numbers in EDW_DW.FACT_SALES?", "profile"),
    ("how is the data coming in lately for edw_dw.fact_orders?", "profile"),
    ("hi, can you help me with something on the billing table? it's been weird since Monday", "profile"),
    ("I need something for my manager on last month's activations", "report"),
    ("put together a quick write up of what we found so I can share it with leadership", "report"),
    ("turn this mapping into something the developers can build", "etl_build"),
    ("the attached spreadsheet is the mapping for the new fact table, what do we do with it", "etl_build"),
    ("does this make sense before we build it?", "sql_review"),
    ("something is wrong with the numbers in the attached sql, they don't add up", "sql_review"),
    ("how do we verify the change worked once it's in prod?", "qa_sql"),
    ("we're about to go live with CR 4411 next week, I want to be able to prove afterwards that nothing regressed", "qa_sql"),
    ("what would break if we drop the REGION_CD column?", "change_impact"),
    ("is it safe to retire the old customer view?", "change_impact"),
    ("where does the revenue number on the dashboard come from?", "lineage"),
    ("what feeds EDW_DW.FACT_BILLING?", "lineage"),
    ("write me a query that gives active accounts per market", "sql_write"),
    ("show me a picture of activations over time", "visualize"),
    ("put the result in a sheet I can filter", "file"),
    ("are prod and uat in sync for the customer table?", "compare"),
    ("could you check whether the old and new customer views give the same counts", "compare"),
    ("walk me through this document", "explain"),
    ("I don't understand what SRC_SYS_CD is, can you explain", "explain"),
    ("why are activations down this quarter?", "analysis"),
    ("how many customers do we have in texas?", "lookup"),
    ("list all tables in EDW_DW with more than 10 million rows", "lookup"),
]
SPECIFIC = [
    ("profile EDW_DW.FACT_SALES by LOAD_DT with null counts per partition and a heatmap", "profile"),
    ("build a report on Q1 activations with KPIs and a trend chart, PDF and Excel", "report"),
    ("generate the QA SQL for CR-1234 from the attached mapping", "qa_sql"),
    ("impact analysis of the attached CR on downstream tables", "change_impact"),
    ("can I get that in excel", "file"),
]


@pytest.mark.parametrize("q,expected", GENERIC)
def test_generic_requests_are_inferred(q, expected):
    u = _u(q)
    assert u["primary"] == expected, (q, u["intents"][:3])
    assert u["mode"] in ("inferred", "unclear", "ambiguous", "explicit")
    assert u["deliverables"] and all(k in u["deliverables"][0] for k in ("what", "how", "output", "check"))
    if u["mode"] != "explicit":
        assert any("generic" in a.lower() for a in u["assumptions"])


@pytest.mark.parametrize("q,expected", SPECIFIC)
def test_specific_requests_stay_explicit(q, expected):
    u = _u(q)
    assert u["mode"] == "explicit" and u["primary"] == expected, (q, u["intents"][:3])


def test_secondary_outputs_and_context():
    u = _u("activations by region as a picture, and the numbers in excel")
    assert {u["primary"], *u["secondary"]} >= {"file", "visualize"}
    assert any("create_file" in d["how"] for d in u["deliverables"]) and any("render_chart" in d["how"] for d in u["deliverables"])
    u = _u("I need something for my manager on how activations have been doing lately in the south region")
    assert u["primary"] == "report" and u["window"] == "last 30 days" and u["audience"].startswith("manager") and u["search_terms"] == ["activations", "south region"]
    assert any("PDF" in a for a in u["assumptions"]) and not u["questions"]
    u = _u("my director wants to know how activations are trending, nothing fancy")
    assert u["primary"] != "report" and u["brevity"] and any("short" in a.lower() for a in u["assumptions"])


def test_follow_up_inherits_previous_intent():
    prior = {"question": "how is the data coming in lately for edw_dw.fact_orders?", "task_types": ["profile"], "understanding": {"primary": "profile"},
             "subjects": {"in_this_database": [{"name": "EDW_DW.FACT_ORDERS"}]}, "constraints": {"tables_named": ["edw_dw.fact_orders"]}}
    for q, changed in (("same for ODS", "ODS"), ("and by month please", "by month"), ("what about EDW_DW.FACT_RETURNS?", "fact_returns")):
        u = _u(q, prior=prior, history=True)
        assert u["mode"] == "follow_up" and u["primary"] == "profile" and changed.lower() in u["follow_up"]["changed"].lower(), q
    assert "EDW_DW.FACT_ORDERS" in _u("same for ODS", prior=prior, history=True)["subjects"]
    # a real new question is not a follow-up even with history
    assert _u("write me a query that gives active accounts per market", prior=prior, history=True)["mode"] != "follow_up"
    assert _u("same for ODS", prior=None, history=False)["mode"] != "follow_up"


def test_ambiguous_reading_asks_once():
    u = _u("look over the logic in the attached sql and tell me how we'd test it after go-live")
    assert u["primary"] in ("qa_sql", "sql_review")
    if u["mode"] == "ambiguous":
        assert u["questions"] and u["questions"][0]["options"][0]["recommended"]
    txt = intent.render(u, no_questions=True)
    assert "Request understanding" in txt and "Action items" in txt and "Done when" in txt
    assert intent.summary(u)["primary"] == u["primary"]


def test_brief_integration(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    from daa import documents
    monkeypatch.setattr(intake, "_subjects", lambda low, docs, target: {"in_this_database": [], "not_visible": [], "hint_matches": []})
    monkeypatch.setattr(documents, "list_for_conversation", lambda c, u=None: [])
    b = intake.analyze_request("have a look at edw_dw.fact_sales and tell me if anything is off", [], 1, 5, cfg.target("UAT", "EDW"))
    assert b["task_types"][0] == "profile" and b["understanding"]["mode"] in ("inferred", "unclear")
    assert "intent_translation" in b["playbooks"] and b["playbooks"][-1] == "clarify"
    text = intake.render_brief(b)
    assert "GENERIC request" in text and "profile_table" in text and "Assumptions to state" in text
    plan = orchestrator.plan(b, cfg.settings)
    assert plan["profile"] == "profile"
    # specific request: no translation playbook, explicit mode
    b2 = intake.analyze_request("profile edw_dw.fact_sales by load_dt with a heatmap of nulls", [], 1, 5, cfg.target("UAT", "EDW"))
    assert b2["understanding"]["mode"] == "explicit" and "intent_translation" not in b2["playbooks"]
    assert "SPECIFIC request" in intake.render_brief(b2)
    # the saved JSON stays valid and carries the understanding for follow-ups
    saved = json.loads(intake.to_json(b))
    assert saved["understanding"]["primary"] == "profile" and saved["question"].startswith("have a look")
    b3 = intake.analyze_request("same for ODS", [], 1, 5, cfg.target("UAT", "ODS"), history_messages=2, prior=saved)
    assert b3["understanding"]["mode"] == "follow_up" and b3["task_types"][0] == "profile"
    # lineage / sql_write get their own profiles and playbooks
    assert orchestrator.plan({"task_types": ["lineage"], "understanding": {"primary": "lineage", "mode": "inferred"}}, cfg.settings)["profile"] == "lineage"
    assert "sql_write" in playbooks.select(["sql_write", "lookup"], False)
