from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from ..auth import require_permission
from ..services import audit_logger


router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("")
def recent(limit: int = Query(default=200, le=1000),
           user=Depends(require_permission("view_audit"))):
    return {"items": audit_logger.read_recent(limit=limit)}
