"""
Cox EH Framework -- Auth database access (Phase 2a).

Auth identity (users, password hashes, audit log) lives in DEDW.CHARTER,
decoupled from the per-environment data pool in app/database.py. Switching
COX_EH_ENV between DEV/QA/PROD does NOT change who you are.

Tables: CHARTER.APP_USERS, CHARTER.APP_PASSWORD_RESETS, CHARTER.APP_AUDIT_LOG
Created by patches-auth-v1/install_phase1.py.

Connection config precedence:
  1. COX_EH_AUTH_HOST / _PORT / _SERVICE / _USER / _PASSWORD env vars
  2. databases.yaml -> DEV -> connections -> DEDW (default for now)
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import bcrypt
import oracledb
import yaml

log = logging.getLogger("cox_eh.auth_db")

# -------------------------------------------------------------- module state
_pool: Optional[oracledb.ConnectionPool] = None


def _resolve_auth_dsn() -> Tuple[str, str, int, str, str]:
    user = os.environ.get("COX_EH_AUTH_USER")
    host = os.environ.get("COX_EH_AUTH_HOST")
    port = os.environ.get("COX_EH_AUTH_PORT")
    svc  = os.environ.get("COX_EH_AUTH_SERVICE")
    pw   = os.environ.get("COX_EH_AUTH_PASSWORD")

    if not all([user, host, svc, pw]):
        cfg_dir = os.environ.get(
            "COX_EH_CONFIG_DIR",
            os.path.expanduser("~/cox-eh/config"),
        )
        with open(os.path.join(cfg_dir, "databases.yaml")) as f:
            root = yaml.safe_load(f)
        conns = root["databases"]["DEV"]["connections"]

        # Always prefer DEDW by name; never silently pick DODS for auth.
        chosen = None
        for name, c in conns.items():
            if isinstance(c, dict) and name.strip().upper() == "DEDW":
                chosen = c
                break
        if chosen is None:
            for name, c in conns.items():
                if isinstance(c, dict) and c.get("is_metadata"):
                    chosen = c
                    break
        if chosen is None:
            raise RuntimeError(
                "Could not find DEDW or is_metadata connection in databases.yaml. "
                "Set COX_EH_AUTH_HOST/_PORT/_SERVICE/_USER/_PASSWORD explicitly."
            )

        user = user or chosen["user"]
        host = host or chosen["host"]
        port = port or chosen["port"]
        svc  = svc  or chosen["service_name"]
        if not pw:
            pw = os.environ.get(chosen.get("password_env", "ORA_DEV_PASSWORD"))

    if not pw:
        raise RuntimeError("Auth DB password not resolvable from env or YAML.")

    return user, host, int(port or 1521), svc, pw


def get_pool() -> oracledb.ConnectionPool:
    global _pool
    if _pool is not None:
        return _pool
    user, host, port, svc, pw = _resolve_auth_dsn()
    dsn = oracledb.makedsn(host, port, service_name=svc)
    log.info("auth_db: creating pool to %s:%s/%s as %s", host, port, svc, user)
    _pool = oracledb.create_pool(
        user=user, password=pw, dsn=dsn,
        min=1, max=3, increment=1, timeout=60,
    )
    return _pool


def _conn():
    return get_pool().acquire()


# -------------------------------------------------------------- constants
ROLES = ("admin", "editor", "viewer")
STATUSES = ("pending", "active", "disabled")
BCRYPT_ROUNDS = 12

EMAIL_LOCAL_RE = re.compile(r"^[a-z0-9._%+\-]+$", re.IGNORECASE)
# Placeholder hash for accounts migrated from access_control.yaml: no
# password verifies against it, so the user must activate via a reset link.
ACTIVATION_PENDING_HASH = "!ACTIVATION_PENDING"


def allowed_domains() -> List[str]:
    """Corporate domains allowed to sign up (access_control.allowed_domains)."""
    try:
        from .config import settings
        doms = [d.lower() for d in settings.access_control.get("allowed_domains", []) or []]
    except Exception:                                          # noqa: BLE001
        doms = []
    return doms or ["cox.com"]


def validate_email(email: str) -> bool:
    e = (email or "").strip().lower()
    if e.count("@") != 1:
        return False
    local, domain = e.split("@")
    return bool(EMAIL_LOCAL_RE.match(local)) and domain in allowed_domains()


def has_usable_password(row: Dict[str, Any]) -> bool:
    h = (row or {}).get("password_hash") or ""
    return bool(h) and h != ACTIVATION_PENDING_HASH


# -------------------------------------------------------------- password ops
def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode(), bcrypt.gensalt(rounds=BCRYPT_ROUNDS)).decode()


def verify_password(plain: str, hashed: str) -> bool:
    if not hashed or not plain:
        return False
    try:
        return bcrypt.checkpw(plain.encode(), hashed.encode())
    except (ValueError, TypeError):
        return False


def validate_password_strength(password: str, email: str = "",
                               display_name: str = "") -> Dict[str, Any]:
    """Returns {ok, score, issues[], suggestions[]}."""
    issues: List[str] = []
    if len(password) < 12:
        issues.append("Must be at least 12 characters")
    if not any(c.isupper() for c in password):
        issues.append("Must include an uppercase letter")
    if not any(c.islower() for c in password):
        issues.append("Must include a lowercase letter")
    if not any(c.isdigit() for c in password):
        issues.append("Must include a digit")
    if not any(c in "!@#$%^&*()-_=+[]{}|;:'\",.<>/?\\`~" for c in password):
        issues.append("Must include a symbol")

    if email:
        local = email.split("@", 1)[0].lower()
        if local and len(local) >= 3 and local in password.lower():
            issues.append("Cannot contain your email username")
    if display_name and len(display_name) >= 3:
        # split on spaces; reject any token >= 3 chars found in password
        for token in display_name.lower().split():
            if len(token) >= 3 and token in password.lower():
                issues.append("Cannot contain your display name")
                break

    score = 4
    suggestions: List[str] = []
    try:
        from zxcvbn import zxcvbn
        z = zxcvbn(password, user_inputs=[email, display_name] if (email or display_name) else None)
        score = z.get("score", 0)
        feedback = z.get("feedback", {}) or {}
        if feedback.get("warning"):
            issues.append(feedback["warning"])
        suggestions = feedback.get("suggestions", []) or []
    except ImportError:
        # zxcvbn not installed -- fall back to rule-only validation
        pass

    if score < 3 and not any("too weak" in i for i in issues):
        issues.append("Password is too weak; pick something less guessable")

    return {
        "ok": (not issues) and score >= 3,
        "score": score,
        "issues": issues,
        "suggestions": suggestions,
    }


# -------------------------------------------------------------- user CRUD
USER_COLS = ["email", "password_hash", "display_name", "role", "status",
             "created_at", "approved_at", "approved_by", "last_login",
             "last_password_change", "must_change_password",
             "failed_login_count", "lockout_until",
             "env_roles"]


def _to_dict(row) -> Dict[str, Any]:
    if row is None:
        return None
    return dict(zip(USER_COLS, row))


def get_user_by_email(email: str) -> Optional[Dict[str, Any]]:
    e = (email or "").strip().lower()
    if not e:
        return None
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT {','.join(USER_COLS)} FROM CHARTER.APP_USERS "
            f"WHERE LOWER(email) = :e",
            {"e": e},
        )
        return _to_dict(cur.fetchone())


def email_exists(email: str) -> bool:
    return get_user_by_email(email) is not None


def create_pending_user(email: str, display_name: str, password_hash: str) -> None:
    e = email.strip().lower()
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO CHARTER.APP_USERS
                (email, password_hash, display_name, role, status,
                 must_change_password, last_password_change)
            VALUES
                (:e, :h, :n, 'viewer', 'pending', 'N', SYSTIMESTAMP)
        """, {"e": e, "h": password_hash, "n": display_name[:200]})
        conn.commit()


def update_password(email: str, password_hash: str, clear_must_change: bool = True) -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""
            UPDATE CHARTER.APP_USERS
               SET password_hash = :h,
                   last_password_change = SYSTIMESTAMP,
                   must_change_password = :mcp,
                   failed_login_count = 0,
                   lockout_until = NULL
             WHERE LOWER(email) = LOWER(:e)
        """, {"h": password_hash, "e": email,
              "mcp": "N" if clear_must_change else "Y"})
        conn.commit()


# -------------------------------------------------------------- rate limit + audit
def is_locked_out(email: str) -> bool:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT lockout_until FROM CHARTER.APP_USERS "
            "WHERE LOWER(email) = LOWER(:e)",
            {"e": email},
        )
        row = cur.fetchone()
    if not row or not row[0]:
        return False
    return row[0] > datetime.now()


def record_login_success(email: str, ip: str = "", ua: str = "") -> None:
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""
            UPDATE CHARTER.APP_USERS
               SET last_login = SYSTIMESTAMP,
                   failed_login_count = 0,
                   lockout_until = NULL
             WHERE LOWER(email) = LOWER(:e)
        """, {"e": email})
        cur.execute("""
            INSERT INTO CHARTER.APP_AUDIT_LOG
                (audit_id, email, action, ip_address, user_agent)
            VALUES
                (CHARTER.APP_AUDIT_SEQ.NEXTVAL, :e, 'LOGIN_SUCCESS', :ip, :ua)
        """, {"e": email, "ip": ip[:45], "ua": ua[:500]})
        conn.commit()


def record_login_failure(email: str, ip: str, ua: str, reason: str) -> None:
    """Increment fail count and (if threshold reached) set lockout."""
    threshold = int(os.environ.get("COX_EH_LOGIN_RATE_LIMIT", "5"))
    lockout_min = int(os.environ.get("COX_EH_LOGIN_LOCKOUT_MIN", "15"))
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""
            UPDATE CHARTER.APP_USERS
               SET failed_login_count = failed_login_count + 1,
                   lockout_until = CASE
                     WHEN failed_login_count + 1 >= :thr
                       THEN SYSTIMESTAMP + NUMTODSINTERVAL(:lock_min, 'MINUTE')
                     ELSE lockout_until
                   END
             WHERE LOWER(email) = LOWER(:e)
        """, {"e": email, "thr": threshold, "lock_min": lockout_min})
        cur.execute("""
            INSERT INTO CHARTER.APP_AUDIT_LOG
                (audit_id, email, action, ip_address, user_agent, details)
            VALUES
                (CHARTER.APP_AUDIT_SEQ.NEXTVAL, :e, 'LOGIN_FAILURE', :ip, :ua, :d)
        """, {"e": email, "ip": ip[:45], "ua": ua[:500], "d": reason[:2000]})
        conn.commit()


def audit(email: Optional[str], action: str,
          ip: str = "", ua: str = "", details: str = "") -> None:
    try:                                                              # audit text never carries a credential (app/security/logs.py)
        from .security import logs as _sec_logs
        details = _sec_logs.scrub_detail(details)
    except Exception:                                                  # noqa: BLE001
        pass
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO CHARTER.APP_AUDIT_LOG
                (audit_id, email, action, ip_address, user_agent, details)
            VALUES
                (CHARTER.APP_AUDIT_SEQ.NEXTVAL, :e, :a, :ip, :ua, :d)
        """, {"e": (email or "")[:200] or None,
              "a": action[:50],
              "ip": (ip or "")[:45],
              "ua": (ua or "")[:500],
              "d": (details or "")[:2000]})
        conn.commit()


# -------------------------------------------------------------- admin ops
def list_users(status: Optional[str] = None) -> List[Dict[str, Any]]:
    sql = """SELECT email, display_name, role, status, env_roles, created_at,
                    approved_at, approved_by, last_login
             FROM CHARTER.APP_USERS"""
    params = {}
    if status:
        sql += " WHERE status = :s"
        params["s"] = status
    sql += " ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'active' THEN 1 ELSE 2 END, created_at DESC"
    cols = ["email","display_name","role","status","env_roles","created_at",
            "approved_at","approved_by","last_login"]
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
    return [dict(zip(cols, r)) for r in rows]


def approve_user(email: str, role: str, approver: str) -> bool:
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""
            UPDATE CHARTER.APP_USERS
               SET status = 'active', role = :r,
                   approved_at = SYSTIMESTAMP, approved_by = :a
             WHERE LOWER(email) = LOWER(:e) AND status = 'pending'
        """, {"r": role, "a": approver[:200], "e": email})
        affected = cur.rowcount
        conn.commit()
    return affected > 0


def change_role(email: str, role: str) -> bool:
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""
            UPDATE CHARTER.APP_USERS SET role = :r
             WHERE LOWER(email) = LOWER(:e)
        """, {"r": role, "e": email})
        affected = cur.rowcount
        conn.commit()
    return affected > 0

# env-roles-phase2: per-env role grants.
def set_env_roles(email: str, env_roles: Optional[str]) -> bool:
    """Set CHARTER.APP_USERS.ENV_ROLES for a user.

    `env_roles` is a CSV of ENV:ROLE pairs, e.g. 'DEV:VIEWER,QA:VIEWER'.
    Pass None or empty string to clear (user inherits global ROLE).
    Returns True if a row was updated.
    """
    e = (email or "").strip().lower()
    if not e:
        return False
    # Normalize empty string to NULL — the access check treats both the same
    # way ("inherit"), but NULL is the canonical "no grant" state.
    value = env_roles.strip() if env_roles else None
    if value == "":
        value = None
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE CHARTER.APP_USERS SET ENV_ROLES = :v "
            "WHERE LOWER(email) = :e",
            {"v": value, "e": e},
        )
        conn.commit()
        return cur.rowcount > 0


def set_status(email: str, new_status: str) -> bool:
    if new_status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""
            UPDATE CHARTER.APP_USERS SET status = :s
             WHERE LOWER(email) = LOWER(:e)
        """, {"s": new_status, "e": email})
        affected = cur.rowcount
        conn.commit()
    return affected > 0


# -------------------------------------------------------------- password reset
def create_migrated_user(email: str, display_name: str, role: str, approver: str) -> None:
    """Onboard a user who previously signed in via access_control.yaml.

    The account is active with its YAML role but has no usable password;
    the admin hands the user a one-time activation (reset) link.
    """
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO CHARTER.APP_USERS
                (email, password_hash, display_name, role, status,
                 must_change_password, last_password_change, approved_at, approved_by)
            VALUES
                (:e, :h, :n, :r, 'active', 'Y', SYSTIMESTAMP, SYSTIMESTAMP, :a)
        """, {"e": email.strip().lower(), "h": ACTIVATION_PENDING_HASH,
              "n": display_name[:200], "r": role, "a": approver[:200]})
        conn.commit()


def create_active_user(email: str, display_name: str, password_hash: str, role: str, approver: str) -> None:
    """Create an ACTIVE account for a request that was queued in Spectrum's store (the person's own password hash, already bcrypt).
    The same kind of INSERT as create_migrated_user, but the person keeps the password they chose and is not forced to change it."""
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO CHARTER.APP_USERS
                (email, password_hash, display_name, role, status,
                 must_change_password, last_password_change, approved_at, approved_by)
            VALUES
                (:e, :h, :n, :r, 'active', 'N', SYSTIMESTAMP, SYSTIMESTAMP, :a)
        """, {"e": email.strip().lower(), "h": password_hash, "n": (display_name or "")[:200], "r": role, "a": approver[:200]})
        conn.commit()


def migrate_account(old_email: str, new_email: str, password_hash: str) -> bool:
    """Rename an active account to its new (Spectrum) email and set the password chosen during the move.
    Role, environment roles and approval history stay on the account. Returns False if no active row matched.

    The email is the key other tables point at (password resets, audit ...) and Oracle cannot cascade a key change, so the account is renamed by
    copy -> re-point the child rows -> remove the old row, in ONE transaction (app/auth_rename.py). A failure leaves everything as it was."""
    from . import auth_rename
    with _conn() as conn:
        return auth_rename.rename(conn, old_email, new_email, password_hash)


def create_reset_token(email: str, created_by: str, valid_min: int = 15) -> str:
    """Create a single-use token. Returns the RAW token (caller shows it once)."""
    raw = secrets.token_urlsafe(32)
    tok_hash = hashlib.sha256(raw.encode()).hexdigest()
    expires = datetime.now() + timedelta(minutes=valid_min)
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO CHARTER.APP_PASSWORD_RESETS
                (token_hash, email, expires_at, created_by)
            VALUES
                (:h, :e, :exp, :cb)
        """, {"h": tok_hash, "e": email.lower(),
              "exp": expires, "cb": created_by[:200]})
        conn.commit()
    return raw


def consume_reset_token(raw_token: str) -> Optional[str]:
    """Validate + mark used. Returns the email tied to the token, or None."""
    if not raw_token:
        return None
    tok_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT email FROM CHARTER.APP_PASSWORD_RESETS
            WHERE token_hash = :h
              AND used_at IS NULL
              AND expires_at > SYSTIMESTAMP
        """, {"h": tok_hash})
        row = cur.fetchone()
        if not row:
            return None
        email = row[0]
        cur.execute("""
            UPDATE CHARTER.APP_PASSWORD_RESETS SET used_at = SYSTIMESTAMP
             WHERE token_hash = :h
        """, {"h": tok_hash})
        conn.commit()
    return email


def list_audit(limit: int = 200) -> List[Dict[str, Any]]:
    """Recent auth audit events, newest first (Oracle 11g-safe ROWNUM)."""
    cols = ["ts", "email", "action", "ip_address", "user_agent", "details"]
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(f"""
            SELECT {','.join(cols)} FROM (
                SELECT {','.join(cols)} FROM CHARTER.APP_AUDIT_LOG
                ORDER BY audit_id DESC
            ) WHERE ROWNUM <= :n
        """, {"n": int(limit)})
        rows = cur.fetchall()
    return [dict(zip(cols, r)) for r in rows]
