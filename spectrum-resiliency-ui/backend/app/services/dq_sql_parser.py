"""
Reverse-engineer DQ rules from a saved dq_sql string.

The framework's generated SQL has a well-known shape:

    SELECT alias.*, CASE WHEN alias.ERROR_CODE IS NOT NULL THEN 'F' ELSE 'S' END
    FROM (
       SELECT src.*,
              NULLIF(TRIM(BOTH '|' FROM ((CASE WHEN ... THEN 'TOKEN|' END) || ...)), '')
                  AS ERROR_CODE,
              NULLIF(TRIM(BOTH '|' FROM ((CASE WHEN ... THEN '...is NULL|' END) || ...)), '')
                  AS ERROR_MSG
       FROM SCHEMA.TABLE alias
       WHERE alias.SNAPSHOT_DT >= :window_start AND alias.SNAPSHOT_DT < :window_end
    ) outer

We extract every CASE WHEN clause from the ERROR_CODE projection and pattern-match
each into a recognisable rule_id. Anything we can't classify gets returned as a
CUSTOM_EXPRESSION so the user can still see and edit it.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

from ..utils.logger import get_logger

log = get_logger("dq_parser")


# A "case_block" looks like:
#   (CASE WHEN <condition> THEN '<token>|' END)
# We pull (condition, token) pairs out of the ERROR_CODE projection.
_CASE_RE = re.compile(
    r"\(?\s*CASE\s+WHEN\s+(?P<cond>.+?)\s+THEN\s+'(?P<tok>[^']+)\|?'\s*END\s*\)?",
    re.IGNORECASE | re.DOTALL,
)


def _extract_error_code_section(sql: str) -> str:
    """Grab the substring of the SQL that contains the ERROR_CODE projection."""
    # Start at first 'NULLIF' before 'AS ERROR_CODE', end just before 'AS ERROR_CODE'.
    upper = sql.upper()
    idx_ec = upper.find("AS ERROR_CODE")
    if idx_ec < 0:
        return ""
    # Walk back to find the matching NULLIF that opened it
    idx_nullif = upper.rfind("NULLIF", 0, idx_ec)
    if idx_nullif < 0:
        return ""
    return sql[idx_nullif:idx_ec]


def _classify(cond: str, tok: str) -> Dict[str, Any]:
    """Map a (condition, token) pair to a rule object."""
    cond_clean = " ".join(cond.split())
    tok_upper = tok.upper().strip().rstrip("|")

    # ---- DUPLICATE on a list of columns ----
    m = re.search(
        r"COUNT\(\*\)\s+OVER\s*\(\s*PARTITION\s+BY\s+(?P<cols>[^)]+)\)\s*>\s*1",
        cond_clean,
        re.IGNORECASE,
    )
    if m:
        cols = [
            c.strip().split(".")[-1].upper()  # strip alias prefix
            for c in m.group("cols").split(",")
            if c.strip()
        ]
        return {
            "rule_id": "DUPLICATE_CHECK" if len(cols) > 1 else "HASH_UNIQUENESS_CHECK",
            "columns": cols if len(cols) > 1 else None,
            "column":  cols[0] if len(cols) == 1 else None,
            "error_code": tok_upper or None,
        }

    # ---- NOT IN (literal list) — INVALID_VALUE_CHECK ----
    m = re.search(
        r"(\w+\.)?(?P<col>\w+)\s+IS\s+NOT\s+NULL\s+AND\s+(\w+\.)?\w+\s+NOT\s+IN\s*\((?P<vals>[^)]+)\)",
        cond_clean,
        re.IGNORECASE,
    )
    if m:
        raw_vals = [v.strip().strip("'") for v in m.group("vals").split(",")]
        # Coerce numerics
        vals: List[Any] = []
        for v in raw_vals:
            try:
                vals.append(int(v) if v.lstrip("-").isdigit() else float(v))
            except ValueError:
                vals.append(v)
        return {
            "rule_id": "INVALID_VALUE_CHECK",
            "column": m.group("col").upper(),
            "values": vals,
            "error_code": tok_upper or None,
        }

    # ---- IS NULL — NOT_NULL ----
    m = re.search(r"(?:\w+\.)?(?P<col>\w+)\s+IS\s+NULL\s*$", cond_clean, re.IGNORECASE)
    if m:
        return {
            "rule_id": "NOT_NULL",
            "column": m.group("col").upper(),
            "error_code": tok_upper or None,
        }

    # ---- LENGTH(col) > N — LENGTH_CHECK ----
    m = re.search(
        r"LENGTH\(\s*(?:\w+\.)?(?P<col>\w+)\s*\)\s*>\s*(?P<n>\d+)",
        cond_clean,
        re.IGNORECASE,
    )
    if m:
        return {
            "rule_id": "LENGTH_CHECK",
            "column": m.group("col").upper(),
            "length": int(m.group("n")),
            "error_code": tok_upper or None,
        }

    # ---- LENGTH(col) < N — MIN_LENGTH_CHECK ----
    m = re.search(
        r"LENGTH\(\s*(?:TRIM\()?(?:\w+\.)?(?P<col>\w+)\)?\s*\)\s*<\s*(?P<n>\d+)",
        cond_clean,
        re.IGNORECASE,
    )
    if m:
        return {
            "rule_id": "MIN_LENGTH_CHECK",
            "column": m.group("col").upper(),
            "length": int(m.group("n")),
            "error_code": tok_upper or None,
        }

    # ---- col < 0 — NEGATIVE_VALUE_CHECK ----
    m = re.search(r"(?:\w+\.)?(?P<col>\w+)\s*<\s*0\s*$", cond_clean, re.IGNORECASE)
    if m:
        return {
            "rule_id": "NEGATIVE_VALUE_CHECK",
            "column": m.group("col").upper(),
            "error_code": tok_upper or None,
        }

    # ---- col <= 0 (positive check pattern: NOT NULL AND <= 0) ----
    m = re.search(
        r"(?:\w+\.)?(?P<col>\w+)\s+IS\s+NOT\s+NULL\s+AND\s+(?:\w+\.)?\w+\s*<=\s*0",
        cond_clean,
        re.IGNORECASE,
    )
    if m:
        return {
            "rule_id": "POSITIVE_VALUE_CHECK",
            "column": m.group("col").upper(),
            "error_code": tok_upper or None,
        }

    # ---- col > SYSDATE — FUTURE_DATE_CHECK ----
    if re.search(r">\s*SYSDATE", cond_clean, re.IGNORECASE):
        m = re.search(r"(?:\w+\.)?(?P<col>\w+)\s*>\s*SYSDATE", cond_clean, re.IGNORECASE)
        if m:
            return {
                "rule_id": "FUTURE_DATE_CHECK",
                "column": m.group("col").upper(),
                "error_code": tok_upper or None,
            }

    # ---- TRUNC(date_a) > TRUNC(date_b) — CROSS_FIELD_DATE_ORDER ----
    m = re.search(
        r"TRUNC\(\s*(?:\w+\.)?(?P<a>\w+)\s*\)\s*>\s*TRUNC\(\s*(?:\w+\.)?(?P<b>\w+)\s*\)",
        cond_clean,
        re.IGNORECASE,
    )
    if m:
        return {
            "rule_id": "CROSS_FIELD_DATE_ORDER",
            "column":   m.group("b").upper(),     # column A (should be earlier)
            "column_b": m.group("a").upper(),     # column B (should be later)
            "error_code": tok_upper or None,
        }

    # Fallback — preserve as a custom expression so it's still editable
    return {
        "rule_id": "CUSTOM_EXPRESSION",
        "expression": cond_clean,
        "error_code": tok_upper or None,
    }


def parse_dq_sql_to_rules(dq_sql: str) -> List[Dict[str, Any]]:
    """
    Best-effort reconstruction of DQ rules from a generated SQL string.

    Returns a list of dicts that match the DQRule schema. Falls back to
    CUSTOM_EXPRESSION for clauses we can't recognise so nothing is silently
    dropped.
    """
    if not dq_sql or not isinstance(dq_sql, str):
        return []

    section = _extract_error_code_section(dq_sql)
    if not section:
        return []

    rules: List[Dict[str, Any]] = []
    seen: set = set()
    for m in _CASE_RE.finditer(section):
        cond, tok = m.group("cond"), m.group("tok")
        rule = _classify(cond, tok)
        # De-dup by (rule_id, column, columns, expression)
        key = (
            rule.get("rule_id"),
            rule.get("column"),
            tuple(rule.get("columns") or []),
            rule.get("expression"),
        )
        if key in seen:
            continue
        seen.add(key)
        rules.append(rule)
    return rules
