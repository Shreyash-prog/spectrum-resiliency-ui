"""Admin-only user management endpoints. Hidden from non-admin users.

All endpoints require role=ADMIN via Depends(require_role("ADMIN")).
The role gate works for both legacy YAML users (whose JWT carries
role=ADMIN from access_control.yaml) and new APP_USERS users (whose JWT
carries role=ADMIN after admin approval).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import access_requests, auth_constraint, auth_db, auth_migration, auth_rename
from ..auth import invalidate_user_cache, parse_env_roles, require_role
from ..config import settings
from ..schemas.eh_schemas import (
    ApproveUserRequest, RejectUserRequest, RoleChangeRequest, StatusChangeRequest, EnvRolesChangeRequest,
)

router = APIRouter(prefix="/admin/users", tags=["admin"])


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        # last hop = added by our own SPA proxy; earlier entries are client-supplied
        return fwd.split(",")[-1].strip()
    return request.client.host if request.client else ""


def _user_agent(request: Request) -> str:
    return request.headers.get("user-agent", "")


def _active_admins() -> int:
    return sum(1 for u in auth_db.list_users(status="active")
               if (u.get("role") or "").lower() == "admin")


def _reset_base(request: Request) -> str:
    import os as _os
    explicit = _os.environ.get("COX_EH_FRONTEND_BASE_URL", "").strip()
    if explicit:
        return explicit.rstrip("/")
    base = str(request.base_url).rstrip("/")
    return base[:-len("/api/v1")] if base.endswith("/api/v1") else base


def _queued() -> list:
    try:
        return access_requests.list_pending()
    except Exception:                                          # noqa: BLE001
        return []


@router.get("")
def list_users(user=Depends(require_role("ADMIN"))):
    have = {(u.get("email") or "").lower() for u in auth_db.list_users()}
    return {"users": auth_db.list_users() + [q for q in _queued() if q["email"] not in have],
            "environments": list(settings.databases.keys())}


@router.get("/legacy-candidates")
def legacy_candidates(user=Depends(require_role("ADMIN"))):
    """Users listed in access_control.yaml who have no APP_USERS account yet.

    These people could sign in with email only under the old flow; onboard
    them so they keep their access with a real password.
    """
    out = []
    for u in settings.access_control.get("users", []) or []:
        email = (u.get("email") or "").strip().lower()
        if not email:
            continue
        if auth_db.get_user_by_email(email):
            continue
        out.append({"email": email, "name": u.get("name") or email.split("@")[0],
                    "role": (u.get("role") or "VIEWER").lower()})
    return {"candidates": out}


@router.post("/onboard-legacy")
def onboard_legacy(body: dict, request: Request, user=Depends(require_role("ADMIN"))):
    """Create active accounts (keeping their YAML role) + 72h activation links."""
    wanted = {e.strip().lower() for e in (body or {}).get("emails", []) if e}
    cands = {c["email"]: c for c in legacy_candidates(user)["candidates"]}
    base = _reset_base(request)
    results = []
    for email in sorted(wanted):
        c = cands.get(email)
        if not c:
            results.append({"email": email, "ok": False, "error": "not a pending legacy user"})
            continue
        role = c["role"] if c["role"] in auth_db.ROLES else "viewer"
        try:
            auth_db.create_migrated_user(email, c["name"], role, approver=user["email"])
            token = auth_db.create_reset_token(email, created_by=user["email"], valid_min=72 * 60)
        except Exception as exc:                                    # noqa: BLE001
            results.append({"email": email, "ok": False, "error": str(exc)})
            continue
        auth_db.audit(user["email"], "USER_ONBOARDED_LEGACY", ip=_client_ip(request),
                      ua=_user_agent(request), details=f"target={email} role={role}")
        results.append({"email": email, "ok": True, "role": role,
                        "link": f"{base}/reset-password?token={token}",
                        "expires_minutes": 72 * 60})
    return {"results": results}


# ---------------------------------------------------------------- Cox ID -> Spectrum email moves
# The move does not prove that the person owns the Spectrum address they typed (nothing is ever emailed from here). So an administrator can see
# every move, undo a wrong one, and (SO_MOVE_REQUIRES_APPROVAL=1) approve each move before it happens.

@router.get("/recent-moves")
def recent_moves(user=Depends(require_role("ADMIN"))):
    return {"moves": auth_migration.recent_moves(), "requires_approval": auth_migration.requires_approval(), "requests": auth_migration.list_move_requests()}


@router.post("/recent-moves/revert")
def revert_move(body: dict, request: Request, user=Depends(require_role("ADMIN"))):
    new = ((body or {}).get("new_email") or "").strip().lower()
    try:
        res = auth_migration.revert_move(new)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except auth_rename.MigrationBlocked as exc:
        raise HTTPException(503, str(exc))
    except Exception as exc:                                   # noqa: BLE001
        import logging
        logging.getLogger("cox_eh.admin").exception("reverting the move to %s failed", new)
        code = access_requests.ora_code(exc)
        raise HTTPException(503, f"The accounts database refused the change{f' ({code})' if code else ''}. Nothing was changed.")
    invalidate_user_cache(new)
    invalidate_user_cache(res["old_email"])
    auth_db.audit(user["email"], "MOVE_REVERTED", ip=_client_ip(request), ua=_user_agent(request), details=f"from={new} to={res['old_email']}")
    return res


@router.post("/move-requests/{request_id}/approve")
def approve_move(request_id: int, request: Request, user=Depends(require_role("ADMIN"))):
    from ..platform import store
    r = store.one("SELECT * FROM so_move_requests WHERE id = ? AND status = 'pending'", (request_id,))
    if not r:
        raise HTTPException(404, "No such request is waiting.")
    old, new = r["old_email"], r["new_email"]
    problem = auth_migration.check_new_email(new, old)
    if problem and "waiting for an administrator" not in problem:
        raise HTTPException(409, problem)
    try:
        res = auth_migration.perform_move(old, new, r["password_hash"], ip=_client_ip(request))
    except auth_rename.MigrationBlocked as exc:
        raise HTTPException(503, str(exc))
    except Exception as exc:                                   # noqa: BLE001
        code = access_requests.ora_code(exc)
        raise HTTPException(503, auth_constraint.MESSAGE if auth_constraint.is_email_check_error(exc)
                            else f"The accounts database refused the change{f' ({code})' if code else ''}. Nothing was changed.")
    if not res.get("ok"):
        raise HTTPException(409, "The account could not be moved (it may already have moved).")
    store.exec_("UPDATE so_move_requests SET status = 'approved', decided_by = ?, decided_at = ? WHERE id = ?", (user["email"], __import__("time").time(), request_id))
    invalidate_user_cache(old)
    invalidate_user_cache(new)
    auth_db.audit(user["email"], "MOVE_APPROVED", ip=_client_ip(request), ua=_user_agent(request), details=f"from={old} to={new}")
    return {"ok": True, "data_ok": res.get("data_ok")}


@router.post("/move-requests/{request_id}/reject")
def reject_move(request_id: int, body: dict, request: Request, user=Depends(require_role("ADMIN"))):
    from ..platform import store
    n = store.exec_("UPDATE so_move_requests SET status = 'rejected', decided_by = ?, decided_at = ?, reason = ? WHERE id = ? AND status = 'pending'",
                    (user["email"], __import__("time").time(), str((body or {}).get("reason") or "")[:500], request_id))
    if not n:
        raise HTTPException(404, "No such request is waiting.")
    auth_db.audit(user["email"], "MOVE_REJECTED", ip=_client_ip(request), ua=_user_agent(request), details=f"id={request_id}")
    return {"ok": True}


@router.get("/pending")
def list_pending(user=Depends(require_role("ADMIN"))):
    """Requests waiting for approval: the accounts database's pending rows, plus requests queued in Spectrum's own store
    (source 'queued') because the accounts database could not take them."""
    rows = auth_db.list_users(status="pending")
    have = {(u.get("email") or "").lower() for u in rows}
    return {"users": rows + [q for q in _queued() if q["email"] not in have]}


@router.post("/{email}/approve")
def approve(email: str, payload: ApproveUserRequest, request: Request,
            user=Depends(require_role("ADMIN"))):
    target = auth_db.get_user_by_email(email)
    if not target:
        q = access_requests.pending_for(email)
        if not q:
            raise HTTPException(404, "User not found")
        return _approve_queued(q, payload, request, user)
    if target["status"] != "pending":
        raise HTTPException(400, f"User is {target['status']}, not pending")

    raw = (payload.env_roles or "").strip()
    if raw:
        parsed = parse_env_roles(raw)
        if not parsed or [e for e in parsed if e not in settings.databases]:
            raise HTTPException(400, "Invalid env roles. Use ENV:ROLE pairs such as DEV:EDITOR,QA:VIEWER.")
        raw = ",".join(f"{e}:{r}" for e, r in parsed.items())
    ok = auth_db.approve_user(email, payload.role, approver=user["email"])
    if not ok:
        raise HTTPException(409, "Approval failed (race condition?)")
    if raw:
        auth_db.set_env_roles(email, raw)
    invalidate_user_cache(email)

    auth_db.audit(user["email"], "USER_APPROVED",
                  ip=_client_ip(request), ua=_user_agent(request),
                  details=f"target={email} role={payload.role}")
    return {"ok": True}


def _approve_queued(q, payload: ApproveUserRequest, request: Request, user):
    """Create the real account for a request that was queued in Spectrum's store. If the accounts database refuses again, the administrator
    sees the Oracle code and the request stays pending."""
    if payload.role not in auth_db.ROLES:
        raise HTTPException(400, f"role must be one of {auth_db.ROLES}")
    raw = (payload.env_roles or "").strip()
    if raw:
        parsed = parse_env_roles(raw)
        unknown = [e for e in parsed if e not in settings.databases]
        if not parsed or unknown:
            raise HTTPException(400, "Invalid env roles. Use ENV:ROLE pairs such as DEV:EDITOR,QA:VIEWER.")
        raw = ",".join(f"{e}:{r}" for e, r in parsed.items())
    if auth_constraint.blocks(q["email"]):
        raise HTTPException(503, detail={"message": f"{auth_constraint.MESSAGE} The request stays pending.", "code": "ORA-02290"})
    try:
        auth_db.create_active_user(q["email"], q["display_name"] or "", q["password_hash"], payload.role, approver=user["email"])
        if raw:
            auth_db.set_env_roles(q["email"], raw)
    except Exception as exc:                                   # noqa: BLE001
        code = access_requests.ora_code(exc)
        import logging
        logging.getLogger("cox_eh.admin").exception("approving the queued request for %s failed", q["email"])
        if auth_constraint.is_email_check_error(exc):
            raise HTTPException(503, detail={"message": f"{auth_constraint.MESSAGE} The request stays pending.", "code": code or "ORA-02290"})
        raise HTTPException(503, detail={"message": f"The account could not be created in the accounts database{f' ({code})' if code else ''}. The request stays pending. "
                                                    "Details are in the server log; 'bin/so doctor' on the server checks the accounts table.", "code": code})
    access_requests.decide(q["email"], "approved", user["email"])
    invalidate_user_cache(q["email"])
    auth_db.audit(user["email"], "USER_APPROVED", ip=_client_ip(request), ua=_user_agent(request),
                  details=f"target={q['email']} role={payload.role} queued=1")
    return {"ok": True, "queued": True}


@router.post("/{email}/reject")
def reject(email: str, payload: RejectUserRequest, request: Request, user=Depends(require_role("ADMIN"))):
    """Turn down a request. A queued request is marked rejected; a pending account row is disabled (the accounts table allows only
    pending / active / disabled). The reason is kept in the audit log."""
    reason = (payload.reason or "").strip()[:500]
    target = auth_db.get_user_by_email(email)
    if not target:
        q = access_requests.pending_for(email)
        if not q:
            raise HTTPException(404, "User not found")
        access_requests.decide(email, "rejected", user["email"], reason)
    else:
        if target["status"] != "pending":
            raise HTTPException(400, f"User is {target['status']}, not pending")
        if not auth_db.set_status(email, "disabled"):
            raise HTTPException(409, "Reject failed")
        invalidate_user_cache(email)
    auth_db.audit(user["email"], "USER_REJECTED", ip=_client_ip(request), ua=_user_agent(request), details=f"target={email} reason={reason}")
    return {"ok": True}


@router.patch("/{email}/role")
def change_role(email: str, payload: RoleChangeRequest, request: Request,
                user=Depends(require_role("ADMIN"))):
    target = auth_db.get_user_by_email(email)
    if not target:
        raise HTTPException(404, "User not found")
    if email.lower() == user["email"].lower() and payload.role != "admin":
        raise HTTPException(400, "Cannot demote yourself")
    if payload.role not in auth_db.ROLES:
        raise HTTPException(400, f"role must be one of {auth_db.ROLES}")
    if (target.get("role") or "").lower() == "admin" and payload.role != "admin" \
            and target["status"] == "active" and _active_admins() <= 1:
        raise HTTPException(400, "Cannot demote the last active administrator")

    ok = auth_db.change_role(email, payload.role)
    if not ok:
        raise HTTPException(409, "Role change failed")
    invalidate_user_cache(email)

    auth_db.audit(user["email"], "ROLE_CHANGED",
                  ip=_client_ip(request), ua=_user_agent(request),
                  details=f"target={email} from={target['role']} to={payload.role}")
    return {"ok": True}


@router.patch("/{email}/status")
def change_status(email: str, payload: StatusChangeRequest, request: Request,
                  user=Depends(require_role("ADMIN"))):
    target = auth_db.get_user_by_email(email)
    if not target:
        raise HTTPException(404, "User not found")
    if email.lower() == user["email"].lower() and payload.status != "active":
        raise HTTPException(400, "Cannot deactivate yourself")
    if (target.get("role") or "").lower() == "admin" and target["status"] == "active" \
            and payload.status != "active" and _active_admins() <= 1:
        raise HTTPException(400, "Cannot disable the last active administrator")

    ok = auth_db.set_status(email, payload.status)
    if not ok:
        raise HTTPException(409, "Status change failed")
    invalidate_user_cache(email)

    auth_db.audit(user["email"], "STATUS_CHANGED",
                  ip=_client_ip(request), ua=_user_agent(request),
                  details=f"target={email} from={target['status']} to={payload.status}")
    return {"ok": True}


@router.post("/{email}/reset-link")
def issue_reset_link(email: str, request: Request,
                     user=Depends(require_role("ADMIN"))):
    target = auth_db.get_user_by_email(email)
    if not target:
        raise HTTPException(404, "User not found")
    if target["status"] == "disabled":
        raise HTTPException(400, "Cannot issue reset link for a disabled user")

    token = auth_db.create_reset_token(email, created_by=user["email"])
    link = f"{_reset_base(request)}/reset-password?token={token}"

    auth_db.audit(user["email"], "RESET_LINK_ISSUED",
                  ip=_client_ip(request), ua=_user_agent(request),
                  details=f"target={email}")
    return {"link": link, "expires_minutes": 15, "email": email}


@router.post("/reset-links")
def issue_reset_links(body: dict, request: Request,
                      user=Depends(require_role("ADMIN"))):
    """One-time reset links for many users at once, e.g. everyone moving from
    the old app. Links last `hours` (default 72, max 168)."""
    emails = [str(e).strip().lower() for e in (body.get("emails") or []) if str(e).strip()]
    if not emails:
        raise HTTPException(400, "Pick at least one user.")
    if len(emails) > 500:
        raise HTTPException(400, "At most 500 users at a time.")
    hours = max(1, min(int(body.get("hours") or 72), 168))
    base = _reset_base(request)
    results = []
    for email in dict.fromkeys(emails):
        target = auth_db.get_user_by_email(email)
        if not target:
            results.append({"email": email, "ok": False, "error": "no such user"})
            continue
        if target["status"] == "disabled":
            results.append({"email": email, "ok": False, "error": "account is disabled"})
            continue
        token = auth_db.create_reset_token(email, created_by=user["email"], valid_min=hours * 60)
        auth_db.audit(user["email"], "RESET_LINK_ISSUED", ip=_client_ip(request), ua=_user_agent(request),
                      details=f"target={email} bulk hours={hours}")
        results.append({"email": email, "ok": True, "name": target.get("display_name") or "",
                        "status": target["status"], "link": f"{base}/reset-password?token={token}"})
    return {"results": results, "expires_hours": hours}


@router.get("/reset-requests")
def reset_requests(user=Depends(require_role("ADMIN"))):
    """Users who clicked 'Forgot password' in the last 7 days (newest first),
    so admins can issue reset links without hunting through the audit log."""
    seen, out = set(), []
    for ev in auth_db.list_audit(1000):
        if ev.get("action") != "RESET_REQUESTED" or not ev.get("email"):
            continue
        if ev["email"] in seen:
            continue
        seen.add(ev["email"])
        out.append({"email": ev["email"], "ts": ev.get("ts")})
    return {"requests": out[:100]}


@router.get("/audit")
def list_audit(limit: int = 200, user=Depends(require_role("ADMIN"))):
    """Recent audit events (newest first)."""
    limit = max(1, min(limit, 1000))
    return {"events": auth_db.list_audit(limit)}


# env-roles-phase2 ----------------------------------------------------------
@router.patch("/{email}/env-roles")
def change_env_roles(email: str, payload: EnvRolesChangeRequest,
                     request: Request,
                     user=Depends(require_role("ADMIN"))):
    """Set or clear per-env role grant for a user.

    payload.env_roles examples:
        "DEV:VIEWER,QA:VIEWER"  → grants those envs only, no access in PROD
        ""  or  null            → clears (user inherits global ROLE)
    """
    target = auth_db.get_user_by_email(email)
    if not target:
        raise HTTPException(404, "User not found")

    # Self-protection: setting non-NULL env_roles on yourself is risky —
    # if you omit your current env you're locked out. Disallow it; admins
    # can SQL UPDATE themselves if they really mean to.
    if email.lower() == user["email"].lower() and (payload.env_roles or "").strip():
        raise HTTPException(
            400,
            "Cannot set ENV_ROLES on your own account (lockout risk). "
            "Use a SQL UPDATE on CHARTER.APP_USERS if you really need to.",
        )

    raw = (payload.env_roles or "").strip()
    if raw:
        parsed = parse_env_roles(raw)
        bad = [p for p in raw.split(",") if p.strip() and p.split(":")[0].strip().upper() not in parsed]
        unknown = [e for e in parsed if e not in settings.databases]
        if bad or unknown:
            raise HTTPException(400, f"Invalid env roles: {', '.join(bad + unknown)}. "
                                     f"Use ENV:ROLE pairs with envs {list(settings.databases)} "
                                     f"and roles viewer/editor/admin.")
        raw = ",".join(f"{e}:{r}" for e, r in parsed.items())
    ok = auth_db.set_env_roles(email, raw or None)
    if not ok:
        raise HTTPException(409, "Env-roles change failed")
    invalidate_user_cache(email)

    auth_db.audit(
        user["email"], "ENV_ROLES_CHANGED",
        ip=_client_ip(request), ua=_user_agent(request),
        details=(
            f"target={email} "
            f"from={target.get('env_roles')!r} to={payload.env_roles!r}"
        ),
    )
    return {"ok": True}

