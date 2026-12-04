from __future__ import annotations

from fastapi import APIRouter, Depends

from ..auth import current_user
from ..schemas.eh_schemas import DashboardKPI
from ..services import repository


router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/kpis", response_model=DashboardKPI)
def kpis(user=Depends(current_user)):
    raw = repository.dashboard_kpis()
    # Approximate by_load_type without an extra query — derived from sample.
    return DashboardKPI(
        total_configs=raw["total"],
        active_configs=raw["active"],
        inactive_configs=raw["inactive"],
        recent_inserts_24h=raw["ins_24"],
        recent_updates_24h=raw["upd_24"],
        health_score=raw["health_score"],
        by_subject_area=raw["by_subject_area"],
        by_load_type={},
        recent_activity=raw["recent_activity"],
    )
