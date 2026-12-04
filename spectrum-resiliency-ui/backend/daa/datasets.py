"""
Datasets: query results kept on the server, referred to by name.

    <uploads_dir>/u<user>/c<conversation>/ds/<name>.parquet   typed rows (Parquet)
    <uploads_dir>/u<user>/c<conversation>/ds/<name>.json      metadata + profile

Why: for charts, files and long analyses the rows should not travel through Claude's
context. `extract` runs an Oracle query and stores the full result (up to extract_max_rows);
Claude receives a *profile* (columns, types, row count, sample, per-column stats) and then
refers to the dataset by name in render_chart / create_file / analyze.

`analyze` runs DuckDB SQL over the conversation's datasets, in memory, with file system and
network access disabled, and stores the result as another dataset.
"""
from __future__ import annotations

import datetime as dt
import decimal
import json
import logging
import os
import tempfile
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import db, tools
from .config import TargetConfig, get_config

log = logging.getLogger("daa.datasets")

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
SAMPLE_ROWS = 8
TOP_VALUES = 6
MAX_CHART_POINTS = 2000



def _ensure_cwd() -> None:
    """DuckDB asks the operating system for the current folder when it starts and fails with 'Could not get working directory' when that folder
    was deleted under the process (the per-person work folder is empty, and a clean-up of empty folders removed it mid-run). Move to a folder
    that exists; never raises."""
    try:
        os.getcwd()
        return
    except OSError:
        pass
    for cand in (os.environ.get("DAA_HOME"), os.environ.get("TMPDIR"), tempfile.gettempdir(), "/"):
        try:
            if cand and os.path.isdir(cand):
                os.chdir(cand)
                return
        except OSError:
            continue


class DatasetError(ValueError):
    """Safe to show to Claude and the user."""


# --------------------------------------------------------------------------- #
# Paths and names
# --------------------------------------------------------------------------- #

def clean_name(name: str) -> str:
    n = re.sub(r"[^a-z0-9_]+", "_", (name or "").strip().lower()).strip("_")[:40]
    if not n or not n[0].isalpha():
        n = "ds_" + n
    if not NAME_RE.match(n):
        raise DatasetError("Dataset names use letters, digits and underscores, starting with a letter (max 40 chars)")
    return n


def _dir(user_id: int, conversation_id: int) -> Path:
    d = get_config().uploads_dir / f"u{user_id}" / f"c{conversation_id}" / "ds"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def _paths(user_id: int, conversation_id: int, name: str):
    d = _dir(user_id, conversation_id)
    return d / f"{name}.parquet", d / f"{name}.json"


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #

def _to_arrow(columns: List[str], rows: List[List[Any]]):
    """Build an Arrow table; columns that will not infer cleanly fall back to strings."""
    import pyarrow as pa
    cols = {}
    seen = set()
    for i, c in enumerate(columns):
        base = re.sub(r"[^A-Za-z0-9_]+", "_", str(c)).strip("_") or f"col{i}"
        name = base
        k = 2
        while name.lower() in seen:
            name = f"{base}_{k}"; k += 1
        seen.add(name.lower())
        values = [r[i] if i < len(r) else None for r in rows]
        try:
            arr = pa.array(values)
        except (pa.ArrowInvalid, pa.ArrowTypeError, TypeError):
            arr = pa.array([None if v is None else (v.isoformat() if isinstance(v, (dt.date, dt.datetime)) else str(v)) for v in values], pa.string())
        if pa.types.is_null(arr.type):
            arr = pa.array([None] * len(values), pa.string())
        cols[name] = arr
    return pa.table(cols) if cols else pa.table({"empty": pa.array([], pa.string())})


def _write(user_id: int, conversation_id: int, name: str, table, meta: Dict[str, Any]) -> Dict[str, Any]:
    import pyarrow.parquet as pq
    s = get_config().settings
    pq_path, meta_path = _paths(user_id, conversation_id, name)
    tmp = pq_path.with_name(f"{pq_path.name}.{os.getpid()}.{time.time_ns()}.tmp")       # written whole, then swapped in: a chart reading the dataset at that moment never sees half a file
    try:
        pq.write_table(table, tmp, compression="zstd")
        os.chmod(tmp, 0o600)
        os.replace(tmp, pq_path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    total = sum(p.stat().st_size for p in pq_path.parent.glob("*.parquet"))
    if total > s.dataset_max_total_mb * 1024 * 1024:
        pq_path.unlink(missing_ok=True)
        raise DatasetError(f"This conversation's datasets exceed {s.dataset_max_total_mb} MB; delete some with delete_dataset")
    prof = profile(pq_path)
    meta = {**meta, "name": name, "size_bytes": pq_path.stat().st_size, "created_at": dt.datetime.now().isoformat(timespec="seconds"),
            **prof}
    meta_path.write_text(json.dumps(meta, default=str, ensure_ascii=False), encoding="utf-8")
    os.chmod(meta_path, 0o600)
    return meta


def profile(pq_path: Path) -> Dict[str, Any]:
    """Columns, types, row count, a small sample and per-column stats, computed by DuckDB."""
    import duckdb
    _ensure_cwd()
    con = duckdb.connect(database=":memory:")
    try:
        con.execute("CREATE TABLE t AS SELECT * FROM read_parquet(?)", [str(pq_path)])
        con.execute("SET enable_external_access=false")
        n = con.execute("SELECT COUNT(*) FROM t").fetchone()[0]
        cols = con.execute("DESCRIBE t").fetchall()           # name, type, null, key, default, extra
        sample = con.execute(f"SELECT * FROM t LIMIT {SAMPLE_ROWS}").fetchall()
        stats = []
        for c in cols:
            cname, ctype = c[0], c[1]
            q = f'"{cname}"'
            st: Dict[str, Any] = {"name": cname, "type": ctype}
            try:
                nulls, distinct = con.execute(f"SELECT COUNT(*) - COUNT({q}), approx_count_distinct({q}) FROM t").fetchone()
                st["nulls"] = int(nulls); st["distinct"] = int(distinct)
                if any(k in ctype for k in ("INT", "DOUBLE", "DECIMAL", "FLOAT", "HUGEINT", "DATE", "TIMESTAMP")):
                    mn, mx = con.execute(f"SELECT MIN({q}), MAX({q}) FROM t").fetchone()
                    st["min"], st["max"] = _js(mn), _js(mx)
                if distinct <= 50 and n > 0:
                    top = con.execute(f"SELECT {q}, COUNT(*) AS c FROM t GROUP BY 1 ORDER BY c DESC NULLS LAST LIMIT {TOP_VALUES}").fetchall()
                    st["top_values"] = [[_js(v), int(k)] for v, k in top]
            except Exception as exc:  # noqa: BLE001
                st["note"] = f"stats unavailable: {str(exc)[:80]}"
            stats.append(st)
        return {"row_count": int(n), "columns": [c[0] for c in cols], "types": [c[1] for c in cols],
                "sample": [[_js(v) for v in r] for r in sample], "stats": stats}
    finally:
        con.close()


def _js(v: Any) -> Any:
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")[:200]
    if isinstance(v, str) and len(v) > 300:
        return v[:300] + "…"
    return v


# --------------------------------------------------------------------------- #
# Public operations
# --------------------------------------------------------------------------- #

def extract(user_id: int, conversation_id: int, target: TargetConfig, name: str, sql: str, purpose: str,
            max_rows: Optional[int] = None) -> Dict[str, Any]:
    """Run an Oracle SELECT (guarded, read-only) and store the full result as a dataset."""
    s = get_config().settings
    name = clean_name(name)
    cap = min(int(max_rows or s.extract_max_rows), s.extract_max_rows)
    qr = tools.run_query(target, sql, purpose, row_cap=cap, timeout_sec=s.extract_timeout_sec, raw_values=True)
    query_id = log_query(user_id, conversation_id, target, qr, purpose, kind="EXTRACT", dataset=name)
    if qr.error:
        return {"error": qr.error, "status": qr.status, "sql": qr.sql, "query_id": query_id}
    table = _to_arrow(qr.columns, qr.rows)
    meta = _write(user_id, conversation_id, name, table,
                  {"kind": "extract", "env": target.env, "db": target.db, "sql": qr.sql, "purpose": purpose,
                   "truncated": qr.truncated, "elapsed_ms": qr.elapsed_ms, "query_id": query_id})
    return summary(meta)


def from_rows(user_id: int, conversation_id: int, name: str, columns: List[str], rows: List[List[Any]], purpose: str = "",
              source: str = "") -> Dict[str, Any]:
    """Store rows that came from a document (sheet, CSV, Word table) as a dataset; kind 'document'."""
    s = get_config().settings
    name = clean_name(name)
    if not columns:
        raise DatasetError("The table has no columns")
    rows = rows[: s.extract_max_rows]
    # mixed cells: numbers stored as text in spreadsheets become numbers when every non-empty value parses
    fixed: List[List[Any]] = []
    for r in rows:
        fixed.append([_coerce(v) for v in r])
    table = _to_arrow([str(c) for c in columns], fixed)
    meta = _write(user_id, conversation_id, name, table, {"kind": "document", "purpose": purpose, "source": source, "truncated": False, "elapsed_ms": 0})
    return summary(meta)


def _coerce(v: Any) -> Any:
    if isinstance(v, str):
        t = v.strip()
        if re.fullmatch(r"-?\d{1,15}", t):
            return int(t)
        if re.fullmatch(r"-?\d*\.\d+", t):
            return float(t)
    return v


DUCK_HINTS = ("dates: date_trunc('week'|'month'|'day', col), col + INTERVAL 4 WEEK, col - INTERVAL '7 days', strftime(col, '%Y-%m'), "
              "CAST(x AS DATE); nulls: coalesce(); strings: str_split, regexp_matches, lower(); top-N: LIMIT n; window functions as in Postgres; "
              "quote mixed-case column names with double quotes.")


def _to_duckdb_dialect(sql: str) -> Optional[str]:
    try:
        import sqlglot
        out = sqlglot.transpile(sql, read="oracle", write="duckdb")[0]
        out = re.sub(r"\bTRUNC\(([^(),]+)\)", r"DATE_TRUNC('day', \1)", out)
        out = out.replace("DATE_TRUNC('IW'", "DATE_TRUNC('week'").replace("DATE_TRUNC('MM'", "DATE_TRUNC('month'").replace("DATE_TRUNC('YYYY'", "DATE_TRUNC('year'").replace("DATE_TRUNC('Q'", "DATE_TRUNC('quarter'")
        return out
    except Exception:  # noqa: BLE001
        return None


def analyze(user_id: int, conversation_id: int, name: str, sql: str, purpose: str = "") -> Dict[str, Any]:
    """DuckDB SQL over this conversation's datasets (each dataset is a table of that name)."""
    import duckdb
    _ensure_cwd()
    s = get_config().settings
    name = clean_name(name)
    _check_select(sql)
    metas = list_all(user_id, conversation_id)
    if not metas:
        return {"error": "No datasets in this conversation yet; use extract first"}
    con = duckdb.connect(database=":memory:")
    started = time.perf_counter()
    try:
        for m in metas:
            pq_path, _ = _paths(user_id, conversation_id, m["name"])
            con.execute(f'CREATE TABLE "{m["name"]}" AS SELECT * FROM read_parquet(?)', [str(pq_path)])
        con.execute("SET enable_external_access=false")
        timer = threading.Timer(s.analyze_timeout_sec, con.interrupt)
        timer.start()
        rewritten = None
        try:
            try:
                rel = con.execute(sql)
            except (duckdb.ParserException, duckdb.BinderException, duckdb.CatalogException) as first:
                # Oracle habits (TRUNC(dt,'MM'), NVL, SYSDATE, INTERVAL '7' DAY, ADD_MONTHS, FETCH FIRST...) are transpiled
                # once; if that runs, the result carries a note so the model learns the dialect
                alt = _to_duckdb_dialect(sql)
                if not alt or alt.strip() == sql.strip():
                    raise first
                try:
                    rel = con.execute(alt)
                    rewritten = alt
                except duckdb.Error:
                    raise first
            table = rel.to_arrow_table() if hasattr(rel, "to_arrow_table") else rel.fetch_arrow_table()
        finally:
            timer.cancel()
    except duckdb.InterruptException:
        return {"error": f"analyze timed out after {s.analyze_timeout_sec}s; simplify the SQL"}
    except duckdb.Error as exc:
        msg = str(exc).splitlines()[0][:400]
        return {"error": f"DuckDB error: {msg}", "hint": "Datasets are tables named exactly as listed by list_datasets; column names are as shown in "
                                                         "their profiles. analyze runs DuckDB SQL, not Oracle: " + DUCK_HINTS}
    finally:
        con.close()
    if rewritten:
        sql = rewritten
    elapsed = int((time.perf_counter() - started) * 1000)
    truncated = table.num_rows > s.extract_max_rows
    if truncated:
        table = table.slice(0, s.extract_max_rows)
    meta = _write(user_id, conversation_id, name, table,
                  {"kind": "analyze", "sql": sql, "purpose": purpose, "truncated": truncated, "elapsed_ms": elapsed,
                   "inputs": [m["name"] for m in metas if re.search(r'(?<![\w"])' + re.escape(m["name"]) + r'(?![\w"])', sql, re.I)]
                             or [m["name"] for m in metas]})
    log_query(user_id, conversation_id, None, None, purpose, kind="ANALYZE", dataset=name, duck_sql=sql,
              row_count=meta["row_count"], elapsed_ms=elapsed)
    if rewritten:
        meta = dict(meta); meta["dialect_note"] = "your SQL used Oracle syntax; it was rewritten for DuckDB and ran as: " + rewritten[:600]
    return summary(meta)


def _check_select(sql: str) -> None:
    import sqlglot
    from sqlglot import exp
    txt = (sql or "").strip().rstrip(";")
    if not txt:
        raise DatasetError("Empty SQL")
    try:
        tree = sqlglot.parse_one(txt, read="duckdb")
    except Exception as exc:  # noqa: BLE001
        raise DatasetError(f"SQL could not be parsed as DuckDB SQL: {str(exc)[:200]}")
    if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        raise DatasetError("analyze accepts a single SELECT (WITH ... SELECT is fine)")
    banned = (exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Alter, exp.Command, exp.Copy)
    for node in tree.walk():
        if isinstance(node, banned):
            raise DatasetError("Only read-only SELECT statements are allowed in analyze")


def summary(meta: Dict[str, Any]) -> Dict[str, Any]:
    """What Claude gets back: everything except the rows."""
    keys = ("name", "kind", "row_count", "columns", "types", "sample", "stats", "truncated", "elapsed_ms", "purpose",
            "sql", "env", "db", "inputs", "size_bytes", "created_at", "query_id", "source")
    out = {k: meta[k] for k in keys if k in meta}
    if meta.get("truncated"):
        out["note"] = (f"Capped at {meta['row_count']} rows; the real result is larger. Aggregate or filter in the "
                       "SQL if completeness matters.")
    out["usage"] = (f'Refer to it as "{meta["name"]}" in analyze (table name), render_chart ({{"dataset": ...}}) '
                    f'and create_file ({{"dataset": ...}}). dataset_rows pages through the rows if you must read them.')
    return out


def list_all(user_id: int, conversation_id: int) -> List[Dict[str, Any]]:
    d = _dir(user_id, conversation_id)
    out = []
    for meta_path in sorted(d.glob("*.json"), key=lambda p: p.stat().st_mtime):
        try:
            out.append(json.loads(meta_path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return out


def brief_list(user_id: int, conversation_id: int) -> List[Dict[str, Any]]:
    return [{"name": m["name"], "kind": m.get("kind"), "rows": m.get("row_count"), "columns": m.get("columns"),
             "purpose": m.get("purpose", ""), "truncated": m.get("truncated", False), "created_at": m.get("created_at")}
            for m in list_all(user_id, conversation_id)]


# v7.1 recipes: the MCP server sets this to its target so a dataset whose parquet expired is re-extracted from the
# SELECT that made it (daa_query_log) the moment something asks for it. None = no re-hydration (API process).
REHYDRATE_TARGET: Optional[TargetConfig] = None
_REHYDRATING: set = set()


def get_meta(user_id: int, conversation_id: int, name: str, rehydrate: bool = True) -> Optional[Dict[str, Any]]:
    try:
        name = clean_name(name)
    except DatasetError:
        return None
    _, meta_path = _paths(user_id, conversation_id, name)
    try:
        return json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass
    if rehydrate and REHYDRATE_TARGET is not None:
        key = (user_id, conversation_id, name)
        if key not in _REHYDRATING:
            _REHYDRATING.add(key)
            try:
                res = rehydrate_dataset(user_id, conversation_id, REHYDRATE_TARGET, name)
            finally:
                _REHYDRATING.discard(key)
            if res and not res.get("error"):
                try:
                    return json.loads(meta_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    return None
    return None


def recipe(user_id: int, conversation_id: int, name: str) -> Optional[Dict[str, Any]]:
    """The newest successful EXTRACT that produced this dataset: its SQL, target, purpose, pin."""
    try:
        with db.app_conn() as conn:
            row = db.fetch_one(conn, "SELECT query_id, env_code, db_code, sql_text, purpose, row_count, pinned, executed_at FROM daa_query_log "
                                     "WHERE user_id = :u AND conversation_id = :c AND dataset_name = :n AND kind = 'EXTRACT' AND status = 'OK' "
                                     "ORDER BY executed_at DESC, query_id DESC FETCH FIRST 1 ROWS ONLY", {"u": user_id, "c": conversation_id, "n": name[:40]})
    except Exception as exc:  # noqa: BLE001
        log.info("recipe lookup failed: %s", exc)
        return None
    if not row:
        return None
    sql = row["sql_text"]
    return {"query_id": int(row["query_id"]), "env": row["env_code"], "db": row["db_code"], "sql": sql.read() if hasattr(sql, "read") else str(sql),
            "purpose": row.get("purpose") or "", "row_count": row.get("row_count"), "pinned": row.get("pinned") == "Y", "executed_at": str(row.get("executed_at"))[:19]}


def rehydrate_dataset(user_id: int, conversation_id: int, target: TargetConfig, name: str) -> Optional[Dict[str, Any]]:
    """Re-run the stored SELECT (same guard, same row cap) and store the rows again under the same name. Only for the
    target the recipe was extracted from: a dataset is never silently refilled from another database."""
    try:
        name = clean_name(name)
    except DatasetError:
        return None
    r = recipe(user_id, conversation_id, name)
    if not r:
        return None
    if (r["env"], r["db"]) != (target.env, target.db):
        return {"error": f"dataset {name!r} was extracted from {r['env']}/{r['db']}, not {target.env}/{target.db}; extract it again here"}
    log.info("re-hydrating dataset %s for u%s/c%s from query %s", name, user_id, conversation_id, r["query_id"])
    out = extract(user_id, conversation_id, target, name, r["sql"], (r["purpose"] or f"re-hydrate {name}")[:400])
    if not out.get("error"):
        out["rehydrated_from_query_id"] = r["query_id"]
        out["note"] = "rows re-extracted from the SQL that made this dataset (its file had expired); figures may differ if the data moved"
        if r["pinned"]:
            pin(user_id, conversation_id, name, True)
    return out


def pin(user_id: int, conversation_id: int, name: str, pinned: bool = True) -> Dict[str, Any]:
    """Keep a dataset's rows for `pin_days` instead of `dataset_ttl_hours`; the recipe is kept either way."""
    try:
        name = clean_name(name)
    except DatasetError as exc:
        return {"error": str(exc)}
    meta = get_meta(user_id, conversation_id, name)
    if not meta:
        return {"error": f"No dataset named {name!r} in this conversation"}
    try:
        with db.app_conn() as conn:
            n = db.execute(conn, "UPDATE daa_query_log SET pinned = :p WHERE user_id = :u AND conversation_id = :c AND dataset_name = :n AND kind = 'EXTRACT' AND status = 'OK'",
                           {"p": "Y" if pinned else "N", "u": user_id, "c": conversation_id, "n": name[:40]})
    except Exception as exc:  # noqa: BLE001
        return {"error": f"pin not recorded: {str(exc)[:160]}"}
    days = get_config().settings.pin_days
    meta["pinned"] = pinned
    try:
        _, meta_path = _paths(user_id, conversation_id, name)
        meta_path.write_text(json.dumps(meta, default=str), encoding="utf-8")
    except OSError:
        pass
    return {"name": name, "pinned": pinned, "kept_for": f"{days} days" if pinned else f"{get_config().settings.dataset_ttl_hours} h of inactivity",
            "recipe_rows": n, "note": "pinned or not, the SELECT that made it is kept and the rows are re-extracted on demand" if n else
            "no EXTRACT recipe found for this dataset (built from rows, not SQL): only the pin on its file applies"}


def pinned_conversations() -> Dict[Tuple[int, int], set]:
    """{(user_id, conversation_id): {dataset names}} currently pinned (one indexed query for the purger)."""
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT DISTINCT user_id, conversation_id, dataset_name FROM daa_query_log WHERE pinned = 'Y' AND kind = 'EXTRACT'")
    except Exception as exc:  # noqa: BLE001
        log.info("pinned lookup failed: %s", exc)
        return {}
    out: Dict[Tuple[int, int], set] = {}
    for r in rows:
        if r.get("conversation_id") is None:
            continue
        out.setdefault((int(r["user_id"]), int(r["conversation_id"])), set()).add(str(r["dataset_name"]))
    return out


def rows(user_id: int, conversation_id: int, name: str, offset: int = 0, limit: int = 100) -> Dict[str, Any]:
    import duckdb
    _ensure_cwd()
    meta = get_meta(user_id, conversation_id, name)
    if not meta:
        return {"error": f"No dataset named {name!r} in this conversation"}
    pq_path, _ = _paths(user_id, conversation_id, meta["name"])
    offset = max(0, int(offset or 0)); limit = max(1, min(int(limit or 100), 500))
    con = duckdb.connect(database=":memory:")
    try:
        data = con.execute("SELECT * FROM read_parquet(?) LIMIT ? OFFSET ?", [str(pq_path), limit, offset]).fetchall()
    finally:
        con.close()
    return {"name": meta["name"], "columns": meta["columns"], "offset": offset, "returned": len(data),
            "total_rows": meta["row_count"], "has_more": offset + limit < meta["row_count"],
            "rows": [[_js(v) for v in r] for r in data]}


def read_table(user_id: int, conversation_id: int, name: str):
    """Arrow table of a dataset (for renderers)."""
    import pyarrow.parquet as pq
    meta = get_meta(user_id, conversation_id, name)
    if not meta:
        raise DatasetError(f"No dataset named {name!r} in this conversation")
    pq_path, _ = _paths(user_id, conversation_id, meta["name"])
    return pq.read_table(pq_path)


def columns_rows(user_id: int, conversation_id: int, name: str, max_rows: Optional[int] = None):
    """(columns, rows) with JSON-safe values, for create_file and charts."""
    t = read_table(user_id, conversation_id, name)
    if max_rows is not None:
        t = t.slice(0, max_rows)
    cols = t.column_names
    data = t.to_pylist()
    return cols, [[_js(r[c]) for c in cols] for r in data]


def to_csv_bytes(user_id: int, conversation_id: int, name: str) -> bytes:
    import csv
    import io
    cols, data = columns_rows(user_id, conversation_id, name)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for r in data:
        w.writerow(["" if v is None else v for v in r])
    return buf.getvalue().encode("utf-8")


def delete(user_id: int, conversation_id: int, name: str) -> bool:
    meta = get_meta(user_id, conversation_id, name)
    if not meta:
        return False
    for p in _paths(user_id, conversation_id, meta["name"]):
        try:
            p.unlink()
        except OSError:
            pass
    return True


def delete_all(user_id: int, conversation_id: int) -> None:
    d = get_config().uploads_dir / f"u{user_id}" / f"c{conversation_id}" / "ds"
    if d.is_dir():
        for p in d.iterdir():
            try:
                p.unlink()
            except OSError:
                pass


# --------------------------------------------------------------------------- #
# Chart data from a dataset
# --------------------------------------------------------------------------- #

def chart_data(user_id: int, conversation_id: int, spec: Dict[str, Any]) -> Dict[str, Any]:
    """Turn {"dataset", "x", "series": [{"name", "y"}] | "y": [...], "series_by": col} into
    labels + series values for validate_chart. Scatter: x and y numeric columns."""
    name = spec.get("dataset")
    cols, data = columns_rows(user_id, conversation_id, name, max_rows=MAX_CHART_POINTS + 1)
    if len(data) > MAX_CHART_POINTS:
        raise DatasetError(f"Dataset {name} has more than {MAX_CHART_POINTS} rows; aggregate it with analyze before charting")
    if not data:
        raise DatasetError(f"Dataset {name} has 0 rows, so there is nothing to chart. Check the query or the filter that built it; do not add an empty chart.")
    idx = {c.lower(): i for i, c in enumerate(cols)}

    def col(cname: Any) -> int:
        if isinstance(cname, str) and cname.strip().startswith("["):   # '["MRR_PCT"]' sent as text
            try:
                cname = json.loads(cname)
            except ValueError:
                pass
        if isinstance(cname, (list, tuple)) and len(cname) == 1:       # ["MRR_PCT"] for one measure means that column
            cname = cname[0]
        i = idx.get(str(cname).strip().strip('"').lower())
        if i is None:
            raise DatasetError(f"Column {cname!r} is not in dataset {name}; columns: {', '.join(cols)}")
        return i

    out = {k: v for k, v in spec.items() if k not in ("dataset", "x", "y", "series", "series_by", "value", "name", "parent", "source", "target")}
    ctype = str(spec.get("type", "bar")).lower()
    if ctype == "heatmap":
        # pivot: x (columns), y (rows), value -> matrix
        xi = col(spec.get("x") or cols[0]); yi = col(spec.get("y") or cols[1]); vi = col(spec.get("value") or spec.get("v") or cols[2] if len(cols) > 2 else cols[-1])
        xs: List[str] = []; ys: List[str] = []; cell: Dict[tuple, Any] = {}
        for r in data:
            lx, ly = str(r[xi]), str(r[yi])
            if lx not in xs:
                xs.append(lx)
            if ly not in ys:
                ys.append(ly)
            cell[(ly, lx)] = r[vi]
        if len(xs) > 400 or len(ys) > 400:
            raise DatasetError("heatmap needs at most 400 distinct x and y values; aggregate first")
        out["labels"] = xs; out["y_labels"] = ys
        out["series"] = [{"name": str(spec.get("value") or "value"), "values": [[cell.get((ly, lx)) for lx in xs] for ly in ys]}]
        return out
    if ctype in ("treemap", "sunburst"):
        ni = col(spec.get("name") or spec.get("x") or cols[0]); vi = col(spec.get("value") or spec.get("y") or cols[1])
        pi = col(spec["parent"]) if spec.get("parent") else None
        if pi is None:
            out["data"] = [{"name": str(r[ni]), "value": r[vi]} for r in data[:500]]
        else:
            groups: Dict[str, List[Dict[str, Any]]] = {}
            for r in data[:2000]:
                groups.setdefault(str(r[pi]), []).append({"name": str(r[ni]), "value": r[vi]})
            out["data"] = [{"name": g, "children": ch} for g, ch in groups.items()]
        return out
    if ctype == "sankey":
        si = col(spec.get("source") or cols[0]); ti = col(spec.get("target") or cols[1]); vi = col(spec.get("value") or cols[2] if len(cols) > 2 else cols[-1])
        out["links"] = [{"source": str(r[si]), "target": str(r[ti]), "value": r[vi]} for r in data[:500]]
        return out
    if ctype in ("pie", "doughnut", "funnel", "gauge") and not spec.get("series") and not spec.get("series_by"):
        xi = col(spec.get("x") or spec.get("name") or cols[0]); vi = col(spec.get("y") or spec.get("value") or cols[1])
        out["labels"] = [str(r[xi]) for r in data]; out["series"] = [{"name": str(spec.get("y") or spec.get("value") or "value"), "values": [r[vi] for r in data]}]
        return out
    xi = col(spec.get("x") or cols[0])
    if ctype == "scatter":
        ys = spec.get("y") if isinstance(spec.get("y"), list) else [spec.get("y")]
        out["series"] = [{"name": str(y), "values": [[r[xi], r[col(y)]] for r in data]} for y in ys if y]
        return out
    if spec.get("series_by"):
        gi = col(spec["series_by"]); yi = col(spec.get("y") if isinstance(spec.get("y"), str) else (spec.get("y") or [None])[0])
        labels = []
        groups: Dict[str, Dict[str, Any]] = {}
        for r in data:
            lx = str(r[xi])
            if lx not in labels:
                labels.append(lx)
            groups.setdefault(str(r[gi]), {})[lx] = r[yi]
        out["labels"] = labels
        out["series"] = [{"name": g, "values": [vals.get(lx) for lx in labels]} for g, vals in groups.items()][:12]
        return out
    series_spec = spec.get("series")
    if not series_spec:
        ys = spec.get("y") if isinstance(spec.get("y"), list) else [spec.get("y")]
        series_spec = [{"name": str(y), "y": y} for y in ys if y]
    out["labels"] = [str(r[xi]) for r in data]
    out["series"] = []
    for sdef in series_spec:
        yi = col(sdef.get("y") or sdef.get("name"))
        entry = {"name": str(sdef.get("name") or sdef.get("y")), "values": [r[yi] for r in data]}
        if sdef.get("type"):
            entry["type"] = sdef["type"]
        out["series"].append(entry)
    return out


# --------------------------------------------------------------------------- #
# Query log (shared with run_query) and query memory
# --------------------------------------------------------------------------- #

def log_query(user_id: int, conversation_id: Optional[int], target: Optional[TargetConfig], qr: Any, purpose: str,
              kind: str = "QUERY", dataset: str = "", duck_sql: str = "", row_count: int = 0, elapsed_ms: int = 0) -> Optional[int]:
    try:
        with db.app_conn() as conn:
            return db.insert_returning_id(
                conn,
                "INSERT INTO daa_query_log (user_id, conversation_id, env_code, db_code, sql_text, status, error_text, "
                "row_count, truncated, elapsed_ms, purpose, kind, dataset_name) "
                "VALUES (:u, :c, :e, :d, :s, :st, :err, :rc, :tr, :ms, :p, :k, :ds)",
                {"u": user_id, "c": conversation_id, "e": target.env if target else "LOCAL", "d": target.db if target else "DUCKDB",
                 "s": qr.sql if qr else duck_sql, "st": qr.status if qr else "OK", "err": ((qr.error or "")[:2000] or None) if qr else None,
                 "rc": qr.row_count if qr else row_count, "tr": ("Y" if qr.truncated else "N") if qr else "N",
                 "ms": qr.elapsed_ms if qr else elapsed_ms, "p": (purpose or "")[:400], "k": kind, "ds": dataset[:40] or None},
                "query_id")
    except Exception as exc:  # noqa: BLE001
        log.warning("Could not write query log: %s", exc)
        return None


_STOP = {"the", "a", "an", "of", "for", "by", "and", "or", "in", "on", "to", "with", "from", "select", "where", "group",
         "order", "count", "sum", "as", "is", "not", "null", "all", "per", "each", "show", "me", "get", "list"}


def search_past_queries(target: TargetConfig, text: str, limit: int = 10) -> Dict[str, Any]:
    """Query memory: successful Oracle queries anyone ran against this target, ranked by word overlap
    with the request (purpose first, then SQL). Returns SQL and purpose only, never results."""
    words = [w for w in re.findall(r"[a-z0-9_]{3,}", (text or "").lower()) if w not in _STOP]
    if not words:
        return {"error": "Give a few words describing what the query should find"}
    with db.app_conn() as conn:
        rows_ = db.fetch_all(conn, "SELECT query_id, purpose, DBMS_LOB.SUBSTR(sql_text, 4000, 1) AS sql_text, row_count, "
                                   "executed_at, kind FROM daa_query_log WHERE env_code = :e AND db_code = :d AND status = 'OK' "
                                   "AND kind IN ('QUERY', 'EXTRACT') ORDER BY executed_at DESC FETCH FIRST 400 ROWS ONLY",
                             {"e": target.env, "d": target.db})
    scored = []
    seen = set()
    for r in rows_:
        sql_t = str(r["sql_text"] or "")
        key = re.sub(r"\s+", " ", sql_t.lower()).strip()
        if key in seen:
            continue
        seen.add(key)
        p = str(r["purpose"] or "").lower()
        score = sum(2 for w in words if w in p) + sum(1 for w in words if w in sql_t.lower())
        if score:
            scored.append((score, r))
    scored.sort(key=lambda x: -x[0])          # rows arrive newest first, so ties keep that order
    top = [{"query_id": r["query_id"], "purpose": r["purpose"], "sql": r["sql_text"], "row_count": r["row_count"],
            "executed_at": str(r["executed_at"])[:16], "kind": r["kind"], "score": sc} for sc, r in scored[:limit]]
    return {"matches": top, "count": len(top),
            "note": "Past queries that worked on this database. Re-check table names with describe_table before reuse."}


# --------------------------------------------------------------------------- #
# Housekeeping: working datasets are intermediate. They stay while a conversation is active
# (follow-ups reuse them) and are deleted after settings.dataset_ttl_hours without use.
# --------------------------------------------------------------------------- #

def purge_stale(now: Optional[float] = None, pinned: Optional[Dict[Tuple[int, int], set]] = None) -> int:
    """Delete dataset files idle for dataset_ttl_hours; a pinned dataset's files live pin_days instead. Per file, so
    the pinned ones in a conversation survive while the rest go."""
    s = get_config().settings
    t = now or time.time()
    cutoff = t - s.dataset_ttl_hours * 3600
    pin_cutoff = t - int(getattr(s, "pin_days", 7)) * 86400
    removed = 0
    root = get_config().uploads_dir
    if not root.is_dir():
        return 0
    if pinned is None:
        pinned = pinned_conversations()
    for ds_dir in root.glob("u*/c*/ds"):
        try:
            newest = max((p.stat().st_mtime for p in ds_dir.iterdir()), default=0)
        except OSError:
            continue
        if not newest or newest >= cutoff:
            continue
        try:
            key = (int(ds_dir.parts[-3][1:]), int(ds_dir.parts[-2][1:]))
        except (ValueError, IndexError):
            key = (-1, -1)
        keep = pinned.get(key) or set()
        for p in ds_dir.iterdir():
            stem = p.name.split(".")[0]
            if stem in keep:
                try:
                    if p.stat().st_mtime >= pin_cutoff:
                        continue
                except OSError:
                    continue
            try:
                p.unlink(); removed += 1
            except OSError:
                pass
    if removed:
        log.info("Purged %d stale dataset files", removed)
    return removed


def start_purger(interval_sec: int = 3600) -> None:
    """v7.5: kept for compatibility, no longer started by the app -- housekeeping.on_run_start purges on a request.
    Nothing runs while nobody is asking."""
    def loop() -> None:
        while True:
            try:
                purge_stale()
            except Exception as exc:  # noqa: BLE001
                log.warning("dataset purge failed: %s", exc)
            time.sleep(interval_sec)
    threading.Thread(target=loop, daemon=True, name="dataset-purger").start()
