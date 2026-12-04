"""v5.8 Document Studio + Visual Studio: brand assets in every renderer (watermark, cover / header / footer / heading
images, palette from images), document planner / ops / handoff / frontend QA, visual planner (routes) / handoff shapes
/ scripted templates / custom contract, MCP tools, runner events, playbooks. No Oracle: datasets from rows, documents
and files stubbed."""
import datetime as dt
import io
import itertools
import json
import random
import zipfile

import pytest
from PIL import Image, ImageDraw

from daa import datasets, filegen, images, playbooks, report
from daa.docs import frontend as dfront, handoff as dhand, planner as dplan, spec as dspec
from daa.render import docx_out, html_report, theme as T, typst_pdf
from daa.visuals import frontend as vfront, handoff as vhand, planner as vplan, spec as vspec
from conftest import make_config


def _png(w=300, h=90):
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, w, h], fill=(0, 118, 188, 255))
    d.ellipse([10, 10, 80, 80], fill=(230, 161, 0, 255))
    b = io.BytesIO(); im.save(b, "PNG")
    return b.getvalue()


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    c = make_config(tmp_path, report_table_max_rows=50)
    random.seed(3)
    rows = []
    d0 = dt.date(2026, 1, 1)
    for i in range(90):
        d = d0 + dt.timedelta(days=i)
        for region in ("NORTH", "SOUTH", "EAST", "WEST"):
            v = {"NORTH": 100, "SOUTH": 80, "EAST": 60, "WEST": 40}[region] * random.uniform(0.8, 1.2)
            rows.append([d.isoformat(), region, round(v), round(v * 50, 2), round(v * 0.9)])
    datasets.from_rows(1, 5, "activations", ["ACT_DT", "REGION", "ACTIVATIONS", "REVENUE", "TARGET"], rows, "daily activations")
    datasets.from_rows(1, 5, "bridge", ["STEP", "DELTA"], [["Q1 revenue", 1200], ["New customers", 300], ["Churn", -180], ["Price", 90]], "revenue bridge")
    datasets.from_rows(1, 5, "flows", ["SRC", "TGT", "N"], [["A", "B", 10], ["B", "C", 4], ["A", "C", 7], ["C", "A", 2]], "flows")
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
        stored[fid] = {"file_id": fid, "user_id": user_id, "conversation_id": conversation_id, "file_name": p.name, "kind": kind, "size_bytes": len(data), "storage_path": str(p), "message_id": None}
        return {"file_id": fid, "file_name": p.name, "kind": kind, "size_bytes": len(data), "download_url": f"/api/files/{fid}"}
    monkeypatch.setattr(filegen, "store_file", fake_store)
    monkeypatch.setattr(filegen, "get_file", lambda fid, uid: stored.get(fid))
    # uploaded documents: doc:1 = a logo png, doc:2 = a markdown template
    from daa import documents
    logo = tmp_path / "logo.png"; logo.write_bytes(_png())
    tpl = tmp_path / "template.md"; tpl.write_text("# Purpose\nWhy.\n\n# Findings\nWhat we found.\n\n## Detail A\n\n## Detail B\n\n# Recommendation\nDo this.\n", encoding="utf-8")
    (tmp_path / "template.md.txt").write_text(tpl.read_text(encoding="utf-8"), encoding="utf-8")
    docs = {1: {"doc_id": 1, "user_id": 1, "conversation_id": 5, "file_name": "logo.png", "mime_type": "image/png", "size_bytes": 1, "storage_path": str(logo), "text_chars": 0, "extract_status": "NONE"},
            2: {"doc_id": 2, "user_id": 1, "conversation_id": 5, "file_name": "template.md", "mime_type": "text/markdown", "size_bytes": 1, "storage_path": str(tpl), "text_chars": 10, "extract_status": "READY"}}
    monkeypatch.setattr(documents, "get_doc", lambda doc_id, user_id: docs.get(int(doc_id)))
    monkeypatch.setattr(documents, "list_for_conversation", lambda conversation_id, user_id=None: [dict(d) for d in docs.values()])
    from daa import queries
    monkeypatch.setattr(queries, "load_result", lambda u, c, q: {"query_id": q, "sql": f"SELECT {q} FROM dual", "purpose": "p", "env": "UAT", "db": "EDW", "row_count": 4, "elapsed_ms": 1, "status": "OK"})
    c.stored = stored
    return c


# ---------------------------------------------------------------- theme + renderers

def test_theme_assets_normalize_and_resolve(cfg):
    th = T.normalize({"palette_from": "doc:1", "watermark": "DRAFT", "header_image": {"source": "1", "position": "left"}, "footer_image": "doc:1",
                      "heading_image": {"source": "doc:1", "height_mm": 7}, "cover_image": {"source": "doc:1", "full": True}, "callout_color": "green"})
    assert th["palette_from"] == ["doc:1"] and th["watermark"]["text"] == "DRAFT" and th["watermark"]["source"] is None
    assert th["header_image"] == {"source": "file:1", "position": "left", "height_mm": 8.0} and th["footer_image"]["position"] == "left"
    assert th["cover_image"]["position"] == "full" and th["heading_image"]["height_mm"] == 7.0 and th["callout_color"] == "#1B7F4F" and not th["accent_explicit"]
    th2 = T.normalize({"watermark": {"source": "doc:1", "opacity": 0.2, "angle": 0, "width_mm": 80}, "palette_from": ["doc:1"], "header_image": "doc:1"})
    res = T.resolve_assets(1, 5, th2)
    assert res["assets"]["watermark"][1] == "png" and res["assets"]["header_image"][1] == "png" and res["palette"] and res["issues"] == []
    assert res["theme"]["colors"]["accent"] == res["palette"]["accent"] and res["theme"]["chart_colors"]
    # a text watermark becomes a png too; a missing image is an issue, not an exception
    res2 = T.resolve_assets(1, 5, th)
    assert res2["assets"]["watermark"][1] == "png"
    res3 = T.resolve_assets(1, 5, T.normalize({"watermark": "doc:9"}))
    assert res3["issues"] and "watermark" not in res3["assets"]
    # capability matrix per format
    assert any("watermark" in w for w in T.capabilities("md", th)) and T.capabilities("pdf", th) == [] and any("not shown" in w for w in T.capabilities("xlsx", th))
    # flat passes the new keys; merge keeps nested theme keys
    f = T.flat(th)
    assert f["watermark"]["text"] == "DRAFT" and f["heading_image"]["height_mm"] == 7.0
    merged = T.normalize(T.merge(th, {"watermark": {"text": "FINAL"}, "orientation": "landscape"}))
    assert merged["watermark"]["text"] == "FINAL" and merged["page"]["orientation"] == "landscape" and merged["header_image"]["position"] == "left"


def test_images_watermark_helpers():
    png = images.text_watermark_png("CONFIDENTIAL", "#0076BC", 0.1, -30)
    im = Image.open(io.BytesIO(png)); assert im.mode == "RGBA" and im.width > 200 and im.getchannel("A").getextrema()[1] <= 40
    faded, ext = images.with_opacity(_png(), "png", 0.5)
    assert ext == "png" and Image.open(io.BytesIO(faded)).getchannel("A").getextrema()[1] <= 128
    small, ext2 = images.bounded(_png(2000, 600), "png", 900)
    assert Image.open(io.BytesIO(small)).width == 900 and ext2 == "png"


def test_renderers_place_brand_assets(cfg):
    th = T.normalize({"watermark": {"text": "DRAFT"}, "header_image": {"source": "doc:1", "position": "left"}, "footer_image": {"source": "doc:1", "position": "right"},
                      "heading_image": "doc:1", "cover_image": {"source": "doc:1", "position": "center", "width_mm": 60}, "cover": True})
    res = T.resolve_assets(1, 5, th)
    assets, flat = res["assets"], res["theme"]
    md = "# Summary\n\nHello **world**.\n\n## Detail\n\n- a\n- b\n"
    pdf = typst_pdf.render_markdown_pdf(md, "Asset test", [], "UAT", "EDW", theme=flat, assets=assets)
    assert pdf[:4] == b"%PDF"
    from pypdf import PdfReader
    rd = PdfReader(io.BytesIO(pdf))
    assert len(rd.pages) >= 2 and sum(len(p.images) for p in rd.pages) >= 4          # cover picture, watermark, header/footer/heading marks
    full = T.normalize({"watermark": {"source": "doc:1"}, "cover_image": {"source": "doc:1", "position": "full"}})
    r2 = T.resolve_assets(1, 5, full)
    assert typst_pdf.render_markdown_pdf(md, "Full", [], "UAT", "EDW", theme=r2["theme"], assets=r2["assets"])[:4] == b"%PDF"
    docx = docx_out.render_markdown_docx(md, "Asset test", [], "UAT", "EDW", theme=flat, assets=assets)
    z = zipfile.ZipFile(io.BytesIO(docx))
    hdr = "".join(z.read(n).decode() for n in z.namelist() if n.startswith("word/header"))
    ftr = "".join(z.read(n).decode() for n in z.namelist() if n.startswith("word/footer"))
    assert "wp:anchor" in hdr and 'behindDoc="1"' in hdr and "<pic:pic" in hdr and "<pic:pic" in ftr
    body = z.read("word/document.xml").decode()
    assert body.count("<pic:pic") >= 2                                                 # cover picture + heading mark
    html = html_report.render_markdown_html(md, "Asset test", [], "UAT", "EDW", theme=flat, assets=assets).decode()
    assert 'class="watermark"' in html and 'hdr-img pos-left' in html and "ftr-img" in html and "h2::before" in html and "cover-img" in html
    assert "&#39;" not in html.split("<style>")[2].split("</style>")[0]                  # theme CSS is emitted unescaped
    # create_file path resolves the assets itself (user context) and xlsx takes the palette colours
    out = filegen.render("docx", md, "Via filegen", None, "UAT", "EDW", 1, 5, {"watermark": "DRAFT", "header_image": "doc:1"})
    assert "wp:anchor" in "".join(zipfile.ZipFile(io.BytesIO(out)).read(n).decode() for n in zipfile.ZipFile(io.BytesIO(out)).namelist() if n.startswith("word/header"))
    x = filegen.render("xlsx", {"columns": ["A", "B"], "rows": [[1, 2]]}, "X", None, "UAT", "EDW", 1, 5, {"palette_from": "doc:1"})
    assert x[:2] == b"PK"


# ---------------------------------------------------------------- document planner

def test_document_vision_questions_and_plan(cfg):
    v = dplan.analyze("write a runbook for the nightly activations load for the ops team as markdown", 1, 5)
    assert v["kind"] == "runbook" and v["kind_explicit"] and v["formats"] == ["md"] and v["audience"] == "ops team" and v["tone"] == "operational"
    qs = dplan.questions(v)
    ids = [q["id"] for q in qs["questions"]]
    assert "kind" not in ids and "formats" not in ids and "structure" in ids and "depth" in ids and "look" in ids
    assert all(any(o.get("recommended") for o in q["options"]) for q in qs["questions"])
    # a sample structure from an attached markdown template, detected from the wording
    v2 = dplan.analyze("prepare a detailed report on activations following the structure of the attached template, use the colours of the logo as the brand and put the logo in the header", 1, 5)
    assert v2["structure"]["source"] == "doc:2" and [s["title"] for s in v2["structure"]["sections"]] == ["Purpose", "Findings", "Recommendation"]
    assert "Sub-headings: Detail A; Detail B" in v2["structure"]["sections"][1]["brief"] and v2["depth"] == "long" and v2["look"] == "brand"
    assert v2["brand"]["palette_from"] == ["doc:1"] and v2["brand"]["header_image"]["source"] == "doc:1"
    q2 = dplan.questions(v2)
    assert "depth" not in [q["id"] for q in q2["questions"]] and "look" not in [q["id"] for q in q2["questions"]]
    plan = dplan.plan_from(v2, {"structure": ["Follow the attached template.md (3 sections, same order and headings)"], "formats": ["PDF (fixed layout, cover, page numbers)", "Word (editable; same layout)"]}, "Activations report")
    assert plan["title"] == "Activations report" and plan["formats"] == ["pdf", "docx"] and [s["title"] for s in plan["sections"]][:3] == ["Purpose", "Findings", "Recommendation"]
    assert plan["theme"]["palette_from"] == ["doc:1"] and plan["theme"]["header_image"]["source"] == "doc:1" and plan["structure"]["source"] == "doc:2"
    # explicit sections in the request; a short brief; the kind answer changes the outline
    v3 = dplan.analyze("a one-pager brief for the CFO with sections for Summary, Key numbers and Risks", 1, 5)
    assert v3["kind"] == "brief" and v3["depth"] == "short" and v3["structure"]["source"] == "request" and [s["title"] for s in v3["structure"]["sections"]] == ["Summary", "Key numbers", "Risks"]
    v4 = dplan.analyze("something for the team about the activations numbers", 1, 5)
    assert not v4["kind_explicit"] and "kind" in [q["id"] for q in dplan.questions(v4)["questions"]]
    p4 = dplan.plan_from(v4, {"kind": ["Memo / note: short, to a named audience, with a clear ask"]})
    assert p4["kind"] == "memo" and p4["sections"][0]["title"] == "Purpose" and p4["formats"] == ["docx"]
    st = dplan.structure_from(1, 5, 2)
    assert st["sections"][1]["subsections"] == ["Detail A", "Detail B"] and not st["numbered"]
    assert "error" in dplan.structure_from(1, 5, 9)
    assert dplan.document_signal("draft a post-mortem for the outage")["kind"] == "postmortem" and not dplan.document_signal("how many rows")["explicit"]


# ---------------------------------------------------------------- document ops, handoff, build

def _plan_doc(title="Activations report", theme=None):
    o = report.plan(1, 5, "UAT", "EDW", title, ["Summary", "Findings", "Method"], audience="ops", theme=theme)
    rep = report.load(1, 5, o["report_id"])
    rep["kind"] = "report"; rep["formats"] = ["pdf", "md"]; rep["structure"] = {"source": "request", "sections": ["Summary", "Findings", "Method"]}
    for s in rep["sections"]:
        s["brief"] = f"what {s['title']} must say"
    report.save(1, 5, rep, "planned")
    return rep["report_id"]


def test_document_ops_versions_and_handoff(cfg):
    rid = _plan_doc()
    rep, notes = dspec.apply_ops(1, 5, rid, [
        {"op": "write_section", "section": "Summary", "markdown": "Activations grew **12%** in the window; NORTH leads."},
        {"op": "add_block", "section": "Findings", "block": {"type": "table", "dataset": "activations", "caption": "Daily activations", "columns": ["ACT_DT", "REGION", "ACTIVATIONS"]}},
        {"op": "add_block", "section": "Findings", "block": {"type": "chart", "spec": {"type": "line", "title": "Activations by day", "dataset": "activations", "x": "ACT_DT", "y": ["ACTIVATIONS"]}, "caption": "Trend"}},
        {"op": "rename_section", "section": "Method", "title": "Method and caveats"},
        {"op": "add_section", "title": "Recommendation", "brief": "what to do", "after": "Findings"},
        {"op": "move_section", "section": "Summary", "to": "end"},
        {"op": "brand", "sources": "doc:1", "use": "palette,header,watermark", "header_position": "left"},
        {"op": "set_outputs", "formats": "pdf, docx, markdown"},
    ])
    assert len(notes) == 8 and rep["version"] == 3 and [s["title"] for s in rep["sections"]] == ["Findings", "Recommendation", "Method and caveats", "Summary"]
    assert rep["theme"]["palette_from"] == ["doc:1"] and rep["theme"]["header_image"]["position"] == "left" and rep["theme"]["watermark"]["source"] == "doc:1" and rep["formats"] == ["pdf", "docx", "md"]
    man = dhand.prepare(1, 5, rep, rep["formats"])
    assert man["ok"] and man["stats"]["tables"] == 1 and man["stats"]["charts"] == 1
    texts = [i["text"] for i in man["issues"]]
    assert any("empty" in t for t in texts) and any("not in the template's order" in t for t in texts) and any("watermark is not shown" in t for t in texts) and man["palette"]
    # errors: a dataset that is gone, a block id that does not exist, an unknown op
    rep2, _ = dspec.apply_ops(1, 5, rid, [{"op": "add_block", "section": "Findings", "block": {"type": "table", "columns": ["A"], "rows": [[1]], "caption": "inline"}}])
    datasets.delete(1, 5, "bridge")
    with pytest.raises(report.ReportError):
        dspec.apply_ops(1, 5, rid, [{"op": "update_block", "id": "nope", "caption": "x"}])
    with pytest.raises(report.ReportError):
        dspec.apply_ops(1, 5, rid, [{"op": "teleport"}])
    # apply_structure keeps content by title match, parks the rest, records the template
    rep3, notes3 = dspec.apply_ops(1, 5, rid, [{"op": "apply_structure", "sections": [{"title": "Purpose", "brief": "why"}, "Findings", "Recommendation"], "source": "doc:2"}])
    assert [s["title"] for s in rep3["sections"]] == ["Purpose", "Findings", "Recommendation"] and "parked" in notes3[0] and rep3["structure"]["source"] == "doc:2"
    assert any(b["type"] == "markdown" for s in rep3["sections"] for b in s["blocks"])      # the Summary text survived
    # revert
    rep4, _ = dspec.apply_ops(1, 5, rid, [{"op": "revert", "version": 3}])
    assert [s["title"] for s in rep4["sections"]] == ["Findings", "Recommendation", "Method and caveats", "Summary"] and rep4["version"] == 6
    old = report.load(1, 5, rid, 1)
    assert old["version"] == 1 and [s["title"] for s in old["sections"]] == ["Summary", "Findings", "Method"]
    o = dspec.outline(rep4)
    assert o["brand"]["palette_from"] == ["doc:1"] and o["history"] and o["sections"][0]["brief"]


def test_document_build_qa(cfg):
    rid = _plan_doc(theme={"watermark": "DRAFT", "header_image": {"source": "doc:1", "position": "right"}, "footer_image": "doc:1", "palette_from": "doc:1"})
    dspec.apply_ops(1, 5, rid, [
        {"op": "write_section", "section": "Summary", "markdown": "Activations grew in the window. " * 12},
        {"op": "write_section", "section": "Findings", "markdown": "NORTH leads every week; WEST trails. " * 10},
        {"op": "add_block", "section": "Findings", "block": {"type": "table", "dataset": "activations", "caption": "Daily activations"}},
        {"op": "add_block", "section": "Findings", "block": {"type": "kpis", "items": [{"label": "Activations", "value": "12,480", "delta": "+4%", "tone": "good"}]}},
        {"op": "write_section", "section": "Method", "markdown": "Daily grain, all regions, source EDW."},
    ])
    res = dfront.build(1, 5, "UAT", "EDW", rid, "pdf,docx,html,md,xlsx")
    assert res["ok"] and [f["kind"] for f in res["files"]] == ["pdf", "docx", "html", "md", "xlsx"] and res["document"]["version"] >= 2
    qa = {q["kind"]: q for q in res["qa"]}
    assert qa["pdf"]["pages"] >= 2 and not qa["pdf"]["warnings"]
    assert qa["docx"]["watermark"] and qa["docx"]["header_has_picture"] and qa["docx"]["footer_has_picture"] and qa["docx"]["tables"] >= 1 and not qa["docx"]["warnings"]
    assert qa["html"]["watermark"] and qa["html"]["header_image"] and qa["html"]["sections"] == 3 and qa["html"]["external_refs"] == 0
    assert qa["md"]["headings"] >= 3 and "Daily activations" in qa["xlsx"]["sheets"]
    assert any("md: the watermark" in n for n in res["notes"]) and res["capabilities"]["md"]["not_shown"] and res["palette"]
    rep = report.load(1, 5, rid)
    assert rep["status"] == "BUILT" and rep["builds"][-1]["qa"] and rep["handoffs"][-1]["ok"]
    # an error in the handoff blocks the build (a dataset that disappeared); an unknown image is refused at add time
    with pytest.raises(report.ReportError):
        dspec.apply_ops(1, 5, rid, [{"op": "add_block", "section": "Method", "block": {"type": "image", "source": "doc:9", "caption": "missing"}}])
    dspec.apply_ops(1, 5, rid, [{"op": "add_block", "section": "Method", "block": {"type": "table", "dataset": "bridge", "caption": "bridge"}}])
    datasets.delete(1, 5, "bridge")
    bad = dfront.build(1, 5, "UAT", "EDW", rid, "pdf")
    assert not bad["ok"] and "bridge" in bad["error"]


# ---------------------------------------------------------------- visual planner / spec / handoff / frontend

def test_visual_planner_routes(cfg):
    v = vplan.analyze("show me a waterfall of the revenue bridge", 1, 5, "bridge")
    assert v["recommendation"]["route"] == "scripted" and v["recommendation"]["template"] == "waterfall" and v["encoding"]["x"] == "STEP" and v["encoding"]["y"] == ["DELTA"] and not v["questions"]
    v2 = vplan.analyze("activations over time by region", 1, 5, "activations")
    assert v2["recommendation"]["route"] == "native" and v2["recommendation"]["type"] == "line" and v2["encoding"]["x"] == "ACT_DT" and v2["encoding"]["y"] == ["ACTIVATIONS"] and v2["encoding"]["series_by"] == "REGION"
    v3 = vplan.analyze("visualize activations", 1, 5, "activations")
    assert v3["recommendation"]["route"] == "native" and v3["encoding"]["y"] == ["ACTIVATIONS"] and "measure" not in [q["id"] for q in v3["questions"]]
    v4 = vplan.analyze("plot the dataset", 1, 5, "activations")
    assert "measure" in [q["id"] for q in v4["questions"]]
    v5 = vplan.analyze("how is revenue distributed across regions", 1, 5, "activations")
    assert v5["recommendation"]["type"] == "histogram" and "reading" in [q["id"] for q in v5["questions"]]
    p5 = vplan.plan_from(v5, {"reading": ["Violin per REGION (density shape)"]})
    assert p5["route"] == "scripted" and p5["template"] == "violin" and p5["data"]["x"] == "REGION" and p5["data"]["y"] == ["REVENUE"]
    v6 = vplan.analyze("an animated network graph of the flows with a custom legend", 1, 5, "flows")
    assert v6["recommendation"]["template"] == "network" and v6["recommendation"].get("custom_signal") and v6["encoding"]["source"] == "SRC" and v6["encoding"]["target"] == "TGT"
    v7 = vplan.analyze("a scrollytelling piece on activations", 1, 5, "activations")
    assert v7["recommendation"]["route"] == "custom" and vplan.plan_from(v7)["route"] == "custom"
    v8 = vplan.analyze("a bump chart of regions by activations per month for the report", 1, 5, "activations")
    assert v8["recommendation"]["template"] == "bump" and "medium" in [q["id"] for q in v8["questions"]]
    assert vplan.plan_from(v8, {"medium": ["Use a native chart type that prints natively"]})["spec"]["type"] == "line"
    p2 = vplan.plan_from(v2, title="Trend")
    assert p2["spec"] == {"type": "line", "title": "Trend", "dataset": "activations", "x": "ACT_DT", "y": ["ACTIVATIONS"], "series_by": "REGION"}
    assert vplan.visual_signal("chart the activations")["explicit"] and not vplan.visual_signal("how many activations")["explicit"]


def test_visual_spec_handoff_and_render(cfg):
    # native
    v = vspec.create(1, 5, {"title": "Trend", "spec": {"type": "line", "dataset": "activations", "x": "ACT_DT", "y": ["ACTIVATIONS"], "series_by": "REGION"}, "theme": {"palette_from": ["doc:1"], "style": "labels"}}, "UAT", "EDW")
    assert v["route"] == "native" and v["visual_id"] == 1 and v["spec"]["style"] == ["labels"]
    man = vhand.prepare(1, 5, v)
    assert man["ok"] and man["chart"]["type"] == "line" and len(man["chart"]["series"]) == 4 and man["chart"]["colors"] == man["theme"]["colors"][:12] and man["theme"].get("brand")
    v2, notes = vspec.apply_ops(1, 5, 1, [{"op": "restyle", "style": ["horizontal", "large_fonts"]}, {"op": "set_data", "y": ["REVENUE"]}, {"op": "set_type", "type": "bar"}])
    assert v2["version"] == 2 and v2["spec"]["type"] == "horizontal_bar" or v2["spec"]["type"] == "bar"
    assert v2["spec"]["y"] == ["REVENUE"] and "large_fonts" in v2["spec"]["style"]
    v3, _ = vspec.apply_ops(1, 5, 1, [{"op": "revert", "version": 1}])
    assert v3["spec"]["y"] == ["ACTIVATIONS"] and v3["version"] == 3 and vspec.load(1, 5, 1, 2)["spec"]["y"] == ["REVENUE"]
    # scripted: shapes
    w = vspec.create(1, 5, {"title": "Bridge", "template": "waterfall", "data": {"dataset": "bridge", "x": "STEP", "y": ["DELTA"]}}, "UAT", "EDW")
    mw = vhand.prepare(1, 5, w)
    assert mw["ok"] and mw["shape"] == "category_value" and [d["category"] for d in mw["data"]] == ["Q1 revenue", "New customers", "Churn", "Price"] and mw["options"]["show_totals"]
    html = vfront.render_scripted(mw)
    assert b"DAA_VISUALS.mount" in html and b'"template": "waterfall"' in html and b"d3js.org v7" in html and b"<script src=" not in html
    n = vspec.create(1, 5, {"title": "Flows", "template": "chord", "data": {"dataset": "flows", "source": "SRC", "target": "TGT", "value": "N"}}, "UAT", "EDW")
    mn = vhand.prepare(1, 5, n)
    assert mn["ok"] and mn["shape"] == "pairs" and len(mn["data"]) == 4 and mn["data"][0]["value"] == 10
    b = vspec.create(1, 5, {"title": "vs target", "template": "bullet", "data": {"dataset": "activations", "x": "REGION", "y": ["ACTIVATIONS"], "target_value": "TARGET"}}, "UAT", "EDW")
    mb = vhand.prepare(1, 5, b)
    assert mb["ok"] and len(mb["data"]) == 4 and mb["data"][0]["target"] is not None and any("aggregated" in i["text"] for i in mb["issues"])
    dd = vspec.create(1, 5, {"title": "dist", "template": "ridgeline", "data": {"dataset": "activations", "x": "REGION", "y": ["REVENUE"]}}, "UAT", "EDW")
    md_ = vhand.prepare(1, 5, dd)
    assert md_["ok"] and md_["shape"] == "distribution" and len(md_["data"]) == 4 and len(md_["data"][0]["values"]) == 90
    sm = vspec.create(1, 5, {"title": "sm", "template": "small_multiples", "data": {"dataset": "activations", "x": "ACT_DT", "y": ["ACTIVATIONS"], "series_by": "REGION"}}, "UAT", "EDW")
    ms = vhand.prepare(1, 5, sm)
    assert ms["ok"] and ms["shape"] == "multi" and ms["data"][0]["facet"] == "NORTH"
    g = vspec.create(1, 5, {"title": "g", "template": "gantt", "data": {"rows": [{"JOB": "a", "S": "2026-01-01T01:00:00", "E": "2026-01-01T03:00:00"}], "x": "JOB", "start": "S", "end": "E"}}, "UAT", "EDW")
    mg = vhand.prepare(1, 5, g)
    assert mg["ok"] and mg["data"][0]["start"] == "2026-01-01T01:00:00"
    # errors are issues, not exceptions
    bad = vspec.create(1, 5, {"title": "bad", "template": "lollipop", "data": {"dataset": "activations", "x": "NOPE", "y": ["ACTIVATIONS"]}}, "UAT", "EDW")
    mbad = vhand.prepare(1, 5, bad)
    assert not mbad["ok"] and "NOPE" in vhand.issues_text(mbad)
    with pytest.raises(vspec.VisualError):
        vspec.normalize({"template": "pie3d", "data": {"dataset": "x"}})
    with pytest.raises(vspec.VisualError):
        vspec.normalize({"route": "native"})
    # custom: the data contract is injected before the page's script, externals stripped
    c = vspec.create(1, 5, {"title": "custom", "html": "<div id='v'></div><script src='https://cdn/x.js'></script><script>const d=window.__DAA_DATA__; document.getElementById('v').innerHTML='<svg width=200 height=200><rect width=100 height=100></rect></svg>'+d.rows.length;</script>",
                            "libs": ["d3"], "data": {"dataset": "flows"}}, "UAT", "EDW")
    mc = vhand.prepare(1, 5, c)
    assert mc["ok"] and mc["data"]["columns"] == ["SRC", "TGT", "N"] and any("stripped" in i["text"] for i in mc["issues"])
    page = vfront.render_custom(mc, 1, 5).decode()
    assert "window.__DAA_DATA__" in page and page.index("__DAA_DATA__") < page.index("getElementById") and "cdn/x.js" not in page
    assert len(vspec.list_for_conversation(1, 5)) == 9


def test_scripted_templates_draw_in_chromium(cfg):
    from daa import browser
    if not browser.available():
        pytest.skip("no Chromium")
    random.seed(1)
    months = [f"2025-{m:02d}-01" for m in range(1, 13)]
    regions = ["North", "South", "East", "West"]
    sample = {"category_value": [{"category": r, "group": "", "value": random.randint(10, 100)} for r in regions],
              "time_value": [{"category": m, "group": r, "value": random.randint(10, 100)} for m in months for r in regions],
              "ranges": [{"category": r, "start": random.randint(1, 40), "end": random.randint(50, 90), "group": ""} for r in regions],
              "pairs": [{"source": a, "target": b, "value": random.randint(1, 30)} for a in regions for b in regions if a != b],
              "distribution": [{"group": r, "values": [random.gauss(50, 10) for _ in range(120)]} for r in regions],
              "multi": [{"facet": r, "category": m, "value": random.randint(10, 100)} for r in regions for m in months],
              "bullet": [{"category": r, "value": 80, "target": 100, "ranges": [60, 90, 120]} for r in regions]}
    special = {"slope": [{"category": "2024", "group": r, "value": random.randint(10, 90)} for r in regions] + [{"category": "2025", "group": r, "value": random.randint(10, 90)} for r in regions],
               "gantt": [{"category": f"job{i}", "start": f"2025-03-0{1 + i}T01:00:00", "end": f"2025-03-0{2 + i}T05:00:00", "group": ""} for i in range(4)],
               "calendar_heatmap": [{"category": f"2025-{m:02d}-{d:02d}", "group": "", "value": random.randint(0, 9)} for m in range(1, 13) for d in (3, 9, 15, 21)]}
    failures = []
    for name, meta in vplan.TEMPLATES.items():
        man = {"template": name, "lib": meta["lib"], "shape": meta["shape"], "data": special.get(name) or sample[meta["shape"]], "options": dict(meta["options"]),
               "theme": {"accent": "#0076BC", "colors": ["#0076BC", "#E8622A", "#1B7F4F", "#6A55D9"], "dark": False, "style": []}, "title": name, "size": {"height": 420}}
        qa = vhand.qa_render(vfront.render_scripted(man), 420)
        if not qa.get("ok"):
            failures.append((name, qa))
    assert not failures, failures
    # the QA pass catches a broken custom script and a page that draws nothing
    bad = vhand.qa_render(b"<html><body><script>nope();</script></body></html>", 300)
    assert bad["checked"] and not bad["ok"] and bad["errors"]
    empty = vhand.qa_render(b"<html><body><p>hello</p></body></html>", 300)
    assert empty["checked"] and not empty["ok"] and empty["drawn"] == 0


# ---------------------------------------------------------------- MCP tools + runner + playbooks

def test_mcp_document_and_visual_tools(cfg, monkeypatch):
    from daa import mcp_server
    monkeypatch.setenv("DAA_TARGET_ENV", "UAT"); monkeypatch.setenv("DAA_TARGET_DB", "EDW")
    monkeypatch.setenv("DAA_USER_ID", "1"); monkeypatch.setenv("DAA_CONVERSATION_ID", "5")
    monkeypatch.delenv("DAA_NO_QUESTIONS", raising=False)
    server = mcp_server.build_server(cfg.target("UAT", "EDW"))
    tools_ = {t.name: t for t in server._tool_manager.list_tools()}
    for n in ("document_questions", "document_structure_from", "propose_document", "plan_document", "update_document", "get_document", "build_document",
              "visual_plan", "build_visual", "update_visual", "get_visual", "list_visuals"):
        assert n in tools_
    call = lambda n, **kw: json.loads(tools_[n].fn(**kw))
    req = "write a report on activations by region for the ops team, follow the structure of the attached template, logo in the header"
    q = call("document_questions", request=req)
    assert q["vision"]["structure"]["source"] == "doc:2" and "ask_user" in q["instruction"] and q["questions"]
    answers = {qq["id"]: [next(o["text"] for o in qq["options"] if o.get("recommended"))] for qq in q["questions"]}
    pr = call("propose_document", request=req, answers=json.dumps(answers), title="Activations by region")
    draft = pr["draft"]
    assert draft["title"] == "Activations by region" and [s["title"] for s in draft["sections"]] == ["Purpose", "Findings", "Recommendation"] and draft["theme"]["header_image"]["source"] == "doc:1"
    st = call("document_structure_from", doc_id="doc:2")
    assert [s["title"] for s in st["sections"]] == ["Purpose", "Findings", "Recommendation"]
    pl = call("plan_document", spec=json.dumps(draft))
    assert pl["report_id"] == 1 and pl["kind"] == "report" and pl["formats"] == ["pdf"] and pl["sections"][0]["brief"] and "build_document" in pl["message"]
    up = call("update_document", report_id=1, ops=json.dumps([
        {"op": "write_section", "section": "Purpose", "markdown": "Why this report exists. " * 8},
        {"op": "write_section", "section": "Findings", "markdown": "NORTH leads. " * 10},
        {"op": "add_block", "section": "Findings", "block": {"type": "chart", "spec": {"type": "bar", "title": "By region", "dataset": "activations", "x": "REGION", "y": ["ACTIVATIONS"]}, "caption": "Totals"}},
        {"op": "write_section", "section": "Recommendation", "markdown": "Invest in WEST. " * 6},
        {"op": "brand", "sources": "doc:1", "use": "watermark,footer"},
    ]), change="content + brand")
    assert up["handoff"]["ok"] and up["version"] >= 2 and up["brand"]["watermark"] and up["brand"]["footer_image"]
    b = call("build_document", report_id=1, formats="pdf,md")
    assert b["ok"] and [f["kind"] for f in b["files"]] == ["pdf", "md"] and b["document"]["title"] == "Activations by region" and b["qa"][0]["pages"] >= 1
    assert any("md: the watermark" in n for n in b["notes"])
    g = call("get_document", report_id=1)
    assert g["status"] == "BUILT" and g["last_build"]["qa"] and g["history"]
    old = call("get_document", report_id=1, version=1)
    assert old["version"] == 1
    # visuals
    vp = call("visual_plan", request="a waterfall of the revenue bridge", dataset="bridge")
    assert vp["draft"]["route"] == "scripted" and vp["draft"]["template"] == "waterfall" and "build_visual" in vp["instruction"]
    bv = call("build_visual", spec=json.dumps(vp["draft"]))
    assert bv["ok"] and bv["visual"]["route"] == "scripted" and bv["visual"]["template"] == "waterfall" and bv["files"][0]["kind"] == "html"
    nv = call("build_visual", spec=json.dumps({"title": "Trend", "spec": {"type": "line", "dataset": "activations", "x": "ACT_DT", "y": ["ACTIVATIONS"]}}))
    assert nv["ok"] and nv["chart"]["type"] == "line" and "visual" not in nv
    uv = call("update_visual", visual_id=2, ops=json.dumps([{"op": "restyle", "style": ["dark", "labels"]}]))
    assert uv["ok"] and uv["version"] == 2 and "dark" in uv["chart"]["style"] and uv["applied"]
    bad = call("update_visual", visual_id=1, ops=json.dumps([{"op": "set_data", "x": "NOPE"}]))
    assert "error" in bad and "NOPE" in bad["error"]
    gv = call("get_visual", visual_id=1)
    assert gv["route"] == "scripted" and gv["last_build"]["files"]
    assert call("list_visuals")["count"] == 2
    monkeypatch.setenv("DAA_NO_QUESTIONS", "1")
    assert "NO QUESTIONS" in call("document_questions", request="a memo about the numbers")["instruction"]


def test_runner_events_and_playbooks():
    from daa import claude_runner
    tr = claude_runner._Translator()
    tr.tool_names["t1"] = "build_visual"; tr.tool_names["t2"] = "build_document"; tr.tool_names["t3"] = "update_visual"
    vis = {"ok": True, "visual": {"file_id": 7, "title": "Bridge", "height": 540, "file_name": "bridge.html", "visual_id": 1, "version": 1, "route": "scripted", "template": "waterfall"}, "files": [{"file_id": 7, "file_name": "bridge.html", "kind": "html"}], "warnings": []}
    evs = list(tr.feed(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": json.dumps(vis)}]}})))
    e = [x for x in evs if x["type"] == "tool_result"][0]
    assert e["visual"]["template"] == "waterfall" and tr.visuals and tr.files and "waterfall" in e["summary"]
    doc = {"ok": True, "files": [{"file_id": 8, "file_name": "r.pdf", "kind": "pdf"}], "document": {"report_id": 1, "title": "R", "version": 3}, "warnings": ["x"], "qa": [{"kind": "pdf", "pages": 4}]}
    evs = list(tr.feed(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t2", "content": json.dumps(doc)}]}})))
    e = [x for x in evs if x["type"] == "tool_result"][0]
    assert e["report"]["version"] == 3 and e["report"]["qa"] and tr.reports and "v3" in e["summary"]
    ch = {"ok": True, "chart": {"type": "bar", "title": "T", "labels": ["a"], "series": [{"name": "s", "values": [1]}]}, "visual_id": 2, "version": 2, "applied": ["style: dark"]}
    evs = list(tr.feed(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t3", "content": json.dumps(ch)}]}})))
    e = [x for x in evs if x["type"] == "tool_result"][0]
    assert e["chart"]["type"] == "bar" and "style: dark" in e["summary"]
    assert claude_runner._status_for("build_document", {}).startswith("Building the document") and claude_runner._status_for("visual_plan", {}).startswith("Planning")
    assert "document" in playbooks.select(["report"], False) and "visual" in playbooks.select(["visualize"], False) and "visual" not in playbooks.select(["dashboard", "visualize"], False)
    from daa import orchestrator
    assert orchestrator.PHASE_OF["build_document"] == "deliver" and orchestrator.PHASE_OF["build_visual"] == "deliver"
    from daa import intent
    items = intent.deliverables_for("report", {"formats": [], "audience": "ops"})
    assert any("document_questions" in d["how"] for d in items) and any("update_document" in d["how"] for d in items)
    assert any("visual_plan" in d["how"] for d in intent.deliverables_for("visualize", {}))
