"""Kiro CLI, run AS THE SIGNED-IN PERSON with their own Kiro login (and so their own Kiro credits).

One kiro-cli binary is installed once (SO_KIRO_BIN, default /opt/kiro-cli/bin/kiro-cli). Everything a person owns lives in a private folder:

    <SO_KIRO_ROOT>/users/<hash of email>/home/          HOME + XDG_*: this person's Kiro login, settings and chat history
    <SO_KIRO_ROOT>/users/<hash of email>/work/c<id>/    one working folder per Spectrum conversation (--resume picks up THIS folder's chat)

Nothing is shared: the process gets an allow-listed environment (no Spectrum, database, AWS or Anthropic variables) and a HOME that is that
person's folder, so `kiro-cli whoami` and every chat use that person's login. Spectrum never reads or stores a Kiro token; Kiro keeps it
inside the person's home folder.

One-shot form:  kiro-cli chat --no-interactive --trust-tools=<list> [--resume] "<prompt>"
Version 2 (SO_KIRO_TOOLS=1, the default): Spectrum's own read-only MCP server (mcp_server.py, the one Claude uses) is written for the run to
<work folder>/.kiro/settings/mcp.json and ONLY its tools are trusted (@spectrum or @spectrum/<tool> per the message's intent), so Kiro can query
the warehouse and Jira read-only but can never run a shell command or touch files, and cannot stall on an approval prompt.
SO_KIRO_TOOLS=0 trusts nothing (`--trust-tools=`): Kiro answers in text only.
The whole process group is killed on Stop or timeout.
"""
from __future__ import annotations

import codecs
import hashlib
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
from urllib.parse import urlparse

from ..platform import secrets, store
from ..resiliency import warehouse as wh

KIND = "kiro"
DEFAULT_BIN = "/opt/kiro-cli/bin/kiro-cli"
DEFAULT_START_URL = "https://charter-cloud-connect.awsapps.com/start"
DEFAULT_REGION = "us-east-1"
MAX_PROMPT = 100_000          # one argv entry may not exceed ~128 KB on Linux
# A larger request (a big mapping workbook, many samples) goes to Kiro on standard input instead: `kiro-cli chat --no-interactive` with no prompt
# argument reads the whole of a piped stdin as the instruction (kiro.dev/docs/cli/headless). SO_KIRO_STDIN=0 turns that off (the request is then refused as before).


def stdin_max() -> int:
    """The most one request may hold when it is piped (bytes). SO_KIRO_MAX_PROMPT_KB, default 4000 (4 MB, also the most it can be set to); never
    below what argv already carries. This is what the app will hand to Kiro: the model behind Kiro has its own, usually smaller, limit and answers
    with its own message when a request is over it."""
    if (os.environ.get("SO_KIRO_STDIN") or "1").strip().lower() in ("0", "off", "false", "no"):
        return MAX_PROMPT
    try:
        kb = int(os.environ.get("SO_KIRO_MAX_PROMPT_KB") or 4000)
    except ValueError:
        kb = 4000
    return max(MAX_PROMPT, min(kb, 4000) * 1000)

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]"                       # CSI: colours, cursor moves, erase
                   r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"            # OSC: titles, hyperlinks
                   r"|\x1b[PX^_][^\x1b]*\x1b\\"                     # DCS / SOS / PM / APC strings, up to their terminator
                   r"|\x1b[()*+][0-9A-Za-z]"                        # character-set selection, e.g. ESC ( B after a reset
                   r"|\x1b[=>78c]")                                 # keypad mode, save / restore cursor, reset
# An ESC followed by a letter is NOT treated as a two-character control: it used to be (ESC + any capital letter), which swallowed the first letter of a
# word whenever a bare ESC came straight before it ("The" arrived as "he"). A bare ESC is dropped by _CTRL and the letter after it is kept.
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_URL = re.compile(r"https?://[^\s\"'<>]+")
_CODE = re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4}\b")
_LOGIN_HINT = re.compile(r"not logged in|log ?in|sign ?in|expired|unauthori[sz]ed|token|credential", re.I)
_LINK_OK = (".awsapps.com", ".amazonaws.com", ".amazon.com", ".aws", ".kiro.dev", ".amazoncognito.com", ".awsstatic.com")

# The CLI needs a shell-like environment and the proxy / CA settings, nothing else.
_CLI_ENV = {"PATH", "LANG", "TZ", "USER", "LOGNAME", "SHELL", "NODE_EXTRA_CA_BUNDLE", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE",
            "CURL_CA_BUNDLE", "AWS_CA_BUNDLE", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy", "SYSTEMROOT"}


class KiroError(RuntimeError):
    pass


# ---------------------------------------------------------------- settings

def binary() -> Optional[str]:
    for want in (os.environ.get("SO_KIRO_BIN"), DEFAULT_BIN, "kiro-cli"):
        if not want:
            continue
        found = shutil.which(want) or (want if os.path.isabs(want) and os.access(want, os.X_OK) else None)
        if found:
            return found
    return None


def start_url() -> str:
    return (os.environ.get("SO_KIRO_START_URL") or DEFAULT_START_URL).strip()


def region() -> str:
    return (os.environ.get("SO_KIRO_REGION") or DEFAULT_REGION).strip()


def _model() -> str:
    m = (os.environ.get("SO_KIRO_MODEL") or "").strip()
    return m if re.fullmatch(r"[A-Za-z0-9._:\-]{1,80}", m) else ""


def _run_model(m: Optional[str]) -> str:
    """A per-run model id (SO_KIRO_MODEL_PICK), accepted only in the same safe shape as SO_KIRO_MODEL; '' means "do not pass one"."""
    m = (m or "").strip()
    return m if re.fullmatch(r"[A-Za-z0-9._:\-]{1,80}", m) else ""


def run_timeout() -> int:
    return max(30, min(int(os.environ.get("SO_KIRO_RUN_SEC") or 600), 3600))


def tools_enabled() -> bool:
    """Version 2: Kiro works through Spectrum's read-only MCP server, like Claude does. SO_KIRO_TOOLS=0 goes back to text-only answers."""
    return (os.environ.get("SO_KIRO_TOOLS") or "1").strip().lower() not in ("0", "off", "no", "false")


def max_calls() -> int:
    return max(5, min(int(os.environ.get("SO_KIRO_MAX_CALLS") or 30), 100))


# `python -c` wrapper: Kiro's server entry has no `cwd`, so the server changes into backend/ itself, then runs exactly what
# `python -m app.copilot.mcp_server` runs.
_MCP_BOOT = ("import os,sys,runpy;os.chdir(sys.argv[1]);sys.argv=['mcp_server'];"
             "runpy.run_module('app.copilot.mcp_server',run_name='__main__')")


def _db_password_env(ctx: Dict[str, Any]) -> Dict[str, str]:
    """The password variable of the person's chosen connection and of the environment's metadata connection, nothing else (as the Data Analysis
    Agent's runtime does for its tool server). config/databases.yaml names the variable (password_env); its value is in the web server's environment."""
    out: Dict[str, str] = {}
    try:
        from .. import database
        env = ctx["env"]
        conns = database._connections_of(env)
        names: List[str] = []
        for want in (ctx.get("connection"), None):               # the chosen connection, then the metadata one
            try:
                names.append(database._resolve_connection(env, want)[0])
            except Exception:  # noqa: BLE001
                continue
        for n in dict.fromkeys(names):
            var = (conns.get(n) or {}).get("password_env")
            if var and os.environ.get(var):
                out[var] = os.environ[var]
    except Exception:  # noqa: BLE001 - no password variable found: the tools run as before and report the connection error
        pass
    return out


def build_tools(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """The MCP server config and the trust list for one run. Same server, same per-person / per-environment binding and same
    least-privilege rule (tools the message's intent may not call are left out) as the Claude path."""
    from . import intent_router, mcp_server, tool_registry
    lim = ctx.get("limits") or {}                              # Fast lowers both (providers.KiroProvider); Auto and Deep keep the configured budget
    calls = max(1, min(int(lim.get("max_turns") or max_calls()), max_calls()))
    secs = max(30, min(int(lim.get("time_budget_sec") or run_timeout()), run_timeout()))
    cfg = mcp_server.mcp_config(ctx["actor"], ctx["env"], ctx.get("connection"), events_path=ctx.get("_events"), max_calls=calls,
                                budget_sec=secs, db_links=ctx.get("db_links"), depth=ctx.get("depth"))
    name = mcp_server.SERVER_NAME
    srv = cfg["mcpServers"][name]
    senv = dict(srv.get("env") or {})
    senv.update(_db_password_env(ctx))                       # the tool server strips every *PASSWORD* variable; it needs its own connection's one to reach Oracle
    server = {"command": srv["command"], "args": ["-c", _MCP_BOOT, srv.get("cwd") or ""], "env": senv}
    denied = set(intent_router.denied_tools(ctx.get("route") or {}, "spectrum"))
    if denied:
        trust = ",".join(f"@{name}/{t}" for t in sorted(tool_registry.tools("spectrum") - denied))
    else:
        trust = f"@{name}"
    return {"config": {"mcpServers": {name: server}}, "trust": trust, "server": name}


# ---------------------------------------------------------------- per-person folders and environment

def root() -> Path:
    return Path(os.environ.get("SO_KIRO_ROOT") or (store.data_dir() / "kiro"))


def person_key(email: str) -> str:
    who = (email or "").strip().lower()
    if not who:
        raise KiroError("No signed-in user")
    return hashlib.sha256(who.encode()).hexdigest()[:24]


def _private(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p, 0o700)
    except OSError:
        pass
    return p


def user_dir(email: str) -> Path:
    d = _private(_private(_private(root()) / "users") / person_key(email))
    _private(d / "home")
    _private(d / "home" / "tmp")
    _private(d / "work")
    return d


def work_dir(email: str, conversation_id: Any) -> Path:
    return _private(user_dir(email) / "work" / f"c{int(conversation_id or 0)}")


def env_for(email: str) -> Dict[str, str]:
    home = user_dir(email) / "home"
    env = {k: v for k, v in os.environ.items() if (k in _CLI_ENV or k.startswith("LC_"))}
    env.update({"HOME": str(home), "XDG_DATA_HOME": str(home / ".local" / "share"), "XDG_CONFIG_HOME": str(home / ".config"),
                "XDG_CACHE_HOME": str(home / ".cache"), "XDG_STATE_HOME": str(home / ".local" / "state"), "TMPDIR": str(home / "tmp"),
                "NO_COLOR": "1", "TERM": "dumb"})
    return env


# ---------------------------------------------------------------- text cleanup

def clean(text: str) -> str:
    t = _ANSI.sub("", text or "").replace("\r\n", "\n").replace("\r", "")
    return _CTRL.sub("", t)


def _drain(buf: str) -> Tuple[str, str]:
    """Text that is safe to send now, and the tail to keep (an escape sequence that has not finished arriving)."""
    s = _ANSI.sub("", buf).replace("\r\n", "\n").replace("\r", "")
    i = s.find("\x1b")
    if i >= 0:
        return _CTRL.sub("", s[:i]), s[i:]
    return _CTRL.sub("", s), ""


def _scrub(msg: str, limit: int = 300) -> str:
    return clean(msg).strip()[-limit:]


# ---------------------------------------------------------------- identity

def _identity(data: Any) -> Optional[str]:
    if isinstance(data, dict):
        for k in ("email", "emailAddress", "userEmail", "username", "userName"):
            v = data.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip().lower()
        for v in data.values():
            r = _identity(v)
            if r:
                return r
    elif isinstance(data, list):
        for v in data:
            r = _identity(v)
            if r:
                return r
    return None


def whoami(email: str, timeout: int = 25) -> Dict[str, Any]:
    """kiro-cli whoami in THIS person's environment. ok=False when they are not signed in."""
    b = binary()
    if not b:
        return {"ok": False, "reason": "Kiro CLI is not installed on this server."}
    try:
        r = subprocess.run([b, "whoami", "--format", "json"], env=env_for(email), cwd=str(user_dir(email) / "home"), capture_output=True,
                           text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": "Kiro did not answer in time."}
    except OSError as exc:
        return {"ok": False, "reason": _scrub(str(exc))}
    out = clean(r.stdout).strip()
    if r.returncode != 0 or re.search(r"not logged in", out, re.I):
        return {"ok": False, "reason": _scrub(out or r.stderr or "Not signed in to Kiro", 200)}
    try:
        data = json.loads(out)
    except ValueError:
        data = None
    return {"ok": True, "identity": _identity(data), "raw": data if data is not None else out[:200]}


def connected(email: str) -> bool:
    return bool(secrets.get(email, KIND))


def has_session(email: str, conversation_id: Any) -> bool:
    """True when Kiro already has a chat in this conversation's folder (the next request resumes it)."""
    try:
        return (work_dir(email, conversation_id) / ".started").exists()
    except (KiroError, OSError, ValueError):
        return False


def available(email: str) -> Optional[str]:
    """None when Kiro can run for this person, else why not."""
    if wh.is_demo():
        return "DEMO mode uses the deterministic investigator"
    if not binary():
        return "Kiro CLI was not found on this server. Set SO_KIRO_BIN in backend/.env."
    if not connected(email):
        return "Connect your Kiro account first (Kiro card)"
    return None


def check_session(email: str) -> Tuple[bool, str]:
    """Run before every request: the person must still be signed in, and as the same Kiro identity as when they connected."""
    w = whoami(email)
    if not w["ok"]:
        return False, "Your Kiro sign-in is missing or has expired. Reconnect Kiro in the Kiro card."
    stored = (secrets.status(email, KIND).get("account") or "").lower()
    if w.get("identity") and "@" in stored and w["identity"] != stored:
        return False, "Your Kiro account changed since you connected it. Reconnect Kiro in the Kiro card."
    return True, ""


# ---------------------------------------------------------------- credits (this person's own Kiro plan)
# Kiro reports credits through its own `/usage` command. It must run on the V2 engine (`--agent-engine=v2`): on the V3 engine the same words are
# sent to the model as an ordinary prompt, which is a billed turn that returns no numbers. So this is never run without the pin, and an
# answer that does not parse is reported as "unavailable" and never retried.
CREDIT_LIMIT_DEFAULT = 1000.0
_BOX = re.compile(r"[\u2500-\u257f\u2580-\u259f|]")
_USED_OF = re.compile(r"([0-9][0-9,]*(?:\.[0-9]+)?)\s+of\s+([0-9][0-9,]*(?:\.[0-9]+)?)\s+(?:credits\s+)?covered", re.I)
_PCT = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*%")
_RESET = re.compile(r"resets?\s+on\s+([0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,2}/[0-9]{1,2}(?:/[0-9]{2,4})?)", re.I)
_PLAN = re.compile(r"\bKIRO[ \t]+[A-Z][A-Z+]*\b\+?(?:[ \t]+[A-Z+]+\b\+?)?")
_BONUS = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*/\s*([0-9]+(?:\.[0-9]+)?)\s+credits\s+used(?:,?\s*expires\s+in\s+([0-9]+)\s+days)?", re.I)
_USAGE_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_USAGE_LOCK = threading.Lock()


def credit_limit() -> float:
    try:
        return max(1.0, float(os.environ.get("SO_KIRO_CREDIT_LIMIT") or CREDIT_LIMIT_DEFAULT))
    except ValueError:
        return CREDIT_LIMIT_DEFAULT


def parse_usage(text: str) -> Dict[str, Any]:
    """Kiro's `/usage` report -> numbers. {'ok': False} when it does not look like a usage report (never guesses)."""
    t = _BOX.sub(" ", clean(text or ""))
    m = _USED_OF.search(t)
    pct = _PCT.search(t)
    if not m and not pct:
        return {"ok": False, "reason": "Kiro did not return a usage report"}
    cap = credit_limit()
    limit = float(m.group(2).replace(",", "")) if m else cap
    used = float(m.group(1).replace(",", "")) if m else round(float(pct.group(1)) * limit / 100.0, 2)
    if cap and limit > cap:                                            # the plan may cover more, but the ceiling set for Spectrum is the maximum
        limit = cap
    out: Dict[str, Any] = {"ok": True, "used": round(used, 2), "limit": round(limit, 2), "remaining": round(max(limit - used, 0.0), 2),
                           "percent": round(min(used / limit * 100.0, 100.0), 1) if limit else 0.0,
                           # where the limit came from: Kiro's own "X of Y covered" line, or the SO_KIRO_CREDIT_LIMIT ceiling when the report gave only a percentage
                           # (then `used` is that percentage of the ceiling, so the UI marks it approximate rather than showing it as exact)
                           "limit_source": "kiro" if m else "configured", "approximate": not m}
    r = _RESET.search(t)
    if r:
        out["resets_on"] = r.group(1)
    p = _PLAN.search(t)
    if p:
        out["plan"] = p.group(0).strip()
    b = _BONUS.search(t)
    if b:
        out["bonus"] = {"used": float(b.group(1)), "limit": float(b.group(2)), "expires_in_days": int(b.group(3)) if b.group(3) else None}
    return out


def _ts(s: Any) -> float:
    """RFC-3339 (nanosecond precision) -> epoch seconds; 0 when it cannot be read."""
    import datetime as _dt
    try:
        t = str(s).strip().replace("Z", "+00:00")
        m = re.match(r"(.*?\.\d{1,6})\d*(\+.*|-\d\d:\d\d)?$", t)
        if m:
            t = m.group(1) + (m.group(2) or "+00:00")
        d = _dt.datetime.fromisoformat(t)
        if d.tzinfo is None:
            d = d.replace(tzinfo=_dt.timezone.utc)
        return d.timestamp()
    except (ValueError, TypeError):
        return 0.0


def run_credits(email: str, since: float) -> Optional[Dict[str, Any]]:
    """Credits Kiro charged for the turns that finished at or after `since` (epoch seconds), read from THIS person's own Kiro session files
    (exact, no delay, unlike the `/usage` report). Two layouts exist: the V2 engine's sidecars (sessions/cli/*.json, metering_usage per turn) and the
    V3 engine's messages.jsonl (usage_summary per turn). None when neither is found, so the caller never shows a made-up figure."""
    base = user_dir(email) / "home" / ".kiro" / "sessions"
    if not base.is_dir():
        return None
    total, turns, seen_file = 0.0, 0, False
    floor = since - 2.0                                           # a file written at the end of the run has an mtime just after `since`
    try:
        for p in (base / "cli").glob("*.json"):
            if p.stat().st_mtime < floor:
                continue
            try:
                d = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            except (OSError, ValueError):
                continue
            seen_file = True
            for t in ((d.get("session_state") or {}).get("conversation_metadata") or {}).get("user_turn_metadatas") or []:
                if _ts(t.get("end_timestamp")) >= since - 1.0:
                    turns += 1
                    total += sum(float(m.get("value") or 0) for m in (t.get("metering_usage") or []) if isinstance(m, dict))
        for p in base.glob("*/sess_*/messages.jsonl"):
            if p.stat().st_mtime < floor:
                continue
            seen_file = True
            with open(p, "r", encoding="utf-8", errors="replace") as fh:
                for ln in fh:
                    if '"usage_summary"' not in ln:
                        continue
                    try:
                        ev = json.loads(ln)
                    except ValueError:
                        continue
                    pl = ev.get("payload") or {}
                    if pl.get("type") == "usage_summary" and _ts(ev.get("timestamp")) >= since - 1.0:
                        turns += 1
                        total += sum(float(s.get("usage") or 0) for s in (pl.get("promptTurnSummaries") or []) if isinstance(s, dict))
    except OSError:
        return None
    return {"credits": round(total, 3), "turns": turns} if seen_file and turns else None


def activity(email: str) -> Dict[str, Any]:
    """What this person's Spectrum runs on Kiro cost: today, this month and the last runs (from the per-run record written after each answer).
    Their whole Kiro account may have been used elsewhere too, so the plan total comes from usage(); this is the part Spectrum caused."""
    now = time.time()
    lt = time.localtime(now)
    day0 = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    mon0 = time.mktime((lt.tm_year, lt.tm_mon, 1, 0, 0, 0, 0, 0, -1))
    try:
        rows = store.rows("SELECT at, detail FROM so_audit WHERE actor = ? AND action = 'KIRO_CREDITS' AND at >= ? ORDER BY at DESC LIMIT 1000", (email, mon0))
    except Exception:  # noqa: BLE001 - the meter works without the history
        return {}
    out: Dict[str, Any] = {"today": {"credits": 0.0, "runs": 0}, "month": {"credits": 0.0, "runs": 0}, "recent": []}
    for r in rows:
        try:
            d = json.loads(r.get("detail") or "{}")
        except (ValueError, TypeError):
            d = {}
        c = d.get("used_run")
        c = float(c) if isinstance(c, (int, float)) else None
        at = float(r.get("at") or 0)
        out["month"]["runs"] += 1
        out["month"]["credits"] += c or 0.0
        if at >= day0:
            out["today"]["runs"] += 1
            out["today"]["credits"] += c or 0.0
        if len(out["recent"]) < 5:
            out["recent"].append({"at": at, "credits": c})
    for k in ("today", "month"):
        out[k]["credits"] = round(out[k]["credits"], 2)
    out["last"] = out["recent"][0] if out["recent"] else None
    return out


def usage(email: str, force: bool = False) -> Dict[str, Any]:
    """This person's credits right now, read from their own Kiro (cached for SO_KIRO_USAGE_TTL seconds, default 60; force=True re-reads)."""
    key = person_key(email)
    ttl = max(5, int(os.environ.get("SO_KIRO_USAGE_TTL") or 60))
    now = time.time()
    with _USAGE_LOCK:
        hit = _USAGE_CACHE.get(key)
    if hit and not force and now - hit[0] < (ttl if hit[1].get("ok") else min(ttl, 30)):
        return {**hit[1], "cached": True}
    b = binary()
    if not b:
        return {"ok": False, "reason": "Kiro CLI is not installed on this server."}
    try:
        r = subprocess.run([b, "chat", "--no-interactive", "--agent-engine=v2", "/usage"], env=env_for(email), cwd=str(work_dir(email, 0)),
                           capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        res = parse_usage((r.stdout or "") + "\n" + (r.stderr or ""))
        if not res["ok"] and re.search(r"not logged in|log ?in", (r.stdout or "") + (r.stderr or ""), re.I):
            res = {"ok": False, "reason": "Your Kiro sign-in is missing or has expired."}
    except subprocess.TimeoutExpired:
        res = {"ok": False, "reason": "Kiro did not report usage in time."}
    except (OSError, KiroError) as exc:
        res = {"ok": False, "reason": _scrub(str(exc))}
    res["checked_at"] = now
    with _USAGE_LOCK:
        _USAGE_CACHE[key] = (now, res)
    return {**res, "cached": False}


def insight_engine() -> str:
    """The SERVER DEFAULT agent for the Insight Agent (the Analyst): "claude" (default, unchanged) or "kiro" (SO_INSIGHT_ENGINE=kiro).
    What answers for one person is engine_for(email): their own choice when they made one, else this default."""
    return "kiro" if (os.environ.get("SO_INSIGHT_ENGINE") or "").strip().lower() == "kiro" else "claude"


ENGINES = ("claude", "kiro")
_ENGINE_READY = False


def engine_locked() -> bool:
    """SO_INSIGHT_ENGINE_LOCK=1: an administrator pinned the engine; SO_INSIGHT_ENGINE applies to everyone and nobody can switch."""
    return (os.environ.get("SO_INSIGHT_ENGINE_LOCK") or "").strip().lower() in ("1", "true", "yes", "on")


def _engine_table() -> None:
    global _ENGINE_READY
    if not _ENGINE_READY:
        store.exec_("CREATE TABLE IF NOT EXISTS so_engine_prefs (owner TEXT PRIMARY KEY, engine TEXT NOT NULL, updated_at REAL)")
        _ENGINE_READY = True


def reset_engine_cache() -> None:        # tests switch data directories
    global _ENGINE_READY
    _ENGINE_READY = False


def engine_choice(email: str) -> Optional[str]:
    """The engine this person chose ("claude" or "kiro"), or None when they never chose (the server default applies)."""
    if not (email or "").strip():
        return None
    try:
        _engine_table()
        r = store.one("SELECT engine FROM so_engine_prefs WHERE owner = ?", (email.strip().lower(),))
    except Exception:  # noqa: BLE001 - a store problem must never break an answer: the server default applies
        return None
    e = str((r or {}).get("engine") or "").strip().lower()
    return e if e in ENGINES else None


def engine_for(email: str) -> str:
    """Which agent answers for THIS person: their own choice when they made one, else the server default (SO_INSIGHT_ENGINE).
    SO_INSIGHT_ENGINE_LOCK=1 makes the server default apply to everyone. Neither engine's stored connection is touched by the choice."""
    if engine_locked():
        return insight_engine()
    return engine_choice(email) or insight_engine()


def set_engine(email: str, engine: str) -> str:
    """Save this person's choice. ValueError for an unknown engine, PermissionError when an administrator locked the engine."""
    e = str(engine or "").strip().lower()
    if e not in ENGINES:
        raise ValueError("Choose claude or kiro.")
    if not (email or "").strip():
        raise ValueError("No user.")
    if engine_locked():
        raise PermissionError("The AI engine is set by your administrator for everyone.")
    _engine_table()
    store.exec_("INSERT INTO so_engine_prefs (owner, engine, updated_at) VALUES (?,?,?) ON CONFLICT(owner) DO UPDATE SET engine=excluded.engine, updated_at=excluded.updated_at",
                (email.strip().lower(), e, time.time()))
    return e


def status(email: str) -> Dict[str, Any]:
    s = secrets.status(email, KIND)
    return {"insight_engine": engine_for(email), "installed": bool(binary()), "demo": wh.is_demo(), "connected": bool(s.get("connected")), "account": s.get("account") or "",
            "connected_at": s.get("connected_at"), "start_url": start_url(), "region": region(), "login": login_status(email),
            "reason": available(email), "tools": "spectrum" if tools_enabled() else "none", "engine": _engine_path(email)}


def _engine_path(email: str) -> Dict[str, Any]:
    """Which engine a Kiro run uses for this person: 'full' (the Data Analysis Agent engine, the default) or 'light' (Spectrum's own agent), and why."""
    try:
        from ..daa_bridge import kiro_driver
        why = kiro_driver.full_reason(email)
        return {"path": "light" if why else "full", "setting": kiro_driver.engine_setting(), "reason": why}
    except Exception:  # noqa: BLE001 - status never fails over this
        return {"path": "light", "setting": "", "reason": "the full engine could not be loaded"}


# ---------------------------------------------------------------- login (device flow, in the person's own home folder)

class _Login:
    def __init__(self, proc: "subprocess.Popen[str]") -> None:
        self.proc = proc
        self.state = "starting"            # starting -> waiting (link and code known) -> done | failed | cancelled
        self.url = ""
        self.code = ""
        self.message = ""
        self.started_at = time.time()
        self.tail: List[str] = []


_LOGINS: Dict[str, _Login] = {}
_LL = threading.Lock()


def _link_ok(url: str) -> bool:
    try:
        u = urlparse(url)
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    own = (urlparse(start_url()).hostname or "").lower()
    return u.scheme == "https" and bool(host) and (host == own or host.endswith(_LINK_OK))


def _snap(lg: Optional[_Login]) -> Dict[str, Any]:
    if not lg:
        return {"state": "none"}
    return {"state": lg.state, "url": lg.url, "code": lg.code, "message": lg.message, "started_at": lg.started_at}


# A sign-in lives in the worker process that started it. The server runs several workers, so a status request can land on another one:
# the state is therefore also written to a small file in the person's own private folder, and a worker that does not own the sign-in
# answers from that file (otherwise the page would flip between the link and "no sign-in" on every poll).
def _login_file(email: str) -> Path:
    return user_dir(email) / "login.json"


def _login_ttl() -> int:
    return max(60, int(os.environ.get("SO_KIRO_LOGIN_SEC") or 600))


def _save_login(email: str, lg: _Login) -> None:
    try:
        p = _login_file(email)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({**_snap(lg), "pid": os.getpid(), "saved_at": time.time()}))
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except (OSError, KiroError):
        pass


def _load_login(email: str) -> Optional[Dict[str, Any]]:
    """Another worker's sign-in for this person, or None. A waiting state is believed only while it is fresh and its worker is alive."""
    try:
        d = json.loads(_login_file(email).read_text())
    except (OSError, ValueError, KiroError):
        return None
    if not isinstance(d, dict) or d.get("state") not in ("starting", "waiting", "done", "failed", "cancelled"):
        return None
    if time.time() - float(d.get("started_at") or 0) > _login_ttl() + 60:
        return None
    if d["state"] in ("starting", "waiting"):
        try:
            os.kill(int(d.get("pid") or 0), 0)
        except (OSError, ValueError, TypeError):
            return None
    return {k: d.get(k) for k in ("state", "url", "code", "message", "started_at")}


def _forget_login(email: str) -> None:
    try:
        _login_file(email).unlink()
    except (OSError, KiroError):
        pass


def _watch_cancel(email: str, lg: _Login) -> None:
    """Cancel pressed on another worker marks the file; the worker that owns the sign-in stops it."""
    while lg.proc.poll() is None and lg.state in ("starting", "waiting"):
        time.sleep(1.0)
        try:
            if json.loads(_login_file(email).read_text()).get("state") == "cancelled":
                lg.state, lg.message = "cancelled", "Cancelled"
                _kill(lg.proc)
                return
        except (OSError, ValueError, KiroError):
            continue


def login_status(email: str) -> Dict[str, Any]:
    with _LL:
        lg = _LOGINS.get(person_key(email))
    if lg:
        return _snap(lg)
    return _load_login(email) or {"state": "none"}


def _pump_login(email: str, lg: _Login) -> None:
    try:
        for raw in iter(lg.proc.stdout.readline, ""):
            line = clean(raw).strip()
            if not line:
                continue
            lg.tail = (lg.tail + [line])[-8:]
            before = (lg.url, lg.code, lg.state)
            if not lg.url:
                m = _URL.search(line)
                if m and _link_ok(m.group(0).rstrip(".,)")):
                    lg.url = m.group(0).rstrip(".,)")
            if not lg.code:
                c = _CODE.search(line)
                if c:
                    lg.code = c.group(0)
            if lg.url and lg.state == "starting":
                lg.state = "waiting"
            if (lg.url, lg.code, lg.state) != before and lg.state != "cancelled":
                _save_login(email, lg)
        rc = lg.proc.wait()
    except Exception as exc:  # noqa: BLE001 - the state is what the page reads
        lg.state, lg.message = "failed", _scrub(str(exc))
        _save_login(email, lg)
        return
    if lg.state == "cancelled":
        return
    if rc == 0:
        w = whoami(email)
        if w["ok"]:
            ident = w.get("identity")
            secrets.put(email, KIND, ident or "connected", account=ident or start_url(), meta={"start_url": start_url(), "region": region()})
            lg.state, lg.message = "done", "Connected"
            store.audit("copilot", "KIRO_CONNECTED", actor=email, detail={"identity_known": bool(ident)})
        else:
            lg.state, lg.message = "failed", "Sign-in finished, but Kiro does not report a session. Try again."
    else:
        lg.state = "failed"
        lg.message = _scrub(" ".join(lg.tail), 240) or f"Kiro sign-in stopped (exit {rc})"
    if lg.state == "done":
        lg.url = lg.code = ""                                  # a finished sign-in keeps no link or code
    _save_login(email, lg)


def start_login(email: str) -> Dict[str, Any]:
    b = binary()
    if not b:
        raise KiroError("Kiro CLI was not found on this server. Set SO_KIRO_BIN in backend/.env.")
    key = person_key(email)
    with _LL:
        cur = _LOGINS.get(key)
        if cur and cur.state in ("starting", "waiting") and cur.proc.poll() is None:
            return _snap(cur)
        other = None if cur else _load_login(email)
        if other and other["state"] in ("starting", "waiting"):
            return other                                           # another worker is already running this person's sign-in: one link, one code
        cmd = [b, "login", "--license", "pro", "--identity-provider", start_url(), "--region", region(), "--use-device-flow"]
        proc = subprocess.Popen(cmd, env=env_for(email), cwd=str(user_dir(email) / "home"), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, bufsize=1, start_new_session=(os.name == "posix"))
        lg = _Login(proc)
        _LOGINS[key] = lg
        _save_login(email, lg)
    threading.Thread(target=_pump_login, args=(email, lg), daemon=True, name="kiro-login").start()
    threading.Thread(target=_watch_cancel, args=(email, lg), daemon=True, name="kiro-login-watch").start()
    killer = threading.Timer(_login_ttl(), _kill, args=(proc,))
    killer.daemon = True
    killer.start()
    return _snap(lg)


def cancel_login(email: str) -> Dict[str, Any]:
    with _LL:
        lg = _LOGINS.get(person_key(email))
    if lg and lg.state in ("starting", "waiting"):
        lg.state, lg.message = "cancelled", "Cancelled"
        _kill(lg.proc)
        _save_login(email, lg)
    elif not lg:
        other = _load_login(email)
        if other and other["state"] in ("starting", "waiting"):   # the sign-in belongs to another worker: mark it, that worker stops it
            try:
                p = _login_file(email)
                d = json.loads(p.read_text())
                d.update(state="cancelled", message="Cancelled", url="", code="")
                tmp = p.with_suffix(".tmp")
                tmp.write_text(json.dumps(d))
                os.chmod(tmp, 0o600)
                os.replace(tmp, p)
            except (OSError, ValueError, KiroError):
                pass
    return login_status(email)


def logout(email: str) -> None:
    cancel_login(email)
    b = binary()
    if b:
        try:
            subprocess.run([b, "logout"], env=env_for(email), cwd=str(user_dir(email) / "home"), capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL)
        except (subprocess.TimeoutExpired, OSError):
            pass
    secrets.delete(email, KIND)
    with _LL:
        _LOGINS.pop(person_key(email), None)
    _forget_login(email)


# ---------------------------------------------------------------- one-shot chat

def _kill(proc: "subprocess.Popen") -> None:
    """Stop the process and every child it started."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except (ProcessLookupError, OSError):
            pass
    except (ProcessLookupError, OSError):
        pass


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


def stream_json() -> bool:
    """SO_KIRO_STREAM=json: read Kiro's ACP event stream (`--output-format stream-json`) so each tool call shows as a step, like Claude's.
    Off by default until a real sample from this server's Kiro has been checked (deploy/kiro/probe_stream.sh)."""
    return (os.environ.get("SO_KIRO_STREAM") or "").strip().lower() == "json"


_SERVER_PREFIX = re.compile(r"^(?:@?spectrum[/_.:\-]+|mcp__spectrum__)", re.I)


def _tool_name(u: Dict[str, Any]) -> str:
    """The Spectrum tool a tool_call is about. Kiro's naming varies (name, title, 'spectrum/<tool>'), so match a known tool name inside it."""
    try:
        from . import tool_registry
        known = tool_registry.tools("spectrum")
    except Exception:  # noqa: BLE001
        known = frozenset()
    for cand in (u.get("name"), u.get("toolName"), u.get("title"), u.get("kind")):
        s = _SERVER_PREFIX.sub("", str(cand or "")).strip()
        if s in known:
            return s
        for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", s):
            if w in known:
                return w
    return _SERVER_PREFIX.sub("", str(u.get("title") or u.get("name") or "tool")).strip()[:60] or "tool"


def _acp_event(line: str, st: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    """One line of Kiro's stream-json output -> Spectrum events (text, tool_start, tool_result). Anything it does not recognise is ignored,
    and non-JSON lines are kept in st['raw'] so the answer can still be shown if the stream turns out not to be ACP."""
    line = line.strip()
    if not line:
        return
    try:
        o = json.loads(line) if line.startswith("{") else None
    except ValueError:
        o = None
    if not isinstance(o, dict):
        st["raw"].append(line)
        return
    p = o.get("params") if isinstance(o.get("params"), dict) else {}
    u = p.get("update") if isinstance(p.get("update"), dict) else (o.get("update") if isinstance(o.get("update"), dict) else (o if "sessionUpdate" in o else None))
    if not u:
        return
    k = u.get("sessionUpdate")
    if k == "agent_message_chunk":
        c = u.get("content")
        text = c.get("text") if isinstance(c, dict) else (c if isinstance(c, str) else "")
        if text:
            st["texts"] += 1
            yield {"type": "text", "delta": clean(text)}
    elif k == "tool_call":
        tid = str(u.get("toolCallId") or f"t{len(st['pending'])}")
        name = _tool_name(u)
        if name == "plan":                                   # shown from the tool's own side-channel event
            st["silent"].add(tid)
            return
        st["pending"][tid] = {"name": name, "t0": time.time()}
        st["tools"] += 1
        inp = u.get("rawInput") if isinstance(u.get("rawInput"), dict) else {}
        try:
            from . import step_labels
            detail, purpose = step_labels.technical(name, inp), step_labels.label(name, inp)
        except Exception:  # noqa: BLE001
            detail, purpose = name, name
        yield {"type": "tool_start", "id": tid, "name": name, "detail": detail, "purpose": purpose}
    elif k == "tool_call_update":
        tid = str(u.get("toolCallId") or "")
        status = str(u.get("status") or "")
        if tid in st["silent"] or status not in ("completed", "failed") or tid not in st["pending"]:
            return
        meta = st["pending"].pop(tid)
        out = {"type": "tool_result", "id": tid, "name": meta["name"], "ok": status == "completed", "ms": int((time.time() - meta["t0"]) * 1000)}
        if status == "failed":
            out["error"] = _scrub(json.dumps(u.get("rawOutput") or u.get("content") or "", default=str), 300)
        yield out


def _side_events(side: Any, seen: set, nums: Optional[List[float]] = None) -> Iterator[Dict[str, Any]]:
    """Queries, charts, files and questions the tools recorded in the events file (the same side channel Claude's run reads), deduplicated.
    `nums` (a list) collects every number a tool result showed the model, for the figure check that runs on the finished answer."""
    for e in side.read():
        k = e.get("kind")
        if k == "nums":
            if nums is not None:
                nums.extend([x for x in (e.get("n") or []) if isinstance(x, (int, float))][:6000])
                del nums[:-60000]
            continue
        if k == "query" and e.get("query_id") and e["query_id"] not in seen:
            seen.add(e["query_id"])
            yield {"type": "query", "query": {kk: e.get(kk) for kk in ("query_id", "sql", "columns", "rows", "row_count", "truncated", "elapsed_ms", "env", "source", "tables", "retrieved_at", "purpose")}}
        elif k == "plan" and isinstance(e.get("plan"), dict) and e["plan"].get("steps"):
            p = e["plan"]
            key = "plan:" + json.dumps(p.get("steps"), default=str)[:400]
            if key not in seen:
                seen.add(key)
                yield {"type": "plan", "steps": p["steps"], "assumptions": p.get("assumptions") or [], "intent": p.get("intent") or "", "provider": "kiro"}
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
            yield {"type": "file", "file": {**e["file"], "origin": "agent"}}


def stream_chat(email: str, conversation_id: Any, prompt: str, cancelled: Callable[[], bool], timeout: Optional[int] = None,
                tools: Optional[Dict[str, Any]] = None, events_path: Optional[str] = None, seen: Optional[set] = None,
                model: Optional[str] = None, nums: Optional[List[float]] = None) -> Iterator[Dict[str, Any]]:
    """Run one Kiro request and yield {'type':'text','delta'} (plus query / chart / file / questions when `tools` is given), then
    {'type':'done',...} or {'type':'error'|'cancelled'}. `tools` is build_tools(ctx): Spectrum's MCP server for this run.
    `model` (only given when SO_KIRO_MODEL_PICK=1, see kiro_models.pick_for_run) is passed as `--model <id>` for this run and replaces SO_KIRO_MODEL;
    None (the default) leaves the command line exactly as it was."""
    b = binary()
    if not b:
        yield {"type": "error", "text": "Kiro CLI is not installed on this server.", "code": "kiro_missing"}
        return
    wd = work_dir(email, conversation_id)
    resume = (wd / ".started").exists()               # same folder + --resume = the same Kiro chat
    prompt = prompt or ""
    piped = len(prompt.encode("utf-8")) > MAX_PROMPT and stdin_max() > MAX_PROMPT      # too large for one command-line argument: piped instead
    if piped:
        prompt = prompt.encode("utf-8")[:stdin_max()].decode("utf-8", "ignore")
    else:
        prompt = prompt[:MAX_PROMPT]
    if prompt.lstrip().startswith("-"):
        prompt = " " + prompt                           # never read as an option
    cfg_path: Optional[Path] = None
    if tools:
        cfg_path = wd / ".kiro" / "settings" / "mcp.json"
        try:
            _private(cfg_path.parent)
            fd = os.open(str(cfg_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)      # holds the tool server's environment: private, removed after the run
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(tools["config"], f)
        except OSError as exc:
            yield {"type": "error", "text": f"Kiro's tools could not be prepared: {_scrub(str(exc))}", "code": "kiro_tools_down"}
            return
        cmd = [b, "chat", "--no-interactive", "--trust-workspace", "--require-mcp-startup", f"--trust-tools={tools['trust']}"]
    else:
        cmd = [b, "chat", "--no-interactive", "--trust-tools="]
    sj = bool(tools) and stream_json()
    if sj:
        cmd += ["--output-format", "stream-json"]
    st: Dict[str, Any] = {"raw": [], "texts": 0, "pending": {}, "silent": set(), "tools": 0}
    chosen = _run_model(model)
    if chosen:
        cmd += ["--model", chosen]
    elif _model():
        cmd += ["--model", _model()]
    if resume:
        cmd.append("--resume")
    if not piped:
        cmd.append(prompt)
    from .claude_direct import _SideChannel
    side = _SideChannel(events_path if tools else None)
    seen = seen if seen is not None else set()
    t0 = time.time()
    deadline = t0 + (timeout or run_timeout())
    try:
        proc = subprocess.Popen(cmd, env=env_for(email), cwd=str(wd), stdin=subprocess.PIPE if piped else subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                bufsize=0, start_new_session=(os.name == "posix"))
        if piped:
            def _feed(data: bytes = prompt.encode("utf-8")) -> None:   # from a thread: Kiro may start answering before it has read everything
                try:
                    proc.stdin.write(data)
                except (OSError, ValueError):
                    pass
                finally:
                    try:
                        proc.stdin.close()
                    except (OSError, ValueError):
                        pass
            threading.Thread(target=_feed, daemon=True).start()
    except OSError as exc:
        _cleanup_tools(cfg_path, side)
        yield {"type": "error", "text": f"Kiro could not be started: {_scrub(str(exc))}", "code": "kiro_failed"}
        return
    q: "queue.Queue" = queue.Queue()
    err = bytearray()
    threading.Thread(target=_reader, args=(proc.stdout, q), daemon=True, name="kiro-out").start()
    threading.Thread(target=_reader, args=(proc.stderr, q, err), daemon=True, name="kiro-err").start()
    dec = codecs.getincrementaldecoder("utf-8")("replace")
    carry, sent = "", 0
    try:
        while True:
            if cancelled():
                _kill(proc)
                yield {"type": "cancelled"}
                return
            if time.time() > deadline:
                _kill(proc)
                yield {"type": "error", "text": f"Kiro did not finish within {(timeout or run_timeout())} seconds and was stopped.", "code": "kiro_timeout"}
                return
            try:
                chunk = q.get(timeout=0.5)
            except queue.Empty:
                yield from _side_events(side, seen, nums)
                continue
            if chunk is None:
                break
            carry += dec.decode(chunk)
            if sj:                                           # one JSON event per line
                *whole, carry = carry.split("\n")
                for ln in whole:
                    for ev in _acp_event(ln, st):
                        if ev["type"] == "text":
                            sent += len(ev["delta"])
                        yield ev
            else:
                out, carry = _drain(carry)
                if out:
                    sent += len(out)
                    yield {"type": "text", "delta": out}
            yield from _side_events(side, seen, nums)
        if sj:
            for ev in _acp_event(carry + dec.decode(b"", final=True), st):
                if ev["type"] == "text":
                    sent += len(ev["delta"])
                yield ev
            if not st["texts"] and st["raw"]:               # the stream was not ACP after all: show what Kiro printed rather than nothing
                tail = clean("\n".join(st["raw"]))
                sent += len(tail)
                yield {"type": "text", "delta": tail}
            tail = ""
        else:
            tail = clean(carry + dec.decode(b"", final=True))
        if tail:
            sent += len(tail)
            yield {"type": "text", "delta": tail}
        try:
            rc = proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            _kill(proc)
            rc = -1
        yield from _side_events(side, seen, nums)
    finally:
        _kill(proc)
        _cleanup_tools(cfg_path, side)
    ms = int((time.time() - t0) * 1000)
    if rc != 0:
        msg = _scrub(err.decode("utf-8", "replace"))
        if tools and rc == 3:                                 # --require-mcp-startup: Spectrum's tool server did not start
            yield {"type": "error", "text": f"Kiro could not start Spectrum's tools: {msg or 'no details'}", "code": "kiro_tools_down"}
            return
        code = "kiro_login_required" if _LOGIN_HINT.search(msg) else "kiro_failed"
        text = "Your Kiro sign-in has expired. Reconnect Kiro in the Kiro card." if code == "kiro_login_required" else f"Kiro stopped (exit {rc}): {msg or 'no details'}"
        yield {"type": "error", "text": text, "code": code}
        return
    try:
        (wd / ".started").write_text("1")
    except OSError:
        pass
    yield {"type": "done", "ms": ms, "chars": sent, "tool_calls": st["tools"], "queries": sum(1 for s in seen if isinstance(s, str) and s.startswith("Q-"))}


def _cleanup_tools(cfg_path: Optional[Path], side: Any) -> None:
    """The tool config (it carries the tool server's environment) and the events file never outlive the run."""
    try:
        if cfg_path and cfg_path.exists():
            cfg_path.unlink()
    except OSError:
        pass
    try:
        side.close()
    except Exception:  # noqa: BLE001
        pass

