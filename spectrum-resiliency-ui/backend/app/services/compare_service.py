"""Data compare (compare-v1): profile one side or compare two.

A side is any table in any environment / connection, narrowed by date filters
on one or more date columns. The profile is one read-only aggregate pass per
~120 columns: TOTAL_ROWS and NULL / NEGATIVE / ZERO counts per column (and
optionally COUNT DISTINCT), plus rows per day on a chosen date column.
"""
from __future__ import annotations

import hashlib
import random
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from .sql_safety import validate_identifier

CHUNK = 120


def _where(filters: List[Dict[str, str]]):
    parts, binds = [], {}
    for i, f in enumerate(filters or []):
        col = validate_identifier(f["column"], "column")
        if f.get("from"):
            parts.append(f"{col} >= TO_DATE(:f{i}, 'YYYY-MM-DD')")
            binds[f"f{i}"] = f["from"]
        if f.get("to"):
            parts.append(f"{col} < TO_DATE(:t{i}, 'YYYY-MM-DD') + 1")
            binds[f"t{i}"] = f["to"]
    return (" WHERE " + " AND ".join(parts)) if parts else "", binds


def _kind(dtype: str) -> str:
    d = (dtype or "").upper()
    return "numeric" if d in ("NUMBER", "FLOAT", "BINARY_FLOAT", "BINARY_DOUBLE", "INTEGER") else "date" if "DATE" in d or "TIMESTAMP" in d else "string"


def profile_oracle(env: str, connection: Optional[str], schema: str, table: str, filters: List[Dict[str, str]],
                   volume_column: Optional[str], distinct: bool, scan_limit: float) -> Dict[str, Any]:
    from .ai_reliability_service import data_connection
    from .sql_safety import clear_call_timeout, set_call_timeout
    sch, tbl = validate_identifier(schema, "schema"), validate_identifier(table, "table")
    where, binds = _where(filters)
    with data_connection(env, connection) as conn:
        set_call_timeout(conn, 600_000)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT num_rows FROM all_tables WHERE owner = :o AND table_name = :t", {"o": sch, "t": tbl})
                r = cur.fetchone()
                est = r[0] if r else None
                if est and est > scan_limit and not filters:
                    raise ValueError(f"NEEDS_FILTER: {sch}.{tbl} has about {int(est):,} rows; add a date filter to compare it.")
                cur.execute("""SELECT column_name, data_type FROM all_tab_columns WHERE owner = :o AND table_name = :t
                               AND data_type NOT IN ('CLOB','BLOB','NCLOB','LONG','RAW','LONG RAW','XMLTYPE') ORDER BY column_id""", {"o": sch, "t": tbl})
                cols = [(c, d) for c, d in cur.fetchall()]
                if not cols:
                    raise ValueError(f"{sch}.{tbl} was not found (or has no readable columns) in {env}.")
                total = None
                stats: Dict[str, Dict[str, Any]] = {}
                for k in range(0, len(cols), CHUNK):
                    chunk = cols[k:k + CHUNK]
                    exprs = ["COUNT(*)"]
                    for c, d in chunk:
                        q = f'"{c}"'
                        exprs.append(f"SUM(CASE WHEN {q} IS NULL THEN 1 ELSE 0 END)")
                        if _kind(d) == "numeric":
                            exprs += [f"SUM(CASE WHEN {q} < 0 THEN 1 ELSE 0 END)", f"SUM(CASE WHEN {q} = 0 THEN 1 ELSE 0 END)"]
                        if distinct:
                            exprs.append(f"COUNT(DISTINCT {q})")
                    cur.execute(f"SELECT {', '.join(exprs)} FROM {sch}.{tbl}{where}", binds)
                    row = list(cur.fetchone())
                    total = int(row.pop(0) or 0)
                    for c, d in chunk:
                        s = {"name": c, "data_type": d, "kind": _kind(d), "nulls": int(row.pop(0) or 0)}
                        if s["kind"] == "numeric":
                            s["negs"], s["zeros"] = int(row.pop(0) or 0), int(row.pop(0) or 0)
                        if distinct:
                            s["distinct"] = int(row.pop(0) or 0)
                        stats[c] = s
                volume = []
                if volume_column:
                    vc = validate_identifier(volume_column, "column")
                    w2, b2 = (where, binds) if filters else (f" WHERE {vc} >= TRUNC(SYSDATE) - 30", {})
                    cur.execute(f"SELECT TRUNC({vc}), COUNT(*) FROM {sch}.{tbl}{w2} GROUP BY TRUNC({vc}) ORDER BY 1", b2)
                    volume = [{"day": d.strftime("%Y-%m-%d"), "rows": int(n)} for d, n in cur.fetchall() if d]
        finally:
            clear_call_timeout(conn)
    return _finish(stats, total or 0, volume)


def _finish(stats: Dict[str, Dict[str, Any]], total: int, volume: List[Dict[str, Any]]) -> Dict[str, Any]:
    total = max(0, int(total or 0))                                  # a row count is never negative; an empty range is 0 and the page says so
    stats = {k: {**v, **{f: max(0, int(v[f])) for f in ("nulls", "negs", "zeros", "distinct") if v.get(f) is not None}} for k, v in stats.items()}
    cols = []
    for s in stats.values():
        pct = lambda n: round(100.0 * n / total, 2) if total and n is not None else None      # noqa: E731
        cols.append({**s, "total_rows": total, "null_pct": pct(s.get("nulls")), "neg_pct": pct(s.get("negs")) if s["kind"] == "numeric" else None,
                     "zero_pct": pct(s.get("zeros")) if s["kind"] == "numeric" else None})
    return {"total_rows": total, "columns": cols, "volume": volume}


def profile_demo(env: str, schema: str, table: str, filters: List[Dict[str, str]], volume_column: Optional[str], distinct: bool) -> Dict[str, Any]:
    from ..demo import analytics as demo
    vc = [c for c in demo.lt_value_columns(schema, table)["columns"]]
    f0 = next((f for f in filters if f.get("from") and f.get("to")), None)
    dcol = volume_column or (f0 or {}).get("column") or demo.lt_describe(schema, table).get("suggested_column")
    q = {"mode": "custom", "from_date": f0["from"], "to_date": f0["to"]} if f0 else {"mode": "daily", "days": 7}
    cs = demo.lt_column_series(schema, table, dcol, [c["name"] for c in vc], **q, include_distinct=distinct)
    series = [r for r in cs["series"] if r.get("__rows")]
    rnd = random.Random(int(hashlib.sha256(f"{env}|{schema}.{table}".encode()).hexdigest()[:8], 16))
    scale = 1.0 if env.upper() in ("DEV", "PROD") else rnd.uniform(0.45, 0.8)
    total = int(sum(r["__rows"] for r in series) * scale)
    stats = {}
    drop = rnd.choice(vc)["name"] if env.upper() not in ("DEV",) and len(vc) > 4 else None
    skew = {rnd.choice(vc)["name"]: rnd.uniform(8, 40) for _ in range(2)} if env.upper() not in ("DEV",) else {}
    for c in vc:
        if c["name"] == drop:
            continue
        n = c["name"]
        agg = lambda k: sum((r.get(f"{n}_{k}") or 0) for r in series) * scale            # noqa: E731
        nulls = agg("nulls") + (total * skew[n] / 100 if n in skew else 0)
        s = {"name": n, "data_type": c.get("data_type"), "kind": c.get("kind") if c.get("kind") in ("numeric", "date") else "string", "nulls": int(min(total, nulls))}
        if s["kind"] == "numeric":
            s["negs"], s["zeros"] = int(agg("negs")), int(agg("zeros"))
        if distinct:
            s["distinct"] = int(max((r.get(f"{n}_distinct") or 0) for r in series) if series else 0)
        stats[n] = s
    if env.upper() not in ("DEV",):
        stats["LOAD_BATCH_ID"] = {"name": "LOAD_BATCH_ID", "data_type": "NUMBER", "kind": "numeric", "nulls": 0, "negs": 0, "zeros": 0}
    volume = [{"day": str(r["day"])[:10], "rows": int(r["__rows"] * scale)} for r in series]
    return _finish(stats, total, volume)


def compare(a: Dict[str, Any], b: Dict[str, Any], threshold: float = 10.0) -> Dict[str, Any]:
    """b is the reference."""
    A = {c["name"]: c for c in a["columns"]}
    Bc = {c["name"]: c for c in b["columns"]}
    order = [c["name"] for c in b["columns"]] + [c["name"] for c in a["columns"] if c["name"] not in Bc]
    rows = []
    for n in order:
        ca, cb = A.get(n), Bc.get(n)
        if not ca or not cb:
            rows.append({"name": n, "kind": (ca or cb)["kind"], "a": ca, "b": cb, "status": "only_a" if ca else "only_b", "max_diff_pp": None, "diffs": {}})
            continue
        diffs = {}
        for k in ("null_pct", "neg_pct", "zero_pct"):
            if ca.get(k) is not None and cb.get(k) is not None:
                diffs[k] = round(ca[k] - cb[k], 2)
        mx = max((abs(v) for v in diffs.values()), default=0.0)
        rows.append({"name": n, "kind": ca["kind"], "a": ca, "b": cb, "diffs": diffs, "max_diff_pp": mx,
                     "status": "differs" if mx >= threshold else "match", "within": 0 < mx < threshold})
    only_a = [r["name"] for r in rows if r["status"] == "only_a"]
    only_b = [r["name"] for r in rows if r["status"] == "only_b"]
    differs = sorted([r for r in rows if r["status"] == "differs"], key=lambda r: -r["max_diff_pp"])
    ra, rb = a.get("total_rows") or 0, b.get("total_rows") or 0
    rows_diff = round(100.0 * (ra - rb) / rb, 1) if rb and rb > 0 else None          # a percentage only against a base above zero
    label = {"null_pct": "Null %", "neg_pct": "Negative %", "zero_pct": "Zero %"}
    notes = []
    if only_a:
        notes.append({"tone": "action", "tag": "Action · deployment", "title": f"{len(only_a)} column{'s are' if len(only_a) != 1 else ' is'} only in {a['label']}",
                      "body": f"Present in {a['label']} but not in {b['label']}. If {a['label']} carries a release that is not deployed to {b['label']} yet, they will appear there once it is.", "chips": only_a})
    if only_b:
        notes.append({"tone": "review", "tag": "Review", "title": f"{len(only_b)} column{'s are' if len(only_b) != 1 else ' is'} missing from {a['label']}",
                      "body": "Check whether it was removed or renamed in the release under test before promoting it.", "chips": only_b})
    if differs:
        notes.append({"tone": "review", "tag": "Review", "title": f"{len(differs)} column{'s have' if len(differs) != 1 else ' has'} a Null / Negative / Zero % gap of {threshold:g} pp or more",
                      "body": "", "chips": [f"{r['name']} · {label[max(r['diffs'], key=lambda k: abs(r['diffs'][k]))]} differs by {r['max_diff_pp']:g} pp" for r in differs[:12]]})
    if rows_diff is not None and abs(rows_diff) >= threshold:
        notes.append({"tone": "review", "tag": "Volume", "title": f"Row count differs by {rows_diff:+g}%", "body": f"{a['label']}: {ra:,} rows · {b['label']}: {rb:,} rows.", "chips": []})
    if not notes:
        notes.append({"tone": "ok", "tag": "All good", "title": "The two sides match", "body": f"Every shared column is within {threshold:g} pp and both sides have the same columns.", "chips": []})
    summary = (f"Comparing {a['label']} with {b['label']} (reference) across {len(order)} columns. "
               + (f"{len(only_a)} only in {a['label']}; " if only_a else "") + (f"{len(only_b)} only in {b['label']}; " if only_b else "")
               + f"{len(differs)} differ by {threshold:g} pp or more on Null / Negative / Zero %.")
    return {"rows": rows, "notes": notes, "summary": summary, "threshold": threshold, "rows_diff_pct": rows_diff,
            "counts": {"match": sum(1 for r in rows if r["status"] == "match"), "differs": len(differs), "only_a": len(only_a), "only_b": len(only_b)}}


def profile_notes(p: Dict[str, Any], label: str) -> List[Dict[str, Any]]:
    cols = p["columns"]
    neg = sorted([c for c in cols if (c.get("neg_pct") or 0) > 0], key=lambda c: -c["neg_pct"])
    zero = sorted([c for c in cols if (c.get("zero_pct") or 0) >= 50], key=lambda c: -c["zero_pct"])
    null = sorted([c for c in cols if (c.get("null_pct") or 0) >= 50], key=lambda c: -c["null_pct"])
    notes = [{"tone": "info", "tag": "Note", "title": f"{label} only · profile report", "body": "Only one side was profiled, so there is no comparison. Add a second side to compare.", "chips": []}]
    if neg:
        notes.append({"tone": "info", "tag": "Note", "title": f"{len(neg)} column{'s contain' if len(neg) != 1 else ' contains'} negative values", "body": "Share of rows below zero:", "chips": [f"{c['name']} · {c['neg_pct']}%" for c in neg[:14]]})
    if zero:
        notes.append({"tone": "info", "tag": "Note", "title": f"{len(zero)} column{'s are' if len(zero) != 1 else ' is'} 50% or more zero", "body": "", "chips": [f"{c['name']} · {c['zero_pct']}%" for c in zero[:14]]})
    if null:
        notes.append({"tone": "review", "tag": "Review", "title": f"{len(null)} column{'s are' if len(null) != 1 else ' is'} 50% or more NULL", "body": "", "chips": [f"{c['name']} · {c['null_pct']}%" for c in null[:14]]})
    notes.append({"tone": "ok", "tag": "All good", "title": f"{label}: {p['total_rows']:,} rows", "body": f"{len(cols)} columns profiled.", "chips": []})
    return notes
