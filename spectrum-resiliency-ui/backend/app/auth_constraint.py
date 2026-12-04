"""The accounts table's email check constraint (CHARTER.APP_USERS_EMAIL_CHK), read-only.

On the real server the constraint rejects Spectrum emails (ORA-02290), so a Spectrum sign-up, an approval of one and the Cox ID -> Spectrum
move all fail at the INSERT / UPDATE. The application never changes the constraint (that is DDL on a shared accounts database: see
docs/auth-email-constraint.md for the draft a DBA reviews and runs). This module only READS the constraint text, says whether a given email
would satisfy it when the text is a simple LIKE / REGEXP_LIKE / IN pattern, and gives the one safe message every caller shows.
"""
from __future__ import annotations

import re
import time
from typing import List, Optional, Tuple

SAMPLES = ("user@cox.com", "user@spectrum.com", "user@charter.com")
CONSTRAINT = "APP_USERS_EMAIL_CHK"
MESSAGE = ("The accounts table only accepts some email domains (check constraint APP_USERS_EMAIL_CHK), so it cannot store this Spectrum email yet. "
           "An administrator must ask a DBA to widen it; see docs/auth-email-constraint.md.")
_CACHE: dict = {"at": 0.0, "text": None, "ok": False}
TTL = 600.0


def is_email_check_error(exc: BaseException) -> bool:
    t = f"{exc}".upper()
    return "ORA-02290" in t and ("EMAIL_CHK" in t or "EMAIL" in t)


def constraint_text(force: bool = False) -> Optional[str]:
    """The constraint's condition text, or None when it cannot be read (demo, no access, no such constraint). Cached for 10 minutes."""
    now = time.time()
    if not force and _CACHE["ok"] and now - _CACHE["at"] < TTL:
        return _CACHE["text"]
    text: Optional[str] = None
    try:
        from . import auth_db
        with auth_db._conn() as conn, conn.cursor() as cur:
            try:
                cur.execute("SELECT search_condition_vc FROM all_constraints WHERE owner = 'CHARTER' AND table_name = 'APP_USERS' "
                            "AND constraint_type = 'C' AND constraint_name = :n", {"n": CONSTRAINT})
            except Exception:                                   # noqa: BLE001 - older Oracle: the LONG column
                cur.execute("SELECT search_condition FROM all_constraints WHERE owner = 'CHARTER' AND table_name = 'APP_USERS' "
                            "AND constraint_type = 'C' AND constraint_name = :n", {"n": CONSTRAINT})
            r = cur.fetchone()
            text = str(r[0]) if r and r[0] else None
    except Exception:                                           # noqa: BLE001
        text = None
    _CACHE.update(at=now, text=text, ok=True)
    return text


def reset_cache() -> None:
    _CACHE.update(at=0.0, text=None, ok=False)


# ------------------------------------------------------------------ evaluating a simple condition

def _like(pat: str) -> str:
    return "^" + "".join(".*" if c == "%" else "." if c == "_" else re.escape(c) for c in pat) + "$"


def _atom(s: str, email: str) -> Optional[bool]:
    s = s.strip()
    while s.startswith("(") and s.endswith(")") and _balanced(s[1:-1]):
        s = s[1:-1].strip()
    m = re.fullmatch(r"(?is)(not\s+)?regexp_like\s*\(\s*([\w\"().]+)\s*,\s*'((?:[^']|'')*)'\s*(?:,\s*'([a-z]*)')?\s*\)", s)
    if m:
        neg, _col, pat, flags = m.group(1), m.group(2), m.group(3).replace("''", "'"), (m.group(4) or "")
        if "[:" in pat or re.search(r"\\[dwsDWS]|\(\?|\{\d+,?\d*\}[?+]", pat):           # POSIX classes and Perl-only syntax mean something else (or nothing) to Python: say "cannot tell"
            return None
        try:
            hit = re.search(pat, email, re.I if "i" in flags else 0) is not None
        except re.error:
            return None
        return (not hit) if neg else hit
    m = re.fullmatch(r"(?is)((?:lower|upper)\s*\(\s*)?([\w\"]+)(\s*\))?\s*(not\s+)?like\s+'((?:[^']|'')*)'", s)
    if m:
        wrapper, neg, pat = m.group(1), m.group(4), m.group(5).replace("''", "'")
        v = email
        if wrapper:
            v = email.lower() if wrapper.strip().lower().startswith("lower") else email.upper()
        hit = re.match(_like(pat), v) is not None
        return (not hit) if neg else hit
    m = re.fullmatch(r"(?is)((?:lower|upper)\s*\(\s*)?([\w\"]+)(\s*\))?\s*(not\s+)?in\s*\(\s*((?:'(?:[^']|'')*'\s*,?\s*)+)\)", s)
    if m:
        wrapper, neg = m.group(1), m.group(4)
        vals = [x.replace("''", "'") for x in re.findall(r"'((?:[^']|'')*)'", m.group(5))]
        v = email
        if wrapper:
            v = email.lower() if wrapper.strip().lower().startswith("lower") else email.upper()
        hit = v in vals
        return (not hit) if neg else hit
    return None


def _balanced(s: str) -> bool:
    d = 0
    for ch in s:
        d += (ch == "(") - (ch == ")")
        if d < 0:
            return False
    return d == 0


def _split(s: str, word: str) -> List[str]:
    parts, d, cur, i = [], 0, "", 0
    low = s.lower()
    while i < len(s):
        ch = s[i]
        if ch == "'":
            j = s.find("'", i + 1)
            while j != -1 and s[j + 1:j + 2] == "'":
                j = s.find("'", j + 2)
            j = len(s) - 1 if j == -1 else j
            cur += s[i:j + 1]; i = j + 1; continue
        d += (ch == "(") - (ch == ")")
        if d == 0 and low[i:i + len(word) + 2] == f" {word} ":
            parts.append(cur); cur = ""; i += len(word) + 2; continue
        cur += ch; i += 1
    parts.append(cur)
    return parts


def allows(text: Optional[str], email: str) -> Optional[bool]:
    """True / False when the condition is simple enough to evaluate here; None when it is not (the caller then only prints the text)."""
    if not text:
        return None
    t = " ".join(text.split())
    ors = _split(t, "or")
    results: List[Optional[bool]] = []
    for o in ors:
        ands = [_atom(a, email) for a in _split(o, "and")]
        if any(a is None for a in ands):
            results.append(None)
        else:
            results.append(all(ands))
    if any(r is True for r in results):
        return True
    if any(r is None for r in results):
        return None
    return False


def verdicts(text: Optional[str]) -> List[Tuple[str, Optional[bool]]]:
    return [(e, allows(text, e)) for e in SAMPLES]


def blocks(email: str) -> bool:
    """True only when the constraint is readable, simple, and definitely rejects this email."""
    return allows(constraint_text(), email.strip().lower()) is False


DRAFT_DDL = """-- DRAFT for a DBA to review. NOT run by the application. Run in DEV first.
-- The new rule is added under a NEW name and validated BEFORE the old one is dropped, so the table is never left without an email check
-- (if the ADD fails nothing has changed). Keep the old condition text for the rollback.
ALTER TABLE CHARTER.APP_USERS ADD CONSTRAINT APP_USERS_EMAIL_CHK2
  CHECK (REGEXP_LIKE(LOWER(email), '^[a-z0-9._%+-]+@(cox|spectrum|charter)\\.com$')) ENABLE VALIDATE;
ALTER TABLE CHARTER.APP_USERS DROP CONSTRAINT APP_USERS_EMAIL_CHK;
-- Rollback: ADD the original condition back as APP_USERS_EMAIL_CHK, then DROP CONSTRAINT APP_USERS_EMAIL_CHK2."""
