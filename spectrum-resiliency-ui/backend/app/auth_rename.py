"""Renaming an account (the Cox ID -> Spectrum email move) when other tables point at CHARTER.APP_USERS.email.

`APP_USERS.email` is the key other tables reference by foreign key (password resets, audit, ...). Oracle has no ON UPDATE CASCADE, so
`UPDATE APP_USERS SET email = :new` fails with ORA-02292 (child record found) as soon as one child row exists. The safe way, in ONE transaction:

  1. INSERT a copy of the account row under the new email (so the children have a parent to point at),
  2. UPDATE every child table's email column from the old email to the new one,
  3. DELETE the old account row (it has no children left),
  4. COMMIT, or ROLLBACK on any error.

The children are found at run time with READ-ONLY dictionary queries (ALL_CONSTRAINTS / ALL_CONS_COLUMNS / ALL_TAB_COLS), cached for the life
of the process (it is metadata). Only the simple layout is handled: a single-column foreign key on the email, and no other unique key on the
account table. Anything else raises MigrationBlocked naming the table, before a single row is touched. Identifiers that come from the dictionary
cannot be bound, so each is checked against a strict pattern before it is placed in SQL.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("so.auth_rename")

OWNER = "CHARTER"
TABLE = "APP_USERS"
KEY = "EMAIL"
_IDENT = re.compile(r"^[A-Z][A-Z0-9_$#]*$")

# columns that are reset by a move; everything else is copied unchanged
_FIXED = {"PASSWORD_HASH": ":h", "LAST_PASSWORD_CHANGE": "SYSTIMESTAMP", "MUST_CHANGE_PASSWORD": "'N'", "FAILED_LOGIN_COUNT": "0", "LOCKOUT_UNTIL": "NULL"}


class MigrationBlocked(RuntimeError):
    """The layout of the accounts tables is one the application will not rename safely. Nothing was changed."""


class MoveRaced(MigrationBlocked):
    """Another request changed or moved this account while this one was running (two sign-ins, two tabs). Nothing was changed by this one."""


# Rewriting the audit rows of the old email is OFF by default: it alters history, full-scans a large table inside the move, and can fail on a table
# that is missing, immutable or not granted. The move writes a MOVED audit row linking old and new instead. SO_MOVE_REWRITE_AUDIT=1 turns it on.
AUDIT_TABLES: Tuple[Tuple[str, str, str], ...] = (("CHARTER", "APP_AUDIT_LOG", "EMAIL"),)


def rewrite_audit_enabled() -> bool:
    return os.environ.get("SO_MOVE_REWRITE_AUDIT", "").strip().lower() in ("1", "true", "yes", "on")


def plan_retry_sec() -> float:
    try:
        return float(os.environ.get("SO_MOVE_PLAN_RETRY_SEC") or 300)
    except ValueError:
        return 300.0


@dataclass(frozen=True)
class Child:
    owner: str
    table: str
    column: str
    constraint: str
    delete_rule: str = "NO ACTION"
    status: str = "ENABLED"

    @property
    def where(self) -> str:
        return f"{self.owner}.{self.table}.{self.column}"


@dataclass
class Plan:
    columns: List[str] = field(default_factory=list)
    children: List[Child] = field(default_factory=list)
    blocker: Optional[str] = None
    at: float = 0.0


_LOCK = threading.Lock()
_PLAN: Optional[Plan] = None


def ident(name: Any) -> str:
    """A dictionary identifier, validated before it is placed in SQL."""
    s = str(name or "")
    if not _IDENT.match(s):
        raise MigrationBlocked(f"The accounts database returned an unexpected name ({s[:40]!r}); the move was not attempted and nothing was changed.")
    return s


def reset_cache() -> None:
    global _PLAN
    with _LOCK:
        _PLAN = None


def _discover(cur) -> Plan:
    plan = Plan()
    # the account table's own columns (stored, not virtual, not hidden)
    cur.execute("SELECT column_name FROM all_tab_cols WHERE owner = :o AND table_name = :t AND virtual_column = 'NO' AND hidden_column = 'NO' ORDER BY column_id",
                {"o": OWNER, "t": TABLE})
    plan.columns = [ident(r[0]) for r in cur.fetchall()]
    if KEY not in plan.columns:
        plan.blocker = f"{OWNER}.{TABLE} has no {KEY} column visible to this database user."
        return plan
    # its primary / unique keys: the move copies the row, so the only unique key must be the email itself
    cur.execute("SELECT c.constraint_name, c.constraint_type, cc.column_name, cc.position FROM all_constraints c "
                "JOIN all_cons_columns cc ON cc.owner = c.owner AND cc.constraint_name = c.constraint_name "
                "WHERE c.owner = :o AND c.table_name = :t AND c.constraint_type IN ('P', 'U') ORDER BY c.constraint_name, cc.position", {"o": OWNER, "t": TABLE})
    keys: Dict[str, List[str]] = {}
    for name, _typ, col, _pos in cur.fetchall():
        keys.setdefault(str(name), []).append(str(col).upper())
    for name, cols in keys.items():
        if cols != [KEY]:
            plan.blocker = (f"{OWNER}.{TABLE} has another unique key ({name}: {', '.join(cols)}) besides the email, so a copied row would collide; "
                            "an administrator must rename this account by hand.")
            return plan
    # children: foreign keys that reference one of those keys
    cur.execute("SELECT c.owner, c.table_name, c.constraint_name, c.delete_rule, c.status, cc.column_name, cc.position "
                "FROM all_constraints c JOIN all_cons_columns cc ON cc.owner = c.owner AND cc.constraint_name = c.constraint_name "
                "WHERE c.constraint_type = 'R' AND (c.r_owner, c.r_constraint_name) IN "
                "(SELECT owner, constraint_name FROM all_constraints WHERE owner = :o AND table_name = :t AND constraint_type IN ('P', 'U')) "
                "ORDER BY c.owner, c.table_name, c.constraint_name, cc.position", {"o": OWNER, "t": TABLE})
    grouped: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for owner, table, cons, rule, status, col, _pos in cur.fetchall():
        g = grouped.setdefault((str(owner), str(table), str(cons)), {"cols": [], "rule": str(rule or "NO ACTION"), "status": str(status or "ENABLED")})
        g["cols"].append(str(col).upper())
    for (owner, table, cons), g in grouped.items():
        if len(g["cols"]) != 1:
            plan.blocker = (f"{owner}.{table} points at {OWNER}.{TABLE} with a multi-column foreign key ({cons}: {', '.join(g['cols'])}); "
                            "the application only re-points single-column email keys. An administrator must rename this account by hand.")
            return plan
        try:
            plan.children.append(Child(ident(owner), ident(table), ident(g["cols"][0]), ident(cons), g["rule"], g["status"]))
        except MigrationBlocked as exc:
            plan.blocker = str(exc)
            return plan
    return plan


def plan(cur, force: bool = False) -> Plan:
    """The layout of the accounts tables, from read-only dictionary queries; cached for the process."""
    global _PLAN
    with _LOCK:
        cached = _PLAN
        # a cached BLOCKER is looked at again after a few minutes, so a DBA who fixes the layout does not have to restart the application
        if cached is not None and not force and not (cached.blocker and time.time() - cached.at > plan_retry_sec()):
            return cached
    p = _discover(cur)
    p.at = time.time()
    with _LOCK:
        _PLAN = p
    return p


def copy_statement(columns: List[str]) -> str:
    cols = [ident(c) for c in columns]
    select = ", ".join(":n" if c == KEY else _FIXED.get(c, f"t.{c}") for c in cols)
    return (f"INSERT INTO {OWNER}.{TABLE} ({', '.join(cols)}) SELECT {select} FROM {OWNER}.{TABLE} t "
            "WHERE LOWER(t.email) = LOWER(:o) AND t.status = 'active'")


def _fixed_binds(columns: List[str], new: str, old: str, password_hash: str) -> Dict[str, Any]:
    b: Dict[str, Any] = {"n": new, "o": old}
    if "PASSWORD_HASH" in columns:
        b["h"] = password_hash
    return b


def rename(conn, old_email: str, new_email: str, password_hash: str, extra_email_tables: Optional[Tuple[Tuple[str, str, str], ...]] = None) -> bool:
    """Rename the active account `old_email` to `new_email` in one transaction. Returns False when no active account matched (nothing changed).
    Raises MigrationBlocked for a layout it will not handle, and re-raises any database error after a rollback."""
    new, old = new_email.strip().lower(), old_email
    if extra_email_tables is None:
        extra_email_tables = AUDIT_TABLES if rewrite_audit_enabled() else ()
    try:
        with conn.cursor() as cur:
            p = plan(cur)
            if p.blocker:
                raise MigrationBlocked(p.blocker)
            binds = _fixed_binds(p.columns, new, old, password_hash)
            cur.execute(copy_statement(p.columns), binds)
            n = cur.rowcount
            if n == 0:
                conn.rollback()
                return False
            if n != 1:
                raise MigrationBlocked(f"Expected one account row to copy, found {n}; nothing was changed.")
            done = set()
            for ch in p.children:
                cur.execute(f"UPDATE {ch.owner}.{ch.table} SET {ch.column} = :n WHERE LOWER({ch.column}) = LOWER(:o)", {"n": new, "o": old})
                done.add((ch.owner, ch.table))
            for owner, table, col in extra_email_tables:             # the old app's audit rows, when the audit table is not a foreign-key child
                if (owner, table) not in done:
                    try:
                        cur.execute(f"UPDATE {ident(owner)}.{ident(table)} SET {ident(col)} = :n WHERE LOWER({ident(col)}) = LOWER(:o)", {"n": new, "o": old})
                    except MigrationBlocked:
                        raise
                    except Exception as exc:                         # noqa: BLE001 - a missing, immutable or ungranted audit table never fails the move (Oracle undoes only that statement)
                        log.warning("audit rows of %s were not rewritten (%s); the move goes on", old, type(exc).__name__)
            cur.execute(f"DELETE FROM {OWNER}.{TABLE} WHERE LOWER(email) = LOWER(:o)", {"o": old})
            if cur.rowcount != 1:
                raise MoveRaced("This account was just changed or moved by another request. Nothing was changed by this one; sign in again.")
        conn.commit()
        return True
    except BaseException:
        try:
            conn.rollback()
        except Exception:                                            # noqa: BLE001
            pass
        raise


def describe(p: Plan) -> List[str]:
    """Lines for `bin/so doctor`."""
    if p.blocker:
        return [f"BLOCKED: {p.blocker}"]
    out = [f"{c.where}  (constraint {c.constraint}, on delete {c.delete_rule}, {c.status.lower()})" for c in p.children]
    out.append(f"the move will re-point {len(p.children)} child table{'s' if len(p.children) != 1 else ''}" + (" and then remove the old row" if p.children else ""))
    return out
