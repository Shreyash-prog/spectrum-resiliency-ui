"""v7.6 skills -- "skills that stay true":
  matching safety      a phrase / trigger / prefix match asks before running; triggers are the owner's; archived and
                       cross-target private skills never run; a mistyped /slug is said, not silently a plain question
  templatization       months / tables / text keep the run's value as EXAMPLE (no default); per-turn detection with
                       carry-over; qualified table names templatized; relative defaults stay symbolic
  validation           quality bar None unless set; lint warnings (unused inputs, literals left, steps without SQL);
                       recipes are checked against the SQL guard before a save; an input still referenced cannot be removed
  fidelity loop        after a run: recipes ran as saved / rewritten / skipped, recorded on the run, a replacement
                       proposed from a graded run and accepted into a new version
  honest records       inside a stack an item's cost is NULL (the stack carries it); the estimate uses standalone runs only
  sharing              another person sees the shared view (no notes, no raw question); the share preview; user-scope
                       decisions stay out of drafts; admin actions are on the record as version notes
  stacks               archived items refused, typed values win over an item's saved values, problems surfaced
  history              versions pruned past 30 (v1 and restore/fork points kept); proposals expire after 60 days
  API                  preview, share-preview, versions/{v}
"""
from __future__ import annotations

import json

import pytest

from daa import catalog, datasets, discovery, evaluation, memory
from daa.skills import author, invoke, learn, model, params as P, stacks, store
from conftest import make_config
from sqlite_sandbox import Sandbox
from test_discovery_v70 import _cat
from test_skills_v731 import SQL_A, SQL_B, SQL_C, _three_turns, _turn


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
    box.user(1, "a@spectrum.com", "Ana"); box.user(2, "b@spectrum.com", "Ben"); box.user(3, "c@spectrum.com", "Cy", role="ADMIN")
    return box


def _skill(sb, user_id=1, name="DQ pack", triggers=("dq pack",)):
    cid, (m1, m2, m3) = _three_turns(sb, user_id)
    d = author.draft_from_run(m3, user_id, name=name, include=[m1, m2])
    d["triggers"] = list(triggers)
    return store.create(user_id, sb.target, d, source_message_id=m3), (cid, m1, m2, m3)


# --------------------------------------------------------------------------- #
# 1. matching safety
# --------------------------------------------------------------------------- #

def test_detect_confirms_guesses_and_refuses_what_must_not_run(sb):
    sk, _ = _skill(sb)
    t = sb.target
    # exact slash: runs at once; a unique prefix of 3+ letters: asks first; shorter: nothing
    assert invoke.detect("/dq-pack for 2026-08", 1, t)["confirm"] is False
    pre = invoke.detect("/dq-p for 2026-08", 1, t)
    assert pre and pre["confirm"] is True and pre["skill"]["skill_id"] == sk["skill_id"]
    assert invoke.detect("/dq", 1, t) is None
    # the owner's trigger asks first; another person's message never hits someone else's trigger, even on a shared skill
    assert invoke.detect("dq pack please", 1, t)["confirm"] is True
    store.set_scope(sk["skill_id"], 1, "team")
    assert invoke.detect("dq pack please", 2, t) is None
    # ...but the shared skill runs for them by slash and by name
    assert invoke.detect("/dq-pack", 2, t)["skill"]["skill_id"] == sk["skill_id"]
    assert invoke.detect("run my skill DQ pack", 2, t)["skill"]["skill_id"] == sk["skill_id"]
    # explicit none: nothing; explicit on an archived skill: nothing; a private skill of another database: nothing
    assert invoke.detect("/dq-pack", 1, t, explicit={"none": True}) is None
    store.archive(sk["skill_id"], 1)
    assert invoke.detect("/dq-pack", 1, t) is None and invoke.detect("x", 1, t, explicit={"skill_id": sk["skill_id"]}) is None
    store.archive(sk["skill_id"], 1, archived=False); store.set_scope(sk["skill_id"], 1, "private")
    assert invoke.detect("x", 1, sb.cfg.target("UAT", "ODS"), explicit={"skill_id": sk["skill_id"]}) is None


def test_runner_confirms_or_names_the_problem(sb):
    from daa import claude_runner as cr
    sk, _ = _skill(sb)
    brief = {"constraints": {}, "task_types": ["analysis"], "request": {}}
    assert cr._apply_skill(brief, "dq pack for August 2026", 1, sb.target, None) == ""
    assert brief["skill_confirm"]["skill_id"] == sk["skill_id"] and brief["skill_confirm"]["name"] == "DQ pack" and "skill" not in brief
    brief = {"constraints": {}, "task_types": ["analysis"], "request": {}}
    assert cr._apply_skill(brief, "/dq-pak for August 2026", 1, sb.target, None) == ""
    assert brief["skill_problem"].startswith("No skill /dq-pak")
    brief = {"constraints": {}, "task_types": ["analysis"], "request": {}}
    assert cr._apply_skill(brief, "/dq-pack for August 2026", 1, sb.target, None)
    assert brief["skill"]["skill_id"] == sk["skill_id"] and "skill_confirm" not in brief
    # the compiled inputs became critique constraints
    assert "2026-08" in brief["constraints"].get("dates_mentioned", []) and brief["constraints"].get("top_n") == 10


# --------------------------------------------------------------------------- #
# 2. templatization fidelity
# --------------------------------------------------------------------------- #

def test_examples_not_defaults_and_relative_defaults():
    prm = P.detect("Profile EDW_DW.FACT_SALES for September 2026, top 10 regions")
    by = {p["name"]: p for p in prm}
    assert by["month"]["default"] is None and by["month"]["example"] == "2026-09"
    assert by["table"]["default"] is None and by["table"]["example"] == "EDW_DW.FACT_SALES"
    assert by["top_n"]["default"] == 10
    p = P.normalize_param({"name": "month", "type": "month", "default": "last month"})
    assert p["default"] == "last month"
    values, missing, errors = P.resolve([p], {})
    assert not missing and not errors and len(values["month"]) == 7
    # a qualified table is templatized whole, string literals untouched, other tables untouched
    t = P.templatize_sql("SELECT COUNT(*) FROM EDW_DW.FACT_SALES f JOIN EDW_DW.FACT_SALES_X x ON 1=1 WHERE note = 'FACT_SALES'", prm, {"table": "EDW_DW.FACT_SALES"})
    assert t == "SELECT COUNT(*) FROM {{table}} f JOIN EDW_DW.FACT_SALES_X x ON 1=1 WHERE note = 'FACT_SALES'"


def test_draft_templatizes_per_turn_with_carry_over_and_examples(sb):
    cid = sb.conversation(1)
    m1 = _turn(sb, cid, 1, "How many activations for September 2026?", [{"kind": "analysis", "text": "count activations for September 2026"}], [SQL_A], [{"type": "text", "text": "ok"}])
    sql_oct = SQL_A.replace("2026-09-01", "2026-10-01").replace("2026-10-01' ", "2026-11-01' ").replace("DATE '2026-10-01' AND", "DATE '2026-10-01' AND")
    sql_oct = "SELECT COUNT(*) N, COUNT(DISTINCT ACCT_ID) A FROM EDW_DW.FACT_ACTIVATION WHERE LOAD_DT >= DATE '2026-10-01' AND LOAD_DT < DATE '2026-11-01'"
    m2 = _turn(sb, cid, 1, "And the same for October 2026", [{"kind": "analysis", "text": "the same for October 2026"}], [sql_oct], [{"type": "text", "text": "ok"}])
    m3 = _turn(sb, cid, 1, "Now by region, top 5", [{"kind": "analysis", "text": "by region, top 5"}],
               ["SELECT REGION_KEY, COUNT(*) N FROM EDW_DW.FACT_ACTIVATION WHERE LOAD_DT >= DATE '2026-10-01' AND LOAD_DT < DATE '2026-11-01' GROUP BY REGION_KEY ORDER BY N DESC FETCH FIRST 5 ROWS ONLY"],
               [{"type": "text", "text": "ok"}])
    d = author.draft_from_run(m3, 1, include=[m1, m2])
    names = [p["name"] for p in d["params"]]
    assert names.count("month") == 1 and "top_n" in names
    # each turn's recipe lost ITS month (September in turn 1, October in turn 2); turn 3 inherited October by carry-over
    assert "{{month.start}}" in d["steps"][0]["recipes"][0]["sql"] and "2026-09" not in d["steps"][0]["recipes"][0]["sql"]
    assert "{{month.start}}" in d["steps"][1]["recipes"][0]["sql"] and "2026-10" not in d["steps"][1]["recipes"][0]["sql"]
    assert "{{month.start}}" in d["steps"][2]["recipes"][0]["sql"] and "{{top_n}}" in d["steps"][2]["recipes"][0]["sql"]
    month = next(p for p in d["params"] if p["name"] == "month")
    assert month["default"] is None and month["example"] == "2026-09"
    assert d["quality"]["min_grade"] is None                    # Q2: no bar unless the author sets one
    assert d["meta"]["warnings"] == [] and d["meta"]["no_recipes"] == []


def test_no_conversation_wide_sql_fallback_and_user_decisions_stay_out(sb):
    cid = sb.conversation(1)
    m1 = _turn(sb, cid, 1, "How many activations for September 2026?", [{"kind": "analysis", "text": "count"}], [SQL_A], [{"type": "text", "text": "ok"}])
    sb.message(cid, 1, "user", "Thanks, and what day is it?", json.dumps({"task_types": ["lookup"], "constraints": {}, "request": {"asks": [{"n": 1, "kind": "lookup", "text": "what day is it"}]}}))
    m2 = sb.message(cid, 1, "assistant", json.dumps([{"type": "text", "text": "Tuesday."}]))        # no SQL linked
    memory.decide(1, None, sb.target, "format", "xlsx", "remember", scope="user")
    memory.decide(1, cid, sb.target, "date column", "LOAD_DT", "answer", message_id=m1)
    d = author.draft_from_run(m2, 1)
    assert d["steps"][0]["recipes"] == [] and d["meta"]["no_recipes"] == [m2]          # SQL_A was NOT borrowed from the other turn
    assert any("no recipe" in w for w in d["meta"]["warnings"])
    assert [x["k"] for x in d["decisions"]] == ["date column"]                      # the user-scope habit stays out
    assert {"k": "format", "v": "xlsx"} in author.turns_of(m2, 1)["earlier_decisions"]     # ...but the scope picker still lists it


# --------------------------------------------------------------------------- #
# 3. validation: lint, guard at save, referenced inputs
# --------------------------------------------------------------------------- #

def test_lint_guard_recipes_and_remove_referenced_input(sb):
    d = model.new_definition("Lit pack")
    d["params"] = [{"name": "month", "type": "month", "required": True}, {"name": "unused", "type": "text", "required": True}]
    d["steps"] = [{"text": "Count rows for {{month}}", "kind": "analysis", "recipes": [{"sql": "SELECT COUNT(*) FROM EDW_DW.FACT_ACTIVATION WHERE LOAD_DT >= DATE '2026-09-01'"}]},
                  {"text": "Chart it", "kind": "visualize"}]
    v = model.validate(d)
    assert v["quality"]["min_grade"] is None
    w = model.lint(v)
    assert any("unused is not used" in x for x in w) and any("literal '2026-09-01'" in x for x in w) and any("step 2 (visualize) has no recipe" in x for x in w)
    assert model.steps_using(v, "month") == [1] and model.steps_using(v, "unused") == []
    with pytest.raises(model.SkillError, match="still used by step 1"):
        author.apply_edit(v, "remove the input month")
    v2, note = author.apply_edit(v, "remove the input unused")
    assert "input unused removed" in note
    # a placeholder with no input is a plain error
    bad = json.loads(json.dumps(v)); bad["params"] = []
    with pytest.raises(model.SkillError, match="no input named month"):
        model.validate(bad)
    # the SQL guard on recipes: a schema outside the target, or a non-SELECT hidden behind a placeholder, is refused before a save
    g = json.loads(json.dumps(v2)); g["steps"][0]["recipes"] = [{"sql": "SELECT * FROM HR.EMPLOYEES WHERE d >= {{month.start}}"}]
    probs = model.guard_recipes(model.validate(g), sb.target)
    assert probs and "step 1 recipe 1" in probs[0]
    assert model.guard_recipes(v2, sb.target) == []
    # the recipe shape check: an input value cannot smuggle a second statement (coerce refuses it)
    assert P.coerce({"type": "text"}, "x'; DROP TABLE t")[1]


def test_api_save_refuses_guard_failures_and_returns_warnings(sb, monkeypatch):
    from fastapi.testclient import TestClient
    from daa import main as main_mod, auth
    user = auth.User(1, "a@spectrum.com", "A", True, False)
    monkeypatch.setattr(auth, "user_from_token", lambda tok: user if tok == "tok" else None)
    client = TestClient(main_mod.app); client.cookies.set(main_mod.COOKIE, "tok")
    d = model.new_definition("Guarded")
    d["steps"] = [{"text": "Count", "kind": "analysis", "recipes": [{"sql": "SELECT COUNT(*) FROM HR.SECRETS"}]}]
    r = client.post("/api/skills", json={"env": "UAT", "db": "EDW", "definition": d})
    assert r.status_code == 400 and "SQL guard" in r.json()["detail"]
    d["steps"][0]["recipes"] = [{"sql": "SELECT COUNT(*) FROM EDW_DW.FACT_ACTIVATION WHERE LOAD_DT >= DATE '2026-09-01'"}]
    r = client.post("/api/skills", json={"env": "UAT", "db": "EDW", "definition": d}).json()
    assert r["ok"] and any("literal" in w for w in r["warnings"])
    # refine/validate with the target returns both lists; without it only warnings
    r2 = client.post("/api/skills/draft/refine", json={"definition": d, "action": "validate", "env": "UAT", "db": "EDW"}).json()
    assert r2["problems"] == [] and r2["warnings"]
    d["steps"][0]["recipes"] = [{"sql": "SELECT COUNT(*) FROM HR.SECRETS"}]
    r3 = client.post("/api/skills/draft/refine", json={"definition": d, "action": "validate", "env": "UAT", "db": "EDW"}).json()
    assert r3["problems"] and "problems" not in client.post("/api/skills/draft/refine", json={"definition": d, "action": "validate"}).json()
    # the detail carries the owner's warnings; PUT re-checks the guard
    sid = r["skill"]["skill_id"]
    assert client.get(f"/api/skills/{sid}").json()["warnings"]
    assert client.put(f"/api/skills/{sid}", json={"definition": d}).status_code == 400


# --------------------------------------------------------------------------- #
# 4. the fidelity loop and honest run records
# --------------------------------------------------------------------------- #

def test_sql_shape_and_recipe_fidelity(sb):
    assert learn.sql_shape("select a,b from t where x = 'v' and n = 10") == learn.sql_shape("SELECT a, b\n  FROM t WHERE x = 'other' AND n = 99 -- note")
    assert learn.sql_shape("select a from t") != learn.sql_shape("select a, c from t")
    sk, _ = _skill(sb)
    c = invoke.compile(sk, {"month": "2026-08", "name": "West"}, 1, sb.target)
    ran = [{"sql": c["steps"][0]["recipes"][0]["sql"], "status": "OK"},                                      # step 1 as saved (different values is fine)
           {"sql": "SELECT r.REGION_NAME, SUM(1) N FROM EDW_DW.FACT_ACTIVATION f JOIN EDW_DW.DIM_REGION r ON r.REGION_KEY = f.REGION_KEY WHERE f.LOAD_DT >= DATE '2026-08-01' AND f.LOAD_DT < DATE '2026-09-01' AND r.REGION_NAME = 'West' GROUP BY r.REGION_NAME FETCH FIRST 10 ROWS ONLY", "status": "OK"},   # step 2 rewritten
           {"sql": "SELECT 1 FROM DUAL", "status": "GUARD_BLOCKED"}]
    fid = learn.recipe_fidelity(c, ran)
    assert (fid["recipes_total"], fid["recipes_used"], fid["recipes_rewritten"], fid["recipes_skipped"]) == (3, 1, 1, 1)
    assert learn.fidelity_text(fid) == "ran 1 of 3 saved recipes as saved, 1 rewritten, 1 not run"
    # a graded run proposes replacing the rewritten recipe -- templatized back with the run's inputs
    props = learn.recipe_patches(c, fid, "A")
    assert len(props) == 1 and props[0]["step"] == 2 and props[0]["code"] == "recipe_rewritten" and "{{month.start}}" in props[0]["to"] and "{{name}}" in props[0]["to"] and "2026-08" not in props[0]["to"]
    assert learn.recipe_patches(c, fid, "C") == []
    # the replacement is refused when it would drop an input the saved recipe used (here: name and top_n)
    fid2 = {"detail": [{"step": 2, "recipe": 0, "status": "rewritten", "ran_sql": "SELECT COUNT(*) FROM EDW_DW.FACT_ACTIVATION WHERE LOAD_DT >= DATE '2026-08-01' AND LOAD_DT < DATE '2026-09-01'"}]}
    assert learn.recipe_patches(c, fid2, "A") == []


def test_after_run_records_fidelity_and_accepts_recipe_patch(sb):
    sk, (cid, m1, m2, m3) = _skill(sb)
    c = invoke.compile(sk, {"month": "2026-08", "name": "West"}, 1, sb.target)
    sb.message(cid, 1, "user", "/dq-pack month=2026-08", None)
    mid = sb.message(cid, 1, "assistant", json.dumps([{"type": "text", "text": "done"}]))
    ran = [{"sql": c["steps"][0]["recipes"][0]["sql"], "status": "OK"},
           {"sql": "SELECT r.REGION_NAME, COUNT(*) N FROM EDW_DW.FACT_ACTIVATION f JOIN EDW_DW.DIM_REGION r ON r.REGION_KEY = f.REGION_KEY WHERE f.LOAD_DT >= DATE '2026-08-01' AND f.LOAD_DT < DATE '2026-09-01' AND r.REGION_NAME = 'West' GROUP BY r.REGION_NAME FETCH FIRST 10 ROWS ONLY", "status": "OK"}]
    res = learn.after_run(1, cid, sb.target, "/dq-pack", c, mid, "A", 0.12, 40.0, None, [], False, sqls=ran)
    assert res["fidelity"]["recipes_used"] == 1 and res["fidelity"]["recipes_rewritten"] == 1 and "rewritten" in res["fidelity_text"]
    runs = store.runs_of(sk["skill_id"], 1)
    assert runs[0]["params"]["_recipes"] == {"used": 1, "total": 3, "rewritten": 1} and runs[0]["params"]["month"] == "2026-08" and runs[0]["cost_usd"] == 0.12
    prop = next(p for p in res["proposals"] if p.get("code") == "recipe_rewritten")
    acc = learn.accept(prop["proposal_id"], 1, sb.target)
    assert acc["ok"] and acc["skill"]["version"] == 2
    new_sql = acc["skill"]["definition"]["steps"][1]["recipes"][0]["sql"]
    assert "{{month.start}}" in new_sql and "{{name}}" in new_sql and "FETCH FIRST {{top_n}}" in new_sql and "CHNL_CD" not in new_sql
    assert store.versions(sk["skill_id"], 1)[0]["note"].startswith("step 2: recipe 1 replaced")
    # a skill-run answer never seeds a "save as skill" proposal
    assert store.is_skill_question(mid)
    res2 = learn.after_run(1, cid, sb.target, "/dq-pack", None, mid, "A", 0.1, 10.0, None, [], False, sqls=[])
    assert res2["proposals"] == []


def test_stack_items_carry_null_cost_and_estimate_ignores_them(sb):
    sk, (cid, *_rest) = _skill(sb)
    sk2, _ = _skill(sb, name="Trend", triggers=())
    d = model.new_definition("Release pack", kind="stack")
    d["items"] = [{"skill_id": sk["skill_id"], "condition": "always"}, {"skill_id": sk2["skill_id"], "condition": "always", "params": {"month": "2026-07"}}]
    d = stacks.validate_stack(d, 1)
    st = store.create(1, sb.target, d, note="stack")
    c = invoke.compile(st, {"month": "2026-08"}, 1, sb.target)
    assert c["kind"] == "stack" and c["errors"] == []
    # typed values win over an item's saved values (the item's saved month was a default for when nothing is typed)
    item2_sql = " ".join(r["sql"] for s in c["steps"] if s.get("skill_name") == "Trend" for r in s["recipes"])
    assert "2026-08-01" in item2_sql and "2026-07" not in item2_sql
    c_default = invoke.compile(st, {}, 1, sb.target)              # nothing typed: the item's saved month is its default
    assert "2026-07-01" in " ".join(r["sql"] for s in c_default["steps"] if s.get("skill_name") == "Trend" for r in s["recipes"])
    mid = sb.message(cid, 1, "assistant", json.dumps([{"type": "text", "text": "done"}]))
    res = learn.after_run(1, cid, sb.target, "/release-pack", c, mid, "B", 0.5, 120.0, None, [], False, sqls=[])
    r_item, r_stack = store.runs_of(sk["skill_id"], 1)[0], store.runs_of(st["skill_id"], 1)[0]
    assert r_item["cost_usd"] is None and r_item["elapsed_sec"] is None and r_item["stack_id"] == st["skill_id"] and r_stack["cost_usd"] == 0.5 and r_stack["stack_id"] is None
    assert store.estimate(sk["skill_id"]) == {"runs": 0} and store.estimate(st["skill_id"])["runs"] == 1
    # an archived item stops the stack with a plain sentence; typed values win over item values
    store.archive(sk2["skill_id"], 1)
    with pytest.raises(model.SkillError, match="archived"):
        invoke.compile(st, {}, 1, sb.target)
    store.archive(sk2["skill_id"], 1, archived=False)
    w = stacks.wire(d["items"], 1)
    assert all(x["pinned_ok"] for x in w) and not any(x["archived"] for x in w)


# --------------------------------------------------------------------------- #
# 5. sharing, admin record, history bounds
# --------------------------------------------------------------------------- #

def test_shared_view_share_preview_and_admin_notes(sb):
    sk, _ = _skill(sb)
    d = sk["definition"]
    assert d["notes"].startswith("learned from message") and d["description"].startswith("Learned from")
    store.set_scope(sk["skill_id"], 1, "team")
    other = store.get(sk["skill_id"], 2)
    assert other["definition"]["notes"] == "" and other["definition"]["description"] == "" and other["description"] == ""
    assert other["definition"]["steps"] == d["steps"]                                   # the skill itself is intact
    assert store.list_for(2, sb.target)[0]["description"] == "" and store.list_for(1, sb.target)[0]["description"].startswith("Learned from")
    pv = store.share_preview(sk["skill_id"], 1)
    assert "your drafting notes" in pv["hidden"] and "the original question in the description" in pv["hidden"] and pv["view"]["notes"] == ""
    assert store.share_preview(sk["skill_id"], 2) is not None                            # visible, though the API refuses non-owners
    # an admin's scope change and archive are on the record; the owner's own are not
    v0 = store.get(sk["skill_id"], 1)["version"]
    assert store.set_scope(sk["skill_id"], 3, "standard", is_admin=True)
    vs = store.versions(sk["skill_id"], 1)
    assert vs[0]["version"] == v0 + 1 and "by admin (user 3)" in vs[0]["note"] and "team -> standard" in vs[0]["note"]
    assert store.archive(sk["skill_id"], 3, is_admin=True) and "archived by admin" in store.versions(sk["skill_id"], 1)[0]["note"]
    assert store.set_scope(sk["skill_id"], 3, "standard", is_admin=True) and store.versions(sk["skill_id"], 1)[0]["note"].startswith("archived")     # no change, no row


def test_versions_pruned_and_proposals_expire(sb):
    sk, (cid, m1, m2, m3) = _skill(sb)
    for i in range(40):
        d2, _ = author.apply_edit(store.get(sk["skill_id"], 1)["definition"], f"rename to Pack {i}")
        store.update_definition(sk["skill_id"], 1, d2)
        if i == 5:
            store.restore(sk["skill_id"], 1, 3)                 # a restore point (change_kind restored) survives pruning
    vs = [v["version"] for v in store.versions(sk["skill_id"], 1)]
    assert len(vs) <= store.MAX_VERSIONS + 2 and 1 in vs and max(vs) == 42
    kinds = {v["version"]: v["change_kind"] for v in store.versions(sk["skill_id"], 1)}
    assert "restored" in kinds.values() and 2 not in vs           # an ordinary old edit is gone, v1 and the restore stay
    # proposals: an old pending one is dismissed when the person's proposals are listed
    pid = store.add_proposal(1, "save", m3, {"why": "x", "draft": {"name": "x"}, "fingerprint": "a b c"})
    from daa import db
    with db.app_conn() as conn:
        db.execute(conn, "UPDATE daa_skill_proposals SET created_at = '2020-01-01 00:00:00' WHERE proposal_id = :p", {"p": pid})
    assert store.proposals(1) == [] and store.proposals(1, status="dismissed")[0]["proposal_id"] == pid


def test_period_blind_recurrence_and_pending_dedupe(sb):
    from daa import knowledge
    fp_sep = knowledge.question_fingerprint("How many activations did we load for September 2026?")
    fp_oct = knowledge.question_fingerprint("How many activations did we load for October 2026?")
    assert fp_sep != fp_oct and store.period_blind(fp_sep) == store.period_blind(fp_oct)
    cid = sb.conversation(1)
    for q in ("How many activations did we load for September 2026?", "How many activations did we load for October 2026?", "how many activations did we load for Aug 2026", "how many accounts did we load for Aug 2026"):
        sb.message(cid, 1, "user", q, None)
    assert store.recurrence(1, sb.target, fp_sep) == 3
    assert not store.has_pending_save(1, fp_sep)
    store.add_proposal(1, "save", 1, {"why": "x", "draft": {"name": "x"}, "fingerprint": fp_oct})
    assert store.has_pending_save(1, fp_sep)


# --------------------------------------------------------------------------- #
# 6. API: preview, share-preview, versions
# --------------------------------------------------------------------------- #

def test_api_preview_share_and_versions(sb, monkeypatch):
    from fastapi.testclient import TestClient
    from daa import main as main_mod, auth
    sk, _ = _skill(sb)
    user = auth.User(1, "a@spectrum.com", "A", True, False); other = auth.User(2, "b@spectrum.com", "B", True, False)
    monkeypatch.setattr(auth, "user_from_token", lambda tok: {"tok": user, "tok2": other}.get(tok))
    client = TestClient(main_mod.app); client.cookies.set(main_mod.COOKIE, "tok")
    client2 = TestClient(main_mod.app); client2.cookies.set(main_mod.COOKIE, "tok2")
    sid = sk["skill_id"]
    pv = client.post(f"/api/skills/{sid}/preview", json={"params": {"month": "2026-08"}}).json()
    assert pv["values"]["month"] == "2026-08" and "name" in pv["missing"] and pv["steps"][0]["recipes"][0]["sql"].count("2026-08-01") == 1
    assert pv["budget"]["max_turns"] and "Quality bar" not in pv["prompt"]
    assert client.post(f"/api/skills/{sid}/preview", json={"params": {}, "env": "UAT", "db": "ODS"}).status_code == 400     # private: not on another database
    assert client.get(f"/api/skills/{sid}/share-preview").json()["hidden"]
    assert client2.get(f"/api/skills/{sid}/share-preview").status_code == 404                                              # private: invisible to others
    store.set_scope(sid, 1, "team")
    assert client2.get(f"/api/skills/{sid}/share-preview").status_code == 403
    assert client2.get(f"/api/skills/{sid}").json()["definition"]["notes"] == ""
    d2, _ = author.apply_edit(sk["definition"], "rename to DQ pack monthly")
    store.update_definition(sid, 1, d2)
    v = client.get(f"/api/skills/{sid}/versions/1").json()
    assert v["current"] == 2 and v["definition"]["name"] == "DQ pack" and any("renamed" in x or "name" in x for x in v["diff"])
    assert client.get(f"/api/skills/{sid}/versions/9").status_code == 404
    assert client2.get(f"/api/skills/{sid}/versions/1").json()["definition"]["notes"] == ""


# --------------------------------------------------------------------------- #
# 7. v7.7: stack cards name their skills; a skill run titles its chat
# --------------------------------------------------------------------------- #

def test_list_names_stack_items_and_skill_runs_title_the_chat(sb):
    from daa import claude_runner as cr, db
    sk, (cid, m1, m2, m3) = _skill(sb)
    sk2, _ = _skill(sb, name="Trend", triggers=())
    d = model.new_definition("Release pack", kind="stack")
    d["items"] = [{"skill_id": sk["skill_id"], "condition": "always"}, {"skill_id": sk2["skill_id"], "condition": "if_previous_produced"}]
    st = store.create(1, sb.target, stacks.validate_stack(d, 1), note="stack")
    row = next(x for x in store.list_for(1, sb.target) if x["skill_id"] == st["skill_id"])
    assert [it["name"] for it in row["summary"]["items"]] == ["DQ pack", "Trend"] and row["summary"]["items"][0]["slug"] == "dq-pack" and row["summary"]["items"][1]["condition"] == "if_previous_produced"
    # a deleted / foreign item still names something
    d2 = dict(st["definition"]); d2["items"] = d2["items"] + [{"skill_id": 999999, "condition": "always"}]
    with db.app_conn() as conn:
        db.execute(conn, "UPDATE daa_skills SET definition = :d WHERE skill_id = :i", {"d": json.dumps(d2), "i": st["skill_id"]})
    row = next(x for x in store.list_for(1, sb.target) if x["skill_id"] == st["skill_id"])
    assert row["summary"]["items"][2]["name"] == "skill 999999" and row["summary"]["items"][2]["status"] == "missing"
    # the chat a skill run starts is titled after the skill and its inputs, not the slash line; a plain question keeps the old rule
    c1 = sb.conversation(1); c2 = sb.conversation(1); c3 = sb.conversation(1)
    cr._maybe_title(c1, "/dq-pack month=2026-08 name=West", skill={"skill_id": sk["skill_id"], "params": {"month": "2026-08", "name": "West"}})
    cr._maybe_title(c2, "/dq-pack", skill={"none": True})
    cr._maybe_title(c3, "/dq-pack", skill={"skill_id": 424242, "params": {}})
    with db.app_conn() as conn:
        titles = {int(r["conversation_id"]): r["title"] for r in db.fetch_all(conn, "SELECT conversation_id, title FROM daa_conversations WHERE conversation_id IN (:a, :b, :c)", {"a": c1, "b": c2, "c": c3})}
    assert titles[c1] == "DQ pack · month 2026-08 name West" and titles[c2] == "/dq-pack" and titles[c3] == "/dq-pack"
    cr._maybe_title(c1, "something else", skill=None)
    with db.app_conn() as conn:
        assert db.fetch_one(conn, "SELECT title FROM daa_conversations WHERE conversation_id = :c", {"c": c1})["title"] == "DQ pack · month 2026-08 name West"      # a title is set once
