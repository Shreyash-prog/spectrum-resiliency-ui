"""Clarifying questions, the way the chat shows them: 1 to 4 multiple-choice questions, each with 2 to 6 options and an Other free-text answer.

Both agents use the same shape (the Data Analysis Agent's ask_user already produces it; Spectrum's own agent calls the tool of the same name). A question with
no options cannot be answered by a click, so it is never sent to the page: the caller is told to put it in the answer text instead.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List

MAX_QUESTIONS = 4
MAX_OPTIONS = 6
KEYS = "ABCDEF"


def normalize(raw: Any) -> Dict[str, Any]:
    """-> {"questions": [...], "open": [texts without options], "errors": [...]}. Accepts a JSON string, a list, or {"questions": [...]}."""
    errors: List[str] = []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            return {"questions": [], "open": [], "errors": [f"questions is not valid JSON: {exc}"]}
    if isinstance(raw, dict) and "questions" in raw:
        raw = raw["questions"]
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return {"questions": [], "open": [], "errors": ["questions must be a JSON list"]}
    out: List[Dict[str, Any]] = []
    open_qs: List[str] = []
    for i, item in enumerate(raw[:MAX_QUESTIONS + 4], start=1):
        if isinstance(item, str):
            item = {"question": item}
        if not isinstance(item, dict):
            errors.append(f"question {i} is not an object")
            continue
        text = " ".join(str(item.get("question") or item.get("text") or "").split())
        if len(text) < 8:
            errors.append(f"question {i} has no text")
            continue
        opts: List[Dict[str, Any]] = []
        for o in (item.get("options") or item.get("choices") or [])[:MAX_OPTIONS]:
            t = " ".join(str(o.get("text") or o.get("label") or "" if isinstance(o, dict) else o).split())
            if t:
                opts.append({"key": KEYS[len(opts)], "text": t[:300], "recommended": bool(isinstance(o, dict) and o.get("recommended"))})
        if not opts:
            open_qs.append(text[:600])
            continue
        out.append({"id": str(item.get("id") or f"q{len(out) + 1}")[:24], "question": text[:600], "why": str(item.get("why") or "")[:400], "options": opts,
                    "multi": bool(item.get("multi")), "allow_other": bool(item.get("allow_other", True)), "recommendation": str(item.get("recommendation") or "")[:400]})
    if len(out) > MAX_QUESTIONS:
        errors.append(f"only the first {MAX_QUESTIONS} questions were kept")
        out = out[:MAX_QUESTIONS]
    return {"questions": out, "open": open_qs, "errors": errors}


def set_id(questions: List[Dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps([q["question"] for q in questions]).encode()).hexdigest()[:12]
