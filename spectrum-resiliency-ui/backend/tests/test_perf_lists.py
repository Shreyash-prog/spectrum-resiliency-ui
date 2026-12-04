"""Fast first rows: paged config list, its short-lived copy, Server-Timing, and the status-page snapshot."""
import os
import time

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="module")
def c(tmp_path_factory):
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as cl:
        tok = cl.post("/api/v1/auth/login", json={"email": "editor@cox.com", "password": "Spectrum!Demo2026"}).json()["token"]
        cl.headers.update({"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"})
        yield cl


def test_first_page_is_small_and_marked_partial(c):
    r = c.get("/api/v1/studio/configs", params={"framework": "eh", "limit": 10})
    assert r.status_code == 200
    b = r.json()
    assert 0 < len(b["items"]) <= 10 and b["partial"] is True and b["total"] >= len(b["items"])


def test_pages_do_not_repeat_rows_and_follow_the_full_list_order(c):
    full = c.get("/api/v1/studio/configs", params={"framework": "eh"}).json()["items"]
    keys = lambda items: [(i["workflow_nm"], i["mapping_nm"], i["job_nm"]) for i in items]   # noqa: E731
    p1 = c.get("/api/v1/studio/configs", params={"framework": "eh", "limit": 10}).json()["items"]
    assert keys(p1) == keys(full)[: len(p1)]
    assert len(set(keys(p1))) == len(p1)


def test_limit_is_clamped(c):
    big = c.get("/api/v1/studio/configs", params={"limit": 5000})
    full = c.get("/api/v1/studio/configs")
    assert big.status_code == 200 and big.json()["partial"] is False and len(big.json()["items"]) == len(full.json()["items"])   # more than a page = the whole list
    assert len(c.get("/api/v1/studio/configs", params={"limit": 200}).json()["items"]) <= 200
    assert c.get("/api/v1/studio/configs", params={"limit": 0}).status_code == 422
    assert c.get("/api/v1/studio/configs", params={"offset": -1, "limit": 10}).status_code == 422


def test_server_timing_and_the_short_lived_copy(c):
    from app.routers import studio
    studio._LIST_CACHE.clear()
    a = c.get("/api/v1/studio/configs", params={"framework": "s3", "limit": 10})
    assert "total;dur=" in a.headers["server-timing"] and 'source;desc="built"' in a.headers["server-timing"] and "db;dur=" in a.headers["server-timing"]
    b = c.get("/api/v1/studio/configs", params={"framework": "s3", "limit": 10})
    assert 'source;desc="cache"' in b.headers["server-timing"] and b.json() == a.json()


def test_a_config_write_drops_the_copy(c):
    from app.routers import studio
    from app.services import repository
    c.get("/api/v1/studio/configs", params={"framework": "eh", "limit": 10})
    repository._WRITE_VERSION[0] += 1                      # what every insert, update and delete does
    r = c.get("/api/v1/studio/configs", params={"framework": "eh", "limit": 10})
    assert 'source;desc="built"' in r.headers["server-timing"]
    assert studio._LIST_CACHE


def test_status_pages_send_server_timing(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata"))
    os.environ["SO_COOKIE_SECURE"] = "0"
    os.environ["SO_DEMO"] = "1"
    from app.platform import store
    store._PATH = None
    from app.unified import app
    with TestClient(app) as cl:
        h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
        assert cl.post("/api/v1/auth/login", json={"email": "editor@cox.com", "password": "Spectrum!Demo2026"}, headers=h).status_code == 200
        for path in ("/api/v1/so/command-center", "/api/v1/so/pipeline", "/api/v1/so/products"):
            r = cl.get(path, headers=h)
            assert r.status_code == 200 and "total;dur=" in r.headers["server-timing"], path


def test_status_snapshot_roundtrip_and_age(tmp_path, monkeypatch):
    monkeypatch.setenv("COX_EH_STATE_DIR", str(tmp_path))
    from app.resiliency import router as rr
    key = ("cc", "DEV")
    assert rr._snap_load(key) is None
    rr._snap_save(key, {"products": [1, 2, 3]})
    got = rr._snap_load(key)
    assert got and got[1] == {"products": [1, 2, 3]}
    assert rr._snap_load(key, max_age=-1) is None          # too old: not used
    assert rr._snap_load(("cc", "PROD")) is None           # another environment is another copy


def test_cold_page_opens_on_the_snapshot_then_refreshes(tmp_path, monkeypatch):
    monkeypatch.setenv("COX_EH_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("SO_STATUS_CACHE_SEC", "30")
    monkeypatch.setenv("SO_WARM", "0")
    from app.resiliency import router as rr
    key = ("snaptest", "DEV")
    rr._PAGE_CACHE.pop(key, None)
    rr._snap_save(key, {"v": "old"})
    built = []

    def build():
        time.sleep(0.2)
        built.append(1)
        return {"v": "new"}
    t0 = time.time()
    first = rr._page_cached(key, build, warm=False)
    assert first == {"v": "old"} and time.time() - t0 < 0.15 and rr.last_source() == "snapshot"
    for _ in range(40):
        if built:
            break
        time.sleep(0.05)
    time.sleep(0.1)
    assert rr._page_cached(key, build, warm=False) == {"v": "new"}
