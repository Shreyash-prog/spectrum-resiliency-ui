"""REAL mode: the catalog is built from INFA_PROCESS_METADATA_CFG and the ETL_AUDIT.* evidence queries are rewritten to
inline views over INFA_PROCESS_EXEC_AUDIT and the ERR_ tables - no DDL. A DuckDB stand-in for the EH tables proves the
generated SQL is valid and returns the shape the engine expects."""
import datetime as dt
import json
import os

import duckdb
import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"

from app.resiliency import eh_real, warehouse as wh  # noqa: E402

CFG = {"load": {"type": "incremental", "granularity": "daily", "timezone": "America/New_York"}, "source": {"schema": "STG", "table": "ACCOUNT_SRC"},
       "target": {"schema": "CHARTER", "table": "ACCOUNT", "partition_key": "LOAD_DT"}, "error": {"schema": "CHARTER", "table": "ERR_ACCOUNT"}}
S3 = {"load": {"type": "full"}, "source": {"schema": "CHARTER", "table": "ACCOUNT"}, "s3": {"target": "s3://ct-out/account/", "done_file": True}}
# the S3 export framework's own layout (mode TABLE_TO_S3, destinations with s3_path), job name carrying _S3_UPLOAD
FW_S3 = {"mode": "TABLE_TO_S3", "table_to_s3_config": {"source": {"table": "CHARTER.CONTACT"}, "load": {"type": "A", "granularity": "daily"},
         "file": {"split": {"enabled": True}}, "done_file": {"enabled": True},
         "target": {"destinations": [{"name": "cx-prod", "s3_path": "s3://cci-edie-prod/data/bi/contact/incremental", "key_template": "snapshot_dt={yyyymmdd}/{filename}"}]}}}
MONTHLY = {"load": {"type": "full", "granularity": "monthly"}, "target": {"schema": "CHARTER", "table": "REV_MONTHLY", "partition_key": "PERIOD_DT"}, "error": {"schema": "CHARTER", "table": "ERR_REV_MONTHLY"}}


class Duck:
    label = "duck"

    def __init__(self):
        c = self.con = duckdb.connect()
        c.execute("CREATE SCHEMA CHARTER")
        c.execute("CREATE TABLE CHARTER.INFA_PROCESS_METADATA_CFG(WORKFLOW_NM VARCHAR, MAPPING_NM VARCHAR, JOB_NM VARCHAR, SUBJECT_AREA VARCHAR, IS_ACTIVE VARCHAR, START_TIME VARCHAR, END_TIME VARCHAR, RUN_ID VARCHAR, CONFIG_JSON VARCHAR, CREATE_DTTM TIMESTAMP, LAST_UPD_DTTM TIMESTAMP)")
        rows = [("WF_ACC", "M_ACCOUNT_EH", "JOB_ACCOUNT", "Customer", "Y", "02:00", "05:00", json.dumps(CFG)),
                ("WF_ACC", "M_ACCOUNT_S3", "JOB_ACCOUNT", "Customer", "Y", "06:00", "07:00", json.dumps(S3)),
                ("WF_FIN", "M_REV_MONTHLY_EH", "JOB_REV_MONTHLY", "Finance", "Y", "20:00", "03:00", json.dumps(MONTHLY)),
                ("WF_CT", "m_contact_s3_upload", "JOB_CONTACT_S3_UPLOAD", "Customer", "Y", "06:00", "08:00", json.dumps(FW_S3)),
                ("WF_OLD", "M_OLD_EH", "JOB_OLD", "Legacy", "N", None, None, "{}")]
        for r in rows:
            c.execute("INSERT INTO CHARTER.INFA_PROCESS_METADATA_CFG VALUES (?,?,?,?,?,?,?,NULL,?,now(),now())", list(r))
        c.execute("CREATE TABLE CHARTER.INFA_PROCESS_EXEC_AUDIT(WORKFLOW_NM VARCHAR, MAPPING_NM VARCHAR, JOB_NM VARCHAR, RUN_ID VARCHAR, START_DTTM TIMESTAMP, END_DTTM TIMESTAMP, STATUS VARCHAR, STAGE VARCHAR, TARGETNAME VARCHAR, REJECT_COUNT INTEGER, TARGET_COUNT INTEGER, ERROR_MSG VARCHAR, CREATED_DTTM TIMESTAMP, UPDATED_DTTM TIMESTAMP)")
        c.execute("INSERT INTO CHARTER.INFA_PROCESS_EXEC_AUDIT VALUES ('WF_ACC','M_ACCOUNT_EH','JOB_ACCOUNT','R1',now()-interval 3 hour,now()-interval 2 hour,'SUCCESS','LOAD','CHARTER.ACCOUNT',5,1000,NULL,now(),now())")
        c.execute("INSERT INTO CHARTER.INFA_PROCESS_EXEC_AUDIT VALUES ('WF_ACC','M_ACCOUNT_EH','JOB_ACCOUNT','R1',now()-interval 3 hour,NULL,'RUNNING','ANALYZE','CHARTER.ACCOUNT',0,0,NULL,now(),now()-interval 1 hour)")
        c.execute("INSERT INTO CHARTER.INFA_PROCESS_EXEC_AUDIT VALUES ('WF_ACC','M_ACCOUNT_EH','JOB_ACCOUNT','R0',now()-interval 27 hour,now()-interval 26 hour,'FAILED','LOAD','CHARTER.ACCOUNT',0,0,'ORA-01555 snapshot too old',now(),now())")
        c.execute("INSERT INTO CHARTER.INFA_PROCESS_EXEC_AUDIT VALUES ('WF_ACC','M_ACCOUNT_S3','JOB_ACCOUNT','R2',now()-interval 1 hour,now(),'SUCCESS','Data Upload Completed','ct-out:account_20261106_1.csv.gz',0,1000,NULL,now(),now())")
        c.execute("INSERT INTO CHARTER.INFA_PROCESS_EXEC_AUDIT VALUES ('WF_CT','m_contact_s3_upload','JOB_CONTACT_S3_UPLOAD','R3',now()-interval 1 hour,now(),'SUCCESS','Data Upload Completed','cx-prod:contact_20261106_1.csv.gz',0,500,NULL,now(),now())")
        c.execute("INSERT INTO CHARTER.INFA_PROCESS_EXEC_AUDIT VALUES ('WF_CT','m_contact_s3_upload','JOB_CONTACT_S3_UPLOAD','R3',now()-interval 1 hour,now(),'SUCCESS','Data Encrypt Completed','contact_20261106_1.csv.gz.gpg',0,500,NULL,now(),now())")
        c.execute("INSERT INTO CHARTER.INFA_PROCESS_EXEC_AUDIT VALUES ('WF_CT','m_contact_s3_upload','JOB_CONTACT_S3_UPLOAD','R3',now()-interval 1 hour,now(),'SUCCESS','Data Split Completed','contact_20261106_1.csv',0,500,NULL,now(),now())")
        c.execute("INSERT INTO CHARTER.INFA_PROCESS_EXEC_AUDIT VALUES ('WF_CT','m_contact_s3_upload','JOB_CONTACT_S3_UPLOAD','R3',now()-interval 1 hour,now(),'SUCCESS','Data Upload Completed','cx-prod:contact_20261106.csv.done',0,500,NULL,now(),now())")
        c.execute("CREATE TABLE CHARTER.ERR_ACCOUNT(ACCOUNT_ID VARCHAR, ERROR_CODE VARCHAR, ERROR_DESC VARCHAR, LOAD_DT DATE)")
        c.execute("INSERT INTO CHARTER.ERR_ACCOUNT VALUES ('A1','E01','bad zip', current_date), ('A2','E01','bad zip', current_date), ('A3','E07','null email', current_date)")
        # the monthly job's error table has no date column: it is skipped, not fatal
        c.execute("CREATE TABLE CHARTER.ERR_REV_MONTHLY(REV_ID VARCHAR, REASON VARCHAR)")

    def query(self, sql, params=None, timeout_sec=30):
        cur = self.con.execute(wh.to_duckdb(sql), params or [])
        return [c[0].upper() for c in cur.description], [list(r) for r in cur.fetchall()]


@pytest.fixture()
def duck(monkeypatch):
    d = Duck()
    monkeypatch.setattr(wh, "executor_for", lambda env, connection=None: d)
    monkeypatch.setattr(eh_real, "audit_schema", lambda env=None, connection=None: "CHARTER")
    eh_real.reset_cache()
    return d


def test_catalog_from_metadata_cfg(duck):
    ps = eh_real.products("DEV")
    ids = [p["id"] for p in ps]
    assert ids == ["JOB_ACCOUNT", "JOB_REV_MONTHLY", "JOB_ACCOUNT-S3", "JOB_CONTACT_S3_UPLOAD"], ids          # inactive JOB_OLD is not a product
    acc = ps[0]
    assert acc["target"] == "CHARTER.ACCOUNT" and acc["date_column"] == "LOAD_DT" and acc["error_table"] == "CHARTER.ERR_ACCOUNT" and acc["source"] == "STG.ACCOUNT_SRC"
    assert acc["schedule"] == {"calendar": "daily", "tz": "America/New_York", "window_open": "02:00", "deadline": "05:00", "grace_min": 30}
    assert acc["domain"] == "CHARTER" and acc["owner"] == "Customer" and acc["tier"] is None and acc["kind"] == "table"   # domain = schema, owner = subject area, no tiers
    assert acc["name"] == "Account" and acc["eh_config"]["mapping"] == "M_ACCOUNT_EH" and acc["real"] is True
    fw = ps[3]                                                                           # the S3 framework's own config layout
    assert fw["kind"] == "export" and fw["export"]["bucket"] == "cci-edie-prod" and fw["export"]["prefix"] == "data/bi/contact/incremental/" and fw["export"]["expected_parts"] == 0
    assert fw["target"] == "s3://cci-edie-prod/data/bi/contact/incremental/" and fw["domain"] == "CHARTER" and fw["export"]["done_file"] is True
    fin = ps[1]
    assert fin["schedule"]["calendar"] == "month_end" and fin["load_type"] == "TRUNCATE_RELOAD" and fin["schedule"]["deadline"] == "23:59"   # overnight window -> end of day
    s3 = ps[2]
    assert s3["kind"] == "export" and s3["export"]["bucket"] == "ct-out" and s3["export"]["done_file"] is True and s3["upstream"] == ["JOB_ACCOUNT"] and s3["target"] == "s3://ct-out/account/"
    cat = eh_real.catalog("DEV")
    assert cat["real"] and not cat["demo_catalog"] and cat["source"] == "CHARTER.INFA_PROCESS_METADATA_CFG" and len(cat["products"]) == 4 and "ZERO_VOLUME" in cat["runbooks"]


def test_error_tables_discovered_with_columns(duck):
    et = eh_real.error_tables("DEV")
    assert et == [{"product_id": "JOB_ACCOUNT", "target": "CHARTER.ACCOUNT", "schema": "CHARTER", "table": "ERR_ACCOUNT", "date": "LOAD_DT", "code": "ERROR_CODE", "msg": "ERROR_DESC", "source": None, "key": "ACCOUNT_ID"}]


def test_inline_views_run_and_match_the_engine_shape(duck):
    since = dt.date.today() - dt.timedelta(days=3)
    cols, rows = duck.query(eh_real.rewrite("SELECT * FROM ETL_AUDIT.LOAD_RUN_AUDIT WHERE PRODUCT_ID = ? AND BUSINESS_DT >= ? ORDER BY START_DTTM_UTC DESC FETCH FIRST 10 ROWS ONLY", "DEV"), ["JOB_ACCOUNT", since])
    assert cols == ["RUN_ID", "PRODUCT_ID", "WORKFLOW_NM", "JOB_NM", "TARGET_TABLE", "BUSINESS_DT", "START_DTTM_UTC", "END_DTTM_UTC", "RUN_STATUS", "SRC_ROW_CNT", "TGT_ROW_CNT", "REJECT_ROW_CNT", "LOAD_TYPE", "ERROR_MSG", "IS_RERUN"]
    assert [r[0] for r in rows] == ["R1", "R0"]                       # one row per run (ANALYZE stage dropped), S3 mapping excluded
    r1 = dict(zip(cols, rows[0]))
    assert r1["RUN_STATUS"] == "SUCCEEDED" and r1["TGT_ROW_CNT"] == 1000 and r1["REJECT_ROW_CNT"] == 5 and r1["SRC_ROW_CNT"] == 1005
    assert dict(zip(cols, rows[1]))["RUN_STATUS"] == "FAILED" and "ORA-01555" in rows[1][13]
    cols, rows = duck.query(eh_real.rewrite("SELECT COUNT(*) AS N FROM ETL_AUDIT.S3_DELIVERY a WHERE a.PRODUCT_ID = ?", "DEV"), ["JOB_ACCOUNT-S3"])
    assert rows == [[1]]
    cols, rows = duck.query(eh_real.rewrite("SELECT BUCKET, OBJECT_KEY, PART_NO, IS_DONE_FILE, ROW_CNT_EXCL_HEADER FROM ETL_AUDIT.S3_DELIVERY WHERE PRODUCT_ID = ? ORDER BY BUCKET, OBJECT_KEY", "DEV"), ["JOB_CONTACT_S3_UPLOAD"])
    # every audit row of the export is read (not just the latest per run); local stages (encrypt) are not deliveries; the split row is the part that was produced
    assert rows == [["cx-prod", "contact_20261106.csv.done", 0, "Y", 500], ["cx-prod", "contact_20261106_1.csv.gz", None, "N", 500], ["~split", "contact_20261106_1.csv", None, "N", 500]]
    cols, rows = duck.query(eh_real.rewrite("SELECT COUNT(*) AS N FROM ETL_AUDIT.LOAD_RUN_AUDIT WHERE PRODUCT_ID = ?", "DEV"), ["JOB_CONTACT_S3_UPLOAD"])
    assert rows == [[0]]
    cols, rows = duck.query(eh_real.rewrite("SELECT ERROR_CD, SUM(ERR_CNT) AS N FROM ETL_AUDIT.DQ_ERROR_DAILY WHERE PRODUCT_ID = ? GROUP BY ERROR_CD ORDER BY N DESC", "DEV"), ["JOB_ACCOUNT"])
    assert rows == [["E01", 2], ["E07", 1]]
    cols, rows = duck.query(eh_real.rewrite("SELECT ROW_KEY, ERR_MSG FROM ETL_AUDIT.DQ_REJECT_SAMPLE WHERE PRODUCT_ID = ? AND ERROR_CD = ?", "DEV"), ["JOB_ACCOUNT", "E07"])
    assert rows == [["A3", "null email"]]
    cols, rows = duck.query(eh_real.rewrite("SELECT * FROM ETL_AUDIT.FEED_ARRIVAL WHERE FEED_ID = ? ORDER BY ARRIVED_DTTM_UTC DESC FETCH FIRST 6 ROWS ONLY", "DEV"), ["feed-x"])
    assert rows == [] and "FEED_ID" in cols
    assert eh_real.rewrite("SELECT 1 FROM CHARTER.ACCOUNT", "DEV") == "SELECT 1 FROM CHARTER.ACCOUNT"     # only the evidence views are touched


def test_mode_switch(monkeypatch):
    monkeypatch.setenv("SO_DEMO", "1")
    assert eh_real.enabled() is False                                  # never in DEMO
    monkeypatch.setattr(wh, "is_demo", lambda: False)
    monkeypatch.setenv("SO_REAL_MODE", "0")
    assert eh_real.enabled() is False
    monkeypatch.setenv("SO_REAL_MODE", "1")
    assert eh_real.enabled() is True
    monkeypatch.delenv("SO_REAL_MODE")
    assert eh_real.enabled() is bool(wh.yaml_catalog().get("demo_catalog"))   # auto: on while the catalog file is the shipped sample


def test_engine_treats_oracle_date_columns_as_dates(monkeypatch):
    """Oracle gives a DATE as datetime (midnight); the engine must still compare it with today's date."""
    from app.resiliency import engine
    today = dt.date.today()

    class Ora:
        label = "Oracle (live)"

        def query(self, sql, params=None, timeout_sec=30):
            cols = ["RUN_ID", "PRODUCT_ID", "BUSINESS_DT", "START_DTTM_UTC", "END_DTTM_UTC", "RUN_STATUS", "TGT_ROW_CNT", "REJECT_ROW_CNT", "SRC_ROW_CNT", "ERROR_MSG", "IS_RERUN", "LOAD_TYPE"]
            return cols, [["R1", "JOB_ACCOUNT", dt.datetime(today.year, today.month, today.day), dt.datetime.now(dt.timezone.utc), dt.datetime.now(dt.timezone.utc), "SUCCEEDED", 1000, 5, 1005, None, "N", None]]

    monkeypatch.setattr(wh, "executor_for", lambda env, connection=None: Ora())
    rows = engine.runs_for("JOB_ACCOUNT", 7)
    assert rows[0]["BUSINESS_DT"] == today and isinstance(rows[0]["BUSINESS_DT"], dt.date) and not isinstance(rows[0]["BUSINESS_DT"], dt.datetime)
    assert [r for r in rows if r["BUSINESS_DT"] == today]            # the comparison that failed on the real warehouse


def test_bulk_evaluation_is_parallel_cached_and_env_scoped(monkeypatch):
    """The whole-catalog pages fetch runs / DQ / deliveries once each (in parallel), reuse them within the TTL, and a second page
    during the TTL costs no query."""
    import time as _t
    from app.resiliency import engine
    calls = []

    def fake_q(sql, params):
        calls.append(sql.split("FROM ")[1].split()[0])
        _t.sleep(0.15)
        return []
    monkeypatch.setattr(engine, "_q", fake_q)
    monkeypatch.setattr(wh, "is_demo", lambda: False)
    engine.reset_cache()
    t0 = _t.time()
    engine.bulk_begin()
    try:
        engine._bulk_runs(); engine._bulk_dq(); engine._bulk_s3()
    finally:
        engine.bulk_end()
    first = _t.time() - t0
    assert sorted(calls) == ["ETL_AUDIT.DQ_ERROR_DAILY", "ETL_AUDIT.LOAD_RUN_AUDIT", "ETL_AUDIT.S3_DELIVERY"] and first < 0.40      # three fetches in parallel, not 0.45 s in series
    n = len(calls)
    engine.bulk_begin()
    try:
        engine._bulk_runs(); engine._bulk_dq(); engine._bulk_s3()
    finally:
        engine.bulk_end()
    assert len(calls) == n                                                                                                     # within the TTL: no query at all
    engine.reset_cache()


def test_page_cache_serves_stale_and_refreshes_once(monkeypatch, tmp_path):
    import threading
    import time as _t
    from app.resiliency import router
    monkeypatch.setenv("SO_STATUS_CACHE_SEC", "0.2")
    monkeypatch.setenv("COX_EH_STATE_DIR", str(tmp_path))      # the saved last copy goes to a throwaway folder, so one run never leaks into the next
    monkeypatch.setattr(wh, "is_demo", lambda: False)
    router._PAGE_CACHE.clear()
    n = {"c": 0}
    gate = threading.Event()

    def build():
        n["c"] += 1
        if n["c"] > 1:
            gate.wait(2)
        return {"v": n["c"]}
    assert router._page_cached(("t", "DEV"), build) == {"v": 1}
    assert router._page_cached(("t", "DEV"), build) == {"v": 1}                  # fresh: no rebuild
    _t.sleep(0.3)
    assert router._page_cached(("t", "DEV"), build) == {"v": 1}                  # stale: served at once, one refresh starts
    assert router._page_cached(("t", "DEV"), build) == {"v": 1} and n["c"] == 2  # a second request does not start another refresh
    gate.set(); _t.sleep(0.4)
    assert router._page_cached(("t", "DEV"), build)["v"] == 2                    # the refreshed copy
    router._PAGE_CACHE.clear()
