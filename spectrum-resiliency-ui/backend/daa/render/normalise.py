"""
Deterministic clean-up of what a model supplies for a report or a chart: text, axis titles and number formats.

The model gives titles, labels, numbers and prose; every renderer (ECharts page, matplotlib PNG, Word, PDF, Excel,
PowerPoint) draws from the same normalised spec, so the fixes live here once:

  * clean_text / clean_cell: collapsed whitespace, no stray markdown markers in a title, caption, label or table cell,
    "word.Word" glued sentences separated when that is obviously safe
  * same_text: is a caption just the title again (case and punctuation ignored, or one inside the other)
  * chart(spec): axis titles on the right axis for horizontal charts, a value-axis title when there is none, percent
    detection with the axis capped at 100, label decimals, long category labels turned into rows
  * the same number formatting for every renderer (fmt_value / fmt_tick)

This module imports nothing from the package, so filegen and every renderer can use it.
static/echarts-spec.js carries the same rules for specs that never went through validate_chart (older stored charts).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

# ------------------------------------------------------------------------------------------------------------- text
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f​‌‍⁠﻿]")
_WS = re.compile(r"[ \t\r\n\f\v   ]+")
_LEAD = re.compile(r"^(?:#{1,6}\s+|#{1,6}(?=[A-Za-z])|>\s+|[-*+•]\s+(?=[^\d\s]))+")
_BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
_UNDER = re.compile(r"(?<![\w])__(?=\S)(.+?)(?<=\S)__(?![\w])")
_CODE = re.compile(r"`+([^`]+?)`+")
_DUNDER = re.compile(r"^[a-z0-9_]+$")
# "population.Employee accounts": a lowercase word, a full stop, a capitalised word, inside running text.
# Not touched: a.b.C chains, names with digits or underscores, anything followed by "(" or "." (code), short left words.
_GLUE = re.compile(r"(?<![\w.@/\\-])([a-z]{3,})([.!?])([A-Z][a-z]+)(?=[\s,;:!?)]|$)")


def clean_text(value: Any, limit: int = 0, glue: bool = True, lead: bool = True) -> str:
    """A title, caption, heading, label or note as plain text: the words are never rewritten."""
    s = _CTRL.sub("", str("" if value is None else value))
    s = _WS.sub(" ", s).strip()
    if not s:
        return ""
    if lead:
        s = _LEAD.sub("", s)
    s = _BOLD.sub(r"\1", s)
    s = _UNDER.sub(lambda m: m.group(0) if _DUNDER.match(m.group(1)) else m.group(1), s)
    s = _CODE.sub(r"\1", s)
    s = s.replace("**", "").replace("`", "")
    if lead:
        s = re.sub(r"\s+#{1,6}$", "", s)                     # "Title ##" closing markers
    if glue and s.count(" ") >= 2:
        s = _GLUE.sub(lambda m: f"{m.group(1)}{m.group(2)} {m.group(3)}", s)
    s = _WS.sub(" ", s).strip()
    return s[:limit] if limit else s


def clean_cell(value: Any) -> Any:
    """A table cell: numbers and None pass through; text loses repeated spaces and markdown markers, nothing else."""
    if not isinstance(value, str):
        return value
    return clean_text(value, glue=False, lead=False)


def _key(s: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())


def same_text(a: Any, b: Any) -> bool:
    """True when two strings say the same thing: equal without case and punctuation, or one contained in the other."""
    ka, kb = _key(a), _key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    short, long_ = (ka, kb) if len(ka) <= len(kb) else (kb, ka)
    return len(short) >= 12 and short in long_


def caption_for(caption: Any, *titles: Any) -> str:
    """The caption to print under a figure: '' when it only repeats a title already on the page."""
    cap = clean_text(caption)
    return "" if any(same_text(cap, t) for t in titles if t) else cap


# ----------------------------------------------------------------------------------------------------------- numbers
_ID_COL = re.compile(r"(?:^|[\s_#.])(?:id|ids|key|code|no|nbr|num|number|zip|postcode|year|yr|phone|acct|account|sku|query|ticket)(?:$|[\s_#.])", re.I)
_PLAIN_NUM = re.compile(r"^([-+]?[$\u20ac\u00a3]?)(\d{4,})(\.\d+)?(\s?%)?$")


def id_like(column: Any) -> bool:
    """A column whose digits are a name, not an amount (account number, year, code): never given thousands separators."""
    return bool(_ID_COL.search(str(column or "")))


def group_digits(text: Any) -> str:
    """'1204551' -> '1,204,551' for a number written as plain text in a table (four digits or more, no leading zero); anything else is returned as it is."""
    s = str("" if text is None else text).strip()
    m = _PLAIN_NUM.match(s)
    if not m or m.group(2).startswith("0"):
        return s
    return f"{m.group(1)}{int(m.group(2)):,}{m.group(3) or ''}{m.group(4) or ''}"


def groupable(column: Any, values: List[Any]) -> bool:
    """May the numbers of this text column get thousands separators? Not an id-like column, and not a column of years."""
    if id_like(column):
        return False
    plain = [str(v).strip() for v in values if v is not None and re.fullmatch(r"\d{4}", str(v).strip())]
    nonblank = [v for v in values if v is not None and str(v).strip()]
    return not (plain and len(plain) == len(nonblank) and all(1900 <= int(v) <= 2100 for v in plain))


_PROTECT = re.compile(r"(`[^`]*`|\[[^\]]*\]\([^)]*\)|https?://\S+|\[\[[^\]]*\]\])")


def fix_prose(text: Any) -> str:
    """Running text from a model: glued sentences ("accounts.The share") get their space back. Code spans, links and placeholders are left
    alone, and so is every word: nothing is rewritten."""
    parts = _PROTECT.split(str("" if text is None else text))
    for i in range(0, len(parts), 2):
        if parts[i].count(" ") >= 2:
            parts[i] = _GLUE.sub(lambda m: f"{m.group(1)}{m.group(2)} {m.group(3)}", parts[i])
    return "".join(parts)


def _nums(spec: Dict[str, Any]) -> List[float]:
    out: List[float] = []
    for sr in spec.get("series") or []:
        for v in (sr.get("values") if isinstance(sr, dict) else None) or []:
            if isinstance(v, bool):
                continue
            if isinstance(v, (int, float)) and v == v and abs(v) != float("inf"):
                out.append(float(v))
            elif isinstance(v, (list, tuple)):
                out.extend(float(x) for x in v if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x)
    return out


_PCT_STRONG = re.compile(r"%|\bpct\b|\bpercent(?:age)?s?\b", re.I)
_PCT_WORD = re.compile(r"%|\bpct\b|\bpercent(?:age)?s?\b|\bshare\b|\brate\b|\bratio\b|\bproportion\b", re.I)
_GENERIC = re.compile(r"^(?:value|values|series ?\d*|data|count|y|total)?$", re.I)
_MEASURE = re.compile(r"%|\$|\b(?:pct|percent(?:age)?|share|rate|ratio|count|counts|total|totals|number|amount|volume|sum|avg|average|mean|median|"
                      r"value|values|score|hours|minutes|seconds|days|ms|usd|revenue|cost|price|spend|qty|quantity|rows|records|failing|failed|failures|errors)\b", re.I)
SERIES_AXES = ("bar", "horizontal_bar", "stacked_bar", "line", "area", "mixed", "histogram", "boxplot", "candlestick")


def detect_percent(spec: Dict[str, Any]) -> bool:
    """Are the plotted values percentages? A % sign, pct or percent on the format, unit, value-axis title or every series name says so;
    share / rate words (and the title) count only when every value is between 0 and 100."""
    if spec.get("type") in ("scatter", "heatmap", "treemap", "sunburst", "sankey", "funnel", "pie", "doughnut", "gauge", "candlestick", "boxplot", "histogram", "custom"):
        return False
    if spec.get("_percent") or spec.get("__percent"):
        return True
    fmt = f"{spec.get('number_format') or ''} {spec.get('unit') or ''}"
    if _PCT_STRONG.search(fmt):
        return True
    vals = _nums(spec)
    if not vals:
        return False
    names = [str(sr.get("name") or "") for sr in spec.get("series") or [] if isinstance(sr, dict)]
    val_title = str(spec.get("y_label") or "")
    in_range = min(vals) >= 0 and max(vals) <= 100
    if _PCT_STRONG.search(val_title) or (names and all(_PCT_STRONG.search(n) for n in names)):
        return True
    if not in_range:
        return False
    if _PCT_WORD.search(val_title) or (names and all(_PCT_WORD.search(n) for n in names)):
        return max(vals) > 1 or bool(_PCT_STRONG.search(val_title + " " + " ".join(names)))
    return bool(_PCT_WORD.search(str(spec.get("title") or ""))) and max(vals) > 1 and len(names) <= 1


def decimals_for(vals: List[float], percent: bool) -> int:
    """Decimals for value labels: none for whole numbers, one otherwise, two only when everything is below 1."""
    if not vals or all(abs(v - round(v)) < 1e-9 for v in vals):
        return 0
    return 2 if max(abs(v) for v in vals) < 1 else 1


def _trim(s: str) -> str:
    return s.rstrip("0").rstrip(".") if "." in s else s


def fmt_value(v: Any, vf: Optional[Dict[str, Any]] = None) -> str:
    """A value label: 97.6%, 1,234, 12.5K, 3.42M. vf is spec['value_format']."""
    if v is None or isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return ""
    vf = vf or {}
    dec = int(vf.get("decimals", 1))
    if vf.get("kind") == "percent":
        return _trim(f"{v:,.{dec}f}") + "%"
    unit = int(vf.get("unit") or 0)
    if unit == 0 and abs(v) >= 1e4:                              # no chart-wide scale: each number takes its own
        unit = 1_000_000_000 if abs(v) >= 1e9 else 1_000_000 if abs(v) >= 1e6 else 1_000
    if unit > 1:
        return "0" if v == 0 else _trim(f"{v / unit:,.{1 if unit == 1000 else 2}f}") + {1000: "K", 1_000_000: "M", 1_000_000_000: "B"}[unit]
    return f"{int(round(v)):,}" if abs(v - round(v)) < 1e-9 else _trim(f"{v:,.{max(dec, 1)}f}")


def fmt_tick(v: float, vf: Optional[Dict[str, Any]] = None) -> str:
    """An axis tick: like a label, without padding decimals (0, 25%, 50% ...)."""
    vf = dict(vf or {})
    if vf.get("kind") == "percent":
        return _trim(f"{v:,.2f}") + "%"
    return fmt_value(v, {**vf, "decimals": 2})


def value_format(spec: Dict[str, Any]) -> Dict[str, Any]:
    """{kind: percent|number, decimals, unit?, axis_max?} for one chart: every label, tick and tooltip of it uses this."""
    vals = _nums(spec)
    pct = detect_percent(spec)
    vf: Dict[str, Any] = {"kind": "percent" if pct else "number", "decimals": decimals_for(vals, pct)}
    top = max((abs(v) for v in vals), default=0.0)
    if spec.get("stacked") or spec.get("type") == "stacked_bar":          # the stack total is what the axis shows
        n = len(spec.get("labels") or [])
        for i in range(n):
            tot = sum(max(0.0, float(sr["values"][i])) for sr in spec.get("series") or []
                      if i < len(sr.get("values") or []) and isinstance(sr["values"][i], (int, float)) and not isinstance(sr["values"][i], bool))
            top = max(top, tot)
    if pct:
        if 50 < top <= 100.5 and min(vals, default=0) >= 0:
            vf["axis_max"] = 100                        # a share never runs past 100 unless the data does
    else:
        vf["unit"] = 0 if not vals else 1_000_000_000 if top >= 1e9 else 1_000_000 if top >= 1e6 else 1_000 if top >= 1e4 else 1
    return vf


# ------------------------------------------------------------------------------------------------------------ charts
_DATEISH = re.compile(r"^\d{4}-\d{2}(-\d{2})?([T ]\d{2}:\d{2}.*)?$|^\d{1,2}[/-]\d{1,2}([/-]\d{2,4})?$|^(Q[1-4]|[A-Z][a-z]{2})[ '-]?\d{2,4}$|^\d{4}$|^-?\d+(\.\d+)?$")
REF_WIDTH = 680            # the plot width a chart is laid out for when nobody knows the page yet (chat card, document figure)
CHAR_PX = 6.3              # one 11px axis-label character, on average


def _measure_like(label: str, spec: Dict[str, Any]) -> bool:
    if not label:
        return False
    if _MEASURE.search(label):
        return True
    for sr in spec.get("series") or []:
        if isinstance(sr, dict) and same_text(label, sr.get("name")):
            return True
    m = re.match(r"^(.*?)\s+by\s+(.*)$", str(spec.get("title") or ""), re.I)        # "Revenue by region": the measure comes first
    if m and len(_key(label)) >= 3:
        if _key(label) in _key(m.group(1)) and _key(label) not in _key(m.group(2)):
            return True
    return False


def split_axes(spec: Dict[str, Any]) -> Dict[str, str]:
    """{category, value}: which title belongs to which axis. The spec says x_label = categories, y_label = values, but for a
    horizontal chart a model writes them as it sees them (y = the rows). A title that reads as a measure goes to the value axis."""
    x, y = clean_text(spec.get("x_label")), clean_text(spec.get("y_label"))
    horizontal = bool(spec.get("horizontal")) or spec.get("type") == "horizontal_bar"
    if not horizontal or spec.get("axis_norm"):
        return {"category": x, "value": y}
    mx, my = _measure_like(x, spec), _measure_like(y, spec)
    if x and y:
        if my and not mx:
            return {"category": x, "value": y}
        return {"category": y, "value": x}                    # as seen on the picture: x runs along the values
    if y:
        return {"category": "", "value": y} if my else {"category": y, "value": ""}
    if x:
        return {"category": "", "value": x} if mx else {"category": x, "value": ""}
    return {"category": "", "value": ""}


def wants_rows(spec: Dict[str, Any]) -> bool:
    """A vertical bar chart whose category labels cannot sit under their bars even on two lines reads better as rows."""
    if spec.get("type") not in ("bar", "stacked_bar") or spec.get("horizontal") or spec.get("band") or spec.get("marks"):
        return False
    labels = [str(l) for l in spec.get("labels") or []]
    n, s = len(labels), len(spec.get("series") or [])
    if n < 3 or n > 40 or (s > 4 and not spec.get("stacked")) or all(_DATEISH.match(l) for l in labels):
        return False
    slot = (REF_WIDTH - 70) / n - 8
    longest = max(len(l) for l in labels)
    word = max(len(w) for l in labels for w in (l.split() or [""]))
    two_lines = max((longest + 1) / 2 + 2, word) * CHAR_PX
    return two_lines > slot and longest > 12


def axis_subtitle(spec: Dict[str, Any]) -> str:
    """'% failing by Check': what the axes show, for the line under a headline that already carries the chart's title."""
    t = spec.get("type")
    if t in ("pie", "doughnut", "funnel"):
        nm = clean_text(((spec.get("series") or [{}])[0] or {}).get("name"))
        return "" if _GENERIC.match(nm) else nm
    if t not in SERIES_AXES and t != "scatter":
        return ""
    val, cat = clean_text(spec.get("y_label")), clean_text(spec.get("x_label"))
    if t == "scatter":
        return f"{val} against {cat}" if val and cat else ""
    if not val:
        names = [clean_text(sr.get("name")) for sr in spec.get("series") or [] if isinstance(sr, dict)]
        names = [n for n in names if not _GENERIC.match(n)]
        val = names[0] if len(names) == 1 else (", ".join(names[:3]) if 1 < len(names) <= 3 else "")
    if val and cat:
        return f"{val} by {cat}"
    return val or cat


def chart(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Normalise a validated chart spec in place (idempotent) and return it."""
    if not isinstance(spec, dict) or spec.get("type") == "custom":
        return spec
    for k, lim in (("title", 200), ("subtitle", 200), ("x_label", 60), ("y_label", 60), ("note", 300)):
        if spec.get(k):
            spec[k] = clean_text(spec[k], lim)
    for k in ("labels", "y_labels", "nodes"):
        if isinstance(spec.get(k), list):
            spec[k] = [clean_text(v, 60, glue=False) if isinstance(v, str) else v for v in spec[k]]
    for sr in spec.get("series") or []:
        if isinstance(sr, dict) and isinstance(sr.get("name"), str):
            sr["name"] = clean_text(sr["name"], 80, glue=False) or sr["name"]
    t = spec.get("type")
    if t in SERIES_AXES:
        if not spec.get("axis_norm"):
            ax = split_axes(spec)
            spec["x_label"], spec["y_label"] = ax["category"][:60], ax["value"][:60]
            if wants_rows(spec):
                spec["horizontal"] = True
                spec["auto_rows"] = True
        names = [str(sr.get("name") or "") for sr in spec.get("series") or [] if isinstance(sr, dict)]
        if not spec.get("y_label") and len(names) == 1 and not _GENERIC.match(names[0]) and t not in ("boxplot", "candlestick", "histogram"):
            spec["y_label"] = names[0][:60]               # the value axis is never anonymous when one series names the measure
        unit = clean_text(spec.get("unit"))[:12]
        if unit and unit != "%" and spec.get("y_label") and unit.lower() not in spec["y_label"].lower():
            spec["y_label"] = f"{spec['y_label']} ({unit})"[:60]
        elif unit and unit != "%" and not spec.get("y_label"):
            spec["y_label"] = unit
    if t in SERIES_AXES or t == "radar":
        spec["value_format"] = value_format(spec)
    spec["axis_norm"] = 1
    return spec
