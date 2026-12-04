"""Bulk scripts from a query: pick configs with a SELECT, change them with a values file.

The team's own automation did this by hand: a SELECT on the metadata table chooses the
rows (any filter, any environment), a second file lists the CONFIG_JSON paths to change
and their new values, and INSERT / UPDATE / MERGE statements come out for every row.

parse_changes(text, name) reads the values file:
  - CSV / TSV with a header: config_path (or path), value, optional op (set | unset | merge)
  - JSON: {"path": value, ...}  or  [{"path": ..., "value": ..., "op": ...}, ...]
  - plain lines: "path = value", "path: value" or "path<TAB>value"; "# comments" are skipped
  Values are read as JSON when they are JSON (true, 5, null, [..], {..}, "quoted"), else as text.
  "@is_active", "@subject_area", "@start_time", "@end_time" change the row's columns.

keys_from(columns, rows) finds WORKFLOW_NM / MAPPING_NM / JOB_NM in the SELECT's result.
demo_select(sql, connection) runs the SELECT against the demo store (SQLite, JSON_VALUE kept).
"""
from __future__ import annotations

import csv
import io
import json
import re
from typing import Any, Dict, List, Optional, Tuple

PATH_RE = re.compile(r"^@?[A-Za-z_][A-Za-z0-9_\-]*(\[\d+\])?(\.[A-Za-z_][A-Za-z0-9_\-]*(\[\d+\])?)*$")
OPS = ("set", "unset", "merge")
COLUMNS = ("@is_active", "@subject_area", "@start_time", "@end_time")


def _value(raw: Any) -> Any:
    if not isinstance(raw, str):
        return raw
    s = raw.strip()
    if s == "":
        return ""
    if s[0] in '{["' or s in ("true", "false", "null") or re.fullmatch(r"-?\d+(\.\d+)?", s):
        try:
            return json.loads(s)
        except ValueError:
            return s
    return s


def _op(path: str, value: Any, op: Optional[str], where: str, errors: List[str]) -> Optional[Dict[str, Any]]:
    path = (path or "").strip()
    op = (op or "set").strip().lower() or "set"
    if not path:
        errors.append(f"{where}: no config path")
        return None
    if not PATH_RE.match(path):
        errors.append(f"{where}: {path!r} is not a config path (use dots, e.g. email.from or load.type)")
        return None
    if path.startswith("@") and path not in COLUMNS:
        errors.append(f"{where}: {path} is not a column; use one of {', '.join(COLUMNS)}")
        return None
    if op not in OPS:
        errors.append(f"{where}: op {op!r} is not one of {', '.join(OPS)}")
        return None
    if op == "merge" and not isinstance(value, dict):
        errors.append(f"{where}: merge needs a JSON object value")
        return None
    return {"op": op, "path": path, "value": None if op == "unset" else value}


def parse_changes(text: str, name: str = "") -> Tuple[List[Dict[str, Any]], List[str]]:
    """Returns (ops, errors). Later lines for the same path win, as in a script."""
    text = (text or "").lstrip("﻿")
    errors: List[str] = []
    ops: List[Dict[str, Any]] = []
    stripped = text.strip()
    if not stripped:
        return [], ["The changes file is empty"]
    if stripped[0] in "{[" or name.lower().endswith(".json"):
        try:
            data = json.loads(stripped)
        except ValueError as exc:
            return [], [f"Not valid JSON: {exc}"]
        if isinstance(data, dict):
            items = [{"path": k, "value": v} for k, v in data.items()]
        elif isinstance(data, list):
            items = data
        else:
            return [], ["JSON must be an object of path: value, or a list of {path, value, op}"]
        for i, it in enumerate(items, 1):
            if not isinstance(it, dict):
                errors.append(f"item {i}: expected an object")
                continue
            o = _op(str(it.get("path") or it.get("config_path") or ""), it.get("value"), it.get("op"), f"item {i}", errors)
            if o:
                ops.append(o)
        return _last_wins(ops), errors
    lines = [ln for ln in stripped.splitlines()]
    first = lines[0].lower()
    delim = "\t" if "\t" in lines[0] else ","
    if re.search(r"\b(config_path|path)\b", first) and delim in first:
        rdr = csv.DictReader(io.StringIO(stripped), delimiter=delim)
        hdr = {h.strip().lower(): h for h in rdr.fieldnames or []}
        pk, vk, ok = hdr.get("config_path") or hdr.get("path"), hdr.get("value") or hdr.get("new_value"), hdr.get("op")
        if not pk or not vk:
            return [], ["The header needs config_path (or path) and value columns"]
        for i, row in enumerate(rdr, 2):
            if not any((v or "").strip() for v in row.values()):
                continue
            o = _op(row.get(pk) or "", _value(row.get(vk)), row.get(ok) if ok else None, f"line {i}", errors)
            if o:
                ops.append(o)
        return _last_wins(ops), errors
    for i, ln in enumerate(lines, 1):
        s = ln.strip()
        if not s or s.startswith("#") or s.startswith("--"):
            continue
        m = re.match(r"^([^=:\t,]+?)\s*(=|:|\t|,)\s*(.*)$", s)
        if not m:
            errors.append(f"line {i}: expected 'path = value'")
            continue
        path, val = m.group(1), m.group(3)
        op = None
        if val.strip().lower() in ("<unset>", "<delete>", "<remove>"):
            op, val = "unset", ""
        o = _op(path, _value(val), op, f"line {i}", errors)
        if o:
            ops.append(o)
    return _last_wins(ops), errors


def _last_wins(ops: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: Dict[Tuple[str, str], int] = {}
    out: List[Dict[str, Any]] = []
    for o in ops:
        k = (o["op"] if o["op"] == "merge" else "v", o["path"])
        if k in seen:
            out[seen[k]] = o
        else:
            seen[k] = len(out)
            out.append(o)
    return out


def keys_from(columns: List[str], rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, str]], Optional[str]]:
    up = {str(c).upper(): c for c in columns}
    need = ("WORKFLOW_NM", "MAPPING_NM", "JOB_NM")
    missing = [c for c in need if c not in up]
    if missing:
        return [], (f"The SELECT must return {', '.join(need)} (missing {', '.join(missing)}). "
                    "Start it with SELECT WORKFLOW_NM, MAPPING_NM, JOB_NM FROM ...")
    seen, keys = set(), []
    for r in rows:
        k = tuple("" if r.get(up[c]) is None else str(r.get(up[c])) for c in need)
        if k not in seen:
            seen.add(k)
            keys.append(dict(zip(("workflow_nm", "mapping_nm", "job_nm"), k)))
    return keys, None


def demo_select(sql: str, connection: Optional[str], limit: int) -> Dict[str, Any]:
    """Run the SELECT on the demo store in SQLite: same columns, JSON_VALUE works as in Oracle."""
    import sqlite3

    from ..demo import store
    from .sql_safety import SqlSafetyError, guard_select_only
    try:
        clean = guard_select_only(sql)
    except SqlSafetyError as exc:
        return {"ok": False, "columns": [], "rows": [], "error_message": str(exc)}
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE INFA_PROCESS_METADATA_CFG (WORKFLOW_NM, MAPPING_NM, JOB_NM, SUBJECT_AREA, IS_ACTIVE, START_TIME, END_TIME, RUN_ID, CONFIG_JSON, CREATE_DTTM, LAST_UPD_DTTM)")
    for r in store._store(connection).values():                                  # noqa: SLF001
        db.execute("INSERT INTO INFA_PROCESS_METADATA_CFG VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (r["workflow_nm"], r["mapping_nm"], r["job_nm"], r.get("subject_area"), r.get("is_active"), str(r.get("start_time") or ""),
                    str(r.get("end_time") or ""), r.get("run_id"), r["config_text"], str(r.get("create_dttm")), str(r.get("last_upd_dttm"))))
    q = re.sub(r"\b[A-Z0-9_$#]+\.(INFA_PROCESS_METADATA_CFG)\b", r"\1", clean, flags=re.I)
    q = re.sub(r"\bJSON_VALUE\s*\(", "json_extract(", q, flags=re.I)
    q = re.sub(r"\bFETCH\s+FIRST\s+(\d+)\s+ROWS\s+ONLY\b", r"LIMIT \1", q, flags=re.I)
    try:
        cur = db.execute(q)
        cols = [d[0] for d in cur.description]
        data = cur.fetchmany(limit + 1)
    except sqlite3.Error as exc:
        return {"ok": False, "columns": [], "rows": [], "error_message": f"{exc} (demo mode runs the query in SQLite)"}
    return {"ok": True, "columns": cols, "rows": [dict(zip(cols, r)) for r in data[:limit]], "truncated": len(data) > limit, "error_message": None}
