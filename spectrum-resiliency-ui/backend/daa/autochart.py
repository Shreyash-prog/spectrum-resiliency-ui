"""A chart suggestion from a markdown table, for documents made FROM an answer (daa/answer_doc.py) when the model did not supply a chart spec.

The old DAA reports carried a figure per comparison table ('Figure 1. Mobile lines sold +46% QoQ: growth comes from existing customers on Unlimited'). A document built from
an answer keeps the answer's own figure captions as ACTION TITLES, and this module decides, from the table the caption introduces, whether a chart makes sense and which one:

  * periods as columns and segments as rows ('Segment | 2026-Q2 | 2026-Q3')            -> stacked bars, one column per period, one segment per series
  * categories as rows and a few comparable numeric columns ('Product | Q2 PSU/day ..')  -> clustered bars (horizontal when the labels are long or there are many)
  * measures with mixed units in the rows (counts, percentages, per-day rates)           -> no chart (it would compare apples and percentages)

Every rule is a heuristic over the table itself; nothing is invented: the chart holds exactly the numbers of the table.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

_NUM = re.compile(r"^[+\-−–]?\s*\$?\s*(\d[\d,]*(?:\.\d+)?|\.\d+)\s*([KkMmBb]|%)?$")
_TOTAL = re.compile(r"^\s*(?:\*\*)?\s*(total|grand total|sum|overall|all)\b", re.I)
_PERIOD = re.compile(r"^(?:q[1-4][\s\-]?\d{0,4}|\d{4}[\s\-]?q[1-4]|\d{4}|fy\s?\d{2,4}|h[12][\s\-]?\d{0,4}|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s\-]?\d{0,4}|week\s?\d+|w\d+)\b", re.I)
_SMALL = {"per", "of", "by", "and", "in", "to", "vs", "the", "a", "an", "for", "on", "at", "or"}
_ACRONYMS = {"psu", "qoq", "yoy", "mom", "id", "kpi", "mrr", "sla", "slo", "etl", "sql", "dq", "api", "url", "csv", "ytd", "mtd", "arpu", "ui", "uat", "prod", "edw", "dau", "mau", "cpu", "eh"}
_STACK_CUES = re.compile(r"\b(segment|segments|mix|composition|share of|split|breakdown|comes? from|come from|driven by|by (?:customer|tier|type|status|plan))\b", re.I)
_SEG_HEADERS = {"segment", "category", "type", "tier", "group", "class", "status", "plan", "mix"}
_PCT_HEAD = re.compile(r"(%|\bpct\b|percent|share|rate\b|change|growth|qoq|yoy|\bchg\b|delta|ratio)", re.I)


def parse_number(cell: Any) -> Optional[float]:
    """'22,506' -> 22506, '+46.0%' -> 46.0, '−9.2%' -> -9.2, '$11.6K' -> 11600, 'n/a' -> None."""
    s = re.sub(r"[*_`]+", "", str(cell if cell is not None else "")).strip()
    if not s or s.lower() in ("n/a", "na", "none", "null", "-", "–", "—", "new", "flat"):
        return None
    m = _NUM.match(s.replace(" ", " "))
    if not m:
        return None
    v = float(m.group(1).replace(",", ""))
    if s.lstrip().startswith(("-", "−", "–")):
        v = -v
    suf = (m.group(2) or "").lower()
    return v * {"k": 1e3, "m": 1e6, "b": 1e9}.get(suf, 1.0)


def humanize(name: str) -> str:
    """'q2_psu_per_day' -> 'Q2 PSU per day'; a name that already reads as text is left alone."""
    n = str(name or "").strip()
    if not n or not re.fullmatch(r"[A-Za-z0-9_.\-]+", n) or ("_" not in n and not n.islower()):
        return n
    words = re.sub(r"[_\-]+", " ", n).split()
    out: List[str] = []
    for i, w in enumerate(words):
        lw = w.lower()
        if lw in _ACRONYMS or re.fullmatch(r"q[1-4]", lw):
            out.append(w.upper())
        elif lw in _SMALL and i:
            out.append(lw)
        else:
            out.append(w.capitalize() if i == 0 else lw)
    return " ".join(out)


def _col_numeric(vals: List[Any]) -> bool:
    cells = [v for v in vals if str(v if v is not None else "").strip() not in ("", "-", "–")]
    return bool(cells) and sum(1 for v in cells if parse_number(v) is not None) >= max(1, int(0.7 * len(cells) + 0.5))


def _is_pct_col(head: str, vals: List[Any]) -> bool:
    pct_cells = sum(1 for v in vals if "%" in str(v))
    return pct_cells >= max(1, int(0.6 * len(vals))) or ("%" in head)


def _tokens(s: str) -> List[str]:
    return [w for w in re.findall(r"[a-z][a-z0-9]+", str(s).lower()) if len(w) >= 3]


def _unit_suffix(heads: List[str]) -> str:
    """The words the selected headers share at the end ('Q2 lines', 'Q3 lines' -> 'lines'); '' when they share none."""
    parts = [h.split() for h in heads]
    if not parts:
        return ""
    suf: List[str] = []
    for ws in zip(*[list(reversed(p)) for p in parts]):
        if len({w.lower() for w in ws}) == 1:
            suf.append(ws[0])
        else:
            break
    out = " ".join(reversed(suf))
    return "" if _PERIOD.match(out or "") else out


def chart_from_table(columns: List[str], rows: List[List[Any]], title: str = "", caption: str = "") -> Optional[Dict[str, Any]]:
    """A chart spec for the table, or None when no chart makes sense. `title` is the figure's action title."""
    if len(columns) < 2 or len(rows) < 2:
        return None
    head = [str(c).strip() for c in columns]
    body = [list(r) + [""] * (len(columns) - len(r)) for r in rows]
    bold_rows = []
    data = [r for r in body if not _TOTAL.match(str(r[0]))]                      # a Total row is not a category
    if len(data) < 2:
        return None
    cues = " ".join([title or "", caption or "", head[0]])
    num_cols = [j for j in range(1, len(head)) if _col_numeric([r[j] for r in data])]
    if not num_cols:
        return None
    labels_ok = all(str(r[0]).strip() for r in data)
    if not labels_ok:
        return None
    if re.match(r"^\s*(measures?|metrics?|kpis?|indicators?|statistics?|item)\b", head[0], re.I):
        return None                                                                  # rows are different measures (counts, rates, percentages): not comparable
    for j in num_cols:                                                                # a column that mixes percentages and plain numbers compares unlike things
        col = [str(r[j]) for r in data]
        if 0 < sum(1 for v in col if "%" in v) < len(col):
            return None

    # (a) periods as columns, segments as rows  -> stacked
    period_cols = [j for j in num_cols if _PERIOD.match(head[j])]
    stacked_cue = bool(_STACK_CUES.search(cues)) or head[0].strip().lower() in _SEG_HEADERS
    if len(period_cols) >= 2 and len(period_cols) == len(num_cols) and stacked_cue and 2 <= len(data) <= 8:
        vals = [[parse_number(r[j]) for j in period_cols] for r in data]
        if any(v is None for row in vals for v in row) or any(v < 0 for row in vals for v in row):
            return None
        pct = all(_is_pct_col(head[j], [r[j] for r in data]) for j in period_cols)
        return {"type": "stacked_bar", "title": title or caption, "labels": [head[j] for j in period_cols], "stacked": True,
                "series": [{"name": humanize(str(r[0]).strip()), "values": [vals[i][k] for k in range(len(period_cols))]} for i, r in enumerate(data)],
                "y_label": "%" if pct else "", "auto": True}

    # (b) categories as rows, a few comparable numeric columns
    if not (2 <= len(data) <= 12):
        return None
    cols = []
    for j in num_cols:
        vals = [r[j] for r in data]
        cols.append({"j": j, "head": head[j], "pct": _is_pct_col(head[j], vals), "nums": [parse_number(v) for v in vals]})
    cols = [c for c in cols if all(v is not None for v in c["nums"])]
    if not cols:
        return None
    tt = set(_tokens(title + " " + caption))
    daily = bool(re.search(r"\b(daily|per day|a day|per-day)\b", title or "", re.I))
    share = bool(re.search(r"\bshare\b", title or "", re.I)) and not re.search(r"\b(lines|sold|sales|count|volume)\b", title or "", re.I)
    for c in cols:
        ht = set(_tokens(c["head"]))
        c["score"] = len(ht & tt) + (2 if daily and re.search(r"day", c["head"], re.I) else 0) + (1 if share and "share" in c["head"].lower() else 0)
        c["change"] = bool(re.search(r"\b(change|chg|delta|diff|growth|qoq|yoy|mom)\b", c["head"], re.I))
    pct_g = [c for c in cols if c["pct"] and not c["change"]]
    cnt_g = [c for c in cols if not c["pct"] and not c["change"]]
    best_score = max((c["score"] for c in cols if not c["change"]), default=0)
    if best_score > 0:
        picked = [c for c in cnt_g + pct_g if c["score"] == best_score]
        # same unit class as the best column; counts win a tie against percentages
        klass = (picked[0]["pct"] if all(c["pct"] == picked[0]["pct"] for c in picked) else False)
        picked = [c for c in picked if c["pct"] == klass] or picked
    else:
        group = cnt_g if cnt_g else pct_g
        picked = group
    if not picked:
        return None
    # comparable magnitudes (within two orders), at most four series
    picked = sorted(picked, key=lambda c: c["j"])
    import math
    meds = [sorted(abs(v) for v in c["nums"])[len(c["nums"]) // 2] or 1e-9 for c in picked]
    anchor = meds[0]
    picked = [c for c, m in zip(picked, meds) if abs(math.log10(max(m, 1e-9)) - math.log10(max(anchor, 1e-9))) <= 2][:4]
    if not picked:
        return None
    n = len(data)
    avg_len = sum(len(str(r[0])) for r in data) / n
    horizontal = n > 6 or avg_len > 16
    series = [{"name": humanize(c["head"]), "values": c["nums"]} for c in picked]
    return {"type": "bar", "title": title or caption, "labels": [str(r[0]).strip() for r in data], "series": series, "horizontal": horizontal,
            "y_label": _unit_suffix([c["head"] for c in picked]), "auto": True}
