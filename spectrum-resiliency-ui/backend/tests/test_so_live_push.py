"""The live push channel: the first event is the current state, an unchanged portfolio only heartbeats, a change in the portfolio
(a status flips, an incident opens) produces a new event with a different fingerprint, and the connection cap is enforced."""
import os

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"

from fastapi import HTTPException  # noqa: E402

from app.resiliency import router as r  # noqa: E402


def cc(status="COMPLETED", incs=0, score=90):
    return {"health_score": score, "counts": {status: 1}, "incidents": {"open": incs, "unacknowledged": incs}, "approvals_pending": 0,
            "products": [{"product_id": "p1", "status": status, "severity": "healthy" if status == "COMPLETED" else "critical"}], "generated_at": "now", "elapsed_ms": 5}


def test_fingerprint_ignores_timings_and_tracks_real_changes():
    a, b = cc(), cc()
    b["generated_at"], b["elapsed_ms"] = "later", 999
    assert r._fingerprint(a) == r._fingerprint(b)                     # timings never count as a change
    assert r._fingerprint(a) != r._fingerprint(cc("FAILED", incs=1, score=60))
    assert r._fingerprint(a) != r._fingerprint(cc(incs=1))            # an incident opening is a change on its own


def _run(coro):
    import asyncio
    return asyncio.new_event_loop().run_until_complete(coro)


def _put(env, value):
    import time as _t
    r._PAGE_CACHE[("cc", env)] = (_t.time(), value)


def test_stream_first_event_then_change(monkeypatch):
    monkeypatch.setenv("SO_LIVE_TICK_SEC", "0.01")
    r._PAGE_CACHE.clear(); r._FP_MEMO.clear()
    _put("DEV", cc())
    gen = r._live_stream("DEV")
    first = _run(gen.__anext__())
    assert first.startswith("event: status") and '"first": true' in first
    import time as _t
    _t.sleep(0.01)
    _put("DEV", cc("FAILED", incs=2, score=55))                       # the portfolio changes
    second = _run(gen.__anext__())
    assert second.startswith("event: status") and '"first": false' in second and '"open_incidents": 2' in second
    _run(gen.aclose())


def test_unchanged_portfolio_does_not_repeat_events(monkeypatch):
    monkeypatch.setenv("SO_LIVE_TICK_SEC", "0.01")
    r._PAGE_CACHE.clear(); r._FP_MEMO.clear()
    _put("DEV", cc())
    gen = r._live_stream("DEV")
    assert _run(gen.__anext__()).startswith("event: status")
    real = r.time.time
    monkeypatch.setattr(r.time, "time", lambda: real() + 100)          # 20 s pass: a heartbeat comment, not a second event
    assert _run(gen.__anext__()).startswith(": heartbeat")
    _run(gen.aclose())


def test_many_open_streams_hold_no_threads(monkeypatch):
    """200 open pages must not use 200 worker threads (the pool is shared with every other request)."""
    import asyncio
    import threading
    monkeypatch.setenv("SO_LIVE_TICK_SEC", "0.05")
    r._PAGE_CACHE.clear(); r._FP_MEMO.clear()
    _put("DEV", cc())
    before = threading.active_count()

    async def main():
        gens = [r._live_stream("DEV") for _ in range(200)]
        firsts = await asyncio.gather(*[g.__anext__() for g in gens])
        assert all(f.startswith("event: status") for f in firsts)
        during = threading.active_count()
        await asyncio.gather(*[g.aclose() for g in gens])
        return during
    during = _run(main())
    assert during - before < 5


def test_connection_cap(monkeypatch):
    monkeypatch.setenv("SO_LIVE_MAX", "1")
    before = r._LIVE["n"]
    r._live_acquire()
    with pytest.raises(HTTPException) as e:
        r._live_acquire()
    assert e.value.status_code == 429
    r._live_release()
    assert r._LIVE["n"] == before


# ---------------------------------------------------------------- first-party UX events

PW = "Spectrum!Demo2026"


@pytest.fixture(scope="module")
def web(tmp_path_factory):
    os.environ["SO_COOKIE_SECURE"] = "0"
    os.environ["SO_DATA_DIR"] = str(tmp_path_factory.mktemp("sodata-ux"))
    os.environ["SO_LOGS_DIR"] = str(tmp_path_factory.mktemp("logs-ux"))
    from fastapi.testclient import TestClient
    from app.platform import store
    store._PATH = None
    from app.unified import app
    with TestClient(app) as c:
        h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
        assert c.post("/api/v1/auth/login", json={"email": "editor@cox.com", "password": PW}, headers=h).status_code == 200
        h["X-CSRF-Token"] = c.cookies.get("so_csrf")
        yield c, h


def test_ux_event_is_audited_without_query_string(web):
    from app.platform import store
    c, h = web
    r = c.post("/api/v1/so/ux-event", json={"name": "page_view", "path": "/products?q=secret-token&x=1#frag"}, headers=h)
    assert r.status_code == 200
    row = store.rows("SELECT category, action, actor, object_id FROM so_audit WHERE category='ux' ORDER BY audit_id DESC LIMIT 1")[0]
    assert (row["category"], row["action"], row["actor"], row["object_id"]) == ("ux", "PAGE_VIEW", "editor@cox.com", "/products")
    assert "secret-token" not in str(store.rows("SELECT * FROM so_audit WHERE category='ux'"))


def test_ux_event_rejects_unknown_names_and_anonymous(web):
    c, h = web
    assert c.post("/api/v1/so/ux-event", json={"name": "drop_table", "path": "/"}, headers=h).status_code == 400
    assert c.post("/api/v1/so/ux-event", json={"name": "Bad Name!", "path": "/"}, headers=h).status_code == 422
    from fastapi.testclient import TestClient
    from app.unified import app
    assert TestClient(app).post("/api/v1/so/ux-event", json={"name": "page_view", "path": "/"}).status_code in (401, 403)


# ---------------------------------------------------------------- pages stay warm

def test_used_pages_are_rebuilt_before_expiry_and_idle_ones_dropped(monkeypatch):
    import time as _t
    monkeypatch.setenv("SO_STATUS_CACHE_SEC", "10")
    monkeypatch.setenv("SO_WARM_TICK_SEC", "0.01")
    monkeypatch.setenv("SO_WARM_IDLE_SEC", "900")
    r._WARM.clear(); r._PAGE_CACHE.clear()
    calls = {"n": 0}

    def build():
        calls["n"] += 1
        return {"n": calls["n"]}
    key = ("cc-warm-test", "DEV")
    first = r._page_cached(key, build)
    assert first == {"n": 1} and key in r._WARM
    r._PAGE_CACHE[key] = (_t.time() - 9, r._PAGE_CACHE[key][1])       # 9 of 10 s old: due (older than 70% of the ttl)
    for _ in range(100):
        if calls["n"] >= 2:
            break
        _t.sleep(0.05)
    assert calls["n"] >= 2                                              # rebuilt by the warmer, nobody waited
    assert r._PAGE_CACHE[key][1]["n"] >= 2
    r._WARM[key][1] = _t.time() - 5000                                  # nobody asked for 80+ minutes
    for _ in range(100):
        if key not in r._WARM:
            break
        _t.sleep(0.05)
    assert key not in r._WARM
    r._PAGE_CACHE.pop(key, None)


def test_cold_page_is_built_once_for_a_crowd(monkeypatch):
    import threading as th
    import time as _t
    monkeypatch.setenv("SO_STATUS_CACHE_SEC", "30")
    monkeypatch.setenv("SO_WARM", "0")
    r._PAGE_CACHE.clear(); r._FLIGHT.clear()
    calls = {"n": 0}

    def build():
        calls["n"] += 1
        _t.sleep(0.3)
        return {"ok": True}
    out = []
    ts = [th.Thread(target=lambda: out.append(r._page_cached(("cold-crowd", "DEV"), build))) for _ in range(60)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert calls["n"] == 1 and len(out) == 60 and all(o == {"ok": True} for o in out)
    r._PAGE_CACHE.pop(("cold-crowd", "DEV"), None)
