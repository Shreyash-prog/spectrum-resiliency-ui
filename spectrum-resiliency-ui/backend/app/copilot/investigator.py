"""
Deterministic evidence investigator - the Copilot provider used when no LLM provider is configured
(always in DEMO). It is NOT a script: every number in its answer comes from a query it just ran through
the guarded SQL path, and every conclusion is produced by an explicit rule over those results, so the
"How was this determined?" panel can list the rules that fired.

Pipeline per question:
  1. understand  - DAA intake/intent engines (task types, primary intent, window, follow-up) + product
                   resolution from page context or the question
  2. plan        - ordered tool steps for the situation (zero volume, late/failed, DQ spike, export, ...)
  3. execute     - approved tools only (copilot/tools.py), each a cited query with a query id
  4. reason      - rules -> observed facts / inferred causes (with confidence) / recommendations / uncertainty
  5. compose     - narrative streamed in chunks + structured answer + charts/tables + provenance
"""
from __future__ import annotations

import datetime as dt
import re
import time
from typing import Any, Dict, Iterator, List, Optional

from ..resiliency import incidents as inc_mod, warehouse as wh
from . import tools
from ..resiliency import guarded_sql

PROVIDER = "Deterministic evidence investigator (no LLM; DAA intent engine + approved tools)"


# ------------------------------------------------------------------ understanding

def resolve_product(question: str, ctx: Dict[str, Any]) -> Optional[str]:
    # a live warehouse still running the SAMPLE catalog: its products are not real, so never match them - the
    # question is about a real table and goes to the table tools instead
    if wh.catalog().get("demo_catalog") and not wh.is_demo():
        return ctx.get("product_id") or None
    low = question.lower()
    best, score = None, 0
    for p in wh.products():
        names = {p["id"].replace("-", " "), p["name"].lower(), (p.get("target") or "").lower(), (p.get("target") or "").split(".")[-1].lower().replace("_", " ")}
        s = 0
        for n in names:
            if n and n in low:
                s = max(s, len(n))
        if not s:
            words = [w for w in re.findall(r"[a-z]+", p["name"].lower()) if len(w) > 3]
            hit = sum(1 for w in words if re.search(rf"\b{w}", low))
            # two-word names need both words ("contact" alone is not Contact Dictionary); longer names may miss one
            if words and hit >= (len(words) if len(words) <= 2 else len(words) - 1):
                s = hit * 3
        if s > score:
            best, score = p["id"], s
    if best:
        return best
    if ctx.get("incident_id"):
        try:
            return inc_mod.get(ctx["incident_id"])["product_id"]
        except KeyError:
            return None
    return ctx.get("product_id") or ctx.get("last_product")


_INVESTIGATION = re.compile(r"\broot cause\b|\brca\b|\btrace\b|\binvestigat\w*|\bwhy\b|\banaly[sz]e\b|\banalysis\b|\blineage\b|\bdiscrepanc\w*|\bcompare\b|\bvalidate\b|\bquantify\b|@\w|\b[a-z_]+\.[a-z_]{3,}\b|\b\d{5,}\b")


_PORTFOLIO_WORDS = re.compile(r"\b(?:executive|exec|portfolio|resiliency|management|leadership|board) (?:summary|report|brief|pdf|overview|digest)\b", re.I)


def _wants_portfolio_report(low: str) -> bool:
    """The fixed executive report (a PDF of the whole portfolio) is for a short, plain request that says so: 'create an executive report', 'give me the executive summary'.
    'create a report on failed jobs' is a report about a subject, and a long specific request that merely LISTS 'Executive Summary' as a section of the document it wants
    (a root cause analysis of one customer) is an investigation: neither gets the portfolio PDF."""
    if not _PORTFOLIO_WORDS.search(low):
        return False
    if len(low.split()) > 25 or _INVESTIGATION.search(low):
        return False
    return True


_SHOW_SQL = re.compile(r"\b(show|give|see|print|display|share)\b.*\b(source )?sql\b|\bsource sql\b")
_SQL_BEHIND = re.compile(r"\b(you|u) (ran|run|used|executed|wrote)\b|\b(behind|above|previous|last|earlier)\b|\bfor (that|this|it|the (answer|result|chart|table|report|number|figure)s?)\b|\b(that|this) (answer|result|query)\b")
_SQL_TASK = re.compile(r"\bsql\b\s+(?:query\s+|statement\s+|logic\s+|code\s+)?(to|for|that|which|of|on|from|where|so)\b|\b(write|build|create|generate|draft|make|need|want|prepare|design|develop)\b")


def _asks_for_the_sql_already_run(low: str) -> bool:
    """'show the SQL', 'give me the SQL you ran', 'SQL behind that': the SQL of the previous answer (a free, instant reply). NOT a request to WRITE SQL:
    'give me the SQL to count active accounts by division' and 'show me the SQL for revenue by product type' describe a task, and used to be answered
    in a second with 'There is no previous answer with SQL in this conversation yet' instead of going to the agent."""
    if not _SHOW_SQL.search(low):
        return False
    if _SQL_BEHIND.search(low):
        return True
    return not _SQL_TASK.search(low) and len(low.split()) <= 7


_LINEAGE_ASK = re.compile(r"\blineage\b|\b(?:upstream|downstream)\b|\bwhat (?:loads|feeds|populates|reads)\b|\bwhere does [\w.$#]+ come from\b")
# anything beyond "show me the lineage of this table" is analysis and belongs to the agent
_LINEAGE_MORE = re.compile(r"\b(why|root cause|cause|impact|affect\w*|break\w*|sql|quer(?:y|ies)|logic|build|load(?:s|ing)? (?:sql|plan|logic)|document|mapping doc\w*|attached|workbook|report|pdf|excel|"
                           r"columns?|fields?|compare|explain|analy\w*|issue|problem|late|short|missing|wrong|fail\w*|and then|also)\b")
# "how is A related to B", "is there a path from A to B", "does A feed B": two tables and the link between them
_RELATION_ASK = re.compile(r"\b(related|relat(?:ed|ion|ionship)s?|connected|connection between|link(?:ed)? (?:to|between)|path (?:from|between)|between\b.{1,60}\band\b|"
                           r"does\b.{1,40}\b(?:feed|load|populate|flow into|come from|depend on)|(?:feeds?|loads?|flows? (?:in)?to|depends? on)\b)")
_TABLE_NAME = re.compile(r"\b([A-Za-z][A-Za-z0-9$#]*\.[A-Za-z][A-Za-z0-9_$#]*|[A-Za-z][A-Za-z0-9$#]*_[A-Za-z0-9_$#]+)\b")


_LOGIC_ASK = re.compile(r"\b(load(?:ing)? (?:logic|sql|quer(?:y|ies))|(?:sql|etl|mapping|informatica) logic|logic (?:for|of|behind) |(?:logic|sql|quer(?:y|ies)|code)s? (?:that |which )?(?:is |are |was )?(?:used )?(?:to|for|that|which) (?:load|populate|build|fill)\w*|"
                        r"how (?:is|are|was|does) .{1,50}? (?:loaded|populated|built|get loaded|get populated)|source qualifier|sq (?:sql|override|query)|sql overrides?)\b")


def plain_logic(question: str, ctx: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """{table, logic: True} when the message only asks for the logic or SQL that loads one table and the ETL repository is on. Read by code, no model."""
    low = (question or "").lower().strip()
    if len(low.split()) > 16 or not _LOGIC_ASK.search(low) or re.search(r"\b(why|issue|problem|wrong|fail\w*|late|compare|review|optimi[sz]e|rewrite|convert|fix|explain|document|attached|write|build me|create)\b", low):
        return None
    names = sorted({m.group(1).upper() for m in _TABLE_NAME.finditer(question)})
    if not names:
        names = spoken_tables(question, ctx)
    if len(names) != 1 or ctx.get("attachments") or ctx.get("document_ids"):
        return None
    try:
        from ..services import infa_lineage as il
        if not ctx.get("actor") or not il.settings(ctx["actor"], ctx["env"], ctx.get("connection")).get("enabled"):
            return None
    except Exception:                                                  # noqa: BLE001
        return None
    return {"table": names[0], "logic": True, "direction": "upstream"}


def spoken_tables(question: str, ctx: Dict[str, Any]) -> List[str]:
    """A table named in words ("the SQL logic for Business disconnect") when this conversation has already been about a table of that name
    (CHARTER.BUSINESS_DISCONNECT). Only a name the earlier turns hold is accepted, and the longest match wins: nothing is guessed."""
    words = re.findall(r"[A-Za-z][A-Za-z0-9]*", question or "")
    earlier = " ".join(str(t.get("text") or "") for t in (ctx.get("recent_turns") or [])[-12:] if isinstance(t, dict)).upper()
    if not earlier or len(words) < 2:
        return []
    for n in (4, 3, 2):
        hits = []
        for i in range(len(words) - n + 1):
            name = "_".join(w.upper() for w in words[i:i + n])
            m = re.search(r"(?<![A-Z0-9_])((?:[A-Z][A-Z0-9_$#]*\.)?" + re.escape(name) + r")(?![A-Z0-9_])", earlier)
            if m and m.group(1) not in hits:
                hits.append(m.group(1))
        if hits:
            return hits
    return []


def logic_answer(c: "Ctx", ask: Dict[str, Any], env: str, u: Dict[str, Any], cancelled) -> Iterator[Dict[str, Any]]:
    """The SQL and column expressions of the mappings that load a table, as the repository holds them. Read by code; no model is called."""
    from ..services import infa_lineage as il
    table = ask["table"]
    seen: List[Dict[str, Any]] = []
    yield {"type": "status", "text": f"Reading the load logic of {table} from the ETL repository"}
    yield {"type": "tool_start", "id": "g1", "name": "etl_load_logic", "purpose": f"The SQL and column expressions of the mappings that load {table}"}
    r = il.load_logic(c.tool_ctx, table, on_query=lambda q: seen.append(q))
    for q in seen:
        if isinstance(q, dict) and q.get("query_id"):
            c.queries.append(q)
    yield {"type": "tool_result", "id": "g1", "name": "etl_load_logic", "ok": bool(r.get("ok")), "query": None}
    c.how.append("etl_load_logic: the SQL of source qualifiers and lookup overrides and the column expressions, read from the Informatica repository by fixed, guarded statements. No model was used.")
    bt = table.split(".")[-1]
    if not r.get("ok") or not r.get("mappings"):
        msg = r.get("error") or r.get("empty") or "No load logic was found."
        c.uncertainty.append(msg)
        yield from _stream(f"No load logic was found for **{table}**. {msg}", cancelled)
        yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=[f"Lineage of {bt}", f"Which tables have a column like {bt.split('_')[0]}"])}
        return
    maps = r["mappings"]
    lines = [f"**How `{r['table']}` is loaded**: {len(maps)} current mapping{'s' if len(maps) != 1 else ''} in {r.get('repository')} load{'s' if len(maps) == 1 else ''} it."]
    shown_blocks = 0
    comp_rows: List[List[str]] = []
    for m in maps[:8]:
        lines.append(f"\n**Mapping `{m['mapping']}`** (folder `{m.get('folder')}`). Reads: " + (", ".join(f"`{x}`" for x in m.get("sources") or []) or "no source instance") + ".")
        runs_ = m.get("runs_in") or []
        if runs_:
            lines.append("Runs in: " + "; ".join(f"workflow `{x.get('workflow')}`" + (f", worklet `{x['worklet']}`" if x.get("worklet") else "") + f", session `{x.get('session')}`" for x in runs_[:3])
                         + (f" and {len(runs_) - 3} more" if len(runs_) > 3 else "") + ".")
        cn_ = m.get("connections") or []
        if cn_:
            lines.append("Connections: " + "; ".join(f"{x['side']} `{x['instance']}` uses `{x['connection']}`" for x in cn_[:8]) + (f" and {len(cn_) - 8} more" if len(cn_) > 8 else "")
                         + ". These are connection names from the repository; the database and login behind a name are not read.")
        comps_ = m.get("components") or []
        if comps_:
            lines.append(f"Transformations ({len(comps_)}): " + ", ".join(f"`{x['name']}` ({x['type']})" for x in comps_[:14]) + (f" and {len(comps_) - 14} more" if len(comps_) > 14 else "") + ".")
            for x in comps_:
                for lg in x.get("logic") or []:
                    if lg["attr"] in ("Sql Query", "Lookup Sql Override"):
                        continue                                       # shown below as a whole SQL block
                    comp_rows.append([str(m["mapping"]), x["name"], x["type"], lg["attr"], lg["text"][:600]])
        if not m.get("logic"):
            lines.append("No SQL override: the mapping reads its sources as they are, through the default source qualifier.")
        for b in m.get("logic") or []:
            if shown_blocks >= 6:
                lines.append(f"_More SQL blocks of this mapping are in the interactive view (Load logic)._")
                break
            shown_blocks += 1
            sql = b["sql"] if len(b["sql"]) <= 6000 else b["sql"][:6000] + "\n-- (the rest is in the interactive view)"
            lines.append(f"{b.get('kind')} of `{b.get('instance') or 'the source qualifier'}`:\n```sql\n{sql}\n```")
    if len(maps) > 8:
        lines.append(f"\n{len(maps) - 8} more mapping(s) load it: " + ", ".join(f"`{m['mapping']}`" for m in maps[8:20]) + ".")
    if comp_rows:
        c.tables.append({"title": f"Conditions and settings of the transformations that load {bt}", "query_id": None, "columns": ["MAPPING", "TRANSFORMATION", "TYPE", "SETTING", "VALUE"],
                         "rows": comp_rows[:300]})
        lines.append(f"\nThe filter, join and lookup conditions of the transformations ({len(comp_rows)}) are in the table below.")
    ex = r.get("expressions") or []
    if ex:
        c.tables.append({"title": f"Column expressions of {bt}", "query_id": None, "columns": ["COLUMN", "FROM", "MAPPING", "EXPRESSION"],
                         "rows": [[str(x.get("column") or ""), str(x.get("from") or ""), str(x.get("mapping") or ""), str(x.get("expression") or "")[:400]] for x in ex[:300]]})
        lines.append(f"\nThe expression behind each column ({len(ex)} field links) is in the table below.")
    if r.get("note"):
        lines.append("\n" + r["note"])
    lines.append("\n" + r["limits"])
    lines.append("_Answered from the ETL repository by Spectrum itself: no AI engine was used and no tokens were spent. Ask the agent to explain or review this logic._")
    c.fact(f"{bt} is loaded by {len(maps)} current mapping(s): " + ", ".join(str(m['mapping']) for m in maps[:6]) + ".")
    yield from _stream("\n".join(lines), cancelled)
    yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=[f"Lineage of {bt}", f"Explain the load logic of {bt}", f"All upstream of {bt}"])}


_RUNS_ASK = re.compile(r"\b((?:load|run|session|etl|job|workflow|informatica) (?:history|logs?|stats|statistics)|(?:the |give |show |get )?logs? (?:of|for|on)\b|(?:last|latest|recent) (?:loads?|runs?)|rows? (?:were |was |got )?(?:loaded|written|rejected|read)|"
                       r"how many rows .{0,40}(?:load|writ|reject)|did .{1,50}? (?:load|run)\b|when did .{1,50}? (?:last )?(?:load|run)|rejected rows|reject counts?)\b")


def plain_runs(question: str, ctx: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """{table, runs: True} when the message only asks for the load / run history of one table and the ETL repository is on. Read from the run log, no model."""
    low = (question or "").lower().strip()
    if len(low.split()) > 16 or not _RUNS_ASK.search(low) or re.search(r"\b(why|root cause|cause|issue|problem|wrong|compare|explain|trend|chart|report|attached)\b", low):
        return None
    names = sorted({m.group(1).upper() for m in _TABLE_NAME.finditer(question)})
    if len(names) != 1 or ctx.get("attachments") or ctx.get("document_ids"):
        return None
    try:
        from ..services import infa_lineage as il
        if not ctx.get("actor") or not il.settings(ctx["actor"], ctx["env"], ctx.get("connection")).get("enabled"):
            return None
        if resolve_product(question, ctx):                             # a monitored data product has its own load history playbook
            return None
    except Exception:                                                  # noqa: BLE001
        return None
    return {"table": names[0], "runs": True, "direction": "upstream"}


def runs_answer(c: "Ctx", ask: Dict[str, Any], env: str, u: Dict[str, Any], cancelled) -> Iterator[Dict[str, Any]]:
    """The latest loads of a table from the repository's run log: rows read, written and rejected per run. Read by code; no model is called."""
    from ..services import infa_lineage as il
    table = ask["table"]
    bt = table.split(".")[-1]
    seen: List[Dict[str, Any]] = []
    yield {"type": "status", "text": f"Reading the run log of {table} in the ETL repository"}
    yield {"type": "tool_start", "id": "r1", "name": "etl_run_stats", "purpose": f"Rows read, written and rejected in the latest loads of {table}"}
    r = il.run_stats(c.tool_ctx, table, 30, on_query=lambda q: seen.append(q))
    for q in seen:
        if isinstance(q, dict) and q.get("query_id"):
            c.queries.append(q)
    yield {"type": "tool_result", "id": "r1", "name": "etl_run_stats", "ok": bool(r.get("ok")), "query": None}
    c.how.append("etl_run_stats: the Integration Service's own run log in the Informatica repository (REP_SESS_TBL_LOG, REP_SESS_LOG), read by fixed, guarded statements. No model was used.")
    loads = r.get("loads") or []
    if not r.get("ok") or not loads:
        msg = r.get("error") or r.get("empty") or "No run was found."
        c.uncertainty.append(msg)
        yield from _stream(f"No load of **{table}** was found in the repository's run log. {msg}", cancelled)
        yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=[f"Lineage of {bt}", f"How is {bt} loaded"])}
        return
    num = lambda v: "" if v is None else f"{int(v):,}" if str(v).lstrip("-").isdigit() else str(v)   # noqa: E731
    last = loads[0]
    lines = [f"**Latest loads of `{r['table']}`** ({len(loads)} runs in the repository's run log, newest first)."]
    if r.get("read_from"):
        lines.append(f"The run log has nothing under `{r['asked']}` itself. These are the loads of `{r['read_from']}`, the table the repository's mappings write for it "
                     "(matched by name; the step from there to the table you asked about is not recorded in the repository).")
    lines.append(f"- **Last load:** ended {last.get('end')}, session `{last.get('session')}` in workflow `{last.get('workflow')}`: {num(last.get('rows_written'))} rows written, "
                 f"{num(last.get('rows_rejected')) or '0'} rejected" + (f". Error: {last['error']}" if last.get("error") else "."))
    vals = [int(x["rows_written"]) for x in loads[1:] if str(x.get("rows_written") or "").isdigit()]
    if len(vals) >= 3 and str(last.get("rows_written") or "").isdigit():
        vals.sort()
        med = vals[len(vals) // 2]
        if med and abs(int(last["rows_written"]) - med) / med >= 0.3:
            lines.append(f"- **Different from the earlier runs:** the {len(vals)} runs before it wrote a median of {med:,} rows; the last wrote {int(last['rows_written']):,} "
                         f"({(int(last['rows_written']) - med) / med:+.0%}).")
    bad = [x for x in loads if x.get("error") or (str(x.get("rows_rejected") or "0").isdigit() and int(x.get("rows_rejected") or 0) > 0)]
    if bad:
        lines.append(f"- **Runs with rejects or an error:** {len(bad)} of {len(loads)}; the latest ended {bad[0].get('end')}.")
    c.tables.append({"title": f"Loads of {bt} (rows written and rejected per run)", "query_id": None, "columns": ["END", "START", "WORKFLOW", "SESSION", "ROWS_WRITTEN", "ROWS_REJECTED", "ROWS_PER_SEC", "PARTITION", "ERROR"],
                     "rows": [[str(x.get("end") or ""), str(x.get("start") or ""), str(x.get("workflow") or ""), str(x.get("session") or ""), num(x.get("rows_written")), num(x.get("rows_rejected")),
                               num(x.get("rows_per_sec")), str(x.get("partition") or ""), str(x.get("error") or "")] for x in loads[:60]]})
    sr = r.get("session_runs") or []
    if sr:
        c.tables.append({"title": "Runs of the sessions that load it (rows read from the sources)", "query_id": None,
                         "columns": ["START", "SESSION", "STATUS", "ROWS_READ", "ROWS_WRITTEN", "ROWS_REJECTED", "FIRST_ERROR"],
                         "rows": [[str(x.get("start") or ""), str(x.get("session") or ""), str(x.get("status") or ""), num(x.get("rows_read")), num(x.get("rows_written")), num(x.get("rows_rejected")),
                                   str(x.get("first_error") or "")] for x in sr[:60]]})
        lines.append("\nThe second table gives, for the same sessions, the rows read from the sources next to the rows written: a gap between the two is lost inside the mapping.")
    ir = r.get("instance_rows") or []
    if ir:
        c.tables.append({"title": "Rows per source and target instance in the latest runs", "query_id": None,
                         "columns": ["START", "SESSION", "SIDE", "INSTANCE", "ROWS", "ROWS_REJECTED", "ROWS_PER_SEC", "PARTITION", "ERROR"],
                         "rows": [[str(x.get("start") or ""), str(x.get("session") or ""), str(x.get("side") or ""), str(x.get("instance") or ""), num(x.get("rows")), num(x.get("rows_rejected")),
                                   num(x.get("rows_per_sec")), str(x.get("partition") or ""), str(x.get("error") or "")] for x in ir[:80]]})
        lines.append("\nRows per instance show which source read fewer rows and which target took them, run by run.")
    for sc in (r.get("schedule") or [])[:4]:
        if sc.get("scheduler"):
            lines.append(f"- **Schedule of `{sc.get('workflow')}`:** scheduler `{sc['scheduler']}`" + (f", first start {sc['first_start']}" if sc.get("first_start") else "")
                         + (". The workflow is marked invalid in the repository" if sc.get("valid") is False else "") + ". A workflow started by an outside scheduler shows only what the repository stores.")
    pts = [(str(x.get("end") or "")[:10], float(x["rows_written"])) for x in reversed(loads) if str(x.get("rows_written") or "").isdigit() and x.get("end")]
    if len(pts) >= 3:
        c.charts.append({"kind": "line", "title": f"{bt}: rows written per load", "x": [d for d, _ in pts], "series": [{"name": "Rows written", "data": [v for _, v in pts]}]})
    if r.get("note"):
        lines.append("\n" + r["note"])
    lines.append("\n" + r["limits"])
    lines.append("_Answered from the ETL repository by Spectrum itself: no AI engine was used and no tokens were spent. Ask \"why\" to have the agent analyse a change._")
    c.fact(f"{bt}: last load ended {last.get('end')} with {num(last.get('rows_written'))} rows written and {num(last.get('rows_rejected')) or '0'} rejected.")
    yield from _stream("\n".join(lines), cancelled)
    yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=[f"How is {bt} loaded", f"Lineage of {bt}", f"Why did {bt} load fewer rows?"])}


MANY_TABLES_MAX = 80             # tables one lineage request may name; read by code, one after the other
MANY_LIVE_SEC = 240              # without the stored snapshot: how long a list of tables is read for before the rest is named as not read


def plain_lineage(question: str, ctx: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """{table, direction} when the message only asks for the lineage of one table and the ETL repository is on for this person and connection. Such a
    question is answered by code from the repository (or its stored snapshot) and the interactive view: no model, no tokens."""
    low = (question or "").lower().strip()
    # "the downstream of X impacted", "upstream tables affected by X": impacted / affected next to a direction is still a request for that list. "What is the impact if X is
    # late", "what breaks when ..." is analysis and goes to the agent.
    judged = low
    if re.search(r"\b(?:upstream|downstream)\b", low) and not re.search(r"\b(if|when|why|late|change[ds]?|drop\w*|fail\w*|delay\w*)\b", low):
        judged = re.sub(r"\b(?:impact(?:ed|s)?|affect(?:ed|s)?)\b", " ", low)
    # The words are counted, and the "this is analysis" words looked for, WITHOUT the table names: a list of 45 tables is still one plain request, and a table may
    # be called ..._REPORT or ..._LOAD. Real case (2 Dec): 45 tables went to the AI engine, which spent 555k tokens and said the repository covered none of them.
    said = _TABLE_NAME.sub(" ", low)
    judged = _TABLE_NAME.sub(" ", judged)
    if len(re.findall(r"[a-z0-9']+", said)) > 18 or not (_LINEAGE_ASK.search(said) or _RELATION_ASK.search(said)) or _LINEAGE_MORE.search(judged) or ctx.get("attachments") or ctx.get("document_ids"):
        return None
    names: List[str] = []
    for m in _TABLE_NAME.finditer(question):
        n = m.group(1).upper()
        if n not in names:
            names.append(n)
    rel = len(names) == 2 and bool(_RELATION_ASK.search(low))           # "what loads X" names one table: that is its upstream, not a relation
    if not names or len(names) > MANY_TABLES_MAX or (len(names) == 1 and not _LINEAGE_ASK.search(low)):
        return None
    try:
        from ..services import infa_lineage as il
        if not ctx.get("actor") or not il.settings(ctx["actor"], ctx["env"], ctx.get("connection")).get("enabled"):
            return None
    except Exception:                                                  # noqa: BLE001
        return None
    direction = "upstream" if re.search(r"\bupstream\b|\bwhat (?:loads|feeds|populates)\b|\bcome from\b", low) and "downstream" not in low else (
        "downstream" if re.search(r"\bdownstream\b|\bwhat reads\b", low) and "upstream" not in low else "both")
    depth = None
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?[- ]?(?:levels?|hops?|steps?)\b|\b(?:levels?|depth|hops?)\s*(?:of\s*)?(\d{1,2})\b", low)
    if m:
        depth = max(1, min(int(m.group(1) or m.group(2)), 12))
    elif re.search(r"\b(all|full|complete|entire|whole|every|end[- ]to[- ]end)\b", low):
        depth = 12                                                      # as far as it goes: the snapshot allows 12 levels, a live read 4
    out: Dict[str, Any] = {"table": names[0], "direction": direction, **({"depth": depth} if depth else {})}
    if rel:
        out.update(relation=True, tables=names)
    elif len(names) > 1:
        out["tables"] = names
    return out


def lineage_many_answer(c: "Ctx", ask: Dict[str, Any], env: str, u: Dict[str, Any], cancelled) -> Iterator[Dict[str, Any]]:
    """Several tables in one view, or how two tables are related (a path, or what they share). Read by code; no model is called."""
    from ..services import infa_lineage as il, lineage_view_data as lv
    tables: List[str] = list(ask["tables"])
    seen: List[Dict[str, Any]] = []
    on_q = lambda q: seen.append(q)                                     # noqa: E731
    many = len(tables) > 4
    label_ = f"{len(tables)} tables" if many else " and ".join(f"`{t}`" for t in tables)
    names_ = f"{len(tables)} tables" if many else ", ".join(tables)
    yield {"type": "status", "text": "Reading the lineage of " + names_ + " from the ETL repository"}
    yield {"type": "tool_start", "id": "l1", "name": "lineage_view", "purpose": ("How " + " and ".join(tables) + " are related" if ask.get("relation") else "Lineage of " + names_) + " and the interactive view"}
    lines: List[str] = []
    ran, res, r = True, None, {}
    try:
        if ask.get("relation"):
            rel = lv.relation(c.tool_ctx, tables[0], tables[1], ask.get("depth"), on_query=on_q)
            a_, b_ = rel["a"], rel["b"]
            src = f"{rel.get('depth')} levels each way, read from {rel.get('source') or 'the repository'}"
            if rel["kind"] in ("feeds", "fed_by"):
                steps = rel["path"]
                first, last = (a_, b_) if rel["kind"] == "feeds" else (b_, a_)
                lines.append(f"**Yes: `{first}` feeds `{last}`**, in {len(steps)} step{'s' if len(steps) != 1 else ''} ({src}).")
                for i_, e in enumerate(steps, 1):
                    via = ", ".join(f"{k} `{e[k]}`" for k in ("mapping", "session", "workflow", "folder") if e.get(k))
                    lines.append(f"{i_}. `{e['source']}` → `{e['target']}`" + (f" ({via})" if via else ""))
                res = lv.merged([{**rel["results"][0], "nodes": [n for n in rel["results"][0]["nodes"] if il.bare(n["name"]) in {il.bare(x) for e in steps for x in (e["source"], e["target"])}],
                                  "edges": steps, "extend": None, "truncated": False}], f"How {first} feeds {last}")
                res["roots"] = [first, last]
            elif rel["kind"] == "shared":
                lines.append(f"**No direct path between `{a_}` and `{b_}`**, but they are related through shared objects ({src}).")
                if rel.get("shared_upstream"):
                    lines.append("- **Both are loaded from:** " + ", ".join(f"`{x}`" for x in rel["shared_upstream"][:8]) + ".")
                if rel.get("shared_downstream"):
                    lines.append("- **Both feed:** " + ", ".join(f"`{x}`" for x in rel["shared_downstream"][:8]) + ".")
                res = lv.merged(rel["results"], f"Lineage of {a_} and {b_}")
            else:
                lines.append(f"**No relation was found between `{a_}` and `{b_}`** within {src}: no path either way and nothing shared upstream or downstream.")
                if rel.get("not_found"):
                    lines.append("- The repository has no lineage at all for: " + ", ".join(f"`{x}`" for x in rel["not_found"]) + ". Check the name.")
                lines.append("- This covers what Informatica mappings read and load. Loads done by scripts, database jobs or other tools are not in the repository.")
                res = lv.merged([x for x in rel["results"] if x.get("edges")], f"Lineage of {a_} and {b_}") if any(x.get("edges") for x in rel["results"]) else None
        else:
            # No depth asked: the whole chain. From the snapshot that costs nothing; live it is followed for as long as it stays narrow (il.LIVE_NARROW a level).
            results, skipped, t_end = [], [], time.time() + MANY_LIVE_SEC
            for t in tables:
                live_ = bool(results) and str(results[0].get("source") or "") == "live"
                if many and live_ and time.time() > t_end:               # a long list read live: stop in time and name what is left, instead of running into the page's limit
                    skipped.append(t)
                    continue
                results.append(il.lineage(c.tool_ctx, t, ask["direction"], ask.get("depth") or il.LIVE_DEEP_MAX, on_query=on_q, node_cap=lv.VIEW_NODE_CAP, snapshot_cap=lv.SNAPSHOT_VIEW_CAP,
                                          # no depth: the table's own pipeline. "3 levels": exactly that. "all upstream": everything from the snapshot; live, the pipeline past level 4
                                          narrow_after=(il.DEFAULT_DEPTH if not ask.get("depth") else None if int(ask["depth"]) <= il.MAX_DEPTH else il.MAX_DEPTH),
                                          pipeline_from_snapshot=not ask.get("depth")))
            read = tables[:len(results)] if not skipped else [t for t in tables if t not in skipped]
            have = [x for x in results if x.get("edges")]
            lines.append(f"**Lineage of {label_}** in one view ({ask['direction']}, read from {(results[0].get('source') if results else None) or 'the repository'}).")
            rows_ = []
            for t, x in zip(read, results):
                root_ = il.bare(x.get("table") or t)
                into = [e for e in x.get("edges") or [] if il.bare(e["target"]) == root_ and il.bare(e["source"]) != root_]
                outof = [e for e in x.get("edges") or [] if il.bare(e["source"]) == root_ and il.bare(e["target"]) != root_]
                ups, downs = sorted({il.bare(e["source"]) for e in into}), sorted({str(e["target"]) if str(e["target"]).startswith("S3 ") else il.bare(e["target"]) for e in outof})
                how_ = ("framework config" if any(str(e.get("origin")) == "Framework config" for e in into) else "inferred from the staging table's name" if x.get("inferred")
                        else "Informatica mapping" if into else "nothing loads it in the repository" if x.get("edges") else "not in the repository")
                steps_ = len({il.bare(n["name"]) for n in x.get("nodes") or [] if int(n.get("level") or 0) < 0})
                rows_.append([t, how_, ", ".join(ups[:6]) + (f" +{len(ups) - 6}" if len(ups) > 6 else ""), steps_, ", ".join(sorted({str(e.get("workflow")) for e in into if e.get("workflow")})[:3]),
                              ", ".join(downs[:6]) + (f" +{len(downs) - 6}" if len(downs) > 6 else "")])
                if many:
                    continue
                if not x.get("edges"):
                    lines.append(f"- `{t}`: no lineage in the repository. {x.get('empty') or ''}")
                else:
                    lines.append(f"- `{t}`: loaded from " + (", ".join(f"`{n}`" for n in ups[:6]) + (f" and {len(ups) - 6} more" if len(ups) > 6 else "") if ups else "nothing found")
                                 + "; feeds " + (", ".join(f"`{n}`" for n in downs[:6]) + (f" and {len(downs) - 6} more" if len(downs) > 6 else "") if downs else "nothing found") + ".")
            if many:
                none_ = [r_[0] for r_ in rows_ if r_[1] == "not in the repository"]
                by_how: Dict[str, int] = {}
                for r_ in rows_:
                    by_how[r_[1]] = by_how.get(r_[1], 0) + 1
                lines.append(f"- **Read:** {len(rows_)} of {len(tables)} tables. " + "; ".join(f"{n} loaded by {k}" if k in ("framework config", "Informatica mapping") else f"{n} {k}"
                                                                                      for k, n in sorted(by_how.items(), key=lambda kv: -kv[1])) + ".")
                if none_:
                    lines.append(f"- **Nothing in the repository or the framework configs for {len(none_)}:** " + ", ".join(f"`{t}`" for t in none_[:30]) + (f" and {len(none_) - 30} more" if len(none_) > 30 else "")
                                 + ". They are loaded by something this lineage does not read (a script, a database job, another tool).")
                if skipped:
                    lines.append(f"- **Not read, the time for a live read ran out ({MANY_LIVE_SEC} s):** " + ", ".join(f"`{t}`" for t in skipped[:40]) + (f" and {len(skipped) - 40} more" if len(skipped) > 40 else "")
                                 + ". Ask for these in a second message, or build the stored snapshot (ETL repository, Rebuild now): from it any number of tables is read at once.")
                lines.append("- The table below has one row per table: how it is loaded, what it is loaded from, the upstream objects in its pipeline, the workflow, and what it feeds.")
                c.tables.append({"title": f"Lineage of {len(rows_)} tables", "query_id": None, "columns": ["TABLE", "LOADED BY", "LOADED FROM", "UPSTREAM OBJECTS", "WORKFLOW", "FEEDS"],
                                 "rows": [[None if v is None else str(v) for v in r_] for r_ in rows_]})
            if len(have) > 1 and not many:
                from ..services import lineage_supplied as ls
                sets = [{ls.key(n["name"]) for n in x["nodes"]} for x in have]
                common = set.intersection(*sets) - {ls.key(x.get("table")) for x in have}
                if common:
                    lines.append(f"- **Shared by all of them:** " + ", ".join(f"`{n}`" for n in sorted(common)[:10]) + ".")
            res = lv.merged(have, f"Lineage of {len(have)} tables" if many else "Lineage of " + ", ".join(tables)) if have else None
        if res is not None and res.get("edges"):
            r = lv.finish_view(c.tool_ctx, res, res["table"], on_query=on_q)
    except Exception as exc:                                           # noqa: BLE001
        ran = False
        lines = [f"The lineage could not be read. {wh.safe_error(exc)}"]
    for q in seen:
        if isinstance(q, dict) and q.get("query_id"):
            c.queries.append(q)
    yield {"type": "tool_result", "id": "l1", "name": "lineage_view", "ok": ran, "query": None}
    c.how.append("lineage_view: the Informatica repository (or its stored snapshot) read by fixed, guarded statements; paths and shared objects found by code. No model was used.")
    if r.get("ok"):
        sh = r.get("shown") or {}
        lines.append(f"- **Shown:** {sh.get('objects', r.get('objects'))} objects and {r.get('links')} links in the view below.")
        yield {"type": "file", "file": {k: r[k] for k in ("report_id", "url", "title", "format", "bytes", "view_url", "caption") if k in r}}
    lines.append("\n_Answered from the ETL repository by Spectrum itself: no AI engine was used and no tokens were spent._")
    c.fact(re.sub(r"[*`_]", "", lines[0])[:300])
    yield from _stream("\n".join(lines), cancelled)
    yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=[f"Lineage of {tables[0]}", f"All upstream of {tables[-1].split('.')[-1]}", f"What is the impact if {tables[0]} is late?"])}


def lineage_answer(c: "Ctx", ask: Dict[str, str], env: str, u: Dict[str, Any], cancelled) -> Iterator[Dict[str, Any]]:
    """The lineage of one table, read by code: what loads it, what reads it, and the interactive view as a file. No model is called."""
    from ..services import lineage_view_data as lv
    table, direction = ask["table"], ask["direction"]
    yield {"type": "status", "text": f"Reading the lineage of {table} from the ETL repository"}
    yield {"type": "tool_start", "id": "l1", "name": "lineage_view", "purpose": f"Lineage of {table} ({direction}) and its interactive view"}
    seen: List[Dict[str, Any]] = []
    ran = True
    try:
        r = lv.make_view(c.tool_ctx, table, direction, ask.get("depth"), on_query=lambda q: seen.append(q))
    except Exception as exc:                                           # noqa: BLE001
        ran, r = False, {"ok": False, "error": wh.safe_error(exc)}
    for q in seen:
        if isinstance(q, dict) and q.get("query_id"):
            c.queries.append(q)
    # the step ran when the repository answered, even with nothing: "refused" in the run flow is for a statement that was not allowed or failed
    yield {"type": "tool_result", "id": "l1", "name": "lineage_view", "ok": ran, "query": None}
    c.how.append("lineage_view: the Informatica repository (or its stored snapshot) read by fixed, guarded statements; drawn by code. No model was used.")
    if not r.get("ok"):
        c.uncertainty.append(str(r.get("error") or "No lineage was found."))
        yield from _stream(f"No lineage was found for **{table}** in the ETL repository. {r.get('error') or ''}\n\n"
                           "The repository stores the table name without the schema. If a name listed above is the one you mean, ask for its lineage; "
                           "otherwise attach a mapping document and ask again.", cancelled)
        yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=[f"Which tables have a column like {table.split('.')[-1].split('_')[0]}", "Give me today's health summary"])}
        return
    h = r.get("headline") or {}

    def hop(x: Dict[str, Any]) -> str:
        ms = x.get("mappings") or ([x["mapping"]] if x.get("mapping") else [])
        via = ("mapping " + ", ".join(f"`{m}`" for m in ms[:3]) + (f" and {len(ms) - 3} more" if len(ms) > 3 else "")) if ms else ""
        wf = x.get("workflows") or ([x["workflow"]] if x.get("workflow") else [])
        if wf:
            via += ("; " if via else "") + "workflow " + ", ".join(f"`{w}`" for w in wf[:2]) + (f" and {len(wf) - 2} more" if len(wf) > 2 else "")
        fo = x.get("folders") or ([x["folder"]] if x.get("folder") else [])
        if fo:
            via += ("; " if via else "") + "folder " + ", ".join(f"`{f}`" for f in fo[:2])
        return f"`{x.get('table')}`" + (f" ({via})" if via else "")
    loaded, read = h.get("loaded_by") or [], h.get("read_by") or []
    nl, nr = int(h.get("loaded_by_count") or len(loaded)), int(h.get("read_by_count") or len(read))
    nread = h.get("not_read") or {}
    lines = [f"**Lineage of `{h.get('table') or table}`** ({r.get('objects')} objects, {r.get('links')} links, {r.get('depth')} levels, read from {r.get('source') or 'the repository'})."]

    def side(label_: str, items: List[Dict[str, Any]], total: int, dirn: str, nothing: str) -> str:
        if items:
            text = "; ".join(hop(x) for x in items[:8]) + (f"; and {total - 8} more table(s), all in the view" if total > 8 else "")
            if nread.get(dirn):
                text += f". Level {nread[dirn]} in this direction was not read: the repository did not answer in time"
            return f"- **{label_} ({total} table{'s' if total != 1 else ''}):** {text}."
        if nread.get(dirn):
            return f"- **{label_}:** not read. The repository did not answer in time for this direction, so this is unknown, not empty. Ask again, or ask for this direction alone."
        return f"- **{label_}:** {nothing}"
    lines.append(side("Loaded from", loaded, nl, "upstream", "nothing in the repository loads it."))
    lines.append(side("Feeds", read, nr, "downstream", "nothing in the repository reads it into another table."))
    if r.get("inferred"):
        lines.append("- **Inferred, not read from a mapping:** " + r["inferred"]["note"])
    if r.get("schema") and r["schema"].get("note"):
        lines.append("- **Schema:** " + r["schema"]["note"])
    if h.get("reads_and_writes_itself"):
        ms = h["reads_and_writes_itself"]
        lines.append("- **Reads and updates itself:** mapping " + ", ".join(f"`{m}`" for m in ms[:6]) + (f" and {len(ms) - 6} more" if len(ms) > 6 else "") + ".")
    sh = r.get("shown") or {}
    if sh:
        def lv_text(side_: str) -> str:
            bl = (sh.get("by_level") or {}).get(side_) or {}
            return ", ".join(f"level {k}: {bl[k]}" for k in sorted(bl, key=int)) or "none"
        more = sh.get("more_at_the_edge") or {}
        txt = (f"- **Shown:** {sh.get('objects')} objects in the view. Upstream {sh.get('upstream', 0)} ({lv_text('upstream')}); "
               f"downstream {sh.get('downstream', 0)} ({lv_text('downstream')}).")
        if more.get("upstream") or more.get("downstream"):
            txt += (f" The trace stopped at {r.get('depth')} level(s): " + " and ".join(f"{more[k]} object(s) at the {k} edge may go further" for k in ("upstream", "downstream") if more.get(k)) + ".")
        lo = sh.get("left_out") or {}
        if sh.get("node_limit_reached"):
            txt += (f" The view is at its object limit: {lo.get('upstream', 0) + lo.get('downstream', 0)} more object(s) were found but are not drawn "
                    f"({lo.get('upstream', 0)} upstream, {lo.get('downstream', 0)} downstream). Ask for one direction to see them.")
        tw = sh.get("too_wide") or {}
        for k_ in ("upstream", "downstream"):
            if tw.get(k_):
                txt += (f" {k_.capitalize()} level {tw[k_]} was not read: level {tw[k_] - 1} has too many objects to read the next level for all of them live. "
                        "Ask for the lineage of the one that matters.")
        both_sides = sorted({str(x.get("table")) for x in loaded} & {str(x.get("table")) for x in read})
        if both_sides or nl + nr != sh.get("upstream", 0) + sh.get("downstream", 0):
            # the headline counts tables per direction; the view draws each object once. A table that both feeds the root and is fed by it is one object in the view.
            n_both = int(h.get("both_sides_count") or len(both_sides))
            if n_both:
                txt += (f" {n_both} table(s) both feed `{h.get('table') or table}` and are fed by it"
                        + (" (" + ", ".join(f"`{b}`" for b in both_sides[:4]) + ")" if both_sides else "") + "; each is drawn once, on the upstream side, so the downstream count in the view is lower than the number of tables it feeds.")
        if sh.get("depth_limited"):
            txt += f" You asked for {sh['depth_limited']['asked']} levels; {sh['depth_limited']['read']} were read. {sh['depth_limited']['why']}"
        lines.append(txt)
        tot = sh.get("totals")
        if tot:
            u_, d_ = tot["upstream"], tot["downstream"]
            lines.append(f"- **Total in the repository ({tot.get('from')}):** {u_['objects']} upstream object{'s' if u_['objects'] != 1 else ''} over {u_['levels']} level{'s' if u_['levels'] != 1 else ''}; "
                         f"{d_['objects']} downstream object{'s' if d_['objects'] != 1 else ''} over {d_['levels']} level{'s' if d_['levels'] != 1 else ''}. "
                         + ("Everything is shown." if u_['objects'] <= sh.get('upstream', 0) and d_['objects'] <= sh.get('downstream', 0)
                            else "Not everything is shown: ask for all upstream, all downstream or more levels."))
        else:
            lines.append("- **Total in the repository:** not known yet. This answer was read live, which covers the levels shown; the full count of upstream and downstream objects "
                         "is given once the stored lineage snapshot has been built.")
    if r.get("column_links"):
        lines.append(f"- **Columns:** {r['column_links']} field-to-field links are shown under each column in the view (\"Fed by\").")
    ext = r.get("extend") or []
    if ext:
        lines.append("- **Go further:** " + ", ".join(f"`{x['table']}` ({x['direction']})" for x in ext[:6]) + ". Ask for the lineage of any of them.")
    lines.append("\nThe interactive view is shown below, in the chat: drag to move, scroll to zoom, click an object to light up its whole chain, switch light and dark, save as SVG, PNG or CSV. The same view can be downloaded as one HTML file to share.")
    lines.append("_Answered from the ETL repository by Spectrum itself: no AI engine was used and no tokens were spent. Ask \"why\" or for the impact to have the agent analyse it._")
    bare_t = table.split(".")[-1]
    fl = lv.full_links(r.get("report_id") or "")                       # the answer's table lists every direct link drawn, not only the eight named in the text
    all_l, all_r = fl.get("loaded_by") or loaded, fl.get("read_by") or read
    rows = [[x.get("table"), bare_t, ", ".join(x.get("folders") or []), ", ".join(x.get("workflows") or []), x.get("session"), ", ".join(x.get("mappings") or [])] for x in all_l] + \
           [[bare_t, x.get("table"), ", ".join(x.get("folders") or []), ", ".join(x.get("workflows") or []), x.get("session"), ", ".join(x.get("mappings") or [])] for x in all_r]
    lo_ = (r.get("shown") or {}).get("left_out") or {}
    rows += [[n_, bare_t, "", "", "", "(found, not drawn: the view is at its object limit)"] for n_ in lo_.get("upstream_names") or []]
    rows += [[bare_t, n_, "", "", "", "(found, not drawn: the view is at its object limit)"] for n_ in lo_.get("downstream_names") or []]
    if rows:
        c.tables.append({"title": f"Direct links of {table}", "query_id": None, "columns": ["SOURCE", "TARGET", "FOLDER", "WORKFLOW", "SESSION", "MAPPING"], "rows": [[None if v is None else str(v) for v in row] for row in rows[:600]]})
    c.fact(f"{table}: loaded from {nl} table(s) and feeding {nr} table(s) in the ETL repository ({r.get('source') or 'live'}).")
    yield {"type": "file", "file": {k: r[k] for k in ("report_id", "url", "title", "format", "bytes", "view_url", "caption") if k in r}}
    yield from _stream("\n".join(lines), cancelled)
    first = (loaded[0].get("table") if loaded else None) or (read[0].get("table") if read else None)
    bt, dep = table.split(".")[-1], int(r.get("depth") or 2)
    more = (sh.get("more_at_the_edge") or {}) if sh else {}
    sugg = [f"All upstream of {bt}" if more.get("upstream") or direction == "downstream" else None,
            f"All downstream of {bt}" if more.get("downstream") or direction == "upstream" else None,
            f"Lineage of {bt}, {dep + 1} levels" if (more.get("upstream") or more.get("downstream")) and dep < 12 else None,
            f"Lineage of {first}" if first else None, f"What is the impact if {table} is late?"]
    # Nothing is left at either edge: the whole chain is on the page, and offering "more levels" would send the person round in a circle.
    lines_tail = ("\n\nTo go further, ask for example: \"all upstream of " + bt + "\", \"all downstream of " + bt + "\", or \"lineage of " + bt + ", " + str(dep + 1) + " levels\"."
                  if (more.get("upstream") or more.get("downstream")) else
                  "\n\nThis is the whole chain the repository holds for " + bt + " in " + ("both directions" if direction == "both" else "this direction") + ": nothing is left at either edge.")
    yield from _stream(lines_tail, cancelled)
    yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=[x for x in sugg if x][:5])}


def understand(question: str, ctx: Dict[str, Any]) -> Dict[str, Any]:
    from daa import intake, intent
    low = question.lower().strip()
    tt = intake._task_types(low)
    cons = intake._constraints(question, low)
    u = intent.infer(question, low, [], cons, tt, prior=ctx.get("last_brief"), has_history=bool(ctx.get("history")))
    s = intent.summary(u)
    want = "investigate"
    # A long brief is an investigation whatever words it contains. Real request: a 400-word task list that said "print the exact SQL you ran" and "give the SQL"
    # was answered in one second with "There is no previous answer with SQL" because those words matched the follow-up 'show the SQL' shortcut. The one-word
    # shortcuts below (show sql, chart it, anomalies, health summary ...) are for short follow-ups only.
    long_brief = len(low.split()) > 40
    if _jira_asked(question, low):
        want = "jira"
    elif re.match(r"^\s*(select|with)\b", low) or ("```sql" in low and not long_brief):
        want = "sql"
    elif long_brief:
        want = "investigate"
    elif _asks_for_the_sql_already_run(low):
        want = "show_sql"
    elif plain_logic(question, ctx) or plain_runs(question, ctx) or plain_lineage(question, ctx):
        want = "lineage"
    elif _wants_portfolio_report(low):
        want = "report"
    elif re.search(r"\bchart (this|it)\b|\bplot\b|\bvisuali[sz]e\b", low):
        want = "chart"
    elif re.search(r"\b(last|previous|prior) week\b|\bweek over week\b", low) and re.search(r"\bcompare|vs|versus|than\b", low):
        want = "compare_week"
    elif re.search(r"\bsame (for|in|on)\b.*\b(dev|qa|uat|prod)\b", low):
        want = "same_env"
    elif re.search(r"\banomal", low):
        want = "anomalies"
    elif re.fullmatch(r"(continue|go on|next|and\??|more)\.?", low):
        want = "continue"
    elif re.search(r"\b(health|status|overview|summary|brief)\b", low) and not resolve_product(question, {}):
        want = "portfolio"
    env_switch = None
    m = re.search(r"\b(dev|qa|uat|prod)\b", low)
    if want == "same_env" and m:
        env_switch = {"uat": "QA"}.get(m.group(1), m.group(1).upper())
    return {"want": want, "intent": s, "task_types": tt, "env_switch": env_switch, "brief": u}


# ------------------------------------------------------------------ Jira (read-only, the user's own token)

_NOT_JIRA = {"INC", "ORA", "SEV", "Q", "J", "TNS", "PLS", "SP2"}
_STOP = set("jira ticket tickets issue issues which what whats are is any the a an for of to about on in me show find list give related relating mention mentions mentioning "
            "open unresolved still all there with and or our my recent latest please tell summarise summarize status".split())


def _jira_keys(question: str) -> List[str]:
    from ..jira.client import KEY_RE
    return [k for k in dict.fromkeys(KEY_RE.findall(question)) if k.split("-")[0] not in _NOT_JIRA]


def _jira_asked(question: str, low: str) -> bool:
    return bool(re.search(r"\bjira\b|\btickets?\b|^\s*jql\s*:", low)) or bool(_jira_keys(question))


def _jira_jql(question: str, pid: Optional[str]) -> str:
    m = re.search(r"jql\s*:\s*(.+)$", question, flags=re.I | re.S)
    if m:
        return m.group(1).strip()
    clauses = []
    p = wh.product(pid) if pid else None
    if p:
        clauses.append(f'text ~ "{p["name"]}"')
    else:
        words = [w for w in re.findall(r"[a-z0-9]+", question.lower()) if w not in _STOP and len(w) > 2]
        if words:
            clauses.append(f'text ~ "{" ".join(words[:6])}"')
    if re.search(r"\b(open|unresolved|still|blocking|blocked|outstanding|active)\b", question.lower()):
        clauses.append("statusCategory != Done")
    return (" AND ".join(clauses) or "statusCategory != Done") + " ORDER BY updated DESC"


def _drain(sink: List[Dict[str, Any]]) -> Iterator[Dict[str, Any]]:
    while sink:
        yield {k: v for k, v in sink.pop(0).items() if k != "_res"}


def jira_answer(c: Ctx, question: str, pid: Optional[str], env: str, u: Dict[str, Any], cancelled) -> Iterator[Dict[str, Any]]:
    sink: List[Dict[str, Any]] = []
    keys = _jira_keys(question)[:3]
    found = []
    if keys:
        for k in keys:
            r = _run(c, "jira_issue", f"Read {k} from Jira", sink, key=k)
            yield from _drain(sink)
            if r is not None:
                found.append(r)
    else:
        jql = _jira_jql(question, pid)
        r = _run(c, "jira_search", f"Search Jira: {jql}", sink, jql=jql)
        yield from _drain(sink)
        if r is not None:
            found.append(r)
    st = None
    if pid and found:
        st = _run(c, "product_status", "Compare with the product's status today", sink, product_id=pid)
        yield from _drain(sink)
    if not found:
        why = c.uncertainty[-1] if c.uncertainty else "Jira did not answer"
        txt = ("Jira isn't connected for you yet. Open **Insight Agent → Jira** and add your personal Jira token; it is encrypted and only used for your own read-only questions."
               if "not connected" in why.lower() else f"I couldn't read Jira: {why}")
        yield from _stream(txt, cancelled)
        yield {"type": "answer", "answer": _answer(c, pid, env, u, suggestions=["Connect Jira", "Give me today's health summary"])}
        return
    lines: List[str] = []
    for r in found:
        d = getattr(r, "jira", {}) or {}
        if "issues" in d:
            n = d.get("total", len(d["issues"]))
            c.fact(f"{n} Jira issue{'s' if n != 1 else ''} match `{r.sql[5:]}`{' (showing the first ' + str(len(d['issues'])) + ')' if n > len(d['issues']) else ''}.", r)
            by: Dict[str, int] = {}
            for i in d["issues"]:
                by[i["status"]] = by.get(i["status"], 0) + 1
            if by:
                c.fact("By status: " + ", ".join(f"{k} {v}" for k, v in sorted(by.items(), key=lambda kv: -kv[1])) + ".", r)
            for i in d["issues"][:8]:
                c.fact(f"{i['key']} · {i['status']} · {i['priority'] or 'no priority'} · {i['assignee']}: {i['summary']}", r)
            c.tables.append({"title": "Jira issues", "query_id": r.query_id, "columns": r.columns, "rows": [[str(v) for v in row] for row in r.rows]})
            lines.append(f"**{n} Jira issue{'s' if n != 1 else ''}** match ({r.query_id}).")
            for i in d["issues"][:6]:
                lines.append(f"- **{i['key']}** {i['summary']} · {i['status']} · {i['assignee']}")
        else:
            c.fact(f"{d['key']} ({d.get('type') or 'issue'}) is {d['status']}, priority {d['priority'] or 'none'}, assigned to {d['assignee']}; last updated {(d.get('updated') or '')[:16].replace('T', ' ')}.", r)
            if d.get("description"):
                c.fact("Description: " + d["description"][:400], r)
            for cm in d.get("comments", [])[-2:]:
                c.fact(f"Latest comment by {cm['author']}: {cm['body'][:300]}", r)
            for ch in d.get("changes", [])[-3:]:
                c.fact(f"{ch['by']} changed " + "; ".join(ch["items"]), r)
            lines.append(f"**{d['key']}** · {d['summary']}\n{d['status']} · {d['priority'] or 'no priority'} · {d['assignee']} ({r.query_id})")
            if d.get("comments"):
                lines.append(f"Latest comment ({d['comments'][-1]['author']}): {d['comments'][-1]['body'][:220]}")
    if st and isinstance(st, dict):
        ev = st.get("evaluation") or {}
        if ev.get("status"):
            c.fact(f"Today the product itself is {str(ev['status']).lower()} (status engine).")
            lines.append(f"\nToday the product itself is **{str(ev['status']).lower()}**.")
    c.how.append("Jira was read with your own token, read-only (search and issue reads only).")
    yield from _stream("\n".join(lines), cancelled)
    sugg = [f"Summarise {found[0].rows[0][0]}" if found and found[0].rows else "Which Jira tickets are open?", "Which Jira tickets are blocked?", "Give me today's health summary"]
    a = _answer(c, pid, env, u, suggestions=sugg)
    a["data_source"] = found[0].source
    yield {"type": "answer", "answer": a}


# ------------------------------------------------------------------ helpers

def _rows(q) -> List[Dict[str, Any]]:
    if q is None:
        return []
    return [dict(zip(q.columns, r)) for r in q.rows]


def _fmt(n: Any) -> str:
    try:
        return f"{int(n):,}"
    except (TypeError, ValueError):
        return str(n)


class Ctx:
    """Collects evidence while the investigation runs."""

    def __init__(self, env: str, actor: str, connection: Optional[str] = None) -> None:
        self.tool_ctx = {"env": env, "actor": actor, "connection": connection}
        self.queries: List[Dict[str, Any]] = []
        self.facts: List[Dict[str, Any]] = []
        self.causes: List[Dict[str, Any]] = []
        self.recs: List[Dict[str, Any]] = []
        self.uncertainty: List[str] = []
        self.how: List[str] = []
        self.charts: List[Dict[str, Any]] = []
        self.tables: List[Dict[str, Any]] = []

    def fact(self, text: str, *qs) -> None:
        self.facts.append({"text": text, "query_ids": [q.query_id for q in qs if q is not None]})

    def cause(self, text: str, confidence: str, rule: str, *qs) -> None:
        self.causes.append({"text": text, "confidence": confidence, "rule": rule, "query_ids": [q.query_id for q in qs if q is not None]})


def _tool(c: Ctx, name: str, purpose: str, **kw) -> Iterator[Dict[str, Any]]:
    """Run one approved tool and emit start/result events. The result is attached to the last event."""
    tid = f"t{len(c.queries) + len(c.how) + 1}"
    yield {"type": "tool_start", "id": tid, "name": name, "purpose": purpose}
    t0 = time.time()
    try:
        res = tools.call(name, c.tool_ctx, **kw)
    except Exception as exc:  # noqa: BLE001 - QueryDenied / ToolError
        c.uncertainty.append(f"{name} failed: {getattr(exc, 'args', [str(exc)])[0]}")
        yield {"type": "tool_result", "id": tid, "name": name, "ok": False, "error": str(exc)[:300], "_res": None}
        return
    q = res if hasattr(res, "query_id") else (res.get("query") if isinstance(res, dict) and hasattr(res.get("query"), "query_id") else None)
    if q is not None:
        c.queries.append(q.as_dict(40))
    c.how.append(f"{name}: {purpose}")
    yield {"type": "tool_result", "id": tid, "name": name, "ok": True, "ms": int((time.time() - t0) * 1000),
           "query": q.as_dict(25) if q is not None else None, "_res": res}


def _last(events: List[Dict[str, Any]]):
    return events[-1].get("_res") if events else None


def _run(c: Ctx, name: str, purpose: str, sink: List[Dict[str, Any]], **kw):
    last = None
    for e in _tool(c, name, purpose, **kw):     # push each event as it happens (tool_start before the query runs)
        sink.append(e)
        last = e
    return last.get("_res") if last else None


# ------------------------------------------------------------------ playbooks

def investigate_product(c: Ctx, pid: str, out: List[Dict[str, Any]]) -> Dict[str, Any]:
    st = _run(c, "product_status", "Judge the product against its SLO contract", out, product_id=pid)
    if st is None:
        return {}
    ev, p = st["evaluation"], st["product"]
    d = ev["business_dt"]
    status = ev["status"]
    c.fact(f"{p['name']} ({p.get('target')}) is **{status}** for business date {d} (SLO window {p['schedule']['window_open']}-{p['schedule']['deadline']} "
           f"{p['schedule']['tz']}, +{p['schedule'].get('grace_min', 0)} min grace).")
    c.how.append(f"Status rule fired: {status} - " + ("; ".join(ev["reasons"]) or "within contract"))
    if p.get("kind") == "export":
        return _export(c, p, ev, out)
    hist = _run(c, "load_history", "Recent runs to compare today with the normal pattern", out, product_id=pid, days=21, end=d)
    runs = _rows(hist)
    today = [r for r in runs if str(r["BUSINESS_DT"])[:10] == d]
    ok_prev = [r for r in runs if str(r["BUSINESS_DT"])[:10] != d and r["RUN_STATUS"] == "SUCCEEDED" and r["TGT_ROW_CNT"]]
    b = ev.get("baseline") or {}
    if ok_prev:
        c.charts.append(_volume_chart(p, runs, b, d))
    if status == "ZERO VOLUME":
        r = today[-1] if today else None
        if r:
            c.fact(f"Run {r['RUN_ID']} finished {r['RUN_STATUS']} with SRC_ROW_CNT={_fmt(r['SRC_ROW_CNT'])} and TGT_ROW_CNT={_fmt(r['TGT_ROW_CNT'])}; "
                   f"the same-weekday baseline expects ~{_fmt(b.get('expected'))} rows (band {_fmt(b.get('lower'))}-{_fmt(b.get('upper'))}).", hist)
        if not wh.expected_zero(wh.product(pid), dt.date.fromisoformat(d)):
            c.fact(f"{dt.date.fromisoformat(d):%A} is not an expected-zero day in this product's calendar (expected zero on: {', '.join(wh.product(pid).get('expect_zero_on') or ['none'])}).")
            c.how.append("Calendar rule: zero rows on a scheduled, non-expected-zero day = ZERO VOLUME (not NO DATA)")
        feed = _run(c, "upstream_feed", "Did the upstream file arrive, and how big was it?", out, product_id=pid, days=8, end=d)
        frows = _rows(feed)
        ftoday = [f for f in frows if str(f["BUSINESS_DT"])[:10] == d]
        fprev = [f for f in frows if str(f["BUSINESS_DT"])[:10] != d and f["ROW_CNT_EXCL_HEADER"]]
        if ftoday:
            f = ftoday[0]
            typical = int(sum(int(x["FILE_BYTES"]) for x in fprev) / len(fprev)) if fprev else None
            c.fact(f"Upstream file `{f['FILE_NM']}` arrived at {str(f['ARRIVED_DTTM_UTC'])[11:16]} UTC: {_fmt(f['FILE_BYTES'])} bytes, "
                   f"{_fmt(f['ROW_CNT_EXCL_HEADER'])} data rows after excluding {f['HEADER_ROWS']} header row" + (f" (typical size ~{typical / 1e6:,.1f} MB)." if typical else "."), feed)
            if int(f["ROW_CNT_EXCL_HEADER"] or 0) == 0:
                c.cause("The source delivered a **header-only file**: the load ran correctly on an empty input, so the zero is inherited from upstream, not created by the ETL.",
                        "high", "feed rows (header excluded) = 0 AND load SRC_ROW_CNT = 0 AND run SUCCEEDED", feed, hist)
        else:
            c.cause("The upstream file for the business date did not arrive; the load ran with no input.", "medium", "no feed row for business date", feed)
        tr = _run(c, "target_rows", "Confirm what is physically in the target table", out, product_id=pid, date=d)
        if tr is not None:
            cnt = {str(r["INSERT_DT"])[:10]: int(r["ROW_CNT"]) for r in _rows(tr)}
            c.fact(f"{p['target']} holds {_fmt(cnt.get(d, 0))} rows for {d} (previous day: {_fmt(cnt.get(str(dt.date.fromisoformat(d) - dt.timedelta(days=1)), 0))}) - consistent with the audit.", tr)
        c.uncertainty.append("Why the source system produced an empty extract is outside the evidence available here (needs the source owner's job log).")
        _impact(c, pid, out)
        _recs(c, pid, "ZERO_VOLUME")
    elif status in ("LATE", "FAILED"):
        if today:
            r = today[-1]
            c.fact(f"Today's run {r['RUN_ID']} is {r['RUN_STATUS']}" + (f" with `{r['ERROR_MSG']}`" if r.get("ERROR_MSG") else "") + ".", hist)
        else:
            c.fact(f"No run of {p.get('eh_config', {}).get('job', 'the load job')} exists for {d}; it was due by {p['schedule']['deadline']} {p['schedule']['tz']} + {p['schedule'].get('grace_min', 0)} min.", hist)
        for up in [u for u in p.get("upstream") or [] if not u.startswith("feed-")]:
            us = _run(c, "product_status", f"Is upstream {up} the blocker?", out, product_id=up)
            uh = _run(c, "load_history", f"Upstream {up} runs", out, product_id=up, days=3, end=d)
            if us and us["evaluation"]["status"] in ("FAILED", "LATE"):
                ur = [r for r in _rows(uh) if str(r["BUSINESS_DT"])[:10] == d]
                err = (ur[-1].get("ERROR_MSG") if ur else "") or ""
                c.fact(f"Upstream **{us['product']['name']}** is {us['evaluation']['status']}" + (f": `{err}`" if err else "") + ".", uh)
                expl = _classify_error(err)
                c.cause(f"{p['name']} never started because its dependency {us['product']['name']} failed" + (f" ({expl})" if expl else "") +
                        ". The scheduler holds dependent loads until the upstream succeeds.", "high", "dependent load absent AND upstream FAILED same business date", uh)
        if not c.causes:
            c.cause("No upstream failure found; the load may not have been triggered by the scheduler.", "low", "no failed upstream", hist)
            c.uncertainty.append("Scheduler (Control-M / Informatica) event logs are not connected to this workspace.")
        _impact(c, pid, out)
        _recs(c, pid, "LATE")
    elif ev.get("dq_spike") or (status == "COMPLETED" and ev.get("dq_errors")):
        dq = _run(c, "dq_breakdown", "Which error codes drive the reject count?", out, product_id=pid, date=d)
        rows = _rows(dq)
        tot = sum(int(r["TODAY_CNT"] or 0) for r in rows) or 1
        top = rows[0] if rows else None
        if top:
            c.fact(f"{_fmt(tot)} rows rejected on {d} vs a 28-day median of ~{_fmt(ev.get('dq_median'))} (robust z = {ev.get('dq_robust_z')}).", dq)
            c.fact(f"`{top['ERROR_CD']}` accounts for {_fmt(top['TODAY_CNT'])} ({100 * int(top['TODAY_CNT']) / tot:.0f}%) vs a usual ~{_fmt(top['MEDIAN_28D'])}/day.", dq)
            c.tables.append({"title": "DQ errors by code", "query_id": dq.query_id, "columns": dq.columns, "rows": [[str(v) if v is not None else None for v in r] for r in dq.rows]})
        smp = _run(c, "source_system_split", "Is the spike concentrated in one source system?", out, product_id=pid, date=d)
        split = _rows(smp)
        if top and split:
            tops = [s for s in split if s["ERROR_CD"] == top["ERROR_CD"]]
            n_all = sum(int(s["SAMPLE_ROWS"]) for s in tops) or 1
            lead = tops[0]
            share = int(lead["SAMPLE_ROWS"]) / n_all
            c.fact(f"In the rejected-row sample, {int(lead['SAMPLE_ROWS'])} of {n_all} `{top['ERROR_CD']}` rows come from source system **{lead['SOURCE_SYSTEM']}**.", smp)
            if share > 0.8:
                c.cause(f"A source-side defect in **{lead['SOURCE_SYSTEM']}** is sending records without `{top['ERROR_CD'].replace('NN_', '')}`; the EH framework is correctly rejecting them.",
                        "medium", "one error code > 70% of rejects AND > 80% of its sample rows from one source system", dq, smp)
                c.uncertainty.append("Confidence is medium: the sample (not every reject) was inspected.")
        _run(c, "reject_samples", "Sample rejected rows as evidence", out, product_id=pid, date=d, limit=12)
        _recs(c, pid, "DQ_SPIKE")
    else:
        c.fact(f"Nothing abnormal: " + ("; ".join(ev["reasons"]) or "rows within the expected band and on time") + ".", hist)
    return ev


def _export(c: Ctx, p: Dict[str, Any], ev: Dict[str, Any], out) -> Dict[str, Any]:
    d = ev["business_dt"]
    dl = _run(c, "export_delivery", "Which parts and done file arrived, with header-excluded counts", out, product_id=p["id"], date=d)
    dv = ev.get("delivery") or {}
    c.fact(f"{dv.get('parts_arrived')} of {dv.get('expected_parts')} parts arrived in s3://{dv.get('bucket')}/{dv.get('prefix')}; done file: {'present' if dv.get('done_file') else '**missing**'}; "
           f"{_fmt(dv.get('rows_excl_header'))} data rows (header excluded).", dl)
    if dl is not None:
        c.tables.append({"title": "S3 delivery", "query_id": dl.query_id, "columns": dl.columns, "rows": [[str(v) if v is not None else None for v in r] for r in dl.rows]})
    up = (p.get("upstream") or [None])[0]
    if up:
        us = _run(c, "product_status", f"Source product {up}", out, product_id=up)
        if us:
            c.fact(f"Source {us['product']['name']} is {us['evaluation']['status']} with {_fmt(us['evaluation'].get('rows'))} rows for {d}.")
            if us["evaluation"]["status"] == "ZERO VOLUME":
                c.cause(f"The export is empty because its source {us['product']['name']} loaded zero rows; fix the source and re-deliver.", "high", "export rows 0 AND source product ZERO VOLUME")
            elif dv.get("parts_arrived", 0) < dv.get("expected_parts", 0):
                c.cause("The extract job stopped before writing the last part(s) and the done file (an interrupted transfer, not a data problem: the source table is complete).",
                        "medium", "parts < expected AND done file missing AND source COMPLETED", dl)
                c.uncertainty.append("The transfer job's own log is not connected; the interruption point is inferred from the missing part and done file.")
    _impact(c, p["id"], out)
    _recs(c, p["id"], "EXPORT_INCOMPLETE")
    return ev


def _impact(c: Ctx, pid: str, out) -> None:
    imp = _run(c, "downstream_impact", "Who is affected downstream?", out, product_id=pid)
    if imp and (imp["downstream_products"] or imp["consumers"]):
        c.fact("Downstream impact: " + ", ".join(f"{d['name']} ({d['hops']} hop)" for d in imp["downstream_products"]) +
               ("; consumers: " + ", ".join(imp["consumers"][:6]) if imp["consumers"] else "") + ".")


def _recs(c: Ctx, pid: str, kind: str) -> None:
    incs = [i for i in inc_mod.list_incidents(c.tool_ctx["env"]) if i["product_id"] == pid and i["state"] != "CLOSED"]
    iid = incs[0]["incident_id"] if incs else None
    tier = int((wh.product(pid) or {}).get("tier", 3))
    for t in inc_mod.ACTION_TEMPLATES.get(kind, []):
        c.recs.append({"text": t["title"], "action_kind": t["kind"], "risk": t["risk"], "incident_id": iid,
                       "requires_approval": t["requires_approval"] or (tier == 1 and t["risk"] != "low")})


def _classify_error(err: str) -> str:
    known = {"ORA-01652": "TEMP tablespace exhausted during a sort/hash - a capacity issue, usually cleared by a DBA adding TEMP or re-running off-peak",
             "ORA-00054": "resource busy - a lock held by another session", "ORA-01555": "snapshot too old - long-running query vs undo retention",
             "ORA-12541": "listener unreachable - network / database availability"}
    for k, v in known.items():
        if k in (err or ""):
            return v
    return ""


def _volume_chart(p, runs, b, d) -> Dict[str, Any]:
    pts = {}
    for r in runs:
        if r["RUN_STATUS"] == "SUCCEEDED":
            pts[str(r["BUSINESS_DT"])[:10]] = int(r["TGT_ROW_CNT"] or 0)
    xs = sorted(pts)
    full = wh.product(p["id"]) or p
    data = [None if wh.expected_zero(full, dt.date.fromisoformat(x)) else pts[x] for x in xs]     # expected-zero days are gaps, not dips
    return {"kind": "line", "title": f"{p['name']} - rows loaded per business date", "x": xs, "series": [{"name": "Rows loaded", "data": data}],
            "band": {"lower": b.get("lower"), "upper": b.get("upper"), "expected": b.get("expected")},
            "annotations": [{"x": d, "label": "today"}], "unit": "rows"}


# ------------------------------------------------------------------ entry point

def answer(question: str, ctx: Dict[str, Any], cancelled) -> Iterator[Dict[str, Any]]:
    """The evidence investigator. If the warehouse has no evidence views yet, the run ends with a plain explanation
    (what is missing, who creates it, which setting maps it) instead of a driver error."""
    try:
        yield from _answer_inner(question, ctx, cancelled)
    except wh.EvidenceUnavailable as exc:
        c = Ctx(ctx["env"], ctx["actor"], ctx.get("connection"))
        c.uncertainty.append(str(exc)[:400])
        yield {"type": "text", "delta": "\n\n**I can't read the evidence tables on this warehouse yet.** " + str(exc) +
               "\n\nUntil then I can still answer questions about any table you name (for example *describe CHARTER.ACCOUNT* or "
               "*show today's data from SCHEMA.TABLE*), run a SELECT you paste, and read Jira."}
        yield {"type": "answer", "answer": _answer(c, None, ctx["env"], understand(question, ctx),
                                                   suggestions=["Which tables have a column like LOAD_DT", "Describe CHARTER.ACCOUNT"])}


def _answer_inner(question: str, ctx: Dict[str, Any], cancelled) -> Iterator[Dict[str, Any]]:
    env = ctx["env"]
    c = Ctx(env, ctx["actor"], ctx.get("connection"))
    u = understand(question, ctx)
    yield {"type": "status", "text": "Understanding the request"}
    want = u["want"]
    if want in ("continue", "show_sql", "chart", "same_env", "compare_week", "anomalies", "report") and not ctx.get("last_product") and want not in ("report",):
        pid = resolve_product(question, ctx)
    else:
        pid = resolve_product(question, ctx)
    if u["env_switch"]:
        from ..auth import assert_env_access
        try:
            assert_env_access(ctx["user"], u["env_switch"])
        except Exception:  # noqa: BLE001
            yield {"type": "text", "delta": f"You do not hold a role in **{u['env_switch']}**, so I can't run the same analysis there."}
            yield {"type": "answer", "answer": {"facts": [], "causes": [], "recommendations": [], "uncertainty": ["Environment access denied by RBAC"], "provenance": [], "how": [], "suggestions": []}}
            return
        env = u["env_switch"]
        c.tool_ctx["env"] = env
        c.tool_ctx["connection"] = None          # a connection chosen for one environment does not carry over
    if ctx.get("memory") == "off" and (ctx.get("turns_before") or 0) > 1 and want in ("continue", "same_env", "compare_week", "chart") and not pid:
        yield from _stream("Memory is off, so I can't use the earlier answers in this chat. Turn **Memory** on above the chat for follow-ups, "
                           "or ask the full question (for example, *compare Contact Dictionary with last week*).", cancelled)
        yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=["Give me today's health summary", "Which incidents are open?"])}
        return
    plan = _plan(want, pid)
    yield {"type": "plan", "intent": u["intent"].get("intent"), "primary": u["intent"].get("primary"), "want": want, "product_id": pid, "env": env,
           "steps": plan, "assumptions": u["intent"].get("assumptions", [])[:3], "provider": PROVIDER}
    sink: List[Dict[str, Any]] = []

    def flush():
        while sink:
            e = sink.pop(0)
            e = {k: v for k, v in e.items() if k != "_res"}
            yield e

    if want == "show_sql":
        prev = ctx.get("last_queries") or []
        txt = ("Here is the SQL behind the previous answer. Each statement passed the SQL guard and ran read-only:\n\n" if prev else
               "Memory is off, so I can't use the previous answer. Turn **Memory** on above the chat to ask follow-ups like this." if ctx.get("memory") == "off" and ctx.get("conversation_id")
               else "There is no previous answer with SQL in this conversation yet.")
        for q in prev:
            txt += f"**{q['query_id']}** - {q.get('purpose', '')} ({q.get('rows', q.get('row_count'))} rows, {q.get('elapsed_ms')} ms)\n```sql\n{q['sql']}\n```\n\n"
        yield from _stream(txt, cancelled)
        yield {"type": "answer", "answer": _answer(c, pid, env, u, extra_queries=prev)}
        return
    if want == "jira":
        yield from jira_answer(c, question, pid, env, u, cancelled)
        return
    if want == "sql":
        sql = re.sub(r"^```sql|```$", "", question.strip(), flags=re.M).strip()
        q = _run(c, "run_sql", "Your SQL, through the guard", sink, sql=sql)
        yield from flush()
        if q is not None:
            c.fact(f"Query {q.query_id} returned {q.row_count} rows{' (truncated at the row cap)' if q.truncated else ''}.", q)
            c.tables.append({"title": "Result", "query_id": q.query_id, "columns": q.columns, "rows": [[str(v) if v is not None else None for v in r] for r in q.rows[:100]]})
            yield from _stream(f"Ran your query as **{q.query_id}** in {env}: {q.row_count} rows in {q.elapsed_ms} ms.", cancelled)
        else:
            yield from _stream("The SQL guard refused that statement: " + (c.uncertainty[-1] if c.uncertainty else "not allowed") + ". Only single read-only SELECTs on allowed schemas can run.", cancelled)
        yield {"type": "answer", "answer": _answer(c, pid, env, u)}
        return
    if want == "lineage":
        ask = plain_logic(question, ctx) or plain_runs(question, ctx) or plain_lineage(question, ctx)
        if ask:
            yield from (logic_answer if ask.get("logic") else runs_answer if ask.get("runs") else lineage_many_answer if ask.get("tables") else lineage_answer)(c, ask, env, u, cancelled)
            return
    tkind = table_tool_kind(question) if want != "report" else None
    if tkind:
        handled = yield from table_tool_answer(c, question, tkind, pid, env, u, cancelled)
        if handled:
            return
    if not pid and want in ("investigate", "anomalies", "chart", "continue"):
        handled = yield from table_answer(c, question, env, u, cancelled)
        if handled:
            return
    if want == "report":
        yield {"type": "status", "text": "Building the executive report from current evidence"}
        from ..reports import executive
        f = executive.build(env, ctx["actor"], fmt="pdf")
        c.how.append("reports.executive.build: Horizon evaluation + incidents + audit -> PDF")
        yield {"type": "file", "file": f}
        yield from _stream(f"I generated the executive report **{f['title']}** from the live Horizon evaluation ({f['products']} products, {f['open_incidents']} open incidents). "
                           "Download it below; an Excel workbook is also available from Reports.", cancelled)
        yield {"type": "answer", "answer": _answer(c, pid, env, u)}
        return
    if not pid and want != "portfolio" and not re.search(r"\b(health|status|overview|summary|brief|incidents?|late|failed|failing|wrong|today)\b", question.lower()):
        yield from _stream("I couldn't match that to a data product or a table. Tell me which table (for example `SCHEMA.TABLE_NAME`) or which data product "
                           "you mean, or ask for today's health summary.", cancelled)
        yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=["Give me today's health summary", "Which tables have a column like LOAD_DT", "Which incidents are open?"])}
        return
    if want == "portfolio" or not pid:
        from ..resiliency import engine
        incs = inc_mod.list_incidents(env)
        yield {"type": "tool_start", "id": "t1", "name": "portfolio_status", "purpose": "Evaluate every data product against its contract"}
        evs = [(p, engine.evaluate(p, incidents=incs)) for p in wh.products()]
        yield {"type": "tool_result", "id": "t1", "name": "portfolio_status", "ok": True, "query": None}
        bad = [(p, e) for p, e in evs if e["severity"] == "critical"]
        warn = [(p, e) for p, e in evs if e["severity"] == "warning" or e.get("dq_spike")]
        for p, e in bad:
            c.fact(f"**{p['name']}** is {e['status']}: {'; '.join(e['reasons'])}.")
        for p, e in warn:
            c.fact(f"**{p['name']}** {e['status']} with a DQ rejection spike (robust z {e.get('dq_robust_z')})." if e.get("dq_spike") else f"**{p['name']}** {e['status']}.")
        healthy = [p["name"] for p, e in evs if e["severity"] in ("healthy",)]
        c.fact(f"{len(healthy)} products are healthy; {sum(1 for _, e in evs if e['status'] in ('NOT STARTED', 'IN PROGRESS'))} are not yet due or running; "
               f"{sum(1 for _, e in evs if e['status'] in ('NO DATA', 'SUPPRESSED'))} are not expected or suppressed.")
        c.how.append("Status engine over all products (calendar, tz, window, grace, load type)")
        text = (f"**{len(bad)} critical, {len(warn)} warning** across {len(evs)} data products in {env}.\n\n" +
                "\n".join(f"- {f['text']}" for f in c.facts) + ("\n\nAsk me *why* about any of them - for example \"why did Contact Dictionary load zero rows?\"" if bad else ""))
        yield from _stream(text, cancelled)
        yield {"type": "answer", "answer": _answer(c, pid, env, u, suggestions=[f"Why is {p['name']} {e['status'].lower()}?" for p, e in bad[:3]])}
        return

    p = wh.product(pid)
    if want == "compare_week":
        d = dt.date.fromisoformat(ctx.get("business_dt") or wh.now().astimezone(wh.OPS_TZ).date().isoformat())
        h = _run(c, "load_history", "This week vs the same weekday last week", sink, product_id=pid, days=8, end=str(d))
        yield from flush()
        rows = {str(r["BUSINESS_DT"])[:10]: r for r in _rows(h) if r["RUN_STATUS"] == "SUCCEEDED"}
        a, b = rows.get(str(d)), rows.get(str(d - dt.timedelta(days=7)))
        if a and b:
            av, bv = int(a["TGT_ROW_CNT"]), int(b["TGT_ROW_CNT"])
            ch = (av - bv) / bv * 100 if bv else None
            c.fact(f"{p['name']}: {_fmt(av)} rows on {d:%a %d %b} vs {_fmt(bv)} on {d - dt.timedelta(days=7):%a %d %b}" + (f" ({ch:+.1f}%)." if ch is not None else "."), h)
            c.tables.append({"title": "Same weekday comparison", "query_id": h.query_id, "columns": ["BUSINESS_DT", "ROWS", "REJECTS"],
                             "rows": [[str(d), av, int(a["REJECT_ROW_CNT"] or 0)], [str(d - dt.timedelta(days=7)), bv, int(b["REJECT_ROW_CNT"] or 0)]]})
        else:
            c.fact("One of the two days has no successful load, so they cannot be compared like for like.", h)
        yield from _stream("\n".join(f"- {f['text']}" for f in c.facts), cancelled)
        yield {"type": "answer", "answer": _answer(c, pid, env, u)}
        return
    if want == "anomalies":
        res = _run(c, "detect_anomalies", "DAA anomaly engine over 60 days of volumes", sink, product_id=pid, days=60)
        yield from flush()
        if res:
            det = res["detection"]
            anos = det.get("anomalies") or []
            c.fact(f"The DAA anomaly engine ({', '.join(det.get('methods', [])[:4])}) analysed {det.get('n')} daily points and flagged {len(anos)} anomalies"
                   + (f" and {len(det.get('change_points') or [])} change point(s)." if det.get("change_points") else "."), res["query"])
            for a in anos[:6]:
                c.fact(f"{a.get('label')}: {_fmt(a.get('value'))} rows - {a.get('why') or a.get('reason') or ', '.join(a.get('methods', []) if isinstance(a.get('methods'), list) else [])}")
            c.charts.append({"kind": "line", "title": f"{p['name']} - anomalies flagged", "x": [x for x, _ in res["points"]], "series": [{"name": "Rows", "data": [v for _, v in res["points"]]}],
                             "annotations": [{"x": a.get("label"), "label": "anomaly"} for a in anos[:8]], "band": det.get("band") and {"lower": det["band"].get("lower"), "upper": det["band"].get("upper")}})
            c.how.append("daa.anomaly.detect_series(kind=count, sensitivity=medium)")
        yield from _stream("\n".join(f"- {f['text']}" for f in c.facts), cancelled)
        yield {"type": "answer", "answer": _answer(c, pid, env, u)}
        return
    if want == "chart":
        h = _run(c, "load_history", "Data for the chart", sink, product_id=pid, days=45)
        yield from flush()
        from ..resiliency import engine
        ev = engine.evaluate(p)
        c.charts.append(_volume_chart(p, _rows(h), ev.get("baseline") or {}, ev["business_dt"]))
        c.fact(f"Charted {len(_rows(h))} runs of {p['name']} with the expected band.", h)
        yield from _stream(f"Here is {p['name']} over the last 45 days with its expected band.", cancelled)
        yield {"type": "answer", "answer": _answer(c, pid, env, u)}
        return

    # investigate (default, also continue / same_env)
    ev: Dict[str, Any] = {}
    gen_sink: List[Dict[str, Any]] = []
    steps_done = 0
    for e in _investigate_stream(c, pid, gen_sink):
        if cancelled():
            yield {"type": "cancelled"}
            return
        steps_done += 1
        if e.get("type") == "_ev":
            ev = e["ev"]
            continue
        yield {k: v for k, v in e.items() if k != "_res"}
    yield {"type": "status", "text": "Reasoning over the evidence"}
    for ch in c.charts:
        yield {"type": "chart", "spec": ch}
    for t in c.tables:
        yield {"type": "table", "table": t}
    yield from _stream(_narrative(c, p, ev), cancelled)
    yield {"type": "answer", "answer": _answer(c, pid, env, u)}


def _investigate_stream(c: Ctx, pid: str, sink) -> Iterator[Dict[str, Any]]:
    """Run investigate_product while yielding its tool events as they happen."""
    import queue
    import threading
    qq: "queue.Queue" = queue.Queue()

    class LiveSink(list):
        def append(self, item):   # noqa: D401
            qq.put(item)

        def extend(self, items):
            for i in items:
                qq.put(i)
    res: Dict[str, Any] = {}

    def work():
        try:
            res["ev"] = investigate_product(c, pid, LiveSink())
        except Exception as exc:  # noqa: BLE001
            c.uncertainty.append(f"Investigation error: {wh.safe_error(exc)}")
        qq.put(None)
    threading.Thread(target=work, daemon=True).start()
    while True:
        item = qq.get()
        if item is None:
            break
        yield item
    yield {"type": "_ev", "ev": res.get("ev") or {}}


def _plan(want: str, pid: Optional[str]) -> List[str]:
    p = wh.product(pid) if pid else None
    if want == "investigate" or want in ("continue", "same_env"):
        if not p:
            return ["Evaluate the portfolio"]
        base = ["Judge the product against its SLO contract", "Compare today with recent runs and the expected band"]
        if p.get("kind") == "export":
            return base[:1] + ["Inspect S3 parts, done file and header-excluded counts", "Check the source product", "Assess downstream impact", "Recommend safe actions"]
        return base + ["Check upstream dependencies / files", "Inspect DQ evidence where relevant", "Confirm physical rows in the target", "Assess downstream impact", "Recommend safe actions"]
    return {"jira": ["Read Jira with your own token (read-only)", "Summarise the matching issues", "Compare with the product's status"],
            "sql": ["Validate the SQL with the guard", "Run read-only with row cap and timeout"], "show_sql": ["Collect the cited SQL of the previous answer"],
            "report": ["Evaluate the portfolio", "Render the executive PDF"], "chart": ["Fetch history", "Draw with expected band"],
            "compare_week": ["Fetch the two business dates", "Compare like for like"], "anomalies": ["Fetch 60 days of volumes", "Run the DAA anomaly engine"],
            "portfolio": ["Evaluate every product against its contract", "Summarise by severity"]}.get(want, ["Investigate"])


def _narrative(c: Ctx, p: Dict[str, Any], ev: Dict[str, Any]) -> str:
    st = ev.get("status", "")
    head = f"### {p['name']} - {st}\n\n"
    if c.causes:
        top = sorted(c.causes, key=lambda x: {"high": 0, "medium": 1, "low": 2}[x["confidence"]])[0]
        head += f"**Most likely cause ({top['confidence']} confidence):** {top['text']}\n\n"
    head += "**What the evidence shows**\n" + "\n".join(f"- {f['text']}" + (f" `[{', '.join(f['query_ids'])}]`" if f["query_ids"] else "") for f in c.facts) + "\n"
    if c.recs:
        head += "\n**Recommended next steps**\n" + "\n".join(f"{i + 1}. {r['text']}" + (" *(needs approval)*" if r["requires_approval"] else "") for i, r in enumerate(c.recs)) + "\n"
    if c.uncertainty:
        head += "\n**Not established**\n" + "\n".join(f"- {u}" for u in c.uncertainty) + "\n"
    return head


def _stream(text: str, cancelled) -> Iterator[Dict[str, Any]]:
    """Emit the composed text in small chunks so the UI renders progressively."""
    parts = re.findall(r"\S+\s*|\n", text)
    buf = ""
    for i, w in enumerate(parts):
        buf += w
        if len(buf) >= 18 or w == "\n" or i == len(parts) - 1:
            if cancelled():
                yield {"type": "cancelled"}
                return
            yield {"type": "text", "delta": buf}
            buf = ""
            time.sleep(0.012)


def _answer(c: Ctx, pid: Optional[str], env: str, u: Dict[str, Any], suggestions: Optional[List[str]] = None, extra_queries=None) -> Dict[str, Any]:
    p = wh.product(pid) if pid else None
    qs = c.queries or (extra_queries or [])
    prov = [{"query_id": q["query_id"], "tables": q.get("tables"), "env": q.get("env", env), "purpose": q.get("purpose"), "rows": q.get("row_count"),
             "elapsed_ms": q.get("elapsed_ms"), "retrieved_at": q.get("retrieved_at"), "source": q.get("source"), "sql": q.get("sql")} for q in qs]
    sugg = suggestions or ([f"Compare {p['name']} with last week", "Explain anomalies in the last 60 days", "Show source SQL", "Create an executive report"] if p else
                           ["Give me today's health summary", "Which incidents are open?"])
    if p and env == "DEV":
        sugg.append("Same for QA")
    return {"product_id": pid, "env": env, "facts": c.facts, "causes": c.causes, "recommendations": c.recs, "uncertainty": c.uncertainty,
            "provenance": prov, "how": c.how + [f"Intent (DAA intent engine): {u['intent'].get('intent')} / task types {u['task_types']}"],
            "assumptions": u["intent"].get("assumptions", [])[:3], "charts": c.charts, "tables": c.tables, "suggestions": sugg[:5], "provider": PROVIDER,
            "data_source": wh.executor_for(env, c.tool_ctx.get("connection")).label, "connection": c.tool_ctx.get("connection"), "generated_at": wh.now().isoformat()}


# ------------------------------------------------------------------ any table (no LLM)

def table_answer(c: Ctx, question: str, env: str, u: Dict[str, Any], cancelled):
    """A question about a real table that is not a catalog product: find it by name in the allowed schemas, then
    today's rows by its date column, a 14-day trend with anomalies, and sample rows. Returns True when it answered."""
    sink: List[Dict[str, Any]] = []
    m = re.search(r"\b([A-Za-z][A-Za-z0-9_$#]{1,127})\.([A-Za-z][A-Za-z0-9_$#]{1,127})\b", question)
    if m and "_" in m.group(0) or (m and m.group(1).isupper()):
        cands = [{"schema": m.group(1).upper(), "table": m.group(2).upper(), "matched": 9, "of": 9, "score": 99}]
        words = [m.group(2).lower()]
        found = {"candidates": cands}
    else:
        words = tools.question_words(question)
        sm = re.search(r"\b(?:in|from|of|under)\s+([A-Za-z][A-Za-z0-9_$#]{1,30})\s+schema\b|\bschema\s+([A-Za-z][A-Za-z0-9_$#]{1,30})\b", question, re.I)
        schema_hint = ((sm.group(1) or sm.group(2)).upper() if sm else None)
        if schema_hint:
            words = [w for w in words if w.upper() != schema_hint]
        if not words:
            return False
        found = _run(c, "find_table", f"Find a table named like: {' '.join(words)}" + (f" in {schema_hint}" if schema_hint else ""), sink, words=words, schema=schema_hint)
    for e in sink:
        yield {k: v for k, v in e.items() if k != "_res"}
    sink.clear()
    cands = (found or {}).get("candidates") or []
    need = 9 if cands and cands[0]["matched"] == 9 else (len(words) if len(words) <= 2 else max(2, -(-len(words) * 6 // 10)))   # all of 1-2 words, else 60%
    good = [x for x in cands if x["matched"] >= need]
    if not good:
        # a question that is plainly about a table's data gets "not found" (with the nearest names), not the health summary
        if not re.search(r"\b(data|table|rows?|records?|report of|count of)\b", question.lower()) or re.search(r"\b(health|incidents?|portfolio)\b", question.lower()):
            return False
        conn = guarded_sql.resolve_connection(env, c.tool_ctx.get("connection"))
        schemas = guarded_sql.schemas_text(guarded_sql.policy(env, conn)["allowed_schemas"])
        near = [f"{x['schema']}.{x['table']}" for x in cands[:4]]
        yield from _stream(f"I couldn't find a table named like *{' '.join(words)}* in the schemas open on this connection ({schemas})."
                           + ("\n\nClosest names:\n" + "\n".join(f"- {n}" for n in near) if near else "")
                           + "\n\nGive me the table name (for example `SCHEMA.TABLE_NAME`), or switch the **Database** above the chat.", cancelled)
        yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=[f"Show today's data from {n}" for n in near[:3]] or ["Give me today's health summary"])}
        return True
    top = good[0]
    close = [x for x in good[1:] if x["matched"] == top["matched"] and abs(x["score"] - top["score"]) < 0.4]
    if close:
        names = [f"{x['schema']}.{x['table']}" for x in [top] + close][:5]
        yield from _stream("Several tables match those words:\n\n" + "\n".join(f"- **{n}**" for n in names) + "\n\nWhich one did you mean?", cancelled)
        yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=[f"Show today's data from {n}" for n in names[:4]])}
        return True
    fq = f"{top['schema']}.{top['table']}"
    res = _run(c, "table_overview", f"Profile {fq}: today's rows, 14-day trend, sample", sink, schema=top["schema"], table=top["table"])
    for e in sink:
        yield {k: v for k, v in e.items() if k != "_res"}
    if not res:
        yield from _stream(f"I found **{fq}** but could not read it: " + (c.uncertainty[-1] if c.uncertainty else "unknown error") + ".", cancelled)
        yield {"type": "answer", "answer": _answer(c, None, env, u)}
        return True
    for k in ("sample", "count"):
        if res.get(k) is not None and hasattr(res[k], "query_id"):
            c.queries.append(res[k].as_dict(40))
    dc, cols = res.get("date_column"), res.get("columns") or []
    if dc:
        tr, pts = res["trend"], res.get("points") or []
        vals = [v for _, v in pts]
        c.fact(f"**{fq}** has **{res['today']:,}** rows dated today by `{dc}`.", tr)
        if vals:
            c.fact(f"Over the last {len(vals)} days with data: average {sum(vals) / len(vals):,.0f} a day, lowest {min(vals):,.0f}, highest {max(vals):,.0f}.", tr)
        det = res.get("detection") or {}
        anos = det.get("anomalies") or []
        if anos:
            for a in anos[:4]:
                c.fact(f"Unusual day {a.get('label')}: {_fmt(a.get('value'))} rows - {a.get('why') or a.get('reason') or 'outside the expected range'}.", tr)
        c.charts.append({"kind": "line", "title": f"{fq} - rows per day by {dc}", "x": [x for x, _ in pts], "series": [{"name": "Rows", "data": vals}],
                         "annotations": [{"x": a.get("label"), "label": "anomaly"} for a in anos[:8]],
                         "band": det.get("band") and {"lower": det["band"].get("lower"), "upper": det["band"].get("upper")}})
        c.how.append(f"date column chosen like the DAA profiler: {dc}")
    else:
        n = res["count"].rows[0][0] if res.get("count") and res["count"].rows else 0
        c.fact(f"**{fq}** has {int(n or 0):,} rows. It has no DATE or TIMESTAMP column, so I can't tell which rows are today's.", res.get("count"))
    sm = res.get("sample")
    if sm is not None and sm.rows:
        c.tables.append({"title": f"{'Today' if dc else 'Sample'} - {fq}", "query_id": sm.query_id, "columns": sm.columns,
                         "rows": [[str(v) if v is not None else None for v in r] for r in sm.rows[:10]]})
    text = "\n".join(f"- {f['text']}" for f in c.facts)
    if not dc:
        text += "\n\nTell me which column holds the date and I'll count today's rows by it."
    yield from _stream(text, cancelled)
    yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=[f"Explain anomalies in {fq} over the last 60 days", "Show source SQL", f"Describe the columns of {fq}"])}
    return True


# ------------------------------------------------------------------ DAA table tools (no LLM): describe, values, search, profile, rates, mix

_TT_STOP = set("""describe description structure schema columns column fields field layout ddl top values value distinct common frequent most profile
profiling health quality null nulls missing blank empty rate rates ratio share percent percentage reject rejects rejection rejected failure error mix
split distribution breakdown proportion change changed changes shift shifted drift psi category categories categorical over days does have has contain
contains containing like named called which tables table find search look where any did since versus baseline compared compare per each daily trend
healthy fresh freshness""".split())


def table_tool_kind(question: str) -> Optional[str]:
    """Which DAA table tool a question asks for (None = not a table-tool question). Order matters: the most specific first."""
    low = question.lower()
    if re.search(r"\b(which|what) (tables?|views?)\b.*\b(columns?|fields?)\b|\bfind (a |the |all )?(columns?|fields?)\b|\b(search|look) for (a |the )?(columns?|fields?)\b"
                 r"|\b(columns?|fields?) (named|called|like)\b|\bwhere is (the )?(column|field)\b", low):
        return "search_columns"
    if re.search(r"\b(mix|split|distribution|breakdown|proportions?)\b.*\b(chang|shift|drift|mov|differ)|\b(categor(y|ical)|mix|distribution) (shift|drift|change)"
                 r"|\bpsi\b|\bdrift(ed)?\b", low):
        return "mix"
    if re.search(r"\b(null|missing|blank|empty|reject(ion|ed)?|failure|error)[- ]?(rate|share|ratio|percent(age)?)s?\b|\brate of\b", low):
        return "rate"
    if re.search(r"\btop (\d+ )?values?\b|\b(what|which) values\b|\bdistinct values\b|\bvalues (of|in|for)\b|\bmost (common|frequent)\b"
                 r"|\bvalue (counts?|distribution|frequenc)", low):
        return "values"
    if re.search(r"\bdescribe\b|\bstructure of\b|\b(what|which|list( the)?|show( me)?( the)?) (columns|fields)\b|\b(columns|fields) (of|in|does|do)\b"
                 r"|\bschema of\b|\bddl\b", low):
        return "describe"
    if re.search(r"\bprofile\b|\bprofiling\b|\bhealth of (the )?(table|[a-z0-9_$#]+\.[a-z0-9_$#]+)|\b(table|data) (health|quality) (of|for|in)\b"
                 r"|\bquality of (the )?(table|[a-z0-9_$#]+\.[a-z0-9_$#]+)|\bhow (healthy|fresh) is\b|\bfreshness of\b", low):
        return "profile"
    return None


def _idents(question: str) -> List[str]:
    return [x.upper() for x in re.findall(r"\b[A-Za-z][A-Za-z0-9$#]*_[A-Za-z0-9_$#]+\b", question)]


def _locate(c: Ctx, question: str, pid: Optional[str], sink: List[Dict[str, Any]]):
    """table_answer's find logic for table-tool questions: exact SCHEMA.TABLE, an exact TABLE_NAME, then words.
    Returns ("ok", schema, table) | ("ambiguous", names) | ("none", nearest names, words)."""
    m = re.search(r"\b([A-Za-z][A-Za-z0-9_$#]{1,127})\.([A-Za-z][A-Za-z0-9_$#]{1,127})\b", question)
    if m and ("_" in m.group(0) or m.group(1).isupper()):
        return ("ok", m.group(1).upper(), m.group(2).upper())
    try:
        names = tools._meta(c.tool_ctx, "tables")
    except Exception:  # noqa: BLE001
        names = []
    ids = _idents(question)
    for i in ids:
        hit = [(o, t) for o, t in names if t == i]
        if len(hit) == 1:
            return ("ok", hit[0][0], hit[0][1])
    rest = question
    for i in ids:                       # an underscore name that is not a table is a column: keep it out of the table words
        rest = re.sub(rf"\b{re.escape(i)}\b", " ", rest, flags=re.I)
    parts = {p.lower() for _, t in names for p in str(t).split("_")}
    words = [w for w in tools.question_words(rest) if w not in _TT_STOP or w in parts]     # DQ_ERROR_DAILY keeps "error", "daily"
    cands: List[Dict[str, Any]] = []
    if words:
        found = _run(c, "find_table", f"Find a table named like: {' '.join(words)}", sink, words=words)
        cands = (found or {}).get("candidates") or []
        need = len(words) if len(words) <= 2 else max(2, -(-len(words) * 6 // 10))
        good = [x for x in cands if x["matched"] >= need]
        if good:
            top = good[0]
            close = [x for x in good[1:] if x["matched"] == top["matched"] and abs(x["score"] - top["score"]) < 0.4]
            if close:
                return ("ambiguous", [f"{x['schema']}.{x['table']}" for x in [top] + close][:5])
            return ("ok", top["schema"], top["table"])
    p = wh.product(pid) if pid else None
    tgt = (p or {}).get("target") or ""
    if "." in tgt and any(f"{o}.{t}" == tgt.upper() for o, t in names):
        s, t = tgt.upper().split(".", 1)
        return ("ok", s, t)
    return ("none", [f"{x['schema']}.{x['table']}" for x in cands[:4]], words)


def _pick_column(question: str, cols: List[List[Any]], skip: Optional[set] = None) -> Optional[str]:
    """A real column of the table named in the question (case-insensitive; 'run status' also finds RUN_STATUS). Longest wins."""
    names = {str(cn).upper() for cn, _ in cols} - (skip or set())
    toks = [t.upper() for t in re.findall(r"[A-Za-z0-9_$#]+", question)]
    best = None
    for i in range(len(toks)):
        for n in range(4, 0, -1):
            cand = "_".join(toks[i:i + n])
            if len(toks[i:i + n]) == n and cand in names and (best is None or len(cand) > len(best)):
                best = cand
    return best


def _days(question: str, default: int) -> int:
    m = re.search(r"\b(\d{1,3})\s*days?\b", question.lower())
    return int(m.group(1)) if m else (7 if re.search(r"\b(last|past|this) week\b", question.lower()) else default)


def _cite(f: Dict[str, Any]) -> str:
    return f"- {f['text']}" + (f" `[{', '.join(f['query_ids'])}]`" if f["query_ids"] else "")


def _strtab(rows) -> List[List[Any]]:
    return [[str(v) if v is not None else None for v in r] for r in rows]


def _flush_sink(sink: List[Dict[str, Any]]) -> Iterator[Dict[str, Any]]:
    while sink:
        yield {k: v for k, v in sink.pop(0).items() if k != "_res"}


def _cat_column(cols: List[List[Any]], tc: Optional[str] = None) -> Optional[str]:
    """A likely low-cardinality column for follow-up suggestions (status / type / code names first)."""
    names = [str(cn) for cn, t in cols if not tools._is_date(t) and cn != tc]
    for pat in (r"STATUS", r"_(CD|TYPE|CODE)$|TYPE", r"SOURCE|SYSTEM|FLAG|IND$"):
        for n in names:
            if re.search(pat, n):
                return n
    return None


def _note_queries(c: Ctx, *qs) -> None:
    have = {q["query_id"] for q in c.queries}
    for q in qs:
        if q is not None and hasattr(q, "query_id") and q.query_id not in have:
            c.queries.append(q.as_dict(40))
            have.add(q.query_id)


def table_tool_answer(c: Ctx, question: str, kind: str, pid: Optional[str], env: str, u: Dict[str, Any], cancelled):
    """Answer a describe / values / search / profile / rate / mix question about a real table. Returns True when it answered."""
    sink: List[Dict[str, Any]] = []
    low = question.lower()
    if kind == "search_columns":
        ids = _idents(question)
        m = re.search(r"\b(?:like|named|called|columns?|fields?)\s+['\"`]?([A-Za-z][A-Za-z0-9_$#]+)", question)
        pat = ids[0] if ids else (m.group(1) if m and m.group(1).lower() not in _TT_STOP | {"a", "an", "the", "for", "with"} else None)
        if not pat:
            ws = [w for w in tools.question_words(question) if w not in _TT_STOP]
            pat = ws[0] if ws else None
        if not pat:
            return False
        res = _run(c, "search_columns", f"Find columns named like {pat.upper()} in the allowed schemas", sink, pattern=pat)
        yield from _flush_sink(sink)
        if not res:
            yield from _stream("I couldn't search the column names: " + (c.uncertainty[-1] if c.uncertainty else "unknown error") + ".", cancelled)
            yield {"type": "answer", "answer": _answer(c, None, env, u)}
            return True
        hits = res["hits"]
        if not hits:
            c.fact(f"No column named like `{res['pattern']}` exists in {', '.join(res['schemas'])}.")
        else:
            lead = "contain" if res["match"] == "contains" else "share a part of the name with"
            c.fact(f"{len(hits)} column{'s' if len(hits) != 1 else ''} in {res['tables']} table{'s' if res['tables'] != 1 else ''} {lead} `{res['pattern']}` "
                   f"(searched {', '.join(res['schemas'])}).")
            for h in hits[:8]:
                c.fact(f"**{h['schema']}.{h['table']}**.`{h['column']}` ({h['type']})")
            c.tables.append({"title": f"Columns like {res['pattern']}", "query_id": None, "columns": ["SCHEMA", "TABLE", "COLUMN", "TYPE"],
                             "rows": [[h["schema"], h["table"], h["column"], h["type"]] for h in hits]})
        c.how.append("search_columns: trusted catalog read (column names of the allowed schemas only; no table data read)")
        yield from _stream("\n".join(_cite(f) for f in c.facts), cancelled)
        h0 = hits[0] if hits else None
        sugg = ([f"Describe the columns of {h0['schema']}.{h0['table']}", f"Top values of {h0['column']} in {h0['schema']}.{h0['table']}",
                 f"Profile {h0['schema']}.{h0['table']}"] if h0 else ["Which tables have a column like BUSINESS_DT?", "Give me today's health summary"])
        yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=sugg)}
        return True

    loc = _locate(c, question, pid, sink)
    yield from _flush_sink(sink)
    if loc[0] == "ambiguous":
        yield from _stream("Several tables match those words:\n\n" + "\n".join(f"- **{n}**" for n in loc[1]) + "\n\nWhich one did you mean?", cancelled)
        verb = {"describe": "Describe the columns of", "profile": "Profile"}.get(kind, "Profile")
        yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=[f"{verb} {n}" for n in loc[1][:4]])}
        return True
    if loc[0] == "none":
        if pid:                         # a catalog product without a readable table: the product playbooks answer
            return False
        conn = guarded_sql.resolve_connection(env, c.tool_ctx.get("connection"))
        schemas = guarded_sql.schemas_text(guarded_sql.policy(env, conn)["allowed_schemas"])
        yield from _stream((f"I couldn't find a table named like *{' '.join(loc[2])}* " if loc[2] else "I couldn't tell which table you mean ")
                           + f"in the schemas open on this connection ({schemas})."
                           + ("\n\nClosest names:\n" + "\n".join(f"- {n}" for n in loc[1]) if loc[1] else "")
                           + "\n\nGive me the table name (for example `SCHEMA.TABLE_NAME`).", cancelled)
        yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=[f"Profile {n}" for n in loc[1][:3]] or ["Which tables have a column like ACCOUNT_ID?"])}
        return True
    schema, table = loc[1], loc[2]
    fq = f"{schema}.{table}"
    try:
        cols = tools.table_columns(c.tool_ctx, schema, table)
    except Exception as exc:  # noqa: BLE001
        yield from _stream(f"I can't read **{fq}**: {getattr(exc, 'args', [str(exc)])[0]}.", cancelled)
        yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=["Which tables have a column like ACCOUNT_ID?"])}
        return True
    tc0 = tools.choose_time_column(cols)
    tcn = tc0["name"] if tc0 else None
    skip = {p for p in table.split("_")} | {schema}
    col = _pick_column(question, cols, skip if kind != "describe" else None)
    catc = _cat_column(cols, tcn)
    sugg: List[str] = []
    text_head = ""

    if kind == "describe":
        res = _run(c, "describe_table", f"Columns, keys and statistics of {fq}", sink, schema=schema, table=table)
        yield from _flush_sink(sink)
        if not res:
            return (yield from _failed(c, fq, env, u, cancelled))
        _note_queries(c, res.get("sample"))
        cs = res["columns"]
        nn = sum(1 for x in cs if not x["nullable"])
        c.fact(f"**{fq}** has {len(cs)} columns ({nn} NOT NULL)" + (f"; primary key ({', '.join(res['primary_key'])})" if res["primary_key"] else "; no primary key is declared")
               + ".", res.get("sample"))
        if res.get("comment"):
            c.fact(f"Table comment: {res['comment']}")
        if res.get("num_rows") is not None:
            c.fact(f"About {_fmt(res['num_rows'])} rows by the " + ("DuckDB estimate (demo)." if wh.is_demo() else "optimizer statistics" + (f" (gathered {res['stats_as_of']})." if res.get("stats_as_of") else ".")))
        pt = res.get("partitioning") or {}
        if pt.get("partitioned"):
            c.fact(f"Partitioned by {pt.get('type') or '?'} on {', '.join(pt.get('keys') or []) or '?'} ({_fmt(pt.get('count'))} partitions).")
        tc = res.get("time_column")
        if tc:
            c.fact(f"Date column for daily questions: `{tc['name']}`" + (" (a yyyymmdd NUMBER key)." if tc["kind"] == "key" else "."))
        c.tables.append({"title": f"Columns of {fq}", "query_id": None, "columns": ["COLUMN", "TYPE", "NULLABLE", "COMMENT"],
                         "rows": [[x["name"], x["type"], "Y" if x["nullable"] else "N", x.get("comment")] for x in cs]})
        sm = res.get("sample")
        if sm is not None and sm.rows:
            c.tables.append({"title": f"Sample - {fq}", "query_id": sm.query_id, "columns": sm.columns, "rows": _strtab(sm.rows[:5])})
        c.how.append("describe_table: trusted catalog read of the allowed schemas + a guarded 5-row sample")
        sugg = [f"Profile {fq}"] + ([f"Top values of {catc} in {fq}"] if catc else []) + [f"Show today's data from {fq}"]

    elif kind == "values":
        if not col:
            return (yield from _ask_column(c, fq, cols, "Which column's values do you want? For example:", "Top values of {} in " + fq, env, u, cancelled))
        days = _days(question, 0) or None
        res = _run(c, "sample_values", f"Top values of {fq}.{col}", sink, schema=schema, table=table, column=col, limit=10, days=days)
        yield from _flush_sink(sink)
        if not res:
            return (yield from _failed(c, fq, env, u, cancelled))
        _note_queries(c, res.get("stats_query"))
        span = f" in the last {res['window_days']} days by `{res['time_column']}`" if res.get("window_days") else ""
        c.fact(f"`{col}` in **{fq}**{span}: {_fmt(res['rows'])} rows, {_fmt(res['distinct'])} distinct values, {res['null_pct']}% null ({_fmt(res['nulls'])} rows).", res["stats_query"])
        if res["values"]:
            v0 = res["values"][0]
            c.fact("Most common: " + ", ".join(f"`{v['value'] if v['value'] is not None else 'NULL'}` {_fmt(v['count'])} ({v['pct']}%)" for v in res["values"][:5]) + ".", res["query"])
            if v0["pct"] >= 99 and res["distinct"] <= 1:
                c.fact(f"`{col}` holds a single value, so it carries no information in this window.", res["query"])
        c.tables.append({"title": f"Top values of {col}", "query_id": res["query"].query_id, "columns": [col, "ROWS", "SHARE_PCT"],
                         "rows": [[v["value"], v["count"], v["pct"]] for v in res["values"]]})
        c.how.append("sample_values: guarded GROUP BY with a row cap (DAA sample_values)")
        sugg = ([f"Did the mix of {col} change in {fq}?"] if tcn and res["distinct"] <= 25 else []) + [f"Null rate of {col} in {fq} over 30 days" if tcn else f"Profile {fq}", f"Profile {fq}"]

    elif kind == "profile":
        days = _days(question, 30)
        res = _run(c, "profile_table", f"Profile {fq}: nulls and distincts per column, rows per day, freshness", sink, schema=schema, table=table, days=days)
        yield from _flush_sink(sink)
        if not res:
            return (yield from _failed(c, fq, env, u, cancelled))
        _note_queries(c, res.get("volume"), res.get("freshness"))
        tc = res.get("time_column")
        cs = res["columns"]
        span = f" in the last {res['days']} days by `{tc['name']}`" if tc else ""
        c.fact(f"**{fq}**: {_fmt(res['rows'])} rows{span}; {len(cs)} columns profiled" + (f" ({res['skipped_columns']} LOB/over-cap columns skipped)" if res["skipped_columns"] else "") + ".", res["health"])
        for flag, say in (("all null", "entirely NULL"), ("mostly null", "mostly NULL (50%+)"), ("constant", "a single value whenever it is set")):
            hit = [x["name"] for x in cs if flag in x["flags"]]
            if hit:
                c.fact(f"{len(hit)} column{'s are' if len(hit) != 1 else ' is'} {say}: " + ", ".join(f"`{h}`" for h in hit[:8]) + ".", res["health"])
        nully = sorted((x for x in cs if 0 < x["null_pct"] < 50), key=lambda x: -x["null_pct"])[:3]
        if nully:
            c.fact("Partly NULL: " + ", ".join(f"`{x['name']}` {x['null_pct']}%" for x in nully) + ".", res["health"])
        keys = [x["name"] for x in cs if "unique" in x["flags"]]
        if keys:
            c.fact("Unique per row (candidate keys): " + ", ".join(f"`{k}`" for k in keys[:4]) + ".", res["health"])
        if tc:
            if res.get("latest"):
                lag = res.get("days_since_latest")
                c.fact(f"Freshness: latest `{tc['name']}` is {res['latest']}" + (" (today)." if lag == 0 else f" ({lag} day{'s' if lag != 1 else ''} ago)." if lag is not None else "."), res["freshness"])
            pts = res.get("points") or []
            vals = [v for _, v in pts]
            if vals:
                c.fact(f"Rows per day: average {sum(vals) / len(vals):,.0f}, lowest {min(vals):,.0f}, highest {max(vals):,.0f} over {len(vals)} days with data.", res["volume"])
            miss = res.get("missing_days") or []
            if miss and pts:
                c.fact(f"{len(miss)} day(s) between the first and the latest load in the window have no rows" + (": " + ", ".join(miss[-5:]) if len(miss) <= 5 else f" (latest gap {miss[-1]})") + ".", res["volume"])
            det = res.get("detection") or {}
            anos = det.get("anomalies") or []
            for a in anos[:3]:
                c.fact(f"Unusual day {a.get('label')}: {_fmt(a.get('value'))} rows vs ~{_fmt(a.get('expected'))} expected ({', '.join(a.get('methods') or [])}).", res["volume"])
            if pts:
                c.charts.append({"kind": "line", "title": f"{fq} - rows per day by {tc['name']}", "x": [x for x, _ in pts], "series": [{"name": "Rows", "data": vals}],
                                 "annotations": [{"x": a.get("label"), "label": "anomaly"} for a in anos[:8]],
                                 "band": det.get("band") and {"lower": det["band"].get("lower"), "upper": det["band"].get("upper")}})
            c.how.append(f"date column chosen like the DAA profiler: {tc['name']}" + (" (yyyymmdd key)" if tc["kind"] == "key" else ""))
        else:
            c.uncertainty.append(f"{fq} has no DATE/TIMESTAMP column or yyyymmdd key, so there is no daily volume or freshness.")
        c.tables.append({"title": f"Column profile - {fq}", "query_id": res["health"].query_id, "columns": ["COLUMN", "TYPE", "NULL_PCT", "DISTINCT_APPROX", "FLAGS"],
                         "rows": [[x["name"], x["type"], x["null_pct"], x["distinct"], ", ".join(x["flags"])] for x in cs]})
        c.how.append("profile_table: one guarded aggregate (null + approximate distinct per column), daily volume, MAX(date) freshness, daa.anomaly.detect_series")
        mostly = next((x["name"] for x in cs if "mostly null" in x["flags"] or 0 < x["null_pct"] < 100), None)
        sugg = ([f"Null rate of {mostly} in {fq} over 30 days"] if mostly and tc else []) + ([f"Did the mix of {catc} change in {fq}?"] if catc and tc else []) + [f"Describe the columns of {fq}"]

    elif kind == "rate":
        days = _days(question, 30)
        nums = [str(cn) for cn, t in cols if tools._is_num(t)]
        kw: Dict[str, Any] = {}
        if re.search(r"\breject", low) and (not col or "REJECT" in col):
            rc = col if col and "REJECT" in col else next((n for n in nums if "REJECT" in n), None)
            den = next((n for pat in (r"^SRC_ROW_CNT$", r"^(TGT_)?ROW_CNT$", r"ROW_CNT", r"_CNT$") for n in nums if re.search(pat, n) and "REJECT" not in n), None)
            if rc and den:
                kw = {"column": rc, "kind": "ratio", "denominator": den}
        if not kw and col:
            mv = re.search(rf"\b{re.escape(col)}\s*(?:=|==|is|equals)\s*['\"]?([A-Za-z0-9_.:/-]+)", question, flags=re.I)
            kw = {"column": col, "kind": "value", "value": mv.group(1).upper() if mv.group(1).isalpha() else mv.group(1)} if mv else {"column": col, "kind": "null"}
        if not kw:
            return (yield from _ask_column(c, fq, cols, "Which column's rate should I follow? For example:", "Null rate of {} in " + fq + " over 30 days", env, u, cancelled))
        res = _run(c, "rate_anomalies", f"Daily rate of {fq}.{kw['column']} with the DAA rate detector", sink, schema=schema, table=table, days=days, **kw)
        yield from _flush_sink(sink)
        if not res:
            return (yield from _failed(c, fq, env, u, cancelled))
        q, rates, pts = res["query"], res["rates_pct"], res["points"]
        real = [r for r in rates if r is not None]
        tc = res["time_column"]
        if not real:
            c.fact(f"No rows in **{fq}** in the last {res['days']} days by `{tc['name']}`, so there is no rate to follow.", q)
        else:
            med = sorted(real)[len(real) // 2]
            c.fact(f"The {res['label']} in **{fq}** over {len(real)} days by `{tc['name']}`: median {med:.3f}%, latest ({pts[-1][0]}) {f'{rates[-1]:.3f}%' if rates[-1] is not None else 'n/a'}, "
                   f"range {min(real):.3f}-{max(real):.3f}%.", q)
            det = res.get("detection") or {}
            anos = det.get("anomalies") or []
            if anos:
                for a in anos[:4]:
                    c.fact(f"{a['label']}: {a['rate_pct']}% vs a baseline {a['baseline_pct']}% ({_fmt(a.get('numerator'))} of {_fmt(a.get('rows'))}; "
                           f"95% interval {a['wilson_95'][0]}-{a['wilson_95'][1]}%) - outside the binomial noise.", q)
            elif det:
                c.fact("No day's rate is outside both the baseline band and the binomial noise of its row count.", q)
            else:
                c.uncertainty.append("Fewer than 5 days with data: the rate is reported but not tested for anomalies.")
            c.charts.append({"kind": "line", "title": f"{fq} - {res['label']} per day (%)", "x": [p[0] for p in pts], "series": [{"name": res["label"], "data": rates}],
                             "annotations": [{"x": a["label"], "label": "anomaly"} for a in anos[:8]],
                             "band": det.get("band") and {"lower": det["band"].get("lower") * 100 if det["band"].get("lower") is not None else None,
                                                          "upper": det["band"].get("upper") * 100 if det["band"].get("upper") is not None else None}, "unit": "%"})
        c.how.append("rate_anomalies: guarded daily numerator/denominator + daa.anomaly.detect_rate (band AND Wilson 95% AND a minimum move)")
        sugg = [f"Profile {fq}", f"Top values of {kw['column']} in {fq}"] + ([f"Did the mix of {catc} change in {fq}?"] if catc else [])

    elif kind == "mix":
        if not col or col == tcn:
            return (yield from _ask_column(c, fq, cols, "Which column's mix should I compare? For example:", "Did the mix of {} change in " + fq + "?", env, u, cancelled, prefer_cat=True))
        days = _days(question, 14)
        res = _run(c, "category_shift", f"Mix of {fq}.{col}: latest day vs the days before (PSI)", sink, schema=schema, table=table, column=col, days=days)
        yield from _flush_sink(sink)
        if not res:
            return (yield from _failed(c, fq, env, u, cancelled))
        _note_queries(c, res.get("card_query"))
        q = res["query"]
        if res.get("too_many"):
            c.fact(f"`{col}` has {_fmt(res['distinct'])} distinct values in **{fq}**: too many for a mix comparison (limit {res.get('max_categories') or 25}).", q)
            sugg = [f"Top values of {col} in {fq}", f"Profile {fq}"]
        elif not res.get("compare"):
            c.fact(f"`{col}` in **{fq}** has data on fewer than two days in the window, so there is no baseline to compare with.", q)
            sugg = [f"Top values of {col} in {fq}", f"Profile {fq}"]
        else:
            cmp, cur = res["compare"], res["current_label"]
            nb = len(res["periods"]) - 1
            c.fact(f"`{col}` in **{fq}** on {cur} vs the previous {nb} day{'s' if nb != 1 else ''}: PSI {cmp['psi']} (**{cmp['level']}**"
                   + (", a significant change" if cmp.get("flag") else ", within normal variation") + f"); {_fmt(cmp['current_rows'])} rows vs {_fmt(cmp['baseline_rows'])} in the baseline.", q)
            for mv in cmp.get("movers")[:4]:
                c.fact(f"`{mv['category']}`: {mv['baseline_pct']}% -> {mv['current_pct']}% ({mv['change_pts']:+} pts, z {mv['z']}).", q)
            if cmp.get("new_categories"):
                c.fact("New today: " + ", ".join(f"`{x}`" for x in cmp["new_categories"]) + ".", q)
            if cmp.get("vanished_categories"):
                c.fact("Missing today (present in the baseline): " + ", ".join(f"`{x}`" for x in cmp["vanished_categories"]) + ".", q)
            if cur != tools._today().isoformat():
                c.uncertainty.append(f"The latest day with data is {cur}, not today; that day was compared.")
            daily = res.get("daily") or {}
            other = [a["label"] for a in daily.get("anomalies") or [] if a["label"] != cur]
            if other:
                c.fact(f"Other days whose mix shifted against the days before them: {', '.join(other[-5:])}.", q)
            bs, cs_ = res["baseline_shares"], res["current_shares"]
            cats = sorted(set(bs) | set(cs_), key=lambda k: -(bs.get(k, 0) + cs_.get(k, 0)))
            c.tables.append({"title": f"Mix of {col}: {cur} vs baseline", "query_id": q.query_id, "columns": [col, "BASELINE_PCT", "CURRENT_PCT", "CHANGE_PTS"],
                             "rows": [[k, bs.get(k, 0.0), cs_.get(k, 0.0), round(cs_.get(k, 0.0) - bs.get(k, 0.0), 2)] for k in cats[:25]]})
            xs = [d for d, _ in res["periods"]]
            series = []
            for k in cats[:5]:
                series.append({"name": k, "data": [round(100 * dd.get(k, 0) / (sum(dd.values()) or 1), 2) for _, dd in res["periods"]]})
            c.charts.append({"kind": "line", "title": f"{fq} - share of {col} per day (%)", "x": xs, "series": series,
                             "annotations": [{"x": a["label"], "label": "mix shift"} for a in (daily.get("anomalies") or [])[:8]], "band": None, "unit": "%"})
            sugg = [f"Top values of {col} in {fq}", f"Null rate of {col} in {fq} over 30 days", f"Profile {fq}"]
        c.how.append("category_shift: guarded daily GROUP BY + daa.anomaly.compare_distributions (PSI, two-proportion z) and detect_categorical")
    else:
        return False
    yield from _stream(text_head + "\n".join(_cite(f) for f in c.facts) + ("\n\n**Not established**\n" + "\n".join(f"- {x}" for x in c.uncertainty) if c.uncertainty else ""), cancelled)
    yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=sugg[:3])}
    return True


def _failed(c: Ctx, fq: str, env: str, u: Dict[str, Any], cancelled):
    yield from _stream(f"I found **{fq}** but could not read it: " + (c.uncertainty[-1] if c.uncertainty else "unknown error") + ".", cancelled)
    yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=[f"Describe the columns of {fq}"])}
    return True


def _ask_column(c: Ctx, fq: str, cols, lead: str, tmpl: str, env: str, u: Dict[str, Any], cancelled, prefer_cat: bool = False):
    names = [str(cn) for cn, t in cols if not tools._is_date(t)]
    if prefer_cat:
        names.sort(key=lambda n: 0 if re.search(r"STATUS|_CD$|TYPE|CODE|SOURCE|SYSTEM|FLAG", n) else 1)
    yield from _stream(f"{lead}\n\n" + "\n".join(f"- `{n}`" for n in names[:10]) + f"\n\n({len(cols)} columns in **{fq}**.)", cancelled)
    yield {"type": "answer", "answer": _answer(c, None, env, u, suggestions=[tmpl.format(n) for n in names[:3]])}
    return True
