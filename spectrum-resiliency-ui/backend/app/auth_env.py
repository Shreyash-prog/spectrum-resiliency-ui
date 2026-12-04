# SENTINEL: EH_SAVE_TO_DEV_V1
"""
Env-scoped role gate for the BI Resiliency Framework.

Reads `ROLE` (top-level) and `ENV_ROLES` (per-env CSV) from a user record and
decides whether the user may perform an action in a given environment.

ENV_ROLES format examples (verbatim from CHARTER.APP_USERS.ENV_ROLES):
    "DEV:EDITOR,QA:VIEWER,PROD:VIEWER"
    "DEV:ADMIN,QA:ADMIN,PROD:ADMIN"
    ""                                   (empty - no per-env roles)
    None                                 (NULL in DB)

Rules:
    - If user.ROLE == 'admin' (top-level), the user is a GLOBAL SUPERUSER.
      Returns True for any env, any allowed-set.
    - Otherwise the user's role in the requested env is looked up in ENV_ROLES.
      If that role is in `allowed`, return True. Else False.
    - Missing env in ENV_ROLES (or empty/None ENV_ROLES) => False.
    - Case is normalised: 'editor'/'EDITOR' both match.
"""
from typing import Optional, Set, Mapping, Any


def _parse_env_roles(raw: Optional[str]) -> dict:
    """'DEV:EDITOR,QA:VIEWER,PROD:VIEWER' -> {'DEV': 'EDITOR', ...}. Robust to junk."""
    out: dict = {}
    if not raw:
        return out
    for chunk in str(raw).split(","):
        chunk = chunk.strip()
        if not chunk or ":" not in chunk:
            continue
        env, role = chunk.split(":", 1)
        env = env.strip().upper()
        role = role.strip().upper()
        if env and role:
            out[env] = role
    return out


def has_env_role(user: Mapping[str, Any], env: str, allowed: Set[str]) -> bool:
    """True if `user`'s effective role in `env` is in `allowed`.

    auth-hardening-v2: delegates to app.auth.role_for_env so every gate in
    the app (routers, services, UI) applies the same rules. The user dict
    produced by current_user/current_identity carries fresh role/env_roles.
    """
    if user is None:
        return False
    from .auth import role_for_env
    u = dict(user) if isinstance(user, Mapping) else {
        "role": getattr(user, "role", None), "env_roles": getattr(user, "env_roles", None)}
    u.setdefault("role", u.get("ROLE"))
    u.setdefault("env_roles", u.get("ENV_ROLES"))
    eff = role_for_env(u, env)
    return bool(eff) and eff in {a.upper() for a in allowed}


__all__ = ["has_env_role"]
