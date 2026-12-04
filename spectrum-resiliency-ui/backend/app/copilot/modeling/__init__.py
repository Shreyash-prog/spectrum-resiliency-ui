"""Data modeling: a model JSON (from requirements or the catalog), classification, an ERD drawn natively, and exports to open formats, modeling-tool packs and documents.

All of it is output only. See model.py (shape and builders), classify.py (subject areas and sensitivity), erd.py (diagrams), export.py (formats).
`SLASH_ENTRIES` lists the `/` intents for the chat box: the UI reads them, the backend only exports them.
"""
from . import classify, erd, export, model                         # noqa: F401

LAST: dict = {}        # the last model built by this process, per person (an MCP server process lives for one run)


def summary(m: dict) -> dict:
    """What the agent sees after building a model: counts, the entities with their keys, relationships and open questions, and the validation result."""
    return {"ok": True, "name": m.get("name"), "domain": m.get("domain"), "entities": [{"name": e["name"], "subject_area": e.get("subject_area"), "kind": e.get("kind"), "classification": e.get("classification"),
            "attributes": len(e["attributes"]), "keys": [a["name"] for a in e["attributes"] if a.get("key") in ("pk", "bk")]} for e in m["entities"]],
            "relationships": [{"parent": r["from"], "child": r["to"], "cardinality": f"{r.get('from_card', '1')} to {r.get('to_card', '0..*')}", "inferred": r.get("inferred", False)} for r in m.get("relationships", [])],
            "subject_areas": [{"name": s["name"], "entities": len(s.get("entities", []))} for s in m.get("subject_areas", [])],
            "assumptions": m.get("assumptions", []), "open_questions": m.get("open_questions", []), "problems": model.validate(m),
            "note": "The model is kept for export_model. Output only: nothing was written to any database."}


SLASH_ENTRIES = [
    {"cmd": "/model", "label": "Design a model", "hint": "Subject areas, entities and relationships from a requirement or the catalog, with documents for your modeling tool",
     "prefix": "Design a data model for ", "example": "Design a data model for the attached requirement, star schema, and export the data dictionary"},
    {"cmd": "/categorise", "label": "Categorise tables", "hint": "Subject area and sensitivity for tables and columns, with evidence and confidence",
     "prefix": "Categorise the tables in schema ", "example": "Categorise the tables in schema CHARTER by domain and sensitivity"},
]
