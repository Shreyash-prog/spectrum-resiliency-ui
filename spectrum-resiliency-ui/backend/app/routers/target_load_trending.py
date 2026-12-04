"""Target Load Trending — REST endpoints (v24 simplified)."""

from __future__ import annotations

from typing import Optional, List

from fastapi import APIRouter, Depends, HTTPException, Query

from ..auth import current_user
from ..demo import is_demo
from ..demo import analytics as demo
from ..services import target_load_trending
from ..utils.logger import get_logger


router = APIRouter(prefix="/load-trending", tags=["load-trending"])
log = get_logger("load-trending-api")


@router.get("/tables")
def tables(connection: Optional[str] = None,
           schema: Optional[str] = None,
           search: Optional[str] = None,
           user=Depends(current_user)):
    if is_demo():
        return {"items": demo.lt_tables(schema, search)}
    return {"items": target_load_trending.list_target_tables(connection, schema, search)}


@router.get("/describe")
def describe(schema: str = Query(...), table: str = Query(...),
             connection: Optional[str] = None,
             user=Depends(current_user)):
    if is_demo():
        return demo.lt_describe(schema, table)
    try:
        return target_load_trending.describe_target_table(schema, table, connection)
    except Exception as exc:                                  # noqa: BLE001
        raise HTTPException(500, detail=str(exc))


@router.get("/series")  # load-trending-baseline-v1
def series(
    schema: str = Query(...),
    table: str  = Query(...),
    date_column: str = Query(..., description="Column to count by"),
    mode: str = Query("daily", pattern="^(hourly|daily|monthly|custom|specific_dates)$"),  # eh-specific-dates-v1
    days:   int = Query(30, ge=1, le=1500),         # daily mode window
    hours:  Optional[int] = Query(None, ge=1, le=720),    # hourly mode window
    months: Optional[int] = Query(None, ge=1, le=36),     # monthly mode window
    from_date: Optional[str] = Query(None, description="YYYY-MM-DD, custom mode"),
    to_date:   Optional[str] = Query(None, description="YYYY-MM-DD, custom mode"),
    dates:     Optional[str] = Query(None, description="YYYY-MM-DD comma-separated list, specific_dates mode"),  # eh-specific-dates-payload-fix-v1
    granularity: Optional[str] = Query(
        None, pattern="^(auto|hourly|daily|monthly)$",
        description="custom-mode granularity; default auto-pick by span"),
    tz: str = Query("America/New_York"),
    # load-trending-baseline-v1
    with_baseline: bool = Query(True, description="enable baseline + classification + insights"),
    baseline_window: Optional[str] = Query(
        "auto",
        description="how many periods before current to learn baseline from; "
                    "'auto' uses all but the last point. Numeric '7'/'14'/'30'/etc keeps that many."),
    band_k: Optional[float] = Query(None, description="expected band width in standard deviations (1-6, default 2)"),
    connection: Optional[str] = None,
    user=Depends(current_user),
):
    if is_demo():
        try:
            return demo.lt_series(schema, table, date_column, mode=mode, days=days,
                                  hours=hours, months=months, dates=dates,
                                  with_baseline=with_baseline, from_date=from_date, to_date=to_date,
                                  baseline_window=baseline_window, band_k=band_k)
        except ValueError as exc:
            raise HTTPException(400, detail=str(exc))
    try:
        return target_load_trending.build_load_trend(
            schema, table, date_column=date_column,
            days=days, connection=connection,
            mode=mode, hours=hours, months=months,
            from_date=from_date, to_date=to_date,
            granularity=granularity, tz=tz,
            with_baseline=with_baseline,
            baseline_window=baseline_window,
            dates=dates,  # eh-specific-dates-forward-v1
            band_k=band_k,
        )
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    except Exception as exc:                                  # noqa: BLE001
        log.exception("series failed")
        raise HTTPException(500, detail=str(exc))


@router.get("/sample")
def sample(
    schema: str = Query(...), table: str = Query(...),
    day: str = Query(..., description="YYYY-MM-DD"),
    date_column: str = Query(...),
    limit: int = Query(100, ge=1, le=1000),
    connection: Optional[str] = None,
    user=Depends(current_user),
):
    if is_demo():
        return demo.lt_sample(schema, table, day, date_column, limit)
    try:
        return target_load_trending.sample_loads_for_day(
            schema, table, day=day, date_column=date_column,
            limit=limit, connection=connection,
        )
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    except Exception as exc:                                  # noqa: BLE001
        log.exception("sample failed")
        raise HTTPException(500, detail=str(exc))


# =============================================================================
# eh-per-column-trends-v1
# =============================================================================
from ..services import target_load_trending_per_column as _pc_svc  # noqa: E402


@router.get("/value-columns")
def value_columns(
    schema: str = Query(...),
    table: str = Query(...),
    connection: Optional[str] = None,
    user=Depends(current_user),
):
    """List non-date columns of a target table for the per-column trend picker."""
    if is_demo():
        return demo.lt_value_columns(schema, table)
    try:
        return _pc_svc.list_value_columns(schema, table, connection=connection)
    except Exception as exc:                                        # noqa: BLE001
        log.exception("value_columns failed")
        raise HTTPException(500, detail=str(exc))


@router.get("/column-series")
def column_series(
    schema: str = Query(...),
    table: str = Query(...),
    date_column: str = Query(..., description="Column to bucket by"),
    columns: List[str] = Query(..., description="Value columns to trend (repeatable)"),
    mode: str = Query("daily", pattern="^(hourly|daily|monthly|custom|specific_dates)$"),  # eh-specific-dates-v1
    days: int = Query(30, ge=1, le=1500),
    hours: Optional[int] = Query(None, ge=1, le=720),
    months: Optional[int] = Query(None, ge=1, le=36),
    from_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    to_date:   Optional[str] = Query(None, description="YYYY-MM-DD"),
    dates:     Optional[str] = Query(None, description="YYYY-MM-DD comma-separated list, specific_dates mode"),  # eh-specific-dates-payload-fix-v1
    granularity: Optional[str] = Query(
        None, pattern="^(auto|hourly|daily|monthly)$"),
    tz: str = Query("America/New_York"),
    include_distinct: bool = Query(
        False, description="Include COUNT(DISTINCT col) per column (expensive)"),
    connection: Optional[str] = None,
    user=Depends(current_user),
):
    """Wide-format per-column trend series aligned with /series bucketing."""
    if is_demo():
        return demo.lt_column_series(schema, table, date_column, columns, mode=mode,
                                     days=days, dates=dates, include_distinct=include_distinct,
                                     from_date=from_date, to_date=to_date)
    try:
        return _pc_svc.build_per_column_trend(
            schema, table, date_column=date_column,
            columns=columns,
            days=days, connection=connection,
            mode=mode, hours=hours, months=months,
            from_date=from_date, to_date=to_date,
            granularity=granularity, tz=tz,
            include_distinct=include_distinct,
            dates=dates,   # per-col-v2: specific_dates now honoured
        )
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    except Exception as exc:                                        # noqa: BLE001
        log.exception("column_series failed")
        raise HTTPException(500, detail=str(exc))


# eh-load-trending-polish-v1: schema list endpoint
@router.get("/schemas")
def schemas(
    connection: Optional[str] = None,
    user=Depends(current_user),
):
    """List schemas (owners) available on the current connection."""
    if is_demo():
        return {"items": demo.lt_schemas()}
    try:
        return {"items": target_load_trending.list_schemas(connection=connection)}
    except Exception as exc:                                        # noqa: BLE001
        log.exception("schemas failed")
        raise HTTPException(500, detail=str(exc))


# =============================================================================
# eh-load-trending-excel-export-v1: Excel report download
# =============================================================================
from fastapi import Response as _EXP_Response
from pydantic import BaseModel as _EXP_BaseModel
from typing import Any as _EXP_Any, Dict as _EXP_Dict, List as _EXP_List, Optional as _EXP_Optional
from ..services import target_load_trending_excel_export as _exp_svc
from ..platform.http_names import safe_filename as _safe_name  # noqa: E402


class LoadTrendExportRequest(_EXP_BaseModel):
    env: _EXP_Optional[str] = None
    connection: _EXP_Optional[str] = None
    schema_name: _EXP_Optional[str] = None
    table: _EXP_Optional[str] = None
    date_column: _EXP_Optional[str] = None
    mode: _EXP_Optional[str] = "daily"
    days: _EXP_Optional[int] = 30
    series: _EXP_Dict[str, _EXP_Any] = {}
    col_series: _EXP_Optional[_EXP_Dict[str, _EXP_Any]] = None
    columns_meta: _EXP_Optional[_EXP_List[_EXP_Dict[str, _EXP_Any]]] = None
    metric: _EXP_Optional[str] = "nulls"
    ai_insights: _EXP_Optional[_EXP_List[str]] = None


@router.post("/export")
def export_load_trending(payload: LoadTrendExportRequest,
                         user=Depends(current_user)):
    """
    eh-load-trending-excel-export-v1

    Generate an Excel report of the current Load Trending view.
    The client passes the currently loaded series (and optional per-column
    series) so the report matches exactly what the user is looking at.
    """
    body = payload.model_dump()
    # Rename schema_name -> schema for internal use (schema is a Pydantic reserved name)
    body["schema"] = body.pop("schema_name", None)

    try:
        xlsx_bytes = _exp_svc.build_workbook(body)
    except Exception as exc:                                     # noqa: BLE001
        log.exception("excel export build failed")
        raise HTTPException(500, detail=f"export failed: {exc}") from exc

    filename = _exp_svc.build_filename(body)

    headers = {
        "Content-Disposition": f'attachment; filename="{_safe_name(filename)}"',
        "Content-Length": str(len(xlsx_bytes)),
    }
    return _EXP_Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=headers,
    )
