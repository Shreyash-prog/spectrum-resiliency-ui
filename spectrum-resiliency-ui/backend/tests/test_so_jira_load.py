"""Jira under many people: each call carries that person's own token, a 429 is retried once after the wait Jira asks for, a persistent
429 gives a clear message, and no more than SO_JIRA_MAX_CONCURRENT calls are in flight at once."""
import threading
import time

import httpx
import pytest

from app.jira import client as jc


def _patch(monkeypatch, handler):
    real = httpx.Client
    monkeypatch.setattr(jc.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **{k: v for k, v in kw.items() if k != "transport"}))
    monkeypatch.setattr(jc.time, "sleep", lambda s: None)


def test_each_call_carries_that_persons_token(monkeypatch):
    seen = []
    _patch(monkeypatch, lambda req: (seen.append(req.headers["Authorization"]), httpx.Response(200, json={"displayName": "x", "emailAddress": "x@x"}))[1])
    jc.ReadOnlyJira("https://jira.example.com", "tok-alice", auth="server").myself()
    jc.ReadOnlyJira("https://jira.example.com", "tok-bob", auth="server").myself()
    assert seen == ["Bearer tok-alice", "Bearer tok-bob"]


def test_429_is_retried_once_then_succeeds(monkeypatch):
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(429, headers={"Retry-After": "2"}) if calls["n"] == 1 else httpx.Response(200, json={"displayName": "ok", "emailAddress": ""})
    _patch(monkeypatch, handler)
    assert jc.ReadOnlyJira("https://jira.example.com", "t", auth="server").myself()["name"] == "ok" and calls["n"] == 2


def test_persistent_429_gives_a_clear_message(monkeypatch):
    _patch(monkeypatch, lambda req: httpx.Response(429))
    with pytest.raises(jc.JiraError) as e:
        jc.ReadOnlyJira("https://jira.example.com", "t", auth="server").myself()
    assert "rate-limiting" in str(e.value)


def test_calls_in_flight_are_bounded(monkeypatch):
    monkeypatch.setattr(jc, "_JIRA_SLOTS", threading.BoundedSemaphore(3))
    state = {"now": 0, "peak": 0}
    lock = threading.Lock()

    def handler(req):
        with lock:
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
        time.sleep(0.05)
        with lock:
            state["now"] -= 1
        return httpx.Response(200, json={"displayName": "x", "emailAddress": ""})
    _patch(monkeypatch, handler)
    ts = [threading.Thread(target=lambda: jc.ReadOnlyJira("https://jira.example.com", "t", auth="server").myself()) for _ in range(30)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert state["peak"] <= 3
