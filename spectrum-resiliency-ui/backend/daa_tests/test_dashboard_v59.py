"""v5.9 dashboard: feedback loop to perfection (ops, interpreter, undo/revert, diff, presets) and renderers extended
(windows, previous-period overlay, drill paths, annotations, thresholds, highlights, heat tables, theme keys, xlsx
export, QA). No Oracle: datasets from rows, files stubbed."""
import datetime as dt
import io
import itertools
import json
import random

import pytest

from daa import datasets, filegen
from daa.dashboard import frontend, handoff, planner, spec
from conftest import make_config


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    c = make_config(tmp_path)
    random.seed(7)
    rows = []
    d0 = dt.date(2026, 1, 1)
    for i in range(180):
        d = d0 + dt.timedelta(days=i)
        for region in ("NORTH", "SOUTH", "EAST"):
            for ch in ("WEB", "STORE"):
                v = {"NORTH": 100, "SOUTH": 80, "EAST": 60}[region] * (1.3 if ch == "WEB" else 1) * random.uniform(0.8, 1.2) * (1 + i / 400)
                rows.append([d.isoformat(), region, ch, round(v), round(v * 50, 2), round(random.uniform(-0.1, 0.1), 4)])
    datasets.from_rows(1, 5, "activations", ["ACT_DT", "REGION", "CHANNEL", "ACTIVATIONS", "REVENUE", "MARGIN"], rows, "daily activations")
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


BASE = {"title": "Activations ops board", "theme": {"preset": "spectrum"}, "time": {"column": "ACT_DT", "grain": "week", "window": "last 90 days"},
        "interactivity": {"mode": "interactive", "filters": [{"column": "REGION", "type": "multiselect"}]},
        "kpis": [{"label": "Activations", "dataset": "activations", "measure": "ACTIVATIONS", "format": "compact", "compare": "previous_period", "thresholds": {"warn_below": 20000, "bad_below": 10000}},
                 {"label": "Revenue", "dataset": "activations", "measure": "REVENUE", "format": "currency", "compare": "previous_period", "prefix": "$"}],
        "panels": [{"id": "p1", "title": "Activations over time", "type": "line", "dataset": "activations", "x": "ACT_DT", "y": ["ACTIVATIONS"], "w": 8, "compare": "previous_period",
                    "annotations": [{"type": "line", "stat": "avg", "label": "Average"}, {"type": "band", "from": 5000, "to": 6000, "label": "normal"}]},
                   {"id": "p2", "title": "Activations by region", "type": "bar", "dataset": "activations", "x": "REGION", "y": ["ACTIVATIONS"], "w": 4, "drill_path": ["REGION", "CHANNEL"], "annotations": [{"type": "line", "value": 20000, "label": "Target"}]},
                   {"id": "p3", "title": "Share by channel", "type": "doughnut", "dataset": "activations", "x": "CHANNEL", "y": ["ACTIVATIONS"], "w": 4},
                   {"id": "p4", "title": "Detail", "type": "table", "dataset": "activations", "columns": ["ACT_DT", "REGION", "CHANNEL", "ACTIVATIONS"], "w": 8, "heat": True, "totals": True}]}


def test_spec_keys_and_sanitised_css(cfg):
    d = spec.normalize({**BASE, "theme": {"preset": "dark", "kpi_style": "accent", "font_scale": 3, "custom_css": ".panel{border:1px solid red} url(http://x) @import 'y'; <script>", "title_mark": "doc:1", "background_image": {"source": "doc:1", "opacity": 0.9}},
                        "layout": {"kpi_columns": 3, "panel_numbers": True, "sources": False}})
    th = d["theme"]
    assert th["kpi_style"] == "accent" and th["font_scale"] == 1.6 and "url(" not in th["custom_css"] and "@import" not in th["custom_css"] and "<script>" not in th["custom_css"] and "border:1px solid red" in th["custom_css"]
    assert th["title_mark"] == {"source": "doc:1", "height": 28} and th["background_image"]["opacity"] == 0.6
    assert d["layout"]["kpi_columns"] == 3 and d["layout"]["panel_numbers"] and not d["layout"]["sources"]
    p1 = d["panels"][0]
    assert p1["compare"] == "previous_period" and len(p1["annotations"]) == 2 and p1["annotations"][0]["stat"] == "avg" and p1["annotations"][1]["from"] == 5000.0
    assert d["panels"][1]["drill_path"] == ["REGION", "CHANNEL"] and d["panels"][1]["annotations"][0]["value"] == 20000.0
    assert d["panels"][3]["heat"] == ["*"] and d["panels"][3]["totals"]
    assert d["kpis"][0]["thresholds"] == {"warn_below": 20000.0, "bad_below": 10000.0} and d["kpis"][1]["prefix"] == "$"
    # bad annotations are dropped, not fatal
    d2 = spec.normalize({"title": "x", "panels": [{"id": "a", "title": "A", "type": "bar", "dataset": "activations", "x": "REGION", "y": ["ACTIVATIONS"], "annotations": [{"type": "line", "value": "abc"}, {"type": "band"}, {"type": "point", "x": "NORTH", "label": "peak"}]}]})
    assert [a["type"] for a in d2["panels"][0]["annotations"]] == ["point"]


def test_ops_feedback_loop(cfg):
    d = spec.create(1, 5, BASE, "UAT", "EDW")
    did = d["dashboard_id"]
    d, notes = spec.apply_ops(1, 5, did, [
        {"op": "set_panel_look", "ids": ["p2"], "style": ["horizontal", "labels"]},
        {"op": "annotate", "ids": "all", "type": "line", "stat": "median", "label": "Median"},
        {"op": "set_drill", "ids": ["p3"], "path": ["CHANNEL", "REGION"]},
        {"op": "set_compare", "compare": "none", "ids": ["p1"]},
        {"op": "set_format", "format": "compact", "decimals": 1},
        {"op": "set_kpi_target", "id": "Revenue", "target": 3000000},
        {"op": "set_kpi_thresholds", "id": 1, "bad_below": 5000},
        {"op": "reorder_kpis", "order": ["Revenue", "Activations"]},
        {"op": "duplicate_panel", "id": "p2", "title": "By region (copy)"},
        {"op": "swap_panels", "a": "p1", "b": "p3"},
        {"op": "add_text", "title": "Breakdowns", "divider": True, "text": "", "after": "p3"},
        {"op": "add_highlights"},
        {"op": "set_window", "window": "year to date", "grain": "month"},
        {"op": "set_default_filter", "column": "REGION", "value": "NORTH"},
        {"op": "set_grid", "per_row": 2, "panel_numbers": True, "kpi_columns": 2},
        {"op": "set_theme", "kpi_style": "bars", "font_scale": 1.2, "header_text": "Ops"},
    ])
    assert len(notes) == 16 and d["version"] == 2
    p2 = next(p for p in d["panels"] if p["id"] == "p2")
    assert p2["type"] == "horizontal_bar" and "labels" in p2["chart"]["style"] and len(p2["annotations"]) == 2 and p2["format"] == "compact" and p2["decimals"] == 1
    assert next(p for p in d["panels"] if p["id"] == "p3")["drill_path"] == ["CHANNEL", "REGION"] and next(p for p in d["panels"] if p["id"] == "p1")["compare"] == "none"
    assert d["kpis"][0]["label"] == "Revenue" and d["kpis"][0]["target"] == 3000000.0 and d["kpis"][0]["compare"] == "target" and d["kpis"][1]["thresholds"]["bad_below"] == 5000.0
    assert any(p["id"] == "p2c" and p["title"] == "By region (copy)" for p in d["panels"]) and d["panels"][0]["id"] == "highlights" and d["panels"][1]["id"] == "p3"
    assert any(p["divider"] for p in d["panels"]) and d["time"] == {"column": "ACT_DT", "grain": "month", "window": "year to date"}
    assert d["interactivity"]["filters"][0]["default"] == "NORTH" and d["layout"]["panel_numbers"] and d["layout"]["kpi_columns"] == 2
    assert all(p["w"] == 6 for p in d["panels"] if p["type"] not in ("table", "text")) and d["theme"]["kpi_style"] == "bars" and d["theme"]["header_text"] == "Ops"
    # presets, tidy, rename_all
    d, notes = spec.apply_ops(1, 5, did, [{"op": "apply_preset", "preset": "presentation"}, {"op": "tidy"}, {"op": "rename_all", "map": {"p2": "Regions"}}])
    assert d["interactivity"]["mode"] == "static" and d["theme"]["font_scale"] == 1.2 and "large_fonts" in next(p for p in d["panels"] if p["id"] == "p2")["chart"]["style"]
    assert next(p for p in d["panels"] if p["id"] == "p2")["title"] == "Regions"
    # undo / revert / diff
    d, notes = spec.apply_ops(1, 5, did, [{"op": "undo"}])
    assert d["version"] == 4 and d["interactivity"]["mode"] == "interactive" and "undo: back to version 2" in notes[0]
    d, _ = spec.apply_ops(1, 5, did, [{"op": "revert", "version": 1}])
    assert d["version"] == 5 and d["panels"][0]["id"] == "p1" and len(d["kpis"]) == 2 and d["kpis"][0]["label"] == "Activations"
    diff = spec.diff(spec.load(1, 5, did, 2), d)
    assert any("highlights" in x and "removed" in x for x in diff) and any(x.startswith("theme changed") for x in diff) and any("kpi" in x for x in diff)
    with pytest.raises(spec.DashboardError):
        spec.apply_ops(1, 5, did, [{"op": "apply_preset", "preset": "neon"}])
    with pytest.raises(spec.DashboardError):
        spec.apply_ops(1, 5, did, [{"op": "set_default_filter", "column": "CHANNEL", "value": "WEB"}])
    assert spec.load(1, 5, did)["history"][-1]["diff"]


def test_feedback_interpreter(cfg):
    d = spec.create(1, 5, BASE, "UAT", "EDW")
    cols = ["ACT_DT", "REGION", "CHANNEL", "ACTIVATIONS", "REVENUE", "MARGIN"]
    r = planner.interpret_feedback("make it dark and add a filter for channel; drop the pie, move the table to the top", d, cols)
    names = [o["op"] for o in r["ops"]]
    assert names == ["set_theme", "add_filter", "remove_panel", "move_panel"] and r["ops"][1]["column"] == "CHANNEL" and r["ops"][2]["id"] == "p3" and r["ops"][3] == {"op": "move_panel", "id": "p4", "to": "top"} and not r["unclear"]
    r = planner.interpret_feedback("swap the second chart for a heatmap by month", d, cols)
    assert {"op": "set_window", "grain": "month"} in r["ops"] and any(o["op"] == "set_panel_type" and o["type"] == "heatmap" and o["x"] == "ACT_DT" and o["y_dim"] == "REGION" for o in r["ops"])
    r = planner.interpret_feedback("add a target line at 20k on the activations by region chart, show the previous period on the first chart", d, cols)
    assert {"op": "annotate", "ids": ["p2"], "type": "line", "value": 20000.0, "label": "Target"} in r["ops"] and {"op": "set_compare", "compare": "previous_period", "ids": ["p1"]} in r["ops"]
    r = planner.interpret_feedback("drill from region into channel on the region chart. two charts per row. bigger numbers", d, cols)
    assert {"op": "set_drill", "ids": ["p2"], "path": ["REGION", "CHANNEL"]} in r["ops"] and {"op": "auto_layout", "per_row": 2} in r["ops"] and any(o["op"] == "set_theme" and o.get("kpi_style") for o in r["ops"])
    r = planner.interpret_feedback("rename the region chart to 'Activations per region'; top 5 on it", d, cols)
    assert {"op": "set_panel_note", "ids": ["p2"], "title": "Activations per region"} in r["ops"]
    r = planner.interpret_feedback("format the revenue kpi as currency; remove the activations tile; last 90 days weekly grain; presentation ready; undo", d, cols)
    assert {"op": "update_kpi", "id": "k2", "format": "currency"} in r["ops"] and {"op": "remove_kpi", "id": "k1"} in r["ops"] and {"op": "set_window", "window": "last 90 days"} in r["ops"] and {"op": "set_window", "grain": "week"} in r["ops"]
    assert {"op": "apply_preset", "preset": "presentation"} in r["ops"] and {"op": "undo"} in r["ops"]
    r = planner.interpret_feedback("use the colours of the logo and put the logo in the header", d, cols, images=["doc:3"])
    assert {"op": "brand", "sources": "doc:3", "use": "palette"} in r["ops"] and any(o["op"] == "brand" and o["use"] == "header" for o in r["ops"])
    r = planner.interpret_feedback("use the colours of the logo", d, cols)
    assert not r["ops"] and r["unclear"]
    r = planner.interpret_feedback("add highlights, colour negatives red in the table and add a totals row, go back to version 2", d, cols)
    assert {"op": "add_highlights"} in r["ops"] and {"op": "update_panel", "id": "p4", "color_by_sign": True} in r["ops"] and {"op": "update_panel", "id": "p4", "totals": True} in r["ops"] and {"op": "revert", "version": 2} in r["ops"]
    r = planner.interpret_feedback("split by channel on the region chart; show revenue instead on the first chart; add a bar chart of revenue by channel", d, cols)
    assert {"op": "set_panel_dimension", "ids": ["p2"], "series_by": "CHANNEL"} in r["ops"] and {"op": "set_panel_measure", "ids": ["p1"], "y": ["REVENUE"]} in r["ops"]
    assert any(o["op"] == "add_panel" and o["x"] == "CHANNEL" and o["y"] == ["REVENUE"] for o in r["ops"])
    r = planner.interpret_feedback("what time is it; make that chart bigger", d, cols)
    assert not r["ops"] and len(r["unclear"]) == 2 and "which panel" in r["unclear"][1]


def test_handoff_windows_highlights_qa(cfg):
    d = spec.create(1, 5, BASE, "UAT", "EDW")
    d, _ = spec.apply_ops(1, 5, d["dashboard_id"], [{"op": "add_highlights"}, {"op": "add_text", "title": "Breakdowns", "divider": True, "text": ""}])
    man = handoff.prepare(1, 5, d)
    assert man["ok"]
    p1 = next(p for p in man["panels"] if p["id"] == "p1")
    assert p1["window"]["label"] == "last 90 days" and p1["window"]["compare"] and p1["window"]["start"] == "2026-04-01" and p1["window"]["prev_start"] == "2026-01-01" and p1["window"]["partial_last"] is True
    dates = sorted({r[p1["cube"]["columns"].index("ACT_DT")] for r in p1["cube"]["rows"]})
    assert dates[0] >= "2025-12-29" and dates[-1] <= "2026-06-29" and len(p1["annotations"]) == 2
    p2 = next(p for p in man["panels"] if p["id"] == "p2")
    assert p2["drill_path"] == ["REGION", "CHANNEL"] and "CHANNEL" in p2["cube"]["dims"] and all(r[0] is not None for r in p2["cube"]["rows"])
    p4 = next(p for p in man["panels"] if p["id"] == "p4")
    assert p4["heat"] == ["ACTIVATIONS"] and p4["totals"]
    k = man["kpis"][0]
    assert k["window"]["label"] == "last 90 days" and k["previous"] and k["delta_pct"] and k["compare_note"] == "vs previous last 90 days" and k["thresholds"]["warn_below"] == 20000.0
    assert man["kpis"][1]["prefix"] == "$"
    hl = next(p for p in man["panels"] if p.get("highlights"))
    assert len(hl["highlight_lines"]) >= 4 and any("latest complete week" in x for x in hl["highlight_lines"]) and hl["text"].startswith("- ")
    assert any("Activations** is up" in x or "Activations** is down" in x for x in hl["highlight_lines"])
    # static QA: a drill level that does not exist is a warning; an empty window is a warning; contrast check
    d2, _ = spec.apply_ops(1, 5, d["dashboard_id"], [{"op": "set_drill", "ids": ["p2"], "path": ["REGION", "NOPE"]}, {"op": "set_theme", "preset": "dark", "accent": "#101010"}])
    man2 = handoff.prepare(1, 5, d2)
    texts = [i["text"] for i in man2["issues"]]
    assert any("drill level 'NOPE'" in t for t in texts) and any("low contrast" in t for t in texts) and next(p for p in man2["panels"] if p["id"] == "p2")["drill_path"] == ["REGION"]
    # no window: KPIs keep the period-over-period delta, panels carry the whole data
    d3, _ = spec.apply_ops(1, 5, d["dashboard_id"], [{"op": "set_window", "window": ""}])
    man3 = handoff.prepare(1, 5, d3)
    assert "window" not in next(p for p in man3["panels"] if p["id"] == "p2") and man3["kpis"][0].get("compare_note", "").startswith("latest")


def test_frontend_theme_xlsx_and_page(cfg):
    d = spec.create(1, 5, {**BASE, "theme": {"preset": "spectrum", "kpi_style": "accent", "font_scale": 1.2, "heading_font": "Georgia", "background": "#F0F0F0", "custom_css": ".kpi{border-radius:0}", "header_text": "Ops view", "footer_text": "Internal"},
                            "layout": {"kpi_columns": 2, "panel_numbers": True, "sources": False}}, "UAT", "EDW")
    man = handoff.prepare(1, 5, d)
    html = frontend.render_html(man, 1, 5).decode()
    assert "font-size:16.8px" in html and "Georgia" in html and "--bg:#F0F0F0" in html and ".kpi{border-radius:0}" in html and "Ops view" in html and "Internal" in html
    assert "Data sources" not in html and '"kpi_style": "accent"' in html and '"drill_path": ["REGION", "CHANNEL"]' in html and '"partial_last": true' in html
    x = frontend.render_xlsx(man)
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(x), read_only=True)
    assert wb.sheetnames[0] == "KPIs" and "Activations by region" in wb.sheetnames and wb.sheetnames[-1] == "Sources"
    ws = wb["Activations by region"]
    rows = list(ws.iter_rows(values_only=True))
    assert rows[0][:2] == ("REGION", "CHANNEL") and len(rows) >= 4
    from daa import browser
    if not browser.available():
        pytest.skip("no Chromium")
    qa = frontend.qa_render(html.encode())
    assert qa["checked"] and qa["ok"] and qa["drawn"] == qa["panels"] == 4 and qa["kpis"] == 2 and not qa["errors"]
    # the runtime: drill-through click regroups by the next level, filter state goes to the URL
    def fn(page):
        page.wait_for_function("window.__daaDashboardReady === true")
        page.wait_for_timeout(600)
        pt = page.evaluate("() => { const el = document.querySelector('#panel-p2 .chart'); const ch = echarts.getInstanceByDom(el); const [x, y] = ch.convertToPixel({seriesIndex: 0}, [0, 15000]); const r = el.getBoundingClientRect(); return [r.left + x, r.top + y]; }")
        page.mouse.click(pt[0], pt[1])
        page.wait_for_timeout(500)
        crumb = page.evaluate("() => document.querySelector('#panel-p2 .breadcrumb').innerText")
        labels = page.evaluate("() => echarts.getInstanceByDom(document.querySelector('#panel-p2 .chart')).getOption().xAxis[0].data")
        series = page.evaluate("() => echarts.getInstanceByDom(document.querySelector('#panel-p1 .chart')).getOption().series.map(s => s.name)")
        marks = page.evaluate("() => { const s = echarts.getInstanceByDom(document.querySelector('#panel-p1 .chart')).getOption().series[0]; return [(s.markLine && s.markLine.data || []).length, (s.markArea && s.markArea.data || []).length]; }")
        flag = page.evaluate("() => (document.querySelector('.kpi .kpi-flag') || {}).textContent")
        page.select_option("#filters select", ["NORTH"])
        page.wait_for_timeout(400)
        return {"crumb": crumb, "labels": labels, "series": series, "marks": marks, "flag": flag, "hash": page.evaluate("() => location.hash"), "numbered": page.evaluate("() => document.querySelectorAll('.panel-num').length"),
                "totals": page.evaluate("() => !!document.querySelector('#panel-p4 tr.totals')"), "heat": page.evaluate("() => document.querySelectorAll('#panel-p4 td.heat').length")}
    res = browser._run(fn, html, 1400, 900, timeout_ms=40000)
    assert "REGION = NORTH" in res["crumb"] and sorted(res["labels"]) == ["STORE", "WEB"] and "previous period" in res["series"] and res["marks"] == [1, 1]
    assert res["flag"] == "on track" and res["hash"].startswith("#s=") and res["numbered"] == 4 and res["totals"] and res["heat"] > 0


def test_mcp_feedback_and_build(cfg, monkeypatch):
    from daa import mcp_server
    monkeypatch.setenv("DAA_TARGET_ENV", "UAT"); monkeypatch.setenv("DAA_TARGET_DB", "EDW")
    monkeypatch.setenv("DAA_USER_ID", "1"); monkeypatch.setenv("DAA_CONVERSATION_ID", "5")
    server = mcp_server.build_server(cfg.target("UAT", "EDW"))
    tools_ = {t.name: t for t in server._tool_manager.list_tools()}
    assert "dashboard_feedback" in tools_
    call = lambda n, **kw: json.loads(tools_[n].fn(**kw))
    pl = call("plan_dashboard", spec=json.dumps(BASE))
    assert pl["handoff"]["ok"] and pl["annotations"] == {"p1": 2, "p2": 1} and pl["compare_panels"] == ["p1"] and pl["drill_paths"] == {"p2": ["REGION", "CHANNEL"]}
    fb = call("dashboard_feedback", dashboard_id=1, text="make it dark, drop the pie, add highlights, two per row, and sing a song")
    assert fb["version"] == 2 and fb["handoff"]["ok"] and sorted(o["op"] for o in fb["ops"]) == ["add_highlights", "auto_layout", "remove_panel", "set_theme"] and fb["unclear"] == ["sing a song"]
    assert any("removed" in x for x in fb["diff"]) and "NOT mapped" in fb["message"] and fb["theme"] == "dark"
    pv = call("dashboard_feedback", dashboard_id=1, text="undo", apply=False)
    assert pv["ops"] == [{"op": "undo"}] and "Preview" in pv["message"] and call("get_dashboard", dashboard_id=1)["version"] == 2
    b = call("build_dashboard", dashboard_id=1, formats="html,xlsx")
    assert b["ok"] and [f["kind"] for f in b["files"]] == ["html", "xlsx"] and b["highlights"] and b["window"] == "last 90 days" and "qa" in b
    b2 = call("dashboard_feedback", dashboard_id=1, text="go back to version 1")
    assert b2["version"] == 3
    b3 = call("build_dashboard", dashboard_id=1)
    assert b3["ok"] and any("highlights" in x for x in b3["what_changed"])
    g = call("get_dashboard", dashboard_id=1, compare_to=2)
    assert g["diff_from_v2"] and g["last_build"]["qa"] is not None
