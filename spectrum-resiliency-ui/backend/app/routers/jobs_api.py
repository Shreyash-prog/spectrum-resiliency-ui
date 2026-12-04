"""The person's own background jobs, for the running-job marker: list, cancel from anywhere, dismiss a finished one.

Jobs (S2TM reach checks, date discovery, approved test runs, Verity profile) keep running on the server when the browser leaves the page;
this is how any page learns what is still running or finished while the person was away. Only the caller's own jobs are visible.
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException

from ..auth import current_user
from ..services import jobs

router = APIRouter(prefix="/jobs", tags=["jobs"])


def _owner(user) -> str:
    return (user.get("email") or "").strip().lower()


@router.get("")
def list_jobs(user=Depends(current_user)) -> Dict[str, Any]:
    items = [j.snapshot() for j in jobs.list_for(_owner(user))]
    return {"jobs": items, "running": sum(1 for x in items if x["state"] == "running")}


@router.post("/clear")
def clear_jobs(user=Depends(current_user)) -> Dict[str, Any]:
    """Sign-out: cancel what is still running for this person and forget their finished jobs."""
    return jobs.forget_all(_owner(user))


@router.post("/{job_id}/cancel")
def cancel_job(job_id: str, user=Depends(current_user)) -> Dict[str, Any]:
    j = jobs.get(job_id, _owner(user))
    if not j:
        raise HTTPException(404, "No such job (it may have been dismissed).")
    j.cancel()
    return j.snapshot()


@router.delete("/{job_id}")
def dismiss_job(job_id: str, user=Depends(current_user)) -> Dict[str, Any]:
    if not jobs.dismiss(job_id, _owner(user)):
        raise HTTPException(409, "Only a finished job can be dismissed. Cancel a running one first.")
    return {"ok": True}
