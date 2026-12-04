"""A lineage / source-to-target / data-flow question always carries the lineage diagram: the route flags it, the prompt tells the agent to call render_diagram,
and a post-check builds one from the answer's own lineage content when the agent did not."""
import os

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"

import pytest

from app.copilot import intent_router as ir
from app.daa_bridge import routing
from daa import answer_doc


@pytest.mark.parametrize("q", [
    "show the lineage of CUSTOMER_PRODUCT_FACT.SURCHARGE_AMT",
    "what is the source to target mapping for BSA",
    "where does this column come from?",
    "explain the data flow from ICOMS to EDW",
    "RCA: why is the surcharge in ICOMS but not reflected in EDW.CUSTOMER_PRODUCT_FACT",
    "which table is upstream of the surcharge fact",
])
def test_lineage_type_questions_want_a_diagram(q):
    assert ir.classify(q)["wants_diagram"] is True


@pytest.mark.parametrize("q", ["how many customers in September", "build a PDF report of this", "compare August with the backup table"])
def test_other_questions_do_not(q):
    assert ir.classify(q)["wants_diagram"] is False


def test_prompt_tells_the_agent_to_call_the_diagram_tool():
    r = ir.classify("where does this column come from?")
    assert any("render_diagram" in n for n in routing.preamble_extra(r))
    assert not any("LINEAGE DIAGRAM" in n for n in routing.preamble_extra(ir.classify("how many customers in September")))


def test_diagram_built_from_arrows_table_or_fence():
    d = answer_doc.lineage_diagram_from_answer("Flow:\n- ICOMS.ALL_CUSTOMER_SERVICES -> STG_SERVICES -> EDW.CUSTOMER_PRODUCT_FACT\n")
    assert d and d["code"].startswith("flowchart") and "STG_SERVICES" in d["code"]
    t = "| Source | Target |\n|---|---|\n| ICOMS.X | STG.X |\n| STG.X | EDW.FACT |\n"
    d = answer_doc.lineage_diagram_from_answer(t)
    assert d and "EDW.FACT" in d["code"]
    d = answer_doc.lineage_diagram_from_answer("```mermaid\nflowchart LR\nA-->B\n```")
    assert d["code"].startswith("flowchart LR")
    assert answer_doc.lineage_diagram_from_answer("No flow here.") is None
