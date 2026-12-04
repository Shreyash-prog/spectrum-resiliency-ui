"""New people can always ask for access (it reaches an administrator even when the accounts database refuses the insert), and every account
that is due to move to its Spectrum email is taken to the move step, on a new sign-in and on a session that was already open."""
import os

import oracledb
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
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-access"))
    from fastapi.testclient import TestClient
    from app.platform import store
    store._PATH = None
    from app.unified import app
    with TestClient(app) as c:
        yield app


def client(app, **kw):
    from fastapi.testclient import TestClient
    return TestClient(app, **kw)


def signed_in(app, email, pw=PW):
    c = client(app)
    r = c.post("/api/v1/auth/login", json={"email": email, "password": pw}, headers=H)
    assert r.status_code == 200, r.text
    return c


def post(c, path, body):
    return c.post(f"/api/v1{path}", json=body, headers={**H, "X-CSRF-Token": c.cookies.get("so_csrf") or ""})


# ------------------------------------------------------------------ the move

def test_an_empty_setting_means_the_default_and_none_switches_it_off(monkeypatch):
    from app import auth_migration as am
    monkeypatch.delenv("SO_DEMO", raising=False); monkeypatch.delenv("COX_EH_DEMO", raising=False)
    monkeypatch.setenv("SO_MIGRATE_FROM_DOMAINS", "")
    assert am.from_domains() == ["cox.com"]                  # an empty line in .env must not quietly turn the move off
    monkeypatch.delenv("SO_MIGRATE_FROM_DOMAINS")
    assert am.from_domains() == ["cox.com"]
    monkeypatch.setenv("SO_MIGRATE_FROM_DOMAINS", "none")
    assert am.from_domains() == []
    monkeypatch.setenv("SO_MIGRATE_FROM_DOMAINS", "cox.com, @coxinc.com")
    assert am.from_domains() == ["cox.com", "coxinc.com"]


def test_while_the_move_is_on_any_non_spectrum_domain_moves_too(monkeypatch):
    from app import auth_migration as am
    monkeypatch.setenv("SO_MIGRATE_FROM_DOMAINS", "cox.com")
    assert "SO_MIGRATE_FROM_DOMAINS" in am.migration_reason({"email": "a@cox.com"})
    assert am.migration_reason({"email": "a@coxinc.com"}) == ""                     # default: only the listed domains move
    monkeypatch.setenv("SO_MIGRATE_OTHER_DOMAINS", "1")
    assert "SO_MIGRATE_OTHER_DOMAINS=1" in am.migration_reason({"email": "a@coxinc.com"})
    assert am.migration_reason({"email": "a@spectrum.com"}) == "" and am.migration_reason({"email": "A@Charter.com"}) == ""
    assert am.needs_migration({"email": "b@spectrum.com", "must_migrate": "Y"})
    assert am.needs_migration({"email": "b@spectrum.com", "must_migrate": "y "})
    monkeypatch.setenv("SO_MIGRATE_OTHER_DOMAINS", "0")
    assert am.migration_reason({"email": "a@coxinc.com"}) == ""
    monkeypatch.setenv("SO_MIGRATE_FROM_DOMAINS", "none")
    assert am.migration_reason({"email": "a@cox.com"}) == ""


def test_a_session_that_was_already_open_is_taken_to_the_move(app_ctx, monkeypatch):
    from app import auth_db
    auth_db.create_active_user("legacy.gate@cox.com", "Legacy Gate", auth_db.hash_password(PW), "editor", "admin@cox.com")
    c = signed_in(app_ctx, "legacy.gate@cox.com")                           # signed in while the move was off (demo default)
    assert c.get("/api/v1/auth/me", headers=H).json().get("needs_migration") is False
    monkeypatch.setenv("SO_MIGRATE_FROM_DOMAINS", "cox.com")                # the move is switched on afterwards
    from app import auth
    auth.invalidate_user_cache()
    me = c.get("/api/v1/auth/me", headers=H)
    assert me.status_code == 200 and me.json()["needs_migration"] is True
    blocked = c.get("/api/v1/configs", headers=H)
    assert blocked.status_code == 428 and blocked.json()["detail"]["code"] == "MIGRATE_REQUIRED"
    start = post(c, "/auth/migrate-start", {})
    assert start.status_code == 200, start.text
    d = start.json()
    assert d["code"] == "MIGRATE" and d["old_email"] == "legacy.gate@cox.com" and d["ticket"] and d["suggested"] == "legacy.gate@spectrum.com"
    done = post(c, "/auth/migrate", {"ticket": d["ticket"], "new_email": "legacy.gate@spectrum.com", "new_password": NEW_PW})
    assert done.status_code == 200, done.text
    assert done.json()["email"] == "legacy.gate@spectrum.com"
    after = c.get("/api/v1/configs", headers=H)
    assert after.status_code != 428                                          # the moved account works normally
    assert client(app_ctx).post("/api/v1/auth/login", json={"email": "legacy.gate@spectrum.com", "password": NEW_PW}, headers=H).status_code == 200


def test_a_current_account_is_not_offered_a_move(app_ctx, monkeypatch):
    monkeypatch.setenv("SO_MIGRATE_FROM_DOMAINS", "cox.com")
    c = signed_in(app_ctx, "qa.editor@spectrum.com")
    assert post(c, "/auth/migrate-start", {}).status_code == 409


def test_cox_sign_in_gets_the_move_ticket_for_any_old_domain(app_ctx, monkeypatch):
    from app import auth_db
    auth_db.create_active_user("old.partner@coxinc.com", "Old Partner", auth_db.hash_password(PW), "viewer", "admin@cox.com")
    monkeypatch.setenv("SO_MIGRATE_FROM_DOMAINS", "cox.com")
    r0 = client(app_ctx).post("/api/v1/auth/login", json={"email": "old.partner@coxinc.com", "password": PW}, headers=H)
    assert r0.status_code == 200                                                      # default: a non-listed domain keeps signing in as before
    monkeypatch.setenv("SO_MIGRATE_OTHER_DOMAINS", "1")
    r = client(app_ctx).post("/api/v1/auth/login", json={"email": "old.partner@coxinc.com", "password": PW}, headers=H)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "MIGRATE"


# ------------------------------------------------------------------ requests for access

def ora_error(code="ORA-01031: insufficient privileges"):
    return oracledb.DatabaseError(code)


def test_a_request_the_accounts_database_refuses_is_queued_and_reaches_the_administrator(app_ctx, monkeypatch):
    from app import auth_db
    monkeypatch.setattr(auth_db, "create_pending_user", lambda *a, **k: (_ for _ in ()).throw(ora_error()))
    c = client(app_ctx)
    body = {"email": "new.person@cox.com", "display_name": "New Person", "password": "Quartz-Harbor-Lamp-77!", "confirm_password": "Quartz-Harbor-Lamp-77!"}
    r = c.post("/api/v1/auth/signup", json=body, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["ok"] and "ORA-" not in r.text and set(r.json()) == {"ok", "message"}                  # the same body as any other answer
    again = c.post("/api/v1/auth/signup", json=body, headers=H)                    # no enumeration: the same answer
    assert again.status_code == 200 and again.json() == r.json()
    # before approval: a clear message, and only with the right password
    wait = client(app_ctx).post("/api/v1/auth/login", json={"email": "new.person@cox.com", "password": body["password"]}, headers=H)
    assert wait.status_code == 403 and "awaiting admin approval" in wait.text
    nope = client(app_ctx).post("/api/v1/auth/login", json={"email": "new.person@cox.com", "password": "wrong-Password-1!"}, headers=H)
    assert nope.status_code == 401
    # the administrator sees it, marked as queued
    adm = signed_in(app_ctx, "admin@cox.com")
    pend = adm.get("/api/v1/admin/users/pending", headers=H).json()["users"]
    q = [u for u in pend if u["email"] == "new.person@cox.com"]
    assert q and q[0]["source"] == "queued" and q[0]["status"] == "pending"
    assert any(u["email"] == "new.person@cox.com" for u in adm.get("/api/v1/admin/users", headers=H).json()["users"])
    monkeypatch.undo()                                                           # the accounts database works again
    bad = post(adm, "/admin/users/new.person@cox.com/approve", {"role": "editor", "env_roles": "DEV:EDITOR,NOPE:VIEWER"})
    assert bad.status_code == 400
    ok = post(adm, "/admin/users/new.person@cox.com/approve", {"role": "editor", "env_roles": "DEV:EDITOR,QA:VIEWER"})
    assert ok.status_code == 200 and ok.json()["ok"] is True, ok.text
    assert not [u for u in adm.get("/api/v1/admin/users/pending", headers=H).json()["users"] if u["email"] == "new.person@cox.com"]
    c2 = client(app_ctx).post("/api/v1/auth/login", json={"email": "new.person@cox.com", "password": body["password"]}, headers=H)
    assert c2.status_code == 200 and c2.json()["role"] == "EDITOR"
    assert (c2.json().get("env_roles") or "").replace(" ", "") in ("DEV:EDITOR,QA:VIEWER", "DEV:editor,QA:viewer") or "DEV" in str(c2.json().get("env_access"))


def test_an_administrator_can_reject_a_queued_request(app_ctx, monkeypatch):
    from app import auth_db
    monkeypatch.setattr(auth_db, "create_pending_user", lambda *a, **k: (_ for _ in ()).throw(ora_error("ORA-00942: table or view does not exist")))
    body = {"email": "turn.down@cox.com", "display_name": "Turn Down", "password": "Quartz-Harbor-Lamp-77!", "confirm_password": "Quartz-Harbor-Lamp-77!"}
    assert client(app_ctx).post("/api/v1/auth/signup", json=body, headers=H).status_code == 200
    adm = signed_in(app_ctx, "admin@cox.com")
    r = post(adm, "/admin/users/turn.down@cox.com/reject", {"reason": "not on the team"})
    assert r.status_code == 200
    assert not [u for u in adm.get("/api/v1/admin/users/pending", headers=H).json()["users"] if u["email"] == "turn.down@cox.com"]
    assert post(adm, "/admin/users/turn.down@cox.com/reject", {"reason": ""}).status_code == 404


def test_approving_a_queued_request_shows_the_oracle_code_when_the_database_refuses_again(app_ctx, monkeypatch):
    from app import auth_db
    monkeypatch.setattr(auth_db, "create_pending_user", lambda *a, **k: (_ for _ in ()).throw(ora_error()))
    body = {"email": "still.waiting@cox.com", "display_name": "Still Waiting", "password": "Quartz-Harbor-Lamp-77!", "confirm_password": "Quartz-Harbor-Lamp-77!"}
    assert client(app_ctx).post("/api/v1/auth/signup", json=body, headers=H).status_code == 200
    monkeypatch.setattr(auth_db, "create_active_user", lambda *a, **k: (_ for _ in ()).throw(ora_error("ORA-01950: no privileges on tablespace")))
    adm = signed_in(app_ctx, "admin@cox.com")
    r = post(adm, "/admin/users/still.waiting@cox.com/approve", {"role": "viewer"})
    assert r.status_code == 503 and "ORA-01950" in r.text and "stays pending" in r.text
    assert [u for u in adm.get("/api/v1/admin/users/pending", headers=H).json()["users"] if u["email"] == "still.waiting@cox.com"]


def test_when_even_the_local_queue_fails_the_person_gets_the_code_and_a_reference(app_ctx, monkeypatch):
    from app import access_requests, auth_db
    monkeypatch.setattr(auth_db, "create_pending_user", lambda *a, **k: (_ for _ in ()).throw(ora_error()))
    monkeypatch.setattr(access_requests, "queue", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
    body = {"email": "nowhere.to.go@cox.com", "display_name": "N", "password": "Quartz-Harbor-Lamp-77!", "confirm_password": "Quartz-Harbor-Lamp-77!"}
    r = client(app_ctx).post("/api/v1/auth/signup", json=body, headers=H)
    assert r.status_code == 503 and "ORA-01031" in r.text and "Reference " in r.text and "bin/so doctor" in r.text


def test_a_normal_request_still_lands_in_the_accounts_table(app_ctx):
    body = {"email": "plain.request@cox.com", "display_name": "Plain", "password": "Quartz-Harbor-Lamp-77!", "confirm_password": "Quartz-Harbor-Lamp-77!"}
    assert client(app_ctx).post("/api/v1/auth/signup", json=body, headers=H).status_code == 200
    adm = signed_in(app_ctx, "admin@cox.com")
    pend = adm.get("/api/v1/admin/users/pending", headers=H).json()["users"]
    row = [u for u in pend if u["email"] == "plain.request@cox.com"]
    assert row and row[0].get("source") != "queued"
    assert post(adm, "/admin/users/plain.request@cox.com/approve", {"role": "viewer", "env_roles": "DEV:VIEWER"}).status_code == 200
    r = post(adm, "/admin/users/pending.user@cox.com/reject", {"reason": "duplicate"})
    assert r.status_code == 200


# ------------------------------------------------------------------ errors always carry a reference

def test_database_errors_always_carry_a_reference_and_the_code(app_ctx, monkeypatch):
    from app import auth_db
    adm = signed_in(app_ctx, "admin@cox.com")
    monkeypatch.setattr(auth_db, "list_users", lambda *a, **k: (_ for _ in ()).throw(ora_error("ORA-12541: TNS:no listener")))
    r = client(app_ctx, raise_server_exceptions=False)
    r.cookies.update(adm.cookies)
    out = r.get("/api/v1/admin/users", headers=H)
    assert out.status_code == 503
    j = out.json()
    assert j["code"] == "ORA-12541" and j["ref"] and j["ref"] != "-" and f"Reference {j['ref']} " in j["detail"] and "(ORA-12541)" in j["detail"]
    assert out.headers.get("X-Request-ID") == j["ref"] or out.headers.get("X-Request-ID")


# ------------------------------------------------------------------ the email check constraint (ORA-02290)

def test_the_constraint_text_is_evaluated_when_it_is_simple():
    from app import auth_constraint as ac
    cox_only = "REGEXP_LIKE(email, '@cox\\.com$', 'i')"
    assert dict(ac.verdicts(cox_only)) == {"user@cox.com": True, "user@spectrum.com": False, "user@charter.com": False}
    assert dict(ac.verdicts("LOWER(email) LIKE '%@cox.com'"))["user@spectrum.com"] is False
    wider = "email LIKE '%@cox.com' OR email LIKE '%@spectrum.com' OR email LIKE '%@charter.com'"
    assert all(v is True for _e, v in ac.verdicts(wider))
    assert dict(ac.verdicts("email IN ('a@cox.com','b@cox.com')"))["user@cox.com"] is False
    assert all(v is None for _e, v in ac.verdicts("LENGTH(email) > 5 AND weird_fn(email) = 1"))
    assert ac.allows(None, "a@b.com") is None
    assert "ALTER TABLE CHARTER.APP_USERS DROP CONSTRAINT APP_USERS_EMAIL_CHK" in ac.DRAFT_DDL
    assert ac.is_email_check_error(Exception("ORA-02290: check constraint (CHARTER.APP_USERS_EMAIL_CHK) violated"))
    assert not ac.is_email_check_error(Exception("ORA-01031: insufficient privileges"))


def test_the_move_says_why_and_changes_nothing_when_the_constraint_blocks_it(app_ctx, monkeypatch):
    from app import auth_constraint as ac, auth_db, auth_migration
    from app.platform import store
    auth_db.create_active_user("blocked.mover@cox.com", "Blocked Mover", auth_db.hash_password(PW), "editor", "admin@cox.com")
    monkeypatch.setenv("SO_MIGRATE_FROM_DOMAINS", "cox.com")
    c = client(app_ctx)
    ticket = c.post("/api/v1/auth/login", json={"email": "blocked.mover@cox.com", "password": PW}, headers=H).json()["detail"]["ticket"]
    monkeypatch.setattr(ac, "constraint_text", lambda force=False: "REGEXP_LIKE(email, '@cox\\.com$', 'i')")
    r = c.post("/api/v1/auth/migrate", json={"ticket": ticket, "new_email": "blocked.mover@spectrum.com", "new_password": NEW_PW}, headers=H)
    assert r.status_code == 503 and "APP_USERS_EMAIL_CHK" in r.text and "docs/auth-email-constraint.md" in r.text and "Reference " in r.text
    assert "unavailable" not in r.text
    assert auth_db.get_user_by_email("blocked.mover@cox.com") and not auth_db.get_user_by_email("blocked.mover@spectrum.com")
    assert auth_migration.moved_to("blocked.mover@cox.com") is None
    # the ticket was not used up: once the constraint is widened the same ticket completes the move
    monkeypatch.setattr(ac, "constraint_text", lambda force=False: None)
    ok = c.post("/api/v1/auth/migrate", json={"ticket": ticket, "new_email": "blocked.mover@spectrum.com", "new_password": NEW_PW}, headers=H)
    assert ok.status_code == 200, ok.text


def test_an_oracle_refusal_during_the_move_leaves_the_account_and_the_ticket_alone(app_ctx, monkeypatch):
    from app import auth_db, auth_migration
    auth_db.create_active_user("half.move@cox.com", "Half Move", auth_db.hash_password(PW), "viewer", "admin@cox.com")
    monkeypatch.setenv("SO_MIGRATE_FROM_DOMAINS", "cox.com")
    c = client(app_ctx)
    ticket = c.post("/api/v1/auth/login", json={"email": "half.move@cox.com", "password": PW}, headers=H).json()["detail"]["ticket"]
    real = auth_db.migrate_account
    monkeypatch.setattr(auth_db, "migrate_account", lambda *a, **k: (_ for _ in ()).throw(oracledb.IntegrityError("ORA-02290: check constraint (CHARTER.APP_USERS_EMAIL_CHK) violated")))
    r = c.post("/api/v1/auth/migrate", json={"ticket": ticket, "new_email": "half.move@spectrum.com", "new_password": NEW_PW}, headers=H)
    assert r.status_code == 503 and "APP_USERS_EMAIL_CHK" in r.text and "Nothing was changed" in r.text
    assert auth_migration.moved_to("half.move@cox.com") is None
    monkeypatch.setattr(auth_db, "migrate_account", real)
    assert c.post("/api/v1/auth/migrate", json={"ticket": ticket, "new_email": "half.move@spectrum.com", "new_password": NEW_PW}, headers=H).status_code == 200


def test_approving_a_spectrum_request_names_the_constraint_when_it_refuses(app_ctx, monkeypatch):
    from app import auth_db
    monkeypatch.setattr(auth_db, "create_pending_user", lambda *a, **k: (_ for _ in ()).throw(oracledb.IntegrityError("ORA-02290: check constraint (CHARTER.APP_USERS_EMAIL_CHK) violated")))
    body = {"email": "spec.person@spectrum.com", "display_name": "Spec Person", "password": "Quartz-Harbor-Lamp-77!", "confirm_password": "Quartz-Harbor-Lamp-77!"}
    r = client(app_ctx).post("/api/v1/auth/signup", json=body, headers=H)
    assert r.status_code == 200 and r.json()["ok"] is True                        # the same answer as any signup; the request still reaches the administrator (checked below)
    monkeypatch.setattr(auth_db, "create_active_user", lambda *a, **k: (_ for _ in ()).throw(oracledb.IntegrityError("ORA-02290: check constraint (CHARTER.APP_USERS_EMAIL_CHK) violated")))
    adm = signed_in(app_ctx, "admin@cox.com")
    pend = [u for u in adm.get("/api/v1/admin/users/pending", headers=H).json()["users"] if u["email"] == "spec.person@spectrum.com"]
    assert pend and pend[0]["oracle_error"] == "ORA-02290"
    out = post(adm, "/admin/users/spec.person@spectrum.com/approve", {"role": "viewer"})
    assert out.status_code == 503 and "APP_USERS_EMAIL_CHK" in out.text and "stays pending" in out.text
