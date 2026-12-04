"""
REAL mode: Spectrum over the EH framework's own tables, with no DDL and no DBA step.

The sample catalog (config/data_products.yaml, demo_catalog: true) and the five ETL_AUDIT evidence views describe a
warehouse nobody has. The real warehouse already holds everything Spectrum needs:

  {schema}.INFA_PROCESS_METADATA_CFG   one row per EH pipeline (workflow / mapping / job, SUBJECT_AREA, IS_ACTIVE,
                                       START_TIME / END_TIME, CONFIG_JSON with load, source, target and error table)
  {schema}.INFA_PROCESS_EXEC_AUDIT     one row per run stage (RUN_ID, START/END_DTTM, STATUS, STAGE, TARGETNAME,
                                       TARGET_COUNT, REJECT_COUNT, ERROR_MSG, CREATED/UPDATED_DTTM)
  ERR_<TABLE>                          the rejected rows of each pipeline (date and error-code columns vary)

So in REAL mode:
  * the data-product catalog is BUILT from the active configs (one product per JOB_NM; S3 mappings become exports),
    refreshed every few minutes, per environment and connection;
  * every evidence query the engine writes against ETL_AUDIT.<VIEW> is rewritten, inside the executor, to an inline
    view over those tables (plain Oracle SQL, read-only, no objects created). The engine, the pages and the Analyst's
    playbooks do not change.
  * when something is missing (the audit table is not readable, an error table has no date column) the page says so
    (EvidenceUnavailable) instead of failing.

{schema} is the metadata connection's metadata_table.schema in config/databases.yaml (the same lookup the Studio uses),
default CHARTER. SO_REAL_MODE=1 forces REAL mode, 0 disables it; the default (auto) turns it on in LIVE whenever the
catalog file is still the shipped sample.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("so.real")
_LOCK = threading.RLock()
_CACHE: Dict[Tuple[str, Any], Tuple[float, Any]] = {}
TTL_SEC = int(os.environ.get("SO_REAL_TTL_SEC", "300"))
HISTORY_DAYS = 120
MAX_ERROR_TABLES = int(os.environ.get("SO_REAL_MAX_ERROR_TABLES", "60"))
_IDENT = re.compile(r"^[A-Z][A-Z0-9_$#]{0,127}$")
_HHMM = re.compile(r"^\s*(\d{1,2})[:.](\d{2})")
_DATE_COLS = ("LOAD_DATE", "LOAD_DT", "ERR_CREATED_DTTM", "ERROR_DTTM", "ERR_DT", "CREATED_DTTM", "CREATE_DTTM", "CREATED_DT", "INSERT_DT", "INSERT_DTTM",
              "ETL_LOAD_DT", "ETL_LOAD_DTTM", "LOAD_DTTM", "PROCESS_DT", "RUN_DT", "BUSINESS_DT", "SNAPSHOT_DT", "UPDATED_DTTM", "LAST_UPD_DTTM")
_CODE_COLS = ("ERROR_CODE", "ERR_CODE", "ERROR_CD", "ERR_CD", "RULE_NAME", "RULE_NM", "DQ_RULE", "DQ_RULE_NM", "ERROR_TYPE", "ERR_TYPE", "REJECT_REASON", "ERROR_DESC", "ERR_DESC")
_MSG_COLS = ("ERROR_DESC", "ERR_DESC", "ERROR_MSG", "ERR_MSG", "ERROR_MESSAGE", "ERROR_TEXT", "REJECT_REASON", "ERROR_REASON")
_SRC_COLS = ("SOURCE_SYSTEM", "SRC_SYSTEM", "SOURCE_SYS", "SRC_SYS_CD", "SOURCE_NM")
_KEYWORDS = {"WHERE", "ORDER", "GROUP", "FETCH", "ON", "JOIN", "LEFT", "INNER", "UNION", "HAVING", "SET", "VALUES", "AND", "OR", "LIMIT", "CROSS", "RIGHT", "FULL", "USING", "WITH", "SELECT", "FROM"}


# ------------------------------------------------------------------ mode

def mode() -> str:
    return (os.environ.get("SO_REAL_MODE") or "auto").strip().lower()


def enabled() -> bool:
    from . import warehouse as wh
    if wh.is_demo():
        return False
    m = mode()
    if m in ("0", "off", "no", "false"):
        return False
    if m in ("1", "on", "yes", "true"):
        return True
    try:
        return bool(wh.yaml_catalog().get("demo_catalog"))
    except Exception:  # noqa: BLE001
        return False


def current_env() -> str:
    try:
        from ..database import get_current_env
        return (get_current_env() or "DEV").upper()
    except Exception:  # noqa: BLE001
        return "DEV"


def audit_schema(env: Optional[str] = None, connection: Optional[str] = None) -> str:
    """Where the EH tables live: the metadata connection's metadata_table.schema (Studio lookup), default CHARTER."""
    forced = (os.environ.get("SO_EH_SCHEMA") or "").strip().upper()
    if forced and _IDENT.match(forced):
        return forced
    try:
        from ..database import metadata_table_for
        mt = metadata_table_for(env or current_env(), connection)
        s = str((mt or {}).get("schema") or "").upper()
        if _IDENT.match(s):
            return s
    except Exception:  # noqa: BLE001
        pass
    return "CHARTER"


def _cached(key: Tuple[str, Any], build, ttl: int = TTL_SEC):
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    val = build()
    with _LOCK:
        _CACHE[key] = (now, val)
    return val


def reset_cache() -> None:
    with _LOCK:
        _CACHE.clear()


def _executor(env: str, connection: Optional[str]):
    from . import warehouse as wh
    return wh.executor_for(env, connection)


def _lob(v: Any) -> Any:
    read = getattr(v, "read", None)
    return read() if callable(read) else v


# ------------------------------------------------------------------ catalog from INFA_PROCESS_METADATA_CFG

class _Failed:
    def __init__(self, msg: str) -> None:
        self.msg = msg


FAIL_TTL_SEC = int(os.environ.get("SO_REAL_FAIL_TTL_SEC", "45"))


def configs(env: Optional[str] = None, connection: Optional[str] = None) -> List[Dict[str, Any]]:
    """The active EH configs (fixed SQL, metadata connection). Cached TTL_SEC; a failure is remembered FAIL_TTL_SEC."""
    env = (env or current_env()).upper()
    with _LOCK:
        hit = _CACHE.get(("configs", env, connection))
    if hit and isinstance(hit[1], _Failed) and time.time() - hit[0] < TTL_SEC:
        raise RuntimeError(hit[1].msg)

    def build() -> List[Dict[str, Any]]:
        s = audit_schema(env, connection)
        sql = (f"SELECT WORKFLOW_NM, MAPPING_NM, JOB_NM, SUBJECT_AREA, START_TIME, END_TIME, CONFIG_JSON, LAST_UPD_DTTM "
               f"FROM {s}.INFA_PROCESS_METADATA_CFG WHERE UPPER(NVL(IS_ACTIVE, 'Y')) IN ('Y', '1', 'TRUE', 'ACTIVE') ORDER BY SUBJECT_AREA, JOB_NM, MAPPING_NM")
        cols, rows = _executor(env, connection).query(sql, timeout_sec=30)
        out = []
        for r in rows:
            rec = dict(zip(cols, [_lob(v) for v in r]))
            raw = rec.get("CONFIG_JSON")
            try:
                cfg = json.loads(raw) if isinstance(raw, (str, bytes)) and raw else {}
            except ValueError:
                cfg = {}
            rec["config"] = cfg if isinstance(cfg, dict) else {}
            out.append(rec)
        return out

    return _cached(("configs", env, connection), build)


def _hhmm(v: Any, default: str) -> str:
    m = _HHMM.match(str(v or ""))
    if not m:
        return default
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 23 or mi > 59:
        return default
    return f"{h:02d}:{mi:02d}"


def _name(job: str) -> str:
    n = re.sub(r"^(JOB|WF|M|MAP|WKF)_", "", str(job or "").strip(), flags=re.I)
    n = re.sub(r"_(EH|S3|INC|INCR|FULL|DLY|DAILY)$", "", n, flags=re.I)
    return " ".join(w.capitalize() if not w.isupper() or len(w) > 4 else w for w in re.split(r"[_\s]+", n) if w) or str(job)


def _is_s3(rec: Dict[str, Any]) -> bool:
    """The S3 export framework stores its configs in the same table: mode TABLE_TO_S3 with a table_to_s3_config block,
    and a mapping / job name carrying _S3 (..._S3, ..._S3_UPLOAD)."""
    cfg = rec.get("config") or {}
    tgt = cfg.get("target") or {}
    names = f"{rec.get('MAPPING_NM') or ''} {rec.get('JOB_NM') or ''}".upper()
    return (str(cfg.get("mode") or "").upper() in ("TABLE_TO_S3", "S3_TO_S3") or isinstance(cfg.get("table_to_s3_config"), dict) or bool(cfg.get("s3"))
            or "_S3" in names or str(tgt.get("type") or "").upper() in ("S3", "FILE") or str(tgt.get("table") or "").lower().startswith("s3://"))


def _s3_bits(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Bucket, prefix, source table, parts and done file of an export config, whichever of the known layouts it uses
    (the S3 framework: table_to_s3_config.target.destinations[].s3_path)."""
    ts = cfg.get("table_to_s3_config") if isinstance(cfg.get("table_to_s3_config"), dict) else {}
    s3 = cfg.get("s3") or {}
    src = (ts.get("source") or cfg.get("source") or {})
    dests = ((ts.get("target") or {}).get("destinations") or []) if ts else []
    d0 = dests[0] if dests and isinstance(dests[0], dict) else {}
    path = str(s3.get("target") or d0.get("s3_path") or d0.get("path") or d0.get("uri") or d0.get("url") or (cfg.get("target") or {}).get("path") or "")
    bucket = str(d0.get("bucket") or d0.get("s3_bucket") or (cfg.get("target") or {}).get("bucket") or "")
    prefix = str(d0.get("prefix") or d0.get("key_prefix") or d0.get("dir") or "")
    if path.startswith("s3://"):
        rest = path[5:]
        bucket = bucket or rest.split("/")[0]
        prefix = prefix or "/".join(rest.split("/")[1:])
    split = ((ts.get("file") or {}).get("split") or {}) if ts else {}
    done = (ts.get("done_file") or {}) if ts else {}
    table = str(src.get("table") or "")
    schema = str(src.get("schema") or (table.split(".")[0] if "." in table else ""))
    return {"bucket": bucket, "prefix": prefix.strip("/") + ("/" if prefix.strip("/") else ""), "source": table, "source_schema": schema,
            # parts: a split export writes as many parts as the data needs (1 GB each by default), so the count is not in the config.
            # 0 = unknown; the evaluation learns it from the Split rows of the audit table and from the other destinations.
            "parts": int(s3.get("parts") or 0), "done_file": bool(s3["done_file"] if "done_file" in s3 else done.get("enabled", True)),
            "load": (ts.get("load") or cfg.get("load") or {}), "destinations": len(dests),
            # the audit table writes TARGETNAME as "<destination name>:<file>", so the names are what each delivery is matched on
            "destination_names": [str(d.get("name")) for d in dests if isinstance(d, dict) and d.get("name")]}


def _tz(cfg: Dict[str, Any]) -> str:
    tz = str(((cfg.get("load") or {}).get("timezone")) or "America/New_York")
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(tz)
        return tz
    except Exception:  # noqa: BLE001
        return "America/New_York"


def products(env: Optional[str] = None, connection: Optional[str] = None) -> List[Dict[str, Any]]:
    """One product per JOB_NM (the load), plus one export per S3 mapping. Shape = data_products.yaml."""
    recs = configs(env, connection)
    by_job: Dict[str, Dict[str, Any]] = {}
    exports: List[Dict[str, Any]] = []
    for rec in recs:
        job = str(rec.get("JOB_NM") or rec.get("MAPPING_NM") or "").strip()
        if not job:
            continue
        cfg = rec.get("config") or {}
        load, src, tgt, err = (cfg.get("load") or {}), (cfg.get("source") or {}), (cfg.get("target") or {}), (cfg.get("error") or {})
        gran = str(load.get("granularity") or "daily").lower()
        calendar = "month_end" if gran.startswith("month") else "weekdays" if gran.startswith("weekday") or gran.startswith("business") else "daily"
        start, end = _hhmm(rec.get("START_TIME") or load.get("start"), "00:00"), _hhmm(rec.get("END_TIME") or load.get("end"), "23:59")
        if end <= start:
            end = "23:59"
        is_s3 = _is_s3(rec)
        bits = _s3_bits(cfg) if is_s3 else {}
        if is_s3:
            gran = str((bits.get("load") or {}).get("granularity") or gran).lower()
            calendar = "month_end" if gran.startswith("month") else "weekdays" if gran.startswith("weekday") or gran.startswith("business") else "daily"
        # domain = the schema the pipeline writes to (reads from, for an export): what people filter by on a real warehouse
        schema = str(tgt.get("schema") or (bits.get("source_schema") if is_s3 else "") or audit_schema(env, connection)).upper()
        base = {"name": _name(job), "domain": schema, "tier": None, "owner": str(rec.get("SUBJECT_AREA") or cfg.get("owner") or "EH framework"), "subject_area": rec.get("SUBJECT_AREA"),
                "schedule": {"calendar": calendar, "tz": _tz(cfg), "window_open": start, "deadline": end, "grace_min": 30},
                "eh_config": {"workflow": rec.get("WORKFLOW_NM"), "mapping": rec.get("MAPPING_NM"), "job": job},
                "upstream": [], "consumers": [], "real": True}
        if is_s3:
            bucket, prefix = bits["bucket"], bits["prefix"]
            exports.append({**base, "id": job, "kind": "export", "target": f"s3://{bucket}/{prefix}" if bucket else (bits["source"] or job), "load_type": "APPEND",
                            "export": {"type": "TABLE_TO_S3", "bucket": bucket, "prefix": prefix, "expected_parts": max(0, int(bits["parts"])), "done_file": bits["done_file"], "header_rows": 1, "destinations": bits["destinations"],
                       "destination_names": bits["destination_names"]},
                            "upstream": [bits["source"]] if bits["source"] else []})
            continue
        ltype = str(load.get("type") or "").upper()
        p = {**base, "id": job, "kind": "table",
             "target": f"{tgt.get('schema')}.{tgt.get('table')}" if tgt.get("table") and tgt.get("schema") else str(tgt.get("table") or f"{job}"),
             "date_column": str(tgt.get("partition_key") or "").upper() or None,
             "load_type": "TRUNCATE_RELOAD" if ltype in ("FULL", "TRUNCATE", "TRUNCATE_RELOAD", "RELOAD", "SNAPSHOT") else "APPEND",
             "source": f"{src.get('schema')}.{src.get('table')}" if src.get("table") else None,
             "error_table": f"{err.get('schema') or tgt.get('schema')}.{err.get('table')}" if err.get("table") else None}
        if job in by_job:               # several mappings of one job: keep the first, remember the others
            by_job[job].setdefault("mappings", [by_job[job]["eh_config"]["mapping"]]).append(rec.get("MAPPING_NM"))
        else:
            by_job[job] = p
    # an export whose job also loads a table is a separate product: <JOB>-S3 (matches the S3_DELIVERY inline view)
    out = list(by_job.values())
    for e in exports:
        if e["id"] in by_job:
            e["id"] = e["id"] + "-S3"
            e["upstream"] = [by_job[e["id"][:-3]]["id"]]
        else:
            want = {str(u).upper() for u in e["upstream"]}
            short = {w.split(".")[-1] for w in want}
            e["upstream"] = [p["id"] for p in out if p.get("target") and (str(p["target"]).upper() in want or str(p["target"]).split(".")[-1].upper() in short)]
        out.append(e)
    return out


def catalog(env: Optional[str] = None, connection: Optional[str] = None) -> Dict[str, Any]:
    """The catalog the app reads in REAL mode. Runbooks and suppressions still come from the yaml file."""
    from . import warehouse as wh
    env = (env or current_env()).upper()
    y = {}
    try:
        y = wh.yaml_catalog()
    except Exception:  # noqa: BLE001
        pass
    base = {"products": [], "feeds": [], "suppressions": [] if y.get("demo_catalog") else list(y.get("suppressions") or []),
            "runbooks": y.get("runbooks") or {}, "real": True, "demo_catalog": False, "env": env,
            "source": f"{audit_schema(env, connection)}.INFA_PROCESS_METADATA_CFG"}
    try:
        base["products"] = products(env, connection)
    except Exception as exc:  # noqa: BLE001
        base["real_error"] = wh.safe_error(exc)
        log.warning("real catalog unavailable for %s: %s", env, base["real_error"])
        with _LOCK:                         # remember the failure briefly: no reconnect storm while the database is unreachable
            _CACHE[("configs", env, connection)] = (time.time() - TTL_SEC + FAIL_TTL_SEC, _Failed(base["real_error"]))
    return base


# ------------------------------------------------------------------ inline views over the EH tables

def _lit(s: Any) -> str:
    return "'" + str(s if s is not None else "").replace("'", "''") + "'"


def _runs(schema: str) -> str:
    """One row per run and mapping: the latest stage row (the old app's latest-row dedup), load stages only."""
    return (f"SELECT a.* FROM (SELECT a.*, ROW_NUMBER() OVER (PARTITION BY a.RUN_ID, a.MAPPING_NM, a.JOB_NM ORDER BY a.UPDATED_DTTM DESC NULLS LAST, a.CREATED_DTTM DESC NULLS LAST) AS RN__ "
            f"FROM {schema}.INFA_PROCESS_EXEC_AUDIT a WHERE (a.STAGE IS NULL OR UPPER(a.STAGE) NOT IN ('ANALYZE', 'VOLUME_CHECK')) "
            f"AND a.START_DTTM >= TRUNC(SYSDATE) - {HISTORY_DAYS}) a WHERE a.RN__ = 1")


_STATUS = ("CASE WHEN UPPER(NVL(a.STATUS, '')) LIKE '%FAIL%' OR UPPER(NVL(a.STATUS, '')) LIKE '%ERR%' OR UPPER(NVL(a.STATUS, '')) LIKE '%ABORT%' THEN 'FAILED' "
           "WHEN a.END_DTTM IS NULL AND UPPER(NVL(a.STATUS, 'RUNNING')) IN ('RUNNING', 'STARTED', 'IN_PROGRESS', 'IN PROGRESS') THEN 'RUNNING' "
           "WHEN a.END_DTTM IS NULL THEN 'RUNNING' ELSE 'SUCCEEDED' END")


def load_run_audit(schema: str) -> str:
    return (f"(SELECT a.RUN_ID AS RUN_ID, a.JOB_NM AS PRODUCT_ID, a.WORKFLOW_NM AS WORKFLOW_NM, a.JOB_NM AS JOB_NM, a.TARGETNAME AS TARGET_TABLE, "
            f"TRUNC(a.START_DTTM) AS BUSINESS_DT, a.START_DTTM AS START_DTTM_UTC, a.END_DTTM AS END_DTTM_UTC, {_STATUS} AS RUN_STATUS, "
            f"NVL(a.TARGET_COUNT, 0) + NVL(a.REJECT_COUNT, 0) AS SRC_ROW_CNT, a.TARGET_COUNT AS TGT_ROW_CNT, NVL(a.REJECT_COUNT, 0) AS REJECT_ROW_CNT, "
            f"CAST(NULL AS VARCHAR(20)) AS LOAD_TYPE, SUBSTR(a.ERROR_MSG, 1, 500) AS ERROR_MSG, 'N' AS IS_RERUN "
            f"FROM ({_runs(schema)}) a WHERE UPPER(NVL(a.MAPPING_NM, '')) NOT LIKE '%\\_S3%' ESCAPE '\\' AND UPPER(NVL(a.JOB_NM, '')) NOT LIKE '%\\_S3%' ESCAPE '\\')")


def s3_delivery(schema: str) -> str:
    """One row per file that reached a destination, read from ALL audit rows (not the latest row per run: an export writes one row
    per file and stage, and keeping one row per run would lose every part and the done file).
      * a delivery is an upload stage row whose TARGETNAME is "<destination>:<file>" (BUCKET = the destination, OBJECT_KEY = the file);
        the Extract, Split, Compress and Encrypt rows are local stages and are not deliveries;
      * the Split rows are returned as BUCKET '~split': they are the parts the export produced, so a part that never reached a
        destination is a visible gap;
      * PART_NO is 0 for the .done file and left empty otherwise: the engine reads it from the _<n> before the extension (plain SQL, so it runs on every engine); a failed upload row is IS_DONE_FILE 'F';
      * the delivery time is when the row was written (UPDATED_DTTM): START and END are the business window, not the clock."""
    pid = (f"CASE WHEN UPPER(NVL(a.JOB_NM, '')) NOT LIKE '%\\_S3%' ESCAPE '\\' AND EXISTS (SELECT 1 FROM {schema}.INFA_PROCESS_METADATA_CFG c WHERE c.JOB_NM = a.JOB_NM "
           f"AND UPPER(NVL(c.MAPPING_NM, '')) NOT LIKE '%\\_S3%' ESCAPE '\\') THEN a.JOB_NM || '-S3' ELSE a.JOB_NM END")
    stage, status, tn = "UPPER(NVL(a.STAGE, ''))", "UPPER(NVL(a.STATUS, ''))", "NVL(a.TARGETNAME, '')"
    failed = f"({status} LIKE '%FAIL%' OR {stage} LIKE '%FAIL%')"
    is_done = f"LOWER({tn}) LIKE '%.done' OR LOWER({tn}) LIKE '%\\_success%' ESCAPE '\\'"
    return (f"(SELECT {pid} AS PRODUCT_ID, "
            f"CASE WHEN INSTR({tn}, ':') > 0 THEN SUBSTR({tn}, 1, INSTR({tn}, ':') - 1) ELSE '~split' END AS BUCKET, "
            f"CASE WHEN INSTR({tn}, ':') > 0 THEN SUBSTR({tn}, INSTR({tn}, ':') + 1) ELSE {tn} END AS OBJECT_KEY, "
            f"TRUNC(a.START_DTTM) AS BUSINESS_DT, "
            f"CASE WHEN {is_done} THEN 0 ELSE CAST(NULL AS NUMERIC) END AS PART_NO, "
            f"CASE WHEN {failed} THEN 'F' WHEN {is_done} THEN 'Y' ELSE 'N' END AS IS_DONE_FILE, "
            f"NVL(a.UPDATED_DTTM, NVL(a.CREATED_DTTM, a.START_DTTM)) AS DELIVERED_DTTM_UTC, a.TARGET_COUNT AS ROW_CNT_EXCL_HEADER, CAST(NULL AS NUMERIC) AS BYTES "
            f"FROM {schema}.INFA_PROCESS_EXEC_AUDIT a "
            f"WHERE a.START_DTTM >= TRUNC(SYSDATE) - {HISTORY_DAYS} "
            f"AND (UPPER(NVL(a.MAPPING_NM, '')) LIKE '%\\_S3%' ESCAPE '\\' OR UPPER(NVL(a.JOB_NM, '')) LIKE '%\\_S3%' ESCAPE '\\') "
            f"AND ((({stage} LIKE '%UPLOAD%') AND (INSTR({tn}, ':') > 0 OR {failed})) OR ({stage} LIKE '%SPLIT%' AND NOT {failed})))")


def feed_arrival(schema: str) -> str:
    return ("(SELECT CAST(NULL AS VARCHAR(100)) AS FEED_ID, CAST(NULL AS VARCHAR(400)) AS FILE_NM, CAST(NULL AS DATE) AS BUSINESS_DT, "
            "CAST(NULL AS TIMESTAMP) AS ARRIVED_DTTM_UTC, CAST(NULL AS NUMERIC) AS FILE_BYTES, CAST(NULL AS NUMERIC) AS ROW_CNT_EXCL_HEADER, "
            "CAST(NULL AS NUMERIC) AS HEADER_ROWS, CAST(NULL AS VARCHAR(20)) AS STATUS FROM DUAL WHERE 1 = 0)")


def error_tables(env: Optional[str] = None, connection: Optional[str] = None) -> List[Dict[str, Any]]:
    """The products' ERR_ tables with the date / code / message / key columns found in ALL_TAB_COLUMNS. Cached."""
    env = (env or current_env()).upper()

    def build() -> List[Dict[str, Any]]:
        from . import warehouse as wh
        want = []
        for p in products(env, connection):
            et = p.get("error_table")
            if et and "." in et:
                sch, tb = et.split(".", 1)
                if _IDENT.match(sch.upper()) and _IDENT.match(tb.upper()):
                    want.append((p["id"], p.get("target") or "", sch.upper(), tb.upper()))
        want = want[:MAX_ERROR_TABLES]
        if not want:
            return []
        ex = _executor(env, connection)
        found: Dict[Tuple[str, str], List[Tuple[str, str]]] = {}
        by_schema: Dict[str, List[str]] = {}
        for _, _, sch, tb in want:
            by_schema.setdefault(sch, []).append(tb)
        for sch, tbs in by_schema.items():
            marks = ", ".join("?" * len(tbs))
            if wh.is_demo():
                sql = (f"SELECT UPPER(table_name), UPPER(column_name), UPPER(data_type) FROM information_schema.columns "
                       f"WHERE UPPER(table_schema) = ? AND UPPER(table_name) IN ({marks}) ORDER BY table_name, ordinal_position")
            else:
                sql = f"SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE FROM ALL_TAB_COLUMNS WHERE OWNER = ? AND TABLE_NAME IN ({marks}) ORDER BY TABLE_NAME, COLUMN_ID"
            for tb, col, typ in ex.query(sql, [sch] + tbs, timeout_sec=30)[1]:
                found.setdefault((sch, tb), []).append((str(col).upper(), str(typ).upper()))
        out = []
        for pid, target, sch, tb in want:
            cols = found.get((sch, tb))
            if not cols:
                continue
            names = [c for c, _ in cols]
            dates = [c for c, t in cols if t.startswith("DATE") or t.startswith("TIMESTAMP")]
            dc = next((c for c in _DATE_COLS if c in dates), None) or next((c for c in dates if any(w in c for w in ("LOAD", "CREAT", "INSERT", "ERR", "DT"))), None) or (dates[0] if dates else None)
            if not dc:
                continue
            code = next((c for c in _CODE_COLS if c in names), None)
            msg = next((c for c in _MSG_COLS if c in names and c != code), None)
            srcc = next((c for c in _SRC_COLS if c in names), None)
            key = next((c for c in names if c.endswith("_ID") or c.endswith("_KEY") or c.endswith("_NBR")), None)
            out.append({"product_id": pid, "target": target, "schema": sch, "table": tb, "date": dc, "code": code, "msg": msg, "source": srcc, "key": key})
        return out

    return _cached(("errtabs", env, connection), build)


def _empty_dq(sample: bool) -> str:
    if sample:
        return ("(SELECT CAST(NULL AS VARCHAR(200)) AS PRODUCT_ID, CAST(NULL AS VARCHAR(200)) AS TARGET_TABLE, CAST(NULL AS DATE) AS BUSINESS_DT, "
                "CAST(NULL AS VARCHAR(200)) AS ERROR_CD, CAST(NULL AS VARCHAR(200)) AS ROW_KEY, CAST(NULL AS VARCHAR(128)) AS COLUMN_NM, CAST(NULL AS VARCHAR(400)) AS BAD_VALUE, "
                "CAST(NULL AS VARCHAR(100)) AS SOURCE_SYSTEM, CAST(NULL AS VARCHAR(400)) AS ERR_MSG FROM DUAL WHERE 1 = 0)")
    return ("(SELECT CAST(NULL AS VARCHAR(200)) AS PRODUCT_ID, CAST(NULL AS VARCHAR(200)) AS TARGET_TABLE, CAST(NULL AS DATE) AS BUSINESS_DT, "
            "CAST(NULL AS VARCHAR(200)) AS ERROR_CD, CAST(NULL AS NUMERIC) AS ERR_CNT FROM DUAL WHERE 1 = 0)")


def dq_error_daily(env: str, connection: Optional[str]) -> str:
    parts = []
    for t in error_tables(env, connection):
        code = f"CAST({t['code']} AS VARCHAR(200))" if t["code"] else "'REJECT'"
        parts.append(f"SELECT {_lit(t['product_id'])} AS PRODUCT_ID, {_lit(t['target'])} AS TARGET_TABLE, TRUNC(e.{t['date']}) AS BUSINESS_DT, {code} AS ERROR_CD, COUNT(*) AS ERR_CNT "
                     f"FROM {t['schema']}.{t['table']} e WHERE e.{t['date']} >= TRUNC(SYSDATE) - {HISTORY_DAYS} GROUP BY TRUNC(e.{t['date']}), {code}")
    return "(" + " UNION ALL ".join(parts) + ")" if parts else _empty_dq(False)


def dq_reject_sample(env: str, connection: Optional[str]) -> str:
    parts = []
    for t in error_tables(env, connection):
        code = f"CAST({t['code']} AS VARCHAR(200))" if t["code"] else "'REJECT'"
        key = f"CAST(e.{t['key']} AS VARCHAR(200))" if t["key"] else "CAST(NULL AS VARCHAR(200))"
        msg = f"SUBSTR(CAST(e.{t['msg']} AS VARCHAR(4000)), 1, 400)" if t["msg"] else "CAST(NULL AS VARCHAR(400))"
        src = f"CAST(e.{t['source']} AS VARCHAR(100))" if t["source"] else "CAST(NULL AS VARCHAR(100))"
        parts.append(f"SELECT * FROM (SELECT {_lit(t['product_id'])} AS PRODUCT_ID, {_lit(t['target'])} AS TARGET_TABLE, TRUNC(e.{t['date']}) AS BUSINESS_DT, {code} AS ERROR_CD, "
                     f"{key} AS ROW_KEY, CAST(NULL AS VARCHAR(128)) AS COLUMN_NM, CAST(NULL AS VARCHAR(400)) AS BAD_VALUE, {src} AS SOURCE_SYSTEM, {msg} AS ERR_MSG "
                     f"FROM {t['schema']}.{t['table']} e WHERE e.{t['date']} >= TRUNC(SYSDATE) - 30 ORDER BY e.{t['date']} DESC FETCH FIRST 100 ROWS ONLY)")
    return "(" + " UNION ALL ".join(parts) + ")" if parts else _empty_dq(True)


def inline_view(name: str, env: Optional[str] = None, connection: Optional[str] = None) -> Optional[str]:
    env = (env or current_env()).upper()
    s = audit_schema(env, connection)
    name = name.upper()
    if name == "LOAD_RUN_AUDIT":
        return load_run_audit(s)
    if name == "S3_DELIVERY":
        return s3_delivery(s)
    if name == "FEED_ARRIVAL":
        return feed_arrival(s)
    if name == "DQ_ERROR_DAILY":
        return dq_error_daily(env, connection)
    if name == "DQ_REJECT_SAMPLE":
        return dq_reject_sample(env, connection)
    return None


_REF = re.compile(r"\bETL_AUDIT\.(LOAD_RUN_AUDIT|FEED_ARRIVAL|S3_DELIVERY|DQ_ERROR_DAILY|DQ_REJECT_SAMPLE)\b(\s+(?:AS\s+)?([A-Za-z_][A-Za-z0-9_]*))?", re.I)


def rewrite(sql: str, env: Optional[str] = None, connection: Optional[str] = None) -> str:
    """ETL_AUDIT.<VIEW> [alias] -> (inline view) <alias or VIEW>. Everything else in the statement is untouched."""
    if "ETL_AUDIT." not in sql.upper():
        return sql

    def sub(m: re.Match) -> str:
        view = inline_view(m.group(1), env, connection)
        if not view:
            return m.group(0)
        alias = m.group(3)
        if alias and alias.upper() in _KEYWORDS:
            return f"{view} {m.group(1).upper()}{m.group(2)}"
        return f"{view} {alias or m.group(1).upper()}"

    return _REF.sub(sub, sql)


def hint(env: Optional[str] = None, connection: Optional[str] = None) -> str:
    s = audit_schema(env, connection)
    return (f"REAL mode reads the EH framework tables {s}.INFA_PROCESS_METADATA_CFG, {s}.INFA_PROCESS_EXEC_AUDIT and the products' ERR_ tables, "
            f"and they are not readable on this connection. Check the metadata connection in config/databases.yaml (metadata_table.schema) or set SO_EH_SCHEMA; "
            f"the connection's user needs SELECT on them.")


def describe(env: Optional[str] = None, connection: Optional[str] = None) -> Dict[str, Any]:
    """For the status endpoint and the Analyst's page context."""
    if not enabled():
        return {"real": False}
    env = (env or current_env()).upper()
    s = audit_schema(env, connection)
    c = catalog(env, connection)
    return {"real": True, "schema": s, "config_table": f"{s}.INFA_PROCESS_METADATA_CFG", "audit_table": f"{s}.INFA_PROCESS_EXEC_AUDIT",
            "products": len(c.get("products") or []), "error_tables": len([p for p in c.get("products") or [] if p.get("error_table")]), "error": c.get("real_error")}
