"""
Approved, read-only Copilot tools.

Every tool is a fixed function: inputs are validated against the product catalog / ISO dates, and every
database read is issued through guarded_sql.run (DAA guard + Studio guard + query log). The SQL text is
returned with the result so the answer can cite it. No tool can write, shell out or reach the network.
A provider (deterministic investigator or an LLM) can only call what is registered here.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable, Dict, List, Optional

from ..resiliency import engine, guarded_sql, incidents, warehouse as wh

REGISTRY: Dict[str, Dict[str, Any]] = {}


def tool(name: str, description: str, writes: bool = False):
    def deco(fn: Callable):
        assert not writes, "Copilot tools are read-only"
        REGISTRY[name] = {"name": name, "description": description, "fn": fn}
        return fn
    return deco


class ToolError(ValueError):
    pass


def _p(pid: str) -> Dict[str, Any]:
    p = wh.product(pid)
    if not p:
        raise ToolError(f"Unknown data product '{pid}'")
    return p


def _d(v: Optional[str]) -> dt.date:
    if not v:
        return wh.now().astimezone(wh.OPS_TZ).date()
    return dt.date.fromisoformat(str(v)[:10])


def _q(ctx: Dict[str, Any], sql: str, purpose: str) -> guarded_sql.QueryResult:
    return guarded_sql.run(sql, env=ctx["env"], actor=ctx["actor"], purpose=purpose, source="copilot", connection=ctx.get("connection"))


@tool("product_status", "Current status of a data product judged against its SLO contract")
def product_status(ctx, product_id: str) -> Dict[str, Any]:
    p = _p(product_id)
    e = engine.evaluate(p, incidents=incidents.list_incidents(ctx["env"]))
    return {"evaluation": e, "product": {k: p.get(k) for k in ("id", "name", "tier", "owner", "target", "schedule", "load_type", "upstream", "kind", "export", "eh_config")}}


@tool("load_history", "Daily load runs (rows, rejects, status, timing) for a product")
def load_history(ctx, product_id: str, days: int = 21, end: Optional[str] = None) -> guarded_sql.QueryResult:
    p = _p(product_id)
    days = max(1, min(int(days), 120))
    e = _d(end)
    sql = ("SELECT BUSINESS_DT, RUN_ID, RUN_STATUS, START_DTTM_UTC, END_DTTM_UTC, SRC_ROW_CNT, TGT_ROW_CNT, REJECT_ROW_CNT, IS_RERUN, ERROR_MSG\n"
           "FROM ETL_AUDIT.LOAD_RUN_AUDIT\n"
           f"WHERE PRODUCT_ID = '{p['id']}'\n  AND BUSINESS_DT BETWEEN DATE '{e - dt.timedelta(days=days)}' AND DATE '{e}'\n"
           "ORDER BY BUSINESS_DT DESC, START_DTTM_UTC DESC")
    return _q(ctx, sql, f"Load history of {p['name']} ({days} days)")


@tool("upstream_feed", "Inbound file arrivals (bytes, header-excluded rows) feeding a product")
def upstream_feed(ctx, product_id: str, days: int = 8, end: Optional[str] = None) -> Optional[guarded_sql.QueryResult]:
    p = _p(product_id)
    feeds = [u for u in (p.get("upstream") or []) if u.startswith("feed-")]
    if not feeds:
        return None
    e = _d(end)
    sql = ("SELECT FEED_ID, FILE_NM, BUSINESS_DT, ARRIVED_DTTM_UTC, FILE_BYTES, ROW_CNT_EXCL_HEADER, HEADER_ROWS, STATUS\n"
           f"FROM ETL_AUDIT.FEED_ARRIVAL\nWHERE FEED_ID = '{feeds[0]}'\n  AND BUSINESS_DT BETWEEN DATE '{e - dt.timedelta(days=days)}' AND DATE '{e}'\n"
           "ORDER BY BUSINESS_DT DESC, ARRIVED_DTTM_UTC DESC")
    return _q(ctx, sql, f"Upstream file arrivals for {p['name']}")


@tool("dq_breakdown", "DQ error counts by error code: the business date vs the trailing 28-day median")
def dq_breakdown(ctx, product_id: str, date: Optional[str] = None) -> guarded_sql.QueryResult:
    p = _p(product_id)
    d = _d(date)
    sql = ("WITH daily AS (\n  SELECT BUSINESS_DT, ERROR_CD, SUM(ERR_CNT) AS ERR_CNT\n  FROM ETL_AUDIT.DQ_ERROR_DAILY\n"
           f"  WHERE PRODUCT_ID = '{p['id']}' AND BUSINESS_DT BETWEEN DATE '{d - dt.timedelta(days=28)}' AND DATE '{d}'\n  GROUP BY BUSINESS_DT, ERROR_CD)\n"
           f"SELECT ERROR_CD,\n       SUM(CASE WHEN BUSINESS_DT = DATE '{d}' THEN ERR_CNT ELSE 0 END) AS TODAY_CNT,\n"
           f"       MEDIAN(CASE WHEN BUSINESS_DT < DATE '{d}' THEN ERR_CNT END) AS MEDIAN_28D\nFROM daily\nGROUP BY ERROR_CD\nORDER BY TODAY_CNT DESC")
    return _q(ctx, sql, f"DQ errors by code for {p['name']} on {d}")


@tool("reject_samples", "Sample rejected rows with column, bad value and source system")
def reject_samples(ctx, product_id: str, date: Optional[str] = None, limit: int = 20) -> guarded_sql.QueryResult:
    p = _p(product_id)
    d = _d(date)
    sql = ("SELECT ERROR_CD, ROW_KEY, COLUMN_NM, BAD_VALUE, SOURCE_SYSTEM, ERR_MSG\nFROM ETL_AUDIT.DQ_REJECT_SAMPLE\n"
           f"WHERE PRODUCT_ID = '{p['id']}' AND BUSINESS_DT = DATE '{d}'\nORDER BY ERROR_CD\nFETCH FIRST {max(1, min(int(limit), 100))} ROWS ONLY")
    return _q(ctx, sql, f"Rejected-row samples for {p['name']} on {d}")


@tool("source_system_split", "Rejected-row sample counts by source system and error code")
def source_system_split(ctx, product_id: str, date: Optional[str] = None) -> guarded_sql.QueryResult:
    p = _p(product_id)
    d = _d(date)
    sql = ("SELECT SOURCE_SYSTEM, ERROR_CD, COUNT(*) AS SAMPLE_ROWS\nFROM ETL_AUDIT.DQ_REJECT_SAMPLE\n"
           f"WHERE PRODUCT_ID = '{p['id']}' AND BUSINESS_DT = DATE '{d}'\nGROUP BY SOURCE_SYSTEM, ERROR_CD\nORDER BY SAMPLE_ROWS DESC")
    return _q(ctx, sql, f"Rejects by source system for {p['name']}")


@tool("export_delivery", "S3 parts, done file and header-excluded row counts for an export")
def export_delivery(ctx, product_id: str, date: Optional[str] = None) -> guarded_sql.QueryResult:
    p = _p(product_id)
    d = _d(date)
    sql = ("SELECT OBJECT_KEY, PART_NO, IS_DONE_FILE, DELIVERED_DTTM_UTC, ROW_CNT_EXCL_HEADER, BYTES\nFROM ETL_AUDIT.S3_DELIVERY\n"
           f"WHERE PRODUCT_ID = '{p['id']}' AND BUSINESS_DT = DATE '{d}'\nORDER BY PART_NO")
    return _q(ctx, sql, f"S3 delivery of {p['name']} on {d}")


@tool("target_rows", "Count rows actually present in the target table for a business date")
def target_rows(ctx, product_id: str, date: Optional[str] = None) -> Optional[guarded_sql.QueryResult]:
    p = _p(product_id)
    if p["target"] != "CHARTER.CONTACT_DICTIONARY":      # only this table is row-level in the demo warehouse
        return None
    d = _d(date)
    sql = (f"SELECT INSERT_DT, COUNT(*) AS ROW_CNT\nFROM {p['target']}\nWHERE INSERT_DT BETWEEN DATE '{d - dt.timedelta(days=7)}' AND DATE '{d}'\n"
           "GROUP BY INSERT_DT\nORDER BY INSERT_DT DESC")
    return _q(ctx, sql, f"Rows present in {p['target']}")


@tool("downstream_impact", "Products and consumers that depend on a product")
def downstream_impact(ctx, product_id: str) -> Dict[str, Any]:
    _p(product_id)
    return incidents.impact(product_id)


@tool("detect_anomalies", "DAA anomaly engine (robust stats, change points, CUSUM) on a product's daily volumes")
def detect_anomalies(ctx, product_id: str, days: int = 60) -> Dict[str, Any]:
    from daa import anomaly
    p = _p(product_id)
    res = load_history(ctx, product_id, days)
    ix = {c: i for i, c in enumerate(res.columns)}
    pts: Dict[str, float] = {}
    for r in res.rows:
        if r[ix["RUN_STATUS"]] == "SUCCEEDED":
            pts[str(r[ix["BUSINESS_DT"]])[:10]] = float(r[ix["TGT_ROW_CNT"]] or 0)
    series = sorted(pts.items())
    out = anomaly.detect_series(series, kind="count", sensitivity="medium", name=f"{p['name']} rows")
    return {"query": res, "detection": out, "points": series}


@tool("run_sql", "Run a read-only SELECT through the SQL guard (user- or model-proposed)")
def run_sql(ctx, sql: str, purpose: str = "") -> guarded_sql.QueryResult:
    return _q(ctx, sql, purpose or "Ad-hoc analysis")


@tool("jira_search", "Search Jira with JQL using the signed-in user's own token (read-only)")
def jira_search(ctx, jql: str, purpose: str = "", max_results: int = 20, start_at: int = 0) -> guarded_sql.QueryResult:
    from ..jira import service as jira
    return jira.search(ctx["actor"], ctx["env"], jql, purpose or "Search Jira", max_results=max_results, start_at=start_at)


@tool("jira_projects", "List the Jira projects the signed-in user can see (keys and names), to write precise JQL")
def jira_projects(ctx, purpose: str = "") -> guarded_sql.QueryResult:
    from ..jira import service as jira
    return jira.projects(ctx["actor"], ctx["env"], purpose or "List Jira projects")


@tool("jira_issue", "Read one Jira issue with its comments and history (read-only, user's own token)")
def jira_issue(ctx, key: str, purpose: str = "") -> guarded_sql.QueryResult:
    from ..jira import service as jira
    return jira.issue(ctx["actor"], ctx["env"], key, purpose or f"Read {key}")


# ---------------------------------------------------------------- any table (after the DAA's catalog + profiler)
# Questions about a real table that is not a catalog data product ("give me today's agent contact transaction call
# data"). No LLM: find the table by name in the schemas this connection allows, pick its date column the way the DAA
# profiler does (profiler.choose_time_column), then count today's rows, a 14-day daily trend with the anomaly engine,
# and a few of today's rows. Metadata lookups are fixed internal queries with bound values limited to the allowed
# schemas; every data query goes through guarded_sql.run, so it is read-only, row-capped, logged and cited.
import re as _re

_STOP = set("""a an the of for to in on at by and or with from me my our we you your i is are was were be give show get tell
list find what which how many much rows row data table tables report reports today todays today's latest current please
about can could would like want need records record count counts number total yesterday last week month day days
schema schemas insight insights summary overview details detail info information analysis analyse analyze""".split())
_DATE_HINT = (("SNAPSHOT_DT", 5), ("LOAD_DT", 5), ("LOAD_DATE", 5), ("ETL_LOAD_DT", 5), ("BUSINESS_DT", 5),
              ("CALL_DT", 4), ("TRANSACTION_DT", 4), ("TXN_DT", 4), ("EVENT_DT", 4))
_DATE_WORDS = ("LOAD", "SNAPSHOT", "ETL", "INSERT", "CREATE", "RUN", "CALL", "TRANS", "TXN", "EVENT", "BUSINESS")


def _ident(x: str) -> str:
    x = (x or "").strip().upper()
    if not _re.fullmatch(r"[A-Z][A-Z0-9_$#]{0,127}", x):
        raise ToolError(f"Not a valid Oracle name: {x!r}")
    return x


def _meta(ctx: Dict[str, Any], kind: str, **kw) -> List[List[Any]]:
    """Trusted metadata reads (fixed SQL, bound values): tables and columns of the allowed schemas only."""
    conn = guarded_sql.resolve_connection(ctx["env"], ctx.get("connection"))
    allowed = [s.upper() for s in guarded_sql.policy(ctx["env"], conn)["allowed_schemas"]]
    ex = wh.executor_for(ctx["env"], conn["name"] if conn else None)
    marks = ", ".join("?" * len(allowed))
    if wh.is_demo():
        if kind == "tables":
            sql = f"SELECT UPPER(table_schema), UPPER(table_name) FROM information_schema.tables WHERE UPPER(table_schema) IN ({marks})"
            return ex.query(sql, allowed)[1]
        sql = ("SELECT UPPER(column_name), UPPER(data_type) FROM information_schema.columns "
               "WHERE UPPER(table_schema) = ? AND UPPER(table_name) = ? ORDER BY ordinal_position")
        return ex.query(sql, [kw["schema"], kw["table"]])[1]
    if kind == "tables":
        sql = (f"SELECT OWNER, TABLE_NAME FROM ALL_TABLES WHERE OWNER IN ({marks}) "
               f"UNION SELECT OWNER, VIEW_NAME FROM ALL_VIEWS WHERE OWNER IN ({marks})")
        return ex.query(sql, allowed + allowed)[1]
    if kw["schema"] not in allowed:
        raise ToolError(f"Schema {kw['schema']} is not open on this connection")
    sql = "SELECT COLUMN_NAME, DATA_TYPE FROM ALL_TAB_COLUMNS WHERE OWNER = ? AND TABLE_NAME = ? ORDER BY COLUMN_ID"
    return ex.query(sql, [kw["schema"], kw["table"]])[1]


def question_words(question: str) -> List[str]:
    ws = [w for w in _re.findall(r"[a-z0-9]+", question.lower()) if len(w) > 2 and w not in _STOP]
    return [w for w in ws if not w.isdigit()]


@tool("find_table", "Find tables by name in the schemas this connection allows")
def find_table(ctx, words: List[str], limit: int = 5, schema: Optional[str] = None) -> Dict[str, Any]:
    words = [w.upper() for w in words if w][:8]
    if not words:
        return {"candidates": []}
    want = _ident(schema) if schema else None
    scored = []
    for owner, name in _meta(ctx, "tables"):
        if want and owner.upper() != want:
            continue
        parts = set(name.split("_"))
        hit = sum(1 for w in words if w in parts or w in name)
        exact = sum(1 for w in words if w in parts)
        if hit:
            scored.append(((hit / len(words)) * 10 + exact - len(parts) * 0.15, owner, name, hit))
    scored.sort(reverse=True)
    return {"candidates": [{"schema": o, "table": t, "matched": h, "of": len(words), "score": round(sc, 2)} for sc, o, t, h in scored[:limit]]}


def choose_date_column(cols: List[List[Any]], wanted: Optional[str] = None) -> Optional[str]:
    """DAA profiler order: the column asked for, then a known load/snapshot/business date name, then a name that
    says load/snapshot/etl/..., then any DATE/TIMESTAMP column."""
    dates = [c for c, t in cols if str(t).startswith(("DATE", "TIMESTAMP"))]
    if wanted and wanted.upper() in dates:
        return wanted.upper()
    best, score = None, 0
    for c in dates:
        s = next((v for n, v in _DATE_HINT if c == n), 0) or (3 if any(w in c for w in _DATE_WORDS) else 0) or (2 if c.endswith(("_DT", "_DATE", "_DTTM", "_TS")) else 1)
        if s > score:
            best, score = c, s
    return best


@tool("table_overview", "Columns, today's rows, a 14-day daily trend with anomalies and sample rows for one table")
def table_overview(ctx, schema: str, table: str, date_column: Optional[str] = None, days: int = 14) -> Dict[str, Any]:
    schema, table = _ident(schema), _ident(table)
    cols = _meta(ctx, "columns", schema=schema, table=table)
    if not cols:
        raise ToolError(f"{schema}.{table} was not found in the schemas open on this connection")
    dc = choose_date_column(cols, date_column)
    out: Dict[str, Any] = {"schema": schema, "table": table, "columns": [{"name": c, "type": t} for c, t in cols], "date_column": dc}
    days = max(3, min(int(days), 60))
    if dc:
        trend = _q(ctx, f"SELECT TRUNC({dc}) AS DAY, COUNT(*) AS ROWS_N FROM {schema}.{table} "
                        f"WHERE {dc} >= TRUNC(SYSDATE) - {days - 1} GROUP BY TRUNC({dc}) ORDER BY DAY", f"Daily rows of {table} by {dc}")
        pts = [(str(r[0])[:10], float(r[1] or 0)) for r in trend.rows]
        out["trend"] = trend
        out["points"] = pts
        out["today"] = next((int(v) for d, v in pts if d == dt.date.today().isoformat()), 0)
        try:
            from daa import anomaly
            out["detection"] = anomaly.detect_series(pts, kind="count", sensitivity="medium", name=f"{table} rows") if len(pts) >= 5 else None
        except Exception:  # noqa: BLE001
            out["detection"] = None
        out["sample"] = _q(ctx, f"SELECT * FROM {schema}.{table} WHERE {dc} >= TRUNC(SYSDATE) FETCH FIRST 10 ROWS ONLY", f"Today's rows of {table}")
    else:
        out["count"] = _q(ctx, f"SELECT COUNT(*) AS ROWS_N FROM {schema}.{table}", f"Rows in {table}")
        out["sample"] = _q(ctx, f"SELECT * FROM {schema}.{table} FETCH FIRST 10 ROWS ONLY", f"Sample rows of {table}")
    return out


# ---------------------------------------------------------------- DAA table tools (describe, values, search, profile, rates, mix)
# Ports of the DAA's describe_table / sample_values / profiler / anomaly checks that need no DAA app-schema tables.
# Metadata comes from trusted fixed SQL with bound values over the allowed schemas; every data read goes through _q.
_NUM_TYPES = ("NUMBER", "INTEGER", "BIGINT", "SMALLINT", "TINYINT", "HUGEINT", "INT", "DECIMAL", "FLOAT", "DOUBLE", "REAL", "BINARY_DOUBLE", "BINARY_FLOAT")
_LOB_TYPES = ("CLOB", "NCLOB", "BLOB", "LONG", "RAW", "BFILE", "XMLTYPE", "SDO_GEOMETRY", "BYTEA", "STRUCT", "MAP", "LIST", "UNION")
_KEY_DATE = _re.compile(r"(DATE|DT)_?KEY$|^TIME_KEY$")
MAX_PROFILE_COLUMNS = 40
MAX_SHIFT_CATEGORIES = 200          # category_shift: above this a column is not a category any more


def _base(t: Any) -> str:
    return str(t or "").split("(")[0].strip().upper()


def _is_num(t: Any) -> bool:
    return _base(t) in _NUM_TYPES


def _is_date(t: Any) -> bool:
    return _base(t).startswith(("DATE", "TIMESTAMP"))


def _allowed(ctx: Dict[str, Any]):
    conn = guarded_sql.resolve_connection(ctx["env"], ctx.get("connection"))
    allowed = [s.upper() for s in guarded_sql.policy(ctx["env"], conn)["allowed_schemas"]]
    return allowed, wh.executor_for(ctx["env"], conn["name"] if conn else None)


def _try(ex, sql: str, params: List[Any]) -> List[List[Any]]:
    try:
        return ex.query(sql, params)[1]
    except Exception:  # noqa: BLE001 - optional metadata (views have no stats, old versions lack a view)
        return []


def _today() -> dt.date:
    return dt.date.today()


def table_columns(ctx: Dict[str, Any], schema: str, table: str) -> List[List[Any]]:
    schema, table = _ident(schema), _ident(table)
    cols = _meta(ctx, "columns", schema=schema, table=table)
    if not cols:
        raise ToolError(f"{schema}.{table} was not found in the schemas open on this connection")
    return cols


def choose_time_column(cols: List[List[Any]], wanted: Optional[str] = None) -> Optional[Dict[str, str]]:
    """choose_date_column, then (like the DAA profiler) a NUMBER yyyymmdd key: *_DT_KEY, *_DATE_KEY, TIME_KEY."""
    keys = [c for c, t in cols if _is_num(t) and _KEY_DATE.search(str(c))]
    if wanted and wanted.upper() in keys:
        return {"name": wanted.upper(), "kind": "key"}
    dc = choose_date_column(cols, wanted)
    if dc:
        return {"name": dc, "kind": "date"}
    return {"name": keys[0], "kind": "key"} if keys else None


def period_expr(col: str, kind: str) -> str:
    """Day of a row. A yyyymmdd NUMBER key already is the day (grouping by it avoids a TO_DATE per row)."""
    col = _ident(col)
    return col if kind == "key" else f"TRUNC({col})"


def window_pred(col: str, kind: str, days: int) -> str:
    col = _ident(col)
    days = max(1, int(days))
    if kind == "key":
        return f"{col} >= {int((_today() - dt.timedelta(days=days - 1)).strftime('%Y%m%d'))}"
    return f"{col} >= TRUNC(SYSDATE) - {days - 1}"


def day_label(v: Any) -> str:
    sv = str(v)
    if _re.fullmatch(r"\d{8}(\.0)?", sv):
        return f"{sv[:4]}-{sv[4:6]}-{sv[6:8]}"
    return sv[:10]


@tool("describe_table", "Columns (type, nullable, comment), primary key, row-count statistics and partitioning of one table")
def describe_table(ctx, schema: str, table: str) -> Dict[str, Any]:
    schema, table = _ident(schema), _ident(table)
    allowed, ex = _allowed(ctx)
    if schema not in allowed:
        raise ToolError(f"Schema {schema} is not open on this connection")
    out: Dict[str, Any] = {"schema": schema, "table": table, "primary_key": [], "comment": None, "num_rows": None, "stats_as_of": None,
                           "partitioning": {"partitioned": False}}
    if wh.is_demo():
        rows = ex.query("SELECT UPPER(c.column_name), UPPER(c.data_type), c.is_nullable, d.comment FROM information_schema.columns c "
                        "LEFT JOIN duckdb_columns() d ON UPPER(d.schema_name) = UPPER(c.table_schema) AND UPPER(d.table_name) = UPPER(c.table_name) "
                        "AND UPPER(d.column_name) = UPPER(c.column_name) WHERE UPPER(c.table_schema) = ? AND UPPER(c.table_name) = ? "
                        "ORDER BY c.ordinal_position", [schema, table])[1]
        cols = [{"name": r[0], "type": r[1], "nullable": str(r[2]).upper() in ("YES", "Y", "TRUE"), "comment": r[3]} for r in rows]
        pk = _try(ex, "SELECT UNNEST(constraint_column_names) FROM duckdb_constraints() WHERE UPPER(schema_name) = ? AND UPPER(table_name) = ? "
                      "AND constraint_type = 'PRIMARY KEY'", [schema, table])
        out["primary_key"] = [str(r[0]).upper() for r in pk]
        st = _try(ex, "SELECT estimated_size, comment FROM duckdb_tables() WHERE UPPER(schema_name) = ? AND UPPER(table_name) = ?", [schema, table])
        if st:
            out["num_rows"], out["comment"] = st[0][0], st[0][1]
    else:
        rows = ex.query("SELECT c.COLUMN_NAME, c.DATA_TYPE, c.DATA_LENGTH, c.DATA_PRECISION, c.DATA_SCALE, c.NULLABLE, cc.COMMENTS "
                        "FROM ALL_TAB_COLUMNS c LEFT JOIN ALL_COL_COMMENTS cc ON cc.OWNER = c.OWNER AND cc.TABLE_NAME = c.TABLE_NAME "
                        "AND cc.COLUMN_NAME = c.COLUMN_NAME WHERE c.OWNER = ? AND c.TABLE_NAME = ? ORDER BY c.COLUMN_ID", [schema, table])[1]

        def ts(r):
            t = str(r[1])
            if t == "NUMBER" and r[3]:
                return f"NUMBER({int(r[3])},{int(r[4] or 0)})"
            if t in ("VARCHAR2", "CHAR", "NVARCHAR2", "NCHAR", "RAW") and r[2]:
                return f"{t}({int(r[2])})"
            return t
        cols = [{"name": r[0], "type": ts(r), "nullable": r[5] == "Y", "comment": r[6]} for r in rows]
        out["primary_key"] = [r[0] for r in _try(ex, "SELECT kc.COLUMN_NAME FROM ALL_CONSTRAINTS k JOIN ALL_CONS_COLUMNS kc ON kc.OWNER = k.OWNER "
                                                     "AND kc.CONSTRAINT_NAME = k.CONSTRAINT_NAME WHERE k.OWNER = ? AND k.TABLE_NAME = ? "
                                                     "AND k.CONSTRAINT_TYPE = 'P' ORDER BY kc.POSITION", [schema, table])]
        cm = _try(ex, "SELECT COMMENTS FROM ALL_TAB_COMMENTS WHERE OWNER = ? AND TABLE_NAME = ?", [schema, table])
        out["comment"] = cm[0][0] if cm else None
        st = _try(ex, "SELECT NUM_ROWS, LAST_ANALYZED, PARTITIONED FROM ALL_TABLES WHERE OWNER = ? AND TABLE_NAME = ?", [schema, table])
        if st:
            out["num_rows"], out["stats_as_of"] = st[0][0], (str(st[0][1])[:19] if st[0][1] else None)
            if str(st[0][2]).strip().upper() == "YES":
                pt = _try(ex, "SELECT PARTITIONING_TYPE, PARTITION_COUNT FROM ALL_PART_TABLES WHERE OWNER = ? AND TABLE_NAME = ?", [schema, table])
                keys = _try(ex, "SELECT COLUMN_NAME FROM ALL_PART_KEY_COLUMNS WHERE OWNER = ? AND NAME = ? AND OBJECT_TYPE = 'TABLE' "
                                "ORDER BY COLUMN_POSITION", [schema, table])
                out["partitioning"] = {"partitioned": True, "type": pt[0][0] if pt else None, "count": pt[0][1] if pt else None, "keys": [k[0] for k in keys]}
    if not cols:
        raise ToolError(f"{schema}.{table} was not found in the schemas open on this connection")
    out["columns"] = cols
    tc = choose_time_column([[c["name"], c["type"]] for c in cols])
    out["time_column"] = tc
    out["sample"] = _q(ctx, f"SELECT * FROM {schema}.{table} FETCH FIRST 5 ROWS ONLY", f"Sample rows of {table}")
    return out


@tool("sample_values", "Top values of one column with counts, null share and distinct count (optionally over the last N days)")
def sample_values(ctx, schema: str, table: str, column: str, limit: int = 10, days: Optional[int] = None) -> Dict[str, Any]:
    schema, table, column = _ident(schema), _ident(table), _ident(column)
    cols = table_columns(ctx, schema, table)
    types = {c: t for c, t in cols}
    if column not in types:
        raise ToolError(f"{column} is not a column of {schema}.{table}")
    if _base(types[column]) in _LOB_TYPES:
        raise ToolError(f"{column} is a {types[column]} column; its values cannot be grouped")
    limit = max(1, min(int(limit), 50))
    tc = choose_time_column(cols) if days else None
    where = f" WHERE {window_pred(tc['name'], tc['kind'], days)}" if tc else ""
    span = f" over the last {int(days)} days" if tc else ""
    stats = _q(ctx, f"SELECT COUNT(*) AS ROWS_N, SUM(CASE WHEN {column} IS NULL THEN 1 ELSE 0 END) AS NULLS_N, COUNT(DISTINCT {column}) AS DISTINCT_N "
                    f"FROM {schema}.{table}{where}", f"Null share and distinct count of {table}.{column}{span}")
    top = _q(ctx, f"SELECT {column} AS VAL, COUNT(*) AS CNT FROM {schema}.{table}{where} GROUP BY {column} ORDER BY CNT DESC "
                  f"FETCH FIRST {limit} ROWS ONLY", f"Top {limit} values of {table}.{column}{span}")
    n, nulls, dist = (int(v or 0) for v in (stats.rows[0] if stats.rows else [0, 0, 0]))
    vals = [{"value": None if r[0] is None else str(r[0]), "count": int(r[1] or 0), "pct": round(100 * int(r[1] or 0) / n, 2) if n else 0.0} for r in top.rows]
    return {"schema": schema, "table": table, "column": column, "type": types[column], "rows": n, "nulls": nulls,
            "null_pct": round(100 * nulls / n, 2) if n else 0.0, "distinct": dist, "values": vals, "window_days": int(days) if tc else None,
            "time_column": tc["name"] if tc else None, "query": top, "stats_query": stats}


@tool("search_columns", "Find columns by name (like ACCOUNT_ID) across the schemas this connection allows")
def search_columns(ctx, pattern: str, limit: int = 40) -> Dict[str, Any]:
    pat = _re.sub(r"[^A-Z0-9_$#]", "", (pattern or "").upper())
    if len(pat) < 2:
        raise ToolError("Give at least two letters of the column name")
    allowed, ex = _allowed(ctx)
    marks = ", ".join("?" * len(allowed))
    like = "%" + pat.replace("\\", "\\\\").replace("_", "\\_").replace("%", "\\%") + "%"

    def look(lk: str) -> List[List[Any]]:
        if wh.is_demo():
            sql = (f"SELECT UPPER(table_schema), UPPER(table_name), UPPER(column_name), UPPER(data_type) FROM information_schema.columns "
                   f"WHERE UPPER(table_schema) IN ({marks}) AND UPPER(column_name) LIKE ? ESCAPE '\\' ORDER BY 1, 2, 3")
        else:
            sql = (f"SELECT OWNER, TABLE_NAME, COLUMN_NAME, DATA_TYPE FROM ALL_TAB_COLUMNS WHERE OWNER IN ({marks}) "
                   f"AND COLUMN_NAME LIKE ? ESCAPE '\\' ORDER BY OWNER, TABLE_NAME, COLUMN_NAME")
        return ex.query(sql, allowed + [lk])[1]
    rows, mode = look(like), "contains"
    if not rows:                    # ACCOUNT_ID -> no hit -> any column with one of its parts (ACCOUNT)
        parts = [p for p in pat.split("_") if len(p) >= 3 and p not in ("ID", "KEY", "CD", "DT", "NBR", "NUM", "NM")]
        seen = set()
        for p in parts[:3]:
            for r in look("%" + p + "%"):
                if tuple(r[:3]) not in seen:
                    seen.add(tuple(r[:3]))
                    rows.append(r)
        mode = "partial"
    rows.sort(key=lambda r: (0 if r[2] == pat else 1 if str(r[2]).startswith(pat) else 2, r[0], r[1], r[2]))
    hits = [{"schema": r[0], "table": r[1], "column": r[2], "type": r[3], "exact": r[2] == pat} for r in rows[: max(1, min(int(limit), 200))]]
    return {"pattern": pat, "match": mode if hits else "none", "hits": hits, "tables": len({(h["schema"], h["table"]) for h in hits}), "schemas": allowed}


@tool("profile_table", "Profile a table: null share and distinct count per column, rows per day with anomalies, freshness")
def profile_table(ctx, schema: str, table: str, date_column: Optional[str] = None, days: int = 30) -> Dict[str, Any]:
    schema, table = _ident(schema), _ident(table)
    cols = table_columns(ctx, schema, table)
    tc = choose_time_column(cols, date_column)
    days = max(3, min(int(days), 90))
    prof = [(c, t) for c, t in cols if _base(t) not in _LOB_TYPES][:MAX_PROFILE_COLUMNS]
    where = f" WHERE {window_pred(tc['name'], tc['kind'], days)}" if tc else ""
    sel = ["COUNT(*) AS ROWS_N"]
    for i, (c, t) in enumerate(prof):
        sel.append(f"SUM(CASE WHEN {c} IS NULL THEN 1 ELSE 0 END) AS C{i}_NUL")
        sel.append(f"APPROX_COUNT_DISTINCT({c}) AS C{i}_DST")
    span = f" over the last {days} days by {tc['name']}" if tc else ""
    health = _q(ctx, f"SELECT {', '.join(sel)} FROM {schema}.{table}{where}", f"Null share and distinct count per column of {table}{span}")
    row = health.rows[0] if health.rows else [0] * len(sel)
    n = int(row[0] or 0)
    columns = []
    for i, (c, t) in enumerate(prof):
        nul, dst = int(row[1 + 2 * i] or 0), int(row[2 + 2 * i] or 0)
        columns.append({"name": c, "type": t, "nulls": nul, "null_pct": round(100 * nul / n, 2) if n else 0.0, "distinct": dst,
                        "flags": [f for f, ok in (("all null", n and nul == n), ("constant", n and dst == 1 and nul < n),
                                                  ("mostly null", n and 0.5 <= nul / n < 1), ("unique", n and dst >= 0.98 * n and nul == 0)) if ok]})
    out: Dict[str, Any] = {"schema": schema, "table": table, "time_column": tc, "rows": n, "days": days if tc else None, "columns": columns,
                           "skipped_columns": max(0, len(cols) - len(prof)), "query": health, "health": health}
    if tc:
        pe = period_expr(tc["name"], tc["kind"])
        vol = _q(ctx, f"SELECT {pe} AS DAY, COUNT(*) AS ROWS_N FROM {schema}.{table}{where} GROUP BY {pe} ORDER BY DAY",
                 f"Daily rows of {table} by {tc['name']} ({days} days)")
        pts = [(day_label(r[0]), float(r[1] or 0)) for r in vol.rows]
        fr = _q(ctx, f"SELECT MAX({tc['name']}) AS LATEST FROM {schema}.{table}", f"Freshness of {table}: latest {tc['name']}")
        latest = day_label(fr.rows[0][0]) if fr.rows and fr.rows[0][0] is not None else None
        try:
            lag = (_today() - dt.date.fromisoformat(latest)).days if latest else None
        except ValueError:
            lag = None
        det = None
        if len(pts) >= 5:
            try:
                from daa import anomaly
                det = anomaly.detect_series(pts, kind="count", sensitivity="medium", name=f"{table} rows")
            except Exception:  # noqa: BLE001
                det = None
        # A gap is a day with no rows BETWEEN the first and the last day that has rows. Days before the first load are not gaps (the table may simply be
        # younger than the window), and the days after the latest load are freshness, reported by days_since_latest.
        have = sorted(d for d, _ in pts)
        gaps: List[str] = []
        if len(have) >= 2:
            try:
                first, last = dt.date.fromisoformat(have[0]), dt.date.fromisoformat(have[-1])
                seen = set(have)
                gaps = [d for d in ((first + dt.timedelta(days=k)).isoformat() for k in range(1, (last - first).days)) if d not in seen]
            except ValueError:
                gaps = []
        out.update(volume=vol, points=pts, freshness=fr, latest=latest, days_since_latest=lag, detection=det, missing_days=gaps,
                   first_day=have[0] if have else None,
                   missing_days_note="Days with no rows between the first and the latest day that has rows. Days before first_day are not counted as gaps; "
                                     "days after `latest` are covered by days_since_latest.")
    out["distinct_note"] = "`distinct` per column is an estimate (APPROX_COUNT_DISTINCT) and can be a few percent off. Use COUNT(DISTINCT ...) when the exact number matters."
    return out


def _rate_parts(kind: str, column: str, value: Optional[str], denominator: Optional[str]):
    if kind == "null":
        return f"SUM(CASE WHEN {column} IS NULL THEN 1 ELSE 0 END)", "COUNT(*)", f"null rate of {column}"
    if kind == "value":
        if value is None or not _re.fullmatch(r"[A-Za-z0-9_ .:/-]{1,64}", value):
            raise ToolError("The value to measure must be plain text (letters, digits, _ . : / -)")
        return f"SUM(CASE WHEN {column} = '{value}' THEN 1 ELSE 0 END)", "COUNT(*)", f"share of {column} = {value}"
    if kind == "ratio":
        den = _ident(denominator or "")
        return f"SUM({column})", f"SUM({den})", f"ratio {column} / {den}"
    raise ToolError(f"Unknown rate kind {kind!r}")


@tool("rate_anomalies", "Daily rate of a column (null rate, share of one value, or a numerator/denominator ratio) with the DAA rate detector")
def rate_anomalies(ctx, schema: str, table: str, column: str, kind: str = "null", value: Optional[str] = None,
                   denominator: Optional[str] = None, date_column: Optional[str] = None, days: int = 30) -> Dict[str, Any]:
    schema, table, column = _ident(schema), _ident(table), _ident(column)
    cols = table_columns(ctx, schema, table)
    types = {c: t for c, t in cols}
    for c in [column] + ([_ident(denominator)] if kind == "ratio" else []):
        if c not in types:
            raise ToolError(f"{c} is not a column of {schema}.{table}")
        if kind == "ratio" and not _is_num(types[c]):
            raise ToolError(f"{c} is not numeric, so it cannot be part of a ratio")
    tc = choose_time_column(cols, date_column)
    if not tc:
        raise ToolError(f"{schema}.{table} has no date column, so there is no daily rate to follow")
    days = max(5, min(int(days), 90))
    num, den, label = _rate_parts(kind, column, value, denominator)
    pe = period_expr(tc["name"], tc["kind"])
    q = _q(ctx, f"SELECT {pe} AS DAY, {num} AS NUM_N, {den} AS DEN_N FROM {schema}.{table} WHERE {window_pred(tc['name'], tc['kind'], days)} "
                f"GROUP BY {pe} ORDER BY DAY", f"Daily {label} in {table} ({days} days by {tc['name']})")
    pts = [(day_label(r[0]), float(r[1] or 0), float(r[2] or 0)) for r in q.rows]
    from daa import anomaly
    rated = sorted(100 * a / b for _, a, b in pts if b)
    med = rated[len(rated) // 2] if rated else 0.0
    # a rare rate (rejects ~0.03%) moves by tenths of a point, not whole points: the floor scales with the baseline
    det = anomaly.detect_rate(pts, sensitivity="medium", name=label, min_abs_pts=min(1.0, max(0.02, med / 2))) if len(pts) >= 5 else None
    rates = [round(100 * a / b, 3) if b else None for _, a, b in pts]
    return {"schema": schema, "table": table, "column": column, "kind": kind, "label": label, "time_column": tc, "days": days,
            "points": pts, "rates_pct": rates, "detection": det, "query": q}


@tool("category_shift", "Did the mix of a low-cardinality column change? Today vs a baseline window (PSI) and day-by-day shifts")
def category_shift(ctx, schema: str, table: str, column: str, date_column: Optional[str] = None, days: int = 14, max_categories: int = 25) -> Dict[str, Any]:
    schema, table, column = _ident(schema), _ident(table), _ident(column)
    cols = table_columns(ctx, schema, table)
    types = {c: t for c, t in cols}
    if column not in types:
        raise ToolError(f"{column} is not a column of {schema}.{table}")
    tc = choose_time_column(cols, date_column)
    if not tc:
        raise ToolError(f"{schema}.{table} has no date column, so there is no baseline to compare with")
    if tc["name"] == column:
        raise ToolError(f"{column} is the date column; pick a category column")
    if _base(types[column]) in _LOB_TYPES:
        raise ToolError(f"{column} is a {types[column]} column; its values cannot be grouped")
    days = max(3, min(int(days), 60))
    where = window_pred(tc["name"], tc["kind"], days)
    card = _q(ctx, f"SELECT COUNT(DISTINCT {column}) AS DISTINCT_N FROM {schema}.{table} WHERE {where}", f"Distinct values of {table}.{column} ({days} days)")
    k = int(card.rows[0][0] or 0) if card.rows else 0
    max_categories = max(2, min(int(max_categories), MAX_SHIFT_CATEGORIES))
    if k > max_categories:
        return {"schema": schema, "table": table, "column": column, "distinct": k, "too_many": True, "query": card, "time_column": tc,
                "max_categories": max_categories,
                "note": f"{column} has {k} distinct values in the window, above the limit of {max_categories} for a mix comparison, so no mix was computed. "
                        f"Call again with max_categories up to {MAX_SHIFT_CATEGORIES} if the column is still a category, or count rows per value for the day in question "
                        "against a normal day with run_query."}
    cap = guarded_sql.policy(ctx["env"], guarded_sql.resolve_connection(ctx["env"], ctx.get("connection")))["row_cap"]
    days = max(3, min(days, cap // max(1, k + 1)))
    where = window_pred(tc["name"], tc["kind"], days)
    pe = period_expr(tc["name"], tc["kind"])
    q = _q(ctx, f"SELECT {pe} AS DAY, {column} AS VAL, COUNT(*) AS CNT FROM {schema}.{table} WHERE {where} GROUP BY {pe}, {column} ORDER BY DAY",
           f"Daily mix of {table}.{column} ({days} days by {tc['name']})")
    per: Dict[str, Dict[str, float]] = {}
    for d, v, n in q.rows:
        per.setdefault(day_label(d), {})["(null)" if v is None else str(v)] = float(n or 0)
    periods = sorted(per.items())
    from daa import anomaly
    out: Dict[str, Any] = {"schema": schema, "table": table, "column": column, "distinct": k, "too_many": False, "time_column": tc, "days": days,
                           "periods": periods, "query": q, "card_query": card}
    if len(periods) >= 2:
        cur_label, cur = periods[-1]
        base: Dict[str, float] = {}
        for _, dd in periods[:-1]:
            for c, v in dd.items():
                base[c] = base.get(c, 0) + v
        out["current_label"] = cur_label
        out["compare"] = anomaly.compare_distributions(base, cur, "medium")
        out["baseline_shares"] = {c: round(100 * v / sum(base.values()), 2) for c, v in base.items()} if base else {}
        out["current_shares"] = {c: round(100 * v / sum(cur.values()), 2) for c, v in cur.items()} if cur else {}
        out["daily"] = anomaly.detect_categorical(periods, "medium", baseline_periods=7, name=column)
    return out


def call(name: str, ctx: Dict[str, Any], **kw):
    if name not in REGISTRY:
        raise ToolError(f"Tool '{name}' is not approved")
    return REGISTRY[name]["fn"](ctx, **kw)


def catalog() -> List[Dict[str, str]]:
    return [{"name": t["name"], "description": t["description"]} for t in REGISTRY.values()]
