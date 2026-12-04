"""Claude spend control: local first, Claude only when needed, lean limits, reuse, monthly budget."""
import json
import os

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"
PW = "Spectrum!Demo2026"


@pytest.fixture(scope="module")
def app_ctx(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-budget"))
    from fastapi.testclient import TestClient
    from app.platform import store
    store._PATH = None
    from app.unified import app
    with TestClient(app) as c:
        yield app, c


class FakeClaude:
    """Stands in for the Claude CLI provider: reports a cost like Claude Code's result event."""
    name = "claude_cli"

    def __init__(self, cost=0.2):
        self.cost, self.calls = cost, []

    def available(self, email):
        return None

    def describe(self):
        return "fake"

    def answer(self, question, ctx, cancelled):
        self.calls.append({"q": question, "limits": ctx.get("limits"), "evidence": ctx.get("evidence")})
        yield {"type": "text", "delta": "Deeper analysis."}
        yield {"type": "done", "cost_usd": self.cost, "usage": {"input_tokens": 1200, "output_tokens": 300, "cache_read_input_tokens": 900}}


@pytest.fixture()
def fake(monkeypatch, app_ctx):
    from app.copilot import providers
    from app.platform import store
    store.exec_("DELETE FROM so_llm_usage")
    store.exec_("DELETE FROM so_llm_cache")
    f = FakeClaude()
    monkeypatch.setitem(providers._PROVIDERS, "claude_cli", f)
    monkeypatch.setenv("SO_CLAUDE_MONTHLY_BUDGET_USD", "25")
    return f


def client(app, email):
    from fastapi.testclient import TestClient
    c = TestClient(app)
    h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
    assert c.post("/api/v1/auth/login", json={"email": email, "password": PW}, headers=h).status_code == 200
    h["X-CSRF-Token"] = c.cookies.get("so_csrf")
    return c, h


def ask(c, h, q, ctx=None):
    evs = []
    with c.stream("POST", "/api/v1/copilot/ask", json={"question": q, "context": ctx or {}}, headers=h) as r:
        assert r.status_code == 200
        for line in r.iter_lines():
            if line.startswith("data: "):
                evs.append(json.loads(line[6:]))
    ans = next(e for e in evs if e["type"] == "answer")["answer"]
    return ans, "".join(e.get("delta", "") for e in evs if e["type"] == "text")


@pytest.mark.parametrize("q", ["Give me today's health summary", "Why is Work Order Fact late?", "Which incidents are open?",
                               "SELECT * FROM ETL_AUDIT.LOAD_RUN_AUDIT", "Explain anomalies in labor snapshot over the last 60 days"])
def test_covered_questions_never_call_claude(app_ctx, fake, q):
    c, h = client(app_ctx[0], "editor@cox.com")
    ans, _ = ask(c, h, q)
    assert fake.calls == [] and ans["engine"]["used"] == "local" and "cost_usd" not in ans["engine"]


def test_open_ended_question_goes_to_claude_lean_with_evidence(app_ctx, fake):
    c, h = client(app_ctx[0], "editor@cox.com")
    ans, text = ask(c, h, "What seasonal pattern do weekend volumes follow across regions?")
    assert len(fake.calls) == 1 and ans["engine"]["used"] == "claude" and "cost_usd" not in ans["engine"]      # dollars never reach a non-administrator
    assert ans["engine"]["tokens"]["input_tokens"] == 1200
    lim = fake.calls[0]["limits"]
    assert lim["single_pass"] and lim["max_turns"] <= 30 and lim["effort"] == "high" and lim["model"] == "sonnet"
    assert isinstance(fake.calls[0]["evidence"], list)        # evidence engine's facts handed over, not re-queried
    assert "Deeper analysis." in text
    a, ha = client(app_ctx[0], "admin@cox.com")
    adm, _ = ask(a, ha, "What seasonal pattern do weekend volumes follow across regions in the south?")
    assert "cost_usd" in adm["engine"]                                  # an administrator still gets the per-run cost
    from app.platform import store
    row = store.one("SELECT * FROM so_llm_usage WHERE engine = 'claude' ORDER BY usage_id DESC LIMIT 1")
    assert row["cost_usd"] == 0.2 and row["input_tokens"] == 1200 and row["cache_read_tokens"] == 900


def test_deep_dive_on_request_and_reuse_is_free(app_ctx, fake):
    c, h = client(app_ctx[0], "editor@cox.com")
    a1, _ = ask(c, h, "Why is Work Order Fact late?", {"deep": True})
    assert a1["engine"]["used"] == "claude" and len(fake.calls) == 1
    a2, t2 = ask(c, h, "why is work order fact late", {"deep": True})
    assert a2["engine"]["used"] == "reused" and len(fake.calls) == 1 and "no new cost" in t2
    b, hb = client(app_ctx[0], "viewer@cox.com")                # reuse is per person
    a3, _ = ask(b, hb, "Why is Work Order Fact late?", {"deep": True})
    assert a3["engine"]["used"] == "claude" and len(fake.calls) == 2


def test_budget_blocks_claude_and_falls_back(app_ctx, fake, monkeypatch):
    monkeypatch.setenv("SO_CLAUDE_MONTHLY_BUDGET_USD", "0.6")
    c, h = client(app_ctx[0], "editor@cox.com")
    a1, _ = ask(c, h, "deep dive: Why is Work Order Fact late?")
    assert a1["engine"]["used"] == "claude"                     # 0.20 spent, 0.40 left < 0.50 reserve
    a2, t2 = ask(c, h, "deep dive: Why did contact dictionary load zero rows?")
    assert a2["engine"]["used"] == "local" and "allowance" in a2["engine"]["claude_skipped"] and "$" not in a2["engine"]["claude_skipped"] and len(fake.calls) == 1
    assert a2["facts"] and "Claude was not used" in t2           # still a full evidence answer
    s = c.get("/api/v1/copilot/budget", headers=h).json()
    assert s["blocked"] and s["warn"] and s["percent"] == 33.3 and "by_user" not in s and "spent_usd" not in s      # 0.20 of 0.60, shown as a percent only
    b, hb = client(app_ctx[0], "viewer@cox.com")                # per-user scope: someone else still has budget
    assert not b.get("/api/v1/copilot/budget", headers=hb).json()["blocked"]


def test_org_scope_shares_one_pool(app_ctx, fake, monkeypatch):
    monkeypatch.setenv("SO_CLAUDE_MONTHLY_BUDGET_USD", "0.6")
    monkeypatch.setenv("SO_CLAUDE_BUDGET_SCOPE", "org")
    c, h = client(app_ctx[0], "editor@cox.com")
    ask(c, h, "deep dive: Why is Work Order Fact late?")
    b, hb = client(app_ctx[0], "viewer@cox.com")
    a, _ = ask(b, hb, "deep dive: Why is Work Order Fact late?")
    assert a["engine"]["used"] == "local" and len(fake.calls) == 1


def test_admin_sees_usage_by_user_and_no_claude_in_demo(app_ctx):
    from app.copilot import providers
    c, h = client(app_ctx[0], "admin@cox.com")
    s = c.get("/api/v1/copilot/budget?view=admin", headers=h).json()
    assert "by_user" in s and s["profile"]["model"] == "sonnet" and s["budget_usd"] == 25
    assert providers._PROVIDERS["claude_cli"].available("admin@cox.com")           # DEMO never calls Claude
    ans, _ = ask(c, h, "What seasonal pattern do weekend volumes follow across regions?")
    assert ans["engine"]["used"] == "local" and ans["engine"]["claude_skipped"]


def test_daa_limits_only_tighten():
    from daa import claude_runner
    import inspect
    assert "limits" in inspect.signature(claude_runner.run_question).parameters
    src = inspect.getsource(claude_runner.run_question)
    assert "min(int(plan.get(\"max_turns\")" in src and "single_pass" in src


def test_only_an_admin_sets_a_users_dollar_limit(app_ctx, fake, monkeypatch):
    from app.platform import store
    store.exec_("DELETE FROM so_llm_budget")
    monkeypatch.setenv("SO_CLAUDE_MONTHLY_BUDGET_USD", "0.6")
    c, h = client(app_ctx[0], "editor@cox.com")
    ask(c, h, "deep dive: Why is Work Order Fact late?")                       # 0.20 of 0.60: blocked by the reserve
    assert c.get("/api/v1/copilot/budget", headers=h).json()["blocked"]
    assert c.put("/api/v1/copilot/budget", json={"budget_usd": 40}, headers=h).status_code == 403          # people cannot raise their own
    assert c.put("/api/v1/copilot/budget", json={"budget_usd": 40, "email": "editor@cox.com"}, headers=h).status_code == 403
    a, ha = client(app_ctx[0], "admin@cox.com")
    r = a.put("/api/v1/copilot/budget", json={"budget_usd": 40, "email": "editor@cox.com"}, headers=ha)
    assert r.status_code == 200 and r.json()["is_admin"]
    mine = next(u for u in a.get("/api/v1/copilot/budget?view=admin", headers=ha).json()["by_user"] if u["actor"] == "editor@cox.com")
    assert mine["limit_usd"] == 40 and mine["has_own_limit"] and mine["tokens"]["total"] > 0
    after = c.get("/api/v1/copilot/budget", headers=h).json()
    assert not after["blocked"] and not after["can_change"] and "budget_usd" not in after
    x, _ = ask(c, h, "deep dive: Why did contact dictionary load zero rows?")
    assert x["engine"]["used"] == "claude" and len(fake.calls) == 2
    b, hb = client(app_ctx[0], "viewer@cox.com")                               # only that person's limit changed
    assert a.get("/api/v1/copilot/budget?view=admin", headers=ha).json()["default_budget_usd"] == 0.6
    assert not b.get("/api/v1/copilot/budget", headers=hb).json()["blocked"]
    assert a.put("/api/v1/copilot/budget", json={"budget_usd": 5000, "email": "editor@cox.com"}, headers=ha).status_code == 400   # above the ceiling
    assert a.put("/api/v1/copilot/budget", json={"budget_usd": -1}, headers=ha).status_code == 422
    d = a.put("/api/v1/copilot/budget", json={"budget_usd": 1.0, "email": "*default*"}, headers=ha).json()   # the default for everyone without their own
    assert d["default_budget_usd"] == 1.0
    nocsrf = {k: v for k, v in ha.items() if k != "X-CSRF-Token"}
    assert a.put("/api/v1/copilot/budget", json={"budget_usd": 50}, headers=nocsrf).status_code in (401, 403)
    assert any(r["action"] == "CLAUDE_BUDGET_SET" and r["actor"] == "admin@cox.com" for r in store.rows("SELECT * FROM so_audit"))
    store.exec_("DELETE FROM so_llm_budget")


def test_org_pool_cap_is_admin_only(app_ctx, fake, monkeypatch):
    from app.platform import store
    store.exec_("DELETE FROM so_llm_budget")
    monkeypatch.setenv("SO_CLAUDE_BUDGET_SCOPE", "org")
    c, h = client(app_ctx[0], "editor@cox.com")
    assert c.put("/api/v1/copilot/budget", json={"budget_usd": 60}, headers=h).status_code == 403
    assert not c.get("/api/v1/copilot/budget", headers=h).json()["can_change"]
    a, ha = client(app_ctx[0], "admin@cox.com")
    assert a.put("/api/v1/copilot/budget", json={"budget_usd": 60}, headers=ha).json()["budget_usd"] == 60
    assert a.get("/api/v1/copilot/budget?view=admin", headers=ha).json()["budget_usd"] == 60      # the pool applies to everyone


def test_memory_off_makes_each_question_stand_alone(app_ctx, fake):
    c, h = client(app_ctx[0], "editor@cox.com")
    evs = []
    with c.stream("POST", "/api/v1/copilot/ask", json={"question": "Why did contact dictionary load zero rows?", "context": {}}, headers=h) as r:
        for line in r.iter_lines():
            if line.startswith("data: "):
                evs.append(json.loads(line[6:]))
    cid = next(e for e in evs if e["type"] == "conversation")["conversation_id"]
    def follow(memory):
        out = []
        with c.stream("POST", "/api/v1/copilot/ask", json={"question": "compare with last week", "conversation_id": cid, "context": {"memory": memory}}, headers=h) as r:
            for line in r.iter_lines():
                if line.startswith("data: "):
                    out.append(json.loads(line[6:]))
        return next(e for e in out if e["type"] == "answer")["answer"]
    assert follow("use").get("product_id") == "contact-dictionary"          # the follow-up uses the conversation
    assert follow("off").get("product_id") in (None, "")                    # memory off: no carried-over product
    from app.platform import store
    assert any((store.jload(r["detail"]) or {}).get("memory") == "off" for r in store.rows("SELECT detail FROM so_audit WHERE action = 'ASK'"))


def test_summary_reports_monthly_tokens_with_the_same_scope():
    from app.copilot import budget
    from app.platform import store
    a = "tokens.user@spectrum.com"
    before = budget.summary(a)["tokens"]["total"]
    budget.record(a, "DEV", None, "claude", 0.5, usage={"input_tokens": 1200, "output_tokens": 300, "cache_read_input_tokens": 9000}, model="opus")
    t = budget.summary(a)["tokens"]
    assert set(t) == {"input", "output", "cache_write", "cache_read", "total"} and t["total"] == t["input"] + t["output"] + t["cache_write"] + t["cache_read"]
    assert t["total"] - before == 1500 + 9000 and t["cache_read"] >= 9000


def test_a_long_brief_with_the_allowance_used_says_it_was_not_run_instead_of_profiling_a_table(app_ctx, fake, monkeypatch):
    monkeypatch.setenv("SO_CLAUDE_MONTHLY_BUDGET_USD", "0.01")
    c, h = client(app_ctx[0], "editor@cox.com")
    brief = ("Continuing the collections recovery analysis. Same rules: read-only SELECT; grouped rows with counts, never a bare scalar. "
             "R1 rebuild the cohort match using UPPER(TRIM(serial)) on both sides and report the three groups. R2 group the unmatched serials by length and character class. "
             "R3 repeat the format profile on the history partition. R4 search the data dictionary for MAC columns. End by stating plainly whether it is a join problem.")
    before = len(fake.calls)
    a, t = ask(c, h, brief)
    assert a["engine"]["used"] == "local" and "allowance" in a["engine"]["claude_skipped"] and len(fake.calls) == before
    assert t.lstrip().startswith("**This request was not run.**") and "the evidence engine answered instead" not in t
    assert not a["facts"] and not a["tables"]                         # no unrelated playbook output presented as the answer
