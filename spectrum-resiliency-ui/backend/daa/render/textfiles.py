"""
Richer SQL and TXT files.

SQL: a documented, formatted script. Content may be
  * plain SQL (one or more statements)            -> formatted with sqlparse, header comment added
  * {"query_ids": [12, 15]}                          -> the logged queries, each with its purpose, rows, timing
  * {"queries": [{"purpose": "...", "sql": "..."}]}  -> the given statements with their purposes
TXT: a header block (title, source, date) plus the text; a JSON table becomes a fixed-width text table.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
from typing import Any, Dict, List, Optional

from .. import queries
from . import common

log = logging.getLogger("daa.render.text")


def format_sql(sql: str) -> str:
    try:
        import sqlparse
        return sqlparse.format(sql.strip(), reindent=True, keyword_case="upper", identifier_case=None, strip_comments=False,
                               indent_width=2, wrap_after=100, comma_first=False).strip()
    except Exception:  # noqa: BLE001
        return sql.strip()


def _header(title: str, env: str, dbn: str, lines: Optional[List[str]] = None) -> str:
    when = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    out = ["-- " + "=" * 76, f"-- {title}", f"-- Source: {env} / {dbn}" if env else "-- Source: n/a", f"-- Generated: {when} by the Spectrum Data Analysis Agent",
           "-- All statements are read-only SELECTs as they ran; re-check row caps before reuse."]
    out += [f"-- {ln}" for ln in (lines or [])]
    out.append("-- " + "=" * 76)
    return "\n".join(out) + "\n\n"


def render_sql(content: Any, title: Optional[str], env: str, dbn: str, user_id: Optional[int] = None,
               conversation_id: Optional[int] = None) -> bytes:
    data = content
    if isinstance(content, str):
        t = content.strip()
        if t.startswith("{"):
            try:
                data = json.loads(t)
            except json.JSONDecodeError:
                data = content
    stmts: List[Dict[str, Any]] = []
    if isinstance(data, dict) and (data.get("query_ids") or data.get("queries")):
        for qid in data.get("query_ids") or []:
            q = queries.load_result(user_id, conversation_id, int(qid)) if user_id is not None and conversation_id is not None and str(qid).isdigit() else None
            if q:
                stmts.append({"purpose": q.get("purpose", ""), "sql": q.get("sql", ""),
                              "meta": f"query {qid}: {q.get('row_count', 0):,} rows in {q.get('elapsed_ms', 0)} ms, status {q.get('status', '')}"})
            else:
                stmts.append({"purpose": f"query {qid}", "sql": "-- (query not found in this conversation)", "meta": ""})
        for q in data.get("queries") or []:
            if isinstance(q, dict) and q.get("sql"):
                stmts.append({"purpose": str(q.get("purpose", "")), "sql": str(q["sql"]), "meta": ""})
    else:
        text = data if isinstance(data, str) else json.dumps(data, default=str)
        try:
            import sqlparse
            parts = [p for p in sqlparse.split(text) if p.strip()]
        except Exception:  # noqa: BLE001
            parts = [text]
        stmts = [{"purpose": "", "sql": p, "meta": ""} for p in parts]
    body = []
    for i, st in enumerate(stmts, start=1):
        head = f"-- {i}. {st['purpose']}" if st["purpose"] else f"-- {i}."
        if st["meta"]:
            head += f"\n--    {st['meta']}"
        sql = format_sql(st["sql"]).rstrip(";").rstrip()
        body.append(f"{head}\n{sql};\n")
    return (_header(title or "SQL script", env, dbn, [f"{len(stmts)} statement(s)"]) + "\n".join(body)).encode("utf-8")


def render_txt(content: Any, title: Optional[str], env: str, dbn: str) -> bytes:
    when = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    head = [title or "Notes", f"Source: {env} / {dbn}" if env else "", f"Generated: {when} by the Spectrum Data Analysis Agent", "=" * 78, ""]
    data = content
    if isinstance(content, str):
        t = content.strip()
        if t.startswith("{"):
            try:
                data = json.loads(t)
            except json.JSONDecodeError:
                data = content
    if isinstance(data, dict) and isinstance(data.get("columns"), list) and isinstance(data.get("rows"), list):
        body = text_table(data["columns"], data["rows"])
    elif isinstance(data, str):
        body = _markdown_to_text(data)
    else:
        body = json.dumps(data, indent=2, default=str, ensure_ascii=False)
    return ("\n".join(h for h in head if h is not None) + body.rstrip() + "\n").encode("utf-8")


def text_table(columns: List[str], rows: List[List[Any]], max_rows: int = 5000) -> str:
    cols = [str(c) for c in columns]
    cells = [[common.fmt_value(v) for v in r] + [""] * (len(cols) - len(r)) for r in rows[:max_rows]]
    widths = [min(40, max([len(c)] + [len(r[i]) for r in cells])) for i, c in enumerate(cols)]
    numeric = set(common.numeric_columns({"columns": cols, "rows": rows}))

    def line(vals: List[str]) -> str:
        return "  ".join((v[: widths[i]].rjust(widths[i]) if i in numeric else v[: widths[i]].ljust(widths[i])) for i, v in enumerate(vals))
    out = [line(cols), "  ".join("-" * w for w in widths)] + [line(r) for r in cells]
    if len(rows) > max_rows:
        out.append(f"... {len(rows) - max_rows:,} more rows")
    return "\n".join(out) + "\n"


def _markdown_to_text(md: str) -> str:
    out = []
    for node in common.parse_markdown(md):
        t = node["type"]
        if t == "heading":
            txt = common.plain(node["text"]); out += ["", txt.upper() if node["level"] == 1 else txt, ("=" if node["level"] == 1 else "-") * len(txt)]
        elif t == "para":
            out += [_wrap(common.plain(node["text"])), ""]
        elif t == "bullets":
            out += ["  - " + common.plain(i) for i in node["items"]] + [""]
        elif t == "numbered":
            out += [f"  {k + 1}. " + common.plain(i) for k, i in enumerate(node["items"])] + [""]
        elif t == "table":
            out += [text_table(node["columns"], node["rows"])]
        elif t == "code":
            out += [node["code"], ""]
        elif t == "quote":
            out += ["  | " + common.plain(node["text"]), ""]
        elif t == "rule":
            out += ["-" * 78]
    return "\n".join(out)


def _wrap(text: str, width: int = 96) -> str:
    import textwrap
    return "\n".join(textwrap.wrap(text, width=width) or [""])
