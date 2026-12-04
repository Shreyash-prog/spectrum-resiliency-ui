"""The Insight Agent's own space: settings an admin controls, saved queries, the reports library, depth, and the follow-up actions offered after an answer."""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from ..platform import store

DEPTHS = ("summary", "detailed")


# ---------------------------------------------------------------- settings (admin)
def _settings_file():
    d = store.data_dir() / "copilot"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d / "agent_settings.json"


def settings() -> Dict[str, Any]:
    base = {"model_picker": False, "default_depth": "summary"}
    try:
        base.update(json.loads(_settings_file().read_text()))
    except (OSError, ValueError):
        pass
    return base


def set_settings(model_picker: Optional[bool] = None, default_depth: Optional[str] = None) -> Dict[str, Any]:
    cur = settings()
    if model_picker is not None:
        cur["model_picker"] = bool(model_picker)
    if default_depth is not None:
        if default_depth not in DEPTHS:
            raise ValueError("depth must be summary or detailed")
        cur["default_depth"] = default_depth
    _settings_file().write_text(json.dumps(cur, indent=1))
    return cur


def depth_note(depth: Optional[str]) -> str:
    """The answer-length note for the model. The text lives in depth.py, the one source every engine reads (Summary is unchanged; Detailed is the long form)."""
    from . import depth as _depth
    return _depth.note(depth)


# ---------------------------------------------------------------- saved queries
def save_query(owner: str, title: str, sql: str, env: str, connection: Optional[str]) -> int:
    from ..resiliency import guarded_sql
    guarded_sql.authorize(sql, env, connection)                      # only SQL the guard would run can be saved
    from ..security import redact as _redact
    if _redact.contains_secret(sql, strict=False) or _redact.contains_secret(title, strict=True):
        raise guarded_sql.QueryDenied("it contains something that looks like a credential; saved queries never hold passwords, tokens or keys")
    return store.exec_("INSERT INTO so_saved_queries (owner, title, sql_text, env, connection, created_at) VALUES (?,?,?,?,?,?)",
                       (owner, title.strip()[:120] or "Saved query", sql.strip(), env, connection, time.time()))


def list_queries(owner: str, env: str) -> List[Dict[str, Any]]:
    return store.rows("SELECT query_id, title, sql_text, connection, created_at FROM so_saved_queries WHERE owner = ? AND env = ? ORDER BY query_id DESC LIMIT 200", (owner, env))


def rename_query(owner: str, qid: int, title: str) -> bool:
    t = (title or "").strip()[:120]
    if not t:
        return False
    store.exec_("UPDATE so_saved_queries SET title = ? WHERE query_id = ? AND owner = ?", (t, qid, owner))
    return True


def delete_query(owner: str, qid: int) -> None:
    store.exec_("DELETE FROM so_saved_queries WHERE query_id = ? AND owner = ?", (qid, owner))


# ---------------------------------------------------------------- reports library
def library(owner: str, limit: int = 100) -> List[Dict[str, Any]]:
    """Every report file the person's answers produced, newest first, with its chat; versions of the same title are grouped."""
    out: List[Dict[str, Any]] = []
    for m in store.rows("SELECT m.message_id, m.conversation_id, m.payload, m.created_at, c.title AS chat FROM so_messages m JOIN so_conversations c ON c.conversation_id = m.conversation_id "
                        "WHERE m.owner = ? AND m.role = 'assistant' ORDER BY m.message_id DESC LIMIT 400", (owner,)):
        try:
            payload = json.loads(m["payload"] or "{}")
        except ValueError:
            continue
        for ev in payload.get("extra") or []:
            f = ev.get("file") if ev.get("type") == "file" else None
            if f:
                out.append({"report_id": f.get("report_id"), "title": f.get("title") or f.get("file_name") or "Report", "format": f.get("format") or f.get("kind"), "url": f.get("url"),
                            "conversation_id": m["conversation_id"], "chat": m["chat"], "created_at": m["created_at"]})
    seen: Dict[str, int] = {}
    for r in reversed(out):                                          # oldest first: number the versions
        seen[r["title"]] = seen.get(r["title"], 0) + 1
        r["version"] = seen[r["title"]]
    return out[:limit]


# ---------------------------------------------------------------- follow-up actions with honest estimates
_FOLLOW = {
    "lineage": [("Show the SQL cells behind this", 0, 5), ("Compare with the database columns", 2, 30), ("Trace one level further upstream", 0, 5)],
    "lookup": [("Break this down by day", 1, 20), ("Compare with the previous period", 2, 30), ("Why did it move?", 4, 90)],
    "why": [("Check the same period last month", 2, 30), ("Find the first day it went wrong", 3, 60), ("Draft the incident note", 0, 10)],
    "changed": [("Show what changed row by row", 2, 30), ("Why did it change?", 4, 90)],
    "compare": [("Show the rows that differ", 2, 40), ("Reconcile the totals", 2, 30)],
    "followup": [("Go deeper on this", 3, 60)],
    "report": [("Rebuild with the latest data", 4, 120)],
    "standalone_report": [("Rebuild with the latest data", 4, 120)],
}


def followups(intent: str, queries_ran: int) -> List[Dict[str, Any]]:
    """Buttons offered after an answer. Each states what it will cost: new queries and about how long (an estimate, labelled as one)."""
    out = []
    for label, q, secs in _FOLLOW.get(intent, _FOLLOW["lookup"]):
        out.append({"label": label, "question": label, "est_queries": q, "est_seconds": secs,
                    "note": ("no new queries" if q == 0 else f"about {q} quer{'y' if q == 1 else 'ies'}") + f", about {secs} s"})
    if intent not in ("report", "standalone_report"):
        out.append({"label": "Export as PDF or Excel", "question": "Export this answer as a PDF report", "est_queries": 0, "est_seconds": 40, "note": "no new queries, about 40 s"})
    return out[:4]
