"""The interactive lineage viewer (daa/render/lineage_view.py and its two assets), checked in a real browser."""
from __future__ import annotations

import json
import random
import re
import time
from pathlib import Path

import pytest

from daa.render import lineage_view

ASSETS = Path(lineage_view.__file__).parent / "assets"
SHOTS = Path("/tmp/claude-0/-home-user/5c30a4a3-b16d-5ec6-8969-17e53f92e0e9/scratchpad/lineage_view")
INF, SQL, SUP = "Informatica repository", "SQL/catalog lineage", "supplied"


@pytest.fixture(scope="module")
def chromium():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("Playwright is not installed")
    import glob
    import os
    pw = sync_playwright().start()
    br = None
    for exe in [None, "/opt/pw-browsers/chromium"] + glob.glob("/opt/pw-browsers/chromium-*/chrome-linux*/chrome") + ["/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome"]:
        if exe is not None and not (os.path.isfile(exe) and os.access(exe, os.X_OK)):
            continue
        try:
            br = pw.chromium.launch(args=["--no-sandbox"], **({"executable_path": exe} if exe else {}))
            break
        except Exception:  # noqa: BLE001
            continue
    if br is None:
        pw.stop()
        pytest.skip("Chromium is not available")
    yield br
    br.close()
    pw.stop()


def _node(name, schema="CHARTER", level=0, kind="table", origins=(INF,), **extra):
    return {"id": name, "name": name, "schema": schema, "level": level, "kind": kind, "origins": list(origins), "columns": None, **extra}


def _edge(source, target, origin=INF, n=1):
    job = {"how": "source instance", "folder": "EDW_CUSTOMER", "workflow": f"wf_{target.lower()}_daily", "worklet": None,
           "session": f"s_m_{target.lower()}_{n}", "mapping": f"m_{target.lower()}_{n}", "instance": f"SQ_{source}"}
    if origin != INF:
        job = {"how": "view definition" if origin == SQL else "stated in the request"}
    return {"source": source, "target": target, "origin": origin, **job}


# 12 objects: a branch (STG_CUSTOMER feeds two), merges (CUSTOMER_DIM, CUSTOMER_FACT, MART_REVENUE), a cycle (CUSTOMER_DIM <-> CUSTOMER_SNAP), all three origins
SAMPLE = {
    "title": "Lineage of CHARTER.CUSTOMER_DIM", "root": ["CUSTOMER_DIM"], "generated_at": "2026-11-26T10:00:00",
    "meta": {"repository": "INFAREP@ODS_ETL_CONTROL", "source": "snapshot of 26 Nov 2026 02:00", "env": "PROD", "connection": "SBEDW", "direction": "both", "depth": 2,
             "notes": ["Two mappings load CUSTOMER_DIM from STG_CUSTOMER."]},
    "nodes": [
        _node("SRC_CRM", schema="", level=-2, kind="external"),
        _node("SRC_BILLING", schema="", level=-2, kind="external"),
        _node("STG_CUSTOMER", schema="STAGE", level=-1, can_extend={"upstream": True, "downstream": False}),
        _node("STG_ACCOUNT", schema="STAGE", level=-1),
        _node("CUSTOMER_DIM", origins=(INF, SQL), comment="One row per customer",
              can_extend={"upstream": False, "downstream": True}) | {"columns": [
                  {"name": "CUSTOMER_KEY", "type": "NUMBER(18)", "nullable": False, "comment": "Surrogate key"},
                  {"name": "CUSTOMER_ID", "type": "VARCHAR2(30)", "nullable": False, "comment": "Billing system identifier"},
                  {"name": "SEGMENT_CD", "type": "VARCHAR2(8)", "nullable": True, "comment": "Marketing segment"},
                  {"name": "EFF_START_DT", "type": "DATE", "nullable": False, "comment": "First day this version applies"}]},
        _node("CUSTOMER_XREF", level=0, origins=(SQL,)),
        _node("CUSTOMER_SNAP", level=1, origins=(INF, SQL)),
        _node("CUSTOMER_FACT", level=1, origins=(INF, SQL)),
        _node("RPT_CHURN", schema="REPORTING", level=2, origins=(SQL,)),
        _node("MART_REVENUE", schema="REPORTING", level=2),
        _node("EXPORT_FEED", schema="", level=2, kind="external", origins=(SUP,)),
        _node("ORDER_FACT", level=1),
    ],
    "edges": [
        _edge("SRC_CRM", "STG_CUSTOMER"), _edge("SRC_BILLING", "STG_ACCOUNT"),
        _edge("STG_CUSTOMER", "CUSTOMER_DIM"), _edge("STG_CUSTOMER", "CUSTOMER_DIM", n=2), _edge("STG_ACCOUNT", "CUSTOMER_DIM", n=3),
        _edge("STG_CUSTOMER", "CUSTOMER_XREF", SQL), _edge("CUSTOMER_DIM", "CUSTOMER_FACT"), _edge("CUSTOMER_XREF", "CUSTOMER_FACT", SQL),
        _edge("CUSTOMER_DIM", "CUSTOMER_SNAP"), _edge("CUSTOMER_SNAP", "CUSTOMER_DIM", SQL),
        _edge("CUSTOMER_FACT", "RPT_CHURN", SQL), _edge("CUSTOMER_FACT", "MART_REVENUE"), _edge("CUSTOMER_FACT", "EXPORT_FEED", SUP),
        _edge("ORDER_FACT", "MART_REVENUE"),
    ],
    "cannot_tell": ["Field-level flow: which column feeds which column is not part of this view."],
}
PAIRS = {(e["source"], e["target"]) for e in SAMPLE["edges"]}


def _chain(start):
    """The transitive upstream and downstream set of one object, worked out here and not in the page."""
    out = {start}
    for a, b in ((0, 1), (1, 0)):
        todo = [start]
        while todo:
            v = todo.pop()
            for p in PAIRS:
                if p[a] == v and p[b] not in out:
                    out.add(p[b]); todo.append(p[b])
    return out


def _open(chromium, tmp_path, html, name="lineage.html", width=1440, height=900, **kw):
    f = tmp_path / name
    f.write_bytes(html)
    page = chromium.new_page(viewport={"width": width, "height": height}, **kw)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto(f.as_uri())
    page.wait_for_function('document.documentElement.getAttribute("data-lv-ready") === "1"', timeout=15000)
    return page, errors


def _classes(page):
    return page.evaluate("""() => { const o = {active: [], dim: [], picked: []};
        document.querySelectorAll('.lv-node').forEach(n => { const id = n.getAttribute('data-id');
            if (n.classList.contains('is-active')) o.active.push(id); if (n.classList.contains('is-dim')) o.dim.push(id); if (n.classList.contains('is-picked')) o.picked.push(id); });
        return o; }""")


# contrast ratio between the fill of one element and the fill of another, flattened over the page background
CONTRAST = """([a, b]) => { const c = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
    const px = (col, al, under) => { c.clearRect(0, 0, 1, 1); if (under) { c.globalAlpha = 1; c.fillStyle = under; c.fillRect(0, 0, 1, 1); } c.globalAlpha = al; c.fillStyle = col; c.fillRect(0, 0, 1, 1);
        c.globalAlpha = 1; const d = c.getImageData(0, 0, 1, 1).data; return 'rgb(' + d[0] + ',' + d[1] + ',' + d[2] + ')'; };
    const lum = s => { const v = s.match(/\\d+/g).map(Number).map(x => { x /= 255; return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); }); return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
    const page = getComputedStyle(document.body).backgroundColor, A = getComputedStyle(document.querySelector(a)), B = getComputedStyle(document.querySelector(b));
    const back = px(B.fill, parseFloat(B.fillOpacity), page), fore = px(A.fill, parseFloat(A.fillOpacity), back);
    const l1 = lum(fore), l2 = lum(back); return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05); }"""


def _bg(page):
    return page.evaluate("getComputedStyle(document.body).backgroundColor")


# ------------------------------------------------------------------------------------------------------------------ the file itself
def test_the_page_is_one_file_with_the_assets_verbatim_and_no_external_address():
    html = lineage_view.build_html(SAMPLE).decode("utf-8")
    js, css = (ASSETS / "lineage_view.js").read_text(encoding="utf-8"), (ASSETS / "lineage_view.css").read_text(encoding="utf-8")
    assert len(js) >= 400 and len(css) >= 400
    assert f"<style>{css}</style>" in html and f"<script>{js}</script>" in html
    m = re.search(r'<script type="application/json" id="lineage-data">(.*?)</script>', html, re.S)
    assert json.loads(m.group(1)) == json.loads(json.dumps(SAMPLE))
    outside = html[:m.start(1)] + html[m.end(1):]
    assert "http://" not in outside and "https://" not in outside and "//cdn" not in outside and "@import" not in outside
    low = (js + css).lower()
    assert not any(w in low for w in ("premium", "command center", "copilot", "purple", "violet", "#000;", "#000000"))


def test_data_cannot_close_the_script_element():
    nasty = {"title": "</script><script>window.pwned=1</script>", "nodes": [{"id": "A", "name": "</script><!-- x   y  "}], "edges": []}
    html = lineage_view.build_html(nasty).decode("utf-8")
    body = re.search(r'id="lineage-data">(.*?)</script>', html, re.S).group(1)
    assert "</" not in body and "<!--" not in body and " " not in body and " " not in body
    assert json.loads(body)["nodes"][0]["name"] == nasty["nodes"][0]["name"]
    assert "<title>&lt;/script&gt;" in html


# ------------------------------------------------------------------------------------------------------------------ in the browser
def test_the_graph_renders_and_a_click_lights_the_whole_chain(chromium, tmp_path):
    page, errors = _open(chromium, tmp_path, lineage_view.build_html(SAMPLE))
    assert page.locator(".lv-node").count() == 12
    assert page.locator(".lv-link").count() == len(PAIRS) == 13                           # two mappings on one pair are one link
    assert page.locator("#lv-counts").inner_text() == "12 objects, 13 links"
    assert "INFAREP@ODS_ETL_CONTROL" in page.locator("#lv-meta").inner_text() and "PROD" in page.locator("#lv-meta").inner_text()
    assert page.locator("#lv-graph").get_attribute("role") == "img" and "12 objects and 13 links" in page.locator("#lv-graph").get_attribute("aria-label")
    assert page.locator("#lv-link-table tbody tr").count() == len(SAMPLE["edges"])
    assert page.locator(".lv-node.is-root").count() == 1 and page.locator('.lv-node.is-root').get_attribute("data-id") == "CUSTOMER_DIM"
    assert page.locator("#lv-legend li").count() >= 3
    assert _classes(page) == {"active": [], "dim": [], "picked": []}
    # the layers follow the flow: every link that is not part of the cycle goes left to right
    xs = page.evaluate("() => { const o = {}; document.querySelectorAll('.lv-node').forEach(n => o[n.getAttribute('data-id')] = n.getBoundingClientRect().left); return o; }")
    assert all(xs[a] < xs[b] for a, b in PAIRS if {a, b} != {"CUSTOMER_DIM", "CUSTOMER_SNAP"})

    page.locator('.lv-node[data-id="CUSTOMER_XREF"]').click()
    want = _chain("CUSTOMER_XREF")
    assert want == {"CUSTOMER_XREF", "STG_CUSTOMER", "SRC_CRM", "CUSTOMER_FACT", "RPT_CHURN", "MART_REVENUE", "EXPORT_FEED"}
    got = _classes(page)
    assert set(got["active"]) == want and got["picked"] == ["CUSTOMER_XREF"]
    assert set(got["dim"]) == {n["id"] for n in SAMPLE["nodes"]} - want
    lit = page.evaluate("() => Array.from(document.querySelectorAll('.lv-link.is-active')).map(l => l.getAttribute('data-s') + '>' + l.getAttribute('data-t')).sort()")
    assert lit == sorted(f"{a}>{b}" for a, b in PAIRS if a in want and b in want and (a, b) != ("STG_CUSTOMER", "CUSTOMER_DIM") and "CUSTOMER_DIM" not in (a, b))
    page.wait_for_timeout(450)                                                            # the change of emphasis eases in
    dim = page.evaluate(CONTRAST, [".lv-node.is-dim .lv-n-name", ".lv-node.is-dim .lv-card"])
    lit_name = page.evaluate(CONTRAST, [".lv-node.is-active .lv-n-name", ".lv-node.is-active .lv-card"])
    assert 3.0 <= dim < lit_name and lit_name >= 4.5                                      # dimmed names are quieter but still legible
    page.keyboard.press("Escape")
    assert _classes(page) == {"active": [], "dim": [], "picked": []}

    # keyboard: Enter on a focused object does the same; a click on empty space clears
    page.locator('.lv-node[data-id="STG_ACCOUNT"]').focus()
    page.keyboard.press("Enter")
    assert set(_classes(page)["active"]) == _chain("STG_ACCOUNT")
    box = page.locator("#lv-graph").bounding_box()
    page.mouse.click(box["x"] + box["width"] - 12, box["y"] + 70)
    assert _classes(page)["active"] == []

    # a link: selected, and its jobs are listed
    page.evaluate("""() => document.querySelector('.lv-link[data-s="STG_CUSTOMER"][data-t="CUSTOMER_DIM"] .lv-glow').dispatchEvent(new MouseEvent('click', {bubbles: true}))""")
    assert page.locator(".lv-link.is-picked").count() == 1 and page.locator("#lv-details .lv-job").count() == 2
    text = page.locator("#lv-details").inner_text()
    assert "m_customer_dim_1" in text and "m_customer_dim_2" in text and "wf_customer_dim_daily" in text
    page.close()
    assert errors == []


def test_details_search_theme_and_downloads(chromium, tmp_path):
    page, errors = _open(chromium, tmp_path, lineage_view.build_html(SAMPLE))
    # theme: follows the system (light here), the toggle changes the page, dark is deep navy and never black
    light = _bg(page)
    assert light == "rgb(244, 247, 251)"
    page.locator("#lv-theme").click()
    dark = _bg(page)
    assert dark == "rgb(11, 23, 48)" and dark != light and dark != "rgb(0, 0, 0)"
    assert page.evaluate("getComputedStyle(document.querySelector('.lv-cf0')).stopColor") == "rgb(18, 35, 74)"        # the card is a clay gradient that starts at the surface colour
    assert "lv-clay-fill" in page.evaluate("getComputedStyle(document.querySelector('.lv-card')).fill")
    assert page.evaluate("localStorage.getItem('lineage-view-theme')") == "dark"
    page.locator("#lv-theme").click()
    assert _bg(page) == light

    # search selects an object
    page.locator("#lv-search").fill("customer_d")
    assert page.locator("#lv-results button").count() == 1
    page.keyboard.press("Enter")
    assert _classes(page)["picked"] == ["CUSTOMER_DIM"]
    assert page.evaluate("window.LineageView.state().selected") == {"type": "node", "id": "CUSTOMER_DIM"}

    # details: the column table, the jobs both ways, the note about going further
    d = page.locator("#lv-details")
    assert d.locator(".lv-name").inner_text() == "CUSTOMER_DIM"
    assert d.locator("table.lv-cols tbody tr").count() == 4
    assert [c.strip() for c in d.locator("table.lv-cols tbody tr").first.locator("td").all_inner_texts()] == ["CUSTOMER_KEY", "NUMBER(18)", "No", "Surrogate key"]
    text = d.inner_text()
    for piece in ("One row per customer", "Schema CHARTER", "INFAREP@ODS_ETL_CONTROL", "LOADED BY (4)", "READ BY (2)", "s_m_customer_dim_1", "EDW_CUSTOMER", "GO FURTHER", "Downstream: more objects read CUSTOMER_DIM"):
        assert piece in text, piece
    assert "Upstream: more objects feed" not in text
    page.evaluate("window.LineageView.select('ORDER_FACT')")
    assert "Column details were not collected for this object." in d.inner_text() and d.locator("table.lv-cols").count() == 0

    # the panel collapses; every control is a labelled button
    page.locator("#lv-panel-toggle").click()
    assert not page.locator("#lv-panel").is_visible()
    page.locator("#lv-panel-toggle").click()
    assert page.locator("#lv-panel").is_visible()
    assert page.evaluate("() => Array.from(document.querySelectorAll('.lv-tools button')).every(b => (b.textContent.trim().length > 1 || b.getAttribute('aria-label')))")
    page.locator("#lv-motion").click()
    assert page.locator("#lv-motion").inner_text() == "Motion: off" and page.evaluate("getComputedStyle(document.querySelector('.lv-flow')).animationName") == "none"
    assert page.evaluate("getComputedStyle(document.querySelector('.lv-arrow')).display") != "none"      # static arrows take over
    k = page.evaluate("window.LineageView.state().zoom")
    page.locator("#lv-zoom-in").click()
    assert page.evaluate("window.LineageView.state().zoom") > k

    # downloads are made in the page
    with page.expect_download() as dl:
        page.locator("#lv-dl-csv").click()
    rows = Path(dl.value.path()).read_text(encoding="utf-8-sig").splitlines()
    assert rows[0] == "source,target,origin,how,folder,workflow,session,mapping" and len(rows) == 1 + len(SAMPLE["edges"])
    assert rows[1] == "SRC_CRM,STG_CUSTOMER,Informatica repository,source instance,EDW_CUSTOMER,wf_stg_customer_daily,s_m_stg_customer_1,m_stg_customer_1"
    with page.expect_download() as dl:
        page.locator("#lv-dl-svg").click()
    svg = Path(dl.value.path()).read_text(encoding="utf-8")
    assert svg.startswith("<svg") and svg.count(' data-id="') == 12 and "--flow:#0076BC" in svg and "<style" in svg and "@keyframes" in svg
    with page.expect_download() as dl:
        page.locator("#lv-dl-png").click()
    png = Path(dl.value.path()).read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 20000
    w, h = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
    box = re.search(r'viewBox="\S+ \S+ (\d+) (\d+)"', svg)
    assert (w, h) == (3 * int(box.group(1)), 3 * int(box.group(2)))                        # rendered from the SVG at 3x
    with page.expect_download() as dl:                                                    # the page itself, for someone who opened it from an email
        page.locator("#lv-dl-page").click()
    saved = Path(dl.value.path()).read_bytes()
    assert (ASSETS / "lineage_view.js").read_bytes() in saved and (ASSETS / "lineage_view.css").read_bytes() in saved
    again, errors3 = _open(chromium, tmp_path, saved, name="saved.html")
    assert again.locator(".lv-node").count() == 12 and again.locator(".lv-link").count() == 13 and again.locator(".lv-head").count() == 1
    again.close()
    assert errors3 == []
    page.close()
    assert errors == []


def test_dark_and_reduced_motion_follow_the_system_and_small_screens_get_a_sheet(chromium, tmp_path):
    page, errors = _open(chromium, tmp_path, lineage_view.build_html(SAMPLE), color_scheme="dark", reduced_motion="reduce")
    assert _bg(page) == "rgb(11, 23, 48)"
    assert page.locator("#lv-motion").inner_text() == "Motion: off"
    assert page.evaluate("getComputedStyle(document.querySelector('.lv-flow')).animationName") == "none"
    page.close()
    page, errors2 = _open(chromium, tmp_path, lineage_view.build_html(SAMPLE), width=390, height=844)
    assert not page.locator("#lv-panel").is_visible()
    page.evaluate("window.LineageView.select('CUSTOMER_DIM')")
    panel, stage = page.locator("#lv-panel").bounding_box(), page.locator(".lv-stage").bounding_box()
    assert panel["width"] == 390 and panel["y"] >= stage["y"] + 100 and page.evaluate("document.documentElement.scrollWidth") <= 390
    page.close()
    assert errors == [] and errors2 == []


def test_no_links_says_so(chromium, tmp_path):
    page, errors = _open(chromium, tmp_path, lineage_view.build_html({"title": "Lineage of X", "nodes": [_node("X"), _node("Y", level=1)], "edges": []}))
    assert page.locator(".lv-node").count() == 2 and page.locator(".lv-link").count() == 0
    assert page.locator("#lv-empty").inner_text() == "No links were found between these objects, so there is no flow to draw."
    xs = page.evaluate("() => Array.from(document.querySelectorAll('.lv-node')).map(n => n.getBoundingClientRect().left)")
    assert xs[0] < xs[1]                                                                  # with no links the given level places the objects
    page.close()
    page, errors2 = _open(chromium, tmp_path, lineage_view.build_html({"nodes": [], "edges": []}))
    assert "no objects" in page.locator("#lv-empty").inner_text()
    page.close()
    assert errors == [] and errors2 == []


def test_the_page_survives_the_credential_scrub(chromium, tmp_path):
    from app.security import files
    html = files.scrub_bytes("html", lineage_view.build_html(SAMPLE), "file")
    text = html.decode("utf-8")
    assert (ASSETS / "lineage_view.js").read_text(encoding="utf-8") in text and (ASSETS / "lineage_view.css").read_text(encoding="utf-8") in text
    assert "Content-Security-Policy" in text and "spectrum-shipped" not in text
    page, errors = _open(chromium, tmp_path, html)
    assert page.locator(".lv-node").count() == 12 and page.locator(".lv-link").count() == 13
    page.locator('.lv-node[data-id="CUSTOMER_XREF"]').click()
    assert set(_classes(page)["active"]) == _chain("CUSTOMER_XREF")
    page.locator("#lv-theme").click()
    assert _bg(page) == "rgb(11, 23, 48)"
    with page.expect_download() as dl:                                                    # the no-network policy still allows the picture to be made
        page.locator("#lv-dl-png").click()
    assert Path(dl.value.path()).read_bytes()[:4] == b"\x89PNG"
    page.close()
    assert errors == []


def test_three_hundred_objects_render_quickly(chromium, tmp_path):
    rnd = random.Random(7)
    names = [f"T_{i:03d}" for i in range(300)]
    edges, seen = [], set()
    while len(edges) < 800:
        a, b = rnd.sample(range(300), 2)
        if len(edges) >= 20 and a > b:                                                    # mostly forward, with twenty links that may close loops
            a, b = b, a
        if (a, b) in seen:
            continue
        seen.add((a, b))
        edges.append(_edge(names[a], names[b], rnd.choice([INF, INF, SQL, SUP])))
    big = {"title": "Lineage of a large estate", "root": ["T_150"], "nodes": [_node(n, schema=f"S{i % 7}") for i, n in enumerate(names)], "edges": edges,
           "meta": {"draw_all": True}}                                                    # the drawing engine itself: over 150 objects a page otherwise opens on a slice (next test)
    html = lineage_view.build_html(big)
    f = tmp_path / "big.html"
    f.write_bytes(html)
    page = chromium.new_page(viewport={"width": 1440, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    t0 = time.monotonic()
    page.goto(f.as_uri())
    page.wait_for_function('document.documentElement.getAttribute("data-lv-ready") === "1"', timeout=15000)
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")      # painted, not only built
    took = time.monotonic() - t0
    assert page.locator(".lv-node").count() == 300 and page.locator(".lv-link").count() == 800
    assert took < 3.0, took
    t1 = time.monotonic()
    page.locator('.lv-node[data-id="T_150"]').dispatch_event("click")
    assert "T_150" in page.evaluate("window.LineageView.state().active")
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    assert time.monotonic() - t1 < 1.5
    in_view = page.evaluate("""() => { const s = document.querySelector('.lv-stage').getBoundingClientRect();
        return Array.from(document.querySelectorAll('.lv-node')).every(n => { const r = n.getBoundingClientRect(); return r.left >= s.left - 1 && r.right <= s.right + 1 && r.top >= s.top - 1 && r.bottom <= s.bottom + 1; }); }""")
    assert in_view                                                                        # the whole graph is fitted in view
    page.close()
    assert errors == []


# ------------------------------------------------------------------------------------------------------------------ the downloads keep the look
SVG_FACTS = """() => { const bg = document.querySelector('.lv-x-bg'), flow = document.querySelector('.lv-link.is-active .lv-flow') || document.querySelector('.lv-flow');
    return {animations: document.getAnimations().length, running: document.getAnimations().filter(a => a.playState === 'running').length,
            bg: getComputedStyle(bg).fill, bgBox: [bg.getBoundingClientRect().width, bg.getBoundingClientRect().height], doc: [document.documentElement.getBoundingClientRect().width, document.documentElement.getBoundingClientRect().height],
            flowName: getComputedStyle(flow).animationName, flowOpacity: getComputedStyle(flow).opacity, arrow: getComputedStyle(document.querySelector('.lv-arrow')).display,
            filter: getComputedStyle(document.querySelector('.lv-node.is-picked .lv-halo')).filter, scripts: document.querySelectorAll('script').length,
            names: Array.from(document.querySelectorAll('.lv-n-name')).map(t => t.textContent),
            active: Array.from(document.querySelectorAll('.lv-node.is-active')).map(n => n.getAttribute('data-id')), dim: document.querySelectorAll('.lv-node.is-dim').length,
            minFont: Math.min(...Array.from(document.querySelectorAll('text')).map(t => parseFloat(getComputedStyle(t).fontSize)))}; }"""


def _svg_page(chromium, tmp_path, data, name, **kw):
    f = tmp_path / name
    f.write_bytes(data)
    m = re.search(rb'<svg[^>]* width="(\d+)" height="(\d+)"', data)
    page = chromium.new_page(viewport={"width": int(m.group(1)), "height": int(m.group(2))}, **kw)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f.as_uri())
    page.wait_for_timeout(300)
    return page, errors


@pytest.mark.parametrize("scheme,bg", [("light", "rgb(244, 247, 251)"), ("dark", "rgb(11, 23, 48)")])
def test_the_svg_download_stands_alone_and_keeps_moving(chromium, tmp_path, scheme, bg):
    from app.security import files
    page, errors = _open(chromium, tmp_path, lineage_view.build_html(SAMPLE), color_scheme=scheme)
    page.locator('.lv-node[data-id="CUSTOMER_XREF"]').click()
    svg = page.evaluate("window.LineageView.svgText()")
    page.close()
    assert "@keyframes" in svg and "<filter" in svg and "feGaussianBlur" in svg and "lv-glow" in svg and "prefers-reduced-motion" in svg
    assert "<script" not in svg and "href=" not in svg and "url(http" not in svg and "@import" not in svg
    assert svg.count("http") == 1 and 'xmlns="http://www.w3.org/2000/svg"' in svg                # the namespace is the only address in the file
    for piece in ("Lineage of CHARTER.CUSTOMER_DIM", "12 objects, 13 links", "Repository INFAREP@ODS_ETL_CONTROL", "snapshot of 26 Nov 2026 02:00", "Environment PROD", "Connection SBEDW",
                  "WHERE A LINK CAME FROM", "Informatica repository (solid line)", "SQL/catalog lineage (thick line)", "Supplied (dotted line)", "Root object", "ROOT", "2 up \u00b7 4 down"):
        assert piece in svg, piece
    assert all(f">{n['name']}</text>" in svg for n in SAMPLE["nodes"])

    alone, errors2 = _svg_page(chromium, tmp_path, svg.encode("utf-8"), "alone.svg")
    facts = alone.evaluate(SVG_FACTS)
    alone.close()
    assert facts["animations"] > 0 and facts["running"] > 0 and facts["flowName"] == "lv-run28" and facts["flowOpacity"] == "1" and facts["arrow"] == "none"
    assert facts["bg"] == bg and facts["bg"] != "rgb(0, 0, 0)" and facts["bgBox"] == facts["doc"]                # a solid page in the theme that was on screen
    assert "lv-soft" in facts["filter"] and facts["scripts"] == 0 and facts["minFont"] >= 11
    assert sorted(facts["names"]) == sorted(n["name"] for n in SAMPLE["nodes"])
    assert set(facts["active"]) == _chain("CUSTOMER_XREF") and facts["dim"] == 12 - len(_chain("CUSTOMER_XREF"))       # the selection is kept

    still, errors3 = _svg_page(chromium, tmp_path, svg.encode("utf-8"), "still.svg", reduced_motion="reduce")
    quiet = still.evaluate(SVG_FACTS)
    still.close()
    assert quiet["running"] == 0 and quiet["flowName"] == "none" and quiet["arrow"] != "none"                    # less motion asked for: arrows instead

    scrubbed = files.scrub_bytes("svg", svg.encode("utf-8"), "file")                                             # what the app does to an SVG it stores
    assert scrubbed == svg.encode("utf-8")                                                                       # the scrub leaves this file as it is
    after, errors4 = _svg_page(chromium, tmp_path, scrubbed, "scrubbed.svg")
    assert after.evaluate(SVG_FACTS)["running"] > 0
    after.close()
    assert errors == [] and errors2 == [] and errors3 == [] and errors4 == []


@pytest.mark.parametrize("scheme,rgb", [("light", [244, 247, 251]), ("dark", [11, 23, 48])])
def test_the_png_is_the_same_picture_at_three_times(chromium, tmp_path, scheme, rgb):
    page, errors = _open(chromium, tmp_path, lineage_view.build_html(SAMPLE), color_scheme=scheme)
    page.locator('.lv-node[data-id="CUSTOMER_XREF"]').click()
    got = page.evaluate("""() => new Promise(res => window.LineageView.pngDataUrl((url, w, h, scale) => { const img = new Image();
        img.onload = () => { const c = document.createElement('canvas'); c.width = img.naturalWidth; c.height = img.naturalHeight; const x = c.getContext('2d'); x.drawImage(img, 0, 0);
            const at = (px, py) => Array.from(x.getImageData(px, py, 1, 1).data); const all = x.getImageData(0, 0, c.width, c.height).data; let other = 0;
            for (let i = 0; i < all.length; i += 4 * 97) { if (all[i] !== all[0] || all[i + 1] !== all[1] || all[i + 2] !== all[2]) other++; }
            res({ok: url.startsWith('data:image/png;base64,'), w, h, scale, iw: img.naturalWidth, ih: img.naturalHeight, corners: [at(0, 0), at(c.width - 1, 0), at(0, c.height - 1), at(c.width - 1, c.height - 1)], other}); };
        img.src = url; }))""")
    size = re.search(r'<svg[^>]* width="(\d+)" height="(\d+)"', page.evaluate("window.LineageView.svgText()"))
    page.close()
    assert got["ok"] and got["scale"] == 3 and (got["iw"], got["ih"]) == (got["w"], got["h"]) == (3 * int(size.group(1)), 3 * int(size.group(2)))
    assert got["corners"] == [rgb + [255]] * 4                                            # the theme background, opaque, in every corner
    assert got["other"] > 2000                                                            # and a drawing on it, not an empty sheet
    assert errors == []


def test_text_is_never_small_and_a_small_graph_uses_the_space(chromium, tmp_path):
    page, errors = _open(chromium, tmp_path, lineage_view.build_html(SAMPLE), width=1920, height=1080)
    k = page.evaluate("window.LineageView.state().zoom")
    assert 1.0 < k <= 1.6                                                                 # scaled up, within reason
    box = page.evaluate("""() => { const s = document.querySelector('.lv-stage').getBoundingClientRect(); let l = 1e9, r = -1e9;
        document.querySelectorAll('.lv-node').forEach(n => { const b = n.getBoundingClientRect(); l = Math.min(l, b.left); r = Math.max(r, b.right); }); return [l - s.left, s.right - r]; }""")
    assert abs(box[0] - box[1]) < 4                                                        # centred
    for sel in ("CUSTOMER_DIM", None):
        if sel:
            page.evaluate(f"window.LineageView.select('{sel}')")
        small = page.evaluate("""() => { const out = []; document.querySelectorAll('body *').forEach(e => {
            const own = Array.from(e.childNodes).some(n => n.nodeType === 3 && n.textContent.trim()); if (!own || e.closest('script,style,noscript')) return;
            const f = parseFloat(getComputedStyle(e).fontSize); if (f < 11) out.push(e.tagName + '.' + (e.getAttribute('class') || '') + ' ' + f); }); return out; }""")
        assert small == []
    # a name too long for a card is cut on the card only: the full name is in its tooltip and its label
    page.close()
    long = "CUSTOMER_ACCOUNT_SERVICE_AGREEMENT_HISTORY_SNAPSHOT_DAILY"
    page, errors2 = _open(chromium, tmp_path, lineage_view.build_html({"nodes": [_node(long), _node("B")], "edges": [_edge(long, "B")]}), name="long.html")
    node = page.locator(f'.lv-node[data-id="{long}"]')
    assert node.locator(".lv-n-name").text_content().endswith("\u2026") and long in node.locator("title").text_content() and long in node.get_attribute("aria-label")
    page.close()
    page, errors3 = _open(chromium, tmp_path, lineage_view.build_html(SAMPLE))                # the usual laptop width, details open
    assert page.evaluate("window.LineageView.state().zoom") > 0.75
    page.close()
    assert errors == [] and errors2 == [] and errors3 == []


# ------------------------------------------------------------------------------------------------------------------ pictures for review
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_screenshots_for_review(chromium, tmp_path, scheme):
    SHOTS.mkdir(parents=True, exist_ok=True)
    page, errors = _open(chromium, tmp_path, lineage_view.build_html(SAMPLE), device_scale_factor=2, color_scheme=scheme)
    page.locator('.lv-node[data-id="CUSTOMER_FACT"]').click()
    page.wait_for_timeout(1900)
    out = SHOTS / f"lineage_{scheme}.png"
    page.screenshot(path=str(out))
    svg = page.evaluate("window.LineageView.svgText()").encode("utf-8")                   # the SVG download, opened on its own
    page.close()
    alone, errors2 = _svg_page(chromium, tmp_path, svg, "alone.svg", device_scale_factor=2)
    alone.wait_for_timeout(400)
    out2 = SHOTS / f"lineage_svg_{scheme}.png"
    alone.screenshot(path=str(out2))
    alone.close()
    (SHOTS / f"lineage_export_{scheme}.svg").write_bytes(svg)
    assert errors == [] and errors2 == [] and out.stat().st_size > 30000 and out2.stat().st_size > 30000


# ------------------------------------------------------------------------------------------------------------------ mini-map, role colours, load logic
MM_VIEW = "() => { const r = document.querySelector('.lv-mm-view'); return ['x', 'y', 'width', 'height'].map(a => parseFloat(r.getAttribute(a))); }"


def test_the_minimap_follows_the_view_and_moves_it(chromium, tmp_path):
    page, errors = _open(chromium, tmp_path, lineage_view.build_html(SAMPLE))
    mm = page.locator(".lv-minimap")
    assert mm.is_visible() and mm.get_attribute("aria-hidden") == "true" and mm.get_attribute("tabindex") is None
    assert page.locator(".lv-minimap rect.lv-mm-node").count() == 12 and page.locator(".lv-minimap .lv-mm-view").count() == 1
    assert page.evaluate("window.LineageView.state().minimap") is True
    box, stage = mm.bounding_box(), page.locator(".lv-stage").bounding_box()
    assert 190 <= box["width"] <= 210 and 120 <= box["height"] <= 140                       # a small box in the bottom right corner of the stage
    assert abs(stage["x"] + stage["width"] - box["x"] - box["width"] - 14) < 2 and abs(stage["y"] + stage["height"] - box["y"] - box["height"] - 14) < 2
    hit = page.evaluate("""() => { const m = document.querySelector('.lv-minimap').getBoundingClientRect();
        return Array.from(document.querySelectorAll('.lv-node')).filter(n => { const r = n.getBoundingClientRect(); return r.right > m.left && r.bottom > m.top; }).length; }""")
    assert hit == 0                                                                        # the fitted graph is not under the map
    # the map is the graph in small: the same relative places, and the frame is the part in view
    same = page.evaluate("""() => { const ids = Array.from(document.querySelectorAll('.lv-node')).sort((a, b) => a.getAttribute('data-node') - b.getAttribute('data-node'));
        const big = ids.map(n => n.getBoundingClientRect()), small = Array.from(document.querySelectorAll('.lv-mm-node')).map(n => n.getBoundingClientRect());
        const k = (small[5].left - small[0].left) / (big[5].left - big[0].left); return big.every((b, i) => Math.abs((small[i].left - small[0].left) - (b.left - big[0].left) * k) < 1.5 && Math.abs((small[i].top - small[0].top) - (b.top - big[0].top) * k) < 1.5); }""")
    assert same
    before = page.evaluate(MM_VIEW)
    page.evaluate("window.LineageView.zoomBy(2)")
    zoomed = page.evaluate(MM_VIEW)
    assert zoomed != before and abs(zoomed[2] - before[2] / 2) < 1 and abs(zoomed[3] - before[3] / 2) < 1      # twice as close: a frame half the size
    page.mouse.move(stage["x"] + 300, stage["y"] + 300)                                    # a drag on the graph moves the frame the other way
    page.mouse.down(); page.mouse.move(stage["x"] + 380, stage["y"] + 300, steps=4); page.mouse.up()
    panned = page.evaluate(MM_VIEW)
    assert panned[0] < zoomed[0] and panned[2:] == zoomed[2:]
    # a click in the map centres the main view on that point
    v0 = page.evaluate("window.LineageView.state().view")
    assert set(v0) == {"x", "y", "k"} and v0["k"] == page.evaluate("window.LineageView.state().zoom")
    first = page.locator(".lv-mm-node").first.bounding_box()
    page.mouse.click(first["x"] + first["width"] / 2, first["y"] + first["height"] / 2)
    v1 = page.evaluate("window.LineageView.state().view")
    assert v1["k"] == v0["k"] and (v1["x"], v1["y"]) != (v0["x"], v0["y"])
    centre = page.evaluate("""() => { const n = document.querySelector('.lv-node[data-node="0"]').getBoundingClientRect(), s = document.querySelector('.lv-stage').getBoundingClientRect();
        return [n.left + n.width / 2 - s.left - s.width / 2, n.top + n.height / 2 - s.top - s.height / 2]; }""")
    assert abs(centre[0]) < 12 and abs(centre[1]) < 12
    assert _classes(page)["picked"] == []                                                  # a click in the map selects nothing
    page.mouse.move(box["x"] + 150, box["y"] + 60)                                         # and a drag keeps moving it
    page.mouse.down()
    v2 = page.evaluate("window.LineageView.state().view")
    page.mouse.move(box["x"] + 100, box["y"] + 60, steps=3)
    page.mouse.up()
    v3 = page.evaluate("window.LineageView.state().view")
    assert v2 != v1 and v3["x"] > v2["x"] + 50 and abs(v3["y"] - v2["y"]) < 1e-6 and v3["k"] == v0["k"]      # the point under the pointer moved left, so the graph moved right
    page.mouse.move(box["x"] + 60, box["y"] + 60)                                          # let go: the map no longer follows the pointer
    assert page.evaluate("window.LineageView.state().view") == v3
    page.evaluate("window.LineageView.fit()")
    assert page.evaluate(MM_VIEW) == before
    page.set_viewport_size({"width": 1200, "height": 760})                                 # the window changes: the frame follows
    page.wait_for_timeout(150)
    assert page.evaluate(MM_VIEW) != before and mm.is_visible()
    page.close()

    page, errors2 = _open(chromium, tmp_path, lineage_view.build_html(SAMPLE), width=390, height=844)
    assert not page.locator(".lv-minimap").is_visible() and page.evaluate("window.LineageView.state().minimap") is False
    page.close()
    f = tmp_path / "embed.html"
    f.write_bytes(lineage_view.build_html(SAMPLE))
    page = chromium.new_page(viewport={"width": 1000, "height": 700})
    errors3 = []
    page.on("pageerror", lambda e: errors3.append(str(e)))
    page.goto(f.as_uri() + "#embed")
    page.wait_for_function('document.documentElement.getAttribute("data-lv-ready") === "1"', timeout=15000)
    assert page.evaluate("document.documentElement.getAttribute('data-embed')") == "1"
    assert not page.locator(".lv-minimap").is_visible() and page.evaluate("window.LineageView.state().minimap") is False
    page.emulate_media(media="print")
    page.close()
    page, errors4 = _open(chromium, tmp_path, lineage_view.build_html(SAMPLE))
    page.emulate_media(media="print")
    assert not page.locator(".lv-minimap").is_visible()
    page.close()
    few = {"root": ["C"], "nodes": [_node(n, level=i - 2) for i, n in enumerate("ABCDE")], "edges": [_edge(a, b) for a, b in zip("ABCD", "BCDE")]}
    page, errors5 = _open(chromium, tmp_path, lineage_view.build_html(few), name="few.html")
    assert page.locator(".lv-node").count() == 5 and page.locator(".lv-minimap").count() == 0 and page.evaluate("window.LineageView.state().minimap") is False
    page.close()
    assert errors == [] and errors2 == [] and errors3 == [] and errors4 == [] and errors5 == []


def _rgb(text):
    return [int(v) for v in re.findall(r"\d+", text)[:3]]


def _hue(rgb):
    import colorsys
    return colorsys.rgb_to_hsv(*[v / 255 for v in rgb])[0] * 360


def _ratio(a, b):
    def lum(c):
        v = [x / 255 for x in c]
        v = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in v]
        return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]
    la, lb = lum(a), lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


ROLE_FACTS = """() => { const cs = s => getComputedStyle(document.querySelector(s)), v = n => { const d = document.createElement('i'); d.style.color = 'var(' + n + ')'; document.body.appendChild(d); const c = getComputedStyle(d).color; d.remove(); return c; };
    const node = id => '.lv-node[data-id="' + id + '"] ', link = (s, t) => '.lv-link[data-s="' + s + '"][data-t="' + t + '"] ';
    const o = {stripe: {}, port: {}, card: {}, tint: {}, map: {}, link: {}, dash: {}, width: {}, cls: {}};
    for (const [role, id] of [['up', 'STG_ACCOUNT'], ['root', 'CUSTOMER_DIM'], ['down', 'CUSTOMER_FACT'], ['ext', 'SRC_CRM'], ['none', 'CUSTOMER_XREF']]) {
        o.stripe[role] = cs(node(id) + '.lv-stripe').fill; o.port[role] = cs(node(id) + '.lv-port').stroke; o.card[role] = cs(node(id) + '.lv-card').fill;
        o.cls[role] = document.querySelector(node(id)).getAttribute('class'); o.map[role] = cs('.lv-mm-node.lv-mm-' + role).fill; }
    for (const r of ['up', 'down', 'root']) o.tint[r] = getComputedStyle(document.querySelector('#lv-clay-fill-' + r + ' stop:last-child')).stopColor;
    for (const [k, s, t] of [['up', 'STG_ACCOUNT', 'CUSTOMER_DIM'], ['down', 'CUSTOMER_FACT', 'MART_REVENUE'], ['upsql', 'STG_CUSTOMER', 'CUSTOMER_XREF'], ['downsql', 'CUSTOMER_FACT', 'RPT_CHURN'], ['downsup', 'CUSTOMER_FACT', 'EXPORT_FEED']]) {
        const b = cs(link(s, t) + '.lv-base'); o.link[k] = b.stroke; o.dash[k] = b.strokeDasharray; o.width[k] = b.strokeWidth; }
    o.vars = {}; for (const n of ['--up', '--down', '--accent', '--grey', '--ink', '--muted', '--surface', '--up-tint', '--down-tint', '--root-tint']) o.vars[n] = v(n);
    o.stripeBox = (() => { const s = document.querySelector(node('STG_ACCOUNT') + '.lv-stripe'), c = document.querySelector(node('STG_ACCOUNT') + '.lv-card'); return [s.getAttribute('width'), s.getAttribute('rx'), s.getBBox().x - c.getBBox().x]; })();
    o.legend = Array.from(document.querySelectorAll('#lv-legend li')).map(l => l.textContent.trim());
    return o; }"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_colour_says_which_side_of_the_root_an_object_is_on(chromium, tmp_path, scheme):
    page, errors = _open(chromium, tmp_path, lineage_view.build_html(SAMPLE), color_scheme=scheme)
    f = page.evaluate(ROLE_FACTS)
    up, root, down = f["stripe"]["up"], f["stripe"]["root"], f["stripe"]["down"]
    assert len({up, root, down}) == 3 and f["stripe"]["ext"] == f["vars"]["--grey"] == f["stripe"]["none"]      # three roles, three colours; outside the schemas stays grey
    assert (up, root, down) == (f["vars"]["--up"], f["vars"]["--accent"], f["vars"]["--down"])
    assert f["stripeBox"] == ["5", "2.5", 5]                                               # a 5px rounded stripe on the left edge of the card
    for role in ("up", "root", "down", "ext", "none"):
        rgb = _rgb(f["stripe"][role])
        assert not 250 <= _hue(rgb) <= 320 and max(rgb) > 60, (role, rgb)                   # no purple, no black
        assert f["port"][role] == f["stripe"][role] == f["map"][role]                      # the port dots and the mini-map carry the same colour
        assert f"lv-r-{role}" in f["cls"][role]
    assert abs(_hue(_rgb(up)) - _hue(_rgb(down))) > 30 and abs(_hue(_rgb(up)) - _hue(_rgb(root))) > 60
    assert all(f"lv-clay-fill-{r}" in f["card"][r] for r in ("up", "down", "root")) and "lv-clay-fill" in f["card"]["ext"] and "fill-" not in f["card"]["ext"]
    for r in ("up", "down", "root"):                                                       # the tint is light: the text on the card keeps its contrast
        tint = _rgb(f["tint"][r])
        assert f["tint"][r] == f["vars"][f"--{r}-tint"] and not 250 <= _hue(tint) <= 320 and max(tint) > 40
        assert _ratio(_rgb(f["vars"]["--ink"]), tint) >= 7 and _ratio(_rgb(f["vars"]["--muted"]), tint) >= 4.5, r
        assert _ratio(tint, _rgb(f["vars"]["--surface"])) < 1.35                             # a tint, not a fill
    # links: the colour is the side, the stroke is still the origin
    assert f["link"]["up"] == f["link"]["upsql"] == up and f["link"]["down"] == f["link"]["downsql"] == f["link"]["downsup"] == down
    assert f["dash"]["up"] == "none" and f["dash"]["downsql"] == "none" and f["dash"]["downsup"] != "none"
    assert f["width"]["upsql"] == f["width"]["downsql"] == "4.2px" and f["width"]["up"] == "1.8px" and f["width"]["downsup"] == "2.6px"
    assert any(t.startswith("Upstream of the root") for t in f["legend"]) and any(t.startswith("Downstream of the root") for t in f["legend"])
    assert any(t.startswith("Informatica repository") for t in f["legend"]) and any(t.startswith("Root object") for t in f["legend"])

    # selection still reads on top of the colours: the picked object is ringed in orange, its chain keeps its role colours, the rest fades
    page.locator('.lv-node[data-id="STG_ACCOUNT"]').click()
    page.wait_for_timeout(450)
    sel = page.evaluate("""() => { const cs = s => getComputedStyle(document.querySelector(s)), n = id => '.lv-node[data-id="' + id + '"] ';
        return {picked: cs(n('STG_ACCOUNT') + '.lv-card').stroke, pickedW: cs(n('STG_ACCOUNT') + '.lv-card').strokeWidth, halo: cs(n('STG_ACCOUNT') + '.lv-halo').strokeOpacity,
                active: cs(n('CUSTOMER_FACT') + '.lv-card').stroke, activePort: cs(n('CUSTOMER_FACT') + '.lv-port').fill, idlePort: cs(n('STG_CUSTOMER') + '.lv-port').fill,
                dimStripe: cs(n('STG_CUSTOMER') + '.lv-stripe').fillOpacity, litStripe: cs(n('CUSTOMER_FACT') + '.lv-stripe').fillOpacity, dimCard: cs(n('STG_CUSTOMER') + '.lv-card').fillOpacity}; }""")
    assert sel["picked"] == f["vars"]["--accent"] and sel["pickedW"] == "2.4px" and float(sel["halo"]) >= 0.3
    assert sel["active"] == down == sel["activePort"] and sel["idlePort"] == f["vars"]["--surface"]
    assert float(sel["dimStripe"]) <= 0.4 < float(sel["litStripe"]) and float(sel["dimCard"]) < 1
    assert page.evaluate(CONTRAST, [".lv-node.is-active .lv-n-name", ".lv-node.is-active .lv-card"]) >= 4.5

    svg = page.evaluate("window.LineageView.svgText()")
    for piece in ("lv-r-up", "lv-r-down", "lv-r-root", "lv-r-ext", "lv-s-up", "lv-s-down", "lv-stripe", 'id="lv-clay-fill-up"', 'id="lv-clay-fill-down"', 'id="lv-clay-fill-root"',
                  "--up:", "--down:", "--up-tint:", "--down-tint:", "--root-tint:", ".lv-svg .lv-node.lv-r-up", ".lv-svg .lv-link.lv-s-down", "Upstream of the root", "Downstream of the root", "lv-x-k-up", "lv-x-k-down"):
        assert piece in svg, piece
    assert "lv-minimap" not in svg and "lv-mm-" not in svg
    page.close()
    alone, errors2 = _svg_page(chromium, tmp_path, svg.encode("utf-8"), "roles.svg", color_scheme=scheme)
    kept = alone.evaluate("""() => { const cs = s => getComputedStyle(document.querySelector(s)), n = id => '.lv-node[data-id="' + id + '"] ';
        return [cs(n('STG_ACCOUNT') + '.lv-stripe').fill, cs(n('CUSTOMER_DIM') + '.lv-stripe').fill, cs(n('CUSTOMER_FACT') + '.lv-stripe').fill, cs(n('CUSTOMER_FACT') + '.lv-card').fill,
                cs('.lv-link[data-s="CUSTOMER_FACT"][data-t="MART_REVENUE"] .lv-base').stroke]; }""")
    alone.close()
    assert kept[:3] == [up, root, down] and "lv-clay-fill-down" in kept[3] and kept[4] == down     # the download carries the colours with it
    assert errors == [] and errors2 == []


def test_a_png_of_the_graph_has_the_role_colours_in_it(chromium, tmp_path):
    page, errors = _open(chromium, tmp_path, lineage_view.build_html(SAMPLE))
    want = page.evaluate("() => ['--up', '--down', '--accent'].map(n => getComputedStyle(document.documentElement).getPropertyValue(n).trim())")
    found = page.evaluate("""(want) => new Promise(res => window.LineageView.pngDataUrl(url => { const img = new Image();
        img.onload = () => { const c = document.createElement('canvas'); c.width = img.naturalWidth; c.height = img.naturalHeight; const x = c.getContext('2d', {willReadFrequently: true}); x.drawImage(img, 0, 0);
            const d = x.getImageData(0, 0, c.width, c.height).data, rgb = want.map(h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16))), n = [0, 0, 0];
            for (let i = 0; i < d.length; i += 4) { for (let j = 0; j < 3; j++) { if (Math.abs(d[i] - rgb[j][0]) + Math.abs(d[i + 1] - rgb[j][1]) + Math.abs(d[i + 2] - rgb[j][2]) < 6) n[j]++; } }
            res(n); };
        img.src = url; }))""", want)
    page.close()
    assert all(n > 400 for n in found), found                                              # stripes of all three colours are painted in the picture
    assert errors == []


SQL_TEXT = "SELECT c.CUSTOMER_ID, c.SEGMENT_CD\nFROM STAGE.STG_CUSTOMER c\nWHERE c.LOAD_DT < SYSDATE AND c.NAME <> '<b>x</b>' AND c.FLAG = '&amp;'"
LOGIC = [{"mapping": "m_customer_dim_1", "folder": "EDW_CUSTOMER", "instance": "SQ_STG_CUSTOMER", "kind": "Sql Query", "sql": SQL_TEXT},
         {"mapping": "m_customer_dim_1", "folder": None, "instance": "LKP_SEGMENT", "kind": "Lookup Sql Override", "sql": "SELECT SEGMENT_CD FROM REF.SEGMENT -- " + "long " * 80},
         {"mapping": "m_customer_dim_2", "instance": "EXP_DATES", "kind": "Expression", "sql": "IIF(ISNULL(EFF_START_DT), SYSDATE, EFF_START_DT)\n" * 30}]


def test_load_logic_is_shown_as_text_and_can_be_copied(chromium, tmp_path):
    data = json.loads(json.dumps(SAMPLE))
    by = {n["id"]: n for n in data["nodes"]}
    by["CUSTOMER_DIM"]["logic"] = LOGIC
    by["STG_ACCOUNT"]["logic"] = []
    by["CUSTOMER_FACT"]["logic"] = "SELECT 1 FROM DUAL"                                     # not a list: ignored
    by["CUSTOMER_SNAP"]["logic"] = [None, "x", {"kind": "Sql Query", "sql": "SELECT 2 FROM DUAL"}]
    page, errors = _open(chromium, tmp_path, lineage_view.build_html(data))
    page.evaluate("window.LineageView.select('CUSTOMER_DIM')")
    d = page.locator("#lv-details")
    heads = [t.upper() for t in d.locator(".lv-sec > h3").all_inner_texts()]
    assert "LOAD LOGIC (3)" in heads and heads.index("LOAD LOGIC (3)") == heads.index("COLUMNS (4)") + 1      # straight after the columns
    pre = d.locator("pre.lv-code")
    assert pre.count() == 3 and pre.first.text_content() == SQL_TEXT                         # the text as it was given, the < and the & included
    assert "c.NAME <> '<b>x</b>'" in pre.first.inner_text() and pre.first.locator("*").count() == 0 and d.locator("#lv-logic b:text-is('x')").count() == 0
    assert "&lt;b&gt;" in pre.first.inner_html() and "&amp;amp;" in pre.first.inner_html()
    top = [" ".join(t.split()) for t in d.locator(".lv-logic-head").all_inner_texts()]
    assert top == ["Sql Query · m_customer_dim_1 · SQ_STG_CUSTOMER Folder EDW_CUSTOMER", "Lookup Sql Override · m_customer_dim_1 · LKP_SEGMENT", "Expression · m_customer_dim_2 · EXP_DATES"]
    look = page.evaluate("""() => Array.from(document.querySelectorAll('pre.lv-code')).map(p => { const c = getComputedStyle(p);
        return {font: c.fontSize, family: c.fontFamily, wrap: c.whiteSpace, h: p.clientHeight, sh: p.scrollHeight, w: p.clientWidth, sw: p.scrollWidth, oy: c.overflowY, bg: c.backgroundColor, tab: p.tabIndex}; })""")
    well = page.evaluate("getComputedStyle(document.querySelector('.lv-cols-wrap')).backgroundColor")
    assert all(k["font"] == "12px" and "mono" in k["family"].lower() and k["wrap"] == "pre-wrap" and k["oy"] == "auto" and k["bg"] == well and k["tab"] == 0 for k in look)
    assert all(k["sw"] <= k["w"] + 1 for k in look)                                        # long lines wrap, nothing runs off to the side
    assert look[2]["sh"] > 300 and look[2]["h"] <= 262 and look[0]["h"] < 200               # a long text scrolls inside its own block
    assert page.evaluate(CONTRAST.replace("A.fill", "A.color").replace("B.fill,", "B.backgroundColor,").replace("parseFloat(A.fillOpacity)", "1").replace("parseFloat(B.fillOpacity)", "1"),
                         ["pre.lv-code", "pre.lv-code"]) >= 4.5

    # copy: the clipboard gets the exact text and the button says so for a moment
    page.evaluate("() => { window.__copied = []; Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {writeText: t => { window.__copied.push(t); return Promise.resolve(); }}}); }")
    buttons = d.locator("button.lv-copy")
    assert buttons.count() == 3 and buttons.all_inner_texts() == ["Copy"] * 3
    buttons.first.click()
    page.wait_for_function("document.querySelector('button.lv-copy').textContent === 'Copied'", timeout=2000)
    assert page.evaluate("window.__copied") == [SQL_TEXT]
    page.wait_for_function("document.querySelector('button.lv-copy').textContent === 'Copy'", timeout=4000)
    # no clipboard on the page (a file opened from disk, an old browser): the fallback is used
    page.evaluate("""() => { Object.defineProperty(navigator, 'clipboard', {configurable: true, value: undefined}); window.__exec = [];
        document.execCommand = c => { const a = document.activeElement; window.__exec.push([c, a && a.tagName, a && a.value]); return true; }; }""")
    buttons.nth(1).click()
    page.wait_for_function("document.querySelectorAll('button.lv-copy')[1].textContent === 'Copied'", timeout=2000)
    assert page.evaluate("window.__exec") == [["copy", "TEXTAREA", LOGIC[1]["sql"]]] and page.locator("textarea").count() == 0
    page.evaluate("""() => { Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {writeText: () => Promise.reject(new Error('denied'))}}); document.execCommand = () => false; }""")
    buttons.nth(2).click()
    page.wait_for_function("document.querySelectorAll('button.lv-copy')[2].textContent === 'Not copied'", timeout=2000)      # and a copy that failed does not claim it worked

    page.emulate_media(media="print")                                                     # on paper every block is there in full, without the buttons
    printed = page.evaluate("() => Array.from(document.querySelectorAll('pre.lv-code')).map(p => [p.clientHeight >= p.scrollHeight - 1, getComputedStyle(p).maxHeight])")
    assert printed == [[True, "none"]] * 3 and not buttons.first.is_visible()
    page.emulate_media(media="screen")

    for other in ("ORDER_FACT", "STG_ACCOUNT", "CUSTOMER_FACT"):                             # no logic, an empty list, something that is not a list
        page.evaluate(f"window.LineageView.select('{other}')")
        assert d.locator(".lv-name").inner_text() == other
        assert d.locator("#lv-logic").count() == 0 and d.locator("pre.lv-code").count() == 0 and "LOAD LOGIC" not in d.inner_text().upper()
    page.evaluate("window.LineageView.select('CUSTOMER_SNAP')")                             # entries that are not objects are skipped, and the count says what is shown
    assert "LOAD LOGIC (1)" in d.inner_text().upper() and d.locator("pre.lv-code").all_text_contents() == ["SELECT 2 FROM DUAL"]
    assert [" ".join(t.split()) for t in d.locator(".lv-logic-head").all_inner_texts()] == ["Sql Query"]
    page.close()
    assert errors == []


# ------------------------------------------------------------------------------------------------------------------ back, home, reset; numbers that open lists; enlarge; section downloads
def _selected(page):
    s = page.evaluate("window.LineageView.state().selected")
    return s and (s.get("id") or (s["source"], s["target"]))


def _hist(page):
    return page.evaluate("window.LineageView.state().history")


def _levels(start, direction):
    """Steps from one object to everything on one side of it, worked out here: {name: steps}."""
    a, b = (1, 0) if direction < 0 else (0, 1)
    seen, todo = {start: 0}, [start]
    while todo:
        v = todo.pop(0)
        for p in PAIRS:
            if p[a] == v and p[b] not in seen:
                seen[p[b]] = seen[v] + 1
                todo.append(p[b])
    del seen[start]
    return seen


def _with_logic():
    data = json.loads(json.dumps(SAMPLE))
    by = {n["id"]: n for n in data["nodes"]}
    by["CUSTOMER_DIM"]["logic"] = LOGIC
    by["CUSTOMER_DIM"]["columns"].append({"name": "=EVIL()", "type": "DATE", "nullable": True, "comment": "a, \"b\"", "fed_by": ["STAGE.STG_CUSTOMER.A", "STAGE.STG_ACCOUNT.B"]})
    data["edges"].append({"source": "STG_ACCOUNT", "target": "CUSTOMER_DIM", "origin": INF, "how": "source instance", "folder": "EDW_CUSTOMER", "workflow": "wf_x", "worklet": "wl_x",
                          "session": "s_x", "mapping": "=cmd|' /C calc'!A0", "instance": "SQ_X"})
    return data


GROUPS = """() => Array.from(document.querySelectorAll('#lv-zoom .lv-ogroup')).filter(g => !g.hidden).map(g => [g.querySelector('h3') ? g.querySelector('h3').textContent : '',
    Array.from(g.querySelectorAll('li')).filter(l => !l.hidden).map(l => l.getAttribute('data-id') || (l.getAttribute('data-s') + '>' + l.getAttribute('data-t')))])"""


def test_back_forward_home_and_reset(chromium, tmp_path):
    page, errors = _open(chromium, tmp_path, lineage_view.build_html(SAMPLE))
    v0 = page.evaluate("window.LineageView.state().view")
    assert page.locator('.lv-group[aria-label="Go"] button').all_inner_texts() == ["Back", "Forward", "Home", "Reset"]
    back, fwd = page.locator("#lv-nav-back"), page.locator("#lv-nav-forward")
    assert back.is_disabled() and back.get_attribute("aria-disabled") == "true" and fwd.is_disabled() and _hist(page) == {"index": 0, "length": 1}
    assert "Alt+Left" in back.get_attribute("title") and "Alt+Right" in fwd.get_attribute("title") and "Home" in page.locator("#lv-nav-home").get_attribute("title")
    page.locator('.lv-node[data-id="STG_ACCOUNT"]').click()
    page.locator('.lv-node[data-id="CUSTOMER_FACT"]').click()
    assert _hist(page) == {"index": 2, "length": 3} and back.is_enabled() and back.get_attribute("aria-disabled") == "false" and fwd.is_disabled()
    back.click()
    assert _selected(page) == "STG_ACCOUNT" and _classes(page)["picked"] == ["STG_ACCOUNT"] and _hist(page) == {"index": 1, "length": 3} and fwd.is_enabled()
    fwd.click()
    assert _selected(page) == "CUSTOMER_FACT" and fwd.is_disabled() and fwd.get_attribute("aria-disabled") == "true"
    assert page.evaluate("document.activeElement.id") == "lv-nav-back"                    # the focus is not lost with the button that switched off
    page.locator("#lv-nav-home").click()
    assert _selected(page) == "CUSTOMER_DIM" and _hist(page) == {"index": 3, "length": 4}
    page.wait_for_timeout(400)
    centre = page.evaluate("""() => { const n = document.querySelector('.lv-node.is-root').getBoundingClientRect(), s = document.querySelector('.lv-stage').getBoundingClientRect();
        return [n.left + n.width / 2 - s.left - s.width / 2, n.top + n.height / 2 - s.top - s.height / 2]; }""")
    assert abs(centre[0]) < 3 and abs(centre[1]) < 3 and page.evaluate("window.LineageView.state().zoom") >= 0.9
    page.keyboard.press("Alt+ArrowLeft")
    assert _selected(page) == "CUSTOMER_FACT"
    page.keyboard.press("Alt+ArrowLeft")
    assert _selected(page) == "STG_ACCOUNT"
    page.keyboard.press("Alt+ArrowRight")
    assert _selected(page) == "CUSTOMER_FACT" and _hist(page) == {"index": 2, "length": 4}
    page.locator("#lv-panel-hide").click()                                                # focus leaves the toolbar; the Home key goes to the root
    page.keyboard.press("Home")
    assert _selected(page) == "CUSTOMER_DIM" and _hist(page) == {"index": 3, "length": 4}
    page.keyboard.press("Escape")
    assert _selected(page) is None and _hist(page) == {"index": 4, "length": 5}
    assert page.evaluate("[window.LineageView.back(), window.LineageView.forward(), window.LineageView.forward()]") == [True, True, False]

    # the jump links in the details and the search are part of the history too
    page.evaluate("window.LineageView.select('CUSTOMER_DIM')")
    page.locator("#lv-panel-toggle").click()
    page.locator("#lv-details .lv-job .lv-jump").first.click()
    jumped = _selected(page)
    assert jumped in ("STG_CUSTOMER", "STG_ACCOUNT", "CUSTOMER_SNAP")
    page.locator("#lv-search").fill("rpt_ch")
    page.keyboard.press("Home")                                                           # in the search box Home is the caret key
    assert _selected(page) == jumped
    page.keyboard.press("Enter")
    assert _selected(page) == "RPT_CHURN"
    page.evaluate("window.LineageView.back()")
    assert _selected(page) == jumped
    page.evaluate("window.LineageView.back()")
    assert _selected(page) == "CUSTOMER_DIM"

    # reset: nothing selected, no search, the whole graph fitted, the details back on their overview; theme and motion are left alone
    page.locator("#lv-theme").click()
    page.locator("#lv-motion").click()
    page.locator("#lv-panel-hide").click()
    page.evaluate("window.LineageView.zoomBy(2)")
    page.locator("#lv-search").fill("stg")
    assert page.locator("#lv-results.is-open").count() == 1
    page.locator("#lv-nav-reset").click()
    st = page.evaluate("window.LineageView.state()")
    assert st["selected"] is None and st["active"] == [] and st["theme"] == "dark" and st["motion"] is False
    assert all(abs(st["view"][k] - v0[k]) < 0.01 for k in "xyk")
    assert page.locator("#lv-search").input_value() == "" and page.locator("#lv-results.is-open").count() == 0
    assert page.locator("#lv-panel").is_visible() and "ABOUT THIS LINEAGE" in page.locator("#lv-details").inner_text()
    page.wait_for_timeout(350)
    assert page.evaluate("window.LineageView.state().view") == st["view"]                  # and it stays there
    page.evaluate("() => { for (let i = 0; i < 70; i++) window.LineageView.select(i % 2 ? 'RPT_CHURN' : 'ORDER_FACT'); }")
    assert _hist(page) == {"index": 49, "length": 50}                                      # the history is capped
    page.close()

    f = tmp_path / "embed.html"                                                           # embedded narrow: reset leaves the details closed
    f.write_bytes(lineage_view.build_html(SAMPLE))
    page = chromium.new_page(viewport={"width": 1000, "height": 700})
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f.as_uri() + "#embed")
    page.wait_for_function('document.documentElement.getAttribute("data-lv-ready") === "1"', timeout=15000)
    page.evaluate("window.LineageView.home()")
    assert _selected(page) == "CUSTOMER_DIM"
    page.evaluate("window.LineageView.reset()")
    assert _selected(page) is None and not page.locator("#lv-panel").is_visible()
    page.close()
    assert errors == []


def test_numbers_open_the_list_they_count(chromium, tmp_path):
    page, errors = _open(chromium, tmp_path, lineage_view.build_html(SAMPLE))
    page.evaluate("window.LineageView.select('CUSTOMER_FACT')")
    want = _levels("CUSTOMER_FACT", -1)
    assert set(want) == {"CUSTOMER_DIM", "CUSTOMER_XREF", "CUSTOMER_SNAP", "STG_CUSTOMER", "STG_ACCOUNT", "SRC_CRM", "SRC_BILLING"}
    tiles = page.locator("#lv-details .lv-stats .lv-stat")
    assert tiles.count() == 2 and tiles.nth(0).evaluate("e => e.tagName") == "BUTTON" and tiles.nth(0).locator("b").inner_text() == str(len(want))
    tiles.nth(0).click()
    dlg = page.locator("#lv-zoom")
    assert dlg.count() == 1 and dlg.get_attribute("role") == "dialog" and page.locator("#lv-zoom-title").inner_text() == f"Upstream of CUSTOMER_FACT ({len(want)})"
    groups = page.evaluate(GROUPS)
    assert [g[0] for g in groups] == [f"Level {i}" for i in range(1, max(want.values()) + 1)]      # grouped by level, nearest first
    assert {n: int(g[0].split()[1]) for g in groups for n in g[1]} == want                 # exactly the upstream chain, each at its distance
    assert page.locator("#lv-zoom-count").inner_text() == "7 objects"
    assert page.evaluate("document.activeElement.id") == "lv-zoom-filter" and page.locator("#lv-zoom-filter").get_attribute("placeholder") == "Filter this list"
    page.keyboard.type("STG_")
    assert page.locator("#lv-zoom-count").inner_text() == "2 of 7"
    assert page.evaluate(GROUPS) == [["Level 2", ["STG_ACCOUNT", "STG_CUSTOMER"]]]         # a group with nothing left is hidden with its heading
    page.locator("#lv-zoom-filter").fill("zzz")
    assert page.locator("#lv-zoom-count").inner_text() == "0 of 7" and "Nothing in this list" in page.locator("#lv-zoom-body").inner_text()
    page.locator("#lv-zoom-filter").fill("")
    assert page.locator("#lv-zoom-count").inner_text() == "7 objects" and page.locator("#lv-zoom li:visible").count() == 7
    page.locator('#lv-zoom li[data-id="STG_ACCOUNT"] .lv-jump').click()
    assert page.locator("#lv-zoom").count() == 0 and _selected(page) == "STG_ACCOUNT"
    assert page.evaluate("document.activeElement.getAttribute('data-id')") == "STG_ACCOUNT"
    page.evaluate("window.LineageView.back()")
    assert _selected(page) == "CUSTOMER_FACT"
    tiles.nth(1).click()                                                                   # the other side
    down = _levels("CUSTOMER_FACT", 1)
    assert {n: int(g[0].split()[1]) for g in page.evaluate(GROUPS) for n in g[1]} == down and len(down) == 3
    page.keyboard.press("Escape")
    assert page.locator("#lv-zoom").count() == 0 and _selected(page) == "CUSTOMER_FACT"     # Escape closed the dialog and left the selection

    page.evaluate("window.LineageView.select('SRC_CRM')")                                  # nothing upstream: a plain tile, not a button
    assert tiles.nth(0).evaluate("e => e.tagName") == "DIV" and tiles.nth(0).locator("b").inner_text() == "0" and tiles.nth(1).evaluate("e => e.tagName") == "BUTTON"

    # the overview: objects, links and the two sides of the root
    page.evaluate("window.LineageView.reset()")
    assert page.locator("#lv-details h2.lv-name").inner_text() == "12 objects, 13 links"
    page.locator("#lv-details h2.lv-name .lv-num").first.click()
    groups = page.evaluate(GROUPS)
    assert [g[0] for g in groups] == ["Upstream · Level 2", "Upstream · Level 1", "Root", "Downstream · Level 1", "Downstream · Level 2", "On neither side"]
    assert sum(len(g[1]) for g in groups) == 12 and groups[2][1] == ["CUSTOMER_DIM"] and groups[5][1] == ["CUSTOMER_XREF"] and groups[0][1] == ["SRC_BILLING", "SRC_CRM"]
    page.keyboard.press("Escape")
    page.locator("#lv-details h2.lv-name .lv-num").nth(1).click()
    assert page.locator("#lv-zoom-count").inner_text() == "13 links"
    assert sorted(page.evaluate(GROUPS)[0][1]) == sorted(f"{a}>{b}" for a, b in PAIRS)
    page.locator("#lv-zoom-filter").fill("rpt")
    assert page.locator("#lv-zoom-count").inner_text() == "1 of 13"
    page.locator("#lv-zoom li:visible .lv-jump").click()
    assert _selected(page) == ("CUSTOMER_FACT", "RPT_CHURN") and page.locator("#lv-zoom").count() == 0
    page.evaluate("window.LineageView.reset()")
    side = page.locator("#lv-details .lv-stats .lv-stat")
    assert [t.strip() for t in side.locator("b").all_inner_texts()] == ["4", "6"]
    side.nth(1).click()
    assert sorted(n for g in page.evaluate(GROUPS) for n in g[1]) == sorted(n["id"] for n in SAMPLE["nodes"] if n["level"] > 0) and page.locator("#lv-zoom-count").inner_text() == "6 objects"
    page.keyboard.press("Escape")
    assert page.locator("#lv-counts").inner_text() == "12 objects, 13 links"               # the count in the header opens the same lists
    page.locator("#lv-counts .lv-num").first.click()
    assert page.locator("#lv-zoom li").count() == 12
    page.keyboard.press("Escape")
    assert page.evaluate("document.activeElement.closest('#lv-counts') !== null")

    # a count in a section heading opens that section
    page.evaluate("window.LineageView.select('CUSTOMER_DIM')")
    page.locator('#lv-details .lv-sec > h3:has-text("Loaded by") .lv-num').click()
    assert page.locator("#lv-zoom-title").inner_text() == "Loaded by (4) · CUSTOMER_DIM" and page.locator("#lv-zoom .lv-job").count() == 4
    assert page.locator('.lv-node[data-id="CUSTOMER_DIM"] .lv-n-badge').text_content() == "5 up · 5 down"      # on the card the count stays text
    page.close()
    assert errors == []


def test_any_section_can_be_enlarged(chromium, tmp_path):
    page, errors = _open(chromium, tmp_path, lineage_view.build_html(_with_logic()))
    page.evaluate("window.LineageView.select('CUSTOMER_DIM')")
    secs = page.locator("#lv-details .lv-sec")
    assert secs.count() == 6 and all(t.split("\n")[:1] == ["Enlarge"] for t in secs.locator(".lv-sec-tools").all_inner_texts())      # every section has the button
    cols = page.locator('#lv-details .lv-sec:has(> h3:has-text("Columns"))')
    assert cols.locator(".lv-sec-tools button").all_inner_texts() == ["Enlarge", "Download"]
    opener = cols.locator(".lv-mini", has_text="Enlarge")
    opener.click()
    dlg = page.locator(".lv-zoom")
    assert dlg.count() == 1 and dlg.get_attribute("role") == "dialog" and dlg.get_attribute("aria-modal") == "true"
    assert page.locator("#" + dlg.get_attribute("aria-labelledby")).inner_text() == "Columns (5) · CUSTOMER_DIM"
    assert page.evaluate("document.activeElement.closest('.lv-zoom') !== null") and page.evaluate("window.LineageView.state().enlarged") == "Columns"
    box = dlg.bounding_box()
    assert box["width"] == 1200 and abs(box["height"] - 0.88 * 900) < 2 and abs(box["x"] - 120) < 1      # 92vw, at most 1200, in the middle
    assert dlg.locator("table.lv-cols tbody tr.lv-hasfed, table.lv-cols tbody tr:not(.lv-fedrow)").count() == 5
    look = page.evaluate("""() => { const w = document.querySelector('.lv-zoom .lv-cols-wrap'), b = document.querySelector('.lv-zoom-body'), c = getComputedStyle(w);
        return [c.maxHeight, w.getBoundingClientRect().width >= b.clientWidth - 42, getComputedStyle(document.querySelector('.lv-zoom-back')).backgroundColor]; }""")
    assert look[0] == "none" and look[1] is True                                           # the table has the whole width and no height of its own
    veil = [float(v) for v in re.findall(r"[\d.]+", look[2])]
    assert len(veil) == 4 and 0.4 < veil[3] < 0.9 and veil[2] > 1.5 * veil[0] and veil[2] > 30      # a translucent navy over the page, not black
    for _ in range(7):                                                                    # Tab stays inside, both ways
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement.closest('.lv-zoom') !== null")
    for _ in range(7):
        page.keyboard.press("Shift+Tab")
        assert page.evaluate("document.activeElement.closest('.lv-zoom') !== null")
    page.evaluate("""() => document.querySelector('#lv-details .lv-sec > h3 .lv-num').click()""")      # asking for another one replaces it
    assert page.locator(".lv-zoom").count() == 1 and page.locator(".lv-zoom-back").count() == 1
    page.emulate_media(media="print")                                                     # paper gets the normal sections, not the dialog or the buttons
    assert not dlg.is_visible() and not opener.is_visible() and page.locator("#lv-details table.lv-cols").is_visible()
    page.emulate_media(media="screen")
    page.keyboard.press("Escape")
    assert page.locator(".lv-zoom").count() == 0 and _selected(page) == "CUSTOMER_DIM"
    assert page.evaluate("document.activeElement.textContent") == "Enlarge" and page.evaluate("document.activeElement.closest('.lv-sec').querySelector('h3').textContent").startswith("Columns")

    logic = page.locator("#lv-logic .lv-mini", has_text="Enlarge")                          # code is shown in full
    logic.click()
    pres = page.evaluate("() => Array.from(document.querySelectorAll('.lv-zoom pre.lv-code')).map(p => [getComputedStyle(p).maxHeight, p.clientHeight >= p.scrollHeight - 1, p.textContent.length])")
    assert [p[:2] for p in pres] == [["none", True]] * 3 and pres[0][2] == len(SQL_TEXT)
    assert page.locator(".lv-zoom button.lv-copy").count() == 3
    page.locator("#lv-zoom-close").click()
    assert page.locator(".lv-zoom").count() == 0 and page.evaluate("document.activeElement === document.querySelector('#lv-logic .lv-mini')")
    logic.click()
    page.mouse.click(8, 8)                                                                # a click on the dimmed page closes it
    assert page.locator(".lv-zoom").count() == 0
    logic.click()
    page.mouse.click(700, 450)                                                            # a click inside does not
    assert page.locator(".lv-zoom").count() == 1
    page.keyboard.press("Escape")
    small = page.evaluate("() => window.LineageView.pageHtml().indexOf('lv-zoom-back\"')")
    assert small == -1

    page.evaluate("window.LineageView.reset()")                                            # the text sections of the overview
    for title in ("Where it was read", "Notes", "What this lineage cannot tell"):
        page.locator(f'#lv-details .lv-sec:has(> h3:has-text("{title}")) .lv-mini', has_text="Enlarge").click()
        assert page.locator("#lv-zoom-title").inner_text() == title and len(page.locator("#lv-zoom-body").inner_text()) > 20
        tiny = page.evaluate("() => Array.from(document.querySelectorAll('.lv-zoom-back *')).filter(e => Array.from(e.childNodes).some(n => n.nodeType === 3 && n.textContent.trim()) && parseFloat(getComputedStyle(e).fontSize) < 11).length")
        assert tiny == 0
        page.keyboard.press("Escape")
    page.close()
    assert errors == []


def test_a_section_or_the_whole_can_be_downloaded(chromium, tmp_path):
    data = _with_logic()
    page, errors = _open(chromium, tmp_path, lineage_view.build_html(data))
    assert page.evaluate("window.LineageView.sectionCsv('columns')") == "" and page.evaluate("window.LineageView.sectionFile('loaded')") is None      # nothing selected
    page.evaluate("window.LineageView.select('CUSTOMER_DIM')")
    cols = page.evaluate("window.LineageView.sectionCsv('columns')").split("\r\n")
    assert cols[0] == "name,type,nullable,definition,fed_by" and len(cols) == 1 + 5 + 1 and cols[-1] == ""
    assert cols[1] == "CUSTOMER_KEY,NUMBER(18),No,Surrogate key," and cols[3] == "SEGMENT_CD,VARCHAR2(8),Yes,Marketing segment,"
    assert cols[5] == "'=EVIL(),DATE,Yes,\"a, \"\"b\"\"\",STAGE.STG_CUSTOMER.A | STAGE.STG_ACCOUNT.B"
    old = page.evaluate("window.LineageView.csvText()")                                    # the export that was there neutralises a formula with a quote mark; the new ones do the same
    assert ",'=cmd|' /C calc'!A0\r\n" in old and len(old.split("\r\n")) == 1 + len(data["edges"]) + 1
    loaded = page.evaluate("window.LineageView.sectionCsv('loaded')").split("\r\n")
    assert loaded[0] == "source,target,origin,folder,workflow,worklet,session,mapping,instance,how" and len(loaded) == 1 + 5 + 1
    assert loaded[1] == "STG_CUSTOMER,CUSTOMER_DIM,Informatica repository,EDW_CUSTOMER,wf_customer_dim_daily,,s_m_customer_dim_1,m_customer_dim_1,SQ_STG_CUSTOMER,source instance"
    assert loaded[5] == "STG_ACCOUNT,CUSTOMER_DIM,Informatica repository,EDW_CUSTOMER,wf_x,wl_x,s_x,'=cmd|' /C calc'!A0,SQ_X,source instance"
    read = page.evaluate("window.LineageView.sectionCsv('read')").split("\r\n")
    assert len(read) == 1 + 2 + 1 and {r.split(",")[1] for r in read[1:3]} == {"CUSTOMER_FACT", "CUSTOMER_SNAP"}
    logic = page.evaluate("window.LineageView.sectionCsv('logic')")
    assert logic.startswith("-- Sql Query | mapping m_customer_dim_1 | instance SQ_STG_CUSTOMER | folder EDW_CUSTOMER\n" + SQL_TEXT + "\n\n-- Lookup Sql Override | mapping m_customer_dim_1 | instance LKP_SEGMENT | folder \n")
    assert logic.count("\n-- ") == 2 and "-- Expression | mapping m_customer_dim_2 | instance EXP_DATES | folder \nIIF(ISNULL(" in logic
    up = page.evaluate("window.LineageView.sectionCsv('upstream')").split("\r\n")
    assert up[0] == "name,schema,side,level,upstream_count,downstream_count" and len(up) == 1 + len(_levels("CUSTOMER_DIM", -1)) + 1
    assert "STG_ACCOUNT,STAGE,upstream,1,1,6" in up and "SRC_CRM,,upstream,2,0,8" in up
    assert len(page.evaluate("window.LineageView.sectionCsv('downstream')").split("\r\n")) == 1 + len(_levels("CUSTOMER_DIM", 1)) + 1
    objects = page.evaluate("window.LineageView.sectionCsv('objects')").split("\r\n")
    assert len(objects) == 1 + 12 + 1 and {r.split(",")[0] for r in objects[1:-1]} == {n["name"] for n in data["nodes"]}
    assert "CUSTOMER_DIM,CHARTER,root,0,5,5" in objects and "RPT_CHURN,REPORTING,downstream,2,8,0" in objects and "CUSTOMER_XREF,CHARTER,neither,0,2,4" in objects
    links = page.evaluate("window.LineageView.sectionCsv('links')").split("\r\n")
    assert links[0] == loaded[0] and len(links) == 1 + len(data["edges"]) + 1
    names = page.evaluate("['columns', 'loaded', 'read', 'logic', 'upstream', 'downstream', 'objects', 'links'].map(k => window.LineageView.sectionFile(k).name)")
    stem = "lineage_of_charter_customer_dim"
    assert names == [f"{stem}_customer_dim_columns.csv", f"{stem}_customer_dim_loaded_by.csv", f"{stem}_customer_dim_read_by.csv", f"{stem}_customer_dim_load_logic.sql",
                     f"{stem}_customer_dim_upstream.csv", f"{stem}_customer_dim_downstream.csv", f"{stem}_all_objects.csv", f"{stem}_all_links.csv"]
    assert all(re.fullmatch(r"[a-z0-9_]+\.[a-z]+", n) for n in names)

    # the buttons save those same files. Three go through the browser's own download; the rest are read where the page hands them over, because Chromium drops some of many downloads in a row
    def grab(locator):
        with page.expect_download() as dl:
            locator.click()
        return dl.value.suggested_filename, Path(dl.value.path()).read_bytes()

    def handed(locator):
        page.evaluate("() => { window.__saved = null; HTMLAnchorElement.prototype.click = function () { window.__saved = [this.download, this.href]; }; }")
        locator.click()
        name, text = page.evaluate("() => fetch(window.__saved[1]).then(r => r.arrayBuffer()).then(b => [window.__saved[0], Array.from(new Uint8Array(b))])")
        page.evaluate("() => { delete HTMLAnchorElement.prototype.click; }")
        return name, bytes(text)

    def sec(title):
        return page.locator(f'#lv-details .lv-sec:has(> h3:has-text("{title}")) .lv-mini', has_text="Download")

    name, body = grab(sec("Columns"))
    assert name == names[0] and body == b"\xef\xbb\xbf" + "\r\n".join(cols).encode("utf-8")
    name, body = handed(sec("Loaded by"))
    assert name == names[1] and body.decode("utf-8-sig").split("\r\n") == loaded
    name, body = handed(sec("Load logic"))
    assert name == names[3] and body.decode("utf-8") == logic
    name, body = handed(sec("Where this came from"))
    assert name == f"{stem}_customer_dim_where_this_came_from.txt" and b"Informatica repository: Read from the Informatica repository" in body
    page.locator("#lv-details .lv-stats button.lv-stat").first.click()                      # a list has its own download, in the dialog
    name, body = grab(page.locator("#lv-zoom-download"))
    assert name == names[4] and body.decode("utf-8-sig").split("\r\n") == up
    page.keyboard.press("Escape")
    page.locator('#lv-details .lv-sec:has(> h3:has-text("Read by")) .lv-mini', has_text="Enlarge").click()
    name, body = handed(page.locator("#lv-zoom-download"))
    assert name == names[2] and body.decode("utf-8-sig").split("\r\n") == read
    page.keyboard.press("Escape")
    page.evaluate("window.LineageView.select('ORDER_FACT')")                               # nothing to save: no button
    assert page.locator('#lv-details .lv-sec:has(> h3:has-text("Columns")) .lv-sec-tools button').all_inner_texts() == ["Enlarge"]
    assert page.evaluate("window.LineageView.sectionCsv('columns')") == "" and page.evaluate("window.LineageView.sectionCsv('logic')") == ""

    page.evaluate("window.LineageView.reset()")
    name, body = grab(sec("Notes"))
    assert name == f"{stem}_all_notes.txt" and body.decode("utf-8") == "Notes\n\n- Two mappings load CUSTOMER_DIM from STG_CUSTOMER.\n"
    name, body = handed(sec("What this lineage cannot tell"))
    assert name == f"{stem}_all_what_this_lineage_cannot_tell.txt" and b"Field-level flow" in body
    # the whole: every object, every link, the page itself
    assert page.locator('.lv-group[aria-label="Download"] button').all_inner_texts() == ["SVG", "PNG", "CSV", "Objects", "Print", "This page"]
    name, body = grab(page.locator("#lv-dl-objects"))
    assert name == names[6] and body.decode("utf-8-sig").split("\r\n") == objects
    name, body = handed(page.locator("#lv-dl-csv"))
    assert name == f"{stem}_links.csv" and body.decode("utf-8-sig") == old
    page.evaluate("window.LineageView.select('STG_CUSTOMER')")                             # a link: its jobs
    page.evaluate("""() => document.querySelector('.lv-link[data-s="STG_CUSTOMER"][data-t="CUSTOMER_DIM"] .lv-glow').dispatchEvent(new MouseEvent('click', {bubbles: true}))""")
    name, body = handed(sec("Jobs"))
    assert name == f"{stem}_stg_customer_to_customer_dim_jobs.csv" and len(body.decode("utf-8-sig").split("\r\n")) == 1 + 2 + 1
    page.close()
    assert errors == []


OVERLAPS = """() => { const out = [], root = document.querySelector('#lv-details');
    document.querySelectorAll('#lv-details .lv-sec').forEach(s => { const h3 = s.querySelector(':scope > h3').getBoundingClientRect(), t = s.querySelector(':scope > .lv-sec-tools').getBoundingClientRect(), b = s.getBoundingClientRect();
        const title = s.querySelector('h3').textContent;
        if (s.scrollWidth > s.clientWidth + 1) out.push('wide: ' + title);
        if (h3.right > t.left + 1 || t.right > b.right + 1 || h3.left < b.left - 1 || h3.width < 60) out.push('heading: ' + title);
        s.querySelectorAll('.lv-sec-tools button, h3 button').forEach(x => { if (x.getBoundingClientRect().height < 28) out.push('low: ' + title + ' ' + x.textContent); }); });
    if (root.scrollWidth > root.clientWidth + 1) out.push('panel is wider than its box');
    const bs = Array.from(document.querySelectorAll('.lv-tools button')).filter(b => b.getClientRects().length).map(b => [b.textContent, b.getBoundingClientRect()]);
    for (let i = 0; i < bs.length; i++) { if (bs[i][1].height < 32) out.push('low: ' + bs[i][0]);
        for (let j = i + 1; j < bs.length; j++) { const a = bs[i][1], b = bs[j][1];
            if (a.left < b.right - 0.5 && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5) out.push('overlap: ' + bs[i][0] + ' / ' + bs[j][0]); } }
    if (document.documentElement.scrollWidth > window.innerWidth) out.push('the page scrolls sideways');
    return out; }"""
IN_DIALOG = """() => { const d = document.querySelector('.lv-zoom').getBoundingClientRect(), bar = document.querySelector('.lv-zoom-bar'), out = [];
    if (d.left < 0 || d.top < 0 || d.right > window.innerWidth || d.bottom > window.innerHeight) out.push('the dialog leaves the window');
    if (bar.scrollWidth > bar.clientWidth + 1) out.push('the bar is too wide');
    const ks = Array.from(bar.children).map(k => [k.textContent || k.id, k.getBoundingClientRect()]);
    for (let i = 0; i < ks.length; i++) for (let j = i + 1; j < ks.length; j++) { const a = ks[i][1], b = ks[j][1];
        if (a.left < b.right - 0.5 && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5) out.push('overlap: ' + ks[i][0] + ' / ' + ks[j][0]); }
    bar.querySelectorAll('button, input').forEach(b => { if (b.getBoundingClientRect().height < 32) out.push('low: ' + (b.textContent || b.id)); });
    return out; }"""


@pytest.mark.parametrize("width,height", [(1440, 900), (1024, 768), (390, 844)])
def test_nothing_overflows_or_overlaps(chromium, tmp_path, width, height):
    SHOTS.mkdir(parents=True, exist_ok=True)
    page, errors = _open(chromium, tmp_path, lineage_view.build_html(_with_logic()), width=width, height=height)
    page.evaluate("window.LineageView.showDetails(true)")
    assert page.evaluate(OVERLAPS) == []                                                   # the overview
    page.evaluate("window.LineageView.select('CUSTOMER_DIM')")
    assert page.locator("#lv-details .lv-sec").count() == 6 and page.evaluate(OVERLAPS) == []
    page.wait_for_timeout(400)
    page.screenshot(path=str(SHOTS / f"nav_{width}.png"))
    page.locator("#lv-details .lv-stats button.lv-stat").first.click()
    assert page.evaluate(IN_DIALOG) == []
    page.screenshot(path=str(SHOTS / f"nav_list_{width}.png"))
    page.keyboard.press("Escape")
    page.evaluate("document.querySelector('#lv-details .lv-sec > h3 .lv-num').click()")
    assert page.evaluate(IN_DIALOG) == []
    page.screenshot(path=str(SHOTS / f"nav_columns_{width}.png"))
    page.keyboard.press("Escape")
    page.evaluate("""() => document.querySelector('.lv-link[data-s="STG_CUSTOMER"][data-t="CUSTOMER_DIM"] .lv-glow').dispatchEvent(new MouseEvent('click', {bubbles: true}))""")
    assert page.evaluate(OVERLAPS) == []
    page.close()
    assert errors == []


NEW_COLOURS = """() => { const out = [], v = n => { const d = document.createElement('i'); d.style.color = 'var(' + n + ')'; document.body.appendChild(d); const c = getComputedStyle(d).color; d.remove(); return c; };
    for (const s of ['.lv-mini', '.lv-num', 'button.lv-stat', 'button.lv-stat b', 'button.lv-stat span', '#lv-nav-back', '#lv-nav-forward', '#lv-nav-home', '#lv-nav-reset', '#lv-dl-objects', '.lv-zoom-back', '.lv-zoom', '.lv-zoom-bar',
                     '#lv-zoom-title', '.lv-zoom-filter', '.lv-zoom-count', '#lv-zoom-download', '#lv-zoom-close', '.lv-zoom-body', '.lv-ogroup h3', '.lv-olist li', '.lv-olist li span', '.lv-olist .lv-jump']) {
        const e = document.querySelector(s); if (!e) { out.push([s, 'missing', '', '']); continue; }
        const c = getComputedStyle(e); out.push([s, c.color, c.backgroundColor, c.borderTopColor, c.backgroundImage]); }
    return {rows: out, vars: Object.fromEntries(['--surface', '--clay-tint', '--clay-well', '--bg'].map(n => [n, v(n)]))}; }"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_new_controls_keep_to_the_palette(chromium, tmp_path, scheme):
    page, errors = _open(chromium, tmp_path, lineage_view.build_html(SAMPLE), color_scheme=scheme)
    page.evaluate("window.LineageView.select('CUSTOMER_DIM')")
    page.locator("#lv-details .lv-stats button.lv-stat").first.click()
    got = page.evaluate(NEW_COLOURS)
    page.screenshot(path=str(SHOTS / f"nav_list_{scheme}.png"))
    page.close()
    import colorsys
    for sel, *colours in got["rows"]:
        assert colours[0] != "missing", sel
        for text in colours[:3] + re.findall(r"rgba?\([^)]*\)", colours[3]):
            parts = [float(v) for v in re.findall(r"[\d.]+", text)]
            if len(parts) == 4 and parts[3] == 0:
                continue                                                                  # transparent: nothing is painted
            rgb = parts[:3]
            hue, sat, _ = colorsys.rgb_to_hsv(*[v / 255 for v in rgb])
            assert not (250 <= hue * 360 <= 330 and sat > 0.12), (sel, text)               # no purple
            assert max(rgb) >= 30, (sel, text)                                             # no black
    by = {r[0]: r for r in got["rows"]}
    for sel, grounds in ((".lv-mini", ("--surface", "--clay-tint")), (".lv-num", ("--surface", "--clay-tint")), ("button.lv-stat b", ("--surface", "--clay-tint")), ("button.lv-stat span", ("--surface", "--clay-tint")),
                         ("#lv-nav-back", ("--clay-well",)), ("#lv-nav-home", ("--clay-well",)), ("#lv-zoom-title", ("--surface", "--clay-tint")), (".lv-zoom-count", ("--surface", "--clay-tint")),
                         (".lv-zoom-filter", ("--clay-well",)), (".lv-ogroup h3", ("--surface", "--clay-tint")), (".lv-olist li span", ("--bg",)), (".lv-olist .lv-jump", ("--bg",))):
        for ground in grounds:
            assert _ratio(_rgb(by[sel][1]), _rgb(got["vars"][ground])) >= 4.5, (sel, ground)
    assert errors == []


def test_a_thousand_objects_open_on_a_slice_that_can_be_widened(chromium, tmp_path):
    """SYNTHETIC lineage of 1,000 invented objects. The file holds them all; the page says the whole count, draws a slice, and draws more on request."""
    rnd = random.Random(7)
    sizes = {-3: 200, -2: 60, -1: 8, 1: 12, 2: 90, 3: 300, 4: 329}
    by = {0: ["SYNTH_ROOT"]}
    nodes = [{**_node("SYNTH_ROOT", schema="SYNTH"), "level": 0}]
    for lv, n in sizes.items():
        by[lv] = [f"SYN_{'UP' if lv < 0 else 'DN'}{abs(lv)}_{i:03d}" for i in range(n)]
        nodes += [{**_node(x, schema="SYNTH"), "level": lv} for x in by[lv]]
    edges = []
    for lv in sorted(sizes):
        near = by[lv + 1] if lv < 0 else by[lv - 1]
        for x in by[lv]:
            o = rnd.choice(near)
            edges.append(_edge(x, o, INF) if lv < 0 else _edge(o, x, INF))
    f = tmp_path / "thousand.html"
    f.write_bytes(lineage_view.build_html({"title": "Lineage of SYNTH_ROOT (synthetic)", "root": ["SYNTH_ROOT"], "nodes": nodes, "edges": edges}))
    page = chromium.new_page(viewport={"width": 1440, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f.as_uri())
    page.wait_for_function('document.documentElement.getAttribute("data-lv-ready") === "1"', timeout=15000)
    st = lambda: page.evaluate("() => window.LineageView.state().slice")                  # noqa: E731
    s0 = st()
    assert s0["total"] == 1000 and s0["drawn"] == 21 and s0["groups"] == 2 and s0["in_groups"] == 150 and s0["not_drawn"] == 829      # root + 8 + 12, and levels 2 collapsed
    assert "1000 objects" in page.locator("#lv-slice-count").inner_text() and "829 not drawn" in page.locator("#lv-slice-count").inner_text()
    assert page.locator(".lv-node.is-group").count() == 2 and page.locator(".lv-node.is-group .lv-more").count() == 2                 # each collapsed level has its +N
    # one level less, then +N on a card draws that object's hidden neighbours and keeps it selected
    page.evaluate("() => window.LineageView.levels(1)")
    before = st()["drawn"]
    page.locator('.lv-node[data-id="SYN_DN1_000"] .lv-more').first.dispatch_event("click")
    page.wait_for_function(f"() => window.LineageView.state().slice.drawn > {before}")
    assert page.evaluate("() => window.LineageView.state().selected.id") == "SYN_DN1_000"
    # the finder reaches an object four levels down that is not drawn, and draws the way to it
    page.locator("#lv-slice-reset").click()
    page.locator("#lv-find-all").fill("DN4_300")
    page.locator("#lv-find-results button").first.click()
    page.wait_for_selector('.lv-node[data-id="SYN_DN4_300"]')
    assert page.evaluate("() => window.LineageView.state().selected.id") == "SYN_DN4_300"
    # a path between two objects on opposite sides: only the chain between them
    assert page.evaluate("() => window.LineageView.path('SYN_UP3_010', 'SYN_DN4_300')") is True
    p = st()
    assert p["drawn"] == 8 and p["groups"] == 0 and "between SYN_UP3_010 and SYN_DN4_300" in page.locator("#lv-slice-count").inner_text()
    assert page.evaluate("() => window.LineageView.path('SYN_DN4_001', 'SYN_DN4_300')") is False and "No path" in page.locator(".lv-slice-note").first.inner_text()
    # a collapsed level lists its objects; picking one draws it on its own
    page.evaluate("() => window.LineageView.levels(3)")
    page.locator(".lv-node.is-group").first.dispatch_event("click")
    assert "Collapsed level" in page.locator("#lv-details").inner_text() or "COLLAPSED LEVEL" in page.locator("#lv-details").inner_text()
    one = page.locator(".lv-member").first.get_attribute("data-id")
    page.locator(".lv-member").first.click()
    page.wait_for_selector(f'.lv-node[data-id="{one}"]')
    # the downloads are the whole lineage, whatever is drawn
    rows = page.evaluate("() => [window.LineageView.allObjectsCsv().split('\\r\\n').length - 2, window.LineageView.allLinksCsv().split('\\r\\n').length - 2]")
    assert rows == [1000, len(edges)]
    assert errors == []
    page.close()
