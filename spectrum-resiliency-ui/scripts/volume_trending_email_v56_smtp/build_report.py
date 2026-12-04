"""
Spectrum EDIE Volume Trending - leadership email report + detailed HTML attachment.

Design goals
------------
1. Keep the email body leadership-friendly and Outlook-safe.
2. Keep the detailed column/day matrices out of the email body.
3. Generate a separate self-contained HTML detail report with search, filters,
   collapsible table cards and pagination for large table counts.
4. Preserve the same source trend data and color thresholds as the existing UI.

The compact email is written to stdout (redirected by run.sh to VT_OUTPUT_HTML).
The detailed report is written to VT_DETAIL_HTML.
"""
from __future__ import annotations

import base64
import html
import inspect
import json
import math
import re
import os
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Any, Dict, List, Optional

# Import the framework's own trending code - same source/math as the UI.
try:
    from app.services import target_load_trending_per_column as pc_svc
    import app.database as db_svc
    from app.database import set_current_env
except Exception as exc:
    print(f"<!-- fatal: could not import framework code: {exc} -->", file=sys.stderr)
    raise

_VT_ENV = os.environ.get("VT_ENV", "PROD").upper()
try:
    set_current_env(_VT_ENV)
    print(f"<!-- current env set to {_VT_ENV} -->", file=sys.stderr)
except Exception as exc:
    print(f"<!-- WARN: could not set env to {_VT_ENV}: {exc} -->", file=sys.stderr)


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


TABLES_CONF = _env("VT_TABLES_CONF")
# DAYS is the visible reporting window; BASELINE_DAYS is the anomaly lookback.
DAYS = max(1, _env_int("VT_DAYS", 7))
BASELINE_DAYS = max(DAYS, _env_int("VT_BASELINE_DAYS", 30))
# Query enough target history to give each of the visible DAYS a full prior
# BASELINE_DAYS window. Example: 7-day report + 30-day baseline => 37 days.
SOURCE_DAYS = BASELINE_DAYS + DAYS
BASELINE_MIN_OBSERVATIONS = max(1, _env_int("VT_BASELINE_MIN_OBSERVATIONS", 5))
MODE = _env("VT_MODE", "daily")
MAX_PARALLEL = _env_int("VT_MAX_PARALLEL", 5)
CONNECTION = _env("VT_CONNECTION", "CHARTER_PEDW")
TIMEZONE = _env("VT_TIMEZONE", "America/New_York")
AUDIT_HISTORY_ENABLED = _env("VT_AUDIT_HISTORY_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")
AUDIT_REQUIRED = _env("VT_AUDIT_REQUIRED", "1").strip().lower() not in ("0", "false", "no", "off")
AUDIT_LOOKBACK_DAYS = max(1, _env_int("VT_AUDIT_LOOKBACK_DAYS", 30))
AUDIT_TABLE = _env("VT_AUDIT_TABLE", "CHARTER.INFA_PROCESS_EXEC_AUDIT").strip().upper()
DETAIL_HTML = _env("VT_DETAIL_HTML", f"/tmp/vt_detail_{datetime.now():%Y%m%d}.html")
DETAIL_REPORT_URL = _env("VT_DETAIL_REPORT_URL", "").strip()
PAGE_SIZE = max(1, _env_int("VT_DETAIL_PAGE_SIZE", 1))
CHART_MAX_SERIES = max(1, min(12, _env_int("VT_CHART_MAX_SERIES", 6)))
# Fluctuation threshold is an absolute percentage-point change between consecutive
# VALID data observations for the same column/metric. No-row dates are ignored here
# so the chart's visual 0% baseline does not create false alerts.
FLUCTUATION_THRESHOLD_PCT = max(0.0, _env_float("VT_FLUCTUATION_THRESHOLD_PCT", 10.0))
FLUCTUATION_SUMMARY_LIMIT = max(3, min(20, _env_int("VT_FLUCTUATION_SUMMARY_LIMIT", 8)))
EXEC_PEAK_WATCH_PCT = max(10.0, _env_float("VT_EXEC_PEAK_WATCH_PCT", 90.0))
EXEC_PEAK_WATCH_LIMIT = max(0, min(5, _env_int("VT_EXEC_PEAK_WATCH_LIMIT", 3)))
BRAND_NAME = _env("VT_BRAND_NAME", "Spectrum")
BRAND_TAGLINE = _env("VT_BRAND_TAGLINE", "CHARTER")
REPORT_NAME = _env("VT_REPORT_NAME", "EDIE Column-Level Volume Trending Report")
BRAND_NAVY = _env("VT_BRAND_NAVY", "#061A2D")
BRAND_BLUE = _env("VT_BRAND_BLUE", "#0073D1")
BRAND_GREEN = _env("VT_BRAND_GREEN", "#67C93D")
BRAND_CYAN = _env("VT_BRAND_CYAN", "#00C7F2")
BRAND_VIOLET = _env("VT_BRAND_VIOLET", "#7259FF")
ASSET_DIR = Path(__file__).resolve().parent / "assets"
PULSE_GIF = ASSET_DIR / "spectrum_pulse.gif"
WAVE_GIF = ASSET_DIR / "data_wave.gif"
FAILED_GIF = ASSET_DIR / "failed_pulse.gif"

# Existing matrix thresholds retained from the original report.
GREEN_MAX = 2.0
AMBER_MAX = 10.0


def read_tables_conf(path: str) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"tables config not found: {path}")

    for ln_num, raw in enumerate(p.read_text().splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue

        # Preferred full format:
        # charter.labor_snapshot,SNAPSHOT_DT,thresholds=null:10;neg:10;zero:10;rows:10
        #
        # Backward-compatible shorthand:
        # labor_snapshot: null=10;neg=10;zero=10;rows=10
        #
        # Shorthand defaults to CHARTER.<table> and SNAPSHOT_DT.
        shorthand = False
        shorthand_thresholds = ""
        parts = [x.strip() for x in line.split(",")]

        if len(parts) < 2:
            m = re.fullmatch(r"([A-Za-z0-9_$#.]+)\s*:\s*(.+)", line)
            if not m:
                print(f"<!-- warn: line {ln_num} malformed, skipped: {raw!r} -->", file=sys.stderr)
                continue

            shorthand = True
            schema_table = m.group(1).strip()
            shorthand_thresholds = m.group(2).strip()

            if "." not in schema_table:
                schema_table = f"CHARTER.{schema_table}"

            schema, table = schema_table.split(".", 1)
            date_col = "SNAPSHOT_DT"

            print(
                f"<!-- config shorthand line {ln_num}: {schema_table},{date_col} -->",
                file=sys.stderr,
            )
        else:
            schema_table = parts[0]
            if "." not in schema_table:
                print(f"<!-- warn: line {ln_num} needs schema.table, got {schema_table!r} -->", file=sys.stderr)
                continue
            schema, table = schema_table.split(".", 1)
            date_col = parts[1]

        cols_override: Optional[List[str]] = None
        threshold_overrides: Dict[str, float] = {}
        no_data_check = True

        threshold_aliases = {
            "null": "Null",
            "neg": "Negative",
            "negative": "Negative",
            "zero": "Zero",
            "rows": "Rows",
            "row": "Rows",
        }

        def parse_thresholds(raw_thresholds: str) -> None:
            for token in raw_thresholds.split(";"):
                token = token.strip()
                if not token:
                    continue

                # Preferred format uses metric:value.
                # Shorthand also accepts metric=value.
                if ":" in token:
                    raw_metric, raw_value = [x.strip() for x in token.split(":", 1)]
                elif "=" in token:
                    raw_metric, raw_value = [x.strip() for x in token.split("=", 1)]
                else:
                    print(
                        f"<!-- warn: line {ln_num} threshold token malformed, ignored: {token!r} -->",
                        file=sys.stderr,
                    )
                    continue

                metric = threshold_aliases.get(raw_metric.lower())
                if not metric:
                    print(
                        f"<!-- warn: line {ln_num} unknown threshold metric, ignored: {raw_metric!r} -->",
                        file=sys.stderr,
                    )
                    continue

                try:
                    value = float(raw_value)
                except ValueError:
                    print(
                        f"<!-- warn: line {ln_num} invalid threshold value, ignored: {token!r} -->",
                        file=sys.stderr,
                    )
                    continue

                if value < 0:
                    print(
                        f"<!-- warn: line {ln_num} negative threshold ignored: {token!r} -->",
                        file=sys.stderr,
                    )
                    continue

                threshold_overrides[metric] = value

        if shorthand:
            parse_thresholds(shorthand_thresholds)
        else:
            for extra in parts[2:]:
                extra = extra.strip()
                extra_lower = extra.lower()

                if extra_lower.startswith("columns="):
                    cols_override = [
                        c.strip().upper()
                        for c in extra[len("columns="):].split(";")
                        if c.strip()
                    ]
                elif extra_lower.startswith("no_data_check="):
                    raw_value = extra.split("=", 1)[1].strip().lower()
                    if raw_value in ("off", "false", "0", "no", "skip", "exclude"):
                        no_data_check = False
                    elif raw_value in ("on", "true", "1", "yes", "include"):
                        no_data_check = True
                    else:
                        print(
                            f"<!-- warn: line {ln_num} invalid no_data_check value, using ON: {raw_value!r} -->",
                            file=sys.stderr,
                        )
                elif extra_lower.startswith("thresholds="):
                    parse_thresholds(extra.split("=", 1)[1])

        entries.append({
            "schema": schema.upper(),
            "table": table.upper(),
            "date_column": date_col.upper(),
            "columns_override": cols_override,
            "threshold_overrides": threshold_overrides,
            "no_data_check": no_data_check,
            "display_name": schema_table.lower(),
        })
    return entries


def _today_iso() -> str:
    try:
        return datetime.now(ZoneInfo(TIMEZONE)).date().isoformat()
    except Exception:
        return datetime.now().date().isoformat()


def _coerce_date_iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if hasattr(value, "date") and callable(getattr(value, "date")):
        try:
            return value.date().isoformat()
        except Exception:
            pass
    s = str(value).strip()
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return s[:10]
    return None


def _normalize_query_rows(result: Any) -> List[Dict[str, Any]]:
    if result is None:
        return []
    if hasattr(result, "to_dict"):
        try:
            rows = result.to_dict(orient="records")
            return [{str(k).upper(): v for k, v in row.items()} for row in rows]
        except Exception:
            pass
    if isinstance(result, dict):
        for key in ("rows", "data", "results", "result", "items"):
            value = result.get(key)
            if isinstance(value, list):
                return _normalize_query_rows(value)
        return [{str(k).upper(): v for k, v in result.items()}]
    if isinstance(result, (list, tuple)):
        if not result:
            return []
        if isinstance(result[0], dict):
            return [{str(k).upper(): v for k, v in row.items()} for row in result]
        return []
    if hasattr(result, "description") and hasattr(result, "fetchall"):
        try:
            cols = [str(d[0]).upper() for d in result.description]
            return [dict(zip(cols, row)) for row in result.fetchall()]
        except Exception:
            return []
    return []


def _call_query_function(fn: Any, sql: str) -> Optional[List[Dict[str, Any]]]:
    try:
        sig = inspect.signature(fn)
    except Exception:
        sig = None

    if sig is not None:
        kwargs: Dict[str, Any] = {}
        unknown_required = []
        for name, param in sig.parameters.items():
            lname = name.lower()
            if lname in ("sql", "query", "statement", "stmt"):
                kwargs[name] = sql
            elif lname in ("connection", "connection_name", "conn_name", "db_name", "database"):
                kwargs[name] = CONNECTION
            elif lname in ("params", "parameters", "binds", "bind_params"):
                kwargs[name] = {}
            elif param.default is inspect._empty and param.kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            ):
                unknown_required.append(name)
        if not unknown_required and kwargs:
            try:
                return _normalize_query_rows(fn(**kwargs))
            except TypeError:
                pass

    for args in ((sql, CONNECTION), (CONNECTION, sql), (sql,)):
        try:
            return _normalize_query_rows(fn(*args))
        except TypeError:
            continue
    return None


def _connection_from_factory(fn: Any) -> Any:
    """Return the connection resource exposed by the framework factory.

    Some cox_eh database helpers are @contextmanager functions and therefore
    return a _GeneratorContextManager rather than a raw Oracle connection.
    Leave that wrapper intact here; _framework_select will enter/exit it safely.
    """
    attempts = [
        ((), {"connection": CONNECTION}),
        ((), {"connection_name": CONNECTION}),
        ((), {"name": CONNECTION}),
        ((CONNECTION,), {}),
        ((), {}),
    ]
    for args, kwargs in attempts:
        try:
            obj = fn(*args, **kwargs)
            # Plain generator dependency (not @contextmanager).
            if (
                hasattr(obj, "__next__")
                and not (hasattr(obj, "__enter__") and hasattr(obj, "__exit__"))
            ):
                obj = next(obj)
            return obj
        except TypeError:
            continue
    return None


def _select_from_connection(conn: Any, sql: str) -> List[Dict[str, Any]]:
    """Execute one SELECT using a raw DB-API style Oracle connection."""
    if conn is None or not hasattr(conn, "cursor"):
        raise TypeError(
            f"framework connection object {type(conn).__name__!s} does not expose cursor()"
        )

    cursor = conn.cursor()
    try:
        cursor.execute(sql)
        cols = [str(d[0]).upper() for d in cursor.description]
        return [dict(zip(cols, row)) for row in cursor.fetchall()]
    finally:
        try:
            cursor.close()
        except Exception:
            pass


def _framework_select(sql: str) -> List[Dict[str, Any]]:
    """Run a SELECT through the same framework/PEDW connection already used by this report."""
    errors: List[str] = []

    # First prefer any framework query helper if one exists.
    for module in (pc_svc, db_svc):
        for name in (
            "execute_query", "_execute_query", "run_query", "fetch_all",
            "query", "query_db", "execute_sql", "select_rows",
        ):
            fn = getattr(module, name, None)
            if not callable(fn):
                continue
            try:
                rows = _call_query_function(fn, sql)
                if rows is not None:
                    print(
                        f"<!-- audit query via {module.__name__}.{name}: {len(rows)} rows -->",
                        file=sys.stderr,
                    )
                    return rows
            except Exception as exc:
                errors.append(f"{module.__name__}.{name}: {exc}")

    # Otherwise use the framework's connection factory. Support both:
    #   * raw DB-API Oracle connections, and
    #   * @contextmanager factories returning _GeneratorContextManager.
    for name in ("get_connection", "get_db_connection", "connect", "create_connection", "open_connection"):
        fn = getattr(db_svc, name, None)
        if not callable(fn):
            continue

        resource = None
        try:
            resource = _connection_from_factory(fn)
            if resource is None:
                continue

            if hasattr(resource, "__enter__") and hasattr(resource, "__exit__"):
                with resource as conn:
                    rows = _select_from_connection(conn, sql)
                print(
                    f"<!-- audit query via app.database.{name} context manager: {len(rows)} rows -->",
                    file=sys.stderr,
                )
                return rows

            rows = _select_from_connection(resource, sql)
            print(
                f"<!-- audit query via app.database.{name}: {len(rows)} rows -->",
                file=sys.stderr,
            )
            return rows

        except Exception as exc:
            errors.append(f"app.database.{name}: {exc}")

    detail = " | ".join(errors[-5:]) if errors else "no compatible framework query helper was exposed"
    raise RuntimeError(
        f"Unable to query {AUDIT_TABLE} through the existing {CONNECTION} connection: {detail}"
    )


def _safe_audit_table_name() -> str:
    if not re.fullmatch(r"[A-Z0-9_$#]+\.[A-Z0-9_$#]+", AUDIT_TABLE):
        raise ValueError(f"Invalid VT_AUDIT_TABLE: {AUDIT_TABLE!r}")
    return AUDIT_TABLE


def load_audit_context(entries: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Resolve workflows and history snapshot dates from the last 30 audit days."""
    context: Dict[str, Dict[str, Any]] = {}
    for entry in entries:
        context[entry["display_name"]] = {
            "workflows": [],
            "history_workflows": [],
            "history_dates": [],
            "excluded_history_dates": [],
            "history_today": False,
            "history_today_workflows": [],
            "history_today_target_count": None,
            "audit_rows": 0,
            "audit_error": None,
        }

    if not AUDIT_HISTORY_ENABLED:
        return context

    targets = []
    table_names = []
    for entry in entries:
        targets.extend([
            f'{entry["schema"]}.{entry["table"]}'.upper(),
            entry["table"].upper(),
        ])
        table_names.append(entry["table"].upper())
    targets = sorted(set(targets))
    table_names = sorted(set(table_names), key=lambda x: (-len(x), x))
    literals = ",".join("'" + t.replace("'", "''") + "'" for t in targets)

    # Exact matches capture final target/DQ rows such as CHARTER.ACCOUNT.
    # Regex token matches capture audit stages such as ACCOUNT_INT,
    # account_daily_YYYYMMDD... and ct-prod:account_daily_... . The token must
    # begin at the string start or after ':'/'/' so ACCOUNT does not match
    # BUSINESS_ACCOUNT or SUB_ACCOUNT.
    token_predicates = " OR ".join(
        "REGEXP_LIKE(UPPER(TRIM(TARGETNAME)), '(^|[:/])"
        + re.escape(table_name).replace("\\_", "_")
        + "(_|[.]|$)')"
        for table_name in table_names
    )

    sql = f"""
SELECT
    RUN_ID, JOB_NM, MAPPING_NM, WORKFLOW_NM, START_DTTM, END_DTTM,
    STATUS, REJECT_COUNT, TARGET_COUNT, TARGETNAME, FILE_SIZE, STAGE,
    ERROR_MSG, CREATED_DTTM, UPDATED_DTTM
FROM {_safe_audit_table_name()}
WHERE CREATED_DTTM >= SYSDATE - {int(AUDIT_LOOKBACK_DAYS)}
  AND (
        UPPER(TRIM(TARGETNAME)) IN ({literals})
        OR {token_predicates}
      )
ORDER BY CREATED_DTTM
""".strip()

    try:
        rows = _framework_select(sql)
    except Exception as exc:
        if AUDIT_REQUIRED:
            raise
        msg = str(exc)
        print(f"<!-- WARN audit history unavailable: {msg} -->", file=sys.stderr)
        for item in context.values():
            item["audit_error"] = msg
        return context

    exact_match_map: Dict[str, str] = {}
    entry_matchers = []
    for entry in entries:
        key = entry["display_name"]
        table_name = entry["table"].upper()
        exact_match_map[f'{entry["schema"]}.{table_name}'.upper()] = key
        exact_match_map[table_name] = key
        entry_matchers.append((len(table_name), table_name, key))
    entry_matchers.sort(reverse=True)

    def match_target(raw_target: Any) -> Optional[str]:
        target = str(raw_target or "").strip().upper()
        if not target:
            return None
        exact = exact_match_map.get(target)
        if exact:
            return exact

        # Strip directories/protocol/bucket prefixes and compare the last token.
        tail = re.split(r"[:/]", target)[-1]
        for _length, table_name, key in entry_matchers:
            if (
                tail == table_name
                or tail.startswith(table_name + "_")
                or tail.startswith(table_name + ".")
            ):
                return key
        return None

    today = _today_iso()
    seen_wf = {k: set() for k in context}
    seen_hist_wf = {k: set() for k in context}
    hist_dates = {k: set() for k in context}
    today_hist_wf = {k: set() for k in context}

    for row in rows:
        target = str(row.get("TARGETNAME") or "").strip().upper()
        key = match_target(target)
        if not key:
            continue

        item = context[key]
        item["audit_rows"] += 1
        workflow = str(row.get("WORKFLOW_NM") or "").strip()
        if workflow:
            seen_wf[key].add(workflow)

        is_history = "HIST" in workflow.upper() or "HISTORY" in workflow.upper()
        if not is_history:
            continue
        if workflow:
            seen_hist_wf[key].add(workflow)

        status = str(row.get("STATUS") or "").strip().upper()
        if status and status not in ("SUCCESS", "SUCCEEDED", "COMPLETED"):
            continue

        snapshot_date = _coerce_date_iso(row.get("START_DTTM"))
        if not snapshot_date:
            continue
        hist_dates[key].add(snapshot_date)

        if snapshot_date == today:
            item["history_today"] = True
            if workflow:
                today_hist_wf[key].add(workflow)
            try:
                count = int(row.get("TARGET_COUNT")) if row.get("TARGET_COUNT") is not None else None
            except (TypeError, ValueError):
                count = None
            if count is not None:
                prev = item.get("history_today_target_count")
                if prev is None or count > prev:
                    item["history_today_target_count"] = count

    for key, item in context.items():
        item["workflows"] = sorted(seen_wf[key], key=str.lower)
        item["history_workflows"] = sorted(seen_hist_wf[key], key=str.lower)
        item["history_dates"] = sorted(hist_dates[key])
        # All history dates are removed from the baseline. Today's history date
        # can still be the current/report point when history ran today.
        item["excluded_history_dates"] = sorted(hist_dates[key])
        item["history_today_workflows"] = sorted(today_hist_wf[key], key=str.lower)

    return context


def _bucket_day_iso(bucket: Dict[str, Any]) -> Optional[str]:
    return _coerce_date_iso(bucket.get("day"))


def apply_audit_and_reporting_window(
    results: List[Dict[str, Any]],
    audit_context: Dict[str, Dict[str, Any]],
) -> None:
    """Keep 30-day source series for baselines and expose only the report window."""
    today = _today_iso()
    for res in results:
        key = res.get("entry", {}).get("display_name", "")
        audit = audit_context.get(key) or {
            "workflows": [], "history_workflows": [], "history_dates": [],
            "excluded_history_dates": [], "history_today": False,
            "history_today_workflows": [], "history_today_target_count": None,
            "audit_rows": 0, "audit_error": None,
        }
        res["audit_context"] = audit

        if not res.get("ok"):
            res["baseline_series"] = []
            continue

        data = res.get("data") or {}
        full_series = list(data.get("series") or [])
        res["baseline_series"] = full_series

        if audit.get("history_today"):
            display_series = [b for b in full_series if _bucket_day_iso(b) == today]
        else:
            display_series = full_series[-DAYS:]

        data["series"] = display_series
        res["bucket_count"] = len(display_series)

        latest_count = None
        latest_day = None
        total_count = 0
        for bucket in display_series:
            try:
                n = int(bucket.get("__rows") or 0)
            except (TypeError, ValueError):
                continue
            total_count += max(n, 0)
        for bucket in reversed(display_series):
            try:
                n = int(bucket.get("__rows") or 0)
            except (TypeError, ValueError):
                continue
            if n > 0:
                latest_count = n
                latest_day = bucket.get("day")
                break
        res["row_count"] = latest_count
        res["row_count_day"] = latest_day
        res["row_count_total"] = total_count


def _eligible_baseline_series(res: Dict[str, Any]) -> List[Dict[str, Any]]:
    audit = res.get("audit_context") or {}
    excluded = set(str(x) for x in (audit.get("excluded_history_dates") or []))
    return [
        bucket for bucket in (res.get("baseline_series") or [])
        if _bucket_day_iso(bucket) not in excluded
    ]

def _prior_calendar_baseline_values(
    history_values: List[tuple],
    current_day_iso: str,
) -> List[float]:
    """Eligible values from the exact prior BASELINE_DAYS calendar window.

    Example for 2026-09-18 with BASELINE_DAYS=30:
      include 2026-08-19 through 2026-09-17
      exclude 2026-09-18 itself.

    History/backfill dates have already been removed by
    _eligible_baseline_series(). Missing/no-data observations are naturally
    absent, so baseline_observations can be fewer than 30.
    """
    try:
        current_date = datetime.strptime(current_day_iso, "%Y-%m-%d").date()
    except Exception:
        return []

    start_date = current_date - timedelta(days=BASELINE_DAYS)
    values: List[float] = []

    for hist_day, value in history_values:
        try:
            hist_date = datetime.strptime(str(hist_day), "%Y-%m-%d").date()
        except Exception:
            continue
        if start_date <= hist_date < current_date:
            values.append(value)

    return values




def gather_one(entry: Dict[str, Any]) -> Dict[str, Any]:
    t0 = time.time()
    schema = entry["schema"]
    table = entry["table"]
    date_col = entry["date_column"]
    try:
        if entry["columns_override"]:
            columns = entry["columns_override"]
        else:
            cols_meta = pc_svc.list_value_columns(schema, table, connection=CONNECTION)
            if isinstance(cols_meta, dict) and "columns" in cols_meta:
                cols_meta = cols_meta["columns"]
            columns = []
            for c in cols_meta:
                if isinstance(c, dict):
                    n = c.get("name") or c.get("column_name")
                    if n:
                        columns.append(n)
                elif isinstance(c, str):
                    columns.append(c)
            if not columns:
                raise RuntimeError("no trendable columns found")

        if len(columns) > 400:
            columns = columns[:400]

        data = pc_svc.build_per_column_trend(
            schema,
            table,
            date_column=date_col,
            columns=columns,
            days=SOURCE_DAYS,
            connection=CONNECTION,
            mode=MODE,
        )

        series = data.get("series") if isinstance(data, dict) else None
        cols_in_result = data.get("columns") if isinstance(data, dict) else None
        bucket_count = len(series) if series else 0
        col_count = len(cols_in_result) if cols_in_result else len(columns)
        # Row Count shown in the report is the latest AVAILABLE row volume.
        # A trailing calendar bucket with 0 rows is treated as "no data for that day"
        # rather than making the report look like the table itself has zero rows.
        latest_row_count = None
        latest_row_count_day = None
        total_row_count = 0
        if series:
            for bucket in series:
                raw_rows = bucket.get("__rows")
                if raw_rows is None:
                    continue
                try:
                    nrows = int(raw_rows)
                except (TypeError, ValueError):
                    continue
                total_row_count += max(nrows, 0)
            for bucket in reversed(series):
                raw_rows = bucket.get("__rows")
                if raw_rows is None:
                    continue
                try:
                    nrows = int(raw_rows)
                except (TypeError, ValueError):
                    continue
                if nrows > 0:
                    latest_row_count = nrows
                    latest_row_count_day = bucket.get("day")
                    break

        return {
            "entry": entry,
            "ok": True,
            "error": None,
            "data": data,
            "elapsed_s": round(time.time() - t0, 2),
            "column_count": col_count,
            "bucket_count": bucket_count,
            "row_count": latest_row_count,
            "row_count_day": latest_row_count_day,
            "row_count_total": total_row_count,
        }
    except Exception as exc:  # noqa: BLE001
        print(f"<!-- error {schema}.{table}: {exc} -->", file=sys.stderr)
        print(traceback.format_exc(), file=sys.stderr)
        return {
            "entry": entry,
            "ok": False,
            "error": str(exc),
            "data": None,
            "elapsed_s": round(time.time() - t0, 2),
            "column_count": 0,
            "bucket_count": 0,
            "row_count": None,
            "row_count_day": None,
            "row_count_total": None,
        }


def _short_date(d: Any) -> str:
    s = str(d)
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return s[5:10]
    return s[-5:] if len(s) >= 5 else s


def _anchor_for(entry: Dict[str, Any]) -> str:
    return "tbl_" + entry["display_name"].replace(".", "_").replace("-", "_")


def _iter_metric_values(columns_meta: List[Dict[str, Any]], series: List[Dict[str, Any]]):
    """Yield (metric, column, day, pct) using the same denominators as the UI."""
    for bucket in series:
        total = bucket.get("__rows", 0) or 0
        day = bucket.get("day")
        for col in columns_meta:
            name = col.get("name", "?")
            kind = col.get("kind", "")
            not_null = bucket.get(f"{name}_notnull", 0) or 0
            nulls = bucket.get(f"{name}_nulls", 0) or 0
            if total:
                yield ("Null", name, day, 100.0 * nulls / total)
            if kind == "numeric" and not_null:
                negs = bucket.get(f"{name}_negs", 0) or 0
                zeros = bucket.get(f"{name}_zeros", 0) or 0
                yield ("Negative", name, day, 100.0 * negs / not_null)
                yield ("Zero", name, day, 100.0 * zeros / not_null)


def summarize_result(res: Dict[str, Any]) -> Dict[str, Any]:
    if not res["ok"]:
        return {
            "status": "FAILED",
            "status_rank": 0,
            "red_cells": 0,
            "amber_cells": 0,
            "peak_pct": None,
            "peak_metric": "Error",
            "peak_column": "-",
            "peak_day": "-",
            "latest_day": "-",
        }

    data = res.get("data") or {}
    columns_meta = data.get("columns") or []
    series = data.get("series") or []
    red = amber = 0
    peak = -1.0
    peak_metric = peak_col = peak_day = "-"
    for metric, col, day, pct in _iter_metric_values(columns_meta, series):
        if pct >= AMBER_MAX:
            red += 1
        elif pct >= GREEN_MAX:
            amber += 1
        if pct > peak:
            peak = pct
            peak_metric, peak_col, peak_day = metric, col, str(day)

    return {
        "status": "COMPLETE",
        "status_rank": 1,
        "red_cells": red,
        "amber_cells": amber,
        "peak_pct": None if peak < 0 else peak,
        "peak_metric": peak_metric,
        "peak_column": peak_col,
        "peak_day": peak_day,
        "latest_day": str(series[-1].get("day")) if series else "-",
    }


def _metric_threshold(res_or_entry: Dict[str, Any], metric: str) -> float:
    """Resolve an object/metric threshold with the global value as fallback."""
    if "entry" in res_or_entry:
        entry = res_or_entry.get("entry") or {}
    else:
        entry = res_or_entry or {}
    overrides = entry.get("threshold_overrides") or {}
    try:
        return max(0.0, float(overrides.get(metric, FLUCTUATION_THRESHOLD_PCT)))
    except (TypeError, ValueError):
        return FLUCTUATION_THRESHOLD_PCT


def _profile_threshold_text(entry: Dict[str, Any]) -> str:
    """Human-readable per-object profile thresholds."""
    n = _metric_threshold(entry, "Null")
    g = _metric_threshold(entry, "Negative")
    z = _metric_threshold(entry, "Zero")
    if abs(n - g) < 1e-9 and abs(n - z) < 1e-9:
        return f"rise ≥ {n:g} percentage points"
    return (
        f"Null rise ≥ {n:g} · Negative rise ≥ {g:g} · "
        f"Zero rise ≥ {z:g} percentage points"
    )


def _rows_threshold_text(entry: Dict[str, Any]) -> str:
    return f"row-count rise/fall ≥ {_metric_threshold(entry, 'Rows'):g}%"


def detect_fluctuations(res: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Compare visible profile metrics with the exact prior 30-calendar-day average.

    For each visible report date, the baseline uses up to BASELINE_DAYS earlier
    observations for the same column/metric. History/backfill dates identified
    from the audit table are excluded. Today's history point can still be
    evaluated as the current point, but it is never part of its own baseline.
    """
    if not res.get("ok"):
        return []

    data = res.get("data") or {}
    columns_meta = data.get("columns") or []
    display_series = data.get("series") or []
    baseline_series = _eligible_baseline_series(res)

    audit = res.get("audit_context") or {}
    excluded = set(str(x) for x in (audit.get("excluded_history_dates") or []))
    today = _today_iso()
    allow_today_history = bool(audit.get("history_today"))

    baseline_grouped: Dict[tuple, List[tuple]] = {}
    for metric, column, day, pct in _iter_metric_values(columns_meta, baseline_series):
        day_iso = _coerce_date_iso(day)
        if not day_iso:
            continue
        baseline_grouped.setdefault((metric, str(column)), []).append((day_iso, float(pct)))

    for values in baseline_grouped.values():
        values.sort(key=lambda x: x[0])

    current_grouped: Dict[tuple, List[tuple]] = {}
    for metric, column, day, pct in _iter_metric_values(columns_meta, display_series):
        day_iso = _coerce_date_iso(day) or str(day)
        current_grouped.setdefault((metric, str(column)), []).append((day_iso, float(pct)))

    alerts: List[Dict[str, Any]] = []
    for key, current_values in current_grouped.items():
        metric, column = key
        history_values = baseline_grouped.get(key) or []
        threshold = _metric_threshold(res, metric)

        for day_iso, pct in current_values:
            if day_iso in excluded and not (allow_today_history and day_iso == today):
                continue

            prior = _prior_calendar_baseline_values(history_values, day_iso)
            if len(prior) < BASELINE_MIN_OBSERVATIONS:
                continue

            baseline_avg = sum(prior) / len(prior)
            delta = pct - baseline_avg
            if abs(delta) + 1e-9 < threshold:
                continue

            alerts.append({
                "metric": metric,
                "column": column,
                "from_day": "30D AVG",
                "to_day": day_iso,
                "from_pct": baseline_avg,
                "to_pct": pct,
                "baseline_avg": baseline_avg,
                "baseline_observations": len(prior),
                "delta_pct": delta,
                "abs_delta_pct": abs(delta),
                "threshold": threshold,
            })

    alerts.sort(
        key=lambda a: (a["abs_delta_pct"], a["column"], a["metric"]),
        reverse=True,
    )
    return alerts


def detect_row_count_changes(res: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Compare visible row counts with the exact prior 30-calendar-day average."""
    if not res.get("ok"):
        return []

    threshold = _metric_threshold(res, "Rows")
    data = res.get("data") or {}
    columns_meta = data.get("columns") or []
    display_series = data.get("series") or []
    baseline_series = _eligible_baseline_series(res)

    audit = res.get("audit_context") or {}
    excluded = set(str(x) for x in (audit.get("excluded_history_dates") or []))
    today = _today_iso()
    allow_today_history = bool(audit.get("history_today"))

    row_defs = [("TOTAL_ROWS", "__rows")]
    row_defs.extend((str(c.get("name", "?")), f'{c.get("name", "?")}_notnull') for c in columns_meta)

    alerts: List[Dict[str, Any]] = []

    for row_name, key in row_defs:
        history_values: List[tuple] = []
        for bucket in baseline_series:
            day_iso = _bucket_day_iso(bucket)
            if not day_iso:
                continue
            try:
                total_rows = int(bucket.get("__rows") or 0)
            except Exception:
                total_rows = 0
            # Zero-row calendar buckets mean no usable table load for baseline.
            if total_rows <= 0:
                continue
            try:
                value = int(bucket.get(key) or 0)
            except Exception:
                continue
            history_values.append((day_iso, value))
        history_values.sort(key=lambda x: x[0])

        for bucket in display_series:
            day = str(bucket.get("day"))
            day_iso = _coerce_date_iso(day) or day
            if day_iso in excluded and not (allow_today_history and day_iso == today):
                continue

            try:
                count = int(bucket.get(key) or 0)
            except Exception:
                continue

            prior = _prior_calendar_baseline_values(history_values, day_iso)
            if len(prior) < BASELINE_MIN_OBSERVATIONS:
                continue

            baseline_avg = sum(prior) / len(prior)

            if baseline_avg == 0:
                if count == 0:
                    continue
                alerts.append({
                    "row_name": row_name,
                    "from_day": "30D AVG",
                    "to_day": day_iso,
                    "from_count": 0,
                    "to_count": count,
                    "baseline_count": 0.0,
                    "baseline_observations": len(prior),
                    "delta_pct": None,
                    "direction": "RISE",
                    "abs_delta_pct": float("inf"),
                    "from_zero": True,
                    "threshold": threshold,
                })
                continue

            delta_pct = 100.0 * (count - baseline_avg) / baseline_avg
            if abs(delta_pct) + 1e-9 < threshold:
                continue

            alerts.append({
                "row_name": row_name,
                "from_day": "30D AVG",
                "to_day": day_iso,
                "from_count": int(round(baseline_avg)),
                "to_count": count,
                "baseline_count": baseline_avg,
                "baseline_observations": len(prior),
                "delta_pct": delta_pct,
                "direction": "RISE" if delta_pct > 0 else "FALL",
                "abs_delta_pct": abs(delta_pct),
                "from_zero": False,
                "threshold": threshold,
            })

    alerts.sort(
        key=lambda a: (
            1 if a.get("from_zero") else 0,
            float(a.get("abs_delta_pct") or 0.0),
            str(a.get("row_name")),
        ),
        reverse=True,
    )
    return alerts


def enrich_results(results: List[Dict[str, Any]]) -> None:
    for res in results:
        res["summary"] = summarize_result(res)

        # Existing email/report-wide logic stays unchanged.
        res["fluctuations"] = detect_fluctuations(res)
        res["fluctuation_count"] = len(res["fluctuations"])

        # Detailed HTML profile matrices: highlight only upward changes.
        res["html_metric_rise_alerts"] = [
            a for a in (res["fluctuations"] or [])
            if float(a.get("delta_pct") or 0.0) > 0
        ]

        # Detailed HTML ROWS table: detect both upward and downward changes.
        res["row_count_alerts"] = detect_row_count_changes(res)
        res["row_total_alerts"] = [
            a for a in res["row_count_alerts"] if a.get("row_name") == "TOTAL_ROWS"
        ]

        # Canonical REVIEW count used everywhere in HTML and email.
        # It intentionally includes:
        #   * column-level Null/Negative/Zero rise alerts, and
        #   * TOTAL_ROWS rise/fall alerts.
        # Per-column ROWS matrix alerts remain visible in the ROWS matrix but
        # are not added to this concise object-level REVIEW count.
        res["review_profile_alert_count"] = len(res["html_metric_rise_alerts"])
        res["review_row_alert_count"] = len(res["row_total_alerts"])
        res["review_alert_count"] = (
            res["review_profile_alert_count"] + res["review_row_alert_count"]
        )
        # Backward-compatible alias used by the detailed HTML index/card.
        res["html_alert_count"] = res["review_alert_count"]


def _peak_text(res: Dict[str, Any]) -> str:
    s = res["summary"]
    if not res["ok"]:
        return html.escape(res.get("error") or "Query failed")
    if s["peak_pct"] is None:
        return "No percentage observations"
    return (
        f'{s["peak_metric"]} {s["peak_pct"]:.1f}% · '
        f'{html.escape(str(s["peak_column"]))} · {html.escape(_short_date(s["peak_day"]))}'
    )


def _asset_data_uri(path: Path, mime: str = "image/gif") -> str:
    try:
        return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")
    except Exception:
        return ""


def _report_metrics(res: Dict[str, Any]) -> Dict[str, Optional[float]]:
    peaks: Dict[str, Optional[float]] = {"Null": None, "Negative": None, "Zero": None}
    if not res.get("ok"):
        return peaks
    data = res.get("data") or {}
    columns_meta = data.get("columns") or []
    series = data.get("series") or []
    for metric, _col, _day, pct in _iter_metric_values(columns_meta, series):
        cur = peaks.get(metric)
        if cur is None or pct > cur:
            peaks[metric] = pct
    return peaks


def _email_pct_cell(value: Optional[float]) -> str:
    if value is None:
        return '<td align="center" style="padding:9px 6px;border-bottom:1px solid #DCE6EF;color:#758698;font-size:11px;">—</td>'
    if value >= AMBER_MAX:
        bg, fg, border = "#FFE7EA", "#B42335", "#FF9AA6"
    elif value >= GREEN_MAX:
        bg, fg, border = "#FFF2CF", "#8A5A00", "#F2C45C"
    else:
        bg, fg, border = "#E9F8EF", "#176B43", "#97D8B4"
    return (
        '<td align="center" style="padding:7px 5px;border-bottom:1px solid #DCE6EF;">'
        f'<span style="display:inline-block;min-width:48px;padding:4px 7px;border-radius:14px;background:{bg};color:{fg};border:1px solid {border};font-family:Segoe UI,Arial,sans-serif;font-size:10px;line-height:12px;font-weight:700;letter-spacing:0;font-variant-numeric:tabular-nums;box-shadow:0 0 10px {border};">{value:.1f}%</span>'
        '</td>'
    )


def _fmt_row_count(value: Any) -> str:
    if value is None:
        return "—"
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return html.escape(str(value))


def _compact_count(value: int) -> str:
    n = float(value)
    if abs(n) >= 1_000_000_000:
        return f"{n / 1_000_000_000:.1f}B"
    if abs(n) >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if abs(n) >= 1_000:
        return f"{n / 1_000:.1f}K"
    return f"{int(n):,}"


def _all_fluctuation_alerts(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    alerts: List[Dict[str, Any]] = []
    for idx, res in enumerate(results):
        object_name = res.get("entry", {}).get("display_name", "?")
        for alert in res.get("fluctuations") or []:
            item = dict(alert)
            item["object"] = object_name
            item["object_index"] = idx
            alerts.append(item)
    alerts.sort(key=lambda a: a.get("abs_delta_pct", 0.0), reverse=True)
    return alerts


def _delta_text(delta: float) -> str:
    return f"{delta:+.1f} pp"


def _executive_object_name(name: Any) -> str:
    """Convert schema.table to a concise leadership-friendly display name."""
    raw = str(name or "Object")
    short = raw.split(".")[-1]
    return " ".join(part.upper() if part.upper() in {"CPE", "IVR", "LOB"} else part.capitalize()
                    for part in short.split("_"))


def _executive_highlights(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Leadership Highlights with overall row-volume movement prioritized first.

    Priority:
      1) query/report failure;
      2) unexpected no-data objects (unless no_data_check=off);
      3) TOTAL_ROWS rise/fall versus the 30-day baseline;
      4) column-level Null/Negative/Zero rises versus the 30-day baseline;
      5) contextual high-value watch items.

    If an object has both row-volume and column-level anomalies, it appears once
    and the overall row-volume signal is stated first.
    """
    failed_items: List[Dict[str, Any]] = []
    no_data_items: List[Dict[str, Any]] = []
    row_priority_items: List[Dict[str, Any]] = []
    column_only_items: List[Dict[str, Any]] = []
    watch_items: List[Dict[str, Any]] = []

    row_volume_object_count = 0
    column_change_object_count = 0

    for res in results:
        entry = res.get("entry") or {}
        object_name = str(entry.get("display_name") or "Object")
        friendly = _executive_object_name(object_name)

        if not res.get("ok"):
            failed_items.append({
                "kind": "FAILED",
                "object": object_name,
                "friendly": friendly,
                "message": "The report query did not complete. Technical review is required before the data can be assessed.",
                "score": 10_000.0,
            })
            continue

        total_rows = res.get("row_count_total")
        summary = res.get("summary") or {}
        has_no_data = total_rows == 0 or summary.get("peak_pct") is None

        if has_no_data:
            if entry.get("no_data_check", True):
                no_data_items.append({
                    "kind": "NO DATA",
                    "object": object_name,
                    "friendly": friendly,
                    "message": (
                        f"No usable rows were available in the {DAYS}-day reporting window. "
                        "Confirm whether data was expected for this object."
                    ),
                    "score": 9_000.0,
                })
            # Expected-empty objects configured with no_data_check=off are
            # deliberately omitted from Leadership Highlights.
            continue

        row_alerts = res.get("row_total_alerts") or []
        rise_alerts = res.get("html_metric_rise_alerts") or [
            a for a in (res.get("fluctuations") or [])
            if float(a.get("delta_pct") or 0.0) > 0
        ]

        if row_alerts:
            row_volume_object_count += 1
        if rise_alerts:
            column_change_object_count += 1

        if row_alerts or rise_alerts:
            parts: List[str] = []
            row_score = 0.0
            column_score = 0.0

            review_total = len(row_alerts) + len(rise_alerts)
            parts.append(
                f"Review alerts: {review_total} total "
                f"({len(row_alerts)} overall-volume, {len(rise_alerts)} column-level)."
            )

            # First priority in the interpretation: TOTAL_ROWS.
            if row_alerts:
                largest_row = max(
                    row_alerts,
                    key=lambda a: float("inf") if a.get("from_zero")
                    else float(a.get("abs_delta_pct") or 0.0),
                )
                count = len(row_alerts)
                current_rows = int(largest_row.get("to_count") or 0)
                baseline_rows = float(largest_row.get("baseline_count") or 0.0)
                day = _short_date(largest_row.get("to_day"))

                if largest_row.get("from_zero"):
                    anomaly_word = "anomaly" if count == 1 else "anomalies"
                    parts.append(
                        f"Overall data volume: {count} row-count {anomaly_word} versus the 30-day average. "
                        f"Largest on {day}: Overall Data Rows (↑ rise from zero)."
                    )
                    row_score = float("inf")
                else:
                    delta_pct = float(largest_row.get("delta_pct") or 0.0)
                    arrow = "↑" if delta_pct > 0 else "↓"
                    direction = "rise" if delta_pct > 0 else "fall"
                    anomaly_word = "anomaly" if count == 1 else "anomalies"
                    parts.append(
                        f"Overall data volume: {count} row-count {anomaly_word} versus the 30-day average. "
                        f"Largest on {day}: Overall Data Rows "
                        f"({arrow} {abs(delta_pct):.1f}% {direction})."
                    )
                    row_score = abs(delta_pct)

            # Second priority: column-level profile anomalies.
            if rise_alerts:
                largest = max(rise_alerts, key=lambda a: float(a.get("delta_pct") or 0.0))
                count = len(rise_alerts)
                metric = str(largest.get("metric") or "metric")
                column = str(largest.get("column") or "column")
                before = float(largest.get("from_pct") or 0.0)
                after = float(largest.get("to_pct") or 0.0)
                delta = float(largest.get("delta_pct") or 0.0)
                column_score = delta
                parts.append(
                    f"Column-level: {count} significant profile increase"
                    f"{'s' if count != 1 else ''} versus the 30-day baseline. "
                    f"Largest: {column} {metric} is {after:.1f}% versus a {before:.1f}% average "
                    f"(+{delta:.1f} percentage points)."
                )

            item = {
                "kind": "ROW+CHANGE" if row_alerts and rise_alerts else ("ROW CHANGE" if row_alerts else "CHANGE"),
                "object": object_name,
                "friendly": friendly,
                "message": " ".join(parts),
                "score": row_score if row_alerts else column_score,
            }
            if row_alerts:
                row_priority_items.append(item)
            else:
                column_only_items.append(item)
            continue

        # Informational stable high-value watchlist.
        peaks = _report_metrics(res)
        numeric_peaks = [(metric, float(value)) for metric, value in peaks.items() if value is not None]
        if numeric_peaks:
            metric, peak_value = max(numeric_peaks, key=lambda x: x[1])
            if peak_value >= EXEC_PEAK_WATCH_PCT:
                watch_items.append({
                    "kind": "WATCH",
                    "object": object_name,
                    "friendly": friendly,
                    "message": (
                        f"High {metric} concentration observed (peak {peak_value:.1f}%). "
                        "This may be expected by field design; validate only if the pattern is unexpected."
                    ),
                    "score": peak_value,
                })

    row_priority_items.sort(
        key=lambda x: float(x.get("score") or 0.0),
        reverse=True,
    )
    column_only_items.sort(key=lambda x: float(x.get("score") or 0.0), reverse=True)
    watch_items.sort(key=lambda x: x["score"], reverse=True)
    if EXEC_PEAK_WATCH_LIMIT >= 0:
        watch_items = watch_items[:EXEC_PEAK_WATCH_LIMIT]

    change_items = row_priority_items + column_only_items
    actionable = failed_items + no_data_items + change_items
    display_items = failed_items + no_data_items + row_priority_items + column_only_items + watch_items

    pieces = []
    if failed_items:
        pieces.append(f"{len(failed_items)} object{'s' if len(failed_items) != 1 else ''} failed to report")
    if no_data_items:
        pieces.append(
            f"{len(no_data_items)} object{'s' if len(no_data_items) != 1 else ''} require a no-data check"
        )
    if row_volume_object_count:
        pieces.append(
            f"{row_volume_object_count} object{'s' if row_volume_object_count != 1 else ''} "
            "show overall row-volume rise/fall versus the 30-day average"
        )
    if column_change_object_count:
        pieces.append(
            f"{column_change_object_count} object{'s' if column_change_object_count != 1 else ''} "
            "show column-level profile increases"
        )

    takeaway = (
        ". ".join(pieces) + "."
        if pieces
        else (
            "No query failures, unexpected no-data objects, overall row-volume anomalies, "
            "or upward Null/Negative/Zero deviations from the 30-day baseline were detected."
        )
    )

    return {
        "failed_count": len(failed_items),
        "no_data_count": len(no_data_items),
        "row_volume_object_count": row_volume_object_count,
        "column_change_object_count": column_change_object_count,
        "change_object_count": len(change_items),
        "watch_count": len(watch_items),
        "items": display_items,
        "hidden_count": 0,
        "takeaway": takeaway,
        "actionable_count": len(actionable),
    }


def _aggregate_validation_seconds(results: List[Dict[str, Any]]) -> float:
    """Sum per-object validation runtimes across all configured objects."""
    total = 0.0
    for res in results:
        try:
            total += max(0.0, float(res.get("elapsed_s") or 0.0))
        except (TypeError, ValueError):
            continue
    return total


def _format_minutes(seconds: float) -> str:
    return f"{max(0.0, float(seconds)) / 60.0:.1f} MIN"


def render_email_report(results: List[Dict[str, Any]], total_elapsed: float, detail_filename: str) -> str:
    """Stable Outlook-safe leadership email.

    The email uses one fixed-width content canvas and independent table sections.
    This avoids Outlook reflowing later sections when object/alert counts change.
    """
    generated = datetime.now().strftime("%b %d, %Y %I:%M %p")
    total = len(results)
    aggregate_validation_s = _aggregate_validation_seconds(results)
    failed = [r for r in results if not r.get("ok")]
    # Prefer a hosted HTTP(S) URL when configured. If blank, fall back to the
    # MIME Content-ID of the attached HTML for clients that support CID links.
    detail_href = DETAIL_REPORT_URL or "cid:vt-detail-report"
    detail_link_mode = "WEB VIEW" if DETAIL_REPORT_URL else "ATTACHED HTML"
    # Email anomaly section intentionally shows only UPWARD profile changes.
    # Falls in Null / Negative / Zero are not executive/email exceptions.
    email_profile_alerts: List[Dict[str, Any]] = []
    for res in results:
        object_name = str((res.get("entry") or {}).get("display_name") or "?")
        for alert in (res.get("html_metric_rise_alerts") or []):
            item = dict(alert)
            item["object"] = object_name
            email_profile_alerts.append(item)
    email_profile_alerts.sort(
        key=lambda a: float(a.get("delta_pct") or 0.0),
        reverse=True,
    )

    total_columns = sum(int(r.get("column_count") or 0) for r in results if r.get("ok"))
    executive = _executive_highlights(results)

    # Keep the email alert area intentionally compact. Full alert detail remains
    # in the interactive HTML attachment.
    email_alert_limit = min(5, FLUCTUATION_SUMMARY_LIMIT)
    top_alerts = email_profile_alerts[:email_alert_limit]

    def email_pct_cell(value: Optional[float], width: str = "11%") -> str:
        if value is None:
            return (
                f'<td width="{width}" align="center" valign="middle" '
                f'style="width:{width};padding:9px 5px;border-bottom:1px solid #DCE6EF;'
                'font-family:Segoe UI,Arial,sans-serif;color:#758698;font-size:10px;line-height:12px;">—</td>'
            )
        if value >= AMBER_MAX:
            bg, fg, border = "#FFE7EA", "#B42335", "#FF9AA6"
        elif value >= GREEN_MAX:
            bg, fg, border = "#FFF2CF", "#8A5A00", "#F2C45C"
        else:
            bg, fg, border = "#E9F8EF", "#176B43", "#97D8B4"
        return (
            f'<td width="{width}" align="center" valign="middle" '
            f'style="width:{width};padding:7px 4px;border-bottom:1px solid #DCE6EF;'
            'font-family:Segoe UI,Arial,sans-serif;">'
            f'<span style="display:inline-block;min-width:60px;padding:5px 8px;'
            f'background:{bg};color:{fg};border:1px solid {border};border-radius:14px;'
            'font-family:Segoe UI,Arial,sans-serif;font-size:11px;line-height:14px;'
            'font-weight:800;letter-spacing:0;font-variant-numeric:tabular-nums;'
            f'box-shadow:0 0 8px {border};">{value:.1f}%</span></td>'
        )

    body: List[str] = []
    body.append('<!DOCTYPE html><html><head><meta charset="UTF-8">'
                '<meta name="viewport" content="width=device-width,initial-scale=1"></head>')
    body.append('<body style="margin:0;padding:0;background:#EAF1F6;">')

    # Outer background + fixed Outlook canvas. The width does not change with
    # number of objects, alerts, or content length.
    body.append(
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" '
        'style="width:100%;background:#EAF1F6;border-collapse:collapse;'
        'mso-table-lspace:0pt;mso-table-rspace:0pt;"><tr>'
        '<td align="center" valign="top" style="padding:0;">'
    )
    body.append(
        '<table role="presentation" width="1180" cellspacing="0" cellpadding="0" border="0" '
        'style="width:1180px;background:#FFFFFF;border-collapse:collapse;'
        'font-family:Segoe UI,Arial,sans-serif;color:#162B3B;'
        'mso-table-lspace:0pt;mso-table-rspace:0pt;">'
    )

    # Spectrum rail.
    body.append('<tr><td style="padding:0;line-height:0;font-size:0;">'
                '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" '
                'style="width:100%;border-collapse:collapse;"><tr>')
    for color in (BRAND_BLUE, BRAND_CYAN, BRAND_GREEN, BRAND_VIOLET, BRAND_BLUE):
        body.append(
            f'<td width="20%" height="7" style="width:20%;height:7px;background:{color};'
            'font-size:0;line-height:0;">&nbsp;</td>'
        )
    body.append('</tr></table></td></tr>')

    # Hero.
    body.append(
        f'<tr><td style="background:{BRAND_NAVY};padding:20px 28px 0 28px;">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" '
        'style="width:100%;border-collapse:collapse;table-layout:fixed;"><tr>'
    )
    body.append(
        '<td width="88%" valign="middle" style="width:88%;padding-right:18px;">'
        f'<div style="font-size:24px;line-height:28px;color:#FFFFFF;font-weight:900;'
        f'letter-spacing:2.5px;text-shadow:0 0 10px {BRAND_CYAN};">SPECTRUM</div>'
        f'<div style="font-size:10px;line-height:15px;color:{BRAND_CYAN};font-weight:900;'
        f'letter-spacing:1.7px;">{html.escape(BRAND_TAGLINE)}</div>'
        f'<div style="font-size:29px;line-height:35px;color:#FFFFFF;font-weight:800;'
        f'margin-top:10px;">{html.escape(REPORT_NAME)}</div>'
        f'<div style="font-size:12px;line-height:18px;color:#BFD4E6;margin-top:5px;">'
        f'{generated} · {_VT_ENV} · {html.escape(CONNECTION)} · {DAYS}-day reporting window</div>'
        '</td>'
    )
    body.append(
        '<td width="12%" align="right" valign="middle" style="width:12%;">'
        '<img src="cid:vt-spectrum-pulse" width="84" height="84" alt="Spectrum Charter pulse" '
        'style="display:block;border:0;width:84px;height:84px;margin-left:auto;"></td>'
    )
    body.append('</tr></table>')
    body.append(
        '<div style="margin-top:12px;border-top:1px solid #173F60;padding:7px 0 8px 0;line-height:0;">'
        '<img src="cid:vt-data-wave" width="1124" height="34" alt="Spectrum Charter data activity" '
        'style="display:block;border:0;width:100%;height:34px;"></div></td></tr>'
    )

    # Stable four-card KPI strip.
    facts = [
        ("OBJECTS", str(total), BRAND_CYAN),
        ("WINDOW", f"{DAYS} DAYS", BRAND_GREEN),
        ("COLUMNS", f"{total_columns:,}", "#66B9FF"),
        ("TOTAL VALIDATION TIME", _format_minutes(aggregate_validation_s), "#FFD36A"),
    ]
    body.append(
        '<tr><td style="background:#0A223A;padding:0;border-bottom:1px solid #173E5F;">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" '
        'style="width:100%;border-collapse:collapse;table-layout:fixed;"><tr>'
    )
    for label, value, color in facts:
        body.append(
            '<td width="25%" align="center" valign="middle" '
            'style="width:25%;padding:11px 5px;border-right:1px solid #173E5F;">'
            f'<div style="font-size:9px;line-height:12px;color:#8EABC2;letter-spacing:1px;'
            f'font-weight:800;">{label}</div>'
            f'<div style="font-size:16px;line-height:21px;color:{color};font-weight:900;'
            f'margin-top:2px;text-shadow:0 0 8px {color};">{value}</div></td>'
        )
    body.append('</tr></table></td></tr>')

    # Leadership Highlights: plain-language, dynamically generated from every object.
    body.append('<tr><td style="padding:14px 24px 0 24px;background:#FFFFFF;">')
    body.append(
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" '
        'style="width:100%;border-collapse:collapse;background:#F8FCFE;'
        'border:1px solid #A9CFDF;border-left:5px solid #0879B9;'
        'mso-table-lspace:0pt;mso-table-rspace:0pt;">'
        '<tr><td style="padding:14px 16px 12px 16px;">'
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:18px;line-height:24px;'
        'font-weight:900;color:#0B3551;letter-spacing:.2px;">LEADERSHIP HIGHLIGHTS</div>'
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:18px;'
        'color:#244A63;font-weight:700;margin-top:4px;">'
        f'{html.escape(executive["takeaway"])}</div>'
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:11px;line-height:16px;'
        'color:#486478;font-weight:600;margin-top:5px;">'
        f'{total} objects reviewed · {executive["failed_count"]} failed · '
        f'{executive["no_data_count"]} no data · '
        f'{executive["row_volume_object_count"]} row-volume anomaly object(s) · '
        f'{executive["column_change_object_count"]} column-profile anomaly object(s). '
        'Overall row-volume movement is prioritized before column-level anomalies. '
        'Peak-value watch items are informational and may be expected by design.</div>'
        '</td></tr>'
    )
    if executive["items"]:
        body.append(
            f'<tr bgcolor="{BRAND_NAVY}" style="background:{BRAND_NAVY};">'
            f'<td style="padding:0;background:{BRAND_NAVY};">'
            '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" '
            'style="width:100%;border-collapse:collapse;table-layout:fixed;">'
            '<tr>'
            f'<td width="30%" style="width:30%;padding:9px 10px;background:{BRAND_NAVY};color:#FFFFFF;'
            'font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:16px;font-weight:900;letter-spacing:.2px;">OBJECT</td>'
            f'<td width="70%" style="width:70%;padding:9px 10px;background:{BRAND_NAVY};color:#FFFFFF;'
            'font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:16px;font-weight:900;letter-spacing:.2px;">EXECUTIVE INTERPRETATION</td>'
            '</tr></table></td></tr>'
        )
        for item in executive["items"]:
            body.append(
                '<tr><td style="padding:0;border-top:1px solid #D8E8F0;">'
                '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" '
                'style="width:100%;border-collapse:collapse;table-layout:fixed;">'
                '<tr>'
                '<td width="30%" valign="middle" style="width:30%;padding:11px 12px;'
                'font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:17px;color:#0F3148;font-weight:800;'
                'word-break:break-word;">'
                f'{html.escape(item["friendly"])}</td>'
                '<td width="70%" valign="middle" style="width:70%;padding:11px 12px;'
                'font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:18px;color:#213E55;font-weight:700;">'
                f'{html.escape(item["message"])}</td>'
                '</tr></table></td></tr>'
            )
        if executive["hidden_count"]:
            body.append(
                '<tr><td style="padding:8px 12px;border-top:1px solid #D8E8F0;background:#F0F8FC;'
                'font-family:Segoe UI,Arial,sans-serif;font-size:11px;line-height:16px;color:#466478;font-weight:700;">'
                f'+ {executive["hidden_count"]} additional highlighted object(s) remain visible in the object table / detailed HTML report.'
                '</td></tr>'
            )
    else:
        body.append(
            '<tr><td style="padding:10px 14px;border-top:1px solid #D8E8F0;background:#F0FAF5;'
            'font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:18px;color:#1F6B50;font-weight:800;">'
            'No executive exceptions were identified for this reporting window.</td></tr>'
        )
    body.append('</table></td></tr>')

    # Failure notice.
    if failed:
        failed_names = ", ".join(r["entry"]["display_name"] for r in failed[:4])
        more = f" + {len(failed)-4} more" if len(failed) > 4 else ""
        body.append(
            '<tr><td style="padding:14px 24px 0 24px;background:#FFFFFF;">'
            '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" '
            'style="width:100%;border-collapse:collapse;background:#FFF0F2;'
            'border:1px solid #FFB3BD;border-left:6px solid #D9283E;"><tr>'
            '<td width="46" align="center" valign="middle" style="width:46px;padding:9px 4px 9px 10px;">'
            '<img src="cid:vt-failed-pulse" width="26" height="26" alt="Failed" '
            'style="display:block;border:0;"></td>'
            '<td valign="middle" style="padding:9px 12px 9px 4px;">'
            f'<div style="font-size:12px;line-height:16px;color:#A7192C;font-weight:900;">'
            f'FAILED OBJECTS · {len(failed)}</div>'
            f'<div style="font-size:10px;line-height:14px;color:#6D3640;margin-top:2px;">'
            f'{html.escape(failed_names + more)}</div></td></tr></table></td></tr>'
        )

    # Compact fluctuation summary. It never owns/backgrounds subsequent sections.
    if email_profile_alerts:
        body.append('<tr><td style="padding:12px 24px 0 24px;background:#FFFFFF;">')
        body.append(
            '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" '
            'style="width:100%;border-collapse:collapse;background:#F8F5FF;'
            'border:1px solid #C9BCF7;border-left:5px solid #7457D9;">'
        )
        body.append(
            f'<tr><td colspan="4" style="padding:9px 11px 7px 11px;">'
            f'<div style="font-size:15px;line-height:19px;color:#4D3BA2;font-weight:900;">'
            f'COLUMN-LEVEL UPWARD ALERTS · {len(email_profile_alerts)}</div>'
            f'<div style="font-size:10px;line-height:15px;color:#7466A8;margin-top:3px;">'
            f'This section is column-level only; overall row-volume alerts are summarized in Leadership Highlights / ROWS. Null / Negative / Zero increases versus the 30-day average only · thresholds are object/metric specific from tables.conf '
            f'(default {FLUCTUATION_THRESHOLD_PCT:g} percentage points) · top {len(top_alerts)} shown</div></td></tr>'
        )
        body.append(
            f'<tr bgcolor="{BRAND_NAVY}" style="background:{BRAND_NAVY};">'
            f'<td width="55%" style="width:55%;padding:10px 9px;background:{BRAND_NAVY};font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:16px;font-weight:900;color:#FFFFFF;border-right:1px solid #1B405E;">OBJECT / COLUMN</td>'
            f'<td width="13%" style="width:13%;padding:10px 9px;background:{BRAND_NAVY};font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:16px;font-weight:900;color:#FFFFFF;border-right:1px solid #1B405E;">METRIC</td>'
            f'<td width="20%" style="width:20%;padding:10px 9px;background:{BRAND_NAVY};font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:16px;font-weight:900;color:#FFFFFF;border-right:1px solid #1B405E;">PERIOD</td>'
            f'<td width="12%" align="right" style="width:12%;padding:10px 9px;background:{BRAND_NAVY};font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:16px;font-weight:900;color:#FFFFFF;">CHANGE</td>'
            '</tr>'
        )
        for a in top_alerts:
            direction_color = "#B42335"
            body.append(
                '<tr>'
                f'<td width="55%" style="width:55%;padding:9px 9px;border-top:1px solid #DCE6EF;'
                f'font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:17px;color:#18364E;"><b>{html.escape(str(a["object"]))}</b>'
                f'<span style="color:#746A98;"> · {html.escape(str(a["column"]))}</span></td>'
                f'<td width="13%" style="width:13%;padding:9px 9px;border-top:1px solid #DCE6EF;'
                f'font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:17px;color:#243F54;font-weight:700;">{html.escape(str(a["metric"]))}</td>'
                f'<td width="20%" style="width:20%;padding:9px 9px;border-top:1px solid #DCE6EF;'
                f'font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:17px;color:#243F54;font-weight:700;">30D AVG → '
                f'{html.escape(_short_date(a["to_day"]))}</td>'
                f'<td width="12%" align="right" style="width:12%;padding:6px 8px;'
                f'border-top:1px solid #DCE6EF;font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:17px;font-weight:900;color:{direction_color};">'
                f'+{float(a["delta_pct"]):.1f} percentage points</td></tr>'
            )
        remaining = len(email_profile_alerts) - len(top_alerts)
        if remaining > 0:
            body.append(
                f'<tr><td colspan="4" style="padding:9px 9px;border-top:1px solid #DCE6EF;'
                f'font-family:Segoe UI,Arial,sans-serif;font-size:11px;line-height:15px;color:#65568F;font-weight:700;">+ {remaining} more in the detailed HTML report</td></tr>'
            )
        body.append('</table></td></tr>')

    # Report heading and intensity legend.
    body.append(
        '<tr><td style="padding:18px 24px 10px 24px;background:#FFFFFF;">'
        '<div style="font-size:20px;line-height:25px;font-weight:900;color:#102D44;">'
        'Column Volume Trending Report</div>'
        '<table role="presentation" cellspacing="0" cellpadding="0" border="0" '
        'style="margin-top:8px;border-collapse:separate;border-spacing:0;"><tr>'
        '<td style="font-size:10px;line-height:20px;color:#536C7E;font-weight:800;padding-right:8px;">VALUE LEVEL</td>'
        '<td bgcolor="#E9F8EF" style="background:#E9F8EF;color:#176B43;border:1px solid #97D8B4;'
        'padding:3px 8px;font-size:10px;font-weight:800;">LOW &lt;2%</td>'
        '<td width="6">&nbsp;</td>'
        '<td bgcolor="#FFF2CF" style="background:#FFF2CF;color:#8A5A00;border:1px solid #F2C45C;'
        'padding:3px 8px;font-size:10px;font-weight:800;">MODERATE 2–&lt;10%</td>'
        '<td width="6">&nbsp;</td>'
        '<td bgcolor="#FFE7EA" style="background:#FFE7EA;color:#B42335;border:1px solid #FF9AA6;'
        'padding:3px 8px;font-size:10px;font-weight:800;">HIGH ≥10%</td>'
        '<td style="font-size:10px;line-height:20px;color:#536C7E;font-weight:700;padding-left:9px;">'
        '— no data</td>'
        '<td width="10">&nbsp;</td>'
        '<td bgcolor="#EEE9FF" style="background:#EEE9FF;color:#5B46B2;border:1px solid #B9A9EE;'
        'padding:3px 8px;font-size:10px;font-weight:800;">↑ RISE ALERT</td>'
        f'<td style="font-size:10px;line-height:20px;color:#65568F;font-weight:700;padding-left:6px;">'
        f'object/metric threshold · default {FLUCTUATION_THRESHOLD_PCT:g} percentage points</td></tr></table></td></tr>'
    )

    # Main validation table: concise leadership view.
    # Peak percentage columns were intentionally removed from the email body;
    # detailed metric/column trends remain in the attached HTML report.
    body.append(
        '<tr><td style="padding:0 24px 20px 24px;background:#FFFFFF;">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" '
        'style="width:100%;border-collapse:collapse;table-layout:fixed;'
        'mso-table-lspace:0pt;mso-table-rspace:0pt;border:1px solid #CBD9E5;"><tbody>'
    )
    headers = [
        ("#", "6%"),
        ("TABLE NAME", "59%"),
        ("TOTAL COLUMNS", "15%"),
        ("VALIDATION EXEC TIME", "20%"),
    ]
    body.append(f'<tr bgcolor="{BRAND_NAVY}" style="background:{BRAND_NAVY};">')
    for title, width in headers:
        body.append(
            f'<td width="{width}" valign="middle" style="width:{width};padding:10px 8px;'
            f'background:{BRAND_NAVY};color:#FFFFFF;font-family:Segoe UI,Arial,sans-serif;'
            f'font-size:12px;line-height:16px;letter-spacing:.35px;font-weight:900;'
            f'border-right:1px solid #1B405E;">{title}</td>'
        )
    body.append('</tr>')

    for idx, r in enumerate(results, start=1):
        entry = r["entry"]
        object_name = str(entry["display_name"])
        row_bg = "#FFF4F5" if not r.get("ok") else ("#FFFFFF" if idx % 2 else "#F7FAFC")
        body.append(f'<tr bgcolor="{row_bg}" style="background:{row_bg};">')

        body.append(
            '<td width="6%" align="center" valign="middle" style="width:6%;padding:10px 6px;'
            'border-bottom:1px solid #DCE6EF;color:#50697B;font-family:Segoe UI,Arial,sans-serif;'
            'font-size:12px;line-height:17px;font-weight:700;">'
            f'{idx}</td>'
        )

        body.append(
            '<td width="59%" valign="middle" style="width:59%;padding:10px 11px;'
            'border-bottom:1px solid #DCE6EF;word-break:break-word;">'
            '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:17px;'
            'color:#0F3148;font-weight:800;">'
            f'{html.escape(object_name)}</div>'
        )
        if not r.get("ok"):
            body.append(
                '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:10px;line-height:14px;'
                'color:#A72A3A;font-weight:700;margin-top:3px;">'
                f'{html.escape((r.get("error") or "Query failed")[:120])}</div>'
            )
        elif r.get("review_alert_count", 0):
            review_total = int(r.get("review_alert_count") or 0)
            review_rows = int(r.get("review_row_alert_count") or 0)
            review_profile = int(r.get("review_profile_alert_count") or 0)
            body.append(
                '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:10px;line-height:14px;'
                'color:#5B46B2;font-weight:800;margin-top:3px;">'
                f'REVIEW {review_total} · {review_rows} overall-volume · '
                f'{review_profile} column-level</div>'
            )
        audit = r.get("audit_context") or {}
        if audit.get("history_today"):
            hist_wf = ", ".join(audit.get("history_today_workflows") or audit.get("history_workflows") or [])
            hist_count = audit.get("history_today_target_count")
            count_text = f" · audit target rows {int(hist_count):,}" if hist_count is not None else ""
            body.append(
                '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:10px;line-height:14px;'
                'color:#0A6A82;font-weight:900;margin-top:3px;">'
                f'HISTORY TODAY · {html.escape(_today_iso())}{count_text}'
                + (f' · {html.escape(hist_wf)}' if hist_wf else '')
                + '</div>'
            )
        body.append('</td>')

        body.append(
            '<td width="15%" align="center" valign="middle" style="width:15%;padding:10px 7px;'
            'border-bottom:1px solid #DCE6EF;color:#213E55;font-family:Segoe UI,Arial,sans-serif;'
            'font-size:12px;line-height:17px;font-weight:800;">'
            f'{r.get("column_count") or "—"}</td>'
        )

        if not r.get("ok"):
            body.append(
                '<td width="20%" align="center" valign="middle" style="width:20%;padding:9px 6px;'
                'border-bottom:1px solid #DCE6EF;">'
                '<span style="display:inline-block;background:#D9283E;color:#FFFFFF;'
                'border:1px solid #A91E31;padding:5px 9px;font-family:Segoe UI,Arial,sans-serif;'
                'font-size:10px;line-height:13px;font-weight:900;">FAILED</span></td>'
            )
        else:
            body.append(
                '<td width="20%" align="center" valign="middle" style="width:20%;padding:10px 7px;'
                'border-bottom:1px solid #DCE6EF;color:#213E55;font-family:Segoe UI,Arial,sans-serif;'
                'font-size:12px;line-height:17px;font-weight:800;">'
                f'{float(r.get("elapsed_s") or 0.0):.2f} sec</td>'
            )
        body.append('</tr>')

    body.append('</tbody></table></td></tr>')

    # Reader guide: matches only the columns visible in the email table.
    body.append(
        '<tr><td style="padding:0 24px 16px 24px;background:#FFFFFF;">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" '
        'style="width:100%;border-collapse:collapse;background:#F7FBFE;'
        'border:1px solid #A9D4E8;border-left:5px solid #0879B9;'
        'mso-table-lspace:0pt;mso-table-rspace:0pt;">'

        '<tr><td colspan="3" style="padding:13px 14px 10px 14px;">'
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:15px;line-height:20px;'
        'font-weight:900;color:#0B3D5C;">HOW TO READ THIS EMAIL REPORT</div>'
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:11px;line-height:17px;'
        'color:#344F63;font-weight:700;margin-top:4px;">'
        'The table provides a concise validation-execution view for each configured table. '
        'Column-level Null, Negative, Zero and ROWS analysis remains available in the attached detailed HTML report.</div>'
        '</td></tr>'

        '<tr>'
        '<td width="42%" valign="top" style="width:42%;padding:11px 13px;border-top:1px solid #D5E8F2;'
        'border-right:1px solid #D5E8F2;">'
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:16px;'
        'font-weight:900;color:#0879A8;">TABLE NAME</div>'
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:11px;line-height:17px;'
        'color:#243F54;font-weight:600;margin-top:5px;">'
        'The configured <b>schema.table</b> being validated. When applicable, an upward profile-alert note is shown '
        'under the table name using that object’s configured metric thresholds.</div>'
        '</td>'

        '<td width="24%" valign="top" style="width:24%;padding:11px 13px;border-top:1px solid #D5E8F2;'
        'border-right:1px solid #D5E8F2;">'
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:16px;'
        'font-weight:900;color:#0879A8;">TOTAL COLUMNS</div>'
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:11px;line-height:17px;'
        'color:#243F54;font-weight:600;margin-top:5px;">'
        'Number of columns evaluated for that table in the current validation run.</div>'
        '</td>'

        '<td width="34%" valign="top" style="width:34%;padding:11px 13px;border-top:1px solid #D5E8F2;">'
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:16px;'
        'font-weight:900;color:#0879A8;">VALIDATION EXEC TIME</div>'
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:11px;line-height:17px;'
        'color:#243F54;font-weight:600;margin-top:5px;">'
        'Execution time for that individual table validation. A query/report failure is displayed as <b>FAILED</b>.</div>'
        '</td>'
        '</tr>'

        '<tr><td colspan="3" style="padding:11px 13px 13px 13px;border-top:1px solid #D5E8F2;'
        'background:#EAF6FC;">'
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:11px;line-height:17px;'
        'color:#18364E;font-weight:600;">'
        '<b style="color:#0879A8;">Overall timing:</b> the <b>TOTAL VALIDATION TIME</b> shown at the top of the email is '
        'the sum of the execution time for all configured table validations and is displayed in minutes. '
        'Because validations can run in parallel, this aggregate validation time is different from wall-clock report duration. '
        'The configured date column and per-metric thresholds remain in <b>tables.conf</b>. Anomalies use an eligible <b>30-day average</b>; successful HIST/HISTORY snapshot dates from the audit table are excluded from that baseline, while the visible trend remains <b>7 days</b>.'
        '</div></td></tr>'

        '</table></td></tr>'
    )

    # Detailed report call-to-action. Clients that ignore glow/rounded-corner
    # styling still render a normal blue bordered link button.
    body.append(
        '<tr><td style="padding:0 24px 20px 24px;background:#FFFFFF;">'
        f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" '
        f'style="width:100%;border-collapse:collapse;background:#F3FAFE;'
        f'border:1px solid #B7DEEF;border-left:5px solid {BRAND_CYAN};"><tr>'
        '<td valign="middle" style="padding:13px 14px;">'
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:13px;line-height:17px;'
        'color:#103F5E;font-weight:900;">DETAILED HTML REPORT</div>'
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:10px;line-height:15px;'
        'color:#4D7086;font-weight:600;margin-top:3px;">'
        'Interactive trends · ROWS · matrices · anomaly detail · search · one-object pagination</div>'
        f'<div style="font-family:Segoe UI,Arial,sans-serif;font-size:9px;line-height:13px;'
        f'color:#748D9E;margin-top:3px;">{html.escape(detail_filename)}</div></td>'

        '<td width="230" align="center" valign="middle" style="width:230px;padding:12px 14px;">'
        '<table role="presentation" cellspacing="0" cellpadding="0" border="0" align="center" '
        'style="border-collapse:separate;"><tr>'
        f'<td align="center" bgcolor="{BRAND_BLUE}" '
        f'style="background:{BRAND_BLUE};border:2px solid #55DFF7;border-radius:22px;'
        f'box-shadow:0 0 8px #55DFF7,0 0 16px rgba(0,199,242,.45);">'
        f'<a href="{html.escape(detail_href, quote=True)}" target="_blank" '
        'style="display:inline-block;padding:10px 17px;color:#FFFFFF;text-decoration:none;'
        'font-family:Segoe UI,Arial,sans-serif;font-size:11px;line-height:14px;font-weight:900;'
        'letter-spacing:.55px;text-shadow:0 0 5px rgba(255,255,255,.45);">'
        'OPEN HTML REPORT&nbsp;&nbsp;→</a></td></tr></table>'
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:8px;line-height:11px;'
        f'color:#56778C;font-weight:900;letter-spacing:.7px;margin-top:5px;">{detail_link_mode}</div>'
        '</td></tr></table></td></tr>'
    )

    # Footer.
    body.append(
        f'<tr><td style="background:{BRAND_NAVY};padding:12px 24px;border-top:1px solid #1B405E;">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" '
        'style="width:100%;border-collapse:collapse;"><tr>'
        '<td style="font-size:9px;line-height:13px;color:#89A7BE;">'
        'Spectrum Charter · Column-Level Volume Trending</td>'
        f'<td align="right" style="font-size:9px;line-height:13px;color:{BRAND_CYAN};'
        'font-weight:800;letter-spacing:.5px;">DATA IN MOTION</td>'
        '</tr></table></td></tr>'
    )

    body.append('</table></td></tr></table></body></html>')
    return "".join(body)

def _pill(pct: Optional[float], change_alert: bool = False, delta_pct: Optional[float] = None) -> str:
    """Render a heatmap cell using the same value/color semantics as the email.

    Classification is based on the DISPLAYED 1-decimal percentage. Therefore two
    cells that both display 0.0% always receive the same green LOW styling.
    Only an actual missing denominator is rendered as grey/no-data.
    """
    alert_cls = " change-alert" if change_alert else ""
    alert_title = (
        f' title="Rise alert: +{abs(float(delta_pct)):.1f} percentage points"'
        if change_alert and delta_pct is not None else ""
    )
    if pct is None:
        return f'<td class="cell na{alert_cls}"{alert_title}>—</td>'

    shown = round(float(pct), 1)
    if shown < GREEN_MAX:
        cls = "good"
    elif shown < AMBER_MAX:
        cls = "warn"
    else:
        cls = "bad"
    return f'<td class="cell {cls}{alert_cls}"{alert_title}>{shown:.1f}%</td>'


def render_matrix(metric_key: str, metric_label: str, columns_meta: List[Dict[str, Any]], series: List[Dict[str, Any]], applicable_kinds=None, alert_map=None) -> str:
    if applicable_kinds is not None:
        applicable = [c for c in columns_meta if c.get("kind") in applicable_kinds]
    else:
        applicable = list(columns_meta)
    if not applicable or not series:
        return ""

    days = [b.get("day") for b in series]
    headers = "".join(f'<th>{html.escape(_short_date(d))}</th>' for d in days)
    rows = []
    for col in applicable:
        name = col.get("name", "?")
        kind = col.get("kind", "")
        cells = []
        for bucket in series:
            total = bucket.get("__rows", 0) or 0
            not_null = bucket.get(f"{name}_notnull", 0) or 0
            nulls = bucket.get(f"{name}_nulls", 0) or 0
            negs = bucket.get(f"{name}_negs", 0) or 0
            zeros = bucket.get(f"{name}_zeros", 0) or 0
            if metric_key == "null":
                denom, num = total, nulls
            elif metric_key == "neg":
                denom, num = not_null, negs
            else:
                denom, num = not_null, zeros
            pct = None if denom == 0 else 100.0 * num / denom
            delta = None
            if alert_map:
                delta = alert_map.get((metric_label.replace(" %", ""), str(name), str(bucket.get("day"))))
            cells.append(_pill(pct, change_alert=delta is not None, delta_pct=delta))
        rows.append(
            '<tr><td class="colname">'
            f'{html.escape(str(name))}<small>{html.escape(str(kind))}</small>'
            f'</td>{"".join(cells)}</tr>'
        )

    return (
        '<div class="matrix-block">'
        f'<div class="matrix-title">{html.escape(metric_label)}</div>'
        '<div class="matrix-scroll"><table class="heatmap"><thead><tr>'
        f'<th class="colhead">Column</th>{headers}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
        '</div>'
    )




def render_notnull_rows_matrix(
    columns_meta: List[Dict[str, Any]],
    series: List[Dict[str, Any]],
    idx: int,
    row_alerts: Optional[List[Dict[str, Any]]] = None,
    row_threshold: Optional[float] = None,
) -> str:
    """Expanded per-column/day non-null row counts with two-sided anomaly highlighting."""
    if not columns_meta or not series:
        return (
            f'<div class="rows-panel" id="rows-panel-{idx}">'
            '<div class="rows-panel-head"><div><b>ROWS · NON-NULL COUNT</b>'
            '<span>No row-count detail is available for this object.</span></div></div></div>'
        )

    row_alerts = row_alerts or []
    alert_map = {
        (str(a.get("row_name")), str(a.get("to_day"))): a
        for a in row_alerts
    }

    def row_cell(value: int, row_name: str, day: Any, extra_cls: str = "") -> str:
        alert = alert_map.get((str(row_name), str(day)))
        classes = ["count-cell"]
        if extra_cls:
            classes.extend(extra_cls.split())
        if value == 0:
            classes.append("count-zero")

        marker = ""
        title = ""
        if alert:
            if alert.get("direction") == "RISE":
                classes.append("row-rise")
                marker = '<span class="row-change-arrow">↑</span>'
            else:
                classes.append("row-fall")
                marker = '<span class="row-change-arrow">↓</span>'

            if alert.get("from_zero"):
                detail = f'30-day avg 0 → current {value:,} (rise from zero)'
            else:
                detail = (
                    f'30-day avg {float(alert.get("baseline_count") or 0):,.1f} → '
                    f'current {int(alert.get("to_count") or 0):,} ({_row_delta_label(alert)})'
                )
            title = f' title="Row-count {str(alert.get("direction", "")).lower()} alert: {html.escape(detail)}"'

        return f'<td class="{" ".join(classes)}"{title}>{value:,}{marker}</td>'

    days = [b.get("day") for b in series]
    headers = "".join(f'<th>{html.escape(_short_date(d))}</th>' for d in days)
    total_range = 0
    total_row_cells = []

    for bucket in series:
        try:
            day_rows = int(bucket.get("__rows") or 0)
        except Exception:
            day_rows = 0
        total_range += max(day_rows, 0)
        total_row_cells.append(
            row_cell(day_rows, "TOTAL_ROWS", bucket.get("day"), "total-count total-day")
        )

    out_rows = [
        '<tr class="total-row"><td class="colname total-col">TOTAL_ROWS<small>selected range total: '
        + f'{total_range:,}</small></td>' + ''.join(total_row_cells) + '</tr>'
    ]

    for col in columns_meta:
        name = str(col.get("name", "?"))
        kind = str(col.get("kind", ""))
        cells = []
        for bucket in series:
            raw = bucket.get(f"{name}_notnull", 0)
            try:
                value = int(raw or 0)
                cells.append(row_cell(value, name, bucket.get("day")))
            except Exception:
                cells.append('<td class="count-cell">—</td>')
        out_rows.append(
            '<tr><td class="colname">'
            f'{html.escape(name)}<small>{html.escape(kind)}</small>'
            f'</td>{"".join(cells)}</tr>'
        )

    rise_count = sum(1 for a in row_alerts if a.get("direction") == "RISE")
    fall_count = sum(1 for a in row_alerts if a.get("direction") == "FALL")

    if row_threshold is None:
        row_threshold = FLUCTUATION_THRESHOLD_PCT

    return (
        f'<div class="matrix-block rows-matrix-block hidden" id="rows-matrix-{idx}">'
        '<div class="matrix-title">ROWS · NON-NULL COUNT'
        f'<span class="rows-matrix-note"> · ±{row_threshold:g}% vs previous day · '
        f'{rise_count} rise(s) · {fall_count} fall(s) · '
        '<b class="rows-legend-rise">↑ rise</b> · <b class="rows-legend-fall">↓ fall</b>'
        '</span></div>'
        '<div class="matrix-scroll rows-scroll"><table class="heatmap rows-heatmap"><thead><tr>'
        f'<th class="colhead">Column</th>{headers}</tr></thead><tbody>{"".join(out_rows)}</tbody></table></div>'
        '</div>'
    )


def _chart_payload(res: Dict[str, Any], max_series: int = CHART_MAX_SERIES) -> Optional[Dict[str, Any]]:
    """Build compact chart data for the browser-only detailed HTML.

    Percentage metrics plot the top columns by peak percentage.
    ROWS is a first-class chart metric and plots TOTAL_ROWS plus the top
    per-column non-null counts. The expanded tables retain every column/day.
    """
    if not res.get("ok"):
        return None
    data = res.get("data") or {}
    columns_meta = data.get("columns") or []
    series = data.get("series") or []
    if not columns_meta or not series:
        return None

    days = [_short_date(b.get("day")) for b in series]
    metrics: Dict[str, List[Dict[str, Any]]] = {
        "null": [],
        "neg": [],
        "zero": [],
        "rows": [],
    }

    # Percentage series.
    for col in columns_meta:
        name = str(col.get("name", "?"))
        kind = str(col.get("kind", ""))
        for metric in ("null", "neg", "zero"):
            if metric in ("neg", "zero") and kind != "numeric":
                continue
            vals: List[Optional[float]] = []
            for bucket in series:
                total = bucket.get("__rows", 0) or 0
                not_null = bucket.get(f"{name}_notnull", 0) or 0
                if metric == "null":
                    denom = total
                    num = bucket.get(f"{name}_nulls", 0) or 0
                elif metric == "neg":
                    denom = not_null
                    num = bucket.get(f"{name}_negs", 0) or 0
                else:
                    denom = not_null
                    num = bucket.get(f"{name}_zeros", 0) or 0
                vals.append(0.0 if denom == 0 else round(100.0 * num / denom, 4))
            metrics[metric].append({
                "name": name,
                "kind": kind,
                "values": vals,
                "peak": max(vals) if vals else 0.0,
            })

    # ROWS series: TOTAL_ROWS first, then top per-column non-null counts.
    total_values = [int(b.get("__rows") or 0) for b in series]
    metrics["rows"].append({
        "name": "TOTAL_ROWS",
        "kind": "count",
        "values": total_values,
        "peak": max(total_values) if total_values else 0,
    })

    row_columns: List[Dict[str, Any]] = []
    for col in columns_meta:
        name = str(col.get("name", "?"))
        kind = str(col.get("kind", ""))
        vals = [int(b.get(f"{name}_notnull", 0) or 0) for b in series]
        row_columns.append({
            "name": name,
            "kind": kind,
            "values": vals,
            "peak": max(vals) if vals else 0,
        })
    row_columns.sort(key=lambda x: (x["peak"], sum(v != 0 for v in x["values"])), reverse=True)
    # TOTAL_ROWS consumes one chart slot.
    metrics["rows"].extend(row_columns[:max(0, max_series - 1)])

    for metric in ("null", "neg", "zero"):
        metrics[metric].sort(
            key=lambda x: (x["peak"], sum(v is not None and v != 0 for v in x["values"])),
            reverse=True,
        )
        metrics[metric] = metrics[metric][:max_series]

    available = [m for m in ("null", "neg", "zero", "rows") if metrics[m]]
    if not available:
        return None

    # Prefer a percentage metric as the initial graph when available, preserving
    # existing behavior; ROWS remains selectable like the other metrics.
    pct_available = [m for m in ("null", "neg", "zero") if metrics[m]]
    if pct_available:
        default_metric = max(
            pct_available,
            key=lambda m: max((s["peak"] for s in metrics[m]), default=-1.0),
        )
    else:
        default_metric = "rows"

    return {
        "days": days,
        "metrics": metrics,
        "defaultMetric": default_metric,
        "rowCounts": total_values,
    }


def _chart_nice_max(v: float) -> float:
    if not isinstance(v, (int, float)) or v <= 0:
        return 10.0
    if v <= 10:
        return 10.0
    if v <= 25:
        return 25.0
    if v <= 50:
        return 50.0
    if v <= 60:
        return 60.0
    if v <= 75:
        return 75.0
    return 100.0




def _chart_nice_count_max(v: float) -> float:
    """Round a count axis maximum to a readable 1/2/5 × 10^n boundary."""
    if not isinstance(v, (int, float)) or v <= 0:
        return 10.0
    exponent = math.floor(math.log10(v))
    base = 10 ** exponent
    scaled = v / base
    if scaled <= 1:
        nice = 1
    elif scaled <= 2:
        nice = 2
    elif scaled <= 5:
        nice = 5
    else:
        nice = 10
    return float(nice * base)


def _axis_count_label(v: float) -> str:
    if abs(v) >= 1_000_000_000:
        return f"{v / 1_000_000_000:.1f}B"
    if abs(v) >= 1_000_000:
        return f"{v / 1_000_000:.1f}M"
    if abs(v) >= 1_000:
        return f"{v / 1_000:.1f}K"
    return f"{int(round(v)):,}"


def _svg_smooth_path(points: List[tuple]) -> str:
    """Build a smooth SVG path for one CONTIGUOUS run of points."""
    if not points:
        return ""
    if len(points) == 1:
        x, y = points[0]
        return f"M {x:.2f} {y:.2f}"
    d = f"M {points[0][0]:.2f} {points[0][1]:.2f}"
    for i in range(1, len(points) - 1):
        x, y = points[i]
        nx, ny = points[i + 1]
        mx, my = (x + nx) / 2.0, (y + ny) / 2.0
        d += f" Q {x:.2f} {y:.2f} {mx:.2f} {my:.2f}"
    x, y = points[-1]
    d += f" T {x:.2f} {y:.2f}"
    return d


def _svg_static_chart(payload: Dict[str, Any], metric: str, chart_id: int) -> str:
    """Pre-render the chart so it remains visible even when JavaScript is blocked."""
    series = (payload.get("metrics") or {}).get(metric) or []
    days = payload.get("days") or []
    if not series or not days:
        return '<text x="600" y="165" text-anchor="middle" fill="#B9D4E4" font-size="12">No data for this metric</text>'

    colors = ["#66F06C", "#61F6EA", "#9B8BFF", "#FF6DB2", "#DAFF56", "#55B9FF"]
    dashes = ["", "13 7", "3 6", "18 6 3 6", "2 4", "10 4 2 4"]
    vals = [float(v) for s in series for v in s.get("values", []) if v is not None]
    ymax = (_chart_nice_count_max(max(vals) if vals else 0.0) if metric == "rows" else _chart_nice_max(max(vals) if vals else 0.0))
    W, H, L, R, T, B = 1200.0, 330.0, 48.0, 18.0, 20.0, 43.0
    PW, PH = W - L - R, H - T - B

    def xp(i: int) -> float:
        if len(days) <= 1:
            return L + PW / 2.0
        return L + (i / (len(days) - 1)) * PW

    def yp(v: float) -> float:
        vv = max(0.0, min(ymax, float(v)))
        return T + PH - (vv / ymax) * PH

    out = []
    # Glow filters.
    out.append('<defs>')
    for si, color in enumerate(colors[:len(series)]):
        fid = f"sglow-{chart_id}-{metric}-{si}"
        out.append(f'<filter id="{fid}" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="2.2" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>')
    out.append('</defs>')

    # Grid and y labels.
    for i in range(5):
        value = ymax * (i / 4.0)
        yy = yp(value)
        out.append(f'<line x1="{L:.1f}" y1="{yy:.1f}" x2="{W-R:.1f}" y2="{yy:.1f}" class="grid-line"/>')
        label = _axis_count_label(value) if metric == "rows" else (f"{value:.1f}%" if value < 10 else f"{value:.0f}%")
        out.append(f'<text x="{L-8:.1f}" y="{yy+3:.1f}" text-anchor="end" class="axis-label">{label}</text>')

    # Date ticks: all for 7-day window; otherwise up to 7 evenly spaced ticks.
    tick_count = min(7, len(days))
    if tick_count == 1:
        tick_idx = [0]
    else:
        tick_idx = sorted(set(round(i * (len(days)-1) / (tick_count-1)) for i in range(tick_count)))
    for i in tick_idx:
        xx = xp(i)
        out.append(f'<line x1="{xx:.1f}" y1="{T:.1f}" x2="{xx:.1f}" y2="{T+PH:.1f}" class="grid-line"/>')
        out.append(f'<text x="{xx:.1f}" y="{H-15:.1f}" text-anchor="middle" class="axis-label">{html.escape(str(days[i]))}</text>')

    # Plot every series. Denominator-free/no-row dates are already normalized to 0%\n    # in the chart payload to match the DQ Trending UI.
    for si, s in enumerate(series):
        color = colors[si % len(colors)]
        dash = dashes[si % len(dashes)]
        vals_s = s.get("values") or []
        runs: List[List[tuple]] = []
        run: List[tuple] = []
        for i, v in enumerate(vals_s):
            if v is None:
                if run:
                    runs.append(run)
                    run = []
                continue
            run.append((xp(i), yp(float(v))))
        if run:
            runs.append(run)

        for run_idx, pts in enumerate(runs):
            if len(pts) == 1:
                x0, y0 = pts[0]
                out.append(f'<circle cx="{x0:.2f}" cy="{y0:.2f}" r="{3.0 + si*0.55:.2f}" fill="none" stroke="{color}" stroke-width="1.8" filter="url(#sglow-{chart_id}-{metric}-{si})"/>')
                continue
            d = _svg_smooth_path(pts)
            dash_attr = f' stroke-dasharray="{dash}"' if dash else ''
            out.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{2.8 if si == 0 else 2.2}" stroke-linecap="round" stroke-linejoin="round" opacity="{0.96 if si == 0 else 0.86}"{dash_attr} filter="url(#sglow-{chart_id}-{metric}-{si})"/>')
        # Visible point rings make identical paths clearly multi-series.
        for i, v in enumerate(vals_s):
            if v is None:
                continue
            out.append(f'<circle cx="{xp(i):.2f}" cy="{yp(float(v)):.2f}" r="{2.2 + si*0.72:.2f}" fill="none" stroke="{color}" stroke-width="1.35" opacity="0.90"/>')

    return ''.join(out)


def render_trend_chart(res: Dict[str, Any], idx: int) -> str:
    payload = _chart_payload(res)
    if not payload:
        return '<div class="trend-panel trend-empty"><b>Interactive trend</b><span>No chartable percentage data for this object.</span></div>'
    safe_json = json.dumps(payload, separators=(",", ":")).replace("</", "<" + "\\/")
    default_metric = payload["defaultMetric"]
    return (
        f'<div class="trend-panel" data-chart-id="{idx}" data-default-metric="{default_metric}">'
        '<div class="trend-head"><div><div class="trend-kicker">INTERACTIVE TREND</div>'
        '<div class="trend-title">Column trend</div>'
        '<div class="trend-note">Switch between profile percentages and row counts · top series shown on the graph · hover or tap for exact day-level values</div></div>'
        '<div class="metric-tabs" role="group" aria-label="Trend metric">'
        '<button type="button" data-metric="null">Null %</button>'
        '<button type="button" data-metric="neg">Negative %</button>'
        '<button type="button" data-metric="zero">Zero %</button>'
        '<button type="button" data-metric="rows">ROWS</button>'
        '</div></div>'
        '<div class="trend-status"></div>'
        f'<div class="chart-shell"><svg class="trend-svg" viewBox="0 0 1200 330" preserveAspectRatio="none" aria-label="Column trend chart">{_svg_static_chart(payload, default_metric, idx)}</svg><div class="chart-tooltip"></div></div>'
        '<div class="series-legend"></div>'
        f'<script type="application/json" class="chart-data">{safe_json}</script>'
        '</div>'
    )

def _row_delta_label(alert: Dict[str, Any]) -> str:
    if alert.get("from_zero"):
        return "rise from zero"
    value = alert.get("delta_pct")
    if value is None:
        return "—"
    return f"{float(value):+.1f}%"


def render_fluctuation_summary(res: Dict[str, Any]) -> str:
    """Detailed HTML review summary.

    Null/Negative/Zero: material rises only.
    TOTAL row count: material rises and falls.
    """
    metric_alerts = res.get("html_metric_rise_alerts") or []
    row_alerts = res.get("row_total_alerts") or []
    object_name = html.escape(str(res.get("entry", {}).get("display_name", "object")))

    combined = []
    for a in metric_alerts:
        combined.append(("METRIC", float(a.get("abs_delta_pct") or 0.0), a))
    for a in row_alerts:
        combined.append(("ROWS", float(a.get("abs_delta_pct") or 0.0), a))
    combined.sort(key=lambda x: x[1], reverse=True)

    if not combined:
        return (
            '<section class="object-alert-summary clear">'
            f'<div class="object-alert-head"><b>REVIEW CHECK · {object_name}</b>'
            f'<span>No configured Null/Negative/Zero rise threshold and no configured TOTAL row-count '
            f'rise/fall threshold were breached in this {DAYS}-day window. '
            f'{html.escape(_profile_threshold_text(res.get("entry") or {}))} · '
            f'{html.escape(_rows_threshold_text(res.get("entry") or {}))}.</span></div>'
            '</section>'
        )

    shown = combined[:FLUCTUATION_SUMMARY_LIMIT]
    items = []
    for alert_type, _score, a in shown:
        if alert_type == "METRIC":
            items.append(
                '<div class="object-alert-item">'
                f'<div><b>{html.escape(str(a["column"]))}</b>'
                f'<span>{html.escape(str(a["metric"]))} vs 30-day average · '
                f'{_short_date(a["to_day"])} · '
                f'baseline {a["from_pct"]:.1f}% → current {a["to_pct"]:.1f}%</span></div>'
                f'<strong>↑ +{abs(float(a["delta_pct"])):.1f} percentage points</strong>'
                '</div>'
            )
        else:
            direction = "↑" if a.get("direction") == "RISE" else "↓"
            items.append(
                '<div class="object-alert-item row-volume-alert">'
                '<div><b>TOTAL ROW COUNT</b>'
                f'<span>{a.get("direction", "").title()} vs 30-day average · '
                f'{_short_date(a["to_day"])} · '
                f'baseline {float(a.get("baseline_count") or 0):,.1f} → current {int(a["to_count"]):,}</span></div>'
                f'<strong>{direction} {_row_delta_label(a)}</strong>'
                '</div>'
            )

    more = len(combined) - len(shown)
    return (
        '<section class="object-alert-summary">'
        f'<div class="object-alert-head"><b>REVIEW ALERTS · {object_name} · {len(combined)} TOTAL</b>'
        f'<span>{html.escape(_profile_threshold_text(res.get("entry") or {}))} · '
        f'{html.escape(_rows_threshold_text(res.get("entry") or {}))}</span></div>'
        f'<div class="object-alert-grid">{"".join(items)}</div>'
        + (f'<div class="object-alert-more">+ {more} additional alert(s) for this object.</div>' if more > 0 else '')
        + '</section>'
    )


def render_audit_context(res: Dict[str, Any]) -> str:
    audit = res.get("audit_context") or {}
    workflows = audit.get("workflows") or []
    excluded = audit.get("excluded_history_dates") or []

    if not workflows and not excluded and not audit.get("audit_error"):
        return (
            '<div class="audit-context"><b>AUDIT CONTEXT</b>'
            '<span>No matching target-table audit workflow was found in the configured lookback window.</span></div>'
        )

    parts = []
    if workflows:
        parts.append("Workflow(s): " + ", ".join(str(x) for x in workflows))
    if audit.get("history_today"):
        count = audit.get("history_today_target_count")
        count_text = f" · target rows {int(count):,}" if count is not None else ""
        parts.append(f"History today: {_today_iso()}{count_text}")
    if excluded:
        parts.append(
            "History snapshot(s) excluded from 30-day baseline: "
            + ", ".join(str(x) for x in excluded)
        )
    if audit.get("audit_error"):
        parts.append("Audit warning: " + str(audit.get("audit_error")))

    return (
        '<div class="audit-context"><b>AUDIT CONTEXT</b>'
        f'<span>{html.escape(" · ".join(parts))}</span></div>'
    )


def render_detail_card(res: Dict[str, Any], idx: int) -> str:
    entry = res["entry"]
    anchor = _anchor_for(entry)
    failed = not res.get("ok")
    open_attr = " open"  # Expanded by default for every object
    peaks = _report_metrics(res)

    if failed:
        content = f'<div class="error-box"><b>FAILED:</b> {html.escape(res.get("error") or "unknown")}</div>'
    else:
        data = res.get("data") or {}
        columns_meta = data.get("columns") or []
        series = data.get("series") or []
        # Detailed HTML percentage matrices highlight rises only.
        alert_map = {
            (str(a.get("metric")), str(a.get("column")), str(a.get("to_day"))): float(a.get("delta_pct"))
            for a in (res.get("html_metric_rise_alerts") or [])
            if a.get("metric") in ("Null", "Negative", "Zero")
        }
        content = (
            render_audit_context(res)
            + render_fluctuation_summary(res)
            + render_trend_chart(res, idx)
            + render_notnull_rows_matrix(
                columns_meta,
                series,
                idx,
                row_alerts=res.get("row_count_alerts") or [],
                row_threshold=_metric_threshold(res, "Rows"),
            )
            + render_matrix("null", "Null %", columns_meta, series, alert_map=alert_map)
            + render_matrix("neg", "Negative %", columns_meta, series, ["numeric"], alert_map=alert_map)
            + render_matrix("zero", "Zero %", columns_meta, series, ["numeric"], alert_map=alert_map)
        )

    def fmt(v: Optional[float]) -> str:
        return "—" if v is None else f"{v:.1f}%"

    failure_badge = '<span class="badge failed">FAILED</span>' if failed else ''
    no_data_note = (
        ' · <b style="color:#5B6F7D;">Executive no-data check: EXCLUDED BY CONFIG</b>'
        if not entry.get("no_data_check", True) else ''
    )
    return (
        f'<details class="table-card" data-failed="{1 if failed else 0}" data-name="{html.escape(entry["display_name"].lower())}" data-index="{idx}" id="{anchor}"{open_attr}>'
        '<summary>'
        f'<div class="summary-left">{failure_badge}<span class="table-name">{html.escape(entry["display_name"])} </span></div>'
        '</summary>'
        f'<div class="meta">Date column <code>{html.escape(entry["date_column"])} </code> · {DAYS}-day report · {BASELINE_DAYS}-day average baseline · {res["column_count"]} columns · Runtime {res["elapsed_s"]}s · ' + (f'<b style="color:#5B46B2;">{res.get("html_alert_count", 0)} review alert(s)</b> · ' if res.get("html_alert_count", 0) else '') + f'Use <b>ROWS</b> for the row-count graph and full column/day count matrix{no_data_note} · Highest observed: {_peak_text(res)}</div>'
        f'<div class="card-body">{content}</div>'
        '</details>'
    )


def render_detail_report(results: List[Dict[str, Any]], total_elapsed: float) -> str:
    generated = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    aggregate_validation_s = _aggregate_validation_seconds(results)
    failed_n = sum(1 for r in results if not r.get("ok"))
    fluctuation_alerts = _all_fluctuation_alerts(results)
    total_columns = sum(int(r.get("column_count") or 0) for r in results if r.get("ok"))
    total_rows = sum(int(r.get("row_count_total") or 0) for r in results if r.get("ok") and r.get("row_count_total") is not None)
    cards = "".join(render_detail_card(r, i) for i, r in enumerate(results))
    pulse_uri = _asset_data_uri(PULSE_GIF)
    wave_uri = _asset_data_uri(WAVE_GIF)
    fail_uri = _asset_data_uri(FAILED_GIF)

    rows = []
    for i, r in enumerate(results):
        e = r["entry"]
        p = _report_metrics(r)
        failed = not r.get("ok")
        def fmt(v: Optional[float]) -> str:
            return "—" if v is None else f"{v:.1f}%"
        if failed:
            result = f'<span class="badge failed"><img src="{fail_uri}" width="14" height="14" alt=""> FAILED</span>'
        elif r.get("html_alert_count", 0):
            result = f'<span class="badge fluct">REVIEW {r.get("html_alert_count", 0)}</span>'
        else:
            result = '<span class="quiet">—</span>'
        rows.append(
            f'<button class="index-row" type="button" data-index="{i}" data-failed="{1 if failed else 0}" data-name="{html.escape(e["display_name"].lower())}" onclick="jumpToCard({i})">'
            f'<span class="index-name">{html.escape(e["display_name"])}</span>'
            f'<span>{html.escape(e["date_column"])}</span>'
            f'<span>{r.get("column_count") or "—"}</span>'
            f'<span class="rows-index">{_fmt_row_count(r.get("row_count_total"))}</span>'
            f'<span class="pct">{fmt(p["Null"])}</span>'
            f'<span class="pct">{fmt(p["Negative"])}</span>'
            f'<span class="pct">{fmt(p["Zero"])}</span>'
            f'<span>{result}</span>'
            '</button>'
        )

    # Alerts are rendered inside each object card so the visible page and alerts always match.


    css = f"""
    :root{{--navy:{BRAND_NAVY};--blue:{BRAND_BLUE};--cyan:{BRAND_CYAN};--green:{BRAND_GREEN};--violet:{BRAND_VIOLET};--ink:#163248;--muted:#6a8294;--line:#d8e5ee;--bg:#eef5f9;}}
    *{{box-sizing:border-box}} html{{scroll-behavior:smooth}} body{{margin:0;background:radial-gradient(circle at 10% 0,#dff5ff 0,#eef5f9 35%,#f6f9fb 100%);font-family:Inter,Segoe UI,Arial,sans-serif;color:var(--ink)}}
    .hero{{position:relative;overflow:hidden;background:linear-gradient(122deg,#041526 0%,#07365c 52%,#075786 100%);color:white;padding:24px 34px 18px;border-top:6px solid var(--cyan);box-shadow:0 10px 40px rgba(3,35,61,.28)}}
    .hero:after{{content:'';position:absolute;inset:-40%;background:radial-gradient(circle,rgba(0,199,242,.18),transparent 36%);animation:drift 7s linear infinite;pointer-events:none}} @keyframes drift{{0%{{transform:translateX(-10%)}}50%{{transform:translateX(16%)}}100%{{transform:translateX(-10%)}}}}
    .brandline{{display:flex;align-items:center;gap:15px;position:relative;z-index:1}} .pulse{{width:74px;height:74px;filter:drop-shadow(0 0 12px rgba(0,199,242,.7))}} .brand{{font-size:22px;font-weight:900;letter-spacing:2.4px;text-shadow:0 0 14px rgba(0,199,242,.7)}}
    .eyebrow{{font-size:10px;letter-spacing:1.5px;text-transform:uppercase;font-weight:900;color:var(--cyan)}} h1{{margin:7px 0 3px;font-size:30px}} .sub{{font-size:12px;color:#bdd6e7}} .wave{{width:100%;height:34px;object-fit:cover;display:block;margin-top:12px;opacity:.95}}
    .facts{{position:relative;z-index:2;display:grid;grid-template-columns:repeat(5,1fr);margin-top:10px;border:1px solid rgba(255,255,255,.13);border-radius:12px;overflow:hidden;background:rgba(4,23,42,.62);backdrop-filter:blur(8px)}} .fact{{padding:9px 12px;border-right:1px solid rgba(255,255,255,.11)}} .fact:last-child{{border-right:0}} .fact small{{display:block;font-size:9px;letter-spacing:1px;color:#8fb0c7;font-weight:800}} .fact b{{display:block;margin-top:2px;color:#fff;font-size:14px}}
    .wrap{{max-width:1540px;margin:auto;padding:20px}} .toolbar{{position:sticky;top:0;z-index:12;background:rgba(238,245,249,.94);backdrop-filter:blur(14px);padding:10px 0;border-bottom:1px solid #ccdde8;display:flex;gap:8px;align-items:center;flex-wrap:wrap}}
    .search{{min-width:330px;flex:1;padding:11px 13px;border:1px solid #bcd0df;border-radius:10px;background:#fff;font-size:13px;box-shadow:0 4px 15px rgba(17,55,82,.05)}} button.ctrl{{border:1px solid #bdd1df;background:#fff;border-radius:18px;padding:8px 12px;font-weight:800;color:#38566b;cursor:pointer}} button.ctrl:hover,button.ctrl.active{{background:var(--blue);color:#fff;border-color:var(--blue);box-shadow:0 0 15px rgba(0,115,209,.28)}}
    .section-title{{display:flex;justify-content:space-between;align-items:end;margin:18px 0 8px}} .section-title h2{{margin:0;font-size:16px}} .section-title span{{font-size:10px;color:var(--muted)}}
    .index{{background:#fff;border:1px solid var(--line);border-radius:14px;overflow:hidden;box-shadow:0 8px 26px rgba(15,58,87,.07)}} .index-head,.index-row{{display:grid;grid-template-columns:minmax(260px,1.6fr) 130px 65px 105px 90px 90px 90px 100px;gap:8px;align-items:center;padding:9px 12px}}
    .index-head{{background:#092942;color:#cce3f2;font-size:9px;font-weight:900;letter-spacing:.6px}} .index-row{{width:100%;border:0;border-bottom:1px solid #edf2f5;background:#fff;text-align:left;color:#425d70;font-size:11px;cursor:pointer}} .index-row:nth-child(odd){{background:#fbfdfe}} .index-row:hover{{background:#eaf8ff}} .index-name{{font-weight:800;color:#17394f}} .pct{{font-weight:800}} .quiet{{color:#a0aeba}}
    .badge{{display:inline-flex;align-items:center;gap:4px;border-radius:15px;padding:4px 8px;font-size:9px;font-weight:900;letter-spacing:.5px;text-align:center}} .badge.failed{{background:#ffe7ea;color:#a7192c;border:1px solid #ff9eaa;box-shadow:0 0 13px rgba(217,40,62,.18)}} .badge.fluct{{background:#efe9ff;color:#5b46b2;border:1px solid #b9a9ee;box-shadow:0 0 12px rgba(116,87,217,.18)}} .badge img{{vertical-align:middle}}
    .legend-panel{{display:flex;flex-wrap:wrap;gap:9px 12px;align-items:center;background:linear-gradient(90deg,#ffffff,#f5fbff);border:1px solid var(--line);border-left:5px solid var(--cyan);border-radius:12px;padding:11px 14px;margin:12px 0 16px;box-shadow:0 7px 20px rgba(15,58,87,.05)}} .legend-title{{font-size:10px;font-weight:900;letter-spacing:.8px;color:#294e66;margin-right:4px}} .legend-item{{display:inline-flex;align-items:center;gap:6px;font-size:10px;color:#536f82;white-space:nowrap}} .legend-chip{{min-width:45px;text-align:center;border-radius:12px;padding:3px 7px;font-size:9px;font-weight:900;border:1px solid}} .legend-chip.na{{background:#fafcfd;color:#8999a5;border-color:#dce5eb}} .legend-chip.good{{background:#e8f7ef;color:#176b43;border-color:#97d8b4}} .legend-chip.warn{{background:#fff1cb;color:#835600;border-color:#f2c45c}} .legend-chip.bad{{background:#ffe5e8;color:#aa2030;border-color:#ff9aa6}} .legend-chip.fail{{background:#d9283e;color:#fff;border-color:#a91e31}} .legend-chip.change{{background:#efe9ff;color:#5b46b2;border-color:#b9a9ee}} .legend-chip.rowrise{{background:#F2EDFF;color:#503A9C;border-color:#7B61D1}} .legend-chip.rowfall{{background:#EAF7FC;color:#12617F;border-color:#2497C4}}
    .method-panel{{display:flex;align-items:flex-start;gap:12px;margin:0 0 16px;padding:11px 14px;border-radius:12px;background:#f7f5ff;border:1px solid #d8cff8;border-left:5px solid #7457d9;color:#536178}} .method-panel b{{font-size:10px;color:#4d3ba2;letter-spacing:.45px;white-space:nowrap}} .method-panel span{{font-size:10px;line-height:1.5}} .method-panel code{{background:#eee9ff;color:#4d3ba2;padding:2px 5px;border-radius:5px;font-weight:800}} .object-alert-summary{{margin:0 0 14px;border:1px solid #c9bcf7;border-left:5px solid #7457d9;border-radius:12px;background:linear-gradient(90deg,#f8f5ff,#fcfbff);overflow:hidden;box-shadow:0 7px 20px rgba(82,61,155,.08)}} .object-alert-summary.clear{{border-color:#cfe7dc;border-left-color:#3a9c72;background:linear-gradient(90deg,#f4fbf7,#fbfefd)}} .object-alert-head{{display:flex;justify-content:space-between;gap:12px;align-items:center;padding:10px 13px;background:#eee9ff;border-bottom:1px solid #d9d0f7}} .object-alert-summary.clear .object-alert-head{{background:#edf8f2;border-bottom-color:#d7ecdf}} .object-alert-head b{{font-size:11px;color:#4d3ba2;letter-spacing:.45px}} .object-alert-summary.clear .object-alert-head b{{color:#277253}} .object-alert-head span{{font-size:9px;color:#7466a8}} .object-alert-summary.clear .object-alert-head span{{color:#5d806f}} .object-alert-grid{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))}} .object-alert-item{{padding:9px 12px;border-bottom:1px solid #e2dcf7;display:flex;align-items:center;justify-content:space-between;gap:10px}} .object-alert-item:nth-child(odd){{border-right:1px solid #e2dcf7}} .object-alert-item b{{display:block;font-size:10px;color:#344f61}} .object-alert-item span{{display:block;margin-top:2px;font-size:9px;color:#746a98}} .object-alert-item strong{{color:#5b46b2;font-size:11px;white-space:nowrap}} .object-alert-more{{padding:7px 12px;font-size:9px;color:#746a98;background:#f8f5ff}} .audit-context{{margin:12px 0;padding:10px 12px;border:1px solid #B7DDEA;border-left:4px solid #00A6C8;border-radius:10px;background:#F3FBFE}} .audit-context b{{display:block;color:#075C78;font-size:10px;letter-spacing:.7px}} .audit-context span{{display:block;margin-top:4px;color:#36576B;font-size:10px;line-height:15px;font-weight:650}} .cell.change-alert{{outline:2px solid #7457d9;outline-offset:-2px;box-shadow:inset 0 0 0 1px #c9bcf7,0 0 8px rgba(116,87,217,.32)!important}} .fluct-summary{{margin:12px 0 16px;border:1px solid #c9bcf7;border-left:5px solid #7457d9;border-radius:12px;background:linear-gradient(90deg,#f8f5ff,#fcfbff);overflow:hidden;box-shadow:0 7px 20px rgba(82,61,155,.08)}} .fluct-head{{display:flex;justify-content:space-between;gap:12px;align-items:center;padding:10px 13px;background:#eee9ff;border-bottom:1px solid #d9d0f7}} .fluct-head b{{font-size:11px;color:#4d3ba2;letter-spacing:.5px}} .fluct-head span{{font-size:9px;color:#7466a8}} .fluct-grid{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0}} .fluct-item{{border:0;border-bottom:1px solid #e2dcf7;background:transparent;padding:9px 12px;text-align:left;cursor:pointer;display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px;align-items:center}} .fluct-item:nth-child(odd){{border-right:1px solid #e2dcf7}} .fluct-item:hover{{background:#f1ecff}} .fluct-main{{min-width:0}} .fluct-main b{{display:block;font-size:10px;color:#344f61;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}} .fluct-main span{{display:block;margin-top:2px;font-size:9px;color:#746a98;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}} .fluct-delta{{font-size:11px;font-weight:900;color:#5b46b2;white-space:nowrap}} .fluct-more{{padding:8px 12px;font-size:9px;color:#746a98;background:#f8f5ff}}
    .table-card{{background:#fff;border:1px solid var(--line);border-radius:14px;margin:12px 0;box-shadow:0 8px 24px rgba(15,58,87,.06);overflow:hidden}} .table-card[open]{{box-shadow:0 10px 32px rgba(0,115,209,.13);border-color:#b5d9ef}}
    .table-card summary{{list-style:none;cursor:pointer;padding:14px 16px;display:flex;justify-content:space-between;gap:16px;align-items:center;background:linear-gradient(90deg,#fff,#f8fcfe)}} .table-card summary::-webkit-details-marker{{display:none}} .summary-left{{display:flex;gap:9px;align-items:center;min-width:320px}} .table-name{{font-size:14px;font-weight:900}}
    .summary-metrics{{display:none}} .rows-index{{display:inline-block;font-weight:900;color:#0879a8;letter-spacing:.2px}}
    .meta{{padding:8px 16px;background:#f3f8fb;border-top:1px solid #e5eef3;border-bottom:1px solid #e5eef3;color:#627c8e;font-size:11px}} code{{background:#e8f1f6;padding:2px 5px;border-radius:4px}}
    .card-body{{padding:12px 14px 18px}} .matrix-title{{font-size:12px;font-weight:900;margin:14px 0 5px;color:#163c55}} .matrix-scroll{{overflow:auto;border:1px solid #d8e5ed;border-radius:8px;box-shadow:inset 0 0 18px rgba(20,74,105,.03)}}
    .heatmap{{border-collapse:collapse;font-size:10px;min-width:100%}} .heatmap th{{position:sticky;top:0;background:#0B3654;color:#FFFFFF;border:1px solid #274E68;padding:7px 6px;white-space:nowrap;z-index:1;font-size:10px;font-weight:900}} .colhead{{left:0;z-index:3!important}} .colname{{position:sticky;left:0;background:#FFFFFF!important;color:#173D55;font-weight:900;border:1px solid #DCE5EB;padding:7px 8px;white-space:nowrap;z-index:2;font-size:10px}} .colname small{{display:block;color:#8095A4;font-weight:600;font-size:8px;margin-top:2px}} .cell{{border:1px solid #E3EAF0;padding:7px 7px;text-align:right;white-space:nowrap;font-size:10px;line-height:13px}}
    .cell.na{{background:#FAFCFD;color:#8B9AA6;font-weight:700}} .rows-matrix-block{{margin-top:14px}} .rows-matrix-note{{font-size:9px;font-weight:700;color:#6B8292}} .rows-scroll{{}} .rows-heatmap .count-cell{{border:1px solid #dceaf1;padding:6px 8px;text-align:right;white-space:nowrap;color:#173d55;font-weight:900;background:#f7fcfe;position:relative}} .rows-heatmap .count-cell:nth-child(even){{background:#f1f9fc}} .rows-heatmap .count-zero{{color:#8ca2af;font-weight:700}} .rows-heatmap .row-rise{{background:#F2EDFF!important;color:#503A9C!important;outline:2px solid #7B61D1;outline-offset:-2px;box-shadow:inset 0 0 0 1px #D4C9FF,0 0 8px rgba(123,97,209,.22)}} .rows-heatmap .row-fall{{background:#EAF7FC!important;color:#12617F!important;outline:2px solid #2497C4;outline-offset:-2px;box-shadow:inset 0 0 0 1px #B9E2F2,0 0 8px rgba(36,151,196,.20)}} .row-change-arrow{{display:inline-block;margin-left:5px;font-size:10px;font-weight:900}} .rows-legend-rise{{color:#D7CCFF;font-weight:900}} .rows-legend-fall{{color:#8FE5FF;font-weight:900}} .cell.good{{background:#E9F8EF;color:#176B43;font-weight:800}} .cell.warn{{background:#FFF2CF;color:#8A5A00;font-weight:800}} .cell.bad{{background:#FFE7EA;color:#B42335;font-weight:800;box-shadow:inset 0 0 8px rgba(217,40,62,.08)}}
    .trend-panel{{position:relative;margin:4px 0 18px;padding:14px 16px 12px;border-radius:13px;border:1px solid #1a5077;background:linear-gradient(145deg,#061a2d 0%,#0a3153 54%,#0b4168 100%);box-shadow:inset 0 0 35px rgba(0,199,242,.06),0 10px 28px rgba(4,39,65,.13);color:#dff4ff;overflow:hidden}} .trend-panel:before{{content:'';position:absolute;inset:-55% auto auto -18%;width:58%;height:150%;background:radial-gradient(circle,rgba(0,199,242,.12),transparent 62%);pointer-events:none;animation:chartGlow 7s ease-in-out infinite}} @keyframes chartGlow{{0%,100%{{transform:translateX(0)}}50%{{transform:translateX(115%)}}}}
    .trend-head{{position:relative;z-index:2;display:flex;align-items:flex-start;justify-content:space-between;gap:14px;flex-wrap:wrap}} .trend-kicker{{font-size:8px;letter-spacing:1.4px;font-weight:900;color:#54d9f8}} .trend-title{{font-size:15px;font-weight:900;color:#fff;margin-top:2px}} .trend-note{{font-size:9px;color:#8fb7cd;margin-top:3px}} .metric-tabs{{display:flex;gap:5px;flex-wrap:wrap}} .metric-tabs button{{border:1px solid #286083;background:#082640;color:#9fc7dc;border-radius:14px;padding:6px 10px;font-size:9px;font-weight:900;cursor:pointer}} .metric-tabs button:hover,.metric-tabs button.active{{background:#0b6da8;color:#fff;border-color:#22c8ed;box-shadow:0 0 14px rgba(0,199,242,.26)}} .metric-tabs button:disabled{{opacity:.35;cursor:not-allowed}}
    .trend-status{{position:relative;z-index:2;font-size:9px;color:#8fb7cd;margin:8px 0 2px}} .trend-status b{{color:#57d8f4}} .chart-shell{{position:relative;z-index:2;width:100%;height:330px;border-top:1px solid rgba(95,176,218,.16);margin-top:5px}} .trend-svg{{display:block;width:100%;height:330px;overflow:visible}} .chart-tooltip{{position:absolute;display:none;min-width:165px;max-width:250px;padding:8px 10px;border-radius:9px;background:rgba(3,18,32,.96);border:1px solid #2f7ea8;color:#e9f8ff;font-size:9px;line-height:1.45;box-shadow:0 0 20px rgba(0,199,242,.18);pointer-events:none;z-index:5}} .chart-tooltip b{{color:#fff;font-size:10px}} .chart-tooltip .tt-row{{display:flex;align-items:center;justify-content:space-between;gap:12px;white-space:nowrap}} .chart-tooltip .tt-dot{{width:7px;height:7px;border-radius:50%;display:inline-block;margin-right:5px;box-shadow:0 0 7px currentColor}}
    .series-legend{{position:relative;z-index:2;display:flex;flex-wrap:wrap;gap:7px 13px;margin-top:4px}} .series-key{{display:inline-flex;align-items:center;gap:6px;color:#a8c8da;font-size:9px}} .series-key i{{display:inline-block;width:9px;height:9px;border-radius:50%;box-shadow:0 0 7px currentColor}} .trend-empty{{display:flex;gap:10px;align-items:center;color:#9fbccc}} .trend-empty b{{color:#fff}} .trend-empty span{{font-size:10px}}
    .trend-line{{fill:none;stroke-width:2.8;stroke-linecap:round;stroke-linejoin:round;vector-effect:non-scaling-stroke;filter:drop-shadow(0 0 6px currentColor)}} .trend-point{{fill:#082640;stroke-width:1.5;opacity:.92;vector-effect:non-scaling-stroke;filter:drop-shadow(0 0 4px currentColor)}} .overlap-note{{display:inline-flex;align-items:center;gap:5px;margin-left:6px;padding:2px 7px;border-radius:10px;background:#153d5b;border:1px solid #2a6b94;color:#bdeeff;font-size:8px;font-weight:900;letter-spacing:.25px}} .grid-line{{stroke:#356887;stroke-width:.8;opacity:.75;vector-effect:non-scaling-stroke}} .axis-label{{fill:#b9d4e4;font-size:10px;font-family:Segoe UI,Arial,sans-serif;font-weight:700}} .hover-line{{stroke:#67dffc;stroke-width:1;stroke-dasharray:4 4;opacity:.8;vector-effect:non-scaling-stroke}} .hover-dot{{stroke:#061a2d;stroke-width:2;vector-effect:non-scaling-stroke;filter:drop-shadow(0 0 4px currentColor)}} .motion-dot{{filter:drop-shadow(0 0 6px currentColor)}}
    @keyframes pulsePoint{{0%,100%{{opacity:.45}}50%{{opacity:1}}}} .motion-dot{{animation:pulsePoint 1.2s ease-in-out infinite}}
    .error-box{{background:#ffe9ec;border:1px solid #ffabb5;color:#9b1f30;padding:13px;border-radius:9px;font-weight:700}} .hidden{{display:none!important}} .footer{{font-size:10px;color:#7f93a1;text-align:center;padding:22px 22px 92px}} .floating-pager{{position:fixed;right:22px;top:50%;transform:translateY(-50%);z-index:70;display:flex;flex-direction:column;align-items:stretch;gap:6px;padding:8px;border:1px solid #6fb7d8;border-radius:20px;background:rgba(4,28,48,.94);box-shadow:0 10px 34px rgba(3,35,61,.30),0 0 18px rgba(0,199,242,.18);backdrop-filter:blur(12px)}} .floating-pager button{{min-width:64px;height:34px;border:1px solid #2e6f94;border-radius:12px;background:#082a46;color:#dff7ff;font-size:10px;font-weight:900;cursor:pointer;padding:0 10px}} .floating-pager button:hover:not(:disabled){{background:#087bb6;border-color:#46d8f5;color:#fff;box-shadow:0 0 12px rgba(0,199,242,.28)}} .floating-pager button:disabled{{opacity:.32;cursor:not-allowed}} .floating-pager .page-status{{min-width:64px;max-width:80px;text-align:center;color:#b8d7e8;font-size:9px;line-height:1.35;font-weight:800;white-space:normal;padding:5px 3px;border-top:1px solid rgba(111,183,216,.24);border-bottom:1px solid rgba(111,183,216,.24)}} .help-fab{{position:fixed;right:24px;bottom:22px;z-index:72;width:44px;height:44px;border-radius:50%;border:1px solid #62dcf5;background:linear-gradient(145deg,#063554,#008abf);color:#fff;font-size:20px;font-weight:900;cursor:pointer;box-shadow:0 0 18px rgba(0,199,242,.38),0 8px 28px rgba(2,35,58,.26)}} .help-fab:hover,.help-fab.active{{background:#00a7d5;box-shadow:0 0 25px rgba(0,199,242,.55),0 8px 28px rgba(2,35,58,.26)}} .help-card{{position:fixed;right:24px;bottom:76px;z-index:71;width:330px;max-width:calc(100vw - 32px);padding:14px 15px;border-radius:14px;border:1px solid #79cde9;background:rgba(4,30,51,.97);color:#dff4ff;box-shadow:0 14px 40px rgba(2,31,52,.34),0 0 22px rgba(0,199,242,.13);backdrop-filter:blur(14px)}} .help-card h3{{margin:0 0 8px;font-size:13px;color:#fff}} .help-card p{{margin:5px 0;font-size:10px;line-height:1.45;color:#b8d5e5}} .help-card b{{color:#63def7}} .help-card .help-key{{display:inline-block;min-width:72px;color:#fff;font-weight:900}} .help-card .help-tip{{margin-top:9px;padding-top:8px;border-top:1px solid #275774;color:#91b9cf;font-size:9px}}
    @media(max-width:950px){{.facts{{grid-template-columns:repeat(2,1fr)}}.chart-shell,.trend-svg{{height:260px}}.index-head{{display:none}}.index-row{{grid-template-columns:1fr 110px}}.index-row span:nth-child(n+3):nth-child(-n+7){{display:none}}.table-card summary{{display:block}}.summary-metrics{{justify-content:flex-start;margin-top:8px}}.floating-pager{{left:12px;right:70px;top:auto;bottom:14px;transform:none;flex-direction:row;justify-content:center;align-items:center}}.floating-pager .page-status{{min-width:92px;max-width:none;white-space:nowrap;border-top:0;border-bottom:0}}.floating-pager button{{min-width:34px;padding:0 8px}}.help-fab{{right:14px;bottom:14px}}.help-card{{right:14px;bottom:68px;width:300px}}}}
    """

    js = f"""
    const pageSize={PAGE_SIZE}; let page=1; let failedOnly=false;
    const cards=[...document.querySelectorAll('.table-card')]; const rows=[...document.querySelectorAll('.index-row')]; const q=document.getElementById('q');
    const NS='http://www.w3.org/2000/svg';
    const chartColors=['#66F06C','#61F6EA','#9B8BFF','#FF6DB2','#DAFF56','#55B9FF'];
    const chartDashes=['','13 7','3 6','18 6 3 6','2 4','10 4 2 4'];
    const metricLabels={{null:'Null %',neg:'Negative %',zero:'Zero %',rows:'Rows'}};
    const metricDenom={{null:'as % of daily rows',neg:'as % of non-null values',zero:'as % of non-null values',rows:'TOTAL_ROWS + per-column non-null counts'}};
    function svgEl(tag,attrs={{}}){{const e=document.createElementNS(NS,tag);Object.entries(attrs).forEach(([k,v])=>e.setAttribute(k,String(v)));return e;}}
    function smoothPath(points){{if(!points.length)return '';if(points.length===1)return `M ${{points[0][0]}} ${{points[0][1]}}`;let d=`M ${{points[0][0]}} ${{points[0][1]}}`;for(let i=1;i<points.length-1;i++){{const mx=(points[i][0]+points[i+1][0])/2,my=(points[i][1]+points[i+1][1])/2;d+=` Q ${{points[i][0]}} ${{points[i][1]}} ${{mx}} ${{my}}`;}}const p=points[points.length-1];d+=` T ${{p[0]}} ${{p[1]}}`;return d;}}
    function niceMax(v){{if(!isFinite(v)||v<=0)return 10;if(v<=10)return 10;if(v<=25)return 25;if(v<=50)return 50;if(v<=60)return 60;if(v<=75)return 75;return 100;}}
    function niceCountMax(v){{if(!isFinite(v)||v<=0)return 10;const e=Math.floor(Math.log10(v)),base=Math.pow(10,e),s=v/base;const n=s<=1?1:s<=2?2:s<=5?5:10;return n*base;}}
    function compactCount(v){{if(Math.abs(v)>=1e9)return (v/1e9).toFixed(1)+'B';if(Math.abs(v)>=1e6)return (v/1e6).toFixed(1)+'M';if(Math.abs(v)>=1e3)return (v/1e3).toFixed(1)+'K';return Math.round(v).toLocaleString();}}
    function chartPayload(panel){{try{{return JSON.parse(panel.querySelector('.chart-data').textContent)}}catch(e){{return null;}}}}
    function renderTrend(panel,metric){{
      const payload=chartPayload(panel); if(!payload)return;
      const rowsMatrix=document.getElementById(`rows-matrix-${{panel.dataset.chartId}}`);
      if(rowsMatrix)rowsMatrix.classList.toggle('hidden',metric!=='rows');
      const series=(payload.metrics[metric]||[]); const svg=panel.querySelector('.trend-svg'); const tooltip=panel.querySelector('.chart-tooltip'); const legend=panel.querySelector('.series-legend');
      panel.querySelectorAll('.metric-tabs button').forEach(b=>{{const has=(payload.metrics[b.dataset.metric]||[]).length>0;b.disabled=!has;b.classList.toggle('active',b.dataset.metric===metric);}});
      const signatures=series.map(s=>s.values.map(v=>(v===null||!isFinite(v))?'∅':Number(v).toFixed(6)).join('|'));
      const uniquePaths=new Set(signatures).size;
      const overlapGroups=[...new Set(signatures)].map(sig=>signatures.filter(x=>x===sig).length).filter(n=>n>1);
      const overlapText=overlapGroups.length?` <span class="overlap-note">${{overlapGroups.reduce((a,b)=>a+b,0)}} COLUMNS OVERLAP</span>`:'';
      panel.querySelector('.trend-status').innerHTML=`Showing <b>${{metricLabels[metric]}}</b> <span>${{metricDenom[metric]}} · ${{series.length}} ${{metric==='rows'?'series':'columns'}} · ${{uniquePaths}} unique trend path${{uniquePaths===1?'':'s'}}${{overlapText}}</span>`;
      svg.replaceChildren(); legend.replaceChildren(); tooltip.style.display='none';
      if(!series.length){{svg.appendChild(svgEl('text',{{x:600,y:165,'text-anchor':'middle',class:'axis-label'}})).textContent='No data for this metric';return;}}
      const W=1200,H=330,L=48,R=18,T=20,B=43; const PW=W-L-R,PH=H-T-B; const days=payload.days||[];
      const vals=series.flatMap(s=>s.values.filter(v=>v!==null&&isFinite(v))); const rawMax=Math.max(...vals,0); const yMax=metric==='rows'?niceCountMax(rawMax):niceMax(rawMax);
      const x=i=>L+(days.length<=1?PW/2:(i/(days.length-1))*PW); const y=v=>T+PH-(Math.max(0,Math.min(yMax,v))/yMax)*PH;
      const defs=svgEl('defs'); const filter=svgEl('filter',{{id:`glow-${{panel.dataset.chartId}}-${{metric}}`,x:'-30%',y:'-30%',width:'160%',height:'160%'}}); filter.innerHTML='<feGaussianBlur stdDeviation="2.2" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>';defs.appendChild(filter);svg.appendChild(defs);
      for(let i=0;i<=4;i++){{const value=yMax*(i/4),yy=y(value);svg.appendChild(svgEl('line',{{x1:L,y1:yy,x2:W-R,y2:yy,class:'grid-line'}}));const t=svgEl('text',{{x:L-8,y:yy+3,'text-anchor':'end',class:'axis-label'}});t.textContent=metric==='rows'?compactCount(value):`${{value.toFixed(value<10?1:0)}}%`;svg.appendChild(t);}}
      const tickCount=Math.min(6,days.length); const tickIdx=[...new Set(Array.from({{length:tickCount}},(_,i)=>Math.round(i*(days.length-1)/Math.max(1,tickCount-1))))]; tickIdx.forEach(i=>{{const xx=x(i);svg.appendChild(svgEl('line',{{x1:xx,y1:T,x2:xx,y2:T+PH,class:'grid-line'}}));const t=svgEl('text',{{x:xx,y:H-15,'text-anchor':'middle',class:'axis-label'}});t.textContent=days[i]||'';svg.appendChild(t);}});
      const pointsBySeries=[];
      series.forEach((s,si)=>{{const color=chartColors[si%chartColors.length];const pts=[];const runs=[];let run=[];s.values.forEach((v,i)=>{{if(v!==null&&isFinite(v)){{const pt=[x(i),y(v),i,v];pts.push(pt);run.push(pt);}}else if(run.length){{runs.push(run);run=[];}}}});if(run.length)runs.push(run);pointsBySeries.push(pts);if(!pts.length)return;const dash=chartDashes[si%chartDashes.length];let motionPath='';runs.forEach((seg,segIdx)=>{{if(seg.length===1){{const ring=svgEl('circle',{{cx:seg[0][0],cy:seg[0][1],r:(3+si*.5).toFixed(2),fill:'none',stroke:color,'stroke-width':'1.7'}});svg.appendChild(ring);return;}}const d=smoothPath(seg.map(p=>[p[0],p[1]]));if(!motionPath&&seg.length>1)motionPath=d;const path=svgEl('path',{{d,class:'trend-line',stroke:color,filter:`url(#glow-${{panel.dataset.chartId}}-${{metric}})`,'data-series':si,opacity:si===0?'0.96':'0.88'}});svg.appendChild(path);requestAnimationFrame(()=>{{try{{const len=path.getTotalLength();path.style.strokeDasharray=`${{len}}`;path.style.strokeDashoffset=`${{len}}`;path.style.transition='stroke-dashoffset 1.05s cubic-bezier(.22,.75,.25,1)';requestAnimationFrame(()=>path.style.strokeDashoffset='0');setTimeout(()=>{{path.style.transition='none';path.style.strokeDasharray=dash||'none';path.style.strokeDashoffset='0';}},1120);}}catch(e){{path.style.strokeDasharray=dash||'none';}}}});}});pts.forEach(pt=>{{const ring=svgEl('circle',{{cx:pt[0],cy:pt[1],r:(2.2+si*.72).toFixed(2),class:'trend-point',stroke:color}});svg.appendChild(ring);}});if(si===0&&motionPath&&!matchMedia('(prefers-reduced-motion: reduce)').matches){{const dot=svgEl('circle',{{r:3.5,fill:color,class:'motion-dot'}});const am=svgEl('animateMotion',{{dur:'5.5s',repeatCount:'indefinite',path:motionPath}});dot.appendChild(am);svg.appendChild(dot);}}const overlapN=signatures.filter(x=>x===signatures[si]).length;const key=document.createElement('span');key.className='series-key';key.style.color=color;key.innerHTML=`<i style="background:${{color}}"></i><span>${{s.name}}</span>${{overlapN>1?'<small style="color:#8fb7cd">overlap</small>':''}}`;legend.appendChild(key);}});
      const cross=svgEl('line',{{x1:L,y1:T,x2:L,y2:T+PH,class:'hover-line',visibility:'hidden'}});svg.appendChild(cross); const hoverDots=series.map((s,si)=>{{const c=svgEl('circle',{{r:4,fill:chartColors[si%chartColors.length],class:'hover-dot',visibility:'hidden'}});svg.appendChild(c);return c;}});
      const overlay=svgEl('rect',{{x:L,y:T,width:PW,height:PH,fill:'transparent',style:'cursor:crosshair'}});svg.appendChild(overlay);
      function showAt(clientX,clientY,pin=false){{const rect=svg.getBoundingClientRect();const vx=(clientX-rect.left)/rect.width*W;let idx=Math.round((vx-L)/PW*Math.max(1,days.length-1));idx=Math.max(0,Math.min(days.length-1,idx));const xx=x(idx);cross.setAttribute('x1',xx);cross.setAttribute('x2',xx);cross.setAttribute('visibility','visible');let html=`<b>${{days[idx]||''}}</b>`;const rc=(payload.rowCounts && idx<payload.rowCounts.length)?payload.rowCounts[idx]:null;if(metric!=='rows'&&rc!==null&&rc!==undefined)html+=`<div class="tt-row"><span>Row Count</span><strong>${{Number(rc).toLocaleString()}}</strong></div>`;series.forEach((s,si)=>{{const v=s.values[idx];const d=hoverDots[si];if(v===null||!isFinite(v)){{d.setAttribute('visibility','hidden');return;}}d.setAttribute('cx',xx);d.setAttribute('cy',y(v));d.setAttribute('visibility','visible');const color=chartColors[si%chartColors.length];html+=`<div class="tt-row"><span><i class="tt-dot" style="background:${{color}};color:${{color}}"></i>${{s.name}}</span><strong>${{metric==='rows'?Number(v).toLocaleString():Number(v).toFixed(1)+'%'}}</strong></div>`;}});tooltip.innerHTML=html;tooltip.style.display='block';const shell=panel.querySelector('.chart-shell');const shellRect=shell.getBoundingClientRect();let left=clientX-shellRect.left+12;let top=clientY-shellRect.top+12;left=Math.min(left,shell.clientWidth-260);top=Math.max(4,Math.min(top,shell.clientHeight-130));tooltip.style.left=`${{Math.max(4,left)}}px`;tooltip.style.top=`${{top}}px`;if(pin)panel.dataset.pinned=String(idx);}}
      overlay.addEventListener('pointermove',e=>{{if(panel.dataset.pinned===undefined)showAt(e.clientX,e.clientY);}});overlay.addEventListener('pointerdown',e=>{{showAt(e.clientX,e.clientY,true);}});overlay.addEventListener('pointerleave',()=>{{if(panel.dataset.pinned===undefined){{tooltip.style.display='none';cross.setAttribute('visibility','hidden');hoverDots.forEach(d=>d.setAttribute('visibility','hidden'));}}}});svg.addEventListener('dblclick',()=>{{delete panel.dataset.pinned;tooltip.style.display='none';cross.setAttribute('visibility','hidden');hoverDots.forEach(d=>d.setAttribute('visibility','hidden'));}});
    }}
    function initChart(panel){{if(panel.dataset.ready==='1')return;const payload=chartPayload(panel);if(!payload)return;panel.dataset.ready='1';panel.querySelectorAll('.metric-tabs button').forEach(b=>b.addEventListener('click',()=>{{delete panel.dataset.pinned;renderTrend(panel,b.dataset.metric);}}));renderTrend(panel,payload.defaultMetric||'null');}}
    function initVisibleCharts(){{document.querySelectorAll('.table-card:not(.hidden) .trend-panel').forEach(initChart);}}
    function matches(el){{const text=q.value.trim().toLowerCase();return (!failedOnly||el.dataset.failed==='1')&&(!text||el.dataset.name.includes(text));}}
    function render(){{
      const visible=cards.filter(matches); const pages=Math.max(1,Math.ceil(visible.length/pageSize)); page=Math.min(page,pages);
      const pageCards=visible.slice((page-1)*pageSize,page*pageSize);
      const pageIds=new Set(pageCards.map(c=>Number(c.dataset.index)));
      cards.forEach(c=>c.classList.add('hidden')); pageCards.forEach(c=>c.classList.remove('hidden'));
      rows.forEach(r=>r.classList.toggle('hidden',!pageIds.has(Number(r.dataset.index))));
      document.getElementById('pageInfo').innerHTML=`Page <b>${{page}}</b> / ${{pages}}<br>Object <b>${{visible.length ? ((page-1)*pageSize+1) : 0}}</b> / ${{visible.length}}`;
      document.getElementById('first').disabled=page<=1; document.getElementById('prev').disabled=page<=1; document.getElementById('next').disabled=page>=pages; document.getElementById('last').disabled=page>=pages; requestAnimationFrame(initVisibleCharts);
    }}
    function toggleFailed(btn){{failedOnly=!failedOnly;page=1;btn.classList.toggle('active',failedOnly);render();}}
    function jumpToCard(idx){{q.value='';failedOnly=false;document.getElementById('failedBtn').classList.remove('active');const card=cards.find(c=>Number(c.dataset.index)===idx);const pos=cards.indexOf(card);page=Math.floor(pos/pageSize)+1;render();card.open=true;setTimeout(()=>{{initVisibleCharts();card.scrollIntoView({{behavior:'smooth',block:'start'}});}},30);}}
    function setAll(open){{cards.filter(matches).forEach(c=>c.open=open);if(open)requestAnimationFrame(initVisibleCharts);}}
    function pageTop(){{const target=document.getElementById('tables');if(target)target.scrollIntoView({{behavior:'smooth',block:'start'}});}}
    function goPage(target){{const visible=cards.filter(matches);const pages=Math.max(1,Math.ceil(visible.length/pageSize));page=Math.max(1,Math.min(pages,target));render();pageTop();}}
    q.addEventListener('input',()=>{{page=1;render();}}); document.getElementById('first').onclick=()=>goPage(1); document.getElementById('prev').onclick=()=>goPage(page-1); document.getElementById('next').onclick=()=>goPage(page+1); document.getElementById('last').onclick=()=>{{const visible=cards.filter(matches);goPage(Math.max(1,Math.ceil(visible.length/pageSize)));}};
    const helpFab=document.getElementById('helpFab'),helpCard=document.getElementById('helpCard'); function setHelp(open){{helpCard.classList.toggle('hidden',!open);helpFab.classList.toggle('active',open);helpFab.setAttribute('aria-expanded',open?'true':'false');}} helpFab.addEventListener('click',e=>{{e.stopPropagation();setHelp(helpCard.classList.contains('hidden'));}}); helpCard.addEventListener('click',e=>e.stopPropagation()); document.addEventListener('click',()=>setHelp(false)); document.addEventListener('keydown',e=>{{if(e.key==='Escape')setHelp(false);}}); render();
    """

    return f'''<!DOCTYPE html>
<html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(REPORT_NAME)}</title><style>{css}</style></head>
<body>
<div class="hero">
  <div class="brandline"><img class="pulse" src="{pulse_uri}" alt="Spectrum data pulse"><div><div class="brand">SPECTRUM</div><div class="eyebrow">{html.escape(BRAND_TAGLINE)}</div><h1>{html.escape(REPORT_NAME)}</h1><div class="sub">Generated {generated} · {_VT_ENV} · {html.escape(CONNECTION)} · {DAYS}-day report · {BASELINE_DAYS}-day baseline</div></div></div>
  <img class="wave" src="{wave_uri}" alt="Animated data wave">
  <div class="facts"><div class="fact"><small>OBJECTS</small><b>{len(results)}</b></div><div class="fact"><small>WINDOW</small><b>{DAYS} DAYS</b></div><div class="fact"><small>COLUMNS</small><b>{total_columns:,}</b></div><div class="fact"><small>ROW DETAIL</small><b>PER COLUMN</b></div><div class="fact"><small>TOTAL VALIDATION TIME</small><b>{_format_minutes(aggregate_validation_s)}</b></div></div>
</div>
<div class="wrap">
  <div class="toolbar"><input id="q" class="search" placeholder="Search object name..."><button id="failedBtn" class="ctrl" onclick="toggleFailed(this)">Failed only ({failed_n})</button><button class="ctrl" onclick="setAll(true)">Expand visible</button><button class="ctrl" onclick="setAll(false)">Collapse visible</button></div>
  <div class="legend-panel"><span class="legend-title">VALUE LEVEL</span><span class="legend-item"><span class="legend-chip na">—</span>No data</span><span class="legend-item"><span class="legend-chip good">0.0%</span>Valid zero = Low / green</span><span class="legend-item"><span class="legend-chip good">&lt;2%</span>Low</span><span class="legend-item"><span class="legend-chip warn">2–&lt;10%</span>Moderate</span><span class="legend-item"><span class="legend-chip bad">≥10%</span>High</span><span class="legend-item"><span class="legend-chip fail">FAILED</span>Query/report failure</span><span class="legend-item"><span class="legend-chip change">↑ RISE</span>Null/Negative/Zero rise alert</span><span class="legend-item"><span class="legend-chip rowrise">↑ ROWS</span>Row-count rise</span><span class="legend-item"><span class="legend-chip rowfall">↓ ROWS</span>Row-count fall</span><span class="legend-item"><b>THRESHOLDS</b>&nbsp;= object/metric values from tables.conf</span></div>
  <div class="method-panel"><b>HOW ANOMALY ALERTING WORKS</b><span>
  The visible trend is <b>{DAYS} days</b>, while anomaly baselines use the eligible <b>{BASELINE_DAYS}-day average</b>.
  Null %, Negative % and Zero % alert on <b>rises above the baseline</b> using each object/metric threshold.
  ROWS checks <b>both rises and falls versus the baseline</b>.
  Successful HIST/HISTORY snapshot dates found in <b>{html.escape(AUDIT_TABLE)}</b> are excluded from the baseline so expected backfills do not skew anomalies.
  If history ran for today's snapshot, that table shows <b>today only</b>.
  </span></div>
  <div class="section-title"><h2>Object report</h2><span>Click an object to jump to its matrices · all object sections are expanded by default</span></div>
  <div class="index"><div class="index-head"><span>OBJECT</span><span>DATE COLUMN</span><span>COLS</span><span>ROWS</span><span>PEAK NULL</span><span>PEAK NEG</span><span>PEAK ZERO</span><span>ALERT / RESULT</span></div>{''.join(rows)}</div>
  <div class="section-title" id="tables"><h2>Interactive trends & column/day matrices</h2><span>Cell colors show VALUE LEVEL only: green &lt;2% · amber 2–&lt;10% · red ≥10% · purple outline on Null/Negative/Zero marks configured RISE alerts only · ROWS highlights configured rises and falls</span></div>{cards}
  <div class="footer">Spectrum Charter · Column-Level Volume Trending · Same source trend data as the DQ Trending UI</div>
  <div class="floating-pager" role="navigation" aria-label="Report objects"><button type="button" id="first" title="First object" aria-label="First object">First</button><button type="button" id="prev" title="Previous object" aria-label="Previous object">‹ Prev</button><span class="page-status" id="pageInfo"></span><button type="button" id="next" title="Next object" aria-label="Next object">Next ›</button><button type="button" id="last" title="Last object" aria-label="Last object">Last</button></div>
  <button type="button" class="help-fab" id="helpFab" aria-label="Page help" aria-expanded="false" title="How to use this report">?</button>
  <aside class="help-card hidden" id="helpCard" role="dialog" aria-label="How to use this report"><h3>How to use this report</h3><p><span class="help-key">Object report</span> Summary for every configured object. Use search or Failed only to narrow the list.</p><p><span class="help-key">Profile alert</span> Null %, Negative % and Zero % highlight only material <b>rises above the 30-day average</b>, using the threshold configured for that object and metric. Falls are not highlighted.</p><p><span class="help-key">Trend graph</span> Switch Null %, Negative %, Zero %, or ROWS. ROWS plots TOTAL_ROWS plus the highest-volume per-column non-null count series. Hover/tap for exact day-level values.</p><p><span class="help-key">ROWS</span> Shown as a full column/day table like the percentage matrices. It includes TOTAL_ROWS and every column’s daily non-null count. Both rises and falls that breach the object-level Rows threshold versus the eligible 30-day average are highlighted.</p><p><span class="help-key">History/backfill</span> Successful HIST/HISTORY executions are resolved from the audit table. Their snapshot dates are excluded from baseline calculations; if history ran for today, only today is displayed for that table.</p><p><span class="help-key">Expected no-data</span> Add <code>no_data_check=off</code> for a table that is legitimately empty at times. It stays in the report but is omitted from Leadership Highlights when no data is present.</p><p><span class="help-key">Matrices</span> Green &lt;2% (including valid 0.0%), amber 2–&lt;10%, red ≥10%; — alone means no data/not applicable.</p><p><span class="help-key">Pages</span> Use First, Prev, Next and Last in the floating navigator. Each page shows one object.</p><div class="help-tip">Tip: all object sections open expanded by default. Use Collapse visible when you only need the object index.</div></aside>
</div><script>{js}</script></body></html>'''

def main() -> int:
    if not TABLES_CONF:
        print("VT_TABLES_CONF not set", file=sys.stderr)
        return 2
    entries = read_tables_conf(TABLES_CONF)
    if not entries:
        print("no tables in config", file=sys.stderr)
        return 3

    print(f"<!-- gathering {len(entries)} tables at parallel={MAX_PARALLEL} -->", file=sys.stderr)
    t0 = time.time()
    results: List[Dict[str, Any]] = []
    total_n = len(entries)
    print(file=sys.stderr)
    print(f"=== volume trending: {total_n} tables, parallel={MAX_PARALLEL}, report_days={DAYS}, baseline_days={BASELINE_DAYS}, threshold_default={FLUCTUATION_THRESHOLD_PCT:g}, env={_VT_ENV} ===", file=sys.stderr)
    sys.stderr.flush()

    completed = 0
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL) as ex:
        futs = {ex.submit(gather_one, e): e for e in entries}
        for fut in as_completed(futs):
            res = fut.result()
            e = res["entry"]
            completed += 1
            if res["ok"]:
                status = "ok".ljust(6)
                detail = f"cols={res['column_count']} buckets={res['bucket_count']}"
            else:
                status = "FAIL".ljust(6)
                detail = (res["error"] or "unknown")[:80]
            print(f"[{completed:2d}/{total_n}] {e['display_name']:<60s} {status} {detail} ({res['elapsed_s']}s)", file=sys.stderr)
            sys.stderr.flush()
            results.append(res)

    order = {e["display_name"]: i for i, e in enumerate(entries)}
    results.sort(key=lambda r: order.get(r["entry"]["display_name"], 9999))

    print(
        f"=== audit/history context: table={AUDIT_TABLE}, lookback={AUDIT_LOOKBACK_DAYS} days, "
        f"baseline={BASELINE_DAYS} days, report={DAYS} days ===",
        file=sys.stderr,
    )
    audit_context = load_audit_context(entries)
    apply_audit_and_reporting_window(results, audit_context)
    enrich_results(results)

    for res in results:
        audit = res.get("audit_context") or {}
        if audit.get("history_today"):
            print(
                f"[history-today] {res['entry']['display_name']} snapshot={_today_iso()} "
                f"workflow={','.join(audit.get('history_today_workflows') or audit.get('history_workflows') or [])}",
                file=sys.stderr,
            )
        elif audit.get("excluded_history_dates"):
            print(
                f"[history-excluded] {res['entry']['display_name']} baseline excludes="
                f"{','.join(audit.get('excluded_history_dates') or [])}",
                file=sys.stderr,
            )

    wall_clock_elapsed = time.time() - t0
    aggregate_validation_s = _aggregate_validation_seconds(results)

    # Detailed report attachment.
    detail_html = render_detail_report(results, wall_clock_elapsed)
    Path(DETAIL_HTML).write_text(detail_html, encoding="utf-8")
    print(f"=== detail report: {DETAIL_HTML} ({len(detail_html)} chars) ===", file=sys.stderr)

    # Compact Outlook-safe body to stdout.
    detail_filename = Path(DETAIL_HTML).name
    sys.stdout.write(render_email_report(results, wall_clock_elapsed, detail_filename))

    ok_n = sum(1 for r in results if r["ok"])
    print(
        f"=== aggregate validation time: {aggregate_validation_s / 60.0:.1f} min "
        f"({aggregate_validation_s:.1f}s across {total_n} objects) · "
        f"wall clock: {wall_clock_elapsed / 60.0:.1f} min "
        f"({wall_clock_elapsed:.1f}s) · {ok_n} ok, {total_n - ok_n} failed ===",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
