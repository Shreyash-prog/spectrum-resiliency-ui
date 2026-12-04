"""
FastAPI application.

Run:  uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 2

Routes:
  GET  /                          static UI
  GET  /api/health
  POST /api/auth/register | login | logout | change-password
  GET  /api/me                    includes Claude token status (never the token itself)
  PUT  /api/me/claude-token       store a token (validated live first)
  DELETE /api/me/claude-token
  GET  /api/targets               environments and their databases
  GET  /api/conversations         POST /api/conversations
  GET  /api/conversations/{id}    DELETE /api/conversations/{id}
  POST /api/ask                   Server-Sent Events (env/db per question, documents, context from other chats)
  POST /api/feedback
  POST /api/conversations/{id}/documents   upload (multipart), GET list, DELETE /api/documents/{id}
  GET  /api/documents/{id}        download an uploaded document (owner only)
  GET  /api/files/{id}            download a generated file (owner only)
  GET  /api/admin/users           admins: sign-up queue and accounts; POST .../{id}/status | /role
"""
from __future__ import annotations

import json
import logging
import logging.handlers
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from urllib.parse import quote

from . import __version__, auth, browser, catalog, clarify, claude_runner, datasets, db, documents, filegen, report, runs, vault
from . import queries as queries_mod
from .config import ConfigError, get_config
from .models import (AdminRoleRequest, AdminStatusRequest, AnswersRequest, AskRequest, ChangePasswordRequest, DisputeRequest, EvalRunRequest, FeedbackRequest, ForkRequest, PromoteRequest, ProposalAcceptRequest, SkillPreviewRequest,
                     ModesRequest, ReplayRequest, ScopeRequest, SkillCreateRequest, SkillDraftRequest, SkillRefineRequest, SkillEditRequest, SkillUpdateRequest, StackRequest,
                     LoginRequest, NewConversationRequest, RegisterRequest, TokenRequest)

log = logging.getLogger("daa")
COOKIE = "daa_session"
from ._paths import STATIC as STATIC_DIR


# --------------------------------------------------------------------------- #
# Startup / shutdown
# --------------------------------------------------------------------------- #

def _setup_logging(log_dir: str) -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    handler: logging.Handler
    try:
        os.makedirs(log_dir, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(os.path.join(log_dir, "app.log"), maxBytes=20_000_000,
                                                       backupCount=10, encoding="utf-8")
    except OSError:
        handler = logging.StreamHandler()
    handler.setFormatter(fmt)
    root.addHandler(handler)
    if os.environ.get("DAA_LOG_STDERR", "0") == "1":
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        cfg = get_config()
    except ConfigError as exc:
        logging.basicConfig(level=logging.ERROR)
        log.error("Configuration error: %s", exc)
        raise
    _setup_logging(cfg.settings.log_dir)
    log.info("Starting data_analysis_agent %s; targets: %s", __version__, ", ".join(cfg.enabled_codes()))
    db.init_app_pool(cfg)
    _sync_targets(cfg)
    cfg.users_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    cfg.uploads_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    log.info("Data folders: uploads %s, users %s", cfg.uploads_dir, cfg.users_dir)
    inside = cfg.data_inside_code_tree()
    if inside:
        log.warning("DATA FOLDER INSIDE THE CODE TREE (%s): a code deploy that replaces %s deletes it. Run scripts/migrate_data.sh.", "; ".join(inside), cfg.home)
    # v7.5: no hourly purger thread -- housekeeping.on_run_start runs when a person asks a question (nothing runs when nobody is asking)
    threading.Thread(target=browser.available, name="chromium-probe", daemon=True).start()   # warm the detection
    for t in cfg.targets.values():            # warm the data-dictionary catalogs in the background
        if t.enabled:
            try:
                catalog.get(t)
            except Exception as exc:  # noqa: BLE001
                log.warning("catalog warm-up %s: %s", t.code, exc)
    try:
        claude_runner.claude_binary()
    except claude_runner.RunnerError as exc:
        log.error("%s", exc)
    yield
    db.close_pools()
    log.info("Stopped")


def _sync_targets(cfg) -> None:
    """Mirror the cfg's targets into DAA_TARGETS so the UI and the FKs agree."""
    with db.app_conn() as conn:
        for t in cfg.targets.values():
            db.execute(conn, """
                MERGE INTO daa_targets a USING (SELECT :e AS env_code, :d AS db_code FROM dual) s
                   ON (a.env_code = s.env_code AND a.db_code = s.db_code)
                 WHEN MATCHED THEN UPDATE SET display_name = :n, allowed_schemas = :sch, row_cap = :r,
                                              timeout_sec = :t, sort_order = :o, is_enabled = :en
                 WHEN NOT MATCHED THEN INSERT (env_code, db_code, display_name, allowed_schemas, row_cap,
                                               timeout_sec, sort_order, is_enabled)
                                       VALUES (:e, :d, :n, :sch, :r, :t, :o, :en)""",
                       {"e": t.env, "d": t.db, "n": t.display_name, "sch": ",".join(t.allowed_schemas),
                        "r": t.row_cap, "t": t.timeout_sec, "o": t.sort_order, "en": "Y" if t.enabled else "N"})
        codes = [(t.env, t.db) for t in cfg.targets.values()]
        if codes:
            clause = " OR ".join(f"(env_code = '{e}' AND db_code = '{d}')" for e, d in codes)
            db.execute(conn, f"UPDATE daa_targets SET is_enabled = 'N' WHERE NOT ({clause})")


app = FastAPI(title="Data Analysis Agent", version=__version__, lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)


# --------------------------------------------------------------------------- #
# Auth dependency / cookies
# --------------------------------------------------------------------------- #

def current_user(request: Request) -> auth.User:
    user = auth.user_from_token(request.cookies.get(COOKIE))
    if not user:
        raise HTTPException(status_code=401, detail="Not signed in")
    return user


def admin_user(user: auth.User = Depends(current_user)) -> auth.User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admins only")
    return user


def _set_cookie(response: Response, token: str) -> None:
    s = get_config().settings
    response.set_cookie(COOKIE, token, max_age=s.session_hours * 3600, httponly=True,
                        secure=s.cookie_secure, samesite="lax", path="/")


def _clear_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/")


@app.exception_handler(auth.AuthError)
async def _auth_error(_: Request, exc: auth.AuthError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(vault.VaultError)
async def _vault_error(_: Request, exc: vault.VaultError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(documents.DocumentError)
async def _doc_error(_: Request, exc: documents.DocumentError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


# --------------------------------------------------------------------------- #
# Public routes
# --------------------------------------------------------------------------- #

@app.get("/api/health")
def health():
    status = db.health(check_targets=False)
    try:
        claude_runner.claude_binary()
        status["claude_code"] = True
    except claude_runner.RunnerError as exc:
        status["claude_code"] = str(exc)
    ok = status["app_db"] and status["claude_code"] is True
    return JSONResponse(status_code=200 if ok else 503,
                        content={"status": "ok" if ok else "degraded", "version": __version__,
                                 "targets": get_config().enabled_codes(), **status})


@app.post("/api/auth/register")
def register(body: RegisterRequest):
    auth.register(body.email, body.password, body.display_name)
    return {"ok": True, "message": "Request sent. An administrator will approve it; you can sign in after that."}


@app.post("/api/auth/login")
def login(body: LoginRequest, request: Request, response: Response):
    ip = request.headers.get("x-forwarded-for", request.client.host if request.client else "")
    token = auth.login(body.email, body.password, ip.split(",")[0].strip())
    _set_cookie(response, token)
    user = auth.user_from_token(token)
    return {"ok": True, "user": _me(user)}


@app.post("/api/auth/logout")
def logout(request: Request, response: Response):
    auth.logout(request.cookies.get(COOKIE))
    _clear_cookie(response)
    return {"ok": True}


# --------------------------------------------------------------------------- #
# Me / Claude token
# --------------------------------------------------------------------------- #

def _me(u: auth.User) -> Dict[str, Any]:
    st = vault.status(u.user_id)
    s = get_config().settings
    return {"user_id": u.user_id, "email": u.email, "display_name": u.display_name, "role": u.role,
            "is_admin": u.is_admin, "must_change_pwd": u.must_change_pwd,
            "limits": {"max_conversations": s.max_conversations_per_user, "upload_max_mb": s.upload_max_mb,
                       "max_docs_per_message": s.max_docs_per_message, "max_docs_per_conversation": s.max_docs_per_conversation,
                       "max_context_conversations": s.max_context_conversations},
            "pending_signups": auth.pending_count() if u.is_admin else 0,
            "features": {"chromium": browser.status()["available"], "version": __version__},
            "claude": {"connected": st.has_token,
                       "added_at": str(st.added_at) if st.added_at else None,
                       "last_ok_at": str(st.last_ok_at) if st.last_ok_at else None,
                       "expires_at": str(st.expires_at) if st.expires_at else None,
                       "days_left": st.days_left, "needs_renewal": st.needs_renewal}}


@app.get("/api/me")
def me(user: auth.User = Depends(current_user)):
    return _me(user)


@app.put("/api/me/claude-token")
def put_claude_token(body: TokenRequest, user: auth.User = Depends(current_user)):
    token = vault.validate_shape(body.token)
    check = claude_runner.validate_token_live(user.user_id, token)
    if not check["ok"]:
        raise HTTPException(status_code=400, detail=f"Claude did not accept this token: {check['detail'][:300]}")
    vault.store_token(user.user_id, token)
    vault.mark_token_ok(user.user_id)
    return {"ok": True, "claude": _me(user)["claude"]}


@app.delete("/api/me/claude-token")
def delete_claude_token(user: auth.User = Depends(current_user)):
    vault.delete_token(user.user_id)
    return {"ok": True}


@app.post("/api/auth/change-password")
def change_password(body: ChangePasswordRequest, response: Response, user: auth.User = Depends(current_user)):
    auth.change_password(user.user_id, body.current_password, body.new_password)
    token = auth.login(user.email, body.new_password, None)
    _set_cookie(response, token)
    return {"ok": True}


# --------------------------------------------------------------------------- #
# Targets
# --------------------------------------------------------------------------- #

@app.get("/api/targets")
def targets(user: auth.User = Depends(current_user)):
    cfg = get_config()
    return [{"env": env,
             "databases": [{"db": t.db, "display_name": t.display_name, "allowed_schemas": t.allowed_schemas,
                            "row_cap": t.row_cap} for t in cfg.databases(env)]}
            for env in cfg.environments()]


# --------------------------------------------------------------------------- #
# Conversations
# --------------------------------------------------------------------------- #

def _conversation_count(conn, user_id: int) -> int:
    row = db.fetch_one(conn, "SELECT COUNT(*) AS n FROM daa_conversations WHERE user_id = :u", {"u": user_id})
    return int(row["n"]) if row and row.get("n") is not None else 0


@app.get("/api/conversations")
def list_conversations(user: auth.User = Depends(current_user)):
    s = get_config().settings
    with db.app_conn() as conn:
        rows = db.fetch_all(
            conn, "SELECT conversation_id, env_code, db_code, title, created_at, updated_at FROM daa_conversations "
                  "WHERE user_id = :u ORDER BY updated_at DESC FETCH FIRST 500 ROWS ONLY", {"u": user.user_id})
        total = _conversation_count(conn, user.user_id)
    return {"conversations": [{**r, "created_at": str(r["created_at"]), "updated_at": str(r["updated_at"])} for r in rows],
            "count": total, "limit": s.max_conversations_per_user}


@app.post("/api/conversations")
def new_conversation(body: NewConversationRequest, user: auth.User = Depends(current_user)):
    s = get_config().settings
    try:
        t = get_config().target(body.env, body.db)
    except ConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    with db.app_conn() as conn:
        if _conversation_count(conn, user.user_id) >= s.max_conversations_per_user:
            raise HTTPException(status_code=409, detail=f"You have reached the limit of {s.max_conversations_per_user} "
                                                        "conversations. Delete some, or clear all, to start a new one.")
        cid = db.insert_returning_id(conn, "INSERT INTO daa_conversations (user_id, env_code, db_code) VALUES (:u, :e, :d)",
                                     {"u": user.user_id, "e": t.env, "d": t.db}, "conversation_id")
    return {"conversation_id": cid, "env_code": t.env, "db_code": t.db, "title": None}


@app.post("/api/conversations/clear")
def clear_conversations(user: auth.User = Depends(current_user)):
    """Delete every conversation of the signed-in user (their history, documents and generated files)."""
    with db.app_conn() as conn:
        rows = db.fetch_all(conn, "SELECT conversation_id FROM daa_conversations WHERE user_id = :u", {"u": user.user_id})
    for r in rows:
        _delete_conversation(int(r["conversation_id"]), user.user_id)
    return {"ok": True, "deleted": len(rows)}


def _eval_out(ev: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not ev:
        return None
    shown = [f for f in ev.get("findings") or [] if not f.get("fixed")]
    return {"grade": ev.get("grade"), "blocking": ev.get("blocking"), "repaired": ev.get("repaired"), "critic_score": ev.get("critic_score"), "corrected": ev.get("corrected"),
            "findings": shown[:12], "fixed": sum(1 for f in ev.get("findings") or [] if f.get("fixed")), "count": len(shown),
            "modes": ({"thinking": ev.get("thinking"), "memory": ev.get("memory")} if ev.get("thinking") or ev.get("memory") else None)}


def _owned_conversation(conn, conversation_id: int, user_id: int) -> Dict[str, Any]:
    row = db.fetch_one(conn, "SELECT conversation_id, user_id, env_code, db_code, title, claude_session_id "
                             "FROM daa_conversations WHERE conversation_id = :c", {"c": conversation_id})
    if not row or int(row["user_id"]) != user_id:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return row


@app.get("/api/conversations/{conversation_id}")
def get_conversation(conversation_id: int, user: auth.User = Depends(current_user)):
    with db.app_conn() as conn:
        conv = _owned_conversation(conn, conversation_id, user.user_id)
        rows = db.fetch_all(
            conn, "SELECT m.message_id, m.role, m.content, m.created_at, m.cost_usd, m.env_code, m.db_code, m.context_refs, "
                  "       (SELECT MAX(rating) FROM daa_feedback f WHERE f.message_id = m.message_id) AS rating "
                  "FROM daa_messages m WHERE m.conversation_id = :c ORDER BY m.message_id", {"c": conversation_id})
        queries = db.fetch_all(
            conn, "SELECT query_id, sql_text, status, error_text, row_count, truncated, elapsed_ms, executed_at, env_code, db_code "
                  "FROM daa_query_log WHERE conversation_id = :c ORDER BY query_id", {"c": conversation_id})
    docs = documents.list_for_conversation(conversation_id, user.user_id)
    evals: Dict[int, Dict[str, Any]] = {}
    try:
        from . import evaluation
        evals = evaluation.for_conversation(conversation_id)
    except Exception as exc:  # noqa: BLE001
        log.info("evals not loaded: %s", exc)
    with db.app_conn() as conn:
        frows = db.fetch_all(conn, "SELECT file_id, file_name, kind, size_bytes, message_id, created_at, report_id, storage_path FROM daa_files "
                                   "WHERE conversation_id = :c AND user_id = :u ORDER BY file_id", {"c": conversation_id, "u": user.user_id})
    files_out = [_file_out(f) for f in frows]
    out_queries = []
    for q in queries:
        item = {**q, "executed_at": str(q["executed_at"]), "columns": None, "rows": None, "purpose": ""}
        saved = queries_mod.load_result(user.user_id, conversation_id, int(q["query_id"]))
        if saved:
            item["columns"], item["rows"], item["purpose"] = saved.get("columns"), saved.get("rows"), saved.get("purpose", "")
        out_queries.append(item)
    return {"conversation_id": conversation_id, "env_code": conv["env_code"], "db_code": conv["db_code"],
            "title": conv["title"], "messages": [{**_message_out(r), "eval": _eval_out(evals.get(int(r["message_id"])))} for r in rows],
            "queries": out_queries, "documents": docs,
            "files": files_out}


def _file_out(f: Dict[str, Any]) -> Dict[str, Any]:
    kind = f["kind"]
    out = {"file_id": f["file_id"], "file_name": f["file_name"], "kind": kind, "size_bytes": f["size_bytes"],
           "message_id": f.get("message_id"), "created_at": str(f.get("created_at", "")), "download_url": f"/api/files/{f['file_id']}",
           "report_id": f.get("report_id")}
    if kind in filegen.PREVIEW_KINDS:
        out["preview_url"] = f"/api/files/{f['file_id']}?inline=1"
    if f.get("storage_path") is not None:
        out["available"] = os.path.exists(str(f["storage_path"]))          # False: the row exists but the file is gone from the server
    return out


MISSING_FILE_DETAIL = "This file is no longer on the server (its record exists, the file does not). Ask for it to be generated again."


def _missing_file_page(file_name: str) -> Response:
    """What a sandboxed preview frame shows when the file behind it is gone (a JSON 404 would be unreadable there)."""
    from html import escape
    body = (f"<!doctype html><html><head><meta charset='utf-8'><title>File missing</title></head><body style=\"font:14px system-ui,sans-serif;color:#5B6B82;padding:24px\">"
            f"<p><b>{escape(file_name)}</b> is no longer on the server.</p><p>{escape(MISSING_FILE_DETAIL)}</p></body></html>")
    return Response(body, status_code=404, media_type="text/html; charset=utf-8",
                    headers={"Content-Security-Policy": _SANDBOX_CSP, "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


def _message_out(r: Dict[str, Any]) -> Dict[str, Any]:
    content = str(r["content"])
    text = content
    charts: List[Any] = []
    files: List[Any] = []
    diagrams: List[Any] = []
    reports: List[Any] = []
    questions: List[Any] = []
    visuals: List[Any] = []
    dashboards: List[Any] = []
    if r["role"] == "assistant":
        try:
            blocks = json.loads(content)
            text = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
            charts = [b["chart"] for b in blocks if b.get("type") == "chart" and b.get("chart")]
            files = [b["file"] for b in blocks if b.get("type") == "file" and b.get("file")]
            diagrams = [b["diagram"] for b in blocks if b.get("type") == "diagram" and b.get("diagram")]
            reports = [b["report"] for b in blocks if b.get("type") == "report" and b.get("report")]
            questions = [b["questions"] for b in blocks if b.get("type") == "questions" and b.get("questions")]
            visuals = [b["visual"] for b in blocks if b.get("type") == "visual" and b.get("visual")]
            dashboards = [b["dashboard"] for b in blocks if b.get("type") == "dashboard" and b.get("dashboard")]
        except (json.JSONDecodeError, AttributeError, TypeError):
            pass
    refs = [int(x) for x in str(r.get("context_refs") or "").split(",") if x.strip().isdigit()]
    return {"message_id": r["message_id"], "role": r["role"], "text": text, "rating": r.get("rating"),
            "cost_usd": r.get("cost_usd"), "created_at": str(r["created_at"]),
            "env_code": r.get("env_code"), "db_code": r.get("db_code"), "context_refs": refs,
            "charts": charts, "files": files, "diagrams": diagrams, "reports": reports, "questions": questions, "visuals": visuals, "dashboards": dashboards}


@app.delete("/api/conversations/{conversation_id}")
def delete_conversation(conversation_id: int, user: auth.User = Depends(current_user)):
    _delete_conversation(conversation_id, user.user_id)
    return {"ok": True}


def _delete_conversation(conversation_id: int, user_id: int) -> None:
    datasets.delete_all(user_id, conversation_id)
    report.delete_all(user_id, conversation_id)
    for d in documents.list_for_conversation(conversation_id, user_id):
        try:
            documents.delete(int(d["doc_id"]), user_id)
        except documents.DocumentError:
            pass
    with db.app_conn() as conn:
        row = _owned_conversation(conn, conversation_id, user_id)
        if row.get("claude_session_id"):                      # v7.1: the agent's transcript file goes with the conversation
            try:
                from . import memory
                p = memory.transcript_path(user_id, str(row["claude_session_id"]))
                if p is not None:
                    p.unlink()
            except Exception as exc:  # noqa: BLE001
                log.info("transcript not removed: %s", exc)
        files = db.fetch_all(conn, "SELECT storage_path FROM daa_files WHERE conversation_id = :c", {"c": conversation_id})
        for f in files:
            try:
                os.unlink(str(f["storage_path"]))
            except OSError:
                pass
        db.execute(conn, "DELETE FROM daa_files WHERE conversation_id = :c", {"c": conversation_id})
        db.execute(conn, "DELETE FROM daa_reports WHERE conversation_id = :c", {"c": conversation_id})
        db.execute(conn, "DELETE FROM daa_feedback WHERE message_id IN "
                         "(SELECT message_id FROM daa_messages WHERE conversation_id = :c)", {"c": conversation_id})
        # v7.5: the evaluation rows and the links hang off the messages (daa_evals.message_id is a foreign key without
        # ON DELETE CASCADE, so the messages cannot go first); these tables may be absent on an older schema
        for stmt in ("DELETE FROM daa_links WHERE (from_kind = 'message' AND from_id IN (SELECT message_id FROM daa_messages WHERE conversation_id = :c)) "
                     "OR (to_kind = 'message' AND to_id IN (SELECT message_id FROM daa_messages WHERE conversation_id = :c))",
                     "DELETE FROM daa_evals WHERE conversation_id = :c",
                     "DELETE FROM daa_evals WHERE message_id IN (SELECT message_id FROM daa_messages WHERE conversation_id = :c)"):
            try:
                db.execute(conn, stmt, {"c": conversation_id})
            except Exception as exc:  # noqa: BLE001
                log.info("evaluation rows not removed (%s): %s", stmt.split()[2], exc)
        db.execute(conn, "DELETE FROM daa_messages WHERE conversation_id = :c", {"c": conversation_id})
        for stmt in ("DELETE FROM daa_decisions WHERE conversation_id = :c", "DELETE FROM daa_memory_terms WHERE conversation_id = :c",   # v7.1 memory
                     "UPDATE daa_skill_runs SET conversation_id = NULL WHERE conversation_id = :c"):                                        # v7.3 skills
            try:
                db.execute(conn, stmt, {"c": conversation_id})
            except Exception as exc:  # noqa: BLE001
                log.info("memory rows not removed (%s): %s", stmt.split()[2], exc)
        db.execute(conn, "UPDATE daa_query_log SET conversation_id = NULL, pinned = 'N' WHERE conversation_id = :c", {"c": conversation_id})
        db.execute(conn, "DELETE FROM daa_conversations WHERE conversation_id = :c", {"c": conversation_id})


# --------------------------------------------------------------------------- #
# Documents (uploads) and generated files
# --------------------------------------------------------------------------- #

@app.post("/api/conversations/{conversation_id}/documents")
async def upload_documents(conversation_id: int, files: List[UploadFile] = File(...),
                           user: auth.User = Depends(current_user)):
    s = get_config().settings
    with db.app_conn() as conn:
        _owned_conversation(conn, conversation_id, user.user_id)
    if len(files) > s.max_docs_per_message:
        raise HTTPException(status_code=400, detail=f"At most {s.max_docs_per_message} documents per message")
    stored = []
    warnings: List[str] = []
    for f in files:
        data = await f.read(s.upload_max_mb * 1024 * 1024 + 1)
        notes: List[str] = []
        docs = documents.store_many(user.user_id, conversation_id, f.filename or "document", f.content_type or "", data, notes_out=notes)
        warnings.extend(f"{f.filename}: {n}" for n in notes)
        for doc in docs:
            stored.append({"doc_id": doc.doc_id, "file_name": doc.file_name, "size_bytes": doc.size_bytes,
                           "text_chars": doc.text_chars, "extract_status": doc.extract_status,
                           "from_archive": (f.filename or "archive") if len(docs) > 1 or (f.filename or "").lower().endswith(".zip") else None})
    return {"documents": stored, "warnings": warnings}


@app.get("/api/conversations/{conversation_id}/documents")
def list_documents(conversation_id: int, user: auth.User = Depends(current_user)):
    with db.app_conn() as conn:
        _owned_conversation(conn, conversation_id, user.user_id)
    return {"documents": documents.list_for_conversation(conversation_id, user.user_id)}


@app.delete("/api/documents/{doc_id}")
def delete_document(doc_id: int, user: auth.User = Depends(current_user)):
    documents.delete(doc_id, user.user_id)
    return {"ok": True}


@app.get("/api/documents/{doc_id}")
def download_document(doc_id: int, user: auth.User = Depends(current_user)):
    row = documents.get_doc(doc_id, user.user_id)
    if not row:
        raise HTTPException(status_code=404, detail="Document not found")
    if not os.path.exists(str(row["storage_path"])):
        raise HTTPException(status_code=404, detail="This document is no longer on the server (its record exists, the file does not). Attach it again.")
    return FileResponse(str(row["storage_path"]), filename=row["file_name"],
                        media_type=row.get("mime_type") or "application/octet-stream")


_MEDIA = {"pdf": "application/pdf", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          "csv": "text/csv", "json": "application/json", "html": "text/html; charset=utf-8", "png": "image/png",
          "jpeg": "image/jpeg", "jpg": "image/jpeg", "svg": "image/svg+xml", "md": "text/markdown; charset=utf-8",
          "sql": "text/plain; charset=utf-8", "txt": "text/plain; charset=utf-8",
          "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "webp": "image/webp", "gif": "image/gif"}

# Inline previews of generated HTML / SVG run in an opaque origin with no network, no cookies for sub-requests and no
# access to this app: the sandbox CSP makes the browser treat the document as cross-origin even though it is served
# from our host, and the UI additionally embeds it in <iframe sandbox="allow-scripts">.
_SANDBOX_CSP = "sandbox allow-scripts allow-downloads; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'"


def _preview_token(file_id: int, user_id: int) -> str:
    """Short-lived, signed token so the sandboxed preview iframe (opaque origin: the session cookie is not sent
    with its requests) can fetch exactly one file for the signed-in user."""
    from cryptography.fernet import Fernet
    return Fernet(get_config().token_key).encrypt(json.dumps({"f": int(file_id), "u": int(user_id)}).encode()).decode()


def _user_from_preview_token(token: str, file_id: int) -> Optional[int]:
    from cryptography.fernet import Fernet, InvalidToken
    try:
        data = json.loads(Fernet(get_config().token_key).decrypt(token.encode(), ttl=PREVIEW_TOKEN_TTL_SEC))
    except (InvalidToken, ValueError, TypeError):
        return None
    return int(data["u"]) if int(data.get("f", -1)) == int(file_id) else None


PREVIEW_TOKEN_TTL_SEC = 15 * 60


@app.get("/api/files/{file_id}/preview-url")
def preview_url(file_id: int, user: auth.User = Depends(current_user)):
    row = filegen.get_file(file_id, user.user_id)
    if not row or row["kind"] not in filegen.PREVIEW_KINDS:
        raise HTTPException(status_code=404, detail="No preview for this file")
    if not os.path.exists(str(row["storage_path"])):
        raise HTTPException(status_code=404, detail=MISSING_FILE_DETAIL)
    tok = quote(_preview_token(file_id, user.user_id))
    if row["kind"] in filegen.RENDERED_PREVIEW_KINDS:
        url = f"/api/files/{file_id}/preview?t={tok}"
    else:
        url = f"/api/files/{file_id}?inline=1&t={tok}"
    return {"url": url, "kind": row["kind"], "file_name": row["file_name"], "expires_in_sec": PREVIEW_TOKEN_TTL_SEC,
            "mode": "image" if row["kind"] in ("png", "jpeg", "jpg") else ("native" if row["kind"] == "pdf" else "sandbox")}


@app.get("/api/files/{file_id}/preview")
def preview_file(file_id: int, request: Request, t: str = ""):
    """HTML view of an Excel/CSV/text/SQL/Markdown/JSON file, rendered on the server and served sandboxed."""
    from .render import preview as preview_mod
    user = auth.user_from_token(request.cookies.get(COOKIE))
    user_id = user.user_id if user else (_user_from_preview_token(t, file_id) if t else None)
    if user_id is None:
        raise HTTPException(status_code=401, detail="Not signed in")
    row = filegen.get_file(file_id, user_id)
    if not row or row["kind"] not in filegen.RENDERED_PREVIEW_KINDS:
        raise HTTPException(status_code=404, detail="No preview for this file")
    if not os.path.exists(str(row["storage_path"])):
        return _missing_file_page(row["file_name"])
    try:
        with open(str(row["storage_path"]), "rb") as fh:
            page = preview_mod.render(row["kind"], fh.read(), row["file_name"])
    except Exception as exc:  # noqa: BLE001
        log.warning("preview of file %s failed: %s", file_id, exc)
        raise HTTPException(status_code=500, detail="Could not render a preview; download the file instead")
    return Response(page, media_type="text/html; charset=utf-8",
                    headers={"Content-Security-Policy": _SANDBOX_CSP, "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
                             "Referrer-Policy": "no-referrer"})


@app.get("/api/files/{file_id}")
def download_file(file_id: int, request: Request, inline: int = 0, t: str = ""):
    """Download (cookie session) or inline preview (cookie session, or a preview token for sandboxed frames)."""
    user = auth.user_from_token(request.cookies.get(COOKIE))
    user_id = user.user_id if user else None
    if user_id is None and inline and t:
        user_id = _user_from_preview_token(t, file_id)
    if user_id is None:
        raise HTTPException(status_code=401, detail="Not signed in")
    row = filegen.get_file(file_id, user_id)
    if not row:
        raise HTTPException(status_code=404, detail="File not found")
    if not os.path.exists(str(row["storage_path"])):
        if inline:
            return _missing_file_page(row["file_name"])
        raise HTTPException(status_code=404, detail=MISSING_FILE_DETAIL)
    kind = row["kind"]
    media = _MEDIA.get(kind, "application/octet-stream")
    if inline and kind in filegen.PREVIEW_KINDS:
        headers = {"Content-Disposition": f"inline; filename*=UTF-8''{quote(row['file_name'])}", "X-Content-Type-Options": "nosniff",
                   "Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}
        if kind in ("html", "svg"):
            headers["Content-Security-Policy"] = _SANDBOX_CSP
            headers["Cross-Origin-Opener-Policy"] = "same-origin"
        return FileResponse(str(row["storage_path"]), media_type=media, headers=headers)
    return FileResponse(str(row["storage_path"]), filename=row["file_name"], media_type=media,
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


# --------------------------------------------------------------------------- #
# Reports
# --------------------------------------------------------------------------- #

@app.get("/api/reports")
def list_reports(user: auth.User = Depends(current_user)):
    """Every built report of the signed-in user (newest first) with its files."""
    with db.app_conn() as conn:
        rows = db.fetch_all(conn, "SELECT r.report_id, r.conversation_id, r.title, r.status, r.env_code, r.db_code, r.created_at, r.updated_at, r.built_at, "
                                  "       c.title AS conversation_title "
                                  "FROM daa_reports r JOIN daa_conversations c ON c.conversation_id = r.conversation_id "
                                  "WHERE r.user_id = :u ORDER BY NVL(r.built_at, r.updated_at) DESC FETCH FIRST 300 ROWS ONLY", {"u": user.user_id})
        frows = db.fetch_all(conn, "SELECT file_id, file_name, kind, size_bytes, message_id, created_at, report_id, storage_path FROM daa_files "
                                   "WHERE user_id = :u AND report_id IS NOT NULL ORDER BY file_id", {"u": user.user_id})
    by_rep: Dict[int, List[Dict[str, Any]]] = {}
    for f in frows:
        by_rep.setdefault(int(f["report_id"]), []).append(_file_out(f))
    out = []
    for r in rows:
        out.append({"report_id": r["report_id"], "conversation_id": r["conversation_id"], "title": r["title"], "status": r["status"],
                    "env_code": r["env_code"], "db_code": r["db_code"], "created_at": str(r["created_at"]), "updated_at": str(r["updated_at"]),
                    "built_at": str(r["built_at"]) if r.get("built_at") else None, "conversation_title": r["conversation_title"],
                    "files": by_rep.get(int(r["report_id"]), [])})
    return {"reports": out, "count": len(out)}


@app.get("/api/reports/{report_id}")
def get_report(report_id: int, user: auth.User = Depends(current_user)):
    with db.app_conn() as conn:
        row = db.fetch_one(conn, "SELECT report_id, conversation_id FROM daa_reports WHERE report_id = :r AND user_id = :u", {"r": report_id, "u": user.user_id})
    if not row:
        raise HTTPException(status_code=404, detail="Report not found")
    try:
        rep = report.load(user.user_id, int(row["conversation_id"]), report_id)
    except report.ReportError:
        raise HTTPException(status_code=404, detail="Report content not found")
    return {"outline": report.outline(rep), "sections": [{"id": sec["id"], "title": sec["title"],
            "blocks": [{k: v for k, v in b.items() if k not in ("rows",)} for b in sec["blocks"]]} for sec in rep["sections"]]}


# --------------------------------------------------------------------------- #
# Ask (SSE)
# --------------------------------------------------------------------------- #

@app.post("/api/ask")
def ask(body: AskRequest, user: auth.User = Depends(current_user)):
    cfg = get_config()
    question = body.question.strip()
    if len(question) > cfg.settings.max_question_chars:
        raise HTTPException(status_code=400, detail=f"Question is too long (max {cfg.settings.max_question_chars} characters)")
    with db.app_conn() as conn:
        conv = _owned_conversation(conn, body.conversation_id, user.user_id)
    env = (body.env or conv["env_code"]).strip().upper()
    dbn = (body.db or conv["db_code"]).strip().upper()
    try:
        target = cfg.target(env, dbn)
    except ConfigError as exc:
        raise HTTPException(status_code=400, detail=f"That database is not available: {exc}")
    switched_from = ""
    if (target.env, target.db) != (conv["env_code"], conv["db_code"]):
        switched_from = f"{conv['env_code']}/{conv['db_code']}"
    with db.app_conn() as conn:
        db.execute(conn, "UPDATE daa_conversations SET env_code = :e, db_code = :d, updated_at = SYSTIMESTAMP "
                         "WHERE conversation_id = :c", {"e": target.env, "d": target.db, "c": body.conversation_id})
    doc_ids = [int(d) for d in body.document_ids][: cfg.settings.max_docs_per_conversation]      # uploads are capped per message; a zip's members are not
    if doc_ids:
        known = {int(d["doc_id"]) for d in documents.list_for_conversation(body.conversation_id, user.user_id)}
        if not set(doc_ids) <= known:
            raise HTTPException(status_code=400, detail="One of the attached documents does not belong to this conversation")
    ctx_ids = [int(c) for c in body.context_conversation_ids if int(c) != body.conversation_id][: cfg.settings.max_context_conversations]
    answers = None
    if body.answers_for:
        answers = clarify.load(user.user_id, body.conversation_id, body.answers_for)
        if answers and answers.get("status") == "pending":
            clarify.mark(user.user_id, body.conversation_id, body.answers_for, "answered_in_text")
        if answers:
            answers = clarify.set_flags(user.user_id, body.conversation_id, body.answers_for, delivered=True) or answers
    else:
        stale = clarify.pending(user.user_id, body.conversation_id)       # the user moved on without answering
        if stale:
            clarify.mark(user.user_id, body.conversation_id, stale["set_id"], "superseded")
        # v7.9: answers given after the tool stopped waiting that no message carried yet (the browser closed, the
        # person typed instead of pressing Send): the next message carries them, so nothing is asked twice
        late = clarify.undelivered(user.user_id, body.conversation_id)
        if late:
            answers = clarify.set_flags(user.user_id, body.conversation_id, late["set_id"], delivered=True) or late

    skill_inv = None
    if body.skill:
        skill_inv = {"none": True} if body.skill.none else {"skill_id": int(body.skill.skill_id), "params": dict(body.skill.params or {})}

    def factory():
        return claude_runner.run_question(user.user_id, body.conversation_id, target, question,
                                          conv.get("claude_session_id"), switched_from=switched_from,
                                          document_ids=doc_ids, context_conversation_ids=ctx_ids, answers=answers, skill=skill_inv,
                                          modes={"thinking": body.thinking, "memory": body.memory})
    try:
        run = runs.manager.start(user.user_id, body.conversation_id, question, factory)
    except runs.RunBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return _sse(runs.manager.attach(run, 0), run)


def _sse(events, run) -> StreamingResponse:
    head = ({"type": "run", "run_id": run.run_id, "seq": run.seq, "started_at": run.started_at} if isinstance(run, runs.Run)
            else {"type": "run", "run_id": run.get("run_id"), "seq": run.get("seq", 0), "started_at": run.get("started_at")})

    def gen():
        yield f"data: {json.dumps(head, default=str)}\n\n"
        try:
            for event in events:
                yield f"data: {json.dumps(event, default=str, ensure_ascii=False)}\n\n"
        except GeneratorExit:      # client went away: the run keeps going in its own thread
            raise
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/conversations/{conversation_id}/run")
def run_status(conversation_id: int, user: auth.User = Depends(current_user)):
    """Is a question running in this conversation (so a reloaded page can re-attach)?"""
    with db.app_conn() as conn:
        _owned_conversation(conn, conversation_id, user.user_id)
    run = runs.manager.current(conversation_id)
    if run and run.user_id == user.user_id:
        return run.status()
    st = runs.manager.file_status(user.user_id, conversation_id)      # a run owned by another worker
    if not st:
        return {"running": False}
    return {k: v for k, v in st.items() if k not in ("pid", "attachable", "finished_at")}


@app.get("/api/conversations/{conversation_id}/run/stream")
def run_stream(conversation_id: int, from_seq: int = 0, user: auth.User = Depends(current_user)):
    """Re-attach to the live (or recently finished) run: replays events after from_seq, then follows it."""
    with db.app_conn() as conn:
        _owned_conversation(conn, conversation_id, user.user_id)
    run = runs.manager.current(conversation_id)
    if run and run.user_id == user.user_id:
        return _sse(runs.manager.attach(run, from_seq), run)
    st = runs.manager.file_status(user.user_id, conversation_id)
    if not st or not st.get("attachable"):
        raise HTTPException(status_code=404, detail="No run to attach to")
    return _sse(runs.manager.file_attach(user.user_id, conversation_id, from_seq, cfg_keepalive()), st)


@app.get("/api/conversations/{conversation_id}/questions/pending")
def pending_questions(conversation_id: int, user: auth.User = Depends(current_user)):
    with db.app_conn() as conn:
        _owned_conversation(conn, conversation_id, user.user_id)
    q = clarify.pending(user.user_id, conversation_id)
    return {"pending": q}


@app.post("/api/conversations/{conversation_id}/questions/{set_id}/answers")
def answer_questions(conversation_id: int, set_id: str, body: AnswersRequest, user: auth.User = Depends(current_user)):
    """Record the user's choices. If the run that asked is still waiting inside ask_user it picks them up; otherwise the
    UI sends them as the next message (answers_for) and the session resumes."""
    with db.app_conn() as conn:
        _owned_conversation(conn, conversation_id, user.user_id)
    qset = clarify.answer(user.user_id, conversation_id, set_id, [a.model_dump() for a in body.answers], body.skipped)
    if not qset:
        raise HTTPException(status_code=404, detail="Those questions are no longer open")
    run = runs.manager.current(conversation_id)
    running = bool(run and not run.done and run.user_id == user.user_id)
    if not running:
        st = runs.manager.file_status(user.user_id, conversation_id)
        running = bool(st and st.get("running"))
    # v7.9: say what will happen to the answers -- the waiting tool reads them (picked_up), or the run has moved on and
    # they go in as the next message (now, or when the run ends); the browser acts on this, not on its own timer
    import time as _t
    in_wait = running and not qset.get("deferred") and bool(qset.get("wait_until")) and _t.time() < float(qset["wait_until"])
    picked = clarify.picked_up(qset, running) or (qset["status"] == "skipped" and in_wait)
    if picked:
        qset = clarify.set_flags(user.user_id, conversation_id, set_id, delivered=True) or qset
    return {"ok": True, "status": qset["status"], "run_waiting": picked, "picked_up": picked, "run_running": running,
            "answers_text": clarify.answers_text(qset), "set": qset}


# --------------------------------------------------------------------------- #
# Memory engine (v7.1): what the tool remembers, and the person's control over it
# --------------------------------------------------------------------------- #

@app.get("/api/conversations/{conversation_id}/memory")
def conversation_memory(conversation_id: int, user: auth.User = Depends(current_user)):
    from . import memory
    with db.app_conn() as conn:
        row = _owned_conversation(conn, conversation_id, user.user_id)
        try:
            extra = db.fetch_one(conn, "SELECT session_rollovers, summary_upto_message_id FROM daa_conversations WHERE conversation_id = :c", {"c": conversation_id}) or {}
        except Exception:  # noqa: BLE001
            extra = {}
    try:
        target = get_config().target(row["env_code"], row["db_code"])
    except ConfigError:
        target = None
    cp = memory.last_checkpoint(conversation_id)
    checkpoint = None
    if cp:
        left = [a for a in cp.get("asks") or [] if a.get("status") != "done"]
        checkpoint = {"message_id": cp.get("message_id"), "stopped_by": cp.get("stopped_by"), "elapsed_sec": cp.get("elapsed_sec"), "last_tool": cp.get("last_tool"),
                      "asks": cp.get("asks") or [], "left": len(left), "datasets": cp.get("datasets") or []}
    decisions = memory.active_decisions(user.user_id, conversation_id, target)
    summary = memory.get_summary(conversation_id)
    defaults = memory.user_defaults(user.user_id)
    pinned = []
    try:
        for name in sorted(datasets.pinned_conversations().get((user.user_id, conversation_id), set())):
            pinned.append(name)
    except Exception:  # noqa: BLE001
        pass
    ds = []
    try:
        for m in datasets.brief_list(user.user_id, conversation_id):
            ds.append({"name": m["name"], "rows": m.get("rows"), "kind": m.get("kind"), "pinned": m["name"] in pinned, "has_recipe": m.get("kind") == "extract"})
    except Exception:  # noqa: BLE001
        pass
    for name in pinned:                       # pinned but its file expired: the recipe still re-hydrates it
        if not any(d["name"] == name for d in ds):
            ds.append({"name": name, "rows": None, "kind": "extract", "pinned": True, "has_recipe": True, "expired": True})
    avoided = {}
    if target is not None:
        from . import knowledge
        avoided = knowledge.avoid_list(target)
    from . import modes as _modes
    mres = _modes.resolve(user.user_id, conversation_id, target)
    return {"enabled": bool(get_config().settings.memory_enabled), "checkpoint": checkpoint, "decisions": decisions, "summary": summary,
            "defaults": defaults, "datasets": ds, "avoided": [{"table": k, **v} for k, v in avoided.items()],
            "modes": {**_modes.for_record(mres), "chosen": _modes.conversation_modes(user.user_id, conversation_id)},
            "rollovers": int(extra.get("session_rollovers") or 0), "settings": {"pin_days": get_config().settings.pin_days,
            "dataset_ttl_hours": get_config().settings.dataset_ttl_hours, "rollover_messages": get_config().settings.session_rollover_messages}}


@app.delete("/api/conversations/{conversation_id}/memory/decisions/{decision_id}")
def forget_decision(conversation_id: int, decision_id: int, user: auth.User = Depends(current_user)):
    from . import memory
    with db.app_conn() as conn:
        _owned_conversation(conn, conversation_id, user.user_id)
    n = memory.forget(user.user_id, decision_id=decision_id)
    if not n:
        raise HTTPException(status_code=404, detail="That decision is not active")
    return {"ok": True}


@app.post("/api/conversations/{conversation_id}/memory/decisions/{decision_id}/restore")
def restore_decision(conversation_id: int, decision_id: int, user: auth.User = Depends(current_user)):
    """v7.5: undo a forget -- the row was only deactivated. A newer active decision with the same key wins, so the
    restore is refused when one exists."""
    with db.app_conn() as conn:
        _owned_conversation(conn, conversation_id, user.user_id)
        row = db.fetch_one(conn, "SELECT scope, k, conversation_id, env_code, db_code FROM daa_decisions WHERE decision_id = :i AND user_id = :u", {"i": decision_id, "u": user.user_id})
        if not row:
            raise HTTPException(status_code=404, detail="No such decision")
        clash = db.fetch_one(conn, "SELECT decision_id FROM daa_decisions WHERE user_id = :u AND scope = :s AND k = :k AND active = 'Y' AND decision_id <> :i "
                                   "AND NVL(conversation_id, -1) = NVL(:c, -1)", {"u": user.user_id, "s": row["scope"], "k": row["k"], "i": decision_id, "c": row.get("conversation_id")})
        if clash:
            raise HTTPException(status_code=409, detail="A newer decision with the same key is active; forget that one first")
        db.execute(conn, "UPDATE daa_decisions SET active = 'Y', replaced_by = NULL WHERE decision_id = :i AND user_id = :u", {"i": decision_id, "u": user.user_id})
    return {"ok": True}


@app.delete("/api/conversations/{conversation_id}/memory")
def forget_conversation_memory(conversation_id: int, user: auth.User = Depends(current_user)):
    """Forget what this conversation settled: its decisions, its checkpoint (nothing to resume), its summary."""
    from . import memory
    with db.app_conn() as conn:
        _owned_conversation(conn, conversation_id, user.user_id)
    n = memory.forget(user.user_id, conversation_id=conversation_id)
    try:
        with db.app_conn() as conn:
            db.execute(conn, "UPDATE daa_messages SET checkpoint = NULL WHERE conversation_id = :c", {"c": conversation_id})
            db.execute(conn, "UPDATE daa_conversations SET summary = NULL, summary_upto_message_id = NULL WHERE conversation_id = :c", {"c": conversation_id})
    except Exception as exc:  # noqa: BLE001
        log.info("memory reset partial: %s", exc)
    return {"ok": True, "decisions_forgotten": n}


@app.post("/api/conversations/{conversation_id}/memory/datasets/{name}/pin")
def pin_dataset_api(conversation_id: int, name: str, user: auth.User = Depends(current_user), unpin: bool = False):
    with db.app_conn() as conn:
        _owned_conversation(conn, conversation_id, user.user_id)
    res = datasets.pin(user.user_id, conversation_id, name, not unpin)
    if res.get("error"):
        raise HTTPException(status_code=400, detail=res["error"])
    return res


@app.delete("/api/conversations/{conversation_id}/memory/avoid/{table}")
def unavoid_table(conversation_id: int, table: str, user: auth.User = Depends(current_user)):
    from . import knowledge
    with db.app_conn() as conn:
        row = _owned_conversation(conn, conversation_id, user.user_id)
    target = get_config().target(row["env_code"], row["db_code"])
    return {"ok": True, "removed": knowledge.unavoid(target, table)}


# ---- v7.4 modes: the Thinking and Memory switches ------------------------------------------------------------
@app.get("/api/me/modes")
def me_modes(env: Optional[str] = None, db_: Optional[str] = Query(None, alias="db"), conversation_id: Optional[int] = None, user: auth.User = Depends(current_user)):
    """What the run-options control shows: the modes in force (for a chat when given), the options with their
    hints and what the admin caps, the person's defaults, what Thinking has cost here lately."""
    from . import modes
    target = _target_of(env, db_, user) if env and db_ else None
    if conversation_id:
        with db.app_conn() as conn:
            row = _owned_conversation(conn, conversation_id, user.user_id)
        if not target:
            target = get_config().target(row["env_code"], row["db_code"])
    return modes.options(user.user_id, target, conversation_id)


@app.put("/api/me/modes")
def me_modes_set(body: ModesRequest, user: auth.User = Depends(current_user)):
    """Choose (or clear) the person's default modes."""
    from . import modes
    try:
        return modes.set_user_default(user.user_id, body.thinking, body.memory, clear=body.clear)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/conversations/{conversation_id}/modes")
def conversation_modes(conversation_id: int, user: auth.User = Depends(current_user)):
    from . import modes
    with db.app_conn() as conn:
        row = _owned_conversation(conn, conversation_id, user.user_id)
    target = get_config().target(row["env_code"], row["db_code"])
    res = modes.resolve(user.user_id, conversation_id, target)
    return {"conversation_id": conversation_id, **modes.for_record(res), "chosen": modes.conversation_modes(user.user_id, conversation_id)}


@app.put("/api/conversations/{conversation_id}/modes")
def conversation_modes_set(conversation_id: int, body: ModesRequest, user: auth.User = Depends(current_user)):
    """Set the chat's modes (they hold for every later question of the chat until changed); clear removes them."""
    from . import modes
    with db.app_conn() as conn:
        row = _owned_conversation(conn, conversation_id, user.user_id)
    target = get_config().target(row["env_code"], row["db_code"])
    try:
        modes.set_conversation_modes(user.user_id, conversation_id, target, body.thinking, body.memory, clear=body.clear)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    res = modes.resolve(user.user_id, conversation_id, target)
    return {"ok": True, "conversation_id": conversation_id, **modes.for_record(res), "chosen": modes.conversation_modes(user.user_id, conversation_id)}


@app.get("/api/me/memory")
def my_memory(user: auth.User = Depends(current_user)):
    from . import memory
    return {"defaults": memory.user_defaults(user.user_id)}


@app.delete("/api/me/memory/{kind}/{key}")
def mute_default(kind: str, key: str, user: auth.User = Depends(current_user), restore: bool = False):
    """Mute a learned default ("stop assuming I want Excel"); restore=true brings it back."""
    from . import memory
    n = memory.mute_preference(user.user_id, kind[:20], key[:200], muted=not restore)
    if not n:
        raise HTTPException(status_code=404, detail="No such learned default")
    return {"ok": True, "muted": not restore}


# --------------------------------------------------------------------------- #
# Skills (v7.3)
# --------------------------------------------------------------------------- #

def _target_of(env: Optional[str], dbc: Optional[str], user: auth.User, conversation_id: Optional[int] = None):
    cfg = get_config()
    if env and dbc:
        try:
            return cfg.target(env.strip().upper(), dbc.strip().upper())
        except ConfigError as exc:
            raise HTTPException(status_code=400, detail=f"That database is not available: {exc}")
    if conversation_id:
        with db.app_conn() as conn:
            row = _owned_conversation(conn, conversation_id, user.user_id)
        return cfg.target(row["env_code"], row["db_code"])
    raise HTTPException(status_code=400, detail="env and db are required")


def _skill_or_404(skill_id: int, user: auth.User) -> Dict[str, Any]:
    from .skills import store
    sk = store.get(skill_id, user.user_id)
    if not sk:
        raise HTTPException(status_code=404, detail="Skill not found")
    return sk


@app.get("/api/skills")
def skills_list(env: Optional[str] = None, db_: Optional[str] = Query(None, alias="db"), q: Optional[str] = None, kind: Optional[str] = None, archived: bool = False,
                user: auth.User = Depends(current_user)):
    from .skills import store
    target = _target_of(env, db_, user) if env and db_ else None
    return {"skills": store.list_for(user.user_id, target, q or "", include_archived=archived, kind=kind), "enabled": bool(get_config().settings.skills_enabled)}


@app.post("/api/skills")
def skills_create(body: SkillCreateRequest, user: auth.User = Depends(current_user)):
    from .skills import model, store
    target = _target_of(body.env, body.db, user)
    try:
        d = model.validate(body.definition)
        _guard_recipes_or_400(d, target)                        # v7.6: no recipe the SQL guard would refuse is ever saved
        sk = store.create(user.user_id, target, d, source_message_id=body.source_message_id, note=body.note or "")
    except model.SkillError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        log.exception("skill not saved")
        raise HTTPException(status_code=500, detail=f"The skill could not be saved: {type(exc).__name__}: {str(exc)[:200]}")
    return {"ok": True, "skill": sk, "warnings": model.lint(sk["definition"])}


def _guard_recipes_or_400(d: Dict[str, Any], target: Any) -> None:
    from .skills import model
    probs = model.guard_recipes(d, target)
    if probs:
        raise HTTPException(status_code=400, detail=probs[0] + (f" (+{len(probs) - 1} more)" if len(probs) > 1 else ""))


@app.post("/api/skills/draft")
def skills_draft(body: SkillDraftRequest, user: auth.User = Depends(current_user)):
    """A draft definition (not saved): from one of the person's answers, or from a plain description."""
    from .skills import author, model
    try:
        if body.message_id:
            d = author.draft_from_run(int(body.message_id), user.user_id, body.name, body.description, include=body.include)
            if not d:
                raise HTTPException(status_code=404, detail="That answer is not yours, or has no question before it")
            meta = d.pop("meta", {})
            return {"draft": d, "from": "message", "meta": meta}
        if body.text:
            return {"draft": author.draft_from_description(body.text, body.name), "from": "description"}
    except model.SkillError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    raise HTTPException(status_code=400, detail="Give a message_id or a description")


@app.get("/api/skills/turns")
def skills_turns(message_id: int, user: auth.User = Depends(current_user)):
    """v7.3.1: the turns of the conversation up to that answer, for choosing what a skill is learned from."""
    from .skills import author
    t = author.turns_of(int(message_id), user.user_id)
    if t is None:
        raise HTTPException(status_code=404, detail="That answer is not yours")
    return t


@app.post("/api/skills/draft/refine")
def skills_draft_refine(body: SkillRefineRequest, user: auth.User = Depends(current_user)):
    """v7.3.1: one refinement of a draft -- nothing is stored; the UI keeps the draft until Save."""
    from .skills import author, model
    try:
        d = body.definition
        if body.action == "make_input":
            d = author.make_input(d, body.literal or {}, body.name, body.type)
        elif body.action == "drop_recipe":
            d = author.drop_recipe(d, int(body.step or 0), int(body.index or 0))
        elif body.action == "drop_decision":
            d = author.drop_decision(d, body.key or "")
        else:                                                   # "validate" and anything else: normalise and check
            d = model.validate(d)
        d.pop("meta", None)
        out = {"draft": d, "literals": author.literals_of(d), "warnings": model.lint(d)}
        if body.env and body.db:                                # v7.6: the recipes against the target's SQL guard, before Save
            try:
                out["problems"] = model.guard_recipes(d, _target_of(body.env, body.db, user))
            except HTTPException:
                out["problems"] = []
        return out
    except model.SkillError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/skills/proposals")
def skills_proposals(message_id: Optional[int] = None, user: auth.User = Depends(current_user)):
    from .skills import store
    props = store.proposals(user.user_id, message_id)
    for p in props:                                     # the draft is large; the list carries only what the banner shows
        if p["kind"] == "save":
            d = p["payload"].get("draft") or {}
            p["payload"] = {"why": p["payload"].get("why"), "name": d.get("name"), "steps": len(d.get("steps") or []), "params": [x["name"] for x in d.get("params") or []]}
    return {"proposals": props}


@app.post("/api/skills/proposals/{proposal_id}/accept")
def skills_proposal_accept(proposal_id: int, body: ProposalAcceptRequest, user: auth.User = Depends(current_user)):
    from .skills import learn, store
    props = [p for p in store.proposals(user.user_id) if p["proposal_id"] == proposal_id]
    if not props:
        raise HTTPException(status_code=404, detail="That proposal is no longer pending")
    with db.app_conn() as conn:
        row = db.fetch_one(conn, "SELECT env_code, db_code FROM daa_messages WHERE message_id = :m", {"m": props[0]["message_id"]})
    target = get_config().target(row["env_code"], row["db_code"]) if row else None
    if target is None:
        raise HTTPException(status_code=400, detail="The answer this proposal came from is gone")
    res = learn.accept(proposal_id, user.user_id, target, body.name)
    if res.get("error"):
        raise HTTPException(status_code=400, detail=res["error"])
    return res


@app.post("/api/skills/proposals/{proposal_id}/dismiss")
def skills_proposal_dismiss(proposal_id: int, user: auth.User = Depends(current_user)):
    from .skills import store
    return {"ok": store.set_proposal(proposal_id, user.user_id, "dismissed")}


@app.post("/api/skills/stack/wire")
def skills_stack_wire(body: StackRequest, user: auth.User = Depends(current_user)):
    from .skills import model, stacks
    try:
        return {"items": stacks.wire(body.items, user.user_id)}
    except model.SkillError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/skills/stack")
def skills_stack_create(body: StackRequest, user: auth.User = Depends(current_user)):
    from .skills import model, stacks, store
    target = _target_of(body.env, body.db, user)
    if len(body.name.strip()) < 2:
        raise HTTPException(status_code=400, detail="give the stack a name")
    d = model.new_definition(body.name, body.description or "", kind="stack")
    d["items"] = body.items
    d["params"] = body.params
    try:
        d = stacks.validate_stack(d, user.user_id)
        sk = store.create(user.user_id, target, d, note="stack created")
    except model.SkillError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True, "skill": sk}


@app.get("/api/skills/{skill_id}")
def skills_get(skill_id: int, user: auth.User = Depends(current_user)):
    from .skills import model, params as _p, stacks, store
    sk = _skill_or_404(skill_id, user)
    out = {**sk, "versions": store.versions(skill_id, user.user_id), "run_history": store.runs_of(skill_id, user.user_id, 20), "estimate": store.estimate(skill_id),
           "form": _p.form_spec(sk["definition"].get("params") or []), "warnings": model.lint(sk["definition"]) if sk.get("mine") else []}
    if sk["definition"].get("kind") == "stack":
        try:
            out["wiring"] = stacks.wire(sk["definition"].get("items") or [], user.user_id)
        except Exception as exc:  # noqa: BLE001
            out["wiring_error"] = str(exc)[:200]
    return out


@app.put("/api/skills/{skill_id}")
def skills_update(skill_id: int, body: SkillUpdateRequest, user: auth.User = Depends(current_user)):
    from .skills import model, stacks, store
    sk = _skill_or_404(skill_id, user)
    if not sk.get("mine"):
        raise HTTPException(status_code=403, detail="Not your skill: fork it to make your own copy")
    try:
        d = body.definition
        if d.get("kind") == "stack":
            d = stacks.validate_stack(d, user.user_id)
        else:
            d = model.validate(d)
            _guard_recipes_or_400(d, get_config().target(sk["env_code"], sk["db_code"]))
        new = store.update_definition(skill_id, user.user_id, d, "edited", body.note or "")
    except model.SkillError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True, "skill": new, "warnings": model.lint(new["definition"]) if new else []}


@app.post("/api/skills/{skill_id}/edit")
def skills_edit(skill_id: int, body: SkillEditRequest, user: auth.User = Depends(current_user)):
    """Plain-English edit: 'change step 2 to use LOAD_DT', 'add a step that exports to Excel', 'rename to ...'."""
    from .skills import author, model, store
    sk = _skill_or_404(skill_id, user)
    if not sk.get("mine"):
        raise HTTPException(status_code=403, detail="Not your skill: fork it to make your own copy")
    try:
        d, note = author.apply_edit(sk["definition"], body.instruction)
        new = store.update_definition(skill_id, user.user_id, d, "edited", note)
    except model.SkillError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True, "changed": note, "skill": new}


@app.get("/api/skills/{skill_id}/versions/{version}")
def skills_version(skill_id: int, version: int, user: auth.User = Depends(current_user)):
    """v7.6: one past version of a skill with the differences to the current one (what changed, in plain sentences)."""
    from .skills import model, store
    sk = _skill_or_404(skill_id, user)
    d = store.version_definition(skill_id, version)
    if not d:
        raise HTTPException(status_code=404, detail="No such version")
    if not sk.get("mine"):
        d = store.shared_view(d)
    return {"skill_id": skill_id, "version": version, "current": int(sk["version"]), "definition": d, "diff": model.diff_versions(d, sk["definition"]),
            "summary": model.summary(d)}


@app.get("/api/skills/{skill_id}/share-preview")
def skills_share_preview(skill_id: int, user: auth.User = Depends(current_user)):
    """v7.6: before sharing -- what others will see of this skill, what stays yours, and what is worth a look."""
    from .skills import store
    sk = _skill_or_404(skill_id, user)
    if not sk.get("mine"):
        raise HTTPException(status_code=403, detail="Not your skill")
    return store.share_preview(skill_id, user.user_id)


@app.post("/api/skills/{skill_id}/preview")
def skills_preview(skill_id: int, body: SkillPreviewRequest, user: auth.User = Depends(current_user)):
    """v7.6: the compiled plan for a run with these inputs -- the steps as the agent will read them, each recipe with the
    values filled in, what is missing, stale tables, the budget and the estimate. Nothing runs; nothing is stored."""
    from .skills import invoke, model, store
    sk = _skill_or_404(skill_id, user)
    target = _target_of(body.env or sk["env_code"], body.db or sk["db_code"], user)
    if sk.get("scope") == "private" and (sk["env_code"], sk["db_code"]) != (target.env, target.db):
        raise HTTPException(status_code=400, detail=f"This skill is private to {sk['env_code']}/{sk['db_code']}; fork it to run it here")
    if sk.get("status") == "archived":
        raise HTTPException(status_code=400, detail="This skill is archived; restore it first")
    try:
        c = invoke.compile(sk, dict(body.params or {}), user.user_id, target)
    except model.SkillError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    steps = [{"n": s["n"], "title": s.get("title"), "kind": s.get("kind"), "text": s.get("text"), "condition": s.get("condition"),
              "recipes": [{"sql": r["sql"], "stale": r.get("stale"), "has_placeholders": r.get("has_placeholders"), "tables": r.get("tables") or []} for r in s.get("recipes") or []]} for s in c["steps"]]
    return {"skill_id": skill_id, "name": c["name"], "kind": c["kind"], "version": c["version"], "values": c["values"], "missing": c["missing"], "errors": c["errors"], "stale": c["stale"],
            "steps": steps, "decisions": c["decisions"], "budget": c["budget"], "estimate": c.get("estimate") or store.estimate(skill_id), "quality": c.get("quality") or {},
            "prompt": invoke.render(c)}


@app.post("/api/skills/{skill_id}/restore/{version}")
def skills_restore(skill_id: int, version: int, user: auth.User = Depends(current_user)):
    from .skills import store
    sk = _skill_or_404(skill_id, user)
    if not sk.get("mine"):
        raise HTTPException(status_code=403, detail="Not your skill")
    new = store.restore(skill_id, user.user_id, version)
    if not new:
        raise HTTPException(status_code=404, detail="No such version")
    return {"ok": True, "skill": new}


@app.post("/api/skills/{skill_id}/fork")
def skills_fork(skill_id: int, body: ForkRequest, user: auth.User = Depends(current_user)):
    from .skills import store
    sk = _skill_or_404(skill_id, user)
    target = _target_of(body.env or sk["env_code"], body.db or sk["db_code"], user)
    new = store.fork(skill_id, user.user_id, target, body.name)
    return {"ok": True, "skill": new}


@app.post("/api/skills/{skill_id}/scope")
def skills_scope(skill_id: int, body: ScopeRequest, user: auth.User = Depends(current_user)):
    from .skills import store
    _skill_or_404(skill_id, user)
    if not store.set_scope(skill_id, user.user_id, body.scope, user.is_admin):
        raise HTTPException(status_code=403, detail="Only the owner can share it; only an admin can make it standard")
    return {"ok": True}


@app.post("/api/skills/{skill_id}/archive")
def skills_archive(skill_id: int, user: auth.User = Depends(current_user), restore: bool = False):
    from .skills import store
    _skill_or_404(skill_id, user)
    if not store.archive(skill_id, user.user_id, not restore, user.is_admin):
        raise HTTPException(status_code=403, detail="Not your skill")
    return {"ok": True}


def cfg_keepalive() -> float:
    return float(get_config().settings.keepalive_sec or 15)


@app.get("/api/runs")
def my_runs(user: auth.User = Depends(current_user)):
    return {"running": runs.manager.running_for_user(user.user_id)}


@app.post("/api/conversations/{conversation_id}/cancel")
def cancel_question(conversation_id: int, user: auth.User = Depends(current_user)):
    """Stop the question currently running in this conversation; what was produced so far is kept."""
    with db.app_conn() as conn:
        _owned_conversation(conn, conversation_id, user.user_id)
    claude_runner.request_cancel(user.user_id, conversation_id)
    return {"ok": True}


@app.post("/api/feedback")
def feedback(body: FeedbackRequest, user: auth.User = Depends(current_user)):
    with db.app_conn() as conn:
        owner = db.fetch_one(conn, "SELECT m.user_id, m.env_code, m.db_code FROM daa_messages m WHERE m.message_id = :m",
                             {"m": body.message_id})
        if not owner or int(owner["user_id"]) != user.user_id:
            raise HTTPException(status_code=404, detail="Message not found")
        db.execute(conn, "INSERT INTO daa_feedback (message_id, user_id, env_code, db_code, rating, comment_text) "
                         "VALUES (:m, :u, :e, :d, :r, :c)",
                   {"m": body.message_id, "u": user.user_id, "e": owner["env_code"], "d": owner["db_code"],
                    "r": body.rating, "c": body.comment})
    grade = None
    promoted = None
    skill_proposal = None
    if int(body.rating) > 0 and get_config().settings.skills_enabled:
        try:
            from .skills import learn as _learn
            skill_proposal = _learn.maybe_propose_on_feedback(user.user_id, body.message_id)
        except Exception as exc:  # noqa: BLE001
            log.info("skill proposal skipped: %s", exc)
    try:                                                          # v7.2 evaluation: the thumbs land on the eval row; a clean grade-A thumbs-up becomes a golden case
        from . import evaluation, knowledge
        grade = evaluation.set_feedback(body.message_id, int(body.rating))
        if int(body.rating) > 0:
            promoted = evaluation.maybe_promote(body.message_id, user.user_id)
        try:
            target = get_config().target(owner["env_code"], owner["db_code"])
            tables = [l["to_id"] for l in evaluation.links_of("message", body.message_id) if l["to_kind"] == "query"]
            if tables:
                from . import sqlintel
                with db.app_conn() as conn:
                    rows = db.fetch_all(conn, "SELECT DBMS_LOB.SUBSTR(sql_text, 2000, 1) AS s FROM daa_query_log WHERE status = 'OK' AND query_id IN (" + ", ".join(f":q{i}" for i in range(len(tables))) + ")",
                                        {f"q{i}": v for i, v in enumerate(tables)})
                used = [x for r in rows for x in sqlintel.lineage(str(r["s"] or "")).get("sources") or []]
                if used:
                    knowledge.outcome(target, used, int(body.rating) > 0)
        except Exception as exc:  # noqa: BLE001
            log.info("trust not updated: %s", exc)
    except Exception as exc:  # noqa: BLE001
        log.info("feedback not applied to the evaluation: %s", exc)
    return {"ok": True, "grade": grade, "promoted_case": promoted, "skill_proposal": skill_proposal}


# --------------------------------------------------------------------------- #
# Critique / evaluation (v7.2): what the critics found, the trace, the scorecard, golden cases, manual regression
# --------------------------------------------------------------------------- #

def _owned_message(conn, message_id: int, user_id: int) -> Dict[str, Any]:
    row = db.fetch_one(conn, "SELECT message_id, user_id, conversation_id, env_code, db_code, role FROM daa_messages WHERE message_id = :m", {"m": message_id})
    if not row or int(row["user_id"]) != user_id:
        raise HTTPException(status_code=404, detail="Message not found")
    return row


@app.get("/api/messages/{message_id}/eval")
def message_eval(message_id: int, user: auth.User = Depends(current_user)):
    from . import evaluation
    with db.app_conn() as conn:
        _owned_message(conn, message_id, user.user_id)
    ev = evaluation.get(message_id)
    if not ev:
        return {"message_id": message_id, "eval": None}
    return {"message_id": message_id, "eval": ev, "blame": evaluation.blame(ev.get("findings") or []), "explain": evaluation.explain(ev)}


@app.post("/api/messages/{message_id}/findings/dispute")
def message_dispute_finding(message_id: int, body: DisputeRequest, user: auth.User = Depends(current_user)):
    """v7.5: "this finding is wrong" -- the finding stops counting for this answer's grade (marked on the eval row, no
    new table), and the admin scorecard counts disputes per code so a noisy critic shows up."""
    from . import evaluation
    with db.app_conn() as conn:
        _owned_message(conn, message_id, user.user_id)
    out = evaluation.dispute_finding(message_id, body.code, body.text)
    if out is None:
        raise HTTPException(status_code=404, detail="No evaluation for this answer")
    return {"ok": True, **out}


@app.get("/api/messages/{message_id}/trace")
def message_trace(message_id: int, user: auth.User = Depends(current_user)):
    from . import harness
    with db.app_conn() as conn:
        _owned_message(conn, message_id, user.user_id)
    return {"message_id": message_id, "trace": harness.load_trace(message_id)}


@app.get("/api/admin/scorecard")
def admin_scorecard(days: int = 30, env: Optional[str] = None, db_: Optional[str] = Query(None, alias="db"), admin: auth.User = Depends(admin_user)):
    from . import evaluation
    return evaluation.scorecard(days, env, db_)


@app.get("/api/admin/disk")
def admin_disk(admin: auth.User = Depends(admin_user)):
    """v7.5: what the product keeps on the server, by kind, and the retention that applies."""
    from . import housekeeping
    s = get_config().settings
    return {"usage": housekeeping.usage(), "retention": {"query_result_keep_days": int(getattr(s, "query_result_keep_days", 14)), "dataset_ttl_hours": int(s.dataset_ttl_hours),
                                                         "pin_days": int(getattr(s, "pin_days", 7)), "transcripts": "deleted when no conversation references them (after a day)"},
            "runs_when": "housekeeping runs when a person asks a question, at most once an hour per person"}


@app.post("/api/admin/disk/purge")
def admin_disk_purge(admin: auth.User = Depends(admin_user)):
    """v7.5: run the housekeeping now for every person with files on the server."""
    from . import housekeeping
    cfg = get_config()
    total: Dict[str, int] = {"query_results": 0, "transcripts": 0, "datasets": 0}
    users = set()
    for d in list(cfg.uploads_dir.glob("u*")) + list(cfg.users_dir.glob("u*")):
        try:
            users.add(int(d.name[1:]))
        except ValueError:
            pass
    for uid in sorted(users):
        out = housekeeping.on_run_start(uid, force=True)
        for k, v in out.items():
            total[k] = total.get(k, 0) + int(v or 0)
    return {"ok": True, "removed": total, "users": len(users), "usage": housekeeping.usage()}


@app.get("/api/admin/eval/cases")
def admin_eval_cases(env: Optional[str] = None, db_: Optional[str] = Query(None, alias="db"), admin: auth.User = Depends(admin_user)):
    from . import evaluation
    return {"cases": evaluation.list_cases(env, db_), "run": evaluation.run_status()}


@app.post("/api/admin/eval/cases/{case_id}/retire")
def admin_retire_case(case_id: int, admin: auth.User = Depends(admin_user)):
    from . import evaluation
    return {"ok": bool(evaluation.retire(case_id, f"retired by {admin.email}"))}


@app.post("/api/admin/eval/promote")
def admin_promote(body: PromoteRequest, admin: auth.User = Depends(admin_user)):
    """One click: make an answer (any user's) a golden case."""
    from . import evaluation
    with db.app_conn() as conn:
        row = db.fetch_one(conn, "SELECT user_id FROM daa_messages WHERE message_id = :m AND role = 'assistant'", {"m": body.message_id})
    if not row:
        raise HTTPException(status_code=404, detail="Message not found")
    cid = evaluation.promote(body.message_id, int(row["user_id"]), "promoted")
    if not cid:
        raise HTTPException(status_code=400, detail="This answer cannot be a case (no question, or too short to fingerprint)")
    return {"ok": True, "case_id": cid}


@app.post("/api/admin/eval/run")
def admin_eval_run(body: EvalRunRequest, admin: auth.User = Depends(admin_user)):
    """Start a regression run on the admin's own seat (never on a schedule)."""
    from . import evaluation
    if not vault.load_token(admin.user_id):
        raise HTTPException(status_code=400, detail="Connect your Claude account first: the regression runs on your seat")
    res = evaluation.start_run(admin.user_id, body.env, body.db, body.case_ids or None, body.max_cost_usd, body.max_cases)
    if res.get("error"):
        raise HTTPException(status_code=409, detail=res["error"])
    return res


@app.get("/api/admin/eval/run/status")
def admin_eval_run_status(admin: auth.User = Depends(admin_user)):
    from . import evaluation
    return evaluation.run_status()


@app.post("/api/admin/eval/run/stop")
def admin_eval_run_stop(admin: auth.User = Depends(admin_user)):
    from . import evaluation
    return {"stopping": evaluation.stop_run()}


@app.get("/api/admin/eval/runs/{run_id}")
def admin_eval_run_detail(run_id: int, admin: auth.User = Depends(admin_user)):
    with db.app_conn() as conn:
        row = db.fetch_one(conn, "SELECT * FROM daa_eval_runs WHERE run_id = :r", {"r": run_id})
    if not row:
        raise HTTPException(status_code=404, detail="Run not found")
    raw = row.get("summary")
    try:
        row["summary"] = json.loads(raw.read() if hasattr(raw, "read") else str(raw or "{}"))
    except ValueError:
        row["summary"] = {}
    for k in ("started_at", "finished_at"):
        if row.get(k) is not None:
            row[k] = str(row[k])[:19]
    return row


@app.post("/api/admin/replay")
def admin_replay(body: ReplayRequest, admin: auth.User = Depends(admin_user)):
    """Deterministic engines re-run over stored questions (no model, no Oracle target access)."""
    from . import evaluation, harness
    rep = harness.replay(body.env, body.db, tuple(body.engines or ("discovery", "intent", "critics")), body.days, min(int(body.limit or 200), 500))
    rep["run_id"] = evaluation.record_replay(admin.user_id, body.env, body.db, rep)
    return rep


# --------------------------------------------------------------------------- #
# Admin console
# --------------------------------------------------------------------------- #

@app.get("/api/admin/users")
def admin_users(admin: auth.User = Depends(admin_user)):
    return {"users": auth.list_users()}


@app.post("/api/admin/users/{user_id}/status")
def admin_set_status(user_id: int, body: AdminStatusRequest, admin: auth.User = Depends(admin_user)):
    auth.set_status(admin.user_id, user_id, body.status)
    return {"ok": True}


@app.post("/api/admin/users/{user_id}/role")
def admin_set_role(user_id: int, body: AdminRoleRequest, admin: auth.User = Depends(admin_user)):
    auth.set_role(admin.user_id, user_id, body.role)
    return {"ok": True}


@app.get("/api/admin/activity")
def admin_activity(admin: auth.User = Depends(admin_user)):
    with db.app_conn() as conn:
        by_env = db.fetch_all(conn, "SELECT env_code, db_code, COUNT(*) AS questions, ROUND(NVL(SUM(cost_usd), 0), 2) AS est_cost_usd, "
                                    "SUM(queries_run) AS queries, SUM(queries_blocked) AS blocked "
                                    "FROM daa_v_activity WHERE asked_at > SYSDATE - 30 GROUP BY env_code, db_code "
                                    "ORDER BY env_code, db_code")
        recent = db.fetch_all(conn, "SELECT asked_at, email, env_code, db_code, question, queries_run, queries_blocked "
                                    "FROM daa_v_activity ORDER BY asked_at DESC FETCH FIRST 50 ROWS ONLY")
    return {"by_target_30d": by_env, "recent": [{**r, "asked_at": str(r["asked_at"])} for r in recent]}


# --------------------------------------------------------------------------- #
# Static UI
# --------------------------------------------------------------------------- #

if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_DIR / "index.html")
