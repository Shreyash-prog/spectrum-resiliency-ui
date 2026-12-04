"""The workbook test builder tab: the structured spec Claude gets (links, removed tables, date ranges, keys) and the checks run on its answer."""
import os

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

from tests.test_s2tm_inventory import ROWS  # noqa: E402


@pytest.fixture(scope="module")
def c(tmp_path_factory):
    from fastapi.testclient import TestClient
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as cl:
        tok = cl.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": "Spectrum!Demo2026"}).json()["token"]
        cl.headers.update({"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"})
        yield cl


RES = {"EDW.T_ONE": {"status": "direct", "via": None}, "STG.S_ONE": {"status": "link", "via": "PEDW_LINK"},
       "EDW.T_TWO": {"status": "direct", "via": None}, "STG.S_TWO": {"status": "link", "via": "PEDW_LINK"}}
DATES = {"EDW.T_ONE": {"target": {"conds": [{"column": "SNAP_DT", "kind": "date", "op": "between", "values": ["2026-01-01", "2026-01-31"]}], "join": "AND"}}}
BODY = {"rows": ROWS, "resolved": RES, "date_filters": DATES, "keys": {"EDW.T_ONE": ["A"]}, "removed": []}


def test_spec_carries_access_map_ranges_keys_and_removed(c):
    r = c.post("/api/v1/s2tm/builder-spec", json=BODY).json()
    sp = r["spec"]
    assert sp["access"]["STG.S_ONE"]["via"] == "PEDW_LINK" and sp["access"]["EDW.T_ONE"]["via"] is None
    assert sp["date_ranges"] and sp["date_ranges"][0]["table"] == "EDW.T_ONE" and "SNAP_DT" in sp["date_ranges"][0]["where"]
    assert sp["keys"]["EDW.T_ONE"] == ["A"] and sp["ctes"]
    assert r["tables"] == ["EDW.T_ONE", "EDW.T_TWO", "STG.S_ONE", "STG.S_TWO"]
    r2 = c.post("/api/v1/s2tm/builder-spec", json={**BODY, "removed": ["EDW.T_TWO"]}).json()
    assert "EDW.T_TWO" not in r2["spec"]["access"] and r2["removed"] == ["EDW.T_TWO"] and "STG.S_TWO" not in r2["spec"]["access"]
    assert "EDW.T_TWO" not in r2["targets"]


def test_removing_every_target_is_refused(c):
    assert c.post("/api/v1/s2tm/builder-spec", json={**BODY, "removed": ["EDW.T_ONE", "EDW.T_TWO"]}).status_code == 400


def test_prompt_contains_the_decisions(c):
    sp = c.post("/api/v1/s2tm/builder-spec", json={**BODY, "removed": ["EDW.T_TWO"]}).json()["spec"]
    p = c.post("/api/v1/ai-reliability/build-prompt", json={"mode": "s2tm", "s2tm": {"summary": {"total_mappings": 4, "sheet_names": ["S"]}, "dialect": "Oracle", "spec": sp}}).json()["prompt"]
    assert "TABLE ACCESS MAP" in p and "through database link @PEDW_LINK" in p
    assert "REMOVED FROM THIS TEST" in p and "EDW.T_TWO" in p
    assert "DATE RANGES" in p and "SNAP_DT" in p and "FILTER_SPEC" in p
    plain = c.post("/api/v1/ai-reliability/build-prompt", json={"mode": "s2tm", "s2tm": {"summary": {}, "dialect": "Oracle"}}).json()["prompt"]
    assert "REVIEWER DECISIONS" not in plain


def _test(i, sql, target="EDW.T_ONE"):
    return {"id": str(i), "target": target, "sql": sql, "include": True}


def test_verification_marks_unresolved_tables_wrong_paths_and_missing_dates(c):
    good = ("SELECT COUNT(*) FROM EDW.T_ONE t WHERE SNAP_DT BETWEEN DATE '2026-01-01' AND DATE '2026-01-31'")
    unknown = "SELECT COUNT(*) FROM EDW.NOT_IN_WORKBOOK"
    wrong_path = "SELECT COUNT(*) FROM STG.S_ONE@OTHER_LINK"
    removed_tbl = "SELECT COUNT(*) FROM EDW.T_TWO"
    r = c.post("/api/v1/s2tm/builder-verify", json={**BODY, "removed": ["EDW.T_TWO"], "tests": [_test(0, good), _test(1, unknown), _test(2, wrong_path), _test(3, removed_tbl, "EDW.T_TWO")]}).json()["tests"]
    v = {t["id"]: t["verification"] for t in r}
    assert v["0"]["verified"] is True, v["0"]
    assert not v["1"]["verified"] and not v["2"]["verified"] and not v["3"]["verified"]


def test_missing_date_predicate_is_flagged(c):
    r = c.post("/api/v1/s2tm/builder-verify", json={**BODY, "tests": [_test(0, "SELECT COUNT(*) FROM EDW.T_ONE")]}).json()["tests"][0]["verification"]
    assert not r["verified"] and any("date filter" in w for w in r["why"])


def test_workbook_rows_reads_the_fixture(c):
    path = os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "e2e", "fixtures", "s2tm_requirements.xlsx")
    with open(path, "rb") as fh:
        r = c.post("/api/v1/s2tm/workbook-rows", files={"file": ("m.xlsx", fh.read(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 200 and isinstance(r.json()["rows"], list)
