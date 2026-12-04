"""DQ Sample REST endpoint."""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..auth import current_user
from ..demo import is_demo
from ..demo import analytics as demo
from ..services import dq_sample, dq_sample_jobs                # v47-async-jobs
from ..utils.logger import get_logger


router = APIRouter(prefix="/dq-sample", tags=["dq-sample"])
log = get_logger("dq-sample-api")


class DQSampleRequest(BaseModel):
    payload:      Dict[str, Any]
    window_start: Optional[str] = None
    window_end:   Optional[str] = None
    sample_size:  Optional[int] = Field(default=1000, ge=100, le=50_000)
    connection:   Optional[str] = None
    date_column:  Optional[str] = None                  # v43-date-column / v34


@router.post("")
def run_dq_sample(req: DQSampleRequest, user=Depends(current_user)):
    if is_demo():
        return demo.dq_sample_result(req.payload, req.window_start, req.window_end,
                                     req.sample_size or 1000)
    try:
        return dq_sample.run_dq_on_sample(
            req.payload,
            window_start=req.window_start,
            window_end=req.window_end,
            sample_size=req.sample_size or 1000,
            connection=req.connection,
            date_column=req.date_column,    # v34
        )
    except ValueError as exc:
        # User-facing problem (no dq_sql, missing source, bad date)
        raise HTTPException(400, detail=str(exc))
    except Exception as exc:                                  # noqa: BLE001
        log.exception("DQ sample run failed")
        raise HTTPException(500, detail=f"Oracle error: {exc}")


# ============================================================================ v47-async-jobs
# Long-running sample runs (huge tables, PARTITION BY rules) need to detach
# from the HTTP connection so nginx can't 502 us. /start returns a job_id
# immediately; the frontend polls /status/{job_id} every couple of seconds.
# The synchronous POST "" endpoint above stays unchanged for back-compat.

@router.post("/start")
def start_dq_sample_async(req: DQSampleRequest, user=Depends(current_user)):
    """Kick off a background sample run; returns {job_id} immediately."""
    if is_demo():
        return demo.dq_sample_start(req.payload, req.window_start, req.window_end,
                                    req.sample_size or 1000)
    try:
        job_id = dq_sample_jobs.start_job(
            req.payload,
            owner=(user.get("email") or ""),
            window_start=req.window_start,
            window_end=req.window_end,
            sample_size=req.sample_size or 1000,
            connection=req.connection,
            date_column=req.date_column,
        )
        return {"job_id": job_id, "status": "queued"}
    except Exception as exc:                                  # noqa: BLE001
        log.exception("DQ sample async start failed")
        raise HTTPException(500, detail=f"Failed to start job: {exc}")


@router.get("/status/{job_id}")
def get_dq_sample_status(job_id: str, user=Depends(current_user)):
    """Poll job state. status is one of: queued, running, done, failed."""
    state = demo.dq_sample_status(job_id) if is_demo() else dq_sample_jobs.get_status(job_id, owner=(user.get("email") or ""))
    if state is None:
        raise HTTPException(404, detail=f"Job {job_id} not found (may have expired)")
    return state
