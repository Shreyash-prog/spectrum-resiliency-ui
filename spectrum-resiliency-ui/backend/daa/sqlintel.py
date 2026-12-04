"""
SQL intelligence (all read-only):

  lineage(sql)             sources, targets, joins, filters, output columns and CTEs of a statement (sqlglot, Oracle
                           dialect, regex fallback) -- used to trace what a mapping/ETL script reads and writes
  check_objects(target, names)   which schema.table names exist in the current database and how big they are
                           (catalog cache first, then ALL_TABLES/ALL_VIEWS for schemas outside the catalog)
  validate(target, sql)    static checks (parses? objects resolvable? columns known? risky patterns?) and, for a
                           SELECT, a guarded 1-row dry run. Non-SELECT statements are analysed but never executed.

Nothing here can change data: execution always goes through tools.run_query (the SELECT-only guard).
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from . import catalog, db, docmodel, tools
from .config import TargetConfig

log = logging.getLogger("daa.sqlintel")


# --------------------------------------------------------------------------- #
# Lineage
# --------------------------------------------------------------------------- #

def lineage(sql: str) -> Dict[str, Any]:
    text = docmodel._strip_comments(sql or "").strip().rstrip(";")
    kind, target = docmodel.classify_sql(text)
    out: Dict[str, Any] = {"kind": kind, "target": target, "sources": [], "ctes": [], "joins": [], "filters": [],
                           "output_columns": [], "parse": "regex"}
    try:
        import sqlglot
        from sqlglot import exp
        tree = sqlglot.parse_one(text, read="oracle")
        out["parse"] = "sqlglot"
        ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
        out["ctes"] = sorted(ctes)
        srcs: List[str] = []
        for t in tree.find_all(exp.Table):
            name = _table_name(t)
            if not name or name in ctes or name == "dual":
                continue
            if target and name == target.lower():
                continue
            if name not in srcs:
                srcs.append(name)
        out["sources"] = srcs[:120]
        joins = []
        for j in tree.find_all(exp.Join):
            tbl = j.this
            name = (_table_name(tbl) if isinstance(tbl, exp.Table) else "") or tbl.sql(dialect="oracle")[:60]
            on = j.args.get("on")
            joins.append({"table": name.lower(), "side": (j.side or "INNER").upper(), "on": on.sql(dialect="oracle")[:300] if on is not None else None})
        out["joins"] = joins[:120]
        wheres = [w.this.sql(dialect="oracle")[:400] for w in tree.find_all(exp.Where)]
        out["where_filters"] = wheres[:40]                     # WHERE only (the knowledge engine's "columns filtered on")
        # v7.5: predicates in JOIN ... ON and HAVING restrict rows just as WHERE does (a date window is often written
        # as JOIN DIM_DATE d ON ... AND d.CAL_YEAR = 2025); the critics read filters, so they must see them
        wheres += [j.args["on"].sql(dialect="oracle")[:400] for j in tree.find_all(exp.Join) if j.args.get("on") is not None]
        wheres += [h.this.sql(dialect="oracle")[:400] for h in tree.find_all(exp.Having)]
        out["filters"] = wheres[:40]
        sel = tree if isinstance(tree, exp.Select) else tree.find(exp.Select)
        if sel is not None:
            out["output_columns"] = [e.alias_or_name for e in sel.expressions][:200]
        out["has_group_by"] = tree.find(exp.Group) is not None
        out["has_window"] = tree.find(exp.Window) is not None
        out["subquery_count"] = sum(1 for _ in tree.find_all(exp.Subquery))
    except Exception as exc:  # noqa: BLE001
        out["sources"] = [t for t in docmodel.referenced_tables(text) if not target or t != target.lower()]
        out["parse_note"] = f"sqlglot could not parse this Oracle SQL fully ({str(exc).splitlines()[0][:120]}); table list is from pattern matching"
    out["risk_flags"] = _risk_flags(text, out)
    return out


def _table_name(t: Any) -> str:
    """schema.table, keeping a database link: sqlglot reads edw.fact@link.world as catalog=edw, db=fact@link, name=world."""
    parts = [p for p in (getattr(t, "catalog", ""), getattr(t, "db", ""), getattr(t, "name", "")) if p]
    full = ".".join(parts).lower()
    if "@" in full:
        return full
    return ".".join(parts[-2:]).lower()


def _risk_flags(text: str, lin: Dict[str, Any]) -> List[str]:
    flags: List[str] = []
    low = text.lower()
    if re.search(r"\bselect\s+\*", low):
        flags.append("SELECT * (column drift risk if the source changes)")
    if lin.get("joins") and any(j.get("on") is None and j.get("side") not in ("CROSS",) for j in lin["joins"]):
        flags.append("join without ON (cartesian product)")
    if re.search(r"'\d{4}-\d{2}-\d{2}'|date\s*'\d{4}", low) and "1900" not in low and "1901" not in low:
        flags.append("hard-coded date literal")
    if re.search(r"\bnvl\s*\([^)]*,\s*'?\s*(unknown|n/a|na|-1|0)\b", low):
        flags.append("default values substituted for NULL (check they are intended)")
    if re.search(r"\bdistinct\b", low) and lin.get("has_group_by"):
        flags.append("DISTINCT together with GROUP BY (possible duplicate masking)")
    if re.search(r"\brownum\b", low) and "order by" not in low:
        flags.append("ROWNUM without ORDER BY (non-deterministic rows)")
    if "sysdate" in low:
        flags.append("depends on SYSDATE (results change by run day; check job-control date usage)")
    if re.search(r"\bunion\s+(?!all)", low):
        flags.append("UNION without ALL (implicit de-duplication and a sort)")
    return flags


# --------------------------------------------------------------------------- #
# Objects
# --------------------------------------------------------------------------- #

def _split_name(raw: str, default_schema: str) -> Tuple[Optional[str], Optional[str], str, bool]:
    """'schema.table', '"Mixed"."Case"', 'table', 'schema.table@link' -> (schema, table, display name, through_link).
    Unquoted parts are upper-cased (Oracle's rule); quoted parts keep their exact case."""
    text = str(raw or "").strip()
    link = "@" in text
    if link:
        text = text.split("@", 1)[0]
    parts = re.findall(r'"([^"]+)"|([^.\s"]+)', text)
    toks = [(q if q else u.upper()) for q, u in parts]
    if not toks:
        return None, None, "", link
    if len(toks) == 1:
        toks = [default_schema.upper(), toks[0]]
    sch, tab = toks[0], toks[1]
    return sch, tab, f"{sch}.{tab}" + ("@" + str(raw).split("@", 1)[1].strip().upper() if link else ""), link


def _protected(schema: str, table: str) -> bool:
    """Oracle's own schemas and the app's own tables (accounts, audit, app store): never described, counted or confirmed to exist here."""
    try:
        from app import schema_scope
        if schema_scope.is_system(schema):
            return True
    except Exception:                                                  # noqa: BLE001
        if schema.upper() in {"SYS", "SYSTEM", "XDB", "MDSYS", "CTXSYS", "DBSNMP", "OUTLN", "WMSYS", "ORDSYS", "LBACSYS"}:
            return True
    try:
        from app.services.sql_safety import is_sensitive_table
        return bool(is_sensitive_table(schema, table))
    except Exception:                                                  # noqa: BLE001
        return table.upper().startswith(("APP_", "SO_"))


def check_objects(target: TargetConfig, names: List[str]) -> Dict[str, Any]:
    """For each schema.table / table name: does it exist in this database (what the RO account can see), rows,
    kind, and whether the agent may query it (an allowed schema AND not a protected object: the same rule the SQL guard applies).
    Oracle's system schemas and the app's own tables are answered 'protected' with no existence, row count or kind; names through a database link are not looked up."""
    cat = catalog.get(target) or {"tables": []}
    by_name = {f"{t['schema']}.{t['table']}": t for t in cat.get("tables", [])}
    allowed = {s.upper() for s in target.allowed_schemas}
    results = []
    unknown: List[str] = []
    for raw in names[:80]:
        sch, tab, key, link = _split_name(str(raw), target.default_schema)
        if not key:
            continue
        if link:
            results.append({"name": key, "exists": None, "queryable": False,
                            "note": "this name goes through a database link: the dictionary check cannot see remote objects. Run a small SELECT ... WHERE 1 = 0 on it to test."})
            continue
        if _protected(sch, tab):
            results.append({"name": key, "exists": None, "queryable": False, "protected": True,
                            "note": "protected: Oracle system objects and the application's own tables are not available to the agent, so nothing is reported about them."})
            continue
        hit = by_name.get(key)
        if hit:
            results.append({"name": key, "exists": True, "kind": hit.get("kind"), "rows": hit.get("rows"), "columns": len(hit.get("columns") or []),
                            "queryable": sch.upper() in allowed, "comment": (hit.get("comment") or "")[:160]})
        else:
            unknown.append(key)
    if unknown:
        found = _lookup_all_objects(target, unknown)
        err = found.get("__error__")
        for key in unknown:
            sch = key.split(".", 1)[0]
            f = found.get(key) if not err else None
            if f:
                results.append({"name": key, "exists": True, "kind": f["kind"], "rows": f.get("rows"), "columns": f.get("columns"),
                                "queryable": sch.upper() in allowed and f["kind"] in ("TABLE", "VIEW", "MATERIALIZED VIEW"),
                                "note": None if sch.upper() in allowed else "outside the allowed schemas: visible in the dictionary, not queryable here (a Spectrum setting, not a privilege problem)"})
            elif err:
                results.append({"name": key, "exists": None, "queryable": False,
                                "note": f"could not be checked ({err['code']}): the dictionary lookup failed, so this says nothing about whether the table exists or is granted. Try again or run a small SELECT on it."})
            else:
                results.append({"name": key, "exists": False, "queryable": False,
                                "note": "not visible to this database account (does not exist, no grant, or lives in another database/environment)"})
    return {"target": target.code, "objects": results, "missing": [r["name"] for r in results if r["exists"] is False],
            "note": "Existence is judged from what this read-only account can see in ALL_TABLES/ALL_VIEWS."}


def _lookup_all_objects(target: TargetConfig, keys: List[str]) -> Dict[str, Dict[str, Any]]:
    """Look the objects up in the dictionary. If the lookup itself fails (timeout, connection, ORA error) the result carries '__error__' so the caller says
    'could not be checked', never 'not visible' (that would send people chasing a grant that is fine)."""
    out: Dict[str, Dict[str, Any]] = {}
    pairs = [(k.split(".", 1)[0], k.split(".", 1)[1]) for k in keys if "." in k]
    if not pairs:
        return out
    try:
        from . import db as _db
        with _db.target_conn(target) as conn:      # read-only connection of the target
            for i in range(0, len(pairs), 20):
                chunk = pairs[i:i + 20]
                binds: Dict[str, Any] = {}
                conds = []
                for j, (sch, tab) in enumerate(chunk):
                    binds[f"s{j}"] = sch; binds[f"t{j}"] = tab
                    conds.append(f"(owner = :s{j} AND table_name = :t{j})")
                rows = _db.fetch_all(conn, "SELECT owner, table_name, 'TABLE' AS kind, num_rows AS approx_rows FROM all_tables WHERE " + " OR ".join(conds) +
                                           " UNION ALL SELECT owner, view_name, 'VIEW', NULL FROM all_views WHERE " +
                                           " OR ".join(c.replace("table_name", "view_name") for c in conds) +
                                           " UNION ALL SELECT owner, mview_name, 'MATERIALIZED VIEW', NULL FROM all_mviews WHERE " +
                                           " OR ".join(c.replace("table_name", "mview_name") for c in conds), binds)
                for r in rows:
                    out[f"{r['owner']}.{r['table_name']}".upper()] = {"kind": r["kind"], "rows": r.get("approx_rows"), "columns": None}
    except Exception as exc:  # noqa: BLE001
        log.warning("object lookup failed: %s", exc)
        import re as _re
        m = _re.search(r"\b(ORA|DPY)-\d{4,5}\b", str(exc))
        out["__error__"] = {"kind": "ERROR", "code": m.group(0) if m else type(exc).__name__}
    return out


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #

def validate(target: TargetConfig, sql: str, dry_run: bool = True) -> Dict[str, Any]:
    text = (sql or "").strip()
    out: Dict[str, Any] = {"ok": False, "errors": [], "warnings": [], "executed": False}
    if not text:
        out["errors"].append("empty SQL"); return out
    lin = lineage(text)
    out["kind"] = lin["kind"]; out["target_object"] = lin.get("target"); out["sources"] = lin["sources"]
    out["risk_flags"] = lin["risk_flags"]
    if lin.get("parse_note"):
        out["warnings"].append(lin["parse_note"])
    # objects
    objs = check_objects(target, lin["sources"] + ([lin["target"]] if lin.get("target") else []))
    missing = objs["missing"]
    not_queryable = [o["name"] for o in objs["objects"] if o["exists"] and not o["queryable"]]
    out["objects"] = objs["objects"]
    if missing:
        out["warnings"].append("objects not visible in this database: " + ", ".join(missing))
    if not_queryable:
        out["warnings"].append("objects outside the allowed schemas (cannot be queried from here): " + ", ".join(not_queryable))
    # columns against the catalog where possible
    unknown_cols = _unknown_columns(target, text, lin)
    if unknown_cols:
        out["warnings"].append("columns not found on their tables (alias resolution is best effort): " + ", ".join(unknown_cols[:15]))
    if lin["kind"] != "select":
        out["warnings"].append(f"{lin['kind'].replace('_', ' ')} statements are never executed by this tool (read-only); static checks only")
        out["ok"] = not out["errors"]
        return out
    if dry_run:
        probe = f"SELECT * FROM (\n{text.rstrip(';')}\n) daa_probe FETCH FIRST 1 ROWS ONLY"
        qr = tools.run_query(target, probe, purpose="validate_sql dry run", row_cap=1, timeout_sec=min(60, target.timeout_sec))
        out["executed"] = True
        if qr.error:
            out["errors"].append(f"{qr.status}: {qr.error}")
        else:
            out["columns"] = qr.columns
            out["elapsed_ms"] = qr.elapsed_ms
            out["sample_row"] = qr.rows[0] if qr.rows else None
    out["ok"] = not out["errors"]
    return out


def _unknown_columns(target: TargetConfig, text: str, lin: Dict[str, Any]) -> List[str]:
    try:
        import sqlglot
        from sqlglot import exp
        tree = sqlglot.parse_one(docmodel._strip_comments(text).rstrip(";"), read="oracle")
    except Exception:  # noqa: BLE001
        return []
    cat = catalog.get(target) or {"tables": []}
    cols_by_table = {f"{t['schema']}.{t['table']}".upper(): {c["name"].upper() for c in t.get("columns") or []} for t in cat.get("tables", [])}
    aliases: Dict[str, str] = {}
    for t in tree.find_all(exp.Table):
        name = ".".join(p for p in (t.db, t.name) if p).upper()
        if "." not in name:
            name = f"{target.default_schema.upper()}.{name}"
        if t.alias:
            aliases[t.alias.upper()] = name
        aliases.setdefault(name.split(".")[-1], name)
    unknown: List[str] = []
    for c in tree.find_all(exp.Column):
        if not c.table:
            continue
        tbl = aliases.get(c.table.upper())
        if not tbl or tbl not in cols_by_table:
            continue
        if c.name.upper() not in cols_by_table[tbl] and c.name != "*":
            u = f"{c.table}.{c.name}"
            if u not in unknown:
                unknown.append(u)
    return unknown


# --------------------------------------------------------------------------- #
# Query advisor (v7): what the optimizer would tell you, from the catalog alone -- no EXPLAIN PLAN (that writes to
# PLAN_TABLE and the account is read-only), no extra round trip. Advice is attached to run_query / extract results
# so the agent can fix a query BEFORE it times out on PROD.
# --------------------------------------------------------------------------- #

_BIG_ROWS = 5_000_000
_FUNC_ON_COL = re.compile(r"\b(TRUNC|TO_CHAR|TO_DATE|UPPER|LOWER|NVL|SUBSTR|EXTRACT|CAST)\s*\(\s*(?:[A-Za-z_][\w$#]*\.)?\"?([A-Za-z_][\w$#]*)\"?", re.I)


def advise(target: TargetConfig, sql: str) -> List[Dict[str, str]]:
    """[{level: warn|info, text}] -- partition pruning, huge scans without filters, SELECT * on wide tables,
    functions wrapped around partition/indexed columns, cartesian joins, missing row limit on raw selects."""
    from . import catalog, discovery
    out: List[Dict[str, str]] = []
    try:
        lin = lineage(sql)
    except Exception:  # noqa: BLE001
        return out
    if lin.get("kind") != "select":
        return out
    cat = catalog.get(target) or {}
    by = {f"{t['schema']}.{t['table']}".upper(): t for t in cat.get("tables", [])}
    upper = sql.upper()
    where = " ".join(lin.get("filters") or []).upper()
    has_group = " GROUP BY " in upper
    has_limit = "FETCH FIRST" in upper or "ROWNUM" in upper
    sel_star = re.search(r"SELECT\s+(\w+\.)?\*", sql, re.I) is not None
    funcs = {m.group(2).upper() for m in _FUNC_ON_COL.finditer(" ".join(lin.get("filters") or []))}
    for raw in lin.get("sources") or []:
        key = raw.upper() if "." in raw else f"{target.default_schema.upper()}.{raw.upper()}"
        t = by.get(key)
        if not t:
            continue
        rows = t.get("rows") or 0
        part = t.get("partition") or {}
        pcols = [c.upper() for c in part.get("columns") or []]
        if pcols:
            if not any(re.search(r"\b" + re.escape(c) + r"\b", where) for c in pcols):
                out.append({"level": "warn", "text": f"{key} is partitioned by {', '.join(pcols)} ({part.get('count')} partitions) and the WHERE clause "
                                                     f"does not filter on it: every partition will be read. Add a range on {pcols[0]}."})
            for c in pcols:
                if c in funcs:
                    out.append({"level": "warn", "text": f"a function is applied to the partition column {key}.{c} in WHERE (TRUNC/TO_CHAR...): "
                                                         f"partition pruning is lost. Compare the raw column to a range instead "
                                                         f"({c} >= DATE '2026-01-01' AND {c} < DATE '2026-02-01')."})
        if rows >= _BIG_ROWS and not where and not has_group:
            out.append({"level": "warn", "text": f"{key} has about {rows:,} rows and the query has no WHERE and no GROUP BY: it will scan the whole table. "
                                                 "Filter on the load/partition date or aggregate."})
        idx = [c.upper() for c in t.get("indexed") or []]
        for c in idx:
            if c in funcs and c not in pcols:
                out.append({"level": "info", "text": f"{key}.{c} is indexed but wrapped in a function in WHERE; the index cannot be used."})
        if sel_star and len(t.get("columns") or []) > 40:
            out.append({"level": "info", "text": f"SELECT * on {key} ({len(t['columns'])} columns): name the columns you need."})
    for flag in lin.get("risk_flags") or []:
        if "cartesian" in str(flag).lower() or "cross join" in str(flag).lower():
            out.append({"level": "warn", "text": f"{flag}: check the join conditions."})
    if not has_group and not has_limit and not where and lin.get("sources"):
        out.append({"level": "info", "text": "raw rows with no filter and no limit: the row cap applies; aggregate or add a window."})
    return out[:8]
