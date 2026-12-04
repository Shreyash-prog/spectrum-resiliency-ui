"""Data compare: profile one side, compare two (same table across envs, different dates, different tables)."""
import io
import os

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

from fastapi.testclient import TestClient  # noqa: E402

PW = "Spectrum!Demo2026"
T = {"schema_name": "CHARTER", "table": "LABOR_SNAPSHOT_INT"}


@pytest.fixture(scope="module")
def c(tmp_path_factory):
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as cl:
        tok = cl.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": PW}).json()["token"]
        cl.headers.update({"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"})
        yield cl


def test_profile_one_side_with_two_date_filters(c):
    r = c.post("/api/v1/compare/run", json={"sides": [{**T, "env": "DEV", "volume_column": "SNAPSHOT_DT",
                                                       "filters": [{"column": "SNAPSHOT_DT", "from": "2026-10-10", "to": "2026-10-16"}, {"column": "LOAD_DT", "from": "2026-10-01", "to": "2026-10-20"}]}]}).json()
    s = r["sides"][0]
    assert r["compare"] is None and s["total_rows"] > 0 and len(s["volume"]) == 7 and len(s["filters"]) == 2
    col = next(x for x in s["columns"] if x["kind"] == "numeric")
    assert {"null_pct", "neg_pct", "zero_pct", "total_rows"} <= set(col)
    assert any(n["tag"] == "All good" for n in r["notes"])


def test_compare_same_table_across_environments(c):
    side = {**T, "filters": [{"column": "SNAPSHOT_DT", "from": "2026-10-10", "to": "2026-10-16"}]}
    r = c.post("/api/v1/compare/run", json={"sides": [{**side, "env": "QA"}, {**side, "env": "DEV"}], "threshold": 5}).json()
    cmp_ = r["compare"]
    assert cmp_["counts"]["only_a"] >= 1 and cmp_["counts"]["differs"] >= 1      # demo QA has an extra column and skewed nulls
    assert any("only in" in n["title"] for n in r["notes"])
    assert r["sides"][1]["label"].startswith("DEV")


def test_compare_different_date_ranges_of_one_table(c):
    a = {**T, "env": "DEV", "label": "Week 1", "filters": [{"column": "SNAPSHOT_DT", "from": "2026-10-01", "to": "2026-10-07"}]}
    b = {**T, "env": "DEV", "label": "Week 2", "filters": [{"column": "SNAPSHOT_DT", "from": "2026-10-08", "to": "2026-10-14"}]}
    r = c.post("/api/v1/compare/run", json={"sides": [a, b]}).json()
    assert r["compare"]["counts"]["only_a"] == 0 and r["sides"][0]["label"] == "Week 1"


@pytest.mark.parametrize("fmt", ["html", "pdf", "xlsx", "pptx"])
def test_reports(c, fmt):
    side = {**T, "volume_column": "SNAPSHOT_DT", "filters": [{"column": "SNAPSHOT_DT", "from": "2026-10-10", "to": "2026-10-16"}]}
    res = c.post("/api/v1/compare/run", json={"sides": [{**side, "env": "QA"}, {**side, "env": "DEV"}]}).json()
    r = c.post(f"/api/v1/compare/report?fmt={fmt}", json=res)
    assert r.status_code == 200, r.text[:300]
    if fmt == "html":
        t = r.text
        assert "Side-by-side comparison" in t and "Only differences" in t and "Reference" in t and "<svg" in t and "Row volume by day" in t
    prof = c.post("/api/v1/compare/run", json={"sides": [{**side, "env": "DEV"}]}).json()
    r2 = c.post(f"/api/v1/compare/report?fmt={fmt}", json=prof)
    assert r2.status_code == 200
    if fmt == "html":
        assert "Column statistics" in r2.text and "Extract profile" in r2.text
