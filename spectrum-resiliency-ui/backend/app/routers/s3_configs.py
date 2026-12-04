"""
Ora2S3 Export Framework — REST API.

Endpoints:
  GET  /s3-configs/infer-select        Pull source table columns and return
                                        an auto-generated SELECT list.
  POST /s3-configs/preview             Build the full CONFIG_JSON without
                                        writing to Oracle. Returns the
                                        envelope + warnings + (if no
                                        select_list provided) the inferred one.
  POST /s3-configs                     Create a new Ora2S3 config row.
  GET  /s3-configs/{w}/{m}/{j}         Fetch one — same shape as EH /configs.
  POST /s3-configs/delete              Soft-delete (re-uses repository.delete).

Notes:
  • Storage is the same CHARTER.INFA_PROCESS_METADATA_CFG table.
  • Differentiation = mode == 'TABLE_TO_S3' in CONFIG_JSON, AND mapping_nm/
    job_nm contain '_s3' for the SQL filter on the list endpoint.
  • Audit log captures every create/delete just like the EH path.
"""
# s3-routing-fix-v1: fix NameError in GET handlers (no payload arg)

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

# metadata-routing-v1: routers pass target_connection to repository
from ..auth import current_user, require_permission
from ..database import get_current_env
from ..schemas.s3_schemas import (
    S3ConfigPayload, S3ConfigPreviewResponse, S3SelectListResponse, S3SelectColumn,
)
from ..services import (
    s3_config_builder, s3_config_extractor, s3_select_inference,
    oracle_metadata, repository, audit_logger,
)
from ..utils.logger import get_logger


router = APIRouter(prefix="/s3-configs", tags=["s3-configs"])
log = get_logger("s3-configs")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _split_table(fq: str):
    parts = (fq or "").strip().split(".")
    if len(parts) == 1:
        return ("CHARTER", parts[0].upper())
    return (parts[0].upper(), parts[1].upper())


def _infer_columns(source_table: str, connection: Optional[str]):
    """Call Oracle metadata for the source table's columns, then build the
    auto-suggested select list. Returns (list_of_S3SelectColumn, warnings)."""
    schema, table = _split_table(source_table)
    warnings = []
    try:
        cols = oracle_metadata.get_columns(schema, table, connection=connection)
    except Exception as exc:                                  # noqa: BLE001
        log.warning("infer_columns failed for %s.%s: %s", schema, table, exc)
        return [], [f"Could not read columns for {schema}.{table}: {exc}"]
    raw = s3_select_inference.build_select_list(cols)
    return [S3SelectColumn(**c) for c in raw], warnings


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/infer-select", response_model=S3SelectListResponse)
def infer_select_list(
    source_table: str = Query(..., description="e.g. CHARTER.ACCOUNT"),
    connection: Optional[str] = Query(None),
    user=Depends(current_user),
):
    schema, table = _split_table(source_table)
    cols, warnings = _infer_columns(source_table, connection)
    if not cols:
        msg = warnings[0] if warnings else f"No columns found for {schema}.{table}"
        raise HTTPException(404, detail=msg)
    return S3SelectListResponse(columns=cols, table=table, **{"schema": schema})


@router.post("/preview", response_model=S3ConfigPreviewResponse)
def preview_s3_config(payload: S3ConfigPayload, user=Depends(current_user)):
    inferred = None
    warnings = []
    if not payload.select_list:
        cols, warns = _infer_columns(payload.source_table, payload.source_connection)
        warnings.extend(warns)
        if cols:
            inferred = cols
    config_json = s3_config_builder.build_s3_config_json(payload, inferred_select_list=inferred, env=get_current_env())
    return S3ConfigPreviewResponse(
        config_json=config_json,
        inferred_select_list=inferred,
        warnings=warnings,
    )


@router.post("")
def create_s3_config(payload: S3ConfigPayload, user=Depends(require_permission("create"))):
    # Pull inferred select list if user didn't provide one
    inferred = None
    if not payload.select_list:
        cols, _w = _infer_columns(payload.source_table, payload.source_connection)
        if cols:
            inferred = cols

    config_json = s3_config_builder.build_s3_config_json(payload, inferred_select_list=inferred, env=get_current_env())

    flat_payload = {
        "workflow_nm":  payload.workflow_nm,
        "mapping_nm":   payload.mapping_nm,
        "job_nm":       payload.job_nm,
        "subject_area": payload.subject_area or "CHARTER",
        "is_active":    payload.is_active or "Y",
        "start_time":   payload.start_time,
        "end_time":     payload.end_time,
    }
    try:
        row = repository.insert_config(flat_payload, config_json, connection=getattr(payload, "target_connection", None))
    except Exception as exc:                                  # noqa: BLE001
        log.exception("Failed to insert Ora2S3 config")
        raise HTTPException(500, detail=str(exc))

    try:
        audit_logger.record(
            user=user["email"],
            action="CREATE_S3",
            workflow_nm=payload.workflow_nm,
            mapping_nm=payload.mapping_nm,
            job_nm=payload.job_nm,
            after=config_json,
        )
    except Exception:                                         # noqa: BLE001
        pass

    return {"ok": True, "message": "Ora2S3 configuration created", "row": row}


@router.get("/{workflow_nm}/{mapping_nm}/{job_nm}")
def get_s3_config(workflow_nm: str, mapping_nm: str, job_nm: str,
                  user=Depends(current_user)):
    row = repository.get_config(workflow_nm, mapping_nm, job_nm, connection=None)
    if not row:
        raise HTTPException(404, detail="Configuration not found")
    cfg = row.get("config_json") or {}
    if isinstance(cfg, dict) and cfg.get("mode") != "TABLE_TO_S3":
        # Caller used the S3 endpoint for an EH config — politely redirect
        raise HTTPException(
            409,
            detail="This row is an Exception Handling config. Use the /configs endpoint instead.",
        )
    return row


@router.get("/{workflow_nm}/{mapping_nm}/{job_nm}/payload")
def extract_s3_payload(workflow_nm: str, mapping_nm: str, job_nm: str,
                       user=Depends(current_user)):
    """
    Returns the row converted into the minimal S3ConfigPayload shape — the
    Update form uses this so it can pre-fill every field cleanly. Custom
    overrides (e.g. non-default output_dir) come through as concrete fields
    rather than being silently re-templated on save.
    """
    row = repository.get_config(workflow_nm, mapping_nm, job_nm, connection=None)
    if not row:
        raise HTTPException(404, detail="Configuration not found")
    cfg = row.get("config_json") or {}
    if isinstance(cfg, dict) and cfg.get("mode") != "TABLE_TO_S3":
        raise HTTPException(409, detail="Not an Ora2S3 config")
    return s3_config_extractor.extract_s3_payload(row)


@router.put("/{workflow_nm}/{mapping_nm}/{job_nm}")
def update_s3_config(workflow_nm: str, mapping_nm: str, job_nm: str,
                     payload: S3ConfigPayload, user=Depends(require_permission("update"))):
    """
    Update an existing Ora2S3 row. The route's path-key (workflow/mapping/job)
    is authoritative; the payload's fields are used for the new CONFIG_JSON.
    Returns the refreshed row + the new envelope.
    """
    # Capture before-state for audit
    before = repository.get_config(workflow_nm, mapping_nm, job_nm, connection=getattr(payload, "target_connection", None))
    if not before:
        raise HTTPException(404, detail="Configuration not found")
    if (before.get("config_json") or {}).get("mode") != "TABLE_TO_S3":
        raise HTTPException(409, detail="Refusing to overwrite a non-S3 config via the S3 endpoint")

    # Re-infer select list at save time if the user cleared it
    inferred = None
    if not payload.select_list:
        try:
            schema, table = (payload.source_table or "").split(".", 1) \
                            if "." in (payload.source_table or "") \
                            else ("CHARTER", payload.source_table or "")
            cols = oracle_metadata.get_columns(schema.upper(), table.upper(),
                                               connection=payload.source_connection)
            from ..services.s3_select_inference import build_select_list
            from ..schemas.s3_schemas import S3SelectColumn as Col
            inferred = [Col(**c) for c in build_select_list(cols)]
        except Exception:                                      # noqa: BLE001
            inferred = None

    config_json = s3_config_builder.build_s3_config_json(
        payload, inferred_select_list=inferred, env=get_current_env(),
    )

    flat = {
        "workflow_nm":  workflow_nm,        # path is authoritative
        "mapping_nm":   mapping_nm,
        "job_nm":       job_nm,
        "subject_area": payload.subject_area or "CHARTER",
        "is_active":    payload.is_active or "Y",
        "start_time":   payload.start_time,
        "end_time":     payload.end_time,
    }
    try:
        row = repository.update_config(flat, config_json, connection=getattr(payload, "target_connection", None))
    except LookupError:
        raise HTTPException(404, detail="No row updated (key changed?)")
    except Exception as exc:                                  # noqa: BLE001
        log.exception("Failed to update Ora2S3 config")
        raise HTTPException(500, detail=str(exc))

    try:
        audit_logger.record(
            user=user["email"],
            action="UPDATE_S3",
            workflow_nm=workflow_nm, mapping_nm=mapping_nm, job_nm=job_nm,
            before=(before or {}).get("config_json"),
            after=config_json,
        )
    except Exception:                                         # noqa: BLE001
        pass

    return {"ok": True, "message": "Ora2S3 configuration updated", "row": row}


@router.post("/delete")
def delete_s3_config(body: dict, user=Depends(require_permission("delete"))):
    w = body.get("workflow_nm"); m = body.get("mapping_nm"); j = body.get("job_nm")
    if not (w and m and j):
        raise HTTPException(400, detail="workflow_nm, mapping_nm, job_nm are required")

    before = repository.get_config(w, m, j, connection=body.get("target_connection"))
    affected = repository.delete_config(w, m, j, connection=body.get("target_connection"))
    if affected == 0:
        raise HTTPException(404, detail="No row deleted")
    try:
        audit_logger.record(
            user=user["email"],
            action="DELETE_S3", workflow_nm=w, mapping_nm=m, job_nm=j,
            before=(before or {}).get("config_json"),
        )
    except Exception:                                         # noqa: BLE001
        pass
    return {"ok": True, "message": "Ora2S3 configuration deleted", "affected": affected}
