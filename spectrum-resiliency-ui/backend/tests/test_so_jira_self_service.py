"""Each person connects their own Jira (address + token) with no administrator step. The address is checked so the
server can only be pointed at an https Jira on an allowed domain (no IP literals, no localhost, no credentials)."""
import os

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_COOKIE_SECURE"] = "0"
PW = "Spectrum!Demo2026"


def test_site_rules():
    from app.jira.client import JiraError, check_site, guess_auth
    assert check_site("jira.corp.cox.com") == "https://jira.corp.cox.com"
    assert check_site("https://acme.atlassian.net/browse/DATA-412") == "https://acme.atlassian.net"
    assert check_site("https://jira.charter.com:8443/jira/secure/Dashboard.jspa") == "https://jira.charter.com:8443"
    for bad in ["http://jira.corp.cox.com", "https://10.0.0.5", "https://localhost", "https://user:pw@jira.cox.com",
                "https://evil.example.com", "https://jira.cox.com.evil.io", "https://[::1]", "ftp://jira.cox.com"]:
        with pytest.raises(JiraError):
            check_site(bad)
    assert guess_auth("https://acme.atlassian.net") == "cloud" and guess_auth("https://jira.corp.cox.com") == "server"


@pytest.fixture(scope="module")
def app_ctx(tmp_path_factory):
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-jira-self"))
    from fastapi.testclient import TestClient
    from app.platform import secrets, store
    store._PATH = None
    secrets.reset_cache()
    from app.unified import app
    with TestClient(app) as c:
        yield app, c


def test_live_user_connects_own_site_without_admin(app_ctx, monkeypatch):
    app, _ = app_ctx
    from fastapi.testclient import TestClient
    c = TestClient(app)
    h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
    assert c.post("/api/v1/auth/login", json={"email": "editor@cox.com", "password": PW}, headers=h).status_code == 200
    h["X-CSRF-Token"] = c.cookies.get("so_csrf")
    # behave as LIVE for the Jira calls only; no network: /myself is stubbed and records where it would have gone
    from app.jira import client as jc, router as jr, service as js
    seen = {}
    monkeypatch.setattr(jr.wh, "is_demo", lambda: False); monkeypatch.setattr(js.wh, "is_demo", lambda: False)
    monkeypatch.delenv("SO_JIRA_URL", raising=False)
    def fake_myself(self):
        seen.update(base=self.base, auth=self.mode); return {"name": "Editor Person"}
    monkeypatch.setattr(jc.ReadOnlyJira, "myself", fake_myself)
    st = c.get("/api/v1/jira/status", headers=h).json()
    assert st["configured"] is True and st["site"] is None and "*.cox.com" in st["allowed_hosts"]
    bad = c.put("/api/v1/jira/token", json={"token": "x" * 20, "site": "https://evil.example.com"}, headers=h)
    assert bad.status_code == 400 and "not an allowed Jira host" in bad.json()["detail"]
    ok = c.put("/api/v1/jira/token", json={"token": "pat-" + "y" * 30, "site": "jira.corp.cox.com"}, headers=h)
    assert ok.status_code == 200, ok.text
    assert seen == {"base": "https://jira.corp.cox.com", "auth": "server"}
    st = ok.json()
    assert st["connected"] and st["site"] == "https://jira.corp.cox.com" and st["auth"] == "server" and "y" * 10 not in str(st)
    assert js.client_for("editor@cox.com").base == "https://jira.corp.cox.com"
