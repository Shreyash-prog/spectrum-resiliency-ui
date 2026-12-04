"""
The modes engine (v7.4): two switches the person holds over the run -- how much checking happens after an answer
(Thinking) and whether the memory engine reads and writes (Memory) -- and the rules that decide, for one run, what
those switches are set to.

  Thinking   off    nothing after the answer: no critics, no grade (the eval row is written as ungraded, so the
                    scorecard still counts the answer and knows why it has no grade)
             check  the deterministic critics (SQL, numbers, contract, visuals) and the grade; findings show under
                    the answer; nothing is re-run. Milliseconds, no Claude call. The default.
             deep   "Thinking": check, plus the model critic (one no-tools Claude call that reads the answer against
                    the question and the queries) and one bounded repair run when something is blocking.
  Memory     off    nothing stored is put in the prompt (no checkpoint / continuation, decisions, defaults, recall,
                    answered-before, summary) and nothing is written. A long chat still rolls its agent session over
                    at the usual thresholds, but the fresh session is seeded with nothing: the agent really forgets.
             use    everything already known is applied; this chat keeps its own state (its checkpoint so "continue"
                    works, its own decisions, its rolling summary) but nothing crosses into other chats or into the
                    person's defaults: no learned preferences, no recall index, no answer memory, no user / target
                    scope decisions, no corrections, no mode learning.
             learn  use, and learn. The default.

  Where a choice lives (no new tables):
    this question      AskRequest.thinking / .memory (API callers, skills) -- recorded in the brief of the message
    this chat          two conversation-scope rows in DAA_DECISIONS (k = 'thinking mode' / 'memory mode'), written by
                       the run-options control and never shown to the agent (memory.active_decisions hides them)
    my default         DAA_USER_MEMORY kind 'mode' (chosen: "Make these my defaults") and kind 'mode_seen' (counted
                       from explicit picks; three uses in two chats makes a learned default, muted like any other)
    the office         settings.yaml: thinking_default, memory_default, thinking_max per target (a ceiling)

  resolve() applies them in that order (question > chat > chosen default > learned default > office default), then
  the ceiling (an admin cap on Thinking per target), then the floor a skill's quality bar needs (a skill that must
  reach grade A or B runs at least `check`, unless the ceiling forbids it -- then the skill runs ungraded and the
  brief says so). The master switches critique_enabled / memory_enabled still turn a layer off for everyone.
  Nothing here runs on its own: a mode only changes what happens inside a run the person started.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from . import db
from .config import TargetConfig, get_config

log = logging.getLogger("daa.modes")

THINKING = ("off", "check", "deep")
MEMORY = ("off", "use", "learn")
_RANK = {"off": 0, "check": 1, "deep": 2}
FAMILIES = ("thinking", "memory")
DECISION_KEY = {"thinking": "thinking mode", "memory": "memory mode"}
LABEL = {"thinking": {"off": "Off", "check": "Check", "deep": "Thinking"}, "memory": {"off": "Off", "use": "Use", "learn": "Learn"}}
HINT = {"thinking": {"off": "The answer as the agent wrote it. No critics, no grade.",
                     "check": "The SQL, number, contract and visual critics and a grade. Milliseconds; nothing is re-run.",
                     "deep": "Check, plus a model critic that reads the answer against the question, and one repair run when something is blocking. Adds minutes and cost."},
        "memory": {"off": "This chat is not remembered and remembers nothing: no decisions, defaults, recall or checkpoint in the prompt; nothing written.",
                   "use": "What is already known is applied. This chat keeps its own state (its decisions, checkpoint and summary); nothing is learned into your other chats or your defaults. The database's own knowledge engine still learns which tables answered -- facts about the data, not about you.",
                   "learn": "What is already known is applied, and what this chat settles is learned."}}
SOURCE_WORD = {"question": "this question", "conversation": "this chat", "user": "your default", "learned": "learned from your picks", "admin": "the office default",
               "ceiling": "capped by the admin for this database", "floor": "raised for the skill's quality bar", "master": "switched off in settings"}


def _norm(family: str, value: Any) -> Optional[str]:
    if value is None:
        return None
    if value is False:                                          # YAML 1.1 reads a bare `off` as the boolean false
        return "off"
    v = str(value).strip().lower()
    if v in ("false", "no"):
        return "off"
    if family == "thinking":
        v = {"thinking": "deep", "think": "deep", "on": "deep", "default": "check", "normal": "check"}.get(v, v)
        return v if v in THINKING else None
    v = {"on": "learn", "full": "learn", "read": "use", "readonly": "use", "read-only": "use", "none": "off"}.get(v, v)
    return v if v in MEMORY else None


def normalize(family: str, value: Any) -> str:
    """A valid mode word or a plain error."""
    v = _norm(family, value)
    if v is None:
        raise ValueError(f"{family} must be one of {', '.join(THINKING if family == 'thinking' else MEMORY)}")
    return v


# --------------------------------------------------------------------------- #
# the office: settings.yaml
# --------------------------------------------------------------------------- #

def admin_default(family: str, settings: Any = None) -> str:
    s = settings or get_config().settings
    raw = getattr(s, f"{family}_default", None)
    return _norm(family, raw) or "off"                      # v7.8: a chat starts with Thinking off and Memory off unless someone chose otherwise


def ceiling(target: Optional[TargetConfig], settings: Any = None) -> Optional[str]:
    """The admin's cap on Thinking for a target: thinking_max {"PROD": "check", "PROD/EDW": "off"}; the more specific
    key wins. None = no cap."""
    s = settings or get_config().settings
    caps = getattr(s, "thinking_max", None) or {}
    if not target or not isinstance(caps, dict):
        return None
    for key in (f"{target.env}/{target.db}", target.env, "*"):
        for k, v in caps.items():
            if str(k).strip().upper() == key.upper():
                return _norm("thinking", v) or None
    return None


# --------------------------------------------------------------------------- #
# the person: chosen and learned defaults (DAA_USER_MEMORY kinds 'mode' and 'mode_seen')
# --------------------------------------------------------------------------- #

def user_default(user_id: int) -> Dict[str, Dict[str, Any]]:
    """{family: {value, source: 'user' | 'learned', uses}} for the families that have one."""
    out: Dict[str, Dict[str, Any]] = {}
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT kind, k, uses, conversations, muted, last_used FROM daa_user_memory WHERE user_id = :u AND kind IN ('mode', 'mode_seen') ORDER BY uses DESC, last_used DESC",
                                {"u": user_id})
    except Exception as exc:  # noqa: BLE001
        log.info("mode defaults unavailable: %s", exc)
        return out
    from . import memory as _mem
    for r in rows:
        fam, _, val = str(r["k"]).partition(":")
        val = _norm(fam, val)
        if fam not in FAMILIES or not val or r.get("muted") == "Y":
            continue
        if r["kind"] == "mode":
            out[fam] = {"value": val, "source": "user", "uses": int(r["uses"] or 0)}
        elif fam not in out:
            convs = {c for c in str(r.get("conversations") or "").split(",") if c}
            if int(r["uses"] or 0) >= _mem.DEFAULT_MIN_USES and len(convs) >= _mem.DEFAULT_MIN_CONVERSATIONS:
                out[fam] = {"value": val, "source": "learned", "uses": int(r["uses"] or 0)}
    for fam in FAMILIES:                                         # a chosen default always beats a learned one
        chosen = next((r for r in rows if r["kind"] == "mode" and str(r["k"]).startswith(fam + ":") and r.get("muted") != "Y"), None)
        if chosen:
            out[fam] = {"value": _norm(fam, str(chosen["k"]).partition(":")[2]), "source": "user", "uses": int(chosen["uses"] or 0)}
    return out


def set_user_default(user_id: int, thinking: Any = None, memory: Any = None, clear: bool = False) -> Dict[str, Any]:
    """Choose defaults ("Make these my defaults"); clear=True removes the chosen ones (learned ones stay, muted)."""
    want = {}
    if thinking is not None:
        want["thinking"] = normalize("thinking", thinking)
    if memory is not None:
        want["memory"] = normalize("memory", memory)
    try:
        with db.app_conn() as conn:
            fams = list(want) if not clear else list(FAMILIES)
            for fam in fams:
                db.execute(conn, "DELETE FROM daa_user_memory WHERE user_id = :u AND kind = 'mode' AND k LIKE :p", {"u": user_id, "p": fam + ":%"})
                if clear:
                    db.execute(conn, "UPDATE daa_user_memory SET muted = 'Y' WHERE user_id = :u AND kind = 'mode_seen' AND k LIKE :p", {"u": user_id, "p": fam + ":%"})
                else:
                    db.execute(conn, "INSERT INTO daa_user_memory (user_id, kind, k, uses, conversations) VALUES (:u, 'mode', :k, 1, '')", {"u": user_id, "k": f"{fam}:{want[fam]}"})
    except Exception as exc:  # noqa: BLE001
        log.info("mode default not saved: %s", exc)
        return {"ok": False, "error": "memory unavailable"}
    return {"ok": True, "defaults": user_default(user_id)}


def learn(user_id: int, conversation_id: int, resolved: Dict[str, Any]) -> int:
    """Count a pick the person made (for this question or this chat) so that three picks in two chats become a
    learned default. Only under Memory = learn, and only picks -- inherited defaults never reinforce themselves."""
    s = get_config().settings
    if not getattr(s, "mode_learning", True) or resolved.get("memory") != "learn":
        return 0
    n = 0
    try:
        with db.app_conn() as conn:
            for fam in FAMILIES:
                if resolved.get("sources", {}).get(fam) not in ("question", "conversation"):
                    continue
                k = f"{fam}:{resolved[fam]}"
                row = db.fetch_one(conn, "SELECT uses, conversations FROM daa_user_memory WHERE user_id = :u AND kind = 'mode_seen' AND k = :k", {"u": user_id, "k": k})
                if row:
                    convs = [c for c in str(row["conversations"] or "").split(",") if c]
                    if str(conversation_id) not in convs:
                        convs.append(str(conversation_id))
                    db.execute(conn, "UPDATE daa_user_memory SET uses = uses + 1, conversations = :c, last_used = SYSTIMESTAMP WHERE user_id = :u AND kind = 'mode_seen' AND k = :k",
                               {"c": ",".join(convs[-30:]), "u": user_id, "k": k})
                else:
                    db.execute(conn, "INSERT INTO daa_user_memory (user_id, kind, k, uses, conversations) VALUES (:u, 'mode_seen', :k, 1, :c)", {"u": user_id, "k": k, "c": str(conversation_id)})
                n += 1
    except Exception as exc:  # noqa: BLE001
        log.info("mode pick not counted: %s", exc)
    return n


# --------------------------------------------------------------------------- #
# the chat: two conversation-scope decisions
# --------------------------------------------------------------------------- #

def conversation_modes(user_id: int, conversation_id: Optional[int]) -> Dict[str, str]:
    """The modes this chat chose, read directly (allowed even when Memory is off: it is the switch itself)."""
    if not conversation_id:
        return {}
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT k, v FROM daa_decisions WHERE user_id = :u AND conversation_id = :c AND scope = 'conversation' AND active = 'Y' AND k IN ('thinking mode', 'memory mode')",
                                {"u": user_id, "c": conversation_id})
    except Exception as exc:  # noqa: BLE001
        log.info("conversation modes unavailable: %s", exc)
        return {}
    out: Dict[str, str] = {}
    for r in rows:
        fam = "thinking" if r["k"] == "thinking mode" else "memory"
        v = _norm(fam, r["v"])
        if v:
            out[fam] = v
    return out


def set_conversation_modes(user_id: int, conversation_id: int, target: Optional[TargetConfig], thinking: Any = None, memory: Any = None, clear: bool = False) -> Dict[str, Any]:
    """Set (or clear) the chat's modes. A value of None leaves that family as it is."""
    from . import memory as _mem
    done: Dict[str, Any] = {}
    if clear:
        for fam in FAMILIES:
            _mem.forget(user_id, conversation_id=conversation_id, key=DECISION_KEY[fam])
        return {"ok": True, "cleared": True}
    for fam, val in (("thinking", thinking), ("memory", memory)):
        if val is None:
            continue
        v = normalize(fam, val)
        _mem.decide(user_id, conversation_id, target, DECISION_KEY[fam], v, "user_said")
        done[fam] = v
    return {"ok": True, **done}


# --------------------------------------------------------------------------- #
# resolution
# --------------------------------------------------------------------------- #

def resolve(user_id: int, conversation_id: Optional[int], target: Optional[TargetConfig], thinking: Any = None, memory: Any = None,
            skill_min_grade: Optional[str] = None, settings: Any = None) -> Dict[str, Any]:
    """The modes of one run and where each came from. Never raises: a bad value falls back to the next level."""
    s = settings or get_config().settings
    out: Dict[str, Any] = {"thinking": None, "memory": None, "sources": {}, "ceiling": ceiling(target, s), "notes": [], "clamped": False, "floored": False,
                           "ask": {"thinking": _norm("thinking", thinking), "memory": _norm("memory", memory)}}
    conv = conversation_modes(user_id, conversation_id) if conversation_id else {}
    mine = user_default(user_id) if user_id else {}
    for fam, asked in (("thinking", thinking), ("memory", memory)):
        v = _norm(fam, asked)
        src = "question" if v else None
        if not v and conv.get(fam):
            v, src = conv[fam], "conversation"
        if not v and mine.get(fam):
            v, src = mine[fam]["value"], mine[fam]["source"]
        if not v:
            v, src = admin_default(fam, s), "admin"
        out[fam], out["sources"][fam] = v, src
    # master switches
    if not getattr(s, "critique_enabled", True) and out["thinking"] != "off":
        out["thinking"], out["sources"]["thinking"] = "off", "master"
        out["notes"].append("The critique layer is switched off in settings (critique_enabled: false).")
    if not getattr(s, "memory_enabled", True) and out["memory"] != "off":
        out["memory"], out["sources"]["memory"] = "off", "master"
        out["notes"].append("The memory engine is switched off in settings (memory_enabled: false).")
    # the admin ceiling on Thinking for this target
    cap = out["ceiling"]
    if cap and _RANK[out["thinking"]] > _RANK[cap]:
        out["notes"].append(f"Thinking is capped at {LABEL['thinking'][cap]} on {target.code if target else 'this database'} by the admin.")
        out["thinking"], out["sources"]["thinking"], out["clamped"] = cap, "ceiling", True
    # the floor a skill's quality bar needs
    mg = str(skill_min_grade or "").upper()
    if mg in ("A", "B") and out["thinking"] == "off" and out["sources"]["thinking"] not in ("ceiling", "master"):
        out["thinking"], out["sources"]["thinking"], out["floored"] = "check", "floor", True
        out["notes"].append(f"The skill requires grade {mg}, so its answer is checked (Thinking: Check).")
    elif mg in ("A", "B") and out["thinking"] == "off":
        out["notes"].append(f"The skill requires grade {mg}, but Thinking is off here; the run is not graded.")
    out["model"] = (getattr(s, "critic_model", "") or "").strip() or None
    return out


def is_default(resolved: Dict[str, Any], settings: Any = None) -> Dict[str, bool]:
    """Which families sit at the office default (the chips show only what differs)."""
    s = settings or get_config().settings
    return {fam: resolved.get(fam) == admin_default(fam, s) for fam in FAMILIES}


# --------------------------------------------------------------------------- #
# what the agent, the UI and the record see
# --------------------------------------------------------------------------- #

def chips(resolved: Dict[str, Any], settings: Any = None) -> List[Dict[str, str]]:
    """Short labels for the question: only what differs from the office default."""
    s = settings or get_config().settings
    out = []
    dflt = is_default(resolved, s)
    t, m = resolved.get("thinking"), resolved.get("memory")
    if not dflt["thinking"] or resolved.get("clamped") or resolved.get("floored"):
        out.append({"family": "thinking", "value": t, "label": {"off": "Not checked", "check": "Check", "deep": "Thinking"}[t], "why": SOURCE_WORD.get(resolved["sources"].get("thinking"), "")})
    if not dflt["memory"]:
        out.append({"family": "memory", "value": m, "label": {"off": "Memory off", "use": "Memory: use only", "learn": "Memory: learn"}[m], "why": SOURCE_WORD.get(resolved["sources"].get("memory"), "")})
    return out


def explain(resolved: Dict[str, Any]) -> str:
    """One line for the activity log."""
    t, m = resolved.get("thinking"), resolved.get("memory")
    st, sm = resolved["sources"].get("thinking"), resolved["sources"].get("memory")
    parts = [f"Thinking: {LABEL['thinking'][t]} ({SOURCE_WORD.get(st, st)})", f"Memory: {LABEL['memory'][m]} ({SOURCE_WORD.get(sm, sm)})"]
    return "Modes -- " + " · ".join(parts)


def render(resolved: Dict[str, Any]) -> str:
    """The block of the brief the agent reads. Short: it changes what the agent may rely on, not how it works."""
    t, m = resolved.get("thinking"), resolved.get("memory")
    lines = ["## Run modes (chosen by the person)"]
    if m == "off":
        lines.append("- Memory: OFF for this run. Nothing from earlier turns or chats was loaded for you; do not call remember, forget, recall_conversations or correct "
                     "(they are disabled); answer from the question, the attached documents and the database alone. Do not refer to earlier decisions.")
    elif m == "use":
        lines.append("- Memory: USE only. Apply the decisions, defaults and recall given above, but nothing from this chat is learned across chats: remember() works "
                     "for this conversation only (scope=user / target are refused) and correct() is disabled. Do not promise to remember anything beyond this chat.")
    else:
        lines.append("- Memory: LEARN (normal). Decisions you record and corrections the person makes are kept.")
    if t == "off":
        lines.append("- Thinking: OFF. No critic reads your answer and nothing is repaired afterwards; the critique() tool is disabled. Check your own numbers before you answer.")
    elif t == "deep":
        lines.append("- Thinking: ON. After you answer, a critic reads it against the question and the queries, and a blocking finding triggers one repair run of yours. "
                     "Make every figure traceable to a query result so the critic can confirm it.")
    else:
        lines.append("- Thinking: CHECK. The deterministic critics read your answer (SQL, numbers, contract, visuals); nothing is re-run. Make every figure traceable.")
    return "\n".join(lines)


def for_record(resolved: Dict[str, Any]) -> Dict[str, Any]:
    """What is kept with the message (the brief) and sent to the UI."""
    return {"thinking": resolved.get("thinking"), "memory": resolved.get("memory"), "sources": dict(resolved.get("sources") or {}), "ceiling": resolved.get("ceiling"),
            "clamped": bool(resolved.get("clamped")), "floored": bool(resolved.get("floored")), "notes": list(resolved.get("notes") or []), "chips": chips(resolved)}


def options(user_id: int, target: Optional[TargetConfig], conversation_id: Optional[int] = None) -> Dict[str, Any]:
    """What the run-options control shows: every mode with its label and hint, what applies now and why, the
    ceiling, the person's defaults, the office defaults, and what Thinking has cost on this target lately."""
    s = get_config().settings
    res = resolve(user_id, conversation_id, target)
    cap = res["ceiling"]
    fams = []
    for fam in FAMILIES:
        vals = THINKING if fam == "thinking" else MEMORY
        items = []
        for v in vals:
            allowed = True
            why = ""
            if fam == "thinking" and cap and _RANK[v] > _RANK[cap]:
                allowed, why = False, f"capped at {LABEL['thinking'][cap]} on {target.code if target else 'this database'}"
            if fam == "thinking" and not getattr(s, "critique_enabled", True) and v != "off":
                allowed, why = False, "the critique layer is off in settings"
            if fam == "memory" and not getattr(s, "memory_enabled", True) and v != "off":
                allowed, why = False, "the memory engine is off in settings"
            items.append({"value": v, "label": LABEL[fam][v], "hint": HINT[fam][v], "allowed": allowed, "why": why})
        fams.append({"family": fam, "title": "Thinking" if fam == "thinking" else "Memory", "current": res[fam], "source": res["sources"][fam],
                     "source_word": SOURCE_WORD.get(res["sources"][fam], ""), "office": admin_default(fam, s), "options": items})
    return {"families": fams, "defaults": user_default(user_id), "conversation": conversation_modes(user_id, conversation_id) if conversation_id else {},
            "ceiling": cap, "notes": res["notes"], "estimate": estimate(target), "learning": bool(getattr(s, "mode_learning", True)) and res["memory"] == "learn"}


def estimate(target: Optional[TargetConfig], days: int = 30) -> Dict[str, Any]:
    """What each Thinking mode has cost on this target lately, from DAA_EVALS (mean elapsed and cost per answer)."""
    out: Dict[str, Any] = {"days": days, "by_mode": {}}
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT thinking, COUNT(*) AS n, AVG(elapsed_sec) AS el, AVG(cost_usd) AS cost, SUM(CASE WHEN repaired = 'Y' THEN 1 ELSE 0 END) AS rep "
                                      "FROM daa_evals WHERE created_at > SYSTIMESTAMP - :d" + (" AND env_code = :e AND db_code = :b" if target else "") + " GROUP BY thinking",
                                {"d": days, **({"e": target.env, "b": target.db} if target else {})})
    except Exception as exc:  # noqa: BLE001
        log.info("mode estimate unavailable: %s", exc)
        return out
    for r in rows:
        if r.get("thinking"):
            out["by_mode"][str(r["thinking"])] = {"answers": int(r["n"] or 0), "elapsed_sec": round(float(r["el"] or 0)), "cost_usd": round(float(r["cost"] or 0), 3), "repaired": int(r["rep"] or 0)}
    chk, dp = out["by_mode"].get("check"), out["by_mode"].get("deep")
    if chk and dp and chk["answers"] >= 3 and dp["answers"] >= 3:
        out["deep_extra"] = {"elapsed_sec": max(0, dp["elapsed_sec"] - chk["elapsed_sec"]), "cost_usd": round(max(0.0, dp["cost_usd"] - chk["cost_usd"]), 3)}
    return out


def sentence_for_estimate(est: Dict[str, Any]) -> str:
    ex = (est or {}).get("deep_extra")
    if not ex:
        return "Thinking adds the critic's minute or two and, when something is blocking, one repair run; typically a third more cost."
    mins = ex["elapsed_sec"] / 60.0
    return f"Thinking has added about {mins:.0f} min and ${ex['cost_usd']:.2f} per answer here in the last {est.get('days', 30)} days."


_MODE_WORDS = re.compile(r"^\s*(?:/?(?:thinking\s*[:=]?\s*(?:off|on|check|deep)|memory\s*[:=]\s*(?:off|only|on|use|learn))\b[\s,;]*)+", re.I)


def from_message(question: str) -> Tuple[Dict[str, str], str]:
    """Leading words like 'thinking: on' / 'memory: off' in a message choose the modes for that question and are
    stripped from it: ({thinking, memory}, rest). Accepted: thinking off|check|on|deep (colon optional), memory: off|use|learn
    (the colon is required, so 'memory use of the server' stays a question)."""
    m = _MODE_WORDS.match(question or "")
    if not m:
        return {}, question or ""
    head = m.group(0)
    picked: Dict[str, str] = {}
    for fam, val in re.findall(r"(thinking|memory)\s*[:=]?\s*(off|only|on|check|deep|use|learn)\b", head, re.I):
        fam = fam.lower()
        v = _norm(fam, "use" if val.lower() == "only" else val)
        if v:
            picked[fam] = v
    return picked, (question or "")[m.end():].strip()
