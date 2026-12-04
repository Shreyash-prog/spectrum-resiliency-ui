"""
Run orchestration: the budget and the plan of work for one question, derived from the intake brief.

Why: an open-ended agent will happily spend 60 tool calls describing tables before writing a query. The
orchestrator gives every run a profile (effort, turn cap, time budget) and a phase plan with per-phase tool
budgets. The plan is written into the brief so Claude knows the shape of the work; the same budget is handed to
the MCP server (DAA_BUDGET), which counts tool calls by phase and, when a phase overruns, appends a short note to
tool results ("discovery budget used: move on with what you have") -- the one lever that steers a run from
inside without interrupting it. Runs also report where the budget went (the done event), so usage can be tuned.

Nothing here changes what the tools may do: the guard stays SELECT-only.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Optional

# tool -> phase
PHASE_OF = {
    "list_tables": "discover", "describe_table": "discover", "sample_values": "discover", "search_schema": "discover",
    "related_tables": "discover", "search_past_queries": "discover", "check_objects": "discover",
    "discover": "discover", "join_path": "discover", "table_freshness": "discover", "find_values": "discover", "recall": "discover",
    "list_documents": "documents", "document_outline": "documents", "read_document": "documents", "read_part": "documents",
    "search_documents": "documents", "document_sql": "documents", "view_image": "documents", "load_table_part": "documents",
    "etl_plan": "documents", "etl_step": "documents", "informatica_spec": "documents",
    "run_query": "query", "extract": "query", "validate_sql": "query",
    "analyze": "analyze", "dataset_rows": "analyze", "list_datasets": "analyze", "delete_dataset": "analyze", "sql_lineage": "analyze",
    "render_chart": "deliver", "render_diagram": "deliver", "erd_diagram": "deliver", "recommend_visuals": "deliver",
    "create_file": "deliver", "create_image": "deliver", "plan_report": "deliver", "write_section": "deliver", "add_section": "deliver",
    "add_table": "deliver", "add_chart": "deliver", "add_diagram": "deliver", "add_code": "deliver", "add_kpis": "deliver",
    "cite": "deliver", "get_report": "deliver", "remove_block": "deliver", "build_report": "deliver",
    "ask_user": "other",
    "profile_table": "query", "detect_anomalies": "analyze", "compare_distributions": "analyze",
    "list_charts": "deliver", "list_files": "deliver", "file_info": "deliver", "image_info": "deliver", "image_transform": "deliver", "render_html_visual": "deliver",
    "set_report_theme": "deliver", "add_image": "deliver", "restyle_block": "deliver",
    "dashboard_questions": "deliver", "propose_dashboard": "deliver", "plan_dashboard": "deliver", "update_dashboard": "deliver", "replace_dashboard": "deliver",
    "get_dashboard": "deliver", "list_dashboards": "deliver", "build_dashboard": "deliver", "dashboard_brand": "deliver", "dashboard_feedback": "deliver",
    "document_questions": "deliver", "document_structure_from": "documents", "propose_document": "deliver", "plan_document": "deliver", "update_document": "deliver",
    "get_document": "deliver", "build_document": "deliver", "visual_plan": "deliver", "build_visual": "deliver", "update_visual": "deliver", "get_visual": "deliver", "list_visuals": "deliver",
    "document_feedback": "deliver", "curate": "other",
    "remember": "other", "forget": "other", "pin_dataset": "other", "recall_conversations": "other", "correct": "other",   # v7.1 memory engine
    "critique": "other",                                                                                                   # v7.2 critique layer
    "save_skill": "other", "list_skills": "other",                                                                         # v7.3 skills
}

# profile: effort, max turns, time budget (minutes), phase budgets (tool calls), guidance
PROFILES: Dict[str, Dict[str, Any]] = {
    "lookup":        {"effort": "medium", "max_turns": 60,  "minutes": 15,  "phases": {"discover": 10, "query": 8, "analyze": 4, "deliver": 4},
                      "guidance": "Answer directly: find the table, run one or two queries, state the number and how you got it."},
    "analysis":      {"effort": "high",   "max_turns": 140, "minutes": 45,  "phases": {"discover": 14, "query": 10, "analyze": 16, "deliver": 8},
                      "guidance": "Extract once at the right grain, derive the breakdowns locally, present 1-3 visuals and the finding."},
    "visualize":     {"effort": "high",   "max_turns": 120, "minutes": 40,  "phases": {"discover": 12, "query": 8, "analyze": 12, "deliver": 14},
                      "guidance": "Shape the data first (extract/analyze), then visual_plan -> build_visual: native when a render_chart type says it, a D3 template (waterfall, bullet, "
                                  "calendar, bump, slope, dumbbell, network, chord, gantt ...) when it does not, custom scripting only when neither can; feedback is update_visual."},
    "file":          {"effort": "high",   "max_turns": 140, "minutes": 45,  "phases": {"discover": 12, "query": 10, "analyze": 12, "deliver": 10},
                      "guidance": "Build datasets, then the requested files only; no intermediate files."},
    "report":        {"effort": "high",   "max_turns": 240, "minutes": 100, "phases": {"discover": 16, "documents": 20, "query": 12, "analyze": 20, "deliver": 50},
                      "guidance": "Document Studio: data first, then document_questions -> ask_user once -> propose_document -> plan_document; write EVERY section against its brief; "
                                  "build_document once; later feedback is update_document + build_document (new version), never a new plan."},
    "change_impact": {"effort": "high",   "max_turns": 260, "minutes": 120, "phases": {"documents": 40, "discover": 20, "query": 14, "analyze": 20, "deliver": 30},
                      "guidance": "Read the version/revision parts first, then only the SQL stages the change touches; measure in the database where objects are visible; deliver the impact matrix, diagram and risks."},
    "sql_review":    {"effort": "high",   "max_turns": 240, "minutes": 120, "phases": {"documents": 40, "discover": 16, "query": 16, "analyze": 16, "deliver": 20},
                      "guidance": "Review rule by rule against definitions; probe with small read-only SELECTs where possible; findings table with severity and evidence."},
    "qa_sql":        {"effort": "high",   "max_turns": 240, "minutes": 120, "phases": {"documents": 30, "discover": 16, "query": 40, "analyze": 10, "deliver": 20},
                      "guidance": "One check per rule/CR, validated read-only; deliver the SQL file and the check matrix."},
    "etl_build":     {"effort": "high",   "max_turns": 300, "minutes": 150, "phases": {"documents": 50, "discover": 20, "query": 24, "analyze": 12, "deliver": 40},
                      "guidance": "Start from etl_plan; walk the steps in dependency order; validate every SELECT body read-only; deliver DDL + load SQL + Informatica spec + lineage."},
    "profile":       {"effort": "high",   "max_turns": 180, "minutes": 75,  "phases": {"discover": 12, "query": 30, "analyze": 30, "deliver": 16},
                      "guidance": "profile_table first (one call does the exploration); then verify the top findings with drill-down queries, explain them "
                                  "(calendar, load schedule, documents, business), ask the user only what cannot be checked; deliver the volume chart, the null heatmap, the findings table."},
    "dashboard":     {"effort": "high",   "max_turns": 160, "minutes": 60,  "phases": {"documents": 8, "discover": 14, "query": 12, "analyze": 14, "deliver": 30},
                      "guidance": "Extract one dataset per subject at the grain the panels need; dashboard_questions then ask_user ONCE (max_questions=5) before any build; "
                                  "propose -> plan -> fix handoff issues -> build once; every later message with feedback is dashboard_feedback (+ update_dashboard for what it could not map) + build_dashboard, not a new plan."},
    "restyle":       {"effort": "medium", "max_turns": 70,  "minutes": 25,  "phases": {"documents": 6, "discover": 4, "query": 4, "analyze": 6, "deliver": 24},
                      "guidance": "The target is resolved in the brief (report_id / dashboard_id / visual_id / chart ref): get it, apply exactly the requested change through "
                                  "document_feedback / dashboard_feedback / update_visual / render_chart (keep the data, the title and everything not mentioned), rebuild once, "
                                  "and say what changed. No new queries unless the data itself must change."},
    "lineage":       {"effort": "medium", "max_turns": 100, "minutes": 35,  "phases": {"documents": 16, "discover": 24, "query": 8, "analyze": 6, "deliver": 8},
                      "guidance": "Walk the lineage one level at a time from the object named; evidence for every edge; stop at what is not visible here; deliver the diagram and the edge table."},
    "sql_write":     {"effort": "medium", "max_turns": 70,  "minutes": 25,  "phases": {"discover": 12, "query": 8, "analyze": 2, "deliver": 4},
                      "guidance": "Exact names from describe_table, write the query, validate it read-only, run it with a small limit, show the sample; the SQL in a code block."},
    "explain":       {"effort": "medium", "max_turns": 80,  "minutes": 30,  "phases": {"documents": 24, "discover": 10, "query": 6, "analyze": 6, "deliver": 6},
                      "guidance": "Read what is needed to explain, cite it, keep the answer tight."},
    "compare":       {"effort": "high",   "max_turns": 160, "minutes": 60,  "phases": {"documents": 20, "discover": 14, "query": 14, "analyze": 20, "deliver": 10},
                      "guidance": "Bring both sides to the same grain, diff them locally, show the differences first."},
}
PRIORITY = ["etl_build", "change_impact", "sql_review", "qa_sql", "dashboard", "profile", "report", "compare", "lineage", "analysis", "file", "visualize", "sql_write", "restyle", "explain", "lookup"]


def plan(brief: Dict[str, Any], settings: Any) -> Dict[str, Any]:
    """Pick the profile for the brief; combine phases when several task types apply; cap by settings."""
    types = brief.get("task_types") or ["lookup"]
    primary = next((p for p in PRIORITY if p in types), "analysis")
    u = brief.get("understanding") or {}
    if u.get("primary") in PROFILES and u.get("mode") in ("inferred", "follow_up", "unclear", "ambiguous"):
        primary = u["primary"]                     # a generic request runs under the inferred intent's profile
    req_asks = (brief.get("request") or {}).get("asks") or []
    if req_asks and all(a.get("edit") for a in req_asks):
        primary = "restyle"                        # only changes to existing artifacts: the feedback tools, no new data
    prof = dict(PROFILES[primary])
    phases = dict(prof["phases"])
    for t in types:
        if t in PROFILES and t != primary:
            for ph, n in PROFILES[t]["phases"].items():
                phases[ph] = max(phases.get(ph, 0), n)
    docs = len(brief.get("documents") or [])
    if docs:
        phases["documents"] = max(phases.get("documents", 0), 8 + 6 * docs)
    if brief.get("specificity") == "precise" and primary in ("visualize", "file"):
        phases["discover"] = max(6, phases.get("discover", 0) - 4)
    max_turns = min(int(settings.max_turns_cap), max(prof["max_turns"], sum(phases.values()) + 10))
    minutes = min(int(settings.question_timeout_sec // 60), prof["minutes"])
    out = {"profile": primary, "effort": prof["effort"], "max_turns": max_turns, "time_budget_sec": minutes * 60,
           "phases": phases, "guidance": prof["guidance"]}
    # v6.0: several asks in one message -> the work plan widens the budget and travels to the MCP server (curate())
    req = brief.get("request") or {}
    if req.get("work") and req.get("asks"):
        from .request import planning as _planning
        try:
            if req.get("multi"):
                out = _planning.widen(out, req["work"], settings, PROFILES)
            out["work"] = _planning.compact(req["work"], req["asks"])
        except Exception:  # noqa: BLE001
            pass
    return out


def render_plan(p: Dict[str, Any]) -> str:
    order = ["documents", "discover", "query", "analyze", "deliver"]
    phases = ", ".join(f"{ph} ≤ {p['phases'][ph]} calls" for ph in order if ph in p["phases"])
    return (f"## Plan of work (profile: {p['profile']}, about {p['time_budget_sec'] // 60} minutes, at most {p['max_turns']} tool calls)\n"
            f"Phase budgets: {phases}. {p['guidance']} When a tool result carries a budget note, move to the next phase "
            f"with what you have rather than continuing to explore. Deliver before the time budget ends; a partial, "
            f"well-labelled result beats a timeout.")


# --------------------------------------------------------------------------- #
# In-process budget tracking (used by the MCP server; one process per question)
# --------------------------------------------------------------------------- #

class Budget:
    def __init__(self, spec: Optional[Dict[str, Any]]) -> None:
        self.spec = spec or {}
        self.phases: Dict[str, int] = dict(self.spec.get("phases") or {})
        self.total = int(self.spec.get("max_turns") or 0)
        self.time_budget = int(self.spec.get("time_budget_sec") or 0)
        self.started = time.time()
        self.used: Dict[str, int] = {}
        self.calls = 0
        self._warned: set = set()

    @classmethod
    def from_env(cls) -> "Budget":
        raw = os.environ.get("DAA_BUDGET", "")
        try:
            return cls(json.loads(raw) if raw else None)
        except json.JSONDecodeError:
            return cls(None)

    def note_for(self, tool: str) -> Optional[str]:
        """Count the call; return a short note when a phase or the time budget is overrun (once per threshold)."""
        self.calls += 1
        ph = PHASE_OF.get(tool, "other")
        self.used[ph] = self.used.get(ph, 0) + 1
        notes: List[str] = []
        cap = self.phases.get(ph)
        if cap and self.used[ph] > cap:
            key = f"{ph}:{(self.used[ph] - cap - 1) // max(5, cap)}"     # once at the overrun, then every cap (>= 5) calls
            if key not in self._warned:
                self._warned.add(key)
                notes.append(f"{ph} budget used ({self.used[ph]}/{cap} calls): move on with what you have" +
                             (" (reuse what you learned; prefer analyze over more queries)" if ph in ("discover", "query") else ""))
        if self.time_budget:
            frac = (time.time() - self.started) / self.time_budget
            for mark in (0.6, 0.85):
                if frac >= mark and f"time:{mark}" not in self._warned:
                    self._warned.add(f"time:{mark}")
                    notes.append(f"{int(frac * 100)}% of the time budget is used: " + ("start delivering now" if mark < 0.8 else "finish and answer with what you have"))
        if self.total and self.calls >= int(self.total * 0.8) and "turns" not in self._warned:
            self._warned.add("turns")
            notes.append(f"{self.calls} of at most {self.total} tool calls used: wrap up")
        return "; ".join(notes) if notes else None

    def summary(self) -> Dict[str, Any]:
        return {"calls": self.calls, "by_phase": self.used, "elapsed_sec": round(time.time() - self.started)}
