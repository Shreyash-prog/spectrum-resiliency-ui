"""
Browser session (BFF style) on top of the Studio's signed JWTs.

* The web client sends ``X-SO-Client: web``. For such requests the token returned by
  /auth/login and /auth/change-password is moved into an HttpOnly, SameSite=Strict cookie
  (``so_session``) and REMOVED from the JSON body, so page scripts never see it and it is never
  written to localStorage. A readable ``so_csrf`` cookie carries a random double-submit token.
* Requests that authenticate with the cookie must echo ``X-CSRF-Token`` on every unsafe method.
* Non-browser clients (scripts, the Claude bridge extension) keep using ``Authorization: Bearer``
  exactly as before - no behaviour change for them.
* Logout revokes the token id (jti) server-side, so a copied cookie stops working immediately.
* Every request gets a correlation id (``X-Request-ID``) that is echoed back and stamped on
  audit, query-log and Copilot rows.
* Security headers on every response.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import time
from typing import Optional

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from . import context, store

log = logging.getLogger("so.security")

SESSION_COOKIE = "so_session"
CSRF_COOKIE = "so_csrf"
CSRF_HEADER = "x-csrf-token"
CLIENT_HEADER = "x-so-client"
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; font-src 'self' data:; "
       "connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'")
TOKEN_PATHS = ("/api/v1/auth/login", "/api/v1/auth/change-password", "/api/v1/auth/migrate", "/api/v1/auth/renew")
# Login itself cannot carry a CSRF token yet (no session); SameSite=Strict + Origin check covers it.
CSRF_EXEMPT = ("/api/v1/auth/login", "/api/v1/auth/signup", "/api/v1/auth/forgot-password",
               "/api/v1/auth/reset-password", "/api/v1/auth/password-strength", "/api/v1/auth/self-reset-password", "/api/v1/auth/migrate")


def cookie_secure() -> bool:
    return os.environ.get("SO_COOKIE_SECURE", "1") != "0"


def _decode_quiet(token: str) -> dict:
    try:
        from ..auth import decode_token
        return decode_token(token)
    except Exception:  # noqa: BLE001
        return {}


class SecurityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        cid = request.headers.get("x-request-id") or context.new_cid()
        cid = "".join(ch for ch in cid if ch.isalnum() or ch in "-_")[:64] or context.new_cid()
        tok = context.set_correlation_id(cid)
        request.state.cid = cid                       # the outer error handler runs after the context is reset: it reads the id from here
        try:
            resp = await self._dispatch(request, call_next)
        finally:
            context.reset(tok)
        resp.headers["X-Request-ID"] = cid
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if request.url.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        elif "text/html" in resp.headers.get("content-type", ""):
            resp.headers.setdefault("Content-Security-Policy", CSP)
        return resp

    async def _dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path
        cookie_tok = request.cookies.get(SESSION_COOKIE)
        has_bearer = bool(request.headers.get("authorization"))
        if cookie_tok and not has_bearer and path.startswith("/api/"):
            payload = _decode_quiet(cookie_tok)
            if payload.get("jti") and store.is_revoked(payload["jti"]):
                return _clear(JSONResponse({"detail": "Signed out - please sign in again"}, status_code=401))
            if request.method in UNSAFE and not path.startswith(CSRF_EXEMPT):
                sent = request.headers.get(CSRF_HEADER, "")
                expected = request.cookies.get(CSRF_COOKIE, "")
                if not sent or not expected or not secrets.compare_digest(sent, expected):
                    store.audit("auth", "CSRF_REJECTED", actor=payload.get("sub"), object_type="path", object_id=path, outcome="DENIED")
                    return JSONResponse({"detail": "Security check failed (CSRF token missing or stale). Reload the page."}, status_code=403)
            # inject the bearer header so every existing router dependency works unchanged
            raw = [(k, v) for (k, v) in request.scope["headers"] if k != b"authorization"]
            raw.append((b"authorization", f"Bearer {cookie_tok}".encode()))
            request.scope["headers"] = raw
        elif has_bearer:
            payload = _decode_quiet(request.headers["authorization"].split(None, 1)[-1])
            if payload.get("jti") and store.is_revoked(payload["jti"]):
                return JSONResponse({"detail": "Signed out - please sign in again"}, status_code=401)

        is_logout = path == "/api/v1/auth/logout" and request.method == "POST"
        resp = await call_next(request)

        if is_logout:
            hdr = (request.headers.get("authorization") or "").split(None, 1)          # an anonymous call has no header at all: nothing to revoke, never an error
            tok = cookie_tok or (hdr[1] if len(hdr) == 2 else "")
            p = _decode_quiet(tok) if tok else {}
            if p.get("jti"):
                store.revoke(p["jti"], float(p.get("exp") or time.time() + 86400))
                store.audit("auth", "LOGOUT", actor=p.get("sub"), outcome="OK")
            return _clear(resp)

        web = request.headers.get(CLIENT_HEADER, "").lower() == "web"
        if web and path in TOKEN_PATHS and resp.status_code == 200 and "json" in resp.headers.get("content-type", ""):
            body = b"".join([chunk async for chunk in resp.body_iterator])
            try:
                data = json.loads(body)
            except ValueError:
                data = None
            if isinstance(data, dict) and isinstance(data.get("token"), str):
                token = data.pop("token")
                p = _decode_quiet(token)
                data["session_expires_at"] = p.get("exp")
                data["session_cookie"] = True
                out = JSONResponse(data, status_code=200)
                max_age = max(60, int((p.get("exp") or time.time() + 3600) - time.time()))
                out.set_cookie(SESSION_COOKIE, token, max_age=max_age, httponly=True, secure=cookie_secure(),
                               samesite="strict", path="/")
                out.set_cookie(CSRF_COOKIE, secrets.token_urlsafe(24), max_age=max_age, httponly=False,
                               secure=cookie_secure(), samesite="strict", path="/")
                store.audit("auth", "SESSION_ISSUED", actor=p.get("sub"), detail={"cookie": True, "amr": p.get("amr")})
                return out
            return Response(body, status_code=resp.status_code, headers={k: v for k, v in resp.headers.items() if k.lower() != "content-length"})
        return resp


def _clear(resp: Response) -> Response:
    resp.delete_cookie(SESSION_COOKIE, path="/")
    resp.delete_cookie(CSRF_COOKIE, path="/")
    return resp
