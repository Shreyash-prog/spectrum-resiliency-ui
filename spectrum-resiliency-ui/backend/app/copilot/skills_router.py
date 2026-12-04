"""Your own skills: add a small markdown file (upload or paste), list, read, edit, share with the team, delete. See docs/skills-md.md."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..platform import store
from ..resiliency.router import require_cap
from . import user_skills

router = APIRouter(prefix="/copilot/skills/mine", tags=["copilot-skills"])


class SkillIn(BaseModel):
    markdown: str = Field(..., max_length=60000)
    scope: str = "private"


class SkillPatch(BaseModel):
    markdown: Optional[str] = Field(None, max_length=60000)
    scope: Optional[str] = None


def _guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except user_skills.SkillProblem as exc:
        raise HTTPException(422, detail=str(exc))


@router.get("")
def list_mine(user=Depends(require_cap("analysis.run"))) -> Dict[str, Any]:
    """Your skills and your team's, in this environment. `format` documents the file layout."""
    return {"items": user_skills.list_skills(user), "max_kb": 20, "format": "/docs/skills-md.md"}


@router.post("")
def add_skill(body: SkillIn, user=Depends(require_cap("analysis.run"))) -> Dict[str, Any]:
    out = _guard(user_skills.add, user, body.markdown, body.scope)
    store.audit("copilot", "SKILL_ADDED", actor=user["email"], env=user["env"], object_type="skill", object_id=str(out["skill_id"]), detail={"slug": out["slug"], "scope": out["scope"], "bytes": len(body.markdown)})
    return out


@router.get("/{skill_id}")
def read_skill(skill_id: int, user=Depends(require_cap("analysis.run"))) -> Dict[str, Any]:
    out = user_skills.get(user, skill_id)
    if not out:
        raise HTTPException(404, detail="No such skill")
    return out


@router.put("/{skill_id}")
def edit_skill(skill_id: int, body: SkillPatch, user=Depends(require_cap("analysis.run"))) -> Dict[str, Any]:
    out = _guard(user_skills.update, user, skill_id, body.markdown, body.scope)
    if not out:
        raise HTTPException(404, detail="No such skill of yours")
    store.audit("copilot", "SKILL_EDITED", actor=user["email"], env=user["env"], object_type="skill", object_id=str(skill_id), detail={"scope": out["scope"]})
    return out


@router.delete("/{skill_id}")
def delete_skill(skill_id: int, user=Depends(require_cap("analysis.run"))) -> Dict[str, Any]:
    if not user_skills.delete(user, skill_id):
        raise HTTPException(404, detail="No such skill of yours")
    store.audit("copilot", "SKILL_DELETED", actor=user["email"], env=user["env"], object_type="skill", object_id=str(skill_id))
    return {"ok": True}
