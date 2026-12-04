"""The exploration / trending / anomaly engine: statistics on synthetic series, and the Oracle-side profiler run
end-to-end against a DuckDB stand-in (the generated Oracle SQL passes the guard, is transpiled and executed)."""
import datetime as dt
import json
import re
import time

import duckdb
import numpy as np
import pytest
import sqlglot

from daa import anomaly, datasets, db, filegen, profiler, sql_guard, tools
from conftest import make_config
from test_engine import env  # noqa: F401


# --------------------------------------------------------------------------- statistics --
def _daily(n=120, seed=3, drop_at=40, spike_at=77, shift_at=95):
    rng = np.random.default_rng(seed)
    start = dt.date(2026, 6, 1)
    labels, vals = [], []
    for i in range(n):
        d = start + dt.timedelta(days=i)
        v = (10000 + 15 * i) * (0.35 if d.weekday() >= 5 else 1.0) + rng.normal(0, 250)
        if i == drop_at:
            v *= 0.2
        if i == spike_at:
            v *= 2.4
        if shift_at is not None and i >= shift_at:
            v *= 1.3
        labels.append(d.isoformat()); vals.append(max(0, int(v)))
    return labels, vals


def test_series_tiers_and_methods():
    labels, vals = _daily()
    r = anomaly.detect_series(list(zip(labels, vals)), kind="count")
    assert r["tier"] == "rich" and r["seasonality"]["period"] == 7 and r["seasonality"]["strength"] > 0.5
    assert "seasonal_naive(period=7)" in r["methods"] and "ratio_to_median" not in r["methods"]       # seasonal series: residual voters only
    top = {a["label"]: a for a in r["anomalies"]}
    assert top["2026-07-11"]["severity"] == "critical" and top["2026-07-11"]["direction"] == "low" and "weekend" in top["2026-07-11"]["calendar"]
    assert top["2026-08-17"]["severity"] == "critical" and top["2026-08-17"]["deviation_pct"] > 100 and len(top["2026-08-17"]["methods"]) >= 3
    assert not any(a["label"] in ("2026-06-06", "2026-06-07", "2026-06-13") for a in r["anomalies"])      # ordinary weekends are not anomalies
    cps = [c for c in r["change_points"] if c["method"] == "binary_segmentation"]
    assert cps and "2026-09-04" <= cps[0]["label"] <= "2026-09-08" and cps[0]["change_pct"] > 25
    assert r["trend"]["direction"] == "rising" and r["trend"]["p_value"] < 0.05
    assert len(r["band"]["expected"]) == len(labels) and r["anomalies"][0]["calendar"] is not None
    # a holiday is annotated
    assert any("Labor Day" in n for a in r["anomalies"] for n in a["calendar"]) or anomaly.calendar_notes("2026-09-07") == ["US holiday: Labor Day"]
    # small tier: robust z + IQR, one dip
    rng = np.random.default_rng(1)
    v2 = [1000 + int(rng.normal(0, 20)) for _ in range(20)]; v2[12] = 500
    r2 = anomaly.detect_series([(f"w{i}", v) for i, v in enumerate(v2)], kind="count")
    assert r2["tier"] == "small" and [a["label"] for a in r2["anomalies"]] == ["w12"] and r2["seasonality"] is None and r2["trend"]["direction"] == "flat"
    # scarce tier: ratio rule and zero rule with explicit assumptions
    r3 = anomaly.detect_series([("a", 100), ("b", 104), ("c", 0), ("d", 97), ("e", 101)], kind="count")
    assert r3["tier"] == "scarce" and r3["anomalies"][0]["label"] == "c" and r3["anomalies"][0]["severity"] == "critical" and any("50%" in a for a in r3["assumptions"])
    # none tier
    r4 = anomaly.detect_series([("a", 5), ("b", 9)], kind="count")
    assert r4["tier"] == "none" and "no distribution" in r4["assumptions"][0]
    # level shift without seasonality
    v5 = [1000 + int(rng.normal(0, 20)) + (400 if i >= 35 else 0) for i in range(60)]
    r5 = anomaly.detect_series([(f"w{i}", v) for i, v in enumerate(v5)], kind="count")
    assert any(c["method"] == "binary_segmentation" and 33 <= c["index"] <= 37 for c in r5["change_points"])
    assert any("after the level shift" in (a.get("note") or "") for a in r5["anomalies"])
    # gaps in a daily series
    r6 = anomaly.detect_series([("2026-01-01", 10), ("2026-01-02", 11), ("2026-01-05", 9), ("2026-01-06", 10)], kind="count")
    assert r6["gaps"] == ["2026-01-03", "2026-01-04"]


def test_rates_and_categories():
    labels, vals = _daily(shift_at=None)
    pts = [(labels[i], int(vals[i] * (0.02 if i != 60 else 0.09)), vals[i]) for i in range(len(labels))]
    rr = anomaly.detect_rate(pts, name="null rate")
    assert [a["label"] for a in rr["anomalies"]] == ["2026-07-31"] and rr["anomalies"][0]["rate_pct"] > 8 and rr["anomalies"][0]["wilson_95"]
    # a 2-point move on 40 rows is binomial noise, not a finding
    small = [(f"d{i}", 1 if i != 5 else 2, 40) for i in range(30)]
    assert anomaly.detect_rate(small)["anomalies"] == []
    rng = np.random.default_rng(2)
    per = []
    for i in range(12):
        d = {"VIDEO": 500 + int(rng.integers(-20, 20)), "DATA": 800 + int(rng.integers(-30, 30)), "VOICE": 120 + int(rng.integers(-10, 10))}
        if i == 9:
            d["MOBILE"] = 90; d["VOICE"] = 20
        per.append((f"2026-{i + 1:02d}", d))
    cc = anomaly.detect_categorical(per)
    first = cc["anomalies"][0]
    assert first["label"] == "2026-10" and first["new_categories"] == ["MOBILE"] and first["severity"] == "high" and "VOICE" in [m["category"] for m in first["movers"]]
    cmp = anomaly.compare_distributions({"A": 50, "B": 50}, {"A": 50, "B": 50})
    assert cmp["level"] == "stable" and not cmp["flag"]
    cmp2 = anomaly.compare_distributions({"A": 500, "B": 500}, {"A": 900, "B": 100})
    assert cmp2["level"] == "major" and cmp2["movers"][0]["category"] in ("A", "B") and cmp2["flag"]
    cs = anomaly.detect_cross_section([("P1", 0.01), ("P2", 0.012), ("P3", 0.011), ("P4", 0.3), ("P5", 0.009), ("P6", 0.01), ("P7", 0.011), ("P8", 0.01)])
    assert [a["label"] for a in cs["anomalies"]] == ["P4"] and cs["trend"] is None
    assert anomaly.business_hints("null_rate", "SALES_EMP_KEY", {"direction": "high", "calendar": []})[0].startswith("SALES_EMP_KEY: lookup")
    assert "new category values" in anomaly.business_hints("category", "PRODUCT_TYPE", {"new_categories": ["X"]})[0]


# --------------------------------------------------------------------------- chart annotations --
def test_chart_band_and_marks(env):  # noqa: F811
    labels = [f"09-{d:02d}" for d in range(1, 11)]
    sp = filegen.validate_chart({"type": "line", "title": "t", "labels": labels, "series": [{"name": "rows", "values": [10, 11, 3, 10, 12, 11, 10, 9, 30, 10]}],
                                 "band": {"lower": [8] * 10, "upper": [14] * 10, "expected": [11] * 10}, "marks": [{"x": "09-03", "text": "-73%", "kind": "anomaly"}, {"x": "09-09", "kind": "change"}, {"x": "nope"}]})
    assert sp["band"]["name"] == "expected range" and len(sp["band"]["expected"]) == 10 and [m["x"] for m in sp["marks"]] == ["09-03", "09-09"]
    png = filegen.chart_image(sp, "png")
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    bad = filegen.validate_chart({"type": "line", "labels": labels, "series": [{"name": "r", "values": [1] * 10}], "band": {"lower": [1, 2], "upper": [3]}})
    assert "band" not in bad


# --------------------------------------------------------------------------- the profiler against DuckDB --
def _oracle_to_duck(sql: str) -> str:
    s = sqlglot.transpile(sql, read="oracle", write="duckdb")[0]
    s = re.sub(r'TRUNC\(("?\w+"?)\)', r"DATE_TRUNC('day', \1)", s)
    s = s.replace("'IW'", "'week'").replace("'MM'", "'month'").replace("'DD'", "'day'")   # Spectrum One: sqlglot 25.24 emits DATE_TRUNC('DD', x)
    s = re.sub(r'"EDW_DW"\."SALES_PERFORMANCE"', "sp", s)
    return s


@pytest.fixture
def oracle_stub(env, monkeypatch):  # noqa: F811
    """A DuckDB table that behaves like EDW_DW.SALES_PERFORMANCE: 100 days, weekly pattern, injected defects."""
    con = duckdb.connect(database=":memory:")
    rng = np.random.default_rng(5)
    start = dt.date(2026, 6, 1)
    rows = []
    for i in range(100):
        d = start + dt.timedelta(days=i)
        n = int((150 if d.weekday() < 5 else 50) * (0.15 if i == 60 else 1.0))
        for k in range(n):
            emp = None if (i == 75 and k % 3 == 0) or k % 50 == 0 else int(rng.integers(1, 5000))     # null spike on day 75
            ptype = "MOBILE" if i >= 85 and k % 4 == 0 else ("VIDEO" if k % 3 == 0 else "DATA" if k % 3 == 1 else "VOICE")   # new category from day 85
            psu = 0 if (i == 50 and k % 2 == 0) or k % 20 == 0 else int(rng.integers(1, 4))             # zero spike on day 50
            amt = float(rng.normal(80, 10)) * (1.0 if i < 90 else 2.5)                                 # scale change from day 90
            rows.append((d, int(rng.integers(1, 100000)), emp, ptype, psu, round(amt, 2), -1 if k % 25 == 0 else int(rng.integers(1, 900)), "X", None))
    con.execute("CREATE TABLE sp (TIME_KEY DATE, CUSTOMER_KEY INTEGER, SALES_EMP_KEY INTEGER, PRODUCT_TYPE VARCHAR, VIDEO_PSU_CNT INTEGER, PRODUCT_MRR_TOTAL_AMT DOUBLE, SITE_KEY INTEGER, CONST_CD VARCHAR, EMPTY_COL VARCHAR)")
    con.executemany("INSERT INTO sp VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    columns = [{"name": "TIME_KEY", "type": "DATE", "nullable": False, "comment": "partition key"}, {"name": "CUSTOMER_KEY", "type": "NUMBER", "nullable": False, "comment": ""},
               {"name": "SALES_EMP_KEY", "type": "NUMBER", "nullable": True, "comment": ""}, {"name": "PRODUCT_TYPE", "type": "VARCHAR2(20)", "nullable": True, "comment": ""},
               {"name": "VIDEO_PSU_CNT", "type": "NUMBER", "nullable": True, "comment": ""}, {"name": "PRODUCT_MRR_TOTAL_AMT", "type": "NUMBER(12,2)", "nullable": True, "comment": ""},
               {"name": "SITE_KEY", "type": "NUMBER", "nullable": True, "comment": ""}, {"name": "CONST_CD", "type": "VARCHAR2(5)", "nullable": True, "comment": ""},
               {"name": "EMPTY_COL", "type": "VARCHAR2(10)", "nullable": True, "comment": ""}, {"name": "NOTES_CLOB", "type": "CLOB", "nullable": True, "comment": ""}]
    monkeypatch.setattr(tools, "describe_table", lambda target, schema, table: {"table": f"{schema}.{table}", "comment": "snapshots", "primary_key": ["TIME_KEY", "CUSTOMER_KEY"], "foreign_keys": [], "columns": columns})

    class NoConn:
        def __enter__(self): raise RuntimeError("no oracle in tests")
        def __exit__(self, *a): return False
    monkeypatch.setattr(db, "target_conn", lambda target: NoConn())
    executed = []

    def run_query(target, sql, purpose="", row_cap=None, timeout_sec=None, raw_values=False):
        sql_guard.validate(sql, target.allowed_schemas, target.default_schema, int(row_cap or 500))       # the real guard must accept every statement
        executed.append((purpose, sql))
        cur = con.execute(_oracle_to_duck(sql))
        data = cur.fetchall()
        cols = [d[0] for d in cur.description]
        return tools.QueryResult(columns=[c.upper() for c in cols], rows=[list(r) for r in data], row_count=len(data), truncated=False, elapsed_ms=1, sql=sql, purpose=purpose)
    monkeypatch.setattr(tools, "run_query", run_query)
    monkeypatch.setattr(datasets, "log_query", lambda *a, **k: 1)
    return env, executed


def test_profile_table_end_to_end(oracle_stub):
    cfg, executed = oracle_stub
    t = cfg.target("UAT", "EDW")
    res = profiler.explore(t, 1, 5, "EDW_DW.SALES_PERFORMANCE", sensitivity="medium")
    s = res["summary"]
    assert s["axis"].startswith("by TIME_KEY") and s["grain"] == "day" and s["periods"] == 90 and s["window"]["to"] == "2026-09-08"
    assert s["queries_run"] == 1 + 1 + 1 + len(s["categorical_columns"]) and s["columns_profiled"] == 8          # range, volume, one health batch, categories
    assert "NOTES_CLOB" not in [c["name"] for c in res["columns"]]
    kinds = {(f["kind"], f.get("column")) for f in res["findings"]}
    assert ("volume", None) in kinds                                                                  # the 85% drop on day 60 (2026-07-31)
    vol = [f for f in res["findings"] if f["kind"] == "volume"]
    assert any(f["period"] == "2026-07-31" and f["severity"] == "critical" and f["evidence"]["deviation_pct"] < -70 for f in vol)
    assert any(f["kind"] == "null_rate" and f["column"] == "SALES_EMP_KEY" and f["period"] == "2026-08-15" for f in res["findings"])
    assert any(f["kind"] == "zero_rate" and f["column"] == "VIDEO_PSU_CNT" and f["period"] == "2026-07-21" for f in res["findings"])
    assert any(f["kind"] == "category" and f["column"] == "PRODUCT_TYPE" and "MOBILE" in f["evidence"]["new_categories"] for f in res["findings"])
    assert any(f["kind"] in ("metric", "change_point") and f["column"] == "PRODUCT_MRR_TOTAL_AMT" for f in res["findings"])
    assert any(f["kind"] == "always_null" and f["column"] == "EMPTY_COL" for f in res["findings"])
    assert any(f["kind"] == "constant" and f["column"] == "CONST_CD" for f in res["findings"])
    f0 = res["findings"][0]
    assert f0["id"] == "F1" and f0["hints"] and f0["drilldown_sql"].upper().startswith("SELECT") and f0["methods"]
    # every drill-down is a guarded SELECT
    for f in res["findings"]:
        if f["drilldown_sql"]:
            sql_guard.validate(f["drilldown_sql"], t.allowed_schemas, t.default_schema, 50)
    # datasets and charts
    assert set(res["datasets"]) == {"volume", "health", "categories"}
    meta = datasets.get_meta(1, 5, res["datasets"]["health"])
    assert meta["columns"] == ["PERIOD", "COLUMN_NAME", "METRIC", "VALUE", "RATE_PCT", "N_ROWS"] and meta["row_count"] > 90 * 8
    assert res["charts"][0]["type"] == "line" and res["charts"][0]["band"] and any(m["kind"] == "anomaly" for m in res["charts"][0]["marks"])
    assert any(c["type"] == "heatmap" for c in res["charts"]) and any(c["type"] == "stacked_bar" for c in res["charts"])
    for c in res["charts"]:
        filegen.validate_chart(c)
    assert s["volume_seasonality"]["period"] == 7 and s["latest_period"] == "2026-09-08"
    # grain / window / column selection
    res2 = profiler.explore(t, 1, 5, "sales_performance", window="4w", grain="week", columns=["SALES_EMP_KEY"], store=False)
    assert res2["summary"]["grain"] == "week" and 4 <= res2["summary"]["periods"] <= 6 and res2["summary"]["columns_profiled"] == 1 and res2["datasets"] == {}
    # cross-section by a group column (no time axis)
    res3 = profiler.explore(t, 1, 5, "EDW_DW.SALES_PERFORMANCE", group_column="PRODUCT_TYPE", store=False, max_categorical=0)
    assert res3["summary"]["axis"] == "by PRODUCT_TYPE (groups)" and res3["summary"]["grain"] is None and res3["charts"][0]["type"] == "bar"
    with pytest.raises(profiler.ProfileError):
        profiler.explore(t, 1, 5, "EDW_DW.SALES_PERFORMANCE", time_column="NOPE")


def test_detect_on_dataset(oracle_stub):
    cfg, _ = oracle_stub
    t = cfg.target("UAT", "EDW")
    res = profiler.explore(t, 1, 5, "EDW_DW.SALES_PERFORMANCE")
    d = profiler.detect_on_dataset(1, 5, res["datasets"]["volume"], "N_ROWS", time_column="PERIOD", kind="count")
    g = d["groups"]["all"]
    assert g["tier"] == "rich" and any(a["label"] == "2026-07-31" for a in g["anomalies"]) and g["chart"]["band"] and g["chart"]["marks"]
    filegen.validate_chart(g["chart"])
    d2 = profiler.detect_on_dataset(1, 5, res["datasets"]["health"], "VALUE", time_column="PERIOD", group_column="COLUMN_NAME", denominator_column="N_ROWS")
    assert "SALES_EMP_KEY" in d2["groups"] and d2["groups"]["SALES_EMP_KEY"]["kind"] == "rate"
    assert "error" in profiler.detect_on_dataset(1, 5, "nope", "X")
    assert "not in dataset" in profiler.detect_on_dataset(1, 5, res["datasets"]["volume"], "NOPE")["error"]


def test_choose_time_column_and_window():
    struct = {"table": "S.T", "primary_key": [], "partitioning": {"keys": ["TIME_KEY"]},
              "columns": [{"name": "ID", "type": "NUMBER"}, {"name": "TIME_KEY", "type": "NUMBER"}, {"name": "CREATE_DT", "type": "DATE"}, {"name": "X_DT", "type": "DATE"}]}
    assert profiler.choose_time_column(struct)["why"] == "partition key (yyyymmdd)"
    struct["partitioning"] = {"keys": ["REGION"]}
    assert profiler.choose_time_column(struct)["name"] == "CREATE_DT"
    assert profiler.choose_time_column(struct, "x_dt")["name"] == "X_DT"
    assert profiler._parse_window("", "day") == 90 and profiler._parse_window("6m", "week") == 26 and profiler._parse_window("2y", "month") == 24 and profiler._parse_window("30", "day") == 30
    assert profiler._period_expr("TIME_KEY", "NUMBER", "month") == "TRUNC(TO_DATE(TO_CHAR(\"TIME_KEY\"), 'YYYYMMDD'), 'MM')"
    assert profiler._window_pred("TIME_KEY", "NUMBER", dt.date(2026, 1, 1), dt.date(2026, 2, 1)) == '"TIME_KEY" >= 20260101 AND "TIME_KEY" < 20260201'


# --------------------------------------------------------------------------- MCP tools + intake --
def test_profile_mcp_tools_and_intake(oracle_stub):
    import asyncio
    from daa import intake, mcp_server, orchestrator, playbooks
    cfg, _ = oracle_stub
    t = cfg.target("UAT", "EDW")
    srv = mcp_server.build_server(t)

    def call(_tool, **args):
        async def go():
            return await srv.call_tool(_tool, args)
        return asyncio.run(go())

    def js(res):
        return json.loads("".join(getattr(c, "text", "") for c in res.content))
    names = {x.name for x in asyncio.run(srv.list_tools())}
    assert {"profile_table", "detect_anomalies", "compare_distributions"} <= names
    p = js(call("profile_table", table="EDW_DW.SALES_PERFORMANCE", window="60d", columns="SALES_EMP_KEY, VIDEO_PSU_CNT, PRODUCT_TYPE"))
    assert p["summary"]["periods"] == 60 and p["summary"]["columns_profiled"] == 3 and p["finding_counts"]["critical"] >= 2
    assert p["datasets"]["volume"].endswith("_volume") and p["charts"] and p["usage"]
    d = js(call("detect_anomalies", dataset=p["datasets"]["volume"], value_column="N_ROWS", time_column="PERIOD"))
    assert d["groups"]["all"]["tier"] in ("adequate", "rich") and d["groups"]["all"]["chart"]["type"] == "line"
    c = js(call("compare_distributions", baseline=json.dumps({"A": 500, "B": 500}), current=json.dumps({"A": 900, "B": 100})))
    assert c["level"] == "major" and c["flag"]
    assert "error" in js(call("compare_distributions", baseline="[1]", current="{}"))
    assert "error" in js(call("profile_table", table="EDW_DW.SALES_PERFORMANCE", time_column="NOPE"))
    # intake: task type + playbook + orchestrator profile
    b = intake.analyze_request("Profile EDW_DW.SALES_PERFORMANCE: null and zero counts per partition and the trend in the volume loaded by TIME_KEY, anything unusual?", [], 1, 5, t)
    assert "profile" in b["task_types"] and "profiling" in b["playbooks"]
    plan = orchestrator.plan(b, cfg.settings)
    assert plan["profile"] == "profile" and plan["phases"]["query"] >= 30
    assert "Metadata exploration" in playbooks.text_for(["profiling"])
    b2 = intake.analyze_request("plot the trend of monthly orders as a line chart", [], 1, 5, t)
    assert "profile" not in b2["task_types"]
