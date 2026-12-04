"""Where Spectrum may store data: on this server and in the DEV accounts database, never in QA or PROD.

Three rules, enforced here and by tests:
  1. Everything Spectrum learns or records (memory, knowledge, chats, evidence, usage, audit) is kept in the local store
     (SO_DATA_DIR) -- see docs/where-data-is-stored.md.
  2. The only Oracle database Spectrum writes for its own state is the DEV accounts database (CHARTER.APP_USERS,
     APP_AUDIT_LOG, APP_PASSWORD_RESETS) -- see app/auth_db.py.
  3. PROD and QA databases are read-only to the analysis engines: `guard_connection` refuses any statement that is not a
     read on a connection to a non-DEV environment, so a bug or a prompt cannot write there even if the SQL guard missed it.
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any, Iterator, Optional

log = logging.getLogger("so.storage")

STORE_ENV = "DEV"
STATEMENT = "Learned data is stored on this server only; PROD and QA databases are read-only"


class StorageRefused(PermissionError):
    """A write that the storage rules do not allow."""


def is_dev(env: Optional[str]) -> bool:
    return (env or "").strip().upper() == STORE_ENV


_READ = re.compile(r"^\s*(?:\(\s*)*(select|with)\b", re.I)
_SAFE_SESSION = re.compile(r"^\s*(set\s+transaction\s+read\s+only|alter\s+session\s+set\s+(nls_\w+|time_zone|current_schema|container)\b)", re.I)
_COMMENTS = re.compile(r"/\*.*?\*/|--[^\n]*", re.S)


def is_read_statement(sql: str) -> bool:
    s = _COMMENTS.sub(" ", sql or "").strip()
    if not s:
        return False
    if _SAFE_SESSION.match(s):
        return True
    if not _READ.match(s):
        return False
    # a WITH ... INSERT/UPDATE/DELETE/MERGE, or a SELECT ... FOR UPDATE, is not a read
    return not re.search(r"\b(insert|update|delete|merge|truncate|drop|alter|create|grant|revoke|commit)\b(?=[\s(])", re.sub(r"'[^']*'", "''", s), re.I) \
        and not re.search(r"\bfor\s+update\b", s, re.I)


def assert_read_only(env: Optional[str], sql: str, what: str = "") -> None:
    """Raise StorageRefused when `sql` is not a read and `env` is not DEV."""
    if is_dev(env) or is_read_statement(sql):
        return
    raise StorageRefused(f"Refused: {(env or 'unknown').upper()} is read-only (learned data is stored on this server only). "
                         f"Only SELECT is allowed{(' for ' + what) if what else ''}.")


class _Cursor:
    def __init__(self, cur: Any, env: str):
        object.__setattr__(self, "_cur", cur)
        object.__setattr__(self, "_env", env)

    def execute(self, sql, *a, **k):
        assert_read_only(self._env, sql)
        return self._cur.execute(sql, *a, **k)

    def executemany(self, sql, *a, **k):
        assert_read_only(self._env, sql)
        return self._cur.executemany(sql, *a, **k)

    def callproc(self, *a, **k):
        if not is_dev(self._env):
            raise StorageRefused(f"Refused: {self._env.upper()} is read-only; stored procedures are not allowed.")
        return self._cur.callproc(*a, **k)

    def __iter__(self) -> Iterator[Any]:
        return iter(self._cur)

    def __enter__(self):
        self._cur.__enter__()
        return self

    def __exit__(self, *a):
        return self._cur.__exit__(*a)

    def __getattr__(self, name):
        return getattr(self._cur, name)


class GuardedConnection:
    """A connection to a non-DEV environment whose cursors refuse everything but reads. Never commits."""

    def __init__(self, conn: Any, env: str):
        object.__setattr__(self, "_conn", conn)
        object.__setattr__(self, "_env", env)

    def cursor(self, *a, **k):
        return _Cursor(self._conn.cursor(*a, **k), self._env)

    def commit(self):
        if not is_dev(self._env):
            return None                      # nothing can have been written; never commit on a read-only target
        return self._conn.commit()

    def __getattr__(self, name):
        return getattr(self._conn, name)


def guard_connection(conn: Any, env: Optional[str]) -> Any:
    """Wrap a connection to `env`. DEV connections are returned as they are (the SQL guard and READ ONLY transaction still apply)."""
    if is_dev(env) or isinstance(conn, GuardedConnection):
        return conn
    return GuardedConnection(conn, (env or "UNKNOWN").upper())


# ------------------------------------------------------------------ startup assertion

def accounts_target() -> dict:
    """Which Oracle database the accounts (APP_USERS, APP_AUDIT_LOG) live in: {'env', 'connection', 'host', 'explicit'}."""
    from .config import settings
    envs = settings.databases or {}
    explicit = bool(os.environ.get("COX_EH_AUTH_HOST"))
    host = (os.environ.get("COX_EH_AUTH_HOST") or "").lower()
    dev_hosts = {str(c.get("host") or "").lower() for c in ((envs.get("DEV") or {}).get("connections") or {}).values() if isinstance(c, dict)}
    other = {}
    for env, block in envs.items():
        if str(env).upper() == STORE_ENV:
            continue
        for name, c in ((block or {}).get("connections") or {}).items():
            if isinstance(c, dict) and c.get("host"):
                other[str(c["host"]).lower()] = f"{str(env).upper()}/{name}"
    if explicit:
        env = STORE_ENV if host in dev_hosts else (other.get(host, "UNKNOWN").split("/")[0] if host in other else "UNKNOWN")
        return {"env": env, "connection": other.get(host, ""), "host": host, "explicit": True}
    return {"env": STORE_ENV, "connection": "DEV/is_metadata", "host": "", "explicit": False}


def assert_dev_only_storage(strict: Optional[bool] = None) -> dict:
    """Startup check: the accounts database must be the DEV one. Raises StorageRefused in a live start when it points at QA or PROD
    (SO_STORAGE_STRICT=0 turns the failure into a warning for a deliberate exception). Demo mode has no Oracle and always passes."""
    if os.environ.get("SO_DEMO") == "1" or os.environ.get("COX_EH_DEMO") == "1":
        return {"ok": True, "env": "demo", "note": "demo: nothing is stored outside the local demo data"}
    if strict is None:
        strict = (os.environ.get("SO_STORAGE_STRICT") or "1") != "0"
    t = accounts_target()
    ok = t["env"] in (STORE_ENV, "UNKNOWN")           # a host in no config block is not provably QA or PROD; only a known non-DEV host fails
    t["ok"] = ok
    if not ok:
        msg = (f"Storage rule broken: the accounts database points at {t['env']} ({t['host']}). Accounts and the audit log must be in DEV only; "
               f"QA and PROD databases are read-only. Fix COX_EH_AUTH_HOST or set it to the DEV host.")
        if strict:
            raise StorageRefused(msg)
        log.warning(msg)
    else:
        log.info("Storage rule: accounts and audit in %s; learned data on this server (%s); QA and PROD read-only", STORE_ENV, os.environ.get("SO_DATA_DIR") or "data/")
    return t
