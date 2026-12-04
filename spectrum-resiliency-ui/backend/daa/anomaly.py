"""
Trend and anomaly detection for series and distributions (numeric and categorical).

Everything here is local arithmetic on small aggregates (the Oracle work is done by app/profiler.py, which pushes
GROUP BY to the database). Methods are chosen from what the data can support:

  tier       points   what runs
  none       < 3      no statistics; values are reported with the assumptions that would apply
  scarce     3-7      ratio-to-median rule, zero-where-expected rule, Poisson noise for counts
  small      8-29     + robust z (median / MAD), IQR fences, consensus of methods
  adequate   30-89    + seasonality detection (autocorrelation), seasonal-naive residuals, EWMA control limits,
                        CUSUM level shifts, change points (binary segmentation), Theil-Sen trend + Mann-Kendall test
  rich       >= 90    + Isolation Forest voter (scikit-learn, when installed) on value / residual / step features

An anomaly needs agreement: two methods, or one method with a very large score. Each finding carries the expected
value, the band it fell outside of, the methods that flagged it, a severity and a plain-language reason, so the
reasoning agent can decide whether it is a defect, an expected business event or noise. Calendar effects (weekday,
weekend, US federal holidays, month start/end) are annotated because they are the most common "expected" causes.

Categorical distributions are compared with the Population Stability Index (PSI) and Jensen-Shannon distance
against a rolling baseline, plus new / vanished categories and cardinality changes. Rates (null %, zero %) use
binomial reasoning (Wilson intervals) so a 2-point move on 50 rows is not treated like a 2-point move on 5 million.
"""
from __future__ import annotations

import datetime as dt
import logging
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

log = logging.getLogger("daa.anomaly")

SENSITIVITY = {"low": {"z": 4.5, "iqr": 3.0, "ratio": 0.7, "psi": 0.25, "ewma_l": 3.5},
               "medium": {"z": 3.5, "iqr": 2.0, "ratio": 0.5, "psi": 0.2, "ewma_l": 3.0},
               "high": {"z": 2.8, "iqr": 1.5, "ratio": 0.35, "psi": 0.1, "ewma_l": 2.5}}
MAD_K = 1.4826


# --------------------------------------------------------------------------- helpers

def tier_for(n: int) -> str:
    return "none" if n < 3 else "scarce" if n < 8 else "small" if n < 30 else "adequate" if n < 90 else "rich"


def _f(v: Any) -> float:
    try:
        if v is None:
            return float("nan")
        return float(v)
    except (TypeError, ValueError):
        return float("nan")


def _parse_label(label: Any) -> Optional[dt.date]:
    if isinstance(label, dt.datetime):
        return label.date()
    if isinstance(label, dt.date):
        return label
    s = str(label).strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%d-%b-%Y", "%d-%b-%y", "%Y-%m", "%Y/%m/%d", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(s[:19] if "T" in s or " " in s else s, fmt).date()
        except ValueError:
            continue
    return None


def _us_holiday(d: dt.date) -> Optional[str]:
    """US federal holidays (observed) -- the usual reason a daily load is small or missing."""
    y = d.year

    def nth_weekday(month: int, weekday: int, n: int) -> dt.date:
        first = dt.date(y, month, 1)
        off = (weekday - first.weekday()) % 7
        return first + dt.timedelta(days=off + 7 * (n - 1))

    def last_weekday(month: int, weekday: int) -> dt.date:
        nxt = dt.date(y + (month == 12), (month % 12) + 1, 1)
        last = nxt - dt.timedelta(days=1)
        return last - dt.timedelta(days=(last.weekday() - weekday) % 7)

    def observed(date: dt.date) -> dt.date:
        if date.weekday() == 5:
            return date - dt.timedelta(days=1)
        if date.weekday() == 6:
            return date + dt.timedelta(days=1)
        return date
    fixed = {"New Year's Day": observed(dt.date(y, 1, 1)), "Juneteenth": observed(dt.date(y, 6, 19)), "Independence Day": observed(dt.date(y, 7, 4)),
             "Veterans Day": observed(dt.date(y, 11, 11)), "Christmas Day": observed(dt.date(y, 12, 25)),
             "Martin Luther King Jr. Day": nth_weekday(1, 0, 3), "Presidents' Day": nth_weekday(2, 0, 3), "Memorial Day": last_weekday(5, 0),
             "Labor Day": nth_weekday(9, 0, 1), "Columbus Day": nth_weekday(10, 0, 2), "Thanksgiving": nth_weekday(11, 3, 4)}
    for name, date in fixed.items():
        if date == d:
            return name
    if d == nth_weekday(11, 3, 4) + dt.timedelta(days=1):
        return "Day after Thanksgiving"
    return None


def calendar_notes(label: Any) -> List[str]:
    d = _parse_label(label)
    if not d:
        return []
    notes = []
    if d.weekday() >= 5:
        notes.append("weekend")
    hol = _us_holiday(d)
    if hol:
        notes.append(f"US holiday: {hol}")
    if d.day == 1:
        notes.append("first day of month")
    nxt = d + dt.timedelta(days=1)
    if nxt.day == 1:
        notes.append("last day of month")
    if d.month in (1, 4, 7, 10) and d.day == 1:
        notes.append("quarter start")
    return notes


def _robust_stats(x: np.ndarray) -> Dict[str, float]:
    x = x[~np.isnan(x)]
    if x.size == 0:
        return {"median": float("nan"), "mad": float("nan"), "mean": float("nan"), "std": float("nan"), "min": float("nan"), "max": float("nan")}
    med = float(np.median(x))
    mad = float(np.median(np.abs(x - med))) * MAD_K
    return {"median": med, "mad": mad, "mean": float(np.mean(x)), "std": float(np.std(x, ddof=1)) if x.size > 1 else 0.0,
            "min": float(np.min(x)), "max": float(np.max(x)), "q1": float(np.percentile(x, 25)), "q3": float(np.percentile(x, 75))}


def _scale(stats: Dict[str, float], kind: str) -> float:
    """Spread used for z-scores: MAD, falling back to std, then to Poisson noise for counts, then 5% of level."""
    mad, std, med = stats.get("mad", 0.0), stats.get("std", 0.0), stats.get("median", 0.0)
    if mad and mad > 0:
        return mad
    if std and std > 0:
        return std
    if kind == "count" and med and med > 0:
        return math.sqrt(med)
    return max(abs(med) * 0.05, 1e-9)


def _acf(x: np.ndarray, lag: int) -> float:
    if lag <= 0 or x.size <= lag + 2:
        return 0.0
    a, b = x[:-lag], x[lag:]
    if np.std(a) == 0 or np.std(b) == 0:
        return 0.0
    return float(np.corrcoef(a, b)[0, 1])


def _theil_sen(y: np.ndarray) -> float:
    n = y.size
    if n < 3:
        return 0.0
    idx = np.arange(n)
    if n > 300:                                   # cap pairs for speed
        sel = np.linspace(0, n - 1, 300).astype(int)
        y, idx = y[sel], idx[sel]
        n = y.size
    i, j = np.triu_indices(n, k=1)
    slopes = (y[j] - y[i]) / (idx[j] - idx[i])
    return float(np.median(slopes)) if slopes.size else 0.0


def _mann_kendall_p(y: np.ndarray) -> float:
    n = y.size
    if n < 8:
        return 1.0
    s = 0
    for k in range(n - 1):
        s += int(np.sum(np.sign(y[k + 1:] - y[k])))
    var = n * (n - 1) * (2 * n + 5) / 18.0
    if var <= 0:
        return 1.0
    z = (s - 1) / math.sqrt(var) if s > 0 else (s + 1) / math.sqrt(var) if s < 0 else 0.0
    return float(math.erfc(abs(z) / math.sqrt(2)))          # two-sided


def _change_points(y: np.ndarray, min_size: int = 5, max_points: int = 3) -> List[int]:
    """Binary segmentation on the mean with a BIC-style penalty; returns split indices (start of the new regime)."""
    n = y.size
    if n < 2 * min_size:
        return []
    sigma2 = float(np.var(y)) or 1e-9
    penalty = 3.0 * math.log(n) * sigma2
    out: List[int] = []

    def cost(seg: np.ndarray) -> float:
        return float(np.sum((seg - seg.mean()) ** 2)) if seg.size else 0.0

    def split(lo: int, hi: int, depth: int) -> None:
        if hi - lo < 2 * min_size or len(out) >= max_points or depth > 4:
            return
        seg = y[lo:hi]
        base = cost(seg)
        best, best_gain = -1, 0.0
        for k in range(min_size, seg.size - min_size + 1):
            gain = base - cost(seg[:k]) - cost(seg[k:])
            if gain > best_gain:
                best, best_gain = k, gain
        if best > 0 and best_gain > penalty:
            out.append(lo + best)
            split(lo, lo + best, depth + 1)
            split(lo + best, hi, depth + 1)
    split(0, n, 0)
    return sorted(out)


def _rolling_median(y: np.ndarray, window: int) -> np.ndarray:
    if window <= 1:
        return y.copy()
    out = np.full(y.size, np.nan)
    half = window // 2
    for i in range(y.size):
        seg = y[max(0, i - half): i + half + 1]
        if np.sum(~np.isnan(seg)):
            out[i] = np.nanmedian(seg)
    return out


def _cusum(y: np.ndarray, k: float = 0.5, h: float = 5.0) -> List[int]:
    """Tabular CUSUM on standardised values; returns indices where a level shift is signalled."""
    s = y[~np.isnan(y)]
    if s.size < 8:
        return []
    med = np.median(s)
    scale = (np.median(np.abs(s - med)) * MAD_K) or (np.std(s) or 1.0)
    z = (y - med) / scale
    sp = sn = 0.0
    hits: List[int] = []
    for i, v in enumerate(z):
        if np.isnan(v):
            continue
        sp = max(0.0, sp + v - k)
        sn = max(0.0, sn - v - k)
        if sp > h or sn > h:
            hits.append(i)
            sp = sn = 0.0
    return hits


def _wilson(p: float, n: float, z: float = 1.96) -> Tuple[float, float]:
    if n <= 0:
        return (0.0, 1.0)
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(max(p * (1 - p) / n + z * z / (4 * n * n), 0.0)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


# --------------------------------------------------------------------------- series

def detect_series(points: Sequence[Tuple[Any, Any]], kind: str = "auto", sensitivity: str = "medium",
                  seasonality: Any = "auto", name: str = "value") -> Dict[str, Any]:
    """points: [(label, value)] in order. kind: count (non-negative volumes), rate (0..1), metric (anything), auto."""
    sens = SENSITIVITY.get(str(sensitivity).lower(), SENSITIVITY["medium"])
    labels = [p[0] for p in points]
    y = np.array([_f(p[1]) for p in points], dtype=float)
    n = int(np.sum(~np.isnan(y)))
    tier = tier_for(n)
    if kind == "auto":
        valid = y[~np.isnan(y)]
        kind = "rate" if valid.size and valid.min() >= 0 and valid.max() <= 1.0 and not np.all(valid == np.round(valid)) else \
               "count" if valid.size and valid.min() >= 0 and np.all(valid == np.round(valid)) else "metric"
    res: Dict[str, Any] = {"name": name, "n": n, "tier": tier, "kind": kind, "sensitivity": sensitivity, "methods": [], "assumptions": [],
                           "anomalies": [], "change_points": [], "trend": None, "seasonality": None, "gaps": [], "band": None}
    if n == 0:
        res["assumptions"].append("no values to analyse")
        return res
    stats = _robust_stats(y)
    res["baseline"] = {k: (None if (isinstance(v, float) and math.isnan(v)) else round(v, 6)) for k, v in stats.items()}
    # calendar gaps (daily / monthly labelled series)
    dates = [_parse_label(lb) for lb in labels]
    if all(dates) and len(dates) >= 3:
        steps = sorted({(dates[i + 1] - dates[i]).days for i in range(len(dates) - 1) if dates[i + 1] > dates[i]})
        step = steps[0] if steps else 1
        if step == 1:
            missing = []
            for i in range(len(dates) - 1):
                gap = (dates[i + 1] - dates[i]).days
                if 1 < gap <= 60:
                    missing += [(dates[i] + dt.timedelta(days=k)).isoformat() for k in range(1, gap)]
            res["gaps"] = missing[:30]
            if missing:
                res["assumptions"].append(f"{len(missing)} period(s) have no rows at all (listed in gaps); a missing day is itself a finding for a daily load")
    if tier == "none":
        res["assumptions"].append(f"only {n} value(s): no distribution can be formed; compare with the documented expectation instead")
        res["anomalies"] = _scarce_rules(labels, y, stats, kind, sens, res)
        return res

    scores: Dict[int, Dict[str, Any]] = {}

    def vote(i: int, method: str, score: float, expected: float, lower: float, upper: float) -> None:
        e = scores.setdefault(i, {"methods": [], "score": 0.0, "expected": expected, "lower": lower, "upper": upper})
        e["methods"].append(method)
        e["score"] = max(e["score"], float(score))
        if method in ("seasonal_z", "robust_z"):          # the most specific expectation wins
            e["expected"], e["lower"], e["upper"] = expected, lower, upper

    scale = _scale(stats, kind)
    # ---- scarce: ratio rules --------------------------------------------------------------------
    for a in _scarce_rules(labels, y, stats, kind, sens, res):
        vote(a["index"], a["method"], a["score"], a["expected"], a["lower"], a["upper"])
    res["methods"].append("ratio_to_median")
    if tier == "scarce":
        res["assumptions"].append(f"{n} points: a value is flagged when it deviates more than {int(sens['ratio'] * 100)}% from the median"
                                  + (" or is zero where others are not; Poisson noise is assumed for counts" if kind == "count" else ""))
        res["anomalies"] = _collect(scores, labels, y, sens, require=1)
        res["band"] = _band(y, stats["median"], scale if kind != "count" else max(scale, math.sqrt(max(stats["median"], 1))), sens["z"])
        return res

    # ---- small and up: robust z, IQR -----------------------------------------------------------
    z = (y - stats["median"]) / scale
    for i, v in enumerate(z):
        if not np.isnan(v) and abs(v) > sens["z"]:
            vote(i, "robust_z", abs(v), stats["median"], stats["median"] - sens["z"] * scale, stats["median"] + sens["z"] * scale)
    res["methods"].append("robust_z(MAD)")
    iqr = stats["q3"] - stats["q1"]
    if iqr > 0:
        lo, hi = stats["q1"] - sens["iqr"] * iqr, stats["q3"] + sens["iqr"] * iqr
        for i, v in enumerate(y):
            if not np.isnan(v) and (v < lo or v > hi):
                vote(i, "iqr_fence", abs(v - stats["median"]) / scale, stats["median"], lo, hi)
        res["methods"].append("iqr_fence")
    res["band"] = _band(y, stats["median"], scale, sens["z"])
    if tier == "small":
        res["assumptions"].append(f"{n} points: robust z (median/MAD) and IQR fences; seasonality cannot be assessed below 30 points")
        res["trend"] = _trend(y, stats)
        res["anomalies"] = _collect(scores, labels, y, sens)
        return res

    # ---- adequate and up: seasonality, residual z, EWMA, CUSUM, change points, trend ---------
    period = _season_period(y, dates, seasonality)
    if period:
        strength = _acf(y[~np.isnan(y)], period)
        res["seasonality"] = {"period": period, "strength": round(strength, 3), "how": "autocorrelation"}
        resid, expected = _seasonal_residuals(y, period)
        rstats = _robust_stats(resid)
        rscale = _scale(rstats, "metric")
        # with a seasonal pattern the global-median voters are wrong by construction (every weekend would be
        # "low"): vote again on the residuals instead
        scores.clear()
        res["methods"] = [m for m in res["methods"] if m not in ("ratio_to_median", "robust_z(MAD)", "iqr_fence")]
        rz = resid / rscale
        for i, v in enumerate(rz):
            if not np.isnan(v) and abs(v) > sens["z"]:
                vote(i, "seasonal_z", abs(v), expected[i], expected[i] - sens["z"] * rscale, expected[i] + sens["z"] * rscale)
        q1, q3 = rstats.get("q1", 0.0), rstats.get("q3", 0.0)
        if q3 > q1:
            for i, v in enumerate(resid):
                if not np.isnan(v) and (v < q1 - sens["iqr"] * (q3 - q1) or v > q3 + sens["iqr"] * (q3 - q1)):
                    vote(i, "residual_iqr", abs(v) / rscale, expected[i], expected[i] + q1 - sens["iqr"] * (q3 - q1), expected[i] + q3 + sens["iqr"] * (q3 - q1))
        for i, v in enumerate(y):
            e = expected[i]
            if not np.isnan(v) and not np.isnan(e) and e and abs(v / e - 1) > sens["ratio"]:
                vote(i, "ratio_to_expected", min(abs(v / e - 1) / sens["ratio"] * sens["z"], 50.0), e, e * (1 - sens["ratio"]), e * (1 + sens["ratio"]))
        res["methods"] += [f"seasonal_naive(period={period})", "residual_iqr", "ratio_to_expected"]
        res["band"] = {"expected": [None if np.isnan(e) else round(float(e), 4) for e in expected],
                       "lower": [None if np.isnan(e) else round(float(e - sens["z"] * rscale), 4) for e in expected],
                       "upper": [None if np.isnan(e) else round(float(e + sens["z"] * rscale), 4) for e in expected]}
        base_for_ewma = resid
    else:
        base_for_ewma = y - stats["median"]
    # EWMA control chart on (residual) values: a sustained excursion (3+ consecutive points beyond the limit) is a
    # level signal, not a point anomaly -- it is reported with the change points
    lam, L = 0.3, sens["ewma_l"]
    s_ = 0.0
    sig = _scale(_robust_stats(base_for_ewma), "metric")
    base_for_ewma = np.clip(base_for_ewma, -4 * sig, 4 * sig)       # one spike must not look like a shift
    run_start, run_len = None, 0
    warm = max(3, period or 1)
    for i, v in enumerate(base_for_ewma):
        if np.isnan(v):
            continue
        s_ = lam * v + (1 - lam) * s_
        limit = L * sig * math.sqrt(lam / (2 - lam) * (1 - (1 - lam) ** (2 * (i + 1))))
        if abs(s_) > limit and i >= warm:
            run_start = i if run_start is None else run_start
            run_len += 1
        else:
            if run_len >= 3 and run_start is not None:
                res["change_points"].append({"index": int(run_start), "label": str(labels[run_start]), "method": "ewma_shift", "before_mean": None, "after_mean": None,
                                             "change_pct": None, "length": run_len})
            run_start, run_len = None, 0
    if run_len >= 3 and run_start is not None:
        res["change_points"].append({"index": int(run_start), "label": str(labels[run_start]), "method": "ewma_shift", "before_mean": None, "after_mean": None, "change_pct": None, "length": run_len})
    res["methods"].append("ewma_control")
    # level shifts: binary segmentation on the smoothed series (rolling median over one season removes the weekly
    # pattern), CUSUM on the residuals as a second opinion
    smooth = _rolling_median(y, period or 1)
    cps = _change_points(smooth[~np.isnan(smooth)])
    for c in cps:
        before, after = y[:c], y[c:]
        bm, am = float(np.nanmean(before)), float(np.nanmean(after))
        res["change_points"].append({"index": int(c), "label": str(labels[c]), "before_mean": round(bm, 4), "after_mean": round(am, 4),
                                     "change_pct": round((am - bm) / abs(bm) * 100, 1) if bm else None, "method": "binary_segmentation"})
    res["methods"].append("change_points(binary_segmentation)")
    hits = [i for i in _cusum(base_for_ewma, k=0.75, h=6.0)]
    kept: List[int] = []
    for i in hits:
        if not any(abs(i - cp["index"]) <= max(3, (period or 1)) for cp in res["change_points"]) and not any(abs(i - k) < max(7, period or 1) for k in kept):
            kept.append(i)
    for i in kept[:3]:
        res["change_points"].append({"index": int(i), "label": str(labels[i]), "method": "cusum", "before_mean": None, "after_mean": None, "change_pct": None})
    res["methods"].append("cusum")
    res["change_points"].sort(key=lambda c: c["index"])
    res["trend"] = _trend(y, stats)
    # ---- rich: isolation forest voter -----------------------------------------------------------
    if tier == "rich":
        iso = _isolation_votes(y, base_for_ewma, dates)
        for i, sc in iso:
            vote(i, "isolation_forest", sc, float(stats["median"]), float("nan"), float("nan"))
        if iso is not None:
            res["methods"].append("isolation_forest")
    res["assumptions"].append(f"{n} points: anomalies need two agreeing methods (or one with a very large score)")
    res["anomalies"] = _collect(scores, labels, y, sens, change_points=res["change_points"], period=period or 1)
    return res


def _scarce_rules(labels: Sequence[Any], y: np.ndarray, stats: Dict[str, float], kind: str, sens: Dict[str, float], res: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    med = stats["median"]
    for i, v in enumerate(y):
        if np.isnan(v):
            continue
        if med and abs(v / med - 1) > sens["ratio"]:
            out.append({"index": i, "method": "ratio_to_median", "score": min(abs(v / med - 1) / sens["ratio"] * sens["z"], 50.0),
                        "expected": med, "lower": med * (1 - sens["ratio"]), "upper": med * (1 + sens["ratio"])})
        elif (med and v == 0 and kind in ("count", "metric")) or (med == 0 and v != 0 and kind == "count" and np.sum(y == 0) >= max(2, y.size // 2)):
            out.append({"index": i, "method": "zero_rule", "score": 10.0, "expected": med, "lower": med, "upper": med})
    return out


def _collect(scores: Dict[int, Dict[str, Any]], labels: Sequence[Any], y: np.ndarray, sens: Dict[str, float], require: int = 2,
             change_points: Optional[List[Dict[str, Any]]] = None, period: int = 1) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i, e in sorted(scores.items()):
        n_methods = len(set(e["methods"]))
        strong = e["score"] >= sens["z"] * 1.8 and set(e["methods"]) != {"isolation_forest"}     # the forest is a voter, never a sole witness
        if n_methods < require and not strong:
            continue
        v = float(y[i])
        exp = e["expected"]
        direction = "high" if (exp is None or math.isnan(exp) or v >= exp) else "low"
        dev = None if exp in (None, 0) or (isinstance(exp, float) and math.isnan(exp)) else (v - exp) / abs(exp) * 100
        adev = abs(dev) if dev is not None else None
        if (dev is not None and dev <= -70) or (v == 0 and exp and exp > 0) or (e["score"] >= 10 and (adev is None or adev >= 50)):
            sev = "critical"
        elif e["score"] >= 8 or (e["score"] >= 5 and (adev is None or adev >= 25)):
            sev = "high"
        elif n_methods >= 2:
            sev = "medium"
        else:
            sev = "possible"
        near_cp = next((cp for cp in (change_points or []) if cp.get("method") == "binary_segmentation" and 0 <= i - cp["index"] < 2 * max(period, 1)), None)
        out.append({"index": i, "label": str(labels[i]), "value": round(v, 6), "expected": None if exp is None or (isinstance(exp, float) and math.isnan(exp)) else round(float(exp), 6),
                    **({"note": f"within {2 * max(period, 1)} periods after the level shift at {near_cp['label']}: may be the new level, not a point anomaly"} if near_cp else {}),
                    "lower": None if e["lower"] is None or (isinstance(e["lower"], float) and math.isnan(e["lower"])) else round(float(e["lower"]), 6),
                    "upper": None if e["upper"] is None or (isinstance(e["upper"], float) and math.isnan(e["upper"])) else round(float(e["upper"]), 6),
                    "deviation_pct": None if dev is None else round(dev, 1), "direction": direction, "score": round(float(e["score"]), 2),
                    "severity": sev, "methods": sorted(set(e["methods"])), "calendar": calendar_notes(labels[i])})
    out.sort(key=lambda a: (-{"critical": 3, "high": 2, "medium": 1, "possible": 0}[a["severity"]], -a["score"]))
    return out[:40]


def _band(y: np.ndarray, centre: float, scale: float, k: float) -> Dict[str, Any]:
    return {"expected": [round(centre, 4)] * y.size, "lower": [round(centre - k * scale, 4)] * y.size, "upper": [round(centre + k * scale, 4)] * y.size}


def _trend(y: np.ndarray, stats: Dict[str, float]) -> Dict[str, Any]:
    yy = y[~np.isnan(y)]
    slope = _theil_sen(yy)
    p = _mann_kendall_p(yy)
    level = abs(stats["median"]) or abs(stats["mean"]) or 1.0
    pct = slope / level * 100
    direction = "flat"
    if p < 0.05 and abs(pct) > 0.2:
        direction = "rising" if slope > 0 else "falling"
    first, last = float(np.nanmean(yy[: max(1, yy.size // 4)])), float(np.nanmean(yy[-max(1, yy.size // 4):]))
    return {"method": "theil_sen+mann_kendall", "slope_per_period": round(slope, 6), "pct_per_period": round(pct, 3), "p_value": round(p, 4),
            "direction": direction, "first_quarter_mean": round(first, 4), "last_quarter_mean": round(last, 4),
            "overall_change_pct": round((last - first) / abs(first) * 100, 1) if first else None}


def _season_period(y: np.ndarray, dates: List[Optional[dt.date]], seasonality: Any) -> Optional[int]:
    if isinstance(seasonality, int) and seasonality > 1:
        return seasonality if y.size >= 3 * seasonality else None
    if str(seasonality).lower() in ("none", "off", "false", "0"):
        return None
    yy = y.copy()
    yy[np.isnan(yy)] = np.nanmedian(yy)
    candidates = []
    if all(dates) and len(dates) >= 3:
        step = (dates[1] - dates[0]).days
        candidates = [7] if step == 1 else [4, 13] if 6 <= step <= 8 else [12, 3] if step >= 28 else [7]
    else:
        candidates = [7, 12, 4]
    best, best_r = None, 0.3
    for p in candidates:
        if yy.size >= 3 * p:
            r = _acf(yy - np.median(yy), p)
            if r > best_r:
                best, best_r = p, r
    return best


def _seasonal_residuals(y: np.ndarray, period: int) -> Tuple[np.ndarray, np.ndarray]:
    """Expected value = median of the same phase over the previous (up to 8) cycles, shifted by the level drift
    between those cycles and the most recent one, so a slow trend is not read as anomalies. The first cycle uses
    the overall phase medians."""
    n = y.size
    expected = np.full(n, np.nan)
    phase_med = np.array([np.nanmedian(y[p::period]) if np.sum(~np.isnan(y[p::period])) else np.nan for p in range(period)])
    overall = float(np.nanmedian(y))
    for i in range(n):
        prev_idx = [j for j in range(i - period, max(-1, i - 9 * period), -period) if j >= 0 and not np.isnan(y[j])]
        if len(prev_idx) >= 2:
            prev = np.array([y[j] for j in prev_idx])
            recent = y[max(0, i - period): i]
            older = y[max(0, min(prev_idx) - period): max(0, i - period)]
            exp_ = float(np.median(prev))
            if np.sum(~np.isnan(recent)) >= max(3, period // 2) and np.sum(~np.isnan(older)) >= period:
                lvl_new, lvl_old = float(np.nanmedian(recent)), float(np.nanmedian(older))
                if lvl_new > 0 and lvl_old > 0:
                    exp_ *= lvl_new / lvl_old            # multiplicative drift keeps weekend/weekday proportions
                else:
                    exp_ += lvl_new - lvl_old
            expected[i] = exp_
        else:
            expected[i] = phase_med[i % period] if not np.isnan(phase_med[i % period]) else overall
    resid = y - expected
    return resid, expected


def _isolation_votes(y: np.ndarray, resid: np.ndarray, dates: List[Optional[dt.date]]) -> Optional[List[Tuple[int, float]]]:
    try:
        from sklearn.ensemble import IsolationForest
    except Exception:  # noqa: BLE001
        return None
    yy = np.where(np.isnan(y), np.nanmedian(y), y)
    rr = np.where(np.isnan(resid), 0.0, resid)
    step = np.diff(yy, prepend=yy[0])
    feats = [yy, rr, step]
    if all(dates):
        feats.append(np.array([d.weekday() for d in dates], dtype=float))
    X = np.column_stack(feats)
    try:
        clf = IsolationForest(n_estimators=100, contamination="auto", random_state=7)
        clf.fit(X)
        sc = -clf.score_samples(X)                 # higher = more anomalous
    except Exception:  # noqa: BLE001
        return None
    thr = np.percentile(sc, 97)
    med, mad = np.median(sc), (np.median(np.abs(sc - np.median(sc))) * MAD_K) or 1e-9
    return [(int(i), float((s - med) / mad)) for i, s in enumerate(sc) if s > thr and (s - med) / mad > 3]


# --------------------------------------------------------------------------- rates (null %, zero %)

def detect_rate(points: Sequence[Tuple[Any, Any, Any]], sensitivity: str = "medium", name: str = "rate", min_abs_pts: float = 1.0) -> Dict[str, Any]:
    """points: [(label, numerator, denominator)]. A rate moves 'significantly' when it leaves the baseline band AND
    the move is outside the binomial noise of that period's denominator AND it is at least min_abs_pts points."""
    sens = SENSITIVITY.get(str(sensitivity).lower(), SENSITIVITY["medium"])
    labels = [p[0] for p in points]
    num = np.array([_f(p[1]) for p in points]); den = np.array([_f(p[2]) for p in points])
    with np.errstate(divide="ignore", invalid="ignore"):
        rate = np.where(den > 0, num / den, np.nan)
    base = detect_series(list(zip(labels, rate)), kind="rate", sensitivity=sensitivity, seasonality="none", name=name)
    stats = base.get("baseline") or {}
    p0 = stats.get("median")
    keep: List[Dict[str, Any]] = []
    for a in base["anomalies"]:
        i = a["index"]
        r, n_ = rate[i], den[i]
        if np.isnan(r) or n_ <= 0 or p0 is None:
            continue
        lo, hi = _wilson(float(r), float(n_))
        if lo <= p0 <= hi:                      # within binomial noise of the baseline rate: not significant
            continue
        if abs(r - p0) * 100 < min_abs_pts:
            continue
        a["rate_pct"] = round(float(r) * 100, 3); a["baseline_pct"] = round(p0 * 100, 3); a["rows"] = int(n_)
        a["numerator"] = int(num[i]) if not np.isnan(num[i]) else None
        a["wilson_95"] = [round(lo * 100, 3), round(hi * 100, 3)]
        keep.append(a)
    base["anomalies"] = keep
    base["rates_pct"] = [None if np.isnan(r) else round(float(r) * 100, 3) for r in rate]
    base["assumptions"].append("a rate change counts only when it is outside the binomial noise of that period's row count (Wilson 95%) and at least "
                               f"{min_abs_pts} percentage point(s)")
    return base


# --------------------------------------------------------------------------- categorical distributions

def _psi(p: np.ndarray, q: np.ndarray, eps: float = 1e-4) -> float:
    p = np.clip(p, eps, None); q = np.clip(q, eps, None)
    p = p / p.sum(); q = q / q.sum()
    return float(np.sum((q - p) * np.log(q / p)))


def _js(p: np.ndarray, q: np.ndarray, eps: float = 1e-12) -> float:
    p = p / max(p.sum(), eps); q = q / max(q.sum(), eps)
    m = 0.5 * (p + q)

    def kl(a, b):
        mask = a > 0
        return float(np.sum(a[mask] * np.log2(a[mask] / np.clip(b[mask], eps, None))))
    return math.sqrt(max(0.0, 0.5 * kl(p, m) + 0.5 * kl(q, m)))


def compare_distributions(baseline: Dict[str, float], current: Dict[str, float], sensitivity: str = "medium", top: int = 6) -> Dict[str, Any]:
    sens = SENSITIVITY.get(str(sensitivity).lower(), SENSITIVITY["medium"])
    cats = sorted(set(baseline) | set(current), key=lambda c: -(baseline.get(c, 0) + current.get(c, 0)))
    b = np.array([float(baseline.get(c, 0)) for c in cats]); c_ = np.array([float(current.get(c, 0)) for c in cats])
    nb, nc = b.sum(), c_.sum()
    if nb <= 0 or nc <= 0:
        return {"psi": None, "js_distance": None, "level": "n/a", "new_categories": [], "vanished_categories": [], "movers": [], "note": "empty baseline or current"}
    psi = _psi(b, c_); js = _js(b, c_)
    level = "major" if psi >= 0.25 else "moderate" if psi >= 0.1 else "minor" if psi >= 0.02 else "stable"
    bs, cs = b / nb, c_ / nc
    movers = []
    for i, cat in enumerate(cats):
        d = (cs[i] - bs[i]) * 100
        # significance of a share move: two-proportion z
        pooled = (b[i] + c_[i]) / (nb + nc)
        se = math.sqrt(max(pooled * (1 - pooled) * (1 / nb + 1 / nc), 1e-12))
        z = (cs[i] - bs[i]) / se
        if abs(d) >= 0.5 and abs(z) >= 3:
            movers.append({"category": cat, "baseline_pct": round(bs[i] * 100, 2), "current_pct": round(cs[i] * 100, 2), "change_pts": round(d, 2), "z": round(z, 1)})
    movers.sort(key=lambda m: -abs(m["change_pts"]))
    new = [c for c in cats if baseline.get(c, 0) == 0 and current.get(c, 0) > 0]
    gone = [c for c in cats if baseline.get(c, 0) > 0 and current.get(c, 0) == 0]
    chi = None
    try:
        from scipy.stats import chi2_contingency
        table = np.array([b, c_])
        table = table[:, table.sum(axis=0) > 0]
        if table.shape[1] >= 2:
            chi = float(chi2_contingency(table)[1])
    except Exception:  # noqa: BLE001
        chi = None
    return {"psi": round(psi, 4), "js_distance": round(js, 4), "level": level, "flag": psi >= sens["psi"] or bool(new) or bool(gone),
            "new_categories": new[:top], "vanished_categories": gone[:top], "movers": movers[:top], "chi2_p": None if chi is None else round(chi, 4),
            "baseline_rows": int(nb), "current_rows": int(nc)}


def detect_categorical(periods: Sequence[Tuple[Any, Dict[str, float]]], sensitivity: str = "medium", baseline_periods: int = 4, name: str = "category") -> Dict[str, Any]:
    """periods: [(label, {category: count})] in order. Each period is compared with the pooled previous periods."""
    sens = SENSITIVITY.get(str(sensitivity).lower(), SENSITIVITY["medium"])
    out: Dict[str, Any] = {"name": name, "n": len(periods), "tier": tier_for(len(periods)), "psi": [], "anomalies": [], "assumptions": [], "cardinality": []}
    if len(periods) < 2:
        out["assumptions"].append("fewer than two periods: nothing to compare; the distribution itself is reported")
        return out
    for i, (label, dist) in enumerate(periods):
        out["cardinality"].append(len([c for c, v in dist.items() if v > 0]))
        if i == 0:
            out["psi"].append(None)
            continue
        pooled: Dict[str, float] = {}
        for _, d in periods[max(0, i - baseline_periods): i]:
            for c, v in d.items():
                pooled[c] = pooled.get(c, 0) + float(v)
        cmp = compare_distributions(pooled, dist, sensitivity)
        out["psi"].append(cmp["psi"])
        if cmp.get("flag"):
            sev = "high" if (cmp["psi"] or 0) >= 0.25 or cmp["new_categories"] else "medium"
            out["anomalies"].append({"index": i, "label": str(label), "psi": cmp["psi"], "js_distance": cmp["js_distance"], "level": cmp["level"], "severity": sev,
                                     "new_categories": cmp["new_categories"], "vanished_categories": cmp["vanished_categories"], "movers": cmp["movers"][:4],
                                     "methods": ["psi", "two_proportion_z"] + (["chi2"] if cmp.get("chi2_p") is not None else []), "calendar": calendar_notes(label)})
    card = detect_series([(p[0], c) for p, c in zip(periods, out["cardinality"])], kind="count", sensitivity=sensitivity, seasonality="none", name=f"{name} cardinality")
    out["cardinality_trend"] = card.get("trend")
    out["assumptions"].append(f"each period is compared with the pooled previous {baseline_periods}; PSI >= {sens['psi']} or a new/vanished category is a finding")
    return out


# --------------------------------------------------------------------------- cross-sectional (groups side by side)

def detect_cross_section(groups: Sequence[Tuple[Any, Any]], sensitivity: str = "medium", name: str = "value") -> Dict[str, Any]:
    """groups: [(group_label, value)] with no order (partitions, regions): outliers among peers by robust z / IQR."""
    res = detect_series(groups, kind="auto", sensitivity=sensitivity, seasonality="none", name=name)
    res["methods"] = [m for m in res["methods"] if not m.startswith(("ewma", "change", "cusum", "seasonal"))]
    res["change_points"] = []
    res["trend"] = None
    res["gaps"] = []
    for a in res["anomalies"]:
        a["calendar"] = []
    return res


# --------------------------------------------------------------------------- business hints

def business_hints(kind: str, column: Optional[str], finding: Dict[str, Any]) -> List[str]:
    """Plain-language leads the reasoning agent should check before calling something a defect."""
    hints: List[str] = []
    cal = finding.get("calendar") or []
    if cal:
        hints.append("calendar effect: " + ", ".join(cal) + " (expected for many daily loads)")
    col = (column or "").upper()
    direction = finding.get("direction")
    if kind == "volume":
        if direction == "low":
            hints += ["late or partial load (check the job-control / load log for that period)", "upstream feed missing or filtered", "window boundary (first/last period only partly covered)"]
        else:
            hints += ["duplicate or re-run load for that period", "backfill or history load", "new source or product added"]
    elif kind == "null_rate":
        hints += [f"{column}: lookup or join failing (unresolved keys)" if col.endswith("_KEY") or col.endswith("_ID") else f"{column}: source stopped sending the attribute or the mapping rule changed"]
        if col.endswith(("_DT", "_DATE", "_TS")):
            hints.append("date not yet known at load time (pending status) vs truly missing")
    elif kind == "zero_rate":
        hints += [f"{column}: default substitution for NULL (0 instead of missing)" if direction == "high" else f"{column}: measure became populated for rows that used to be 0", "a product/device class removed from the count rule"]
    elif kind == "sentinel_rate":
        hints += [f"{column}: unknown/-1/-2 keys rising -> dimension not refreshed before the fact load, or new codes not in the dimension"]
    elif kind == "distinct":
        hints += ["new codes/values appeared (mapping needs a rule?)" if direction == "high" else "values collapsed (source truncation, default replacing real values)"]
    elif kind == "category":
        if finding.get("new_categories"):
            hints.append("new category values: " + ", ".join(map(str, finding["new_categories"][:4])) + " -- is a mapping/lookup rule missing?")
        if finding.get("vanished_categories"):
            hints.append("categories vanished: " + ", ".join(map(str, finding["vanished_categories"][:4])) + " -- discontinued, or filtered out by a change?")
        hints.append("share shift: upstream mix change (business) vs load defect (one source missing)")
    elif kind == "metric":
        hints += [f"{column}: unit or scale change (cents vs dollars, counts vs amounts)", "outliers from a few extreme rows (check max/min for that period)"]
    elif kind == "change_point":
        hints += ["release / CR go-live on that date?", "source system migration or rule change", "new partition / history reload"]
    return hints[:5]
