# s2tm-v1
# s2tm-file-attach-v1: minimal router. File goes directly to Claude via
#                     extension; backend only reports xlsx metadata.
"""
S2TM router -- file-attach mode.

  POST /ai-reliability/s2tm/summarize
    multipart: file=<.xlsx>
    returns: { sheet_names, sheet_row_counts, total_mappings, target_tables }

s2tm-hardening-v2: a plain ``def`` endpoint (FastAPI runs it in the thread
pool, so the CPU-bound parse no longer blocks the event loop); the upload
is read at most MAX_UPLOAD_BYTES + 1 bytes; the zip is checked for
expansion bombs before parsing.
"""
from __future__ import annotations
import os

import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from ..auth import current_user
from ..services import s2tm_service as svc

log = logging.getLogger("cox_eh.s2tm_router")

router = APIRouter(prefix="/ai-reliability/s2tm", tags=["s2tm"])

# 25 MB unless an administrator sets SO_S2TM_MAX_UPLOAD_MB (at most 200). A larger workbook is read whole into memory to be parsed: allow for
# several times its size in RAM and a slower upload before raising this.
MAX_UPLOAD_BYTES = max(1, min(int(os.environ.get("SO_S2TM_MAX_UPLOAD_MB") or 25) if (os.environ.get("SO_S2TM_MAX_UPLOAD_MB") or "25").isdigit() else 25, 200)) * 1024 * 1024


@router.post("/summarize")
def summarize(
    file: UploadFile = File(...),
    user=Depends(current_user),
) -> Dict[str, Any]:
    fname = (file.filename or "").lower()
    if not fname.endswith(".xlsx"):
        raise HTTPException(400, detail="Only .xlsx files are supported")
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if not data:
        raise HTTPException(400, detail="Empty file")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            413,
            detail=f"File too large (>{MAX_UPLOAD_BYTES // (1024 * 1024)} MB)",
        )
    try:
        return svc.summarize_workbook(data)
    except ValueError as ve:
        raise HTTPException(400, detail=str(ve)) from ve
    except Exception as exc:                                     # noqa: BLE001
        log.exception("summarize failed")
        raise HTTPException(500, detail=str(exc)) from exc
