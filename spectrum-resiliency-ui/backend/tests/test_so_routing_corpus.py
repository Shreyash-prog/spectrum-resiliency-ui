"""A regression corpus for the message router: does the message ask for a FILE (build_document), and what kind of message is it otherwise?

Each row is (message, build_document, intent-or-None, flags). `flags` may contain "history" (an earlier answer exists), "report" (an earlier report exists)
and "attach" (a file is attached). The expectation is what a careful person would say the message asks for. Requests for a file in any phrasing are True;
negations ("do not send me a pdf"), mentions ("the excel logic", "the document count"), questions about files ("what is an html report?") and statements about
what the person can do themselves are False. Long pasted briefs are judged by their request, not by the words they happen to contain.
"""
import time

import pytest

from app.copilot import intent_router as ir

RCA_BRIEF = ("/detailed Please perform a detailed root cause analysis for the customer and product listed below to understand why the surcharge exists in the ICOMS source data "
             "(ALL_CUSTOMER_SERVICES@PSTAGE.WORLD) but is not reflected in EDW.CUSTOMER_PRODUCT_FACT. Source System (ICOMS): ALL_CUSTOMER_SERVICES@PSTAGE.WORLD Target Table: "
             "EDW.CUSTOMER_PRODUCT_FACT Customer Details: Customer Key: 3508509 Product Key: 15592 Site ID: 132 Account Number: 1898902 Customer Service Occurrence Number: 1 "
             "Analysis Required: Validate that the surcharge exists in ALL_CUSTOMER_SERVICES@PSTAGE.WORLD. Trace the data through all intermediate staging, transformation, and EDW layers. "
             "Identify the exact ETL step, business rule, join condition, filter, mapping, or aggregation logic that prevented the surcharge from being populated. Compare historical records "
             "from July 2026 onward. Quantify any impact on billing, reporting, downstream data marts, and business reporting. Expected Deliverable: A detailed HTML report focused exclusively "
             "on this customer and product, including: Executive Summary Source-to-Target Data Lineage Historical Trend Analysis Root Cause Analysis Business Impact Assessment Recommended "
             "Remediation and Prevention Actions Objective: Determine exactly why the surcharge present in ICOMS was not carried through to EDW.CUSTOMER_PRODUCT_FACT.")
RCA_NO_DELIVERABLE = RCA_BRIEF.split("Expected Deliverable:")[0] + "Objective: Determine exactly why the surcharge present in ICOMS was not carried through."
JIRA_BRIEF = ("Team, we need immediate attention on this issue. Jira issues created yesterday for the BIDAY1RPT feed: which of them mention the S3 upload, are still open, and what is the status "
              "of each? Please list the issue keys, the reporter and the priority, and tell me which one is the oldest.")
ETL_PASTE = ("Write the AWS Glue job for this requirement: load CHARTER.CUSTOMER_PRODUCT_FACT incrementally by SNAPSHOT_DT from the source staging table STG.ICOMS_CUSTOMER_SERVICES, "
             "apply the surcharge rule when SERVICE_CATEGORY_CODE is in (27101, 27804), and write Parquet to S3. Deliverable: the Glue script, the SQL and a README.")
SQL_PASTE = "SELECT TIME_KEY, COUNT(*) FROM EDW.CUSTOMER_PRODUCT_FACT WHERE PRODUCT_KEY = 15592 GROUP BY TIME_KEY ORDER BY 1"

H, R, A = "history", "report", "attach"

REQUESTS = [
    # plain requests, many phrasings
    "give me a pdf", "send me a pdf", "I want the html", "I need an excel", "export this to excel", "export it as a pdf", "export this as csv", "download as csv", "download the report",
    "create an executive report", "generate a report for the CFO", "build a report of incidents for last month", "make a pdf of this", "make it a word doc", "turn this into slides",
    "turn it into a powerpoint", "convert this to excel", "save this as a pdf", "give me a document I can download", "give me a downloadable file", "send me the excel of all the numbers above",
    "please provide the pdf", "provide an html report", "prepare a presentation for the steering group", "draft a one-pager for the team", "write up the findings as a document",
    "I want the html with all the answers it gave a detailed html document", "give me the detailed pdf document", "I need the report as a spreadsheet", "can I get the report of last week",
    "can you send me a pdf of this", "could you export this to excel", "could you make a word document out of it", "would you create a powerpoint deck of the findings",
    "may I have the excel file", "can I download this as a pdf", "can you generate the report in html", "please give me the workbook", "email-ready pdf please",
    "I'd like the output as an excel workbook", "I want to download the full result as a spreadsheet", "get me the pdf of the lineage", "grab the report as a pdf",
    "Export as PDF or Excel", "Create an executive report", "Export this answer as a PDF report", "Show me the answer as a pdf", "one-pager for the exec team please",
    "generate a deck", "build the slides", "make slides from this analysis", "produce a word file of the root cause", "hand me the excel", "let me have the pdf",
    "print this to pdf", "dump it to a csv", "send me a csv of the failed jobs", "give me the csv", "I need a pdf copy", "create a workbook with one sheet per table",
    "Can you please tell in a tabular format for every column what is the Business requirement and give a document which I can download",
    "tell me the failed tables and give me a downloadable excel", "list the rejected rows and also send me an excel of them",
    "what are the top 5 customers by surcharge? and export that to excel", "How many late loads were there and then give me a pdf",
    "pdf", "excel", "html", "as pdf", "in excel please", "word", "slides", "csv please", "pdf please", "as a pdf", "powerpoint",
    # foreign language
    "dame el informe en pdf", "dame el reporte en excel", "envíame el informe en pdf", "necesito el reporte en excel", "quiero el documento en word", "pdf bitte", "schick mir die Excel-Datei",
    "gib mir den Bericht als PDF", "ich brauche einen Bericht", "erstelle ein Dokument mit den Ergebnissen", "envoie-moi le rapport", "donne-moi le fichier excel", "j'ai besoin d'un rapport en pdf",
    # long briefs that specify the deliverable
    RCA_BRIEF, JIRA_BRIEF + " Expected Deliverable: an Excel workbook with one row per issue.", "Analyse the failed loads of last week. Deliverable: a PDF report with charts.",
    "Please review the mapping and the logs. Expected output: an HTML document with a timeline.",
]
EDITS_AFTER_A_REPORT = [
    "add a section on lineage", "add a section about the Athena failure", "update the report", "change the chart to a bar chart", "include the queries", "include the SQL in an appendix",
    "rename the title to Surcharge RCA", "fix the diagram", "make it shorter", "make it more detailed", "add the lineage", "put it in the report", "rebuild", "regenerate", "regenerate it",
    "also add the business impact", "also add a table of the monthly surcharge", "remove the impact section", "remove the second chart", "delete the appendix", "reorder the sections",
    "move the summary to the top", "shorten the executive summary", "expand the root cause section", "translate the report to Spanish", "change the colours to match the theme",
    "replace the title with the customer name", "add a timeline", "add the remediation steps to the document", "please add a section for prevention", "can you add a chart of amount charged",
    "could you include the Q-ids next to each finding", "now add the downstream marts", "then rename the sections", "and fix the typo in the title", "redo the chart with the 90 day window",
    "append the query list", "insert a KPI row at the top", "add this to the report", "put that in the document", "update the pdf with these numbers", "make the title bigger",
    "añade una sección de linaje", "agrega un gráfico", "füge einen Abschnitt hinzu", "ajoute une section sur le lineage",
]
NOT_EDITS_AFTER_A_REPORT = [
    "don't add a section on lineage", "do not change the chart", "please don't update the report yet", "no need to rebuild it", "without changing the title, just answer",
    "why was the section removed?", "what is in the appendix?", "how many pages is the report?", "when was the report built?", "which charts does it have?",
    "add a filter for site 132 and rerun the query", "add the customer key to the where clause", "remove the duplicates from the result", "change the date window to 60 days and count again",
    "is the title long?", "explain the root cause section", "who requested the report?", "can you explain the chart?", "what does the lineage section say?",
]
REQUESTS_FLAGGED = [
    ("update the report with the new numbers", (H, R)), ("refresh the report", (H, R)), ("rebuild the report", (H, R)), ("regenerate it with the latest data", (H, R)),
    ("add this to the report", (H, R)), ("a new version of the report please", (H, R)), ("update the pdf", (H, R)), ("redo the excel with the 60 day window", (H, R)),
]
NOT_REQUESTS = [
    # negations
    "please do not send me a pdf, just answer in chat", "don't give me a report, just the count", "no excel please, show it here", "without a document, just tell me",
    "I don't want a pdf, only the numbers", "do not create a report", "no report needed, answer here", "skip the pdf and show me the rows", "never mind the excel, how many rows are there",
    "don't export anything, just list the tables", "please do not generate a document", "not a report, just a quick check of the status", "no need for a pdf, the chat answer is enough",
    "instead of a report, give me the three numbers", "rather than an excel, show the result in chat", "stop sending me pdfs, I read them in the chat",
    "no me envíes el pdf, solo dime el número", "bitte keine Excel-Datei, nur die Zahl", "pas de rapport, juste le résultat",
    # mentions of file words that are not requests
    "share the excel logic with me", "I want to understand the excel logic in the S2TM", "get me the document count", "provide the excel feed table name", "Need the pdf generation job status",
    "how many documents are in the schema?", "show me the report table row count", "which tables feed the report mart?", "what is the status of the pdf generation job?",
    "the excel feed did not arrive, which file transfer failed?", "list the workbook names in the S3 folder", "tell me the name of the csv file the job writes",
    "what columns does the report table have?", "count the documents loaded yesterday", "is the excel load job running?", "how long does the pdf export job take?",
    "the document table has 3 million rows, is that normal?", "what is the schema of the slides table?", "show the failures of the report generation job",
    # questions about files and downloads
    "what is an html report?", "how does the pdf export work?", "why is the excel download slow", "can you explain how the pdf export works?", "why is the excel download slow?",
    "Is the data for download ready?", "is the report ready?", "where is the pdf stored?", "how many reports were generated yesterday?", "when was the last excel exported?",
    "which format is the export in?", "does the export include the header row?", "how are the csv files named?", "what is in the done file?", "explain why customers can't download invoices as pdf",
    "why did the report job fail?", "who generated the last report?", "what does the executive report contain?", "how do I download the file from S3?", "do we keep the pdf for two days?",
    # statements about the person's own ability / plans
    "so we can download it later, how many rows are there?", "I can download it myself, just tell me the table name", "I will download the csv from S3, what is the path?",
    "we can export that ourselves, which table should we read?", "I already have the pdf, what does section 3 mean?", "the excel I downloaded is empty, why?",
    # ordinary questions and lookups
    "how many rows were loaded yesterday?", "list the late loads", "what is the status of the BIDAY1RPT feed?", "show me today's health summary", "why is the surcharge missing for customer 3508509?",
    "compare this week with last week", "what changed since last month?", "which column holds the surcharge?", "where does CUST_ID come from?", "count the failed jobs",
    "what is the total amount charged for product 15592?", "top 10 customers by amount", "is there a Jira issue for this?", "are there any open incidents?",
    "hello", "thanks", "ok", "yes", "continue", "why?", "and the other one?", "explain the last answer", "what do you mean?",
    SQL_PASTE, "select * from edw.customer_product_fact where rownum <= 5", "with x as (select 1 a from dual) select * from x",
    RCA_NO_DELIVERABLE, JIRA_BRIEF,
]
NOT_REQUESTS_FLAGGED = [
    ("why was it dropped?", (H,)), ("and last month?", (H,)), ("what about the other customer?", (H,)), ("the same for QA", (H,)), ("how is that calculated?", (H,)),
    ("can you explain the excel logic again?", (H, R)), ("do not rebuild the report", (H, R)), ("don't update the pdf yet, first check the numbers", (H, R)), ("why did the report change?", (H, R)),
]
OTHER_INTENTS = [
    (ETL_PASTE, "generate_pipeline"), ("generate a dbt model from the attached mapping, on Snowflake", "generate_pipeline"), ("write the AWS Glue job for this requirement", "generate_pipeline"),
    ("convert this Oracle query to BigQuery SQL", "convert_sql"), ("translate the SQL to Snowflake", "convert_sql"),
    ("categorize the tables in the CHARTER schema by sensitivity", "domain_categorise"), ("which columns are PII?", "domain_categorise"),
    ("design a data model for subscriber churn", "model_design"), ("create a star schema for the sales mart", "model_design"),
    ("update the attached requirement document: change the target schema of CUSTOMER to EDW", "update_requirement"),
]


@pytest.mark.parametrize("q", REQUESTS)
def test_these_ask_for_a_file(q):
    r = ir.classify(q)
    assert r["build_document"] is True and r["intent"] in ("report", "standalone_report"), (q[:80], r["intent"], r["build_document"])


@pytest.mark.parametrize("q,flags", REQUESTS_FLAGGED)
def test_these_ask_for_a_file_after_an_earlier_answer(q, flags):
    r = ir.classify(q, has_history=H in flags, has_report=R in flags)
    assert r["build_document"] is True, (q, r)


@pytest.mark.parametrize("q", NOT_REQUESTS)
def test_these_do_not_ask_for_a_file(q):
    for hist in (False, True):
        r = ir.classify(q, has_history=hist)
        assert r["build_document"] is False, (q[:80], hist, r["intent"])


@pytest.mark.parametrize("q,flags", NOT_REQUESTS_FLAGGED)
def test_these_do_not_ask_for_a_file_after_an_earlier_answer(q, flags):
    r = ir.classify(q, has_history=H in flags, has_report=R in flags)
    assert r["build_document"] is False, (q, r["intent"])


@pytest.mark.parametrize("q,intent", OTHER_INTENTS)
def test_code_and_modelling_requests_keep_their_own_intent(q, intent):
    r = ir.classify(q, has_attachment=intent == "update_requirement")
    assert r["intent"] == intent, (q[:60], r["intent"])


def test_the_rca_brief_gets_the_file_tools_and_no_portfolio_playbook():
    r = ir.classify(RCA_BRIEF)
    assert r["build_document"] is True
    denied = set(ir.denied_tools(r, "daa"))
    assert "build_document" not in denied and "plan_document" not in denied and "update_document" not in denied and "run_query" not in denied
    assert "build_document" in set(ir.denied_tools(ir.classify(RCA_NO_DELIVERABLE), "daa"))


def test_a_long_message_is_classified_quickly():
    """A pasted brief of 20k characters must not stall the request (no catastrophic backtracking)."""
    for text in ("blah blah " * 2000, ("Please do not send me a pdf. " * 700), RCA_BRIEF * 40, "a" * 20000, ("export this to excel " * 1000)):
        t = time.perf_counter()
        ir.classify(text)
        assert (time.perf_counter() - t) < 0.05, (text[:30], time.perf_counter() - t)


def test_the_corpus_is_big_enough():
    n = len(REQUESTS) + len(REQUESTS_FLAGGED) + len(NOT_REQUESTS) + len(NOT_REQUESTS_FLAGGED) + len(OTHER_INTENTS)
    assert n >= 200, n


@pytest.mark.parametrize("q", [
    "how is the ETL pipeline for orders loaded, and what is the design of the transformation?",
    "explain the design of the Glue job that loads CUSTOMER_PRODUCT_FACT",
    "what was the design decision behind the incremental load in the dbt model?",
])
def test_questions_about_an_existing_pipeline_are_not_a_request_for_new_code(q):
    r = ir.classify(q)
    assert r["intent"] != "generate_pipeline" and r["build_document"] is False, (q, r["intent"])


@pytest.mark.parametrize("q", EDITS_AFTER_A_REPORT)
def test_edits_to_an_existing_report_get_the_document_tools(q):
    r = ir.classify(q, has_history=True, has_report=True)
    assert r["build_document"] is True and r["intent"] == "report", (q, r["intent"], r["build_document"])
    assert "update_document" not in ir.denied_tools(r, "daa") and "write_report" not in ir.denied_tools(r, "spectrum")


@pytest.mark.parametrize("q", NOT_EDITS_AFTER_A_REPORT)
def test_negations_questions_and_data_edits_after_a_report_do_not_ask_for_a_document(q):
    r = ir.classify(q, has_history=True, has_report=True)
    assert r["build_document"] is False, (q, r["intent"])


@pytest.mark.parametrize("q", ["add a section on lineage", "change the chart to a bar chart", "include the queries", "rename the title to Surcharge RCA", "fix the diagram", "make it shorter",
                               "add the lineage", "also add the business impact", "remove the impact section", "reorder the sections"])
def test_without_an_existing_report_an_edit_phrase_is_not_a_document_request(q):
    assert ir.classify(q, has_history=True, has_report=False)["build_document"] is False, q


def test_safety_net_a_question_after_a_report_still_has_the_edit_tools():
    """Real run: 'update_document -> No such tool available' on a follow-up classified as a question in a conversation that already held a report."""
    r = {"intent": "followup", "build_document": False, "has_document": True}
    daa = set(ir.denied_tools(r, "daa"))
    for must_stay_open in ("update_document", "add_chart", "add_diagram", "add_code", "write_section", "remove_block", "get_document", "document_feedback", "build_document", "build_report"):
        assert must_stay_open not in daa, must_stay_open
    for new_document in ("plan_document", "propose_document", "plan_report", "create_file", "deliver_project"):
        assert new_document in daa, new_document
    assert "write_report" not in set(ir.denied_tools(r, "spectrum")) and "executive_report" in set(ir.denied_tools(r, "spectrum"))
    # no report in the conversation: nothing changes
    assert "update_document" in set(ir.denied_tools({"intent": "followup", "build_document": False}, "daa"))


def test_the_edit_tool_lists_are_real_tools():
    assert set(ir.DAA_EDIT_TOOLS) <= set(ir.DAA_DOCUMENT_TOOLS) and set(ir.SPECTRUM_EDIT_TOOLS) <= set(ir.SPECTRUM_DOCUMENT_TOOLS)


def test_history_that_delivered_a_document_is_recognised():
    turns = [{"role": "user", "text": "give me the pdf"},
             {"role": "assistant", "text": "I rebuilt the detailed PDF. [report.pdf PDF · generated from current evidence](http://x:8100/api/v1/copilot/daa/files/22)"}]
    assert ir.history_has_document(turns)
    assert ir.history_has_document([{"role": "assistant", "text": "The PDF is ready: surcharge.pdf. Download it before it is deleted."}])
    assert not ir.history_has_document([{"role": "user", "text": "build a report of this"}, {"role": "assistant", "text": "Here are the numbers: 3 late loads."}])
    assert not ir.history_has_document([])
