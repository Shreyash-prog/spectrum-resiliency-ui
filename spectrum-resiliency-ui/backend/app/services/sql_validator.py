"""SQL Validator (verity-v1): checks and repairs SQL written by Claude before it
ever runs.

For each statement, in order:
  1. Read-only guard (sql_safety.guard_select_only): anything but one SELECT/WITH is blocked.
  2. Parse with sqlglot (Oracle dialect). Non-Oracle syntax Claude often slips in
     is rewritten: LIMIT/TOP -> FETCH FIRST, ISNULL/IFNULL -> NVL, NOW()/GETDATE()
     -> SYSDATE, LEN -> LENGTH, SUBSTRING -> SUBSTR, trailing ';' and '/'.
  3. Fact-check: every column and table must exist in the profiled catalog
     (columns of the target table plus any tables we know). Invented names are
     reported as hallucinations, never silently "fixed".
  4. Window check: when a date window is active, a query on the target table must
     filter on the date column. Simple single-table queries get the filter added;
     anything else goes back to Claude with the exact reason.
  5. Row-returning tests get FETCH FIRST 200 ROWS ONLY.
  6. Optional database parse (cursor.parse: Oracle checks syntax, objects and
     privileges WITHOUT executing). Errors such as ORA-00904 come back verbatim.

Result per test: status ok | corrected | repair (send back to Claude) | blocked.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Set

import sqlglot
from sqlglot import exp

from .sql_safety import SqlSafetyError, guard_select_only

ROW_CAP = 200
_FUNC_RENAME = {"ISNULL": "NVL", "IFNULL": "NVL", "LEN": "LENGTH", "SUBSTRING": "SUBSTR",
                "CHARINDEX": "INSTR", "GETDATE": "SYSDATE", "NOW": "SYSDATE", "CURDATE": "SYSDATE"}
_ORACLE_PSEUDO = {"ROWNUM", "ROWID", "SYSDATE", "SYSTIMESTAMP", "LEVEL", "USER", "DUAL", "CURRENT_DATE", "CURRENT_TIMESTAMP"}


def _oracle(tree: exp.Expression, pretty: bool = False) -> str:
    """Render for Oracle 19c: sqlglot writes set difference as EXCEPT, which 19c
    does not accept - it must be MINUS."""
    out = tree.sql(dialect="oracle", pretty=pretty)
    return re.sub(r"\bEXCEPT\b(?=(?:[^']*'[^']*')*[^']*$)", "MINUS", out)


def _strip(sql: str) -> str:
    s = re.sub(r"^```(?:sql)?\s*|```\s*$", "", (sql or "").strip(), flags=re.I).strip()
    s = re.sub(r"\s*\n\s*/\s*$", "", s)
    while s.endswith(";"):
        s = s[:-1].rstrip()
    return s


def _rename_functions(tree: exp.Expression, fixes: List[str]) -> exp.Expression:
    def visit(node: exp.Expression) -> exp.Expression:
        name = None
        if isinstance(node, exp.Anonymous):
            name = str(node.this).upper()
        elif isinstance(node, exp.CurrentTimestamp) and node.sql(dialect="oracle").upper().startswith("NOW"):
            name = "NOW"
        if name in ("GETDATE", "NOW", "CURDATE"):
            fixes.append(f"{name}() is not Oracle - used SYSDATE")
            return exp.column("SYSDATE")
        if name in _FUNC_RENAME:
            fixes.append(f"{name}() is not Oracle - used {_FUNC_RENAME[name]}()")
            return exp.Anonymous(this=_FUNC_RENAME[name], expressions=node.expressions)
        return node
    return tree.transform(visit)


def _names(tree: exp.Expression):
    aliases = {a.alias.upper() for a in tree.find_all(exp.Alias) if a.alias}
    ctes = {c.alias.upper() for c in tree.find_all(exp.CTE) if c.alias}
    table_aliases = {t.alias.upper() for t in tree.find_all(exp.Table) if t.alias}
    subq_aliases = {s.alias.upper() for s in tree.find_all(exp.Subquery) if s.alias}
    cols = {c.name.upper() for c in tree.find_all(exp.Column) if c.name and not isinstance(c.this, exp.Star)}
    tables = set()
    for t in tree.find_all(exp.Table):
        nm = t.name.upper()
        if nm in ctes or nm == "DUAL":
            continue
        nm = nm.split("@")[0]                       # TABLE@DBLINK: the table is TABLE
        tables.add(f"{t.db.upper()}.{nm}" if t.db else nm)
    return cols - aliases - _ORACLE_PSEUDO, tables, aliases | ctes | table_aliases | subq_aliases


def _is_simple_single_table(tree: exp.Expression, target: str) -> bool:
    if not isinstance(tree, exp.Select) or tree.find(exp.Join) or tree.find(exp.Subquery) or tree.find(exp.Union) or tree.args.get("with"):
        return False
    tabs = list(tree.find_all(exp.Table))
    return len(tabs) == 1 and f"{tabs[0].db.upper()}.{tabs[0].name.upper()}".endswith(target.split(".")[-1])


def _mentions(tree: exp.Expression, col: str) -> bool:
    w = tree.find(exp.Where)
    return bool(w and any(c.name.upper() == col.upper() for c in w.find_all(exp.Column)))


def _aggregate_only(tree: exp.Expression) -> bool:
    sel = tree if isinstance(tree, exp.Select) else tree.find(exp.Select)
    if not sel or sel.args.get("group"):
        return False
    return all(e.find(exp.AggFunc) is not None for e in sel.expressions)


def examine(sql: str, *, schema: str, table: str, columns: Iterable[str], known_tables: Iterable[str] = (),
            window: Optional[Dict[str, str]] = None, expected: str = "", db_links: Optional[List[str]] = None,
            db_parse: Optional[Callable[[str], Optional[str]]] = None) -> Dict[str, Any]:
    target = f"{schema.upper()}.{table.upper()}"
    cols: Set[str] = {c.upper() for c in columns}
    known = {t.upper() for t in known_tables} | {target}
    fixes: List[str] = []
    issues: List[str] = []
    hallucinated: List[str] = []
    before = sql or ""
    s = _strip(before)
    if s != before.strip():
        fixes.append("removed the trailing ';' / '/' and code fences")
    try:
        guard_select_only(s, db_links)
    except SqlSafetyError as exc:
        return {"status": "blocked", "sql": s, "original": before, "fixes": fixes, "issues": [str(exc)], "hallucinated": []}
    try:
        tree = sqlglot.parse_one(s, read="oracle")
    except sqlglot.errors.ParseError as exc:
        msg = str(exc).splitlines()[0][:300]
        return {"status": "repair", "sql": s, "original": before, "fixes": fixes, "issues": [f"Not valid SQL: {msg}"], "hallucinated": []}

    rendered_in = _oracle(tree)
    tree = _rename_functions(tree, fixes)
    if re.search(r"\bLIMIT\s+\d+|\bTOP\s+\d+", s, re.I):
        fixes.append("LIMIT/TOP is not Oracle - used FETCH FIRST n ROWS ONLY")

    # fact-check identifiers against the catalog
    used_cols, used_tables, _ = _names(tree)
    # qualify bare references to the target table
    for t in tree.find_all(exp.Table):
        if not t.db and t.name.upper() == table.upper():
            t.set("db", exp.to_identifier(schema.upper()))
            fixes.append(f"qualified {table.upper()} as {target}")
    used_tables = {f"{schema.upper()}.{x}" if x == table.upper() else x for x in used_tables}
    foreign_tables = {x for x in used_tables if x not in known}
    single_source = used_tables <= {target}
    if single_source:
        unknown_cols = sorted(c for c in used_cols if c not in cols)
        for c in unknown_cols:
            hallucinated.append(c)
            issues.append(f"column {c} does not exist in {target}")
    for x in sorted(foreign_tables):
        issues.append(f"table {x} was not in the profile - the database parse will confirm whether it exists")

    # date window
    if window and window.get("column") and target in used_tables:
        dc = window["column"].upper()
        if not _mentions(tree, dc):
            if _is_simple_single_table(tree, target):
                cond = exp.condition(f"{dc} >= DATE '{window['from']}' AND {dc} < DATE '{window['to']}' + 1", dialect="oracle")
                tree = tree.where(cond, copy=False)
                fixes.append(f"added the date window {window['from']} to {window['to']} on {dc}")
            else:
                issues.append(f"must filter {dc} to the window {window['from']} - {window['to']} (the table is too large to scan whole)")

    # row cap for row-returning tests
    if not _aggregate_only(tree) and isinstance(tree, exp.Select) and not tree.args.get("limit") and not tree.args.get("fetch"):
        tree = tree.fetch(ROW_CAP) if hasattr(tree, "fetch") else tree
        if tree.args.get("fetch") is None:
            tree = sqlglot.parse_one(_oracle(tree) + f" FETCH FIRST {ROW_CAP} ROWS ONLY", read="oracle")
        fixes.append(f"added FETCH FIRST {ROW_CAP} ROWS ONLY so the result stays small")

    out = _oracle(tree, pretty=True)
    changed = _oracle(tree) != rendered_in or s != before.strip()
    final_sql = out if changed else s

    # the database's own parse (no execution) - only when the SQL is otherwise clean
    if db_parse and not hallucinated and not any("must filter" in i for i in issues):
        err = db_parse(final_sql)
        if err:
            issues.append(err)
            if re.search(r"ORA-00904", err):
                m = re.search(r'"([A-Z0-9_$#]+)"', err)
                if m:
                    hallucinated.append(m.group(1))
        else:
            issues = [i for i in issues if "the database parse will confirm" not in i]

    blocking = [i for i in issues if "the database parse will confirm" not in i]
    status = "repair" if blocking else ("corrected" if fixes else "ok")
    return {"status": status, "sql": final_sql, "original": before, "fixes": list(dict.fromkeys(fixes)),
            "issues": issues, "hallucinated": sorted(set(hallucinated))}


def oracle_parser(env: str, connection: Optional[str]) -> Callable[[str], Optional[str]]:
    """cursor.parse(): Oracle validates syntax, objects and privileges without running."""
    from .ai_reliability_service import data_connection
    from .sql_safety import clear_call_timeout, set_call_timeout

    def parse(sql: str) -> Optional[str]:
        try:
            with data_connection(env, connection) as conn:
                set_call_timeout(conn, 15_000)
                try:
                    with conn.cursor() as cur:
                        cur.parse(sql)
                finally:
                    clear_call_timeout(conn)
            return None
        except Exception as exc:                                  # noqa: BLE001
            return str(exc).splitlines()[0][:300]
    return parse
