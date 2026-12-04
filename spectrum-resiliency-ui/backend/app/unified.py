"""
Spectrum Resiliency One - unified application (modular monolith).

    uvicorn app.unified:app --host 127.0.0.1 --port 8100

Composition:
  * Resiliency Studio backend (app.main) - every existing /api/v1 router, unchanged: EH/S3 configs, studio
    (multi-create, bulk, compare, pipeline), SQL studio, DQ / load trending, audit insights, AI reliability,
    Verity, S2TM, users, registry, connections, audit, usage, Claude bridge.
  * Data Analysis Agent engines (package `daa`) - imported as a library: SQL guard, intent/intake,
    anomaly, detached runs (journal + replay), Claude Code runner (LIVE provider), report renderers.
  * New bounded contexts: app.resiliency (status engine, incidents, approvals, lineage), app.copilot
    (one assistant), app.reports (executive report), app.platform (session cookie, CSRF, correlation id,
    unified audit, app-state store).
  * The built React SPA is served from the same origin: one URL, one login.
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

if os.environ.get("SO_DEMO") == "1":            # one switch for the whole platform
    os.environ.setdefault("COX_EH_DEMO", "1")

from fastapi import Depends, HTTPException, Request  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402
from fastapi.exceptions import RequestValidationError  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse  # noqa: E402
from starlette.exceptions import HTTPException as StarletteHTTPException  # noqa: E402
from starlette.middleware import Middleware  # noqa: E402

from .main import app  # noqa: E402  (the Studio app, with all its routers)
from .platform import store  # noqa: E402
from .platform.security import SecurityMiddleware  # noqa: E402
from .resiliency import warehouse as wh  # noqa: E402

log = logging.getLogger("so.unified")
API = "/api/v1"
VERSION = "1.0.0"
DIST = Path(os.environ.get("SO_FRONTEND_DIST") or Path(__file__).resolve().parents[2] / "frontend_dist")

app.title = "Spectrum Resiliency One"
app.version = VERSION


# ---------------------------------------------------------------- security posture

def _check_secret() -> None:
    from .auth import _PLACEHOLDER_SECRETS
    secret = os.environ.get("COX_EH_JWT_SECRET", "")
    if wh.is_demo():
        if secret in _PLACEHOLDER_SECRETS:
            os.environ["COX_EH_JWT_SECRET"] = "demo-only-" + os.urandom(16).hex()   # random per process; demo sessions never survive a restart
        return
    if secret in _PLACEHOLDER_SECRETS or len(secret) < 32:
        raise RuntimeError("COX_EH_JWT_SECRET must be set to a random value of at least 32 characters outside DEMO mode")


_check_secret()

# Replace the Studio's permissive CORS (allow_origins=* with credentials) - unsafe once the session is a cookie.
app.middleware_stack = None     # (re)compose even if the Studio app was already started in this process (tests)
_origins = [o.strip() for o in os.environ.get("SO_CORS_ORIGINS", "").split(",") if o.strip()]
app.user_middleware = [m for m in app.user_middleware if m.cls is not CORSMiddleware]
if _origins:
    app.user_middleware.insert(0, Middleware(CORSMiddleware, allow_origins=_origins, allow_credentials=True,
                                             allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                                             allow_headers=["Content-Type", "X-CSRF-Token", "X-EH-Env", "X-SO-Client", "X-Request-ID"]))
app.add_middleware(SecurityMiddleware)          # outermost: correlation id, cookie session, CSRF, headers


# ---------------------------------------------------------------- error hygiene

@app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception):
    from .platform.context import correlation_id
    import re as _re
    import uuid as _uuid
    ref = correlation_id() or getattr(request.state, "cid", None) or request.headers.get("x-request-id") or ("c-" + _uuid.uuid4().hex[:8])
    log.exception("Unhandled error ref=%s on %s %s", ref, request.method, request.url.path)
    low = f"{type(exc).__name__} {exc}".lower()
    dbish = "ora-" in low or "dpy-" in low or "oracledb" in type(exc).__module__.lower()
    code = (_re.search(r"\b(?:ORA|DPY|DPI)-\d{4,5}\b", f"{exc}") or [None])[0] if dbish else None     # the code only, never the message
    msg = "The data service is unavailable right now" if dbish else "Something went wrong on the server"
    detail = f"{msg}{f' ({code})' if code else ''}. Reference {ref} (full details are in the server log)."
    return JSONResponse(status_code=503 if dbish else 500, content={"detail": detail, "ref": ref, **({"code": code} if code else {})}, headers={"X-Request-ID": ref})


@app.exception_handler(wh.EvidenceUnavailable)
async def _evidence_unavailable(request: Request, exc: wh.EvidenceUnavailable):
    """The evidence views are missing on this warehouse: a setup message (503), not a generic failure."""
    return JSONResponse(status_code=503, content={"detail": str(exc), "code": "EVIDENCE_UNAVAILABLE"})


@app.exception_handler(StarletteHTTPException)
async def _http(request: Request, exc: StarletteHTTPException):
    detail = exc.detail
    if isinstance(detail, str):
        detail = wh.safe_error(Exception(detail)) if ("ORA-" in detail or "DPY-" in detail or "service_name" in detail.lower()) else detail
    return JSONResponse(status_code=exc.status_code, content={"detail": detail}, headers=getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
async def _validation(request: Request, exc: RequestValidationError):
    errs = [{"loc": e.get("loc"), "msg": e.get("msg"), "type": e.get("type")} for e in exc.errors()]   # no input echo
    if request.url.path.rstrip("/").endswith("/copilot/ask"):      # the Analyst says in plain words what is wrong with the message (never the text itself)
        for e in exc.errors():
            if tuple(e.get("loc") or ())[-1:] == ("question",):
                limit = int((e.get("ctx") or {}).get("max_length") or 0)
                if e.get("type") == "string_too_long" and limit:
                    n = len(e.get("input") or "")
                    msg = (f"This message is {n:,} characters; the limit is {limit:,}. " if n else f"This message is over the limit of {limit:,} characters. ") + "Shorten it, or attach the long text as a file."
                    return JSONResponse(status_code=422, content={"detail": msg, "code": "question_too_long", "limit": limit, "length": n, "retryable": False, "errors": errs})
                return JSONResponse(status_code=422, content={"detail": "Type a question first: the message is empty.", "code": "question_empty", "retryable": False, "errors": errs})
    return JSONResponse(status_code=422, content={"detail": "Request validation failed", "errors": errs})


# ---------------------------------------------------------------- DAA engine configuration

def _configure_daa() -> None:
    from daa import config as dcfg
    if os.environ.get("SO_DAA_LIVE") == "1":
        dcfg.get_config()          # the DAA cfg files (targets, token key, app schema) - LIVE only
        return
    from .daa_bridge import runtime as daa_runtime
    if daa_runtime.enabled():      # LIVE: the DAA engine on Spectrum's own store and connections (no Oracle tables)
        try:
            daa_runtime.install()
            return
        except Exception as exc:  # noqa: BLE001 - the Analyst still works without the DAA engine
            log.warning("DAA engine bridge not installed: %s", exc)
    from cryptography.fernet import Fernet
    users = store.data_dir() / "copilot" / "users"
    users.mkdir(parents=True, exist_ok=True, mode=0o700)
    tgt = dcfg.TargetConfig(env="DEV", db="EDW", display_name="DEMO warehouse", oracle=dcfg.OracleTarget("", "", ""),
                            allowed_schemas=["CHARTER", "DODS", "ETL_AUDIT"], default_schema="CHARTER")
    dcfg.set_config(dcfg.Config(home=store.data_dir(), cfg_file=store.data_dir() / "none.cfg", app_db=dcfg.OracleTarget("", "", ""),
                                token_key=Fernet.generate_key(), targets={"DEV/EDW": tgt},
                                settings=dcfg.Settings(cookie_secure=True, users_dir=str(users), uploads_dir=str(store.data_dir() / "copilot" / "uploads"))))


# ---------------------------------------------------------------- lifespan

def _size_thread_pool() -> None:
    """Blocking endpoints and Claude runs share one worker pool (anyio's default is 40). Sized for a few hundred people: SO_THREADS (default 200)."""
    try:
        from anyio import to_thread
        to_thread.current_default_thread_limiter().total_tokens = max(40, int(os.environ.get("SO_THREADS") or 200))
    except Exception:  # noqa: BLE001 - keep the default pool rather than fail to start
        log.warning("could not resize the worker pool")



_studio_lifespan = app.router.lifespan_context


@asynccontextmanager
async def _lifespan(a):
    async with _studio_lifespan(a):
        _size_thread_pool()
        store.init()
        store.clock = lambda: wh.now().timestamp()
        _configure_daa()
        if wh.is_demo():
            log.warning("SPECTRUM ONE DEMO MODE - synthetic data only; nothing touches Oracle")
            wh.build_demo()
            from .resiliency import incidents
            incidents.seed_demo("DEV")
            for env in ("DEV",):
                incidents.scan(env)
        from .platform import housekeeping, retention
        retention.start_background()             # documents are kept at most 48 hours; sweeps every 15 minutes
        housekeeping.start_background()          # keeps the database, reports, journals and server log bounded
        yield
        housekeeping.stop_background()
        retention.stop_background()


app.router.lifespan_context = _lifespan


# ---------------------------------------------------------------- routers

from .copilot.router import router as copilot_router  # noqa: E402
from .resiliency.router import require_cap, router as so_router  # noqa: E402

app.include_router(so_router, prefix=API)
from .daa_bridge.api import router as daa_router, static_router as daa_static_router  # noqa: E402
app.include_router(daa_router, prefix=API)
app.include_router(daa_static_router)
app.include_router(copilot_router, prefix=API)
from .copilot.skills_router import router as copilot_skills_router  # noqa: E402
app.include_router(copilot_skills_router, prefix=API)
from .platform.retention_api import router as retention_router  # noqa: E402
app.include_router(retention_router, prefix=API)
from .jira.router import router as jira_router  # noqa: E402
app.include_router(jira_router, prefix=API)


@app.post(API + "/so/reports")
def generate_report(fmt: str = "pdf", user=Depends(require_cap("data.view"))):
    from .reports import executive
    if fmt not in ("pdf", "xlsx", "html", "pptx"):
        raise HTTPException(400, detail="Format must be pdf, xlsx, html or pptx")
    return executive.build(user["env"], user["email"], fmt)


class SavedReport(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    source: str = Field(min_length=1, max_length=60)          # e.g. "DQ trending", "Load trending"
    html: str = Field(min_length=20, max_length=8_000_000)


@app.post(API + "/so/reports/saved")
def save_report(body: SavedReport, user=Depends(require_cap("data.view"))):
    """Keeps a copy of a report the person just produced on a trending page, so Quality > Reports lists it.
    Private to its owner, served only as a download (never rendered inline), removed by housekeeping after
    SO_RETAIN_REPORT_DAYS like every other report."""
    import re as _re
    import time as _time
    rid = "RPT-" + store.new_id("x")[2:]
    out = store.data_dir() / "reports" / user["email"].replace("@", "_at_")
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{rid}.html"
    data = body.html.encode("utf-8")
    path.write_bytes(data)
    title = _re.sub(r"[\x00-\x1f/\\]+", " ", body.title).strip()[:160] or "Report"
    store.exec_("INSERT INTO so_reports (report_id, owner, title, kind, path, created_at, meta) VALUES (?,?,?,?,?,?,?)",
                (rid, user["email"], title, "html", str(path), _time.time(), store.jdump({"env": user["env"], "source": body.source[:60]})))
    store.audit("report", "SAVED", actor=user["email"], env=user["env"], object_type="report", object_id=rid, detail={"source": body.source[:60], "bytes": len(data)})
    return {"report_id": rid, "title": title, "url": f"/api/v1/copilot/files/{rid}"}


@app.get(API + "/so/reports")
def list_reports(user=Depends(require_cap("data.view"))):
    rows = store.rows("SELECT report_id, title, kind, created_at, meta FROM so_reports WHERE owner = ? ORDER BY created_at DESC LIMIT 50", (user["email"],))
    return {"items": [{**r, "meta": store.jload(r["meta"], {}), "url": f"/api/v1/copilot/files/{r['report_id']}"} for r in rows]}


@app.get("/api/ready")
def ready():
    """Readiness for load balancers / systemd checks: store + evidence source reachable."""
    try:
        store.one("SELECT 1 AS x")
        if wh.is_demo():
            wh.executor_for("DEV").query("SELECT 1")
        return {"ready": True, "demo": wh.is_demo(), "version": VERSION}
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=503, content={"ready": False, "detail": wh.safe_error(exc)})


@app.get("/api/live")
def live():
    return {"live": True}


# ---------------------------------------------------------------- SPA (same origin)

app.router.routes = [r for r in app.router.routes if getattr(r, "path", None) != "/"]   # the Studio's JSON "/" yields to the UI


@app.get("/{full_path:path}", include_in_schema=False)
def spa(full_path: str):
    if full_path.startswith(("api/", "docs", "openapi.json", "health")):
        raise HTTPException(404, detail="Not found")
    target = (DIST / full_path).resolve()
    if full_path and target.is_file() and DIST.resolve() in target.parents:
        headers = {"Cache-Control": "public, max-age=31536000, immutable"} if "/assets/" in f"/{full_path}" else {}
        return FileResponse(target, headers=headers)
    index = DIST / "index.html"
    if not index.exists():
        return JSONResponse({"detail": "Frontend not built. Run bin/so build"}, status_code=503)
    return FileResponse(index, headers={"Cache-Control": "no-store"})
