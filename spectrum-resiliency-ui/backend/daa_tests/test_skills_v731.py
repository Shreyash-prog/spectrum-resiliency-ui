"""v7.3.1 skills -- scope and refinement of a draft:
  turns_of         the turns of a conversation up to an answer (question, SQL, produced, the decisions each turn made)
  include          a draft learned from several answers: steps in conversation order, each turn's SQL on its own steps,
                   inputs detected across questions, overflow collapses to one step per turn, meta for the UI
  literals         values still hard-coded in recipes (dates, names, top-N, windows, tables; masks and flags skipped)
  make_input       one literal -> a typed input with that default, replaced in every recipe and in step text
  drop_recipe / drop_decision, and the plain-English "forget the date column decision" / "drop the sql from step 2"
  API              /api/skills/turns, /api/skills/draft (include, meta), /api/skills/draft/refine; ownership
  UI               the Save as Skill sheet wiring
SQLite sandbox for the app schema."""
import json

import pytest

from daa import catalog, datasets, discovery, evaluation, memory
from daa.skills import author, model, params as P, store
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
    box.user(1, "a@spectrum.com", "Ana"); box.user(2, "b@spectrum.com", "Ben")
    return box


SQL_A = "SELECT COUNT(*) N, COUNT(DISTINCT ACCT_ID) A FROM EDW_DW.FACT_ACTIVATION WHERE LOAD_DT >= DATE '2026-09-01' AND LOAD_DT < DATE '2026-10-01'"
SQL_B = "SELECT r.REGION_NAME, COUNT(*) N FROM EDW_DW.FACT_ACTIVATION f JOIN EDW_DW.DIM_REGION r ON r.REGION_KEY = f.REGION_KEY WHERE f.LOAD_DT >= DATE '2026-09-01' AND f.LOAD_DT < DATE '2026-10-01' AND r.REGION_NAME = 'North East' AND f.CHNL_CD <> 'TEST' GROUP BY r.REGION_NAME ORDER BY N DESC FETCH FIRST 10 ROWS ONLY"
SQL_C = "SELECT TRUNC(LOAD_DT) D, COUNT(*) N FROM EDW_DW.FACT_ACTIVATION WHERE LOAD_DT >= SYSDATE - 90 GROUP BY TRUNC(LOAD_DT)"


def _turn(sb, cid, user_id, question, asks, sqls, blocks, decision=None, task_types=None):
    brief = {"task_types": task_types or [a["kind"] for a in asks], "constraints": {}, "request": {"asks": [{"n": i + 1, **a} for i, a in enumerate(asks)]}}
    sb.message(cid, user_id, "user", question, json.dumps(brief))
    qids = [sb.query(user_id, cid, q) for q in sqls]
    mid = sb.message(cid, user_id, "assistant", json.dumps(blocks))
    evaluation.link([("message", mid, "query", q, "ran") for q in qids])
    if decision:
        memory.decide(user_id, cid, sb.target, decision[0], decision[1], "answer", message_id=mid)
    return mid


def _three_turns(sb, user_id=1):
    """A conversation that narrowed down over three turns: a count, then a regional cut with a chart, then an export."""
    cid = sb.conversation(user_id)
    m1 = _turn(sb, cid, user_id, "How many activations did we load for September 2026?", [{"kind": "analysis", "text": "count activations loaded for September 2026"}], [SQL_A],
               [{"type": "text", "text": "1,204,330 rows, 980,112 accounts."}], decision=("date column", "LOAD_DT"))
    m2 = _turn(sb, cid, user_id, "Break that down by region for 'North East' only, top 10, excluding test accounts, as a chart", [{"kind": "analysis", "text": "activations by region for North East, top 10"}, {"kind": "visualize", "text": "as a chart"}],
               [SQL_B], [{"type": "text", "text": "North East: 48,210."}, {"type": "chart", "chart": {"type": "bar", "title": "By region"}}], decision=("exclusions", "exclude CHNL_CD = TEST"))
    m3 = _turn(sb, cid, user_id, "Now the daily trend for the last 90 days and export everything to Excel", [{"kind": "visualize", "text": "daily trend for the last 90 days"}, {"kind": "file", "text": "export everything to Excel"}],
               [SQL_C], [{"type": "text", "text": "Trend attached."}, {"type": "chart", "chart": {"type": "line", "title": "Daily"}}, {"type": "file", "file": {"file_id": 7, "file_name": "pack.xlsx", "kind": "xlsx", "size_bytes": 900}}])
    return cid, (m1, m2, m3)


# --------------------------------------------------------------------------- #
# 1. turns and scope
# --------------------------------------------------------------------------- #

def test_turns_of_lists_the_conversation_with_what_each_turn_did(sb):
    cid, (m1, m2, m3) = _three_turns(sb)
    t = author.turns_of(m3, 1)
    assert t["conversation_id"] == cid and [x["message_id"] for x in t["turns"]] == [m1, m2, m3] and t["turns"][2]["anchor"] and not t["turns"][0]["anchor"]
    assert t["turns"][0]["sql"] == 1 and t["turns"][0]["decisions"] == [{"k": "date column", "v": "LOAD_DT"}] and t["turns"][0]["produced"] == []
    assert t["turns"][1]["produced"] == ["1 chart"] and t["turns"][1]["decisions"][0]["k"] == "exclusions" and t["turns"][1]["asks"] == 2
    assert t["turns"][2]["produced"] == ["1 chart", "xlsx"] and t["turns"][2]["decisions"] == [] and t["earlier_decisions"] == [] and t["more"] is False
    # up to an earlier answer only that answer and before; not the owner -> None; a user message -> None
    assert [x["message_id"] for x in author.turns_of(m2, 1)["turns"]] == [m1, m2]
    assert author.turns_of(m3, 2) is None and author.turns_of(m3 - 1, 1) is None
    # a decision made outside any listed turn (user scope) is reported as earlier
    memory.decide(1, None, sb.target, "format", "xlsx", "remember", scope="user")
    assert {"k": "format", "v": "xlsx"} in author.turns_of(m3, 1)["earlier_decisions"]


def test_draft_from_one_answer_is_unchanged_and_carries_meta(sb):
    cid, (m1, m2, m3) = _three_turns(sb)
    d = author.draft_from_run(m3, 1)
    assert [s["kind"] for s in d["steps"]] == ["visualize", "file"] and d["meta"]["turns"] == [m3] and d["meta"]["step_from"] == [m3, m3]
    assert {p["name"] for p in d["params"]} == {"window"} and "{{window.days}}" in d["steps"][0]["recipes"][0]["sql"]
    # the conversation's decisions still come along, tagged with the turn that made them
    assert {x["k"] for x in d["decisions"]} == {"date column", "exclusions"} and set(d["meta"]["decision_from"]) == {m1, m2}
    assert [(l["kind"], l["value"]) for l in d["meta"]["literals"]] == [("table", "EDW_DW.FACT_ACTIVATION")] and d["meta"]["dropped_steps"] == 0
    # validate() never keeps meta, so the store never sees it
    assert "meta" not in model.validate(d)
    sk = store.create(1, sb.target, d, source_message_id=m3)
    assert "meta" not in sk["definition"]


def test_draft_from_several_turns_keeps_order_sql_and_inputs(sb):
    cid, (m1, m2, m3) = _three_turns(sb)
    d = author.draft_from_run(m3, 1, include=[m1, m2])
    assert d["meta"]["turns"] == [m1, m2, m3]
    assert [s["kind"] for s in d["steps"]] == ["analysis", "analysis", "visualize", "visualize", "file"]
    assert d["meta"]["step_from"] == [m1, m2, m2, m3, m3]
    # each turn's SQL stays on that turn's steps
    assert "COUNT(DISTINCT ACCT_ID)" in d["steps"][0]["recipes"][0]["sql"] and "DIM_REGION" in d["steps"][1]["recipes"][0]["sql"] and "SYSDATE" in d["steps"][3]["recipes"][0]["sql"]
    assert d["steps"][2]["recipes"] == [] and d["steps"][4]["recipes"] == []
    # inputs across all three questions, with the first turn's month templated into the first two recipes
    names = {p["name"] for p in d["params"]}
    assert {"month", "top_n", "window", "name"} <= names
    assert "{{month.start}}" in d["steps"][0]["recipes"][0]["sql"] and "{{month.end}}" in d["steps"][1]["recipes"][0]["sql"] and "{{top_n}}" in d["steps"][1]["recipes"][0]["sql"]
    assert "{{name}}" in d["steps"][1]["recipes"][0]["sql"] and next(p for p in d["params"] if p["name"] == "name")["example"] == "North East" and next(p for p in d["params"] if p["name"] == "name")["default"] is None
    assert "{{month}}" in d["steps"][0]["text"] and "{{window}}" in d["steps"][3]["text"]
    assert d["contract"]["format"] == "xlsx" and "3 turns" in d["description"] and "2 earlier turns" in d["notes"]
    # what is still hard-coded: the TEST account type and the two tables (the month and top-N already are inputs)
    lits = {(l["kind"], l["value"]) for l in d["meta"]["literals"]}
    assert ("text", "TEST") in lits and ("table", "EDW_DW.FACT_ACTIVATION") in lits and ("number", "10") not in lits and ("date", "2026-09-01") not in lits
    # include ignores answers of other conversations and of other people; the anchor is always in
    other_cid, (o1, o2, o3) = _three_turns(sb, user_id=2)
    d2 = author.draft_from_run(m3, 1, include=[o3, m2])
    assert d2["meta"]["turns"] == [m2, m3]
    assert author.draft_from_run(m3, 2, include=[m1]) is None
    # order: including a later answer than the anchor is not possible (the anchor bounds the scope)
    assert author.draft_from_run(m2, 1, include=[m3])["meta"]["turns"] == [m2]


def test_many_turns_collapse_to_one_step_each_within_the_limit(sb):
    cid = sb.conversation(1)
    mids = [_turn(sb, cid, 1, f"Question {i} about activations, top {i + 2}", [{"kind": "analysis", "text": f"ask {i}a"}, {"kind": "visualize", "text": f"ask {i}b"}], [SQL_A],
                  [{"type": "text", "text": "ok"}]) for i in range(6)]
    d = author.draft_from_run(mids[-1], 1, include=mids[:-1])
    assert len(d["steps"]) == 6 and d["meta"]["dropped_steps"] == 0 and d["steps"][0]["text"].startswith("Question 0") and d["meta"]["step_from"] == mids
    # nine turns: the limit of eight steps keeps the first eight and says one was dropped
    more = mids + [_turn(sb, cid, 1, f"Question {i} about activations", [{"kind": "analysis", "text": f"ask {i}"}], [], [{"type": "text", "text": "ok"}]) for i in range(6, 9)]
    d2 = author.draft_from_run(more[-1], 1, include=more[:-1])
    assert len(d2["steps"]) == model.MAX_STEPS and d2["meta"]["dropped_steps"] == 1
    # turns_of caps at 12 and says there are more
    for i in range(9, 14):
        more.append(_turn(sb, cid, 1, f"Question {i}", [{"kind": "analysis", "text": f"ask {i}"}], [], [{"type": "text", "text": "ok"}]))
    t = author.turns_of(more[-1], 1)
    assert len(t["turns"]) == 12 and t["more"] is True and t["turns"][-1]["anchor"]


# --------------------------------------------------------------------------- #
# 2. literals -> inputs, dropping recipes and decisions
# --------------------------------------------------------------------------- #

def test_find_literals_and_templatize_literal():
    sql = ("SELECT * FROM EDW_DW.FACT_SALES s JOIN EDW_DW.DIM_REGION r ON r.K = s.K WHERE s.LOAD_DT >= DATE '2026-09-01' AND s.LOAD_DT < TO_DATE('2026-10-01', 'YYYY-MM-DD') "
           "AND r.REGION_NAME = 'North East' AND s.FLAG = 'Y' AND TO_CHAR(s.LOAD_DT, 'YYYY-MM') = '2026-09' AND s.NOTE = 'it''s fine' AND s.LOAD_DT >= SYSDATE - 90 "
           "AND s.D2 > SYSDATE - INTERVAL '30' DAY AND ROWNUM <= 25 AND x IN (SELECT 1 FROM DUAL) FETCH FIRST 10 ROWS ONLY")
    lits = {(l["kind"], l["value"]): l for l in P.find_literals(sql)}
    assert ("date", "2026-09-01") in lits and ("date", "2026-10-01") in lits
    assert ("text", "North East") in lits and lits[("text", "North East")]["name"] == "north_east"
    assert ("text", "it's fine") in lits and lits[("text", "it's fine")]["shown"] == "'it''s fine'"
    assert ("month", "2026-09") in lits and ("text", "YYYY-MM") not in lits and ("text", "YYYY-MM-DD") not in lits and ("text", "Y") not in lits
    assert ("window", "90 days") in lits and ("window", "30 days") in lits
    assert ("number", "25") in lits and ("number", "10") in lits
    assert ("table", "EDW_DW.FACT_SALES") in lits and ("table", "EDW_DW.DIM_REGION") in lits and ("table", "DUAL") not in lits
    names = [l["name"] for l in lits.values()]
    assert len(names) == len(set(names))                                                # unique suggested names
    out = P.templatize_literal(sql, lits[("text", "North East")], "region")
    assert "r.REGION_NAME = {{region}}" in out and "'North East'" not in out
    out = P.templatize_literal(out, lits[("date", "2026-10-01")], "to_date")
    assert "s.LOAD_DT < {{to_date}}" in out and "TO_DATE" not in out
    out = P.templatize_literal(out, lits[("window", "90 days")], "window")
    assert "SYSDATE - {{window.days}}" in out and "INTERVAL '30' DAY" in out
    out = P.templatize_literal(out, lits[("number", "10")], "top_n")
    assert "FETCH FIRST {{top_n}} ROWS" in out and "ROWNUM <= 25" in out
    out = P.templatize_literal(out, lits[("table", "EDW_DW.DIM_REGION")], "dim")
    assert "JOIN {{dim}} r" in out and "EDW_DW.FACT_SALES" in out
    out = P.templatize_literal(out, lits[("month", "2026-09")], "month")
    assert "= {{month.label}}" in out
    # a recipe with a placeholder already offers nothing for it, and placeholders never match as tables
    assert all(l["value"] != "{{dim}}" for l in P.find_literals(out))
    assert P.find_literals("") == []


def test_make_input_drop_recipe_drop_decision(sb):
    cid, (m1, m2, m3) = _three_turns(sb)
    d = author.draft_from_run(m3, 1, include=[m1, m2])
    lit = next(l for l in d["meta"]["literals"] if l["value"] == "TEST")
    assert lit["where"] == [{"step": 2, "recipe": 0}]
    d2 = author.make_input(d, lit, "chnl")
    p = next(p for p in d2["params"] if p["name"] == "chnl")
    assert p["type"] == "text" and p["default"] == "TEST" and p["example"] == "TEST" and p["required"]
    assert "CHNL_CD <> {{chnl}}" in d2["steps"][1]["recipes"][0]["sql"] and "'TEST'" not in d2["steps"][1]["recipes"][0]["sql"]
    assert all(l["value"] != "TEST" for l in author.literals_of(d2))
    # a table literal becomes a table input replaced in every recipe that names it, and in the step text when it reads the same
    tab = next(l for l in author.literals_of(d2) if l["value"] == "EDW_DW.FACT_ACTIVATION")
    assert len(tab["where"]) == 3
    d3 = author.make_input(d2, tab, "fact")
    assert all("{{fact}}" in r["sql"] for s in d3["steps"] for r in s["recipes"]) and next(p for p in d3["params"] if p["name"] == "fact")["type"] == "table"
    # name rules: digits first get a prefix, duplicates refused, type checked, the eight-input limit holds, a missing value refused
    d4 = author.make_input(d, {"kind": "text", "value": "TEST"}, "2nd")
    assert any(p["name"] == "v_2nd" for p in d4["params"])
    with pytest.raises(model.SkillError, match="already an input named name"):
        author.make_input(d, lit, "name")
    with pytest.raises(model.SkillError, match="type must be"):
        author.make_input(d, lit, "x", "blob")
    with pytest.raises(model.SkillError, match="no value"):
        author.make_input(d, {"kind": "text"}, "x")
    with pytest.raises(model.SkillError, match="not found in any recipe"):
        author.make_input(d, {"kind": "number", "value": "999"}, "nope")
    full = json.loads(json.dumps(d)); full["params"] = [{"name": f"p{i}", "type": "text"} for i in range(8)]
    with pytest.raises(model.SkillError, match="at most 8 inputs"):
        author.make_input(full, lit, "x")
    # the new input is a real input: the skill validates, the form shows it, and a run substitutes a safe literal
    form = P.form_spec(d2["params"])
    assert any(f["name"] == "chnl" and f["default"] == "TEST" for f in form)
    sub = P.substitute(d2["steps"][1]["recipes"][0]["sql"], d2["params"], {**{p["name"]: p["default"] for p in d2["params"] if p.get("default") is not None}, "chnl": "O'Brien; DROP TABLE x"}, sql=True)
    assert "'O''Brien; DROP TABLE x'" in sub
    # drop a recipe, drop a decision
    d5 = author.drop_recipe(d2, 2, 0)
    assert d5["steps"][1]["recipes"] == [] and len(d5["steps"]) == 5
    with pytest.raises(model.SkillError, match="no recipe 3"):
        author.drop_recipe(d2, 2, 2)
    with pytest.raises(model.SkillError, match="no step 9"):
        author.drop_recipe(d2, 9, 0)
    d6 = author.drop_decision(d2, "date column")
    assert [x["k"] for x in d6["decisions"]] == ["exclusions"]
    d7 = author.drop_decision(d2, "CHNL_CD = TEST")                                # by value too
    assert [x["k"] for x in d7["decisions"]] == ["date column"]
    with pytest.raises(model.SkillError, match="no decision about colour"):
        author.drop_decision(d2, "colour")


def test_plain_english_forget_and_drop_sql(sb):
    cid, (m1, m2, m3) = _three_turns(sb)
    d = author.draft_from_run(m3, 1, include=[m1, m2])
    d2, note = author.apply_edit(d, "forget the date column decision")
    assert "decision about date column forgotten" in note and [x["k"] for x in d2["decisions"]] == ["exclusions"]
    d3, note = author.apply_edit(d, "drop the sql from step 2\nforget about exclusions")
    assert d3["steps"][1]["recipes"] == [] and "1 recipe dropped" in note and [x["k"] for x in d3["decisions"]] == ["date column"]
    d4, _ = author.apply_edit(d, "remove the decision on TEST")
    assert [x["k"] for x in d4["decisions"]] == ["date column"]
    with pytest.raises(model.SkillError, match="no decision about colour; the skill decides: date column, exclusions"):
        author.apply_edit(d, "forget colour")
    with pytest.raises(model.SkillError, match="no step 7"):
        author.apply_edit(d, "drop the recipes of step 7")
    # the older edits still win their own sentences
    d5, note = author.apply_edit(d, "remove step 5")
    assert len(d5["steps"]) == 4 and "step 5 removed" in note
    # v7.6: an input still referenced by a step cannot be removed (it would leave {{name}} dangling or a NULL in a recipe)
    with pytest.raises(model.SkillError, match="still used by step"):
        author.apply_edit(d, "remove the input name")
    d6, note = author.apply_edit(d, "drop the recipes of step 2")
    for st in d6["steps"]:
        st["text"] = st["text"].replace("{{name}}", "North East")
    d6, note = author.apply_edit(d6, "remove the input name")
    assert "input name removed" in note and not any(p["name"] == "name" for p in d6["params"])


# --------------------------------------------------------------------------- #
# 3. API and UI wiring
# --------------------------------------------------------------------------- #

def test_api_turns_include_refine_and_ownership(sb, monkeypatch):
    from fastapi.testclient import TestClient
    from daa import main as main_mod, auth
    cid, (m1, m2, m3) = _three_turns(sb)
    user = auth.User(1, "a@spectrum.com", "A", True, False); other = auth.User(2, "b@spectrum.com", "B", True, False)
    monkeypatch.setattr(auth, "user_from_token", lambda tok: {"tok": user, "tok2": other}.get(tok))
    client = TestClient(main_mod.app); client.cookies.set(main_mod.COOKIE, "tok")
    t = client.get(f"/api/skills/turns?message_id={m3}").json()
    assert [x["message_id"] for x in t["turns"]] == [m1, m2, m3] and t["turns"][-1]["anchor"]
    client2 = TestClient(main_mod.app); client2.cookies.set(main_mod.COOKIE, "tok2")
    assert client2.get(f"/api/skills/turns?message_id={m3}").status_code == 404
    r = client.post("/api/skills/draft", json={"message_id": m3, "include": [m1, m2], "name": "Activation pack"}).json()
    draft, meta = r["draft"], r["meta"]
    assert "meta" not in draft and meta["turns"] == [m1, m2, m3] and len(draft["steps"]) == 5 and any(l["value"] == "TEST" for l in meta["literals"])
    lit = next(l for l in meta["literals"] if l["value"] == "TEST")
    r2 = client.post("/api/skills/draft/refine", json={"definition": draft, "action": "make_input", "literal": lit, "name": "chnl"}).json()
    assert any(p["name"] == "chnl" for p in r2["draft"]["params"]) and all(l["value"] != "TEST" for l in r2["literals"])
    r3 = client.post("/api/skills/draft/refine", json={"definition": r2["draft"], "action": "drop_recipe", "step": 2, "index": 0}).json()
    assert r3["draft"]["steps"][1]["recipes"] == []
    r4 = client.post("/api/skills/draft/refine", json={"definition": r3["draft"], "action": "drop_decision", "key": "date column"}).json()
    assert [x["k"] for x in r4["draft"]["decisions"]] == ["exclusions"]
    assert client.post("/api/skills/draft/refine", json={"definition": r4["draft"], "action": "drop_decision", "key": "nope"}).status_code == 400
    assert client.post("/api/skills/draft/refine", json={"definition": {"name": "x"}, "action": "validate"}).status_code == 400
    assert client.post("/api/skills/draft/refine", json={"definition": draft, "action": "explode"}).status_code == 422
    # saved from the refined draft, with the scope in the note; the skill is clean of meta and runs its form with the new input
    created = client.post("/api/skills", json={"env": "UAT", "db": "EDW", "definition": r4["draft"], "source_message_id": m3, "note": "from 3 turns"}).json()["skill"]
    got = client.get(f"/api/skills/{created['skill_id']}").json()
    assert any(f["name"] == "chnl" for f in got["form"]) and got["versions"][0]["note"] == "from 3 turns" and "meta" not in got["definition"]
    # include of someone else's answer is silently ignored; the draft still comes from the person's own answer
    ocid, (o1, o2, o3) = _three_turns(sb, user_id=2)
    assert client.post("/api/skills/draft", json={"message_id": m3, "include": [o3]}).json()["meta"]["turns"] == [m3]
    # UI wiring: the sheet, its sections, the endpoints it calls, the icons it uses
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "daa_home" / "static"
    sk_js = (root / "skills.js").read_text(encoding="utf-8"); css = (root / "styles.css").read_text(encoding="utf-8"); sprite = (root / "vendor" / "icons.svg").read_text(encoding="utf-8")
    for s in ("/api/skills/turns", "/api/skills/draft/refine", "make_input", "drop_recipe", "drop_decision", "sheet-scope", "sheet-inputs", "sheet-steps", "sheet-decisions"):
        assert s in sk_js, s
    for c in (".sheet", ".sheet-head", ".sheet-group", ".sheet-row", ".sheet-foot", ".sheet-chip", ".sheet-turn", ".sheet-literal", "prefers-reduced-motion"):
        assert c in css, c
    for ic in ("chevron-up", "chevron-down", "plus", "x", "check", "wand-sparkles", "database", "git-fork"):
        assert f'id="i-{ic}"' in sprite, ic
