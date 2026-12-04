"""Real server: DAA_HOME pointed at an install without vendor/echarts.min.js, the HTML report builder failed and the agent wrote a chart-less page."""
import importlib
import os


def test_a_daa_home_without_vendor_files_falls_back_to_the_shipped_copy(tmp_path, monkeypatch):
    (tmp_path / "static").mkdir()                                   # an old install: a static folder with no vendor/
    monkeypatch.setenv("DAA_HOME", str(tmp_path))
    from daa import _paths
    importlib.reload(_paths)
    try:
        assert _paths.STATIC == _paths.BUNDLED_STATIC
        assert (_paths.static_path("vendor", "echarts.min.js")).exists()
        from daa.render import html_report
        importlib.reload(html_report)
        assert "echarts" in html_report._vendor("echarts.min.js")[:2000].lower() or len(html_report._vendor("echarts.min.js")) > 100_000
    finally:
        monkeypatch.delenv("DAA_HOME", raising=False)
        importlib.reload(_paths)


def test_a_complete_daa_home_is_still_used(tmp_path, monkeypatch):
    (tmp_path / "static" / "vendor").mkdir(parents=True)
    (tmp_path / "static" / "vendor" / "echarts.min.js").write_text("/* custom */")
    monkeypatch.setenv("DAA_HOME", str(tmp_path))
    from daa import _paths
    importlib.reload(_paths)
    try:
        assert _paths.STATIC == tmp_path / "static"
        assert _paths.static_path("vendor", "echarts.min.js").read_text() == "/* custom */"
    finally:
        monkeypatch.delenv("DAA_HOME", raising=False)
        importlib.reload(_paths)
