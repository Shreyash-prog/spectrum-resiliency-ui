"""
Informatica design specification generated from the ETL plan (PowerCenter terms, with the IDMC / Cloud Data
Integration equivalents alongside).

The mapping workbook already holds the logic as Oracle SQL (views, CTAS stages, the final insert). The design keeps
that SQL as the single source of truth and lets Informatica orchestrate and load:

  database objects   views are created by DDL (deployment script); stage and final tables are created by DDL once
  mappings           one mapping per load step: Source Qualifier reads the view (or carries the step's SELECT as a
                     SQL override, with USE_JOB_CONTROL_DATE_PARAMETER rewritten to $$JOB_CONTROL_DT), a
                     pass-through Expression, the relational target
  sessions           truncate-and-load for stages, insert-only for the final table, pushdown optimisation where the
                     source and target share the connection (the engine then issues INSERT ... SELECT, i.e. the
                     same statement as the script)
  workflow           sessions in the plan's dependency order, parallel where independent, job-control start and
                     end, failure notification; IDMC taskflow equivalent
  validation         read-only check SQL per step from the data-quality sheet, the DDL (PK, NOT NULL) and the
                     load type

Everything is text for the developer. Nothing here connects to a database or runs anything.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from . import etlplan

JOB_CONTROL_LINE = re.compile(r"^.*USE_JOB_CONTROL_DATE_PARAMETER.*$", re.I | re.M)


def spec(user_id: int, conversation_id: int, step: int = 0, platform: str = "both", doc_ids: Optional[List[int]] = None,
         plan: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    plan = plan or etlplan.build(user_id, conversation_id, doc_ids, full=True)
    if plan.get("error"):
        return plan
    platform = (platform or "both").lower()
    if platform not in ("powercenter", "idmc", "both"):
        platform = "both"
    project = _project_name(plan)
    names = {s["step"]: _names(project, s) for s in plan["steps"]}
    if step and step > 0:
        st = next((s for s in plan["steps"] if s["step"] == int(step)), None)
        if not st:
            return {"error": f"No step {step}; steps 1..{len(plan['steps'])}"}
        sql = etlplan.step_sql(user_id, conversation_id, plan, int(step))
        md = _step_spec(project, plan, st, names[st["step"]], sql, platform)
        return {"project": project, "step": int(step), "object": st["object"], "stage": st.get("stage"), "names": names[st["step"]],
                "markdown": md, "chars": len(md)}
    md = _project_spec(project, plan, names, platform)
    return {"project": project, "steps": len(plan["steps"]), "names": names, "markdown": md, "chars": len(md),
            "usage": "informatica_spec(step=N) gives the detailed mapping/session specification of one step, with its SQL override."}


# --------------------------------------------------------------------------- naming

def _project_name(plan: Dict[str, Any]) -> str:
    finals = [t["table"].split(".")[-1] for t in plan.get("final_tables") or []]
    if finals:
        return finals[0].upper()
    bares = [s["object"].split(".")[-1] for s in plan["steps"]]
    if not bares:
        return "PROJECT"
    prefix = bares[0]
    for b in bares[1:]:
        while prefix and not b.startswith(prefix):
            prefix = prefix[:-1]
    prefix = re.sub(r"[_0-9]+$", "", prefix)
    return (prefix or bares[0]).upper()


def _short(obj: str, project: str) -> str:
    bare = obj.split(".")[-1].lower()
    p = project.lower()
    if bare.startswith(p + "_"):
        bare = bare[len(p) + 1:]
    elif bare == p:
        bare = "final"
    return bare


def _names(project: str, s: Dict[str, Any]) -> Dict[str, str]:
    short = _short(s["object"], project)
    nn = f"{s['step']:02d}"
    numbered = short if re.match(r"\d", short) else f"{nn}_{short}"      # keep the workbook's own numbering (01_pending_stg)
    if s["kind"] == "view" or s.get("stage") == "create":
        return {"kind": "ddl", "script": f"ddl_{nn}_{short}" + ("_create" if s.get("stage") == "create" else "") + ".sql",
                "idmc": "deployment script (DDL), not an Informatica object"}
    base = f"{project}_{numbered}" + ("_load" if s.get("stage") == "load" else "")
    return {"kind": "mapping", "mapping": f"m_{base}", "session": f"s_m_{base}", "sq": f"SQ_{short}", "exp": f"EXP_{short}",
            "target": f"TGT_{s['object'].split('.')[-1].upper()}", "idmc_mapping": f"m_{base}", "idmc_task": f"mt_{base}"}


def _workflow_name(project: str) -> str:
    return f"wf_{project}"


# --------------------------------------------------------------------------- helpers

def _levels(all_steps: List[Dict[str, Any]], keep: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    """Group the kept steps into parallel levels. Levels are computed over all steps (DDL steps included, since a
    load may depend on a view that depends on another load), then only the kept steps are returned."""
    level: Dict[str, int] = {}
    for s in all_steps:
        key = s["object"] + (" (load)" if s.get("stage") == "load" else "")
        level[key] = 1 + max([level.get(d, 0) for d in s["depends_on"]] or [0])
    keep_keys = {id(s) for s in keep}
    buckets: Dict[int, List[Dict[str, Any]]] = {}
    for s in all_steps:
        if id(s) in keep_keys:
            buckets.setdefault(level[s["object"] + (" (load)" if s.get("stage") == "load" else "")], []).append(s)
    return [buckets[k] for k in sorted(buckets)]


DATE_EXPR = re.compile(r"(trunc\s*\(\s*sysdate\s*\)|\bsysdate\b)", re.I)     # offsets (- 3) stay as written
PARAM = "TO_DATE('$$JOB_CONTROL_DT','YYYY-MM-DD')"


def _rewrite_job_control(sql: str) -> Tuple[str, int]:
    """Bind the documented USE_JOB_CONTROL_DATE_PARAMETER markers to the $$JOB_CONTROL_DT mapping parameter.

    The marker is a comment on the predicate line or just above it; the date expression on that line (or within the
    next three lines) becomes TO_DATE('$$JOB_CONTROL_DT','YYYY-MM-DD'). Returns (sql, replacements)."""
    lines = sql.splitlines()
    n = 0
    i = 0
    while i < len(lines):
        if re.search(r"USE_JOB_CONTROL_DATE_PARAMETER", lines[i], re.I):
            done = False
            for j in range(i, min(i + 4, len(lines))):
                code = re.sub(r"--.*$", "", lines[j])            # never rewrite inside the marker comment itself
                if DATE_EXPR.search(code):
                    new_code = DATE_EXPR.sub(PARAM, code, count=1)
                    comment = lines[j][len(code):]
                    lines[j] = new_code + comment
                    n += 1
                    done = True
                    i = j
                    break
            if not done:
                lines[i] = lines[i] + "  -- TODO: bind to " + PARAM
        i += 1
    return "\n".join(lines), n


META_KEYS = ("doc_id", "part_id", "sheet")


def _val(r: Dict[str, Any], *keys: str) -> str:
    """First non-empty value whose column name contains one of keys (exact name wins), ignoring bookkeeping keys."""
    items = [(k.lower().replace("\n", " ").strip(), v) for k, v in r.items() if k not in META_KEYS and isinstance(v, str) and v.strip()]
    for key in keys:
        for kl, v in items:
            if kl == key:
                return v.strip()
    for key in keys:
        for kl, v in items:
            if key in kl:
                return v.strip()
    return ""


def _table(headers: List[str], rows: List[List[Any]]) -> str:
    def cell(v: Any) -> str:
        return re.sub(r"\s*\n\s*", "<br>", str("" if v is None else v)).replace("|", "\\|")
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        out.append("| " + " | ".join(cell(v) for v in r) + " |")
    return "\n".join(out)


def _dep(d: str, s: Dict[str, Any]) -> str:
    return f"`{d}` (create step)" if d == s["object"] else f"`{d}`"


def _pk(plan: Dict[str, Any], obj: str) -> List[str]:
    for t in plan.get("final_tables") or []:
        if t["table"] == obj:
            return t.get("primary_key") or []
    return []


def _not_null(plan: Dict[str, Any], obj: str) -> List[str]:
    for t in plan.get("final_tables") or []:
        if t["table"] == obj:
            return t.get("not_null_columns") or []
    return []


# --------------------------------------------------------------------------- validation SQL (read-only)

def validation_sql(plan: Dict[str, Any], s: Dict[str, Any]) -> List[Dict[str, str]]:
    obj = s["object"]
    checks: List[Dict[str, str]] = []
    if s.get("stage") == "create":
        schema, _, bare = obj.rpartition(".")
        checks.append({"check": "table exists with the DDL column count",
                       "sql": f"SELECT COUNT(*) AS column_count FROM all_tab_columns WHERE owner = UPPER('{schema or 'USER'}') AND table_name = UPPER('{bare}')"})
        checks.append({"check": "constraints and indexes in place",
                       "sql": f"SELECT constraint_name, constraint_type, status FROM all_constraints WHERE owner = UPPER('{schema or 'USER'}') AND table_name = UPPER('{bare}')"})
        return checks
    if s["kind"] == "view":
        checks.append({"check": "view compiles and returns the expected shape (one row)", "sql": f"SELECT * FROM {obj} WHERE ROWNUM <= 1"})
        checks.append({"check": "rows available for the run window", "sql": f"SELECT COUNT(*) AS cnt FROM {obj}"})
        return checks
    checks.append({"check": "row count after load", "sql": f"SELECT COUNT(*) AS cnt FROM {obj}"})
    pk = _pk(plan, obj)
    if pk:
        cols = ", ".join(pk)
        checks.append({"check": "no duplicates on the primary key", "sql": f"SELECT {cols}, COUNT(*) AS n FROM {obj} GROUP BY {cols} HAVING COUNT(*) > 1"})
    for c in _not_null(plan, obj)[:6]:
        checks.append({"check": f"mandatory column {c} populated", "sql": f"SELECT COUNT(*) AS null_cnt FROM {obj} WHERE {c} IS NULL"})
    if s.get("stage") == "load":
        for d in s["depends_on"]:
            if d != obj and d.endswith(("_vw", "_view")):
                checks.append({"check": "differential view is empty after the load (everything new was inserted)", "sql": f"SELECT COUNT(*) AS pending FROM {d}"})
    if s["kind"] == "stage_table":
        for src in s["depends_on"]:
            checks.append({"check": f"stage count equals its source {src}", "sql": f"SELECT (SELECT COUNT(*) FROM {obj}) AS stage_cnt, (SELECT COUNT(*) FROM {src}) AS source_cnt FROM dual"})
    for dq in s.get("dq_checks") or []:
        kind = _val(dq, "rule type", "type")
        logic = _val(dq, "rule logic", "logic")
        cols = _val(dq, "column")
        if kind.lower().startswith("allowed") and cols:
            for c in [x.strip() for x in re.split(r"[\n,]", cols) if x.strip()][:8]:
                checks.append({"check": f"allowed values for {c}", "sql": f"SELECT {c}, COUNT(*) AS n FROM {obj} GROUP BY {c} ORDER BY 2 DESC"})
        elif kind.lower().startswith("exclusion") and logic and len(logic) < 300 and "select" not in logic.lower():
            checks.append({"check": f"exclusion applied: none of ({logic[:80]}) remain", "sql": f"-- verify against the source predicate: rows matching the exclusion must be 0\nSELECT COUNT(*) AS excluded_present FROM {obj} WHERE {logic}"})
        elif kind.lower().startswith("referential") and cols:
            for c in [x.strip() for x in re.split(r"[\n,]", cols) if x.strip()][:8]:
                checks.append({"check": f"key {c} resolves (no unknown/-1 keys beyond the agreed share)", "sql": f"SELECT SUM(CASE WHEN {c} IN (-1, -2, 0) OR {c} IS NULL THEN 1 ELSE 0 END) AS unresolved, COUNT(*) AS total FROM {obj}"})
    return checks[:16]


# --------------------------------------------------------------------------- project specification

def _project_spec(project: str, plan: Dict[str, Any], names: Dict[int, Dict[str, str]], platform: str) -> str:
    steps = plan["steps"]
    pc = platform in ("powercenter", "both")
    idmc = platform in ("idmc", "both")
    L: List[str] = []
    L.append(f"# Informatica design — {project}")
    L.append("")
    L.append("Source documents: " + "; ".join(f"doc {d['doc_id']} `{d['file_name']}`" for d in plan["documents"]))
    L.append("")
    L.append("## 1. Approach")
    L.append("")
    L.append("The mapping workbook already defines the logic as Oracle SQL (staging views, truncate-and-load stage tables, a "
             "differential final-stage view and the insert into the final table). The design keeps that SQL in the database as "
             "the single source of truth and uses Informatica to orchestrate, parameterise and load:")
    L.append("")
    L.append("- **Views stay database objects** (created by the DDL deployment script). Each load mapping reads a view through a "
             "plain Source Qualifier, so a logic change is a view change, not a mapping change.")
    L.append("- **Stage tables are truncate-and-load sessions** (Informatica cannot `CREATE TABLE AS SELECT`; the table is created once "
             "by DDL, then truncated by the session before each load).")
    L.append("- **The final table is an insert-only session** reading the differential view (new keys only), so re-runs are idempotent.")
    L.append("- **Job control**: every `USE_JOB_CONTROL_DATE_PARAMETER` marker in the SQL becomes the mapping parameter "
             "`$$JOB_CONTROL_DT`, resolved from `data_profiler.etl_job_control` at workflow start.")
    if pc:
        L.append("- **Pushdown optimisation (Full)** where source and target share the Oracle connection: the Integration Service then "
                 "issues `INSERT /*+ APPEND */ INTO target SELECT ... FROM view`, the same statement as the script, with no data moving "
                 "through the DTM. Fall back to Normal load when pushdown is not possible (connection differs, unsupported functions).")
    if idmc:
        L.append("- **IDMC**: the same mappings as Cloud Data Integration mappings with *Full pushdown* enabled in the mapping task "
                 "(Oracle→Oracle on one connection), orchestrated by a taskflow; parameters come from an In-Out parameter / parameter file on the Secure Agent.")
    alt = ("Alternative when views may not be created in the target schema: paste each view's SELECT into the Source Qualifier "
           "SQL override of the mapping that loads from it (the override text is provided per step by `informatica_spec(step)`).")
    L.append("- " + alt)
    L.append("")
    L.append("## 2. Database objects to deploy before the first run (DDL, in order)")
    L.append("")
    rows = []
    for s in steps:
        if s["kind"] == "view" or s.get("stage") == "create" or (s["kind"] == "stage_table"):
            how = ("view DDL from the workbook" if s["kind"] == "view" else
                   "CREATE TABLE from the DDL document" if s.get("stage") == "create" else
                   f"one-time `CREATE TABLE {s['object']} AS SELECT * FROM {(s['depends_on'] or ['<view>'])[0]} WHERE 1 = 0` (the session loads it afterwards)")
            rows.append([s["step"], f"`{s['object']}`", s["kind"].replace("_", " "), how, names[s["step"]].get("script", "-")])
    L.append(_table(["step", "object", "type", "how it is created", "script"], rows))
    L.append("")
    L.append("Deploy by DBA / release script. The analysis tool only reads the database; it never creates or loads objects.")
    L.append("")
    L.append("## 3. Lineage and load order")
    L.append("")
    L.append("```mermaid\n" + plan["mermaid"] + "\n```")
    L.append("")
    rows = []
    for s in steps:
        nm = names[s["step"]]
        inf = nm.get("mapping") or ("DDL" if nm["kind"] == "ddl" else "-")
        rows.append([s["step"], f"`{s['object']}`" + (f" ({s['stage']})" if s.get("stage") else ""), s["kind"].replace("_", " "), s["load_type"],
                     inf, ", ".join(_dep(d, s) for d in s["depends_on"]) or "sources only", len(s.get("reads_external") or [])])
    L.append(_table(["step", "object", "type", "load type", "Informatica object", "depends on", "external sources"], rows))
    L.append("")
    if plan.get("external_sources"):
        L.append("External sources read (" + str(len(plan["external_sources"])) + "): " + ", ".join(f"`{e}`" for e in plan["external_sources"][:40]))
        L.append("")
    # workflow
    L.append(f"## 4. Workflow `{_workflow_name(project)}`" + (" / taskflow `tf_" + project + "`" if idmc else ""))
    L.append("")
    load_steps = [s for s in steps if names[s["step"]]["kind"] == "mapping"]
    levels = _levels(steps, load_steps)
    seq: List[str] = [f"`s_cmd_{project}_job_control_start` — reads `data_profiler.etl_job_control`, writes the parameter file with `$$JOB_CONTROL_DT` (and `$$RUN_ID`)"]
    for i, lv in enumerate(levels, start=1):
        if len(lv) == 1:
            seq.append(f"`{names[lv[0]['step']]['session']}`")
        else:
            seq.append("in parallel: " + ", ".join(f"`{names[s['step']]['session']}`" for s in lv) + " — the next link waits for all (link condition `$s.Status = SUCCEEDED` on each)")
    seq.append(f"`s_cmd_{project}_job_control_end` — marks the job-control entry complete (run date, row counts)")
    seq.append(f"`email_{project}_failure` — on any session failure (link `$s.Status = FAILED`), with `%l` log and `%s` session name; the workflow stops, no job-control update")
    for i, item in enumerate(seq, start=1):
        L.append(f"{i}. {item}")
    L.append("")
    L.append("Workflow properties: *Suspend on error* = Yes; *Enable HA recovery* as per standard; schedule after the upstream EDW load "
             "completes (the sources are read through the `pedw_read_only` link, so a run before EDW finishes loads a partial day). "
             "Re-run policy: stage sessions are truncate-and-load and the final load is differential, so the whole workflow can be re-run for the same `$$JOB_CONTROL_DT` safely.")
    if idmc:
        L.append("")
        L.append("IDMC taskflow: **Start → Assignment** (read job-control date into an input field, or a *Data Task* that produces the parameter file) **→ Parallel Paths** "
                 "(one Data Task per independent mapping task) **→ Data Task** (final load) **→ Command Task** (job-control end) with **Decision** steps on `Task.Status`, and a **Notification Task** on failure.")
    L.append("")
    # parameters and connections
    L.append("## 5. Parameters and connections")
    L.append("")
    rows = [["`$$JOB_CONTROL_DT`", "mapping parameter, string `YYYY-MM-DD`", "from `data_profiler.etl_job_control`; replaces every `USE_JOB_CONTROL_DATE_PARAMETER` marker"],
            ["`$$RUN_DT`", "mapping parameter, date", "snapshot date written to `SNAPSHOT_DT` (default `TRUNC(SYSDATE)`)"],
            ["`$DBConnection_SRC`", "relational connection (Oracle)", "EDW source schema / `pedw_read_only` link"],
            ["`$DBConnection_TGT`", "relational connection (Oracle)", "target schema (the documents use `charter_sb` in the scripts and `charter` in the DDL — set per environment)"],
            ["`$PMSessionLogDir`, `$PMBadFileDir`", "service variables", "standard"]]
    L.append(_table(["name", "type", "value / use"], rows))
    L.append("")
    L.append("Parameter file (one per environment):")
    L.append("")
    sess = [names[s["step"]]["session"] for s in load_steps]
    pf = [f"[<FOLDER>.WF:{_workflow_name(project)}]", "$$JOB_CONTROL_DT=2026-01-31", "$$RUN_DT=01/31/2026 00:00:00",
          "$DBConnection_SRC=EDW_RO", "$DBConnection_TGT=CHARTER_DEV", "; session sections only for overrides:"]
    for s_ in sess:
        pf.append(f"[<FOLDER>.WF:{_workflow_name(project)}.ST:{s_}]")
    L.append("```ini\n" + "\n".join(pf) + "\n```")
    L.append("")
    # mapping summaries
    L.append("## 6. Mappings and sessions (summary; details per step with `informatica_spec(step=N)`)")
    L.append("")
    for s in load_steps:
        nm = names[s["step"]]
        L.append(f"### Step {s['step']} — `{nm['mapping']}`" + (f" (`{nm['idmc_task']}`)" if idmc else ""))
        L.append("")
        src = ", ".join(f"`{d}`" for d in s["depends_on"] if d != s["object"]) or ", ".join(f"`{e}`" for e in (s.get("reads_external") or [])[:6])
        L.append(f"- Source: {src or 'see step SQL'} → `{nm['sq']}` → `{nm['exp']}` (pass-through, audit columns) → `{nm['target']}` (`{s['object']}`)")
        L.append(f"- Load: **{s['load_type']}** (scripts: {s.get('script_pattern')})")
        if s.get("object_row"):
            orow = s["object_row"]
            L.append(f"- Blueprint: {_val(orow, 'object type') or 'object'} · load type *{_val(orow, 'load type')}*" + (f" · update type *{_val(orow, 'update type')}*" if _val(orow, 'update type') not in ('', 'NA') else ""))
        rl = [f"rule {_val(r, 'rule #', 'rule#', 'id') or '?'} ({_val(r, 'task')})" for r in (s.get("rules") or [])[:6]]
        if rl:
            L.append("- Table-level rules applied: " + ", ".join(rl))
        jc = sorted({m for a in s["actions"] for m in (a.get("job_control_markers") or [])})
        if jc:
            L.append("- Job-control markers in the SQL: " + ", ".join(f"`{m}`" for m in jc) + " → `$$JOB_CONTROL_DT`")
        rf = sorted({f for a in s["actions"] for f in (a.get("risk_flags") or [])})
        if rf:
            L.append("- Watch: " + "; ".join(rf[:4]))
        L.append("")
    # validation
    L.append("## 7. Validation checkpoints (read-only SQL, after each session)")
    L.append("")
    for s in load_steps:
        L.append(f"**Step {s['step']} `{s['object']}`" + (f" ({s['stage']})" if s.get("stage") else "") + "**")
        L.append("")
        for c in validation_sql(plan, s)[:6]:
            L.append(f"- {c['check']}: `{c['sql'].splitlines()[-1]}`")
        L.append("")
    # reuse
    refs = plan.get("informatica_refs") or {}
    if refs.get("mappings"):
        L.append("## 8. Existing Informatica objects referenced by the documents (reuse candidates)")
        L.append("")
        L.append(_table(["mapping", "transformations", "rows referring to it"], [[f"`{m['mapping']}`", ", ".join(f"`{t}`" for t in m["transformations"][:6]), m["rows"]] for m in refs["mappings"]]))
        L.append("")
        L.append(f"(from sheet *{refs.get('sheet')}*: the documented expressions can be copied from these transformations rather than re-derived.)")
        L.append("")
    # open points
    L.append("## 9. Open points and risks found in the documents")
    L.append("")
    pts = _open_points(plan)
    for p_ in pts:
        L.append(f"- {p_}")
    if not pts:
        L.append("- none detected")
    L.append("")
    L.append("---")
    L.append("Generated from the attached documents. All SQL is for review and deployment by the developer; the analysis tool itself executes only read-only SELECTs when validating.")
    return "\n".join(L)


def _open_points(plan: Dict[str, Any]) -> List[str]:
    pts: List[str] = []
    for t in plan.get("final_tables") or []:
        rules_blob = " ".join(str(v) for r in plan.get("rules") or [] for v in r.values()).lower()
        if "partition" in rules_blob and not t.get("partition_by"):
            pts.append(f"The rules call for partitioning `{t['table']}` (daily, TIME_KEY) but the DDL document has no `PARTITION BY` clause — confirm with the DBA before creating the table.")
        if not t.get("primary_key"):
            pts.append(f"No primary key found in the DDL of `{t['table']}`; the duplicate check relies on the data-quality sheet's key list.")
    aka = {s["object"]: s.get("also_known_as") for s in plan["steps"] if s.get("also_known_as")}
    for obj, names_ in aka.items():
        pts.append(f"`{obj}` appears as {', '.join(f'`{n}`' for n in names_)} in the scripts (sandbox schema) — the target connection decides the schema; do not hard-code it in the SQL override.")
    for s in plan["steps"]:
        for a in s["actions"]:
            for f in a.get("risk_flags") or []:
                if "SELECT *" in f and s["kind"] in ("stage_table", "final_table"):
                    pts.append(f"Step {s['step']} `{s['object']}` loads with `SELECT *` — in Informatica, link ports by name and re-import the source when the view changes.")
                    break
    if plan.get("cycles_broken"):
        pts.append("A dependency cycle was broken at: " + ", ".join(f"`{c}`" for c in plan["cycles_broken"]) + " — confirm the intended order.")
    for s in plan["steps"]:
        if not s["actions"]:
            pts.append(f"Step {s['step']} `{s['object']}` has no SQL in the documents; the mapping must be built from the column mapping sheet.")
    seen: List[str] = []
    for p_ in pts:
        if p_ not in seen:
            seen.append(p_)
    return seen[:12]


# --------------------------------------------------------------------------- step specification

def _step_spec(project: str, plan: Dict[str, Any], s: Dict[str, Any], nm: Dict[str, str], sql: Dict[str, Any], platform: str) -> str:
    pc = platform in ("powercenter", "both")
    idmc = platform in ("idmc", "both")
    L: List[str] = []
    title = f"Step {s['step']} — `{s['object']}`" + (f" ({s['stage']})" if s.get("stage") else "")
    L.append(f"# {project}: {title}")
    L.append("")
    L.append(f"Type: **{s['kind'].replace('_', ' ')}** · load: **{s['load_type']}** · scripts: {s.get('script_pattern')} · depends on: " +
             (", ".join(_dep(d, s) for d in s["depends_on"]) or "external sources only"))
    L.append("")
    if nm["kind"] == "ddl":
        L.append("## Deployment (DDL — not an Informatica object)")
        L.append("")
        L.append(f"Run as part of the release script `{nm['script']}`, before the workflow's first run. " +
                 ("Views are recreated whenever the logic changes; dependent stage loads then pick up the new columns." if s["kind"] == "view" else
                  "Create the table once; grants: INSERT to the Informatica target user, SELECT to the readers."))
        L.append("")
        for st in sql.get("statements", []):
            L.append(f"### {st['action']} — {st['source']}")
            if st.get("job_control_markers"):
                L.append("Job-control markers: " + ", ".join(f"`{m}`" for m in st["job_control_markers"]) + " (left as documented; in a view, the date comes from the loading session's `$$JOB_CONTROL_DT` only when the view SELECT is used as a SQL override instead).")
            if st.get("risk_flags"):
                L.append("Watch: " + "; ".join(st["risk_flags"]))
            L.append("")
            L.append("```sql\n" + st["sql"] + "\n```")
            L.append("")
        if s["kind"] == "view":
            L.append("### Alternative: SQL override instead of a database view")
            L.append("")
            raw = next((st["sql"] for st in sql.get("statements", []) if st["action"] == "create view"), None)
            body = etlplan.select_body(raw) if raw else None
            if body:
                rewritten, n = _rewrite_job_control(raw)
                ov = etlplan.select_body(rewritten) or body
                changed = [ln.strip() for a_, ln in zip(body.splitlines(), ov.splitlines()) if a_ != ln]
                L.append(f"Paste the view's SELECT (above, without `CREATE VIEW ... AS`) into the Source Qualifier of the mapping that reads it; "
                         f"{n} job-control line(s) change to the `$$JOB_CONTROL_DT` parameter:")
                L.append("")
                if changed:
                    L.append("```sql\n" + "\n".join(changed[:12]) + "\n```")
                else:
                    L.append("(no job-control markers in this view)")
                L.append("")
    else:
        L.append(f"## Mapping `{nm['mapping']}`")
        L.append("")
        srcs = [d for d in s["depends_on"] if d != s["object"]] or list((s.get("reads_external") or [])[:8])
        rows = [["Source definition(s)", ", ".join(f"`{x}`" for x in srcs) or "see SQL", "import from the database (view or tables); connection `$DBConnection_SRC`" + (" (same connection as the target for pushdown)" if pc else "")],
                [f"`{nm['sq']}`", "Source Qualifier", "default query when reading a view; otherwise the SQL override below"],
                [f"`{nm['exp']}`", "Expression", "pass-through; `SNAPSHOT_DT = TRUNC($$RUN_DT)` when the view does not supply it; NULL-to-default only where the SQL does not already do it"],
                [f"`{nm['target']}`", "Target definition `" + s["object"] + "`", "relational, Oracle; connection `$DBConnection_TGT`"]]
        lk = [r for r in (s.get("rules") or []) if "lookup" in " ".join(str(v) for v in r.values()).lower()]
        for r in lk[:3]:
            rows.append([f"`LKP_{_short(s['object'], project).upper()}_{(_val(r, 'task') or 'LOOKUP').upper().replace(' ', '_')[:24]}`", "Lookup (documented rule)",
                         (_val(r, "rule") or "")[:160] + " — already implemented inside the view SQL (join with rank/priority); keep it there rather than as an LKP, unless the view is not deployed"])
        L.append(_table(["object", "type", "notes"], rows))
        L.append("")
        # SQL override
        for st in sql.get("statements", []):
            body = etlplan.select_body(st["sql"]) if st["action"] in ("insert", "merge", "create table as", "create view") else None
            if body:
                rewritten, n = _rewrite_job_control(st["sql"])
                ov = etlplan.select_body(rewritten) or body
                L.append(f"### SQL override for `{nm['sq']}` (from {st['source']}; {n} job-control line(s) rewritten)")
                L.append("")
                L.append("Use it when pushdown is not possible or the view is not deployed; with a deployed view the default `SELECT * FROM view` is enough.")
                L.append("")
                L.append("```sql\n" + ov + "\n```")
                L.append("")
            elif st["action"] in ("drop table", "truncate"):
                L.append(f"- The script's `{st['action']}` becomes the session's *Truncate target table option* (not a pre-SQL `DROP`).")
            elif st["action"] == "create table":
                L.append("- The DDL is deployed once (see the create step); the mapping only loads.")
        L.append("")
        # session
        L.append(f"## Session `{nm['session']}`")
        L.append("")
        final = s["kind"] == "final_table"
        rows = [["Treat source rows as", "Insert", "no Update Strategy transformation"],
                ["Target: Insert", "Yes", "Update/Delete unchecked"],
                ["Truncate target table option", "No" if final else "Yes", "the differential view makes the final load idempotent" if final else "replaces the script's DROP/CREATE TABLE AS"],
                ["Target load type", "Normal" if final else "Bulk (if no indexes/constraints on the stage) else Normal", "bulk mode is incompatible with enabled constraints, triggers and recovery"],
                ["Commit type / interval", "Target / 50,000", "tune to the daily volume"],
                ["Pushdown optimization", "Full (source and target on one Oracle connection)" if pc else "n/a", "generates INSERT ... SELECT in the database; set *Allow Temporary View for Pushdown* = Yes if the override uses features that need it"],
                ["$Source / $Target connection value", "`$DBConnection_SRC` / `$DBConnection_TGT`", ""],
                ["Pre-session SQL", "-", "none; job control is handled by the start task"],
                ["Post-session success command", "-", "row-count capture goes to the job-control end task"],
                ["Stop on errors", "1", "fail fast; reject file for the rare bad row"],
                ["Recovery strategy", "Fail task and continue workflow", "re-run the workflow for the same `$$JOB_CONTROL_DT`"],
                ["Parameter file", f"{_workflow_name(project)} parameter file", "`$$JOB_CONTROL_DT`, `$$RUN_DT`, connections"]]
        L.append(_table(["property", "value", "why"], rows))
        L.append("")
        if idmc:
            L.append(f"## IDMC equivalent — mapping `{nm['idmc_mapping']}`, mapping task `{nm['idmc_task']}`")
            L.append("")
            L.append("- Source transformation: object = the view (or *Query* source type with the override above); In-Out parameter `$$JOB_CONTROL_DT` (string) used in the query.")
            L.append("- Target transformation: operation *Insert*; " + ("**Truncate target** = No." if final else "**Truncate target** = Yes.") +
                     " Advanced: *Pre SQL*/*Post SQL* empty; *Update Columns* none.")
            L.append("- Mapping task: **Pushdown Optimization = Full** (both on the same Oracle connection), *Create temporary view* = Yes when needed; parameter file on the Secure Agent "
                     "(`$PMRootDir/param/" + _workflow_name(project) + ".param`) or taskflow input fields.")
            L.append("- Taskflow `tf_" + project + "`: Data Task for this mapping task, placed per the load order; *Decision* on `$temp.DataTaskStatus` for failure routing.")
            L.append("")
    # knowledge from the documents
    if s.get("rules"):
        L.append("## Rules from the mapping workbook that apply")
        L.append("")
        L.append(_table(["rule", "task", "rule text", "logic"], [[_val(r, "rule #", "rule#", "id"), _val(r, "task"), _val(r, "rule")[:300], _val(r, "logic")[:300]] for r in s["rules"][:8]]))
        L.append("")
    if s.get("logic_notes"):
        L.append("## SQL logic notes (CTE by CTE)")
        L.append("")
        for r in s["logic_notes"][:12]:
            expl = _val(r, "explained", "explanation") or _val(r, "logic")
            if expl:
                L.append("- " + expl[:900].replace("\n", " "))
        L.append("")
    if s.get("dq_checks"):
        L.append("## Data-quality rules for this object")
        L.append("")
        L.append(_table(["type", "columns", "logic", "description", "stage"], [[_val(r, "rule type", "type"), _val(r, "column")[:160], _val(r, "rule logic", "logic")[:200], _val(r, "description")[:200], _val(r, "stage")] for r in s["dq_checks"][:8]]))
        L.append("")
    if s["kind"] == "final_table" and plan.get("column_map"):
        bare = s["object"].split(".")[-1].lower()
        rows = []
        for r in plan["column_map"]:
            if _val(r, "table name", "table").lower() in (bare, "") or bare in _val(r, "table name", "table").lower():
                rows.append([_val(r, "column name", "target column", "column"), _val(r, "data type", "type"), _val(r, "null"), _val(r, "transformation rule", "rule", "derivation")[:220],
                             (_val(r, "table/view name", "source table") + " . " + _val(r, "column name_2", "source column")).strip(" .")])
        rows = [r for r in rows if r[0]]
        if rows:
            L.append(f"## Column mapping ({len(rows)} columns from the workbook)")
            L.append("")
            L.append(_table(["target column", "type", "null", "rule / derivation", "source"], rows[:120]))
            L.append("")
    L.append("## Validation after this step (read-only)")
    L.append("")
    for c in validation_sql(plan, s):
        L.append(f"- **{c['check']}**\n\n  ```sql\n  " + c["sql"].replace("\n", "\n  ") + "\n  ```")
    L.append("")
    L.append("Documented checks: " + "; ".join(s.get("validation") or []))
    return "\n".join(L)
