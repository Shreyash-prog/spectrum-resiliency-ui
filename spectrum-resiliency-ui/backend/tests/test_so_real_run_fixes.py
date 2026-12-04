from app.copilot import voice
from daa.request import inference as inf
from daa import critique


def test_fixes_from_the_second_real_root_cause_run():
    t = ("Now the profile.I delivered the comparison and one 5-page PDF report. I did not run `curate()` or `critique()`, and I skipped the question round.\n"
         "Later queries bounded `INSTALL_COMPLETION_DT`.## conclusion with report\nI built a PDF. I did not run `curate()` or `critique()` on this build.")
    out = voice.scrub_text(t)
    assert "curate" not in out and "critique" not in out and "question round" not in out
    assert "one 5-page PDF report." in out and "I built a PDF." in out
    assert "`INSTALL_COMPLETION_DT`.\n\n## conclusion with report" in out
    assert voice.scrub_text("Use C## code") == "Use C## code"
    sc = voice.Scrubber()
    streamed = (sc.feed("Done. I did not run `curate()` or `critique()`.\nNext line.\n") or "") + (sc.end() if hasattr(sc, "end") else "")
    assert "curate" not in streamed and "Next line." in streamed
    results = [{"query_id": 1, "columns": ["N"], "rows": [[1903]], "row_count": 1, "status": "OK"}]
    ctx = {"answer": "There are 1,903 rows. Alert on a negative rate above about 55% on non-Monday snapshots. It grew 77% overnight.", "results": results, "sqls": [], "question": ""}
    flagged = sorted(f["text"].split('"')[1] for f in critique.number_critic(ctx) if f["code"] == "number_unsupported")
    assert flagged == ["77%"]                                                  # the proposed threshold is advice; a claimed figure is still checked
    parts = inf._split_coordinations("Give a detailed analysis and conclusion with report")
    assert parts == ["Give a detailed analysis and conclusion with report"]
    assert len(inf._split_coordinations("Give a detailed analysis and build a dashboard of it")) == 2
    assert len(inf._split_coordinations("Profile the table and then write the summary report")) == 2


def test_fixes_from_the_third_real_root_cause_run():
    from daa import claude_runner as cr
    assert cr._invented_tool("analyze", "<tool_use_error>Error: No such tool available: analyze</tool_use_error>")          # bare name: the model's slip
    assert cr._invented_tool("describe_table", "Error: No such tool available: describe_table")
    assert not cr._invented_tool("analyze", "No such tool available: mcp__oracle__analyze")                                   # the registered tool is gone: a real drop
    assert not cr._invented_tool("analyze", "MCP error -32000: Connection closed")
    out = voice.scrub_text("Now the data: daily profile of SALESPERSON_KEY.Wrong names; retry with the full prefix.I compared the daily negative rate.")
    assert "Wrong names" not in out and "full prefix" not in out and "I compared the daily negative rate." in out and "daily profile of SALESPERSON_KEY." in out
    results = [{"query_id": 713, "columns": ["D", "N", "LE0"], "rows": [["11-20", 3120, 0], ["11-21", 5890, 128], ["11-24", 3771, 903], ["11-25", 4100, 1076]], "row_count": 4, "status": "OK"}]
    ans = ("Normal days (3,000–6,000 rows) run lower. Rows were about 900–1,076 per day from 11-24; before that they ranged from 0 to 130 per day. "
           "A separate feed carries 40,000 rows.")
    ctx = {"answer": ans, "results": results, "sqls": [], "question": ""}
    flagged = sorted(f["text"].split('"')[1] for f in critique.number_critic(ctx) if f["code"] == "number_unsupported")
    assert flagged == ["40,000"]                                               # rounded edges of real values pass; a figure far from the data does not
    from app.services import infa_lineage as il
    assert "WHERE l.TABLE_NAME IN" in il.Sql().table_runs(["T"], 5, 0, exact=True)[0] and "UPPER(l.TABLE_NAME)" in il.Sql().table_runs(["T"], 5)[0]


def test_ids_issued_in_one_day_never_repeat(monkeypatch):
    from app.platform import store
    import uuid as _uuid
    seq = iter(["aaaaaa", "aaaaaa", "aaaaaa", "bbbbbb", "bbbbbb", "cccccc"] + ["%06x" % i for i in range(100)])

    class U:
        def __init__(self, h): self.hex = h + "0" * 26
    monkeypatch.setattr(store.uuid, "uuid4", lambda: U(next(seq)))
    a, b, c = store.new_id("Q"), store.new_id("Q"), store.new_id("Q")
    assert len({a, b, c}) == 3 and a.endswith("AAAAAA") and b.endswith("BBBBBB") and c.endswith("CCCCCC")
    import re
    assert re.fullmatch(r"Q-\d{6}-[0-9A-F]{6}", a)


def test_fixes_from_the_logs_question_and_the_fourth_run():
    cols = ["SNAPSHOT_DT", "CREATE_DT", "CREATE_BY", "TYPE", "CNT"]
    days = {"11-24": [33214, 16355, 2543, 20446], "11-25": [37625, 14051, 2040, 20980], "11-26": [29917, 12868, 1755, 20032]}
    rows = [[d, d + " 09:57", "m_rtn", t, v] for d, vs in days.items() for t, v in zip(["CALL", "EQUIPMENT_EXCHANGE", "PAYMENT", "WORK_ORDER"], vs)]
    ans = ("Yesterday's load ran. 64,572 rows landed, lower than the day before (74,696 rows, about 13.6% fewer). CALL fell by -7,708 (-20.5%), "
           "EQUIPMENT_EXCHANGE by -1,183 (-8.4%) and PAYMENT by -285 (-14.0%). The total on 11-24 was 72,558. A side feed holds 51,234 rows.")
    ctx = {"answer": ans, "results": [{"query_id": 730, "columns": cols, "rows": rows, "row_count": 12, "status": "OK"}], "sqls": [], "question": ""}
    found = critique.number_critic(ctx)
    assert sorted(f["text"].split('"')[1] for f in found if f["code"] == "number_unsupported") == ["51,234"]
    assert not [f for f in found if f["code"] == "figures_untraceable"]
    out = voice.scrub_text("The PDF has 8 sections. I did not run curate or critique before sending this.\n\n1. Comparison")
    assert "curate" not in out and "The PDF has 8 sections." in out and "1. Comparison" in out
    assert "critique" in voice.scrub_text("My critique of the design is that it joins twice.")                 # ordinary use of the word stays


def test_text_of_two_assistant_messages_is_not_glued_together():
    import json
    from daa import claude_runner as cr
    tr = cr._Translator(1, 1)
    run = lambda text: "".join(o.get("delta", "") for o in tr.feed(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}})) if o.get("type") == "text")
    out = run("Now the daily profile.") + run("I compared the rates.") + run("\n## Next")
    assert out == "Now the daily profile.\n\nI compared the rates.\n## Next"


def test_logs_of_a_table_skip_the_model_and_fall_back_to_the_table_the_mappings_write():
    from app.copilot import investigator
    for q in ("Give the logs of CHARTER.RETENTION_OPPORTUNITY FOR yesterday", "session logs for STG_CUSTOMER", "show the run log of EDW.CUSTOMER_DIM"):
        assert investigator._RUNS_ASK.search(q.lower()), q
    assert not investigator._RUNS_ASK.search("write a blog about data quality")


def test_the_run_log_brief_that_travels_with_the_load_logic():
    from app.copilot import mcp_server as ms
    full = {"ok": True, "table": "T", "loads": [{"end": "2026-11-26 08:30:00", "session": "s", "workflow": None, "rows_written": 10, "rows_rejected": 0, "error": None}] * 9,
            "session_runs": [{"start": "x", "session": "s", "status": "Succeeded", "rows_read": 10, "rows_written": 10}] * 9}
    b = ms.run_log_brief(full)
    assert b["available"] and len(b["loads"]) == 6 and len(b["session_runs"]) == 6 and "workflow" not in b["loads"][0] and b["loads"][0]["rows_written"] == 10
    assert ms.run_log_brief({"ok": True, "loads": [], "empty": "no load of T"}) == {"available": False, "why": "no load of T"}
    assert ms.run_log_brief({"ok": False, "error": "not readable"})["why"] == "not readable"
    assert ms.run_log_brief({**full, "read_from": "T_INT", "inferred": "from T_INT"})["table"] == "T_INT"


def test_a_root_cause_answer_that_skipped_a_readable_source_table_is_blocked():
    base = {"answer": "## Verdict\nThe rise comes from SALESMAN_NBR <= 0. Why the source sends them could not be confirmed.", "results": [], "question": "",
            "sqls": [{"sql": "SELECT COUNT(*) FROM CHARTER.BUSINESS_DISCONNECT WHERE SALESPERSON_KEY < 0", "status": "OK"},
                     {"sql": "SELECT 1 FROM CHARTER.LABOR l WHERE l.SALES_NBR = 0", "status": "OK"}]}
    codes = lambda c: [f for f in critique.run_deterministic(c) if f["code"] == "rca_hop_unchecked"]
    assert codes(base) == []                                                                  # no pack was read: nothing to hold the answer to
    ctx = {**base, "rca_checklist": ["CHARTER.LABOR", "EDW.COMM_PROD_CODE_DAILY_FACT", "EDW.COMM_PRODUCT_DIM"]}
    f = codes(ctx)
    assert len(f) == 1 and f[0]["severity"] == "block" and "EDW.COMM_PROD_CODE_DAILY_FACT" in f[0]["text"] and "CHARTER.LABOR" not in f[0]["text"]
    done = {**ctx, "sqls": base["sqls"] + [{"sql": "select trunc(install_completion_dt_key), count(*) from edw.comm_prod_code_daily_fact group by 1", "status": "OK"}],
            "answer": base["answer"] + "\nEDW.COMM_PRODUCT_DIM could not be read on this connection."}
    assert codes(done) == []
    failed_only = {**ctx, "sqls": base["sqls"] + [{"sql": "SELECT * FROM EDW.COMM_PROD_CODE_DAILY_FACT", "status": "ERROR"}, {"sql": "SELECT 1 FROM EDW.COMM_PRODUCT_DIM", "status": "OK"}]}
    assert len(codes(failed_only)) == 1 and "COMM_PROD_CODE_DAILY_FACT" in codes(failed_only)[0]["text"]
