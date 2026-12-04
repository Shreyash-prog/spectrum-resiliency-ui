"""Database links for the Insight Agent: which links a person lets the agent try for a connection, and how the agent uses them.

  * The list is the person's own, per connection ("My database links"): typed once, remembered, and every analysis starts with it filled in. Nobody else sees it.
    Every entry can be edited or removed. A name is used only if it is a valid Oracle identifier AND ALL_DB_LINKS shows it.
  * When a table is not in the connection's schema (ORA-00942) the agent tries the links in order with a read-only `SELECT 1 FROM s.t@link WHERE 1 = 0`,
    uses the first that works, says which one it used, and remembers it for the session.
  * An optional schema default and per-table override still win over the order (same shape as /s2tm/access, same identifier rules).
"""
from __future__ import annotations

import json
import threading
from typing import Any, Callable, Dict, Iterable, List, Optional

from . import s2tm_reach

_LOCK = threading.Lock()
_SESSION: Dict[str, Dict[str, str]] = {}          # actor|env|connection -> {SCHEMA.TABLE: LINK} found this session


def _key(actor: str, env: str, connection: Optional[str]) -> str:
    from . import conn_key
    return conn_key.key(actor, env, connection)


def _file():
    from ..platform import store
    d = store.data_dir() / "copilot"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d / "dblinks.json"


def valid_name(n: str) -> bool:
    return bool(s2tm_reach._LINK.match((n or "").upper())) and len(n) <= 128           # noqa: SLF001


def visible(env: str, connection: Optional[str], query: Optional[Callable[[str], List[str]]] = None) -> List[str]:
    """Links the connection can see (ALL_DB_LINKS). Demo has one synthetic link."""
    if query is not None:
        return sorted({r.upper() for r in query("SELECT db_link FROM all_db_links ORDER BY db_link")})
    from ..resiliency import warehouse as wh
    if wh.is_demo():
        return ["PEDW_READ_ONLY.WORLD"]
    try:
        _cols, rows = wh.executor_for(env, connection).query("SELECT db_link FROM all_db_links ORDER BY db_link", timeout_sec=15)
        return sorted({str(r[0]).upper() for r in rows})
    except Exception:                                                  # noqa: BLE001
        return []


def _shown(link: str, vis: Iterable[str]) -> bool:
    link = link.upper()
    return any(v == link or v.startswith(link + ".") for v in vis)


def canonical(link: str, vis: Iterable[str]) -> Optional[str]:
    """The name ALL_DB_LINKS shows for a typed link (PEDW -> PEDW.WORLD), or None when the connection does not show it."""
    link = link.upper()
    vis = list(vis)
    if link in vis:
        return link
    for v in vis:
        if v.startswith(link + "."):
            return v
    return None


def maps(actor: str, env: str, connection: Optional[str], vis: Optional[List[str]] = None) -> Dict[str, Dict[str, str]]:
    """Schema defaults and table overrides, re-filtered through the visible links (a saved entry for a link that is no longer shown is dropped)."""
    g = get(actor, env, connection)
    vis = visible(env, connection) if vis is None else vis
    out: Dict[str, Dict[str, str]] = {"schema_default": {}, "tables": {}}
    for kind in out:
        for k, n in g[kind].items():
            c = canonical(n, vis)
            if c:
                out[kind][k] = c
    return out


def get(actor: str, env: str, connection: Optional[str]) -> Dict[str, Any]:
    try:
        from . import conn_key
        saved = conn_key.find(json.loads(_file().read_text()), actor, env, connection)
    except (OSError, ValueError):
        saved = None
    saved = saved or {}
    return {"links": saved.get("links", []), "schema_default": saved.get("schema_default", {}), "tables": saved.get("tables", {})}


def put(actor: str, env: str, connection: Optional[str], links: Iterable[str], schema_default: Optional[Dict[str, str]] = None,
        tables: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    names = []
    for n in links:
        n = str(n).strip().upper()
        if n and n not in names:
            if not valid_name(n):
                raise ValueError(f"\"{n}\" is not a valid database link name")
            names.append(n)
    clean = lambda d: {str(k).strip().upper(): str(v).strip().upper() for k, v in (d or {}).items() if str(k).strip() and valid_name(str(v))}   # noqa: E731
    rec = {"links": names, "schema_default": clean(schema_default), "tables": clean(tables)}
    with _LOCK:
        f = _file()
        try:
            data = json.loads(f.read_text())
        except (OSError, ValueError):
            data = {}
        from . import conn_key
        conn_key.put(data, actor, env, connection, rec)
        f.write_text(json.dumps(data, indent=1))
    return rec


def approved(actor: str, env: str, connection: Optional[str], vis: Optional[List[str]] = None) -> List[str]:
    """In try order: the person's list, then schema defaults and table overrides; only names ALL_DB_LINKS shows. A typed name that is not shown is dropped."""
    g = get(actor, env, connection)
    vis = visible(env, connection) if vis is None else vis
    m = maps(actor, env, connection, vis)
    order: List[str] = []
    for n in [*g["links"], *m["schema_default"].values(), *m["tables"].values(), etl_repo_link(actor, env, connection)]:
        if not n:
            continue
        c = canonical(n, vis)                                          # always the name ALL_DB_LINKS shows: the guard compares exactly
        if c and c not in order:
            order.append(c)
    return order


def etl_repo_link(actor: str, env: str, connection: Optional[str]) -> str:
    """The link chosen under "ETL repository" (when that setting is on): choosing it there approves it for the run, like a link typed in the list."""
    try:
        from . import infa_lineage
        return infa_lineage.active_link(actor, env, connection)
    except Exception:                                                  # noqa: BLE001
        return ""


def rejected(actor: str, env: str, connection: Optional[str], vis: Optional[List[str]] = None) -> List[str]:
    g = get(actor, env, connection)
    vis = visible(env, connection) if vis is None else vis
    return [n for n in g["links"] if not _shown(n, vis)]


def remember(actor: str, env: str, connection: Optional[str], table: str, link: str) -> None:
    with _LOCK:
        _SESSION.setdefault(_key(actor, env, connection), {})[table.upper()] = link.upper()


def session_found(actor: str, env: str, connection: Optional[str]) -> Dict[str, str]:
    return dict(_SESSION.get(_key(actor, env, connection), {}))


def find_link(table: str, links: List[str], probe: Callable[[str, str, str], bool], *, schema_default: Optional[Dict[str, str]] = None,
              overrides: Optional[Dict[str, str]] = None, known: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """SCHEMA.TABLE -> the first link that reads it. Order: remembered this session, table override, schema default, then the list in order."""
    fq = table.upper()
    sch, _, tab = fq.partition(".")
    order: List[str] = []
    for n in [(known or {}).get(fq), (overrides or {}).get(fq), (schema_default or {}).get(sch), *links]:
        if n and n not in order:
            order.append(n)
    tried = []
    for lk in order:
        tried.append(lk)
        if probe(sch, tab, lk):
            return {"table": fq, "link": lk, "tried": tried}
    return {"table": fq, "link": None, "tried": tried}


def notes(actor: str, env: str, connection: Optional[str], links: Optional[List[str]] = None) -> str:
    """SESSION NOTES for the system prompt (not the question): what links exist and how to use them."""
    links = approved(actor, env, connection) if links is None else links
    if not links:
        return ""
    g = maps(actor, env, connection)
    out = ["DATABASE LINKS the person approved for this connection (read-only; the guard allows only these):",
           "- In try order: " + ", ".join(links) + "."]
    if g["schema_default"]:
        out.append("- Schema defaults: " + "; ".join(f"{s} tables via @{l}" for s, l in g["schema_default"].items()) + ".")
    if g["tables"]:
        out.append("- Table overrides: " + "; ".join(f"{t}@{l}" for t, l in g["tables"].items()) + ".")
    found = session_found(actor, env, connection)
    if found:
        out.append("- Already found to work this session: " + "; ".join(f"{t}@{l}" for t, l in found.items()) + ".")
    out.append("- A table that is not in the connection's schema (ORA-00942) may live behind a link: write it as SCHEMA.TABLE@LINK, trying the links in order, "
               "and use the first that works. Say which link you used. Joins across a link are fine; keep filters on the remote side where you can.")
    return "\n".join(out)
