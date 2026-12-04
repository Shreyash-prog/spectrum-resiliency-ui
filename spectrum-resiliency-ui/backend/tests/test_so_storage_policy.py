"""DEV-only storage: nothing Spectrum learns or records is written to a QA or PROD database.

- a runtime guard refuses any statement that is not a read on a non-DEV connection (the DAA's target connections use it);
- a startup assertion refuses an accounts database that is a known QA or PROD host;
- a scan of the code: Oracle writes exist only in the accounts module (DEV accounts DB) and in a short, named list of
  older admin features; a NEW Oracle writer anywhere else fails this test until it is reviewed and listed here.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app import storage_policy as sp

BACKEND = Path(__file__).resolve().parents[1]

WRITE = re.compile(r"[\"'`(\s](INSERT\s+INTO|UPDATE\s+[\w.{}\"]+\s+SET|DELETE\s+FROM|MERGE\s+INTO|TRUNCATE\s+TABLE|DROP\s+TABLE|ALTER\s+TABLE|"
                   r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|INDEX|SEQUENCE|VIEW|PROCEDURE))\b", re.I)
ORACLE = re.compile(r"oracledb|get_connection\(|auth_db|\b_conn\(\)|save_target_connection|get_pool")

# the DEV accounts database (CHARTER.APP_USERS, APP_AUDIT_LOG, APP_PASSWORD_RESETS)
ACCOUNTS = {"app/auth_db.py", "app/auth_migration.py", "app/auth_rename.py", "app/auth_constraint.py"}
# local stores (SQLite / DuckDB on this server): these never touch Oracle for writes
LOCAL = {"app/daa_bridge/runtime.py", "app/daa_bridge/store.py", "app/resiliency/warehouse.py", "app/unified.py",
         "app/services/dq_sample_jobs.py", "app/routers/admin_users.py", "app/platform/store.py",
         "app/tools/import_daa_memory.py"}      # reads Oracle (SELECT only, DEV); every INSERT goes to the local SQLite store
# older admin features that write to the Oracle environment the person chose. Listed so a NEW writer cannot slip in unseen;
# see docs/where-data-is-stored.md ("Known exceptions") for what each stores and the open decision.
LEGACY_ORACLE_WRITERS = {"app/services/repository.py", "app/services/ai_reliability_service.py", "app/services/ai_reliability_exec_service.py"}


def _py_files():
    for root in ("app", "daa"):
        for p in sorted((BACKEND / root).rglob("*.py")):
            if "__pycache__" not in p.parts:
                yield p


def _writers():
    out = {}
    for p in _py_files():
        text = p.read_text(encoding="utf-8", errors="ignore")
        n = sum(1 for ln in text.splitlines() if not ln.strip().startswith("#") and WRITE.search(ln))
        if n and ORACLE.search(text):
            out[p.relative_to(BACKEND).as_posix()] = n
    return out


def test_no_new_oracle_writer_outside_the_accounts_module():
    found = set(_writers())
    unknown = sorted(found - ACCOUNTS - LOCAL - LEGACY_ORACLE_WRITERS)
    assert not unknown, f"New code writes SQL next to an Oracle connection: {unknown}. Learned data belongs in the local store (SO_DATA_DIR); " \
                        f"only the DEV accounts module may write Oracle. Review it, then list it in this test."


def test_the_engines_never_write_oracle():
    """The DAA engine, the Copilot and its tools hold no Oracle write path at all."""
    found = _writers()
    engines = [f for f in found if f.startswith("daa/") or f.startswith("app/copilot/")]
    assert engines == []
    # the bridge's only writes are to the local SQLite store
    assert "app/daa_bridge/runtime.py" in LOCAL


def test_audit_log_rows_are_written_to_the_dev_accounts_db_only():
    hits = []
    for p in _py_files():
        rel = p.relative_to(BACKEND).as_posix()
        for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            if re.search(r"(INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+CHARTER\.APP_AUDIT_LOG", ln, re.I) and not ln.strip().startswith("#"):
                hits.append(rel)
    assert hits and set(hits) <= {"app/auth_db.py", "app/auth_rename.py"}, hits
    # and the accounts DB is chosen from the DEV block of databases.yaml, never QA or PROD
    src = (BACKEND / "app/auth_db.py").read_text(encoding="utf-8")
    assert '["databases"]["DEV"]' in src


def test_legacy_list_has_no_dead_entries():
    found = set(_writers())
    assert LEGACY_ORACLE_WRITERS <= found, "a listed legacy writer no longer writes: remove it from the list"


# --------------------------------------------------------------------------- runtime guard

class _Cur:
    def __init__(self):
        self.ran = []

    def execute(self, sql, *a, **k):
        self.ran.append(sql)

    executemany = execute

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Conn:
    def __init__(self):
        self.cur = _Cur()
        self.committed = 0

    def cursor(self):
        return self.cur

    def commit(self):
        self.committed += 1

    def rollback(self):
        pass


@pytest.mark.parametrize("env", ["PROD", "QA", "UAT", "prod", ""])
@pytest.mark.parametrize("sql", [
    "INSERT INTO t VALUES (1)", "update t set a = 1", "DELETE FROM t", "MERGE INTO t USING s ON (1=1) WHEN MATCHED THEN UPDATE SET a=1",
    "TRUNCATE TABLE t", "DROP TABLE t", "CREATE TABLE x (a NUMBER)", "ALTER TABLE t ADD (b NUMBER)", "BEGIN p; END;",
    "WITH a AS (SELECT 1 FROM dual) DELETE FROM t", "SELECT * FROM t FOR UPDATE", "/* hi */ insert into t values (1)", "GRANT SELECT ON t TO u",
])
def test_non_select_is_refused_on_prod_and_qa(env, sql):
    conn = _Conn()
    g = sp.guard_connection(conn, env)
    with pytest.raises(sp.StorageRefused):
        g.cursor().execute(sql)
    with pytest.raises(sp.StorageRefused):
        g.cursor().executemany(sql, [(1,)])
    assert conn.cur.ran == []


@pytest.mark.parametrize("env", ["PROD", "QA"])
def test_selects_and_read_only_setup_pass_on_prod_and_qa(env):
    conn = _Conn()
    g = sp.guard_connection(conn, env)
    for sql in ("SELECT 1 FROM dual", "  with a as (select 1 from dual) select * from a", "SET TRANSACTION READ ONLY", "alter session set nls_date_format = 'YYYY'"):
        g.cursor().execute(sql)
    assert len(conn.cur.ran) == 4
    g.commit()
    assert conn.committed == 0                      # a read-only target is never committed


def test_dev_connection_is_left_alone():
    conn = _Conn()
    assert sp.guard_connection(conn, "DEV") is conn


def test_the_daa_target_connection_is_guarded(monkeypatch):
    from contextlib import contextmanager
    from app import database
    from app.daa_bridge import runtime

    raw = _Conn()

    @contextmanager
    def fake(env=None, connection=None):
        yield raw
    monkeypatch.setattr(database, "get_connection", fake)

    class T:
        env, db = "PROD", "CHARTER_PEDW"
    with runtime._target_conn(T) as c:
        c.cursor().execute("SELECT 1 FROM dual")
        with pytest.raises(sp.StorageRefused):
            c.cursor().execute("DELETE FROM t")
    assert raw.cur.ran == ["SET TRANSACTION READ ONLY", "SELECT 1 FROM dual"]


# --------------------------------------------------------------------------- startup assertion

def test_startup_passes_with_the_default_dev_accounts_db(monkeypatch):
    monkeypatch.delenv("COX_EH_AUTH_HOST", raising=False)
    monkeypatch.delenv("SO_DEMO", raising=False)
    monkeypatch.delenv("COX_EH_DEMO", raising=False)
    assert sp.assert_dev_only_storage()["ok"] is True


def test_startup_refuses_a_prod_accounts_host(monkeypatch):
    from app.config import settings
    monkeypatch.delenv("SO_DEMO", raising=False)
    monkeypatch.delenv("COX_EH_DEMO", raising=False)
    prod = next(c["host"] for c in settings.databases["PROD"]["connections"].values() if c.get("host"))
    monkeypatch.setenv("COX_EH_AUTH_HOST", prod)
    with pytest.raises(sp.StorageRefused):
        sp.assert_dev_only_storage()
    monkeypatch.setenv("SO_STORAGE_STRICT", "0")
    assert sp.assert_dev_only_storage()["ok"] is False


def test_demo_always_passes(monkeypatch):
    monkeypatch.setenv("SO_DEMO", "1")
    assert sp.assert_dev_only_storage()["ok"] is True
