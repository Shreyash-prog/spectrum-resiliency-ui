"""v5.4: robust front-end generation -- chart spec aliases/controls, document themes, images in documents,
DOCX output, HTML visuals, restyle intake, new MCP tools. No Oracle: DB calls stubbed."""
import io
import itertools
import json

import pytest

from daa import filegen, images, intake, report
from daa.render import common, docx_out, html_report, preview, theme, typst_pdf
from conftest import make_config


def _png(w=600, h=200, color=(0, 118, 188, 255), transparent=True):
    from PIL import Image, ImageDraw
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0) if transparent else (255, 255, 255, 255))
    d = ImageDraw.Draw(im)
    d.ellipse((10, 10, h - 10, h - 10), fill=color)
    d.rectangle((h + 20, h // 3, w - 20, 2 * h // 3), fill=color)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    c = make_config(tmp_path, report_table_max_rows=50)
    fids = itertools.count(1)
    stored = {}

    def fake_store(user_id, conversation_id, env, dbn, kind, file_name, data):
        fid = next(fids)
        p = tmp_path / f"out_{fid}_{filegen._safe_name(file_name, kind)}"
        p.write_bytes(data)
        stored[fid] = {"file_id": fid, "user_id": user_id, "conversation_id": conversation_id, "file_name": p.name, "kind": kind,
                       "size_bytes": len(data), "storage_path": str(p), "message_id": None}
        return {"file_id": fid, "file_name": p.name, "kind": kind, "size_bytes": len(data), "download_url": f"/api/files/{fid}"}
    monkeypatch.setattr(filegen, "store_file", fake_store)
    monkeypatch.setattr(filegen, "get_file", lambda fid, uid: stored.get(fid))
    # an "uploaded" image: doc:7
    from daa import documents
    logo = _png()
    monkeypatch.setattr(documents, "image_bytes", lambda doc_id, uid: (logo, "png", None) if doc_id == 7 else (None, None, "no such image"))
    rids = itertools.count(1)
    monkeypatch.setattr(report, "_new_id", lambda *a, **k: next(rids))
    monkeypatch.setattr(report, "_db_update", lambda *a, **k: None)
    c.stored = stored
    c.logo = logo
    return c


# ---------------------------------------------------------------- chart specs

def test_series_aliases_and_controls():
    sp = filegen.validate_chart({"type": "line", "title": "T", "labels": ["a", "b"], "series": [{"label": "rows", "data": [1, 2]}],
                                 "legend": {"bold": True, "position": "right"}, "x_axis": {"rotate": 45}, "options": {"legend": {"textStyle": {"fontWeight": "bold"}}}})
    assert sp["series"][0]["name"] == "rows" and sp["series"][0]["values"] == [1, 2]
    assert sp["legend"]["bold"] is True and sp["x_axis"]["rotate"] == 45 and sp["options"]["legend"]["textStyle"]["fontWeight"] == "bold"
    # series given as a dict of lists and a bare list of numbers
    sp2 = filegen.validate_chart({"type": "bar", "labels": ["a", "b"], "series": {"Video": [1, 2], "Data": [3, 4]}})
    assert [s["name"] for s in sp2["series"]] == ["Video", "Data"]
    sp3 = filegen.validate_chart({"type": "bar", "labels": ["a", "b"], "series": [{"name": "x", "y": [5, 6]}]})
    assert sp3["series"][0]["values"] == [5, 6]


def test_chart_image_overlay_resolution(cfg):
    sp = filegen.validate_chart({"type": "bar", "title": "T", "labels": ["a"], "series": [{"name": "v", "values": [1]}], "image": {"source": "doc:7", "position": "top-left"}})
    assert sp["image"]["source"] == "doc:7" and "data_url" not in sp["image"]
    filegen.resolve_chart_images(1, 5, [sp])
    assert sp["image"]["data_url"].startswith("data:image/png;base64,")
    png = filegen.chart_png(sp)          # matplotlib path draws the overlay without error
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------- theme

def test_theme_normalize_and_merge():
    th = theme.normalize({"orientation": "landscape", "paper": "Letter", "brand": "#1B7F4F", "font": {"family": "Calibri", "size": 11}, "logo": "doc:7", "cover": False})
    assert th["page"] == {"size": "letter", "orientation": "landscape", "margins_mm": 18}
    assert th["colors"]["accent"] == "#1B7F4F" and th["colors"]["heading"] != "#1B7F4F" and th["colors"]["table_header_bg"].startswith("#")
    assert th["font"]["family"] == "Calibri" and th["font"]["size_pt"] == 11 and th["logo"]["source"] == "doc:7" and th["cover"] is False
    th2 = theme.normalize(theme.merge(th, {"orientation": "portrait", "logo": {"position": "header"}}))
    assert th2["page"]["orientation"] == "portrait" and th2["colors"]["accent"] == "#1B7F4F" and th2["logo"]["position"] == "header" and th2["logo"]["source"] == "doc:7"
    assert theme.normalize("minimal")["cover"] is False
    assert theme.color("spectrum blue", "#000000") == "#0076BC" and theme.color("zzz", "#000000") == "#000000"
    f = theme.flat(th)
    assert f["landscape"] is True and f["page_size"] == "letter"


def test_html_theme_css():
    css = html_report.theme_css(theme.normalize({"accent": "#1B7F4F", "font": {"family": "Georgia"}, "toc": False}))
    assert "--blue:#1B7F4F" in css and "Georgia" in css and "nav.toc{display:none}" in css
    assert html_report.theme_css(None) == ""


# ---------------------------------------------------------------- images

def test_image_info_and_transform(cfg):
    info = images.info(cfg.logo, "png")
    assert info["width"] == 600 and info["has_alpha"] and info["monochrome"] and "logo" in info["kind"]
    out, ext, notes = images.transform(cfg.logo, [{"op": "trim"}, {"op": "recolor", "to": "#D94444"}, {"op": "resize", "width": 300}], "png")
    after = images.info(out, ext)
    assert ext == "png" and after["width"] == 300 and after["main_color"].upper() in ("#D04040", "#D94444")
    assert notes
    data, ext2 = images.load_source(1, 5, "doc:7")
    assert ext2 == "png" and data == cfg.logo
    with pytest.raises(ValueError):
        images.load_source(1, 5, "doc:99")


def test_markdown_image_placeholders_parse():
    nodes = common.parse_markdown("# H\n\n[[image:doc:7 | width=40% | align=left | Our logo]]\n\n[[image:12]]\n")
    refs = [n for n in nodes if n["type"] == "imageref"]
    assert refs[0] == {"type": "imageref", "source": "doc:7", "width": "40%", "align": "left", "caption": "Our logo"}
    assert refs[1]["source"] == "file:12" and refs[1]["width"] == ""
    assert common.normalise_width("80mm") == "44%" and common.normalise_width("0.5") == "50%" and common.normalise_width("junk") == ""


MD = """# Summary
Text with **bold**.

[[image:doc:7 | width=30% | align=left | Logo]]

| A | B | C | D | E | F | G | H | I | J |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |

[[chart:1]]

1. one
2. two
"""


def test_pdf_docx_html_with_theme_and_images(cfg):
    spec = filegen.validate_chart({"type": "line", "title": "Daily", "labels": ["a", "b"], "series": [{"name": "v", "values": [1, 2]}]})
    th = theme.normalize({"accent": "#1B7F4F", "logo": {"source": "doc:7", "position": "both"}, "number_headings": True})
    pdf = filegen.render("pdf", MD, "Themed", [spec], "UAT", "EDW", 1, 5, th)
    assert pdf[:5] == b"%PDF-"
    docx_bytes = filegen.render("docx", MD, "Themed", [spec], "UAT", "EDW", 1, 5, th)
    import docx
    d = docx.Document(io.BytesIO(docx_bytes))
    texts = [p.text for p in d.paragraphs]
    assert any("1  Summary" in t for t in texts), texts[:12]           # numbered heading
    assert len(d.inline_shapes) >= 3                                   # logo (cover) + placed image + chart (+ header logo)
    assert len(d.tables) == 1 and len(d.sections) >= 3                 # the 10-column table got a landscape section
    html = filegen.render("html", MD, "Themed", [spec], "UAT", "EDW", 1, 5, th).decode()
    assert "--blue:#1B7F4F" in html and 'class="logo"' in html and "data:image/png;base64" in html and "Logo</figcaption>" in html
    # authored HTML keeps its own markup, inlines d3 and resolves image placeholders
    authored = "<html><head></head><body><h1>Custom</h1><div id='v'></div>[[image:doc:7|width=20%]]<script>d3.select('#v').text('ok')</script></body></html>"
    out = filegen.render("html", authored, "Custom", None, "UAT", "EDW", 1, 5, None, "d3").decode()
    assert "d3.select" in out and "<img" in out and "data:image/png" in out and "Custom</h1>" in out and "d3.min.js" not in out
    assert out.count("<script>") >= 2                                  # d3 inlined before the authored script


def test_create_file_docx_and_preview(cfg):
    info = filegen.create_file(1, 5, "UAT", "EDW", "word", "findings", "# Findings\n\n- a\n- b\n\n| X | Y |\n|---|---|\n| 1 | 2 |\n", "Findings")
    assert info["kind"] == "docx" and info["file_name"].endswith(".docx")
    data = open(cfg.stored[info["file_id"]]["storage_path"], "rb").read()
    page = preview.render("docx", data, info["file_name"]).decode()
    import re as _re
    assert _re.search(r"<h2>(?:\d+\s+)?Findings</h2>", page)                  # Word headings are numbered by default now ("1  Findings")
    assert "<ul><li>a</li><li>b</li></ul>" in page and "<table" in page
    assert "docx" in filegen.PREVIEW_KINDS and "docx" in filegen.RENDERED_PREVIEW_KINDS


# ---------------------------------------------------------------- report model

def test_report_theme_and_image_blocks(cfg, monkeypatch):
    o = report.plan(1, 5, "UAT", "EDW", "Themed report", '["Summary"]', theme={"accent": "#1B7F4F"})
    assert o["theme"]["colors"]["accent"] == "#1B7F4F"
    r = report.set_theme(1, 5, 1, '{"orientation": "landscape", "logo": {"source": "doc:7"}}', title="Renamed")
    assert r["title"] == "Renamed" and r["theme"]["page"]["orientation"] == "landscape" and r["theme"]["colors"]["accent"] == "#1B7F4F"
    with pytest.raises(report.ReportError):
        report.set_theme(1, 5, 1, '{"logo": "doc:99"}')
    blk = report.add_block(1, 5, 1, "s1", {"type": "image", "source": "doc:7", "caption": "Logo", "width": "50%", "align": "right"})
    rep = report.load(1, 5, 1)
    b = rep["sections"][0]["blocks"][0]
    assert b["doc_id"] == 7 and b["width"] == "50%" and b["align"] == "right" and b["format"] == "png"
    with pytest.raises(report.ReportError):
        report.add_block(1, 5, 1, "s1", {"type": "image", "source": "file:999"})
    report.add_block(1, 5, 1, "s1", {"type": "markdown", "text": "Hello **there**"})
    report.add_block(1, 5, 1, "s1", {"type": "chart", "spec": {"type": "bar", "title": "C", "labels": ["x"], "series": [{"name": "v", "values": [1]}]}, "caption": "cap"})
    chart_id = report.load(1, 5, 1)["sections"][0]["blocks"][2]["id"]
    rs = report.retitle_block(1, 5, 1, chart_id, "new cap", {"legend": {"bold": True}, "palette": "green"})
    assert rs["block_type"] == "chart"
    b2 = report.load(1, 5, 1)["sections"][0]["blocks"][2]
    assert b2["caption"] == "new cap" and b2["spec"]["legend"]["bold"] is True and b2["spec"].get("colors")
    rep = report.load(1, 5, 1)
    # every renderer handles the themed report with an image block
    assert typst_pdf.render_report_pdf(1, 5, rep, [])[:5] == b"%PDF-"
    assert html_report.render_report_html(1, 5, rep, []).startswith(b"<!doctype html>")
    dx = docx_out.render_report_docx(1, 5, rep, [{"query_id": 1, "purpose": "p", "sql": "SELECT 1 FROM dual", "env": "UAT", "db": "EDW", "row_count": 1}])
    import docx
    d = docx.Document(io.BytesIO(dx))
    assert d.sections[0].orientation == 1 and len(d.inline_shapes) >= 2
    from daa.render import build
    assert build._formats("word, PDF, html") == ["docx", "pdf", "html"]


# ---------------------------------------------------------------- intake

def test_restyle_detection():
    assert intake._restyle_request("make the legend bold on that chart", True)["kind"] == "chart"
    assert intake._restyle_request("redo the pdf in landscape with the logo top-left", True)["specific"] is True
    assert intake._restyle_request("it looks plain, make it more professional", True)["specific"] is False
    assert intake._restyle_request("make the legend bold on that chart", False) is None          # nothing earlier to restyle
    assert intake._restyle_request("show me a bar chart of orders by region", True) is None
    assert intake._restyle_request("how many rows were loaded yesterday", True) is None
    from daa import playbooks
    assert playbooks.select(["restyle", "visualize"], False)[0] == "restyle"
    from daa import orchestrator
    p = orchestrator.plan({"task_types": ["restyle"]}, make_config.__globals__["Settings"]())
    assert p["profile"] == "restyle" and p["phases"]["deliver"] >= 20


# ---------------------------------------------------------------- MCP tools

def test_mcp_tools_v54(cfg, monkeypatch, tmp_path):
    from daa import mcp_server, documents
    monkeypatch.setenv("DAA_TARGET_ENV", "UAT"); monkeypatch.setenv("DAA_TARGET_DB", "EDW")
    monkeypatch.setenv("DAA_USER_ID", "1"); monkeypatch.setenv("DAA_CONVERSATION_ID", "5")
    monkeypatch.setattr(documents, "list_for_conversation", lambda c, u=None: [{"doc_id": 7, "file_name": "logo.png", "extract_status": "IMAGE", "size_bytes": 10}])
    server = mcp_server.build_server(cfg.target("UAT", "EDW"))
    tools_ = {t.name: t for t in server._tool_manager.list_tools()}
    for name in ("list_charts", "list_files", "image_info", "image_transform", "render_html_visual", "set_report_theme", "add_image", "restyle_block"):
        assert name in tools_, name
    call = lambda n, **kw: json.loads(tools_[n].fn(**kw))
    info = call("image_info", source="doc:7")
    assert info["monochrome"] and "usage" in info
    tr = call("image_transform", source="doc:7", ops='[{"op": "recolor", "to": "red"}, {"op": "trim"}]', file_name="logo_red")
    assert tr["ok"] and tr["source"].startswith("file:") and tr["result"]["monochrome"]
    vis = call("render_html_visual", html="<div id='x'></div><script>document.getElementById('x').textContent = typeof echarts;</script>", title="Custom", height=300, libs="echarts")
    assert vis["ok"] and vis["visual"]["height"] == 300 and vis["file"]["kind"] == "html"
    html = open(cfg.stored[vis["file"]["file_id"]]["storage_path"], encoding="utf-8").read()
    assert "echarts" in html[:200000] and "daaChartOption" in html
    assert "error" in call("image_transform", source="doc:7", ops="not json")
    cf = call("create_file", kind="docx", file_name="doc", content="# A\n\n[[image:%s | width=30%%]]\n" % tr["source"], title="A", theme='{"accent": "red"}')
    assert cf["ok"] and cf["file"]["kind"] == "docx"
    rc = call("render_chart", spec=json.dumps({"type": "bar", "title": "T", "labels": ["a"], "series": [{"name": "v", "data": [1]}], "image": {"source": tr["source"]}}))
    assert rc["ok"] and rc["chart"]["image"]["data_url"].startswith("data:image/png")
    # list_charts / list_files read the conversation tables; stub the DB
    from daa import db as _db

    class _Conn:
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(_db, "app_conn", lambda: _Conn())
    monkeypatch.setattr(_db, "fetch_all", lambda conn, sql, params=None: (
        [{"message_id": 9, "content": json.dumps([{"type": "text", "text": "hi"}, {"type": "chart", "chart": rc["chart"]}, {"type": "visual", "visual": vis["visual"]}])}]
        if "daa_messages" in sql else [{"file_id": f["file_id"], "file_name": f["file_name"], "kind": f["kind"], "size_bytes": 1, "created_at": "2026-01-01", "report_id": None} for f in cfg.stored.values()]))
    lc = call("list_charts")
    assert lc["count"] == 2 and lc["charts"][0]["ref"] == "m9#1" and "data_url" not in lc["charts"][0]["spec"].get("image", {})
    lf = call("list_files", kind="image")
    assert lf["uploaded_images"][0]["source"] == "doc:7" and all(f["kind"] in ("png", "jpeg", "svg") for f in lf["files"])
