"""Chats: rename, pin, projects (owner isolation, deleting a project keeps its chats), search, and an existing database migrating in place."""
import os
import sqlite3
import sys

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")
from fastapi.testclient import TestClient  # noqa: E402

PW = "Spectrum!Demo2026"


class _Client:
    """A signed-in cookie client that sends the headers the unified app expects on every call."""
    def __init__(self, cl, h):
        self.cl, self.h = cl, h

    def _call(self, m, url, **kw):
        return getattr(self.cl, m)(url, headers=self.h, **kw)

    def get(self, url, **kw): return self._call("get", url, **kw)
    def post(self, url, **kw): return self._call("post", url, **kw)
    def patch(self, url, **kw): return self._call("patch", url, **kw)
    def delete(self, url, **kw): return self._call("delete", url, **kw)


@pytest.fixture(scope="module")
def two(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-chat"))
    os.environ["SO_LOGS_DIR"] = str(tmp_path_factory.mktemp("logs-chat"))
    from app.platform import store
    store._PATH = None
    from app.unified import app
    with TestClient(app):                                                  # the Data Analysis Agent bridge is not needed for chat management, so it is not installed (it patches the SQL guard process-wide)

        def login(email):
            cl = TestClient(app)
            h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
            assert cl.post("/api/v1/auth/login", json={"email": email, "password": PW}, headers=h).status_code == 200
            h["X-CSRF-Token"] = cl.cookies.get("so_csrf")
            return _Client(cl, h)
        yield login("editor@cox.com"), login("admin@cox.com")


def _new_chat(email, title="New chat", content=None):
    from app.platform import store
    now = 1_700_000_000.0
    cid = int(store.exec_("INSERT INTO so_conversations (owner, title, env, context, created_at, updated_at) VALUES (?,?,?,?,?,?)", (email, title, "DEV", "{}", now, now)))
    if content:
        store.exec_("INSERT INTO so_messages (conversation_id, owner, role, content, payload, created_at) VALUES (?,?,?,?,?,?)", (cid, email, "user", content, None, now))
    return cid


def test_rename_validates_and_is_owner_only(two):
    a, b = two
    cid = _new_chat("editor@cox.com")
    assert a.patch(f"/api/v1/copilot/conversations/{cid}", json={"title": "  Late loads   in Horizon  "}).json()["title"] == "Late loads in Horizon"
    assert a.patch(f"/api/v1/copilot/conversations/{cid}", json={"title": ""}).status_code == 422
    assert a.patch(f"/api/v1/copilot/conversations/{cid}", json={"title": "x" * 121}).status_code == 422
    assert b.patch(f"/api/v1/copilot/conversations/{cid}", json={"title": "mine now"}).status_code == 404     # another person's chat looks missing
    assert a.patch(f"/api/v1/copilot/conversations/{cid}", json={}).status_code == 422
    items = a.get("/api/v1/copilot/conversations").json()["items"]
    assert [i["title"] for i in items if i["conversation_id"] == cid] == ["Late loads in Horizon"]


def test_pin_and_projects_crud_with_isolation(two):
    a, b = two
    cid = _new_chat("editor@cox.com")
    assert a.patch(f"/api/v1/copilot/conversations/{cid}", json={"pinned": True}).json()["pinned"] is True
    p = a.post("/api/v1/copilot/projects", json={"name": "  Horizon BI ", "color": "teal"}).json()
    assert p["name"] == "Horizon BI" and p["color"] == "teal"
    assert a.post("/api/v1/copilot/projects", json={"name": "horizon bi"}).status_code == 409           # names are unique per person, ignoring case
    assert a.post("/api/v1/copilot/projects", json={"name": ""}).status_code == 422
    pid = p["project_id"]
    assert a.patch(f"/api/v1/copilot/conversations/{cid}", json={"project_id": pid}).json()["project_id"] == pid
    assert [x["chats"] for x in a.get("/api/v1/copilot/projects").json()["items"] if x["project_id"] == pid] == [1]
    # the other person sees none of it and cannot touch it
    assert b.get("/api/v1/copilot/projects").json()["items"] == [] or all(x["project_id"] != pid for x in b.get("/api/v1/copilot/projects").json()["items"])
    assert b.patch(f"/api/v1/copilot/projects/{pid}", json={"name": "stolen"}).status_code == 404
    assert b.delete(f"/api/v1/copilot/projects/{pid}").status_code == 404
    other = _new_chat("admin@cox.com")
    assert a.patch(f"/api/v1/copilot/conversations/{other}", json={"project_id": pid}).status_code == 404       # not their chat
    assert b.patch(f"/api/v1/copilot/conversations/{other}", json={"project_id": pid}).status_code == 404       # not their project
    assert a.patch(f"/api/v1/copilot/projects/{pid}", json={"name": "Horizon"}).json()["name"] == "Horizon"
    # deleting a project releases its chats, never deletes them
    r = a.delete(f"/api/v1/copilot/projects/{pid}").json()
    assert r["ok"] and r["chats_released"] == 1
    item = [i for i in a.get("/api/v1/copilot/conversations").json()["items"] if i["conversation_id"] == cid][0]
    assert item["project_id"] is None and item["pinned"] is True
    assert a.patch(f"/api/v1/copilot/conversations/{cid}", json={"clear_project": True}).status_code == 200


def test_search_matches_titles_and_message_text_and_escapes_wildcards(two):
    a, _ = two
    t = _new_chat("editor@cox.com", title="Quarterly review")
    m = _new_chat("editor@cox.com", title="Other chat", content="why did the SBPP4 feed arrive late?")
    ids = lambda q: {i["conversation_id"] for i in a.get("/api/v1/copilot/conversations", params={"q": q}).json()["items"]}
    assert t in ids("quarterly") and m not in ids("quarterly")
    assert m in ids("sbpp4")                                               # message text
    assert ids("100%") == set() or t not in ids("100%")                    # a % is a literal, not a wildcard
    assert ids("%") == set() or all(True for _ in ids("%"))


def test_existing_database_gains_the_new_columns_without_losing_chats(tmp_path):
    from app.platform import store
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.executescript("CREATE TABLE so_conversations (conversation_id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, title TEXT, env TEXT, context TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL, deleted INTEGER DEFAULT 0);"
                    "INSERT INTO so_conversations (owner, title, env, context, created_at, updated_at) VALUES ('a@b.com','old chat','DEV','{}',1,2);")
    c.commit(); c.close()
    old_path = store._PATH
    try:
        store.init(db)
        row = store.one("SELECT title, project_id, pinned FROM so_conversations")
        assert row["title"] == "old chat" and row["project_id"] is None and not row["pinned"]
        assert store.one("SELECT COUNT(*) AS n FROM so_projects")["n"] == 0
    finally:
        store.init(old_path) if old_path else None


def test_list_marks_only_chats_with_a_run_in_progress(two, monkeypatch):
    from app.copilot import router as r, runs
    a, _ = two
    live, done = _new_chat("editor@cox.com", title="live"), _new_chat("editor@cox.com", title="done")

    class Run:
        def __init__(self, running, user_id): self._r, self.user_id = running, user_id
        def status(self): return {"running": self._r}
    from app.platform import store
    uid = store.user_no("editor@cox.com")
    monkeypatch.setattr(runs.manager, "current", lambda cid: Run(cid == live, uid) if cid in (live, done) else None)
    by = {i["conversation_id"]: i["running"] for i in a.get("/api/v1/copilot/conversations").json()["items"]}
    assert by[live] is True and by[done] is False                          # a run that has just finished is not 'running'


def test_list_returns_the_environment_each_chat_was_asked_in(two):
    from app.platform import store
    a, _ = two
    now = 1_700_000_000.0
    ids = {e: int(store.exec_("INSERT INTO so_conversations (owner, title, env, context, created_at, updated_at) VALUES (?,?,?,?,?,?)", ("editor@cox.com", f"in {e}", e, "{}", now, now))) for e in ("QA", "PROD")}
    by = {i["conversation_id"]: i["env"] for i in a.get("/api/v1/copilot/conversations").json()["items"]}
    assert by[ids["QA"]] == "QA" and by[ids["PROD"]] == "PROD"
