"""The Cox ID -> Spectrum move renames the account without ever changing the key in place (ORA-02292): copy, re-point the children, remove the old row,
all in one transaction, and a refusal of any kind leaves everything as it was. Tested against a fake DB-API connection (there is no Oracle here)."""
import os

import oracledb
import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_HOUSEKEEPING"] = "0"

from app import auth_rename as ar  # noqa: E402

COLS = ["EMAIL", "PASSWORD_HASH", "DISPLAY_NAME", "ROLE", "STATUS", "CREATED_AT", "LAST_PASSWORD_CHANGE", "MUST_CHANGE_PASSWORD", "FAILED_LOGIN_COUNT", "LOCKOUT_UNTIL", "ENV_ROLES"]


class FakeCursor:
    def __init__(self, db):
        self.db, self.rows, self.rowcount = db, [], 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, binds=None):
        s = " ".join(sql.split())
        self.db.log.append((s, dict(binds or {})))
        self.rows, self.rowcount = [], 1
        u = s.upper()
        if "FROM ALL_TAB_COLS" in u:
            self.rows = [(c,) for c in self.db.columns]
        elif "CONSTRAINT_TYPE IN ('P', 'U') ORDER BY" in u:
            self.rows = list(self.db.keys)
        elif "CONSTRAINT_TYPE = 'R'" in u:
            self.rows = list(self.db.fks)
        elif u.startswith("INSERT INTO CHARTER.APP_USERS"):
            self.rowcount = self.db.insert_rows
        elif u.startswith("DELETE FROM CHARTER.APP_USERS"):
            self.rowcount = self.db.delete_rows
        if self.db.fail_on and self.db.fail_on in u:
            raise oracledb.IntegrityError("ORA-02292: integrity constraint (CHARTER.FK_X) violated - child record found")

    def fetchall(self):
        return self.rows


class FakeConn:
    def __init__(self, columns=COLS, keys=(("SYS_C1", "P", "EMAIL", 1),), fks=(), insert_rows=1, delete_rows=1, fail_on=""):
        self.columns, self.keys, self.fks = list(columns), list(keys), list(fks)
        self.insert_rows, self.delete_rows, self.fail_on = insert_rows, delete_rows, fail_on
        self.log, self.commits, self.rollbacks = [], 0, 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def sql(self):
        return [s for s, _ in self.log if s.upper().startswith(("INSERT", "UPDATE", "DELETE"))]


RESETS = ("CHARTER", "APP_PASSWORD_RESETS", "FK_RESETS_EMAIL", "NO ACTION", "ENABLED", "EMAIL", 1)
AUDIT = ("CHARTER", "APP_AUDIT_LOG", "FK_AUDIT_EMAIL", "NO ACTION", "ENABLED", "EMAIL", 1)


@pytest.fixture(autouse=True)
def fresh():
    ar.reset_cache()
    yield
    ar.reset_cache()


def test_the_account_is_copied_then_the_children_are_repointed_then_the_old_row_goes_in_one_transaction():
    c = FakeConn(fks=[RESETS, AUDIT])
    assert ar.rename(c, "akash.singh3@cox.com", "c-akash.singh@spectrum.com", "HASH") is True
    stmts = c.sql()
    assert stmts[0].startswith("INSERT INTO CHARTER.APP_USERS")
    assert stmts[1].startswith("UPDATE CHARTER.APP_PASSWORD_RESETS SET EMAIL = :n")
    assert stmts[2].startswith("UPDATE CHARTER.APP_AUDIT_LOG SET EMAIL = :n")
    assert stmts[-1].startswith("DELETE FROM CHARTER.APP_USERS")
    assert len(stmts) == 4                                    # the audit table is a foreign-key child here: it is not updated a second time
    assert c.commits == 1 and c.rollbacks == 0
    ins = next(b for s, b in c.log if s.startswith("INSERT"))
    assert ins == {"n": "c-akash.singh@spectrum.com", "o": "akash.singh3@cox.com", "h": "HASH"}
    # the key is never changed in place
    assert not any(s.startswith("UPDATE CHARTER.APP_USERS") for s in stmts)


def test_the_copy_resets_the_move_fields_and_keeps_every_other_column():
    sql = ar.copy_statement(COLS)
    assert sql.startswith("INSERT INTO CHARTER.APP_USERS (EMAIL, PASSWORD_HASH,")
    assert "SELECT :n, :h, t.DISPLAY_NAME, t.ROLE, t.STATUS, t.CREATED_AT, SYSTIMESTAMP, 'N', 0, NULL, t.ENV_ROLES FROM CHARTER.APP_USERS t" in sql
    assert sql.endswith("WHERE LOWER(t.email) = LOWER(:o) AND t.status = 'active'")


def test_the_audit_table_is_only_rewritten_when_the_administrator_asks_for_it(monkeypatch):
    c0 = FakeConn(fks=[RESETS])                                     # default: audit history is not rewritten
    assert ar.rename(c0, "a@cox.com", "a@spectrum.com", "H")
    assert not any("APP_AUDIT_LOG" in x for x in c0.sql())
    monkeypatch.setenv("SO_MOVE_REWRITE_AUDIT", "1")
    c = FakeConn(fks=[RESETS])
    assert ar.rename(c, "a@cox.com", "a@spectrum.com", "H")
    assert [s.split(" SET")[0] for s in c.sql()] == ["INSERT INTO CHARTER.APP_USERS (EMAIL, PASSWORD_HASH, DISPLAY_NAME, ROLE, STATUS, CREATED_AT, LAST_PASSWORD_CHANGE, MUST_CHANGE_PASSWORD, FAILED_LOGIN_COUNT, LOCKOUT_UNTIL, ENV_ROLES) SELECT :n, :h, t.DISPLAY_NAME, t.ROLE, t.STATUS, t.CREATED_AT, SYSTIMESTAMP, 'N', 0, NULL, t.ENV_ROLES FROM CHARTER.APP_USERS t WHERE LOWER(t.email) = LOWER(:o) AND t.status = 'active'".split(" SET")[0],
                                                       "UPDATE CHARTER.APP_PASSWORD_RESETS", "UPDATE CHARTER.APP_AUDIT_LOG", "DELETE FROM CHARTER.APP_USERS WHERE LOWER(email) = LOWER(:o)"]


def test_no_active_account_means_nothing_changes():
    c = FakeConn(fks=[RESETS], insert_rows=0)
    assert ar.rename(c, "gone@cox.com", "gone@spectrum.com", "H") is False
    assert c.commits == 0 and c.rollbacks == 1
    assert len(c.sql()) == 1                                  # only the (empty) copy was tried


def test_a_database_refusal_rolls_everything_back_and_is_reraised():
    c = FakeConn(fks=[RESETS], fail_on="DELETE FROM CHARTER.APP_USERS")
    with pytest.raises(oracledb.IntegrityError, match="ORA-02292"):
        ar.rename(c, "a@cox.com", "a@spectrum.com", "H")
    assert c.commits == 0 and c.rollbacks == 1


def test_a_refusal_midway_through_the_children_rolls_back_too():
    c = FakeConn(fks=[RESETS, AUDIT], fail_on="UPDATE CHARTER.APP_AUDIT_LOG")
    with pytest.raises(oracledb.IntegrityError):
        ar.rename(c, "a@cox.com", "a@spectrum.com", "H")
    assert c.commits == 0 and c.rollbacks == 1
    assert not any(s.startswith("DELETE") for s in c.sql())     # the old row is only removed after every child moved


def test_a_multi_column_foreign_key_blocks_the_move_before_any_row_is_touched():
    multi = [("CHARTER", "APP_ENV_ROLES", "FK_ENV", "NO ACTION", "ENABLED", "EMAIL", 1), ("CHARTER", "APP_ENV_ROLES", "FK_ENV", "NO ACTION", "ENABLED", "ENV", 2)]
    c = FakeConn(fks=multi)
    with pytest.raises(ar.MigrationBlocked, match="APP_ENV_ROLES.*multi-column"):
        ar.rename(c, "a@cox.com", "a@spectrum.com", "H")
    assert c.sql() == [] and c.commits == 0


def test_another_unique_key_on_the_account_table_blocks_the_move():
    c = FakeConn(keys=[("SYS_C1", "P", "EMAIL", 1), ("UQ_ID", "U", "USER_ID", 1)])
    with pytest.raises(ar.MigrationBlocked, match="another unique key.*UQ_ID"):
        ar.rename(c, "a@cox.com", "a@spectrum.com", "H")
    assert c.sql() == []


def test_an_account_table_without_the_email_column_blocks_the_move():
    c = FakeConn(columns=["USER_ID", "ROLE"])
    with pytest.raises(ar.MigrationBlocked, match="no EMAIL column"):
        ar.rename(c, "a@cox.com", "a@spectrum.com", "H")


def test_dictionary_names_are_checked_before_they_are_placed_in_sql():
    for bad in ("APP_RESETS; DROP TABLE X", "app_resets", "1TABLE", "A B", "", None, "A\"B"):
        with pytest.raises(ar.MigrationBlocked):
            ar.ident(bad)
    assert ar.ident("APP_PASSWORD_RESETS") == "APP_PASSWORD_RESETS" and ar.ident("T$1#") == "T$1#"
    evil = [("CHARTER", "RESETS; DROP TABLE USERS", "FK_X", "NO ACTION", "ENABLED", "EMAIL", 1)]
    c = FakeConn(fks=evil)
    with pytest.raises(ar.MigrationBlocked, match="unexpected name"):
        ar.rename(c, "a@cox.com", "a@spectrum.com", "H")
    assert c.sql() == []
    with pytest.raises(ar.MigrationBlocked):
        ar.copy_statement(["EMAIL", "BAD COL"])


def test_the_dictionary_is_read_once_per_process_and_the_doctor_can_force_a_fresh_read():
    c = FakeConn(fks=[RESETS])
    ar.rename(c, "a@cox.com", "a@spectrum.com", "H")
    first = sum("ALL_TAB_COLS" in s.upper() for s, _ in c.log)
    ar.rename(c, "b@cox.com", "b@spectrum.com", "H")
    assert sum("ALL_TAB_COLS" in s.upper() for s, _ in c.log) == first == 1
    with c.cursor() as cur:
        ar.plan(cur, force=True)
    assert sum("ALL_TAB_COLS" in s.upper() for s, _ in c.log) == 2


def test_the_doctor_lines_name_each_child_or_the_blocker():
    c = FakeConn(fks=[RESETS, AUDIT])
    with c.cursor() as cur:
        p = ar.plan(cur)
    lines = ar.describe(p)
    assert any("CHARTER.APP_PASSWORD_RESETS.EMAIL" in l and "on delete NO ACTION" in l for l in lines)
    assert lines[-1] == "the move will re-point 2 child tables and then remove the old row"
    ar.reset_cache()
    c2 = FakeConn(fks=[("CHARTER", "APP_ENV_ROLES", "FK_ENV", "NO ACTION", "ENABLED", "EMAIL", 1), ("CHARTER", "APP_ENV_ROLES", "FK_ENV", "NO ACTION", "ENABLED", "ENV", 2)])
    with c2.cursor() as cur:
        assert ar.describe(ar.plan(cur))[0].startswith("BLOCKED:")
    ar.reset_cache()
    c3 = FakeConn(fks=[])
    with c3.cursor() as cur:
        assert ar.describe(ar.plan(cur)) == ["the move will re-point 0 child tables"]


def test_auth_db_migrate_account_uses_the_safe_rename():
    # the real module, loaded fresh: when the demo store has been installed by another test, auth_db.migrate_account is the demo function
    import importlib.util
    import app
    spec = importlib.util.spec_from_file_location("app.auth_db_real", os.path.join(os.path.dirname(app.__file__), "auth_db.py"))
    real = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(real)
    c = FakeConn(fks=[RESETS])

    class Ctx:
        def __enter__(self):
            return c

        def __exit__(self, *a):
            return False

    real._conn = lambda: Ctx()
    assert real.migrate_account("a@cox.com", "A@Spectrum.com", "H") is True
    assert not any(s.startswith("UPDATE CHARTER.APP_USERS") for s in c.sql())
    assert next(b for s, b in c.log if s.startswith("INSERT"))["n"] == "a@spectrum.com"


def test_the_route_explains_a_blocked_layout_and_an_ora_02292_without_changing_anything(monkeypatch, tmp_path):
    os.environ["SO_DATA_DIR"] = str(tmp_path)
    os.environ["SO_COOKIE_SECURE"] = "0"
    from fastapi.testclient import TestClient
    from app import auth_db, auth_migration, auth_constraint
    from app.platform import store
    store._PATH = None
    from app.unified import app
    H = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
    monkeypatch.setenv("SO_MIGRATE_FROM_DOMAINS", "cox.com")
    monkeypatch.setattr(auth_constraint, "blocks", lambda e: False)
    with TestClient(app) as c:
        for exc, code, text in ((ar.MigrationBlocked("APP_ENV_ROLES has a multi-column foreign key."), "MIGRATION_BLOCKED", "multi-column"),
                                (oracledb.IntegrityError("ORA-02292: integrity constraint (CHARTER.FK_X) violated - child record found"), "ORA-02292", "still point at this account")):
            from app import demo
            r = c.post("/api/v1/auth/login", json={"email": "jordan.smith@cox.com", "password": "Spectrum!Demo2026"}, headers=H)
            if r.status_code != 409:
                pytest.skip("demo move user already moved in this data dir")
            ticket = r.json()["detail"]["ticket"]

            def boom(*a, **k):
                raise exc
            monkeypatch.setattr(auth_db, "migrate_account", boom)
            m = c.post("/api/v1/auth/migrate", json={"ticket": ticket, "new_email": "jordan.smith@spectrum.com", "new_password": "Spectrum-Move-2026!"}, headers=H)
            assert m.status_code == 503, m.text
            d = m.json()["detail"]
            assert d["code"] == code and text in d["message"] and d["ref"] in d["message"] and "Cox ID still works" in d["message"]


# ------------------------------------------------------------------ review findings F7 and the race, with a stricter fake

class StrictCursor(FakeCursor):
    """Models the table state the way Oracle enforces it: the key is unique, a parent row with children cannot be deleted (ORA-02292), unexpected statements raise."""
    def execute(self, sql, binds=None):
        s = " ".join(sql.split())
        u = s.upper()
        self.db.log.append((s, dict(binds or {})))
        self.rows, self.rowcount = [], 1
        b = dict(binds or {})
        if u.startswith("SELECT") and ("ALL_TAB_COLS" in u or "ALL_CONSTRAINTS" in u):
            return self._dictionary(u)
        if u.startswith("INSERT INTO CHARTER.APP_USERS"):
            if b["n"] in self.db.users:
                raise oracledb.IntegrityError("ORA-00001: unique constraint (CHARTER.SYS_C1) violated")
            self.rowcount = 1 if b["o"].lower() in self.db.users else 0
            if self.rowcount:
                self.db.users.add(b["n"])
        elif u.startswith("UPDATE CHARTER.APP_PASSWORD_RESETS"):
            if b["n"] not in self.db.users:
                raise oracledb.IntegrityError("ORA-02291: integrity constraint (CHARTER.FK_RESETS_EMAIL) violated - parent key not found")
            self.rowcount = sum(1 for e in self.db.child if e == b["o"].lower())
            self.db.child = [b["n"] if e == b["o"].lower() else e for e in self.db.child]
        elif u.startswith("DELETE FROM CHARTER.APP_USERS"):
            if b["o"].lower() in self.db.child:
                raise oracledb.IntegrityError("ORA-02292: integrity constraint (CHARTER.FK_RESETS_EMAIL) violated - child record found")
            self.rowcount = 1 if b["o"].lower() in self.db.users else 0
            self.db.users.discard(b["o"].lower())
        else:
            raise AssertionError(f"unexpected statement: {s[:80]}")

    def _dictionary(self, u):
        if "FROM ALL_TAB_COLS" in u:
            self.rows = [(c,) for c in COLS]
        elif "CONSTRAINT_TYPE IN ('P', 'U') ORDER BY" in u:
            self.rows = [("SYS_C1", "P", "EMAIL", 1)]
        elif "CONSTRAINT_TYPE = 'R'" in u:
            self.rows = [RESETS]
        self.rowcount = len(self.rows)


class StrictConn(FakeConn):
    def __init__(self, users=("a@cox.com",), child=("a@cox.com", "a@cox.com")):
        super().__init__()
        self.users, self.child = set(users), list(child)

    def cursor(self):
        return StrictCursor(self)


def test_the_safe_order_succeeds_where_a_key_update_would_hit_ora_02292():
    c = StrictConn()
    assert ar.rename(c, "a@cox.com", "a@spectrum.com", "H") is True
    assert c.users == {"a@spectrum.com"} and c.child == ["a@spectrum.com"] * 2 and c.commits == 1


def test_a_second_request_for_the_same_old_account_finds_nothing_left_and_changes_nothing():
    c = StrictConn()
    assert ar.rename(c, "a@cox.com", "a@spectrum.com", "H") is True
    assert ar.rename(c, "a@cox.com", "a@other.com", "H") is False
    assert c.users == {"a@spectrum.com"}


def test_two_moves_to_the_same_new_address_cannot_both_win():
    c = StrictConn(users=("a@cox.com", "b@cox.com"), child=())
    assert ar.rename(c, "a@cox.com", "x@spectrum.com", "H") is True
    with pytest.raises(oracledb.IntegrityError, match="ORA-00001"):
        ar.rename(c, "b@cox.com", "x@spectrum.com", "H")
    assert "b@cox.com" in c.users


def test_an_account_changed_under_the_move_is_reported_as_a_race_not_a_layout_problem():
    c = FakeConn(fks=[RESETS], delete_rows=0)
    with pytest.raises(ar.MoveRaced, match="just changed or moved"):
        ar.rename(c, "a@cox.com", "a@spectrum.com", "H")
    assert issubclass(ar.MoveRaced, ar.MigrationBlocked) and c.commits == 0 and c.rollbacks >= 1


def test_an_audit_table_that_refuses_never_fails_the_move(monkeypatch):
    monkeypatch.setenv("SO_MOVE_REWRITE_AUDIT", "1")
    c = FakeConn(fks=[RESETS], fail_on="UPDATE CHARTER.APP_AUDIT_LOG")
    assert ar.rename(c, "a@cox.com", "a@spectrum.com", "H") is True and c.commits == 1


def test_a_cached_blocker_is_read_again_after_a_few_minutes_so_a_dba_fix_needs_no_restart(monkeypatch):
    bad = FakeConn(columns=[c for c in COLS if c != "EMAIL"])
    with pytest.raises(ar.MigrationBlocked):
        ar.rename(bad, "a@cox.com", "a@spectrum.com", "H")
    with pytest.raises(ar.MigrationBlocked):                                  # still cached within the window
        ar.rename(FakeConn(fks=[RESETS]), "a@cox.com", "a@spectrum.com", "H")
    monkeypatch.setenv("SO_MOVE_PLAN_RETRY_SEC", "0")
    assert ar.rename(FakeConn(fks=[RESETS]), "a@cox.com", "a@spectrum.com", "H") is True
