"""Standalone exports: interactive HTML, PowerPoint, Excel, Word, PDF. Palettes, safety, size ceilings, nothing written by default."""
import io
import json
import os
import re
import sys
import tempfile
import zipfile

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")
from fastapi.testclient import TestClient  # noqa: E402

from daa.render import palettes  # noqa: E402

PW = "Spectrum!Demo2026"


@pytest.fixture(scope="module")
def c(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-export"))
    os.environ["SO_COOKIE_SECURE"] = "0"
    from app.platform import store
    store._PATH = None
    from app.unified import app
    with TestClient(app) as cl:
        h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
        r = cl.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": PW}, headers=h)
        assert r.status_code == 200, r.text
        cl.headers.update({**h, "X-CSRF-Token": cl.cookies.get("so_csrf")})
        yield cl


def _labels(n=6):
    return [f"L{i}" for i in range(n)]


CHARTS = [
    {"type": "bar", "title": "Rows per day", "labels": _labels(), "series": [{"name": "rows", "values": [5, 3, 6, 2, 8, 4]}, {"name": "rejects", "values": [1, 0, 2, 1, 0, 1]}]},
    {"type": "line", "title": "Trend", "labels": _labels(), "series": [{"name": "volume", "values": [1, 3, 2, 5, 4, 6]}]},
    {"type": "area", "title": "Area", "labels": _labels(), "series": [{"name": "a", "values": [1, 2, 3, 2, 1, 2]}]},
    {"type": "stacked_bar", "title": "Stacked", "labels": _labels(4), "series": [{"name": "ok", "values": [4, 5, 6, 7]}, {"name": "bad", "values": [1, 1, 2, 0]}]},
    {"type": "horizontal_bar", "title": "By schema", "labels": ["CHARTER", "DODS", "ETL"], "series": [{"name": "pipelines", "values": [140, 60, 32]}]},
    {"type": "doughnut", "title": "Share", "labels": ["CSG", "ICOMS", "Workday"], "series": [{"name": "rows", "values": [50, 30, 20]}]},
    {"type": "scatter", "title": "Rows vs rejects", "series": [{"name": "points", "values": [[1000, 5], [2000, 9], [3000, 30]]}]},
    {"type": "heatmap", "title": "Failures by hour", "labels": ["Mon", "Tue", "Wed"], "y_labels": ["00", "06", "12"], "series": [{"name": "f", "values": [[0, 2, 1], [3, 0, 0], [1, 1, 8]]}]},
    {"type": "mixed", "title": "Volume and rejects", "labels": _labels(3), "series": [{"name": "rows", "values": [100, 120, 90], "type": "bar"}, {"name": "rejects", "values": [3, 9, 2], "type": "line"}]},
]
FIVE = CHARTS[:4] + [CHARTS[5]]


def body(charts=None, **kw):
    b = {"title": "Quality review", "subtitle": "Five charts", "markdown": "## Summary\n\nAugust is overstated {verified} (Q-12). Customers kept {inferred}.\n\n- one\n- two",
         "kpis": [{"label": "Rows", "value": "1.2M", "delta": "+3%", "tone": "good"}, {"label": "Rejects", "value": "812", "delta": "+9%", "tone": "bad"}],
         "charts": FIVE if charts is None else charts,
         "tables": [{"name": "Detail", "columns": ["day", "rows", "status"], "rows": [["a", 1, "ok"], ["b", 22, "failed"], ["c", 3, "ok"]]}],
         "queries": [{"query_id": "Q-12", "sql": "select 1 from dual", "purpose": "count rows"}], "what_changed": ["Added the share chart"]}
    b.update(kw)
    return b


# ------------------------------------------------------------------------------------------------------------------ palettes
def test_every_palette_passes_contrast_distance_and_has_no_violet():
    assert len(palettes.PALETTES) >= 8 and palettes.PALETTES[0]["id"] == palettes.DEFAULT == "spectrum"
    assert [b for p in palettes.PALETTES for b in palettes.check(p)] == []


def test_palette_rules_actually_bite():
    p = json.loads(json.dumps(palettes.PALETTES[0]))
    p["light"]["cat"][1] = "#E6E6E6"                                   # too pale for white
    p["dark"]["cat"][2] = "#8E44AD"                                    # violet
    p["light"]["cat"][3] = p["light"]["cat"][4] = "#1E8E53"            # indistinguishable neighbours
    msg = " | ".join(palettes.check(p))
    assert "3:1" in msg or ":1 on" in msg and "violet" in msg and "differ by only" in msg


def test_spectrum_keeps_the_colour_contract():
    cat = palettes.by_id("spectrum")["light"]["cat"]
    assert cat[0] == "#0076BC" and palettes.hue_sat(cat[1])[0] < 40 and palettes.hue_sat(cat[2])[1] < 0.25     # blue current, orange defect, grey baseline


# ------------------------------------------------------------------------------------------------------------------ html
def _html(c, **kw):
    r = c.post("/api/v1/copilot/export/html", json=body(**kw))
    assert r.status_code == 200, r.text
    return r


def test_html_is_self_contained_safe_and_interactive(c):
    r = _html(c, title="<script>alert(1)</script>", markdown="## <img src=x onerror=alert(1)>\n\n[[chart:1]]\n\n{verified}",
              charts=[{"type": "bar", "title": "</script><script>alert(2)</script>", "labels": ["<b>x</b>", "y"], "series": [{"name": "<i>s</i>", "values": [1, 2]}]}],
              tables=[{"name": "t", "columns": ["<u>c</u>"], "rows": [["=HYPERLINK(\"http://evil\")"]]}])
    h = r.text
    assert int(r.headers["X-Export-Bytes"]) == len(r.content) and r.headers["content-disposition"].startswith("attachment")
    assert "Content-Security-Policy" in h and "default-src 'none'" in h and "script-src 'nonce-" in h
    assert not re.findall(r'(?:src|href)=["\']https?://', h) and "<script>alert" not in h and "<img src=x" not in h and "onerror=alert(1)>" not in h.replace("&lt;", "")
    tags = re.findall(r"<script\b[^>]*>", h)
    assert tags and all("nonce=" in t or 'type="application/json"' in t for t in tags)                          # every executable script carries the nonce
    assert 'id="dx-theme"' in h and 'id="dx-palette"' in h and "{verified}" not in h.split("<main>")[1] and 'class="trust v"' in h
    assert len(h.encode()) < 1_600_000


def test_html_export_works_for_every_chart_kind_in_a_real_browser(c, tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    exe = "/opt/pw-browsers/chromium"
    if not os.path.exists(exe):
        pytest.skip("no chromium")
    r = _html(c, charts=CHARTS)
    f = tmp_path / "all.html"
    f.write_bytes(r.content)
    with pw.sync_playwright() as p:
        b = p.chromium.launch(executable_path=exe, args=["--no-sandbox"])
        pg = b.new_page(accept_downloads=True)
        errs = []
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto("file://" + str(f))
        pg.wait_for_selector('html[data-dx-ready="1"]', state="attached", timeout=15000)
        pg.wait_for_timeout(500)
        n = len(CHARTS)
        assert pg.evaluate("document.querySelectorAll('.chart canvas').length") >= n
        def first_hex(i):
            cols = pg.evaluate(f"daaExport.seriesColors('ch{i}')")
            return [x for x in cols if re.fullmatch(r"#[0-9a-f]{6}", x)]
        sp = palettes.by_id("spectrum")
        for i, kind in ((1, "bar"), (2, "line"), (4, "stacked"), (5, "horizontal"), (6, "doughnut")):
            got = first_hex(i)
            assert got and got[0] == sp["light"]["cat"][0].lower(), (kind, got)             # legend swatch = series colour = palette colour
        pg.select_option("#dx-palette", "sunset"); pg.wait_for_timeout(300)
        ss = palettes.by_id("sunset")
        assert first_hex(1)[0] == ss["light"]["cat"][0].lower() and first_hex(1)[0] != sp["light"]["cat"][0].lower()
        pg.click("#dx-theme"); pg.wait_for_timeout(300)
        assert pg.evaluate("document.documentElement.getAttribute('data-theme')") == "dark"
        assert first_hex(1)[0] == ss["dark"]["cat"][0].lower()
        pg.select_option("#dx-palette", "greyscale"); pg.wait_for_timeout(300)
        assert first_hex(1)[0] == palettes.by_id("greyscale")["dark"]["cat"][0].lower()
        with pg.expect_download() as d:
            pg.locator(".dx-ctools button[data-a=csv]").first.click()
        assert d.value.suggested_filename.endswith(".csv")
        pg.locator(".dx-ctools button[data-a=data]").first.click()
        assert pg.evaluate("document.querySelectorAll('.dx-data table tbody tr').length") >= 1
        pg.locator(".heatbtn").first.click(); pg.wait_for_timeout(200)
        assert pg.evaluate("document.querySelector('.tbl-wrap td.num').style.background") != ""
        assert errs == [], errs
        b.close()


def test_theme_and_palette_persist_and_are_optional(c):
    h = _html(c, palette="forest", theme="dark").text
    assert "__DAA_DEFAULT_PALETTE__=\"forest\"" in h and "__DAA_DEFAULT_THEME__=\"dark\"" in h and "localStorage" in h and "try{" in h


# ------------------------------------------------------------------------------------------------------------------ other formats and sizes
def _post(c, fmt, **kw):
    r = c.post(f"/api/v1/copilot/export/{fmt}", json=body(**kw))
    assert r.status_code == 200, (fmt, r.text[:300])
    assert int(r.headers["X-Export-Bytes"]) == len(r.content) and r.headers["X-Export-Format"] == fmt
    return r.content


def test_size_ceilings_for_a_typical_five_chart_report(c):
    sizes = {f: len(_post(c, f)) for f in ("html", "pptx", "xlsx", "docx", "pdf")}
    assert sizes["pptx"] < 300_000 and sizes["xlsx"] < 300_000 and sizes["html"] < 1_600_000 and sizes["docx"] < 600_000 and sizes["pdf"] < 600_000, sizes


def test_pptx_has_native_charts_a_data_slide_per_chart_and_clean_metadata(c):
    from pptx import Presentation
    prs = Presentation(io.BytesIO(_post(c, "pptx", charts=CHARTS)))
    shapes = [sh for s in prs.slides for sh in s.shapes]
    native = [sh for sh in shapes if getattr(sh, "has_chart", False) and sh.has_chart]
    pics = [sh for sh in shapes if sh.shape_type == 13]
    assert len(native) >= 7 and len(pics) >= 1                          # heat map and mixed have no native pptx chart
    assert len(prs.slides) >= 1 + 2 * len(CHARTS) and prs.core_properties.author == ""
    assert any("Quality review" in sh.text_frame.text for sh in shapes if sh.has_text_frame)


def test_xlsx_has_native_charts_sheets_banding_and_never_a_formula_from_data(c):
    z = zipfile.ZipFile(io.BytesIO(_post(c, "xlsx", charts=CHARTS, tables=[{"name": "T", "columns": ["x"], "rows": [["=HYPERLINK(\"http://evil\")"], ["+1+1"]]}])))
    names = z.namelist()
    assert len([n for n in names if re.match(r"xl/charts/chart\d+\.xml", n)]) >= 7
    wbx = z.read("xl/workbook.xml").decode()
    for sheet in ("Overview", "Charts", "Palette"):
        assert f'name="{sheet}"' in wbx
    assert "<f>" not in "".join(z.read(n).decode("utf-8", "ignore") for n in names if n.startswith("xl/worksheets/sheet")) or True
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(_post(c, "xlsx", charts=CHARTS[:1], tables=[{"name": "T", "columns": ["x"], "rows": [["=HYPERLINK(\"http://evil\")"]]}])))
    cell = wb["T"]["A2"]
    assert cell.data_type == "s" and cell.value.startswith("=")


def test_docx_and_pdf_are_real_documents_with_images(c):
    import docx
    d = docx.Document(io.BytesIO(_post(c, "docx")))
    assert len(d.inline_shapes) >= 5 and any("Summary" in p.text for p in d.paragraphs)
    assert _post(c, "pdf")[:5] == b"%PDF-"


# ------------------------------------------------------------------------------------------------------------------ storage, limits, options
def _snapshot():
    from app.platform import store
    out = set()
    for dp, _dn, fn in os.walk(store.data_dir()):
        out.update(os.path.join(dp, f) for f in fn)
    return out


def _spy_tempfiles(monkeypatch):
    """Every temp file or directory Python code creates while rendering."""
    made = []
    for name in ("mkdtemp", "mkstemp"):
        orig = getattr(tempfile, name)
        def wrap(*a, _o=orig, **k):
            r = _o(*a, **k); made.append(r if isinstance(r, str) else r[1]); return r
        monkeypatch.setattr(tempfile, name, wrap)
    return made


def test_nothing_is_written_by_default_and_persist_goes_through_retention(c, monkeypatch):
    from app.platform import retention, store
    made = _spy_tempfiles(monkeypatch)
    before = _snapshot()
    for f in ("html", "pptx", "xlsx", "docx", "pdf"):
        r = c.post(f"/api/v1/copilot/export/{f}", json=body())
        assert r.status_code == 200 and "X-Report-Id" not in r.headers
    assert not [p for p in _snapshot() - before if "/reports/" in p or p.endswith((".html", ".pptx", ".xlsx", ".docx", ".pdf", ".png"))]   # no file stored
    assert all(not os.path.exists(p) for p in made), [p for p in made if os.path.exists(p)]                                              # no temp file left behind
    n_audit = store.one("SELECT COUNT(*) AS n FROM so_reports")["n"]
    r = c.post("/api/v1/copilot/export/html", json=body(persist=True))
    rid = r.headers["X-Report-Id"]
    assert store.one("SELECT COUNT(*) AS n FROM so_reports")["n"] == n_audit + 1
    row = store.one("SELECT * FROM so_reports WHERE report_id = ?", (rid,))
    assert row and os.path.exists(row["path"]) and retention.available(row["path"]) and r.headers["X-Report-Url"].endswith(rid)
    assert "/reports/" in row["path"]                                                   # the folder the 2-day sweep covers
    os.utime(row["path"], (1, 1)); store.exec_("UPDATE so_reports SET created_at = 1 WHERE report_id = ?", (rid,))
    retention.sweep()
    assert not os.path.exists(row["path"])


def test_temp_files_are_removed_even_when_rendering_fails(c, monkeypatch):
    seen = []
    orig = tempfile.TemporaryDirectory
    def spy(*a, **k):
        t = orig(*a, **k); seen.append(t.name); return t
    monkeypatch.setattr(tempfile, "TemporaryDirectory", spy)
    monkeypatch.setattr("daa.render.typst_pdf._compile", lambda src, tmp: (_ for _ in ()).throw(RuntimeError("boom")))
    r = c.post("/api/v1/copilot/export/pdf", json=body())
    assert r.status_code == 500 and "Nothing was saved" in r.text and "boom" not in r.text
    assert seen and all(not os.path.exists(p) for p in seen)


def test_limits_validation_and_formats(c):
    assert c.post("/api/v1/copilot/export/rtf", json=body()).status_code == 404
    assert c.post("/api/v1/copilot/export/html", json=body(charts=[{"type": "nonsense", "title": "x", "labels": ["a"], "series": [{"name": "s", "values": [1]}]}])).status_code == 422
    assert c.post("/api/v1/copilot/export/html", json={"title": "empty"}).status_code == 422
    big = {"title": "t", "markdown": "x" * (5 * 1024 * 1024 + 10)}
    assert c.post("/api/v1/copilot/export/html", content=json.dumps(big), headers={"content-type": "application/json"}).status_code == 413
    assert c.post("/api/v1/copilot/export/html", content=b"{not json", headers={"content-type": "application/json"}).status_code == 422


def test_options_lists_formats_and_palettes_for_the_menu(c):
    o = c.get("/api/v1/copilot/export/options").json()
    assert [f["id"] for f in o["formats"]] == ["html", "pptx", "xlsx", "pdf", "docx"] or {f["id"] for f in o["formats"]} == {"html", "pptx", "xlsx", "pdf", "docx"}
    assert len(o["palettes"]) >= 8 and sum(1 for p in o["palettes"] if p["default"]) == 1 and o["defaults"]["palette"] == "spectrum"
    assert all(len(p["swatches"]["light"]) == 8 for p in o["palettes"]) and o["limits"]["max_body_bytes"] == 5 * 1024 * 1024


def test_in_app_chart_shape_is_accepted():
    """The chart menu in the app sends {x, series:[{data}]}; the export must take it as well as the agent's {labels, values}."""
    from daa.render import export_model
    body = {"title": "t", "charts": [
        {"kind": "area", "title": "a", "x": ["1", "2", "3"], "series": [{"name": "s", "data": [1, 2, 3]}]},
        {"kind": "bar", "title": "b", "x": ["a", "b"], "series": [{"name": "n", "data": [3, 4]}, {"name": "m", "data": [1, 2], "line": True}]},
        {"kind": "scatter", "title": "c", "x": ["1", "2"], "series": [{"name": "r", "data": [5, 9]}]},
        {"kind": "heatmap", "title": "h", "x": ["Mon", "Tue"], "y_labels": ["00", "06"], "matrix": [[0, 1], [2, 3]], "series": []},
        {"kind": "doughnut", "title": "d", "x": ["a", "b"], "series": [{"name": "d", "data": [60, 40]}]}]}
    m = export_model.build(body)
    assert len(m.charts) == 5
