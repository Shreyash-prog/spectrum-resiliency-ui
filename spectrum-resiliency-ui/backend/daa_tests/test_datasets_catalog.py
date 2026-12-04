"""Datasets (Parquet store, profiles, DuckDB analyze lockdown, chart refs) and catalog search, no Oracle."""
import datetime as dt
import decimal
import json
import time

import pytest

from daa import catalog, datasets, tools
from conftest import make_config


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    c = make_config(tmp_path, extract_max_rows=1000, analyze_timeout_sec=5)
    monkeypatch.setattr(datasets, "log_query", lambda *a, **k: 42)
    return c


def fake_extract(monkeypatch, columns, rows, truncated=False):
    def fake_run_query(target, sql, purpose="", row_cap=None, timeout_sec=None, raw_values=False):
        return tools.QueryResult(columns=columns, rows=rows, row_count=len(rows), truncated=truncated, elapsed_ms=7,
                                 sql=sql, purpose=purpose)
    monkeypatch.setattr(tools, "run_query", fake_run_query)


ROWS = [["2026-01", "WEB", decimal.Decimal("120.5"), dt.datetime(2026, 1, 31), 10],
        ["2026-01", "STORE", decimal.Decimal("80"), dt.datetime(2026, 1, 31), 7],
        ["2026-02", "WEB", decimal.Decimal("100"), dt.datetime(2026, 2, 28), None],
        ["2026-02", "STORE", decimal.Decimal("95.25"), dt.datetime(2026, 2, 28), 9]]
COLS = ["MONTH", "CHANNEL", "REVENUE", "SNAPSHOT_DT", "REPS"]


def test_extract_profile_and_rows(cfg, monkeypatch):
    fake_extract(monkeypatch, COLS, ROWS)
    t = cfg.target("UAT", "EDW")
    prof = datasets.extract(1, 5, t, "Monthly Orders", "SELECT 1", "monthly orders by channel")
    assert prof["name"] == "monthly_orders" and prof["row_count"] == 4
    assert prof["columns"] == COLS and prof["types"][2].startswith("DECIMAL")
    st = {s["name"]: s for s in prof["stats"]}
    assert st["CHANNEL"]["distinct"] == 2 and sorted(v[0] for v in st["CHANNEL"]["top_values"]) == ["STORE", "WEB"]
    assert st["REPS"]["nulls"] == 1 and st["REVENUE"]["min"] == 80.0
    assert "usage" in prof and "monthly_orders" in prof["usage"]
    page = datasets.rows(1, 5, "monthly_orders", 1, 2)
    assert page["returned"] == 2 and page["rows"][0][1] == "STORE" and page["has_more"] is True
    assert [d["name"] for d in datasets.brief_list(1, 5)] == ["monthly_orders"]


def test_analyze_derives_and_blocks_writes(cfg, monkeypatch):
    fake_extract(monkeypatch, COLS, ROWS)
    t = cfg.target("UAT", "EDW")
    datasets.extract(1, 5, t, "orders", "SELECT 1", "p")
    out = datasets.analyze(1, 5, "by_channel", 'SELECT "CHANNEL", SUM("REVENUE") AS revenue FROM orders GROUP BY 1 ORDER BY 1', "totals")
    assert out["row_count"] == 2 and out["columns"] == ["CHANNEL", "revenue"]
    assert sorted(r[0] for r in out["sample"]) == ["STORE", "WEB"]
    assert [d["name"] for d in datasets.brief_list(1, 5)] == ["orders", "by_channel"]
    with pytest.raises(datasets.DatasetError):
        datasets.analyze(1, 5, "x", "DELETE FROM orders", "")
    with pytest.raises(datasets.DatasetError):
        datasets.analyze(1, 5, "x", "CREATE TABLE y AS SELECT 1", "")
    res = datasets.analyze(1, 5, "x", "SELECT * FROM read_csv('/etc/passwd')", "")
    assert "error" in res                                  # external access is disabled
    res = datasets.analyze(1, 5, "x", "SELECT nope FROM orders", "")
    assert "DuckDB error" in res["error"]


def test_chart_from_dataset(cfg, monkeypatch):
    fake_extract(monkeypatch, COLS, ROWS)
    t = cfg.target("UAT", "EDW")
    datasets.extract(1, 5, t, "orders", "SELECT 1", "p")
    spec = datasets.chart_data(1, 5, {"type": "line", "title": "Revenue", "dataset": "orders", "x": "MONTH", "y": "REVENUE", "series_by": "CHANNEL"})
    assert spec["labels"] == ["2026-01", "2026-02"]
    assert {s["name"]: s["values"] for s in spec["series"]} == {"WEB": [120.5, 100.0], "STORE": [80.0, 95.25]}
    spec2 = datasets.chart_data(1, 5, {"type": "bar", "dataset": "orders", "x": "CHANNEL", "y": ["REVENUE", "REPS"]})
    assert [s["name"] for s in spec2["series"]] == ["REVENUE", "REPS"] and spec2["series"][1]["values"][2] is None
    with pytest.raises(datasets.DatasetError):
        datasets.chart_data(1, 5, {"dataset": "orders", "x": "NOPE", "y": "REVENUE"})


def test_csv_and_delete(cfg, monkeypatch):
    fake_extract(monkeypatch, COLS, ROWS)
    datasets.extract(1, 5, cfg.target("UAT", "EDW"), "orders", "SELECT 1", "p")
    csv = datasets.to_csv_bytes(1, 5, "orders").decode()
    assert csv.splitlines()[0] == "MONTH,CHANNEL,REVENUE,SNAPSHOT_DT,REPS" and "2026-01-31" in csv
    assert datasets.delete(1, 5, "orders") and datasets.brief_list(1, 5) == []


def test_bad_names_and_mixed_types(cfg, monkeypatch):
    fake_extract(monkeypatch, ["A", "A", "weird col!"], [[1, "x", "y"], ["two", "z", None]])
    prof = datasets.extract(1, 5, cfg.target("UAT", "EDW"), "9 bad name", "SELECT 1", "p")
    assert prof["name"] == "ds_9_bad_name" and prof["columns"] == ["A", "A_2", "weird_col"]
    assert prof["types"][0] == "VARCHAR"                   # mixed int/str column fell back to strings


def test_catalog_search_and_related(cfg, monkeypatch):
    t = cfg.target("UAT", "EDW")
    cat = {"target": t.code, "built_at": time.time(), "schemas": t.allowed_schemas, "table_count": 3, "tables": [
        {"schema": "EDW_DW", "table": "SALES_ORDER", "kind": "TABLE", "comment": "One row per order line", "rows": 1000,
         "columns": [{"name": "ORDER_ID", "type": "NUMBER", "nullable": False, "comment": ""},
                     {"name": "CHANNEL_KEY", "type": "NUMBER", "nullable": True, "comment": "FK to sales channel"},
                     {"name": "SF_CREATE_DT", "type": "DATE", "nullable": True, "comment": "Salesforce create date"}],
         "pk": ["ORDER_ID"], "fks": [{"column": "CHANNEL_KEY", "ref": "EDW_DW.SALES_CHANNEL_DIM"}]},
        {"schema": "EDW_DW", "table": "SALES_CHANNEL_DIM", "kind": "TABLE", "comment": "Sales channels", "rows": 12,
         "columns": [{"name": "CHANNEL_KEY", "type": "NUMBER", "nullable": False, "comment": ""},
                     {"name": "CHANNEL_NAME", "type": "VARCHAR2(60)", "nullable": True, "comment": ""}], "pk": ["CHANNEL_KEY"], "fks": []},
        {"schema": "EDW_DW", "table": "ACCOUNT", "kind": "TABLE", "comment": "Customer accounts", "rows": 5000000,
         "columns": [{"name": "ACCOUNT_ID", "type": "NUMBER", "nullable": False, "comment": ""}], "pk": ["ACCOUNT_ID"], "fks": []},
    ]}
    catalog._path(t).write_text(json.dumps(cat))
    catalog._mem.clear()
    res = catalog.search(t, "sales channel")
    assert [m["table"] for m in res["matches"]][:2] == ["EDW_DW.SALES_CHANNEL_DIM", "EDW_DW.SALES_ORDER"]
    assert any(c["name"] == "CHANNEL_KEY" for c in res["matches"][1]["matched_columns"])
    res2 = catalog.search(t, "orders")                     # plural -> ORDER matches SALES_ORDER / ORDER_ID
    assert res2["matches"][0]["table"] == "EDW_DW.SALES_ORDER"
    rel = catalog.related(t, "SALES_CHANNEL_DIM")
    assert rel["referenced_by"] == [{"table": "EDW_DW.SALES_ORDER", "column": "CHANNEL_KEY"}]
    assert "error" in catalog.search(t, "")


def test_query_memory_ranking(cfg, monkeypatch):
    from daa import db
    rows = [{"query_id": 1, "purpose": "orders by sales channel per month", "sql_text": "SELECT channel, COUNT(*) FROM edw_dw.sales_order GROUP BY channel", "row_count": 12, "executed_at": "2026-10-09 10:00:00", "kind": "QUERY"},
            {"query_id": 2, "purpose": "largest tables", "sql_text": "SELECT table_name FROM all_tables", "row_count": 800, "executed_at": "2026-10-09 09:00:00", "kind": "QUERY"},
            {"query_id": 3, "purpose": "orders by sales channel per month", "sql_text": "SELECT channel, COUNT(*) FROM edw_dw.sales_order GROUP BY channel", "row_count": 12, "executed_at": "2026-10-08 10:00:00", "kind": "EXTRACT"}]

    class FakeCtx:
        def __enter__(self): return object()
        def __exit__(self, *a): return False
    monkeypatch.setattr(db, "app_conn", lambda: FakeCtx())
    monkeypatch.setattr(db, "fetch_all", lambda c, s, p=None: rows)
    res = datasets.search_past_queries(cfg.target("UAT", "EDW"), "orders per channel")
    assert res["count"] == 1 and res["matches"][0]["query_id"] == 1      # duplicate SQL collapsed, irrelevant dropped
    assert "error" in datasets.search_past_queries(cfg.target("UAT", "EDW"), "the of")


def test_purge_stale_datasets(cfg, monkeypatch):
    import os, time as _t
    fake_extract(monkeypatch, COLS, ROWS)
    datasets.extract(1, 5, cfg.target("UAT", "EDW"), "orders", "SELECT 1", "p")
    assert datasets.purge_stale() == 0                       # fresh: kept
    for p in (cfg.uploads_dir / "u1" / "c5" / "ds").iterdir():
        os.utime(p, (_t.time() - 48 * 3600, _t.time() - 48 * 3600))
    assert datasets.purge_stale() == 2 and datasets.brief_list(1, 5) == []
