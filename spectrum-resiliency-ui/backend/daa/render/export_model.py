"""The request for a standalone export, checked and normalised once, then handed to every format renderer.

One model carries a chart, a list of charts, tables, KPI tiles, narrative markdown, the queries behind it and a "what changed" note.
Limits are enforced here (not in each renderer), and every chart spec goes through filegen.validate_chart, so only known kinds get in.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .. import filegen
from . import palettes

FORMATS = ("html", "pptx", "xlsx", "pdf", "docx")
MEDIA = {"html": "text/html; charset=utf-8", "pdf": "application/pdf",
         "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
         "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
MAX_BODY = 5 * 1024 * 1024
MAX_CHARTS, MAX_TABLES, MAX_ROWS, MAX_COLS, MAX_KPIS, MAX_QUERIES, MAX_TEXT = 40, 20, 5000, 60, 24, 60, 200_000


class ExportError(ValueError):
    pass


@dataclass
class Model:
    title: str = "Report"
    subtitle: str = ""
    markdown: str = ""
    charts: List[Dict[str, Any]] = field(default_factory=list)
    tables: List[Dict[str, Any]] = field(default_factory=list)
    kpis: List[Dict[str, Any]] = field(default_factory=list)
    queries: List[Dict[str, Any]] = field(default_factory=list)
    what_changed: str = ""
    env: str = ""
    db: str = ""
    palette: Dict[str, Any] = field(default_factory=dict)
    theme: str = "light"

    def tone(self, theme: Optional[str] = None) -> Dict[str, Any]:
        return self.palette[theme or self.theme]

    def cat(self, theme: Optional[str] = None) -> List[str]:
        return self.tone(theme)["cat"]


def _s(v: Any, n: int) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(v if v is not None else ""))[:n]


def _cell(v: Any) -> Any:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v if v == v and abs(v) != float("inf") else None
    return None if v is None else _s(v, 500)


def _from_ui(sp: Any) -> Any:
    """The in-app chart menu sends {kind, title, x, series:[{name, data}], y_labels?, matrix?}; the agent's own charts use
    {labels, series:[{name, values}]}. Accept both: translate the first into the second before validation."""
    if not isinstance(sp, dict) or ("labels" in sp and "x" not in sp):
        return sp
    out = dict(sp)
    x = out.pop("x", None)
    kind = str(out.get("kind") or out.get("type") or "").lower()
    if "type" not in out and kind:
        out["type"] = kind
    if kind == "heatmap" and out.get("matrix") is not None:
        out["labels"] = x or []
        out["series"] = [{"name": str(out.get("title") or "value"), "values": out.pop("matrix")}]
        return out
    ser = []
    for s_ in out.get("series") or []:
        if isinstance(s_, dict) and "values" not in s_ and "data" in s_:
            s_ = {**{k: v for k, v in s_.items() if k != "data"}, "values": s_["data"]}
            if s_.pop("line", None):
                s_["type"] = "line"
        ser.append(s_)
    if kind == "scatter" and x is not None:
        ser = [{**s_, "values": [[a, b] for a, b in zip(x, s_.get("values") or [])]} if isinstance(s_, dict) else s_ for s_ in ser]
        x = None
    out["series"] = ser
    if x is not None:
        out["labels"] = x
    return out


def build(body: Dict[str, Any], env: str = "", dbn: str = "") -> Model:
    if not isinstance(body, dict):
        raise ExportError("The request must be a JSON object.")
    pal = palettes.by_id(str(body.get("palette") or palettes.DEFAULT))
    theme = "dark" if str(body.get("theme") or "light").lower() == "dark" else "light"
    specs = list(body.get("charts") or [])
    if body.get("chart"):
        specs.insert(0, body["chart"])
    if len(specs) > MAX_CHARTS:
        raise ExportError(f"At most {MAX_CHARTS} charts per export.")
    charts: List[Dict[str, Any]] = []
    for i, sp in enumerate(specs):
        try:
            charts.append(filegen.validate_chart(_from_ui(sp)))
        except filegen.FileError as exc:
            raise ExportError(f"Chart {i + 1}: {exc}") from exc
    tables: List[Dict[str, Any]] = []
    for i, t in enumerate(list(body.get("tables") or [])[:MAX_TABLES + 1]):
        if not isinstance(t, dict) or not isinstance(t.get("columns"), list) or not isinstance(t.get("rows"), list):
            raise ExportError(f"Table {i + 1} needs columns and rows.")
        cols = [_s(c, 120) for c in t["columns"][:MAX_COLS]]
        rows = [[_cell(v) for v in (r if isinstance(r, list) else [])[:len(cols)]] for r in t["rows"][:MAX_ROWS] if isinstance(r, list)]
        tables.append({"name": _s(t.get("name") or f"Table {i + 1}", 60), "caption": _s(t.get("caption"), 300), "columns": cols, "rows": rows,
                       "truncated": len(t["rows"]) > MAX_ROWS, "total_rows": len(t["rows"])})
    if len(tables) > MAX_TABLES:
        raise ExportError(f"At most {MAX_TABLES} tables per export.")
    kpis = [{"label": _s(k.get("label"), 80), "value": _s(k.get("value"), 40), "delta": _s(k.get("delta"), 40),
             "tone": k.get("tone") if k.get("tone") in ("good", "bad", "neutral") else "neutral"}
            for k in list(body.get("kpis") or [])[:MAX_KPIS] if isinstance(k, dict)]
    queries = [{"query_id": _s(q.get("query_id"), 60), "purpose": _s(q.get("purpose"), 300), "sql": _s(q.get("sql"), 20000), "env": _s(q.get("env"), 20),
                "db": _s(q.get("db"), 40), "row_count": q.get("row_count") if isinstance(q.get("row_count"), int) else None,
                "elapsed_ms": q.get("elapsed_ms") if isinstance(q.get("elapsed_ms"), int) else None, "executed_at": _s(q.get("executed_at"), 30)}
               for q in list(body.get("queries") or [])[:MAX_QUERIES] if isinstance(q, dict)]
    wc = body.get("what_changed") or ""
    if isinstance(wc, list):
        wc = "\n".join("- " + _s(x, 300) for x in wc[:40])
    md = _s(body.get("markdown"), MAX_TEXT)
    if not (charts or tables or kpis or md.strip()):
        raise ExportError("There is nothing to export: give a chart, charts, a table, KPIs or text.")
    return Model(title=_s(body.get("title") or (charts[0].get("title") if charts else "") or "Report", 160) or "Report", subtitle=_s(body.get("subtitle"), 240),
                 markdown=md, charts=charts, tables=tables, kpis=kpis, queries=queries, what_changed=_s(wc, 4000), env=_s(body.get("env") or env, 20),
                 db=_s(body.get("db") or dbn, 40), palette=pal, theme=theme)
