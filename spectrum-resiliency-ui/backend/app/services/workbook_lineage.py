"""Workbook lineage: parse a mapping workbook once, then answer from the parse.

Shared by the S2TM screen and the Insight Agent (both call `build()`), so there is one parser and one set of rules.

  build(rows)            -> {"inventory", "defects", "edges", "sql_cells"}
  inventory(rows)        -> one entry per table: role, row count, mapped columns, where it was found
  defects(inventory)     -> 'NA' / blank schema, concatenated names, no mapped columns, each with a proposed fix
  edges(rows)            -> column-level graph: source column -> target column, with sheet + row
  sql_cells(rows)        -> every SQL cell with the tables and columns sqlglot finds in it

`rows` are the mapping rows from `req_doc.mappings()`; each carries `where` ("Sheet1 row 12").
"""
from __future__ import annotations

import re
from collections import OrderedDict
from typing import Any, Dict, Iterable, List, Optional

import sqlglot
from sqlglot import exp

_BLANK = {"", "NA", "N/A", "NONE", "NULL", "-", "--", "TBD", "TBC", "?", "??"}
_NAME = re.compile(r"^[A-Z][A-Z0-9_$#]*$")


def _clean(v: Any) -> str:
    return " ".join(str(v or "").split()).upper().replace(" ", "_")


def _is_blank(v: str) -> bool:
    return v.strip().upper() in _BLANK


def _sheet_row(where: str) -> Dict[str, Any]:
    m = re.match(r"^(.*?)(?:,)?\s+row\s+(\d+)$", where or "")
    return {"sheet": (m.group(1) if m else where) or "", "row": int(m.group(2)) if m else None}


def inventory(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every table the workbook names, as target and/or source, with row counts and mapped columns."""
    inv: "OrderedDict[tuple, Dict[str, Any]]" = OrderedDict()

    def touch(schema: str, table: str, role: str, col: str, where: str) -> None:
        if not table:
            return
        key = (schema, table)
        e = inv.setdefault(key, {"schema": schema, "table": table, "roles": [], "rows": 0, "columns": [], "where": []})
        if role not in e["roles"]:
            e["roles"].append(role)
        e["rows"] += 1
        if col and col not in e["columns"]:
            e["columns"].append(col)
        if where and where not in e["where"] and len(e["where"]) < 5:
            e["where"].append(where)

    for r in rows:
        w = r.get("where", "")
        touch(r.get("target_schema", ""), r.get("target_table", ""), "target", r.get("target_column", ""), w)
        touch(r.get("source_schema", ""), r.get("source_table", ""), "source", r.get("source_column", ""), w)
    out = []
    for e in inv.values():
        e["name"] = f"{e['schema']}.{e['table']}" if e["schema"] else e["table"]
        e["mapped_columns"] = len(e["columns"])
        out.append(e)
    return out


def defects(inv: List[Dict[str, Any]], known: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    """What stops a table being checked, with the fix to propose. `known` = schema.table names the database already has."""
    known_set = {k.upper() for k in (known or [])}
    out: List[Dict[str, Any]] = []
    for e in inv:
        base = {"table": e["name"], "schema": e["schema"], "name": e["table"], "where": (e["where"] or [""])[0]}
        if _is_blank(e["schema"]):
            out.append({**base, "kind": "schema_missing", "message": f"{e['table']} has no schema in the workbook (\"{e['schema'] or 'blank'}\").",
                        "fix": {"action": "set_schema", "options": sorted({k.split('.')[0] for k in known_set if k.endswith('.' + e['table'])})}})
        elif not _NAME.match(e["schema"]):
            out.append({**base, "kind": "schema_invalid", "message": f"Schema \"{e['schema']}\" is not a valid Oracle name.", "fix": {"action": "set_schema", "options": []}})
        # two table names run together: PARTY_ROLEPARTY_SITE, or separated by / , ; & +
        parts = [p for p in re.split(r"[/,;&+]|\s+AND\s+", e["table"]) if p]
        if len(parts) > 1:
            out.append({**base, "kind": "concatenated", "message": f"\"{e['table']}\" looks like {len(parts)} table names joined together.",
                        "fix": {"action": "split_table", "options": parts}})
        elif not _NAME.match(e["table"]):
            out.append({**base, "kind": "table_invalid", "message": f"Table name \"{e['table']}\" is not a valid Oracle name.", "fix": {"action": "rename_table", "options": []}})
        if e["mapped_columns"] == 0:
            out.append({**base, "kind": "no_columns", "message": f"{e['name']} has no mapped columns, so there is nothing to compare.", "fix": {"action": "skip_table", "options": []}})
    return out


# --------------------------------------------------------------- SQL cells and the column graph
def _parse(sql: str):
    try:
        return sqlglot.parse_one(sql, read="oracle")
    except Exception:                                                  # noqa: BLE001
        try:
            return sqlglot.parse_one(f"SELECT {sql} FROM DUAL", read="oracle")
        except Exception:                                              # noqa: BLE001
            return None


def sql_cells(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        s = (r.get("logic_sql") or "").strip()
        if not s:
            continue
        tree = _parse(s)
        tables = sorted({(f"{t.db}.{t.name}" if t.db else t.name).upper() for t in tree.find_all(exp.Table)}) if tree is not None else []
        tables = [t for t in tables if t != "DUAL"]
        cols = sorted({c.name.upper() for c in tree.find_all(exp.Column)}) if tree is not None else []
        out.append({"id": r.get("id"), **_sheet_row(r.get("where", "")), "target": f"{r.get('target_table', '')}.{r.get('target_column', '')}",
                    "sql": s, "tables": tables, "columns": cols, "parsed": tree is not None})
    return out


def edges(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """source column -> target column, one edge per mapping row, with the transformation and where it is written."""
    out = []
    for r in rows:
        if not (r.get("target_column") and (r.get("source_column") or r.get("logic_sql"))):
            continue
        out.append({"from": f"{r.get('source_schema', '')}.{r.get('source_table', '')}.{r.get('source_column', '')}".strip("."),
                    "to": f"{r.get('target_schema', '')}.{r.get('target_table', '')}.{r.get('target_column', '')}".strip("."),
                    "logic": r.get("logic_sql") or r.get("transformation") or "", "id": r.get("id"), **_sheet_row(r.get("where", ""))})
    return out


def _same_col(a: str, b: str) -> bool:
    """TABLE.COLUMN may match SCHEMA.TABLE.COLUMN, but never on a blank part or a bare column name."""
    pa, pb = a.upper().split("."), b.upper().split(".")
    if any(not x for x in pa + pb):
        return False
    if len(pa) == len(pb):
        return pa == pb
    short, long_ = (pa, pb) if len(pa) < len(pb) else (pb, pa)
    return len(short) >= 2 and long_[-len(short):] == short


def upstream(rows: List[Dict[str, Any]], target: str, depth: int = 6) -> List[Dict[str, Any]]:
    """Every edge that feeds `target` (SCHEMA.TABLE.COLUMN or TABLE.COLUMN), following sources back through the workbook."""
    es = edges(rows)
    want = target.upper()
    seen: set = set()
    out: List[Dict[str, Any]] = []
    frontier = [want]
    for _ in range(depth):
        nxt = []
        for e in es:
            to = e["to"].upper()
            if any(_same_col(to, f) for f in frontier) and e["id"] not in seen:
                seen.add(e["id"])
                out.append(e)
                nxt.append(e["from"].upper())
        if not nxt:
            break
        frontier = nxt
    return out


def build(rows: List[Dict[str, Any]], known: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    inv = inventory(rows)
    return {"inventory": inv, "defects": defects(inv, known), "edges": edges(rows), "sql_cells": sql_cells(rows)}
