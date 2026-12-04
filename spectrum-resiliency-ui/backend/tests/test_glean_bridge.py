"""The Claude Bridge is retired: no key material is ever returned, to any role (QA: GET /glean-bridge/key returned the key to VIEWER and up)."""
import os

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as c:
        yield c


def _login(c, email):
    tok = c.post("/api/v1/auth/login", json={"email": email, "password": "Spectrum!Demo2026"}).json()["token"]
    return {"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"}


@pytest.mark.parametrize("email", ["viewer@cox.com", "editor@cox.com", "admin@cox.com"])
def test_no_role_gets_a_key_or_a_download(client, email):
    h = _login(client, email)
    for method, path in (("get", "key"), ("post", "rotate"), ("get", "download")):
        r = getattr(client, method)(f"/api/v1/glean-bridge/{path}", headers=h)
        assert r.status_code == 410, (email, path, r.status_code)
        assert "key" not in r.json() and "fingerprint" not in r.json()
    info = client.get("/api/v1/glean-bridge/info", headers=h).json()
    assert info["retired"] is True and info["may_download"] is False and "fingerprint" not in info and "key" not in info


def test_anonymous_is_refused(client):
    assert TestClient(client.app).get("/api/v1/glean-bridge/key").status_code in (401, 403)
