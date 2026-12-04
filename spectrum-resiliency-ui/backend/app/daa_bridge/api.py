"""
Downloads and sandboxed previews of what the Data Analysis Agent generates in a Spectrum chat (reports, spreadsheets, charts as
images, HTML visuals and dashboards), served to the person who owns them, as the DAA did:

  GET /copilot/daa/files/{id}                 download (session cookie); with ?inline=1&t=<token> an inline view for the preview frame
  GET /copilot/daa/files/{id}/preview-url     a short-lived signed URL for the sandboxed frame (it has no cookies)
  GET /copilot/daa/files/{id}/preview         a rendered HTML view of an Excel / CSV / text / SQL / Markdown / JSON file

HTML and SVG run in an opaque origin with no network and no access to this app (sandbox CSP + <iframe sandbox="allow-scripts">).
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response

from ..platform import retention

from ..resiliency.router import require_cap
from ..platform.http_names import safe_filename as _safe_name  # noqa: E402

router = APIRouter(prefix="/copilot/daa", tags=["daa"])
static_router = APIRouter()
STATIC = __import__("pathlib").Path(__file__).resolve().parents[2] / "daa_home" / "static"
_STATIC_OK = {"echarts-spec.js": "application/javascript", "vendor/echarts.min.js": "application/javascript", "vendor/mermaid.min.js": "application/javascript"}


@static_router.get("/daa-static/{name:path}")
def daa_static(name: str):
    """The DAA's own chart renderer (ECharts + its spec-to-option code) and the Mermaid library, so a chart looks as it did in the DAA."""
    media = _STATIC_OK.get(name)
    path = STATIC / name
    if not media or not path.is_file():
        raise HTTPException(404, detail="Not found")
    return FileResponse(path, media_type=media, headers={"Cache-Control": "public, max-age=86400"})
TTL = 15 * 60
SANDBOX_CSP = ("sandbox allow-scripts allow-downloads; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; "
               "font-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'")
MEDIA = {"pdf": "application/pdf", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "csv": "text/csv; charset=utf-8",
         "html": "text/html; charset=utf-8", "png": "image/png", "jpeg": "image/jpeg", "jpg": "image/jpeg", "svg": "image/svg+xml", "md": "text/markdown; charset=utf-8",
         "sql": "text/plain; charset=utf-8", "txt": "text/plain; charset=utf-8", "json": "application/json",
         "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation"}


def _uid(email: str) -> int:
    from . import runtime
    return runtime.provision_user(email)


def _token(file_id: int, uid: int) -> str:
    from ..platform import secrets
    return secrets._fernet().encrypt(json.dumps({"f": int(file_id), "u": int(uid)}).encode()).decode()


def _from_token(token: str, file_id: int) -> Optional[int]:
    from cryptography.fernet import InvalidToken
    from ..platform import secrets
    try:
        data = json.loads(secrets._fernet().decrypt(token.encode(), ttl=TTL))
    except (InvalidToken, ValueError, TypeError):
        return None
    return int(data["u"]) if int(data.get("f", -1)) == int(file_id) else None


def _row(file_id: int, uid: int) -> Dict[str, Any]:
    from daa import filegen
    from . import runtime
    runtime.install()
    row = filegen.get_file(file_id, uid)
    if not row:
        raise HTTPException(404, detail="File not found")
    return row


def _gone_page(name: str) -> Response:
    html = f"<!doctype html><meta charset=utf-8><body style='font:14px system-ui;padding:24px;color:#555'>{name}: the file is no longer on the server (generated files are kept for a limited time). Ask the agent to build it again.</body>"
    return Response(html, media_type="text/html; charset=utf-8", status_code=200, headers={"Content-Security-Policy": SANDBOX_CSP, "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store", "X-Frame-Options": "SAMEORIGIN"})


@router.get("/files/{file_id}/preview-url")
def preview_url(file_id: int, user=Depends(require_cap("data.view"))):
    from daa import filegen
    uid = _uid(user["email"])
    row = _row(file_id, uid)
    if row["kind"] not in filegen.PREVIEW_KINDS:
        raise HTTPException(404, detail="No preview for this file")
    if not retention.available(row["storage_path"]):
        raise HTTPException(410, detail=retention.EXPIRED_TEXT)
    tok = quote(_token(file_id, uid))
    base = f"/api/v1/copilot/daa/files/{file_id}"
    url = f"{base}/preview?t={tok}" if row["kind"] in filegen.RENDERED_PREVIEW_KINDS else f"{base}/inline?t={tok}"
    return {"url": url, "kind": row["kind"], "file_name": row["file_name"], "expires_in_sec": TTL,
            "mode": "image" if row["kind"] in ("png", "jpeg", "jpg") else ("native" if row["kind"] == "pdf" else "sandbox")}


@router.get("/files/{file_id}/preview")
def preview_file(file_id: int, request: Request, t: str = ""):
    from daa import filegen
    from daa.render import preview as preview_mod
    uid = _from_token(t, file_id) if t else None
    if uid is None:
        raise HTTPException(401, detail="Not signed in")
    row = _row(file_id, uid)
    if row["kind"] not in filegen.RENDERED_PREVIEW_KINDS:
        raise HTTPException(404, detail="No preview for this file")
    if not retention.available(row["storage_path"]):
        return _gone_page(row["file_name"])
    try:
        with open(str(row["storage_path"]), "rb") as fh:
            page = preview_mod.render(row["kind"], fh.read(), row["file_name"])
    except Exception:  # noqa: BLE001
        raise HTTPException(500, detail="Could not render a preview; download the file instead")
    return Response(page, media_type="text/html; charset=utf-8", headers={"Content-Security-Policy": SANDBOX_CSP, "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer", "X-Frame-Options": "SAMEORIGIN"})


def _send(row: Dict[str, Any], inline: bool):
    from daa import filegen
    if not retention.available(row["storage_path"]):
        if inline:
            return _gone_page(row["file_name"])
        raise HTTPException(410, detail=retention.EXPIRED_TEXT)
    kind = str(row["kind"]).lower()
    media = MEDIA.get(kind, "application/octet-stream")
    if inline and kind in filegen.PREVIEW_KINDS:
        headers = {"Content-Disposition": f"inline; filename*=UTF-8''{quote(row['file_name'])}", "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer",
                   "X-Frame-Options": "SAMEORIGIN"}                       # shown in a frame of our own page (the app's default is DENY)
        if kind in ("html", "svg"):
            headers["Content-Security-Policy"] = SANDBOX_CSP
            headers["Cross-Origin-Opener-Policy"] = "same-origin"
        return FileResponse(str(row["storage_path"]), media_type=media, headers=headers)
    return FileResponse(str(row["storage_path"]), filename=_safe_name(row["file_name"]), media_type=media, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.get("/files/{file_id}/inline")
def inline(file_id: int, t: str = ""):
    """The inline view the sandboxed frame loads (the frame has no cookies: a signed token names the one file and the person)."""
    uid = _from_token(t, file_id) if t else None
    if uid is None:
        raise HTTPException(401, detail="This preview link expired; reopen the answer")
    return _send(_row(file_id, uid), True)


@router.get("/files/{file_id}")
def download(file_id: int, user=Depends(require_cap("data.view"))):
    """The signed-in person's download of a file the agent generated for them."""
    return _send(_row(file_id, _uid(user["email"])), False)
