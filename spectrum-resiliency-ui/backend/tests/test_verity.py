"""Verity Loop: scope, SQL Validator, claim check, forecast and the four report formats."""
import io
import os
import zipfile

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

from fastapi.testclient import TestClient  # noqa: E402

PW = "Spectrum!Demo2026"
T = {"env": "DEV", "schema_name": "CHARTER", "table": "LABOR_SNAPSHOT_INT"}


@pytest.fixture(scope="module")
def c(tmp_path_factory):
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as cl:
        tok = cl.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": PW}).json()["token"]
        cl.headers.update({"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"})
        yield cl


def test_scope_asks_for_a_window_on_big_tables_and_suggests_one(c):
    small = c.post("/api/v1/verity/scope", json={**T, "rows": 1_000_000}).json()
    assert small["needs_window"] is False and small["suggested_column"] == "SNAPSHOT_DT"
    big = c.post("/api/v1/verity/scope", json={**T, "rows": 6_000_000_000}).json()
    assert big["needs_window"] is True
    a = big["auto"]
    assert a["column"] == "SNAPSHOT_DT" and a["est_rows"] <= big["budget"] and a["from"] <= a["to"]


def test_validator_corrects_flags_invented_columns_and_blocks_dml(c):
    tests = [{"id": "T1", "sql": "SELECT EMP_KEY, COUNT(*) N FROM LABOR_SNAPSHOT_INT GROUP BY EMP_KEY HAVING COUNT(*) > 1 LIMIT 50;"},
             {"id": "T2", "sql": "SELECT COUNT(*) AS FAIL_COUNT FROM CHARTER.LABOR_SNAPSHOT_INT WHERE MADE_UP_COL IS NULL"},
             {"id": "T3", "sql": "UPDATE CHARTER.LABOR_SNAPSHOT_INT SET EMP_KEY = 1"}]
    r = c.post("/api/v1/verity/validate", json={**T, "columns": ["SNAPSHOT_DT", "EMP_KEY", "SITE_KEY"], "tests": tests,
                                              "window": {"column": "SNAPSHOT_DT", "from": "2026-10-10", "to": "2026-10-20"}}).json()["results"]
    by = {x["id"]: x for x in r}
    assert by["T1"]["status"] == "corrected" and "FETCH FIRST 50 ROWS ONLY" in by["T1"]["sql"] and "CHARTER.LABOR_SNAPSHOT_INT" in by["T1"]["sql"]
    assert "SNAPSHOT_DT" in by["T1"]["sql"]
    assert by["T2"]["status"] == "repair" and by["T2"]["hallucinated"] == ["MADE_UP_COL"]
    assert by["T3"]["status"] == "blocked"


def test_claims_keep_only_what_evidence_supports(c):
    md = c.post("/api/v1/ai-reliability/discover", json={"env": "DEV", "schema": "CHARTER", "table": "LABOR_SNAPSHOT_INT", "sample_size": 20}).json()
    plan = [{"id": "P1", "why": "SITE_KEY nulls are 99,999,123 of rows", "columns": ["SITE_KEY"]}, {"id": "P2", "why": "business key", "columns": ["GHOST_COL"]}]
    entries = [{"id": "T03", "title": "SITE_KEY is always filled", "status": "fail", "observed": "1,284 rows with NULL SITE_KEY"},
               {"id": "T04", "title": "HOURS never negative", "status": "pass"}]
    r = c.post("/api/v1/verity/claims", json={"metadata": md, "plan": plan, "entries": entries,
                                              "findings": ["T03 shows SITE_KEY nulls", "Revenue is overstated by 40%"]}).json()
    p = {x["id"]: x for x in r["plan"]}
    assert not p["P1"]["ok"] and "99999123" in p["P1"]["unsupported_numbers"]
    assert not p["P2"]["ok"] and p["P2"]["unknown_columns"] == ["GHOST_COL"]
    assert any("T03" in v for v in r["verified"]) and r["unverified"] == ["Revenue is overstated by 40%"]


def _run(c):
    fc = c.post("/api/v1/verity/forecast", json={**T, "date_column": "SNAPSHOT_DT", "columns": ["SITE_KEY", "EMP_KEY", "HOURLY_RATE_AMT"],
                                                 "entries": [{"status": "fail", "severity": "critical"}, {"status": "pass", "severity": "low"}]}).json()
    return {"opts": {"env": "DEV", "schema": "CHARTER", "table": "LABOR_SNAPSHOT_INT"}, "rounds": 2, "startedAt": 0, "finishedAt": 95_000,
            "window": {"column": "SNAPSHOT_DT", "from": "2026-10-01", "to": "2026-10-20", "auto": True, "reason": "recent days"},
            "summary": "Daily labour snapshot.", "overall": "Mostly sound.", "findings": ["SITE_KEY is always filled: 1,284 rows"], "unverified": ["A claim"],
            "missing": ["Volume band"], "entries": [
                {"id": "T01", "title": "EMP_KEY unique", "category": "uniqueness", "severity": "critical", "status": "fail", "observed": "37 duplicate groups", "sql": "SELECT 1 FROM DUAL",
                 "expected": "0 rows", "rows_returned": 37, "runtime_ms": 412, "sample": {"columns": ["EMP_KEY", "N"], "rows": [[101, 2], [202, 3]]}},
                {"id": "T02", "title": "HOURS >= 0", "category": "validity", "severity": "medium", "status": "pass", "observed": "0 rows", "sql": "SELECT 1 FROM DUAL"},
                {"id": "T03", "title": "Freshness", "category": "timeliness", "severity": "high", "status": "error", "error": "ORA-00904", "sql": "SELECT 1 FROM DUAL"}],
            "verdicts": {"T01": {"verdict": "keep", "reason": "real problem"}, "T03": {"verdict": "fix", "reason": "bad column"}},
            "validation": [{"id": "T01", "status": "corrected", "fixes": ["LIMIT -> FETCH"], "issues": [], "hallucinated": [], "original": "x", "sql": "y"},
                       {"id": "T03", "status": "repair", "fixes": [], "issues": ["column X does not exist"], "hallucinated": ["X"], "original": "x", "sql": "y"}],
            "events": [{"from": "studio", "to": "planner", "text": "profile"}, {"from": "critic", "text": "done", "kind": "done"}], "forecast": fc}


def test_forecast_is_computed_in_python(c):
    fc = _run(c)["forecast"]
    v = fc["volume"]
    assert v["ok"] and "Holt-Winters" in v["model"] and len(v["forecast"]) == 14
    assert all(p["lo80"] <= p["yhat"] <= p["hi80"] for p in v["forecast"])
    assert any(h["anomaly"] for h in v["history"])
    assert fc["drift"] and {"column", "risk", "slope_pct_per_day"} <= set(fc["drift"][0])
    assert 0 <= fc["outlook"]["score"] <= 100 and fc["outlook"]["lines"]


@pytest.mark.parametrize("fmt", ["html", "pdf", "xlsx", "pptx"])
def test_report_in_every_format(c, fmt):
    r = c.post(f"/api/v1/verity/report?fmt={fmt}&layout=classic", json=_run(c))
    assert r.status_code == 200, r.text
    b = r.content
    assert r.headers["content-disposition"].endswith(f'.{fmt}"')
    if fmt == "html":
        t = b.decode()
        assert "Verity Loop QA report" in t and "<svg" in t and "SQL Validator" in t and "Invented by Claude: X" in t
        assert "Test cases: SQL that ran and its result" in t and ">FAIL<" in t and ">PASS<" in t and "SELECT 1 FROM DUAL" in t and "<td>202</td>" in t
        assert "octor" not in t
    elif fmt == "pdf":
        assert b[:5] == b"%PDF-" and len(b) > 30_000
    elif fmt == "xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(b))
        assert {"Summary", "Tests", "SQL Validator", "Forecast", "Column drift", "Timeline"} <= set(wb.sheetnames)
        assert wb["Forecast"]._charts and wb["Tests"]["E2"].value == "Failed"
    else:
        from pptx import Presentation
        prs = Presentation(io.BytesIO(b))
        assert len(prs.slides) >= 7
        assert any("Test cases" in sh.text_frame.text for s in prs.slides for sh in s.shapes if sh.has_text_frame)
        assert any(sh.has_chart for s in prs.slides for sh in s.shapes)


def test_validator_keeps_minus_for_oracle_19c():
    from app.services.sql_validator import examine
    r = examine("SELECT COUNT(*) AS FAIL_COUNT FROM (SELECT EMP_KEY FROM LABOR_SNAPSHOT_INT MINUS SELECT EMP_KEY FROM CHARTER.LABOR_SNAPSHOT_INT)",
                schema="CHARTER", table="LABOR_SNAPSHOT_INT", columns=["EMP_KEY"])
    assert r["status"] == "corrected" and "MINUS" in r["sql"] and "EXCEPT" not in r["sql"]
