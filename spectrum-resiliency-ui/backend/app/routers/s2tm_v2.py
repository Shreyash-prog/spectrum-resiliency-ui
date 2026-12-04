"""S2TM requirement review and reconciliation (s2tm-v2).

  POST /s2tm/analyze        upload any requirement document -> mapping rows, Python findings, draft reconciliation SQL
  POST /s2tm/glean-prompt   prompt for Claude's review (discrepancies, improvements, logic)
  POST /s2tm/glean-parse    Claude's answer, checked against the document rows
  POST /s2tm/recon          reconciliation SQL from the (edited) rows, schema overrides, DB links, filters, keys
  POST /s2tm/rewrite        apply schema overrides / DB links to SQL someone edited
  POST /s2tm/validate       SQL Validator over every statement (read-only, approved DB links only)
  POST /s2tm/approve        record the reviewer's approval of the exact SQL set
  POST /s2tm/run            run only an approved SQL set (read-only)
  POST /s2tm/report         HTML / PDF / Excel / PowerPoint
"""
from __future__ import annotations

import hashlib
import re
import json
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from ..auth import assert_env_access, current_user
from ..demo import analytics as demo
from ..demo import is_demo
from ..services import glean_prompt, jobs, report_kit, req_doc, s2tm_glean, s2tm_reach, s2tm_verify, sql_validator, state_json, test_report, workbook_lineage
from ..services.field_registry import state_dir
from ..utils.logger import get_logger
from ..platform.http_names import safe_filename as _safe_name  # noqa: E402

router = APIRouter(prefix="/s2tm", tags=["s2tm"])
log = get_logger("s2tm_v2")
_LOCK = threading.Lock()


def _connection_ok(env: str, connection: Optional[str]) -> Optional[List[str]]:
    """The connection must be one an administrator onboarded for the environment. Returns the schemas it exposes, or None for the default connection."""
    from ..resiliency import guarded_sql
    try:
        conn = guarded_sql.resolve_connection(env, connection)
    except guarded_sql.QueryDenied as exc:
        raise HTTPException(400, str(exc)) from exc
    if conn is None:
        conn = next((c for c in guarded_sql.connections_for(env) if c.get("default") and c.get("all_schemas")), None)   # a '*' default connection governs when none is named
    if conn and conn.get("schemas") and (conn.get("all_schemas") or not conn.get("default")):
        return [x.upper() for x in conn["schemas"]]
    return None


def _blocked(schema: str, table: str, allowed: Optional[List[str]]) -> bool:
    from ..services.sql_safety import is_sensitive_table
    return (allowed is not None and schema.upper() not in allowed) or is_sensitive_table(schema, table)


def _start_job(kind: str, user, phases: List[str], work, red_s: float = jobs.RED_S_DEFAULT, meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    try:
        return jobs.start(kind, _me(user), phases, work, red_s, meta).snapshot()
    except jobs.TooManyJobs as exc:
        raise HTTPException(429, str(exc)) from exc


def _me(user) -> str:
    return (user.get("email") or "").strip().lower()


# ------------------------------------------------------------------ catalog
def _catalog(env: str, connection: Optional[str], tables: List[str]) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """{SCHEMA.TABLE: {COLUMN: {type, nullable}}} for the tables that exist."""
    out: Dict[str, Dict[str, Dict[str, Any]]] = {}
    tables = sorted({t for t in tables if t and "." in t and "?" not in t})[:60]
    if is_demo():
        for t in tables:
            sch, tbl = t.split(".", 1)
            known = {str(x.get("table", "")).upper() for x in demo.lt_tables(sch, "")}
            if tbl not in known:                          # demo invents columns for any name; only trust tables it knows
                continue
            md = demo.ai_discover(env, connection, sch, tbl, 5)
            if md.get("columns"):
                out[t] = {c["column_name"]: {"type": c.get("data_type"), "nullable": c.get("nullable", True)} for c in md["columns"]}
        return out
    from ..services.ai_reliability_service import data_connection
    with data_connection(env, connection) as conn, conn.cursor() as cur:
        for t in tables:
            sch, tbl = t.split(".", 1)
            cur.execute("""SELECT column_name, data_type, data_length, data_precision, data_scale, nullable
                             FROM all_tab_columns WHERE owner = :o AND table_name = :t ORDER BY column_id""", {"o": sch, "t": tbl})
            rows = cur.fetchall()
            if rows:
                def typ(r):
                    if r[1] in ("VARCHAR2", "CHAR", "NVARCHAR2", "NCHAR"):
                        return f"{r[1]}({r[2]})"
                    if r[1] == "NUMBER" and r[3]:
                        return f"NUMBER({r[3]}{',' + str(r[4]) if r[4] else ''})"
                    return r[1]
                out[t] = {r[0]: {"type": typ(r), "nullable": r[5] == "Y"} for r in rows}
    return out


def _links_exist(env: str, connection: Optional[str], links: List[str]) -> List[str]:
    """Database links the connection cannot see (empty = all fine)."""
    links = sorted({str(x).upper() for x in links if x})
    if not links or is_demo():
        return []
    from ..services.ai_reliability_service import data_connection
    with data_connection(env, connection) as conn, conn.cursor() as cur:
        cur.execute("SELECT db_link FROM all_db_links")
        have = {r[0].upper() for r in cur.fetchall()}
    return [lk for lk in links if lk not in have and not any(h.startswith(lk + ".") for h in have)]


# ------------------------------------------------------------------ analyze
@router.post("/analyze")
def analyze(file: UploadFile = File(...), env: str = Form("DEV"), connection: str = Form(""), check_db: bool = Form(False),
            user=Depends(current_user)) -> Dict[str, Any]:
    if check_db:
        assert_env_access(user, env, min_role="VIEWER")
        _connection_ok(env, connection or None)
    data = file.file.read(req_doc.MAX_BYTES + 1)
    if not data:
        raise HTTPException(400, "Empty file")
    try:
        doc = req_doc.extract(file.filename or "document", data)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    rows = req_doc.mappings(doc)
    catalog = None
    if check_db:
        tables = {f"{r.get('target_schema')}.{r.get('target_table')}" for r in rows} | {f"{r.get('source_schema')}.{r.get('source_table')}" for r in rows}
        try:
            catalog = _catalog(env, connection or None, list(tables))
        except Exception as exc:                                      # noqa: BLE001
            log.warning("catalog check failed: %s", exc)
    findings = req_doc.check(doc, rows, catalog)
    return {"doc": {"name": doc["name"], "kind": doc["kind"], "tables": len(doc["tables"]), "text_blocks": len(doc["text"]),
                    "sample_text": [b["text"][:200] for b in doc["text"][:6]]},
            "rows": rows, "findings": findings, "catalog_checked": catalog is not None,
            "catalog_tables": sorted(catalog.keys()) if catalog else [], "tests": req_doc.recon_tests(rows)}


# ------------------------------------------------------------------ Claude
class PromptReq(BaseModel):
    rows: List[Dict[str, Any]]
    findings: List[Dict[str, Any]] = []
    logic_for: str = "missing"
    logic_style: str = "expression"
    dialect: str = "Oracle"
    doc_name: str = ""
    spec: Optional[Dict[str, Any]] = None


@router.post("/glean-prompt")
def glean_prompt_ep(p: PromptReq, user=Depends(current_user)) -> Dict[str, Any]:
    if p.logic_for not in ("missing", "all", "none") or p.logic_style not in ("expression", "select"):
        raise HTTPException(400, "logic_for must be missing|all|none and logic_style expression|select")
    return {"prompt": s2tm_glean.build_prompt(p.rows, p.findings, logic_for=p.logic_for, logic_style=p.logic_style, dialect=p.dialect, doc_name=p.doc_name, spec=p.spec),
            "end_marker": s2tm_glean.END}


class ParseReq(BaseModel):
    text: str
    rows: List[Dict[str, Any]]


@router.post("/glean-parse")
def glean_parse(p: ParseReq, user=Depends(current_user)) -> Dict[str, Any]:
    from ..copilot import structured

    def parse(t: str) -> Dict[str, Any]:
        return s2tm_glean.parse(t, p.rows)

    def validate(r: Dict[str, Any]) -> List[str]:
        return structured.validate_s2tm({"discrepancies": [{"message": d["message"]} for d in r["discrepancies"]],
                                         "logic": [{"row": x["row"], "logic_sql": x["logic_sql"]} for x in r["logic"] if x["row"] and x["logic_sql"]],
                                         "improvements": r["improvements"]})
    try:
        return structured.parse_with_repair(p.text, parse, validate, actor=user.get("email") or "", env=user.get("env") or "", hint=structured.S2TM_HINT)
    except ValueError as exc:
        raise HTTPException(422, f"Could not read Claude's review: {exc}") from exc


# ------------------------------------------------------------------ tables taken out of the test
_TABLE_ID = re.compile(r"^[A-Z0-9_$#]{1,128}\.[A-Z0-9_$#]{1,128}$")


def clean_removed(values: Any) -> List[str]:
    """SCHEMA.TABLE names the person removed from the test: upper case, valid shape only, no duplicates, at most 500."""
    out: List[str] = []
    for v in values or []:
        n = str(v or "").strip().upper()
        if _TABLE_ID.match(n) and n not in out:
            out.append(n)
    return sorted(out)[:500]


def rows_in_test(rows: List[Dict[str, Any]], removed: List[str], schemas: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """The mapping rows that still take part: a row whose target OR source table was removed is left out (the workbook rows themselves stay)."""
    gone = set(clean_removed(removed))
    if not gone:
        return list(rows)
    sch = {k.upper(): v.upper() for k, v in (schemas or {}).items() if v}

    def fq(schema: Any, table: Any) -> str:
        sc = str(schema or "").upper()
        return f"{sch.get(sc, sc)}.{str(table or '').upper()}"
    return [r for r in rows if fq(r.get("target_schema"), r.get("target_table")) not in gone and fq(r.get("source_schema"), r.get("source_table")) not in gone]


def targets_of(rows: List[Dict[str, Any]]) -> List[str]:
    return sorted({f"{str(r.get('target_schema') or '').upper()}.{str(r.get('target_table') or '').upper()}" for r in rows if r.get("target_table")})


# ------------------------------------------------------------------ SQL
class ReconReq(BaseModel):
    rows: List[Dict[str, Any]]
    schemas: Dict[str, str] = {}
    links: Dict[str, str] = {}
    filters: Dict[str, Dict[str, str]] = {}
    keys: Dict[str, List[str]] = {}
    resolved: Dict[str, Dict[str, Any]] = {}          # SCHEMA.TABLE -> {status, via}: from the reachability check
    date_filters: Dict[str, Dict[str, Any]] = {}      # TARGET -> {source:{conds,join}, target:{conds,join}}
    period: Optional[Dict[str, Any]] = None
    removed: List[str] = []                           # SCHEMA.TABLE names taken out of this test (the workbook rows stay)


def _filters_from_dates(p: "ReconReq") -> Dict[str, Dict[str, str]]:
    out: Dict[str, Dict[str, str]] = {k: dict(v) for k, v in p.filters.items()}
    for tgt, sides in p.date_filters.items():
        for side in ("source", "target"):
            spec = sides.get(side) or {}
            conds = spec.get("conds") or []
            if conds:
                try:
                    frag = s2tm_verify.table_filter(conds, p.period, spec.get("join", "AND"))
                except (ValueError, KeyError) as exc:
                    raise HTTPException(422, f"{tgt} ({side}): {exc}") from exc
                prior = out.setdefault(tgt, {}).get(side)
                out[tgt][side] = f"({prior}) AND {frag}" if prior else frag
    return out


def _expected_fragments(p: "ReconReq") -> Dict[str, Dict[str, str]]:
    out: Dict[str, Dict[str, str]] = {}
    for tgt, sides in p.date_filters.items():
        for side in ("source", "target"):
            conds = (sides.get(side) or {}).get("conds") or []
            if conds:
                out.setdefault(tgt, {})[side] = s2tm_verify.table_filter(conds, p.period, (sides.get(side) or {}).get("join", "AND"))
    return out


def verify_tests(tests: List[Dict[str, Any]], resolved: Dict[str, Dict[str, Any]], schemas: Dict[str, str], expected: Dict[str, Dict[str, str]]) -> List[Dict[str, Any]]:
    """Post-generation checks: every table the SQL reads is in the resolved map, and every date filter asked for is really in the SQL.
    Statements that fail are marked unverified (they stay editable; approval shows the mark)."""
    res = {k.upper(): v for k, v in resolved.items()}
    out = []
    for t in tests:
        tv = s2tm_verify.verify_tables(t.get("sql") or "", res)        # an empty map is 'unverified', never 'verified'
        if not t.get("include", True):
            tv = {**tv, "unverified": [], "verified": True}              # an unticked statement is not going to run
        frags = [f for f in (expected.get(t.get("target") or "", {}) or {}).values() if f]
        pv = s2tm_verify.verify_predicates(t.get("sql") or "", frags) if frags else {"checked": 0, "missing": [], "verified": True}
        why = [(f"{u['ref']}: " if u['ref'] else "") + u['why'] for u in tv["unverified"]] + [f"date filter not found in the SQL: {m}" for m in pv["missing"]]
        out.append({**t, "verification": {"tables": tv["refs"], "predicates": pv["checked"], "verified": not why, "why": why}})
    return out


@router.post("/recon")
def recon(p: ReconReq, user=Depends(current_user)) -> Dict[str, Any]:
    sch = {k.upper(): v.upper() for k, v in p.schemas.items() if v}
    lk = {k.upper(): v.upper() for k, v in p.links.items() if v}
    for name, rec in p.resolved.items():                         # per-table access from the resolved map wins over a schema-level link
        if rec.get("via"):
            lk[name.upper()] = str(rec["via"]).upper()
    removed = clean_removed(p.removed)
    in_test = rows_in_test(p.rows, removed, sch)
    if p.rows and removed and not targets_of(in_test):
        raise HTTPException(400, "Every target table was removed from this test, so there is nothing to test. Add a table back first.")
    tests = req_doc.recon_tests(in_test, sch, lk, _filters_from_dates(p), p.keys)
    resolved = {f"{sch.get(k.split('.')[0], k.split('.')[0])}.{k.split('.')[1]}": v for k, v in p.resolved.items() if "." in k}
    return {"tests": verify_tests(tests, resolved, sch, _expected_fragments(p)), "removed": removed, "rows_in_test": len(in_test), "rows_left_out": len(p.rows) - len(in_test),
            "spec": _claude_spec(p, {x.get("target") for x in tests if x.get("target")})}


def _claude_spec(p: "ReconReq", targets: Any) -> Dict[str, Any]:
    """The structured spec Claude is given (CTE per table with its access path, WHERE and keys). One builder for the review tab and the workbook builder tab."""
    filt = _filters_from_dates(p)
    return s2tm_verify.claude_spec({t: {"via": (p.resolved.get(t) or {}).get("via"), "where": (filt.get(t) or {}).get("target", ""), "keys": p.keys.get(t, [])} for t in targets}, p.period)


class BuilderSpecReq(ReconReq):
    pass


@router.post("/builder-spec")
def builder_spec(p: BuilderSpecReq, user=Depends(current_user)) -> Dict[str, Any]:
    """For the workbook test builder: the table access map, removed tables, date ranges (verified WHERE fragments) and keys, in the format the review tab uses."""
    sch = {k.upper(): v.upper() for k, v in p.schemas.items() if v}
    removed = clean_removed(p.removed)
    in_test = rows_in_test(p.rows, removed, sch)
    targets = targets_of(in_test)
    if p.rows and removed and not targets:
        raise HTTPException(400, "Every target table was removed from this test, so there is nothing to test. Add a table back first.")
    names = sorted({f"{str(r.get(side + '_schema') or '').upper()}.{str(r.get(side + '_table') or '').upper()}" for r in in_test for side in ("target", "source") if r.get(side + "_table")})
    res = {k.upper(): v for k, v in p.resolved.items()}
    access = {n: {"status": (res.get(n) or {}).get("status", "unknown"), "via": (res.get(n) or {}).get("via") or None, "forced": bool((res.get(n) or {}).get("forced"))} for n in names}
    ranges = [{"table": t, "side": side, "where": frag} for t, sides in _expected_fragments(p).items() for side, frag in sides.items()]
    spec = _claude_spec(p, targets)
    spec.update({"access": access, "removed": removed, "date_ranges": ranges, "keys": {t: p.keys.get(t, []) for t in targets}})
    return {"spec": spec, "tables": names, "targets": targets, "removed": removed}


class BuilderVerifyReq(ReconReq):
    tests: List[Dict[str, Any]] = []                  # [{id, target, sql, include}] read from Claude's answer


@router.post("/builder-verify")
def builder_verify(p: BuilderVerifyReq, user=Depends(current_user)) -> Dict[str, Any]:
    """Same post-generation checks as the review tab: every table in the SQL is in the resolved map with the same access path, and the date predicates are present."""
    sch = {k.upper(): v.upper() for k, v in p.schemas.items() if v}
    resolved = {f"{sch.get(k.split('.')[0].upper(), k.split('.')[0].upper())}.{k.split('.')[1].upper()}": v for k, v in p.resolved.items() if "." in k and v.get("status") not in ("removed", "skipped") and k.upper() not in clean_removed(p.removed)}
    return {"tests": verify_tests(p.tests, resolved, sch, _expected_fragments(p))}


@router.post("/workbook-rows")
def workbook_rows(file: UploadFile = File(...), user=Depends(current_user)) -> Dict[str, Any]:
    """The mapping rows of a workbook in the review tab's format, so the table list can show source AND target tables for the builder tab."""
    data = file.file.read(req_doc.MAX_BYTES + 1)
    if not data:
        raise HTTPException(400, "Empty file")
    try:
        doc = req_doc.extract(file.filename or "workbook.xlsx", data)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"rows": req_doc.mappings(doc), "doc": {"name": doc["name"], "kind": doc["kind"]}}


class RewriteReq(BaseModel):
    tests: List[Dict[str, Any]]
    schemas: Dict[str, str] = {}
    links: Dict[str, str] = {}


@router.post("/rewrite")
def rewrite(p: RewriteReq, user=Depends(current_user)) -> Dict[str, Any]:
    sch = {k.upper(): v.upper() for k, v in p.schemas.items() if v}
    lk = {k.upper(): v.upper() for k, v in p.links.items() if v}
    return {"tests": [{**t, "sql": req_doc.rewrite(t.get("sql") or "", sch, lk)} for t in p.tests]}


class ValidateReq(BaseModel):
    env: str
    connection: Optional[str] = None
    tests: List[Dict[str, Any]]
    links: Dict[str, str] = {}


@router.post("/validate")
def validate(p: ValidateReq, user=Depends(current_user)) -> Dict[str, Any]:
    assert_env_access(user, p.env, min_role="VIEWER")
    _connection_ok(p.env, p.connection)
    links = sorted({v.upper() for v in p.links.values() if v})
    missing = [m for m in _links_exist(p.env, p.connection, links) if m.upper() not in _probed_links(user, p.env, p.connection)]
    parse = None if is_demo() else sql_validator.oracle_parser(p.env, p.connection)
    out = []
    for t in p.tests[:300]:
        tgt = str(t.get("target") or ".")
        sch, _, tbl = tgt.partition(".")
        r = sql_validator.examine(t.get("sql") or "", schema=sch or "X", table=tbl or "X", columns=[], db_links=[x for x in links if x not in missing],
                                  db_parse=parse)
        # the catalog column check needs one table; reconciliation joins two, so rely on Oracle's parse
        r["issues"] = [i for i in r["issues"] if "does not exist in" not in i]
        r["hallucinated"] = []
        if r["status"] == "repair" and not r["issues"]:
            r["status"] = "corrected" if r["fixes"] else "ok"
        out.append({"id": t.get("id"), **r})
    return {"results": out, "missing_links": missing, "db_parse": parse is not None}


# ------------------------------------------------------------------ approval + run
def _approvals():
    return state_dir() / "s2tm_approvals.json"


def _fingerprint(tests: List[Dict[str, Any]], links: Dict[str, str], connection: Optional[str] = None, schemas: Optional[Dict[str, str]] = None,
                 removed: Optional[List[str]] = None) -> str:
    """What an approval covers: the exact SQL, the links, the connection it will run on and the schema overrides."""
    body = json.dumps({"tests": sorted([[str(t.get("id")), str(t.get("sql") or "").strip()] for t in tests]),
                       "links": sorted(f"{k.upper()}={v.upper()}" for k, v in links.items() if v),
                       "connection": (connection or "").upper(),
                       "schemas": sorted(f"{k.upper()}={v.upper()}" for k, v in (schemas or {}).items() if v),
                       "removed": clean_removed(removed)})
    return hashlib.sha256(body.encode()).hexdigest()


def _reach_file():
    return state_dir() / "s2tm_reach_cache.json"


def _reach_key(user, env: str, connection: Optional[str]) -> str:
    return f"{_me(user)}|{(env or '').upper()}|{(connection or '').upper()}"


def _server_resolved(user, env: str, connection: Optional[str], client: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """The table list the SERVER last resolved for this person/connection wins; a list sent by the screen is used only when the server has none."""
    saved = state_json.read(_reach_file()).get(_reach_key(user, env, connection)) or {}
    return saved or {k: {"status": v.get("status"), "via": v.get("via")} for k, v in (client or {}).items() if isinstance(v, dict)}


def _probed_links(user, env: str, connection: Optional[str]) -> set:
    """Links the server's own table check reached through (a typed link ALL_DB_LINKS does not show still counts once its read-only probe passed)."""
    saved = state_json.read(_reach_file()).get(_reach_key(user, env, connection)) or {}
    return {str(v.get("via")).upper() for v in saved.values() if isinstance(v, dict) and v.get("status") == "link" and v.get("via") and not v.get("forced")}


def _verify_server_side(user, p: "ApproveReq") -> List[Dict[str, Any]]:
    """Recompute, from the SQL itself, which statements are unverified. Nothing here comes from a client 'verified' flag."""
    sch = {k.upper(): v.upper() for k, v in p.schemas.items() if v}
    raw = _server_resolved(user, p.env, p.connection, p.resolved)
    resolved = {f"{sch.get(k.split('.')[0].upper(), k.split('.')[0].upper())}.{k.split('.')[1].upper()}": v for k, v in raw.items() if "." in k}
    fake = ReconReq(rows=[], date_filters=p.date_filters, period=p.period, filters=p.filters)
    try:
        expected = _expected_fragments(fake)
    except (ValueError, KeyError) as exc:
        raise HTTPException(422, f"date filter: {exc}") from exc
    return [t for t in verify_tests(list(p.tests), resolved, sch, expected) if not (t.get("verification") or {}).get("verified")]


class ApproveReq(BaseModel):
    env: str
    connection: Optional[str] = None
    tests: List[Dict[str, Any]]
    schemas: Dict[str, str] = {}
    links: Dict[str, str] = {}
    note: str = ""
    doc_name: str = ""
    resolved: Dict[str, Dict[str, Any]] = {}          # from the table check; the server's own copy wins when it has one
    date_filters: Dict[str, Dict[str, Any]] = {}
    filters: Dict[str, Dict[str, str]] = {}
    period: Optional[Dict[str, Any]] = None
    removed: List[str] = []


@router.post("/approve")
def approve(p: ApproveReq, user=Depends(current_user)) -> Dict[str, Any]:
    assert_env_access(user, p.env, min_role="EDITOR")
    if not p.tests:
        raise HTTPException(400, "Approve at least one SQL statement.")
    missing = [m for m in _links_exist(p.env, p.connection, list(p.links.values())) if m.upper() not in _probed_links(user, p.env, p.connection)]
    if missing:
        raise HTTPException(400, f"Database link(s) not visible to this connection: {', '.join(missing)}")
    links = sorted({v.upper() for v in p.links.values() if v})
    from ..services.sql_safety import SqlSafetyError, guard_select_only
    for t in p.tests:
        try:
            guard_select_only(t.get("sql") or "", links)
        except SqlSafetyError as exc:
            raise HTTPException(400, f"{t.get('id')}: {exc}") from exc
    _connection_ok(p.env, p.connection)
    bad = _verify_server_side(user, p)
    if bad:
        why = "; ".join(f"{t.get('id')}: {', '.join(t['verification']['why'][:2])}" for t in bad[:3])
        raise HTTPException(409, f"{len(bad)} statement(s) could not be verified against the resolved tables and date filters: {why}. Fix or untick them, then approve again.")
    rec = {"id": uuid.uuid4().hex[:12], "fingerprint": _fingerprint(p.tests, p.links, p.connection, p.schemas, p.removed), "by": user.get("email"), "removed": clean_removed(p.removed),
           "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "count": len(p.tests), "env": p.env, "connection": p.connection,
           "note": p.note[:1000], "schemas": p.schemas, "links": p.links, "doc": p.doc_name, "verified": True}

    def put(d: Dict[str, Any]) -> Dict[str, Any]:
        d[rec["id"]] = rec
        return dict(list(d.items())[-500:])
    state_json.update(_approvals(), put, indent=1)
    try:
        from .. import auth_db
        auth_db.audit(user.get("email"), "S2TM_SQL_APPROVED", details=f"{rec['count']} statements for {p.doc_name} in {p.env} (approval {rec['id']})")
    except Exception:                                                  # noqa: BLE001
        log.info("audit unavailable for S2TM approval %s", rec["id"])
    return rec


class RunReq(BaseModel):
    approval_id: str
    env: str
    connection: Optional[str] = None
    tests: List[Dict[str, Any]]
    links: Dict[str, str] = {}
    schemas: Dict[str, str] = {}
    removed: List[str] = []


def _approved_record(p: "RunReq", user) -> Dict[str, Any]:
    """The approval this run rests on: it must exist, be verified, cover exactly this SQL, links, connection and schemas, and be this person's."""
    rec = state_json.read(_approvals()).get(p.approval_id)
    if not rec:
        raise HTTPException(403, "These statements have not been approved.")
    if rec["fingerprint"] != _fingerprint(p.tests, p.links, p.connection, p.schemas, p.removed) or rec["env"] != p.env \
            or (rec.get("connection") or "").upper() != (p.connection or "").upper():
        raise HTTPException(409, "The SQL, its links, schemas or connection changed after it was approved. Review and approve it again.")
    if not rec.get("verified"):
        raise HTTPException(409, "This approval predates the automatic table and date-filter checks. Approve it again.")
    if (rec.get("by") or "").lower() != _me(user):
        raise HTTPException(403, f"This review was approved by {rec.get('by')}. The person who ran the review runs it.")
    return rec


@router.post("/run")
def run(p: RunReq, user=Depends(current_user)) -> Dict[str, Any]:
    assert_env_access(user, p.env, min_role="EDITOR")
    rec = _approved_record(p, user)
    links = sorted({v.upper() for v in p.links.values() if v})
    tests = [{**glean_prompt._norm_test(t, i), "id": t.get("id"), "title": t.get("title"), "sql": t.get("sql")} for i, t in enumerate(p.tests)]   # noqa: SLF001
    from ..services import ai_reliability_exec_service as ex
    raw = demo.ai_evaluate_tests(tests, None, None, links) if is_demo() else ex.evaluate_tests(p.env, p.connection, tests, links)
    entries = [{**glean_prompt.make_entry(t, r), "target": src.get("target"), "kind": src.get("kind")} for t, r, src in zip(tests, raw, p.tests)]
    return {"entries": entries, "approval": rec}


# ------------------------------------------------------------------ inventory, reachability, jobs
class InvReq(BaseModel):
    rows: List[Dict[str, Any]]


@router.post("/inventory")
def inventory(p: InvReq, user=Depends(current_user)) -> Dict[str, Any]:
    """Every table the workbook names, what is wrong with it, and the column graph (shared workbook_lineage parse)."""
    return workbook_lineage.build(p.rows)


def _access_file():
    return state_dir() / "s2tm_access.json"


def _access_key(user, env: str, connection: Optional[str]) -> str:
    return f"{_me(user)}|{(env or '').upper()}|{(connection or '').upper()}"


class AccessReq(BaseModel):
    env: str
    connection: Optional[str] = None
    schema_default: Dict[str, str] = {}
    tables: Dict[str, str] = {}
    forced: List[str] = []                            # tables where the person chose 'use anyway' after a failed check of their typed link


@router.get("/access")
def get_access(env: str, connection: Optional[str] = None, user=Depends(current_user)) -> Dict[str, Any]:
    rec = state_json.read(_access_file()).get(_access_key(user, env, connection), {"schema_default": {}, "tables": {}})
    return {"forced": [], **rec}


@router.put("/access")
def put_access(p: AccessReq, user=Depends(current_user)) -> Dict[str, Any]:
    """How each schema (default) and each table (override) is reached, remembered per person, connection and schema."""
    assert_env_access(user, p.env, min_role="EDITOR")
    clean = lambda d: {str(k).upper(): str(v).upper() for k, v in d.items() if str(k).strip()}   # noqa: E731
    tabs = {}
    for k, v in p.tables.items():
        k2, v2 = str(k).strip().upper(), str(v or "").strip()
        if not k2:
            continue
        if v2 == "" or v2.upper() == "SKIP":
            tabs[k2] = v2.upper()
        elif s2tm_reach.normalize_link(v2):                                  # a typed value must be an Oracle link name
            tabs[k2] = s2tm_reach.normalize_link(v2)
    rec = {"schema_default": clean(p.schema_default), "tables": tabs, "forced": clean_removed(p.forced)}

    def put(d: Dict[str, Any]) -> Dict[str, Any]:
        d[_access_key(user, p.env, p.connection)] = rec
        return d
    state_json.update(_access_file(), put, indent=1)
    return rec


class ReachReq(BaseModel):
    env: str
    connection: Optional[str] = None
    tables: List[Dict[str, str]]
    red_s: int = jobs.RED_S_DEFAULT
    partial: bool = False                             # re-check of some tables only: the server's copy for the others is kept
    removed: List[str] = []


MAX_PROBE_TABLES = 60
CALL_TIMEOUT_MS = 30_000


def _set_timeout(conn: Any) -> None:
    try:
        conn.call_timeout = CALL_TIMEOUT_MS            # python-oracledb: a single call may not run longer than this
    except Exception:                                  # noqa: BLE001
        pass


def _save_reach(user, env: str, connection: Optional[str], res: List[Dict[str, Any]], merge: bool = False) -> None:
    """The server keeps its own copy of what the table check found, so approval does not depend on what the screen says.
    `merge`: a re-check of a few tables updates only those and keeps the rest."""
    mine = {r["name"].upper(): {"status": r["status"], "via": r.get("via"), **({"forced": True} if r.get("forced") else {}), **({"typed": True} if r.get("typed") else {})} for r in res}
    key = _reach_key(user, env, connection)

    def put(d: Dict[str, Any]) -> Dict[str, Any]:
        d[key] = {**(d.get(key) or {}), **mine} if merge else mine
        for k in list(d)[:-200]:
            d.pop(k, None)
        return d
    state_json.update(_reach_file(), put)


@router.post("/reach")
def reach(p: ReachReq, user=Depends(current_user)) -> Dict[str, Any]:
    """Start the reachability check as a job: ALL_TABLES first, then ALL_DB_LINKS probing for what is missing.
    At most 60 tables; the person's saved or typed links are used only if the connection lists them; the app's own tables and schemas
    the connection does not expose are never probed."""
    assert_env_access(user, p.env, min_role="VIEWER")
    allowed = _connection_ok(p.env, p.connection)
    saved = get_access(p.env, p.connection, user)
    tables = p.tables[:MAX_PROBE_TABLES]
    capped = len(p.tables) > MAX_PROBE_TABLES
    from ..services.sql_safety import is_sensitive_table

    removed = clean_removed(p.removed)
    forced = clean_removed(saved.get("forced"))

    def finish(res: List[Dict[str, Any]], links: List[str]) -> Dict[str, Any]:
        _save_reach(user, p.env, p.connection, res, merge=p.partial)
        return {"tables": res, "links": links, "headline": s2tm_reach.headline(res), "capped": capped, "checked": len(tables)}

    def work(job: jobs.Job) -> Dict[str, Any]:
        job.phase("Reading what the connection can see", 0, 1)
        access = {**saved["schema_default"], **saved["tables"]}
        kw = {"allowed_schemas": allowed, "sensitive": is_sensitive_table, "max_tables": MAX_PROBE_TABLES, "forced": forced, "removed": removed}

        def tick(i: int, n: int) -> None:
            job.check()
            job.phase("Trying database links", i, n)
        if is_demo():
            known = {f"{t['schema']}.{t['table']}" for t in demo.lt_tables(None, "")}
            links = ["PEDW_READ_ONLY.WORLD"]
            probe = lambda s, t, lk: (f"{s}.{t}" in known and lk == links[0], "ok" if f"{s}.{t}" in known and lk == links[0] else "missing_table")   # noqa: E731
            job.phase("Reading what the connection can see", 1, 1)
            job.phase("Trying database links", 0, len(tables))
            return finish(s2tm_reach.resolve(tables, direct=known, links=links, probe=probe, access=access, tick=tick, **kw), links)
        from ..services.ai_reliability_service import data_connection
        with data_connection(p.env, p.connection) as conn:
            _set_timeout(conn)
            job.on_cancel(lambda: conn.cancel())
            cur = conn.cursor()
            schemas = sorted({t.get("schema", "") for t in tables if s2tm_reach._ok(t.get("schema", ""))})   # noqa: SLF001
            direct: set = set()
            for sc in schemas:
                job.check()
                if allowed is not None and sc not in allowed:
                    continue
                job.beat()
                cur.execute("SELECT owner || '.' || table_name FROM all_tables WHERE owner = :o UNION SELECT owner || '.' || view_name FROM all_views WHERE owner = :o", {"o": sc})
                direct |= {r[0] for r in cur.fetchall()}
            cur.execute("SELECT db_link FROM all_db_links ORDER BY db_link")
            links = [r[0] for r in cur.fetchall()]
            probe = s2tm_reach.oracle_probe(cur)

            def beating(s: str, t: str, lk: str):
                job.beat()
                r = probe(s, t, lk)
                job.beat()
                return r
            job.phase("Reading what the connection can see", 1, 1)
            job.phase("Trying database links", 0, len(tables))
            try:
                res = s2tm_reach.resolve(tables, direct=direct, links=links, probe=beating, access=access, tick=tick, **kw)
            except s2tm_reach.ProbeAborted:
                raise jobs.Cancelled() from None
            return finish(res, links)

    return _start_job("s2tm_reach", user, ["Reading what the connection can see", "Trying database links"], work, p.red_s, {"label": "S2TM: checking tables and database links", "path": "/ai/s2tm"})


@router.get("/job/{job_id}")
def job_status(job_id: str, since: int = 0, user=Depends(current_user)) -> Dict[str, Any]:
    j = jobs.get(job_id, _me(user))
    if not j:
        raise HTTPException(404, "No such job (it may have finished long ago).")
    return {**j.snapshot(), "new_events": j.events_since(since), "result": j.result if j.state == "done" else None, "partial_items": j.partial[-200:]}


@router.post("/job/{job_id}/cancel")
def job_cancel(job_id: str, user=Depends(current_user)) -> Dict[str, Any]:
    j = jobs.get(job_id, _me(user))
    if not j:
        raise HTTPException(404, "No such job.")
    j.cancel()
    return j.snapshot()


# ------------------------------------------------------------------ keys, dates, drafts, Jira, run job
class KeysReq(BaseModel):
    env: str
    connection: Optional[str] = None
    rows: List[Dict[str, Any]]


@router.post("/keys")
def keys(p: KeysReq, user=Depends(current_user)) -> Dict[str, Any]:
    assert_env_access(user, p.env, min_role="VIEWER")
    allowed = _connection_ok(p.env, p.connection)
    """Key columns per target table: the workbook's own key flags first, else the primary key in ALL_CONSTRAINTS, else none ('no keys set')."""
    out: Dict[str, Dict[str, Any]] = {}
    by: Dict[str, List[Dict[str, Any]]] = {}
    for r in p.rows:
        if r.get("target_table"):
            by.setdefault(f"{r.get('target_schema') or ''}.{r['target_table']}", []).append(r)
    pk: Dict[str, List[str]] = {}
    if not is_demo():
        try:
            from ..services.ai_reliability_service import data_connection
            with data_connection(p.env, p.connection) as conn, conn.cursor() as cur:
                for name in by:
                    sch, _, tbl = name.partition(".")
                    if not (s2tm_reach._ok(sch) and s2tm_reach._ok(tbl)) or _blocked(sch, tbl, allowed):          # noqa: SLF001
                        continue
                    cur.execute("""SELECT cc.column_name FROM all_constraints c JOIN all_cons_columns cc ON cc.owner = c.owner AND cc.constraint_name = c.constraint_name
                                    WHERE c.constraint_type = 'P' AND c.owner = :o AND c.table_name = :t ORDER BY cc.position""", {"o": sch, "t": tbl})
                    pk[name] = [r[0] for r in cur.fetchall()]
        except Exception as exc:                                        # noqa: BLE001
            log.warning("key lookup failed: %s", exc)
    for name, rs in by.items():
        wb = [r["target_column"] for r in rs if req_doc._yes(r.get("key", "")) or req_doc._norm(r.get("key", "")) in ("pk", "key", "primary key", "bk")]   # noqa: SLF001
        cols = wb or pk.get(name) or []
        out[name] = {"columns": cols, "source": "workbook" if wb else "constraint" if pk.get(name) else "none",
                     "label": ("from the workbook" if wb else "primary key in the database" if pk.get(name) else "no keys set, choose")}
    return {"tables": out}


class DatesReq(BaseModel):
    env: str
    connection: Optional[str] = None
    tables: List[Dict[str, Any]]            # [{schema, table, via?, columns?: [{name, type}]}]
    red_s: int = jobs.RED_S_DEFAULT


@router.post("/dates")
def dates(p: DatesReq, user=Depends(current_user)) -> Dict[str, Any]:
    """Date column discovery as a job: columns from the catalog, MIN/MAX read through the resolved link, then classified
    (DATE, NUMBER holding yyyymmdd / yyyymm, text dates) and ranked (partition key, index, name)."""
    assert_env_access(user, p.env, min_role="VIEWER")
    allowed = _connection_ok(p.env, p.connection)
    tabs = [t for t in p.tables if s2tm_reach._ok(str(t.get("schema", "")).upper()) and s2tm_reach._ok(str(t.get("table", "")).upper())      # noqa: SLF001
            and not _blocked(str(t["schema"]).upper(), str(t["table"]).upper(), allowed)][:MAX_PROBE_TABLES]

    def work(job: jobs.Job) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        conn_cm = cur = None
        if not is_demo():
            from ..services.ai_reliability_service import data_connection
            conn_cm = data_connection(p.env, p.connection)
            conn = conn_cm.__enter__()
            _set_timeout(conn)
            job.on_cancel(lambda: conn.cancel())
            cur = conn.cursor()
            cur.execute("SELECT db_link FROM all_db_links")
            visible = [r[0] for r in cur.fetchall()]
        else:
            visible = []
        try:
            job.phase("Finding date columns", 0, len(tabs))
            for i, t in enumerate(tabs):
                job.check()
                sch, tbl, via = str(t["schema"]).upper(), str(t["table"]).upper(), (str(t.get("via") or "").upper() or None)
                name = f"{sch}.{tbl}"
                cols: List[Dict[str, Any]] = []
                part: List[str] = []
                idx: List[str] = []
                rows_est: Optional[int] = None
                if cur is None:
                    if not t.get("columns"):                                # demo: the sample catalog's columns (no values are invented)
                        try:
                            md = demo.ai_discover(p.env, p.connection, sch, tbl, 5)
                            t = {**t, "columns": [{"name": c["column_name"], "type": c.get("data_type", "")} for c in (md.get("columns") or [])]}
                        except Exception:                                    # noqa: BLE001
                            pass
                    for c in (t.get("columns") or []):
                        cols.append({"name": str(c["name"]).upper(), "type": c.get("type", ""), "min": c.get("min"), "max": c.get("max")})
                    rows_est = t.get("rows")
                else:
                    job.beat()
                    cur.execute("SELECT column_name, data_type FROM all_tab_columns WHERE owner = :o AND table_name = :t ORDER BY column_id", {"o": sch, "t": tbl})
                    cols = [{"name": r[0], "type": r[1]} for r in cur.fetchall()]
                    use_link = via if via and s2tm_reach.link_visible(via, visible) else None     # a link the connection does not list is never used
                    if via and not use_link:
                        out_err = "that database link is not visible to this connection"
                        out[name] = {"columns": [], "rows": None, "warning": None, "error": out_err}
                        job.keep({name: out[name]})
                        job.phase("Finding date columns", i + 1, len(tabs))
                        continue
                    if use_link:
                        try:
                            cur.execute(f"SELECT column_name, data_type FROM all_tab_columns@{use_link} WHERE owner = :o AND table_name = :t ORDER BY column_id", {"o": sch, "t": tbl})
                            cols = [{"name": r[0], "type": r[1]} for r in cur.fetchall()] or cols
                        except Exception as exc:                          # noqa: BLE001
                            if s2tm_reach.classify_error(exc) == "cancelled":
                                raise jobs.Cancelled() from None
                    try:
                        cur.execute("SELECT column_name FROM all_part_key_columns WHERE owner = :o AND name = :t AND object_type = 'TABLE'", {"o": sch, "t": tbl})
                        part = [r[0] for r in cur.fetchall()]
                        cur.execute("SELECT DISTINCT column_name FROM all_ind_columns WHERE table_owner = :o AND table_name = :t AND column_position = 1", {"o": sch, "t": tbl})
                        idx = [r[0] for r in cur.fetchall()]
                        cur.execute("SELECT num_rows FROM all_tables WHERE owner = :o AND table_name = :t", {"o": sch, "t": tbl})
                        r0 = cur.fetchone()
                        rows_est = int(r0[0]) if r0 and r0[0] is not None else None
                    except Exception:                                    # noqa: BLE001
                        pass
                    cand = [c for c in cols if s2tm_reach._ok(str(c["name"]).upper()) and (c["type"].upper().startswith(("DATE", "TIMESTAMP")) or s2tm_verify._NAME_HINT.search(c["name"]))][:12]      # noqa: SLF001
                    for c in cand:
                        job.check()
                        ref = f'"{sch}"."{tbl}"' + (f"@{use_link}" if use_link else "")
                        col = f'"{str(c["name"]).upper()}"'
                        try:
                            job.beat()
                            cur.execute(f"SELECT MIN({col}), MAX({col}) FROM {ref} WHERE ROWNUM <= 2000000")
                            lo, hi = cur.fetchone()
                            job.beat()
                            c["min"], c["max"] = (str(lo) if lo is not None else None), (str(hi) if hi is not None else None)
                        except Exception as exc:                          # noqa: BLE001
                            why = s2tm_reach.classify_error(exc)
                            if why == "cancelled":
                                raise jobs.Cancelled() from None
                            c["error"] = s2tm_reach.SAFE_MSG.get(why, "the check failed")
                found = []
                for c in cols:
                    k = s2tm_verify.classify_date_column(c["name"], c["type"], c.get("min"), c.get("max"))
                    if k:
                        found.append({"name": c["name"], "type": c["type"], "min": c.get("min"), "max": c.get("max"), **k, **({"error": c["error"]} if c.get("error") else {})})
                ranked = s2tm_verify.rank_date_columns(found, part, idx)
                out[name] = {"columns": ranked, "rows": rows_est, "warning": s2tm_verify.large_table(rows_est, False)}
                job.keep({name: out[name]})
                job.phase("Finding date columns", i + 1, len(tabs))
        finally:
            if conn_cm is not None:
                conn_cm.__exit__(None, None, None)
        return {"tables": out}
    return _start_job("s2tm_dates", user, ["Finding date columns"], work, p.red_s, {"label": "S2TM: finding date columns", "path": "/ai/s2tm"})


def _LINK_OK(v: str) -> bool:      # noqa: N802
    return bool(v) and bool(s2tm_reach._LINK.match(v.upper()))       # noqa: SLF001


class PredReq(BaseModel):
    conds: List[Dict[str, Any]]
    join: str = "AND"
    period: Optional[Dict[str, Any]] = None


@router.post("/date-predicate")
def date_predicate(p: PredReq, user=Depends(current_user)) -> Dict[str, Any]:
    """The WHERE fragment for a table's date conditions, shown live as the person edits."""
    try:
        return {"where": s2tm_verify.table_filter(p.conds, p.period, p.join)}
    except (ValueError, KeyError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/period-presets")
def period_presets(user=Depends(current_user)) -> Dict[str, Any]:
    return {"presets": [{"id": k, "label": v, **s2tm_verify.preset_period(k)} for k, v in s2tm_verify.PRESETS.items()]}


class DraftReq(BaseModel):
    key: str                       # the document fingerprint (name + size) the draft belongs to
    state: Dict[str, Any]


def _draft_file(user):
    """One file per person, so an autosave never rewrites anyone else's data."""
    return state_dir() / "s2tm_drafts" / (hashlib.sha1(_me(user).encode()).hexdigest()[:20] + ".json")


@router.put("/draft")
def put_draft(p: DraftReq, user=Depends(current_user)) -> Dict[str, Any]:
    """Autosave: the person's working state for one document (no credentials are ever stored here). Last 20 per person."""
    blob = json.dumps(p.state)
    if len(blob) > 5_000_000:
        raise HTTPException(413, "The working state is too large to save.")
    at = datetime.now(timezone.utc).isoformat()

    def put(mine: Dict[str, Any]) -> Dict[str, Any]:
        mine[p.key[:200]] = {"state": p.state, "at": at}
        for k in list(mine)[:-20]:
            mine.pop(k, None)
        return mine
    state_json.update(_draft_file(user), put)
    return {"saved": True, "at": at}


@router.get("/draft")
def get_draft(key: str, user=Depends(current_user)) -> Dict[str, Any]:
    return state_json.read(_draft_file(user)).get(key[:200]) or {"state": None, "at": None}


@router.delete("/draft")
def del_draft(key: str, user=Depends(current_user)) -> Dict[str, Any]:
    gone: List[bool] = []

    def drop(mine: Dict[str, Any]) -> Dict[str, Any]:
        gone.append(mine.pop(key[:200], None) is not None)
        return mine
    if not _draft_file(user).exists():
        return {"deleted": False}
    state_json.update(_draft_file(user), drop)
    return {"deleted": bool(gone and gone[0])}



def _cell(v: Any) -> str:
    """Text for a spreadsheet cell: control characters removed (they make openpyxl fail), and a leading = + - @ neutralised so the cell is never a formula."""
    import re as _re
    t = _re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", "" if v is None else str(v))
    return "'" + t if t[:1] in ("=", "+", "-", "@", "\t", "\r") else t


class CorrectedReq(BaseModel):
    rows: List[Dict[str, Any]]
    improvements: List[Dict[str, Any]] = []
    dismissed: List[Dict[str, Any]] = []
    doc_name: str = ""


@router.post("/corrected-workbook")
def corrected_workbook(p: CorrectedReq, user=Depends(current_user)) -> Response:
    """A new workbook (the original is never touched): the mapping rows as edited here, the changes the reviewer chose, and what was dismissed and why."""
    import io
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Mapping"
    cols = ["id", "where", "target_schema", "target_table", "target_column", "target_type", "source_schema", "source_table", "source_column", "source_type", "transformation", "logic_sql", "nullable", "key", "default"]
    ws.append(cols)
    for r in p.rows:
        ws.append([_cell(r.get(c)) for c in cols])
    ch = wb.create_sheet("Changes to make")
    ch.append(["Where", "Target", "Change"])
    for i in p.improvements:
        ch.append([_cell(i.get("where", "")), _cell(i.get("target", "")), _cell(i.get("change", ""))])
    dm = wb.create_sheet("Dismissed")
    dm.append(["Where", "Target", "Finding", "Reason", "By"])
    for d in p.dismissed:
        dm.append([_cell(d.get("where", "")), _cell(d.get("target", "")), _cell(d.get("message", "")), _cell(d.get("reason", "")), _cell(user.get("email") or "")])
    buf = io.BytesIO()
    wb.save(buf)
    stem = "".join(c if c.isalnum() else "_" for c in (p.doc_name or "mapping").rsplit(".", 1)[0]).strip("_").lower()[:60]
    try:
        from .. import auth_db
        auth_db.audit(user.get("email"), "S2TM_CORRECTED_WORKBOOK", details=f"{len(p.improvements)} changes, {len(p.dismissed)} dismissed for {p.doc_name}")
    except Exception:                                                  # noqa: BLE001
        pass
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{_safe_name(stem)}_corrected.xlsx"'})


class RunJobReq(RunReq):
    pass


@router.post("/run-job")
def run_job(p: RunJobReq, user=Depends(current_user)) -> Dict[str, Any]:
    """Run the approved SQL as a job: per-table progress, partial results kept, Cancel stops the statement in flight."""
    assert_env_access(user, p.env, min_role="EDITOR")
    rec = _approved_record(p, user)
    links = sorted({v.upper() for v in p.links.values() if v})
    tests = [{**glean_prompt._norm_test(t, i), "id": t.get("id"), "title": t.get("title"), "sql": t.get("sql")} for i, t in enumerate(p.tests)]   # noqa: SLF001
    tables: Dict[str, List[int]] = {}
    for i, src in enumerate(p.tests):
        tables.setdefault(src.get("target") or "other", []).append(i)

    def work(job: jobs.Job) -> Dict[str, Any]:
        from ..services import ai_reliability_exec_service as ex
        entries: List[Optional[Dict[str, Any]]] = [None] * len(tests)
        live: List[Any] = []
        job.on_cancel(lambda: [c.cancel() for c in list(live[-1:])])

        def register(conn: Any) -> None:
            live.append(conn)
            if job.cancelled():                 # cancel arrived between the check and the connection: stop this statement now
                try:
                    conn.cancel()
                except Exception:               # noqa: BLE001
                    pass
        job.phase("Running approved tests", 0, len(tests))
        done = 0
        for tname, idxs in tables.items():
            job.event(f"Table {tname}", table=tname)
            for i in idxs:
                job.check()
                if is_demo():
                    raw = demo.ai_evaluate_tests([tests[i]], None, None, links)[0]
                else:
                    sc = {"id": i, "env": p.env, "connection": p.connection, "sql": tests[i].get("sql") or "", "expected_result": tests[i].get("expected") or "0 rows",
                          "type": (tests[i].get("category") or "").upper(), "db_links": links, "on_connection": register}
                    try:
                        raw = ex.run_one_scenario(sc)
                    finally:
                        del live[:]
                    job.beat()
                e = {**glean_prompt.make_entry(tests[i], raw), "target": p.tests[i].get("target"), "kind": p.tests[i].get("kind")}
                entries[i] = e
                job.keep(e)
                done += 1
                job.phase("Running approved tests", done, len(tests))
        return {"entries": [e for e in entries if e], "approval": rec, "tables": {t: len(ix) for t, ix in tables.items()}}
    return _start_job("s2tm_run", user, ["Running approved tests"], work, meta={"label": "S2TM: running approved tests", "path": "/ai/s2tm"})


# ------------------------------------------------------------------ report
@router.post("/report")
def report(run_: Dict[str, Any], fmt: str = Query("html", pattern="^(html|pdf|xlsx|pptx|docx)$"), layout: str = Query("simple", pattern="^(simple|classic)$"),
           palette: str = Query("spectrum"), theme: str = Query("light", pattern="^(light|dark)$"), user=Depends(current_user)) -> Response:
    if layout == "simple" or fmt == "docx":                           # the plain test report; layout=classic keeps the earlier long report
        try:
            body, media, name = test_report.build(run_, "s2tm", fmt, palette, theme)
            return Response(body, media_type=media, headers={"Content-Disposition": f'attachment; filename="{_safe_name(name)}"'})
        except Exception as exc:                                      # noqa: BLE001
            if fmt == "docx":
                raise HTTPException(500, f"Could not build the DOCX report: {exc}") from exc
            log.warning("test report failed (%s); using the earlier layout", type(exc).__name__)
    body = report_kit.build(_model(run_), fmt)
    stem = "".join(ch if ch.isalnum() else "_" for ch in (run_.get("doc", {}).get("name") or "s2tm")).strip("_").lower()[:60]
    return Response(body, media_type=report_kit.MEDIA[fmt], headers={"Content-Disposition": f'attachment; filename="s2tm_{_safe_name(stem)}.{fmt}"'})


def _model(r: Dict[str, Any]) -> Dict[str, Any]:
    B = report_kit.B
    findings = r.get("findings") or []
    gl = r.get("glean") or {}
    entries = r.get("entries") or []
    ap = r.get("approval") or {}
    n = {k: sum(1 for e in entries if e.get("status") == k) for k in ("pass", "fail", "error")}
    sev = {k: sum(1 for f in findings if f.get("severity") == k) for k in ("critical", "high", "medium", "low")}
    verified = [d for d in gl.get("discrepancies") or [] if d.get("verified")]
    unverified = [d for d in gl.get("discrepancies") or [] if not d.get("verified")]
    cases = []
    for e in entries:
        lab, col = report_kit.case_label(e.get("status"))
        cases.append({"id": e.get("id"), "title": e.get("title"), "label": lab, "color": col, "meta": f"{e.get('target') or ''} · {e.get('category')} · {e.get('severity')}",
                      "expected": e.get("expected"), "observed": e.get("error") or e.get("observed"), "sql": e.get("sql"),
                      "columns": (e.get("sample") or {}).get("columns"), "rows": (e.get("sample") or {}).get("rows"), "original": e.get("original")})
    doc = r.get("doc") or {}
    sections = [
        {"title": "Document", "intro": f"{doc.get('name', '')} ({doc.get('kind', '')}): {len(r.get('rows') or [])} mapping rows read by the Studio.",
         "blocks": [{"type": "table", "sheet": "Mapping", "columns": ["Row", "Where", "Target", "Target column", "Source", "Source column", "Transformation", "Logic"],
                     "rows": [[m.get("id"), m.get("where"), f"{m.get('target_schema', '')}.{m.get('target_table', '')}", m.get("target_column"),
                               f"{m.get('source_schema', '')}.{m.get('source_table', '')}", m.get("source_column"), m.get("transformation"), m.get("logic_sql")] for m in r.get("rows") or []]}]},
        {"title": "Discrepancies found by the Studio", "intro": "Deterministic checks in Python: types, lengths, nulls, duplicates, keys, testability" + (", and the database catalog." if r.get("catalog_checked") else "."),
         "blocks": [{"type": "table", "sheet": "Studio findings", "tone_col": 1, "columns": ["ID", "Severity", "Type", "Where", "Target", "Finding", "Recommendation"],
                     "rows": [[f["id"], f["severity"], f["type"], f["where"], f["target"], f["message"], f["recommendation"]] for f in findings]}]},
    ]
    if gl:
        sections.append({"title": "Claude's review", "intro": "Only items that cite real rows and names are shown as findings; the rest are listed as unverified.",
                         "blocks": ([{"type": "table", "sheet": "Claude findings", "tone_col": 1, "columns": ["ID", "Severity", "Type", "Where", "Finding", "Recommendation"],
                                      "rows": [[d["id"], d["severity"], d["type"], d["where"], d["message"], d["recommendation"]] for d in verified]}] if verified else [])
                         + ([{"type": "bullets", "items": [f"{d['message']} ({d['why_unverified']})" for d in unverified], "tone": "warn"}] if unverified else [])
                         + ([{"type": "bullets", "items": gl.get("improvements") or []}] if gl.get("improvements") else [])})
        if gl.get("logic"):
            sections.append({"title": "Logic written by Claude", "blocks": [{"type": "table", "sheet": "Logic", "tone_col": 3, "columns": ["Row", "Where", "Target column", "Check", "Logic SQL", "Explanation"],
                                                                            "rows": [[x["row"], x["where"], x["target_column"], "valid" if x["valid"] else "unverified", x["logic_sql"], x["explanation"] or x["issue"]] for x in gl["logic"]]}]})
    if r.get("removed"):
        sections.append({"title": "Tables removed from this test", "intro": "These tables were taken out by the reviewer. Their workbook rows are still in the Mapping sheet, but no reconciliation SQL was written or run for them.",
                         "blocks": [{"type": "bullets", "items": [str(x) for x in clean_removed(r.get("removed"))]}]})
    if ap:
        sections.append({"title": "Review and approval", "blocks": [{"type": "text", "text": f"{ap.get('count')} statements approved by {ap.get('by')} on {ap.get('at')} in {ap.get('env')} (approval {ap.get('id')}). {ap.get('note') or ''}"},
                                                                     {"type": "bullets", "items": [f"Schema {k} → {v}" for k, v in (ap.get("schemas") or {}).items() if v] + [f"{k} via database link {v}" for k, v in (ap.get("links") or {}).items() if v] or ["No schema changes or database links."]}]})
    if cases:
        sections.append({"title": "Reconciliation tests: SQL that ran and its result", "intro": f"{n['pass']} passed · {n['fail']} failed · {n['error']} could not run. Read-only; only the approved SQL ran.",
                         "blocks": [{"type": "cases", "items": cases, "sheet": "Tests"}]})
    return {"title": f"S2TM review: {doc.get('name', '')}", "kind": "S2TM requirement review", "subtitle": f"{datetime.now().strftime('%Y-%m-%d %H:%M')} · {len(r.get('rows') or [])} mapping rows",
            "banner": {"text": f"{len(findings)} Studio findings ({sev['critical']} critical, {sev['high']} high), {len(verified)} from Claude"
                       + (f"; {n['pass']} of {len(entries)} reconciliation tests passed." if entries else "; reconciliation tests not run yet.")},
            "kpis": [("Mapping rows", len(r.get("rows") or []), B["blue"]), ("Critical + high", sev["critical"] + sev["high"], B["bad"]),
                     ("Claude findings", len(verified), B["violet"]), ("Tests passed", n["pass"], B["ok"]), ("Tests failed", n["fail"], B["bad"])],
            "sections": sections}
