"""
The ONE path by which Spectrum One executes exploratory / Copilot SQL.

    caller SQL ──▶ DAA sql_guard.validate      (single SELECT, no DML/DDL/PLSQL/DB links, banned packages,
                                                 schema allowlist, FETCH FIRST cap+1 wrapper)
               ──▶ EH sql_safety.guard_select_only + sensitive-table check   (Studio's existing rules)
               ──▶ environment authorisation (the user must hold a role in the env)
               ──▶ executor (read-only connection; timeout; row cap)
               ──▶ so_query_log (query id, actor, env, tables, status, elapsed, correlation id)

The model (or a user) may PROPOSE SQL. Only this backend code authorises and runs it.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from daa import sql_guard
from ..platform import store
from ..services import sql_safety

DEFAULT_ROW_CAP = 500
DEFAULT_TIMEOUT_SEC = 30


class QueryDenied(Exception):
    """The SQL was refused by policy. Message is safe to show."""


@dataclass
class QueryResult:
    query_id: str
    sql: str
    executed_sql: str
    columns: List[str]
    rows: List[List[Any]]
    row_count: int
    truncated: bool
    elapsed_ms: int
    env: str
    source: str
    tables: List[str] = field(default_factory=list)
    retrieved_at: float = 0.0
    purpose: str = ""

    def as_dict(self, max_rows: int = 200) -> Dict[str, Any]:
        return {"query_id": self.query_id, "sql": self.sql, "columns": self.columns,
                "rows": [[_jsonable(v) for v in r] for r in self.rows[:max_rows]],
                "row_count": self.row_count, "truncated": self.truncated, "elapsed_ms": self.elapsed_ms,
                "env": self.env, "source": self.source, "tables": self.tables, "retrieved_at": self.retrieved_at,
                "purpose": self.purpose}


def _jsonable(v: Any) -> Any:
    if v is None or isinstance(v, (int, float, str, bool)):
        return v
    return str(v)


def connections_for(env: str, resolve: bool = True) -> List[Dict[str, Any]]:
    """Connections an administrator has onboarded for this environment (config/databases.yaml), sanitised. A '*' (service account) connection lists the
    schemas its account can read (app/schema_scope.py); resolve=False answers with its fallback and never touches the database."""
    from ..database import list_connections
    try:
        conns = list_connections(env, resolve=resolve)
    except Exception:  # noqa: BLE001 - no registry for this env
        return []
    default = next((c["name"] for c in conns if c.get("is_metadata")), conns[0]["name"] if conns else None)
    out = []
    for c in conns:
        item = {"name": c["name"], "label": c.get("label") or c["name"], "default": c["name"] == default,
                "schemas": [s.upper() for s in (c.get("schemas") or [])]}
        if c.get("all_schemas"):
            item.update(all_schemas=True, schemas_note=c.get("schemas_note"), privileged_warning=c.get("privileged_warning"), default_schema=c.get("default_schema") or "")
        out.append(item)
    return out


def resolve_connection(env: str, connection: Optional[str]) -> Optional[Dict[str, Any]]:
    """None -> the environment's default connection (unchanged behaviour). A name must be one an administrator
    onboarded for this environment; anything else is refused before any SQL is considered."""
    if not connection:
        return None
    for c in connections_for(env):
        if c["name"].upper() == str(connection).upper():
            return c
    raise QueryDenied(f"Connection {connection!r} is not onboarded for {env}. Ask an administrator to add it.")


def schemas_text(schemas: Any, limit: int = 40) -> str:
    """The allowed schemas for a prompt or a message: all of them, or the first few and a count (a service account can read very many)."""
    names = [str(x) for x in (schemas or [])]
    return ", ".join(names) if len(names) <= limit else ", ".join(names[:limit]) + f" and {len(names) - limit} more"


def policy(env: str, conn: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Per-environment execution policy (schema allowlist, caps). PROD is tighter. A chosen connection narrows
    the allowlist to the schemas the administrator exposed on it."""
    base = {"allowed_schemas": ["CHARTER", "DODS", "ETL_AUDIT"], "default_schema": "CHARTER",
            "row_cap": DEFAULT_ROW_CAP, "timeout_sec": DEFAULT_TIMEOUT_SEC}
    if conn is None:                                       # no connection named: the environment's default one; when THAT one is a '*' connection it governs
        try:
            conn = next((c for c in connections_for(env) if c.get("default") and c.get("all_schemas")), None)
        except Exception:  # noqa: BLE001 - never let the lookup break the standard policy
            conn = None
    # a connection that opted in with '*' (a service account) is limited to the schemas its account can read, wherever it sits in the list (default or not);
    # any other default connection keeps the standard allowlist
    if conn and conn.get("schemas") and (conn.get("all_schemas") or not conn.get("default")):
        base.update(allowed_schemas=list(conn["schemas"]), default_schema=(conn.get("default_schema") if conn.get("default_schema") in conn["schemas"] else conn["schemas"][0]))
    if env == "PROD":
        base.update(row_cap=200, timeout_sec=20)
    return base


def extract_cap(env: str) -> int:
    """Rows an agent 'extract' may pull into a dataset (PROD stays tighter)."""
    import os
    cap = int(os.environ.get("SO_EXTRACT_MAX_ROWS") or 20000)
    return min(cap, 5000) if env == "PROD" and not os.environ.get("SO_EXTRACT_MAX_ROWS") else max(500, min(cap, 100000))


def authorize(sql: str, env: str, conn: Any = None, row_cap: Optional[int] = None) -> sql_guard.GuardResult:
    if isinstance(conn, str):
        conn = resolve_connection(env, conn)
    pol = policy(env, conn)
    try:
        res = sql_guard.validate(sql, pol["allowed_schemas"], pol["default_schema"], row_cap or pol["row_cap"])
    except sql_guard.GuardError as exc:
        raise QueryDenied(str(exc))
    try:
        sql_safety.guard_select_only(res.original_sql, sorted(sql_guard.approved_links()))
    except Exception as exc:  # noqa: BLE001 - SqlSafetyError / HTTPException variants
        raise QueryDenied(getattr(exc, "detail", None) or str(exc))
    for t in res.tables:
        sch, _, tab = t.partition("@")[0].partition(".")
        if sql_safety.is_sensitive_table(sch, tab):
            raise QueryDenied(f"{t} is a protected table and cannot be queried here")
    return res


def run(sql: str, *, env: str, actor: str, purpose: str = "", source: str = "user",
        executor=None, connection: Optional[str] = None, row_cap: Optional[int] = None, params: Optional[list] = None,
        timeout_sec: Optional[int] = None) -> QueryResult:
    """The only way SQL reaches a database: onboarded connection check -> read-only guard -> read-only
    transaction with a call timeout -> row cap -> query log + audit."""
    from . import warehouse
    qid = "Q-" + store.new_id("x")[2:]
    t0 = time.time()
    try:
        conn = resolve_connection(env, connection)
        g = authorize(sql, env, conn, row_cap)
    except QueryDenied as exc:
        store.exec_("INSERT INTO so_query_log (query_id, at, actor, env, source, purpose, sql_text, status, error, correlation_id, connection) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (qid, t0, actor, env, source, purpose, sql, "DENIED", str(exc)[:500], _cid(), connection))
        store.audit("query", "SQL_DENIED", actor=actor, env=env, object_type="query", object_id=qid, outcome="DENIED", detail={"reason": str(exc)[:300], "connection": connection})
        raise
    ex = executor or warehouse.executor_for(env, conn["name"] if conn else None)
    pol = policy(env, conn)
    # A longer call timeout is for Spectrum's own fixed metadata statements (the ETL repository behind a database link); a person's or the agent's SQL keeps the policy's.
    tmo = min(300, max(int(pol["timeout_sec"]), int(timeout_sec))) if timeout_sec else pol["timeout_sec"]
    try:
        if params:                                        # values travel as binds ('?' markers), never in the text
            cols, rows = ex.query(g.wrapped_sql, list(params), timeout_sec=tmo)
        else:
            cols, rows = ex.query(g.wrapped_sql, timeout_sec=tmo)
    except Exception as exc:  # noqa: BLE001
        msg = warehouse.safe_error(exc)
        if "ORA-00942" in msg and sql_guard.approved_links():       # not in this schema: try the approved links in order and say which one works
            msg += _link_hint(g, ex, pol, env, actor, conn)
        store.exec_("INSERT INTO so_query_log (query_id, at, actor, env, source, purpose, sql_text, status, error, elapsed_ms, correlation_id, connection) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (qid, t0, actor, env, source, purpose, sql, "ERROR", msg, int((time.time() - t0) * 1000), _cid(), connection))
        raise QueryDenied(msg)
    cap = row_cap or pol["row_cap"]
    truncated = len(rows) > cap
    rows = rows[:cap]
    el = int((time.time() - t0) * 1000)
    store.exec_("INSERT INTO so_query_log (query_id, at, actor, env, source, purpose, sql_text, status, row_count, elapsed_ms, tables, correlation_id, connection) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (qid, t0, actor, env, source, purpose, g.original_sql, "OK", len(rows), el, ",".join(g.tables), _cid(), conn["name"] if conn else None))
    return QueryResult(query_id=qid, sql=g.original_sql, executed_sql=g.wrapped_sql, columns=cols, rows=rows, row_count=len(rows),
                       truncated=truncated, elapsed_ms=el, env=env, source=ex.label, tables=g.tables, retrieved_at=time.time(), purpose=purpose)


def _link_hint(g, ex, pol, env: str, actor: str, conn: Any) -> str:
    """After ORA-00942: probe each table of the failed statement through the approved links (read-only, `WHERE 1 = 0`, through the guard) and name the first that works."""
    from ..services import agent_dblinks as dl, s2tm_reach
    links = sorted(sql_guard.approved_links())
    cname = conn["name"] if conn else None
    found, missed = [], []

    def probe(s: str, t: str, lk: str) -> bool:
        if not (s2tm_reach._ok(s) and s2tm_reach._ok(t)):                 # noqa: SLF001
            return False
        try:
            probe_sql = f"SELECT 1 FROM {s}.{t}@{lk} WHERE 1 = 0"
            r = authorize(probe_sql, env, conn, 1)
            ex.query(r.wrapped_sql, timeout_sec=min(15, pol["timeout_sec"]))
            return True
        except Exception:                                                  # noqa: BLE001
            return False
    cfg = dl.get(actor, env, cname)
    for t in [x for x in g.tables if "@" not in x][:5]:
        r = dl.find_link(t, links, probe, schema_default=cfg["schema_default"], overrides=cfg["tables"], known=dl.session_found(actor, env, cname))
        if r["link"]:
            dl.remember(actor, env, cname, t, r["link"])
            found.append(f"{t} is reachable through {r['link']}")
        else:
            missed.append(t)
    store.audit("query", "DBLINK_PROBE", actor=actor, env=env, detail={"found": found, "missed": missed, "links": links})
    if found:
        return " " + "; ".join(found) + f". Retry with SCHEMA.TABLE@LINK and tell the person which link you used."
    return " Tried the approved links (" + ", ".join(links) + ") and none reads it; say so and ask for the right link."


def _cid() -> Optional[str]:
    from ..platform.context import correlation_id
    return correlation_id()
