"""Long actions as jobs: an id, a start time, named phases with done/total, a heartbeat, a cancel flag, and a replayable event log.

The UI polls `snapshot()` (or follows `events_since()` over SSE); stall state is computed here so the screen and the tests agree.
"""
from __future__ import annotations

import os
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

AMBER_S = 20
RED_S_DEFAULT = 120
_JOBS: Dict[str, "Job"] = {}
# A finished job (and its result) stays available so a person who left the page, or closed the tab, finds it when they come back.
# 48 hours is the retention rule used for every kept file; SO_JOB_KEEP_S can shorten it.
FINISHED_KEEP_S = float(os.environ.get("SO_JOB_KEEP_S", str(48 * 3600)))
_LOCK = threading.Lock()


def stall_state(idle_s: float, red_s: float = RED_S_DEFAULT, amber_s: float = AMBER_S) -> str:
    """ok < amber <= slow < red <= stalled"""
    return "stalled" if idle_s >= red_s else "slow" if idle_s >= amber_s else "ok"


class Cancelled(Exception):
    pass


class TooManyJobs(Exception):
    """The person already has the maximum number of running jobs."""


MAX_EVENTS = 500
MAX_RUNNING_PER_USER = 4
MAX_FINISHED_PER_USER = 50          # a person's oldest finished jobs go first, so memory stays bounded even inside the retention window


class Job:
    def __init__(self, kind: str, owner: str, phases: List[str], red_s: float = RED_S_DEFAULT, meta: Optional[Dict[str, Any]] = None):
        self.meta: Dict[str, Any] = dict(meta or {})          # label and page of the job, shown in the running-job marker
        self.id = "job_" + uuid.uuid4().hex[:12]
        self.kind, self.owner, self.red_s = kind, owner, red_s
        self.started = time.time()
        self.finished: Optional[float] = None
        self._beat = self.started
        self.state = "running"                     # running | done | failed | cancelled
        self.phases = [{"name": p, "done": 0, "total": 0, "state": "pending"} for p in phases]
        self.events: List[Dict[str, Any]] = []     # the most recent MAX_EVENTS; "i" is the absolute index
        self._ev_base = 0                          # absolute index of events[0]
        self._ev_n = 0                             # events ever recorded
        self.result: Any = None
        self.error: Optional[str] = None
        self.partial: List[Any] = []
        self._cancel = threading.Event()
        self._cancel_hooks: List[Callable[[], None]] = []
        self._lock = threading.Lock()

    # ---- worker side
    def beat(self) -> None:
        """Say the work is alive (call it around a long single database call)."""
        self._beat = time.time()

    def event(self, msg: str, **kw: Any) -> None:
        with self._lock:
            self._beat = time.time()
            self.events.append({"i": self._ev_n, "t": self._beat, "msg": msg, **kw})
            self._ev_n += 1
            if len(self.events) > MAX_EVENTS:
                drop = len(self.events) - MAX_EVENTS
                del self.events[:drop]
                self._ev_base += drop

    def phase(self, name: str, done: int = 0, total: int = 0) -> None:
        with self._lock:
            names = [q["name"] for q in self.phases]
            if name in names:
                at = names.index(name)
                for i, p in enumerate(self.phases):
                    if i == at:
                        if p["state"] == "done" and not total:
                            continue                # a finished phase is never reopened by a bare call
                        t = total or p["total"]
                        p.update(done=done, total=t, state="done" if t and done >= t else "running")
                    elif i < at and p["state"] in ("running", "pending"):
                        p["state"] = "done"
        self.event(f"{name} {done}/{total}" if total else name, phase=name, done=done, total=total)

    def check(self) -> None:
        if self._cancel.is_set():
            raise Cancelled()

    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def on_cancel(self, fn: Callable[[], None]) -> None:
        """Register something that stops the work now (e.g. the Oracle connection's cancel()). If cancel was already asked, it runs at once."""
        with self._lock:
            self._cancel_hooks.append(fn)
            already = self._cancel.is_set()
        if already:
            try:
                fn()
            except Exception:                                      # noqa: BLE001
                pass

    def clear_cancel_hooks(self) -> None:
        with self._lock:
            self._cancel_hooks.clear()

    def keep(self, item: Any) -> None:
        self.partial.append(item)

    # ---- caller side
    def cancel(self) -> None:
        with self._lock:
            self._cancel.set()
            hooks = list(self._cancel_hooks)
        for fn in hooks:
            try:
                fn()
            except Exception:                                      # noqa: BLE001
                pass
        self.event("Cancel requested")

    def snapshot(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = now or time.time()
        end = self.finished or now
        idle = 0.0 if self.state != "running" else now - self._beat
        return {"id": self.id, "kind": self.kind, "state": self.state, "elapsed_s": round(end - self.started, 1), "idle_s": round(idle, 1),
                "stall": stall_state(idle, self.red_s) if self.state == "running" else "ok", "phases": self.phases, "error": self.error,
                "partial": len(self.partial), "events": self._ev_n, "label": self.meta.get("label") or self.kind, "path": self.meta.get("path") or ""}

    def events_since(self, i: int = 0) -> List[Dict[str, Any]]:
        with self._lock:
            return self.events[max(0, i - self._ev_base):]


def _purge_locked(now: Optional[float] = None) -> int:
    """Forget finished jobs past the retention window and each person's finished jobs beyond the cap. Caller holds _LOCK. Running jobs are never touched."""
    now = now or time.time()
    gone = [k for k, j in _JOBS.items() if j.finished and now - j.finished > FINISHED_KEEP_S]
    for k in gone:
        _JOBS.pop(k, None)
    by_owner: Dict[str, List["Job"]] = {}
    for j in _JOBS.values():
        if j.finished:
            by_owner.setdefault((j.owner or "").lower(), []).append(j)
    for lst in by_owner.values():
        if len(lst) > MAX_FINISHED_PER_USER:
            for j in sorted(lst, key=lambda x: x.finished or 0)[:len(lst) - MAX_FINISHED_PER_USER]:
                _JOBS.pop(j.id, None)
                gone.append(j.id)
    return len(gone)


def purge() -> int:
    with _LOCK:
        return _purge_locked()


_SWEEPER: Optional[threading.Thread] = None


def _ensure_sweeper() -> None:
    """One daemon timer that purges every few minutes, so finished results are not held for 48 hours just because nobody starts or lists a job."""
    global _SWEEPER
    if _SWEEPER and _SWEEPER.is_alive():
        return

    def loop() -> None:
        while True:
            time.sleep(float(os.environ.get("SO_JOB_SWEEP_S", "300")))
            try:
                purge()
            except Exception:                                      # noqa: BLE001
                pass
    _SWEEPER = threading.Thread(target=loop, daemon=True, name="jobs-sweeper")
    _SWEEPER.start()


def start(kind: str, owner: str, phases: List[str], work: Callable[[Job], Any], red_s: float = RED_S_DEFAULT, meta: Optional[Dict[str, Any]] = None) -> Job:
    job = Job(kind, owner, phases, red_s, meta)
    with _LOCK:
        _purge_locked()
        me = (owner or "").lower()
        if sum(1 for j in _JOBS.values() if (j.owner or "").lower() == me and j.state == "running") >= MAX_RUNNING_PER_USER:
            raise TooManyJobs(f"You already have {MAX_RUNNING_PER_USER} jobs running. Wait for one to finish or cancel it.")
        _JOBS[job.id] = job
    _ensure_sweeper()

    def run() -> None:
        try:
            job.result = work(job)
            job.state = "cancelled" if job.cancelled() else "done"     # work that ignored the flag still ends as cancelled
        except Cancelled:
            job.state = "cancelled"
        except Exception as exc:                                   # noqa: BLE001
            job.state = "cancelled" if job.cancelled() else "failed"
            if job.state == "failed":
                job.error = str(exc)[:300]
        finally:
            job.finished = time.time()
            job.event(f"Job {job.state}")

    threading.Thread(target=run, daemon=True, name=job.id).start()
    return job


def get(job_id: str, owner: Optional[str] = None) -> Optional[Job]:
    with _LOCK:
        _purge_locked()
    j = _JOBS.get(job_id)
    return j if j and (owner is None or (j.owner or "").lower() == (owner or "").lower()) else None


def expected_duration(history_s: List[float]) -> Optional[float]:
    """Median of past runs, only after three of them."""
    if len(history_s) < 3:
        return None
    s = sorted(history_s)
    return s[len(s) // 2]


def list_for(owner: str) -> List[Job]:
    """The person's jobs, newest first: running ones and finished ones still inside the retention window."""
    me = (owner or "").lower()
    with _LOCK:
        _purge_locked()
        mine = [j for j in _JOBS.values() if (j.owner or "").lower() == me]
    return sorted(mine, key=lambda j: j.started, reverse=True)


def dismiss(job_id: str, owner: str) -> bool:
    """Forget a finished job (the person has seen the result). A running job is not removed: cancel it first."""
    j = get(job_id, owner)
    if not j or j.state == "running":
        return False
    with _LOCK:
        _JOBS.pop(job_id, None)
    return True


def forget_all(owner: str) -> Dict[str, int]:
    """Sign-out: cancel everything of this person that is still running and remove ALL their jobs from memory (running ones stop at their next check and
    their result is dropped with them). Other people's jobs are untouched."""
    me = (owner or "").lower()
    with _LOCK:
        mine = [j for j in _JOBS.values() if (j.owner or "").lower() == me]
        for j in mine:
            _JOBS.pop(j.id, None)
    cancelled = 0
    for j in mine:
        if j.state == "running":
            j.cancel()
            cancelled += 1
    return {"cancelled": cancelled, "removed": len(mine) - cancelled}
