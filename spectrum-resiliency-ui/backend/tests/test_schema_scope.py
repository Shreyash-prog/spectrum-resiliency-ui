"""'*' in available_schemas: a service-account connection may read every schema the account can see (read-only dictionary, cached, fails closed)."""
from contextlib import contextmanager

import pytest

from app import database, schema_scope
from daa import sql_guard
from daa.config import OracleTarget, TargetConfig
from daa.tools import ToolError, _check_schema


class FakeCur:
    def __init__(self, conn):
        self.c = conn
        self.rows = []

    def execute(self, sql, *a):
        self.c.sql.append(sql)
        low = " ".join(sql.lower().split())
        if "oracle_maintained" in low and self.c.no_oracle_maintained:
            raise RuntimeError("ORA-00904: invalid identifier")
        if "session_roles" in low:
            self.rows = [(x,) for x in self.c.privileges]
        else:
            self.rows = [(o,) for o in self.c.owners]

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class FakeConn:
    def __init__(self, owners, privileges=(), no_oracle_maintained=False):
        self.owners, self.privileges, self.no_oracle_maintained, self.sql = owners, list(privileges), no_oracle_maintained, []
        self.call_timeout = None

    def cursor(self):
        return FakeCur(self)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    schema_scope.forget()
    monkeypatch.delenv("SO_SCHEMA_CACHE_SEC", raising=False)
    monkeypatch.delenv("SO_SCHEMA_FAIL_CACHE_SEC", raising=False)
    yield
    schema_scope.forget()


def _serve(monkeypatch, conn=None, error=None):
    calls = {"n": 0}

    @contextmanager
    def fake(env, name):
        calls["n"] += 1
        if error:
            raise error
        yield conn
    monkeypatch.setattr(schema_scope, "_connect", fake)
    return calls


CFG = {"user": "CCAP", "available_schemas": ["*"], "is_metadata": False}
OWNERS = ["CALL", "CCAP", "HR", "SYS", "SYSTEM", "APEX_040200", "FLOWS_FILES", "XDB", "weird name", "1BAD"]


def test_clean_drops_oracle_schemas_exclusions_and_odd_names():
    out = schema_scope.clean(OWNERS + ["PRIVATE"], {"exclude_schemas": ["private"]})
    assert out == ["CALL", "CCAP", "HR"]


def test_wildcard_resolves_from_the_dictionary_and_defaults_to_the_accounts_own_schema(monkeypatch):
    conn = FakeConn(OWNERS)
    _serve(monkeypatch, conn)
    d = schema_scope.describe("PROD", "SBEDW", CFG)
    assert d["wildcard"] and d["schemas"] == ["CALL", "CCAP", "HR"] and d["default"] == "CCAP" and d["note"] is None
    assert conn.call_timeout and conn.call_timeout > 0                  # a short timeout is set on the dictionary read
    assert all(q.lstrip().upper().startswith("SELECT") for q in conn.sql)   # read only


def test_the_plain_query_is_used_before_12c(monkeypatch):
    conn = FakeConn(OWNERS, no_oracle_maintained=True)
    _serve(monkeypatch, conn)
    assert schema_scope.resolve("PROD", "SBEDW", CFG) == ["CALL", "CCAP", "HR"]


def test_the_answer_is_cached_until_the_ttl(monkeypatch):
    calls = _serve(monkeypatch, FakeConn(OWNERS))
    schema_scope.resolve("PROD", "SBEDW", CFG); schema_scope.resolve("PROD", "SBEDW", CFG)
    assert calls["n"] == 1
    monkeypatch.setenv("SO_SCHEMA_CACHE_SEC", "0")
    schema_scope.forget()
    schema_scope.resolve("PROD", "SBEDW", CFG); schema_scope.resolve("PROD", "SBEDW", CFG)
    assert calls["n"] == 3


def test_it_fails_closed_to_the_explicit_names_or_the_own_schema(monkeypatch):
    calls = _serve(monkeypatch, error=RuntimeError("ORA-12541: TNS:no listener"))
    d = schema_scope.describe("PROD", "SBEDW", CFG)
    assert d["schemas"] == ["CCAP"] and "ORA-12541" in d["note"] and d["note"].startswith("schemas could not be listed")
    schema_scope.describe("PROD", "SBEDW", CFG)
    assert calls["n"] == 1                                              # the failure is remembered for a short while, not retried on every call
    schema_scope.forget()
    d2 = schema_scope.describe("PROD", "SBEDW", {**CFG, "available_schemas": ["*", "CALL"]})
    assert d2["schemas"] == ["CALL"]
    schema_scope.forget()
    d3 = schema_scope.describe("PROD", "SBEDW", {"available_schemas": ["*"]})   # no user to fall back on: nothing is allowed, never everything
    assert d3["schemas"] == []


def test_a_privileged_account_gets_a_warning(monkeypatch):
    _serve(monkeypatch, FakeConn(OWNERS, privileges=["ROLE DBA", "PRIVILEGE SELECT ANY TABLE"]))
    d = schema_scope.describe("PROD", "SBEDW", CFG)
    assert "DBA" in d["privileged"] and "SELECT ANY TABLE" in d["privileged"]


def test_explicit_names_beside_the_star_are_kept_even_if_the_account_cannot_list_them(monkeypatch):
    _serve(monkeypatch, FakeConn(["CALL"]))
    assert schema_scope.resolve("PROD", "SBEDW", {**CFG, "available_schemas": ["*", "EXTRA"]}) == ["CALL", "EXTRA"]


def test_a_plain_connection_is_never_converted_and_never_touches_the_database(monkeypatch):
    calls = _serve(monkeypatch, FakeConn(OWNERS))
    d = schema_scope.describe("DEV", "X", {"user": "U", "available_schemas": ["A", "b"]})
    assert d["schemas"] == ["A", "B"] and not d["wildcard"] and calls["n"] == 0


def test_star_on_a_metadata_connection_is_ignored_unless_wildcard_ok(monkeypatch):
    calls = _serve(monkeypatch, FakeConn(OWNERS))
    meta = {"user": "CHARTER", "is_metadata": True, "available_schemas": ["*", "CHARTER"]}
    d = schema_scope.describe("PROD", "CHARTER_PEDW", meta)
    assert not d["wildcard"] and d["ignored"] and d["schemas"] == ["CHARTER"] and "wildcard_ok" in d["note"] and calls["n"] == 0
    d2 = schema_scope.describe("PROD", "CHARTER_PEDW", {**meta, "wildcard_ok": True})
    assert d2["wildcard"] and d2["schemas"] == ["CALL", "CCAP", "CHARTER", "HR"]
    only_star = schema_scope.describe("PROD", "M", {"user": "CHARTER", "is_metadata": True, "available_schemas": ["*"]})
    assert only_star["schemas"] == ["CHARTER"]                          # the account's own schema, not everything


def test_without_resolving_a_wildcard_answers_with_its_fallback_and_does_not_connect(monkeypatch):
    calls = _serve(monkeypatch, FakeConn(OWNERS))
    d = schema_scope.describe("PROD", "SBEDW", CFG, resolve=False)
    assert d["schemas"] == ["CCAP"] and d["pending"] and calls["n"] == 0


def test_connection_listing_marks_wildcard_connections(monkeypatch):
    _serve(monkeypatch, FakeConn(OWNERS))
    monkeypatch.setattr(database, "_connections_of", lambda env: {"SBEDW": dict(CFG, label="SBEDW"), "PLAIN": {"user": "P", "available_schemas": ["P"]}})
    out = {c["name"]: c for c in database._describe_connections("PROD")}
    assert out["SBEDW"]["schemas"] == ["CALL", "CCAP", "HR"] and out["SBEDW"]["all_schemas"] is True and out["SBEDW"]["default_schema"] == "CCAP"
    assert out["PLAIN"]["schemas"] == ["P"] and "all_schemas" not in out["PLAIN"]
    pending = {c["name"]: c for c in database._describe_connections("PROD", resolve=False)}
    assert pending["SBEDW"]["schemas"] in (["CALL", "CCAP", "HR"], ["CCAP"])


def test_find_connection_prefers_a_connection_that_names_the_schema(monkeypatch):
    _serve(monkeypatch, FakeConn(OWNERS))
    monkeypatch.setattr(database, "_connections_of", lambda env: {"SBEDW": dict(CFG), "DW": {"user": "CHARTER", "available_schemas": ["CHARTER", "HR"]}})
    assert database.find_connection_for_schema("HR", "PROD") == "DW"
    assert database.find_connection_for_schema("CALL", "PROD") == "SBEDW"
    assert database.find_connection_for_schema("NOPE", "PROD") is None


# ------------------------------------------------------------------ the guards still refuse what is outside the resolved set

def test_sql_guard_refuses_a_schema_the_account_cannot_read():
    ok = sql_guard.validate("SELECT * FROM CALL.T", ["CALL", "CCAP"], "CCAP", 100)
    assert ok.tables
    with pytest.raises(sql_guard.GuardError):
        sql_guard.validate("SELECT * FROM SECRET.T", ["CALL", "CCAP"], "CCAP", 100)


def _target(resolver=None):
    return TargetConfig(env="PROD", db="SBEDW", display_name="SBEDW", oracle=OracleTarget("", "", ""), allowed_schemas=["CCAP"], default_schema="CCAP",
                        schema_resolver=resolver, catalog_limit=3 if resolver else 0)


def test_the_daa_target_follows_the_resolver_and_check_schema_uses_it():
    state = {"schemas": ["CALL", "CCAP", "HR", "SALES", "OPS"], "n": 0}

    def resolver():
        state["n"] += 1
        return state["schemas"], "CCAP"
    t = _target(resolver)
    assert _check_schema(t, "call") == "CALL"                           # the exact case of the user's report
    with pytest.raises(ToolError) as e:
        _check_schema(t, "SECRET")
    assert "SECRET" in str(e.value) and "CALL" in str(e.value)
    assert t.default_schema == "CCAP" and t.catalog_schemas == ["CCAP", "CALL", "HR"]    # own schema first, then the first few
    n = state["n"]
    repr(t)
    assert state["n"] == n                                              # repr never reads the database
    state["schemas"] = ["CALL", "CCAP"]                                 # the account lost a grant: the next call sees it
    with pytest.raises(ToolError):
        _check_schema(t, "HR")


def test_a_plain_daa_target_is_unchanged():
    t = _target()
    assert t.allowed_schemas == ["CCAP"] and t.catalog_schemas == ["CCAP"]
    with pytest.raises(ToolError):
        _check_schema(t, "CALL")


def test_schemas_text_is_capped_for_prompts():
    many = [f"S{i:03d}" for i in range(200)]
    t = TargetConfig(env="PROD", db="X", display_name="X", oracle=OracleTarget("", "", ""), allowed_schemas=many, default_schema="S000")
    txt = t.schemas_text(40)
    assert txt.count(",") < 45 and "160 more" in txt


def test_standalone_daa_config_refuses_star(tmp_path):
    from daa import config as dcfg
    assert "*" in dcfg._split_list("*")
    src = open(dcfg.__file__).read()
    assert "only supported through Spectrum" in src


def test_object_check_says_could_not_check_when_the_lookup_fails_not_not_visible(monkeypatch):
    """A failed dictionary lookup (timeout, ORA error) must not be reported as 'not visible' (that sends people chasing a grant that is fine)."""
    from daa import sqlintel
    from daa.sqlintel import check_objects

    class T:
        code = "PROD/SBEDW"; default_schema = "CCAP"; allowed_schemas = ["CCAP", "EDW"]
    monkeypatch.setattr(sqlintel.catalog, "get", lambda t: {"tables": []})
    monkeypatch.setattr(sqlintel, "_lookup_all_objects", lambda t, k: {"__error__": {"kind": "ERROR", "code": "ORA-01013"}})
    r = check_objects(T(), ["EDW.CUSTOMER_PRODUCT_FACT"])
    o = r["objects"][0]
    assert o["exists"] is None and "could not be checked (ORA-01013)" in o["note"] and "not visible" not in o["note"]
    assert r["missing"] == []
    monkeypatch.setattr(sqlintel, "_lookup_all_objects", lambda t, k: {})
    assert check_objects(T(), ["EDW.CUSTOMER_PRODUCT_FACT"])["missing"] == ["EDW.CUSTOMER_PRODUCT_FACT"]


def test_schema_outside_the_list_is_called_a_spectrum_setting_not_a_privilege_problem():
    from daa import tools
    from daa.sql_guard import GuardError, validate

    class T:
        code = "PROD/SBEDW"; allowed_schemas = ["CCAP"]
        def schemas_text(self): return "CCAP"
    try:
        tools._check_schema(T(), "EDW")
        assert False
    except tools.ToolError as e:
        assert "Spectrum setting" in str(e) and "not a database privilege" in str(e)
    try:
        validate("SELECT 1 FROM EDW.X", ["CCAP"], "CCAP", 10)
        assert False
    except GuardError as e:
        assert "Spectrum setting" in str(e)


def test_dictionary_lookup_sql_uses_no_oracle_reserved_alias(monkeypatch):
    """Real server: 'num_rows AS rows' raised ORA-00923 (ROWS is reserved), so every table outside the cached catalog was reported 'not visible'."""
    import contextlib, re
    from daa import db as _db
    from daa import sqlintel
    seen = []

    @contextlib.contextmanager
    def fake_conn(target):
        yield object()
    monkeypatch.setattr(_db, "target_conn", fake_conn)
    monkeypatch.setattr(_db, "fetch_all", lambda conn, sql, binds=None: (seen.append(sql) or [{"owner": "EDW", "table_name": "CUSTOMER_PRODUCT_FACT", "kind": "TABLE", "approx_rows": 5}]))

    class T:
        code = "PROD/SBEDW"
    out = sqlintel._lookup_all_objects(T(), ["EDW.CUSTOMER_PRODUCT_FACT"])
    assert out["EDW.CUSTOMER_PRODUCT_FACT"]["rows"] == 5 and "__error__" not in out
    assert seen and not re.search(r"\bAS\s+(ROWS|ROW|NUMBER|DATE|LEVEL|SIZE|COMMENT|MODE|START)\b", seen[0], re.I)


# ---- F18: check_objects answers by the same rule the guard applies
def test_check_objects_never_reports_protected_or_system_objects_and_marks_queryable_like_the_guard(monkeypatch):
    from daa import sqlintel

    class T:
        code = "PROD/SBEDW"; default_schema = "CCAP"; allowed_schemas = ["CCAP", "CHARTER", "EDW"]
    seen = []
    monkeypatch.setattr(sqlintel.catalog, "get", lambda t: {"tables": [
        {"schema": "CHARTER", "table": "APP_USERS", "kind": "TABLE", "rows": 58, "columns": [{}]},
        {"schema": "EDW", "table": "CUSTOMER_PRODUCT_FACT", "kind": "TABLE", "rows": 9, "columns": [{}, {}]},
        {"schema": "EDW", "table": "MixedCase", "kind": "TABLE", "rows": 1, "columns": [{}]}]})
    monkeypatch.setattr(sqlintel, "_lookup_all_objects", lambda t, k: (seen.extend(k) or {}))
    r = sqlintel.check_objects(T(), ["CHARTER.APP_USERS", "SYS.USER$", "SYSTEM.AUD$", "EDW.CUSTOMER_PRODUCT_FACT", 'EDW."MixedCase"', "EDW.customer_product_fact@PSTAGE.WORLD"])
    by = {o["name"]: o for o in r["objects"]}
    assert by["CHARTER.APP_USERS"]["queryable"] is False and by["CHARTER.APP_USERS"].get("protected") and "rows" not in by["CHARTER.APP_USERS"] and by["CHARTER.APP_USERS"]["exists"] is None
    assert by["SYS.USER$"].get("protected") and by["SYSTEM.AUD$"].get("protected")
    assert by["EDW.CUSTOMER_PRODUCT_FACT"]["queryable"] is True and by["EDW.CUSTOMER_PRODUCT_FACT"]["rows"] == 9
    assert by["EDW.MixedCase"]["exists"] is True                                   # a quoted mixed-case name keeps its case
    link = next(o for o in r["objects"] if "@" in o["name"])
    assert link["exists"] is None and "database link" in link["note"]
    assert not any(k.startswith(("SYS.", "SYSTEM.", "CHARTER.APP_")) for k in seen)    # protected names never reach the dictionary lookup
    assert "SYS.USER$" not in r["missing"]


# ---- F19: file names in Content-Disposition
def test_safe_filename_removes_quotes_slashes_and_line_breaks():
    from app.platform.http_names import safe_filename
    assert safe_filename('a"b.pdf') == "a_b.pdf"
    assert "\n" not in safe_filename("x\r\nSet-Cookie: a=b") and "/" not in safe_filename("../../etc/passwd")
    assert safe_filename("") == "download" and safe_filename("...") == "download" and len(safe_filename("x" * 500)) <= 120
    assert safe_filename("Surcharge root cause: customer 3508509") == "Surcharge root cause_ customer 3508509"
