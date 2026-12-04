"""SQL check: the agent never reads credentials, even on a schema it may otherwise query.

  check_sql(sql)            raises CredentialAccess (a ValueError) with a clear message when the statement names a credential column or table,
                            anywhere in the tree (select list, aliases, subqueries, CTEs, WHERE, ORDER BY) or, if the SQL cannot be parsed, anywhere in its tokens
  credential_columns(cols)  the result columns whose names look like credentials (used after execution to catch SELECT * on a table that has one)
  withhold_columns(res)     blanks those columns in a query result and says so

Both SQL guards call check_sql (daa/sql_guard.py and app/services/sql_safety.py). An administrator can allow a harmless column that looks like a credential
(for example PASSWORD_EXPIRY_DT is allowed already) with SO_SQL_ALLOW_COLUMNS=NAME,NAME, or block more tables with SO_SQL_BLOCK_TABLES=NAME,NAME.
Heuristic by name: a credential in a column called NOTES cannot be seen from here; the read-only database user and least-privilege grants are the real control.
"""
from __future__ import annotations

import contextlib
import contextvars
import os
import re
from typing import Any, Dict, Iterable, List, Optional


class CredentialAccess(ValueError):
    """Safe to show to the person and to the model."""


_WORD = r"(?:PASSWORD|PASSWD|PASSWORDS|PWD|PASSPHRASE|PASSCODE|SECRET|SECRETS|TOKEN|CREDENTIAL|CREDENTIALS|APIKEY|API_KEY|ACCESS_KEY|PRIVATE_KEY|SECRET_KEY|AUTH_KEY|SIGNING_KEY|ENCRYPTION_KEY|MASTER_KEY|SSH_KEY|CVV|CVC|SALT)"
_COL_RX = re.compile(r"(?:^|_)(?:" + _WORD[3:-1] + r")(?:_?(?:HASH|HASHED|VALUE|TEXT|ENC|ENCRYPTED|STR|SALT|DIGEST|1|2|\d))?$")
_METADATA = re.compile(r"(?:EXPIR|CHANGE|LAST|DATE|_DT$|_TS$|AGE|POLICY|STATUS|COUNT|ATTEMPT|FLAG|_IND$|REQUIRED|LENGTH|MIN_|MAX_|LIFE|GRACE|VERIFY|LOCK|REUSE|COMPLEX|HISTORY|RESET|RULE|CNT|NUM|TYPE|VERSION|SET_BY|UPDATED|CREATED)")
_TABLE_RX = re.compile(r"(?:^|_)(?:VAULT|SECRETS?|CREDENTIALS?|PASSWORDS?|PASSWD|KEYSTORE|WALLET|API_?KEYS?|PRIVATE_KEYS?|ENCRYPTION_KEYS?)(?:_|$)")
_TABLES = {"APP_USERS", "APP_PASSWORD_RESETS", "APP_AUDIT_LOG", "DBA_USERS", "USER$", "LINK$", "DBA_DB_LINKS", "DBA_USERS_WITH_DEFPWD", "V$PWFILE_USERS", "GV$PWFILE_USERS",
           "V$SQL", "V$SQLAREA", "V$SQLTEXT", "V$SQL_BIND_CAPTURE", "GV$SQL", "GV$SQLAREA", "GV$SQLTEXT", "DBA_HIST_SQLTEXT", "DBA_HIST_SQLBIND", "DBA_CREDENTIALS", "DBA_SCHEDULER_CREDENTIALS",
           "SCHEDULER$_CREDENTIAL", "ENC$", "USER_HISTORY$", "DEFAULT_PWD$", "DBA_AUDIT_TRAIL", "UNIFIED_AUDIT_TRAIL", "AUD$", "FGA_LOG$", "DBA_TAB_PRIVS_ENC", "OAUTH$", "DBA_XS_USERS", "V$SESSION_CONNECT_INFO",
           # Informatica PowerCenter repository: users, groups, privileges and connection objects (they hold logins and encrypted passwords)
           "OPB_USERS", "OPB_USER_GROUPS", "OPB_GROUPS", "OPB_CNX", "OPB_CNX_ATTR", "OPB_MMD_CNX", "OPB_SESS_CNX_REFS", "OPB_SESS_CNX_VALS", "OPB_CONNECTION", "OPB_OBJECT_ACCESS", "OPB_REPOSIT_INFO",
           "REP_USERS", "REP_GROUPS", "REP_USER_GROUPS", "REP_CNX_ATTR", "REP_DATABASE_DEFS", "REP_SESSION_CNXS", "REP_REPOSIT_INFO"}
_INFA_RX = re.compile(r"^(?:OPB|REP)_(?:\w*_)?(?:USERS?|GROUPS?|CNX\w*|CONN\w*|LDAP\w*|PRIVS?|PRIVILEGES?|PASSW\w*|SECURITY\w*)(?:_|$)")


def _extra(name: str) -> set:
    return {x.strip().upper() for x in (os.environ.get(name) or "").split(",") if x.strip()}


def column_is_credential(name: Optional[str]) -> bool:
    n = (name or "").strip().strip('"').upper().split(".")[-1]
    if not n or n in _extra("SO_SQL_ALLOW_COLUMNS"):
        return False
    if _METADATA.search(n) and not re.search(r"(?:HASH|SALT|DIGEST)", n):
        return False
    return bool(_COL_RX.search(n)) or bool(re.search(r"(?:PASSWORD|PASSWD|PWD)_?(?:HASH|SALT|DIGEST)|(?:HASH|SALT)_?(?:PASSWORD|PASSWD|PWD)", n))


def table_is_credential(name: Optional[str]) -> bool:
    n = (name or "").strip().strip('"').upper()
    return bool(n) and (n in _TABLES or bool(_INFA_RX.match(n)) or n in _extra("SO_SQL_BLOCK_TABLES") or n.startswith(("APP_USERS", "APP_PASSWORD", "APP_AUDIT")) or bool(_TABLE_RX.search(n)) and not n.endswith(("_POLICY", "_POLICIES")))


def _names(sql: str):
    """(tables, columns) named in the statement. Parsed with sqlglot; if the parse fails, every identifier-like token counts as both."""
    # a table read through a database link (SCHEMA.TABLE@LINK) is the same table: the link is dropped before the names are read, so OPB_USERS@LINK is still OPB_USERS
    sql = re.sub(r"'(?:[^']|'')*'|@\s*[A-Za-z][A-Za-z0-9_$#.]*", lambda m: m.group(0) if m.group(0).startswith("'") else " ", sql)
    try:
        import sqlglot
        from sqlglot import exp
        trees = [t for t in sqlglot.parse(sql, read="oracle") if t is not None]
        tables, cols = set(), set()
        for t in trees:
            for node in t.walk():
                if isinstance(node, exp.Table) and node.name:
                    tables.add(node.name.upper())
                elif isinstance(node, exp.Column) and node.name:
                    cols.add(node.name.upper())
                elif isinstance(node, exp.Identifier) and isinstance(node.parent, (exp.Alias, exp.TableAlias)):
                    pass
        if trees:
            return tables, cols
    except Exception:                                                  # noqa: BLE001 - a statement the parser cannot read is judged by its tokens
        pass
    stripped = re.sub(r"'(?:[^']|'')*'", "''", re.sub(r"/\*.*?\*/|--[^\n]*", " ", sql, flags=re.S))
    toks = {t.upper() for t in re.findall(r"[A-Za-z_][\w$#]*", stripped)}
    return toks, toks


# ONE narrow exception, approved by the owner on 2026-11-27. REP_SESS_WIDGET_CNXS lists which connection NAME each source and target of a session uses; it holds no
# login, password or connect string. It may be read only (a) while the lineage service itself has opened this scope around its own fixed statement -- never by SQL a
# person or the model wrote -- and (b) through the columns named here, never with `*`. Every other connection table (OPB_CNX and the rest) stays refused in all cases.
NAMES_VIEW = "REP_SESS_WIDGET_CNXS"
NAMES_COLUMNS = frozenset({"SESSION_ID", "SESSION_VERSION_NUMBER", "INSTANCE_NAME", "WIDGET_TYPE", "READER_WRITER_TYPE", "CNX_NAME"})
_names_scope: "contextvars.ContextVar[bool]" = contextvars.ContextVar("so_connection_names_scope", default=False)


@contextlib.contextmanager
def connection_names_only():
    """Open the scope for the lineage service's own statement on NAMES_VIEW. Closed again on exit, whatever happens."""
    tok = _names_scope.set(True)
    try:
        yield
    finally:
        _names_scope.reset(tok)


def names_scope_open() -> bool:
    return bool(_names_scope.get())


def _names_view_ok(sql: str) -> bool:
    """True only inside the scope, with no `*` and with every column read from the view (alias x) on the approved list."""
    if not _names_scope.get() or "*" in sql:
        return False
    used = {c.upper() for c in re.findall(r"\bx\.([A-Za-z_][A-Za-z0-9_$#]*)", sql)}
    return bool(used) and used <= NAMES_COLUMNS and len(re.findall(NAMES_VIEW, sql.upper())) == 1


def check_sql(sql: Optional[str]) -> None:
    """Raise CredentialAccess when the SQL would read a credential. Fails closed: an error inside the check refuses the statement."""
    if not sql:
        return
    try:
        tables, cols = _names(str(sql))
        for t in sorted(tables):
            if str(t).strip().strip('"').upper() == NAMES_VIEW and _names_view_ok(str(sql)):
                continue
            if table_is_credential(t):
                _refuse("table", t)
        for c in sorted(cols):
            if column_is_credential(c):
                _refuse("column", c)
    except CredentialAccess:
        raise
    except Exception as exc:                                           # noqa: BLE001
        raise CredentialAccess("The SQL could not be checked for credential columns, so it was not run.") from exc


def _refuse(kind: str, name: str) -> None:
    try:
        from . import chat_guard
        chat_guard.audit_event("", "SQL_CREDENTIAL_BLOCKED", f"{kind}={name}")
    except Exception:                                                  # noqa: BLE001
        pass
    raise CredentialAccess(f"The query names the credential {kind} {name}. Credentials, password hashes, tokens and keys are never available to the agent, even on an allowed schema. "
                           f"Leave it out and select the other columns you need.")


def credential_columns(columns: Iterable[Any]) -> List[str]:
    out = []
    for c in columns or []:
        n = c.get("name") if isinstance(c, dict) else c
        if column_is_credential(str(n or "")):
            out.append(str(n))
    return out


def withhold_columns(result: Dict[str, Any]) -> Dict[str, Any]:
    """After execution: a SELECT * on a table that has a PASSWORD column returns it by name. Its values are blanked and the result says so."""
    cols = result.get("columns")
    rows = result.get("rows")
    if not isinstance(cols, list) or not isinstance(rows, list):
        return result
    names = [c.get("name") if isinstance(c, dict) else c for c in cols]
    bad = {i for i, n in enumerate(names) if column_is_credential(str(n or ""))}
    if not bad:
        return result
    new_rows = []
    for r in rows:
        if isinstance(r, (list, tuple)):
            new_rows.append([("[redacted: credential-column]" if i in bad and v not in (None, "") else v) for i, v in enumerate(r)])
        elif isinstance(r, dict):
            new_rows.append({k: ("[redacted: credential-column]" if column_is_credential(str(k)) and v not in (None, "") else v) for k, v in r.items()})
        else:
            new_rows.append(r)
    try:
        from . import chat_guard
        chat_guard.audit_event("", "CREDENTIAL_COLUMN_WITHHELD", ",".join(sorted({str(names[i]) for i in bad})))
    except Exception:                                                  # noqa: BLE001
        pass
    return {**result, "rows": new_rows, "credential_columns_withheld": sorted({str(names[i]) for i in bad}),
            "note": "Credential-like columns were returned by the query; their values were withheld. Credentials are never shown."}
