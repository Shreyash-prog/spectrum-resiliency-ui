"""
Memory engine (v7.1): what the tool remembers between turns, between runs, and between conversations.

Seven kinds of memory, all written by the tool itself from what happens (nothing is typed in), all rows in the app
schema (sql/009_memory.sql), no data rows ever stored, every Oracle access still a guarded SELECT:

  1. checkpoint        where a run was when it stopped (Stop, timeout, idle, crash): the plan state per ask, the
                       datasets it had, the decisions in force. Kept with the assistant message. The next message is
                       classified as a continuation ("continue", "go on but use UAT", "also add...") and the brief
                       says what is done, what is partial, what is left, and what changed.
  2. decisions         facts a conversation settled: the date column, exclusions, the window, formats, "do not ask".
                       From clarification answers, explicit `remember`, corrections, and a few patterns in what the
                       person writes. Scoped conversation > user > target; latest active wins; a decision naming a
                       column is validated against the catalog before it is applied.
  3. rolling summary   a deterministic structured summary per conversation (objects used, decisions, artifacts, open
                       items, last result) -- and session ROLLOVER: when the agent's transcript grows past a size or
                       the conversation past N messages, the next question starts a fresh Claude session seeded with
                       the summary instead of re-reading the whole transcript; the old transcript file is deleted.
  4. recipes           (datasets.py) a dataset is memory of HOW to get rows: expired parquet is re-hydrated from the
                       stored SELECT; `pin_dataset` keeps one for 7 days.
  5. user defaults     how a person usually wants things, counted from their own requests (formats, styles, question
                       policy, windows): a default once seen 3+ times in 2+ conversations, shown as "(your usual: ...)".
  6. recall            an inverted term index over a person's own conversations for "like we did last month".
  7. answer / avoid    (knowledge.py) answers to repeat questions and tables the person corrected, per target.

memory_block() gathers what the current question needs; intake puts it in the brief; the runner saves what the
run produced. Every write is best effort: a memory failure never breaks a run.
"""
from __future__ import annotations

import json
import logging
import math
import re
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import db
from .config import TargetConfig, get_config

log = logging.getLogger("daa.memory")

# --------------------------------------------------------------------------- #
# 1. Checkpoint
# --------------------------------------------------------------------------- #

CONTINUE_WORDS = re.compile(r"^\s*(continue|go on|carry on|resume|pick up(?: where you| from where)?(?: left off| stopped| it stopped)?|keep going|proceed|finish(?: it| up| the rest)?|complete(?: it| the rest)?|"
                            r"ok(?:ay)?[,.]? (?:continue|go on|proceed)|yes[,.]? (?:continue|go on|proceed))\b", re.I)
BARE_GO = re.compile(r"^\s*(next|go|ok|okay|yes|please continue|carry on)\s*[.!]?\s*$", re.I)
CONTINUE_WITH = re.compile(r"\b(continue|go on|carry on|resume|pick up|proceed|keep going)\b.*\b(but|with|using|and|on|in|for|after|now)\b", re.I)
ADDITIONAL = re.compile(r"^\s*(also|and|plus|additionally|one more thing|in addition|then)\b", re.I)


def build_checkpoint(work: Optional[Dict[str, Any]], audit: Optional[Dict[str, Any]], produced: Dict[str, Any], stopped: Optional[str],
                     datasets: List[Dict[str, Any]], decisions: List[Dict[str, Any]], elapsed_sec: float, last_tool: str = "") -> Dict[str, Any]:
    """Pure: the state a stopped or finished run leaves behind. `audit` is curation.audit(); `produced` the run's
    counts; `datasets` the conversation's dataset briefs [{name, rows, query_id}]."""
    asks = []
    status_by = {r["ask"]: r for r in (audit or {}).get("results") or []} if audit else {}
    for a in (work or {}).get("asks") or []:
        r = status_by.get(a["n"]) or {}
        st = r.get("status") or ("missing" if stopped else "covered")
        asks.append({"n": a["n"], "kind": a["kind"], "text": a.get("text", "")[:140], "status": {"covered": "done", "partial": "partial", "missing": "not_started"}.get(st, st),
                     "why": "; ".join(r.get("why") or [])[:200], "expects": a.get("expects"), **({"edit": a["edit"]} if a.get("edit") else {}),
                     **({"skill_id": a["skill_id"], "step": a.get("step")} if a.get("skill_id") else {})})
    return {"v": 1, "at": time.time(), "stopped_by": stopped or None, "elapsed_sec": round(elapsed_sec), "last_tool": last_tool,
            "asks": asks, "produced": {k: (v if isinstance(v, int) else len(v)) for k, v in produced.items() if k in ("charts", "visuals", "dashboards", "reports", "files", "diagrams")},
            "datasets": [{"name": d.get("name"), "rows": d.get("row_count") or d.get("rows"), "query_id": d.get("query_id")} for d in datasets[:20]],
            "decisions": [{"k": d["k"], "v": d["v"]} for d in decisions[:20]],
            "resumable": bool(stopped) or any(a["status"] != "done" for a in asks)}


def save_checkpoint(message_id: int, cp: Dict[str, Any]) -> None:
    try:
        with db.app_conn() as conn:
            db.execute(conn, "UPDATE daa_messages SET checkpoint = :c WHERE message_id = :m", {"c": json.dumps(cp, default=str)[:60000], "m": message_id})
    except Exception as exc:  # noqa: BLE001
        log.info("checkpoint not saved: %s", exc)


def last_checkpoint(conversation_id: int) -> Optional[Dict[str, Any]]:
    """The newest assistant message's checkpoint when it is resumable (something stopped or was left undone)."""
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT message_id, checkpoint FROM daa_messages WHERE conversation_id = :c AND role = 'assistant' "
                                      "ORDER BY message_id DESC FETCH FIRST 3 ROWS ONLY", {"c": conversation_id})
            # v7.5: a hard stop or a Memory-off turn writes no checkpoint; it must not hide the resumable one just before it
            row = next((r for r in rows if r.get("checkpoint")), None)
        if not row or not row.get("checkpoint"):
            return None
        raw = row["checkpoint"]
        cp = json.loads(raw.read() if hasattr(raw, "read") else str(raw))
        cp["message_id"] = row["message_id"]
        return cp if cp.get("resumable") else None
    except Exception as exc:  # noqa: BLE001
        log.info("checkpoint not loaded: %s", exc)
        return None


def continuation(question: str, cp: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Is this message picking up a stopped run? {"mode": continue | continue_with | additional, "instruction": ...}"""
    if not cp:
        return None
    q = (question or "").strip()
    if not q:
        return None
    left = [a for a in cp.get("asks") or [] if a["status"] != "done"]
    if BARE_GO.match(q):
        return {"mode": "continue", "instruction": "", "left": left}
    if CONTINUE_WORDS.match(q):
        rest = CONTINUE_WORDS.sub("", q, count=1).strip(" ,.-—:")
        return {"mode": "continue_with" if rest else "continue", "instruction": rest, "left": left}
    if CONTINUE_WITH.search(q) and len(q) < 200:
        return {"mode": "continue_with", "instruction": q, "left": left}
    if ADDITIONAL.match(q) and len(q) < 300 and cp.get("stopped_by") and left:
        # v7.5: "And the total?" after a stopped dashboard run used to re-plan the whole dashboard. An "also/and" message
        # continues the stopped work only when it names the leftover work itself (a kind or a word of a left ask).
        body = q.lower()
        kinds = {str(a.get("kind") or "").lower() for a in left}
        words = {w for a in left for w in re.findall(r"[a-z]{4,}", str(a.get("text") or "").lower())}
        adds = re.search(r"^\s*(?:also|and|plus|additionally|in addition|then|one more thing)[,:]?\s+(?:please\s+)?(?:add|include|build|make|create|export|give|show|put|generate|draw|write|produce|do)\b", body)
        if adds or any(k and k in body for k in kinds) or any(w in body for w in words) or re.search(r"\b(the rest|remaining|left over|what is left|finish)\b", body):
            return {"mode": "additional", "instruction": q, "left": left}
    return None


def render_resume(cp: Dict[str, Any], cont: Dict[str, Any]) -> str:
    lines = ["## Resume (memory engine: the previous run did not finish)"]
    lines.append(f"It stopped {'because: ' + cp['stopped_by'] if cp.get('stopped_by') else 'with work left'} after {cp.get('elapsed_sec', 0)} s"
                 + (f", last tool: {cp['last_tool']}" if cp.get("last_tool") else "") + ".")
    for a in cp.get("asks") or []:
        tag = {"done": "DONE", "partial": "PARTIAL", "not_started": "NOT STARTED"}.get(a["status"], a["status"].upper())
        lines.append(f"- ask {a['n']} [{a['kind']}] {tag}: \"{a['text']}\"" + (f" -- {a['why']}" if a.get("why") and a["status"] != "done" else ""))
    if cp.get("datasets"):
        lines.append("Datasets from that run (reuse them; a missing one is re-extracted from its SQL automatically): " +
                     ", ".join(f"{d['name']} ({d['rows']} rows)" for d in cp["datasets"] if d.get("name")))
    if cp.get("decisions"):
        lines.append("Decisions already in force: " + "; ".join(f"{d['k']} = {d['v']}" for d in cp["decisions"]))
    if cont["mode"] == "continue":
        lines.append("Instruction: continue exactly where it stopped. Do NOT redo the DONE asks; deliver the PARTIAL and NOT STARTED ones.")
    elif cont["mode"] == "continue_with":
        lines.append(f"Instruction: continue where it stopped WITH THIS CHANGE: \"{cont['instruction']}\". Re-do a DONE ask only if the change affects it; say which.")
    else:
        lines.append(f"Instruction: deliver the remaining asks AND this additional request: \"{cont['instruction']}\".")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# 2. Decisions
# --------------------------------------------------------------------------- #

DECISION_PATTERNS = [
    (re.compile(r"\b(?:use|treat|take|consider)\s+([A-Z][A-Z0-9_]{2,}(?:\.[A-Z][A-Z0-9_]+)?)\s+as\s+(?:the\s+)?(load date|date column|time axis|date|key|business key|measure|primary key)\b", re.I),
     lambda m: ({"date": "date column"}.get(m.group(2).lower(), m.group(2).lower()), m.group(1).upper())),
    (re.compile(r"\b(?:always\s+)?exclude\s+([^.;,]{3,80}?)(?:\s+from now on|\s+always|\s+going forward)?(?=[.;,]|$)", re.I), lambda m: ("exclusions", "exclude " + m.group(1).strip())),
    (re.compile(r"\b(?:from now on|going forward|always|for the rest of this (?:chat|conversation)),?\s+(?:use|report in|give me|export to|produce)\s+([a-z0-9 ,/&+-]{2,60}?)(?=[.;]|$)", re.I), lambda m: ("standing instruction", m.group(1).strip())),
    (re.compile(r"\b(?:the|our)\s+(?:fiscal|financial)\s+year\s+(?:starts|begins)\s+(?:in|on)\s+([a-z]+(?:\s+\d{1,2})?)", re.I), lambda m: ("fiscal year start", m.group(1))),
    (re.compile(r"\b(?:currency|amounts?)\s+(?:is|are|in)\s+([A-Z]{3})\b"), lambda m: ("currency", m.group(1))),
    (re.compile(r"\b(?:don'?t|do not|never)\s+ask\s+(?:me\s+)?(?:any\s+)?questions?\b", re.I), lambda m: ("questions", "do not ask; decide and list assumptions")),
]
_SCOPE_RANK = {"conversation": 0, "user": 1, "target": 2}


def decide(user_id: int, conversation_id: Optional[int], target: Optional[TargetConfig], key: str, value: str, source: str,
           scope: str = "conversation", message_id: Optional[int] = None) -> Optional[int]:
    """Record a decision; an active one with the same key in the same scope is replaced (kept, inactive, linked)."""
    k = _norm_key(key)
    v = re.sub(r"\s+", " ", str(value or "")).strip()[:2000]
    if not k or not v:
        return None
    try:                                                              # nothing that looks like a credential is remembered (app/security/redact.py)
        from app.security import redact as _sec_redact
        if _sec_redact.contains_secret(k + " " + v, strict=True):
            return None
    except ImportError:
        pass
    try:
        with db.app_conn() as conn:
            prev = db.fetch_all(conn, "SELECT decision_id, v FROM daa_decisions WHERE user_id = :u AND scope = :s AND k = :k AND active = 'Y'"
                                      + (" AND conversation_id = :c" if scope == "conversation" else "")
                                      + (" AND env_code = :e AND db_code = :d" if scope == "target" and target else ""),
                                {"u": user_id, "s": scope, "k": k, **({"c": conversation_id} if scope == "conversation" else {}),
                                 **({"e": target.env, "d": target.db} if scope == "target" and target else {})})
            if prev and any(str(p["v"]).strip().lower() == v.lower() for p in prev):
                return int(prev[0]["decision_id"])
            new_id = db.insert_returning_id(conn, "INSERT INTO daa_decisions (scope, user_id, conversation_id, env_code, db_code, k, v, source, message_id) "
                                                  "VALUES (:s, :u, :c, :e, :d, :k, :v, :src, :m)",
                                            {"s": scope, "u": user_id, "c": conversation_id if scope == "conversation" else None,
                                             "e": target.env if target else None, "d": target.db if target else None, "k": k, "v": v, "src": source, "m": message_id}, "decision_id")
            for p in prev:
                db.execute(conn, "UPDATE daa_decisions SET active = 'N', replaced_by = :n WHERE decision_id = :i", {"n": new_id, "i": p["decision_id"]})
            return int(new_id)
    except Exception as exc:  # noqa: BLE001
        log.info("decision not saved: %s", exc)
        return None


def forget(user_id: int, decision_id: Optional[int] = None, conversation_id: Optional[int] = None, key: Optional[str] = None,
           scope: Optional[str] = None, keep_modes: bool = True) -> int:
    """Deactivate one decision, every decision with a key (in the conversation, or -- v7.5 -- in the user / target scope
    when `scope` says so), or all of a conversation's decisions. The chat's Thinking / Memory picks live in the same
    table under MODE_KEYS and survive a "forget this conversation" unless keep_modes is False."""
    try:
        with db.app_conn() as conn:
            if decision_id:
                return db.execute(conn, "UPDATE daa_decisions SET active = 'N' WHERE decision_id = :i AND user_id = :u AND active = 'Y'", {"i": decision_id, "u": user_id})
            if key and scope in ("user", "target"):
                return db.execute(conn, "UPDATE daa_decisions SET active = 'N' WHERE user_id = :u AND scope = :s AND conversation_id IS NULL AND k = :k AND active = 'Y'",
                                  {"u": user_id, "s": scope, "k": _norm_key(key)})
            if key and conversation_id:
                n = db.execute(conn, "UPDATE daa_decisions SET active = 'N' WHERE user_id = :u AND conversation_id = :c AND k = :k AND active = 'Y'", {"u": user_id, "c": conversation_id, "k": _norm_key(key)})
                if not n and scope is None:                        # the agent asked to forget a rule that lives above the conversation
                    n = db.execute(conn, "UPDATE daa_decisions SET active = 'N' WHERE user_id = :u AND conversation_id IS NULL AND k = :k AND active = 'Y'", {"u": user_id, "k": _norm_key(key)})
                return n
            if conversation_id:
                modes = " AND k NOT IN ('" + "', '".join(MODE_KEYS) + "')" if keep_modes else ""
                return db.execute(conn, "UPDATE daa_decisions SET active = 'N' WHERE user_id = :u AND conversation_id = :c AND active = 'Y'" + modes, {"u": user_id, "c": conversation_id})
    except Exception as exc:  # noqa: BLE001
        log.info("decision not forgotten: %s", exc)
    return 0


def active_decisions(user_id: int, conversation_id: Optional[int], target: Optional[TargetConfig]) -> List[Dict[str, Any]]:
    """Active decisions with precedence conversation > user > target (one per key), newest first within a scope."""
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT decision_id, scope, conversation_id, env_code, db_code, k, v, source, created_at FROM daa_decisions "
                                      "WHERE user_id = :u AND active = 'Y' AND (scope = 'user' OR (scope = 'conversation' AND conversation_id = :c) "
                                      "OR (scope = 'target' AND env_code = :e AND db_code = :d)) ORDER BY created_at DESC",
                                {"u": user_id, "c": conversation_id or -1, "e": target.env if target else "", "d": target.db if target else ""})
    except Exception as exc:  # noqa: BLE001
        log.info("decisions unavailable: %s", exc)
        return []
    best: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        k = str(r["k"])
        if k in MODE_KEYS:                                      # v7.4: the chat's run modes are read by modes.py, never shown to the agent
            continue
        cur = best.get(k)
        if cur is None or _SCOPE_RANK[r["scope"]] < _SCOPE_RANK[cur["scope"]]:
            best[k] = {"decision_id": int(r["decision_id"]), "scope": r["scope"], "k": k, "v": str(r["v"]), "source": r["source"], "created_at": str(r["created_at"])[:16]}
    out = list(best.values())
    if target:
        _validate_against_catalog(out, target)
    return out


def _validate_against_catalog(decisions: List[Dict[str, Any]], target: TargetConfig) -> None:
    """A decision naming a column or table that no longer exists is kept but flagged stale (not applied as a rule)."""
    try:
        from . import catalog
        cat = catalog.get(target)
    except Exception:  # noqa: BLE001
        cat = None
    if not cat:
        return
    cols: set = set(); tabs: set = set()
    for t in cat.get("tables", []):
        tabs.add(t["table"].upper()); tabs.add(f"{t['schema']}.{t['table']}".upper())
        for c in t.get("columns") or []:
            cols.add(c["name"].upper())
    for d in decisions:
        # only identifier-looking names (an underscore or a schema dot) are checked: PDF, USD, TEST are words, not columns
        names = [n for n in re.findall(r"\b[A-Z][A-Z0-9_]{2,}(?:\.[A-Z][A-Z0-9_]+)?\b", d["v"]) if "_" in n or "." in n]
        bad = [n for n in names if n not in cols and n not in tabs and n.split(".")[-1] not in cols]
        if names and bad and len(bad) == len(names):
            d["stale"] = f"{', '.join(bad[:3])} not in this database's catalog"


def decisions_from_answers(user_id: int, conversation_id: int, target: TargetConfig, qset: Dict[str, Any], message_id: Optional[int]) -> int:
    """Every answered clarification question becomes a conversation decision: key = the question (normalised), value = the choice."""
    n = 0
    by_id = {q["id"]: q for q in qset.get("questions", [])}
    for a in qset.get("answers", []):
        q = by_id.get(a["id"]) or {}
        texts = list(a.get("texts") or [])
        if not texts and a.get("choice"):
            opts = {o["key"]: o.get("text", "") for o in q.get("options") or []}
            texts = [opts.get(k, k) for k in a["choice"]]
        value = "; ".join(t for t in texts if t) + (f" — {a['other']}" if a.get("other") else "")
        if value.strip() and q.get("question"):
            if decide(user_id, conversation_id, target, q["question"], value.strip(), "answer", message_id=message_id):
                n += 1
    return n


def decisions_from_text(user_id: int, conversation_id: int, target: TargetConfig, text: str, message_id: Optional[int], learn: bool = True) -> int:
    """Rules stated in the message. "From now on / always / going forward" makes a user-scope rule -- only when the memory
    mode is Learn (v7.5): under Use, nothing leaves the conversation, as the switch promises."""
    n = 0
    for rx, make in DECISION_PATTERNS:
        for m in rx.finditer(text or ""):
            try:
                k, v = make(m)
            except Exception:  # noqa: BLE001
                continue
            scope = "user" if learn and re.search(r"\b(from now on|always|going forward)\b", m.group(0), re.I) else "conversation"
            if decide(user_id, conversation_id, target, k, v, "user_said", scope=scope, message_id=message_id):
                n += 1
    return n


MAX_ANSWER_DECISIONS = 8                                            # v7.5: answer-derived decisions rendered into the prompt
_TABLE_REF = re.compile(r"\b([a-z_][a-z0-9_$#]*\.[a-z_][a-z0-9_$#]*)\b")


def _answer_text(content: str) -> str:
    """The prose of a stored assistant message. The content is a JSON block array that may be cut by a LOB substring,
    so the text blocks are pulled out by regex when the JSON does not parse (v7.5; before, a cut array produced the raw
    JSON prefix as the "last answer")."""
    content = str(content or "")
    try:
        blocks = json.loads(content) if content.startswith("[") else [{"type": "text", "text": content}]
        text = " ".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
    except ValueError:
        parts = re.findall(r'"type":\s*"text",\s*"text":\s*"((?:[^"\\]|\\.)*)', content)
        text = " ".join(parts) if parts else re.sub(r"^\[\{.*?\"text\":\s*\"", "", content)
        try:
            text = json.loads('"' + text.replace('"', '\\"') + '"') if parts else text
        except ValueError:
            pass
    return re.sub(r"\s+", " ", text).strip()


def _norm_key(key: str) -> str:
    k = re.sub(r"\s+", " ", str(key or "").strip().lower()).strip(" ?:.")
    return k[:200]


def render_decisions(decisions: List[Dict[str, Any]]) -> str:
    live = [d for d in decisions if not d.get("stale")]
    stale = [d for d in decisions if d.get("stale")]
    if not live and not stale:
        return ""
    lines = ["## Decisions in force (memory engine; follow them, do not ask about them again; the person can change them by saying so. "
             "What the current question states explicitly wins over any line here.)"]
    # v7.5: rules the person stated or corrected come first; answers to earlier clarification questions are capped so a
    # long design conversation does not fill the prompt with one-off choices (the Memory panel still lists all of them)
    rules = [d for d in live if d.get("source") in ("user_said", "remember", "correction", "user")]
    answered = [d for d in live if d not in rules]
    answered = sorted(answered, key=lambda d: -int(d.get("decision_id") or 0))
    shown = rules + answered[:MAX_ANSWER_DECISIONS]
    for d in shown:
        lines.append(f"- {d['k']}: {d['v']}  [{d['scope']}, from {d['source']}]")
    if len(answered) > MAX_ANSWER_DECISIONS:
        lines.append(f"- ({len(answered) - MAX_ANSWER_DECISIONS} more answered questions apply; the Memory panel lists them)")
    for d in stale:
        lines.append(f"- (stale, not applied) {d['k']}: {d['v']} -- {d['stale']}")
    return "\n".join(lines)


def covers_question(decisions: List[Dict[str, Any]], question_text: str) -> Optional[Dict[str, Any]]:
    """A decision whose key shares most content words with a clarification question (so the question is not re-asked)."""
    words = {w for w in re.findall(r"[a-z0-9_]{3,}", (question_text or "").lower()) if w not in _STOP}
    if not words:
        return None
    q_tables = set(_TABLE_REF.findall((question_text or "").lower()))
    for d in decisions:
        if d.get("stale"):
            continue
        kw = {w for w in re.findall(r"[a-z0-9_]{3,}", d["k"].lower()) if w not in _STOP}
        if kw and len(words & kw) / max(1, len(words | kw)) >= 0.5:
            # v7.5: "date column for EDW.TABLE_A" must not settle the same question about TABLE_B
            d_tables = set(_TABLE_REF.findall((d["k"] + " " + str(d.get("v") or "")).lower()))
            if q_tables and d_tables and not (q_tables & d_tables):
                continue
            return d
    return None


_STOP = {"the", "which", "what", "should", "would", "does", "that", "this", "with", "from", "for", "and", "you", "your", "are", "use", "treat", "have", "want", "need", "into"}


# --------------------------------------------------------------------------- #
# 3. Rolling summary and session rollover
# --------------------------------------------------------------------------- #

def build_summary(user_id: int, conversation_id: int, target: Optional[TargetConfig]) -> Dict[str, Any]:
    """Deterministic structured summary of a conversation from what is stored: no model call, never invents."""
    out: Dict[str, Any] = {"v": 1, "at": time.time(), "turns": 0, "objects": {"tables": [], "date_columns": []}, "task_types": [], "decisions": [],
                           "artifacts": {}, "open": [], "last": {"question": "", "answer": ""}, "upto_message_id": None}
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT message_id, role, DBMS_LOB.SUBSTR(content, 4000, 1) AS content, brief FROM daa_messages "
                                      "WHERE conversation_id = :c ORDER BY message_id", {"c": conversation_id})
    except Exception as exc:  # noqa: BLE001
        log.info("summary: messages unavailable: %s", exc)
        rows = []
    tables: Dict[str, int] = defaultdict(int); dates: Dict[str, int] = defaultdict(int); types: Dict[str, int] = defaultdict(int)
    last_q, last_a = "", ""
    pairs: List[Dict[str, str]] = []                      # the latest questions with their answers: what a follow-up ("based on this, check X") builds on
    for r in rows:
        out["upto_message_id"] = int(r["message_id"])
        content = str(r.get("content") or "")
        if r["role"] == "user":
            out["turns"] += 1
            last_q = content[:300]
            pairs.append({"q": content[:400], "a": ""})
            raw = r.get("brief")
            if raw:
                try:
                    b = json.loads(raw.read() if hasattr(raw, "read") else str(raw))
                    for t in b.get("task_types") or []:
                        types[t] += 1
                    for o in (b.get("subjects") or {}).get("in_this_database") or []:
                        tables[o.get("name", "").upper()] += 1
                except ValueError:
                    pass
        else:
            last_a = _answer_text(content)[:400]
            if pairs:
                pairs[-1]["a"] = _answer_text(content)[:3500]
    # tables and date columns the queries really used (knowledge facts are per target; the query log is per conversation)
    try:
        with db.app_conn() as conn:
            qrows = db.fetch_all(conn, "SELECT DBMS_LOB.SUBSTR(sql_text, 2000, 1) AS sql_text FROM daa_query_log WHERE conversation_id = :c AND status = 'OK' "
                                       "ORDER BY executed_at DESC FETCH FIRST 60 ROWS ONLY", {"c": conversation_id})
        for q in qrows:
            for t in re.findall(r"\b([A-Z][A-Z0-9_]*\.[A-Z][A-Z0-9_]+)\b", str(q["sql_text"] or "").upper()):
                tables[t] += 1
            for c in re.findall(r"\b([A-Z][A-Z0-9_]*(?:_DT|_DATE|LOAD_DT|SNAPSHOT_DT|_TS))\b", str(q["sql_text"] or "").upper()):
                dates[c] += 1
    except Exception as exc:  # noqa: BLE001
        log.info("summary: query log unavailable: %s", exc)
    out["objects"]["tables"] = [t for t, _ in sorted(tables.items(), key=lambda kv: -kv[1])[:12] if t]
    out["objects"]["date_columns"] = [c for c, _ in sorted(dates.items(), key=lambda kv: -kv[1])[:6]]
    out["task_types"] = [t for t, _ in sorted(types.items(), key=lambda kv: -kv[1])[:8]]
    out["decisions"] = [{"k": d["k"], "v": d["v"]} for d in active_decisions(user_id, conversation_id, target) if not d.get("stale")][:15]
    try:
        from .request import ledger
        led = ledger.collect(user_id, conversation_id)
        arts: Dict[str, List[str]] = defaultdict(list)
        for it in led.get("items") or []:
            if len(arts[it["kind"]]) < 6:
                arts[it["kind"]].append(str(it.get("title") or it.get("name") or it.get("id"))[:80])
        out["artifacts"] = dict(arts)
    except Exception as exc:  # noqa: BLE001
        log.info("summary: ledger unavailable: %s", exc)
    try:
        from . import clarify
        pend = clarify.pending(user_id, conversation_id)
        if pend:
            out["open"] += [f"unanswered question: {q.get('question', '')[:120]}" for q in pend.get("questions") or []][:4]
    except Exception:  # noqa: BLE001
        pass
    cp = last_checkpoint(conversation_id)
    if cp:
        out["open"] += [f"ask {a['n']} [{a['kind']}] {a['status'].replace('_', ' ')}: {a['text'][:80]}" for a in cp.get("asks") or [] if a["status"] != "done"][:6]
    out["last"] = {"question": last_q, "answer": last_a}
    out["exchanges"] = [p for p in pairs if p["a"]][-6:]
    return out


def save_summary(conversation_id: int, summary: Dict[str, Any]) -> None:
    try:
        with db.app_conn() as conn:
            db.execute(conn, "UPDATE daa_conversations SET summary = :s, summary_upto_message_id = :m WHERE conversation_id = :c",
                       {"s": json.dumps(summary, default=str)[:60000], "m": summary.get("upto_message_id"), "c": conversation_id})
    except Exception as exc:  # noqa: BLE001
        log.info("summary not saved: %s", exc)


def get_summary(conversation_id: int) -> Optional[Dict[str, Any]]:
    try:
        with db.app_conn() as conn:
            row = db.fetch_one(conn, "SELECT summary FROM daa_conversations WHERE conversation_id = :c", {"c": conversation_id})
        if row and row.get("summary"):
            raw = row["summary"]
            return json.loads(raw.read() if hasattr(raw, "read") else str(raw))
    except Exception as exc:  # noqa: BLE001
        log.info("summary not loaded: %s", exc)
    return None


def render_summary(s: Dict[str, Any], title: str = "Conversation memory") -> str:
    if not s:
        return ""
    lines = [f"## {title} (memory engine: a structured summary of this conversation so far; {s.get('turns', 0)} question{'s' if s.get('turns', 0) != 1 else ''})"]
    if s["objects"].get("tables"):
        lines.append("Tables used: " + ", ".join(s["objects"]["tables"]))
    if s["objects"].get("date_columns"):
        lines.append("Date columns used: " + ", ".join(s["objects"]["date_columns"]))
    if s.get("task_types"):
        lines.append("Kinds of work: " + ", ".join(s["task_types"]))
    if s.get("decisions"):
        lines.append("Decisions: " + "; ".join(f"{d['k']} = {d['v']}" for d in s["decisions"]))
    for kind, items in (s.get("artifacts") or {}).items():
        lines.append(f"{kind.capitalize()}s produced: " + ", ".join(items))
    if s.get("open"):
        lines.append("Open items: " + " | ".join(s["open"]))
    if s.get("exchanges"):
        lines.append("Earlier questions and answers, oldest first (the findings so far; build on them, do not redo them. A query id cited there, such as Q684, is still valid evidence):")
        for i, p in enumerate(s["exchanges"], 1):
            lines.append(f"--- {i}. Asked: {p['q']}\nAnswered: {p['a']}")
    if (s.get("last") or {}).get("question"):
        lines.append(f"Last question: {s['last']['question']}")
    if (s.get("last") or {}).get("answer") and not s.get("exchanges"):
        lines.append(f"Last answer (start): {s['last']['answer']}")
    return "\n".join(lines)


def transcript_path(user_id: int, session_id: str) -> Optional[Path]:
    """Claude Code keeps the session transcript under CLAUDE_CONFIG_DIR/projects/<cwd key>/<session>.jsonl."""
    if not session_id:
        return None
    base = get_config().users_dir / f"u{user_id}" / "projects"
    try:
        hits = list(base.glob(f"*/{session_id}.jsonl"))
    except OSError:
        return None
    return hits[0] if hits else None


def context_tokens(path: Optional[Path]) -> int:
    """How many tokens the model read at the LAST step of a session (fresh input + written to cache + re-read from cache), from the end of its transcript.
    Every further step of a resumed session reads at least this much again, so it is what a follow-up costs per step. 0 when it cannot be told."""
    if path is None:
        return 0
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 400_000))
            tail = fh.read().decode("utf-8", "replace")
    except OSError:
        return 0
    for line in reversed(tail.splitlines()):
        if '"usage"' not in line:
            continue
        try:
            u = ((json.loads(line).get("message") or {}).get("usage")) or {}
        except (ValueError, AttributeError):
            continue                                                    # the first line of the tail may be cut in the middle
        n = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        if n:
            return n
    return 0


def rollover_tokens() -> int:
    import os
    raw = os.environ.get("SO_SESSION_ROLLOVER_TOKENS")
    try:
        return int(raw) if raw not in (None, "") else int(getattr(get_config().settings, "session_rollover_tokens", 80_000))
    except ValueError:
        return 80_000


def should_rollover(user_id: int, conversation_id: int, session_id: Optional[str], messages: int) -> Optional[str]:
    """Start a fresh session (seeded with the summary) instead of resuming? Returns the reason or None."""
    s = get_config().settings
    if not session_id:
        return None
    # v7.5: count the messages the live session has seen (since the last rollover), not the conversation total --
    # otherwise every turn past the threshold started yet another fresh session
    since = messages
    try:
        with db.app_conn() as conn:
            row = db.fetch_one(conn, "SELECT summary_upto_message_id AS upto FROM daa_conversations WHERE conversation_id = :c", {"c": conversation_id})
            if row and row.get("upto"):
                cnt = db.fetch_one(conn, "SELECT COUNT(*) AS n FROM daa_messages WHERE conversation_id = :c AND message_id > :m", {"c": conversation_id, "m": int(row["upto"])})
                since = int((cnt or {}).get("n") or 0)
    except Exception as exc:  # noqa: BLE001
        log.info("rollover baseline not read: %s", exc)
    if since and since >= int(getattr(s, "session_rollover_messages", 40)):
        return f"{since} messages since the session started"
    p = transcript_path(user_id, session_id)
    if p is not None:
        try:
            mb = p.stat().st_size / (1024 * 1024)
            if mb >= float(getattr(s, "session_rollover_mb", 6)):
                return f"transcript {mb:.1f} MB"
        except OSError:
            pass
        cap, ctx = rollover_tokens(), context_tokens(p)
        if cap and ctx >= cap:
            # Real run: the fifth question of a conversation used 645k tokens for two queries, because each of its steps re-read ~90k tokens of earlier work.
            return f"the conversation had grown to about {round(ctx / 1000)}k tokens per step"
    else:
        # the transcript is gone (cleanup, a moved home) while others exist in the same layout: resuming would fail
        base = get_config().users_dir / f"u{user_id}" / "projects"
        try:
            if base.is_dir() and any(base.glob("*/*.jsonl")):
                return "the session transcript is no longer on the server"
        except OSError:
            pass
    return None


def note_rollover(user_id: int, conversation_id: int, old_session_id: Optional[str], new_session_id: str) -> None:
    """After the new session answered once: count it and delete the old transcript (the summary carries what mattered)."""
    try:
        with db.app_conn() as conn:
            db.execute(conn, "UPDATE daa_conversations SET session_rollovers = NVL(session_rollovers, 0) + 1, claude_session_id = :s, "
                             "summary_upto_message_id = (SELECT MAX(message_id) FROM daa_messages WHERE conversation_id = :c) WHERE conversation_id = :c",
                       {"s": new_session_id, "c": conversation_id})
    except Exception as exc:  # noqa: BLE001
        log.info("rollover not recorded: %s", exc)
    p = transcript_path(user_id, old_session_id or "")
    if p is not None and old_session_id != new_session_id:
        try:
            p.unlink()
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# 5. User defaults (learned from repetition)
# --------------------------------------------------------------------------- #

DEFAULT_MIN_USES, DEFAULT_MIN_CONVERSATIONS = 3, 2
MODE_KEYS = ("thinking mode", "memory mode")                   # v7.4: conversation-scope decisions that hold the chat's run modes
MODE_KINDS = ("mode", "mode_seen")                              # v7.4: DAA_USER_MEMORY kinds that hold a person's chosen / learned mode defaults


def preferences_from_constraints(constraints: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Pure: the (kind, value) preferences one request expresses."""
    out: List[Tuple[str, str]] = []
    for f in constraints.get("formats") or []:
        out.append(("format", str(f).lower()))
    for st in constraints.get("style") or []:
        out.append(("style", str(st).lower()))
    for c in constraints.get("colors") or []:
        out.append(("colour", str(c).lower()))
    if constraints.get("no_questions"):
        out.append(("questions", "no_questions"))
    if constraints.get("sort"):
        out.append(("sort", str(constraints["sort"])))
    for w in constraints.get("time_window") or []:
        out.append(("window", str(w)))
    if constraints.get("no_files"):
        out.append(("files", "chat_only"))
    return out[:12]


def learn_preferences(user_id: int, conversation_id: int, constraints: Dict[str, Any]) -> int:
    prefs = preferences_from_constraints(constraints or {})
    if not prefs:
        return 0
    n = 0
    try:
        with db.app_conn() as conn:
            for kind, k in prefs:
                row = db.fetch_one(conn, "SELECT uses, conversations FROM daa_user_memory WHERE user_id = :u AND kind = :kind AND k = :k", {"u": user_id, "kind": kind, "k": k})
                if row:
                    convs = [c for c in str(row["conversations"] or "").split(",") if c]
                    if str(conversation_id) not in convs:
                        convs.append(str(conversation_id))
                    db.execute(conn, "UPDATE daa_user_memory SET uses = uses + 1, conversations = :c, last_used = SYSTIMESTAMP WHERE user_id = :u AND kind = :kind AND k = :k",
                               {"c": ",".join(convs[-30:]), "u": user_id, "kind": kind, "k": k})
                else:
                    db.execute(conn, "INSERT INTO daa_user_memory (user_id, kind, k, uses, conversations) VALUES (:u, :kind, :k, 1, :c)",
                               {"u": user_id, "kind": kind, "k": k, "c": str(conversation_id)})
                n += 1
    except Exception as exc:  # noqa: BLE001
        log.info("preferences not learned: %s", exc)
    return n


def user_defaults(user_id: int) -> List[Dict[str, Any]]:
    """Preferences strong enough to act as defaults: 3+ uses in 2+ conversations, not muted."""
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT kind, k, uses, conversations, last_used, muted FROM daa_user_memory WHERE user_id = :u ORDER BY uses DESC", {"u": user_id})
    except Exception as exc:  # noqa: BLE001
        log.info("user memory unavailable: %s", exc)
        return []
    out = []
    for r in rows:
        if r["kind"] in MODE_KINDS:                             # v7.4: mode defaults are shown by the run-options control, not as "your usual"
            continue
        convs = [c for c in str(r["conversations"] or "").split(",") if c]
        strong = int(r["uses"]) >= DEFAULT_MIN_USES and len(set(convs)) >= DEFAULT_MIN_CONVERSATIONS
        out.append({"kind": r["kind"], "k": r["k"], "uses": int(r["uses"]), "conversations": len(set(convs)), "default": strong and r["muted"] != "Y", "muted": r["muted"] == "Y",
                    "last_used": str(r["last_used"])[:16]})
    return out


def mute_preference(user_id: int, kind: str, k: str, muted: bool = True) -> int:
    try:
        with db.app_conn() as conn:
            return db.execute(conn, "UPDATE daa_user_memory SET muted = :m WHERE user_id = :u AND kind = :kind AND k = :k", {"m": "Y" if muted else "N", "u": user_id, "kind": kind, "k": k})
    except Exception as exc:  # noqa: BLE001
        log.info("preference not muted: %s", exc)
        return 0


def render_defaults(defaults: List[Dict[str, Any]], constraints: Dict[str, Any]) -> str:
    """Defaults that the current request did not already state (the request always wins)."""
    stated = {(k, v) for k, v in preferences_from_constraints(constraints or {})}
    use = [d for d in defaults if d["default"] and (d["kind"], d["k"]) not in stated]
    if not use:
        return ""
    words = {"format": "also produce", "style": "visual style", "colour": "colour", "questions": "question policy", "sort": "sort", "window": "time window", "files": "files"}
    return ("## Your usual (memory engine: learned from this person's earlier requests; apply unless the question says otherwise, and say \"(your usual)\" when you do)\n"
            + "\n".join(f"- {words.get(d['kind'], d['kind'])}: {d['k'].replace('_', ' ')} (seen {d['uses']} times in {d['conversations']} conversations)" for d in use[:8]))


# --------------------------------------------------------------------------- #
# 6. Cross-conversation recall
# --------------------------------------------------------------------------- #

# v7.5: only phrases that point at earlier WORK trigger recall. "last month" / "the revenue from September" are time
# windows, not references to another chat -- they used to pull three unrelated conversations into the prompt.
CROSS_CUES = re.compile(r"\b(last time|earlier (?:chat|conversation|analysis)|previous (?:chat|conversation|analysis)|"
                        r"like (?:we|you|i) did|the (?:\w+ )?(?:one|analysis|dashboard|report|chart|query|sql) (?:we|you) (?:built|made|did|wrote|ran)|same as (?:before|last time)|"
                        r"in (?:my|the|our) other (?:chat|conversation)|remember (?:when|the)|as (?:before|last time)|(?:what|like) (?:we|you) did (?:before|earlier|last time))\b", re.I)


def index_conversation(user_id: int, conversation_id: int, texts: Iterable[str]) -> int:
    """Count the content terms of a conversation's questions and artifact titles into the term index (upsert, bounded)."""
    from . import discovery
    weights: Dict[str, float] = defaultdict(float)
    for text in texts:
        for i, term in enumerate(discovery.tokens(text or "")):
            if 3 <= len(term) <= 60 and " " not in term and not term.isdigit():
                weights[term] += 1.0
    if not weights:
        return 0
    top = sorted(weights.items(), key=lambda kv: -kv[1])[:40]
    n = 0
    try:
        with db.app_conn() as conn:
            for term, w in top:
                upd = db.execute(conn, "UPDATE daa_memory_terms SET weight = weight + :w, last_at = SYSTIMESTAMP WHERE user_id = :u AND term = :t AND conversation_id = :c",
                                 {"w": w, "u": user_id, "t": term, "c": conversation_id})
                if not upd:
                    db.execute(conn, "INSERT INTO daa_memory_terms (user_id, term, conversation_id, weight) VALUES (:u, :t, :c, :w)", {"u": user_id, "t": term, "c": conversation_id, "w": w})
                n += 1
    except Exception as exc:  # noqa: BLE001
        log.info("term index not updated: %s", exc)
    return n


def recall_conversations(user_id: int, text: str, exclude: Optional[int] = None, limit: int = 3) -> List[Dict[str, Any]]:
    """The person's own conversations that best match the words (IDF-weighted term overlap), with their summaries."""
    from . import discovery
    terms = [t for t in discovery.tokens(text or "") if 3 <= len(t) <= 60 and " " not in t][:24]
    if not terms:
        return []
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT term, conversation_id, weight FROM daa_memory_terms WHERE user_id = :u AND term IN (" +
                                ", ".join(f":t{i}" for i in range(len(terms))) + ")", {"u": user_id, **{f"t{i}": t for i, t in enumerate(terms)}})
            total = db.fetch_one(conn, "SELECT COUNT(DISTINCT conversation_id) AS n FROM daa_memory_terms WHERE user_id = :u", {"u": user_id})
    except Exception as exc:  # noqa: BLE001
        log.info("recall unavailable: %s", exc)
        return []
    n_conv = max(1, int((total or {}).get("n") or 1))
    df: Dict[str, int] = defaultdict(int)
    for r in rows:
        df[r["term"]] += 1
    score: Dict[int, float] = defaultdict(float)
    matched: Dict[int, set] = defaultdict(set)
    for r in rows:
        cid = int(r["conversation_id"])
        if exclude and cid == exclude:
            continue
        idf = math.log(1 + n_conv / (df[r["term"]] + 0.5))
        score[cid] += idf * math.log(1 + float(r["weight"]))
        matched[cid].add(r["term"])
    ranked = sorted(score.items(), key=lambda kv: -kv[1])[:limit]
    if not ranked:
        return []
    out = []
    try:
        with db.app_conn() as conn:
            for cid, sc in ranked:
                row = db.fetch_one(conn, "SELECT title, env_code, db_code, updated_at, summary FROM daa_conversations WHERE conversation_id = :c AND user_id = :u", {"c": cid, "u": user_id})
                if not row:
                    continue
                summ = None
                if row.get("summary"):
                    raw = row["summary"]
                    try:
                        summ = json.loads(raw.read() if hasattr(raw, "read") else str(raw))
                    except ValueError:
                        summ = None
                out.append({"conversation_id": cid, "title": row.get("title"), "target": f"{row.get('env_code')}/{row.get('db_code')}", "updated_at": str(row.get("updated_at"))[:16],
                            "score": round(sc, 2), "matched": sorted(matched[cid])[:8], "summary": summ})
    except Exception as exc:  # noqa: BLE001
        log.info("recall details unavailable: %s", exc)
    return out


def render_recall(hits: List[Dict[str, Any]]) -> str:
    if not hits:
        return ""
    lines = ["## Earlier conversations that may match (memory engine; the question seems to refer to earlier work -- reuse a conversation's decisions, tables or SQL only when it is clearly the one meant, and say which one you took them from; otherwise ignore this block)"]
    for h in hits:
        lines.append(f"- conversation {h['conversation_id']} \"{h.get('title') or ''}\" ({h['target']}, {h['updated_at']}; matched: {', '.join(h['matched'])})")
        s = h.get("summary") or {}
        if s:
            bits = []
            if (s.get("objects") or {}).get("tables"):
                bits.append("tables: " + ", ".join(s["objects"]["tables"][:6]))
            if s.get("decisions"):
                bits.append("decisions: " + "; ".join(f"{d['k']} = {d['v']}" for d in s["decisions"][:5]))
            if s.get("artifacts"):
                bits.append("produced: " + ", ".join(f"{k} x{len(v)}" for k, v in s["artifacts"].items()))
            if (s.get("last") or {}).get("answer"):
                bits.append("last answer: " + s["last"]["answer"][:200])
            lines.append("  " + " | ".join(bits))
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# The block the brief carries
# --------------------------------------------------------------------------- #

def memory_block(user_id: int, conversation_id: int, target: TargetConfig, question: str, constraints: Dict[str, Any],
                 messages: int = 0) -> Dict[str, Any]:
    """Everything the current question should know from memory. Cheap: a handful of indexed reads."""
    block: Dict[str, Any] = {"checkpoint": None, "continuation": None, "decisions": [], "summary": None, "defaults": [], "recall": [], "rollover": None}
    try:
        cp = last_checkpoint(conversation_id)
        cont = continuation(question, cp)
        if cont:
            block["checkpoint"], block["continuation"] = cp, cont
    except Exception as exc:  # noqa: BLE001
        log.info("checkpoint check failed: %s", exc)
    block["decisions"] = active_decisions(user_id, conversation_id, target)
    block["defaults"] = user_defaults(user_id)
    if CROSS_CUES.search(question or ""):
        block["recall"] = recall_conversations(user_id, question, exclude=conversation_id)
    return block


def render_memory(block: Dict[str, Any], constraints: Dict[str, Any], summary: Optional[Dict[str, Any]] = None) -> str:
    parts = []
    if summary:
        parts.append(render_summary(summary))
    if block.get("continuation") and block.get("checkpoint"):
        parts.append(render_resume(block["checkpoint"], block["continuation"]))
    d = render_decisions(block.get("decisions") or [])
    if d:
        parts.append(d)
    u = render_defaults(block.get("defaults") or [], constraints)
    if u:
        parts.append(u)
    r = render_recall(block.get("recall") or [])
    if r:
        parts.append(r)
    return "\n\n".join(parts)


def brief_view(block: Dict[str, Any]) -> Dict[str, Any]:
    """Compact form for the UI's brief event and the Memory panel."""
    return {"resuming": bool(block.get("continuation")), "mode": (block.get("continuation") or {}).get("mode"),
            "left": len((block.get("continuation") or {}).get("left") or []),
            "decisions": len([d for d in block.get("decisions") or [] if not d.get("stale")]),
            "defaults": len([d for d in block.get("defaults") or [] if d.get("default")]),
            "recall": [{"conversation_id": h["conversation_id"], "title": h.get("title")} for h in block.get("recall") or []]}
