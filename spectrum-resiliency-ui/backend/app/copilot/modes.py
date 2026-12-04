"""Fast / Deep / Auto, the model list, and the context meter for the Analyst.

Fast  - mid-tier model, low effort, a handful of tool rounds, short answers: seconds.
Deep  - the full tool budget, high effort, a fuller analysis; a stronger model when SO_CLAUDE_DEEP_MODEL is set.
Auto  - a small rule-based classifier (no model call, so it costs nothing) picks one and says why.

Models are configuration, not code: SO_CLAUDE_MODELS = "id|Label|speed|intelligence|cost|context_tokens" entries separated by ';'
(speed, intelligence and cost are 1-3). Administrators can restrict a model list per environment with SO_CLAUDE_MODELS_<ENV>
(a comma list of ids), for example SO_CLAUDE_MODELS_PROD=sonnet. With the subscription-token engine the Claude CLI takes aliases
(sonnet, opus, haiku) or full model ids, so any id the CLI accepts can be listed.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_MODELS = "sonnet|Sonnet|2|2|2|200000;opus|Opus|1|3|3|200000;haiku|Haiku|3|1|1|200000"
MODES = ("fast", "deep", "auto")


def models() -> List[Dict[str, Any]]:
    raw = os.environ.get("SO_CLAUDE_MODELS") or DEFAULT_MODELS
    out: List[Dict[str, Any]] = []
    for part in raw.split(";"):
        f = [x.strip() for x in part.split("|")]
        if not f or not f[0]:
            continue
        def num(i: int, d: int) -> int:
            try:
                return int(f[i])
            except (IndexError, ValueError):
                return d
        out.append({"id": f[0], "label": f[1] if len(f) > 1 and f[1] else f[0], "speed": num(2, 2), "intelligence": num(3, 2), "cost": num(4, 2), "context": num(5, 200000)})
    return out


def allowed(env: str) -> List[Dict[str, Any]]:
    ms = models()
    lim = (os.environ.get(f"SO_CLAUDE_MODELS_{(env or '').upper()}") or "").strip()
    if not lim:
        return ms
    ids = {x.strip() for x in lim.split(",") if x.strip()}
    return [m for m in ms if m["id"] in ids] or ms[:1]


def default_for(mode: str, env: str) -> str:
    pool = [m["id"] for m in allowed(env)]
    # Both modes default to the model the administrator already configured (SO_CLAUDE_MODEL, sonnet unless changed), so turning on Auto
    # never silently moves anyone to a dearer model. Set SO_CLAUDE_DEEP_MODEL (for example opus) to give Deep a stronger one.
    base = os.environ.get("SO_CLAUDE_MODEL") or "sonnet"
    pref = os.environ.get("SO_CLAUDE_DEEP_MODEL" if mode == "deep" else "SO_CLAUDE_FAST_MODEL") or base
    return pref if pref in pool else (pool[0] if pool else pref)


def catalog(env: str) -> Dict[str, Any]:
    return {"models": allowed(env), "default_fast": default_for("fast", env), "default_deep": default_for("deep", env), "modes": list(MODES),
            "explain": {"fast": "Quicker model, a few tool rounds, a short answer. Seconds.",
                        "deep": "Strongest model, the full tool budget, a fuller analysis with checks. Slower and dearer.",
                        "auto": "Picks Fast or Deep from the question and tells you why."}}


_DEEP_HINT = re.compile(r"\b(why|root cause|investigat\w*|compare|versus|vs\.?|trend|anomal\w*|explain|reconcil\w*|across|over time|forecast|correlat\w*|report|dashboard|deep[\s-]?dive|all (tables|pipelines)|week over week|month over month|diff(erence)?s? between)\b", re.I)
_FAST_HINT = re.compile(r"^\s*(how many|count|what is|what's|show|list|who|when|which)\b", re.I)


def classify(question: str) -> Tuple[str, str]:
    """(mode, reason) for Auto. Rules, not a model: free, instant and explainable."""
    q = question.strip()
    n = len(q)
    if n > 320:
        return "deep", "a long, multi-part question"
    if q.count("?") >= 2 or re.search(r"\b(and then|also|as well as)\b", q, re.I) and n > 140:
        return "deep", "several questions in one"
    m = _DEEP_HINT.search(q)
    if m:
        return "deep", f'it asks to "{m.group(0).lower()}", which needs more than one query'
    if _FAST_HINT.match(q) and n < 160:
        return "fast", "a direct lookup"
    return ("fast", "a short, specific question") if n < 120 else ("deep", "an open-ended question")


def resolve(ctx_in: Dict[str, Any], question: str, env: str) -> Dict[str, Any]:
    """The mode and model for this turn: {mode, asked, model, auto_reason}. Raises ValueError for a model the environment does not allow."""
    asked = str(ctx_in.get("mode") or "auto").lower()
    asked = asked if asked in MODES else "auto"
    mode, reason = (classify(question) if asked == "auto" else (asked, ""))
    pool = {m["id"] for m in allowed(env)}
    want = str(ctx_in.get("model") or "").strip()
    if want and want not in pool:
        raise ValueError(f"The model '{want}' is not allowed in {env}. Allowed: {', '.join(sorted(pool))}")
    return {"mode": mode, "asked": asked, "model": want or default_for(mode, env), "auto_reason": reason}


def default_memory(claude_connected: bool = True) -> str:
    """What Memory is when the person did not choose. 'learn' remembers tables, answers and corrections (the old DAA's token savers); without Claude there is
    nothing to learn from, so 'use'. SO_DAA_MEMORY overrides (off | use | learn)."""
    v = (os.environ.get("SO_DAA_MEMORY") or "").strip().lower()
    if v in ("off", "use", "learn"):
        return v
    return "learn" if claude_connected else "use"


def default_thinking() -> str:
    """What the quality layer does after an answer when the person did not choose: 'check' = the deterministic critics and the grade, no Claude call.
    SO_DAA_THINKING overrides (off | check | deep)."""
    v = (os.environ.get("SO_DAA_THINKING") or "").strip().lower()
    return v if v in ("off", "check", "deep") else "check"


FAST_TURNS, FAST_TIME_SEC = 8, 240


def fast_limits() -> Dict[str, int]:
    """What Fast means in numbers, for every engine: at most this many tool calls and this many seconds (SO_CLAUDE_FAST_TURNS, default 8;
    SO_CLAUDE_FAST_TIME_SEC, default 240). The tool server enforces both (mcp_server.mcp_config max_calls / budget_sec)."""
    def num(name: str, default: int) -> int:
        try:
            return max(1, int(os.environ.get(name) or default))
        except ValueError:
            return default
    return {"max_turns": num("SO_CLAUDE_FAST_TURNS", FAST_TURNS), "time_budget_sec": num("SO_CLAUDE_FAST_TIME_SEC", FAST_TIME_SEC)}


def apply(lim: Dict[str, Any], pick: Dict[str, Any]) -> Dict[str, Any]:
    """Limits for the run: Fast trims the tool budget and effort, Deep keeps the configured full budget."""
    out = dict(lim)
    out["model"] = pick["model"]
    if pick["mode"] == "fast":
        fl = fast_limits()
        out["effort"] = os.environ.get("SO_CLAUDE_FAST_EFFORT", "low")
        out["max_turns"] = min(int(lim.get("max_turns") or 30), fl["max_turns"])
        out["time_budget_sec"] = min(int(lim.get("time_budget_sec") or 600), fl["time_budget_sec"])
    else:
        out["effort"] = os.environ.get("SO_CLAUDE_DEEP_EFFORT", lim.get("effort") or "high")
    return out


def style_note(pick: Dict[str, Any]) -> str:
    return ("Mode: FAST. Answer in about 120 words: the answer first, the key numbers, one caveat. Use as few tool calls as you can; do not build reports or dashboards unless asked."
            if pick["mode"] == "fast" else
            "Mode: DEEP. Investigate properly: run at least one reconciliation query and one independent cross-check of the key numbers, then write a fuller analysis (answer, key numbers, explanation, caveats). If you ran no new queries, say so in the first line.")


def deep_check(mode: str, new_queries: int, *, asked: bool = False, built_file: bool = False, intent: str = "", cost: float = 1.0,
               evidence_date: str = "") -> Optional[Dict[str, str]]:
    """Deep means a reconciliation and an independent cross-check. The server counts the queries a Deep run actually ran and says so
    when it fell short, but only for an answer that makes data claims. Not for a clarification (it asked and stopped), not for a
    turn that ran and charged nothing, and not for a document built from the earlier analysis: that one gets a neutral line instead."""
    if asked or (cost <= 0 and new_queries == 0 and not built_file):
        return None
    if built_file and new_queries == 0 or intent in ("report", "standalone_report") and new_queries == 0:
        return {"code": "built_from_earlier", "level": "info",
                "text": "Built from the earlier analysis (no new queries)." + (f" Evidence read {evidence_date}." if evidence_date else "")}
    if mode != "deep":
        return None
    if new_queries == 0:
        return {"code": "deep_no_queries", "level": "warn", "text": "This Deep run ran no new queries, so nothing was re-measured against the database."}
    if new_queries == 1:
        return {"code": "deep_no_crosscheck", "level": "warn", "text": "This Deep run ran one query and no independent cross-check, so the figures are measured once."}
    return None


# ---------------------------------------------------------------- context meter

def _tokens(text: str) -> int:
    return max(0, (len(text) + 3) // 4)           # about four characters a token: an estimate, labelled as one


def context_usage(messages: List[Dict[str, Any]], model_id: str, env: str, system_tokens: int = 2500) -> Dict[str, Any]:
    window = next((m["context"] for m in allowed(env) if m["id"] == model_id), 200000)
    hist = tool = 0
    for m in messages:
        hist += _tokens(m.get("content") or "")
        p = m.get("payload")
        if isinstance(p, str):
            try:
                p = json.loads(p)
            except ValueError:
                p = None
        if isinstance(p, dict):
            ans = p.get("answer") or {}
            for pv in (ans.get("provenance") or []):
                tool += _tokens(str(pv.get("purpose") or "")) + 60       # the model sees a summary of each result, not its rows
    used = system_tokens + hist + tool
    pct = round(100 * used / window, 1) if window else 0
    return {"window": window, "used": used, "percent": pct, "model": model_id, "estimate": True,
            "breakdown": {"system": system_tokens, "history": hist, "tool_results": tool},
            "near_full": pct >= 80, "note": "Estimated at about four characters a token."}
