"""Usage is shown to people in tokens and a percent of their allowance; dollars are for administrators only.
Price arithmetic is pinned to https://platform.claude.com/docs/en/about-claude/pricing (read 2026-11-13, USD per million tokens):
  Sonnet 5.5  input 2, 5m cache write 2.50, 1h cache write 4, cache read 0.10, output 10
  Sonnet 4.5  input 3, 5m cache write 3.75, 1h cache write 6, cache read 0.30, output 15"""
import json
import os

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"
PW = "Spectrum!Demo2026"
USAGE = {"input_tokens": 10_000, "output_tokens": 2_000, "cache_creation_input_tokens": 20_000, "cache_read_input_tokens": 500_000,
         "cache_creation": {"ephemeral_5m_input_tokens": 20_000, "ephemeral_1h_input_tokens": 0}}


@pytest.fixture(scope="module")
def app_ctx(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-usage"))
    from fastapi.testclient import TestClient
    from app.platform import store
    store._PATH = None
    from app.unified import app
    with TestClient(app) as c:
        yield app, c


def client(app, email):
    from fastapi.testclient import TestClient
    c = TestClient(app)
    h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
    assert c.post("/api/v1/auth/login", json={"email": email, "password": PW}, headers=h).status_code == 200
    h["X-CSRF-Token"] = c.cookies.get("so_csrf")
    return c, h


def _no_dollars(o):
    if isinstance(o, dict):
        for k, v in o.items():
            assert not (k.endswith("_usd") or k == "usd"), k
            _no_dollars(v)
    elif isinstance(o, list):
        for v in o:
            _no_dollars(v)


def test_list_price_matches_the_official_table():
    from app.copilot import budget
    # 10k*2 + 2k*10 + 20k*2.5 + 500k*0.10 = 20,000 + 20,000 + 50,000 + 50,000 = 140,000 micro-dollars
    assert budget.list_price_usd("claude-sonnet-5-5", USAGE) == pytest.approx(0.14)
    one_h = {**USAGE, "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 20_000}}
    assert budget.list_price_usd("sonnet", one_h) == pytest.approx(0.17)                     # 1h write is 4, not 2.50
    # Sonnet 4.5: 30,000 + 30,000 + 75,000 + 150,000 = 285,000
    assert budget.list_price_usd("claude-sonnet-4-5", USAGE) == pytest.approx(0.285)
    assert budget.list_price_usd("claude-opus-4-5", USAGE) == pytest.approx((50_000 + 50_000 + 125_000 + 250_000) / 1e6)
    assert budget.list_price_usd("unknown-model", USAGE) == 0.0


def test_token_categories_are_disjoint_and_total_counts_all_four():
    from app.copilot import budget
    t = budget.token_counts(USAGE)
    assert t == {"input": 10_000, "output": 2_000, "cache_write": 20_000, "cache_read": 500_000, "total": 532_000}


def test_percent_is_dollars_over_dollar_limit_and_tokens_are_all_four(app_ctx, monkeypatch):
    from app.copilot import budget
    from app.platform import store
    store.exec_("DELETE FROM so_llm_usage")
    store.exec_("DELETE FROM so_llm_budget")
    monkeypatch.setenv("SO_CLAUDE_MONTHLY_BUDGET_USD", "25")
    monkeypatch.setenv("SO_CLAUDE_BUDGET_SCOPE", "user")
    budget.record("p@x.com", "DEV", None, "claude", 0.5, USAGE, "sonnet")
    s = budget.summary("p@x.com")
    assert s["percent"] == 2.0 and s["tokens"]["total"] == 532_000 and s["tokens"]["cache_write"] == 20_000
    _no_dollars(s)
    budget.record("p@x.com", "DEV", None, "claude", 25.0, {}, "sonnet")
    assert budget.summary("p@x.com")["percent"] == 102.0                                       # not clamped: passing the allowance is visible
    adm = budget.summary("p@x.com", admin=True)
    assert adm["spent_usd"] == 25.5 and adm["budget_usd"] == 25


def test_missing_cost_falls_back_to_list_price(app_ctx):
    from app.copilot import budget
    from app.platform import store
    store.exec_("DELETE FROM so_llm_usage")
    budget.record("q@x.com", "DEV", None, "claude", 0.0, USAGE, "claude-sonnet-5-5")
    assert budget.spent("q@x.com") == pytest.approx(0.14)


def test_non_admin_api_has_no_dollar_fields_and_admin_does(app_ctx):
    from app.copilot import budget
    c, h = client(app_ctx[0], "editor@cox.com")
    budget.record("editor@cox.com", "DEV", None, "claude", 0.3, USAGE, "sonnet")
    body = c.get("/api/v1/copilot/budget", headers=h).json()
    _no_dollars(body)
    assert body["tokens"]["total"] >= 532_000 and "percent" in body and body["can_change"] is False
    assert "by_user" not in body
    a, ha = client(app_ctx[0], "admin@cox.com")
    ab = a.get("/api/v1/copilot/budget?view=admin", headers=ha).json()
    assert "spent_usd" in ab and "budget_usd" in ab and any(u["actor"] == "editor@cox.com" and u["cost_usd"] >= 0.3 for u in ab["by_user"])


def test_scrub_removes_dollars_from_events_and_messages():
    from app.copilot import budget
    ev = {"type": "answer", "answer": {"engine": {"used": "claude", "cost_usd": 0.4, "tokens": {"input_tokens": 5}}}}
    out = budget.scrub(ev)
    _no_dollars(out)
    assert out["answer"]["engine"]["tokens"] == {"input_tokens": 5} and ev["answer"]["engine"]["cost_usd"] == 0.4   # original untouched
    _no_dollars(budget.scrub({"type": "notice", "estimate_usd": 0.5, "text": "x"}))


def test_budget_messages_carry_no_dollars(app_ctx, monkeypatch):
    from app.copilot import budget
    from app.platform import store
    store.exec_("DELETE FROM so_llm_usage")
    store.exec_("DELETE FROM so_llm_budget")
    monkeypatch.setenv("SO_CLAUDE_MONTHLY_BUDGET_USD", "1")
    budget.record("m@x.com", "DEV", None, "claude", 1.2, USAGE, "sonnet")
    why = budget.check("m@x.com")
    assert why and "$" not in why and "120%" in why
    for n in budget.due_notices("m@x.com"):
        assert "$" not in n["text"]


def _dollar_keys(o, path=""):
    if isinstance(o, dict):
        return [f"{path}.{k}" for k in o if str(k).endswith("_usd") or k in ("usd", "estimate_usd")] + [x for k, v in o.items() for x in _dollar_keys(v, f"{path}.{k}")]
    if isinstance(o, list):
        return [x for i, v in enumerate(o) for x in _dollar_keys(v, f"{path}[{i}]")]
    return []


def test_the_insight_agent_page_gets_no_dollar_field_for_anyone_and_tokens_per_day():
    """1.31.37: the two calls the Insight Agent page makes carry tokens and percent only, administrators included. Dollars stay on the Control Room view."""
    import inspect
    import sys
    mod = sys.modules[__name__]
    src = inspect.getsource(mod)
    assert "view=admin" in src                                            # the admin view is what the earlier tests in this file read dollars from
    from fastapi.testclient import TestClient
    from app.unified import app
    from app.copilot import budget
    with TestClient(app) as c:
        for email in ("admin@cox.com", "editor@cox.com"):
            h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
            c.cookies.clear()
            assert c.post("/api/v1/auth/login", json={"email": email, "password": "Spectrum!Demo2026"}, headers=h).status_code == 200
            h["X-CSRF-Token"] = c.cookies.get("so_csrf")
            budget.record(email, "DEV", None, "claude", cost_usd=0.25, usage={"input_tokens": 1000, "output_tokens": 500, "cache_read_input_tokens": 200, "cache_creation_input_tokens": 100}, reason="test")
            page = c.get("/api/v1/copilot/budget", headers=h).json()
            details = c.get("/api/v1/copilot/usage/details", headers=h).json()
            assert _dollar_keys(page) == [] and _dollar_keys(details) == [], email
            assert "by_user" not in page and "$" not in str(page) and "$" not in str({k: v for k, v in details.items() if k != "credits"})
            for body in (page, details):
                today = body["daily"][0]
                assert len(body["daily"]) == 14 and today["total"] >= 1800 and today["input"] >= 1000 and today["output"] >= 500 and today["answers"] >= 1
                assert [d["day"] for d in body["daily"]] == sorted((d["day"] for d in body["daily"]), reverse=True) and body["daily"][-1]["total"] == 0
        admin_view = c.get("/api/v1/copilot/budget?view=admin", headers=h).status_code                     # the editor asking for the admin view still gets none
        assert admin_view == 200 and _dollar_keys(c.get("/api/v1/copilot/budget?view=admin", headers=h).json()) == []
