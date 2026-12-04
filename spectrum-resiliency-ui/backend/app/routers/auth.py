# phase2a-auth-router
"""
Cox EH Framework -- Authentication router (Phase 2a).

Endpoints:
  POST /auth/login              (email + optional password; legacy path if no password)
  POST /auth/signup             (public; @cox.com only; creates a pending account)
  GET  /auth/me                 (current user info from JWT)
  POST /auth/change-password    (current + new + confirm)
  POST /auth/forgot-password    (always returns generic message; admin shares link)
  POST /auth/reset-password     (token + new password)
  POST /auth/password-strength  (real-time feedback for the strength meter)

Legacy email-only login (YAML-driven) is preserved when COX_EH_LEGACY_LOGIN=1
in the env. Frontend can switch to password-required at its own pace.
Phase 3 will set COX_EH_LEGACY_LOGIN=0, which makes the legacy path return 410.
"""
# auth-refresh-v1: /auth/me returns fresh env_roles/role/permissions from DB
from __future__ import annotations

import logging
import os
import uuid
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, EmailStr

from .. import access_requests, auth_constraint, auth_db, auth_migration, auth_rename, rate_limit
from ..platform import store
from ..auth import (current_identity, env_access_map, invalidate_user_cache,
                    issue_token, legacy_max_role, permissions_for, resolve_user,
                    resolve_user_with_password, session_minutes, _cap_role)
from ..schemas.eh_schemas import (
    LoginRequest, LoginResponse,
    SignupRequest, ChangePasswordRequest,
    ForgotPasswordRequest, ResetPasswordRequest,
    PasswordStrengthRequest,
)

log = logging.getLogger("cox_eh.auth")
router = APIRouter(prefix="/auth", tags=["auth"])


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        # last hop = added by our own SPA proxy; earlier entries are client-supplied
        return fwd.split(",")[-1].strip()
    return request.client.host if request.client else ""


def _user_agent(request: Request) -> str:
    return request.headers.get("user-agent", "")


def _legacy_enabled() -> bool:
    # auth-hardening-v2: default OFF - the UI always sends a password; the
    # email-only path authenticated nobody. Re-enable only for a migration window.
    return os.environ.get("COX_EH_LEGACY_LOGIN", "0").strip() in ("1", "true", "yes", "on")


# ---------------------------------------------------------------- login
_DUMMY_HASH: Optional[str] = None


def _burn_password_check(password: str) -> None:
    """An unknown account takes about as long to refuse as a known one: a bcrypt check against a throw-away hash."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = auth_db.hash_password(uuid.uuid4().hex)
    auth_db.verify_password(password or "x", _DUMMY_HASH)


def _unknown_failed(email: str) -> None:
    rate_limit.record("login.unknown", email)


def _retry_headers(seconds: int) -> Optional[Dict[str, str]]:
    return {"Retry-After": str(max(1, int(seconds)))} if seconds else None


def _lock_seconds(email: str) -> int:
    """Seconds left on an account lockout (60 when it cannot be read)."""
    from datetime import datetime
    try:
        until = (auth_db.get_user_by_email(email) or {}).get("lockout_until")
        left = int((until - datetime.now()).total_seconds()) if until else 0
    except Exception:                                                  # noqa: BLE001
        left = 0
    return left if left > 0 else 60


def _invalid_credentials(email: str) -> str:
    """The same text whether the account exists or not. For an old Cox-domain ID it adds where a new person asks for access (no confirmation either way)."""
    dom = email.split("@", 1)[1] if "@" in email else ""
    if dom in auth_migration.from_domains():
        return "Invalid email or password. If you are new to Spectrum, request access with your Spectrum email."
    return "Invalid email or password"


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, request: Request):
    ip = _client_ip(request)
    ua = _user_agent(request)
    email = auth_migration.normalize_login_id(payload.email)       # an email, or a bare Cox ID
    rate_limit.hit("login.ip", ip)
    if not auth_migration.valid_email(email):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    rate_limit.hit("login.email", email)
    # an old Cox ID that already moved: point the person to their Spectrum account (the address itself is not shown to someone who has only typed the Cox ID)
    _moved = auth_migration.moved_to(email)
    if _moved:
        # only someone who knows the password this Cox ID had (or the one it has now) is told it moved; to everyone else it is an unknown sign-in
        if payload.password and auth_migration.proves_old_account(email, _moved, payload.password):
            _audit_safe(email, "LOGIN_MOVED_ACCOUNT", ip=ip, ua=ua, details=f"to={_moved}")
            raise HTTPException(403, "This Cox ID has moved to your Spectrum account. Sign in with your Spectrum email.")
        if not payload.password:
            _burn_password_check("x")
        _audit_safe(email, "LOGIN_NO_SUCH_USER", ip=ip, ua=ua, details="moved id, password not proven")
        _unknown_failed(email)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_invalid_credentials(email), headers=_retry_headers(rate_limit.retry_after("login.unknown", email)))

    # ---- Path A: password supplied -> DB-backed verification
    if payload.password:
        # live only: if the accounts database is unreachable, say so plainly instead of a generic failure
        if os.environ.get("SO_DEMO") != "1" and os.environ.get("COX_EH_DEMO") != "1":
            try:
                auth_db.get_pool()
            except Exception:  # noqa: BLE001
                logging.getLogger("cox_eh.auth").exception("accounts database unreachable")
                raise HTTPException(503, "Sign-in is unavailable: this server cannot reach the accounts database. "
                                         "An administrator can run 'bin/so doctor <email>' on the server to see why.")
        # Check lockout BEFORE attempting verify so attackers can't bypass it. The answer is the same generic 401 as a wrong password, with a Retry-After header
        # (a client can back off); an email with no account that has been tried 5 times in 15 minutes gets exactly the same answer, so a lock does not give an account away.
        if auth_db.is_locked_out(email):
            auth_db.audit(email, "LOGIN_BLOCKED", ip=ip, ua=ua,
                          details="account locked")
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_invalid_credentials(email), headers=_retry_headers(_lock_seconds(email)))
        _wait = rate_limit.retry_after("login.unknown", email) if not auth_db.get_user_by_email(email) else 0
        if _wait:
            _burn_password_check(payload.password)
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_invalid_credentials(email), headers=_retry_headers(_wait))

        user = resolve_user_with_password(email, payload.password)
        _row = auth_db.get_user_by_email(email) if not user else None
        if _row and (_row["status"] or "").strip().lower() == "active" and not auth_db.has_usable_password(_row):
            auth_db.audit(email, "LOGIN_ACTIVATION_PENDING", ip=ip, ua=ua)
            raise HTTPException(403,
                "Your account was migrated to password sign-in. Use the activation "
                "link from your administrator to set a password.")
        if not user:
            # Could be: no user, wrong password, status != active. Every one of those answers the same 401 (same status, same body, similar
            # time) unless the person proved they know the password: only then is a pending or disabled account explained.
            row = auth_db.get_user_by_email(email)
            if row:
                known = auth_db.verify_password(payload.password, row.get("password_hash") or "")
                st = (row["status"] or "").strip().lower()
                if known and st == "pending":
                    auth_db.audit(email, "LOGIN_PENDING", ip=ip, ua=ua)
                    raise HTTPException(403, "Your account is awaiting admin approval. You will be notified once activated.")
                if known and st == "disabled":
                    auth_db.audit(email, "LOGIN_DISABLED", ip=ip, ua=ua)
                    raise HTTPException(403, "Your account has been disabled.")
                if st == "active" or not known:
                    auth_db.record_login_failure(email, ip, ua, "bad_password")
            else:
                q = access_requests.pending_for(email)             # a request queued in Spectrum's own store: explained only to someone who knows its password
                if q and auth_db.verify_password(payload.password, q.get("password_hash") or ""):
                    _audit_safe(email, "LOGIN_PENDING", ip=ip, ua=ua, details="queued")
                    raise HTTPException(403, "Your account is awaiting admin approval. You will be notified once activated.")
                if not q:
                    _burn_password_check(payload.password)
                _unknown_failed(email)
                _audit_safe(None, "LOGIN_NO_SUCH_USER", ip=ip, ua=ua, details=email)
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_invalid_credentials(email))

        # Right password on an account that is due to move to its Spectrum email: no session yet,
        # a single-use ticket for the move instead
        _row = auth_db.get_user_by_email(email)
        if auth_migration.needs_migration(_row):
            auth_db.audit(email, "MIGRATION_REQUIRED", ip=ip, ua=ua)
            raise HTTPException(409, auth_migration.move_offer(email, user.get("name") or ""))

        # Success
        auth_db.record_login_success(email, ip=ip, ua=ua)
        auth_migration.complete_pending(email)                  # a Spectrum-data move that could not finish earlier finishes now (never fails the sign-in)

        # auth-rotation-v1: enforce password rotation policy. If a user's
        # last_password_change is older than COX_EH_PASSWORD_MAX_AGE_DAYS
        # (default 90), mark must_change_password=True so the frontend
        # redirects to /change-password. We ALSO respect any existing
        # must_change_password=Y flag set by an admin.
        try:
            max_age_days = int(os.environ.get("COX_EH_PASSWORD_MAX_AGE_DAYS", "90"))
        except ValueError:
            max_age_days = 90
        must_change = False
        if max_age_days > 0:
            row = auth_db.get_user_by_email(email)
            if row:
                if row.get("must_change_password") == "Y":
                    must_change = True
                else:
                    last_change = row.get("last_password_change")
                    if last_change is None:
                        # No baseline yet (pre-backfill safety) -- be permissive,
                        # the backfill should have set this. Don't force change
                        # here to avoid surprising users right after the bundle.
                        must_change = False
                    else:
                        try:
                            from datetime import datetime as _dt
                            now = _dt.now()
                            lc = last_change
                            # Strip tz if present so naive subtraction works
                            if hasattr(lc, "tzinfo") and lc.tzinfo is not None:
                                lc = lc.replace(tzinfo=None)
                            age_days = (now - lc).days
                            must_change = age_days >= max_age_days
                        except Exception:                                 # noqa: BLE001
                            # On any datetime weirdness, prefer NOT to force
                            # change rather than lock users out.
                            must_change = False
        user["must_change_password"] = must_change

        invalidate_user_cache(email)
        token = issue_token(user, method="password")
        # env-role-effective-v1: include env_roles so frontend can compute env-effective role
        # auth-rotation-v1: include must_change_password so frontend can redirect
        return LoginResponse(token=token, session_minutes=session_minutes(),
                             env_access=env_access_map({**user, "auth": "password"}), **{
            k: v for k, v in user.items()
            if k in ("email", "name", "role", "permissions", "env_roles", "must_change_password")
        })

    # ---- Path B: no password -> legacy YAML flow (if enabled)
    if not _legacy_enabled():
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Password is required. Email-only login has been retired.",
        )

    # auth-hardening-v2: an email that has a DB account must use its
    # password - email-only login can never impersonate a real account.
    try:
        existing = auth_db.get_user_by_email(email)
    except Exception:                                         # noqa: BLE001
        existing = None
    if existing:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Password is required for this account.")
    user = resolve_user(email)
    if not user:
        auth_db.audit(None, "LEGACY_LOGIN_DENIED", ip=ip, ua=ua, details=email)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=("Access denied. Your email is not authorized to use the "
                    "Resiliency Framework Studio."),
        )
    capped = _cap_role(user["role"], legacy_max_role())
    user = {**user, "role": capped, "permissions": permissions_for(capped)}
    auth_db.audit(email, "LEGACY_LOGIN_OK", ip=ip, ua=ua, details=f"role={capped}")
    token = issue_token(user, method="legacy")
    return LoginResponse(token=token, legacy=True, session_minutes=session_minutes(),
                         env_access=env_access_map({**user, "auth": "legacy"}), **user)


# ---------------------------------------------------------------- move to Spectrum email
class MigrateRequest(BaseModel):
    ticket: str
    new_email: str
    new_password: str


_START: Dict[str, list] = {}


@router.post("/migrate-start")
def migrate_start(request: Request, user=Depends(current_identity)):
    """A signed-in account that is due to move (a session opened before the move was switched on) asks for its move step: the same single-use
    ticket a Cox-ID sign-in gets. Needs the current session; at most 10 a minute per person; audited."""
    import time as _t
    rate_limit.hit("migrate_start.ip", _client_ip(request))
    now = _t.time()
    hits = [t for t in _START.get(user["email"], []) if now - t < 60]
    if len(hits) >= 10:
        raise HTTPException(429, "Too many tries. Wait a minute and try again.")
    _START[user["email"]] = hits + [now]
    row = auth_db.get_user_by_email(user["email"])
    if not auth_migration.needs_migration(row):
        raise HTTPException(409, "There is nothing to move for this account.")
    _audit_safe(user["email"], "MIGRATION_STARTED", ip=_client_ip(request), ua=_user_agent(request), details=auth_migration.migration_reason(row))
    return auth_migration.move_offer(user["email"], (row or {}).get("display_name") or user.get("name") or "")


@router.post("/migrate", response_model=LoginResponse)
def migrate(payload: MigrateRequest, request: Request):
    """Finish the move started by a Cox-ID sign-in: rename the account to the Spectrum email, set the new
    password, move the person's Spectrum data, and sign them in."""
    ip, ua = _client_ip(request), _user_agent(request)
    rate_limit.hit("migrate.ip", ip)
    try:
        claims = auth_migration.read_ticket(payload.ticket)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    old = claims["sub"]
    rate_limit.hit("migrate.who", old)
    new = (payload.new_email or "").strip().lower()
    problem = auth_migration.check_new_email(new, old)
    if problem:
        raise HTTPException(400, problem)
    strength = auth_db.validate_password_strength(payload.new_password, new, "")
    if not strength.get("ok"):
        raise HTTPException(400, "; ".join(strength.get("issues") or ["Choose a stronger password"]))
    row = auth_db.get_user_by_email(old)
    if not row or row.get("status") != "active" or not auth_migration.needs_migration(row):
        raise HTTPException(400, "There is nothing to move for this account. Sign in again.")
    ref = uuid.uuid4().hex[:8]
    if auth_constraint.blocks(new):                         # the accounts table would refuse this email: say so before touching anything
        _audit_safe(old, "MIGRATION_BLOCKED", ip=ip, ua=ua, details="APP_USERS_EMAIL_CHK")
        raise HTTPException(503, detail={"message": f"{auth_constraint.MESSAGE} Reference {ref}. Nothing was changed; your Cox ID still works.", "code": "ORA-02290", "ref": ref})
    hashed = auth_db.hash_password(payload.new_password)
    if auth_migration.requires_approval():                  # SO_MOVE_REQUIRES_APPROVAL=1: nothing moves until an administrator confirms the Spectrum email is theirs
        auth_migration.queue_move_request(old, new, hashed, ip)
        _audit_safe(old, "MOVE_REQUESTED", ip=ip, ua=ua, details=f"to={new} ref={ref}")
        raise HTTPException(409, detail={"message": "Your request to move to this Spectrum email was sent to an administrator. Nothing was changed; keep signing in with your Cox ID "
                                                    f"until it is approved. Reference {ref}.", "code": "MOVE_PENDING_APPROVAL", "ref": ref})
    try:
        res = auth_migration.perform_move(old, new, hashed, ip=ip)       # durable marker -> one Oracle transaction -> the Spectrum data (retryable)
    except auth_rename.MoveRaced as exc:
        log.warning("account move raced old=%s ref=%s", old, ref)
        raise HTTPException(409, detail={"message": f"{exc} Reference {ref}.", "code": "MOVE_RACED", "ref": ref})
    except auth_rename.MigrationBlocked as exc:             # a layout of the accounts tables the application will not rename safely: nothing was changed
        log.warning("account move blocked old=%s ref=%s: %s", old, ref, exc)
        _audit_safe(old, "MIGRATION_BLOCKED", ip=ip, ua=ua, details=f"layout ref={ref}")
        raise HTTPException(503, detail={"message": f"{exc} Reference {ref}. Your Cox ID still works.", "code": "MIGRATION_BLOCKED", "ref": ref})
    except Exception as exc:                                # noqa: BLE001
        log.exception("account move failed old=%s ref=%s", old, ref)
        code = access_requests.ora_code(exc)
        _audit_safe(old, "MIGRATION_FAILED", ip=ip, ua=ua, details=f"{code or type(exc).__name__} ref={ref}")
        why = (auth_constraint.MESSAGE if auth_constraint.is_email_check_error(exc)
               else "Other tables still point at this account and the database refused to re-point them (ORA-02292). An administrator can run bin/so doctor to see which." if code == "ORA-02292"
               else f"The accounts database refused the change{f' ({code})' if code else ''}.")
        raise HTTPException(503, detail={"message": f"{why} Reference {ref}. Nothing was changed; your Cox ID still works.", "code": code, "ref": ref})
    if not res.get("ok"):
        if auth_db.get_user_by_email(new):                  # a second request got there first
            raise HTTPException(409, detail={"message": f"This account just moved. Sign in with your Spectrum email. Reference {ref}.", "code": "MOVE_RACED", "ref": ref})
        raise HTTPException(409, "The account could not be moved. Ask an administrator.")
    try:
        auth_migration.spend_ticket(claims)                 # only after the accounts database accepted the move
    except Exception:                                       # noqa: BLE001
        log.warning("could not mark the move ticket as used (it expires in %d minutes)", auth_migration.TICKET_MIN)
    if not res.get("data_ok"):                              # the account moved; the Spectrum data follows at the next sign-in (or bin/so move-repair)
        _audit_safe(new, "MIGRATION_DATA_PENDING", ip=ip, ua=ua, details=f"from={old}")
    # everything after the Oracle commit is best-effort: a failure to write an audit row never turns a successful move into an error
    _audit_safe(new, "ACCOUNT_MIGRATED", ip=ip, ua=ua, details=f"from={old}")
    _audit_safe(old, "ACCOUNT_MOVED_TO", ip=ip, ua=ua, details=f"to={new}")
    _audit_safe(new, "MOVE_UNVERIFIED_EMAIL", ip=ip, ua=ua, details=f"from={old}: the move does not prove the person owns {new}; see Admin > Users > Recent moves")
    try:
        store.audit("auth", "ACCOUNT_MIGRATED", actor=new, object_type="user", object_id=new,
                    detail={"from": old, "moved": res.get("moved") or {}, "data_pending": not res.get("data_ok")})
        store.audit("auth", "MOVE_UNVERIFIED_EMAIL", actor=new, object_type="user", object_id=new, outcome="REVIEW", detail={"from": old, "ip": ip})
    except Exception:                                       # noqa: BLE001
        log.warning("spectrum audit write failed after the move")
    invalidate_user_cache(old)
    invalidate_user_cache(new)
    user = resolve_user_with_password(new, payload.new_password)
    if not user:
        raise HTTPException(500, "The account moved, but signing in failed. Sign in with your Spectrum email.")
    try:
        auth_db.record_login_success(new, ip=ip, ua=ua)
    except Exception:                                       # noqa: BLE001
        log.warning("login success could not be recorded after the move")
    user["must_change_password"] = False
    token = issue_token(user, method="password")
    return LoginResponse(token=token, session_minutes=session_minutes(), env_access=env_access_map({**user, "auth": "password"}),
                         data_pending=(not res.get("data_ok")) or None, **{
        k: v for k, v in user.items() if k in ("email", "name", "role", "permissions", "env_roles", "must_change_password")})


# ---------------------------------------------------------------- signup
SIGNUP_MESSAGE = ("Registration submitted. If this email is not already registered, an administrator will review the request and activate the account; "
                  "you will be told when it is approved.")


@router.post("/signup")
def signup(payload: SignupRequest, request: Request):
    ip = _client_ip(request)
    ua = _user_agent(request)
    email = payload.email.lower()
    rate_limit.hit("signup.ip", ip)
    rate_limit.hit("signup.email", email)

    dom = email.split("@", 1)[1] if email.count("@") == 1 else ""
    if dom in auth_migration.from_domains():
        raise HTTPException(400, "Cox IDs are being retired. Use your Spectrum email ("
                            + ", ".join("@" + d for d in auth_migration.spectrum_domains()) + ") to request access. If you already had access, sign in with your Cox ID once to move your account.")
    if not auth_db.validate_email(email) or dom not in auth_migration.signup_domains():
        raise HTTPException(400, "Use your corporate email address ("
                            + ", ".join("@" + d for d in auth_migration.signup_domains()) + ").")
    uniform = {"ok": True, "message": SIGNUP_MESSAGE}               # the SAME body and status whether the address is new, already registered, queued or turned down
    ref = uuid.uuid4().hex[:8]
    # everything that does not depend on whether the address exists is checked first, and the password is always hashed, so the answer and the time
    # are the same for an existing and a new address
    if payload.password != payload.confirm_password:
        raise HTTPException(400, "Passwords do not match.")
    check = auth_db.validate_password_strength(
        payload.password, email=email, display_name=payload.display_name or "")
    if not check["ok"]:
        raise HTTPException(400, {"message": "Password too weak",
                                  "issues": check["issues"],
                                  "suggestions": check["suggestions"],
                                  "score": check["score"]})
    hashed = auth_db.hash_password(payload.password)
    exists, probe_err = False, None
    try:
        exists = auth_db.email_exists(email)
    except Exception as exc:                                   # noqa: BLE001 - the accounts database cannot answer: the request is queued below
        probe_err = exc
        log.exception("signup: accounts database could not be read ref=%s", ref)
    if exists or access_requests.pending_for(email):
        _audit_safe(None, "SIGNUP_DUPLICATE", ip=ip, ua=ua, details=email)
        return uniform
    name = payload.display_name or email.split("@")[0]
    err = probe_err
    if err is None:
        try:
            auth_db.create_pending_user(email, display_name=name, password_hash=hashed)
        except Exception as exc:                               # noqa: BLE001
            err = exc
            log.exception("signup: could not insert the pending account ref=%s", ref)
    if err is None:
        _audit_safe(email, "SIGNUP", ip=ip, ua=ua)
        return uniform
    # The accounts database refused (or could not be reached). The request must still reach an administrator: keep it in Spectrum's own store.
    code = access_requests.ora_code(err)
    why_not = access_requests.refuse_reason(email)              # a cap on the local queue and on re-asking after a rejection
    if why_not == "recently-decided":
        return uniform                                          # same answer: no way to probe
    if why_not:
        raise HTTPException(503, detail={"message": f"Too many requests are waiting for an administrator right now. Try again later. Reference {ref}.", "ref": ref})
    try:
        access_requests.queue(email, name, hashed, code)
        store.audit("auth", "ACCESS_REQUEST_QUEUED", actor=email, object_type="user", object_id=email, detail={"ref": ref, "oracle": code or type(err).__name__})
    except Exception:                                          # noqa: BLE001
        log.exception("signup: could not queue the request locally either ref=%s", ref)
        raise HTTPException(503, detail={"message": f"We could not record your request{f' ({code})' if code else ''}. Reference {ref}. An administrator can find the details "
                                                    "in the server log, or run 'bin/so doctor' on the server.", "code": code, "ref": ref})
    log.warning("signup: request for %s queued in the Spectrum store because the accounts database refused it (%s) ref=%s", email, code or type(err).__name__, ref)
    return uniform


def _audit_safe(email, action, **kw) -> None:
    """The audit log lives in the accounts database too: a failure to write it must never fail the request."""
    try:
        auth_db.audit(email, action, **kw)
    except Exception:                                          # noqa: BLE001
        log.warning("audit write failed (%s)", action)


# ---------------------------------------------------------------- renew
RENEW_WINDOW_S = 15 * 60


@router.post("/renew")
def renew(user=Depends(current_identity)):
    """One click renews the session, but only in its last 15 minutes (the page shows the timer only then). The same person, a fresh token and a new clock."""
    import time as _t
    left = float(user.get("exp") or 0) - _t.time()
    if left > RENEW_WINDOW_S:
        raise HTTPException(409, "Your session has more than 15 minutes left; it can be renewed in its last 15 minutes.")
    if left <= 0:
        raise HTTPException(401, "Your session has ended - please sign in again.")
    auth_db.audit(user["email"], "SESSION_RENEWED")
    return {"ok": True, "token": issue_token(user, method=user.get("amr") or "password")}


# ---------------------------------------------------------------- me
def server_utc_offset_min() -> int:
    """Minutes east of UTC for the clock the database timestamps are written in (LAST_UPD_DTTM and the like carry no zone). The page needs it to say
    "5m ago" correctly for someone in another time zone: read as the browser's own time, a save made minutes ago showed as about 10 hours old in India.
    SO_DB_UTC_OFFSET_MIN overrides it when the database clock is not this server's clock."""
    import os as _os
    import time as _time
    raw = (_os.environ.get("SO_DB_UTC_OFFSET_MIN") or "").strip()
    if raw.lstrip("+-").isdigit():
        return max(-14 * 60, min(int(raw), 14 * 60))
    lt = _time.localtime()
    return int((lt.tm_gmtoff or 0) // 60)


@router.get("/me")
def me(user=Depends(current_identity)):
    """Fresh identity + per-env access map (auth-refresh-v2)."""
    out = {
        "email": user["email"],
        "name": user.get("name"),
        "role": user.get("role"),
        "env_roles": user.get("env_roles"),
        "permissions": user.get("permissions", []),
        "env_access": env_access_map(user),
        "auth": user.get("auth"),
        "legacy": user.get("auth") == "legacy",
        "session_expires_at": user.get("exp"),
        "session_minutes": session_minutes(),
        "source": "legacy" if user.get("auth") == "legacy" else "db",
        "server_utc_offset_min": server_utc_offset_min(),
    }
    if user.get("auth") != "legacy":
        auth_migration.complete_pending(user["email"])         # a Spectrum-data move that could not finish earlier finishes now (cheap when there is none)
        try:
            row = auth_db.get_user_by_email(user["email"])
        except Exception:                                     # noqa: BLE001
            row = None
        if row:
            out["must_change_password"] = row.get("must_change_password") == "Y"
            out["status"] = row.get("status")
            out["needs_migration"] = auth_migration.needs_migration(row)
    return out


@router.post("/logout")
def logout(request: Request):
    """Idempotent: signing out when there is no (or an expired) session is a success, not an error. The session itself is revoked by the security middleware."""
    try:
        who = current_identity(request, request.headers.get("authorization"))
    except HTTPException:
        who = None
    if who:
        _audit_safe(who["email"], "LOGOUT", ip=_client_ip(request), ua=_user_agent(request))
    return {"ok": True}


# ---------------------------------------------------------------- change password
@router.post("/change-password")
def change_password(payload: ChangePasswordRequest, request: Request,
                    user=Depends(current_identity)):
    ip = _client_ip(request)
    ua = _user_agent(request)
    email = user["email"]

    db_row = auth_db.get_user_by_email(email)
    if not db_row:
        raise HTTPException(400,
            "Your account is not yet in the new auth system. Sign up first, "
            "then an admin can approve the new account.")

    if not auth_db.verify_password(payload.current_password, db_row["password_hash"]):
        auth_db.audit(email, "PASSWORD_CHANGE_BAD_CURRENT", ip=ip, ua=ua)
        raise HTTPException(400, "Current password is incorrect.")

    if payload.new_password != payload.confirm_password:
        raise HTTPException(400, "New password and confirmation do not match.")

    check = auth_db.validate_password_strength(
        payload.new_password, email=email,
        display_name=db_row.get("display_name") or "")
    if not check["ok"]:
        raise HTTPException(400, {"message": "Password too weak",
                                  "issues": check["issues"],
                                  "suggestions": check["suggestions"],
                                  "score": check["score"]})

    hashed = auth_db.hash_password(payload.new_password)
    auth_db.update_password(email, hashed, clear_must_change=True)
    invalidate_user_cache(email)
    auth_db.audit(email, "PASSWORD_CHANGED", ip=ip, ua=ua)
    # Old tokens are now invalid (issued before last_password_change); hand
    # the caller a fresh one so they stay signed in on this device.
    fresh = resolve_user_with_password(email, payload.new_password)
    return {"ok": True, "token": issue_token(fresh, method="password") if fresh else None}


# ---------------------------------------------------------------- forgot password
@router.post("/forgot-password")
def forgot_password(payload: ForgotPasswordRequest, request: Request):
    """
    Always returns the same generic message regardless of whether the email
    exists -- prevents account enumeration.

    If the email DOES exist and is active, a reset record is queued and an
    admin can issue the actual reset link via /admin/users/{email}/reset-link.
    """
    ip = _client_ip(request)
    ua = _user_agent(request)
    email = payload.email.lower()

    if auth_db.validate_email(email):
        row = auth_db.get_user_by_email(email)
        if row and row["status"] == "active":
            auth_db.audit(email, "RESET_REQUESTED", ip=ip, ua=ua)
        else:
            auth_db.audit(None, "RESET_REQUEST_UNKNOWN", ip=ip, ua=ua,
                          details=email)

    return {"ok": True, "message":
            "If your account exists, an administrator has been notified and "
            "will share a reset link with you."}


# ---------------------------------------------------------------- reset password
@router.post("/reset-password")
def reset_password(payload: ResetPasswordRequest, request: Request):
    ip = _client_ip(request)
    ua = _user_agent(request)

    if payload.new_password != payload.confirm_password:
        raise HTTPException(400, "Passwords do not match.")

    email = auth_db.consume_reset_token(payload.token)
    if not email:
        auth_db.audit(None, "RESET_BAD_TOKEN", ip=ip, ua=ua)
        raise HTTPException(400, "Reset link is invalid or has expired.")

    db_row = auth_db.get_user_by_email(email)
    if not db_row or db_row["status"] == "disabled":
        raise HTTPException(400, "Account is not active.")

    check = auth_db.validate_password_strength(
        payload.new_password, email=email,
        display_name=db_row.get("display_name") or "")
    if not check["ok"]:
        raise HTTPException(400, {"message": "Password too weak",
                                  "issues": check["issues"],
                                  "suggestions": check["suggestions"],
                                  "score": check["score"]})

    hashed = auth_db.hash_password(payload.new_password)
    auth_db.update_password(email, hashed, clear_must_change=True)
    invalidate_user_cache(email)
    auth_db.audit(email, "PASSWORD_RESET_VIA_TOKEN", ip=ip, ua=ua)
    return {"ok": True, "email": email}


# ---------------------------------------------------------------- strength meter
@router.post("/password-strength")
def password_strength(payload: PasswordStrengthRequest, request: Request):
    """Server-side echo for the real-time strength meter.

    Public endpoint -- no auth required since users hit it during signup
    before they have a token. Limited per client address (rate_limit.py).
    """
    rate_limit.hit("strength.ip", _client_ip(request))
    return auth_db.validate_password_strength(
        payload.password,
        email=payload.email or "",
        display_name=payload.display_name or "",
    )


# =============================================================================
# eh-auth-self-reset-v1: user-driven password reset without admin mediation
# =============================================================================
from pydantic import BaseModel as _SelfResetBaseModel


class SelfResetPasswordRequest(_SelfResetBaseModel):
    """Request body for self-service password reset."""
    email: str
    new_password: str
    confirm_password: str


@router.post("/self-reset-password")
def self_reset_password(payload: SelfResetPasswordRequest, request: Request):
    """
    eh-auth-self-reset-v1

    User-driven password reset. Trust model: corp network access is sufficient
    for identity verification. This is a deliberate design choice for internal
    tooling with no email or SMS gateway available.

    - Requires: email + new_password + confirm_password (JSON body)
    - No auth header required (this is a reset flow)
    - Always audit logs the attempt (regardless of outcome)
    - Returns generic message on unknown/disabled account (no enumeration)
    """
    ip = _client_ip(request)
    ua = _user_agent(request)
    email = payload.email.lower().strip()

    # auth-hardening-v2: this flow lets anyone who knows an email set that
    # account's password (account takeover). Off unless explicitly enabled.
    if os.environ.get("COX_EH_SELF_RESET", "0").strip().lower() not in ("1", "true", "yes", "on"):
        auth_db.audit(None, "SELF_RESET_BLOCKED", ip=ip, ua=ua, details=email)
        raise HTTPException(403,
            "Self-service reset is disabled. Use 'Forgot password' to notify an "
            "administrator, who will send you a secure one-time reset link.")

    # Same passwords match check
    if payload.new_password != payload.confirm_password:
        raise HTTPException(400, "Passwords do not match.")

    if not auth_db.validate_email(email):
        auth_db.audit(None, "SELF_RESET_INVALID_EMAIL", ip=ip, ua=ua,
                      details=email)
        # Same generic response as forgot-password to avoid enumeration
        return {"ok": True, "message":
                "If an account exists for that email, its password was updated."}

    db_row = auth_db.get_user_by_email(email)
    if not db_row or db_row["status"] != "active":
        # Don't reveal whether account exists or is disabled
        auth_db.audit(None, "SELF_RESET_UNKNOWN_OR_DISABLED", ip=ip, ua=ua,
                      details=email)
        return {"ok": True, "message":
                "If an account exists for that email, its password was updated."}

    # Password strength check (same as token-based reset)
    check = auth_db.validate_password_strength(
        payload.new_password,
        email=email,
        display_name=db_row.get("display_name") or "",
    )
    if not check["ok"]:
        raise HTTPException(400, {"message": "Password too weak",
                                  "issues": check["issues"],
                                  "suggestions": check["suggestions"],
                                  "score": check["score"]})

    hashed = auth_db.hash_password(payload.new_password)
    auth_db.update_password(email, hashed, clear_must_change=True)
    auth_db.audit(email, "PASSWORD_RESET_SELF", ip=ip, ua=ua)

    return {"ok": True, "email": email,
            "message": "Password updated successfully. You can now sign in."}
