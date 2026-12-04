"""SQL conversion and checking for generated code. Deterministic (sqlglot); never executes anything.

  convert(sql, source, target)  -> the converted text AND a report of every construct that was not converted or needs a person to look
  validate(sql, dialect)        -> does it parse in that dialect (all statements), with the problems found

A conversion never drops anything silently: a statement that cannot be parsed is returned unchanged and listed, a hint that has no equivalent is listed,
a function sqlglot does not know passes through and is listed, and constructs that have no mechanical equivalent (CONNECT BY, the (+) join, ROWNUM,
packages) are listed with the usual rewrite. Claude does the listed parts; the report is what it is told to finish, and what the person is shown.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

import sqlglot
from sqlglot import exp
from sqlglot.errors import ErrorLevel, ParseError, UnsupportedError

from . import etl_platforms


def _dialect(name: Optional[str]) -> Optional[str]:
    """None means unknown; '' means generic ANSI (sqlglot's default dialect)."""
    return etl_platforms.dialect_of(name)


class _Catch(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.msgs: List[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.msgs.append(record.getMessage())


# (regex on the source text without strings/comments, construct, why it needs a person, the usual rewrite)
_MANUAL = [
    (r"\bconnect\s+by\b", "CONNECT BY / START WITH", "hierarchical query: no mechanical equivalent", "recursive CTE (WITH RECURSIVE) with an anchor and a recursive member; carry LEVEL as a counter"),
    (r"\(\s*\+\s*\)", "(+) outer join operator", "Oracle's old outer-join syntax", "rewrite as LEFT / RIGHT JOIN ... ON; the (+) side is the optional one"),
    (r"\brownum\b", "ROWNUM", "row numbering before ordering",
     "ROWNUM filters rows BEFORE GROUP BY and ORDER BY: to keep the meaning, take the first n rows in a subquery (SELECT ... LIMIT n) and aggregate over it. "
     "LIMIT after ORDER BY, or ROW_NUMBER() OVER (ORDER BY ...), is right only when the source ordered first in a subquery"),
    (r"\b(?:sysdate|systimestamp|current_date)\b\s*\)?\s*[-+]\s*[\d:(]|\btrunc\s*\([^()]*\)\s*[-+]\s*[\d:(]", "date plus or minus a number of days",
     "Oracle adds days to a date with + and -; most targets do not", "use the target's date function, for example DATE_SUB(CURRENT_DATE(), INTERVAL n DAY) in BigQuery, "
     "DATEADD(day, -n, CURRENT_DATE()) in Snowflake, date_sub(current_date(), n) in Spark; check every date comparison in the output"),
    (r"\browid\b", "ROWID", "physical row address", "use a business key, or ROW_NUMBER() when only uniqueness is needed"),
    (r"\b(?:dbms|utl|apex)_\w+\s*[.(]", "Oracle package call (DBMS_*/UTL_*)", "package functions do not exist elsewhere", "replace with the target's equivalent function or move the logic out of SQL"),
    (r"\b\w+\.(?:nextval|currval)\b", "sequence NEXTVAL / CURRVAL", "sequences differ by platform", "IDENTITY / AUTOINCREMENT column, GENERATE_UUID() or a sequence object in the target"),
    (r"\bpivot\s*\(|\bunpivot\s*\(", "PIVOT / UNPIVOT", "syntax differs per platform", "conditional aggregation (SUM(CASE WHEN ...)) or the target's PIVOT form"),
    (r"\bmodel\s+(?:partition|dimension|main)\b", "MODEL clause", "Oracle-only spreadsheet clause", "rewrite with window functions or a recursive CTE"),
    (r"\bbegin\b[\s\S]*\bend\s*;", "PL/SQL block", "procedural code", "convert to the target's scripting (BigQuery scripting, Snowflake Scripting, Spark SQL + Python) by hand"),
    (r"%(?:type|rowtype)\b", "%TYPE / %ROWTYPE", "PL/SQL anchored types", "declare the types explicitly"),
    (r"\bflashback\b|\bas\s+of\s+(?:timestamp|scn)\b", "flashback query", "Oracle time travel", "the target's time travel (BigQuery FOR SYSTEM_TIME AS OF, Snowflake AT, Delta VERSION AS OF)"),
    (r"@\s*[a-z][\w.]*", "database link (@link)", "remote object", "a federated table, external table or an ingestion step in the target"),
]


_BQ_TODAY = r"(?:DATE_TRUNC\(CURRENT_(?:TIMESTAMP|DATETIME|DATE)\(\), (?:DD|DAY)\)|TIMESTAMP_TRUNC\(CURRENT_TIMESTAMP\(\), (?:DD|DAY)\))"


def _bigquery_dates(out: str) -> str:
    """TRUNC(SYSDATE) - n arrives as DATE_TRUNC(CURRENT_TIMESTAMP(), DD) - n, which BigQuery rejects. Only this exact shape is rewritten; anything else is
    left for the review list."""
    out = re.sub(_BQ_TODAY + r"\s*-\s*(\d+)\b", lambda m: f"DATE_SUB(CURRENT_DATE(), INTERVAL {m.group(1)} DAY)", out)
    out = re.sub(_BQ_TODAY + r"\s*\+\s*(\d+)\b", lambda m: f"DATE_ADD(CURRENT_DATE(), INTERVAL {m.group(1)} DAY)", out)
    return re.sub(_BQ_TODAY, "CURRENT_DATE()", out)


def _plain(sql: str) -> str:
    s = re.sub(r"/\*[\s\S]*?\*/", " ", sql)
    s = re.sub(r"--[^\n]*", " ", s)
    return re.sub(r"'(?:[^']|'')*'", "''", s)


def _statements(sql: str, dialect: str) -> List[str]:
    """Split on top-level semicolons by parsing; falls back to a plain split if the whole text does not parse."""
    try:
        trees = sqlglot.parse(sql, read=dialect or None, error_level=ErrorLevel.RAISE)
        return [t.sql(dialect=dialect or None) for t in trees if t is not None]
    except Exception:                                                  # noqa: BLE001
        return [x.strip() for x in sql.split(";") if x.strip()]


def validate(sql: str, dialect: Optional[str] = None) -> Dict[str, Any]:
    """Parse every statement in the dialect. Returns {ok, statements, problems}."""
    d = '' if dialect in (None, '') else _dialect(dialect)
    if d is None:
        return {"ok": False, "statements": 0, "problems": [f"Unknown SQL dialect: {dialect!r}"]}
    if not (sql or "").strip():
        return {"ok": False, "statements": 0, "problems": ["There is no SQL."]}
    problems: List[str] = []
    n = 0
    for i, part in enumerate(_split(sql), 1):
        if not part.strip():
            continue
        try:
            tree = sqlglot.parse_one(part, read=d or None, error_level=ErrorLevel.RAISE)
            n += 1
            if tree is None:
                problems.append(f"Statement {i} is empty.")
            elif isinstance(tree, exp.Command) and not re.match(r"\s*(?:begin|declare|call|execute|set|use|comment)\b", part, re.I):
                problems.append(f"Statement {i} was read as an unrecognised command ({part.strip()[:40]}...); check the syntax.")
        except ParseError as exc:
            problems.append(f"Statement {i} does not parse in {d or 'ANSI'}: {str(exc).splitlines()[0][:200]}")
        except Exception as exc:                                       # noqa: BLE001
            problems.append(f"Statement {i} could not be checked: {type(exc).__name__}")
    return {"ok": not problems, "statements": n, "problems": problems}


def _split(sql: str) -> List[str]:
    """Statements split at semicolons outside strings and comments (a BEGIN...END block stays whole)."""
    out, cur, i, n = [], [], 0, len(sql)
    depth = 0
    while i < n:
        c = sql[i]
        if c == "'":
            j = i + 1
            while j < n:
                if sql[j] == "'" and j + 1 < n and sql[j + 1] == "'":
                    j += 2
                    continue
                if sql[j] == "'":
                    break
                j += 1
            cur.append(sql[i:j + 1]); i = j + 1; continue
        if sql.startswith("--", i):
            j = sql.find("\n", i); j = n if j < 0 else j
            cur.append(sql[i:j]); i = j; continue
        if sql.startswith("/*", i):
            j = sql.find("*/", i + 2); j = n if j < 0 else j + 2
            cur.append(sql[i:j]); i = j; continue
        m = re.match(r"\b(begin|end)\b", sql[i:], re.I)
        if m and (i == 0 or not (sql[i - 1].isalnum() or sql[i - 1] == "_")):
            depth += 1 if m.group(1).lower() == "begin" else -1
            depth = max(depth, 0)
        if c == ";" and depth == 0:
            out.append("".join(cur)); cur = []; i += 1; continue
        cur.append(c); i += 1
    if "".join(cur).strip():
        out.append("".join(cur))
    return out


def convert(sql: str, source: str, target: str) -> Dict[str, Any]:
    """Transpile source -> target and report everything that was not converted. `needs_review` is true when the report is not empty."""
    s, t = _dialect(source), _dialect(target)
    if s is None or t is None:
        bad = source if s is None else target
        return {"ok": False, "error": f"Unknown SQL dialect: {bad!r}. Known: {', '.join(sorted(etl_platforms.DIALECTS))}.", "unconverted": [], "statements": [], "sql": ""}
    unconverted: List[Dict[str, Any]] = []
    warnings: List[str] = []
    statements: List[Dict[str, Any]] = []
    out_parts: List[str] = []
    lg = logging.getLogger("sqlglot")
    for i, part in enumerate(_split(sql or ""), 1):
        if not part.strip():
            continue
        h = _Catch()
        lg.addHandler(h)
        try:
            tree = sqlglot.parse_one(part, read=s or None, error_level=ErrorLevel.RAISE)
            try:
                out = tree.sql(dialect=t or None, pretty=True, unsupported_level=ErrorLevel.RAISE)
            except UnsupportedError as exc:
                out = tree.sql(dialect=t or None, pretty=True, unsupported_level=ErrorLevel.IGNORE)
                unconverted.append({"statement": i, "construct": "unsupported by the target", "why": str(exc).splitlines()[0][:220],
                                    "action": "check this part of the output by hand"})
            ok = True
            for fn in tree.find_all(exp.Anonymous):                    # a function sqlglot does not know passes through unchanged
                unconverted.append({"statement": i, "construct": f"function {fn.name}()", "why": f"not a known {source} function, left as written",
                                    "action": f"replace with the {target} equivalent"})
            for hint in tree.find_all(exp.Hint):
                unconverted.append({"statement": i, "construct": "optimizer hint", "why": "hints do not carry over", "action": f"dropped from the output; re-tune for {target} if it mattered: {hint.sql()[:80]}"})
        except (ParseError, Exception) as exc:                         # noqa: BLE001
            out, ok = part.strip(), False
            unconverted.append({"statement": i, "construct": "statement not converted", "why": (str(exc).splitlines() or [type(exc).__name__])[0][:220],
                                "action": "returned unchanged; rewrite it for the target by hand"})
        finally:
            lg.removeHandler(h)
        warnings += [m[:200] for m in h.msgs]
        plain = _plain(part)
        for rx, name, why, action in _MANUAL:
            if re.search(rx, plain, re.I):
                if (s == "oracle" or "oracle" in (source or "").lower()) or name in ("optimizer hint",):
                    unconverted.append({"statement": i, "construct": name, "why": why, "action": action})
        if ok and t == "bigquery":
            out = _bigquery_dates(out)
        statements.append({"index": i, "converted": ok, "source": part.strip(), "target": out})
        out_parts.append(out.rstrip().rstrip(";") + ";")
    seen, dedup = set(), []
    for u in unconverted:
        k = (u["statement"], u["construct"])
        if k not in seen:
            seen.add(k); dedup.append(u)
    return {"ok": all(x["converted"] for x in statements) and bool(statements), "source_dialect": source, "target_dialect": target, "sql": "\n\n".join(out_parts),
            "statements": statements, "unconverted": dedup, "warnings": warnings[:20], "needs_review": bool(dedup),
            "note": "Every item in `unconverted` must be finished by hand or by Claude and named in the answer; none may be dropped silently." if dedup else "No construct needed review."}
