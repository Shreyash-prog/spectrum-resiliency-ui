"""Data modeling: persona and domain skills, the model JSON, classification, ERD drawing, and every export format (open formats, DDL per dialect, tool packs,
documents). Output only: the default path writes nothing to disk."""
import asyncio
import csv
import io
import json
import os
import re
import zipfile

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_HOUSEKEEPING"] = "0"

from app.copilot import intent_router, skills
from app.copilot.modeling import classify, erd, export as X, model as M

NEW_SKILLS = ["senior-domain-modeler", "senior-data-engineer", "senior-data-scientist", "domain-telco", "domain-financial-services", "domain-insurance", "domain-healthcare", "domain-categorisation"]
EX = {"document": {"name": "x.xlsx"}, "rules": [], "mapping_rows": [
    {"target_schema": "EDW", "target_table": "CUSTOMER", "target_column": "CUST_ID", "target_type": "NUMBER(10)", "key": "Y", "source_schema": "STG", "source_table": "SRC_CUST", "source_column": "ID"},
    {"target_schema": "EDW", "target_table": "CUSTOMER", "target_column": "EMAIL", "target_type": "VARCHAR2(80)", "nullable": "Y", "transformation": "lower(email)"},
    {"target_schema": "EDW", "target_table": "CUSTOMER", "target_column": "OPEN_DT", "target_type": "DATE", "nullable": "Y"},
    {"target_schema": "EDW", "target_table": "ACCOUNT", "target_column": "ACCT_ID", "target_type": "NUMBER", "key": "Y"},
    {"target_schema": "EDW", "target_table": "ACCOUNT", "target_column": "CUST_ID", "target_type": "NUMBER(10)", "nullable": "N"},
    {"target_schema": "EDW", "target_table": "ACCOUNT", "target_column": "BALANCE", "target_type": "NUMBER(12,2)", "nullable": "Y"}]}


@pytest.fixture(scope="module")
def mdl():
    return M.from_requirements(EX, "Customer model", "telco")


def test_new_skills_exist_load_and_are_in_the_index():
    reg = {r["name"] for r in skills.registry()}
    for n in NEW_SKILLS:
        assert n in reg
        r = skills.load(n)
        assert r["ok"] and "## Steps" in r["skill"] and "## Output contract" in r["skill"] and "## Pitfalls" in r["skill"]
    for n in ("domain-telco", "domain-financial-services", "domain-insurance", "domain-healthcare"):
        t = skills.load(n)["skill"]
        assert "catalog of the connection wins" in t and "Reference only" in t
    assert "TM Forum" in skills.load("domain-telco")["skill"] and "FIBO" in skills.load("domain-financial-services")["skill"]
    assert "ACORD" in skills.load("domain-insurance")["skill"] and "FHIR" in skills.load("domain-healthcare")["skill"]
    assert "export_model" in skills.load("senior-domain-modeler")["skill"] or "model_from_catalog" in skills.load("senior-domain-modeler")["skill"]
    assert len(skills.index("agent")) <= skills.INDEX_MAX_CHARS + 400


def test_model_is_valid_and_has_keys_relationships_and_classification(mdl):
    assert M.validate(mdl) == []
    names = {e["name"] for e in mdl["entities"]}
    assert names == {"CUSTOMER", "ACCOUNT"}
    rel = mdl["relationships"][0]
    assert (rel["from"], rel["to"], rel["inferred"]) == ("CUSTOMER", "ACCOUNT", True) and rel["from_attr"] == ["CUST_ID"]
    cust = next(e for e in mdl["entities"] if e["name"] == "CUSTOMER")
    email = next(a for a in cust["attributes"] if a["name"] == "EMAIL")
    assert email["classification"] == "restricted" and "contact" in email["tags"] and cust["classification"] == "restricted"
    assert next(a for a in cust["attributes"] if a["name"] == "CUST_ID")["key"] == "pk"
    assert next(a for a in next(e for e in mdl["entities"] if e["name"] == "ACCOUNT")["attributes"] if a["name"] == "CUST_ID")["key"] == "fk"
    assert {s["name"] for s in mdl["subject_areas"]}


def test_model_validation_catches_broken_models(mdl):
    bad = json.loads(json.dumps(mdl))
    bad["relationships"].append({"from": "NOPE", "to": "ACCOUNT"})
    bad["entities"].append({"name": "CUSTOMER", "attributes": []})
    bad["entities"][0]["attributes"][0]["key"] = "weird"
    errs = M.validate(bad)
    assert any("unknown entity" in e for e in errs) and any("Duplicate entity" in e for e in errs) and any("key" in e for e in errs)
    with pytest.raises(X.ExportError):
        X.export(bad, "mermaid")


def test_classification_is_labelled_and_conservative():
    assert classify.column_class("SSN")["class"] == "restricted" and classify.column_class("SSN")["label"] == "inferred"
    c = classify.column_class("CUST_NOTE", "Holds the customer's email address for contact")
    assert c["class"] == "restricted" and c["confidence"] in ("medium", "high")
    assert classify.column_class("STATUS_CD")["label"] == "open" and classify.column_class("STATUS_CD")["class"] == "internal"
    assert classify.table_area("CUSTOMER_ACCOUNT", "", ["CUST_ID"], "telco")["area"] in ("Party and customer", "Account and agreement")
    assert classify.table_area("CDR_DAILY", "call detail records", [], "telco")["area"] == "Usage and events"
    assert classify.table_area("ZZQQ", "", [])["label"] == "open"


def test_erd_svg_and_png(mdl):
    import xml.dom.minidom as dom
    for lvl in ("conceptual", "logical"):
        dom.parseString(erd.svg(mdl, lvl))
    assert erd.png(mdl)[:8] == b"\x89PNG\r\n\x1a\n"
    big = {"name": "big", "entities": [{"name": f"E{i}", "attributes": [{"name": "ID", "key": "pk", "nullable": False, "type": "NUMBER"}]} for i in range(60)], "relationships": []}
    assert erd.layout(big)["drawn"] == erd.MAX_DRAWN and "Showing 40 of 60" in erd.svg(big)


def test_open_text_formats_parse(mdl):
    mm = X.mermaid(mdl)
    assert mm.startswith("erDiagram") and re.search(r"CUSTOMER \|\|--\|\{ ACCOUNT : ", mm) and "NUMBER_10 CUST_ID PK" in mm
    pu = X.plantuml(mdl)
    assert pu.startswith("@startuml") and pu.strip().endswith("@enduml") and "CUSTOMER ||--|{ ACCOUNT" in pu
    db = X.dbml(mdl)
    assert "Table EDW.CUSTOMER {" in db and re.search(r"Ref: EDW\.ACCOUNT\.CUST_ID > EDW\.CUSTOMER\.CUST_ID", db) and db.count("{") == db.count("}")
    from jsonschema import Draft202012Validator
    js = X.json_schema(mdl)
    Draft202012Validator.check_schema(js)
    Draft202012Validator({"$ref": "#/$defs/CUSTOMER", "$defs": js["$defs"]}).validate({"CUST_ID": 1, "EMAIL": "a@b.c", "OPEN_DT": "2026-01-02"})
    assert js["$defs"]["CUSTOMER"]["properties"]["CUST_ID"]["type"] in ("integer", "number") and js["$defs"]["CUSTOMER"]["properties"]["EMAIL"]["maxLength"] == 80
    oa = X.openapi(mdl)
    assert oa["openapi"].startswith("3.") and "CUSTOMER" in oa["components"]["schemas"] and oa["paths"] == {}
    import yaml
    d = yaml.safe_load(X.dbt_sources(mdl))
    cols = {c["name"]: c for t in d["sources"][0]["tables"] for c in t["columns"] if t["name"] == "customer"}
    assert "unique" in cols["cust_id"]["tests"] and "not_null" in cols["cust_id"]["tests"]
    acct = {c["name"]: c for t in d["sources"][0]["tables"] for c in t["columns"] if t["name"] == "account"}
    assert any(isinstance(x, dict) and "relationships" in x for x in acct["cust_id"]["tests"])


@pytest.mark.parametrize("dialect", ["oracle", "snowflake", "bigquery", "databricks", "redshift", "postgres"])
def test_ddl_parses_in_every_dialect(mdl, dialect):
    import sqlglot
    text, notes = X.ddl(mdl, dialect)
    stmts = [s for s in text.split(";") if s.strip()]
    assert len(stmts) == 2 and "output only" in notes[0].lower()
    for s in stmts:
        tree = sqlglot.parse_one(s, read=dialect)
        assert tree.key == "create"
    assert "CUST_ID" in text and "PRIMARY KEY" in text
    if dialect == "bigquery":
        assert "NOT ENFORCED" in text
    with pytest.raises(X.ExportError):
        X.ddl(mdl, "cobol")


def test_csv_is_safe_and_complete(mdl):
    evil = json.loads(json.dumps(mdl))
    evil["entities"][0]["attributes"][0]["definition"] = "=HYPERLINK(\"http://x\",\"y\")"
    files = X.csv_files(evil)
    rows = list(csv.reader(io.StringIO(files["attributes.csv"])))
    assert rows[0][:3] == ["entity", "attribute", "type"] and len(rows) == 1 + sum(len(e["attributes"]) for e in mdl["entities"])
    assert all(not c.startswith("=") for r in rows for c in r) and "'=HYPERLINK" in files["attributes.csv"]
    assert len(list(csv.reader(io.StringIO(files["relationships.csv"])))) == 2


def test_tool_packs_are_honest_and_contain_ddl_csv_and_excel(mdl):
    from openpyxl import load_workbook
    for fmt, needle in (("powerdesigner", "PowerDesigner"), ("erwin", "ER/Studio")):
        r = X.export(mdl, fmt, "oracle")
        f = r["files"]
        assert {"create_tables_oracle.sql", "entities.csv", "attributes.csv", "relationships.csv", "modeling_template.xlsx", "README_IMPORT.txt"} <= set(f)
        readme = f["README_IMPORT.txt"]
        assert needle in readme and "not a native" in readme and "No .cdm" in readme
        assert any("NOT generated" in n for n in r["notes"])
        wb = load_workbook(io.BytesIO(f["modeling_template.xlsx"]))
        assert wb.sheetnames == ["Entities", "Attributes", "Relationships"]
        assert not any(k.endswith((".cdm", ".ldm", ".pdm", ".xml")) for k in f)


def test_documents_open_and_stay_small(mdl):
    from docx import Document
    from openpyxl import load_workbook
    x = X.export(mdl, "xlsx")["files"]["data_dictionary.xlsx"]
    wb = load_workbook(io.BytesIO(x))
    assert {"Subject areas", "Entities", "Attributes", "Relationships", "Glossary", "Source to target", "Open questions"} <= set(wb.sheetnames)
    assert wb["Attributes"].max_row == 1 + sum(len(e["attributes"]) for e in mdl["entities"]) and wb["Attributes"].freeze_panes == "A2"
    dx = X.export(mdl, "docx")["files"]["data_model_specification.docx"]
    d = Document(io.BytesIO(dx))
    heads = [p.text for p in d.paragraphs if p.style.name.startswith("Heading")]
    assert {"Purpose and scope", "Conceptual model", "Logical model", "Naming standards", "Assumptions", "Open questions", "Change log"} <= set(heads)
    assert len(d.inline_shapes) == 2
    h = X.export(mdl, "html")["files"]["data_model_overview.html"]
    assert "<svg" in h and "CUSTOMER" in h and h.startswith("<!doctype html>")
    p = X.export(mdl, "pdf")["files"]["data_model_overview.pdf"]
    assert p[:5] == b"%PDF-" and len(p) < 400_000
    for blob in (x, dx):
        assert len(blob) < 400_000


def test_s2tm_workbook_round_trips_through_the_s2tm_reader(mdl):
    from app.services import req_doc
    data = X.export(mdl, "s2tm")["files"]["model_mapping.xlsx"]
    doc = req_doc.extract("model_mapping.xlsx", data)
    rows = req_doc.mappings(doc)
    assert len(rows) == sum(len(e["attributes"]) for e in mdl["entities"])
    r0 = next(r for r in rows if r["target_column"] == "CUST_ID" and r["target_table"] == "CUSTOMER")
    assert r0["source_table"] == "SRC_CUST" and r0["source_column"] == "ID"


def test_bundle_zip_and_unknown_format(mdl):
    r = X.export(mdl, "bundle", "snowflake")
    names = set(r["files"])
    assert {"model.json", "model.mmd", "model.dbml", "data_dictionary.xlsx", "data_model_specification.docx", "data_model_overview.pdf", "create_tables_snowflake.sql"} <= names
    z = zipfile.ZipFile(io.BytesIO(X.zip_bytes(r["files"])))
    assert z.testzip() is None and len(z.namelist()) == len(names)
    with pytest.raises(X.ExportError):
        X.export(mdl, "visio")


def test_exports_write_nothing_to_disk(mdl, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    before = set(os.listdir(tmp_path))
    for f in X.FORMATS:
        X.export(mdl, f, "oracle")
    assert set(os.listdir(tmp_path)) == before


def test_routes_for_modeling_and_categorising():
    r = intent_router.classify("Design a star schema data model for the attached requirement and export the data dictionary", has_attachment=True)
    assert r["intent"] == "model_design" and r["build_document"] is False and "senior-domain-modeler" in r["skills"]
    r = intent_router.classify("Categorise the tables in schema CHARTER by domain and sensitivity")
    assert r["intent"] == "domain_categorise" and "domain-categorisation" in r["skills"]
    assert intent_router.classify("Which columns are PII in CHARTER.CONTACT?")["intent"] == "domain_categorise"
    # nothing that used to route elsewhere moves
    assert intent_router.classify("generate a dbt model from the attached mapping, on Snowflake")["intent"] == "generate_pipeline"
    assert intent_router.classify("why was the data model changed yesterday?")["intent"] != "model_design"
    assert intent_router.classify("Convert this Oracle SQL to BigQuery")["intent"] == "convert_sql"
    assert "export_model" in intent_router.denied_tools({"intent": "lookup", "build_document": False}, "spectrum")
    assert "export_model" not in intent_router.denied_tools({"intent": "model_design", "build_document": False}, "spectrum")
    assert "deliver_project" in intent_router.denied_tools({"intent": "domain_categorise", "build_document": False}, "spectrum")
    from app.copilot import methods
    assert "Data model design" in methods.block("design a data model", "model_design") and "categorisation" in methods.block("x", "domain_categorise").lower()
    from app.copilot import modeling
    assert {e["cmd"] for e in modeling.SLASH_ENTRIES} == {"/model", "/categorise"}


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("sodata-modeling")
    os.environ["SO_DATA_DIR"] = str(d)
    from app.platform import store
    store._PATH = None
    store.init()
    return d


def test_tools_over_stdio_catalog_model_and_exports(data_dir):
    from tests.test_so_mcp_server import _session
    out = asyncio.run(_session([
        ("model_from_catalog", {"schema": "CHARTER", "words": "account contact", "domain": "telco"}),
        ("export_model", {"format": "mermaid"}),
        ("export_model", {"format": "ddl", "dialect": "snowflake"}),
        ("export_model", {"format": "xlsx"}),
        ("export_model", {"format": "powerdesigner"}),
        ("list_skills", {"surface": "standalone"}),
        ("load_skill", {"name": "senior-data-scientist"}),
        ("load_skill", {"name": "../../etc/passwd"}),
    ]))
    names = set(out["tools"])
    assert {"model_from_requirements", "model_from_catalog", "export_model", "list_skills", "load_skill"} <= names
    cat, mer, dd, xl, pd, ls, ld, bad = out["calls"]
    assert cat["ok"] and cat["entities"] and cat["categorisation"] and all("area" in c for c in cat["categorisation"]) and "no data values" in " ".join(cat["assumptions"]).lower()
    assert mer["ok"] and mer["content"]["model.mmd"].startswith("erDiagram")
    assert dd["ok"] and "CREATE TABLE" in dd["content"]["create_tables_snowflake.sql"] and "output only" in dd["notes"][0].lower()
    assert xl["ok"] and xl["file"]["format"] == "xlsx" and xl["file"]["url"].startswith("/api/v1/copilot/files/")
    assert pd["ok"] and pd["file"]["format"] == "zip" and any("NOT generated" in n for n in pd["notes"])
    assert ls["ok"] and ls["skills"] and ld["ok"] and bad["ok"] is False


def test_export_without_a_model_says_so(data_dir):
    from tests.test_so_mcp_server import _session
    out = asyncio.run(_session([("export_model", {"format": "mermaid"})]))
    assert out["calls"][0]["ok"] is False and "no model yet" in out["calls"][0]["error"].lower()
