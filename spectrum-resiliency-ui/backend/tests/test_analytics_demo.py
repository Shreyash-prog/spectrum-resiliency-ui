"""Demo mode (COX_EH_DEMO=1): every analytics / AI endpoint answers with
canned data in the real response shape; auth checks still apply."""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import auth
from app.demo import analytics as demo


@pytest.fixture(autouse=True)
def _demo_env(monkeypatch):
    monkeypatch.setenv("COX_EH_DEMO", "1")
    monkeypatch.setenv("COX_EH_DEMO_TODAY", "2026-10-23")


def _user(role="EDITOR", env_roles=None):
    return {"email": "demo.editor@cox.com", "name": "Demo", "role": role,
            "env_roles": env_roles, "env": "DEV", "env_role": role,
            "permissions": auth.permissions_for(role), "auth": "password"}


def _client(user=None, include_audit=True):
    from app.routers import (adhoc_sql_router, ai_reliability, ai_reliability_exec,
                             dq_sample, dq_trending, s2tm, target_load_trending)
    app = FastAPI()
    for r in (adhoc_sql_router, ai_reliability, ai_reliability_exec, dq_sample,
              dq_trending, s2tm, target_load_trending):
        app.include_router(r.router, prefix="/api/v1")
    if include_audit:
        try:
            from app.routers import dq_audit_insights
            app.include_router(dq_audit_insights.router, prefix="/api/v1")
        except Exception:                                   # noqa: BLE001
            pass
    app.dependency_overrides[auth.current_user] = lambda: (user or _user())
    return TestClient(app)


# ----------------------------------------------------------------- shapes (pure)

DQ_SERIES_KEYS = {"schema", "table", "source_table", "date_column", "source_date_column",
                  "group_column", "window_start", "window_end", "stats", "series",
                  "insights", "error_code_stats"}
DQ_STATS_KEYS = {"avg_errors", "stddev", "outlier_threshold", "total_errors", "outlier_days",
                 "healthy_days", "warning_days", "critical_days", "current_status",
                 "threshold_pct", "threshold_source"}
LT_KEYS = {"schema", "table", "date_column", "window_start", "window_end", "stats", "series",
           "meta", "baseline", "current_load", "insights"}


def test_dq_series_shape_and_spikes():
    out = demo.dq_series("CHARTER", "ERR_LABOR_SNAPSHOT_INT", days=30)
    assert DQ_SERIES_KEYS <= set(out) and DQ_STATS_KEYS <= set(out["stats"])
    assert len(out["series"]) == 30
    for p in out["series"]:
        assert {"day", "errors", "total", "loaded", "is_outlier", "status", "err_pct"} <= set(p)
    assert out["stats"]["outlier_days"] >= 1          # seeded spike
    assert all(isinstance(s, str) for s in out["insights"])
    codes = {c["code"] for c in out["error_code_stats"]}
    assert {"NN_SITE_KEY", "DUP_SNAPSHOTDT_EMPKEY"} <= codes
    # deterministic
    assert demo.dq_series("CHARTER", "ERR_LABOR_SNAPSHOT_INT", days=30) == out


def test_lt_series_shape_partial_today():
    out = demo.lt_series("CHARTER", "LABOR_SNAPSHOT_INT", "SNAPSHOT_DT", days=30)
    assert LT_KEYS <= set(out)
    assert out["series"][-1]["partial"] is True and out["series"][-1]["day"] == "2026-10-23"
    assert out["current_load"]["day"] == "2026-10-22"
    assert out["baseline"]["n_baseline"] > 3
    assert any(p["is_spike"] or p["is_drop"] or p["status"] == "critical" for p in out["series"])
    hourly = demo.lt_series("CHARTER", "LABOR_SNAPSHOT_INT", "SNAPSHOT_DT", mode="hourly", hours=24)
    assert hourly["meta"]["step"] == "hour" and len(hourly["series"]) == 24


def test_column_series_shape():
    out = demo.lt_column_series("CHARTER", "LABOR_SNAPSHOT_INT", "SNAPSHOT_DT",
                                ["SITE_KEY", "EMP_STATUS_CD"], days=30, include_distinct=True)
    row = out["series"][0]
    assert {"day", "__rows", "SITE_KEY_notnull", "SITE_KEY_nulls", "SITE_KEY_negs",
            "SITE_KEY_zeros", "SITE_KEY_distinct", "EMP_STATUS_CD_negs"} <= set(row)
    assert row["EMP_STATUS_CD_negs"] is None


def test_ai_shapes():
    d = demo.ai_discover("DEV", "DODS", "CHARTER", "LABOR_SNAPSHOT_INT", 10)
    assert {"env", "connection", "schema", "table", "columns", "column_comments", "primary_keys",
            "row_count_approx", "sample", "null_counts", "distinct_counts_approx",
            "date_filter", "column_stats"} <= set(d)
    assert len(d["sample"]) == 10
    sc = demo.ai_scenarios(env="DEV", status="ACCEPTED")
    assert sc and all(s["status"] == "ACCEPTED" for s in sc)
    run = demo.ai_run_batch("DEV", "CHARTER", "LABOR_SNAPSHOT_INT")
    assert set(run["totals"]) == {"total", "passed", "failed", "errored", "unknown"}
    assert run["totals"]["failed"] >= 1
    assert isinstance(json.loads(run["results"][0]["result_sample"]), dict)
    latest = demo.ai_latest_run("DEV", "CHARTER", "LABOR_SNAPSHOT_INT")
    assert set(latest) == {"header", "results"} and latest["results"][0]["executed_at"]


def test_audit_shapes_consistent():
    ov = demo.audit_overview_kpis(None, None)
    assert {"WORKFLOW_RUNS", "SUCCESS_RUNS", "FAILED_RUNS", "SUCCESS_RATE_PCT",
            "TOTAL_TARGET_RECORDS", "TOTAL_CONFIGURED_JOBS", "LATEST_RUN_AT"} <= set(ov)
    sc = demo.audit_scorecard()
    assert [r["PERIOD"] for r in sc][-1] == "Lifetime"
    assert sc[-1]["TARGETS"] == ov["TOTAL_TARGET_RECORDS"]
    assert demo.audit_reruns()[0]["ATTEMPT_CNT"] >= 2
    assert demo.audit_top_rejects()[0]["DATASET_NM"]
    dd = demo.audit_scorecard_drilldown("7d", "failures", None, 50)
    assert all(r["STATUS"] == "FAILED" for r in dd)


def test_exec_sql_demo_still_guards():
    assert demo.exec_sql("DROP TABLE x")["ok"] is False
    out = demo.exec_sql("SELECT COUNT(*) AS NULL_ROWS FROM CHARTER.LABOR_SNAPSHOT_INT", 10)
    assert out["ok"] and out["columns"] == ["NULL_ROWS"]


# ----------------------------------------------------------------- through the routers

@pytest.mark.parametrize("path", [
    "/api/v1/dq-trending/err-tables",
    "/api/v1/dq-trending/describe?schema=CHARTER&table=ERR_ACCOUNT",
    "/api/v1/dq-trending/series?schema=CHARTER&table=ERR_ACCOUNT&days=30",
    "/api/v1/dq-trending/error-codes?schema=CHARTER&table=ERR_ACCOUNT",
    "/api/v1/dq-trending/sample?schema=CHARTER&table=ERR_ACCOUNT&day=2026-10-12",
    "/api/v1/dq-trending/rules?schema=CHARTER&table=ERR_ACCOUNT",
    "/api/v1/load-trending/schemas",
    "/api/v1/load-trending/tables",
    "/api/v1/load-trending/describe?schema=CHARTER&table=LABOR_SNAPSHOT_INT",
    "/api/v1/load-trending/series?schema=CHARTER&table=LABOR_SNAPSHOT_INT&date_column=SNAPSHOT_DT",
    "/api/v1/load-trending/sample?schema=CHARTER&table=LABOR_SNAPSHOT_INT&date_column=SNAPSHOT_DT&day=2026-10-20",
    "/api/v1/load-trending/value-columns?schema=CHARTER&table=LABOR_SNAPSHOT_INT",
    "/api/v1/load-trending/column-series?schema=CHARTER&table=LABOR_SNAPSHOT_INT&date_column=SNAPSHOT_DT&columns=SITE_KEY",
    "/api/v1/ai-reliability/scenarios?env=DEV",
    "/api/v1/ai-reliability/runs",
    "/api/v1/ai-reliability/runs/latest?env=DEV&schema=CHARTER&table=LABOR_SNAPSHOT_INT",
    "/api/v1/ai-reliability/runs/9003",
])
def test_demo_get_endpoints(path):
    r = _client().get(path)
    assert r.status_code == 200, (path, r.text)
    assert r.json()


def test_demo_post_endpoints():
    c = _client()
    r = c.post("/api/v1/ai-reliability/discover",
               json={"env": "DEV", "connection": "DODS", "schema": "CHARTER", "table": "LABOR_SNAPSHOT_INT"})
    assert r.status_code == 200 and r.json()["columns"]
    r = c.post("/api/v1/ai-reliability/exec-sql",
               json={"env": "DEV", "connection": "DODS", "schema": "CHARTER", "sql": "SELECT 1 FROM DUAL"})
    assert r.status_code == 200 and r.json()["ok"]
    r = c.post("/api/v1/ai-reliability/runs", json={"env": "DEV", "schema": "CHARTER", "table": "LABOR_SNAPSHOT_INT"})
    assert r.status_code == 200 and r.json()["run_id"]
    r = c.post("/api/v1/ai-reliability/scenarios/101/run")
    assert r.status_code == 200 and r.json()["totals"]["total"] == 1
    r = c.post("/api/v1/dq-sample/start", json={"payload": {"source_schema": "CHARTER_STG",
                                                            "source_table": "LABOR_SNAPSHOT_INT"}})
    job = r.json()["job_id"]
    s = c.get(f"/api/v1/dq-sample/status/{job}").json()
    assert s["status"] == "done" and s["result"]["errors_by_code"]


def test_exec_sql_requires_editor_in_target_env():
    viewer = _user("VIEWER")
    r = _client(viewer).post("/api/v1/ai-reliability/exec-sql",
                             json={"env": "DEV", "connection": "DODS", "schema": "CHARTER",
                                   "sql": "SELECT 1 FROM DUAL"})
    assert r.status_code == 403
    scoped = _user("EDITOR", env_roles="DEV:EDITOR,PROD:VIEWER")
    r = _client(scoped).post("/api/v1/ai-reliability/exec-sql",
                             json={"env": "PROD", "connection": "PEDW", "schema": "CHARTER",
                                   "sql": "SELECT 1 FROM DUAL"})
    assert r.status_code == 403
    r = _client(scoped).post("/api/v1/ai-reliability/runs",
                             json={"env": "PROD", "schema": "CHARTER", "table": "T"})
    assert r.status_code == 403


def test_bad_input_is_400_not_500(monkeypatch):
    monkeypatch.setenv("COX_EH_DEMO", "0")
    c = _client()
    r = c.get("/api/v1/dq-trending/sample?schema=CHARTER&table=APP_USERS&day=2026-10-01")
    assert r.status_code == 400
    r = c.get("/api/v1/load-trending/sample?schema=CHARTER&table=X&day=2026-10-01"
              "&date_column=(SELECT%20PASSWORD_HASH%20FROM%20CHARTER.APP_USERS)")
    assert r.status_code == 400


@pytest.mark.parametrize("path", [
    "/api/v1/audit-insights/overview?hours=24",
    "/api/v1/audit-insights/scorecard",
    "/api/v1/audit-insights/scorecard-drilldown?period=7d&filter=workflow_runs",
    "/api/v1/audit-insights/dataset-throughput",
    "/api/v1/audit-insights/top-rejects",
    "/api/v1/audit-insights/compute-budget",
    "/api/v1/audit-insights/duration-percentiles",
    "/api/v1/audit-insights/volume-percentiles",
    "/api/v1/audit-insights/job-detail",
    "/api/v1/audit-insights/reruns",
    "/api/v1/audit-insights/charter-file-transfers?hours=720",
])
def test_demo_audit_endpoints(path):
    try:
        from app.routers import dq_audit_insights  # noqa: F401
    except Exception as exc:                                 # noqa: BLE001
        pytest.skip(f"audit-insights router not importable: {exc}")
    r = _client().get(path)
    assert r.status_code == 200, r.text
    assert r.json()
