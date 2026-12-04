"""Configurator "Generate with AI" (/api/v1/studio/ai). See docs/config-ai-generation.md and services/config_ai.py.

  GET  /studio/ai/options    the person's engine (Claude | Kiro) and the limits (samples, targets, batch size)
  POST /studio/ai/preview    "what will be sent": every sample by name with its size, the ones left out and why, the targets as read
  POST /studio/ai/generate   kind = config | update | delete -> drafts. Nothing is saved and no statement is executed here:
                             a config draft fills the normal form and is saved through the normal Save (POST /studio/configs/bulk, its role
                             checks, lint gate and audit); statements are text for the SQL studio's review, as its own scripts are.

Every generation is audited (who, engine, environment, sample names, counts; never content), rate limited per person, and its usage is recorded
by the engine (app/ai/engine.py). A non-administrator never receives dollars.
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import rate_limit
from ..ai import engine as ai_engine
from ..auth import current_user
from ..database import get_current_env, list_metadata_connections
from ..services import config_ai, config_inventory, config_lint, repository
from ..utils.logger import get_logger

router = APIRouter(prefix="/studio/ai", tags=["studio-ai"])
log = get_logger("studio-ai")
MAX_TEXT = 60_000


class SampleKey(BaseModel):
    workflow_nm: str = Field(max_length=200)
    mapping_nm: str = Field(max_length=200)
    job_nm: str = Field(max_length=200)
    connection: Optional[str] = None


class Pasted(BaseModel):
    name: str = Field("pasted sample", max_length=200)
    text: str = Field("", max_length=400_000)


class Target(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    details: str = Field("", max_length=1000)


class GenRequest(BaseModel):
    kind: Literal["config", "update", "delete"] = "config"
    framework: Literal["eh", "s3"] = "eh"
    samples: List[SampleKey] = Field(default_factory=list, max_length=50)
    pasted: List[Pasted] = Field(default_factory=list, max_length=20)
    instructions: str = Field("", max_length=MAX_TEXT)
    targets_text: str = Field("", max_length=MAX_TEXT)
    targets: Optional[List[Target]] = None
    several: bool = False                  # no target list, but the requirements describe several configs
    examples: str = Field("", max_length=MAX_TEXT)   # update / delete: statements pasted as a style example
    connection: Optional[str] = None


def _conn(body: GenRequest) -> Optional[str]:
    return body.connection or next((s.connection for s in body.samples if s.connection), None) or (list_metadata_connections(get_current_env()) or [None])[0]


def _samples(body: GenRequest) -> Dict[str, Any]:
    """The samples as they may be sent, plus the keys that were not found. Only configs the person can read in the current environment."""
    out: List[Dict[str, Any]] = []
    missing: List[str] = []
    rows: List[Dict[str, Any]] = []
    for k in body.samples:
        row = repository.get_config(k.workflow_nm, k.mapping_nm, k.job_nm, connection=k.connection)
        if not row or not isinstance(row.get("config_json"), dict):
            missing.append(k.mapping_nm or k.job_nm)
            continue
        cfg = row["config_json"]
        fw = config_lint.framework_of(cfg, row.get("mapping_nm", ""), row.get("job_nm", ""))
        out.append(config_ai.prepare_sample(row.get("mapping_nm") or row.get("job_nm") or k.job_nm, cfg, fw,
                                            {c: row.get(c) for c in ("workflow_nm", "mapping_nm", "job_nm", "subject_area", "is_active")}))
        rows.append({"workflow_nm": row.get("workflow_nm"), "mapping_nm": row.get("mapping_nm"), "job_nm": row.get("job_nm")})
    for p in body.pasted:
        out.extend(config_ai.pasted_samples(p.text, p.name or "pasted sample"))
    auto: List[str] = []
    if body.kind == "config" and not out:
        # Nobody chose a sample: read a few existing configs of this framework from the metadata table, so the draft follows the team's real conventions
        # (recipients, thresholds, the DQ SQL shape) instead of the registry defaults alone.
        try:
            brief = config_ai.read_brief(body.instructions, body.framework)
            for row in config_ai.pick_samples(repository.list_all(framework=body.framework, connection=_conn(body), max_rows=400), brief, body.framework):
                nm = row.get("mapping_nm") or row.get("job_nm") or "config"
                out.append(config_ai.prepare_sample(nm, row["config_json"], body.framework, {c: row.get(c) for c in ("workflow_nm", "mapping_nm", "job_nm", "subject_area", "is_active")}))
                auto.append(str(nm))
        except Exception:  # noqa: BLE001 - samples are a help, never a condition: the draft is still written from the registry
            auto = []
    return {"samples": out, "missing": missing, "rows": rows, "auto": auto}


def _facts(body: GenRequest, conn: Optional[str], env: str, targets: List[Dict[str, str]]) -> Dict[str, Any]:
    """For one config: the facts the requirements state and the columns of the table its DQ SQL reads (catalog, read-only). Several configs: nothing."""
    if body.kind != "config" or targets or body.several:
        return {"brief": {}, "block": "", "notes": [], "built": {}}
    brief = config_ai.read_brief(body.instructions, body.framework)
    cols: List[Dict[str, Any]] = []
    notes: List[str] = []
    of = keys = ""
    if brief.get("target"):
        from ..services import oracle_metadata
        for tab in [t for t in (brief.get("source"), brief.get("named"), brief.get("target")) if t]:
            try:
                cols = oracle_metadata.get_columns(brief["schema"], tab, connection=conn, env=env)
            except Exception:  # noqa: BLE001
                cols = []
            if cols:
                of = f"{brief['schema']}.{tab}"
                try:
                    pk = [str(c) for c in oracle_metadata.get_primary_keys(brief["schema"], tab, connection=conn) or []]
                except Exception:  # noqa: BLE001
                    pk = []
                if pk:
                    keys = f"PRIMARY KEY OF {of} (from the catalog): {', '.join(pk)}. The duplicate check of dq_sql partitions by these columns unless the requirements name others."
                    notes.append(f"The primary key of {of} ({', '.join(pk)}) was read from the catalog for the duplicate check.")
                notes.append(f"The {len(cols)} columns of {of} were read from the catalog and given to the model for the DQ SQL.")
                break
        if not cols:
            notes.append(f"The columns of {brief['schema']}.{brief.get('named') or brief['target']} could not be read on this connection, so the DQ SQL was written without them. Check it.")
    built: Dict[str, Any] = {}
    try:
        from ..services import config_scanner
        code = config_scanner.code_facts(body.framework)
    except Exception:  # noqa: BLE001
        code = {}
    if brief.get("target"):
        # What the stored configs agree on, put together for this table before the model is asked (services/config_inventory.py).
        try:
            inv = config_inventory
            kind = inv.kind_for(brief, body.framework, body.instructions)
            built = inv.assemble(inv.load(body.framework, conn, env), kind, brief["target"], inv.given_from(brief, body.framework, kind))
            if not built.get("n"):
                built = {}
        except Exception:  # noqa: BLE001 - a help, never a condition: without it the draft is written from the registry and the samples
            built = {}
    block = "\n\n".join(x for x in (config_ai.brief_block(brief, cols, of), keys, config_inventory.code_block(code), config_inventory.prompt_block(built) if built else "") if x)
    return {"brief": brief, "block": block, "notes": notes, "built": built, "code": code}


def _targets(body: GenRequest) -> List[Dict[str, str]]:
    t = [x.model_dump() for x in body.targets] if body.targets else config_ai.parse_targets(body.targets_text)
    cap = config_ai.max_targets()
    if len(t) > cap:
        raise HTTPException(400, f"At most {cap} configurations per request ({len(t)} were asked for). Split the list.")
    return t


def _table(conn: Optional[str]) -> str:
    return repository._full_table(conn)  # noqa: SLF001 - the table the repository itself reads and writes


def _plan(body: GenRequest, engine: str, env: str) -> Dict[str, Any]:
    """Everything except the model call: samples (fitted to the prompt budget), targets, the fixed part of the prompt."""
    got = _samples(body)
    targets = _targets(body) if body.kind == "config" else []
    conn = _conn(body)
    if body.kind == "config":
        fixed = config_ai.build_config_prompt(body.framework, env, [], body.instructions, targets[:config_ai.batch_size()] or None, config_ai.max_targets() if body.several else 1)
    else:
        fixed = config_ai.build_statement_prompt(body.kind, _table(conn), env, [], body.instructions, body.examples)
    room = config_ai.prompt_budget(engine) - len(fixed) - 1500
    sent, left = config_ai.fit_samples(got["samples"], room)
    return {"sent": sent, "left": left, "missing": got["missing"], "rows": got["rows"], "targets": targets, "conn": conn, "fixed_chars": len(fixed), "room": max(room, 0),
            "auto": [n for n in got.get("auto") or [] if any(x["name"] == n for x in sent)]}


@router.get("/options")
def options(user=Depends(current_user)) -> Dict[str, Any]:
    st = ai_engine.status(user["email"])
    return {"engine": st["engine"], "engine_label": st["label"], "ok": st["ok"], "demo": st["demo"], "reason": st["reason"], "connect": st["connect"], "locked": st["locked"],
            "max_samples": config_ai.max_samples(), "max_targets": config_ai.max_targets(), "batch_size": config_ai.batch_size(),
            "prompt_chars": config_ai.prompt_budget(st["engine"]), "env": get_current_env()}


@router.get("/inventory")
def inventory(framework: Literal["eh", "s3"] = "eh", connection: Optional[str] = None, measure: bool = False, fresh: bool = False,
              user=Depends(current_user)) -> Dict[str, Any]:
    """What the stored configs of one framework agree on and, with measure=true, how often a config rebuilt from the others is identical key by key.
    Read-only: the metadata table is read, nothing is written."""
    rate_limit.hit("config_ai.user", user["email"])
    env = get_current_env()
    conn = connection or (list_metadata_connections(env) or [None])[0]
    try:
        items = config_inventory.load(framework, conn, env, fresh=fresh)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"The stored configs could not be read: {exc}") from None
    from ..services import config_scanner
    facts = config_scanner.code_facts(framework)
    out: Dict[str, Any] = {"env": env, "framework": framework, "table": _table(conn), **config_inventory.summary(items), "stored": False,
                           "code": {"uploaded": config_scanner.code_status().get(framework), "defaults": len(facts.get("defaults") or {}),
                                    "choices": len(facts.get("choices") or {})}}
    if measure:
        out["measured"] = config_inventory.score(items)
    return out


@router.post("/preview")
def preview(body: GenRequest, user=Depends(current_user)) -> Dict[str, Any]:
    """What would be sent, without sending anything: no model call, no usage."""
    eng = ai_engine.current(user["email"])
    env = get_current_env()
    p = _plan(body, eng, env)
    return {"engine": eng, "engine_label": ai_engine.LABEL[eng], "env": env, "kind": body.kind, "samples": config_ai.describe(p["sent"], p["left"]),
            "left_out": [s["name"] for s in p["left"]], "missing": p["missing"], "targets": p["targets"], "sample_chars": sum(s["chars"] for s in p["sent"]),
            "prompt_chars": p["fixed_chars"] + sum(s["chars"] for s in p["sent"]), "budget_chars": config_ai.prompt_budget(eng),
            "batches": max(1, -(-len(p["targets"]) // config_ai.batch_size())) if body.kind == "config" else 1, "auto_samples": p["auto"],
            "table": _table(p["conn"]) if body.kind != "config" else None,
            "sends": ["the field registry contract (allowed keys, types, required, defaults)", "the samples listed here, with credential keys removed and secrets redacted",
                      "your requirements and targets as typed"]}


def _fail(exc: ai_engine.EngineError) -> HTTPException:
    return HTTPException(exc.status if exc.status != 499 else 502, exc.detail())


def _demo_reply(body: GenRequest, sent: List[Dict[str, Any]], targets: List[Dict[str, str]], rows: List[Dict[str, Any]], table: str) -> str:
    """DEMO mode has no model: a deterministic stand-in so the whole review flow can be tried. It says so in its notes."""
    import json
    note = "DEMO mode: built without a model, from your first sample of this framework. Connect Claude or Kiro on a live server for real generation."
    if body.kind == "config":
        same = [x for x in sent if x.get("kind") == "config" and x.get("framework") == body.framework]      # a sample of the other framework teaches the wrong shape
        base = json.loads(same[0]["text"]) if same else ({"mode": "TABLE_TO_S3"} if body.framework == "s3" else {"load": {"type": "A"}})
        out = []
        for t in targets or [{"name": "new config", "details": ""}]:
            cfg = json.loads(json.dumps(base))
            name = t["name"].split(".")[-1].upper()
            if body.framework == "eh":
                cfg.setdefault("target", {})["table"] = name
                for k in ("source", "error"):
                    (cfg.get(k) or {}).pop("table", None)
                unsure = ["dq_sql"] if cfg.get("dq_sql") else []
            else:
                cfg.setdefault("table_to_s3_config", {}).setdefault("source", {})["table"] = t["name"].upper() if "." in t["name"] else f"CHARTER.{name}"
                unsure = ["table_to_s3_config.source.watermark_column"]
            out.append({"name": t["name"], "config": cfg, "notes": [note], "assumptions": ["Everything except the table follows the first sample."], "unsure": unsure})
        return json.dumps({"configs": out, "notes": [note]})
    q = lambda v: "'" + str(v or "").replace("'", "''") + "'"  # noqa: E731
    stmts = []
    for r in rows:
        where = f"WORKFLOW_NM = {q(r['workflow_nm'])} AND MAPPING_NM = {q(r['mapping_nm'])} AND JOB_NM = {q(r['job_nm'])}"
        sql = f"DELETE FROM {table} WHERE {where}" if body.kind == "delete" else f"UPDATE {table} SET IS_ACTIVE = 'N', LAST_UPD_DTTM = SYSTIMESTAMP WHERE {where}"
        stmts.append({"sql": sql, "target": r["job_nm"], "why": note})
    return json.dumps({"statements": stmts, "notes": [note]})


def _edits(found: List[Dict[str, Any]], body: GenRequest, rows: List[Dict[str, Any]], user) -> List[Dict[str, Any]]:
    """Changes inside CONFIG_JSON that the model proposed as operations. Each is tried here as a DRY RUN of Bulk update against the config as it is stored
    (so nothing the model was not shown, such as a credential, can be lost), and comes back with what would change. Nothing is written: the page applies an
    edit through the same Bulk update call (/studio/configs/patch), with its checks, its optimistic lock and its audit entry."""
    from . import studio
    from ..security import redact as _redact
    known = {(r["workflow_nm"], r["mapping_nm"], r["job_nm"]): r for r in rows}
    conn_of = {(k.workflow_nm, k.mapping_nm, k.job_nm): k.connection for k in body.samples}
    out: List[Dict[str, Any]] = []
    for e in found:
        key3 = (e["workflow_nm"], e["mapping_nm"], e["job_nm"])
        if key3 not in known:                                             # a single selected config may be named by its job alone
            by_job = [k for k in known if k[2] == e["job_nm"]] if e["job_nm"] else []
            key3 = by_job[0] if len(by_job) == 1 else key3
        item: Dict[str, Any] = {"key": {"workflow_nm": key3[0], "mapping_nm": key3[1], "job_nm": key3[2], "connection": conn_of.get(key3)},
                                "target": key3[2] or key3[1], "why": e.get("why") or "", "ops": e.get("ops") or [], "ok": False, "changes": [], "notes": [], "error": e.get("error")}
        if not item["error"] and key3 not in known:
            item["error"] = "This is not one of the configs you selected."
        if not item["error"]:
            try:
                res = studio.patch(studio.PatchRequest(keys=[studio.Key(**item["key"])], ops=[studio.PatchOp(**o) for o in item["ops"]], dry_run=True), user)["results"][0]
            except HTTPException as exc:
                res = {"ok": False, "error": str(exc.detail)}
            except Exception as exc:  # noqa: BLE001
                res = {"ok": False, "error": f"The edit could not be tried: {type(exc).__name__}"}
            item["notes"] = list(res.get("notes") or [])
            if not res.get("ok"):
                item["error"] = res.get("error") or "The config would not pass its checks after this edit."
            elif not res.get("changed_paths"):
                item["error"] = "Nothing would change: " + ("; ".join(item["notes"]) or "the config already has these values") + "."
            else:
                item["ok"] = True
                for path in res["changed_paths"][:60]:
                    if path.startswith("@"):
                        col = path[1:]
                        item["changes"].append({"path": path, "before": (res.get("columns_before") or {}).get(col), "after": (res.get("columns") or {}).get(col)})
                    else:
                        pair, _f = _redact.redact_obj({"before": studio._get(res["before"], path), "after": studio._get(res["after"], path)}, pii="grouped")   # noqa: SLF001
                        item["changes"].append({"path": path, **pair})
        out.append(item)
    return out


def _count(sql: str, conn: Optional[str], env: str, email: str) -> Dict[str, Any]:
    """Row-count preview: a SELECT COUNT with the statement's WHERE, through the read-only guard. Never the statement itself."""
    from ..demo import is_demo
    from ..services.sql_safety import SqlSafetyError, guard_select_only
    try:
        guard_select_only(sql)
        if is_demo():
            from ..services import bulk_script
            res = bulk_script.demo_select(sql, conn, 1)
        else:
            if not conn:
                return {"row_count": None, "count_note": "No metadata connection in this environment: the row count was not checked."}
            from ..services.adhoc_sql_service import exec_adhoc_sql
            res = exec_adhoc_sql(env, conn, "", sql, fetch_limit=1, user_email=email)
    except SqlSafetyError as exc:
        return {"row_count": None, "count_note": f"The row count was not checked: {exc}"}
    except Exception as exc:  # noqa: BLE001 - a preview that cannot run never fails the generation
        log.warning("config-ai count failed: %s", exc.__class__.__name__)
        return {"row_count": None, "count_note": "The row count could not be checked on this connection."}
    if not res.get("ok") or not res.get("rows"):
        return {"row_count": None, "count_note": f"The row count could not be checked: {str(res.get('error_message') or 'no result')[:200]}"}
    try:
        return {"row_count": int(list(res["rows"][0].values())[0])}
    except (TypeError, ValueError, IndexError):
        return {"row_count": None, "count_note": "The row count could not be read."}


def _audit(user: Dict[str, Any], env: str, detail: Dict[str, Any]) -> None:
    try:
        from ..platform import store
        store.audit("config_ai", "GENERATED", actor=user["email"], env=env, object_type="config_ai", detail=detail)
    except Exception:  # noqa: BLE001
        log.exception("config-ai audit failed")


@router.post("/generate")
def generate(body: GenRequest, user=Depends(current_user)) -> Dict[str, Any]:
    email = user["email"]
    rate_limit.hit("config_ai.user", email)
    env = get_current_env()
    st = ai_engine.status(email)
    eng = st["engine"]
    demo = bool(st["demo"])
    if not demo and not st["ok"]:
        raise HTTPException(409, {"message": st["reason"], "code": "connect_required" if st["installed"] else "not_installed", "engine": eng,
                                  "engine_label": st["label"], "connect": st["connect"]})
    if body.kind != "config" and not body.samples:
        raise HTTPException(400, "Choose the configs to write statements for.")
    p = _plan(body, eng, env)
    typed = "\n".join(x for x in (body.instructions, body.targets_text, body.examples) if x.strip())
    mentioned = typed + "\n" + "\n".join(s["text"] for s in p["sent"])
    t0 = time.time()
    out: Dict[str, Any] = {"kind": body.kind, "engine": "demo" if demo else eng, "engine_label": "Demo responder" if demo else st["label"], "env": env, "framework": body.framework,
                           "samples": config_ai.describe(p["sent"], p["left"]), "left_out": [s["name"] for s in p["left"]], "missing_samples": p["missing"],
                           "notes": [], "batches": [], "partial": False, "model": "", "cost_usd": 0.0, "tokens": 0,
                           # what THIS request used, for the page: it starts at zero on every generation
                           "usage": {"input": 0, "cached": 0, "output": 0, "total": 0, "calls": 0, "estimated": False}}
    table = _table(p["conn"]) if body.kind != "config" else ""

    def call(prompt: str, purpose: str) -> str:
        if demo:
            raise RuntimeError("demo")
        r = ai_engine.complete(email, prompt, system=config_ai.SYSTEM, timeout=600, purpose=purpose, env=env, typed=typed or None, reason=f"Configurator: generate {body.kind}")
        out["model"] = r.get("model") or out["model"]
        out["cost_usd"] += float(r.get("cost_usd") or 0)
        u = r.get("usage") or {}
        use = out["usage"]
        use["calls"] += 1
        if u.get("input_tokens") or u.get("output_tokens"):               # the engine reported them (Claude)
            use["input"] += int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0)
            use["cached"] += int(u.get("cache_read_input_tokens") or 0)
            use["output"] += int(u.get("output_tokens") or 0)
        else:                                                             # Kiro reports none: about four characters a token, and the page says it is an estimate
            use["estimated"] = True
            use["input"] += (len(prompt) + len(config_ai.SYSTEM)) // 4
            use["output"] += len(r.get("text") or "") // 4
        use["total"] = use["input"] + use["cached"] + use["output"]
        out["tokens"] = use["total"]
        return r["text"]

    if body.kind == "config":
        size = config_ai.batch_size()
        targets = p["targets"]
        groups: List[Optional[List[Dict[str, str]]]] = [targets[i:i + size] for i in range(0, len(targets), size)] if targets else [None]
        drafts: List[Dict[str, Any]] = []
        facts = _facts(body, p["conn"], env, targets)
        if p["auto"]:
            out["notes"].append(f"You chose no samples, so {len(p['auto'])} existing {body.framework.upper()} config(s) were read from {_table(p['conn'])} as samples: " + ", ".join(p["auto"]) + ".")
        out["notes"] += facts["notes"]
        out["auto_samples"] = p["auto"]
        for bi, grp in enumerate(groups, 1):
            b = {"index": bi, "of": len(groups), "targets": [t["name"] for t in (grp or [])], "ok": False, "error": None}
            out["batches"].append(b)
            try:
                text = _demo_reply(body, p["sent"], grp or [], [], "") if demo else call(
                    config_ai.build_config_prompt(body.framework, env, p["sent"], body.instructions, grp, config_ai.max_targets() if body.several else 1, facts=facts["block"]), "config-generate")
            except ai_engine.EngineError as exc:
                if bi == 1:                                              # nothing was produced: the page shows the error (and the connect link)
                    raise _fail(exc) from None
                b["error"] = str(exc)                                    # a later batch failed: what was generated so far is kept
                out["partial"] = True
                for g in groups[bi - 1:]:
                    drafts += [{"name": t["name"], "ok": False, "error": f"Not generated: {exc}", "config": None, "unsure": [], "dropped": [], "missing_required": [],
                                "notes": [], "assumptions": [], "identity": {}, "lint": None} for t in (g or [])]
                break
            try:
                entries, notes = config_ai.read_configs(text)
            except ValueError as exc:
                b["error"] = f"The reply could not be read as JSON ({exc})"
                out["partial"] = True
                drafts += [{"name": t["name"], "ok": False, "error": b["error"], "config": None, "unsure": [], "dropped": [], "missing_required": [], "notes": [],
                            "assumptions": [], "identity": {}, "lint": None} for t in (grp or [{"name": "config"}])]
                continue
            out["notes"] += notes
            cap = len(grp) if grp else (config_ai.max_targets() if body.several else 1)
            if len(entries) > cap:
                out["notes"].append(f"The model returned {len(entries)} configs; the first {cap} were kept.")
                entries = entries[:cap]
            fixed_notes = [config_ai.apply_brief(e, facts["brief"]) for e in entries] if facts["brief"] else [[] for _ in entries]
            built = facts.get("built") or {}
            filled = [config_inventory.fill(e, built) if built else [] for e in entries]
            if built:
                mentioned += "\n" + json.dumps(built["config"], ensure_ascii=False)     # values taken from stored configs are not inventions
            got = [config_ai.validate_config(e, body.framework, env, mentioned) for e in entries]
            for g_, fx, added in zip(got, fixed_notes, filled):
                if fx and g_.get("ok"):
                    g_["notes"] = list(g_.get("notes") or []) + fx
                if g_.get("ok") and facts.get("code"):
                    g_["notes"] = list(g_.get("notes") or []) + config_inventory.code_notes(g_.get("config"), facts["code"])
                if built and g_.get("ok"):
                    conf = config_inventory.rate(g_.get("config"), built, g_.get("unsure"), added)
                    if conf:
                        g_["notes"] = list(g_.get("notes") or []) + conf.pop("notes")
                        g_["confidence"] = conf
            if grp:                                                      # one draft per target, in the person's order; a target the model skipped is said
                for i, t in enumerate(grp):
                    if i < len(got):
                        got[i]["name"] = t["name"]
                    else:
                        got.append({"name": t["name"], "ok": False, "error": "The model returned no config for this target.", "config": None, "unsure": [], "dropped": [],
                                    "missing_required": [], "notes": [], "assumptions": [], "identity": {}, "lint": None})
            drafts += got
            b["ok"] = True
        try:
            existing = [(r.get("workflow_nm"), r.get("mapping_nm"), r.get("job_nm")) for r in repository.list_all()] if any(d.get("identity") for d in drafts) else []
        except Exception:  # noqa: BLE001 - the form checks the final names again; this is only the early flag
            existing = []
        config_ai.flag_duplicates(drafts, existing)
        out["drafts"] = drafts
        counts = {"targets": len(targets), "drafts": len(drafts), "ok": sum(1 for d in drafts if d.get("ok")), "failed": sum(1 for d in drafts if not d.get("ok")),
                  "dropped_keys": sum(len(d.get("dropped") or []) for d in drafts)}
    else:
        size = config_ai.batch_size() * 2
        sent, rows = p["sent"], p["rows"]
        picked = [s for s in sent if s.get("row", {}).get("job_nm")]
        groups2 = [picked[i:i + size] for i in range(0, len(picked), size)] or [[]]
        stmts: List[Dict[str, Any]] = []
        edits: List[Dict[str, Any]] = []
        extra = [s for s in sent if not s.get("row", {}).get("job_nm")]            # pasted text travels with every batch as context
        for bi, grp2 in enumerate(groups2, 1):
            b = {"index": bi, "of": len(groups2), "targets": [s["name"] for s in grp2], "ok": False, "error": None}
            out["batches"].append(b)
            try:
                text = _demo_reply(body, sent, [], [r for r in rows if r["job_nm"] in {s["row"].get("job_nm") for s in grp2}], table) if demo else call(
                    config_ai.build_statement_prompt(body.kind, table, env, grp2 + extra, body.instructions, body.examples), f"config-{body.kind}")
            except ai_engine.EngineError as exc:
                if bi == 1:
                    raise _fail(exc) from None
                b["error"] = str(exc)
                out["partial"] = True
                break
            try:
                entries2, notes, assumptions = config_ai.read_statements(text)
            except ValueError as exc:
                b["error"] = f"The reply could not be read as JSON ({exc})"
                out["partial"] = True
                continue
            out["notes"] += notes + [f"Assumed: {a}" for a in assumptions]
            for e in entries2:
                v = config_ai.validate_statement(e.get("sql") or "", body.kind, table, rows) if not e.get("error") else {"ok": False, "sql": "", "problems": [e["error"]], "count_sql": None, "keys": {}, "where": ""}
                item = {"sql": v["sql"], "target": e.get("target") or "", "why": e.get("why") or "", "ok": v["ok"], "problems": v["problems"], "keys": v["keys"], "count_sql": v["count_sql"]}
                if v["ok"]:
                    item.update(_count(v["count_sql"], p["conn"], env, email))
                stmts.append(item)
            edits += _edits(config_ai.read_edits(text), body, rows, user)
            b["ok"] = True
        out["statements"] = [s for s in stmts if s["ok"]]
        out["refused"] = [s for s in stmts if not s["ok"]]
        out["edits"] = edits
        out["table"] = table
        out["executes"] = False                                             # nothing here runs a statement; the script is reviewed and handed over as today
        counts = {"targets": len(picked), "statements": len(out["statements"]), "refused": len(out["refused"]), "edits": len(edits)}
    out["ms"] = int((time.time() - t0) * 1000)
    _audit(user, env, {"kind": body.kind, "engine": out["engine"], "framework": body.framework, "samples": [s["name"] for s in p["sent"]][:25],
                       "samples_left_out": len(p["left"]), "pasted": len(body.pasted), "partial": out["partial"], **counts})
    return ai_engine.public(out, user)
