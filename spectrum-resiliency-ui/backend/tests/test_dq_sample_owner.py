"""F21: a DQ sample job's status (and its sample rows) are only for the person who started it."""
import time

from app.services import dq_sample_jobs as dj


def test_status_is_only_for_the_owner(monkeypatch):
    monkeypatch.setattr(dj, "run_dq_on_sample", lambda payload, **o: {"rows_returned": 1, "sample_failing_rows": [{"SSN": "123-45-6789"}]})
    jid = dj.start_job({"dq_sql": "select 1 from dual"}, owner="Alice@Spectrum.com", sample_size=100)
    for _ in range(100):
        s = dj.get_status(jid, owner="alice@spectrum.com")
        if s and s["status"] in ("done", "failed"):
            break
        time.sleep(0.05)
    assert s and s["status"] == "done" and s["result"]["rows_returned"] == 1        # the owner (any letter case) sees it
    assert dj.get_status(jid, owner="mallory@spectrum.com") is None                  # somebody else: the same answer as a missing id
    assert dj.get_status(jid, owner="") is None
    assert dj.get_status(jid) is not None                                            # an internal caller without an owner is unchanged


def test_the_endpoint_hides_other_peoples_jobs(monkeypatch, tmp_path):
    import os
    os.environ["COX_EH_DEMO"] = "1"
    os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path)
    from fastapi.testclient import TestClient
    from app.main import app
    from app.routers import dq_sample as r
    monkeypatch.setattr(r, "is_demo", lambda: False)              # the demo shortcut has no owners; this is the live path
    monkeypatch.setattr(dj, "run_dq_on_sample", lambda payload, **o: {"rows_returned": 2})
    jid = dj.start_job({"dq_sql": "x"}, owner="editor@cox.com")
    time.sleep(0.3)
    with TestClient(app) as c:
        def hdr(email):
            t = c.post("/api/v1/auth/login", json={"email": email, "password": "Spectrum!Demo2026"}).json()["token"]
            return {"Authorization": f"Bearer {t}", "X-EH-Env": "DEV"}
        assert c.get(f"/api/v1/dq-sample/status/{jid}", headers=hdr("editor@cox.com")).status_code == 200
        assert c.get(f"/api/v1/dq-sample/status/{jid}", headers=hdr("viewer@cox.com")).status_code == 404
