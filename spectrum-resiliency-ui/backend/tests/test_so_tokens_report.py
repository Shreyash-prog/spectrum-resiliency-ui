"""bin/so tokens-report and the usage rows it reads (route + Memory mode), and the 1.31.19 defaults."""
from __future__ import annotations

import time

import pytest


@pytest.fixture()
def st(tmp_path, monkeypatch):
    monkeypatch.setenv("SO_DATA_DIR", str(tmp_path))
    from app.platform import store
    store.init(tmp_path / "t.db", reset=True)
    return store


def test_record_keeps_memory_and_route_and_report_groups_them(st, capsys):
    from app.copilot import budget
    from app.tools import tokens_report
    budget.record("a@x.com", "DEV", None, "claude", 0.5, {"input_tokens": 1000, "output_tokens": 500, "cache_read_input_tokens": 4000}, "sonnet", "q", memory="learn", route="claude:fast")
    budget.record("a@x.com", "DEV", None, "claude", 1.0, {"input_tokens": 3000, "output_tokens": 1000}, "sonnet", "q", memory="off", route="claude:deep")
    budget.record("a@x.com", "DEV", None, "reused", memory="learn", route="reused")
    budget.record("a@x.com", "DEV", None, "claude", 0.2, {"input_tokens": 10, "output_tokens": 10}, "sonnet", "old row")          # before 1.31.19: no memory, no route
    st.exec_("INSERT INTO so_llm_usage (at, month, actor, engine, cost_usd) VALUES (?,?,?,?,?)", (time.time() - 40 * 86400, "2026-01", "a@x.com", "claude", 9))   # older than 14 days
    data = tokens_report.collect(14)
    routes = {r["grp"]: r for r in data["route"]}
    assert set(routes) == {"claude:fast", "claude:deep", "reused", "claude"}
    assert routes["claude:fast"]["i"] + routes["claude:fast"]["o"] == 1500 and routes["claude:fast"]["c"] == 4000
    assert {r["grp"] for r in data["memory"]} == {"learn", "off", "(not recorded)"}
    out = tokens_report.render(data, 14)
    assert "By route" in out and "By memory mode" in out and "claude:deep" in out and "4 answers recorded" in out
    assert budget.avg_tokens("a@x.com") == int((1500 + 4000 + 4000 + 20) / 3)      # all four token categories, not just input + output


def test_empty_report_says_so(st):
    from app.tools import tokens_report
    assert "Nothing recorded yet" in tokens_report.render(tokens_report.collect(14), 14)


def test_defaults_and_overrides(monkeypatch):
    from app.copilot import modes
    for k in ("SO_DAA_MEMORY", "SO_DAA_THINKING"):
        monkeypatch.delenv(k, raising=False)
    assert modes.default_memory(True) == "learn" and modes.default_memory(False) == "use" and modes.default_thinking() == "check"
    monkeypatch.setenv("SO_DAA_MEMORY", "off"); monkeypatch.setenv("SO_DAA_THINKING", "deep")
    assert modes.default_memory(True) == "off" and modes.default_thinking() == "deep"
    monkeypatch.setenv("SO_DAA_MEMORY", "bogus")
    assert modes.default_memory(True) == "learn"


def test_runtime_settings_use_the_defaults(monkeypatch):
    from app.daa_bridge import runtime
    for k in ("SO_DAA_MEMORY", "SO_DAA_THINKING"):
        monkeypatch.delenv(k, raising=False)
    cfg = runtime.build_config()
    assert cfg.settings.memory_default == "learn" and cfg.settings.thinking_default == "check"
