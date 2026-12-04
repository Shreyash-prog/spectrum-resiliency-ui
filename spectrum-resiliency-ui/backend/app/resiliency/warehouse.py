"""
Operational evidence source.

DEMO (SO_DEMO=1 / COX_EH_DEMO=1): a DuckDB file of SYNTHETIC, clearly-labelled BI operations data
(load-run audit, inbound feed arrivals, S3 deliveries, DQ error counts, rejected-row samples and one
row-level target table) generated for ~120 days around a fixed DEMO CLOCK. Every API response that
draws on it carries ``source: "DEMO warehouse (synthetic)"``.

LIVE: ``OracleExecutor`` runs the same read-only SQL through the Studio's per-environment Oracle pools
(``app.database.get_connection``) with ``SET TRANSACTION READ ONLY`` and a call timeout. The audit
table names are configured in config/data_products.yaml -> evidence_tables (defaults below match the
demo layout); mapping them to the real CHARTER audit views is a configuration step, not code.

Writes to the demo warehouse happen ONLY in ``DemoSimulator`` (recovery simulation), never on the
query path: queries use a ``read_only=True`` DuckDB connection.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import random
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import duckdb
import sqlglot
import yaml

log = logging.getLogger("so.warehouse")
_LOCK = threading.RLock()
_CATALOG: Optional[Dict[str, Any]] = None
HISTORY_DAYS = 120
OPS_TZ = ZoneInfo("America/New_York")


def is_demo() -> bool:
    return os.environ.get("SO_DEMO", os.environ.get("COX_EH_DEMO", "")) == "1"


# ------------------------------------------------------------------ catalog

def yaml_catalog() -> Dict[str, Any]:
    """The catalog file (config/data_products.yaml). DEMO uses it as-is; REAL mode keeps only its runbooks."""
    global _CATALOG
    if _CATALOG is None:
        from ..config import CONFIG_DIR
        path = Path(os.environ.get("SO_PRODUCTS_FILE") or Path(CONFIG_DIR) / "data_products.yaml")
        _CATALOG = yaml.safe_load(path.read_text()) or {}
    return _CATALOG


def catalog() -> Dict[str, Any]:
    """REAL mode (LIVE, catalog file still the sample, or SO_REAL_MODE=1): products built from the EH framework's
    INFA_PROCESS_METADATA_CFG for the request's environment. Otherwise the yaml file."""
    from . import eh_real
    if eh_real.enabled():
        return eh_real.catalog()
    return yaml_catalog()


def products() -> List[Dict[str, Any]]:
    return list(catalog().get("products", []))


def frameworks(prods: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Dict[str, Any]]:
    """Which framework runs each product: "EH" (the table load framework), "Ora2S3" (the export to S3 framework), or "EH + Ora2S3" when
    one pipeline does both: an export whose source is a table that an EH load writes (the same job name, or the load's target table).
    Returns {product id: {"framework": label, "partner": id of the other half or None}}."""
    prods = list(prods if prods is not None else products())
    tables = [p for p in prods if p.get("kind", "table") != "export"]
    by_target = {str(p.get("target") or "").upper(): p for p in tables if p.get("target")}
    by_id = {p["id"]: p for p in tables}
    out: Dict[str, Dict[str, Any]] = {p["id"]: {"framework": "EH" if p.get("kind", "table") != "export" else "Ora2S3", "partner": None} for p in prods}
    for e in prods:
        if e.get("kind") != "export":
            continue
        src = (e.get("upstream") or [None])[0]
        mate = by_id.get(src) if src else None
        mate = mate or (by_target.get(str(src).upper()) if src else None)
        if not mate and e["id"].endswith("-S3"):
            mate = by_id.get(e["id"][:-3])
        if mate:
            out[e["id"]] = {"framework": "EH + Ora2S3", "partner": mate["id"]}
            out[mate["id"]] = {"framework": "EH + Ora2S3", "partner": e["id"]}
    return out


def product(pid: str) -> Optional[Dict[str, Any]]:
    return next((p for p in products() if p["id"] == pid), None)


# ------------------------------------------------------------------ clock

_CLOCK_OVERRIDE: Optional[dt.datetime] = None
_STARTED = time.time()


def demo_clock() -> dt.datetime:
    """The demo runs at a fixed time of day (10:45 New York, today) so every scenario is reproducible
    whatever time the demo is opened (it then advances in real time). LIVE mode uses the real clock. Always tz-aware UTC."""
    if _CLOCK_OVERRIDE is not None:
        return _CLOCK_OVERRIDE
    if not is_demo():
        return dt.datetime.now(dt.timezone.utc)
    hhmm = os.environ.get("SO_DEMO_CLOCK", "10:45")
    h, m = (int(x) for x in hhmm.split(":"))
    today = dt.datetime.now(OPS_TZ).date()
    while today.weekday() >= 5:        # weekday feeds have nothing due on a weekend: the demo's "today" is the last working day, so every scenario is there to see
        today -= dt.timedelta(days=1)
    anchor = dt.datetime.combine(today, dt.time(h, m), OPS_TZ).astimezone(dt.timezone.utc)
    return anchor + dt.timedelta(seconds=time.time() - _STARTED)   # the demo clock ticks in real time


def set_clock(v: Optional[dt.datetime]) -> None:
    global _CLOCK_OVERRIDE
    _CLOCK_OVERRIDE = v


def now() -> dt.datetime:
    return demo_clock()


# ------------------------------------------------------------------ executors

class DemoExecutor:
    label = "DEMO warehouse (synthetic)"

    def __init__(self, path: Path, connection: Optional[str] = None) -> None:
        self.path = path
        if connection:
            self.label = f"DEMO warehouse (synthetic) · {connection}"

    def query(self, sql: str, params: Optional[list] = None, timeout_sec: int = 30) -> Tuple[List[str], List[list]]:
        duck_sql = to_duckdb(sql)
        with _LOCK:
            con = duckdb.connect(str(self.path), read_only=True)
            timer = threading.Timer(timeout_sec, con.interrupt)
            timer.start()
            try:
                cur = con.execute(duck_sql, params or [])
                cols = [d[0].upper() for d in cur.description]
                data = [list(r) for r in cur.fetchall()]
            finally:
                timer.cancel()
                con.close()
        return cols, data


def oracle_binds(sql: str) -> str:
    """'?' markers -> Oracle :1, :2 ... (markers inside quoted literals are left alone)."""
    out, n, quote = [], 0, False
    for ch in sql:
        if ch == "'":
            quote = not quote
        if ch == "?" and not quote:
            n += 1; out.append(f":{n}")
        else:
            out.append(ch)
    return "".join(out)


class EvidenceUnavailable(RuntimeError):
    """The evidence views (ETL_AUDIT.*) are missing or unreadable on this warehouse. Carries a user-safe message."""


EVIDENCE_TABLES = ("LOAD_RUN_AUDIT", "FEED_ARRIVAL", "S3_DELIVERY", "DQ_ERROR_DAILY", "DQ_REJECT_SAMPLE")


def evidence_schema() -> str:
    """Where the evidence views live on the real warehouse. Default ETL_AUDIT; set SO_EVIDENCE_SCHEMA when a DBA
    created them under another schema (e.g. CHARTER): every evidence query is rewritten to that schema."""
    return (os.environ.get("SO_EVIDENCE_SCHEMA") or "ETL_AUDIT").strip().upper().rstrip(".")


def evidence_sql(sql: str) -> str:
    sch = evidence_schema()
    return sql if sch == "ETL_AUDIT" else sql.replace("ETL_AUDIT.", sch + ".")


def evidence_hint() -> str:
    sch = evidence_schema()
    return (f"The Analyst's evidence views are not available on this warehouse: {sch}.{', '.join(EVIDENCE_TABLES)}. "
            "A DBA creates them as read-only views over the real audit and DQ tables (docs/DEPLOYMENT_RHEL.md, 'Map the evidence queries'); "
            "if they exist under another schema, set SO_EVIDENCE_SCHEMA in backend/.env.")


class OracleExecutor:
    """LIVE path. Never used in demo. Read-only transaction + call timeout on the Studio's pools."""
    label = "Oracle (live)"

    def __init__(self, env: str, connection: Optional[str] = None) -> None:
        self.env = env
        self.connection = connection
        self.label = f"Oracle (live) · {connection}" if connection else "Oracle (live)"

    def query(self, sql: str, params: Optional[list] = None, timeout_sec: int = 30) -> Tuple[List[str], List[list]]:
        from ..database import get_connection
        from ..services.sql_safety import clear_call_timeout, set_call_timeout
        with get_connection(self.env, self.connection) as conn:
            set_call_timeout(conn, timeout_sec * 1000)
            try:
                cur = conn.cursor()
                cur.execute("SET TRANSACTION READ ONLY")
                # fewer round trips: rows come back in big batches, and a CLOB (the config JSON) arrives as text with its row instead of as a
                # locator read one at a time (one network trip per row: with thousands of configs that alone took many seconds)
                try:
                    import oracledb

                    def _clob_as_text(cursor, metadata):
                        if metadata.type_code is oracledb.DB_TYPE_CLOB:
                            return cursor.var(oracledb.DB_TYPE_LONG, arraysize=cursor.arraysize)
                        return None
                    cur.outputtypehandler = _clob_as_text
                    cur.arraysize = 1000
                    cur.prefetchrows = 1001
                except Exception:  # noqa: BLE001 - another driver: leave the defaults
                    pass
                from . import eh_real
                real = eh_real.enabled() and "ETL_AUDIT." in sql.upper()
                sql = eh_real.rewrite(sql, self.env, self.connection) if real else evidence_sql(sql)
                try:
                    cur.execute(oracle_binds(sql) if params else sql, params or [])
                except Exception as exc:  # noqa: BLE001
                    text = str(exc)
                    code = re.search(r"ORA-00942|ORA-01031|ORA-00980", text)                  # view missing / no privilege / synonym
                    if code and real:
                        raise EvidenceUnavailable(eh_real.hint(self.env, self.connection) + " (" + code.group(0) + ")") from exc
                    if code and ("ETL_AUDIT." in sql.upper() or evidence_schema() + "." in sql.upper()):
                        raise EvidenceUnavailable(evidence_hint() + " (" + code.group(0) + ")") from exc
                    raise
                cols = [d[0].upper() for d in cur.description]
                data = [list(r) for r in cur.fetchall()]
                conn.rollback()
            finally:
                clear_call_timeout(conn)
        return cols, data


def executor_for(env: str, connection: Optional[str] = None):
    """`connection` must already be validated against the onboarded list (guarded_sql.resolve_connection)."""
    if is_demo():
        return DemoExecutor(demo_path(), connection)
    return OracleExecutor(env, connection)


def to_duckdb(oracle_sql: str) -> str:
    """DEMO executor only: Oracle SQL -> DuckDB. sqlglot covers most of it; Oracle date arithmetic
    (SYSDATE - 3, TRUNC(d) + 1, TRUNC(d, 'DD')) is rewritten to intervals / DuckDB date parts here."""
    from sqlglot import exp
    oracle_sql = re.sub(r"\bFROM\s+DUAL\b", "", oracle_sql, flags=re.I)        # Oracle's one-row table; DuckDB needs no FROM
    oracle_sql = re.sub(r"'(?:[^']|'')*'|@\s*[A-Za-z][A-Za-z0-9_$#.]*", lambda m: m.group(0) if m.group(0).startswith("'") else "", oracle_sql)   # the demo has one database: SCHEMA.TABLE@LINK reads SCHEMA.TABLE
    tree = sqlglot.parse_one(oracle_sql, read="oracle")
    datey = (exp.CurrentTimestamp, exp.CurrentDate, exp.DateTrunc, exp.TimestampTrunc, exp.Date)

    def fix(node):
        if isinstance(node, (exp.DateTrunc, exp.TimestampTrunc)):
            u = node.args.get("unit")
            if isinstance(u, (exp.Literal, exp.Var)) and str(u.name).upper() in ("DD", "DDD", "J"):
                node.set("unit", exp.Literal.string("day"))
            elif isinstance(u, (exp.Literal, exp.Var)) and str(u.name).upper() in ("MM", "MON", "MONTH"):
                node.set("unit", exp.Literal.string("month"))
        if isinstance(node, (exp.Sub, exp.Add)) and isinstance(node.expression, exp.Literal) and node.expression.is_number:
            left = node.this
            if isinstance(left, datey) or (isinstance(left, exp.Cast) and left.to.this in (exp.DataType.Type.DATE, exp.DataType.Type.TIMESTAMP)) \
                    or (isinstance(left, exp.Column) and re.search(r"(_DT|_DTTM|_DATE|_UTC)$", left.name.upper())):
                node.set("expression", exp.Interval(this=exp.Literal.string(node.expression.name), unit=exp.Var(this="DAY")))
        if isinstance(node, exp.CurrentTimestamp):
            return exp.Cast(this=node.copy(), to=exp.DataType.build("TIMESTAMP"))
        return node
    tree = tree.transform(fix)
    return tree.sql(dialect="duckdb")


_SECRETISH = re.compile(r"(password\s*=\s*\S+|[\w.-]+:\d{2,5}/[\w.$-]+|\(DESCRIPTION=.*?\)\)\)|user\s*=\s*\S+)", re.I)


def safe_error(exc: Exception) -> str:
    """User-safe error text: keep the ORA code and a short message, never DSNs / users / passwords."""
    text = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    text = _SECRETISH.sub("[redacted]", text)
    m = re.search(r"(ORA-\d{5})", text)
    if m:
        return f"Database error {m.group(1)} (details in the server log)"
    if "interrupt" in text.lower():
        return "Query exceeded the time limit and was cancelled"
    return text[:240]


# ------------------------------------------------------------------ demo data

def demo_path() -> Path:
    from ..platform.store import data_dir
    d = data_dir() / "demo"
    d.mkdir(parents=True, exist_ok=True)
    return d / "warehouse.duckdb"


def _local(d: dt.date, hhmm: str, tz: str, add_min: float = 0) -> dt.datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    loc = dt.datetime.combine(d, dt.time(h, m), ZoneInfo(tz)) + dt.timedelta(minutes=add_min)
    return loc.astimezone(dt.timezone.utc).replace(tzinfo=None)   # stored as naive UTC


BASE = {  # avg rows, avg minutes, reject rate, weekend factor
    "labor-snapshot": (182_000, 14, 0.0014, 0.55), "customer-accounts": (1_240_000, 41, 0.0015, 0.8),
    "contact-dictionary": (64_000, 6, 0.0006, 0.45), "sv-bulk-dashboard": (23_500, 3, 0.0, 0.95),
    "work-order-fact": (410_000, 22, 0.0002, 0.6), "work-order-staging": (415_000, 9, 0.0, 0.6),
    "billing-revenue": (2_650_000, 55, 0.0004, 0.7), "mobile-activations": (38_000, 4, 0.001, 0.75),
    "video-viewership": (5_400_000, 38, 0.0, 1.1), "network-usage": (920_000, 18, 0.0, 1.0),
    "subscriber-monthly": (31_200_000, 140, 0.0, 1.0),
}
ERR_CODES = {
    "customer-accounts": [("NN_ACCOUNT_NBR", .38), ("DUP_ACCOUNT_NBR", .27), ("DV_ACCOUNT_STATUS_CD", .21), ("NN_BILLING_SYSTEM_CD", .14)],
    "labor-snapshot": [("NN_SITE_KEY", .46), ("DUP_SNAPSHOTDT_EMPKEY", .31), ("NN_EMP_KEY", .13), ("DV_EMP_STATUS_CD", .10)],
    "contact-dictionary": [("NN_CONTACT_ID", .55), ("DV_LANGUAGE_CD", .45)],
    "work-order-fact": [("NN_WORK_ORDER_NBR", .6), ("DUP_WORK_ORDER_NBR", .4)],
    "billing-revenue": [("NN_ACCOUNT_KEY", .7), ("DV_REVENUE_TYPE_CD", .3)],
    "mobile-activations": [("NN_DEVICE_ID", .5), ("DV_PLAN_CD", .5)],
}


def is_scheduled(p: Dict[str, Any], d: dt.date) -> bool:
    cal = (p.get("schedule") or {}).get("calendar", "daily")
    if cal == "weekdays":
        return d.weekday() < 5
    if cal == "month_end":
        return (d + dt.timedelta(days=1)).month != d.month
    if cal == "business_days":
        return d.weekday() < 5 and not us_holiday(d)
    return True


def us_holiday(d: dt.date) -> Optional[str]:
    from daa.anomaly import _us_holiday   # reuse DAA's calendar
    return _us_holiday(d)


def expected_zero(p: Dict[str, Any], d: dt.date) -> bool:
    days = [x.lower()[:3] for x in (p.get("expect_zero_on") or [])]
    return d.strftime("%a").lower()[:3] in days


DDL = """
CREATE SCHEMA IF NOT EXISTS ETL_AUDIT; CREATE SCHEMA IF NOT EXISTS CHARTER; CREATE SCHEMA IF NOT EXISTS DODS;
CREATE OR REPLACE TABLE ETL_AUDIT.LOAD_RUN_AUDIT (RUN_ID VARCHAR, PRODUCT_ID VARCHAR, WORKFLOW_NM VARCHAR, JOB_NM VARCHAR,
  TARGET_TABLE VARCHAR, BUSINESS_DT DATE, START_DTTM_UTC TIMESTAMP, END_DTTM_UTC TIMESTAMP, RUN_STATUS VARCHAR,
  SRC_ROW_CNT BIGINT, TGT_ROW_CNT BIGINT, REJECT_ROW_CNT BIGINT, LOAD_TYPE VARCHAR, ERROR_MSG VARCHAR, IS_RERUN VARCHAR);
CREATE OR REPLACE TABLE ETL_AUDIT.FEED_ARRIVAL (FEED_ID VARCHAR, FILE_NM VARCHAR, BUSINESS_DT DATE, ARRIVED_DTTM_UTC TIMESTAMP,
  FILE_BYTES BIGINT, ROW_CNT_EXCL_HEADER BIGINT, HEADER_ROWS INTEGER, STATUS VARCHAR);
CREATE OR REPLACE TABLE ETL_AUDIT.S3_DELIVERY (PRODUCT_ID VARCHAR, BUCKET VARCHAR, OBJECT_KEY VARCHAR, BUSINESS_DT DATE,
  PART_NO INTEGER, IS_DONE_FILE VARCHAR, DELIVERED_DTTM_UTC TIMESTAMP, ROW_CNT_EXCL_HEADER BIGINT, BYTES BIGINT);
CREATE OR REPLACE TABLE ETL_AUDIT.DQ_ERROR_DAILY (PRODUCT_ID VARCHAR, TARGET_TABLE VARCHAR, BUSINESS_DT DATE, ERROR_CD VARCHAR, ERR_CNT BIGINT);
CREATE OR REPLACE TABLE ETL_AUDIT.DQ_REJECT_SAMPLE (PRODUCT_ID VARCHAR, TARGET_TABLE VARCHAR, BUSINESS_DT DATE, ERROR_CD VARCHAR,
  ROW_KEY VARCHAR, COLUMN_NM VARCHAR, BAD_VALUE VARCHAR, SOURCE_SYSTEM VARCHAR, ERR_MSG VARCHAR);
CREATE OR REPLACE TABLE CHARTER.CONTACT_DICTIONARY (CONTACT_ID BIGINT, ACCOUNT_NBR VARCHAR, CONTACT_TYPE_CD VARCHAR,
  LANGUAGE_CD VARCHAR, INSERT_DT DATE);
"""


def build_demo(force: bool = False) -> Path:
    """(Re)generate the synthetic warehouse. Deterministic for a given demo date."""
    path = demo_path()
    with _LOCK:
        if path.exists() and not force:
            con = duckdb.connect(str(path), read_only=True)
            try:
                meta = con.execute("SELECT v FROM ETL_AUDIT.DEMO_META WHERE k = 'clock_date'").fetchone()
            except duckdb.Error:
                meta = None
            con.close()
            if meta and meta[0] == now().astimezone(OPS_TZ).date().isoformat():
                con = duckdb.connect(str(path), read_only=True)
                try:
                    con.execute("SELECT 1 FROM INFAREP.OPB_SUBJECT LIMIT 1")
                    has_repo = True
                except duckdb.Error:
                    has_repo = False                          # a file from before the synthetic ETL repository: add it in place
                con.close()
                if not has_repo:
                    con = duckdb.connect(str(path))
                    try:
                        from ..demo import infa_repo
                        infa_repo.build(con)
                    finally:
                        con.close()
                return path
        if path.exists():
            path.unlink()
        con = duckdb.connect(str(path))
        try:
            con.execute(DDL)
            _generate(con)
            from ..demo import infa_repo
            infa_repo.build(con)                              # SYNTHETIC PowerCenter repository (schema INFAREP) for ETL lineage
            con.execute("CREATE OR REPLACE TABLE ETL_AUDIT.DEMO_META (k VARCHAR, v VARCHAR)")
            con.execute("INSERT INTO ETL_AUDIT.DEMO_META VALUES ('clock_date', ?), ('generated', ?), ('label', 'SYNTHETIC DEMO DATA')",
                        [now().astimezone(OPS_TZ).date().isoformat(), dt.datetime.utcnow().isoformat()])
        finally:
            con.close()
    log.warning("DEMO warehouse generated at %s (synthetic data)", path)
    return path


def _generate(con) -> None:
    clock = now()
    today = clock.astimezone(OPS_TZ).date()
    audit, feeds, s3, dqd, rej = [], [], [], [], []
    run_seq = [100000]

    def rid() -> str:
        run_seq[0] += 1
        return f"R{run_seq[0]}"

    for p in products():
        pid = p["id"]
        s = p["schedule"]
        rng = random.Random(f"so-{pid}")
        if p.get("kind") == "export":
            continue
        base, mins, rej_rate, wkend = BASE.get(pid, (100_000, 10, 0.0, 1.0))
        for back in range(HISTORY_DAYS, -1, -1):
            d = today - dt.timedelta(days=back)
            if not is_scheduled(p, d):
                continue
            if back == 0:
                continue   # today handled by scenarios below
            f = (wkend if d.weekday() >= 5 else 1.0) * rng.uniform(0.92, 1.08) * (1 + 0.0002 * (HISTORY_DAYS - back))
            rows = 0 if expected_zero(p, d) else int(base * f)
            start = _local(d, s["window_open"], s["tz"], rng.uniform(5, 35))
            dur = mins * rng.uniform(0.8, 1.3)
            if pid == "video-viewership" and back == 1:         # yesterday: late (recovered incident)
                start = _local(d, s["window_open"], s["tz"], 210)
            rejects = int(rows * rej_rate * rng.uniform(0.7, 1.3))
            audit.append((rid(), pid, (p.get("eh_config") or {}).get("workflow", f"WF_{pid.upper()}"), (p.get("eh_config") or {}).get("job", f"JOB_{pid.upper()}"),
                          p["target"], d, start, start + dt.timedelta(minutes=dur), "SUCCEEDED", rows + rejects, rows, rejects, p.get("load_type", "APPEND"), None, "N"))
            if rng.random() < 0.02 and back > 3:                    # occasional historic failure + rerun
                audit[-1] = audit[-1][:8] + ("FAILED", rows + rejects, 0, 0, p.get("load_type", "APPEND"), "ORA-00054: resource busy", "N")
                rs = start + dt.timedelta(minutes=dur + 20)
                audit.append((rid(), pid, audit[-1][2], audit[-1][3], p["target"], d, rs, rs + dt.timedelta(minutes=dur), "SUCCEEDED", rows + rejects, rows, rejects, p.get("load_type", "APPEND"), None, "Y"))
            for code, share in ERR_CODES.get(pid, []):
                if rejects:
                    dqd.append((pid, p["target"], d, code, int(rejects * share)))
        # inbound feeds for the feed-backed products
        for up in p.get("upstream") or []:
            if not up.startswith("feed-"):
                continue
            for back in range(HISTORY_DAYS, 0, -1):
                d = today - dt.timedelta(days=back)
                f = (wkend if d.weekday() >= 5 else 1.0) * rng.uniform(0.92, 1.08)
                n = 0 if expected_zero(p, d) else int(base * f)
                feeds.append((up, f"{up.replace('feed-', '')}_{d:%Y%m%d}.dat", d, _local(d, s["window_open"], s["tz"], -40 + rng.uniform(-10, 10)), n * 180 + 120, n, 1, "RECEIVED"))

    # ---------- TODAY: the scenarios (relative to the demo clock) ----------
    def P(pid):
        return product(pid)

    def add_run(pid, start_off, dur, status, rows, rejects=0, err=None, src=None):
        p = P(pid)
        s = p["schedule"]
        st = _local(today, s["window_open"], s["tz"], start_off)
        en = st + dt.timedelta(minutes=dur) if status != "RUNNING" else None
        audit.append((rid(), pid, (p.get("eh_config") or {}).get("workflow", f"WF_{pid.upper()}"), (p.get("eh_config") or {}).get("job", f"JOB_{pid.upper()}"),
                      p["target"], today, st, en, status, rows + rejects if src is None else src, rows, rejects, p.get("load_type", "APPEND"), err, "N"))
        if rejects and pid != "customer-accounts":
            for code, share in ERR_CODES.get(pid, []):
                dqd.append((pid, p["target"], today, code, int(rejects * share)))
        return st

    # 1. healthy portfolio
    add_run("labor-snapshot", 18, 13, "SUCCEEDED", 184_120, 241)
    add_run("sv-bulk-dashboard", 12, 3, "SUCCEEDED", 23_870)
    add_run("video-viewership", 15, 36, "SUCCEEDED", 5_612_400)
    add_run("work-order-staging", 65, 4, "FAILED", 0, 0,
            "ORA-01652: unable to extend temp segment by 128 in tablespace TEMP", src=0)
    # 2. missing daily load / SLO miss: WORK_ORDER_FACT never started (upstream staging failed)
    # 3. zero volume: CONTACT_DICTIONARY completed with 0 rows; upstream CDC file was header-only
    add_run("contact-dictionary", 72, 2, "SUCCEEDED", 0, 0, src=0)
    feeds.append(("feed-contact-cdc", f"contact_cdc_{today:%Y%m%d}.dat", today, _local(today, "03:00", "America/New_York", 41), 118, 0, 1, "RECEIVED"))
    feeds.append(("feed-workday-hcm", f"workday_hcm_{today:%Y%m%d}.dat", today, _local(today, "04:00", "America/New_York", -38), 184_400 * 180, 184_361, 1, "RECEIVED"))
    feeds.append(("feed-billing-csg", f"billing_csg_{today:%Y%m%d}.dat", today, _local(today, "02:00", "America/New_York", -35), 1_262_000 * 180, 1_262_044, 1, "RECEIVED"))
    feeds.append(("feed-field-dispatch", f"field_dispatch_{today:%Y%m%d}.dat", today, _local(today, "03:00", "America/Chicago", -30), 418_000 * 180, 418_211, 1, "RECEIVED"))
    # 4. DQ rejection spike on CUSTOMER ACCOUNTS
    rows, rejects = 1_251_300, 11_870
    add_run("customer-accounts", 22, 44, "SUCCEEDED", rows, rejects)
    for code, n in (("NN_BILLING_SYSTEM_CD", 9_640), ("NN_ACCOUNT_NBR", 820), ("DUP_ACCOUNT_NBR", 760), ("DV_ACCOUNT_STATUS_CD", 650)):
        dqd.append(("customer-accounts", "CHARTER.ACCOUNT", today, code, n))
    r = random.Random("rej")
    for i in range(60):
        code = "NN_BILLING_SYSTEM_CD" if i < 48 else r.choice(["NN_ACCOUNT_NBR", "DUP_ACCOUNT_NBR", "DV_ACCOUNT_STATUS_CD"])
        col = {"NN_BILLING_SYSTEM_CD": "BILLING_SYSTEM_CD", "NN_ACCOUNT_NBR": "ACCOUNT_NBR", "DUP_ACCOUNT_NBR": "ACCOUNT_NBR", "DV_ACCOUNT_STATUS_CD": "ACCOUNT_STATUS_CD"}[code]
        bad = None if code.startswith("NN_") else (f"8{r.randint(10**9, 10**10)}" if code.startswith("DUP") else r.choice(["Z", "99", "--"]))
        srcsys = "CSG-EAST-2" if code == "NN_BILLING_SYSTEM_CD" else r.choice(["CSG-EAST-1", "CSG-WEST", "ICOMS"])
        rej.append(("customer-accounts", "CHARTER.ACCOUNT", today, code, f"ACCT-{r.randint(10**7, 10**8)}", col, bad, srcsys,
                    {"NN": "Mandatory column is null", "DU": "Duplicate business key", "DV": "Value not in domain"}[code[:2]]))
    # 5. Oracle-to-S3 export: 7 of 8 parts, no done file
    lab = P("labor-extract-s3")
    for part in range(1, 8):
        s3.append(("labor-extract-s3", "ct-prod-workforce", f"labor_snapshot_int/{today:%Y%m%d}/part-{part:04d}.txt.gz.gpg", today, part, "N",
                   _local(today, "06:00", lab["schedule"]["tz"], 14 + part), 22_773 if part < 7 else 19_999, 1_900_000))
    #    Partner outbound (downstream of CONTACT_DICTIONARY): delivered on time but EMPTY (header-only parts)
    for part in (1, 2):
        s3.append(("partner-outbound", "ct-partner-out", f"contact_feed/{today:%Y%m%d}/part-{part:04d}.csv", today, part, "N",
                   _local(today, "06:00", "America/New_York", 9 + part), 0, 96))
    s3.append(("partner-outbound", "ct-partner-out", f"contact_feed/{today:%Y%m%d}/_DONE", today, 0, "Y", _local(today, "06:00", "America/New_York", 12), 0, 0))
    #    history for exports (healthy)
    for back in range(1, 45):
        d = today - dt.timedelta(days=back)
        for part in range(1, 9):
            s3.append(("labor-extract-s3", "ct-prod-workforce", f"labor_snapshot_int/{d:%Y%m%d}/part-{part:04d}.txt.gz.gpg", d, part, "N", _local(d, "06:00", "America/New_York", 12 + part), 22_700, 1_900_000))
        s3.append(("labor-extract-s3", "ct-prod-workforce", f"labor_snapshot_int/{d:%Y%m%d}/_DONE", d, 0, "Y", _local(d, "06:00", "America/New_York", 22), 0, 0))
        n = 0 if d.weekday() == 6 else 31_000
        for part in (1, 2):
            s3.append(("partner-outbound", "ct-partner-out", f"contact_feed/{d:%Y%m%d}/part-{part:04d}.csv", d, part, "N", _local(d, "06:00", "America/New_York", 10 + part), n, n * 90 + 96))
        s3.append(("partner-outbound", "ct-partner-out", f"contact_feed/{d:%Y%m%d}/_DONE", d, 0, "Y", _local(d, "06:00", "America/New_York", 13), 0, 0))
    # 6. in progress: billing revenue started at 10:02 NY
    add_run("billing-revenue", 32, 0, "RUNNING", 1_410_000)
    # mobile activations: window opens 12:00 PT -> NOT STARTED (normal); network usage: suppressed, no run

    con.executemany("INSERT INTO ETL_AUDIT.LOAD_RUN_AUDIT VALUES (" + ",".join("?" * 15) + ")", audit)
    con.executemany("INSERT INTO ETL_AUDIT.FEED_ARRIVAL VALUES (" + ",".join("?" * 8) + ")", feeds)
    con.executemany("INSERT INTO ETL_AUDIT.S3_DELIVERY VALUES (" + ",".join("?" * 9) + ")", s3)
    con.executemany("INSERT INTO ETL_AUDIT.DQ_ERROR_DAILY VALUES (?,?,?,?,?)", dqd)
    con.executemany("INSERT INTO ETL_AUDIT.DQ_REJECT_SAMPLE VALUES (?,?,?,?,?,?,?,?,?)", rej)
    # row-level target table for CONTACT_DICTIONARY: last 21 days, counts EQUAL the audit TGT_ROW_CNT (reconcilable)
    for (_rid, pid, _w, _j, _t, d, _s, _e, st, _src, tgt, *_rest) in audit:
        if pid == "contact-dictionary" and st == "SUCCEEDED" and (today - d).days <= 21 and tgt:
            con.execute("INSERT INTO CHARTER.CONTACT_DICTIONARY SELECT 9000000 + i, 'ACCT-' || (10000000 + (i * 7919) % 90000000), "
                        "CASE i % 3 WHEN 0 THEN 'EMAIL' WHEN 1 THEN 'PHONE' ELSE 'SMS' END, CASE i % 9 WHEN 0 THEN 'ES' ELSE 'EN' END, ?::DATE "
                        "FROM range(?) t(i)", [d, tgt])


class DemoSimulator:
    """The ONLY writer of the demo warehouse: simulates a source re-send and an approved re-run."""

    @staticmethod
    def write(statements: List[Tuple[str, list]]) -> None:
        with _LOCK:
            con = duckdb.connect(str(demo_path()))
            try:
                for sql, params in statements:
                    con.execute(sql, params)
            finally:
                con.close()
