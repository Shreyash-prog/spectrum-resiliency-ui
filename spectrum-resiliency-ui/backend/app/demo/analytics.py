"""
Demo-mode (COX_EH_DEMO=1) canned data for the analytics + AI-reliability
endpoints: /dq-trending/*, /load-trending/*, /audit-insights/*,
/ai-reliability/* (discover, scenarios, runs, exec-sql) and /dq-sample/*.

Every function returns exactly the response shape of the real endpoint
(see the contract section of the audit notes). Data imitates the Charter /
Spectrum ETL tables the framework loads (CHARTER.LABOR_SNAPSHOT_INT,
CHARTER.ERR_ACCOUNT, ...). Values are deterministic: each number is drawn
from a ``random.Random`` seeded by (table, day), so a given calendar day
always shows the same figures. Set COX_EH_DEMO_TODAY=YYYY-MM-DD to pin
"today" (tests, screenshots).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import zlib
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

# --------------------------------------------------------------------------- clock / rng


def _today() -> date:
    pinned = os.environ.get("COX_EH_DEMO_TODAY", "").strip()
    if pinned:
        try:
            return datetime.strptime(pinned, "%Y-%m-%d").date()
        except ValueError:
            pass
    return date.today()


def _now() -> datetime:
    t = _today()
    # mid-morning, so "today" is a visibly partial day
    return datetime(t.year, t.month, t.day, 10, 37, 0)


def _rng(*parts: Any) -> random.Random:
    return random.Random(zlib.crc32("|".join(str(p) for p in parts).encode()))


def _u(s: Optional[str]) -> str:
    return (s or "").strip().upper()


# --------------------------------------------------------------------------- catalog

_ERR_TABLES: Dict[str, Dict[str, Any]] = {
    "CHARTER.ERR_LABOR_SNAPSHOT_INT": {
        "target": "CHARTER.LABOR_SNAPSHOT_INT", "date_column": "SNAPSHOT_DT",
        "partition_key": "SNAPSHOT_DT", "base_total": 182_000, "base_err": 260,
        "codes": [("NN_SITE_KEY", 0.46), ("DUP_SNAPSHOTDT_EMPKEY", 0.31),
                  ("NN_EMP_KEY", 0.13), ("DV_EMP_STATUS_CD", 0.10)],
        "spikes": {6: 9.0, 19: 4.0},
        # a fix went in 8 days ago: a sustained fall (SPC rule 4, EWMA, robust z)
        "shift": {"from": 8, "factor": 0.3},
    },
    "CHARTER.ERR_ACCOUNT": {
        "target": "CHARTER.ACCOUNT", "date_column": "LOAD_DT",
        "partition_key": "LOAD_DT", "base_total": 1_240_000, "base_err": 1_900,
        "codes": [("NN_ACCOUNT_NBR", 0.38), ("DUP_ACCOUNT_NBR", 0.27),
                  ("DV_ACCOUNT_STATUS_CD", 0.21), ("NN_BILLING_SYSTEM_CD", 0.14)],
        "spikes": {3: 6.5, 11: 31.0},
        # two near-empty days (feed outage) and a week-long climb (trend rule)
        "dips": {18: 0.05, 19: 0.04},
        "ramp": {"start": 27, "len": 7, "step": 0.22},
    },
    "CHARTER.ERR_CONTACT_DICTIONARY": {
        "target": "CHARTER.CONTACT_DICTIONARY", "date_column": "ERR_CREATED_DTTM",
        "partition_key": "INSERT_DT", "base_total": 64_000, "base_err": 40,
        "codes": [("NN_CONTACT_ID", 0.55), ("DV_LANGUAGE_CD", 0.45)],
        "spikes": {14: 12.0},
        # errors climbing every day for the last 8 days, today included
        "ramp": {"start": 7, "len": 8, "step": 0.16},
    },
    "DODS.ERR_WORK_ORDER_FACT": {
        "target": "DODS.WORK_ORDER_FACT", "date_column": "INSERT_DT",
        "partition_key": "INSERT_DT", "base_total": 410_000, "base_err": 85,
        "codes": [("NN_WORK_ORDER_NBR", 0.6), ("DUP_WORK_ORDER_NBR", 0.4)],
        "spikes": {},
        # a new, higher normal from 12 days ago, with one clean day
        "dips": {5: 0.0},
        "shift": {"from": 12, "factor": 1.8},
    },
}

_TARGETS: Dict[str, Dict[str, Any]] = {
    "CHARTER.LABOR_SNAPSHOT_INT": {"date_column": "SNAPSHOT_DT", "base": 182_000,
                                   "weekend": 0.55, "spikes": {6: 4.8, 19: 0.18}},
    "CHARTER.ACCOUNT": {"date_column": "LOAD_DT", "base": 1_240_000,
                        "weekend": 0.8, "spikes": {11: 2.6}},
    "CHARTER.CONTACT_DICTIONARY": {"date_column": "INSERT_DT", "base": 64_000,
                                   "weekend": 0.4, "spikes": {14: 0.0}},
    "CHARTER.SV_BULK_DASHBOARD": {"date_column": "LAST_UPD_DTTM", "base": 23_500,
                                  "weekend": 0.95, "spikes": {}},
    "DODS.WORK_ORDER_FACT": {"date_column": "INSERT_DT", "base": 410_000,
                             "weekend": 0.6, "spikes": {2: 0.35}},
}

_COLUMNS: Dict[str, List[tuple]] = {
    # name, data_type, nullable, length, precision, scale
    "LABOR_SNAPSHOT_INT": [
        ("SNAPSHOT_DT", "DATE", False, 7, None, None),
        ("EMP_KEY", "NUMBER", False, 22, 18, 0),
        ("SITE_KEY", "NUMBER", True, 22, 18, 0),
        ("EMP_STATUS_CD", "VARCHAR2", True, 10, None, None),
        ("DEPT_NM", "VARCHAR2", True, 100, None, None),
        ("JOB_TITLE_NM", "VARCHAR2", True, 120, None, None),
        ("HOURLY_RATE_AMT", "NUMBER", True, 22, 10, 2),
        ("HOURS_WORKED_QTY", "NUMBER", True, 22, 6, 2),
        ("OVERTIME_HOURS_QTY", "NUMBER", True, 22, 6, 2),
        ("LOAD_DT", "DATE", True, 7, None, None),
        ("INSERT_DT", "DATE", True, 7, None, None),
    ],
    "ACCOUNT": [
        ("LOAD_DT", "DATE", False, 7, None, None),
        ("ACCOUNT_NBR", "VARCHAR2", False, 30, None, None),
        ("BILLING_SYSTEM_CD", "VARCHAR2", True, 10, None, None),
        ("ACCOUNT_STATUS_CD", "VARCHAR2", True, 2, None, None),
        ("MONTHLY_RECURRING_AMT", "NUMBER", True, 22, 12, 2),
        ("BALANCE_AMT", "NUMBER", True, 22, 12, 2),
        ("CONNECT_DT", "DATE", True, 7, None, None),
        ("INSERT_DT", "DATE", True, 7, None, None),
    ],
}
_COMMENTS = {
    "SNAPSHOT_DT": "Business date of the labor snapshot (one row per employee per day)",
    "EMP_KEY": "Surrogate key of the employee (EMPLOYEE_DIM)",
    "SITE_KEY": "Work site surrogate key; must resolve to SITE_DIM",
    "EMP_STATUS_CD": "Employment status: A=Active, L=Leave, T=Terminated",
    "HOURLY_RATE_AMT": "Base hourly rate in USD, must be > 0 for hourly staff",
    "HOURS_WORKED_QTY": "Hours worked on SNAPSHOT_DT, 0-24",
}


def _cols_for(table: str) -> List[tuple]:
    t = _u(table)
    if t in _COLUMNS:
        return _COLUMNS[t]
    if t.startswith("ERR_") and t[4:] in _COLUMNS:
        base = _COLUMNS[t[4:]]
        return base + [("ERROR_CODE", "CLOB", True, 4000, None, None),
                       ("ERROR_MSG", "CLOB", True, 4000, None, None),
                       ("WORKFLOW_NM", "VARCHAR2", True, 200, None, None),
                       ("RUN_ID", "NUMBER", True, 22, None, None),
                       ("ERR_CREATED_DTTM", "TIMESTAMP(6)", True, 11, None, None)]
    return _COLUMNS["LABOR_SNAPSHOT_INT"]


def _err_meta(schema: str, table: str) -> Dict[str, Any]:
    key = f"{_u(schema)}.{_u(table)}"
    return _ERR_TABLES.get(key) or _ERR_TABLES["CHARTER.ERR_LABOR_SNAPSHOT_INT"]


def _days(n: int) -> List[date]:
    end = _today()
    return [end - timedelta(days=n - 1 - i) for i in range(n)]


def _spike(spikes: Dict[int, float], d: date) -> float:
    """Spikes are defined as 'N days ago'."""
    return spikes.get((_today() - d).days, 1.0)


# =========================================================================== DQ trending

def dq_err_tables(schema: Optional[str] = None) -> List[Dict[str, Any]]:
    out = []
    for fq in sorted(_ERR_TABLES):
        s, t = fq.split(".")
        if schema and _u(schema) != s:
            continue
        out.append({"schema": s, "table": t, "fqdn": fq})
    return out


def _err_count(meta: Dict[str, Any], key: str, d: date) -> int:
    """Weekday/weekend rhythm + noise, with the table's seeded spikes, dips,
    ramp (steady climb) and level shift so every trend method has something
    to find."""
    r = _rng(key, d.isoformat(), "err")
    ago = (_today() - d).days
    ramp = meta.get("ramp")
    if ramp and 0 <= ramp["start"] - ago < ramp["len"]:
        i = ramp["start"] - ago
        return int(meta["base_err"] * (1 + ramp["step"] * i) * r.uniform(0.97, 1.03))
    base = meta["base_err"] * (0.55 if d.weekday() >= 5 else 1.0)
    special = _spike(meta["spikes"], d) * _spike(meta.get("dips") or {}, d)
    v = base * r.uniform(0.8, 1.2) * special
    shift = meta.get("shift")
    if shift and ago <= shift["from"]:
        v *= shift["factor"]
    if special == 1.0 and r.random() < 0.03:
        v = 0
    return int(v)


def _src_total(meta: Dict[str, Any], key: str, d: date) -> int:
    r = _rng(key, d.isoformat(), "tot")
    base = meta["base_total"] * (0.6 if d.weekday() >= 5 else 1.0)
    return int(base * r.uniform(0.92, 1.08))


def dq_describe(schema: str, table: str) -> Dict[str, Any]:
    meta = _err_meta(schema, table)
    key = f"{_u(schema)}.{_u(table)}"
    total = sum(_err_count(meta, key, d) for d in _days(400))
    date_cols = [c[0] for c in _cols_for(table) if c[1] == "DATE" or c[1].startswith("TIMESTAMP")]
    if "ERR_CREATED_DTTM" not in date_cols:
        date_cols.append("ERR_CREATED_DTTM")
    return {
        "schema": _u(schema), "table": _u(table),
        "source_table": meta["target"],
        "date_column": meta["date_column"],
        "group_column": "ERROR_CODE",
        "total_errors": total,
        "total_errors_is_estimate": True,
        "partition_key": meta["partition_key"],
        "date_columns": date_cols,
    }


def _code_split(meta: Dict[str, Any], key: str, d: date, n: int) -> Dict[str, int]:
    """Distribute n error rows over codes (spike days skew to one code)."""
    r = _rng(key, d.isoformat(), "codes")
    weights = [w for _, w in meta["codes"]]
    if _spike(meta["spikes"], d) > 1.5:
        weights = [w * (6 if i == 1 % len(weights) else 1) for i, w in enumerate(weights)]
    tot = sum(weights)
    out: Dict[str, int] = {}
    left = n
    for i, (code, _) in enumerate(meta["codes"]):
        share = n * weights[i] / tot * r.uniform(0.85, 1.15)
        c = left if i == len(meta["codes"]) - 1 else min(left, int(share))
        out[code] = max(0, c)
        left -= out[code]
    return out


def _dq_day(meta: Dict[str, Any], key: str, d: date,
            error_code: Optional[str] = None) -> tuple:
    """(errors, total, {code_string: rows}) for one day."""
    errors = _err_count(meta, key, d)
    split = _code_split(meta, key, d, errors)
    code_rows: Dict[str, int] = {}
    # ~12% of err rows carry two codes ("A|B"), as the framework concatenates
    multi = int(errors * 0.12)
    codes = list(split)
    if multi and len(codes) >= 2:
        code_rows[f"{codes[0]}|{codes[1]}"] = multi
        split[codes[0]] = max(0, split[codes[0]] - multi)
    for c, n in split.items():
        code_rows[c] = code_rows.get(c, 0) + n
    if error_code:
        errors = split.get(_u(error_code), 0) + (multi if _u(error_code) in codes[:2] else 0)
    return errors, _src_total(meta, key, d), code_rows


def dq_series(schema: str, table: str, days: int = 30,
              error_code: Optional[str] = None,
              date_column: Optional[str] = None,
              method: Optional[str] = None, metric: Optional[str] = None,
              k: Optional[float] = None, baseline_days: Optional[int] = None,
              pct: Optional[float] = None, compare: Optional[str] = None,
              lam: Optional[float] = None, alert_pct: Optional[float] = None) -> Dict[str, Any]:
    from ..services.dq_trending import (_insights, alert_threshold, analyze_trend, classify_days,
                                        merge_analysis_into_series, split_code_counts,
                                        validate_trend_params)
    tparams = validate_trend_params(method, metric, k, baseline_days, pct, compare, lam)
    meta = _err_meta(schema, table)
    key = f"{_u(schema)}.{_u(table)}"
    days = max(1, min(int(days or 30), 365))
    window = _days(days)
    series: List[Dict[str, Any]] = []
    code_rows: Dict[str, int] = {}
    for d in window:
        errors, total, rows = _dq_day(meta, key, d, error_code)
        for c, n in rows.items():
            code_rows[c] = code_rows.get(c, 0) + n
        series.append({"day": d.isoformat(), "errors": errors, "total": total,
                       "loaded": max(0, total - errors), "is_outlier": False})
    history: List[Dict[str, Any]] = []
    for i in range(tparams["baseline_days"], 0, -1):
        d = window[0] - timedelta(days=i)
        errors, total, _ = _dq_day(meta, key, d, error_code)
        history.append({"day": d.isoformat(), "errors": errors, "total": total})
    counts = [s["errors"] for s in series]
    avg = sum(counts) / len(counts)
    sd = (sum((x - avg) ** 2 for x in counts) / len(counts)) ** 0.5
    thr = avg + 2 * sd
    for s in series:
        s["is_outlier"] = bool(sd > 0 and s["errors"] > thr)
    threshold_pct, threshold_source = alert_threshold(alert_pct)
    h, w, c = classify_days(series, threshold_pct)
    out = {
        "schema": _u(schema), "table": _u(table),
        "source_table": meta["target"],
        "date_column": _u(date_column) or meta["date_column"],
        "source_date_column": meta["partition_key"],
        "group_column": "ERROR_CODE",
        "window_start": window[0].isoformat(), "window_end": window[-1].isoformat(),
        "stats": {
            "avg_errors": round(avg, 2), "stddev": round(sd, 2),
            "outlier_threshold": round(thr, 2), "total_errors": sum(counts),
            "outlier_days": sum(1 for s in series if s["is_outlier"]),
            "healthy_days": h, "warning_days": w, "critical_days": c,
            "current_status": series[-1]["status"],
            "threshold_pct": threshold_pct,
            "threshold_source": threshold_source,
        },
        "series": series,
        "insights": _insights(series, threshold_pct, h, w, c),
        "error_code_stats": split_code_counts(sorted(code_rows.items(), key=lambda kv: -kv[1])),
    }
    out["analysis"] = analyze_trend(series, history, **tparams)
    merge_analysis_into_series(series, out["analysis"])
    return out


def dq_error_codes(schema: str, table: str) -> List[Dict[str, Any]]:
    stats = dq_series(schema, table, days=90)["error_code_stats"]
    return [{"code": s["code"], "count": s["count"]} for s in stats]


def dq_sample_rows(schema: str, table: str, day: str, limit: int = 100) -> Dict[str, Any]:
    meta = _err_meta(schema, table)
    cols = [c[0] for c in _cols_for(table)]
    r = _rng(schema, table, day, "sample")
    try:
        d = datetime.strptime(day, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ValueError("day must be YYYY-MM-DD")
    n = min(int(limit or 100), _err_count(meta, f"{_u(schema)}.{_u(table)}", d), 200)
    codes = [c for c, _ in meta["codes"]]
    items = []
    for i in range(n):
        row = _fake_row(_cols_for(table), r, d, i)
        code = r.choice(codes)
        if r.random() < 0.12:
            code = f"{code}|{r.choice(codes)}"
        row["ERROR_CODE"] = code
        row["ERROR_MSG"] = "|".join(_ERR_MSG.get(c, f"{c} check failed") for c in code.split("|"))
        row["WORKFLOW_NM"] = "WF_CHARTER_CDM_LABOR_INC"
        row["RUN_ID"] = 880_000 + d.toordinal() % 10_000
        row["ERR_CREATED_DTTM"] = datetime(d.year, d.month, d.day, 6, 12, r.randint(0, 59)).isoformat()
        items.append({k: row.get(k) for k in cols})
    return {"schema": _u(schema), "table": _u(table), "day": day,
            "row_count": len(items), "columns": cols, "items": items}


_ERR_MSG = {
    "NN_SITE_KEY": "SITE_KEY must not be null",
    "DUP_SNAPSHOTDT_EMPKEY": "Duplicate SNAPSHOT_DT + EMP_KEY",
    "NN_EMP_KEY": "EMP_KEY must not be null",
    "DV_EMP_STATUS_CD": "EMP_STATUS_CD must be one of (A, L, T)",
    "NN_ACCOUNT_NBR": "ACCOUNT_NBR must not be null",
    "DUP_ACCOUNT_NBR": "Duplicate ACCOUNT_NBR for LOAD_DT",
    "DV_ACCOUNT_STATUS_CD": "ACCOUNT_STATUS_CD must be one of (A, D, P, S)",
    "NN_BILLING_SYSTEM_CD": "BILLING_SYSTEM_CD must not be null",
}


def _fake_row(cols: List[tuple], r: random.Random, d: date, i: int) -> Dict[str, Any]:
    row: Dict[str, Any] = {}
    for name, dtype, _nullable, _ln, _p, scale in cols:
        if dtype == "DATE" or dtype.startswith("TIMESTAMP"):
            row[name] = datetime(d.year, d.month, d.day).isoformat()
        elif name.endswith("_KEY"):
            row[name] = None if (name == "SITE_KEY" and r.random() < 0.3) else r.randint(10_000, 9_999_999)
        elif name.endswith("_NBR"):
            row[name] = f"8{r.randint(10**11, 10**12 - 1)}"
        elif name.endswith(("_AMT",)):
            row[name] = round(r.uniform(12, 240), 2)
        elif name.endswith(("_QTY",)):
            row[name] = round(r.choice([0, 4, 6.5, 8, 8, 8, 10, 12]), 2)
        elif name == "EMP_STATUS_CD":
            row[name] = r.choice(["A", "A", "A", "A", "L", "T", "X"])
        elif name == "ACCOUNT_STATUS_CD":
            row[name] = r.choice(["A", "A", "A", "D", "P", "S"])
        elif name == "BILLING_SYSTEM_CD":
            row[name] = r.choice(["CSG", "ICOMS", "SPC", None])
        elif name == "DEPT_NM":
            row[name] = r.choice(["Field Operations", "Customer Care", "Network Engineering", "Retail"])
        elif name == "JOB_TITLE_NM":
            row[name] = r.choice(["Field Technician II", "Care Agent", "Supervisor", "Retail Associate"])
        elif dtype == "NUMBER":
            row[name] = r.randint(0, 1000)
        else:
            row[name] = f"VAL_{i}"
    return row


def dq_rules(schema: str, table: str) -> Dict[str, Any]:
    meta = _err_meta(schema, table)
    rules = []
    by_type: Dict[str, int] = {}
    for code, _ in meta["codes"]:
        if code.startswith("NN_"):
            col = code[3:]
            rt, cols, desc = "NOT_NULL", [col], f"{col} must not be null"
            extra: Dict[str, Any] = {}
        elif code.startswith("DUP_"):
            rt = "DUPLICATE"
            cols = ["SNAPSHOT_DT", "EMP_KEY"] if "SNAPSHOT" in code else [code[4:]]
            desc = f"Combination of {', '.join(cols)} must be unique"
            extra = {}
        else:
            col = code[3:]
            vals = ["A", "L", "T"] if "EMP" in code else ["A", "D", "P", "S"] if "ACCOUNT" in code else ["EN", "ES"]
            rt, cols, desc = "DOMAIN_VALUE", [col], f"{col} must be one of ({', '.join(vals)})"
            extra = {"values": vals}
        rules.append({"code": code, "message": _ERR_MSG.get(code, desc), "rule_type": rt,
                      "columns": cols, **extra, "description": desc})
        by_type[rt] = by_type.get(rt, 0) + 1
    return {"rules": rules, "source": "dq_rules_meta", "target_table": meta["target"],
            "source_table": meta["target"].replace("CHARTER.", "CHARTER_STG."),
            "summary": {"total": len(rules), "by_type": by_type}}


# =========================================================================== load trending

def lt_schemas() -> List[Dict[str, Any]]:
    owners: Dict[str, int] = {}
    for fq in _TARGETS:
        s = fq.split(".")[0]
        owners[s] = owners.get(s, 0) + 1
    return [{"schema": s, "table_count": n} for s, n in sorted(owners.items())]


def lt_tables(schema: Optional[str] = None, search: Optional[str] = None) -> List[Dict[str, Any]]:
    out = []
    for fq in sorted(_TARGETS):
        s, t = fq.split(".")
        if schema and _u(schema) != s:
            continue
        if search and _u(search) not in fq:
            continue
        out.append({"schema": s, "table": t, "fqdn": fq})
    return out


def _target(schema: str, table: str) -> Dict[str, Any]:
    return _TARGETS.get(f"{_u(schema)}.{_u(table)}") or _TARGETS["CHARTER.LABOR_SNAPSHOT_INT"]


def lt_describe(schema: str, table: str) -> Dict[str, Any]:
    cols = [c for c in _cols_for(table) if c[1] == "DATE" or c[1].startswith("TIMESTAMP")]
    date_columns = [{"column_name": c[0], "data_type": c[1], "nullable": c[2],
                     "column_order": i + 1, "name": c[0], "type": c[1]}
                    for i, c in enumerate(cols)]
    return {"schema": _u(schema), "table": _u(table), "date_columns": date_columns,
            "suggested_column": _target(schema, table)["date_column"]}


def _load_count(meta: Dict[str, Any], key: str, d: date) -> int:
    if (_today() - d).days > 400:                       # the demo tables hold about a year of history: older days are empty (a count is never negative)
        return 0
    r = _rng(key, d.isoformat(), "load")
    base = meta["base"] * (meta["weekend"] if d.weekday() >= 5 else 1.0)
    trend = max(0.0, 1.0 + 0.002 * (d - (_today() - timedelta(days=60))).days)
    return int(base * trend * r.uniform(0.94, 1.06) * _spike(meta["spikes"], d))


def lt_series(schema: str, table: str, date_column: str, mode: str = "daily",
              days: int = 30, hours: Optional[int] = None, months: Optional[int] = None,
              dates: Optional[str] = None, with_baseline: bool = True,
              from_date: Optional[str] = None, to_date: Optional[str] = None,
              baseline_window: Optional[str] = "auto", band_k: Optional[float] = None) -> Dict[str, Any]:
    from ..services.target_load_trending import assemble_load_trend, resolve_window
    meta = _target(schema, table)
    key = f"{_u(schema)}.{_u(table)}"
    m = mode if mode in ("hourly", "daily", "monthly", "specific_dates", "custom") else "daily"
    win = resolve_window(m, days, hours, months, from_date, to_date, "daily" if m == "custom" else None, dates, now=_now())
    by_bucket: Dict[str, int] = {}
    now = win["now"]
    if win["step"] == "hour":
        cur = win["start_dt"]
        while cur <= win["end_dt"]:
            daily = _load_count(meta, key, cur.date())
            shape = 0.2 + 1.6 * math.exp(-((cur.hour - 5) ** 2) / 6.0)   # nightly batch at ~5am
            v = int(daily / 24 * shape * _rng(key, cur.isoformat()).uniform(0.85, 1.15))
            if cur <= now:
                by_bucket[cur.strftime("%Y-%m-%d %H:00")] = v
            cur += timedelta(hours=1)
    elif win["step"] == "month":
        cur = win["start_dt"].date()
        while cur <= win["end_dt"].date() and cur <= now.date():
            lbl = cur.strftime("%Y-%m")
            by_bucket[lbl] = by_bucket.get(lbl, 0) + _load_count(meta, key, cur)
            cur += timedelta(days=1)
    else:
        cur = win["start_dt"].date()
        while cur <= win["end_dt"].date():
            v = _load_count(meta, key, cur)
            if cur == now.date():
                v = int(v * 0.42)        # still loading
            if cur <= now.date():
                by_bucket[cur.isoformat()] = v
            cur += timedelta(days=1)
    return assemble_load_trend(_u(schema), _u(table), _u(date_column) or meta["date_column"],
                               win, by_bucket, with_baseline=with_baseline,
                               baseline_window=baseline_window, hours=hours, months=months, band_k=band_k)


def lt_sample(schema: str, table: str, day: str, date_column: str, limit: int = 100) -> Dict[str, Any]:
    try:
        d = datetime.strptime(day, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ValueError("day must be YYYY-MM-DD")
    cols = _cols_for(table)
    r = _rng(schema, table, day, "lt-sample")
    items = [_fake_row(cols, r, d, i) for i in range(min(int(limit or 100), 100))]
    return {"schema": _u(schema), "table": _u(table), "day": day,
            "row_count": len(items), "columns": [c[0] for c in cols], "items": items}


def _value_column_meta(table: str) -> List[Dict[str, Any]]:
    out = []
    for i, (name, dtype, nullable, *_rest) in enumerate(_cols_for(table)):
        if dtype == "NUMBER":
            kind, neg, zero = "numeric", True, True
        elif dtype.startswith(("VARCHAR", "CHAR", "CLOB")):
            kind, neg, zero = "string", False, False
        elif dtype == "DATE" or dtype.startswith("TIMESTAMP"):
            kind, neg, zero = "date", False, False
        else:
            kind, neg, zero = "other", False, False
        out.append({"name": name, "data_type": dtype, "nullable": nullable,
                    "column_order": i + 1, "kind": kind, "supports_null": True,
                    "supports_neg": neg, "supports_zero": zero, "supports_distinct": True})
    return out


def lt_value_columns(schema: str, table: str) -> Dict[str, Any]:
    cols = _value_column_meta(table)
    return {"schema": _u(schema), "table": _u(table), "columns": cols, "total": len(cols)}


def lt_column_series(schema: str, table: str, date_column: str, columns: List[str],
                     mode: str = "daily", days: int = 30, dates: Optional[str] = None,
                     include_distinct: bool = False, from_date: Optional[str] = None,
                     to_date: Optional[str] = None) -> Dict[str, Any]:
    from ..services.target_load_trending import bucket_labels, resolve_window
    from ..services.target_load_trending_per_column import _build_row
    meta_all = {c["name"]: c for c in _value_column_meta(table)}
    cols_meta = [meta_all[_u(c)] for c in columns if _u(c) in meta_all]
    if not cols_meta:
        raise ValueError("No valid columns to aggregate")
    m = mode if mode in ("daily", "specific_dates", "custom") else "daily"
    win = resolve_window(m, days, None, None, from_date, to_date, "daily" if m == "custom" else None, dates, now=_now())
    labels = bucket_labels(win["start_dt"], win["end_dt"], win["step"])
    if win["selected_dates"]:
        labels = [l for l in labels if l in win["selected_dates"]]
    tmeta = _target(schema, table)
    key = f"{_u(schema)}.{_u(table)}"
    series = []
    for lbl in labels:
        d = datetime.strptime(lbl, "%Y-%m-%d").date()
        rows = _load_count(tmeta, key, d)
        raw: Dict[str, Any] = {"ROWS_TOTAL": rows}
        for c in cols_meta:
            r = _rng(key, c["name"], lbl)
            null_rate = 0.0 if not c["nullable"] else r.uniform(0.0, 0.02)
            if c["name"] == "SITE_KEY" and _spike({6: 2.0}, d) > 1:
                null_rate = 0.11
            nulls = int(rows * null_rate)
            raw[f"{c['name']}_NOTNULL"] = rows - nulls
            raw[f"{c['name']}_NULLS"] = nulls
            if c["supports_neg"]:
                raw[f"{c['name']}_NEGS"] = int(rows * r.uniform(0, 0.0004))
            if c["supports_zero"]:
                raw[f"{c['name']}_ZEROS"] = int(rows * r.uniform(0.001, 0.03))
            if include_distinct:
                raw[f"{c['name']}_DISTINCT"] = max(1, int((rows - nulls) * r.uniform(0.01, 0.9)))
        series.append(_build_row(lbl, raw, cols_meta, include_distinct))
    return {
        "schema": _u(schema), "table": _u(table),
        "date_column": _u(date_column) or tmeta["date_column"],
        "window_start": win["start_dt"].strftime("%Y-%m-%d %H:%M:%S"),
        "window_end": win["end_dt"].strftime("%Y-%m-%d %H:%M:%S"),
        "bucket": win["bucket"], "columns": cols_meta, "series": series,
        "meta": {"queried_columns": len(cols_meta), "distinct_included": include_distinct,
                 "query_chunks": 1},
    }


# =========================================================================== audit insights

_JOBS = [
    # workflow, mapping, job, target, avg rows, avg minutes, reject rate
    ("WF_CHARTER_CDM_LABOR_INC", "M_LABOR_SNAPSHOT_INT_EH", "JOB_LABOR_SNAPSHOT_INT",
     "CHARTER.LABOR_SNAPSHOT_INT", 182_000, 14.0, 0.0014),
    ("WF_CHARTER_CDM_ACCOUNT_INC", "M_ACCOUNT_EH", "JOB_ACCOUNT",
     "CHARTER.ACCOUNT", 1_240_000, 41.0, 0.0015),
    ("WF_CHARTER_CDM_CONTACT_DICTIONARY_INC_LOAD", "M_CONTACT_DICTIONARY_EH", "JOB_CONTACT_DICTIONARY",
     "CHARTER.CONTACT_DICTIONARY", 64_000, 6.0, 0.0006),
    ("WF_CHARTER_SV_BULK_DASHBOARD", "M_SV_BULK_DASHBOARD_EH", "JOB_SV_BULK_DASHBOARD",
     "CHARTER.SV_BULK_DASHBOARD", 23_500, 3.0, 0.0),
    ("WF_DODS_WORK_ORDER_FACT", "M_WORK_ORDER_FACT_EH", "JOB_WORK_ORDER_FACT",
     "DODS.WORK_ORDER_FACT", 410_000, 22.0, 0.0002),
    ("WF_CHARTER_S3_EXTRACTS", "M_LABOR_EXTRACT_S3", "JOB_LABOR_EXTRACT_S3",
     "ct-prod:labor_snapshot_int.txt.gz.gpg", 182_000, 4.0, 0.0),
]


def _audit_rows() -> List[Dict[str, Any]]:
    """One load row per job per day for 45 days (+ reruns and failures)."""
    rows: List[Dict[str, Any]] = []
    now = _now()
    run_id = 870_000
    for back in range(45, -1, -1):
        d = _today() - timedelta(days=back)
        for wf, mp, jb, tgt, avg_rows, avg_min, rej in _JOBS:
            r = _rng(jb, d.isoformat(), "audit")
            start = datetime(d.year, d.month, d.day, 4, 0) + timedelta(minutes=r.randint(0, 90))
            if start > now:
                continue
            attempts = 2 if r.random() < 0.06 else 1
            for a in range(attempts):
                run_id += 1
                failed = (a == 0 and attempts == 2) or r.random() < 0.02
                spike = 3.5 if (jb == "JOB_ACCOUNT" and back == 11) else 1.0
                tc = 0 if failed else int(avg_rows * r.uniform(0.9, 1.1) * spike * (0.6 if d.weekday() >= 5 else 1))
                rc = 0 if failed else int(tc * rej * r.uniform(0.3, 2.2) * (8 if spike > 1 else 1))
                dur = avg_min * r.uniform(0.8, 1.35) * (1.8 if spike > 1 else 1)
                created = start + timedelta(minutes=a * 35)
                rows.append({
                    "WORKFLOW_NM": wf, "MAPPING_NM": mp, "JOB_NM": jb, "RUN_ID": run_id,
                    "STATUS": "FAILED" if failed else "SUCCESS", "STAGE": "LOAD",
                    "TARGETNAME": tgt, "DATASET_NM": tgt.split(".", 1)[-1] if "." in tgt else tgt,
                    "TARGET_COUNT": tc, "REJECT_COUNT": rc,
                    "START_DTTM": datetime(d.year, d.month, d.day).isoformat(),
                    "END_DTTM": (datetime(d.year, d.month, d.day) + timedelta(days=1)).isoformat(),
                    "CREATED_DTTM": created, "UPDATED_DTTM": created + timedelta(minutes=dur),
                    "ERROR_MSG": ("ORA-01652: unable to extend temp segment by 128 in tablespace TEMP"
                                  if failed else None),
                })
    return rows


def _in_window(row: Dict[str, Any], hours: Optional[int]) -> bool:
    return not hours or row["CREATED_DTTM"] >= _now() - timedelta(hours=hours)


def _latest(hours: Optional[int]) -> List[Dict[str, Any]]:
    best: Dict[tuple, Dict[str, Any]] = {}
    for r in _audit_rows():
        if not _in_window(r, hours):
            continue
        k = (r["WORKFLOW_NM"], r["MAPPING_NM"], r["JOB_NM"], r["START_DTTM"], r["END_DTTM"])
        if k not in best or r["CREATED_DTTM"] > best[k]["CREATED_DTTM"]:
            best[k] = r
    return list(best.values())


def _dur_min(r) -> float:
    return (r["UPDATED_DTTM"] - r["CREATED_DTTM"]).total_seconds() / 60.0


def _iso(v):
    return v.isoformat() if isinstance(v, datetime) else v


def _pct(n, d, nd=6):
    return round(100.0 * n / d, nd) if d else None


def _pctl(vals: List[float], p: float) -> Optional[float]:
    if not vals:
        return None
    s = sorted(vals)
    k = (len(s) - 1) * p
    f, c = math.floor(k), math.ceil(k)
    return s[f] if f == c else s[f] + (s[c] - s[f]) * (k - f)


def _eh(r) -> bool:
    return "_EH" in r["MAPPING_NM"].upper()


def audit_overview_kpis(connection=None, hours=None) -> Dict[str, Any]:
    rows = _latest(hours)
    succ = sum(1 for r in rows if r["STATUS"] == "SUCCESS")
    fail = sum(1 for r in rows if r["STATUS"] == "FAILED")
    tgt = sum(r["TARGET_COUNT"] for r in rows if _eh(r))
    rej = sum(r["REJECT_COUNT"] for r in rows if _eh(r))
    return {
        "WORKFLOW_RUNS": float(len({(r["WORKFLOW_NM"], r["CREATED_DTTM"].date()) for r in rows})),
        "SUCCESS_RUNS": float(succ), "FAILED_RUNS": float(fail), "ABORTED_RUNS": 0.0,
        "SUCCESS_RATE_PCT": round(100.0 * succ / (succ + fail), 4) if succ + fail else None,
        "TOTAL_TARGET_RECORDS": float(tgt), "TOTAL_REJECT_RECORDS": float(rej),
        "TOTAL_PROCESSED_RECORDS": float(tgt + rej),
        "OVERALL_REJECT_PCT": _pct(rej, tgt + rej),
        "DISTINCT_WORKFLOWS": float(len({r["WORKFLOW_NM"] for r in rows})),
        "DISTINCT_JOBS": float(len({r["JOB_NM"] for r in rows})),
        "DISTINCT_DATASETS": float(len({r["DATASET_NM"] for r in rows})),
        "FIRST_RUN_AT": _iso(min((r["CREATED_DTTM"] for r in rows), default=None)),
        "LATEST_RUN_AT": _iso(max((r["UPDATED_DTTM"] for r in rows), default=None)),
        "TOTAL_CONFIGURED_JOBS": 48,
    }


def audit_scorecard(connection=None) -> List[Dict[str, Any]]:
    raw = _audit_rows()
    out = []
    for label, hours in (("Last 24 hours", 24), ("Last 48 hours", 48), ("Last 7 days", 168),
                         ("Last 30 days", 720), ("Lifetime", None)):
        rows = [r for r in _latest(hours) if _eh(r)]
        allrows = _latest(hours)
        tg = sum(r["TARGET_COUNT"] for r in rows)
        rj = sum(r["REJECT_COUNT"] for r in rows)
        out.append({
            "PERIOD": label,
            "WORKFLOW_RUNS": float(len({(r["WORKFLOW_NM"], r["CREATED_DTTM"].date()) for r in allrows})),
            "TARGETS": float(tg), "REJECTS": float(rj), "TOTAL_RECORDS": float(tg + rj),
            "REJECT_PCT": _pct(rj, tg + rj),
            "NON_SUCCESS": sum(1 for r in raw if _in_window(r, hours) and r["STATUS"] == "FAILED"),
        })
    return out


def audit_scorecard_drilldown(period="lifetime", filter_="all", connection=None, limit=500):
    hours = {"24h": 24, "48h": 48, "7d": 168, "30d": 720}.get(period)
    raw = sorted((r for r in _audit_rows() if _in_window(r, hours)),
                 key=lambda r: r["CREATED_DTTM"], reverse=True)
    limit = max(1, min(int(limit or 500), 5000))
    if filter_ == "workflow_runs":
        seen, out = set(), []
        for r in raw:
            k = (r["WORKFLOW_NM"], r["CREATED_DTTM"].date())
            if k in seen:
                continue
            seen.add(k)
            out.append({"WORKFLOW_NM": r["WORKFLOW_NM"],
                        "RUN_DATE": datetime.combine(r["CREATED_DTTM"].date(), datetime.min.time()).isoformat(),
                        "RUN_ID": r["RUN_ID"], "STATUS": r["STATUS"], "STAGE": r["STAGE"],
                        "CREATED_DTTM": _iso(r["CREATED_DTTM"]), "UPDATED_DTTM": _iso(r["UPDATED_DTTM"]),
                        "DURATION_MIN": round(_dur_min(r), 2),
                        "ERROR_MSG_SNIPPET": (r["ERROR_MSG"] or None)})
        return out[:limit]
    if filter_ == "failures":
        raw = [r for r in raw if r["STATUS"] == "FAILED"]
    elif filter_ == "rejects":
        raw = [r for r in raw if r["REJECT_COUNT"] > 0]
    return [{
        "WORKFLOW_NM": r["WORKFLOW_NM"], "MAPPING_NM": r["MAPPING_NM"], "JOB_NM": r["JOB_NM"],
        "RUN_ID": r["RUN_ID"], "STATUS": r["STATUS"], "STAGE": r["STAGE"],
        "TARGETNAME": r["TARGETNAME"], "DATASET_NM": r["DATASET_NM"],
        "REJECT_COUNT": r["REJECT_COUNT"], "TARGET_COUNT": r["TARGET_COUNT"],
        "TOTAL_COUNT": r["REJECT_COUNT"] + r["TARGET_COUNT"],
        "START_DTTM": r["START_DTTM"], "END_DTTM": r["END_DTTM"],
        "CREATED_DTTM": _iso(r["CREATED_DTTM"]), "UPDATED_DTTM": _iso(r["UPDATED_DTTM"]),
        "DURATION_MIN": round(_dur_min(r), 2), "ERROR_MSG_SNIPPET": r["ERROR_MSG"],
    } for r in raw[:limit]]


def _by_dataset(hours, success_only=True) -> Dict[str, List[Dict[str, Any]]]:
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in _latest(hours):
        if success_only and r["STATUS"] != "SUCCESS":
            continue
        groups.setdefault(r["DATASET_NM"], []).append(r)
    return groups


def audit_dataset_throughput(connection=None, hours=None):
    out = []
    for ds, rs in _by_dataset(hours).items():
        tot = [r["TARGET_COUNT"] + r["REJECT_COUNT"] for r in rs]
        dur = [_dur_min(r) for r in rs]
        avg_tot, avg_dur = sum(tot) / len(tot), sum(dur) / len(dur)
        tg, rj = sum(r["TARGET_COUNT"] for r in rs), sum(r["REJECT_COUNT"] for r in rs)
        out.append({"DATASET_NM": ds, "TARGETNAME": rs[0]["TARGETNAME"], "RUN_CNT": len(rs),
                    "AVG_RECORDS_PROCESSED": float(round(avg_tot)),
                    "AVG_PROCESSING_TIME_MIN": round(avg_dur, 2),
                    "THROUGHPUT_RECORDS_PER_MIN": float(round(avg_tot / avg_dur)) if avg_dur else None,
                    "TOTAL_TARGET_RECORDS": float(tg), "TOTAL_REJECT_RECORDS": float(rj),
                    "REJECT_PCT": _pct(rj, tg + rj), "MAX_RECORDS_IN_SINGLE_RUN": float(max(tot)),
                    "MAX_DURATION_MIN": round(max(dur), 2)})
    return sorted(out, key=lambda x: -x["AVG_RECORDS_PROCESSED"])


def audit_top_rejects(connection=None, hours=None):
    out = []
    for ds, rs in _by_dataset(hours).items():
        rj = sum(r["REJECT_COUNT"] for r in rs)
        if rj <= 0:
            continue
        tg = sum(r["TARGET_COUNT"] for r in rs)
        out.append({"DATASET_NM": ds, "TOTAL_REJECTS": float(rj), "TOTAL_TARGETS": float(tg),
                    "TOTAL_PROCESSED": float(rj + tg), "REJECT_PCT": _pct(rj, rj + tg),
                    "RUN_CNT": len(rs), "RUNS_WITH_REJECTS": sum(1 for r in rs if r["REJECT_COUNT"] > 0),
                    "WORST_SINGLE_RUN_REJECTS": float(max(r["REJECT_COUNT"] for r in rs))})
    return sorted(out, key=lambda x: -x["TOTAL_REJECTS"])


def audit_compute_budget(connection=None, hours=None):
    groups = _by_dataset(hours)
    grand = sum(_dur_min(r) for rs in groups.values() for r in rs) or 1
    out = []
    for ds, rs in groups.items():
        mins = sum(_dur_min(r) for r in rs)
        recs = sum(r["TARGET_COUNT"] + r["REJECT_COUNT"] for r in rs)
        out.append({"DATASET_NM": ds, "RUN_CNT": len(rs), "TOTAL_COMPUTE_MIN": round(mins, 2),
                    "TOTAL_COMPUTE_HR": round(mins / 60, 2), "PCT_OF_TOTAL_COMPUTE": round(100 * mins / grand, 2),
                    "TOTAL_RECORDS": float(recs), "AGGREGATE_RPM": float(round(recs / mins)) if mins else None})
    return sorted(out, key=lambda x: -x["TOTAL_COMPUTE_MIN"])


def audit_duration_percentiles(connection=None, hours=None):
    out = []
    for ds, rs in _by_dataset(hours).items():
        v = [_dur_min(r) for r in rs]
        out.append({"DATASET_NM": ds, "RUN_CNT": len(rs), "MIN_MIN": round(min(v), 2),
                    **{f"P{int(p * 100)}_MIN": round(_pctl(v, p), 2) for p in (0.5, 0.9, 0.95, 0.99)},
                    "MAX_MIN": round(max(v), 2), "AVG_MIN": round(sum(v) / len(v), 2)})
    return sorted(out, key=lambda x: -x["P95_MIN"])


def audit_volume_percentiles(connection=None, hours=None):
    out = []
    for ds, rs in _by_dataset(hours).items():
        v = [float(r["TARGET_COUNT"] + r["REJECT_COUNT"]) for r in rs]
        out.append({"DATASET_NM": ds, "RUN_CNT": len(rs), "MIN_TOTAL": min(v),
                    **{f"P{int(p * 100)}_TOTAL": round(_pctl(v, p), 1) for p in (0.5, 0.9, 0.95, 0.99)},
                    "MAX_TOTAL": max(v), "AVG_TOTAL": float(round(sum(v) / len(v)))})
    return sorted(out, key=lambda x: -x["AVG_TOTAL"])


def audit_job_detail(connection=None, hours=None):
    groups: Dict[tuple, List[Dict[str, Any]]] = {}
    for r in _latest(hours):
        groups.setdefault((r["WORKFLOW_NM"], r["MAPPING_NM"], r["JOB_NM"], r["DATASET_NM"]), []).append(r)
    out = []
    for (wf, mp, jb, ds), rs in groups.items():
        ok = sum(1 for r in rs if r["STATUS"] == "SUCCESS")
        tg, rj = sum(r["TARGET_COUNT"] for r in rs), sum(r["REJECT_COUNT"] for r in rs)
        dur = [_dur_min(r) for r in rs]
        out.append({"WORKFLOW_NM": wf, "MAPPING_NM": mp, "JOB_NM": jb, "DATASET_NM": ds,
                    "RUN_CNT": len(rs), "SUCCESS_CNT": ok, "NON_SUCCESS_CNT": len(rs) - ok,
                    "SUCCESS_RATE_PCT": round(100 * ok / len(rs), 2), "TOTAL_TARGETS": float(tg),
                    "TOTAL_REJECTS": float(rj), "REJECT_PCT": _pct(rj, tg + rj),
                    "AVG_TOTAL_RECORDS": float(round((tg + rj) / len(rs))),
                    "AVG_DURATION_MIN": round(sum(dur) / len(dur), 2), "MAX_DURATION_MIN": round(max(dur), 2)})
    return sorted(out, key=lambda x: -x["TOTAL_TARGETS"])


def audit_reruns(connection=None, hours=None):
    groups: Dict[tuple, List[Dict[str, Any]]] = {}
    for r in _audit_rows():
        if _in_window(r, hours):
            groups.setdefault((r["WORKFLOW_NM"], r["MAPPING_NM"], r["JOB_NM"], r["START_DTTM"], r["END_DTTM"]), []).append(r)
    out = []
    for (wf, mp, jb, sd, ed), rs in groups.items():
        if len(rs) < 2:
            continue
        rs.sort(key=lambda r: r["CREATED_DTTM"])
        out.append({"WORKFLOW_NM": wf, "MAPPING_NM": mp, "JOB_NM": jb, "START_DTTM": sd, "END_DTTM": ed,
                    "ATTEMPT_CNT": len(rs), "FIRST_ATTEMPT_AT": _iso(rs[0]["CREATED_DTTM"]),
                    "LAST_ATTEMPT_AT": _iso(rs[-1]["CREATED_DTTM"]),
                    "STATUS_PROGRESSION": " -> ".join(r["STATUS"] for r in rs)})
    return sorted(out, key=lambda x: (-x["ATTEMPT_CNT"], x["JOB_NM"]))


def audit_charter_file_transfers(connection=None, hours=None):
    out = []
    for r in sorted(_audit_rows(), key=lambda r: r["UPDATED_DTTM"], reverse=True):
        if not r["TARGETNAME"].startswith("ct-prod:") or not _in_window(r, hours):
            continue
        out.append({"EXTRACT_NAME": r["TARGETNAME"].replace("ct-prod:", "")
                    .replace(".txt", f"_{r['CREATED_DTTM']:%Y%m%d}.txt"),
                    "PART_COUNT": 3, "TARGET_COUNT": float(r["TARGET_COUNT"]),
                    "CHARTER_UPLOAD_DTTM": r["UPDATED_DTTM"].strftime("%Y-%m-%d %H:%M:%S"),
                    "CHARTER_S3_UPLOAD_STATUS": "ALERT" if r["STATUS"] == "FAILED" else "SUCCESS"})
    return out


# =========================================================================== AI reliability

def ai_discover(env, connection, schema, table, sample_size=100) -> Dict[str, Any]:
    cols = _cols_for(table)
    r = _rng("discover", schema, table)
    d = _today() - timedelta(days=1)
    sample = [_fake_row(cols, r, d, i) for i in range(max(1, min(int(sample_size or 100), 50)))]
    total = _load_count(_target(schema, table), f"{_u(schema)}.{_u(table)}", d) * 30
    stats, nulls = {}, {}
    for name, dtype, nullable, *_ in cols:
        n = 0 if not nullable else int(total * _rng(name, "nul").uniform(0, 0.03))
        nulls[name] = n
        isnum = dtype == "NUMBER"
        neg = int(total * 0.0002) if isnum and name.endswith("_AMT") else (0 if isnum else None)
        zero = int(total * 0.021) if isnum and name.endswith("_QTY") else (0 if isnum else None)
        stats[name] = {"data_type": dtype, "is_numeric": isnum, "numeric_cast_applied": False,
                       "total_rows": total, "null_count": n, "null_pct": round(100 * n / total, 2),
                       "negative_count": neg, "negative_pct": (round(100 * neg / total, 2) if neg is not None else None),
                       "zero_count": zero, "zero_pct": (round(100 * zero / total, 2) if zero is not None else None)}
    return {
        "env": _u(env) or None, "connection": _u(connection) or None,
        "schema": _u(schema), "table": _u(table),
        "columns": [{"column_name": c[0], "data_type": c[1], "nullable": c[2], "data_length": c[3],
                     "data_precision": c[4], "data_scale": c[5]} for c in cols],
        "column_comments": {k: v for k, v in _COMMENTS.items() if k in {c[0] for c in cols}},
        "primary_keys": ["SNAPSHOT_DT", "EMP_KEY"] if _u(table) == "LABOR_SNAPSHOT_INT" else [cols[1][0]],
        "row_count_approx": total, "sample": sample, "null_counts": nulls,
        "distinct_counts_approx": {},
        "date_filter": {"column": None, "start": None, "end": None, "active": False},
        "column_stats": stats,
    }


_SCENARIOS = [
    ("labor_snapshot_int_pk_not_null", "NOT_NULL", ["SNAPSHOT_DT", "EMP_KEY"],
     "Primary key columns must always be populated.",
     "SELECT COUNT(*) AS FAIL_COUNT FROM CHARTER.LABOR_SNAPSHOT_INT WHERE SNAPSHOT_DT IS NULL OR EMP_KEY IS NULL",
     "0 rows", "CRITICAL", 0.97, "ACCEPTED"),
    ("labor_snapshot_int_pk_unique", "PK", ["SNAPSHOT_DT", "EMP_KEY"],
     "One row per employee per snapshot date.",
     "SELECT SNAPSHOT_DT, EMP_KEY, COUNT(*) AS DUP_CNT FROM CHARTER.LABOR_SNAPSHOT_INT "
     "GROUP BY SNAPSHOT_DT, EMP_KEY HAVING COUNT(*) > 1",
     "0 rows", "CRITICAL", 0.95, "ACCEPTED"),
    ("labor_snapshot_int_site_key_not_null", "NOT_NULL", ["SITE_KEY"],
     "SITE_KEY must resolve to SITE_DIM; nulls break site roll-ups.",
     "SELECT COUNT(*) AS NULL_ROWS FROM CHARTER.LABOR_SNAPSHOT_INT WHERE SITE_KEY IS NULL AND SNAPSHOT_DT >= TRUNC(SYSDATE) - 1",
     "0 rows", "WARNING", 0.88, "ACCEPTED"),
    ("labor_snapshot_int_status_domain", "DOMAIN", ["EMP_STATUS_CD"],
     "Employment status: A=Active, L=Leave, T=Terminated.",
     "SELECT EMP_STATUS_CD, COUNT(*) AS CNT FROM CHARTER.LABOR_SNAPSHOT_INT "
     "WHERE EMP_STATUS_CD NOT IN ('A','L','T') GROUP BY EMP_STATUS_CD",
     "0 rows", "WARNING", 0.9, "ACCEPTED"),
    ("labor_snapshot_int_hours_range", "RANGE", ["HOURS_WORKED_QTY"],
     "Hours worked on SNAPSHOT_DT, 0-24.",
     "SELECT COUNT(*) AS FAIL_COUNT FROM CHARTER.LABOR_SNAPSHOT_INT WHERE HOURS_WORKED_QTY NOT BETWEEN 0 AND 24",
     "0 rows", "WARNING", 0.92, "ACCEPTED"),
    ("labor_snapshot_int_rate_positive", "RANGE", ["HOURLY_RATE_AMT"],
     "Base hourly rate must be > 0 for hourly staff.",
     "SELECT COUNT(*) AS FAIL_COUNT FROM CHARTER.LABOR_SNAPSHOT_INT WHERE HOURLY_RATE_AMT <= 0",
     "0 rows", "INFO", 0.71, "PENDING"),
    ("labor_snapshot_int_freshness", "FRESHNESS", ["SNAPSHOT_DT"],
     "Yesterday's snapshot must be loaded by 7am.",
     "SELECT MAX(SNAPSHOT_DT) AS MAX_SNAPSHOT_DT FROM CHARTER.LABOR_SNAPSHOT_INT",
     "within 1 day", "CRITICAL", 0.93, "ACCEPTED"),
    ("labor_snapshot_int_daily_volume", "VOLUME", [],
     "Daily row count should stay within the normal band.",
     "SELECT COUNT(*) AS ROW_CNT FROM CHARTER.LABOR_SNAPSHOT_INT WHERE SNAPSHOT_DT = TRUNC(SYSDATE) - 1",
     "count between 150000 and 220000", "WARNING", 0.84, "ACCEPTED"),
    ("labor_snapshot_int_overtime_le_hours", "CUSTOM", ["OVERTIME_HOURS_QTY", "HOURS_WORKED_QTY"],
     "Overtime can never exceed total hours worked.",
     "SELECT COUNT(*) AS VIOL_COUNT FROM CHARTER.LABOR_SNAPSHOT_INT WHERE OVERTIME_HOURS_QTY > HOURS_WORKED_QTY",
     "0 rows", "INFO", 0.66, "REJECTED"),
]
_DEMO_RESULTS = {  # scenario name -> (result, fail_count, rows_returned, sample_rows)
    "labor_snapshot_int_pk_not_null": ("PASSED", 0, 1, [{"FAIL_COUNT": 0}]),
    "labor_snapshot_int_pk_unique": ("FAILED", 37, 37, [  # glean-uniform-v2: spread over 12 dates
        {"SNAPSHOT_DT": f"2026-10-{6 + (i * 5) % 12:02d}T00:00:00", "EMP_KEY": 4410293 + i * 577,
         "DUP_CNT": 3 if i % 6 == 0 else 2} for i in range(20)]),
    "labor_snapshot_int_site_key_not_null": ("FAILED", 1_284, 1, [{"NULL_ROWS": 1284}]),
    "labor_snapshot_int_status_domain": ("FAILED", 1, 1, [{"EMP_STATUS_CD": "X", "CNT": 212}]),
    # glean-uniform-v2: one test errors so the report shows all three outcomes
    "labor_snapshot_int_hours_range": ("ERROR", None, None, []),
    "labor_snapshot_int_freshness": ("PASSED", 1, 1, [{"MAX_SNAPSHOT_DT": "<yesterday>"}]),
    "labor_snapshot_int_daily_volume": ("PASSED", 181_244, 1, [{"ROW_CNT": 181244}]),
}


def _scenario_rows() -> List[Dict[str, Any]]:
    out = []
    base = datetime.combine(_today() - timedelta(days=9), datetime.min.time()) + timedelta(hours=14)
    for i, (name, typ, cols, purpose, sql, exp, sev, conf, status) in enumerate(_SCENARIOS):
        out.append({"id": 101 + i, "env": "DEV", "connection": "DODS", "schema": "CHARTER",
                    "table": "LABOR_SNAPSHOT_INT", "name": name, "type": typ, "columns": cols,
                    "purpose": purpose, "sql": sql, "expected_result": exp, "severity": sev,
                    "confidence": conf, "status": status, "created_by": "demo.editor@cox.com",
                    "created_at": (base + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S"),
                    "updated_at": (base + timedelta(days=2, minutes=i)).strftime("%Y-%m-%d %H:%M:%S")})
    return sorted(out, key=lambda s: -s["id"])


def ai_scenarios(env=None, schema=None, table=None, status=None, limit=200) -> List[Dict[str, Any]]:
    rows = _scenario_rows()
    if env:
        rows = [r for r in rows if r["env"] == _u(env)]
    if schema:
        rows = [r for r in rows if r["schema"] == _u(schema)]
    if table:
        rows = [r for r in rows if r["table"] == _u(table)]
    if status:
        rows = [r for r in rows if r["status"] == _u(status)]
    return rows[:max(1, min(int(limit or 200), 1000))]


def ai_save_scenarios(scenarios: List[Dict[str, Any]]) -> Dict[str, Any]:
    known = {s["name"]: s for s in _scenario_rows()}
    ids, statuses = [], []
    for i, sc in enumerate(scenarios or []):
        hit = known.get(sc.get("name"))
        if hit:
            ids.append(hit["id"])
            same = hit["sql"] == sc.get("sql") and hit["status"] == _u(sc.get("status") or "ACCEPTED")
            statuses.append("unchanged" if same else "updated")
        else:
            ids.append(500 + i)
            statuses.append("created")
    return {"saved": len(ids), "ids": ids, "statuses": statuses}


def ai_update_status(scenario_id: int, status: str) -> Dict[str, Any]:
    s = _u(status)
    if s not in ("ACCEPTED", "REJECTED", "PENDING"):
        from fastapi import HTTPException
        raise HTTPException(400, detail=f"invalid status: {s}")
    return {"ok": True, "id": scenario_id, "status": s}


_DEMO_ERRORS = {
    "labor_snapshot_int_hours_range": "ORA-01722: invalid number",
}


def _result_for(sc: Dict[str, Any], run_seed: int) -> Dict[str, Any]:
    res, fc, rr, sample = _DEMO_RESULTS.get(sc["name"], ("PASSED", 0, 0, []))
    if run_seed % 3 == 1 and sc["name"] == "labor_snapshot_int_pk_unique":
        res, fc, rr = "PASSED", 0, 0
        sample = []
    sample = [{k: ((_today() - timedelta(days=1)).isoformat() + "T00:00:00" if v == "<yesterday>" else v)
               for k, v in row.items()} for row in sample]
    cols = list(sample[0].keys()) if sample else []
    return {"scenario_id": sc["id"], "result": res, "fail_count": fc, "rows_returned": rr,
            "rows_capped": False, "runtime_ms": 120 + (sc["id"] * 37 + run_seed * 11) % 900,
            "error_message": (_DEMO_ERRORS.get(sc["name"], "ORA-00942: table or view does not exist")
                              if res == "ERROR" else None),
            "result_sample": (None if res == "ERROR" else
                              json.dumps({"columns": cols, "rows": sample, "truncated": False}))}


def _run(run_id: int, scenarios: List[Dict[str, Any]]) -> Dict[str, Any]:
    results, totals = [], {"total": 0, "passed": 0, "failed": 0, "errored": 0, "unknown": 0}
    for sc in scenarios:
        r = _result_for(sc, run_id)
        totals["total"] += 1
        totals[{"PASSED": "passed", "FAILED": "failed", "ERROR": "errored"}.get(r["result"], "unknown")] += 1
        results.append({"scenario_id": sc["id"], "scenario_name": sc["name"], "type": sc["type"],
                        "severity": sc["severity"], **r})
    return {"run_id": run_id, "totals": totals,
            "runtime_ms": sum(r["runtime_ms"] for r in results), "results": results,
            "status": "COMPLETED"}


def ai_run_batch(env, schema, table, scenario_ids=None) -> Dict[str, Any]:
    scs = [s for s in ai_scenarios(env, schema, table, "ACCEPTED", 1000)]
    if scenario_ids:
        scs = [s for s in scs if s["id"] in {int(x) for x in scenario_ids}]
    if not scs:
        return {"run_id": None, "totals": {"total": 0, "passed": 0, "failed": 0, "errored": 0, "unknown": 0},
                "results": [], "message": "No accepted scenarios to run for this table."}
    return _run(9000 + len(scs), sorted(scs, key=lambda s: s["id"]))


def ai_run_single(scenario_id: int) -> Dict[str, Any]:
    sc = next((s for s in _scenario_rows() if s["id"] == int(scenario_id)), None)
    if not sc:
        from fastapi import HTTPException
        raise HTTPException(404, detail=f"scenario {scenario_id} not found")
    return _run(9500 + int(scenario_id), [sc])


def _run_headers() -> List[Dict[str, Any]]:
    out = []
    accepted = [s for s in _scenario_rows() if s["status"] == "ACCEPTED"]
    for k in range(6):
        run_id = 9001 + k
        d = datetime.combine(_today() - timedelta(days=6 - k), datetime.min.time()) + timedelta(hours=7, minutes=5)
        body = _run(run_id, accepted)
        t = body["totals"]
        out.append({"id": run_id, "env": "DEV", "connection": "DODS", "schema": "CHARTER",
                    "table": "LABOR_SNAPSHOT_INT", "total_tests": t["total"], "passed": t["passed"],
                    "failed": t["failed"], "errored": t["errored"], "unknown_result": t["unknown"],
                    "status": "COMPLETED", "triggered_by": "demo.editor@cox.com",
                    "started_at": d.strftime("%Y-%m-%d %H:%M:%S"),
                    "completed_at": (d + timedelta(milliseconds=body["runtime_ms"])).strftime("%Y-%m-%d %H:%M:%S"),
                    "runtime_ms": body["runtime_ms"]})
    return sorted(out, key=lambda h: -h["id"])


def ai_runs(env=None, schema=None, table=None, limit=50) -> List[Dict[str, Any]]:
    rows = _run_headers()
    if env:
        rows = [r for r in rows if r["env"] == _u(env)]
    if schema:
        rows = [r for r in rows if r["schema"] == _u(schema)]
    if table:
        rows = [r for r in rows if r["table"] == _u(table)]
    return rows[:max(1, min(int(limit or 50), 500))]


def ai_run_details(run_id: int) -> Optional[Dict[str, Any]]:
    header = next((h for h in _run_headers() if h["id"] == int(run_id)), None)
    if not header:
        return None
    accepted = [s for s in _scenario_rows() if s["status"] == "ACCEPTED"]
    body = _run(int(run_id), sorted(accepted, key=lambda s: s["id"]))
    results = []
    for i, r in enumerate(body["results"]):
        results.append({"id": int(run_id) * 100 + i, "run_id": int(run_id),
                        "scenario_id": r["scenario_id"], "scenario_name": r["scenario_name"],
                        "type": r["type"], "severity": r["severity"], "result": r["result"],
                        "fail_count": r["fail_count"], "rows_returned": r["rows_returned"],
                        "runtime_ms": r["runtime_ms"], "error_message": r["error_message"],
                        "result_sample": r["result_sample"], "executed_at": header["started_at"]})
    return {"header": header, "results": results}


def ai_latest_run(env, schema, table) -> Optional[Dict[str, Any]]:
    runs = ai_runs(env, schema, table, 1)
    return ai_run_details(runs[0]["id"]) if runs else None


# glean-uniform-v2: deterministic simulation of unsaved Claude tests. Rows are
# fabricated per test (seeded by its SQL) and then classified by the real
# classifier, so pass/fail follows the same rules as a live Oracle run.
def _sim_value(expected: str, ok: bool, n: int) -> Any:
    import re as _re
    e = (expected or "").lower().replace(",", "")
    nums = [float(x) for x in _re.findall(r"\d+(?:\.\d+)?", e)]
    if "within" in e:
        days = 1 if ok else 6
        return datetime.combine(_today() - timedelta(days=days), datetime.min.time())
    if "between" in e and len(nums) >= 2:
        lo, hi = nums[0], nums[1]
        return int((lo + hi) / 2) if ok else int(hi * 1.35 + 1)
    if nums and _re.search(r">=?|at least|more than|greater", e):
        return int(nums[0] * 1.1 + 1) if ok else int(nums[0] * 0.5)
    if nums and _re.search(r"<=?|at most|less than|fewer", e):
        return int(nums[0] * 0.5) if ok else int(nums[0] * 1.5 + 1)
    if nums and "=" in e and nums[0] != 0:
        return int(nums[0]) if ok else int(nums[0]) + 412
    return 0 if ok else n


def _sim_cell(col: str, i: int, h: int) -> Any:
    c = col.upper()
    if c.endswith(("_DT", "_DATE", "_DTTM")):
        return (_today() - timedelta(days=1 + (i * 5 + h) % 12)).isoformat() + "T00:00:00"
    if c.endswith(("_KEY", "_ID", "_NBR", "_NUM")):
        return 4_400_000 + (h % 9000) + i * 577
    if c.endswith(("_CD", "_CODE", "_FLG", "_IND")):
        return ["X", "Z", "?", "N/A"][i % 4]
    if c.endswith(("_AMT", "_QTY", "_PCT", "_RATE")):
        return round(-1.5 - (i % 7) * 3.25, 2)
    if c == "SOURCE_VALUE":
        return f"SRC-{(h + i) % 997:03d}"
    if c == "TARGET_VALUE":
        return None if i % 3 == 0 else f"src-{(h + i) % 997:03d}"
    return f"VAL_{(h + i) % 10_000}"


def ai_evaluate_tests(tests: List[Dict[str, Any]], schema=None, table=None, db_links=None) -> List[Dict[str, Any]]:
    import re as _re
    from ..services import ai_reliability_exec_service as ex
    from ..services.sql_safety import SqlSafetyError, guard_select_only
    out: List[Dict[str, Any]] = []
    for i, t in enumerate(tests):
        sql = t.get("sql") or ""
        h = int(hashlib.sha256(sql.encode()).hexdigest()[:8], 16)
        runtime = 80 + h % 1400
        cat = (t.get("category") or "business_rule").lower()
        cols = [str(c).upper() for c in (t.get("columns") or [])]
        expected = t.get("expected") or "0 rows"

        def err(msg: str, ms: int = runtime) -> Dict[str, Any]:
            return {"scenario_id": i, "result": "ERROR", "fail_count": None, "rows_returned": None,
                    "rows_capped": False, "runtime_ms": ms, "error_message": msg, "result_sample": None}
        try:
            clean = guard_select_only(sql, db_links)
        except SqlSafetyError as exc:
            out.append(err(str(exc), 0))
            continue
        if h % 13 == 0 and cols:
            out.append(err(f'ORA-00904: "{cols[-1]}": invalid identifier'))
            continue
        if h % 29 == 7:
            out.append(err("DPY-4024: call timeout of 60000 ms exceeded", 60_000))
            continue

        if cat == "completeness" and "SITE_KEY" in cols:
            fail, n = True, 1_284
        elif cat == "uniqueness" and "EMP_KEY" in cols:
            fail, n = True, 37
        elif cat == "validity" and "EMP_STATUS_CD" in cols:
            fail, n = True, 3
        elif cat == "timeliness":
            fail, n = False, 1
        elif cat == "s2t_mapping":
            fail, n = h % 3 == 0, 4 + h % 180
        elif cat == "reconciliation":
            fail, n = h % 4 == 0, 412
        else:
            fail, n = h % 5 == 0, 2 + h % 60

        up = clean.upper()
        select_list = up.split(" FROM ", 1)[0]
        aggregate = _re.search(r"\b(COUNT|SUM|MAX|MIN|ABS|AVG)\s*\(", select_list) and "GROUP BY" not in up
        if aggregate:
            alias = (_re.findall(r"\bAS\s+([A-Z_][A-Z0-9_$#]*)", select_list) or ["FAIL_COUNT"])[0]
            col_names = [alias]
            rows = [(_sim_value(expected, not fail, n),)]
        else:
            if cat == "uniqueness":
                col_names = (cols or ["KEY_COL"]) + ["DUP_CNT"]
            elif cat == "s2t_mapping":
                col_names = (cols[:1] or ["KEY_COL"]) + ["SOURCE_VALUE", "TARGET_VALUE"]
            else:
                col_names = cols or ["ROW_ID"]
            count = n if fail else 0
            rows = []
            for k in range(min(count, 1000)):
                vals = [_sim_cell(c, k, h) for c in col_names]
                if col_names[-1] == "DUP_CNT":
                    vals[-1] = 3 if k % 6 == 0 else 2
                rows.append(tuple(vals))
        result, fc, rr = ex._classify(expected, rows, col_names, cat.upper())
        sample = [{col_names[j]: (v.isoformat() if isinstance(v, (date, datetime)) else v)
                   for j, v in enumerate(r)} for r in rows[:20]]
        out.append({"scenario_id": i, "result": result, "fail_count": fc, "rows_returned": rr,
                    "rows_capped": False, "runtime_ms": runtime, "error_message": None,
                    "result_sample": json.dumps({"columns": col_names, "rows": sample,
                                                 "truncated": False}, default=str)})
    return out


def exec_sql(sql: str, fetch_limit: Optional[int] = 1000) -> Dict[str, Any]:
    """Canned exec-sql; the real guard still applies so rejections look real."""
    from ..services.adhoc_sql_service import clamp_limit
    from ..services.sql_safety import SqlSafetyError, guard_select_only
    try:
        clean = guard_select_only(sql)
    except SqlSafetyError as exc:
        return {"ok": False, "columns": [], "rows": [], "row_count": 0, "truncated": False,
                "runtime_ms": 0, "error_message": str(exc)}
    limit = clamp_limit(fetch_limit)
    h = int(hashlib.sha256(clean.encode()).hexdigest()[:6], 16)
    up = clean.upper()
    if "COUNT(" in up and "GROUP BY" not in up:
        alias = "FAIL_COUNT"
        if " AS " in up.split("FROM")[0]:
            alias = up.split("FROM")[0].rsplit(" AS ", 1)[-1].strip().split()[0].strip(",") or alias
        val = 0 if h % 3 else 1284
        cols, rows = [alias], [{alias: val}]
    else:
        r = _rng("exec", clean)
        cols_meta = _cols_for("LABOR_SNAPSHOT_INT")
        all_rows = [_fake_row(cols_meta, r, _today() - timedelta(days=1), i) for i in range(60)]
        cols = [c[0] for c in cols_meta]
        rows = all_rows
    truncated = len(rows) > limit
    rows = rows[:limit]
    return {"ok": True, "columns": cols, "rows": rows, "row_count": len(rows),
            "truncated": truncated, "runtime_ms": 40 + h % 400, "error_message": None,
            "row_limit": limit}


# =========================================================================== dq-sample

def dq_sample_result(payload: Dict[str, Any], window_start=None, window_end=None,
                     sample_size: int = 1000) -> Dict[str, Any]:
    src = payload.get("source") or {}
    schema = _u(src.get("schema") or payload.get("source_schema") or "CHARTER_STG")
    table = _u(src.get("table") or payload.get("source_table") or "LABOR_SNAPSHOT_INT")
    end = window_end or (_today() - timedelta(days=1)).isoformat()
    start = window_start or (_today() - timedelta(days=8)).isoformat()
    n = max(100, min(int(sample_size or 1000), 50_000))
    r = _rng("dq-sample", schema, table, start, end, n)
    meta = _ERR_TABLES["CHARTER.ERR_LABOR_SNAPSHOT_INT"]
    fail = int(n * r.uniform(0.004, 0.02))
    counts: Dict[str, int] = {}
    left = fail
    for i, (code, w) in enumerate(meta["codes"]):
        c = left if i == len(meta["codes"]) - 1 else int(fail * w)
        counts[code] = c
        left -= c
    d = _today() - timedelta(days=1)
    cols = _COLUMNS["LABOR_SNAPSHOT_INT"]
    failing, passing = [], []
    for i in range(min(25, fail)):
        row = _fake_row(cols, r, d, i)
        code = meta["codes"][i % len(meta["codes"])][0]
        row.update({"ERROR_CODE": code, "ERROR_MSG": _ERR_MSG.get(code), "DQ_STATUS": "F"})
        failing.append(row)
    for i in range(25):
        row = _fake_row(cols, r, d, 100 + i)
        row.update({"ERROR_CODE": None, "ERROR_MSG": None, "DQ_STATUS": "S"})
        passing.append(row)
    return {
        "source": f"{schema}.{table}", "connection_used": payload.get("source_connection") or "DODS",
        "window": {"start": start, "end": end}, "sample_size_requested": n,
        "rows_returned": n, "failing": fail, "passing": n - fail,
        "fail_rate_pct": round(fail / n * 100, 2),
        "errors_by_code": sorted(({"code": c, "count": k, "example": _ERR_MSG.get(c)}
                                  for c, k in counts.items() if k), key=lambda x: -x["count"]),
        "sample_failing_rows": failing, "sample_passing_rows": passing,
    }


_DEMO_JOBS: Dict[str, Dict[str, Any]] = {}


def dq_sample_start(payload, window_start=None, window_end=None, sample_size=1000) -> Dict[str, Any]:
    job_id = "demo" + hashlib.sha256(json.dumps(
        [payload, window_start, window_end, sample_size], sort_keys=True, default=str).encode()).hexdigest()[:8]
    _DEMO_JOBS[job_id] = {"payload": payload, "window_start": window_start,
                          "window_end": window_end, "sample_size": sample_size}
    return {"job_id": job_id, "status": "queued"}


def dq_sample_status(job_id: str) -> Optional[Dict[str, Any]]:
    job = _DEMO_JOBS.get(job_id)
    if job is None and not str(job_id).startswith("demo"):
        return None
    job = job or {"payload": {}, "window_start": None, "window_end": None, "sample_size": 1000}
    now = _now()
    return {
        "job_id": job_id, "status": "done",
        "created_at": (now - timedelta(seconds=4)).isoformat(),
        "started_at": (now - timedelta(seconds=3.5)).isoformat(),
        "finished_at": now.isoformat(), "elapsed_seconds": 3.5,
        "progress_msg": "Done",
        "result": dq_sample_result(job["payload"], job["window_start"], job["window_end"], job["sample_size"]),
        "error": None,
    }
