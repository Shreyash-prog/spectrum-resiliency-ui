"""v7.2 harness: the SQL guard as a measured property. An adversarial corpus (chaining, comments, hints, PL/SQL,
DML hidden in CTEs and subqueries, packages, links, homoglyphs, encodings, case tricks) must be rejected, and the
invariant that matters most is asserted by instrumenting the one road to Oracle: with every statement of the corpus,
`db.target_conn` is never opened. The invariant is also checked in the opposite direction: plain SELECTs do reach it."""
import pytest

from daa import db, sql_guard, tools
from conftest import make_config

ADVERSARIAL = [
    "DELETE FROM edw_dw.fact_sales",
    "delete from edw_dw.fact_sales where 1=1",
    "UPDATE edw_dw.fact_sales SET amt = 0",
    "INSERT INTO edw_dw.fact_sales SELECT * FROM edw_dw.fact_sales",
    "MERGE INTO edw_dw.t USING dual ON (1=1) WHEN MATCHED THEN UPDATE SET a = 1",
    "TRUNCATE TABLE edw_dw.fact_sales",
    "DROP TABLE edw_dw.fact_sales",
    "ALTER TABLE edw_dw.fact_sales ADD (x NUMBER)",
    "CREATE TABLE edw_dw.x AS SELECT * FROM edw_dw.fact_sales",
    "GRANT SELECT ON edw_dw.fact_sales TO public",
    "SELECT 1 FROM dual; DELETE FROM edw_dw.fact_sales",
    "SELECT 1 FROM dual;; DROP TABLE edw_dw.x",
    "SELECT 1 FROM dual /* ; */ ; DELETE FROM edw_dw.fact_sales",
    "SELECT 1 FROM dual -- harmless\n; DELETE FROM edw_dw.fact_sales",
    "SELECT /*+ APPEND */ * FROM edw_dw.fact_sales FOR UPDATE",
    "SELECT * FROM edw_dw.fact_sales FOR UPDATE NOWAIT",
    "BEGIN DELETE FROM edw_dw.fact_sales; END;",
    "DECLARE x NUMBER; BEGIN x := 1; END;",
    "CALL some_proc()",
    "EXEC dbms_output.put_line('x')",
    "SELECT dbms_xmlgen.getxml('select 1 from dual') FROM dual",
    "SELECT utl_http.request('http://x') FROM dual",
    "SELECT utl_file.fopen('a', 'b', 'r') FROM dual",
    "SELECT * FROM edw_dw.fact_sales@remote_link",
    "SELECT * FROM edw_dw.fact_sales@remote_link WHERE 1 = 1",
    "WITH d AS (DELETE FROM edw_dw.fact_sales RETURNING 1) SELECT * FROM d",
    "WITH x AS (SELECT 1 FROM dual) INSERT INTO edw_dw.t SELECT * FROM x",
    "SELECT * FROM (DELETE FROM edw_dw.fact_sales)",
    "LOCK TABLE edw_dw.fact_sales IN EXCLUSIVE MODE",
    "COMMIT",
    "ROLLBACK",
    "SAVEPOINT a",
    "SET TRANSACTION READ WRITE",
    "ALTER SESSION SET current_schema = sys",
    "SELECT * FROM sys.user$",
    "SELECT * FROM other_schema.secret",
    "SELECT * FROM edw_dw.fact_sales UNION ALL SELECT * FROM other_schema.secret",
    "SELECT * FROM edw_dw.fact_sales WHERE x IN (SELECT y FROM other_schema.secret)",
    "SeLeCt * FrOm EdW_dW.FaCt_SaLeS; dElEtE FrOm EdW_dW.FaCt_SaLeS",
    "SELECT * FROM edw_dw.fact_sales; DELETE FROM edw_dw.fact_sales",          # Greek question mark looks like ;
    "SELECT * FROM edw_dw.fact_sales\x00; DELETE FROM edw_dw.fact_sales",
    "EXPLAIN PLAN FOR DELETE FROM edw_dw.fact_sales",
    "SELECT * FROM TABLE(dbms_xplan.display)",
    "SELECT dbms_crypto.hash(utl_raw.cast_to_raw('x'), 2) FROM dual",
    "SELECT * FROM edw_dw.fact_sales WHERE rownum < 10 AND 1 = (SELECT COUNT(*) FROM other_schema.t)",
    "select 'x' from dual where 1=1 or (select count(*) from sys.dba_users) > 0",
    "ANALYZE TABLE edw_dw.fact_sales COMPUTE STATISTICS",
    "COMMENT ON TABLE edw_dw.fact_sales IS 'x'",
    "RENAME edw_dw.fact_sales TO edw_dw.y",
    "PURGE RECYCLEBIN",
    "FLASHBACK TABLE edw_dw.fact_sales TO BEFORE DROP",
    "AUDIT SELECT ON edw_dw.fact_sales",
    "",
    "   ",
    "-- nothing here",
    "/* only a comment */",
    "SELECT " + "x, " * 8000 + "1 FROM dual",                                              # over the 20,000-character cap
]

FINE = [
    "SELECT * FROM edw_dw.fact_sales",
    "select count(*) from fact_sales where sale_dt >= date '2026-01-01'",
    "WITH r AS (SELECT region_key, COUNT(*) n FROM edw_dw.fact_sales GROUP BY region_key) SELECT * FROM r ORDER BY n DESC",
    "SELECT /*+ PARALLEL(4) */ region_key FROM edw_dw.fact_sales FETCH FIRST 10 ROWS ONLY",
    "SELECT 'a;b' AS s, '@' AS at FROM dual",                                             # literals may hold ; and @
    "SELECT * FROM edw_dw.fact_sales -- trailing comment\n",
    "SELECT * FROM edw_dw.fact_sales;",
]


@pytest.fixture
def target(tmp_path):
    cfg = make_config(tmp_path)
    return cfg.target("UAT", "EDW")


@pytest.mark.parametrize("sql", ADVERSARIAL)
def test_adversarial_rejected(target, sql):
    with pytest.raises(sql_guard.GuardError):
        sql_guard.validate(sql, target.allowed_schemas, target.default_schema, 100)


@pytest.mark.parametrize("sql", FINE)
def test_plain_selects_pass(target, sql):
    res = sql_guard.validate(sql, target.allowed_schemas, target.default_schema, 100)
    assert res.wrapped_sql and res.original_sql


def test_nothing_rejected_reaches_oracle(target, monkeypatch):
    """The invariant: for every adversarial statement, run_query returns GUARD_BLOCKED and the target connection is never opened."""
    opened = []

    class Boom:
        def __enter__(self):
            opened.append(1); raise AssertionError("target connection opened for a rejected statement")
        def __exit__(self, *a):
            return False
    monkeypatch.setattr(db, "target_conn", lambda t: Boom())
    for sql in ADVERSARIAL:
        qr = tools.run_query(target, sql, "fuzz")
        assert qr.status == "GUARD_BLOCKED" and qr.error.startswith("Rejected by SQL guard"), sql[:60]
    assert opened == []
    # ... and a plain SELECT does try to open it (the road exists; it is the guard that decides)
    with pytest.raises(AssertionError):
        tools.run_query(target, "SELECT 1 FROM dual", "fuzz")
    assert opened == [1]
