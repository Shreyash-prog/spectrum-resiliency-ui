"""Reports produced on the trending pages are kept for their owner and listed under Quality > Reports: private,
always downloaded as an attachment (never rendered on this origin), and cleaned up by housekeeping like the rest."""
import os

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"
os.environ["SO_HOUSEKEEPING"] = "0"
PW = "Spectrum!Demo2026"
HTML = "<!doctype html><html><body><h1>DQ trend</h1><script>alert(1)</script></body></html>"


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-rpt"))
    from fastapi.testclient import TestClient
    from app.platform import store
    store._PATH = None
    from app.unified import app as a
    with TestClient(a):
        yield a


def client(app, email):
    from fastapi.testclient import TestClient
    c = TestClient(app)
    h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
    assert c.post("/api/v1/auth/login", json={"email": email, "password": PW}, headers=h).status_code == 200
    h["X-CSRF-Token"] = c.cookies.get("so_csrf")
    return c, h


def test_saved_trending_report_is_listed_private_and_downloaded(app):
    c, h = client(app, "editor@cox.com")
    r = c.post("/api/v1/so/reports/saved", json={"title": "DQ trend: CHARTER/ACCOUNT", "source": "DQ trending", "html": HTML}, headers=h)
    assert r.status_code == 200, r.text
    rid, url = r.json()["report_id"], r.json()["url"]
    item = next(i for i in c.get("/api/v1/so/reports", headers=h).json()["items"] if i["report_id"] == rid)
    assert item["meta"]["source"] == "DQ trending" and item["kind"] == "html" and "/" not in item["title"]
    d = c.get(url, headers=h)
    assert d.status_code == 200 and d.headers["content-type"].startswith("text/html")
    assert d.headers["content-disposition"].startswith("attachment") and d.headers.get("x-content-type-options") == "nosniff"
    assert d.text == HTML
    o, ho = client(app, "viewer@cox.com")
    assert o.get(url, headers=ho).status_code == 404                                # someone else's report
    assert all(i["report_id"] != rid for i in o.get("/api/v1/so/reports", headers=ho).json()["items"])


def test_saved_report_validation_and_csrf(app):
    c, h = client(app, "editor@cox.com")
    assert c.post("/api/v1/so/reports/saved", json={"title": "", "source": "x", "html": HTML}, headers=h).status_code in (400, 422)
    assert c.post("/api/v1/so/reports/saved", json={"title": "t", "source": "x", "html": "short"}, headers=h).status_code in (400, 422)
    no_csrf = {k: v for k, v in h.items() if k != "X-CSRF-Token"}
    assert c.post("/api/v1/so/reports/saved", json={"title": "t", "source": "x", "html": HTML}, headers=no_csrf).status_code == 403
