"""Budget rules: a notice at 80% and at 100% (each once a month), a hard stop for NEW runs at 100% with an administrator override, and an estimate before a run
so a single run cannot overshoot silently. A run already in flight is never touched by the cap."""
import os

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"
os.environ["SO_CLAUDE_MONTHLY_BUDGET_USD"] = "25"


@pytest.fixture(scope="module")
def ctx(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-budget-rules"))
    from app.platform import store
    store._PATH = None
    store.init() if hasattr(store, "init") else None
    from fastapi.testclient import TestClient
    from app.unified import app
    with TestClient(app):
        yield


def test_estimate_uses_recent_runs_then_defaults(ctx):
    from app.copilot import budget
    who = "rules1@cox.com"
    e = budget.estimate(who, "deep", "sonnet")
    assert e["usd"] == 3.0 and e["basis"] == "a typical run" and e["crosses"] is False
    for c in (2.0, 2.2, 1.8):
        budget.record(who, "DEV", None, "claude", c, {}, "sonnet", "t")
    e = budget.estimate(who, "auto", "sonnet")
    assert e["usd"] == 2.0 and "last 3 runs" in e["basis"]
    assert budget.estimate(who, "deep", "sonnet")["usd"] > budget.estimate(who, "fast", "sonnet")["usd"]


def test_estimate_warns_when_a_run_would_cross_the_cap(ctx):
    from app.copilot import budget
    who = "rules2@cox.com"
    budget.record(who, "DEV", None, "claude", 24.0, {}, "sonnet", "t")
    e = budget.estimate(who, "deep", "sonnet")
    assert e["crosses"] is True and e["remaining_usd"] == 1.0


def test_notices_at_80_and_100_percent_once_each(ctx):
    from app.copilot import budget
    who = "rules3@cox.com"
    assert budget.due_notices(who) == []
    budget.record(who, "DEV", None, "claude", 20.5, {}, "sonnet", "t")           # 82%
    n = budget.due_notices(who)
    assert [x["level"] for x in n] == [80] and "80%" in n[0]["text"]
    assert budget.due_notices(who) == []                                          # only once
    budget.record(who, "DEV", None, "claude", 5.0, {}, "sonnet", "t")            # over 100%
    n = budget.due_notices(who)
    assert [x["level"] for x in n] == [100] and "paused" in n[0]["text"]


def test_hard_stop_at_100_percent_and_the_admin_override(ctx):
    from app.copilot import budget
    who = "rules4@cox.com"
    assert budget.check(who) is None
    budget.record(who, "DEV", None, "claude", 25.0, {}, "sonnet", "t")
    why = budget.check(who)
    assert why and "paused" in why
    assert budget.summary(who)["blocked"] is True
    out = budget.set_override(who, "admin@cox.com", 24)
    assert out["hours"] == 24 and budget.check(who) is None and budget.summary(who)["override_until"]
    budget.clear_override(who, "admin@cox.com")
    assert budget.check(who) is not None


def test_only_an_administrator_can_override_over_http(ctx):
    from fastapi.testclient import TestClient
    from app.unified import app
    h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
    c = TestClient(app)
    assert c.post("/api/v1/auth/login", json={"email": "editor@cox.com", "password": "Spectrum!Demo2026"}, headers=h).status_code == 200
    h["X-CSRF-Token"] = c.cookies.get("so_csrf")
    assert c.post("/api/v1/copilot/budget/override", json={"hours": 24}, headers=h).status_code == 403
    a = TestClient(app)
    ha = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
    assert a.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": "Spectrum!Demo2026"}, headers=ha).status_code == 200
    ha["X-CSRF-Token"] = a.cookies.get("so_csrf")
    r = a.post("/api/v1/copilot/budget/override", json={"email": "editor@cox.com", "hours": 6}, headers=ha)
    assert r.status_code == 200 and r.json()["hours"] == 6
