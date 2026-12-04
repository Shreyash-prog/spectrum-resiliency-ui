"""report_from_answer + the fidelity gate on two REAL analyses from the user's server (tests/fixtures/analyses/*.md), offline: the converter path, no Claude."""
import json
from pathlib import Path

import pytest

from daa import answer_doc, queries, report
from test_mcp_tools import server, call  # noqa: F401

FIX = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "analyses"
NAMES = ["surcharge_rca.md", "surcharge_lineage_bsa.md"]


def _msg(name):
    text = (FIX / name).read_text(encoding="utf-8")
    return text, {"message_id": 900, "blocks": [{"type": "text", "text": text}], "text": text}


@pytest.fixture
def answer(monkeypatch):
    def use(name):
        text, msg = _msg(name)
        monkeypatch.setattr(answer_doc, "assistant_messages", lambda u, c, last=1, message_ids=None: [msg])
        monkeypatch.setattr(queries, "load_result", lambda u, c, q: {"query_id": q, "sql": f"SELECT {q} FROM dual", "purpose": f"query {q}", "env": "UAT", "db": "EDW", "row_count": 1, "elapsed_ms": 3})
        return text
    return use


@pytest.mark.parametrize("name", NAMES)
def test_converter_reproduces_the_answer_without_rewriting(server, answer, name):
    text = answer(name)
    r = call(server, "report_from_answer", title="RCA")
    assert not r.get("error"), r
    st = r["from_answer"]["stats"]
    heads = [h for h in text.split("\n") if h.startswith("## ")]
    assert st["sections"] >= len(heads) - 0 and st["sections"] >= 4
    n_tables = sum(1 for ln in text.split("\n") if ln.strip().startswith("|---") or ln.strip().startswith("| ---"))
    assert st["tables"] >= n_tables >= 0
    assert r["from_answer"]["fidelity"]["coverage"] >= 0.99, r["from_answer"]["fidelity"]
    assert r["from_answer"]["fidelity"]["words_ratio"] >= 0.9
    assert st["queries_cited"] >= 1
    # section titles in the same order as the headings
    titles = [s["title"] for s in r["sections"]]
    want = [h[3:].strip() for h in heads]
    assert [t for t in titles if t in want] == want                          # the answer's headings, in the answer's order
    assert titles[0] == "Executive summary"                                   # the reading frame comes first


def test_labels_become_visible_badges(server, answer):
    answer("surcharge_rca.md")
    r = call(server, "report_from_answer")
    rid = r["report_id"]
    rep = report.load(1, 5, rid)
    text = "\n".join(b.get("text", "") for s in rep["sections"] for b in s["blocks"] if b["type"] == "markdown")
    assert "{verified" not in text.lower() and "[Verified, Q64]" in text
    assert "[Inferred]" in text and "[Open]" in text            # badges: a word plus (in PDF/HTML/Word) a colour and a glyph, never colour alone


def test_arrow_edges_become_a_diagram_and_an_edge_table(server, answer):
    answer("surcharge_lineage_bsa.md")
    r = call(server, "report_from_answer")
    rep = report.load(1, 5, r["report_id"])
    kinds = [b["type"] for s in rep["sections"] for b in s["blocks"]]
    assert "diagram" in kinds or "table" in kinds
    assert not any("{verified" in json.dumps(b).lower() for s in rep["sections"] for b in s["blocks"])


def test_fidelity_gate_names_what_a_thin_document_is_missing(server, answer, monkeypatch):
    text = answer("surcharge_rca.md")
    monkeypatch.setenv("DAA_QUESTION", "/detailed create a PDF report of this analysis")
    rid = call(server, "plan_report", title="Thin", sections='["Summary"]')["report_id"]
    assert call(server, "write_section", report_id=rid, section="s1", markdown="The surcharge stopped in September 2026. The ETL step is not identified.")["ok"]
    b = call(server, "build_report", report_id=rid, formats="html", file_name="thin")
    warn = " ".join(b["warnings"])
    assert "FIDELITY" in warn and "Numbers missing" in warn and "report_from_answer" in warn
    # the Summary setting allows condensing
    monkeypatch.setenv("DAA_QUESTION", "/summary a one page report")
    b2 = call(server, "build_report", report_id=rid, formats="html", file_name="thin2")
    assert not any("FIDELITY" in w for w in b2["warnings"])


def test_a_document_made_by_the_converter_passes_its_own_gate(server, answer, monkeypatch):
    answer("surcharge_rca.md")
    monkeypatch.setenv("DAA_QUESTION", "/detailed create a PDF report of this analysis")
    r = call(server, "report_from_answer")
    b = call(server, "build_report", report_id=r["report_id"], formats="html,md", file_name="rca")
    assert b["ok"], b
    assert not any("FIDELITY" in w for w in b["warnings"]), b["warnings"]


def test_tables_written_through_write_section_become_table_blocks(server):
    rid = call(server, "plan_report", title="T", sections='["A"]')["report_id"]
    md = "Intro line:\n\n| Period | AMOUNT |\n|---|---|\n| Oct 2021 | 16 |\n| Dec 2021 | 19 |\n\nAfter the table."
    r = call(server, "write_section", report_id=rid, section="s1", markdown=md)
    assert r["ok"] and "table" in r.get("split_into", []), r
    rep = report.load(1, 5, rid)
    tabs = [b for b in rep["sections"][0]["blocks"] if b["type"] == "table"]
    assert len(tabs) == 1 and tabs[0]["columns"] == ["Period", "AMOUNT"] and tabs[0]["rows"][1] == ["Dec 2021", "19"]
    assert tabs[0]["caption"] == "Intro line"


def test_an_analysis_with_a_report_is_built_by_the_server_from_the_answer(server, monkeypatch, tmp_path):
    """Real run: the agent retyped its answer into a report over twelve tool calls (about half of 1M tokens). Now the server builds it from the answer."""
    import shutil
    from types import SimpleNamespace
    from daa import claude_runner as cr
    from app.copilot import intent_router as ir
    from app.daa_bridge import routing
    q = ("/detailed Yesterday salesperson_key is 50% negative or missing compared to other days for CHARTER.BUSINESS_DISCONNECT. By understanding the end to end "
         "lineage please do the root cause analysis to give the reason. Give a detailed analysis, lineage and conclusion with report")
    route = ir.classify(q, engine="daa")
    assert route["build_document"] and route["auto_document"] and route["auto_formats"] == "pdf" and route["wants_diagram"]
    denied = set(ir.denied_tools(route, "daa"))
    assert {"write_section", "plan_document", "build_document", "add_chart", "report_from_answer"} <= denied and "run_query" not in denied and "render_chart" not in denied
    note = "\n".join(routing.preamble_extra(route))
    assert "THE REPORT IS BUILT FOR YOU" in note and "document tools are withheld" in note
    # not for a document of an earlier answer, an edit of an existing one, or a plain question
    assert not ir.classify("make a pdf report of this analysis", engine="daa", has_history=True).get("auto_document")
    assert not ir.classify("why did the rows drop yesterday for EDW.T", engine="daa").get("auto_document")
    monkeypatch.setenv("SO_AUTO_REPORT", "0")
    assert not ir.classify(q, engine="daa").get("auto_document")
    monkeypatch.delenv("SO_AUTO_REPORT")

    text = (FIX / "surcharge_rca.md").read_text(encoding="utf-8")
    tr = SimpleNamespace(files=[], charts=[], diagrams=[])
    target = SimpleNamespace(env="UAT", db="EDW")
    tok = routing.set_route(route, "")
    try:
        evs = list(cr._auto_document(1, 5, target, q, text, tr, None))
        assert [e for e in evs if e["type"] == "tool_result" and e["ok"]], evs
        f = tr.files[0]
        assert f["kind"] == "pdf" and f["size_bytes"] > 20_000
        keep = Path("/tmp/claude-0/-home-user/5c30a4a3-b16d-5ec6-8969-17e53f92e0e9/scratchpad")
        if keep.is_dir():
            shutil.copy(next(tmp_path.glob("out_*" + f["file_name"].split("_", 2)[-1])) if not (tmp_path / f["file_name"]).exists() else tmp_path / f["file_name"], keep / "auto_report.pdf")
        # nothing is built when the agent already made a file, when the run was stopped, or when the answer is a stub
        assert list(cr._auto_document(1, 5, target, q, text, SimpleNamespace(files=[{"file_id": 1}], charts=[], diagrams=[]), None)) == []
        assert list(cr._auto_document(1, 5, target, q, text, SimpleNamespace(files=[], charts=[], diagrams=[]), "stopped")) == []
        assert list(cr._auto_document(1, 5, target, q, "Too short.", SimpleNamespace(files=[], charts=[], diagrams=[]), None)) == []
    finally:
        routing.reset_route(tok)
    assert list(cr._auto_document(1, 5, target, q, text, SimpleNamespace(files=[], charts=[], diagrams=[]), None)) == []          # no route: nothing
