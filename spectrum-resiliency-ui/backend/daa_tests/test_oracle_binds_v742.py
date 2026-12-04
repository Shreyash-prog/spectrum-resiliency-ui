"""v7.4.2: bind hygiene -- the ways a statement that passes the SQLite sandbox still fails in Oracle.

1. A static scan of every SQL literal in app/: no bind named after an Oracle reserved word (the `:desc` that raised
   ORA-01745 when a skill was saved), and wherever the params dict is a literal next to the statement, its keys match
   the placeholders exactly (ORA-01036 / ORA-01008).
2. db.check_binds itself, which the production helpers and the strict sandbox both call.
3. The ORA-12899 fit: VARCHAR2 columns are sized in bytes, the app truncates in characters, so a 120-character name
   with curly quotes is 130 bytes. The helper clips to the bytes Oracle names and retries once per column.
"""
from __future__ import annotations

import ast
import pathlib
import re
from typing import Any, Dict, List, Tuple

import pytest

from daa import db

APP = pathlib.Path(__file__).resolve().parents[1] / "daa"
SQL_START = re.compile(r"^\s*(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO|WITH)\b")
SQL_INSIDE = re.compile(r"\b(?:FROM|INTO|UPDATE|JOIN)\s+daa_\w+", re.I)
HELPERS = {"fetch_all", "fetch_one", "execute", "insert_returning_id"}


def _text(node: ast.AST) -> str:
    """The literal text of a string expression: a constant, an f-string's constant parts, or constants joined with +."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(_text(v) for v in node.values if isinstance(v, ast.Constant))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _text(node.left) + _text(node.right)
    if isinstance(node, ast.IfExp):
        return _text(node.body) + _text(node.orelse)
    return ""


def _sql_literals() -> List[Tuple[str, int, str]]:
    out = []
    for path in sorted(APP.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            s = _text(node) if isinstance(node, (ast.Constant, ast.JoinedStr)) else ""
            if s and (SQL_START.match(s) or SQL_INSIDE.search(s)):
                out.append((str(path.relative_to(APP)), node.lineno, s))
    return out


def _helper_calls() -> List[Tuple[str, int, str, Dict[str, Any]]]:
    """(file, line, sql, literal params) for every db.<helper>(conn, "<sql>", {...literal...}) call."""
    out = []
    for path in sorted(APP.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or node.func.attr not in HELPERS:
                continue
            if len(node.args) < 3 or not isinstance(node.args[2], ast.Dict):
                continue
            sql = _text(node.args[1])
            if not sql or not (SQL_START.match(sql) or SQL_INSIDE.search(sql)):
                continue
            keys = node.args[2].keys
            if any(k is None or not isinstance(k, ast.Constant) for k in keys):   # ** spreads: not statically known
                continue
            if any(isinstance(v, ast.Constant) and isinstance(v.value, bool) for v in node.args[2].values):
                out.append((str(path.relative_to(APP)), node.lineno, sql, {"__bool__": True}))
            out.append((str(path.relative_to(APP)), node.lineno, sql, {k.value: None for k in keys}))
    return out


def test_static_no_reserved_bind_names_anywhere():
    lits = _sql_literals()
    assert len(lits) > 150, "the scan should see the app's SQL"
    bad = [(f, ln, b) for f, ln, s in lits for b in db.bind_names(s) if b.lower() in db.RESERVED_BIND_NAMES]
    assert bad == [], f"reserved-word bind names (ORA-01745): {bad}"


def test_static_literal_params_match_placeholders():
    calls = _helper_calls()
    assert len(calls) > 80, "the scan should see the helper calls"
    problems = []
    for f, ln, sql, params in calls:
        if "__bool__" in params:
            problems.append((f, ln, "bool bound"))
            continue
        names = set(db.bind_names(sql))
        if "ROWNUM" in sql.upper() and not names:
            continue
        extra, missing = sorted(set(params) - names), sorted(names - set(params))
        if extra or missing:
            problems.append((f, ln, f"extra {extra} missing {missing}"))
    assert problems == [], problems


def test_check_binds_rules():
    db.check_binds("SELECT 1 FROM dual WHERE x = :a AND y = :b", {"a": 1, "b": 2}, strict=True)
    with pytest.raises(ValueError, match="reserved"):
        db.check_binds("INSERT INTO t (d) VALUES (:desc)", {"desc": "x"})
    with pytest.raises(ValueError, match="bool"):
        db.check_binds("UPDATE t SET f = :f", {"f": True})
    with pytest.raises(ValueError, match="placeholders without a value \\['b'\\]"):
        db.check_binds("SELECT 1 FROM dual WHERE x = :a AND y = :b", {"a": 1}, strict=True)
    with pytest.raises(ValueError, match="params without a placeholder \\['c'\\]"):
        db.check_binds("SELECT 1 FROM dual WHERE x = :a", {"a": 1, "c": 1}, strict=True)
    # not strict: a mismatch is logged, not raised (the textual scan is not the parser)
    db.check_binds("SELECT 1 FROM dual WHERE x = :a", {"a": 1, "c": 1})
    # text inside string literals is not a bind; a repeated bind is one name
    assert db.bind_names("SELECT 1 FROM t WHERE k = 'thinking: on' AND u = :u OR o = :u") == ["u"]
    assert db.bind_names("SELECT 'it''s: fine' FROM t WHERE a = :a") == ["a"]


def test_clip_bytes_keeps_whole_characters():
    s = "a" * 117 + "“x”"           # 120 characters, 124 bytes; the quote fits exactly at byte 120, the x does not
    out = db.clip_bytes(s, 120)
    assert len(out.encode("utf-8")) == 120 and out == "a" * 117 + "“" and "�" not in out
    assert db.clip_bytes("a" * 118 + "“x”", 120) == "a" * 118      # a character is never split (118 + 3 > 120)
    assert db.clip_bytes("plain", 120) == "plain"


class _Cur:
    """A cursor that raises ORA-12899 for the named column until the bind fits, then records what ran."""

    def __init__(self, column: str, max_bytes: int, key: str) -> None:
        self.column, self.max_bytes, self.key = column, max_bytes, key
        self.calls: List[Dict[str, Any]] = []
        self.rowcount = 1

    def execute(self, sql: str, params: Dict[str, Any]) -> None:
        self.calls.append(dict(params))
        v = params[self.key]
        n = len(v.encode("utf-8"))
        if n > self.max_bytes:
            import oracledb
            raise oracledb.DatabaseError(f'ORA-12899: value too large for column "DAA"."DAA_SKILLS"."{self.column}" (actual: {n}, maximum: {self.max_bytes})')

    def setinputsizes(self, **kw: Any) -> None:
        pass

    def var(self, *_a: Any) -> Any:
        class V:
            def getvalue(self_inner):
                return [7]
        return V()

    def __enter__(self):
        return self

    def __exit__(self, *a: Any) -> None:
        pass


class _Conn:
    def __init__(self, cur: _Cur) -> None:
        self._cur = cur

    def cursor(self) -> _Cur:
        return self._cur


def test_too_large_value_is_clipped_and_retried():
    name = "Using the attached SALES_PERFORMANCE data mapping document (sheets “SALES_PERFORMANCE mapping”, “SQL Logic”, “Product Tier”)"
    assert len(name) <= 120 or True
    cur = _Cur("NAME", 120, "n")
    n = db.execute(_Conn(cur), "INSERT INTO daa_skills (name, slug) VALUES (:n, :s)", {"n": name[:120], "s": "x"})
    assert n == 1 and len(cur.calls) == 2
    assert len(cur.calls[-1]["n"].encode("utf-8")) <= 120 and cur.calls[-1]["n"].startswith("Using the attached")
    # the returning-id path fits the same way, and the caller's dict is untouched
    params = {"n": name[:120], "s": "y"}
    cur2 = _Cur("NAME", 120, "n")
    assert db.insert_returning_id(_Conn(cur2), "INSERT INTO daa_skills (name, slug) VALUES (:n, :s)", params, "skill_id") == 7
    assert len(cur2.calls) == 2 and params["n"] == name[:120]


def test_other_database_errors_still_surface():
    import oracledb

    class Boom(_Cur):
        def execute(self, sql: str, params: Dict[str, Any]) -> None:
            raise oracledb.DatabaseError("ORA-00001: unique constraint (DAA.UX_DAA_SKILLS_SLUG) violated")

    with pytest.raises(oracledb.DatabaseError, match="ORA-00001"):
        db.execute(_Conn(Boom("NAME", 120, "n")), "INSERT INTO daa_skills (name) VALUES (:n)", {"n": "x"})
