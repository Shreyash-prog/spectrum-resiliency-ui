"""Profile table as a job: phases, partial columns, cancel, owner isolation, history, SELECT-only (fakes, no Oracle)."""
import os
import time
from contextlib import contextmanager

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

from app.services import jobs, oracle_metadata, verity_profile as vp  # noqa: E402
from app.services import ai_reliability_service as svc  # noqa: E402


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    from fastapi.testclient import TestClient
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as cl:
        yield cl


def _login(client, email):
    tok = client.post("/api/v1/auth/login", json={"email": email, "password": "Spectrum!Demo2026"}).json()["token"]
    return {"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"}


def _wait(client, hdr, jid):
    for _ in range(300):
        st = client.get(f"/api/v1/ai-reliability/profile-job/{jid}", headers=hdr).json()
        if st["state"] != "running":
            return st
        time.sleep(0.05)
    raise AssertionError("profile job did not finish")


BODY = {"env": "DEV", "schema": "EDW", "table": "LABOR_SNAPSHOT_INT"}


def test_demo_profile_walks_every_phase_and_streams_columns(client):
    hdr = _login(client, "admin@cox.com")
    r = client.post("/api/v1/ai-reliability/profile-job", json=BODY, headers=hdr)
    assert r.status_code == 200, r.text
    first = r.json()
    assert first["state"] == "running" and [p["name"] for p in first["phases"]] == vp.PHASES
    st = _wait(client, hdr, first["id"])
    assert st["state"] == "done" and all(p["state"] == "done" for p in st["phases"])
    cols = st["result"]["columns"]
    assert cols and len(st["partial_items"]) == len(cols)
    assert {p["column"] for p in st["partial_items"]} == {c["column_name"] for c in cols}
    assert st["expected_s"] is None                     # fewer than three runs of history
    assert st["result"]["column_stats"]                 # same payload shape as /discover


def test_other_people_cannot_see_or_cancel_the_job(client):
    a, b = _login(client, "admin@cox.com"), _login(client, "editor@cox.com")
    jid = client.post("/api/v1/ai-reliability/profile-job", json=BODY, headers=a).json()["id"]
    assert client.get(f"/api/v1/ai-reliability/profile-job/{jid}", headers=b).status_code == 404
    assert client.post(f"/api/v1/ai-reliability/profile-job/{jid}/cancel", headers=b).status_code == 404
    _wait(client, a, jid)


def test_cancel_stops_the_job_and_keeps_partial_columns(client):
    hdr = _login(client, "admin@cox.com")
    jid = client.post("/api/v1/ai-reliability/profile-job", json=BODY, headers=hdr).json()["id"]
    time.sleep(0.45)
    assert client.post(f"/api/v1/ai-reliability/profile-job/{jid}/cancel", headers=hdr).status_code == 200
    st = _wait(client, hdr, jid)
    assert st["state"] == "cancelled" and st["result"] is None


def test_bad_or_sensitive_names_are_a_400_not_a_failed_job(client):
    hdr = _login(client, "admin@cox.com")
    r = client.post("/api/v1/ai-reliability/profile-job", json={**BODY, "table": "T; DROP TABLE X"}, headers=hdr)
    assert r.status_code == 400


def test_unknown_job_is_404(client):
    hdr = _login(client, "admin@cox.com")
    assert client.get("/api/v1/ai-reliability/profile-job/job_nope", headers=hdr).status_code == 404


# ------------------------------------------------------------------ the real path with a fake database
class _Cur:
    def __init__(self, log, ncols):
        self.log, self.n, self.sql = log, ncols, ""

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, binds=None):
        self.sql = sql
        self.log.append(sql)

    def fetchone(self):
        s = self.sql
        if "NUM_ROWS" in s:
            return (1000,)
        if "TOTAL_CNT" in s:
            k = s.count("IS NULL THEN 1")
            extra = s.count("< 0 THEN") * 2
            return tuple([1000] + [5] * k + [0] * extra)
        return None

    def fetchall(self):
        return [("a", 1, 2.0)]


class _Conn:
    def __init__(self, log):
        self.log, self.cancelled = log, False

    def cursor(self):
        return _Cur(self.log, 3)

    def cancel(self):
        self.cancelled = True


def test_real_path_is_select_only_reports_phases_and_partial_columns(monkeypatch):
    log = []
    cols = [{"column_name": f"C{i}", "data_type": "NUMBER" if i % 2 == 0 else "VARCHAR2"} for i in range(14)]
    monkeypatch.setattr(oracle_metadata, "describe_table", lambda *a, **k: {"columns": cols, "primary_keys": ["C0"]})
    monkeypatch.setattr(svc, "_fetch_column_comments", lambda *a, **k: {})

    @contextmanager
    def fake_conn(env, connection):
        yield _Conn(log)
    monkeypatch.setattr(svc, "data_connection", fake_conn)
    monkeypatch.setattr(svc, "set_call_timeout", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(vp, "set_call_timeout", lambda *a, **k: None)
    job = jobs.start("verity_profile", "x@cox.com", vp.PHASES, lambda j: vp.run(j, env=None, connection=None, schema="EDW", table="T_ONE"))
    for _ in range(200):
        if job.state != "running":
            break
        time.sleep(0.02)
    assert job.state == "done", job.error
    assert log and all(s.lstrip().upper().startswith("SELECT") for s in log)
    assert len(job.partial) == 14 and job.result["null_counts"]["C0"] == 5
    names = [p["name"] for p in job.phases]
    assert names == vp.PHASES and all(p["state"] == "done" for p in job.phases)
    stat_phase = job.phases[4]
    assert stat_phase["done"] == stat_phase["total"] == 14


def test_cancel_calls_the_running_connections_cancel(monkeypatch):
    holder = vp._Holder()
    c = _Conn([])
    holder.set(c)
    holder.cancel()
    assert c.cancelled
    holder.set(None)
    holder.cancel()                                     # nothing running: no error


def test_expected_duration_only_after_three_runs(tmp_path, monkeypatch):
    from app.services import field_registry
    monkeypatch.setattr(field_registry, "state_dir", lambda: tmp_path)
    for s in (10, 20):
        vp._record("A@cox.com", s)
    assert vp.expected_s("a@cox.com") is None
    vp._record("a@cox.com", 30)
    assert vp.expected_s("a@cox.com") == 20
    assert vp.expected_s("someone.else@cox.com") is None


# ---- F1: the profile job honours the connection's schema list, refuses system schemas, and writes the query log
def test_validate_refuses_system_schemas_and_schemas_outside_the_connection_list(monkeypatch):
    import pytest
    from app.services import verity_profile as vp
    for sch, tab in (("SYS", "USER$"), ("SYS", "DBA_USERS"), ("SYSTEM", "AUD$"), ("XDB", "X")):
        with pytest.raises(ValueError):
            vp.validate(sch, tab, None, env="PROD")
    with pytest.raises(ValueError, match="allowed schema list"):
        vp.validate("HR_PRIVATE", "EMPLOYEES", None, env="PROD")                 # not in CHARTER / DODS / ETL_AUDIT
    assert vp.validate("CHARTER", "INFA_PROCESS_METADATA_CFG", None, env="PROD") == ("CHARTER", "INFA_PROCESS_METADATA_CFG")
    with pytest.raises(ValueError):
        vp.validate("CHARTER", "APP_USERS", None, env="PROD")                    # the app's own accounts table


def test_validate_follows_a_wildcard_service_account_connection(monkeypatch):
    import pytest
    from app import database
    from app.services import verity_profile as vp
    from app.resiliency import guarded_sql
    monkeypatch.setattr(guarded_sql, "connections_for", lambda env, resolve=True: [
        {"name": "SBEDW", "label": "SBEDW", "default": False, "schemas": ["CALL", "CCAP", "EDW"], "all_schemas": True}])
    assert vp.validate("EDW", "CUSTOMER_PRODUCT_FACT", None, env="PROD", connection="SBEDW")[0] == "EDW"
    with pytest.raises(ValueError):
        vp.validate("SYS", "USER$", None, env="PROD", connection="SBEDW")
    with pytest.raises(ValueError):
        vp.validate("HR", "T", None, env="PROD", connection="SBEDW")             # not one the account can read
    with pytest.raises(ValueError, match="not onboarded"):
        vp.validate("EDW", "T", None, env="PROD", connection="NOPE")


def test_every_statement_of_the_live_profile_is_written_to_the_query_log(monkeypatch):
    import time
    from contextlib import contextmanager
    from app.platform import store
    from app.services import jobs, verity_profile as vp, ai_reliability_service as svc, oracle_metadata
    seen = []

    class Cur:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, sql, binds=None): seen.append(sql)
        def fetchone(self): return tuple([3] * 30)
        def fetchall(self): return [("a",)]

    class Conn:
        def cursor(self): return Cur()
        def cancel(self): pass

    @contextmanager
    def fake_conn(env, connection): yield Conn()
    import uuid
    me = f"qa.logger.{uuid.uuid4().hex[:8]}@spectrum.com"            # the query log persists between runs: a fresh actor each time
    monkeypatch.setattr(svc, "data_connection", fake_conn)
    monkeypatch.setattr(svc, "_fetch_column_comments", lambda *a, **k: {})
    monkeypatch.setattr(vp, "set_call_timeout", lambda *a, **k: None)
    monkeypatch.setattr(oracle_metadata, "describe_table", lambda *a, **k: {"columns": [{"column_name": "A", "data_type": "VARCHAR2"}], "primary_keys": []})
    j = jobs.start("verity_profile", me, vp.PHASES, lambda job: vp.run(job, env="DEV", connection=None, schema="CHARTER", table="T1", owner=me))
    for _ in range(200):
        if j.state != "running":
            break
        time.sleep(0.05)
    assert j.state == "done", j.error
    rows = store.rows("SELECT source, actor, sql_text, status FROM so_query_log WHERE actor = ? AND source = 'verity_profile'", (me,))
    assert len(rows) == len(seen) >= 3 and all(r["status"] == "OK" for r in rows)
    assert any("SELECT" in r["sql_text"].upper() and 'FROM "CHARTER"."T1"' in r["sql_text"] for r in rows)
