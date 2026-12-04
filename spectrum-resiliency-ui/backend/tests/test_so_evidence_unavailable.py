"""A live warehouse without the evidence views (ETL_AUDIT.*): pages get a 503 with the setup message, the Analyst
explains instead of failing, and a question that matches no product or table asks what was meant."""
import json
import os

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"
os.environ["SO_HOUSEKEEPING"] = "0"
PW = "Spectrum!Demo2026"


@pytest.fixture(scope="module")
def app_ctx(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-ev"))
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


def ask(c, h, q):
    evs = []
    with c.stream("POST", "/api/v1/copilot/ask", json={"question": q, "context": {}}, headers=h) as r:
        for line in r.iter_lines():
            if line.startswith("data:"):
                evs.append(json.loads(line[5:]))
    return evs, "".join(e.get("delta", "") for e in evs if e.get("type") == "text")


def test_missing_evidence_views_are_explained(app_ctx, monkeypatch):
    app, _ = app_ctx
    from app.resiliency import engine, warehouse as wh
    monkeypatch.setenv("SO_EVIDENCE_SCHEMA", "CHARTER")
    hint = wh.evidence_hint()
    assert "CHARTER.LOAD_RUN_AUDIT" in hint and "SO_EVIDENCE_SCHEMA" in hint
    assert wh.evidence_sql("SELECT * FROM ETL_AUDIT.LOAD_RUN_AUDIT") == "SELECT * FROM CHARTER.LOAD_RUN_AUDIT"

    def boom(sql, params):
        raise wh.EvidenceUnavailable(hint + " (ORA-00942)")
    monkeypatch.setattr(engine, "_q", boom)
    c, h = client(app, "admin@cox.com")
    r = c.get("/api/v1/so/command-center", headers=h)
    assert r.status_code == 503 and r.json()["code"] == "EVIDENCE_UNAVAILABLE" and "ORA-00942" in r.json()["detail"]
    pr = c.get("/api/v1/so/products", headers=h)                          # the catalog stays visible, every product marked
    assert pr.status_code == 200 and pr.json()["items"] and all(i["status"] == "NO EVIDENCE" for i in pr.json()["items"])
    assert "ORA-00942" in pr.json()["evidence_unavailable"]
    evs, text = ask(c, h, "give me today's health summary")
    assert "can't read the evidence tables" in text and "ORA-00942" in text and "DatabaseError" not in text
    ans = next(e for e in evs if e.get("type") == "answer")["answer"]
    assert ans["uncertainty"] and next(e for e in evs if e.get("type") == "done")


def test_unmatched_question_asks_instead_of_portfolio(app_ctx):
    app, _ = app_ctx
    c, h = client(app, "admin@cox.com")
    evs, text = ask(c, h, "I need for Horizon BI program")
    assert "couldn't match that to a data product or a table" in text
    assert not any(e.get("name") == "portfolio_status" for e in evs if e.get("type") == "tool_result")
    _, text2 = ask(c, h, "what went wrong today?")
    assert "critical" in text2.lower()
