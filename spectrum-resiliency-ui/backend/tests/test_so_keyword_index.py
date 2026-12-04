"""Finding tables by meaning: a local keyword index of the catalog and the stored ETL lineage (app/services/keyword_index.py). Metadata only, no model,
no outside service; full-text search when SQLite has it, a plain word match when it does not."""
import os
import sqlite3

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_HOUSEKEEPING"] = "0"
ACTOR = "admin@cox.com"
CTX = {"actor": ACTOR, "env": "DEV", "connection": None}


@pytest.fixture(scope="module")
def ki(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-ki"))
    from app.platform import store
    store._PATH = None
    store.init()
    from app.resiliency import warehouse as wh
    wh.build_demo(force=True)
    from app.services import keyword_index
    return keyword_index


def test_short_forms_are_expanded_and_everyday_words_are_mapped(ki):
    assert ki.words_of("CUST_DISCO_DT") == "cust disco dt customer disconnect churn date"
    assert "disconnect" in ki.terms("which table has customer churn") and "customer" in ki.terms("clients")
    assert ki.terms("show me the tables") == []


def test_tables_are_found_by_plain_words_and_the_index_is_metadata_only(ki):
    r = ki.search(CTX, "delivery of files", 5)
    assert r["ok"] and r["tables"][0]["table"] == "S3_DELIVERY" and r["tables"][0]["schema"] == "ETL_AUDIT" and "IS_DONE_FILE" in r["tables"][0]["matched_columns"]
    assert "describe_table" in r["note"] and r["method"] == ("full-text search" if ki.has_fts() else r["method"])
    c = ki.search(CTX, "file name", 5, "column")
    assert any(x["column"] == "FILE_NM" for x in c["columns"])
    st = ki.status(CTX)
    assert st["exists"] and st["tables"] >= 5 and st["columns"] > st["tables"] and st["due"] is False and st["stored_in"].startswith("search_index/")
    p = ki.path_for(CTX)
    assert oct(p.stat().st_mode & 0o777) == "0o600"
    con = sqlite3.connect(p)
    kinds = {r[0] for r in con.execute("SELECT DISTINCT kind FROM doc")}
    con.close()
    assert kinds == {"table", "column"}                                 # names, words, comments, lineage: no data rows, no documents
    assert ki.search(CTX, "the of", 5)["ok"] is False


def test_the_stored_lineage_is_searchable_and_a_newer_snapshot_refreshes_the_index(ki):
    from app.services import infa_lineage as il, lineage_snapshot as snap
    il.save_settings(ACTOR, "DEV", None, "INFAREP", "", True)
    try:
        cfg = il.settings(ACTOR, "DEV", None)
        snap.build(CTX, cfg)
        assert ki.status(CTX)["due"] is True                            # the snapshot is newer than the index
        r = ki.search(CTX, "customer mart", 5)
        assert r["tables"][0]["table"] in ("CUSTOMER_MART", "CUSTOMER_MART_AUDIT") and r["tables"][0]["has_lineage"] is True
        assert "ETL repository only" in r["tables"][0]["comment"]
        assert any(t["table"] == "EMPLOYEE_DIM" for t in ki.search(CTX, "wf_hr_daily", 5)["tables"])      # found by the workflow that loads it
        assert ki.status(CTX)["due"] is False and ki.status(CTX)["with_lineage"] >= 10
    finally:
        os.remove(snap.path_for(CTX, il.settings(ACTOR, "DEV", None))); snap._MEM.clear()
        il.save_settings(ACTOR, "DEV", None, "INFAREP", "", False)


def test_without_full_text_search_a_plain_word_match_answers(ki, monkeypatch):
    monkeypatch.setattr(ki, "_FTS", False)
    os.remove(ki.path_for(CTX))
    r = ki.search(CTX, "delivery files", 5)
    assert r["ok"] and "plain word match" in r["method"] and r["tables"][0]["table"] == "S3_DELIVERY"
    monkeypatch.setattr(ki, "_FTS", None)
    os.remove(ki.path_for(CTX))


def test_the_agent_tool_the_switch_and_retention(ki, monkeypatch):
    from app.copilot import etl_tools, step_labels
    from app.platform import retention
    r = etl_tools.Tools(CTX).find_data("feed arrival file", 3)
    assert r["ok"] and r["tables"][0]["table"] == "FEED_ARRIVAL"
    assert step_labels.label("find_data", {"words": "feed arrival"}).startswith("Searched the catalog by meaning")
    assert "search_index" in retention._PROTECTED_DIRS                  # rebuilt in place weekly; not a document, so the 48-hour sweep leaves it
    monkeypatch.setenv("SO_SEARCH_INDEX", "0")
    assert ki.search(CTX, "feed", 3)["ok"] is False
