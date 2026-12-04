"""
Authentication + authorization.

auth-hardening-v2 (this revision) fixes several access-control flaws of the
previous implementation while keeping every public function name so the
routers keep working:

* Every request re-reads the user's status / role / env_roles from
  CHARTER.APP_USERS (20s cache). Disabling, demoting or re-scoping a user
  takes effect immediately instead of when their JWT expires.
* Tokens issued before the user's last password change are rejected.
* The environment a request acts on comes from the X-EH-Env header and the
  user must hold a role in it (``current_user``); write/admin permissions
  are judged by the role *in that env* (``require_permission``).
* Email-only ("legacy") logins are capped at COX_EH_LEGACY_MAX_ROLE
  (default VIEWER) and can never borrow the role of a DB-backed account.
* The JWT secret comes from COX_EH_JWT_SECRET when set; session length is
  6 hours by default (session.timeout_minutes / COX_EH_SESSION_MINUTES).
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import jwt
from fastapi import Depends, Header, HTTPException, Request, status

from .config import settings

log = logging.getLogger("cox_eh.auth")

ROLE_RANK = {"VIEWER": 1, "EDITOR": 2, "ADMIN": 3}
_PLACEHOLDER_SECRETS = {"", "CHANGE_ME", "CHANGE_ME_IN_PRODUCTION_USE_LONG_RANDOM_STRING",
                        "change-me-to-a-long-random-string"}


# --------------------------------------------------------------- session config

def session_minutes() -> int:
    raw = os.environ.get("COX_EH_SESSION_MINUTES") or settings.session.get("timeout_minutes", 360)
    try:
        return max(5, int(raw))
    except (TypeError, ValueError):
        return 360


def _secret() -> str:
    secret = os.environ.get("COX_EH_JWT_SECRET") or settings.session.get("jwt_secret", "")
    if secret in _PLACEHOLDER_SECRETS:
        if os.environ.get("COX_EH_DEMO") != "1":
            log.warning("JWT secret is a placeholder - set COX_EH_JWT_SECRET to a long random value")
        secret = secret or "CHANGE_ME"
    return secret


def _algorithm() -> str:
    return settings.session.get("jwt_algorithm", "HS256")


def legacy_max_role() -> str:
    role = os.environ.get("COX_EH_LEGACY_MAX_ROLE", "VIEWER").strip().upper()
    return role if role in ROLE_RANK else "VIEWER"


def _cap_role(role: str, cap: str) -> str:
    role = (role or "VIEWER").upper()
    return role if ROLE_RANK.get(role, 1) <= ROLE_RANK[cap] else cap


def permissions_for(role: str):
    return list(settings.access_control.get("permissions", {}).get((role or "").upper(), []))


# --------------------------------------------------------------- email resolution

def _normalize(email: str) -> str:
    return (email or "").strip().lower()


def allowed_domains():
    doms = [d.lower() for d in settings.access_control.get("allowed_domains", []) or []]
    return doms or ["cox.com"]


def resolve_user(email: str) -> Optional[Dict[str, Any]]:
    """Legacy YAML resolution: returns {email,name,role,permissions} or None."""
    ac = settings.access_control
    target = _normalize(email)
    if not target:
        return None
    blocked = {_normalize(b) for b in ac.get("blocked_emails", [])}
    if target in blocked:
        return None
    for u in ac.get("users", []):
        if _normalize(u.get("email", "")) == target:
            role = u.get("role", ac.get("default_role", "VIEWER"))
            return {"email": target, "name": u.get("name", target.split("@")[0]),
                    "role": role, "permissions": permissions_for(role)}
    for domain in allowed_domains():
        if target.endswith("@" + domain):
            role = ac.get("default_role", "VIEWER")
            return {"email": target,
                    "name": target.split("@")[0].replace(".", " ").title(),
                    "role": role, "permissions": permissions_for(role)}
    return None


# --------------------------------------------------------------- JWT

def password_fingerprint(password_hash: Optional[str]) -> Optional[str]:
    """Short digest of the stored hash: changes whenever the password does."""
    if not password_hash:
        return None
    return hashlib.sha256(password_hash.encode()).hexdigest()[:16]


def issue_token(user: Dict[str, Any], method: str = "password") -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user["email"],
        "name": user.get("name", ""),
        "role": (user.get("role") or "VIEWER").upper(),
        "permissions": user.get("permissions", []),
        "amr": method,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=session_minutes())).timestamp()),
        "jti": uuid.uuid4().hex,
    }
    if user.get("pwfp"):
        payload["pwfp"] = user["pwfp"]
    return jwt.encode(payload, _secret(), algorithm=_algorithm())


def decode_token(token: str) -> Dict[str, Any]:
    """The claims of a SESSION token. Tokens made for another purpose (the single-use Cox-ID move ticket carries `purpose`) are not sessions:
    they are refused here, so a ticket can never be presented as a bearer token. The move reads its ticket with auth_migration.read_ticket."""
    claims = jwt.decode(token, _secret(), algorithms=[_algorithm()])
    if claims.get("purpose"):
        raise jwt.InvalidTokenError("not a session token")
    return claims


# --------------------------------------------------------------- fresh DB lookup

_CACHE: Dict[str, tuple] = {}
_CACHE_LOCK = threading.Lock()
_CACHE_TTL = 20.0
_DB_UNAVAILABLE = object()


def _db_user(email: str):
    """Fresh APP_USERS row (cached briefly). Returns the row, None when the
    user does not exist, or _DB_UNAVAILABLE when the auth DB can't be read."""
    key = _normalize(email)
    now = time.time()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit and now - hit[0] < _CACHE_TTL:
            return hit[1]
    try:
        from . import auth_db
        row = auth_db.get_user_by_email(key)
    except Exception as exc:                               # noqa: BLE001
        log.warning("auth DB lookup failed for %s: %s", key, exc)
        return _DB_UNAVAILABLE
    with _CACHE_LOCK:
        _CACHE[key] = (now, row)
    return row


def invalidate_user_cache(email: Optional[str] = None) -> None:
    with _CACHE_LOCK:
        if email:
            _CACHE.pop(_normalize(email), None)
        else:
            _CACHE.clear()


def _to_epoch(v) -> Optional[float]:
    if v is None:
        return None
    if isinstance(v, datetime):
        if v.tzinfo is None:
            return v.timestamp()        # naive DB timestamps are server-local
        return v.timestamp()
    return None


# --------------------------------------------------------------- env roles

def parse_env_roles(s: Optional[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for pair in str(s or "").split(","):
        if ":" not in pair:
            continue
        env, role = pair.split(":", 1)
        env, role = env.strip().upper(), role.strip().upper()
        if env and role in ROLE_RANK:
            out[env] = role
    return out


def role_for_env(user: Dict[str, Any], env: Optional[str]) -> str:
    """Effective role of `user` in `env` ('' = no access).

    * global ADMIN is a superuser in every env;
    * ENV_ROLES set -> only the listed envs, with the listed role;
    * ENV_ROLES empty -> the global role applies to every env.
    """
    role = (user.get("role") or "").upper()
    if role == "ADMIN" and user.get("auth") != "legacy":
        return "ADMIN"
    env_roles = parse_env_roles(user.get("env_roles"))
    if env_roles:
        return env_roles.get((env or "").upper(), "")
    return role if role in ROLE_RANK else ""


def env_access_map(user: Dict[str, Any]) -> Dict[str, str]:
    return {env: role_for_env(user, env) for env in settings.databases}


def assert_env_access(user: Dict[str, Any], env: Optional[str], min_role: str = "VIEWER") -> str:
    """Raise 403 unless `user` holds at least `min_role` in `env`."""
    from .database import get_current_env
    target = (env or get_current_env() or "").upper()
    if target and target not in settings.databases:
        raise HTTPException(400, detail=f"Unknown environment '{target}'")
    eff = role_for_env(user, target)
    if not eff:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            detail=f"You have no access to the {target} environment")
    if ROLE_RANK.get(eff, 0) < ROLE_RANK.get(min_role.upper(), 1):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            detail=f"Your role in {target} is {eff}; {min_role.upper()} or higher is required")
    return eff


# --------------------------------------------------------------- FastAPI dependencies

def _bearer(authorization: Optional[str]) -> str:
    parts = authorization.split(None, 1) if authorization else []
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")
    return parts[1].strip()


# While an account is due to move to its Spectrum email, only these calls work (they let the person see who they are, start the move, or leave).
_MOVE_OK = ("/auth/me", "/auth/logout", "/auth/migrate", "/auth/migrate-start", "/auth/password-strength", "/auth/renew")


def current_identity(request: Request, authorization: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    """Who is calling, with fresh role data - but no env check. A signed-in account that is due to move to its Spectrum email (a session
    opened before the move was switched on, or on another device) gets 428 MIGRATE_REQUIRED on every call except the few that start the move."""
    token = _bearer(authorization)
    try:
        payload = decode_token(token)
    except jwt.ExpiredSignatureError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Session expired - please sign in again")
    except jwt.InvalidTokenError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    email = payload["sub"]
    method = payload.get("amr")
    user: Dict[str, Any] = {
        "email": email,
        "name": payload.get("name", ""),
        "role": (payload.get("role") or "VIEWER").upper(),
        "env_roles": None,
        "auth": method or "password",
        "iat": payload.get("iat"),
        "exp": payload.get("exp"),
    }

    if method == "legacy":
        user["role"] = _cap_role(user["role"], legacy_max_role())
    else:
        row = _db_user(email)
        if row is _DB_UNAVAILABLE:
            # Auth DB down: trust the signed claims rather than locking every
            # user out, but never above EDITOR.
            user["role"] = _cap_role(user["role"], "EDITOR")
        elif row is None:
            if method is None:
                # Pre-upgrade token for a YAML-only user: treat as legacy.
                user["auth"] = "legacy"
                user["role"] = _cap_role(user["role"], legacy_max_role())
            else:
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Account no longer exists")
        else:
            if row.get("status") != "active":
                raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                                    detail=f"Account is {row.get('status')} - contact an administrator")
            # Tokens carry a fingerprint of the password hash; a password
            # change (or admin reset) makes every older token invalid without
            # comparing app-server and database clocks.
            fp = payload.get("pwfp")
            if fp is not None:
                if fp != password_fingerprint(row.get("password_hash")):
                    raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                                        detail="Your password was changed - please sign in again")
            else:
                changed = _to_epoch(row.get("last_password_change"))
                if changed and user["iat"] and user["iat"] + 5 < changed:
                    raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                                        detail="Your password was changed - please sign in again")
            user["role"] = (row.get("role") or "viewer").upper()
            user["env_roles"] = row.get("env_roles")
            user["name"] = row.get("display_name") or user["name"]
            from . import auth_migration
            why = auth_migration.migration_reason(row)
            if why:
                user["needs_migration"] = True
                path = request.url.path.rstrip("/")
                if not any(path.endswith(ok) for ok in _MOVE_OK):
                    raise HTTPException(428, detail={"code": "MIGRATE_REQUIRED", "message": "Move your account to your Spectrum email and set a new password to continue."})
    user["permissions"] = permissions_for(user["role"])
    return user


def current_user(request: Request,
                 user: Dict[str, Any] = Depends(current_identity)) -> Dict[str, Any]:
    """Authenticated user who holds a role in the request's environment.

    The env is the X-EH-Env header (or default). An explicit ``env`` query
    parameter is checked too, so endpoints that take one can't be used to
    read an environment the user has no role in.
    """
    from .database import get_current_env
    env = get_current_env()
    eff = assert_env_access(user, env)
    q_env = request.query_params.get("env")
    if q_env and q_env.upper() != env:
        assert_env_access(user, q_env)
    user = {**user, "env": env, "env_role": eff,
            "permissions": permissions_for(eff)}
    return user


def require_permission(perm: str):
    """Gate by a permission of the user's role *in the request's env*."""
    def checker(user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
        if perm not in user.get("permissions", []):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail=f"Your role in {user.get('env')} is {user.get('env_role')} - '{perm}' is not allowed",
            )
        return user
    return checker


def require_role(*roles):
    """Gate by the user's *global* role (fresh from the DB)."""
    accepted = {r.upper() for r in roles}

    def checker(user: Dict[str, Any] = Depends(current_identity)) -> Dict[str, Any]:
        # legacy (email-only) sessions are already capped in current_identity
        if user.get("role", "").upper() not in accepted:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail=f"Requires role in {sorted(accepted)} (you are {user.get('role')})",
            )
        return user
    return checker


# --------------------------------------------------------------- DB-backed login

def resolve_user_with_password(email: str, password: str) -> Optional[Dict[str, Any]]:
    from . import auth_db
    row = auth_db.get_user_by_email(email)
    if not row or (row["status"] or "").strip().lower() != "active":     # old rows may say 'ACTIVE'
        return None
    if not auth_db.verify_password(password, row["password_hash"]):
        return None
    role_upper = (row["role"] or "viewer").upper()
    return {
        "email": row["email"],
        "name": row["display_name"] or row["email"].split("@", 1)[0],
        "role": role_upper,
        "permissions": permissions_for(role_upper),
        "env_roles": row.get("env_roles"),
        "pwfp": password_fingerprint(row.get("password_hash")),
    }
