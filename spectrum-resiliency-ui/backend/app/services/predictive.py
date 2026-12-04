"""Forecaster (verity-v1): predictions computed in Python, never by Claude.

  volume_forecast   Holt-Winters (statsmodels; additive damped trend, weekly
                    seasonality when there are 3+ weeks) with 80/95 % bands,
                    a 7-day hold-out backtest (MAPE), and unusual days flagged
                    only when two independent detectors agree: robust z-score
                    of the residual (MAD) and an IsolationForest (scikit-learn).
  column_drift      null / negative / zero share per column per day; Theil-Sen
                    slope (scipy, robust to outliers) and the day it is projected
                    to cross its threshold.
  outlook           one score and plain sentences built from those numbers.

Charts are drawn with matplotlib (SVG for HTML, PNG for PDF / PowerPoint).
"""
from __future__ import annotations

import io
import math
import warnings
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

import numpy as np

PALETTE = {"ink": "#0F172A", "muted": "#64748B", "grid": "#E2E8F0", "actual": "#0B66C3", "fit": "#7C3AED",
           "band80": "#38BDF8", "band95": "#BAE6FD", "bad": "#DC2626", "warn": "#D97706", "ok": "#059669",
           "series": ["#0B66C3", "#DB2777", "#059669", "#D97706", "#7C3AED", "#0891B2", "#DC2626", "#65A30D"]}


def _days(series: List[Dict[str, Any]]):
    pts = [(str(p.get("day"))[:10], p.get("count")) for p in series if p.get("day") and not p.get("partial")]
    pts = [(d, float(v)) for d, v in pts if v is not None]
    return [d for d, _ in pts], np.array([v for _, v in pts], dtype=float)


def _fit(y: np.ndarray):
    """Returns (fitted, forecast_fn, model_name)."""
    from statsmodels.tsa.holtwinters import ExponentialSmoothing
    n = len(y)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        if n >= 21:
            m = ExponentialSmoothing(y, trend="add", damped_trend=True, seasonal="add", seasonal_periods=7,
                                     initialization_method="estimated").fit(optimized=True)
            return m.fittedvalues, m.forecast, "Holt-Winters (damped trend + weekly season)"
        if n >= 6:
            m = ExponentialSmoothing(y, trend="add", damped_trend=True, initialization_method="estimated").fit(optimized=True)
            return m.fittedvalues, m.forecast, "Holt (damped trend)"
    mean = float(np.mean(y)) if n else 0.0
    return np.full(n, mean), (lambda h: np.full(h, mean)), "average (too few days for a model)"


def volume_forecast(series: List[Dict[str, Any]], horizon: int = 14) -> Dict[str, Any]:
    days, y = _days(series)
    n = len(y)
    if n < 3:
        return {"ok": False, "reason": f"Only {n} complete day(s) of data - at least 3 are needed."}
    fitted, fc, model = _fit(y)
    resid = y - fitted
    # robust spread (MAD): unusual days must not blow up the forecast range
    r_med = float(np.median(resid))
    sigma = 1.4826 * float(np.median(np.abs(resid - r_med))) or float(np.std(resid)) or 1.0
    steps = np.arange(1, horizon + 1)
    yhat = np.maximum(0, fc(horizon))
    widen = np.sqrt(1 + 0.15 * (steps - 1))
    last = date.fromisoformat(days[-1])
    forecast = [{"day": (last + timedelta(days=int(h))).isoformat(), "yhat": round(float(v), 1),
                 "lo80": round(max(0.0, float(v - 1.2816 * sigma * w)), 1), "hi80": round(float(v + 1.2816 * sigma * w), 1),
                 "lo95": round(max(0.0, float(v - 1.96 * sigma * w)), 1), "hi95": round(float(v + 1.96 * sigma * w), 1)}
                for h, v, w in zip(steps, yhat, widen)]
    # backtest: fit on all but the last 7 days, forecast them
    mape = None
    if n >= 21:
        try:
            _, fc_bt, _ = _fit(y[:-7])
            pred = np.maximum(0, fc_bt(7))
            actual = y[-7:]
            mask = actual > 0
            mape = round(float(np.mean(np.abs((actual[mask] - pred[mask]) / actual[mask])) * 100), 1) if mask.any() else None
        except Exception:                                         # noqa: BLE001
            mape = None
    # unusual days: both detectors must agree
    med = float(np.median(resid))
    mad = float(np.median(np.abs(resid - med))) or 1e-9
    rz = 0.6745 * (resid - med) / mad
    iso_flag = np.zeros(n, dtype=bool)
    iso_score = np.zeros(n)
    if n >= 10:
        from sklearn.ensemble import IsolationForest
        dow = np.array([date.fromisoformat(d).weekday() for d in days])
        X = np.column_stack([y / (np.median(y) or 1), resid / (sigma or 1), np.sin(2 * math.pi * dow / 7), np.cos(2 * math.pi * dow / 7)])
        iso = IsolationForest(n_estimators=200, contamination="auto", random_state=7).fit(X)
        iso_flag = iso.predict(X) == -1
        iso_score = -iso.score_samples(X)
    history = []
    anomalies = []
    for i, d in enumerate(days):
        flag = bool(abs(rz[i]) > 3.5 and (iso_flag[i] or n < 10))
        history.append({"day": d, "value": float(y[i]), "fitted": round(float(fitted[i]), 1), "robust_z": round(float(rz[i]), 2),
                        "iso": round(float(iso_score[i]), 3), "anomaly": flag})
        if flag:
            anomalies.append({"day": d, "value": float(y[i]), "expected": round(float(fitted[i])), "direction": "drop" if resid[i] < 0 else "spike",
                              "z": round(float(rz[i]), 1)})
    weekly = yhat[:7].mean() if horizon >= 7 else yhat.mean()
    # like for like: the last 7 actual days (unusual days replaced by the model) vs the next 7
    clean = [h["fitted"] if h["anomaly"] else h["value"] for h in history[-7:]]
    recent = float(np.mean(clean)) if n >= 7 else None
    trend_pct = round(float((weekly - recent) / (recent or 1) * 100), 1) if recent else None
    return {"ok": True, "model": model, "days": n, "horizon": horizon, "history": history, "forecast": forecast,
            "mape": mape, "sigma": round(sigma, 1), "anomalies": anomalies,
            "next_day": forecast[0], "trend_pct_next_week": trend_pct,
            "seasonal": "season" in model}


def column_drift(rows: List[Dict[str, Any]], columns: List[Dict[str, Any]], horizon: int = 14) -> List[Dict[str, Any]]:
    from scipy.stats import theilslopes
    out = []
    loaded = [r for r in rows if r.get("__rows")]
    if len(loaded) < 5:
        return out
    x = np.arange(len(loaded), dtype=float)
    for c in columns:
        name = c.get("name") or c.get("column_name")
        for metric, ok in (("nulls", True), ("negs", c.get("supports_neg")), ("zeros", c.get("supports_zero"))):
            if not ok:
                continue
            vals = [r.get(f"{name}_{metric}") for r in loaded]
            if any(v is None for v in vals):
                continue
            pct = np.array([float(v) / float(r["__rows"]) * 100.0 for v, r in zip(vals, loaded)])
            if pct.max() == 0:
                continue
            slope, intercept, lo, hi = theilslopes(pct, x)
            current = float(np.median(pct[-7:]))          # last 7 days, not one noisy day
            base = float(np.median(pct))
            threshold = max(1.0, round(base * 2, 2)) if metric == "nulls" else max(0.5, round(base * 2, 2))
            projected = max(0.0, intercept + slope * (len(x) - 1 + horizon))
            days_to = None
            if slope > 1e-6 and current < threshold:
                days_to = int(math.ceil((threshold - (intercept + slope * (len(x) - 1))) / slope))
                if days_to > 90:                                   # too far out to be a forecast
                    days_to = None
            risk = "high" if (current >= threshold or (days_to is not None and days_to <= 7)) else "medium" if (days_to is not None and days_to <= 30) or slope > 0.02 else "low"
            out.append({"column": name, "metric": metric, "current_pct": round(current, 3), "median_pct": round(base, 3),
                        "slope_pct_per_day": round(float(slope), 4), "slope_ci": [round(float(lo), 4), round(float(hi), 4)],
                        "projected_pct": round(float(projected), 3), "threshold_pct": threshold, "days_to_threshold": days_to,
                        "risk": risk, "series": [{"day": str(r["day"])[:10], "pct": round(float(p), 3)} for r, p in zip(loaded, pct)]})
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(out, key=lambda d: (order[d["risk"]], -(d["slope_pct_per_day"])))


def outlook(vol: Dict[str, Any], drift: List[Dict[str, Any]], entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    """A 0-100 health outlook and sentences that quote only computed numbers."""
    score = 100.0
    lines: List[str] = []
    fails = [e for e in entries if e.get("status") == "fail"]
    crit = [e for e in fails if e.get("severity") in ("critical", "high")]
    score -= 12 * len(crit) + 5 * (len(fails) - len(crit))
    if fails:
        lines.append(f"{len(fails)} of {len(entries)} tests failed today ({len(crit)} critical or high).")
    if vol.get("ok"):
        nd = vol["next_day"]
        lines.append(f"Tomorrow ({nd['day']}) is expected to load about {nd['yhat']:,.0f} rows "
                     f"(80% range {nd['lo80']:,.0f} to {nd['hi80']:,.0f}), using {vol['model']} on {vol['days']} days"
                     + (f"; it was off by {vol['mape']}% on average over the last 7 days." if vol.get("mape") is not None else "."))
        if vol.get("trend_pct_next_week") is not None and abs(vol["trend_pct_next_week"]) >= 5:
            lines.append(f"Next week's volume is projected {vol['trend_pct_next_week']:+.1f}% against the last 7 days.")
        if vol["anomalies"]:
            score -= 4 * len(vol["anomalies"])
            a = vol["anomalies"][-1]
            lines.append(f"{len(vol['anomalies'])} unusual day(s) in the history; the latest is {a['day']} "
                         f"({a['value']:,.0f} rows vs about {a['expected']:,} expected, a {a['direction']}).")
    high = [d for d in drift if d["risk"] == "high"]
    med = [d for d in drift if d["risk"] == "medium"]
    score -= 8 * len(high) + 3 * len(med)
    for d in high[:3]:
        label = {"nulls": "NULL", "negs": "negative", "zeros": "zero"}[d["metric"]]
        when = "already above" if d["days_to_threshold"] is None else f"projected to cross in about {d['days_to_threshold']} day(s)"
        lines.append(f"{d['column']} {label} share is {d['current_pct']}% and rising {d['slope_pct_per_day']:+.3f} pts/day - {when} its {d['threshold_pct']}% threshold.")
    score = max(0.0, min(100.0, score))
    band = "healthy" if score >= 80 else "watch" if score >= 55 else "at risk"
    return {"score": round(score), "band": band, "lines": lines}


# ------------------------------------------------------------------ charts
def _plt():
    import os
    if not os.environ.get("MPLCONFIGDIR"):                     # font cache inside the install, not $HOME
        from .field_registry import state_dir
        d = state_dir() / "matplotlib"
        d.mkdir(parents=True, exist_ok=True)
        os.environ["MPLCONFIGDIR"] = str(d)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9, "axes.edgecolor": PALETTE["grid"], "axes.labelcolor": PALETTE["muted"],
                         "xtick.color": PALETTE["muted"], "ytick.color": PALETTE["muted"], "axes.spines.top": False, "axes.spines.right": False})
    return plt


def _save(fig, fmt: str) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format=fmt, dpi=160 if fmt == "png" else None, bbox_inches="tight", transparent=False, facecolor="white")
    import matplotlib.pyplot as plt
    plt.close(fig)
    return buf.getvalue()


def chart_volume(vol: Dict[str, Any], fmt: str = "svg") -> Optional[bytes]:
    if not vol.get("ok"):
        return None
    plt = _plt()
    from datetime import datetime as _dt
    h = vol["history"]
    f = vol["forecast"]
    hx = [_dt.fromisoformat(p["day"]) for p in h]
    fx = [_dt.fromisoformat(p["day"]) for p in f]
    fig, ax = plt.subplots(figsize=(9, 3.4))
    ax.fill_between(fx, [p["lo95"] for p in f], [p["hi95"] for p in f], color=PALETTE["band95"], alpha=.7, lw=0, label="95% range")
    ax.fill_between(fx, [p["lo80"] for p in f], [p["hi80"] for p in f], color=PALETTE["band80"], alpha=.55, lw=0, label="80% range")
    ax.plot(hx, [p["value"] for p in h], color=PALETTE["actual"], lw=1.8, label="rows loaded")
    ax.plot(hx, [p["fitted"] for p in h], color=PALETTE["fit"], lw=1, ls="--", alpha=.8, label="model")
    ax.plot(fx, [p["yhat"] for p in f], color=PALETTE["fit"], lw=2, label="forecast")
    an = [p for p in h if p["anomaly"]]
    if an:
        ax.scatter([_dt.fromisoformat(p["day"]) for p in an], [p["value"] for p in an], s=46, color=PALETTE["bad"], zorder=5, label="unusual day")
    ax.axvline(hx[-1], color=PALETTE["muted"], lw=.8, ls=":")
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v / 1e6:.1f}M" if v >= 1e6 else f"{v / 1e3:.0f}k" if v >= 1e3 else f"{v:.0f}"))
    ax.grid(axis="y", color=PALETTE["grid"], lw=.8)
    ax.legend(ncol=6, frameon=False, fontsize=7.5, loc="upper left", bbox_to_anchor=(0, 1.16))
    fig.autofmt_xdate()
    return _save(fig, fmt)


def chart_drift(drift: List[Dict[str, Any]], fmt: str = "svg", top: int = 6) -> Optional[bytes]:
    items = drift[:top]
    if not items:
        return None
    plt = _plt()
    from datetime import datetime as _dt
    cols = min(3, len(items))
    rows = int(math.ceil(len(items) / cols))
    fig, axes = plt.subplots(rows, cols, figsize=(3.2 * cols, 2.2 * rows), squeeze=False)
    for k, d in enumerate(items):
        ax = axes[k // cols][k % cols]
        xs = [_dt.fromisoformat(p["day"]) for p in d["series"]]
        color = {"high": PALETTE["bad"], "medium": PALETTE["warn"], "low": PALETTE["ok"]}[d["risk"]]
        ax.plot(xs, [p["pct"] for p in d["series"]], color=color, lw=1.6)
        ax.axhline(d["threshold_pct"], color=PALETTE["muted"], lw=.8, ls="--")
        ax.set_title(f"{d['column']} {d['metric']} %", fontsize=8.5, color=PALETTE["ink"], loc="left")
        ax.tick_params(labelsize=6.5)
        ax.grid(axis="y", color=PALETTE["grid"], lw=.6)
        for lab in ax.get_xticklabels():
            lab.set_rotation(30)
    for k in range(len(items), rows * cols):
        axes[k // cols][k % cols].axis("off")
    fig.tight_layout()
    return _save(fig, fmt)


def chart_outcomes(entries: List[Dict[str, Any]], fmt: str = "svg") -> Optional[bytes]:
    if not entries:
        return None
    plt = _plt()
    counts = {k: sum(1 for e in entries if e.get("status") == k) for k in ("pass", "fail", "error")}
    sev = ["critical", "high", "medium", "low"]
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(8, 2.8), gridspec_kw={"width_ratios": [1, 1.6]})
    vals = [counts["pass"], counts["fail"], counts["error"]]
    a1.pie([v or 0.0001 for v in vals], colors=[PALETTE["ok"], PALETTE["bad"], PALETTE["warn"]], startangle=90, counterclock=False,
           wedgeprops={"width": .38, "edgecolor": "white"})
    a1.text(0, 0, f"{counts['pass']}/{len(entries)}\npassed", ha="center", va="center", fontsize=10, color=PALETTE["ink"], weight="bold")
    passed = [sum(1 for e in entries if e.get("severity") == s and e.get("status") == "pass") for s in sev]
    failed = [sum(1 for e in entries if e.get("severity") == s and e.get("status") == "fail") for s in sev]
    errd = [sum(1 for e in entries if e.get("severity") == s and e.get("status") == "error") for s in sev]
    a2.barh(sev, passed, color=PALETTE["ok"], label="passed")
    a2.barh(sev, failed, left=passed, color=PALETTE["bad"], label="failed")
    a2.barh(sev, errd, left=[p + f for p, f in zip(passed, failed)], color=PALETTE["warn"], label="could not run")
    a2.invert_yaxis()
    a2.legend(frameon=False, fontsize=7.5, ncol=3, loc="lower right", bbox_to_anchor=(1, 1))
    a2.grid(axis="x", color=PALETTE["grid"], lw=.6)
    fig.tight_layout()
    return _save(fig, fmt)
