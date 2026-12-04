"""Kiro as the Analyst's AI provider: each person connects their own Kiro API key and Spectrum runs the Kiro CLI headlessly AS THEM.

What the Kiro documentation supports (see docs/kiro-connection.md for the sources and for what is NOT confirmed):
  * `kiro-cli chat --no-interactive` with KIRO_API_KEY in the environment; the prompt can come on stdin;
  * `--output-format stream-json` on the V2/V3 engine (the event schema is not published: the mapping below is deliberately tolerant,
    unknown events are ignored, and plain stdout is used as the answer when no recognised event carried text);
  * custom agents (a JSON file with `mcpServers`, `tools`, `includeMcpJson`) launched with `--agent <name>`: this is how Spectrum's own
    read-only MCP server (app/copilot/mcp_server.py) is attached, exactly as it is for `claude -p`;
  * models: listed by `kiro-cli chat --list-models --format json` (third-party reported), "Auto" is Kiro's own router.

Guardrails are the same as the Claude path: the only tool server is Spectrum's (SELECT-only guard, row cap, time limit, query log as the
person), Kiro's built-in tools are not enabled (the agent's `tools` lists only the Spectrum server and `--trust-all-tools` is never passed),
the key lives only in the encrypted per-user store and in the subprocess environment, and every error text is scrubbed of it.
Usage is recorded in the unit Kiro reports (credits), labelled, never converted to dollars unless config sets a documented rate.
SO_KIRO_TOOLS=0 runs the agent with no tools over the evidence Spectrum already gathered.
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Optional

from ..platform import secrets, store
from ..resiliency import warehouse as wh
from . import kiro_models

KIND = "kiro"
PROVIDERS = ("claude", "kiro")
_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-.=+/]{19,299}$")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_CLI_ENV = {"PATH", "TZ", "TMPDIR", "LANG", "USER", "LOGNAME", "SHELL", "TERM", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_BUNDLE", "AWS_CA_BUNDLE",
            "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy", "SYSTEMROOT"}


class KiroError(RuntimeError):
    pass


def _cli() -> Dict[str, Any]:
    return kiro_models.config()["cli"]


def tools_enabled() -> bool:
    return (os.environ.get("SO_KIRO_TOOLS") or "1").strip().lower() not in ("0", "off", "no", "false")


def binary() -> Optional[str]:
    c = _cli()
    for want in (os.environ.get(c.get("binary_env") or "SO_KIRO_BIN"), c.get("binary") or "kiro-cli"):
        if not want:
            continue
        found = shutil.which(want) or (want if os.path.isabs(want) and os.access(want, os.X_OK) else None)
        if found:
            return found
    return None


def validate_shape(token: str) -> str:
    t = (token or "").strip()
    if not _KEY.match(t):
        raise KiroError("That does not look like a Kiro API key. Generate one in the Kiro web portal (it usually starts with ksk_) and paste it here.")
    return t


def safe(msg: Any, token: str = "") -> str:
    """Never let a key fragment leak into an error message, a log line or a response."""
    s = _ANSI.sub("", str(msg))
    if token and len(token) >= 8:
        s = s.replace(token, "…")
    return re.sub(r"ksk_[A-Za-z0-9_\-]+", "ksk_…", s)[:300]


# ---------------------------------------------------------------- per-person state: provider choice, model choice (never the key)
_PREFS_READY = False


def _prefs_table() -> None:
    global _PREFS_READY
    if not _PREFS_READY:
        store.exec_("CREATE TABLE IF NOT EXISTS so_ai_prefs (owner TEXT PRIMARY KEY, provider TEXT NOT NULL DEFAULT 'claude', kiro_model TEXT NOT NULL DEFAULT 'auto', updated_at REAL)")
        store.exec_("CREATE TABLE IF NOT EXISTS so_kiro_usage (usage_id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, month TEXT NOT NULL, actor TEXT NOT NULL, env TEXT, model TEXT, "
                    "tier TEXT, unit TEXT NOT NULL, amount REAL, input_tokens INTEGER, output_tokens INTEGER, reason TEXT)")
        _PREFS_READY = True


def reset_tables_cache() -> None:        # tests switch data directories
    global _PREFS_READY
    _PREFS_READY = False


def prefs(email: str) -> Dict[str, str]:
    _prefs_table()
    r = store.one("SELECT provider, kiro_model FROM so_ai_prefs WHERE owner = ?", (email.lower(),))
    return {"provider": (r or {}).get("provider") or "claude", "kiro_model": (r or {}).get("kiro_model") or kiro_models.AUTO}


def set_prefs(email: str, *, provider: Optional[str] = None, model: Optional[str] = None) -> Dict[str, str]:
    _prefs_table()
    cur = prefs(email)
    if provider is not None:
        if provider not in PROVIDERS:
            raise KiroError("Choose Claude or Kiro.")
        cur["provider"] = provider
    if model is not None:
        mid = kiro_models.clean_id(model) or kiro_models.AUTO
        cur["kiro_model"] = mid
    store.exec_("INSERT INTO so_ai_prefs (owner, provider, kiro_model, updated_at) VALUES (?,?,?,?) ON CONFLICT(owner) DO UPDATE SET provider=excluded.provider, kiro_model=excluded.kiro_model, updated_at=excluded.updated_at",
                (email.lower(), cur["provider"], cur["kiro_model"], time.time()))
    return cur


def wants_kiro(email: str) -> bool:
    """True when the person chose Kiro as their AI provider AND has a key stored."""
    if not email:
        return False
    try:
        return prefs(email)["provider"] == "kiro" and bool(secrets.get(email, KIND))
    except Exception:  # noqa: BLE001 - a store problem must never break the Claude path
        return False


# ---------------------------------------------------------------- the subprocess environment
def person_home(who: str) -> str:
    """A private HOME per person (0700): Kiro's state and the per-run agent file never share a folder with anyone else's."""
    base = str(store.data_dir() / "kiro_home")
    d = os.path.join(base, hashlib.sha256(who.strip().lower().encode()).hexdigest()[:16])
    os.makedirs(os.path.join(d, ".kiro", "agents"), mode=0o700, exist_ok=True)
    os.makedirs(os.path.join(d, "work"), mode=0o700, exist_ok=True)
    for p in (base, d):
        try:
            os.chmod(p, 0o700)
        except OSError:
            pass
    return d


def _env(token: str, who: str) -> Dict[str, str]:
    """Shell basics, proxy and CA settings, and the person's key. No Spectrum, database or other provider variables."""
    env = {k: v for k, v in os.environ.items() if (k in _CLI_ENV or k.startswith("LC_"))}
    env[_cli().get("api_key_env") or "KIRO_API_KEY"] = token
    env["HOME"] = person_home(who)
    env["NO_COLOR"] = "1"
    return env


# ---------------------------------------------------------------- status, validation, models
def status(email: str) -> Dict[str, Any]:
    s = secrets.status(email, KIND)
    s.pop("meta", None)
    p = prefs(email)
    return {**s, "installed": bool(binary()), "demo": wh.is_demo(), "read_only": True, "agent_tools": tools_enabled(), "provider": p["provider"], "model": p["kiro_model"],
            "usage_unit": kiro_models.config()["usage"].get("unit") or "credits",
            "how": "Generate an API key in the Kiro web portal (Settings, API Keys) and paste it here. Your Kiro plan pays, in Kiro credits."}


def available(email: str) -> Optional[str]:
    if wh.is_demo():
        return "DEMO mode uses the deterministic investigator"
    if not binary():
        return "The Kiro CLI was not found on this server. Set SO_KIRO_BIN to the full path of kiro-cli in backend/.env."
    if not secrets.get(email, KIND):
        return "Connect your Kiro API key in the Analyst to use Kiro"
    cap = float(os.environ.get("SO_KIRO_MONTHLY_CREDITS") or 0)
    if cap > 0 and month_credits(email) >= cap:
        return f"You have used {month_credits(email):g} of your {cap:g} Kiro credits for this month (SO_KIRO_MONTHLY_CREDITS)."
    return None


def _run_simple(args: List[str], token: str, who: str, timeout: int, stdin: Optional[str] = None) -> subprocess.CompletedProcess:
    b = binary()
    if not b:
        raise KiroError("The Kiro CLI is not installed on this server (SO_KIRO_BIN).")
    try:
        return subprocess.run([b] + args, env=_env(token, who), capture_output=True, text=True, timeout=timeout, input=stdin if stdin is not None else None,
                              stdin=None if stdin is not None else subprocess.DEVNULL, cwd=os.path.join(person_home(who), "work"))
    except subprocess.TimeoutExpired:
        raise KiroError(f"Kiro did not answer within {timeout} s. The server may not reach Kiro (proxy?).")
    except OSError as exc:
        raise KiroError(safe(f"The Kiro CLI could not be started: {exc}", token))


def list_models(token: str, who: str, timeout: int = 60) -> List[Dict[str, Any]]:
    """The models this person's key can use, from the CLI. Remembered for the hour. Raises KiroError when the CLI refuses the key."""
    r = _run_simple(list(_cli().get("list_models_args") or []), token, who, timeout)
    if r.returncode != 0:
        err = [ln for ln in _ANSI.sub("", r.stderr or r.stdout or "").strip().splitlines() if ln.strip()]
        raise KiroError(safe(err[-1] if err else f"Kiro exited with code {r.returncode}", token))
    models = kiro_models.parse_models(_ANSI.sub("", r.stdout or ""))
    if models:
        kiro_models.remember_live(who, models)
    return models


def verify(token: str, who: str) -> Dict[str, Any]:
    """The cheapest documented-ish check: the key's shape, then the model list (no model call, no credits). It proves the CLI starts with
    the key and reaches Kiro, but whether `--list-models` authenticates is not documented: "Test connection" runs one tiny prompt."""
    token = validate_shape(token)
    models = list_models(token, who)
    return {"ok": True, "models": len(models)}


def test_prompt(token: str, who: str, timeout: int = 120) -> Dict[str, Any]:
    """One tiny prompt on the smallest model: proves the key end to end and shows what a call costs in the unit Kiro reports."""
    route = kiro_models.route(intent="lookup", owner=who)
    res = complete(who, "Reply with the single word OK", model=route["model"], timeout=timeout, _token=token)
    return {"ok": True, "model": route["model"] or "auto", "usage": res["usage"], "text": res["text"][:40]}


# ---------------------------------------------------------------- usage
def _walk(obj: Any, depth: int = 0) -> Iterator[Dict[str, Any]]:
    if depth > 4:
        return
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            if isinstance(v, (dict, list)):
                yield from _walk(v, depth + 1)
    elif isinstance(obj, list):
        for v in obj[:50]:
            yield from _walk(v, depth + 1)


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.strip())
        except ValueError:
            return None
    return None


def extract_usage(obj: Any) -> Dict[str, Any]:
    """Credits and tokens wherever a (final) event carries them, by the key names in config. Nothing found = not reported (None), never a guess."""
    cfg = kiro_models.config()["usage"]
    out: Dict[str, Any] = {"amount": None, "input_tokens": None, "output_tokens": None}
    for d in _walk(obj):
        for k in cfg.get("credit_keys") or []:
            if k in d and _num(d[k]) is not None:
                out["amount"] = _num(d[k])
        for slot, keys in (cfg.get("token_keys") or {}).items():
            for k in keys:
                if k in d and _num(d[k]) is not None:
                    out[f"{slot}_tokens"] = int(_num(d[k]))
    return out


def month_credits(email: str) -> float:
    _prefs_table()
    r = store.one("SELECT COALESCE(SUM(amount),0) AS a FROM so_kiro_usage WHERE actor = ? AND month = ? AND unit = 'credits'", (email.lower(), time.strftime("%Y-%m")))
    return float((r or {}).get("a") or 0)


def record_usage(actor: str, env: str, model: str, tier: str, usage: Dict[str, Any], reason: str = "") -> None:
    """One row in the unit Kiro reported. amount NULL = Kiro reported nothing for this run (shown as 'not reported', not as zero)."""
    _prefs_table()
    unit = kiro_models.config()["usage"].get("unit") or "credits"
    store.exec_("INSERT INTO so_kiro_usage (at, month, actor, env, model, tier, unit, amount, input_tokens, output_tokens, reason) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (time.time(), time.strftime("%Y-%m"), actor.lower(), env, model or "auto", tier, unit, usage.get("amount"), usage.get("input_tokens"), usage.get("output_tokens"), (reason or "")[:200]))


def usage_summary(email: str) -> Dict[str, Any]:
    _prefs_table()
    m = time.strftime("%Y-%m")
    rows = store.rows("SELECT model, unit, COUNT(*) AS runs, SUM(amount) AS amount, SUM(CASE WHEN amount IS NULL THEN 1 ELSE 0 END) AS unreported, "
                      "SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens FROM so_kiro_usage WHERE actor = ? AND month = ? GROUP BY model, unit", (email.lower(), m))
    rate = kiro_models.config()["usage"].get("usd_per_credit")
    total = sum(float(r["amount"] or 0) for r in rows if r["unit"] == "credits")
    out = {"month": m, "unit": "credits", "by_model": [dict(r) for r in rows], "total": round(total, 4), "runs": sum(int(r["runs"]) for r in rows),
           "unreported_runs": sum(int(r["unreported"] or 0) for r in rows), "usd": None,
           "note": "Kiro reports usage in credits; Spectrum does not convert them to dollars."}
    if isinstance(rate, (int, float)) and rate > 0:
        out["usd"] = round(total * float(rate), 4)
        out["note"] = f"Dollars use the rate set in config/kiro_models.yaml (usd_per_credit = {rate})."
    return out


# ---------------------------------------------------------------- the agent file (Spectrum's MCP server attached to Kiro)
def agent_config(name: str, mcp_cfg: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The custom-agent JSON (documented fields: name, description, tools, mcpServers, includeMcpJson). With tools on, the only tool the agent
    has is the Spectrum MCP server; Kiro's built-in tools (shell, file read/write ...) are not listed. Without tools: an agent with no tools."""
    ref = _cli().get("mcp_tool_ref") or "@spectrum"
    cfg: Dict[str, Any] = {"name": name, "description": "Spectrum read-only analyst: Spectrum's MCP tools only", "includeMcpJson": False}
    if mcp_cfg and tools_enabled():
        cfg["mcpServers"] = mcp_cfg["mcpServers"]
        cfg["tools"] = [ref]
    else:
        cfg["tools"] = []
    return cfg


def write_agent(home: str, name: str, cfg: Dict[str, Any]) -> str:
    path = os.path.join(home, ".kiro", "agents", f"{name}.json")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)       # it holds the MCP server's environment: private, removed after the run
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    return path


def build_cmd(model: str, agent_name: str, tools: bool) -> List[str]:
    c = _cli()
    cmd = [binary() or c.get("binary") or "kiro-cli"] + list(c.get("base_args") or []) + list(c.get("extra_args") or []) + list(c.get("output_args") or [])
    if c.get("agent_flag"):
        cmd += [c["agent_flag"], agent_name]
    if model and c.get("model_flag"):
        cmd += [c["model_flag"], model]
    if tools and c.get("trust_flag"):
        cmd += [f"{c['trust_flag']}={c.get('mcp_tool_ref') or '@spectrum'}"]       # trust only the Spectrum server's tools; never --trust-all-tools
    return cmd


# ---------------------------------------------------------------- stream-json -> the chat's events
_TEXT_TYPES = {"text", "text_delta", "assistant_text", "message_delta", "content_delta", "delta", "response", "assistant_message_delta"}
_START_TYPES = {"tool_use", "tool_call", "tool_start", "tool_request"}
_RESULT_TYPES = {"tool_result", "tool_output", "tool_end", "tool_response"}
_FINAL_TYPES = {"result", "done", "complete", "completed", "end", "final", "summary", "turn_end", "session_end"}
_SPEC_PREFIX = re.compile(r"^(?:@?spectrum|mcp__spectrum)(?:/|_{2,3})")


def tool_name(raw: Any) -> str:
    return _SPEC_PREFIX.sub("", str(raw or "tool"))


def _payload(content: Any) -> Any:
    if isinstance(content, list):
        content = "".join(str(b.get("text", "")) if isinstance(b, dict) else str(b) for b in content)
    if isinstance(content, str):
        try:
            return json.loads(content)
        except ValueError:
            return content[:300]
    return content


class Mapper:
    """Turns one parsed stream-json object into chat events. Pure apart from its own state, so it is tested against fixtures. The schema is
    not documented by Kiro: anything unrecognised is ignored (never raised), and the caller falls back to plain stdout if no text was seen."""

    def __init__(self, ctx: Optional[Dict[str, Any]] = None) -> None:
        self.ctx = ctx if ctx is not None else {}
        self.seen: set = self.ctx.setdefault("_seen_ids", set())
        self.pending: Dict[str, Dict[str, Any]] = {}
        self.got_text = False
        self.tools = 0
        self.usage: Dict[str, Any] = {"amount": None, "input_tokens": None, "output_tokens": None}
        self.error: Optional[str] = None
        self.ignored = 0
        self.final = False

    def _text(self, o: Dict[str, Any]) -> str:
        for k in ("text", "delta", "content", "message"):
            v = o.get(k)
            if isinstance(v, str):
                return v
            if isinstance(v, dict) and isinstance(v.get("text"), str):
                return v["text"]
        return ""

    def feed(self, o: Dict[str, Any]) -> List[Dict[str, Any]]:
        u = extract_usage(o)
        for k, v in u.items():
            if v is not None:
                self.usage[k] = v
        t = str(o.get("type") or o.get("event") or o.get("kind") or "").lower()
        out: List[Dict[str, Any]] = []
        if t in _START_TYPES or (t in ("assistant", "message") and isinstance(o.get("content"), list)) or (isinstance(o.get("message"), dict) and isinstance(o["message"].get("content"), list)):
            blocks = o["message"]["content"] if isinstance(o.get("message"), dict) and isinstance(o["message"].get("content"), list) else (o["content"] if isinstance(o.get("content"), list) else [o])
            for b in blocks:
                if not isinstance(b, dict):
                    continue
                bt = str(b.get("type") or t).lower()
                if bt in _START_TYPES:
                    out += self._start(b)
                elif bt in _RESULT_TYPES:
                    out += self._result(b)
                elif bt == "text" and b.get("text") and not self.got_text and not self.pending:
                    self.got_text = True
                    out.append({"type": "text", "delta": b["text"]})
            return out
        if t in _RESULT_TYPES or (t == "user" and isinstance(o.get("message"), dict)):
            blocks = (o.get("message") or {}).get("content") if t == "user" else [o]
            for b in blocks or []:
                if isinstance(b, dict) and str(b.get("type") or t).lower() in _RESULT_TYPES:
                    out += self._result(b)
            return out
        if t == "stream_event" and isinstance(o.get("event"), dict):          # Claude-shaped deltas, in case the engine emits them
            d = o["event"].get("delta") or {}
            if d.get("text"):
                self.got_text = True
                return [{"type": "text", "delta": d["text"]}]
            return []
        if t in _TEXT_TYPES:
            s = self._text(o)
            if s:
                self.got_text = True
                return [{"type": "text", "delta": s}]
            return []
        if t == "error":
            self.error = safe(self._text(o) or o.get("error") or "Kiro reported an error")
            return []
        if t in _FINAL_TYPES:
            self.final = True
            if o.get("is_error") or str(o.get("status") or "").lower() in ("error", "failed"):
                self.error = safe(o.get("result") if isinstance(o.get("result"), str) else (self._text(o) or o.get("error") or "Kiro reported an error"))
            elif not self.got_text:
                s = o.get("result") if isinstance(o.get("result"), str) else self._text(o)
                if s:
                    self.got_text = True
                    return [{"type": "text", "delta": s}]
            return []
        self.ignored += 1
        return []

    def _start(self, b: Dict[str, Any]) -> List[Dict[str, Any]]:
        from . import claude_direct, step_labels
        name = tool_name(b.get("name") or b.get("tool") or b.get("tool_name"))
        tid = str(b.get("id") or b.get("tool_use_id") or b.get("call_id") or f"tu{len(self.pending)}")
        inp = b.get("input") if isinstance(b.get("input"), dict) else (b.get("arguments") if isinstance(b.get("arguments"), dict) else (b.get("args") if isinstance(b.get("args"), dict) else {}))
        if name == "plan":
            steps = [str(x)[:160] for x in (inp.get("steps") or []) if str(x).strip()][:10]
            self.pending[tid] = {"name": name, "t0": time.time(), "silent": True}
            return [{"type": "plan", "steps": steps, "assumptions": [str(a)[:160] for a in (inp.get("assumptions") or [])][:6], "intent": str(inp.get("intent") or "")[:80], "provider": "kiro"}] if steps else []
        self.pending[tid] = {"name": name, "t0": time.time()}
        self.tools += 1
        return [{"type": "tool_start", "id": tid, "name": name, "detail": step_labels.technical(name, inp), "purpose": claude_direct._purpose(name, inp)}]

    def _result(self, b: Dict[str, Any]) -> List[Dict[str, Any]]:
        tid = str(b.get("tool_use_id") or b.get("id") or b.get("call_id") or "")
        meta = self.pending.pop(tid, {"name": "tool", "t0": time.time()})
        if meta.get("silent"):
            return []
        res = _payload(b.get("content") if b.get("content") is not None else (b.get("output") if b.get("output") is not None else b.get("result")))
        err = bool(b.get("is_error")) or str(b.get("status") or "").lower() in ("error", "failed") or bool(b.get("error"))
        ok = not err and not (isinstance(res, dict) and res.get("error"))
        out: Dict[str, Any] = {"type": "tool_result", "id": tid, "name": meta["name"], "ok": ok, "ms": int((time.time() - meta["t0"]) * 1000)}
        evs: List[Dict[str, Any]] = []
        if not ok:
            out["error"] = safe((res or {}).get("error") if isinstance(res, dict) else (res or b.get("error") or "tool error"))
        if ok and meta["name"] in ("write_report", "executive_report") and isinstance(res, dict) and res.get("report_id") and ("file:" + res["report_id"]) not in self.seen:
            self.seen.add("file:" + res["report_id"])
            evs.append({"type": "file", "file": {k: res.get(k) for k in ("report_id", "title", "format", "url", "bytes")}})
        if ok and meta["name"] in ("load_chart", "render_chart") and isinstance(res, dict) and isinstance(res.get("chart"), dict):
            key = "chart:" + json.dumps(res["chart"], sort_keys=True, default=str)[:400]
            if key not in self.seen:
                self.seen.add(key)
                evs.append({"type": "chart", "spec": res["chart"]})
        if isinstance(res, dict) and res.get("query_id"):
            self.seen.add(res["query_id"])
            if res.get("columns") is not None:
                out["query"] = {"query_id": res.get("query_id"), "sql": res.get("sql") or "", "columns": res.get("columns") or [], "rows": (res.get("rows") or [])[:25],
                                "row_count": res.get("row_count") or len(res.get("rows") or []), "truncated": bool(res.get("truncated")), "elapsed_ms": res.get("elapsed_ms") or 0,
                                "total": res.get("total"), "env": res.get("env") or self.ctx.get("env"), "source": res.get("source") or "", "tables": res.get("tables") or [],
                                "retrieved_at": res.get("retrieved_at") or 0, "purpose": res.get("purpose") or ""}
        return [out] + evs


def parse_line(line: str) -> Optional[Dict[str, Any]]:
    s = _ANSI.sub("", line).strip()
    if not s.startswith("{"):
        return None
    try:
        o = json.loads(s)
    except ValueError:
        return None
    return o if isinstance(o, dict) else None


# ---------------------------------------------------------------- the run
def system_note(ctx: Dict[str, Any]) -> str:
    """Spectrum's method, with the tool names Kiro shows (it has no --append-system-prompt that we can rely on, so the method rides on stdin ahead of the question)."""
    from . import claude_direct
    s = claude_direct.system_prompt(ctx)
    ref = _cli().get("mcp_tool_ref") or "@spectrum"
    return s.replace("(full names: mcp__spectrum__<tool>)", f"(Kiro lists them under {ref})").replace("`spectrum` MCP server", "Spectrum MCP server")


def run(question: str, ctx: Dict[str, Any], cancelled: Callable[[], bool]) -> Iterator[Dict[str, Any]]:
    """Same wrapper as claude_direct.run: voice rules and trust labels (a {verified} line must cite an id this run produced)."""
    from . import voice
    known = ctx.setdefault("_seen_ids", set())
    scrub = voice.Scrubber(known=known)
    for ev in _run_raw(question, ctx, cancelled):
        for q in (ev.get("query"), ev if ev.get("type") == "query" else None):
            if isinstance(q, dict) and q.get("query_id"):
                known.add(q["query_id"])
        if ev.get("type") == "text":
            t = scrub.feed(ev.get("delta") or "")
            if t:
                yield {**ev, "delta": t}
            continue
        if ev.get("type") in ("done", "error"):
            rest = scrub.flush()
            if rest:
                yield {"type": "text", "delta": rest}
        yield ev
    rest = scrub.flush()
    if rest:
        yield {"type": "text", "delta": rest}


def _run_raw(question: str, ctx: Dict[str, Any], cancelled: Callable[[], bool]) -> Iterator[Dict[str, Any]]:
    actor = ctx["actor"]
    token = secrets.get(actor, KIND)
    if not token:
        yield {"type": "error", "text": "No Kiro API key connected"}
        return
    if not binary():
        yield {"type": "error", "text": "The Kiro CLI is not installed on this server"}
        return
    from . import claude_direct, intent_router, mcp_server
    ctx["route"] = intent_router.classify(question, has_history=bool(ctx.get("recent_turns")), has_attachment=bool(ctx.get("attachments")))
    yield {"type": "route", "intent": ctx["route"]["intent"], "build_document": ctx["route"]["build_document"]}
    tools = tools_enabled()
    page = {k: ctx.get(k) for k in claude_direct.PAGE_KEYS if ctx.get(k)}
    if tools:
        ctx["_events"] = mcp_server.events_file(actor)
    body = claude_direct.build_prompt(question, ctx, ctx.get("evidence") or [], page, tools)
    prompt = "[Operating instructions]\n" + system_note(ctx if tools else {**ctx}) + "\n[End of operating instructions]\n\n" + body if tools else body
    pick = ctx.get("pick") or {}
    choice = route_model(actor, ctx["route"]["intent"], str(pick.get("mode") or ""), len(prompt))
    model = choice["model"]
    ctx["_kiro_model"], ctx["_kiro_tier"] = model, choice["tier"]
    yield {"type": "status", "text": f"Kiro {model or 'Auto'}: {choice['reason']}"}
    home = person_home(actor)
    lim = ctx.get("limits") or {}
    mcp_path = agent_path = None
    name = "spectrum-" + hashlib.sha1(f"{actor}{time.time()}".encode()).hexdigest()[:8]
    t0 = time.time()
    st: Dict[str, Any] = {"usage": {"amount": None, "input_tokens": None, "output_tokens": None}, "tools": 0, "done": False, "err": "aborted"}
    proc = None
    try:
        mcp_cfg = None
        if tools:
            denied = intent_router.denied_tools(ctx["route"], "spectrum")
            mcp_cfg = mcp_server.mcp_config(actor, ctx["env"], ctx.get("connection"), events_path=ctx.get("_events"), max_calls=int(lim.get("max_turns") or 30),
                                            budget_sec=int(lim.get("time_budget_sec") or 600), db_links=ctx.get("db_links"))
            if denied:
                mcp_cfg["mcpServers"][mcp_server.SERVER_NAME]["env"]["SO_MCP_DENY"] = ",".join(denied)
        agent_path = write_agent(home, name, agent_config(name, mcp_cfg))
        try:
            proc = subprocess.Popen(build_cmd(model, name, tools and bool(mcp_cfg)), env=_env(token, actor), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, bufsize=1, cwd=os.path.join(home, "work"))
        except OSError as exc:
            yield {"type": "error", "text": safe(exc, token)}
            return
        for ev in _stream(proc, prompt, ctx, cancelled, t0, st, token, lim):
            yield ev
    finally:
        try:
            if proc is not None and proc.poll() is None:
                proc.kill()
        except OSError:
            pass
        for p in (agent_path, mcp_path):
            try:
                if p and os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass
        try:
            if ctx.get("_events") and os.path.exists(ctx["_events"]):
                os.remove(ctx["_events"])
        except OSError:
            pass
        ctx["_cost"] = 0.0
        ctx["_completed"] = bool(st["done"])
        try:
            record_usage(actor, ctx.get("env") or "", model, choice["tier"], st["usage"], choice["reason"] + ("" if st["done"] else " (stopped early)"))
            store.audit("copilot", "KIRO_DIRECT", actor=actor, env=ctx.get("env"), detail={"model": model or "auto", "tier": choice["tier"], "credits": st["usage"].get("amount"),
                                                                                           "ms": int((time.time() - t0) * 1000), "ok": st["done"] and not st["err"], "tools": st["tools"], "agent": tools})
        except Exception:  # noqa: BLE001
            pass


def route_model(actor: str, intent: str, mode: str, prompt_chars: int) -> Dict[str, Any]:
    return kiro_models.route(intent=intent, mode=mode, prompt_chars=prompt_chars, selected=prefs(actor)["kiro_model"], owner=actor)


def _stream(proc, prompt: str, ctx: Dict[str, Any], cancelled: Callable[[], bool], t0: float, st: Dict[str, Any], token: str, lim: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    from . import claude_direct
    side = claude_direct._SideChannel(ctx.get("_events"))
    mapper = Mapper(ctx)
    try:
        proc.stdin.write(prompt)
        proc.stdin.close()
    except OSError:
        pass
    deadline = t0 + int(lim.get("time_budget_sec") or _cli().get("timeout_sec") or 600)
    lines: "queue.Queue[Optional[str]]" = queue.Queue()
    err_tail: List[str] = []
    plain: List[str] = []

    def _pump() -> None:
        try:
            for ln in proc.stdout:
                lines.put(ln)
        except (OSError, ValueError):
            pass
        finally:
            lines.put(None)

    def _pump_err() -> None:
        try:
            for ln in proc.stderr or []:
                err_tail.append(ln)
                del err_tail[:-50]
        except (OSError, ValueError):
            pass
    threading.Thread(target=_pump, daemon=True).start()
    threading.Thread(target=_pump_err, daemon=True).start()
    seen = mapper.seen

    def drain():
        for e in side.read():
            k = e.get("kind")
            if k == "query" and e.get("query_id") and e["query_id"] not in seen:
                seen.add(e["query_id"])
                yield {"type": "query", "query": {kk: e.get(kk) for kk in ("query_id", "sql", "columns", "rows", "row_count", "truncated", "elapsed_ms", "env", "source", "tables", "retrieved_at", "purpose")}}
            elif k == "chart" and isinstance(e.get("spec"), dict):
                key = "chart:" + json.dumps(e["spec"], sort_keys=True, default=str)[:400]
                if key not in seen:
                    seen.add(key)
                    yield {"type": "chart", "spec": e["spec"]}
            elif k == "questions" and isinstance(e.get("questions"), dict) and e["questions"].get("questions") and ("q:" + str(e["questions"].get("set_id"))) not in seen:
                seen.add("q:" + str(e["questions"].get("set_id")))
                yield {"type": "questions", "questions": e["questions"]}
            elif k == "file" and isinstance(e.get("file"), dict) and e["file"].get("report_id") and ("file:" + e["file"]["report_id"]) not in seen:
                seen.add("file:" + e["file"]["report_id"])
                yield {"type": "file", "file": e["file"]}
    err: Optional[str] = None
    try:
        while True:
            try:
                line = lines.get(timeout=0.5)
            except queue.Empty:
                if cancelled():
                    proc.kill()
                    st["err"] = "cancelled"
                    yield from drain()
                    yield {"type": "cancelled"}
                    return
                if time.time() > deadline:
                    proc.kill()
                    err = "Kiro ran past the time budget"
                    break
                yield from drain()
                continue
            if line is None:
                break
            if cancelled():
                proc.kill()
                st["err"] = "cancelled"
                yield {"type": "cancelled"}
                return
            if time.time() > deadline:
                proc.kill()
                err = "Kiro ran past the time budget"
                break
            o = parse_line(line)
            if o is None:
                clean = _ANSI.sub("", line).rstrip("\n")
                if clean.strip():
                    plain.append(clean)
                continue
            for ev in mapper.feed(o):
                yield ev
                if ev.get("type") == "tool_result":
                    yield from drain()
        proc.wait(timeout=10)
    except Exception as exc:  # noqa: BLE001
        err = safe(exc, token)
    finally:
        try:
            if proc.poll() is None:
                proc.kill()
        except OSError:
            pass
    if not mapper.got_text and plain and not err:
        txt = "\n".join(plain).strip()                      # stream-json gave no text: the plain stdout is the answer (documented non-interactive behaviour)
        if txt:
            mapper.got_text = True
            yield {"type": "text", "delta": txt[:20000]}
    yield from drain()
    err = err or mapper.error
    if proc.returncode not in (0, None) and not mapper.got_text and not err:
        tail = [x for x in _ANSI.sub("", "".join(err_tail)).strip().splitlines() if x.strip()]
        err = safe(tail[-1] if tail else f"Kiro exited with code {proc.returncode}", token)
    st["usage"], st["tools"], st["err"] = mapper.usage, mapper.tools, err
    if err:
        yield {"type": "error", "text": safe(err, token)}
    st["done"] = True
    u = mapper.usage
    yield {"type": "done", "cost_usd": 0.0, "usage": {k: v for k, v in (("input_tokens", u.get("input_tokens")), ("output_tokens", u.get("output_tokens"))) if v is not None},
           "kiro_usage": {"unit": kiro_models.config()["usage"].get("unit") or "credits", "amount": u.get("amount"), "reported": u.get("amount") is not None,
                           "model": ctx.get("_kiro_model") or "auto", "tier": ctx.get("_kiro_tier") or ""},
           "elapsed_sec": round(time.time() - t0, 1), "tools": mapper.tools}


def complete(email: str, prompt: str, *, model: str = "", timeout: int = 300, _token: str = "") -> Dict[str, Any]:
    """One no-tools prompt answered by Kiro with THIS person's key. The prompt goes on stdin (never argv). Returns {text, usage, model, ms}."""
    token = _token or secrets.get(email, KIND)
    if not token:
        raise KiroError("Connect your Kiro API key first.")
    name = "spectrum-" + hashlib.sha1(f"{email}{time.time()}".encode()).hexdigest()[:8]
    home = person_home(email)
    path = write_agent(home, name, agent_config(name, None))
    t0 = time.time()
    try:
        r = _run_simple(build_cmd(model, name, False)[1:], token, email, timeout, stdin=prompt)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    mapper = Mapper({})
    plain: List[str] = []
    for ln in (r.stdout or "").splitlines():
        o = parse_line(ln)
        if o is None:
            if _ANSI.sub("", ln).strip():
                plain.append(_ANSI.sub("", ln).rstrip())
            continue
        for ev in mapper.feed(o):
            if ev.get("type") == "text":
                plain.append("\x00" + ev["delta"])
    text = "".join(p[1:] for p in plain if p.startswith("\x00")) or "\n".join(p for p in plain if not p.startswith("\x00"))
    if r.returncode != 0 or mapper.error:
        tail = [x for x in _ANSI.sub("", r.stderr or "").strip().splitlines() if x.strip()]
        raise KiroError(safe(mapper.error or (tail[-1] if tail else f"Kiro exited with code {r.returncode}"), token))
    record_usage(email, "", model, "test", mapper.usage, "Test connection")
    return {"text": text.strip(), "usage": {"unit": kiro_models.config()["usage"].get("unit") or "credits", "amount": mapper.usage.get("amount")}, "model": model or "auto",
            "ms": int((time.time() - t0) * 1000)}
