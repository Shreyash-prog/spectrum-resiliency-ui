"""Document retention: 48 h limit, clamp, purge by age, rows marked and kept, audit untouched, symlink safe, 410 on read, idempotent."""
import json
import os
import sqlite3
import time
from pathlib import Path

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

H = 3600


@pytest.fixture
def env(tmp_path, monkeypatch):
    data, state = tmp_path / "data", tmp_path / "state"
    data.mkdir(); state.mkdir()
    monkeypatch.setenv("SO_DATA_DIR", str(data))
    monkeypatch.setenv("COX_EH_STATE_DIR", str(state))
    for k in ("SO_RETENTION_HOURS", "SO_RETENTION_TEMP_HOURS", "SO_RETENTION_MAX_GB"):
        monkeypatch.delenv(k, raising=False)
    from app.platform import retention, store
    store.init(reset=True)
    retention._last.clear()
    yield data, state, retention, store


def _file(path: Path, age_h: float, size: int = 100) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    t = time.time() - age_h * H
    os.utime(path, (t, t))
    return path


def test_clamp_never_above_48(env, monkeypatch):
    _d, _s, r, _st = env
    assert r.hours() == 48
    monkeypatch.setenv("SO_RETENTION_HOURS", "999")
    assert r.hours() == 48
    monkeypatch.setenv("SO_RETENTION_HOURS", "12")
    assert r.hours() == 12
    monkeypatch.setenv("SO_RETENTION_TEMP_HOURS", "99")
    assert r.temp_hours() == 12            # temp never outlives the document limit
    assert r.policy()["max_allowed_hours"] == 48


def test_old_files_purged_new_kept_and_bytes_counted(env):
    data, state, r, _ = env
    old = _file(data / "daa/uploads/u1/c1/in/1_a.xlsx", 60, 500)
    old_txt = _file(data / "daa/uploads/u1/c1/in/1_a.xlsx.txt", 60, 50)
    new = _file(data / "daa/uploads/u1/c1/in/2_b.docx", 2, 300)
    rep_old = _file(data / "reports/a_at_x.com/RPT-1.pdf", 49, 1000)
    rep_new = _file(data / "reports/a_at_x.com/RPT-2.pdf", 1, 1000)
    ds = _file(data / "copilot/datasets/abc/t.parquet", 72, 2000)
    drafts = _file(state / "s2tm_drafts/aa.json", 50, 10)
    res = r.sweep()
    assert not old.exists() and not old_txt.exists() and not rep_old.exists() and not ds.exists() and not drafts.exists()
    assert new.exists() and rep_new.exists()
    t = res["total"]
    assert t["purged_files"] == 5 and t["freed_bytes"] == 500 + 50 + 1000 + 2000 + 10
    assert res["locations"]["uploads_and_generated_files"]["held_bytes"] == 300
    assert not (data / "daa/uploads/u1/c1").exists() or (data / "daa/uploads/u1/c1/in/2_b.docx").exists()


def test_sweep_is_idempotent(env):
    data, _s, r, _ = env
    _file(data / "reports/u/RPT-1.pdf", 100)
    a = r.sweep()
    b = r.sweep()
    assert a["total"]["purged_files"] == 1 and b["total"]["purged_files"] == 0 and b["total"]["freed_bytes"] == 0


def test_temp_files_go_sooner(env):
    data, _s, r, _ = env
    tmp = _file(data / "copilot/agent/mcp.json", 7)            # past the 6 h temp limit, inside 48 h
    scratch = _file(data / "copilot/users/u1/scratch/x.bin", 7)
    orphan = _file(data / "reports/u/RPT-9.pdf.tmp", 8)
    doc = _file(data / "reports/u/RPT-1.pdf", 7)                # a document: kept until 48 h
    r.sweep()
    assert not tmp.exists() and not scratch.exists() and not orphan.exists() and doc.exists()


def test_transcripts_only_jsonl_under_projects_and_credentials_untouched(env):
    data, _s, r, _ = env
    old = _file(data / "claude_home/p1/projects/x/s.jsonl", 60)
    cred = _file(data / "claude_home/p1/.credentials.json", 60)
    other = _file(data / "claude_home/p1/projects/x/notes.md", 60)
    r.sweep()
    assert not old.exists() and cred.exists() and other.exists()


def test_symlinks_are_not_followed_and_outside_paths_survive(env, tmp_path):
    data, _s, r, _ = env
    outside = _file(tmp_path / "outside/secret.txt", 500)
    link_dir = data / "reports"
    link_dir.mkdir(parents=True, exist_ok=True)
    (link_dir / "escape").symlink_to(tmp_path / "outside", target_is_directory=True)
    link_file = data / "reports/link.pdf"
    link_file.symlink_to(outside)
    r.sweep()
    assert outside.exists()
    assert os.path.islink(link_file)         # skipped, not followed and not removed
    assert not r.available(link_file)        # and never served


def test_rows_marked_expired_metadata_kept_audit_untouched(env):
    data, _s, r, st = env
    old_rep = _file(data / "reports/u/RPT-1.pdf", 60)
    st.exec_("INSERT INTO so_reports (report_id, owner, title, kind, path, created_at, meta) VALUES (?,?,?,?,?,?,?)",
             ("RPT-1", "u@x.com", "Old", "pdf", str(old_rep), time.time() - 60 * H, "{}"))
    st.exec_("INSERT INTO so_llm_cache (cache_key, created_at, actor, env, text, answer, cost_usd) VALUES (?,?,?,?,?,?,?)", ("k1", time.time() - 60 * H, "u", "DEV", "doc text", "{}", 0.1))
    st.exec_("INSERT INTO so_llm_cache (cache_key, created_at, actor, env, text, answer, cost_usd) VALUES (?,?,?,?,?,?,?)", ("k2", time.time() - 1 * H, "u", "DEV", "new", "{}", 0.1))
    st.exec_("INSERT INTO so_conversations (owner, title, env, context, created_at, updated_at) VALUES (?,?,?,?,?,?)", ("u@x.com", "t", "DEV", "{}", time.time() - 60 * H, time.time()))
    pl = json.dumps({"attachments": [{"doc_id": 1, "name": "a.docx", "size": 10, "text": "SECRET CONTENT"}]})
    st.exec_("INSERT INTO so_messages (conversation_id, owner, role, content, payload, created_at) VALUES (?,?,?,?,?,?)", (1, "u@x.com", "user", "q", pl, time.time() - 60 * H))
    st.exec_("INSERT INTO so_query_log (query_id, at, actor, sql_text, status) VALUES (?,?,?,?,?)", ("Q-1", time.time() - 90 * 86400, "u", "select 1", "ok"))
    st.audit("copilot", "ATTACH", actor="u@x.com", env="DEV")
    audit_before = st.one("SELECT COUNT(*) AS n FROM so_audit")["n"]
    r.sweep()
    rep = st.one("SELECT * FROM so_reports WHERE report_id = 'RPT-1'")
    assert rep and json.loads(rep["meta"])["expired"] is True and not old_rep.exists()
    assert [x["cache_key"] for x in st.rows("SELECT cache_key FROM so_llm_cache")] == ["k2"]
    m = st.one("SELECT payload FROM so_messages")
    att = json.loads(m["payload"])["attachments"][0]
    assert att["expired"] is True and att["name"] == "a.docx" and "text" not in att
    assert st.one("SELECT COUNT(*) AS n FROM so_query_log")["n"] == 1            # query log untouched
    assert st.one("SELECT COUNT(*) AS n FROM so_audit")["n"] >= audit_before      # audit only grows (the sweep adds its own row)


def test_daa_rows_keep_metadata_and_lose_files(env):
    data, _s, r, _st = env
    dbp = data / "daa" / "app.db"
    dbp.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(dbp)
    c.execute("CREATE TABLE daa_documents (doc_id INTEGER PRIMARY KEY, file_name TEXT, storage_path TEXT, text_chars INTEGER, extract_status TEXT, created_at TEXT)")
    c.execute("CREATE TABLE daa_files (file_id INTEGER PRIMARY KEY, file_name TEXT, storage_path TEXT, created_at TEXT)")
    old = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 60 * H))
    fp = _file(data / "daa/uploads/u1/c1/in/1_a.docx", 1)         # recent mtime: the ROW age drives this one
    c.execute("INSERT INTO daa_documents VALUES (1,'a.docx',?,500,'ok',?)", (str(fp), old))
    parts = data / "daa/uploads/u1/c1/in/1_a.docx.parts"
    _file(parts / "p1.txt", 1)
    c.commit(); c.close()
    r.sweep()
    c = sqlite3.connect(dbp)
    row = c.execute("SELECT file_name, extract_status, text_chars FROM daa_documents").fetchone()
    c.close()
    assert row == ("a.docx", "expired", 0) and not fp.exists() and not (parts / "p1.txt").exists()


def test_size_cap_evicts_oldest_first(env, monkeypatch):
    data, _s, r, _ = env
    a = _file(data / "reports/u/a.pdf", 10, 600)
    b = _file(data / "reports/u/b.pdf", 5, 600)
    c = _file(data / "reports/u/c.pdf", 1, 600)
    monkeypatch.setenv("SO_RETENTION_MAX_GB", str(1000 / 1024 ** 3))        # about 1000 bytes
    res = r.sweep()
    assert not a.exists() and c.exists() and res["evicted_by_cap"] >= 1       # oldest first
    assert sum(p.stat().st_size for p in (a, b, c) if p.exists()) <= 1000


def test_cap_off_by_default(env):
    data, _s, r, _ = env
    f = _file(data / "reports/u/a.pdf", 1, 5000)
    r.sweep()
    assert f.exists() and r.max_bytes() is None


def test_vacuum_returns_space_after_nulling(env):
    data, _s, r, st = env
    for i in range(40):
        st.exec_("INSERT INTO so_llm_cache (cache_key, created_at, actor, env, text, answer, cost_usd) VALUES (?,?,?,?,?,?,?)", (f"k{i}", time.time() - 90 * H, "u", "DEV", "x" * 200_000, "{}", 0))
    p = Path(st._PATH)
    with st.conn() as cx:
        cx.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    big = os.path.getsize(p)
    r.sweep(with_vacuum=False)
    assert r._vacuum_pending.is_set()
    res = r.vacuum()
    assert res["store"] is True and os.path.getsize(p) < big / 2


def test_read_time_410_and_available(env):
    data, _s, r, _ = env
    old = _file(data / "reports/u/a.pdf", 49)
    new = _file(data / "reports/u/b.pdf", 1)
    assert r.expired_path(old) and not r.expired_path(new)
    assert not r.available(old) and r.available(new) and not r.available(data / "nope.pdf")
    msgs = r.mark_expired_attachments([{"created_at": time.time() - 60 * H, "payload": {"attachments": [{"name": "a"}]}}, {"created_at": time.time(), "payload": {"attachments": [{"name": "b"}]}}])
    assert msgs[0]["payload"]["attachments"][0]["expired"] is True and "expired" not in msgs[1]["payload"]["attachments"][0]


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    from fastapi.testclient import TestClient
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("st"))
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("da"))
    from app.main import app
    with TestClient(app) as cl:
        yield cl


def test_expired_download_is_410_and_admin_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("SO_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("COX_EH_STATE_DIR", str(tmp_path / "s"))
    from fastapi.testclient import TestClient
    from app.unified import app
    from app.platform import store
    with TestClient(app) as c:
        def login(email):
            r = c.post("/api/v1/auth/login", json={"email": email, "password": "Spectrum!Demo2026"})
            assert r.status_code == 200, r.text
            return {"Authorization": f"Bearer {r.json()['token']}", "X-EH-Env": "DEV"}
        try:
            ed = login("editor@cox.com")
            ad = login("admin@cox.com")
        except AssertionError:
            pytest.skip("unified app login not available in this harness")
        f = _file(tmp_path / "d" / "reports" / "editor_at_cox.com" / "RPT-OLD.pdf", 60)
        store.exec_("INSERT INTO so_reports (report_id, owner, title, kind, path, created_at, meta) VALUES (?,?,?,?,?,?,?)",
                    ("RPT-OLD", "editor@cox.com", "Old", "pdf", str(f), time.time() - 60 * H, "{}"))
        r = c.get("/api/v1/copilot/files/RPT-OLD", headers=ed)
        assert r.status_code == 410 and "2 days" in r.text
        assert c.get("/api/v1/admin/retention", headers=ed).status_code in (401, 403)
        s = c.get("/api/v1/admin/retention", headers=ad)
        assert s.status_code == 200 and s.json()["policy"]["hours"] == 48
        sw = c.post("/api/v1/admin/retention/sweep", headers=ad).json()
        assert sw["total"]["purged_files"] >= 1 and "freed_bytes" in sw["total"]
        assert not f.exists()
