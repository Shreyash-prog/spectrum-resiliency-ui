"""Run traces as JSONL, and the counters the scorecard reads.

  count(name, n)             in-process counters: injection_flags, redaction_hits, pii_masked_columns, repair_attempts, repair_accepted, citations_unknown, guard_blocks
  audit_note(actor, a, d)    one audit row, best effort (never raises, never carries a secret: callers pass labels and counts)
  write(record)              one line per run under <state>/traces/YYYY-MM-DD.jsonl, rotated by day, old files pruned
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict

_LOCK = threading.Lock()
_COUNTS: Counter = Counter()
KEEP_DAYS = int(os.environ.get("SO_TRACE_KEEP_DAYS") or 30)


def count(name: str, n: int = 1) -> None:
    with _LOCK:
        _COUNTS[name] += int(n)


def counters() -> Dict[str, int]:
    with _LOCK:
        return dict(_COUNTS)


def reset() -> None:
    with _LOCK:
        _COUNTS.clear()


def repair_acceptance() -> float:
    c = counters()
    return round(c.get("repair_accepted", 0) / c["repair_attempts"], 3) if c.get("repair_attempts") else 0.0


def audit_note(actor: str, action: str, details: str) -> None:
    try:
        from .. import auth_db
        auth_db.audit(actor or None, action, details=details[:500])
    except Exception:                                                  # noqa: BLE001
        pass


def _dir() -> Path:
    from ..services.field_registry import state_dir
    d = state_dir() / "traces"
    d.mkdir(parents=True, exist_ok=True)
    return d


def write(record: Dict[str, Any]) -> None:
    """Never raises. Secrets are not expected in a record (ids, counts, labels); strings are cut to 300 characters regardless."""
    try:
        try:
            from . import skills
            record = {"skill_version": skills.version(), **record}
        except Exception:                                              # noqa: BLE001
            pass
        rec = {"t": round(time.time(), 3), **{k: (v[:300] if isinstance(v, str) else v) for k, v in record.items()}, "counters": counters()}
        d = _dir()
        f = d / (time.strftime("%Y-%m-%d") + ".jsonl")
        with _LOCK, f.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        cutoff = time.time() - KEEP_DAYS * 86400
        for old in d.glob("*.jsonl"):
            if old.stat().st_mtime < cutoff:
                old.unlink(missing_ok=True)
    except Exception:                                                  # noqa: BLE001
        pass
