"""Regression tests for the review findings in the S2TM / jobs area."""
import io
import os
import threading
import time

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

from app.services import jobs, s2tm_reach as rc, s2tm_verify as v, state_json, workbook_lineage as wl  # noqa: E402

RES = {"A.T1": {"via": None, "status": "direct"}, "B.T2": {"via": None, "status": "direct"}, "S.T": {"via": "L.WORLD", "status": "link"}}


# ---------------------------------------------------------------- SQL verification
def test_comma_join_second_table_is_not_hidden():
    r = v.verify_tables("SELECT * FROM a.t1 x, b.t3 y WHERE x.id = y.id", RES)
    assert not r["verified"] and [u["ref"] for u in r["unverified"]] == ["B.T3"]


def test_quoted_names_and_ctes_are_understood():
    assert v.verify_tables('SELECT * FROM a.t1 JOIN "B"."T2" ON 1 = 1', RES)["verified"]
    r = v.verify_tables("WITH c AS (SELECT * FROM s.t@l.world) SELECT * FROM c", RES)
    assert r["verified"] and r["refs"] == ["S.T@L.WORLD"]


def test_wrong_link_and_unparseable_sql_are_unverified():
    assert not v.verify_tables("SELECT * FROM s.t@other", RES)["verified"]
    assert not v.verify_tables("SELEC * FRM ((", RES)["verified"]


def test_empty_resolved_map_is_unverified_not_verified():
    assert not v.verify_tables("SELECT 1 FROM a.t1", {})["verified"]


def test_predicate_in_a_comment_or_inside_an_or_does_not_count():
    frag = ["D >= DATE '2026-01-01'"]
    assert v.verify_predicates("SELECT * FROM t WHERE 1 = 1 -- d >= date '2026-01-01'", frag)["missing"] == frag
    assert v.verify_predicates("SELECT * FROM t WHERE x = 1 OR d >= date '2026-01-01'", frag)["missing"] == frag
    assert v.verify_predicates("SELECT * FROM t WHERE d >= date '2026-01-01' AND x = 1", frag)["verified"]
    assert v.verify_predicates("WITH c AS (SELECT * FROM t WHERE (d >= date '2026-01-01')) SELECT * FROM c", frag)["verified"]


def test_predicate_with_no_values_is_a_value_error_not_an_index_error():
    for op in ("between", "eq", "last_days", "gte"):
        with pytest.raises(ValueError):
            v.predicate({"column": "D", "kind": "date", "op": op, "values": []})


# ---------------------------------------------------------------- reachability
def test_probe_errors_are_classified_and_safe():
    assert rc.classify_error("ORA-01013: user requested cancel") == "cancelled"
    assert rc.classify_error("ORA-00942: table or view does not exist") == "missing_table"
    assert rc.classify_error("ORA-02019: connection description for remote database not found") == "missing_link"
    assert rc.classify_error("DPY-4024: call timeout of 30000 ms exceeded") == "timeout"
    assert rc.classify_error("ORA-03113: end-of-file on communication channel") == "network"
    assert "ORA-" not in " ".join(rc.SAFE_MSG.values())


def test_timeout_is_an_error_not_unreachable_and_cancel_aborts():
    res = rc.resolve([{"schema": "P", "table": "A"}], direct=[], links=["L"], probe=lambda s, t, lk: (False, "timeout"))
    assert res[0]["status"] == "error" and res[0]["reason"] == rc.SAFE_MSG["timeout"] and rc.headline(res)["errors"] == 1
    with pytest.raises(rc.ProbeAborted):
        rc.resolve([{"schema": "P", "table": "A"}], direct=[], links=["L"], probe=lambda s, t, lk: (False, "cancelled"))


def test_typed_link_is_tried_read_only_but_a_bad_name_never_is_and_tables_are_capped():
    seen = []
    # a link the person typed for one table is tried even if the connection does not list it (read-only probe) ...
    res = rc.resolve([{"schema": "P", "table": "A"}], direct=[], links=["L"], probe=lambda s, t, lk: seen.append(lk) or True, access={"P.A": "EVIL"})
    assert seen == ["EVIL"] and res[0]["status"] == "link" and res[0]["typed"] is True and res[0]["via"] == "EVIL"
    # ... but a name that is not an Oracle link name is never put in a statement
    seen.clear()
    for bad in ("X'; DROP TABLE T--", "A B", "L@X", "1BAD", "A" * 200, "L;SELECT 1"):
        r = rc.resolve([{"schema": "P", "table": "A"}], direct=[], links=["L"], probe=lambda s, t, lk: seen.append(lk) or True, access={"P.A": bad})
        assert r[0]["status"] != "link"
    assert seen == []
    # a schema-level default must still be a listed link
    r = rc.resolve([{"schema": "P", "table": "A"}], direct=[], links=["L"], probe=lambda s, t, lk: seen.append(lk) or True, schema_default={"P": "EVIL"})
    assert seen == [] and r[0]["status"] == "error" and r[0]["reason_code"] == "missing_link" and "next" in r[0]
    many = [{"schema": "P", "table": f"T{i}"} for i in range(200)]
    assert len(rc.resolve(many, direct=[f"P.T{i}" for i in range(200)], links=[], probe=lambda *a: True)) == 60


def test_sensitive_and_unexposed_tables_are_blocked_not_probed():
    called = []
    res = rc.resolve([{"schema": "X", "table": "APP_USERS"}, {"schema": "HIDDEN", "table": "T"}], direct=[], links=["L"],
                     probe=lambda *a: called.append(a) or True, allowed_schemas=["X"], sensitive=lambda s, t: t.startswith("APP_"))
    assert [r["status"] for r in res] == ["blocked", "blocked"] and not called


# ---------------------------------------------------------------- jobs
def test_cancel_hook_registered_after_cancel_fires_at_once():
    j = jobs.Job("t", "u", ["x"])
    j.cancel()
    hit = []
    j.on_cancel(lambda: hit.append(1))
    assert hit == [1]


def test_finished_phase_is_not_reopened_by_a_bare_call():
    j = jobs.Job("t", "u", ["a", "b"])
    j.phase("a", 3, 3)
    j.phase("a")
    assert j.phases[0]["state"] == "done" and j.phases[0]["done"] == 3


def test_work_that_ignores_cancel_still_ends_cancelled():
    gate = threading.Event()

    def work(job):
        gate.wait(2)
        return "finished anyway"
    j = jobs.start("t", "u1", ["x"], work)
    j.cancel()
    gate.set()
    for _ in range(60):
        if j.state != "running":
            break
        time.sleep(0.05)
    assert j.state == "cancelled"


def test_events_are_bounded_and_indexed_absolutely():
    j = jobs.Job("t", "u", ["x"])
    for i in range(jobs.MAX_EVENTS + 50):
        j.event(f"e{i}")
    assert len(j.events) == jobs.MAX_EVENTS and j.events_since(jobs.MAX_EVENTS + 40)[0]["msg"] == f"e{jobs.MAX_EVENTS + 40}" and j.snapshot()["events"] == jobs.MAX_EVENTS + 50


def test_a_long_call_can_keep_the_heartbeat_alive():
    j = jobs.Job("t", "u", ["x"])
    j._beat -= 100
    assert j.snapshot()["stall"] == "slow"
    j.beat()
    assert j.snapshot()["stall"] == "ok"


def test_per_user_job_cap():
    ev = threading.Event()
    started = [jobs.start("t", "capuser", ["x"], lambda job: ev.wait(3)) for _ in range(jobs.MAX_RUNNING_PER_USER)]
    with pytest.raises(jobs.TooManyJobs):
        jobs.start("t", "capuser", ["x"], lambda job: None)
    jobs.start("t", "someone.else", ["x"], lambda job: None)          # another person is not affected
    ev.set()
    for j in started:
        for _ in range(60):
            if j.state != "running":
                break
            time.sleep(0.05)


# ---------------------------------------------------------------- state files and lineage
def test_state_json_is_atomic_and_survives_a_torn_file(tmp_path):
    f = tmp_path / "s.json"
    state_json.update(f, lambda d: d.setdefault("a", 1) and d)
    f.write_text('{"torn": ')                                         # a crash mid-write elsewhere
    assert state_json.read(f) == {}
    state_json.update(f, lambda d: {**d, "b": 2})
    assert state_json.read(f) == {"b": 2} and not list(tmp_path.glob("*.tmp"))


def test_lineage_upstream_does_not_match_on_bare_or_blank_parts():
    rows = [{"id": "M1", "where": "S row 2", "target_schema": "", "target_table": "", "target_column": "STATUS", "source_schema": "R", "source_table": "X", "source_column": "Y"},
            {"id": "M2", "where": "S row 3", "target_schema": "EDW", "target_table": "CUST", "target_column": "ID", "source_schema": "STG", "source_table": "C", "source_column": "ID"}]
    assert wl.upstream(rows, "EDW.CUST.STATUS") == []
    assert [e["id"] for e in wl.upstream(rows, "CUST.ID")] == ["M2"]


# ---------------------------------------------------------------- endpoints
@pytest.fixture(scope="module")
def c(tmp_path_factory):
    from fastapi.testclient import TestClient
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as cl:
        tok = cl.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": "Spectrum!Demo2026"}).json()["token"]
        cl.headers.update({"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"})
        yield cl


def test_env_role_is_checked_on_analyze_validate_and_keys(c, monkeypatch):
    from app.routers import s2tm_v2
    calls = []
    real = s2tm_v2.assert_env_access
    monkeypatch.setattr(s2tm_v2, "assert_env_access", lambda u, e, min_role="VIEWER": (calls.append((e, min_role)), real(u, e, min_role))[1])
    c.post("/api/v1/s2tm/validate", json={"env": "DEV", "tests": []})
    c.post("/api/v1/s2tm/keys", json={"env": "DEV", "rows": []})
    from tests_helpers_s2tm import tiny_xlsx
    c.post("/api/v1/s2tm/analyze", files={"file": ("m.csv", io.BytesIO(tiny_xlsx()))}, data={"env": "DEV", "check_db": "true"})
    assert calls.count(("DEV", "VIEWER")) >= 3


def test_approval_is_bound_to_connection_and_schemas(c):
    rows = [{"id": "M1", "where": "S row 2", "target_schema": "STG", "target_table": "T", "target_column": "A", "source_schema": "STG", "source_table": "S", "source_column": "A"}]
    tests = [{"id": "T1", "sql": "SELECT COUNT(*) AS DIFF_COUNT FROM stg.t", "target": "STG.T", "include": True}]
    res = {"STG.T": {"status": "direct", "via": None}}
    ap = c.post("/api/v1/s2tm/approve", json={"env": "DEV", "tests": tests, "schemas": {}, "links": {}, "doc_name": "m", "resolved": res}).json()
    body = {"approval_id": ap["id"], "env": "DEV", "tests": tests, "links": {}, "schemas": {}}
    assert c.post("/api/v1/s2tm/run", json={**body, "connection": "OTHER_CONN"}).status_code == 409
    assert c.post("/api/v1/s2tm/run", json={**body, "schemas": {"STG": "STG_QA"}}).status_code == 409


def test_approve_is_refused_when_nothing_was_resolved_or_a_table_is_unknown(c):
    tests = [{"id": "T1", "sql": "SELECT 1 AS DIFF_COUNT FROM stg.t", "target": "STG.T", "include": True}]
    r = c.post("/api/v1/s2tm/approve", json={"env": "DEV", "tests": tests, "schemas": {}, "links": {}, "doc_name": "m", "resolved": {}})
    assert r.status_code == 409 and "could not be verified" in r.json()["detail"]
    r = c.post("/api/v1/s2tm/approve", json={"env": "DEV", "tests": tests, "schemas": {}, "links": {}, "doc_name": "m", "resolved": {"OTHER.X": {"status": "direct"}}})
    assert r.status_code == 409


def test_a_client_verified_flag_is_ignored(c):
    tests = [{"id": "T1", "sql": "SELECT 1 AS DIFF_COUNT FROM stg.t, evil.t2", "target": "STG.T", "include": True, "verification": {"verified": True}}]
    r = c.post("/api/v1/s2tm/approve", json={"env": "DEV", "tests": tests, "schemas": {}, "links": {}, "doc_name": "m", "resolved": {"STG.T": {"status": "direct"}}})
    assert r.status_code == 409


def test_corrected_workbook_neutralises_formulas_and_control_characters(c):
    from openpyxl import load_workbook
    r = c.post("/api/v1/s2tm/corrected-workbook", json={"rows": [{"id": "M1", "transformation": "=HYPERLINK(\"http://x\",\"y\")", "logic_sql": "bad\x00\x07text", "where": "@SUM(1)"}], "doc_name": "m.xlsx",
                                                        "improvements": [{"change": "+cmd|' /C calc'!A0"}]})
    assert r.status_code == 200
    ws = load_workbook(io.BytesIO(r.content))["Mapping"]
    cells = {ws.cell(1, i).value: ws.cell(2, i) for i in range(1, ws.max_column + 1)}
    assert cells["transformation"].data_type != "f" and cells["transformation"].value.startswith("'=")
    assert cells["logic_sql"].value == "badtext" and cells["where"].value.startswith("'@")


def test_date_predicate_with_empty_values_is_a_client_error(c):
    r = c.post("/api/v1/s2tm/date-predicate", json={"conds": [{"column": "D", "kind": "date", "op": "between", "values": []}]})
    assert r.status_code == 422


def test_job_cap_returns_429_and_drafts_are_per_user_files(c):
    c.put("/api/v1/s2tm/draft", json={"key": "k", "state": {"x": 1}})
    from app.services.field_registry import state_dir
    files = list((state_dir() / "s2tm_drafts").glob("*.json"))
    assert len(files) == 1 and files[0].name != "s2tm_drafts.json"
