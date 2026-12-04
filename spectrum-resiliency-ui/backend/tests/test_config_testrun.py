"""Config test run: simulated steps, live metadata checks and the insert gate verdict."""
import copy
import os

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


@pytest.fixture(scope="module")
def H(client):
    tok = client.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": PW}).json()["token"]
    return {"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"}


def _one(client, H, fw, mode=None):
    items = client.get("/api/v1/studio/configs?lint=false", headers=H).json()["items"]
    it = next(i for i in items if i["framework"] == fw and (mode is None or i.get("mode") == mode))
    full = client.get("/api/v1/studio/configs/one", headers=H, params={k: it[k] for k in ("workflow_nm", "mapping_nm", "job_nm")}).json()
    return full["config"], full["row"]


def test_eh_mock_run_walks_every_step(client, H):
    cfg, row = _one(client, H, "eh")
    r = client.post("/api/v1/studio/configs/test", headers=H, json={"config": cfg, "row": row, "mode": "mock"}).json()
    ids = [s["id"] for s in r["steps"]]
    assert ids[:6] == ["window", "lock", "read", "dq", "errors", "abort"]
    assert r["insertable"] is True
    assert any(c["id"] == "db:skipped" and c["status"] == "skip" for c in r["checks"])
    # deterministic: the same config simulates the same volumes
    again = client.post("/api/v1/studio/configs/test", headers=H, json={"config": cfg, "row": row, "mode": "mock"}).json()
    assert again["steps"][2]["outputs"] == r["steps"][2]["outputs"]


def test_eh_live_checks_find_missing_tables_and_columns(client, H):
    cfg, row = _one(client, H, "eh")
    live = client.post("/api/v1/studio/configs/test", headers=H, json={"config": cfg, "row": row, "mode": "live"}).json()
    assert any(c["id"] == "db:source" and c["status"] == "pass" for c in live["checks"])
    bad = copy.deepcopy(cfg)
    bad["target"]["table"] = "NO_SUCH_TABLE_X"
    bad["target"]["partition_key"] = "NOPE"
    r = client.post("/api/v1/studio/configs/test", headers=H, json={"config": bad, "row": row, "mode": "live"}).json()
    tgt = next(c for c in r["checks"] if c["id"] == "db:target")
    assert tgt["status"] == "fail" and "was not found" in tgt["title"]


def test_errors_block_insert(client, H):
    cfg, row = _one(client, H, "eh")
    bad = copy.deepcopy(cfg)
    del bad["target"]
    r = client.post("/api/v1/studio/configs/test", headers=H, json={"config": bad, "row": row, "mode": "mock"}).json()
    assert r["verdict"] == "blocked" and r["insertable"] is False
    assert any(c["status"] == "fail" for c in r["checks"])


def test_s3_export_simulation_names_files_and_keys(client, H):
    cfg, row = _one(client, H, "s3", "TABLE_TO_S3")
    r = client.post("/api/v1/studio/configs/test", headers=H, json={"config": cfg, "row": row, "mode": "mock"}).json()
    ups = [s for s in r["steps"] if s["id"].startswith("upload")]
    assert ups and all(k.startswith("s3://") for s in ups for k in s["outputs"]["keys"])
    assert "SELECT" in r["preview"]["sql"]


def test_abort_threshold_stops_the_load(client, H):
    from app.services import config_testrun
    cfg, row = _one(client, H, "eh")
    cfg = copy.deepcopy(cfg)
    cfg["abort_on_error"] = {"enabled": True, "mode": "PERCENT", "threshold": 0.0001}
    for seed in range(40):
        r = config_testrun.run(cfg, {**row, "job_nm": f"job{seed}"}, "eh", "mock")
        if any(s["id"] == "abort" and s["status"] == "fail" for s in r["steps"]):
            assert not any(s["id"] == "load" for s in r["steps"])
            assert r["verdict"] in ("at_risk", "blocked")
            return
    pytest.skip("no simulated failures in 40 seeds")
