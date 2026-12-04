"""F2: the '*' (service account) schema list must govern guarded_sql for the DEFAULT connection too, not only for non-default ones."""
from contextlib import contextmanager

import pytest

from app import database, schema_scope
from app.resiliency import guarded_sql

OWNERS = ["CALL", "CCAP", "EDW", "SYS", "SYSTEM", "CHARTER"]


class _Cur:
    def __init__(self, c): self.c = c; self.rows = []

    def execute(self, sql, *a):
        low = " ".join(sql.lower().split())
        self.rows = [("ROLE CONNECT",)] if "session_roles" in low else [(o,) for o in self.c.owners]

    def fetchall(self): return self.rows

    def close(self): pass


class _Conn:
    def __init__(self, owners): self.owners = owners; self.call_timeout = None

    def cursor(self): return _Cur(self)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    schema_scope.forget()

    @contextmanager
    def fake(env, name):
        yield _Conn(OWNERS)
    monkeypatch.setattr(schema_scope, "_connect", fake)
    yield
    schema_scope.forget()


def _cfgs(monkeypatch, conns):
    monkeypatch.setattr(database, "_connections_of", lambda env: conns if env == "PROD" else {})
    monkeypatch.setattr(database, "list_environments", lambda: {"PROD": {"connections": list(conns)}}, raising=False)


def test_a_wildcard_connection_that_is_the_default_still_resolves_its_schemas(monkeypatch):
    _cfgs(monkeypatch, {"SBEDW": {"user": "CCAP", "available_schemas": ["*"], "is_metadata": False}})
    for conn in (None, "SBEDW"):
        c = guarded_sql.resolve_connection("PROD", conn) if conn else None
        pol = guarded_sql.policy("PROD", c)
        assert {"CALL", "CCAP", "EDW", "CHARTER"} <= set(pol["allowed_schemas"]) and "SYS" not in pol["allowed_schemas"], (conn, pol)
        res = guarded_sql.authorize("select * from call.some_table", "PROD", c)          # was: 'Schema CALL is not allowed ... Allowed: CHARTER, DODS, ETL_AUDIT'
        assert any(t.upper().startswith("CALL.") for t in res.tables)


def test_a_wildcard_connection_is_still_refused_for_system_schemas_and_protected_tables(monkeypatch):
    _cfgs(monkeypatch, {"SBEDW": {"user": "CCAP", "available_schemas": ["*"], "is_metadata": False}})
    with pytest.raises(guarded_sql.QueryDenied):
        guarded_sql.authorize("select * from sys.user$", "PROD", None)
    with pytest.raises(guarded_sql.QueryDenied):
        guarded_sql.authorize("select * from charter.app_users", "PROD", None)          # the app's own accounts table stays protected


def test_a_non_default_wildcard_connection_works_and_the_default_keeps_the_standard_list(monkeypatch):
    _cfgs(monkeypatch, {"CHARTER_PEDW": {"user": "CHARTER", "is_metadata": True, "available_schemas": ["CHARTER"]},
                        "SBEDW": {"user": "CCAP", "available_schemas": ["*"], "is_metadata": False}})
    sb = guarded_sql.resolve_connection("PROD", "SBEDW")
    assert "CALL" in guarded_sql.policy("PROD", sb)["allowed_schemas"]
    assert guarded_sql.authorize("select 1 from edw.customer_product_fact", "PROD", sb)
    # no connection named -> the metadata default, which is not a wildcard: the standard allowlist
    assert guarded_sql.policy("PROD", None)["allowed_schemas"] == ["CHARTER", "DODS", "ETL_AUDIT"]
    with pytest.raises(guarded_sql.QueryDenied):
        guarded_sql.authorize("select 1 from call.x", "PROD", None)


def test_star_on_a_metadata_default_connection_is_ignored(monkeypatch):
    _cfgs(monkeypatch, {"CHARTER_PEDW": {"user": "CHARTER", "is_metadata": True, "available_schemas": ["*", "CHARTER"]}})
    pol = guarded_sql.policy("PROD", None)
    assert pol["allowed_schemas"] == ["CHARTER", "DODS", "ETL_AUDIT"] or set(pol["allowed_schemas"]) <= {"CHARTER", "DODS", "ETL_AUDIT"}
    with pytest.raises(guarded_sql.QueryDenied):
        guarded_sql.authorize("select 1 from call.x", "PROD", None)
