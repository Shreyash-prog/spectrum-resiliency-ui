"""The agent team round trip in demo mode: plan -> tests -> guard -> run -> critic -> fix."""
import os

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

from fastapi.testclient import TestClient  # noqa: E402

PW = "Spectrum!Demo2026"


@pytest.fixture(scope="module")
def c(tmp_path_factory):
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as cl:
        tok = cl.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": PW}).json()["token"]
        cl.headers.update({"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"})
        yield cl


def _ask(c, role, md, **kw):
    p = c.post("/api/v1/verity/prompt", json={"role": role, "metadata": md, **kw}).json()
    assert p["end_marker"] in p["prompt"]
    text = c.post("/api/v1/verity/demo-reply", json={"prompt": p["prompt"], "role": role}).json()["text"]
    r = c.post("/api/v1/verity/parse", json={"role": role, "text": text})
    assert r.status_code == 200, r.text
    return r.json(), p["prompt"]


def test_full_agent_round(c):
    md = c.post("/api/v1/ai-reliability/discover", json={"env": "DEV", "schema": "CHARTER", "table": "LABOR_SNAPSHOT_INT", "sample_size": 20}).json()
    plan, prompt = _ask(c, "planner", md)
    assert "TABLE: CHARTER.LABOR_SNAPSHOT_INT" in prompt and len(plan["plan"]) >= 4
    qa, prompt = _ask(c, "qa", md, plan=plan["plan"])
    assert "<<<PLAN_JSON" in prompt and "Read-only" in prompt
    tests = qa["tests"]
    assert len(tests) == len(plan["plan"]) and all(t["sql"].upper().startswith("SELECT") for t in tests)
    checks = c.post("/api/v1/verity/guard", json={"tests": tests}).json()["checks"]
    assert all(ch["ok"] for ch in checks)
    rep = c.post("/api/v1/ai-reliability/evaluate", json={"env": "DEV", "schema": "CHARTER", "table": "LABOR_SNAPSHOT_INT", "tests": tests}).json()["report"]
    entries = rep["entries"] if "entries" in rep else rep["tests"]
    results = [{"id": e["id"], "title": e["title"], "category": e["category"], "status": e["status"], "observed": e["observed"], "error": e.get("error"), "sql": e["sql"]} for e in entries]
    crit, _ = _ask(c, "critic", md, results=results)
    assert {v["id"] for v in crit["verdicts"]} == {t["id"] for t in tests}
    assert crit["overall"] and crit["missing"]


def test_guard_blocks_dml_and_multiple_statements(c):
    bad = [{"id": "X1", "sql": "DELETE FROM CHARTER.T"}, {"id": "X2", "sql": "SELECT 1 FROM DUAL; DROP TABLE CHARTER.T"},
           {"id": "X3", "sql": "UPDATE CHARTER.T SET A = 1"}, {"id": "OK", "sql": "WITH x AS (SELECT 1 n FROM DUAL) SELECT n FROM x"}]
    checks = {ch["id"]: ch for ch in c.post("/api/v1/verity/guard", json={"tests": bad}).json()["checks"]}
    assert not checks["X1"]["ok"] and not checks["X2"]["ok"] and not checks["X3"]["ok"] and checks["OK"]["ok"]


def test_parse_tolerates_prose_and_fences(c):
    text = 'Sure! Here you go:\n```json\n{"tests": [{"id": "T1", "sql": "SELECT 1 FROM DUAL;", "expected": "= 1",}]}\n```\n===QA_END==='
    r = c.post("/api/v1/verity/parse", json={"role": "qa", "text": text}).json()
    assert r["tests"][0]["sql"] == "SELECT 1 FROM DUAL"
