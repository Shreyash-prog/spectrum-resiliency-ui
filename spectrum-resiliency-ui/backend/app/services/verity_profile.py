"""Profile a table as a job: what it holds before any test is planned.

The Verity page used to call one long request (`/ai-reliability/discover`) that sat silent for minutes on a big table. This runs the same read-only
statements as a job with named phases, so the page can show a live clock, a progress bar, the last update and partial results:

  Connecting -> Reading the column list -> Counting rows -> Sampling rows -> Computing column statistics (a few columns at a time) -> Finishing

Everything is SELECT-only on the read-only connection, with the same identifier validation, sensitive-table check, call timeout and row cap as
`ai_reliability_service.discover_table`. Cancel stops the running Oracle statement. Each finished batch of columns is kept as a partial result.
The result has the same shape as the old discover payload, so the profile card needs no change.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Dict, List, Optional

from . import ai_reliability_service as svc
from . import jobs, oracle_metadata
from .sql_safety import assert_not_sensitive, set_call_timeout, validate_identifier

log = logging.getLogger("verity_profile")

PHASES = ["Connecting", "Reading the column list", "Counting rows", "Sampling rows", "Computing column statistics", "Finishing"]
BATCH = 6                                  # columns per statement: small enough to report progress, large enough to stay quick
MAX_COLUMNS = 400
_NUMERIC = ("NUMBER", "FLOAT", "INTEGER", "INT", "DECIMAL", "NUMERIC", "BINARY_FLOAT", "BINARY_DOUBLE", "REAL", "SMALLINT", "DEC", "DOUBLE")


def _is_numeric(dt: Optional[str]) -> bool:
    return (dt or "").upper().startswith(_NUMERIC)


def _pct(n: int, d: int) -> float:
    return round((n / d) * 100.0, 2) if d else 0.0


class _Holder:
    """The Oracle connection that is running right now, so Cancel can stop its statement."""

    def __init__(self) -> None:
        self.conn: Any = None
        self.lock = threading.Lock()

    def set(self, c: Any) -> None:
        with self.lock:
            self.conn = c

    def cancel(self) -> None:
        with self.lock:
            c = self.conn
        if c is not None:
            try:
                c.cancel()
            except Exception:                                      # noqa: BLE001
                pass


def validate(schema: str, table: str, date_col: Optional[str], env: Optional[str] = None, connection: Optional[str] = None, enforce_schemas: bool = True) -> tuple:
    """Checks done BEFORE a job starts, so a bad name is a 400 and not a failed job: identifier syntax, the app's own protected tables, Oracle's system
    schemas, and the schemas this connection may read (the same list the SQL guard uses, `schema_scope` for a '*' service-account connection)."""
    from .. import schema_scope
    from ..database import get_current_env
    from ..resiliency import guarded_sql
    s = validate_identifier(schema, "schema")
    t = validate_identifier(table, "table")
    assert_not_sensitive(s, t)
    if date_col:
        validate_identifier(date_col, "date filter column")
    if schema_scope.is_system(s):
        raise ValueError(f"Schema {s} is an Oracle system schema and cannot be profiled here.")
    if not enforce_schemas:                                        # demo: the synthetic catalog has its own schemas, nothing real is read
        return s, t
    env_u = (env or get_current_env() or "").upper()
    try:
        allowed = guarded_sql.policy(env_u, guarded_sql.resolve_connection(env_u, connection))["allowed_schemas"]
    except guarded_sql.QueryDenied as exc:
        raise ValueError(str(exc)) from exc
    if s not in {a.upper() for a in allowed}:
        raise ValueError(f"Schema {s} is not in the allowed schema list for this connection (a Spectrum setting, available_schemas in config/databases.yaml). "
                         f"Allowed: {guarded_sql.schemas_text(sorted(allowed))}.")
    return s, t


def _log_query(owner: str, env: Optional[str], connection: Optional[str], sql: str, status: str, rows: Optional[int], elapsed_ms: int, error: str = "") -> None:
    """Every statement the profile runs gets a row in the query log, like the other analysis paths (the statements are fixed templates over validated names)."""
    try:
        from ..platform import store
        from ..platform.context import correlation_id
        qid = "Q-" + store.new_id("x")[2:]
        store.exec_("INSERT INTO so_query_log (query_id, at, actor, env, source, purpose, sql_text, status, row_count, elapsed_ms, error, correlation_id, connection) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (qid, time.time(), owner, (env or "").upper() or None, "verity_profile", "Verity: profile a table", sql[:4000],
                                                           status, rows, elapsed_ms, (error or None) and error[:300], correlation_id(), connection))
    except Exception:                                              # noqa: BLE001
        log.warning("profile query log failed")


def run(job: jobs.Job, *, env: Optional[str], connection: Optional[str], schema: str, table: str, sample_size: int = 100,
        date_col: Optional[str] = None, date_start: Optional[str] = None, date_end: Optional[str] = None,
        include_distinct: bool = False, numeric_cast_columns: Optional[List[str]] = None, owner: str = "") -> Dict[str, Any]:
    sample_size = max(1, min(int(sample_size or 100), 500))
    holder = _Holder()
    job.on_cancel(holder.cancel)
    with svc._bind_env(env):                                           # noqa: SLF001
        job.phase("Connecting", 0, 1)
        job.check()
        desc = oracle_metadata.describe_table(schema, table, connection=connection, env=env)
        job.phase("Connecting", 1, 1)
        job.phase("Reading the column list", 0, 1)
        job.check()
        cols: List[Dict[str, Any]] = (desc.get("columns") or [])[:MAX_COLUMNS]
        names = [c["column_name"] for c in cols]
        types = {c["column_name"]: (c.get("data_type") or c.get("dataType") or c.get("type") or "") for c in cols}
        comments = svc._fetch_column_comments(schema, table, connection, env)   # noqa: SLF001
        df = svc._build_date_filter(date_col, date_start, date_end)             # noqa: SLF001
        out: Dict[str, Any] = {
            "env": (env or "").upper() or None, "connection": (connection or "").upper() or None, "schema": schema, "table": table,
            "columns": cols, "column_comments": comments, "primary_keys": desc.get("primary_keys") or [], "row_count_approx": None,
            "sample": [], "null_counts": {}, "distinct_counts_approx": {}, "column_stats": {},
            "date_filter": {"column": df["column"], "start": df["start"], "end": df["end"], "active": df["active"]},
        }
        job.phase("Reading the column list", 1, 1)
        job.event(f"{len(cols)} columns")
        if not cols:
            return out
        fqn = f'"{schema}"."{table}"'
        where = (" WHERE " + df["clause"]) if df["active"] else ""
        params = dict(df["params"])

        def one(sql: str, binds: Dict[str, Any], timeout_ms: Optional[int] = None, many: bool = False):
            job.check()
            t_q = time.time()
            try:
                with svc.data_connection(env, connection) as conn, conn.cursor() as cur:        # noqa: SLF001
                    holder.set(conn)
                    try:
                        if timeout_ms:
                            set_call_timeout(conn, timeout_ms)
                        cur.execute(sql, binds)
                        job.beat()
                        got = cur.fetchall() if many else cur.fetchone()
                    finally:
                        holder.set(None)
            except Exception as exc:                                                  # noqa: BLE001
                _log_query(owner, env, connection, sql, "ERROR", None, int((time.time() - t_q) * 1000), type(exc).__name__)
                raise
            _log_query(owner, env, connection, sql, "OK", (len(got) if many else (1 if got else 0)), int((time.time() - t_q) * 1000))
            return got

        # ---- rows
        job.phase("Counting rows", 0, 1)
        try:
            if df["active"]:
                r = one(f"SELECT COUNT(*) FROM {fqn}{where}", params, svc.DISCOVER_CALL_TIMEOUT_MS)
                out["row_count_approx"] = int(r[0]) if r else 0
            else:
                r = one("SELECT NUM_ROWS FROM ALL_TABLES WHERE OWNER = :o AND TABLE_NAME = :t", {"o": schema, "t": table})
                if r and r[0] is not None:
                    out["row_count_approx"] = int(r[0])
        except jobs.Cancelled:
            raise
        except Exception as exc:                                                   # noqa: BLE001
            if job.cancelled():
                raise jobs.Cancelled()
            log.warning("row count failed for %s.%s: %s", schema, table, type(exc).__name__)
        job.phase("Counting rows", 1, 1)

        # ---- sample
        job.phase("Sampling rows", 0, 1)
        try:
            col_list = ", ".join(f'"{c}"' for c in names)
            sql = f"SELECT {col_list} FROM {fqn}{where}{' AND' if df['active'] else ' WHERE'} ROWNUM <= :n"
            rows = one(sql, {**params, "n": sample_size}, svc.DISCOVER_CALL_TIMEOUT_MS, many=True) or []
            sample = []
            for r in rows:
                d = {}
                for name, val in zip(names, r):
                    d[name] = val if (val is None or isinstance(val, (str, int, float, bool))) else str(val)
                sample.append(d)
            out["sample"] = sample
        except jobs.Cancelled:
            raise
        except Exception as exc:                                                   # noqa: BLE001
            if job.cancelled():
                raise jobs.Cancelled()
            log.warning("sample failed for %s.%s: %s", schema, table, type(exc).__name__)
        job.phase("Sampling rows", 1, 1)

        # ---- statistics, a few columns at a time
        rc = out["row_count_approx"] or 0
        sampled = (not df["active"]) and rc > 5_000_000
        sample_clause = " SAMPLE(1)" if sampled else ""
        if sampled:
            out["null_counts_sampled_pct"] = 1
            out["stats_sampled"] = True
        cast = {str(c).strip().upper() for c in (numeric_cast_columns or [])} & set(names)
        total_cols = len(names)
        job.phase("Computing column statistics", 0, total_cols)
        done = 0
        for i in range(0, total_cols, BATCH):
            chunk = names[i:i + BATCH]
            sel = ["COUNT(*) AS TOTAL_CNT"]
            meta: List[tuple] = []
            for j, c in enumerate(chunk):
                sel.append(f'SUM(CASE WHEN "{c}" IS NULL THEN 1 ELSE 0 END) AS N_{j}')
                meta.append((c, "null"))
                native = _is_numeric(types.get(c))
                if native or c in cast:
                    expr = f'TO_NUMBER("{c}" DEFAULT NULL ON CONVERSION ERROR)' if (c in cast and not native) else f'"{c}"'
                    sel.append(f"SUM(CASE WHEN {expr} < 0 THEN 1 ELSE 0 END) AS G_{j}")
                    meta.append((c, "negative"))
                    sel.append(f"SUM(CASE WHEN {expr} = 0 THEN 1 ELSE 0 END) AS Z_{j}")
                    meta.append((c, "zero"))
                if include_distinct:
                    sel.append(f'APPROX_COUNT_DISTINCT("{c}") AS D_{j}')
                    meta.append((c, "distinct"))
            try:
                vals = list(one(f"SELECT {', '.join(sel)} FROM {fqn}{where}{sample_clause}", params, svc.DISCOVER_CALL_TIMEOUT_MS) or [])
            except jobs.Cancelled:
                raise
            except Exception as exc:                                               # noqa: BLE001
                if job.cancelled():
                    raise jobs.Cancelled()
                log.warning("column statistics failed for %s.%s (%s..): %s", schema, table, chunk[0], type(exc).__name__)
                job.event(f"Could not read statistics for {len(chunk)} column(s); the rest continue")
                done += len(chunk)
                job.phase("Computing column statistics", done, total_cols)
                continue
            if vals:
                total = int(vals[0] or 0)
                got: Dict[tuple, int] = {}
                for k, (c, kind) in enumerate(meta, start=1):
                    got[(c, kind)] = int(vals[k] or 0)
                for c in chunk:
                    nul = got.get((c, "null"), 0)
                    isnum = _is_numeric(types.get(c))
                    e: Dict[str, Any] = {"data_type": types.get(c) or None, "is_numeric": isnum, "numeric_cast_applied": c in cast and not isnum,
                                         "total_rows": total, "null_count": nul, "null_pct": _pct(nul, total),
                                         "negative_count": None, "negative_pct": None, "zero_count": None, "zero_pct": None}
                    if isnum or c in cast:
                        neg, zer = got.get((c, "negative"), 0), got.get((c, "zero"), 0)
                        e.update(negative_count=neg, negative_pct=_pct(neg, total), zero_count=zer, zero_pct=_pct(zer, total))
                    out["column_stats"][c] = e
                    out["null_counts"][c] = nul
                    if include_distinct and (c, "distinct") in got:
                        out["distinct_counts_approx"][c] = got[(c, "distinct")]
                    job.keep({"column": c, "null_pct": e["null_pct"], "null_count": nul, "is_numeric": isnum,
                              "negative_count": e["negative_count"], "zero_count": e["zero_count"], "distinct": out["distinct_counts_approx"].get(c),
                              "total_rows": total})
            done += len(chunk)
            job.phase("Computing column statistics", done, total_cols)

        job.phase("Finishing", 0, 1)
        job.phase("Finishing", 1, 1)
        return out


# ------------------------------------------------------------------ demo: the same phases and partial results, from the demo catalog
def run_demo(job: jobs.Job, *, env: Optional[str], connection: Optional[str], schema: str, table: str, sample_size: int = 100, **_: Any) -> Dict[str, Any]:
    from ..demo import analytics as demo
    pause = 0.5                                                    # demo only: slow enough to watch the steps
    job.phase("Connecting", 0, 1); time.sleep(pause); job.check(); job.phase("Connecting", 1, 1)
    job.phase("Reading the column list", 0, 1)
    meta = demo.ai_discover(env, connection, schema, table, sample_size)
    time.sleep(pause); job.phase("Reading the column list", 1, 1)
    job.phase("Counting rows", 0, 1); time.sleep(pause); job.check(); job.phase("Counting rows", 1, 1)
    job.phase("Sampling rows", 0, 1); time.sleep(pause); job.check(); job.phase("Sampling rows", 1, 1)
    cols = meta.get("columns") or []
    stats = meta.get("column_stats") or {}
    job.phase("Computing column statistics", 0, len(cols))
    for i, c in enumerate(cols, start=1):
        job.check()
        time.sleep(0.18)
        name = c.get("column_name")
        s = stats.get(name) or {}
        job.keep({"column": name, "null_pct": s.get("null_pct"), "null_count": s.get("null_count"), "is_numeric": s.get("is_numeric"),
                  "negative_count": s.get("negative_count"), "zero_count": s.get("zero_count"), "distinct": (meta.get("distinct_counts_approx") or {}).get(name),
                  "total_rows": s.get("total_rows")})
        job.phase("Computing column statistics", i, len(cols))
    job.phase("Finishing", 0, 1); job.phase("Finishing", 1, 1)
    return meta


# ------------------------------------------------------------------ history (for "usually about N s" after three runs) and starting the job
def _hist_path():
    from . import field_registry
    return field_registry.state_dir() / "verity_profile_history.json"


def history(owner: str) -> List[float]:
    from . import state_json
    try:
        return [float(x) for x in (state_json.read(_hist_path()).get((owner or "").lower()) or [])]
    except Exception:                                              # noqa: BLE001
        return []


def _record(owner: str, seconds: float) -> None:
    from . import state_json
    key = (owner or "").lower()

    def fn(d: Dict[str, Any]) -> Dict[str, Any]:
        d[key] = ([*(d.get(key) or []), round(seconds, 1)])[-20:]
        return d
    try:
        state_json.update(_hist_path(), fn)
    except Exception:                                              # noqa: BLE001
        log.warning("could not save profile history")


def expected_s(owner: str) -> Optional[float]:
    return jobs.expected_duration(history(owner))


def _audit(owner: str, env: Optional[str], schema: str, table: str, outcome: str, detail: Dict[str, Any]) -> None:
    try:
        from ..platform import store
        store.audit("analysis", "verity.profile", actor=owner, env=env, object_type="table", object_id=f"{schema}.{table}", outcome=outcome, detail=detail)
    except Exception:                                              # noqa: BLE001
        log.warning("profile audit failed")


def start(owner: str, *, demo_mode: bool, env: Optional[str], connection: Optional[str], schema: str, table: str, sample_size: int = 100,
          date_col: Optional[str] = None, date_start: Optional[str] = None, date_end: Optional[str] = None, include_distinct: bool = False,
          numeric_cast_columns: Optional[List[str]] = None) -> jobs.Job:
    """Start the profile as a job owned by `owner`. Raises ValueError for a bad identifier, jobs.TooManyJobs for too many running jobs."""
    s, t = validate(schema, table, date_col, env=env, connection=connection, enforce_schemas=not demo_mode)

    def work(job: jobs.Job) -> Dict[str, Any]:
        t0 = time.time()
        try:
            if demo_mode:
                res = run_demo(job, env=env, connection=connection, schema=s, table=t, sample_size=sample_size)
            else:
                res = run(job, env=env, connection=connection, schema=s, table=t, sample_size=sample_size, date_col=date_col, date_start=date_start,
                          date_end=date_end, include_distinct=include_distinct, numeric_cast_columns=numeric_cast_columns, owner=owner)
        except jobs.Cancelled:
            _audit(owner, env, s, t, "CANCELLED", {"seconds": round(time.time() - t0, 1)})
            raise
        except Exception as exc:                                   # noqa: BLE001
            _audit(owner, env, s, t, "FAILED", {"seconds": round(time.time() - t0, 1), "error": type(exc).__name__})
            raise
        dt = time.time() - t0
        if not demo_mode:
            _record(owner, dt)
        _audit(owner, env, s, t, "OK", {"seconds": round(dt, 1), "columns": len(res.get("columns") or []), "demo": demo_mode})
        return res

    return jobs.start("verity_profile", owner, PHASES, work, meta={"label": "Verity: profiling a table", "path": "/ai/reliability"})
