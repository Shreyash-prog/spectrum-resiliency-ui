"""Claude runs queue fairly: a few at once, one per person, the rest wait in order and are told their place."""
import threading
import time

from app.copilot import gate


def _inner(tag, hold=0.0, started=None):
    def go():
        if started is not None:
            started.append(tag)
        time.sleep(hold)
        yield {"type": "text", "delta": tag}
    return go


def test_runs_pass_through_and_slot_is_released(monkeypatch):
    monkeypatch.setenv("SO_CLAUDE_MAX_RUNS", "2")
    out = list(gate.gated("a@x", _inner("a"), lambda: False))
    assert out == [{"type": "text", "delta": "a"}]
    assert gate.snapshot()["running"] == 0 and gate.snapshot()["queued"] == 0


def test_one_run_per_person(monkeypatch):
    monkeypatch.setenv("SO_CLAUDE_MAX_RUNS", "5")
    started = []
    first = gate.gated("a@x", _inner("a", 0.4, started), lambda: False)
    t = threading.Thread(target=lambda: list(first)); t.start()
    time.sleep(0.15)
    second = list(gate.gated("a@x", _inner("a2"), lambda: False))
    assert second and second[0]["code"] == "already_running"
    t.join()


def test_cap_queue_order_and_busy(monkeypatch):
    monkeypatch.setenv("SO_CLAUDE_MAX_RUNS", "2")
    monkeypatch.setenv("SO_CLAUDE_QUEUE_SEC", "5")
    started, results, peak = [], {}, {"n": 0}

    def person(n):
        evs = list(gate.gated(f"u{n}@x", _inner(f"u{n}", 0.5, started), lambda: False))
        results[n] = evs
        peak["n"] = max(peak["n"], 0)
    ts = []
    for n in range(5):
        t = threading.Thread(target=person, args=(n,)); t.start(); ts.append(t); time.sleep(0.05)
    seen = []
    for _ in range(20):
        seen.append(gate.snapshot()["running"])
        time.sleep(0.1)
    for t in ts:
        t.join()
    assert max(seen) <= 2                                           # never more than the cap at once
    assert started == ["u0", "u1", "u2", "u3", "u4"]                # first in, first started
    assert any(e.get("type") == "status" and "line" in e["text"] for e in results[4])   # the last one was told its place
    assert all(any(e.get("delta") for e in results[n]) for n in range(5))                 # everyone was served


def test_queue_timeout_and_cancel(monkeypatch):
    monkeypatch.setenv("SO_CLAUDE_MAX_RUNS", "1")
    monkeypatch.setenv("SO_CLAUDE_QUEUE_SEC", "5")
    t = threading.Thread(target=lambda: list(gate.gated("a@x", _inner("a", 2.5), lambda: False))); t.start()
    time.sleep(0.2)
    cancelled = {"v": False}
    threading.Timer(0.5, lambda: cancelled.update(v=True)).start()
    out = list(gate.gated("b@x", _inner("b"), lambda: cancelled["v"]))
    assert out[-1] == {"type": "cancelled"} and gate.snapshot()["queued"] == 0     # cancelling leaves the queue
    t.join()


# ---------------------------------------------------------------- everyone uses their own seat

def test_each_person_runs_with_their_own_token_and_private_state(monkeypatch, tmp_path):
    import os
    import stat
    monkeypatch.setenv("SO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-server-wide-must-not-leak")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "server-wide-auth")
    from app.copilot import claude_direct as cd
    a = cd._env("tok-alice", "alice@x.com")
    b = cd._env("tok-bob", "bob@x.com")
    assert a["CLAUDE_CODE_OAUTH_TOKEN"] == "tok-alice" and b["CLAUDE_CODE_OAUTH_TOKEN"] == "tok-bob"
    assert "ANTHROPIC_API_KEY" not in a and "ANTHROPIC_AUTH_TOKEN" not in a            # no server-wide credential can outrank the person's seat
    assert a["CLAUDE_CONFIG_DIR"] != b["CLAUDE_CONFIG_DIR"]                              # separate session/settings folders
    assert a["CLAUDE_CONFIG_DIR"] == cd._env("tok-alice", "ALICE@x.com")["CLAUDE_CONFIG_DIR"]   # stable, case-insensitive
    assert stat.S_IMODE(os.stat(a["CLAUDE_CONFIG_DIR"]).st_mode) == 0o700
    assert "alice" not in a["CLAUDE_CONFIG_DIR"]                                         # the folder name does not reveal the email


def test_no_shared_claude_or_jira_token_fallback_exists():
    """A person without their own token is told to connect one; nothing falls back to a server-wide credential."""
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parent.parent / "app"
    src = "\n".join(p.read_text() for p in root.rglob("*.py") if "tests" not in p.parts)
    assert not re.search(r"environ\.get\(['\"](SO_CLAUDE_TOKEN|SO_JIRA_TOKEN|JIRA_API_TOKEN|JIRA_TOKEN)['\"]", src)
    assert 'secrets.get(email, "claude")' in src or "secrets.get(user_email, \"claude\")" in src or 'secrets.get(actor, "claude")' in src
