"""
SQL safety helpers shared by every endpoint that builds or runs SQL from
user input (ad-hoc exec-sql, AI scenario runs, DQ / load trending, DQ sample).

* ``validate_identifier(name, kind)`` - strict Oracle identifier check for
  anything spliced into SQL text (schema, table, column). Returns the
  upper-cased name or raises ``ValueError``.
* ``is_sensitive_table(schema, table)`` - the app's own auth tables
  (APP_USERS, APP_PASSWORD_RESETS, APP_AUDIT_LOG, any APP_% in the auth
  schema) must never be readable through a data endpoint.
* ``guard_select_only(sql)`` - lexical guard for free-form SQL. Strips
  comments, masks string literals, allows exactly one SELECT/WITH
  statement (one trailing ';' or SQL*Plus '/' tolerated) and rejects DML,
  DDL, PL/SQL, privileged dictionary views, database links and sensitive
  tables anywhere outside string literals. Returns the cleaned SQL that
  should be executed (comments and terminator removed).
* ``set_call_timeout(conn, ms)`` - best-effort ``conn.call_timeout``.

The guard is defence in depth, not a substitute for a read-only database
account: a SELECT can still call a user-defined PL/SQL function that has
side effects. Run user SQL with a least-privilege account.
"""

from __future__ import annotations

import os
import re
from typing import Any, List, Optional, Tuple

__all__ = [
    "SqlSafetyError",
    "validate_identifier",
    "validate_identifiers",
    "is_sensitive_table",
    "assert_not_sensitive",
    "guard_select_only",
    "lex_sql",
    "set_call_timeout",
    "AUTH_SCHEMA",
]


class SqlSafetyError(ValueError):
    """Raised when SQL or an identifier fails a safety check."""


# --------------------------------------------------------------------------- identifiers

_IDENT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_$#]{0,127}$")


def validate_identifier(name: Optional[str], kind: str = "identifier") -> str:
    """Return ``name`` upper-cased if it is a plain Oracle identifier.

    Only unquoted identifiers are accepted (letter first, then letters,
    digits, ``_ $ #``; max 128 bytes). Raises ``ValueError`` otherwise.
    """
    if name is None:
        raise SqlSafetyError(f"Invalid {kind}: value is required")
    s = str(name).strip()
    if not _IDENT_RE.match(s):
        raise SqlSafetyError(f"Invalid {kind}: {name!r}")
    return s.upper()


def validate_identifiers(names, kind: str = "column") -> List[str]:
    return [validate_identifier(n, kind) for n in (names or [])]


# --------------------------------------------------------------------------- sensitive tables

AUTH_SCHEMA = (os.environ.get("COX_EH_AUTH_SCHEMA") or "CHARTER").strip().upper()
_SENSITIVE_TABLES = frozenset({"APP_USERS", "APP_PASSWORD_RESETS", "APP_AUDIT_LOG"})
_SENSITIVE_PREFIXES = ("APP_USERS", "APP_PASSWORD", "APP_AUDIT")


def is_sensitive_table(schema: Optional[str], table: Optional[str]) -> bool:
    """True for the app's own auth/audit tables (never exposed as data)."""
    s = (schema or "").strip().strip('"').upper()
    t = (table or "").strip().strip('"').upper()
    if not t:
        return False
    if t in _SENSITIVE_TABLES or t.startswith(_SENSITIVE_PREFIXES):
        return True
    if s == AUTH_SCHEMA and t.startswith("APP_"):
        return True
    return False


def assert_not_sensitive(schema: Optional[str], table: Optional[str]) -> None:
    if is_sensitive_table(schema, table):
        raise SqlSafetyError(f"Access to {schema}.{table} is not allowed")


# --------------------------------------------------------------------------- lexer

_Q_CLOSERS = {"[": "]", "{": "}", "(": ")", "<": ">"}


def lex_sql(sql: str) -> Tuple[str, str, List[str]]:
    """Return ``(cleaned, masked, quoted_identifiers)``.

    * ``cleaned`` - comments replaced by one space, literals kept verbatim.
    * ``masked``  - like ``cleaned`` but each string literal is replaced by
      ``''`` and each quoted identifier by ``"_Q_"`` so keyword scans
      cannot be fooled by (or trip over) quoted text.
    * ``quoted_identifiers`` - contents of every ``"..."`` identifier.

    Raises ``SqlSafetyError`` for an unterminated comment, literal or
    quoted identifier.
    """
    out_clean: List[str] = []
    out_mask: List[str] = []
    quoted: List[str] = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        # -- line comment
        if ch == "-" and nxt == "-":
            j = sql.find("\n", i)
            i = n if j < 0 else j
            out_clean.append(" ")
            out_mask.append(" ")
            continue
        # -- block comment (including optimizer hints)
        if ch == "/" and nxt == "*":
            j = sql.find("*/", i + 2)
            if j < 0:
                raise SqlSafetyError("Unterminated /* comment")
            i = j + 2
            out_clean.append(" ")
            out_mask.append(" ")
            continue
        # -- Oracle alternative quoting: q'[...]'  nq'{...}'
        prev = sql[i - 1] if i > 0 else " "
        if ch in "qQ" and nxt == "'" and not (prev.isalnum() or prev in "_$#") \
                or (ch in "nN" and nxt in "qQ" and i + 2 < n and sql[i + 2] == "'"
                    and not (prev.isalnum() or prev in "_$#")):
            start = i
            k = i + (3 if ch in "nN" else 2)
            if k >= n:
                raise SqlSafetyError("Unterminated q-quoted literal")
            delim = sql[k]
            closer = _Q_CLOSERS.get(delim, delim)
            end = sql.find(closer + "'", k + 1)
            if end < 0:
                raise SqlSafetyError("Unterminated q-quoted literal")
            i = end + 2
            out_clean.append(sql[start:i])
            out_mask.append("''")
            continue
        # -- standard string literal ('' escapes a quote)
        if ch == "'":
            start = i
            k = i + 1
            while True:
                j = sql.find("'", k)
                if j < 0:
                    raise SqlSafetyError("Unterminated string literal")
                if j + 1 < n and sql[j + 1] == "'":
                    k = j + 2
                    continue
                break
            i = j + 1
            out_clean.append(sql[start:i])
            out_mask.append("''")
            continue
        # -- quoted identifier
        if ch == '"':
            j = sql.find('"', i + 1)
            if j < 0:
                raise SqlSafetyError("Unterminated quoted identifier")
            quoted.append(sql[i + 1:j])
            out_clean.append(sql[i:j + 1])
            out_mask.append('"_Q_"')
            i = j + 1
            continue
        out_clean.append(ch)
        out_mask.append(ch)
        i += 1
    return "".join(out_clean), "".join(out_mask), quoted


# --------------------------------------------------------------------------- select-only guard

try:
    from daa.sql_guard import FORBIDDEN_WORDS as _SHARED_WORDS          # one list for both guards
except Exception:                                                        # noqa: BLE001
    _SHARED_WORDS = ()
_FORBIDDEN_WORDS = tuple(w.upper() for w in _SHARED_WORDS) or (
    "INSERT", "UPDATE", "DELETE", "MERGE", "UPSERT", "DROP", "ALTER", "CREATE", "TRUNCATE", "GRANT", "REVOKE", "BEGIN", "DECLARE", "EXECUTE", "EXEC",
    "IMMEDIATE", "CALL", "LOCK", "COMMIT", "ROLLBACK", "SAVEPOINT", "RENAME", "FLASHBACK", "PURGE", "ANALYZE", "AUDIT", "NOAUDIT", "SHUTDOWN",
    "FUNCTION", "PROCEDURE", "PACKAGE", "TRIGGER", "COMMENT")
_FORBIDDEN_RE = re.compile(r"\b(" + "|".join(_FORBIDDEN_WORDS) + r")\b", re.IGNORECASE)
# Packages / dictionary areas that are never needed by a data-quality query.
_FORBIDDEN_PATTERNS = (
    (re.compile(r"\bDBMS_\w*", re.IGNORECASE), "DBMS_* packages"),
    (re.compile(r"\bUTL_\w*", re.IGNORECASE), "UTL_* packages"),
    (re.compile(r"\b(?:OWA_\w+|HTP|HTF|APEX_\w+)\s*\.", re.IGNORECASE), "web toolkit packages"),
    (re.compile(r"\bSYS\s*\.", re.IGNORECASE), "SYS objects"),
    (re.compile(r"\b(?:DBA|CDB)_\w+", re.IGNORECASE), "DBA_/CDB_ dictionary views"),
    (re.compile(r"\bG?V\$\w*", re.IGNORECASE), "V$ performance views"),
    (re.compile(r"\b(?:USER|ALL)_(?:USERS|ROLE_PRIVS|SYS_PRIVS|TAB_PRIVS|DB_LINKS)\b", re.IGNORECASE),
     "privilege dictionary views"),
    (re.compile(r"@"), "database links"),
)
_FIRST_WORD_RE = re.compile(r"^[\s(]*([A-Za-z]+)")
_IDENT_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_$#]*")
_QUALIFIED_RE = re.compile(r"([A-Za-z][A-Za-z0-9_$#]*)\s*\.\s*([A-Za-z][A-Za-z0-9_$#]*)")


def _strip_terminator(cleaned: str, masked: str) -> Tuple[str, str]:
    """Drop one trailing ';' or a SQL*Plus '/' line (masked and cleaned
    stay aligned because masking only shortens literals, never the tail)."""
    c, m = cleaned.rstrip(), masked.rstrip()
    if m.endswith("/") and not m.endswith("*/"):
        # SQL*Plus terminator: a '/' that is not a division (must be alone
        # on the last line).
        last_line = m.rsplit("\n", 1)[-1].strip()
        if last_line == "/":
            c, m = c.rstrip()[:-1].rstrip(), m[:-1].rstrip()
    if m.endswith(";"):
        c, m = c[:-1].rstrip(), m[:-1].rstrip()
    return c, m


def find_sensitive_reference(masked: str, quoted: List[str]) -> Optional[str]:
    """Name of a sensitive table referenced in the masked SQL, else None."""
    for owner, name in _QUALIFIED_RE.findall(masked):
        if is_sensitive_table(owner, name):
            return f"{owner.upper()}.{name.upper()}"
    for tok in _IDENT_TOKEN_RE.findall(masked):
        if is_sensitive_table(None, tok):
            return tok.upper()
    for q in quoted:
        if is_sensitive_table(None, q) or is_sensitive_table(AUTH_SCHEMA, q):
            return q.upper()
    return None


_DBLINK_RE = re.compile(r"@\s*([A-Za-z][A-Za-z0-9_$#.]*)")


def _is_plain_select(masked: str) -> bool:
    """True when the parser reads the (literal-masked) text as one plain SELECT/set operation with no DML/DDL anywhere in the tree: then a column called
    COMMENT, LOCK_STATUS or PACKAGE is only a name. Anything the parser cannot read stays under the keyword rule."""
    try:
        import sqlglot
        from sqlglot import exp
        trees = [t for t in sqlglot.parse(re.sub(r"@\s*[A-Za-z][A-Za-z0-9_$#.]*", " ", masked), read="oracle") if t is not None]
        if len(trees) != 1:
            return False
        from daa.sql_guard import _BANNED_NODE_TYPES, _root_is_select
        return _root_is_select(trees[0]) and not any(isinstance(n, _BANNED_NODE_TYPES) for n in trees[0].walk())
    except Exception:                                                    # noqa: BLE001
        return False


def guard_select_only(sql: Optional[str], allowed_db_links: Optional[Any] = None) -> str:
    """Validate free-form SQL as a single read-only SELECT/WITH statement.

    Database links are refused unless every one used is in ``allowed_db_links``
    (S2TM reconciliation, where the reviewer named them and they were verified).

    Returns the cleaned SQL to execute. Raises ``SqlSafetyError`` (a
    ``ValueError``) with a user-presentable message on rejection.
    """
    if sql is None or not str(sql).strip():
        raise SqlSafetyError("SQL is empty")
    cleaned, masked, quoted = lex_sql(str(sql))
    cleaned, masked = _strip_terminator(cleaned, masked)
    if not masked.strip():
        raise SqlSafetyError("SQL is empty")
    if ";" in masked:
        raise SqlSafetyError("Only one statement is allowed (';' found inside the SQL)")
    m = _FIRST_WORD_RE.match(masked)
    if not m or m.group(1).upper() not in ("SELECT", "WITH"):
        got = m.group(1).upper() if m else "?"
        raise SqlSafetyError(f"Only SELECT / WITH queries are allowed (got '{got}')")
    fb = _FORBIDDEN_RE.search(masked)
    if fb and not _is_plain_select(masked):
        raise SqlSafetyError(f"Forbidden keyword: {fb.group(1).upper()}")
    allowed = {str(x).upper() for x in (allowed_db_links or [])}
    if allowed:
        used = {m_.group(1).upper() for m_ in _DBLINK_RE.finditer(masked)}
        bad = sorted(used - allowed)
        if bad:
            raise SqlSafetyError(f"Database link not approved for this run: {', '.join(bad)}")
        masked = _DBLINK_RE.sub(" ", masked)          # approved links pass the '@' rule below
    for rx, label in _FORBIDDEN_PATTERNS:
        hit = rx.search(masked)
        if hit:
            raise SqlSafetyError(f"Not allowed in ad-hoc SQL: {label} ({hit.group(0).strip()})")
    sens = find_sensitive_reference(masked, quoted)
    if sens:
        raise SqlSafetyError(f"Access to {sens} is not allowed")
    try:                                                             # credential tables and columns are refused on any schema (app/security/sql_secrets.py)
        from ..security import sql_secrets
        sql_secrets.check_sql(cleaned)
    except ValueError as exc:
        raise SqlSafetyError(str(exc)) from exc
    return cleaned.strip()


# --------------------------------------------------------------------------- timeouts

def set_call_timeout(conn, ms: int) -> bool:
    """Best-effort ``conn.call_timeout = ms``; returns True when applied."""
    try:
        conn.call_timeout = int(ms)
        return True
    except Exception:                                          # noqa: BLE001
        return False


def clear_call_timeout(conn) -> None:
    """Reset to 0 (no timeout) before a pooled connection goes back."""
    set_call_timeout(conn, 0)
