"""Model exports: open text formats, DDL per dialect (sqlglot), modeling-tool packs, and documents. Everything is built in memory; nothing is written to disk here
and nothing is executed (DDL is output only).

  text   mermaid, plantuml, dbml, json_schema, openapi, dbt, ddl, csv
  packs  powerdesigner, erwin (also ER/Studio and Toad Data Modeler): DDL + CSV + an Excel template + an honest README of what imports what
  docs   xlsx (data dictionary), docx (specification), html, pdf (overview with the ERD), s2tm (mapping workbook the S2TM review reads), bundle (a zip of all)
`export(model, fmt, dialect)` returns {"files": {name: bytes|str}, "primary": name, "notes": [...]}.
"""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from typing import Any, Dict, List, Optional, Tuple

import sqlglot
from sqlglot import exp

from . import erd, model as M

DIALECTS = {"oracle": "oracle", "snowflake": "snowflake", "bigquery": "bigquery", "databricks": "databricks", "redshift": "redshift", "postgres": "postgres"}
TEXT_FORMATS = ["mermaid", "plantuml", "dbml", "json_schema", "openapi", "dbt", "ddl", "csv"]
PACK_FORMATS = ["powerdesigner", "erwin"]
DOC_FORMATS = ["xlsx", "docx", "html", "pdf", "s2tm", "bundle"]
FORMATS = TEXT_FORMATS + PACK_FORMATS + DOC_FORMATS
MAX_FILE_BYTES = 2_000_000
MAX_BUNDLE_BYTES = 10_000_000


class ExportError(ValueError):
    pass


def _ents(m: Dict[str, Any]) -> List[Dict[str, Any]]:
    return m.get("entities", [])


def _safe_cell(v: Any) -> Any:
    """Spreadsheet formula injection: a text cell that starts with = + - @ is stored as text, not as a formula."""
    if isinstance(v, str):
        v = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", v)
        if v[:1] in ("=", "+", "-", "@") and not re.fullmatch(r"[-+]?\d+(\.\d+)?", v):
            return "'" + v
    return v


# ------------------------------------------------------------------ type mapping
def _base(t: str) -> str:
    return re.split(r"[\s(]", str(t or "VARCHAR").strip().upper(), 1)[0]


def json_type(t: str) -> Dict[str, Any]:
    b, mm = _base(t), re.search(r"\((\d+)(?:\s*,\s*(\d+))?\)", str(t or ""))
    if b in ("INT", "INTEGER", "BIGINT", "SMALLINT", "TINYINT") or (b == "NUMBER" and mm and (mm.group(2) in (None, "0")) and mm.group(2) is not None):
        return {"type": "integer"}
    if b in ("NUMBER", "NUMERIC", "DECIMAL", "FLOAT", "DOUBLE", "REAL", "BINARY_DOUBLE", "BINARY_FLOAT"):
        return {"type": "number"}
    if b == "DATE":
        return {"type": "string", "format": "date"}
    if b.startswith("TIMESTAMP") or b == "DATETIME":
        return {"type": "string", "format": "date-time"}
    if b in ("BOOLEAN", "BOOL"):
        return {"type": "boolean"}
    out: Dict[str, Any] = {"type": "string"}
    if b in ("VARCHAR", "VARCHAR2", "NVARCHAR2", "CHAR", "NCHAR", "STRING") and mm and not mm.group(2):
        out["maxLength"] = int(mm.group(1))
    return out


def _dtype(t: str, dialect: str) -> exp.DataType:
    try:
        return exp.DataType.build(str(t or "VARCHAR(255)"), dialect="oracle")
    except Exception:                                                  # noqa: BLE001
        return exp.DataType.build("VARCHAR(255)")


# ------------------------------------------------------------------ text formats
def mermaid(m: Dict[str, Any]) -> str:
    left = {"0..1": "|o", "1": "||", "0..*": "}o", "1..*": "}|"}
    right = {"0..1": "o|", "1": "||", "0..*": "o{", "1..*": "|{"}
    out = ["erDiagram"]
    for e in _ents(m):
        out.append(f"    {M.ident(e['name'])} {{")
        for a in e["attributes"]:
            ty = re.sub(r"[^A-Za-z0-9_]+", "_", str(a.get("type") or "TEXT")).strip("_") or "TEXT"
            k = {"pk": " PK", "fk": " FK", "bk": " UK"}.get(a.get("key"), "")
            out.append(f"        {ty} {M.ident(a['name'])}{k}")
        out.append("    }")
    for r in m.get("relationships", []):
        out.append(f'    {M.ident(r["from"])} {left.get(r.get("from_card", "1"), "||")}--{right.get(r.get("to_card", "0..*"), "o{")} {M.ident(r["to"])} : "{re.sub(chr(34), "", str(r.get("name") or "relates to"))[:60]}"')
    return "\n".join(out) + "\n"


def plantuml(m: Dict[str, Any]) -> str:
    out = ["@startuml", "hide circle", "skinparam linetype ortho"]
    for e in _ents(m):
        out.append(f'entity "{M.ident(e["name"])}" as {M.ident(e["name"])} {{')
        pk = [a for a in e["attributes"] if a.get("key") == "pk"]
        for a in pk:
            out.append(f"  * {M.ident(a['name'])} : {a.get('type') or ''} <<PK>>")
        if pk:
            out.append("  --")
        for a in e["attributes"]:
            if a.get("key") == "pk":
                continue
            out.append(f"  {'*' if not a.get('nullable', True) else ''} {M.ident(a['name'])} : {a.get('type') or ''}{' <<FK>>' if a.get('key') == 'fk' else ''}".replace("  ", " ", 1))
        out.append("}")
    sym = {"1": "||", "0..1": "|o", "1..*": "}|", "0..*": "}o"}
    symr = {"1": "||", "0..1": "o|", "1..*": "|{", "0..*": "o{"}
    for r in m.get("relationships", []):
        out.append(f'{M.ident(r["from"])} {sym.get(r.get("from_card", "1"), "||")}--{symr.get(r.get("to_card", "0..*"), "o{")} {M.ident(r["to"])}')
    out.append("@enduml")
    return "\n".join(out) + "\n"


def dbml(m: Dict[str, Any]) -> str:
    out: List[str] = []
    for e in _ents(m):
        nm = (f"{M.ident(e['schema'])}." if e.get("schema") else "") + M.ident(e["name"])
        out.append(f"Table {nm} {{")
        for a in e["attributes"]:
            opts = []
            if a.get("key") == "pk":
                opts.append("pk")
            if not a.get("nullable", True):
                opts.append("not null")
            if a.get("definition"):
                opts.append("note: '" + str(a["definition"]).replace("\\", " ").replace("'", " ")[:120] + "'")
            out.append(f"  {M.ident(a['name'])} {str(a.get('type') or 'varchar').replace(' ', '_')}" + (f" [{', '.join(opts)}]" if opts else ""))
        if e.get("definition"):
            out.append("  Note: '" + str(e["definition"]).replace("\\", " ").replace("'", " ")[:200] + "'")
        out.append("}\n")
    names = {e["name"]: e for e in _ents(m)}
    for r in m.get("relationships", []):
        a, b = names.get(r["from"]), names.get(r["to"])
        if not a or not b:
            continue
        fa, ta = (r.get("from_attr") or [None])[0], (r.get("to_attr") or [None])[0]
        qa = (f"{M.ident(a['schema'])}." if a.get("schema") else "") + M.ident(a["name"])
        qb = (f"{M.ident(b['schema'])}." if b.get("schema") else "") + M.ident(b["name"])
        if fa and ta:
            out.append(f"Ref: {qb}.{M.ident(ta)} > {qa}.{M.ident(fa)}")
    return "\n".join(out) + "\n"


def json_schema(m: Dict[str, Any]) -> Dict[str, Any]:
    defs = {}
    for e in _ents(m):
        props, req = {}, []
        for a in e["attributes"]:
            p = dict(json_type(a.get("type")))
            if a.get("definition"):
                p["description"] = str(a["definition"])[:300]
            props[M.ident(a["name"])] = p
            if not a.get("nullable", True):
                req.append(M.ident(a["name"]))
        d = {"type": "object", "properties": props, "additionalProperties": False}
        if req:
            d["required"] = req
        if e.get("definition"):
            d["description"] = str(e["definition"])[:300]
        defs[M.ident(e["name"])] = d
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "urn:model:" + re.sub(r"[^a-z0-9]+", "-", str(m.get("name", "model")).lower()).strip("-"),
            "title": m.get("name", "model"), "$defs": defs}


def openapi(m: Dict[str, Any]) -> Dict[str, Any]:
    js = json_schema(m)
    return {"openapi": "3.0.3", "info": {"title": str(m.get("name", "model")), "version": "1.0.0", "description": "Schemas generated from the data model. Components only: no paths."},
            "paths": {}, "components": {"schemas": {k: {**{kk: vv for kk, vv in v.items()}, "properties": {pk: ({**pv, "nullable": True} if pk not in v.get("required", []) else pv) for pk, pv in v["properties"].items()}}
                                                   for k, v in js["$defs"].items()}}}


def dbt_sources(m: Dict[str, Any]) -> str:
    import yaml
    by_schema: Dict[str, List[Dict[str, Any]]] = {}
    for e in _ents(m):
        cols = []
        for a in e["attributes"]:
            tests: List[Any] = []
            if a.get("key") == "pk":
                tests += ["not_null", "unique"]
            elif not a.get("nullable", True):
                tests.append("not_null")
            for r in m.get("relationships", []):
                if r["to"] == e["name"] and a["name"] in (r.get("to_attr") or []):
                    tgt = next((x for x in _ents(m) if x["name"] == r["from"]), None)
                    if tgt:
                        tests.append({"relationships": {"to": f"source('{(tgt.get('schema') or 'raw').lower()}', '{M.ident(tgt['name']).lower()}')", "field": (r.get("from_attr") or [a["name"]])[0].lower()}})
            c = {"name": M.ident(a["name"]).lower(), "description": str(a.get("definition") or "")[:300]}
            if tests:
                c["tests"] = tests
            cols.append(c)
        by_schema.setdefault((e.get("schema") or "raw").lower(), []).append({"name": M.ident(e["name"]).lower(), "description": str(e.get("definition") or "")[:300], "columns": cols})
    doc = {"version": 2, "sources": [{"name": s, "tables": t} for s, t in sorted(by_schema.items())]}
    return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=120)


def ddl(m: Dict[str, Any], dialect: str = "oracle") -> Tuple[str, List[str]]:
    d = DIALECTS.get(str(dialect).lower())
    if not d:
        raise ExportError(f"Unknown dialect {dialect!r}. Use one of: {', '.join(DIALECTS)}.")
    notes: List[str] = ["DDL is output only: it was parsed in the target dialect and never run. Review and run it in a development environment."]
    stmts: List[str] = []
    for e in _ents(m):
        tbl = exp.Table(this=exp.to_identifier(M.ident(e["name"])), db=exp.to_identifier(M.ident(e["schema"])) if e.get("schema") else None)
        cols: List[exp.Expression] = []
        for a in e["attributes"]:
            cons = [] if a.get("nullable", True) and a.get("key") != "pk" else [exp.ColumnConstraint(kind=exp.NotNullColumnConstraint())]
            cols.append(exp.ColumnDef(this=exp.to_identifier(M.ident(a["name"])), kind=_dtype(a.get("type"), d), constraints=cons))
        pk = [a for a in e["attributes"] if a.get("key") == "pk"]
        if pk:
            cols.append(exp.PrimaryKey(expressions=[exp.to_identifier(M.ident(a["name"])) for a in pk]))
        for r in m.get("relationships", []):
            if r["to"] == e["name"] and r.get("to_attr") and r.get("from_attr"):
                tgt = next((x for x in _ents(m) if x["name"] == r["from"]), None)
                if tgt:
                    ref_tbl = exp.Table(this=exp.to_identifier(M.ident(tgt["name"])), db=exp.to_identifier(M.ident(tgt["schema"])) if tgt.get("schema") else None)
                    cols.append(exp.ForeignKey(expressions=[exp.to_identifier(M.ident(x)) for x in r["to_attr"]],
                                               reference=exp.Reference(this=exp.Schema(this=ref_tbl, expressions=[exp.to_identifier(M.ident(x)) for x in r["from_attr"]]))))
        stmt = exp.Create(this=exp.Schema(this=tbl, expressions=cols), kind="TABLE").sql(dialect=d, pretty=True)
        if d == "bigquery":
            stmt = re.sub(r"(PRIMARY KEY \([^)]*\)|FOREIGN KEY \([^)]*\) REFERENCES [^\s,)]+(?: \([^)]*\))?)", r"\1 NOT ENFORCED", stmt)
        stmts.append(stmt + ";")
    if d in ("bigquery", "snowflake", "databricks", "redshift"):
        notes.append("Primary and foreign keys are informational on this platform: they are not enforced, so keep the data tests.")
    text = "\n\n".join(stmts) + "\n"
    bad = []
    for s in stmts:
        try:
            sqlglot.parse_one(s.rstrip(";"), read=d)
        except Exception as exc:                                       # noqa: BLE001
            bad.append(str(exc)[:120])
    if bad:
        raise ExportError("Generated DDL did not parse for " + d + ": " + bad[0])
    return text, notes


def csv_files(m: Dict[str, Any]) -> Dict[str, str]:
    def w(header: List[str], rows: List[List[Any]]) -> str:
        buf = io.StringIO()
        cw = csv.writer(buf, lineterminator="\n")
        cw.writerow(header)
        for r in rows:
            cw.writerow([_safe_cell(c) for c in r])
        return buf.getvalue()
    ents = _ents(m)
    return {
        "entities.csv": w(["entity", "schema", "table", "subject_area", "kind", "classification", "definition", "owner"],
                          [[e["name"], e.get("schema", ""), e.get("table", e["name"]), e.get("subject_area", ""), e.get("kind", "entity"), e.get("classification", ""), e.get("definition", ""), e.get("owner", "")] for e in ents]),
        "attributes.csv": w(["entity", "attribute", "type", "nullable", "key", "classification", "tags", "definition", "source_schema", "source_table", "source_column"],
                            [[e["name"], a["name"], a.get("type", ""), "Y" if a.get("nullable", True) else "N", a.get("key", "none"), a.get("classification", ""), ";".join(a.get("tags", [])), a.get("definition", ""),
                              (a.get("source") or {}).get("schema", ""), (a.get("source") or {}).get("table", ""), (a.get("source") or {}).get("column", "")] for e in ents for a in e["attributes"]]),
        "relationships.csv": w(["name", "parent", "child", "parent_cardinality", "child_cardinality", "parent_attributes", "child_attributes", "identifying", "inferred"],
                               [[r.get("name", ""), r["from"], r["to"], r.get("from_card", "1"), r.get("to_card", "0..*"), ";".join(r.get("from_attr", [])), ";".join(r.get("to_attr", [])), r.get("identifying", False), r.get("inferred", False)] for r in m.get("relationships", [])]),
        "glossary.csv": w(["term", "definition"], [[g["term"], g.get("definition", "")] for g in m.get("glossary", [])]),
    }


# ------------------------------------------------------------------ documents
def _wb():
    from openpyxl import Workbook
    return Workbook()


def _style_sheet(ws, widths: List[int]) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill
    head = PatternFill("solid", fgColor="2F5D8A")
    band = PatternFill("solid", fgColor="EEF3F8")
    for c in ws[1]:
        c.font, c.fill, c.alignment = Font(bold=True, color="FFFFFF"), head, Alignment(vertical="center", wrap_text=True)
    for i, row in enumerate(ws.iter_rows(min_row=2), start=2):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=True)
            if i % 2 == 0:
                c.fill = band
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def _fill(ws, header: List[str], rows: List[List[Any]], widths: List[int]) -> None:
    ws.append(header)
    for r in rows:
        ws.append([_safe_cell(c) for c in r])
    _style_sheet(ws, widths)


def xlsx_dictionary(m: Dict[str, Any]) -> bytes:
    wb = _wb()
    ws = wb.active
    ws.title = "Read me"
    for ln in [f"Data dictionary: {m.get('name', 'model')}", f"Domain: {m.get('domain') or 'not set'}", f"Entities: {len(_ents(m))}", "",
               "Sheets: Subject areas, Entities, Attributes, Relationships, Glossary, Source to target, Open questions.",
               "Generated from a proposed model. Business owners, definitions and classifications marked as inferred need a person's confirmation."]:
        ws.append([ln])
    ws.column_dimensions["A"].width = 110
    ws["A1"].font = ws["A1"].font.copy(bold=True, size=14)
    c = csv_files(m)
    rows_e = list(csv.reader(io.StringIO(c["entities.csv"])))
    rows_a = list(csv.reader(io.StringIO(c["attributes.csv"])))
    rows_r = list(csv.reader(io.StringIO(c["relationships.csv"])))
    sa = wb.create_sheet("Subject areas")
    _fill(sa, ["Subject area", "Description", "Entities", "Entity count", "Business owner (to fill in)"],
          [[s["name"], s.get("description", ""), ", ".join(s.get("entities", [])), len(s.get("entities", [])), ""] for s in m.get("subject_areas", [])], [28, 40, 70, 12, 28])
    _fill(wb.create_sheet("Entities"), rows_e[0] + ["business_owner (to fill in)"], [r + [""] for r in rows_e[1:]], [26, 14, 26, 24, 12, 16, 50, 18, 28])
    _fill(wb.create_sheet("Attributes"), rows_a[0], rows_a[1:], [24, 26, 18, 9, 8, 15, 22, 50, 14, 24, 24])
    _fill(wb.create_sheet("Relationships"), rows_r[0], rows_r[1:], [30, 24, 24, 14, 14, 28, 28, 11, 9])
    _fill(wb.create_sheet("Glossary"), ["term", "definition"], [[g["term"], g.get("definition", "")] for g in m.get("glossary", [])], [30, 90])
    _fill(wb.create_sheet("Source to target"), ["target_entity", "target_attribute", "target_type", "source_schema", "source_table", "source_column", "transformation (to fill in)"],
          [[e["name"], a["name"], a.get("type", ""), (a.get("source") or {}).get("schema", ""), (a.get("source") or {}).get("table", ""), (a.get("source") or {}).get("column", ""), a.get("definition", "") if a.get("source") else ""]
           for e in _ents(m) for a in e["attributes"]], [24, 26, 18, 14, 24, 24, 50])
    _fill(wb.create_sheet("Open questions"), ["question", "owner (to fill in)", "status"], [[q, "", "open"] for q in (m.get("open_questions") or []) + (m.get("assumptions") or [])], [90, 24, 12])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def s2tm_workbook(m: Dict[str, Any]) -> bytes:
    """A mapping workbook with the headings the S2TM review reads (one header row), so a model can go straight into the review."""
    wb = _wb()
    ws = wb.active
    ws.title = "Mapping"
    header = ["Target Schema", "Target Table", "Target Column", "Target Data Type", "Source Schema", "Source Table", "Source Column", "Source Data Type", "Transformation", "Logic SQL", "Nullable", "Key"]
    rows = []
    for e in _ents(m):
        for a in e["attributes"]:
            s = a.get("source") or {}
            rows.append([e.get("schema", ""), e.get("table") or e["name"], a["name"], a.get("type", ""), s.get("schema", ""), s.get("table", ""), s.get("column", ""), "", a.get("definition", "") if s else "", "",
                         "Y" if a.get("nullable", True) else "N", "Y" if a.get("key") == "pk" else ""])
    _fill(ws, header, rows, [14, 24, 24, 18, 14, 24, 24, 16, 40, 40, 9, 6])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def docx_spec(m: Dict[str, Any]) -> bytes:
    from docx import Document
    from docx.shared import Inches, Pt
    d = Document()
    d.styles["Normal"].font.name = "Calibri"
    d.styles["Normal"].font.size = Pt(10.5)
    d.add_heading(f"Data model specification: {m.get('name', 'model')}", 0)
    d.add_heading("Purpose and scope", 1)
    d.add_paragraph(m.get("description") or "Describes the proposed data model, its subject areas and entities.")
    d.add_paragraph(f"Domain: {m.get('domain') or 'not set'}. Entities: {len(_ents(m))}. Relationships: {len(m.get('relationships', []))}.")
    d.add_heading("Subject areas", 1)
    t = d.add_table(rows=1, cols=3)
    t.style = "Light Grid Accent 1"
    for i, h in enumerate(["Subject area", "Entities", "Count"]):
        t.rows[0].cells[i].text = h
    for s in m.get("subject_areas", []):
        r = t.add_row().cells
        r[0].text, r[1].text, r[2].text = s["name"], ", ".join(s.get("entities", [])), str(len(s.get("entities", [])))
    d.add_heading("Conceptual model", 1)
    d.add_picture(io.BytesIO(erd.png(m, "conceptual")), width=Inches(6.3))
    d.add_heading("Logical model", 1)
    d.add_picture(io.BytesIO(erd.png(m, "logical")), width=Inches(6.3))
    d.add_heading("Entities and attributes", 1)
    for e in _ents(m)[:80]:
        d.add_heading(e["name"], 2)
        if e.get("definition"):
            d.add_paragraph(e["definition"])
        d.add_paragraph(f"Subject area: {e.get('subject_area', '')}. Classification: {e.get('classification', '')}.")
        t = d.add_table(rows=1, cols=5)
        t.style = "Light Grid Accent 1"
        for i, h in enumerate(["Attribute", "Type", "Null", "Key", "Classification and definition"]):
            t.rows[0].cells[i].text = h
        for a in e["attributes"][:120]:
            r = t.add_row().cells
            r[0].text, r[1].text, r[2].text, r[3].text = a["name"], str(a.get("type", "")), "Y" if a.get("nullable", True) else "N", a.get("key", "none")
            r[4].text = (a.get("classification", "") + (": " + a["definition"] if a.get("definition") else ""))[:300]
    d.add_heading("Relationships", 1)
    t = d.add_table(rows=1, cols=4)
    t.style = "Light Grid Accent 1"
    for i, h in enumerate(["Parent", "Child", "Cardinality", "Basis"]):
        t.rows[0].cells[i].text = h
    for r_ in m.get("relationships", []):
        r = t.add_row().cells
        r[0].text, r[1].text, r[2].text, r[3].text = r_["from"], r_["to"], f"{r_.get('from_card', '1')} to {r_.get('to_card', '0..*')}", "inferred from key names" if r_.get("inferred") else "stated"
    d.add_heading("Naming standards", 1)
    for ln in ["Entities are singular nouns; attributes are nouns without the entity name repeated.", "Identifiers use letters, digits and underscores; keys end in _ID, _KEY or _CD.",
               "Abbreviations are used only when they appear in the glossary."]:
        d.add_paragraph(ln, style="List Bullet")
    d.add_heading("Assumptions", 1)
    for ln in m.get("assumptions") or ["None recorded."]:
        d.add_paragraph(ln, style="List Bullet")
    d.add_heading("Open questions", 1)
    for ln in m.get("open_questions") or ["None recorded."]:
        d.add_paragraph(ln, style="List Bullet")
    d.add_heading("Change log", 1)
    t = d.add_table(rows=2, cols=4)
    t.style = "Light Grid Accent 1"
    for i, h in enumerate(["Version", "Date", "Change", "By"]):
        t.rows[0].cells[i].text = h
    t.rows[1].cells[0].text, t.rows[1].cells[2].text = str(m.get("version", 1)), "First proposal generated by the Insight Agent; not yet reviewed."
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def html_overview(m: Dict[str, Any]) -> str:
    from html import escape as h
    rows = []
    for e in _ents(m):
        at = "".join(f"<tr><td>{h(a['name'])}</td><td>{h(str(a.get('type', '')))}</td><td>{'Y' if a.get('nullable', True) else 'N'}</td><td>{h(a.get('key', 'none'))}</td><td>{h(a.get('classification', ''))}</td><td>{h(str(a.get('definition', ''))[:200])}</td></tr>" for a in e["attributes"][:150])
        rows.append(f"<section><h3>{h(e['name'])}</h3><p>{h(str(e.get('definition', '')))} <em>{h(e.get('subject_area', ''))} · {h(e.get('classification', ''))}</em></p><table><tr><th>Attribute</th><th>Type</th><th>Null</th><th>Key</th><th>Class</th><th>Definition</th></tr>{at}</table></section>")
    return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>" + h(str(m.get("name", "Model"))) + "</title>"
            "<style>body{font:15px/1.5 system-ui,Segoe UI,Helvetica,Arial,sans-serif;color:#14213d;max-width:1100px;margin:24px auto;padding:0 16px}h1,h2,h3{color:#2f5d8a}"
            "table{border-collapse:collapse;width:100%;margin:8px 0 18px}th,td{border:1px solid #d5dde6;padding:5px 8px;text-align:left;font-size:13px}th{background:#2f5d8a;color:#fff}"
            "tr:nth-child(even) td{background:#f1f5f9}.erd{overflow:auto;border:1px solid #d5dde6;border-radius:8px;padding:8px}</style></head><body>"
            f"<h1>{h(str(m.get('name', 'Model')))}</h1><p>{h(str(m.get('description', '')))}</p><h2>Entity relationship diagram</h2><div class=\"erd\">{erd.svg(m)}</div><h2>Entities</h2>" + "".join(rows) + "</body></html>")


def pdf_overview(m: Dict[str, Any]) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    st = getSampleStyleSheet()
    clean = lambda s: re.sub(r"[^\x20-\x7e\xa0-\xff]", "?", str(s))[:400]                # noqa: E731
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm, bottomMargin=14 * mm, title=clean(m.get("name", "Model")))
    story: List[Any] = [Paragraph(clean(f"Data model: {m.get('name', 'model')}"), st["Title"]), Paragraph(clean(m.get("description", "")), st["BodyText"]), Spacer(1, 6)]
    png = erd.png(m, "logical", 1.4)
    from PIL import Image as PI
    w, h = PI.open(io.BytesIO(png)).size
    maxw = A4[0] - 28 * mm
    story += [Paragraph("Entity relationship diagram", st["Heading2"]), Image(io.BytesIO(png), width=maxw, height=min(maxw * h / w, 190 * mm)), Spacer(1, 8), Paragraph("Entities", st["Heading2"])]
    for e in _ents(m)[:60]:
        story.append(Paragraph(clean(f"{e['name']} ({e.get('subject_area', '')}, {e.get('classification', '')})"), st["Heading3"]))
        data = [["Attribute", "Type", "Null", "Key", "Class"]] + [[clean(a["name"])[:30], clean(a.get("type", ""))[:22], "Y" if a.get("nullable", True) else "N", a.get("key", "none"), a.get("classification", "")] for a in e["attributes"][:40]]
        t = Table(data, repeatRows=1, colWidths=[55 * mm, 40 * mm, 12 * mm, 14 * mm, 30 * mm])
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2f5d8a")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTSIZE", (0, 0), (-1, -1), 8),
                               ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#d5dde6")), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f1f5f9")])]))
        story += [t, Spacer(1, 6)]
    doc.build(story)
    return buf.getvalue()


# ------------------------------------------------------------------ packs
_TOOL_README = """Modeling-tool import pack for: {tool}

What is in this pack
- {ddl_name}: CREATE TABLE statements (output only, parsed with sqlglot for {dialect}, never run)
- entities.csv, attributes.csv, relationships.csv, glossary.csv: plain lists
- modeling_template.xlsx: the same lists as an Excel workbook (sheets Entities, Attributes, Relationships)

What this pack is NOT
- It is not a native {tool} model file. No .cdm/.ldm/.pdm/.erwin/.dm1 file was generated, because those formats are proprietary and their structure could not be verified here.
- The Excel and CSV layouts are generic: map their columns in the tool's own import step or script. Their column names are not a tool-specific import contract.

How to bring it into the tool (the reliable route is the DDL)
{steps}

After importing: compare the entity and attribute counts with entities.csv and attributes.csv, check keys and relationships (the relationships marked inferred are guesses from key names), and add definitions and owners.
"""
_STEPS = {
    "powerdesigner": "- SAP PowerDesigner: File > Reverse Engineer > Database... choose 'Using a script file', add the DDL file and pick the matching DBMS. This builds a Physical Data Model; generate a Logical or Conceptual model from it if needed. For the Excel route use the tool's Excel import (its VBScript sample) and map to the sheets in modeling_template.xlsx.",
    "erwin": "- erwin Data Modeler: File > New > Reverse Engineer from the DDL file (physical model), then derive the logical model. ER/Studio: File > Import File > From SQL File. Toad Data Modeler: File > Reverse Engineer > SQL script. Use the CSV files for dictionaries and bulk edits.",
}


def tool_pack(m: Dict[str, Any], tool: str, dialect: str) -> Tuple[Dict[str, Any], List[str]]:
    text, notes = ddl(m, dialect)
    ddl_name = f"create_tables_{DIALECTS.get(dialect, dialect)}.sql"
    files: Dict[str, Any] = {ddl_name: text, **csv_files(m)}
    wb = _wb()
    c = csv_files(m)
    first = True
    for name, key in (("Entities", "entities.csv"), ("Attributes", "attributes.csv"), ("Relationships", "relationships.csv")):
        ws = wb.active if first else wb.create_sheet(name)
        ws.title = name
        first = False
        rows = list(csv.reader(io.StringIO(c[key])))
        _fill(ws, rows[0], rows[1:], [24] * len(rows[0]))
    buf = io.BytesIO()
    wb.save(buf)
    files["modeling_template.xlsx"] = buf.getvalue()
    label = "SAP PowerDesigner" if tool == "powerdesigner" else "erwin Data Modeler, ER/Studio and Toad Data Modeler"
    files["README_IMPORT.txt"] = _TOOL_README.format(tool=label, ddl_name=ddl_name, dialect=dialect, steps=_STEPS[tool])
    notes += [f"Generated for {label}: DDL, CSV and an Excel template. A native model file was NOT generated (proprietary format); import the DDL with the tool's reverse-engineering feature."]
    return files, notes


# ------------------------------------------------------------------ entry point
def export(model: Dict[str, Any], fmt: str, dialect: str = "oracle") -> Dict[str, Any]:
    fmt = str(fmt or "").strip().lower()
    if fmt not in FORMATS:
        raise ExportError(f"Unknown format {fmt!r}. Use one of: {', '.join(FORMATS)}.")
    errs = M.validate(model)
    if errs:
        raise ExportError("The model is not valid: " + "; ".join(errs[:5]))
    notes: List[str] = []
    files: Dict[str, Any]
    if fmt == "mermaid":
        files = {"model.mmd": mermaid(model)}
    elif fmt == "plantuml":
        files = {"model.puml": plantuml(model)}
    elif fmt == "dbml":
        files = {"model.dbml": dbml(model)}
    elif fmt == "json_schema":
        files = {"model.schema.json": json.dumps(json_schema(model), indent=2)}
    elif fmt == "openapi":
        files = {"openapi_components.json": json.dumps(openapi(model), indent=2)}
    elif fmt == "dbt":
        files = {"sources.yml": dbt_sources(model)}
        notes.append("dbt sources with not_null, unique and relationships tests taken from keys; relationships marked inferred need confirming.")
    elif fmt == "ddl":
        text, notes = ddl(model, dialect)
        files = {f"create_tables_{DIALECTS[dialect.lower()]}.sql": text}
    elif fmt == "csv":
        files = dict(csv_files(model))
    elif fmt in PACK_FORMATS:
        files, notes = tool_pack(model, fmt, dialect.lower())
    elif fmt == "xlsx":
        files = {"data_dictionary.xlsx": xlsx_dictionary(model)}
    elif fmt == "s2tm":
        files = {"model_mapping.xlsx": s2tm_workbook(model)}
        notes.append("A mapping workbook in the layout the S2TM review reads; fill in source columns and transformations, then upload it in S2TM testing.")
    elif fmt == "docx":
        files = {"data_model_specification.docx": docx_spec(model)}
    elif fmt == "html":
        files = {"data_model_overview.html": html_overview(model)}
    elif fmt == "pdf":
        files = {"data_model_overview.pdf": pdf_overview(model)}
    else:                                                               # bundle
        files = {"model.json": json.dumps(model, indent=2), "model.mmd": mermaid(model), "model.dbml": dbml(model), "model.puml": plantuml(model), "model.schema.json": json.dumps(json_schema(model), indent=2),
                 "sources.yml": dbt_sources(model), "data_dictionary.xlsx": xlsx_dictionary(model), "model_mapping.xlsx": s2tm_workbook(model), "data_model_specification.docx": docx_spec(model),
                 "data_model_overview.html": html_overview(model), "data_model_overview.pdf": pdf_overview(model), **csv_files(model)}
        text, n2 = ddl(model, dialect)
        files[f"create_tables_{DIALECTS[dialect.lower()]}.sql"] = text
        notes += n2
    for n, c in files.items():
        if len(c if isinstance(c, bytes) else c.encode()) > MAX_FILE_BYTES:
            raise ExportError(f"{n} is larger than {MAX_FILE_BYTES // 1_000_000} MB; export fewer entities.")
    return {"files": files, "primary": next(iter(files)), "notes": notes, "format": fmt}


def zip_bytes(files: Dict[str, Any]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, c in files.items():
            z.writestr(n, c)
    data = buf.getvalue()
    if len(data) > MAX_BUNDLE_BYTES:
        raise ExportError("The export is larger than 10 MB; export fewer entities.")
    return data
