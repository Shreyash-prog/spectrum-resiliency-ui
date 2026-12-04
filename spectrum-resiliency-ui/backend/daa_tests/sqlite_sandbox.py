"""
A SQLite stand-in for the Oracle app schema, so the memory / knowledge / dataset-recipe code runs its REAL SQL in
tests (hundreds of conversations, thousands of rows) without an Oracle instance.

Oracle-isms used by the app code are rewritten on the fly: SYSTIMESTAMP, FETCH FIRST n ROWS ONLY, the ROWNUM = 1
wrapper, NVL, DBMS_LOB.SUBSTR, and `insert_returning_id` (RETURNING INTO) becomes lastrowid. Binds use :name in both.
Only the tables the v7.1 features touch are created (the columns they use).
"""
from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

from daa import db

DDL = """
CREATE TABLE daa_users (user_id INTEGER PRIMARY KEY, email TEXT, display_name TEXT, role TEXT DEFAULT 'ANALYST');
CREATE TABLE daa_skills (skill_id INTEGER PRIMARY KEY AUTOINCREMENT, owner_user_id INTEGER, env_code TEXT, db_code TEXT, kind TEXT DEFAULT 'skill', slug TEXT, name TEXT, description TEXT,
  scope TEXT DEFAULT 'private', status TEXT DEFAULT 'active', version INTEGER DEFAULT 1, definition TEXT, source_message_id INTEGER, forked_from INTEGER, runs INTEGER DEFAULT 0,
  grade_points REAL DEFAULT 0, cost_total REAL DEFAULT 0, last_run_at TEXT, last_grade TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now')),
  UNIQUE (owner_user_id, env_code, db_code, slug));
CREATE TABLE daa_skill_versions (skill_id INTEGER, version INTEGER, definition TEXT, changed_by INTEGER, change_kind TEXT, note TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (skill_id, version));
CREATE TABLE daa_skill_runs (run_id INTEGER PRIMARY KEY AUTOINCREMENT, skill_id INTEGER, version INTEGER, stack_id INTEGER, user_id INTEGER, conversation_id INTEGER, message_id INTEGER,
  params TEXT, grade TEXT, cost_usd REAL, elapsed_sec INTEGER, steps INTEGER, steps_done INTEGER, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE daa_skill_proposals (proposal_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, kind TEXT, skill_id INTEGER, message_id INTEGER, payload TEXT, status TEXT DEFAULT 'pending',
  created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE daa_conversations (conversation_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, env_code TEXT, db_code TEXT, title TEXT,
  claude_session_id TEXT, updated_at TEXT DEFAULT CURRENT_TIMESTAMP, summary TEXT, summary_upto_message_id INTEGER, session_rollovers INTEGER DEFAULT 0);
CREATE TABLE daa_messages (message_id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id INTEGER, user_id INTEGER, role TEXT, content TEXT,
  brief TEXT, checkpoint TEXT, trace TEXT, env_code TEXT, db_code TEXT, cost_usd REAL, input_tokens INTEGER, output_tokens INTEGER, context_refs TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE daa_feedback (feedback_id INTEGER PRIMARY KEY AUTOINCREMENT, message_id INTEGER REFERENCES daa_messages (message_id), user_id INTEGER, env_code TEXT, db_code TEXT, rating INTEGER, comment_text TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE daa_evals (message_id INTEGER PRIMARY KEY REFERENCES daa_messages (message_id), conversation_id INTEGER, user_id INTEGER, env_code TEXT, db_code TEXT, app_version TEXT, prompt_version TEXT, profile TEXT,
  coverage REAL, sql_issues INTEGER DEFAULT 0, number_issues INTEGER DEFAULT 0, contract_issues INTEGER DEFAULT 0, visual_issues INTEGER DEFAULT 0, blocking INTEGER DEFAULT 0,
  critic_score REAL, repaired TEXT DEFAULT 'N', tool_calls INTEGER, elapsed_sec INTEGER, cost_usd REAL, guard_blocked INTEGER DEFAULT 0, budget_fit REAL, discover_hit INTEGER,
  questions_asked INTEGER DEFAULT 0, questions_answered INTEGER DEFAULT 0, memory_resumed TEXT DEFAULT 'N', memory_reused INTEGER DEFAULT 0, stopped TEXT DEFAULT 'N',
  feedback INTEGER, corrected TEXT DEFAULT 'N', reasked TEXT DEFAULT 'N', implicit REAL, grade TEXT, findings TEXT, thinking TEXT, memory TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT);
CREATE TABLE daa_eval_cases (case_id INTEGER PRIMARY KEY AUTOINCREMENT, env_code TEXT, db_code TEXT, user_id INTEGER, question TEXT, fingerprint TEXT, source_message_id INTEGER,
  expected TEXT, origin TEXT DEFAULT 'auto', status TEXT DEFAULT 'active', retired_why TEXT, last_result TEXT, last_run_id INTEGER, last_run_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  UNIQUE (env_code, db_code, fingerprint));
CREATE TABLE daa_eval_runs (run_id INTEGER PRIMARY KEY AUTOINCREMENT, started_by INTEGER, kind TEXT, env_code TEXT, db_code TEXT, app_version TEXT, prompt_version TEXT,
  status TEXT DEFAULT 'running', cases INTEGER DEFAULT 0, passed INTEGER DEFAULT 0, failed INTEGER DEFAULT 0, skipped INTEGER DEFAULT 0, cost_usd REAL DEFAULT 0,
  started_at TEXT DEFAULT CURRENT_TIMESTAMP, finished_at TEXT, summary TEXT);
CREATE TABLE daa_links (from_kind TEXT, from_id INTEGER, to_kind TEXT, to_id INTEGER, rel TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (from_kind, from_id, to_kind, to_id, rel));
CREATE TABLE daa_query_log (query_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, conversation_id INTEGER, env_code TEXT, db_code TEXT,
  sql_text TEXT, status TEXT, error_text TEXT, row_count INTEGER, truncated TEXT, elapsed_ms INTEGER, purpose TEXT, kind TEXT, dataset_name TEXT,
  fingerprint TEXT, pinned TEXT DEFAULT 'N', executed_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE daa_decisions (decision_id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT, user_id INTEGER, conversation_id INTEGER, env_code TEXT, db_code TEXT,
  k TEXT, v TEXT, source TEXT, message_id INTEGER, active TEXT DEFAULT 'Y', created_at TEXT DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now')), replaced_by INTEGER);
CREATE TABLE daa_user_memory (user_id INTEGER, kind TEXT, k TEXT, uses INTEGER DEFAULT 1, conversations TEXT DEFAULT '',
  first_seen TEXT DEFAULT CURRENT_TIMESTAMP, last_used TEXT DEFAULT CURRENT_TIMESTAMP, muted TEXT DEFAULT 'N', PRIMARY KEY (user_id, kind, k));
CREATE TABLE daa_memory_terms (user_id INTEGER, term TEXT, conversation_id INTEGER, weight REAL DEFAULT 1, last_at TEXT DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id, term, conversation_id));
CREATE TABLE daa_knowledge (env_code TEXT, db_code TEXT, kind TEXT, k TEXT, payload TEXT, uses INTEGER DEFAULT 1,
  first_seen TEXT DEFAULT CURRENT_TIMESTAMP, last_used TEXT DEFAULT CURRENT_TIMESTAMP, last_query_id INTEGER, PRIMARY KEY (env_code, db_code, kind, k));
CREATE TABLE daa_files (file_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, conversation_id INTEGER, message_id INTEGER, env_code TEXT, db_code TEXT, file_name TEXT, kind TEXT,
  size_bytes INTEGER DEFAULT 0, storage_path TEXT, report_id INTEGER, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE daa_documents (doc_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, conversation_id INTEGER, message_id INTEGER, file_name TEXT, mime_type TEXT, size_bytes INTEGER DEFAULT 0,
  storage_path TEXT, text_chars INTEGER DEFAULT 0, extract_status TEXT DEFAULT 'READY', created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE daa_reports (report_id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id INTEGER, user_id INTEGER, title TEXT);
"""

_FETCH = re.compile(r"\bFETCH\s+FIRST\s+(:?\w+)\s+ROWS?\s+ONLY\b", re.I)
_ROWNUM = re.compile(r"^\s*SELECT\s+(.*?)\s+FROM\s+\((SELECT .*?ORDER BY .*?)\)\s+WHERE\s+ROWNUM\s*=\s*1\s*$", re.I | re.S)
_LOB = re.compile(r"DBMS_LOB\.SUBSTR\(\s*([\w.]+)\s*,\s*(\d+)\s*,\s*1\s*\)", re.I)


def translate(sql: str) -> str:
    s = sql
    m = _ROWNUM.match(s)
    if m:
        s = f"{m.group(2)} LIMIT 1"
    s = _FETCH.sub(lambda mm: f"LIMIT {mm.group(1)}", s)
    s = re.sub(r"\bSYSTIMESTAMP\s*-\s*:(\w+)", r"datetime('now', '-' || :\1 || ' days')", s, flags=re.I)
    s = re.sub(r"\bSYSTIMESTAMP\b", "CURRENT_TIMESTAMP", s, flags=re.I)
    s = re.sub(r"\bNVL\(", "COALESCE(", s, flags=re.I)
    s = _LOB.sub(lambda mm: f"SUBSTR({mm.group(1)}, 1, {mm.group(2)})", s)
    return s


class Sandbox:
    def __init__(self) -> None:
        self.conn = sqlite3.connect(":memory:", check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")      # v7.5: Oracle enforces the foreign keys; the sandbox must too
        self.conn.executescript(DDL)
        self.statements: List[str] = []

    @contextmanager
    def app_conn(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    # the four db helpers, same signatures. v7.4.2: every statement goes through db.check_binds(strict=True) first, so
    # the sandbox refuses what Oracle refuses -- reserved-word bind names, bool values, params/placeholders that do not
    # match -- instead of letting SQLite's leniency hide them.
    def fetch_all(self, conn: sqlite3.Connection, sql: str, params: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        self.statements.append(sql)
        db.check_binds(sql, params or {}, strict=True)
        cur = conn.execute(translate(sql), params or {})
        return [{k.lower(): v for k, v in dict(r).items()} for r in cur.fetchall()]

    def fetch_one(self, conn: sqlite3.Connection, sql: str, params: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        rows = self.fetch_all(conn, sql, params)
        return rows[0] if rows else None

    def execute(self, conn: sqlite3.Connection, sql: str, params: Optional[Dict[str, Any]] = None) -> int:
        self.statements.append(sql)
        db.check_binds(sql, params or {}, strict=True)
        cur = conn.execute(translate(sql), params or {})
        return cur.rowcount

    def insert_returning_id(self, conn: sqlite3.Connection, sql: str, params: Dict[str, Any], id_col: str) -> int:
        self.statements.append(sql)
        db.check_binds(sql, params, strict=True)
        cur = conn.execute(translate(sql), params)
        return int(cur.lastrowid)

    def install(self, monkeypatch) -> "Sandbox":
        monkeypatch.setattr(db, "app_conn", self.app_conn)
        monkeypatch.setattr(db, "fetch_all", self.fetch_all)
        monkeypatch.setattr(db, "fetch_one", self.fetch_one)
        monkeypatch.setattr(db, "execute", self.execute)
        monkeypatch.setattr(db, "insert_returning_id", self.insert_returning_id)
        return self

    # convenience
    def user(self, user_id: int = 1, email: str = "a@spectrum.com", name: str = "A", role: str = "ANALYST") -> int:
        self.conn.execute("INSERT OR IGNORE INTO daa_users (user_id, email, display_name, role) VALUES (?, ?, ?, ?)", (user_id, email, name, role))
        return user_id

    def conversation(self, user_id: int, env: str = "UAT", dbc: str = "EDW", title: str = "", session: Optional[str] = None) -> int:
        cur = self.conn.execute("INSERT INTO daa_conversations (user_id, env_code, db_code, title, claude_session_id) VALUES (?, ?, ?, ?, ?)",
                                (user_id, env, dbc, title, session))
        return int(cur.lastrowid)

    def message(self, conversation_id: int, user_id: int, role: str, content: str, brief: Optional[str] = None, env: str = "UAT", dbc: str = "EDW") -> int:
        cur = self.conn.execute("INSERT INTO daa_messages (conversation_id, user_id, role, content, brief, env_code, db_code) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                (conversation_id, user_id, role, content, brief, env, dbc))
        return int(cur.lastrowid)

    def query(self, user_id: int, conversation_id: int, sql: str, status: str = "OK", rows: int = 10, truncated: str = "N", kind: str = "QUERY", dataset: Optional[str] = None,
              env: str = "UAT", dbc: str = "EDW") -> int:
        cur = self.conn.execute("INSERT INTO daa_query_log (user_id, conversation_id, env_code, db_code, sql_text, status, row_count, truncated, kind, dataset_name) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                (user_id, conversation_id, env, dbc, sql, status, rows, truncated, kind, dataset))
        return int(cur.lastrowid)

    def count(self, table: str, where: str = "1=1", params: tuple = ()) -> int:
        return int(self.conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", params).fetchone()[0])
