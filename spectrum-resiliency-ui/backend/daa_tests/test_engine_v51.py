"""v5.1 engine strengthening: ETL load plan + Informatica specification from documents, visual style requests,
the run orchestrator (profiles, budgets) and detached runs (start / attach / replay / busy). Oracle and the app DB
are stubbed; the document fixture is a synthetic version of a Horizon CR package (mapping workbook with SQL sheets
whose comments contain semicolons, a DDL file, a blueprint-like objects sheet)."""
import asyncio
import io
import json
import os
import shutil
import time
import zipfile

import pytest

from daa import documents, etlplan, filegen, informatica, intake, mcp_server, orchestrator, playbooks, runs, sqlintel, tools
from conftest import make_config
from test_engine import env  # noqa: F401  (the stubbed app DB + catalog fixture)


# --------------------------------------------------------------------------- fixture --
VIEW_01 = """-- stage 1: pending work orders; note: keep the comment; it has semicolons;
drop view charter_sb.sp_01_pending_stg_vw;
create or replace view charter_sb.sp_01_pending_stg_vw as
with pend as (
  select p.customer_key, p.wo_nbr, p.time_key, 'a;b' as tag   /* literal with ; inside */
  from edw.pend_sales_work_order_dly_fact@pedw_read_only.world p
  where p.time_key >= trunc(sysdate) - 3   -- USE_JOB_CONTROL_DATE_PARAMETER
)
select pend.*, l.sales_nbr from pend left join edw.labor@pedw_read_only.world l on l.network_id = pend.customer_key;
"""
STAGE_01 = """drop table charter_sb.sp_01_pending_stg;
create table charter_sb.sp_01_pending_stg as select * from charter_sb.sp_01_pending_stg_vw;
"""
VIEW_03 = """drop view charter_sb.sp_03_final_stg_vw;
create view charter_sb.sp_03_final_stg_vw as
with fnl as (select s.* from charter_sb.sp_01_pending_stg s)
select * from fnl where not exists (select 1 from charter_sb.sales_performance f where f.customer_key = fnl.customer_key and f.time_key = fnl.time_key);
"""
INSERT_04 = """insert into charter_sb.sales_performance (snapshot_dt, time_key, customer_key, wo_nbr, sales_nbr, tag)
select trunc(sysdate), time_key, customer_key, wo_nbr, sales_nbr, tag from charter_sb.sp_03_final_stg_vw;
"""
DDL = """-- DDL v5.0
CREATE TABLE charter.sales_performance (
  snapshot_dt DATE NOT NULL,
  time_key DATE NOT NULL,
  customer_key NUMBER NOT NULL,
  wo_nbr NUMBER,
  sales_nbr NUMBER,
  tag VARCHAR2(10),
  CONSTRAINT pk_sales_performance PRIMARY KEY (time_key, customer_key)
);
COMMENT ON COLUMN charter.sales_performance.time_key IS 'partition key';
"""


def _workbook() -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    r = wb.active; r.title = "Table level rules"
    r.append(["Rule #", "Source Table", "Task", "Rule", "Logic", "Comments"])
    r.append([1, "data_profiler.etl_job_control", "Job Control", "Create an entry in etl_job_control", "use the job control date", "USE_JOB_CONTROL_DATE_PARAMETER"])
    r.append([2, "sales_performance", "Partition Key", "Use TIME_KEY for daily partition", "", ""])
    r.append([3, "sp_01_pending_stg", "Daily Incremental Load", "Truncate AND load sp_01_pending_stg\nLoad sales_performance from sp_03_final_stg_vw", "", "differential"])
    r.append([4, "sp_01_pending_stg", "Lookup to labor", "Perform lookup to labor to populate sales_nbr", "rank by priority", ""])
    lg = wb.create_sheet("SQL Logic")
    lg.append(["Description", "Daily/Historical", "SQL", "SQL - CTE Parts", "SQL - CTE Parts Explained"])
    lg.append(["sp_01_pending_stg", "Daily", "Go to sheet: SQL - 01_pending_stg", "pend", "PEND\nPrimary source for pending work orders."])
    lg.append([None, None, None, None, "LABOR\nLookup to labor for the sales number."])
    lg.append(["sp_03_final_stg_vw", "Daily", "Go to sheet", "fnl", "FNL\nDifferential select against the final table."])
    for title, text in (("SQL - 01_pending_stg", VIEW_01 + STAGE_01), ("SQL - 03_final_stg_vw", VIEW_03), ("SQL - 04_insert", INSERT_04)):
        ws = wb.create_sheet(title)
        for line in text.splitlines():
            ws.append([line])
    dq = wb.create_sheet("Data Quality")
    dq.append(["Data Quality Rule Type", "Schema Name", "Table Name", "Column Name", "Rule Logic", "Rule Description", "Stage"])
    dq.append(["Duplicate Check", "CHARTER", "sp_01_pending_stg\nsales_performance", "TIME_KEY, CUSTOMER_KEY", "Unique", "key must be unique", "Within ETL process"])
    dq.append(["Allowed Values", "CHARTER", "sales_performance", "TAG", "Allowed values are a or b", "tag values", None])
    dq.append(["Exclusion", "CHARTER", "sp_01_pending_stg", "All", "wo_status_cd <> 'IC'", "exclude incomplete", "Within ETL process"])
    ob = wb.create_sheet("Database Objects")
    ob.append(["Database", "Schema Name", "Object Name", "Object Type", "Load Type", "Update Type"])
    ob.append(["EDW", "CHARTER", "SP_01_PENDING_STG", "TABLE", "Truncate load", "NA"])
    ob.append(["EDW", "CHARTER", "SALES_PERFORMANCE", "TABLE", "Incremental load", "NA"])
    pt = wb.create_sheet("Product Tier Logic")
    pt.append(["Product", "Tier Flag", "Informatica Mapping", "Transformation", "Logic"])
    pt.append(["Video", "VIDEO_TIER_FLAG", "EDW_BASE/ m_fact_flags", "EXP_SET_FLAGS", "IIF(a=1,1,0)"])
    pt.append(["Data", "N/A", "N/A", "N/A", "none"])
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()


def _zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("20261002/SALES_PERFORMANCE_DataMapping_v5.0.xlsx", _workbook())
        z.writestr("20261002/SALES_PERFORMANCE_DDL_v5.0.sql", DDL)
    return buf.getvalue()


@pytest.fixture
def plan_env(env):  # noqa: F811
    documents.store_many(1, 5, "SP_CR.zip", "application/zip", _zip())
    return env


# --------------------------------------------------------------------------- ETL plan --
def test_etl_plan_from_documents(plan_env):
    plan = etlplan.build(1, 5)
    assert not plan.get("error")
    order = [(s["object"], s.get("stage")) for s in plan["steps"]]
    # views and the final DDL first, then the stage, then the differential view, then the final load
    assert order.index(("charter_sb.sp_01_pending_stg_vw", None)) < order.index(("charter_sb.sp_01_pending_stg", None))
    assert order.index(("charter.sales_performance", "create")) < order.index(("charter_sb.sp_03_final_stg_vw", None))
    assert order.index(("charter_sb.sp_03_final_stg_vw", None)) < order.index(("charter.sales_performance", "load"))
    assert order[-1] == ("charter.sales_performance", "load") and plan["cycles_broken"] == []
    assert plan["final_tables"][0]["primary_key"] == ["time_key", "customer_key"]
    assert "snapshot_dt" in plan["final_tables"][0]["not_null_columns"]
    # charter_sb.sales_performance (scripts) merged into charter.sales_performance (DDL)
    load = plan["steps"][-1]
    assert load["also_known_as"] == ["charter_sb.sales_performance"] and load["load_type"] == "incremental insert (new keys only)"
    assert load["depends_on"] == ["charter.sales_performance", "charter_sb.sp_03_final_stg_vw"]
    assert all("charter_sb.sales_performance" not in e for e in plan["external_sources"])
    assert "edw.pend_sales_work_order_dly_fact@pedw_read_only.world" in plan["external_sources"]
    # the semicolons inside the comment and the literal did not split the view
    v1 = next(s for s in plan["steps"] if s["object"] == "charter_sb.sp_01_pending_stg_vw")
    acts = [a["action"] for a in v1["actions"]]
    assert acts == ["drop view", "create view"]
    create = v1["actions"][1]
    assert "edw.labor@pedw_read_only.world" in create["sources"] and create["job_control_markers"] == ["USE_JOB_CONTROL_DATE_PARAMETER"]
    assert any("SYSDATE" in f for f in create["risk_flags"])
    # knowledge rows matched by name (rules also via the _vw-less name, object rows exactly)
    assert [r["Rule #"] for r in v1["rules"]] == ["3", "4"] and v1["object_row"] is None
    stage = next(s for s in plan["steps"] if s["object"] == "charter_sb.sp_01_pending_stg")
    assert stage["load_type"] == "truncate and load" and stage["script_pattern"] == "drop table + create table as"
    assert stage["object_row"]["Load Type"] == "Truncate load" and len(stage["dq_checks"]) == 2 and len(stage["logic_notes"]) == 2
    assert [r["Rule #"] for r in load["rules"]] == ["2", "3"] and load["object_row"]["Load Type"] == "Incremental load"
    assert plan["informatica_refs"]["mappings"] == [{"mapping": "EDW_BASE/ m_fact_flags", "transformations": ["EXP_SET_FLAGS"], "rows": 1}]
    # mermaid: distinct nodes for create and load
    assert "charter_sales_performance[[" in plan["mermaid"] and "charter_sales_performance__load_[[" in plan["mermaid"]
    assert "charter_sales_performance --> charter_sb_sp_03_final_stg_vw" in plan["mermaid"]
    # step SQL and SELECT bodies
    sql = etlplan.step_sql(1, 5, plan, v1["step"])
    assert sql["statements"][1]["sql"].lower().startswith("create or replace view") and "'a;b'" in sql["statements"][1]["sql"]
    body = etlplan.select_body(sql["statements"][1]["sql"])
    assert body.lower().startswith("with pend as") and body.rstrip().endswith("pend.customer_key")
    ins = etlplan.step_sql(1, 5, plan, load["step"])
    assert ins["statements"][0]["action"] == "insert" and etlplan.select_body(ins["statements"][0]["sql"]).lower().startswith("select trunc(sysdate)")
    assert "error" in etlplan.step_sql(1, 5, plan, 99)
    full = etlplan.build(1, 5, full=True)
    assert full["object_rows"] and full["ddl"][0]["table"] == "charter.sales_performance"


def test_etl_plan_without_sql(env):  # noqa: F811
    documents.store("", 5, "notes.txt", "text/plain", b"just notes") if False else None
    documents.store_many(1, 5, "notes.txt", "text/plain", b"nothing to plan here")
    assert "error" in etlplan.build(1, 5)


# --------------------------------------------------------------------------- Informatica spec --
def test_informatica_spec(plan_env):
    proj = informatica.spec(1, 5, 0)
    md = proj["markdown"]
    assert proj["project"] == "SALES_PERFORMANCE" and proj["steps"] == 5
    for h in ("## 1. Approach", "## 2. Database objects", "## 3. Lineage", "## 4. Workflow `wf_SALES_PERFORMANCE`", "## 5. Parameters", "## 6. Mappings",
              "## 7. Validation", "## 8. Existing Informatica", "## 9. Open points"):
        assert h in md
    # workflow order: stage session before the final load; parameter file sections
    assert md.index("`s_m_SALES_PERFORMANCE_03_sp_01_pending_stg`") < md.index("`s_m_SALES_PERFORMANCE_05_final_load`")
    assert "[<FOLDER>.WF:wf_SALES_PERFORMANCE.ST:s_m_SALES_PERFORMANCE_03_sp_01_pending_stg]" in md
    assert "no `PARTITION BY` clause" in md and "appears as `charter_sb.sales_performance`" in md
    assert "EDW_BASE/ m_fact_flags" in md and "N/A" not in md.split("## 8.")[1].split("## 9.")[0]
    assert "executes only read-only SELECTs" in md
    names = {v.get("mapping") or v.get("script") for v in proj["names"].values()}
    assert "m_SALES_PERFORMANCE_03_sp_01_pending_stg" in names and "ddl_02_final_create.sql" in names
    # one step: the view (DDL) and the final load (mapping)
    plan = etlplan.build(1, 5, full=True)
    v1 = next(s for s in plan["steps"] if s["object"] == "charter_sb.sp_01_pending_stg_vw")
    st = informatica.spec(1, 5, v1["step"], plan=plan)
    assert "## Deployment (DDL" in st["markdown"] and "$$JOB_CONTROL_DT" in st["markdown"] and "1 job-control line(s) change" in st["markdown"]
    assert "TO_DATE('$$JOB_CONTROL_DT','YYYY-MM-DD')" in st["markdown"]
    load = plan["steps"][-1]
    st2 = informatica.spec(1, 5, load["step"], platform="powercenter", plan=plan)
    m2 = st2["markdown"]
    assert "## Mapping `m_SALES_PERFORMANCE_05_final_load`" in m2 and "## Session `s_m_SALES_PERFORMANCE_05_final_load`" in m2
    assert "IDMC equivalent" not in m2 and "Truncate target table option | No" in m2
    assert "no duplicates on the primary key" in m2 and "GROUP BY time_key, customer_key HAVING COUNT(*) > 1" in m2
    assert "allowed values for TAG" in m2 and "differential view is empty after the load" in m2
    assert "| 2 | Partition Key |" in m2 and "Duplicate Check" in m2
    st3 = informatica.spec(1, 5, load["step"], platform="idmc", plan=plan)
    assert "IDMC equivalent" in st3["markdown"]
    assert "error" in informatica.spec(1, 5, 42, plan=plan)
    stage = next(s for s in plan["steps"] if s["object"] == "charter_sb.sp_01_pending_stg")
    checks = informatica.validation_sql(plan, stage)
    assert any("stage count equals its source" in c["check"] for c in checks) and any("exclusion applied" in c["check"] for c in checks)
    assert all(c["sql"].lstrip("- \n").upper().startswith(("SELECT", "VERIFY", "SELECT")) or c["sql"].startswith("--") for c in checks)


def test_etl_mcp_tools(plan_env, monkeypatch):
    monkeypatch.setattr(tools, "run_query", lambda target, sql, purpose="", row_cap=None, timeout_sec=None, raw_values=False:
                        tools.QueryResult(columns=["N"], rows=[[0]], row_count=1, truncated=False, elapsed_ms=1, sql=sql, purpose=purpose))
    srv = mcp_server.build_server(plan_env.target("UAT", "EDW"))

    def call(_tool, **args):
        async def go():
            return await srv.call_tool(_tool, args)
        return asyncio.run(go())

    def js(res):
        return json.loads("".join(getattr(c, "text", "") for c in res.content))
    names = {t.name for t in asyncio.run(srv.list_tools())}
    assert {"etl_plan", "etl_step", "informatica_spec"} <= names
    p = js(call("etl_plan"))
    assert len(p["steps"]) == 5 and p["steps"][-1]["stage"] == "load" and isinstance(p["steps"][0]["dq_checks"], int)
    assert p["steps"][-1]["rules"] == ["2: Partition Key", "3: Daily Incremental Load"]
    s1 = js(call("etl_step", step=p["steps"][0]["step"]))
    assert s1["statements"][1]["validation"]["executed"] is True and "sql" in s1["statements"][1]
    s_short = js(call("etl_step", step=p["steps"][0]["step"], validate=False, sql_length=500))
    assert s_short["statements"][1]["has_more"] is False and "validation" not in s_short["statements"][1]
    spec = js(call("informatica_spec", step=0))
    assert spec["project"] == "SALES_PERFORMANCE" and spec["markdown"].startswith("# Informatica design")
    saved = js(call("informatica_spec", step=0, save_as="sales_performance_informatica_design"))
    assert saved["ok"] and saved["file"]["kind"] == "md" and saved["file"]["file_name"].endswith(".md") and "4. Workflow `wf_SALES_PERFORMANCE`" in " ".join(saved["sections"])
    assert "error" in js(call("etl_step", step=77))


# --------------------------------------------------------------------------- intake: etl_build + style --
def test_intake_etl_build_and_style(plan_env):
    t = plan_env.target("UAT", "EDW")
    ids = [int(d["doc_id"]) for d in documents.list_for_conversation(5, 1)]
    b = intake.analyze_request("Give me the SQLs to load data into the final table, the staging tables to create and the lineage, for Informatica", ids, 1, 5, t)
    assert "etl_build" in b["task_types"] and "etl_build" in b["playbooks"]
    assert b["etl_preview"] and b["etl_preview"]["steps"] == 5 and b["etl_preview"]["final_tables"] == ["charter.sales_performance"]
    text = intake.render_brief(b)
    assert "ETL plan pre-computed" in text and "step 5: charter.sales_performance (load)" in text and "informatica_spec(step=0" in text
    assert "Building the load (SQL + Informatica)" in text and "never creates, loads, alters or drops" in text
    # without documents, "lineage" alone is a database question
    b2 = intake.analyze_request("show me the lineage of sales_performance", [], 1, 5, t)
    assert "etl_build" not in b2["task_types"]
    # style requests become constraints and a brief line
    b3 = intake.analyze_request("plot monthly orders as a line chart, dark theme, no gridlines, with data labels, in shades of purple, slide-ready", [], 1, 5, t)
    c = b3["constraints"]
    assert c["chart_types"] == ["line"] and "purple" in c["colors"] and c["shades"]
    assert {"dark", "no_gridlines", "labels", "large_fonts"} <= set(c["style"]) and b3["specificity"] == "precise"
    assert 'visual style: ' in intake.render_brief(b3) and '"style": [...]' in intake.render_brief(b3)
    assert "visual_choice" in b3["playbooks"] and "Style words map to the chart spec" in playbooks.text_for(b3["playbooks"])


def test_chart_style_normalisation_and_fallback(plan_env):
    assert filegen.chart_style("dark, no grid lines, data labels; Large Fonts, bogus") == ["dark", "no_gridlines", "labels", "large_fonts"]
    assert filegen.chart_style(["curved", "percentage", "cvd"]) == ["smooth", "percent", "colorblind"]
    sp = filegen.validate_chart({"type": "bar", "title": "T", "labels": ["a", "b", "c"], "series": [{"name": "s", "values": [3, 1, 2]}],
                                 "style": "dark, sorted, percent, labels, horizontal"})
    assert sp["style"] == ["dark", "sorted", "percent", "labels", "horizontal"] and sp["horizontal"] is True
    data = filegen._apply_style_data(sp)
    assert data["labels"] == ["a", "c", "b"] and data["series"][0]["values"] == [50.0, 33.3, 16.7] and data["_percent"]
    png = filegen.chart_image(sp, "png")
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    st = filegen.validate_chart({"type": "stacked_bar", "labels": ["x"], "series": [{"name": "a", "values": [1]}, {"name": "b", "values": [3]}], "style": ["percent", "minimal", "pastel"]})
    d2 = filegen._apply_style_data(st)
    assert d2["series"][0]["values"] == [25.0] and d2["series"][1]["values"] == [75.0]
    assert filegen.chart_image(st, "svg")[:5] == b"<?xml"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_echarts_style_application(tmp_path):
    import subprocess
    from pathlib import Path
    js = Path(__file__).resolve().parents[1] / "daa_home" / "static" / "echarts-spec.js"
    script = f"""
const src = require('fs').readFileSync({json.dumps(str(js))}, 'utf8'); const w = {{}}; new Function('window', src)(w);
const o = w.daaChartOption({{type: 'bar', title: 't', labels: ['a','b','c'], series: [{{name: 's', values: [3,1,2]}}], style: ['dark','sorted','labels','percent','large_fonts','no_gridlines']}});
const o2 = w.daaChartOption({{type: 'line', labels: ['a','b'], series: [{{name: 's', values: [1,2]}}, {{name: 'q', values: [2,3]}}], style: ['minimal','smooth','no_markers','colorblind']}});
const o3 = w.daaChartOption({{type: 'bar', labels: ['a'], series: [{{name: 's', values: [1]}}]}});
console.log(JSON.stringify({{bg: o.backgroundColor, x: o.xAxis.data, d: o.series[0].data, grid: o.yAxis.splitLine, fs: o.title.textStyle.fontSize, pct: o.yAxis.axisLabel.formatter(50),
  legend: o2.legend === undefined, smooth: o2.series[0].smooth, sym: o2.series[0].showSymbol, col: o2.color[0], plain_bg: o3.backgroundColor === undefined, plain_tt: o3.tooltip.backgroundColor}}));
"""
    out = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    assert out["bg"] == "#1C1C1E" and out["x"] == ["a", "c", "b"] and out["d"] == [50, 33.3, 16.7] and out["grid"] == {"show": False}
    assert out["fs"] == 20.3 and out["pct"] == "50%" and out["legend"] and out["smooth"] == 0.5 and out["sym"] is False and out["col"] == "#0072B2"
    assert out["plain_bg"] and out["plain_tt"] == "rgba(255,255,255,0.88)"      # the theme is restored after a dark chart


# --------------------------------------------------------------------------- orchestrator --
def test_orchestrator_plan_and_budget(monkeypatch, tmp_path):
    cfg = make_config(tmp_path, max_turns_cap=250, question_timeout_sec=3600)
    p = orchestrator.plan({"task_types": ["etl_build", "file"], "documents": [{}, {}, {}], "specificity": "open"}, cfg.settings)
    assert p["profile"] == "etl_build" and p["effort"] == "high" and p["max_turns"] == 250 and p["time_budget_sec"] == 3600
    assert p["phases"]["documents"] >= 50 and "Plan of work (profile: etl_build" in orchestrator.render_plan(p)
    p2 = orchestrator.plan({"task_types": ["lookup"], "documents": [], "specificity": "open"}, cfg.settings)
    assert p2["profile"] == "lookup" and p2["max_turns"] == 60 and p2["time_budget_sec"] == 900
    p3 = orchestrator.plan({"task_types": ["visualize"], "documents": [], "specificity": "precise"}, cfg.settings)
    assert p3["phases"]["discover"] == 8
    monkeypatch.setenv("DAA_BUDGET", json.dumps({"phases": {"discover": 2, "query": 1}, "max_turns": 10, "time_budget_sec": 1000}))
    b = orchestrator.Budget.from_env()
    assert b.note_for("list_tables") is None and b.note_for("describe_table") is None
    n = b.note_for("search_schema")
    assert n and "discover budget used (3/2 calls)" in n and "prefer analyze" in n
    assert b.note_for("sample_values") is None            # warned once per multiple of the cap
    assert b.note_for("etl_plan") is None and b.summary()["by_phase"] == {"discover": 4, "documents": 1}
    notes = [b.note_for("render_chart") for _ in range(4)]            # calls 6..9
    assert notes[:2] == [None, None] and "8 of at most 10 tool calls used: wrap up" in notes[2] and notes[3] is None
    b.started -= 700
    assert "70% of the time budget" in (b.note_for("run_query") or "")
    monkeypatch.setenv("DAA_BUDGET", "not json")
    assert orchestrator.Budget.from_env().note_for("run_query") is None


# --------------------------------------------------------------------------- detached runs --
def test_run_manager_start_attach_replay_busy(tmp_path):
    make_config(tmp_path)
    mgr = runs.RunManager()
    gate = __import__("threading").Event()

    def factory():
        yield {"type": "status", "text": "working"}
        yield {"type": "text", "text": "hello"}
        gate.wait(5)
        yield {"type": "done", "message_id": 1}

    run = mgr.start(1, 9, "q?", factory)
    with pytest.raises(runs.RunBusy):
        mgr.start(1, 9, "again", factory)
    assert mgr.current(9) is run and mgr.running_for_user(1)[0]["question"] == "q?" and mgr.running_for_user(2) == []
    it = mgr.attach(run, 0, keepalive_sec=0.05)
    first = []
    while len(first) < 2:                                   # pings may interleave under load
        e = next(it)
        if e["type"] != "ping":
            first.append(e)
    assert [e["type"] for e in first] == ["status", "text"] and [e["seq"] for e in first] == [1, 2]
    ping = next(it)
    assert ping["type"] == "ping" and ping["seq"] == 2
    gate.set()
    rest = list(it)
    assert [e["type"] for e in rest if e["type"] != "ping"] == ["done", "end"] and run.done and run.error is None
    # replay from the middle, any number of times, after the run finished
    assert [e["seq"] for e in mgr.attach(run, 2)] == [3, 4]
    assert [e["type"] for e in mgr.attach(run, 0)][-1] == "end"
    log = (tmp_path / "users" / "u1" / "runs" / "c9.jsonl").read_text().splitlines()
    assert len(log) == 4 and json.loads(log[0])["seq"] == 1
    # a failing factory ends the run with an error event and status
    def boom():
        yield {"type": "status", "text": "x"}
        raise RuntimeError("kaboom")
    r2 = mgr.start(1, 10, "q", boom)
    evs = list(mgr.attach(r2, 0, keepalive_sec=0.05))
    assert evs[-1]["type"] == "error" and r2.error == "kaboom" and r2.status()["running"] is False
    # finished runs are swept after KEEP_FINISHED_SEC
    run.finished_at = time.time() - runs.KEEP_FINISHED_SEC - 1
    assert mgr.current(9) is None and mgr.current(10) is r2


def test_run_journal_is_visible_to_other_workers(tmp_path, monkeypatch):
    """A second RunManager (another uvicorn worker) sees the run through the journal: status, busy, replay/follow."""
    make_config(tmp_path)
    owner, other = runs.RunManager(), runs.RunManager()
    gate = __import__("threading").Event()

    def factory():
        yield {"type": "status", "text": "working"}
        gate.wait(5)
        yield {"type": "text", "delta": "hello"}
        yield {"type": "done", "message_id": 1}

    run = owner.start(1, 21, "long one", factory)
    time.sleep(0.1)
    st = other.file_status(1, 21)
    assert st and st["running"] and st["run_id"] == run.run_id and st["seq"] == 1 and st["question"] == "long one"
    assert other.running_for_user(1)[0]["conversation_id"] == 21 and other.current(21) is None
    monkeypatch.setattr(os, "getpid", lambda: 99999)            # pretend to be another process
    with pytest.raises(runs.RunBusy):
        other.start(1, 21, "again", factory)
    monkeypatch.undo()
    it = other.file_attach(1, 21, 0, keepalive_sec=0.05, poll_sec=0.02)
    first = next(it)
    assert first["type"] == "status" and first["seq"] == 1
    ping = next(it)
    assert ping["type"] == "ping"
    gate.set()
    rest = [e for e in it if e["type"] != "ping"]
    assert [e["type"] for e in rest] == ["text", "done", "end"] and rest[-1]["seq"] == 4
    st2 = other.file_status(1, 21)
    assert st2["running"] is False and st2["attachable"] and st2["seq"] == 4
    assert [e["seq"] for e in other.file_attach(1, 21, 2, keepalive_sec=0.05, poll_sec=0.02)] == [3, 4]
    assert other.running_for_user(1) == []
    # a run whose heartbeat stopped (worker died) is reported as not running, with an error
    meta = tmp_path / "users" / "u1" / "runs" / "c21.meta.json"
    m = json.loads(meta.read_text()); m["done"] = False; m["finished_at"] = None; meta.write_text(json.dumps(m))
    os.utime(meta, (time.time() - 5000, time.time() - 5000))
    st3 = other.file_status(1, 21)
    assert st3["running"] is False and "stopped without finishing" in st3["error"]
    evs = list(other.file_attach(1, 21, 4, keepalive_sec=0.05, poll_sec=0.02))
    assert evs and evs[-1]["type"] == "error"
