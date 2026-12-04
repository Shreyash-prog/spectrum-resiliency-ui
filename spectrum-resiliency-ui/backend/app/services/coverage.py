"""Test coverage for the Verity Loop: the Studio decides WHAT must be covered, Claude decides HOW.

areas(md) reads the table profile (columns, types, nullability, null/negative/zero
counts, declared key, date window) and returns the areas a thorough test set has to
cover - key uniqueness, columns that must be filled, reference keys, measures,
flags, codes, dates, start/end pairs, duplicates and daily volume. Large groups are
split so a wide table gets more areas than a narrow one.

check(plan, areas) says which planned checks cover which area. A check covers an
area when its category fits the area and it names at least one of the area's
columns (areas without columns only need the category). Nothing Claude claims is
taken on trust: coverage is worked out from the plan itself.

ceiling(areas) is the safety cap on the number of tests, sized from the areas, so
no-one has to pick a number.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

# which test categories can cover an area of a given kind
FITS = {
    "uniqueness": {"uniqueness"},
    "completeness": {"completeness"},
    "referential": {"referential", "validity", "consistency", "business_rule"},
    "validity": {"validity", "business_rule", "consistency"},
    "consistency": {"consistency", "validity", "business_rule"},
    "timeliness": {"timeliness", "validity", "consistency"},
    "reconciliation": {"reconciliation"},          # a dates-are-plausible check says nothing about volume
}
_KEY = re.compile(r"(_KEY|_ID|_SK|_NBR|_NUM)$")
_MEASURE = re.compile(r"(_SEC|_SECS|_MIN|_MINS|_HRS|_HOURS|_AMT|_AMOUNT|_QTY|_CNT|_COUNT|_PCT|_DUR|_DURATION|_RATE|_VAL|_VALUE|_TOTAL|_SUM)$")
_FLAG = re.compile(r"(_IND|_FLAG|_FLG|_YN|_BOOL)$|^IS_|^HAS_")
_CODE = re.compile(r"(_CD|_CODE|_TYPE|_STATUS|_STAT|_CAT|_CATEGORY|_CLASS)$")
_PAIRS = [("START", "STOP"), ("START", "END"), ("BEGIN", "END"), ("FROM", "TO"), ("OPEN", "CLOSE"), ("EFF", "EXP")]
CHUNK = 12
MAX_AREAS = 40


def _type(c: Dict[str, Any]) -> str:
    return str(c.get("data_type") or "").upper()


def _is_date(c) -> bool:
    return any(k in _type(c) for k in ("DATE", "TIMESTAMP"))


def _is_num(c, st) -> bool:
    return bool(st.get("is_numeric")) or any(k in _type(c) for k in ("NUMBER", "INTEGER", "FLOAT", "DECIMAL", "NUMERIC", "BINARY_DOUBLE"))


def _chunks(names: List[str], n: int = CHUNK) -> List[List[str]]:
    return [names[i:i + n] for i in range(0, len(names), n)] if names else []


def _null_pct(name: str, md: Dict[str, Any]) -> Optional[float]:
    st = (md.get("column_stats") or {}).get(name) or {}
    if st.get("null_pct") is not None:
        try:
            return float(st["null_pct"])
        except (TypeError, ValueError):
            return None
    nc, rows = (md.get("null_counts") or {}).get(name), md.get("row_count_approx")
    try:
        return 100.0 * float(nc) / float(rows) if nc is not None and rows else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def areas(md: Dict[str, Any], window: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    cols: List[Dict[str, Any]] = [c for c in md.get("columns") or [] if isinstance(c, dict) and c.get("column_name")]
    stats = md.get("column_stats") or {}
    names = [str(c["column_name"]).upper() for c in cols]
    by = {str(c["column_name"]).upper(): c for c in cols}
    pks = [str(p).upper() for p in md.get("primary_keys") or [] if str(p).upper() in by]
    out: List[Dict[str, Any]] = []

    def add(category, title, columns, why, required=True):
        out.append({"category": category, "title": title, "columns": columns, "why": why, "required": required})

    # keys
    if pks:
        add("uniqueness", "The declared key is unique", pks, f"Declared key: {', '.join(pks)}.")
    else:
        cand = [n for n in names if _KEY.search(n)][:6]
        add("uniqueness", "A natural key exists and is unique", cand, "No key is declared; infer one from the key-like columns.")
    add("uniqueness", "No exact duplicate rows", [], "Whole-row duplicates double-count every downstream total.", required=False)

    # completeness
    pct = {n: _null_pct(n, md) for n in names}
    must = [n for n in names if (by[n].get("nullable") is False or pct[n] == 0.0)]
    for i, grp in enumerate(_chunks(must)):
        add("completeness", "Columns that must always be filled" + (f" (group {i + 1})" if len(must) > CHUNK else ""), grp,
            "NOT NULL in the catalog or no NULLs in the profile.")
    partial = [n for n in names if pct[n] is not None and 0 < pct[n] < 100 and n not in must]
    for i, grp in enumerate(_chunks(partial)):
        add("completeness", "Columns with some NULLs: are they allowed?" + (f" (group {i + 1})" if len(partial) > CHUNK else ""), grp,
            "These columns are partly empty in the profile.", required=False)
    empty = [n for n in names if pct[n] is not None and pct[n] >= 100]
    if empty:
        add("completeness", "Columns that are always empty", empty[:CHUNK * 2], "Completely NULL in the profile: unused, or a broken load?", required=False)

    # reference keys
    refs = [n for n in names if _KEY.search(n) and n not in pks and not _is_date(by[n])]
    for i, grp in enumerate(_chunks(refs)):
        add("referential", "Reference keys hold valid values" + (f" (group {i + 1})" if len(refs) > CHUNK else ""), grp,
            "Key-like columns: no -1/0/negative placeholders, and they should resolve to their parent rows.")

    # measures, flags, codes
    meas = [n for n in names if _is_num(by[n], stats.get(n) or {}) and _MEASURE.search(n)]
    for i, grp in enumerate(_chunks(meas)):
        neg = [n for n in grp if ((stats.get(n) or {}).get("negative_count") or 0) > 0]
        add("validity", "Measures are within sensible ranges (no negatives)" + (f" (group {i + 1})" if len(meas) > CHUNK else ""), grp,
            "Durations, amounts and counts." + (f" Negatives already seen in {', '.join(neg)}." if neg else ""))
    flags = [n for n in names if _FLAG.search(n)]
    for i, grp in enumerate(_chunks(flags, 15)):
        add("validity", "Flags hold only allowed values" + (f" (group {i + 1})" if len(flags) > 15 else ""), grp, "Indicator columns should be 0/1 (or Y/N).")
    codes = [n for n in names if _CODE.search(n) and n not in flags]
    for i, grp in enumerate(_chunks(codes)):
        add("validity", "Codes come from the expected set" + (f" (group {i + 1})" if len(codes) > CHUNK else ""), grp, "Code and status columns.", required=False)

    # dates and pairs
    dates = [n for n in names if _is_date(by[n])]
    if dates:
        add("timeliness", "Dates are plausible (inside the window, not in the future)", dates[:CHUNK], "Date and timestamp columns.")
    seen = set()
    for a, b in _PAIRS:
        for n in names:
            if a not in n.split("_"):
                continue
            m = "_".join(b if part == a else part for part in n.split("_"))
            # only real start/end pairs: two dates, or two measures (never flags or codes)
            if m not in by or (n, m) in seen:
                continue
            if (_is_date(by[n]) and _is_date(by[m])) or (n in meas and m in meas):
                seen.add((n, m))
                add("consistency", f"{n} is not after {m}", [n, m], "A start/end pair: the start should come first.")
    # volume
    vcol = (window or {}).get("column") or (dates[0] if dates else None)
    if vcol:
        add("reconciliation", "Daily volume is complete and steady", [str(vcol).upper()], f"Row counts per {vcol}: no missing or unusually small days.")

    out = out[:MAX_AREAS]
    for i, a in enumerate(out):
        a["id"] = f"A{i + 1:02d}"
    return out


def check(plan: List[Dict[str, Any]], area_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    res = []
    for a in area_list:
        fits = FITS.get(a["category"], {a["category"]})
        acols = {c.upper() for c in a.get("columns") or []}
        by = [p["id"] for p in plan if str(p.get("category")) in fits
              and (not acols or acols & {str(c).upper() for c in p.get("columns") or []})]
        res.append({**a, "covered_by": by})
    return res


def ceiling(area_list: List[Dict[str, Any]]) -> int:
    """There is no cap on the number of tests any more: Claude writes as many as the risks need. 0 means no limit (the field stays for old callers)."""
    return 0
