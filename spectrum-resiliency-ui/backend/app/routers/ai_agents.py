"""Verity Loop Claude endpoints (qa-agents-v1): prompt, parse, guard, demo reply. The browser orchestrates (Claude is
reached through the user's bridge); the server builds each agent's prompt,
parses its answer, guards SQL, and (demo mode) plays Claude."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..auth import current_user
from ..demo import is_demo
from ..services import coverage, qa_agents

router = APIRouter(prefix="/verity", tags=["verity"])


class PromptReq(BaseModel):
    role: str
    metadata: Dict[str, Any]
    plan: Optional[List[Dict[str, Any]]] = None
    tests: Optional[List[Dict[str, Any]]] = None
    results: Optional[List[Dict[str, Any]]] = None
    focus: str = ""
    max_tests: int = 12
    window: Optional[Dict[str, Any]] = None
    areas: Optional[List[Dict[str, Any]]] = None
    uncovered: Optional[List[Dict[str, Any]]] = None
    missing: Optional[List[str]] = None
    ceiling: int = 40
    next_id: int = 1


class CoverageReq(BaseModel):
    metadata: Dict[str, Any]
    window: Optional[Dict[str, Any]] = None
    plan: Optional[List[Dict[str, Any]]] = None
    areas: Optional[List[Dict[str, Any]]] = None


class ParseReq(BaseModel):
    role: str
    text: str


class GuardReq(BaseModel):
    tests: List[Dict[str, Any]]


class DemoReq(BaseModel):
    prompt: str
    role: str = "chat"


@router.post("/prompt")
def prompt(p: PromptReq, user=Depends(current_user)) -> Dict[str, Any]:
    try:
        text = qa_agents.build_prompt(p.role, p.metadata, plan=p.plan, tests=p.tests, results=p.results,
                                      focus=p.focus[:500], max_tests=max(3, p.max_tests), window=p.window,
                                      areas=p.areas, uncovered=p.uncovered, missing=[m[:300] for m in (p.missing or [])[:20]],
                                      ceiling=max(0, p.ceiling), next_id=max(1, min(p.next_id, 99)))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"prompt": text, "end_marker": qa_agents.END[p.role], "version": qa_agents.VERSION}


@router.post("/coverage")
def coverage_(p: CoverageReq, user=Depends(current_user)) -> Dict[str, Any]:
    """The areas a thorough test set must cover (from the profile), and - given a plan - which ones it covers."""
    areas = p.areas or coverage.areas(p.metadata, p.window)
    out = coverage.check(p.plan or [], areas) if p.plan is not None else areas
    return {"areas": out, "ceiling": coverage.ceiling(areas),
            "uncovered": [a for a in out if p.plan is not None and a.get("required") and not a.get("covered_by")]}


@router.post("/parse")
def parse(p: ParseReq, user=Depends(current_user)) -> Dict[str, Any]:
    if p.role not in qa_agents.ROLES:
        raise HTTPException(400, "unknown role")
    if len(p.text) > 2_000_000:
        raise HTTPException(413, "answer too large")
    try:
        return qa_agents.parse(p.role, p.text)
    except ValueError as exc:
        raise HTTPException(422, f"Could not read the {p.role} answer: {exc}") from exc


@router.post("/guard")
def guard(p: GuardReq, user=Depends(current_user)) -> Dict[str, Any]:
    return {"checks": qa_agents.guard(p.tests[:100])}


@router.post("/demo-reply")
def demo_reply(p: DemoReq, user=Depends(current_user)) -> Dict[str, Any]:
    if not is_demo():
        raise HTTPException(404, "The sample responder exists only in demo mode.")
    return {"text": qa_agents.demo_reply(p.role, p.prompt)}
