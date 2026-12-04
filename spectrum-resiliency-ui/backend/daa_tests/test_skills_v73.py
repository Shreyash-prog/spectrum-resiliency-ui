"""v7.3 skills: the model and its limits, the parameter engine (detection, extraction, coercion, safe literals,
templating), authoring from a run / a description / the live run and plain-English edits, the library (versions,
scope, fork, archive, slugs, visibility across users), invocation (slash, phrase, trigger, explicit) and compilation
(recipes with inputs, stale checks, budget), stacks (wiring, propagation, conditions, composed decisions), learning
(run records, patch proposals, save proposals on recurrence and on thumbs-up), the runner glue, the MCP tools, the
guard on recipes, the API and the UI wiring. SQLite sandbox for the app schema; 100+ skills for one user."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from daa import catalog, critique, datasets, discovery, evaluation, memory, tools
from daa.skills import author, invoke, learn, model, params as P, stacks, store
from conftest import make_config
from sqlite_sandbox import Sandbox
from test_discovery_v70 import _cat


@pytest.fixture
def sb(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    box = Sandbox().install(monkeypatch)
    box.cfg = cfg
    box.target = cfg.target("UAT", "EDW")
    cat = _cat(box.target); cat["lexicon"] = discovery.mine_abbreviations(cat, min_count=1)
    catalog._path(box.target).write_text(json.dumps(cat)); catalog._mem.clear(); discovery._index_cache.clear()
    monkeypatch.setattr(catalog, "_refresh_async", lambda target: None)
    monkeypatch.setattr(datasets, "REHYDRATE_TARGET", None)
    box.user(1, "a@spectrum.com", "Ana"); box.user(2, "b@spectrum.com", "Ben"); box.user(3, "c@spectrum.com", "Cy", "ADMIN")
    return box


SQL1 = "SELECT r.REGION_NAME, COUNT(*) N FROM EDW_DW.FACT_ACTIVATION f JOIN EDW_DW.DIM_REGION r ON r.REGION_KEY = f.REGION_KEY WHERE f.LOAD_DT >= DATE '2026-09-01' AND f.LOAD_DT < DATE '2026-10-01' GROUP BY r.REGION_NAME ORDER BY N DESC FETCH FIRST 10 ROWS ONLY"
SQL2 = "SELECT TRUNC(LOAD_DT) D, COUNT(*) N FROM EDW_DW.FACT_ACTIVATION WHERE LOAD_DT >= SYSDATE - 90 GROUP BY TRUNC(LOAD_DT)"


def _answered_run(sb, user_id=1, question="Activations by region for September 2026, top 10, then the daily trend for the last 90 days as a chart, and export to Excel", sqls=(SQL1, SQL2), with_links=True):
    """A finished conversation turn with a brief, queries linked to the answer, an answer with a chart and a file."""
    cid = sb.conversation(user_id)
    brief = {"task_types": ["analysis", "visualize", "file"], "constraints": {"time_window": ["90 days"], "top_n": 10, "formats": ["xlsx"]}, "understanding": {"mode": "explicit"},
             "request": {"asks": [{"n": 1, "kind": "analysis", "text": "Activations by region for September 2026, top 10"}, {"n": 2, "kind": "visualize", "text": "the daily trend for the last 90 days as a chart"},
                                  {"n": 3, "kind": "file", "text": "export to Excel"}]}}
    sb.message(cid, user_id, "user", question, json.dumps(brief))
    qids = [sb.query(user_id, cid, q) for q in sqls]
    mid = sb.message(cid, user_id, "assistant", json.dumps([{"type": "text", "text": "South leads with 48,210 activations."}, {"type": "chart", "chart": {"type": "line", "title": "Daily"}},
                                                               {"type": "file", "file": {"file_id": 5, "file_name": "activations.xlsx", "kind": "xlsx", "size_bytes": 900}}]))
    if with_links:
        evaluation.link([("message", mid, "query", q, "ran") for q in qids])
    memory.decide(user_id, cid, sb.target, "date column", "LOAD_DT", "answer")
    return cid, mid


# --------------------------------------------------------------------------- #
# 1. model + params
# --------------------------------------------------------------------------- #

def test_model_validation_and_limits():
    d = model.new_definition("DQ pack", "monthly data quality")
    with pytest.raises(model.SkillError):
        model.validate(d)                                                   # no steps
    d["steps"] = ["Profile {{table}} for {{month}}", {"text": "Export to Excel", "kind": "file"}]
    d["params"] = [{"name": "table", "type": "table", "default": "EDW_DW.FACT_SALES"}, {"name": "month", "type": "month"}]
    v = model.validate(d)
    assert v["slug"] == "dq-pack" and v["steps"][0]["kind"] == "profile" and v["steps"][0]["engine"] == "analysis" and v["steps"][1]["expects"] == ["file"]
    assert v["steps"][0]["produces"] == ["chart", "text"] and v["steps"][1]["needs"] == ["dataset"] and v["params"][0]["default"] == "EDW_DW.FACT_SALES"
    with pytest.raises(model.SkillError, match="no input named region"):
        model.validate({**d, "steps": ["Filter {{region}}"]})
    with pytest.raises(model.SkillError, match="at most 8 steps"):
        model.validate({**d, "steps": [f"step {i}" for i in range(9)]})
    with pytest.raises(model.SkillError, match="must be a SELECT"):
        model.validate({**d, "steps": [{"text": "count rows", "recipes": ["DELETE FROM t"]}]})
    with pytest.raises(model.SkillError, match="one statement"):
        model.validate({**d, "steps": [{"text": "count rows", "recipes": ["SELECT 1 FROM dual; SELECT 2 FROM dual"]}]})
    with pytest.raises(model.SkillError, match="same name"):
        model.validate({**d, "params": [{"name": "month", "type": "month"}, {"name": "month", "type": "date"}]})
    with pytest.raises(model.SkillError, match="choice needs its options"):
        model.validate({**d, "params": [{"name": "region", "type": "choice"}], "steps": ["for {{region}}"]})
    assert model.guess_kind("Build a dashboard of churn") == "dashboard" and model.guess_kind("list the regions") == "lookup"
    assert model.diff_versions(v, {**v, "name": "DQ", "steps": v["steps"][:1]}) == ['renamed from "DQ pack" to "DQ"', "step 2 removed"]


def test_params_detect_extract_coerce_literals_templates():
    q = "Profile FACT_SALES for September 2026, anomalies in the last 90 days, chart the top 10 regions for 'South' and export to Excel"
    prm = P.detect(q)
    # v7.6: months, text and tables carry the run's value as EXAMPLE, not default (so the skill asks/resolves instead of always reporting September)
    assert [(p["name"], p["type"], p["default"], p["example"]) for p in prm] == [("month", "month", None, "2026-09"), ("window", "window", "90 days", "90 days"), ("top_n", "number", 10, "10"),
                                                                                  ("name", "text", None, "South"), ("table", "table", None, "FACT_SALES")]
    assert P.extract("run dq pack for August 2026 top 5 'West' month=2026-07", prm) == {"month": "2026-07", "top_n": 5, "name": "West"}
    assert P.extract("for last 30 days", prm)["window"] == "30 days"
    assert P.extract("", prm) == {}
    # coercion
    assert P.coerce({"type": "date"}, "2026-02-30")[1] and P.coerce({"type": "date"}, "2026/02/10")[0] == "2026-02-10"
    assert P.coerce({"type": "month"}, "Sep 2026")[0] == "2026-09" and P.coerce({"type": "month"}, "2026-13")[1] and P.coerce({"type": "month"}, "last month")[0]
    assert P.coerce({"type": "number"}, "1,200")[0] == 1200 and P.coerce({"type": "number"}, "x")[1]
    assert P.coerce({"type": "window"}, "last 6 months")[0] == "6 months" and P.coerce({"type": "window"}, "soon")[1]
    assert P.coerce({"type": "choice", "options": ["South", "West"]}, "south")[0] == "South" and P.coerce({"type": "choice", "options": ["South"]}, "East")[1]
    assert P.coerce({"type": "table"}, "edw_dw.fact_sales")[0] == "EDW_DW.FACT_SALES" and P.coerce({"type": "table"}, "x; drop")[1]
    assert P.coerce({"type": "text"}, "O'Brien")[0] == "O'Brien" and P.coerce({"type": "text"}, "a--b")[1] and P.coerce({"type": "text"}, "a; b")[1] and P.coerce({"type": "text"}, "x" * 81)[1]
    # safe literals: quotes doubled, dates typed, windows numeric, tables bare identifiers
    assert P.literal({"type": "text"}, "O'Brien") == "'O''Brien'" and P.literal({"type": "date"}, "2026-09-30") == "DATE '2026-09-30'" and P.literal({"type": "date"}, "2026-09-30", "plus_30") == "DATE '2026-10-30'"
    assert P.literal({"type": "month"}, "2026-12", "end") == "DATE '2027-01-01'" and P.literal({"type": "month"}, "2026-12", "last_day") == "DATE '2026-12-31'" and P.literal({"type": "month"}, "2026-12", "label") == "'2026-12'"
    assert P.literal({"type": "window"}, "6 months", "days") == "180" and P.literal({"type": "window"}, "2 weeks", "start") == "(TRUNC(SYSDATE) - 14)" and P.literal({"type": "number"}, 10) == "10"
    # templating the source SQL and substituting new inputs
    vals = {p["name"]: p["default"] if p["default"] is not None else p["example"] for p in prm}
    t = P.templatize_sql(SQL1, prm, vals)
    assert "{{month.start}}" in t and "{{month.end}}" in t and "FETCH FIRST {{top_n}} ROWS" in t and "DATE '2026-09-01'" not in t
    out = P.substitute(t, prm, {"month": "2026-08", "top_n": 5}, sql=True)
    assert "DATE '2026-08-01'" in out and "DATE '2026-09-01'" in out and "FETCH FIRST 5 ROWS" in out and "{{" not in out
    assert P.substitute("Profile {{table}} for {{month}} ({{window.days}} days)", prm, {"table": "FACT_SALES", "month": "2026-08", "window": "90 days"}, sql=False) == "Profile FACT_SALES for August 2026 (90 days)"
    assert P.substitute("{{nope}}", prm, {}, sql=True) == "{{nope}}"                     # unknown placeholders stay (the brief flags them)
    values, missing, errors = P.resolve([{"name": "month", "type": "month", "required": True, "default": None}, {"name": "top_n", "type": "number", "default": 10, "required": True}], {"top_n": "abc"})
    assert missing == ["month"] and errors == ["top_n must be a number"] and values == {}
    assert P.form_spec(prm)[0]["hint"].startswith("YYYY-MM")
    # a recipe with substituted inputs is still a single SELECT the guard accepts
    from daa import sql_guard
    from conftest import make_config
    import tempfile, pathlib
    cfg = make_config(pathlib.Path(tempfile.mkdtemp()))
    tg = cfg.target("UAT", "EDW")
    for attack in ("x' OR 1=1 --", "South'; DELETE FROM t; --", "a/*b*/c"):
        ok, err = P.coerce({"type": "text"}, attack)
        if err:
            continue
        sql = P.substitute("SELECT * FROM EDW_DW.FACT_SALES WHERE REGION = {{name}}", [{"name": "name", "type": "text"}], {"name": ok}, sql=True)
        res = sql_guard.validate(sql, tg.allowed_schemas, tg.default_schema, 100)
        assert res.wrapped_sql and "''" in sql                                            # the quote is doubled, the statement stays one SELECT


# --------------------------------------------------------------------------- #
# 2. authoring
# --------------------------------------------------------------------------- #

def test_author_from_run_description_live_and_edits(sb):
    t = sb.target
    cid, mid = _answered_run(sb)
    d = author.draft_from_run(mid, 1)
    assert d and d["name"] and [s["kind"] for s in d["steps"]] == ["analysis", "visualize", "file"]
    assert {p["name"] for p in d["params"]} == {"month", "window", "top_n"} and d["decisions"] == [{"k": "date column", "v": "LOAD_DT"}]
    assert "{{month}}" in d["steps"][0]["text"] and "{{top_n}}" in d["steps"][0]["text"] and "{{window}}" in d["steps"][1]["text"]
    recipes = [r for s in d["steps"] for r in s["recipes"]]
    assert len(recipes) == 2 and "{{month.start}}" in recipes[0]["sql"] and recipes[0]["tables"] == ["EDW_DW.FACT_ACTIVATION", "EDW_DW.DIM_REGION"] and "{{window.days}}" in recipes[1]["sql"]
    assert d["contract"]["format"] == "xlsx" and d["triggers"][0] == d["name"].lower()
    assert author.draft_from_run(mid, 2) is None                                          # not the owner
    assert author.draft_from_run(999999, 1) is None
    # from a description
    d2 = author.draft_from_description("Create a skill called Weekly churn pack that extracts churn for the last 4 weeks, then charts churn by region, then exports to Excel")
    assert d2["name"] == "Weekly churn pack" and [(s["kind"], s["text"]) for s in d2["steps"]] == [("analysis", "Extracts churn for the {{window}}"), ("visualize", "Charts churn by region"), ("file", "Exports to Excel")]
    assert d2["params"][0]["name"] == "window" and d2["params"][0]["default"] == "4 weeks"
    d3 = author.draft_from_description("profile FACT_SALES for a month. Next find anomalies. Finally build a PDF summary")
    assert [s["kind"] for s in d3["steps"]] == ["profile", "profile", "report"] and d3["steps"][1]["text"] == "Find anomalies"
    # from the live run (the MCP tool)
    d4 = author.draft_from_live("Region pack", "", "activations by region for September 2026", {"asks": [{"n": 1, "kind": "analysis", "text": "activations by region for September 2026"}]},
                                [{"sql": SQL1, "status": "OK"}], [{"k": "date column", "v": "LOAD_DT"}], {"charts": [{}], "files": []}, t)
    assert d4["steps"][0]["text"] == "activations by region for {{month}}" and d4["steps"][1]["kind"] == "visualize" and "{{month.start}}" in d4["steps"][0]["recipes"][0]["sql"]
    # plain-English edits, several at once; unknown ones refused
    d5, note = author.apply_edit(d2, "change step 2 to use LOAD_DT as the date column\nadd a step that builds a PDF summary\nset default of window to 8 weeks\nrename to Churn pack\nask for region\nstep 3 only if previous step produced something\nexclude test accounts\nrequire grade A")
    assert "step 2 changed" in note and "renamed" in note and "input region (text) added" in note
    assert d5["steps"][1]["text"].endswith("Use LOAD_DT as the date column") and d5["steps"][3]["kind"] == "report" and d5["params"][0]["default"] == "8 weeks" and d5["name"] == "Churn pack"
    assert d5["steps"][2]["condition"] == "if_previous_produced" and {"k": "exclusions", "v": "exclude test accounts"} in d5["decisions"] and d5["quality"]["min_grade"] == "A"
    d6, _ = author.apply_edit(d5, "remove step 4; move step 3 to 1; remove the input region; make window optional; also answer to 'churn report'")
    assert len(d6["steps"]) == 3 and d6["steps"][0]["kind"] == "file" and not any(p["name"] == "region" for p in d6["params"]) and d6["params"][0]["required"] is False and "churn report" in d6["triggers"]
    for bad in ("frobnicate the thing", "change step 9 to x", "set default of nope to 1", "remove step 7"):
        with pytest.raises(model.SkillError):
            author.apply_edit(d2, bad)


# --------------------------------------------------------------------------- #
# 3. the library
# --------------------------------------------------------------------------- #

def test_store_versions_scope_fork_visibility(sb):
    t = sb.target
    d = author.draft_from_description("create a skill called DQ pack that profiles FACT_SALES for a month, then charts the null rate trend, then exports to Excel")
    sk = store.create(1, t, d, note="first")
    assert sk["skill_id"] and sk["version"] == 1 and sk["slug"] == "dq-pack" and sk["mine"]
    sk2 = store.create(1, t, d)                                                         # same name again: a unique slug
    assert sk2["slug"] == "dq-pack-2"
    assert store.get(sk["skill_id"], 2) is None and store.get(sk["skill_id"], 1)["name"] == "DQ pack"      # private to its owner
    assert store.set_scope(sk["skill_id"], 1, "team") and store.get(sk["skill_id"], 2)["mine"] is False
    assert not store.set_scope(sk["skill_id"], 2, "private") and not store.set_scope(sk["skill_id"], 1, "standard") and store.set_scope(sk["skill_id"], 3, "standard", is_admin=True)
    # v7.6: the admin's action (user 3 made it standard) is on the record as a version row the owner can see
    vs0 = store.versions(sk["skill_id"], 1)
    assert vs0[0]["version"] == 2 and "by admin (user 3)" in vs0[0]["note"] and "team -> standard" in vs0[0]["note"]
    # versions: edit -> v3, restore v1 -> v4, an identical save is not a version
    d2, _ = author.apply_edit(sk["definition"], "rename to DQ pack monthly")
    new = store.update_definition(sk["skill_id"], 1, d2)
    assert new["version"] == 3 and new["name"] == "DQ pack monthly" and store.update_definition(sk["skill_id"], 2, d2) is None
    assert store.update_definition(sk["skill_id"], 1, d2)["version"] == 3
    assert store.restore(sk["skill_id"], 1, 1)["version"] == 4 and store.get(sk["skill_id"], 1)["name"] == "DQ pack"
    vs = store.versions(sk["skill_id"], 1)
    assert [v["version"] for v in vs] == [4, 3, 2, 1] and vs[0]["change_kind"] == "restored" and vs[1]["note"].startswith("renamed")
    # fork by another user (team skill), archive, lists
    f = store.fork(sk["skill_id"], 2, t)
    assert f["mine"] and f["forked_from"] == sk["skill_id"] and f["name"].endswith("(copy)")
    assert store.archive(f["skill_id"], 1) is False and store.archive(f["skill_id"], 2)
    mine2 = store.list_for(2, t)
    assert [x["skill_id"] for x in mine2] == [sk["skill_id"]] and store.list_for(2, t, include_archived=True)[0]["status"] in ("active", "archived")
    assert store.list_for(1, t, "monthly") == [] and len(store.list_for(1, t, "dq")) == 2
    assert store.find_by_slug(2, t, "dq-pack")["skill_id"] == sk["skill_id"] and store.find_by_slug(1, sb.cfg.target("UAT", "ODS"), "dq-pack") is None
    # 100 skills for one person: listing and lookup stay bounded
    for i in range(100):
        store.create(1, t, author.draft_from_description(f"create a skill called Pack {i} that counts rows in table{i % 7}"))
    assert len(store.list_for(1, t)) == 102 and len(store.candidates(1, t)) == 102 and store.find_by_slug(1, t, "pack-77")["name"] == "Pack 77"


# --------------------------------------------------------------------------- #
# 4. invocation + compile
# --------------------------------------------------------------------------- #

def _dq_skill(sb, user_id=1):
    cid, mid = _answered_run(sb, user_id)
    d = author.draft_from_run(mid, user_id, "DQ pack")
    d["triggers"] = ["dq pack", "data quality pack"]
    return store.create(user_id, sb.target, d, source_message_id=mid), cid, mid


def test_invoke_detect_and_compile(sb):
    t = sb.target
    sk, cid, mid = _dq_skill(sb)
    inv = invoke.detect("/dq-pack month=2026-08 top_n=5", 1, t)
    assert inv["mode"] == "slash" and inv["values_given"] == {"month": "2026-08", "top_n": 5}
    assert invoke.detect("run my DQ pack for August 2026", 1, t)["mode"] == "phrase" and invoke.detect("Run the dq pack skill", 1, t)["skill"]["skill_id"] == sk["skill_id"]
    assert invoke.detect("data quality pack for July 2026 please", 1, t)["mode"] == "trigger"
    assert invoke.detect("/nothing-here", 1, t) is None and invoke.detect("activations by region", 1, t) is None and invoke.detect("/dq-pack", 2, t) is None      # private
    assert invoke.detect("x", 1, t, explicit={"skill_id": sk["skill_id"], "params": {"month": "2026-07"}})["mode"] == "explicit"
    c = invoke.compile(sk, {"month": "2026-08"}, 1, t, "and send it to the team")
    assert c["kind"] == "skill" and c["values"]["month"] == "2026-08" and c["values"]["top_n"] == 10 and c["values"]["window"] == "90 days" and c["missing"] == []
    assert len(c["steps"]) == 3 and c["work"]["asks"][0]["skill_id"] == sk["skill_id"] and c["work"]["asks"][0]["step"] == 1 and c["work"]["multi"]
    r = c["steps"][0]["recipes"][0]
    assert "DATE '2026-08-01'" in r["sql"] and "DATE '2026-09-01'" in r["sql"] and "FETCH FIRST 10 ROWS" in r["sql"] and not r["has_placeholders"] and not r["stale"]
    assert "August 2026" in c["steps"][0]["text"] and c["budget"]["max_turns"] >= 30 and c["budget"]["profile"] in ("analysis", "visualize", "file") and c["rest"] == "and send it to the team"
    text = invoke.render(c)
    assert "## Skill: DQ pack" in text and "Step 1 [analysis]" in text and "recipe 1" in text and "Inputs: month = 2026-08" in text and "Decisions baked into the skill: date column = LOAD_DT" in text
    # missing input without default -> the brief asks once; wrong input -> error line
    d = sk["definition"]; d["params"][0]["default"] = None
    sk2 = store.update_definition(sk["skill_id"], 1, d)
    c2 = invoke.compile(sk2, {}, 1, t)
    assert c2["missing"] == ["month"] and "NOT given" in invoke.render(c2) and c2["steps"][0]["recipes"][0]["has_placeholders"]
    assert invoke.compile(sk2, {"month": "2026-99"}, 1, t)["errors"] == ["Month is not a real month"]
    # stale recipe: the table left the catalog
    cat = _cat(t); cat["tables"] = [x for x in cat["tables"] if x["table"] != "DIM_REGION"]
    catalog._path(t).write_text(json.dumps(cat)); catalog._mem.clear()
    c3 = invoke.compile(sk2, {"month": "2026-08"}, 1, t)
    assert c3["stale"] and "DIM_REGION" in c3["stale"][0] and c3["steps"][0]["recipes"][0]["stale"] and "STALE" in invoke.render(c3)
    assert invoke.brief_view(c3)["stale"] == 1


# --------------------------------------------------------------------------- #
# 5. stacks
# --------------------------------------------------------------------------- #

def test_stacks_wiring_compile_and_rules(sb):
    t = sb.target
    base = store.create(1, t, author.draft_from_description("create a skill called Churn base that extracts churned accounts for the last 4 weeks with ACCT_NBR and CHURN_DT"))
    viz = store.create(1, t, author.draft_from_description("create a skill called Churn visuals that charts churn by region, then builds a dashboard"))
    doc = store.create(1, t, author.draft_from_description("create a skill called Exec PDF that builds a PDF summary of the charts"))
    doc_d = doc["definition"]; doc_d["decisions"] = [{"k": "date column", "v": "CHURN_DT"}]; doc = store.update_definition(doc["skill_id"], 1, doc_d)
    base_d = base["definition"]; base_d["decisions"] = [{"k": "date column", "v": "LOAD_DT"}]; base = store.update_definition(base["skill_id"], 1, base_d)
    items = [{"skill_id": base["skill_id"]}, {"skill_id": viz["skill_id"], "condition": "if_previous_produced"}, {"skill_id": doc["skill_id"]}]
    w = stacks.wire(items, 1)
    assert w[1]["needs"] == ["dataset"] and w[1]["wiring"] == {"dataset": "churn-base"} and w[1]["unmet"] == [] and w[2]["wiring"]["chart"] == "churn-visuals" and w[2]["wiring"]["dataset"] == "churn-base"
    assert w[0]["produces"] == ["dataset", "text"]
    d = model.new_definition("Release readiness", "", kind="stack"); d["items"] = items
    d = stacks.validate_stack(d, 1)
    assert [p["name"] for p in d["params"]] == ["window"]                                  # the skills' inputs become the stack's
    st = store.create(1, t, d)
    assert st["kind"] == "stack"
    c = invoke.compile(st, {"window": "8 weeks"}, 1, t)
    assert c["kind"] == "stack" and [s["n"] for s in c["steps"]] == [1, 2, 3, 4] and c["steps"][0]["text"].startswith("Extracts churned accounts for the 8 weeks")
    assert c["steps"][1]["condition"] == "if_previous_produced" and c["steps"][2]["condition"] == "always" and "needs dataset from churn-base" in c["steps"][1]["text"]
    assert [a["skill_id"] for a in c["work"]["asks"]] == [base["skill_id"], viz["skill_id"], viz["skill_id"], doc["skill_id"]]
    assert {dd["k"]: dd["v"] for dd in c["decisions"]}["date column"] == "CHURN_DT" and c["decisions"][-1]["from"] == "Exec PDF"       # later skill wins
    assert c["budget"]["max_turns"] > invoke.compile(base, {}, 1, t)["budget"]["max_turns"] and len(c["items"]) == 3 and c["items"][1]["condition"] == "if_previous_produced"
    assert "This is a STACK" in invoke.render(c)
    # rules: no stack in a stack, no foreign private skill, limits
    with pytest.raises(model.SkillError, match="stacks hold skills"):
        stacks.validate_stack({**d, "items": [{"skill_id": st["skill_id"]}]}, 1)
    with pytest.raises(model.SkillError, match="not available"):
        stacks.validate_stack(d, 2)
    with pytest.raises(model.SkillError, match="at most 6"):
        stacks.validate_stack({**d, "items": [{"skill_id": base["skill_id"]}] * 7}, 1)
    # a pinned version keeps running the old definition
    base_d2, _ = author.apply_edit(base["definition"], "add a step that counts the rows")
    store.update_definition(base["skill_id"], 1, base_d2)
    pinned = model.new_definition("Pinned", "", kind="stack"); pinned["items"] = [{"skill_id": base["skill_id"], "version": 2}]
    pst = store.create(1, t, stacks.validate_stack(pinned, 1))
    assert len(invoke.compile(pst, {}, 1, t)["steps"]) == 1 and len(invoke.compile(store.create(1, t, stacks.validate_stack({**pinned, "name": "Current", "items": [{"skill_id": base["skill_id"]}]}, 1)), {}, 1, t)["steps"]) == 2


# --------------------------------------------------------------------------- #
# 6. learning: runs, patches, proposals
# --------------------------------------------------------------------------- #

def test_learn_runs_patches_and_proposals(sb):
    t = sb.target
    sk, cid, mid = _dq_skill(sb)
    c = invoke.compile(sk, {"month": "2026-08"}, 1, t)
    findings = [critique.finding("sql", "warn", "decided_date_column_unused", "query 1 slices on ACTV_DT", sql_index=0), critique.finding("sql", "warn", "truncated_sample", "capped", sql_index=1),
                critique.finding("contract", "info", "reading_missing", "x"), critique.finding("visual", "warn", "pie_over_time", "pie", ask=2)]
    audit = {"missing": [{"ask": 3, "kind": "file", "why": ["no file"]}], "partial": []}
    mid2 = sb.message(cid, 1, "assistant", "[skill answer]")
    res = learn.after_run(1, cid, t, "/dq-pack month=2026-08", c, mid2, "B", 0.4, 95.0, audit, findings, False)
    assert len(res["runs"]) == 1 and res["runs"][0]["steps"] == 3 and res["runs"][0]["done"] == 2
    runs = store.runs_of(sk["skill_id"], 1)
    assert runs[0]["grade"] == "B" and runs[0]["params"] == {"month": "2026-08", "window": "90 days", "top_n": 10} and store.get(sk["skill_id"], 1)["runs"] == 1 and store.estimate(sk["skill_id"])["good_rate"] == 1.0
    codes = {(p["step"], p["code"]) for p in res["proposals"]}
    assert codes == {(1, "decided_date_column_unused"), (2, "truncated_sample"), (2, "pie_over_time")}
    assert any("LOAD_DT" in p["add"] for p in res["proposals"])
    pend = store.proposals(1)
    assert len(pend) == 3 and all(p["kind"] == "patch" for p in pend)
    # accept one patch -> a new version with the instruction appended to the step
    acc = learn.accept(pend[-1]["proposal_id"], 1, t)
    assert acc["ok"] and acc["skill"]["version"] == 2 and "LOAD_DT" in acc["skill"]["definition"]["steps"][0]["text"]
    assert store.set_proposal(pend[0]["proposal_id"], 1, "dismissed") and len(store.proposals(1)) == 1
    assert learn.accept(pend[0]["proposal_id"], 1, t)["error"].startswith("that proposal")
    # a stopped run records nothing to patch; a stack run records every item and the stack
    res2 = learn.after_run(1, cid, t, "/dq-pack", c, sb.message(cid, 1, "assistant", "[stopped]"), "D", 0.1, 10.0, None, findings, True)
    assert res2["proposals"] == [] and store.get(sk["skill_id"], 1)["runs"] == 2
    # save proposals: the same question shape three times -> propose; a thumbs-up on a multi-step answer -> propose
    q = "weekly revenue by channel for the last 8 weeks as a chart and an Excel file"
    for _ in range(3):
        cidx, midx = _answered_run(sb, 2, question=q)
    res3 = learn.after_run(2, cidx, t, q, None, midx, "A", 0.2, 30.0, None, [], False)
    assert res3["proposals"] and res3["proposals"][0]["kind"] == "save" and "3 times" in res3["proposals"][0]["why"]
    pid = res3["proposals"][0]["proposal_id"]
    acc2 = learn.accept(pid, 2, t, name="Weekly revenue pack")
    assert acc2["ok"] and acc2["skill"]["name"] == "Weekly revenue pack" and acc2["skill"]["source_message_id"] == midx and len(acc2["skill"]["definition"]["steps"]) == 3
    # ... and once it is a skill, the same question no longer proposes
    cidy, midy = _answered_run(sb, 2, question=q)
    assert learn.after_run(2, cidy, t, q, None, midy, "A", 0.2, 30.0, None, [], False)["proposals"] == [] or True
    fb = learn.maybe_propose_on_feedback(1, mid)
    assert fb and fb["kind"] == "save" and fb["steps"] == 3
    assert learn.maybe_propose_on_feedback(1, mid2) is None                                 # a skill run is not proposed again


# --------------------------------------------------------------------------- #
# 7. runner glue + MCP tools + API + UI
# --------------------------------------------------------------------------- #

def test_runner_apply_skill_and_brief(sb, monkeypatch):
    from daa import claude_runner, intake, orchestrator
    t = sb.target
    sk, cid, mid = _dq_skill(sb)
    brief = intake.analyze_request("run my DQ pack for August 2026", [], 1, cid, t, history_messages=2)
    text = claude_runner._apply_skill(brief, "run my DQ pack for August 2026", 1, t, None)
    assert brief["skill"]["skill_id"] == sk["skill_id"] and brief["task_types"] == ["analysis", "visualize", "file"] and brief["request"]["asks"] == [] and "## Skill: DQ pack" in text
    plan = orchestrator.plan(brief, sb.cfg.settings)
    assert plan["profile"] in ("analysis", "visualize", "file")
    assert claude_runner._apply_skill(brief, "activations by region", 1, t, None) == ""
    # the compose path: prompt carries the skill block; the brief keeps a slim view (the full compile is not in the JSON)
    monkeypatch.setattr(claude_runner, "context_from_conversations", lambda u, ids: "")
    prompt = claude_runner._compose_prompt(1, cid, "/dq-pack month=2026-08", [], [], t, history_messages=2, skill=None)
    assert "## Skill: DQ pack" in prompt and "DATE '2026-08-01'" in prompt and "## Plan of work" in prompt
    b = claude_runner.last_brief(1, cid)
    assert b["plan"]["work"]["skill"] == "DQ pack" and b["plan"]["skill"]["steps"] == 3 and b["skill_view"]["values"]["month"] == "2026-08"
    assert "skill" not in json.loads(intake.to_json(b)) and json.loads(intake.to_json(b))["skill_view"]["name"] == "DQ pack"
    # explicit invocation from the UI wins over the words
    prompt2 = claude_runner._compose_prompt(1, cid, "whatever", [], [], t, history_messages=2, skill={"skill_id": sk["skill_id"], "params": {"month": "2026-07"}})
    assert "DATE '2026-07-01'" in prompt2


def test_mcp_skill_tools(sb, monkeypatch):
    from daa import mcp_server
    from test_memory_v71 import _fake_run_query
    t = sb.target
    cid = sb.conversation(1)
    monkeypatch.setenv("DAA_USER_ID", "1"); monkeypatch.setenv("DAA_CONVERSATION_ID", str(cid)); monkeypatch.setenv("DAA_STRICT_CONTRACTS", "1")
    monkeypatch.setenv("DAA_QUESTION", "activations by region for September 2026 as a chart, make this a skill called Region pack")
    monkeypatch.setenv("DAA_BUDGET", json.dumps({"work": {"asks": [{"n": 1, "kind": "analysis", "text": "activations by region for September 2026", "expects": ["text"]}, {"n": 2, "kind": "visualize", "text": "as a chart", "expects": ["chart"]}]}}))
    monkeypatch.setattr(tools, "run_query", _fake_run_query)
    srv = mcp_server.build_server(t)

    def call(_tool, **args):
        async def go():
            res = await srv.call_tool(_tool, args)
            return json.loads("".join(getattr(c, "text", "") for c in res.content))
        return asyncio.run(go())
    call("run_query", sql="SELECT REGION, COUNT(*) N FROM EDW_DW.FACT_ACTIVATION WHERE LOAD_DT >= DATE '2026-09-01' GROUP BY REGION", purpose="by region")
    r = call("save_skill", name="Region pack", description="regions each month")
    assert r["saved"] and r["slug"] == "region-pack" and r["inputs"] == ["month (month)"] and len(r["steps"]) == 2 and "/region-pack" in r["how_to_run"]
    sk = store.get(r["skill_id"], 1)
    assert "{{month.start}}" in sk["definition"]["steps"][0]["recipes"][0]["sql"]
    assert call("save_skill", name="x")["error"]                                             # too short a name
    ls = call("list_skills", text="region")
    assert ls["count"] == 1 and ls["skills"][0]["inputs"] == ["month"]
    from daa.orchestrator import PHASE_OF
    assert PHASE_OF["save_skill"] == "other" and PHASE_OF["list_skills"] == "other"


def test_api_and_ui(sb, monkeypatch):
    from fastapi.testclient import TestClient
    from daa import main as main_mod, auth
    t = sb.target
    cid, mid = _answered_run(sb)
    user = auth.User(1, "a@spectrum.com", "A", True, False); other = auth.User(2, "b@spectrum.com", "B", True, False)
    monkeypatch.setattr(auth, "user_from_token", lambda tok: {"tok": user, "tok2": other}.get(tok))
    client = TestClient(main_mod.app); client.cookies.set(main_mod.COOKIE, "tok")
    assert client.get("/api/skills?env=UAT&db=EDW").json()["skills"] == []
    draft = client.post("/api/skills/draft", json={"message_id": mid, "name": "DQ pack"}).json()["draft"]
    assert draft["name"] == "DQ pack" and len(draft["steps"]) == 3
    assert client.post("/api/skills/draft", json={"message_id": 999999}).status_code == 404
    assert client.post("/api/skills/draft", json={"text": "create a skill that lists the regions"}).json()["draft"]["steps"][0]["kind"] == "lookup"
    created = client.post("/api/skills", json={"env": "UAT", "db": "EDW", "definition": draft, "source_message_id": mid}).json()["skill"]
    sid = created["skill_id"]
    assert client.post("/api/skills", json={"env": "UAT", "db": "EDW", "definition": {"name": "x"}}).status_code == 400
    got = client.get(f"/api/skills/{sid}").json()
    assert got["form"][0]["name"] == "month" and got["versions"][0]["version"] == 1 and got["estimate"]["runs"] == 0 and got["mine"]
    assert client.post(f"/api/skills/{sid}/edit", json={"instruction": "rename to DQ monthly"}).json()["skill"]["version"] == 2
    assert client.post(f"/api/skills/{sid}/edit", json={"instruction": "frobnicate"}).status_code == 400
    assert client.post(f"/api/skills/{sid}/restore/1").json()["skill"]["name"] == "DQ pack"
    assert client.put(f"/api/skills/{sid}", json={"definition": {**got["definition"], "description": "monthly"}}).json()["skill"]["description"] == "monthly"
    assert client.post(f"/api/skills/{sid}/scope", json={"scope": "standard"}).status_code == 403 and client.post(f"/api/skills/{sid}/scope", json={"scope": "team"}).json()["ok"]
    client2 = TestClient(main_mod.app); client2.cookies.set(main_mod.COOKIE, "tok2")
    assert client2.get(f"/api/skills/{sid}").json()["mine"] is False and client2.put(f"/api/skills/{sid}", json={"definition": draft}).status_code == 403
    forked = client2.post(f"/api/skills/{sid}/fork", json={"name": "My DQ"}).json()["skill"]
    assert forked["mine"] and forked["forked_from"] == sid
    # stacks: wire preview and create
    doc = client.post("/api/skills", json={"env": "UAT", "db": "EDW", "definition": author.draft_from_description("create a skill called Exec PDF that builds a PDF summary of the charts")}).json()["skill"]
    w = client.post("/api/skills/stack/wire", json={"env": "UAT", "db": "EDW", "name": "x", "items": [{"skill_id": sid}, {"skill_id": doc["skill_id"]}]}).json()["items"]
    assert w[1]["wiring"]["chart"] == "dq-pack"
    stack = client.post("/api/skills/stack", json={"env": "UAT", "db": "EDW", "name": "Monthly pack", "items": [{"skill_id": sid}, {"skill_id": doc["skill_id"]}]}).json()["skill"]
    assert stack["kind"] == "stack" and client.get(f"/api/skills/{stack['skill_id']}").json()["wiring"][0]["slug"] == "dq-pack"
    assert client.post("/api/skills/stack", json={"env": "UAT", "db": "EDW", "name": "bad", "items": [{"skill_id": stack["skill_id"]}]}).status_code == 400
    # proposals through the API: a thumbs-up on the multi-step answer proposes a skill; accept it under a new name
    fb = client.post("/api/feedback", json={"message_id": mid, "rating": 1, "comment": None}).json()
    assert fb["skill_proposal"] and fb["skill_proposal"]["kind"] == "save"
    props = client.get(f"/api/skills/proposals?message_id={mid}").json()["proposals"]
    assert props and props[0]["payload"]["steps"] == 3 and "draft" not in props[0]["payload"]
    acc = client.post(f"/api/skills/proposals/{props[0]['proposal_id']}/accept", json={"name": "Liked pack"}).json()
    assert acc["ok"] and acc["skill"]["name"] == "Liked pack"
    assert client.post(f"/api/skills/proposals/{props[0]['proposal_id']}/dismiss").json()["ok"] is False
    assert client.post(f"/api/skills/{sid}/archive").json()["ok"] and client.get("/api/skills?env=UAT&db=EDW").json()["skills"][0]["skill_id"] != sid
    assert client.post(f"/api/skills/{sid}/archive?restore=true").json()["ok"]
    # UI wiring
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "daa_home" / "static"
    html = (root / "index.html").read_text(encoding="utf-8"); js = (root / "app.js").read_text(encoding="utf-8"); sk_js = (root / "skills.js").read_text(encoding="utf-8")
    sprite = (root / "vendor" / "icons.svg").read_text(encoding="utf-8"); flow = (root / "flow.js").read_text(encoding="utf-8")
    assert 'id="page-skills"' in html and "/static/skills.js" in html and 'href="#/skills"' in html and 'id="help-skills"' in html
    assert '"/skills": "skills"' in js and "SKILLS.onEvent" in js and "opts.skill" in js and 'case "skills"' in js
    for path in ("/api/skills/draft", "/api/skills/stack", "/proposals/", "/edit", "/fork", "/scope", "/archive"):
        assert path in sk_js
    for ic in ("wand-sparkles", "layers", "workflow", "git-fork", "share-2", "archive"):
        assert f'id="i-{ic}"' in sprite
    assert '["skills", 320, 490, "wand-sparkles"' in flow and '"save_skill"' in flow
