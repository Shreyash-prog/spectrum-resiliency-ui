"""
Target Load Trending — service (v24 simplified).

User picks a target table and a DATE column; we count rows per day on
that column over a window. Standard deviation flags spikes/drops.

Query is optimised for Oracle's index range scan on the date column —
no TRUNC() in the WHERE clause (only in SELECT/GROUP BY), so the index
on INSERT_DT / LOAD_DT etc. is hit cleanly. This is the difference
between a 5-second query and a 60+ second timeout on a 100M-row table.

Anomaly classification (single dimension — no history split):
    spike  : daily_count > avg + 2σ
    drop   : daily_count < avg - 2σ   (and avg - 2σ > 0)
    normal : otherwise
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple
from datetime import date, timedelta, datetime

from ..database import get_connection
from ..utils.logger import get_logger
from .sql_safety import assert_not_sensitive, validate_identifier

log = get_logger("target-load")

DEFAULT_TZ = "America/New_York"
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def now_in_tz(tz: Optional[str] = None) -> datetime:
    """Naive wall-clock 'now' in ``tz`` (IANA name, default America/New_York,
    the framework's default). Falls back to the default on a bad name."""
    try:
        from zoneinfo import ZoneInfo
        try:
            zone = ZoneInfo(tz or DEFAULT_TZ)
        except Exception:                                     # noqa: BLE001
            log.warning("unknown tz %r, using %s", tz, DEFAULT_TZ)
            zone = ZoneInfo(DEFAULT_TZ)
        return datetime.now(zone).replace(tzinfo=None)
    except Exception:                                         # noqa: BLE001
        return datetime.now()


# Auto-detect candidate date columns (the user can override from a dropdown).
_DATE_COL_CANDIDATES = (
    "INSERT_DT", "INSERT_DATE", "LOAD_DT", "LOAD_DATE",
    "SNAPSHOT_DT", "LAST_UPD_DTTM", "LAST_UPDATED_DT",
    "CREATED_DT", "CREATE_DT", "ACTIVITY_AS_OF_DT", "BUSINESS_DT",
)
_EXCLUDE_TABLE_PREFIXES = ("ERR_", "BIN$", "MLOG$", "RUPD$", "SYS_")


# ---------------------------------------------------------------------------
# Connection helper
# ---------------------------------------------------------------------------

def _conn(connection: Optional[str] = None):
    return get_connection(connection=connection or None)


def _date_columns(schema: str, table: str, connection: Optional[str]) -> Dict[str, str]:
    """{COLUMN_NAME: DATA_TYPE} of the DATE/TIMESTAMP columns."""
    _, rows = _run(
        "SELECT COLUMN_NAME, DATA_TYPE FROM ALL_TAB_COLUMNS "
        "WHERE OWNER = :s AND TABLE_NAME = :t "
        "AND (DATA_TYPE = 'DATE' OR DATA_TYPE LIKE 'TIMESTAMP%')",
        {"s": schema, "t": table}, connection)
    return {r[0]: r[1] for r in rows}


def validate_table_and_date_column(schema: str, table: str, date_column: str,
                                   connection: Optional[str],
                                   check_exists: bool = True) -> Tuple[str, str, str]:
    """Validate identifiers; refuse the auth tables; confirm the date column
    is a DATE/TIMESTAMP column of the table (ALL_TAB_COLUMNS)."""
    schema = validate_identifier(schema, "schema")
    table = validate_identifier(table, "table")
    if not date_column:
        raise ValueError("date_column is required")
    date_column = validate_identifier(date_column, "date column")
    assert_not_sensitive(schema, table)
    if check_exists:
        try:
            cols = _date_columns(schema, table, connection)
        except Exception as exc:                              # noqa: BLE001
            log.warning("date column check skipped for %s.%s: %s", schema, table, exc)
            cols = None
        if cols is not None and date_column not in cols:
            raise ValueError(f"{date_column} is not a DATE/TIMESTAMP column of {schema}.{table}")
    return schema, table, date_column


def _run(sql: str, params: Dict[str, Any] | None = None,
         connection: Optional[str] = None) -> Tuple[List[str], List[tuple]]:
    with _conn(connection) as cn, cn.cursor() as cur:
        cur.execute(sql, params or {})
        cols = [d[0] for d in (cur.description or [])]
        rows = cur.fetchall()
    return cols, rows


def _scalar(sql: str, params: Dict[str, Any] | None = None,
            connection: Optional[str] = None) -> Any:
    _, rows = _run(sql, params, connection)
    return rows[0][0] if rows and rows[0] else None


def _exclude_sql() -> str:
    """NOT LIKE filters with ESCAPE so '_' / '$' are literal."""
    parts = []
    for p in _EXCLUDE_TABLE_PREFIXES:
        esc = p.replace("\\", "\\\\").replace("_", "\\_").replace("%", "\\%")
        parts.append(f"TABLE_NAME NOT LIKE '{esc}%' ESCAPE '\\'")
    parts.append("TABLE_NAME NOT IN ('APP_USERS', 'APP_PASSWORD_RESETS', 'APP_AUDIT_LOG')")
    return " AND ".join(parts)


def _pick_first_existing(schema: str, table: str, candidates: Tuple[str, ...],
                         connection: Optional[str]) -> Optional[str]:
    if not candidates:
        return None
    placeholders = ", ".join(f":c{i}" for i in range(len(candidates)))
    sql = (
        "SELECT COLUMN_NAME FROM ALL_TAB_COLUMNS "
        "WHERE OWNER = :s AND TABLE_NAME = :t "
       f"AND COLUMN_NAME IN ({placeholders})"
    )
    params: Dict[str, Any] = {"s": schema.upper(), "t": table.upper()}
    for i, c in enumerate(candidates):
        params[f"c{i}"] = c
    try:
        _, rows = _run(sql, params, connection)
    except Exception:                                         # noqa: BLE001
        return None
    found = {r[0] for r in rows}
    for c in candidates:
        if c in found:
            return c
    return None


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def list_target_tables(connection: Optional[str] = None,
                       schema: Optional[str] = None,
                       search: Optional[str] = None) -> List[Dict[str, Any]]:
    excludes = _exclude_sql()
    sql = (
       f"SELECT OWNER, TABLE_NAME FROM ALL_TABLES WHERE {excludes} "
    )
    params: Dict[str, Any] = {}
    if schema:
        sql += "AND OWNER = :schema "
        params["schema"] = schema.upper()
    if search:
        sql += "AND (UPPER(TABLE_NAME) LIKE :q OR UPPER(OWNER) LIKE :q) "
        params["q"] = f"%{search.upper()}%"
    sql += "ORDER BY OWNER, TABLE_NAME"

    try:
        _, rows = _run(sql, params, connection)
    except Exception as exc:                                  # noqa: BLE001
        log.warning("list_target_tables failed: %s", exc)
        return []
    return [
        {"schema": r[0], "table": r[1], "fqdn": f"{r[0]}.{r[1]}"}
        for r in rows
    ]


def describe_target_table(schema: str, table: str,
                          connection: Optional[str] = None) -> Dict[str, Any]:
    """List date/timestamp columns + a sensible default pick."""
    sql = (
        "SELECT COLUMN_NAME, DATA_TYPE, NULLABLE, COLUMN_ID FROM ALL_TAB_COLUMNS "
        "WHERE OWNER = :s AND TABLE_NAME = :t "
        "AND (DATA_TYPE = 'DATE' OR DATA_TYPE LIKE 'TIMESTAMP%') "   # v43-describe-broaden: catch all timestamp variants
        "ORDER BY COLUMN_ID"
    )
    try:
        _, rows = _run(sql, {"s": schema.upper(), "t": table.upper()}, connection)
        date_columns = [
            {
                # canonical fields (v43-describe-broaden, spec-required)
                "column_name":  r[0],
                "data_type":    r[1],
                "nullable":     (str(r[2]).upper() == "Y") if r[2] is not None else None,
                "column_order": r[3],
                # backwards-compat aliases (existing UI consumers)
                "name":         r[0],
                "type":         r[1],
            }
            for r in rows
        ]
    except Exception:                                         # noqa: BLE001
        date_columns = []

    # Don't run COUNT(*) on the whole table — too slow for huge ones.
    # Just return the column list. The chart query is the row-count source of truth.
    suggested = _pick_first_existing(schema, table, _DATE_COL_CANDIDATES, connection)

    return {
        "schema": schema.upper(),
        "table":  table.upper(),
        "date_columns":      date_columns,
        "suggested_column":  suggested,
    }


# ---------------------------------------------------------------------------
# Trend series
# ---------------------------------------------------------------------------

def _add_months(d, n):
    """Add n calendar months to a datetime; normalize to first-of-month."""
    month = d.month - 1 + n
    year = d.year + month // 12
    month = month % 12 + 1
    return d.replace(year=year, month=month, day=1,
                     hour=0, minute=0, second=0, microsecond=0)


# load-trend-mode-v2: per-mode sub-window (hours/months) + daily window.

# ---------------------------------------------------------------------------
# load-trending-baseline-v1: intelligent baseline + classification + insights
# ---------------------------------------------------------------------------

def _clean_baseline(values: List[int]) -> Tuple[List[int], List[Dict[str, Any]]]:
    """
    Filter out values that are probably not real production loads, so the
    baseline stats reflect a "healthy normal" pattern.

    Exclusion rules (in order):
      1. value == 0                  -> failed_or_no_load
      2. value > median * 5          -> backfill_or_rerun
      3. value < median * 0.2        -> partial_load
      4. (second pass on remaining)
         value > avg + 3*stddev      -> statistical_outlier_high
         value < avg - 3*stddev      -> statistical_outlier_low

    Returns (cleaned, excluded).
    Each excluded entry is a dict {index, value, reason}.
    """
    n = len(values)
    if n == 0:
        return [], []
    if n < 3:
        return list(values), []

    sorted_vals = sorted(values)
    median = sorted_vals[n // 2]
    cleaned: List[int] = []
    excluded: List[Dict[str, Any]] = []
    for idx, v in enumerate(values):
        if v == 0:
            excluded.append({"index": idx, "value": v, "reason": "failed_or_no_load"})
        elif median > 0 and v > median * 5:
            excluded.append({"index": idx, "value": v, "reason": "backfill_or_rerun"})
        elif median > 0 and v < median * 0.2:
            excluded.append({"index": idx, "value": v, "reason": "partial_load"})
        else:
            cleaned.append(v)

    if len(cleaned) >= 4:
        avg = sum(cleaned) / len(cleaned)
        var = sum((x - avg) ** 2 for x in cleaned) / len(cleaned)
        sd = var ** 0.5
        if sd > 0:
            upper3 = avg + 3 * sd
            lower3 = max(0, avg - 3 * sd)
            second_pass: List[int] = []
            # Walk values again to record correct indexes for excluded.
            kept_set = set(id(c) for c in cleaned)
            j = 0
            for idx, v in enumerate(values):
                # skip ones already excluded above
                if any(e["index"] == idx for e in excluded):
                    continue
                if v > upper3:
                    excluded.append({"index": idx, "value": v,
                                     "reason": "statistical_outlier_high"})
                elif v < lower3:
                    excluded.append({"index": idx, "value": v,
                                     "reason": "statistical_outlier_low"})
                else:
                    second_pass.append(v)
            cleaned = second_pass

    return cleaned, excluded


def _band_k(band_k: Optional[float]) -> float:
    """Width of the expected band in standard deviations (default 2)."""
    if band_k is None:
        return 2.0
    k = float(band_k)
    if not (1 <= k <= 6):
        raise ValueError("band_k must be between 1 and 6")
    return k


def _compute_baseline_stats(cleaned: List[int], band_k: float = 2.0) -> Dict[str, Any]:
    """Stats on the cleaned baseline plus a linear trend slope."""
    n = len(cleaned)
    if n == 0:
        return {
            "expected": 0, "median": 0, "avg": 0, "stddev": 0,
            "lower_bound": 0, "upper_bound": 0,
            "trend_slope": 0.0, "trend_direction": "flat", "trend_pct": 0.0,
        }
    sorted_vals = sorted(cleaned)
    median = sorted_vals[n // 2]
    avg = sum(cleaned) / n

    # Trimmed mean (drop ~10% from each tail) for a robust "expected".
    trim = max(0, n // 10)
    trimmed = sorted_vals[trim:n - trim] if (n - 2 * trim) > 0 else sorted_vals
    expected = sum(trimmed) / len(trimmed) if trimmed else avg

    var = sum((x - avg) ** 2 for x in cleaned) / n
    stddev = var ** 0.5

    lower_bound = max(0.0, expected - band_k * stddev)
    upper_bound = expected + band_k * stddev

    # Linear regression (least squares) on cleaned series for trend slope.
    if n >= 2:
        x_mean = (n - 1) / 2
        num = sum((i - x_mean) * (v - avg) for i, v in enumerate(cleaned))
        den = sum((i - x_mean) ** 2 for i in range(n))
        slope = (num / den) if den > 0 else 0.0
    else:
        slope = 0.0

    pct = ((slope * (n - 1)) / avg * 100.0) if avg > 0 else 0.0
    if abs(pct) < 5:
        direction = "flat"
    elif pct > 0:
        direction = "increasing"
    else:
        direction = "decreasing"

    return {
        "expected":        round(expected, 2),
        "median":          round(median, 2),
        "avg":             round(avg, 2),
        "stddev":          round(stddev, 2),
        "lower_bound":     round(lower_bound, 2),
        "upper_bound":     round(upper_bound, 2),
        "trend_slope":     round(slope, 4),
        "trend_direction": direction,
        "trend_pct":       round(pct, 2),
        # eh-baseline-guard-v1: expose baseline sample count so classifier can gate
        "n_baseline":      n,
        "band_k":          band_k,
    }


def _classify_against_baseline(value: int,
                               stats: Dict[str, Any]) -> Tuple[str, float, str]:
    """
    Returns (status, deviation_pct, reason) where:
      status: 'healthy' | 'warning' | 'critical'
      deviation_pct: percent off the expected value
      reason: short human-readable explanation
    """
    expected = stats.get("expected", 0) or 0
    sd = stats.get("stddev", 0) or 0
    lower = stats.get("lower_bound", 0) or 0
    upper = stats.get("upper_bound", 0) or 0
    # eh-baseline-guard-v1: guard against tiny/zero baselines producing
    # false-critical because the tolerance band collapses to a single value.
    n_baseline = int(stats.get("n_baseline", 0) or 0)

    if expected <= 0:
        return ("warning", 0.0, "Baseline expected value is zero or undefined")

    if n_baseline < 3:
        # eh-baseline-neutral-v1: return 'neutral' so the UI can render bars
        # in a default color and hide misleading Expected/Deviation/Trend tiles.
        # The classifier deliberately does NOT return healthy/warning/critical
        # because a 1-2 point baseline can't support statistical classification.
        raw_dev = ((value - expected) / expected * 100.0) if expected else 0.0
        return (
            "neutral",
            raw_dev,
            f"Baseline has only {n_baseline} data point(s); widen the date range "
            f"or use 'auto' baseline for meaningful spike/drop detection.",
        )

    deviation = (value - expected) / expected * 100.0

    if value == 0:
        return ("critical", deviation, "Zero load -- likely failed run or no data")

    inside_band = (lower <= value <= upper)
    healthy_low = max(0, expected - sd)
    healthy_high = expected + sd
    inside_healthy = (healthy_low <= value <= healthy_high)

    if inside_band and inside_healthy:
        return ("healthy", deviation, "Within expected range")
    if inside_band:
        side = "above" if value > expected else "below"
        return ("warning", deviation,
                f"{abs(deviation):.1f}% {side} expected (still within threshold band)")
    side = "above" if value > expected else "below"
    return ("critical", deviation,
            f"{abs(deviation):.1f}% {side} expected -- outside dynamic threshold band")


def _fmt_number(n) -> str:
    try:
        return f"{int(n):,}"
    except Exception:                                         # noqa: BLE001
        return str(n)


def _generate_load_insights(series: List[Dict[str, Any]],
                            baseline: Dict[str, Any],
                            current_load: Dict[str, Any],
                            ) -> List[Dict[str, str]]:
    """Generate AI-style narrative cards. Order: current status first,
    then trend, then sustained-anomaly, then 'highest reading', then
    baseline-cleaning summary."""
    out: List[Dict[str, str]] = []

    # 1. Current period status.
    cur_status = current_load.get("status", "healthy")
    cur_dev = current_load.get("deviation_pct", 0.0)
    cur_val = current_load.get("count", 0)
    cur_day = current_load.get("day", "")
    expected = baseline.get("expected", 0)
    if cur_status == "critical":
        out.append({
            "severity": "critical",
            "title":    "Anomalous load detected",
            "description":
                f"Current load on {cur_day} is {_fmt_number(cur_val)} -- "
                f"{cur_dev:+.1f}% from expected ({_fmt_number(expected)}). "
                "Outside the dynamic threshold band."
        })
    elif cur_status == "warning":
        out.append({
            "severity": "warning",
            "title":    "Borderline deviation",
            "description":
                f"Current load on {cur_day} is {_fmt_number(cur_val)} -- "
                f"{cur_dev:+.1f}% from expected ({_fmt_number(expected)}). "
                "Still inside the tolerance band."
        })
    else:
        out.append({
            "severity": "healthy",
            "title":    "Current load is normal",
            "description":
                f"Today's load of {_fmt_number(cur_val)} is "
                f"{cur_dev:+.1f}% from expected ({_fmt_number(expected)}) -- "
                "well within the healthy band."
        })

    # 2. Trend direction.
    direction = baseline.get("trend_direction", "flat")
    trend_pct = baseline.get("trend_pct", 0.0)
    if direction == "increasing":
        out.append({
            "severity": "info",
            "title":    "Upward baseline trend",
            "description":
                f"Volumes have grown approximately {trend_pct:+.1f}% across "
                "the baseline window -- expect upstream volume to keep rising."
        })
    elif direction == "decreasing":
        out.append({
            "severity": "warning",
            "title":    "Downward baseline trend",
            "description":
                f"Volumes have fallen approximately {trend_pct:+.1f}% across "
                "the baseline window -- check whether upstream source is "
                "running on schedule."
        })

    # 3. Sustained anomaly streak (last 3-5 points all warning/critical).
    tail = series[-5:] if len(series) >= 5 else series
    streak = sum(1 for p in tail if p.get("status") in ("warning", "critical"))
    if streak >= 3:
        out.append({
            "severity": "critical" if streak >= 4 else "warning",
            "title":    "Sustained deviation",
            "description":
                f"{streak} of the last {len(tail)} periods are outside the "
                "healthy band -- likely an upstream issue rather than a single "
                "bad run."
        })

    # 4. Highest reading in window.
    if series:
        max_p = max(series, key=lambda p: p.get("count", 0))
        if (max_p.get("day") == cur_day
                and max_p.get("count", 0) > expected
                and len(series) >= 5):
            out.append({
                "severity": "info",
                "title":    "Highest reading in window",
                "description":
                    f"Current load is the highest of the {len(series)} "
                    f"periods shown -- {_fmt_number(max_p['count'])} vs an "
                    f"expected {_fmt_number(expected)}."
            })

    # 5. Baseline cleaning summary.
    n_excluded = baseline.get("excluded_count", 0)
    if n_excluded > 0:
        reasons: Dict[str, int] = {}
        for e in baseline.get("excluded", []):
            r = e.get("reason", "other")
            reasons[r] = reasons.get(r, 0) + 1
        parts = []
        if reasons.get("failed_or_no_load"):
            parts.append(f"{reasons['failed_or_no_load']} failed/zero-volume")
        if reasons.get("backfill_or_rerun"):
            parts.append(f"{reasons['backfill_or_rerun']} backfill/rerun")
        if reasons.get("partial_load"):
            parts.append(f"{reasons['partial_load']} partial-load")
        for kk in ("statistical_outlier_high", "statistical_outlier_low"):
            if reasons.get(kk):
                parts.append(f"{reasons[kk]} {kk.replace('_', ' ')}")
        out.append({
            "severity": "info",
            "title":    "Baseline auto-cleaned",
            "description":
                f"{n_excluded} period(s) excluded from baseline: "
                + (", ".join(parts) if parts else "")
                + ". Statistics computed only on production-like loads."
        })

    return out

_HOUR = ("HH24", 'YYYY-MM-DD HH24":00"', "hour")
_DAY = ("DD", "YYYY-MM-DD", "day")
_MONTH = ("MM", "YYYY-MM", "month")
BUCKET_CAP = 2000


def parse_specific_dates(dates: Optional[str]) -> List[datetime]:
    if not dates or not dates.strip():
        raise ValueError("specific_dates mode requires a `dates` parameter (comma-joined YYYY-MM-DD)")
    tokens = [t.strip() for t in dates.split(",") if t.strip()]
    parsed: List[datetime] = []
    for d in tokens:
        try:
            parsed.append(datetime.strptime(d, "%Y-%m-%d"))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"specific_dates: invalid date {d!r}, expected YYYY-MM-DD") from exc
    parsed = sorted(set(parsed))
    if len(parsed) < 3:
        raise ValueError(f"specific_dates: need at least 3 dates, got {len(parsed)}")
    if len(parsed) > 10:
        raise ValueError(f"specific_dates: at most 10 dates allowed, got {len(parsed)}")
    return parsed


def resolve_window(mode: str = "daily",
                   days: Optional[int] = 30,
                   hours: Optional[int] = None,
                   months: Optional[int] = None,
                   from_date: Optional[str] = None,
                   to_date: Optional[str] = None,
                   granularity: Optional[str] = None,
                   dates: Optional[str] = None,
                   tz: Optional[str] = None,
                   now: Optional[datetime] = None) -> Dict[str, Any]:
    """Shared window resolution for /series and /column-series.

    Returns {mode, start_dt, end_dt, bucket, label_fmt, step, now,
    selected_dates (set of 'YYYY-MM-DD' or None)}. 'now' is wall-clock in
    ``tz`` (default America/New_York) so 'today' matches the framework.
    """
    mode = (mode or "daily").lower()
    if mode not in ("hourly", "daily", "monthly", "custom", "specific_dates"):
        mode = "daily"
    now = now or now_in_tz(tz)
    bucket, label_fmt, step = _HOUR if mode == "hourly" else _MONTH if mode == "monthly" else _DAY
    selected = None

    if mode == "custom":
        if not from_date or not to_date:
            raise ValueError("custom mode requires from_date and to_date")
        try:
            sd = datetime.strptime(from_date, "%Y-%m-%d")
            ed = datetime.strptime(to_date, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError("from_date / to_date must be YYYY-MM-DD") from exc
        if ed < sd:
            raise ValueError("to_date must be on or after from_date")
        start_dt = sd.replace(hour=0, minute=0, second=0, microsecond=0)
        end_dt = ed.replace(hour=23, minute=59, second=59, microsecond=0)
        g = (granularity or "auto").lower()
        if g == "hourly":
            bucket, label_fmt, step = _HOUR
        elif g == "daily":
            bucket, label_fmt, step = _DAY
        elif g == "monthly":
            bucket, label_fmt, step = _MONTH
        else:
            span_days = (end_dt.date() - start_dt.date()).days + 1
            bucket, label_fmt, step = _HOUR if span_days <= 2 else _DAY if span_days <= 90 else _MONTH
    elif mode == "specific_dates":
        parsed = parse_specific_dates(dates)
        start_dt = parsed[0].replace(hour=0, minute=0, second=0, microsecond=0)
        end_dt = parsed[-1].replace(hour=23, minute=59, second=59, microsecond=0)
        bucket, label_fmt, step = _DAY
        selected = {d.strftime("%Y-%m-%d") for d in parsed}
    elif mode == "hourly":
        h = max(1, int(hours or 24))
        end_dt = now.replace(minute=59, second=59, microsecond=0)
        start_dt = (end_dt - timedelta(hours=h - 1)).replace(minute=0, second=0, microsecond=0)
    elif mode == "monthly":
        m = max(1, int(months or 36))
        cur_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        start_dt = _add_months(cur_month, -(m - 1))
        end_dt = (_add_months(cur_month, 1) - timedelta(seconds=1))
    else:  # daily
        days_eff = max(1, int(days or 30))
        end_dt = now.replace(hour=23, minute=59, second=59, microsecond=0)
        start_dt = (end_dt - timedelta(days=days_eff - 1)).replace(hour=0, minute=0, second=0, microsecond=0)

    return {"mode": mode, "start_dt": start_dt, "end_dt": end_dt, "bucket": bucket,
            "label_fmt": label_fmt, "step": step, "now": now, "selected_dates": selected}


def bucket_labels(start_dt: datetime, end_dt: datetime, step: str,
                  cap: int = BUCKET_CAP) -> List[str]:
    out: List[str] = []
    if step == "hour":
        cur = start_dt.replace(minute=0, second=0, microsecond=0)
        end_b = end_dt.replace(minute=0, second=0, microsecond=0)
        while cur <= end_b and len(out) < cap:
            out.append(cur.strftime("%Y-%m-%d %H:00"))
            cur += timedelta(hours=1)
    elif step == "month":
        cur = start_dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end_b = end_dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        while cur <= end_b and len(out) < cap:
            out.append(cur.strftime("%Y-%m"))
            cur = _add_months(cur, 1)
    else:
        cur = start_dt.replace(hour=0, minute=0, second=0, microsecond=0)
        end_b = end_dt.replace(hour=0, minute=0, second=0, microsecond=0)
        while cur <= end_b and len(out) < cap:
            out.append(cur.strftime("%Y-%m-%d"))
            cur += timedelta(days=1)
    return out


def current_bucket_label(now: datetime, step: str) -> str:
    """Label of the bucket that is still open (partial) at ``now``."""
    if step == "hour":
        return now.strftime("%Y-%m-%d %H:00")
    if step == "month":
        return now.strftime("%Y-%m")
    return now.strftime("%Y-%m-%d")


def score_series(series: List[Dict[str, Any]],
                 baseline_window: Optional[str] = "auto",
                 band_k: Optional[float] = None) -> Dict[str, Any]:
    """Baseline + classification over the *complete* buckets.

    Partial buckets (``partial: True``) get status 'neutral', are not used
    in the baseline and are not counted in healthy/warning/critical. The
    'current load' is the latest complete bucket. Returns
    {baseline, current_load, insights, healthy_days, warning_days,
    critical_days, neutral_days}.
    """
    complete_idx = [i for i, p in enumerate(series) if not p.get("partial")]
    out = {"baseline": {}, "current_load": {}, "insights": [],
           "healthy_days": 0, "warning_days": 0, "critical_days": 0, "neutral_days": 0}
    for p in series:
        if p.get("partial"):
            p["status"] = "neutral"
            p["deviation_pct"] = 0.0
            p["status_reason"] = "Current period is still loading (partial); not scored"
            p["direction"] = None
    if not complete_idx:
        return out
    values = [int(series[i].get("count", 0)) for i in complete_idx]
    bw = (baseline_window or "auto").lower()
    if bw == "auto" or len(values) <= 2:
        b_start = 0
        b_values = values[:-1] if len(values) > 1 else values[:]
    else:
        try:
            n_keep = max(2, int(bw))
        except (TypeError, ValueError):
            n_keep = len(values) - 1
        b_start = max(0, len(values) - n_keep - 1)
        b_values = values[b_start:-1]
        if len(b_values) < 2:
            b_start = 0
            b_values = values[:-1] if len(values) > 1 else values[:]
    cleaned, excluded = _clean_baseline(b_values)
    stats = _compute_baseline_stats(cleaned, _band_k(band_k))
    baseline = dict(stats)
    baseline["window_size"] = len(b_values)
    baseline["cleaned_count"] = len(cleaned)
    baseline["excluded_count"] = len(excluded)
    exc_with_day = []
    for e in excluded:
        k = b_start + int(e.get("index", 0))
        sidx = complete_idx[k] if 0 <= k < len(complete_idx) else None
        exc_with_day.append({"day": series[sidx].get("day") if sidx is not None else None, **e})
    baseline["excluded"] = exc_with_day
    # baseline-period-v1: which periods the baseline was learned from
    b_idx = complete_idx[b_start:b_start + len(b_values)]
    baseline["from_day"] = series[b_idx[0]].get("day") if b_idx else None
    baseline["to_day"] = series[b_idx[-1]].get("day") if b_idx else None
    baseline["setting"] = "auto" if bw == "auto" else bw
    for i in complete_idx:
        p = series[i]
        st, dev, why = _classify_against_baseline(int(p.get("count", 0)), stats)
        p["status"] = st
        p["deviation_pct"] = round(dev, 2)
        p["status_reason"] = why
        # load-colour-semantics-v1: which side of expected an off-band point
        # sits on. 'down' (fewer rows: missing / partial data) is the worse
        # case and renders red; 'up' (spike: duplicates, backfill, re-run)
        # renders amber. None = inside the healthy range or not scored.
        p["direction"] = ("up" if dev > 0 else "down") if st in ("warning", "critical") else None
        key = {"healthy": "healthy_days", "warning": "warning_days",
               "critical": "critical_days"}.get(st, "neutral_days")
        out[key] += 1
    last = series[complete_idx[-1]]
    current = {
        "day": last.get("day"),
        "count": int(last.get("count", 0)),
        "status": last.get("status", "healthy"),
        "deviation_pct": last.get("deviation_pct", 0.0),
        "reason": last.get("status_reason", ""),
    }
    partial = [p for p in series if p.get("partial")]
    if partial:
        current["partial_day"] = partial[-1].get("day")
        current["partial_count"] = int(partial[-1].get("count", 0))
    complete_series = [series[i] for i in complete_idx]
    out.update(baseline=baseline, current_load=current,
               insights=_generate_load_insights(complete_series, baseline, current))
    return out


def build_load_trend(
    schema: str, table: str,
    date_column: str,
    days: int = 30,
    connection: Optional[str] = None,
    *,
    mode: str = "daily",                       # hourly | daily | monthly | custom | specific_dates
    hours: Optional[int] = None,
    months: Optional[int] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    granularity: Optional[str] = None,
    tz: str = DEFAULT_TZ,
    with_baseline: bool = True,
    baseline_window: Optional[str] = "auto",
    dates: Optional[str] = None,
    _now: Optional[datetime] = None,
    band_k: Optional[float] = None,
) -> Dict[str, Any]:
    """Mode-aware row-count trend (see module docstring).

    load-trending-v2: identifiers validated; the open (current) bucket is
    flagged ``partial: true`` and excluded from spike/drop stats and from
    status scoring; 'neutral' points are counted in ``neutral_days``;
    'today' is computed in ``tz``.
    """
    _band_k(band_k)                                     # reject a bad value before the query
    schema, table, date_column = validate_table_and_date_column(
        schema, table, date_column, connection)
    win = resolve_window(mode, days, hours, months, from_date, to_date,
                         granularity, dates, tz, now=_now)
    mode, start_dt, end_dt = win["mode"], win["start_dt"], win["end_dt"]
    bucket, label_fmt, step = win["bucket"], win["label_fmt"], win["step"]
    end_excl = end_dt + timedelta(seconds=1)

    trunc_arg = f", '{bucket}'" if bucket and bucket != "DD" else ""
    params: Dict[str, Any] = {
        "start_dt": start_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "end_excl": end_excl.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if win["selected_dates"]:
        # only the chosen days, not the whole span between them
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
    sql = (
        f"SELECT TO_CHAR(TRUNC({date_column}{trunc_arg}), '{label_fmt}') AS bucket_lbl, "
        f"       COUNT(*) AS cnt "
        f"FROM   {schema}.{table} "
        f"WHERE  {where} "
        f"GROUP BY TRUNC({date_column}{trunc_arg}) "
        f"ORDER BY TRUNC({date_column}{trunc_arg})"
    )
    _, rows = _run(sql, params, connection)
    by_bucket = {r[0]: int(r[1]) for r in rows}
    return assemble_load_trend(schema, table, date_column, win, by_bucket,
                               with_baseline=with_baseline, baseline_window=baseline_window,
                               granularity=granularity, hours=hours, months=months, band_k=band_k)


def assemble_load_trend(schema: str, table: str, date_column: str,
                        win: Dict[str, Any], by_bucket: Dict[str, int], *,
                        with_baseline: bool = True, baseline_window: Optional[str] = "auto",
                        granularity: Optional[str] = None, hours: Optional[int] = None,
                        months: Optional[int] = None, band_k: Optional[float] = None) -> Dict[str, Any]:
    """Pure part of build_load_trend (zero-fill, stats, scoring)."""
    mode, start_dt, end_dt, step = win["mode"], win["start_dt"], win["end_dt"], win["step"]
    labels = bucket_labels(start_dt, end_dt, step)
    if win.get("selected_dates"):
        labels = [l for l in labels if l in win["selected_dates"]]
    open_label = current_bucket_label(win["now"], step)
    series: List[Dict[str, Any]] = []
    for lbl in labels:
        series.append({"day": lbl, "count": by_bucket.get(lbl, 0),
                       "is_spike": False, "is_drop": False,
                       "partial": lbl == open_label})
    capped = len(labels) >= BUCKET_CAP

    # spike/drop band over complete buckets only
    sigma_mult = _band_k(band_k) if band_k is not None else (3 if step == "hour" else 2)
    counts = [p["count"] for p in series if not p["partial"]]
    if counts:
        avg = sum(counts) / len(counts)
        stddev = (sum((x - avg) ** 2 for x in counts) / len(counts)) ** 0.5
    else:
        avg = stddev = 0.0
    detect = stddev > 0 and len(counts) >= 10
    spike_threshold = (avg + sigma_mult * stddev) if detect else 0.0
    drop_threshold = max(0.0, avg - sigma_mult * stddev) if detect else 0.0
    spike_days = drop_days = 0
    if detect:
        for p in series:
            if p["partial"]:
                continue
            if p["count"] > spike_threshold:
                p["is_spike"] = True
                spike_days += 1
            elif drop_threshold > 0 and p["count"] < drop_threshold:
                p["is_drop"] = True
                drop_days += 1

    scored = {"baseline": {}, "current_load": {}, "insights": [],
              "healthy_days": 0, "warning_days": 0, "critical_days": 0, "neutral_days": 0}
    if with_baseline and series:
        scored = score_series(series, baseline_window, band_k)
    for p in series:                       # baseline off: fall back to the σ test
        if "direction" not in p:
            p["direction"] = "up" if p["is_spike"] else ("down" if p["is_drop"] else None)

    return {
        "schema": schema,
        "table": table,
        "date_column": date_column,
        "window_start": (start_dt.strftime("%Y-%m-%d") if step == "day"
                         else start_dt.strftime("%Y-%m-%d %H:%M")),
        "window_end": (end_dt.strftime("%Y-%m-%d") if step == "day"
                       else end_dt.strftime("%Y-%m-%d %H:%M")),
        "stats": {
            "total": sum(p["count"] for p in series),
            "avg": round(avg, 2),
            "stddev": round(stddev, 2),
            "spike_threshold": round(spike_threshold, 2),
            "drop_threshold": round(drop_threshold, 2),
            "spike_days": spike_days,
            "drop_days": drop_days,
            "healthy_days": scored["healthy_days"],
            "warning_days": scored["warning_days"],
            "critical_days": scored["critical_days"],
            "neutral_days": scored["neutral_days"],                 # additive (v2)
            "partial_days": sum(1 for p in series if p["partial"]),  # additive (v2)
        },
        "series": series,
        "meta": {
            "mode": mode,
            "bucket": win["bucket"],
            "step": step,
            "n_buckets": len(series),
            "capped": capped,
            "sigma_mult": sigma_mult,
            "anomaly_detection": detect,
            "granularity": (granularity or None) if mode == "custom" else None,
            "hours": (max(1, int(hours or 24)) if mode == "hourly" else None),
            "months": (max(1, int(months or 36)) if mode == "monthly" else None),
            "now": win["now"].strftime("%Y-%m-%d %H:%M"),             # additive (v2)
        },
        "baseline": scored["baseline"],
        "current_load": scored["current_load"],
        "insights": scored["insights"],
        # load-colour-semantics-v1: how the UI colours a point
        "colour_semantics": LOAD_COLOUR_SEMANTICS,
    }


LOAD_COLOUR_SEMANTICS = {
    "inside": "Inside the expected range (brand blue)",
    "drop": "Fewer rows than expected: missing or partial data (red, ▼)",
    "spike": "More rows than expected: duplicates, backfill or a re-run (amber, ▲)",
    "mild": "Lighter shade: off the healthy range but still inside the 2σ band (warning)",
    "partial": "Current period still loading: shown, never scored (grey)",
}


# ---------------------------------------------------------------------------
# Drill-down
# ---------------------------------------------------------------------------

def sample_loads_for_day(
    schema: str, table: str, day: str,
    date_column: str,
    limit: int = 100,
    connection: Optional[str] = None,
) -> Dict[str, Any]:
    schema, table, date_column = validate_table_and_date_column(
        schema, table, date_column, connection)
    if not day or not _DAY_RE.match(day.strip()):
        raise ValueError("day must be YYYY-MM-DD")
    try:
        datetime.strptime(day.strip(), "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("day must be a valid YYYY-MM-DD date") from exc
    day = day.strip()
    limit = max(1, min(int(limit or 100), 1000))

    # Index-friendly: range, not TRUNC()
    sql = (
        f"SELECT * FROM ("
        f"  SELECT t.* FROM {schema}.{table} t "
        f"  WHERE {date_column} >= TO_DATE(:day, 'YYYY-MM-DD') "
        f"    AND {date_column} <  TO_DATE(:day, 'YYYY-MM-DD') + 1 "
        f"  ORDER BY {date_column} DESC"
        f") WHERE ROWNUM <= :lim"
    )
    cols, rows = _run(sql, {"day": day, "lim": limit}, connection)

    items: List[Dict[str, Any]] = []
    for r in rows:
        item: Dict[str, Any] = {}
        for col, val in zip(cols, r):
            if hasattr(val, "read"):
                try:
                    val = val.read()
                except Exception:                             # noqa: BLE001
                    val = None
            if hasattr(val, "isoformat"):
                item[col] = val.isoformat()
            elif isinstance(val, (bytes, bytearray)):
                item[col] = val.hex()
            else:
                item[col] = val
        items.append(item)

    return {
        "schema":    schema.upper(),
        "table":     table.upper(),
        "day":       day,
        "row_count": len(items),
        "columns":   cols,
        "items":     items,
    }


# =============================================================================
# eh-load-trending-polish-v1: schema list for the schema picker
# =============================================================================
def list_schemas(connection: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Return distinct schemas (owners) that have at least one non-system table,
    for the schema selector in the Load Trending UI.

    Excludes rare/system junk (BIN$..., MLOG$..., etc.).
    """
    excludes = _exclude_sql()
    sql = (
        f"SELECT OWNER, COUNT(*) AS TBL_COUNT "
        f"FROM   ALL_TABLES "
        f"WHERE  {excludes} "
        f"GROUP BY OWNER "
        f"ORDER BY OWNER"
    )
    try:
        _, rows = _run(sql, {}, connection)
    except Exception as exc:                                        # noqa: BLE001
        log.warning("list_schemas failed: %s", exc)
        return []
    return [{"schema": r[0], "table_count": int(r[1])} for r in rows]
