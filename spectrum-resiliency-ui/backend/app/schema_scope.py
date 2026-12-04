"""Which schemas a connection may read: the one place that answers it.

`config/databases.yaml` lists them per connection (`available_schemas`). A SERVICE ACCOUNT (for example PROD/SBEDW signing in as CCAP) can read many
schemas, so a connection may instead say

    available_schemas: ["*"]          # every schema this account can read
    exclude_schemas: ["HR_PRIVATE"]   # optional: leave these out

and the list is worked out from the data dictionary, read-only, from what the account can actually see (ALL_TABLES, ALL_VIEWS, ALL_MVIEWS),
without the schemas Oracle maintains. The result is cached (SO_SCHEMA_CACHE_SEC, default 900 s) and resolved on first use, not at start-up.

It FAILS CLOSED: if the dictionary cannot be read, the connection is limited to its explicit names (or to the account's own schema) and a note
("schemas could not be listed: ORA-xxxxx") is kept for the picker, the connection test and `bin/so doctor`. It never opens everything.
Everything else still applies to every schema found here: the SELECT-only guard, row caps, timeouts, audit and the block on the app's own tables.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

log = logging.getLogger("cox_eh.schema_scope")

WILDCARD = "*"
_IDENT = re.compile(r"^[A-Z][A-Z0-9_$#]*$")
_ORA = re.compile(r"\b(?:ORA-\d{5}|DPY-\d{4})\b")

# Oracle-maintained schemas: never part of "all schemas", even when ALL_USERS.ORACLE_MAINTAINED is not available (before 12c)
SYSTEM_SCHEMAS = frozenset({
    "SYS", "SYSTEM", "XDB", "MDSYS", "CTXSYS", "ORDSYS", "OUTLN", "DBSNMP", "APPQOSSYS", "AUDSYS", "GSMADMIN_INTERNAL", "LBACSYS", "OJVMSYS",
    "WMSYS", "DVSYS", "DVF", "OLAPSYS", "ORDDATA", "ORDPLUGINS", "SI_INFORMTN_SCHEMA", "SYSMAN", "EXFSYS", "ANONYMOUS", "DIP", "XS$NULL",
    "REMOTE_SCHEDULER_AGENT", "SYSBACKUP", "SYSDG", "SYSKM", "SYSRAC", "GGSYS", "DBSFWUSER", "ORACLE_OCM", "GSMCATUSER", "GSMROOTUSER",
    "GSMUSER", "MDDATA", "PDBADMIN", "PUBLIC",
})
SYSTEM_PREFIXES = ("APEX_", "FLOWS_", "SPATIAL_")

_LOCK = threading.Lock()
_CACHE: Dict[Tuple[str, str], Dict[str, Any]] = {}


# ------------------------------------------------------------------ the configured list

def configured(cfg: Dict[str, Any]) -> List[str]:
    """The names written in `available_schemas`, upper case, as written (including the wildcard)."""
    out: List[str] = []
    for s in (cfg or {}).get("available_schemas") or []:
        v = str(s or "").strip().strip('"').upper()
        if v and v not in out:
            out.append(v)
    return out


def wildcard_requested(cfg: Dict[str, Any]) -> bool:
    return WILDCARD in configured(cfg)


def wildcard_ignored(cfg: Dict[str, Any]) -> bool:
    """'*' on a metadata connection (it holds CHARTER.INFA_PROCESS_METADATA_CFG, or the accounts) is NOT honoured unless the administrator adds `wildcard_ok: true`."""
    return wildcard_requested(cfg) and bool((cfg or {}).get("is_metadata")) and (cfg or {}).get("wildcard_ok") is not True


IGNORED_NOTE = "wildcard ignored on a metadata connection; set wildcard_ok: true on it to allow"


def is_wildcard(cfg: Dict[str, Any]) -> bool:
    """True when the connection opted in with '*' and it is honoured (never automatic; metadata connections need wildcard_ok: true)."""
    return wildcard_requested(cfg) and not wildcard_ignored(cfg)


def excluded(cfg: Dict[str, Any]) -> frozenset:
    return frozenset(str(s or "").strip().strip('"').upper() for s in ((cfg or {}).get("exclude_schemas") or []) if str(s or "").strip())


def own_schema(cfg: Dict[str, Any]) -> str:
    return str((cfg or {}).get("user") or "").strip().upper()


def fallback(cfg: Dict[str, Any]) -> List[str]:
    """What a wildcard connection is limited to when the dictionary cannot be read: the explicit names beside the '*', else the account's own schema."""
    named = [s for s in configured(cfg) if s != WILDCARD and _IDENT.match(s)]
    if named:
        return named
    own = own_schema(cfg)
    return [own] if own and _IDENT.match(own) else []


def is_system(name: str) -> bool:
    n = (name or "").upper()
    return n in SYSTEM_SCHEMAS or n.startswith(SYSTEM_PREFIXES)


def clean(names: Iterable[Any], cfg: Dict[str, Any]) -> List[str]:
    """Plain identifiers only, no Oracle-maintained schemas, nothing the administrator excluded; sorted, de-duplicated."""
    ex = excluded(cfg)
    seen = set()
    for n in names:
        v = str(n or "").strip().upper()
        if v and _IDENT.match(v) and not is_system(v) and v not in ex:
            seen.add(v)
    return sorted(seen)


# ------------------------------------------------------------------ reading the dictionary (read only)

_SQL_FILTERED = """
SELECT t.owner FROM all_tables t JOIN all_users u ON u.username = t.owner WHERE u.oracle_maintained = 'N'
UNION
SELECT v.owner FROM all_views v JOIN all_users u ON u.username = v.owner WHERE u.oracle_maintained = 'N'
UNION
SELECT m.owner FROM all_mviews m JOIN all_users u ON u.username = m.owner WHERE u.oracle_maintained = 'N'
"""
_SQL_PLAIN = "SELECT owner FROM all_tables UNION SELECT owner FROM all_views UNION SELECT owner FROM all_mviews"
_SQL_PRIV = ("SELECT 'ROLE ' || role FROM session_roles WHERE role IN ('DBA', 'SELECT_CATALOG_ROLE') "
             "UNION ALL SELECT 'PRIVILEGE ' || privilege FROM session_privs WHERE privilege IN ('SELECT ANY TABLE', 'SELECT ANY DICTIONARY')")


def _rows(conn: Any, sql: str) -> List[str]:
    cur = conn.cursor()
    try:
        cur.execute(sql)
        return [r[0] for r in cur.fetchall()]
    finally:
        try:
            cur.close()
        except Exception:  # noqa: BLE001
            pass


def read_dictionary(conn: Any) -> Tuple[List[str], Optional[str]]:
    """(owners, privilege warning). Tries the 12c+ form (ORACLE_MAINTAINED = 'N') first, then the plain form; the caller removes the known system schemas."""
    try:
        owners = _rows(conn, _SQL_FILTERED)
    except Exception as exc:  # noqa: BLE001 - e.g. ORA-00904 before 12c
        m = _ORA.search(str(exc))
        log.info("schema_scope: ORACLE_MAINTAINED not usable (%s); using the plain dictionary query", m.group(0) if m else type(exc).__name__)
        owners = _rows(conn, _SQL_PLAIN)
    warn = None
    try:
        held = _rows(conn, _SQL_PRIV)
        if held:
            warn = ("this account holds " + ", ".join(sorted(held)) + ": '*' would reach far more than a service account's own grants. "
                    "Use a read-only account that is granted only the schemas it should read.")
    except Exception:  # noqa: BLE001 - not allowed to look: no warning, not an error
        warn = None
    return owners, warn


def _ttl() -> float:
    try:
        return float(os.environ.get("SO_SCHEMA_CACHE_SEC") or 900)
    except ValueError:
        return 900.0


def _fail_ttl() -> float:
    try:
        return float(os.environ.get("SO_SCHEMA_FAIL_CACHE_SEC") or 60)
    except ValueError:
        return 60.0


def _connect(env: str, name: str):
    """A context manager yielding a connection to this (env, connection): the same pool as every other read. Replaced in tests."""
    from .database import get_connection
    return get_connection(env, name)


def _timeout_ms() -> int:
    try:
        return int(float(os.environ.get("SO_SCHEMA_QUERY_SEC") or 8) * 1000)
    except ValueError:
        return 8000


def describe(env: str, name: str, cfg: Dict[str, Any], *, resolve: bool = True) -> Dict[str, Any]:
    """{'wildcard', 'schemas', 'note', 'privileged', 'default'} for one connection. A plain connection is answered from its configuration with no database
    access. With resolve=False a wildcard connection answers with its fallback and never touches the database."""
    base = [s for s in configured(cfg) if s != WILDCARD]
    if not is_wildcard(cfg):
        schemas = [s for s in base if _IDENT.match(s)]
        ignored = wildcard_ignored(cfg)
        if ignored and not schemas:
            schemas = fallback(cfg)
        return {"wildcard": False, "ignored": ignored, "schemas": schemas, "note": IGNORED_NOTE if ignored else None, "privileged": None,
                "default": schemas[0] if schemas else ""}
    key = (str(env).upper(), str(name).upper())
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit["expires"] > now:
            return _public(hit, cfg)
    if not resolve:
        fb = fallback(cfg)
        return _public({"schemas": fb, "note": None, "privileged": None}, cfg, fallback_only=True)
    entry = _load(env, name, cfg)
    entry["expires"] = now + (_ttl() if not entry["note"] else _fail_ttl())
    with _LOCK:
        _CACHE[key] = entry
    return _public(entry, cfg)


def _load(env: str, name: str, cfg: Dict[str, Any]) -> Dict[str, Any]:
    try:
        with _connect(env, name) as conn:
            try:
                conn.call_timeout = _timeout_ms()
            except Exception:  # noqa: BLE001 - not every driver has it
                pass
            owners, warn = read_dictionary(conn)
        found = clean(owners, cfg)
        explicit = [s for s in configured(cfg) if s != WILDCARD and _IDENT.match(s) and s not in excluded(cfg)]
        schemas = sorted(set(found) | set(explicit))
        if not schemas:
            raise RuntimeError("the account can see no schema")
        return {"schemas": schemas, "note": None, "privileged": warn}
    except Exception as exc:  # noqa: BLE001 - fail closed
        m = _ORA.search(str(exc))
        code = m.group(0) if m else type(exc).__name__
        log.warning("schema_scope: %s/%s schemas could not be listed (%s); limited to %s", env, name, code, fallback(cfg) or "nothing")
        return {"schemas": fallback(cfg), "note": f"schemas could not be listed: {code}", "privileged": None}


def _public(entry: Dict[str, Any], cfg: Dict[str, Any], fallback_only: bool = False) -> Dict[str, Any]:
    schemas = list(entry["schemas"])
    own = own_schema(cfg)
    default = own if own in schemas else (schemas[0] if schemas else "")
    return {"wildcard": True, "ignored": False, "schemas": schemas, "note": entry.get("note"), "privileged": entry.get("privileged"), "default": default,
            "pending": fallback_only}


def resolve(env: str, name: str, cfg: Optional[Dict[str, Any]] = None) -> List[str]:
    """The schemas this connection may read, right now."""
    cfg = cfg if cfg is not None else _cfg_of(env, name)
    return describe(env, name, cfg)["schemas"]


def default_schema(env: str, name: str, cfg: Optional[Dict[str, Any]] = None) -> str:
    cfg = cfg if cfg is not None else _cfg_of(env, name)
    return describe(env, name, cfg)["default"]


def _cfg_of(env: str, name: str) -> Dict[str, Any]:
    from .database import _connections_of
    conns = _connections_of(str(env).upper())
    for k, v in conns.items():
        if str(k).upper() == str(name).upper():
            return v
    return {}


def forget(env: Optional[str] = None, name: Optional[str] = None) -> None:
    """Drop cached answers (tests, or after the configuration changed)."""
    with _LOCK:
        if env is None:
            _CACHE.clear()
        else:
            _CACHE.pop((str(env).upper(), str(name or "").upper()), None)


def catalog_limit() -> int:
    """How many schemas a '*' connection's start-of-question catalog and overview cover (the guard still accepts every schema found)."""
    try:
        return max(1, int(os.environ.get("SO_WILDCARD_CATALOG_SCHEMAS") or 12))
    except ValueError:
        return 12
