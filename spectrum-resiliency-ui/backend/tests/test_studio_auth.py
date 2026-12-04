"""Regression tests: access control, Config Studio bulk ops, scanner, linter.

Runs the real FastAPI app in demo mode (in-memory stores seeded with
sanitized production configs).
"""
import json
import os
import time

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

from fastapi.testclient import TestClient  # noqa: E402

PW = "Spectrum!Demo2026"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as c:
        yield c


def token(c, email="admin@cox.com", pw=PW):
    r = c.post("/api/v1/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def H(tok, env="DEV"):
    return {"Authorization": f"Bearer {tok}", "X-EH-Env": env}


# ----------------------------------------------------------------- auth

def test_session_is_six_hours(client):
    import jwt
    body = client.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": PW}).json()
    claims = jwt.decode(body["token"], options={"verify_signature": False})
    assert claims["exp"] - claims["iat"] == 6 * 3600
    assert body["session_minutes"] == 360
    assert body["env_access"] == {"DEV": "ADMIN", "QA": "ADMIN", "PROD": "ADMIN"}


def test_self_reset_and_legacy_login_are_closed(client):
    r = client.post("/api/v1/auth/self-reset-password", json={"email": "admin@cox.com", "new_password": "X!xxxxxxxxxx1", "confirm_password": "X!xxxxxxxxxx1"})
    assert r.status_code == 403
    assert client.post("/api/v1/auth/login", json={"email": "legacy.person@cox.com"}).status_code == 410


def test_disabling_a_user_revokes_their_live_token(client):
    admin = token(client)
    ed = token(client, "editor@cox.com")
    assert client.get("/api/v1/studio/configs?lint=false", headers=H(ed)).status_code == 200
    assert client.patch("/api/v1/admin/users/editor@cox.com/status", json={"status": "disabled"}, headers=H(admin)).status_code == 200
    r = client.get("/api/v1/studio/configs?lint=false", headers=H(ed))
    assert r.status_code == 401 and "disabled" in r.text
    client.patch("/api/v1/admin/users/editor@cox.com/status", json={"status": "active"}, headers=H(admin))


def test_demoting_takes_effect_immediately(client):
    admin = token(client)
    ed = token(client, "editor@cox.com")
    item = {"workflow_nm": "wf_t1", "mapping_nm": "m_t1", "job_nm": "j_t1", "config": {"mode": "TABLE_TO_S3"}}
    client.patch("/api/v1/admin/users/editor@cox.com/role", json={"role": "viewer"}, headers=H(admin))
    r = client.post("/api/v1/studio/configs/bulk", json={"op": "create", "items": [item]}, headers=H(ed))
    assert r.status_code == 403
    client.patch("/api/v1/admin/users/editor@cox.com/role", json={"role": "editor"}, headers=H(admin))


def test_password_change_invalidates_old_tokens(client):
    old = token(client, "viewer@cox.com")
    time.sleep(1.1)
    r = client.post("/api/v1/auth/change-password", headers=H(old), json={
        "current_password": PW, "new_password": "Brand-New!Passw0rd77", "confirm_password": "Brand-New!Passw0rd77"})
    assert r.status_code == 200 and r.json()["token"]
    assert client.get("/api/v1/auth/me", headers=H(old)).status_code == 401
    assert client.get("/api/v1/auth/me", headers=H(r.json()["token"])).status_code == 200


def test_env_scoped_user(client):
    t = token(client, "qa.editor@spectrum.com")
    assert client.get("/api/v1/studio/configs?lint=false", headers=H(t, "PROD")).status_code == 403
    assert client.get("/api/v1/metadata/schemas?env=PROD", headers=H(t, "DEV")).status_code == 403
    assert client.post("/api/v1/studio/configs/delete", headers=H(t, "QA"), json={
        "keys": [{"workflow_nm": "a", "mapping_nm": "b", "job_nm": "c"}], "confirm_text": "DELETE"}).status_code == 403
    me = client.get("/api/v1/auth/me", headers=H(t)).json()
    assert me["env_access"] == {"DEV": "EDITOR", "QA": "VIEWER", "PROD": ""}


def test_env_is_per_request_not_global(client):
    admin = token(client)
    dev = client.get("/api/v1/studio/configs?lint=false", headers=H(admin, "DEV")).json()["total"]
    assert client.post("/api/v1/metadata/switch-environment?env=PROD", headers=H(admin)).status_code == 200
    # someone else's DEV request is unaffected by that switch
    ed = token(client, "editor@cox.com")
    assert client.get("/api/v1/studio/configs?lint=false", headers=H(ed, "DEV")).json()["total"] == dev
    assert client.get("/api/v1/studio/configs?lint=false", headers=H(admin, "PROD")).json()["total"] != dev


def test_viewer_cannot_write_s3_configs(client):
    t = token(client, "editor@cox.com")
    client.patch("/api/v1/admin/users/editor@cox.com/role", json={"role": "viewer"}, headers=H(token(client)))
    r = client.post("/api/v1/s3-configs/delete", json={"workflow_nm": "a", "mapping_nm": "b", "job_nm": "c"}, headers=H(t))
    assert r.status_code == 403
    client.patch("/api/v1/admin/users/editor@cox.com/role", json={"role": "editor"}, headers=H(token(client)))


def test_last_admin_and_env_role_validation(client):
    a = token(client)
    assert client.patch("/api/v1/admin/users/admin@cox.com/role", json={"role": "viewer"}, headers=H(a)).status_code == 400
    r = client.patch("/api/v1/admin/users/viewer@cox.com/env-roles", json={"env_roles": "DEV:VIEWER,MARS:ADMIN"}, headers=H(a))
    assert r.status_code == 400


def test_legacy_onboarding_creates_activation_links(client):
    a = token(client)
    cands = client.get("/api/v1/admin/users/legacy-candidates", headers=H(a)).json()["candidates"]
    assert cands, "access_control.yaml lists users without accounts"
    email = cands[0]["email"]
    res = client.post("/api/v1/admin/users/onboard-legacy", json={"emails": [email]}, headers=H(a)).json()["results"][0]
    assert res["ok"] and "reset-password?token=" in res["link"]
    # migrated account cannot sign in until it activates
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "Anything!12345"})
    assert r.status_code == 403 and "activation" in r.text
    tok = res["link"].split("token=")[1]
    assert client.post("/api/v1/auth/reset-password", json={"token": tok, "new_password": "Activated!Passw0rd9", "confirm_password": "Activated!Passw0rd9"}).status_code == 200
    me = client.get("/api/v1/auth/me", headers=H(token(client, email, "Activated!Passw0rd9"))).json()
    assert me["role"] == cands[0]["role"].upper()


# ----------------------------------------------------------------- studio bulk ops

EH_CFG = None


def _eh_template(client, t):
    global EH_CFG
    if EH_CFG is None:
        items = client.get("/api/v1/studio/configs?framework=eh&lint=false", headers=H(t)).json()["items"]
        it = next(i for i in items if i["mapping_nm"] == "cmd_labor_eh_inc")
        EH_CFG = client.get("/api/v1/studio/configs/one", params={k: it[k] for k in ("workflow_nm", "mapping_nm", "job_nm")}, headers=H(t)).json()
    return json.loads(json.dumps(EH_CFG["config"]))


def test_bulk_create_dry_run_then_atomic_create(client):
    t = token(client)
    cfg = _eh_template(client, t)
    items = [{"workflow_nm": f"wf_bulk_{i}", "mapping_nm": f"cmd_bulk_{i}_eh_inc", "job_nm": f"job_bulk_{i}", "config": cfg} for i in range(3)]
    dry = client.post("/api/v1/studio/configs/bulk", json={"op": "create", "items": items, "dry_run": True}, headers=H(t)).json()
    assert dry["summary"]["ok"] == 3 and not dry["applied"]
    # one duplicate key in the batch -> atomic batch refused, nothing written
    bad = items + [items[0]]
    r = client.post("/api/v1/studio/configs/bulk", json={"op": "create", "items": bad, "dry_run": False}, headers=H(t)).json()
    assert not r["applied"] and r["results"][3]["error"] == "duplicate key in this batch"
    assert client.get("/api/v1/studio/configs/one", params={"workflow_nm": "wf_bulk_0", "mapping_nm": "cmd_bulk_0_eh_inc", "job_nm": "job_bulk_0"}, headers=H(t)).status_code == 404
    ok = client.post("/api/v1/studio/configs/bulk", json={"op": "create", "items": items, "dry_run": False}, headers=H(t)).json()
    assert ok["applied"] and ok["summary"]["applied"] == 3
    # creating again is refused (clone must rename)
    again = client.post("/api/v1/studio/configs/bulk", json={"op": "create", "items": items[:1], "dry_run": True}, headers=H(t)).json()
    assert "already exists" in again["results"][0]["error"]


def test_lint_blocks_broken_configs(client):
    t = token(client)
    cfg = _eh_template(client, t)
    cfg["abort_on_error"]["enabled"] = "Y"           # framework reads this as disabled
    del cfg["dq_sql"]
    r = client.post("/api/v1/studio/configs/bulk", json={"op": "create", "dry_run": True, "items": [
        {"workflow_nm": "wf_bad", "mapping_nm": "m_bad", "job_nm": "j_bad", "config": cfg}]}, headers=H(t)).json()
    msgs = " ".join(i["message"] for i in r["results"][0]["lint"]["issues"])
    assert not r["results"][0]["ok"]
    assert "JSON boolean" in msgs and "DQ SQL is required" in msgs


def test_update_preserves_all_keys_and_detects_concurrent_edits(client):
    t = token(client)
    key = {"workflow_nm": "wf_bulk_1", "mapping_nm": "cmd_bulk_1_eh_inc", "job_nm": "job_bulk_1"}
    full = client.get("/api/v1/studio/configs/one", params=key, headers=H(t)).json()
    cfg = full["config"]
    cfg["email"]["cc"] = "new.person@cox.com"
    upd = {**key, "config": cfg, "expected_last_upd": full["row"]["last_upd_iso"]}
    r = client.post("/api/v1/studio/configs/bulk", json={"op": "update", "items": [upd], "dry_run": False}, headers=H(t)).json()
    assert r["applied"] and r["results"][0]["changed_paths"] == ["email.cc"]
    after = client.get("/api/v1/studio/configs/one", params=key, headers=H(t)).json()["config"]
    assert after["analyze"] == EH_CFG["config"]["analyze"] and after["dq_sql"] == EH_CFG["config"]["dq_sql"]
    # the same stale timestamp again -> refused
    r2 = client.post("/api/v1/studio/configs/bulk", json={"op": "update", "items": [upd], "dry_run": False}, headers=H(t)).json()
    assert not r2["applied"] and "changed by someone else" in r2["results"][0]["error"]


def test_patch_set_unset_replace_and_columns(client):
    t = token(client)
    keys = [{"workflow_nm": f"wf_bulk_{i}", "mapping_nm": f"cmd_bulk_{i}_eh_inc", "job_nm": f"job_bulk_{i}"} for i in range(3)]
    ops = [{"op": "set", "path": "dq_alert.subject_prefix", "value": "Spectrum EH"},
           {"op": "unset", "path": "newrelic"},
           {"op": "replace_text", "path": "logging", "find": "biday1rpt_horizon_wrapper_logs", "replace": "spectrum_logs"},
           {"op": "set", "path": "@is_active", "value": "N"}]
    dry = client.post("/api/v1/studio/configs/patch", json={"keys": keys, "ops": ops, "dry_run": True}, headers=H(t)).json()
    assert all("dq_alert.subject_prefix" in r["changed_paths"] and "@is_active" in r["changed_paths"] for r in dry["results"])
    applied = client.post("/api/v1/studio/configs/patch", json={"keys": keys, "ops": ops, "dry_run": False}, headers=H(t)).json()
    assert applied["summary"]["applied"] == 3
    one = client.get("/api/v1/studio/configs/one", params=keys[0], headers=H(t)).json()
    assert one["row"]["is_active"] == "N" and "newrelic" not in one["config"]
    assert "spectrum_logs" in one["config"]["logging"]["log_dir"]


def test_patch_edits_one_entry_of_a_list_inside_config_json(client):
    t = token(client)
    key = {"workflow_nm": "wf_bulk_0", "mapping_nm": "cmd_bulk_0_eh_inc", "job_nm": "job_bulk_0"}
    seed = [{"op": "set", "path": "export.s3_destinations", "value": [{"name": "ct-dev", "bucket": "b-dev"}, {"name": "ct-prod", "bucket": "b-prod"}]}]
    assert client.post("/api/v1/studio/configs/patch", json={"keys": [key], "ops": seed, "dry_run": False}, headers=H(t)).json()["summary"]["applied"] == 1
    ops = [{"op": "list_remove", "path": "export.s3_destinations", "match": "ct-prod"},
           {"op": "list_add", "path": "export.s3_destinations", "value": {"name": "ct-qa", "bucket": "b-qa"}},
           {"op": "list_update", "path": "export.s3_destinations", "match": {"name": "ct-dev"}, "value": {"bucket": "b-dev-2"}}]
    dry = client.post("/api/v1/studio/configs/patch", json={"keys": [key], "ops": ops, "dry_run": True}, headers=H(t)).json()
    assert dry["results"][0]["after"]["export"]["s3_destinations"] == [{"name": "ct-dev", "bucket": "b-dev-2"}, {"name": "ct-qa", "bucket": "b-qa"}]
    assert dry["results"][0]["before"]["export"]["s3_destinations"][1]["name"] == "ct-prod"            # the dry run changed nothing
    none = client.post("/api/v1/studio/configs/patch", json={"keys": [key], "ops": [{"op": "list_remove", "path": "export.s3_destinations", "match": "ct-nope"}], "dry_run": True}, headers=H(t)).json()
    assert none["results"][0]["unchanged"] and "no entry" in none["results"][0]["notes"][0]
    bad = client.post("/api/v1/studio/configs/patch", json={"keys": [key], "ops": [{"op": "list_remove", "path": "export.s3_destinations"}], "dry_run": True}, headers=H(t))
    assert bad.status_code == 400


def test_bulk_delete_requires_confirmation(client):
    t = token(client)
    keys = [{"workflow_nm": f"wf_bulk_{i}", "mapping_nm": f"cmd_bulk_{i}_eh_inc", "job_nm": f"job_bulk_{i}"} for i in range(3)]
    assert client.post("/api/v1/studio/configs/delete", json={"keys": keys, "confirm_text": "yes"}, headers=H(t)).status_code == 400
    r = client.post("/api/v1/studio/configs/delete", json={"keys": keys, "confirm_text": "DELETE"}, headers=H(t)).json()
    assert r["summary"]["applied"] == 3


def test_audit_log_records_studio_changes(client):
    t = token(client)
    items = client.get("/api/v1/audit?limit=50", headers=H(t)).json()["items"]
    assert any(i["action"] == "STUDIO_DELETE" for i in items)
    assert any(i["action"] == "STUDIO_PATCH" for i in items)


def test_legacy_payload_and_inferred_rules_work(client):
    t = token(client)
    q = "/api/v1/configs/wf_charter_cdm_labor_inc/cmd_labor_eh_inc/biday1rpt_labor_eh_inc"
    assert client.get(q + "/payload", headers=H(t)).status_code == 200
    r = client.get(q + "/inferred-rules", headers=H(t)).json()
    assert len(r["rules"]) == 12 and r["parse"]["roundtrip"] == "semantic"


def test_dq_build_roundtrip(client):
    t = token(client)
    r = client.post("/api/v1/studio/dq/build", headers=H(t), json={
        "structure": {"source_schema": "CHARTER", "source_table": "X_INT", "src_alias": "A", "window_column": "SNAPSHOT_DT"},
        "rules": [{"rule_id": "NOT_NULL", "columns": ["A1", "B2"]}, {"rule_id": "DUPLICATE_CHECK", "columns": ["A1", "B2"]}]}).json()
    assert r["parse"]["stats"]["checks"] == 3 and "NN_A1" in r["dq_sql"] and "DUP_A1_B2" in r["dq_sql"]


def test_cross_db_pagination_has_no_gaps(client):
    t = token(client)
    full = client.get("/api/v1/configs?limit=1000&offset=0", headers=H(t)).json()["items"]
    paged = []
    for off in range(0, len(full), 25):
        paged += client.get(f"/api/v1/configs?limit=25&offset={off}", headers=H(t)).json()["items"]
    key = lambda r: (r["workflow_nm"], r["mapping_nm"], r["job_nm"])  # noqa: E731
    assert [key(r) for r in paged] == [key(r) for r in full]


# ----------------------------------------------------------------- scanner

def test_scanner_learns_new_keys_and_retires_removed_ones(client):
    t = token(client)
    from pathlib import Path
    src = Path("/root/.claude/uploads/0b17810b-2e66-5db7-9275-c1b88f18325a/ed65a35f-eh_framework_2.py")
    if not src.exists():
        pytest.skip("framework source not available")
    code = src.read_text()
    # simulate a framework release: one new key added, one key removed
    code = code.replace('lag_days = load.get("lag_days")', 'lag_days = load.get("lag_days")\n    _qq = load.get("quarantine_days")')
    code = code.replace('"monthly_batch_size"', '"zz_removed"').replace("'monthly_batch_size'", "'zz_removed'").replace("monthly_batch_size", "zz_removed_var")
    r = client.post("/api/v1/studio/scan", headers=H(t), data={"apply": "true"},
                    files={"eh_source": ("eh.py", code.encode(), "text/x-python")}).json()
    added = [a["path"] for a in r["frameworks"]["eh"]["added"]]
    retired = [a["path"] for a in r["frameworks"]["eh"]["retired"]]
    assert "load.quarantine_days" in added
    assert "load.monthly_batch_size" in retired
    reg = client.get("/api/v1/studio/registry", headers=H(t)).json()
    f = {x["path"]: x for x in reg["frameworks"]["eh"]["fields"]}
    assert f["load.quarantine_days"]["origin"] == "scanner"
    assert f["load.monthly_batch_size"]["status"] == "deprecated"


def test_registry_edit_requires_admin(client):
    ed = token(client, "editor@cox.com")
    r = client.patch("/api/v1/studio/registry/eh/field?path=target.table", json={"changes": {"label": "x"}}, headers=H(ed))
    assert r.status_code == 403
    a = token(client)
    r = client.patch("/api/v1/studio/registry/eh/field?path=target.table", json={"changes": {"label": "Final table"}}, headers=H(a))
    assert r.status_code == 200 and r.json()["field"]["label"] == "Final table"
