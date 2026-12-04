import os

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"
os.environ["SO_HOUSEKEEPING"] = "0"


@pytest.fixture(scope="module")
def app_ctx(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-renew"))
    from fastapi.testclient import TestClient
    from app.platform import secrets, store
    store._PATH = None
    secrets.reset_cache()
    from app.unified import app
    with TestClient(app) as c:
        yield app, c


def test_renew_refused_early_and_allowed_in_the_last_15_minutes(app_ctx, monkeypatch):
    from fastapi.testclient import TestClient
    app, _ = app_ctx
    c = TestClient(app)
    h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
    assert c.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": "Spectrum!Demo2026"}, headers=h).status_code == 200
    h["X-CSRF-Token"] = c.cookies.get("so_csrf")
    assert c.post("/api/v1/auth/renew", headers=h).status_code == 409           # 6 hours left: the timer is not shown yet
    from app.routers import auth as a
    monkeypatch.setattr(a, "RENEW_WINDOW_S", 10 * 3600)                          # pretend the window covers the whole session
    r = c.post("/api/v1/auth/renew", headers=h)
    assert r.status_code == 200 and r.json()["session_expires_at"] > 0 and "token" not in r.json()    # a fresh cookie, never a token in the body
