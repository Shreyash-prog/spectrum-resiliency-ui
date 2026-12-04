"""
Repository for {table_name}.

All raw SQL is centralized here. Backend builds CONFIG_JSON via the builder
service and writes it as a CLOB.
"""

# metadata-routing-v1-hotfix-a: thread connection through trailing get_config calls
from __future__ import annotations


def parse_config_text(text):
    """Parse CONFIG_JSON text leniently.

    lenient-json-v1: configs edited by hand often contain raw newlines/tabs
    inside the dq_sql string. Strict json.loads rejects those, which made the
    UI show such configs as empty. strict=False accepts control characters
    inside strings; the Studio linter still flags them because the framework
    itself parses strictly.
    """
    import json as _json
    if text is None:
        return {}
    if isinstance(text, dict):
        return text
    if isinstance(text, (bytes, bytearray)):
        text = text.decode("utf-8", errors="replace")
    s = str(text).strip()
    if not s:
        return {}
    for candidate in (s, s[1:-1] if s.startswith('"{') and s.endswith('}"') else None):
        if not candidate:
            continue
        try:
            parsed = _json.loads(candidate, strict=False)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:                                     # noqa: BLE001
            continue
    return {}


def deep_merge(base, override):
    """Recursively merge `override` onto `base` (override wins, lists replace)."""
    if not isinstance(base, dict) or not isinstance(override, dict):
        return override
    out = dict(base)
    for k, v in override.items():
        if v is None and k in base:
            continue
        out[k] = deep_merge(base.get(k), v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def _coerce_config_json(val):
    """
    CONFIG_JSON arrives as either a parsed dict, a JSON string (CLOB text),
    or None. Pydantic response models expect a dict, so normalise here.
    """
    if val is None:
        return {}
    if isinstance(val, dict):
        return val
    if isinstance(val, (bytes, bytearray)):
        try:
            val = val.decode("utf-8")
        except Exception:                                     # noqa: BLE001
            return {}
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return {}
        try:
            import json as _json
            parsed = _json.loads(s)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:                                     # noqa: BLE001
            return {}
    return {}


import json
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import oracledb

from ..config import settings
from ..database import get_connection
from ..utils.logger import get_logger

# ---------------------------------------------------------------------- date-fix
# Frontend may send dates in various formats (HTML5 datetime-local ISO,
# US-locale 12-hour, etc.). Oracle DATE binds need a real datetime object
# or a NULL -- raw strings hit NLS_DATE_FORMAT mismatches (ORA-01843).
from datetime import datetime as _dt

_DATE_FORMATS = (
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%m/%d/%Y %I:%M %p",
    "%m/%d/%Y %H:%M",
    "%m/%d/%Y",
)

def _coerce_dt(v):
    """
    s3-config-date-fix-v1: robust date coercion.

    Returns None, a naive datetime (no tz), or v unchanged if it's already
    a datetime. NEVER returns a string -- so oracledb always binds DATE
    columns as native dates (no NLS_DATE_FORMAT roundtrip; no ORA-01843).
    """
    if v is None:
        return None
    # Already a datetime? Strip tz (Oracle DATE doesn't store it).
    if isinstance(v, _dt):
        return v.replace(tzinfo=None) if v.tzinfo is not None else v
    # date (not datetime) -> midnight datetime
    try:
        from datetime import date as _date
        if isinstance(v, _date):
            return _dt(v.year, v.month, v.day)
    except Exception:
        pass
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not s:
        return None
    # Normalise trailing Z so fromisoformat accepts it (Py 3.11+ does
    # this natively, but the explicit substitution is safe everywhere).
    s_iso = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = _dt.fromisoformat(s_iso)
        return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt
    except Exception:
        pass
    for fmt in _DATE_FORMATS:
        try:
            return _dt.strptime(s, fmt)
        except ValueError:
            pass
    # Log a warning so the next bad-format case is easy to debug.
    try:
        get_logger("repo").warning(
            "s3-config-date-fix-v1: could not parse date value %r; "
            "treating as NULL. Add the format to _DATE_FORMATS if it's "
            "a legitimate UI input.", s,
        )
    except Exception:
        pass
    return None

log = get_logger("repo")

_WRITE_VERSION = [0]


def write_version() -> int:
    """Bumped by every config write in this process, so a cached list is never shown after the person changed something."""
    return _WRITE_VERSION[0]


def _full_table(connection: Optional[str] = None) -> str:
    """metadata-routing-v1: route to the per-connection metadata table when
    a connection is given; fall back to settings.target_table otherwise."""
    if connection:
        try:
            from ..database import metadata_table_for
            mt = metadata_table_for(connection=connection)
            if mt:
                return f'{mt["schema"]}.{mt["table"]}'
        except Exception:                                     # noqa: BLE001
            pass
    tt = settings.target_table
    return f'{tt["schema"]}.{tt["table"]}'


def _row_to_dict(row: Tuple, columns: List[str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for col, val in zip(columns, row):
        if hasattr(val, "read"):                     # CLOB / LOB object
            val = val.read()
        if col == "config_json" and isinstance(val, str):
            raw = val
            val = parse_config_text(raw)
            out["config_json_length"] = len(raw)
            if not val and raw.strip():
                out["config_json_raw"] = raw
                out["config_json_error"] = "CONFIG_JSON is not valid JSON"
        out[col] = val
    return out


SELECT_COLS = (
    "WORKFLOW_NM, MAPPING_NM, JOB_NM, SUBJECT_AREA, IS_ACTIVE, "
    "START_TIME, END_TIME, RUN_ID, CONFIG_JSON, CREATE_DTTM, LAST_UPD_DTTM"
)
DICT_COLS = [
    "workflow_nm", "mapping_nm", "job_nm", "subject_area", "is_active",
    "start_time", "end_time", "run_id", "config_json", "create_dttm", "last_upd_dttm",
]


# ============================================================================ READS

def list_configs(*, search: Optional[str] = None, active_only: bool = False,
                 framework: Optional[str] = None,
                 limit: int = 500, offset: int = 0,
                 connection: Optional[str] = None) -> Dict[str, Any]:
    """metadata-routing-v1: when no `connection` is given, union rows
    across every metadata DB in the active environment; otherwise call
    the per-connection implementation directly."""
    if connection:
        return _list_configs_one(
            search=search, active_only=active_only, framework=framework,
            limit=limit, offset=offset, connection=connection,
        )
    from ..database import list_metadata_connections, get_current_env
    items_all: List[Dict[str, Any]] = []
    total_all = 0
    errors: List[str] = []
    # paginate-union-v1: each DB must return its first offset+limit rows;
    # the merged list is sorted and THEN sliced. Applying offset per DB (old
    # behaviour) skipped and duplicated rows on every page after the first.
    window = max(0, offset) + max(0, limit)
    conns = list(list_metadata_connections(get_current_env()))

    def one(cn: str):
        r = _list_configs_one(search=search, active_only=active_only, framework=framework, limit=window, offset=0, connection=cn)
        for it in r.get("items", []):
            it["_source_db"] = cn
        return cn, r

    # the metadata databases are independent: ask them at the same time (each keeps the caller's environment), not one after another
    if len(conns) > 1:
        import contextvars
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(6, len(conns))) as pool:
            futs = [(cn, pool.submit(contextvars.copy_context().run, one, cn)) for cn in conns]
            results = []
            for cn, f in futs:
                try:
                    results.append(f.result())
                except Exception as exc:                          # noqa: BLE001
                    log.warning("list_configs: skipping %s (%s)", cn, exc)
                    errors.append(f"{cn}: {exc}")
    else:
        results = []
        for cn in conns:
            try:
                results.append(one(cn))
            except Exception as exc:                              # noqa: BLE001
                log.warning("list_configs: skipping %s (%s)", cn, exc)
                errors.append(f"{cn}: {exc}")
    for cn, r in results:
        items_all.extend(r.get("items", []))
        total_all += int(r.get("total", 0) or 0)
    items_all.sort(key=lambda x: str(x.get("last_upd_dttm") or ""), reverse=True)
    return {
        "total": total_all,
        "items": items_all[max(0, offset): max(0, offset) + max(0, limit)],
        "errors": errors if errors else None,
    }


def _list_configs_one(*, search: Optional[str] = None, active_only: bool = False,
                 framework: Optional[str] = None,
                 limit: int = 500, offset: int = 0,
    connection: Optional[str] = None
) -> Dict[str, Any]:
    where_parts: List[str] = []
    params: Dict[str, Any] = {}
    if active_only:
        where_parts.append("IS_ACTIVE = 'Y'")
    if search:
        where_parts.append(
            "(LOWER(WORKFLOW_NM) LIKE :s OR LOWER(MAPPING_NM) LIKE :s "
            "OR LOWER(JOB_NM) LIKE :s OR LOWER(SUBJECT_AREA) LIKE :s)"
        )
        params["s"] = f"%{search.lower()}%"

    # Framework filter — based on naming convention in mapping_nm/job_nm.
    # Ora2S3 mappings always contain "s3_upload" (e.g. cmd_account_s3_upload).
    # EH = everything that's not S3, so all legacy configs continue to show
    # up under Exception Handling without any data migration.
    fw = (framework or "all").lower()
    if fw == "s3":
        where_parts.append(
            "(LOWER(MAPPING_NM) LIKE '%_s3%' OR LOWER(JOB_NM) LIKE '%_s3%')"
        )
    elif fw == "eh":
        where_parts.append(
            "(LOWER(MAPPING_NM) NOT LIKE '%_s3%' "
            "AND LOWER(JOB_NM) NOT LIKE '%_s3%')"
        )
    # fw == "all" or None → no filter

    where_sql = (" WHERE " + " AND ".join(where_parts)) if where_parts else ""

    count_sql = f"SELECT COUNT(*) FROM {_full_table(connection)}{where_sql}"
    list_sql = (
        f"SELECT {SELECT_COLS} FROM {_full_table(connection)}{where_sql} "
        "ORDER BY LAST_UPD_DTTM DESC "
        "OFFSET :off ROWS FETCH NEXT :lim ROWS ONLY"
    )

    items: List[Dict[str, Any]] = []
    with get_connection(connection=connection) as conn, conn.cursor() as cur:
        cur.execute(count_sql, params)
        total = cur.fetchone()[0]

        # CONFIG_JSON is a CLOB: fetched as a LOB each row costs a round trip to read it. As text it arrives with the row.
        try:
            def _clob_as_text(cursor, metadata):
                if metadata.type_code is oracledb.DB_TYPE_CLOB:
                    return cursor.var(oracledb.DB_TYPE_LONG, arraysize=cursor.arraysize)
                return None
            cur.outputtypehandler = _clob_as_text
            cur.arraysize = max(50, min(int(limit or 50), 500))
        except Exception:                                         # noqa: BLE001 - another driver (demo store): rows come back as they are
            pass
        cur.execute(list_sql, {**params, "off": offset, "lim": limit})
        for row in cur:
            items.append(_row_to_dict(row, DICT_COLS))

    return {"total": total, "items": items}


def _get_config_one(workflow_nm: str, mapping_nm: str, job_nm: str,
    *,
    connection: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    sql = (
        f"SELECT {SELECT_COLS} FROM {_full_table(connection)} "
        "WHERE WORKFLOW_NM = :w AND MAPPING_NM = :m AND JOB_NM = :j"
    )
    with get_connection(connection=connection) as conn, conn.cursor() as cur:
        cur.execute(sql, {"w": workflow_nm, "m": mapping_nm, "j": job_nm})
        row = cur.fetchone()
        if not row:
            return None
        return _row_to_dict(row, DICT_COLS)


# ============================================================================ WRITES

def insert_config(payload: Dict[str, Any], config_json: Dict[str, Any],
    *,
    connection: Optional[str] = None
) -> Dict[str, Any]:
    sql = (
        f"INSERT INTO {_full_table(connection)} "
        "(WORKFLOW_NM, MAPPING_NM, JOB_NM, SUBJECT_AREA, IS_ACTIVE, "
        " START_TIME, END_TIME, RUN_ID, CONFIG_JSON, CREATE_DTTM, LAST_UPD_DTTM) "
        "VALUES (:w, :m, :j, :sa, :ia, :st, :et, NULL, :cj, SYSTIMESTAMP, SYSTIMESTAMP)"
    )
    cj_text = json.dumps(config_json, indent=2, default=str)
    with get_connection(connection=connection) as conn:
        with conn.cursor() as cur:
            cur.setinputsizes(cj=oracledb.CLOB)
            cur.execute(sql, {
                "w": payload["workflow_nm"],
                "m": payload["mapping_nm"],
                "j": payload["job_nm"],
                "sa": payload.get("subject_area"),
                "ia": payload.get("is_active", "Y"),
                "st": _coerce_dt(payload.get("start_time")),
                "et": _coerce_dt(payload.get("end_time")),
                "cj": cj_text,
            })
        conn.commit()
    log.info("Inserted EH config: %s | %s | %s",
             payload["workflow_nm"], payload["mapping_nm"], payload["job_nm"])
    return get_config(payload["workflow_nm"], payload["mapping_nm"], payload["job_nm"], connection=connection) or {}


def _update_config_one(payload: Dict[str, Any], config_json: Dict[str, Any],
    *,
    connection: Optional[str] = None
) -> Dict[str, Any]:
    sql = (
        f"UPDATE {_full_table(connection)} SET "
        "SUBJECT_AREA = :sa, IS_ACTIVE = :ia, START_TIME = :st, END_TIME = :et, "
        "CONFIG_JSON = :cj, LAST_UPD_DTTM = SYSTIMESTAMP "
        f"WHERE {_KEY_WHERE}"
    )
    cj_text = json.dumps(config_json, indent=2, default=str)
    with get_connection(connection=connection) as conn:
        with conn.cursor() as cur:
            cur.setinputsizes(cj=oracledb.CLOB)
            cur.execute(sql, {
                "w": payload["workflow_nm"],
                "m": payload["mapping_nm"],
                "j": payload["job_nm"],
                "sa": payload.get("subject_area"),
                "ia": payload.get("is_active", "Y"),
                "st": _coerce_dt(payload.get("start_time")),
                "et": _coerce_dt(payload.get("end_time")),
                "cj": cj_text,
            })
            affected = cur.rowcount
        conn.commit()
    if affected == 0:
        raise LookupError(
            f"No row found to update for "
            f"{payload['workflow_nm']}/{payload['mapping_nm']}/{payload['job_nm']}"
        )
    log.info("Updated EH config: %s | %s | %s",
             payload["workflow_nm"], payload["mapping_nm"], payload["job_nm"])
    return get_config(payload["workflow_nm"], payload["mapping_nm"], payload["job_nm"], connection=connection) or {}


def _delete_config_one(workflow_nm: str, mapping_nm: str, job_nm: str,
    *,
    connection: Optional[str] = None
) -> int:
    sql = (
        f"DELETE FROM {_full_table(connection)} "
        "WHERE WORKFLOW_NM = :w AND MAPPING_NM = :m AND JOB_NM = :j"
    )
    with get_connection(connection=connection) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, {"w": workflow_nm, "m": mapping_nm, "j": job_nm})
            affected = cur.rowcount
        conn.commit()
    log.info("Deleted EH config: %s | %s | %s -> %d rows",
             workflow_nm, mapping_nm, job_nm, affected)
    return affected




# ============================================================================
# metadata-routing-v1-hotfix-b: fan-out wrappers
# ============================================================================

def _iter_metadata_connections() -> List[str]:
    """Active env's metadata connections (uses helper added by core patch)."""
    try:
        from ..database import list_metadata_connections, get_current_env
        return list_metadata_connections(get_current_env())
    except Exception as exc:                                  # noqa: BLE001
        log.warning("hotfix-b: could not list metadata connections: %s", exc)
        return []


def get_config(workflow_nm: str, mapping_nm: str, job_nm: str,
               *, connection: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """metadata-routing-v1-hotfix-b: fan-out wrapper.
    If `connection` supplied -> route to that DB directly.
    Else -> probe each metadata DB until one returns a row."""
    if connection:
        return _get_config_one(workflow_nm, mapping_nm, job_nm,
                               connection=connection)
    for cn in _iter_metadata_connections():
        try:
            row = _get_config_one(workflow_nm, mapping_nm, job_nm, connection=cn)
        except Exception as exc:                              # noqa: BLE001
            log.warning("get_config: %s failed (%s); continuing", cn, exc)
            continue
        if row:
            row["_source_db"] = cn
            return row
    return None


def update_config(payload: Dict[str, Any], config_json: Dict[str, Any],
                  *, connection: Optional[str] = None) -> Dict[str, Any]:
    """metadata-routing-v1-hotfix-b: fan-out wrapper.
    If connection supplied -> single DB.
    Else -> try each metadata DB; the one that matches gets the UPDATE."""
    if connection:
        return _update_config_one(payload, config_json, connection=connection)
    last_lookup_err = None
    for cn in _iter_metadata_connections():
        try:
            return _update_config_one(payload, config_json, connection=cn)
        except LookupError as exc:
            last_lookup_err = exc
            continue
        except Exception as exc:                              # noqa: BLE001
            log.warning("update_config: %s failed (%s); continuing", cn, exc)
            continue
    if last_lookup_err is not None:
        raise last_lookup_err
    raise LookupError(
        f"No row found in any metadata DB for "
        f"{payload.get('workflow_nm')}/{payload.get('mapping_nm')}/{payload.get('job_nm')}"
    )


def delete_config(workflow_nm: str, mapping_nm: str, job_nm: str,
                  *, connection: Optional[str] = None) -> int:
    """metadata-routing-v1-hotfix-b: fan-out wrapper.
    If connection supplied -> single DB. Else -> try each; first non-zero wins."""
    if connection:
        return _delete_config_one(workflow_nm, mapping_nm, job_nm,
                                  connection=connection)
    for cn in _iter_metadata_connections():
        try:
            affected = _delete_config_one(workflow_nm, mapping_nm, job_nm,
                                          connection=cn)
        except Exception as exc:                              # noqa: BLE001
            log.warning("delete_config: %s failed (%s); continuing", cn, exc)
            continue
        if affected > 0:
            return affected
    return 0



# ============================================================================ DASHBOARD AGGREGATIONS

def dashboard_kpis() -> Dict[str, Any]:
    base = _full_table()
    queries = {
        "total":   f"SELECT COUNT(*) FROM {base}",
        "active":  f"SELECT COUNT(*) FROM {base} WHERE IS_ACTIVE = 'Y'",
        "inactive": f"SELECT COUNT(*) FROM {base} WHERE IS_ACTIVE = 'N'",
        "ins_24":  f"SELECT COUNT(*) FROM {base} WHERE CREATE_DTTM > SYSTIMESTAMP - INTERVAL '1' DAY",
        "upd_24":  (f"SELECT COUNT(*) FROM {base} "
                    f"WHERE LAST_UPD_DTTM > SYSTIMESTAMP - INTERVAL '1' DAY "
                    f"AND CREATE_DTTM <= SYSTIMESTAMP - INTERVAL '1' DAY"),
        "subj":    f"SELECT NVL(SUBJECT_AREA,'(none)'), COUNT(*) FROM {base} GROUP BY SUBJECT_AREA",
    }
    out: Dict[str, Any] = {}
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(queries["total"]);    out["total"]    = cur.fetchone()[0]
        cur.execute(queries["active"]);   out["active"]   = cur.fetchone()[0]
        cur.execute(queries["inactive"]); out["inactive"] = cur.fetchone()[0]
        cur.execute(queries["ins_24"]);   out["ins_24"]   = cur.fetchone()[0]
        cur.execute(queries["upd_24"]);   out["upd_24"]   = cur.fetchone()[0]

        cur.execute(queries["subj"])
        out["by_subject_area"] = {r[0]: r[1] for r in cur.fetchall()}

        # Recent activity (top 10 by LAST_UPD_DTTM)
        cur.execute(
            f"SELECT WORKFLOW_NM, MAPPING_NM, JOB_NM, IS_ACTIVE, "
            f"LAST_UPD_DTTM, CREATE_DTTM "
            f"FROM {base} ORDER BY LAST_UPD_DTTM DESC FETCH FIRST 10 ROWS ONLY"
        )
        out["recent_activity"] = []
        for r in cur:
            out["recent_activity"].append({
                "workflow_nm": r[0],
                "mapping_nm": r[1],
                "job_nm": r[2],
                "is_active": r[3],
                "last_upd_dttm": r[4].isoformat() if isinstance(r[4], datetime) else str(r[4]),
                "create_dttm":   r[5].isoformat() if isinstance(r[5], datetime) else str(r[5]),
            })

    # Health score: % active out of total, +20 if recent activity exists, capped at 100
    total = out["total"] or 1
    health = int((out["active"] / total) * 80 + (20 if out["upd_24"] else 0))
    out["health_score"] = min(100, max(0, health))

    return out


# ============================================================================
# studio-v1: raw-JSON writes for Config Studio (bulk, atomic, lossless)
# ============================================================================
# The Studio edits CONFIG_JSON as a whole document, so nothing the forms do
# not model is ever dropped. All operations of one request run on a single
# connection and commit together (atomic=True) or row-by-row.

def config_text(cfg: Dict[str, Any]) -> str:
    """Serialise CONFIG_JSON exactly as the legacy writer did (indent=2)."""
    return json.dumps(cfg, indent=2, default=str)


def _ts_str(v) -> Optional[str]:
    """Optimistic-lock token: full precision so two saves in one second differ."""
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.isoformat(timespec="microseconds")
    return str(v).replace(" ", "T")


class ConcurrencyError(Exception):
    """Row changed since the caller loaded it (optimistic locking)."""


# A NULL MAPPING_NM / JOB_NM never satisfies "= :m", so compare keys NULL-safely.
_KEY_WHERE = ("WORKFLOW_NM = :w AND (MAPPING_NM = :m OR (MAPPING_NM IS NULL AND :m IS NULL)) "
              "AND (JOB_NM = :j OR (JOB_NM IS NULL AND :j IS NULL))")
# The lock token is compared as text inside Oracle: python-oracledb binds a datetime as DATE
# (no fractional seconds), and LAST_UPD_DTTM = SYSTIMESTAMP always has them, so "= :exp" on a
# bound datetime never matched and every update failed. CAST works for DATE and TIMESTAMP columns.
_LOCK_TEXT = "TO_CHAR(CAST(LAST_UPD_DTTM AS TIMESTAMP), 'YYYY-MM-DD\"T\"HH24:MI:SS.FF6')"


def _lock_token(v: str) -> str:
    """Normalise an expected_last_upd token to the text _LOCK_TEXT produces."""
    try:
        return datetime.fromisoformat(str(v).replace(" ", "T")).isoformat(timespec="microseconds")
    except ValueError:
        return str(v)


def _why_not_updated(cur, table: str, binds: Dict[str, Any], expected: Optional[str]) -> str:
    """Tell 'not there' from 'changed since you loaded it' (and when)."""
    cur.execute(f"SELECT {_LOCK_TEXT} FROM {table} WHERE {_KEY_WHERE}", {k: binds[k] for k in ("w", "m", "j")})
    hit = cur.fetchone()
    if not hit:
        return f"row not found: no config with workflow {binds['w']!r}, mapping {binds['m']!r}, job {binds['j']!r}"
    return (f"changed by someone else since you loaded it (it was last updated {hit[0]}, "
            f"your copy is from {expected}); reload it and apply your change again")


def bulk_write(ops: List[Dict[str, Any]], *, connection: Optional[str] = None,
               atomic: bool = True) -> List[Dict[str, Any]]:
    """Apply insert/update/delete ops against one metadata DB.

    Each op: {"op": "insert"|"update"|"delete", "key": {w,m,j},
              "row": {subject_area,is_active,start_time,end_time},
              "config": dict, "expected_last_upd": "YYYY-MM-DDTHH:MI:SS"|None}
    Returns per-op results [{ok, affected, error}]. With atomic=True any
    failure rolls everything back and every result is marked not-ok.
    """
    table = _full_table(connection)
    results: List[Dict[str, Any]] = []
    with get_connection(connection=connection) as conn:
        try:
            with conn.cursor() as cur:
                for op in ops:
                    k = op["key"]
                    binds = {"w": k["workflow_nm"], "m": k["mapping_nm"], "j": k["job_nm"]}
                    try:
                        if op["op"] == "insert":
                            row = op.get("row") or {}
                            cur.setinputsizes(cj=oracledb.CLOB)
                            cur.execute(
                                f"INSERT INTO {table} (WORKFLOW_NM, MAPPING_NM, JOB_NM, SUBJECT_AREA, "
                                "IS_ACTIVE, START_TIME, END_TIME, RUN_ID, CONFIG_JSON, CREATE_DTTM, LAST_UPD_DTTM) "
                                "VALUES (:w, :m, :j, :sa, :ia, :st, :et, NULL, :cj, SYSTIMESTAMP, SYSTIMESTAMP)",
                                {**binds, "sa": row.get("subject_area"), "ia": row.get("is_active", "Y"),
                                 "st": _coerce_dt(row.get("start_time")), "et": _coerce_dt(row.get("end_time")),
                                 "cj": config_text(op["config"])})
                            affected = cur.rowcount
                        elif op["op"] == "update":
                            row = op.get("row") or {}
                            sql = (f"UPDATE {table} SET SUBJECT_AREA = :sa, IS_ACTIVE = :ia, START_TIME = :st, "
                                   "END_TIME = :et, CONFIG_JSON = :cj, LAST_UPD_DTTM = SYSTIMESTAMP "
                                   f"WHERE {_KEY_WHERE}")
                            b = {**binds, "sa": row.get("subject_area"), "ia": row.get("is_active", "Y"),
                                 "st": _coerce_dt(row.get("start_time")), "et": _coerce_dt(row.get("end_time")),
                                 "cj": config_text(op["config"])}
                            exp = _lock_token(op["expected_last_upd"]) if op.get("expected_last_upd") else None
                            if exp:
                                sql += f" AND {_LOCK_TEXT} = :exp"
                                b["exp"] = exp
                            cur.setinputsizes(cj=oracledb.CLOB)
                            cur.execute(sql, b)
                            affected = cur.rowcount
                            if affected == 0:
                                raise ConcurrencyError(_why_not_updated(cur, table, b, exp))
                        elif op["op"] == "delete":
                            cur.execute(f"DELETE FROM {table} WHERE {_KEY_WHERE}", binds)
                            affected = cur.rowcount
                            if affected == 0:
                                raise LookupError("row not found")
                        else:
                            raise ValueError(f"unknown op {op['op']!r}")
                        results.append({"ok": True, "affected": affected})
                    except Exception as exc:                          # noqa: BLE001
                        results.append({"ok": False, "affected": 0, "error": _friendly_ora(exc)})
                        if atomic:
                            raise
            conn.commit()
        except Exception:                                            # noqa: BLE001
            conn.rollback()
            if atomic:
                failed = len(results) - 1
                for i, r in enumerate(results):
                    if i != failed:
                        r.update({"ok": False, "affected": 0,
                                  "error": r.get("error") or "rolled back (another item failed)"})
                while len(results) < len(ops):
                    results.append({"ok": False, "affected": 0, "error": "not attempted (rolled back)"})
            else:
                raise
    return results


# the Oracle implementation under a name demo mode does not replace (it swaps bulk_write)
_oracle_bulk_write = bulk_write


def _friendly_ora(exc: Exception) -> str:
    msg = str(exc)
    if "ORA-00001" in msg:
        return "a config with this workflow / mapping / job already exists (ORA-00001)"
    return msg


def fetch_rows(keys: List[Dict[str, str]], *, connection: Optional[str] = None) -> List[Dict[str, Any]]:
    """Fetch several configs by key (fan-out across metadata DBs if no connection)."""
    out = []
    for k in keys:
        row = get_config(k["workflow_nm"], k["mapping_nm"], k["job_nm"], connection=connection)
        if row:
            row["last_upd_iso"] = _ts_str(row.get("last_upd_dttm"))
            out.append(row)
    return out


def list_all(*, framework: Optional[str] = None, connection: Optional[str] = None,
             search: Optional[str] = None, active_only: bool = False,
             max_rows: int = 5000) -> List[Dict[str, Any]]:
    """Every config row (bounded) for client-side filtering/paging in the Studio."""
    res = list_configs(search=search, active_only=active_only, framework=framework,
                       limit=max_rows, offset=0, connection=connection)
    for it in res.get("items", []):
        it["last_upd_iso"] = _ts_str(it.get("last_upd_dttm"))
    return res.get("items", [])


def _bumping(fn):
    import functools

    @functools.wraps(fn)
    def inner(*a, **k):
        try:
            return fn(*a, **k)
        finally:
            _WRITE_VERSION[0] += 1
    return inner


for _n in ("insert_config", "_update_config_one", "update_config", "delete_config"):
    if _n in globals():
        globals()[_n] = _bumping(globals()[_n])
