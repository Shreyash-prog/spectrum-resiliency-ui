"""
Spectrum One application state: incidents, approvals, unified audit events, Copilot conversations,
revoked sessions, saved views and identity links.

Deliberately SEPARATE from the EH controller tables (CHARTER.INFA_PROCESS_METADATA_CFG, APP_USERS ...)
and from the DAA_* tables: those schemas, keys and owners have not been reviewed for a merge.

Storage: one SQLite file (stdlib, WAL mode) at $SO_DATA_DIR/spectrum_one.db. It is fine for a single
RHEL host with a few uvicorn workers. The same tables are provided as Oracle DDL in
backend/sql/so_001_app_schema.sql for a later move; the functions here are the only access path,
so swapping the engine is contained to this module.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

_LOCK = threading.RLock()
_PATH: Optional[Path] = None
clock = time.time          # unified app points this at the platform clock (the demo clock in DEMO)

DDL = """
CREATE TABLE IF NOT EXISTS so_incidents (
  incident_id TEXT PRIMARY KEY, product_id TEXT NOT NULL, env TEXT NOT NULL, kind TEXT NOT NULL,
  severity TEXT NOT NULL, title TEXT NOT NULL, state TEXT NOT NULL, owner TEXT, business_dt TEXT,
  impact TEXT, evidence TEXT, fingerprint TEXT, detected_at REAL NOT NULL, acknowledged_at REAL,
  resolved_at REAL, closed_at REAL, updated_at REAL NOT NULL, is_demo INTEGER DEFAULT 0,
  UNIQUE (fingerprint)
);
CREATE TABLE IF NOT EXISTS so_incident_events (
  event_id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT NOT NULL, at REAL NOT NULL, actor TEXT,
  kind TEXT NOT NULL, from_state TEXT, to_state TEXT, note TEXT, data TEXT, correlation_id TEXT
);
CREATE TABLE IF NOT EXISTS so_actions (
  action_id TEXT PRIMARY KEY, incident_id TEXT, kind TEXT NOT NULL, title TEXT NOT NULL, risk TEXT,
  requires_approval INTEGER DEFAULT 1, status TEXT NOT NULL, proposed_by TEXT, proposed_at REAL,
  approved_by TEXT, approved_at REAL, executed_at REAL, dry_run TEXT, params TEXT, result TEXT, env TEXT
);
CREATE TABLE IF NOT EXISTS so_audit (
  audit_id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, correlation_id TEXT, actor TEXT, env TEXT,
  category TEXT NOT NULL, action TEXT NOT NULL, object_type TEXT, object_id TEXT, outcome TEXT, detail TEXT
);
CREATE TABLE IF NOT EXISTS so_users (user_no INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS so_conversations (
  conversation_id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, title TEXT, env TEXT, context TEXT,
  created_at REAL NOT NULL, updated_at REAL NOT NULL, deleted INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS so_projects (
  project_id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, name TEXT NOT NULL, color TEXT, created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_so_projects_owner ON so_projects (owner);
CREATE TABLE IF NOT EXISTS so_messages (
  message_id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id INTEGER NOT NULL, owner TEXT NOT NULL,
  role TEXT NOT NULL, content TEXT, payload TEXT, run_id TEXT, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS so_query_log (
  query_id TEXT PRIMARY KEY, at REAL NOT NULL, actor TEXT, env TEXT, source TEXT, purpose TEXT, sql_text TEXT,
  status TEXT, row_count INTEGER, elapsed_ms INTEGER, tables TEXT, error TEXT, correlation_id TEXT
);
CREATE TABLE IF NOT EXISTS so_revoked (jti TEXT PRIMARY KEY, until REAL NOT NULL);
CREATE TABLE IF NOT EXISTS so_llm_usage (
  usage_id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, month TEXT NOT NULL, actor TEXT NOT NULL, env TEXT,
  conversation_id INTEGER, engine TEXT NOT NULL, cost_usd REAL NOT NULL DEFAULT 0, input_tokens INTEGER, output_tokens INTEGER,
  cache_read_tokens INTEGER, model TEXT, reason TEXT
);
CREATE INDEX IF NOT EXISTS ix_so_llm_usage_month ON so_llm_usage (month, actor);
CREATE TABLE IF NOT EXISTS so_llm_budget (
  owner TEXT PRIMARY KEY, budget_usd REAL NOT NULL, updated_at REAL NOT NULL, updated_by TEXT
);
CREATE TABLE IF NOT EXISTS so_budget_notices (
  owner TEXT NOT NULL, month TEXT NOT NULL, level INTEGER NOT NULL, at REAL NOT NULL, PRIMARY KEY (owner, month, level)
);
CREATE TABLE IF NOT EXISTS so_saved_queries (
  query_id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, title TEXT NOT NULL, sql_text TEXT NOT NULL, env TEXT, connection TEXT, created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_so_saved_queries_owner ON so_saved_queries (owner);
CREATE TABLE IF NOT EXISTS so_budget_override (
  owner TEXT NOT NULL, month TEXT NOT NULL, until REAL NOT NULL, by TEXT, at REAL NOT NULL, PRIMARY KEY (owner, month)
);
CREATE TABLE IF NOT EXISTS so_llm_cache (
  cache_key TEXT PRIMARY KEY, created_at REAL NOT NULL, actor TEXT NOT NULL, env TEXT, text TEXT, answer TEXT, cost_usd REAL
);
CREATE TABLE IF NOT EXISTS so_account_moves (
  old_email TEXT PRIMARY KEY, new_email TEXT NOT NULL, moved_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS so_access_requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT NOT NULL, display_name TEXT, password_hash TEXT NOT NULL,
  created_at REAL NOT NULL, status TEXT NOT NULL DEFAULT 'pending', decided_by TEXT, decided_at REAL, reason TEXT, oracle_error TEXT
);
CREATE INDEX IF NOT EXISTS ix_so_access_requests_email ON so_access_requests(email, status);
CREATE TABLE IF NOT EXISTS so_user_secrets (
  owner TEXT NOT NULL, kind TEXT NOT NULL, secret_enc BLOB NOT NULL, hint TEXT, account TEXT, meta TEXT,
  created_at REAL NOT NULL, verified_at REAL, PRIMARY KEY (owner, kind)
);
CREATE TABLE IF NOT EXISTS so_saved_views (
  view_id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, path TEXT NOT NULL, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS so_identity_links (
  so_email TEXT PRIMARY KEY, daa_user_id INTEGER NOT NULL, verified_at REAL NOT NULL, method TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS so_reports (
  report_id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT, kind TEXT, path TEXT, created_at REAL NOT NULL, meta TEXT
);
CREATE INDEX IF NOT EXISTS ix_so_events_inc ON so_incident_events (incident_id, at);
CREATE INDEX IF NOT EXISTS ix_so_qlog_at ON so_query_log (at);
CREATE INDEX IF NOT EXISTS ix_so_conv_upd ON so_conversations (updated_at);
CREATE INDEX IF NOT EXISTS ix_so_msgs_conv_only ON so_messages (conversation_id);
CREATE INDEX IF NOT EXISTS ix_so_reports_at ON so_reports (created_at);
CREATE INDEX IF NOT EXISTS ix_so_inc_state ON so_incidents (state, closed_at);
CREATE INDEX IF NOT EXISTS ix_so_llm_at ON so_llm_usage (at);
CREATE INDEX IF NOT EXISTS ix_so_msgs_conv ON so_messages (conversation_id, message_id);
CREATE INDEX IF NOT EXISTS ix_so_audit_at ON so_audit (at);
"""


def data_dir() -> Path:
    d = Path(os.environ.get("SO_DATA_DIR") or Path(__file__).resolve().parents[3] / "data")
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def init(path: Optional[Path] = None, reset: bool = False) -> Path:
    global _PATH
    with _LOCK:
        _PATH = Path(path) if path else data_dir() / "spectrum_one.db"
        if reset and _PATH.exists():
            for suffix in ("", "-wal", "-shm"):
                p = Path(str(_PATH) + suffix)
                if p.exists():
                    p.unlink()
        with _connect() as c:
            c.executescript(DDL)
            _migrate(c)
        return _PATH


# additive migrations for databases created by earlier versions (new columns only; nothing is dropped)
_COLUMNS = {"so_query_log": [("connection", "TEXT")], "so_conversations": [("project_id", "INTEGER"), ("pinned", "INTEGER DEFAULT 0")],
            "so_llm_usage": [("memory", "TEXT"), ("route", "TEXT"), ("cache_write_tokens", "INTEGER")]}


def _migrate(c: sqlite3.Connection) -> None:
    for table, cols in _COLUMNS.items():
        have = {r[1] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
        for name, typ in cols:
            if name not in have:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")


def _connect() -> sqlite3.Connection:
    if _PATH is None:
        init()
    c = sqlite3.connect(str(_PATH), timeout=10, isolation_level=None, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA busy_timeout=10000")
    return c


@contextmanager
def conn() -> Iterator[sqlite3.Connection]:
    with _LOCK:
        c = _connect()
        try:
            yield c
        finally:
            c.close()


def rows(sql: str, params: Any = ()) -> List[Dict[str, Any]]:
    with conn() as c:
        return [dict(r) for r in c.execute(sql, params).fetchall()]


def one(sql: str, params: Any = ()) -> Optional[Dict[str, Any]]:
    r = rows(sql, params)
    return r[0] if r else None


def exec_(sql: str, params: Any = ()) -> int:
    with conn() as c:
        cur = c.execute(sql, params)
        return cur.lastrowid or cur.rowcount


_issued: Dict[str, set] = {}
_issued_lock = threading.Lock()


def new_id(prefix: str) -> str:
    """PREFIX-yymmdd-6 hex. Six hex digits repeat after a few thousand ids in a day, and a repeat failed the query log's unique key (seen as a lineage answer
    ending in "UNIQUE constraint failed"). The ids this process issued today are remembered and a repeat is drawn again; the format is unchanged."""
    day = time.strftime("%y%m%d")
    with _issued_lock:
        seen = _issued.get(day)
        if seen is None:
            _issued.clear()
            seen = _issued.setdefault(day, set())
        for _ in range(50):
            tail = uuid.uuid4().hex[:6].upper()
            if (prefix, tail) not in seen:
                break
        seen.add((prefix, tail))
    return f"{prefix}-{day}-{tail}"


def jdump(v: Any) -> str:
    return json.dumps(v, default=str, ensure_ascii=False)


def jload(s: Optional[str], default: Any = None) -> Any:
    if not s:
        return default
    try:
        return json.loads(s)
    except (TypeError, ValueError):
        return default


# ------------------------------------------------------------------ unified audit

def audit(category: str, action: str, *, actor: Optional[str], env: Optional[str] = None,
          object_type: Optional[str] = None, object_id: Optional[str] = None, outcome: str = "OK",
          detail: Any = None, correlation_id: Optional[str] = None) -> None:
    """One audit trail for analysis, incidents, approvals, configuration changes and auth.
    Every row carries the request correlation id so a Copilot answer, the SQL it ran and the
    approval it led to can be joined."""
    from .context import correlation_id as _cid
    try:                                                              # audit detail carries types and counts, never a credential (app/security/logs.py)
        from ..security import logs as _sec_logs
        detail = _sec_logs.scrub_detail(detail)
    except Exception:                                                  # noqa: BLE001
        pass
    exec_("INSERT INTO so_audit (at, correlation_id, actor, env, category, action, object_type, object_id, outcome, detail) "
          "VALUES (?,?,?,?,?,?,?,?,?,?)",
          (clock(), correlation_id or _cid(), actor, env, category, action, object_type, object_id, outcome,
           jdump(detail) if detail is not None else None))


def revoke(jti: str, until: float) -> None:
    exec_("INSERT OR REPLACE INTO so_revoked (jti, until) VALUES (?,?)", (jti, until))
    exec_("DELETE FROM so_revoked WHERE until < ?", (time.time(),))


def is_revoked(jti: Optional[str]) -> bool:
    if not jti:
        return False
    return one("SELECT 1 AS x FROM so_revoked WHERE jti = ?", (jti,)) is not None


def user_no(email: str) -> int:
    """Stable small integer per user (DAA's run journal is keyed by an int user id)."""
    email = (email or "").strip().lower()
    r = one("SELECT user_no FROM so_users WHERE email = ?", (email,))
    if r:
        return int(r["user_no"])
    exec_("INSERT OR IGNORE INTO so_users (email) VALUES (?)", (email,))
    return int(one("SELECT user_no FROM so_users WHERE email = ?", (email,))["user_no"])
