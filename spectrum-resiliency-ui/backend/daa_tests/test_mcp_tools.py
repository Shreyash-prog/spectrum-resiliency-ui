"""The MCP server's v4 tools called through MCPServer.call_tool on an asyncio loop (as Claude Code does),
with Oracle/DB stubbed: diagrams, ERD from the catalog, images (Chromium from a loop thread), report flow."""
import asyncio
import itertools
import json
import os
import time

import pytest

from daa import catalog, datasets, filegen, mcp_server, report, tools
from conftest import make_config


@pytest.fixture
def server(tmp_path, monkeypatch):
    cfg = make_config(tmp_path, extract_max_rows=1000, report_table_max_rows=50)
    monkeypatch.setenv("DAA_USER_ID", "1"); monkeypatch.setenv("DAA_CONVERSATION_ID", "5")
    qids = itertools.count(100)
    monkeypatch.setattr(datasets, "log_query", lambda *a, **k: next(qids))
    rids = itertools.count(1)
    monkeypatch.setattr(report, "_new_id", lambda *a, **k: next(rids))
    monkeypatch.setattr(report, "_db_update", lambda *a, **k: None)
    monkeypatch.setattr(report, "record_build", lambda u, c, rep, files, warnings: None)
    fids = itertools.count(1)
    stored = {}

    def fake_store(user_id, conversation_id, env, dbn, kind, file_name, data):
        fid = next(fids); p = tmp_path / f"out_{fid}_{filegen._safe_name(file_name, kind)}"; p.write_bytes(data)
        stored[fid] = {"file_id": fid, "user_id": user_id, "conversation_id": conversation_id, "file_name": p.name, "kind": kind, "size_bytes": len(data), "storage_path": str(p), "message_id": None}
        return {"file_id": fid, "file_name": p.name, "kind": kind, "size_bytes": len(data), "download_url": f"/api/files/{fid}"}
    monkeypatch.setattr(filegen, "store_file", fake_store)
    monkeypatch.setattr(filegen, "get_file", lambda fid, uid: stored.get(fid))
    from daa import queries
    monkeypatch.setattr(queries, "load_result", lambda u, c, q: {"query_id": q, "sql": "SELECT 1 FROM dual", "purpose": "p", "env": "UAT", "db": "EDW", "row_count": 1, "elapsed_ms": 1, "status": "OK"})

    def fake_run_query(target, sql, purpose="", row_cap=None, timeout_sec=None, raw_values=False):
        rows = [["2026-01", "WEB", 120.5], ["2026-01", "STORE", 80.0], ["2026-02", "WEB", 100.0], ["2026-02", "STORE", 95.25]]
        return tools.QueryResult(columns=["MONTH", "CHANNEL", "REVENUE"], rows=rows, row_count=4, truncated=False, elapsed_ms=3, sql=sql, purpose=purpose)
    monkeypatch.setattr(tools, "run_query", fake_run_query)
    t = cfg.target("UAT", "EDW")
    cat = {"target": t.code, "built_at": time.time(), "schemas": t.allowed_schemas, "table_count": 2, "tables": [
        {"schema": "EDW_DW", "table": "SALES_ORDER", "kind": "TABLE", "comment": "", "rows": 10, "pk": ["ORDER_ID"], "fks": [{"column": "CHANNEL_KEY", "ref": "EDW_DW.SALES_CHANNEL_DIM"}],
         "columns": [{"name": "ORDER_ID", "type": "NUMBER", "nullable": False, "comment": ""}, {"name": "CHANNEL_KEY", "type": "NUMBER", "nullable": True, "comment": ""}]},
        {"schema": "EDW_DW", "table": "SALES_CHANNEL_DIM", "kind": "TABLE", "comment": "", "rows": 1, "pk": ["CHANNEL_KEY"], "fks": [], "columns": [{"name": "CHANNEL_KEY", "type": "NUMBER", "nullable": False, "comment": ""}]}]}
    catalog._path(t).write_text(json.dumps(cat)); catalog._mem.clear()
    srv = mcp_server.build_server(t)
    srv._stored = stored
    return srv


def call(server, _tool, **args):
    async def go():
        res = await server.call_tool(_tool, args)
        text = "".join(getattr(c, "text", "") for c in res.content)
        return json.loads(text)
    return asyncio.run(go())


def test_tool_list(server):
    names = {t.name for t in asyncio.run(server.list_tools())}
    for n in ("render_chart", "render_diagram", "erd_diagram", "create_file", "create_image", "plan_report", "write_section", "add_section",
              "add_table", "add_chart", "add_diagram", "add_code", "add_kpis", "cite", "get_report", "remove_block", "build_report", "extract", "analyze"):
        assert n in names


def test_diagrams_and_chart(server):
    d = call(server, "render_diagram", mermaid="flowchart LR\n A --> B", title="Flow")
    assert d["ok"] and d["diagram"]["code"].startswith("flowchart")
    assert "error" in call(server, "render_diagram", mermaid="  ")
    e = call(server, "erd_diagram", tables="sales_order")
    assert e["ok"] and "erDiagram" in e["diagram"]["code"] and e["relationships"] == 1
    assert "error" in call(server, "erd_diagram", tables="nope")
    c = call(server, "render_chart", spec=json.dumps({"type": "gauge", "title": "G", "value": 3, "min": 0, "max": 10}))
    assert c["ok"] and c["chart"]["type"] == "gauge"
    assert "error" in call(server, "render_chart", spec=json.dumps({"type": "sankey", "nodes": [], "links": []}))


def test_image_and_file_from_loop_thread(server):
    img = call(server, "create_image", spec=json.dumps({"type": "pie", "title": "Share", "labels": ["a", "b"], "series": [{"values": [1, 2]}]}), format="svg")
    assert img["ok"] and img["file"]["kind"] == "svg"
    img2 = call(server, "create_image", spec=json.dumps({"type": "bar", "title": "B", "labels": ["a"], "series": [{"values": [1]}]}), format="png", width=600, height=300)
    assert img2["ok"] and img2["file"]["size_bytes"] > 2000
    f = call(server, "create_file", kind="html", file_name="page", content="# Hi\n\n[[chart:1]]", title="Page",
             charts=json.dumps([{"type": "line", "title": "L", "labels": ["a", "b"], "series": [{"values": [1, 2]}]}]))
    assert f["ok"] and f["file"]["file_name"].endswith(".html")
    sqlf = call(server, "create_file", kind="sql", file_name="q", content=json.dumps({"query_ids": [100]}), title="Queries")
    assert sqlf["ok"] and open(server._stored[sqlf["file"]["file_id"]]["storage_path"]).read().count("SELECT 1") == 1


def test_report_flow(server):
    ex = call(server, "extract", name="orders", sql="SELECT * FROM edw_dw.orders", purpose="orders")
    assert ex["name"] == "orders"
    an = call(server, "analyze", name="by_channel", sql='SELECT "CHANNEL", SUM("REVENUE") AS revenue FROM orders GROUP BY 1 ORDER BY 1', purpose="totals")
    assert an["row_count"] == 2
    plan = call(server, "plan_report", title="Orders", sections='["Summary", "Detail"]', subtitle="Jan-Feb")
    rid = plan["report_id"]
    assert [s["id"] for s in plan["sections"]] == ["s1", "s2"]
    assert call(server, "write_section", report_id=rid, section="Summary", markdown="Revenue **up**.")["ok"]
    assert call(server, "add_kpis", report_id=rid, section="s1", items='[{"label": "Revenue", "value": "395.8", "delta": "+4%", "tone": "good"}]')["ok"]
    t = call(server, "add_table", report_id=rid, section="s2", caption="By channel", dataset="by_channel")
    assert t["lineage_query_ids"] == [100]
    assert "error" in call(server, "add_table", report_id=rid, section="s2", caption="x", dataset="missing")
    assert call(server, "add_chart", report_id=rid, section="2", spec=json.dumps({"type": "bar", "title": "Rev", "dataset": "by_channel", "x": "CHANNEL", "y": "revenue"}), caption="Revenue")["ok"]
    assert call(server, "add_diagram", report_id=rid, section="s2", mermaid="flowchart LR\n orders --> by_channel", caption="Lineage")["ok"]
    assert call(server, "add_code", report_id=rid, section="s2", code="SELECT 1", caption="Key query")["ok"]
    assert call(server, "add_section", report_id=rid, title="Method", after="s2")["sections"][-1]["title"] == "Method"
    o = call(server, "get_report", report_id=rid)
    assert o["sections"][1]["blocks"] == 4 and o["sections"][2]["blocks"] == 0
    b = call(server, "build_report", report_id=rid, formats="pdf,html,md", file_name="orders")
    assert b["ok"] and [f["kind"] for f in b["files"]] == ["pdf", "html", "md"] and b["errors"] == []
    assert any("Empty sections" in w for w in b["warnings"]) and b["queries_in_appendix"] == 2
    assert "error" in call(server, "build_report", report_id=99, formats="pdf")
    assert "error" in call(server, "get_report", report_id=rid + 10)
