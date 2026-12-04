"""Claude spend control for the Insight Agent.

Claude is the expensive path, so it is used only where it adds something the evidence engine cannot:
  1. Local first. The deterministic evidence engine (status, SLO, runs, files, DQ, exports, lineage, Jira, pasted SQL,
     reports, charts, follow-ups) answers at no model cost.
  2. Claude only when needed: the person asks to go deeper, or the question is open-ended analysis the engine has no
     playbook for. Claude then receives the evidence already gathered (as quoted data), so it does not re-query it.
  3. Lean profile: a capped model, effort, tool rounds and time, one pass (no automatic continuation, repair or model
     critic). Every ceiling only tightens the DAA plan.
  4. Reuse: an identical question (same person, environment, connection) within the cache window replays the saved
     answer at no cost.
  5. Monthly allowance: spend is recorded from Claude's own reported cost. Below the reserve, Claude is not started and
     the evidence engine answers instead, with a clear note. 80% raises a warning.

Who sees what (see docs/CLAUDE_COST_CONTROL.md):
  * The ENFORCED limit is a dollar amount per person per month, set by an administrator (per user, or the default for everyone).
  * People see TOKENS only (input, output, cache write, cache read, total) and a PERCENT of their monthly allowance
    (percent = dollars spent / dollar limit; tokens are weighted by price, so percent is not tokens / some token limit).
  * Dollars (spent, limit, cost per run) are administrator-only. Every response to a non-administrator goes through scrub().

Settings (environment variables, admin-owned):
  SO_CLAUDE_MONTHLY_BUDGET_USD  default monthly budget, default 25. Each person can change their own cap in the agent
                                (user scope); in org scope only an administrator changes the shared pool.
  SO_CLAUDE_MAX_BUDGET_USD      the highest cap anyone can set, default 200 (admin-owned guard against typos)
  SO_CLAUDE_BUDGET_SCOPE        "user" (each person has the budget; matches per-user Claude seats) or "org" (one shared pool)
  SO_CLAUDE_RESERVE_USD         minimum remaining to start a Claude run, default 0.50
  SO_CLAUDE_MODEL               default "sonnet";  SO_CLAUDE_EFFORT default "high"
  SO_CLAUDE_MAX_TURNS           tool rounds per Claude run, default 30;  SO_CLAUDE_TIME_SEC default 600
  SO_CLAUDE_RUN_CAP_USD         the most one run may spend (passed to the CLI as --max-budget-usd, together with what is left of the
                                person's cap), default 5
  SO_CLAUDE_CACHE_MIN           reuse window in minutes, default 60 (0 disables)
  SO_CLAUDE_AUTO_ESCALATE       "1" (default): open-ended questions go to Claude automatically; "0": only on request
"""
from __future__ import annotations

import datetime as dt
import hashlib
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional

from ..platform import store


def _f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def settings() -> Dict[str, Any]:
    scope = os.environ.get("SO_CLAUDE_BUDGET_SCOPE", "user").strip().lower()
    return {"budget_usd": _f("SO_CLAUDE_MONTHLY_BUDGET_USD", 25.0), "max_budget_usd": _f("SO_CLAUDE_MAX_BUDGET_USD", 200.0), "scope": scope if scope in ("user", "org") else "user",
            "reserve_usd": _f("SO_CLAUDE_RESERVE_USD", 0.5), "warn_at": 0.8,
            "model": os.environ.get("SO_CLAUDE_MODEL", "sonnet").strip() or "sonnet",
            "effort": os.environ.get("SO_CLAUDE_EFFORT", "high").strip(),
            "max_turns": int(_f("SO_CLAUDE_MAX_TURNS", 30)), "time_sec": int(_f("SO_CLAUDE_TIME_SEC", 600)),
            "cache_min": int(_f("SO_CLAUDE_CACHE_MIN", 60)), "auto_escalate": os.environ.get("SO_CLAUDE_AUTO_ESCALATE", "1") != "0"}


# ------------------------------------------------------------------ list prices (cross-check and fallback)
# Source: https://platform.claude.com/docs/en/about-claude/pricing  (read 2026-11-13; USD per million tokens).
# Claude Code reports usage fields input_tokens, output_tokens, cache_creation_input_tokens, cache_read_input_tokens as DISJOINT counts
# (input_tokens excludes cached tokens) and total_cost_usd as an estimate computed locally at list price
# (https://code.claude.com/docs/en/costs, read 2026-11-13). Cache write 5m = 1.25x base input, 1h = 2x, cache read = 0.1x
# (0.05x on Sonnet 5.5 / Opus 5.5). The recorded cost is Claude's own total_cost_usd; list_price_usd() is used only when a run reports
# tokens but no cost, and by the tests that pin the arithmetic.
#                      input  write5m write1h  read  output
PRICES: Dict[str, Dict[str, float]] = {
    "sonnet-5.5": {"in": 2.0, "w5m": 2.5, "w1h": 4.0, "read": 0.10, "out": 10.0},
    "sonnet-5": {"in": 2.0, "w5m": 2.5, "w1h": 4.0, "read": 0.20, "out": 10.0},
    "sonnet-4": {"in": 3.0, "w5m": 3.75, "w1h": 6.0, "read": 0.30, "out": 15.0},       # Sonnet 4, 4.5, 4.6
    "opus-5.5": {"in": 4.0, "w5m": 5.0, "w1h": 8.0, "read": 0.20, "out": 20.0},
    "opus-4.5+": {"in": 5.0, "w5m": 6.25, "w1h": 10.0, "read": 0.50, "out": 25.0},      # Opus 4.5 to 5
    "haiku-4.5": {"in": 1.0, "w5m": 1.25, "w1h": 2.0, "read": 0.10, "out": 5.0},
}


def price_for(model: str) -> Optional[Dict[str, float]]:
    """List prices for a model id such as claude-sonnet-5-5 or claude-opus-4-5-20251101; a bare alias (sonnet, opus, haiku) means the current one."""
    m = (model or "").lower()
    mt = re.search(r"(sonnet|opus|haiku)(?:[-_ ]?(\d+)(?:[-_.](\d{1,2})(?!\d))?)?", m)
    if not mt:
        return None
    fam, major, minor = mt.group(1), mt.group(2), mt.group(3)
    ver = (int(major), int(minor or 0)) if major else None
    if fam == "sonnet":
        return PRICES["sonnet-4"] if ver and ver[0] == 4 else PRICES["sonnet-5"] if ver == (5, 0) else PRICES["sonnet-5.5"]
    if fam == "opus":
        return PRICES["opus-5.5"] if ver == (5, 5) or ver is None else PRICES["opus-4.5+"]
    return PRICES["haiku-4.5"]


def list_price_usd(model: str, usage: Optional[Dict[str, Any]]) -> float:
    """Dollars at list price for one run's usage dict (Claude Code's `usage`). 0.0 when the model is unknown."""
    p, u = price_for(model), usage or {}
    if not p:
        return 0.0
    cc = u.get("cache_creation") or {}
    w1h = int(cc.get("ephemeral_1h_input_tokens") or 0)
    w5m = int(cc.get("ephemeral_5m_input_tokens") or 0) if cc else max(int(u.get("cache_creation_input_tokens") or 0) - w1h, 0)
    return (int(u.get("input_tokens") or 0) * p["in"] + int(u.get("output_tokens") or 0) * p["out"] + w5m * p["w5m"] + w1h * p["w1h"]
            + int(u.get("cache_read_input_tokens") or 0) * p["read"]) / 1_000_000


def token_counts(usage: Optional[Dict[str, Any]]) -> Dict[str, int]:
    """The four disjoint token categories of one run; `total` is all of them."""
    u = usage or {}
    t = {"input": int(u.get("input_tokens") or 0), "output": int(u.get("output_tokens") or 0),
         "cache_write": int(u.get("cache_creation_input_tokens") or 0), "cache_read": int(u.get("cache_read_input_tokens") or 0)}
    t["total"] = sum(t.values())
    return t


def is_admin(user: Dict[str, Any]) -> bool:
    return (user.get("env_role") or "").upper() == "ADMIN" or (user.get("role") or "").upper() == "ADMIN"


def scrub(obj: Any) -> Any:
    """A copy without any dollar field (any key ending in `_usd`, plus the money dashboards' `usd`). What a non-administrator may receive."""
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items() if not (isinstance(k, str) and (k.endswith("_usd") or k in ("usd", "estimate_usd")))}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return obj


def limits() -> Dict[str, Any]:
    s = settings()
    return {"model": s["model"], "effort": s["effort"], "max_turns": s["max_turns"], "time_budget_sec": s["time_sec"], "single_pass": True}


def run_cap(actor: str) -> float:
    """The most a single run may spend: the smaller of the per-run ceiling and what is left of the person's cap (an administrator override
    lifts only the second). The CLI is told this as --max-budget-usd, so a run cannot overshoot by more than one tool round."""
    per_run = _f("SO_CLAUDE_RUN_CAP_USD", 5.0)
    if override_active(actor):
        return per_run
    return round(max(min(per_run, cap(actor) - spent(actor)), 0.05), 2)


def month(ts: Optional[float] = None) -> str:
    return dt.datetime.fromtimestamp(ts or time.time(), dt.timezone.utc).strftime("%Y-%m")


ORG = "*org*"
DEFAULT_OWNER = "*default*"                                    # the administrator's default limit for everyone without their own


def default_cap() -> float:
    """The limit for a person with none of their own: the administrator's saved default, else SO_CLAUDE_MONTHLY_BUDGET_USD."""
    s = settings()
    r = store.one("SELECT budget_usd FROM so_llm_budget WHERE owner = ?", (DEFAULT_OWNER,))
    return max(0.0, min(float(r["budget_usd"]) if r else s["budget_usd"], s["max_budget_usd"]))


def cap(actor: str) -> float:
    """The monthly limit in force (dollars, enforced): the person's own (user scope) or the team pool (org scope), else the default.
    Never above the administrator's ceiling. Only administrators set these."""
    s = settings()
    owner = ORG if s["scope"] == "org" else actor.lower()
    r = store.one("SELECT budget_usd FROM so_llm_budget WHERE owner = ?", (owner,))
    val = float(r["budget_usd"]) if r else default_cap()
    return max(0.0, min(val, s["max_budget_usd"]))


def set_cap(actor: str, amount: float, *, is_admin: bool, target: Optional[str] = None) -> float:
    """Administrators only: set `target`'s monthly dollar limit (the pool in org scope; `target` "*default*" sets the default for everyone).
    Raises ValueError/PermissionError."""
    s = settings()
    if not is_admin:
        raise PermissionError("Only an administrator can change a monthly allowance.")
    if not (0 <= amount <= s["max_budget_usd"]):
        raise ValueError(f"Choose an amount between $0 and ${s['max_budget_usd']:.0f} (the ceiling set for this server).")
    who = (target or actor).strip().lower()
    owner = DEFAULT_OWNER if who == DEFAULT_OWNER else ORG if s["scope"] == "org" else who
    old = default_cap() if owner == DEFAULT_OWNER else cap(who)
    store.exec_("INSERT INTO so_llm_budget (owner, budget_usd, updated_at, updated_by) VALUES (?,?,?,?) "
                "ON CONFLICT(owner) DO UPDATE SET budget_usd=excluded.budget_usd, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
                (owner, round(amount, 2), time.time(), actor.lower()))
    store.audit("copilot", "CLAUDE_BUDGET_SET", actor=actor, object_type="budget", object_id=owner, detail={"from": old, "to": round(amount, 2), "scope": s["scope"]})
    return default_cap() if owner == DEFAULT_OWNER else cap(who)


def spent(actor: str, m: Optional[str] = None) -> float:
    s = settings()
    m = m or month()
    if s["scope"] == "org":
        r = store.one("SELECT COALESCE(SUM(cost_usd), 0) AS c FROM so_llm_usage WHERE month = ?", (m,))
    else:
        r = store.one("SELECT COALESCE(SUM(cost_usd), 0) AS c FROM so_llm_usage WHERE month = ? AND actor = ?", (m, actor.lower()))
    return float(r["c"] or 0)


_INFLIGHT: Dict[str, Dict[str, Any]] = {}                      # owner -> {ticket: (reserved usd, taken at)}; per process
_INFLIGHT_LOCK = threading.Lock()
_HOLD_MAX_SEC = 1800                                           # a hold whose run vanished (client gone before it started) expires


def _held(owner: str) -> float:
    now = time.time()
    d = _INFLIGHT.get(owner, {})
    for k in [k for k, (_, at) in d.items() if now - at > _HOLD_MAX_SEC]:
        d.pop(k, None)
    return sum(v for v, _ in d.values())


def reserved(actor: str) -> float:
    with _INFLIGHT_LOCK:
        return _held(_owner(actor))


def reserve(actor: str, usd: float) -> Optional[str]:
    """Hold the estimate of a run that is starting, atomically with the check against what other in-flight runs already hold, so several chats
    started together cannot each pass under the cap and then all overshoot it. Returns a ticket to release(), or None when the run may not start (see check())."""
    with _INFLIGHT_LOCK:
        why = check(actor, extra=_held(_owner(actor)))              # money already promised to OTHER runs in flight; this run's own estimate only warns (providers), it does not block
        if why:
            return None
        t = f"{time.time_ns()}"
        _INFLIGHT.setdefault(_owner(actor), {})[t] = (max(float(usd or 0), 0.0), time.time())
        return t


def release(actor: str, ticket: Optional[str]) -> None:
    if not ticket:
        return
    with _INFLIGHT_LOCK:
        _INFLIGHT.get(_owner(actor), {}).pop(ticket, None)


def check(actor: str, extra: float = 0.0) -> Optional[str]:
    """None when a Claude run may start; otherwise the reason it may not. `extra` is money already promised to runs in flight (and this run's estimate)."""
    s = settings()
    b = cap(actor)
    used = spent(actor) + max(extra, 0.0)
    if override_active(actor):
        return None                                                   # an administrator allowed new runs for now
    if used >= b or b - used < s["reserve_usd"]:
        who = "the team's" if s["scope"] == "org" else "your"
        pct = round(100 * used / b) if b else 100
        return (f"{who.capitalize()} Claude allowance for {month()} is used ({pct}%). New runs are paused; the evidence engine answered instead. "
                f"Ask an administrator to raise {'it' if s['scope'] == 'org' else 'your allowance'} or to allow runs for a day.")
    return None


def _owner(actor: str) -> str:
    return ORG if settings()["scope"] == "org" else actor.lower()


def override_active(actor: str) -> bool:
    r = store.one("SELECT until FROM so_budget_override WHERE owner = ? AND month = ?", (_owner(actor), month()))
    return bool(r and float(r["until"]) > time.time())


def set_override(actor: str, admin_email: str, hours: float = 24.0) -> Dict[str, Any]:
    """An administrator lets this person (or the team pool) start new runs past the cap for a while. Runs in flight are never touched. Audited."""
    hours = max(0.5, min(float(hours), 72.0))
    until = time.time() + hours * 3600
    store.exec_("INSERT INTO so_budget_override (owner, month, until, by, at) VALUES (?,?,?,?,?) ON CONFLICT(owner, month) DO UPDATE SET until=excluded.until, by=excluded.by, at=excluded.at",
                (_owner(actor), month(), until, admin_email.lower(), time.time()))
    store.audit("copilot", "CLAUDE_BUDGET_OVERRIDE", actor=admin_email, object_type="budget", object_id=_owner(actor), detail={"hours": hours, "until": until})
    return {"until": until, "hours": hours}


def clear_override(actor: str, admin_email: str) -> None:
    store.exec_("DELETE FROM so_budget_override WHERE owner = ? AND month = ?", (_owner(actor), month()))
    store.audit("copilot", "CLAUDE_BUDGET_OVERRIDE_CLEARED", actor=admin_email, object_type="budget", object_id=_owner(actor), detail={})


_DEFAULT_RUN = {"fast": 0.35, "auto": 1.0, "deep": 3.0}


def estimate(actor: str, mode: str = "auto", model: str = "") -> Dict[str, Any]:
    """What one run is likely to cost this person: the average of their last ten runs on the same model and mode, else a default for the mode.
    It is an estimate (a run's cost depends on what it finds), shown before the run so it cannot overshoot silently."""
    mode = (mode or "auto").lower()
    rows = store.rows("SELECT cost_usd FROM so_llm_usage WHERE actor = ? AND engine = 'claude' AND cost_usd > 0.01 AND COALESCE(model, '') = ? ORDER BY at DESC LIMIT 10", (actor.lower(), model or ""))
    if len(rows) >= 3:
        base = sum(float(r["cost_usd"]) for r in rows) / len(rows)
        basis = f"your last {len(rows)} runs"
    else:
        base, basis = _DEFAULT_RUN.get(mode, 1.0), "a typical run"
    scale = {"fast": 0.5, "auto": 1.0, "deep": 1.6}.get(mode, 1.0)
    usd = round(base * (scale if len(rows) >= 3 else 1.0), 2)
    b, used = cap(actor), spent(actor)
    return {"usd": usd, "basis": basis, "remaining_usd": round(max(b - used, 0), 2), "budget_usd": b, "crosses": used + usd > b, "mode": mode}


def due_notices(actor: str) -> list:
    """The 80% and 100% notices, each once per month per person (or team pool). Returns [{level, text}]."""
    b = cap(actor)
    if b <= 0:
        return []
    used = spent(actor)
    pct = 100 * used / b
    out = []
    for level in (80, 100):
        if pct >= level and not store.one("SELECT 1 AS x FROM so_budget_notices WHERE owner = ? AND month = ? AND level = ?", (_owner(actor), month(), level)):
            store.exec_("INSERT OR IGNORE INTO so_budget_notices (owner, month, level, at) VALUES (?,?,?,?)", (_owner(actor), month(), level, time.time()))
            out.append({"level": level, "text": (f"You have used {level}% of this month's Claude allowance." if level == 80 else
                                                  "This month's Claude allowance is used. New runs are paused until an administrator raises it or allows them; a run in progress finishes.")})
    return out


def record(actor: str, env: str, conversation_id: Optional[int], engine: str, cost_usd: float = 0.0,
           usage: Optional[Dict[str, Any]] = None, model: str = "", reason: str = "", memory: Optional[str] = None, route: Optional[str] = None) -> None:
    """One usage row. `memory` is the run's Memory mode (off | use | learn) and `route` how it was answered (local, reused, or claude:<mode>);
    bin/so tokens-report groups by both."""
    u = usage or {}
    store.exec_("INSERT INTO so_llm_usage (at, month, actor, env, conversation_id, engine, cost_usd, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, model, reason, memory, route) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (time.time(), month(), actor.lower(), env, conversation_id, engine, max(float(cost_usd or 0) or (list_price_usd(model, u) if engine == "claude" else 0.0), 0.0), u.get("input_tokens"),
                 u.get("output_tokens"), u.get("cache_read_input_tokens"), u.get("cache_creation_input_tokens"), model or None, reason[:200] or None,
                 (memory or "").lower() or None, (route or engine or "")[:40] or None))


def avg_tokens(actor: str) -> int:
    """About what one Claude run costs this person in tokens (all four categories, mean of their last ten runs): what a reused answer did not spend."""
    _t = "COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0) + COALESCE(cache_read_tokens, 0) + COALESCE(cache_write_tokens, 0)"
    rows = store.rows(f"SELECT {_t} AS t FROM so_llm_usage WHERE actor = ? AND engine = 'claude' AND {_t} > 0 ORDER BY at DESC LIMIT 10", (actor.lower(),))
    return int(sum(int(r["t"]) for r in rows) / len(rows)) if rows else 0


_TK = ("COALESCE(SUM(input_tokens), 0) AS i, COALESCE(SUM(output_tokens), 0) AS o, COALESCE(SUM(cache_read_tokens), 0) AS c, "
       "COALESCE(SUM(cache_write_tokens), 0) AS w")


def _tokens(row: Any) -> Dict[str, int]:
    r = row or {}
    t = {"input": int(r["i"] or 0), "output": int(r["o"] or 0), "cache_write": int(r["w"] or 0), "cache_read": int(r["c"] or 0)}
    t["total"] = sum(t.values())
    return t


def _pct(spent_usd: float, cap_usd: float) -> float:
    return round(100 * spent_usd / cap_usd, 1) if cap_usd else 100.0          # not capped at 100: 101% says the allowance was passed


def daily(actor: str, days: int = 14) -> List[Dict[str, Any]]:
    """Tokens per calendar day (the server's clock), newest first, for the last `days` days including today: the person's own, or the team's in org scope.
    A day with no answers is listed with zeros, so a gap reads as a gap. Tokens only: no money here."""
    days = max(1, min(int(days), 62))
    lt = time.localtime()
    midnight = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    since = midnight - (days - 1) * 86400
    org = settings()["scope"] == "org"
    sql = ("SELECT at, engine, COALESCE(input_tokens, 0) AS i, COALESCE(output_tokens, 0) AS o, COALESCE(cache_read_tokens, 0) AS c, COALESCE(cache_write_tokens, 0) AS w "
           "FROM so_llm_usage WHERE at >= ?" + ("" if org else " AND actor = ?"))
    rows = store.rows(sql, (since,) if org else (since, actor.lower()))
    out: Dict[str, Dict[str, Any]] = {}
    for n in range(days):
        d = time.strftime("%Y-%m-%d", time.localtime(midnight - n * 86400 + 43200))
        out[d] = {"day": d, "input": 0, "output": 0, "cache_write": 0, "cache_read": 0, "total": 0, "answers": 0, "with_model": 0}
    for r in rows:
        d = out.get(time.strftime("%Y-%m-%d", time.localtime(float(r["at"]))))
        if d is None:
            continue
        d["input"] += int(r["i"]); d["output"] += int(r["o"]); d["cache_write"] += int(r["w"]); d["cache_read"] += int(r["c"])
        d["answers"] += 1
        d["with_model"] += 1 if r["engine"] in ("claude", "kiro") else 0
    for d in out.values():
        d["total"] = d["input"] + d["output"] + d["cache_write"] + d["cache_read"]
    return sorted(out.values(), key=lambda x: x["day"], reverse=True)


def summary(actor: str, admin: bool = False) -> Dict[str, Any]:
    """This month for `actor`. People get tokens and a percent of their allowance and no dollar field at all; administrators also get the dollars
    and, per user, the limit they can change. The result for a non-administrator is passed through scrub()."""
    s = settings()
    m = month()
    sp = spent(actor, m)
    b = cap(actor)
    mine = store.rows("SELECT engine, COUNT(*) AS n, COALESCE(SUM(cost_usd), 0) AS c FROM so_llm_usage WHERE month = ? AND actor = ? GROUP BY engine", (m, actor.lower()))
    by = {r["engine"]: {"answers": r["n"], "cost_usd": round(float(r["c"]), 4)} for r in mine}
    total = sum(v["answers"] for v in by.values())
    _sel = f"SELECT {_TK} FROM so_llm_usage WHERE month = ?"
    tk = store.one(_sel, (m,)) if s["scope"] == "org" else store.one(_sel + " AND actor = ?", (m, actor.lower()))   # same scope as the money counter
    blocked = check(actor) is not None
    out = {"tokens": _tokens(tk), "month": m, "scope": s["scope"], "budget_usd": b, "default_budget_usd": default_cap(), "max_budget_usd": s["max_budget_usd"],
           "can_change": admin, "is_admin": admin, "spent_usd": round(sp, 4), "remaining_usd": round(max(b - sp, 0), 4),
           "percent": _pct(sp, b), "warn": blocked or sp >= s["warn_at"] * b,
           "blocked": blocked, "override_until": (lambda r: float(r["until"]) if r and float(r["until"]) > time.time() else None)(store.one("SELECT until FROM so_budget_override WHERE owner = ? AND month = ?", (_owner(actor), m))), "answers": by, "without_claude_pct": round(100 * (total - by.get("claude", {}).get("answers", 0)) / total, 1) if total else None,
           "profile": {k: s[k] for k in ("model", "effort", "max_turns", "time_sec", "cache_min", "auto_escalate", "reserve_usd")}}
    if admin:
        users = store.rows(f"SELECT actor, COUNT(*) AS answers, SUM(CASE WHEN engine = 'claude' THEN 1 ELSE 0 END) AS claude_answers, ROUND(COALESCE(SUM(cost_usd), 0), 4) AS cost_usd, "
                           f"{_TK} FROM so_llm_usage WHERE month = ? GROUP BY actor", (m,))
        seen = {u["actor"] for u in users}
        rows = [{"actor": u["actor"], "answers": u["answers"], "claude_answers": u["claude_answers"], "cost_usd": u["cost_usd"], "tokens": _tokens(u)} for u in users]
        rows += [{"actor": r["owner"], "answers": 0, "claude_answers": 0, "cost_usd": 0.0, "tokens": _tokens(None)} for r in store.rows("SELECT owner FROM so_llm_budget") if r["owner"] not in seen and r["owner"] not in (ORG, DEFAULT_OWNER)]
        for r in rows:
            r["limit_usd"] = cap(r["actor"]) if s["scope"] == "user" else b
            r["has_own_limit"] = bool(store.one("SELECT 1 AS x FROM so_llm_budget WHERE owner = ?", (r["actor"],)))
            r["percent"] = _pct(r["cost_usd"], r["limit_usd"]) if s["scope"] == "user" else out["percent"]
        out["by_user"] = sorted(rows, key=lambda r: -r["cost_usd"])[:200]
    out["daily"] = daily(actor)
    return out if admin else scrub(out)


# ------------------------------------------------------------------ reuse

def _norm(q: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s-]", "", q.lower())).strip()


_LIVE = re.compile(r"\b(now|right now|currently|at the moment|just now|as of now|live|this (hour|morning)|last hour|open incidents?)\b", re.I)


def is_operational(question: str) -> bool:
    """Questions about how things are right now change by the minute: they are never replayed from the cache."""
    return bool(_LIVE.search(question or ""))


def cache_key(actor: str, env: str, connection: Optional[str], question: str, product: Optional[str], *, conversation_id: Optional[int] = None,
              context: str = "", mode: str = "", model: str = "", db_links: Optional[List[str]] = None, depth: str = "") -> str:
    """Same person AND same conversation AND same history/attachments AND same mode/model/links: a short follow-up ("and for QA?") in another
    chat, or the same words over a different attachment, never replays someone else's analysis."""
    ctx = hashlib.sha256((context or "").encode()).hexdigest()[:16]
    parts = [actor.lower(), env, connection or "", product or "", _norm(question), str(conversation_id or ""), ctx, (mode or "").lower(), model or "", depth or "",
             ",".join(sorted({str(x).upper() for x in (db_links or [])}))]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def cached(key: str) -> Optional[Dict[str, Any]]:
    s = settings()
    if s["cache_min"] <= 0:
        return None
    r = store.one("SELECT * FROM so_llm_cache WHERE cache_key = ? AND created_at >= ?", (key, time.time() - 60 * s["cache_min"]))
    return {"text": r["text"], "answer": store.jload(r["answer"], None), "created_at": r["created_at"], "cost_usd": r["cost_usd"]} if r else None


def remember(key: str, actor: str, env: str, text: str, answer: Optional[Dict[str, Any]], cost_usd: float) -> None:
    if settings()["cache_min"] <= 0:
        return
    store.exec_("INSERT INTO so_llm_cache (cache_key, created_at, actor, env, text, answer, cost_usd) VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(cache_key) DO UPDATE SET created_at=excluded.created_at, text=excluded.text, answer=excluded.answer, cost_usd=excluded.cost_usd",
                (key, time.time(), actor.lower(), env, text, store.jdump(answer), cost_usd))
    store.exec_("DELETE FROM so_llm_cache WHERE created_at < ?", (time.time() - 7 * 86400,))
