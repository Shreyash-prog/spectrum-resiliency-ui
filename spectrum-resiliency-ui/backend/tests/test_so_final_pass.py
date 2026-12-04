"""Final pass: the scrubber leaves code alone, trust labels are checked per finding, intent routing and tool allowlists, guardrail wiring, db-link exactness."""
import os

import pytest

os.environ.setdefault("COX_EH_DEMO", "1")
from app.copilot import voice  # noqa: E402


# ---- scrubber vs code
def test_scrubber_leaves_identifiers_code_and_comments():
    t = "ask1 = 3\nSELECT * FROM t WHERE report_7 = 1 -- ask 3 rows\n`report 7 = x` is SQL\n-- ask 3 rows\nthe table ask_2 stays"
    assert voice.scrub_text(t) == t


def test_scrubber_leaves_fenced_code_but_scrubs_prose():
    t = "Done (ask 6).\n```sql\nSELECT 1 -- report 7 here\nask 3\n```\nSee report 7, version 8 and ask 2."
    out = voice.scrub_text(t)
    assert "```sql\nSELECT 1 -- report 7 here\nask 3\n```" in out
    assert "(ask 6)" not in out and "report 7, version 8" not in out and "ask 2" not in out


def test_streamed_fence_state_survives_chunks():
    s = voice.Scrubber()
    out = s.feed("Text (ask 4)\n```\nask 3\nreport 7\n") + s.feed("```\nafter ask 5\n") + s.flush()
    assert "ask 3\nreport 7" in out and "(ask 4)" not in out and "ask 5" not in out


# ---- trust labels
def test_all_tags_on_a_line_and_list_items_are_checked():
    known = {"Q-1"}
    t = "- {inferred} guess then {verified} claim\n- Real {verified} (Q-1)\n- Split item {verified}\n  evidence in Q-1\n- Fake {verified} Q-999"
    out = voice.enforce_trust(t, known).split("\n")
    assert out[0].count("{verified}") == 0 and "{inferred} claim" in out[0]       # first tag was not enough: the verified one has no citation
    assert "{verified}" in out[1]
    assert "{verified}" in out[2]                                                     # cited on the item's next line
    assert "{inferred}" in out[4] and "unrecorded id" in out[4]


def test_tags_in_code_are_untouched_and_next_paragraph_does_not_borrow():
    known = {"Q-1"}
    t = "```\nx {verified}\n```\nNo cite {verified}\n\nQ-1 is mentioned here"
    out = voice.enforce_trust(t, known)
    assert "x {verified}" in out and "No cite {inferred}" in out


# ---- intent routing and per-intent tool allowlists
from app.copilot import intent_router as ir  # noqa: E402


@pytest.mark.parametrize("q,att,intent", [
    ("why was the spec updated yesterday?", False, "why"),
    ("when was the requirement document last changed", False, "lookup"),
    ("update the attached requirement document: change the target schema of CUSTOMER to EDW", False, "update_requirement"),
    ("Please change the target schema to EDW in the workbook", True, "update_requirement"),
    ("can you update the requirement so that CUST_ID is NOT NULL", False, "update_requirement"),
    ("who removed the column from the mapping sheet?", True, None),
    ("fix the null handling", False, None),
])
def test_update_requirement_needs_an_instruction_not_a_question(q, att, intent):
    got = ir.classify(q, has_attachment=att)["intent"]
    if intent is None:
        assert got != "update_requirement"
    else:
        assert got == intent


def test_ordinary_words_do_not_make_an_etl_request():
    for q in ("write a glue between these two numbers", "create a spark of interest in the summary", "update the summary"):
        assert ir.classify(q)["intent"] not in ir.CODE_INTENTS and not ir.classify(q)["build_document"]
    assert ir.classify("generate a dbt model from the attached mapping, on Snowflake")["intent"] == "generate_pipeline"
    assert ir.classify("write the AWS Glue job for this requirement")["intent"] == "generate_pipeline"


def test_root_cause_method_is_not_triggered_by_generic_words():
    from app.copilot import methods
    assert "root_cause" not in methods.select("how many rows are missing a date, and which are late")
    assert "root_cause" in methods.select("why did the load drop on Tuesday")


def _registry():
    import ast
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent

    def names(rel):
        out = set()
        for n in ast.walk(ast.parse((root / rel).read_text())):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if any(".tool" in ast.unparse(d) for d in n.decorator_list):
                    out.add(n.name)
        return out
    daa, spec = names("daa/mcp_server.py"), names("app/copilot/mcp_server.py")
    entry = ast.unparse(ast.parse((root / "app/daa_bridge/mcp_entry.py").read_text()))
    from app.daa_bridge import mcp_entry
    daa_all = daa | {mcp_entry.RENAME.get(t, t) for t in mcp_entry.SPECTRUM_TOOLS if t in spec} | {"jira_extract"}
    return daa_all, spec


def test_every_denied_tool_name_is_a_real_tool():
    daa_all, spec = _registry()
    assert set(ir.DAA_DOCUMENT_TOOLS) <= daa_all, sorted(set(ir.DAA_DOCUMENT_TOOLS) - daa_all)
    assert set(ir.SPECTRUM_DOCUMENT_TOOLS) <= spec
    for intent, names in ir.TOOL_DENY.items():
        assert set(names) <= daa_all | spec, (intent, sorted(set(names) - daa_all - spec))
    for must in ("build_dashboard", "propose_dashboard", "create_image", "update_visual", "build_report", "plan_document"):
        assert must in ir.DAA_DOCUMENT_TOOLS


def test_per_intent_allowlists():
    d = lambda intent, eng="daa", doc=False: set(ir.denied_tools({"intent": intent, "build_document": doc}, eng))   # noqa: E731
    for i in ("lookup", "lineage", "why", "changed", "compare", "followup"):
        assert {"create_file", "deliver_project", "update_requirement_document", "build_report"} <= d(i) and "run_query" not in d(i)
    assert "run_query" in d("update_requirement") and "update_requirement_document" not in d("update_requirement")
    assert "deliver_project" not in d("generate_pipeline") and "update_requirement_document" in d("generate_pipeline")
    assert "build_report" not in d("report", doc=True) and "deliver_project" in d("report", doc=True)
    assert d("something_new") >= set(ir.DAA_DOCUMENT_TOOLS) and "run_query" not in d("something_new")        # unknown intent: only documents withheld, the rest stays
    assert d("lookup", "spectrum") >= {"write_report", "executive_report", "deliver_project"}
    assert ir.denied_tools(None) == []


def test_lineage_workbook_statement_is_inferred_not_verified():
    from app.copilot import lineage_answer as la
    rows = [{"id": "M1", "where": "Sheet1 row 3", "target_schema": "EDW", "target_table": "CUSTOMER", "target_column": "CUST_ID", "source_schema": "STG", "source_table": "S", "source_column": "ID"}]
    t = la.answer("where does CUST_ID come from", rows)
    assert t and "{verified}" not in t and "not checked against the database" in t


# ---- guardrails wired into the delivery step
def test_deliver_masks_secrets_and_the_readme_says_so(tmp_path, monkeypatch):
    import io
    import zipfile
    from app.copilot import deliver
    monkeypatch.setattr(deliver, "_register", lambda actor, env, title, kind, data, meta: {"bytes": len(data), "blob": data})
    files = {"models/a.sql": "select 1 as x", "conf/profile.yml": "password: hunter2hunter2\nkey: AKIAABCDEFGHIJKLMNOP\n"}
    r = deliver.project_zip("u@x.com", "DEV", "Proj", files, None, "t", "")
    z = zipfile.ZipFile(io.BytesIO(r["blob"]))
    body = z.read("conf/profile.yml").decode()
    assert "hunter2hunter2" not in body and "AKIAABCDEFGHIJKLMNOP" not in body and z.read("models/a.sql").decode() == "select 1 as x"
    assert r["secrets_removed"] and "Secrets removed" in z.read("README.md").decode() and "hunter2" not in z.read("README.md").decode()


# ---- database links: exact matching, and saved defaults are re-filtered
def test_guard_link_match_is_exact():
    from daa import sql_guard as g
    tok = g.set_approved_links(["PEDW.WORLD"])
    try:
        v = lambda sql: g.validate(sql, ["EDW"], "EDW", 100)   # noqa: E731
        v("SELECT * FROM PEDW.T@PEDW.WORLD")
        v("SELECT * FROM PEDW.T@PEDW")                                    # Oracle's short form of the approved name
        for bad in ("PEDW.T@PEDW.OTHER", "PEDW.T@PEDW.WORLD.EXTRA", "PEDW.T@OTHER"):
            with pytest.raises(g.GuardError):
                v(f"SELECT * FROM {bad}")
    finally:
        g.reset_approved_links(tok)


def test_saved_defaults_and_overrides_are_refiltered(tmp_path, monkeypatch):
    from app.services import agent_dblinks as dl
    monkeypatch.setattr(dl, "_file", lambda: tmp_path / "d.json")
    dl.put("a@x.com", "DEV", None, ["pedw"], {"EDW": "GONE_LINK"}, {"EDW.T": "pedw", "EDW.U": "other"})
    vis = ["PEDW.WORLD"]
    assert dl.maps("a@x.com", "DEV", None, vis) == {"schema_default": {}, "tables": {"EDW.T": "PEDW.WORLD"}}
    assert dl.approved("a@x.com", "DEV", None, vis) == ["PEDW.WORLD"]
    monkeypatch.setattr(dl, "visible", lambda env, conn, query=None: vis)
    n = dl.notes("a@x.com", "DEV", None)
    assert "GONE_LINK" not in n and "EDW.T@PEDW.WORLD" in n and "other" not in n.lower().replace("overrides", "")


def test_approving_a_short_name_does_not_approve_a_longer_one():
    from daa import sql_guard as g
    tok = g.set_approved_links(["PEDW"])
    try:
        g.validate("SELECT * FROM PEDW.T@PEDW", ["EDW"], "EDW", 100)
        with pytest.raises(g.GuardError):
            g.validate("SELECT * FROM PEDW.T@PEDW.OTHER", ["EDW"], "EDW", 100)
    finally:
        g.reset_approved_links(tok)


def test_saved_query_rename_is_owner_scoped(tmp_path):
    from app.copilot import agent_space
    from app.platform import store
    try:
        qid = agent_space.save_query("a@x.com", "first", "SELECT 1 FROM DUAL", "DEV", None)
    except Exception:
        import pytest as _p
        _p.skip("guard needs a configured connection here")
    assert agent_space.rename_query("a@x.com", qid, "  renamed  ")
    assert any(q["title"] == "renamed" for q in agent_space.list_queries("a@x.com", "DEV"))
    agent_space.rename_query("b@x.com", qid, "stolen")                      # another person's rename does nothing
    assert not any(q["title"] == "stolen" for q in agent_space.list_queries("a@x.com", "DEV"))
    assert not agent_space.rename_query("a@x.com", qid, "   ")


def test_feedback_is_kept_and_returned_with_the_chat(tmp_path):
    from app.copilot import router as r
    from app.platform import store
    r._ensure_feedback_table()
    store.exec_("DELETE FROM so_message_feedback WHERE message_id = 987654")
    store.exec_("INSERT INTO so_message_feedback (message_id, owner, rating, updated_at) VALUES (?,?,?,?)", (987654, "a@x.com", 1, 1.0))
    got = {x["message_id"]: x["rating"] for x in store.rows("SELECT message_id, rating FROM so_message_feedback WHERE owner = ?", ("a@x.com",))}
    assert got.get(987654) == 1
    assert not store.rows("SELECT 1 FROM so_message_feedback WHERE owner = ? AND message_id = 987654", ("b@x.com",))    # one person's thumb is not another's
    store.exec_("DELETE FROM so_message_feedback WHERE message_id = 987654")
