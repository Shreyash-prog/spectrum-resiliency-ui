# phase3-execution-v1
"""
AI Reliability execution router.

  POST /ai-reliability/scenarios/{id}/run   -- run a single saved scenario (EDITOR+)
  POST /ai-reliability/runs                 -- batch run all ACCEPTED for a table (EDITOR+)
  GET  /ai-reliability/runs                 -- list run history
  GET  /ai-reliability/runs/{id}            -- run header + per-scenario results
  GET  /ai-reliability/runs/latest          -- latest run for a table

All execution endpoints write to the audit log.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..auth import assert_env_access, current_user, role_for_env
from ..demo import is_demo
from ..demo import analytics as demo
from ..services import ai_reliability_exec_service as exec_svc
from ..services import ai_reliability_service as scn_svc

log = logging.getLogger("cox_eh.ai_reliability_exec_router")

router = APIRouter(prefix="/ai-reliability", tags=["ai-reliability-exec"])


class RunBatchRequest(BaseModel):
    env: str
    connection: Optional[str] = None
    schema_name: Optional[str] = None
    schema: Optional[str] = None  # accept both
    table: str
    scenario_ids: Optional[List[int]] = None

    def effective_schema(self) -> str:
        return (self.schema_name or self.schema or "").strip()


@router.post("/scenarios/{scenario_id}/run")
def run_single_scenario(scenario_id: int,
                        user=Depends(current_user)) -> Dict[str, Any]:
    """Execute one saved scenario; persist a 1-test run. EDITOR+ in the
    scenario's own env."""
    if is_demo():
        return demo.ai_run_single(scenario_id)
    try:
        sc = scn_svc.get_scenario(scenario_id)
    except Exception as exc:                                     # noqa: BLE001
        log.exception("scenario lookup failed")
        raise HTTPException(500, detail=str(exc)) from exc
    if not sc:
        raise HTTPException(404, detail=f"scenario {scenario_id} not found")
    assert_env_access(user, sc.get("env"), min_role="EDITOR")
    try:
        return exec_svc.run_one_scenario_by_id(scenario_id, user["email"], scenario=sc)
    except ValueError as ve:
        raise HTTPException(404, detail=str(ve)) from ve
    except Exception as exc:                                     # noqa: BLE001
        log.exception("run_single_scenario failed")
        raise HTTPException(500, detail=str(exc)) from exc


@router.post("/runs")
def run_batch(payload: RunBatchRequest,
              user=Depends(current_user)) -> Dict[str, Any]:
    """Run all ACCEPTED scenarios for a table (or the supplied IDs).
    EDITOR+ in payload.env."""
    schema = payload.effective_schema()
    if not schema or not payload.table:
        raise HTTPException(400, detail="schema and table are required")
    assert_env_access(user, payload.env, min_role="EDITOR")
    if is_demo():
        return demo.ai_run_batch(payload.env, schema, payload.table, payload.scenario_ids)
    try:
        return exec_svc.run_scenarios_for_table(
            env=payload.env,
            connection=payload.connection,
            schema=schema,
            table=payload.table,
            triggered_by=user["email"],
            scenario_ids=payload.scenario_ids,
        )
    except Exception as exc:                                     # noqa: BLE001
        log.exception("run_batch failed")
        raise HTTPException(500, detail=str(exc)) from exc


@router.get("/runs")
def list_runs(env: Optional[str] = None,
              schema: Optional[str] = None,
              table: Optional[str] = None,
              limit: int = 50,
              user=Depends(current_user)) -> Dict[str, Any]:
    if is_demo():
        rows = demo.ai_runs(env, schema, table, limit)
        return {"runs": rows, "count": len(rows)}
    try:
        rows = exec_svc.list_runs(env=env, schema=schema, table=table, limit=limit)
        rows = [r for r in rows if role_for_env(user, r.get("env"))]
        return {"runs": rows, "count": len(rows)}
    except Exception as exc:                                     # noqa: BLE001
        log.exception("list_runs failed")
        raise HTTPException(500, detail=str(exc)) from exc


@router.get("/runs/latest")
def latest_run(env: str,
               schema: str,
               table: str,
               user=Depends(current_user)) -> Dict[str, Any]:
    """Most recent run + its per-scenario results for a table."""
    if is_demo():
        return {"run": demo.ai_latest_run(env, schema, table)}
    try:
        run = exec_svc.latest_run_for_table(env, schema, table)
        if run is None:
            return {"run": None}
        return {"run": run}
    except Exception as exc:                                     # noqa: BLE001
        log.exception("latest_run failed")
        raise HTTPException(500, detail=str(exc)) from exc


@router.get("/runs/{run_id}")
def run_details(run_id: int,
                user=Depends(current_user)) -> Dict[str, Any]:
    if is_demo():
        run = demo.ai_run_details(run_id)
        if run is None:
            raise HTTPException(404, detail=f"run {run_id} not found")
        return {"run": run}
    try:
        run = exec_svc.get_run_details(run_id)
        if run is None or not role_for_env(user, (run.get("header") or {}).get("env")):
            raise HTTPException(404, detail=f"run {run_id} not found")
        return {"run": run}
    except HTTPException:
        raise
    except Exception as exc:                                     # noqa: BLE001
        log.exception("run_details failed")
        raise HTTPException(500, detail=str(exc)) from exc
