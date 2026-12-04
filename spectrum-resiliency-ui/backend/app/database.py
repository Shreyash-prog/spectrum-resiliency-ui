"""
Oracle connection registry — multi-connection per environment.

Each environment (DEV/QA/PROD) has one or more named connections. Exactly
one connection per env is flagged `is_metadata: true` — that's where
CHARTER.INFA_PROCESS_METADATA_CFG lives. The remaining connections are
read-only data sources (e.g. DODS) used for AI introspection and DQ samples.

Pools are cached per (env, connection_name) tuple. Switching the current
env via the UI only changes which pool gets used by metadata reads/writes;
data-source pools are looked up by explicit connection name on each call.
"""

from __future__ import annotations

import os
import threading
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Tuple

import oracledb

from .config import settings
from .utils.logger import get_logger


log = get_logger("db")

# Cache: { (ENV, CONN): pool }
_POOLS: Dict[Tuple[str, str], Any] = {}
_LOCK = threading.Lock()
_CURRENT_ENV: Optional[str] = None
_THICK_INITIALIZED = False

# Ensure CLOBs come back as str/bytes, not LOB objects (avoids parse issues)
oracledb.defaults.fetch_lobs = False


# --------------------------------------------------------------------- helpers

def _env_block(env: str) -> Dict[str, Any]:
    env = env.upper()
    block = settings.databases.get(env)
    if not block:
        raise ValueError(f"Unknown environment: {env}")
    return block


def _connections_of(env: str) -> Dict[str, Dict[str, Any]]:
    """Return the named connections map for an env. Backward-compat: if the
    env block uses the legacy flat shape (host/user at the top), wrap it as
    a single 'PRIMARY' connection."""
    block = _env_block(env)
    conns = block.get("connections")
    if isinstance(conns, dict) and conns:
        return conns
    # Legacy flat shape — wrap into a single connection for compat
    if "host" in block and "user" in block:
        legacy = {k: v for k, v in block.items() if k != "label"}
        legacy["is_metadata"] = True
        legacy["label"] = legacy.get("label", "Legacy primary")
        return {"PRIMARY": legacy}
    raise ValueError(f"Environment {env} has no connections defined")


def _resolve_connection(env: str, conn_name: Optional[str]) -> Tuple[str, Dict[str, Any]]:
    """Pick a connection by name, or fall back to the metadata one if blank."""
    conns = _connections_of(env)
    if conn_name:
        cn = conn_name.upper()
        if cn not in conns:
            raise ValueError(f"Unknown connection {conn_name!r} in env {env}")
        return cn, conns[cn]
    # No explicit name → return the is_metadata one
    for name, cfg in conns.items():
        if cfg.get("is_metadata"):
            return name, cfg
    # Fall back: first one
    name = next(iter(conns))
    return name, conns[name]


def _password_for(cfg: Dict[str, Any]) -> str:
    env_var = cfg.get("password_env")
    if not env_var:
        return ""
    pwd = os.environ.get(env_var, "")
    if not pwd:
        log.warning("Password env var %s is empty", env_var)
    return pwd


def _ensure_thick(cfg: Dict[str, Any]) -> None:
    global _THICK_INITIALIZED
    if cfg.get("mode", "thin").lower() == "thick" and not _THICK_INITIALIZED:
        oracledb.init_oracle_client()
        _THICK_INITIALIZED = True


def _build_pool(env: str, conn_name: str, cfg: Dict[str, Any]):
    _ensure_thick(cfg)
    # eh-charter-hr-pods-v1: accept an optional full DSN string (for TNS
    # DESCRIPTION_LIST with FAILOVER etc.). Falls back to host/port/service.
    if cfg.get("dsn"):
        dsn = cfg["dsn"]
        _dsn_display = "[TNS DESCRIPTION]"
    else:
        dsn = oracledb.makedsn(
            host=cfg["host"],
            port=int(cfg.get("port", 1521)),
            service_name=cfg.get("service_name"),
        )
        _dsn_display = f'{cfg["host"]}:{cfg.get("port", 1521)}/{cfg.get("service_name")}'
    pcfg = cfg.get("pool", {})
    log.info("Creating pool %s/%s -> %s",
             env, conn_name, _dsn_display)
    return oracledb.create_pool(
        user=cfg["user"],
        password=_password_for(cfg),
        dsn=dsn,
        min=int(pcfg.get("min", 1)),
        max=int(pcfg.get("max", 5)),
        increment=int(pcfg.get("increment", 1)),
        timeout=int(pcfg.get("timeout", 60)),
    )


def _get_or_create_pool(env: str, conn_name: str, cfg: Dict[str, Any]):
    env, conn_name = env.upper(), conn_name.upper()
    key = (env, conn_name)
    with _LOCK:
        pool = _POOLS.get(key)
        if pool is None:
            pool = _build_pool(env, conn_name, cfg)
            _POOLS[key] = pool
        return pool


# --------------------------------------------------------------------- public API

def init_default_pool() -> None:
    """Eagerly build the metadata pool for the default env on startup."""
    env = settings.default_db
    set_current_env(env)
    try:
        name, cfg = _resolve_connection(env, None)
        _get_or_create_pool(env, name, cfg)
    except Exception as exc:                        # noqa: BLE001
        log.error("Failed to init default pool for %s: %s", env, exc)


def set_current_env(env: str) -> None:
    """Set the process-wide *default* env (startup only).

    request-env-v1: the env a request works against comes from the
    ``X-EH-Env`` header (see request_context.py). This default is only used
    by requests that do not send the header (scripts, old clients).
    """
    global _CURRENT_ENV
    env = env.upper()
    if env not in settings.databases:
        raise ValueError(f"Unknown environment: {env}")
    _CURRENT_ENV = env
    log.info("Default Oracle environment set to %s", env)


def get_current_env() -> str:
    from .request_context import get_request_env
    req_env = get_request_env()
    if req_env and req_env in settings.databases:
        return req_env
    return _CURRENT_ENV or settings.default_db


def is_known_env(env: Optional[str]) -> bool:
    return bool(env) and env.upper() in settings.databases


def _describe_connections(env: str, resolve: bool = True) -> List[Dict[str, Any]]:
    """The sanitized connections of one environment (no passwords). A connection that declares `available_schemas: ["*"]` (a service account) has
    its schemas worked out from the data dictionary by app/schema_scope.py (cached; fails closed)."""
    from . import schema_scope
    out = []
    for name, cfg in _connections_of(env).items():
        d = schema_scope.describe(env, name, cfg, resolve=resolve)
        item = {
            "name": name,
            "label": cfg.get("label", name),
            "is_metadata": bool(cfg.get("is_metadata")),
            "host": cfg.get("host"),
            "port": cfg.get("port"),
            "service_name": cfg.get("service_name"),
            "user": cfg.get("user"),
            "schemas": d["schemas"],
        }
        if d.get("ignored"):
            item.update(schemas_note=d["note"], wildcard_ignored=True)
        if d["wildcard"]:
            item.update(all_schemas=True, schemas_note=d["note"], privileged_warning=d["privileged"], default_schema=d["default"],
                        schemas_pending=bool(d.get("pending")))
        out.append(item)
    return out


def list_environments(resolve: bool = True) -> Dict[str, Dict[str, Any]]:
    """Sanitized env+connection info for the UI (no passwords)."""
    out: Dict[str, Dict[str, Any]] = {}
    for env in settings.databases:
        out[env] = {
            "label": settings.databases[env].get("label", env),
            "is_current": env == get_current_env(),
            "connections": _describe_connections(env, resolve),
        }
    return out


def list_connections(env: Optional[str] = None, resolve: bool = True) -> List[Dict[str, Any]]:
    """List of connection dicts for a given env (defaults to current)."""
    env = (env or get_current_env()).upper()
    if env not in settings.databases:
        return []
    return _describe_connections(env, resolve)


def find_connection_for_schema(schema: str,
                               env: Optional[str] = None) -> Optional[str]:
    """Return the connection name in `env` that exposes the given schema. Connections that list the schema by name come first; a '*' (service
    account) connection answers only when none does."""
    from . import schema_scope
    env = (env or get_current_env()).upper()
    conns = _connections_of(env)
    schema_u = (schema or "").upper()
    for name, cfg in conns.items():
        if not schema_scope.is_wildcard(cfg) and schema_u in {s.upper() for s in cfg.get("available_schemas", [])}:
            return name
    for name, cfg in conns.items():
        if schema_scope.is_wildcard(cfg) and schema_u in schema_scope.resolve(env, name, cfg):
            return name
    return None


def test_connection(env: Optional[str] = None,
                    connection: Optional[str] = None) -> Dict[str, Any]:
    """Lightweight SELECT 1 FROM DUAL on a specific (env, connection)."""
    env = (env or get_current_env()).upper()
    try:
        name, cfg = _resolve_connection(env, connection)
        pool = _get_or_create_pool(env, name, cfg)
        with pool.acquire() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM DUAL")
            cur.fetchone()
        res = {"environment": env, "connection": name, "status": "OK"}
        from . import schema_scope
        if schema_scope.is_wildcard(cfg):
            d = schema_scope.describe(env, name, cfg)
            res.update(schemas=len(d["schemas"]), schemas_note=d["note"], privileged_warning=d["privileged"])
        return res
    except Exception as exc:                        # noqa: BLE001
        log.error("Connection test failed for %s/%s: %s", env, connection, exc)
        return {"environment": env, "connection": connection,
                "status": "FAIL", "error": str(exc)}


@contextmanager
def get_connection(env: Optional[str] = None,
                   connection: Optional[str] = None) -> Iterator[Any]:
    """
    Context-managed connection. With no `connection` argument falls back to
    the env's metadata connection (where INFA_PROCESS_METADATA_CFG lives).
    Pass `connection="DODS"` (etc.) for data-source reads.
    """
    env = (env or get_current_env()).upper()
    name, cfg = _resolve_connection(env, connection)
    pool = _get_or_create_pool(env, name, cfg)
    conn = pool.acquire()
    try:
        yield conn
    finally:
        try:
            pool.release(conn)
        except Exception:                            # noqa: BLE001
            pass



# ---------------------------------------------------------------------------
# metadata-routing-v1: list_metadata_connections
# Used by repository.list_configs to union rows across all metadata DBs in
# the active environment.
# ---------------------------------------------------------------------------
def list_metadata_connections(env: Optional[str] = None) -> List[str]:
    """Return the names of all connections in `env` flagged is_metadata: true.
    Order follows YAML insertion order (which is the user's intended priority).
    Falls back to a single-element list if nothing is explicitly flagged."""
    env = (env or get_current_env()).upper()
    try:
        conns = _connections_of(env)
    except Exception:                                         # noqa: BLE001
        return []
    flagged = [name for name, cfg in conns.items()
               if cfg.get("is_metadata") is True]
    if flagged:
        return flagged
    # No explicit flag: return the resolver's default (single conn)
    try:
        name, _ = _resolve_connection(env, None)
        return [name]
    except Exception:                                         # noqa: BLE001
        return []


def metadata_table_for(env: Optional[str] = None,
                       connection: Optional[str] = None) -> Optional[Dict[str, str]]:
    """metadata-routing-v1: return {schema, table} override for a given
    (env, connection). Returns None if the connection has no override
    (caller should fall back to settings.target_table)."""
    env = (env or get_current_env()).upper()
    try:
        conns = _connections_of(env)
    except Exception:                                         # noqa: BLE001
        return None
    if not connection:
        try:
            connection, _ = _resolve_connection(env, None)
        except Exception:                                     # noqa: BLE001
            return None
    cfg = conns.get(connection.upper()) if connection else None
    if not cfg:
        return None
    mt = cfg.get("metadata_table")
    if isinstance(mt, dict) and mt.get("schema") and mt.get("table"):
        return {"schema": str(mt["schema"]), "table": str(mt["table"])}
    return None


def shutdown_pools() -> None:
    with _LOCK:
        for key, pool in list(_POOLS.items()):
            try:
                pool.close()
                log.info("Closed pool %s/%s", *key)
            except Exception as exc:                 # noqa: BLE001
                log.warning("Error closing pool %s: %s", key, exc)
        _POOLS.clear()
