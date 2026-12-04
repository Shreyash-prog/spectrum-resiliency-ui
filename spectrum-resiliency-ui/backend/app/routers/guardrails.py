"""What the guardrails are doing for the signed-in person, and the one explicit action that relaxes one of them.

  GET  /guardrails/status    {pii_masking, unmasked_for_s, counters}   (counters are this server's, since it started)
  POST /guardrails/unmask    {env, on}   show real personal-data values in answers for 15 minutes in that environment (audited), or turn masking back on
"""
from __future__ import annotations

import time
from typing import Any, Dict

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ..auth import current_user
from ..copilot import redact, trace

router = APIRouter(prefix="/guardrails", tags=["guardrails"])


@router.get("/status")
def status(env: str = "DEV", user=Depends(current_user)) -> Dict[str, Any]:
    actor = user.get("email") or ""
    until = redact._UNMASK.get((actor, env.upper()), 0)               # noqa: SLF001
    return {"env": env.upper(), "pii_masking": redact.pii_policy(env), "masking_active": redact.masking_active(actor, env),
            "unmasked_for_s": max(0, int(until - time.time())), "counters": trace.counters(), "repair_acceptance": trace.repair_acceptance()}


class UnmaskReq(BaseModel):
    env: str
    on: bool = True


@router.post("/unmask")
def unmask(p: UnmaskReq, user=Depends(current_user)) -> Dict[str, Any]:
    return redact.set_unmask(user.get("email") or "", p.env, p.on)
