"""
DQ Trending — REST endpoints.

  GET  /dq-trending/err-tables?connection=&schema=
  GET  /dq-trending/describe?schema=&table=&connection=
  GET  /dq-trending/series?schema=&table=&days=&error_code=&date_column=&connection=
                          &method=&metric=&k=&baseline_days=&pct=&compare=&lam=
  GET  /dq-trending/methods            (detection-method catalogue)
  GET  /dq-trending/error-codes?schema=&table=&connection=
  GET  /dq-trending/sample?schema=&table=&day=&limit=&date_column=&connection=
  GET  /dq-trending/rules?schema=&table=&connection=

All identifiers are validated in the service; bad input answers 400.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from ..auth import current_user
from ..demo import is_demo
from ..demo import analytics as demo
from ..services import dq_trending
from ..utils.logger import get_logger


router = APIRouter(prefix="/dq-trending", tags=["dq-trending"])
log = get_logger("dq-trending-api")


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ValueError as exc:                                 # 400 -- bad input
        raise HTTPException(400, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:                                  # noqa: BLE001
        log.exception("%s failed", getattr(fn, "__name__", "dq-trending"))
        raise HTTPException(500, detail=str(exc))


@router.get("/err-tables")
def err_tables(connection: Optional[str] = None,
               schema: Optional[str] = None,
               user=Depends(current_user)):
    if is_demo():
        return {"items": demo.dq_err_tables(schema)}
    return {"items": dq_trending.list_err_tables(connection, schema)}


@router.get("/describe")
def describe(schema: str = Query(...), table: str = Query(...),
             connection: Optional[str] = None,
             user=Depends(current_user)):
    if is_demo():
        return demo.dq_describe(schema, table)
    return _call(dq_trending.describe_err_table, schema, table, connection)


@router.get("/series")  # dq-date-column-picker-v1
def series(schema: str = Query(...), table: str = Query(...),
           days: int = Query(30, ge=1, le=365),
           error_code: Optional[str] = None,
           date_column: Optional[str] = Query(
               None,
               description="Override the auto-picked date column "
                           "(must be a DATE/TIMESTAMP column on the err table)"),
           tz: Optional[str] = Query(None, description="IANA timezone for 'today' (default America/New_York)"),
           # dq-trend-methods-v1
           method: Optional[str] = Query(
               None, description="robust_z (default) | rolling_sigma | iqr | ewma | seasonal | pct_change | spc"),
           metric: Optional[str] = Query(None, description="errors (default) | err_pct"),
           k: Optional[float] = Query(None, description="band width (σ, robust σ, IQR multiple or EWMA L); per-method default"),
           baseline_days: Optional[int] = Query(None, description="trailing days used as the baseline (7-180, default 28)"),
           pct: Optional[float] = Query(None, description="pct_change threshold in percent (default 50)"),
           compare: Optional[str] = Query(None, description="pct_change: previous | baseline (default)"),
           lam: Optional[float] = Query(None, description="EWMA smoothing λ (default 0.25)"),
           alert_pct: Optional[float] = Query(None, description="reject % above which a day is critical (default: server setting, 5)"),
           connection: Optional[str] = None,
           user=Depends(current_user)):
    tparams = dict(method=method, metric=metric, k=k, baseline_days=baseline_days,
                   pct=pct, compare=compare, lam=lam, alert_pct=alert_pct)
    if is_demo():
        return _call(demo.dq_series, schema, table, days=days, error_code=error_code,
                     date_column=date_column, **tparams)
    return _call(dq_trending.build_trend_series, schema, table, days=days,
                 error_code=error_code, date_column=date_column,
                 connection=connection, tz=tz, **tparams)


@router.get("/methods")  # dq-trend-methods-v1
def methods(user=Depends(current_user)):
    """Detection methods the series endpoint accepts, with plain-English help."""
    return {"items": dq_trending.list_trend_methods(),
            "default": dq_trending.DEFAULT_METHOD}


@router.get("/error-codes")
def error_codes(schema: str = Query(...), table: str = Query(...),
                connection: Optional[str] = None,
                user=Depends(current_user)):
    if is_demo():
        return {"items": demo.dq_error_codes(schema, table)}
    return {"items": _call(dq_trending.list_error_codes, schema, table, connection)}


@router.get("/sample")
def sample(schema: str = Query(...), table: str = Query(...),
           day: str = Query(..., description="YYYY-MM-DD"),
           limit: int = Query(100, ge=1, le=1000),
           date_column: Optional[str] = None,
           connection: Optional[str] = None,
           user=Depends(current_user)):
    if is_demo():
        return demo.dq_sample_rows(schema, table, day, limit)
    return _call(dq_trending.sample_errors_for_day, schema, table, day=day,
                 limit=limit, connection=connection, date_column=date_column)


@router.get("/rules")  # dq-rules-summary-v1
def rules(schema: str = Query(...), table: str = Query(...),
          connection: Optional[str] = None,
          user=Depends(current_user)):
    """Parsed DQ rules for the given ERR table (config row looked up on the
    env's metadata connection; dq_rules_meta preferred, else dq_sql parsed)."""
    if is_demo():
        return demo.dq_rules(schema, table)
    return _call(dq_trending.get_dq_rules, schema, table, connection)
