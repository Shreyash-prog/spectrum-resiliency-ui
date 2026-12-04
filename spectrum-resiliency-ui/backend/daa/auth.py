"""
Local accounts: registration, login, sessions, lockout.

Passwords are stored only as Argon2id hashes (argon2-cffi defaults: 64 MiB memory,
3 iterations, 4 lanes). Session cookies carry a random 32-byte token; the DB stores
sha256(token) so a dump of DAA_SESSIONS cannot be replayed.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHashError

from . import db
from .config import get_config

log = logging.getLogger("daa.auth")

_hasher = PasswordHasher()           # argon2id by default

GENERIC_LOGIN_ERROR = "Invalid email or password"


class AuthError(ValueError):
    """Message is safe to show to the user."""


@dataclass
class User:
    user_id: int
    email: str
    display_name: str
    is_active: bool
    must_change_pwd: bool
    role: str = "ANALYST"          # ANALYST or ADMIN

    @property
    def is_admin(self) -> bool:
        return self.role == "ADMIN"


# --------------------------------------------------------------------------- #
# Password helpers (pure functions, unit-tested without a DB)
# --------------------------------------------------------------------------- #

def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def validate_new_password(password: str) -> None:
    s = get_config().settings
    if len(password) < s.min_password_length:
        raise AuthError(f"Password must be at least {s.min_password_length} characters")
    if len(password) > 256:
        raise AuthError("Password is too long")


def validate_email(email: str) -> str:
    email = (email or "").strip().lower()
    if "@" not in email or len(email) > 254 or " " in email:
        raise AuthError("Enter a valid email address")
    if not domain_allowed(email):
        domains = [d.lower() for d in get_config().settings.allowed_email_domains]
        raise AuthError(f"Only {', '.join('@' + d for d in domains)} email addresses can use this tool")
    return email


def domain_allowed(email: str) -> bool:
    domains = [d.lower() for d in get_config().settings.allowed_email_domains]
    if not domains:
        return True
    return "@" in email and email.rsplit("@", 1)[1].lower() in domains


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# Registration
# --------------------------------------------------------------------------- #

def register(email: str, password: str, display_name: str) -> int:
    """Create an inactive account. Returns the new user_id."""
    email = validate_email(email)
    validate_new_password(password)
    display_name = (display_name or "").strip()[:100]
    if not display_name:
        raise AuthError("Enter a display name")
    pwd_hash = hash_password(password)
    with db.app_conn() as conn:
        if db.fetch_one(conn, "SELECT user_id FROM daa_users WHERE email = :e", {"e": email}):
            # Same message shape as success to avoid confirming which emails exist?
            # For an internal tool a clear message is more useful.
            raise AuthError("An account with that email already exists")
        user_id = db.insert_returning_id(
            conn,
            "INSERT INTO daa_users (email, display_name, password_hash, is_active, role, status) "
            "VALUES (:e, :n, :h, 'N', 'ANALYST', 'PENDING')",
            {"e": email, "n": display_name, "h": pwd_hash},
            "user_id",
        )
    log.info("Registered user %s (id %s), awaiting approval", email, user_id)
    return user_id


# --------------------------------------------------------------------------- #
# Login / sessions
# --------------------------------------------------------------------------- #

def login(email: str, password: str, ip: Optional[str]) -> str:
    """Verify credentials and return a new session token (to be set as a cookie)."""
    s = get_config().settings
    email = (email or "").strip().lower()
    if not domain_allowed(email):
        domains = [d.lower() for d in s.allowed_email_domains]
        raise AuthError(f"Only {', '.join('@' + d for d in domains)} accounts can sign in")
    with db.app_conn() as conn:
        row = db.fetch_one(
            conn,
            "SELECT user_id, password_hash, is_active, status, failed_attempts, locked_until "
            "FROM daa_users WHERE email = :e",
            {"e": email},
        )
        if not row:
            # Burn roughly the same time as a real verify so timing doesn't leak existence.
            verify_password(hash_password("x" * 16), password)
            raise AuthError(GENERIC_LOGIN_ERROR)

        locked_until = row["locked_until"]
        if locked_until and locked_until > datetime.now():
            raise AuthError(GENERIC_LOGIN_ERROR)

        if not verify_password(row["password_hash"], password):
            attempts = int(row["failed_attempts"] or 0) + 1
            lock = None
            if attempts >= s.lockout_attempts:
                lock = datetime.now() + timedelta(minutes=s.lockout_minutes)
                attempts = 0
                log.warning("Account %s locked for %s minutes", email, s.lockout_minutes)
            db.execute(conn, "UPDATE daa_users SET failed_attempts = :a, locked_until = :l WHERE user_id = :u",
                       {"a": attempts, "l": lock, "u": row["user_id"]})
            raise AuthError(GENERIC_LOGIN_ERROR)

        if row["is_active"] != "Y":
            if row.get("status") == "REJECTED":
                raise AuthError("This account was not approved. Contact an administrator if you think that is wrong.")
            raise AuthError("Your sign-up is waiting for an administrator to approve it.")

        token = secrets.token_urlsafe(32)
        expires = datetime.now() + timedelta(hours=s.session_hours)
        db.execute(conn, "UPDATE daa_users SET failed_attempts = 0, locked_until = NULL, "
                         "last_login_at = SYSTIMESTAMP WHERE user_id = :u", {"u": row["user_id"]})
        db.execute(conn, "INSERT INTO daa_sessions (token_hash, user_id, expires_at, ip_address) "
                         "VALUES (:t, :u, :x, :ip)",
                   {"t": _token_hash(token), "u": row["user_id"], "x": expires, "ip": (ip or "")[:45]})
    log.info("Login ok: %s", email)
    return token


def user_from_token(token: Optional[str]) -> Optional[User]:
    """Resolve a session cookie to a User, sliding the expiry. None if invalid/expired."""
    if not token:
        return None
    s = get_config().settings
    with db.app_conn() as conn:
        row = db.fetch_one(
            conn,
            "SELECT u.user_id, u.email, u.display_name, u.is_active, u.must_change_pwd, u.role, s.expires_at "
            "FROM daa_sessions s JOIN daa_users u ON u.user_id = s.user_id "
            "WHERE s.token_hash = :t",
            {"t": _token_hash(token)},
        )
        if not row:
            return None
        if row["expires_at"] < datetime.now() or row["is_active"] != "Y":
            db.execute(conn, "DELETE FROM daa_sessions WHERE token_hash = :t", {"t": _token_hash(token)})
            return None
        # Sliding expiry: extend if more than 10 minutes have passed since the last extension.
        new_exp = datetime.now() + timedelta(hours=s.session_hours)
        if new_exp - row["expires_at"] > timedelta(minutes=10):
            db.execute(conn, "UPDATE daa_sessions SET expires_at = :x WHERE token_hash = :t",
                       {"x": new_exp, "t": _token_hash(token)})
    return User(user_id=int(row["user_id"]), email=row["email"], display_name=row["display_name"],
                is_active=True, must_change_pwd=row["must_change_pwd"] == "Y", role=row.get("role") or "ANALYST")


def logout(token: Optional[str]) -> None:
    if not token:
        return
    with db.app_conn() as conn:
        db.execute(conn, "DELETE FROM daa_sessions WHERE token_hash = :t", {"t": _token_hash(token)})


def change_password(user_id: int, current: str, new: str) -> None:
    validate_new_password(new)
    with db.app_conn() as conn:
        row = db.fetch_one(conn, "SELECT password_hash FROM daa_users WHERE user_id = :u", {"u": user_id})
        if not row or not verify_password(row["password_hash"], current):
            raise AuthError("Current password is incorrect")
        db.execute(conn, "UPDATE daa_users SET password_hash = :h, must_change_pwd = 'N' WHERE user_id = :u",
                   {"h": hash_password(new), "u": user_id})
        # Log out every other session for this user.
        db.execute(conn, "DELETE FROM daa_sessions WHERE user_id = :u", {"u": user_id})


def purge_expired_sessions() -> int:
    with db.app_conn() as conn:
        return db.execute(conn, "DELETE FROM daa_sessions WHERE expires_at < SYSTIMESTAMP")


# --------------------------------------------------------------------------- #
# Administration (approve / reject sign-ups, roles)
# --------------------------------------------------------------------------- #

def list_users() -> list:
    with db.app_conn() as conn:
        rows = db.fetch_all(conn, "SELECT user_id, email, display_name, role, status, is_active, created_at, "
                                  "last_login_at, reviewed_at, reviewed_by_email, has_claude_token, conversations, questions "
                                  "FROM daa_v_users ORDER BY CASE status WHEN 'PENDING' THEN 0 ELSE 1 END, created_at DESC")
    return [{**r, "created_at": str(r["created_at"]), "last_login_at": str(r["last_login_at"]) if r["last_login_at"] else None,
             "reviewed_at": str(r["reviewed_at"]) if r["reviewed_at"] else None} for r in rows]


def set_status(admin_id: int, user_id: int, status: str) -> None:
    """APPROVED activates the account, REJECTED (or PENDING) deactivates it and ends its sessions."""
    if status not in ("APPROVED", "REJECTED", "PENDING"):
        raise AuthError("Unknown status")
    active = "Y" if status == "APPROVED" else "N"
    with db.app_conn() as conn:
        row = db.fetch_one(conn, "SELECT role FROM daa_users WHERE user_id = :u", {"u": user_id})
        if not row:
            raise AuthError("User not found")
        if user_id == admin_id and status != "APPROVED":
            raise AuthError("You cannot deactivate your own account")
        if row["role"] == "ADMIN" and status != "APPROVED" and _admin_count(conn, exclude=user_id) == 0:
            raise AuthError("This is the last active admin; promote someone else first")
        db.execute(conn, "UPDATE daa_users SET status = :s, is_active = :a, reviewed_by = :r, reviewed_at = SYSTIMESTAMP, "
                         "failed_attempts = 0, locked_until = NULL WHERE user_id = :u",
                   {"s": status, "a": active, "r": admin_id, "u": user_id})
        if active == "N":
            db.execute(conn, "DELETE FROM daa_sessions WHERE user_id = :u", {"u": user_id})
    log.info("Admin %s set user %s to %s", admin_id, user_id, status)


def set_role(admin_id: int, user_id: int, role: str) -> None:
    if role not in ("ANALYST", "ADMIN"):
        raise AuthError("Unknown role")
    with db.app_conn() as conn:
        row = db.fetch_one(conn, "SELECT role, is_active FROM daa_users WHERE user_id = :u", {"u": user_id})
        if not row:
            raise AuthError("User not found")
        if role == "ANALYST" and row["role"] == "ADMIN" and _admin_count(conn, exclude=user_id) == 0:
            raise AuthError("This is the last admin; promote someone else first")
        db.execute(conn, "UPDATE daa_users SET role = :r WHERE user_id = :u", {"r": role, "u": user_id})
    log.info("Admin %s set role of user %s to %s", admin_id, user_id, role)


def _admin_count(conn, exclude: int) -> int:
    row = db.fetch_one(conn, "SELECT COUNT(*) AS n FROM daa_users WHERE role = 'ADMIN' AND is_active = 'Y' "
                             "AND user_id <> :u", {"u": exclude})
    return int(row["n"]) if row else 0


def pending_count() -> int:
    with db.app_conn() as conn:
        row = db.fetch_one(conn, "SELECT COUNT(*) AS n FROM daa_users WHERE status = 'PENDING'")
    return int(row["n"]) if row else 0
