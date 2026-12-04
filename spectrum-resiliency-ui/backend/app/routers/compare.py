"""Data compare endpoints (compare-v1)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..auth import assert_env_access, current_user
from ..config import settings
from ..demo import is_demo
from ..services import compare_report, compare_service
from ..services.sql_safety import SqlSafetyError
from ..utils.logger import get_logger
from ..platform.http_names import safe_filename as _safe_name  # noqa: E402

router = APIRouter(prefix="/compare", tags=["compare"])
log = get_logger("compare")


class Side(BaseModel):
    label: str = ""
    env: str = Field(min_length=1)
    connection: Optional[str] = None
    schema_name: str = Field(min_length=1)
    table: str = Field(min_length=1)
    filters: List[Dict[str, str]] = []
    volume_column: Optional[str] = None


class RunReq(BaseModel):
    sides: List[Side]
    threshold: float = 10.0
    distinct: bool = False


@router.post("/run")
def run(p: RunReq, user=Depends(current_user)) -> Dict[str, Any]:
    if not 1 <= len(p.sides) <= 2:
        raise HTTPException(400, "Profile one side or compare two.")
    limit = float((settings.app_studio().get("verity") or {}).get("scan_limit_rows") or 50_000_000)
    out = []
    for i, s in enumerate(p.sides):
        assert_env_access(user, s.env, min_role="VIEWER")
        filters = [f for f in s.filters if f.get("column") and (f.get("from") or f.get("to"))]
        label = s.label or (f"{s.env} · {s.table}" if len(p.sides) == 1 or p.sides[0].table != p.sides[-1].table or p.sides[0].env != p.sides[-1].env else f"{s.env} · {'A' if i == 0 else 'B'}")
        try:
            prof = (compare_service.profile_demo(s.env, s.schema_name, s.table, filters, s.volume_column, p.distinct) if is_demo()
                    else compare_service.profile_oracle(s.env, s.connection, s.schema_name, s.table, filters, s.volume_column, p.distinct, limit))
        except SqlSafetyError as exc:
            raise HTTPException(400, str(exc)) from exc
        except ValueError as exc:
            msg = str(exc)
            raise HTTPException(409 if msg.startswith("NEEDS_FILTER") else 400, msg.replace("NEEDS_FILTER: ", "")) from exc
        out.append({**prof, "label": label, "env": s.env.upper(), "connection": s.connection, "schema": s.schema_name.upper(), "table": s.table.upper(),
                    "filters": filters, "extracted_at": datetime.now().strftime("%m/%d/%Y %H:%M")})
    if len(out) == 2 and out[0]["label"] == out[1]["label"]:
        out[0]["label"], out[1]["label"] = out[0]["label"] + " (A)", out[1]["label"] + " (B)"
    cmp_ = compare_service.compare(out[0], out[1], p.threshold) if len(out) == 2 else None
    notes = cmp_["notes"] if cmp_ else compare_service.profile_notes(out[0], out[0]["label"])
    return {"sides": out, "compare": cmp_, "notes": notes}


@router.post("/report")
def report(res: Dict[str, Any], fmt: str = Query("html", pattern="^(html|pdf|xlsx|pptx)$"), user=Depends(current_user)) -> Response:
    try:
        body = compare_report.build(res, fmt)
    except Exception as exc:                                          # noqa: BLE001
        log.exception("compare report failed")
        raise HTTPException(500, f"Could not build the {fmt.upper()} report: {exc}") from exc
    s0 = res["sides"][0]
    stem = f"{'comparison' if res.get('compare') else 'profile'}_{s0['table']}".lower()
    return Response(body, media_type=compare_report.report_kit.MEDIA[fmt], headers={"Content-Disposition": f'attachment; filename="{_safe_name(stem)}.{fmt}"'})
