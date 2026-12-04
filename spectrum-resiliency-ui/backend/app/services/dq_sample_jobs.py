"""
DQ Sample Jobs — async job tracker for long-running sample runs.

Why this exists
---------------
The synchronous `POST /dq-sample` endpoint holds an HTTP connection open
while Oracle works on the sample query. On large tables (60M+ rows)
with PARTITION BY rules, the query can take minutes; the proxy
(nginx/Apache) typically times out at 60s, returning a 502 to the
browser while the backend is still grinding away.

This module replaces "hold the connection open" with a job pattern:

    POST /dq-sample/start    -> returns {job_id} immediately
    GET  /dq-sample/status/{job_id}  -> poll until status in {done, failed}

The actual sample work runs in a daemon thread, writing state to a
small SQLite file. SQLite (instead of an in-memory dict) is required
because uvicorn runs 2+ workers: a /status request can land on a
worker different from the one that started the job, and only a shared
store makes the state visible across processes.

Design constraints honoured (per `see nothing existing impacted`):
- The synchronous `run_dq_on_sample` function and its router endpoint
  are untouched and continue to work for any callers (CLI, tests, or
  consumers that haven't migrated).
- This module only ADDS state; nothing existing reads or writes the
  SQLite file.
- SQLite path is /tmp/cox-eh-dq-jobs.sqlite — survives backend
  restarts only within the same container/VM lifecycle, which is the
  intended behaviour (no stale jobs after a fresh deploy).
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

import contextvars

from .dq_sample import JOB_CALL_TIMEOUT_MS, run_dq_on_sample
from ..utils.logger import get_logger

log = get_logger("dq-sample-jobs")

_DB_PATH = Path("/tmp/cox-eh-dq-jobs.sqlite")
_DB_LOCK = threading.Lock()


def _conn() -> sqlite3.Connection:
    # Per-call connections. SQLite handles concurrent connections fine,
    # and writes are wrapped in _DB_LOCK to avoid SQLITE_BUSY errors.
    return sqlite3.connect(str(_DB_PATH), timeout=10.0)


def _init_db() -> None:
    with _DB_LOCK, _conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                job_id           TEXT PRIMARY KEY,
                status           TEXT NOT NULL,
                created_at       REAL NOT NULL,
                started_at       REAL,
                finished_at      REAL,
                progress_msg     TEXT,
                result_json      TEXT,
                error            TEXT,
                cancel_requested INTEGER DEFAULT 0
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS jobs_created_at ON jobs (created_at)")
        try:                                                           # who started it: a job's status and sample rows are only for its owner
            conn.execute("ALTER TABLE jobs ADD COLUMN owner TEXT")
        except sqlite3.OperationalError:
            pass                                                       # the column exists already
        conn.commit()


_init_db()


# --------------------------------------------------------------------------- writers

def _create_job(job_id: str, owner: Optional[str] = None) -> None:
    with _DB_LOCK, _conn() as conn:
        conn.execute(
            "INSERT INTO jobs (job_id, status, created_at, owner) VALUES (?, 'queued', ?, ?)",
            (job_id, time.time(), (owner or "").strip().lower() or None),
        )
        conn.commit()


def _mark_running(job_id: str, msg: str = "Running sample query against Oracle...") -> None:
    with _DB_LOCK, _conn() as conn:
        conn.execute(
            "UPDATE jobs SET status='running', started_at=?, progress_msg=? WHERE job_id=?",
            (time.time(), msg, job_id),
        )
        conn.commit()


def _mark_done(job_id: str, result: Dict[str, Any]) -> None:
    with _DB_LOCK, _conn() as conn:
        conn.execute(
            "UPDATE jobs SET status='done', finished_at=?, result_json=? WHERE job_id=?",
            (time.time(), json.dumps(result, default=str), job_id),
        )
        conn.commit()


def _mark_failed(job_id: str, error_msg: str) -> None:
    with _DB_LOCK, _conn() as conn:
        conn.execute(
            "UPDATE jobs SET status='failed', finished_at=?, error=? WHERE job_id=?",
            (time.time(), str(error_msg)[:4000], job_id),
        )
        conn.commit()


def _cleanup_old(max_age_seconds: int = 3600) -> None:
    """Delete jobs older than max_age_seconds. Called opportunistically."""
    cutoff = time.time() - max_age_seconds
    try:
        with _DB_LOCK, _conn() as conn:
            conn.execute("DELETE FROM jobs WHERE created_at < ?", (cutoff,))
            conn.commit()
    except Exception:                                            # noqa: BLE001
        # Cleanup is opportunistic -- never let it block real work.
        pass


# --------------------------------------------------------------------------- worker

def _run_in_background(job_id: str, payload: Dict[str, Any], opts: Dict[str, Any]) -> None:
    """Daemon-thread target. Executes the sample synchronously, persists state."""
    try:
        _mark_running(job_id)
        result = run_dq_on_sample(payload, **opts)
        _mark_done(job_id, result)
        log.info("dq-sample job %s completed: %s rows scanned",
                 job_id, result.get("rows_returned"))
    except Exception as exc:                                     # noqa: BLE001
        log.exception("dq-sample job %s failed", job_id)
        _mark_failed(job_id, f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------- public API

def start_job(payload: Dict[str, Any], owner: Optional[str] = None, **opts: Any) -> str:
    """
    Kick off a background sample run. Returns a job_id immediately.
    The caller polls /status/{job_id} until status is done|failed.

    `opts` is forwarded verbatim to `run_dq_on_sample` so any kwargs
    the sync function accepts (window_start, window_end, sample_size,
    connection, date_column, ...) are honoured.
    """
    _cleanup_old()                                                 # housekeeping
    job_id = uuid.uuid4().hex[:12]
    _create_job(job_id, owner)
    opts.setdefault("call_timeout_ms", JOB_CALL_TIMEOUT_MS)
    # dq-sample-hardening-v2: run inside a copy of the request context so the
    # worker thread keeps the caller's env (X-EH-Env ContextVar); a bare
    # Thread starts with an empty context and would use the default env.
    ctx = contextvars.copy_context()
    t = threading.Thread(
        target=ctx.run,
        args=(_run_in_background, job_id, payload, opts),
        name=f"dq-sample-{job_id}",
        daemon=True,
    )
    t.start()
    log.info("dq-sample job %s started", job_id)
    return job_id


def get_status(job_id: str, owner: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """
    Return the current state of a job, or None if not found.
    Shape:
        {
            "job_id":            str,
            "status":            "queued" | "running" | "done" | "failed",
            "created_at":        ISO8601,
            "started_at":        ISO8601 | None,
            "finished_at":       ISO8601 | None,
            "elapsed_seconds":   float,
            "progress_msg":      str | None,
            "result":            dict | None,    # only when status == done
            "error":             str | None,     # only when status == failed
        }
    """
    with _DB_LOCK, _conn() as conn:
        row = conn.execute(
            "SELECT status, created_at, started_at, finished_at, "
            "progress_msg, result_json, error, owner "
            "FROM jobs WHERE job_id=?",
            (job_id,),
        ).fetchone()

    if not row:
        return None

    status, created_at, started_at, finished_at, progress_msg, result_json, error, job_owner = row
    if owner is not None and (job_owner or "") != (owner or "").strip().lower():
        return None                                                    # somebody else's job: the same "not found" as a missing id
    now = time.time()
    # Elapsed = (end or now) - (start or created). Pre-start jobs show
    # tiny queue-time so the UI doesn't flash blank.
    if started_at and finished_at:
        elapsed = finished_at - started_at
    elif started_at:
        elapsed = now - started_at
    else:
        elapsed = now - created_at

    return {
        "job_id":          job_id,
        "status":          status,
        "created_at":      dt.datetime.fromtimestamp(created_at).isoformat(),
        "started_at":      dt.datetime.fromtimestamp(started_at).isoformat() if started_at else None,
        "finished_at":     dt.datetime.fromtimestamp(finished_at).isoformat() if finished_at else None,
        "elapsed_seconds": round(elapsed, 2),
        "progress_msg":    progress_msg,
        "result":          json.loads(result_json) if result_json else None,
        "error":           error,
    }
