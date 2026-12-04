"""Existing users move from their old Cox sign-in to their Spectrum email on first sign-in."""
import os

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"
os.environ["SO_HOUSEKEEPING"] = "0"
PW = "Spectrum!Demo2026"
NEW_PW = "Spectrum-Move-2026!"
H = {"X-SO-Client": "web", "X-EH-Env": "DEV"}


@pytest.fixture(scope="module")
def app_ctx(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-move"))
    from fastapi.testclient import TestClient
    from app.platform import store
    store._PATH = None
    from app.unified import app
    with TestClient(app) as c:
        yield app


def fresh(app):
    from fastapi.testclient import TestClient
    return TestClient(app)


def test_old_user_is_asked_to_move_and_gets_no_session(app_ctx):
    c = fresh(app_ctx)
    r = c.post("/api/v1/auth/login", json={"email": "jordan.smith", "password": PW}, headers=H)     # bare Cox ID works
    assert r.status_code == 409
    d = r.json()["detail"]
    assert d["code"] == "MIGRATE" and d["old_email"] == "jordan.smith@cox.com" and d["ticket"] and d["suggested"] == "jordan.smith@spectrum.com"
    assert not c.cookies.get("so_session")                                                          # no session before the move
    bad = c.post("/api/v1/auth/login", json={"email": "jordan.smith@cox.com", "password": "wrong-password-1!"}, headers=H)
    assert bad.status_code == 401                                                                   # wrong password: never a ticket


def test_move_validates_then_renames_signs_in_and_redirects_the_old_id(app_ctx):
    app = app_ctx
    from app.platform import store
    c = fresh(app)
    ticket = c.post("/api/v1/auth/login", json={"email": "jordan.smith@cox.com", "password": PW}, headers=H).json()["detail"]["ticket"]
    # data the person already had under the old id follows them
    store.exec_("INSERT INTO so_conversations (owner, title, env, created_at, updated_at) VALUES (?,?,?,?,?)", ("jordan.smith@cox.com", "my old chat", "DEV", 1, 1))
    for body, why in (({"new_email": "jordan.smith@gmail.com", "new_password": NEW_PW}, "Spectrum email"),
                      ({"new_email": "editor@cox.com", "new_password": NEW_PW}, "Spectrum email"),
                      ({"new_email": "qa.editor@spectrum.com", "new_password": NEW_PW}, "already has an account"),
                      ({"new_email": "jordan.smith@spectrum.com", "new_password": "short"}, "12 characters")):
        r = c.post("/api/v1/auth/migrate", json={"ticket": ticket, **body}, headers=H)
        assert r.status_code == 400 and why in r.text, (body, r.text)
    r = c.post("/api/v1/auth/migrate", json={"ticket": ticket, "new_email": "Jordan.Smith@spectrum.com", "new_password": NEW_PW}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["email"] == "jordan.smith@spectrum.com" and r.json()["role"] == "EDITOR" and c.cookies.get("so_session")
    me = c.get("/api/v1/auth/me", headers=H).json()
    assert me["email"] == "jordan.smith@spectrum.com"
    assert store.one("SELECT owner FROM so_conversations WHERE title = 'my old chat'")["owner"] == "jordan.smith@spectrum.com"
    # the ticket is single-use
    assert c.post("/api/v1/auth/migrate", json={"ticket": ticket, "new_email": "jordan.s@spectrum.com", "new_password": NEW_PW}, headers=H).status_code == 400
    # old Cox ID now points to the Spectrum email; the new email signs in normally
    old = fresh(app).post("/api/v1/auth/login", json={"email": "jordan.smith@cox.com", "password": PW}, headers=H)
    assert old.status_code == 403 and "moved to your Spectrum account" in old.text and "@" not in old.text.replace("@spectrum", "")   # no address is shown to someone who only typed the Cox ID
    ok = fresh(app).post("/api/v1/auth/login", json={"email": "jordan.smith@spectrum.com", "password": NEW_PW}, headers=H)
    assert ok.status_code == 200
    assert any(a["action"] == "ACCOUNT_MIGRATED" for a in store.rows("SELECT action FROM so_audit WHERE category = 'auth'"))


def test_demo_personas_are_not_forced_to_move_and_tickets_are_checked(app_ctx):
    c = fresh(app_ctx)
    assert c.post("/api/v1/auth/login", json={"email": "editor@cox.com", "password": PW}, headers=H).status_code == 200
    assert c.post("/api/v1/auth/migrate", json={"ticket": "forged.token.value", "new_email": "x@spectrum.com", "new_password": NEW_PW}, headers=H).status_code == 400


def test_live_rule_moves_every_account_on_the_old_domain(monkeypatch):
    from app import auth_migration
    monkeypatch.setenv("SO_MIGRATE_FROM_DOMAINS", "cox.com")
    assert auth_migration.needs_migration({"email": "someone@cox.com"})
    assert not auth_migration.needs_migration({"email": "someone@spectrum.com"})
    assert auth_migration.normalize_login_id("A.Person") == "a.person@cox.com"
    monkeypatch.setenv("SO_MIGRATE_FROM_DOMAINS", "")
    assert not auth_migration.needs_migration({"email": "someone@cox.com"})
