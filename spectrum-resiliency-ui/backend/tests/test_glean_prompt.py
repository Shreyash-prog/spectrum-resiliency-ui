"""Uniform Claude prompt (glean-uniform-v2): template, parser, reasoning,
discrepancy merge, report and the endpoints that expose them."""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import auth
from app.services import ai_reliability_service as svc
from app.services import glean_prompt as g

MD = {
    "schema": "CHARTER", "table": "LABOR_SNAPSHOT_INT",
    "columns": [
        {"column_name": "SNAPSHOT_DT", "data_type": "DATE", "nullable": False},
        {"column_name": "EMP_KEY", "data_type": "NUMBER", "data_precision": 18, "nullable": False},
        {"column_name": "EMP_STATUS_CD", "data_type": "VARCHAR2", "data_length": 10, "nullable": True},
    ],
    "primary_keys": ["SNAPSHOT_DT", "EMP_KEY"],
    "row_count_approx": 181244,
    "column_stats": {"EMP_STATUS_CD": {"null_pct": 1.9, "is_numeric": False},
                     "EMP_KEY": {"null_pct": 0.0, "is_numeric": True, "negative_count": 0, "zero_count": 0}},
    "column_comments": {"EMP_STATUS_CD": "Employment status: A=Active, L=Leave, T=Terminated"},
    "sample": [{"SNAPSHOT_DT": "2026-10-22", "EMP_KEY": 1, "EMP_STATUS_CD": "A"},
               {"SNAPSHOT_DT": "2026-10-22", "EMP_KEY": 2, "EMP_STATUS_CD": "X"}],
    "date_filter": {"column": "SNAPSHOT_DT", "start": "2026-10-01", "end": "2026-10-07", "active": True},
}


# ----------------------------------------------------------------- template

def test_table_prompt_is_grounded_and_versioned():
    p = g.render_prompt("table", {"metadata": MD})
    assert g.PROMPT_ID in p and f"v{g.PROMPT_VERSION}" in p
    assert "TABLE: CHARTER.LABOR_SNAPSHOT_INT" in p
    assert "PRIMARY KEY: SNAPSHOT_DT, EMP_KEY" in p
    assert "EMP_STATUS_CD VARCHAR2(10) NULL [null%=1.9]" in p
    assert "A=Active" in p                                   # comments are context
    assert "SAMPLE ROWS (2 of 2" in p and "| X" in p          # sample rows are context
    assert "SNAPSHOT_DT < DATE '2026-10-07' + 1" in p         # date window, inclusive end
    assert "insufficient evidence" in p
    for word in g.CATEGORIES + g.DISCREPANCY_TYPES + g.SEVERITIES:
        assert word in p
    assert "FETCH FIRST 200 ROWS ONLY" in p and "no bind placeholders" in p.lower()
    assert "```json" in p and g.END_MARKER not in p


def test_s2tm_prompt_uses_same_template_with_end_marker():
    p = g.render_prompt("s2tm", {"dialect": "Oracle", "schema_prefix": "CHARTER.",
                                 "summary": {"sheet_names": ["Customer"], "total_mappings": 42,
                                             "sheet_row_counts": {"Customer": 42},
                                             "target_tables": [{"schema": "CHARTER", "table": "CUSTOMER_DIM",
                                                                "source_sheet": "Customer"}]}})
    assert "(mode: s2tm)" in p and g.END_MARKER in p
    assert "sheet 'Customer': 42 mapping rows" in p and "CHARTER.CUSTOMER_DIM" in p
    assert "s2t_mapping" in p and "ORACLE SQL RULES" in p


def test_service_build_prompt_delegates_to_uniform_template():
    assert g.PROMPT_ID in svc.build_prompt(MD)
    assert "OUTPUT FORMAT (STRICT)" in svc.build_prompt_legacy(MD)


def test_describe_lists_sections():
    d = g.describe()
    assert d["version"] == g.PROMPT_VERSION
    assert [s["key"] for s in d["sections"]] == ["role", "grounding", "context", "test_design",
                                                "sql_rules", "discrepancies", "output", "self_check"]
    assert '"discrepancies"' in d["schema"]


# ----------------------------------------------------------------- parser

UNIFORM = """Here you go
```json
{
  "summary": "Key and status risks.",
  "tests": [
    {"id": "T01", "category": "uniqueness", "title": "One row per employee per day",
     "rationale": "PK is SNAPSHOT_DT, EMP_KEY", "sql": "SELECT SNAPSHOT_DT, EMP_KEY, COUNT(*) AS DUP_CNT FROM CHARTER.LABOR_SNAPSHOT_INT GROUP BY SNAPSHOT_DT, EMP_KEY HAVING COUNT(*) > 1;",
     "expected": "0 rows", "severity": "Critical", "columns": ["SNAPSHOT_DT", "EMP_KEY"],
     "mapping_ref": null, "verifies": ["D01"], "confidence": 0.9},
    {"id": "T02", "category": "Validity", "title": "Status in domain", "sql": "SELECT * FROM CHARTER.LABOR_SNAPSHOT_INT WHERE EMP_STATUS_CD NOT IN ('A','L','T')",
     "expected": "0 rows", "severity": "high", "columns": "EMP_STATUS_CD"},
    {"id": "T03", "category": "validity", "title": "Bad", "sql": "DELETE FROM CHARTER.X", "severity": "low"},
    {"id": "T04", "category": "validity", "title": "No SQL", "sql": ""},
  ],
  "discrepancies": [
    {"id": "D01", "type": "key mismatch", "source": "spec", "target": "CHARTER.LABOR_SNAPSHOT_INT.EMP_KEY",
     "evidence": "e", "impact": "i", "recommendation": "r", "severity": "HIGH"}
  ],
  "assumptions": ["insufficient evidence: no parent table for SITE_KEY"],
  "coverage": {"columns_total": 3, "columns_tested": 3}
}
```
===MAPPING_VALIDATION_SUMMARY_END==="""


def test_parse_uniform_json():
    r = g.parse_response(UNIFORM)
    assert r["format"] == "uniform" and r["summary"] == "Key and status risks."
    ids = [t["id"] for t in r["tests"]]
    assert ids == ["T01", "T02", "T03"]                       # T04 has no SQL
    t1, t2, t3 = r["tests"]
    assert t1["severity"] == "critical" and t1["verifies"] == ["D01"]
    assert not t1["sql"].endswith(";")
    assert t2["category"] == "validity" and t2["columns"] == ["EMP_STATUS_CD"]
    assert t3.get("blocked")                                  # DML flagged
    assert any("T04" in w for w in r["warnings"]) and any("T03" in w for w in r["warnings"])
    d = r["discrepancies"][0]
    assert d["type"] == "key_mismatch" and d["severity"] == "high"
    assert r["assumptions"] and r["coverage"]["columns_tested"] == 3


def test_parse_legacy_json_array():
    text = ('```json\n[{"name":"Snapshot date present","type":"NOT_NULL","columns":["SNAPSHOT_DT"],'
            '"sql":"SELECT * FROM CHARTER.LABOR_SNAPSHOT_INT WHERE SNAPSHOT_DT IS NULL",'
            '"severity":"CRITICAL","confidence":0.9}]\n```')
    r = g.parse_response(text)
    assert r["format"] == "legacy_json" and len(r["tests"]) == 1
    t = r["tests"][0]
    assert t["title"] == "Snapshot date present" and t["category"] == "completeness"
    assert t["severity"] == "critical" and t["expected"] == "0 rows"


def test_parse_legacy_blocks():
    text = """---START---
Rule_ID: R1
Sheet: Customer
Target: CHARTER.CUSTOMER_DIM
Validation_Type: Direct Mapping
Validates: CUST_ID, CUST_NM
Business_Logic: Name is copied as-is
SQL: ```sql
SELECT 1 FROM CHARTER.CUSTOMER_DIM WHERE 1=0;
```
---END---
---START---
Rule_ID: R2
Validation_Type: Lookup
SQL:
---END---"""
    r = g.parse_response(text)
    assert r["format"] == "legacy_blocks" and len(r["tests"]) == 1
    t = r["tests"][0]
    assert t["category"] == "s2t_mapping" and t["target"] == "CHARTER.CUSTOMER_DIM"
    assert t["columns"] == ["CUST_ID", "CUST_NM"] and t["mapping_ref"] == "Customer / R1"
    assert t["sql"] == "SELECT 1 FROM CHARTER.CUSTOMER_DIM WHERE 1=0"


def test_parse_garbage():
    assert g.parse_response("sorry, I cannot help")["format"] == "none"


def test_test_to_scenario_maps_severity_and_type():
    sc = g.test_to_scenario({"title": "Key", "category": "uniqueness", "severity": "high",
                             "rationale": "r", "mapping_ref": "Sheet1 / 4", "sql": "SELECT 1 FROM DUAL",
                             "expected": "0 rows", "columns": ["A"]})
    assert sc["type"] == "UNIQUENESS" and sc["severity"] == "WARNING"
    assert "[mapping: Sheet1 / 4]" in sc["purpose"]
    back = g.scenario_to_test({"id": 7, **sc})
    assert back["category"] == "uniqueness" and back["mapping_ref"] == "Sheet1 / 4"
    assert svc._coerce_scenario({**sc, "severity": "LOW"})["severity"] == "INFO"
    assert svc._coerce_scenario({**sc, "severity": "HIGH"})["severity"] == "WARNING"


# ----------------------------------------------------------------- reasoning

def _res(result, fc=None, rr=None, cols=(), rows=(), err=None):
    return {"result": result, "fail_count": fc, "rows_returned": rr, "runtime_ms": 10,
            "error_message": err,
            "result_sample": json.dumps({"columns": list(cols), "rows": list(rows), "truncated": False})}


def test_explain_uniqueness_failure_has_spread():
    rows = [{"SNAPSHOT_DT": f"2026-10-0{1 + i % 3}", "EMP_KEY": i, "DUP_CNT": 2} for i in range(37)]
    obs, why = g.explain({"category": "uniqueness", "columns": ["SNAPSHOT_DT", "EMP_KEY"], "expected": "0 rows"},
                         _res("FAILED", 37, 37, ["SNAPSHOT_DT", "EMP_KEY", "DUP_CNT"], rows))
    assert obs == "37 duplicate key groups"
    assert "found 37 duplicate key groups across 3 SNAPSHOT_DT values" in why
    assert "affecting 74 rows" in why and "not unique" in why


def test_explain_pass_threshold_and_error():
    _, why = g.explain({"category": "completeness", "columns": ["SITE_KEY"], "expected": "0 rows"},
                       _res("PASSED", 0, 1, ["NULL_ROWS"], [{"NULL_ROWS": 0}]))
    assert why.startswith("Expected no NULL SITE_KEY; found none")
    obs, why = g.explain({"category": "reconciliation", "expected": "between 1000 and 2000"},
                         _res("FAILED", 50, 1, ["ROW_CNT"], [{"ROW_CNT": 50}]))
    assert obs == "50" and "outside the expectation" in why
    obs, why = g.explain({"category": "referential"}, _res("ERROR", err="ORA-00942: table or view does not exist"))
    assert obs == "error" and "schema prefix" in why


# ----------------------------------------------------------------- merge + report

def _entries():
    t = [
        {"id": "T1", "category": "uniqueness", "severity": "critical", "columns": ["EMP_KEY"], "verifies": ["D1"], "expected": "0 rows"},
        {"id": "T2", "category": "completeness", "severity": "high", "columns": ["SITE_KEY"], "expected": "0 rows"},
        {"id": "T3", "category": "validity", "severity": "low", "columns": ["RATE_AMT"], "expected": "0 rows"},
        {"id": "T4", "category": "s2t_mapping", "severity": "medium", "columns": ["CUST_NM"], "expected": "0 rows"},
        {"id": "T5", "category": "business_rule", "severity": "medium", "columns": ["OT_QTY"], "expected": "0 rows"},
    ]
    r = [
        _res("FAILED", 5, 5, ["EMP_KEY", "DUP_CNT"], [{"EMP_KEY": 1, "DUP_CNT": 2}]),
        _res("PASSED", 0, 1, ["FAIL_COUNT"], [{"FAIL_COUNT": 0}]),
        _res("FAILED", 9, 1, ["FAIL_COUNT"], [{"FAIL_COUNT": 9}]),
        _res("ERROR", err='ORA-00904: "CUST_NM": invalid identifier'),
        _res("PASSED", 0, 0),
    ]
    return [g.make_entry(a, b) for a, b in zip(t, r)]


def test_merge_discrepancies_confirms_and_adds_execution_findings():
    glean = [
        {"id": "D1", "type": "key_mismatch", "target": "CHARTER.T.EMP_KEY", "severity": "critical", "evidence": "e"},
        {"id": "D2", "type": "null_handling", "target": "CHARTER.T.SITE_KEY", "severity": "high", "evidence": "e"},
        {"id": "D3", "type": "extra_column", "target": "CHARTER.T.UNTESTED_COL", "severity": "low", "evidence": "e"},
    ]
    merged = {d["id"]: d for d in g.merge_discrepancies(glean, _entries())}
    assert merged["D1"]["verification"] == "confirmed" and merged["D1"]["confirmed"] is True
    assert merged["D2"]["verification"] == "not_reproduced" and merged["D2"]["confirmed"] is False
    assert merged["D3"]["verification"] == "unverified"
    assert merged["X-T3"]["origin"] == "execution" and merged["X-T3"]["confirmed"] is True
    assert merged["X-T4"]["type"] == "missing_column"            # ORA-00904
    assert "X-T1" not in merged                                   # already covered by D1


def test_build_report_scores_and_verdict():
    rep = g.build_report(_entries(), [], {"summary": "s", "assumptions": ["a"]}, {"source": "evaluate"})
    s = rep["summary"]
    assert (s["total"], s["passed"], s["failed"], s["errored"]) == (5, 2, 2, 1)
    # weights: critical 4 fail, high 3 pass, low 1 fail, medium 2 error, medium 2 pass -> 5/12
    assert s["score"] == round(100 * 5 / 12)
    assert s["verdict"] == "failing"                              # critical failure
    assert rep["tests"][0]["status"] == "fail" and rep["tests"][0]["severity"] == "critical"
    assert rep["by_severity"]["critical"]["failed"] == 1
    assert {c["category"] for c in rep["by_category"]} == {"uniqueness", "completeness", "validity",
                                                           "s2t_mapping", "business_rule"}
    assert rep["glean_summary"] == "s" and rep["assumptions"] == ["a"]
    healthy = g.build_report([e for e in _entries() if e["status"] == "pass"])
    assert healthy["summary"]["verdict"] == "healthy" and healthy["summary"]["score"] == 100


# ----------------------------------------------------------------- endpoints (demo)

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("COX_EH_DEMO", "1")
    monkeypatch.setenv("COX_EH_DEMO_TODAY", "2026-10-23")
    from app.routers import ai_reliability
    app = FastAPI()
    app.include_router(ai_reliability.router, prefix="/api/v1")
    holder = {"user": {"email": "demo.editor@cox.com", "name": "Demo", "role": "EDITOR", "env_roles": None,
                       "env": "DEV", "env_role": "EDITOR", "permissions": auth.permissions_for("EDITOR"),
                       "auth": "password"}}
    app.dependency_overrides[auth.current_user] = lambda: holder["user"]
    c = TestClient(app)
    c.holder = holder
    return c


def test_prompt_endpoints(client):
    d = client.get("/api/v1/ai-reliability/prompt-template").json()
    assert d["version"] == g.PROMPT_VERSION and d["sections"]
    r = client.post("/api/v1/ai-reliability/build-prompt", json={"metadata": MD}).json()
    assert r["version"] == g.PROMPT_VERSION and "LABOR_SNAPSHOT_INT" in r["prompt"] and r["end_marker"] is None
    r = client.post("/api/v1/ai-reliability/build-prompt",
                    json={"mode": "s2tm", "s2tm": {"dialect": "Oracle", "schema_prefix": "CHARTER."}}).json()
    assert r["end_marker"] == g.END_MARKER and "(mode: s2tm)" in r["prompt"]
    assert client.post("/api/v1/ai-reliability/build-prompt", json={"mode": "x"}).status_code == 400
    p = client.post("/api/v1/ai-reliability/parse-response", json={"text": UNIFORM}).json()
    assert p["format"] == "uniform" and len(p["tests"]) == 3


def test_evaluate_is_deterministic_and_merges(client):
    parsed = g.parse_response(UNIFORM)
    body = {"env": "DEV", "connection": "DODS", "schema": "CHARTER", "table": "LABOR_SNAPSHOT_INT",
            "tests": parsed["tests"], "discrepancies": parsed["discrepancies"],
            "glean": {"summary": parsed["summary"], "assumptions": parsed["assumptions"]}}
    a = client.post("/api/v1/ai-reliability/evaluate", json=body)
    assert a.status_code == 200, a.text
    rep = a.json()["report"]
    b = client.post("/api/v1/ai-reliability/evaluate", json=body).json()["report"]
    assert [t["status"] for t in rep["tests"]] == [t["status"] for t in b["tests"]]
    by_id = {t["id"]: t for t in rep["tests"]}
    assert by_id["T01"]["status"] == "fail" and "37" in by_id["T01"]["reasoning"]
    assert by_id["T03"]["status"] == "error"                      # DML blocked by the guard
    d1 = next(d for d in rep["discrepancies"] if d["id"] == "D01")
    assert d1["verification"] == "confirmed"
    assert rep["glean_summary"] == "Key and status risks."
    client.holder["user"] = {**client.holder["user"], "role": "VIEWER", "env_role": "VIEWER",
                             "permissions": auth.permissions_for("VIEWER")}
    assert client.post("/api/v1/ai-reliability/evaluate", json=body).status_code == 403


def test_report_for_saved_run(client):
    r = client.post("/api/v1/ai-reliability/report",
                    json={"env": "DEV", "schema": "CHARTER", "table": "LABOR_SNAPSHOT_INT"})
    assert r.status_code == 200, r.text
    rep = r.json()["report"]
    assert rep["scope"]["run_id"] and rep["summary"]["total"] >= 5
    statuses = {t["status"] for t in rep["tests"]}
    assert {"pass", "fail", "error"} <= statuses
    assert all(t["reasoning"] for t in rep["tests"])
    assert any(d["origin"] == "execution" for d in rep["discrepancies"])
    none = client.post("/api/v1/ai-reliability/report", json={"env": "DEV", "schema": "X", "table": "Y"})
    assert none.json()["report"] is None
