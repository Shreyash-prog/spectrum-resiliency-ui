"""Bulk reset links for moving people off the old app, and readable server errors."""
import os

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

from fastapi.testclient import TestClient  # noqa: E402

PW = "Spectrum!Demo2026"


@pytest.fixture(scope="module")
def c(tmp_path_factory):
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app, raise_server_exceptions=False) as cl:
        yield cl


def _h(c, email="admin@cox.com", pw=PW):
    r = c.post("/api/v1/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}", "X-EH-Env": "DEV"}


def test_bulk_links_work_once_and_let_people_sign_in(c):
    h = _h(c)
    users = [u["email"] for u in c.get("/api/v1/admin/users", headers=h).json()["users"] if u["status"] == "active" and u["email"] != "admin@cox.com"]
    r = c.post("/api/v1/admin/users/reset-links", headers=h, json={"emails": users[:2] + ["ghost@cox.com"], "hours": 72})
    assert r.status_code == 200, r.text
    res = {x["email"]: x for x in r.json()["results"]}
    assert r.json()["expires_hours"] == 72
    assert res["ghost@cox.com"]["ok"] is False
    first = res[users[0]]
    token = first["link"].split("token=")[1]
    new_pw = "Bright-Harbor-Lantern-77"
    ok = c.post("/api/v1/auth/reset-password", json={"token": token, "new_password": new_pw, "confirm_password": new_pw})
    assert ok.status_code == 200, ok.text
    _h(c, users[0], new_pw)                                   # signs in with the new password
    again = c.post("/api/v1/auth/reset-password", json={"token": token, "new_password": new_pw, "confirm_password": new_pw})
    assert again.status_code == 400                           # single use


def test_bulk_links_need_admin(c):
    users = c.get("/api/v1/admin/users", headers=_h(c)).json()["users"]
    viewer = next(u["email"] for u in users if u["role"].lower() == "viewer" and u["status"] == "active")
    r = c.post("/api/v1/admin/users/reset-links", headers=_h(c, viewer), json={"emails": [viewer]})
    assert r.status_code == 403


def test_unhandled_errors_say_what_went_wrong(c, monkeypatch):
    """This is the Studio's own handler (app.main). app.unified registers a stricter one on the same app object when it is imported (it deliberately
    echoes no exception text), so in a full run the test pins the Studio handler explicitly instead of depending on import order."""
    from app import main as studio
    from app.routers import auth as auth_router
    monkeypatch.setitem(studio.app.exception_handlers, Exception, studio.unhandled_exception_handler)
    monkeypatch.setattr(studio.app, "middleware_stack", None)             # the stack captured the handler when it was first built: rebuild with ours

    def boom(*a, **k):
        raise RuntimeError("Auth DB password not resolvable from env or YAML.")
    monkeypatch.setattr(auth_router.auth_db, "is_locked_out", boom)
    r = c.post("/api/v1/auth/login", json={"email": "admin@cox.com", "password": "x"})
    assert r.status_code == 503
    d = r.json()["detail"]
    assert "can't reach its database" in d and "password not resolvable" in d and "ref " in d
    monkeypatch.undo()
    studio.app.middleware_stack = None                                        # leave the app to rebuild with whatever handler is registered again
