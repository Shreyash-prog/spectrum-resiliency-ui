"""Claude Bridge distribution (glean-bridge-v1) - RETIRED.

The browser extension that carried questions to Glean is gone: Claude now runs on the server with the signed-in person's own token (see
routers/claude_agent.py). This router stays only so an old extension, bookmark or script gets a clear answer instead of a 404, and so that
NO KEY MATERIAL is ever handed out again: /key, /rotate and /download answer 410 Gone to everyone, /info says the bridge was retired.
(QA found GET /glean-bridge/key returning the bridge key to any role from VIEWER up.)
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException

from ..auth import current_user

router = APIRouter(prefix="/glean-bridge", tags=["glean-bridge"])
RETIRED = "The Claude Bridge was retired. Claude now runs on the server with your own token: connect it in the Analysis Agent (Claude)."


@router.get("/info")
def info(user=Depends(current_user)) -> Dict[str, Any]:
    return {"retired": True, "available": False, "may_download": False, "message": RETIRED}


@router.get("/key")
def key(user=Depends(current_user)) -> Dict[str, Any]:
    raise HTTPException(410, RETIRED)


@router.post("/rotate")
def rotate(user=Depends(current_user)) -> Dict[str, Any]:
    raise HTTPException(410, RETIRED)


@router.get("/download")
def download(user=Depends(current_user)) -> Any:
    raise HTTPException(410, RETIRED)
