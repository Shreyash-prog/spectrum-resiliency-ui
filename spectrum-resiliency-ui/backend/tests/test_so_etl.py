"""Requirement to code, SQL conversion, requirement-document updates, intents, and the MCP tools that expose them."""
import hashlib
import io
import json
import os
import zipfile

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

from app.copilot import deliver, doc_update, etl_platforms as ep, intent_router, methods, sql_tools  # noqa: E402


# ------------------------------------------------------------------ platform registry
def test_registry_is_complete():
    for want in ("informatica", "dbt", "databricks", "bigquery", "redshift", "glue", "snowflake", "oracle", "ansi", "airflow"):
        assert want in ep.PLATFORMS
    for k, p in ep.PLATFORMS.items():
        assert p["name"] and p["aliases"] and p["layout"] and p["conventions"], k
        assert set(p["required"]) <= set(p["layout"]), f"{k}: required files must be in the layout"
        assert set(p["layout"].values()) <= {"sql", "yaml", "json", "python", "text"}, k
        t = ep.template(k, "Customer Dim")
        assert t["files"] and all("{name}" not in f for f in t["files"]) and t["required"] and set(t["required"]) <= set(t["files"]), k
        assert ep.key_of(p["aliases"][0]) == k


def test_detect_platforms_and_dialect_names():
    assert ep.detect("build it on Databricks and also give me the dbt project")[0] == "databricks"
    assert "informatica" in ep.detect("PowerCenter mapping please") and ep.detect("no platform here") == []
    assert ep.dialect_of("BigQuery") == "bigquery" and ep.dialect_of("SQL Server") == "tsql" and ep.dialect_of("Athena") == "trino" and ep.dialect_of("klingon") is None


def test_project_check_flags_bad_files_and_missing_required():
    good = {"models/marts/cust.sql": "select * from {{ ref('stg_cust') }} where {% if is_incremental() %} load_dt > 1 {% else %} 1=1 {% endif %}",
            "models/schema.yml": "version: 2\nmodels:\n  - name: cust\n"}
    r = ep.check_project("dbt", good, "cust")
    assert r["ok"], r
    bad = {"models/marts/cust.sql": "select from from", "models/schema.yml": "a: [unclosed"}
    r = ep.check_project("dbt", bad, "cust")
    assert not r["ok"] and any(not f["ok"] for f in r["files"])
    assert ep.check_project("dbt", {"models/schema.yml": "a: 1"}, "cust")["missing_required"] == ["models/marts/cust.sql"]
    py = ep.check_file("glue", "glue/x_job.py", "def f(:\n  pass")
    assert not py["ok"] and "compile" in py["problems"][0]          # compiled, never executed


# ------------------------------------------------------------------ conversion
ORA = ("SELECT /*+ INDEX(a ix) */ NVL(a.x,0), DECODE(a.s,'A',1,0), my_udf(a.z), ROWNUM FROM acct a, cust c "
       "WHERE a.id=c.id(+) START WITH a.p IS NULL CONNECT BY PRIOR a.id=a.p;")


def test_conversion_converts_and_flags_what_it_cannot():
    r = sql_tools.convert(ORA, "oracle", "bigquery")
    assert "COALESCE" in r["sql"] and "CASE WHEN" in r["sql"]        # the mechanical part is done
    flagged = " | ".join(u["construct"] for u in r["unconverted"])
    for need in ("CONNECT BY", "(+) outer join", "ROWNUM", "optimizer hint", "my_udf"):
        assert need in flagged, (need, flagged)
    assert r["needs_review"] and all(u["action"] for u in r["unconverted"])


def test_conversion_never_drops_a_statement_silently():
    r = sql_tools.convert("SELECT 1 FROM dual; SELEC nonsense (((; SELECT 2 FROM dual", "oracle", "snowflake")
    assert len(r["statements"]) == 3 and r["statements"][1]["converted"] is False
    assert "SELEC nonsense" in r["sql"] and any(u["construct"] == "statement not converted" for u in r["unconverted"])
    assert r["ok"] is False


def test_conversion_clean_sql_has_nothing_to_review_and_unknown_dialect_is_refused():
    r = sql_tools.convert("SELECT a, SUM(b) FROM t GROUP BY a", "oracle", "databricks")
    assert r["ok"] and not r["needs_review"] and not r["unconverted"]
    assert sql_tools.convert("select 1", "oracle", "klingon")["ok"] is False


def test_validate_generated_sql():
    assert sql_tools.validate("select a from t; select b from u", "bigquery")["ok"]
    r = sql_tools.validate("select from from", "snowflake")
    assert not r["ok"] and "does not parse" in r["problems"][0]
    assert not sql_tools.validate("", "oracle")["ok"] and not sql_tools.validate("select 1", "klingon")["ok"]
    assert sql_tools.validate("MERGE INTO t USING s ON (t.id = s.id) WHEN MATCHED THEN UPDATE SET t.v = s.v", "oracle")["ok"]


# ------------------------------------------------------------------ document updates
def _docx(paras):
    import docx
    d = docx.Document()
    for p in paras:
        d.add_paragraph(p)
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def test_docx_update_is_a_new_file_with_tracked_changes_and_original_untouched(tmp_path):
    orig = _docx(["Load CUSTOMER into schema ODS nightly.", "Keep history for 7 years."])
    f = tmp_path / "req.docx"
    f.write_bytes(orig)
    before = hashlib.sha256(f.read_bytes()).hexdigest()
    r = doc_update.update("req.docx", orig, [{"find": "schema ODS", "replace": "schema EDW", "why": "target moved"}, {"after": "Keep history", "insert": "Late-arriving rows are reprocessed.", "why": "new rule"}])
    assert r["ok"] and r["file_name"] == "req_updated.docx" and r["data"] != orig
    assert hashlib.sha256(f.read_bytes()).hexdigest() == before and orig == f.read_bytes()      # the original is byte-identical
    with zipfile.ZipFile(io.BytesIO(r["data"])) as z:
        xml = z.read("word/document.xml").decode()
    assert "<w:ins " in xml and "<w:del " in xml and "schema EDW" in xml and "Insight Agent" in xml and "What changed" in xml
    assert xml.index("What changed") < xml.index("Load CUSTOMER")                               # the change list comes first
    assert len(r["changes"]) == 2


def test_docx_ambiguous_edit_asks_one_question_and_changes_nothing():
    orig = _docx(["The load runs daily.", "The extract runs daily too."])
    r = doc_update.update("r.docx", orig, [{"find": "daily", "replace": "hourly"}])
    assert not r["ok"] and "2 times" in r["needs_clarification"] and r["data"] is None
    assert doc_update.update("r.docx", orig, [{"find": "monthly", "replace": "x"}])["needs_clarification"].startswith("Edit 1: I could not find")
    assert doc_update.update("r.docx", orig, [{"find": "daily", "replace": "hourly", "occurrence": 2}])["ok"]


def _xlsx():
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Mapping"
    ws.append(["Target Table", "Target Column", "Transformation"])
    ws.append(["CUSTOMER", "CUST_ID", "id"])
    ws.append(["CUSTOMER", "NAME", "upper(nm)"])
    ws.append(["ORDERS", "NAME", "x"])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_xlsx_update_edits_a_copy_and_adds_a_changes_sheet():
    from openpyxl import load_workbook
    orig = _xlsx()
    r = doc_update.update("map.xlsx", orig, [{"sheet": "Mapping", "match": {"Target Table": "CUSTOMER", "Target Column": "NAME"}, "set": {"Transformation": "initcap(nm)"}, "why": "business rule"},
                                             {"sheet": "Mapping", "cell": "A4", "value": "ORDER_HDR", "why": "renamed"}])
    assert r["ok"] and r["file_name"] == "map_updated.xlsx"
    wb = load_workbook(io.BytesIO(r["data"]))
    assert wb.sheetnames[0] == "Changes" and wb["Mapping"]["C3"].value == "initcap(nm)" and wb["Mapping"]["A4"].value == "ORDER_HDR"
    rows = [[c.value for c in row] for row in wb["Changes"].iter_rows(min_row=2, max_row=3)]
    assert rows[0][3] == "upper(nm)" and rows[0][4] == "initcap(nm)" and rows[1][3] == "ORDERS"
    assert load_workbook(io.BytesIO(orig))["Mapping"]["C3"].value == "upper(nm)"              # the original workbook bytes still say the old thing


def test_xlsx_ambiguous_match_asks_and_unsupported_type_is_refused():
    r = doc_update.update("m.xlsx", _xlsx(), [{"sheet": "Mapping", "match": {"Target Column": "NAME"}, "set": {"Transformation": "z"}}])
    assert not r["ok"] and "2 rows" in r["needs_clarification"]
    assert doc_update.update("m.xlsx", _xlsx(), [{"sheet": "Nope", "cell": "A1", "value": 1}])["needs_clarification"].startswith("Edit 1: which sheet")
    assert "docx" in doc_update.update("m.pdf", b"x", [{"find": "a", "replace": "b"}])["needs_clarification"]


# ------------------------------------------------------------------ intents
@pytest.mark.parametrize("q,kw,want", [
    ("convert this Oracle SQL to BigQuery", {}, "convert_sql"),
    ("Translate the attached query for Snowflake", {}, "convert_sql"),
    ("Update the requirement document: change the schema of CUSTOMER to EDW", {"has_attachment": True}, "update_requirement"),
    ("Write the dbt model for the attached requirement", {}, "generate_pipeline"),
    ("Generate Informatica mapping logic from the mapping sheet", {}, "generate_pipeline"),
    ("Create a Databricks pipeline for the S2T mapping", {}, "generate_pipeline"),
    ("DATA-412 how should we implement this? give me a solution", {}, "jira_solution"),
    ("Summarise DATA-412", {}, "lookup"), ("Which Jira tickets are open?", {}, "lookup"),
    ("build a pdf report of failures", {}, "report"), ("update the report with this", {"has_report": True}, "report"), ("why did the load drop", {}, "why"),
])
def test_new_intents_route_and_old_ones_do_not_move(q, kw, want):
    r = intent_router.classify(q, **kw)
    assert r["intent"] == want and (r["build_document"] is (want == "report"))


def test_code_intents_get_their_own_method():
    for i in intent_router.CODE_INTENTS:
        b = methods.block("anything at all here please", i)
        assert methods.METHODS[i][0] in b
    assert "deliver_project" in methods.block("x", "generate_pipeline") and "ONE question" in methods.block("x", "update_requirement")


# ------------------------------------------------------------------ MCP tools, in process
class _Srv:
    def __init__(self):
        self.tools = {}

    def tool(self, name=None, description=""):
        def wrap(fn):
            self.tools[name or fn.__name__] = fn
            return fn
        return wrap


@pytest.fixture(scope="module")
def tools(tmp_path_factory):
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    saved = {k: os.environ.get(k) for k in ("SO_MCP_ACTOR", "SO_MCP_ENV")}
    os.environ["SO_MCP_ACTOR"], os.environ["SO_MCP_ENV"] = "admin@cox.com", "DEV"        # the tools read their caller from the environment, as in the MCP child process
    from fastapi.testclient import TestClient
    from app.platform import secrets, store
    store._PATH = None
    secrets.reset_cache()
    from app.unified import app
    from app.copilot import mcp_server
    with TestClient(app) as cl:
        h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
        assert cl.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": "Spectrum!Demo2026"}, headers=h).status_code == 200
        cl.headers.update(h)
        srv = _Srv()
        mcp_server.register(srv, {"actor": "admin@cox.com", "env": "DEV", "connection": None})
        try:
            yield srv.tools, cl
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def test_snapshot_convert_oracle_to_bigquery_returns_code_and_a_conversion_report(tools):
    t, _ = tools
    out = json.loads(t["convert_sql"](ORA, "Oracle", "BigQuery"))
    assert "COALESCE" in out["sql"] and out["needs_review"] and {"CONNECT BY / START WITH", "ROWNUM"} <= {u["construct"] for u in out["unconverted"]}
    assert out["target_dialect"] == "BigQuery" and out["note"].startswith("Every item")


def test_tools_validate_template_and_deliver(tools):
    t, cl = tools
    v = json.loads(t["validate_generated_sql"]("DELETE FROM x WHERE 1=1", "oracle"))
    assert v["ok"] and v["guard"][0]["read_only_ok"] is False                # allowed as output, but the guard says it would not run here
    assert json.loads(t["validate_generated_sql"]("SELECT 1 FROM DUAL", "snowflake"))["ok"]
    assert "dbt" in json.loads(t["platform_template"]())["platforms"]
    tpl = json.loads(t["platform_template"]("databricks", "orders"))
    assert "sql/orders.sql" in tpl["files"] and tpl["note"].startswith("Output only")
    assert json.loads(t["platform_template"]("cobol"))["ok"] is False
    r = json.loads(t["deliver_project"]("Orders on dbt", {"models/marts/orders.sql": "select 1 as id", "models/schema.yml": "version: 2\nmodels:\n  - name: orders\n"}, "dbt", "orders", "Assumes ORDER_ID is unique."))
    assert r["ok"] and r["format"] == "zip" and "README.md" in r["files"]
    got = cl.get(r["url"])
    assert got.status_code == 200 and got.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(got.content))
    assert "never been run" in z.read("README.md").decode() or "not run" in z.read("README.md").decode()
    bad = json.loads(t["deliver_project"]("Bad", {"models/marts/orders.sql": "select from from"}, "dbt", "orders"))
    assert bad["ok"] is False and bad["checks"]["missing_required"] == ["models/schema.yml"] and not bad["checks"]["files"][0]["ok"]


def test_deliver_refuses_unsafe_paths_and_requirement_tool_has_no_jira_write(tools):
    t, _ = tools
    for p in ("../evil.sql", "a/../../b.sql", "a b.sql", "x;rm.sql"):
        out = json.loads(t["deliver_project"]("x", {p: "select 1"}))
        assert "error" in out and "Not an allowed file path" in out["error"], p
    out = json.loads(t["deliver_project"]("x", {"/etc/passwd": "select 1"}))                   # an absolute path is made relative, inside the zip
    assert "etc/passwd" in out["files"] and not any(f.startswith("/") for f in out["files"])
    with pytest.raises(ValueError):
        deliver.clean_files({})
    assert not any("jira" in n and any(w in n for w in ("create", "update", "comment", "transition", "edit")) for n in t)
    assert "jira_deep_dive" in t and "update_requirement_document" in t and "requirement_extract" in t


def test_requirement_extract_from_pasted_text(tools):
    t, _ = tools
    r = json.loads(t["requirement_extract"](None, "Customer rows must be loaded nightly. Name is derived from the first and last name. Nice weather today."))
    rules = [x["rule"] for x in r["rules"]]
    assert len(rules) == 2 and any("nightly" in x for x in rules)
