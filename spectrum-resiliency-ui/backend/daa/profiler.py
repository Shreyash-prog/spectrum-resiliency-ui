"""
Metadata exploration, trending and anomaly detection for a database table (the Oracle side of the engine).

explore(target, user_id, conversation_id, table, ...) does, in order, with every statement a guarded read-only
SELECT and every aggregation pushed to Oracle:

  1. structure      columns and types (describe_table), partitioning (ALL_PART_TABLES / ALL_PART_KEY_COLUMNS /
                    ALL_TAB_PARTITIONS with the optimiser's row counts: a free first look at volume per partition)
  2. time axis      the column that orders the data: the one asked for, else the partition key when it is a date,
                    else a date column whose name says it is the load/snapshot/business date; a NUMBER yyyymmdd key
                    is accepted too. Without one, the profile is a single snapshot (or a cross-section by a group
                    column such as a list-partition key)
  3. window/grain   the last N periods before the newest data (not before today: data may lag), N and the grain
                    (day/week/month) chosen from the span of the data unless given
  4. volume         rows per period
  5. column health  per period and per column, in batches of a dozen columns per query: nulls, zeros, negatives,
                    sentinel values (-1/-2 keys, 1900 dates, UNKNOWN/N/A codes), approximate distinct count, and
                    mean/min/max/stddev for measures
  6. categories     low-cardinality text columns: rows per category per period (top categories, rest = OTHER)
  7. statistics     app/anomaly.py on every series: volume, null %, zero %, sentinel %, distinct count, mean per
                    column; PSI drift per categorical column; cross-section outliers when grouped by a non-time key
  8. findings       ranked, each with evidence, the methods that agreed, calendar notes, business leads and a
                    drill-down SELECT; the most recent period is always assessed separately ("as of the last load")

Results are stored as datasets (<table>_volume, <table>_health, <table>_categories) so the agent can analyze and
chart them with the existing tools; chart specs for the key visuals are returned ready for render_chart.
"""
from __future__ import annotations

import datetime as dt
import logging
import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import anomaly, datasets, db, tools
from .config import TargetConfig, get_config

log = logging.getLogger("daa.profiler")

DATE_TYPES = ("DATE", "TIMESTAMP")
SKIP_TYPES = ("BLOB", "CLOB", "NCLOB", "LONG", "RAW", "BFILE", "XMLTYPE", "SDO_", "ROWID", "UROWID")
TIME_NAME = re.compile(r"(snapshot_dt|time_key|load_dt|load_date|etl_dt|create_dt|created_dt|create_date|insert_dt|run_dt|as_of|asof|effective_dt|"
                       r"_dt$|_date$|_ts$|_time$|date_key$|dt_key$|^dt$|^date$)", re.I)
KEY_NAME = re.compile(r"(_key|_id|_nbr|_num|_no|_cd|_code|_seq)$", re.I)
MEASURE_NAME = re.compile(r"(_cnt|_count|_amt|_amount|_qty|_quantity|_total|_sum|_avg|_rate|_pct|_mrr|_revenue|_price|_cost|_balance|_val)$", re.I)
CATEGORY_NAME = re.compile(r"(_cd|_code|_type|_typ|_status|_stat|_ind|_flag|_flg|_category|_class|_tier|_region|_segment|_channel|_source|_reason|_desc)$", re.I)
SENTINEL_TEXT = ("UNKNOWN", "UNK", "N/A", "NA", "NONE", "NULL", "-", "?", "TBD", "UNDEFINED", "NOT AVAILABLE")
BATCH_COLS = 12
MAX_PERIODS = 400
MAX_CATEGORIES = 12


class ProfileError(RuntimeError):
    pass


# --------------------------------------------------------------------------- SQL helpers

def _q(ident: str) -> str:
    return '"' + ident.replace('"', "") + '"'


def _tbl(schema: str, table: str) -> str:
    return f'{_q(schema)}.{_q(table)}'


def _period_expr(col: str, ctype: str, grain: str) -> str:
    c = _q(col)
    if ctype == "NUMBER":                       # yyyymmdd keys
        c = f"TO_DATE(TO_CHAR({c}), 'YYYYMMDD')"
    elif ctype.startswith("TIMESTAMP"):
        c = f"CAST({c} AS DATE)"
    return {"day": f"TRUNC({c})", "week": f"TRUNC({c}, 'IW')", "month": f"TRUNC({c}, 'MM')"}[grain]


def _window_pred(col: str, ctype: str, start: dt.date, end: dt.date) -> str:
    c = _q(col)
    if ctype == "NUMBER":
        return f"{c} >= {start.strftime('%Y%m%d')} AND {c} < {end.strftime('%Y%m%d')}"
    return f"{c} >= DATE '{start.isoformat()}' AND {c} < DATE '{end.isoformat()}'"


def _run(target: TargetConfig, user_id: int, conversation_id: int, sql: str, purpose: str, row_cap: int = 2000) -> tools.QueryResult:
    s = get_config().settings
    qr = tools.run_query(target, sql, purpose, row_cap=row_cap, timeout_sec=s.extract_timeout_sec, raw_values=True)
    datasets.log_query(user_id, conversation_id, target, qr, purpose, kind="PROFILE")
    return qr


def _d(v: Any) -> Optional[dt.date]:
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if v is None:
        return None
    sv = str(v)
    if re.fullmatch(r"\d{8}", sv):
        return dt.date(int(sv[:4]), int(sv[4:6]), int(sv[6:]))
    return anomaly._parse_label(sv)


def _num(v: Any) -> Optional[float]:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- structure

def structure(target: TargetConfig, schema: str, table: str) -> Dict[str, Any]:
    desc = tools.describe_table(target, schema, table)
    part: Dict[str, Any] = {"partitioned": False}
    try:
        with db.target_conn(target) as conn:
            pt = db.fetch_one(conn, "SELECT partitioning_type, subpartitioning_type, partition_count, interval FROM all_part_tables WHERE owner = :o AND table_name = :t",
                              {"o": schema, "t": table})
            if pt:
                keys = db.fetch_all(conn, "SELECT column_name FROM all_part_key_columns WHERE owner = :o AND name = :t AND object_type = 'TABLE' ORDER BY column_position",
                                    {"o": schema, "t": table})
                parts = db.fetch_all(conn, "SELECT partition_name, partition_position, num_rows, last_analyzed, high_value FROM all_tab_partitions "
                                           "WHERE table_owner = :o AND table_name = :t ORDER BY partition_position", {"o": schema, "t": table})
                part = {"partitioned": True, "type": pt["partitioning_type"], "subpartitioning": pt["subpartitioning_type"], "count": pt["partition_count"],
                        "interval": bool(pt.get("interval")), "keys": [k["column_name"] for k in keys],
                        "partitions": [{"name": p["partition_name"], "position": p["partition_position"], "num_rows": p["num_rows"],
                                        "last_analyzed": str(p["last_analyzed"]) if p.get("last_analyzed") else None,
                                        "high_value": (str(p["high_value"]) if p.get("high_value") is not None else None)} for p in parts[-MAX_PERIODS:]]}
            stats = db.fetch_one(conn, "SELECT num_rows, last_analyzed FROM all_tables WHERE owner = :o AND table_name = :t", {"o": schema, "t": table})
    except Exception as exc:  # noqa: BLE001
        log.warning("partition metadata unavailable for %s.%s: %s", schema, table, exc)
        stats = None
    return {"table": desc["table"], "comment": desc.get("comment"), "primary_key": desc.get("primary_key") or [], "columns": desc["columns"],
            "partitioning": part, "num_rows_stats": (stats or {}).get("num_rows"), "stats_as_of": str((stats or {}).get("last_analyzed") or "") or None}


def _base_type(t: str) -> str:
    return t.split("(")[0].upper()


def choose_time_column(struct: Dict[str, Any], asked: str = "") -> Optional[Dict[str, Any]]:
    cols = {c["name"].upper(): c for c in struct["columns"]}
    if asked:
        c = cols.get(asked.upper())
        if not c:
            raise ProfileError(f"Column {asked} does not exist on {struct['table']}")
        return {"name": c["name"], "type": _base_type(c["type"]), "why": "asked for"}
    for k in struct["partitioning"].get("keys") or []:
        c = cols.get(k.upper())
        if c and (_base_type(c["type"]) in DATE_TYPES or _base_type(c["type"]).startswith("TIMESTAMP")):
            return {"name": c["name"], "type": _base_type(c["type"]), "why": "partition key"}
        if c and _base_type(c["type"]) == "NUMBER" and re.search(r"(date|dt)_?key$|^time_key$", c["name"], re.I):
            return {"name": c["name"], "type": "NUMBER", "why": "partition key (yyyymmdd)"}
    ranked = []
    for c in struct["columns"]:
        bt = _base_type(c["type"])
        if bt in DATE_TYPES or bt.startswith("TIMESTAMP"):
            nm = c["name"].lower()
            score = 5 if nm in ("snapshot_dt", "time_key", "load_dt", "load_date", "etl_load_dt") else 4 if re.search(r"(load|snapshot|etl|insert|create|run)", nm) else 2 if TIME_NAME.search(nm) else 1
            ranked.append((score, c))
    if ranked:
        ranked.sort(key=lambda t: -t[0])
        c = ranked[0][1]
        return {"name": c["name"], "type": _base_type(c["type"]), "why": "date column by name"}
    return None


def _classify_columns(struct: Dict[str, Any], time_col: Optional[str], max_columns: int) -> List[Dict[str, Any]]:
    out = []
    pk = {p.upper() for p in struct.get("primary_key") or []}
    for c in struct["columns"]:
        bt = _base_type(c["type"])
        if any(bt.startswith(x) for x in SKIP_TYPES) or (time_col and c["name"].upper() == time_col.upper()):
            continue
        nm = c["name"]
        if bt == "NUMBER":
            role = "key" if (KEY_NAME.search(nm) or nm.upper() in pk) and not MEASURE_NAME.search(nm) else "measure"
        elif bt in DATE_TYPES or bt.startswith("TIMESTAMP"):
            role = "date"
        elif bt in ("VARCHAR2", "CHAR", "NVARCHAR2", "NCHAR"):
            length = int(re.sub(r"\D", "", c["type"].split("(")[-1]) or 0) if "(" in c["type"] else 0
            role = "category" if (CATEGORY_NAME.search(nm) or (0 < length <= 30)) else "text"
        else:
            role = "other"
        out.append({"name": nm, "type": c["type"], "base": bt, "role": role, "nullable": c.get("nullable", True)})
    return out[:max_columns]


# --------------------------------------------------------------------------- queries

def _health_sql(tbl: str, period_expr: Optional[str], group_col: Optional[str], where: str, cols: List[Dict[str, Any]]) -> Tuple[str, List[Tuple[str, str, str]]]:
    """One batch: SELECT period, COUNT(*), per column the health counters. Returns (sql, [(alias, column, metric)])."""
    sel: List[str] = []
    meta: List[Tuple[str, str, str]] = []
    for i, c in enumerate(cols):
        q = _q(c["name"]); a = f"c{i}"
        sel.append(f"SUM(CASE WHEN {q} IS NULL THEN 1 ELSE 0 END) AS {a}_nul"); meta.append((f"{a}_nul".upper(), c["name"], "null"))
        if c["base"] == "NUMBER":
            sel.append(f"SUM(CASE WHEN {q} = 0 THEN 1 ELSE 0 END) AS {a}_zer"); meta.append((f"{a}_zer".upper(), c["name"], "zero"))
            if c["role"] == "key":
                sel.append(f"SUM(CASE WHEN {q} IN (-1, -2, -9, -99) THEN 1 ELSE 0 END) AS {a}_sen"); meta.append((f"{a}_sen".upper(), c["name"], "sentinel"))
            else:
                sel.append(f"SUM(CASE WHEN {q} < 0 THEN 1 ELSE 0 END) AS {a}_neg"); meta.append((f"{a}_neg".upper(), c["name"], "negative"))
                sel.append(f"AVG({q}) AS {a}_avg"); meta.append((f"{a}_avg".upper(), c["name"], "mean"))
                sel.append(f"MIN({q}) AS {a}_min"); meta.append((f"{a}_min".upper(), c["name"], "min"))
                sel.append(f"MAX({q}) AS {a}_max"); meta.append((f"{a}_max".upper(), c["name"], "max"))
                sel.append(f"STDDEV({q}) AS {a}_std"); meta.append((f"{a}_std".upper(), c["name"], "stddev"))
            sel.append(f"APPROX_COUNT_DISTINCT({q}) AS {a}_dst"); meta.append((f"{a}_dst".upper(), c["name"], "distinct"))
        elif c["role"] == "date":
            sel.append(f"SUM(CASE WHEN {q} < DATE '1950-01-01' OR {q} > DATE '2100-01-01' THEN 1 ELSE 0 END) AS {a}_sen"); meta.append((f"{a}_sen".upper(), c["name"], "sentinel"))
            sel.append(f"APPROX_COUNT_DISTINCT(TRUNC({q})) AS {a}_dst"); meta.append((f"{a}_dst".upper(), c["name"], "distinct"))
        else:
            vals = ", ".join("'" + v.replace("'", "''") + "'" for v in SENTINEL_TEXT)
            sel.append(f"SUM(CASE WHEN UPPER(TRIM({q})) IN ({vals}) THEN 1 ELSE 0 END) AS {a}_sen"); meta.append((f"{a}_sen".upper(), c["name"], "sentinel"))
            sel.append(f"APPROX_COUNT_DISTINCT({q}) AS {a}_dst"); meta.append((f"{a}_dst".upper(), c["name"], "distinct"))
    if period_expr:
        head = f"SELECT {period_expr} AS period, COUNT(*) AS n_rows, "
        tail = f" FROM {tbl} WHERE {where} GROUP BY {period_expr} ORDER BY 1"
    elif group_col:
        head = f"SELECT {_q(group_col)} AS period, COUNT(*) AS n_rows, "
        tail = f" FROM {tbl}" + (f" WHERE {where}" if where else "") + f" GROUP BY {_q(group_col)} ORDER BY 2 DESC"
    else:
        head = "SELECT 'all' AS period, COUNT(*) AS n_rows, "
        tail = f" FROM {tbl}" + (f" WHERE {where}" if where else "")
    return head + ", ".join(sel) + tail, meta


# --------------------------------------------------------------------------- main

def explore(target: TargetConfig, user_id: int, conversation_id: int, table: str, time_column: str = "", group_column: str = "",
            window: str = "", grain: str = "auto", columns: Optional[List[str]] = None, max_columns: int = 60, max_categorical: int = 8,
            sensitivity: str = "medium", store: bool = True) -> Dict[str, Any]:
    t0 = dt.datetime.now()
    schema, _, tname = table.rpartition(".")
    schema = (schema or target.default_schema).upper(); tname = tname.upper()
    struct = structure(target, schema, tname)
    tbl = _tbl(schema, tname)
    base = datasets.clean_name(tname)[:28]
    queries = 0
    notes: List[str] = []

    # ---- axis -----------------------------------------------------------------------------------
    tcol = choose_time_column(struct, time_column) if not group_column else None
    gcol = None
    if group_column:
        g = next((c for c in struct["columns"] if c["name"].upper() == group_column.upper()), None)
        if not g:
            raise ProfileError(f"Column {group_column} does not exist on {struct['table']}")
        gcol = g["name"]
    cols = _classify_columns(struct, tcol["name"] if tcol else None, max_columns)
    if columns:
        want = {c.strip().upper() for c in columns if c.strip()}
        cols = [c for c in cols if c["name"].upper() in want]
    axis_desc = f"by {tcol['name']} ({tcol['why']})" if tcol else (f"by {gcol} (groups)" if gcol else "single snapshot (no time column found)")

    # ---- window & grain -------------------------------------------------------------------------
    where = ""
    period_expr = None
    periods_wanted = 0
    start = end = newest = None
    if tcol:
        qr = _run(target, user_id, conversation_id, f"SELECT MAX({_q(tcol['name'])}) AS mx, MIN({_q(tcol['name'])}) AS mn FROM {tbl}", f"profile {tname}: data range of {tcol['name']}", 5)
        queries += 1
        if qr.error:
            raise ProfileError(f"Could not read the range of {tcol['name']}: {qr.error}")
        newest, oldest = _d(qr.rows[0][0]), _d(qr.rows[0][1])
        if not newest:
            raise ProfileError(f"{tcol['name']} has no values")
        span = (newest - oldest).days if oldest else 0
        if grain == "auto":
            grain = "day" if span <= 150 else "week" if span <= 800 else "month"
        if grain not in ("day", "week", "month"):
            grain = "day"
        periods_wanted = _parse_window(window, grain)
        unit = {"day": 1, "week": 7, "month": 31}[grain]
        start = max(oldest or newest, newest - dt.timedelta(days=(periods_wanted - 1) * unit))
        if grain == "week":
            start -= dt.timedelta(days=start.weekday())
        elif grain == "month":
            start = start.replace(day=1)
        end = newest + dt.timedelta(days=1)
        where = _window_pred(tcol["name"], tcol["type"], start, end)
        period_expr = _period_expr(tcol["name"], tcol["type"], grain)
        notes.append(f"data spans {oldest} .. {newest} ({span} days); profiling the last {periods_wanted} {grain}s from {start} (window ends at the newest data, not today)")

    # ---- volume ---------------------------------------------------------------------------------
    volume: List[Tuple[str, int]] = []
    if period_expr:
        qr = _run(target, user_id, conversation_id, f"SELECT {period_expr} AS period, COUNT(*) AS n_rows FROM {tbl} WHERE {where} GROUP BY {period_expr} ORDER BY 1",
                  f"profile {tname}: rows per {grain}", MAX_PERIODS + 10)
        queries += 1
        if qr.error:
            raise ProfileError(f"Volume query failed: {qr.error}")
        volume = [(_label(r[0], grain), int(r[1])) for r in qr.rows]
    elif gcol:
        qr = _run(target, user_id, conversation_id, f"SELECT {_q(gcol)} AS period, COUNT(*) AS n_rows FROM {tbl} GROUP BY {_q(gcol)} ORDER BY 2 DESC", f"profile {tname}: rows per {gcol}", 500)
        queries += 1
        if qr.error:
            raise ProfileError(f"Group query failed: {qr.error}")
        volume = [(str(r[0]), int(r[1])) for r in qr.rows]
    # partition statistics as a free, longer view of volume
    part_volume = [(p["name"], p["num_rows"]) for p in struct["partitioning"].get("partitions", []) if p.get("num_rows") is not None]

    # ---- column health ------------------------------------------------------------------------
    health: Dict[str, Dict[str, Dict[str, Optional[float]]]] = {}   # column -> metric -> {period: value}
    rows_per_period: Dict[str, int] = {lb: n for lb, n in volume}
    budget = int(get_config().settings.profile_time_budget_sec)

    def over_budget() -> bool:
        return (dt.datetime.now() - t0).total_seconds() > budget
    for i in range(0, len(cols), BATCH_COLS):
        batch = cols[i:i + BATCH_COLS]
        if over_budget():
            notes.append(f"time budget ({budget}s) reached: {len(cols) - i} column(s) not profiled; call again with columns= for them")
            break
        sql, meta = _health_sql(tbl, period_expr, gcol, where, batch)
        qr = _run(target, user_id, conversation_id, sql, f"profile {tname}: column health ({', '.join(c['name'] for c in batch)[:80]})", MAX_PERIODS + 10)
        queries += 1
        if qr.error:
            notes.append(f"column batch {i // BATCH_COLS + 1} failed: {qr.error[:160]}")
            continue
        idx = {c.upper(): k for k, c in enumerate(qr.columns)}
        for r in qr.rows:
            lb = _label(r[idx["PERIOD"]], grain) if period_expr else str(r[idx["PERIOD"]])
            rows_per_period.setdefault(lb, int(r[idx["N_ROWS"]] or 0))
            for alias, col, metric in meta:
                health.setdefault(col, {}).setdefault(metric, {})[lb] = _num(r[idx[alias]]) if alias in idx else None
    order = [lb for lb, _ in volume] or sorted(rows_per_period)

    # ---- categories -----------------------------------------------------------------------------
    cat_cols = [c for c in cols if c["role"] == "category" and (max((health.get(c["name"], {}).get("distinct") or {"x": 0}).values(), default=0) or 0) <= 40]
    cat_cols.sort(key=lambda c: (0 if CATEGORY_NAME.search(c["name"]) else 1, c["name"]))
    categories: Dict[str, List[Tuple[str, Dict[str, float]]]] = {}
    for c in cat_cols[:max_categorical]:
        if over_budget():
            notes.append(f"time budget reached before the category mix of {c['name']}")
            break
        q = _q(c["name"])
        if period_expr:
            sql = f"SELECT {period_expr} AS period, {q} AS cat, COUNT(*) AS n_rows FROM {tbl} WHERE {where} GROUP BY {period_expr}, {q}"
        elif gcol:
            sql = f"SELECT {_q(gcol)} AS period, {q} AS cat, COUNT(*) AS n_rows FROM {tbl} GROUP BY {_q(gcol)}, {q}"
        else:
            sql = f"SELECT 'all' AS period, {q} AS cat, COUNT(*) AS n_rows FROM {tbl} GROUP BY {q}"
        qr = _run(target, user_id, conversation_id, sql, f"profile {tname}: {c['name']} by {grain if period_expr else 'group'}", 25000)
        queries += 1
        if qr.error:
            notes.append(f"{c['name']} categories skipped: {qr.error[:120]}")
            continue
        totals: Dict[str, float] = {}
        per: Dict[str, Dict[str, float]] = {}
        for r in qr.rows:
            lb = _label(r[0], grain) if period_expr else str(r[0])
            cat = "<null>" if r[1] is None else str(r[1])[:60]
            per.setdefault(lb, {})[cat] = per.get(lb, {}).get(cat, 0) + float(r[2])
            totals[cat] = totals.get(cat, 0) + float(r[2])
        top = {k for k, _ in sorted(totals.items(), key=lambda kv: -kv[1])[:MAX_CATEGORIES]}
        series = []
        for lb in order:
            d = per.get(lb, {})
            folded: Dict[str, float] = {}
            for cat, n in d.items():
                folded[cat if cat in top else "OTHER"] = folded.get(cat if cat in top else "OTHER", 0) + n
            series.append((lb, folded))
        categories[c["name"]] = series

    # ---- statistics & findings ----------------------------------------------------------------
    findings: List[Dict[str, Any]] = []
    charts: List[Dict[str, Any]] = []
    series_mode = bool(period_expr)
    vol_res = None
    if volume:
        if series_mode:
            vol_res = anomaly.detect_series(volume, kind="count", sensitivity=sensitivity, name="rows per " + grain)
        else:
            vol_res = anomaly.detect_cross_section(volume, sensitivity=sensitivity, name=f"rows per {gcol}")
        findings += _series_findings(vol_res, "volume", None, tbl, tcol, gcol, grain, where, volume)
        charts.append(_volume_chart(tname, grain if series_mode else gcol, volume, vol_res))
    # per-column rates
    rate_specs = (("null", "null_rate"), ("zero", "zero_rate"), ("sentinel", "sentinel_rate"), ("negative", "negative_rate"))
    for col, metrics in health.items():
        role = next((c["role"] for c in cols if c["name"] == col), "other")
        for metric, kind in rate_specs:
            if metric not in metrics:
                continue
            pts = [(lb, metrics[metric].get(lb), rows_per_period.get(lb, 0)) for lb in order if metrics[metric].get(lb) is not None]
            if len(pts) < 2:
                continue
            if series_mode:
                res = anomaly.detect_rate(pts, sensitivity=sensitivity, name=f"{col} {metric} %")
            else:
                rates = [(lb, (n / d if d else None)) for lb, n, d in pts]
                res = anomaly.detect_cross_section(rates, sensitivity=sensitivity, name=f"{col} {metric} %")
                for a in res["anomalies"]:
                    a["rate_pct"] = round(a["value"] * 100, 3); a["baseline_pct"] = round((res.get("baseline") or {}).get("median", 0) * 100, 3)
            findings += _series_findings(res, kind, col, tbl, tcol, gcol, grain, where, pts, metric=metric)
        if "distinct" in metrics and series_mode:
            dvals = [v for v in metrics["distinct"].values() if v is not None]
            if dvals and max(dvals) <= 50:
                # a code/status column: the number of distinct values is the signal (a new code appears, one vanishes)
                pts2 = [(lb, metrics["distinct"].get(lb)) for lb in order if metrics["distinct"].get(lb) is not None]
                res = anomaly.detect_series(pts2, kind="count", sensitivity=sensitivity, seasonality="none", name=f"{col} distinct") if len(pts2) >= 3 else None
            else:
                # a key/measure: distinct values per row (cardinality density); raw counts just follow the volume
                pts2 = [(lb, round(metrics["distinct"][lb] / rows_per_period[lb], 6)) for lb in order
                        if metrics["distinct"].get(lb) is not None and rows_per_period.get(lb)]
                res = anomaly.detect_series(pts2, kind="metric", sensitivity=sensitivity, name=f"{col} distinct per row") if len(pts2) >= 3 else None
            if res:
                findings += _series_findings(res, "distinct", col, tbl, tcol, gcol, grain, where, pts2)
        if "mean" in metrics and series_mode and role == "measure":
            pts3 = [(lb, metrics["mean"].get(lb)) for lb in order if metrics["mean"].get(lb) is not None]
            if len(pts3) >= 3:
                res = anomaly.detect_series(pts3, kind="metric", sensitivity=sensitivity, name=f"{col} mean")
                findings += _series_findings(res, "metric", col, tbl, tcol, gcol, grain, where, pts3)
    # categorical drift
    for col, series in categories.items():
        if len(series) < 2:
            continue
        res = anomaly.detect_categorical(series, sensitivity=sensitivity, name=col)
        for a in res["anomalies"]:
            findings.append({"kind": "category", "column": col, "period": a["label"], "severity": a["severity"], "score": a["psi"],
                             "what": f"{col}: distribution shift in {a['label']} (PSI {a['psi']}, {a['level']})" + (f"; new: {', '.join(a['new_categories'][:3])}" if a["new_categories"] else "")
                                     + (f"; vanished: {', '.join(a['vanished_categories'][:3])}" if a["vanished_categories"] else ""),
                             "evidence": {"psi": a["psi"], "js_distance": a["js_distance"], "movers": a["movers"], "new_categories": a["new_categories"], "vanished_categories": a["vanished_categories"]},
                             "methods": a["methods"], "calendar": a["calendar"], "hints": anomaly.business_hints("category", col, a),
                             "drilldown_sql": _drill(tbl, tcol, gcol, grain, a["label"], f"{_q(col)}, COUNT(*) AS n_rows", f"GROUP BY {_q(col)} ORDER BY 2 DESC"),
                             "latest": a["label"] == order[-1] if order else False})
    # static-snapshot rules (always; cheap)
    findings += _snapshot_rules(struct, cols, health, rows_per_period, order, tbl)

    findings = _consolidate(findings)
    # rank: severity, then latest-period first, then score
    sev_rank = {"critical": 4, "high": 3, "medium": 2, "possible": 1, "info": 0}
    findings.sort(key=lambda f: (-sev_rank.get(f["severity"], 0), -int(bool(f.get("latest"))), -(f.get("score") or 0)))
    for i, f in enumerate(findings, start=1):
        f["id"] = f"F{i}"

    # ---- datasets -------------------------------------------------------------------------------
    stored: Dict[str, Any] = {}
    if store:
        try:
            if volume:
                stored["volume"] = datasets.from_rows(user_id, conversation_id, f"{base}_volume", ["PERIOD", "N_ROWS"], [[lb, n] for lb, n in volume],
                                                      purpose=f"rows per {grain if series_mode else gcol} for {struct['table']}", source="profile_table")["name"]
            hrows = []
            for col, metrics in health.items():
                for metric, vals in metrics.items():
                    for lb in order:
                        v = vals.get(lb)
                        if v is None:
                            continue
                        n = rows_per_period.get(lb) or 0
                        hrows.append([lb, col, metric, v, (round(v / n * 100, 4) if metric in ("null", "zero", "sentinel", "negative") and n else None), n])
            if hrows:
                stored["health"] = datasets.from_rows(user_id, conversation_id, f"{base}_health", ["PERIOD", "COLUMN_NAME", "METRIC", "VALUE", "RATE_PCT", "N_ROWS"], hrows,
                                                      purpose=f"column health per {grain if series_mode else 'group'} for {struct['table']} (long format)", source="profile_table")["name"]
            crows = []
            for col, series in categories.items():
                for lb, dist in series:
                    tot = sum(dist.values()) or 1
                    for cat, n in dist.items():
                        crows.append([lb, col, cat, n, round(n / tot * 100, 3)])
            if crows:
                stored["categories"] = datasets.from_rows(user_id, conversation_id, f"{base}_categories", ["PERIOD", "COLUMN_NAME", "CATEGORY", "N_ROWS", "SHARE_PCT"], crows,
                                                          purpose=f"category mix per {grain if series_mode else 'group'} for {struct['table']}", source="profile_table")["name"]
        except Exception as exc:  # noqa: BLE001
            notes.append(f"datasets not stored: {str(exc)[:160]}")

    # ---- extra charts -------------------------------------------------------------------------
    heat = _null_heatmap(tname, health, rows_per_period, order)
    if heat:
        charts.append(heat)
    top_cat = next((f for f in findings if f["kind"] == "category"), None)
    if top_cat and top_cat["column"] in categories:
        charts.append(_category_chart(tname, top_cat["column"], categories[top_cat["column"]]))

    elapsed = (dt.datetime.now() - t0).total_seconds()
    latest_label = order[-1] if order else None
    summary = {
        "table": struct["table"], "axis": axis_desc, "grain": grain if series_mode else None, "window": {"from": str(start), "to": str(newest)} if start else None,
        "periods": len(order), "rows_in_window": int(sum(rows_per_period.get(lb, 0) for lb in order)), "columns_profiled": len(cols),
        "categorical_columns": list(categories), "queries_run": queries, "elapsed_sec": round(elapsed, 1),
        "partitioning": {k: v for k, v in struct["partitioning"].items() if k != "partitions"} | ({"partitions_with_stats": len(part_volume)} if part_volume else {}),
        "table_rows_stats": struct.get("num_rows_stats"), "stats_as_of": struct.get("stats_as_of"),
        "latest_period": latest_label, "latest_rows": rows_per_period.get(latest_label) if latest_label else None,
        "volume_trend": (vol_res or {}).get("trend"), "volume_seasonality": (vol_res or {}).get("seasonality"), "volume_change_points": (vol_res or {}).get("change_points", [])[:5],
        "volume_gaps": (vol_res or {}).get("gaps", [])[:15], "methods": (vol_res or {}).get("methods", []), "assumptions": (vol_res or {}).get("assumptions", []) + notes,
    }
    counts = {s: sum(1 for f in findings if f["severity"] == s) for s in ("critical", "high", "medium", "possible", "info")}
    return {"summary": summary, "finding_counts": counts, "findings": findings[:60], "datasets": stored, "charts": charts,
            "partition_volume": part_volume[-60:], "columns": [{"name": c["name"], "type": c["type"], "role": c["role"]} for c in cols],
            "usage": "Findings are statistical leads, not verdicts: check each against the calendar, the load schedule, the documents and a drill-down "
                     "query (drilldown_sql) before calling it a defect. render_chart(charts[i]) draws the visuals; analyze() works on the datasets; "
                     "detect_anomalies() applies the same statistics to any dataset series."}


def _parse_window(window: str, grain: str) -> int:
    default = {"day": 90, "week": 52, "month": 36}[grain]
    if not window:
        return default
    m = re.match(r"\s*(\d+)\s*([dwmy]?)", str(window).lower())
    if not m:
        return default
    n, unit = int(m.group(1)), m.group(2) or {"day": "d", "week": "w", "month": "m"}[grain]
    days = n * {"d": 1, "w": 7, "m": 30, "y": 365}[unit]
    per = {"day": 1, "week": 7, "month": 30}[grain]
    return max(3, min(MAX_PERIODS, round(days / per)))


def _label(v: Any, grain: str) -> str:
    d = _d(v)
    if not d:
        return str(v)
    return d.isoformat() if grain in ("day", "week") else d.strftime("%Y-%m")


def _drill(tbl: str, tcol: Optional[Dict[str, Any]], gcol: Optional[str], grain: str, label: str, select: str, tail: str = "") -> str:
    if tcol:
        d = _d(label if grain != "month" else label + "-01")
        if d:
            end = d + dt.timedelta(days=1) if grain == "day" else d + dt.timedelta(days=7) if grain == "week" else (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
            return f"SELECT {select} FROM {tbl} WHERE {_window_pred(tcol['name'], tcol['type'], d, end)} {tail}".strip()
    if gcol:
        return f"SELECT {select} FROM {tbl} WHERE {_q(gcol)} = '{str(label).replace(chr(39), chr(39) * 2)}' {tail}".strip()
    return f"SELECT {select} FROM {tbl} {tail}".strip()


def _series_findings(res: Dict[str, Any], kind: str, col: Optional[str], tbl: str, tcol: Optional[Dict[str, Any]], gcol: Optional[str], grain: str,
                     where: str, pts: Sequence[Tuple[Any, ...]], metric: str = "") -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    labels = [p[0] for p in pts]
    last = labels[-1] if labels else None
    unit = "rows" if kind == "volume" else ("%" if kind.endswith("_rate") else "")
    for a in res.get("anomalies", []):
        if kind in ("metric", "distinct") and a.get("deviation_pct") is not None and abs(a["deviation_pct"]) < 5:
            continue
        if kind.endswith("_rate"):
            what = f"{col}: {metric} rate {a.get('rate_pct')}% in {a['label']} vs baseline {a.get('baseline_pct')}% ({a['direction']})"
            value, expected = a.get("rate_pct"), a.get("baseline_pct")
        elif kind == "volume":
            what = f"rows in {a['label']}: {int(a['value']):,} vs expected {int(a['expected']) if a.get('expected') is not None else '?':,} ({a.get('deviation_pct')}%)" if a.get("expected") is not None else f"rows in {a['label']}: {int(a['value']):,} ({a['direction']})"
            value, expected = a["value"], a.get("expected")
        else:
            what = f"{col} {kind}: {a['value']} in {a['label']} vs expected {a.get('expected')} ({a.get('deviation_pct')}%)"
            value, expected = a["value"], a.get("expected")
        sel = "COUNT(*) AS n_rows" if kind == "volume" else (f"COUNT(*) AS n_rows, SUM(CASE WHEN {_q(col)} IS NULL THEN 1 ELSE 0 END) AS nulls" if kind == "null_rate" else "*")
        tail = "" if kind in ("volume", "null_rate") else "FETCH FIRST 50 ROWS ONLY"
        if kind == "zero_rate":
            sel, tail = "*", f"AND {_q(col)} = 0 FETCH FIRST 50 ROWS ONLY"
        out.append({"kind": kind, "column": col, "period": a["label"], "severity": a["severity"], "score": a["score"], "what": what,
                    "evidence": {"value": value, "expected": expected, "lower": a.get("lower"), "upper": a.get("upper"), "deviation_pct": a.get("deviation_pct"),
                                 "unit": unit, "rows": a.get("rows"), "wilson_95": a.get("wilson_95")},
                    "methods": a["methods"], "calendar": a.get("calendar", []), "note": a.get("note"), "tier": res.get("tier"),
                    "hints": anomaly.business_hints(kind, col, a), "drilldown_sql": _drill(tbl, tcol, gcol, grain, a["label"], sel, tail), "latest": a["label"] == last})
    for cp in res.get("change_points", []):
        if cp.get("method") != "binary_segmentation":
            continue
        name = "volume" if kind == "volume" else f"{col} {metric or kind}"
        out.append({"kind": "change_point", "column": col, "period": cp["label"], "severity": "high" if abs(cp.get("change_pct") or 0) >= 30 else "medium", "score": abs(cp.get("change_pct") or 0),
                    "what": f"{name}: level shift from {cp['label']} ({cp.get('before_mean')} -> {cp.get('after_mean')}, {cp.get('change_pct')}%)",
                    "evidence": {"before_mean": cp.get("before_mean"), "after_mean": cp.get("after_mean"), "change_pct": cp.get("change_pct")},
                    "methods": [cp["method"]] + [c["method"] for c in res.get("change_points", []) if c.get("method") != "binary_segmentation" and abs(c["index"] - cp["index"]) <= 3],
                    "calendar": anomaly.calendar_notes(cp["label"]), "hints": anomaly.business_hints("change_point", col, cp),
                    "drilldown_sql": _drill(tbl, tcol, gcol, grain, cp["label"], "COUNT(*) AS n_rows"), "latest": False})
    tr = res.get("trend") or {}
    if tr.get("direction") in ("rising", "falling") and abs(tr.get("overall_change_pct") or 0) >= 20 and kind in ("volume", "null_rate", "zero_rate", "sentinel_rate", "distinct"):
        name = "volume" if kind == "volume" else f"{col} {metric or kind}"
        out.append({"kind": "trend", "column": col, "period": f"{labels[0]} .. {last}", "severity": "info", "score": abs(tr.get("overall_change_pct") or 0),
                    "what": f"{name} is {tr['direction']}: {tr.get('overall_change_pct')}% from the first quarter of the window to the last (Mann-Kendall p={tr.get('p_value')})",
                    "evidence": tr, "methods": [tr.get("method")], "calendar": [], "hints": [], "drilldown_sql": "", "latest": False})
    gaps = res.get("gaps") or []
    if kind == "volume" and gaps:
        out.append({"kind": "gap", "column": None, "period": ", ".join(gaps[:6]) + (" …" if len(gaps) > 6 else ""), "severity": "high" if any(not anomaly.calendar_notes(g) for g in gaps) else "medium",
                    "score": len(gaps), "what": f"{len(gaps)} {grain}(s) with no rows at all inside the window", "evidence": {"missing": gaps},
                    "methods": ["calendar"], "calendar": [n for g in gaps[:6] for n in anomaly.calendar_notes(g)], "hints": ["load did not run / failed for those dates", "weekend or holiday with no data by design"],
                    "drilldown_sql": "", "latest": False})
    return out


SEV_ORDER = ["info", "possible", "medium", "high", "critical"]


def _downgrade(f: Dict[str, Any], to: str, note: str) -> None:
    if SEV_ORDER.index(f["severity"]) > SEV_ORDER.index(to):
        f["severity"] = to
    f["note"] = (f.get("note") + "; " if f.get("note") else "") + note


def _consolidate(findings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Keep the list honest: a point right after a level shift is the new level; a column metric collapsing on a
    day the whole load collapsed is the volume problem, not a column problem; one angle per column and period."""
    vol_days = {f["period"] for f in findings if f["kind"] == "volume"}
    rate_keys = {(f["column"], f["period"]) for f in findings if f["kind"].endswith("_rate")}
    for f in findings:
        if f.get("note") and "after the level shift" in f["note"] and f["kind"] in ("metric", "distinct", "volume"):
            _downgrade(f, "medium", "likely the new level after the shift")
        if f["kind"] in ("metric", "distinct") and f["period"] in vol_days:
            _downgrade(f, "medium", "same period as the volume anomaly: probably a consequence of the partial load")
        if f["kind"] == "metric" and (f["column"], f["period"]) in rate_keys:
            _downgrade(f, "medium", "see the null/zero rate finding for the same column and period")
    # per (kind, column) keep the strongest few
    sev_rank = {"critical": 4, "high": 3, "medium": 2, "possible": 1, "info": 0}
    findings.sort(key=lambda f: (-sev_rank.get(f["severity"], 0), -int(bool(f.get("latest"))), -(f.get("score") or 0)))
    kept: List[Dict[str, Any]] = []
    per_key: Dict[Tuple[str, Optional[str]], int] = {}
    dropped: Dict[Tuple[str, Optional[str]], int] = {}
    for f in findings:
        k = (f["kind"], f.get("column"))
        cap = 6 if f["kind"] in ("volume", "category", "gap") else 4
        if per_key.get(k, 0) >= cap and f["severity"] not in ("critical",):
            dropped[k] = dropped.get(k, 0) + 1
            continue
        per_key[k] = per_key.get(k, 0) + 1
        kept.append(f)
    for (kind, col), n in dropped.items():
        for f in kept:
            if (f["kind"], f.get("column")) == (kind, col):
                f["more_like_this"] = n
                break
    return kept


def _snapshot_rules(struct: Dict[str, Any], cols: List[Dict[str, Any]], health: Dict[str, Dict[str, Dict[str, Optional[float]]]], rows_per_period: Dict[str, int],
                    order: List[str], tbl: str) -> List[Dict[str, Any]]:
    """Whole-window facts that are findings regardless of trend: always-null columns, constant columns, nullable keys."""
    out: List[Dict[str, Any]] = []
    total = sum(rows_per_period.get(lb, 0) for lb in order) or 0
    pk = {p.upper() for p in struct.get("primary_key") or []}
    for c in cols:
        m = health.get(c["name"], {})
        nulls = sum(v for v in (m.get("null") or {}).values() if v is not None)
        if total and nulls >= total:
            out.append({"kind": "always_null", "column": c["name"], "period": "window", "severity": "medium", "score": 100, "what": f"{c['name']} is NULL in every row of the window",
                        "evidence": {"rows": total}, "methods": ["rule"], "calendar": [], "hints": ["column never populated by the load (mapping gap) or populated later by another process"],
                        "drilldown_sql": "", "latest": False})
        elif c["name"].upper() in pk and nulls > 0:
            out.append({"kind": "key_nulls", "column": c["name"], "period": "window", "severity": "critical", "score": nulls, "what": f"primary-key column {c['name']} has {int(nulls):,} NULL(s)",
                        "evidence": {"nulls": nulls}, "methods": ["rule"], "calendar": [], "hints": ["constraint disabled or novalidate; duplicates likely"], "drilldown_sql": f"SELECT * FROM {tbl} WHERE {_q(c['name'])} IS NULL FETCH FIRST 50 ROWS ONLY", "latest": False})
        dists = [v for v in (m.get("distinct") or {}).values() if v is not None]
        if dists and max(dists) <= 1 and total > 1 and nulls < total:
            out.append({"kind": "constant", "column": c["name"], "period": "window", "severity": "possible", "score": 1, "what": f"{c['name']} has a single value across the window",
                        "evidence": {"distinct": 1}, "methods": ["rule"], "calendar": [], "hints": ["default value substituted for everything, or a column that is constant by design"],
                        "drilldown_sql": f"SELECT {_q(c['name'])}, COUNT(*) FROM {tbl} GROUP BY {_q(c['name'])}", "latest": False})
        sent = sum(v for v in (m.get("sentinel") or {}).values() if v is not None)
        if total and sent / total >= 0.2:
            out.append({"kind": "sentinel_share", "column": c["name"], "period": "window", "severity": "medium", "score": round(sent / total * 100, 1),
                        "what": f"{c['name']}: {sent / total * 100:.1f}% of rows carry a sentinel/unknown value", "evidence": {"sentinel_rows": sent, "rows": total},
                        "methods": ["rule"], "calendar": [], "hints": anomaly.business_hints("sentinel_rate", c["name"], {"direction": "high"}), "drilldown_sql": "", "latest": False})
    return out


# --------------------------------------------------------------------------- charts

def _volume_chart(tname: str, axis: Any, volume: List[Tuple[str, int]], res: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    labels = [lb for lb, _ in volume]
    spec: Dict[str, Any] = {"type": "line" if res and res.get("kind") == "count" and res.get("seasonality") is not None or len(labels) > 24 else "bar",
                            "title": f"{tname}: rows per {axis}", "labels": labels, "series": [{"name": "rows", "values": [n for _, n in volume]}], "x_label": str(axis), "y_label": "rows"}
    if res:
        band = res.get("band")
        if band and len(band.get("lower", [])) == len(labels):
            spec["band"] = {"lower": [None if v is None else max(0.0, v) for v in band["lower"]], "upper": band["upper"], "expected": band.get("expected"), "name": "expected range"}
        marks = [{"x": a["label"], "text": f"{a.get('deviation_pct')}%" if a.get("deviation_pct") is not None else a["severity"], "kind": "anomaly"}
                 for a in res.get("anomalies", []) if a["severity"] in ("critical", "high", "medium")][:12]
        marks += [{"x": c["label"], "text": "level shift", "kind": "change"} for c in res.get("change_points", []) if c.get("method") == "binary_segmentation"][:4]
        if marks:
            spec["marks"] = marks
        sea = res.get("seasonality")
        spec["note"] = (f"weekly pattern detected (strength {sea['strength']})" if sea and sea.get("period") == 7 else "") + \
                       (f"; {len(res.get('anomalies', []))} anomalies, {sum(1 for c in res.get('change_points', []) if c.get('method') == 'binary_segmentation')} level shift(s)")
    return spec


def _null_heatmap(tname: str, health: Dict[str, Dict[str, Dict[str, Optional[float]]]], rows_per_period: Dict[str, int], order: List[str]) -> Optional[Dict[str, Any]]:
    rows = []
    for col, metrics in health.items():
        nul = metrics.get("null") or {}
        vals = [(nul.get(lb) / rows_per_period[lb] * 100) if nul.get(lb) is not None and rows_per_period.get(lb) else None for lb in order]
        if any(v for v in vals if v):
            rows.append((col, [None if v is None else round(v, 2) for v in vals], max(v for v in vals if v is not None)))
    if not rows or len(order) < 2:
        return None
    rows.sort(key=lambda r: -r[2])
    rows = rows[:25]
    labels = order if len(order) <= 60 else order[-60:]
    off = len(order) - len(labels)
    return {"type": "heatmap", "title": f"{tname}: null % by column and period", "labels": labels, "y_labels": [r[0] for r in rows],
            "series": [{"name": "null %", "values": [r[1][off:] for r in rows]}], "note": "columns with any nulls in the window, highest first"}


def _category_chart(tname: str, col: str, series: List[Tuple[str, Dict[str, float]]]) -> Dict[str, Any]:
    cats: Dict[str, float] = {}
    for _, d in series:
        for k, v in d.items():
            cats[k] = cats.get(k, 0) + v
    top = [k for k, _ in sorted(cats.items(), key=lambda kv: -kv[1])][:8]
    labels = [lb for lb, _ in series][-60:]
    tail = series[-60:]
    return {"type": "stacked_bar", "title": f"{tname}: {col} mix per period", "labels": labels,
            "series": [{"name": k, "values": [round(d.get(k, 0) / (sum(d.values()) or 1) * 100, 2) for _, d in tail]} for k in top],
            "y_label": "% of rows", "note": "share of rows per category; a new colour appearing or one vanishing is the thing to explain"}


# --------------------------------------------------------------------------- datasets as input

def detect_on_dataset(user_id: int, conversation_id: int, name: str, value_column: str, time_column: str = "", group_column: str = "",
                      kind: str = "auto", sensitivity: str = "medium", seasonality: Any = "auto", denominator_column: str = "") -> Dict[str, Any]:
    """Run the series statistics on a stored dataset (extract / analyze / profile output), optionally per group."""
    import duckdb
    try:
        from .datasets import _ensure_cwd
        _ensure_cwd()
    except Exception:  # noqa: BLE001
        pass
    meta = datasets.get_meta(user_id, conversation_id, name)
    if not meta:
        return {"error": f"No dataset named {name!r} in this conversation"}
    pq_path, _ = datasets._paths(user_id, conversation_id, meta["name"])
    cols = {c.upper(): c for c in meta["columns"]}
    for c in (value_column, time_column, group_column, denominator_column):
        if c and c.upper() not in cols:
            return {"error": f"Column {c} is not in dataset {name} (columns: {', '.join(meta['columns'])})"}
    v = cols[value_column.upper()]
    t = cols[time_column.upper()] if time_column else None
    g = cols[group_column.upper()] if group_column else None
    dnm = cols[denominator_column.upper()] if denominator_column else None
    con = duckdb.connect(database=":memory:")
    try:
        con.execute("CREATE TABLE t AS SELECT * FROM read_parquet(?)", [str(pq_path)])
        qt = ('"' + t + '"') if t else "rn"
        sel = [('"' + t + '"') if t else "row_number() OVER () AS rn", '"' + v + '"'] + (['"' + g + '"'] if g else []) + (['"' + dnm + '"'] if dnm else [])
        order = "ORDER BY " + (('"' + g + '", ') if g else "") + qt
        data = con.execute("SELECT " + ", ".join(sel) + " FROM t " + order + " LIMIT 20000").fetchall()
    finally:
        con.close()
    groups: Dict[str, List[Tuple[Any, ...]]] = {}
    for r in data:
        key = str(r[2]) if g else "all"
        groups.setdefault(key, []).append(r)
    out: Dict[str, Any] = {"dataset": name, "value_column": v, "time_column": t, "group_column": g, "groups": {}}
    for key, rws in list(groups.items())[:50]:
        labels = [str(r[0]) if t else str(i + 1) for i, r in enumerate(rws)]
        if dnm:
            pts = [(lb, r[1], r[3 if g else 2]) for lb, r in zip(labels, rws)]
            res = anomaly.detect_rate(pts, sensitivity=sensitivity, name=f"{v}/{dnm}")
        else:
            pts2 = [(lb, r[1]) for lb, r in zip(labels, rws)]
            res = anomaly.detect_series(pts2, kind=kind, sensitivity=sensitivity, seasonality=seasonality, name=v) if t else \
                anomaly.detect_cross_section(pts2, sensitivity=sensitivity, name=v)
        res["hints"] = {a["label"]: anomaly.business_hints("metric", v, a) for a in res["anomalies"][:10]}
        chart = {"type": "line" if t else "bar", "title": f"{v}" + (f" ({key})" if g else "") + (f" by {t}" if t else " by row"), "labels": labels,
                 "series": [{"name": v, "values": [None if r[1] is None else float(r[1]) for r in rws]}]}
        if res.get("band") and len(res["band"].get("lower", [])) == len(labels):
            chart["band"] = {"lower": res["band"]["lower"], "upper": res["band"]["upper"], "expected": res["band"].get("expected"), "name": "expected range"}
        marks = [{"x": a["label"], "text": f"{a.get('deviation_pct')}%" if a.get("deviation_pct") is not None else a["severity"], "kind": "anomaly"} for a in res["anomalies"][:12]]
        marks += [{"x": c["label"], "text": "level shift", "kind": "change"} for c in res.get("change_points", []) if c.get("method") == "binary_segmentation"][:4]
        if marks:
            chart["marks"] = marks
        res["chart"] = chart
        out["groups"][key] = res
    out["usage"] = "each group has anomalies (with expected value, band, methods, severity, calendar notes), change_points, trend, assumptions and a chart spec for render_chart"
    return out
