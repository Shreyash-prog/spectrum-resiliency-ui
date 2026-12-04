"""
ETL load plan from the attached documents (mapping workbook, DDL, blueprint).

A developer uploads the project folder and asks "give me the SQL to load the final table". The engine assembles,
deterministically, what the documents already say:

  objects   every object the SQL scripts create or load (views, staging tables, the final table), with the
            statement that defines it, its sources (sql_lineage), and whether it belongs to the project
            (same schema family as the final table / stage naming) or is an upstream source
  order     a dependency order: a step can run when every project object it reads already has a step
  steps     per object: action (create view / create table / truncate+load / insert), load type from the
            "table level rules" sheet when it names the object (truncate load, incremental, history), the
            job-control parameter markers found in its SQL, the DDL columns when the DDL defines it
  final     the target table(s) from the DDL (columns, PK) and the insert that loads them
  mermaid   a flow diagram sources -> stages -> final -> consumers

Everything is a *plan* and text: nothing is executed. validate_sql dry-runs SELECT bodies read-only on request.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import docmodel, documents, sqlintel

JOB_CONTROL = re.compile(r"(USE_JOB_CONTROL_DATE_PARAMETER|job_control|\$\$[A-Z_]+|:p_[a-z_]+|&&?[A-Za-z_]+)", re.I)
DESIGN_TITLE = re.compile(r"(solution design|design overview|data flow|informatica|environment|run time|job control|load strateg|schedul|database objects|architecture)", re.I)
STAGE_HINT = re.compile(r"(_stg|_stage|_tmp|_temp|_wrk|_work|_vw$|_view$)", re.I)


def build(user_id: int, conversation_id: int, doc_ids: Optional[List[int]] = None, full: bool = False) -> Dict[str, Any]:
    """full=True also returns the column-mapping rows, object rows and design notes (used by the Informatica spec)."""
    docs = documents.list_for_conversation(conversation_id, user_id)
    if doc_ids:
        docs = [d for d in docs if int(d["doc_id"]) in set(doc_ids)]
    if not docs:
        return {"error": "No documents attached to this conversation"}
    statements: List[Dict[str, Any]] = []
    ddl_tables: List[Dict[str, Any]] = []
    rules: List[Dict[str, Any]] = []
    dq_rules: List[Dict[str, Any]] = []
    logic_notes: List[Dict[str, Any]] = []
    informatica_refs: List[Dict[str, Any]] = []
    mapping_rows: List[Dict[str, Any]] = []
    object_rows: List[Dict[str, Any]] = []
    design_notes: List[Dict[str, Any]] = []
    sources_seen: List[str] = []
    for d in docs:
        row = documents.get_doc(int(d["doc_id"]), user_id)
        if not row:
            continue
        path = Path(str(row["storage_path"]))
        model = docmodel.load(path)
        if not model:
            continue
        # SQL statements with full text
        code_parts = {p["id"]: p for p in model["parts"] if p["kind"] == "code"}
        for pid, part in code_parts.items():
            text = docmodel.part_text(path, pid) or ""
            pieces = docmodel.split_statements(text)
            for i, raw in enumerate(pieces):
                stmt = raw.strip()
                kind, target = docmodel.classify_sql(docmodel._strip_comments(stmt))
                if kind in ("comment", "grant", "other") and not re.search(r"\bselect\b", stmt, re.I):
                    continue
                if kind == "create_table" and re.search(r"\bas\s*\(?\s*select\b", docmodel._strip_comments(stmt), re.I):
                    kind = "create_table_as"
                lin = sqlintel.lineage(stmt) if kind not in ("drop_table", "drop_view", "truncate", "comment", "alter_table") else {"sources": [], "joins": [], "filters": [], "risk_flags": []}
                statements.append({"doc_id": int(d["doc_id"]), "file_name": d["file_name"], "part_id": pid, "part_title": part["title"], "n": i + 1,
                                   "kind": kind, "target": (target or "").lower() or None, "sources": lin.get("sources", []),
                                   "joins": len(lin.get("joins", [])), "risk_flags": lin.get("risk_flags", []),
                                   "job_control_markers": sorted({m.group(1) for m in JOB_CONTROL.finditer(stmt)})[:8],
                                   "chars": len(stmt), "head": re.sub(r"\s+", " ", docmodel._strip_comments(stmt).strip()[:120])})
                if kind == "create_table" and not re.search(r"\bas\s*\(?\s*select\b", stmt, re.I):
                    for t in docmodel.parse_ddl(stmt):
                        t["doc_id"] = int(d["doc_id"]); t["part_id"] = pid; t["n"] = i + 1
                        pm = re.search(r"partition\s+by\s+(range|list|hash|interval)?\s*\(([^)]*)\)(\s*interval\s*\([^)]*\))?", docmodel._strip_comments(stmt), re.I)
                        t["partition_by"] = (f"{(pm.group(1) or '').upper()} ({pm.group(2).strip()}){pm.group(3) or ''}".strip() if pm else None)
                        t["tablespace"] = (lambda tm: tm.group(1) if tm else None)(re.search(r"\btablespace\s+(\w+)", stmt, re.I))
                        ddl_tables.append(t)
        for part in model["parts"]:
            if part["kind"] == "text" and DESIGN_TITLE.search(part.get("title") or "") and (part.get("chars") or 0) > 80:
                txt = (docmodel.part_text(path, part["id"]) or "").strip()
                if txt:
                    design_notes.append({"doc_id": int(d["doc_id"]), "part_id": part["id"], "title": part["title"], "text": txt[:1800]})
        # knowledge sheets: table-level rules, data-quality checks, SQL logic notes, Informatica references, column mappings
        for part in model["parts"]:
            if part["kind"] != "table":
                continue
            kind_ = _classify_sheet([str(c) for c in part.get("columns", [])])
            if not kind_:
                continue
            tbl = docmodel.part_table(path, part["id"]) or {"columns": [], "rows": []}
            bucket = {"rules": rules, "dq": dq_rules, "logic": logic_notes, "informatica": informatica_refs, "mapping": mapping_rows, "objects": object_rows}[kind_]
            carry: Dict[str, str] = {}
            for r in tbl["rows"][:400]:
                rec = {str(c): ("" if v is None else str(v)) for c, v in zip(tbl["columns"], r)}
                if kind_ == "logic":           # merged cells: the object name is only on the first row of a group
                    for k in list(rec)[:3]:
                        if rec[k]:
                            carry[k] = rec[k]
                        elif k in carry:
                            rec[k] = carry[k]
                if not any(v.strip() for v in rec.values()):
                    continue
                bucket.append({"doc_id": int(d["doc_id"]), "part_id": part["id"], "sheet": part["title"], **rec})
    if not statements and not ddl_tables:
        return {"error": "The documents contain no SQL statements or DDL to plan from", "documents": [d["file_name"] for d in docs]}

    # ---- objects ----
    objects: Dict[str, Dict[str, Any]] = {}

    def obj(name: str) -> Dict[str, Any]:
        return objects.setdefault(name, {"name": name, "defined_by": [], "loaded_by": [], "dropped_by": [], "sources": [], "project": False, "ddl": None})
    for st in statements:
        t = st["target"]
        if st["kind"] in ("create_view", "create_table_as", "create_table") and t:
            o = obj(t); o["defined_by"].append(st); o["project"] = True
            for src in st["sources"]:
                if src not in o["sources"]:
                    o["sources"].append(src)
        elif st["kind"] in ("insert", "merge") and t:
            o = obj(t); o["loaded_by"].append(st); o["project"] = True
            for src in st["sources"]:
                if src not in o["sources"]:
                    o["sources"].append(src)
        elif st["kind"] in ("drop_table", "drop_view", "truncate") and t:
            obj(t)["dropped_by"].append(st)
    for t in ddl_tables:
        o = obj(t["table"]); o["ddl"] = t; o["project"] = True
    final_names = [t["table"] for t in ddl_tables] or [n for n, o in objects.items() if o["loaded_by"] and not STAGE_HINT.search(n)]
    # the same logical table may appear under two schemas (charter_sb.x in dev scripts, charter.x in the DDL)
    alias: Dict[str, str] = {}
    by_bare: Dict[str, List[str]] = {}
    for n in objects:
        by_bare.setdefault(n.split(".")[-1], []).append(n)
    for bare, names in by_bare.items():
        if len(names) > 1:
            canon = next((n for n in names if n in final_names), sorted(names)[0])
            for n in names:
                if n != canon:
                    alias[n] = canon
    for n, canon in alias.items():
        src, dst = objects[n], objects[canon]
        for k in ("defined_by", "loaded_by", "dropped_by"):
            dst[k] += src[k]
        for s_ in src["sources"]:
            if s_ not in dst["sources"]:
                dst["sources"].append(s_)
        dst["project"] = dst["project"] or src["project"]
        dst["ddl"] = dst["ddl"] or src["ddl"]
        dst.setdefault("also_known_as", []).append(n)
        del objects[n]
    for o in objects.values():
        o["sources"] = [alias.get(s_, s_) for s_ in o["sources"] if alias.get(s_, s_) != o["name"]]
        o["kind"] = ("view" if any(st["kind"] == "create_view" for st in o["defined_by"]) else
                     "final_table" if o["name"] in final_names or alias.get(o["name"]) in final_names else
                     "stage_table" if o["project"] else "source")
    project = {n: o for n, o in objects.items() if o["project"]}
    external = sorted({s_ for o in project.values() for s_ in o["sources"] if s_ not in project})

    # ---- nodes: a final table that is both created (DDL) and loaded (insert/merge) becomes two steps, so that a
    # final-stage view which reads the final table (differential load) can sit between "create" and "load" ----
    nodes: Dict[str, Dict[str, Any]] = {}
    for n, o in project.items():
        if o["kind"] == "final_table" and o["loaded_by"] and (o["ddl"] or any(st["kind"] == "create_table" for st in o["defined_by"])):
            nodes[n] = {"object": n, "stage": "create", "sources": [], "obj": o}
            nodes[n + " (load)"] = {"object": n, "stage": "load", "sources": [n] + [s_ for s_ in o["sources"] if s_ in project], "obj": o}
        else:
            nodes[n] = {"object": n, "stage": None, "sources": [s_ for s_ in o["sources"] if s_ in project], "obj": o}

    # ---- order (Kahn) ----
    remaining = dict(nodes)
    order: List[str] = []
    cycles: List[str] = []
    while remaining:
        ready = [k for k, nd in remaining.items() if all((s_ not in remaining) for s_ in nd["sources"])]
        if not ready:
            pick = min(remaining, key=lambda k: len(remaining[k]["sources"]))   # break a cycle
            cycles.append(pick)
            ready = [pick]
        ready.sort(key=lambda k: (nodes[k]["stage"] == "load", nodes[k]["obj"]["kind"] == "final_table", k))
        for k in ready:
            order.append(k); remaining.pop(k)

    # ---- steps ----
    steps: List[Dict[str, Any]] = []
    for i, key in enumerate(order, start=1):
        nd = nodes[key]; o = nd["obj"]; n = nd["object"]
        matched_rules = _matching(n, rules)
        actions: List[Dict[str, Any]] = []
        if nd["stage"] != "load":
            for st in o["dropped_by"]:
                actions.append({"action": st["kind"].replace("_", " "), "ref": _ref(st)})
            for st in o["defined_by"]:
                actions.append({"action": st["kind"].replace("_", " "), "ref": _ref(st), "sources": st["sources"], "job_control_markers": st["job_control_markers"], "risk_flags": st["risk_flags"]})
        if nd["stage"] != "create":
            for st in o["loaded_by"]:
                actions.append({"action": st["kind"], "ref": _ref(st), "sources": st["sources"], "job_control_markers": st["job_control_markers"], "risk_flags": st["risk_flags"]})
        load_type = "create table (DDL)" if nd["stage"] == "create" else _load_type(matched_rules, o)
        reads_external = [] if nd["stage"] == "create" else [s_ for s_ in o["sources"] if s_ not in project]
        steps.append({"step": i, "object": n, "stage": nd["stage"], "kind": o["kind"], "also_known_as": o.get("also_known_as", []), "load_type": load_type,
                      "script_pattern": _script_pattern(actions),
                      "depends_on": list(nd["sources"]), "reads_external": reads_external,
                      "actions": actions, "rules": matched_rules[:8], "rule": (matched_rules[0] if matched_rules else None),
                      "dq_checks": _matching(n, dq_rules)[:8], "logic_notes": _logic_for(n, logic_notes)[:12],
                      "object_row": (_matching(n, object_rows, exact=True) or [None])[0],
                      "ddl_columns": (o["ddl"] or {}).get("column_count"), "primary_key": (o["ddl"] or {}).get("primary_key"),
                      "validation": _validation_hint(o, load_type, nd["stage"])})
    final = [{"table": t["table"], "columns": t["column_count"], "primary_key": t["primary_key"], "partition_by": t.get("partition_by"),
              "not_null_columns": [c["name"] for c in t["columns"] if not c.get("nullable", True)][:40],
              "comment": (t.get("comment") or "")[:300]} for t in ddl_tables]
    return {"documents": [{"doc_id": int(d["doc_id"]), "file_name": d["file_name"]} for d in docs],
            "final_tables": final, "external_sources": external, "steps": steps, "rules": rules[:40],
            "dq_rules": dq_rules[:40], "informatica_refs": _summarize_informatica(informatica_refs),
            "mapping_rows": len(mapping_rows), "statements": len(statements), "cycles_broken": cycles,
            "mermaid": _mermaid(steps, external),
            **({"column_map": mapping_rows, "object_rows": object_rows, "design_notes": design_notes, "logic_notes": logic_notes, "ddl": ddl_tables} if full else {}),
            "usage": "etl_step(step) returns a step's full SQL (job-control markers listed) and validates its SELECT body read-only; "
                     "informatica_spec(step or 0) writes the mapping/session/workflow specification; create_file(kind='sql', "
                     "content={\"queries\": [...]}) packages the DDL and load SQL in order. Nothing here is executed."}


SHEET_KINDS = (
    ("dq", lambda c: any("data quality" in x or "rule type" in x for x in c) and any("rule" in x for x in c)),
    ("informatica", lambda c: any("informatica" in x or x.strip() in ("mapping", "mapping name") for x in c) and any("transformation" in x or "logic" in x for x in c)),
    ("objects", lambda c: any("object name" in x or x.strip() in ("table name", "object") for x in c) and any("load type" in x or "update type" in x for x in c) and not any("rule" in x for x in c)),
    ("rules", lambda c: any("rule" in x for x in c) and any("task" in x or "load" in x or "logic" in x for x in c)),
    ("logic", lambda c: any("description" in x for x in c) and any("cte" in x or "explained" in x for x in c)),
    ("mapping", lambda c: any(x.strip() in ("column name", "target column", "column") for x in c) and any("rule" in x or "transformation" in x or "derivation" in x or "source column" in x for x in c)),
)


def _classify_sheet(columns: List[str]) -> Optional[str]:
    cols = [c.lower().replace("\n", " ") for c in columns]
    for kind, test in SHEET_KINDS:
        if test(cols):
            return kind
    return None


def _name_variants(name: str) -> List[str]:
    bare = name.split(".")[-1].lower()
    out = [bare]
    if bare.endswith("_vw"):
        out.append(bare[:-3])
    if bare.endswith("_view"):
        out.append(bare[:-5])
    return out


def _mentions(name: str, blob: str, exact: bool = False) -> bool:
    blob = blob.lower()
    variants = _name_variants(name)[:1] if exact else _name_variants(name)
    return any(re.search(r"(?<![a-z0-9_])" + re.escape(v) + r"(?![a-z0-9_])", blob) for v in variants)


def _matching(name: str, rows: List[Dict[str, Any]], exact: bool = False) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        blob = " ".join(str(v) for k, v in r.items() if k not in ("doc_id", "part_id"))
        if _mentions(name, blob, exact):
            out.append({k: (v[:600] if isinstance(v, str) else v) for k, v in r.items() if v not in ("", None)})
    return out


def _logic_for(name: str, notes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Rows of the 'SQL logic' sheet that belong to this object (first column names it; merged rows carried)."""
    out = []
    for r in notes:
        first = next((v for k, v in r.items() if k not in ("doc_id", "part_id", "sheet") and isinstance(v, str)), "")
        if _mentions(name, first):
            out.append({k: (v[:1200] if isinstance(v, str) else v) for k, v in r.items() if v not in ("", None) and k not in ("doc_id", "part_id")})
    return out


def _script_pattern(actions: List[Dict[str, Any]]) -> str:
    kinds = [a["action"] for a in actions]
    return " + ".join(kinds) if kinds else "no SQL in the documents"


def _summarize_informatica(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Existing Informatica objects the documents point at (folder/mapping, transformation): reuse candidates."""
    if not rows:
        return {"rows": 0}
    key_map = next((k for k in rows[0] if "informatica" in k.lower() or k.lower().strip() in ("mapping", "mapping name")), None)
    key_tr = next((k for k in rows[0] if "transformation" in k.lower()), None)
    maps: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        m = (r.get(key_map) or "").strip() if key_map else ""
        if not m or m.upper() in ("N/A", "NA", "NONE", "-"):
            continue
        e = maps.setdefault(m, {"mapping": m, "transformations": [], "rows": 0})
        e["rows"] += 1
        t = (r.get(key_tr) or "").strip() if key_tr else ""
        if t and t not in e["transformations"]:
            e["transformations"].append(t)
    return {"rows": len(rows), "sheet": rows[0].get("sheet"), "mappings": list(maps.values())[:20]}


def _ref(st: Dict[str, Any]) -> Dict[str, Any]:
    return {"doc_id": st["doc_id"], "part_id": st["part_id"], "n": st["n"], "part_title": st["part_title"], "chars": st["chars"]}


def _load_type(rules: List[Dict[str, Any]], o: Dict[str, Any]) -> str:
    blob = " ".join(str(v) for r in (rules or []) for v in r.values()).lower()
    if o["kind"] == "view":
        return "view (no load)"
    if o["kind"] == "final_table":
        if any(st["kind"] == "merge" for st in o["loaded_by"]):
            return "merge (upsert)"
        if "incremental" in blob or "differential" in blob or o["loaded_by"]:
            return "incremental insert (new keys only)"
        return "insert"
    if "truncate" in blob:
        return "truncate and load"
    if o["dropped_by"] and o["defined_by"]:
        return "drop and recreate"
    if "incremental" in blob:
        return "incremental insert"
    return "insert"


def _validation_hint(o: Dict[str, Any], load_type: str, stage: Optional[str] = None) -> List[str]:
    if stage == "create":
        return ["object exists with the DDL column count and data types", "primary key / partitioning as in the DDL",
                "grants to the loading user (INSERT) and the readers (SELECT)"]
    hints = ["row count after load > 0 (or = 0 explained by the job-control window)"]
    if o["kind"] == "final_table":
        hints += ["no duplicates on the primary key", "new rows = rows in the final-stage view not already present",
                  "mandatory columns not null", "partition/time_key within the expected window"]
    elif o["kind"] == "stage_table":
        hints += ["count by job-control date matches the source window", "keys resolve (no -1/-2 beyond the agreed share)"]
    return hints


def _mermaid(steps: List[Dict[str, Any]], external: List[str]) -> str:
    def nid(n: str) -> str:
        return re.sub(r"[^A-Za-z0-9_]", "_", n)
    lines = ["flowchart LR"]
    lines.append("  subgraph Sources")
    for e in external[:30]:
        lines.append(f"    {nid(e)}[({e})]")
    lines.append("  end")
    def key(s: Dict[str, Any]) -> str:
        return s["object"] + (" (load)" if s.get("stage") == "load" else "")
    lines.append("  subgraph Project")
    for s in steps:
        shape = "[[%s]]" if s["kind"] == "final_table" else ("{{%s}}" if s["kind"] == "view" else "[%s]")
        label = f"{s['step']}. {s['object']}" + (f" ({s['stage']})" if s.get("stage") else "")
        lines.append(f"    {nid(key(s))}" + (shape % label))
    lines.append("  end")
    for s in steps:
        for src in s["reads_external"][:12]:
            lines.append(f"  {nid(src)} --> {nid(key(s))}")
        for dep in s["depends_on"]:
            lines.append(f"  {nid(dep)} --> {nid(key(s))}")
    return "\n".join(lines)


def step_sql(user_id: int, conversation_id: int, plan: Dict[str, Any], step_no: int) -> Dict[str, Any]:
    st = next((s for s in plan.get("steps", []) if s["step"] == int(step_no)), None)
    if not st:
        return {"error": f"No step {step_no}; steps 1..{len(plan.get('steps', []))}"}
    out = {"step": st["step"], "object": st["object"], "kind": st["kind"], "load_type": st["load_type"], "statements": []}
    for a in st["actions"]:
        ref = a["ref"]
        text = documents.read_part(ref["doc_id"], user_id, ref["part_id"], 0, 400000).get("text", "")
        pieces = docmodel.split_statements(text)
        idx = ref["n"] - 1
        sql = pieces[idx].strip() if 0 <= idx < len(pieces) else ""
        out["statements"].append({"action": a["action"], "source": f"doc {ref['doc_id']} / {ref['part_title']} / statement {ref['n']}",
                                  "job_control_markers": a.get("job_control_markers", []), "risk_flags": a.get("risk_flags", []), "sql": sql})
    return out


def select_body(sql: str) -> Optional[str]:
    """The SELECT inside CREATE VIEW ... AS / CREATE TABLE ... AS / INSERT ... SELECT, for read-only validation."""
    s = docmodel._strip_comments(sql).strip().rstrip(";")
    m = re.search(r"\bas\s*\(?\s*(with\b|select\b)", s, re.I)
    if re.match(r"\s*create\s+", s, re.I) and m:
        body = s[m.start(1):]
        return body[:-1] if body.endswith(")") and body.count("(") < body.count(")") else body
    m2 = re.search(r"\binsert\s+into\s+[\w$.]+\s*(\([^)]*\))?\s*(with\b|select\b)", s, re.I | re.S)
    if m2:
        return s[m2.start(2):]
    if re.match(r"\s*(with|select)\b", s, re.I):
        return s
    return None
