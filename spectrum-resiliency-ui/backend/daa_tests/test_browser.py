"""Headless Chromium rendering (skipped when no Chromium is available in the sandbox)."""
import pytest

from daa import browser, filegen
from conftest import make_config


@pytest.fixture
def cfg(tmp_path):
    c = make_config(tmp_path)
    browser._state.update({"checked": False, "path": None, "reason": ""})
    return c


def _need_browser():
    if not browser.available():
        pytest.skip(f"no chromium: {browser.status()['reason']}")


def test_use_chromium_false_disables(tmp_path):
    make_config(tmp_path, use_chromium=False)
    browser._state.update({"checked": False, "path": None, "reason": ""})
    assert browser.available() is False and "use_chromium" in browser.status()["reason"]


def test_chart_png_echarts(cfg):
    _need_browser()
    spec = filegen.validate_chart({"type": "bar", "title": "Accounts", "labels": ["a", "b", "c"], "series": [{"name": "n", "values": [3, 5, 2]}]})
    png = browser.chart_png(spec, 600, 400)
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 5000
    # every chart type renders through the ECharts path without JS errors
    for c in [{"type": "treemap", "data": [{"name": "A", "value": 5}, {"name": "B", "children": [{"name": "b1", "value": 2}]}]},
              {"type": "sankey", "nodes": ["x", "y"], "links": [{"source": "x", "target": "y", "value": 3}]},
              {"type": "gauge", "value": 42, "min": 0, "max": 100, "unit": "%"},
              {"type": "heatmap", "labels": ["m1", "m2"], "y_labels": ["r1"], "series": [{"values": [[1, 2]]}]}]:
        assert browser.chart_png(filegen.validate_chart(c), 500, 400)[:4] == b"\x89PNG"


def test_mermaid_png_and_errors(cfg):
    _need_browser()
    png = browser.mermaid_png("erDiagram\n  ORDER ||--o{ LINE : has\n  ORDER { int id PK }\n")
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 3000
    with pytest.raises(RuntimeError):
        browser.mermaid_png("this is not mermaid ((( ")


def test_print_html_pdf_offline(cfg):
    _need_browser()
    html = "<html><body><h1>Report</h1><img src='http://example.com/x.png'><p>body</p></body></html>"
    pdf = browser.print_html_pdf(html)
    assert pdf[:4] == b"%PDF"
