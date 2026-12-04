"""DAA table tools in the deterministic investigator (no LLM, no new tables): describe a table, top values of a column,
search column names, profile a table, daily rate anomalies and category-mix shifts. Every data read is a guarded,
cited query; metadata comes from trusted reads limited to the allowed schemas."""
import os

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_HOUSEKEEPING"] = "0"


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-tt"))
    from fastapi.testclient import TestClient
    from app.platform import store
    store._PATH = None
    from app.unified import app as a
    with TestClient(a):
        yield a


CTX = {"env": "DEV", "actor": "admin@cox.com", "connection": None}


def ask(q):
    from app.copilot import investigator
    ctx = dict(CTX, user={"email": "admin@cox.com", "role": "ADMIN"}, memory="off")
    ev = list(investigator.answer(q, ctx, lambda: False))
    ans = next(e for e in ev if e["type"] == "answer")["answer"]
    return ans, "".join(e.get("delta", "") for e in ev if e["type"] == "text"), [e["name"] for e in ev if e["type"] == "tool_result" and e.get("ok")]


def cited(ans):
    ids = {p["query_id"] for p in ans["provenance"]}
    assert ids and all(i.startswith("Q-") for i in ids)
    assert any(set(f["query_ids"]) & ids for f in ans["facts"])
    return ids


def test_routing_phrases():
    from app.copilot.investigator import table_tool_kind as k
    assert k("describe the columns of ETL_AUDIT.FEED_ARRIVAL") == "describe" and k("what columns does feed arrival have") == "describe"
    assert k("structure of s3 delivery") == "describe"
    assert k("top values of RUN_STATUS in load run audit") == "values" and k("what values does STATUS have in feed arrival") == "values"
    assert k("which tables have a column like ACCOUNT_ID") == "search_columns" and k("find columns like BUSINESS_DT") == "search_columns"
    assert k("profile ETL_AUDIT.LOAD_RUN_AUDIT") == "profile" and k("health of table feed arrival") == "profile"
    assert k("data quality of ETL_AUDIT.FEED_ARRIVAL") == "profile"
    assert k("null rate of ERROR_MSG in load run audit over 30 days") == "rate" and k("reject rate in ETL_AUDIT.LOAD_RUN_AUDIT") == "rate"
    assert k("did the mix of ERROR_CD change in dq error daily") == "mix"
    for q in ("give me today's health summary", "why did contact dictionary load zero rows", "explain anomalies in labor snapshot",
              "SELECT * FROM ETL_AUDIT.FEED_ARRIVAL", "which jira tickets are open"):
        assert k(q) is None, q


def test_time_column_and_number_keys():
    from app.copilot import tools as T
    cols = [["ACCT_ID", "NUMBER"], ["CALL_DT_KEY", "NUMBER"], ["NOTE", "VARCHAR2"]]
    assert T.choose_time_column(cols) == {"name": "CALL_DT_KEY", "kind": "key"}
    assert T.choose_time_column(cols + [["LOAD_DT", "DATE"]])["name"] == "LOAD_DT"
    assert T.choose_time_column([["TIME_KEY", "NUMBER(8)"]])["kind"] == "key" and T.choose_time_column([["ID", "NUMBER"]]) is None
    assert T.period_expr("CALL_DT_KEY", "key") == "CALL_DT_KEY" and T.period_expr("LOAD_DT", "date") == "TRUNC(LOAD_DT)"
    assert __import__("re").fullmatch(r"CALL_DT_KEY >= \d{8}", T.window_pred("CALL_DT_KEY", "key", 30))
    assert T.day_label(20261106) == "2026-11-06"
    with pytest.raises(T.ToolError):
        T.period_expr("X; DROP", "date")


def test_describe(app):
    ans, txt, tools = ask("describe the columns of ETL_AUDIT.FEED_ARRIVAL")
    assert tools == ["describe_table"] and "ETL_AUDIT.FEED_ARRIVAL" in txt and "8 columns" in txt and "BUSINESS_DT" in txt
    cols = next(t for t in ans["tables"] if t["title"].startswith("Columns of"))
    assert [r[0] for r in cols["rows"]][:3] == ["FEED_ID", "FILE_NM", "BUSINESS_DT"]
    cited(ans)
    assert any("Profile ETL_AUDIT.FEED_ARRIVAL" == s for s in ans["suggestions"])
    _, txt, tools = ask("what columns does feed arrival have")
    assert tools[-1] == "describe_table" and "ETL_AUDIT.FEED_ARRIVAL" in txt


def test_top_values(app):
    ans, txt, tools = ask("top values of RUN_STATUS in load run audit")
    assert tools[-1] == "sample_values" and "SUCCEEDED" in txt and "% null" in txt
    t = ans["tables"][0]
    assert t["columns"][0] == "RUN_STATUS" and t["rows"][0][0] == "SUCCEEDED" and t["query_id"] in cited(ans)
    _, txt, _ = ask("what values does the column nothing_here have in ETL_AUDIT.FEED_ARRIVAL")
    assert "Which column" in txt and "FEED_ID" in txt


def test_search_columns(app):
    ans, txt, tools = ask("which tables have a column like ACCOUNT_ID")
    assert tools == ["search_columns"] and "CHARTER.CONTACT_DICTIONARY" in txt and "ACCOUNT_NBR" in txt
    ans, txt, _ = ask("find columns like BUSINESS_DT")
    assert "5 tables" in txt and len(ans["tables"][0]["rows"]) == 5
    assert all(r[0] in ("CHARTER", "DODS", "ETL_AUDIT") for r in ans["tables"][0]["rows"])


def test_profile(app):
    ans, txt, tools = ask("profile ETL_AUDIT.LOAD_RUN_AUDIT")
    assert tools == ["profile_table"] and "columns profiled" in txt and "Freshness" in txt and "`BUSINESS_DT`" in txt
    assert "ERROR_MSG" in txt and len(cited(ans)) >= 3        # column health, daily volume, freshness
    prof = ans["tables"][0]
    assert prof["columns"][:3] == ["COLUMN", "TYPE", "NULL_PCT"] and len(prof["rows"]) == 15
    ch = ans["charts"][0]
    assert ch["kind"] == "line" and ch["series"][0]["data"] and len(ch["x"]) == len(ch["series"][0]["data"])
    _, txt, tools = ask("health of table feed arrival")
    assert tools[-1] == "profile_table" and "ETL_AUDIT.FEED_ARRIVAL" in txt


def test_rates(app):
    ans, txt, tools = ask("null rate of ERROR_MSG in ETL_AUDIT.LOAD_RUN_AUDIT over 30 days")
    assert tools == ["rate_anomalies"] and "null rate of ERROR_MSG" in txt and "median" in txt
    cited(ans)
    assert ans["charts"][0]["unit"] == "%"
    ans, txt, _ = ask("reject rate in ETL_AUDIT.LOAD_RUN_AUDIT")
    assert "REJECT_ROW_CNT / SRC_ROW_CNT" in txt
    sql = ans["provenance"][0]["sql"]
    assert "SUM(REJECT_ROW_CNT)" in sql and "INTERVAL" not in sql and "LIMIT" not in sql
    ans, txt, _ = ask("rate of RUN_STATUS = FAILED in ETL_AUDIT.LOAD_RUN_AUDIT")
    assert "share of RUN_STATUS = FAILED" in txt


def test_mix_shift(app):
    ans, txt, tools = ask("did the mix of ERROR_CD change in dq error daily")
    assert tools[-1] == "category_shift" and "PSI" in txt and "ETL_AUDIT.DQ_ERROR_DAILY" in txt
    cited(ans)
    assert ans["tables"][0]["columns"] == ["ERROR_CD", "BASELINE_PCT", "CURRENT_PCT", "CHANGE_PTS"]
    assert ans["charts"][0]["series"] and len(ans["suggestions"]) == 3
    _, txt, _ = ask("did the mix of ROW_KEY change in ETL_AUDIT.DQ_REJECT_SAMPLE")
    assert "too many" in txt or "fewer than two days" in txt


def test_unsafe_names_and_no_portfolio_regression(app):
    from app.copilot import tools as T
    with pytest.raises(T.ToolError):
        T.sample_values(CTX, "ETL_AUDIT", "FEED_ARRIVAL", "STATUS) FROM DUAL --")
    with pytest.raises(T.ToolError):
        T.sample_values(CTX, "ETL_AUDIT", "FEED_ARRIVAL", "NOT_A_COLUMN")
    with pytest.raises(T.ToolError):
        T.rate_anomalies(CTX, "ETL_AUDIT", "LOAD_RUN_AUDIT", "RUN_STATUS", kind="value", value="x' OR 1=1 --")
    with pytest.raises(T.ToolError):
        T.describe_table(CTX, "SYS", "USER$")
    _, _, tools = ask("give me today's health summary")
    assert tools == ["portfolio_status"]
    _, txt, tools = ask("why did contact dictionary load zero rows")
    assert "product_status" in tools and "header-only" in txt


# ---- 1.31.37: what the simulated agent runs exposed ----
def test_profile_counts_gaps_only_between_first_and_latest_load_and_marks_distinct_as_estimate(app):
    from app.copilot import tools as T
    r = T.profile_table(CTX, "ETL_AUDIT", "LOAD_RUN_AUDIT", None, 90)
    days = sorted(d for d, _ in r["points"])
    assert r["first_day"] == days[0] and all(days[0] < d < days[-1] for d in r["missing_days"])      # nothing before the first load, nothing after the latest
    assert not (set(r["missing_days"]) & set(days)) and "before first_day" in r["missing_days_note"]
    assert "estimate" in r["distinct_note"]


def test_category_shift_says_why_it_gave_up_and_what_to_do(app):
    from app.copilot import tools as T
    r = T.category_shift(CTX, "ETL_AUDIT", "LOAD_RUN_AUDIT", "RUN_ID", None, 14, 2)
    assert r["too_many"] is True and r["max_categories"] == 2 and "limit of 2" in r["note"] and "run_query" in r["note"]
    assert T.MAX_SHIFT_CATEGORIES == 200


def test_tool_results_say_how_many_rows_are_shown_and_explain_an_empty_count(app, monkeypatch):
    from app.copilot import mcp_server as M, tools as T
    monkeypatch.setenv("SO_MCP_MAX_ROWS", "3")
    r = M._safe(T.run_sql, CTX, "SELECT RUN_ID FROM ETL_AUDIT.LOAD_RUN_AUDIT FETCH FIRST 20 ROWS ONLY", "rows shown test")
    assert r["row_count"] == 20 and len(r["rows"]) == 3 and r["rows_shown"] == 3 and "first 3 are shown" in r["note"]
    r = M._safe(T.run_sql, CTX, "SELECT RUN_ID FROM ETL_AUDIT.LOAD_RUN_AUDIT FETCH FIRST 2 ROWS ONLY", "rows shown test")
    assert "rows_shown" not in r and "note" not in r


def test_a_request_to_write_sql_or_logic_is_not_read_as_a_cause_question_or_a_request_for_the_sql_already_run(app):
    from app.copilot import intent_router, investigator
    long = "Build the logic to flag the days where a table's daily load is short compared with its normal volume, and apply it to CHARTER.STG_CUSTOMER"
    c = intent_router.classify(long)
    assert c["intent"] == "lookup" and "rca-investigation" not in (c.get("skills") or [])
    assert intent_router.classify("Why is the daily load of CHARTER.STG_CUSTOMER so short compared with its normal volume on 25 November?")["intent"] == "why"
    f = investigator._asks_for_the_sql_already_run
    for q in ("show me the sql", "see the sql", "show the sql you ran", "show the sql behind that answer"):
        assert f(q), q
    for q in ("give me the sql to count active accounts by division for october 2026", "write a sql to find duplicate customer keys", long.lower(),
              "show me the sql for revenue by product type"):
        assert not f(q), q


def test_oracle_date_arithmetic_is_converted_for_bigquery_and_flagged_elsewhere(app):
    from app.copilot import sql_tools
    r = sql_tools.convert("SELECT REGION_CD, COUNT(*) FROM T WHERE LOAD_DT >= TRUNC(SYSDATE) - 7 AND ROWNUM <= 10 GROUP BY REGION_CD", "oracle", "bigquery")
    assert "DATE_SUB(CURRENT_DATE(), INTERVAL 7 DAY)" in r["sql"] and "DATE_TRUNC(CURRENT_TIMESTAMP" not in r["sql"]
    by = {u["construct"]: u for u in r["unconverted"]}
    assert "BEFORE GROUP BY" in by["ROWNUM"]["action"] and "date plus or minus a number of days" in by
    assert "CURRENT_DATE()" in sql_tools.convert("SELECT * FROM T WHERE D = TRUNC(SYSDATE)", "oracle", "bigquery")["sql"]
    r = sql_tools.convert("SELECT * FROM T WHERE D > SYSDATE - 1", "oracle", "snowflake")
    assert r["needs_review"] and any(u["construct"].startswith("date plus") for u in r["unconverted"])
    assert not sql_tools.convert("SELECT A - 1 FROM T", "oracle", "snowflake")["unconverted"]
