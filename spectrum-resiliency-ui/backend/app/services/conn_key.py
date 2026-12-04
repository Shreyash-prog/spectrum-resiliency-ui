"""One name for one connection. A per-person setting (ETL repository lineage, approved database links) is stored under actor|env|connection. The page
sends the connection as the person picked it, or nothing for the environment's default; the agent's tool process always names it, in upper case. Without one
spelling, a setting switched on in the page reads as "off" inside the agent. canon() gives the one spelling; find() also reads what earlier versions stored."""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

_DEFAULT: Dict[str, Tuple[float, str]] = {}


def default_name(env: str) -> str:
    """The environment's default connection, upper case ('' when there is no registry). Remembered for a minute; never touches the database."""
    e = str(env or "").upper()
    hit = _DEFAULT.get(e)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    name = ""
    try:
        from ..resiliency import guarded_sql
        name = next((str(c["name"]).upper() for c in guarded_sql.connections_for(e, resolve=False) if c.get("default")), "")
    except Exception:                                                   # noqa: BLE001
        name = ""
    _DEFAULT[e] = (time.time(), name)
    return name


def canon(env: str, connection: Optional[str]) -> str:
    """'' for the environment's default connection (named or not), else the name in upper case."""
    c = str(connection or "").strip().upper()
    return "" if not c or c == default_name(env) else c


def key(actor: str, env: str, connection: Optional[str]) -> str:
    return f"{actor}|{env}|{canon(env, connection)}"


def keys(actor: str, env: str, connection: Optional[str]) -> List[str]:
    """The key to use, then the spellings earlier versions may have stored for the same connection."""
    raw = str(connection or "")
    c = canon(env, connection)
    names = [c, raw, raw.upper(), raw.lower()]
    if not c:                                                           # the default connection: stored with no name, or under its own name in any case
        d = default_name(env)
        names += ["", d, d.lower(), d.capitalize()]
        try:
            from ..resiliency import guarded_sql
            names += [str(x["name"]) for x in guarded_sql.connections_for(str(env).upper(), resolve=False) if x.get("default")]
        except Exception:                                               # noqa: BLE001
            pass
    out: List[str] = []
    for n in names:
        k = f"{actor}|{env}|{n}"
        if k not in out:
            out.append(k)
    return out


def find(data: Dict[str, Any], actor: str, env: str, connection: Optional[str]) -> Any:
    for k in keys(actor, env, connection):
        if k in data:
            return data[k]
    return None


def put(data: Dict[str, Any], actor: str, env: str, connection: Optional[str], value: Any) -> None:
    """Store under the one spelling and drop the older spellings of the same connection, so a stale copy can never win later."""
    ks = keys(actor, env, connection)
    for k in ks[1:]:
        data.pop(k, None)
    data[ks[0]] = value
