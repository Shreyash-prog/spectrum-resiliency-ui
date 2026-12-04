"""The request engine: zip expansion, document model (xlsx/docx/sql/csv/png), intake brief, SQL intelligence,
visual recommendations and the MCP tools around them. Oracle and the app DB are stubbed."""
import asyncio
import io
import itertools
import json
import zipfile

import pytest

from daa import catalog, datasets, db, docmodel, documents, intake, mcp_server, playbooks, sqlintel, tools, viz
from conftest import make_config


# --------------------------------------------------------------------------- fixtures --
def _xlsx() -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active; ws.title = "Version Control"
    ws.append(["To Table of Contents"]); ws.append(["Project Name : CHARTER.SALES_PERFORMANCE"])
    ws.append(["Date", "Version", "Owner", "Summary of Changes", "Notes"])
    ws.append(["2026-04-17", "2.3", "J", "BIDAY1CHGID43: Added VIDEO_PSU_CNT\nBIDAY1CHGID50: exclude product_type = 'Home Security'", "--AUDIT\nselect count(*) from sales_performance where upper(product_type)='HOME SECURITY';"])
    ws.append(["2026-10-02", "5.0", "J", "CR 114: add XUMO_DEVICE_LEASE_CNT; defect 293 product tier fallback", None])
    m = wb.create_sheet("SALES_PERFORMANCE")
    m.append([None, "TARGET", None, None, None, "TRANSFORMATION", None, "SOURCE"])
    m.append(["Schema", "Table Name", "Column Name", "Data Type", "Business Definition", "Rule", "In Scope", "Source Table"])
    m.append(["CHARTER", "SALES_PERFORMANCE", "SNAPSHOT_DT", "DATE", "load date", "trunc(sysdate)", "Y", "DERIVED"])
    m.append(["CHARTER", "SALES_PERFORMANCE", "VIDEO_PSU_CNT", "NUMBER", "video psu count", "sum of video connects", "Y", "EDW.SALES_WORK_ORDER_DLY_FACT"])
    q = wb.create_sheet("SQL - 02_checkin_stg")
    sql = ["/*", "-- File notes", "*/", "create view charter_sb.sales_performance_02_checkin_stg_vw as", "with wo_sales as (", "  select swodf.customer_key, swodf.wo_nbr, swodf.new_service_qty",
           "  from edw.sales_work_order_dly_fact swodf", "  join edw.product_dim pd on pd.product_key = swodf.product_key", "  where swodf.wo_checked_in_dt_key >= date '2023-12-01'", "),",
           "wo as (", "  select * from edw.work_order_master_fact womf", "  left join charter.labor l on l.sales_nbr = womf.sales_nbr", ")", "select ws.customer_key, ws.wo_nbr, wo.sales_nbr",
           "from wo_sales ws", "join wo on wo.wo_nbr = ws.wo_nbr", "where ws.new_service_qty > 0;", "", "insert into charter_sb.sales_performance_02_checkin_stg", "select * from charter_sb.sales_performance_02_checkin_stg_vw;"]
    for line in sql:
        q.append([line])
    dq = wb.create_sheet("Data Quality")
    dq.append(["Rule Type", "Table", "Column", "Logic"]); dq.append(["Duplicate Check", "sales_performance", "TIME_KEY, CUSTOMER_KEY", "Unique"]); dq.append(["Not Null", "sales_performance", "keys", "Not null"])
    buf = io.BytesIO(); wb.save(buf); return buf.getvalue()


def _docx() -> bytes:
    import docx
    d = docx.Document()
    d.add_heading("EDIE Data Blueprint", 1)
    d.add_paragraph("Version: 5.0")
    d.add_heading("Overview", 2)
    d.add_paragraph("The SALES_PERFORMANCE table stores daily snapshots of work order detail. Source cci_fulf.wo_instl_dtl_pnd_rpt is truncated daily.")
    d.add_heading("Assumptions", 2)
    t = d.add_table(rows=3, cols=3)
    for r, vals in zip(t.rows, [["Assumption ID", "Description", "Accountable"], ["ASM001", "One-time history load from Dec 2023", "J"], ["ASM004", "INCOMPLETE pending orders excluded", "J"]]):
        for c, v in zip(r.cells, vals):
            c.text = v
    d.add_heading("Functional Requirements", 2)
    d.add_paragraph("FRQ-001 Daily incremental load, previous 3 days checked in work orders.")
    buf = io.BytesIO(); d.save(buf); return buf.getvalue()


DDL = """create table CHARTER.SALES_PERFORMANCE (
   SNAPSHOT_DT DATE not null,
   TIME_KEY DATE not null,
   CUSTOMER_KEY NUMBER not null,
   PRODUCT_TYPE VARCHAR2(255) not null,
   VIDEO_PSU_CNT NUMBER,
   PRODUCT_MRR_TOTAL_AMT NUMBER(12,2),
   constraint PK_SP primary key (TIME_KEY, CUSTOMER_KEY, PRODUCT_TYPE)
);
comment on table CHARTER.SALES_PERFORMANCE is 'Daily snapshots of work order detail.';
comment on column CHARTER.SALES_PERFORMANCE.VIDEO_PSU_CNT is 'The VIDEO_PSU_CNT represents incremental video PSUs; it''s 0 or 1.';
"""


def _png() -> bytes:
    from PIL import Image
    im = Image.new("RGB", (40, 30), (0, 118, 188)); buf = io.BytesIO(); im.save(buf, "PNG"); return buf.getvalue()


def _zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("20261002/mapping_v5.0.xlsx", _xlsx())
        z.writestr("20261002/Blueprint_v5.0.docx", _docx())
        z.writestr("20261002/SALES_PERFORMANCE_DDL_v5.0.sql", DDL)
        z.writestr("20261002/diagram.png", _png())
        z.writestr("20261002/sizes.csv", "table,rows\nA,10\nB,25\nC,7\n")
        z.writestr("__MACOSX/._junk", b"x")
        z.writestr("20261002/evil.exe", b"MZ")
        z.writestr("../escape.txt", b"nope")
    return buf.getvalue()


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg = make_config(tmp_path, extract_max_rows=5000)
    # app DB stub: documents live in a dict
    rows = {}
    ids = itertools.count(1)

    class FakeCtx:
        def __enter__(self): return object()
        def __exit__(self, *a): return False
    monkeypatch.setattr(db, "app_conn", lambda: FakeCtx())

    def insert_returning_id(conn, sql, params, col):
        if "daa_documents" in sql:
            did = next(ids)
            rows[did] = {"doc_id": did, "user_id": params["u"], "conversation_id": params["c"], "file_name": params["n"], "mime_type": params["m"],
                         "size_bytes": params["s"], "storage_path": "pending", "text_chars": 0, "extract_status": "READY", "message_id": None, "created_at": "t"}
            return did
        return next(ids)
    monkeypatch.setattr(db, "insert_returning_id", insert_returning_id)

    def execute(conn, sql, params=None):
        if "UPDATE daa_documents" in sql and params:
            rows[params["d"]].update({"storage_path": params["p"], "text_chars": params["t"], "extract_status": params["st"]})
        if "DELETE FROM daa_documents" in sql and params:
            rows.pop(params["d"], None)
        return 1
    monkeypatch.setattr(db, "execute", execute)
    monkeypatch.setattr(db, "fetch_one", lambda c, s, p=None: ({"n": 0} if "COUNT(*)" in s else rows.get(p["d"]) if p and "d" in p else None))
    monkeypatch.setattr(db, "fetch_all", lambda c, s, p=None: [r for r in rows.values() if r["conversation_id"] == p["c"]] if p and "c" in p else [])
    monkeypatch.setattr(datasets, "log_query", lambda *a, **k: 7)
    monkeypatch.setenv("DAA_USER_ID", "1"); monkeypatch.setenv("DAA_CONVERSATION_ID", "5")
    # a catalog with the subject table and one dimension
    t = cfg.target("UAT", "EDW")
    import time
    cat = {"target": t.code, "built_at": time.time(), "schemas": t.allowed_schemas, "table_count": 2, "tables": [
        {"schema": "EDW_DW", "table": "SALES_PERFORMANCE", "kind": "TABLE", "comment": "snapshots", "rows": 1200,
         "columns": [{"name": c, "type": "NUMBER", "nullable": True, "comment": ""} for c in ("TIME_KEY", "CUSTOMER_KEY", "PRODUCT_TYPE", "VIDEO_PSU_CNT")], "pk": ["TIME_KEY"], "fks": []},
        {"schema": "EDW_DW", "table": "LABOR", "kind": "TABLE", "comment": "", "rows": 50, "columns": [{"name": "SALES_NBR", "type": "NUMBER", "nullable": True, "comment": ""}], "pk": [], "fks": []}]}
    catalog._path(t).write_text(json.dumps(cat)); catalog._mem.clear()
    monkeypatch.setattr(sqlintel, "_lookup_all_objects", lambda target, keys: {})
    cfg.rows = rows
    return cfg


# --------------------------------------------------------------------------- tests --
def test_zip_expansion_guards():
    files, notes = docmodel.expand_zip(_zip())
    names = [f[0] for f in files]
    assert "20261002/mapping_v5.0.xlsx" in names and "20261002/diagram.png" in names and len(files) == 5
    assert not any("MACOSX" in n or n.endswith(".exe") or "escape" in n for n in names)
    assert any("executable" in n for n in notes) and any("unsafe path" in n for n in notes)


def test_store_zip_and_models(env):
    docs = documents.store_many(1, 5, "SALES_PERFORMANCE_FOLDER.zip", "application/zip", _zip())
    assert len(docs) == 5
    by = {d.file_name: d for d in docs}
    assert by["20261002__diagram.png"].extract_status == "IMAGE"
    x = by["20261002__mapping_v5.0.xlsx"]
    o = documents.outline(x.doc_id, 1)
    kinds = {p["title"]: p["kind"] for p in o["parts"]}
    assert kinds["SQL - 02_checkin_stg"] == "code" and kinds["SALES_PERFORMANCE"] == "table" and kinds["Version Control"] == "table"
    assert o["from_archive"].startswith("SALES_PERFORMANCE_FOLDER.zip:")
    assert "edw.sales_work_order_dly_fact" in o["entities"]["tables"] and "charter.labor" in o["entities"]["tables"]
    assert {"BIDAY1CHGID43", "BIDAY1CHGID50", "CR114", "DEFECT293"} <= set(o["entities"]["change_ids"])
    assert "5.0" in o["entities"]["versions"]
    st = {s["kind"] for s in o["sql_statements"]}
    assert "create_view" in st and "insert" in st
    cv = next(s for s in o["sql_statements"] if s["kind"] == "create_view")
    assert cv["target"] == "charter_sb.sales_performance_02_checkin_stg_vw" and "edw.product_dim" in cv["tables"] and "wo_sales" not in cv["tables"]
    # mapping sheet header detection skipped the TARGET/TRANSFORMATION banner row
    part = next(p for p in o["parts"] if p["title"] == "SALES_PERFORMANCE")
    tbl, err = documents.table_part(x.doc_id, 1, part["id"])
    assert err is None and tbl["columns"][:3] == ["Schema", "Table Name", "Column Name"] and len(tbl["rows"]) == 2
    rp = documents.read_part(x.doc_id, 1, next(p["id"] for p in o["parts"] if p["kind"] == "code"))
    assert "create view" in rp["text"] and rp["kind"] == "code"
    # word document: sections and tables
    w = by["20261002__Blueprint_v5.0.docx"]
    ow = documents.outline(w.doc_id, 1)
    titles = [p["title"] for p in ow["parts"]]
    assert any(t.startswith("Assumptions: table") for t in titles) and any(p["kind"] == "table" for p in ow["parts"])
    assert "cci_fulf.wo_instl_dtl_pnd_rpt" in ow["entities"]["tables"]
    # DDL
    s = by["20261002__SALES_PERFORMANCE_DDL_v5.0.sql"]
    os_ = documents.outline(s.doc_id, 1)
    assert os_["kind"] == "sql" and sum(1 for st in os_["sql_statements"] if st["kind"] == "create_table") == 1
    ddl = docmodel.parse_ddl(DDL)
    assert ddl[0]["table"] == "charter.sales_performance" and ddl[0]["primary_key"] == ["time_key", "customer_key", "product_type"]
    assert ddl[0]["columns"][4]["comment"].endswith("0 or 1.") and ddl[0]["columns"][0]["nullable"] is False
    # search still works across the model text
    hits = documents.search_text(5, 1, "Home Security")
    assert hits["count"] >= 1
    # image bytes
    data, fmt, err = documents.image_bytes(by["20261002__diagram.png"].doc_id, 1)
    assert err == "" and fmt == "png" and data[:4] == b"\x89PNG"
    # delete removes the model too
    documents.delete(x.doc_id, 1)
    assert documents.outline(x.doc_id, 1).get("error")


def test_intake_brief(env):
    docs = documents.store_many(1, 5, "SALES_PERFORMANCE_FOLDER.zip", "application/zip", _zip())
    ids = [d.doc_id for d in docs]
    t = env.target("UAT", "EDW")
    b = intake.analyze_request("How would the CR changes in these documents affect upstream and downstream tables, and does the mapping SQL make sense? Then give me QA SQL to test once implemented.", ids, 1, 5, t)
    assert {"change_impact", "sql_review", "qa_sql"} <= set(b["task_types"])
    assert "documents" in b["playbooks"] and "change_impact" in b["playbooks"]
    assert len(b["documents"]) == 5 and any(d["ddl_tables"] for d in b["documents"])
    subj = b["subjects"]
    assert any(o["name"] == "EDW_DW.SALES_PERFORMANCE" for o in subj["in_this_database"]) or any(h["name"] == "EDW_DW.SALES_PERFORMANCE" for h in subj["hint_matches"])
    assert "EDW.SALES_WORK_ORDER_DLY_FACT" in subj["not_visible"]
    text = intake.render_brief(b)
    assert "## Brief" in text and "change ids: BIDAY1CHGID43" in text and "not visible from this database account" in text and "## Change (CR) impact analysis" in text
    # precise visual request
    b2 = intake.analyze_request("Show the top 10 regions as a line chart in different shades of purple and export it as Excel", [], 1, 5, t)
    c = b2["constraints"]
    assert b2["specificity"] == "precise" and c["chart_types"] == ["line"] and c["colors"] == ["purple"] and c["shades"] and c["formats"] == ["xlsx"] and c["top_n"] == 10
    assert "visual_choice" in b2["playbooks"]
    # open visual request
    b3 = intake.analyze_request("visualize monthly activations", [], 1, 5, t)
    assert b3["specificity"] == "open" and "visualize_open" in b3["task_types"]
    assert "Specificity: open" in intake.render_brief(b3)
    assert playbooks.select(["lookup"], False) == ["data_analysis", "output_shaping", "clarify"]


def test_sql_intelligence(env, monkeypatch):
    t = env.target("UAT", "EDW")
    lin = sqlintel.lineage("insert into charter_sb.sp select a.x, count(*) n from edw_dw.sales_performance a join edw_dw.labor l on l.sales_nbr = a.customer_key where a.time_key >= date '2026-01-01' group by a.x")
    assert lin["kind"] == "insert" and lin["target"] == "charter_sb.sp" and lin["sources"] == ["edw_dw.sales_performance", "edw_dw.labor"]
    assert lin["joins"][0]["on"].startswith("l.sales_nbr") and "hard-coded date literal" in lin["risk_flags"] and lin["has_group_by"]
    objs = sqlintel.check_objects(t, ["edw_dw.sales_performance", "edw.nope", "LABOR"])
    assert objs["missing"] == ["EDW.NOPE"] and all(o["exists"] for o in objs["objects"] if o["name"] != "EDW.NOPE")

    def fake_run_query(target, sql, purpose="", row_cap=None, timeout_sec=None, raw_values=False):
        assert "FETCH FIRST 1 ROWS ONLY" in sql and row_cap == 1
        if "bad_col" in sql:
            return tools.QueryResult(columns=[], rows=[], row_count=0, truncated=False, elapsed_ms=1, sql=sql, purpose=purpose, status="DB_ERROR", error="ORA-00904: invalid identifier")
        return tools.QueryResult(columns=["N"], rows=[[3]], row_count=1, truncated=False, elapsed_ms=4, sql=sql, purpose=purpose)
    monkeypatch.setattr(tools, "run_query", fake_run_query)
    v = sqlintel.validate(t, "select count(*) n from edw_dw.sales_performance sp where sp.video_psu_cnt not in (0,1)")
    assert v["ok"] and v["executed"] and v["columns"] == ["N"] and v["sample_row"] == [3] and not v["warnings"]
    v2 = sqlintel.validate(t, "select sp.bad_col from edw_dw.sales_performance sp")
    assert not v2["ok"] and "ORA-00904" in v2["errors"][0] and any("columns not found" in w for w in v2["warnings"])
    v3 = sqlintel.validate(t, "insert into edw_dw.sales_performance select * from edw.other")
    assert v3["ok"] and not v3["executed"] and any("never executed" in w for w in v3["warnings"]) and "EDW.OTHER" in v3["warnings"][0]


def test_recommend_visuals(env, monkeypatch):
    rows = [["2026-01", "WEB", 120.5, 10], ["2026-01", "STORE", 80.0, 7], ["2026-02", "WEB", 100.0, 9], ["2026-02", "STORE", 95.25, 9]]
    datasets.from_rows(1, 5, "orders", ["MONTH", "CHANNEL", "REVENUE", "REPS"], rows, "test")
    rec = viz.recommend(1, 5, "orders")
    kinds = [r["spec"]["type"] for r in rec["recommendations"]]
    assert kinds[0] == "line" and rec["recommendations"][0]["spec"]["series_by"] == "CHANNEL" and rec["column_roles"]["MONTH"] == "time"
    assert "bar" in kinds or "horizontal_bar" in kinds
    assert "error" in viz.recommend(1, 5, "nope")


def test_engine_mcp_tools(env, monkeypatch):
    docs = documents.store_many(1, 5, "SALES_PERFORMANCE_FOLDER.zip", "application/zip", _zip())
    by = {d.file_name: d for d in docs}
    monkeypatch.setattr(tools, "run_query", lambda target, sql, purpose="", row_cap=None, timeout_sec=None, raw_values=False:
                        tools.QueryResult(columns=["N"], rows=[[0]], row_count=1, truncated=False, elapsed_ms=1, sql=sql, purpose=purpose))
    srv = mcp_server.build_server(env.target("UAT", "EDW"))

    def call(_tool, **args):
        async def go():
            res = await srv.call_tool(_tool, args)
            return res
        return asyncio.run(go())

    def js(res):
        return json.loads("".join(getattr(c, "text", "") for c in res.content))
    names = {t.name for t in asyncio.run(srv.list_tools())}
    for n in ("document_outline", "read_part", "load_table_part", "document_sql", "view_image", "check_objects", "sql_lineage", "validate_sql", "recommend_visuals"):
        assert n in names
    ld = js(call("list_documents"))
    assert ld["count"] == 5 and any(d["image"] for d in ld["documents"]) and all(d["from_archive"] for d in ld["documents"])
    x = by["20261002__mapping_v5.0.xlsx"].doc_id
    o = js(call("document_outline", doc_id=x))
    code_part = next(p["id"] for p in o["parts"] if p["kind"] == "code")
    tbl_part = next(p["id"] for p in o["parts"] if p["title"] == "Data Quality")
    sq = js(call("document_sql", doc_id=x))
    assert sq["count"] >= 2
    one = js(call("document_sql", doc_id=x, part_id=code_part, n=sq["statements"][0]["n"]))
    assert "create view" in one["sql"].lower()
    lin = js(call("sql_lineage", sql=one["sql"]))
    assert "edw.sales_work_order_dly_fact" in lin["sources"] and lin["kind"] == "create_view"
    ds = js(call("load_table_part", doc_id=x, part_id=tbl_part, name="dq_rules"))
    assert ds["name"] == "dq_rules" and ds["row_count"] == 2 and ds["kind"] == "document"
    an = js(call("analyze", name="dq_types", sql='SELECT "Rule_Type", COUNT(*) AS n FROM dq_rules GROUP BY 1', purpose="count rule types"))
    assert an["row_count"] == 2
    img = call("view_image", doc_id=by["20261002__diagram.png"].doc_id)
    assert any(getattr(c, "type", "") == "image" for c in img.content)
    assert "error" in js(call("view_image", doc_id=x))
    co = js(call("check_objects", names="edw_dw.sales_performance, edw.sales_work_order_dly_fact"))
    assert co["missing"] == ["EDW.SALES_WORK_ORDER_DLY_FACT"]
    v = js(call("validate_sql", sql="select count(*) n from edw_dw.sales_performance"))
    assert v["ok"] and v["executed"]
    rv = js(call("recommend_visuals", dataset="dq_rules"))
    assert rv["recommendations"]
