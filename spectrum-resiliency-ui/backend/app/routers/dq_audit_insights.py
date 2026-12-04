"""
Audit Insights — REST endpoints (Step 3u).
audit-insights-step3u
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from ..auth import current_user
from ..services.env_roles import require_env_role  # env-roles-phase1
from ..services import dq_audit_insights as svc
from ..demo import is_demo
from ..demo import analytics as demo
from ..utils.logger import get_logger


router = APIRouter(prefix="/audit-insights", tags=["audit-insights"])
log = get_logger("audit-insights-api")



# env-roles-phase1: audit-insights is read-only; allow ADMIN/EDITOR/VIEWER
_require_audit_role = require_env_role("ADMIN", "EDITOR", "VIEWER")

def _safe(fn, *args, **kwargs):
    if is_demo():
        return getattr(demo, "audit_" + fn.__name__.replace("get_", ""))(*args, **kwargs)
    try:
        return fn(*args, **kwargs)
    except Exception as exc:                                  # noqa: BLE001
        log.exception("audit-insights call failed: %s", fn.__name__)
        raise HTTPException(500, detail=str(exc))


# Reusable hours query param: 0/None means "lifetime"
def _hours_param(hours: Optional[int] = Query(None, ge=0, le=87600)) -> Optional[int]:
    # treat 0 as None
    return hours if hours and hours > 0 else None


@router.get("/overview")
def overview(connection: Optional[str] = None,
             hours: Optional[int] = Depends(_hours_param),
             user=Depends(_require_audit_role)):
    return _safe(svc.get_overview_kpis, connection, hours)


@router.get("/scorecard")
def scorecard(connection: Optional[str] = None,
              user=Depends(_require_audit_role)):
    # scorecard intentionally ignores `hours` — it shows its native windows
    return {"items": _safe(svc.get_scorecard, connection)}


@router.get("/scorecard-drilldown")
def scorecard_drilldown(
    period: str = "lifetime",
    filter: str = "all",
    connection: Optional[str] = None,
    limit: int = Query(500, ge=1, le=5000),
    user=Depends(_require_audit_role),
):
    if period not in ("24h", "48h", "7d", "30d", "lifetime"):
        raise HTTPException(400, f"invalid period: {period}")
    if filter not in ("all", "failures", "rejects", "workflow_runs"):
        raise HTTPException(400, f"invalid filter: {filter}")
    items = _safe(svc.get_scorecard_drilldown, period, filter, connection, limit)
    return {"period": period, "filter": filter, "items": items}


@router.get("/dataset-throughput")
def dataset_throughput(connection: Optional[str] = None,
                       hours: Optional[int] = Depends(_hours_param),
                       user=Depends(_require_audit_role)):
    return {"items": _safe(svc.get_dataset_throughput, connection, hours)}


@router.get("/top-rejects")
def top_rejects(connection: Optional[str] = None,
                hours: Optional[int] = Depends(_hours_param),
                user=Depends(_require_audit_role)):
    return {"items": _safe(svc.get_top_rejects, connection, hours)}


@router.get("/compute-budget")
def compute_budget(connection: Optional[str] = None,
                   hours: Optional[int] = Depends(_hours_param),
                   user=Depends(_require_audit_role)):
    return {"items": _safe(svc.get_compute_budget, connection, hours)}


@router.get("/duration-percentiles")
def duration_percentiles(connection: Optional[str] = None,
                         hours: Optional[int] = Depends(_hours_param),
                         user=Depends(_require_audit_role)):
    return {"items": _safe(svc.get_duration_percentiles, connection, hours)}


@router.get("/volume-percentiles")
def volume_percentiles(connection: Optional[str] = None,
                       hours: Optional[int] = Depends(_hours_param),
                       user=Depends(_require_audit_role)):
    return {"items": _safe(svc.get_volume_percentiles, connection, hours)}


@router.get("/job-detail")
def job_detail(connection: Optional[str] = None,
               hours: Optional[int] = Depends(_hours_param),
               user=Depends(_require_audit_role)):
    return {"items": _safe(svc.get_job_detail, connection, hours)}


@router.get("/reruns")
def reruns(connection: Optional[str] = None,
           hours: Optional[int] = Depends(_hours_param),
           user=Depends(_require_audit_role)):
    return {"items": _safe(svc.get_reruns, connection, hours)}


@router.get("/charter-file-transfers")
def charter_file_transfers(
    connection: Optional[str] = None,
    hours: Optional[int] = Depends(_hours_param),
    user=Depends(_require_audit_role),
):
    return {"items": _safe(svc.get_charter_file_transfers, connection, hours)}
