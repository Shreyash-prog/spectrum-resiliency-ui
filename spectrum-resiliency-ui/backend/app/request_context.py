"""
Per-request context (environment selection).

The legacy design kept the active DEV/QA/PROD environment in a module
global that `/metadata/switch-environment` mutated, so one user switching
to PROD silently re-pointed every other user's reads *and writes* (and the
two uvicorn workers could disagree). The environment is now chosen per
request: the UI sends ``X-EH-Env`` on every call and this middleware binds
it to a ContextVar that ``database.get_current_env()`` reads.

Requests without the header fall back to the configured default env, which
preserves behaviour for scripts and old clients.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Optional

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

ENV_HEADER = "x-eh-env"

_request_env: ContextVar[Optional[str]] = ContextVar("eh_request_env", default=None)


def get_request_env() -> Optional[str]:
    return _request_env.get()


def set_request_env(env: Optional[str]):
    """Bind an env for the current context; returns a token for reset()."""
    return _request_env.set((env or "").strip().upper() or None)


def reset_request_env(token) -> None:
    _request_env.reset(token)


class RequestEnvMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        env = request.headers.get(ENV_HEADER) or request.headers.get("x-env")
        token = set_request_env(env)
        try:
            return await call_next(request)
        finally:
            reset_request_env(token)
