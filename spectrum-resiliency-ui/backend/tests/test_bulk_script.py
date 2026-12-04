"""SQL studio bulk scripts: a SELECT picks the configs, a values file changes them; nothing is written."""
import os

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")
from fastapi.testclient import TestClient  # noqa: E402

from app.services.bulk_script import keys_from, parse_changes  # noqa: E402


@pytest.fixture(scope="module")
def c(tmp_path_factory):
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as cl:
        tok = cl.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": "Spectrum!Demo2026"}).json()["token"]
        cl.headers.update({"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"})
        yield cl


def test_values_file_formats():
    ops, err = parse_changes("config_path,value,op\nemail.from,team@cox.com,\nload.lag_days,2,\nabort_on_error.enabled,true,\nold.key,,unset\n", "c.csv")
    assert not err and [o["value"] for o in ops] == ["team@cox.com", 2, True, None] and ops[3]["op"] == "unset"
    ops, err = parse_changes("email.from = a@cox.com\n# note\nload.type: A\n@is_active = N\nbad path = 1")
    assert [o["path"] for o in ops] == ["email.from", "load.type", "@is_active"] and "line 5" in err[0]
    ops, _ = parse_changes('{"email.from": "x@cox.com", "load.lag_days": 3}')
    assert ops[1]["value"] == 3
    ops, _ = parse_changes("email.from = a@cox.com\nemail.from = b@cox.com")
    assert len(ops) == 1 and ops[0]["value"] == "b@cox.com"              # later line wins
    assert keys_from(["workflow_nm"], [])[1].startswith("The SELECT must return")


def test_preview_applies_changes_to_every_matched_config_and_writes_nothing(c):
    all_rows = c.get("/api/v1/studio/configs", params={"limit": 500}).json()
    items = all_rows.get("items") or all_rows.get("configs") or all_rows
    eh = [r for r in items if (r.get("framework") or "eh") == "eh"]
    assert len(eh) >= 2
    sql = ("SELECT WORKFLOW_NM, MAPPING_NM, JOB_NM FROM CHARTER.INFA_PROCESS_METADATA_CFG "
           "WHERE JSON_VALUE(CONFIG_JSON, '$.target.schema') IS NOT NULL AND IS_ACTIVE = 'Y' FETCH FIRST 3 ROWS ONLY")
    r = c.post("/api/v1/studio/bulk-script/preview", json={"sql": sql, "changes_text": "config_path,value\nemail.from,bulk_test@cox.com\nload.lag_days,4\n", "changes_name": "c.csv"})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["matched"] == 3 and len(p["results"]) == 3 and not p["parse_errors"]
    for res in p["results"]:
        assert res["after"]["email"]["from"] == "bulk_test@cox.com" and res["after"]["load"]["lag_days"] == 4
        assert "email.from" in res["changed_paths"] and res["columns_before"]
    k = p["results"][0]["key"]
    still = c.get("/api/v1/studio/configs/one", params=k).json()
    assert still["config"]["email"].get("from") != "bulk_test@cox.com"          # preview only


def test_preview_explains_bad_sql(c):
    r = c.post("/api/v1/studio/bulk-script/preview", json={"sql": "SELECT MAPPING_NM FROM CHARTER.INFA_PROCESS_METADATA_CFG", "changes_text": "a.b = 1"})
    assert r.status_code == 400 and "must return" in r.json()["detail"]
    r = c.post("/api/v1/studio/bulk-script/preview", json={"sql": "DELETE FROM CHARTER.INFA_PROCESS_METADATA_CFG", "changes_text": "a.b = 1"})
    assert r.status_code == 400 and "did not run" in r.json()["detail"]
