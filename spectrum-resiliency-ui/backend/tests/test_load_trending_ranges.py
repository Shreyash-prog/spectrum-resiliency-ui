"""Load trending: custom date ranges and specific dates, for totals and per column."""
import os

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

from fastapi.testclient import TestClient  # noqa: E402

PW = "Spectrum!Demo2026"
T = {"schema": "CHARTER", "table": "LABOR_SNAPSHOT_INT", "date_column": "LOAD_DT"}


@pytest.fixture(scope="module")
def c(tmp_path_factory):
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as cl:
        tok = cl.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": PW}).json()["token"]
        cl.headers.update({"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"})
        yield cl


def _cols(c):
    return [x["name"] for x in c.get("/api/v1/load-trending/value-columns", params={"schema": "CHARTER", "table": T["table"]}).json()["columns"]]


def test_custom_range_every_column_with_distinct(c):
    cols = _cols(c)
    r = c.get("/api/v1/load-trending/column-series", params={**T, "mode": "custom", "from_date": "2026-10-01", "to_date": "2026-10-10",
                                                             "granularity": "daily", "include_distinct": True, "columns": cols})
    assert r.status_code == 200, r.text
    rows = r.json()["series"] if isinstance(r.json(), dict) else r.json()
    assert len(rows) == 10
    assert all(f"{col}_distinct" in rows[0] for col in cols)
    assert all(f"{col}_nulls" in rows[0] for col in cols)


def test_specific_dates_only_returns_those_days(c):
    days = ["2026-10-02", "2026-10-09", "2026-10-16"]
    for path in ("series", "column-series"):
        r = c.get(f"/api/v1/load-trending/{path}", params={**T, "mode": "specific_dates", "dates": ",".join(days), "columns": _cols(c)[:3]})
        assert r.status_code == 200, r.text
        body = r.json()
        rows = body["series"] if isinstance(body, dict) else body
        assert [str(x["day"])[:10] for x in rows] == days, path


def test_custom_total_series(c):
    r = c.get("/api/v1/load-trending/series", params={**T, "mode": "custom", "from_date": "2026-10-01", "to_date": "2026-10-14", "with_baseline": True})
    assert r.status_code == 200, r.text
    assert len(r.json()["series"]) == 14


def test_baseline_says_which_periods_it_learned_from(c):
    auto = c.get("/api/v1/load-trending/series", params={**T, "mode": "daily", "days": 30}).json()["baseline"]
    assert auto["setting"] == "auto" and auto["from_day"] and auto["to_day"] and auto["window_size"] >= 20
    last7 = c.get("/api/v1/load-trending/series", params={**T, "mode": "daily", "days": 30, "baseline_window": "7"}).json()["baseline"]
    assert last7["window_size"] == 7 and last7["setting"] == "7" and last7["to_day"] == auto["to_day"]
    assert last7["from_day"] > auto["from_day"]


def test_excel_has_null_negative_zero_counts_and_percentages(c):
    import io
    from openpyxl import load_workbook
    cols = _cols(c)
    q = {**T, "mode": "daily", "days": 7}
    series = c.get("/api/v1/load-trending/series", params=q).json()
    cs = c.get("/api/v1/load-trending/column-series", params={**q, "columns": cols}).json()
    r = c.post("/api/v1/load-trending/export", json={
        "env": "DEV", "schema_name": "CHARTER", "table": T["table"], "date_column": "LOAD_DT", "mode": "daily",
        "series": series, "col_series": {"series": cs["series"]}, "columns_meta": cs["columns"],
        "ai_insights": ["[warning] Example - text"]})
    assert r.status_code == 200, r.text
    wb = load_workbook(io.BytesIO(r.content))
    assert {"Summary", "Per-column summary", "Per-column data"} <= set(wb.sheetnames)
    summ = wb["Summary"]
    labels = {summ.cell(row=i, column=1).value: summ.cell(row=i, column=2).value for i in range(5, 20)}
    assert "periods" in labels["Baseline"] and "to" in labels["Baseline"]
    data = wb["Per-column data"]
    assert [x.value for x in data[1]] == ["Column", "Day", "Row Cnt", "Null Cnt", "Null %", "Neg Cnt", "Neg %", "Zero Cnt", "Zero %"]
    rows = list(data.iter_rows(min_row=2, values_only=True))
    numeric = next(r for r in rows if r[0] == "EMP_KEY" and r[2])          # a day with rows (a 0-row day has no %)
    assert isinstance(numeric[5], int) and isinstance(numeric[6], float)       # negatives: count and %
    assert isinstance(numeric[7], int) and isinstance(numeric[8], float)       # zeros: count and %
    text = next(r for r in rows if r[0] == "DEPT_NM" and r[2])
    assert isinstance(text[4], float) and text[5] == "-"                       # nulls yes, negatives n/a
    summary = list(wb["Per-column summary"].iter_rows(min_row=2, values_only=True))
    assert len(summary) == len(cs["columns"])


def test_band_width_is_settable(c):
    base = {**T, "mode": "daily", "days": 60}
    narrow = c.get("/api/v1/load-trending/series", params={**base, "band_k": 1}).json()
    wide = c.get("/api/v1/load-trending/series", params={**base, "band_k": 5}).json()
    assert narrow["baseline"]["band_k"] == 1 and wide["baseline"]["band_k"] == 5
    span = lambda r: r["baseline"]["upper_bound"] - r["baseline"]["lower_bound"]  # noqa: E731
    assert span(wide) > span(narrow)
    assert wide["stats"]["critical_days"] <= narrow["stats"]["critical_days"]
    assert c.get("/api/v1/load-trending/series", params={**base, "band_k": 9}).status_code == 400


def test_dq_alert_threshold_is_settable(c):
    tables = c.get("/api/v1/dq-trending/err-tables").json()["items"]
    sch, tbl = tables[0]["schema"], tables[0]["table"]
    p = {"schema": sch, "table": tbl, "days": 30}
    low = c.get("/api/v1/dq-trending/series", params={**p, "alert_pct": 0.01}).json()["stats"]
    high = c.get("/api/v1/dq-trending/series", params={**p, "alert_pct": 99}).json()["stats"]
    assert low["threshold_pct"] == 0.01 and low["threshold_source"] == "page"
    assert low["critical_days"] >= high["critical_days"]
    assert c.get("/api/v1/dq-trending/series", params={**p, "alert_pct": 150}).status_code == 400
    assert c.get("/api/v1/dq-trending/series", params={**p, "k": 4.2}).json()["analysis"]["params"]["k"] == 4.2
