"""v7.2 critique layer: the SQL, number, contract and visual critics, the value pool, the repair prompt, the model
critic's prompt and output parsing, and the MCP critique tool."""
import json

import pytest

from daa import catalog, critique, discovery
from conftest import make_config
from test_discovery_v70 import _cat


@pytest.fixture
def target(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    t = cfg.target("UAT", "EDW")
    cat = _cat(t); cat["lexicon"] = discovery.mine_abbreviations(cat, min_count=1)
    catalog._path(t).write_text(json.dumps(cat)); catalog._mem.clear(); discovery._index_cache.clear()
    monkeypatch.setattr(catalog, "_refresh_async", lambda target: None)
    from daa import knowledge
    monkeypatch.setattr(knowledge, "avoid_list", lambda target: {})
    return t


def _ctx(target, **kw):
    base = {"question": "activations by region for the last 90 days", "constraints": {"time_window": ["90 days"]}, "decisions": [], "work": {}, "understanding": {"mode": "explicit"},
            "no_questions": False, "answer": "", "sqls": [], "results": [], "datasets": [], "charts": [], "files": [], "dashboards": [], "reports": [], "uploads": [], "target": target, "stopped": False}
    base.update(kw)
    return base


# --------------------------------------------------------------------------- #
# SQL critic
# --------------------------------------------------------------------------- #

def test_sql_critic_window_decisions_truncation_grain(target):
    sql_no_date = "SELECT r.REGION_NAME, COUNT(*) FROM EDW_DW.FACT_ACTIVATION f JOIN EDW_DW.DIM_REGION r ON r.REGION_KEY = f.REGION_KEY GROUP BY r.REGION_NAME"
    sql_dated = "SELECT r.REGION_NAME, COUNT(*) FROM EDW_DW.FACT_ACTIVATION f JOIN EDW_DW.DIM_REGION r ON r.REGION_KEY = f.REGION_KEY WHERE f.ACTV_DT >= SYSDATE - 90 GROUP BY r.REGION_NAME"
    codes = lambda fs: sorted({f["code"] for f in fs})
    # a) time window asked, no date predicate
    fs = critique.sql_critic(_ctx(target, sqls=[{"sql": sql_no_date, "status": "OK", "row_count": 9}]))
    assert "date_filter_missing" in codes(fs)
    fs = critique.sql_critic(_ctx(target, sqls=[{"sql": sql_dated, "status": "OK", "row_count": 9}]))
    assert "date_filter_missing" not in codes(fs)
    # a dimension-only lookup without a window is not flagged
    fs = critique.sql_critic(_ctx(target, question="list the regions", constraints={}, sqls=[{"sql": "SELECT REGION_NAME FROM EDW_DW.DIM_REGION", "status": "OK", "row_count": 9}]))
    assert "date_filter_missing" not in codes(fs)
    # b) the decided date column is LOAD_DT, the query uses ACTV_DT
    decs = [{"k": "date column", "v": "LOAD_DT", "scope": "conversation"}, {"k": "exclusions", "v": "exclude ACTIVE_FLG = 'N'", "scope": "conversation"}]
    fs = critique.sql_critic(_ctx(target, decisions=decs, sqls=[{"sql": sql_dated, "status": "OK", "row_count": 9}]))
    assert {"decided_date_column_unused", "decided_exclusion_missing"} <= set(codes(fs))
    ok_sql = sql_dated.replace("f.ACTV_DT >= SYSDATE - 90", "f.LOAD_DT >= SYSDATE - 90 AND f.ACTIVE_FLG = 'Y'")
    fs = critique.sql_critic(_ctx(target, decisions=decs, sqls=[{"sql": ok_sql, "status": "OK", "row_count": 9}]))
    assert not ({"decided_date_column_unused", "decided_exclusion_missing"} & set(codes(fs)))
    # a stale decision is ignored
    fs = critique.sql_critic(_ctx(target, decisions=[{**decs[0], "stale": "gone"}], sqls=[{"sql": sql_dated, "status": "OK", "row_count": 9}]))
    assert "decided_date_column_unused" not in codes(fs)
    # d) truncated raw result
    fs = critique.sql_critic(_ctx(target, constraints={}, question="show activations", sqls=[{"sql": "SELECT * FROM EDW_DW.FACT_ACTIVATION WHERE LOAD_DT > SYSDATE - 1", "status": "OK", "row_count": 5000, "truncated": True}]))
    assert "truncated_sample" in codes(fs)
    # e) grain: by channel asked, grouped by region
    fs = critique.sql_critic(_ctx(target, question="activations by channel", constraints={}, sqls=[{"sql": sql_dated, "status": "OK", "row_count": 9}]))
    assert "grain_mismatch" in codes(fs)
    fs = critique.sql_critic(_ctx(target, question="activations by region", constraints={}, sqls=[{"sql": sql_dated, "status": "OK", "row_count": 9}]))
    assert "grain_mismatch" not in codes(fs)
    # f) blocked statements counted, metadata / errored queries skipped
    fs = critique.sql_critic(_ctx(target, sqls=[{"sql": "DELETE FROM X", "status": "GUARD_BLOCKED"}, {"sql": "SELECT * FROM ALL_TAB_COLUMNS", "status": "OK"}, {"sql": "SELECT 1", "status": "DB_ERROR"}]))
    assert codes(fs) == ["guard_blocked"] and "1 statement" in fs[0]["text"]
    assert critique.question_grain("revenue by product per month and region") == ["product", "region"]


# --------------------------------------------------------------------------- #
# Number critic
# --------------------------------------------------------------------------- #

def test_numbers_in_text():
    nums = critique.numbers_in("South leads with **48,210** activations (30.1%), up from 41.8K in 2025; see Q3 and step 2. Revenue $4.2M. Table id 12345. "
                               "Rows loaded 2026-09-14 at 09:30; 2026-W35; ask 3; 150 rows in `SELECT 999`; ```sql\nSELECT 777\n```")
    texts = [n["text"] for n in nums]
    assert "48,210" in texts and "30.1%" in texts and "41.8K" in texts and "$4.2M" in texts and "150" in texts
    assert not any(t in texts for t in ("2025", "999", "777", "3", "2", "09", "30"))
    by = {n["text"]: n for n in nums}
    assert by["41.8K"]["value"] == 41800 and by["41.8K"]["prec"] == 100 and by["$4.2M"]["kind"] == "money" and by["30.1%"]["kind"] == "percent"


def test_value_pool_and_number_critic(target, tmp_path):
    pool = critique.ValuePool()
    pool.add_rows(["REGION", "N"], [["South", 48210], ["West", 41800], ["Northeast", 36500], ["Midwest", 29800], ["Hawaii", 4100]], 5)
    assert pool.supports({"value": 48210, "kind": "plain", "prec": 1}) and pool.supports({"value": 160410, "kind": "plain", "prec": 1})       # a cell, the total
    assert pool.supports({"value": 30.1, "kind": "percent", "prec": 0.1}) and pool.supports({"value": 41800, "kind": "plain", "prec": 100})   # share, K-rounded
    assert pool.supports({"value": 5, "kind": "plain", "prec": 1}) and not pool.supports({"value": 52000, "kind": "plain", "prec": 1})
    # a parquet dataset feeds the pool too
    import pyarrow as pa, pyarrow.parquet as pq
    p = tmp_path / "ds.parquet"
    pq.write_table(pa.table({"region": ["a", "b", "c"], "amt": [100.0, 250.0, 650.0]}), p)
    pool.add_dataset(str(p))
    assert pool.supports({"value": 1000, "kind": "plain", "prec": 1}) and pool.supports({"value": 65.0, "kind": "percent", "prec": 1})
    # the critic: supported figures pass; a wrong one is flagged; mostly-wrong is blocking; no results -> silent
    results = [{"query_id": 1, "columns": ["REGION", "N"], "rows": [["South", 48210], ["West", 41800]], "row_count": 2, "status": "OK"}]
    fs = critique.number_critic(_ctx(target, answer="South leads with 48,210 activations, 53.6% of the two.", results=results))
    assert fs == []
    fs = critique.number_critic(_ctx(target, answer="South leads with 52,000 activations.", results=results))
    assert [f["code"] for f in fs] == ["number_unsupported"] and "52,000" in fs[0]["text"]
    fs = critique.number_critic(_ctx(target, answer="Totals: 52,000, 61,000 and 70,000 across 4 regions, up 12.5%.", results=results))
    assert any(f["code"] == "figures_untraceable" and f["severity"] == "block" for f in fs)
    assert critique.number_critic(_ctx(target, answer="The load SQL uses 48,210 rows of staging", results=[])) == []


# --------------------------------------------------------------------------- #
# Contract and visual critics
# --------------------------------------------------------------------------- #

def test_contract_critic(target):
    work = {"asks": [{"n": 1, "kind": "qa_sql", "text": "QA SQL"}, {"n": 2, "kind": "dashboard", "text": "a dashboard"}]}
    fs = critique.contract_critic(_ctx(target, work=work, answer="## QA SQL\n```sql\nSELECT 1\n```", understanding={"mode": "inferred"}, no_questions=True,
                                       sqls=[{"sql": "SELECT 1", "status": "OK", "truncated": True, "row_count": 5000}], files=[{"file_name": "a.xlsx", "kind": "xlsx", "size_bytes": 0}],
                                       audit={"missing": [{"ask": 2, "kind": "dashboard", "why": ["no dashboard"]}]}))
    codes = {f["code"]: f for f in fs}
    assert {"ask_heading_missing", "reading_missing", "assumptions_missing", "truncation_unmentioned", "empty_file", "ask_missing"} <= set(codes)
    assert codes["empty_file"]["severity"] == "block" and codes["ask_missing"]["ask"] == 2 and codes["ask_heading_missing"]["ask"] == 2
    fs = critique.contract_critic(_ctx(target, answer="Reading this as: activations. The result is capped at 5,000 rows. Assumptions: none. The file activations.xlsx is attached; see also notes.sql.",
                                       understanding={"mode": "inferred"}, no_questions=True, sqls=[{"sql": "SELECT 1", "status": "OK", "truncated": True}],
                                       files=[{"file_name": "activations.xlsx", "kind": "xlsx", "size_bytes": 10}]))
    assert fs == []
    fs = critique.contract_critic(_ctx(target, answer="See report_q3.pdf for details.", files=[]))
    assert any(f["code"] == "file_mentioned_missing" and "report_q3.pdf" in f["text"] for f in fs)
    assert any(f["code"] == "answer_too_short" for f in critique.contract_critic(_ctx(target, answer="Done.")))
    assert not any(f["code"] == "answer_too_short" for f in critique.contract_critic(_ctx(target, answer="Done.", stopped=True)))


def test_visual_critic(target):
    charts = [{"type": "pie", "title": "Monthly", "labels": ["2026-01", "2026-02", "2026-03", "2026-04"], "series": [{"name": "n", "values": [1, 2, 3, 4]}]},
              {"type": "doughnut", "title": "Many", "labels": [f"c{i}" for i in range(15)], "series": [{"values": list(range(15))}]},
              {"type": "bar", "title": "Empty", "labels": ["a", "b"], "series": [{"name": "z", "values": [0, None]}]},
              {"type": "line", "title": "Mismatch", "labels": ["a", "b", "c"], "series": [{"name": "s", "values": [1, 2]}]},
              {"type": "line", "title": "Spaghetti", "labels": ["a"], "series": [{"name": str(i), "values": [i]} for i in range(9)]}]
    fs = critique.visual_critic(_ctx(target, charts=charts, dashboards=[{"title": "D", "warnings": ["panel 3 empty"]}], reports=[{"title": "R", "qa": {"issues": ["x"]}}]))
    codes = {f["code"]: f for f in fs}
    assert {"pie_over_time", "pie_too_many_slices", "empty_series", "chart_data_mismatch", "too_many_lines", "dashboard_warnings", "document_qa"} <= set(codes)
    assert codes["chart_data_mismatch"]["severity"] == "block"


# --------------------------------------------------------------------------- #
# the whole set, summary, repair prompt, model critic parsing, fixed marking
# --------------------------------------------------------------------------- #

def test_run_deterministic_summary_repair_and_parsing(target):
    ctx = _ctx(target, answer="South: 52,000.", results=[{"query_id": 1, "columns": ["N"], "rows": [[48210]], "row_count": 1, "status": "OK"}],
               sqls=[{"sql": "SELECT COUNT(*) N FROM EDW_DW.FACT_ACTIVATION", "status": "OK", "row_count": 1}], files=[{"file_name": "x.csv", "kind": "csv", "size_bytes": 0}])
    fs = critique.run_deterministic(ctx)
    assert fs[0]["severity"] == "block" and fs[0]["code"] == "empty_file"                       # sorted by severity
    c = critique.counts(fs)
    assert c["block"] == 1 and c["numbers"] == 1 and c["contract"] == 1
    assert critique.summary_line(fs).startswith("Critique: 1 blocking")
    rp = critique.repair_prompt(fs)
    assert "x.csv was produced empty" in rp and "Repaired:" in rp
    # the model critic's output: fences, prose, a trailing comma, bad severity, non-int ask
    parsed = critique.parse_critic_output('Here you go:\n```json\n{"score": 0.6, "findings": [{"severity": "severe", "code": "Unsupported Claim!", "text": "says 52,000", "ask": "1"},]}\n```')
    assert parsed["score"] == 0.6 and parsed["findings"][0]["severity"] == "warn" and parsed["findings"][0]["code"] == "unsupported_claim_" and parsed["findings"][0]["ask"] is None
    assert critique.parse_critic_output("no json here") is None and critique.parse_critic_output("")is None
    assert critique.parse_critic_output('{"score": 7}')["score"] == 1.0
    prompt = critique.critic_prompt({**ctx, "decisions": [{"k": "date column", "v": "LOAD_DT"}], "work": {"asks": [{"n": 1, "kind": "lookup", "text": "count"}]}})
    assert "QUESTION:" in prompt and "DECISIONS IN FORCE" in prompt and "QUERIES THAT RAN" in prompt and "[1] status=OK rows=1" in prompt and "ANSWER:" in prompt
    # after a repair: fixed findings marked, new ones added, model findings never auto-fixed
    before = fs + [critique.finding("model", "warn", "claim", "claims x")]
    after = [critique.finding("numbers", "warn", "number_unsupported", "\"61,000\" does not appear in any query result or dataset of this run (…x…)")]
    merged = critique.mark_fixed(before, after)
    assert sum(1 for f in merged if f.get("fixed")) == len(fs) and any(f["text"].startswith("\"61,000\"") and not f["fixed"] for f in merged)
    assert not next(f for f in merged if f["critic"] == "model")["fixed"]
    assert critique.summary_line(merged).startswith("Critique: 2 warnings")      # the new number finding + the model finding
    assert critique.decision_columns([{"k": "date column", "v": "use LOAD_DT"}, {"k": "exclusions", "v": "exclude ACCT_TYPE = 'TEST'"}, {"k": "currency", "v": "USD"}]) == {"date": {"LOAD_DT"}, "exclude": {"ACCT_TYPE"}}


def test_mcp_critique_tool(target, tmp_path, monkeypatch):
    import asyncio
    from daa import mcp_server, tools
    from sqlite_sandbox import Sandbox
    from test_memory_v71 import _fake_run_query
    sb = Sandbox().install(monkeypatch)
    sb.user(1); cid = sb.conversation(1)
    monkeypatch.setenv("DAA_USER_ID", "1"); monkeypatch.setenv("DAA_CONVERSATION_ID", str(cid)); monkeypatch.setenv("DAA_STRICT_CONTRACTS", "1")
    monkeypatch.setenv("DAA_BUDGET", json.dumps({"work": {"asks": [{"n": 1, "kind": "lookup", "text": "count", "expects": ["text"]}]}, "critique": {"constraints": {"time_window": ["90 days"]}, "mode": "inferred", "question": "activations by region last 90 days"}}))
    monkeypatch.setattr(tools, "run_query", _fake_run_query)
    srv = mcp_server.build_server(target)

    def call(_tool, **args):
        async def go():
            res = await srv.call_tool(_tool, args)
            return json.loads("".join(getattr(c, "text", "") for c in res.content))
        return asyncio.run(go())

    assert "critique" in {x.name for x in asyncio.run(srv.list_tools())}
    r = call("run_query", sql="SELECT REGION, COUNT(*) N FROM EDW_DW.FACT_ACTIVATION GROUP BY REGION", purpose="by region")
    assert r["status"] == "OK"
    c = call("critique", answer_draft="South has 10 activations, North 7 -- 17 in all, i.e. 58.8% South. Reading this as: the regional split.")
    codes = {f["code"] for f in c["findings"]}
    assert "date_filter_missing" in codes and "number_unsupported" not in codes and c["blocking"] == 0 and c["message"].startswith("Worth fixing")
    c2 = call("critique", answer_draft="South has 9,999 activations.")
    assert any(f["code"] == "number_unsupported" for f in c2["findings"]) and c2["count"] >= 2


def test_figures_the_run_itself_read_or_wrote_are_not_called_unsupported(target):
    """Real run: 'about 54.4 million rows' (from describe_table) and the code 99999 (a literal in the run's own SQL) were both flagged."""
    results = [{"query_id": 685, "columns": ["D", "N", "PCT0"], "rows": [["11-17", 3503, 8.9], ["11-24", 5132, 23.4]], "row_count": 2, "status": "OK"}]
    answer = "The table has about 54.4 million rows. Salesman 99999 is the usual placeholder; salesman 0 was 8.9% and rose to 23.4%. It holds 61,000 orphans."
    base = _ctx(target, answer=answer, results=results)
    flagged = lambda c: sorted(f["text"].split('"')[1] for f in critique.number_critic(c) if f["code"] == "number_unsupported")
    assert flagged(base) == ["54.4 million", "61,000", "99999"]
    ctx = {**base, "sqls": [{"sql": "SELECT SUM(CASE WHEN SALESMAN_NBR=99999 THEN 1 ELSE 0 END) FROM T", "status": "OK"}], "tool_text": '{"table": "T", "num_rows": 54412345, "columns": 45}'}
    assert flagged(ctx) == ["61,000"]                                        # a figure nothing in the run produced is still flagged
    assert flagged({**base, "question": "why is 99999 so common among the 61,000?"}) == ["54.4 million"]
    assert critique.question_grain("explain it by understanding the load") == []
