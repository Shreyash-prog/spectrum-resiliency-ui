"""
Detached question runs.

A question used to run inside the HTTP response that streamed it: close the tab, drop the Wi-Fi, let the laptop
sleep, and the run died with the connection. Now a run is owned by a background thread and the browser merely
*attaches* to it:

  start(...)            -> starts the thread, returns the Run; one run per conversation at a time
  attach(run, from_seq) -> yields the events already produced (replay) and then new ones until the run ends;
                           any number of clients can attach, any number of times
  current(conversation) -> the live run for a conversation, if any (the UI asks on load / reconnect)

Events get a sequence number and are kept in memory and appended to <users_dir>/u<user>/runs/c<conv>.jsonl, with
a small c<conv>.meta.json beside it (run id, question, done flag; its mtime is the heartbeat). The journal makes
runs visible across uvicorn workers: a worker that does not own the run answers status and stream requests from
the files (`file_status`, `file_attach`), and `start` refuses a second run for a conversation whose journal shows a
live run elsewhere. Finished runs stay attachable for a while, then are dropped (their messages are in the
database anyway).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

from .config import get_config

log = logging.getLogger("daa.runs")

KEEP_FINISHED_SEC = 20 * 60
MAX_EVENTS_IN_MEMORY = 20_000
HEARTBEAT_EVERY_SEC = 5.0


from subprocess import TimeoutExpired as _TimeoutExpired  # noqa: E402


def plain_error(exc: BaseException) -> str:
    """One plain sentence for a run that failed inside the server: what happened and what to do, never a raw exception name."""
    if isinstance(exc, FileNotFoundError):
        return "The run stopped because a working folder on the server was missing. What was found so far is kept; ask again to finish (the folder is recreated)."
    if isinstance(exc, PermissionError):
        return "The run stopped because the server could not write to its working folder. What was found so far is kept; tell your administrator, then ask again."
    if isinstance(exc, MemoryError):
        return "The run stopped because the server ran out of memory. What was found so far is kept; ask again with a narrower question."
    if isinstance(exc, (TimeoutError, _TimeoutExpired)):
        return "The run stopped because a step took too long to answer. What was found so far is kept; ask again to finish."
    if isinstance(exc, OSError):
        return "The run stopped because of a file or network problem on the server. What was found so far is kept; ask again to finish."
    return "The run stopped because of an unexpected problem on the server. What was found so far is kept; ask again to finish, and tell your administrator if it happens again (the server log has the details)."


def _run_dir(user_id: int) -> Path:
    return get_config().users_dir / f"u{user_id}" / "runs"


def _stale_after() -> float:
    try:
        return float(get_config().settings.idle_timeout_sec) + 180.0
    except Exception:  # noqa: BLE001
        return 1080.0


class Run:
    def __init__(self, run_id: str, user_id: int, conversation_id: int, question: str) -> None:
        self.run_id = run_id
        self.user_id = user_id
        self.conversation_id = conversation_id
        self.question = question
        self.started_at = time.time()
        self.finished_at: Optional[float] = None
        self.events: List[Dict[str, Any]] = []
        self.cond = threading.Condition()
        self.done = False
        self.error: Optional[str] = None
        self._file: Optional[Path] = None
        self._meta: Optional[Path] = None
        self._last_beat = 0.0
        try:
            d = _run_dir(user_id)
            d.mkdir(parents=True, exist_ok=True, mode=0o700)
            self._file = d / f"c{conversation_id}.jsonl"
            self._file.write_text("")
            os.chmod(self._file, 0o600)
            self._meta = d / f"c{conversation_id}.meta.json"
            self._write_meta()
        except Exception as exc:  # noqa: BLE001
            log.warning("run journal not writable: %s", exc)
            self._file = None
            self._meta = None

    def _write_meta(self) -> None:
        if self._meta is None:
            return
        try:
            tmp = self._meta.with_suffix(".tmp")
            tmp.write_text(json.dumps({"run_id": self.run_id, "user_id": self.user_id, "conversation_id": self.conversation_id,
                                       "question": self.question[:200], "started_at": self.started_at, "done": self.done,
                                       "finished_at": self.finished_at, "error": self.error, "pid": os.getpid()}))
            os.chmod(tmp, 0o600)
            os.replace(tmp, self._meta)
            self._last_beat = time.time()
        except OSError:
            pass

    def push(self, event: Dict[str, Any], finish: bool = False, error: Optional[str] = None) -> None:
        """Append an event (and, with finish=True, mark the run done in the same critical section, so an attached
        client never sees 'done' without the final event)."""
        with self.cond:
            # v7.5: a ping is not journaled, so it must not take a sequence number either -- with two uvicorn workers a
            # client re-attaching through the journal counted lines while the owner counted pings, and events were
            # skipped or replayed. A ping now carries the last real seq.
            if event.get("type") == "ping":
                ev = {**event, "seq": len(self.events)}
                self.cond.notify_all()
                return
            seq = len(self.events) + 1
            ev = {**event, "seq": seq}
            if len(self.events) < MAX_EVENTS_IN_MEMORY:
                self.events.append(ev)
            # journal first (inside the lock, in sequence order), so anyone woken by the notify -- or another
            # worker tailing the file -- never sees the run finished without its last event on disk
            if self._file is not None and event.get("type") != "ping":
                try:
                    with open(self._file, "a", encoding="utf-8") as fh:
                        fh.write(json.dumps(ev, default=str, ensure_ascii=False) + "\n")
                except OSError:
                    pass
            if finish:
                self.done = True
                self.error = error
                self.finished_at = time.time()
                self._write_meta()
            self.cond.notify_all()
        if not finish and time.time() - self._last_beat > HEARTBEAT_EVERY_SEC:
            self._write_meta()

    def finish(self, error: Optional[str] = None) -> None:
        with self.cond:
            self.done = True
            self.error = error
            self.finished_at = time.time()
            self.cond.notify_all()
        self._write_meta()

    @property
    def seq(self) -> int:
        return len(self.events)

    def status(self) -> Dict[str, Any]:
        return {"run_id": self.run_id, "conversation_id": self.conversation_id, "running": not self.done, "seq": self.seq,
                "started_at": self.started_at, "elapsed_sec": round((self.finished_at or time.time()) - self.started_at),
                "question": self.question[:200], "error": self.error}


class RunManager:
    def __init__(self) -> None:
        self._runs: Dict[int, Run] = {}          # conversation_id -> run
        self._lock = threading.Lock()

    # ---- in-process runs ------------------------------------------------------
    def current(self, conversation_id: int) -> Optional[Run]:
        with self._lock:
            self._sweep()
            return self._runs.get(conversation_id)

    def running_for_user(self, user_id: int) -> List[Dict[str, Any]]:
        """Live runs of a user: this process's plus those journaled by other workers."""
        with self._lock:
            self._sweep()
            mine = {r.conversation_id: r.status() for r in self._runs.values() if r.user_id == user_id and not r.done}
        for st in self.file_running_for_user(user_id):
            mine.setdefault(st["conversation_id"], st)
        return list(mine.values())

    def start(self, user_id: int, conversation_id: int, question: str, factory: Callable[[], Iterator[Dict[str, Any]]]) -> Run:
        import uuid
        with self._lock:
            self._sweep()
            cur = self._runs.get(conversation_id)
            if cur and not cur.done:
                raise RunBusy("A question is already running in this conversation; wait for it or press Stop.")
            other = self.file_status(user_id, conversation_id)
            if other and other.get("running") and other.get("pid") != os.getpid():
                raise RunBusy("A question is already running in this conversation; wait for it or press Stop.")
            run = Run(uuid.uuid4().hex[:12], user_id, conversation_id, question)
            self._runs[conversation_id] = run
        try:                                                   # v7.2: journals of runs no longer attachable are deleted (the trace is in the DB)
            from . import harness
            keep = max(KEEP_FINISHED_SEC, int(getattr(get_config().settings, "journal_keep_sec", 1800)))
            harness.purge_journals(user_id, keep)
        except Exception as exc:  # noqa: BLE001
            log.info("journal purge skipped: %s", exc)
        try:                                                   # v7.5: query results, orphan transcripts and stale datasets, once an hour per person
            from . import housekeeping
            housekeeping.on_run_start(user_id)
        except Exception as exc:  # noqa: BLE001
            log.info("housekeeping skipped: %s", exc)

        def work() -> None:
            try:
                for event in factory():
                    run.push(event)
            except Exception as exc:  # noqa: BLE001
                log.exception("run %s failed", run.run_id)
                # plain words, never a raw exception name; `terminal` tells the page the run is over (no `end` follows an error)
                run.push({"type": "error", "text": plain_error(exc), "terminal": True}, finish=True, error=str(exc))
                return
            run.push({"type": "end"}, finish=True)
        threading.Thread(target=work, name=f"run-{run.run_id}", daemon=True).start()
        return run

    def attach(self, run: Run, from_seq: int = 0, keepalive_sec: float = 15.0) -> Iterator[Dict[str, Any]]:
        """Replay events after from_seq, then follow the run live. Yields {"type": "ping"} while waiting."""
        pos = max(0, int(from_seq))
        while True:
            with run.cond:
                if pos < len(run.events):
                    batch = run.events[pos:]
                    pos = len(run.events)
                elif run.done:
                    return
                else:
                    run.cond.wait(timeout=keepalive_sec)
                    if pos < len(run.events):
                        batch = run.events[pos:]
                        pos = len(run.events)
                    elif run.done:
                        return
                    else:
                        batch = [{"type": "ping", "seq": pos, "elapsed_sec": round(time.time() - run.started_at)}]
            for ev in batch:
                yield ev
                if ev.get("type") == "end":
                    return

    def _sweep(self) -> None:
        now = time.time()
        for cid in [c for c, r in self._runs.items() if r.done and r.finished_at and now - r.finished_at > KEEP_FINISHED_SEC]:
            self._runs.pop(cid, None)

    # ---- runs owned by another worker: read the journal ---------------------------
    @staticmethod
    def _read_meta(user_id: int, conversation_id: int) -> Optional[Dict[str, Any]]:
        p = _run_dir(user_id) / f"c{conversation_id}.meta.json"
        try:
            meta = json.loads(p.read_text())
            meta["_mtime"] = p.stat().st_mtime
            return meta
        except (OSError, ValueError):
            return None

    @staticmethod
    def _count_lines(user_id: int, conversation_id: int) -> int:
        p = _run_dir(user_id) / f"c{conversation_id}.jsonl"
        try:
            with open(p, "rb") as fh:
                return sum(1 for _ in fh)
        except OSError:
            return 0

    def file_status(self, user_id: int, conversation_id: int) -> Optional[Dict[str, Any]]:
        """Status from the journal (any worker). A run whose heartbeat stopped is reported as not running."""
        meta = self._read_meta(user_id, conversation_id)
        if not meta:
            return None
        now = time.time()
        running = not meta.get("done") and (now - meta["_mtime"]) < _stale_after()
        if not meta.get("done") and not running:
            meta["error"] = meta.get("error") or "the run stopped without finishing (server restart?)"
        seq = self._count_lines(user_id, conversation_id)
        return {"run_id": meta.get("run_id"), "conversation_id": conversation_id, "running": running, "seq": seq,
                "started_at": meta.get("started_at"), "elapsed_sec": round((meta.get("finished_at") or now) - (meta.get("started_at") or now)),
                "question": meta.get("question", ""), "error": meta.get("error"), "pid": meta.get("pid"),
                "finished_at": meta.get("finished_at"), "attachable": running or bool(meta.get("finished_at") and now - meta["finished_at"] < KEEP_FINISHED_SEC)}

    def file_running_for_user(self, user_id: int) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        try:
            metas = sorted(_run_dir(user_id).glob("c*.meta.json"))
        except OSError:
            return out
        for p in metas:
            try:
                cid = int(p.name[1:].split(".")[0])
            except ValueError:
                continue
            st = self.file_status(user_id, cid)
            if st and st["running"]:
                out.append({k: v for k, v in st.items() if k not in ("pid", "attachable", "finished_at")})
        return out

    def file_attach(self, user_id: int, conversation_id: int, from_seq: int = 0, keepalive_sec: float = 15.0,
                    poll_sec: float = 0.5) -> Iterator[Dict[str, Any]]:
        """Replay and follow a run from its journal (the run lives in another worker)."""
        p = _run_dir(user_id) / f"c{conversation_id}.jsonl"
        pos = max(0, int(from_seq))
        last_sent = time.time()
        started = (self._read_meta(user_id, conversation_id) or {}).get("started_at") or time.time()
        while True:
            lines: List[str] = []
            try:
                with open(p, "r", encoding="utf-8") as fh:
                    for i, line in enumerate(fh, start=1):
                        if i > pos and line.strip():
                            lines.append(line)
            except OSError:
                lines = []
            for line in lines:
                pos += 1
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                last_sent = time.time()
                yield ev
                if ev.get("type") == "end":
                    return
            st = self.file_status(user_id, conversation_id)
            if not st or not st["running"]:
                if st and st.get("error") and not lines:
                    yield {"type": "error", "text": st["error"], "seq": pos}
                return
            if time.time() - last_sent >= keepalive_sec:
                last_sent = time.time()
                yield {"type": "ping", "seq": pos, "elapsed_sec": round(time.time() - started)}
            time.sleep(poll_sec)


class RunBusy(RuntimeError):
    pass


manager = RunManager()
