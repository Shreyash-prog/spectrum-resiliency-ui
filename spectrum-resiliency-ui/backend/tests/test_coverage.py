"""Test count comes from coverage: the Studio lists what must be covered, a plan covers an area only through its
own columns and category; reports show real sample values, explain each test and say which steps did not finish."""
import io
import os

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")
from fastapi.testclient import TestClient  # noqa: E402

from app.services import coverage, glean_prompt, verity_report  # noqa: E402


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as cl:
        tok = cl.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": "Spectrum!Demo2026"}).json()["token"]
        cl.headers.update({"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"})
        yield cl

COLS = ("SNAPSHOT_DT TIME_KEY CONTACT_SERVER_ID ANSWER_AGENT_EMP_KEY CONTACT_START_DT_TM CONTACT_STOP_DT_TM SITE_KEY CUSTOMER_KEY "
        "AGENT_TALK_TM_SEC HOLD_TM_SEC OFFERED_IND HANDLED_IND TRANSFER_IN_IND TRANSFER_OUT_IND DISPOSTN_DESC VDN_NM").split()


def _md():
    typ = lambda n: "DATE" if n.endswith(("_DT", "_TM")) else "NUMBER" if n.endswith(("_SEC", "_IND", "_KEY", "_ID")) else "VARCHAR2"  # noqa: E731
    return {"columns": [{"column_name": n, "data_type": typ(n), "nullable": n not in ("SNAPSHOT_DT", "TIME_KEY")} for n in COLS],
            "primary_keys": ["SNAPSHOT_DT", "TIME_KEY", "CONTACT_SERVER_ID"], "row_count_approx": 1000,
            "null_counts": {"VDN_NM": 1000, "DISPOSTN_DESC": 12, "SITE_KEY": 0, "CUSTOMER_KEY": 0}}


def test_areas_follow_the_profile_and_there_is_no_cap_on_tests():
    areas = coverage.areas(_md(), {"column": "SNAPSHOT_DT"})
    titles = {a["title"] for a in areas}
    assert "The declared key is unique" in titles and "Daily volume is complete and steady" in titles
    assert "CONTACT_START_DT_TM is not after CONTACT_STOP_DT_TM" in titles
    assert not any("TRANSFER_IN_IND" in t for t in titles)                    # flags are not a start/end pair
    ref = next(a for a in areas if a["category"] == "referential")
    assert {"SITE_KEY", "CUSTOMER_KEY", "ANSWER_AGENT_EMP_KEY"} <= set(ref["columns"])
    assert next(a for a in areas if a["title"] == "Columns that are always empty")["columns"] == ["VDN_NM"]
    assert [a["id"] for a in areas] == [f"A{i + 1:02d}" for i in range(len(areas))]
    assert coverage.ceiling(areas) == 0                                       # no cap: Claude writes as many tests as the risks need


def test_a_plan_covers_an_area_only_through_its_columns_and_kind():
    areas = coverage.areas(_md(), {"column": "SNAPSHOT_DT"})
    plan = [{"id": "P01", "category": "uniqueness", "columns": ["SNAPSHOT_DT", "TIME_KEY"]},
            {"id": "P02", "category": "timeliness", "columns": ["SNAPSHOT_DT"]},           # does not cover daily volume
            {"id": "P03", "category": "referential", "columns": ["DISPOSTN_DESC"]}]       # wrong columns
    res = {a["title"]: a["covered_by"] for a in coverage.check(plan, areas)}
    assert res["The declared key is unique"] == ["P01"]
    assert res["Daily volume is complete and steady"] == []
    assert res["Reference keys hold valid values"] == []


def test_coverage_endpoint_and_planner_prompt(client):
    md = _md()
    r = client.post("/api/v1/verity/coverage", json={"metadata": md, "window": {"column": "SNAPSHOT_DT"}}).json()
    assert r["areas"] and r["ceiling"] == 0
    plan = [{"id": "P01", "category": "uniqueness", "columns": ["SNAPSHOT_DT"]}]
    r2 = client.post("/api/v1/verity/coverage", json={"metadata": {}, "plan": plan, "areas": r["areas"]}).json()
    assert r2["uncovered"] and all(a["required"] for a in r2["uncovered"])
    p = client.post("/api/v1/verity/prompt", json={"role": "planner", "metadata": {**md, "schema": "CHARTER", "table": "T"}, "areas": r["areas"], "ceiling": r["ceiling"]}).json()["prompt"]
    assert "COVERAGE_JSON" in p and "there is no fixed number" in p and "at most" not in p.split("COVERAGE_JSON")[0].split("TASK:")[1]
    e = client.post("/api/v1/verity/prompt", json={"role": "extend", "metadata": {**md, "schema": "CHARTER", "table": "T"}, "plan": plan,
                                                    "uncovered": r2["uncovered"][:1], "missing": ["a volume band"], "next_id": 7}).json()
    assert "ids starting at P07" in e["prompt"] and e["end_marker"] == "===PLANNER_MORE_END==="


def test_reports_show_values_explain_tests_and_name_unfinished_steps():
    cols = ["SNAPSHOT_DT", "SITE_KEY"]
    run = {"opts": {"env": "DEV", "schema": "CHARTER", "table": "T"}, "entries": [
        {"id": "T05", "title": "Reference keys valid", "category": "referential", "severity": "critical", "status": "fail", "expected": "0 rows",
         "observed": "2 orphan rows", "sql": "SELECT SNAPSHOT_DT, SITE_KEY FROM CHARTER.T WHERE SITE_KEY <= 0", "rows_returned": 2,
         "sample": {"columns": cols, "rows": [{"SNAPSHOT_DT": "2026-10-05", "SITE_KEY": -1}, {"SNAPSHOT_DT": "2026-10-06", "SITE_KEY": 0}]}},
        {"id": "T01", "title": "Key unique", "category": "uniqueness", "severity": "critical", "status": "pass", "expected": "0 rows", "observed": "0 rows",
         "sql": "SELECT A, COUNT(*) FROM CHARTER.T GROUP BY A HAVING COUNT(*) > 1"}],
        "events": [{"from": "critic", "kind": "error", "text": "Critic: Could not establish connection. Receiving end does not exist."}],
        "areas": [{"id": "A01", "title": "Reference keys hold valid values", "category": "referential", "columns": ["SITE_KEY"], "required": True, "covered_by": ["T05"]},
                  {"id": "A02", "title": "Daily volume is complete and steady", "category": "reconciliation", "columns": ["SNAPSHOT_DT"], "required": True, "covered_by": []}]}
    html = verity_report.build(run, "html")[0].decode()
    assert "<td>-1</td>" in html and "<th>SITE_KEY</th>" in html and "<td>SITE_KEY</td>" not in html
    assert "What it checks · Referential integrity" in html and "How to read the result" in html
    assert "Steps that did not finish" in html and "Receiving end does not exist" in html
    assert "1 of 2" in html and "not tested" in html and "The Forecaster did not run" in html
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(verity_report.build(run, "xlsx")[0]))
    assert {"Coverage", "Sample rows"} <= set(wb.sheetnames)
    t = [r for r in wb["Tests"].iter_rows(values_only=True)]
    assert "What it checks" in t[0] and "SITE_KEY=-1" in t[1][t[0].index("Sample rows")]
    assert verity_report.build(run, "pdf")[0][:4] == b"%PDF" and len(verity_report.build(run, "pptx")[0]) > 10_000


def test_explain_test_reads_the_sql_shape():
    dup = glean_prompt.explain_test({"category": "uniqueness", "sql": "SELECT A, COUNT(*) FROM T GROUP BY A HAVING COUNT(*) > 1", "expected": "0 rows"})
    cnt = glean_prompt.explain_test({"category": "completeness", "sql": "SELECT COUNT(*) AS FAIL_COUNT FROM T WHERE X IS NULL", "expected": "= 0"})
    assert "more than once" in dup["read"] and "one number" in cnt["read"] and "(expected 0)" in cnt["read"]
    assert dup["kind"] == "Uniqueness" and "Duplicate keys" in dup["matters"]
