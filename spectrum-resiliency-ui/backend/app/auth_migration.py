"""Moving existing users from their old Cox sign-in to their Spectrum email.

Flow: a person signs in with their old Cox ID (an email such as jordan.smith@cox.com, or just "jordan.smith") and
their existing password. If that account exists, is active and the password is right, and the account is due to
move, no session is issued. Instead the server answers 409 with a single-use migration ticket (15 minutes). The
person then gives their Spectrum email and a new password; the account (role, environment roles, history) is renamed
to the Spectrum email, everything they own in Spectrum (chats, reports, Jira token, Claude usage and cap, saved views,
Data Analysis Agent link) moves with it, and they are signed in. From then on the old Cox ID points them to the
Spectrum email.

Settings (environment):
  SO_MIGRATE_FROM_DOMAINS   domains whose accounts must move; default "cox.com" in LIVE, none in DEMO
                            (the demo seeds one flagged "old UI" user instead, so the demo personas stay as they are)
  SO_SPECTRUM_DOMAINS       domains accepted as the new email; default "spectrum.com,charter.com"
  SO_MIGRATE_OTHER_DOMAINS  1 also moves accounts on any other domain; default 0 (only SO_MIGRATE_FROM_DOMAINS move)
  SO_MOVE_REQUIRES_APPROVAL 1 queues each move for an administrator (Admin > Users > Recent moves); default off
See docs/auth-email-constraint.md for the rest (audit rewrite, rate limits, what a failed Spectrum half does).
"""
from __future__ import annotations

import logging
import re
import secrets
import time
import uuid
from typing import Any, Dict, List, Optional

import jwt

from .platform import store

TICKET_MIN = 15
_EMAIL = re.compile(r"^[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}$")


def _demo() -> bool:
    import os
    return os.environ.get("SO_DEMO") == "1" or os.environ.get("COX_EH_DEMO") == "1"


def from_domains() -> List[str]:
    """Domains whose accounts must move. Unset OR empty means the default (cox.com live, nobody in the demo): an empty line copied
    into .env must not silently switch the move off. To switch it off on purpose, set the value to 'none'."""
    import os
    raw = (os.environ.get("SO_MIGRATE_FROM_DOMAINS") or "").strip()
    if not raw:
        raw = "" if _demo() else "cox.com"
    if raw.lower() in ("none", "off", "no", "false", "0"):
        return []
    return [d.strip().lower().lstrip("@") for d in raw.split(",") if d.strip()]


def spectrum_domains() -> List[str]:
    import os
    raw = os.environ.get("SO_SPECTRUM_DOMAINS", "spectrum.com,charter.com")
    return [d.strip().lower().lstrip("@") for d in raw.split(",") if d.strip()]


def normalize_login_id(value: str) -> str:
    """'Jordan.Smith' -> 'jordan.smith@cox.com' (first migrate-from domain, else cox.com); emails are lower-cased."""
    v = (value or "").strip().lower()
    if v and "@" not in v:
        v = f"{v}@{(from_domains() or ['cox.com'])[0]}"
    return v


def valid_email(value: str) -> bool:
    return bool(_EMAIL.match(value or ""))


def migration_reason(row: Optional[Dict[str, Any]]) -> str:
    """Why this account is (or is not) asked to move: '' when it is not. Used by needs_migration, /auth/me and `bin/so doctor`."""
    if not row:
        return ""
    if (str(row.get("must_migrate") or "N")).strip().upper() == "Y":
        return "the account is flagged must_migrate"
    email = (row.get("email") or "").strip().lower()
    if "@" not in email:
        return ""
    dom = email.rsplit("@", 1)[1]
    fd = from_domains()
    if dom in fd:
        return f"its domain @{dom} is in SO_MIGRATE_FROM_DOMAINS"
    # other non-Spectrum domains (break-glass or service accounts, say) move only when the administrator opts in with SO_MIGRATE_OTHER_DOMAINS=1
    if fd and dom not in spectrum_domains() and (os_env("SO_MIGRATE_OTHER_DOMAINS") or "0").strip() == "1":
        return f"its domain @{dom} is not a Spectrum domain and SO_MIGRATE_OTHER_DOMAINS=1"
    return ""


def os_env(name: str) -> str:
    import os
    return os.environ.get(name, "")


def needs_migration(row: Optional[Dict[str, Any]]) -> bool:
    return bool(migration_reason(row))


def move_offer(email: str, name: str = "") -> Dict[str, Any]:
    """The body of a move step: a single-use ticket plus what the screen needs (also the 409 body of a Cox-ID sign-in)."""
    doms = spectrum_domains()
    return {"code": "MIGRATE", "ticket": issue_ticket(email), "old_email": email, "name": name or "", "domains": doms,
            "suggested": f"{email.split('@', 1)[0]}@{doms[0]}" if doms else "",
            "message": "Welcome to Spectrum Resiliency UI. Move your account to your Spectrum email and set a new password to continue."}


def moved_to(old_email: str) -> Optional[str]:
    r = store.one("SELECT new_email FROM so_account_moves WHERE old_email = ?", ((old_email or "").lower(),))
    return r["new_email"] if r else None


def mask(email: str) -> str:
    local, _, dom = email.partition("@")
    return f"{local[:1]}{'•' * max(2, min(6, len(local) - 1))}@{dom}"


# ------------------------------------------------------------------ ticket

def issue_ticket(old_email: str) -> str:
    from .auth import _algorithm, _secret
    now = int(time.time())
    return jwt.encode({"sub": old_email, "purpose": "migrate", "iat": now, "exp": now + TICKET_MIN * 60, "jti": uuid.uuid4().hex}, _secret(), algorithm=_algorithm())


def read_ticket(ticket: str) -> Dict[str, Any]:
    from .auth import _algorithm, _secret
    try:
        claims = jwt.decode(ticket or "", _secret(), algorithms=[_algorithm()])
    except jwt.ExpiredSignatureError:
        raise ValueError("That sign-in has expired. Sign in again with your Cox ID to continue.")
    except jwt.PyJWTError:
        raise ValueError("That sign-in could not be verified. Sign in again with your Cox ID.")
    if claims.get("purpose") != "migrate" or store.is_revoked(claims.get("jti")):
        raise ValueError("That sign-in was already used. Sign in again with your Cox ID.")
    return claims


def spend_ticket(claims: Dict[str, Any]) -> None:
    store.revoke(claims["jti"], float(claims.get("exp") or time.time() + TICKET_MIN * 60))


# ------------------------------------------------------------------ move

log = logging.getLogger("so.auth_migration")

# What a move carries over. NOT a hand-written list: the app store is read (PRAGMA table_info) and every TEXT column that holds a person's email
# is moved: owner / actor / email / so_email / *_email / *_by / by / *_owner. A new table with such a column is covered the day it is created;
# tests/test_so_auth_move_data.py fails when a TEXT column of the real schema looks like an owner but is neither moved nor listed in _NOT_AN_OWNER.
_OWNER_COL = re.compile(r"^(owner|actor|email|so_email|user_email|.+_email|.+_by|by|.+_owner)$")
_SKIP_TABLES = {"so_account_moves", "so_access_requests", "so_move_pending", "so_move_requests"}   # these describe the move itself, or a request about another person
_NOT_AN_OWNER: Dict[str, str] = {}                                      # (table.column -> why) for TEXT columns that match the pattern but are not people
_SAFE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MOVE_DDL = (
    "CREATE TABLE IF NOT EXISTS so_move_pending (old_email TEXT PRIMARY KEY, new_email TEXT NOT NULL, state TEXT NOT NULL, created_at REAL NOT NULL, "
    "updated_at REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, ip TEXT, done_at REAL)",
    "CREATE INDEX IF NOT EXISTS ix_so_move_pending_new ON so_move_pending (new_email, state)",
    "CREATE TABLE IF NOT EXISTS so_move_requests (id INTEGER PRIMARY KEY AUTOINCREMENT, old_email TEXT NOT NULL, new_email TEXT NOT NULL, "
    "password_hash TEXT NOT NULL, created_at REAL NOT NULL, status TEXT NOT NULL DEFAULT 'pending', decided_by TEXT, decided_at REAL, reason TEXT, ip TEXT)",
    "CREATE INDEX IF NOT EXISTS ix_so_move_requests ON so_move_requests (status, new_email)",
)


def ensure_tables() -> None:
    for ddl in _MOVE_DDL:
        store.exec_(ddl)
    with store.conn() as c:                                             # so_account_moves.old_hash: added to a table that already exists
        if "old_hash" not in [r[1] for r in c.execute("PRAGMA table_info(so_account_moves)").fetchall()]:
            c.execute("ALTER TABLE so_account_moves ADD COLUMN old_hash TEXT")


_UPSERT_MOVE = ("INSERT INTO so_account_moves (old_email, new_email, moved_at) VALUES (?,?,?) "
                "ON CONFLICT(old_email) DO UPDATE SET new_email = excluded.new_email, moved_at = excluded.moved_at")


def owner_columns(c) -> List[tuple]:
    """(table, column) pairs of the app store (the connection `c`) that hold a person's email. Read from the live schema, never hand-listed."""
    out: List[tuple] = []
    for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall():
        if t in _SKIP_TABLES or not _SAFE_NAME.match(t):
            continue
        for row in c.execute(f"PRAGMA table_info({t})").fetchall():
            col, typ = str(row[1]), str(row[2] or "").upper()
            if _SAFE_NAME.match(col) and typ.startswith("TEXT") and _OWNER_COL.match(col) and f"{t}.{col}" not in _NOT_AN_OWNER:
                out.append((t, col))
    return out


def move_spectrum_data(old: str, new: str) -> Dict[str, int]:
    """Everything the person owns in Spectrum follows them, and so does their usage history (audit rows, query log, approvals), in ONE transaction:
    nothing is lost and nothing is double counted. UPDATE OR IGNORE: a row whose key would collide with one that already exists under the new email
    stays under the old email (reported in the result as 'kept:<table>.<column>') instead of failing the whole move."""
    old, new = (old or "").strip().lower(), (new or "").strip().lower()
    moved: Dict[str, int] = {}
    with store.conn() as c:                                 # one transaction: a failure part-way leaves nothing half moved
        c.execute("BEGIN IMMEDIATE")
        try:
            for table, col in owner_columns(c):
                n = c.execute(f"UPDATE OR IGNORE {table} SET {col} = ? WHERE {col} = ?", (new, old)).rowcount
                if n:
                    moved[f"{table}.{col}"] = n
                left = c.execute(f"SELECT COUNT(*) FROM {table} WHERE {col} = ?", (old,)).fetchone()[0]
                if left:
                    moved[f"kept:{table}.{col}"] = left
            c.execute(_UPSERT_MOVE, (old, new, time.time()))
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
    moved.update(move_daa_user(old, new))
    return moved


def move_daa_user(old: str, new: str) -> Dict[str, int]:
    """The Data Analysis Agent's own account row (daa_users.email): it finds the person's Claude token by this email, so it must follow the move,
    otherwise the next question would create a second DAA account and the old files and chats would be unreachable."""
    try:
        from .daa_bridge import store as ds
        with ds.app_conn() as c:
            row_old = ds.fetch_one(c, "SELECT user_id FROM daa_users WHERE email = :e", {"e": old})
            if not row_old:
                return {}
            if ds.fetch_one(c, "SELECT user_id FROM daa_users WHERE email = :e", {"e": new}):
                return {"kept:daa_users.email": 1}          # a DAA account already exists under the new email: never merge silently
            ds.execute(c, "UPDATE daa_users SET email = :n WHERE user_id = :u", {"n": new, "u": row_old["user_id"]})
            return {"daa_users.email": 1}
    except ImportError:
        return {}


# ------------------------------------------------------------------ the move as a whole (durable, retryable)
# The accounts database (Oracle) and Spectrum's own store (SQLite) cannot share a transaction. So the move is written down BEFORE Oracle commits
# (so_move_pending: 'started'), becomes 'pending' the moment Oracle has the new account, and 'done' when the Spectrum data has followed. A failure
# of the Spectrum half never fails the move: it is retried at the person's next sign-in, when /auth/me runs, and by `bin/so move-repair <old>`.

def begin_move(old: str, new: str, ip: str = "") -> None:
    ensure_tables()
    now = time.time()
    store.exec_("INSERT OR REPLACE INTO so_move_pending (old_email, new_email, state, created_at, updated_at, attempts, ip) VALUES (?,?,'started',?,?,0,?)",
                (old, new, now, now, (ip or "")[:64]))


def abort_move(old: str) -> None:
    store.exec_("DELETE FROM so_move_pending WHERE old_email = ? AND state = 'started'", (old,))


def oracle_moved(old: str, new: str, old_hash: str = "") -> None:
    """The accounts database has the new account: the old Cox ID now points to it, and the Spectrum data move is pending.
    `old_hash` (the bcrypt hash of the password the Cox ID had, never the password) lets the old ID be explained only to someone who still knows it."""
    ensure_tables()
    now = time.time()
    store.exec_("UPDATE so_move_pending SET state = 'pending', updated_at = ? WHERE old_email = ?", (now, old))
    store.exec_(_UPSERT_MOVE, (old, new, now))
    if old_hash:
        store.exec_("UPDATE so_account_moves SET old_hash = ? WHERE old_email = ?", (old_hash, old))


def proves_old_account(old: str, new: str, password: str) -> bool:
    """True when `password` is one the person has for this Cox ID (the one it had before the move) or for the Spectrum account it moved to. Only then is
    the Cox ID told that it has moved: to anyone else it is just an unknown sign-in."""
    from . import auth_db
    ensure_tables()
    r = store.one("SELECT old_hash FROM so_account_moves WHERE old_email = ?", ((old or "").lower(),))
    if r and r.get("old_hash") and auth_db.verify_password(password, r["old_hash"]):
        return True
    try:
        row = auth_db.get_user_by_email(new)
    except Exception:                                                  # noqa: BLE001
        row = None
    return bool(row and auth_db.verify_password(password, row.get("password_hash") or ""))


def run_data_move(old: str, new: str) -> Dict[str, Any]:
    """Move the Spectrum-side data (idempotent). Success marks the move done; a failure is recorded (error type only) and left for a retry."""
    try:
        moved = move_spectrum_data(old, new)
    except Exception as exc:                                   # noqa: BLE001
        log.exception("moving Spectrum data failed old=%s new=%s", old, new)
        try:
            store.exec_("UPDATE so_move_pending SET attempts = attempts + 1, last_error = ?, updated_at = ? WHERE old_email = ?",
                        (type(exc).__name__ + ": " + str(exc)[:120], time.time(), old))
        except Exception:                                      # noqa: BLE001
            log.exception("could not record the failed data move for %s", old)
        return {"ok": False, "moved": {}}
    now = time.time()
    store.exec_("UPDATE so_move_pending SET state = 'done', done_at = ?, updated_at = ?, last_error = NULL WHERE old_email = ?", (now, now, old))
    return {"ok": True, "moved": {k: v for k, v in moved.items() if v}}


def pending_moves(new: Optional[str] = None) -> List[Dict[str, Any]]:
    ensure_tables()
    if new:
        return store.rows("SELECT * FROM so_move_pending WHERE new_email = ? AND state != 'done' ORDER BY created_at", ((new or "").strip().lower(),))
    return store.rows("SELECT * FROM so_move_pending WHERE state != 'done' ORDER BY created_at")


def reconcile(row: Dict[str, Any]) -> str:
    """A 'started' marker whose outcome is unknown (the process died, or Oracle's commit raised after it took effect): ask the accounts database."""
    from . import auth_db
    old, new = row["old_email"], row["new_email"]
    try:
        has_new, has_old = auth_db.get_user_by_email(new), auth_db.get_user_by_email(old)
    except Exception:                                          # noqa: BLE001 - cannot tell: leave it for the next try
        return "unknown"
    if has_new and not has_old:
        oracle_moved(old, new)
        return "moved"
    if has_old and not has_new:
        abort_move(old)
        return "not-moved"
    return "unknown"


def complete_pending(email: str) -> int:
    """Finish any Spectrum data move still pending for this person (called at sign-in and from /auth/me; cheap when there is none). Returns moves finished."""
    done = 0
    try:
        for r in pending_moves(email):
            if r["state"] == "started":
                if time.time() - float(r["created_at"] or 0) < 120 or reconcile(r) != "moved":
                    continue
            if run_data_move(r["old_email"], r["new_email"]).get("ok"):
                done += 1
    except Exception:                                          # noqa: BLE001 - a repair attempt never breaks a sign-in
        log.exception("completing a pending move failed for %s", email)
    return done


def recent_moves(limit: int = 50) -> List[Dict[str, Any]]:
    """For the administrator: who moved to which email, when, from where, and whether the Spectrum data followed (a wrong claim can be reverted)."""
    ensure_tables()
    rows = store.rows("SELECT m.old_email, m.new_email, m.moved_at, p.state, p.attempts, p.last_error, p.ip FROM so_account_moves m "
                      "LEFT JOIN so_move_pending p ON p.old_email = m.old_email ORDER BY m.moved_at DESC LIMIT ?", (int(limit),))
    return [{"old_email": r["old_email"], "new_email": r["new_email"], "moved_at": r["moved_at"], "data": r["state"] or "done",
             "attempts": r["attempts"] or 0, "error": r["last_error"] or "", "ip": r["ip"] or ""} for r in rows]


def perform_move(old: str, new: str, password_hash: str, *, ip: str = "") -> Dict[str, Any]:
    """The whole move, in the order that survives a crash. Returns {'ok': False} when no active account matched (nothing changed), else
    {'ok': True, 'data_ok': bool, 'moved': {...}}. Raises what the accounts database raised (MigrationBlocked, MoveRaced, ORA errors) when
    the move did not happen; the 'started' marker is removed unless the outcome is unknown (then reconcile() settles it later)."""
    from . import auth_db
    try:
        old_row = auth_db.get_user_by_email(old)
        old_hash = (old_row or {}).get("password_hash") or ""
    except Exception:                                                  # noqa: BLE001
        old_hash = ""
    begin_move(old, new, ip)
    try:
        ok = auth_db.migrate_account(old, new, password_hash)
    except Exception:
        try:
            outcome = reconcile({"old_email": old, "new_email": new})        # did Oracle commit before the error surfaced?
        except Exception:                                                    # noqa: BLE001
            outcome = "unknown"
        if outcome != "moved":
            raise
        ok = True
    if not ok:
        abort_move(old)
        return {"ok": False}
    try:
        oracle_moved(old, new, old_hash)
    except Exception:                                                        # noqa: BLE001 - recorded again by the retry
        log.exception("could not record the move %s -> %s", old, new)
    data = run_data_move(old, new)
    return {"ok": True, "data_ok": bool(data.get("ok")), "moved": data.get("moved") or {}}


def revert_move(new: str) -> Dict[str, Any]:
    """An administrator undoes a move that was claimed by the wrong person: the account goes back to the old Cox ID (same password, same role) and the
    Spectrum data goes with it. The old ID is then asked to move again at its next sign-in."""
    from . import auth_db
    new = (new or "").strip().lower()
    ensure_tables()
    r = store.one("SELECT old_email FROM so_account_moves WHERE new_email = ?", (new,))
    if not r:
        raise ValueError("No move to this email is recorded.")
    old = r["old_email"]
    row = auth_db.get_user_by_email(new)
    if not row:
        raise ValueError("The Spectrum account no longer exists.")
    begin_move(new, old)
    try:
        ok = auth_db.migrate_account(new, old, row.get("password_hash") or "")
    except Exception:
        abort_move(new)
        raise
    if not ok:
        abort_move(new)
        raise ValueError("The account could not be moved back (it is not active).")
    data = run_data_move(new, old)                                           # the data follows the person back
    store.exec_("DELETE FROM so_account_moves WHERE old_email IN (?, ?)", (old, new))
    store.exec_("UPDATE so_move_pending SET state = 'reverted', updated_at = ? WHERE old_email IN (?, ?)", (time.time(), old, new))
    return {"ok": True, "old_email": old, "data_ok": bool(data.get("ok"))}


# ------------------------------------------------------------------ optional administrator approval of a move (SO_MOVE_REQUIRES_APPROVAL=1)

def requires_approval() -> bool:
    return os_env("SO_MOVE_REQUIRES_APPROVAL").strip().lower() in ("1", "true", "yes", "on")


def queue_move_request(old: str, new: str, password_hash: str, ip: str = "") -> int:
    ensure_tables()
    e = store.one("SELECT id FROM so_move_requests WHERE old_email = ? AND status = 'pending'", (old,))
    now = time.time()
    if e:
        store.exec_("UPDATE so_move_requests SET new_email = ?, password_hash = ?, created_at = ?, ip = ? WHERE id = ?", (new, password_hash, now, ip[:64], e["id"]))
        return int(e["id"])
    store.exec_("INSERT INTO so_move_requests (old_email, new_email, password_hash, created_at, status, ip) VALUES (?,?,?,?, 'pending', ?)", (old, new, password_hash, now, ip[:64]))
    return int(store.one("SELECT id FROM so_move_requests WHERE old_email = ? ORDER BY id DESC LIMIT 1", (old,))["id"])


def list_move_requests() -> List[Dict[str, Any]]:
    ensure_tables()
    return store.rows("SELECT id, old_email, new_email, created_at, ip FROM so_move_requests WHERE status = 'pending' ORDER BY created_at")


def pending_move_to(new: str, except_old: str = "") -> Optional[Dict[str, Any]]:
    ensure_tables()
    return store.one("SELECT id, old_email FROM so_move_requests WHERE new_email = ? AND status = 'pending' AND old_email != ?", ((new or "").lower(), except_old.lower()))


def signup_domains() -> List[str]:
    """Who may request access. While Cox IDs are being retired (live) only Spectrum emails can; otherwise the configured corporate domains."""
    if from_domains():
        return spectrum_domains()
    from . import auth_db
    return auth_db.allowed_domains()


def check_new_email(new_email: str, old_email: str) -> Optional[str]:
    from . import auth_db
    if not valid_email(new_email):
        return "Enter your Spectrum email address."
    dom = new_email.split("@", 1)[1]
    if dom not in spectrum_domains():
        return f"Use your Spectrum email ({' or '.join('@' + d for d in spectrum_domains())})."
    if new_email == old_email:
        return "Use your Spectrum email, not your Cox ID."
    if auth_db.email_exists(new_email) or moved_to(new_email):
        return "That Spectrum email already has an account. Sign in with it, or ask an administrator to merge the accounts."
    from . import access_requests
    if access_requests.pending_for(new_email) or pending_move_to(new_email, old_email):
        return "That Spectrum email already has a request waiting for an administrator."
    return None


def demo_token() -> str:
    return secrets.token_hex(4)
