"""
The four tools Claude can call. All read-only.

  list_tables(schema)                     -> tables + comments
  describe_table(schema, table)           -> columns, types, comments, PK/FK
  sample_values(schema, table, column)    -> distinct values with counts
  run_query(sql)                          -> rows (after the SQL guard)

Each tool returns a plain dict that is JSON-serialised as the tool result.
Metadata lookups are cached per environment for settings.metadata_cache_ttl_sec.
"""
from __future__ import annotations

import re

import datetime as dt
import decimal
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import oracledb

from . import db
from .config import TargetConfig, get_config
from .sql_guard import GuardError, validate

log = logging.getLogger("daa.tools")

# --------------------------------------------------------------------------- #
# Tool definitions sent to Claude
# --------------------------------------------------------------------------- #

TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "name": "list_tables",
        "description": (
            "List the tables and views in a schema, with their comments and approximate row counts. "
            "Use this first when you do not know which table holds the data you need."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "schema": {"type": "string", "description": "Schema (owner) name, e.g. HORIZON_DQ"},
                "name_filter": {"type": "string",
                                 "description": "Optional substring to filter table names, e.g. EXCEPTION"},
            },
            "required": ["schema"],
        },
    },
    {
        "name": "describe_table",
        "description": (
            "Columns, data types, nullability, column comments and primary/foreign keys for one table. "
            "Always call this before writing SQL against a table you have not described yet; never guess column names."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "schema": {"type": "string"},
                "table": {"type": "string"},
            },
            "required": ["schema", "table"],
        },
    },
    {
        "name": "sample_values",
        "description": (
            "Up to 20 distinct values of one column with their counts. Use it to decode status codes, "
            "flags and category columns before filtering on them."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "schema": {"type": "string"},
                "table": {"type": "string"},
                "column": {"type": "string"},
            },
            "required": ["schema", "table", "column"],
        },
    },
    {
        "name": "run_query",
        "description": (
            "Run one read-only Oracle SELECT statement and return the rows. Results are capped; "
            "aggregate or filter rather than selecting everything. Qualify tables with their schema. "
            "If the query is rejected or fails, fix it and try again."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "sql": {"type": "string", "description": "A single Oracle SELECT statement"},
                "purpose": {"type": "string", "description": "One line on what this query is for (shown to the user)"},
            },
            "required": ["sql"],
        },
    },
]

# --------------------------------------------------------------------------- #
# Cache
# --------------------------------------------------------------------------- #

_cache: Dict[Tuple[str, str], Tuple[float, Any]] = {}
_cache_lock = threading.Lock()


def _cached(target: TargetConfig, key: str, ttl: int, build):
    now = time.time()
    with _cache_lock:
        hit = _cache.get((target.code, key))
        if hit and hit[0] > now:
            return hit[1]
    value = build()
    with _cache_lock:
        _cache[(target.code, key)] = (now + ttl, value)
    return value


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _ident(value: str, what: str) -> str:
    """Validate an identifier before it goes anywhere near SQL text."""
    v = (value or "").strip().strip('"').upper()
    if not v or len(v) > 128 or not all(ch.isalnum() or ch in "_$#" for ch in v):
        raise ToolError(f"Invalid {what} name: {value!r}")
    return v


def _check_schema(target: TargetConfig, schema: str) -> str:
    s = _ident(schema, "schema")
    if s not in target.allowed_schemas:
        raise ToolError(f"Schema {s} is not in the allowed schema list for {target.code}. This is a Spectrum setting (available_schemas in config/databases.yaml), not a database privilege problem: do not report the table as missing or not visible. An administrator can add the schema (or use \"*\"). Allowed now: {target.schemas_text()}")
    return s


def _json_safe(v: Any) -> Any:
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, decimal.Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat(sep=" ") if isinstance(v, dt.datetime) else v.isoformat()
    if isinstance(v, dt.timedelta):
        return str(v)
    if isinstance(v, bytes):
        return f"<{len(v)} bytes>"
    if isinstance(v, oracledb.LOB):
        try:
            data = v.read()
            return data if isinstance(data, str) else f"<{len(data)} bytes>"
        except Exception:  # noqa: BLE001
            return "<LOB>"
    return str(v)


class ToolError(ValueError):
    """Safe-to-show error returned to Claude as the tool result."""


@dataclass
class QueryResult:
    columns: List[str]
    rows: List[List[Any]]
    row_count: int
    truncated: bool
    elapsed_ms: int
    sql: str
    purpose: str = ""
    error: Optional[str] = None
    status: str = "OK"           # OK | GUARD_BLOCKED | DB_ERROR | TIMEOUT
    tables: List[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Tool implementations
# --------------------------------------------------------------------------- #

def list_tables(target: TargetConfig, schema: str, name_filter: Optional[str] = None) -> Dict[str, Any]:
    schema = _check_schema(target, schema)
    ttl = get_config().settings.metadata_cache_ttl_sec

    def build():
        sql = """
            SELECT t.table_name, 'TABLE' AS kind, t.num_rows, c.comments
              FROM all_tables t
              LEFT JOIN all_tab_comments c ON c.owner = t.owner AND c.table_name = t.table_name
             WHERE t.owner = :owner
            UNION ALL
            SELECT v.view_name, 'VIEW', NULL, c.comments
              FROM all_views v
              LEFT JOIN all_tab_comments c ON c.owner = v.owner AND c.table_name = v.view_name
             WHERE v.owner = :owner
             ORDER BY 1
        """
        with db.target_conn(target) as conn:
            return db.fetch_all(conn, sql, {"owner": schema})

    rows = _cached(target, f"tables:{schema}", ttl, build)
    if name_filter:
        nf = name_filter.strip().upper()
        rows = [r for r in rows if nf in r["table_name"]]
    out = [{"table": r["table_name"], "type": r["kind"],
            "approx_rows": _json_safe(r["num_rows"]), "comment": r["comments"]} for r in rows]
    return {"schema": schema, "count": len(out), "tables": out[:500],
            "note": "showing first 500; use name_filter" if len(out) > 500 else None}


def describe_table(target: TargetConfig, schema: str, table: str) -> Dict[str, Any]:
    schema = _check_schema(target, schema)
    table = _ident(table, "table")
    ttl = get_config().settings.metadata_cache_ttl_sec

    def build():
        cols_sql = """
            SELECT c.column_id, c.column_name, c.data_type, c.data_length, c.data_precision,
                   c.data_scale, c.nullable, cc.comments
              FROM all_tab_columns c
              LEFT JOIN all_col_comments cc
                     ON cc.owner = c.owner AND cc.table_name = c.table_name AND cc.column_name = c.column_name
             WHERE c.owner = :owner AND c.table_name = :tab
             ORDER BY c.column_id
        """
        keys_sql = """
            SELECT k.constraint_name, k.constraint_type, kc.column_name, kc.position,
                   rk.owner AS ref_owner, rk.table_name AS ref_table
              FROM all_constraints k
              JOIN all_cons_columns kc ON kc.owner = k.owner AND kc.constraint_name = k.constraint_name
              LEFT JOIN all_constraints rk ON rk.owner = k.r_owner AND rk.constraint_name = k.r_constraint_name
             WHERE k.owner = :owner AND k.table_name = :tab AND k.constraint_type IN ('P', 'R', 'U')
             ORDER BY k.constraint_type, k.constraint_name, kc.position
        """
        with db.target_conn(target) as conn:
            cols = db.fetch_all(conn, cols_sql, {"owner": schema, "tab": table})
            keys = db.fetch_all(conn, keys_sql, {"owner": schema, "tab": table})
            comment = db.fetch_one(conn, "SELECT comments FROM all_tab_comments WHERE owner = :o AND table_name = :t",
                                   {"o": schema, "t": table})
        return cols, keys, comment

    cols, keys, comment = _cached(target, f"desc:{schema}.{table}", ttl, build)
    if not cols:
        raise ToolError(f"Table {schema}.{table} not found or not visible to the read-only user")

    def type_str(c):
        t = c["data_type"]
        if t in ("NUMBER",) and c["data_precision"]:
            return f"NUMBER({_json_safe(c['data_precision'])},{_json_safe(c['data_scale'] or 0)})"
        if t in ("VARCHAR2", "CHAR", "NVARCHAR2", "NCHAR", "RAW"):
            return f"{t}({_json_safe(c['data_length'])})"
        return t

    pk = [k["column_name"] for k in keys if k["constraint_type"] == "P"]
    fks: Dict[str, Dict[str, Any]] = {}
    for k in keys:
        if k["constraint_type"] == "R":
            fks.setdefault(k["constraint_name"], {"columns": [], "references": f"{k['ref_owner']}.{k['ref_table']}"})
            fks[k["constraint_name"]]["columns"].append(k["column_name"])

    return {
        "table": f"{schema}.{table}",
        "comment": comment["comments"] if comment else None,
        "primary_key": pk,
        "foreign_keys": list(fks.values()),
        "columns": [
            {"name": c["column_name"], "type": type_str(c), "nullable": c["nullable"] == "Y",
             "comment": c["comments"]}
            for c in cols
        ],
    }


def sample_values(target: TargetConfig, schema: str, table: str, column: str) -> Dict[str, Any]:
    schema = _check_schema(target, schema)
    table = _ident(table, "table")
    column = _ident(column, "column")
    limit = get_config().settings.sample_values_limit
    # Identifiers are validated above, so they are safe to interpolate. Quoting keeps odd names working.
    sql = (f'SELECT "{column}" AS val, COUNT(*) AS cnt FROM "{schema}"."{table}" '
           f'GROUP BY "{column}" ORDER BY cnt DESC FETCH FIRST {int(limit)} ROWS ONLY')
    with db.target_conn(target) as conn:
        with conn.cursor() as cur:
            cur.callTimeout = target.timeout_sec * 1000
            try:
                cur.execute(sql)
                rows = cur.fetchall()
            except oracledb.Error as exc:
                raise ToolError(f"Oracle error: {_ora_message(exc)}")
    return {"column": f"{schema}.{table}.{column}",
            "values": [{"value": _json_safe(r[0]), "count": _json_safe(r[1])} for r in rows],
            "note": f"top {limit} by frequency"}


def run_query(target: TargetConfig, sql: str, purpose: str = "", row_cap: Optional[int] = None,
              timeout_sec: Optional[int] = None, raw_values: bool = False) -> QueryResult:
    """Guard, execute with timeout, cap rows. Never raises; errors are in the result.

    row_cap / timeout_sec default to the target's chat limits; extracts pass larger ones.
    raw_values=True keeps native Python types (Decimal, datetime) for typed storage (Parquet)."""
    started = time.perf_counter()
    cap = int(row_cap or target.row_cap)
    tmo = int(timeout_sec or target.timeout_sec)
    try:
        guarded = validate(sql, target.allowed_schemas, target.default_schema, cap)
    except GuardError as exc:
        return QueryResult(columns=[], rows=[], row_count=0, truncated=False, elapsed_ms=0,
                           sql=sql, purpose=purpose, error=f"Rejected by SQL guard: {exc}", status="GUARD_BLOCKED")

    try:
        with db.target_conn(target) as conn:
            with conn.cursor() as cur:
                cur.callTimeout = tmo * 1000
                cur.arraysize = min(cap + 1, 5000)
                cur.execute(guarded.wrapped_sql)
                columns = [d[0] for d in cur.description]
                raw = cur.fetchall()
    except oracledb.Error as exc:
        msg = _ora_message(exc)
        status = "TIMEOUT" if "DPY-4011" in msg or "ORA-01013" in msg or "timeout" in msg.lower() else "DB_ERROR"
        elapsed = int((time.perf_counter() - started) * 1000)
        if status == "TIMEOUT":
            msg = f"Query timed out after {tmo}s. Add a filter or aggregate. ({msg})"
        else:
            hint = ora_fix_hint(msg, guarded.original_sql)
            if hint:
                msg = f"{msg} | How to fix: {hint}"
        return QueryResult(columns=[], rows=[], row_count=0, truncated=False, elapsed_ms=elapsed,
                           sql=guarded.original_sql, purpose=purpose, error=msg, status=status, tables=guarded.tables)

    elapsed = int((time.perf_counter() - started) * 1000)
    truncated = len(raw) > cap
    conv = _native_value if raw_values else _json_safe
    rows = [[conv(v) for v in r] for r in raw[:cap]]
    return QueryResult(columns=columns, rows=rows, row_count=len(rows), truncated=truncated,
                       elapsed_ms=elapsed, sql=guarded.original_sql, purpose=purpose, tables=guarded.tables)


def _native_value(v: Any) -> Any:
    """Keep numbers and dates typed; read LOBs; everything else to str."""
    if v is None or isinstance(v, (int, float, str, bool, decimal.Decimal, dt.date, dt.datetime)):
        return v
    if hasattr(v, "read"):
        try:
            return v.read()
        except Exception:  # noqa: BLE001
            return str(v)
    return str(v)


_ORA_HINTS = {
    "ORA-00937": "a total (COUNT/SUM/MIN/MAX) is mixed with something that is not a total. Add the plain columns to GROUP BY; a sub-select in the SELECT list next to totals is not allowed either: move it into a WITH block and CROSS JOIN it, or wrap it as MAX((SELECT ...)). Renaming aliases does not help.",
    "ORA-00979": "a column in SELECT or ORDER BY is not in GROUP BY. Add it to GROUP BY or wrap it in an aggregate.",
    "ORA-00904": "a column name does not exist as written. Call describe_table for the table and use the exact column name; check the alias prefix.",
    "ORA-00942": "the table is not visible as written. Check schema.table with discover / list_tables; it may sit behind an approved database link (SCHEMA.TABLE@LINK).",
    "ORA-00923": "a reserved word or a missing comma in the SELECT list. Do not use reserved words as aliases (rows, date, level, size, comment, number, user); quote nothing, rename the alias.",
    "ORA-00933": "the statement does not end where Oracle expects. Remove a trailing semicolon, and use FETCH FIRST n ROWS ONLY (not LIMIT).",
    "ORA-00918": "a column name exists in more than one joined table. Prefix it with its table alias everywhere, including GROUP BY and ORDER BY.",
    "ORA-01476": "division by zero. Divide by NULLIF(divisor, 0).",
    "ORA-01722": "text was compared or converted to a number. Compare like with like: check the column types with describe_table; use TO_CHAR on the number side or a safe conversion (TO_NUMBER(x DEFAULT NULL ON CONVERSION ERROR)).",
    "ORA-01861": "a text date does not match the format. Use DATE 'YYYY-MM-DD' literals or TO_DATE(text, 'YYYY-MM-DD') with the real format.",
    "ORA-01843": "not a valid month in a text date. Use DATE 'YYYY-MM-DD' literals or TO_DATE with the real format.",
    "ORA-00932": "inconsistent data types in a comparison, CASE or UNION. Make both sides the same type (TO_CHAR / TO_NUMBER / TO_DATE); LOB columns cannot be grouped or compared directly.",
    "ORA-01427": "a single-row sub-select returned more than one row. Add an aggregate (MAX/MIN) or a tighter filter, or join instead.",
    "ORA-00907": "missing right parenthesis: often a bad keyword inside brackets (LIMIT, AS in the wrong place) or an ORDER BY inside a sub-select used in IN.",
}


def ora_fix_hint(message: str, sql: str = "") -> str:
    """A one-line, deterministic correction for the Oracle errors a model otherwise retries blind ('' when there is none). No model call."""
    m = re.search(r"ORA-\d{5}", message or "")
    return _ORA_HINTS.get(m.group(0), "") if m else ""


def _ora_message(exc: Exception) -> str:
    args = getattr(exc, "args", None)
    if args and hasattr(args[0], "message"):
        return str(args[0].message).splitlines()[0][:500]
    return str(exc).splitlines()[0][:500]


# --------------------------------------------------------------------------- #
# Dispatcher used by the agent loop
# --------------------------------------------------------------------------- #

def dispatch(target: TargetConfig, name: str, args: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[QueryResult]]:
    """Run a tool by name. Returns (json_result_for_claude, QueryResult_if_run_query)."""
    try:
        if name == "list_tables":
            return list_tables(target, args.get("schema", ""), args.get("name_filter")), None
        if name == "describe_table":
            return describe_table(target, args.get("schema", ""), args.get("table", "")), None
        if name == "sample_values":
            return sample_values(target, args.get("schema", ""), args.get("table", ""), args.get("column", "")), None
        if name == "run_query":
            qr = run_query(target, args.get("sql", ""), args.get("purpose", "") or "")
            if qr.error:
                return {"error": qr.error, "status": qr.status}, qr
            return {"columns": qr.columns, "rows": qr.rows, "row_count": qr.row_count,
                    "truncated": qr.truncated, "elapsed_ms": qr.elapsed_ms,
                    "note": f"Only the first {target.row_cap} rows are shown; the real result has more." if qr.truncated else None}, qr
        return {"error": f"Unknown tool {name}"}, None
    except ToolError as exc:
        return {"error": str(exc)}, None
    except oracledb.Error as exc:
        return {"error": f"Oracle error: {_ora_message(exc)}"}, None
    except Exception as exc:  # noqa: BLE001
        log.exception("Tool %s failed", name)
        return {"error": f"Tool failed: {type(exc).__name__}"}, None


def to_tool_json(result: Dict[str, Any], max_chars: int) -> str:
    text = json.dumps(result, default=str, ensure_ascii=False)
    if len(text) > max_chars:
        text = text[:max_chars] + f'... [truncated: result was {len(text)} characters; narrow the query]'
    return text
