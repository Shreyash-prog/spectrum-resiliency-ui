"""Secrets and personal data stay on the server.

  scan_text(text) -> [{kind, count}]     what secret patterns the text holds (for warnings and tests)
  mask(text) -> str                      the text with each secret replaced by [redacted: kind] (detectors: app/security/redact.py)
  mask_obj(obj) -> obj                   the same, through nested dicts and lists
  mask_pii_rows(columns, rows, env)      column-name-driven masking of values, as consistent tokens (EMAIL#a3f9) so joins and counts still work
  pii_policy(env) / set_unmask(...)      PROD masks by default; an explicit, audited action turns it off for a person and environment

Used where text leaves for Claude (document extraction, tool results) and where code leaves for the person (generated files).
"""
from __future__ import annotations

import hashlib
import os
import re
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

def scan_text(text: str) -> List[Dict[str, Any]]:
    """What secret patterns the text holds, as [{kind, count}] (types only). The detectors live in app/security/redact.py, the one redaction module."""
    from ..security import redact as _r
    return _r.summarize(_r.scan(text or "", pii="grouped"))


def mask(text: str, *, actor: str = "", where: str = "") -> str:
    if not text:
        return text or ""
    from ..security import redact as _r
    text, found = _r.redact_text(text, pii="grouped")
    n = len(found)
    if n:
        try:
            from . import trace
            trace.count("redaction_hits", n)
            if where:
                trace.audit_note(actor, "SECRETS_REDACTED", f"{where}: {n} value(s): {_r.finding_types(found)}")
        except Exception:                                              # noqa: BLE001
            pass
    return text


def mask_obj(v: Any, *, actor: str = "", where: str = "") -> Any:
    if isinstance(v, str):
        return mask(v, actor=actor, where=where)
    if isinstance(v, list):
        return [mask_obj(x, actor=actor, where=where) for x in v]
    if isinstance(v, dict):
        return {k: mask_obj(x, actor=actor, where=where) for k, x in v.items()}
    return v


# ------------------------------------------------------------------ personal data by column name
_PII_COLS: List[Tuple[str, "re.Pattern[str]"]] = [
    ("SSN", re.compile(r"(?i)(^|_)(ssn|social_?sec\w*|tax_?id|national_?id)($|_)")),
    ("EMAIL", re.compile(r"(?i)(^|_)e?_?mail(_?addr\w*)?($|_)")),
    ("PHONE", re.compile(r"(?i)(^|_)(phone|mobile|cell|fax|tel(ephone)?)(_?(no|num\w*))?($|_)")),
    ("DOB", re.compile(r"(?i)(^|_)(dob|birth_?(date|dt|day)|date_of_birth)($|_)")),
    ("NAME", re.compile(r"(?i)(^|_)(first|last|middle|full|given|sur)_?name($|_)|^(cust(omer)?|person|contact|member|subscriber)_name$")),
    ("ADDR", re.compile(r"(?i)(^|_)(street|address|addr)(_?(line)?_?\d?)($|_)|(^|_)(zip|postal)(_?code)?($|_)")),
    ("ACCT", re.compile(r"(?i)(^|_)(acct|account)_?(no|num\w*|nbr)($|_)|(^|_)(card|credit_?card|cc)_?(no|num\w*)($|_)|(^|_)(ban|iban)($|_)")),
]
_UNMASK: Dict[Tuple[str, str], float] = {}                             # (actor, env) -> until
_UNMASK_SECONDS = 15 * 60


def pii_policy(env: str) -> bool:
    """True when personal data is masked for this environment. PROD always starts on; SO_PII_MASK=on|off|prod (default prod) sets the rest."""
    mode = (os.environ.get("SO_PII_MASK") or "prod").lower()
    if mode in ("on", "all", "1", "true"):
        return True
    if mode in ("off", "0", "false"):
        return False
    return (env or "").upper() in ("PROD", "PRD", "PRODUCTION")


def set_unmask(actor: str, env: str, on: bool = True) -> Dict[str, Any]:
    """The explicit action that shows real values for 15 minutes, for this person and environment. The caller must have the person's confirmation; this writes the audit row."""
    key = (actor or "", (env or "").upper())
    if on:
        _UNMASK[key] = time.time() + _UNMASK_SECONDS
    else:
        _UNMASK.pop(key, None)
    try:
        from .. import auth_db
        auth_db.audit(actor, "PII_UNMASK" if on else "PII_REMASK", details=f"env={env}")
    except Exception:                                                  # noqa: BLE001
        pass
    return {"unmasked": on, "env": env, "expires_in_s": _UNMASK_SECONDS if on else 0}


def masking_active(actor: str, env: str) -> bool:
    if not pii_policy(env):
        return False
    return _UNMASK.get((actor or "", (env or "").upper()), 0) < time.time()


def pii_kind(column: str) -> Optional[str]:
    c = (column or "").strip().upper()
    for kind, rx in _PII_COLS:
        if rx.search(c):
            return kind
    return None


def token(kind: str, value: Any) -> str:
    """The same value always gives the same token, so group-bys, joins and distinct counts still work."""
    h = hashlib.sha256(f"{kind}|{value}".encode("utf-8", "replace")).hexdigest()[:4]
    return f"{kind}#{h}"


# ---- counts are not personal data
# A real run masked the agent's own aggregate column `b2_phone` (a COUNT) because its alias contains "phone". A value is personal data because of what it
# IS, not because of what its column is called, so a name match alone no longer masks:
#   - the SQL says the output column is a statistic (COUNT / SUM / AVG / MEDIAN / STDDEV / VARIANCE / PERCENTILE..., alone or inside arithmetic,
#     ROUND, NVL, CASE) and its values are numbers: never masked;
#   - the name is a real column's name in full (PHONE, PHONE_NBR, CUSTOMER_EMAIL as the pattern reads it): always masked, whatever the values look like;
#   - the name only CONTAINS the word (b2_phone, n_email, phone_cnt): left clear only when every value is a number that does not have the shape of the
#     real thing (a 10-15 digit phone, a 9 digit SSN, a long account number, a ZIP, a yyyymmdd date). MIN / MAX / LISTAGG return a real value, so they are
#     judged by the same rule, never waved through.
_NUMERIC_TEXT = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_STAT_AGGS = ("Count", "Sum", "Avg", "Median", "Stddev", "StddevPop", "StddevSamp", "Variance", "VariancePop", "PercentileCont", "PercentileDisc", "ApproxDistinct",
              "ApproxQuantile", "CountIf", "Corr", "CovarPop", "CovarSamp", "Quantile")
_STAT_NAMES = re.compile(r"^(?:COUNT|SUM|AVG|MEDIAN|STDDEV\w*|VARIANCE|VAR_\w+|PERCENTILE_\w+|APPROX_\w+|RATIO_TO_REPORT|CUME_DIST|PERCENT_RANK|NTILE|ROW_NUMBER|RANK|DENSE_RANK|REGR_\w+|CORR|COVAR_\w+)$", re.I)


def _is_number(v: Any) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return True
    if isinstance(v, str):
        return bool(_NUMERIC_TEXT.match(v.strip()))
    try:
        import decimal
        return isinstance(v, decimal.Decimal)
    except Exception:                                                  # noqa: BLE001
        return False


def _looks_real(kind: str, v: Any) -> bool:
    """A NUMBER that has the shape of the real thing for this kind of personal data."""
    text = str(v).strip()
    whole = text.split(".")[0].lstrip("+-")
    if "." in text and text.split(".", 1)[1].strip("0"):
        return False                                                   # 12.5 is a rate or an average, never a phone number or an SSN
    n = len(whole)
    if kind == "PHONE":
        return 10 <= n <= 15
    if kind == "SSN":
        return n == 9
    if kind == "ACCT":
        return n >= 8
    if kind == "ADDR":
        return n in (5, 9)
    if kind == "DOB":
        return n == 8 and whole[:2] in ("19", "20")
    return False                                                       # an e-mail address or a name is never a number


def _whole_name(column: str, kind: str) -> bool:
    """True when the name IS a personal-data column's name (the pattern accounts for all of it), not an alias that merely contains the word."""
    c = (column or "").strip().upper()
    for k, rx in _PII_COLS:
        if k != kind:
            continue
        for m in rx.finditer(c):
            if m.start() == 0 and m.end() == len(c):
                return True
    return False


def output_kinds(sql: str) -> Dict[str, str]:
    """{OUTPUT COLUMN: 'stat' | 'value'} for the outermost SELECT list of `sql`: 'stat' when every column the expression reads sits inside a counting or
    statistical aggregate (COUNT(x), ROUND(100 * COUNT(a) / COUNT(*), 1), SUM(CASE WHEN phone IS NULL THEN 1 ELSE 0 END)); 'value' when it can return a
    stored value (a bare column, MIN, MAX, LISTAGG, any scalar function of a column). Empty when the SQL cannot be read (the caller then judges by values)."""
    out: Dict[str, str] = {}
    if not sql or not isinstance(sql, str) or len(sql) > 200_000:
        return out
    try:
        import sqlglot
        from sqlglot import exp
        tree = sqlglot.parse_one(sql.strip().rstrip(";"), read="oracle")
        selects = list(getattr(tree, "selects", None) or [])
    except Exception:                                                  # noqa: BLE001
        return out
    stat_types = tuple(getattr(exp, n) for n in _STAT_AGGS if hasattr(exp, n))

    def is_stat_node(node: Any) -> bool:
        if stat_types and isinstance(node, stat_types):
            return True
        name = ""
        if isinstance(node, exp.Anonymous):
            name = str(node.this or "")
        elif isinstance(node, exp.Func):
            name = str(node.sql_name() if hasattr(node, "sql_name") else "")
        return bool(name and _STAT_NAMES.match(name))
    for e in selects:
        try:
            name = str(e.alias_or_name or "").upper()
            body = e.unalias() if hasattr(e, "unalias") else e
            if not name or isinstance(body, exp.Star):
                continue
            cols = list(body.find_all(exp.Column))
            has_stat = any(is_stat_node(n) for n in body.walk())
            if not has_stat:
                out[name] = "value"
                continue
            covered = True
            for c in cols:
                node, ok = c.parent, False
                while node is not None:
                    if is_stat_node(node):
                        ok = True
                        break
                    if node is body:
                        break
                    node = node.parent
                if not ok:
                    covered = False
                    break
            out[name] = "stat" if covered else "value"
        except Exception:                                              # noqa: BLE001
            continue
    return out


def _clear_column(column: str, kind: str, values: List[Any], sql_kind: Optional[str]) -> bool:
    """True when a column whose NAME matched a personal-data pattern holds counts or statistics, not personal data (see the note above)."""
    vals = [v for v in values if v not in (None, "")]
    if not vals or kind == "PII" or not all(_is_number(v) for v in vals):
        return False
    if sql_kind == "stat":
        return True
    if _whole_name(column, kind):
        return False
    return not any(_looks_real(kind, v) for v in vals)


def mask_pii_rows(columns: Iterable[str], rows: List[Any], env: str, actor: str = "", extra_pii: Iterable[str] = (), sql: Optional[str] = None) -> Tuple[List[Any], List[str]]:
    """Rows as lists (or dicts keyed by column). Returns (masked rows, the columns that were masked). `sql` is the statement that produced the rows, when
    known: an output column that is a count or a statistic is never masked, whatever its alias (see _clear_column)."""
    cols = list(columns)
    extra = {c.upper() for c in extra_pii}
    kinds = {i: (pii_kind(c) or ("PII" if c.upper() in extra else None)) for i, c in enumerate(cols)}
    if not any(kinds.values()) or not masking_active(actor, env):
        return rows, []
    by_sql = output_kinds(sql) if sql else {}
    for i, k in list(kinds.items()):
        if not k:
            continue
        vals = [(r.get(cols[i]) if isinstance(r, dict) else (r[i] if isinstance(r, (list, tuple)) and i < len(r) else None)) for r in rows]
        if _clear_column(str(cols[i]), k, vals, by_sql.get(str(cols[i]).strip().upper())):
            kinds[i] = None
    hit = [cols[i] for i, k in kinds.items() if k]
    if not hit:
        return rows, []
    out = []
    for r in rows:
        if isinstance(r, dict):
            out.append({c: (token(kinds[i], v) if kinds.get(i) and v not in (None, "") else v) for i, (c, v) in enumerate(((c, r.get(c)) for c in cols))})
        else:
            out.append([token(kinds[i], v) if kinds.get(i) and v not in (None, "") else v for i, v in enumerate(r)])
    try:
        from . import trace
        trace.count("pii_masked_columns", len(hit))
    except Exception:                                                  # noqa: BLE001
        pass
    return out, hit


def mask_files(files: Dict[str, str], *, actor: str = "") -> Tuple[Dict[str, str], List[Dict[str, Any]]]:
    """Generated project files ({path: text}): secrets masked, plus a report [{file, kind, count}] for the README / answer. For the ETL deliver step."""
    out: Dict[str, str] = {}
    report: List[Dict[str, Any]] = []
    for path, text in (files or {}).items():
        for hit in scan_text(text or ""):
            report.append({"file": path, **hit})
        out[path] = mask(text or "", actor=actor, where=f"generated:{path}") if report and any(r["file"] == path for r in report) else (text or "")
    return out, report
