"""
v7.5: file lifecycle on the server, run from a request -- never from a scheduler.

The product keeps three kinds of working files per person under the upload / user directories:

  uploads/u<id>/c<conv>/q/<query_id>.json   one file per query result (rows for the query card, the critics, reuse)
  uploads/u<id>/c<conv>/ds/*.parquet         working datasets (already purged by datasets.purge_stale)
  users/u<id>/projects/*/<session>.jsonl     Claude Code's own transcripts, one per agent session

Before v7.5 the query results never expired and transcripts of failed or critic runs were never removed, so the
disk grew with every question. Now `on_run_start(user_id)` runs when a person asks a question -- at most once an hour
per person per worker -- and removes:

  - query result files older than settings.query_result_keep_days (the answer keeps its figures; the query card then
    shows the SQL without rows, the critics only ever read the current turn's files, and reuse looks back 10 minutes)
  - transcripts that no conversation of the person references any more (older than a day, so a session that is
    being created right now is never touched)
  - stale working datasets (the hourly purger thread is gone: nothing runs when nobody is asking)
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Dict, Optional, Set

from . import db
from .config import get_config

log = logging.getLogger("daa.housekeeping")

_last_run: Dict[int, float] = {}
_lock = threading.Lock()
THROTTLE_SEC = 3600
TRANSCRIPT_GRACE_SEC = 86400


def purge_query_results(user_id: int, now: Optional[float] = None, keep_days: Optional[int] = None) -> int:
    """Delete this person's per-query result files older than keep_days."""
    s = get_config().settings
    days = int(keep_days if keep_days is not None else getattr(s, "query_result_keep_days", 14))
    if days <= 0:
        return 0
    cutoff = (now or time.time()) - days * 86400
    root = get_config().uploads_dir / f"u{user_id}"
    removed = 0
    if not root.is_dir():
        return 0
    for p in root.glob("c*/q/*.json"):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
                removed += 1
        except OSError:
            pass
    return removed


def referenced_sessions(user_id: int) -> Optional[Set[str]]:
    """The session ids the person's conversations still point at. None when the database could not be read (then
    nothing is deleted: a missing answer is worse than a stale file)."""
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT claude_session_id FROM daa_conversations WHERE user_id = :u AND claude_session_id IS NOT NULL", {"u": user_id})
        return {str(r["claude_session_id"]) for r in rows if r.get("claude_session_id")}
    except Exception as exc:  # noqa: BLE001
        log.info("sessions not read for housekeeping: %s", exc)
        return None


def purge_orphan_transcripts(user_id: int, now: Optional[float] = None, grace_sec: int = TRANSCRIPT_GRACE_SEC) -> int:
    """Delete transcripts under users/u<id>/projects that no conversation references and that are older than the grace."""
    live = referenced_sessions(user_id)
    if live is None:
        return 0
    base = get_config().users_dir / f"u{user_id}" / "projects"
    if not base.is_dir():
        return 0
    cutoff = (now or time.time()) - grace_sec
    removed = 0
    for p in base.glob("*/*.jsonl"):
        try:
            if p.stem in live or p.stat().st_mtime >= cutoff:
                continue
            p.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def on_run_start(user_id: int, now: Optional[float] = None, force: bool = False) -> Dict[str, int]:
    """Called when a question starts. Throttled to once an hour per person per worker. Returns what was removed."""
    t = now or time.time()
    with _lock:
        if not force and t - _last_run.get(user_id, 0.0) < THROTTLE_SEC:
            return {}
        _last_run[user_id] = t
    out = {"query_results": 0, "transcripts": 0, "datasets": 0}
    try:
        out["query_results"] = purge_query_results(user_id, now=t)
    except Exception as exc:  # noqa: BLE001
        log.info("query result purge failed: %s", exc)
    try:
        out["transcripts"] = purge_orphan_transcripts(user_id, now=t)
    except Exception as exc:  # noqa: BLE001
        log.info("transcript purge failed: %s", exc)
    try:
        from . import datasets
        out["datasets"] = datasets.purge_stale(now=t)
    except Exception as exc:  # noqa: BLE001
        log.info("dataset purge failed: %s", exc)
    if any(out.values()):
        log.info("housekeeping for user %s: %s", user_id, out)
    return out


def usage(user_id: Optional[int] = None) -> Dict[str, Dict[str, int]]:
    """Bytes and files per kind (the admin's disk view): query results, datasets, generated files, transcripts."""
    cfg = get_config()
    out: Dict[str, Dict[str, int]] = {}

    def add(kind: str, paths) -> None:
        n = b = 0
        for p in paths:
            try:
                b += p.stat().st_size; n += 1
            except OSError:
                pass
        out[kind] = {"files": n, "bytes": b}
    u = f"u{user_id}" if user_id is not None else "u*"
    add("query_results", (cfg.uploads_dir).glob(f"{u}/c*/q/*.json"))
    add("datasets", (cfg.uploads_dir).glob(f"{u}/c*/ds/*"))
    add("uploads", (p for p in (cfg.uploads_dir).glob(f"{u}/c*/*") if p.is_file()))
    add("transcripts", (cfg.users_dir).glob(f"{u}/projects/*/*.jsonl"))
    return out
