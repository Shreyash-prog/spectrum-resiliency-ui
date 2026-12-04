"""Jira for one signed-in user: their own token, read-only calls, every read logged and citable (J-… ids)."""
from __future__ import annotations

import time
from typing import Any, Dict, List

from ..platform import secrets, store
from ..resiliency import warehouse as wh
from ..resiliency.guarded_sql import QueryResult
import os

from .client import JiraDenied, JiraError, ReadOnlyJira, check_site, config, guess_auth

KIND = "jira"


class NotConnected(JiraError):
    pass


def site_for(email: str) -> Dict[str, str]:
    """The person's own Jira address and sign-in type, else the optional server default (SO_JIRA_URL)."""
    meta = secrets.status(email, KIND).get("meta") or {}
    cfg = config()
    site = meta.get("site") or cfg["url"]
    return {"site": site, "auth": meta.get("auth") or (guess_auth(site) if site and not os.environ.get("SO_JIRA_AUTH") else cfg["auth"]), "email": meta.get("email", "")}


def client_for(email: str):
    token = secrets.get(email, KIND)
    if not token:
        raise NotConnected("Jira is not connected for you yet. Add your Jira address and personal token in Insight Agent → Jira.")
    if wh.is_demo():
        from .demo import DemoJira
        return DemoJira(token)
    s = site_for(email)
    if not s["site"]:
        raise NotConnected("Add your Jira address in Insight Agent → Jira.")
    return ReadOnlyJira(check_site(s["site"]), token, auth=s["auth"], email=s["email"])


def verify(token: str, account_email: str = "", site: str = "", auth: str = "") -> Dict[str, Any]:
    """Check a token against the person's Jira before it is stored (calls /myself). Raises JiraError on failure."""
    if wh.is_demo():
        from .demo import DemoJira
        return DemoJira(token).myself()
    if not site:
        raise JiraError("Enter your Jira address, for example https://yourcompany.atlassian.net or https://jira.corp.cox.com.")
    return ReadOnlyJira(site, token, auth=auth or guess_auth(site), email=account_email).myself()


def _log(actor: str, env: str, what: str, purpose: str, status: str, rows: int = 0, ms: int = 0, error: str = "") -> str:
    qid = "J-" + store.new_id("x")[2:]
    store.exec_("INSERT INTO so_query_log (query_id, at, actor, env, source, purpose, sql_text, status, row_count, elapsed_ms, error, connection) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (qid, time.time(), actor, env, "jira", purpose, what, status, rows, ms, error[:500] or None, "jira"))
    store.audit("jira", "READ" if status == "OK" else "READ_" + status, actor=actor, env=env, object_type="jira", object_id=qid,
                outcome="OK" if status == "OK" else status, detail={"what": what[:200]})
    return qid


def _result(qid: str, what: str, purpose: str, env: str, label: str, cols: List[str], rows: List[list], ms: int) -> QueryResult:
    return QueryResult(query_id=qid, sql=what, executed_sql=what, columns=cols, rows=rows, row_count=len(rows), truncated=False,
                       elapsed_ms=ms, env=env, source=label, tables=["JIRA"], retrieved_at=time.time(), purpose=purpose)


def search(actor: str, env: str, jql: str, purpose: str = "Search Jira", max_results: int = 20, start_at: int = 0) -> QueryResult:
    what = f"JQL: {jql}" + (f" [from {start_at}]" if start_at else "")
    t0 = time.time()
    try:
        cl = client_for(actor)
        d = cl.search(jql, max_results=max(1, min(int(max_results or 20), 50)), start_at=start_at)
    except (JiraError, JiraDenied) as exc:
        _log(actor, env, what, purpose, "DENIED" if isinstance(exc, JiraDenied) else "ERROR", error=str(exc))
        raise
    ms = int((time.time() - t0) * 1000)
    cols = ["KEY", "SUMMARY", "STATUS", "PRIORITY", "ASSIGNEE", "UPDATED"]
    rows = [[i["key"], i["summary"], i["status"], i["priority"], i["assignee"], (i["updated"] or "")[:16].replace("T", " ")] for i in d["issues"]]
    qid = _log(actor, env, what, purpose, "OK", len(rows), ms)
    res = _result(qid, what, purpose, env, cl.label, cols, rows, ms)
    res.jira = d          # type: ignore[attr-defined]
    return res


def issue(actor: str, env: str, key: str, purpose: str = "Read a Jira issue") -> QueryResult:
    what = f"GET issue {key}"
    t0 = time.time()
    try:
        cl = client_for(actor)
        d = cl.issue(key)
    except (JiraError, JiraDenied) as exc:
        _log(actor, env, what, purpose, "DENIED" if isinstance(exc, JiraDenied) else "ERROR", error=str(exc))
        raise
    ms = int((time.time() - t0) * 1000)
    rows = [[d["key"], d["summary"], d["status"], d["priority"], d["assignee"], (d["updated"] or "")[:16].replace("T", " ")]]
    qid = _log(actor, env, what, purpose, "OK", 1, ms)
    res = _result(qid, what, purpose, env, cl.label, ["KEY", "SUMMARY", "STATUS", "PRIORITY", "ASSIGNEE", "UPDATED"], rows, ms)
    res.jira = d          # type: ignore[attr-defined]
    return res


def projects(actor: str, env: str, purpose: str = "List Jira projects") -> QueryResult:
    """The projects the person can see: the agent uses the keys to write precise JQL instead of guessing."""
    what = "GET project"
    t0 = time.time()
    try:
        cl = client_for(actor)
        ps = cl.projects()
    except (JiraError, JiraDenied) as exc:
        _log(actor, env, what, purpose, "DENIED" if isinstance(exc, JiraDenied) else "ERROR", error=str(exc))
        raise
    ms = int((time.time() - t0) * 1000)
    rows = [[p["key"], p["name"], p["type"]] for p in ps]
    qid = _log(actor, env, what, purpose, "OK", len(rows), ms)
    return _result(qid, what, purpose, env, cl.label, ["KEY", "NAME", "TYPE"], rows, ms)


def extract(actor: str, env: str, jql: str, purpose: str = "Extract Jira issues", max_issues: int = 1000) -> Dict[str, Any]:
    """Page through a JQL search (50 per request, up to max_issues) for a dataset. One logged read-only query per page set."""
    what = f"JQL: {jql} [extract up to {max_issues}]"
    t0 = time.time()
    issues: List[Dict[str, Any]] = []
    total = 0
    try:
        cl = client_for(actor)
        start = 0
        while len(issues) < max_issues:
            d = cl.search(jql, max_results=50, start_at=start)
            total = d.get("total", 0)
            got = d.get("issues", [])
            issues.extend(got)
            start += len(got)
            if not got or start >= total:
                break
    except (JiraError, JiraDenied) as exc:
        _log(actor, env, what, purpose, "DENIED" if isinstance(exc, JiraDenied) else "ERROR", error=str(exc))
        raise
    ms = int((time.time() - t0) * 1000)
    qid = _log(actor, env, what, purpose, "OK", len(issues), ms)
    return {"query_id": qid, "issues": issues[:max_issues], "total": total, "elapsed_ms": ms, "label": cl.label, "truncated": total > len(issues)}
