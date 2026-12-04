"""Checks on generated SQL and the date-filter model for the S2TM screen (pure functions, no database).

  table_refs / verify_tables     every table the SQL reads must be one the resolved-name map knows (else it is marked unverified)
  classify_date_column           DATE/TIMESTAMP, NUMBER yyyymmdd / yyyymm, text dates, with a conversion expression
  predicate / verify_predicates  a per-table date filter spec -> WHERE fragment, and a check that the SQL really contains it
  claude_spec                    the structured spec handed to Claude: one CTE per table, with its filter and keys
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Optional

_ID = r"[A-Z][A-Z0-9_$#]*"
_REF = re.compile(rf"\b(?:FROM|JOIN)\s+({_ID})\.({_ID})(@{_ID}(?:\.{_ID})*)?", re.I)
_BARE = re.compile(rf"\b(?:FROM|JOIN)\s+({_ID})(?![\w.(@])", re.I)
_SAFE_ID = re.compile(rf"^{_ID}$")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
LARGE_ROWS = 50_000_000
OPS = ("between", "eq", "gte", "lte", "in_list", "last_days")


# ------------------------------------------------------------------ table references
def _parse_sql(sql: str):
    import sqlglot
    try:
        return sqlglot.parse_one(sql or "", read="oracle")
    except Exception:                                                  # noqa: BLE001
        return None


def table_refs(sql: str) -> List[Dict[str, Optional[str]]]:
    """Every real table the statement reads, from the parsed SQL (comma joins, quoted names, comments and CTEs all handled).
    A name defined by a WITH clause is not a table. Unparseable SQL returns [] and `parse_failed(sql)` is True."""
    from sqlglot import exp
    tree = _parse_sql(sql)
    if tree is None:
        return []
    ctes = {c.alias.upper() for c in tree.find_all(exp.CTE) if c.alias}
    out: List[Dict[str, Optional[str]]] = []
    for tb in tree.find_all(exp.Table):
        full = ".".join(x for x in (tb.catalog, tb.db, tb.name) if x)
        base, _, link = full.partition("@")
        parts = [x for x in base.split(".") if x]
        if not parts:
            continue
        name = parts[-1].upper()
        schema = parts[-2].upper() if len(parts) > 1 else ""
        if not schema and name in ctes:
            continue
        if not schema and name == "DUAL":
            continue
        out.append({"schema": schema, "table": name, "link": link.upper() or None})
    return out


def parse_failed(sql: str) -> bool:
    return _parse_sql(sql) is None


def verify_tables(sql: str, resolved: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """`resolved` maps the name used in the SQL (SCHEMA.TABLE, after any schema override) to {via: link|None, status}.
    A reference is unverified when the map does not know it, or the SQL reaches it through a different link than the map says.
    An empty map, unparseable SQL, or SQL with no table at all is never 'verified'."""
    known = {k.upper(): v for k, v in resolved.items()}
    if not known:
        return {"refs": [], "unverified": [{"ref": "", "link": None, "why": "no table list was resolved yet, so nothing can be checked"}], "verified": False}
    if parse_failed(sql):
        return {"refs": [], "unverified": [{"ref": "", "link": None, "why": "the SQL could not be read, so its tables could not be checked"}], "verified": False}
    bad: List[Dict[str, Any]] = []
    refs = table_refs(sql)
    for r in refs:
        fq = f"{r['schema']}.{r['table']}" if r["schema"] else r["table"]
        rec = known.get(fq)
        if not r["schema"]:
            bad.append({"ref": fq, "link": r["link"], "why": "the table has no schema in the SQL"})
        elif rec is None:
            bad.append({"ref": fq, "link": r["link"], "why": "not a table named in the workbook or the resolved list"})
        elif rec.get("status") == "removed":
            bad.append({"ref": fq, "link": r["link"], "why": "this table was removed from the test"})
        elif rec.get("status") in ("unresolved", "invalid", "error", "blocked"):
            bad.append({"ref": fq, "link": r["link"], "why": "this table is not reachable yet"})
        elif rec.get("forced"):
            bad.append({"ref": fq, "link": r["link"], "why": f"the link {rec.get('via')} was used anyway: a check of it failed"})
        elif (rec.get("via") or None) != r["link"]:
            bad.append({"ref": fq, "link": r["link"], "why": f"the list says it is reached via {rec.get('via') or 'a direct connection'}, the SQL uses {r['link'] or 'no link'}"})
    return {"refs": [(f"{r['schema']}.{r['table']}" if r["schema"] else r["table"]) + (f"@{r['link']}" if r["link"] else "") for r in refs], "unverified": bad, "verified": bool(refs) and not bad}


# ------------------------------------------------------------------ date columns
_NAME_HINT = re.compile(r"(DATE|_DT$|_DTE$|DT_|TIME|TS$|_TM$|PERIOD|MONTH|_YM$|_YMD$|SNAPSHOT|LOAD|EFFECTIVE|BUSINESS|ACTIVITY)", re.I)


def classify_date_column(name: str, data_type: str, lo: Any = None, hi: Any = None) -> Optional[Dict[str, Any]]:
    """Returns {kind, expr, fmt, reason} or None when the column does not look like a date.
    kind: date | number_yyyymmdd | number_yyyymm | text_iso | text_other. `expr` converts the column to a DATE (for display and ranges)."""
    t = (data_type or "").upper()
    c = f"{name}".upper()
    if t.startswith("DATE") or t.startswith("TIMESTAMP"):
        return {"kind": "date", "expr": c, "fmt": None, "reason": f"{t.split('(')[0]} column"}
    if t.startswith("NUMBER") or t in ("INTEGER", "FLOAT"):
        sl, sh = str(int(lo)) if str(lo or "").lstrip("-").isdigit() else "", str(int(hi)) if str(hi or "").lstrip("-").isdigit() else ""
        for kind, n, fmt in (("number_yyyymmdd", 8, "YYYYMMDD"), ("number_yyyymm", 6, "YYYYMM")):
            if len(sl) == n and len(sh) == n and sl[:2] in ("19", "20") and sh[:2] in ("19", "20"):
                return {"kind": kind, "expr": f"TO_DATE(TO_CHAR({c}), '{fmt}')", "fmt": fmt, "reason": f"NUMBER holding {fmt} (values {sl} to {sh})"}
        return None
    if t.startswith("VARCHAR") or t.startswith("CHAR") or t.startswith("NVARCHAR"):
        if lo and _ISO.match(str(lo)[:10]) and hi and _ISO.match(str(hi)[:10]):
            return {"kind": "text_iso", "expr": f"TO_DATE(SUBSTR({c}, 1, 10), 'YYYY-MM-DD')", "fmt": "YYYY-MM-DD", "reason": f"text holding ISO dates ({str(lo)[:10]} to {str(hi)[:10]})"}
        if _NAME_HINT.search(c):
            return {"kind": "text_other", "expr": c, "fmt": None, "reason": "text column with a date-like name; choose the format"}
    return None


def rank_date_columns(cols: List[Dict[str, Any]], partition_cols: Iterable[str] = (), indexed_cols: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """Partition key first (it prunes the scan), then an indexed column, then a name that looks like a business date, then the rest."""
    part, idx = {c.upper() for c in partition_cols}, {c.upper() for c in indexed_cols}
    def score(c: Dict[str, Any]) -> int:
        n = c["name"].upper()
        return (100 if n in part else 0) + (50 if n in idx else 0) + (10 if _NAME_HINT.search(n) else 0) + (5 if c.get("kind") == "date" else 0)
    out = [{**c, "partition": c["name"].upper() in part, "indexed": c["name"].upper() in idx, "score": score(c)} for c in cols]
    return sorted(out, key=lambda c: (-c["score"], c["name"]))


# ------------------------------------------------------------------ predicates
def _d(v: str) -> date:
    return date.fromisoformat(v)


def _bound(kind: str, d: date) -> str:
    if kind == "number_yyyymmdd":
        return d.strftime("%Y%m%d")
    if kind == "number_yyyymm":
        return d.strftime("%Y%m")
    return f"DATE '{d.isoformat()}'"


def _last_day(d: date) -> date:
    nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return nxt - timedelta(days=1)


def period_bounds(period: Dict[str, Any]) -> tuple:
    """The reporting period, defined once: {start, end} ISO dates, or {month: 'YYYY-MM'}."""
    if period.get("month"):
        y, m = (int(x) for x in period["month"].split("-"))
        s = date(y, m, 1)
        return s, _last_day(s)
    return _d(period["start"]), _d(period["end"])


def predicate(spec: Dict[str, Any], period: Optional[Dict[str, Any]] = None) -> str:
    """One condition -> WHERE fragment. spec: {column, kind, op, values[], align?, use_period?}.
    align: 'none' | 'last_day' (table stores the month's last day) | 'first_day' | 'month_key' (NUMBER yyyymm)."""
    col = str(spec.get("column", "")).upper()
    if not _SAFE_ID.match(col):
        raise ValueError(f"'{spec.get('column')}' is not a valid column name")
    kind, op = spec.get("kind", "date"), spec.get("op", "between")
    if op not in OPS:
        raise ValueError(f"unknown operator {op}")
    expr = col if kind in ("date", "number_yyyymmdd", "number_yyyymm") else {"text_iso": f"TO_DATE(SUBSTR({col}, 1, 10), 'YYYY-MM-DD')"}.get(kind, col)
    vk = kind if kind in ("number_yyyymmdd", "number_yyyymm") else "date"
    if kind == "text_other" and spec.get("fmt"):
        if not re.fullmatch(r"[YMDHIS0-9:\-/. ]{4,30}", spec["fmt"].upper()):
            raise ValueError("unsupported date format")
        expr, vk = f"TO_DATE({col}, '{spec['fmt']}')", "date"
    if spec.get("use_period") and period:
        s, e = period_bounds(period)
        al = spec.get("align", "none")
        if al == "last_day":
            return f"{expr} = LAST_DAY(DATE '{s.isoformat()}')" if (period.get("month") or (s.year, s.month) == (e.year, e.month)) else \
                f"{expr} BETWEEN LAST_DAY(DATE '{s.isoformat()}') AND LAST_DAY(DATE '{e.isoformat()}')"
        if al == "first_day":
            return f"{expr} BETWEEN DATE '{s.replace(day=1).isoformat()}' AND DATE '{e.replace(day=1).isoformat()}'"
        if al == "month_key" or kind == "number_yyyymm":
            return f"{col} BETWEEN {s.strftime('%Y%m')} AND {e.strftime('%Y%m')}"
        if vk == "date" and kind == "date":
            return f"{expr} >= DATE '{s.isoformat()}' AND {expr} < DATE '{(e + timedelta(days=1)).isoformat()}'"
        return f"{expr} BETWEEN {_bound(vk, s)} AND {_bound(vk, e)}"
    vals = [str(v) for v in spec.get("values", [])]
    need = {"between": 2, "eq": 1, "gte": 1, "lte": 1, "in_list": 1, "last_days": 1}[op]
    if len(vals) < need:
        raise ValueError(f"the {op} filter on {col} needs {need} value{'s' if need > 1 else ''}")
    if op == "last_days":
        if not vals[0].lstrip("-").isdigit():
            raise ValueError("days must be a whole number")
        n = int(vals[0])
        if not 0 < n <= 3660:
            raise ValueError("days must be between 1 and 3660")
        return f"{expr} >= TRUNC(SYSDATE) - {n}" if vk == "date" else f"{col} >= TO_NUMBER(TO_CHAR(TRUNC(SYSDATE) - {n}, '{'YYYYMMDD' if kind == 'number_yyyymmdd' else 'YYYYMM'}'))"
    for v in vals:
        if not _ISO.match(v) and not (vk != "date" and v.isdigit()):
            raise ValueError(f"'{v}' is not a date (use YYYY-MM-DD)")
    lit = lambda v: _bound(vk, _d(v)) if _ISO.match(v) else v          # noqa: E731
    if op == "between":
        return f"{expr} BETWEEN {lit(vals[0])} AND {lit(vals[1])}"
    if op == "eq":
        return f"{expr} = {lit(vals[0])}"
    if op == "gte":
        return f"{expr} >= {lit(vals[0])}"
    if op == "lte":
        return f"{expr} <= {lit(vals[0])}"
    return f"{expr} IN ({', '.join(lit(v) for v in vals)})"


def table_filter(conds: List[Dict[str, Any]], period: Optional[Dict[str, Any]] = None, join: str = "AND") -> str:
    parts = [predicate(c, period) for c in conds]
    j = " OR " if join.upper() == "OR" else " AND "
    return j.join(f"({p})" if len(parts) > 1 and j == " OR " else p for p in parts)


def _conjuncts(node) -> List[str]:
    """The AND-ed parts of a condition, each as a normalised string (brackets, spacing and case ignored)."""
    from sqlglot import exp
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.And):
        return _conjuncts(node.left) + _conjuncts(node.right)
    return [re.sub(r"\s+", "", node.sql(dialect="oracle", comments=False)).upper().replace("(", "").replace(")", "")]


def verify_predicates(sql: str, expected: List[str]) -> Dict[str, Any]:
    """Each expected WHERE fragment must be a real AND-ed condition of a WHERE or JOIN ... ON in the parsed SQL. A fragment that only
    appears in a comment, a string, or inside an OR with something else does not count; a missing one is reported."""
    import sqlglot
    from sqlglot import exp
    tree = _parse_sql(sql)
    present: set = set()
    if tree is not None:
        for w in tree.find_all(exp.Where):
            present.update(_conjuncts(w.this))
        for j in tree.find_all(exp.Join):
            on = j.args.get("on")
            if on is not None:
                present.update(_conjuncts(on))
    missing = []
    for e in expected:
        if not e:
            continue
        try:
            need = _conjuncts(sqlglot.parse_one(e, read="oracle"))
        except Exception:                                              # noqa: BLE001
            missing.append(e)
            continue
        if not all(n in present for n in need):
            missing.append(e)
    return {"checked": len([e for e in expected if e]), "missing": missing, "verified": not missing}


def large_table(rows: Optional[int], has_filter: bool) -> Optional[str]:
    if rows is None:
        return None
    if rows >= LARGE_ROWS and not has_filter:
        return f"About {rows:,} rows and no date filter. A full scan could run for a long time; add a date range."
    return None


PRESETS = {
    "last_month": "Last full month",
    "month_to_date": "Month to date",
    "last_30_days": "Last 30 days",
    "prior_quarter": "Prior quarter",
}


def preset_period(name: str, today: Optional[date] = None) -> Dict[str, str]:
    t = today or date.today()
    if name == "last_month":
        e = t.replace(day=1) - timedelta(days=1)
        return {"start": e.replace(day=1).isoformat(), "end": e.isoformat()}
    if name == "month_to_date":
        return {"start": t.replace(day=1).isoformat(), "end": t.isoformat()}
    if name == "last_30_days":
        return {"start": (t - timedelta(days=29)).isoformat(), "end": t.isoformat()}
    if name == "prior_quarter":
        q = (t.month - 1) // 3
        y, qs = (t.year - 1, 10) if q == 0 else (t.year, (q - 1) * 3 + 1)
        s = date(y, qs, 1)
        return {"start": s.isoformat(), "end": _last_day(date(y, qs + 2, 1)).isoformat()}
    raise ValueError(f"unknown preset {name}")


def claude_spec(tests_by_table: Dict[str, Dict[str, Any]], period: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """What Claude is told about filters: one CTE per table (name, access path, WHERE, keys). It must reuse the CTE text unchanged."""
    ctes = []
    for name, t in sorted(tests_by_table.items()):
        alias = re.sub(r"[^A-Z0-9_]", "_", name.upper().split(".")[-1])[:24] + "_F"
        frm = f"{name}" + (f"@{t['via']}" if t.get("via") else "")
        w = f" WHERE {t['where']}" if t.get("where") else ""
        ctes.append({"table": name, "alias": alias, "cte": f"{alias} AS (SELECT * FROM {frm}{w})", "where": t.get("where") or "", "keys": t.get("keys") or []})
    return {"period": period, "ctes": ctes, "rules": ["Use each CTE exactly as given; do not rewrite its WHERE.", "Filter on the remote side (inside the CTE), never after a join over a link."]}
