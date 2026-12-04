"""
In-memory replacements for the Oracle-backed stores (demo/test mode only).

``install()`` swaps the low-level functions of repository, auth_db and
oracle_metadata for fakes backed by Python dicts. Routers and services run
unmodified on top, so tests exercise the real request handling, validation,
permission checks and response shapes.

Seed data: sanitized copies of real EH + Ora2S3 configs (emails replaced,
GPG fingerprints replaced) spread across the DEV metadata connections, plus
a smaller QA/PROD copy, and demo users for every role.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import secrets
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import bcrypt

from ..utils.logger import get_logger

log = get_logger("demo")

_LOCK = threading.RLock()
# { (ENV, CONN): { (w,m,j): row } }
CONFIGS: Dict[tuple, Dict[tuple, Dict[str, Any]]] = {}
USERS: Dict[str, Dict[str, Any]] = {}
RESETS: Dict[str, Dict[str, Any]] = {}
AUDIT: List[Dict[str, Any]] = []
TABLES: Dict[tuple, List[Dict[str, Any]]] = {}

DEMO_PASSWORD = "Spectrum!Demo2026"


# ------------------------------------------------------------------ seeding

def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _parse_ts(v) -> Optional[datetime]:
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v).replace(" ", "T")[:19])
    except ValueError:
        return None


def _hash(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=4)).decode()


def seed() -> None:
    from ..config import settings
    with _LOCK:
        CONFIGS.clear(); USERS.clear(); RESETS.clear(); AUDIT.clear(); TABLES.clear()
        rows = json.loads((Path(__file__).parent / "seed_configs.json").read_text())
        envs = settings.databases
        dev_conns = [n for n, c in envs.get("DEV", {}).get("connections", {}).items() if c.get("is_metadata")]
        for i, r in enumerate(rows):
            row = _row_from_seed(r)
            # ~10% of rows live in the second DEV metadata DB (HR/DODS)
            cn = dev_conns[1] if len(dev_conns) > 1 and i % 10 == 3 else dev_conns[0]
            CONFIGS.setdefault(("DEV", cn), {})[_key(row)] = row
        for env in ("QA", "PROD"):
            conns = [n for n, c in envs.get(env, {}).get("connections", {}).items() if c.get("is_metadata")]
            if not conns:
                continue
            for i, r in enumerate(rows):
                if i % (3 if env == "QA" else 4):
                    continue
                row = _row_from_seed(r)
                row["last_upd_dttm"] = (row["last_upd_dttm"] or _now()) - timedelta(days=7)
                CONFIGS.setdefault((env, conns[0]), {})[_key(row)] = row
        _seed_tables(rows)
        pw = _hash(DEMO_PASSWORD)
        old = _now() - timedelta(days=10)
        for email, name, role, status, env_roles in (
            ("admin@cox.com", "Avery Admin", "admin", "active", None),
            ("editor@cox.com", "Eden Editor", "editor", "active", None),
            ("viewer@cox.com", "Vic Viewer", "viewer", "active", None),
            ("qa.editor@spectrum.com", "Quinn Scoped", "editor", "active", "DEV:EDITOR,QA:VIEWER"),
            ("pending.user@cox.com", "Pat Pending", "viewer", "pending", None),
            ("disabled.user@cox.com", "Dana Disabled", "editor", "disabled", None),
            ("jordan.smith@cox.com", "Jordan Smith", "editor", "active", None),     # an "old UI" user who moves on first sign-in
        ):
            USERS[email] = {
                "email": email, "password_hash": pw, "display_name": name, "role": role,
                "status": status, "created_at": old, "approved_at": old if status == "active" else None,
                "approved_by": "admin@cox.com" if status == "active" else None, "last_login": None,
                "last_password_change": old, "must_change_password": "N",
                "failed_login_count": 0, "lockout_until": None, "env_roles": env_roles,
                "must_migrate": "Y" if email == "jordan.smith@cox.com" else "N",
            }
    try:                                    # usage-analytics-v1: 30 days of activity + audit events
        from .usage_seed import seed as _seed_usage
        _seed_usage()
    except Exception:                       # noqa: BLE001 - analytics seed must never block the demo
        log.exception("usage seed failed")
    log.warning("DEMO MODE: seeded %d configs, %d users (password %s)",
                sum(len(v) for v in CONFIGS.values()), len(USERS), DEMO_PASSWORD)


def _row_from_seed(r: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "workflow_nm": r["workflow_nm"], "mapping_nm": r["mapping_nm"], "job_nm": r["job_nm"],
        "subject_area": r.get("subject_area") or "CHARTER", "is_active": r.get("is_active") or "Y",
        "start_time": _parse_ts(r.get("start_time")), "end_time": _parse_ts(r.get("end_time")),
        "run_id": r.get("run_id"), "config_text": json.dumps(r["config_json"], indent=2),
        "create_dttm": _parse_ts(r.get("create_dttm")) or _now(),
        "last_upd_dttm": _parse_ts(r.get("last_upd_dttm")) or _now(),
    }


def _key(row) -> tuple:
    return (row["workflow_nm"], row["mapping_nm"], row["job_nm"])


_COL_RE = re.compile(r"\b[A-Z]{1,6}\.([A-Z][A-Z0-9_]+)\b")


def _seed_tables(rows: List[Dict[str, Any]]) -> None:
    """Fake ALL_TAB_COLUMNS built from what the configs reference."""
    def add(schema, table, cols):
        if not schema or not table:
            return
        key = (schema.upper(), table.upper())
        existing = {c["column_name"] for c in TABLES.get(key, [])}
        lst = TABLES.setdefault(key, [])
        for c in cols:
            if c in existing:
                continue
            existing.add(c)
            if c.endswith(("_DT", "_DTTM", "_DATE")) or c in ("SNAPSHOT_DT",):
                dt = ("DATE", 7, None, None)
            elif c.endswith(("_KEY", "_ID", "_NBR", "_CNT", "_AMT", "_IND", "_QTY")):
                dt = ("NUMBER", 22, 18, 0)
            else:
                dt = ("VARCHAR2", 200, None, None)
            lst.append({"column_name": c, "data_type": dt[0], "nullable": c not in ("SNAPSHOT_DT",),
                        "data_length": dt[1], "data_precision": dt[2], "data_scale": dt[3]})

    for r in rows:
        cfg = r["config_json"]
        if cfg.get("mode") == "TABLE_TO_S3":
            t = (cfg.get("table_to_s3_config") or {}).get("source", {})
            fq = (t.get("table") or "").split(".")
            if len(fq) == 2:
                cols = [s.get("alias") for s in t.get("select_list") or [] if s.get("alias")]
                add(fq[0], fq[1], [c.upper() for c in cols] or ["SNAPSHOT_DT"])
            continue
        src, tgt, err = cfg.get("source") or {}, cfg.get("target") or {}, cfg.get("error") or {}
        cols = sorted(set(_COL_RE.findall(cfg.get("dq_sql") or "")) - {"ERROR_CODE", "ERROR_MSG", "DQ_STATUS"})
        cols = ["SNAPSHOT_DT"] + [c for c in cols if c != "SNAPSHOT_DT"] + ["CREATE_DT", "CREATE_BY"]
        add(src.get("schema"), src.get("table"), cols)
        add(tgt.get("schema"), tgt.get("table"), cols)
        add(err.get("schema"), err.get("table"), cols + ["ERROR_CODE", "ERROR_MSG", "ERR_CREATED_DTTM", "RUN_ID"])


# ------------------------------------------------------------------ repository fakes

def _store(connection: Optional[str]) -> Dict[tuple, Dict[str, Any]]:
    from ..database import _resolve_connection, get_current_env
    env = get_current_env()
    name, _ = _resolve_connection(env, connection)
    return CONFIGS.setdefault((env, name.upper()), {})


def _public(row: Dict[str, Any]) -> Dict[str, Any]:
    from ..services.repository import parse_config_text
    out = {k: v for k, v in row.items() if k != "config_text"}
    out["config_json"] = parse_config_text(row["config_text"])
    out["config_json_length"] = len(row["config_text"])
    return copy.deepcopy(out)


def _framework_of(row) -> str:
    m, j = row["mapping_nm"].lower(), row["job_nm"].lower()
    return "s3" if ("_s3" in m or "_s3" in j) else "eh"


def list_configs_one(*, search=None, active_only=False, framework=None, limit=500,
                     offset=0, connection=None) -> Dict[str, Any]:
    with _LOCK:
        rows = list(_store(connection).values())
    if active_only:
        rows = [r for r in rows if r["is_active"] == "Y"]
    if search:
        s = search.lower()
        rows = [r for r in rows if any(s in (r.get(k) or "").lower()
                                       for k in ("workflow_nm", "mapping_nm", "job_nm", "subject_area"))]
    fw = (framework or "all").lower()
    if fw in ("eh", "s3"):
        rows = [r for r in rows if _framework_of(r) == fw]
    rows.sort(key=lambda r: r["last_upd_dttm"], reverse=True)
    return {"total": len(rows), "items": [_public(r) for r in rows[offset: offset + limit]]}


def get_config_one(w, m, j, *, connection=None) -> Optional[Dict[str, Any]]:
    with _LOCK:
        row = _store(connection).get((w, m, j))
        return _public(row) if row else None


def insert_config(payload, config_json, *, connection=None):
    from ..services.repository import config_text
    res = bulk_write([{"op": "insert", "key": payload, "row": payload, "config": config_json}],
                     connection=connection)
    if not res[0]["ok"]:
        raise RuntimeError(res[0]["error"])
    del config_text
    return get_config_one(payload["workflow_nm"], payload["mapping_nm"], payload["job_nm"],
                          connection=connection)


def update_config_one(payload, config_json, *, connection=None):
    res = bulk_write([{"op": "update", "key": payload, "row": payload, "config": config_json}],
                     connection=connection)
    if not res[0]["ok"]:
        raise LookupError(res[0]["error"])
    return get_config_one(payload["workflow_nm"], payload["mapping_nm"], payload["job_nm"],
                          connection=connection)


def delete_config_one(w, m, j, *, connection=None) -> int:
    with _LOCK:
        return 1 if _store(connection).pop((w, m, j), None) else 0


def bulk_write(ops, *, connection=None, atomic=True):
    from ..services.repository import ConcurrencyError, _coerce_dt, _ts_str, config_text
    with _LOCK:
        store = _store(connection)
        snapshot = copy.deepcopy(store)
        results = []
        try:
            for op in ops:
                k = op["key"]
                key = (k["workflow_nm"], k["mapping_nm"], k["job_nm"])
                try:
                    if op["op"] == "insert":
                        if key in store:
                            raise RuntimeError("a config with this workflow / mapping / job already exists (ORA-00001)")
                        row = op.get("row") or {}
                        for name, val in zip(("workflow_nm", "mapping_nm", "job_nm"), key):
                            if len(val) > 200:
                                raise RuntimeError(f"ORA-12899: value too large for column {name.upper()}")
                        store[key] = {
                            "workflow_nm": key[0], "mapping_nm": key[1], "job_nm": key[2],
                            "subject_area": row.get("subject_area"), "is_active": row.get("is_active", "Y"),
                            "start_time": _coerce_dt(row.get("start_time")), "end_time": _coerce_dt(row.get("end_time")),
                            "run_id": None, "config_text": config_text(op["config"]),
                            "create_dttm": _now(), "last_upd_dttm": _now(),
                        }
                    elif op["op"] == "update":
                        cur = store.get(key)
                        if not cur or (op.get("expected_last_upd")
                                       and _ts_str(cur["last_upd_dttm"]) != op["expected_last_upd"]):
                            raise ConcurrencyError("row not found or changed by someone else since you loaded it")
                        row = op.get("row") or {}
                        cur.update({
                            "subject_area": row.get("subject_area"), "is_active": row.get("is_active", "Y"),
                            "start_time": _coerce_dt(row.get("start_time")), "end_time": _coerce_dt(row.get("end_time")),
                            "config_text": config_text(op["config"]),
                            "last_upd_dttm": datetime.now(),
                        })
                    elif op["op"] == "delete":
                        if not store.pop(key, None):
                            raise LookupError("row not found")
                    results.append({"ok": True, "affected": 1})
                except Exception as exc:                          # noqa: BLE001
                    results.append({"ok": False, "affected": 0, "error": str(exc)})
                    if atomic:
                        raise
        except Exception:                                         # noqa: BLE001
            store.clear(); store.update(snapshot)
            failed = len(results) - 1
            for i, r in enumerate(results):
                if i != failed:
                    r.update({"ok": False, "affected": 0, "error": r.get("error") or "rolled back (another item failed)"})
            while len(results) < len(ops):
                results.append({"ok": False, "affected": 0, "error": "not attempted (rolled back)"})
        return results


def dashboard_kpis() -> Dict[str, Any]:
    from ..database import get_current_env, list_metadata_connections
    rows = []
    with _LOCK:
        for cn in list_metadata_connections(get_current_env()):
            rows.extend(_store(cn).values())
    day = _now() - timedelta(days=1)
    subj: Dict[str, int] = {}
    for r in rows:
        subj[r.get("subject_area") or "(none)"] = subj.get(r.get("subject_area") or "(none)", 0) + 1
    rows.sort(key=lambda r: r["last_upd_dttm"], reverse=True)
    total = len(rows) or 1
    active = sum(1 for r in rows if r["is_active"] == "Y")
    upd = sum(1 for r in rows if r["last_upd_dttm"] > day and r["create_dttm"] <= day)
    return {
        "total": len(rows), "active": active, "inactive": len(rows) - active,
        "ins_24": sum(1 for r in rows if r["create_dttm"] > day), "upd_24": upd,
        "by_subject_area": subj,
        "recent_activity": [{"workflow_nm": r["workflow_nm"], "mapping_nm": r["mapping_nm"],
                             "job_nm": r["job_nm"], "is_active": r["is_active"],
                             "last_upd_dttm": r["last_upd_dttm"].isoformat(),
                             "create_dttm": r["create_dttm"].isoformat()} for r in rows[:10]],
        "health_score": min(100, int(active / total * 80 + (20 if upd else 0))),
    }


# ------------------------------------------------------------------ auth_db fakes

def get_user_by_email(email):
    with _LOCK:
        u = USERS.get((email or "").strip().lower())
        return dict(u) if u else None


def create_pending_user(email, display_name, password_hash):
    fail = os.environ.get("SO_DEMO_FAIL_SIGNUP")          # demo only: pretend the accounts database refuses the insert (e.g. ORA-01031), to try the queued-request path
    if fail:
        import oracledb
        raise oracledb.DatabaseError(f"{fail}: simulated")
    with _LOCK:
        USERS[email.lower()] = {
            "email": email.lower(), "password_hash": password_hash, "display_name": display_name,
            "role": "viewer", "status": "pending", "created_at": _now(), "approved_at": None,
            "approved_by": None, "last_login": None, "last_password_change": _now(),
            "must_change_password": "N", "failed_login_count": 0, "lockout_until": None, "env_roles": None}


def create_migrated_user(email, display_name, role, approver):
    from ..auth_db import ACTIVATION_PENDING_HASH
    create_pending_user(email, display_name, ACTIVATION_PENDING_HASH)
    with _LOCK:
        USERS[email.lower()].update({"status": "active", "role": role, "must_change_password": "Y",
                                     "approved_at": _now(), "approved_by": approver})


def create_active_user(email, display_name, password_hash, role, approver):
    if email.lower() in USERS:
        raise ValueError("ORA-00001: unique constraint violated")
    with _LOCK:
        USERS[email.lower()] = {
            "email": email.lower(), "password_hash": password_hash, "display_name": display_name, "role": role, "status": "active",
            "created_at": _now(), "approved_at": _now(), "approved_by": approver, "last_login": None, "last_password_change": _now(),
            "must_change_password": "N", "failed_login_count": 0, "lockout_until": None, "env_roles": None, "must_migrate": "N"}


def migrate_account(old_email, new_email, password_hash):
    with _LOCK:
        u = USERS.get(old_email.lower())
        if not u or u["status"] != "active" or new_email.lower() in USERS:
            return False
        del USERS[old_email.lower()]
        u.update({"email": new_email.lower(), "password_hash": password_hash, "last_password_change": _now() + timedelta(seconds=1),
                  "must_change_password": "N", "must_migrate": "N", "failed_login_count": 0, "lockout_until": None})
        USERS[new_email.lower()] = u
        return True


def update_password(email, password_hash, clear_must_change=True):
    with _LOCK:
        u = USERS.get(email.lower())
        if u:
            u.update({"password_hash": password_hash, "last_password_change": _now() + timedelta(seconds=1),
                      "must_change_password": "N" if clear_must_change else "Y",
                      "failed_login_count": 0, "lockout_until": None})


def is_locked_out(email):
    u = get_user_by_email(email)
    return bool(u and u.get("lockout_until") and u["lockout_until"] > _now())


def record_login_success(email, ip="", ua=""):
    with _LOCK:
        u = USERS.get(email.lower())
        if u:
            u.update({"last_login": _now(), "failed_login_count": 0, "lockout_until": None})
    audit(email, "LOGIN_SUCCESS", ip, ua)


def record_login_failure(email, ip, ua, reason):
    with _LOCK:
        u = USERS.get(email.lower())
        if u:
            u["failed_login_count"] += 1
            if u["failed_login_count"] >= 5:
                u["lockout_until"] = _now() + timedelta(minutes=15)
    audit(email, "LOGIN_FAILURE", ip, ua, reason)


def audit(email, action, ip="", ua="", details=""):
    with _LOCK:
        AUDIT.insert(0, {"ts": _now(), "email": email, "action": action, "ip_address": ip,
                         "user_agent": (ua or "")[:120], "details": details})
        del AUDIT[2000:]


def list_audit(limit=200):
    with _LOCK:
        return [dict(e) for e in AUDIT[:limit]]


def list_users(status=None):
    order = {"pending": 0, "active": 1}
    with _LOCK:
        rows = [dict(u) for u in USERS.values() if not status or u["status"] == status]
    rows.sort(key=lambda u: (order.get(u["status"], 2), -u["created_at"].timestamp()))
    keep = ["email", "display_name", "role", "status", "env_roles", "created_at",
            "approved_at", "approved_by", "last_login"]
    return [{k: u.get(k) for k in keep} for u in rows]


def approve_user(email, role, approver):
    with _LOCK:
        u = USERS.get(email.lower())
        if not u or u["status"] != "pending":
            return False
        u.update({"status": "active", "role": role, "approved_at": _now(), "approved_by": approver})
        return True


def change_role(email, role):
    with _LOCK:
        u = USERS.get(email.lower())
        if not u:
            return False
        u["role"] = role
        return True


def set_env_roles(email, env_roles):
    with _LOCK:
        u = USERS.get(email.lower())
        if not u:
            return False
        u["env_roles"] = env_roles or None
        return True


def set_status(email, new_status):
    with _LOCK:
        u = USERS.get(email.lower())
        if not u:
            return False
        u["status"] = new_status
        return True


def create_reset_token(email, created_by, valid_min=15):
    raw = secrets.token_urlsafe(32)
    with _LOCK:
        RESETS[hashlib.sha256(raw.encode()).hexdigest()] = {
            "email": email.lower(), "expires_at": _now() + timedelta(minutes=valid_min), "used": False}
    return raw


def consume_reset_token(raw):
    if not raw:
        return None
    with _LOCK:
        r = RESETS.get(hashlib.sha256(raw.encode()).hexdigest())
        if not r or r["used"] or r["expires_at"] < _now():
            return None
        r["used"] = True
        return r["email"]


# ------------------------------------------------------------------ oracle_metadata fakes

def list_schemas(connection=None, env=None):
    return sorted({s for s, _ in TABLES})


def list_tables(schema, connection=None, env=None):
    return sorted(t for s, t in TABLES if s == schema.upper())


def get_columns(schema, table, connection=None, env=None):
    return copy.deepcopy(TABLES.get((schema.upper(), table.upper()), []))


def get_primary_keys(schema, table, connection=None, env=None):
    cols = [c["column_name"] for c in TABLES.get((schema.upper(), table.upper()), [])]
    return [c for c in cols if c == "SNAPSHOT_DT" or c.endswith("_KEY")][:3]


def list_partitions(schema, table, connection=None, env=None):
    base = _now().date()
    return [f"P_{(base - timedelta(days=i)).strftime('%Y%m%d')}" for i in range(5)]


# ------------------------------------------------------------------ install

def install() -> None:
    from .. import auth_db
    from ..services import oracle_metadata, repository

    seed()
    repository._list_configs_one = list_configs_one
    repository._get_config_one = get_config_one
    repository.insert_config = insert_config
    repository._update_config_one = update_config_one
    repository._delete_config_one = delete_config_one
    repository.bulk_write = bulk_write
    repository.dashboard_kpis = dashboard_kpis

    for name in ("get_user_by_email", "create_pending_user", "create_migrated_user", "create_active_user",
                 "update_password", "is_locked_out", "record_login_success",
                 "record_login_failure", "audit", "list_audit", "list_users", "approve_user",
                 "change_role", "set_env_roles", "set_status", "create_reset_token",
                 "consume_reset_token", "migrate_account"):
        setattr(auth_db, name, globals()[name])
    auth_db.email_exists = lambda e: get_user_by_email(e) is not None
    auth_db.BCRYPT_ROUNDS = 4

    for name in ("list_schemas", "list_tables", "get_columns", "get_primary_keys", "list_partitions"):
        setattr(oracle_metadata, name, globals()[name])
    log.warning("DEMO MODE ACTIVE - in-memory stores, no Oracle. Never use in a real environment.")
