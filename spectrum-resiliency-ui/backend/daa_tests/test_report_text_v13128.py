"""Report and chart text (1.31.28): one normalisation for every renderer, and a page whose text fits.

The model supplies titles, labels, numbers and prose only. These tests pin what the renderers decide from that: which axis a title belongs to,
when values are percentages (and that a share axis stops at 100), how long category labels are laid out, that a title is printed once, that
markdown markers never leak, and (in headless Chromium, skipped when there is none) that nothing on the page overflows or is clipped.
"""
import json
import re
from pathlib import Path

import pytest

from conftest import make_config
from daa import filegen
from daa.render import common, export_model, html_export, html_report, normalise

TITLE = "Employee accounts, apartments, fiber and self-install orders fail most often by share of tested population"
LABELS = ["E3 disconnect date lag", "C2 apartments typed Single Family", "D1 fiber with HFC/UNKNOWN", "A3 excluded accounts at zero price", "F1c no campaign code",
          "E2 open self-install over 8 days", "G3 package no price", "B1c new build homes passed", "G2i internet not adding up"]
REAL = {"type": "horizontal_bar", "title": TITLE, "x_label": "", "y_label": "Check", "labels": LABELS,
        "series": [{"name": "% failing", "values": [100.0, 97.62, 78.47, 76.0, 75.29, 62.3, 57.98, 15.16, 6.88]}]}


@pytest.fixture(autouse=True)
def _cfg(tmp_path):
    make_config(tmp_path)


# ------------------------------------------------------------------------------------------------------------------ axis titles
def test_horizontal_chart_puts_the_category_title_on_the_category_axis():
    sp = filegen.validate_chart(REAL)
    assert sp["x_label"] == "Check"                      # x_label is the category axis for every renderer
    assert sp["y_label"] == "% failing"                  # the value axis is named after the only series, never anonymous
    again = filegen.validate_chart(sp)                   # a normalised spec is not second-guessed
    assert (again["x_label"], again["y_label"]) == ("Check", "% failing")


def test_axis_titles_written_as_seen_on_a_horizontal_chart_are_swapped_and_canonical_ones_kept():
    seen = filegen.validate_chart({"type": "horizontal_bar", "x_label": "Customers", "y_label": "Region", "labels": ["West", "East"], "series": [{"name": "n", "values": [5, 9]}]})
    assert (seen["x_label"], seen["y_label"]) == ("Region", "Customers")
    again = filegen.validate_chart(seen)
    assert (again["x_label"], again["y_label"]) == ("Region", "Customers")
    canon = filegen.validate_chart({"type": "horizontal_bar", "x_label": "Region", "y_label": "Revenue (USD)", "labels": ["West", "East"], "series": [{"name": "Revenue", "values": [5, 9]}]})
    assert (canon["x_label"], canon["y_label"]) == ("Region", "Revenue (USD)")
    vertical = filegen.validate_chart({"type": "bar", "x_label": "Month", "y_label": "Orders", "labels": ["Jan", "Feb"], "series": [{"name": "Orders", "values": [5, 9]}]})
    assert (vertical["x_label"], vertical["y_label"]) == ("Month", "Orders")


# ------------------------------------------------------------------------------------------------------------------ numbers
def test_percent_is_detected_and_a_share_axis_stops_at_100():
    vf = filegen.validate_chart(REAL)["value_format"]
    assert vf["kind"] == "percent" and vf["axis_max"] == 100 and vf["decimals"] == 1
    assert normalise.fmt_value(97.62, vf) == "97.6%" and normalise.fmt_value(100.0, vf) == "100%" and normalise.fmt_tick(25, vf) == "25%"
    stacked = filegen.validate_chart({"type": "stacked_bar", "y_label": "Share of orders (%)", "labels": ["a", "b"],
                                      "series": [{"name": "x", "values": [41.2, 44]}, {"name": "y", "values": [58.8, 56]}]})["value_format"]
    assert stacked["kind"] == "percent" and stacked["axis_max"] == 100
    by_format = filegen.validate_chart({"type": "bar", "number_format": "0.0%", "labels": ["a", "b"], "series": [{"name": "growth", "values": [140, 260]}]})["value_format"]
    assert by_format["kind"] == "percent" and "axis_max" not in by_format            # values above 100: the axis follows the data
    small = filegen.validate_chart({"type": "line", "labels": ["a", "b"], "series": [{"name": "Churn %", "values": [1.82, 2.04]}]})["value_format"]
    assert small["kind"] == "percent" and "axis_max" not in small                     # 2% is not drawn against a 100% axis


def test_counts_are_not_percentages_and_get_one_scale_per_chart():
    plain = filegen.validate_chart({"type": "bar", "title": "Open defects by team", "labels": ["a", "b"], "series": [{"name": "Defects", "values": [7, 42]}]})["value_format"]
    assert plain["kind"] == "number" and plain["decimals"] == 0
    big = filegen.validate_chart({"type": "bar", "labels": ["a", "b"], "series": [{"name": "Revenue", "values": [12450000, 980000]}]})["value_format"]
    assert big["unit"] == 1_000_000 and normalise.fmt_value(12450000, big) == "12.45M" and normalise.fmt_value(980000, big) == "0.98M"
    assert normalise.fmt_value(48211, {"unit": 1, "decimals": 0}) == "48,211"
    assert normalise.fmt_value(0.25, {"unit": 1, "decimals": 2}) == "0.25"
    # "rate" in a name counts only with values that can be percentages
    assert not normalise.detect_percent({"type": "bar", "labels": ["a"], "series": [{"name": "Error rate", "values": [1200.0]}]})


# ------------------------------------------------------------------------------------------------------------------ category labels
def test_long_labels_turn_columns_into_rows_but_short_or_dated_ones_do_not():
    long_ = ["Retail store walk-in customers", "Online self-service portal", "Inbound call centre agents", "Field technician upsell", "Third-party door to door partners", "Outbound telemarketing"]
    sp = filegen.validate_chart({"type": "bar", "labels": long_, "series": [{"name": "Orders", "values": [1, 2, 3, 4, 5, 6]}]})
    assert sp["horizontal"] is True and sp["auto_rows"] is True and sp["layout"]["reason"].endswith("categories as rows")
    assert not filegen.validate_chart({"type": "bar", "labels": ["Jan", "Feb", "Mar"], "series": [{"name": "n", "values": [1, 2, 3]}]})["horizontal"]
    days = [f"2026-08-{d:02d}" for d in range(1, 29)]
    assert not filegen.validate_chart({"type": "bar", "labels": days, "series": [{"name": "n", "values": list(range(28))}]})["horizontal"]
    assert not filegen.validate_chart({"type": "line", "labels": long_, "series": [{"name": "n", "values": [1, 2, 3, 4, 5, 6]}]})["horizontal"]


def test_png_label_gutter_wraps_to_two_lines_before_anything_is_cut():
    rows = filegen.category_ticks(LABELS, True, 8.0)
    assert rows["labels"] == LABELS                                  # every label of the real chart fits the gutter in full
    longer = filegen.category_ticks(["A check whose name is much longer than the gutter can hold on a single line"] * 3, True, 8.0)
    assert all(l.count("\n") == 1 and "…" not in l for l in longer["labels"])
    cut = filegen.category_ticks(["word " * 40] * 3, True, 8.0)
    assert all(l.count("\n") == 1 and l.endswith("…") for l in cut["labels"])
    cols = filegen.category_ticks([f"TBL_{i:02d}_CUSTOMER_ACCOUNT" for i in range(34)], False, 8.0)
    assert cols["rotation"] == 40 and 6.5 <= cols["fontsize"] <= 8 and cols["step"] == 2
    assert filegen.category_ticks(["Jan", "Feb", "Mar"], False, 8.0)["rotation"] == 0


@pytest.mark.parametrize("spec", [
    REAL,
    {"type": "bar", "title": "Net adds", "labels": ["West", "Central"], "series": [{"name": "Net adds", "values": [1250, -830]}]},
    {"type": "stacked_bar", "title": "Share", "y_label": "Share (%)", "labels": ["a", "b"], "series": [{"name": "x", "values": [40, 45]}, {"name": "y", "values": [60, 55]}]},
    {"type": "pie", "title": "Causes", "labels": [f"cause number {i} with a long name" for i in range(14)], "series": [{"name": "n", "values": list(range(1, 15))}]},
    {"type": "scatter", "title": "Rows vs rejects", "x_label": "Rows", "y_label": "Rejects", "series": [{"name": "runs", "values": [[1000, 5], [900000, 9]]}]},
    {"type": "treemap", "title": "Storage", "data": [{"name": "A_VERY_LONG_SCHEMA_NAME_THAT_DOES_NOT_FIT", "value": 8, "children": [{"name": "X", "value": 5}, {"name": "Y", "value": 3}]}, {"name": "B", "value": 1}]},
    {"type": "bar", "title": "One", "labels": ["Today"], "series": [{"name": "Defects", "values": [7]}]},
])
def test_matplotlib_draws_every_shape_of_chart(spec):
    png = filegen.chart_png(filegen.validate_chart(spec))
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 5000


# ------------------------------------------------------------------------------------------------------------------ text hygiene
def test_markdown_markers_and_repeated_spaces_do_not_leak_into_titles_or_cells():
    assert normalise.clean_text("##  **Orders by   channel**  and `segment`") == "Orders by channel and segment"
    assert normalise.clean_text("- __Net adds__\tby region ##") == "Net adds by region"
    assert normalise.clean_text("__init__ stays") == "__init__ stays"
    assert normalise.clean_text("-5% change") == "-5% change" and normalise.clean_text("- 5 items") == "- 5 items"
    assert normalise.clean_cell("  **failed**  twice ") == "failed twice" and normalise.clean_cell(12.5) == 12.5 and normalise.clean_cell(None) is None
    sp = filegen.validate_chart({"type": "bar", "title": "**Orders**  by `channel`", "labels": ["**Retail**", "Online  portal"], "series": [{"name": "`orders`", "values": [1, 2]}]})
    assert sp["title"] == "Orders by channel" and sp["labels"] == ["Retail", "Online portal"] and sp["series"][0]["name"] == "orders"


def test_glued_sentences_are_separated_only_where_it_is_safe():
    assert normalise.clean_text("Checks ran on accounts.The share is highest") == "Checks ran on accounts. The share is highest"
    assert normalise.fix_prose("see `users.Name` in the table.Next step is here") == "see `users.Name` in the table. Next step is here"
    for untouched in ("select a.Name from t", "EDW_DW.Customer is loaded daily", "version 2.Next", "open file.Xlsx. then", "e.g.Foo is fine here", "a.b.Class is used here"):
        assert normalise.fix_prose(untouched) == untouched
    nodes = common.parse_markdown("Billing ran on 5 accounts.The share is high.\n\n- first item.Second sentence here")
    assert nodes[0]["text"] == "Billing ran on 5 accounts. The share is high." and nodes[1]["items"] == ["first item. Second sentence here"]


def test_numbers_typed_in_a_narrative_table_are_right_aligned_with_separators():
    md = "| Check | Tested | **Share** | Year | Account id |\n|---|---|---|---|---|\n| **E3** lag | 5200 | 97.62% | 2026 | 88120045 |\n| G2i | 1204551 | 6.88% | 2025 | 88120046 |"
    out = html_report.markdown_html(md)
    assert "**" not in out and "<th class=\"num\">Share</th>" in out
    assert '<td class="num">5,200</td>' in out and '<td class="num">1,204,551</td>' in out
    assert '<td class="num">2026</td>' in out and '<td class="num">88120045</td>' in out          # years and ids are names, not amounts
    assert "<strong>E3</strong> lag" in out
    t = common.clean_table({"columns": ["**Check**", "Rows"], "rows": [["`a`  b", "12000"], ["c", "900"]]}, group=True)
    assert t["columns"] == ["Check", "Rows"] and t["rows"] == [["a b", "12,000"], ["c", "900"]]


# ------------------------------------------------------------------------------------------------------------------ the title, once
def _visible(page: str) -> str:
    return re.sub(r"<script\b.*?</script>|<style\b.*?</style>", "", page, flags=re.S)


def test_same_text_ignores_case_and_punctuation_and_sees_containment():
    assert normalise.same_text("Detail", "detail.") and normalise.same_text(TITLE, TITLE.upper() + "!")
    assert normalise.same_text("Orders by fulfilment channel", "Figure: orders by fulfilment channel, 2026")
    assert not normalise.same_text("Orders", "Orders by channel") and not normalise.same_text("", "x")
    assert normalise.caption_for("  Employee accounts, apartments, fiber and self-install orders fail most often by share of tested population. ", TITLE) == ""
    assert normalise.caption_for("Source: Q-12, October snapshot", TITLE) == "Source: Q-12, October snapshot"


def test_a_chart_exported_alone_shows_its_title_once_in_one_column():
    page = html_export.render_export(export_model.build({"title": TITLE, "chart": REAL})).decode()
    vis = _visible(page)
    assert vis.count(TITLE) == 2                                   # <title> and the headline; not the contents card, the chart or a caption
    assert "<nav" not in vis and 'class="wrap single"' in vis and "<figcaption" not in vis
    assert '<h2 class="sr-only">' in vis                           # no "Charts" heading with a number badge for one chart
    assert '<div class="sub">% failing by Check</div>' in vis      # what the axes show, under the headline
    charts = json.loads(re.search(r"window.__DAA_CHARTS__ = (\[.*?\]);</script>", page, re.S).group(1))
    assert charts[0]["hide_title"] is True and charts[0]["spec"]["title"] == TITLE     # still there for the download name, the PNG and screen readers
    for kept in ('id="dx-theme"', 'id="dx-palette"', "Download PNG", "Download CSV", "Data labels", "View data"):
        assert kept in page


def test_a_report_with_sections_keeps_its_contents_and_drops_only_repeating_captions():
    body = {"title": "Quality review", "markdown": "## Summary\n\nText.", "charts": [REAL, {**REAL, "title": "Second chart"}],
            "tables": [{"name": "Detail", "caption": "Detail", "columns": ["a", "b"], "rows": [["x", 1]]}, {"name": "Runs", "caption": "Runs of the nightly job, October", "columns": ["a"], "rows": [["x"]]}]}
    vis = _visible(html_export.render_export(export_model.build(body)).decode())
    assert '<nav class="toc"' in vis and 'class="wrap"' in vis and "sr-only\">Summary" not in vis
    assert vis.count("<figcaption") == 1 and "Runs of the nightly job, October</figcaption>" in vis
    ctx = html_report._Ctx()
    assert "<figcaption" not in ctx.chart(filegen.validate_chart(REAL), TITLE.lower())
    assert "<figcaption>Source: Q-12</figcaption>" in ctx.chart(filegen.validate_chart(REAL), "Source: Q-12")


def test_chart_height_follows_the_rows_and_never_exceeds_the_cap():
    assert html_report.chart_height(filegen.validate_chart(REAL)) == 130 + 34 * 9
    many = filegen.validate_chart({"type": "horizontal_bar", "labels": [f"row {i}" for i in range(80)], "series": [{"name": "n", "values": list(range(80))}]})
    assert html_report.chart_height(many) == 760 and "max-height:88vh" in html_report.CSS
    assert html_report.chart_height(filegen.validate_chart({"type": "line", "labels": ["a", "b"], "series": [{"name": "n", "values": [1, 2]}]})) == 420


# ------------------------------------------------------------------------------------------------------------------ in the browser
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


FULL = {"title": "Billing quality review, third pass", "subtitle": "Nine checks on the October snapshot",
        "markdown": "## Summary\n\nBilling checks ran on **1,204,551** accounts.The failure share is highest for employee accounts.\n\n"
                    "| Check | Tested | Comment |\n|---|---|---|\n| E3 disconnect date lag | 5200 | Every tested account has a disconnect date later than the order close date, which points at the nightly job |\n",
        "kpis": [{"label": "Accounts tested", "value": "1.2M", "delta": "+3%", "tone": "good"}],
        "charts": [REAL,
                   {"type": "stacked_bar", "title": "Share of orders by install type per month", "x_label": "Month", "y_label": "Share of orders (%)", "labels": ["Jun", "Jul", "Aug"],
                    "series": [{"name": "Self-install", "values": [41.2, 44, 47.5]}, {"name": "Technician", "values": [58.8, 56, 52.5]}]},
                   {"type": "pie", "title": "Failures by root cause", "labels": [f"Root cause number {i} with a long name" for i in range(12)], "series": [{"name": "Failures", "values": list(range(12, 0, -1))}]},
                   {"type": "line", "title": "Daily orders, August to October", "x_label": "Day", "y_label": "Orders", "labels": [f"2026-{m:02d}-{d:02d}" for m in (8, 9, 10) for d in range(1, 31)],
                    "series": [{"name": "Orders", "values": [900 + (i * 37) % 700 for i in range(90)]}]}],
        "tables": [{"name": "Detail", "columns": ["Check", "Tested accounts", "Status", "Note"],
                    "rows": [[l, 5200 + i * 9100, "failed", "A long note that explains what was seen in the data for this check and why it matters to billing accuracy."] for i, l in enumerate(LABELS)]}]}

GEOMETRY = """() => {
  const out = {overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth, clipped: [], outside: []};
  const vw = document.documentElement.clientWidth;
  document.querySelectorAll('h1,h2,h3,figcaption,.sub,.dx-bar,.dx-bar button,.dx-ctools button,.kpi .v,.kpi .l,nav.toc a,table.data td:not(.num)').forEach(e => {
    if (!e.offsetParent || e.classList.contains('sr-only')) return;
    if (e.scrollWidth > e.clientWidth + 1) out.clipped.push(e.tagName + ':' + e.textContent.slice(0, 40));
  });
  document.querySelectorAll('header.cover,section.sec,.chart,.chart canvas,.dx-ctools,.dx-bar,.tbl-wrap,figure').forEach(e => {
    const r = e.getBoundingClientRect(); if (r.width && (r.left < -1 || r.right > vw + 1)) out.outside.push(e.tagName + '.' + e.className);
  });
  document.querySelectorAll('.chart').forEach(e => { const p = e.parentElement.getBoundingClientRect(), r = e.getBoundingClientRect();
    if (r.right > p.right + 1 || r.height > window.innerHeight) out.outside.push('chart ' + e.id + ' ' + Math.round(r.height)); });
  return out; }"""


def _open(chromium, tmp_path, body, width, height=900, dark=False):
    f = tmp_path / f"p{width}.html"
    f.write_bytes(html_export.render_export(export_model.build(body)))
    page = chromium.new_page(viewport={"width": width, "height": height})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f.as_uri())
    page.wait_for_function('document.documentElement.getAttribute("data-dx-ready") === "1"')
    if dark:
        page.evaluate("window.daaExport.set('dark')")
    page.wait_for_timeout(700)
    return page, errors


@pytest.mark.parametrize("width,dark", [(1440, False), (390, False), (390, True), (768, False)])
def test_nothing_overflows_or_is_clipped_on_a_full_report(chromium, tmp_path, width, dark):
    page, errors = _open(chromium, tmp_path, FULL, width, 844 if width == 390 else 900, dark)
    geo = page.evaluate(GEOMETRY)
    page.close()
    assert errors == [] and geo == {"overflow": 0, "clipped": [], "outside": []}


@pytest.mark.parametrize("width", [1440, 390])
def test_the_single_chart_page_fits_and_the_chart_text_is_whole(chromium, tmp_path, width):
    page, errors = _open(chromium, tmp_path, {"title": TITLE, "chart": REAL}, width, 844 if width == 390 else 900)
    geo = page.evaluate(GEOMETRY)
    info = page.evaluate("""() => { const el = document.getElementById('ch1'), o = el.__chart.getOption(), y = o.yAxis[0], x = o.xAxis[0];
        const f = y.axisLabel.formatter, shown = y.data.map(l => f ? f(l) : l);
        return {w: el.clientWidth, shown, yName: y.name, xName: x.name, xMax: x.max, tick: x.axisLabel.formatter(50), title: o.title && o.title[0] && o.title[0].text,
                label: o.series[0].data[1].label.formatter({value: 97.62}), left: o.grid[0].left, bar: document.querySelector('.dx-bar').getBoundingClientRect().height,
                h1: parseFloat(getComputedStyle(document.querySelector('h1')).fontSize), toc: !!document.querySelector('nav.toc')}; }""")
    page.close()
    assert errors == [] and geo == {"overflow": 0, "clipped": [], "outside": []}
    assert info["yName"] == "Check" and info["xName"] == "% failing" and info["xMax"] == 100 and info["tick"] == "50%" and info["label"] == "97.6%"
    assert not info["title"] and not info["toc"]                                         # the headline carries the title; one column
    assert [s.replace("\n", " ") for s in info["shown"]] == LABELS                        # no category label is cut, on a phone either
    assert all(s.count("\n") <= 1 for s in info["shown"])
    if width == 390:
        assert any("\n" in s for s in info["shown"]) and info["h1"] <= 22 and info["bar"] <= 60      # labels wrap; small headline; the Display bar is one row
    else:
        assert all("\n" not in s for s in info["shown"]) and info["h1"] >= 28


def test_chart_titles_wrap_inside_the_chart_and_the_page_builder_matches_the_python_rules(chromium, tmp_path):
    specs = [filegen.validate_chart(c) for c in FULL["charts"]]
    raw = [dict(REAL), {"type": "horizontal_bar", "x_label": "Customers", "y_label": "Region", "labels": ["West", "East"], "series": [{"name": "n", "values": [5, 9]}]},
           {"type": "bar", "labels": ["a", "b"], "series": [{"name": "Revenue", "values": [12450000, 980000]}]},
           {"type": "line", "labels": ["a", "b"], "series": [{"name": "Churn %", "values": [1.82, 2.04]}]}]
    f = tmp_path / "spec.html"
    f.write_text("<!doctype html><meta charset='utf-8'><script>" + html_report._vendor("echarts.min.js") + "</script><script>"
                 + (html_report.STATIC / "echarts-spec.js").read_text(encoding="utf-8") + "</script>", encoding="utf-8")
    page = chromium.new_page(viewport={"width": 800, "height": 600})
    page.goto(f.as_uri())
    got = page.evaluate("""(raw) => raw.map(sp => { const o = daaChartOption(sp, {width: 700, height: 420});
        const h = sp.horizontal || sp.type === 'horizontal_bar', cat = h ? o.yAxis : o.xAxis, val = h ? o.xAxis : o.yAxis;
        const top = Math.max.apply(null, sp.series[0].values);
        return {cat: cat.name || '', val: val.name || '', max: val.max === undefined ? null : val.max, top: val.axisLabel.formatter(top)}; })""", raw)
    for sp, g in zip(raw, got):                                          # the JS fallback for specs that never met validate_chart agrees with Python
        v = filegen.validate_chart(sp)
        assert (g["cat"], g["val"]) == (v["x_label"], v["y_label"])
        assert g["max"] == v["value_format"].get("axis_max")
        assert g["top"] == normalise.fmt_tick(max(sp["series"][0]["values"]), v["value_format"])
    wrapped = page.evaluate("""(specs) => { const c = document.createElement('canvas').getContext('2d'); c.font = '600 15px -apple-system, BlinkMacSystemFont, "SF Pro Text", Inter, "Segoe UI", system-ui, Arial, sans-serif';
        return specs.map(sp => [320, 700].map(w => { const o = daaChartOption(sp, {width: w, height: 420}); const lines = o.title.text.split('\\n');
            return {w, lines, widest: Math.max.apply(null, lines.map(l => c.measureText(l).width)), gridTop: o.grid ? o.grid.top : null, legendTop: o.legend && o.legend.top}; })); }""", specs)
    page.close()
    for sp, per_width in zip(specs, wrapped):
        for r in per_width:
            assert " ".join(r["lines"]) == sp["title"]                   # every word of the title is drawn
            assert r["widest"] <= r["w"] - 16 - 40 + 1                   # and no line reaches the save icon or the edge
            if r["gridTop"] is not None:
                assert r["gridTop"] >= 6 + 20 * len(r["lines"]) + 16     # the plot starts below the last title line
            if isinstance(r["legendTop"], (int, float)) and r["gridTop"] is not None:
                assert 6 + 20 * len(r["lines"]) <= r["legendTop"] < r["gridTop"]      # the legend sits between the title and the plot


# ---- 1.31.34: a chart option the library refuses is made drawable, so a report never shows an empty chart box ----
def test_a_second_axis_that_was_never_defined_and_a_raw_option_without_axes_still_draw(chromium, tmp_path):
    labels = [f"2025-{m:02d}" for m in range(1, 13)]
    a, b = [360000 - 4000 * m for m in range(12)], [11600 - 130 * m for m in range(12)]
    base = {"type": "line", "labels": labels, "series": [{"name": "Lines", "values": a}, {"name": "Lines per day", "values": b}]}
    specs = [
        {**base, "options": {"series": [{"yAxisIndex": 0}, {"yAxisIndex": 1}]}},                      # what left the chart area blank: axis 1 does not exist
        {**base, "options": {"series": {"smooth": True}}},                                            # one object styles every series; it used to replace them
        {"type": "mixed", "labels": labels, "series": [{"name": "Lines", "values": a, "type": "bar"}, {"name": "Per day", "values": b, "type": "line", "yAxisIndex": 1}]},
        {"type": "custom", "option": {"series": [{"type": "line", "data": a}]}},                      # a raw option with no axes at all
        {"type": "custom", "option": {"xAxis": {"type": "category", "data": labels}, "yAxis": {"type": "value"},
                                      "series": [{"type": "bar", "data": a}, {"type": "line", "yAxisIndex": 1, "data": b}]}},
        {"type": "custom", "option": {"series": [{"type": "pie", "data": [{"name": "x", "value": 3}, {"name": "y", "value": 5}]}]}},      # not cartesian: left alone
    ]
    clean = [filegen.validate_chart(s) for s in specs]
    html = html_report.render_markdown_html("Text\n\n" + "\n\n".join(f"[[chart:{i + 1}]]" for i in range(len(clean))) + "\n", "Charts", clean)
    f = tmp_path / "charts.html"
    f.write_bytes(html)
    page = chromium.new_page(viewport={"width": 1200, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f.as_uri())
    page.wait_for_timeout(900)
    got = page.evaluate("""() => [...document.querySelectorAll('.chart')].map(el => { const c = el.querySelector('canvas'); if (!c) return {canvas: false, text: el.textContent};
        const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let ink = 0;
        for (let i = 0; i < d.length; i += 40) if (d[i + 3] > 0 && (d[i] < 235 || d[i + 1] < 235 || d[i + 2] < 235)) ink++;
        const o = echarts.getInstanceByDom(el).getOption();
        return {canvas: true, ink, series: o.series.length, y: (o.yAxis || []).length}; })""")
    page.close()
    assert not errors, errors
    assert len(got) == len(specs) and all(g["canvas"] and g["ink"] > 400 for g in got), got
    assert [g["series"] for g in got] == [2, 2, 2, 1, 2, 1]
    assert got[0]["y"] == 2 and got[4]["y"] == 2 and got[3]["y"] == 1 and got[5]["y"] == 0          # the missing second axis was added; a pie got none


# ---- 1.31.35: the credential scan leaves the product's own chart library alone ----
def test_the_credential_scan_of_a_built_html_report_does_not_break_the_chart_library(chromium, tmp_path):
    from app.security import files as sec
    spec = filegen.validate_chart({"type": "bar", "labels": ["UG/DG", "Install"], "series": [{"name": "ORDER_LINES", "values": [1866525, 1209598]}]})
    page_html = html_report.render_markdown_html("Sales by category. The service password=Zx9!kqLm27pW must never appear.\n\n[[chart:1]]\n", "Report", [spec])
    out = sec.scrub_bytes("html", page_html, "file").decode("utf-8")       # what store_file does to every generated HTML file
    lib = html_report._vendor("echarts.min.js")
    assert "_placeToken=function(" in lib and lib in out                     # the library is in the file byte for byte
    assert "Zx9!kqLm27pW" not in out and "[redacted" in out                  # and a credential in the content is still removed
    assert out.count("[redacted") == page_html.decode("utf-8").count("Zx9!kqLm27pW")
    f = tmp_path / "scrubbed.html"
    f.write_text(out, encoding="utf-8")
    page = chromium.new_page(viewport={"width": 1200, "height": 800})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f.as_uri())
    page.wait_for_timeout(900)
    got = page.evaluate("() => ({lib: typeof echarts, canvas: !!document.querySelector('.chart canvas'), series: (echarts.getInstanceByDom(document.querySelector('.chart')).getOption().series || []).length})")
    page.close()
    assert not errors and got == {"lib": "object", "canvas": True, "series": 1}, (errors, got)
