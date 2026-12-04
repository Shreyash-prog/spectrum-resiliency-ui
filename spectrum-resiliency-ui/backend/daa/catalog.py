"""
Auto-built catalog of one target's allowed schemas, from Oracle's data dictionary:
tables (comment, approximate rows, last analyzed, partitioning, indexed columns, unique keys), columns (type,
comment, distinct count, null count), primary/foreign keys. Everything comes from ALL_* dictionary views the
read-only account can see; nothing is typed in by a person (v7: CATALOG_VERSION 2 adds the statistics).

No human input needed. Built with three bulk dictionary queries per schema, cached on disk
(<uploads_dir>/catalog/<ENV>_<DB>.json) for settings.catalog_ttl_hours, refreshed in the
background. `search(target, text)` is the tool Claude uses to find where things live.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import db
from .config import TargetConfig, get_config

log = logging.getLogger("daa.catalog")

CATALOG_VERSION = 2          # bump when build() adds fields: older cached files are rebuilt on first use

_lock = threading.Lock()
_building: set = set()
_mem: Dict[str, Dict[str, Any]] = {}

_STOP = {"the", "a", "an", "of", "for", "by", "and", "or", "in", "on", "to", "with", "from", "table", "tables",
         "column", "columns", "data", "which", "what", "where", "how", "many", "per", "each", "all", "show", "me"}


def _path(target: TargetConfig) -> Path:
    d = get_config().uploads_dir / "catalog"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d / f"{target.env}_{target.db}.json"


# --------------------------------------------------------------------------- #
# Build
# --------------------------------------------------------------------------- #

def _apply_unique(t: Dict[str, Any], r: Dict[str, Any]) -> None:
    t.setdefault("_uq", {}).setdefault(r["constraint_name"], []).append(r["column_name"])


def _apply_partition(t: Dict[str, Any], r: Dict[str, Any]) -> None:
    p = t.setdefault("partition", {"type": r["partitioning_type"], "columns": [], "count": int(r["partition_count"] or 0)})
    if r["column_name"] and r["column_name"] not in p["columns"]:
        p["columns"].append(r["column_name"])


def _apply_index(t: Dict[str, Any], r: Dict[str, Any]) -> None:
    cols = t.setdefault("indexed", [])
    if r["column_name"] not in cols:
        cols.append(r["column_name"])


def _apply_analyzed(t: Dict[str, Any], r: Dict[str, Any]) -> None:
    t["last_analyzed"] = str(r["last_analyzed"])[:19] if r["last_analyzed"] else None


_EXTRA_QUERIES = [
    ("""SELECT k.table_name, k.constraint_name, kc.column_name
          FROM all_constraints k JOIN all_cons_columns kc ON kc.owner = k.owner AND kc.constraint_name = k.constraint_name
         WHERE k.owner = :o AND k.constraint_type = 'U' ORDER BY k.table_name, k.constraint_name, kc.position""", _apply_unique),
    ("""SELECT p.table_name, p.partitioning_type, p.partition_count, pk.column_name
          FROM all_part_tables p LEFT JOIN all_part_key_columns pk
            ON pk.owner = p.owner AND pk.name = p.table_name AND pk.object_type = 'TABLE'
         WHERE p.owner = :o ORDER BY p.table_name, pk.column_position""", _apply_partition),
    ("""SELECT ic.table_name, ic.column_name
          FROM all_ind_columns ic WHERE ic.table_owner = :o AND ic.column_position = 1""", _apply_index),
    ("""SELECT table_name, last_analyzed FROM all_tables WHERE owner = :o""", _apply_analyzed),
]

def build(target: TargetConfig) -> Dict[str, Any]:
    started = time.time()
    tables: Dict[str, Dict[str, Any]] = {}
    with db.target_conn(target) as conn:
        for schema in target.catalog_schemas:
            s = schema.upper()
            for r in db.fetch_all(conn, """
                SELECT t.table_name, c.comments, t.num_rows, 'TABLE' AS kind
                  FROM all_tables t LEFT JOIN all_tab_comments c ON c.owner = t.owner AND c.table_name = t.table_name
                 WHERE t.owner = :o
                UNION ALL
                SELECT v.view_name, c.comments, NULL, 'VIEW'
                  FROM all_views v LEFT JOIN all_tab_comments c ON c.owner = v.owner AND c.table_name = v.view_name
                 WHERE v.owner = :o""", {"o": s}):
                tables[f"{s}.{r['table_name']}"] = {"schema": s, "table": r["table_name"], "kind": r["kind"],
                                                    "comment": (r["comments"] or "")[:300],
                                                    "rows": int(r["num_rows"]) if r["num_rows"] is not None else None,
                                                    "columns": [], "pk": [], "fks": []}
            for r in db.fetch_all(conn, """
                SELECT c.table_name, c.column_name, c.data_type, c.data_length, c.data_precision, c.data_scale,
                       c.nullable, cc.comments, c.column_id
                  FROM all_tab_columns c LEFT JOIN all_col_comments cc
                    ON cc.owner = c.owner AND cc.table_name = c.table_name AND cc.column_name = c.column_name
                 WHERE c.owner = :o ORDER BY c.table_name, c.column_id""", {"o": s}):
                t = tables.get(f"{s}.{r['table_name']}")
                if t is None:
                    continue
                typ = r["data_type"]
                if typ == "NUMBER" and r["data_precision"]:
                    typ = f"NUMBER({int(r['data_precision'])},{int(r['data_scale'] or 0)})"
                elif typ in ("VARCHAR2", "CHAR", "NVARCHAR2") and r["data_length"]:
                    typ = f"{typ}({int(r['data_length'])})"
                t["columns"].append({"name": r["column_name"], "type": typ, "nullable": r["nullable"] == "Y",
                                     "comment": (r["comments"] or "")[:200]})
            # optimizer statistics per column: distinct and null counts tell key from dimension from free text
            try:
                for r in db.fetch_all(conn, """
                    SELECT table_name, column_name, num_distinct, num_nulls
                      FROM all_tab_col_statistics WHERE owner = :o AND num_distinct IS NOT NULL""", {"o": s}):
                    t = tables.get(f"{s}.{r['table_name']}")
                    if t is None:
                        continue
                    for c in t["columns"]:
                        if c["name"] == r["column_name"]:
                            c["distinct"] = int(r["num_distinct"]); c["nulls"] = int(r["num_nulls"] or 0)
                            break
            except Exception as exc:  # noqa: BLE001
                log.info("column statistics unavailable for %s: %s", s, exc)
            for r in db.fetch_all(conn, """
                SELECT k.table_name, k.constraint_type, k.constraint_name, kc.column_name, kc.position,
                       rk.owner AS r_owner, rk.table_name AS r_table
                  FROM all_constraints k
                  JOIN all_cons_columns kc ON kc.owner = k.owner AND kc.constraint_name = k.constraint_name
                  LEFT JOIN all_constraints rk ON rk.owner = k.r_owner AND rk.constraint_name = k.r_constraint_name
                 WHERE k.owner = :o AND k.constraint_type IN ('P', 'R')
                 ORDER BY k.table_name, k.constraint_name, kc.position""", {"o": s}):
                t = tables.get(f"{s}.{r['table_name']}")
                if t is None:
                    continue
                if r["constraint_type"] == "P":
                    t["pk"].append(r["column_name"])
                else:
                    t["fks"].append({"column": r["column_name"], "ref": f"{r['r_owner']}.{r['r_table']}"})
            # unique keys, partitioning, indexed columns, last analyzed: the discovery engine's join and filter hints
            for sql, apply in _EXTRA_QUERIES:
                try:
                    for r in db.fetch_all(conn, sql, {"o": s}):
                        t = tables.get(f"{s}.{r['table_name']}")
                        if t is not None:
                            apply(t, r)
                except Exception as exc:  # noqa: BLE001
                    log.info("catalog extra (%s) unavailable for %s: %s", sql.split()[1][:30], s, exc)
    for t in tables.values():
        uq = t.pop("_uq", {})
        t["unique"] = [cols for cols in uq.values() if cols]
    cat = {"target": target.code, "built_at": time.time(), "schemas": target.catalog_schemas, "version": CATALOG_VERSION,
           "table_count": len(tables), "tables": list(tables.values()), "build_sec": round(time.time() - started, 1)}
    try:
        from . import discovery
        cat["lexicon"] = discovery.mine_abbreviations(cat)          # abbreviations learned from the comments themselves
    except Exception as exc:  # noqa: BLE001
        log.info("lexicon mining skipped: %s", exc)
    path = _path(target)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cat, default=str), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    with _lock:
        _mem[target.code] = cat
    log.info("Catalog built for %s: %d tables in %.1fs", target.code, len(tables), cat["build_sec"])
    return cat


def get(target: TargetConfig, wait: bool = False) -> Optional[Dict[str, Any]]:
    """Cached catalog, refreshed in the background when older than the TTL. None while the
    very first build is still running (unless wait=True)."""
    ttl = get_config().settings.catalog_ttl_hours * 3600
    with _lock:
        cat = _mem.get(target.code)
    if cat is None:
        try:
            cat = json.loads(_path(target).read_text(encoding="utf-8"))
            with _lock:
                _mem[target.code] = cat
        except (OSError, json.JSONDecodeError):
            cat = None
    fresh = cat is not None and time.time() - cat.get("built_at", 0) < ttl and int(cat.get("version") or 1) >= CATALOG_VERSION
    if cat is None and wait:
        return build(target)
    if not fresh:
        _refresh_async(target)
    return cat


def _refresh_async(target: TargetConfig) -> None:
    with _lock:
        if target.code in _building:
            return
        _building.add(target.code)

    def run() -> None:
        try:
            build(target)
        except Exception as exc:  # noqa: BLE001
            log.warning("Catalog build failed for %s: %s", target.code, exc)
        finally:
            with _lock:
                _building.discard(target.code)
    threading.Thread(target=run, daemon=True, name=f"catalog-{target.code}").start()


# --------------------------------------------------------------------------- #
# Search
# --------------------------------------------------------------------------- #

def _words(text: str) -> List[str]:
    out = []
    for w in re.findall(r"[a-z0-9_]{2,}", (text or "").lower()):
        if w in _STOP:
            continue
        out.append(w)
        # split snake_case / plural variants so "orders" finds ORDER_ID and SALES_ORDER
        if w.endswith("s") and len(w) > 3:
            out.append(w[:-1])
    return list(dict.fromkeys(out))


def search(target: TargetConfig, text: str, limit: int = 12) -> Dict[str, Any]:
    cat = get(target)
    if cat is None:
        _refresh_async(target)
        return {"error": "The catalog for this database is being built for the first time (a minute or two); "
                         "use list_tables with name_filter meanwhile and try search_schema again shortly."}
    words = _words(text)
    if not words:
        return {"error": "Give a few words to search for (table, column or business terms)"}
    hits = []
    for t in cat["tables"]:
        name = t["table"].lower(); comment = t["comment"].lower()
        score = 0
        matched_cols = []
        for w in words:
            if w == name:
                score += 10
            elif w in name:
                score += 5
            if w in comment:
                score += 3
        for c in t["columns"]:
            cn = c["name"].lower(); cc = c["comment"].lower()
            cs = sum((3 if w == cn else 2 if w in cn else 0) + (1 if w in cc else 0) for w in words)
            if cs:
                score += min(cs, 4)
                matched_cols.append({"name": c["name"], "type": c["type"], "comment": c["comment"]})
        if score:
            hits.append((score, t, matched_cols[:8]))
    hits.sort(key=lambda h: (-h[0], -(h[1]["rows"] or 0)))
    out = []
    for score, t, cols in hits[:limit]:
        out.append({"table": f"{t['schema']}.{t['table']}", "kind": t["kind"], "rows": t["rows"], "comment": t["comment"],
                    "matched_columns": cols, "column_count": len(t["columns"]), "pk": t["pk"],
                    "fks": t["fks"][:6], "score": score})
    return {"query": text, "matches": out, "count": len(out), "catalog_tables": cat["table_count"],
            "catalog_age_min": int((time.time() - cat.get("built_at", 0)) / 60),
            "note": "Call describe_table before using a table; search only finds candidates."}


def related(target: TargetConfig, table: str) -> Dict[str, Any]:
    """Tables linked by foreign keys to the given one, both directions."""
    cat = get(target)
    if cat is None:
        return {"error": "Catalog not built yet"}
    key = table.upper()
    if "." not in key:
        key = f"{target.default_schema.upper()}.{key}"
    outgoing, incoming = [], []
    for t in cat["tables"]:
        full = f"{t['schema']}.{t['table']}"
        if full == key:
            outgoing = t["fks"]
        for fk in t["fks"]:
            if fk["ref"].upper() == key:
                incoming.append({"table": full, "column": fk["column"]})
    return {"table": key, "references": outgoing, "referenced_by": incoming[:40]}


def erd(target: TargetConfig, tables: List[str], include_columns: str = "keys", max_columns: int = 12) -> Dict[str, Any]:
    """Mermaid erDiagram for the given tables (keys and FK relationships from the catalog).
    include_columns: 'keys' (PK/FK only), 'all' (up to max_columns), 'none'."""
    import re as _re
    cat = get(target)
    if cat is None:
        return {"error": "Catalog not built yet"}
    by_name = {f"{t['schema']}.{t['table']}".upper(): t for t in cat["tables"]}
    wanted: List[str] = []
    for raw in tables[:40]:
        key = str(raw).strip().upper()
        if not key:
            continue
        if "." not in key:
            key = f"{target.default_schema.upper()}.{key}"
        if key in by_name and key not in wanted:
            wanted.append(key)
    if not wanted:
        return {"error": "None of those tables are in the catalog", "hint": "Use search_schema to find exact names"}

    def ident(full: str) -> str:
        return _re.sub(r"[^A-Za-z0-9_]", "_", full.split(".", 1)[1])

    def mtype(t: str) -> str:
        return _re.sub(r"[^A-Za-z0-9_]", "_", (t or "x").split("(")[0].lower()) or "x"
    lines = ["erDiagram"]
    rels = set()
    for key in wanted:
        t = by_name[key]
        pk = set(t.get("pk") or []); fkcols = {fk["column"]: fk["ref"] for fk in t.get("fks") or []}
        lines.append(f"  {ident(key)} {{")
        cols = t.get("columns") or []
        shown = 0
        for c in cols:
            is_key = c["name"] in pk or c["name"] in fkcols
            if include_columns == "none" or (include_columns == "keys" and not is_key):
                continue
            if shown >= max_columns and not is_key:
                continue
            tag = " PK" if c["name"] in pk else (" FK" if c["name"] in fkcols else "")
            lines.append(f"    {mtype(c['type'])} {_re.sub(r'[^A-Za-z0-9_]', '_', c['name'])}{tag}")
            shown += 1
        lines.append("  }")
        for fk in t.get("fks") or []:
            ref = fk["ref"].upper()
            if ref in by_name:
                label = _re.sub(r"[^A-Za-z0-9_ ]", "", fk["column"]).lower()
                rels.add(f'  {ident(ref)} ||--o{{ {ident(key)} : "{label}"')
    # tables referenced by the wanted ones but not listed: show as boxes without columns
    extra = set()
    for key in wanted:
        for fk in by_name[key].get("fks") or []:
            ref = fk["ref"].upper()
            if ref in by_name and ref not in wanted:
                extra.add(ref)
    for ref in sorted(extra)[:15]:
        lines.append(f"  {ident(ref)} {{ }}")
    lines += sorted(rels)
    code = "\n".join(lines)
    return {"mermaid": code, "tables": wanted, "related_not_listed": sorted(extra)[:15], "relationships": len(rels)}
