"""Questions about a real table that is not a catalog product are answered without an LLM: the table is found by
name in the allowed schemas, its date column chosen like the DAA profiler, and every data query is guarded and cited.
Evidence SQL is plain Oracle: '?' markers become :1, :2 on Oracle; no DuckDB-only syntax reaches Oracle."""
import os

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_HOUSEKEEPING"] = "0"


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-tq"))
    from fastapi.testclient import TestClient
    from app.platform import store
    store._PATH = None
    from app.unified import app as a
    with TestClient(a):
        yield a


def ask(q):
    from app.copilot import investigator
    ctx = {"env": "DEV", "actor": "admin@cox.com", "connection": None, "user": {"email": "admin@cox.com", "role": "ADMIN"}, "memory": "off"}
    ev = list(investigator.answer(q, ctx, lambda: False))
    return ev, "".join(e.get("delta", "") for e in ev if e["type"] == "text"), [e["name"] for e in ev if e["type"] == "tool_result" and e.get("ok")]


def test_table_by_words_and_by_name(app):
    ev, txt, tools = ask("give me the report of feed arrival todays data")
    assert tools == ["find_table", "table_overview"] and "ETL_AUDIT.FEED_ARRIVAL" in txt and "BUSINESS_DT" in txt
    ans = next(e for e in ev if e["type"] == "answer")["answer"]
    assert ans["provenance"] and all(p["query_id"].startswith("Q-") for p in ans["provenance"])
    _, txt, tools = ask("show today's data from ETL_AUDIT.S3_DELIVERY")
    assert tools == ["table_overview"] and "ETL_AUDIT.S3_DELIVERY" in txt


def test_unknown_table_says_so_and_products_still_investigate(app):
    _, txt, _ = ask("give me the report of agent contact transaction call todays data")
    assert "couldn't find a table" in txt and "Contact Dictionary is ZERO" not in txt
    _, txt, tools = ask("why did contact dictionary load zero rows")
    assert "product_status" in tools and "header-only" in txt
    _, txt, tools = ask("give me today's health summary")
    assert tools == ["portfolio_status"]


def test_date_column_choice_and_oracle_binds():
    from app.copilot.tools import choose_date_column
    from app.resiliency.warehouse import oracle_binds
    cols = [["ID", "NUMBER"], ["CREATED_TS", "TIMESTAMP(6)"], ["LOAD_DT", "DATE"], ["NOTE", "VARCHAR2"]]
    assert choose_date_column(cols) == "LOAD_DT" and choose_date_column(cols, "created_ts") == "CREATED_TS"
    assert choose_date_column([["ID", "NUMBER"]]) is None
    assert oracle_binds("SELECT '?' x FROM t WHERE a = ? AND b >= ?") == "SELECT '?' x FROM t WHERE a = :1 AND b >= :2"


def test_evidence_sql_has_no_duckdb_only_syntax():
    import re
    from pathlib import Path
    src = (Path(__file__).parents[1] / "app/resiliency/engine.py").read_text() + (Path(__file__).parents[1] / "app/resiliency/router.py").read_text()
    evidence = [l for l in src.splitlines() if "ETL_AUDIT." in l and "_q(" in l or "ETL_AUDIT." in l and "GROUP BY" in l]
    for l in evidence:
        assert not re.search(r"INTERVAL|current_date|date_trunc|GROUP BY 1|LIMIT \d", l), l


def test_schema_hint_and_sample_catalog_on_live(app, monkeypatch):
    """'account data ... in CHARTER schema' goes to the real table in that schema; on a live warehouse that still
    runs the sample catalog, sample products are never matched."""
    from app.copilot import investigator, tools
    from app.resiliency import warehouse as wh
    assert "schema" not in tools.question_words("give the account data insights for today in CHARTER schema")
    assert tools.question_words("give the account data insights for today in CHARTER schema") == ["account", "charter"]
    ctx = {"env": "DEV", "actor": "admin@cox.com", "connection": None, "user": {"email": "admin@cox.com", "role": "ADMIN"}, "memory": "off"}
    only = tools.find_table(ctx, words=["contact"], schema="CHARTER")["candidates"]
    assert only and all(c["schema"] == "CHARTER" for c in only)
    assert tools.find_table(ctx, words=["delivery"], schema="CHARTER")["candidates"] == []     # S3_DELIVERY lives in ETL_AUDIT
    monkeypatch.setattr(investigator, "resolve_product", lambda q, c: None)       # as on live with the sample catalog
    ev, txt, used = ask("give the contact dictionary data insights for today in CHARTER schema")
    assert used == ["find_table", "table_overview"] and "CHARTER.CONTACT_DICTIONARY" in txt
    # the guard itself: live + sample catalog -> no product is ever matched
    monkeypatch.undo()
    monkeypatch.setattr(wh, "is_demo", lambda: False)
    assert investigator.resolve_product("why did contact dictionary load zero rows", ctx) is None
