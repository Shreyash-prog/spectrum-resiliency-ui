"""AI reliability: classifier, exec-sql, save path and run bookkeeping (fakes, no Oracle)."""
import datetime as dt
from contextlib import contextmanager

import pytest

from app.services import adhoc_sql_service as adhoc
from app.services import ai_reliability_exec_service as ex
from app.services import ai_reliability_service as svc


# ----------------------------------------------------------------- classifier

@pytest.mark.parametrize("expected,rows,cols,ttype,want", [
    # audit: "no more than 5 rows" used to be inverted
    ("no more than 5 rows", [(1,)] * 3, ["ID"], "CUSTOM", "PASSED"),
    ("no more than 5 rows", [(1,)] * 10, ["ID"], "CUSTOM", "FAILED"),
    ("not more than 5", [(5,)], ["CNT"], "", "PASSED"),
    ("not less than 100", [(150,)], ["CNT"], "", "PASSED"),
    ("not less than 100", [(50,)], ["CNT"], "", "FAILED"),
    # audit: COUNT(*) AS NULL_ROWS with "0 rows" used to FAIL on a 0 count
    ("0 rows", [(0,)], ["NULL_ROWS"], "NOT_NULL", "PASSED"),
    ("0 rows", [(12,)], ["NULL_ROWS"], "NOT_NULL", "FAILED"),
    ("0 rows", [], ["ID"], "NOT_NULL", "PASSED"),
    ("0 rows", [(1, "x")], ["ID", "V"], "NOT_NULL", "FAILED"),
    # decimals / percentages compare as numbers, not row counts
    ("less than 1%", [(0.5,)], ["NULL_PCT"], "", "PASSED"),
    ("less than 1%", [(1.5,)], ["NULL_PCT"], "", "FAILED"),
    ("less than 0.5", [(0.4,)], ["X"], "", "PASSED"),
    ("count between 1000 and 10000", [(5000,)], ["ROW_CNT"], "VOLUME", "PASSED"),
    ("count between 1,000 and 10,000", [(50,)], ["ROW_CNT"], "VOLUME", "FAILED"),
    ("at least 1 row", [(1,)], ["X"], "", "PASSED"),
    ("more than 5", [(5,)], ["CNT"], "", "FAILED"),
    ("more than 5", [(6,)], ["CNT"], "", "PASSED"),
    ("at most 3", [(3,)], ["CNT"], "", "PASSED"),
    ("exactly 7", [(7,)], ["CNT"], "", "PASSED"),
    ("at least 10 and at most 20", [(15,)], ["CNT"], "", "PASSED"),
    ("at least 10 and at most 20", [(25,)], ["CNT"], "", "FAILED"),
    # presence semantics: an all-NULL MAX() row means "no data"
    ("rows present", [(None,)], ["MAX_DT"], "FRESHNESS", "FAILED"),
    ("", [(None,)], ["MAX_DT"], "FRESHNESS", "FAILED"),
    ("", [(dt.datetime(2026, 1, 1),)], ["MAX_DT"], "FRESHNESS", "PASSED"),
    ("", [], ["ID"], "UNIQUE", "PASSED"),
])
def test_classify(expected, rows, cols, ttype, want):
    result, _fail, _rr = ex._classify(expected, rows, cols, ttype)
    assert result == want, (expected, rows, result)


def test_classify_freshness_within_days():
    now = dt.datetime(2026, 10, 23, 9, 0)
    fresh = [(dt.datetime(2026, 10, 22, 0, 0),)]
    stale = [(dt.datetime(2026, 10, 18, 0, 0),)]
    assert ex._classify("within 2 days", fresh, ["MAX_DT"], "FRESHNESS", now=now)[0] == "PASSED"
    assert ex._classify("within 2 days", stale, ["MAX_DT"], "FRESHNESS", now=now)[0] == "FAILED"
    assert ex._classify("within 24 hours", [(None,)], ["MAX_DT"], "FRESHNESS", now=now)[0] == "FAILED"


def test_classify_returns_numeric_actual():
    r, fc, rr = ex._classify("0 rows", [(0,)], ["NULL_ROWS"], "NOT_NULL")
    assert (r, fc, rr) == ("PASSED", 0, 1)
    r, fc, _ = ex._classify("less than 1%", [(0.25,)], ["PCT"], "")
    assert fc == 0.25


def test_validate_sql_safe_wrapper():
    assert ex.validate_sql_safe("SELECT 1 FROM DUAL;") == (True, None)
    ok, why = ex.validate_sql_safe("DROP/**/TABLE x")
    assert not ok and why


# ----------------------------------------------------------------- fakes

class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.description = None
        self._rows = []
        self.rowcount = 0
        self.arraysize = 100

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def close(self):
        pass

    def execute(self, sql, params=None):
        self.conn.executed.append((sql, dict(params or {})))
        handler = self.conn.handler
        desc, rows = handler(sql, params or {}) if handler else (None, [])
        self.description = [(c,) for c in desc] if desc else None
        self._rows = list(rows)
        self.rowcount = len(self._rows)

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def fetchall(self):
        out, self._rows = self._rows, []
        return out

    def fetchmany(self, n):
        out, self._rows = self._rows[:n], self._rows[n:]
        return out


class FakeConn:
    def __init__(self, handler=None):
        self.handler = handler
        self.executed = []
        self.commits = 0
        self.call_timeout = 0
        self.timeouts_seen = []

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def __setattr__(self, k, v):
        if k == "call_timeout" and "timeouts_seen" in self.__dict__:
            self.__dict__["timeouts_seen"].append(v)
        object.__setattr__(self, k, v)


def make_getter(conn):
    @contextmanager
    def getter(env=None, connection=None):
        conn.last_env = env
        conn.last_connection = connection
        yield conn
    return getter


# ----------------------------------------------------------------- exec-sql

def test_exec_sql_rejects_ddl_without_touching_db():
    conn = FakeConn()
    out = adhoc.exec_adhoc_sql("DEV", "DODS", "CHARTER", "DROP/**/TABLE x",
                               user_email="a@cox.com", _get_connection=make_getter(conn))
    assert out["ok"] is False and "SELECT" in out["error_message"]
    assert conn.executed == []


def test_exec_sql_blocks_auth_tables():
    conn = FakeConn()
    out = adhoc.exec_adhoc_sql("DEV", "DODS", "CHARTER", "select * from charter.app_users",
                               _get_connection=make_getter(conn))
    assert out["ok"] is False and "APP_USERS" in out["error_message"]


def test_exec_sql_caps_rows_and_sets_timeout():
    rows = [(i, "x") for i in range(7000)]
    conn = FakeConn(lambda sql, p: (["ID", "V"], rows))
    out = adhoc.exec_adhoc_sql("DEV", "DODS", "CHARTER", "SELECT ID, V FROM T;",
                               fetch_limit=999999, _get_connection=make_getter(conn))
    assert out["ok"] and out["row_count"] == 5000 and out["truncated"] is True
    assert out["rows"][0] == {"ID": 0, "V": "x"}
    assert conn.timeouts_seen[0] == 60000 and conn.timeouts_seen[-1] == 0
    assert conn.executed[0][0] == "SELECT ID, V FROM T"   # terminator stripped
    assert conn.last_env == "DEV" and conn.last_connection == "DODS"


def test_exec_sql_default_limit_and_not_truncated():
    conn = FakeConn(lambda sql, p: (["ID"], [(1,), (2,)]))
    out = adhoc.exec_adhoc_sql("DEV", "DODS", "CHARTER", "SELECT ID FROM T",
                               fetch_limit=None, _get_connection=make_getter(conn))
    assert out["row_count"] == 2 and out["truncated"] is False and out["row_limit"] == 1000


def test_exec_sql_db_error_is_reported():
    def boom(sql, p):
        raise RuntimeError("ORA-00942: table or view does not exist")
    out = adhoc.exec_adhoc_sql("DEV", "DODS", "CHARTER", "SELECT 1 FROM NOPE",
                               _get_connection=make_getter(FakeConn(boom)))
    assert out["ok"] is False and "ORA-00942" in out["error_message"]


def test_clamp_limit():
    assert adhoc.clamp_limit(None) == 1000
    assert adhoc.clamp_limit(0) == 1000
    assert adhoc.clamp_limit(-5) == 1
    assert adhoc.clamp_limit(10_000) == 5000


# ----------------------------------------------------------------- save path

def _save_handler(existing):
    """existing: dict with ID/SCENARIO_NAME/STATUS/CONNECTION_NAME or None."""
    def h(sql, p):
        s = " ".join(sql.split())
        if s.startswith("SELECT USER FROM DUAL"):
            return ["USER"], [("SVC",)]
        if "FROM ALL_TABLES" in s or "FROM ALL_SEQUENCES" in s:
            return ["C"], [(1,)]
        if "USER_TAB_COLUMNS" in s:
            return ["C"], [(1,)]
        if "WHERE SQL_HASH IS NULL" in s:
            return ["C"], [(0,)]
        if s.startswith("SELECT ID, SCENARIO_NAME, STATUS, CONNECTION_NAME"):
            if existing and ("SQL_HASH = :h" in s or "SCENARIO_NAME = :n" in s):
                return ["ID", "N", "S", "C"], [(existing["ID"], existing["SCENARIO_NAME"],
                                               existing["STATUS"], existing["CONNECTION_NAME"])]
            return ["ID"], []
        if "NEXTVAL" in s:
            return ["ID"], [(77,)]
        return None, []
    return h


SC = {"name": "t_pk_not_null", "type": "NOT_NULL", "columns": ["ID"],
      "sql": "SELECT COUNT(*) AS FAIL_COUNT FROM CHARTER.T WHERE ID IS NULL",
      "expected_result": "0 rows", "severity": "CRITICAL", "confidence": 0.9}


def test_save_updates_status_when_only_status_changed():
    conn = FakeConn(_save_handler({"ID": 5, "SCENARIO_NAME": "t_pk_not_null",
                                   "STATUS": "ACCEPTED", "CONNECTION_NAME": "DODS"}))
    out = svc._save_scenarios_impl(conn, "DEV", "DODS", "CHARTER", "T",
                                   [dict(SC, status="REJECTED")], "e@cox.com")
    assert out == {"saved": 1, "ids": [5], "statuses": ["updated"]}
    upd = [p for s, p in conn.executed if s.strip().startswith("UPDATE")]
    assert upd and upd[-1]["b_status"] == "REJECTED"
    assert upd[-1]["conn"] == "DODS"          # source connection kept


def test_save_unchanged_when_identical():
    conn = FakeConn(_save_handler({"ID": 5, "SCENARIO_NAME": "t_pk_not_null",
                                   "STATUS": "ACCEPTED", "CONNECTION_NAME": "DODS"}))
    out = svc._save_scenarios_impl(conn, "DEV", "DODS", "CHARTER", "T",
                                   [dict(SC, status="ACCEPTED")], "e@cox.com")
    assert out["statuses"] == ["unchanged"]


def test_save_insert_records_source_connection_and_user():
    conn = FakeConn(_save_handler(None))
    out = svc._save_scenarios_impl(conn, "DEV", "dods", "CHARTER", "T",
                                   [dict(SC, status="ACCEPTED")], "e@cox.com")
    assert out["statuses"] == ["created"] and out["ids"] == [77]
    ins = [p for s, p in conn.executed if s.strip().startswith("INSERT")]
    assert ins[0]["conn"] == "DODS" and ins[0]["who"] == "e@cox.com"


def test_save_scenarios_does_not_monkeypatch(monkeypatch):
    import oracledb
    real_connect = oracledb.connect
    real_get = svc._db_get_connection
    conn = FakeConn(_save_handler(None))
    seen = {}

    @contextmanager
    def fake_target(cfg=None):
        seen["connect_during_save"] = oracledb.connect
        seen["get_during_save"] = svc._db_get_connection
        yield conn

    monkeypatch.setattr(svc, "_eh_load_save_target", lambda: {"username": "u", "password": "p",
                                                             "host": "h", "port": 1, "service_name": "s"})
    monkeypatch.setattr(svc, "save_target_connection", fake_target)
    svc.save_scenarios("DEV", "DODS", "CHARTER", "T", [dict(SC)], "e@cox.com")
    assert seen["connect_during_save"] is real_connect
    assert seen["get_during_save"] is real_get
    assert not hasattr(svc, "get_connection") or svc.get_connection is not None


def test_date_filter_end_is_inclusive_of_whole_day():
    f = svc._build_date_filter("LOAD_DT", "2026-10-01", "2026-10-07")
    assert f["active"] and "< TO_DATE(:dfend, 'YYYY-MM-DD') + 1" in f["clause"]
    assert "<=" not in f["clause"]
    prompt = svc.build_prompt({"schema": "CHARTER", "table": "T", "columns": [],
                               "date_filter": {"column": "LOAD_DT", "start": "2026-10-01",
                                               "end": "2026-10-07"}})
    assert "< DATE '2026-10-07' + 1" in prompt and "<= DATE" not in prompt


def test_discover_rejects_bad_identifiers_and_auth_tables():
    with pytest.raises(ValueError):
        svc.discover_table("DEV", "DODS", "CHARTER", "T; DROP TABLE X")
    with pytest.raises(ValueError):
        svc.discover_table("DEV", "DODS", "CHARTER", "APP_USERS")
    with pytest.raises(ValueError):
        svc.discover_table("DEV", "DODS", "CHARTER", "T", date_filter_column="X) OR (1=1")


# ----------------------------------------------------------------- run bookkeeping

def test_batch_run_marks_failed_when_something_escapes(monkeypatch):
    finals = []
    monkeypatch.setattr(ex, "_finalize_run_header",
                        lambda run_id, totals, rt, status: finals.append((run_id, status, dict(totals))))
    monkeypatch.setattr(ex, "run_one_scenario",
                        lambda sc: {"scenario_id": sc["id"], "result": "PASSED", "fail_count": 0,
                                    "rows_returned": 0, "runtime_ms": 1, "error_message": None,
                                    "result_sample": None})

    def insert_result(run_id, sc, res):
        if sc["id"] == 2:
            raise RuntimeError("ORA-01653 unable to extend table")
    monkeypatch.setattr(ex, "_insert_result", insert_result)
    with pytest.raises(RuntimeError):
        ex._execute_run(42, [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}])
    assert finals and finals[-1][0] == 42 and finals[-1][1] == "FAILED"
    assert finals[-1][2]["passed"] == 1


def test_batch_run_completed(monkeypatch):
    finals = []
    monkeypatch.setattr(ex, "_finalize_run_header",
                        lambda run_id, totals, rt, status: finals.append(status))
    monkeypatch.setattr(ex, "_insert_result", lambda *a: None)
    monkeypatch.setattr(ex, "run_one_scenario",
                        lambda sc: {"scenario_id": sc["id"], "result": "FAILED", "fail_count": 3,
                                    "rows_returned": 1, "runtime_ms": 1, "error_message": None,
                                    "result_sample": None})
    out = ex._execute_run(7, [{"id": 1, "name": "a", "type": "PK", "severity": "CRITICAL"}])
    assert finals == ["COMPLETED"]
    assert out["totals"] == {"total": 1, "passed": 0, "failed": 1, "errored": 0, "unknown": 0}
    assert out["results"][0]["scenario_name"] == "a"


def test_run_one_scenario_guard_and_timeout(monkeypatch):
    conn = FakeConn(lambda sql, p: (["NULL_ROWS"], [(0,)]))
    monkeypatch.setattr(ex, "data_connection", make_getter(conn))
    bad = ex.run_one_scenario({"id": 1, "sql": "BEGIN EXECUTE IMMEDIATE 'DROP TABLE x'; END;"})
    assert bad["result"] == "ERROR" and conn.executed == []
    ok = ex.run_one_scenario({"id": 2, "sql": "SELECT COUNT(*) AS NULL_ROWS FROM T WHERE X IS NULL;",
                              "expected_result": "0 rows", "type": "NOT_NULL",
                              "env": "QA", "connection": "DODS"})
    assert ok["result"] == "PASSED"
    assert conn.timeouts_seen[0] == 60000 and conn.last_env == "QA"
