"""The person's background jobs: list, cancel from anywhere, dismiss; owner isolation; finished jobs kept for the retention window."""
import os
import time

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

import pytest  # noqa: E402

from app.services import jobs  # noqa: E402


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    from fastapi.testclient import TestClient
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as cl:
        yield cl


def _hdr(client, email):
    tok = client.post("/api/v1/auth/login", json={"email": email, "password": "Spectrum!Demo2026"}).json()["token"]
    return {"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"}


def _slow(job):
    for _ in range(200):
        job.check()
        time.sleep(0.02)
    return {"ok": True}


def test_lists_only_my_jobs_with_label_and_page(client):
    a, b = _hdr(client, "admin@cox.com"), _hdr(client, "editor@cox.com")
    j = jobs.start("s2tm_run", "admin@cox.com", ["x"], _slow, meta={"label": "S2TM: running approved tests", "path": "/ai/s2tm"})
    try:
        mine = client.get("/api/v1/jobs", headers=a).json()
        assert any(x["id"] == j.id and x["label"].startswith("S2TM") and x["path"] == "/ai/s2tm" for x in mine["jobs"])
        assert mine["running"] >= 1
        assert all(x["id"] != j.id for x in client.get("/api/v1/jobs", headers=b).json()["jobs"])      # not visible to someone else
        assert client.post(f"/api/v1/jobs/{j.id}/cancel", headers=b).status_code == 404                 # nor cancellable by them
    finally:
        j.cancel()


def test_cancel_then_dismiss(client):
    a = _hdr(client, "admin@cox.com")
    j = jobs.start("s2tm_run", "admin@cox.com", ["x"], _slow)
    assert client.delete(f"/api/v1/jobs/{j.id}", headers=a).status_code == 409                          # running: cancel first
    assert client.post(f"/api/v1/jobs/{j.id}/cancel", headers=a).status_code == 200
    for _ in range(100):
        if jobs.get(j.id).state != "running":
            break
        time.sleep(0.02)
    assert client.delete(f"/api/v1/jobs/{j.id}", headers=a).status_code == 200
    assert jobs.get(j.id) is None


def test_finished_jobs_stay_for_the_retention_window(monkeypatch):
    j = jobs.start("s2tm_run", "keep@cox.com", ["x"], lambda job: {"done": 1})
    for _ in range(100):
        if jobs.get(j.id).state != "running":
            break
        time.sleep(0.02)
    j.finished = time.time() - 2 * 3600                       # finished two hours ago: the old one-hour rule would have dropped it
    jobs.start("s2tm_run", "other@cox.com", ["x"], lambda job: None)    # starting any job runs the clean-up
    assert jobs.get(j.id) is not None and jobs.get(j.id).result == {"done": 1}
    assert jobs.FINISHED_KEEP_S == 48 * 3600


def test_sign_out_clears_my_jobs_and_nobody_elses(client):
    a, b = _hdr(client, "admin@cox.com"), _hdr(client, "editor@cox.com")
    running = jobs.start("s2tm_run", "admin@cox.com", ["x"], _slow)
    done = jobs.start("s2tm_run", "admin@cox.com", ["x"], lambda job: {"ok": 1})
    theirs = jobs.start("s2tm_run", "editor@cox.com", ["x"], _slow)
    for _ in range(100):
        if jobs.get(done.id).state != "running":
            break
        time.sleep(0.02)
    try:
        r = client.post("/api/v1/jobs/clear", headers=a).json()
        assert r["cancelled"] >= 1 and r["removed"] >= 1
        assert jobs.get(done.id) is None                          # finished: forgotten
        assert jobs.get(running.id) is None                       # running: cancelled AND gone from memory
        assert running.cancelled()
        assert jobs.get(theirs.id).state == "running"             # another person's job is untouched
        assert all(x["id"] != done.id for x in client.get("/api/v1/jobs", headers=a).json()["jobs"])
    finally:
        theirs.cancel()


def test_finished_jobs_are_purged_on_list_and_get_and_memory_is_bounded(monkeypatch):
    me = "purge.me@cox.com"
    monkeypatch.setattr(jobs, "FINISHED_KEEP_S", 0.2)
    j = jobs.start("s2tm_run", me, ["x"], lambda job: {"ok": 1})
    for _ in range(100):
        if jobs.get(j.id).state != "running":
            break
        time.sleep(0.02)
    time.sleep(0.3)
    assert jobs.list_for(me) == [] and jobs.get(j.id) is None            # nobody started a job: the listing alone purged it
    monkeypatch.setattr(jobs, "FINISHED_KEEP_S", 3600)
    monkeypatch.setattr(jobs, "MAX_FINISHED_PER_USER", 3)
    made = [jobs.start("s2tm_run", me, ["x"], lambda job: {"ok": 1}) for _ in range(5)]
    for m in made:
        for _ in range(100):
            if m.state != "running":
                break
            time.sleep(0.02)
    assert len(jobs.list_for(me)) <= 3
    assert jobs.forget_all(me)["removed"] >= 1 and jobs.list_for(me) == []
