"""Resiliency Copilot API: conversations (owner-isolated), streamed runs with replay, cancel, feedback, skills."""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, Iterator, List, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from starlette.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from ..platform import secrets, store
from ..platform.http_names import safe_filename
from ..resiliency import guarded_sql, warehouse as wh
from ..resiliency.router import require_cap
from . import agent_space, budget, claude_direct, kiro_cli, kiro_models, modes, providers, runs, tools

from ..platform import retention as _retention  # noqa: E402
router = APIRouter(prefix="/copilot", tags=["copilot"])

SKILLS = [   # approved, reusable analysis workflows (saved-skill store of DAA is used in LIVE via the claude_cli provider)
    {"slug": "health-brief", "name": "Daily health brief", "prompt": "Give me today's health summary", "description": "Every product judged against its SLO, grouped by severity."},
    {"slug": "zero-volume", "name": "Zero-volume triage", "prompt": "Why did {product} load zero rows?", "description": "Audit, upstream file, target rows, impact, safe actions."},
    {"slug": "late-load", "name": "Late / missing load triage", "prompt": "Why is {product} late?", "description": "Runs, upstream dependencies, error classification."},
    {"slug": "dq-spike", "name": "DQ spike triage", "prompt": "Explain the DQ rejection spike on {product}", "description": "Error codes vs median, source system split, sample rows."},
    {"slug": "export-recon", "name": "Export reconciliation", "prompt": "Why is {product} delivery incomplete?", "description": "Parts, done file, header-excluded counts vs source."},
    {"slug": "anomalies", "name": "Volume anomaly scan", "prompt": "Explain anomalies in {product} over the last 60 days", "description": "DAA anomaly engine (robust stats, change points)."},
    {"slug": "exec-report", "name": "Executive report", "prompt": "Create an executive report", "description": "PDF of health, SLO, incidents and recovery."},
]


class RewindBody(BaseModel):
    message_id: int


class AskBody(BaseModel):
    question: str = Field(min_length=1, max_length=claude_direct.MAX_QUESTION)     # a detailed brief fits; the 422 for more is worded in unified._validation
    conversation_id: Optional[int] = None
    context: Dict[str, Any] = Field(default_factory=dict)


class FeedbackBody(BaseModel):
    message_id: int
    rating: int = Field(ge=-1, le=1)
    comment: str = ""


def _own(cid: int, user) -> Dict[str, Any]:
    c = store.one("SELECT * FROM so_conversations WHERE conversation_id = ? AND deleted = 0", (cid,))
    if not c or c["owner"] != user["email"]:      # another user's conversation looks exactly like a missing one
        raise HTTPException(404, detail="Conversation not found")
    return c


@router.get("/providers")
def provider_status(user=Depends(require_cap("analysis.run"))):
    return {**providers.status_for(user["email"]), "tools": tools.catalog()}


# ---------------------------------------------------------------- attachments (documents of any kind, pasted screenshots, zips)

def _daa_for(user, so_cid: int):
    """(DAA user id, DAA conversation id) for a Spectrum chat; created on first use."""
    from ..daa_bridge import runtime, uploads
    runtime.install()
    uid = runtime.provision_user(user["email"], user.get("display_name") or user.get("name") or "", user.get("role") or "")
    try:
        target = runtime.target_for(user["env"], None)
    except Exception:  # noqa: BLE001 - demo has no analysis connection: the document store only needs the codes
        target = uploads.target_codes(user["env"])
    conv = runtime.conversation_for(uid, so_cid, target, "")
    return uid, int(conv["conversation_id"])


def _attachment_text(user, atts: List[Dict[str, Any]], per_file: int = 6000, total: int = 24000) -> str:
    """A bounded excerpt of each readable attachment, for the engines that have no document tools (the DAA engine reads files with its own)."""
    import os
    from daa import documents
    from ..daa_bridge import runtime
    runtime.install()
    uid = runtime.provision_user(user["email"], "", "")
    out, used = [], 0
    for a in atts:
        row = documents.get_doc(int(a["doc_id"]), uid)
        side = str(row["storage_path"]) + ".txt" if row else ""
        if not a.get("readable") or a.get("image") or not side or not os.path.exists(side):
            out.append(f"## {a['name']} ({a['kind']}): {a['status_text']}")
            continue
        t = open(side, encoding="utf-8", errors="replace").read()[: min(per_file, max(0, total - used))]
        used += len(t)
        out.append(f"## {a['name']} ({a['kind']}, {a['chars']:,} characters; the first {len(t):,} shown)\n{t}")
    return "\n\n".join(out)


def _attachments_for(user, so_cid: int, ids) -> List[Dict[str, Any]]:
    """The cards of the documents a person attached to this question (only their own, only in this chat)."""
    if not ids:
        return []
    try:
        want = [int(i) for i in ids][:100]
    except (TypeError, ValueError):
        raise HTTPException(400, detail="Bad attachment list")
    from daa import documents
    from ..daa_bridge import uploads
    uid, dcid = _daa_for(user, so_cid)
    have = {int(d["doc_id"]): d for d in documents.list_for_conversation(dcid, uid)}
    if not set(want) <= set(have):
        raise HTTPException(400, detail="One of the attachments is not in this conversation")
    return [uploads.card(have[i]) for i in want]


@router.post("/attachments")
async def upload_attachments(files: List[UploadFile] = File(...), conversation_id: Optional[int] = Form(None), user=Depends(require_cap("analysis.run"))):
    """Attach files to a chat (a new draft chat when conversation_id is empty). Reads the file the way the Data Analysis Agent does."""
    from daa import documents
    from daa.config import get_config
    from ..daa_bridge import runtime, uploads
    runtime.install()
    s = get_config().settings
    if conversation_id:
        _own(conversation_id, user)
        cid = int(conversation_id)
    else:
        now = time.time()
        cid = int(store.exec_("INSERT INTO so_conversations (owner, title, env, context, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                              (user["email"], "New chat", user["env"], "{}", now, now)))
    blobs, total = [], 0
    cap_total = int(os.environ.get("SO_UPLOAD_MAX_TOTAL_MB") or 60) * 1024 * 1024
    for f in files:
        data = await f.read(s.upload_max_mb * 1024 * 1024 + 1)
        total += len(data)
        if total > cap_total:
            raise HTTPException(400, detail=f"Those files add up to more than {cap_total // 1048576} MB; attach them in smaller groups")
        blobs.append((f.filename or "file", f.content_type or "", data))
    uid, dcid = _daa_for(user, cid)
    try:
        cards, warns = await run_in_threadpool(uploads.store_files, uid, dcid, blobs, int(s.max_docs_per_message))
    except documents.DocumentError as exc:
        raise HTTPException(400, detail=str(exc))
    store.audit("copilot", "ATTACH", actor=user["email"], env=user["env"], object_type="conversation", object_id=str(cid), detail={"files": [c["name"] for c in cards][:20], "bytes": sum(c["size"] for c in cards)})
    return {"conversation_id": cid, "documents": cards, "warnings": warns, "demo": wh.is_demo()}


@router.get("/attachments/{doc_id}")
def download_attachment(doc_id: int, user=Depends(require_cap("analysis.run"))):
    import os
    from daa import documents
    from ..daa_bridge import runtime
    runtime.install()
    uid = runtime.provision_user(user["email"], "", "")
    row = documents.get_doc(doc_id, uid)
    if not row:
        raise HTTPException(404, detail="Attachment not found")
    from ..platform import retention
    if not retention.available(row["storage_path"]):
        raise HTTPException(410, detail=retention.EXPIRED_TEXT)
    return FileResponse(str(row["storage_path"]), filename=safe_filename(row["file_name"]), media_type=row.get("mime_type") if str(row.get("mime_type") or "").startswith(("image/", "application/pdf")) else "application/octet-stream",
                        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox; default-src 'none'; img-src 'self'"})


@router.delete("/attachments/{doc_id}")
def delete_attachment(doc_id: int, user=Depends(require_cap("analysis.run"))):
    from daa import documents
    from ..daa_bridge import runtime
    runtime.install()
    uid = runtime.provision_user(user["email"], "", "")
    if not documents.get_doc(doc_id, uid):
        raise HTTPException(404, detail="Attachment not found")
    documents.delete(doc_id, uid)
    store.audit("copilot", "ATTACH_REMOVED", actor=user["email"], env=user["env"], object_type="document", object_id=str(doc_id))
    return {"ok": True}


@router.post("/conversations/{cid}/rewind")
def rewind(cid: int, body: RewindBody, user=Depends(require_cap("analysis.run"))):
    """Edit and resend: drop the chosen question of yours and everything after it, so the edited question starts from that point.
    The Claude session behind the chat is reset (it still remembers the dropped turns), and a run in progress must be stopped first."""
    _own(cid, user)
    cur = runs.manager.current(cid)
    if cur and cur.user_id == store.user_no(user["email"]) and cur.status().get("running"):
        raise HTTPException(409, detail="Stop the running answer first")
    m = store.one("SELECT message_id, role FROM so_messages WHERE message_id = ? AND conversation_id = ?", (body.message_id, cid))
    if not m or m["role"] != "user":
        raise HTTPException(404, detail="That message is not one of your questions in this chat")
    n = store.exec_("DELETE FROM so_messages WHERE conversation_id = ? AND message_id >= ?", (cid, body.message_id))
    try:
        from ..daa_bridge import store as dstore
        with dstore.app_conn() as c:
            dstore.execute(c, "UPDATE daa_conversations SET claude_session_id = NULL WHERE conversation_id IN (SELECT daa_conversation_id FROM so_daa_map WHERE so_conversation_id = :s)", {"s": cid})
    except Exception:  # noqa: BLE001 - no DAA conversation yet (nothing to reset)
        pass
    store.audit("copilot", "REWIND", actor=user["email"], env=user["env"], object_type="conversation", object_id=str(cid), detail={"from_message": body.message_id})
    return {"ok": True, "removed_from": body.message_id}


@router.get("/models")
def models_for_env(user=Depends(require_cap("analysis.run"))):
    """The models this environment allows (configuration, not hard-coded), the defaults for Fast and Deep, and what each mode means."""
    return modes.catalog(user["env"])


@router.get("/context")
def context_meter(conversation_id: Optional[int] = None, model: Optional[str] = None, user=Depends(require_cap("analysis.run"))):
    """How full the conversation's context window is (an estimate, labelled as one) with a breakdown."""
    msgs: List[Dict[str, Any]] = []
    if conversation_id:
        _own(conversation_id, user)
        msgs = store.rows("SELECT role, content, payload FROM so_messages WHERE conversation_id = ? ORDER BY message_id", (conversation_id,))
    return modes.context_usage(msgs, model or modes.default_for("fast", user["env"]), user["env"])


@router.get("/budget")
def budget_status(view: str = "agent", user=Depends(require_cap("analysis.run"))):
    """This month's usage for the signed-in person, in TOKENS: the Insight Agent page shows no dollar amount to anyone, administrators included.
    `view=admin` (administrators only, used by the Claude allowance card in Control Room) adds the dollars and every user's limit."""
    hy = providers._PROVIDERS["hybrid"]
    is_admin = budget.is_admin(user)
    summary = budget.summary(user["email"], admin=is_admin)
    if not (is_admin and view == "admin"):
        summary = {k: v for k, v in budget.scrub(summary).items() if k != "by_user"}
    if kiro_cli.engine_for(user["email"]) == "kiro":      # this person's Insight Agent runs on their own Kiro account: no Claude seat, no Claude budget
        why = kiro_cli.available(user["email"])
        return {**summary, "provider": providers.active(user["email"]).name, "claude_available": False, "claude_reason": why, "claude_engine": "kiro",
                "insight_engine": "kiro", "kiro_available": why is None, "capabilities": _capabilities(user["email"], "kiro", why is None)}
    ok = hy.claude_reason(user["email"]) is None
    return {**summary, "provider": providers.active(user["email"]).name,
            "claude_available": ok, "claude_reason": hy.claude_reason(user["email"]), "claude_engine": hy.claude_engine(user["email"]),
            # connected = the person's Claude token is there and usable; available also needs allowance left. The page must not say "Not connected" for a paused allowance
            "claude_connected": providers._PROVIDERS[hy.claude_engine(user["email"])].available(user["email"]) is None,
            "insight_engine": "claude", "capabilities": _capabilities(user["email"], "claude", ok)}


def _capabilities(email: str, engine: str, available: bool) -> Dict[str, Any]:
    """What the answer settings can really do for this person now (Learn, documents, datasets, graded checks). The page reads these flags instead of
    guessing from the engine's name: Kiro on the full engine shows what Claude shows, the lighter Kiro path keeps showing Learn as unavailable."""
    try:
        from ..daa_bridge import kiro_driver
        caps = kiro_driver.capabilities(email, engine, claude_available=available)
    except Exception:  # noqa: BLE001 - the flags are a convenience: without them the page falls back to what it did before
        return {"engine_path": engine, "memory_learn": bool(available) and engine == "claude", "reason": None}
    if engine == "kiro" and not available:                      # Kiro is not connected: nothing runs, so nothing can learn
        caps = {**caps, **{k: False for k in ("memory_learn", "documents", "datasets", "dashboards", "critique", "skills_learn")}}
    return caps


class ClaudeTokenBody(BaseModel):
    token: str = Field(min_length=20, max_length=600)


@router.get("/claude/status")
def claude_status(user=Depends(require_cap("analysis.run"))):
    """Whether the person has connected their own Claude token (never the token itself)."""
    return {**claude_direct.status(user["email"]), "reason": providers._PROVIDERS["hybrid"].claude_reason(user["email"]),
            "engine": "daa" if providers._PROVIDERS["hybrid"].claude_engine(user["email"]) == "claude_cli" else "spectrum"}


@router.put("/claude/token")
def claude_set_token(body: ClaudeTokenBody, user=Depends(require_cap("analysis.run"))):
    """Verify the token by running one tiny prompt as the person, then store it encrypted. Write-only."""
    try:
        tok = claude_direct.validate_shape(body.token)
        res = {"ok": True, "cost_usd": 0.0} if wh.is_demo() else claude_direct.verify(tok)
    except claude_direct.ClaudeError as exc:
        store.audit("copilot", "CLAUDE_TOKEN_REJECTED", actor=user["email"], env=user["env"], outcome="DENIED", detail={"reason": str(exc)[:200]})
        raise HTTPException(400, detail=str(exc))
    secrets.put(user["email"], claude_direct.KIND, tok, account="Claude Code seat", meta={"model": res.get("model", "")})
    if res.get("cost_usd"):
        budget.record(user["email"], user["env"], None, "claude", float(res["cost_usd"]), {}, "haiku", "Token check")
    store.audit("copilot", "CLAUDE_TOKEN_SET", actor=user["email"], env=user["env"])
    return claude_status(user)


@router.post("/claude/test")
def claude_test(user=Depends(require_cap("analysis.run"))):
    tok = secrets.get(user["email"], claude_direct.KIND)
    if not tok:
        raise HTTPException(400, detail="No Claude token connected")
    try:
        res = {"ok": True, "cost_usd": 0.0} if wh.is_demo() else claude_direct.verify(tok)
    except claude_direct.ClaudeError as exc:
        raise HTTPException(400, detail=str(exc))
    if res.get("cost_usd"):
        budget.record(user["email"], user["env"], None, "claude", float(res["cost_usd"]), {}, "haiku", "Token check")
    return {"ok": True, **({"cost_usd": res.get("cost_usd", 0)} if budget.is_admin(user) else {})}


@router.delete("/claude/token")
def claude_remove_token(user=Depends(require_cap("analysis.run"))):
    gone = secrets.delete(user["email"], claude_direct.KIND)
    store.audit("copilot", "CLAUDE_TOKEN_REMOVED", actor=user["email"], env=user["env"], detail={"existed": gone})
    return claude_status(user)


# ---------------------------------------------------------------- AI engine: each person chooses Claude or Kiro (SO_INSIGHT_ENGINE is the default; SO_INSIGHT_ENGINE_LOCK=1 pins it)

class EngineBody(BaseModel):
    engine: str = Field(min_length=1, max_length=20)


def _engine_view(email: str) -> Dict[str, Any]:
    cs = claude_direct.status(email)
    ks = secrets.status(email, kiro_cli.KIND)
    demo = wh.is_demo()
    return {"engine": kiro_cli.engine_for(email), "default": kiro_cli.insight_engine(), "locked": kiro_cli.engine_locked(), "choice": kiro_cli.engine_choice(email), "demo": demo,
            "claude": {"connected": bool(cs.get("connected")), "installed": bool(cs.get("installed")), "hint": cs.get("hint") or ""},
            "kiro": {"connected": bool(ks.get("connected")), "installed": bool(kiro_cli.binary()), "account": ks.get("account") or ""}}


@router.get("/engine")
def engine_view(user=Depends(require_cap("analysis.run"))):
    """Which AI engine answers for this person (their choice, else the server default), whether it is locked, and whether each engine is connected. Never a token."""
    return _engine_view(user["email"])


@router.put("/engine")
def engine_set(body: EngineBody, user=Depends(require_cap("analysis.run"))):
    """Choose Claude or Kiro for yourself. Neither engine's stored connection is changed: switching back needs no new sign-in."""
    try:
        e = kiro_cli.set_engine(user["email"], body.engine)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    store.audit("copilot", "ENGINE_CHOSEN", actor=user["email"], detail={"engine": e})
    return _engine_view(user["email"])


# ---------------------------------------------------------------- Kiro: each person signs in to their OWN Kiro account (device flow, private HOME)

@router.get("/kiro/status")
def kiro_status(user=Depends(require_cap("analysis.run"))):
    """Whether this person has connected Kiro, and the state of a sign-in in progress (never a token)."""
    return kiro_cli.status(user["email"])


@router.get("/usage/details")
def usage_details_view(refresh: bool = False, user=Depends(require_cap("analysis.run"))):
    """The Usage details view: credits (Kiro) or tokens and dollars (Claude), what Spectrum used, and the reason for every figure that is not available."""
    from . import usage_details
    admin = budget.is_admin(user)
    out = usage_details.build(user["email"], admin=admin, refresh=refresh)
    out["daily"] = budget.daily(user["email"])
    return budget.scrub(out)                                 # the Insight Agent page shows tokens and credits only: no dollar field reaches it, for anyone


@router.get("/kiro/usage")
def kiro_usage(refresh: bool = False, user=Depends(require_cap("analysis.run"))):
    """THIS person's Kiro credits right now (used, left, the 1000 maximum, reset date), read from their own Kiro. Cached about a minute; refresh=true re-reads."""
    if not kiro_cli.connected(user["email"]):
        return {"ok": False, "reason": "Connect your Kiro account first"}
    return {**kiro_cli.usage(user["email"], force=refresh), "spectrum": kiro_cli.activity(user["email"])}


@router.get("/kiro/usage/run")
def kiro_usage_run(since: float, user=Depends(require_cap("analysis.run"))):
    """Credits Kiro has charged this person since `since` (epoch seconds), read from their own session record: cheap, no Kiro process. The page polls it
    while a question runs so the meter moves as each step finishes."""
    r = kiro_cli.run_credits(user["email"], max(float(since), time.time() - 3600))
    return {"credits": (r or {}).get("credits", 0.0), "turns": (r or {}).get("turns", 0), "known": bool(r)}


@router.post("/kiro/login/start")
def kiro_login_start(user=Depends(require_cap("analysis.run"))):
    """Start the Kiro device sign-in for THIS person. Returns the link and code to open in their own browser."""
    if wh.is_demo():
        raise HTTPException(409, detail="DEMO mode uses the deterministic investigator")
    try:
        res = kiro_cli.start_login(user["email"])
    except kiro_cli.KiroError as exc:
        raise HTTPException(400, detail=str(exc))
    store.audit("copilot", "KIRO_LOGIN_START", actor=user["email"], env=user["env"])
    return res


@router.get("/kiro/login/status")
def kiro_login_status(user=Depends(require_cap("analysis.run"))):
    return {**kiro_cli.status(user["email"])}


@router.post("/kiro/login/cancel")
def kiro_login_cancel(user=Depends(require_cap("analysis.run"))):
    kiro_cli.cancel_login(user["email"])
    return kiro_cli.status(user["email"])


@router.post("/kiro/test")
def kiro_test(user=Depends(require_cap("analysis.run"))):
    ok, why = kiro_cli.check_session(user["email"])
    if not ok:
        raise HTTPException(400, detail=why)
    return {"ok": True}


class KiroModelBody(BaseModel):
    model: str = Field(min_length=1, max_length=100)


@router.get("/kiro/models")
def kiro_models_view(user=Depends(require_cap("analysis.run"))):
    """The optional model picker (SO_KIRO_MODEL_PICK=1): `enabled` false means the picker is off and Kiro's own default is used. The list is the configured one, not verified."""
    return kiro_models.view(user["email"])


@router.put("/kiro/model")
def kiro_model_set(body: KiroModelBody, user=Depends(require_cap("analysis.run"))):
    """'auto' (default: Spectrum picks the cheapest adequate model per question, by rule) or an id from the list. Stored for this person on the server."""
    if not kiro_models.pick_enabled():
        raise HTTPException(409, detail="The model picker is off on this server (SO_KIRO_MODEL_PICK).")
    try:
        kiro_models.set_selected(user["email"], body.model)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    return kiro_models.view(user["email"])


@router.delete("/kiro")
def kiro_disconnect(user=Depends(require_cap("analysis.run"))):
    kiro_cli.logout(user["email"])
    store.audit("copilot", "KIRO_DISCONNECTED", actor=user["email"], env=user["env"])
    return kiro_cli.status(user["email"])


class BudgetBody(BaseModel):
    budget_usd: float = Field(ge=0, le=100000)
    email: Optional[str] = None                      # whose limit (administrators only); "*default*" sets the default for everyone


class OverrideBody(BaseModel):
    email: Optional[str] = None
    hours: float = Field(24, ge=0.5, le=72)
    clear: bool = False


class DbLinksBody(BaseModel):
    connection: Optional[str] = None
    links: List[str] = []
    schema_default: Dict[str, str] = {}
    tables: Dict[str, str] = {}


@router.get("/db-links")
def get_db_links(connection: Optional[str] = None, user=Depends(require_cap("analysis.run"))):
    """My database links for this connection, and which of them ALL_DB_LINKS shows (only those are used)."""
    from ..services import agent_dblinks as dl
    vis = dl.visible(user["env"], connection)
    return {**dl.get(user["email"], user["env"], connection), "visible": vis, "usable": dl.approved(user["email"], user["env"], connection, vis),
            "etl_repo_link": dl.canonical(dl.etl_repo_link(user["email"], user["env"], connection), vis) or "",          # approved because it is chosen under "ETL repository"
            "not_shown": dl.rejected(user["email"], user["env"], connection, vis), "found_this_session": dl.session_found(user["email"], user["env"], connection)}


@router.put("/db-links")
def put_db_links(body: DbLinksBody, user=Depends(require_cap("analysis.run"))):
    from ..services import agent_dblinks as dl
    try:
        dl.put(user["email"], user["env"], body.connection, body.links, body.schema_default, body.tables)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    store.audit("copilot", "DBLINKS_SET", actor=user["email"], env=user["env"], detail={"connection": body.connection, "links": [x.upper() for x in body.links][:20]})
    return get_db_links(body.connection, user)


# ---------------------------------------------------------------- ETL repository (Informatica) and supplied lineage notes
class EtlRepoBody(BaseModel):
    connection: Optional[str] = None
    repo_schema: str = Field("INFAREP", alias="schema")
    link: str = ""
    enabled: bool = False

    model_config = {"populate_by_name": True}


def _demo_wh() -> bool:
    try:
        from ..resiliency import warehouse as _wh
        return bool(_wh.is_demo())
    except Exception:                                                  # noqa: BLE001
        return True


def _etl_repo_view(user, connection: Optional[str]) -> Dict[str, Any]:
    from ..services import agent_dblinks as dl, infa_lineage as il
    cfg = il.settings(user["email"], user["env"], connection)
    if cfg.get("auto") and not _demo_wh():
        try:
            cfg = il.detect({"actor": user["email"], "env": user["env"], "connection": connection})
        except Exception:                                              # noqa: BLE001 - the form still opens
            pass
    vis = dl.visible(user["env"], connection)
    link_ok = (not cfg["link"]) or bool(dl.canonical(cfg["link"], vis))
    return {**cfg, "visible_links": vis, "link_shown_by_database": link_ok, "defaults": il.defaults(user["env"]),
            "reads": "Workflows, sessions, mappings, their sources and targets, and SQL overrides. Never connection or user tables.", "docs": "docs/etl-repository-lineage.md"}


def _etl_link(user, connection: Optional[str], link: str) -> str:
    """The name ALL_DB_LINKS shows for the chosen link ('' = this connection directly). A link the database does not show is refused."""
    from ..services import agent_dblinks as dl
    link = (link or "").strip().upper()
    if not link:
        return ""
    if not dl.valid_name(link):
        raise HTTPException(400, detail="That is not a valid database link name")
    c = dl.canonical(link, dl.visible(user["env"], connection))
    if not c:
        raise HTTPException(400, detail=f"The database does not show a link called {link} for this connection (ALL_DB_LINKS). Pick one of the links listed.")
    return c


@router.get("/etl-repo")
def get_etl_repo(connection: Optional[str] = None, user=Depends(require_cap("analysis.run"))):
    """My ETL repository setting for this connection: schema, how it is reached (directly or through one database link), on or off."""
    return _etl_repo_view(user, connection)


@router.put("/etl-repo")
def put_etl_repo(body: EtlRepoBody, user=Depends(require_cap("analysis.run"))):
    from ..services import infa_lineage as il
    link = _etl_link(user, body.connection, body.link)
    try:
        il.save_settings(user["email"], user["env"], body.connection, body.repo_schema, link, body.enabled)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    store.audit("copilot", "ETL_REPO_SET", actor=user["email"], env=user["env"], detail={"connection": body.connection, "schema": body.repo_schema.upper()[:30], "link": link, "enabled": body.enabled})
    return _etl_repo_view(user, body.connection)


@router.post("/etl-repo/test")
def test_etl_repo(body: EtlRepoBody, user=Depends(require_cap("analysis.run"))):
    """A tiny count on OPB_SUBJECT through the SQL guard with the schema and link on the form (saved or not): success, or the database's error in plain words."""
    from ..services import infa_lineage as il
    link = _etl_link(user, body.connection, body.link)
    res = il.test({"actor": user["email"], "env": user["env"], "connection": body.connection}, body.repo_schema, link)
    store.audit("copilot", "ETL_REPO_TEST", actor=user["email"], env=user["env"], outcome="OK" if res.get("ok") else "FAILED", detail={"connection": body.connection, "repository": res.get("repository")})
    return res


def _snapshot_ctx(user, connection: Optional[str]):
    from ..services import infa_lineage as il
    ctx = {"actor": user["email"], "env": user["env"], "connection": connection}
    return ctx, il.settings(user["email"], user["env"], connection)


@router.get("/lineage-snapshot")
def lineage_snapshot_status(connection: Optional[str] = None, user=Depends(require_cap("analysis.run"))):
    """The stored lineage for this connection: when it was built, how big it is, whether a rebuild is running. Kept in the app's data folder, never in the database."""
    from ..services import lineage_snapshot as snap
    ctx, cfg = _snapshot_ctx(user, connection)
    st = snap.status(ctx, cfg)
    admin = budget.is_admin(user)
    if not admin:
        # everyone may know how old the lineage they are shown is; the rebuild itself (progress, who started it, errors, size, where it is kept) is for administrators
        st = {k: st.get(k) for k in ("enabled", "exists", "built_at", "age_hours", "refresh_hours")}
    else:
        try:
            from ..services import keyword_index as ki
            ks = ki.status(ctx)
            st["search_index"] = {k: ks.get(k) for k in ("enabled", "exists", "built_at", "tables", "columns", "method", "size_kb", "refresh_hours")}
        except Exception:                                              # noqa: BLE001
            st["search_index"] = None
    return {**st, "is_admin": admin, "etl_repository_on": bool(cfg.get("enabled")), "can_rebuild": admin and bool(cfg.get("enabled"))}


@router.post("/lineage-snapshot/rebuild")
def lineage_snapshot_rebuild(connection: Optional[str] = None, user=Depends(require_cap("analysis.run"))):
    """Administrators: read the whole repository again now, in the background. The current snapshot keeps answering until the new one is complete."""
    from ..services import lineage_snapshot as snap
    if not budget.is_admin(user):
        raise HTTPException(403, detail="Only an administrator can rebuild the lineage snapshot.")
    ctx, cfg = _snapshot_ctx(user, connection)
    if not cfg.get("enabled"):
        raise HTTPException(409, detail="ETL repository lineage is not on for this connection, so there is nothing to read.")
    if not snap.enabled():
        raise HTTPException(409, detail="The lineage snapshot is switched off on this server (SO_LINEAGE_SNAPSHOT=0).")
    if not snap.status(ctx, cfg)["building"]:
        snap.start(ctx, cfg)
        store.audit("copilot", "LINEAGE_SNAPSHOT_REBUILD", actor=user["email"], env=user["env"], detail={"connection": connection})
    return {**snap.status(ctx, cfg), "building": True, "can_rebuild": True, "etl_repository_on": True}


@router.get("/lineage-snapshot/changes")
def lineage_snapshot_changes(connection: Optional[str] = None, user=Depends(require_cap("analysis.run"))):
    from ..services import lineage_snapshot as snap
    ctx, cfg = _snapshot_ctx(user, connection)
    if not cfg.get("enabled"):
        raise HTTPException(409, detail="ETL repository lineage is not on for this connection.")
    return snap.changes(ctx, cfg)


class LineageViewBody(BaseModel):
    table: str = Field(min_length=1, max_length=128)
    direction: Literal["both", "upstream", "downstream"] = "both"
    depth: int = Field(default=0, ge=0, le=4)
    connection: Optional[str] = None
    live: bool = False


@router.post("/lineage-view")
def lineage_view_file(body: LineageViewBody, user=Depends(require_cap("analysis.run"))):
    """The interactive lineage page for one table, built by code (no model, no tokens) and saved as a file to download: /copilot/files/<report_id>."""
    from ..services import infa_lineage as il, lineage_view_data as lv
    ctx = {"actor": user["email"], "env": user["env"], "connection": body.connection}
    try:
        res = lv.make_view(ctx, body.table.strip(), body.direction, body.depth or None, live=body.live)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    except il.RepoError as exc:
        raise HTTPException(502, detail=il.plain_error(str(exc)))
    if not res.get("ok"):
        raise HTTPException(404, detail=res.get("error") or "No lineage was found for that table.")
    store.audit("copilot", "LINEAGE_VIEW", actor=user["email"], env=user["env"], object_type="report", object_id=res["report_id"], detail={"table": body.table[:128], "direction": body.direction, "objects": res["objects"], "links": res["links"], "source": res.get("source")})
    return {k: res.get(k) for k in ("report_id", "url", "title", "format", "bytes", "objects", "links", "described", "depth", "direction", "source", "extend", "truncated")}


class LineageNoteBody(BaseModel):
    connection: Optional[str] = None
    text: Optional[str] = None
    scope: Optional[str] = None


def _notes_view(user, connection: Optional[str]) -> Dict[str, Any]:
    from ..services import lineage_supplied as ls
    return {"items": ls.notes_list(user["email"], user["env"], connection), "is_admin": _is_admin(user)}


@router.get("/lineage-notes")
def list_lineage_notes(connection: Optional[str] = None, user=Depends(require_cap("analysis.run"))):
    """Saved lineage notes for this connection: mine, and the ones shared with the team. Kept in Spectrum's own store, never in Oracle."""
    return _notes_view(user, connection)


@router.post("/lineage-notes")
def add_lineage_note(body: LineageNoteBody, user=Depends(require_cap("analysis.run"))):
    from ..services import lineage_supplied as ls
    try:
        n = ls.notes_add(user["email"], user["env"], body.connection, body.text or "", body.scope or "me", source="typed in the ETL repository panel")
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    store.audit("copilot", "LINEAGE_NOTE_ADD", actor=user["email"], env=user["env"], object_type="lineage_note", object_id=n["id"], detail={"connection": body.connection, "scope": n["scope"], "edges": n["edges"]})
    return _notes_view(user, body.connection)


@router.put("/lineage-notes/{note_id}")
def update_lineage_note(note_id: str, body: LineageNoteBody, user=Depends(require_cap("analysis.run"))):
    from ..services import lineage_supplied as ls
    try:
        ls.notes_update(user["email"], user["env"], body.connection, note_id, body.text, body.scope, admin=_is_admin(user))
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(403, detail=str(exc))
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc))
    store.audit("copilot", "LINEAGE_NOTE_EDIT", actor=user["email"], env=user["env"], object_type="lineage_note", object_id=note_id, detail={"connection": body.connection})
    return _notes_view(user, body.connection)


@router.delete("/lineage-notes/{note_id}")
def delete_lineage_note(note_id: str, connection: Optional[str] = None, user=Depends(require_cap("analysis.run"))):
    from ..services import lineage_supplied as ls
    try:
        ls.notes_remove(user["email"], user["env"], connection, note_id, admin=_is_admin(user))
    except PermissionError as exc:
        raise HTTPException(403, detail=str(exc))
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc))
    store.audit("copilot", "LINEAGE_NOTE_REMOVE", actor=user["email"], env=user["env"], object_type="lineage_note", object_id=note_id, detail={"connection": connection})
    return _notes_view(user, connection)


# ---------------------------------------------------------------- the agent's own space
class SettingsBody(BaseModel):
    model_picker: Optional[bool] = None
    default_depth: Optional[str] = None


def _is_admin(user) -> bool:
    return (user.get("env_role") or "").upper() == "ADMIN" or (user.get("role") or "").upper() == "ADMIN"


@router.get("/settings")
def agent_settings(user=Depends(require_cap("analysis.run"))):
    return {**agent_space.settings(), "is_admin": _is_admin(user)}


@router.put("/settings")
def put_agent_settings(body: SettingsBody, user=Depends(require_cap("analysis.run"))):
    if not _is_admin(user):
        raise HTTPException(403, detail="Only an administrator can change these settings")
    try:
        out = agent_space.set_settings(body.model_picker, body.default_depth)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    store.audit("copilot", "AGENT_SETTINGS", actor=user["email"], env=user["env"], detail=out)
    return {**out, "is_admin": True}


class SavedQueryBody(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    sql: str = Field(min_length=1, max_length=20000)
    connection: Optional[str] = None


@router.get("/saved-queries")
def saved_queries(user=Depends(require_cap("analysis.run"))):
    return {"items": agent_space.list_queries(user["email"], user["env"])}


@router.post("/saved-queries")
def add_saved_query(body: SavedQueryBody, user=Depends(require_cap("analysis.run"))):
    try:
        qid = agent_space.save_query(user["email"], body.title, body.sql, user["env"], body.connection)
    except guarded_sql.QueryDenied as exc:
        raise HTTPException(400, detail=f"That SQL cannot be saved: {exc}")
    return {"query_id": qid, "items": agent_space.list_queries(user["email"], user["env"])}


class RenameQueryBody(BaseModel):
    title: str = Field(min_length=1, max_length=120)


@router.patch("/saved-queries/{qid}")
def rename_saved_query(qid: int, body: RenameQueryBody, user=Depends(require_cap("analysis.run"))):
    if not agent_space.rename_query(user["email"], qid, body.title):
        raise HTTPException(400, detail="Give the query a name.")
    return {"items": agent_space.list_queries(user["email"], user["env"])}


@router.delete("/saved-queries/{qid}")
def delete_saved_query(qid: int, user=Depends(require_cap("analysis.run"))):
    agent_space.delete_query(user["email"], qid)
    return {"items": agent_space.list_queries(user["email"], user["env"])}


@router.get("/library")
def reports_library(user=Depends(require_cap("analysis.run"))):
    """Every report the person's answers produced, with its chat and version number."""
    return {"items": agent_space.library(user["email"])}


@router.get("/skills")
def skills_registry(surface: Optional[str] = None, user=Depends(require_cap("analysis.run"))):
    """The in-house skills Claude can load: name, one-line description, surfaces, version and a content hash. Read-only; the text itself is
    served to the model through the load_skill tool, not here. `version` changes when any skill does (it is also written to every run's trace line)."""
    from . import skills
    return {"skills": skills.registry(surface if surface in ("agent", "s2tm", "standalone") else None), "version": skills.version(), "count": len(skills.registry())}


@router.post("/budget/override")
def budget_override(body: OverrideBody, user=Depends(require_cap("analysis.run"))):
    """Administrators only: allow a person (or the team pool) to start new runs past the monthly cap for a while, or take that back.
    A run already in flight is never interrupted by the cap."""
    admin = (user.get("env_role") or "").upper() == "ADMIN" or (user.get("role") or "").upper() == "ADMIN"
    if not admin:
        raise HTTPException(403, "Only an administrator can allow runs past the budget.")
    target = (body.email or user["email"]).strip().lower()
    if body.clear:
        budget.clear_override(target, user["email"])
        return {"ok": True, "cleared": True}
    return {"ok": True, **budget.set_override(target, user["email"], body.hours)}


@router.put("/budget")
def set_budget(body: BudgetBody, user=Depends(require_cap("analysis.run"))):
    """Administrators only: set a person's monthly Claude limit in dollars (or the default for everyone, or the team pool in org scope)."""
    admin = budget.is_admin(user)
    try:
        budget.set_cap(user["email"], body.budget_usd, is_admin=admin, target=body.email)
    except PermissionError as exc:
        raise HTTPException(403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    return budget_status(view="admin", user=user)


@router.get("/skills")
def skills(user=Depends(require_cap("analysis.run"))):
    return {"items": SKILLS}


def _is_running(cid: int, user) -> bool:
    try:
        run = runs.manager.current(cid)
        return bool(run and run.user_id == store.user_no(user["email"]) and run.status().get("running"))     # current() also returns a run that has just finished
    except Exception:                                                  # noqa: BLE001 - the list must load even if the run manager is unavailable
        return False


@router.get("/conversations")
def conversations(q: str = "", user=Depends(require_cap("analysis.run"))):
    """The person's chats, newest first, with their project, pin and whether a run is going. `q` searches titles and message text."""
    q = (q or "").strip()[:80]
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = store.rows("SELECT conversation_id, title, env, context, created_at, updated_at, project_id, pinned FROM so_conversations "
                          "WHERE owner = ? AND deleted = 0 AND (title LIKE ? ESCAPE '\\' OR conversation_id IN "
                          "(SELECT conversation_id FROM so_messages WHERE owner = ? AND content LIKE ? ESCAPE '\\')) ORDER BY updated_at DESC LIMIT 200",
                          (user["email"], like, user["email"], like))
    else:
        rows = store.rows("SELECT conversation_id, title, env, context, created_at, updated_at, project_id, pinned FROM so_conversations WHERE owner = ? AND deleted = 0 "
                          "ORDER BY updated_at DESC LIMIT 200", (user["email"],))
    return {"items": [{**r, "context": store.jload(r["context"], {}), "pinned": bool(r.get("pinned")), "running": _is_running(int(r["conversation_id"]), user)} for r in rows]}


class ConversationPatch(BaseModel):
    title: Optional[str] = None
    project_id: Optional[int] = None
    clear_project: bool = False
    pinned: Optional[bool] = None


@router.patch("/conversations/{cid}")
def patch_conversation(cid: int, body: ConversationPatch, user=Depends(require_cap("analysis.run"))):
    """Rename a chat, move it to a project (or out of one), pin or unpin it. Only the owner can; each project must be the owner's too."""
    _own(cid, user)
    sets, args = [], []
    if body.title is not None:
        t = " ".join(body.title.split())
        if not 1 <= len(t) <= 120:
            raise HTTPException(422, detail="A chat name is 1 to 120 characters.")
        sets.append("title = ?"); args.append(t)
    if body.clear_project:
        sets.append("project_id = NULL")
    elif body.project_id is not None:
        if not store.one("SELECT 1 AS x FROM so_projects WHERE project_id = ? AND owner = ?", (body.project_id, user["email"])):
            raise HTTPException(404, detail="Project not found")
        sets.append("project_id = ?"); args.append(int(body.project_id))
    if body.pinned is not None:
        sets.append("pinned = ?"); args.append(1 if body.pinned else 0)
    if not sets:
        raise HTTPException(422, detail="Nothing to change.")
    store.exec_(f"UPDATE so_conversations SET {', '.join(sets)} WHERE conversation_id = ? AND owner = ?", (*args, cid, user["email"]))
    store.audit("copilot", "CONVERSATION_UPDATED", actor=user["email"], object_type="conversation", object_id=str(cid), detail={"fields": [x.split(" =")[0] for x in sets]})
    c = store.one("SELECT conversation_id, title, project_id, pinned FROM so_conversations WHERE conversation_id = ?", (cid,))
    return {**c, "pinned": bool(c.get("pinned"))}


class ProjectBody(BaseModel):
    name: str
    color: Optional[str] = None


_COLORS = {"blue", "teal", "green", "amber", "orange", "rose", "slate"}


def _project_name(name: str) -> str:
    n = " ".join((name or "").split())
    if not 1 <= len(n) <= 60:
        raise HTTPException(422, detail="A project name is 1 to 60 characters.")
    return n


@router.get("/projects")
def list_projects(user=Depends(require_cap("analysis.run"))):
    rows = store.rows("SELECT p.project_id, p.name, p.color, p.created_at, (SELECT COUNT(*) FROM so_conversations c WHERE c.project_id = p.project_id AND c.owner = p.owner AND c.deleted = 0) AS chats "
                      "FROM so_projects p WHERE p.owner = ? ORDER BY p.name COLLATE NOCASE", (user["email"],))
    return {"items": rows}


@router.post("/projects")
def create_project(body: ProjectBody, user=Depends(require_cap("analysis.run"))):
    name = _project_name(body.name)
    if store.one("SELECT 1 AS x FROM so_projects WHERE owner = ? AND lower(name) = lower(?)", (user["email"], name)):
        raise HTTPException(409, detail="You already have a project with that name.")
    if store.one("SELECT COUNT(*) AS n FROM so_projects WHERE owner = ?", (user["email"],))["n"] >= 50:
        raise HTTPException(422, detail="At most 50 projects.")
    color = body.color if body.color in _COLORS else "blue"
    pid = int(store.exec_("INSERT INTO so_projects (owner, name, color, created_at) VALUES (?,?,?,?)", (user["email"], name, color, time.time())))
    store.audit("copilot", "PROJECT_CREATED", actor=user["email"], object_type="project", object_id=str(pid))
    return {"project_id": pid, "name": name, "color": color, "chats": 0}


def _own_project(pid: int, user) -> Dict[str, Any]:
    p = store.one("SELECT * FROM so_projects WHERE project_id = ?", (pid,))
    if not p or p["owner"] != user["email"]:                           # another person's project looks exactly like a missing one
        raise HTTPException(404, detail="Project not found")
    return p


@router.patch("/projects/{pid}")
def rename_project(pid: int, body: ProjectBody, user=Depends(require_cap("analysis.run"))):
    _own_project(pid, user)
    name = _project_name(body.name)
    if store.one("SELECT 1 AS x FROM so_projects WHERE owner = ? AND lower(name) = lower(?) AND project_id != ?", (user["email"], name, pid)):
        raise HTTPException(409, detail="You already have a project with that name.")
    color = body.color if body.color in _COLORS else None
    store.exec_("UPDATE so_projects SET name = ?, color = COALESCE(?, color) WHERE project_id = ? AND owner = ?", (name, color, pid, user["email"]))
    return {"project_id": pid, "name": name}


@router.delete("/projects/{pid}")
def delete_project(pid: int, user=Depends(require_cap("analysis.run"))):
    """Deleting a project never deletes chats: they go back to 'No project'."""
    _own_project(pid, user)
    n = store.exec_("UPDATE so_conversations SET project_id = NULL WHERE project_id = ? AND owner = ?", (pid, user["email"]))
    store.exec_("DELETE FROM so_projects WHERE project_id = ? AND owner = ?", (pid, user["email"]))
    store.audit("copilot", "PROJECT_DELETED", actor=user["email"], object_type="project", object_id=str(pid))
    return {"ok": True, "chats_released": n}


@router.get("/conversations/{cid}")
def conversation(cid: int, user=Depends(require_cap("analysis.run"))):
    c = _own(cid, user)
    msgs = store.rows("SELECT message_id, role, content, payload, run_id, created_at FROM so_messages WHERE conversation_id = ? ORDER BY message_id", (cid,))
    _ensure_feedback_table()
    fb = {r["message_id"]: r["rating"] for r in store.rows("SELECT message_id, rating FROM so_message_feedback WHERE owner = ? AND message_id IN (SELECT message_id FROM so_messages WHERE conversation_id = ?)", (user["email"], cid))}
    return {**c, "context": store.jload(c["context"], {}), "messages": _retention.mark_expired_attachments([{**m, "payload": (lambda pl: pl if budget.is_admin(user) else budget.scrub(pl))(store.jload(m["payload"], None)), "feedback": fb.get(m["message_id"], 0)} for m in msgs])}


@router.delete("/conversations/{cid}")
def delete_conversation(cid: int, user=Depends(require_cap("analysis.run"))):
    _own(cid, user)
    store.exec_("UPDATE so_conversations SET deleted = 1 WHERE conversation_id = ?", (cid,))
    store.exec_("DELETE FROM so_messages WHERE conversation_id = ?", (cid,))
    store.audit("copilot", "CONVERSATION_DELETED", actor=user["email"], object_type="conversation", object_id=str(cid))
    return {"ok": True}


_BARE_CONTINUE = re.compile(r"^\W*(?:please\s+|pls\s+|ok(?:ay)?[\s,]+|yes[\s,]+)?(?:continue|go\s+on|proceed|carry\s+on|resume|next|keep\s+going)(?:\s+please|\s+pls)?\W*$", re.I)


def is_bare_continue(q: str) -> bool:
    """"continue", "go on", "proceed", "carry on", "resume", "next", "keep going" (with please / punctuation) and nothing else."""
    return bool(_BARE_CONTINUE.match((q or "").strip()))


def nothing_to_continue(memory: Optional[str] = None) -> Iterator[Dict[str, Any]]:
    """The local answer to a bare "continue" in a chat that has no answer yet: no model, no tokens, no credits."""
    text = ("There is nothing to continue in this chat yet: it has no earlier answer.\n\n"
            f"If your previous message did not send (for example it was longer than the limit of {claude_direct.MAX_QUESTION:,} characters), "
            "it never reached the agent. Shorten it, or attach the long text as a file, and send it again. Otherwise, ask your question.")
    yield {"type": "route", "intent": "local", "build_document": False}
    yield {"type": "text", "delta": text}
    yield {"type": "answer", "answer": {"summary": text, "facts": [], "causes": [], "recommendations": [], "tables": [], "charts": [], "provenance": [], "how": [], "suggestions": [], "uncertainty": [], "assumptions": [],
                                        "engine": {"used": "local", "memory": memory, "cost_usd": 0.0, "tokens": {}, "reason": "Nothing to continue: answered without the AI engine", "route": "local"}}}


def _prior(cid: int) -> Dict[str, Any]:
    """The latest real answer's product and queries (skipping notices such as "Memory is off"), and the turn count."""
    product, queries = None, []
    for m in store.rows("SELECT payload FROM so_messages WHERE conversation_id = ? AND role = 'assistant' ORDER BY message_id DESC LIMIT 20", (cid,)):
        ans = ((store.jload(m["payload"], {}) or {}).get("answer") or {})
        product = product or ans.get("product_id")
        queries = queries or (ans.get("provenance") or [])
        if product and queries:
            break
    n = store.one("SELECT COUNT(*) AS n FROM so_messages WHERE conversation_id = ?", (cid,))["n"]
    return {"last_product": product, "last_queries": queries, "history": n, "recent_turns": recent_turns(cid)}


def recent_turns(cid: int, limit: int = 6, chars: int = 700) -> List[Dict[str, str]]:
    """The last few question / answer pairs of THIS conversation, trimmed, so a follow-up ("I am asking about Horizon BI")
    makes sense to the agent. This is within-conversation context, not the cross-chat memory the Memory switch governs."""
    rows = store.rows("SELECT role, content FROM so_messages WHERE conversation_id = ? AND role IN ('user', 'assistant') ORDER BY message_id DESC LIMIT ?", (cid, limit * 2 + 1))
    out = []
    for r in reversed(rows[1:] if rows and rows[0]["role"] == "user" else rows):     # drop the question being asked now
        text = re.sub(r"\s+", " ", str(r["content"] or "")).strip()
        if text:
            out.append({"role": r["role"], "text": text[:chars] + ("…" if len(text) > chars else "")})
    return out[-limit * 2:]


_PAGE_TEXT = ("page", "product_id", "incident_id", "business_dt", "product_name", "target", "domain", "status")


def page_context(raw: Any) -> Dict[str, Any]:
    """The page facts a screen sends with a question ("Ask why" on a product or on Pipeline Health): ids and names as short text, the reasons and
    the page's own figures (`facts`) as short lists. Everything else in the body is ignored, and every value is bounded. These used to be cut down to
    four keys, so the agent answered a page question without the page's data and fell back to generic wording."""
    raw = raw if isinstance(raw, dict) else {}
    out: Dict[str, Any] = {k: str(raw[k])[:200] for k in _PAGE_TEXT if isinstance(raw.get(k), (str, int, float)) and str(raw[k]).strip()}
    for k in ("reasons", "facts"):
        v = raw.get(k)
        if isinstance(v, list):
            items = [str(x)[:300] for x in v if isinstance(x, (str, int, float)) and str(x).strip()][:12]
            if items:
                out[k] = items
    if isinstance(raw.get("filters"), dict):
        out["filters"] = raw["filters"]
    return out


@router.post("/ask")
def ask(body: AskBody, user=Depends(require_cap("analysis.run"))):
    from ..security import chat_guard
    chat_guard.rate_check(user["email"])                          # per-person burst limit
    screen = chat_guard.screen_question(body.question.strip(), user["email"])      # a pasted credential never reaches the model or the database; credential requests are refused
    q = screen.text
    now = time.time()
    ctx_in = page_context(body.context)
    deep = bool((body.context or {}).get("deep"))
    memory = str((body.context or {}).get("memory") or modes.default_memory()).lower()      # the person's choice, else the office default (Learn)
    memory = memory if memory in ("off", "use", "learn") else modes.default_memory()
    # the database the Analyst reads from: only a connection an administrator onboarded for this environment
    try:
        conn = guarded_sql.resolve_connection(user["env"], (body.context or {}).get("connection"))
    except guarded_sql.QueryDenied as exc:
        raise HTTPException(400, detail=str(exc))
    if body.conversation_id:
        conv = _own(body.conversation_id, user)
        cid = int(conv["conversation_id"])
    else:
        cid = int(store.exec_("INSERT INTO so_conversations (owner, title, env, context, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                              (user["email"], q[:90], user["env"], store.jdump(ctx_in), now, now)))
    store.exec_("UPDATE so_conversations SET updated_at = ?, env = ? WHERE conversation_id = ?", (now, user["env"], cid))
    store.exec_("UPDATE so_conversations SET title = ? WHERE conversation_id = ? AND title = 'New chat'", (q[:90], cid))     # a chat started by attaching a file gets its title from the first question
    atts = _attachments_for(user, cid, (body.context or {}).get("attachments"))
    # a bare "continue" in a chat with no answer at all (so nothing to resume: no checkpoint, no question card) is answered here, never by a model
    idle_continue = (is_bare_continue(q) and not atts
                     and not store.one("SELECT 1 AS x FROM so_messages WHERE conversation_id = ? AND role = 'assistant' LIMIT 1", (cid,)))
    umid = store.exec_("INSERT INTO so_messages (conversation_id, owner, role, content, payload, created_at) VALUES (?,?,?,?,?,?)",
                       (cid, user["email"], "user", q, store.jdump({"context": ctx_in, "attachments": atts}), now))
    try:
        pick = modes.resolve(body.context or {}, q, user["env"])
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    prov = providers.active(user["email"])
    full = _prior(cid)
    prior = full if memory != "off" else {"last_product": None, "last_queries": [], "history": 0, "recent_turns": full.get("recent_turns") or []}   # Memory off: no product carry-over; the conversation itself still reads as one
    prior["turns_before"] = full.get("history", 0)
    ctx = {**ctx_in, **prior, "memory": memory, "env": user["env"], "actor": user["email"], "user": user, "connection": conn["name"] if conn else None,
           "conversation_id": cid, "deep": deep, "pick": pick, "thinking": str((body.context or {}).get("thinking") or modes.default_thinking()).lower(), "depth": ((body.context or {}).get("depth") or agent_space.settings()["default_depth"]), "_t0": now, "document_ids": [a["doc_id"] for a in atts], "attachments": atts, "attachment_text": chat_guard.guard_attachment_text(_attachment_text(user, atts), screen) if atts else "",
           "attachment_ids_note": ("Attached documents (pass doc_id to requirement_extract / update_requirement_document): " + "; ".join(f"doc_id={a['doc_id']} \"{a['name']}\"" for a in atts)) if atts else ""}
    try:                                                       # the person's own database links, only those ALL_DB_LINKS shows; notes go in the system prompt
        from ..services import agent_dblinks as _dl
        _cn = conn["name"] if conn else None
        ctx["db_links"] = _dl.approved(user["email"], user["env"], _cn)
        ctx["dblink_notes"] = _dl.notes(user["email"], user["env"], _cn, ctx["db_links"])
    except Exception:                                          # noqa: BLE001 - links are optional; the run goes on without them
        ctx["db_links"], ctx["dblink_notes"] = [], ""
    try:                                                       # the ETL repository setting and the person's own lineage information (documents, notes)
        from ..services import infa_lineage as _il, lineage_supplied as _ls
        _cn = conn["name"] if conn else None
        if _il.settings(user["email"], user["env"], _cn).get("auto") and not _demo_wh():      # nobody types the schema: found once, then remembered
            _il.detect({"actor": user["email"], "env": user["env"], "connection": _cn})
            ctx["db_links"] = _dl.approved(user["email"], user["env"], _cn)
        ctx["etl_repo_schema"] = _il.guard_schema(user["email"], user["env"], _cn)
        ctx["etl_repo_on"] = bool(_il.settings(user["email"], user["env"], _cn)["enabled"])
        _ls.remember_attachments(user["email"], user["env"], _cn, cid, atts)
        _note = _il.agent_note(user["email"], user["env"], _cn, has_attachments=bool(atts), question=q)
        if _note:
            ctx["dblink_notes"] = (ctx.get("dblink_notes") + "\n\n" if ctx.get("dblink_notes") else "") + _note
    except Exception:                                          # noqa: BLE001 - optional; the run goes on without it
        ctx["etl_repo_schema"] = ""
    flag = runs.cancel_flag(cid)
    store.audit("copilot", "ASK", actor=user["email"], env=user["env"], object_type="conversation", object_id=str(cid), detail={"provider": prov.name, "chars": len(q), "connection": conn["name"] if conn else None, "memory": memory})

    def factory():
        text, answer, extra = [], None, []
        t0 = time.time()
        from daa import sql_guard as _sg
        _lt = _sg.set_approved_links(ctx.get("db_links") or [])      # the guard allows @link only for these, for the whole run (and its MCP servers)
        _et = _sg.set_etl_repo(ctx.get("etl_repo_schema") or "")     # "ETL repository" switched on: that schema's lineage metadata objects are readable, nothing else of it
        yield {"type": "conversation", "conversation_id": cid, "user_message_id": umid, "provider": prov.describe(), "demo": wh.is_demo(), "attachments": atts}
        try:
            from . import intent_router, lineage_answer
            _route = intent_router.classify(q, has_history=bool(ctx.get("recent_turns")), has_report=intent_router.history_has_document(ctx.get("recent_turns")), has_attachment=bool(atts), engine="spectrum")
            _fast = lineage_answer.try_answer(q, {**ctx, "_question": q}, _route) if atts and not ctx.get("etl_repo_on") else None      # a workbook answers lineage itself: a table, no document (with the ETL repository on, the agent merges the workbook with the repository instead)
            if idle_continue:
                _fast = nothing_to_continue(memory)
            for ev in chat_guard.guard_stream(lambda: (_fast if _fast is not None else prov.answer(q, ctx, flag.is_set)), user["email"], screen):      # secrets scrubbed from every event; a refusal never starts the model
                if ev.get("type") == "text":
                    text.append(ev.get("delta", ""))
                elif ev.get("type") == "answer":
                    answer = ev["answer"]
                elif ev.get("type") in ("file", "chart", "table", "dataset", "visual", "diagram", "questions", "findings", "stopped"):
                    if ev.get("type") == "file" and ev.get("replaces"):        # a rebuild of the same file replaces the earlier card
                        extra[:] = [x for x in extra if not (x.get("type") == "file" and (x.get("file") or {}).get("report_id") == ev["replaces"])]
                    if ev.get("type") == "findings":                           # one list per answer: a repair pass replaces the first one
                        extra[:] = [x for x in extra if x.get("type") != "findings"]
                    extra.append(ev)
                elif ev.get("type") == "file_removed":                         # a trial or superseded file of this run is not a deliverable: its card goes
                    extra[:] = [x for x in extra if not (x.get("type") == "file" and (x.get("file") or {}).get("report_id") == ev.get("report_id"))]
                elif ev.get("type") == "cancelled":
                    text.append("\n\n*Stopped by you.*")
                    yield ev
                    break
                yield ev
        finally:
            try:
                _sg.reset_approved_links(_lt)
                _sg.reset_etl_repo(_et)
            except ValueError:                                  # the run finished on another thread's context: nothing to restore
                pass
            mid = store.exec_("INSERT INTO so_messages (conversation_id, owner, role, content, payload, created_at) VALUES (?,?,?,?,?,?)",
                              (cid, user["email"], "assistant", "".join(text), store.jdump({"answer": answer, "extra": extra, "elapsed_sec": round(time.time() - t0, 1),
                                                                                              "cancelled": flag.is_set()}), time.time()))
            store.exec_("UPDATE so_conversations SET updated_at = ? WHERE conversation_id = ?", (time.time(), cid))
            store.audit("copilot", "ANSWER", actor=user["email"], env=user["env"], object_type="message", object_id=str(mid),
                        detail={"queries": [p["query_id"] for p in (answer or {}).get("provenance", [])], "cancelled": flag.is_set()})
        try:
            _fu = agent_space.followups(_route["intent"] if "_route" in locals() else "lookup", len((answer or {}).get("provenance") or []))
            if not flag.is_set():
                yield {"type": "followups", "items": _fu}
        except Exception:                                      # noqa: BLE001 - the buttons are a courtesy
            pass
        yield {"type": "done", "message_id": mid, "conversation_id": cid, "elapsed_sec": round(time.time() - t0, 1)}

    try:
        run = runs.manager.start(store.user_no(user["email"]), cid, q, factory)
    except Exception as exc:  # noqa: BLE001 - RunBusy
        raise HTTPException(409, detail=str(exc))
    return _sse(runs.manager.attach(run, 0), run, cid, admin=budget.is_admin(user))


def with_heartbeat(events, every: Optional[float] = None):
    """Yield the events, and `None` whenever `every` seconds pass without one. A long step (a 9 minute query, Claude thinking) sends nothing for a long time, and a
    browser, proxy or load balancer between the person and the server drops a stream that stays silent ('Connection dropped. Re-attaching...'). The caller turns
    each `None` into an SSE comment line, which the page ignores. The events are read on a helper thread so the wait can time out."""
    import queue as _q
    import threading as _t
    gap = float(every if every is not None else (os.environ.get("SO_SSE_PING_SEC") or 15))
    box: "_q.Queue" = _q.Queue()
    end = object()
    stop = _t.Event()

    def pump() -> None:
        try:
            for ev in events:
                if stop.is_set():
                    break
                box.put(ev)
        except BaseException as exc:                                    # noqa: BLE001 - handed to the reader, which re-raises it
            box.put(exc)
        finally:
            box.put(end)
    _t.Thread(target=pump, daemon=True, name="sse-pump").start()
    try:
        while True:
            try:
                item = box.get(timeout=gap)
            except _q.Empty:
                yield None
                continue
            if item is end:
                return
            if isinstance(item, BaseException):
                raise item
            yield item
    finally:
        stop.set()


def _sec_scrub(event):
    try:
        from ..security import chat_guard
        return chat_guard.scrub_event(event) if isinstance(event, dict) else event
    except Exception:                                                  # noqa: BLE001
        return {"type": "error", "text": "An event was withheld because it could not be checked for credentials."}


def _sse(events, run, cid: int, admin: bool = False) -> StreamingResponse:
    head = {"type": "run", "run_id": run.run_id, "conversation_id": cid, "started_at": run.started_at}

    def gen():
        yield f"data: {json.dumps(head)}\n\n"
        for event in with_heartbeat(events):
            if event is None:
                yield ": ping\n\n"                                      # keeps the connection alive through the silent stretches
                continue
            event = _sec_scrub(event)                                   # last line of defence: replays and error events lose credentials too
            yield f"data: {json.dumps(event if admin else budget.scrub(event), default=str, ensure_ascii=False)}\n\n"      # dollars are for administrators only
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/conversations/{cid}/run")
def run_status(cid: int, user=Depends(require_cap("analysis.run"))):
    _own(cid, user)
    run = runs.manager.current(cid)
    if run and run.user_id == store.user_no(user["email"]):
        return run.status()
    return {"running": False}


@router.get("/conversations/{cid}/run/stream")
def run_stream(cid: int, from_seq: int = 0, user=Depends(require_cap("analysis.run"))):
    _own(cid, user)
    run = runs.manager.current(cid)
    if not run or run.user_id != store.user_no(user["email"]):
        raise HTTPException(404, detail="No run to attach to")
    return _sse(runs.manager.attach(run, from_seq), run, cid, admin=budget.is_admin(user))


@router.post("/conversations/{cid}/cancel")
def cancel(cid: int, user=Depends(require_cap("analysis.run"))):
    _own(cid, user)
    ok = runs.cancel(cid)
    store.audit("copilot", "CANCEL", actor=user["email"], object_type="conversation", object_id=str(cid))
    return {"ok": ok}


@router.post("/feedback")
def feedback(body: FeedbackBody, user=Depends(require_cap("analysis.run"))):
    m = store.one("SELECT conversation_id, owner FROM so_messages WHERE message_id = ?", (body.message_id,))
    if not m or m["owner"] != user["email"]:
        raise HTTPException(404, detail="Message not found")
    store.audit("copilot", "FEEDBACK", actor=user["email"], object_type="message", object_id=str(body.message_id), detail={"rating": body.rating, "comment": body.comment[:500]})
    rating = 1 if body.rating > 0 else -1 if body.rating < 0 else 0            # 1 helpful, -1 not helpful, 0 cleared
    _ensure_feedback_table()
    if rating == 0:
        store.exec_("DELETE FROM so_message_feedback WHERE message_id = ? AND owner = ?", (body.message_id, user["email"]))
    else:
        store.exec_("DELETE FROM so_message_feedback WHERE message_id = ? AND owner = ?", (body.message_id, user["email"]))
        store.exec_("INSERT INTO so_message_feedback (message_id, owner, rating, updated_at) VALUES (?,?,?,?)", (body.message_id, user["email"], rating, __import__("time").time()))
    return {"ok": True, "rating": rating}


def _ensure_feedback_table() -> None:
    """The person's own thumbs up/down per answer, kept so the choice shows again when the chat is reopened. A small side table; nothing else reads it.
    CREATE IF NOT EXISTS each time: it costs nothing and stays right if the store is ever re-opened elsewhere."""
    store.exec_("CREATE TABLE IF NOT EXISTS so_message_feedback (message_id INTEGER NOT NULL, owner TEXT NOT NULL, rating INTEGER NOT NULL, updated_at REAL NOT NULL, PRIMARY KEY (message_id, owner))")


_EXPORT_SLOTS = __import__("threading").BoundedSemaphore(4)


@router.get("/export/options")
def export_options(user=Depends(require_cap("analysis.run"))):
    """What the export menu offers: formats, palettes (with swatches for both themes), themes, limits and the request shape."""
    from daa.render import export as _export
    return _export.options()


@router.post("/export/{fmt}")
async def export_file(fmt: str, request: Request, user=Depends(require_cap("analysis.run"))):
    """Render a chart, charts, a table or a whole dashboard as html, pptx, xlsx, docx or pdf, in the chosen palette and theme.
    The bytes are streamed back and NOTHING is stored unless the body says persist: true (then the file goes through the same registry and
    2-day retention as every other generated file). The size is in X-Export-Bytes."""
    from daa.render import export as _export, export_model
    fmt = fmt.lower()
    if fmt not in export_model.FORMATS:
        raise HTTPException(404, detail=f"Unknown format. Use one of {', '.join(export_model.FORMATS)}.")
    try:
        if int(request.headers.get("content-length") or 0) > export_model.MAX_BODY:
            raise HTTPException(413, detail="The request is larger than 5 MB.")
    except ValueError:
        raise HTTPException(400, detail="Bad content length.")
    raw = await request.body()
    if len(raw) > export_model.MAX_BODY:
        raise HTTPException(413, detail="The request is larger than 5 MB.")
    try:
        body = json.loads(raw.decode("utf-8"))
        from ..security import files as _sec_files
        body = _sec_files.scrub_content(body, "export", user["email"])       # no credential reaches an export
        model = export_model.build(body, env=user.get("env") or "")
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(422, detail=str(exc) if isinstance(exc, export_model.ExportError) else "The request is not valid JSON.")
    if not _EXPORT_SLOTS.acquire(blocking=False):
        raise HTTPException(429, detail="Several exports are running. Try again in a moment.")
    try:
        data = await run_in_threadpool(_export.render, fmt, model)
    except export_model.ExportError as exc:
        raise HTTPException(422, detail=str(exc))
    except Exception:                                                  # noqa: BLE001
        __import__("logging").getLogger("copilot.export").exception("export %s failed", fmt)
        raise HTTPException(500, detail="The export could not be built. Nothing was saved.")
    finally:
        _EXPORT_SLOTS.release()
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", str(body.get("filename") or model.title)).strip("_")[:60] or "export"
    headers = {"Content-Disposition": f'attachment; filename="{slug}.{fmt}"', "X-Export-Bytes": str(len(data)), "X-Export-Format": fmt,
               "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
    if body.get("persist") is True:
        from . import deliver
        info = deliver._register(user["email"], user.get("env") or "", model.title, fmt, data, {"source": "export", "palette": model.palette["id"], "theme": model.theme})
        headers["X-Report-Id"] = info["report_id"]; headers["X-Report-Url"] = info["url"]
    store.audit("export", "RENDERED", actor=user["email"], env=user.get("env") or "", object_type="export", object_id=fmt,
                detail={"bytes": len(data), "charts": len(model.charts), "tables": len(model.tables), "palette": model.palette["id"], "persisted": body.get("persist") is True})
    return Response(content=data, media_type=export_model.MEDIA[fmt], headers=headers)


@router.get("/files/{report_id}/view")
def file_view(report_id: str, user=Depends(require_cap("data.view"))):
    """The interactive lineage view, shown inside the chat. Only a lineage view the person owns is served this way, and only as a sandboxed document: its
    response carries `sandbox` in the Content-Security-Policy, so the page runs with an origin of its own and cannot read the app's cookies, storage or pages,
    whether it is framed or opened directly. Every other file is a download (below)."""
    r = store.one("SELECT * FROM so_reports WHERE report_id = ?", (report_id,))
    if not r or r["owner"] != user["email"] or r["kind"] != "html":
        raise HTTPException(404, detail="File not found")
    try:
        meta = json.loads(r["meta"] or "{}") if isinstance(r["meta"], str) else (r["meta"] or {})
    except (ValueError, KeyError, IndexError):
        meta = {}
    if not meta.get("lineage_view"):
        raise HTTPException(404, detail="File not found")
    from ..platform import retention
    if not retention.available(r["path"]):
        raise HTTPException(410, detail=retention.EXPIRED_TEXT)
    from ..daa_bridge.api import SANDBOX_CSP
    from fastapi.responses import Response as _Resp
    with open(r["path"], "rb") as fh:
        body = fh.read()
    return _Resp(body, media_type="text/html; charset=utf-8", headers={"Content-Security-Policy": SANDBOX_CSP, "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
                                                                          "Referrer-Policy": "no-referrer", "X-Frame-Options": "SAMEORIGIN"})


@router.get("/files/{report_id}")
def file(report_id: str, user=Depends(require_cap("data.view"))):
    r = store.one("SELECT * FROM so_reports WHERE report_id = ?", (report_id,))
    if not r or r["owner"] != user["email"]:
        raise HTTPException(404, detail="File not found")
    from ..platform import retention
    if not retention.available(r["path"]):
        raise HTTPException(410, detail=retention.EXPIRED_TEXT)
    media = {"pdf": "application/pdf", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
             "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation", "html": "text/html; charset=utf-8",
             "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "zip": "application/zip"}.get(r["kind"], "application/octet-stream")
    # always an attachment (FileResponse with a filename): a saved HTML report is downloaded, never rendered on this origin
    return FileResponse(r["path"], media_type=media, filename=f"{safe_filename(r['title'], 'report')}.{safe_filename(r['kind'], 'bin', 8)}", headers={"X-Content-Type-Options": "nosniff"})

