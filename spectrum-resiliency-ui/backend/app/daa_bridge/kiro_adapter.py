"""Kiro in the place of `claude -p --output-format stream-json`, for the Data Analysis Agent's runner.

The runner (daa/claude_runner.py) starts ONE process per turn and reads stream-json lines from it: text deltas, tool calls, tool results and a final
`result`. This script is that process when the person's engine is Kiro. It starts `kiro-cli chat --no-interactive` in the person's own Kiro folder
(their login, their credits), and writes the same kind of lines:

  Kiro's standard output             -> text deltas (cleaned of terminal codes, as kiro_cli.stream_chat does)
  the tool server's run log          -> tool_use / tool_result lines. Kiro prints text, not tool events, so the tool server itself records every call
                                        (daa/mcp_server.py, DAA_EVENTS_FILE): the exact input and the exact text the model was given.
  exit                               -> a `result` line (success, the tool-call limit, or the error in plain words) and a small status file the web
                                        server reads to decide whether the lighter Kiro path should answer instead.

It imports nothing from the application (standard library only), gets no secret (the tool server's environment is in the private mcp.json Kiro
reads, exactly as on the lighter Kiro path) and removes the mcp.json, the run log and its own job file when it ends. SIGTERM (Stop, a time limit)
stops Kiro's whole process group.

    python kiro_adapter.py --job <job.json> -p [prompt]        (the prompt arrives on standard input when it is not on the command line)
"""
from __future__ import annotations

import codecs
import json
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]"                       # CSI: colours, cursor moves, erase
                   r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"            # OSC: titles, hyperlinks
                   r"|\x1b[PX^_][^\x1b]*\x1b\\"                     # DCS / SOS / PM / APC strings, up to their terminator
                   r"|\x1b[()*+][0-9A-Za-z]"                        # character-set selection, e.g. ESC ( B after a reset
                   r"|\x1b[=>78c]")                                 # keypad mode, save / restore cursor, reset
# An ESC followed by a letter is NOT treated as a two-character control: it used to be (ESC + any capital letter), which swallowed the first letter of a
# word whenever a bare ESC came straight before it ("The" arrived as "he"). A bare ESC is dropped by _CTRL and the letter after it is kept.
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_LOGIN_HINT = re.compile(r"not logged in|log ?in|sign ?in|expired|unauthori[sz]ed|token|credential", re.I)
_OLD_CLI = re.compile(r"unexpected argument|unrecognized (?:option|argument)|unknown (?:option|argument|flag)|found argument .* which wasn't expected|invalid option", re.I)
LIMIT_KILL = 3                 # refused calls after the tool-call limit before Kiro is stopped (it was told to answer; it kept calling)


def clean(text: str) -> str:
    return _CTRL.sub("", _ANSI.sub("", text or "").replace("\r\n", "\n").replace("\r", ""))


def drain(buf: str):
    """Text that is safe to send now, and the tail to keep (an escape sequence still arriving)."""
    s = _ANSI.sub("", buf).replace("\r\n", "\n").replace("\r", "")
    i = s.find("\x1b")
    return (_CTRL.sub("", s[:i]), s[i:]) if i >= 0 else (_CTRL.sub("", s), "")


def out(obj: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def text_line(delta: str) -> None:
    if delta:
        out({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": delta}}})


def tool_lines(ev: Dict[str, Any], server: str, st: Dict[str, Any]) -> None:
    """One line of the tool server's run log as the stream-json line the runner's translator reads. A call starts on screen when it starts; a call
    refused because the tool-call limit is reached is shown once (the step and its reason), later refusals are counted, not shown."""
    tid = str(ev.get("id") or "")
    if ev.get("ev") == "start":
        if ev.get("limit"):
            st["held"][tid] = ev
        else:
            _use(ev, server)
        return
    if ev.get("ev") != "result":
        return
    held = st["held"].pop(tid, None)
    if ev.get("limit"):
        st["refused"] += 1
        if st["refused"] > 1:
            return
    if held is not None:
        _use(held, server)
    text = str(ev.get("text") or "")
    out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": [{"type": "text", "text": text}], "is_error": bool(ev.get("is_error"))}]},
         "tool_use_result": {"content": [{"type": "text", "text": text}]}})


def _use(start: Dict[str, Any], server: str) -> None:
    out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": str(start.get("id") or ""), "name": f"mcp__{server}__{start.get('name') or 'tool'}",
                                                         "input": start.get("input") if isinstance(start.get("input"), dict) else {}}]}})


class Tail:
    """New complete lines of the run log since the last read."""

    def __init__(self, path: str) -> None:
        self.path, self.pos, self.rest = path, 0, ""

    def read(self) -> List[Dict[str, Any]]:
        evs: List[Dict[str, Any]] = []
        try:
            with open(self.path, "r", encoding="utf-8", errors="replace") as fh:
                fh.seek(self.pos)
                chunk = fh.read()
                self.pos = fh.tell()
        except OSError:
            return evs
        *whole, self.rest = (self.rest + chunk).split("\n")
        for ln in whole:
            try:
                o = json.loads(ln) if ln.strip() else None
            except ValueError:
                o = None
            if isinstance(o, dict):
                evs.append(o)
        return evs


def _acp_text(line: str, st: Dict[str, Any]) -> str:
    """SO_KIRO_STREAM=json: only the TEXT of Kiro's event stream is used (tool facts come from the run log). A line that is not an event is kept
    so the answer can still be shown if the stream turns out not to be events."""
    line = line.strip()
    if not line:
        return ""
    try:
        o = json.loads(line) if line.startswith("{") else None
    except ValueError:
        o = None
    if not isinstance(o, dict):
        st["raw"].append(line)
        return ""
    p = o.get("params") if isinstance(o.get("params"), dict) else {}
    u = p.get("update") if isinstance(p.get("update"), dict) else (o.get("update") if isinstance(o.get("update"), dict) else (o if "sessionUpdate" in o else None))
    if not u or u.get("sessionUpdate") != "agent_message_chunk":
        return ""
    c = u.get("content")
    t = c.get("text") if isinstance(c, dict) else (c if isinstance(c, str) else "")
    if t:
        st["texts"] += 1
    return clean(t or "")


def _reader(stream, q: "queue.Queue", keep: Optional[bytearray] = None) -> None:
    try:
        while True:
            chunk = os.read(stream.fileno(), 4096)
            if not chunk:
                break
            if keep is not None:
                if len(keep) < 16384:
                    keep.extend(chunk)
            else:
                q.put(chunk)
    except (OSError, ValueError):
        pass
    finally:
        if keep is None:
            q.put(None)


def _kill(proc: "subprocess.Popen") -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM) if os.name == "posix" else proc.terminate()
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL) if os.name == "posix" else proc.kill()
        except (ProcessLookupError, OSError):
            pass
    except (ProcessLookupError, OSError):
        pass


def _rm(*paths: Any) -> None:
    for p in paths:
        try:
            if p and os.path.exists(str(p)):
                os.unlink(str(p))
        except OSError:
            pass


def _status(job: Dict[str, Any], **kw: Any) -> None:
    try:
        fd = os.open(job["status"], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(kw, fh)
    except (OSError, KeyError):
        pass


def main(argv: List[str]) -> int:
    job_path = argv[argv.index("--job") + 1]
    with open(job_path, "r", encoding="utf-8") as fh:
        job = json.load(fh)
    i = argv.index("-p") if "-p" in argv else -1
    prompt = argv[i + 1] if 0 <= i < len(argv) - 1 else sys.stdin.read()       # the runner sends the prompt on standard input (no size limit, not visible in ps)
    if prompt.lstrip().startswith("-"):
        prompt = " " + prompt                                # never read as an option
    server, sid = str(job.get("server") or "oracle"), str(job.get("session_id") or "")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH",)}
    cmd = list(job["cmd"]) + [prompt]
    st: Dict[str, Any] = {"held": {}, "refused": 0, "raw": [], "texts": 0}
    out({"type": "system", "subtype": "init", "session_id": sid})
    t0 = time.time()
    try:
        proc = subprocess.Popen(cmd, env=env, cwd=job["cwd"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
                                start_new_session=(os.name == "posix"))
    except OSError as exc:
        msg = f"Kiro could not be started: {clean(str(exc))[-200:]}"
        _status(job, rc=-1, code="kiro_start_failed", text=msg)
        _rm(job.get("mcp_json"), job.get("events"), job_path)
        out({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": msg, "session_id": sid, "usage": {}})
        return 1

    def _stop(signum: int, _frame: Any) -> None:               # Stop or a time limit: Kiro and the tool server it started go with it
        _kill(proc)
        _status(job, rc=-signum, code="stopped", text="stopped")
        _rm(job.get("mcp_json"), job.get("events"), job_path)
        os._exit(143)
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    q: "queue.Queue" = queue.Queue()
    err = bytearray()
    threading.Thread(target=_reader, args=(proc.stdout, q), daemon=True).start()
    threading.Thread(target=_reader, args=(proc.stderr, q, err), daemon=True).start()
    dec = codecs.getincrementaldecoder("utf-8")("replace")
    tail = Tail(job["events"])
    sj = bool(job.get("stream_json"))
    carry, said, limit_stop = "", [], False

    def say(t: str) -> None:
        if t:
            said.append(t)
            text_line(t)

    def tools() -> None:
        for ev in tail.read():
            tool_lines(ev, server, st)
    try:
        while True:
            try:
                chunk = q.get(timeout=0.3)
            except queue.Empty:
                chunk = b""
            tools()                                             # tool lines first: a step is on screen before the text that follows it
            if st["refused"] >= int(job.get("limit_kill") or LIMIT_KILL):
                limit_stop = True
                _kill(proc)
                break
            if chunk is None:
                break
            if not chunk:
                continue
            carry += dec.decode(chunk)
            if sj:
                *whole, carry = carry.split("\n")
                for ln in whole:
                    say(_acp_text(ln, st))
            else:
                ready, carry = drain(carry)
                say(ready)
        if not limit_stop:
            rest = carry + dec.decode(b"", final=True)
            if sj:
                say(_acp_text(rest, st))
                if not st["texts"] and st["raw"]:              # the stream was not events after all: show what Kiro printed rather than nothing
                    say(clean("\n".join(st["raw"])))
            else:
                say(clean(rest))
        try:
            rc = proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            _kill(proc)
            rc = -1
        time.sleep(0.05)
        tools()                                                 # a call that began and never returned is closed by the runner (its step ends as interrupted)
    finally:
        _kill(proc)
        _rm(job.get("mcp_json"), job.get("events"), job_path)
    text = "".join(said)
    base = {"session_id": sid, "usage": {}, "duration_ms": int((time.time() - t0) * 1000)}
    if limit_stop:
        try:
            open(job["started"], "w").close()
        except (OSError, KeyError):
            pass
        _status(job, rc=0, code="limit", text="tool-call limit")
        out({"type": "result", "subtype": "error_max_turns", "is_error": True, "result": text, **base})
        return 0
    if rc != 0:
        msg = clean(err.decode("utf-8", "replace")).strip()[-300:]
        if rc == 3:                                            # --require-mcp-startup: the tool server did not start
            code, shown = "kiro_tools_down", f"Kiro could not start the analysis tools: {msg or 'no details'}"
        elif _OLD_CLI.search(msg) and not text.strip():
            code, shown = "kiro_old_cli", f"This server's Kiro CLI does not accept an option the full engine needs: {msg or 'no details'}"
        elif _LOGIN_HINT.search(msg) and not text.strip():
            code, shown = "kiro_login_required", "Your Kiro sign-in has expired. Reconnect Kiro in the Kiro card."
        else:
            code, shown = "kiro_failed", f"Kiro stopped (exit {rc}): {msg or 'no details'}"
        _status(job, rc=rc, code=code, text=shown, said=bool(text.strip()))        # written BEFORE anything is printed: the web server reads it when the error arrives
        if code == "kiro_tools_down":
            out({"type": "system", "subtype": "init", "session_id": sid, "mcp_servers": [{"name": server, "status": "failed"}]})
        out({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": shown, **base})
        return rc if 0 < rc < 126 else 1
    try:
        open(job["started"], "w").close()                      # this folder now holds a Kiro chat: the next turn resumes it
    except (OSError, KeyError):
        pass
    _status(job, rc=0, code="ok", text="")
    out({"type": "result", "subtype": "success", "is_error": False, "result": text, "total_cost_usd": 0, **base})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
