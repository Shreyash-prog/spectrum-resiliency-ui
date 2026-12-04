"""
The Data Analysis Agent's application database on SQLite.

The DAA keeps its state (users, conversations, messages, query log, memory, knowledge, skills, evaluations, files, reports)
in Oracle tables that a DBA must create. Spectrum keeps the same tables in its own store, data/daa/app.db, so the DAA engine
runs unchanged with NO Oracle DDL and no DBA step. This module is the DAA's `db` layer for those tables: the same helper names
and signatures (app_conn / fetch_all / fetch_one / execute / insert_returning_id), with the few Oracle-isms in the DAA's
statements rewritten as they are executed. The target databases (the ones being analysed) are untouched: they still go through
Oracle, read-only.

Oracle-isms handled (these are all that the DAA's 242 distinct statements use; tests/test_so_daa_bridge.py runs every one):
  SYSTIMESTAMP / SYSDATE (+ minus N days), TRUNC(SYSDATE), FETCH FIRST n ROWS ONLY, ROWNUM = n wrapper, NVL, DBMS_LOB.SUBSTR,
  FROM dual, FOR UPDATE, RETURNING ... INTO (insert_returning_id uses the rowid), MERGE INTO daa_targets.
"""
from __future__ import annotations

import logging
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

log = logging.getLogger("so.daa.store")
_SCHEMA = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
_LOCK = threading.Lock()
_READY: Dict[str, bool] = {}
NOW = "strftime('%Y-%m-%d %H:%M:%f','now','localtime')"


def data_dir() -> Path:
    base = os.environ.get("SO_DATA_DIR")
    if base:
        d = Path(base)
    else:
        from ..platform import store as platform_store
        d = platform_store.data_dir()
    d = d / "daa"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def db_path() -> Path:
    return data_dir() / "app.db"


def _connect() -> sqlite3.Connection:
    path = db_path()
    conn = sqlite3.connect(str(path), timeout=30, detect_types=sqlite3.PARSE_DECLTYPES, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA foreign_keys = ON")
    key = str(path)
    if not _READY.get(key):
        with _LOCK:
            if not _READY.get(key):
                conn.execute("PRAGMA journal_mode = WAL")
                conn.executescript(_SCHEMA)
                try:
                    os.chmod(path, 0o600)
                except OSError:
                    pass
                _READY[key] = True
    return conn


# ------------------------------------------------------------------ Oracle -> SQLite

_FETCH = re.compile(r"\bFETCH\s+FIRST\s+(:?\w+)\s+ROWS?\s+ONLY\b", re.I)
_ROWNUM = re.compile(r"^\s*SELECT\s+(.*?)\s+FROM\s+\((.*)\)\s+(?:\w+\s+)?WHERE\s+ROWNUM\s*(?:=|<=)\s*(\d+|:\w+)\s*$", re.I | re.S)
_LOB = re.compile(r"DBMS_LOB\.SUBSTR\(\s*([\w.]+)\s*,\s*(\d+|:\w+)\s*,\s*1\s*\)", re.I)
_MINUS = re.compile(r"\b(?:SYSTIMESTAMP|SYSDATE)\s*([-+])\s*(:\w+|\d+(?:\.\d+)?)", re.I)
_TRUNC = re.compile(r"\bTRUNC\(\s*(?:SYSDATE|SYSTIMESTAMP)\s*\)", re.I)
_FOR_UPDATE = re.compile(r"\s+FOR\s+UPDATE(?:\s+NOWAIT|\s+SKIP\s+LOCKED)?\s*$", re.I)
_DUAL = re.compile(r"\s+FROM\s+dual\b", re.I)
_RETURNING = re.compile(r"\s+RETURNING\s+\w+\s+INTO\s+:\w+\s*$", re.I)


def translate(sql: str) -> str:
    s = sql.strip().rstrip(";")
    s = _FOR_UPDATE.sub("", s)
    m = _ROWNUM.match(s)
    if m:
        s = f"{m.group(2)} LIMIT {m.group(3)}"
    s = _FETCH.sub(lambda mm: f"LIMIT {mm.group(1)}", s)
    s = _TRUNC.sub("date('now','localtime')", s)
    s = _MINUS.sub(lambda mm: f"strftime('%Y-%m-%d %H:%M:%f','now','localtime','{mm.group(1)}' || ({mm.group(2)}) || ' days')", s)
    s = re.sub(r"\b(?:SYSTIMESTAMP|SYSDATE)\b", NOW, s, flags=re.I)
    s = re.sub(r"\bNVL\(", "COALESCE(", s, flags=re.I)
    s = _LOB.sub(lambda mm: f"SUBSTR({mm.group(1)}, 1, {mm.group(2)})", s)
    s = _DUAL.sub("", s)
    return s


def _check(sql: str, params: Dict[str, Any]) -> Dict[str, Any]:
    from daa import db as daa_db
    p = dict(params or {})
    daa_db.check_binds(sql, p)                  # the same hygiene as the Oracle layer: reserved-word binds, bools, mismatches
    for k, v in list(p.items()):
        if isinstance(v, bool):
            p[k] = 1 if v else 0
    return p


def _rows(cur: sqlite3.Cursor) -> List[Dict[str, Any]]:
    return [{k.lower(): v for k, v in dict(r).items()} for r in cur.fetchall()]


# ------------------------------------------------------------------ the DAA db helper API

@contextmanager
def app_conn() -> Iterator[sqlite3.Connection]:
    """One connection per use (threads and the MCP processes share the file); commits on success, rolls back on error."""
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def fetch_all(conn: sqlite3.Connection, sql: str, params: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    p = _check(sql, params or {})
    return _rows(conn.execute(translate(sql), p))


def fetch_one(conn: sqlite3.Connection, sql: str, params: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    rows = fetch_all(conn, sql, params)
    return rows[0] if rows else None


def execute(conn: sqlite3.Connection, sql: str, params: Optional[Dict[str, Any]] = None) -> int:
    p = _check(sql, params or {})
    return conn.execute(translate(sql), p).rowcount


def insert_returning_id(conn: sqlite3.Connection, sql: str, params: Dict[str, Any], id_col: str) -> int:
    sql = _RETURNING.sub("", sql.strip().rstrip(";"))
    p = _check(sql, params)
    return int(conn.execute(translate(sql), p).lastrowid)


def health(check_targets: bool = False) -> Dict[str, Any]:
    try:
        with app_conn() as c:
            fetch_one(c, "SELECT 1 AS ok FROM dual")
        return {"app_db": True, "targets": {}, "store": "sqlite"}
    except Exception as exc:  # noqa: BLE001
        return {"app_db": False, "app_db_error": str(exc)[:200], "targets": {}}


def install(daa_db) -> None:
    """Point the DAA's db module at this store (the app pool only; target connections are the bridge's).
    fetch_all / fetch_one are used by the DAA for BOTH the app store and the Oracle target connections (list_tables, describe_table,
    the catalog reads), so they are replaced by a dispatcher: a SQLite connection takes the store's path, anything else keeps the
    DAA's own Oracle implementation. Replacing them outright made every target read fail with an AttributeError."""
    oracle_fetch_all, oracle_fetch_one = daa_db.fetch_all, daa_db.fetch_one

    def fetch_all_any(conn, sql, params=None):
        return fetch_all(conn, sql, params) if isinstance(conn, sqlite3.Connection) else oracle_fetch_all(conn, sql, params)

    def fetch_one_any(conn, sql, params=None):
        return fetch_one(conn, sql, params) if isinstance(conn, sqlite3.Connection) else oracle_fetch_one(conn, sql, params)

    daa_db.app_conn = app_conn
    daa_db.fetch_all = fetch_all_any
    daa_db.fetch_one = fetch_one_any
    daa_db.execute = execute
    daa_db.insert_returning_id = insert_returning_id
    daa_db.init_app_pool = lambda cfg=None: None
    daa_db.health = health
