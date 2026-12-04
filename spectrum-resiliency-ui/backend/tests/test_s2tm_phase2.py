"""S2TM phase 2: table-reference and predicate verification, date model, keys, drafts, Jira draft, approver rule, run job."""
import io
import os
import sys
import time

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")
sys.path.insert(0, os.path.dirname(__file__))
import s2tm_docs as D  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.services import s2tm_verify as v  # noqa: E402

PW = "Spectrum!Demo2026"


# ---------------------------------------------------------------- pure logic
def test_table_reference_verification():
    resolved = {"EDW.A": {"status": "direct", "via": None}, "PEDW.B": {"status": "link", "via": "WORLD"}, "PEDW.C": {"status": "unresolved", "via": None}}
    ok = v.verify_tables("SELECT 1 FROM EDW.A a JOIN PEDW.B@WORLD b ON a.k = b.k", resolved)
    assert ok["verified"] and ok["refs"] == ["EDW.A", "PEDW.B@WORLD"]
    bad = v.verify_tables("SELECT 1 FROM EDW.A a JOIN PEDW.B b ON 1=1 JOIN PEDW.C@WORLD c ON 1=1 JOIN EDW.GHOST g ON 1=1", resolved)
    whys = {u["ref"]: u["why"] for u in bad["unverified"]}
    assert not bad["verified"] and "WORLD" in whys["PEDW.B"] and "not reachable" in whys["PEDW.C"] and "not a table named" in whys["EDW.GHOST"]


def test_date_column_classification_and_ranking():
    assert v.classify_date_column("LOAD_DT", "DATE")["kind"] == "date"
    n = v.classify_date_column("SNAP", "NUMBER(8)", 20260101, 20261031)
    assert n["kind"] == "number_yyyymmdd" and "TO_DATE(TO_CHAR(SNAP)" in n["expr"]
    assert v.classify_date_column("PERIOD", "NUMBER", 202601, 202610)["kind"] == "number_yyyymm"
    assert v.classify_date_column("D", "VARCHAR2(20)", "2026-01-01", "2026-10-31")["kind"] == "text_iso"
    assert v.classify_date_column("QTY", "NUMBER", 1, 500) is None
    ranked = v.rank_date_columns([{"name": "CREATED_DT", "kind": "date"}, {"name": "PART_DT", "kind": "date"}, {"name": "IDX_DT", "kind": "date"}], ["PART_DT"], ["IDX_DT"])
    assert [c["name"] for c in ranked] == ["PART_DT", "IDX_DT", "CREATED_DT"] and ranked[0]["partition"]


def test_predicates_per_kind_and_alignment():
    assert v.predicate({"column": "d", "kind": "date", "op": "between", "values": ["2026-10-01", "2026-10-31"]}) == "D BETWEEN DATE '2026-10-01' AND DATE '2026-10-31'"
    assert v.predicate({"column": "d", "kind": "number_yyyymmdd", "op": "gte", "values": ["2026-10-01"]}) == "D >= 20261001"
    assert v.predicate({"column": "d", "kind": "text_iso", "op": "eq", "values": ["2026-10-05"]}) == "TO_DATE(SUBSTR(D, 1, 10), 'YYYY-MM-DD') = DATE '2026-10-05'"
    assert v.predicate({"column": "d", "kind": "date", "op": "last_days", "values": ["30"]}) == "D >= TRUNC(SYSDATE) - 30"
    assert v.predicate({"column": "d", "kind": "date", "op": "in_list", "values": ["2026-10-01", "2026-10-02"]}) == "D IN (DATE '2026-10-01', DATE '2026-10-02')"
    p = {"month": "2026-10"}
    assert v.predicate({"column": "s", "kind": "date", "use_period": True, "align": "last_day"}, p) == "S = LAST_DAY(DATE '2026-10-01')"
    assert v.predicate({"column": "s", "kind": "date", "use_period": True}, p) == "S >= DATE '2026-10-01' AND S < DATE '2026-11-01'"
    assert v.predicate({"column": "s", "kind": "number_yyyymm", "use_period": True}, p) == "S BETWEEN 202610 AND 202610"
    assert v.table_filter([{"column": "a", "kind": "date", "op": "eq", "values": ["2026-10-01"]}, {"column": "b", "kind": "date", "op": "eq", "values": ["2026-10-02"]}], join="OR") == "(A = DATE '2026-10-01') OR (B = DATE '2026-10-02')"


def test_predicates_reject_injection_and_bad_values():
    for bad in ({"column": "d; DROP TABLE x", "kind": "date", "op": "eq", "values": ["2026-10-01"]},
                {"column": "d", "kind": "date", "op": "eq", "values": ["2026-10-01' OR '1'='1"]},
                {"column": "d", "kind": "date", "op": "nope", "values": []},
                {"column": "d", "kind": "date", "op": "last_days", "values": ["99999"]}):
        with pytest.raises(ValueError):
            v.predicate(bad)


def test_predicate_verification_and_large_table_and_presets():
    sql = "SELECT COUNT(*) FROM (SELECT * FROM EDW.A WHERE d  BETWEEN DATE '2026-10-01' AND DATE '2026-10-31')"
    assert v.verify_predicates(sql, ["D BETWEEN DATE '2026-10-01' AND DATE '2026-10-31'"])["verified"]
    miss = v.verify_predicates(sql, ["E = 1"])
    assert not miss["verified"] and miss["missing"] == ["E = 1"]
    assert v.large_table(80_000_000, False) and not v.large_table(80_000_000, True) and v.large_table(None, False) is None
    from datetime import date
    assert v.preset_period("last_month", date(2026, 11, 8)) == {"start": "2026-10-01", "end": "2026-10-31"}
    assert v.preset_period("prior_quarter", date(2026, 11, 8)) == {"start": "2026-07-01", "end": "2026-09-30"}
    assert v.preset_period("prior_quarter", date(2026, 2, 1)) == {"start": "2025-10-01", "end": "2025-12-31"}
    spec = v.claude_spec({"EDW.A": {"via": "WORLD", "where": "D = 1", "keys": ["K"]}}, {"month": "2026-10"})
    assert spec["ctes"][0]["cte"] == "A_F AS (SELECT * FROM EDW.A@WORLD WHERE D = 1)"


# ---------------------------------------------------------------- endpoints
@pytest.fixture(scope="module")
def c(tmp_path_factory):
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as cl:
        tok = cl.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": PW}).json()["token"]
        cl.headers.update({"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"})
        yield cl


def _rows(c):
    r = c.post("/api/v1/s2tm/analyze", files={"file": ("m.xlsx", io.BytesIO(D.xlsx()))}, data={"env": "DEV"})
    assert r.status_code == 200, r.text
    return r.json()["rows"]


def _wait(c, jid):
    for _ in range(100):
        st = c.get(f"/api/v1/s2tm/job/{jid}").json()
        if st["state"] != "running":
            return st
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_recon_applies_date_filters_and_marks_unverified(c):
    rows = _rows(c)
    body = {"rows": rows, "resolved": {"CHARTER.CUST_DIM": {"status": "direct", "via": None}, "STG.CUST_SRC": {"status": "link", "via": "WORLD"}},
            "date_filters": {"CHARTER.CUST_DIM": {"source": {"conds": [{"column": "load_dt", "kind": "date", "op": "between", "values": ["2026-10-01", "2026-10-31"]}]}}}}
    r = c.post("/api/v1/s2tm/recon", json=body).json()
    t = r["tests"][0]
    assert "STG.CUST_SRC@WORLD" in t["sql"] and "LOAD_DT BETWEEN DATE '2026-10-01' AND DATE '2026-10-31'" in t["sql"]
    assert t["verification"]["verified"] and t["verification"]["predicates"] == 1
    assert r["spec"]["ctes"]
    # forgetting a table in the resolved map marks every statement unverified
    body["resolved"] = {"CHARTER.CUST_DIM": {"status": "direct", "via": None}}
    t2 = c.post("/api/v1/s2tm/recon", json=body).json()["tests"][0]
    assert not t2["verification"]["verified"] and any("STG.CUST_SRC" in w for w in t2["verification"]["why"])
    bad = c.post("/api/v1/s2tm/recon", json={**body, "date_filters": {"CHARTER.CUST_DIM": {"source": {"conds": [{"column": "x;y", "op": "eq", "values": ["2026-10-01"]}]}}}})
    assert bad.status_code == 422


def test_keys_from_workbook(c):
    rows = _rows(c)
    out = c.post("/api/v1/s2tm/keys", json={"env": "DEV", "rows": rows}).json()["tables"]["CHARTER.CUST_DIM"]
    assert out["source"] in ("workbook", "none") and (out["columns"] or out["label"] == "no keys set, choose")


def test_date_predicate_endpoint_and_presets(c):
    r = c.post("/api/v1/s2tm/date-predicate", json={"conds": [{"column": "snap", "kind": "date", "use_period": True, "align": "last_day"}], "period": {"month": "2026-10"}})
    assert r.json()["where"] == "SNAP = LAST_DAY(DATE '2026-10-01')"
    assert c.post("/api/v1/s2tm/date-predicate", json={"conds": [{"column": "x y", "op": "eq", "values": ["2026-01-01"]}]}).status_code == 422
    assert {p["id"] for p in c.get("/api/v1/s2tm/period-presets").json()["presets"]} == set(v.PRESETS)


def test_dates_job_classifies_given_columns(c):
    j = c.post("/api/v1/s2tm/dates", json={"env": "DEV", "tables": [{"schema": "EDW", "table": "T1", "rows": 90_000_000, "columns": [
        {"name": "SNAP_KEY", "type": "NUMBER", "min": 20260101, "max": 20261031}, {"name": "LOAD_DT", "type": "DATE"}, {"name": "QTY", "type": "NUMBER", "min": 1, "max": 9}]}]}).json()
    st = _wait(c, j["id"])
    t = st["result"]["tables"]["EDW.T1"]
    assert st["state"] == "done" and [x["name"] for x in t["columns"]][0] in ("SNAP_KEY", "LOAD_DT") and len(t["columns"]) == 2
    assert t["warning"] and "90,000,000" in t["warning"]


def test_draft_autosave_round_trip(c):
    assert c.get("/api/v1/s2tm/draft", params={"key": "m.xlsx|123"}).json()["state"] is None
    c.put("/api/v1/s2tm/draft", json={"key": "m.xlsx|123", "state": {"dismissed": {"F1": "known"}, "step": 2}})
    got = c.get("/api/v1/s2tm/draft", params={"key": "m.xlsx|123"}).json()
    assert got["state"]["dismissed"]["F1"] == "known" and got["at"]
    assert c.delete("/api/v1/s2tm/draft", params={"key": "m.xlsx|123"}).json()["deleted"]
    assert c.get("/api/v1/s2tm/draft", params={"key": "m.xlsx|123"}).json()["state"] is None


def _resolved(tests):
    from app.services import s2tm_verify as _v
    out = {}
    for t in tests:
        for r in _v.table_refs(t.get("sql") or ""):
            out[f"{r['schema']}.{r['table']}"] = {"status": "link" if r["link"] else "direct", "via": r["link"]}
    return out


def test_approver_is_the_person_who_ran_the_review_and_run_job(c):
    rows = _rows(c)
    tests = [{**t, "include": True} for t in c.post("/api/v1/s2tm/recon", json={"rows": rows}).json()["tests"][:3]]
    ap = c.post("/api/v1/s2tm/approve", json={"env": "DEV", "tests": tests, "schemas": {}, "links": {}, "note": "", "doc_name": "m.xlsx", "resolved": _resolved(tests)})
    assert ap.status_code == 200, ap.text
    rec = ap.json()
    assert rec["by"] == "admin@cox.com"
    j = c.post("/api/v1/s2tm/run-job", json={"approval_id": rec["id"], "env": "DEV", "tests": tests, "links": {}}).json()
    st = _wait(c, j["id"])
    assert st["state"] == "done" and len(st["result"]["entries"]) == len(tests) and st["phases"][0]["done"] == len(tests) and st["partial"] == len(tests)
    assert st["result"]["tables"]
    # an edit after approval is refused
    orig = tests[0]["sql"]
    tests[0]["sql"] = "SELECT 2 AS DIFF_COUNT FROM DUAL"
    assert c.post("/api/v1/s2tm/run-job", json={"approval_id": rec["id"], "env": "DEV", "tests": tests, "links": {}}).status_code == 409
    # approved by someone else -> refused
    import json as _j
    from app.services.field_registry import state_dir
    f = state_dir() / "s2tm_approvals.json"
    data = _j.loads(f.read_text())
    data[rec["id"]]["by"] = "someone.else@cox.com"
    f.write_text(_j.dumps(data))
    tests[0]["sql"] = orig
    assert c.post("/api/v1/s2tm/run-job", json={"approval_id": rec["id"], "env": "DEV", "tests": tests, "links": {}}).status_code == 403


def test_run_job_cancel_stops_before_next_statement(c):
    rows = _rows(c)
    tests = [{**t, "include": True} for t in c.post("/api/v1/s2tm/recon", json={"rows": rows}).json()["tests"]]
    rec = c.post("/api/v1/s2tm/approve", json={"env": "DEV", "tests": tests, "schemas": {}, "links": {}, "note": "", "doc_name": "m.xlsx", "resolved": _resolved(tests)}).json()
    j = c.post("/api/v1/s2tm/run-job", json={"approval_id": rec["id"], "env": "DEV", "tests": tests, "links": {}}).json()
    c.post(f"/api/v1/s2tm/job/{j['id']}/cancel")
    st = _wait(c, j["id"])
    assert st["state"] in ("cancelled", "done")


def test_corrected_workbook_is_a_new_file_with_changes_and_dismissals(c):
    from openpyxl import load_workbook
    rows = _rows(c)
    r = c.post("/api/v1/s2tm/corrected-workbook", json={"rows": rows, "doc_name": "m.xlsx", "improvements": [{"where": "Mapping row 3", "target": "CUST_DIM.CUST_NM", "change": "Widen to 50"}],
                                                        "dismissed": [{"where": "row 5", "target": "X", "message": "m", "reason": "known"}]})
    assert r.status_code == 200 and "m_corrected.xlsx" in r.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Mapping", "Changes to make", "Dismissed"] and wb["Changes to make"]["C2"].value == "Widen to 50" and wb["Dismissed"]["D2"].value == "known"
    assert wb["Mapping"].max_row == len(rows) + 1


def test_filter_spec_reaches_the_claude_prompt(c):
    rows = _rows(c)
    spec = {"period": None, "ctes": [{"table": "EDW.A", "alias": "A_F", "cte": "A_F AS (SELECT * FROM EDW.A WHERE D = 1)", "where": "D = 1", "keys": []}]}
    p = c.post("/api/v1/s2tm/glean-prompt", json={"rows": rows, "spec": spec}).json()["prompt"]
    assert "FILTER_SPEC" in p and "A_F AS (SELECT * FROM EDW.A WHERE D = 1)" in p
    assert "FILTER_SPEC>>>" not in c.post("/api/v1/s2tm/glean-prompt", json={"rows": rows}).json()["prompt"]


def test_jira_client_has_no_write_path():
    import pytest as _p
    from app.jira import client as jc
    assert not hasattr(jc.ReadOnlyJira, "create_issue")
    for m, path in (("POST", "/rest/api/2/issue"), ("PUT", "/rest/api/2/issue/DATA-1"), ("DELETE", "/rest/api/2/issue/DATA-1"), ("POST", "/rest/api/2/issue/DATA-1/comment")):
        with _p.raises(jc.JiraDenied):
            jc._allowed(m, path)
