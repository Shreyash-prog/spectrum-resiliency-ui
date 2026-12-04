"""The Spectrum MCP server is what the person's Claude gets as tools. Started over stdio exactly as Claude Code starts
it, bound to one person and one environment; every query goes through the guard (SELECT-only, row cap, log)."""
import asyncio
import json
import os

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_HOUSEKEEPING"] = "0"


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("sodata-mcp")
    os.environ["SO_DATA_DIR"] = str(d)
    from app.platform import store
    store._PATH = None
    store.init()
    return d


EVENTS = {}


async def _session(calls):
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client
    from app.copilot import mcp_server
    EVENTS["path"] = mcp_server.events_file("editor@cox.com")
    cfg = mcp_server.mcp_config("editor@cox.com", "DEV", None, events_path=EVENTS["path"])["mcpServers"]["spectrum"]
    assert cfg["env"]["SO_MCP_EVENTS"] == EVENTS["path"]
    assert cfg["command"] and cfg["args"] == ["-m", "app.copilot.mcp_server"] and cfg["env"]["SO_MCP_ACTOR"] == "editor@cox.com"
    assert not any(k.startswith("CLAUDE") or k.startswith("ANTHROPIC") for k in cfg["env"])      # nothing of Claude's reaches the tools
    params = StdioServerParameters(command=cfg["command"], args=cfg["args"], cwd=cfg["cwd"], env=cfg["env"])
    out = {}
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            out["tools"] = [t.name for t in (await s.list_tools()).tools]
            out["calls"] = []
            for name, args in calls:
                res = await s.call_tool(name, args)
                out["calls"].append(json.loads("".join(getattr(c, "text", "") for c in res.content)))
    return out


def test_tools_over_stdio_are_read_only_and_logged(data_dir):
    out = asyncio.run(_session([
        ("pipelines", {"filter": "contact"}),
        ("run_query", {"sql": "SELECT COUNT(*) AS N FROM CHARTER.CONTACT_DICTIONARY", "purpose": "count rows"}),
        ("run_query", {"sql": "DELETE FROM CHARTER.CONTACT_DICTIONARY", "purpose": "nope"}),
        ("describe_table", {"schema": "CHARTER", "table": "CONTACT_DICTIONARY"}),
        ("jira_search", {"jql": "project = X"}),
    ]))
    assert {"find_tables", "describe_table", "run_query", "pipelines", "product_status", "load_history", "jira_search"} <= set(out["tools"])
    pipes, q, denied, desc, jira = out["calls"]
    assert pipes["count"] >= 1 and pipes["items"][0]["id"] == "contact-dictionary"
    assert q["query_id"].startswith("Q-") and q["columns"] == ["N"] and q["rows"][0][0] > 0 and "DEMO" in q["source"]
    assert "error" in denied and "SELECT" in denied["error"]          # DML refused by the guard with a readable reason
    assert "error" not in desc and desc.get("columns")
    assert "error" in jira                                            # no token connected: a clear error, not a crash
    from app.platform import store
    rows = store.rows("SELECT actor, source, status FROM so_query_log WHERE actor = ? ORDER BY at", ("editor@cox.com",))
    statuses = [r["status"] if isinstance(r, dict) else r[2] for r in rows]
    assert "OK" in statuses and "DENIED" in statuses                   # the DELETE was refused by the guard and logged as the person


def test_write_report_makes_a_downloadable_file(data_dir):
    md = "# Horizon BI Day 1 stories\n\nTwo stories were created today [J-1].\n\n## Stories\n\n| Key | Summary | Status |\n|---|---|---|\n| [HRZBIDAY1-3333](https://jira.cox.com/browse/HRZBIDAY1-3333) | Load **audit** | Open |\n| HRZBIDAY1-3337 | Fix | Done |\n\n## Next\n\n- check the epic\n- rerun tomorrow\n\n```sql\nSELECT 1 FROM DUAL\n```\n"
    out = asyncio.run(_session([("write_report", {"title": "ignored - the # title wins", "markdown": md, "format": "pdf"}),
                                ("write_report", {"title": "Stories", "markdown": md, "format": "xlsx"}),
                                ("write_report", {"title": "Bad", "markdown": md, "format": "docx"})]))
    pdf, xlsx, bad = out["calls"]
    assert pdf["report_id"].startswith("RPT-") and pdf["title"] == "Horizon BI Day 1 stories" and pdf["format"] == "pdf" and pdf["bytes"] > 500 and pdf["sections"] == 3
    assert pdf["url"] == f"/api/v1/copilot/files/{pdf['report_id']}" and xlsx["format"] == "xlsx" and xlsx["bytes"] > 500
    assert "error" in bad and "Format" in bad["error"]
    from app.platform import store
    r = store.one("SELECT owner, kind, path, title FROM so_reports WHERE report_id = ?", (pdf["report_id"],))
    assert r["owner"] == "editor@cox.com" and r["kind"] == "pdf" and open(r["path"], "rb").read(4) == b"%PDF"
    from app.reports import agent_report
    m = agent_report.model("T", md, "DEV", "x")
    tbl = next(b for s in m["sections"] for b in s["blocks"] if b["type"] == "table")
    assert tbl["columns"] == ["Key", "Summary", "Status"] and tbl["rows"][0] == ["HRZBIDAY1-3333 (https://jira.cox.com/browse/HRZBIDAY1-3333)", "Load audit", "Open"]
    assert any(b["type"] == "code" for s in m["sections"] for b in s["blocks"]) and any(b["type"] == "bullets" and len(b["items"]) == 2 for s in m["sections"] for b in s["blocks"])


def test_playbooks_as_tools(data_dir):
    out = asyncio.run(_session([
        ("plan", {"steps": ["judge the portfolio", "look at the laggards"], "intent": "health check"}),
        ("portfolio_status", {"only_attention": True}),
        ("open_incidents", {}),
        ("detect_anomalies", {"product_id": "contact-dictionary", "days": 30}),
        ("load_chart", {"product_id": "contact-dictionary", "days": 14}),
        ("render_chart", {"kind": "bar", "title": "Rows by source", "x": ["CSG", "ICOMS"], "series": [{"name": "rows", "data": [10, 20]}]}),
        ("downstream_impact", {"product_id": "contact-dictionary"}),
        ("executive_report", {"format": "html"}),
    ]))
    plan, port, incs, anom, chart, rc, imp, rep = out["calls"]
    assert plan["ok"] and plan["steps"] == ["judge the portfolio", "look at the laggards"]
    assert port["products"] > 5 and sum(port["counts"].values()) == port["products"] and port["slo"]["due"] >= 1 and isinstance(port["attention"], list)
    assert "count" in incs and all({"incident_id", "severity", "state"} <= set(i) for i in incs["items"])
    assert anom["query_id"].startswith("Q-") and "detection" in anom and len(anom["points"]) > 5
    assert chart["chart"]["kind"] == "line" and len(chart["chart"]["x"]) == len(chart["chart"]["series"][0]["data"]) and "expected" in chart["baseline"]
    assert rc["chart"]["kind"] == "bar" and rc["chart"]["title"] == "Rows by source" and rc["chart"]["x"] == ["CSG", "ICOMS"] and rc["chart"]["series"] == [{"name": "rows", "data": [10.0, 20.0]}]
    assert "downstream_products" in imp and rep["report_id"].startswith("RPT-") and rep["format"] == "html" and rep["url"].endswith(rep["report_id"])


def test_side_channel_records_queries_charts_and_files(data_dir):
    """Whatever the CLI stream looks like, the backend learns about every query, chart and file from the events file."""
    asyncio.run(_session([("run_query", {"sql": "SELECT COUNT(*) AS N FROM CHARTER.CONTACT_DICTIONARY", "purpose": "count"}),
                          ("render_chart", {"kind": "line", "title": "T", "x": ["a", "b"], "series": [{"name": "v", "data": [1, 2]}]}),
                          ("write_report", {"title": "R", "markdown": "# R\n\n- one", "format": "html"}),
                          ("run_query", {"sql": "DELETE FROM X", "purpose": "denied"})]))
    lines = [json.loads(l) for l in open(EVENTS["path"], encoding="utf-8") if l.strip()]
    lines_all = lines
    lines = [l for l in lines if l["kind"] != "nums"]                 # "nums" = the numbers each result carried (for critique)
    kinds = [l["kind"] for l in lines]
    assert kinds == ["query", "chart", "file"]                      # the denied statement records nothing
    assert any(l["kind"] == "nums" for l in lines_all)
    from app.platform import store
    r = store.one("SELECT path FROM so_reports WHERE report_id = ?", (lines[2]["file"]["report_id"],))
    html = open(r["path"], encoding="utf-8").read()
    assert "Charts" in html and "<svg" in html                          # the chart drawn earlier in the run went into the report
    assert lines[0]["query_id"].startswith("Q-") and lines[0]["columns"] == ["N"] and lines[0]["rows"][0][0] > 0
    assert lines[1]["spec"]["kind"] == "line" and lines[2]["file"]["report_id"].startswith("RPT-") and lines[2]["file"]["url"].endswith(lines[2]["file"]["report_id"])


def test_dataset_chart_critique_and_budget_tools(data_dir):
    from app.platform import secrets
    secrets.reset_cache()
    secrets.put("editor@cox.com", "jira", "demo-token-0123456789abcdef", account="editor@cox.com", meta={"site": "https://jira.example.com", "auth": "cloud", "email": "editor@cox.com"})
    os.environ["SO_MCP_MAX_CALLS"] = "10"
    out = asyncio.run(_session([
        ("extract", {"name": "contacts", "sql": "SELECT CONTACT_ID, CONTACT_TYPE_CD AS KIND, INSERT_DT FROM CHARTER.CONTACT_DICTIONARY", "purpose": "base"}),
        ("analyze", {"sql": "SELECT KIND, COUNT(*) AS n FROM contacts GROUP BY 1 ORDER BY n DESC", "save_as": "by_kind"}),
        ("render_chart", {"kind": "doughnut", "title": "Contacts by type", "dataset": "by_kind", "x": "KIND", "y": "n"}),
        ("render_chart", {"kind": "stacked_bar", "title": "Two series", "x": ["a", "b"], "series": [{"name": "p", "data": [1, 2]}, {"name": "q", "data": [3, 4]}]}),
        ("render_chart", {"kind": "heatmap", "title": "H", "x": ["a", "b"], "y_labels": ["r1"], "matrix": [[1, 2]]}),
        ("render_chart", {"kind": "radar", "title": "bad", "x": ["a"], "series": [{"name": "p", "data": [1]}]}),
        ("analyze", {"sql": "DROP TABLE contacts"}),
        ("jira_extract", {"name": "tickets", "jql": "project = DATA ORDER BY updated DESC"}),
        ("analyze", {"sql": "SELECT status, COUNT(*) AS n FROM tickets GROUP BY 1"}),
        ("write_report", {"title": "Contacts", "markdown": "# Contacts\n\n- ok", "format": "html", "tables": [{"title": "By type", "dataset": "by_kind"}]}),
        ("critique", {"answer_draft": "There are 123456789 contacts and 77 unknown rows."}),
    ]))
    ext, ana, donut, stacked, heat, bad_kind, denied, jx, jana, rep, crit = out["calls"]
    assert ext["name"] == "contacts" and ext["row_count"] > 100 and ext["query_id"].startswith("Q-") and "stats" in ext
    assert ana["saved_as"] == "by_kind" and ana["rows"]
    assert donut["chart"]["kind"] == "doughnut" and donut["chart"]["x"] and donut["chart"]["series"][0]["name"] == "n"          # numbers came from the dataset
    assert stacked["chart"]["stacked"] is True and heat["chart"]["matrix"] == [[1.0, 2.0]]
    assert "error" in bad_kind and "kind must be" in bad_kind["error"] and "error" in denied
    assert jx["name"] == "tickets" and jx["row_count"] >= 3 and jx["query_id"].startswith("J-") and jx["browse_url"].endswith("/browse/")
    assert jana["rows"] and sum(r[1] for r in jana["rows"]) == jx["row_count"]
    assert rep["format"] == "html" and rep["charts"] >= 3
    assert crit["count"] >= 1 and "123456789" in " ".join(crit["untraced_figures"]) and "budget_note" in crit          # budget note appears near the call cap
    os.environ.pop("SO_MCP_MAX_CALLS")
