"""Review findings F3-F7, F15-F17: the account move carries EVERYTHING the person owns (found from the real schema, not a list), survives a failure of
its second half, cannot be started with a ticket used as a session, can be put under administrator approval, never rewrites audit history by default,
and the public auth endpoints are rate limited with answers that do not tell an unknown account from a wrong password."""
import os
import re
import sqlite3
import time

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
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-movedata"))
    from fastapi.testclient import TestClient
    from app.platform import store
    store._PATH = None
    from app.unified import app
    with TestClient(app) as c:
        yield app


@pytest.fixture(autouse=True)
def cox_move_on(monkeypatch):
    monkeypatch.setenv("SO_MIGRATE_FROM_DOMAINS", "cox.com")
    monkeypatch.delenv("SO_MOVE_REQUIRES_APPROVAL", raising=False)


def client(app):
    from fastapi.testclient import TestClient
    return TestClient(app)


def post(c, path, body, extra=None):
    return c.post(f"/api/v1{path}", json=body, headers={**H, "X-CSRF-Token": c.cookies.get("so_csrf") or "", **(extra or {})})


def admin(app):
    """An administrator on a Spectrum email (with the move on, the demo's @cox.com administrator would itself be asked to move)."""
    from app import auth_db
    if not auth_db.get_user_by_email("boss@spectrum.com"):
        auth_db.create_active_user("boss@spectrum.com", "Boss", auth_db.hash_password(PW), "admin", "admin@cox.com")
    c = client(app)
    assert c.post("/api/v1/auth/login", json={"email": "boss@spectrum.com", "password": PW}, headers=H).status_code == 200
    return c


_N = [0]


def cox_user(role="editor"):
    """A fresh active Cox-domain account (the demo store stands in for CHARTER.APP_USERS)."""
    from app import auth_db
    _N[0] += 1
    email = f"mover{_N[0]}@cox.com"
    auth_db.create_active_user(email, f"Mover {_N[0]}", auth_db.hash_password(PW), role, "admin@cox.com")
    return email


def ticket_for(app, email):
    r = client(app).post("/api/v1/auth/login", json={"email": email, "password": PW}, headers=H)
    assert r.status_code == 409, r.text
    return r.json()["detail"]["ticket"]


def do_move(app, email, new, pw=NEW_PW):
    c = client(app)
    return c, c.post("/api/v1/auth/migrate", json={"ticket": ticket_for(app, email), "new_email": new, "new_password": pw}, headers=H)


# ------------------------------------------------------------------ F3: everything the person owns moves, found from the real schema

def test_every_owner_column_of_the_real_schema_is_found_not_listed(app_ctx):
    from app import auth_migration as am
    from app.platform import store
    with store.conn() as c:
        found = {f"{t}.{col}" for t, col in am.owner_columns(c)}
    for need in ("so_projects.owner", "so_saved_queries.owner", "so_budget_override.owner", "so_budget_override.by", "so_budget_notices.owner",
                 "so_llm_cache.actor", "so_conversations.owner", "so_messages.owner", "so_reports.owner", "so_user_secrets.owner", "so_llm_usage.actor",
                 "so_llm_budget.owner", "so_saved_views.owner", "so_identity_links.so_email", "so_users.email", "so_audit.actor", "so_query_log.actor",
                 "so_actions.proposed_by", "so_actions.approved_by", "so_incidents.owner", "so_incident_events.actor", "so_llm_budget.updated_by"):
        assert need in found, need
    assert not any(x.startswith(("so_account_moves.", "so_access_requests.", "so_move_pending.", "so_move_requests.")) for x in found)


def test_a_text_column_that_looks_like_a_person_is_either_moved_or_deliberately_listed(app_ctx):
    """Fails the day someone adds a table with a person column whose name the move does not recognise: it must be moved (rename the column to
    owner/actor/*_by/*_email) or added here with the reason it is not an email."""
    from app import auth_migration as am
    from app.platform import store
    looks_like_person = re.compile(r"(owner|actor|email|_by$|^by$|user|created|updated|approved|proposed|assigned|requested|submitted|reviewer|author)", re.I)
    NOT_EMAILS = {"so_users.user_no": "integer key"}              # table.column -> why it is not an email
    with store.conn() as c:
        covered = {(t, col) for t, col in am.owner_columns(c)}
        for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
            if t in am._SKIP_TABLES:
                continue
            for row in c.execute(f"PRAGMA table_info({t})").fetchall():
                col, typ = row[1], (row[2] or "").upper()
                if typ.startswith("TEXT") and looks_like_person.search(col):
                    assert (t, col) in covered or f"{t}.{col}" in NOT_EMAILS, f"{t}.{col} looks like a person but the move would leave it behind"


def test_a_new_table_with_an_owner_column_is_covered_the_day_it_exists(app_ctx):
    from app import auth_migration as am
    from app.platform import store
    store.exec_("CREATE TABLE IF NOT EXISTS so_new_feature (id INTEGER PRIMARY KEY, owner TEXT, note TEXT)")
    store.exec_("INSERT INTO so_new_feature (owner, note) VALUES ('newfeature.old@cox.com', 'x')")
    moved = am.move_spectrum_data("newfeature.old@cox.com", "newfeature.new@spectrum.com")
    assert moved.get("so_new_feature.owner") == 1
    assert store.one("SELECT owner FROM so_new_feature")["owner"] == "newfeature.new@spectrum.com"


def test_the_tables_the_review_found_missing_now_move_and_a_key_collision_does_not_fail_the_move(app_ctx):
    from app import auth_migration as am
    from app.platform import store
    old, new = "owned.old@cox.com", "owned.new@spectrum.com"
    now = time.time()
    store.exec_("INSERT INTO so_projects (owner, name, color, created_at) VALUES (?,?,?,?)", (old, "P", "#1", now))
    store.exec_("INSERT INTO so_saved_queries (owner, title, sql_text, env, connection, created_at) VALUES (?,?,?,?,?,?)", (old, "T", "SELECT 1", "DEV", "X", now))
    store.exec_("INSERT INTO so_budget_override (owner, month, until, by, at) VALUES (?,?,?,?,?)", (old, "2026-11", now + 99, "admin@cox.com", now))
    store.exec_("INSERT INTO so_budget_notices (owner, month, level, at) VALUES (?,?,?,?)", (old, "2026-11", 80, now))
    store.exec_("INSERT INTO so_llm_cache (cache_key, created_at, actor, env, text, answer, cost_usd) VALUES ('k-owned', ?,?,?,?,?,0)", (now, old, "DEV", "q", "a"))
    store.exec_("INSERT INTO so_llm_budget (owner, budget_usd, updated_at, updated_by) VALUES (?,?,?,?)", (old, 50, now, old))
    store.exec_("INSERT INTO so_llm_budget (owner, budget_usd, updated_at, updated_by) VALUES (?,?,?,?)", (new, 10, now, new))     # the new email already has a cap: a collision
    moved = am.move_spectrum_data(old, new)
    for t, col in (("so_projects", "owner"), ("so_saved_queries", "owner"), ("so_budget_override", "owner"), ("so_budget_notices", "owner"), ("so_llm_cache", "actor")):
        assert store.one(f"SELECT COUNT(*) AS n FROM {t} WHERE {col} = ?", (old,))["n"] == 0, t
        assert store.one(f"SELECT COUNT(*) AS n FROM {t} WHERE {col} = ?", (new,))["n"] == 1, t
    assert store.one("SELECT by FROM so_budget_override WHERE owner = ?", (new,))["by"] == "admin@cox.com"
    assert moved.get("kept:so_llm_budget.owner") == 1 and store.one("SELECT budget_usd FROM so_llm_budget WHERE owner = ?", (new,))["budget_usd"] == 10   # nothing overwritten


def test_the_data_analysis_agent_account_follows_the_move(app_ctx):
    from app import auth_migration as am
    from app.daa_bridge import store as ds
    with ds.app_conn() as c:
        ds.execute(c, "INSERT INTO daa_users (email, display_name, password_hash, is_active, status, role) VALUES (:e, 'D', '-', 'Y', 'APPROVED', 'ANALYST')", {"e": "daa.old@cox.com"})
    moved = am.move_spectrum_data("daa.old@cox.com", "daa.new@spectrum.com")
    assert moved.get("daa_users.email") == 1
    with ds.app_conn() as c:
        assert ds.fetch_one(c, "SELECT user_id FROM daa_users WHERE email = :e", {"e": "daa.new@spectrum.com"})
        assert not ds.fetch_one(c, "SELECT user_id FROM daa_users WHERE email = :e", {"e": "daa.old@cox.com"})


# ------------------------------------------------------------------ F4: the move survives a failure of its second half

def test_a_failed_data_move_never_fails_the_move_and_finishes_at_the_next_request(app_ctx, monkeypatch):
    from app import auth_migration as am
    from app.platform import store
    old = cox_user()
    new = old.replace("@cox.com", "@spectrum.com")
    store.exec_("INSERT INTO so_conversations (owner, title, created_at, updated_at) VALUES (?,?,?,?)", (old, "kept chat", time.time(), time.time()))
    real = am.move_spectrum_data
    monkeypatch.setattr(am, "move_spectrum_data", lambda o, n: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked")))
    c, r = do_move(app_ctx, old, new)
    assert r.status_code == 200 and r.json()["email"] == new and r.json()["data_pending"] is True      # the account moved; the person is signed in; a warning flag
    row = store.one("SELECT * FROM so_move_pending WHERE old_email = ?", (old,))
    assert row["state"] == "pending" and row["attempts"] == 1 and "locked" in row["last_error"]
    assert am.moved_to(old) == new                                                                          # the old Cox ID already points to the new email
    assert store.one("SELECT owner FROM so_conversations WHERE title = 'kept chat'")["owner"] == old       # data not moved yet
    monkeypatch.setattr(am, "move_spectrum_data", real)                                                     # the store is healthy again
    assert c.get("/api/v1/auth/me", headers=H).status_code == 200                                           # the person's next request finishes the move
    assert store.one("SELECT owner FROM so_conversations WHERE title = 'kept chat'")["owner"] == new
    assert store.one("SELECT state FROM so_move_pending WHERE old_email = ?", (old,))["state"] == "done"


def test_the_repair_command_finishes_a_pending_move(app_ctx, monkeypatch, capsys):
    from app import auth_migration as am
    from app.platform import store
    from app.tools import move_repair
    old, new = "repair.old@cox.com", "repair.new@spectrum.com"
    store.exec_("INSERT INTO so_conversations (owner, title, created_at, updated_at) VALUES (?,?,?,?)", (old, "repair chat", time.time(), time.time()))
    am.begin_move(old, new)
    am.oracle_moved(old, new)
    assert move_repair.main([]) == 0 and old in capsys.readouterr().out
    assert move_repair.main([old]) == 0
    assert store.one("SELECT owner FROM so_conversations WHERE title = 'repair chat'")["owner"] == new
    assert move_repair.main([old]) == 1                                                                     # nothing left to repair


def test_audit_and_session_failures_after_the_commit_do_not_turn_a_successful_move_into_an_error(app_ctx, monkeypatch):
    from app import auth_db
    old = cox_user()
    new = old.replace("@cox.com", "@spectrum.com")
    real_audit, real_ok = auth_db.audit, auth_db.record_login_success

    def boom_audit(email, action, **kw):
        if action in ("ACCOUNT_MIGRATED", "ACCOUNT_MOVED_TO", "MOVE_UNVERIFIED_EMAIL"):
            raise RuntimeError("audit table is down")
        return real_audit(email, action, **kw)
    monkeypatch.setattr(auth_db, "audit", boom_audit)
    monkeypatch.setattr(auth_db, "record_login_success", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    _c, r = do_move(app_ctx, old, new)
    assert r.status_code == 200 and r.json()["email"] == new


def test_a_move_the_accounts_database_refuses_leaves_no_marker_and_the_ticket_alone(app_ctx, monkeypatch):
    from app import auth_db
    from app.platform import store
    old = cox_user()
    new = old.replace("@cox.com", "@spectrum.com")
    monkeypatch.setattr(auth_db, "migrate_account", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("ORA-00060: deadlock detected")))
    c, r = do_move(app_ctx, old, new)
    assert r.status_code == 503 and "ORA-00060" in r.text
    assert store.one("SELECT 1 AS x FROM so_move_pending WHERE old_email = ?", (old,)) is None               # the 'started' marker is removed
    assert store.one("SELECT 1 AS x FROM so_account_moves WHERE old_email = ?", (old,)) is None              # so the Cox ID is not wrongly said to have moved


def test_when_oracle_raised_after_it_had_committed_the_move_is_treated_as_done(app_ctx, monkeypatch):
    """The commit succeeded but the error surfaced afterwards: the accounts database is asked, finds the new account and no old one, and carries on."""
    from app import auth_db
    old = cox_user()
    new = old.replace("@cox.com", "@spectrum.com")
    real = auth_db.migrate_account

    def commit_then_raise(o, n, h):
        real(o, n, h)
        raise RuntimeError("connection lost while reading the commit acknowledgement")
    monkeypatch.setattr(auth_db, "migrate_account", commit_then_raise)
    _c, r = do_move(app_ctx, old, new)
    assert r.status_code == 200 and r.json()["email"] == new


# ------------------------------------------------------------------ F5: a move ticket is not a session

def test_a_move_ticket_is_refused_as_a_bearer_token_everywhere(app_ctx):
    from app import auth_migration as am
    for who in ("admin@cox.com", "viewer@cox.com"):
        t = am.issue_ticket(who)
        for path in ("/api/v1/auth/me", "/api/v1/jobs", "/api/v1/admin/users"):
            r = client(app_ctx).get(path, headers={**H, "Authorization": f"Bearer {t}"})
            assert r.status_code == 401, (who, path, r.status_code)
    from app.auth import decode_token
    import jwt
    with pytest.raises(jwt.InvalidTokenError):
        decode_token(am.issue_ticket("admin@cox.com"))
    assert am.read_ticket(am.issue_ticket("admin@cox.com"))["sub"] == "admin@cox.com"                       # the move itself still reads its own ticket


# ------------------------------------------------------------------ F6: the move does not prove who owns the address

def test_a_move_is_recorded_for_the_administrator_and_can_be_undone(app_ctx):
    from app import auth_db
    old = cox_user()
    new = old.replace("@cox.com", "@spectrum.com")
    _c, r = do_move(app_ctx, old, new)
    assert r.status_code == 200
    a = admin(app_ctx)
    moves = a.get("/api/v1/admin/users/recent-moves", headers=H).json()["moves"]
    mine = [m for m in moves if m["new_email"] == new]
    assert mine and mine[0]["old_email"] == old and mine[0]["data"] == "done"
    assert auth_db.get_user_by_email(new) and not auth_db.get_user_by_email(old)
    rv = post(a, "/admin/users/recent-moves/revert", {"new_email": new})
    assert rv.status_code == 200 and rv.json()["old_email"] == old
    assert auth_db.get_user_by_email(old) and not auth_db.get_user_by_email(new)                            # back to the Cox ID, same password
    again = client(app_ctx).post("/api/v1/auth/login", json={"email": old, "password": NEW_PW}, headers=H)   # the password chosen at the move goes back with the account
    assert again.status_code == 409 and again.json()["detail"]["code"] == "MIGRATE"                         # asked to move again, nothing says it moved
    assert post(a, "/admin/users/recent-moves/revert", {"new_email": new}).status_code == 400               # nothing left to undo
    assert client(app_ctx).get("/api/v1/admin/users/recent-moves", headers=H).status_code in (401, 403)


def test_with_approval_on_nothing_moves_until_an_administrator_says_so(app_ctx, monkeypatch):
    from app import auth_db
    monkeypatch.setenv("SO_MOVE_REQUIRES_APPROVAL", "1")
    old = cox_user()
    new = old.replace("@cox.com", "@spectrum.com")
    _c, r = do_move(app_ctx, old, new)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "MOVE_PENDING_APPROVAL"
    assert auth_db.get_user_by_email(old) and not auth_db.get_user_by_email(new)
    a = admin(app_ctx)
    reqs = a.get("/api/v1/admin/users/recent-moves", headers=H).json()["requests"]
    mine = [x for x in reqs if x["new_email"] == new]
    assert mine
    assert post(a, f"/admin/users/move-requests/{mine[0]['id']}/approve", {}).status_code == 200
    assert auth_db.get_user_by_email(new) and not auth_db.get_user_by_email(old)
    ok = client(app_ctx).post("/api/v1/auth/login", json={"email": new, "password": NEW_PW}, headers=H)       # the password chosen at the request works
    assert ok.status_code == 200
    # a second person cannot ask for the same address while the first request waits
    o2, o3 = cox_user(), cox_user()
    t = new.replace("@spectrum.com", "x@spectrum.com")
    assert do_move(app_ctx, o2, t)[1].status_code == 409
    r3 = do_move(app_ctx, o3, t)[1]
    assert r3.status_code == 400 and "already has a request" in r3.text
    r2 = [x for x in a.get("/api/v1/admin/users/recent-moves", headers=H).json()["requests"] if x["new_email"] == t][0]
    assert post(a, f"/admin/users/move-requests/{r2['id']}/reject", {"reason": "not theirs"}).status_code == 200
    assert auth_db.get_user_by_email(o2)


def test_an_address_with_a_pending_access_request_cannot_be_claimed_by_a_move(app_ctx):
    from app import access_requests
    old = cox_user()
    taken = f"claimed{_N[0]}@spectrum.com"
    access_requests.queue(taken, "Someone Else", "hash", "ORA-02290")
    r = do_move(app_ctx, old, taken)[1]
    assert r.status_code == 400 and "already has a request" in r.text


# ------------------------------------------------------------------ F15: rate limits and answers that do not give an account away

def test_unknown_account_and_wrong_password_answer_the_same(app_ctx):
    c = client(app_ctx)
    known = c.post("/api/v1/auth/login", json={"email": "editor@cox.com", "password": "Wrong-Pass-1234!"}, headers=H)
    unknown = c.post("/api/v1/auth/login", json={"email": "nobody.at.all@cox.com", "password": "Wrong-Pass-1234!"}, headers=H)
    assert known.status_code == unknown.status_code == 401 and known.json() == unknown.json()
    k2 = c.post("/api/v1/auth/login", json={"email": "viewer@spectrum.com", "password": "Wrong-Pass-1234!"}, headers=H)
    u2 = c.post("/api/v1/auth/login", json={"email": "nobody.at.all@spectrum.com", "password": "Wrong-Pass-1234!"}, headers=H)
    assert k2.status_code == u2.status_code == 401 and k2.json() == u2.json()


def test_a_pending_or_disabled_account_is_explained_only_to_someone_who_knows_the_password(app_ctx):
    c = client(app_ctx)
    wrong = c.post("/api/v1/auth/login", json={"email": "pending.user@cox.com", "password": "Wrong-Pass-1234!"}, headers=H)
    assert wrong.status_code == 401
    right = c.post("/api/v1/auth/login", json={"email": "pending.user@cox.com", "password": PW}, headers=H)
    assert right.status_code == 403 and "awaiting admin approval" in right.text


def test_a_moved_cox_id_does_not_show_the_new_address(app_ctx):
    old = cox_user()
    new = old.replace("@cox.com", "@spectrum.com")
    assert do_move(app_ctx, old, new)[1].status_code == 200
    r = client(app_ctx).post("/api/v1/auth/login", json={"email": old, "password": PW}, headers=H)
    assert r.status_code == 403 and "moved to your Spectrum account" in r.text and "spectrum.com" not in r.text and "•" not in r.text


def test_the_public_auth_endpoints_are_rate_limited(app_ctx, monkeypatch):
    from app import rate_limit
    monkeypatch.setitem(rate_limit.POLICY, "login.ip", (4, 600))
    monkeypatch.setitem(rate_limit.POLICY, "signup.ip", (2, 3600))
    monkeypatch.setitem(rate_limit.POLICY, "strength.ip", (3, 60))
    c = client(app_ctx)
    codes = [c.post("/api/v1/auth/login", json={"email": f"x{i}@cox.com", "password": "Wrong-Pass-1234!"}, headers=H).status_code for i in range(6)]
    assert codes[:4] == [401] * 4 and codes[4] == 429 and codes[5] == 429
    r = c.post("/api/v1/auth/login", json={"email": "x9@cox.com", "password": "x"}, headers=H)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    body = {"email": "rl@spectrum.com", "display_name": "R", "password": "Quartz-Harbor-Lamp-77!", "confirm_password": "Quartz-Harbor-Lamp-77!"}
    assert [c.post("/api/v1/auth/signup", json={**body, "email": f"rl{i}@spectrum.com"}, headers=H).status_code for i in range(3)][2] == 429
    s = [c.post("/api/v1/auth/password-strength", json={"password": "abc"}, headers=H).status_code for _ in range(4)]
    assert s == [200, 200, 200, 429]


def test_the_local_request_queue_is_capped_and_a_rejected_address_cannot_requeue(app_ctx, monkeypatch):
    from app import access_requests
    monkeypatch.setenv("SO_ACCESS_QUEUE_MAX", "2")
    base = int(access_requests.store.one("SELECT COUNT(*) AS n FROM so_access_requests WHERE status = 'pending'")["n"])
    monkeypatch.setenv("SO_ACCESS_QUEUE_MAX", str(base + 1))
    assert access_requests.refuse_reason("cap1@spectrum.com") == ""
    access_requests.queue("cap1@spectrum.com", "A", "h", "")
    assert access_requests.refuse_reason("cap2@spectrum.com") == "queue-full"
    assert access_requests.refuse_reason("cap1@spectrum.com") == ""                                         # an address already waiting just updates its request
    access_requests.decide("cap1@spectrum.com", "rejected", "admin@cox.com", "no")
    monkeypatch.setenv("SO_ACCESS_QUEUE_MAX", "500")
    assert access_requests.refuse_reason("cap1@spectrum.com") == "recently-decided"


# ------------------------------------------------------------------ F16: other domains move only when asked

def test_other_domains_do_not_move_by_default(monkeypatch):
    from app import auth_migration as am
    monkeypatch.setenv("SO_MIGRATE_FROM_DOMAINS", "cox.com")
    monkeypatch.delenv("SO_MIGRATE_OTHER_DOMAINS", raising=False)
    assert am.migration_reason({"email": "breakglass@example.org"}) == ""
    assert am.migration_reason({"email": "someone@cox.com"})
    monkeypatch.setenv("SO_MIGRATE_OTHER_DOMAINS", "1")
    assert am.migration_reason({"email": "breakglass@example.org"})


# ------------------------------------------------------------------ F17: the draft DDL never leaves the table without a check

def test_the_draft_ddl_adds_the_new_constraint_before_dropping_the_old_one():
    from app import auth_constraint as ac
    d = ac.DRAFT_DDL
    assert d.index("ADD CONSTRAINT APP_USERS_EMAIL_CHK2") < d.index("DROP CONSTRAINT APP_USERS_EMAIL_CHK;") and "ENABLE VALIDATE" in d
    assert ac.allows("REGEXP_LIKE(LOWER(email), '^[[:alpha:]]+@cox\\.com$')", "a@cox.com") is None          # a POSIX class is not Python: no verdict
    assert ac.allows("REGEXP_LIKE(LOWER(email), '^[a-z0-9._%+-]+@cox\\.com$')", "a@spectrum.com") is False


# ------------------------------------------------------------------ QA D-05 to D-08

def test_signup_answers_the_same_for_an_existing_and_a_new_address(app_ctx):
    c = client(app_ctx)
    body = {"display_name": "Same Answer", "password": "Quartz-Harbor-Lamp-77!", "confirm_password": "Quartz-Harbor-Lamp-77!"}
    new = c.post("/api/v1/auth/signup", json={**body, "email": "brand.new.d05@spectrum.com"}, headers=H)
    again = c.post("/api/v1/auth/signup", json={**body, "email": "brand.new.d05@spectrum.com"}, headers=H)             # already waiting
    existing = c.post("/api/v1/auth/signup", json={**body, "email": "qa.editor@spectrum.com"}, headers=H)               # a real account
    assert new.status_code == again.status_code == existing.status_code == 200
    assert new.json() == again.json() == existing.json() and set(new.json()) == {"ok", "message"}
    weak = {**body, "password": "abc", "confirm_password": "abc"}                                                       # the password rules do not depend on the address either
    a = c.post("/api/v1/auth/signup", json={**weak, "email": "another.new@spectrum.com"}, headers=H)
    b = c.post("/api/v1/auth/signup", json={**weak, "email": "qa.editor@spectrum.com"}, headers=H)
    assert a.status_code == b.status_code == 400 and a.json() == b.json()


def test_signup_spends_the_same_hashing_work_for_an_existing_address(app_ctx, monkeypatch):
    from app import auth_db
    calls = []
    real = auth_db.hash_password
    monkeypatch.setattr(auth_db, "hash_password", lambda p: (calls.append(1), real(p))[1])
    body = {"display_name": "T", "password": "Quartz-Harbor-Lamp-77!", "confirm_password": "Quartz-Harbor-Lamp-77!"}
    client(app_ctx).post("/api/v1/auth/signup", json={**body, "email": "timing.new@spectrum.com"}, headers=H)
    n_new = len(calls)
    client(app_ctx).post("/api/v1/auth/signup", json={**body, "email": "qa.editor@spectrum.com"}, headers=H)
    assert len(calls) - n_new == n_new == 1


def test_a_moved_cox_id_is_explained_only_to_someone_who_knows_a_password(app_ctx):
    old = cox_user()
    new = old.replace("@cox.com", "@spectrum.com")
    assert do_move(app_ctx, old, new)[1].status_code == 200
    c = client(app_ctx)
    wrong = c.post("/api/v1/auth/login", json={"email": old, "password": "Wrong-Pass-1234!"}, headers=H)
    nobody = c.post("/api/v1/auth/login", json={"email": "never.existed@cox.com", "password": "Wrong-Pass-1234!"}, headers=H)
    assert wrong.status_code == nobody.status_code == 401 and wrong.json() == nobody.json() and "moved" not in wrong.text
    for pw in (PW, NEW_PW):                                                       # the password the Cox ID had, or the one the Spectrum account has now
        ok = c.post("/api/v1/auth/login", json={"email": old, "password": pw}, headers=H)
        assert ok.status_code == 403 and "moved to your Spectrum account" in ok.text and "spectrum.com" not in ok.text


def test_anonymous_logout_is_a_success_not_a_server_error(app_ctx):
    from fastapi.testclient import TestClient
    c = TestClient(app_ctx, raise_server_exceptions=False)
    for headers in ({}, {"X-SO-Client": "web"}, {"Authorization": "Bearer"}, {"Authorization": "Bearer not.a.token"}):
        r = c.post("/api/v1/auth/logout", headers=headers)
        assert r.status_code in (200, 204, 401), (headers, r.status_code, r.text)
    s = admin(app_ctx)
    assert post(s, "/auth/logout", {}).status_code == 200
    assert s.get("/api/v1/auth/me", headers=H).status_code == 401                 # the session is gone


def test_a_lockout_is_generic_carries_retry_after_and_looks_the_same_for_an_unknown_address(app_ctx):
    from app import auth_db
    auth_db.create_active_user("lock.me@spectrum.com", "Lock Me", auth_db.hash_password(PW), "viewer", "admin@cox.com")
    c = client(app_ctx)
    wrong = {"password": "Wrong-Pass-1234!"}
    first = c.post("/api/v1/auth/login", json={"email": "lock.me@spectrum.com", **wrong}, headers=H)
    assert first.status_code == 401 and "Retry-After" not in first.headers
    for _ in range(4):
        c.post("/api/v1/auth/login", json={"email": "lock.me@spectrum.com", **wrong}, headers=H)
    locked = c.post("/api/v1/auth/login", json={"email": "lock.me@spectrum.com", "password": PW}, headers=H)     # even the right password is refused now
    assert locked.status_code == 401 and int(locked.headers["Retry-After"]) >= 1
    assert locked.json() == first.json()                                         # the same words as any wrong password
    for _ in range(5):
        c.post("/api/v1/auth/login", json={"email": "no.such.person@spectrum.com", **wrong}, headers=H)
    ghost = c.post("/api/v1/auth/login", json={"email": "no.such.person@spectrum.com", **wrong}, headers=H)
    assert ghost.status_code == 401 and int(ghost.headers["Retry-After"]) >= 1 and ghost.json() == locked.json()   # an address with no account behaves the same
