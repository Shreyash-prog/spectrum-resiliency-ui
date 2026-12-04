"""
Cox Communications AI Exception Handling Framework Manager — Backend.

Run with:
    uvicorn app.main:app --host 0.0.0.0 --port 8000
or via ./start_backend.sh.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import settings
from .database import init_default_pool, shutdown_pools
from .routers import jobs_api, audit, auth, configs, dashboard, metadata, s3_configs, dq_trending, target_load_trending, dq_sample, admin_users, ai_reliability, ai_reliability_exec, s2tm  
from .routers import adhoc_sql_router  # ai-reliability-interactive-v1# s2tm-v1
from .routers import dq_audit_insights  # audit-insights-step2
from .routers import studio  # studio-v1
from .routers import usage  # usage-analytics-v1
from .routers import glean_bridge  # glean-bridge-v1 (retired: kept so old extension downloads answer with a clear message)
from .routers import guardrails as guardrails_router
from .routers import claude_agent  # Claude replaces Claude
from .routers import ai_agents  # qa-agents-v1
from .routers import verity  # verity-v1
from .routers import s2tm_v2  # s2tm-v2
from .routers import compare  # compare-v1
from .services.activity_log import ActivityMiddleware  # usage-analytics-v1
from .request_context import RequestEnvMiddleware  # request-env-v1
from .demo import is_demo
from .utils.logger import get_logger, init_logging


log = get_logger("main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_logging()
    settings.load()
    log.info("Starting %s v%s",
             settings.app.get("name"), settings.app.get("version"))
    if is_demo():
        from .demo.store import install as _install_demo
        _install_demo()
    else:
        init_default_pool()
    from . import storage_policy
    storage_policy.assert_dev_only_storage()    # accounts + audit only in DEV; learned data on this server; QA/PROD read-only
    from .auth import session_minutes, _secret
    _secret()                                   # logs a warning if still a placeholder
    log.info("Session length: %d minutes", session_minutes())
    from .services import config_scanner
    if (settings.app_studio().get("scanner") or {}).get("enabled", True) and not is_demo():
        config_scanner.start_scheduler()
    elif is_demo():
        config_scanner.refresh_learned()
    yield
    config_scanner.stop_scheduler()
    if not is_demo():
        shutdown_pools()
    log.info("Shutdown complete")


def _docs_open() -> bool:
    import os
    return os.environ.get("SO_API_DOCS", "").strip().lower() in ("1", "true", "yes", "on") or os.environ.get("SO_DEMO") == "1" or os.environ.get("COX_EH_DEMO") == "1" or is_demo()


app = FastAPI(
    title=settings.app.get("name", "Cox EH Framework Manager"),
    version=settings.app.get("version", "1.0.0"),
    description=("Production-grade manager for Exception Handling metadata "
                 "in CHARTER.INFA_PROCESS_METADATA_CFG."),
    lifespan=lifespan,
    # the interactive API docs list every route and its schema: open in demo, or when an administrator asks (SO_API_DOCS=1); closed on a live server
    docs_url="/docs" if _docs_open() else None,
    redoc_url="/redoc" if _docs_open() else None,
    openapi_url="/openapi.json" if _docs_open() else None,
)


# ===========================================================================
# debug-v1: per-request access log middleware
# Logs: METHOD PATH -> STATUS in TIME (size BYTES, ua "...")
# Use to identify which URLs the frontend is calling and what comes back.
# ===========================================================================
import time as _dbg_time
from starlette.middleware.base import BaseHTTPMiddleware as _DbgBaseHTTPMiddleware
from starlette.requests import Request as _DbgRequest

class _DebugAccessLog(_DbgBaseHTTPMiddleware):
    async def dispatch(self, request: _DbgRequest, call_next):
        t0 = _dbg_time.perf_counter()
        method = request.method
        path = request.url.path
        ua = request.headers.get("user-agent", "")[:80]
        try:
            response = await call_next(request)
        except Exception as exc:                                  # noqa: BLE001
            dt = _dbg_time.perf_counter() - t0
            try:
                _DBG_LOG = __import__("logging").getLogger("cox_eh.access")
                _DBG_LOG.error(
                    "%s %s -> CRASH in %.3fs (ua %r) :: %s: %s",
                    method, path, dt, ua, type(exc).__name__, exc,
                )
            except Exception:
                pass
            raise
        dt = _dbg_time.perf_counter() - t0
        size = response.headers.get("content-length", "?")
        try:
            _DBG_LOG = __import__("logging").getLogger("cox_eh.access")
            _DBG_LOG.info(
                "%s %s -> %d in %.3fs (size %s, ua %r)",
                method, path, response.status_code, dt, size, ua,
            )
        except Exception:
            pass
        return response

app.add_middleware(_DebugAccessLog)
app.add_middleware(RequestEnvMiddleware)  # request-env-v1: X-EH-Env per request


# CORS — driven by app_config.yaml
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.app.get("cors_origins", ["*"]),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-EH-Env"],
)
# usage-analytics-v1: per-request activity (authenticated API calls only;
# one small JSONL append, no DB). Outermost so it sees the final status.
app.add_middleware(ActivityMiddleware, api_prefix=settings.app.get("api_prefix", "/api/v1"))


# ---------------------------------------------------------------- routes

api_prefix = settings.app.get("api_prefix", "/api/v1")
app.include_router(auth.router,      prefix=api_prefix)
app.include_router(adhoc_sql_router.router, prefix=api_prefix)  # ai-reliability-interactive-v1  # exec-sql-prefix-fix-v1
app.include_router(dq_audit_insights.router,      prefix=api_prefix)  # audit-insights-step2
app.include_router(configs.router,   prefix=api_prefix)
app.include_router(dashboard.router, prefix=api_prefix)
app.include_router(metadata.router,  prefix=api_prefix)
app.include_router(audit.router,     prefix=api_prefix)
app.include_router(s3_configs.router, prefix=api_prefix)
app.include_router(dq_trending.router, prefix=api_prefix)
app.include_router(target_load_trending.router, prefix=api_prefix)
app.include_router(admin_users.router, prefix=api_prefix)  # phase2a-main
app.include_router(dq_sample.router, prefix="/api/v1")


app.include_router(guardrails_router.router, prefix=api_prefix)
app.include_router(claude_agent.router, prefix=api_prefix)  # Claude replaces Claude: per-person token, server side
app.include_router(claude_agent.engine_router, prefix=api_prefix)  # one AI engine choice (Claude | Kiro) for every AI feature
app.include_router(ai_reliability.router, prefix=api_prefix)  # ai-reliability-backend-v1
app.include_router(ai_reliability_exec.router, prefix=api_prefix)  # phase3-execution-v1
app.include_router(s2tm.router, prefix=api_prefix)  # s2tm-v1
app.include_router(studio.router, prefix=api_prefix)  # studio-v1
from .routers import config_ai as _config_ai  # noqa: E402
app.include_router(_config_ai.router, prefix=api_prefix)  # Configurator: Generate with AI (drafts only; nothing saved or executed)
app.include_router(usage.router, prefix=api_prefix)  # usage-analytics-v1
app.include_router(glean_bridge.router, prefix=api_prefix)  # glean-bridge-v1
app.include_router(ai_agents.router, prefix=api_prefix)  # qa-agents-v1
app.include_router(verity.router, prefix=api_prefix)  # verity-v1
app.include_router(s2tm_v2.router, prefix=api_prefix)  # s2tm-v2
app.include_router(jobs_api.router, prefix=api_prefix)  # background jobs: list, cancel, dismiss
app.include_router(compare.router, prefix=api_prefix)  # compare-v1
@app.get("/health")
def health():
    return {
        "status": "ok",
        "app": settings.app.get("name"),
        "version": settings.app.get("version"),
        "demo": is_demo(),
    }


@app.get("/")
def root():
    return {
        "message": "Cox Communications AI Exception Handling Framework Manager",
        "api_docs": "/docs",
        "api_prefix": api_prefix,
    }


# ---------------------------------------------------------------- error handler

from fastapi.exceptions import RequestValidationError    # noqa: E402

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request, exc):
    """Surface Pydantic validation errors in a UI-friendly shape."""
    return JSONResponse(
        status_code=422,
        content={
            "detail": "Request validation failed",
            "errors": exc.errors(),
        },
    )


# server-error-detail-v1: an unhandled error says what went wrong (with a
# reference to the full traceback in logs/backend.out) instead of a bare
# "Internal Server Error". Sign-in database problems get their own wording.
def _describe_error(exc: Exception) -> tuple:
    text = f"{type(exc).__name__}: {exc}".strip()
    low = text.lower()
    dbish = ("ora-" in low or "dpy-" in low or "oracledb" in type(exc).__module__.lower()
             or "auth db" in low or "databases.yaml" in low or "dedw" in low)
    if dbish:
        return 503, f"The Studio can't reach its database: {text[:400]}"
    return 500, f"Server error: {text[:400]}"


@app.exception_handler(Exception)
async def unhandled_exception_handler(request, exc):
    import uuid as _uuid
    ref = _uuid.uuid4().hex[:8]
    log.exception("Unhandled error ref=%s on %s %s", ref, request.method, request.url.path)
    code, msg = _describe_error(exc)
    return JSONResponse(status_code=code, content={"detail": f"{msg} (ref {ref} in logs/backend.out)", "ref": ref})
