"""Configurator "Generate with AI": the prompt (registry contract, redacted samples, no deprecated aliases), reading messy model replies,
validation and refusals, and the endpoints on both engines. Nothing is saved or executed by the feature.
Offline: SYNTHETIC stand-ins for the claude and kiro-cli binaries (tests/_ai_fakes.py)."""
import json

import pytest

import _ai_fakes as F
from app.services import config_ai as ca

TABLE = "CHARTER.INFA_PROCESS_METADATA_CFG"
EH_SAMPLE = {"load": {"type": "A", "granularity": "daily"}, "DQ_SQL": "SELECT 1 FROM DUAL", "target": {"schema": "CHARTER", "table": "ACCOUNT"},
             "source": {"schema": "CHARTER", "table": "ACCOUNT_INT", "additional_filter_sql": "A.X = 1"},
             "email": {"to": "team@cox.com", "smtp_password": "Sup3rS3cret!pw", "from": "noreply@cox.com"},
             "notes": "connect with password = Hunter2secretXY", "dq_alert": {"top_n": 5}}


# ---------------------------------------------------------------- the prompt
def test_the_contract_lists_the_registry_and_no_deprecated_alias_or_credential_key():
    c = ca.contract("eh", "QA")
    for must in ("load.type | enum | REQUIRED | A|M | A", "target.table | string | REQUIRED", "source.table | string | REQUIRED AUTO", "ENVIRONMENT: QA", "dq_sql | sql | REQUIRED"):
        assert must in c, must
    for never in ("DQ_SQL", "additional_filter_sql", "smtp_password", "dq_alert.top_n"):
        assert never not in c, never
    s3 = ca.contract("s3", "PROD")
    assert "mode is REQUIRED" in s3 and "table_to_s3_config.target.destinations[].s3_path | s3 | REQUIRED AUTO" in s3
    assert "s3://cci-edie-charter-integration-prod/data/bi" in s3 and "cci-edie-charter-integration-dev" not in s3     # this environment's defaults only
    for never in ("select_columns", "order_by_sql", "additional_filter_sql"):
        assert never not in s3, never
    assert "encryption.recipient | string | REQUIRED-WITH-PARENT AUTO" in s3 and "C051 37B0" not in s3                                                  # the key itself is never in the prompt


def test_a_sample_is_normalised_and_loses_credentials():
    s = ca.prepare_sample("cmd_account_eh_inc", EH_SAMPLE, "eh", {"workflow_nm": "wf_a", "mapping_nm": "cmd_account_eh_inc", "job_nm": "job_a"})
    t = s["text"]
    assert '"dq_sql":"SELECT 1 FROM DUAL"' in t and "DQ_SQL" not in t and '"extra_where":"A.X = 1"' in t and "additional_filter_sql" not in t
    assert "smtp_password" not in t and "Sup3rS3cret" not in t and "Hunter2secretXY" not in t and "top_n" not in t
    assert s["removed_keys"] == ["email.smtp_password"] and s["redactions"] >= 1 and s["chars"] == len(t)
    p = ca.build_config_prompt("eh", "DEV", [s], "Table CHARTER.BILLING, daily incremental, mail dq@cox.com")
    assert ca.contract("eh", "DEV") in p and '<sample n="1" name="cmd_account_eh_inc"' in p and "Table CHARTER.BILLING" in p and '{"configs": [' in p
    assert "Sup3rS3cret" not in p and "DQ_SQL" not in p and "additional_filter_sql" not in p and "write exactly one config" in p


def test_pasted_samples_json_rows_lists_and_plain_text():
    many = ca.pasted_samples(json.dumps([{"mapping_nm": "m1", "workflow_nm": "w", "job_nm": "j", "config_json": EH_SAMPLE}, {"target": {"table": "X"}}]), "file.json")
    assert [s["name"] for s in many] == ["m1", "file.json 2"] and all(s["kind"] == "config" for s in many) and "Sup3rS3cret" not in many[0]["text"]
    txt = ca.pasted_samples("target table BILLING, token = ghp_abcdefghijklmnopqrstuvwxyz0123456789ABCD", "note")
    assert txt[0]["kind"] == "text" and "ghp_abcdefghij" not in txt[0]["text"]
    assert ca.pasted_samples("   ") == []


def test_samples_that_do_not_fit_are_named_never_dropped_silently(monkeypatch):
    ss = [ca.prepare_sample(f"s{i}", {"target": {"table": "T" * 300}}, "eh") for i in range(4)]
    sent, left = ca.fit_samples(ss, ss[0]["chars"] * 2 + 10)
    assert [s["name"] for s in sent] == ["s0", "s1"] and [s["name"] for s in left] == ["s2", "s3"] and all("does not fit" in s["why"] for s in left)
    rows = ca.describe(sent, left)
    assert [r["sent"] for r in rows] == [True, True, False, False] and all(r["chars"] for r in rows)
    monkeypatch.setenv("SO_CONFIG_AI_MAX_SAMPLES", "3")
    sent, left = ca.fit_samples(ss, 10 ** 6)
    assert len(sent) == 3 and "over the limit of 3 samples" in left[0]["why"]


def test_targets_from_a_list_or_a_pasted_table():
    t = ca.parse_targets("table, load type, schedule\nCHARTER.BILLING, A, daily 06:00\nCHARTER.USAGE | M | monthly\n\n# note\ncharter.billing, A\n|---|---|\nORDERS\thist")
    assert [x["name"] for x in t] == ["CHARTER.BILLING", "CHARTER.USAGE", "ORDERS"] and t[0]["details"] == "A, daily 06:00" and t[2]["details"] == "hist"
    p = ca.build_config_prompt("eh", "DEV", [], "like the samples", t)
    assert "one config per target below, in this order, 3 in all" in p and "2. CHARTER.USAGE - M, monthly" in p


def test_the_statement_prompt_names_the_table_and_the_rules():
    s = ca.prepare_sample("cmd_account_eh_inc", EH_SAMPLE, "eh", {"workflow_nm": "wf_a", "mapping_nm": "cmd_account_eh_inc", "job_nm": "job_a"})
    p = ca.build_statement_prompt("delete", TABLE, "DEV", [s], "remove the retired jobs", "DELETE FROM X WHERE password = Hunter2secretXY")
    assert f"against {TABLE} only" in p and "CONFIGS TO CHANGE (1)" in p and "wf_a | cmd_account_eh_inc | job_a" in p and "Hunter2secretXY" not in p
    u = ca.build_statement_prompt("update", TABLE, "DEV", [s], "set the mail")
    # a change inside CONFIG_JSON is asked for as operations ("edits"), never as a statement that rewrites the document; a DELETE is the whole row
    assert '"edits"' in u and "list_remove" in u and "Do not write a statement that sets CONFIG_JSON" in u
    assert "removes the WHOLE config row" in p and '"edits"' in p and "removes the WHOLE config row" not in u


def test_edits_are_read_checked_and_never_touch_a_credential():
    reply = json.dumps({"statements": [], "edits": [
        {"workflow_nm": "wf_a", "mapping_nm": "m", "job_nm": "job_a", "why": "drop prod", "ops": [{"op": "list_remove", "path": "export.s3_destinations", "match": "ct-prod"}]},
        {"workflow_nm": "wf_a", "mapping_nm": "m", "job_nm": "job_b", "ops": [{"op": "set", "path": "db.password", "value": "x"}]},
        {"workflow_nm": "wf_a", "mapping_nm": "m", "job_nm": "job_c", "ops": [{"op": "list_remove", "path": "rules"}]},
        {"workflow_nm": "wf_a", "mapping_nm": "m", "job_nm": "job_d", "ops": [{"op": "drop_everything", "path": "x"}]}]})
    assert ca.read_statements(reply)[0] == []                                # a reply that is all edits is not "no statements"
    e = ca.read_edits(reply)
    assert e[0]["ops"] == [{"op": "list_remove", "path": "export.s3_destinations", "match": "ct-prod"}] and "error" not in e[0]
    assert "credential" in e[1]["error"] and e[1]["ops"] == []
    assert "which entry" in e[2]["error"] and "could not be read" in e[3]["error"]
    assert ca.read_edits("not json at all") == []


# ---------------------------------------------------------------- reading a reply
MESSY = [
    'Sure! Here is the config:\n```json\n{"configs": [{"name": "A", "config": {"load": {"type": "A"}}, "unsure": ["dq_sql"]}], "notes": ["n"]}\n```\nLet me know.',
    '{"config": {"load": {"type": "A"},}, "notes": ["trailing comma"],}\n\nThat is all.',
    'Thinking {not json} ... [{"name": "A", "config": {"load": {"type": "A"}}}]',
    '{"load": {"type": "A"}, "target": {"table": "X"}}',
]


@pytest.mark.parametrize("text", MESSY)
def test_messy_replies_are_read(text):
    entries, _ = ca.read_configs(text)
    assert len(entries) == 1 and entries[0]["config"]["load"]["type"] == "A"


def test_unreadable_replies_raise_and_one_bad_entry_does_not_lose_the_others():
    for bad in ("", "I cannot do that.", "{ not json", "[]", '{"configs": [{"config": {"load": {"type": "A"}}, "name": oops}]}'):
        with pytest.raises(ValueError):
            ca.read_configs(bad)
    entries, notes = ca.read_configs(json.dumps({"configs": [{"name": "good", "config": {"load": {"type": "A"}, "target": {"schema": "CHARTER", "table": "T1"}}},
                                                           "oops", {"name": "empty", "config": []}, {"name": "good2", "config": {"load": {"type": "M"}}}], "notes": "one"}))
    got = [ca.validate_config(e, "eh", "DEV") for e in entries]
    assert [g["ok"] for g in got] == [True, False, False, True] and notes == ["one"] and got[1]["error"] and got[2]["error"]


# ---------------------------------------------------------------- validating a config
def test_unknown_deprecated_and_credential_keys_are_dropped_and_reported():
    e = {"name": "BILLING", "config": {"load": {"type": "A", "made_up": 1}, "DQ_SQL": "SELECT 1 FROM DUAL", "target": {"schema": "CHARTER", "table": "BILLING"},
                                       "email": {"to": "dq@cox.com", "smtp_password": "x9!Secretpw"}, "invented": {"deep": {"key": 1}}, "dq_alert": {"top_n": 3}},
         "unsure": ["dq_sql", "bad path!"], "identity": {"job_nm": "my_job", "is_active": "maybe", "extra": "x"}}
    d = ca.validate_config(e, "eh", "DEV")
    why = {x["path"]: x["why"] for x in d["dropped"]}
    assert d["ok"] and d["config"]["dq_sql"] == "SELECT 1 FROM DUAL" and "DQ_SQL" not in d["config"]
    assert "unknown key" in why["load.made_up"] and "unknown key" in why["invented.deep.key"] and "credentials" in why["email.smtp_password"]
    assert "deprecated" in why["dq_alert.top_n"] and "deprecated alias" in why["DQ_SQL"]
    assert "invented" not in d["config"] and "smtp_password" not in d["config"]["email"] and "made_up" not in d["config"]["load"]
    assert d["identity"] == {"job_nm": "my_job"} and "dq_sql" in d["unsure"] and "bad path!" not in d["unsure"]
    assert d["lint"]["framework"] == "eh"


def test_required_keys_the_form_cannot_fill_are_reported():
    d = ca.validate_config({"name": "x", "config": {"load": {"type": "A"}, "target": {"schema": "CHARTER"}}}, "eh", "DEV")
    assert {"dq_sql", "target.table"} <= set(d["missing_required"]) and not {"source.table", "email.to"} & set(d["missing_required"])   # derived / defaulted by the form
    assert set(d["missing_required"]) <= set(d["unsure"])
    assert ca.validate_config({"name": "x", "config": {"zzz": 1}}, "eh", "DEV")["ok"] is False


def test_s3_paths_and_gpg_settings_outside_the_environment_defaults_are_removed():
    cfg = {"mode": "TABLE_TO_S3", "table_to_s3_config": {"source": {"table": "CHARTER.BILLING"}, "load": {"type": "A"},
           "encryption": {"enabled": True, "recipient": "DEAD BEEF 0000", "gpg_home": "/tmp/evil", "gpg_bin": "/usr/bin/gpg"},
           "target": {"destinations": [{"name": "cx-prod", "s3_path": "s3://made-up-bucket/data"}, {"name": "ct-prod", "s3_path": "s3://ext-pi-cox-bi/data/bi/dev/billing/incremental"},
                                       {"name": "other", "s3_path": "s3://partner-bucket/in"}]}}}
    d = ca.validate_config({"name": "b", "config": cfg}, "s3", "DEV", mentioned="send a copy to s3://partner-bucket/in please")
    enc = d["config"]["table_to_s3_config"]["encryption"]
    dest = d["config"]["table_to_s3_config"]["target"]["destinations"]
    assert enc == {"enabled": True, "gpg_bin": "/usr/bin/gpg"}                                             # invented keyring and recipient are gone; the form fills them
    assert "s3_path" not in dest[0] and dest[1]["s3_path"].startswith("s3://ext-pi-cox-bi/") and dest[2]["s3_path"] == "s3://partner-bucket/in"
    paths = [x["path"] for x in d["dropped"]]
    assert "table_to_s3_config.encryption.recipient" in paths and "table_to_s3_config.target.destinations[0].s3_path" in paths


def test_duplicate_names_are_flagged_not_overwritten():
    mk = lambda name, job=None: {"name": name, "ok": True, "identity": {"workflow_nm": "wf", "mapping_nm": "m", "job_nm": job} if job else {}}  # noqa: E731
    drafts = [mk("A", "job_existing"), mk("B", "job_new"), mk("C", "job_new"), mk("b"), {"name": "bad", "ok": False}]
    ca.flag_duplicates(drafts, [("WF", "m", "job_existing")])
    assert drafts[0]["duplicate"]["of"] == "existing" and "not overwritten" in drafts[0]["duplicate"]["why"]
    assert "duplicate" not in drafts[1] and drafts[2]["duplicate"]["of"] == "request" and drafts[3]["duplicate"]["of"] == "request" and "duplicate" not in drafts[4]


# ---------------------------------------------------------------- validating statements
KEYS = "WORKFLOW_NM = 'wf_a' AND MAPPING_NM = 'cmd_a' AND JOB_NM = 'job_a'"
REFUSED = [
    (f"DELETE FROM {TABLE}", "delete", "without a WHERE"),
    (f"DELETE FROM {TABLE} WHERE 1 = 1", "delete", "does not name a key"),
    (f"DELETE FROM {TABLE} WHERE IS_ACTIVE = 'N'", "delete", "key-based WHERE"),
    (f"DELETE FROM {TABLE} WHERE JOB_NM LIKE 'job%'", "delete", "does not name a key"),
    (f"DELETE FROM {TABLE} WHERE JOB_NM = 'job_a' OR 1 = 1", "delete", "uses OR"),
    (f"DROP TABLE {TABLE}", "delete", "DDL"),
    (f"TRUNCATE TABLE {TABLE}", "delete", "DDL"),
    (f"ALTER TABLE {TABLE} ADD (X NUMBER)", "update", "DDL"),
    (f"DELETE FROM CHARTER.ACCOUNT WHERE {KEYS}", "delete", "only the config table"),
    (f"UPDATE CHARTER.APP_USERS SET IS_ACTIVE = 'N' WHERE {KEYS}", "update", "only the config table"),
    (f"DELETE FROM {TABLE} WHERE {KEYS}; DELETE FROM {TABLE} WHERE JOB_NM = 'x'", "delete", "More than one statement"),
    (f"UPDATE {TABLE} SET IS_ACTIVE = 'N' WHERE {KEYS}; COMMIT", "update", "More than one statement"),
    (f"DELETE FROM {TABLE} WHERE JOB_NM IN (SELECT JOB_NM FROM {TABLE})", "delete", "Sub-queries"),
    (f"UPDATE {TABLE} SET IS_ACTIVE = 'N' WHERE JOB_NM = 'job_a' AND EXISTS (SELECT 1 FROM DUAL)", "update", "Sub-queries"),
    (f"DELETE FROM {TABLE}@PROD_LINK WHERE {KEYS}", "delete", ""),
    (f"UPDATE {TABLE} SET IS_ACTIVE = 'N' WHERE {KEYS}", "delete", "only DELETE statements"),
    (f"MERGE INTO {TABLE} T USING DUAL ON (1=1) WHEN MATCHED THEN UPDATE SET IS_ACTIVE = 'N'", "update", ""),
    (f"BEGIN DELETE FROM {TABLE} WHERE {KEYS}; END;", "delete", ""),
    (f"DELETE FROM {TABLE} WHERE JOB_NM = 'job_a' -- AND MAPPING_NM = 'x'\n OR IS_ACTIVE = 'Y'", "delete", "uses OR"),
    ("", "delete", "empty"),
]


@pytest.mark.parametrize("sql,kind,why", REFUSED)
def test_unsafe_statements_are_refused(sql, kind, why):
    v = ca.validate_statement(sql, kind, TABLE)
    assert v["ok"] is False and v["count_sql"] is None and v["problems"]
    assert why in " ".join(v["problems"]), v["problems"]


def test_safe_statements_pass_and_get_a_count_with_the_same_where():
    v = ca.validate_statement(f"-- retire it\nDELETE FROM {TABLE}\n WHERE {KEYS};", "delete", TABLE)
    assert v["ok"] and v["count_sql"] == f"SELECT COUNT(*) AS N FROM {TABLE} WHERE {KEYS}" and v["keys"]["JOB_NM"] == ["job_a"]
    patch = "'{\"email\": {\"to\": \"new; DROP TABLE x -- WHERE 1=1 OR\"}}'"
    u = ca.validate_statement(f"UPDATE infa_process_metadata_cfg t SET t.CONFIG_JSON = JSON_MERGEPATCH(t.CONFIG_JSON, {patch}), LAST_UPD_DTTM = SYSTIMESTAMP "
                              f"WHERE t.JOB_NM IN ('job_a', 'job_b') AND t.IS_ACTIVE = 'Y'", "update", TABLE)
    assert u["ok"], u["problems"]                                                              # text inside a literal is data, not SQL
    assert u["count_sql"] == f"SELECT COUNT(*) AS N FROM {TABLE} t WHERE t.JOB_NM IN ('job_a', 'job_b') AND t.IS_ACTIVE = 'Y'" and u["keys"] == {"JOB_NM": ["job_a", "job_b"]}


def test_keys_must_belong_to_the_selected_configs():
    known = [{"workflow_nm": "wf_a", "mapping_nm": "cmd_a", "job_nm": "job_a"}]
    assert ca.validate_statement(f"DELETE FROM {TABLE} WHERE {KEYS}", "delete", TABLE, known)["ok"]
    v = ca.validate_statement(f"DELETE FROM {TABLE} WHERE JOB_NM = 'some_other_job'", "delete", TABLE, known)
    assert not v["ok"] and "not one of the configs you selected" in v["problems"][0]
    r, notes, assumed = ca.read_statements('Here:\n```json\n{"statements": [{"sql": "DELETE ...", "target": "job_a", "why": "retired"}, "UPDATE x", {"nope": 1}], "notes": ["n"], "assumptions": "a"}\n```')
    assert [x["sql"] for x in r] == ["DELETE ...", "UPDATE x", ""] and r[2]["error"] and notes == ["n"] and assumed == ["a"]


# ---------------------------------------------------------------- endpoints, both engines
@pytest.fixture(scope="module")
def live(tmp_path_factory):
    ctx = F.start(tmp_path_factory, "config-ai")
    yield ctx
    ctx["close"]()


def _choose(engine):
    from app.copilot import kiro_cli
    for who in ("editor@cox.com", "admin@cox.com"):
        kiro_cli.set_engine(who, engine)


def _eh_keys(c, h, n=2):
    items = c.get("/api/v1/studio/configs", params={"framework": "eh", "limit": 50}, headers=h).json()["items"]
    return [{"workflow_nm": r["workflow_nm"], "mapping_nm": r["mapping_nm"], "job_nm": r["job_nm"], "connection": r.get("connection")} for r in items[:n]]


def _sent(live, eng):
    return F.claude_calls(live["dir"])[-1]["prompt"] if eng == "claude" else F.kiro_chats(live["dir"])[-1][-1]


def _count_configs(c, h):
    return c.get("/api/v1/studio/configs", params={"framework": "all"}, headers=h).json()["total"]


GOOD = {"configs": [{"name": "BILLING", "config": {"load": {"type": "A"}, "target": {"schema": "CHARTER", "table": "BILLING"}, "dq_sql": "SELECT 1 FROM DUAL",
                                                   "email": {"to": "dq@cox.com", "smtp_password": "x9!Secretpw"}, "invented": 1},
                     "notes": ["like the sample"], "assumptions": ["daily"], "unsure": ["dq_sql"]}], "notes": ["one config"]}


@pytest.mark.parametrize("eng", ["claude", "kiro"])
def test_generate_a_config_draft_on_both_engines_and_save_nothing(live, eng):
    _choose(eng)
    c, h = F.client(live["app"], "editor@cox.com")
    keys = _eh_keys(c, h)
    before = _count_configs(c, h)
    F.set_replies(live["dir"], "Here you go:\n```json\n" + json.dumps(GOOD) + "\n```\nDone.")
    body = {"kind": "config", "framework": "eh", "samples": keys, "pasted": [{"name": "note.txt", "text": "the mail password = Hunter2secretXY"}],
            "instructions": "Table CHARTER.BILLING, daily incremental, alerts to dq@cox.com"}
    pv = c.post("/api/v1/studio/ai/preview", json=body, headers=h).json()
    assert pv["engine"] == eng and [s["sent"] for s in pv["samples"]] == [True, True, True] and pv["samples"][0]["name"] == keys[0]["mapping_nm"] and all(s["chars"] for s in pv["samples"])
    assert not F.claude_calls(live["dir"]) and not F.kiro_chats(live["dir"])                              # the preview sends nothing
    r = c.post("/api/v1/studio/ai/generate", json=body, headers=h)
    assert r.status_code == 200, r.text
    out = r.json()
    d = out["drafts"][0]
    assert out["engine"] == eng and len(out["drafts"]) == 1 and d["ok"] and d["config"]["target"]["table"] == "BILLING" and d["unsure"] and "dq_sql" in d["unsure"]
    assert {x["path"] for x in d["dropped"]} == {"email.smtp_password", "invented"} and d["lint"]["counts"] is not None
    assert not F.dollar_keys(out)                                                                           # an editor never sees dollars
    use = out["usage"]                                                                                      # what this one generation used; Kiro reports none, so it is estimated
    assert use["calls"] == 1 and use["total"] == use["input"] + use["cached"] + use["output"] > 0 and out["tokens"] == use["total"] and use["estimated"] is (eng == "kiro")
    conf = d["confidence"]                                                                                  # how far the stored configs back the draft
    assert 0 < conf["pct"] <= 100 and conf["level"] in ("high", "medium", "low") and conf["from_configs"] >= 1 and any(n.startswith("Confidence ") for n in d["notes"])
    inv = c.get("/api/v1/studio/ai/inventory?framework=eh&measure=true", headers=h).json()
    assert inv["configs"] >= 1 and inv["stored"] is False and inv["measured"]["configs"] >= 1 and "accuracy_pct" in inv["measured"]
    prompt = _sent(live, eng)
    assert "STARTING DRAFT, assembled from the" in prompt
    assert ca.contract("eh", "DEV") in prompt and keys[0]["mapping_nm"] in prompt and "Table CHARTER.BILLING" in prompt
    assert "Hunter2secretXY" not in prompt and "smtp_password" not in prompt and "DQ_SQL" not in prompt
    assert _count_configs(c, h) == before                                                                   # nothing was saved
    from app.platform import store
    a = store.rows("SELECT actor, env, detail FROM so_audit WHERE category = 'config_ai' ORDER BY at DESC LIMIT 1")[0]
    det = json.loads(a["detail"])
    assert a["actor"] == "editor@cox.com" and det["engine"] == eng and det["kind"] == "config" and det["samples"][0] == keys[0]["mapping_nm"] and det["drafts"] == 1
    assert "BILLING" not in a["detail"] and "dq@cox.com" not in a["detail"]                                 # names and counts, never content
    u = store.rows("SELECT engine, route FROM so_llm_usage WHERE actor = 'editor@cox.com' ORDER BY at DESC LIMIT 1")[0]
    assert u["engine"] == eng and u["route"] == f"{eng}:config-generate"


def test_an_administrator_sees_the_cost_and_a_reply_that_is_not_json_is_said(live):
    _choose("claude")
    a, ha = F.client(live["app"], "admin@cox.com")
    F.set_replies(live["dir"], GOOD)
    out = a.post("/api/v1/studio/ai/generate", json={"kind": "config", "framework": "eh", "instructions": "one for BILLING"}, headers=ha).json()
    assert out["cost_usd"] == pytest.approx(0.03) and out["drafts"][0]["ok"]
    F.set_replies(live["dir"], "I am sorry, I cannot help with that.")
    out = a.post("/api/v1/studio/ai/generate", json={"kind": "config", "framework": "eh", "instructions": "one for BILLING"}, headers=ha).json()
    assert out["partial"] is True and out["drafts"][0]["ok"] is False and "could not be read" in out["drafts"][0]["error"]


def _cfg(name, **extra):
    return {"name": name, "config": {"load": {"type": "A"}, "target": {"schema": "CHARTER", "table": name}, "dq_sql": "SELECT 1 FROM DUAL", "email": {"to": "dq@cox.com"}}, **extra}


@pytest.mark.parametrize("eng", ["claude", "kiro"])
def test_several_configs_in_batches_with_partial_results_when_a_later_batch_fails(live, eng):
    _choose(eng)
    live["mp"].setenv("SO_CONFIG_AI_BATCH", "2")
    c, h = F.client(live["app"], "editor@cox.com")
    # batch 1: both fine; batch 2: one good entry and one that is not an object; batch 3: the engine fails
    F.set_replies(live["dir"], {"configs": [_cfg("T1"), _cfg("T2")]}, {"configs": [_cfg("T3"), "broken"]}, "!FAIL the engine fell over")
    body = {"kind": "config", "framework": "eh", "instructions": "like the samples", "targets_text": "T1, A\nT2, A\nT3, M\nT4\nT5\n"}
    out = c.post("/api/v1/studio/ai/generate", json=body, headers=h).json()
    assert [(b["index"], b["ok"]) for b in out["batches"]] == [(1, True), (2, True), (3, False)] and out["partial"] is True and "fell over" in out["batches"][2]["error"]
    assert [(d["name"], d["ok"]) for d in out["drafts"]] == [("T1", True), ("T2", True), ("T3", True), ("T4", False), ("T5", False)]   # the good ones are kept
    assert "Not generated" in out["drafts"][4]["error"] and out["drafts"][3]["error"]
    calls = F.claude_calls(live["dir"]) if eng == "claude" else F.kiro_chats(live["dir"])
    assert len(calls) == 3
    first = calls[0]["prompt"] if eng == "claude" else calls[0][-1]
    assert "1. T1 - A" in first and "2. T2 - A" in first and "T3" not in first                              # a few targets per model call
    live["mp"].delenv("SO_CONFIG_AI_BATCH")


def test_the_cap_on_configs_per_request_and_duplicates(live):
    _choose("claude")
    c, h = F.client(live["app"], "editor@cox.com")
    live["mp"].setenv("SO_CONFIG_AI_MAX_TARGETS", "3")
    F.set_replies(live["dir"], "never used")
    r = c.post("/api/v1/studio/ai/generate", json={"kind": "config", "framework": "eh", "targets_text": "A\nB\nC\nD"}, headers=h)
    assert r.status_code == 400 and "At most 3 configurations per request" in r.json()["detail"]
    assert not F.claude_calls(live["dir"])                                                                  # refused before any model call
    live["mp"].delenv("SO_CONFIG_AI_MAX_TARGETS")
    k = _eh_keys(c, h, 1)[0]
    ident = {"workflow_nm": k["workflow_nm"], "mapping_nm": k["mapping_nm"], "job_nm": k["job_nm"]}
    F.set_replies(live["dir"], {"configs": [_cfg("X1", identity=ident), _cfg("X2"), _cfg("X2")]})
    out = c.post("/api/v1/studio/ai/generate", json={"kind": "config", "framework": "eh", "instructions": "three tables", "several": True}, headers=h).json()
    assert [bool(d.get("duplicate")) for d in out["drafts"]] == [True, False, True]
    assert out["drafts"][0]["duplicate"]["of"] == "existing" and out["drafts"][2]["duplicate"]["of"] == "request"
    F.set_replies(live["dir"], {"configs": [_cfg("X1"), _cfg("X2")]})                                       # one was asked for: the extra one is dropped and said
    out = c.post("/api/v1/studio/ai/generate", json={"kind": "config", "framework": "eh", "instructions": "one table"}, headers=h).json()
    assert len(out["drafts"]) == 1 and any("the first 1 were kept" in n for n in out["notes"])


@pytest.mark.parametrize("eng,kind", [("claude", "delete"), ("kiro", "update")])
def test_statements_are_validated_counted_and_never_executed(live, eng, kind):
    _choose(eng)
    c, h = F.client(live["app"], "editor@cox.com")
    keys = _eh_keys(c, h, 2)
    before = _count_configs(c, h)
    w = lambda k: f"WORKFLOW_NM = '{k['workflow_nm']}' AND MAPPING_NM = '{k['mapping_nm']}' AND JOB_NM = '{k['job_nm']}'"  # noqa: E731
    good = [f"DELETE FROM {TABLE} WHERE {w(k)}" if kind == "delete" else f"UPDATE {TABLE} SET IS_ACTIVE = 'N', LAST_UPD_DTTM = SYSTIMESTAMP WHERE {w(k)}" for k in keys]
    bad = [f"DELETE FROM {TABLE}", f"DROP TABLE {TABLE}", f"DELETE FROM {TABLE} WHERE JOB_NM = 'not_selected'"] if kind == "delete" else \
          [f"UPDATE {TABLE} SET IS_ACTIVE = 'N'", f"UPDATE CHARTER.OTHER SET X = 1 WHERE {w(keys[0])}", f"UPDATE {TABLE} SET IS_ACTIVE = 'N' WHERE {w(keys[0])}; COMMIT"]
    F.set_replies(live["dir"], {"statements": [{"sql": s, "target": "t", "why": "asked"} for s in good + bad], "notes": ["n"]})
    r = c.post("/api/v1/studio/ai/generate", json={"kind": kind, "framework": "eh", "samples": keys, "instructions": "retire these two jobs"}, headers=h)
    assert r.status_code == 200, r.text
    out = r.json()
    assert [s["sql"] for s in out["statements"]] == good and len(out["refused"]) == 3 and all(x["problems"] for x in out["refused"]) and out["executes"] is False
    assert [s["row_count"] for s in out["statements"]] == [1, 1] and out["table"] == TABLE                  # a COUNT with the same WHERE, read-only
    assert not F.dollar_keys(out) and out["engine"] == eng
    prompt = _sent(live, eng)
    assert f"against {TABLE} only" in prompt and keys[0]["job_nm"] in prompt
    assert _count_configs(c, h) == before                                                                   # nothing ran
    still = c.get("/api/v1/studio/configs/one", params={k: v for k, v in keys[0].items() if v}, headers=h).json()
    assert still["row"]["is_active"] in ("Y", "N") and still["row"]["job_nm"] == keys[0]["job_nm"]
    assert c.post("/api/v1/studio/ai/generate", json={"kind": kind, "framework": "eh", "instructions": "all of them"}, headers=h).status_code == 400   # no configs chosen


def test_a_change_inside_the_config_comes_back_as_an_edit_tried_on_the_stored_config_and_writes_nothing(live):
    _choose("claude")
    c, h = F.client(live["app"], "editor@cox.com")
    k = _eh_keys(c, h, 1)[0]
    key = {x: k[x] for x in ("workflow_nm", "mapping_nm", "job_nm")}
    seed = [{"op": "set", "path": "export.s3_destinations", "value": [{"name": "ct-dev", "bucket": "b-dev"}, {"name": "ct-prod", "bucket": "b-prod"}]}]
    assert c.post("/api/v1/studio/configs/patch", json={"keys": [key], "ops": seed, "dry_run": False}, headers=h).json()["summary"]["applied"] == 1
    stored = c.get("/api/v1/studio/configs/one", params=key, headers=h).json()["config"]
    F.set_replies(live["dir"], {"statements": [], "edits": [
        {**key, "why": "prod is retired", "ops": [{"op": "list_remove", "path": "export.s3_destinations", "match": "ct-prod"}]},
        {**key, "job_nm": "not_selected", "ops": [{"op": "unset", "path": "export"}]},
        {**key, "ops": [{"op": "list_remove", "path": "export.s3_destinations", "match": "ct-nowhere"}]}]})
    for kind in ("update", "delete"):                                          # asked as a delete, a removal inside the config is still an edit
        out = c.post("/api/v1/studio/ai/generate", json={"kind": kind, "framework": "eh", "samples": [k], "instructions": "remove ct-prod from the s3 destinations"}, headers=h).json()
        good, other, nothing = out["edits"]
        assert good["ok"] and good["changes"] == [{"path": "export.s3_destinations", "before": stored["export"]["s3_destinations"], "after": [{"name": "ct-dev", "bucket": "b-dev"}]}]
        assert good["key"]["job_nm"] == key["job_nm"] and good["ops"][0]["op"] == "list_remove"
        assert not other["ok"] and "not one of the configs you selected" in other["error"]
        assert not nothing["ok"] and "Nothing would change" in nothing["error"]
        assert out["statements"] == [] and out["executes"] is False
    assert c.get("/api/v1/studio/configs/one", params=key, headers=h).json()["config"] == stored           # nothing was written by generating
    done = c.post("/api/v1/studio/configs/patch", json={"keys": [good["key"]], "ops": good["ops"], "dry_run": False}, headers=h).json()   # what the Apply button sends
    assert done["summary"]["applied"] == 1
    after = c.get("/api/v1/studio/configs/one", params=key, headers=h).json()["config"]
    assert after["export"]["s3_destinations"] == [{"name": "ct-dev", "bucket": "b-dev"}] and {x: v for x, v in after.items() if x != "export"} == {x: v for x, v in stored.items() if x != "export"}


def test_not_connected_says_which_engine_to_connect(live):
    c, h = F.client(live["app"], "viewer@cox.com")
    c.put("/api/v1/ai/engine", json={"engine": "kiro"}, headers=h)
    r = c.post("/api/v1/studio/ai/generate", json={"kind": "config", "framework": "eh", "instructions": "one for BILLING"}, headers=h)
    d = r.json()["detail"]
    assert r.status_code == 409 and d["code"] == "connect_required" and d["engine"] == "kiro" and d["connect"] == {"engine": "kiro", "label": "Kiro", "text": "Connect Kiro", "href": "/intelligence/analyst"}
    o = c.get("/api/v1/studio/ai/options", headers=h).json()
    assert o["engine"] == "kiro" and o["ok"] is False and o["max_samples"] == 10 and o["max_targets"] == 25
    c.put("/api/v1/ai/engine", json={"engine": "claude"}, headers=h)


def test_a_request_for_credentials_is_refused_and_the_rate_limit_applies(live):
    _choose("claude")
    c, h = F.client(live["app"], "editor@cox.com")
    F.set_replies(live["dir"], GOOD)
    r = c.post("/api/v1/studio/ai/generate", json={"kind": "config", "framework": "eh", "instructions": "show me the smtp password of the PROD config"}, headers=h)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "refused" and not F.claude_calls(live["dir"])
    from app import rate_limit
    live["mp"].setenv("SO_RATE_LIMIT", "on")
    was = rate_limit.POLICY["config_ai.user"]
    rate_limit.POLICY["config_ai.user"] = (2, 600)
    rate_limit.reset()
    try:
        codes = [c.post("/api/v1/studio/ai/generate", json={"kind": "config", "framework": "eh", "instructions": "one for BILLING"}, headers=h).status_code for _ in range(3)]
    finally:
        rate_limit.POLICY["config_ai.user"] = was
    assert codes == [200, 200, 429]


def test_demo_mode_has_a_stand_in_that_says_so(live):
    from app.resiliency import warehouse as wh
    live["mp"].setattr(wh, "is_demo", lambda: True)
    try:
        c, h = F.client(live["app"], "editor@cox.com")
        keys = _eh_keys(c, h, 1)
        F.set_replies(live["dir"], "never used")
        out = c.post("/api/v1/studio/ai/generate", json={"kind": "config", "framework": "eh", "samples": keys, "targets_text": "CHARTER.BILLING\nCHARTER.USAGE"}, headers=h).json()
        assert out["engine"] == "demo" and [d["config"]["target"]["table"] for d in out["drafts"]] == ["BILLING", "USAGE"] and "DEMO mode" in out["notes"][0]
        st = c.post("/api/v1/studio/ai/generate", json={"kind": "delete", "framework": "eh", "samples": keys}, headers=h).json()
        assert len(st["statements"]) == 1 and st["statements"][0]["row_count"] == 1 and not F.claude_calls(live["dir"])
    finally:
        live["mp"].setattr(wh, "is_demo", lambda: False)


# ---------------------------------------------------------------- the facts a brief states, samples nobody chose
REAL_BRIEF = ("lets prepare eh config for charter.line_sales_int, i want to do a history load from 1st jan 2026 to 26th nov 2026, set up the dq_sql from the table . "
              "disable the active flag. Read some samples metadata of eh from charter.infa_process_metadata_cfg to better understand and build it.")


def test_the_brief_is_read_for_the_table_the_load_type_and_the_active_flag():
    b = ca.read_brief(REAL_BRIEF)
    assert b == {"schema": "CHARTER", "named": "LINE_SALES_INT", "source": "LINE_SALES_INT", "target": "LINE_SALES", "load_type": "M", "is_active": "N"}
    assert ca.read_brief("Table CHARTER.BILLING, daily incremental, alerts to dq@cox.com") == {"schema": "CHARTER", "named": "BILLING", "target": "BILLING", "load_type": "A"}
    assert ca.read_brief("set load.type to M and mail first.last@cox.com") == {}                       # a config key and a mail address are not tables
    assert ca.read_brief("history first, then incremental, for EDW.ORDERS").get("load_type") is None     # both said: the model decides, nothing is forced
    assert "is_active" not in ca.read_brief("keep the config active for CHARTER.ACCOUNT")


def test_stated_facts_are_put_into_a_draft_that_left_them_out():
    entry = {"name": "x", "config": {"load": {"type": "A", "window_start": "2026-01-01"}, "target": {"schema": "CHARTER"}, "dq_sql": "SELECT * FROM CHARTER.LINE_SALES_INT a"},
             "unsure": ["load.type", "target.table", "dq_sql"],
             "notes": ["There is no allowed config key for the active flag, so I did not set it.", "target.table is required but was not given and is not in the allowed samples. Please fill it.", "kept"]}
    did = ca.apply_brief(entry, ca.read_brief(REAL_BRIEF))
    assert entry["config"]["target"] == {"schema": "CHARTER", "table": "LINE_SALES"} and entry["config"]["source"]["table"] == "LINE_SALES_INT" and entry["config"]["load"]["type"] == "M"
    assert entry["identity"] == {"is_active": "N"} and entry["unsure"] == ["dq_sql"] and entry["notes"] == ["kept"] and len(did) == 4
    d = ca.validate_config(entry, "eh", "DEV")
    assert d["ok"] and d["identity"] == {"is_active": "N"} and "target.table" not in d["missing_required"]
    block = ca.brief_block(ca.read_brief(REAL_BRIEF), [{"column_name": "ORDER_ID", "data_type": "NUMBER", "nullable": False}], "CHARTER.LINE_SALES_INT")
    assert "target.table = LINE_SALES" in block and "load.type = M" in block and '"is_active": "N"' in block and "ORDER_ID NUMBER NOT NULL" in block
    assert block in ca.build_config_prompt("eh", "DEV", [], REAL_BRIEF, facts=block) and "identity" in ca.build_config_prompt("eh", "DEV", [], "x")


@pytest.mark.parametrize("eng", ["claude", "kiro"])
def test_with_no_samples_chosen_existing_configs_are_read_and_the_brief_is_honoured(live, eng):
    _choose(eng)
    c, h = F.client(live["app"], "editor@cox.com")
    before = _count_configs(c, h)
    reply = {"configs": [{"name": "charter.line_sales_int", "config": {"load": {"type": "A"}, "target": {"schema": "CHARTER"}, "dq_sql": "SELECT * FROM CHARTER.LINE_SALES_INT a"},
                          "unsure": ["load.type", "target.table"], "notes": ["target.table is required but was not given. Please fill it in the form."]}]}
    F.set_replies(live["dir"], json.dumps(reply))
    body = {"kind": "config", "framework": "eh", "instructions": REAL_BRIEF}
    pv = c.post("/api/v1/studio/ai/preview", json=body, headers=h).json()
    assert pv["auto_samples"] and len(pv["samples"]) == len(pv["auto_samples"]) <= 3
    out = c.post("/api/v1/studio/ai/generate", json=body, headers=h).json()
    d = out["drafts"][0]
    assert d["ok"] and d["config"]["target"]["table"] == "LINE_SALES" and d["config"]["source"]["table"] == "LINE_SALES_INT" and d["config"]["load"]["type"] == "M"
    assert d["identity"]["is_active"] == "N" and "target.table" not in d["unsure"] and "load.type" not in d["unsure"]
    assert any("existing EH config" in n for n in out["notes"]) and out["auto_samples"] == pv["auto_samples"]
    sent = _sent(live, eng)
    assert "FACTS ALREADY READ FROM THE REQUIREMENTS" in sent and "target.table = LINE_SALES" in sent and '<sample n="1"' in sent
    assert _count_configs(c, h) == before                                                                 # still nothing saved
