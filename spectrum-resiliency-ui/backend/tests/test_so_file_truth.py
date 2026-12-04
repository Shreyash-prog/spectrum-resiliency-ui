"""Real server, 2026-11: the agent wrote "The charts were written to a Charts sheet" about a workbook with no chart, then "no tool here reads a generated
workbook back". The file tools now return what was REALLY written (read back from the bytes), file_info reads any file back, and a check compares the
answer's claims with the file. Also here: counts are not personal data, trial files are not deliverables, and a brief that names its output file is a file request."""
import io
import os

os.environ.setdefault("COX_EH_DEMO", "1")

import pytest


def _book(with_chart=True, charts_sheet_only_cells=False):
    import xlsxwriter
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    ws = wb.add_worksheet("Summary")
    for r, row in enumerate([["Check", "Count"], ["F1a", 12], ["F1b", 30], ["F2", 7]]):
        ws.write_row(r, 0, row)
    ws.write_formula(4, 1, "=SUM(B2:B4)")
    ws.conditional_format(1, 1, 3, 1, {"type": "data_bar"})
    det = wb.add_worksheet("Detail")
    det.write_row(0, 0, ["a", "b", "c"])
    det.write_row(1, 0, [1, 2, 3])
    if with_chart:
        ch = wb.add_chart({"type": "column"})
        ch.add_series({"name": "Failures", "categories": ["Summary", 1, 0, 3, 0], "values": ["Summary", 1, 1, 3, 1]})
        ch.set_title({"name": "Failures by check"})
        cs = wb.add_worksheet("Charts")
        cs.insert_chart(1, 0, ch)
    elif charts_sheet_only_cells:
        wb.add_worksheet("Charts").write(0, 0, "see the Summary sheet")
    wb.close()
    return buf.getvalue()


def test_the_manifest_is_read_back_from_the_bytes():
    from daa import manifest
    m = manifest.manifest("xlsx", _book())
    assert m["read_back"] and m["sheet_count"] == 3 and [s["name"] for s in m["sheets"]] == ["Summary", "Detail", "Charts"]
    s = m["sheets"][0]
    assert (s["rows"], s["columns"], s["formulas"], s["conditional_formats"], s["charts"]) == (5, 2, 1, 1, 0)
    assert m["sheets"][2]["charts"] == 1 and m["sheets"][2]["chart_list"][0]["title"] == "Failures by check" and m["charts"] == 1 and m["formulas"] == 1
    assert "3 sheets" in manifest.summary(m) and "1 native chart" in manifest.summary(m)
    bad = manifest.manifest("xlsx", b"not a zip")
    assert "could not be read back" in bad["error"]


def test_requested_versus_written_and_ignored_chart_keys_are_said_in_plain_words():
    from daa import manifest
    content = {"sheets": [{"name": "Summary", "columns": ["a"], "rows": [[1], ["=A2*2"]]}, {"name": "Charts", "columns": ["x"], "rows": [["x"]], "charts": [{"type": "bar"}]}]}
    m = manifest.with_request(manifest.manifest("xlsx", _book(with_chart=False, charts_sheet_only_cells=True)), "xlsx", content, 2,
                              ["Chart 2 (Trend) was NOT written: Dataset f1b does not exist"])
    assert m["charts_requested"] == 2 and m["charts_written"] == 0 and m["native_charts"] == 0
    w = " | ".join(m["warnings"])
    assert "2 charts requested but 0 written" in w and "IGNORED (sheets[1] (Charts).charts)" in w and "`charts` argument" in w
    assert "sheet named 'Charts' holds NO chart" in w and "Dataset f1b does not exist" in w
    two = {"columns": ["a"], "rows": [["=A2*2"], ["=A3*2"]]}                                    # two '=' cells asked for, one real formula in the file
    assert any("written as TEXT" in x for x in manifest.with_request(manifest.manifest("xlsx", _book(False)), "xlsx", two, 0)["warnings"])
    ok = manifest.with_request(manifest.manifest("xlsx", _book()), "xlsx", None, 1, None)
    assert ok["charts_written"] == 1 and "warnings" not in ok


def test_a_claim_the_file_contradicts_is_a_finding_with_the_exact_difference():
    from daa import critique, manifest
    none = [{"file_name": "Billing_GP.xlsx", "manifest": manifest.manifest("xlsx", _book(with_chart=False))}]
    f = critique.run_deterministic({"answer": "The workbook Billing_GP.xlsx is ready. The charts were written to a Charts sheet. It has 5 sheets and three charts.", "files": none})
    by = {x["code"]: x for x in f}
    assert by["file_sheet_missing"]["severity"] == "block" and "its sheets are: Summary, Detail" in by["file_sheet_missing"]["text"]
    assert by["file_chart_missing"]["severity"] == "block" and "0 native chart" in by["file_chart_missing"]["text"]
    assert by["file_sheet_count"]["severity"] == "warn" and "5 sheets but it has 2" in by["file_sheet_count"]["text"]
    real = [{"file_name": "Billing_GP.xlsx", "manifest": manifest.manifest("xlsx", _book())}]
    assert manifest.claim_findings("Billing_GP.xlsx has 3 sheets and one chart on the Charts sheet; the **Summary** sheet lists every check.", real) == []
    assert manifest.claim_findings("No chart could be added to the workbook, and there is no Charts sheet.", none) == []          # saying so is not a claim
    off = manifest.claim_findings("The workbook has 4 charts.", real)
    assert off and off[0]["severity"] == "warn" and "holds 1 native chart" in off[0]["text"]


def test_other_kinds_are_counted_cheaply():
    from daa import manifest
    import docx
    import pptx
    d = docx.Document(); d.add_heading("Scope", 1); d.add_paragraph("text"); d.add_table(rows=2, cols=2)
    b = io.BytesIO(); d.save(b)
    m = manifest.manifest("docx", b.getvalue())
    assert m["headings"] == 1 and m["tables"] == 1 and m["images"] == 0
    p = pptx.Presentation()
    for _ in range(3):
        p.slides.add_slide(p.slide_layouts[5])
    b = io.BytesIO(); p.save(b)
    assert manifest.manifest("pptx", b.getvalue())["slides"] == 3
    h = manifest.manifest("html", b"<html><h1>A</h1><h2>B</h2><table></table><table></table><img src='x'><svg></svg></html>")
    assert (h["sections"], h["tables"], h["images"], h["svg"]) == (2, 2, 1, 1)
    assert manifest.manifest("csv", b"a,b\n1,2\n3,4\n") | {} == {"kind": "csv", "rows": 2, "columns": 2, "header_row": True, "size_bytes": 12, "read_back": True}


@pytest.fixture(scope="module")
def store_dir(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-truth"))
    from app.platform import store
    store._PATH = None
    store.init() if hasattr(store, "init") else None
    yield


def test_spectrums_report_writer_returns_the_manifest_and_file_info_reads_it_back(store_dir):
    from app.copilot import file_manifest
    from app.reports import agent_report
    r = agent_report.build("u1@cox.com", "DEV", "Probe of loads", "## Summary\n\nTwo findings.\n\n| A | B |\n|---|---|\n| 1 | 2 |", "xlsx",
                           charts=[{"kind": "bar", "title": "Loads", "x": ["a", "b"], "series": [{"name": "s", "data": [1, 2]}]}, {"title": "No data"}])
    m = r["manifest"]
    assert m["read_back"] and m["kind"] == "xlsx" and m["charts_requested"] == 2 and m["charts_written"] == r["charts"]
    assert any("Chart 2 (No data) was NOT drawn" in w for w in r["warnings"])
    back = file_manifest.of_report("u1@cox.com", r["report_id"])
    assert back["manifest"]["sheet_count"] == m["sheet_count"] and back["summary"].startswith("xlsx:")
    assert file_manifest.of_report("u1@cox.com", "Probe of loads")["report_id"] == r["report_id"]              # by title too
    with pytest.raises(ValueError):
        file_manifest.of_report("someone.else@cox.com", r["report_id"])                                        # only the owner's files
    pdf = agent_report.build("u1@cox.com", "DEV", "Loads", "## Summary\n\nText.", "pdf")
    assert pdf["manifest"]["pages"] >= 1


def test_file_info_is_a_real_tool_of_both_engines_and_open_whenever_a_file_tool_is():
    from app.copilot import claude_direct, intent_router as ir, step_labels, tool_registry as tr
    assert "file_info" in tr.tools("daa") and "file_info" in tr.tools("spectrum")
    assert "Read back" in step_labels.label("file_info", {"file": "Billing_GP.xlsx"})
    for engine in ("daa", "spectrum"):
        assert "file_info" in ir.denied_tools({"intent": "why", "build_document": False}, engine)             # nothing can be built: nothing to read back
        assert "file_info" not in ir.denied_tools({"intent": "report", "build_document": True}, engine)
        assert "file_info" not in ir.denied_tools({"intent": "followup", "build_document": False, "has_document": True}, engine)
    sp = claude_direct.system_prompt({"env": "DEV", "route": {"intent": "report", "build_document": True}, "limits": {}})
    assert "file_info" in sp and "manifest" in sp
    assert "file_info" not in claude_direct.system_prompt({"env": "DEV", "route": {"intent": "why", "build_document": False}, "limits": {}}).replace(ir.tools_note({"intent": "why", "build_document": False}, "spectrum"), "")


# ---------------------------------------------------------------- counts are not personal data

def test_a_count_named_like_a_personal_column_is_not_masked_and_real_values_still_are():
    from app.copilot import redact
    cols = ["REGION", "B2_PHONE", "N_EMAIL", "PHONE_NBR", "PHONE"]
    rows = [["E", 12, 3, "404-555-1234", 4045551234], ["W", 7, 0, "4045551235", 4045551236]]
    sql = "SELECT region, COUNT(DISTINCT phone_nbr) AS b2_phone, SUM(CASE WHEN email IS NULL THEN 1 ELSE 0 END) n_email, phone_nbr, phone FROM t GROUP BY region, phone_nbr, phone"
    out, hit = redact.mask_pii_rows(cols, rows, "PROD", actor="u1", sql=sql)
    assert hit == ["PHONE_NBR", "PHONE"]
    assert [r[1] for r in out] == [12, 7] and [r[2] for r in out] == [3, 0]                                  # the counts are left as they are
    assert all(str(r[3]).startswith("PHONE#") and str(r[4]).startswith("PHONE#") for r in out)             # raw PHONE_NBR, and a numeric column of 10-digit values named PHONE
    out2, hit2 = redact.mask_pii_rows(cols, rows, "PROD", actor="u1")                                       # without the SQL: judged by the values
    assert hit2 == ["PHONE_NBR", "PHONE"] and out2[0][1] == 12
    assert redact.mask_pii_rows(cols, rows, "DEV", actor="u1", sql=sql) == (rows, [])                        # PROD-only default kept


def test_min_max_and_ten_digit_values_under_an_alias_are_still_masked():
    from app.copilot import redact
    assert redact.mask_pii_rows(["B2_PHONE"], [[4045551234]], "PROD", "u1", sql="select max(phone) b2_phone from t")[1] == ["B2_PHONE"]      # MAX returns a real value
    assert redact.mask_pii_rows(["B2_PHONE"], [[4045551234]], "PROD", "u1")[1] == ["B2_PHONE"]                                              # a phone-shaped number, no SQL to say otherwise
    assert redact.mask_pii_rows(["B2_PHONE"], [[4045551234]], "PROD", "u1", sql="select count(*) b2_phone from t")[1] == []                  # a COUNT is a count, however large
    assert redact.mask_pii_rows(["PHONE_CNT"], [["a@b.com"]], "PROD", "u1", sql="select listagg(email) phone_cnt from t")[1] == ["PHONE_CNT"]
    k = redact.output_kinds("SELECT ROUND(100 * COUNT(email) / COUNT(*), 1) AS pct_email, MIN(ssn) first_ssn, cust_email FROM t")
    assert k == {"PCT_EMAIL": "stat", "FIRST_SSN": "value", "CUST_EMAIL": "value"}


# ---------------------------------------------------------------- trial files and superseded files are not deliverables

def test_probe_and_superseded_files_get_no_card_unless_the_answer_names_them():
    from app.copilot import deliverables as d
    assert d.is_probe("probe.xlsx") and d.is_probe("test_export.csv") and d.is_probe("tmp-2.pdf") and d.is_probe("scratch.xlsx")
    assert not d.is_probe("Contest results.xlsx") and not d.is_probe("Latest_Billing.xlsx") and not d.is_probe("Billing_GP_Third_Pass.xlsx")
    cards = [{"report_id": "daa-1", "title": "probe.xlsx", "format": "xlsx"}, {"report_id": "daa-2", "title": "Billing_v1.xlsx", "format": "xlsx"},
             {"report_id": "daa-3", "title": "Billing_GP.xlsx", "format": "xlsx"}, {"report_id": "daa-4", "title": "Notes.pdf", "format": "pdf"}]
    hid = {h["report_id"]: h["why"] for h in d.hidden_cards(cards, "The workbook Billing_GP.xlsx is attached.")}
    assert hid == {"daa-1": "a trial file the answer does not mention", "daa-2": "superseded by a later file of this run"}          # the PDF is another kind: kept
    assert d.hidden_cards(cards, "Files: probe.xlsx, Billing_v1.xlsx, Billing_GP.xlsx and Notes.pdf.") == []
    assert d.origin_note({"origin": "agent"}) == "built by the agent" and d.origin_note({"origin": "export"}) == "made from this answer"


def test_the_bridge_holds_a_probe_card_and_settles_the_files_at_the_end():
    from app.daa_bridge import engine

    class T:
        env, db = "DEV", "EDW"
    state = {}

    def made(name, fid):
        return list(engine.map_event({"type": "tool_result", "id": f"t{fid}", "name": "create_file", "ok": True,
                                      "file": {"file_id": fid, "file_name": name, "kind": "xlsx", "size_bytes": 10}}, T, state))
    assert not [e for e in made("probe.xlsx", 1) if e["type"] == "file"]                       # held: no card while the run goes on
    first = [e for e in made("Billing_GP.xlsx", 2) if e["type"] == "file"]
    assert first and first[0]["file"]["origin"] == "agent"
    again = [e for e in made("Billing_GP.xlsx", 3) if e["type"] == "file"]
    assert again[0]["replaces"] == "daa-2"                                                     # a rebuild under the same name replaces the earlier card
    assert list(engine._settle_files(state, "The workbook Billing_GP.xlsx is ready.")) == []   # the probe never gets a card
    state2 = {}
    list(engine.map_event({"type": "tool_result", "id": "t1", "name": "create_file", "ok": True, "file": {"file_id": 1, "file_name": "probe.xlsx", "kind": "xlsx"}}, T, state2))
    shown = list(engine._settle_files(state2, "I kept probe.xlsx as the sample you asked for."))
    assert [e["file"]["title"] for e in shown if e["type"] == "file"] == ["probe.xlsx"]        # the answer names it: shown after all


# ---------------------------------------------------------------- a brief that names its output file is a file request

BRIEF = """/detailed Third pass of the Billing Guiding Principles (GP) checks. Run ONLY the checks below and report each as PASS or FAIL with the count.
1. F1b month-end totals by bill cycle. Why do some cycles differ?
2. Duplicate invoices per account.
WORKBOOK Billing_GP_Third_Pass.xlsx
- Summary: one row per check (id, status, count, query id).
- One sheet per section 1 to 6 with the breakdowns; Samples; SQL with every query run.
- Charts: F1b month-end trend; failures by check.
Do not describe sheets or charts you could not confirm. END with a results table of every check."""


@pytest.mark.parametrize("q,name,fmt", [
    (BRIEF, "Billing_GP_Third_Pass.xlsx", "xlsx"),
    ("x " * 4000 + "\n" + BRIEF + "\n" + "y " * 4000, "Billing_GP_Third_Pass.xlsx", "xlsx"),                 # the file is named in the middle of a long brief
    (BRIEF.replace("WORKBOOK Billing_GP_Third_Pass.xlsx", "Output: Billing_GP_Third_Pass.xlsx"), "Billing_GP_Third_Pass.xlsx", "xlsx"),
    ("Run the six GP checks. DELIVERABLE: one Excel workbook Billing_GP.xlsx", "Billing_GP.xlsx", "xlsx"),
    ("Run the checks and save the results as gp_results.csv", "gp_results.csv", "csv"),
    ("Rerun the GP checks; results into Billing_GP_Fourth.xlsx", "Billing_GP_Fourth.xlsx", "xlsx"),
    ("billing_audit.pdf - sections: scope, findings, queries", "billing_audit.pdf", "pdf"),
    ("Check duplicates in billing for March.\nREPORT: findings by section with a results table", None, "pdf"),
    ("Profile EDW.ACCOUNT and put the results in a workbook with one sheet per column group", None, "xlsx"),
    ("Reconcile invoices vs payments for Q3; spreadsheet with a Summary sheet and native Excel charts", None, "xlsx"),
    ("Audit of null rates per table, with real charts and formulas", None, "xlsx"),
])
def test_a_message_that_names_its_output_file_or_describes_it_never_loses_the_file_tools(q, name, fmt):
    from app.copilot import intent_router as ir
    for engine in ("daa", "spectrum"):
        r = ir.classify(q, engine=engine)
        assert r["build_document"] is True and r["intent"] == "report", (r, q[:60])
        assert r.get("file_name") == name and r["file_format"] == fmt
        denied = ir.denied_tools(r, engine)
        assert "create_file" not in denied and "write_report" not in denied and "file_info" not in denied
    if name:
        assert name in ir.tools_note(ir.classify(q), "daa")


@pytest.mark.parametrize("q", ["why did Billing.xlsx load fail", "compare with the attached report.pdf", "what is in the attached mapping.xlsx?",
                               "how many rows are in the summary sheet of the attached workbook?", "the numbers in my spreadsheet do not match the warehouse, why?",
                               "is the count in Billing_GP.xlsx correct?", "do not build a workbook, just tell me the count", "why did the load drop yesterday",
                               "see https://x.example/files/report.pdf for the definition and tell me the count", "which job loads data from accounts.csv",
                               "the workbook is empty, what happened?", "what does the Charts sheet show?"])
def test_a_file_that_is_only_read_or_asked_about_is_not_a_file_request(q):
    from app.copilot import intent_router as ir
    assert ir.named_deliverable(q) is None and ir.classify(q)["build_document"] is False


def test_an_answer_that_could_not_build_the_file_gets_a_notice_with_the_reason_when_the_tools_were_withheld():
    from app.copilot import intent_router as ir
    why = {"intent": "why", "build_document": False}
    n = ir.withheld_file_notice(why, "daa", "All checks ran. The file tool is not available in this run, so no workbook was delivered.")
    assert n["code"] == "file_tools_withheld" and "withheld" in n["text"] and "a question about a cause" in n["text"] and "Build the workbook" in n["text"]
    assert ir.withheld_file_notice(why, "daa", "Row counts match on every day.") is None
    assert ir.withheld_file_notice({"intent": "report", "build_document": True}, "daa", "I could not build the workbook: the dataset was empty.") is None      # the tools were open
