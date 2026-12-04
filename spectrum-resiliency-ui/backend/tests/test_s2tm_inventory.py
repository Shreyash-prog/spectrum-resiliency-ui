"""The S2TM table inventory: typed database links, manual schema/table names, tables removed from the test, and specific reasons for a failed check."""
import os
import time

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

from app.services import s2tm_reach as rc, s2tm_verify as sv  # noqa: E402


def _row(i, ts, tt, tc, ss, st, sc):
    return {"id": f"M{i:03d}", "where": f"Sheet1 row {i}", "target_schema": ts, "target_table": tt, "target_column": tc, "source_schema": ss, "source_table": st, "source_column": sc,
            "target_type": "VARCHAR2(20)", "source_type": "VARCHAR2(20)"}


ROWS = [_row(1, "EDW", "T_ONE", "A", "STG", "S_ONE", "A"), _row(2, "EDW", "T_ONE", "B", "STG", "S_ONE", "B"),
        _row(3, "EDW", "T_TWO", "C", "STG", "S_TWO", "C"), _row(4, "EDW", "T_TWO", "D", "STG", "S_TWO", "D")]


@pytest.fixture(scope="module")
def c(tmp_path_factory):
    from fastapi.testclient import TestClient
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as cl:
        tok = cl.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": "Spectrum!Demo2026"}).json()["token"]
        cl.headers.update({"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"})
        yield cl


# ---------------------------------------------------------------- reasons
def test_new_reason_classes_and_codes_are_safe():
    assert rc.classify_error("ORA-01031: insufficient privileges") == "not_permitted"
    assert rc.classify_error("ORA-02063: preceding line from PEDW_LINK") == "link_failed"
    assert rc.classify_error("ORA-12154: TNS:could not resolve") == "missing_link"
    assert rc.classify_error("ORA-00942: table or view does not exist") == "missing_table"
    assert rc.classify_error("ORA-99999: something odd") == "other"
    assert rc.error_code("ORA-02019: connection description for remote database not found at host db01.corp.example") == "ORA-02019"
    assert rc.error_code("no code here") == ""
    assert "ORA-" not in " ".join(rc.SAFE_MSG.values()) and "db01" not in " ".join(rc.SAFE_MSG.values())
    # every reason has next steps the screen can offer
    assert all(k in rc.NEXT for k in rc.SAFE_MSG)


def test_link_names_are_validated_and_normalised():
    assert rc.normalize_link(" @pedw_read_only.world ") == "PEDW_READ_ONLY.WORLD"
    assert rc.normalize_link("PEDW") == "PEDW"
    for bad in ("", "A B", "X'; DROP TABLE T--", "A@B", "1ABC", "A..B", "A" * 200, "L;SELECT 1", '"Q"'):
        assert rc.normalize_link(bad) == "", bad


# ---------------------------------------------------------------- typed links
def test_typed_link_that_works_is_used_and_marked_typed():
    seen = []
    res = rc.resolve([{"schema": "EDW", "table": "T_ONE"}], direct=[], links=["OTHER"], probe=lambda s, t, lk: seen.append((s, t, lk)) or (True, "ok", ""), access={"EDW.T_ONE": "my_link.world"})
    r = res[0]
    assert seen == [("EDW", "T_ONE", "MY_LINK.WORLD")]
    assert r["status"] == "link" and r["via"] == "MY_LINK.WORLD" and r["typed"] is True and r["attempts"][0]["ok"] is True


def test_typed_link_that_fails_says_why_and_what_to_do():
    res = rc.resolve([{"schema": "EDW", "table": "T_ONE"}], direct=[], links=["OTHER"], probe=lambda s, t, lk: (False, "missing_link", "ORA-02019"), access={"EDW.T_ONE": "NOPE_LINK"})
    r = res[0]
    assert r["status"] == "error" and r["reason"] == rc.SAFE_MSG["missing_link"] and r["code"] == "ORA-02019"
    assert "type_link" in r["next"] and r["attempts"] == [{"link": "NOPE_LINK", "ok": False, "why": "missing_link", "code": "ORA-02019"}]
    assert "ORA-" not in r["reason"]


def test_use_anyway_keeps_the_link_but_the_sql_check_marks_it_unverified():
    res = rc.resolve([{"schema": "EDW", "table": "T_ONE"}], direct=[], links=[], probe=lambda *a: (False, "link_failed", "ORA-02063"), access={"EDW.T_ONE": "FLAKY"}, forced=["EDW.T_ONE"])
    r = res[0]
    assert r["status"] == "link" and r["forced"] is True and r["via"] == "FLAKY" and r["reason_code"] == "link_failed"
    out = sv.verify_tables("SELECT 1 FROM edw.t_one@flaky", {"EDW.T_ONE": {"status": r["status"], "via": r["via"], "forced": True}})
    assert not out["verified"] and "used anyway" in out["unverified"][0]["why"]


def test_every_failure_class_gets_its_own_reason_for_tables_with_no_typed_link():
    for why in ("not_permitted", "link_failed", "timeout", "network", "other"):
        r = rc.resolve([{"schema": "EDW", "table": "T"}], direct=[], links=["L"], probe=lambda *a, w=why: (False, w, ""))[0]
        assert r["status"] == "error" and r["reason_code"] == why and r["reason"] == rc.SAFE_MSG[why] and r["next"]
    r = rc.resolve([{"schema": "EDW", "table": "T"}], direct=[], links=["L"], probe=lambda *a: (False, "missing_table", ""))[0]
    assert r["status"] == "unresolved" and r["reason_code"] == "missing_table" and "schema" in r["next"]
    r = rc.resolve([{"schema": "EDW", "table": "T"}], direct=[], links=[], probe=lambda *a: (True, "ok", ""))[0]
    assert r["status"] == "unresolved" and r["reason_code"] == "no_links" and "type_link" in r["next"]


def test_the_most_useful_reason_wins_when_links_fail_differently():
    seq = iter([(False, "missing_table", ""), (False, "not_permitted", "ORA-01031"), (False, "timeout", "")])
    r = rc.resolve([{"schema": "EDW", "table": "T"}], direct=[], links=["A", "B", "C"], probe=lambda *a: next(seq))[0]
    assert r["reason_code"] == "not_permitted" and r["code"] == "ORA-01031" and [a["link"] for a in r["attempts"]] == ["A", "B", "C"]


# ---------------------------------------------------------------- removed tables
def test_removed_tables_are_not_probed_and_are_counted_separately():
    called = []
    res = rc.resolve([{"schema": "EDW", "table": "A"}, {"schema": "EDW", "table": "B"}], direct=["EDW.B"], links=["L"], probe=lambda *a: called.append(a) or True, removed=["edw.a"])
    assert [r["status"] for r in res] == ["removed", "direct"] and called == []
    h = rc.headline(res)
    assert h["total"] == 1 and h["removed"] == 1 and "1 removed from the test" in h["text"] and not h["blocked"]


# ---------------------------------------------------------------- endpoints
def test_access_keeps_typed_links_forced_list_and_rejects_bad_names(c):
    r = c.put("/api/v1/s2tm/access", json={"env": "DEV", "schema_default": {}, "tables": {"edw.t_one": " @my_link.world ", "EDW.T_TWO": "X'; DROP TABLE T--", "EDW.T_THREE": "SKIP"},
                                           "forced": ["edw.t_one", "not a table"]}).json()
    assert r["tables"] == {"EDW.T_ONE": "MY_LINK.WORLD", "EDW.T_THREE": "SKIP"}
    assert "EDW.T_TWO" not in r["tables"] and r["forced"] == ["EDW.T_ONE"]
    assert c.get("/api/v1/s2tm/access", params={"env": "DEV"}).json()["forced"] == ["EDW.T_ONE"]
    c.put("/api/v1/s2tm/access", json={"env": "DEV", "schema_default": {}, "tables": {}, "forced": []})


def _wait(c, jid):
    for _ in range(200):
        st = c.get(f"/api/v1/s2tm/job/{jid}").json()
        if st["state"] != "running":
            return st
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_reach_reports_removed_and_a_partial_recheck_keeps_the_rest(c):
    from app.demo import analytics as demo
    known = [f"{t['schema']}.{t['table']}" for t in demo.lt_tables(None, "")][:2]
    tabs = [{"schema": k.split(".")[0], "table": k.split(".")[1]} for k in known]
    full = _wait(c, c.post("/api/v1/s2tm/reach", json={"env": "DEV", "tables": tabs + [{"schema": "ZZ", "table": "NOPE"}], "removed": [known[1]]}).json()["id"])
    by = {t["name"]: t for t in full["result"]["tables"]}
    assert by[known[1]]["status"] == "removed" and full["result"]["headline"]["removed"] == 1
    # re-check one table only: the server keeps what it knew about the others
    part = _wait(c, c.post("/api/v1/s2tm/reach", json={"env": "DEV", "tables": [tabs[0]], "partial": True}).json()["id"])
    assert [t["name"] for t in part["result"]["tables"]] == [known[0]]
    from app.routers import s2tm_v2 as r2
    from app.services import state_json
    saved = state_json.read(r2._reach_file())
    key = [k for k in saved if k.endswith("|DEV|")][0]
    assert set(saved[key]) >= {known[0].upper(), known[1].upper(), "ZZ.NOPE"}


def test_recon_leaves_out_rows_of_removed_tables_and_refuses_when_no_target_is_left(c):
    base = {"rows": ROWS, "resolved": {f"{r}": {"status": "direct", "via": None} for r in ("EDW.T_ONE", "EDW.T_TWO", "STG.S_ONE", "STG.S_TWO")}}
    both = c.post("/api/v1/s2tm/recon", json=base).json()
    assert {t["target"] for t in both["tests"]} == {"EDW.T_ONE", "EDW.T_TWO"} and both["removed"] == [] and both["rows_left_out"] == 0
    one = c.post("/api/v1/s2tm/recon", json={**base, "removed": ["edw.t_two"]}).json()
    assert {t["target"] for t in one["tests"]} == {"EDW.T_ONE"} and one["removed"] == ["EDW.T_TWO"] and one["rows_left_out"] == 2
    assert all("T_TWO" not in t["sql"] and "S_TWO" not in t["sql"] for t in one["tests"])
    # a removed SOURCE table takes its mapping rows out too
    src = c.post("/api/v1/s2tm/recon", json={**base, "removed": ["STG.S_ONE"]}).json()
    assert {t["target"] for t in src["tests"]} == {"EDW.T_TWO"}
    gone = c.post("/api/v1/s2tm/recon", json={**base, "removed": ["EDW.T_ONE", "EDW.T_TWO"]})
    assert gone.status_code == 400 and "nothing to test" in gone.json()["detail"]


def test_removed_list_is_cleaned_and_binds_the_approval():
    from app.routers import s2tm_v2 as r2
    assert r2.clean_removed(["edw.a", "EDW.A", "bad name", "x;y.z", "S.T"]) == ["EDW.A", "S.T"]
    tests = [{"id": "T1", "sql": "SELECT 1 FROM DUAL"}]
    a = r2._fingerprint(tests, {}, "C", {}, [])
    b = r2._fingerprint(tests, {}, "C", {}, ["EDW.T_TWO"])
    assert a != b and b == r2._fingerprint(tests, {}, "C", {}, ["edw.t_two"])        # the removed set is part of what was approved


def test_a_table_removed_after_approval_makes_the_run_refuse(c):
    """The approval covers exactly the included set: running with a different removed list is refused."""
    base = {"rows": ROWS, "resolved": {f"{r}": {"status": "direct", "via": None} for r in ("EDW.T_ONE", "EDW.T_TWO", "STG.S_ONE", "STG.S_TWO")}}
    from app.routers import s2tm_v2 as r2
    r2._save_reach({"email": "admin@cox.com"}, "DEV", None, [{"name": n, "status": "direct", "via": None} for n in ("EDW.T_ONE", "EDW.T_TWO", "STG.S_ONE", "STG.S_TWO")])
    tests = [{**t, "include": True} for t in c.post("/api/v1/s2tm/recon", json={**base, "removed": ["EDW.T_TWO"]}).json()["tests"]]
    ap = c.post("/api/v1/s2tm/approve", json={"env": "DEV", "tests": tests, "resolved": base["resolved"], "removed": ["EDW.T_TWO"], "doc_name": "x.xlsx"})
    assert ap.status_code == 200, ap.text
    rid = ap.json()["id"]
    ok = c.post("/api/v1/s2tm/run", json={"approval_id": rid, "env": "DEV", "tests": tests, "removed": ["EDW.T_TWO"]})
    assert ok.status_code == 200, ok.text
    again = c.post("/api/v1/s2tm/run", json={"approval_id": rid, "env": "DEV", "tests": tests, "removed": []})
    assert again.status_code == 409


def test_report_lists_the_removed_tables():
    from app.routers import s2tm_v2 as r2
    m = r2._model({"doc": {"name": "x.xlsx", "kind": "xlsx"}, "rows": ROWS, "removed": ["edw.t_two"], "findings": [], "entries": []})
    titles = [s["title"] for s in m["sections"]]
    assert "Tables removed from this test" in titles
    sec = [s for s in m["sections"] if s["title"] == "Tables removed from this test"][0]
    assert sec["blocks"][0]["items"] == ["EDW.T_TWO"]
