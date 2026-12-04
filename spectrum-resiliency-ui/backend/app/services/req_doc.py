"""Requirement documents for S2TM testing (s2tm-v2).

  extract(name, bytes)      Excel (.xlsx), Word (.docx), PDF, CSV or text -> tables + prose
  mappings(doc)             mapping rows found in any table (headers matched by synonyms,
                            including the two-row TARGET / SOURCE group layout)
  check(doc, rows, catalog) deterministic discrepancy checks, each with where it is in the
                            document, evidence and a recommendation
  recon_tests(rows, ...)    reconciliation SQL per target table (counts, keys both ways,
                            direct-move and transformation compares, NOT NULL, defaults, lengths)
  rewrite(sql, schemas, links)  schema overrides and database links applied to any SQL

Nothing here calls Claude; Claude's additions are checked against these rows.
"""
from __future__ import annotations
import os

import csv
import difflib
import io
import re
import zipfile
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Optional, Tuple
from xml.etree import ElementTree as ET

import sqlglot
from sqlglot import exp

# 25 MB unless an administrator sets SO_S2TM_MAX_UPLOAD_MB (at most 200). A larger workbook is read whole into memory to be parsed: allow for
# several times its size in RAM and a slower upload before raising this.
MAX_BYTES = max(1, min(int(os.environ.get("SO_S2TM_MAX_UPLOAD_MB") or 25) if (os.environ.get("SO_S2TM_MAX_UPLOAD_MB") or "25").isdigit() else 25, 200)) * 1024 * 1024
FIELDS = {
    "target_schema": ["target schema", "tgt schema", "target schema name", "target owner", "target database schema"],
    "target_table": ["target table", "tgt table", "target table name", "target entity", "target object", "target view"],
    "target_column": ["target column", "tgt column", "target column name", "target field", "target attribute", "target field name"],
    "target_type": ["target data type", "target datatype", "tgt data type", "target type", "target column type"],
    "source_schema": ["source schema", "src schema", "source schema name", "source owner", "source system schema"],
    "source_table": ["source table", "src table", "source table name", "source entity", "source object", "source file"],
    "source_column": ["source column", "src column", "source column name", "source field", "source attribute", "source field name"],
    "source_type": ["source data type", "source datatype", "src data type", "source type", "source column type"],
    "transformation": ["transformation", "transformation rule", "business rule", "rule", "mapping rule", "derivation", "logic description", "transformation description", "mapping logic", "business logic"],
    "logic_sql": ["logic sql", "transformation sql", "sql", "sql logic", "derivation sql", "expression", "transformation logic", "logic"],
    "nullable": ["nullable", "null", "null allowed", "is nullable", "nulls allowed", "mandatory", "required", "not null"],
    "default": ["default", "default value"],
    "key": ["key", "pk", "primary key", "is key", "key column", "business key"],
}
_GROUP_ONLY = {"schema": "schema", "schema name": "schema", "table": "table", "table name": "table", "table/view name": "table",
               "column": "column", "column name": "column", "field": "column", "data type": "type", "datatype": "type", "type": "type"}
AMBIGUOUS = ["tbd", "tbc", "to be decided", "to be confirmed", "as needed", "as required", "if applicable", "etc", "approximately",
             "appropriate", "as per business", "n/a", "??", "if possible", "and/or", "some", "various"]


def _norm(h: Any) -> str:
    return re.sub(r"[^a-z0-9/ ]+", " ", str(h or "").lower()).strip()


def _cell(v: Any) -> str:
    return " ".join(str(v).split()) if v is not None else ""


# ------------------------------------------------------------------ extraction
def _docx(data: bytes) -> Dict[str, Any]:
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        from .s2tm_service import check_zip_limits
        check_zip_limits(z)
        root = ET.fromstring(z.read("word/document.xml"))
    body = root.find(f"{W}body")
    tables, text, n_t, n_p = [], [], 0, 0
    for el in list(body) if body is not None else []:
        if el.tag == f"{W}p":
            t = "".join(x.text or "" for x in el.iter(f"{W}t")).strip()
            if t:
                n_p += 1
                text.append({"where": f"paragraph {n_p}", "text": t})
        elif el.tag == f"{W}tbl":
            n_t += 1
            rows = []
            for tr in el.iter(f"{W}tr"):
                rows.append([" ".join("".join(x.text or "" for x in tc.iter(f"{W}t")).split()) for tc in tr.findall(f"{W}tc")])
            tables.append({"where": f"Table {n_t}", "rows": rows})
    return {"tables": tables, "text": text}


def _xlsx(data: bytes) -> Dict[str, Any]:
    from .s2tm_service import parse_xlsx
    sheets = parse_xlsx(data)
    return {"tables": [{"where": f"Sheet '{n}'", "rows": [[_cell(c) for c in r] for r in rows]} for n, rows in sheets.items()], "text": []}


def _split_line(line: str) -> List[str]:
    if "|" in line:
        return [c.strip() for c in line.strip().strip("|").split("|")]
    if "\t" in line:
        return [c.strip() for c in line.split("\t")]
    return [c.strip() for c in re.split(r"\s{2,}", line.strip())]


def _lines_to(where: str, lines: List[Tuple[int, str]]) -> Dict[str, Any]:
    """Runs of 3+ lines that split into the same number (>=3) of cells become a table."""
    tables, text = [], []
    run: List[List[str]] = []
    run_start = None

    def flush():
        nonlocal run, run_start
        if len(run) >= 3:
            tables.append({"where": f"{where}{run_start}", "rows": run})
        else:
            for r in run:
                text.append({"where": f"{where}{run_start}", "text": "  ".join(r)})
        run, run_start = [], None
    for no, line in lines:
        if not line.strip():                   # PDFs put blank lines between table rows
            continue
        cells = _split_line(line)
        if len(cells) >= 3 and (not run or abs(len(cells) - len(run[0])) <= 1):
            if not run:
                run_start = no
            run.append(cells)
            continue
        flush()
        if line.strip() and not re.fullmatch(r"[-=|+\s:]+", line):
            text.append({"where": f"{where}{no}", "text": line.strip()})
    flush()
    return {"tables": tables, "text": text}


def _pdf(data: bytes) -> Dict[str, Any]:
    from pypdf import PdfReader
    rd = PdfReader(io.BytesIO(data))
    tables, text = [], []
    for i, page in enumerate(rd.pages[:300], 1):
        lines = [(i, ln) for ln in (page.extract_text(extraction_mode="layout") or page.extract_text() or "").splitlines()]
        part = _lines_to("page ", lines)
        tables += part["tables"]
        text += part["text"]
    return {"tables": tables, "text": text}


def _csv(data: bytes) -> Dict[str, Any]:
    t = data.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(t[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return {"tables": [{"where": "CSV", "rows": [[_cell(c) for c in r] for r in csv.reader(io.StringIO(t), dialect)]}], "text": []}


def _txt(data: bytes) -> Dict[str, Any]:
    lines = list(enumerate(data.decode("utf-8", errors="replace").splitlines(), 1))
    return _lines_to("line ", lines)


def extract(name: str, data: bytes) -> Dict[str, Any]:
    if len(data) > MAX_BYTES:
        raise ValueError("File too large (25 MB max)")
    ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    readers = {"docx": _docx, "xlsx": _xlsx, "xlsm": _xlsx, "pdf": _pdf, "csv": _csv, "txt": _txt, "md": _txt, "tsv": _csv}
    if ext not in readers:
        raise ValueError("Upload a .docx, .xlsx, .pdf, .csv or .txt document (.doc and .xls: save as the newer format first).")
    try:
        doc = readers[ext](data)
    except zipfile.BadZipFile as exc:
        raise ValueError(f"The {ext} file could not be opened - is it password protected or damaged?") from exc
    doc.update({"name": name, "kind": ext})
    try:                                                              # secrets in the document are masked before anything reads or sends it
        from ..copilot import redact
        for t in doc.get("tables") or []:
            t["rows"] = [[redact.mask(c, where="requirement") if isinstance(c, str) else c for c in r] for r in t.get("rows", [])]
        for b in doc.get("text") or []:
            if isinstance(b.get("text"), str):
                b["text"] = redact.mask(b["text"], where="requirement")
    except Exception:                                                  # noqa: BLE001
        pass
    return doc


# ------------------------------------------------------------------ mapping rows
def _header_map(row: List[str], groups: Optional[List[str]] = None) -> Dict[int, str]:
    out: Dict[int, str] = {}
    for i, h in enumerate(row):
        n = _norm(h)
        if not n:
            continue
        g = _norm(groups[i]) if groups and i < len(groups) else ""
        side = "target" if g.startswith("target") or g.startswith("tgt") else "source" if g.startswith("source") or g.startswith("src") else ""
        if side and n in _GROUP_ONLY:
            out[i] = f"{side}_{_GROUP_ONLY[n]}"
            continue
        best, score = None, 0.0
        for f, syns in FIELDS.items():
            for sy in syns:
                r = 1.0 if n == sy else difflib.SequenceMatcher(None, n, sy).ratio()
                if r > score:
                    best, score = f, r
        if best and score >= 0.84 and best not in out.values():
            out[i] = best
    return out


def mappings(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows_out: List[Dict[str, Any]] = []
    for t in doc.get("tables") or []:
        rows = [r for r in t["rows"]]
        # carry group labels (TARGET / SOURCE) across merged cells
        for hi in range(min(6, len(rows))):
            groups = None
            if hi > 0:
                g, last = [], ""
                for c in rows[hi - 1]:
                    last = c or last
                    g.append(last)
                groups = g
            hm = _header_map(rows[hi], groups)
            if "target_column" in hm.values() or ("target_table" in hm.values() and "source_column" in hm.values()):
                break
        else:
            continue
        fill = {}
        for k, r in enumerate(rows[hi + 1:], start=hi + 2):
            if not any(c for c in r):
                continue
            m = {f: ("" if i >= len(r) or r[i].strip() in ("-", "--", "n/a", "N/A") else r[i]) for i, f in hm.items()}
            # tables/schemas are often written once per block: carry them down
            for f in ("target_schema", "target_table", "source_schema", "source_table"):
                if m.get(f):
                    fill[f] = m[f]
                elif f in hm.values():
                    m[f] = fill.get(f, "")
            if not (m.get("target_column") or m.get("source_column")):
                continue
            for f in ("target_schema", "target_table", "target_column", "source_schema", "source_table", "source_column"):
                if m.get(f):
                    m[f] = m[f].strip().upper().replace(" ", "_")
            m.update({"id": f"M{len(rows_out) + 1:03d}", "where": f"{t['where']} row {k}" if not t["where"].startswith("page") else f"{t['where']}, row {k}"})
            rows_out.append(m)
    return rows_out


# ------------------------------------------------------------------ type helpers
_TYPE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9_ ]*?)\s*(?:\(\s*(\d+)\s*(?:,\s*(-?\d+))?\s*(?:BYTE|CHAR)?\s*\))?\s*$", re.I)


def parse_type(t: str) -> Optional[Dict[str, Any]]:
    m = _TYPE.match(t or "")
    if not m:
        return None
    base = m.group(1).upper().strip()
    fam = "string" if any(x in base for x in ("CHAR", "TEXT", "CLOB", "STRING")) else \
          "number" if any(x in base for x in ("NUMBER", "NUMERIC", "INT", "DECIMAL", "FLOAT", "DOUBLE", "BIGINT")) else \
          "date" if any(x in base for x in ("DATE", "TIME")) else "other"
    return {"base": base, "family": fam, "len": int(m.group(2)) if m.group(2) else None, "scale": int(m.group(3)) if m.group(3) else None}


def _yes(v: str) -> Optional[bool]:
    s = _norm(v)
    if s in ("y", "yes", "true", "1", "nullable", "null", "optional"):
        return True
    if s in ("n", "no", "false", "0", "not null", "mandatory", "required"):
        return False
    return None


def _direct(t: str) -> bool:
    s = _norm(t)
    return not s or s in ("direct", "direct move", "direct map", "as is", "straight move", "1:1", "move", "copy", "same")


def logic_columns(expr: str) -> Tuple[Optional[List[str]], Optional[str]]:
    try:
        tree = sqlglot.parse_one(expr, read="oracle")
    except Exception as exc:                                      # noqa: BLE001
        return None, str(exc).splitlines()[0][:200]
    return sorted({c.name.upper() for c in tree.find_all(exp.Column) if c.name}), None


# ------------------------------------------------------------------ checks
def check(doc: Dict[str, Any], rows: List[Dict[str, Any]], catalog: Optional[Dict[str, Dict[str, Dict[str, Any]]]] = None) -> List[Dict[str, Any]]:
    """catalog: {"SCHEMA.TABLE": {"COLUMN": {"type": "VARCHAR2(20)", "nullable": True}}} from the database (optional)."""
    F: List[Dict[str, Any]] = []

    def add(sev, typ, where, target, message, evidence, rec, rows_=None):
        F.append({"id": f"F{len(F) + 1:03d}", "severity": sev, "type": typ, "where": where, "target": target,
                  "message": message, "evidence": evidence, "recommendation": rec, "rows": rows_ or [], "source": "python"})
    if not rows:
        add("critical", "no_mapping", doc.get("name"), "", "No source-to-target mapping table was found in the document.",
            f"{len(doc.get('tables') or [])} table(s) and {len(doc.get('text') or [])} text block(s) read.",
            "Add a table with Target Table, Target Column, Source Table, Source Column and Transformation columns, or upload the mapping workbook.")
    by_target = defaultdict(list)
    for r in rows:
        tgt = f"{r.get('target_schema') or '?'}.{r.get('target_table') or '?'}"
        by_target[tgt].append(r)
        tc, sc = r.get("target_column"), r.get("source_column")
        if not r.get("target_table"):
            add("critical", "missing_column", r["where"], tgt, "Target table is not given.", f"row {r['id']}", "Fill in the target table for every mapping row.", [r["id"]])
        if not tc:
            add("critical", "missing_column", r["where"], tgt, "Target column is not given.", f"source {sc}", "Name the target column this source feeds, or remove the row.", [r["id"]])
        if tc and not sc and not r.get("default") and not r.get("logic_sql") and _direct(r.get("transformation", "")):
            add("high", "mapping_mismatch", r["where"], tgt, f"{tc} has no source column, default or logic.", "source, default and logic are empty",
                "Say where the value comes from: a source column, a default, or a derivation rule.", [r["id"]])
        tt, st = parse_type(r.get("target_type", "")), parse_type(r.get("source_type", ""))
        if tt and st:
            if tt["family"] != st["family"] and _direct(r.get("transformation", "")) and not r.get("logic_sql"):
                add("high", "type_mismatch", r["where"], tgt, f"{sc} ({r['source_type']}) moves into {tc} ({r['target_type']}) with no conversion.",
                    f"{st['family']} -> {tt['family']}", f"Add the conversion, e.g. TO_{'DATE' if tt['family'] == 'date' else 'NUMBER' if tt['family'] == 'number' else 'CHAR'}({sc}, ...), or align the types.", [r["id"]])
            elif tt["family"] == st["family"] == "string" and tt["len"] and st["len"] and st["len"] > tt["len"] and _direct(r.get("transformation", "")) and not r.get("logic_sql"):
                add("high", "length_truncation", r["where"], tgt, f"{tc} is shorter than its source: {r['target_type']} < {r['source_type']}.",
                    f"source {st['len']} > target {tt['len']}", f"Widen {tc} to at least {st['len']} or document a SUBSTR rule.", [r["id"]])
            elif tt["family"] == st["family"] == "number" and tt["len"] and st["len"] and (st["len"] - (st["scale"] or 0)) > (tt["len"] - (tt["scale"] or 0)):
                add("high", "length_truncation", r["where"], tgt, f"{tc} cannot hold all digits of {sc}: {r['target_type']} vs {r['source_type']}.",
                    "integer digits would overflow", "Increase the target precision.", [r["id"]])
        tnull, snull = _yes(r.get("nullable", "")), None
        if catalog and r.get("source_table"):
            sc_meta = (catalog.get(f"{r.get('source_schema')}.{r.get('source_table')}") or {}).get(sc or "")
            snull = sc_meta.get("nullable") if sc_meta else None
        if tnull is False and snull is True and not r.get("default"):
            add("high", "null_handling", r["where"], tgt, f"{tc} is NOT NULL but its source {sc} can be null and no default is given.",
                "source nullable in the database", f"Add a default (e.g. NVL({sc}, ...)) or a rule for null source rows.", [r["id"]])
        txt = f"{r.get('transformation', '')} {r.get('logic_sql', '')}"
        hits = [w for w in AMBIGUOUS if re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", txt.lower())]
        if hits:
            add("medium", "transformation_logic", r["where"], tgt, f"The rule for {tc} is not testable as written ({', '.join(hits)}).",
                txt.strip()[:200], "State the exact rule with values and conditions, so a test can check it.", [r["id"]])
        if not _direct(r.get("transformation", "")) and not r.get("logic_sql"):
            add("medium", "transformation_logic", r["where"], tgt, f"{tc} has a transformation described in words but no logic.",
                r.get("transformation", "")[:200], "Add the SQL expression (Claude can draft it - review it before use).", [r["id"]])
        if r.get("logic_sql"):
            cols, err = logic_columns(r["logic_sql"])
            if err:
                add("high", "transformation_logic", r["where"], tgt, f"The logic for {tc} is not valid SQL.", err, "Correct the expression.", [r["id"]])
            elif catalog and r.get("source_table"):
                known = set((catalog.get(f"{r.get('source_schema')}.{r.get('source_table')}") or {}).keys())
                unknown = [c for c in cols if known and c not in known]
                if unknown:
                    add("high", "missing_column", r["where"], tgt, f"The logic for {tc} uses columns not in {r.get('source_table')}: {', '.join(unknown)}.",
                        r["logic_sql"][:200], "Fix the column names or name the other source table.", [r["id"]])
        if tc and (len(tc) > 128 or not re.fullmatch(r"[A-Z][A-Z0-9_$#]*", tc)):
            add("low", "naming", r["where"], tgt, f"Target column name '{tc}' is not a valid Oracle identifier.", tc, "Use upper case letters, digits and underscores.", [r["id"]])
    for tgt, rs in by_target.items():
        dup = [c for c, n in Counter(r.get("target_column") for r in rs if r.get("target_column")).items() if n > 1]
        for c in dup:
            ids = [r["id"] for r in rs if r.get("target_column") == c]
            add("high", "duplicate", ", ".join(r["where"] for r in rs if r["id"] in ids[:3]), tgt, f"{c} is mapped {len(ids)} times.",
                ", ".join(ids), "Keep one mapping per target column, or document which wins.", ids)
        if not any(_yes(r.get("key", "")) or _norm(r.get("key", "")) in ("pk", "key", "primary key", "bk") for r in rs):
            add("medium", "key_mismatch", tgt, tgt, f"No key column is marked for {tgt}.", f"{len(rs)} mapping rows",
                "Mark the primary or business key, so reconciliation can compare row by row (until then the Studio guesses from *_KEY / *_ID columns).")
    if catalog:
        for tgt, rs in by_target.items():
            meta = catalog.get(tgt)
            if meta is None:
                add("high", "missing_column", tgt, tgt, f"Target table {tgt} was not found in the database.", "catalog lookup", "Check the schema and table name, or create the table.")
                continue
            for r in rs:
                tc = r.get("target_column")
                if tc and tc not in meta:
                    add("high", "missing_column", r["where"], tgt, f"Target column {tc} does not exist in {tgt}.", "catalog lookup", "Fix the name or add the column.", [r["id"]])
                elif tc and r.get("target_type"):
                    a, b = parse_type(r["target_type"]), parse_type(meta[tc].get("type", ""))
                    if a and b and (a["family"] != b["family"] or (a["len"] and b["len"] and a["len"] != b["len"])):
                        add("high", "type_mismatch", r["where"], tgt, f"The document says {tc} is {r['target_type']}; the database has {meta[tc].get('type')}.",
                            "catalog lookup", "Update the document or the table so they agree.", [r["id"]])
            documented = {r.get("target_column") for r in rs}
            extra = [c for c in meta if c not in documented]
            if extra and len(extra) <= 40:
                add("low", "extra_column", tgt, tgt, f"{len(extra)} column(s) in {tgt} are not in the document.", ", ".join(extra[:12]), "Document how they are filled, or confirm they are out of scope.")
    for b in (doc.get("text") or [])[:4000]:
        hits = [w for w in ("tbd", "tbc", "to be decided", "to be confirmed", "??") if w in b["text"].lower()]
        if hits:
            add("medium", "transformation_logic", b["where"], "", "Open item in the requirement text.", b["text"][:220], "Resolve it before testing; an open rule cannot be tested.")
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    F.sort(key=lambda f: (order.get(f["severity"], 9), f["target"]))
    for i, f in enumerate(F, 1):
        f["id"] = f"F{i:03d}"
    return F


# ------------------------------------------------------------------ reconciliation SQL
def _ref(schema: str, table: str, schemas: Dict[str, str], links: Dict[str, str]) -> str:
    sch = (schemas or {}).get(schema, schema) if schema else ""
    link = (links or {}).get(schema) or (links or {}).get(f"{schema}.{table}")
    base = f"{sch}.{table}" if sch else table
    return f"{base}@{link}" if link else base


def _qualify(expr: str, alias: str) -> str:
    try:
        tree = sqlglot.parse_one(expr, read="oracle")
    except Exception:                                             # noqa: BLE001
        return expr
    for c in tree.find_all(exp.Column):
        if not c.table:
            c.set("table", exp.to_identifier(alias))
    return tree.sql(dialect="oracle")


def recon_tests(rows: List[Dict[str, Any]], schemas: Optional[Dict[str, str]] = None, links: Optional[Dict[str, str]] = None,
                filters: Optional[Dict[str, Dict[str, str]]] = None, keys: Optional[Dict[str, List[str]]] = None) -> List[Dict[str, Any]]:
    tests: List[Dict[str, Any]] = []
    by_target = defaultdict(list)
    for r in rows:
        if r.get("target_table") and r.get("target_column"):
            by_target[(r.get("target_schema") or "", r["target_table"])].append(r)
    for (ts, tt), rs in by_target.items():
        tgt_name = f"{ts}.{tt}" if ts else tt
        srcs = Counter((r.get("source_schema") or "", r.get("source_table")) for r in rs if r.get("source_table"))
        if not srcs:
            continue
        (ss, st), _ = srcs.most_common(1)[0]
        src_name = f"{ss}.{st}" if ss else st
        T, S = _ref(ts, tt, schemas or {}, links or {}), _ref(ss, st, schemas or {}, links or {})
        flt = (filters or {}).get(tgt_name) or {}
        tw = f" WHERE {flt['target']}" if flt.get("target") else ""
        sw = f" WHERE {flt['source']}" if flt.get("source") else ""
        tq = f"(SELECT * FROM {T}{tw})" if tw else T
        sq = f"(SELECT * FROM {S}{sw})" if sw else S
        direct = [r for r in rs if (r.get("source_table") == st and (r.get("source_schema") or "") == ss and r.get("source_column"))]
        key_cols = (keys or {}).get(tgt_name) or [r["target_column"] for r in rs if _yes(r.get("key", "")) or _norm(r.get("key", "")) in ("pk", "key", "primary key", "bk")]
        key_pairs = [(r["target_column"], r["source_column"]) for r in direct if r["target_column"] in key_cols and _direct(r.get("transformation", "")) and not r.get("logic_sql")]
        guessed = False
        if not key_pairs:
            key_pairs = [(r["target_column"], r["source_column"]) for r in direct if re.search(r"(_KEY|_ID|_NBR)$", r["target_column"]) and _direct(r.get("transformation", "")) and not r.get("logic_sql")][:2]
            guessed = bool(key_pairs)
        n = 0

        def add(title, category, sql, expected, severity, row_ids, kind):
            nonlocal n
            n += 1
            tests.append({"id": f"{tt[:18]}_R{n:02d}", "target": tgt_name, "source": src_name, "title": title, "category": category,
                          "sql": sql, "expected": expected, "severity": severity, "rows": row_ids, "kind": kind, "origin": "studio"})
        add(f"{tgt_name} row count matches {src_name}", "reconciliation",
            f"SELECT ABS((SELECT COUNT(*) FROM {sq} s) - (SELECT COUNT(*) FROM {tq} t)) AS DIFF_COUNT FROM DUAL", "= 0", "high", [], "count")
        if key_pairs:
            sk = ", ".join(s for _, s in key_pairs)
            tk = ", ".join(t for t, _ in key_pairs)
            note = " (key guessed from *_KEY/_ID columns)" if guessed else ""
            add(f"Every {src_name} key reaches {tgt_name}{note}", "reconciliation",
                f"SELECT COUNT(*) AS FAIL_COUNT FROM (SELECT {sk} FROM {sq} MINUS SELECT {tk} FROM {tq})", "= 0", "critical", [], "keys_missing")
            add(f"{tgt_name} has no keys that are not in {src_name}{note}", "reconciliation",
                f"SELECT COUNT(*) AS FAIL_COUNT FROM (SELECT {tk} FROM {tq} MINUS SELECT {sk} FROM {sq})", "= 0", "high", [], "keys_extra")
            on = " AND ".join(f"t.{t} = s.{s}" for t, s in key_pairs)
            for r in rs:
                tc = r["target_column"]
                if tc in [t for t, _ in key_pairs]:
                    continue
                if r.get("logic_sql"):
                    e = _qualify(r["logic_sql"], "s")
                    add(f"{tc} follows its rule: {r.get('transformation') or r['logic_sql']}"[:140], "s2t_mapping",
                        f"SELECT COUNT(*) AS DIFF_COUNT FROM {tq} t JOIN {sq} s ON {on} WHERE DECODE(t.{tc}, {e}, 0, 1) = 1", "= 0", "high", [r["id"]], "transform")
                elif r.get("source_column") and r in direct and _direct(r.get("transformation", "")):
                    add(f"{tc} equals {src_name}.{r['source_column']}", "s2t_mapping",
                        f"SELECT COUNT(*) AS DIFF_COUNT FROM {tq} t JOIN {sq} s ON {on} WHERE DECODE(t.{tc}, s.{r['source_column']}, 0, 1) = 1", "= 0", "high", [r["id"]], "direct")
        for r in rs:
            tc = r["target_column"]
            if _yes(r.get("nullable", "")) is False:
                add(f"{tc} is never NULL", "completeness", f"SELECT COUNT(*) AS FAIL_COUNT FROM {tq} t WHERE t.{tc} IS NULL", "= 0", "high", [r["id"]], "not_null")
            if r.get("default") and r.get("source_column") and key_pairs:
                on = " AND ".join(f"t.{t} = s.{s}" for t, s in key_pairs)
                d = r["default"] if re.fullmatch(r"-?\d+(\.\d+)?", r["default"]) or r["default"].startswith("'") else "'" + r["default"].replace("'", "''") + "'"
                add(f"{tc} gets its default {r['default']} when {r['source_column']} is NULL", "s2t_mapping",
                    f"SELECT COUNT(*) AS FAIL_COUNT FROM {tq} t JOIN {sq} s ON {on} WHERE s.{r['source_column']} IS NULL AND DECODE(t.{tc}, {d}, 0, 1) = 1", "= 0", "medium", [r["id"]], "default")
            tp = parse_type(r.get("target_type", ""))
            if tp and tp["family"] == "string" and tp["len"]:
                add(f"{tc} fits {r['target_type']}", "validity", f"SELECT COUNT(*) AS FAIL_COUNT FROM {tq} t WHERE LENGTH(t.{tc}) > {tp['len']}", "= 0", "medium", [r["id"]], "length")
    return tests


_REF = re.compile(r"\b([A-Z][A-Z0-9_$#]*)\.([A-Z][A-Z0-9_$#]*)(@[A-Z][A-Z0-9_$#.]*)?", re.I)


def rewrite(sql: str, schemas: Dict[str, str], links: Dict[str, str], aliases: Iterable[str] = ("T", "S")) -> str:
    """Apply schema overrides and database links to SQL someone may have edited.
    Only SCHEMA.TABLE references are touched (not alias.column), and nothing inside quotes."""
    al = {a.upper() for a in aliases}
    parts = re.split(r"('(?:[^']|'')*')", sql)
    for i in range(0, len(parts), 2):
        def sub(m):
            sch, tbl, _ = m.group(1).upper(), m.group(2).upper(), m.group(3)
            if sch in al:
                return m.group(0)
            orig = next((k for k, v in schemas.items() if v.upper() == sch and k.upper() != sch), None)
            base_schema = orig or sch
            new = schemas.get(base_schema, schemas.get(sch, sch))
            link = links.get(base_schema) or links.get(f"{base_schema}.{tbl}")
            if sch not in {k.upper() for k in schemas} and sch not in {v.upper() for v in schemas.values()} and not link:
                return m.group(0)
            return f"{new}.{tbl}" + (f"@{link}" if link else "")
        parts[i] = _REF.sub(sub, parts[i])
    return "".join(parts)
