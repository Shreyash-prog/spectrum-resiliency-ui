"""Fast / Deep / Auto, the config-driven model list with per-environment allow-lists, the context meter and the token expiry estimate."""
import os
import time

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"
PW = "Spectrum!Demo2026"

from app.copilot import modes  # noqa: E402


def test_auto_picks_fast_for_lookups_and_deep_for_investigations():
    assert modes.classify("how many rows loaded today in CHARTER.ACCOUNT?")[0] == "fast"
    m, why = modes.classify("why did the contact dictionary volume drop and compare it with last week")
    assert m == "deep" and why
    assert modes.classify("x" * 400)[0] == "deep"
    assert modes.classify("what is the status? and who owns it?")[0] == "deep"          # two questions in one


def test_resolve_uses_asked_mode_defaults_and_validates_model(monkeypatch):
    monkeypatch.delenv("SO_CLAUDE_MODELS_PROD", raising=False)
    monkeypatch.delenv("SO_CLAUDE_DEEP_MODEL", raising=False)
    p = modes.resolve({"mode": "deep"}, "anything", "DEV")
    assert p["mode"] == "deep" and p["asked"] == "deep" and p["model"] == "sonnet"      # no silent move to a dearer model
    monkeypatch.setenv("SO_CLAUDE_DEEP_MODEL", "opus")
    assert modes.resolve({"mode": "deep"}, "anything", "DEV")["model"] == "opus"        # an administrator opts in
    p = modes.resolve({"mode": "fast"}, "anything", "DEV")
    assert p["model"] == "sonnet"
    p = modes.resolve({"mode": "auto"}, "how many rows?", "DEV")
    assert p["asked"] == "auto" and p["mode"] == "fast" and p["auto_reason"]
    assert modes.resolve({"mode": "nonsense"}, "how many rows?", "DEV")["asked"] == "auto"


def test_environment_allow_list_restricts_models(monkeypatch):
    monkeypatch.setenv("SO_CLAUDE_MODELS_PROD", "sonnet")
    assert [m["id"] for m in modes.allowed("PROD")] == ["sonnet"]
    assert {m["id"] for m in modes.allowed("DEV")} == {"sonnet", "opus", "haiku"}
    with pytest.raises(ValueError):
        modes.resolve({"model": "opus"}, "q", "PROD")
    monkeypatch.setenv("SO_CLAUDE_DEEP_MODEL", "opus")
    assert modes.resolve({"mode": "deep"}, "q", "PROD")["model"] == "sonnet"            # Deep falls back to what PROD allows


def test_models_come_from_configuration(monkeypatch):
    monkeypatch.setenv("SO_CLAUDE_MODELS", "claude-x-1|X One|3|2|1|123000;claude-x-2|X Two|1|3|3|456000")
    ms = modes.models()
    assert [m["id"] for m in ms] == ["claude-x-1", "claude-x-2"] and ms[0]["context"] == 123000 and ms[1]["intelligence"] == 3


def test_fast_trims_the_tool_budget_deep_keeps_it(monkeypatch):
    lim = {"model": "sonnet", "effort": "high", "max_turns": 30, "time_budget_sec": 600, "single_pass": True}
    f = modes.apply(lim, {"mode": "fast", "model": "sonnet"})
    d = modes.apply(lim, {"mode": "deep", "model": "opus"})
    assert f["max_turns"] == 8 and f["effort"] == "low" and f["time_budget_sec"] == 240
    assert d["max_turns"] == 30 and d["model"] == "opus" and d["effort"] == "high"


def test_context_meter_counts_history_and_flags_near_full():
    msgs = [{"role": "user", "content": "q" * 400, "payload": None}, {"role": "assistant", "content": "a" * 4000, "payload": '{"answer": {"provenance": [{"purpose": "count rows"}]}}'}]
    u = modes.context_usage(msgs, "sonnet", "DEV")
    assert u["window"] == 200000 and u["estimate"] and u["breakdown"]["history"] == 1100 and u["breakdown"]["tool_results"] > 0 and not u["near_full"]
    big = modes.context_usage([{"role": "user", "content": "x" * 700000, "payload": None}], "sonnet", "DEV")
    assert big["near_full"] and big["percent"] >= 80


@pytest.fixture(scope="module")
def web(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-modes"))
    os.environ["SO_LOGS_DIR"] = str(tmp_path_factory.mktemp("logs-modes"))
    from fastapi.testclient import TestClient
    from app.platform import store
    store._PATH = None
    from app.unified import app
    with TestClient(app) as c:
        h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
        assert c.post("/api/v1/auth/login", json={"email": "editor@cox.com", "password": PW}, headers=h).status_code == 200
        h["X-CSRF-Token"] = c.cookies.get("so_csrf")
        yield c, h


def test_models_and_context_endpoints(web):
    c, h = web
    r = c.get("/api/v1/copilot/models", headers=h).json()
    assert r["default_fast"] == "sonnet" and r["default_deep"] in ("sonnet", "opus") and {m["id"] for m in r["models"]} >= {"sonnet", "opus"} and set(r["explain"]) == {"fast", "deep", "auto"}
    ctx = c.get("/api/v1/copilot/context", headers=h).json()
    assert ctx["used"] > 0 and ctx["percent"] < 5 and ctx["estimate"] is True


def test_ask_rejects_a_model_the_environment_does_not_allow(web, monkeypatch):
    c, h = web
    monkeypatch.setenv("SO_CLAUDE_MODELS_DEV", "sonnet")
    r = c.post("/api/v1/copilot/ask", json={"question": "how many rows?", "context": {"model": "opus", "mode": "deep"}}, headers=h)
    assert r.status_code == 400 and "not allowed" in r.json()["detail"]


def test_token_status_reports_fingerprint_and_expiry_estimate(web):
    from app.copilot import claude_direct
    from app.platform import secrets
    c, h = web
    secrets.put("editor@cox.com", claude_direct.KIND, "sk-ant-oat01-" + "a" * 60, account="Claude Code seat", meta={})
    s = c.get("/api/v1/copilot/claude/status", headers=h).json()
    assert s["connected"] and s["hint"].endswith("aaaa") and s["expires_estimate_days"] in (364, 365) and s["expiry_warning"] is False and s["expiry_is_estimate"]
    from app.platform import store
    store.exec_("UPDATE so_user_secrets SET created_at = ? WHERE owner = ? AND kind = ?", (time.time() - 350 * 86400, "editor@cox.com", claude_direct.KIND))
    s = c.get("/api/v1/copilot/claude/status", headers=h).json()
    assert s["expiry_warning"] is True and s["expires_estimate_days"] <= 15


def test_method_playbooks_follow_the_kind_of_question():
    from app.copilot import methods
    assert methods.select("Why did Contact Dictionary load zero rows yesterday?") == ["root_cause"]
    assert "quality_audit" in methods.select("run a data quality audit of CHARTER.ACCOUNT")
    assert "reconciliation" in methods.select("compare source to target counts for the labor feed")
    assert "time_series" in methods.select("show the weekday trend and baseline")
    b = methods.block("Why did the labor load fall by half?")
    assert "Root-cause investigation" in b and "Check before you answer" in b and "[End of method]" in b
    assert methods.block("hi") == ""                                           # a short plain question gets no method block
    assert len(methods.select("why did it drop and compare vs last week, audit quality trend", limit=2)) == 2
    from app.copilot import claude_direct
    p = claude_direct.build_prompt("Why is Work Order Fact late?", {"evidence": []}, facts=[], page={}, agent=True)
    assert "[Method" in p and p.rstrip().endswith("Why is Work Order Fact late?")


def test_report_charts_share_one_canvas_and_diagrams_draw_without_a_browser():
    """Two charts in one report are the same size, and a Mermaid flowchart becomes a picture even when the server has no browser (it used to print the source)."""
    import io
    from PIL import Image
    from daa.render import common, flowchart
    def px(b): return Image.open(io.BytesIO(b)).size
    wide = Image.new("RGB", (1200, 649), "white"); tall = Image.new("RGB", (700, 600), "white")
    out = []
    for im in (wide, tall):
        buf = io.BytesIO(); im.save(buf, "PNG"); out.append(common.uniform_png(buf.getvalue()))
    assert px(out[0]) == px(out[1]) == (common.CHART_W, common.CHART_H)
    g = flowchart.parse("flowchart LR\n A[Source] --> B[(Target table)]\n C[Late job] -->|MERGE no check| B\n style C fill:#FDE2DF,stroke:#C0302F")
    assert set(g["nodes"]) == {"A", "B", "C"} and len(g["edges"]) == 2 and g["edges"][1][2] == "MERGE no check" and g["nodes"]["B"]["shape"] == "cyl"
    png = flowchart.render_png("flowchart TD\n A --> B\n B --> C\n C --> A")        # a cycle does not break the layout
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert flowchart.render_png("erDiagram\n A ||--o{ B : has") is None              # other kinds fall back to the source


def test_deep_run_that_ran_no_new_queries_says_so():
    from app.copilot import modes
    assert modes.deep_check("deep", 0)["code"] == "deep_no_queries"
    assert modes.deep_check("deep", 1)["code"] == "deep_no_crosscheck"
    assert modes.deep_check("deep", 2) is None and modes.deep_check("fast", 0) is None
