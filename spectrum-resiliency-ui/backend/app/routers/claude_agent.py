"""The AI engine (Claude or Kiro, the person's own choice: app/ai/engine.py) as the agent behind the reliability tests, the Verity loop and the S2TM review (it replaces Claude, which has been decommissioned).

Everything runs on the server with the signed-in person's own Claude token (the same seat as the Insight Agent): no browser extension, no
shared key. The features that used to paste a prompt into Claude and read the answer back now send the same prompt here.

  GET  /ai/claude/status   can this person use Claude here, and if not, why
  POST /ai/claude/ask      {prompt, role?, file?: {name, mime, base64}, system?, timeout_sec?} -> {text, ms, cost_usd, model}

Claude only ever sees what the page sends (table metadata, profiles, results, requirement text); it has no tools and no database access. Any SQL it
writes still goes through Spectrum's SQL guard, validator and read-only runner before it runs.
"""
from __future__ import annotations

import base64
import os
import re
import threading
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..auth import current_user
from ..ai import engine as ai_engine
from ..copilot import budget, claude_direct, kiro_cli  # noqa: F401  (claude_direct stays importable from here: tests and callers patch it)
from ..demo import is_demo
from ..platform import secrets, store  # noqa: F401

router = APIRouter(prefix="/ai/claude", tags=["ai-claude"])
_PER_PERSON = threading.BoundedSemaphore(1)         # replaced per person below
_SLOTS: Dict[str, threading.BoundedSemaphore] = {}
_LOCK = threading.Lock()
_GLOBAL = threading.BoundedSemaphore(max(2, int(os.environ.get("SO_CLAUDE_MAX_RUNS") or 12)))
MAX_PROMPT = 900_000                                # characters; a large requirement document plus a table profile fits


def _slot(email: str) -> threading.BoundedSemaphore:
    with _LOCK:
        return _SLOTS.setdefault(email.lower(), threading.BoundedSemaphore(int(os.environ.get("SO_CLAUDE_AI_PER_PERSON") or 3)))


class FileIn(BaseModel):
    name: str = Field("", max_length=200)
    mime: str = ""
    base64: str = ""


class AskReq(BaseModel):
    prompt: str
    role: str = "chat"
    system: str = ""
    timeout_sec: int = 600
    file: Optional[FileIn] = None


@router.get("/status")
def status(user=Depends(current_user)) -> Dict[str, Any]:
    """Can the person's chosen engine (Claude or Kiro) answer here, and if not why. The path keeps its name; the answer names the engine."""
    st = ai_engine.status(user["email"])
    demo = is_demo()
    return {"ok": st["ok"] or demo, "demo": demo, "reason": None if st["ok"] or demo else st["reason"], "connected": False if demo else st["connected"],
            "engine": st["engine"], "engine_label": st["label"], "locked": st["locked"], "connect": st["connect"], "engines": st["engines"]}


engine_router = APIRouter(prefix="/ai/engine", tags=["ai-engine"])


class EngineBody(BaseModel):
    engine: str = Field(min_length=1, max_length=20)


def _engine_view(email: str) -> Dict[str, Any]:
    """The same shape as GET /copilot/engine (the Insight Agent's card), for every page with an AI feature; no capability beyond being signed in."""
    st = ai_engine.status(email)
    return {"engine": st["engine"], "default": st["default"], "locked": st["locked"], "choice": st["choice"], "demo": st["demo"], "ok": st["ok"] or st["demo"],
            "reason": st["reason"], "connect": st["connect"],
            "claude": {"connected": st["engines"]["claude"]["connected"], "installed": st["engines"]["claude"]["installed"]},
            "kiro": {"connected": st["engines"]["kiro"]["connected"], "installed": st["engines"]["kiro"]["installed"]}}


@engine_router.get("")
def engine_view(user=Depends(current_user)) -> Dict[str, Any]:
    return _engine_view(user["email"])


@engine_router.put("")
def engine_set(body: EngineBody, user=Depends(current_user)) -> Dict[str, Any]:
    """Choose Claude or Kiro for yourself (one choice for the Insight Agent and every other AI feature). Neither stored connection is touched."""
    try:
        e = kiro_cli.set_engine(user["email"], body.engine)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    store.audit("copilot", "ENGINE_CHOSEN", actor=user["email"], detail={"engine": e, "from": "ai-feature"})
    return _engine_view(user["email"])


MAX_FILE_BYTES = 25 * 1024 * 1024                   # same ceiling as the requirement-document upload
MAX_SYSTEM = 8000                                   # the system text goes on the command line; keep it small
_EXT = {"docx", "xlsx", "xlsm", "xls", "pdf", "csv", "txt", "md", "json", "sql", "pptx", "xml", "yaml", "yml"}


def _file_text(f: FileIn) -> str:
    """The text of an uploaded requirement document (docx, xlsx, pdf, csv, text...), through the same extractors the Analyst uses.
    Size is checked before decoding, the extension is a plain whitelisted word, and anything the extractor chokes on (a zip bomb, a corrupt
    file) comes back as a 4xx the page can show, never a 500."""
    b64 = (f.base64 or "").strip()
    if len(b64) > (MAX_FILE_BYTES * 4) // 3 + 8:
        raise HTTPException(413, "The attached file is too large (25 MB at most).")
    try:
        raw = base64.b64decode(b64, validate=True)
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "The attached file could not be read.")
    if not raw:
        return ""
    if len(raw) > MAX_FILE_BYTES:
        raise HTTPException(413, "The attached file is too large (25 MB at most).")
    ext = re.sub(r"[^a-z0-9]", "", (f.name.rsplit(".", 1)[-1] if "." in (f.name or "") else "txt").lower())[:8] or "txt"
    if ext not in _EXT:
        raise HTTPException(415, f"Files of type .{ext} are not supported here. Use Word, Excel, PDF, CSV or text.")
    import tempfile
    from pathlib import Path
    from daa import documents
    try:
        with tempfile.TemporaryDirectory(prefix="so-doc-") as d:             # a private folder, removed at once
            path = Path(d) / f"upload.{ext}"
            path.write_bytes(raw)
            text, status = documents.extract_text(path, ext, 400_000)
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        raise HTTPException(422, "The attached file could not be read as a document (it may be corrupt or too complex).")
    if status != "READY":
        return f"[The file {f.name or ''} could not be read as text ({status.lower()}); describe it in the request instead.]"
    return text or ""


@router.post("/ask")
def ask(p: AskReq, user=Depends(current_user)) -> Dict[str, Any]:
    """Answer one prompt with the person's chosen engine (Claude or Kiro), as the signed-in person. Failures come back as 4xx/5xx with a plain
    message the page can show and retry. The engine, the guardrails and the usage row are app/ai/engine.py."""
    email = user["email"]
    eng = ai_engine.current(email)
    label = ai_engine.LABEL[eng]
    if is_demo():
        raise HTTPException(409, f"DEMO mode answers with the sample responder, not {label}.")
    st = ai_engine.status(email)
    if not st["ok"]:
        raise HTTPException(409, st["reason"])
    prompt = (p.prompt or "").strip()
    if not prompt:
        raise HTTPException(400, "The prompt is empty.")
    if len(p.system or "") > MAX_SYSTEM:
        raise HTTPException(413, f"The system text is too long ({MAX_SYSTEM} characters at most).")
    if len(prompt) > MAX_PROMPT:
        raise HTTPException(413, "The request is too large for one answer. Narrow the table, window or document.")
    # a slot first, so a flood of uploads cannot make the server decode and extract files it will not run
    slot = _slot(email)
    if not slot.acquire(timeout=60):
        raise HTTPException(429, f"You already have {label} requests running. Wait for one to finish.")
    try:
        if p.file and p.file.base64:
            doc = _file_text(p.file)
            prompt = f"{prompt}\n\n=== ATTACHED DOCUMENT: {p.file.name} ===\n{doc}\n=== END OF DOCUMENT ==="
            if len(prompt) > MAX_PROMPT:
                raise HTTPException(413, "The request is too large for one answer. Narrow the table, window or document.")
        if not _GLOBAL.acquire(timeout=60):
            raise HTTPException(429, f"{label} is busy on this server. Try again in a minute.")
        try:
            r = ai_engine.complete(email, prompt, system=p.system, timeout=max(30, min(int(p.timeout_sec or 600), 1800)), purpose=p.role or "chat",
                                   env=user.get("env") or "", reason=f"Reliability: {p.role}"[:200])
        except ai_engine.EngineError as exc:
            raise HTTPException(exc.status if exc.status != 499 else 502, str(exc)) from None
        finally:
            _GLOBAL.release()
    finally:
        slot.release()
    return ai_engine.public({"text": r["text"], "ms": r["ms"], "model": r["model"], "engine": r["engine"], "cost_usd": r["cost_usd"]}, user)
