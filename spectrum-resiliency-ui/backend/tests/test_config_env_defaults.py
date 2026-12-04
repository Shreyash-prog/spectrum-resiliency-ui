"""Configurations: one key per meaning, encryption-off validation, environment defaults, cross-environment compare."""
import copy
import os

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

from app.services import config_env_compare, config_lint, env_defaults, s3_config_builder  # noqa: E402
from app.services.config_normalize import duplicates_in, normalize_config  # noqa: E402

DQ = "SELECT CASE WHEN A.X IS NULL THEN 'E1' END AS ERROR_CODE FROM CHARTER.T A WHERE A.SNAPSHOT_DT BETWEEN :window_start AND :window_end"


def eh(**over):
    cfg = {"source": {"schema": "CHARTER", "table": "T"}, "target": {"schema": "CHARTER", "table": "T_INT", "partition_key": "SNAPSHOT_DT"},
           "error": {"schema": "CHARTER", "table": "ERR_T"}, "load": {"type": "A"}, "dq_sql": DQ,
           "logging": {"log_dir": "/tmp"}, "email": {"to": "a@x.com"}}
    cfg.update(over)
    return cfg


ROW = {"workflow_nm": "w", "mapping_nm": "m", "job_nm": "j", "is_active": "Y"}


def s3(enc=None, **src):
    return {"mode": "TABLE_TO_S3", "table_to_s3_config": {
        "source": {"table": "CHARTER.ACCOUNT", "select_list": [{"expr": "A", "alias": "A"}], **src},
        "load": {"type": "A"}, "runtime": {"log_dir": "/tmp/x"},
        "encryption": enc if enc is not None else {"enabled": True, "type": "gpg"},
        "target": {"destinations": [{"name": "cx-prod", "s3_path": "s3://b/x", "key_template": "k", "exists_behavior": "overwrite",
                                     "upload_variant": "COMPRESSED"}]}}}


def errors(cfg, row=ROW, fw=None):
    return [i for i in config_lint.lint(cfg, row, framework=fw)["issues"] if i["severity"] == "error"]


# ------------------------------------------------------------------ item 1: one dq_sql
def test_dq_sql_alias_is_migrated_not_duplicated():
    cfg = eh()
    cfg["DQ_SQL"] = cfg.pop("dq_sql")
    out = normalize_config(cfg)
    assert out["dq_sql"] == DQ and "DQ_SQL" not in out
    assert "DQ_SQL" in cfg                      # the input is not mutated


def test_dq_sql_present_in_both_places_keeps_the_real_one():
    out = normalize_config(eh(DQ_SQL="SELECT 1 FROM DUAL"))
    assert out["dq_sql"] == DQ and "DQ_SQL" not in out


def test_dq_sql_is_required_only_when_missing_everywhere():
    only_alias = eh()
    only_alias["DQ_SQL"] = only_alias.pop("dq_sql")
    assert not [e for e in errors(only_alias, fw="eh") if "dq_sql" in e["path"].lower() or "DQ SQL" in e["message"]]
    neither = eh()
    neither.pop("dq_sql")
    assert any("DQ SQL is required" in e["message"] for e in errors(neither, fw="eh"))


def test_registry_has_one_active_dq_sql_field():
    from app.services import field_registry
    fields = field_registry.load()["frameworks"]["eh"]["fields"]
    active = [f["path"] for f in fields if f["path"].lower() == "dq_sql" and f.get("status") != "deprecated"]
    assert active == ["dq_sql"]


# ------------------------------------------------------------------ item 2: encryption off
def test_encryption_off_does_not_require_the_keys():
    off = s3(enc={"enabled": False, "type": "gpg"})
    assert not [e for e in errors(off) if "encryption" in e["path"]]
    # a blank key left over from an older form is dropped too
    blank = s3(enc={"enabled": False, "type": "gpg", "recipient": "", "gpg_home": ""})
    assert normalize_config(blank)["table_to_s3_config"]["encryption"] == {"enabled": False, "type": "gpg"}


def test_encryption_on_still_requires_the_keys():
    on = s3(enc={"enabled": True, "type": "gpg"})
    paths = {e["path"] for e in errors(on)}
    assert "table_to_s3_config.encryption.recipient" in paths and "table_to_s3_config.encryption.gpg_bin" in paths


def test_keys_set_while_off_are_kept():
    cfg = s3(enc={"enabled": False, "type": "gpg", "recipient": "AB CD"})
    assert normalize_config(cfg)["table_to_s3_config"]["encryption"]["recipient"] == "AB CD"


def test_gpg_defaults_per_environment_exactly_as_given():
    assert env_defaults.gpg_defaults("DEV")["recipient"] == "A32E 5183 FE0C 32A5 7C97 A0FE 3F8D 33A0 32A6 2060"
    assert env_defaults.gpg_defaults("QA")["recipient"] == "A32E 5183 FE0C 32A5 7C97 A0FE 3F8D 33A0 32A6 2060"
    assert env_defaults.gpg_defaults("PROD")["recipient"] == "C051 37B0 AFB7 A26F 0DEB FCD3 D63C 3A7B 61CC 7D96"
    base = "/opt/app/Informatica/scripts/biday1rpt_horizon/"
    assert [env_defaults.gpg_defaults(e)["gpg_home"] for e in ("DEV", "QA", "PROD")] == [base + ".gnupg_dev", base + ".gnupg_qa", base + ".gnupg_prd"]


def _payload(**kw):
    from app.schemas.s3_schemas import S3ConfigPayload
    return S3ConfigPayload(workflow_nm="w", mapping_nm="m", job_nm="j", source_table="CHARTER.ACCOUNT", load_start="2026-01-01",
                           load_end="2026-01-02", **kw)


@pytest.mark.parametrize("env", ["DEV", "QA", "PROD"])
def test_builder_uses_environment_gpg_and_s3(env):
    cfg = s3_config_builder.build_s3_config_json(_payload(), env=env)["table_to_s3_config"]
    assert cfg["encryption"]["gpg_home"] == env_defaults.GPG_HOME[env]
    assert cfg["encryption"]["recipient"] == env_defaults.GPG_RECIPIENT[env]
    d = {x["name"]: x for x in cfg["target"]["destinations"]}
    assert d["cx-prod"]["s3_path"] == env_defaults.s3_path(env, "cx-prod", "account", "A")
    assert d["ct-prod"]["s3_path"] == env_defaults.s3_path(env, "ct-prod", "account", "A")
    assert all(x["exists_behavior"] == "overwrite" for x in d.values())


def test_builder_encryption_off_emits_no_keys():
    enc = s3_config_builder.build_s3_config_json(_payload(encryption_enabled=False), env="PROD")["table_to_s3_config"]["encryption"]
    assert enc == {"enabled": False, "type": "gpg"}


# ------------------------------------------------------------------ item 3 / 6: S3 paths per environment
def test_s3_paths_per_environment_exactly_as_given():
    p = env_defaults.s3_path
    assert p("DEV", "cx-prod", "ACCOUNT", "A") == "s3://cci-edie-charter-integration-dev/data/bi/account/incremental"
    assert p("DEV", "ct-prod", "CHARTER.ACCOUNT", "M") == "s3://ext-pi-cox-bi/data/bi/dev/account/history"
    assert p("QA", "cx-prod", "account", "A") == "s3://cci-edie-charter-integration-qa/data/bi/account/incremental"
    assert p("QA", "ct-prod", "account", "A") == "s3://ext-pi-cox-bi/data/bi/dev/account/incremental"      # 'dev' for QA as given
    assert p("PROD", "cx-prod", "account", "M") == "s3://cci-edie-charter-integration-prod/data/bi/account/history"
    assert p("PROD", "ct-prod", "account", "A") == "s3://ext-pi-cox-bi/data/bi/prd/account/incremental"
    assert env_defaults.QA_CT_PROD_ENV_SEGMENT == "dev"
    assert p("PROD", "custom", "account") is None


def test_registry_hands_the_ui_the_constants_of_the_request_environment(client_factory):
    c, headers = client_factory
    for env in ("DEV", "QA", "PROD"):
        r = c.get("/api/v1/studio/registry", headers=headers(env)).json()
        assert r["env"] == env
        assert r["constants"]["s3_base_cx_prod"] == env_defaults.S3_BASES[env]["cx-prod"]
        assert r["constants"]["gpg_home"] == env_defaults.GPG_HOME[env]
    dest = next(f for f in r["frameworks"]["s3"]["fields"] if f["path"] == "table_to_s3_config.target.destinations")
    assert next(i for i in dest["item_fields"] if i["key"] == "exists_behavior")["default"] == "overwrite"
    assert next(i for i in dest["item_fields"] if i["key"] == "s3_path")["derive"].startswith("{item.name|s3base}")


# ------------------------------------------------------------------ items 4 / 5
def test_select_columns_is_migrated_into_the_select_list_and_never_kept():
    cfg = s3()
    src = cfg["table_to_s3_config"]["source"]
    del src["select_list"]
    src["select_columns"] = [{"expr": "X", "alias": "X"}]
    out = normalize_config(cfg)["table_to_s3_config"]["source"]
    assert out["select_list"] == [{"expr": "X", "alias": "X"}] and "select_columns" not in out


def test_select_list_wins_when_both_are_present():
    out = normalize_config(s3(select_columns=[{"expr": "OLD", "alias": "OLD"}]))["table_to_s3_config"]["source"]
    assert out["select_list"] == [{"expr": "A", "alias": "A"}] and "select_columns" not in out


def test_alias_filter_and_order_keys_are_dropped_but_the_consumed_ones_stay():
    out = normalize_config(s3(additional_filter_sql="X=1", order_by_sql="A", order_by="B"))["table_to_s3_config"]["source"]
    assert out["extra_where"] == "X=1" and out["order_by"] == "B"
    assert not {"additional_filter_sql", "order_by_sql", "select_columns"} & set(out)
    eh_out = normalize_config(eh(source={"schema": "C", "table": "T", "additional_filter_sql": "Y=2"}))
    assert eh_out["source"] == {"schema": "C", "table": "T", "extra_where": "Y=2"}
    assert duplicates_in(eh_out) == [] and duplicates_in(s3(order_by_sql="A")) == ["table_to_s3_config.source.order_by_sql"]


def test_no_backend_consumer_reads_the_dropped_keys():
    """Grep guard for item 5: nothing in the backend reads these keys (only the normaliser and the registry mention them)."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / "app"
    allowed = {"config_normalize.py"}
    import re
    pat = re.compile(r"""["'](select_columns|order_by_sql|additional_filter_sql)["']""")      # a key lookup, not a comment
    hits = [p.name for p in root.rglob("*.py") if p.name not in allowed and pat.search(p.read_text(encoding="utf-8", errors="ignore"))]
    assert hits == []


def test_bulk_save_never_writes_the_alias_keys(client_factory, monkeypatch):
    c, headers = client_factory
    from app.services import repository
    seen = {}
    monkeypatch.setattr(repository, "bulk_write", lambda ops, **kw: seen.setdefault("ops", ops) and [{"ok": True} for _ in ops])
    cfg = eh()
    cfg["DQ_SQL"] = "SELECT 1 FROM DUAL"
    cfg["source"]["additional_filter_sql"] = "A=1"
    item = {"workflow_nm": "wf_norm", "mapping_nm": "m_norm", "job_nm": "j_norm", "config": cfg, "framework": "eh"}
    r = c.post("/api/v1/studio/configs/bulk", json={"op": "create", "items": [item], "dry_run": False}, headers=headers("DEV"))
    assert r.status_code == 200, r.text
    written = seen["ops"][0]["config"]
    assert "DQ_SQL" not in written and written["dq_sql"] == DQ
    assert written["source"].get("extra_where") == "A=1" and "additional_filter_sql" not in written["source"]


# ------------------------------------------------------------------ item 7: compare across environments
def test_diff_statuses_and_env_expected_flags():
    left = {"a": 1, "same": "x", "table_to_s3_config": {"encryption": {"gpg_home": "/q", "recipient": "R1"},
                                                          "target": {"destinations": [{"name": "cx-prod", "s3_path": "s3://qa/x"}]}}, "gone": True}
    right = {"a": 2, "same": "x", "new": 1, "table_to_s3_config": {"encryption": {"gpg_home": "/p", "recipient": "R2"},
                                                                     "target": {"destinations": [{"name": "cx-prod", "s3_path": "s3://prod/x"}]}}}
    d = config_env_compare.diff_configs(left, right)
    by = {r["path"]: r for r in d["rows"]}
    assert by["a"]["status"] == "changed" and not by["a"]["env_expected"]
    assert by["same"]["status"] == "same"
    assert by["new"]["status"] == "added" and by["gone"]["status"] == "removed"
    for p in ("table_to_s3_config.encryption.gpg_home", "table_to_s3_config.encryption.recipient", "table_to_s3_config.target.destinations[0].s3_path"):
        assert by[p]["status"] == "changed" and by[p]["env_expected"], p
    s = d["summary"]
    assert (s["added"], s["removed"], s["changed"], s["env_expected"], s["differ_excluding_env"]) == (1, 1, 4, 3, 3)


def test_compare_envs_reads_each_side_in_its_own_environment_and_only_selects(monkeypatch):
    from app import database
    from app.services import repository
    calls = []

    def fake_get(w, m, j, *, connection=None):
        env = database.get_current_env()
        calls.append(env)
        return {"config_json": {"x": env, "dq_sql": DQ, "DQ_SQL": "legacy"}, "last_upd_dttm": "t", "_source_db": f"C_{env}"}

    def boom(*a, **k):
        raise AssertionError("compare must not write")

    monkeypatch.setattr(repository, "get_config", fake_get)
    for fn in ("bulk_write", "insert_config", "update_config", "delete_config"):
        monkeypatch.setattr(repository, fn, boom)
    key = {"workflow_nm": "w", "mapping_nm": "m", "job_nm": "j"}
    out = config_env_compare.compare_envs({"env": "qa", **key}, {"env": "PROD", **key})
    assert calls == ["QA", "PROD"]
    rows = {r["path"]: r for r in out["rows"]}
    assert rows["x"]["left"] == "QA" and rows["x"]["right"] == "PROD" and rows["x"]["status"] == "changed"
    assert "DQ_SQL" not in rows                         # alias spellings never show up as differences
    assert out["left"]["env"] == "QA" and out["right"]["connection"] == "C_PROD"
    with pytest.raises(LookupError):
        monkeypatch.setattr(repository, "get_config", lambda *a, **k: None)
        config_env_compare.compare_envs({"env": "QA", **key}, {"env": "PROD", **key})


def test_compare_endpoint_demo_dev_vs_qa(client_factory):
    c, headers = client_factory
    qa = c.get("/api/v1/studio/configs?lint=false&framework=eh", headers=headers("QA")).json()["items"]
    assert qa, "demo seeds some QA configs"
    k = {"workflow_nm": qa[0]["workflow_nm"], "mapping_nm": qa[0]["mapping_nm"], "job_nm": qa[0]["job_nm"]}
    r = c.post("/api/v1/studio/configs/compare-env", json={"left": {"env": "QA", **k}, "right": {"env": "DEV", **k}}, headers=headers("DEV"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["left"]["env"] == "QA" and body["right"]["env"] == "DEV" and body["summary"]["total"] > 5
    missing = {**k, "mapping_nm": "nope_not_there"}
    r = c.post("/api/v1/studio/configs/compare-env", json={"left": {"env": "QA", **missing}, "right": {"env": "DEV", **k}}, headers=headers("DEV"))
    assert r.status_code == 404
    r = c.post("/api/v1/studio/configs/compare-env", json={"left": {"env": "NOPE", **k}, "right": {"env": "DEV", **k}}, headers=headers("DEV"))
    assert r.status_code == 400


def test_compare_endpoint_needs_a_role_in_both_environments(client_factory):
    c, headers = client_factory
    from app import auth
    real = auth.role_for_env
    try:
        auth.role_for_env = lambda user, env: "" if str(env).upper() == "PROD" else real(user, env)
        k = {"workflow_nm": "w", "mapping_nm": "m", "job_nm": "j"}
        r = c.post("/api/v1/studio/configs/compare-env", json={"left": {"env": "QA", **k}, "right": {"env": "PROD", **k}}, headers=headers("DEV"))
        assert r.status_code == 403
    finally:
        auth.role_for_env = real


@pytest.fixture(scope="module")
def client_factory(tmp_path_factory):
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        tok = c.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": "Spectrum!Demo2026"}).json()["token"]
        yield c, (lambda env="DEV": {"Authorization": f"Bearer {tok}", "X-EH-Env": env})
