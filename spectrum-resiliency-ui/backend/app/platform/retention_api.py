"""Admin view of document retention: the policy, what is held and freed per location, and a sweep on demand."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool

from ..resiliency.router import require_cap
from . import retention, store

router = APIRouter(prefix="/admin/retention", tags=["admin"])


@router.get("")
def get_retention(user=Depends(require_cap("users.admin"))):
    return retention.status()


@router.post("/sweep")
async def sweep_now(user=Depends(require_cap("users.admin"))):
    """Purge now. Space is returned to the database file by the background pass (VACUUM), not on this request."""
    res = await run_in_threadpool(retention.sweep, None, with_vacuum=False, actor=user.get("email") or "admin")
    store.audit("system", "RETENTION_SWEEP_REQUESTED", actor=user.get("email"), detail={"freed_bytes": res["total"]["freed_bytes"]})
    return res
