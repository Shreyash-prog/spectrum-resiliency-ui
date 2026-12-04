"""
The parameter engine: typed inputs of a skill.

  types        date (YYYY-MM-DD), month (YYYY-MM), number, text, choice (one of a list), table (an identifier), window ("90 days")
  detect()     the inputs a question implies (dates, months, windows, top-N, quoted names, tables named), with their
               values in that question as defaults / examples
  extract()    values for a skill's inputs pulled out of an invocation sentence ("run dq pack for September 2026, South")
  coerce()     validate one value for one input -> the canonical value, or a plain error sentence
  literal()    the value as a SAFE SQL literal: dates and months as DATE 'YYYY-MM-DD', numbers numeric, text quoted with
               quotes doubled and no comment / statement characters, tables as checked identifiers. A recipe with a
               substituted parameter is still a single SELECT and still goes through the guard.
  substitute() {{name}} and the derived forms ({{month.start}}, {{month.end}}, {{window.days}}, {{date.plus_30}}) in
               step text and in SQL recipes
  form_spec()  what the UI needs to draw the small input form
"""
from __future__ import annotations

import calendar
import datetime as dt
import re
from typing import Any, Dict, List, Optional, Tuple

TYPES = ("date", "month", "number", "text", "choice", "table", "window")
MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
_DATE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
_MONTH_ISO = re.compile(r"\b(20\d{2})-(\d{2})\b(?!-\d)")
_MONTH_WORD = re.compile(r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s*,?\s*(20\d{2})\b", re.I)
_WINDOW = re.compile(r"\b(?:last|past|previous|trailing)\s+(\d{1,3})\s+(day|week|month|quarter|year)s?\b", re.I)
_TOPN = re.compile(r"\btop\s+(\d{1,4})\b", re.I)
_QUOTED = re.compile(r"[\"'“‘]([A-Za-z0-9 _\-/&.]{2,40})[\"'”’]")
_IDENT = re.compile(r"^[A-Za-z][A-Za-z0-9_$#]{0,29}(?:\.[A-Za-z][A-Za-z0-9_$#]{0,29})?$")
_TABLE_IN_Q = re.compile(r"\b([A-Z][A-Z0-9_]{2,}\.[A-Z][A-Z0-9_]{2,}|(?:FACT|DIM|AGG|STG|F|D)_[A-Z0-9_]{2,})\b")


def normalize_param(p: Any) -> Dict[str, Any]:
    from .model import SkillError
    if isinstance(p, str):
        p = {"name": p}
    if not isinstance(p, dict):
        raise SkillError("an input must be an object")
    name = re.sub(r"[^a-z0-9_]", "_", str(p.get("name") or "").strip().lower())[:40].strip("_")
    if not name or name[0].isdigit():
        raise SkillError("an input needs a name made of letters, digits and underscores")
    typ = str(p.get("type") or "text").lower()
    if typ not in TYPES:
        raise SkillError(f"input {name}: type must be one of {', '.join(TYPES)}")
    out = {"name": name, "type": typ, "label": str(p.get("label") or name.replace("_", " ")).strip()[:60], "required": bool(p.get("required", True)),
           "default": p.get("default"), "example": p.get("example"), "description": str(p.get("description") or "")[:200]}
    if typ == "choice":
        opts = [str(o).strip()[:80] for o in (p.get("options") or []) if str(o).strip()]
        if not opts:
            raise SkillError(f"input {name}: a choice needs its options")
        out["options"] = opts[:40]
    if out["default"] not in (None, ""):
        val, err = coerce(out, out["default"])
        if err:
            raise SkillError(f"input {name}: default {err}")
        # v7.6: a relative default ("last month", "yesterday") stays the word and is resolved when the skill runs --
        # it used to be frozen to the month it was typed in
        out["default"] = str(out["default"]).strip().lower() if str(out["default"]).strip().lower() in RELATIVE_DEFAULTS else val
    else:
        out["default"] = None
    if out.get("example") is not None:
        out["example"] = str(out["example"])[:80]
    return out


RELATIVE_DEFAULTS = {"last month", "previous month", "last_complete", "this month", "current month", "today", "yesterday", "last complete month"}


# --------------------------------------------------------------------------- #
# detection in the source question
# --------------------------------------------------------------------------- #

def detect(question: str, constraints: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Inputs the question implies, each with the value it had (as default and example)."""
    q = question or ""
    out: List[Dict[str, Any]] = []
    seen: set = set()

    def add(name: str, typ: str, value: Any, label: str = "", **extra: Any) -> None:
        if name in seen or len(out) >= 8:
            return
        seen.add(name)
        # v7.6: a month, a date, a name or a table named in the saving run is that run's value, not everyone's default: it
        # is kept as the example (so the recipe can be templatized and the dialog can show it) and asked for once per
        # run. A top-N or a window is a parameter of the method and stays a default.
        default = value if typ in ("number", "window") else None
        out.append(normalize_param({"name": name, "type": typ, "label": label or name, "default": default, "example": value, **extra}))

    m = _MONTH_WORD.search(q)
    if m:
        add("month", "month", f"{m.group(2)}-{MONTHS[m.group(1).lower()[:3]]:02d}", "Month")
    m = _MONTH_ISO.search(q)
    if m and "month" not in seen and not _DATE.search(q):
        add("month", "month", f"{m.group(1)}-{m.group(2)}", "Month")
    dates = _DATE.findall(q)
    if dates:
        if len(dates) >= 2:
            add("from_date", "date", "-".join(dates[0]), "From")
            add("to_date", "date", "-".join(dates[1]), "To")
        else:
            add("as_of", "date", "-".join(dates[0]), "As of date")
    m = _WINDOW.search(q)
    if m:
        add("window", "window", f"{m.group(1)} {m.group(2).lower()}s", "Window")
    m = _TOPN.search(q)
    if m:
        add("top_n", "number", int(m.group(1)), "Top N")
    for i, qm in enumerate(_QUOTED.findall(q)[:2]):
        add(f"name{i + 1 if i else ''}", "text", qm.strip(), f"Value {i + 1}" if i else "Value")
    tabs = [t for t in _TABLE_IN_Q.findall(q) if t.upper() not in ("FACT_", "DIM_")][:2]
    for i, t in enumerate(tabs):
        add(f"table{i + 1 if i else ''}", "table", t.upper(), f"Table {i + 1}" if i else "Table")
    return out


# --------------------------------------------------------------------------- #
# values from an invocation sentence
# --------------------------------------------------------------------------- #

def extract(text: str, params: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Values found in free text for the given inputs: 'name=value' pairs first, then by type."""
    t = text or ""
    found: Dict[str, Any] = {}
    for p in params:
        m = re.search(r"\b" + re.escape(p["name"]) + r"\s*[=:]\s*(\"[^\"]*\"|'[^']*'|[^\s,;]+)", t, re.I)
        if m:
            val, err = coerce(p, m.group(1).strip("\"'"))
            if not err:
                found[p["name"]] = val
    rest = re.sub(r"\b\w+\s*[=:]\s*(\"[^\"]*\"|'[^']*'|[^\s,;]+)", " ", t)
    for p in params:
        if p["name"] in found:
            continue
        typ = p["type"]
        v: Any = None
        if typ == "month":
            m = _MONTH_WORD.search(rest) or None
            if m:
                v = f"{m.group(2)}-{MONTHS[m.group(1).lower()[:3]]:02d}"
            else:
                m2 = _MONTH_ISO.search(rest)
                if m2 and not _DATE.search(rest):
                    v = f"{m2.group(1)}-{m2.group(2)}"
                else:
                    m3 = re.search(r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b", rest, re.I)
                    if m3:
                        today = dt.date.today()
                        mon = MONTHS[m3.group(1).lower()[:3]]
                        year = today.year if mon <= today.month else today.year - 1
                        v = f"{year}-{mon:02d}"
        elif typ == "date":
            ds = _DATE.findall(rest)
            used = [x for x in found.values() if isinstance(x, str) and _DATE.match(x)]
            for d in ds:
                cand = "-".join(d)
                if cand not in used:
                    v = cand; break
        elif typ == "window":
            m = _WINDOW.search(rest)
            if m:
                v = f"{m.group(1)} {m.group(2).lower()}s"
        elif typ == "number":
            m = _TOPN.search(rest) if p["name"] in ("top_n", "n", "limit") else None
            if m:
                v = int(m.group(1))
            else:
                nums = [x for x in re.findall(r"(?<![\w.-])(\d{1,9})(?![\w.-])", rest) if not re.match(r"20\d{2}$", x)]
                if nums and p["name"] not in ("top_n", "n", "limit"):
                    v = int(nums[0])
        elif typ == "choice":
            for o in p.get("options") or []:
                if re.search(r"\b" + re.escape(o) + r"\b", rest, re.I):
                    v = o; break
        elif typ == "table":
            m = _TABLE_IN_Q.search(rest.upper())
            if m:
                v = m.group(1)
        elif typ == "text":
            qm = _QUOTED.findall(rest)
            if qm:
                v = qm[0].strip()
            else:
                m = re.search(r"\b(?:for|in|of)\s+(?:the\s+)?([A-Z][A-Za-z]+(?:\s[A-Z][A-Za-z]+)?)\b", rest)
                if m and m.group(1).lower() not in ("september", "october", "november", "december", "january", "february", "march", "april", "may", "june", "july", "august", "the"):
                    v = m.group(1)
        if v is not None:
            val, err = coerce(p, v)
            if not err:
                found[p["name"]] = val
    return found


# --------------------------------------------------------------------------- #
# coercion and literals
# --------------------------------------------------------------------------- #

def coerce(p: Dict[str, Any], value: Any) -> Tuple[Any, Optional[str]]:
    """(canonical value, None) or (None, 'why not')."""
    typ = p["type"]
    s = str(value).strip() if value is not None else ""
    if s == "":
        return None, "is empty"
    if typ == "date":
        m = _DATE.match(s) or re.match(r"^(\d{4})/(\d{2})/(\d{2})$", s)
        if not m:
            return None, "must be a date like 2026-09-30"
        try:
            d = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None, "is not a real date"
        return d.isoformat(), None
    if typ == "month":
        if s.lower() in ("last month", "last_complete", "previous month"):
            today = dt.date.today().replace(day=1)
            prev = today - dt.timedelta(days=1)
            return prev.strftime("%Y-%m"), None
        if s.lower() in ("this month", "current month"):
            return dt.date.today().strftime("%Y-%m"), None
        m = re.match(r"^(20\d{2})-(\d{2})$", s)
        if not m:
            mw = _MONTH_WORD.match(s)
            if mw:
                return f"{mw.group(2)}-{MONTHS[mw.group(1).lower()[:3]]:02d}", None
            return None, "must be a month like 2026-09"
        if not 1 <= int(m.group(2)) <= 12:
            return None, "is not a real month"
        return s, None
    if typ == "number":
        try:
            n = float(s.replace(",", ""))
        except ValueError:
            return None, "must be a number"
        if abs(n) > 1e12:
            return None, "is too large"
        return int(n) if n.is_integer() else n, None
    if typ == "window":
        m = re.match(r"^(\d{1,3})\s*(day|week|month|quarter|year)s?$", s.lower()) or re.match(r"^(?:last|past)\s+(\d{1,3})\s+(day|week|month|quarter|year)s?$", s.lower())
        if not m:
            return None, "must be a window like '90 days' or '6 months'"
        return f"{int(m.group(1))} {m.group(2)}s", None
    if typ == "choice":
        opts = p.get("options") or []
        for o in opts:
            if o.lower() == s.lower():
                return o, None
        return None, "must be one of " + ", ".join(opts[:8])
    if typ == "table":
        if not _IDENT.match(s):
            return None, "must be a table name like EDW_DW.FACT_SALES"
        return s.upper(), None
    # text
    if len(s) > 80:
        return None, "is too long (80 characters)"
    if re.search(r"(--|/\*|\*/|;|\x00)", s):
        return None, "may not contain ;, -- or /*"
    return s, None


def literal(p: Dict[str, Any], value: Any, form: str = "") -> str:
    """The value as a safe Oracle SQL literal (the derived form when asked: start / end / days / plus_N)."""
    typ = p["type"]
    if typ == "date":
        d = dt.date.fromisoformat(str(value))
        m = re.match(r"^(plus|minus)_(\d{1,4})$", form or "")
        if m:
            d = d + dt.timedelta(days=int(m.group(2)) * (1 if m.group(1) == "plus" else -1))
        return f"DATE '{d.isoformat()}'"
    if typ == "month":
        y, mo = int(str(value)[:4]), int(str(value)[5:7])
        start = dt.date(y, mo, 1)
        nxt = dt.date(y + (mo // 12), (mo % 12) + 1, 1)
        if form == "end":
            return f"DATE '{nxt.isoformat()}'"
        if form == "last_day":
            return f"DATE '{(nxt - dt.timedelta(days=1)).isoformat()}'"
        if form == "label":
            return f"'{start.strftime('%Y-%m')}'"
        return f"DATE '{start.isoformat()}'"
    if typ == "number":
        return str(int(value)) if float(value).is_integer() else repr(float(value))
    if typ == "window":
        n, unit = str(value).split(" ")
        days = int(n) * {"days": 1, "weeks": 7, "months": 30, "quarters": 91, "years": 365}[unit]
        if form in ("", "days"):
            return str(days)
        if form == "start":
            return f"(TRUNC(SYSDATE) - {days})"
        if form == "months":
            return str(max(1, round(days / 30)))
        return str(days)
    if typ == "table":
        return str(value).upper()
    s = str(value).replace("'", "''")
    return f"'{s}'"


def text_form(p: Dict[str, Any], value: Any, form: str = "") -> str:
    """The value as it reads in a sentence."""
    if p["type"] == "month":
        y, mo = int(str(value)[:4]), int(str(value)[5:7])
        if form == "end":
            nxt = dt.date(y + (mo // 12), (mo % 12) + 1, 1)
            return nxt.isoformat()
        return f"{calendar.month_name[mo]} {y}"
    if p["type"] == "window" and form == "days":
        return literal(p, value, "days")
    return str(value)


def substitute(text: str, params: List[Dict[str, Any]], values: Dict[str, Any], sql: bool) -> str:
    by = {p["name"]: p for p in params}

    def rep(m: re.Match) -> str:
        ref = m.group(1).strip()
        name, _, form = ref.partition(".")
        p = by.get(name)
        if not p or values.get(name) is None:
            return m.group(0)
        return literal(p, values[name], form) if sql else text_form(p, values[name], form)
    return re.sub(r"\{\{\s*([a-zA-Z_][\w.]*)\s*\}\}", rep, text or "")


def resolve(params: List[Dict[str, Any]], given: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str], List[str]]:
    """(values, missing required names, errors). Given values win; then defaults."""
    values: Dict[str, Any] = {}
    missing: List[str] = []
    errors: List[str] = []
    for p in params:
        raw = given.get(p["name"]) if given else None
        if raw in (None, ""):
            raw = p.get("default")
        if raw in (None, ""):
            if p.get("required", True):
                missing.append(p["name"])
            continue
        val, err = coerce(p, raw)
        if err:
            errors.append(f"{p.get('label') or p['name']} {err}")
        else:
            values[p["name"]] = val
    return values, missing, errors


def form_spec(params: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for p in params:
        f = {"name": p["name"], "label": p["label"], "type": p["type"], "required": p.get("required", True), "default": p.get("default"), "example": p.get("example"), "description": p.get("description")}
        if p["type"] == "choice":
            f["options"] = p.get("options") or []
        if p["type"] == "month":
            f["hint"] = "YYYY-MM, or 'last month'"
        elif p["type"] == "date":
            f["hint"] = "YYYY-MM-DD"
        elif p["type"] == "window":
            f["hint"] = "e.g. 90 days, 6 months"
        out.append(f)
    return out


# --------------------------------------------------------------------------- #
# templating the recipes of a source run
# --------------------------------------------------------------------------- #

def templatize_sql(sql: str, params: List[Dict[str, Any]], values: Dict[str, Any]) -> str:
    """Replace the literal values a parameter had in the source run with {{placeholders}}; anything that does not
    match stays as it was (the agent adapts it at run time)."""
    out = sql or ""
    for p in params:
        v = values.get(p["name"])
        if v is None:
            continue
        if p["type"] == "date":
            out = re.sub(r"DATE\s*'" + re.escape(str(v)) + r"'", "{{%s}}" % p["name"], out, flags=re.I)
            out = re.sub(r"TO_DATE\s*\(\s*'" + re.escape(str(v)) + r"'\s*,\s*'[^']*'\s*\)", "{{%s}}" % p["name"], out, flags=re.I)
        elif p["type"] == "month":
            start = literal(p, v, "start"); end = literal(p, v, "end"); last = literal(p, v, "last_day")
            for lit, form in ((end, "end"), (last, "last_day"), (start, "start")):
                out = re.sub(re.escape(lit).replace("DATE\\ ", r"DATE\s*"), "{{%s.%s}}" % (p["name"], form), out, flags=re.I)
            out = out.replace(f"'{v}'", "{{%s.label}}" % p["name"])
        elif p["type"] == "number":
            out = re.sub(r"(FETCH\s+FIRST\s+)" + re.escape(str(v)) + r"(\s+ROWS?)", r"\1{{%s}}\2" % p["name"], out, flags=re.I)
            out = re.sub(r"(ROWNUM\s*<=?\s*)" + re.escape(str(v)) + r"\b", r"\1{{%s}}" % p["name"], out, flags=re.I)
        elif p["type"] == "window":
            days = literal(p, v, "days")
            out = re.sub(r"(SYSDATE\s*-\s*)" + re.escape(days) + r"\b", r"\1{{%s.days}}" % p["name"], out, flags=re.I)
            out = re.sub(r"(INTERVAL\s*')" + re.escape(days) + r"('\s*DAY)", r"\1{{%s.days}}\2" % p["name"], out, flags=re.I)
        elif p["type"] in ("text", "choice"):
            out = re.sub(r"'" + re.escape(str(v)) + r"'", "{{%s}}" % p["name"], out)
        elif p["type"] == "table":
            # v7.6: the whole qualified reference becomes the placeholder (EDW_DW.FACT_SALES -> {{table}}); replacing the bare
            # name inside it produced EDW_DW.{{table}} and, at run time, EDW_DW.EDW_DW.FACT_SALES. Not inside string literals.
            bare = str(v).split(".")[-1]
            pat = re.compile(r"(?<![\w$#.])(?:[A-Za-z][\w$#]*\.)?" + re.escape(bare) + r"\b(?![\w$#.])", re.I)
            out = _sub_outside_quotes(pat, "{{%s}}" % p["name"], out)
    return out


def _sub_outside_quotes(pat: "re.Pattern[str]", repl: str, sql: str) -> str:
    """Apply a substitution to the parts of a statement that are not string literals."""
    parts = re.split(r"('(?:[^']|'')*')", sql)
    return "".join(pt if i % 2 else pat.sub(repl, pt) for i, pt in enumerate(parts))


# --------------------------------------------------------------------------- #
# literals still hard-coded in a recipe (v7.3.1: "make this an input")
# --------------------------------------------------------------------------- #

_LIT_DATE = re.compile(r"DATE\s*'(20\d{2}-\d{2}-\d{2})'|TO_DATE\s*\(\s*'(20\d{2}-\d{2}-\d{2})'\s*,\s*'[^']*'\s*\)", re.I)
_LIT_TEXT = re.compile(r"(?<![\w'])'((?:[^']|'')+)'(?!')")
_LIT_TOPN = re.compile(r"\b(?:FETCH\s+FIRST\s+(\d{1,6})\s+ROWS?|ROWNUM\s*<=?\s*(\d{1,6})\b)", re.I)
_LIT_WINDOW = re.compile(r"\bSYSDATE\s*-\s*(\d{1,4})\b|INTERVAL\s*'(\d{1,4})'\s*DAY", re.I)
_LIT_TABLE = re.compile(r"\b(?:FROM|JOIN)\s+([A-Za-z][\w$#]*(?:\.[A-Za-z][\w$#]*)?)", re.I)
_SQL_WORDS = {"Y", "N", "YES", "NO", "T", "F", "TRUE", "FALSE", "ALL", "NONE"}


def find_literals(sql: str) -> List[Dict[str, Any]]:
    """Values still hard-coded in a recipe (dates, quoted text, top-N, day windows, tables) that could become inputs.
    Each: kind (the input type it would make), value (canonical), shown (as written), count, name (suggested).
    Placeholders already in the recipe are left alone; one-letter flags like 'Y' are not offered."""
    s = sql or ""
    found: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def add(kind: str, value: str, shown: str, name: str) -> None:
        key = (kind, value)
        if key in found:
            found[key]["count"] += 1
            return
        found[key] = {"kind": kind, "value": value, "shown": shown, "count": 1, "name": name}

    for m in _LIT_DATE.finditer(s):
        add("date", m.group(1) or m.group(2), m.group(0), "as_of")
    for m in _LIT_TOPN.finditer(s):
        add("number", m.group(1) or m.group(2), m.group(0), "top_n")
    for m in _LIT_WINDOW.finditer(s):
        add("window", f"{m.group(1) or m.group(2)} days", m.group(0), "window")
    for m in _LIT_TEXT.finditer(s):
        raw = m.group(1)
        before = s[max(0, m.start() - 12):m.start()].upper()
        if re.search(r"DATE\s*$|TO_DATE\s*\(\s*$|,\s*$", before) and _DATE.match(raw.replace("''", "'")):
            continue                                            # the date literal above, or a format mask
        if "TO_CHAR" in before or "TO_DATE" in before or "FORMAT" in before:
            continue
        val = raw.replace("''", "'")
        if re.fullmatch(r"[YMDHSFXR0-9\-/:. ]*(?:YYYY|MM|DD|HH24|HH|MI|SS|RRRR)[YMDHSFXR0-9\-/:. ]*", val, re.I):
            continue                                            # a date format mask
        if len(val) < 2 or val.upper() in _SQL_WORDS or not re.search(r"[A-Za-z0-9]", val) or len(val) > 60:
            continue
        if _MONTH_ISO.fullmatch(val):
            add("month", val, m.group(0), "month")
        elif _DATE.fullmatch(val):
            add("date", val, m.group(0), "as_of")
        else:
            nm = re.sub(r"[^a-z0-9]+", "_", val.lower()).strip("_")[:20] or "value"
            add("text", val, m.group(0), nm if nm[0].isalpha() else "value")
    for m in _LIT_TABLE.finditer(s):
        t = m.group(1)
        if t.upper() in ("DUAL",) or t.startswith("{{"):
            continue
        if re.match(r"^(?:ALL_|DBA_|USER_|V\$)", t.upper()):
            continue
        add("table", t.upper(), t, "table")
    out = list(found.values())
    for i, lit in enumerate(out):                              # unique suggested names
        base = lit["name"]
        n = 1
        while any(o["name"] == lit["name"] for o in out[:i]):
            n += 1
            lit["name"] = f"{base}{n}"
    return out


def templatize_literal(sql: str, lit: Dict[str, Any], name: str) -> str:
    """Replace one found literal everywhere in a recipe by the placeholder of the new input `name`."""
    s = sql or ""
    kind, value = lit.get("kind"), str(lit.get("value") or "")
    if kind == "date":
        s = re.sub(r"DATE\s*'" + re.escape(value) + r"'", "{{%s}}" % name, s, flags=re.I)
        s = re.sub(r"TO_DATE\s*\(\s*'" + re.escape(value) + r"'\s*,\s*'[^']*'\s*\)", "{{%s}}" % name, s, flags=re.I)
    elif kind == "number":
        s = re.sub(r"(FETCH\s+FIRST\s+)" + re.escape(value) + r"(\s+ROWS?)", r"\1{{%s}}\2" % name, s, flags=re.I)
        s = re.sub(r"(ROWNUM\s*<=?\s*)" + re.escape(value) + r"\b", r"\1{{%s}}" % name, s, flags=re.I)
    elif kind == "window":
        days = value.split(" ")[0]
        s = re.sub(r"(SYSDATE\s*-\s*)" + re.escape(days) + r"\b", r"\1{{%s.days}}" % name, s, flags=re.I)
        s = re.sub(r"(INTERVAL\s*')" + re.escape(days) + r"('\s*DAY)", r"\1{{%s.days}}\2" % name, s, flags=re.I)
    elif kind == "table":
        bare = value.split(".")[-1]
        s = _sub_outside_quotes(re.compile(r"(?<![\w$#.])(?:[A-Za-z][\w$#]*\.)?" + re.escape(bare) + r"\b(?![\w$#.])", re.I), "{{%s}}" % name, s)
    elif kind == "month":
        s = re.sub(r"'" + re.escape(value) + r"'", "{{%s.label}}" % name, s)
    else:
        s = re.sub(r"(?<![\w'])'" + re.escape(value.replace("'", "''")) + r"'(?!')", "{{%s}}" % name, s)
    return s
