"""Housekeeping: keeps what the app stores bounded. Runs ~2 minutes after start, then every SO_HOUSEKEEPING_HOURS (24).

What it trims (every limit is an environment variable; days unless stated):

  SO_RETAIN_AUDIT_DAYS          365   audit trail (so_audit)
  SO_RETAIN_QUERY_LOG_DAYS       90   query log (so_query_log: SQL text, Jira reads)
  SO_RETAIN_CONVERSATION_DAYS   180   Insight Agent chats not touched for this long (and their messages);
                                      chats a person deleted are removed after 1 day
  SO_RETAIN_REPORT_DAYS          30   generated reports: rows and the PDF / Excel files; stray files too
  SO_RETAIN_INCIDENT_DAYS       365   CLOSED incidents with their timeline and actions (open ones are never touched)
  SO_RETAIN_LLM_USAGE_DAYS      400   Claude usage rows (the monthly budget needs only the current month)
  SO_RETAIN_JOURNAL_HOURS        24   run journals used to re-attach to a live run
  SO_LOG_MAX_MB                  50   logs/so.out is rotated (copy, then truncate) past this size; SO_LOG_KEEP (3) copies kept

Already bounded elsewhere (unchanged): Studio app.log / audit.log rotate by size; the Studio activity log keeps
COX_EH_ACTIVITY_RETENTION_DAYS (90); expired session revocations; the Claude reuse cache (7 days); DQ sample jobs (1 h);
the Data Analysis Agent engine's own query results (14 days) and transcripts.

After deleting, the SQLite write-ahead log is checkpointed and the file is compacted (VACUUM) when more than 20% of it
is free space, so the file on disk shrinks too. Only one process runs it at a time (file lock). Every run is audited.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

from . import store

log = logging.getLogger("spectrum.housekeeping")
DAY = 86400.0
_thread: Optional[threading.Thread] = None
_stop = threading.Event()


def _num(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name, default)))
    except ValueError:
        return default


def settings() -> Dict[str, Any]:
    return {
        "audit_days": _num("SO_RETAIN_AUDIT_DAYS", 365), "query_log_days": _num("SO_RETAIN_QUERY_LOG_DAYS", 90),
        "conversation_days": _num("SO_RETAIN_CONVERSATION_DAYS", 180), "report_days": _num("SO_RETAIN_REPORT_DAYS", 30),
        "incident_days": _num("SO_RETAIN_INCIDENT_DAYS", 365), "llm_usage_days": _num("SO_RETAIN_LLM_USAGE_DAYS", 400),
        "journal_hours": _num("SO_RETAIN_JOURNAL_HOURS", 24), "log_max_mb": _num("SO_LOG_MAX_MB", 50), "log_keep": int(_num("SO_LOG_KEEP", 3)),
        "every_hours": _num("SO_HOUSEKEEPING_HOURS", 24),
    }


def _logs_dir() -> Path:
    return Path(os.environ.get("SO_LOGS_DIR") or Path(__file__).resolve().parents[3] / "logs")


def _dir_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.exists() else 0


def sizes() -> Dict[str, int]:
    d = store.data_dir()
    db = d / "spectrum_one.db"
    out = _logs_dir() / "so.out"
    return {"database_bytes": sum((Path(str(db) + s).stat().st_size if Path(str(db) + s).exists() else 0) for s in ("", "-wal", "-shm")),
            "reports_bytes": _dir_size(d / "reports"), "journals_bytes": _dir_size(d / "copilot"),
            "server_log_bytes": out.stat().st_size if out.exists() else 0, "data_dir_bytes": _dir_size(d)}


def _rotate_log(path: Path, max_mb: float, keep: int) -> bool:
    """copytruncate: works while the server keeps writing, because bin/so opens the log in append mode."""
    if not path.exists() or max_mb <= 0 or path.stat().st_size < max_mb * 1024 * 1024:
        return False
    for i in range(keep - 1, 0, -1):
        older = path.with_name(f"{path.name}.{i}")
        if older.exists():
            older.replace(path.with_name(f"{path.name}.{i + 1}"))
    if keep > 0:
        shutil.copyfile(path, path.with_name(f"{path.name}.1"))
    with open(path, "r+b") as f:
        f.truncate(0)
    return True


def run(now: Optional[float] = None, actor: str = "system:housekeeping") -> Dict[str, Any]:
    """One pass. Returns what was removed; also saved to <data>/housekeeping.json for the System health page."""
    s = settings()
    now = now or time.time()
    d = store.data_dir()
    lock = d / ".housekeeping.lock"
    fh = open(lock, "w")
    try:
        import fcntl
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {"skipped": "another process is running housekeeping"}
    except ImportError:          # not on POSIX: run without the cross-process lock
        pass
    try:
        t0 = time.time()
        before = sizes()
        removed: Dict[str, int] = {}
        cut = lambda days: now - days * DAY   # noqa: E731

        removed["audit"] = store.exec_("DELETE FROM so_audit WHERE at < ?", (cut(s["audit_days"]),)) if s["audit_days"] else 0
        removed["query_log"] = store.exec_("DELETE FROM so_query_log WHERE at < ?", (cut(s["query_log_days"]),)) if s["query_log_days"] else 0
        removed["llm_usage"] = store.exec_("DELETE FROM so_llm_usage WHERE at < ?", (cut(s["llm_usage_days"]),)) if s["llm_usage_days"] else 0

        # chats: idle past the limit, or deleted by their owner more than a day ago
        stale = [r["conversation_id"] for r in store.rows(
            "SELECT conversation_id FROM so_conversations WHERE (? > 0 AND updated_at < ?) OR (deleted = 1 AND updated_at < ?)",
            (s["conversation_days"], cut(s["conversation_days"]), cut(1)))]
        removed["conversations"] = removed["messages"] = 0
        for i in range(0, len(stale), 500):
            ids = stale[i:i + 500]
            q = ",".join("?" * len(ids))
            removed["messages"] += store.exec_(f"DELETE FROM so_messages WHERE conversation_id IN ({q})", ids)
            removed["conversations"] += store.exec_(f"DELETE FROM so_conversations WHERE conversation_id IN ({q})", ids)

        # closed incidents only, with their timeline and actions
        closed = [r["incident_id"] for r in store.rows(
            "SELECT incident_id FROM so_incidents WHERE state = 'CLOSED' AND COALESCE(closed_at, updated_at) < ?", (cut(s["incident_days"]),))] if s["incident_days"] else []
        removed["incidents"] = removed["incident_events"] = removed["actions"] = 0
        for i in range(0, len(closed), 500):
            ids = closed[i:i + 500]
            q = ",".join("?" * len(ids))
            removed["incident_events"] += store.exec_(f"DELETE FROM so_incident_events WHERE incident_id IN ({q})", ids)
            removed["actions"] += store.exec_(f"DELETE FROM so_actions WHERE incident_id IN ({q})", ids)
            removed["incidents"] += store.exec_(f"DELETE FROM so_incidents WHERE incident_id IN ({q})", ids)

        # reports: rows and files past the limit, plus stray files nobody references
        removed["reports"] = removed["report_files"] = 0
        if s["report_days"]:
            for r in store.rows("SELECT report_id, path FROM so_reports WHERE created_at < ?", (cut(s["report_days"]),)):
                p = Path(r["path"] or "")
                if p.is_file() and d in p.resolve().parents:
                    p.unlink(missing_ok=True)
                    removed["report_files"] += 1
                removed["reports"] += store.exec_("DELETE FROM so_reports WHERE report_id = ?", (r["report_id"],))
            known = {str(Path(r["path"]).resolve()) for r in store.rows("SELECT path FROM so_reports WHERE path IS NOT NULL")}
            for f in (d / "reports").rglob("*") if (d / "reports").exists() else []:
                if f.is_file() and str(f.resolve()) not in known and f.stat().st_mtime < cut(s["report_days"]):
                    f.unlink(missing_ok=True)
                    removed["report_files"] += 1

        # run journals (re-attach to a live run); a journal untouched for a day belongs to a finished run
        removed["journals"] = 0
        jdir = d / "copilot"
        if jdir.exists() and s["journal_hours"]:
            for f in jdir.rglob("runs/*"):
                if f.is_file() and f.stat().st_mtime < now - s["journal_hours"] * 3600:
                    f.unlink(missing_ok=True)
                    removed["journals"] += 1

        rotated = _rotate_log(_logs_dir() / "so.out", s["log_max_mb"], s["log_keep"])

        # give the space back: checkpoint the WAL; compact when more than 20% of the file is free pages
        compacted = False
        with store.conn() as c:
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            pages = c.execute("PRAGMA page_count").fetchone()[0]
            free = c.execute("PRAGMA freelist_count").fetchone()[0]
            if pages and free / pages > 0.2:
                c.execute("VACUUM")
                compacted = True

        after = sizes()
        result = {"at": now, "elapsed_ms": int((time.time() - t0) * 1000), "removed": removed, "log_rotated": rotated, "db_compacted": compacted,
                  "before": before, "after": after, "settings": s}
        (d / "housekeeping.json").write_text(json.dumps(result, indent=1))
        store.audit("system", "HOUSEKEEPING", actor=actor, detail={"removed": {k: v for k, v in removed.items() if v}, "log_rotated": rotated,
                                                                       "db_compacted": compacted, "freed_bytes": max(0, before["data_dir_bytes"] - after["data_dir_bytes"])})
        if any(removed.values()) or rotated or compacted:
            log.info("housekeeping: removed %s, log rotated=%s, compacted=%s", {k: v for k, v in removed.items() if v}, rotated, compacted)
        return result
    finally:
        fh.close()


def last_run() -> Optional[Dict[str, Any]]:
    p = store.data_dir() / "housekeeping.json"
    try:
        return json.loads(p.read_text()) if p.exists() else None
    except (OSError, ValueError):
        return None


def start_background(first_delay_sec: float = 120.0) -> None:
    """Daily loop in a daemon thread; errors are logged, never fatal."""
    global _thread
    if _thread and _thread.is_alive() or os.environ.get("SO_HOUSEKEEPING", "1") == "0":
        return
    _stop.clear()

    def loop():
        if _stop.wait(first_delay_sec):
            return
        while True:
            try:
                run()
            except Exception:  # noqa: BLE001
                log.exception("housekeeping failed")
            if _stop.wait(max(1.0, settings()["every_hours"]) * 3600):
                return

    _thread = threading.Thread(target=loop, name="so-housekeeping", daemon=True)
    _thread.start()


def stop_background() -> None:
    _stop.set()
