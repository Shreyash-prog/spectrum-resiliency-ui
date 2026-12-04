"""Daily use: is a person actually using the Studio on a given day?"""
import os
from datetime import datetime, timedelta, timezone

import pytest

os.environ["COX_EH_DEMO"] = "1"
os.environ.setdefault("COX_EH_JWT_SECRET", "test-secret-0123456789abcdef0123456789")

from fastapi.testclient import TestClient  # noqa: E402

PW = "Spectrum!Demo2026"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    os.environ["COX_EH_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    from app.main import app
    with TestClient(app) as c:
        yield c


def _h(c, email="admin@cox.com"):
    tok = c.post("/api/v1/auth/login", json={"email": email, "password": PW}).json()["token"]
    return {"Authorization": f"Bearer {tok}", "X-EH-Env": "DEV"}


def _yesterday():
    # the demo seed has no sessions at weekends, so look at the latest weekday before today
    d = datetime.now(timezone.utc) - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d.strftime("%Y-%m-%d")


def test_describe_and_classify():
    from app.services.usage_analytics import classify, describe
    assert describe("POST", "/studio/configs/bulk") == ("Saved configs", False)
    assert describe("GET", "/studio/configs/one")[0] == "Opened a config"
    assert describe("POST", "/studio/lint")[1] is True          # automatic, folded away
    assert classify(0, 0, 0, 0)["level"] == "none"
    assert classify(2, 3, 0, 1)["level"] == "light"
    assert classify(8, 20, 0, 6)["level"] == "active"
    assert classify(45, 90, 1, 20)["level"] == "engaged"
    assert classify(3, 10, 3, 4)["level"] == "engaged"


def test_everyone_on_a_day(client):
    r = client.get("/api/v1/usage/day", params={"date": _yesterday(), "tz": 0}, headers=_h(client))
    assert r.status_code == 200
    d = r.json()
    assert d["summary"]["people"] == len(d["users"])
    assert sum(d["summary"][k] for k in ("engaged", "active", "light", "none")) == len(d["users"])
    used = [u for u in d["users"] if u["requests"]]
    assert used and all(len(u["hours"]) == 24 for u in d["users"])
    assert used[0]["active_minutes"] >= used[-1]["active_minutes"]


def test_one_person_day_reads_like_a_timeline(client):
    r = client.get("/api/v1/usage/users/editor@cox.com/day", params={"date": _yesterday(), "tz": 0}, headers=_h(client))
    assert r.status_code == 200
    d = r.json()
    assert d["user"]["email"] == "editor@cox.com"
    assert d["verdict"]
    assert len(d["calendar"]) == 35 and d["calendar"][-1]["date"] == _yesterday()
    times = [e["ts"] for e in d["events"]]
    assert times == sorted(times)
    assert all(not e["text"].startswith("Config checks") or e["failed"] for e in d["events"])


def test_bad_date_and_permissions(client):
    assert client.get("/api/v1/usage/day", params={"date": "yesterday"}, headers=_h(client)).status_code == 422
    assert client.get("/api/v1/usage/day", params={"date": _yesterday()}, headers=_h(client, "viewer@cox.com")).status_code == 403
    assert client.get("/api/v1/usage/users/nobody@nowhere.com/day", params={"date": _yesterday()}, headers=_h(client)).status_code == 404
