"""A fair queue for Claude runs. Everyone connects their own Claude seat, so Claude's limits are per person; what is shared is this server, so the cap is sized by memory (about 300 MB per run), not by seats. Each run is a child process and holds a worker thread for up to several minutes, so with 200 people on the
server an unbounded start would mean 200 processes. At most SO_CLAUDE_MAX_RUNS run at once (default 12), one per person; the rest wait in order
(the chat shows the position) for up to SO_CLAUDE_QUEUE_SEC (default 150) and are then asked to retry. Cancelling while queued leaves the queue."""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable, Dict, Iterator, List

_LOCK = threading.Condition()
_RUNNING: List[str] = []          # actors with a run in progress (one entry per run)
_QUEUE: List[object] = []         # tickets in arrival order


def limits() -> Dict[str, int]:
    return {"max_runs": max(1, int(os.environ.get("SO_CLAUDE_MAX_RUNS") or 12)), "queue_sec": max(5, int(os.environ.get("SO_CLAUDE_QUEUE_SEC") or 150))}


def snapshot() -> Dict[str, int]:
    with _LOCK:
        return {"running": len(_RUNNING), "queued": len(_QUEUE), **limits()}


def gated(actor: str, inner: Callable[[], Iterator[Dict[str, Any]]], cancelled: Callable[[], bool]) -> Iterator[Dict[str, Any]]:
    lim = limits()
    ticket = object()
    deadline = time.time() + lim["queue_sec"]
    announced = -1
    with _LOCK:
        if actor in _RUNNING:
            yield {"type": "error", "text": "You already have an analysis running. Wait for it to finish or stop it first.", "code": "already_running"}
            return
        _QUEUE.append(ticket)
    got = False
    try:
        while True:
            with _LOCK:
                pos = _QUEUE.index(ticket)
                if pos == 0 and len(_RUNNING) < lim["max_runs"]:
                    _QUEUE.pop(0)
                    _RUNNING.append(actor)
                    got = True
                    break
            if cancelled():
                yield {"type": "cancelled"}
                return
            if time.time() > deadline:
                yield {"type": "error", "text": "All analysis slots are busy right now. Try again in a minute.", "code": "busy"}
                return
            if pos != announced:
                announced = pos
                yield {"type": "status", "text": f"Waiting for a free analysis slot ({pos + 1} in line)" if pos else "Waiting for a free analysis slot"}
            with _LOCK:
                _LOCK.wait(timeout=1.0)
        yield from inner()
    finally:
        with _LOCK:
            if got:
                try:
                    _RUNNING.remove(actor)
                except ValueError:
                    pass
            elif ticket in _QUEUE:
                _QUEUE.remove(ticket)
            _LOCK.notify_all()
