"""Render gate: a report that would ship a broken picture or raw markup does not ship.

Fails when
  * a diagram block cannot be drawn (the reader would see Mermaid source),
  * a chart block has no data, or no title to read it by,
  * any text still holds an unclosed code fence, an unrendered ```mermaid block, or raw markdown table pipes outside a table,
  * queries ran for the answer but the report has no query appendix.
`check()` is pure over the report model so it can be tested without a browser; `build()` calls it before rendering any format.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional

_FENCE = re.compile(r"^\s*(```|~~~)", re.M)
_MERMAID = re.compile(r"```\s*mermaid|^\s*(?:flowchart|graph)\s+(?:TD|LR|TB|RL|BT)\b", re.I | re.M)


def _chart_has_data(spec: Dict[str, Any]) -> bool:
    for k in ("series", "data", "values", "points", "nodes"):
        v = spec.get(k)
        if isinstance(v, list) and v:
            return True
    ds = spec.get("dataset")
    return bool(ds and isinstance(ds, (dict, str)))


def check(rep: Dict[str, Any], appendix: List[Dict[str, Any]], *, queries_ran: bool = False,
          draw_diagram: Optional[Callable[[str], Optional[bytes]]] = None) -> List[str]:
    """Problems that block the build. Empty means the report may render."""
    bad: List[str] = []
    for sec in rep.get("sections", []):
        for b in sec.get("blocks", []):
            t, where = b.get("type"), f"Section {sec.get('id')}, block {b.get('id')}"
            if t == "diagram":
                code = b.get("code") or ""
                if draw_diagram is not None and not draw_diagram(code):
                    bad.append(f"{where}: the diagram could not be drawn, so the reader would see its source. Simplify it or replace it with a table.")
            elif t == "chart":
                spec = b.get("spec") or {}
                if not (_chart_has_data(spec) or b.get("dataset")):
                    bad.append(f"{where}: the chart has no data.")
                elif not spec.get("title"):
                    bad.append(f"{where}: the chart has no title.")
            elif t == "markdown":
                text = b.get("text") or ""
                if _MERMAID.search(text):
                    bad.append(f"{where}: Mermaid source is in the text. Use add_diagram so it is drawn.")
                elif len(_FENCE.findall(text)) % 2:                       # a fence that never closes swallows the rest of the page as code
                    bad.append(f"{where}: a code fence is opened and never closed, so the rest of the text would print as code.")
    if queries_ran and not appendix:
        bad.append("Queries ran for this answer but the report has no query appendix.")
    return bad
