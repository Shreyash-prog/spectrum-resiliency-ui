"""A requirement, in structure: mapping rows, business rules, the table inventory and the column graph, from a document or pasted text.

Reads with the same parsers the S2TM screen uses (req_doc for the rows, workbook_lineage for the inventory and graph), so both agree. Read-only.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

from ..services import req_doc, workbook_lineage

_RULE = re.compile(r"\b(must|shall|should|needs? to|required to|derive[ds]?|calculate[ds]?|compute[ds]?|default(?:s)? to|only if|if\b.+\bthen|when\b.+\b(?:set|use|load)|exclude|include|filter|deduplicate|truncate|incremental|history|scd)\b", re.I)


def load_attachment(actor: str, doc_id: int) -> Tuple[str, bytes]:
    """(file name, bytes) of one of the person's own attachments. Raises LookupError for anything else."""
    from daa import documents
    from ..daa_bridge import runtime
    runtime.install()
    uid = runtime.provision_user(actor, "", "")
    row = documents.get_doc(int(doc_id), uid)
    if not row or not os.path.exists(str(row["storage_path"])):
        raise LookupError("That document is not one of your attachments.")
    with open(str(row["storage_path"]), "rb") as f:
        return str(row["file_name"]), f.read(req_doc.MAX_BYTES + 1)


def rules_from_text(text: str, limit: int = 60) -> List[Dict[str, Any]]:
    out = []
    for i, s in enumerate(re.split(r"(?<=[.!?])\s+|\n+", text or "")):
        s = s.strip()
        if 12 <= len(s) <= 500 and _RULE.search(s):
            out.append({"n": len(out) + 1, "rule": s})
            if len(out) >= limit:
                break
    return out


def extract(name: str, data: bytes, max_rows: int = 400) -> Dict[str, Any]:
    doc = req_doc.extract(name, data)
    rows = req_doc.mappings(doc)
    text = "\n".join(b["text"] for b in doc.get("text") or [])
    rules = rules_from_text(text)
    lin = workbook_lineage.build(rows) if rows else {"inventory": [], "defects": [], "edges": [], "sql_cells": []}
    return {"document": {"name": doc["name"], "kind": doc["kind"], "tables": len(doc["tables"]), "text_blocks": len(doc["text"])},
            "mapping_rows": rows[:max_rows], "mapping_rows_total": len(rows), "rules": rules, "inventory": lin["inventory"], "defects": lin["defects"],
            "sql_cells": lin["sql_cells"][:100], "truncated": len(rows) > max_rows}


def extract_text_only(text: str) -> Dict[str, Any]:
    """A pasted requirement: no document structure, so only the rules are pulled out; the rest is for Claude to read."""
    return {"document": {"name": "pasted requirement", "kind": "text"}, "mapping_rows": [], "mapping_rows_total": 0, "rules": rules_from_text(text),
            "inventory": [], "defects": [], "sql_cells": [], "truncated": False}
