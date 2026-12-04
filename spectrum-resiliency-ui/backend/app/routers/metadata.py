# env-access-fix-v1: env switch gated on effective_role, not manage_users
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from ..auth import (assert_env_access, current_identity, current_user,
                    require_permission, role_for_env)
from ..config import settings
from ..database import (get_current_env, list_connections, list_environments,
                        set_current_env, test_connection)
from ..services import oracle_metadata
from ..services.config_schema_introspector import introspect_config_schema, invalidate_cache as invalidate_schema_cache


router = APIRouter(prefix="/metadata", tags=["metadata"])


# --------------------------------------------------------------- config-driven UI

@router.get("/dropdowns")
def dropdowns(user=Depends(current_user)):
    return {
        "dropdowns":      settings.dropdowns,
        "defaults":       settings.defaults,
        "email_defaults": settings.email_defaults,
    }


@router.get("/rule-library")
def rule_library(user=Depends(current_user)):
    return {"rules": settings.validation_rules}


@router.get("/feature-toggles")
def feature_toggles(user=Depends(current_user)):
    return settings.feature_toggles


@router.post("/reload-config")
def reload_config(user=Depends(require_permission("manage_users"))):
    settings.reload()
    return {"status": "reloaded"}


# --------------------------------------------------------------- environments + connections

@router.get("/environments")
def environments(user=Depends(current_identity)):
    """All envs with their named connections + the caller's role in each.

    request-env-v1: `current` is the env this request resolved to (X-EH-Env
    header or default); envs the caller cannot use are flagged, not hidden,
    so the switcher can explain why.
    """
    envs = list_environments()
    for name, block in envs.items():
        role = role_for_env(user, name)
        block["my_role"] = role or None
        block["accessible"] = bool(role)
        if not role:
            for c in block.get("connections", []):
                c.pop("host", None); c.pop("service_name", None); c.pop("user", None)
    return {"environments": envs, "current": get_current_env(),
            "default": settings.default_db}


@router.get("/connections")
def connections(env: str | None = None, user=Depends(current_user)):
    """List connections registered for a specific env (defaults to current)."""
    return {"connections": list_connections(env)}




# ===========================================================================
# mdb-dropdown-v1: list metadata-capable connections for the Header dropdown
# ===========================================================================
@router.get("/metadata-connections")
def metadata_connections(env: str | None = None, user=Depends(current_user)):
    """List connections in `env` (or current env) that own a metadata table.
    Used by the Metadata DB dropdown in the Header to drive list/update/delete
    routing for the Update and Delete pages."""
    from ..database import (
        list_metadata_connections, metadata_table_for, get_current_env,
        _connections_of,
    )
    env_name = (env or get_current_env() or "").upper()
    try:
        conns_yaml = _connections_of(env_name)
    except Exception:                                         # noqa: BLE001
        conns_yaml = {}
    flagged = list_metadata_connections(env_name)
    primary = flagged[0] if flagged else None
    out = []
    for cn in flagged:
        mt = metadata_table_for(env_name, cn) or {}
        out.append({
            "name": cn,
            "label": (conns_yaml.get(cn, {}) or {}).get("label", cn),
            "schema": mt.get("schema"),
            "table": mt.get("table"),
            "is_primary": (cn == primary),
        })
    return {"env": env_name, "connections": out}

@router.post("/test-connection")
def test_conn(env: str | None = None,
              connection: str | None = None,
              user=Depends(current_user)):
    return test_connection(env=env, connection=connection)


@router.post("/switch-environment")
def switch_env(env: str = Query(...), user=Depends(current_identity)):
    """Validate that the caller may use `env`.

    request-env-v1: this no longer mutates a server-wide setting (which
    re-pointed every other user's session). The client stores the choice
    and sends it as the X-EH-Env header on each request.
    """
    target = (env or "").upper()
    role = assert_env_access(user, target)
    return {"ok": True, "current": target, "role": role, "header": "X-EH-Env"}
# --------------------------------------------------------------- Oracle metadata
# Every helper accepts an optional `connection` query param so callers can
# route lookups at, say, the DODS connection while metadata stays on DEDW.

@router.get("/schemas")
def schemas(connection: str | None = None,
            env: str | None = None,  # eh-schemas-env-v1
            user=Depends(current_user)):
    try:
        return {
            "connection": (connection or "").upper() or None,
            "schemas":    oracle_metadata.list_schemas(connection=connection, env=env),
        }
    except Exception as exc:                             # noqa: BLE001
        raise HTTPException(500, detail=f"Oracle error: {exc}") from exc


@router.get("/tables")
def tables(schema: str = Query(...),
           connection: str | None = None,
           env: str | None = None,  # eh-schemas-env-v1
           user=Depends(current_user)):
    try:
        return {
            "connection": (connection or "").upper() or None,
            "schema":     schema.upper(),
            "tables":     oracle_metadata.list_tables(schema, connection=connection, env=env),
        }
    except Exception as exc:                             # noqa: BLE001
        raise HTTPException(500, detail=f"Oracle error: {exc}") from exc


@router.get("/columns")
def columns(schema: str = Query(...),
            table: str = Query(...),
            connection: str | None = None,
            env: str | None = None,  # eh-schemas-env-v1
            user=Depends(current_user)):
    try:
        return oracle_metadata.describe_table(schema, table, connection=connection, env=env)
    except Exception as exc:                             # noqa: BLE001
        raise HTTPException(500, detail=f"Oracle error: {exc}") from exc


@router.get("/recommendations")
def recommendations(schema: str = Query(...),
                    table: str = Query(...),
                    target_schema: str | None = None,
                    target_table: str | None = None,
                    source_connection: str | None = None,
                    target_connection: str | None = None,
                    user=Depends(current_user)):
    try:
        return {
            "schema":            schema.upper(),
            "table":             table.upper(),
            "source_connection": (source_connection or "").upper() or None,
            "target_schema":     (target_schema or "").upper() or None,
            "target_table":      (target_table  or "").upper() or None,
            "target_connection": (target_connection or "").upper() or None,
            "suggestions": oracle_metadata.recommend_validations(
                schema, table,
                target_schema=target_schema,
                target_table=target_table,
                source_connection=source_connection,
                target_connection=target_connection,
            ),
        }
    except Exception as exc:                             # noqa: BLE001
        raise HTTPException(500, detail=f"Oracle error: {exc}") from exc


# --------------------------------------------------------------- auto-detect schema

@router.get("/config-schema")
def config_schema(limit: int = 200, force: bool = False,
                  framework: str | None = None,    # v39 — framework param
                  user=Depends(current_user)):
    """
    Returns an inferred schema of CONFIG_JSON keys based on the most recent
    `limit` configs in the metadata table. Used by the form to auto-render
    inputs for fields the curated UI doesn't yet know about.
    """
    return introspect_config_schema(limit=max(10, min(limit, 1000)), force=force)


@router.post("/config-schema/refresh")
def config_schema_refresh(user=Depends(require_permission("update"))):
    """Invalidate the introspection cache. Auto-called on config save too."""
    invalidate_schema_cache()
    return {"ok": True}
