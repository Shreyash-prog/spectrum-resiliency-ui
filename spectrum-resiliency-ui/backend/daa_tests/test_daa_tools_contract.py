"""Contract of the DAA MCP tools the analysis agent calls to build documents and answer with files: a table-driven test over block aliases, op batches,
feedback, auto-cited queries, duplicate cards, hand-written visuals, and every tool name the prompts and tool descriptions mention.

Why it exists: on the real server the agent sent a diagram block with `mermaid` (not `code`) and the whole update_document batch failed with 'diagram code (Mermaid) is
empty'; document_feedback answered with nothing useful; build_document warned 'no queries are cited' although queries ran; the same PDF showed as two cards.
"""
import asyncio
import json
import re
from pathlib import Path

import pytest

from daa import queries, report
from daa.docs import spec as dspec
from test_mcp_tools import server, call  # noqa: F401  (the stubbed MCP server fixture used by the other tool tests)


def _plan(server, sections='["Summary", "Evidence", "Lineage", "Method"]'):
    return call(server, "plan_report", title="RCA", sections=sections)["report_id"]


# --------------------------------------------------------------------------- #
# 1. blocks: the aliases a model plausibly sends are normalised, errors say what was expected
# --------------------------------------------------------------------------- #

GOOD_BLOCKS = [
    ("diagram via mermaid", {"type": "diagram", "mermaid": "flowchart LR\nA-->B"}, "diagram"),
    ("diagram via source", {"type": "diagram", "source": "flowchart LR\nA-->B"}, "diagram"),
    ("diagram fenced", {"type": "diagram", "code": "```mermaid\nflowchart LR\nA-->B\n```"}, "diagram"),
    ("diagram type alias mermaid", {"type": "mermaid", "code": "flowchart LR\nA-->B"}, "diagram"),
    ("diagram no type", {"mermaid": "flowchart LR\nA-->B"}, "diagram"),
    ("code via sql", {"type": "code", "sql": "SELECT 1 FROM dual"}, "code"),
    ("code type sql", {"type": "sql", "code": "SELECT 1 FROM dual"}, "code"),
    ("code via source", {"type": "code", "source": "SELECT 1"}, "code"),
    ("markdown via content", {"type": "markdown", "content": "Hello **world**"}, "markdown"),
    ("markdown type text", {"type": "text", "text": "Hello"}, "markdown"),
    ("markdown no type", {"markdown": "Hello"}, "markdown"),
    ("table rows as objects", {"type": "table", "caption": "t", "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]}, "table"),
    ("table data object", {"type": "table", "caption": "t", "data": {"columns": ["a"], "rows": [[1]]}}, "table"),
    ("table as json string", '{"type": "table", "columns": ["a"], "rows": [[1], [2]]}', "table"),
    ("kpis via metrics", {"type": "kpis", "metrics": [{"label": "Rows", "value": "5"}]}, "kpis"),
    ("chart via config", {"type": "chart", "config": {"type": "bar", "title": "T", "labels": ["a", "b"], "series": [{"name": "n", "values": [1, 2]}]}}, "chart"),
    ("chart spec as string", {"type": "chart", "spec": json.dumps({"type": "line", "title": "T", "labels": ["a"], "series": [{"name": "n", "values": [1]}]})}, "chart"),
]


@pytest.mark.parametrize("name,block,kind", GOOD_BLOCKS, ids=[g[0] for g in GOOD_BLOCKS])
def test_block_aliases_are_accepted(server, name, block, kind):
    rid = _plan(server)
    r = call(server, "update_document", report_id=rid, ops=json.dumps([{"op": "add_block", "section": "s2", "block": block}]))
    assert not r.get("error"), (name, r)
    assert not r.get("failed"), (name, r)
    secs = {s["id"]: s for s in r["sections"]}
    assert secs["s2"]["blocks"] == 1


BAD_BLOCKS = [
    ("diagram empty", {"type": "diagram"}, "mermaid"),
    ("code empty", {"type": "code"}, "code"),
    ("markdown empty", {"type": "markdown"}, "text"),
    ("table nothing", {"type": "table"}, "columns"),
    ("kpis nothing", {"type": "kpis"}, "items"),
    ("chart nothing", {"type": "chart"}, "spec"),
    ("unknown type", {"type": "hologram", "text": "x"}, "block type must be one of"),
]


@pytest.mark.parametrize("name,block,needle", BAD_BLOCKS, ids=[b[0] for b in BAD_BLOCKS])
def test_bad_blocks_get_an_actionable_error(server, name, block, needle):
    rid = _plan(server)
    r = call(server, "update_document", report_id=rid, ops=json.dumps([{"op": "add_block", "section": "s2", "block": block}]))
    msg = r.get("error") or ""
    assert needle in msg and "Example" in msg or needle in msg, (name, r)
    assert msg.strip()


# --------------------------------------------------------------------------- #
# 2. op batches: a bad op does not discard the good ones; op-name aliases work
# --------------------------------------------------------------------------- #

def test_batch_applies_the_good_ops_and_reports_the_bad_one(server):
    rid = _plan(server)
    ops = [
        {"op": "write_section", "section": "s1", "markdown": "The surcharge stopped in **September**."},
        {"op": "add_block", "section": "s3", "block": {"type": "diagram"}},                                         # bad: nothing to draw
        {"op": "add_block", "section": "s3", "block": {"type": "diagram", "mermaid": "flowchart LR\nA-->B"}},       # good
        {"op": "teleport", "section": "s1"},                                                                        # unknown op
        {"op": "add_code", "section": "s4", "code": "SELECT 1 FROM dual"},                                         # op alias
    ]
    r = call(server, "update_document", report_id=rid, ops=json.dumps(ops))
    assert not r.get("error"), r
    assert len(r["applied"]) == 3 and len(r["failed"]) == 2, r
    assert "op 2" in r["failed"][0] and "op 4" in r["failed"][1]
    by = {s["id"]: s["blocks"] for s in r["sections"]}
    assert by["s1"] >= 1 and by["s3"] == 1 and by["s4"] == 1
    assert "NOT applied" in r["message"]


def test_batch_where_everything_fails_is_an_error_naming_every_op(server):
    rid = _plan(server)
    r = call(server, "update_document", report_id=rid, ops=json.dumps([{"op": "add_block", "section": "s1", "block": {"type": "diagram"}}, {"op": "teleport"}]))
    assert "no operation could be applied" in r["error"] and "op 1" in r["error"] and "op 2" in r["error"]


def test_ops_as_a_single_object_and_as_a_string(server):
    rid = _plan(server)
    one = {"op": "write_section", "section": "s1", "markdown": "text"}
    assert not call(server, "update_document", report_id=rid, ops=json.dumps(one)).get("error")
    assert call(server, "update_document", report_id=rid, ops="not json")["error"].startswith("ops is not valid JSON")


# --------------------------------------------------------------------------- #
# 3. document_feedback is never empty
# --------------------------------------------------------------------------- #

def test_document_feedback_with_nothing_to_map_returns_concrete_next_steps(server):
    rid = _plan(server)
    r = call(server, "document_feedback", report_id=rid, text="give me the detailed pdf document")
    assert not r.get("error"), r
    assert r["suggestions"] and any("build_document" in x for x in r["suggestions"])
    assert any("write_section" in x or "add_chart" in x or "add_table" in x for x in r["suggestions"])
    assert "handoff" in r and r["message"].strip()


# --------------------------------------------------------------------------- #
# 4. queries that ran in the conversation are cited automatically
# --------------------------------------------------------------------------- #

def test_build_cites_the_conversations_queries_when_none_are_cited(server, monkeypatch):
    monkeypatch.setattr(queries, "list_ok_ids", lambda u, c, limit=40: [64, 65, 66, 67])
    rid = _plan(server, '["Summary"]')
    assert call(server, "write_section", report_id=rid, section="s1", markdown="Findings from the queries.")["ok"]
    b = call(server, "build_report", report_id=rid, formats="html", file_name="rca")
    assert b["ok"], b
    assert b["queries_in_appendix"] == 4
    assert not any("No queries are cited" in w for w in b["warnings"]), b["warnings"]


def test_explicit_citations_win_over_auto_cite(server, monkeypatch):
    monkeypatch.setattr(queries, "list_ok_ids", lambda u, c, limit=40: [64, 65, 66, 67])
    rid = _plan(server, '["Summary"]')
    call(server, "write_section", report_id=rid, section="s1", markdown="Findings.")
    assert call(server, "cite", report_id=rid, query_ids="[65]")["ok"]
    b = call(server, "build_report", report_id=rid, formats="html", file_name="rca2")
    assert b["queries_in_appendix"] == 1


def test_a_sql_code_block_counts_as_citing(server, monkeypatch):
    monkeypatch.setattr(queries, "list_ok_ids", lambda u, c, limit=40: [])
    rid = _plan(server, '["Summary", "Method"]')
    call(server, "write_section", report_id=rid, section="s1", markdown="Findings.")
    call(server, "add_code", report_id=rid, section="s2", code="SELECT * FROM edw.customer_product_fact WHERE customer_key = 1", caption="Key query")
    b = call(server, "build_report", report_id=rid, formats="html", file_name="rca3")
    assert not any("No queries are cited" in w for w in b["warnings"]), b["warnings"]


# --------------------------------------------------------------------------- #
# 5. hand-written visual: escaped appendix, honest about being hand-written
# --------------------------------------------------------------------------- #

def test_render_html_visual_is_marked_hand_written_and_cites_queries_escaped(server, monkeypatch):
    monkeypatch.setattr(queries, "list_ok_ids", lambda u, c, limit=20: [64])
    monkeypatch.setattr(queries, "load_result", lambda u, c, q: {"query_id": q, "sql": "SELECT '<script>alert(1)</script>' FROM dual", "purpose": "p<b>", "row_count": 1, "elapsed_ms": 2})
    r = call(server, "render_html_visual", html="<html><body><h1>Hi</h1></body></html>", title="T")
    assert r["ok"] and r["hand_written"] is True and "quality check" in r["note"]
    page = Path(server._stored[r["file"]["file_id"]]["storage_path"]).read_text(encoding="utf-8")
    assert "Queries used" in page and "<script>alert(1)</script>" not in page and "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert call(server, "render_html_visual", html="  ")["error"]


# --------------------------------------------------------------------------- #
# 6. every tool name the descriptions and prompts mention exists in the registry
# --------------------------------------------------------------------------- #

_VERBS = ("add|build|plan|write|update|document|propose|render|create|get|list|cite|extract|analyze|ask|search|describe|run|profile|detect|compare|trace|check|validate|"
          "remove|restyle|set|visual|dashboard|erd|image|lineage|remember|forget|keep|recall|replace|brand|apply|find|explore|image|join|freshness|where|memory|query|delete|"
          "page|read|dataset|doc|document|sql|etl|informatica|chart|diagram|draw|deliver|export|propose")
_NAME = re.compile(r"\b((?:%s)_[a-z0-9_]+)\(" % _VERBS)


def _registry(server):
    return {t.name for t in asyncio.run(server.list_tools())}


def test_tool_names_in_descriptions_and_prompts_exist(server):
    names = _registry(server)
    texts = {}
    for t in asyncio.run(server.list_tools()):
        texts[f"description of {t.name}"] = t.description or ""
    root = Path(__file__).resolve().parents[1] / "daa"
    for rel in ("claude_runner.py", "playbooks.py"):
        texts[rel] = (root / rel).read_text(encoding="utf-8")
    for md in (root / "skills").glob("**/*"):
        if md.is_file() and md.suffix in (".md", ".txt", ".py"):
            texts[f"skills/{md.name}"] = md.read_text(encoding="utf-8", errors="ignore")
    # helper functions and library calls that look like tool names but are not tools
    not_tools = {"get_config", "render_plan", "list_for_conversation", "query_ids", "sql_fingerprint", "sql_shape"}      # python functions and keys, not tools
    missing = {}
    for where, text in texts.items():
        for m in _NAME.finditer(text):
            n = m.group(1)
            if n in names or n in not_tools:
                continue
            # only names that appear in a prompt-like position (inside a quoted string or a description) matter: skip python call sites of module functions
            if where.endswith(".py") and not re.search(r"[\"'`].{0,120}\b%s\(" % re.escape(n), text):
                continue
            missing.setdefault(n, set()).add(where)
    assert not missing, "tool names mentioned in prompts or descriptions but not registered: " + json.dumps({k: sorted(v)[:3] for k, v in missing.items()}, indent=1)


def test_every_registered_tool_has_a_description_and_a_json_schema(server):
    for t in asyncio.run(server.list_tools()):
        assert (t.description or "").strip(), t.name
        schema = getattr(t, "input_schema", None) or getattr(t, "inputSchema", None) or getattr(t, "parameters", None)
        assert isinstance(schema, dict) and schema.get("type") == "object", t.name


# --------------------------------------------------------------------------- #
# 7. one card per file name in a turn: a rebuild replaces the earlier card
# --------------------------------------------------------------------------- #

def test_a_rebuilt_file_replaces_its_earlier_card_in_the_stream():
    from app.daa_bridge import engine
    state = {}

    def ev(fid):
        return {"type": "tool_result", "id": f"t{fid}", "name": "build_document", "ok": True,
                "files": [{"file_id": fid, "file_name": "Surcharge_RCA.pdf", "kind": "pdf", "size_bytes": 1000 + fid}]}
    first = [e for e in engine.map_event(ev(22), None, state) if e.get("type") == "file"]
    second = [e for e in engine.map_event(ev(23), None, state) if e.get("type") == "file"]
    other = [e for e in engine.map_event({**ev(24), "files": [{"file_id": 24, "file_name": "Other.pdf", "kind": "pdf", "size_bytes": 5}]}, None, state) if e.get("type") == "file"]
    assert len(first) == 1 and "replaces" not in first[0]
    assert len(second) == 1 and second[0]["replaces"] == "daa-22" and second[0]["file"]["file_id"] == 23
    assert len(other) == 1 and "replaces" not in other[0]


# --------------------------------------------------------------------------- #
# 8. junk in, JSON out: no tool answers a malformed call with an unhandled exception or an empty message
# --------------------------------------------------------------------------- #

_SLOW_OR_INTERACTIVE = {"ask_user", "extract", "analyze", "run_query", "profile_table", "detect_anomalies", "build_visual", "build_dashboard", "create_image", "image_transform",
                        "render_chart", "create_chart_image", "render_diagram", "erd_diagram", "build_report", "build_document", "create_file", "render_html_visual"}
_JUNK = {"string": ["", "x", "not json", "[]", "{}", "[{\"op\": 1}]", "é漢字\u0000", "9" * 50],
         "integer": [0, -1, 10 ** 9], "number": [0, -1.5], "boolean": [True, False]}


def _kwargs(schema, junk):
    out = {}
    for name, prop in (schema.get("properties") or {}).items():
        if name not in (schema.get("required") or []):
            continue
        t = prop.get("type") if isinstance(prop.get("type"), str) else "string"
        pool = _JUNK.get(t) or ["x"]
        out[name] = pool[junk % len(pool)]
    return out


def test_malformed_calls_return_json_with_a_message(server):
    tools_ = asyncio.run(server.list_tools())
    bad = []
    for t in tools_:
        if t.name in _SLOW_OR_INTERACTIVE:
            continue
        schema = getattr(t, "input_schema", None) or {}
        for junk in (0, 1, 2, 3, 4):
            args = _kwargs(schema, junk)
            try:
                res = asyncio.run(asyncio.wait_for(server.call_tool(t.name, args), 25))
            except Exception as exc:  # noqa: BLE001
                msg = str(exc)
                if "validation error" in msg.lower() or "input should be" in msg.lower():
                    continue                                    # the protocol layer refused a wrongly typed argument: the client sees a clear error
                bad.append((t.name, args, f"{type(exc).__name__}: {msg[:160]}"))
                continue
            text = "".join(getattr(c, "text", "") for c in res.content).strip()
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                if not text:
                    bad.append((t.name, args, "empty answer"))
                continue
            if isinstance(data, dict) and "error" in data and not str(data["error"]).strip():
                bad.append((t.name, args, "empty error message"))
    assert not bad, "\n".join(f"{n} {a!r}: {m}" for n, a, m in bad[:25])


# --------------------------------------------------------------------------- #
# 9. chart spec shapes the model plausibly sends
# --------------------------------------------------------------------------- #

CHART_SHAPES = {
    "labels+values": {"type": "bar", "title": "T", "labels": ["a", "b"], "series": [{"name": "n", "values": [1, 2]}]},
    "x+data (the app's own shape)": {"type": "bar", "title": "T", "x": ["a", "b"], "series": [{"name": "n", "data": [1, 2]}]},
    "kind instead of type": {"kind": "line", "title": "T", "x": ["a", "b"], "series": [{"name": "n", "data": [1, 2]}]},
    "categories": {"type": "line", "title": "T", "categories": ["a", "b"], "series": [{"name": "n", "values": [1, 2]}]},
    "mixed": {"type": "mixed", "title": "T", "labels": ["a"], "series": [{"name": "A", "type": "line", "values": [1]}, {"name": "B", "type": "bar", "values": [2]}]},
}


@pytest.mark.parametrize("name", list(CHART_SHAPES))
def test_chart_shapes_are_accepted(server, name):
    rid = _plan(server, '["A"]')
    r = call(server, "add_chart", report_id=rid, section="s1", spec=json.dumps(CHART_SHAPES[name]), caption="c")
    assert not r.get("error"), (name, r)


def test_a_whole_report_is_written_in_one_call(server, monkeypatch):
    """Real run: a report took twelve write/add calls, and each re-read the whole conversation (about half of a 1M-token run)."""
    import json as _json
    monkeypatch.setattr(queries, "list_ok_ids", lambda u, c, limit=40: [64])
    rid = _plan(server, '["Summary", "Findings", "Lineage"]')
    more = [{"section": "s2", "markdown": "The share rose from 33% to 50%."},
            {"section": "s2", "table": {"caption": "Rows by day", "columns": ["DAY", "ROWS"], "rows": [["11-25", 4426], ["11-26", 3771]]}},
            {"section": "s3", "diagram": {"mermaid": "flowchart LR\n A[STG] --> B[INT]", "caption": "Load path"}},
            {"section": "s3", "code": {"code": "SELECT 1 FROM dual", "caption": "Key query"}},
            {"section": "s9", "markdown": "no such section"},
            {"section": "s3"}]
    r = call(server, "write_section", report_id=rid, section="s1", markdown="Summary text.", more=_json.dumps(more))
    assert r["blocks_written"] == 5, r
    assert [e["item"] for e in r["errors"]] == [5, 6] and "Fix only the items listed" in r["next"]
    b = call(server, "build_report", report_id=rid, formats="html", file_name="one_call")
    assert b["ok"], b
    one = call(server, "write_section", report_id=rid, section="s1", markdown="More.")           # the single-block form is unchanged
    assert one["ok"] and "blocks_written" not in one
