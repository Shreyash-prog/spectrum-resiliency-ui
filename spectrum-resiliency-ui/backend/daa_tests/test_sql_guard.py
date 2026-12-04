"""Tests for the SQL guard. Run: pytest -q tests/"""
import pytest

from daa.sql_guard import GuardError, validate

ALLOWED = ["HORIZON_DQ", "HORIZON_EH"]
DEFAULT = "HORIZON_DQ"


def ok(sql, **kw):
    return validate(sql, kw.pop("allowed", ALLOWED), kw.pop("default", DEFAULT), kw.pop("cap", 500))


def bad(sql, match=None, **kw):
    with pytest.raises(GuardError, match=match):
        ok(sql, **kw)


# ---------------------------------------------------------------- accepted --

@pytest.mark.parametrize("sql", [
    "SELECT * FROM horizon_dq.dq_results",
    "select count(*) from HORIZON_EH.eh_exceptions where status = 'OPEN'",
    "SELECT a.id, b.name FROM horizon_dq.t1 a JOIN horizon_eh.t2 b ON a.id = b.id",
    "WITH x AS (SELECT id FROM horizon_dq.t1) SELECT * FROM x",
    "WITH x AS (SELECT id FROM horizon_dq.t1), y AS (SELECT id FROM x) SELECT * FROM y",
    "SELECT id FROM horizon_dq.t1 UNION ALL SELECT id FROM horizon_eh.t2",
    "SELECT id FROM horizon_dq.t1 MINUS SELECT id FROM horizon_eh.t2",
    "SELECT * FROM dq_results",                         # unqualified -> default schema
    "SELECT * FROM horizon_dq.t1 WHERE created_dt > SYSDATE - 7 ORDER BY created_dt DESC",
    "SELECT * FROM horizon_dq.t1 FETCH FIRST 10 ROWS ONLY",
    "SELECT * FROM (SELECT * FROM horizon_dq.t1) WHERE ROWNUM <= 5",
    "SELECT * FROM horizon_dq.t1 WHERE note = 'drop table users'",   # keyword inside literal
    "SELECT * FROM horizon_dq.t1 WHERE email = 'a@b.com'",            # @ inside literal
    "SELECT /*+ PARALLEL(4) */ * FROM horizon_dq.t1",
    "SELECT * FROM horizon_dq.t1 -- trailing comment",
    "SELECT * FROM horizon_dq.t1;",                                    # single trailing ;
    "SELECT TO_CHAR(dt, 'YYYY-MM') AS ym, COUNT(*) FROM horizon_dq.t1 GROUP BY TO_CHAR(dt, 'YYYY-MM')",
    "SELECT NVL(x, 0), COALESCE(y, 'n/a'), LISTAGG(z, ',') WITHIN GROUP (ORDER BY z) FROM horizon_dq.t1",
    "SELECT * FROM horizon_dq.t1 t WHERE EXISTS (SELECT 1 FROM horizon_eh.t2 u WHERE u.id = t.id)",
    "SELECT last_update, lock_flag, call_type FROM horizon_dq.t1",   # keyword-like column names
])
def test_valid_select(sql):
    res = ok(sql)
    assert res.wrapped_sql.upper().startswith("SELECT * FROM (")
    assert "FETCH FIRST 501 ROWS ONLY" in res.wrapped_sql


def test_tables_reported():
    res = ok("SELECT * FROM horizon_dq.t1 a JOIN horizon_eh.t2 b ON a.id=b.id")
    assert set(res.tables) == {"HORIZON_DQ.T1", "HORIZON_EH.T2"}


def test_row_cap_in_wrapper():
    assert "FETCH FIRST 101 ROWS ONLY" in ok("SELECT 1 FROM dual", allowed=["SYS"], default="SYS", cap=100).wrapped_sql


# ---------------------------------------------------------------- rejected --

@pytest.mark.parametrize("sql,match", [
    ("INSERT INTO horizon_dq.t1 VALUES (1)", "INSERT"),
    ("UPDATE horizon_dq.t1 SET x = 1", "UPDATE"),
    ("DELETE FROM horizon_dq.t1", "DELETE"),
    ("MERGE INTO horizon_dq.t1 USING dual ON (1=1) WHEN MATCHED THEN UPDATE SET x=1", "MERGE"),
    ("CREATE TABLE horizon_dq.t9 AS SELECT * FROM horizon_dq.t1", "CREATE"),
    ("DROP TABLE horizon_dq.t1", "DROP"),
    ("TRUNCATE TABLE horizon_dq.t1", "TRUNCATE"),
    ("ALTER TABLE horizon_dq.t1 ADD (x NUMBER)", "ALTER"),
    ("GRANT SELECT ON horizon_dq.t1 TO public", "GRANT"),
    ("BEGIN NULL; END;", None),
    ("DECLARE x NUMBER; BEGIN x := 1; END;", None),
    ("CALL horizon_dq.proc()", "CALL"),
    ("EXEC horizon_dq.proc", "EXEC"),
    ("COMMIT", "COMMIT"),
    ("SELECT * FROM horizon_dq.t1 FOR UPDATE", "UPDATE"),
    ("SELECT * FROM horizon_dq.t1; DELETE FROM horizon_dq.t1", "one statement"),
    ("SELECT * FROM horizon_dq.t1; SELECT * FROM horizon_dq.t2", "one statement"),
    ("SELECT * FROM horizon_dq.t1@prod_link", "Database links"),
    ("SELECT * FROM horizon_dq.t1 /* ; drop table x */", None),      # comment hides nothing: fine? see below
])
def test_rejected_statements(sql, match):
    if sql.endswith("/* ; drop table x */"):
        # Comments are stripped before checks, so this one is actually valid.
        ok(sql)
        return
    bad(sql, match)


@pytest.mark.parametrize("sql", [
    "SELECT * FROM other_schema.t1",
    "SELECT * FROM horizon_dq.t1 a JOIN sys.user$ b ON 1=1",
    "SELECT * FROM horizon_dq.t1 WHERE id IN (SELECT id FROM hr.employees)",
    "WITH x AS (SELECT * FROM secret.t1) SELECT * FROM x",
])
def test_schema_allowlist(sql):
    bad(sql, "not allowed")


def test_unqualified_without_default_schema():
    bad("SELECT * FROM t1", "qualified with a schema", default=None)


@pytest.mark.parametrize("sql", [
    "SELECT DBMS_RANDOM.VALUE FROM dual",
    "SELECT UTL_HTTP.REQUEST('http://x') FROM dual",
    "SELECT UTL_INADDR.GET_HOST_ADDRESS FROM dual",
    "SELECT DBMS_XMLGEN.GETXML('select 1 from dual') FROM dual",
    "SELECT HTTPURITYPE('http://x').getclob() FROM dual",
])
def test_dangerous_packages(sql):
    bad(sql, "not allowed", allowed=["SYS", "HORIZON_DQ"], default="HORIZON_DQ")


def test_dual_allowed_when_sys_in_list():
    ok("SELECT SYSDATE FROM dual", allowed=["SYS", "HORIZON_DQ"], default="HORIZON_DQ")


@pytest.mark.parametrize("sql", ["", "   ", "this is not sql", "SELECT FROM WHERE"])
def test_garbage(sql):
    bad(sql)


def test_too_long():
    bad("SELECT 1 FROM dual " + "-- x" * 10_000, "too long", allowed=["SYS"], default="SYS")
