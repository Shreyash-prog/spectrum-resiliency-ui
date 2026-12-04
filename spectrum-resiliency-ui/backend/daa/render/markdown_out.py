"""Markdown export of a report (for wikis / Confluence / email): tables as pipe tables, charts as a data table
with a note, diagrams as mermaid code fences, SQL appendix in fences."""
from __future__ import annotations

from typing import Any, Dict, List

from . import common


def render_report_md(user_id: int, conversation_id: int, rep: Dict[str, Any], appendix: List[Dict[str, Any]]) -> bytes:
    out: List[str] = [f"# {rep['title']}"]
    if rep.get("subtitle"):
        out.append(f"_{rep['subtitle']}_")
    out.append(f"Source: {rep.get('env', '')} / {rep.get('db', '')}  ·  Spectrum Data Analysis Agent\n")
    for sec in rep["sections"]:
        if not sec["blocks"]:
            continue
        out.append(f"\n## {sec['title']}\n")
        for b in sec["blocks"]:
            t = b["type"]; cap = b.get("caption", "")
            if t == "markdown":
                out.append(_demote(b["text"]))
            elif t == "kpis":
                out.append("| " + " | ".join(i["label"] for i in b["items"]) + " |")
                out.append("|" + "---|" * len(b["items"]))
                out.append("| " + " | ".join(f"**{i['value']}** {i.get('delta', '')}".strip() for i in b["items"]) + " |\n")
            elif t == "table":
                try:
                    table = common.materialise_table(user_id, conversation_id, b, 200)
                except Exception as exc:  # noqa: BLE001
                    out.append(f"_[table unavailable: {exc}]_"); continue
                if cap:
                    out.append(f"**{cap}**\n")
                out.append(pipe_table(table["columns"], table["rows"]))
                if table.get("truncated"):
                    out.append(f"_First {len(table['rows'])} of {table['total_rows']:,} rows._")
                out.append("")
            elif t == "chart":
                spec = b["spec"]
                out.append(f"**Chart: {cap or spec.get('title', '')}** ({spec['type']})\n")
                out.append(_chart_table(spec))
            elif t == "diagram":
                if cap:
                    out.append(f"**{cap}**\n")
                out.append(f"```mermaid\n{b['code']}\n```\n")
            elif t == "code":
                if cap:
                    out.append(f"**{cap}**\n")
                out.append(f"```{b.get('language', '')}\n{b['code']}\n```\n")
            elif t == "image":
                out.append(f"_[image: {b.get('file_name') or b.get('source', '')}{(' - ' + cap) if cap else ''}]_\n")
    if appendix:
        out.append("\n## Appendix: queries behind this report\n")
        for q in appendix:
            out.append(f"### Query {q['query_id']}" + (f" — {q['purpose']}" if q.get("purpose") else ""))
            meta = ", ".join(x for x in [f"{q.get('env', '')}/{q.get('db', '')}".strip("/"), f"{q['row_count']:,} rows" if q.get("row_count") is not None else ""] if x)
            if meta:
                out.append(f"_{meta}_")
            out.append(f"```sql\n{q.get('sql', '')}\n```\n")
    return ("\n".join(out).rstrip() + "\n").encode("utf-8")


def pipe_table(columns: List[str], rows: List[List[Any]]) -> str:
    def c(v: Any) -> str:
        return common.fmt_value(v).replace("|", "\\|").replace("\n", " ")
    lines = ["| " + " | ".join(c(x) for x in columns) + " |", "|" + "---|" * len(columns)]
    lines += ["| " + " | ".join(c(v) for v in r) + " |" for r in rows]
    return "\n".join(lines)


def _chart_table(spec: Dict[str, Any]) -> str:
    t = spec["type"]
    if t in ("gauge",):
        return f"Value: **{spec.get('value')}{spec.get('unit', '')}** (range {spec.get('min')}–{spec.get('max')})\n"
    if t in ("treemap", "sunburst"):
        rows = [[" / ".join(p), v] for p, v in _flatten(spec.get("data", []))]
        return pipe_table(["Path", "Value"], rows) + "\n"
    if t == "sankey":
        return pipe_table(["From", "To", "Value"], [[l["source"], l["target"], l["value"]] for l in spec.get("links", [])]) + "\n"
    if t == "heatmap":
        return pipe_table([""] + list(spec["labels"]), [[y] + list(r) for y, r in zip(spec["y_labels"], spec["series"][0]["values"])]) + "\n"
    if t == "scatter":
        return pipe_table(["Series", "x", "y"], [[s["name"], p["x"], p["y"]] for s in spec["series"] for p in s["values"][:200]]) + "\n"
    if t in ("boxplot", "candlestick"):
        return pipe_table(["Label", "Values"], [[l, ", ".join(common.fmt_value(x) for x in v)] for l, v in zip(spec.get("labels", []), spec["series"][0]["values"])]) + "\n"
    labels = spec.get("labels") or []
    cols = ["Label"] + [s["name"] for s in spec["series"]]
    rows = [[l] + [s["values"][i] if i < len(s["values"]) else None for s in spec["series"]] for i, l in enumerate(labels)]
    return pipe_table(cols, rows) + "\n"


def _flatten(nodes: List[Dict[str, Any]], path=()) -> List[Any]:
    out = []
    for n in nodes:
        p = path + (n.get("name", ""),)
        if n.get("children"):
            out += _flatten(n["children"], p)
        else:
            out.append((p, n.get("value")))
    return out


def _demote(text: str) -> str:
    """Section titles are H2 in the export, so headings inside blocks move one level down."""
    return "\n".join(("#" + ln) if ln.startswith("#") else ln for ln in text.split("\n"))
