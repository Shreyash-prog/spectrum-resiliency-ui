"""The model: one JSON shape for entities, attributes, relationships, subject areas and a glossary, built from requirements or from the catalog.

Output only: nothing here writes to a database. The JSON is checked against MODEL_SCHEMA (jsonschema) and for broken references before it is used.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional

from . import classify

MAX_ENTITIES = 120
MAX_ATTRS = 400
KINDS = ["entity", "reference", "master", "transaction", "dimension", "fact", "hub", "link", "satellite"]
CARD = ["1", "0..1", "1..*", "0..*"]
KEYS = ["pk", "bk", "fk", "none"]

MODEL_SCHEMA: Dict[str, Any] = {
    "type": "object", "required": ["name", "entities"], "additionalProperties": True,
    "properties": {
        "name": {"type": "string", "minLength": 1, "maxLength": 120},
        "version": {"type": "integer"}, "domain": {"type": "string"}, "description": {"type": "string"},
        "subject_areas": {"type": "array", "items": {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}, "description": {"type": "string"}, "entities": {"type": "array", "items": {"type": "string"}}}}},
        "entities": {"type": "array", "maxItems": MAX_ENTITIES, "items": {"type": "object", "required": ["name", "attributes"], "properties": {
            "name": {"type": "string", "minLength": 1, "maxLength": 128}, "definition": {"type": "string"}, "subject_area": {"type": "string"},
            "kind": {"enum": KINDS}, "schema": {"type": "string"}, "table": {"type": "string"}, "owner": {"type": "string"}, "classification": {"enum": list(classify.CLASSES)},
            "attributes": {"type": "array", "maxItems": MAX_ATTRS, "items": {"type": "object", "required": ["name"], "properties": {
                "name": {"type": "string", "minLength": 1, "maxLength": 128}, "type": {"type": "string"}, "nullable": {"type": "boolean"}, "key": {"enum": KEYS},
                "definition": {"type": "string"}, "classification": {"enum": list(classify.CLASSES)}, "tags": {"type": "array", "items": {"type": "string"}},
                "label": {"enum": ["verified", "inferred", "open"]}, "source": {"type": "object"}}}}}}},
        "relationships": {"type": "array", "items": {"type": "object", "required": ["from", "to"], "properties": {
            "name": {"type": "string"}, "from": {"type": "string"}, "to": {"type": "string"}, "from_card": {"enum": CARD}, "to_card": {"enum": CARD},
            "from_attr": {"type": "array", "items": {"type": "string"}}, "to_attr": {"type": "array", "items": {"type": "string"}},
            "identifying": {"type": "boolean"}, "inferred": {"type": "boolean"}}}},
        "glossary": {"type": "array", "items": {"type": "object", "required": ["term"], "properties": {"term": {"type": "string"}, "definition": {"type": "string"}}}},
        "assumptions": {"type": "array", "items": {"type": "string"}}, "open_questions": {"type": "array", "items": {"type": "string"}}}}


def ident(s: Any) -> str:
    """A safe SQL/model identifier: letters, digits and underscores, not starting with a digit."""
    t = re.sub(r"[^A-Za-z0-9_]+", "_", str(s or "").strip()).strip("_").upper()
    return ("X_" + t if t[:1].isdigit() else t) or "UNNAMED"


def _yes(v: Any) -> Optional[bool]:
    t = str(v or "").strip().lower()
    if t in ("y", "yes", "true", "1", "null", "nullable", "optional"):
        return True
    if t in ("n", "no", "false", "0", "not null", "mandatory", "required"):
        return False
    return None


def validate(model: Dict[str, Any]) -> List[str]:
    """Problems with a model, as plain sentences (empty list = fine): schema errors, duplicate names, relationships that point nowhere."""
    from jsonschema import Draft202012Validator
    errs = [f"{'/'.join(map(str, e.path)) or 'model'}: {e.message}"[:200] for e in Draft202012Validator(MODEL_SCHEMA).iter_errors(model)][:20]
    names = [e.get("name") for e in model.get("entities", []) if isinstance(e, dict)]
    dup = {n for n in names if names.count(n) > 1}
    if dup:
        errs.append("Duplicate entity names: " + ", ".join(sorted(map(str, dup))))
    have = set(names)
    for e in model.get("entities", []):
        an = [a.get("name") for a in e.get("attributes", []) if isinstance(a, dict)]
        d = {n for n in an if an.count(n) > 1}
        if d:
            errs.append(f"{e.get('name')}: duplicate attributes " + ", ".join(sorted(map(str, d))))
    for r in model.get("relationships", []):
        for end in ("from", "to"):
            if r.get(end) not in have:
                errs.append(f"Relationship {r.get('name') or ''} points to an unknown entity {r.get(end)!r}")
    return errs[:30]


def infer_relationships(entities: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Guess foreign keys: an attribute named like another entity's single key (or <entity>_ID / _KEY / _CD / _NO) points at it. Always marked inferred."""
    keyed: Dict[str, str] = {}
    for e in entities:
        pks = [a["name"] for a in e["attributes"] if a.get("key") in ("pk", "bk")]
        if len(pks) == 1:
            keyed[pks[0].upper()] = e["name"]
    out: List[Dict[str, Any]] = []
    seen = set()
    for e in entities:
        base = {x["name"].upper(): x["name"] for x in entities}
        for a in e["attributes"]:
            if a.get("key") == "pk" and len([b for b in e["attributes"] if b.get("key") == "pk"]) == 1:
                continue
            n = a["name"].upper()
            tgt = keyed.get(n)
            if not tgt:
                m = re.match(r"^(.+?)_(ID|KEY|KY|CD|NO|NUM|NBR)$", n)
                if m and m.group(1) in base:
                    tgt = base[m.group(1)]
            if tgt and tgt != e["name"] and (e["name"], a["name"], tgt) not in seen:
                seen.add((e["name"], a["name"], tgt))
                tgt_pk = next((b["name"] for b in next(x for x in entities if x["name"] == tgt)["attributes"] if b.get("key") in ("pk", "bk")), a["name"])
                if a.get("key") in (None, "none"):
                    a["key"] = "fk"
                out.append({"name": f"{e['name']}_{tgt}", "from": tgt, "to": e["name"], "from_card": "1", "to_card": "0..*" if a.get("nullable", True) else "1..*",
                            "from_attr": [tgt_pk], "to_attr": [a["name"]], "identifying": False, "inferred": True})
    return out


def _areas(entities: List[Dict[str, Any]], domain: str) -> List[Dict[str, Any]]:
    by: Dict[str, List[str]] = {}
    for e in entities:
        by.setdefault(e.get("subject_area") or "Unassigned", []).append(e["name"])
    return [{"name": k, "description": "", "entities": v} for k, v in sorted(by.items())]


def finish(model: Dict[str, Any]) -> Dict[str, Any]:
    model.setdefault("version", 1)
    model["subject_areas"] = model.get("subject_areas") or _areas(model["entities"], model.get("domain", ""))
    for e in model["entities"]:
        e["classification"] = e.get("classification") or classify.entity_class([a.get("classification", "internal") for a in e["attributes"]])
    return model


def from_requirements(extract: Dict[str, Any], name: str = "Model", domain: str = "") -> Dict[str, Any]:
    """A logical model from `req_extract.extract` output: the TARGET tables of the mapping become entities, their columns attributes (type, nullability, key),
    each attribute remembers its source. A requirement with no mapping rows yields an empty model plus the rules as open questions."""
    rows = extract.get("mapping_rows") or []
    d = classify.norm_domain(domain)
    ents: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        tt, tc = r.get("target_table"), r.get("target_column")
        if not tt or not tc:
            continue
        key = f"{r.get('target_schema') or ''}.{tt}"
        e = ents.setdefault(key, {"name": ident(tt), "schema": ident(r.get("target_schema")) if r.get("target_schema") else "", "table": ident(tt), "definition": "", "attributes": []})
        if any(a["name"] == ident(tc) for a in e["attributes"]):
            continue
        nullable = _yes(r.get("nullable"))
        k = "pk" if str(r.get("key") or "").strip().lower() in ("y", "yes", "pk", "true", "1", "primary", "primary key") else "none"
        cc = classify.column_class(tc, str(r.get("transformation") or ""), d)
        a = {"name": ident(tc), "type": str(r.get("target_type") or "VARCHAR2(255)"), "nullable": True if nullable is None and k != "pk" else (False if k == "pk" else bool(nullable)),
             "key": k, "definition": str(r.get("transformation") or "")[:300], "classification": cc["class"], "tags": cc["tags"], "label": cc["label"],
             "source": {k2: r.get(f"source_{k2}") for k2 in ("schema", "table", "column") if r.get(f"source_{k2}")}}
        if len(e["attributes"]) < MAX_ATTRS:
            e["attributes"].append(a)
    entities = list(ents.values())[:MAX_ENTITIES]
    for e in entities:
        ta = classify.table_area(e["name"], "", [a["name"] for a in e["attributes"]], d)
        e["subject_area"] = ta["area"]
        e["kind"] = "reference" if ta["area"] == "Reference data" else "entity"
    m = {"name": name or "Model", "domain": d, "description": f"Logical model proposed from {extract.get('document', {}).get('name', 'a requirement')}.", "entities": entities,
         "relationships": infer_relationships(entities), "glossary": [], "assumptions": ["Entities are the target tables of the mapping; relationships are inferred from key names and need confirmation."],
         "open_questions": [f"Rule to confirm: {x.get('text', x) if isinstance(x, dict) else x}"[:200] for x in (extract.get("rules") or [])[:10]]}
    if not entities:
        m["open_questions"].insert(0, "The requirement has no mapping rows, so no entities could be built. Provide the entities or a mapping workbook.")
    return finish(m)


def from_catalog(ctx: Dict[str, Any], schema: str, tables: Optional[Iterable[str]] = None, words: str = "", domain: str = "", name: str = "") -> Dict[str, Any]:
    """A logical model from the catalog, read through the guarded, read-only catalog tools (describe_table, find_table). Subject areas and sensitivity are
    inferred from names and comments and carry a label; nothing is read from the data."""
    from .. import tools
    d = classify.norm_domain(domain)
    sch = ident(schema)
    names: List[str] = [ident(t) for t in (tables or [])]
    if not names and words:
        found = tools.find_table(ctx, tools.question_words(words) or words.split(), 40, sch)
        names = [ident(c.get("table")) for c in (found.get("candidates") or found.get("tables") or [])][:40]
    names = list(dict.fromkeys(names))[:40]
    entities: List[Dict[str, Any]] = []
    skipped: List[str] = []
    for t in names:
        try:
            info = tools.describe_table(ctx, sch, t)
        except Exception as exc:                                       # noqa: BLE001
            skipped.append(f"{t}: {str(exc)[:100]}")
            continue
        pk = {str(p).upper() for p in info.get("primary_key") or []}
        attrs = []
        for c in (info.get("columns") or [])[:MAX_ATTRS]:
            cc = classify.column_class(c["name"], c.get("comment") or "", d)
            attrs.append({"name": ident(c["name"]), "type": str(c.get("type") or "VARCHAR2(255)"), "nullable": bool(c.get("nullable", True)) and ident(c["name"]) not in pk,
                          "key": "pk" if ident(c["name"]) in pk else "none", "definition": str(c.get("comment") or "")[:300], "classification": cc["class"], "tags": cc["tags"], "label": cc["label"]})
        ta = classify.table_area(t, info.get("comment") or "", [a["name"] for a in attrs], d)
        entities.append({"name": t, "schema": sch, "table": t, "definition": str(info.get("comment") or "")[:300], "subject_area": ta["area"],
                         "kind": "reference" if ta["area"] == "Reference data" else "entity", "attributes": attrs,
                         "categorisation": {"area": ta["area"], "evidence": ta["evidence"], "confidence": ta["confidence"], "label": ta["label"]}})
    m = {"name": name or f"{sch} catalog model", "domain": d, "description": f"Logical model proposed from the catalog metadata of schema {sch}.", "entities": entities,
         "relationships": infer_relationships(entities), "glossary": [],
         "assumptions": ["Read from catalog metadata only (names, types, comments, keys); no data values were read.", "Subject areas, sensitivity and relationships are inferred from names and need an owner's confirmation."],
         "open_questions": ([f"Not readable: {s}" for s in skipped][:10] + ["Business definitions are missing wherever a comment is empty."])}
    return finish(m)
