"""Standalone export entry points: render a checked export model into html, pptx, xlsx, docx or pdf, and describe what is on offer."""
from __future__ import annotations

from typing import Any, Dict, List

from . import export_model, export_office, html_export, palettes

LABELS = {"html": "Interactive HTML", "pptx": "PowerPoint", "xlsx": "Excel", "docx": "Word", "pdf": "PDF"}
NOTES = {"html": "One file that works offline: light and dark mode, colour palettes, per-chart download, data table, sortable tables.",
         "pptx": "One slide per chart with an editable native chart, plus a data slide, a title slide and a coloured theme.",
         "xlsx": "Native Excel charts, a data sheet per chart with banding and colour scales, a palette sheet.",
         "docx": "Headings, narrative, charts as small colour-matched images, styled tables.",
         "pdf": "Print-ready PDF with colour-matched charts and styled tables."}
EXT = {"html": "html", "pptx": "pptx", "xlsx": "xlsx", "docx": "docx", "pdf": "pdf"}


def render(fmt: str, m: "export_model.Model") -> bytes:
    if fmt == "html":
        return html_export.render_export(m)                   # the page turns {verified} labels into trust chips itself
    try:                                                      # the Office / PDF files get the labels as [Verified, Q64] / [Inferred] / [Open], never raw braces
        import dataclasses
        from .. import answer_doc
        m = dataclasses.replace(m, markdown=answer_doc.label_text(m.markdown))
    except Exception:  # noqa: BLE001
        pass
    if fmt == "pptx":
        return export_office.render_pptx(m)
    if fmt == "xlsx":
        return export_office.render_xlsx(m)
    if fmt == "docx":
        return export_office.render_docx(m)
    if fmt == "pdf":
        return export_office.render_pdf(m)
    raise export_model.ExportError(f"Unknown format {fmt!r}. Use one of {', '.join(export_model.FORMATS)}.")


def options() -> Dict[str, Any]:
    return {
        "formats": [{"id": f, "label": LABELS[f], "media_type": export_model.MEDIA[f], "extension": EXT[f], "note": NOTES[f], "themes": ["light", "dark"] if f in ("html", "pptx") else ["light"]}
                    for f in export_model.FORMATS],
        "palettes": [{"id": p["id"], "name": p["name"], "note": p["note"], "patterns": bool(p["patterns"]), "default": p["id"] == palettes.DEFAULT,
                      "swatches": {"light": p["light"]["cat"][:8], "dark": p["dark"]["cat"][:8]}, "sequential": {"light": p["light"]["seq"], "dark": p["dark"]["seq"]},
                      "diverging": {"light": p["light"]["div"], "dark": p["dark"]["div"]}, "status": p["status"]} for p in palettes.PALETTES],
        "themes": ["light", "dark"], "defaults": {"palette": palettes.DEFAULT, "theme": "light", "persist": False},
        "limits": {"max_body_bytes": export_model.MAX_BODY, "max_charts": export_model.MAX_CHARTS, "max_tables": export_model.MAX_TABLES, "max_rows_per_table": export_model.MAX_ROWS},
        "chart_types": list(__import__("daa.filegen", fromlist=["CHART_TYPES"]).CHART_TYPES),
        "request": {"path": "/api/v1/copilot/export/{format}", "method": "POST",
                    "body": {"title": "str", "subtitle": "str", "chart": "spec", "charts": "[spec]", "tables": "[{name, columns, rows, caption}]", "kpis": "[{label, value, delta, tone}]",
                             "markdown": "str ([[chart:N]] places chart N)", "queries": "[{query_id, purpose, sql, env, db, row_count}]", "what_changed": "str | [str]",
                             "palette": "palette id", "theme": "light | dark", "persist": "bool (default false: nothing is stored)", "filename": "str"},
                    "response_headers": ["X-Export-Bytes", "X-Export-Format", "X-Report-Id (only when persist)", "X-Report-Url (only when persist)"]},
    }
