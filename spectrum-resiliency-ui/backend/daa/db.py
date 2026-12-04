"""
Oracle connection pools (python-oracledb thin mode - no Instant Client needed).

  app pool      -> the app schema (users, sessions, chats, query log)
  target pools  -> one per ENV/DB target, created lazily on first use, read-only user

The MCP server process only ever opens the pool for the single target it was
started for; the web backend opens target pools only to build schema overviews.
"""
from __future__ import annotations

import logging
import re
import threading
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

import oracledb

from .config import Config, TargetConfig, get_config

log = logging.getLogger("daa.db")

_app_pool: Optional[oracledb.ConnectionPool] = None
_target_pools: Dict[str, oracledb.ConnectionPool] = {}
_lock = threading.Lock()


def _make_pool(user: str, password: str, dsn: str, pmin: int, pmax: int) -> oracledb.ConnectionPool:
    return oracledb.create_pool(user=user, password=password, dsn=dsn, min=pmin, max=pmax, increment=1,
                                getmode=oracledb.POOL_GETMODE_WAIT, wait_timeout=10_000, ping_interval=60)


def init_app_pool(cfg: Optional[Config] = None) -> None:
    global _app_pool
    cfg = cfg or get_config()
    with _lock:
        if _app_pool is None:
            _app_pool = _make_pool(cfg.app_db.user, cfg.app_db.password, cfg.app_db.dsn, 1, 4)
            log.info("App pool connected as %s", cfg.app_db.user)


def _target_pool(target: TargetConfig) -> oracledb.ConnectionPool:
    with _lock:
        pool = _target_pools.get(target.code)
        if pool is None:
            pool = _make_pool(target.oracle.user, target.oracle.password, target.oracle.dsn,
                              target.pool_min, target.pool_max)
            _target_pools[target.code] = pool
            log.info("Target pool %s connected as %s", target.code, target.oracle.user)
        return pool


def close_pools() -> None:
    global _app_pool
    with _lock:
        if _app_pool is not None:
            _app_pool.close(force=True)
            _app_pool = None
        for code, pool in list(_target_pools.items()):
            pool.close(force=True)
            del _target_pools[code]


@contextmanager
def app_conn() -> Iterator[oracledb.Connection]:
    """Connection to the app schema. Commits on success, rolls back on error."""
    if _app_pool is None:
        init_app_pool()
    conn = _app_pool.acquire()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        _app_pool.release(conn)


@contextmanager
def target_conn(target: TargetConfig) -> Iterator[oracledb.Connection]:
    """
    Connection to one ENV/DB target. Never commits.

    The connecting accounts (CHARTER / CHARTER_HR) are not read-only users, so every
    use starts with SET TRANSACTION READ ONLY: any INSERT/UPDATE/DELETE/MERGE that
    somehow got past the SQL guard fails in Oracle with ORA-01456. (DDL is not
    covered by this; the guard rejects DDL and the accounts should eventually be
    replaced by true read-only users, which makes both moot.)
    """
    pool = _target_pool(target)
    conn = pool.acquire()
    try:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
        yield conn
    finally:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        pool.release(conn)


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #

def fetch_all(conn: oracledb.Connection, sql: str, params: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    check_binds(sql, params or {})
    with conn.cursor() as cur:
        cur.execute(sql, params or {})
        cols = [d[0].lower() for d in cur.description]
        rows = cur.fetchall()
    return [dict(zip(cols, _lobs_to_str(r))) for r in rows]


def fetch_one(conn: oracledb.Connection, sql: str, params: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    rows = fetch_all(conn, sql, params)
    return rows[0] if rows else None


LOB_BIND_BYTES = 4000      # a str bind longer than this is typed as a CLOB (python-oracledb would otherwise bind it as LONG,
                           # which Oracle refuses in a statement with a RETURNING clause and past 32 KB in general)


def _type_lobs(cur: Any, params: Dict[str, Any]) -> None:
    """v7.4.1: large text parameters are bound as CLOBs explicitly (skill definitions, traces, briefs, answers)."""
    big = {k: oracledb.DB_TYPE_CLOB for k, v in params.items() if isinstance(v, str) and len(v) > LOB_BIND_BYTES // 4 and len(v.encode("utf-8")) > LOB_BIND_BYTES}
    if big:
        cur.setinputsizes(**big)


# --------------------------------------------------------------------------- #
# v7.4.2: bind hygiene -- the three ways a statement that passes the SQLite sandbox still fails in Oracle
# --------------------------------------------------------------------------- #

# Oracle SQL reserved words (V$RESERVED_WORDS, RESERVED = 'Y'). A bind named after one is ORA-01745 "invalid host/bind
# variable name" -- the statement never reaches the parser, whatever its text. `:desc` was the one that bit.
RESERVED_BIND_NAMES = frozenset("""
access add all alter and any as asc audit between by char check cluster column column_value comment compress connect
create current date decimal default delete desc distinct drop else exclusive exists file float for from grant group
having identified immediate in increment index initial insert integer intersect into is level like lock long maxextents
minus mlslabel mode modify nested_table_id noaudit nocompress not nowait null number of offline on online option or order
pctfree prior public raw rename resource revoke row rowid rownum rows select session set share size smallint start
successful synonym sysdate table then to trigger uid union unique update user validate values varchar varchar2 view
whenever where with""".split())

_BIND = re.compile(r"(?<![:\w'\"]):([A-Za-z_]\w*)")
_QUOTED = re.compile(r"'(?:[^']|'')*'")


def bind_names(sql: str) -> List[str]:
    """The distinct bind names in a statement, in order, ignoring anything inside string literals."""
    seen: List[str] = []
    for name in _BIND.findall(_QUOTED.sub("''", sql)):
        if name not in seen:
            seen.append(name)
    return seen


def check_binds(sql: str, params: Dict[str, Any], strict: bool = False) -> None:
    """Fail fast, with a readable message, on what Oracle would reject anyway:

      - a bind named after a reserved word           -> ORA-01745 (always raised: exact check)
      - a Python bool as a bind value                -> DPY-3002 / ORA-03115 in plain SQL (always raised: exact check)
      - a param with no bind / a bind with no param  -> ORA-01036 / ORA-01008 (raised when strict, else logged, because
                                                        the bind scan is textual and the sandbox is where it is proven)
    """
    bad = [k for k in params if k.lower() in RESERVED_BIND_NAMES]
    if bad:
        raise ValueError(f"bind name(s) {bad} are Oracle reserved words (ORA-01745); rename the placeholder and the key")
    bools = [k for k, v in params.items() if isinstance(v, bool)]
    if bools:
        raise ValueError(f"bind value(s) {bools} are Python bools; bind 1/0 or 'Y'/'N' instead")
    names = set(bind_names(sql))
    extra = sorted(set(params) - names)
    missing = sorted(names - set(params))
    if extra or missing:
        msg = f"bind mismatch: params without a placeholder {extra}, placeholders without a value {missing}"
        if strict:
            raise ValueError(msg)
        log.warning("%s -- %s", msg, sql[:160])


_TOO_LARGE = re.compile(r"ORA-12899:.*?column \"?([\w$#]+)\"?\.\"?([\w$#]+)\"?\.\"?([\w$#]+)\"?.*?actual:\s*(\d+),\s*maximum:\s*(\d+)", re.S)


def clip_bytes(text: str, max_bytes: int) -> str:
    """The longest prefix of `text` that fits `max_bytes` of UTF-8 without splitting a character."""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    return raw[:max_bytes].decode("utf-8", errors="ignore")


def _fit_too_large(exc: BaseException, params: Dict[str, Any]) -> bool:
    """ORA-12899 (value too large for column): the message names the column, the bytes offered and the bytes allowed.
    The VARCHAR2 columns are sized in bytes while the app truncates in characters, so a name with curly quotes or an
    em dash can be 120 characters and 130 bytes. Clip the offending value(s) to the allowed bytes and say so; the caller
    retries. Returns False when nothing in `params` matches, so the original error surfaces."""
    m = _TOO_LARGE.search(str(exc))
    if not m:
        return False
    table, column, actual, maximum = m.group(2), m.group(3), int(m.group(4)), int(m.group(5))
    hit = [k for k, v in params.items() if isinstance(v, str) and len(v.encode("utf-8")) == actual]
    if not hit:
        return False
    for k in hit:
        params[k] = clip_bytes(params[k], maximum)
    log.warning("value clipped to %d bytes for %s.%s (bind %s was %d bytes)", maximum, table, column, hit, actual)
    return True


def _run(cur: Any, sql: str, params: Dict[str, Any]) -> None:
    for _attempt in range(6):
        try:
            cur.execute(sql, params)
            return
        except oracledb.DatabaseError as exc:
            if not _fit_too_large(exc, params):
                raise
    cur.execute(sql, params)


def execute(conn: oracledb.Connection, sql: str, params: Optional[Dict[str, Any]] = None) -> int:
    params = dict(params or {})
    check_binds(sql, params)
    with conn.cursor() as cur:
        _type_lobs(cur, params)
        _run(cur, sql, params)
        return cur.rowcount


def insert_returning_id(conn: oracledb.Connection, sql: str, params: Dict[str, Any], id_col: str) -> int:
    params = dict(params)
    check_binds(sql, params)
    with conn.cursor() as cur:
        _type_lobs(cur, params)
        new_id = cur.var(oracledb.NUMBER)
        _run(cur, f"{sql} RETURNING {id_col} INTO :new_id", {**params, "new_id": new_id})
        return int(new_id.getvalue()[0])


def _lobs_to_str(row: Sequence[Any]) -> Tuple[Any, ...]:
    return tuple(v.read() if isinstance(v, oracledb.LOB) else v for v in row)


def health(check_targets: bool = False) -> Dict[str, Any]:
    result: Dict[str, Any] = {"app_db": False, "targets": {}}
    try:
        with app_conn() as c:
            fetch_one(c, "SELECT 1 AS ok FROM dual")
            result["app_db"] = True
    except Exception as exc:  # noqa: BLE001
        result["app_db_error"] = str(exc)[:200]
    if check_targets:
        for code, t in get_config().targets.items():
            if not t.enabled:
                continue
            try:
                with target_conn(t) as c:
                    fetch_one(c, "SELECT 1 AS ok FROM dual")
                result["targets"][code] = True
            except Exception as exc:  # noqa: BLE001
                result["targets"][code] = f"error: {str(exc)[:200]}"
    return result
