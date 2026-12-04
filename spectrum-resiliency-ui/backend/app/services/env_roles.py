"""
Per-env role control. env-roles-phase1

A user can have a different role in DEV vs QA vs PROD via the
ENV_ROLES column on CHARTER.APP_USERS, a CSV of ENV:ROLE pairs:

    'DEV:ADMIN,QA:EDITOR,PROD:VIEWER'

Resolution rules
----------------
  * ENV_ROLES NULL/empty → user inherits their global ROLE for every env
    (no behavior change — this is what every existing user has today).
  * ENV_ROLES populated → user can ONLY access envs LISTED in the map.
    Envs not listed are denied. The role specified per env determines
    what the user can do there.

Feature flag
------------
  COX_EH_ENV_ROLES=0 (default) → no enforcement at all.
  COX_EH_ENV_ROLES=1            → enforcement on.

Env detection for an inbound `?connection=` param
-------------------------------------------------
  1. databases.yaml entry for the connection has an `env:` field → use it.
  2. databases.yaml structure already groups connections under
     databases.{DEV|QA|PROD}.connections.{NAME} → use the section name.
  3. Substring match on the connection name (PROD/DEV/QA/UAT/...).
  4. Otherwise 'UNKNOWN'.

Usage in a router
-----------------
    from ..services.env_roles import require_env_role
    require_audit_role = require_env_role("ADMIN", "EDITOR", "VIEWER")

    @router.get("/something")
    def something(connection: Optional[str] = None,
                  user=Depends(require_audit_role)):
        ...
"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional

import yaml
from fastapi import Depends, HTTPException


import logging
log = logging.getLogger("cox_eh.env_roles")


# ---------------------------------------------------------------------------
# Feature flag
# ---------------------------------------------------------------------------
def _flag_enabled() -> bool:
    return os.getenv("COX_EH_ENV_ROLES", "0").strip().lower() in (
        "1", "true", "yes", "on",
    )


# ---------------------------------------------------------------------------
# Env detection from databases.yaml
# ---------------------------------------------------------------------------
KNOWN_ENVS = ("PROD", "PRODUCTION", "UAT", "STAGE", "STAGING",
              "QA", "TEST", "DEV", "DEVELOPMENT", "SANDBOX")

DATABASES_YAML_PATH = Path(
    os.getenv(
        "COX_EH_DATABASES_YAML",
        os.path.join(
            os.getenv("COX_EH_CONFIG_DIR", os.path.expanduser("~/cox-eh/config")),
            "databases.yaml",
        ),
    )
)


@lru_cache(maxsize=1)
def _load_yaml() -> dict:
    if not DATABASES_YAML_PATH.exists():
        log.warning("databases.yaml not found at %s", DATABASES_YAML_PATH)
        return {}
    try:
        with open(DATABASES_YAML_PATH, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except Exception as exc:                                  # noqa: BLE001
        log.warning("Failed to load %s: %s", DATABASES_YAML_PATH, exc)
        return {}


def _find_connection(conn_name: str) -> tuple[dict, Optional[str]]:
    """Return (cfg, env_section_name) for a connection.

    Looks under:
        databases.{ENV}.connections.{CONN}    ← preferred (Cox structure)
        connections.{CONN}                     ← flat fallback
        {CONN}                                 ← top-level fallback

    env_section_name is the {ENV} key when we find the conn under
    databases.{ENV}.connections — that section name is itself a useful
    env signal even if the conn has no explicit env: field.
    """
    if not conn_name:
        return {}, None
    data = _load_yaml()

    # Cox shape: databases.{ENV}.connections.{CONN}
    dbs = data.get("databases")
    if isinstance(dbs, dict):
        for env_key, env_block in dbs.items():
            if isinstance(env_block, dict):
                conns = env_block.get("connections") or {}
                if isinstance(conns, dict) and conn_name in conns:
                    cfg = conns[conn_name]
                    if isinstance(cfg, dict):
                        return cfg, str(env_key)

    # Flat shapes
    for key in ("connections", None):
        container = data if key is None else data.get(key)
        if isinstance(container, dict) and conn_name in container:
            cfg = container[conn_name]
            if isinstance(cfg, dict):
                return cfg, None

    return {}, None


def env_for_connection(conn_name: str) -> str:
    """Resolve the env label for a connection."""
    cfg, env_section = _find_connection(conn_name)
    # 1. Explicit env: field in yaml wins
    if cfg.get("env"):
        return str(cfg["env"]).upper().strip()
    # 2. databases.{ENV}.connections.{CONN} section name
    if env_section:
        section_up = env_section.upper().strip()
        if section_up in (e.upper() for e in KNOWN_ENVS):
            return section_up
    # 3. Substring match on connection name
    name = (conn_name or "").upper()
    for env in KNOWN_ENVS:
        if re.search(rf"(?:^|[_\-]){env}(?:[_\-]|$)", name):
            return env
    for env in KNOWN_ENVS:
        if env in name:
            return env
    return "UNKNOWN"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _attr_or_key(obj: Any, *names: str) -> Optional[str]:
    """Read either obj.NAME or obj['NAME'] — defensive over user-model shape."""
    if obj is None:
        return None
    for name in names:
        val = None
        if hasattr(obj, name):
            val = getattr(obj, name)
        elif isinstance(obj, dict) and name in obj:
            val = obj[name]
        if val is not None and str(val).strip():
            return str(val).strip()
    return None


def parse_env_roles(s: Optional[str]) -> Dict[str, str]:
    """Parse 'DEV:ADMIN,QA:EDITOR' → {'DEV': 'ADMIN', 'QA': 'EDITOR'}."""
    if not s:
        return {}
    out: Dict[str, str] = {}
    for pair in str(s).split(","):
        pair = pair.strip()
        if not pair or ":" not in pair:
            continue
        env, role = pair.split(":", 1)
        env = env.strip().upper()
        role = role.strip().upper()
        if env and role:
            out[env] = role
    return out


def effective_role(user: Any, env: Optional[str]) -> str:
    """Effective role of `user` in `env` ('' = denied). Delegates to
    app.auth.role_for_env (auth-hardening-v2) so all gates agree."""
    from ..auth import role_for_env
    u = user if isinstance(user, dict) else {
        "role": _attr_or_key(user, "role", "user_role"),
        "env_roles": _attr_or_key(user, "env_roles", "ENV_ROLES"),
    }
    return role_for_env(u, env)


# ---------------------------------------------------------------------------
# FastAPI dependency factory
# ---------------------------------------------------------------------------
def require_env_role(*allowed_roles: str):
    """Gate a request by the user's effective role in the env of the
    requested ``?connection=`` (or the request env when none is given).

    auth-hardening-v2: always enforced (the old COX_EH_ENV_ROLES flag left
    it off by default, and the token never carried env_roles anyway).
    """
    from ..auth import current_user
    allowed = {r.upper().strip() for r in allowed_roles}

    def _dep(connection: Optional[str] = None, user=Depends(current_user)):
        env = env_for_connection(connection) if connection else user.get("env")
        if env == "UNKNOWN":
            env = user.get("env")
        eff = effective_role(user, env)
        if eff not in allowed:
            raise HTTPException(
                status_code=403,
                detail=f"Access denied: your role for {env} is '{eff or '(none)'}'",
            )
        return user

    return _dep


# ---------------------------------------------------------------------------
# Manual cache reload (call after databases.yaml is edited)
# ---------------------------------------------------------------------------
def reload_yaml_cache() -> None:
    _load_yaml.cache_clear()
