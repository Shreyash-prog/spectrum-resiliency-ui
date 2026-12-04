"""
Copilot runs = the Data Analysis Agent's detached run manager (daa.runs), reused unchanged:
a run is owned by a background thread, events get sequence numbers, are journaled to
<users_dir>/u<n>/runs/c<conv>.jsonl, and any number of browser tabs can attach / re-attach from a
sequence number (SSE replay). Closing the tab does not stop the run; Stop does.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Dict

from daa import runs as daa_runs

manager = daa_runs.RunManager()
_cancel: Dict[int, threading.Event] = {}
_lock = threading.Lock()


def cancel_flag(conversation_id: int) -> threading.Event:
    with _lock:
        ev = _cancel.get(conversation_id)
        if ev is None or ev.is_set():
            ev = threading.Event()
            _cancel[conversation_id] = ev
        return ev


def cancel(conversation_id: int) -> bool:
    with _lock:
        ev = _cancel.get(conversation_id)
    if ev:
        ev.set()
        return True
    return False


def active_count() -> int:
    with manager._lock:      # noqa: SLF001 - read-only peek for diagnostics
        return sum(1 for r in manager._runs.values() if not r.done)


def journal_dir() -> Path:
    from daa.config import get_config
    return get_config().users_dir
