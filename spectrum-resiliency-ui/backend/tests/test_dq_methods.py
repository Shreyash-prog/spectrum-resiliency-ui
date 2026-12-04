"""DQ trend detection methods (dq-trend-methods-v1) and load colour semantics."""
import random
from datetime import date, datetime, timedelta

import pytest

from app.services import dq_trending as dqt
from app.services import target_load_trending as tlt

START = date(2026, 1, 5)          # a Monday


def pts(values, start=START, totals=None):
    out = []
    for i, v in enumerate(values):
        p = {"day": (start + timedelta(days=i)).isoformat(), "errors": v}
        if totals is not None:
            p["total"] = totals[i]
        out.append(p)
    return out


def split(values, n_hist):
    """(window, history) from one continuous list of values."""
    allp = pts(values)
    return allp[n_hist:], allp[:n_hist]


def noisy(n, base=100, spread=5, seed=1):
    r = random.Random(seed)
    return [base + r.randint(-spread, spread) for _ in range(n)]


def flags(analysis):
    return {p["day"]: p for p in analysis["points"] if p["flag"]}


def day(i):
    return (START + timedelta(days=i)).isoformat()


# ----------------------------------------------------------------- catalogue / validation

def test_catalogue_has_all_methods_with_help():
    ids = [m["id"] for m in dqt.list_trend_methods()]
    assert ids == ["robust_z", "rolling_sigma", "iqr", "ewma", "seasonal", "pct_change", "spc"]
    assert dqt.DEFAULT_METHOD == "robust_z"
    for m in dqt.list_trend_methods():
        assert m["label"] and m["summary"] and m["how_to_read"]


@pytest.mark.parametrize("kwargs", [
    {"method": "bogus"}, {"metric": "rows"}, {"compare": "yesterday"},
    {"k": 0.1}, {"baseline_days": 3}, {"pct": 0}, {"lam": 2},
])
def test_bad_params_raise_value_error(kwargs):
    with pytest.raises(ValueError):
        dqt.validate_trend_params(**kwargs)


def test_defaults_per_method():
    assert dqt.validate_trend_params()["method"] == "robust_z"
    assert dqt.validate_trend_params()["k"] == 3.5
    assert dqt.validate_trend_params("rolling_sigma")["k"] == 3.0
    assert dqt.validate_trend_params("iqr")["k"] == 1.5
    assert dqt.validate_trend_params(baseline_days=None)["baseline_days"] == 28


# ----------------------------------------------------------------- robust z

def test_robust_z_flags_spike_with_reason_and_band():
    vals = noisy(40)
    vals[35] = 500
    window, hist = split(vals, 28)
    a = dqt.analyze_trend(window, hist)            # default method
    f = flags(a)
    assert list(f) == [day(35)]
    p = f[day(35)]
    assert p["flag"] == "rise" and p["severity"] == "high"
    assert p["lower"] < p["expected"] < p["upper"] < 500
    assert "robust z" in p["reason"] and "above the upper band" in p["reason"]
    assert "× the 28-day median" in p["reason"]
    assert a["summary"]["rises"] == 1 and a["summary"]["falls"] == 0
    assert a["summary"]["strongest"]["day"] == day(35)


def test_robust_z_resists_outliers_that_mask_rolling_sigma():
    vals = noisy(40)
    vals[20] = 5000               # huge spike inside everyone's baseline
    vals[30] = 180                # a clear but moderate rise later on
    window, hist = split(vals, 28)
    robust = flags(dqt.analyze_trend(window, hist, method="robust_z"))
    rolling = flags(dqt.analyze_trend(window, hist, method="rolling_sigma", k=3))
    assert day(30) in robust and robust[day(30)]["flag"] == "rise"
    assert day(30) not in rolling            # σ inflated by the 5000 spike


def test_robust_z_flags_fall():
    vals = noisy(40, base=200, spread=10)
    vals[36] = 20
    window, hist = split(vals, 28)
    f = flags(dqt.analyze_trend(window, hist, method="robust_z"))
    assert f[day(36)]["flag"] == "fall"
    assert "below the lower band" in f[day(36)]["reason"]


# ----------------------------------------------------------------- rolling σ

def test_rolling_sigma_k2_is_more_sensitive_than_k3():
    vals = noisy(60, spread=10, seed=7)
    vals[45] = 117               # between the k=2 and k=3 bands
    window, hist = split(vals, 28)
    k2 = flags(dqt.analyze_trend(window, hist, method="rolling_sigma", k=2))
    k3 = flags(dqt.analyze_trend(window, hist, method="rolling_sigma", k=3))
    assert set(k3) <= set(k2) and len(k2) > len(k3)
    assert day(45) in k2
    p = next(iter(k2.values()))
    assert "z =" in p["reason"]


def test_not_enough_history_is_explained_not_flagged():
    window = pts([100, 100, 900])
    a = dqt.analyze_trend(window, [], method="rolling_sigma")
    assert all(p["flag"] is None for p in a["points"])
    assert "Not enough history" in a["points"][-1]["reason"]
    assert a["summary"]["scored_days"] == 0


# ----------------------------------------------------------------- IQR

def test_iqr_fences_and_severity():
    hist_vals = [100, 102, 98, 101, 99, 103, 97, 100, 104, 96]   # Q1 98.25, Q3 101.75
    window_vals = [130, 300]
    window, hist = split(hist_vals + window_vals, len(hist_vals))
    a = dqt.analyze_trend(window, hist, method="iqr", baseline_days=10)
    p1, p2 = a["points"]
    q1 = dqt._quantile(hist_vals, 0.25)
    q3 = dqt._quantile(hist_vals, 0.75)
    assert p1["upper"] == pytest.approx(q3 + 1.5 * (q3 - q1), abs=1e-3)
    assert p1["flag"] == "rise" and p1["severity"] == "high"     # > Q3 + 3 IQR
    assert p2["flag"] == "rise" and "IQR distance" in p2["reason"]


# ----------------------------------------------------------------- EWMA

def test_ewma_catches_small_sustained_shift_not_single_blip():
    base = noisy(28, spread=4, seed=3)
    blip = noisy(10, spread=4, seed=4)
    blip[2] = 112                                  # one modest blip
    shift = [v + 12 for v in noisy(12, spread=4, seed=5)]   # lasting +12%
    window, hist = split(base + blip + shift, 28)
    a = dqt.analyze_trend(window, hist, method="ewma", lam=0.2)
    f = flags(a)
    assert day(28 + 2) not in f
    assert any(d >= day(38) and p["flag"] == "rise" for d, p in f.items())
    assert a["has_stat_line"] is True
    assert all(p["stat"] is not None for p in a["points"])
    assert "EWMA" in next(iter(f.values()))["reason"]
    assert a["basis"].startswith("limits set from the 28 days before")


def test_ewma_caps_extreme_spike():
    vals = noisy(28 + 20, spread=4, seed=8)
    vals[30] = 100_000
    window, hist = split(vals, 28)
    f = flags(dqt.analyze_trend(window, hist, method="ewma"))
    assert len(f) <= 5                           # does not stay flagged for weeks


# ----------------------------------------------------------------- day-of-week

def weekly(n, weekday=100, weekend=40, seed=2):
    r = random.Random(seed)
    out = []
    for i in range(n):
        wd = (START + timedelta(days=i)).weekday()
        out.append((weekend if wd >= 5 else weekday) + r.randint(-3, 3))
    return out


def test_seasonal_ignores_normal_weekends_but_flags_odd_monday():
    vals = weekly(56)
    vals[49] = 220                                 # day 49 is a Monday
    window, hist = split(vals, 28)
    seasonal = dqt.analyze_trend(window, hist, method="seasonal")
    f = flags(seasonal)
    assert list(f) == [day(49)]
    assert f[day(49)]["flag"] == "rise" and "Monday" in f[day(49)]["reason"]
    robust = flags(dqt.analyze_trend(window, hist, method="robust_z", k=2.5))
    weekend_days = [d for d in robust if datetime.strptime(d, "%Y-%m-%d").weekday() >= 5]
    assert weekend_days                            # a non-seasonal method trips on weekends


# ----------------------------------------------------------------- percent change

def test_pct_change_vs_previous_day():
    window = pts([100, 250, 100, 40, 2, 5])
    a = dqt.analyze_trend(window, [], method="pct_change", compare="previous", pct=50)
    p = {x["day"]: x for x in a["points"]}
    assert p[day(1)]["flag"] == "rise" and p[day(1)]["severity"] == "high"   # +150%
    assert p[day(1)]["score"] == 150.0
    assert p[day(3)]["flag"] == "fall"                                       # -60%
    assert p[day(5)]["flag"] is None and "ignored as noise" in p[day(5)]["reason"]  # 2 -> 5
    assert "previous day" in p[day(1)]["reason"]


def test_pct_change_vs_baseline():
    vals = noisy(35)
    vals[33] = 160
    window, hist = split(vals, 28)
    f = flags(dqt.analyze_trend(window, hist, method="pct_change", compare="baseline", pct=50))
    assert list(f) == [day(33)]
    assert "28-day median" in f[day(33)]["reason"]


# ----------------------------------------------------------------- SPC rules

def test_spc_rule1_beyond_3_sigma():
    vals = noisy(40, seed=11)
    vals[34] = 160
    window, hist = split(vals, 28)
    f = flags(dqt.analyze_trend(window, hist, method="spc"))
    assert f[day(34)]["rule"].startswith("Rule 1") and f[day(34)]["severity"] == "high"
    a = dqt.analyze_trend(window, hist, method="spc")
    assert a["control"]["center"] and a["control"]["sigma"] and a["control"]["lines"]


def test_spc_rule4_eight_in_a_row_one_side():
    hist_vals = [100, 104, 96, 103, 97, 102, 98, 101, 99, 100] * 3
    window_vals = [101, 102, 101, 102, 101, 102, 101, 102, 101]   # all just above centre
    window, hist = split(hist_vals + window_vals, len(hist_vals))
    f = flags(dqt.analyze_trend(window, hist, method="spc"))
    last = window[-1]["day"]
    assert last in f and f[last]["flag"] == "rise"
    assert any(r.startswith("Rule 4") for r in f[last]["rules"])
    assert window[6]["day"] not in f              # only 7 in a row so far


def test_spc_trend_rule_six_falling():
    hist_vals = [100, 104, 96, 103, 97, 102, 98, 101, 99, 100] * 3
    window_vals = [103, 102, 101, 100, 99, 98]
    window, hist = split(hist_vals + window_vals, len(hist_vals))
    f = flags(dqt.analyze_trend(window, hist, method="spc"))
    last = window[-1]["day"]
    assert f[last]["flag"] == "fall"
    assert "6 points in a row steadily falling" in f[last]["reason"]


# ----------------------------------------------------------------- metric / summary / merge

def test_err_pct_metric_uses_totals():
    vals = [10] * 35
    vals[33] = 60
    window_p = pts(vals[28:], start=START + timedelta(days=28), totals=[1000] * 7)
    hist = pts(vals[:28], totals=[1000] * 28)
    a = dqt.analyze_trend(window_p, hist, metric="err_pct")
    f = flags(a)
    assert list(f) == [day(33)]
    assert f[day(33)]["value"] == pytest.approx(6.0)
    assert "Reject rate 6.00%" in f[day(33)]["reason"]
    assert a["metric_label"] == "reject rate (%)"


def test_summary_counts_and_advice():
    vals = noisy(40, base=200, spread=6)
    vals[30] = 900
    vals[39] = 0
    window, hist = split(vals, 28)
    a = dqt.analyze_trend(window, hist, method="seasonal")
    s = a["summary"]
    assert s["rises"] >= 1 and s["falls"] >= 1
    assert s["latest"]["day"] == day(39) and s["latest"]["flag"] == "fall"
    assert "rise" in s["headline"] and "fall" in s["headline"]
    assert s["what_to_do"] and all(isinstance(t, str) for t in s["what_to_do"])
    assert any("Falls are usually good news" in t for t in s["what_to_do"])
    assert s["reasoning"][0].startswith("Strongest finding")
    assert a["polarity"] == "higher_is_worse"


def test_merge_analysis_into_series_is_additive():
    window, hist = split(noisy(35), 28)
    series = [dict(p, is_outlier=False) for p in window]
    a = dqt.analyze_trend(series, hist)
    dqt.merge_analysis_into_series(series, a)
    for s in series:
        assert {"expected", "lower", "upper", "flag", "severity", "reason", "is_outlier"} <= set(s)


# ----------------------------------------------------------------- service wiring (no Oracle)

def test_build_trend_series_fetches_history_with_binds(monkeypatch):
    calls = []

    def fake_run(sql, params=None, connection=None):
        calls.append((" ".join(sql.split()), dict(params or {})))
        s = " ".join(sql.split())
        if "FROM ALL_TAB_COLUMNS" in s:
            return ["C", "T"], [("LOAD_DT", "DATE"), ("ERROR_CODE", "VARCHAR2")]
        if "FROM ALL_TABLES" in s:
            return ["X"], []
        if "AS day" in s:
            return ["DAY", "ERRORS"], []
        return [], []

    dqt._COLS_CACHE.clear()
    monkeypatch.setattr(dqt, "_run", fake_run)
    monkeypatch.setattr(dqt, "_lookup_config_by_err_table", lambda *a, **k: None)
    out = dqt.build_trend_series("CHARTER", "ERR_ACCOUNT", days=7, error_code="X1",
                                 method="spc", baseline_days=14)
    hist = [c for c in calls if ":h_start" in c[0]]
    assert hist and hist[0][1]["group_val"] == "X1"
    assert out["analysis"]["method"] == "spc" and out["analysis"]["history_days"] == 14
    assert len(out["series"]) == 7 and "flag" in out["series"][0]
    with pytest.raises(ValueError):
        dqt.build_trend_series("CHARTER", "ERR_ACCOUNT", method="nope")


# ----------------------------------------------------------------- demo: every method finds something

@pytest.fixture
def demo_today(monkeypatch):
    monkeypatch.setenv("COX_EH_DEMO", "1")
    monkeypatch.setenv("COX_EH_DEMO_TODAY", "2026-10-23")


@pytest.mark.parametrize("method", [m["id"] for m in dqt.TREND_METHODS])
def test_demo_every_method_flags_rises_and_falls(demo_today, method):
    from app.demo import analytics as demo
    rises = falls = 0
    for fq in demo._ERR_TABLES:
        s, t = fq.split(".")
        a = demo.dq_series(s, t, days=30, method=method)["analysis"]
        assert a["method"] == method
        rises += a["summary"]["rises"]
        falls += a["summary"]["falls"]
    assert rises >= 1 and falls >= 1


def test_demo_series_keeps_legacy_fields(demo_today):
    from app.demo import analytics as demo
    out = demo.dq_series("CHARTER", "ERR_LABOR_SNAPSHOT_INT", days=30)
    assert out["stats"]["outlier_days"] >= 1
    assert out["analysis"]["method"] == "robust_z"
    assert out["analysis"]["history_days"] == 28


def test_demo_endpoints_methods_and_bad_method(demo_today):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app import auth
    from app.routers import dq_trending
    app = FastAPI()
    app.include_router(dq_trending.router, prefix="/api/v1")
    app.dependency_overrides[auth.current_user] = lambda: {"email": "x@cox.com", "role": "EDITOR"}
    c = TestClient(app)
    r = c.get("/api/v1/dq-trending/methods")
    assert r.status_code == 200 and len(r.json()["items"]) == 7
    r = c.get("/api/v1/dq-trending/series?schema=CHARTER&table=ERR_ACCOUNT&method=iqr&k=3")
    assert r.status_code == 200 and r.json()["analysis"]["params"]["k"] == 3
    r = c.get("/api/v1/dq-trending/series?schema=CHARTER&table=ERR_ACCOUNT&method=nope")
    assert r.status_code == 400


# ----------------------------------------------------------------- load trending colour semantics

def test_load_points_carry_direction():
    win = tlt.resolve_window("daily", 20, now=datetime(2026, 10, 23, 10, 0))
    by = {}
    for i, lbl in enumerate(tlt.bucket_labels(win["start_dt"], win["end_dt"], "day")):
        by[lbl] = 1000 + (i % 3) * 10
    labels = sorted(by)
    by[labels[-3]] = 4000          # spike
    by[labels[-2]] = 100           # drop (latest complete)
    out = tlt.assemble_load_trend("S", "T", "D", win, by)
    pts_by = {p["day"]: p for p in out["series"]}
    assert pts_by[labels[-3]]["direction"] == "up"
    assert pts_by[labels[-2]]["direction"] == "down"
    assert pts_by[labels[-1]]["direction"] is None          # partial, not scored
    for p in out["series"]:
        if p["status"] == "healthy":
            assert p["direction"] is None
    assert "drop" in out["colour_semantics"] and "spike" in out["colour_semantics"]
    off = tlt.assemble_load_trend("S", "T", "D", win, by, with_baseline=False)
    assert all("direction" in p for p in off["series"])
