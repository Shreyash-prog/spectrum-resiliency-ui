"""
Config Studio API (/api/v1/studio).

Whole-document, lossless config management for both frameworks:
  * registry + scanner     smart forms that follow the framework code
  * list / fetch / lint    everything the list, editor and SQL studio need
  * bulk create / update   many configs in one transaction, dry-run first
  * patch                  bulk "set / unset / find-replace" across configs
  * delete                 bulk delete with typed confirmation
  * dq parse / build       structural DQ SQL <-> rules

Writes are gated by the caller's role in the request environment
(X-EH-Env) and audited. CONFIG_JSON is stored exactly as edited - keys the
forms don't model are never dropped.
"""

from __future__ import annotations

import copy
import json
from collections import defaultdict
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field

from ..auth import current_user, require_permission, require_role
from ..config import settings
from ..database import list_metadata_connections, get_current_env
from ..platform import timing
from ..services import audit_logger, config_lint, config_patch, config_scanner, env_defaults, field_registry, repository
from ..services.config_normalize import normalize_config
from ..services.config_schema_introspector import invalidate_cache as invalidate_schema_cache
from ..services.dq_sql_structural import parse_dq_sql, regenerate
from ..utils.logger import get_logger

router = APIRouter(prefix="/studio", tags=["studio"])
log = get_logger("studio")

MAX_BULK = 500


# =========================================================================== models

class Key(BaseModel):
    workflow_nm: str
    mapping_nm: str
    job_nm: str
    connection: Optional[str] = None


class Item(BaseModel):
    workflow_nm: str = Field(min_length=1, max_length=200)
    mapping_nm: str = Field(min_length=1, max_length=200)
    job_nm: str = Field(min_length=1, max_length=200)
    subject_area: Optional[str] = "CHARTER"
    is_active: Literal["Y", "N"] = "Y"
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    config: Dict[str, Any]
    connection: Optional[str] = None
    expected_last_upd: Optional[str] = None
    framework: Optional[Literal["eh", "s3"]] = None


class BulkRequest(BaseModel):
    op: Literal["create", "update", "upsert"]
    items: List[Item]
    connection: Optional[str] = None
    dry_run: bool = True
    atomic: bool = True
    allow_warnings: bool = True


class PatchOp(BaseModel):
    op: Literal["set", "unset", "replace_text", "merge", "list_remove", "list_add", "list_update"]
    path: str = Field(description="dotted CONFIG_JSON path, or @is_active/@subject_area/@start_time/@end_time. For the list_* operations a segment may be * (every item)")
    value: Any = None
    match: Any = Field(default=None, description="list_remove / list_update: which items. Text or a number (the item, or any value of an object item, equals it, "
                                                 "ignoring case and white space), or an object of key/value pairs that must all match")
    find: Optional[str] = None
    replace: Optional[str] = None


class PatchRequest(BaseModel):
    keys: List[Key]
    ops: List[PatchOp]
    dry_run: bool = True
    atomic: bool = True


class DeleteRequest(BaseModel):
    keys: List[Key]
    confirm_text: str
    atomic: bool = True


class FetchRequest(BaseModel):
    keys: List[Key]


class LintRequest(BaseModel):
    items: List[Dict[str, Any]]


class TestRunRequest(BaseModel):
    config: Dict[str, Any]
    row: Dict[str, Any] = {}
    framework: Optional[Literal["eh", "s3"]] = None
    mode: Literal["mock", "live"] = "mock"
    connection: Optional[str] = None


class DqBuildRequest(BaseModel):
    structure: Dict[str, Any]
    rules: List[Dict[str, Any]]


class FieldEdit(BaseModel):
    changes: Dict[str, Any]


# =========================================================================== helpers

def _key_tuple(k) -> tuple:
    return (k["workflow_nm"], k["mapping_nm"], k["job_nm"])


def _row_cols(item: Item) -> Dict[str, Any]:
    return {"workflow_nm": item.workflow_nm.strip(), "mapping_nm": item.mapping_nm.strip(),
            "job_nm": item.job_nm.strip(), "subject_area": item.subject_area,
            "is_active": item.is_active, "start_time": item.start_time, "end_time": item.end_time}


def _primary_connection() -> Optional[str]:
    conns = list_metadata_connections(get_current_env())
    return conns[0] if conns else None


def _summary(row: Dict[str, Any], with_lint: bool = True) -> Dict[str, Any]:
    cfg = row.get("config_json") if isinstance(row.get("config_json"), dict) else {}
    fw = config_lint.framework_of(cfg, row.get("mapping_nm", ""), row.get("job_nm", ""))
    out = {
        "workflow_nm": row.get("workflow_nm"), "mapping_nm": row.get("mapping_nm"),
        "job_nm": row.get("job_nm"), "subject_area": row.get("subject_area"),
        "is_active": row.get("is_active"), "framework": fw,
        "start_time": _iso(row.get("start_time")), "end_time": _iso(row.get("end_time")),
        "create_dttm": _iso(row.get("create_dttm")), "last_upd_dttm": _iso(row.get("last_upd_dttm")),
        "last_upd_iso": row.get("last_upd_iso") or repository._ts_str(row.get("last_upd_dttm")),
        "connection": row.get("_source_db"),
        "size": row.get("config_json_length") or len(repository.config_text(cfg)),
        "parse_error": row.get("config_json_error"),
    }
    if fw == "eh":
        out.update({"load_type": (cfg.get("load") or {}).get("type"),
                    "source": _fq(cfg.get("source")), "target": _fq(cfg.get("target")),
                    "has_dq": bool(cfg.get("dq_sql"))})
    else:
        block = cfg.get("table_to_s3_config") or cfg.get("s3_to_s3_config") or {}
        out.update({"mode": cfg.get("mode"), "load_type": (block.get("load") or {}).get("type"),
                    "source": (block.get("source") or {}).get("table")
                    or (block.get("source_s3") or {}).get("s3_path"),
                    "target": ", ".join(d.get("name", "") for d in (block.get("target") or {}).get("destinations") or [])})
    if with_lint:
        # linting a config costs a few milliseconds; the list lints every row, so the counts are kept per row version for 10 minutes
        # (a row that is edited has a new update time and size, so it is linted again)
        import time as _t
        mk = (row.get("_source_db"), row.get("workflow_nm"), row.get("mapping_nm"), row.get("job_nm"), str(row.get("last_upd_dttm")), out["size"])
        hit = _LINT_MEMO.get(mk)
        if hit and _t.time() - hit[0] < 600:
            out["lint"] = hit[1]
        else:
            res = config_lint.lint(cfg, row, raw_text=row.get("config_json_raw"), framework=fw) if cfg else \
                {"counts": {"error": 1, "warning": 0, "info": 0}}
            out["lint"] = res["counts"]
            if len(_LINT_MEMO) > 20000:
                _LINT_MEMO.clear()
            _LINT_MEMO[mk] = (_t.time(), res["counts"])
    return out


_LINT_MEMO: Dict[Any, Any] = {}


def _fq(block) -> Optional[str]:
    if not isinstance(block, dict) or not block.get("table"):
        return None
    return f"{block.get('schema')}.{block['table']}" if block.get("schema") else block["table"]


def _iso(v):
    if v is None:
        return None
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


def _audit(user, action, key, before=None, after=None, extra=None):
    try:
        audit_logger.record(user=user["email"], action=action, workflow_nm=key[0], mapping_nm=key[1],
                            job_nm=key[2], before=before, after=after,
                            extra={"env": user.get("env"), **(extra or {})})
    except Exception:                                             # noqa: BLE001
        log.exception("audit failed")


def _set_path(cfg: Dict[str, Any], path: str, value: Any) -> None:
    parts = [p for p in path.split(".") if p]
    cur = cfg
    for p in parts[:-1]:
        if not isinstance(cur.get(p), dict):
            cur[p] = {}
        cur = cur[p]
    cur[parts[-1]] = value


def _unset_path(cfg: Dict[str, Any], path: str) -> bool:
    parts = [p for p in path.split(".") if p]
    cur = cfg
    for p in parts[:-1]:
        cur = cur.get(p) if isinstance(cur, dict) else None
        if cur is None:
            return False
    if isinstance(cur, dict) and parts[-1] in cur:
        del cur[parts[-1]]
        return True
    return False


def _changed_paths(a: Any, b: Any, prefix: str = "") -> List[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            p = f"{prefix}.{k}" if prefix else k
            if k not in a or k not in b:
                out.append(p)
            else:
                out.extend(_changed_paths(a[k], b[k], p))
        return out
    return [] if a == b else [prefix or "(root)"]


# =========================================================================== registry

@router.get("/registry")
def get_registry(user=Depends(current_user)):
    reg = field_registry.load()
    # email_defaults.yaml "from:" (one place to change it) overrides the registry's built-in sender
    sender = (settings.email_defaults or {}).get("from")
    if isinstance(sender, list):
        sender = sender[0] if sender else None
    if sender:
        import copy
        reg = copy.deepcopy(reg)
        for fw in (reg.get("frameworks") or {}).values():
            for f in fw.get("fields") or []:
                if str(f.get("path", "")).endswith("email.from") and not f.get("derive"):
                    f["default"] = sender
    # environment-driven defaults (S3 destinations, GPG keyring/recipient) for the env of this request
    cur_env = get_current_env()
    reg = {**reg, "constants": {**(reg.get("constants") or {}), **env_defaults.constants(cur_env)}}
    return {
        **reg,
        "env": env_defaults.norm_env(cur_env),
        "env_defaults": env_defaults.all_envs(),
        "email_defaults": {k: ",".join(v) if isinstance(v, list) else v
                           for k, v in (settings.email_defaults or {}).items()},
        "defaults": settings.defaults,
        "dropdowns": settings.dropdowns,
        "rules": settings.validation_rules,
        "sql_chunk_size": int(settings.app_studio().get("sql_chunk_size", 3999)),
        "metadata_connections": list_metadata_connections(get_current_env()),
        "scanner": {k: v for k, v in (settings.app_studio().get("scanner") or {}).items()
                    if k != "framework_sources"},
    }


@router.patch("/registry/{framework}/field")
def edit_field(framework: str, path: str, body: FieldEdit, user=Depends(require_role("ADMIN"))):
    try:
        f = field_registry.update_field(framework, path, body.changes, actor=user["email"])
    except KeyError as exc:
        raise HTTPException(404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    return {"ok": True, "field": f}


@router.delete("/registry/{framework}/field")
def reset_field(framework: str, path: str, user=Depends(require_role("ADMIN"))):
    field_registry.reset_field(framework, path)
    return {"ok": True}


@router.post("/scan")
async def run_scan(apply: Optional[bool] = Form(default=None),
                   eh_source: Optional[UploadFile] = File(default=None),
                   s3_source: Optional[UploadFile] = File(default=None),
                   user=Depends(require_role("ADMIN"))):
    """Scan now. Optionally upload a new framework .py to scan against."""
    uploads = {}
    for fw, f in (("eh", eh_source), ("s3", s3_source)):
        if f is not None:
            data = await f.read()
            if len(data) > 5 * 1024 * 1024:
                raise HTTPException(413, detail="framework source larger than 5 MB")
            uploads[fw] = data.decode("utf-8", errors="replace")
            try:                                          # kept on this server so later scans and config drafts read the same code
                config_scanner.store_code(fw, uploads[fw], user["email"], f.filename or "")
            except SyntaxError as exc:
                raise HTTPException(400, detail=f"{fw.upper()} framework source does not parse as Python: line {exc.lineno}") from None
            except ValueError as exc:
                raise HTTPException(400, detail=str(exc)) from None
    from starlette.concurrency import run_in_threadpool
    env = get_current_env()

    def _locked_scan():
        with field_registry.exclusive("daily-scan"):
            return config_scanner.scan(uploads=uploads or None, apply=apply,
                                       triggered_by=user["email"], env=env)
    return await run_in_threadpool(_locked_scan)


@router.get("/scan/history")
def scan_history(user=Depends(current_user)):
    return {"scans": field_registry.scan_history()}


@router.post("/scan/apply")
def apply_last_scan(user=Depends(require_role("ADMIN"))):
    last = field_registry.last_scan()
    if not last:
        raise HTTPException(404, detail="no scan to apply")
    if last.get("applied"):
        return {"ok": True, "already_applied": True}
    field_registry.apply_scan(last, actor=user["email"])
    last["applied"] = True
    field_registry.record_scan({**last, "triggered_by": f"apply:{user['email']}"})
    return {"ok": True}


# =========================================================================== read

_LIST_CACHE: Dict[Any, Any] = {}
_LIST_TTL = 20.0
MAX_PAGE = 200


@router.get("/configs")
def list_configs(response: Response, framework: Literal["eh", "s3", "all"] = "all", q: Optional[str] = None,
                 active: Optional[Literal["Y", "N"]] = None, lint: bool = True,
                 limit: Optional[int] = Query(None, ge=1), offset: int = Query(0, ge=0),
                 user=Depends(current_user)):
    """Configs with summaries + lint counts.

    Without `limit`: every config (bounded at 5000), for the UI's instant client-side filters and select-all across pages.
    With `limit` (up to 200, the Studio asks for 10; a larger number means the whole list): just that page, read in one small query, so the first rows of a list appear at once.
    The Studio asks for the page first and the full list behind it. A copy is kept for 20 s and dropped by any config write.
    Server-Timing says how long each part took and whether the copy was used.
    """
    import time as _t
    tm = timing.Timer()
    if limit and limit > MAX_PAGE:
        limit = None                       # asking for more than a page is asking for the whole list (what older callers sent)
    ck = (get_current_env(), framework, q or "", active or "", bool(lint), limit, offset, repository.write_version())
    hit = _LIST_CACHE.get(ck)
    if hit and _t.time() - hit[0] < _LIST_TTL:
        response.headers["Server-Timing"] = f'total;dur={tm.total_ms():.1f}, source;desc="cache"'
        return hit[1]
    if limit:
        res = repository.list_configs(search=q, active_only=(active == "Y"), framework=(None if framework == "all" else framework),
                                      limit=limit * 2 + 5, offset=offset)
        rows, total = res.get("items", []), int(res.get("total", 0) or 0)
        for r in rows:
            r["last_upd_iso"] = r.get("last_upd_iso") or repository._ts_str(r.get("last_upd_dttm"))   # noqa: SLF001
    else:
        rows, total = repository.list_all(search=q, active_only=(active == "Y")), None
    tm.mark("db")
    out = []
    for r in rows:
        s = _summary(r, with_lint=lint)
        if framework != "all" and s["framework"] != framework:
            continue
        if active and s["is_active"] != active:
            continue
        out.append(s)
    tm.mark("summarise")
    if limit:
        out = out[:limit]
    payload = {"env": get_current_env(), "total": total if (limit and total is not None) else len(out), "items": out, "partial": bool(limit)}
    if len(_LIST_CACHE) > 64:
        _LIST_CACHE.clear()
    _LIST_CACHE[ck] = (_t.time(), payload)
    response.headers["Server-Timing"] = tm.header("built")
    return payload


@router.get("/configs/one")
def get_one(workflow_nm: str, mapping_nm: str, job_nm: str, connection: Optional[str] = None,
            user=Depends(current_user)):
    row = repository.get_config(workflow_nm, mapping_nm, job_nm, connection=connection)
    if not row:
        raise HTTPException(404, detail="Configuration not found")
    return _full(row)


def _full(row: Dict[str, Any]) -> Dict[str, Any]:
    cfg = row.get("config_json") if isinstance(row.get("config_json"), dict) else {}
    s = _summary(row, with_lint=False)
    cfg = normalize_config(cfg, s["framework"])            # one key per meaning (DQ_SQL, select_columns, *_sql aliases)
    res = {"row": s, "config": cfg, "raw_text": row.get("config_json_raw"),
           "lint": config_lint.lint(cfg, row, raw_text=row.get("config_json_raw"), framework=s["framework"])}
    if s["framework"] == "eh" and cfg.get("dq_sql"):
        res["dq"] = parse_dq_sql(cfg["dq_sql"])
    return res


@router.post("/configs/fetch")
def fetch(body: FetchRequest, user=Depends(current_user)):
    if len(body.keys) > MAX_BULK:
        raise HTTPException(400, detail=f"at most {MAX_BULK} configs per request")
    out, missing = [], []
    for k in body.keys:
        row = repository.get_config(k.workflow_nm, k.mapping_nm, k.job_nm, connection=k.connection)
        if row:
            out.append(_full(row))
        else:
            missing.append(k.model_dump())
    return {"items": out, "missing": missing}


class EnvSide(BaseModel):
    env: str
    workflow_nm: str
    mapping_nm: str
    job_nm: str
    connection: Optional[str] = None


class EnvCompareRequest(BaseModel):
    left: EnvSide
    right: EnvSide


@router.post("/configs/compare-env")
def compare_across_envs(body: EnvCompareRequest, user=Depends(current_user)):
    """Read one config from each of two environments (e.g. QA vs PROD) and diff them.

    Read-only: both sides are SELECTs through ``repository.get_config``; nothing is written.
    The caller needs a role in BOTH environments (same check as switching to them)."""
    from ..auth import assert_env_access
    from ..services import config_env_compare
    for side in (body.left, body.right):
        assert_env_access(user, side.env)
    try:
        return config_env_compare.compare_envs(body.left.model_dump(), body.right.model_dump())
    except LookupError as exc:
        which = body.left if str(exc) == "left" else body.right
        raise HTTPException(404, detail=f"Not found in {which.env.upper()}: {which.mapping_nm}")


@router.post("/lint")
def lint_many(body: LintRequest, user=Depends(current_user)):
    res = []
    for it in body.items[:MAX_BULK]:
        cfg = it.get("config") or {}
        res.append(config_lint.lint(cfg, it.get("row") or {k: it.get(k) for k in
                                                           ("workflow_nm", "mapping_nm", "job_nm", "is_active")},
                                    framework=it.get("framework")))
    return {"results": res}


@router.get("/overview")
def overview(user=Depends(current_user)):
    rows = repository.list_all()
    by_fw = defaultdict(lambda: {"total": 0, "active": 0, "errors": 0, "warnings": 0})
    recent = []
    for r in rows:
        s = _summary(r)
        b = by_fw[s["framework"]]
        b["total"] += 1
        b["active"] += s["is_active"] == "Y"
        b["errors"] += 1 if s["lint"]["error"] else 0
        b["warnings"] += 1 if s["lint"]["warning"] else 0
        recent.append(s)
    recent.sort(key=lambda s: s.get("last_upd_iso") or "", reverse=True)
    return {"env": get_current_env(), "frameworks": dict(by_fw), "recent": recent[:12],
            "last_scan": field_registry.last_scan(),
            "metadata_connections": list_metadata_connections(get_current_env())}


# =========================================================================== write

def _validate_items(items: List[Item], allow_warnings: bool) -> List[Dict[str, Any]]:
    seen = set()
    results = []
    for it in items:
        k = (it.workflow_nm.strip(), it.mapping_nm.strip(), it.job_nm.strip())
        lint = config_lint.lint(it.config, _row_cols(it), framework=it.framework)
        errs = [i for i in lint["issues"] if i["severity"] == "error"]
        problem = None
        if k in seen:
            problem = "duplicate key in this batch"
        elif errs:
            problem = f"{len(errs)} validation error(s): " + "; ".join(f"{e['path']}: {e['message']}" for e in errs[:3])
        elif not allow_warnings and lint["counts"]["warning"]:
            problem = f"{lint['counts']['warning']} warning(s) and warnings are not allowed"
        seen.add(k)
        results.append({"key": dict(zip(("workflow_nm", "mapping_nm", "job_nm"), k)),
                        "lint": lint, "ok": problem is None, "error": problem})
    return results


@router.post("/configs/bulk")
def bulk(body: BulkRequest, user=Depends(current_user)):
    """Create / update / upsert many configs. Always dry-run first in the UI."""
    if not body.items:
        raise HTTPException(400, detail="no items")
    if len(body.items) > MAX_BULK:
        raise HTTPException(400, detail=f"at most {MAX_BULK} items per request")
    need = {"create": ["create"], "update": ["update"], "upsert": ["create", "update"]}[body.op]
    for perm in need:
        if perm not in user["permissions"]:
            raise HTTPException(403, detail=f"Your role in {user['env']} is {user['env_role']} - '{perm}' is not allowed")

    for it in body.items:
        it.config = normalize_config(it.config, it.framework)    # never write the duplicate/alias keys back
    results = _validate_items(body.items, body.allow_warnings)
    default_conn = body.connection or _primary_connection()
    plan = []
    for it, res in zip(body.items, results):
        conn = it.connection or default_conn
        res["connection"] = conn
        existing = repository.get_config(it.workflow_nm.strip(), it.mapping_nm.strip(), it.job_nm.strip(),
                                         connection=conn) if res["ok"] or res["error"] else None
        if body.op == "create" and existing:
            res.update(ok=False, error="already exists - use Clone (new names) or Update")
        if body.op == "update" and not existing:
            res.update(ok=False, error="does not exist")
        action = ("update" if existing else "insert") if body.op == "upsert" else \
                 ("insert" if body.op == "create" else "update")
        res["action"] = action
        if existing:
            res["changed_paths"] = _changed_paths(existing.get("config_json") or {}, it.config)[:200]
        plan.append((it, res, existing))

    blocked = [r for _, r, _ in plan if not r["ok"]]
    if body.dry_run or (blocked and body.atomic):
        return {"dry_run": body.dry_run, "applied": False, "results": results,
                "summary": _summ(results, applied=False)}

    groups: Dict[str, List[tuple]] = defaultdict(list)
    for it, res, existing in plan:
        if res["ok"]:
            groups[res["connection"]].append((it, res, existing))
    for conn, entries in groups.items():
        ops = []
        for it, res, existing in entries:
            ops.append({"op": res["action"], "key": _row_cols(it), "row": _row_cols(it), "config": it.config,
                        "expected_last_upd": it.expected_last_upd if res["action"] == "update" else None})
        out = repository.bulk_write(ops, connection=conn, atomic=body.atomic)
        for (it, res, existing), o in zip(entries, out):
            res["ok"] = o["ok"]
            res["applied"] = o["ok"]
            if not o["ok"]:
                res["error"] = o.get("error")
            else:
                _audit(user, f"STUDIO_{res['action'].upper()}", _key_tuple(res["key"]),
                       before=(existing or {}).get("config_json"), after=it.config,
                       extra={"connection": conn, "bulk": len(body.items)})
    invalidate_schema_cache()
    return {"dry_run": False, "applied": any(r.get("applied") for r in results), "results": results,
            "summary": _summ(results, applied=True)}


def _summ(results, applied):
    return {"total": len(results), "ok": sum(1 for r in results if r["ok"]),
            "failed": sum(1 for r in results if not r["ok"]),
            "applied": sum(1 for r in results if r.get("applied")) if applied else 0}


@router.post("/configs/patch")
def patch(body: PatchRequest, user=Depends(require_permission("update"))):
    """Apply the same edits to many configs (bulk update). Dry-run returns diffs."""
    if not body.keys or not body.ops:
        raise HTTPException(400, detail="keys and ops are required")
    if len(body.keys) > MAX_BULK:
        raise HTTPException(400, detail=f"at most {MAX_BULK} configs per request")
    results, groups = [], defaultdict(list)
    for k in body.keys:
        row = repository.get_config(k.workflow_nm, k.mapping_nm, k.job_nm, connection=k.connection)
        key = {"workflow_nm": k.workflow_nm, "mapping_nm": k.mapping_nm, "job_nm": k.job_nm}
        if not row:
            results.append({"key": key, "ok": False, "error": "not found"})
            continue
        before = row.get("config_json") or {}
        after = copy.deepcopy(before)
        cols = {"subject_area": row.get("subject_area"), "is_active": row.get("is_active"),
                "start_time": _iso(row.get("start_time")), "end_time": _iso(row.get("end_time"))}
        cols_before = dict(cols)
        notes = []
        for op in body.ops:
            if op.path.startswith("@"):
                col = op.path[1:]
                if col not in cols:
                    raise HTTPException(400, detail=f"unknown column {op.path}")
                if op.op == "set":
                    cols[col] = op.value
                continue
            if op.op == "set":
                _set_path(after, op.path, op.value)
            elif op.op == "unset":
                if not _unset_path(after, op.path):
                    notes.append(f"{op.path} not present")
            elif op.op == "merge":
                if not isinstance(op.value, dict):
                    raise HTTPException(400, detail="merge needs an object value")
                cur = repository.deep_merge(_get(after, op.path) or {}, op.value)
                _set_path(after, op.path, cur)
            elif op.op == "replace_text":
                if not op.find:
                    raise HTTPException(400, detail="replace_text needs 'find'")
                target = _get(after, op.path) if op.path not in ("", "*") else after
                # on the parsed values, exact first and then ignoring differences in white space: a fragment pasted with other spacing still matches
                new, hits = config_patch.loose_replace(target, op.find, op.replace or "")
                if hits:
                    if op.path in ("", "*"):
                        after = new
                    else:
                        _set_path(after, op.path, new)
                else:
                    notes.append(f"'{op.find[:60]}' was not found" + (f" under {op.path}" if op.path not in ("", "*") else ""))
            elif op.op in ("list_remove", "list_update"):
                if op.match in (None, "", {}, []):
                    raise HTTPException(400, detail=f"{op.op} needs 'match': which entry of the list")
                if op.op == "list_update" and op.value is None:
                    raise HTTPException(400, detail="list_update needs 'value'")
                hits = config_patch.list_remove(after, op.path, op.match) if op.op == "list_remove" else config_patch.list_update(after, op.path, op.match, op.value)
                if not hits:
                    notes.append(f"no entry of {op.path} matches {json.dumps(op.match)[:80]}")
            elif op.op == "list_add":
                if op.value is None:
                    raise HTTPException(400, detail="list_add needs 'value'")
                if not config_patch.list_add(after, op.path, op.value):
                    notes.append(f"{op.path} already has that entry (or is not a list)")
        changed = _changed_paths(before, after) + [f"@{c}" for c in cols if cols[c] != cols_before[c]]
        lint = config_lint.lint(after, {**key, **cols})
        res = {"key": key, "connection": row.get("_source_db") or k.connection, "changed_paths": changed,
               "before": before, "after": after, "columns": cols, "columns_before": cols_before, "lint": lint["counts"],
               "ok": lint["ok"], "error": None if lint["ok"] else
               "; ".join(i["message"] for i in lint["issues"] if i["severity"] == "error")[:400],
               "notes": notes, "unchanged": not changed}
        results.append(res)
        if res["ok"] and changed:
            groups[res["connection"]].append((res, row))

    if body.dry_run or (body.atomic and any(not r["ok"] for r in results)):
        return {"dry_run": body.dry_run, "applied": False, "results": results,
                "summary": _summ(results, applied=False)}
    for conn, entries in groups.items():
        ops = [{"op": "update", "key": r["key"], "row": r["columns"], "config": r["after"],
                "expected_last_upd": repository._ts_str(row.get("last_upd_dttm"))} for r, row in entries]
        out = repository.bulk_write(ops, connection=conn, atomic=body.atomic)
        for (r, _row), o in zip(entries, out):
            r["applied"] = o["ok"]
            r["ok"] = o["ok"]
            if not o["ok"]:
                r["error"] = o.get("error")
            else:
                _audit(user, "STUDIO_PATCH", _key_tuple(r["key"]), before=r["before"], after=r["after"],
                       extra={"ops": [op.model_dump() for op in body.ops]})
    invalidate_schema_cache()
    return {"dry_run": False, "applied": any(r.get("applied") for r in results), "results": results,
            "summary": _summ(results, applied=True)}


def _get(cfg, path):
    return config_lint.get_path(cfg, path)


# ============================================================================ bulk script from a query
class BulkScriptRequest(BaseModel):
    sql: str = Field(description="SELECT returning WORKFLOW_NM, MAPPING_NM, JOB_NM (any filters)")
    connection: Optional[str] = None
    changes_text: str = ""
    changes_name: str = ""
    ops: Optional[List[PatchOp]] = None


@router.post("/bulk-script/preview")
def bulk_script_preview(body: BulkScriptRequest, user=Depends(current_user)):
    """Run the SELECT read-only, apply the changes file to every matched config, return before/after.
    Nothing is written; SQL studio turns the result into INSERT / UPDATE / MERGE statements."""
    import time

    from ..demo import is_demo
    from ..services import bulk_script
    if body.ops is not None:
        ops, parse_errors = [o.model_dump() for o in body.ops], []
    else:
        ops, parse_errors = bulk_script.parse_changes(body.changes_text, body.changes_name)
    env = get_current_env()
    conn = body.connection or (list_metadata_connections(env) or [None])[0]
    t0 = time.time()
    if is_demo():
        res = bulk_script.demo_select(body.sql, conn, MAX_BULK)
    else:
        from ..services.adhoc_sql_service import exec_adhoc_sql
        res = exec_adhoc_sql(env, conn, "", body.sql, fetch_limit=MAX_BULK, user_email=user.get("email"))
    ms = int((time.time() - t0) * 1000)
    if not res.get("ok"):
        raise HTTPException(400, detail=f"The SELECT did not run: {res.get('error_message')}")
    keys, err = bulk_script.keys_from(res.get("columns") or [], res.get("rows") or [])
    if err:
        raise HTTPException(400, detail=err)
    out = {"matched": len(keys), "truncated": bool(res.get("truncated")), "limit": MAX_BULK, "runtime_ms": ms,
           "connection": conn, "env": env, "ops": ops, "parse_errors": parse_errors, "results": []}
    if not keys:
        return out
    if parse_errors and not ops:
        return out
    req = PatchRequest(keys=[Key(**k, connection=conn) for k in keys], ops=[PatchOp(**o) for o in ops], dry_run=True)
    out["results"] = patch(req, user=user)["results"] if ops else [
        {"key": k, "ok": True, "changed_paths": [], "unchanged": True, "before": r.get("config_json"), "after": r.get("config_json"),
         "columns": {"subject_area": r.get("subject_area"), "is_active": r.get("is_active"), "start_time": _iso(r.get("start_time")), "end_time": _iso(r.get("end_time"))},
         "connection": conn, "notes": []}
        for k, r in ((k, repository.get_config(k["workflow_nm"], k["mapping_nm"], k["job_nm"], connection=conn) or {}) for k in keys)]
    return out


@router.post("/configs/delete")
def delete(body: DeleteRequest, user=Depends(require_permission("delete"))):
    if body.confirm_text.strip().upper() != "DELETE":
        raise HTTPException(400, detail='Type DELETE to confirm')
    if not body.keys or len(body.keys) > MAX_BULK:
        raise HTTPException(400, detail=f"between 1 and {MAX_BULK} keys")
    groups, results = defaultdict(list), []
    for k in body.keys:
        row = repository.get_config(k.workflow_nm, k.mapping_nm, k.job_nm, connection=k.connection)
        key = {"workflow_nm": k.workflow_nm, "mapping_nm": k.mapping_nm, "job_nm": k.job_nm}
        res = {"key": key, "ok": bool(row), "error": None if row else "not found"}
        results.append(res)
        if row:
            res["connection"] = row.get("_source_db") or k.connection
            groups[res["connection"]].append((res, row))
    if body.atomic and any(not r["ok"] for r in results):
        return {"applied": False, "results": results, "summary": _summ(results, applied=False)}
    for conn, entries in groups.items():
        out = repository.bulk_write([{"op": "delete", "key": r["key"]} for r, _ in entries],
                                    connection=conn, atomic=body.atomic)
        for (r, row), o in zip(entries, out):
            r["ok"] = r["applied"] = o["ok"]
            if not o["ok"]:
                r["error"] = o.get("error")
            else:
                _audit(user, "STUDIO_DELETE", _key_tuple(r["key"]), before=row.get("config_json"))
    invalidate_schema_cache()
    return {"applied": any(r.get("applied") for r in results), "results": results,
            "summary": _summ(results, applied=True)}


# =========================================================================== DQ

@router.post("/configs/test")
def test_run(body: TestRunRequest, user=Depends(current_user)):
    """Pre-flight checks + a simulated run. ``live`` adds read-only metadata checks."""
    from ..services import config_testrun
    conn = body.connection or (_primary_connection() if body.mode == "live" else None)
    return config_testrun.run(body.config, body.row, body.framework, body.mode, conn)


@router.post("/dq/parse")
def dq_parse(body: Dict[str, Any], user=Depends(current_user)):
    return parse_dq_sql(str(body.get("dq_sql") or ""))


@router.post("/dq/build")
def dq_build(body: DqBuildRequest, user=Depends(current_user)):
    st = body.structure or {}
    if not st.get("source_table"):
        raise HTTPException(400, detail="structure.source_table is required")
    sql = regenerate({"structure": st, "rules": body.rules})
    return {"dq_sql": sql, "parse": parse_dq_sql(sql, check_roundtrip=False)}
