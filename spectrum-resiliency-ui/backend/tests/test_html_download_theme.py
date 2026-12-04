"""The downloaded HTML report: the Display bar (dark/light toggle, Colours picker) is wired in the file itself, works from file://, and the colour set drives the page."""
import glob
import os

import pytest

os.environ["COX_EH_DEMO"] = "1"

from daa.render import export_model, html_export, palettes


def _page(theme="light") -> str:
    m = export_model.Model(title="E", markdown="# Hi\n\ntext", kpis=[{"label": "a", "value": "1"}],
                           tables=[{"name": "T", "columns": ["a", "status"], "rows": [["x", "ok"]]}], palette=palettes.PALETTES[0], theme=theme)
    return html_export.render_export(m).decode("utf-8")


def test_toggle_picker_handlers_and_variables_are_in_the_file():
    h = _page()
    assert 'id="dx-theme"' in h and 'id="dx-palette"' in h
    assert 'getElementById("dx-theme")' in h and 'addEventListener("click"' in h and 'getElementById("dx-palette")' in h
    assert "--c1" in h and 'html[data-theme="dark"]' in h and "data-pal-user" in h
    assert "__DAA_PALETTES__" in h and "localStorage" in h and "try{" in h                 # storage failing (file://, sandbox, private window) is caught
    import re
    nonce = re.search(r'script-src \'nonce-([^\']+)\'', h).group(1)
    assert h.count(f'<script nonce="{nonce}"') >= 3 and "<script>" not in h                     # every script carries the nonce the policy allows


def test_every_palette_is_offered():
    h = _page()
    for p in palettes.PALETTES:
        assert p["id"] in h


CHROME = glob.glob("/opt/pw-browsers/chromium-*/chrome-linux*/chrome")


@pytest.mark.skipif(not CHROME, reason="Playwright chromium not installed")
def test_clicking_the_toggle_and_picking_colours_changes_the_computed_page(tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    f = tmp_path / "r.html"
    f.write_text(_page(), encoding="utf-8")
    with pw.sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME[0], args=["--no-sandbox"])
        pg = b.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto("file://" + str(f))
        snap = lambda: pg.evaluate("[document.documentElement.dataset.theme, getComputedStyle(document.body).backgroundColor, getComputedStyle(document.querySelector('header.cover')).backgroundImage,"
                                   " getComputedStyle(document.querySelector('.kpi')).borderTopColor]")
        a = snap()
        pg.click("#dx-theme")
        d = snap()
        assert a[0] == "light" and d[0] == "dark" and a[1] != d[1]
        other = [o for o in pg.evaluate("[...document.querySelectorAll('#dx-palette option')].map(o=>o.value)") if o != "spectrum"][0]
        pg.select_option("#dx-palette", other)
        c = snap()
        assert c[2] != d[2] and c[3] != d[3]                              # the cover and the KPI accent follow the colour set
        pg.click("#dx-theme")
        assert snap()[0] == "light"
        assert errs == []
        b.close()
