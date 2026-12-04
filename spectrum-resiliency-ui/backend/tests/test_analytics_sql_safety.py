"""Unit tests for app.services.sql_safety (no Oracle needed)."""
import pytest

from app.services.sql_safety import (
    SqlSafetyError,
    guard_select_only,
    is_sensitive_table,
    lex_sql,
    set_call_timeout,
    validate_identifier,
)


# ----------------------------------------------------------------- identifiers

@pytest.mark.parametrize("name,expected", [
    ("charter", "CHARTER"),
    ("ERR_ACCOUNT", "ERR_ACCOUNT"),
    ("LABOR_SNAPSHOT_INT", "LABOR_SNAPSHOT_INT"),
    ("A$B#C_1", "A$B#C_1"),
    ("  load_dt ", "LOAD_DT"),
    ("X" * 128, "X" * 128),
])
def test_validate_identifier_ok(name, expected):
    assert validate_identifier(name, "column") == expected


@pytest.mark.parametrize("name", [
    None, "", " ", "1ABC", "_ABC", "A B", "A;B", "A.B", 'A"B', "A-B",
    "(SELECT PASSWORD_HASH FROM CHARTER.APP_USERS WHERE ROWNUM=1)",
    "LOAD_DT) OR (1=1", "X" * 129, "COL--", "COL/**/",
])
def test_validate_identifier_rejects(name):
    with pytest.raises(ValueError):
        validate_identifier(name, "column")


# ----------------------------------------------------------------- sensitive

@pytest.mark.parametrize("schema,table", [
    ("CHARTER", "APP_USERS"), ("charter", "app_password_resets"),
    ("OTHER", "APP_AUDIT_LOG"), (None, "APP_USERS"), ("CHARTER", "APP_ANYTHING"),
])
def test_sensitive(schema, table):
    assert is_sensitive_table(schema, table)


@pytest.mark.parametrize("schema,table", [
    ("CHARTER", "LABOR_SNAPSHOT_INT"), ("CHARTER", "ERR_ACCOUNT"),
    ("DODS", "APPOINTMENT"), ("DODS", "APP_CONFIG"), (None, None),
])
def test_not_sensitive(schema, table):
    assert not is_sensitive_table(schema, table)


# ----------------------------------------------------------------- guard: allowed

@pytest.mark.parametrize("sql", [
    "SELECT 1 FROM DUAL",
    "select count(*) as fail_count from charter.labor_snapshot_int where emp_key is null",
    "SELECT * FROM T WHERE X = 'DROP'",
    "SELECT * FROM T WHERE X = 'DELETE FROM APP_USERS; COMMIT'",
    "SELECT q'[it's DROP TABLE]' AS v FROM DUAL",
    "SELECT nq'{BEGIN}' FROM DUAL",
    "WITH d AS (SELECT 1 a FROM DUAL) SELECT a FROM d",
    "  (SELECT 1 FROM DUAL)",
    "SELECT 1 FROM DUAL;",
    "SELECT 1 FROM DUAL\n/",
    "SELECT 1 FROM DUAL -- trailing comment ; DROP TABLE x",
    "SELECT /*+ PARALLEL(4) */ COUNT(*) FROM CHARTER.ERR_ACCOUNT",
    "SELECT CREATED_DTTM, UPDATED_DTTM FROM CHARTER.INFA_PROCESS_EXEC_AUDIT",
    'SELECT "DROP" FROM T',
    "SELECT a / b FROM T",
    "SELECT * FROM T WHERE NOTE = 'it''s ; fine'",
    "SELECT * FROM ALL_TAB_COLUMNS WHERE OWNER = 'CHARTER'",
    "SELECT * FROM T WHERE EMAIL = 'x@y.com'",
])
def test_guard_allows(sql):
    out = guard_select_only(sql)
    assert out
    assert not out.rstrip().endswith(";")


def test_guard_returns_cleaned_sql():
    assert guard_select_only("SELECT 1 /* hi */ FROM DUAL; ") == "SELECT 1   FROM DUAL"
    assert guard_select_only("SELECT 'a;b' FROM DUAL;") == "SELECT 'a;b' FROM DUAL"


# ----------------------------------------------------------------- guard: rejected

@pytest.mark.parametrize("sql", [
    "",
    "   ",
    "-- only a comment",
    "DROP TABLE x",
    "DROP/**/TABLE x",
    "INSERT/**/INTO t VALUES(1)",
    "/* c */ DELETE FROM t",
    "BEGIN EXECUTE IMMEDIATE 'DROP TABLE x'; END; --x",
    "DECLARE x NUMBER; BEGIN NULL; END;",
    "CALL my_proc()",
    "LOCK TABLE t IN EXCLUSIVE MODE",
    "RENAME a TO b",
    "FLASHBACK TABLE t TO BEFORE DROP",
    "PURGE RECYCLEBIN",
    "TRUNCATE TABLE t",
    "GRANT SELECT ON t TO PUBLIC",
    "SELECT 1 FROM DUAL; DROP TABLE x",
    "SELECT 1 FROM DUAL;;",
    "SELECT 1 FROM DUAL; SELECT 2 FROM DUAL",
    "WITH FUNCTION f RETURN NUMBER IS BEGIN RETURN 1; END; SELECT f FROM DUAL",
    "SELECT * FROM T FOR UPDATE",
    "SELECT * FROM T FOR UPDATE NOWAIT",
    "SELECT DBMS_RANDOM.VALUE FROM DUAL",
    "SELECT dbms_xmlgen.getxml('select 1 from dual') FROM DUAL",
    "SELECT UTL_HTTP.REQUEST('http://evil') FROM DUAL",
    "SELECT * FROM SYS.USER$",
    "SELECT * FROM SYS . DBA_USERS",
    "SELECT * FROM DBA_USERS",
    "SELECT * FROM V$SESSION",
    "SELECT * FROM ALL_USERS",
    "SELECT * FROM T@REMOTE_LINK",
    "SELECT * FROM CHARTER.APP_USERS",
    "SELECT * FROM app_users",
    'SELECT * FROM "CHARTER"."APP_USERS"',
    "SELECT * FROM CHARTER.APP_PASSWORD_RESETS",
    "SELECT * FROM CHARTER . APP_SOMETHING",
    "SELECT email FROM (SELECT * FROM APP_AUDIT_LOG)",
    "SELECT 'x' FROM DUAL WHERE 1 = (SELECT 1 FROM CHARTER.APP_USERS WHERE ROWNUM = 1)",
    "SELECT 'unterminated FROM DUAL",
    "SELECT /* unterminated FROM DUAL",
    'SELECT "unterminated FROM DUAL',
    "EXPLAIN PLAN FOR SELECT 1 FROM DUAL",
    "UPDATE t SET x = 1",
    "MERGE INTO t USING s ON (1=1) WHEN MATCHED THEN UPDATE SET x=1",
    "SELECT * FROM T WHERE x = 'a' UNION SELECT password_hash FROM app_users",
    "ALTER SESSION SET CURRENT_SCHEMA = CHARTER",
    "SELECT 1 FROM DUAL\n/\nDROP TABLE x",
])
def test_guard_rejects(sql):
    with pytest.raises(SqlSafetyError):
        guard_select_only(sql)


def test_guard_error_is_value_error():
    with pytest.raises(ValueError):
        guard_select_only("DROP TABLE x")


def test_lex_masks_literals_and_comments():
    cleaned, masked, quoted = lex_sql("SELECT 'DROP' x, \"Q\" -- c\nFROM t /* d */")
    assert "DROP" in cleaned and "DROP" not in masked
    assert "--" not in cleaned and "/*" not in cleaned
    assert quoted == ["Q"]


class _Conn:
    pass


class _NoAttr:
    __slots__ = ()


def test_set_call_timeout():
    c = _Conn()
    assert set_call_timeout(c, 60000) is True
    assert c.call_timeout == 60000
    assert set_call_timeout(_NoAttr(), 5) is False
