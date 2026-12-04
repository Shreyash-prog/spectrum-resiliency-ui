"""
Datasets for the agent, as in the Data Analysis Agent: `extract` stores the FULL result of a guarded SELECT (up to
SO_EXTRACT_MAX_ROWS, default 20,000; PROD 5,000) as a named dataset and returns only its profile; `analyze` runs DuckDB
SQL over the datasets to derive pivots, period-over-period changes, shares and joins locally, so Oracle is hit a few times,
not dozens; charts and report tables take {"dataset": name} so numbers are never retyped.

Safety:
  * extract goes through guarded_sql.run (onboarded connection, SELECT-only guard, READ ONLY transaction, timeout, log,
    audit) with only the row cap raised, and the cap is bounded;
  * analyze is DuckDB over files this module wrote, in an in-memory database: only SELECT / WITH, no file, network, install,
    attach, pragma or copy functions (checked on the parsed statement), a row limit on what comes back, a time limit;
  * datasets live under the data dir, per person, and are removed after SO_DATASET_TTL_HOURS (default 24).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..platform import store

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
_BANNED_FN = re.compile(r"\b(read_csv\w*|read_parquet|read_json\w*|read_text|read_blob|glob|parquet_scan|csv_scan|sniff_csv|http\w*|s3\w*|"
                        r"copy|attach|detach|install|load|pragma|export|import|call|set|create|drop|alter|insert|update|delete|truncate|"
                        r"getenv|current_setting|duckdb_\w+|pg_\w+|system|shell)\b", re.I)
ANALYZE_ROWS = 500


class DatasetError(ValueError):
    pass


def _dir(actor: str) -> Path:
    d = store.data_dir() / "copilot" / "datasets" / hashlib.sha1(actor.encode()).hexdigest()[:12]
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def _clean_old(d: Path) -> None:
    ttl = float(os.environ.get("SO_DATASET_TTL_HOURS") or 24) * 3600
    now = time.time()
    for f in d.glob("*"):
        try:
            if now - f.stat().st_mtime > ttl:
                f.unlink()
        except OSError:
            pass


def valid_name(name: str) -> str:
    n = (name or "").strip().lower()
    if not _NAME.match(n):
        raise DatasetError("Dataset names are lowercase letters, digits and underscores, starting with a letter (e.g. rows_by_day).")
    return n


def _path(actor: str, name: str) -> Path:
    return _dir(actor) / f"{valid_name(name)}.parquet"


def _jsonable(v: Any) -> Any:
    if v is None or isinstance(v, (int, float, str, bool)):
        return v
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    return str(v)


def save(actor: str, name: str, columns: List[str], rows: List[List[Any]], meta: Dict[str, Any]) -> Dict[str, Any]:
    """Write rows as Parquet (via DuckDB) plus a small meta file; returns the profile."""
    import duckdb
    try:
        from daa.datasets import _ensure_cwd
        _ensure_cwd()
    except Exception:  # noqa: BLE001
        pass
    d = _dir(actor)
    _clean_old(d)
    path = _path(actor, name)
    cols = []
    seen: Dict[str, int] = {}
    for c in columns:
        base = re.sub(r"[^A-Za-z0-9_]", "_", str(c)) or "col"
        seen[base] = seen.get(base, 0) + 1
        cols.append(base if seen[base] == 1 else f"{base}_{seen[base]}")
    con = duckdb.connect(":memory:")
    try:
        con.execute("CREATE TABLE t (" + ", ".join(f'"{c}" VARCHAR' for c in cols) + ")")
        if rows:
            con.executemany("INSERT INTO t VALUES (" + ",".join("?" * len(cols)) + ")", [[None if v is None else _as_text(v) for v in r] for r in rows])
        # infer real types from the text (numbers and dates) so analyze can aggregate
        typed = []
        for c in cols:
            kind = _infer(con, c)
            qc = '"' + c + '"'
            typed.append(kind.replace("{c}", qc) + " AS " + qc)
        con.execute("CREATE TABLE d AS SELECT " + ", ".join(typed) + " FROM t")
        con.execute(f"COPY d TO '{path.as_posix()}' (FORMAT PARQUET)")
        prof = _profile(con, "d", cols)
    finally:
        con.close()
    (d / f"{valid_name(name)}.json").write_text(json.dumps({**meta, "name": valid_name(name), "columns": cols, "saved_at": time.time(), "profile": prof}, default=str))
    return {"name": valid_name(name), "row_count": len(rows), "columns": cols, **prof, **{k: v for k, v in meta.items() if k in ("query_id", "sql", "purpose", "truncated")}}


def _as_text(v: Any) -> str:
    if isinstance(v, (dt.datetime,)):
        return v.isoformat(sep=" ")
    if isinstance(v, dt.date):
        return v.isoformat()
    return str(v)


def _infer(con, c: str) -> str:
    q = f'"{c}"'
    non_null = con.execute(f"SELECT COUNT({q}) FROM t").fetchone()[0]
    if not non_null:
        return "{c}"
    for sql, fmt in ((f"SELECT COUNT(TRY_CAST({q} AS BIGINT)) FROM t", "TRY_CAST({c} AS BIGINT)"),
                     (f"SELECT COUNT(TRY_CAST({q} AS DOUBLE)) FROM t", "TRY_CAST({c} AS DOUBLE)"),
                     (f"SELECT COUNT(TRY_CAST({q} AS TIMESTAMP)) FROM t WHERE LENGTH({q}) >= 8 AND {q} LIKE '____-__-__%'", "TRY_CAST({c} AS TIMESTAMP)")):
        if con.execute(sql).fetchone()[0] == non_null:
            return fmt
    return "{c}"


def _profile(con, table: str, cols: List[str]) -> Dict[str, Any]:
    n = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    stats, types = [], {}
    for c in cols[:60]:
        q = f'"{c}"'
        typ = con.execute(f"SELECT typeof({q}) FROM {table} LIMIT 1").fetchone()
        t = typ[0] if typ else "VARCHAR"
        types[c] = t
        row = con.execute(f"SELECT COUNT(*) - COUNT({q}), COUNT(DISTINCT {q}), MIN({q})::VARCHAR, MAX({q})::VARCHAR FROM {table}").fetchone()
        st = {"name": c, "type": t, "nulls": row[0], "distinct": row[1], "min": row[2], "max": row[3]}
        stats.append(st)
    sample = [[_jsonable(v) for v in r] for r in con.execute(f"SELECT * FROM {table} LIMIT 5").fetchall()]
    return {"types": types, "stats": stats, "sample": sample}


def extract(actor: str, env: str, connection: Optional[str], name: str, sql: str, purpose: str = "") -> Dict[str, Any]:
    from ..resiliency import guarded_sql
    valid_name(name)
    r = guarded_sql.run(sql, env=env, actor=actor, purpose=purpose or f"Extract dataset {name}", source="copilot", connection=connection, row_cap=guarded_sql.extract_cap(env))
    info = save(actor, name, r.columns, r.rows, {"query_id": r.query_id, "sql": r.sql, "purpose": purpose, "truncated": r.truncated, "source": r.source})
    info.update(elapsed_ms=r.elapsed_ms, source=r.source, env=r.env, tables=r.tables, retrieved_at=r.retrieved_at)
    if r.truncated:
        info["note"] = f"The result hit the {guarded_sql.extract_cap(env)}-row extract limit and is cut off: aggregate in SQL or narrow the window and say that the dataset is partial."
    return info


def meta(actor: str, name: str) -> Dict[str, Any]:
    f = _dir(actor) / f"{valid_name(name)}.json"
    if not f.exists() or not _path(actor, name).exists():
        raise DatasetError(f"Dataset '{name}' does not exist (datasets expire after {os.environ.get('SO_DATASET_TTL_HOURS') or 24} h). Call list_datasets, or extract it again.")
    return json.loads(f.read_text())


def list_all(actor: str) -> List[Dict[str, Any]]:
    d = _dir(actor)
    _clean_old(d)
    out = []
    for f in sorted(d.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            m = json.loads(f.read_text())
            if (d / f"{m['name']}.parquet").exists():
                out.append({"name": m["name"], "columns": m.get("columns"), "row_count": (m.get("profile") or {}).get("stats") and None, "purpose": m.get("purpose"), "query_id": m.get("query_id"), "age_min": int((time.time() - m["saved_at"]) / 60)})
        except Exception:  # noqa: BLE001
            continue
    return out[:30]


ANALYZE_SECONDS = float(os.environ.get("SO_ANALYZE_SECONDS") or 20)


def _connect(actor: str):
    """In-memory DuckDB with this person's datasets loaded as tables, then locked: no file, network or setting access afterwards."""
    import duckdb
    try:
        from daa.datasets import _ensure_cwd
        _ensure_cwd()
    except Exception:  # noqa: BLE001
        pass
    d = _dir(actor)
    con = duckdb.connect(":memory:")
    for f in d.glob("*.parquet"):
        con.execute(f'CREATE TABLE "{f.stem}" AS SELECT * FROM read_parquet(\'{f.as_posix()}\')')       # loaded now, before the lock
    con.execute("SET memory_limit = '512MB'")
    con.execute("SET threads = 2")
    con.execute("SET max_temp_directory_size = '0B'")
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")
    return con


def _run_limited(con, sql: str, seconds: float = ANALYZE_SECONDS):
    """Execute with an interrupt timer so a runaway statement (cross join, huge range) cannot hold the server."""
    import threading
    timer = threading.Timer(seconds, con.interrupt)
    timer.daemon = True
    timer.start()
    try:
        return con.execute(sql)
    finally:
        timer.cancel()


def check_select(sql: str) -> str:
    """The analyze statement must be one SELECT / WITH over dataset names: nothing that touches files, network or settings."""
    import sqlglot
    from sqlglot import exp
    text = (sql or "").strip().rstrip(";").strip()
    if not text or len(text) > 20000:
        raise DatasetError("Give one SELECT (at most 20,000 characters).")
    if ";" in re.sub(r"'[^']*'", "''", text):
        raise DatasetError("Only one statement is allowed.")
    if not re.match(r"^(select|with)\b", text, re.I):
        raise DatasetError("analyze runs SELECT / WITH statements only.")
    stripped = re.sub(r"'[^']*'", "''", text)
    m = _BANNED_FN.search(re.sub(r'"[^"]*"', '""', stripped))
    if m:
        raise DatasetError(f"'{m.group(0)}' is not allowed in analyze.")
    try:
        tree = sqlglot.parse_one(text, read="duckdb")
    except Exception as exc:  # noqa: BLE001
        raise DatasetError(f"Could not parse the SQL: {str(exc).splitlines()[0][:200]}")
    if not isinstance(tree, (exp.Select, exp.With, exp.Union, exp.Subquery)) and tree.find(exp.Select) is None:
        raise DatasetError("analyze runs SELECT / WITH statements only.")
    if tree.find(exp.Command, exp.Create, exp.Drop, exp.Insert, exp.Update, exp.Delete, exp.Copy):
        raise DatasetError("analyze is read-only.")
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    for t in tree.find_all(exp.Table):
        name = t.name or ""
        if isinstance(t.this, exp.Func) or not isinstance(t.this, exp.Identifier):
            raise DatasetError("analyze reads dataset names only (no table functions or file paths).")
        if t.db or t.catalog or "/" in name or "\\" in name or "*" in name or "." in name or "://" in name:
            raise DatasetError("analyze reads dataset names only (no schemas, file paths or globs).")
        if name.lower() not in ctes and not _NAME.match(name.lower()):
            raise DatasetError(f"'{name}' is not a dataset name. list_datasets shows them.")
    return text


def analyze(actor: str, sql: str, save_as: Optional[str] = None, purpose: str = "") -> Dict[str, Any]:
    text = check_select(sql)
    con = _connect(actor)
    t0 = time.time()
    try:
        cur = _run_limited(con, f"SELECT * FROM ({text}) LIMIT {ANALYZE_ROWS * 40 + 1}")
        cols = [d[0] for d in cur.description]
        rows = [[_jsonable(v) for v in r] for r in cur.fetchall()]
    except Exception as exc:  # noqa: BLE001
        if "interrupt" in str(exc).lower() or "out of memory" in str(exc).lower():
            raise DatasetError(f"That analysis ran longer than {int(ANALYZE_SECONDS)} s and was stopped (time or memory limit). Narrow it (filter first, avoid cross joins).")
        raise DatasetError("DuckDB: " + str(exc).splitlines()[0][:300] + " (datasets are tables of their own name; list_datasets shows them)")
    finally:
        con.close()
    out: Dict[str, Any] = {"sql": text, "columns": cols, "row_count": len(rows), "elapsed_ms": int((time.time() - t0) * 1000), "rows": rows[:ANALYZE_ROWS],
                           "truncated": len(rows) > ANALYZE_ROWS, "purpose": purpose}
    if save_as:
        info = save(actor, save_as, cols, rows, {"sql": text, "purpose": purpose, "derived": True})
        out["saved_as"] = info["name"]
        out["types"] = info["types"]
    return out


def rows_of(actor: str, name: str, columns: Optional[List[str]] = None, limit: int = 2000) -> Tuple[List[str], List[List[Any]]]:
    meta(actor, name)
    con = _connect(actor)
    try:
        sel = ", ".join(f'"{c}"' for c in columns) if columns else "*"
        cur = con.execute(f'SELECT {sel} FROM "{valid_name(name)}" LIMIT {int(limit)}')
        return [d[0] for d in cur.description], [[_jsonable(v) for v in r] for r in cur.fetchall()]
    except Exception as exc:  # noqa: BLE001
        raise DatasetError("Dataset columns: " + str(exc).splitlines()[0][:200])
    finally:
        con.close()


def chart_from(actor: str, spec: Dict[str, Any]) -> Dict[str, Any]:
    """{"dataset", "x", "y":[col,...] | "series_by"+"y":col} -> x labels and series (no retyped numbers)."""
    name = spec.get("dataset")
    x = spec.get("x")
    y = spec.get("y")
    if not name or not x or not y:
        raise DatasetError("A dataset chart needs dataset, x and y.")
    ys = [y] if isinstance(y, str) else list(y)
    series_by = spec.get("series_by")
    cols = [x, *ys] + ([series_by] if series_by else [])
    names, rows = rows_of(actor, name, cols, limit=2000)
    ix = {c.lower(): i for i, c in enumerate(names)}

    def at(r, c):
        return r[ix[c.lower()]]
    if series_by:
        xs, groups = [], {}
        for r in rows:
            xv = str(at(r, x))
            if xv not in xs:
                xs.append(xv)
            groups.setdefault(str(at(r, series_by)), {})[xv] = at(r, ys[0])
        keys = sorted(groups, key=lambda g: -sum(float(v or 0) for v in groups[g].values()))[:8]
        return {"x": xs, "series": [{"name": g, "data": [None if groups[g].get(xv) is None else float(groups[g][xv]) for xv in xs]} for g in keys]}
    return {"x": [str(at(r, x)) for r in rows], "series": [{"name": c, "data": [None if at(r, c) is None else float(at(r, c)) for r in rows]} for c in ys]}


# ---------------------------------------------------------------- critique: every figure in the answer must trace to a result
_NUM = re.compile(r"(?<![A-Za-z0-9_.\-/#])(-?\d[\d,]*(?:\.\d+)?)(\s*(?:%|[KkMmBb]\b))?")
_ID = re.compile(r"\b(?:Q|J|RPT|[A-Z][A-Z0-9_]{1,15})-[A-Za-z0-9\-]+\b")


def numbers_in(text: str) -> List[float]:
    out: List[float] = []
    for m in _NUM.finditer(text or ""):
        raw = m.group(1).replace(",", "")
        try:
            v = float(raw)
        except ValueError:
            continue
        suf = (m.group(2) or "").strip().lower()
        if suf == "k":
            v *= 1e3
        elif suf == "m":
            v *= 1e6
        elif suf == "b":
            v *= 1e9
        out.append(v)
    return out


def untraced(draft: str, known: List[float]) -> List[str]:
    """Figures in the draft that match no tool result (exactly, rounded, scaled K/M/B, or as a share of two results)."""
    text = _ID.sub(" ", re.sub(r"```.*?```", " ", draft or "", flags=re.S))
    text = re.sub(r"\b(?:19|20)\d\d[-/]\d\d(?:[-/]\d\d)?\b|\b\d{1,2}:\d{2}\b", " ", text)       # dates and times are not figures
    ks = [abs(k) for k in known if k is not None]
    kset = set(ks)
    bad: List[str] = []
    for m in _NUM.finditer(text):
        raw = m.group(1).replace(",", "")
        try:
            v = abs(float(raw))
        except ValueError:
            continue
        suf = (m.group(2) or "").strip().lower()
        v *= {"k": 1e3, "m": 1e6, "b": 1e9}.get(suf, 1)
        if v < 10 and "." not in raw and suf != "%":      # small counts and list numbers
            continue
        if v in kset or any(abs(v - k) <= max(0.51, k * 0.006) for k in ks):
            continue
        if suf == "%" or "." in raw:                          # a share or a rounded ratio of two results
            near = False
            for a in ks[:400]:
                for b in ks[:400]:
                    if b and (abs(a / b * 100 - v) <= 0.6 or abs(a / b - v) <= 0.006 or abs((a / b - 1) * 100 - v) <= 0.6 or abs((1 - a / b) * 100 - v) <= 0.6):
                        near = True
                        break
                if near:
                    break
            if near:
                continue
        bad.append((m.group(1) + (m.group(2) or "")).strip())
    seen, out = set(), []
    for b in bad:
        if b not in seen:
            seen.add(b); out.append(b)
    return out[:25]
