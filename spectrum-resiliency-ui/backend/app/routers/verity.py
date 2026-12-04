"""Verity Loop endpoints (verity-v1): scope, SQL Validator, claim check,
forecast and the four-format report. The loop itself runs in the browser
(Claude is reached through the user's bridge)."""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel

from ..auth import current_user
from ..config import settings
from ..demo import analytics as demo
from ..demo import is_demo
from ..services import glean_prompt, predictive, sql_validator, test_report, verity_report
from ..utils.logger import get_logger
from ..platform.http_names import safe_filename as _safe_name  # noqa: E402

router = APIRouter(prefix="/verity", tags=["verity"])
log = get_logger("verity")


def _cfg() -> Dict[str, Any]:
    cfg = dict(settings.app_studio().get("verity") or {})
    import os
    if os.environ.get("COX_EH_VERITY_SCAN_LIMIT"):            # tests / special cases
        cfg["scan_limit_rows"] = float(os.environ["COX_EH_VERITY_SCAN_LIMIT"])
    return cfg


def _daily(schema: str, table: str, col: str, connection: Optional[str], days: int) -> List[Dict[str, Any]]:
    if is_demo():
        return demo.lt_series(schema, table, col, mode="daily", days=days, with_baseline=False)["series"]
    from ..services import target_load_trending as lt
    return lt.build_load_trend(schema, table, date_column=col, days=days, connection=connection, mode="daily", with_baseline=False)["series"]


def _columns_daily(schema: str, table: str, col: str, columns: List[str], connection: Optional[str], days: int) -> Dict[str, Any]:
    if is_demo():
        return demo.lt_column_series(schema, table, col, columns, mode="daily", days=days)
    from ..services import target_load_trending_per_column as pc
    return pc.build_per_column_trend(schema, table, date_column=col, columns=columns, days=days, connection=connection, mode="daily")


# ------------------------------------------------------------------ scope
class ScopeReq(BaseModel):
    env: str
    connection: Optional[str] = None
    schema_name: str
    table: str
    rows: Optional[float] = None
    date_column: Optional[str] = None


@router.post("/scope")
def scope(p: ScopeReq, user=Depends(current_user)) -> Dict[str, Any]:
    """Is the table small enough to test whole? If not, suggest a date window
    that keeps each scan under the budget, using recent rows per day."""
    limit = float(_cfg().get("scan_limit_rows") or 50_000_000)
    budget = min(float(_cfg().get("window_budget_rows") or 20_000_000), limit)   # a window must fit the limit too
    if is_demo():
        desc = demo.lt_describe(p.schema_name, p.table)
    else:
        from ..services import target_load_trending as lt
        desc = lt.describe_target_table(p.schema_name, p.table, p.connection)
    cols = [c.get("column_name") or c.get("name") for c in desc.get("date_columns") or []]
    col = (p.date_column or desc.get("suggested_column") or (cols[0] if cols else None))
    rows = p.rows
    out: Dict[str, Any] = {"rows": rows, "scan_limit": limit, "budget": budget, "date_columns": cols, "suggested_column": col,
                           "needs_window": bool(rows and rows > limit), "auto": None}
    if out["needs_window"] and col:
        try:
            pts = [x for x in _daily(p.schema_name, p.table, col, p.connection, 30) if not x.get("partial") and x.get("count")]
            per_day = sorted(x["count"] for x in pts)[len(pts) // 2] if pts else None
            if per_day:
                ndays = int(max(1, min(30, budget // per_day)))
                last = date.fromisoformat(str(pts[-1]["day"])[:10])
                first = last - timedelta(days=ndays - 1)
                out["auto"] = {"column": col, "from": first.isoformat(), "to": last.isoformat(), "days": ndays, "rows_per_day": per_day,
                               "est_rows": per_day * ndays,
                               "reason": f"the most recent {ndays} complete day(s) - about {per_day * ndays:,.0f} rows, under the {budget:,.0f}-row budget"}
        except Exception as exc:                                      # noqa: BLE001
            log.warning("scope auto window failed: %s", exc)
    return out


# ------------------------------------------------------------------ SQL Validator
class ValidateReq(BaseModel):
    env: str
    connection: Optional[str] = None
    schema_name: str
    table: str
    columns: List[str]
    known_tables: List[str] = []
    window: Optional[Dict[str, Any]] = None
    tests: List[Dict[str, Any]]


@router.post("/validate")
def validate(p: ValidateReq, user=Depends(current_user)) -> Dict[str, Any]:
    parse = None if is_demo() else sql_validator.oracle_parser(p.env, p.connection)
    out = []
    for t in p.tests[:100]:
        r = sql_validator.examine(t.get("sql") or "", schema=p.schema_name, table=p.table, columns=p.columns,
                               known_tables=p.known_tables, window=p.window, expected=t.get("expected") or "", db_parse=parse)
        out.append({"id": t.get("id"), **r})
    return {"results": out, "db_parse": parse is not None}


# ------------------------------------------------------------------ claim check
class ClaimReq(BaseModel):
    metadata: Dict[str, Any]
    plan: List[Dict[str, Any]] = []
    findings: List[str] = []
    entries: List[Dict[str, Any]] = []


_NUM = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)%?")


@router.post("/claims")
def claims(p: ClaimReq, user=Depends(current_user)) -> Dict[str, Any]:
    """Claude may only state what the evidence shows.
    - Planner 'why': every number it quotes must appear in the profile it was given.
    - Critic findings: kept only when they name a test that actually failed."""
    ctx = "\n".join(glean_prompt._table_context(p.metadata, max_cols=200, sample_rows=5))   # noqa: SLF001
    ctx_nums = {n.replace(",", "") for n in _NUM.findall(ctx)}
    cols = {str(c.get("column_name") or c).upper() for c in p.metadata.get("columns") or []}
    plan_checks = []
    for item in p.plan:
        why = str(item.get("why") or "")
        nums = [n.replace(",", "") for n in _NUM.findall(why) if len(n.replace(",", "")) > 1]
        bad_nums = [n for n in nums if n not in ctx_nums]
        bad_cols = [c for c in item.get("columns") or [] if str(c).upper() not in cols]
        plan_checks.append({"id": item.get("id"), "ok": not bad_nums and not bad_cols, "unsupported_numbers": bad_nums, "unknown_columns": bad_cols})
    failed = [e for e in p.entries if e.get("status") == "fail"]
    verified, unverified = [], []
    for f in p.findings:
        low = f.lower()
        hit = next((e for e in failed if str(e.get("id", "")).lower() in low or str(e.get("title", "")).lower()[:24] in low), None)
        (verified if hit else unverified).append(f + (f" (proven by {hit['id']}: {hit.get('observed')})" if hit and hit.get("observed") and hit["observed"] not in f else ""))
    # every failing test is a verified finding even if the Critic did not mention it
    for e in failed:
        if not any(str(e.get("id")) in v or str(e.get("title")) in v for v in verified):
            verified.append(f"{e.get('title')}: {e.get('observed')} (test {e.get('id')})")
    return {"plan": plan_checks, "verified": verified, "unverified": unverified}


# ------------------------------------------------------------------ forecast
class ForecastReq(BaseModel):
    env: str
    connection: Optional[str] = None
    schema_name: str
    table: str
    date_column: Optional[str] = None
    columns: List[str] = []
    entries: List[Dict[str, Any]] = []
    large: bool = False
    horizon: int = 14


@router.post("/forecast")
def forecast(p: ForecastReq, user=Depends(current_user)) -> Dict[str, Any]:
    vol: Dict[str, Any] = {"ok": False, "reason": "No date column, so there is no history to forecast from."}
    drift: List[Dict[str, Any]] = []
    days = 35 if p.large else 90
    if p.date_column:
        try:
            vol = predictive.volume_forecast(_daily(p.schema_name, p.table, p.date_column, p.connection, days), horizon=max(7, min(p.horizon, 30)))
        except Exception as exc:                                      # noqa: BLE001
            log.warning("volume forecast failed: %s", exc)
            vol = {"ok": False, "reason": f"Volume history could not be read: {exc}"}
        cols = [c for c in dict.fromkeys(c.upper() for c in p.columns) if c != p.date_column.upper()][:10]
        if cols:
            try:
                cs = _columns_daily(p.schema_name, p.table, p.date_column, cols, p.connection, min(days, 60))
                drift = predictive.column_drift(cs.get("series") or [], cs.get("columns") or [], horizon=p.horizon)
            except Exception as exc:                                  # noqa: BLE001
                log.warning("column drift failed: %s", exc)
    return {"volume": vol, "drift": drift, "outlook": predictive.outlook(vol, drift, p.entries)}


# ------------------------------------------------------------------ report
@router.post("/report")
def report(run: Dict[str, Any], fmt: str = Query("html", pattern="^(html|pdf|xlsx|pptx|docx)$"), layout: str = Query("simple", pattern="^(simple|classic)$"),
           palette: str = Query("spectrum"), theme: str = Query("light", pattern="^(light|dark)$"), user=Depends(current_user)) -> Response:
    try:
        body = None
        if layout == "simple" or fmt == "docx":                       # the plain test report; layout=classic keeps the earlier long report
            try:
                body, media, name = test_report.build(run, "verity", fmt, palette, theme)
            except Exception:                                         # noqa: BLE001
                if fmt == "docx":
                    raise
                log.warning("test report failed; using the earlier layout", exc_info=True)
        if body is None:
            body, media, name = verity_report.build(run, fmt)
    except Exception as exc:                                          # noqa: BLE001
        log.exception("verity report failed")
        raise HTTPException(500, f"Could not build the {fmt.upper()} report: {exc}") from exc
    return Response(body, media_type=media, headers={"Content-Disposition": f'attachment; filename="{_safe_name(name)}"'})
