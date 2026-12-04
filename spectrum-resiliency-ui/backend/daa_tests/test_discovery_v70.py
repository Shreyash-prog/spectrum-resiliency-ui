"""v7.0: discovery engine, knowledge engine, query advisor, result reuse, presentation engine."""
import json
import time

import pytest

from daa import catalog, discovery, knowledge, presentation, queries, sqlintel
from conftest import make_config


def _cat(t):
    return {"target": t.code, "built_at": time.time(), "version": catalog.CATALOG_VERSION, "schemas": t.allowed_schemas, "table_count": 5, "tables": [
        {"schema": "EDW_DW", "table": "FACT_ACTIVATION", "kind": "TABLE", "comment": "One row per service activation", "rows": 48_000_000,
         "columns": [{"name": "ACTIVATION_KEY", "type": "NUMBER", "nullable": False, "comment": "", "distinct": 48_000_000},
                     {"name": "REGION_KEY", "type": "NUMBER", "nullable": True, "comment": "Region surrogate key", "distinct": 9},
                     {"name": "CHNL_CD", "type": "VARCHAR2(10)", "nullable": True, "comment": "Sales channel code", "distinct": 6},
                     {"name": "ACTV_DT", "type": "DATE", "nullable": True, "comment": "Activation date"},
                     {"name": "LOAD_DT", "type": "DATE", "nullable": False, "comment": "ETL load date"},
                     {"name": "REV_AMT", "type": "NUMBER(14,2)", "nullable": True, "comment": "Revenue amount", "distinct": 120000},
                     {"name": "ACCT_NBR", "type": "VARCHAR2(20)", "nullable": True, "comment": "Account number", "distinct": 30_000_000},
                     {"name": "ACTIVE_FLG", "type": "CHAR(1)", "nullable": True, "comment": "Active flag", "distinct": 2}],
         "pk": ["ACTIVATION_KEY"], "fks": [{"column": "REGION_KEY", "ref": "EDW_DW.DIM_REGION"}],
         "partition": {"type": "RANGE", "columns": ["LOAD_DT"], "count": 400}, "indexed": ["LOAD_DT", "ACCT_NBR"], "unique": []},
        {"schema": "EDW_DW", "table": "DIM_REGION", "kind": "TABLE", "comment": "Regions", "rows": 9,
         "columns": [{"name": "REGION_KEY", "type": "NUMBER", "nullable": False, "comment": "", "distinct": 9},
                     {"name": "REGION_NAME", "type": "VARCHAR2(60)", "nullable": True, "comment": "Region name", "distinct": 9}],
         "pk": ["REGION_KEY"], "fks": [], "unique": []},
        {"schema": "EDW_DW", "table": "DIM_CHANNEL", "kind": "TABLE", "comment": "Sales channels", "rows": 6,
         "columns": [{"name": "CHNL_CD", "type": "VARCHAR2(10)", "nullable": False, "comment": "Channel code", "distinct": 6},
                     {"name": "CHNL_DESC", "type": "VARCHAR2(80)", "nullable": True, "comment": "Channel description", "distinct": 6}],
         "pk": ["CHNL_CD"], "fks": [], "unique": []},
        {"schema": "EDW_DW", "table": "DIM_PRODUCT", "kind": "TABLE", "comment": "Products", "rows": 300,
         "columns": [{"name": "PRODUCT_KEY", "type": "NUMBER", "nullable": False, "comment": ""}, {"name": "PRODUCT_NAME", "type": "VARCHAR2(80)", "nullable": True, "comment": ""}],
         "pk": ["PRODUCT_KEY"], "fks": [], "unique": []},
        {"schema": "EDW_DW", "table": "FACT_SALES", "kind": "TABLE", "comment": "Sales transactions", "rows": 9_000_000,
         "columns": [{"name": "SALES_KEY", "type": "NUMBER", "nullable": False, "comment": ""}, {"name": "PRODUCT_KEY", "type": "NUMBER", "nullable": True, "comment": ""},
                     {"name": "REGION_KEY", "type": "NUMBER", "nullable": True, "comment": ""}, {"name": "SALE_DT", "type": "DATE", "nullable": True, "comment": ""},
                     {"name": "AMOUNT", "type": "NUMBER(14,2)", "nullable": True, "comment": ""}],
         "pk": ["SALES_KEY"], "fks": [], "unique": []},
    ]}


@pytest.fixture
def target(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    t = cfg.target("UAT", "EDW")
    cat = _cat(t)
    cat["lexicon"] = discovery.mine_abbreviations(cat, min_count=1)
    catalog._path(t).write_text(json.dumps(cat))
    catalog._mem.clear(); discovery._index_cache.clear()
    monkeypatch.setattr(catalog, "_refresh_async", lambda target: None)
    monkeypatch.setattr(knowledge, "_orig_recall", knowledge.recall, raising=False)
    monkeypatch.setattr(knowledge, "recall", lambda target, terms, tables=None: {"term_tables": {}, "joins": [], "date_axes": {}, "filters": {}, "measures": {}})
    return t


def test_lexicon_and_tokens():
    assert discovery.split_identifier("SF_CREATE_DT") == ["sf", "create", "dt"]
    assert "date" in discovery.tokens("ACTV_DT") and "activation" in discovery.tokens("ACTV_DT")
    assert "number" in discovery.tokens("ACCT_NBR") and "account" in discovery.tokens("ACCT_NBR")
    terms = discovery.query_terms("How many activations per region last month?")
    assert "activation" in terms and "region" in terms and terms.get("area") == 0.5          # synonym at half weight
    assert "load date" in discovery.query_terms("rows per load date")
    assert discovery.similarity("activation", "activations") > 0.7


def test_mined_abbreviations(target):
    cat = catalog.get(target)
    lex = cat["lexicon"]
    assert lex.get("chnl") == "channel" and lex.get("rev") == "revenue" and lex.get("actv") == "activation"


def test_column_roles_and_ranked_search(target):
    cat = catalog.get(target)
    fact = cat["tables"][0]
    roles = discovery.roles_of(fact)
    assert "LOAD_DT" in roles["partition_key"] and "ACTV_DT" in roles["time"] and "REV_AMT" in roles["measure"]
    assert "CHNL_CD" in roles["dimension"] and "ACTIVE_FLG" in roles["flag"] and "ACTIVATION_KEY" in roles["key"] and "ACCT_NBR" in roles["key"]
    res = discovery.search(target, "activations by region and channel")
    assert res["matches"][0]["table"] == "EDW_DW.FACT_ACTIVATION" and "activation in table name" in res["matches"][0]["why"]
    assert {m["table"] for m in res["matches"][:3]} >= {"EDW_DW.DIM_REGION", "EDW_DW.DIM_CHANNEL"}
    assert any(c["name"] == "CHNL_CD" and c["role"] == "dimension" for c in res["matches"][0]["matched_columns"])
    fuzzy = discovery.search(target, "activatons")                          # typo: trigram credit
    assert fuzzy["matches"] and fuzzy["matches"][0]["table"] == "EDW_DW.FACT_ACTIVATION"
    plain = discovery.search(target, "channel sales")
    boosted = discovery.search(target, "channel sales", boosts={"EDW_DW.DIM_CHANNEL": 2.0})
    pos = lambda r, t: [m["table"] for m in r["matches"]].index(t)
    assert pos(boosted, "EDW_DW.DIM_CHANNEL") <= pos(plain, "EDW_DW.DIM_CHANNEL") and pos(boosted, "EDW_DW.DIM_CHANNEL") == 0
    assert "used before for these terms" in next(m for m in boosted["matches"] if m["table"] == "EDW_DW.DIM_CHANNEL")["why"]
    direct = discovery.search(target, "sales", boosts={"EDW_DW.DIM_CHANNEL": 2.0})
    assert direct["matches"][0]["table"] == "EDW_DW.FACT_SALES"                     # a table named after the term still wins


def test_join_graph_and_paths(target):
    fk = discovery.join_path(target, "FACT_ACTIVATION", "DIM_REGION")
    assert fk["hops"] == 1 and fk["path"][0]["kind"] == "fk" and "fa.REGION_KEY = dr.REGION_KEY" in fk["sql"]
    inferred = discovery.join_path(target, "FACT_ACTIVATION", "DIM_CHANNEL")           # no FK: same PK column name
    assert inferred["hops"] == 1 and inferred["path"][0]["kind"] == "inferred" and inferred["confidence"] < 1 and "verify" in inferred["note"]
    two = discovery.join_path(target, "FACT_SALES", "DIM_PRODUCT")                     # inferred on PRODUCT_KEY
    assert two["hops"] == 1
    far = discovery.join_path(target, "FACT_ACTIVATION", "DIM_PRODUCT", max_hops=3)    # FACT_ACTIVATION -> DIM_REGION -> FACT_SALES -> DIM_PRODUCT
    assert far["hops"] == 3 and far["path"][-1]["to"] == "EDW_DW.DIM_PRODUCT"
    assert "error" in discovery.join_path(target, "NOPE", "DIM_PRODUCT")


def test_discover_pipeline(target, monkeypatch):
    from daa import datasets
    monkeypatch.setattr(datasets, "search_past_queries", lambda t, text, limit=10: {"matches": [{"purpose": "activations per region", "sql": "SELECT 1"}]})
    res = discovery.discover(target, "activations per region per month, revenue too")
    assert res["tables"][0]["table"] == "EDW_DW.FACT_ACTIVATION"
    assert res["tables"][0]["partition"]["columns"] == ["LOAD_DT"] and "LOAD_DT" in res["tables"][0]["indexed_columns"]
    assert any(p["between"] == ["EDW_DW.FACT_ACTIVATION", "EDW_DW.DIM_REGION"] for p in res["join_paths"])
    assert "FROM EDW_DW.FACT_ACTIVATION fa" in res["sql_skeleton"] and "SUM(fa.REV_AMT)" in res["sql_skeleton"] and "LOAD_DT" in res["sql_skeleton"]
    assert res["past_queries"][0]["purpose"] == "activations per region"


def test_knowledge_facts_and_recall(target, monkeypatch):
    sql = ("SELECT dr.REGION_NAME, TRUNC(fa.ACTV_DT) AS day, SUM(fa.REV_AMT) AS rev FROM EDW_DW.FACT_ACTIVATION fa "
           "JOIN EDW_DW.DIM_REGION dr ON fa.REGION_KEY = dr.REGION_KEY WHERE fa.LOAD_DT >= DATE '2026-09-01' AND fa.CHNL_CD = 'WEB' "
           "GROUP BY dr.REGION_NAME, TRUNC(fa.ACTV_DT)")
    facts = knowledge.facts_from_query(target, sql, "revenue per region per day", "How did revenue by region move last month?")
    kinds = {(k, key) for k, key, _ in facts}
    assert ("term_table", "revenue") in kinds and ("term_table", "region") in kinds
    assert ("join", "EDW_DW.DIM_REGION|EDW_DW.FACT_ACTIVATION") in kinds
    date_axis = next(p for k, key, p in facts if k == "date_axis" and key == "EDW_DW.FACT_ACTIVATION")
    assert set(date_axis["columns"]) == {"LOAD_DT", "ACTV_DT"}
    filt = next(p for k, key, p in facts if k == "filter" and key == "EDW_DW.FACT_ACTIVATION")
    assert "CHNL_CD" in filt["columns"]
    meas = next(p for k, key, p in facts if k == "measure" and key == "EDW_DW.FACT_ACTIVATION")
    assert meas["columns"] == {"REV_AMT": 1}
    # learn + recall against a fake DAA_KNOWLEDGE
    from daa import db
    store = {}

    class Ctx:
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(db, "app_conn", lambda: Ctx())

    def fetch_one(conn, sql, params=None):
        row = store.get((params["k"], params["key"]))
        return {"payload": row[0]} if row else None

    def execute(conn, sql, params=None):
        key = (params["k"], params["key"])
        store[key] = (params["p"], store.get(key, (None, 0))[1] + 1)
        return 1

    def fetch_all(conn, sql, params=None):
        out = []
        for (kind, key), (payload, uses) in store.items():
            if "kind = 'term_table'" in sql and kind == "term_table" and key in params.values():
                out.append({"k": key, "payload": payload, "uses": uses})
            elif "kind IN ('join'" in sql and kind != "term_table":
                out.append({"kind": kind, "k": key, "payload": payload, "uses": uses})
        return out
    monkeypatch.setattr(db, "fetch_one", fetch_one); monkeypatch.setattr(db, "execute", execute); monkeypatch.setattr(db, "fetch_all", fetch_all)
    n = knowledge.learn_from_query(target, 11, sql, "revenue per region per day", "How did revenue by region move last month?")
    assert n >= 6
    knowledge.learn_from_query(target, 12, sql, "revenue per region per day", "revenue by region again")
    assert store[("term_table", "revenue")][1] == 2 and json.loads(store[("date_axis", "EDW_DW.FACT_ACTIVATION")][0])["columns"]["LOAD_DT"] == 2
    rec = knowledge._orig_recall(target, ["revenue", "region"], tables=["EDW_DW.FACT_ACTIVATION", "EDW_DW.DIM_REGION"])
    assert rec["term_tables"]["EDW_DW.FACT_ACTIVATION"] > 0
    assert rec["joins"][0]["tables"] == ["EDW_DW.DIM_REGION", "EDW_DW.FACT_ACTIVATION"] and "REGION_KEY" in rec["joins"][0]["on"]
    assert rec["date_axes"]["EDW_DW.FACT_ACTIVATION"]["LOAD_DT"] == 2 and rec["measures"]["EDW_DW.FACT_ACTIVATION"] == {"REV_AMT": 2}


def test_query_advisor(target):
    adv = sqlintel.advise(target, "SELECT * FROM EDW_DW.FACT_ACTIVATION fa WHERE TRUNC(fa.LOAD_DT) = DATE '2026-09-01'")
    texts = " ".join(a["text"] for a in adv)
    assert "partition column EDW_DW.FACT_ACTIVATION.LOAD_DT" in texts and "pruning is lost" in texts
    adv2 = sqlintel.advise(target, "SELECT REGION_KEY, COUNT(*) FROM EDW_DW.FACT_ACTIVATION GROUP BY REGION_KEY")
    assert any("does not filter on it" in a["text"] for a in adv2)
    adv3 = sqlintel.advise(target, "SELECT ACCT_NBR FROM EDW_DW.FACT_ACTIVATION")
    assert any("scan the whole table" in a["text"] for a in adv3)
    assert sqlintel.advise(target, "SELECT REGION_NAME FROM EDW_DW.DIM_REGION WHERE REGION_KEY = 1") == []
    assert sqlintel.advise(target, "INSERT INTO t VALUES (1)") == []


def test_result_reuse(target, tmp_path):
    class QR:
        sql = "select region_key, count(*) from edw_dw.fact_activation group by region_key"; status = "OK"; error = None
        columns = ["REGION_KEY", "N"]; rows = [[1, 5]]; row_count = 1; truncated = False; elapsed_ms = 12
    queries.save_result(1, 5, 41, target, QR(), "per region")
    same = "SELECT   region_key, COUNT(*)\nFROM edw_dw.fact_activation GROUP BY region_key;"
    hit = queries.find_recent(1, 5, target, same, 600)
    assert hit and hit["query_id"] == 41 and hit["rows"] == [[1, 5]] and hit["age_sec"] >= 0
    assert queries.find_recent(1, 5, target, "SELECT 2 FROM dual", 600) is None
    assert queries.find_recent(1, 5, target, same, 0) is None


def test_presentation_layouts():
    many = presentation.chart_layout({"type": "bar", "labels": [f"Category number {i}" for i in range(40)], "series": [{"name": "a", "values": [1] * 40}]})
    assert many["label_mode"] == "rotated" and many["height"] > 340 and many["suggest"].get("horizontal") is True
    horiz = presentation.chart_layout({"type": "horizontal_bar", "labels": [str(i) for i in range(20)], "series": [{"name": "a", "values": [1] * 20}]})
    assert horiz["height"] == 90 + 26 * 20
    capped = presentation.chart_layout({"type": "horizontal_bar", "labels": [str(i) for i in range(80)], "series": [{"name": "a", "values": [1] * 80}]})
    assert capped["height"] == presentation.MAX_H
    heat = presentation.chart_layout({"type": "heatmap", "labels": ["a"], "y_labels": list(range(12)), "series": [{"name": "a", "values": [[1]] * 12}]})
    assert heat["height"] == 120 + 24 * 12
    legend = presentation.chart_layout({"type": "line", "labels": ["a", "b"], "series": [{"name": f"s{i}", "values": [1, 2]} for i in range(9)]})
    assert legend["legend_rows"] == 2 and legend["height"] > 320
    given = presentation.chart_layout({"type": "pie", "labels": ["a"], "series": [{"name": "a", "values": [1]}], "height": 999})
    assert given["height"] == presentation.MAX_H and given["reason"] == "height given in the request"
    assert presentation.chart_layout({"type": "bar", "labels": ["a"], "series": [{"name": "a", "values": [1]}], "style": ["square"]})["aspect"] == 1.0
    from daa import filegen
    spec = filegen.validate_chart({"type": "bar", "labels": ["a", "b"], "series": [{"name": "s", "values": [1, 2]}]})
    assert spec["layout"]["height"] >= presentation.MIN_H
    assert presentation.table_layout(["a", "b"], [[1, 2]])["mode"] == "inline" and presentation.table_layout([f"c{i}" for i in range(16)], [])["mode"] == "wide"
