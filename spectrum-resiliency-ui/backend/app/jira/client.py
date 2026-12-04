"""Read-only Jira access for the Insight Agent.

Guardrails (enforced here, not in the UI):
* Each person connects their own Jira: their address and their token (no administrator step). The address must be
  https, a host name (no IP literal, no localhost, no credentials) on an allowed domain - SO_JIRA_HOSTS, default
  *.atlassian.net, *.cox.com, *.charter.com, *.spectrum.com - so nobody can point the server at an arbitrary host.
  SO_JIRA_URL, if set, is only the default address offered. Redirects are not followed.
* Only HTTP GET, and only to an allowlist of read endpoints (myself, search, issue, comments, projects). Any other
  method or path raises JiraDenied before a request is made. There is no create/edit/transition/comment code path.
* Bounded: 15 s timeout, at most 50 issues per search, JQL at most 1,000 characters.
* The token travels only in the Authorization header of these requests. Errors never echo it.

Auth modes (SO_JIRA_AUTH): "cloud" (Atlassian Cloud: the user's email + API token, HTTP Basic) or "server"
(Data Center / Server: personal access token, Bearer). In DEMO mode a synthetic Jira answers instead.
"""
from __future__ import annotations

import base64
import threading
import time
import os
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import httpx

API = "/rest/api/2"
_ALLOWED = [re.compile(p) for p in (r"^/rest/api/2/myself$", r"^/rest/api/2/search$", r"^/rest/api/2/issue/[A-Z][A-Z0-9_]+-\d+$",
                                    r"^/rest/api/2/issue/[A-Z][A-Z0-9_]+-\d+/comment$", r"^/rest/api/2/project$")]
MAX_RESULTS = 50
MAX_JQL = 1000
KEY_RE = re.compile(r"\b([A-Z][A-Z0-9_]{1,15}-\d{1,7})\b")


_JIRA_SLOTS = threading.BoundedSemaphore(max(1, int(os.environ.get("SO_JIRA_MAX_CONCURRENT") or 20)))


class JiraDenied(PermissionError):
    pass


class JiraError(RuntimeError):
    pass


def config() -> Dict[str, Any]:
    url = (os.environ.get("SO_JIRA_URL") or "").strip().rstrip("/")
    auth = (os.environ.get("SO_JIRA_AUTH") or "cloud").strip().lower()
    return {"url": url, "auth": auth if auth in ("cloud", "server") else "cloud"}


def allowed_hosts() -> List[str]:
    raw = os.environ.get("SO_JIRA_HOSTS", "*.atlassian.net,*.cox.com,*.charter.com,*.spectrum.com")
    return [h.strip().lower() for h in raw.split(",") if h.strip()]


def _host_ok(host: str) -> bool:
    import fnmatch
    import ipaddress
    host = host.lower().rstrip(".")
    try:
        ipaddress.ip_address(host); return False           # IP literals are never allowed
    except ValueError:
        pass
    if host in ("localhost",) or host.endswith(".localhost") or "." not in host:
        return False
    return any(fnmatch.fnmatch(host, p) or (p.startswith("*.") and host == p[2:]) for p in allowed_hosts())


def check_site(url: str) -> str:
    """A person's own Jira address -> normalised https base URL, or a JiraError that says what is wrong."""
    url = (url or "").strip()
    if url and "://" not in url:
        url = "https://" + url
    u = urlparse(url)
    if u.scheme != "https" or not u.hostname or u.username or u.password or u.query or u.fragment:
        raise JiraError("Enter your Jira address as https://…, for example https://yourcompany.atlassian.net or https://jira.corp.cox.com.")
    if not _host_ok(u.hostname):
        raise JiraError(f"{u.hostname} is not an allowed Jira host. Allowed: {', '.join(allowed_hosts())}.")
    path = re.sub(r"/(secure|browse|jira|projects)(/.*)?$", "", u.path.rstrip("/"))   # a pasted page link -> the site root
    return f"https://{u.hostname.lower()}{(':' + str(u.port)) if u.port else ''}{path}"


def guess_auth(url: str) -> str:
    """Atlassian Cloud signs in with email + API token; Jira Server / Data Center with a personal access token."""
    return "cloud" if (urlparse(url).hostname or "").endswith(".atlassian.net") else "server"


def _check_base(url: str) -> str:
    u = urlparse(url)
    if u.scheme != "https" or not u.hostname or u.username or u.password:
        raise JiraError("The Jira address must be an https URL.")
    return f"https://{u.hostname}{(':' + str(u.port)) if u.port else ''}{u.path.rstrip('/')}"


def _allowed(method: str, path: str) -> None:
    if method != "GET":
        raise JiraDenied(f"Jira is read-only here: {method} is not allowed.")
    if not any(p.match(path) for p in _ALLOWED):
        raise JiraDenied(f"Jira endpoint not allowed: {path}")


class ReadOnlyJira:
    label = "Jira"

    def __init__(self, base_url: str, token: str, *, auth: str = "cloud", email: str = "") -> None:
        self.base = _check_base(base_url)
        self.mode = auth if auth in ("cloud", "server") else "cloud"
        if auth == "cloud":
            if not email:
                raise JiraError("Atlassian Cloud tokens need the account email.")
            self._auth = "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode()
        else:
            self._auth = "Bearer " + token
        self.label = f"Jira ({urlparse(self.base).hostname})"

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        _allowed("GET", path)
        # Everyone uses their own token, each call with its own client (no cookie jar or connection shared between people). What is shared is this
        # server's outbound address: at most SO_JIRA_MAX_CONCURRENT calls in flight (default 20), and one retry, after the wait Jira asks for
        # (Retry-After, at most 5 s), on 429 or a gateway error.
        with _JIRA_SLOTS:
            for attempt in (0, 1):
                try:
                    with httpx.Client(timeout=15.0, follow_redirects=False) as h:
                        r = h.get(self.base + path, params=params or {}, headers={"Authorization": self._auth, "Accept": "application/json"})
                except httpx.HTTPError as exc:
                    raise JiraError(f"Jira could not be reached ({type(exc).__name__}).") from None
                if attempt == 0 and r.status_code in (429, 502, 503, 504):
                    try:
                        wait = min(5.0, max(0.5, float(r.headers.get("Retry-After", "1"))))
                    except ValueError:
                        wait = 1.0
                    time.sleep(wait)
                    continue
                break
        if r.status_code == 429:
            raise JiraError("Jira is rate-limiting requests right now. Try again in a moment.")
        if r.status_code in (401, 403):
            raise JiraError("Jira refused the token (401/403). Check it in Insight Agent → Jira.")
        if r.status_code == 404:
            raise JiraError("Not found in Jira, or your account cannot see it.")
        if r.status_code >= 300:
            raise JiraError(f"Jira returned HTTP {r.status_code}.")
        return r.json()

    # --- the only operations that exist ---
    def myself(self) -> Dict[str, Any]:
        d = self._get(f"{API}/myself")
        return {"name": d.get("displayName") or d.get("name") or "", "email": d.get("emailAddress") or ""}

    def projects(self) -> List[Dict[str, Any]]:
        d = self._get(f"{API}/project")
        return [{"key": p.get("key", ""), "name": p.get("name", ""), "type": p.get("projectTypeKey", "")} for p in (d if isinstance(d, list) else [])][:200]

    def search(self, jql: str, max_results: int = 20, start_at: int = 0) -> Dict[str, Any]:
        jql = (jql or "").strip()
        if not jql or len(jql) > MAX_JQL:
            raise JiraDenied("JQL must be 1–1,000 characters.")
        d = self._get(f"{API}/search", {"jql": jql, "maxResults": min(max_results, MAX_RESULTS), "startAt": max(0, int(start_at)),
                                         "fields": "summary,status,priority,assignee,reporter,updated,created,resolutiondate,issuetype,labels,resolution,project,components,fixVersions,parent"})
        return {"total": d.get("total", 0), "issues": [_flat(i) for i in d.get("issues", [])]}

    def issue(self, key: str) -> Dict[str, Any]:
        if not KEY_RE.fullmatch(key):
            raise JiraDenied("Not a Jira issue key.")
        d = self._get(f"{API}/issue/{key}", {"expand": "changelog", "fields": "summary,status,priority,assignee,reporter,updated,created,issuetype,labels,description,resolution,comment"})
        f = _flat(d)
        f["description"] = ((d.get("fields") or {}).get("description") or "")[:4000]
        f["comments"] = [{"author": (c.get("author") or {}).get("displayName", ""), "created": c.get("created", ""), "body": (c.get("body") or "")[:1500]}
                         for c in ((d.get("fields") or {}).get("comment") or {}).get("comments", [])[-10:]]
        f["changes"] = [{"at": h.get("created", ""), "by": (h.get("author") or {}).get("displayName", ""),
                         "items": [f"{it.get('field')}: {it.get('fromString')} → {it.get('toString')}" for it in h.get("items", [])]}
                        for h in (d.get("changelog") or {}).get("histories", [])[-15:]]
        return f


def _flat(i: Dict[str, Any]) -> Dict[str, Any]:
    f = i.get("fields") or {}
    name = lambda o: (o or {}).get("displayName") or (o or {}).get("name") or ""   # noqa: E731
    return {"key": i.get("key", ""), "summary": f.get("summary", ""), "status": name(f.get("status")), "priority": name(f.get("priority")),
            "assignee": name(f.get("assignee")) or "Unassigned", "type": name(f.get("issuetype")), "updated": f.get("updated", ""), "created": f.get("created", ""),
            "labels": f.get("labels") or [], "resolution": name(f.get("resolution")),
            "reporter": name(f.get("reporter")), "resolved": f.get("resolutiondate") or "", "project": (f.get("project") or {}).get("key", "") or (i.get("key", "").split("-")[0]),
            "components": [c.get("name", "") for c in (f.get("components") or [])], "fix_versions": [v.get("name", "") for v in (f.get("fixVersions") or [])],
            "parent": (f.get("parent") or {}).get("key", "")}
