"""
Per-column trending — service (eh-per-column-trends-v1).

Wide-format per-column time series for the Load Volume Trending page.

For each user-selected value column in the target table, compute per-bucket
counts of:
  - not-null values         (present)
  - null values             (missing)
  - negative values         (< 0, numeric types only)
  - zero values             (= 0, numeric types only)
  - distinct values         (COUNT(DISTINCT col), all types when requested)

Bucketing (mode/window/granularity) mirrors build_load_trend() exactly, so the
per-column series aligns with the base series on the same X axis.

Design decisions:
  - Runs ONE wide aggregate query per request, not one per column. This scales
    much better than N round-trips even if the query has 100+ aggregate exprs.
  - Datatype-aware: negative/zero checks are skipped for non-numeric columns
    (VARCHAR2 / CHAR / CLOB / DATE / TIMESTAMP). Response fields for those
    metrics are set to null (not 0) so the frontend can distinguish
    "unsupported" from "zero occurrences".
  - Distinct is opt-in per request (heavy on wide tables); default is False.
  - Column name quoting is defensive — column names come from ALL_TAB_COLUMNS
    so should be safe identifiers, but each is validated with a strict regex
    before splicing into SQL.

Not touched: build_load_trend, describe_target_table, sample_loads_for_day.
Fully additive.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from ..database import get_connection
from ..utils.logger import get_logger

log = get_logger("target-load-per-col")

# -----------------------------------------------------------------------------
# Constants
# -----------------------------------------------------------------------------
_NUMERIC_DTYPES = {
    "NUMBER", "INTEGER", "INT", "SMALLINT", "FLOAT",
    "BINARY_FLOAT", "BINARY_DOUBLE", "DECIMAL", "NUMERIC",
}
_STRING_DTYPES = {"VARCHAR2", "NVARCHAR2", "VARCHAR", "CHAR", "NCHAR", "CLOB", "NCLOB"}
_DATE_DTYPES = {"DATE"}   # TIMESTAMP handled via prefix match

# Cap on columns per request. A wide query with 40 columns × 4 aggregates is
# 160 expressions — Oracle handles this easily. Beyond ~80 columns we start
# seeing plan-time cost noticeably. The frontend column picker enforces its
# own limits; this is a backend safety net.
MAX_COLUMNS_PER_REQUEST = 400  # per-col-v2: chunked so each SELECT stays < ORA-01792 (1000 exprs)
MAX_EXPRS_PER_QUERY = 900      # select-list budget per chunk (limit is 1000)

# Identifier validation: uppercase alphanumerics + underscore + dollar,
# starting with letter or underscore. Oracle's identifier rules.
_IDENT_RE = re.compile(r"^[A-Z_][A-Z0-9_$#]*$")

# Reuse the same bucket cap logic as build_load_trend to be safe
BUCKET_CAP = 2000


# -----------------------------------------------------------------------------
# Local helpers (copies of the private helpers in target_load_trending.py, so
# this module is not coupled to internals of that module)
# -----------------------------------------------------------------------------
def _conn(connection: Optional[str] = None):
    return get_connection(connection=connection or None)


def _run(sql: str, params: Dict[str, Any] | None = None,
         connection: Optional[str] = None) -> Tuple[List[str], List[tuple]]:
    with _conn(connection) as cn, cn.cursor() as cur:
        cur.execute(sql, params or {})
        cols = [d[0] for d in (cur.description or [])]
        rows = cur.fetchall()
    return cols, rows


def _add_months(d, n):
    month = d.month - 1 + n
    year = d.year + month // 12
    month = month % 12 + 1
    return d.replace(year=year, month=month, day=1,
                     hour=0, minute=0, second=0, microsecond=0)


# -----------------------------------------------------------------------------
# Column discovery — non-date columns with datatypes for the frontend picker
# -----------------------------------------------------------------------------
def list_value_columns(schema: str, table: str,
                       connection: Optional[str] = None) -> Dict[str, Any]:
    """
    Return non-date/timestamp columns of the target table, along with the
    datatype metadata the frontend needs to know which metrics are supported.

    Response:
      {
        "schema": "CHARTER",
        "table":  "SV_BULK_DASHBOARD",
        "columns": [
          {"name": "COL1", "data_type": "NUMBER", "nullable": true,
           "column_order": 1, "kind": "numeric",
           "supports_null": true, "supports_neg": true,
           "supports_zero": true, "supports_distinct": true},
          ...
        ],
        "total": 47
      }
    """
    sql = (
        "SELECT COLUMN_NAME, DATA_TYPE, NULLABLE, COLUMN_ID "
        "FROM   ALL_TAB_COLUMNS "
        "WHERE  OWNER = :s AND TABLE_NAME = :t "
        # eh-include-dates-nulls-v1: DATE/TIMESTAMP now allowed for null-check only
        # Exclude LOB/RAW variants we can't meaningfully aggregate on
        "AND    DATA_TYPE NOT IN ('BLOB', 'RAW', 'LONG RAW', 'BFILE', 'ROWID') "
        "ORDER BY COLUMN_ID"
    )
    try:
        _, rows = _run(sql, {"s": schema.upper(), "t": table.upper()}, connection)
    except Exception as exc:                                        # noqa: BLE001
        log.warning("list_value_columns failed: %s", exc)
        return {"schema": schema.upper(), "table": table.upper(),
                "columns": [], "total": 0}

    columns: List[Dict[str, Any]] = []
    for r in rows:
        name = r[0]
        dtype = (r[1] or "").upper()
        nullable = (str(r[2]).upper() == "Y") if r[2] is not None else None
        col_id = r[3]

        if dtype in _NUMERIC_DTYPES:
            kind = "numeric"
            supports_neg = True
            supports_zero = True
        elif dtype in _STRING_DTYPES or dtype.startswith("VARCHAR"):
            kind = "string"
            supports_neg = False
            supports_zero = False
        elif dtype in _DATE_DTYPES or dtype.startswith("TIMESTAMP"):
            # eh-include-dates-nulls-v1: DATE / TIMESTAMP columns support null-check only
            kind = "date"
            supports_neg = False
            supports_zero = False
        else:
            kind = "other"
            supports_neg = False
            supports_zero = False

        columns.append({
            "name":              name,
            "data_type":         dtype,
            "nullable":          nullable,
            "column_order":      col_id,
            "kind":              kind,
            "supports_null":     True,   # any col can have nulls (or is not null)
            "supports_neg":      supports_neg,
            "supports_zero":     supports_zero,
            "supports_distinct": True,   # any col supports COUNT(DISTINCT)
        })

    return {
        "schema":  schema.upper(),
        "table":   table.upper(),
        "columns": columns,
        "total":   len(columns),
    }


# -----------------------------------------------------------------------------
# The wide aggregate query builder
# -----------------------------------------------------------------------------
def _validate_ident(name: str) -> str:
    """Strict identifier check. Column names come from ALL_TAB_COLUMNS but
    we validate anyway before splicing into SQL as an extra defense."""
    up = name.strip().upper()
    if not _IDENT_RE.match(up):
        raise ValueError(f"Invalid column name: {name!r}")
    return up


def _column_aggs(cols_meta: List[Dict[str, Any]],
                 include_distinct: bool,
                 start_index: int = 0) -> Tuple[List[str], Dict[str, Tuple[str, str]]]:
    """Per-column aggregate expressions with short positional aliases
    (A0, A1, ...) so long column names never exceed the 30-byte alias
    limit of 12.1 / COMPATIBLE < 12.2. Returns (exprs, alias -> (col, metric))."""
    parts: List[str] = []
    amap: Dict[str, Tuple[str, str]] = {}
    k = start_index

    def add(expr: str, col: str, metric: str) -> None:
        nonlocal k
        alias = f"A{k}"
        k += 1
        parts.append(f"{expr} AS {alias}")
        amap[alias] = (col, metric)

    for c in cols_meta:
        col = c["name"]  # validated + confirmed in ALL_TAB_COLUMNS
        add(f"COUNT({col})", col, "notnull")
        add(f"SUM(CASE WHEN {col} IS NULL THEN 1 ELSE 0 END)", col, "nulls")
        if c.get("supports_neg"):
            add(f"SUM(CASE WHEN {col} < 0 THEN 1 ELSE 0 END)", col, "negs")
        if c.get("supports_zero"):
            add(f"SUM(CASE WHEN {col} = 0 THEN 1 ELSE 0 END)", col, "zeros")
        if include_distinct:
            add(f"COUNT(DISTINCT {col})", col, "distinct")
    return parts, amap


def _exprs_per_column(c: Dict[str, Any], include_distinct: bool) -> int:
    return 2 + bool(c.get("supports_neg")) + bool(c.get("supports_zero")) + bool(include_distinct)


def chunk_columns(cols_meta: List[Dict[str, Any]], include_distinct: bool,
                  budget: int = MAX_EXPRS_PER_QUERY) -> List[List[Dict[str, Any]]]:
    """Split columns so each query's select list stays under ``budget``."""
    chunks: List[List[Dict[str, Any]]] = []
    cur: List[Dict[str, Any]] = []
    used = 2  # bucket label + ROWS_TOTAL
    for c in cols_meta:
        n = _exprs_per_column(c, include_distinct)
        if cur and used + n > budget:
            chunks.append(cur)
            cur, used = [], 2
        cur.append(c)
        used += n
    if cur:
        chunks.append(cur)
    return chunks


# -----------------------------------------------------------------------------
# Main entry point
# -----------------------------------------------------------------------------
def build_per_column_trend(
    schema: str, table: str,
    date_column: str,
    columns: List[str],
    *,
    days: int = 30,
    connection: Optional[str] = None,
    mode: str = "daily",
    hours: Optional[int] = None,
    months: Optional[int] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    granularity: Optional[str] = None,
    tz: str = "America/New_York",
    include_distinct: bool = False,
    dates: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Wide-format per-column trend for the given columns over the same time
    window shape as build_load_trend.

    Response:
      {
        "schema": "...", "table": "...",
        "date_column": "...", "window_start": "...", "window_end": "...",
        "bucket": "HH24" | "DD" | "MM",
        "columns": [ {name, data_type, kind, supports_neg, ...}, ... ],
        "series": [
          {"day": "2026-06-01",
           "__rows": 12345,
           "COL1_notnull": 12300, "COL1_nulls": 45,
           "COL1_negs":    2,     "COL1_zeros": 10,
           "COL2_notnull": 12345, "COL2_nulls": 0,
           ...
          },
          ...
        ],
        "meta": {"queried_columns": N, "distinct_included": bool}
      }
    """
    from .target_load_trending import bucket_labels, resolve_window
    from .sql_safety import assert_not_sensitive, validate_identifier

    if not date_column:
        raise ValueError("date_column is required")
    if not columns:
        raise ValueError("columns is required and must be non-empty")
    if len(columns) > MAX_COLUMNS_PER_REQUEST:
        raise ValueError(
            f"Too many columns ({len(columns)}). Max is {MAX_COLUMNS_PER_REQUEST}."
        )

    date_column = validate_identifier(date_column, "date column")
    schema_up = validate_identifier(schema, "schema")
    table_up = validate_identifier(table, "table")
    assert_not_sensitive(schema_up, table_up)

    # Resolve datatypes for each requested column (also proves it exists).
    all_cols_info = list_value_columns(schema_up, table_up, connection=connection)
    dtype_by_name = {c["name"]: c for c in all_cols_info["columns"]}
    if dtype_by_name and date_column not in dtype_by_name:
        raise ValueError(f"{date_column} is not a column of {schema_up}.{table_up}")

    cols_meta: List[Dict[str, Any]] = []
    seen = set()
    for raw_col in columns:
        col_up = validate_identifier(raw_col, "column")
        if col_up in seen:
            continue
        seen.add(col_up)
        info = dtype_by_name.get(col_up)
        if not info:
            log.warning("Requested column not found in table: %s.%s.%s",
                        schema_up, table_up, col_up)
            continue
        cols_meta.append(info)

    if not cols_meta:
        raise ValueError("No valid columns to aggregate")

    # Same window as /series (dates honoured in specific_dates mode).
    win = resolve_window(mode, days, hours, months, from_date, to_date,
                         granularity, dates, tz)
    start_dt, end_dt = win["start_dt"], win["end_dt"]
    bucket, label_fmt, step = win["bucket"], win["label_fmt"], win["step"]
    end_excl = end_dt + timedelta(seconds=1)
    trunc_arg = f", '{bucket}'" if bucket and bucket != "DD" else ""

    params: Dict[str, Any] = {
        "start_dt": start_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "end_excl": end_excl.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if win["selected_dates"]:
        preds = []
        for k, d in enumerate(sorted(win["selected_dates"])):
            preds.append(f"({date_column} >= TO_DATE(:d{k}, 'YYYY-MM-DD') "
                         f"AND {date_column} < TO_DATE(:d{k}, 'YYYY-MM-DD') + 1)")
            params[f"d{k}"] = d
        where = "(" + " OR ".join(preds) + ")"
        params.pop("start_dt"); params.pop("end_excl")
    else:
        where = (f"{date_column} >= TO_DATE(:start_dt, 'YYYY-MM-DD HH24:MI:SS') "
                 f"AND {date_column} < TO_DATE(:end_excl, 'YYYY-MM-DD HH24:MI:SS')")

    chunks = chunk_columns(cols_meta, include_distinct)
    log.info("per-column trend: %s.%s cols=%d chunks=%d bucket=%s distinct=%s",
             schema_up, table_up, len(cols_meta), len(chunks), bucket, include_distinct)

    # by_bucket[label] = {"ROWS_TOTAL": n, "<COL>_<METRIC upper>": v, ...}
    by_bucket: Dict[str, Dict[str, Any]] = {}
    for chunk in chunks:
        agg_parts, amap = _column_aggs(chunk, include_distinct)
        sql = (
            f"SELECT /*+ PARALLEL(auto) */ TO_CHAR(TRUNC({date_column}{trunc_arg}), '{label_fmt}') AS BUCKET_LBL, "
            f"       COUNT(*) AS ROWS_TOTAL,\n       "
            + ",\n       ".join(agg_parts) + " "
            f"FROM   {schema_up}.{table_up} "
            f"WHERE  {where} "
            f"GROUP BY TRUNC({date_column}{trunc_arg}) "
            f"ORDER BY TRUNC({date_column}{trunc_arg})"
        )
        result_cols, rows = _run(sql, params, connection)
        for row in rows:
            rd = dict(zip(result_cols, row))
            label = rd.pop("BUCKET_LBL")
            dst = by_bucket.setdefault(label, {})
            dst["ROWS_TOTAL"] = rd.pop("ROWS_TOTAL", 0)
            for alias, v in rd.items():
                col, metric = amap.get(alias, (None, None))
                if col:
                    dst[f"{col}_{metric.upper()}"] = v

    labels = bucket_labels(start_dt, end_dt, step, BUCKET_CAP)
    if win["selected_dates"]:
        labels = [l for l in labels if l in win["selected_dates"]]
    series = [_build_row(lbl, by_bucket.get(lbl), cols_meta, include_distinct)
              for lbl in labels]

    return {
        "schema":       schema_up,
        "table":        table_up,
        "date_column":  date_column,
        "window_start": start_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "window_end":   end_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "bucket":       bucket,
        "columns":      cols_meta,
        "series":       series,
        "meta": {
            "queried_columns":  len(cols_meta),
            "distinct_included": include_distinct,
            "query_chunks": len(chunks),            # additive (v2)
        },
    }


def _build_row(label: str,
               raw: Optional[Dict[str, Any]],
               cols_meta: List[Dict[str, Any]],
               include_distinct: bool) -> Dict[str, Any]:
    """
    Assemble one wide-format row for the response series.

    Uses lowercase column suffixes in the JSON keys ("COL1_nulls") because
    the frontend already uses lowercase field names ('count', 'day') and it
    reads cleaner. Oracle returns aggregate aliases uppercase (COL1_NULLS),
    so we translate here.
    """
    # eh-per-column-trends-fix1-v1: Oracle returns ROWS_TOTAL uppercase, but
    # frontend still expects __rows key in the JSON. Bridge here.
    row: Dict[str, Any] = {"day": label, "__rows": 0}
    if raw:
        row["__rows"] = int(raw.get("ROWS_TOTAL", 0) or 0)
    for c in cols_meta:
        col = c["name"]
        # Not-null count
        v = None if raw is None else raw.get(f"{col}_NOTNULL")
        row[f"{col}_notnull"] = int(v) if v is not None else 0
        # Null count
        v = None if raw is None else raw.get(f"{col}_NULLS")
        row[f"{col}_nulls"] = int(v) if v is not None else 0
        # Negatives (numeric only)
        if c.get("supports_neg"):
            v = None if raw is None else raw.get(f"{col}_NEGS")
            row[f"{col}_negs"] = int(v) if v is not None else 0
        else:
            row[f"{col}_negs"] = None
        # Zeros (numeric only)
        if c.get("supports_zero"):
            v = None if raw is None else raw.get(f"{col}_ZEROS")
            row[f"{col}_zeros"] = int(v) if v is not None else 0
        else:
            row[f"{col}_zeros"] = None
        # Distinct (when included)
        if include_distinct:
            v = None if raw is None else raw.get(f"{col}_DISTINCT")
            row[f"{col}_distinct"] = int(v) if v is not None else 0
    return row
