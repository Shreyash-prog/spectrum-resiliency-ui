from app.copilot import intent_router, lineage_answer as la

ROWS = [
    {"id": "M001", "where": "map.xlsx · Customer row 12", "target_schema": "EDW", "target_table": "CUSTOMER", "target_column": "CUST_STATUS", "source_schema": "STG", "source_table": "SRC_CUST", "source_column": "STS", "logic_sql": "CASE WHEN STS = 'A' THEN 'ACTIVE' ELSE 'OTHER' END"},
    {"id": "M002", "where": "map.xlsx · Staging row 4", "target_schema": "STG", "target_table": "SRC_CUST", "target_column": "STS", "source_schema": "RAW", "source_table": "R_CUST", "source_column": "STATUS_CD"},
]


def test_lineage_question_returns_table_with_citations_and_no_document():
    q = "Which table first populates CUST_STATUS?"
    route = intent_router.classify(q)
    assert route["intent"] == "lineage" and route["build_document"] is False
    ev = list(la.try_answer(q, {"workbook_rows": ROWS, "_question": q}, route))
    assert [e["type"] for e in ev] == ["route", "text"]                       # no file / report event
    t = ev[1]["delta"]
    assert "| Target | Populated from | Logic | Where in the workbook |" in t
    assert "EDW.CUSTOMER.CUST_STATUS" in t and "map.xlsx · Customer row 12" in t and "CASE WHEN" in t
    assert "STG.SRC_CUST" in t and "{verified}" not in t and "{inferred}" in t                         # SQL cell tables cited
    assert "RAW.R_CUST.STATUS_CD" in t                                        # the chain upstream, with its own sheet and row


def test_non_lineage_and_unknown_column_fall_through():
    assert la.try_answer("how many rows", {"workbook_rows": ROWS}, intent_router.classify("how many rows")) is None
    q = "Which table populates NOPE_COL?"
    assert la.try_answer(q, {"workbook_rows": ROWS, "_question": q}, intent_router.classify(q)) is None
