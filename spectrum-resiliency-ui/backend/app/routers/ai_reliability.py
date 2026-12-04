# ai-reliability-backend-v1
"""
AI Reliability Framework router.

  POST /ai-reliability/discover         -- metadata + sample + null/distinct counts
  POST /ai-reliability/build-prompt     -- composes structured Claude prompt
  POST /ai-reliability/scenarios        -- persist accepted/rejected scenarios (EDITOR+)
  GET  /ai-reliability/scenarios        -- list saved scenarios
  PATCH /ai-reliability/scenarios/{id}  -- update status (EDITOR+)
  GET  /ai-reliability/prompt-template  -- uniform Claude prompt: version, sections, schema
  POST /ai-reliability/parse-response   -- parse a Claude answer (uniform JSON + legacy formats)
  POST /ai-reliability/evaluate         -- run parsed tests unsaved, return a reasoned report (EDITOR+)
  POST /ai-reliability/report           -- reasoned report for a saved run (latest or run_id)

All Claude calls happen client-side via the browser extension, so the
backend never sees Claude tokens.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from ..auth import assert_env_access, current_user, role_for_env
from ..demo import is_demo
from ..demo import analytics as demo
from ..services import ai_reliability_service as svc
from ..services import glean_prompt, jobs, verity_profile

log = logging.getLogger("cox_eh.ai_reliability_router")

router = APIRouter(prefix="/ai-reliability", tags=["ai-reliability"])


# ----------------- request bodies ------------------------------------------
class DiscoverRequest(BaseModel):
    env: Optional[str] = None
    connection: Optional[str] = None
    schema_name: str = Field(..., alias="schema")
    table: str
    sample_size: Optional[int] = 100    # date-filter-v1
    date_filter_column: Optional[str] = None
    date_filter_start: Optional[str] = None
    date_filter_end: Optional[str] = None
    # eh-ai-reliability-metadata-v1: opt-in for expensive distinct + numeric cast overrides
    include_distinct: bool = False
    numeric_cast_columns: List[str] = Field(default_factory=list)


    class Config:
        populate_by_name = True


class S2tmPromptContext(BaseModel):
    summary: Optional[Dict[str, Any]] = None
    dialect: Optional[str] = "Oracle"
    schema_prefix: Optional[str] = None
    spec: Optional[Dict[str, Any]] = None       # table access map, removed tables, date ranges and keys decided by the reviewer


class BuildPromptRequest(BaseModel):
    metadata: Optional[Dict[str, Any]] = None
    mode: str = "table"                       # glean-uniform-v2: "table" | "s2tm"
    s2tm: Optional[S2tmPromptContext] = None


class ParseResponseRequest(BaseModel):
    text: str


class GleanContext(BaseModel):
    summary: Optional[str] = ""
    assumptions: List[Any] = []
    coverage: Dict[str, Any] = {}


class EvaluateRequest(BaseModel):
    env: str
    connection: Optional[str] = None
    schema_name: Optional[str] = Field(None, alias="schema")
    table: Optional[str] = None
    tests: List[Dict[str, Any]]
    discrepancies: List[Dict[str, Any]] = []
    glean: Optional[GleanContext] = None

    class Config:
        populate_by_name = True


class ReportRequest(BaseModel):
    env: str
    schema_name: Optional[str] = Field(None, alias="schema")
    table: Optional[str] = None
    run_id: Optional[int] = None
    tests: List[Dict[str, Any]] = []
    discrepancies: List[Dict[str, Any]] = []
    glean: Optional[GleanContext] = None

    class Config:
        populate_by_name = True


class ScenarioIn(BaseModel):
    name: str
    type: str
    columns: List[str] = []
    purpose: Optional[str] = ""
    sql: Optional[str] = ""
    expected_result: Optional[str] = ""
    severity: Optional[str] = "WARNING"
    confidence: Optional[float] = 0.0
    status: Optional[str] = "ACCEPTED"


class SaveScenariosRequest(BaseModel):
    env: str
    connection: Optional[str] = None
    schema_name: str = Field(..., alias="schema")
    table: str
    scenarios: List[ScenarioIn]

    class Config:
        populate_by_name = True


class StatusUpdateRequest(BaseModel):
    status: str


# ----------------- endpoints -----------------------------------------------
@router.post("/discover")
def discover(payload: DiscoverRequest, user=Depends(current_user)) -> Dict[str, Any]:
    """Pull metadata, sample data, null counts, distinct counts (opt-in)."""
    if payload.env:
        assert_env_access(user, payload.env, min_role="VIEWER")
    if is_demo():
        return demo.ai_discover(payload.env, payload.connection, payload.schema_name,
                                payload.table, payload.sample_size or 100)
    try:
        return svc.discover_table(
            env=payload.env,
            connection=payload.connection,
            schema=payload.schema_name,
            table=payload.table,
            sample_size=payload.sample_size or 100,
                date_filter_column=payload.date_filter_column,
        date_filter_start=payload.date_filter_start,
        date_filter_end=payload.date_filter_end,
            # eh-ai-reliability-metadata-v1
            include_distinct=payload.include_distinct,
            numeric_cast_columns=payload.numeric_cast_columns or [],
)
    except ValueError as exc:                                    # bad identifier / sensitive table
        raise HTTPException(400, detail=str(exc)) from exc
    except Exception as exc:                                     # noqa: BLE001
        log.exception("discover failed")
        raise HTTPException(500, detail=f"discover failed: {exc}") from exc


# ----------------- profile as a job (start / poll / cancel), so the page can show a clock, phases and partial columns ------------------
def _owner(user) -> str:
    return (user.get("email") or "").strip().lower()


def _profile_view(j: "jobs.Job", since: int = 0) -> Dict[str, Any]:
    return {**j.snapshot(), "new_events": j.events_since(since), "expected_s": verity_profile.expected_s(j.owner),
            "partial_items": j.partial[-400:], "result": j.result if j.state == "done" else None}


@router.post("/profile-job")
def profile_start(payload: DiscoverRequest, user=Depends(current_user)) -> Dict[str, Any]:
    """Profile a table as a job (SELECT-only, same guards as /discover). Returns the job; poll /profile-job/{id}."""
    if payload.env:
        assert_env_access(user, payload.env, min_role="VIEWER")
    try:
        j = verity_profile.start(_owner(user), demo_mode=is_demo(), env=payload.env, connection=payload.connection, schema=payload.schema_name,
                                 table=payload.table, sample_size=payload.sample_size or 100, date_col=payload.date_filter_column,
                                 date_start=payload.date_filter_start, date_end=payload.date_filter_end, include_distinct=payload.include_distinct,
                                 numeric_cast_columns=payload.numeric_cast_columns or [])
    except jobs.TooManyJobs as exc:
        raise HTTPException(429, str(exc)) from exc
    except ValueError as exc:                                    # bad identifier / sensitive table
        raise HTTPException(400, detail=str(exc)) from exc
    return _profile_view(j)


@router.get("/profile-job/{job_id}")
def profile_status(job_id: str, since: int = 0, user=Depends(current_user)) -> Dict[str, Any]:
    j = jobs.get(job_id, _owner(user))
    if not j or j.kind != "verity_profile":
        raise HTTPException(404, "No such profile job (it may have finished long ago).")
    return _profile_view(j, since)


@router.post("/profile-job/{job_id}/cancel")
def profile_cancel(job_id: str, user=Depends(current_user)) -> Dict[str, Any]:
    j = jobs.get(job_id, _owner(user))
    if not j or j.kind != "verity_profile":
        raise HTTPException(404, "No such profile job.")
    j.cancel()
    return _profile_view(j)


@router.post("/build-prompt")
def build_prompt(payload: BuildPromptRequest,
                 user=Depends(current_user)) -> Dict[str, Any]:
    """Compose the uniform Claude prompt (glean-uniform-v2) from a discovery
    payload (mode=table) or an S2TM workbook summary (mode=s2tm)."""
    mode = (payload.mode or "table").lower()
    if mode not in ("table", "s2tm"):
        raise HTTPException(400, detail="mode must be 'table' or 's2tm'")
    if mode == "table" and not payload.metadata:
        raise HTTPException(400, detail="metadata is required for mode=table")
    try:
        if mode == "table":
            prompt = svc.build_prompt(payload.metadata or {})
        else:
            s2 = payload.s2tm or S2tmPromptContext()
            prompt = glean_prompt.render_prompt("s2tm", {
                "summary": s2.summary, "dialect": s2.dialect,
                "schema_prefix": s2.schema_prefix, "metadata": payload.metadata, "spec": s2.spec})
        return {"prompt": prompt, "version": glean_prompt.PROMPT_VERSION,
                "id": glean_prompt.PROMPT_ID, "mode": mode,
                "end_marker": glean_prompt.END_MARKER if mode == "s2tm" else None}
    except Exception as exc:                                     # noqa: BLE001
        log.exception("build_prompt failed")
        raise HTTPException(500, detail=f"build-prompt failed: {exc}") from exc


@router.get("/prompt-template")
def prompt_template(user=Depends(current_user)) -> Dict[str, Any]:
    """The uniform prompt's version, sections, output schema and enums."""
    return glean_prompt.describe()


@router.post("/parse-response")
def parse_response(payload: ParseResponseRequest,
                   user=Depends(current_user)) -> Dict[str, Any]:
    if len(payload.text or "") > 2_000_000:
        raise HTTPException(413, detail="response too large (2 MB max)")
    from ..copilot import structured
    return structured.parse_with_repair(payload.text or "", glean_prompt.parse_response, structured.validate_uniform,
                                        actor=user.get("email") or "", env=user.get("env") or "", hint=structured.UNIFORM_HINT)


def _normalize_tests(tests: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for i, t in enumerate(tests):
        nt = glean_prompt._norm_test(t, i)                       # noqa: SLF001
        if nt["sql"]:
            out.append(nt)
    return out


@router.post("/evaluate")
def evaluate(payload: EvaluateRequest, user=Depends(current_user)) -> Dict[str, Any]:
    """Run parsed (unsaved) tests and return the reasoned report with Claude
    discrepancies merged against execution evidence. EDITOR+ in env."""
    assert_env_access(user, payload.env, min_role="EDITOR")
    tests = _normalize_tests(payload.tests or [])
    if not tests:
        raise HTTPException(400, detail="no tests with SQL to evaluate")
    from ..services import ai_reliability_exec_service as exec_svc
    tests = tests[:exec_svc.MAX_EVALUATE_TESTS]
    try:
        if is_demo():
            raw = demo.ai_evaluate_tests(tests, payload.schema_name, payload.table)
        else:
            raw = exec_svc.evaluate_tests(payload.env, payload.connection, tests)
    except Exception as exc:                                     # noqa: BLE001
        log.exception("evaluate failed")
        raise HTTPException(500, detail=f"evaluate failed: {exc}") from exc
    entries = [glean_prompt.make_entry(t, r) for t, r in zip(tests, raw)]
    report = glean_prompt.build_report(
        entries, payload.discrepancies,
        payload.glean.model_dump() if payload.glean else None,
        {"source": "evaluate", "env": payload.env, "connection": payload.connection,
         "schema": payload.schema_name, "table": payload.table,
         "triggered_by": user.get("email")})
    return {"report": report}


@router.post("/report")
def run_report(payload: ReportRequest, user=Depends(current_user)) -> Dict[str, Any]:
    """Reasoned report for a saved run: run_id, or the latest run for
    (env, schema, table). Optional Claude tests/discrepancies enrich it."""
    assert_env_access(user, payload.env, min_role="VIEWER")
    from ..services import ai_reliability_exec_service as exec_svc
    try:
        if is_demo():
            run = (demo.ai_run_details(payload.run_id) if payload.run_id
                   else demo.ai_latest_run(payload.env, payload.schema_name, payload.table))
            scenarios = demo.ai_scenarios(payload.env, payload.schema_name, payload.table, None, 1000)
        else:
            if payload.run_id:
                run = exec_svc.get_run_details(payload.run_id)
            elif payload.schema_name and payload.table:
                run = exec_svc.latest_run_for_table(payload.env, payload.schema_name, payload.table)
            else:
                raise HTTPException(400, detail="run_id or schema + table is required")
            if run and not role_for_env(user, (run.get("header") or {}).get("env")):
                run = None
            h = (run or {}).get("header") or {}
            scenarios = svc.list_scenarios(env=h.get("env"), schema=h.get("schema"),
                                           table=h.get("table"), limit=1000) if run else []
    except HTTPException:
        raise
    except Exception as exc:                                     # noqa: BLE001
        log.exception("report failed")
        raise HTTPException(500, detail=f"report failed: {exc}") from exc
    if not run:
        return {"report": None}
    report = glean_prompt.report_from_run(
        run, scenarios, [glean_prompt._norm_test(t, i) for i, t in enumerate(payload.tests)] or None,  # noqa: SLF001
        payload.discrepancies, payload.glean.model_dump() if payload.glean else None)
    return {"report": report}


@router.post("/scenarios")
def save_scenarios(payload: SaveScenariosRequest,
                   user=Depends(current_user)) -> Dict[str, Any]:
    """Persist accepted/rejected scenarios. EDITOR+ in the scenario env."""
    assert_env_access(user, payload.env, min_role="EDITOR")
    if is_demo():
        return demo.ai_save_scenarios([s.model_dump() for s in payload.scenarios])
    try:
        scenarios_dicts = [s.model_dump() for s in payload.scenarios]
        return svc.save_scenarios(
            env=payload.env,
            connection=payload.connection,
            schema=payload.schema_name,
            table=payload.table,
            scenarios=scenarios_dicts,
            user_email=user["email"],
        )
    except HTTPException:
        raise
    except Exception as exc:                                     # noqa: BLE001
        log.exception("save_scenarios failed")
        raise HTTPException(500, detail=f"save-scenarios failed: {exc}") from exc


@router.get("/scenarios")
def list_scenarios(env: Optional[str] = None,
                   schema: Optional[str] = Query(None, alias="schema"),
                   table: Optional[str] = None,
                   status: Optional[str] = None,
                   limit: int = 200,
                   user=Depends(current_user)) -> Dict[str, Any]:
    if is_demo():
        rows = demo.ai_scenarios(env, schema, table, status, limit)
        return {"scenarios": rows, "count": len(rows)}
    try:
        rows = svc.list_scenarios(env=env, schema=schema, table=table,
                                  status=status, limit=limit)
        # only scenarios from envs the caller can see
        rows = [r for r in rows if role_for_env(user, r.get("env"))]
        return {"scenarios": rows, "count": len(rows)}
    except Exception as exc:                                     # noqa: BLE001
        log.exception("list_scenarios failed")
        raise HTTPException(500, detail=f"list-scenarios failed: {exc}") from exc


@router.patch("/scenarios/{scenario_id}")
def update_status(scenario_id: int,
                  payload: StatusUpdateRequest,
                  user=Depends(current_user)) -> Dict[str, Any]:
    """Flip a scenario between PENDING / ACCEPTED / REJECTED. EDITOR+ in the
    scenario's own env."""
    if is_demo():
        return demo.ai_update_status(scenario_id, payload.status)
    try:
        sc = svc.get_scenario(scenario_id)
        if not sc:
            raise HTTPException(404, detail=f"scenario {scenario_id} not found")
        assert_env_access(user, sc.get("env"), min_role="EDITOR")
        ok = svc.update_scenario_status(scenario_id, payload.status, user["email"])
        if not ok:
            raise HTTPException(404, detail=f"scenario {scenario_id} not found")
        return {"ok": True, "id": scenario_id, "status": payload.status.upper()}
    except HTTPException:
        raise
    except ValueError as ve:
        raise HTTPException(400, detail=str(ve)) from ve
    except Exception as exc:                                     # noqa: BLE001
        log.exception("update_status failed")
        raise HTTPException(500, detail=f"update-status failed: {exc}") from exc
