"""
SQL guard: every statement Claude wants to run passes through validate() first.

Rules (see architecture doc, section 6, layer 2):
  1. Exactly one statement, parseable as Oracle SQL.
  2. Root must be a SELECT (plain, WITH ... SELECT, or UNION/INTERSECT/MINUS of SELECTs).
  3. No DML / DDL / PL/SQL / locking / DB-link nodes anywhere in the tree.
  4. No calls to DBMS_*, UTL_*, SYS.* packages or other dangerous functions.
  5. Every table reference resolves to an allowed schema.
  6. The result is wrapped with FETCH FIRST <cap + 1> ROWS ONLY so the executor can
     detect truncation.

The guard is a second line of defence. The real protection is the read-only
database user; the guard exists so Claude gets a clear, fast error it can learn
from instead of an ORA-01031 after a round trip.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Set

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError


class GuardError(ValueError):
    """Raised when SQL is rejected. The message is safe to show to Claude and the user."""


# Database links the person approved for THIS connection (set per run; the MCP servers read the same list from SO_APPROVED_DBLINKS). Default: none.
import contextvars as _cv
import os as _os

_LINKS: "_cv.ContextVar[Optional[frozenset]]" = _cv.ContextVar("approved_db_links", default=None)
_LINK_USE = re.compile(r"'(?:[^']|'')*'|@\s*([A-Za-z][A-Za-z0-9_$#.]*)")
_REMOTE_REF = re.compile(r"'(?:[^']|'')*'|(?:\b([A-Za-z][A-Za-z0-9_$#]*)\s*\.\s*)?\b([A-Za-z][A-Za-z0-9_$#]*)\s*@\s*([A-Za-z][A-Za-z0-9_$#.]*)")


def approved_links() -> frozenset:
    v = _LINKS.get()
    if v is not None:
        return v
    return frozenset(x.strip().upper() for x in (_os.environ.get("SO_APPROVED_DBLINKS") or "").split(",") if x.strip())


def set_approved_links(links) -> "_cv.Token":
    return _LINKS.set(frozenset(str(x).upper() for x in (links or [])))


def reset_approved_links(token) -> None:
    _LINKS.reset(token)


# The ETL (Informatica PowerCenter) repository schema the person switched on for THIS connection ("ETL repository" next to Database links). Default: none.
# It extends the schema allow-list for the read-only lineage metadata objects below and nothing else; credential and connection-object tables of the
# repository (OPB_USERS, OPB_CNX, REP_USERS ...) are refused on any schema by app/security/sql_secrets.py.
_ETL_REPO: "_cv.ContextVar[Optional[str]]" = _cv.ContextVar("etl_repo_schema", default=None)
ETL_REPO_OBJECTS = frozenset({
    "OPB_SUBJECT", "OPB_TASK", "OPB_TASK_INST", "OPB_SESSION", "OPB_MAPPING", "OPB_WIDGET_INST", "OPB_WIDGET", "OPB_WIDGET_ATTR", "OPB_SRC", "OPB_TARG", "OPB_SRC_FLD", "OPB_TARG_FLD",
    "OPB_WFLOW_RUN", "OPB_TASK_INST_RUN", "OPB_SESS_TASK_LOG", "OPB_WORKFLOW", "OPB_SWIDGET_INST", "OPB_ATTR", "OPB_DBD",
    "REP_WIDGET_ATTR", "REP_WIDGET_INST", "REP_ALL_MAPPINGS", "REP_ALL_MAPPLETS", "REP_SUBJECT", "REP_SESS_LOG", "REP_WFLOW_RUN", "REP_TASK_INST_RUN", "REP_WORKFLOWS", "REP_ALL_TASKS",
    "REP_TASK_INST", "REP_LOAD_SESSIONS", "REP_SESSION_INSTANCES", "REP_ALL_SOURCES", "REP_ALL_TARGETS", "REP_SRC_TBLS", "REP_TARG_TBLS", "REP_TBL_MAPPING", "REP_FLD_MAPPING",
    "REP_SRC_MAPPING", "REP_SRC_FLD_MAP", "REP_TARG_MAPPING", "REP_TARG_FLD_MAP", "REP_ALL_TRANSFORMS", "REP_WIDGET_DEP", "REP_SESS_TBL_LOG", "REP_VERSION_PROPS",
    "OPB_SWIDGINST_LOG",                                              # rows per source and target instance of a run. Connection views (…CNX…) stay refused by sql_secrets
    "REP_TARG_TBL_COLS", "REP_SRC_TBL_FLDS",                          # column lists of target and source definitions (names and types only)
})


def _names_view(name: str) -> bool:
    """The one connection view that holds names only, and only while the lineage service has opened its scope (app/security/sql_secrets.py decides the rest)."""
    try:
        from app.security import sql_secrets
        return name == sql_secrets.NAMES_VIEW and sql_secrets.names_scope_open()
    except ImportError:
        return False


def etl_repo_schema() -> str:
    v = _ETL_REPO.get()
    if v is not None:
        return v
    return (_os.environ.get("SO_ETL_REPO_SCHEMA") or "").strip().upper()


def set_etl_repo(schema) -> "_cv.Token":
    return _ETL_REPO.set(str(schema or "").strip().upper())


def reset_etl_repo(token) -> None:
    _ETL_REPO.reset(token)


@dataclass
class GuardResult:
    original_sql: str
    wrapped_sql: str
    tables: List[str] = field(default_factory=list)   # schema.table references found (SCHEMA.TABLE@LINK when read through an approved link)


# Node types that must never appear anywhere in the tree.
_BANNED_NODE_TYPES = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge,
    exp.Create, exp.Alter, exp.Drop, exp.TruncateTable,
    exp.Grant, exp.Command, exp.Transaction, exp.Commit, exp.Rollback,
    exp.Lock,            # FOR UPDATE
    exp.Set,             # SET / ALTER SESSION style commands
    exp.Into,            # SELECT ... INTO (PL/SQL) and CREATE TABLE AS
    exp.Comment,         # COMMENT ON ...
)

# Words that must not appear as a token (case-insensitive) even if sqlglot parsed
# them into something harmless-looking. Belt and braces.
FORBIDDEN_WORDS = (
    "insert", "update", "delete", "merge", "upsert", "create", "alter", "drop", "truncate", "grant", "revoke", "execute", "exec", "immediate", "call",
    "begin", "declare", "commit", "rollback", "savepoint", "lock", "rename", "purge", "flashback", "audit", "noaudit", "comment", "analyze", "shutdown",
    "function", "procedure", "package", "trigger",
)
# One list for both guards (app/services/sql_safety.py imports it). It is a fallback: a statement that PARSES as a plain SELECT is judged by its tree,
# so a column called COMMENT, LOCK_STATUS or PACKAGE is fine; the words only decide statements the parser cannot read (PL/SQL blocks and the like).
_BANNED_WORDS = re.compile(r"\b(" + "|".join(FORBIDDEN_WORDS) + r")\b", re.IGNORECASE)

# Function / package prefixes that can do I/O, run code or leak data.
_BANNED_FUNC_PREFIXES = ("DBMS_", "UTL_", "SYS.", "DBMS_SQL", "HTTPURITYPE", "XMLTYPE.TRANSFORM",
                         "DBMS_XMLGEN", "CTXSYS", "ORDSYS", "WWV_FLOW")
_BANNED_FUNCS = {"HTTPURITYPE", "SYS_CONTEXT_ANY", "DBMS_SQL", "EXTRACTVALUE", "SYS_CONTEXT", "SYS_CONTEXT_ANY", "XMLTYPE", "XMLGEN", "DBMS_XMLGEN", "GETCLOBVAL_URL",
                 "HTTP_REQUEST", "UTL_HTTP", "UTL_INADDR", "GET_HOST_ADDRESS", "GET_HOST_NAME", "URIFACTORY", "DBURITYPE", "XDBURITYPE", "SYS_DBURIGEN", "SYS_XMLGEN", "SYS_EXTRACT_UTC_NOOP"}  # exact names; synonyms of the UTL_* family are named too

# Package references anywhere outside string literals (DBMS_RANDOM.VALUE parses as a column).
_BANNED_PACKAGES = re.compile(r"\b(dbms_\w*|utl_\w*|sys\.\w+|httpuritype|ctxsys\.\w+|ordsys\.\w+)", re.IGNORECASE)

_STRING_LITERAL = re.compile(r"'(?:[^']|'')*'")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_LINE_COMMENT = re.compile(r"--[^\n]*")


def _strip_comments(sql: str) -> str:
    """Remove comments so nothing hides in them. String literals are preserved."""
    out = []
    pos = 0
    for m in _STRING_LITERAL.finditer(sql):
        chunk = sql[pos:m.start()]
        chunk = _BLOCK_COMMENT.sub(" ", chunk)
        chunk = _LINE_COMMENT.sub(" ", chunk)
        out.append(chunk)
        out.append(m.group(0))
        pos = m.end()
    tail = sql[pos:]
    tail = _BLOCK_COMMENT.sub(" ", tail)
    tail = _LINE_COMMENT.sub(" ", tail)
    out.append(tail)
    return "".join(out)


def _without_literals(sql: str) -> str:
    return _STRING_LITERAL.sub("''", sql)


def _root_is_select(node: exp.Expression) -> bool:
    if isinstance(node, exp.Select):
        return True
    if isinstance(node, exp.SetOperation):          # UNION / INTERSECT / EXCEPT(MINUS)
        return _root_is_select(node.left) and _root_is_select(node.right)
    if isinstance(node, exp.Subquery):
        return _root_is_select(node.this)
    return False


def _cte_names(tree: exp.Expression) -> Set[str]:
    names = set()
    for cte in tree.find_all(exp.CTE):
        alias = cte.alias
        if alias:
            names.add(alias.upper())
    return names


def _check_functions(tree: exp.Expression) -> None:
    for fn in tree.find_all(exp.Func):
        name = (fn.sql_name() or "").upper()
        # Anonymous functions keep their original name in .name
        raw = (getattr(fn, "name", "") or "").upper()
        for candidate in (name, raw):
            if not candidate:
                continue
            if candidate in _BANNED_FUNCS or any(candidate.startswith(p) for p in _BANNED_FUNC_PREFIXES):
                raise GuardError(f"Function or package '{candidate}' is not allowed")
    # A function called through a package or schema name (PKG.FN(), SCHEMA.PKG.FN()) can run user code with side effects: refuse unless the head is a table alias.
    aliases = {(t.alias or t.name or "").upper() for t in tree.find_all(exp.Table)} | {a.alias.upper() for a in tree.find_all(exp.Subquery) if a.alias} | _cte_names(tree)
    for dot in tree.find_all(exp.Dot):
        if isinstance(dot.expression, exp.Func) or isinstance(dot.this, exp.Func):
            head = dot
            while isinstance(head, exp.Dot):
                head = head.this
            hn = (getattr(head, "name", "") or "").upper()
            if hn and hn not in aliases:
                raise GuardError(f"Calling '{dot.sql(dialect='oracle').split('(')[0]}' through a package or schema is not allowed")
    # Dotted calls like DBMS_RANDOM.VALUE() parse as Dot -> Anonymous; check Dot chains too.
    for dot in tree.find_all(exp.Dot):
        text = dot.sql(dialect="oracle").upper()
        if any(text.startswith(p) for p in _BANNED_FUNC_PREFIXES):
            raise GuardError(f"Package call '{text.split('(')[0]}' is not allowed")


def _check_tables(tree: exp.Expression, allowed_schemas: Sequence[str],
                  default_schema: Optional[str], remote: Optional[dict] = None) -> List[str]:
    allowed = {s.upper() for s in allowed_schemas}
    ctes = _cte_names(tree)
    refs: List[str] = []
    for table in tree.find_all(exp.Table):
        name = (table.name or "").upper()
        if not name:
            continue
        if name in ctes and not table.db:
            continue  # reference to a CTE, not a real table
        schema = (table.db or "").upper()
        link = (remote or {}).get((schema, name)) or (remote or {}).get(("", name))
        if link:                                              # read through an approved database link: the link is the approval; the remote schema is its own
            refs.append(f"{schema + '.' if schema else ''}{name}@{link}")
            continue
        if not schema:
            if default_schema:
                schema = default_schema.upper()
            else:
                raise GuardError(f"Table '{name}' must be qualified with a schema name")
        repo = etl_repo_schema()
        if repo and schema == repo and schema not in allowed:      # the ETL repository, switched on by the person for this connection: its lineage metadata only
            if name not in ETL_REPO_OBJECTS and not _names_view(name):
                raise GuardError(f"{schema}.{name} is not one of the ETL repository's lineage metadata objects, so it cannot be read here. "
                                 f"Readable: {', '.join(sorted(ETL_REPO_OBJECTS)[:14])} and similar OPB_/REP_ metadata views. Connection and user tables are never readable.")
            if table.args.get("catalog"):
                raise GuardError("Database links are not allowed")
            refs.append(f"{schema}.{name}")
            continue
        if schema not in allowed:
            raise GuardError(
                f"Schema '{schema}' is not allowed in this environment: it is not in the allowed schema list for this connection (a Spectrum setting, available_schemas in config/databases.yaml, not a database privilege problem; do not report the table as missing or not visible). An administrator can add it. "
                f"Allowed schemas: {', '.join(sorted(allowed)[:40])}{f' and {len(allowed) - 40} more' if len(allowed) > 40 else ''}"
            )
        # DB links appear as table.catalog in some parses; also caught by '@' check below.
        if table.args.get("catalog"):
            raise GuardError("Database links are not allowed")
        refs.append(f"{schema}.{name}")
    return refs


def validate(sql: str, allowed_schemas: Sequence[str], default_schema: Optional[str],
             row_cap: int) -> GuardResult:
    """Validate and wrap a SQL string. Raises GuardError on any violation."""
    if not sql or not sql.strip():
        raise GuardError("Empty SQL")
    if len(sql) > 20_000:
        raise GuardError("SQL is too long (max 20,000 characters)")

    cleaned = _strip_comments(sql).strip()
    # Allow a single trailing semicolon; anything else is chaining.
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].rstrip()
    no_lit = _without_literals(cleaned)
    if ";" in no_lit:
        raise GuardError("Only one statement is allowed; remove the ';' and any extra statements")
    remote: dict = {}
    parse_text = cleaned
    if "@" in no_lit:
        ok = approved_links()
        used = {m.group(1).upper() for m in _LINK_USE.finditer(cleaned) if m.group(1)}
        if not ok:
            raise GuardError("Database links (@) are not allowed here; pick the links to use under Database links first")
        bad = sorted(u for u in used if u not in ok and not ("." not in u and any(a.startswith(u + ".") for a in ok)))   # exact, or Oracle's own short form (PEDW for approved PEDW.WORLD); never a longer name than approved
        if bad:
            raise GuardError(f"Database link {', '.join(bad)} is not approved for this connection. Approved: {', '.join(sorted(ok))}")
        for m in _REMOTE_REF.finditer(cleaned):
            if m.group(3):
                remote[((m.group(1) or "").upper(), m.group(2).upper())] = m.group(3).upper()
        parse_text = _LINK_USE.sub(lambda m: m.group(0) if not m.group(1) else "", cleaned)
        if "@" in _without_literals(parse_text):
            raise GuardError("Database links (@) are not allowed in this position")

    m = _BANNED_PACKAGES.search(no_lit)
    if m:
        raise GuardError(f"Package '{m.group(0).upper()}' is not allowed")
    kw = _BANNED_WORDS.search(no_lit)             # a fallback: it decides only when the tree does not already prove the statement is a plain SELECT

    try:
        statements = sqlglot.parse(parse_text, read="oracle")
    except (ParseError, TokenError) as exc:
        if kw:
            raise GuardError(f"Keyword '{kw.group(0).upper()}' is not allowed; only SELECT statements can run")
        raise GuardError(f"SQL could not be parsed as Oracle SQL: {str(exc).splitlines()[0][:300]}")
    statements = [s for s in statements if s is not None]
    if len(statements) != 1:
        raise GuardError(f"Expected exactly one statement, found {len(statements)}")
    tree = statements[0]

    if not _root_is_select(tree):
        if kw:
            raise GuardError(f"Keyword '{kw.group(0).upper()}' is not allowed; only SELECT statements can run")
        raise GuardError(f"Only SELECT statements are allowed (got {type(tree).__name__})")

    for node in tree.walk():
        if isinstance(node, _BANNED_NODE_TYPES):
            if kw:
                raise GuardError(f"Keyword '{kw.group(0).upper()}' is not allowed; only SELECT statements can run")
            raise GuardError(f"'{type(node).__name__}' is not allowed; only read-only SELECT statements can run")

    _check_functions(tree)
    tables = _check_tables(tree, allowed_schemas, default_schema, remote)
    try:                                                             # credential tables and columns are refused on any allowed schema (app/security/sql_secrets.py)
        from app.security import sql_secrets
    except ImportError:                                              # the stand-alone Data Analysis Agent has no app package: its read-only user is the control
        sql_secrets = None
    if sql_secrets is not None:
        try:
            sql_secrets.check_sql(cleaned)
        except ValueError as exc:
            raise GuardError(str(exc)) from exc

    # Wrap for row cap (+1 so the executor can tell "truncated" from "exactly cap rows").
    wrapped = f"SELECT * FROM (\n{cleaned}\n) FETCH FIRST {int(row_cap) + 1} ROWS ONLY"
    return GuardResult(original_sql=cleaned, wrapped_sql=wrapped, tables=tables)
