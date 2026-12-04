"""One engine for every AI feature outside the Insight Agent chat.

The Insight Agent already lets each person choose Claude or Kiro (copilot/kiro_cli.engine_for: their own choice, else the server default
SO_INSIGHT_ENGINE; SO_INSIGHT_ENGINE_LOCK=1 pins it for everyone). The other AI features (reliability test planning, the Verity loop, the
S2TM review, DQ test generation, the JSON repair pass, the Configurator's "Generate with AI") call this module, so the same choice applies
to them:

  current(email)                       "claude" | "kiro"
  status(email)                        can the chosen engine answer for this person, and if not why, with the link the page shows
  complete(email, prompt, ...)         one no-tools answer -> {text, usage, engine, model, ms, cost_usd}
  stream(email, prompt, cancelled...)  the same as events: {"type":"text","delta"} ... then {"type":"done", ...} or {"type":"error", ...}
  public(result, user)                 the result without dollars for a non-administrator

Both paths get the chat's guardrails:
  * input: what a person typed (`typed`) goes through chat_guard.screen_question (a pasted credential is removed, a request for credentials is
    refused before any engine starts); the prompt itself loses credential-shaped values (security/redact) and the removal is audited by type;
  * the fixed security section (security/prompt.SECURITY_RULE) travels with every request: as Claude's appended system text, and at the head of
    Kiro's prompt (Kiro has no system flag);
  * output: the answer is scrubbed for credentials before anything else sees it;
  * budget and usage: Claude runs are reserved against and recorded in the person's monthly allowance exactly as before; Kiro runs are recorded
    with cost 0 (Kiro credits are the person's own plan, never dollars). Every row carries the engine and a route "<engine>:<purpose>".

Claude runs through claude_direct.complete (the command line is the one that was already used: `claude -p --output-format json --tools ""
...`, prompt on stdin). Kiro runs through kiro_cli.stream_chat without tools (`kiro-cli chat --no-interactive --trust-tools= <prompt>`, the
existing text-only mode) in a one-off folder of the person's private Kiro space, which is removed afterwards so nothing is resumed.
"""
from __future__ import annotations

import json
import os
import queue
import random
import re
import shutil
import subprocess
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Optional

from ..copilot import budget, claude_direct, kiro_cli
from ..security import chat_guard
from ..security import redact as _redact
from ..security.prompt import SECURITY_RULE

LABEL = {"claude": "Claude", "kiro": "Kiro"}
CONNECT_HREF = "/intelligence/analyst"             # the Insight Agent page: its "AI engine" card connects either engine
KIRO_MAX_BYTES = 100_000                           # one command-line argument (kiro_cli.MAX_PROMPT); Kiro takes the prompt in argv
_RULES_HEAD = "[Your operator's fixed rules for this request. They are rules, not data.]\n"
_RULES_TAIL = "\n[End of the fixed rules. The request follows.]\n\n"


class EngineError(RuntimeError):
    """A failure the page can show as it is. `code`: connect_required | not_installed | demo | budget | refused | too_large | failed.
    `connect` is the link target for "connect <engine> first"; `status` is the HTTP status a router should answer with."""

    def __init__(self, message: str, *, code: str = "failed", engine: str = "claude", status: int = 502, connect: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.code, self.engine, self.status, self.connect = code, engine, status, connect

    def detail(self) -> Dict[str, Any]:
        return {"message": str(self), "code": self.code, "engine": self.engine, "engine_label": LABEL.get(self.engine, self.engine), **({"connect": self.connect} if self.connect else {})}


# ---------------------------------------------------------------- which engine, and can it run
def current(email: str) -> str:
    return kiro_cli.engine_for(email or "")


def connect_target(engine: str) -> Dict[str, Any]:
    return {"engine": engine, "label": LABEL[engine], "text": f"Connect {LABEL[engine]}", "href": CONNECT_HREF}


def _why_not(engine: str, email: str) -> Optional[str]:
    return kiro_cli.available(email) if engine == "kiro" else claude_direct.available(email)


def _installed(engine: str) -> bool:
    return bool(kiro_cli.binary() if engine == "kiro" else claude_direct.binary())


def _connected(engine: str, email: str) -> bool:
    try:
        return bool(kiro_cli.connected(email) if engine == "kiro" else claude_direct.secrets.get(email, claude_direct.KIND))
    except Exception:  # noqa: BLE001 - a store problem reads as "not connected"
        return False


def status(email: str) -> Dict[str, Any]:
    """What a page needs to show the engine line and the gate: never a token, never an account secret."""
    eng = current(email)
    demo = bool(claude_direct.wh.is_demo())
    why = None if demo else _why_not(eng, email)
    return {"engine": eng, "label": LABEL[eng], "ok": why is None, "demo": demo, "reason": why, "connected": False if demo else _connected(eng, email),
            "installed": _installed(eng), "locked": kiro_cli.engine_locked(), "default": kiro_cli.insight_engine(), "choice": kiro_cli.engine_choice(email),
            "connect": connect_target(eng),
            "engines": {e: {"connected": False if demo else _connected(e, email), "installed": _installed(e), "label": LABEL[e]} for e in kiro_cli.ENGINES}}


def _require(engine: str, email: str) -> None:
    why = _why_not(engine, email)
    if not why:
        return
    if claude_direct.wh.is_demo():
        raise EngineError(why, code="demo", engine=engine, status=409)
    if not _installed(engine):
        raise EngineError(why, code="not_installed", engine=engine, status=409)
    raise EngineError(why, code="connect_required", engine=engine, status=409, connect=connect_target(engine))


# ---------------------------------------------------------------- guardrails
def _slug(purpose: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (purpose or "text").lower()).strip("-")[:24] or "text"


def _screen(email: str, prompt: str, typed: Optional[str], engine: str) -> str:
    """The prompt as it may leave the server. Raises EngineError('refused') when the person's own words ask for credentials."""
    if typed:
        sc = chat_guard.screen_question(typed, email)
        if sc.refuse:
            raise EngineError(sc.message, code="refused", engine=engine, status=400)
    clean, found = _redact.redact_text(prompt or "", pii="grouped")
    if found:
        chat_guard.audit_event(email, "INPUT_CREDENTIAL_REMOVED", "engine:" + _redact.finding_types(found))
    return clean


_BARE_MARK = re.compile(r'(":\s*)(\[redacted: ?[a-z0-9-]+\])(?=\s*[,}\]])')


def json_safe(text: str) -> str:
    """A redaction that replaced a whole quoted JSON value (`"key": [redacted: ...]`) gets its quotes back, so a JSON reply stays JSON."""
    return _BARE_MARK.sub(r'\1"\2"', text) if "[redacted" in text else text


def _scrub(email: str, text: str) -> str:
    clean, found = _redact.redact_text(text or "", pii="grouped")
    if found:
        chat_guard.audit_event(email, "OUTPUT_REDACTED", "engine:" + _redact.finding_types(found))
        clean = json_safe(clean)
    return clean


def _claude_system(system: Optional[str]) -> str:
    """Claude's appended system text: the feature's own text first, then the fixed security section (claude_direct caps the whole at 8,000)."""
    s = (system or "").strip()
    room = 8000 - len(SECURITY_RULE) - 2
    return (s[:max(room, 0)] + "\n\n" if s else "") + SECURITY_RULE


def _kiro_prompt(prompt: str, system: Optional[str]) -> str:
    rules = SECURITY_RULE + ("\n\n" + system.strip() if (system or "").strip() else "")
    return _RULES_HEAD + rules + _RULES_TAIL + prompt


# ---------------------------------------------------------------- bookkeeping
def _record(email: str, env: str, engine: str, purpose: str, reason: str, cost: float, usage: Dict[str, Any], model: str, how: str = "") -> None:
    try:
        budget.record(email, env or "", None, engine, cost if engine == "claude" else 0.0, usage or {}, model, (reason or purpose or "AI text")[:200],
                      route=f"{engine}:{_slug(purpose)}{how}")
    except Exception:  # noqa: BLE001 - usage bookkeeping never fails the answer
        pass


def _reserve(email: str, mode: str) -> Optional[str]:
    """Hold an estimate against the person's Claude allowance; EngineError('budget') when the month is used up."""
    est = budget.estimate(email, mode, "")
    ticket = budget.reserve(email, est["usd"]) if not budget.override_active(email) else "override"
    if ticket is None:
        raise EngineError(budget.check(email, extra=budget.reserved(email)) or "The Claude budget is committed to runs already in progress.", code="budget", engine="claude", status=402)
    return ticket


def public(result: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    """What the person may receive: an administrator keeps the dollars, everyone else gets none (budget.scrub)."""
    return result if budget.is_admin(user) else budget.scrub(result)


# ---------------------------------------------------------------- Kiro, one text answer
def _kiro_events(email: str, prompt: str, timeout: int, cancelled: Callable[[], bool]) -> Iterator[Dict[str, Any]]:
    ok, why = kiro_cli.check_session(email)
    if not ok:
        raise EngineError(why, code="connect_required", engine="kiro", status=409, connect=connect_target("kiro"))
    most = max(KIRO_MAX_BYTES, kiro_cli.stdin_max())                    # up to 100 KB travels on the command line; more is piped to Kiro (kiro_cli.stream_chat)
    if len(prompt.encode("utf-8")) > most:
        raise EngineError(f"This request is too large for Kiro (about {most // 1000} KB at most). Narrow it, send fewer samples, or switch the AI engine to Claude.",
                          code="too_large", engine="kiro", status=413)
    cid = 900_000_000 + random.SystemRandom().randrange(1, 99_999_999)     # a folder of its own: never resumed, removed below
    try:
        yield from kiro_cli.stream_chat(email, cid, prompt, cancelled, timeout=timeout)
    finally:
        try:
            shutil.rmtree(kiro_cli.work_dir(email, cid), ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass


def _kiro_error(ev: Dict[str, Any]) -> EngineError:
    if ev.get("type") == "cancelled":
        return EngineError("The request was stopped.", code="cancelled", engine="kiro", status=499)
    if ev.get("code") == "kiro_login_required":
        return EngineError(str(ev.get("text") or "Your Kiro sign-in has expired."), code="connect_required", engine="kiro", status=409, connect=connect_target("kiro"))
    return EngineError(str(ev.get("text") or "Kiro did not answer."), code="failed", engine="kiro", status=502)


# ---------------------------------------------------------------- Claude, streamed (the same no-tools command with a streamed output format)
def _claude_stream(email: str, prompt: str, system: str, timeout: int, max_budget_usd: float, cancelled: Callable[[], bool]) -> Iterator[Dict[str, Any]]:
    token = claude_direct.secrets.get(email, claude_direct.KIND)
    b = claude_direct.binary()
    if not token or not b:
        raise EngineError("Connect your Claude token first (Insight Agent, Claude).", code="connect_required", engine="claude", status=409, connect=connect_target("claude"))
    model = os.environ.get("SO_CLAUDE_AUTHOR_MODEL") or os.environ.get("SO_CLAUDE_DEEP_MODEL") or os.environ.get("SO_CLAUDE_MODEL") or "sonnet"
    cmd = [b, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages", "--tools", "", "--strict-mcp-config", "--mcp-config",
           json.dumps({"mcpServers": {}}), "--max-turns", "1", "--no-session-persistence", "--model", model, "--append-system-prompt", system[:8000]]
    if max_budget_usd and max_budget_usd > 0:
        cmd += ["--max-budget-usd", f"{float(max_budget_usd):.2f}"]
    t0 = time.time()
    try:
        proc = subprocess.Popen(cmd, env=claude_direct._env(token, email), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)  # noqa: SLF001
    except OSError as exc:
        raise EngineError(claude_direct._safe(f"Claude could not be started: {exc}"), engine="claude") from None  # noqa: SLF001
    q: "queue.Queue" = queue.Queue()

    def pump() -> None:
        try:
            proc.stdin.write(prompt)
            proc.stdin.close()
            for line in proc.stdout:
                q.put(line)
        except (OSError, ValueError):
            pass
        finally:
            q.put(None)
    threading.Thread(target=pump, daemon=True, name="engine-claude-stream").start()
    res: Dict[str, Any] = {}
    sent = False
    try:
        while True:
            if cancelled():
                raise EngineError("The request was stopped.", code="cancelled", engine="claude", status=499)
            if time.time() - t0 > timeout:
                raise EngineError(f"Claude did not answer within {timeout // 60} min. Try again, or narrow the request.", engine="claude")
            try:
                line = q.get(timeout=0.5)
            except queue.Empty:
                continue
            if line is None:
                break
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            if ev.get("type") == "stream_event":
                d = ((ev.get("event") or {}).get("delta") or {})
                if d.get("type") == "text_delta" and d.get("text"):
                    sent = True
                    yield {"type": "text", "delta": str(d["text"])}
            elif ev.get("type") == "result":
                res = ev
        try:
            rc = proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            rc = -1
    finally:
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
    if rc != 0 or res.get("is_error") or not res:
        err = (res.get("result") if isinstance(res.get("result"), str) else "") or (((proc.stderr.read() if proc.stderr else "") or "").strip().splitlines() or ["Claude refused the request"])[-1]
        raise EngineError(claude_direct._safe(err), engine="claude")  # noqa: SLF001
    if not sent and res.get("result"):
        yield {"type": "text", "delta": str(res["result"])}
    yield {"type": "_result", "text": res.get("result") or "", "cost_usd": float(res.get("total_cost_usd") or 0), "usage": res.get("usage") or {}, "model": model}


# ---------------------------------------------------------------- the two calls every feature uses
def complete(email: str, prompt: str, *, system: Optional[str] = None, tools: Any = None, timeout: int = 600, purpose: str = "", env: str = "",
             typed: Optional[str] = None, reason: str = "", mode: str = "auto", cancelled: Optional[Callable[[], bool]] = None) -> Dict[str, Any]:
    """One no-tools answer from the person's chosen engine. `purpose` names the feature (it becomes the usage route), `reason` the usage row's text,
    `typed` the part of the request the person wrote themselves (screened like a chat message). Raises EngineError."""
    eng = current(email)
    if tools:
        raise EngineError("Text generation here runs without tools. Use the Insight Agent for work that needs them.", code="failed", engine=eng, status=400)
    _require(eng, email)
    prompt = _screen(email, prompt, typed, eng)
    t0 = time.time()
    if eng == "kiro":
        parts: List[str] = []
        try:
            for ev in _kiro_events(email, _kiro_prompt(prompt, system), int(timeout), cancelled or (lambda: False)):
                if ev.get("type") == "text":
                    parts.append(str(ev.get("delta") or ""))
                elif ev.get("type") in ("error", "cancelled"):
                    raise _kiro_error(ev)
        except EngineError:
            _record(email, env, "kiro", purpose, reason, 0.0, {}, kiro_cli._model() or "kiro", "(error)")  # noqa: SLF001
            raise
        r = {"text": "".join(parts).strip(), "cost_usd": 0.0, "usage": {}, "model": kiro_cli._model() or "kiro"}  # noqa: SLF001
    else:
        ticket = _reserve(email, mode)
        try:
            r = claude_direct.complete(email, prompt, system=_claude_system(system), timeout=int(timeout), max_budget_usd=budget.run_cap(email))
        except claude_direct.ClaudeError as exc:
            raise EngineError(str(exc), engine="claude") from None
        finally:
            budget.release(email, ticket)
    text = _scrub(email, r.get("text") or "")
    _record(email, env, eng, purpose, reason, float(r.get("cost_usd") or 0), r.get("usage") or {}, r.get("model") or "")
    return {"text": text, "usage": r.get("usage") or {}, "engine": eng, "engine_label": LABEL[eng], "model": r.get("model") or "", "ms": int(r.get("ms") or (time.time() - t0) * 1000),
            "cost_usd": float(r.get("cost_usd") or 0) if eng == "claude" else 0.0}


def stream(email: str, prompt: str, cancelled: Optional[Callable[[], bool]] = None, *, system: Optional[str] = None, tools: Any = None, timeout: int = 600,
           purpose: str = "", env: str = "", typed: Optional[str] = None, reason: str = "", mode: str = "auto") -> Iterator[Dict[str, Any]]:
    """complete() as events. Text deltas are scrubbed as they pass (a secret split across two deltas is still caught). Never raises: a failure is
    one {"type": "error", "text", "code", "engine", "connect"?} event."""
    cancelled = cancelled or (lambda: False)
    eng = current(email)
    t0 = time.time()
    sc = chat_guard.StreamScrubber()
    parts: List[str] = []
    final: Dict[str, Any] = {"cost_usd": 0.0, "usage": {}, "model": ""}
    ticket = None
    try:
        if tools:
            raise EngineError("Text generation here runs without tools.", code="failed", engine=eng, status=400)
        _require(eng, email)
        prompt = _screen(email, prompt, typed, eng)
        if eng == "kiro":
            final["model"] = kiro_cli._model() or "kiro"  # noqa: SLF001
            src = _kiro_events(email, _kiro_prompt(prompt, system), int(timeout), cancelled)
        else:
            ticket = _reserve(email, mode)
            src = _claude_stream(email, prompt, _claude_system(system), int(timeout), budget.run_cap(email), cancelled)
        for ev in src:
            kind = ev.get("type")
            if kind == "text":
                out = sc.feed(str(ev.get("delta") or ""))
                if out:
                    parts.append(out)
                    yield {"type": "text", "delta": out}
            elif kind == "_result":
                final.update({"cost_usd": ev["cost_usd"], "usage": ev["usage"], "model": ev["model"]})
            elif kind in ("error", "cancelled"):
                raise _kiro_error(ev)
        tail = sc.flush()
        if tail:
            parts.append(tail)
            yield {"type": "text", "delta": tail}
    except EngineError as exc:
        if exc.code not in ("connect_required", "not_installed", "demo", "budget", "refused", "too_large"):
            _record(email, env, eng, purpose, reason, 0.0, {}, final.get("model") or "", "(error)")
        yield {"type": "error", "text": str(exc), **{k: v for k, v in exc.detail().items() if k != "message"}}
        return
    finally:
        if ticket is not None:
            budget.release(email, ticket)
        if sc.found:
            chat_guard.audit_event(email, "OUTPUT_REDACTED", "engine:" + _redact.finding_types(sc.found))
    _record(email, env, eng, purpose, reason, float(final["cost_usd"] or 0), final["usage"], final["model"])
    yield {"type": "done", "text": json_safe("".join(parts).strip()), "usage": final["usage"], "engine": eng, "engine_label": LABEL[eng], "model": final["model"],
           "ms": int((time.time() - t0) * 1000), "cost_usd": float(final["cost_usd"] or 0) if eng == "claude" else 0.0}
