"""Report model + renderers (Typst PDF, XlsxWriter, HTML, Markdown), SQL/TXT files, images. No Oracle: DB calls stubbed."""
import io
import itertools
import json
import zipfile

import pytest

from daa import datasets, filegen, report, tools
from daa.render import build, common, html_report, textfiles
from conftest import make_config


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    c = make_config(tmp_path, extract_max_rows=1000, analyze_timeout_sec=5, report_table_max_rows=50)
    qids = itertools.count(100)
    monkeypatch.setattr(datasets, "log_query", lambda *a, **k: next(qids))
    rids = itertools.count(1)
    monkeypatch.setattr(report, "_new_id", lambda *a, **k: next(rids))
    monkeypatch.setattr(report, "_db_update", lambda *a, **k: None)
    monkeypatch.setattr(report, "record_build", lambda u, c, rep, files, warnings: (rep["builds"].append({"built_at": 1, "formats": [f["kind"] for f in files], "files": files, "warnings": warnings}), rep.__setitem__("status", "BUILT"), report.save(u, c, rep)))
    fids = itertools.count(1)
    stored = {}

    def fake_store(user_id, conversation_id, env, dbn, kind, file_name, data):
        fid = next(fids)
        p = tmp_path / f"out_{fid}_{filegen._safe_name(file_name, kind)}"
        p.write_bytes(data)
        stored[fid] = {"file_id": fid, "user_id": user_id, "conversation_id": conversation_id, "file_name": p.name, "kind": kind,
                       "size_bytes": len(data), "storage_path": str(p), "message_id": None}
        return {"file_id": fid, "file_name": p.name, "kind": kind, "size_bytes": len(data), "download_url": f"/api/files/{fid}", "path": str(p)}
    monkeypatch.setattr(filegen, "store_file", fake_store)
    monkeypatch.setattr(filegen, "get_file", lambda fid, uid: stored.get(fid))
    # query results on disk (as the MCP server writes them)
    from daa import queries
    monkeypatch.setattr(queries, "load_result", lambda u, c, q: {"query_id": q, "sql": f"SELECT {q} FROM dual", "purpose": f"purpose {q}", "env": "UAT", "db": "EDW", "row_count": 4, "elapsed_ms": 12, "status": "OK"} if q >= 100 else None)
    c.stored = stored
    return c


ROWS = [["2026-01", "WEB", 120.5, 10], ["2026-01", "STORE", 80.0, 7], ["2026-02", "WEB", 100.0, None], ["2026-02", "STORE", 95.25, 9]]
COLS = ["MONTH", "CHANNEL", "REVENUE", "REPS"]


def seed(cfg, monkeypatch):
    def fake_run_query(target, sql, purpose="", row_cap=None, timeout_sec=None, raw_values=False):
        return tools.QueryResult(columns=COLS, rows=ROWS, row_count=len(ROWS), truncated=False, elapsed_ms=7, sql=sql, purpose=purpose)
    monkeypatch.setattr(tools, "run_query", fake_run_query)
    datasets.extract(1, 5, cfg.target("UAT", "EDW"), "orders", "SELECT * FROM edw_dw.orders", "monthly orders")
    datasets.analyze(1, 5, "by_channel", 'SELECT "CHANNEL", SUM("REVENUE") AS revenue FROM orders GROUP BY 1 ORDER BY 1', "totals by channel")


def test_lineage_and_blocks(cfg, monkeypatch):
    seed(cfg, monkeypatch)
    assert report.lineage(1, 5, "by_channel") == [100]
    o = report.plan(1, 5, "UAT", "EDW", "Orders review", '["Summary", "Detail", "Method"]', "Q1", "Finance")
    assert o["report_id"] == 1 and [s["id"] for s in o["sections"]] == ["s1", "s2", "s3"]
    r = report.add_block(1, 5, 1, "summary", {"type": "markdown", "text": "## Headline\n\nRevenue **up**."})
    assert r["section"] == "s1"
    r = report.add_block(1, 5, 1, "2", {"type": "table", "dataset": "by_channel", "caption": "Revenue by channel"})
    assert r["lineage_query_ids"] == [100]
    r = report.add_block(1, 5, 1, "Detail", {"type": "chart", "spec": {"type": "bar", "title": "Rev", "dataset": "by_channel", "x": "CHANNEL", "y": "revenue"}, "caption": "c"})
    assert r["block_type"] == "chart"
    with pytest.raises(report.ReportError):
        report.add_block(1, 5, 1, "nope", {"type": "markdown", "text": "x"})
    with pytest.raises(report.ReportError):
        report.add_block(1, 5, 1, "s1", {"type": "table", "dataset": "missing"})
    with pytest.raises(report.ReportError):
        report.add_block(1, 5, 1, "s1", {"type": "table", "dataset": "orders", "columns": ["NOPE"]})
    report.cite(1, 5, 1, "101, 102")
    rep = report.load(1, 5, 1)
    assert report.all_query_ids(rep) == [100, 101, 102]
    warns = report.gates(1, 5, rep)
    assert any("Empty sections" in w for w in warns) and any("no title" not in w for w in warns)
    rb = report.add_block(1, 5, 1, "s3", {"type": "code", "code": "SELECT 1", "language": "sql"})
    assert report.remove_block(1, 5, 1, rb["block_id"])["ok"]
    assert report.outline(report.load(1, 5, 1))["sections"][2]["blocks"] == 0


def _full_report(cfg, monkeypatch):
    seed(cfg, monkeypatch)
    report.plan(1, 5, "UAT", "EDW", "Orders review", ["Executive summary", "Channels", "Method"], "January to February 2026", "Finance leadership")
    report.add_block(1, 5, 1, "s1", {"type": "kpis", "items": [{"label": "Revenue", "value": "$395.8k", "delta": "+4.2% MoM", "tone": "good"}, {"label": "Reps", "value": "26", "delta": "-1", "tone": "bad"}]})
    report.add_block(1, 5, 1, "s1", {"type": "markdown", "text": "# Headline\n\nRevenue grew **4.2%**; WEB led.\n\n- WEB 220.5\n- STORE 175.25\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```sql\nSELECT 1 FROM dual\n```"})
    report.add_block(1, 5, 1, "s2", {"type": "table", "dataset": "orders", "caption": "All orders", "columns": ["MONTH", "CHANNEL", "REVENUE"]})
    report.add_block(1, 5, 1, "s2", {"type": "table", "dataset": "by_channel", "caption": "By channel"})
    report.add_block(1, 5, 1, "s2", {"type": "chart", "spec": {"type": "line", "title": "Revenue by month", "dataset": "orders", "x": "MONTH", "y": "REVENUE", "series_by": "CHANNEL"}, "caption": "WEB vs STORE"})
    report.add_block(1, 5, 1, "s2", {"type": "chart", "spec": {"type": "treemap", "title": "Share", "data": [{"name": "WEB", "value": 220.5}, {"name": "STORE", "value": 175.25}]}, "caption": "Share of revenue"})
    report.add_block(1, 5, 1, "s3", {"type": "diagram", "code": "flowchart LR\n  A[orders] --> B[by_channel]", "caption": "Lineage"})
    report.add_block(1, 5, 1, "s3", {"type": "code", "code": "SELECT channel, SUM(revenue) FROM edw_dw.orders GROUP BY channel", "language": "sql", "caption": "Key query"})
    img = filegen.create_image(1, 5, "UAT", "EDW", {"type": "gauge", "title": "Target", "value": 72, "min": 0, "max": 100, "unit": "%"}, "png", "target")
    report.add_block(1, 5, 1, "s3", {"type": "image", "file_id": img["file_id"], "caption": "Attainment"})


def test_build_all_formats(cfg, monkeypatch):
    _full_report(cfg, monkeypatch)
    res = build.build(1, 5, "UAT", "EDW", 1, "pdf, xlsx,html,md,docx,pptx", "orders_review")
    assert res["ok"] and res["errors"] == [] and [f["kind"] for f in res["files"]] == ["pdf", "xlsx", "html", "md", "docx"]
    assert res["queries_in_appendix"] == 2            # Oracle extract (query 100) + the local DuckDB step behind by_channel
    files = {f["kind"]: open(f["path"], "rb").read() for f in res["files"]}
    assert files["pdf"][:4] == b"%PDF"
    import docx as _docx
    d = _docx.Document(io.BytesIO(files["docx"]))
    dtext = "\n".join(p.text for p in d.paragraphs)
    assert "Orders review" in dtext and "Executive summary" in dtext and "Appendix" in dtext and len(d.tables) >= 1 and len(d.inline_shapes) >= 2
    from pypdf import PdfReader
    rd = PdfReader(io.BytesIO(files["pdf"]))
    text = "".join(p.extract_text() for p in rd.pages)
    assert "Orders review" in text and "Executive summary" in text and "Appendix" in text and "Page 1 of" in text
    assert sum(len(p.images) for p in rd.pages) >= 3            # two charts + image (+ diagram when chromium)
    names = zipfile.ZipFile(io.BytesIO(files["xlsx"])).namelist()
    assert "xl/charts/chart1.xml" in names
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(files["xlsx"]))
    assert wb.sheetnames[0] == "Summary" and "All orders" in wb.sheetnames and "Charts" in wb.sheetnames and "Queries" in wb.sheetnames
    assert wb["All orders"].max_row == 7 and wb["All orders"]["A3"].value == "All orders" or wb["All orders"]["A1"].value == "All orders"
    html = files["html"].decode()
    assert "echarts" in html and "daaChartOption" in html and "mermaid" in html and 'id="s1"' in html and "Appendix" in html
    assert "<script src=" not in html                           # fully self-contained
    assert "Revenue grew <strong>4.2%</strong>" in html
    md = files["md"].decode()
    assert md.startswith("# Orders review") and "| MONTH | CHANNEL | REVENUE |" in md and "```mermaid" in md
    rep = report.load(1, 5, 1)
    assert rep["status"] == "BUILT" and rep["builds"][-1]["formats"] == ["pdf", "xlsx", "html", "md", "docx"]


def test_markdown_parser_and_escaping():
    nodes = common.parse_markdown("# T\n\npara **b** `c`\n\n- x\n- y\n\n1. a\n2) b\n\n> q\n\n---\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```sql\nSELECT 1\n```\n\n[[chart:2]]\n")
    assert [n["type"] for n in nodes] == ["heading", "para", "bullets", "numbered", "quote", "rule", "table", "code", "chartref"]
    assert nodes[-1]["index"] == 1 and nodes[6]["rows"] == [["1", "2"]]
    from daa.render import typst_pdf
    assert typst_pdf._s('a"b\\c\nd') == '"a\\"b\\\\c\\nd"'
    h = html_report.markdown_html("x <script>alert(1)</script> **y**")
    assert "<script>" not in h and "&lt;script&gt;" in h and "<strong>y</strong>" in h
    assert 'class="k">SELECT' in html_report.sql_html("select 1 from dual -- c")


def test_pdf_typst_injection_safe():
    md = "# Title\n\n#eval(\"1+1\") and $x^2$ and *stars* [brackets] `#raw` \\ backslash\n"
    pdf = filegen.render("pdf", md, "Inj", None)
    from pypdf import PdfReader
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages)
    assert '#eval("1+1")' in text and "$x^2$" in text and "[brackets]" in text


def test_sql_and_txt_files(cfg):
    sql = filegen.render("sql", "select a,b from t where x=1 order by a; select count(*) from u", "My script", None, "UAT", "EDW", 1, 5).decode()
    assert sql.startswith("-- ====") and "-- Source: UAT / EDW" in sql and "2 statement(s)" in sql and "ORDER BY a;" in sql
    assert sql.count(";\n") == 2
    sql2 = filegen.render("sql", json.dumps({"query_ids": [100, 7]}), "Exports", None, "UAT", "EDW", 1, 5).decode()
    assert "purpose 100" in sql2 and "SELECT 100\nFROM dual;" in sql2 and "not found" in sql2
    txt = filegen.render("txt", "# Head\n\nSome *text* here.\n\n| a | b |\n|---|---|\n| 1 | 22 |", "Notes", None, "UAT", "EDW").decode()
    assert txt.startswith("Notes\nSource: UAT / EDW") and "HEAD\n====" in txt and "a  b" in txt.replace("   ", "  ") and "22" in txt
    t2 = filegen.render("txt", json.dumps({"columns": ["n", "v"], "rows": [["x", 1.5]]}), None, None, "", "").decode()
    assert "x  1.50" in t2 and "-  ----" in t2


def test_html_file_kinds(cfg):
    page = filegen.render("html", "# Hello\n\nText\n\n[[chart:1]]", "Page", [{"type": "pie", "title": "P", "labels": ["a", "b"], "series": [{"values": [1, 2]}]}], "UAT", "EDW").decode()
    assert page.startswith("<!doctype html>") and 'id="ch1"' in page and "echarts" in page and "<title>Page</title>" in page
    authored = filegen.render("html", '<html><head><script src="https://cdn.x/y.js"></script></head><body><h1>Mine</h1><p>[[chart:1]]</p></body></html>', None,
                              [{"type": "bar", "title": "B", "labels": ["a"], "series": [{"values": [1]}]}], "", "").decode()
    assert "<h1>Mine</h1>" in authored and "cdn.x" not in authored and 'id="daa_ch1"' in authored and "daaChartOption" in authored


def test_create_image_formats(cfg):
    spec = {"type": "bar", "title": "B", "labels": ["a", "b"], "series": [{"values": [1, 2]}]}
    png = filegen.create_image(1, 5, "UAT", "EDW", spec, "png", "b")
    jpg = filegen.create_image(1, 5, "UAT", "EDW", json.dumps(spec), "jpg", "b.jpg", 800, 400)
    svg = filegen.create_image(1, 5, "UAT", "EDW", spec, "svg", "")
    assert png["file_name"].endswith(".png") and jpg["kind"] == "jpeg" and jpg["file_name"].endswith(".jpeg") and svg["file_name"].endswith("B.svg")
    assert open(svg["path"], "rb").read()[:5] == b"<?xml" and open(jpg["path"], "rb").read()[:3] == b"\xff\xd8\xff"
    with pytest.raises(filegen.FileError):
        filegen.create_image(1, 5, "UAT", "EDW", spec, "gif", "x")


def test_catalog_erd(cfg):
    import json as _j, time
    from daa import catalog
    t = cfg.target("UAT", "EDW")
    cat = {"target": t.code, "built_at": time.time(), "schemas": t.allowed_schemas, "table_count": 2, "tables": [
        {"schema": "EDW_DW", "table": "SALES_ORDER", "kind": "TABLE", "comment": "", "rows": 10,
         "columns": [{"name": "ORDER_ID", "type": "NUMBER", "nullable": False, "comment": ""}, {"name": "CHANNEL_KEY", "type": "NUMBER", "nullable": True, "comment": ""},
                     {"name": "NOTE", "type": "VARCHAR2(10)", "nullable": True, "comment": ""}],
         "pk": ["ORDER_ID"], "fks": [{"column": "CHANNEL_KEY", "ref": "EDW_DW.SALES_CHANNEL_DIM"}]},
        {"schema": "EDW_DW", "table": "SALES_CHANNEL_DIM", "kind": "TABLE", "comment": "", "rows": 1,
         "columns": [{"name": "CHANNEL_KEY", "type": "NUMBER", "nullable": False, "comment": ""}], "pk": ["CHANNEL_KEY"], "fks": []}]}
    catalog._path(t).write_text(_j.dumps(cat)); catalog._mem.clear()
    res = catalog.erd(t, ["sales_order"], "keys")
    code = res["mermaid"]
    assert code.startswith("erDiagram") and "number ORDER_ID PK" in code and "number CHANNEL_KEY FK" in code and "NOTE" not in code
    assert 'SALES_CHANNEL_DIM ||--o{ SALES_ORDER : "channel_key"' in code and res["related_not_listed"] == ["EDW_DW.SALES_CHANNEL_DIM"]
    assert "NOTE" in catalog.erd(t, ["EDW_DW.SALES_ORDER", "SALES_CHANNEL_DIM"], "all")["mermaid"]
    assert "error" in catalog.erd(t, ["nope"])


def test_file_previews(cfg):
    from daa.render import preview, xlsx_native
    x = xlsx_native.render_sheets({"sheets": [{"name": "Totals", "columns": ["Region", "Accounts"], "rows": [["East", 10], ["West", 12]]}]},
                                  [filegen.validate_chart({"type": "bar", "title": "t", "labels": ["a"], "series": [{"values": [1]}]})])
    page = preview.render("xlsx", x, "t.xlsx").decode()
    assert "<title>t.xlsx</title>" in page and page.count("class='sheet") == 2 and "native Excel charts" in page and "ChartData" not in page
    assert '"columns": ["Region", "Accounts"]' in page and '["East", 10]' in page
    page = preview.render("csv", b"a;b\n1;x\n2;\"y;z\"\n", "d.csv").decode()
    assert '"rows": [[1, "x"], [2, "y;z"]]' in page
    assert "<strong>b</strong>" in preview.render("md", b"**b** <script>x</script>", "n.md").decode()
    assert "&lt;script&gt;" in preview.render("md", b"**b** <script>x</script>", "n.md").decode()
    assert 'class="k">SELECT' in preview.render("sql", b"select 1", "q.sql").decode()
    assert '&quot;a&quot;: 1' in preview.render("json", b'{"a":1}', "j.json").decode()
    assert "3 lines" in preview.render("txt", b"a\nb\nc", "t.txt").decode()


# ---- 1.31.33: report tools called at the same moment (Kiro), a one-item measure list, and charts with nothing to draw ----

def test_report_changes_made_at_the_same_moment_all_land(cfg, monkeypatch):
    import threading
    seed(cfg, monkeypatch)
    report.plan(1, 5, "UAT", "EDW", "Parallel", '["Summary"]', "", "")
    errors = []

    def add(i):
        try:
            with report.locked(1, 5):                                  # what the report tools do (mcp_server._rep)
                report.add_block(1, 5, 1, "summary", {"type": "code", "code": f"SELECT {i} FROM dual"})
        except Exception as exc:                                       # noqa: BLE001
            errors.append(repr(exc))
    ts = [threading.Thread(target=add, args=(i,)) for i in range(12)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errors
    blocks = report.load(1, 5, 1)["sections"][0]["blocks"]
    assert len(blocks) == 12 and len({b["code"] for b in blocks}) == 12            # none lost, none failed on a shared temporary file
    assert not list(report._dir(1, 5).glob("*.tmp"))


def test_saving_a_report_twice_at_once_does_not_fail_on_the_temporary_file(cfg, monkeypatch):
    import threading
    seed(cfg, monkeypatch)
    report.plan(1, 5, "UAT", "EDW", "Tmp", '["Summary"]', "", "")
    rep, errors = report.load(1, 5, 1), []

    def save():
        try:
            for _ in range(40):
                report.save(1, 5, dict(rep))
        except Exception as exc:                                       # noqa: BLE001
            errors.append(repr(exc))
    ts = [threading.Thread(target=save) for _ in range(6)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errors and report.load(1, 5, 1)["title"] == "Tmp"


@pytest.mark.parametrize("y", ["revenue", ["revenue"], '["revenue"]'])
def test_one_measure_is_accepted_as_text_a_list_or_a_list_written_as_text(cfg, monkeypatch, y):
    seed(cfg, monkeypatch)
    spec = datasets.chart_data(1, 5, {"type": "pie", "dataset": "by_channel", "x": "CHANNEL", "y": y})
    assert spec["labels"] == ["STORE", "WEB"] and spec["series"][0]["values"] == [175.25, 220.5]


def test_an_empty_dataset_or_an_empty_chart_is_refused_with_the_reason_and_never_drawn_blank(cfg, monkeypatch):
    seed(cfg, monkeypatch)
    datasets.analyze(1, 5, "none", 'SELECT "CHANNEL", SUM("REVENUE") AS revenue FROM orders WHERE "CHANNEL" = \'X\' GROUP BY 1', "nothing")
    with pytest.raises(datasets.DatasetError, match="0 rows"):
        datasets.chart_data(1, 5, {"type": "bar", "dataset": "none", "x": "CHANNEL", "y": "revenue"})
    report.plan(1, 5, "UAT", "EDW", "Empty", '["Summary"]', "", "")
    with pytest.raises(report.ReportError, match="no values to draw"):
        report.add_block(1, 5, 1, "summary", {"type": "chart", "spec": {"type": "bar", "labels": ["A", "B"], "series": [{"name": "n", "values": [None, None]}]}})
    assert filegen.chart_has_data(filegen.validate_chart({"type": "bar", "labels": ["A"], "series": [{"name": "n", "values": [0]}]}))      # zero is a value
    blank = filegen.validate_chart({"type": "pie", "labels": ["A"], "series": [{"name": "n", "values": [None]}]})
    out = html_report._Ctx().chart(blank, "Figure 1")                  # a chart stored before this check: a sentence, not a white box
    assert "no data to draw" in out and 'class="chart"' not in out


def test_report_changes_still_do_not_overwrite_each_other_where_the_file_system_has_no_flock(cfg, monkeypatch):
    import builtins
    import threading
    real_import = builtins.__import__
    monkeypatch.setattr(builtins, "__import__", lambda name, *a, **k: (_ for _ in ()).throw(ImportError("no fcntl")) if name == "fcntl" else real_import(name, *a, **k))
    seed(cfg, monkeypatch)
    report.plan(1, 5, "UAT", "EDW", "No flock", '["Summary"]', "", "")
    errors = []

    def add(i):
        try:
            with report.locked(1, 5):
                report.add_block(1, 5, 1, "summary", {"type": "code", "code": f"SELECT {i} FROM dual"})
        except Exception as exc:                                       # noqa: BLE001
            errors.append(repr(exc))
    ts = [threading.Thread(target=add, args=(i,)) for i in range(10)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errors and len(report.load(1, 5, 1)["sections"][0]["blocks"]) == 10
    assert not (report._dir(1, 5) / ".lock.busy").exists()            # the fallback lock file is gone afterwards
