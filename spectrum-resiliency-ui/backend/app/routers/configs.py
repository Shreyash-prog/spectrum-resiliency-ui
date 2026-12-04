from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

# metadata-routing-v1: routers pass target_connection to repository
from ..auth import current_user, require_permission
from ..schemas.eh_schemas import (
    DeleteRequest,
    EHConfigList,
    EHConfigPayload,
    EHConfigRow,
    EHConfigUpdate,
    GeneratedSqlPreview,
    ValidationResult,
)
from ..services import audit_logger, repository
from ..services.config_json_builder import build_config_json
from ..services.dq_sql_inferrer import infer_dq_rules_from_sql
from ..services.validator import validate_payload
from ..utils.logger import get_logger

router = APIRouter(prefix="/configs", tags=["configs"])
log = get_logger("configs")


# ============================================================================ READ

@router.get("", response_model=EHConfigList)
def list_configs(search: Optional[str] = None,
                 active_only: bool = False,
                 framework: Optional[str] = Query(
                     default=None,
                     description=(
                         "Filter by framework: 'eh' (Exception Handling, default behavior is "
                         "everything-but-s3), 's3' (Ora2S3 Export — TABLE_TO_S3 mode or "
                         "_s3 in mapping/job name), or 'all' (no filter). Defaults to 'all'."
                     ),
                     pattern="^(eh|s3|all)$",
                 ),
                 limit: int = Query(default=200, le=1000),
                 offset: int = 0,
                 user=Depends(current_user)):
    return repository.list_configs(
        search=search, active_only=active_only,
        framework=framework, limit=limit, offset=offset,
    )


@router.get("/{workflow_nm}/{mapping_nm}/{job_nm}", response_model=EHConfigRow)
def get_config(workflow_nm: str, mapping_nm: str, job_nm: str,
               user=Depends(current_user)):
    row = repository.get_config(workflow_nm, mapping_nm, job_nm, connection=None)
    if not row:
        raise HTTPException(404, detail="Configuration not found")
    return row


# v36/v37 — extract_eh_payload: round-trip CONFIG_JSON back into a flat
# payload matching EHConfigPayload, so Update can prefill ALL fields
# including dq_sql and dq_rules. v37 fix: repository returns dicts, not
# objects — use row.get(...) instead of row.x.
@router.get("/{workflow_nm}/{mapping_nm}/{job_nm}/payload")
def extract_eh_payload(workflow_nm: str, mapping_nm: str, job_nm: str,
                       connection: Optional[str] = None,
                       user=Depends(current_user)):
    import json as _json
    # eh-payload-fix-v1: the previous revision referenced an undefined
    # `payload` here, so this route always raised NameError (HTTP 500) and
    # /inferred-rules silently returned [] for every config.
    row = repository.get_config(workflow_nm, mapping_nm, job_nm, connection=connection)
    if not row:
        raise HTTPException(404, detail="Configuration not found")

    # repository returns a dict — be defensive about both shapes.
    def rget(name, default=None):
        if isinstance(row, dict):
            # Try the literal key, then upper / lower variants
            for k in (name, name.upper(), name.lower()):
                if k in row:
                    return row[k]
            return default
        return getattr(row, name, default)

    cfg_raw = rget("config_json") or rget("CONFIG_JSON") or "{}"
    if hasattr(cfg_raw, "read"):           # CLOB
        cfg_raw = cfg_raw.read()
    if isinstance(cfg_raw, (bytes, bytearray)):
        cfg_raw = cfg_raw.decode("utf-8", errors="replace")
    if isinstance(cfg_raw, str):
        cfg = repository.parse_config_text(cfg_raw)
    elif isinstance(cfg_raw, dict):
        cfg = cfg_raw
    else:
        cfg = {}

    src_b = cfg.get("source") or {}
    tgt   = cfg.get("target") or {}
    err   = cfg.get("error")  or {}
    load  = cfg.get("load")   or {}

    reserved = {"load", "source", "target", "error", "dq_sql", "dq_rules",
                "dq_rules_meta", "logging", "audit", "src_alias", "mode"}
    additional = {k: v for k, v in cfg.items() if k not in reserved}

    return {
        # Identifying
        "workflow_nm":  rget("workflow_nm"),
        "mapping_nm":   rget("mapping_nm"),
        "job_nm":       rget("job_nm"),
        "active_flag":  rget("active_flag", "Y"),
        "subject_area": rget("subject_area"),
        # Load
        "load_type":    load.get("type") or rget("load_type"),
        "granularity":  load.get("granularity"),
        "timezone":     load.get("timezone"),
        "load_start":   load.get("start"),
        "load_end":     load.get("end"),
        # Source
        "source_schema":     (src_b.get("schema") or "") or None,
        "source_table":      (src_b.get("table")  or "") or None,
        "source_system":     src_b.get("system"),
        "source_connection": src_b.get("connection"),
        # Target
        "target_schema":           (tgt.get("schema") or "") or None,
        "target_table":            (tgt.get("table")  or "") or None,
        "partition_key":           tgt.get("partition_key"),
        "partition_mode":          tgt.get("partition_mode"),
        "partition_name_template": tgt.get("partition_name_template"),
        "target_connection":       tgt.get("connection"),
        # Error
        "error_schema": err.get("schema"),
        "error_table":  err.get("table"),
        # DQ
        "src_alias":  cfg.get("src_alias") or (cfg.get("sp_load") or {}).get("src_alias") or "B",
        "dq_sql":     cfg.get("dq_sql") or "",
        "dq_rules":   cfg.get("dq_rules") or cfg.get("dq_rules_meta") or [],
        # Misc — everything else round-trips for AutoDetectedFields
        "additional_fields": additional,
        "raw_config_json": cfg,
    }


# ============================================================================ PREVIEW & VALIDATE

@router.post("/preview", response_model=GeneratedSqlPreview)
def preview(payload: EHConfigPayload, user=Depends(current_user)):
    """Generate CONFIG_JSON + DQ_SQL without persisting. Powers the live preview."""
    cfg = build_config_json(payload)
    return GeneratedSqlPreview(config_json=cfg, dq_sql=cfg["dq_sql"])


@router.post("/validate", response_model=ValidationResult)
def validate(payload: EHConfigPayload,
             is_update: bool = False,
             user=Depends(current_user)):
    return validate_payload(payload, is_update=is_update)


# ============================================================================ CREATE

@router.post("", response_model=EHConfigRow, status_code=status.HTTP_201_CREATED)
def create(payload: EHConfigPayload,
           user=Depends(require_permission("create"))):
    result = validate_payload(payload, is_update=False)
    if not result.is_valid:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"validation": result.model_dump()},
        )
    cfg = build_config_json(payload)
    try:
        row = repository.insert_config(payload.model_dump(), cfg, connection=getattr(payload, "target_connection", None))
    except Exception as exc:                             # noqa: BLE001
        log.exception("Insert failed")
        raise HTTPException(500, detail=f"Oracle error: {exc}") from exc

    audit_logger.record(
        user=user["email"], action="CREATE",
        workflow_nm=payload.workflow_nm,
        mapping_nm=payload.mapping_nm,
        job_nm=payload.job_nm,
        before=None,
        after=row,
    )
    return row


# ============================================================================ UPDATE

@router.put("/{workflow_nm}/{mapping_nm}/{job_nm}", response_model=EHConfigRow)
def update(workflow_nm: str, mapping_nm: str, job_nm: str,
           payload: EHConfigUpdate,
           user=Depends(require_permission("update"))):
    if (payload.workflow_nm != workflow_nm or
            payload.mapping_nm != mapping_nm or
            payload.job_nm != job_nm):
        raise HTTPException(400, detail="Path key does not match payload key")

    before = repository.get_config(workflow_nm, mapping_nm, job_nm, connection=getattr(payload, "target_connection", None))
    if not before:
        raise HTTPException(404, detail="Configuration not found to update")

    result = validate_payload(payload, is_update=True)
    if not result.is_valid:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"validation": result.model_dump()},
        )
    cfg = build_config_json(payload)
    # eh-update-preserve-v1: the builder only knows a subset of keys. Merge
    # its output over the stored config so attributes the form doesn't model
    # (abort_on_error, analyze, dq_alert.top_n, email.from, ...) survive, and
    # never replace a real dq_sql with the trivial no-rules SQL.
    stored = before.get("config_json") if isinstance(before.get("config_json"), dict) else {}
    if not payload.dq_rules and stored.get("dq_sql"):
        cfg["dq_sql"] = stored["dq_sql"]
        cfg.pop("dq_rules_meta", None)
    cfg = repository.deep_merge(stored, cfg)
    try:
        row = repository.update_config(payload.model_dump(), cfg, connection=getattr(payload, "target_connection", None))
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except Exception as exc:                             # noqa: BLE001
        log.exception("Update failed")
        raise HTTPException(500, detail=f"Oracle error: {exc}") from exc

    audit_logger.record(
        user=user["email"], action="UPDATE",
        workflow_nm=workflow_nm, mapping_nm=mapping_nm, job_nm=job_nm,
        before=before, after=row,
    )
    return row


# ============================================================================ DELETE

@router.post("/delete")
def delete(payload: DeleteRequest, user=Depends(require_permission("delete"))):
    if payload.confirm_text.strip().upper() != "DELETE":
        raise HTTPException(
            400,
            detail='Confirmation text must equal "DELETE".'
        )
    before = repository.get_config(payload.workflow_nm, payload.mapping_nm, payload.job_nm, connection=getattr(payload, "target_connection", None))
    if not before:
        raise HTTPException(404, detail="Configuration not found")

    try:
        affected = repository.delete_config(
            payload.workflow_nm, payload.mapping_nm, payload.job_nm,
            connection=getattr(payload, "target_connection", None),
        )
    except Exception as exc:                             # noqa: BLE001
        log.exception("Delete failed")
        raise HTTPException(500, detail=f"Oracle error: {exc}") from exc

    audit_logger.record(
        user=user["email"], action="DELETE",
        workflow_nm=payload.workflow_nm,
        mapping_nm=payload.mapping_nm,
        job_nm=payload.job_nm,
        before=before, after=None,
    )
    return {"deleted": affected, "key": payload.model_dump()}


# ============================================================================ v41 — inferred rules
# Reverse-engineer structured DQRule entries from a saved dq_sql string for
# legacy configs that don't have rules persisted on disk yet. Front-end calls
# this when it loads a config and finds dq_rules empty — the result drives
# the rule table, the live SQL preview viewer, and the Update form's edit
# state. Saving the config persists the structured rules going forward and
# inference is skipped on subsequent loads.

@router.get("/{workflow_nm}/{mapping_nm}/{job_nm}/inferred-rules")
def get_inferred_rules(
    workflow_nm: str,
    mapping_nm: str,
    job_nm: str,
    connection: Optional[str] = None,
    user=Depends(current_user),
):
    """Reverse-engineer structured DQ rules from the saved dq_sql.

    eh-dq-parse-v2: uses the lossless structural parser. Every CASE branch
    of ERROR_CODE becomes a rule (typed when it exactly matches a library
    rule, CUSTOM_EXPRESSION otherwise) with its original code + message,
    plus the query structure (aliases, window column, extra filters).
    """
    from ..services.dq_sql_structural import parse_dq_sql
    payload = extract_eh_payload(workflow_nm, mapping_nm, job_nm,
                                 connection=connection, user=user)
    dq_sql = (payload.get("dq_sql") or "").strip()
    if not dq_sql:
        return {"rules": [], "parse": None}
    parsed = parse_dq_sql(dq_sql)
    return {"rules": parsed["rules"], "parse": parsed}
