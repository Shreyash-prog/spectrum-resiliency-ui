"""v5.6 autonomous dashboard generator: planner (vision + questions), spec contract + feedback ops, handoff manifest,
frontend HTML, intent detection (explicit / implied), MCP tools. No Oracle: datasets built from rows."""
import datetime as dt
import itertools
import json
import random

import pytest

from daa import datasets, filegen, intake, intent, orchestrator, playbooks
from daa.dashboard import frontend, handoff, planner, spec
from conftest import make_config


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    c = make_config(tmp_path)
    random.seed(7)
    rows = []
    d0 = dt.date(2026, 1, 1)
    for i in range(120):
        d = d0 + dt.timedelta(days=i)
        for region in ("NORTH", "SOUTH", "EAST"):
            for ch in ("WEB", "STORE"):
                v = {"NORTH": 100, "SOUTH": 80, "EAST": 60}[region] * (1.3 if ch == "WEB" else 1) * random.uniform(0.8, 1.2)
                rows.append([d.isoformat(), region, ch, round(v), round(v * 50, 2), round(random.uniform(0, 0.1), 4)])
    datasets.from_rows(1, 5, "activations", ["ACT_DT", "REGION", "CHANNEL", "ACTIVATIONS", "REVENUE", "CHURN_RATE"], rows, "daily activations")
    datasets.from_rows(1, 5, "tickets", ["OPEN_MONTH", "QUEUE", "TICKETS"], [["2026-0%d" % m, q, random.randint(10, 90)] for m in range(1, 7) for q in ("BILLING", "TECH", "SALES")], "tickets by month")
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
    c.stored = stored
    return c


# ---------------------------------------------------------------- planner

def test_vision_questions_and_plan(cfg):
    v = planner.analyze("dashboard for activations by region and channel for the ops team", 1, 5)
    ds = {d["name"]: d for d in v["datasets"]}
    assert ds["activations"]["times"] == ["ACT_DT"] and "REGION" in ds["activations"]["dims"] and "ACTIVATIONS" in ds["activations"]["measures"]
    assert ds["tickets"]["times"] == ["OPEN_MONTH"] and v["purpose"] == "operational" and v["audience"] == "ops team" and not v["gaps"]
    qs = planner.questions(v, {})
    ids = [q["id"] for q in qs["questions"]]
    assert "data" in ids and "layout" in ids and "theme" in ids and "mode" in ids and len(ids) <= 5
    assert all(any(o.get("recommended") for o in q["options"]) for q in qs["questions"])
    # the wording settles some questions
    v2 = planner.analyze("a dark, static dashboard to monitor daily loads", 1, 5)
    q2 = planner.questions(v2, {})
    assert v2["theme"] == "dark" and v2["mode"] == "static" and "theme" not in [q["id"] for q in q2["questions"]] and "mode" not in [q["id"] for q in q2["questions"]]
    plan = planner.plan_from(v, {"data": ["Only activations — daily activations"], "theme": ["Dark (navy background, bright accents)"], "mode": ["Static snapshot: no controls; opens anywhere, prints cleanly"]}, "Ops board")
    assert plan["title"] == "Ops board" and plan["theme"]["preset"] == "dark" and plan["interactivity"]["mode"] == "static" and plan["interactivity"]["filters"] == []
    assert all(p["dataset"] == "activations" for p in plan["panels"]) and plan["kpis"] and sum(p["w"] for p in plan["panels"]) % 12 == 0
    assert planner.dashboard_signal("build me a dashboard")["explicit"]
    sig = planner.dashboard_signal("i want one page where i can see all the key numbers every morning")
    assert sig["implied"] and not sig["explicit"]
    assert not planner.dashboard_signal("how many rows were loaded yesterday")["implied"]


# ---------------------------------------------------------------- spec contract

def test_spec_normalize_and_ops(cfg):
    raw = {"title": "T", "theme": "dark", "layout": {"columns": 3}, "interactivity": {"mode": "interactive", "filters": [{"column": "REGION"}, "CHANNEL", {"column": "REGION", "type": "multiselect"}]},
           "kpis": [{"label": "Activations", "dataset": "activations", "measure": "ACTIVATIONS", "format": "k", "target": "5000"}],
           "panels": [{"title": "Trend", "type": "lines", "dataset": "activations", "x": "ACT_DT", "y": "ACTIVATIONS", "w": "full"},
                      {"title": "By region", "type": "column", "dataset": "activations", "x": "REGION", "measures": ["ACTIVATIONS"], "chart": {"legend": {"bold": True}, "junk": 1}}]}
    d = spec.create(1, 5, raw, "UAT", "EDW")
    assert d["dashboard_id"] == 1 and d["version"] == 1 and d["theme"]["preset"] == "dark" and d["layout"]["columns"] == 12
    assert [f["column"] for f in d["interactivity"]["filters"]] == ["REGION", "CHANNEL"] and d["interactivity"]["filters"][0]["type"] == "multiselect"
    assert d["kpis"][0]["format"] == "compact" and d["kpis"][0]["target"] == 5000.0 and d["kpis"][0]["compare"] == "target"
    assert d["panels"][0]["type"] == "line" and d["panels"][0]["w"] == 12 and d["panels"][1]["type"] == "bar" and d["panels"][1]["chart"] == {"legend": {"bold": True}}
    with pytest.raises(spec.DashboardError):
        spec.normalize({"title": "x", "panels": [{"title": "p", "type": "bar"}]})          # dataset required
    with pytest.raises(spec.DashboardError):
        spec.normalize({"title": "x", "panels": [{"title": "p", "type": "nope", "dataset": "a"}]})
    d2, notes = spec.apply_ops(1, 5, 1, [{"op": "set_theme", "preset": "minimal", "accent": "green"}, {"op": "update_panel", "id": "By region", "type": "doughnut", "chart": {"style": ["labels"]}},
                                         {"op": "add_panel", "title": "Detail", "type": "table", "dataset": "activations", "columns": ["ACT_DT", "REGION"], "after": "p1"},
                                         {"op": "remove_filter", "column": "CHANNEL"}, {"op": "resize_panel", "id": 1, "w": 8}, {"op": "retitle", "title": "T2"}])
    assert d2["version"] == 2 and d2["theme"]["preset"] == "minimal" and d2["theme"]["accent"] == "#1B7F4F" and d2["title"] == "T2"
    assert [p["id"] for p in d2["panels"]] == ["p1", "p3", "p2"] and d2["panels"][2]["type"] == "doughnut" and d2["panels"][2]["chart"] == {"legend": {"bold": True}, "style": ["labels"]}
    assert d2["panels"][0]["w"] == 8 and [f["column"] for f in d2["interactivity"]["filters"]] == ["REGION"] and len(notes) == 6
    assert spec.load(1, 5, 1, version=1)["title"] == "T" and spec.load(1, 5, 1)["version"] == 2
    with pytest.raises(spec.DashboardError):
        spec.apply_ops(1, 5, 1, [{"op": "remove_panel", "id": "zzz"}])
    assert spec.list_for_conversation(1, 5)[0]["dashboard_id"] == 1 and spec.list_for_user(1)[0]["conversation_id"] == 5


# ---------------------------------------------------------------- handoff + frontend

def test_handoff_manifest_and_html(cfg):
    plan = {"title": "Activations", "theme": {"preset": "spectrum"}, "interactivity": {"mode": "interactive", "cross_filter": True,
            "filters": [{"column": "REGION", "type": "select"}, {"column": "ACT_DT", "type": "daterange"}, {"column": "NOPE", "type": "select"}]},
            "time": {"grain": "auto"},
            "kpis": [{"label": "Activations", "dataset": "activations", "measure": "ACTIVATIONS", "agg": "sum", "compare": "previous_period"},
                     {"label": "Churn", "dataset": "activations", "measure": "CHURN_RATE", "agg": "avg", "format": "percent", "good_when": "down"},
                     {"label": "Tickets", "dataset": "tickets", "measure": "TICKETS", "agg": "sum"}],
            "panels": [{"id": "trend", "title": "Over time", "type": "line", "dataset": "activations", "x": "ACT_DT", "y": ["ACTIVATIONS"], "series_by": "CHANNEL", "w": 8},
                       {"id": "byreg", "title": "By region", "type": "horizontal_bar", "dataset": "activations", "x": "REGION", "y": ["ACTIVATIONS"], "w": 4},
                       {"id": "heat", "title": "Channel x day", "type": "heatmap", "dataset": "activations", "x": "ACT_DT", "y_dim": "CHANNEL", "y": ["ACTIVATIONS"], "w": 6},
                       {"id": "sc", "title": "Rev vs act", "type": "scatter", "dataset": "activations", "x": "ACTIVATIONS", "y": ["REVENUE"], "series_by": "REGION", "w": 6},
                       {"id": "tix", "title": "Tickets", "type": "stacked_bar", "dataset": "tickets", "x": "OPEN_MONTH", "y": ["TICKETS"], "series_by": "QUEUE", "w": 6},
                       {"id": "tbl", "title": "Detail", "type": "table", "dataset": "activations", "columns": ["ACT_DT", "REGION", "ACTIVATIONS"], "w": 6},
                       {"id": "txt", "title": "", "type": "text", "text": "# Notes\n- built in a test", "w": 12},
                       {"id": "bad", "title": "Broken", "type": "bar", "dataset": "activations", "x": "REGION", "y": ["MISSING"], "w": 4}]}
    d = spec.create(1, 5, plan, "UAT", "EDW")
    man = handoff.prepare(1, 5, d)
    errs = [i for i in man["issues"] if i["level"] == "error"]
    assert len(errs) == 1 and errs[0]["where"] == "bad" and "MISSING" in errs[0]["text"] and not man["ok"]
    assert any(i["where"] == "f3" and "none of the panel datasets" in i["text"] for i in man["issues"])
    by = {p["id"]: p for p in man["panels"]}
    assert set(by) == {"trend", "byreg", "heat", "sc", "tix", "tbl", "txt"}
    assert by["trend"]["cube"]["time"]["grain"] in ("day", "week") and "CHANNEL" in by["trend"]["cube"]["dims"] and "REGION" in by["trend"]["cube"]["dims"]
    assert by["byreg"]["cross"] == ["REGION"] and "REGION" in by["trend"]["cube"]["dims"]      # cross-filter dimension shared
    assert by["heat"]["cube"]["y_dim"] == "CHANNEL" and by["sc"]["cube"]["raw"] and len(by["sc"]["cube"]["rows"]) == 720
    assert by["tbl"]["cube"]["show"] == ["ACT_DT", "REGION", "ACTIVATIONS"] and by["txt"]["text"].startswith("# Notes")
    k = {x["label"]: x for x in man["kpis"]}
    assert k["Activations"]["value"] > 0 and isinstance(k["Activations"]["delta_pct"], float) and len(k["Activations"]["spark"]) >= 2 and k["Activations"]["cube"]["dims"] == ["REGION", "ACT_DT"]
    assert 0 < k["Churn"]["value"] < 1 and k["Tickets"]["value"] > 0
    f = {x["id"]: x for x in man["filters"]}
    assert f["f1"]["options"] == ["EAST", "NORTH", "SOUTH"] and f["f2"]["type"] == "daterange" and f["f2"]["min"].startswith("2026-01-01")
    assert man["cross_dims"] == ["CHANNEL", "REGION"] and man["sources"][0]["dataset"] in ("activations", "tickets")
    # remove the broken panel -> clean handoff -> page
    d2, _ = spec.apply_ops(1, 5, d["dashboard_id"], [{"op": "remove_panel", "id": "bad"}])
    man2 = handoff.prepare(1, 5, d2)
    assert man2["ok"]
    html = frontend.render_html(man2, 1, 5).decode()
    assert "__DAA_DASHBOARD__" in html and "daaChartOption" in html and "dashboard runtime" in html and "Over time" in html and html.count("<script>") >= 3
    assert "Data sources (2)" in html
    handoff.record(1, 5, d2, man2)
    assert spec.load(1, 5, 1)["handoffs"][-1]["ok"]


def test_runtime_in_browser(cfg):
    from daa import browser
    if not browser.available():
        pytest.skip("no Chromium")
    plan = {"title": "Runtime", "interactivity": {"mode": "interactive", "filters": [{"column": "CHANNEL", "type": "select"}]},
            "kpis": [{"label": "Activations", "dataset": "activations", "measure": "ACTIVATIONS", "agg": "sum"}],
            "panels": [{"id": "p1", "title": "By region", "type": "bar", "dataset": "activations", "x": "REGION", "y": ["ACTIVATIONS"], "w": 6},
                       {"id": "p2", "title": "Over time", "type": "line", "dataset": "activations", "x": "ACT_DT", "y": ["ACTIVATIONS"], "w": 6}]}
    d = spec.create(1, 5, plan, "UAT", "EDW")
    man = handoff.prepare(1, 5, d)
    html = frontend.render_html(man, 1, 5).decode()

    def probe(page):
        page.wait_for_function("window.__daaDashboardReady === true", timeout=20000)
        before = page.locator(".kpi-value").first.inner_text()
        page.select_option(".filter select >> nth=0", "WEB")
        page.wait_for_timeout(200)
        after = page.locator(".kpi-value").first.inner_text()
        page.evaluate("""(() => { const el = document.querySelector('#panel-p1 .chart'); const ch = echarts.getInstanceByDom(el); const o = ch.getOption();
            const v = o.series[0].data[0]; const px = ch.convertToPixel({seriesIndex: 0}, [0, (typeof v === 'object' ? v.value : v) / 2]); const r = el.getBoundingClientRect();
            window.__pt = [r.left + px[0], r.top + px[1]]; })()""")
        pt = page.evaluate("window.__pt")
        page.mouse.click(pt[0], pt[1])
        page.wait_for_timeout(300)
        chip = page.evaluate("document.querySelector('#cross-chip').className")
        return {"before": before, "after": after, "chip": chip, "errors": page.evaluate("window.__err || null")}
    res = browser._run(probe, html, 1300, 900, timeout_ms=30000)
    assert res["before"] != res["after"] and "hidden" not in res["chip"]
    assert frontend.render_png(html.encode())[:8] == b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------- intent + playbook + profile

def test_dashboard_intent_and_profile(cfg, monkeypatch):
    low = "build me a dashboard for activations by region"
    u = intent.infer(low, low, [], intake._constraints(low, low), intake._task_types(low), None, False)
    assert u["primary"] == "dashboard" and u["mode"] == "explicit" and u["dashboard_explicit"] and any("ask_user" in d["how"] for d in u["deliverables"])
    txt = intent.render(u)
    assert "DASHBOARD requested explicitly" in txt
    low2 = "i want one page where i can see all the key numbers for the loads every morning"
    u2 = intent.infer(low2, low2, [], intake._constraints(low2, low2), intake._task_types(low2), None, False)
    assert u2["dashboard_implied"] and u2["questions"] and u2["questions"][0]["id"] == "dashboard_confirm" and u2["questions"][0]["options"][0]["recommended"]
    assert "Possibly a dashboard" in intent.render(u2)
    assert "dashboard" in playbooks.select(["dashboard", "visualize"], False)
    assert orchestrator.plan({"task_types": ["dashboard", "visualize"], "understanding": {"primary": "dashboard", "mode": "explicit"}}, cfg.settings)["profile"] == "dashboard"
    from daa import documents
    monkeypatch.setattr(documents, "list_for_conversation", lambda c, u=None: [])
    monkeypatch.setattr(intake, "_subjects", lambda low, docs, target: {"in_this_database": [], "not_visible": [], "hint_matches": []})
    b = intake.analyze_request("dashboard of activations by region", [], 1, 5, cfg.target("UAT", "EDW"))
    assert b["task_types"][0] == "dashboard" and "dashboard" in b["playbooks"]


# ---------------------------------------------------------------- MCP tools end to end

def test_mcp_dashboard_flow(cfg, monkeypatch):
    from daa import mcp_server
    monkeypatch.setenv("DAA_TARGET_ENV", "UAT"); monkeypatch.setenv("DAA_TARGET_DB", "EDW")
    monkeypatch.setenv("DAA_USER_ID", "1"); monkeypatch.setenv("DAA_CONVERSATION_ID", "5")
    monkeypatch.delenv("DAA_NO_QUESTIONS", raising=False)
    server = mcp_server.build_server(cfg.target("UAT", "EDW"))
    tools_ = {t.name: t for t in server._tool_manager.list_tools()}
    call = lambda n, **kw: json.loads(tools_[n].fn(**kw))
    q = call("dashboard_questions", request="dashboard for activations by region and channel", dataset_names="activations")
    assert q["questions"] and "ask_user" in q["instruction"] and q["vision"]["datasets"][0]["name"] == "activations"
    answers = {qq["id"]: [next(o["text"] for o in qq["options"] if o.get("recommended"))] for qq in q["questions"]}
    pr = call("propose_dashboard", request="dashboard for activations by region and channel", answers=json.dumps(answers), title="Ops", dataset_names="activations")
    draft = pr["draft"]
    assert draft["title"] == "Ops" and draft["panels"] and draft["kpis"]
    pl = call("plan_dashboard", spec=json.dumps(draft))
    assert pl["handoff"]["ok"] and pl["dashboard_id"] == 1 and pl["version"] == 1
    up = call("update_dashboard", dashboard_id=1, ops=json.dumps([{"op": "set_theme", "preset": "dark"}, {"op": "add_filter", "column": "CHANNEL", "type": "multiselect", "label": "Channel"}]), change="dark + channel filter")
    assert up["version"] == 2 and up["theme"] == "dark" and up["handoff"]["ok"] and len(up["applied"]) == 2
    bad = call("update_dashboard", dashboard_id=1, ops=json.dumps([{"op": "add_panel", "title": "Oops", "type": "bar", "dataset": "nope", "x": "REGION"}]))
    assert not bad["handoff"]["ok"] and any(i["level"] == "error" for i in bad["handoff"]["issues"])
    err = call("build_dashboard", dashboard_id=1)
    assert "error" in err
    fix = call("update_dashboard", dashboard_id=1, ops=json.dumps([{"op": "remove_panel", "id": "Oops"}]))
    assert fix["handoff"]["ok"] and fix["version"] == 4
    b = call("build_dashboard", dashboard_id=1, formats="html")
    assert b["ok"] and b["dashboard"]["version"] == 4 and b["files"][0]["kind"] == "html" and b["dashboard"]["file_id"] == b["files"][0]["file_id"]
    html = open(cfg.stored[b["files"][0]["file_id"]]["storage_path"], encoding="utf-8").read()
    assert '"preset": "dark"' in html and "Channel" in html
    g = call("get_dashboard", dashboard_id=1)
    assert g["status"] == "BUILT" and g["last_build"]["version"] == 4 and len(g["history"]) >= 4
    assert call("list_dashboards")["count"] == 1
    old = call("get_dashboard", dashboard_id=1, version=1)
    assert old["version"] == 1 and old["theme"] != "dark"
    # NO QUESTIONS mode: the questions tool says to take the defaults
    monkeypatch.setenv("DAA_NO_QUESTIONS", "1")
    assert "NO QUESTIONS" in call("dashboard_questions", request="dashboard of tickets")["instruction"]


# ---------------------------------------------------------------- v5.7: brand from images, mode switch, pages

def _brand_png():
    import io
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (600, 200), (255, 255, 255)); d = ImageDraw.Draw(im)
    d.ellipse((20, 20, 180, 180), fill=(232, 98, 42)); d.rectangle((220, 60, 560, 140), fill=(106, 85, 217)); d.rectangle((220, 150, 400, 175), fill=(120, 120, 120))
    buf = io.BytesIO(); im.save(buf, "PNG")
    return buf.getvalue()


def test_palette_from_images():
    from daa import images
    p = images.palette(_brand_png(), "png")
    assert p["colors"] == ["#6954D8", "#E86129"] and p["accent"] == "#6954D8" and p["heading"] != p["accent"] and "2 distinct" in p["note"]
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><rect fill="#E6A100"/><rect fill="#FFFFFF"/><rect fill="#888888"/></svg>'
    q = images.palette(svg, "svg")
    assert q["colors"] == ["#E6A100"]
    m = images.merge_palettes([p, q])
    assert m["colors"][0] == "#6954D8" and "#E6A100" in m["colors"] and m["accent"] == "#6954D8"
    grey = images.palette(b"", "svg")
    assert grey["colors"] == [] and grey["accent"] == "#0076BC"


def test_brand_mode_and_pages(cfg, monkeypatch):
    from daa import documents
    logo = _brand_png()
    monkeypatch.setattr(documents, "image_bytes", lambda doc_id, uid: (logo, "png", None) if doc_id == 7 else (None, None, "no such image"))
    plan = {"title": "Pages", "interactivity": {"mode": "interactive", "filters": [{"column": "REGION", "type": "select"}]},
            "kpis": [{"label": "Activations", "dataset": "activations", "measure": "ACTIVATIONS"}, {"label": "Tickets", "dataset": "tickets", "measure": "TICKETS"}],
            "panels": [{"id": "a1", "title": "Act trend", "type": "line", "dataset": "activations", "x": "ACT_DT", "y": ["ACTIVATIONS"], "w": 8},
                       {"id": "a2", "title": "Act by region", "type": "bar", "dataset": "activations", "x": "REGION", "y": ["ACTIVATIONS"], "w": 4},
                       {"id": "t1", "title": "Tickets trend", "type": "line", "dataset": "tickets", "x": "OPEN_MONTH", "y": ["TICKETS"], "w": 6},
                       {"id": "t2", "title": "Tickets by queue", "type": "doughnut", "dataset": "tickets", "x": "QUEUE", "y": ["TICKETS"], "w": 6}]}
    d = spec.create(1, 5, plan, "UAT", "EDW")
    assert d["pages"] == [{"id": "pg1", "title": "Overview", "panels": ["a1", "a2", "t1", "t2"], "kpis": ["k1", "k2"], "note": ""}]
    # 1. brand from an uploaded image: palette + header + footer
    d2, notes = spec.apply_ops(1, 5, 1, [{"op": "brand", "sources": "doc:7", "use": "palette,header,footer", "header_position": "center"}])
    assert d2["theme"]["palette_from"] == ["doc:7"] and d2["theme"]["header_image"]["position"] == "center" and d2["theme"]["footer_image"]["source"] == "doc:7"
    man = handoff.prepare(1, 5, d2)
    th = man["dashboard"]["theme"]
    assert th["accent"] == "#6954D8" and th["palette"] == ["#6954D8", "#E86129"] and th["brand"]["sources"] == ["doc:7"]
    assert th["header_image"]["data_url"].startswith("data:image/png") and th["footer_image"]["data_url"].startswith("data:image/png")
    html = frontend.render_html(man, 1, 5).decode()
    assert 'class="header-band"' in html and html.count('class="brand-img"') == 2 and '"accent": "#6954D8"' in html
    # an explicit accent survives a palette image; a bad image source is a warning, not an error
    d2b, _ = spec.apply_ops(1, 5, 1, [{"op": "set_theme", "accent": "#1B7F4F"}, {"op": "set_theme", "watermark": "doc:99"}])
    man_b = handoff.prepare(1, 5, d2b)
    assert man_b["ok"] and man_b["dashboard"]["theme"]["accent"] == "#1B7F4F" and any(i["where"] == "theme" and "doc:99" in i["text"] for i in man_b["issues"])
    # 2. static <-> interactive midway: filters are kept and come back
    d3, notes = spec.apply_ops(1, 5, 1, [{"op": "set_mode", "mode": "static"}])
    assert d3["interactivity"]["mode"] == "static" and [f["column"] for f in d3["interactivity"]["filters"]] == ["REGION"]
    assert handoff.prepare(1, 5, d3)["filters"] == []
    d4, _ = spec.apply_ops(1, 5, 1, [{"op": "set_mode", "mode": "interactive"}])
    assert d4["interactivity"]["mode"] == "interactive" and d4["interactivity"]["cross_filter"] and len(handoff.prepare(1, 5, d4)["filters"]) == 1
    # 3. pages: split by dataset with KPIs per page, move, rename, merge, explicit pages
    d5, notes = spec.apply_ops(1, 5, 1, [{"op": "split_pages", "by": "dataset", "kpis_per_page": True}])
    assert [(p["title"], p["panels"], p["kpis"]) for p in d5["pages"]] == [("Activations", ["a1", "a2"], ["k1"]), ("Tickets", ["t1", "t2"], ["k2"])]
    d6, notes = spec.apply_ops(1, 5, 1, [{"op": "move_to_page", "ids": ["Act by region", "nope"], "page": "Tickets"}, {"op": "rename_page", "page": "Tickets", "title": "Support"}])
    assert d6["pages"][0]["panels"] == ["a1"] and d6["pages"][1]["panels"] == ["t1", "t2", "a2"] and d6["pages"][1]["title"] == "Support" and "unknown: nope" in notes[0]
    man6 = handoff.prepare(1, 5, d6)
    assert [p["title"] for p in man6["pages"]] == ["Activations", "Support"]
    html6 = frontend.render_html(man6, 1, 5).decode()
    assert '"pages": [' in html6 and "page-nav" in html6
    d7, _ = spec.apply_ops(1, 5, 1, [{"op": "merge_pages", "title": "All"}])
    assert len(d7["pages"]) == 1 and d7["pages"][0]["title"] == "All" and set(d7["pages"][0]["panels"]) == {"a1", "a2", "t1", "t2"} and d7["pages"][0]["kpis"] == ["k1", "k2"]
    d8, _ = spec.apply_ops(1, 5, 1, [{"op": "split_pages", "pages": [{"title": "Trends", "panels": ["Act trend", "t1"]}, {"title": "Mix", "panels": ["a2", "t2"]}]}, {"op": "remove_panel", "id": "t2"}])
    assert [(p["title"], p["panels"]) for p in d8["pages"]] == [("Trends", ["a1", "t1"]), ("Mix", ["a2"])]
    d9, _ = spec.apply_ops(1, 5, 1, [{"op": "add_panel", "title": "New", "type": "bar", "dataset": "tickets", "x": "QUEUE", "y": ["TICKETS"], "page": "Mix"}, {"op": "split_pages", "by": "count:2"}])
    assert [len(p["panels"]) for p in d9["pages"]] == [2, 2]
    d10, _ = spec.apply_ops(1, 5, 1, [{"op": "remove_page", "page": 2}])
    assert len(d10["pages"]) == 1 and len(d10["pages"][0]["panels"]) == 4
    # planner: multi-dataset requests offer / choose pages; brand overrides at planning time
    v = planner.analyze("dashboard for activations and tickets, multiple pages", 1, 5)
    qs = planner.questions(v, {})
    assert "layout" not in [q["id"] for q in qs["questions"]]
    p_ = planner.plan_from(v, {}, "Ops", {"brand": {"palette_from": ["doc:7"], "header_image": {"source": "doc:7", "position": "right"}}})
    assert len(p_["pages"]) == 2 and p_["theme"]["palette_from"] == ["doc:7"] and p_["theme"]["header_image"]["position"] == "right"
    v2 = planner.analyze("dashboard for activations and tickets", 1, 5)
    q2 = planner.questions(v2, {})
    lay = next(q for q in q2["questions"] if q["id"] == "layout")
    assert any("Multiple pages" in o["text"] and o["recommended"] for o in lay["options"])


def test_mcp_brand_tool(cfg, monkeypatch):
    from daa import mcp_server, documents
    monkeypatch.setenv("DAA_TARGET_ENV", "UAT"); monkeypatch.setenv("DAA_TARGET_DB", "EDW")
    monkeypatch.setenv("DAA_USER_ID", "1"); monkeypatch.setenv("DAA_CONVERSATION_ID", "5")
    logo = _brand_png()
    monkeypatch.setattr(documents, "image_bytes", lambda doc_id, uid: (logo, "png", None) if doc_id == 7 else (None, None, "no such image"))
    server = mcp_server.build_server(cfg.target("UAT", "EDW"))
    tools_ = {t.name: t for t in server._tool_manager.list_tools()}
    call = lambda n, **kw: json.loads(tools_[n].fn(**kw))
    pl = call("plan_dashboard", spec=json.dumps({"title": "B", "panels": [{"title": "By region", "type": "bar", "dataset": "activations", "x": "REGION", "y": ["ACTIVATIONS"]}]}))
    br = call("dashboard_brand", dashboard_id=pl["dashboard_id"], sources="doc:7", use="palette,header,footer")
    assert br["brand"]["colors"] == ["#6954D8", "#E86129"] and br["images"]["header_image"] and br["images"]["footer_image"] and not br["images"]["watermark"] and br["version"] == 2
    st = call("update_dashboard", dashboard_id=pl["dashboard_id"], ops=json.dumps([{"op": "set_mode", "mode": "static"}]))
    assert st["mode"] == "static"
    b = call("build_dashboard", dashboard_id=pl["dashboard_id"])
    assert b["ok"] and b["dashboard"]["mode"] == "static" and b["dashboard"]["pages"] == 1
    kinds = [f["kind"] for f in b["files"]]
    from daa import browser
    assert ("png" in kinds) == browser.available()
