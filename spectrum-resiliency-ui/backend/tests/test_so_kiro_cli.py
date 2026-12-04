"""Kiro integration: per-person isolation, clean output, and that Claude's engines are untouched."""
import os
import stat
import sys

import pytest

from app.copilot import kiro_cli, providers


@pytest.fixture(autouse=True)
def _root(tmp_path, monkeypatch):
    monkeypatch.setenv("SO_KIRO_ROOT", str(tmp_path / "kiro"))
    monkeypatch.setenv("SO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SECRET_TEST", "must-not-leak")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-leak")
    monkeypatch.setenv("ORA_PROD_PASSWORD", "must-not-leak")


def test_each_person_gets_their_own_folder_and_home():
    a, b = kiro_cli.env_for("ann@example.com"), kiro_cli.env_for("bob@example.com")
    assert a["HOME"] != b["HOME"]
    assert kiro_cli.user_dir("ann@example.com") != kiro_cli.user_dir("bob@example.com")
    assert kiro_cli.person_key("Ann@Example.com ") == kiro_cli.person_key("ann@example.com")
    assert kiro_cli.work_dir("ann@example.com", 5) != kiro_cli.work_dir("ann@example.com", 6)


@pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX permissions")
def test_folders_are_private():
    d = kiro_cli.user_dir("ann@example.com")
    for p in (d, d / "home", d / "work", d.parent, d.parent.parent):
        assert stat.S_IMODE(os.stat(p).st_mode) == 0o700


def test_environment_is_allow_listed():
    env = kiro_cli.env_for("ann@example.com")
    assert not any(v == "must-not-leak" for v in env.values())
    assert env["XDG_DATA_HOME"].startswith(env["HOME"]) and env["NO_COLOR"] == "1"


def test_empty_email_is_refused():
    with pytest.raises(kiro_cli.KiroError):
        kiro_cli.person_key("  ")


def test_ansi_and_spinner_noise_is_removed():
    assert kiro_cli.clean("\x1b[32mHello\x1b[0m\r\nworld\r\x07") == "Hello\nworld"
    out, rest = kiro_cli._drain("abc\x1b[3")          # an escape sequence still arriving is held back
    assert out == "abc" and rest.startswith("\x1b")


def test_only_company_sign_in_links_are_shown(monkeypatch):
    monkeypatch.setenv("SO_KIRO_START_URL", "https://charter-cloud-connect.awsapps.com/start")
    assert kiro_cli._link_ok("https://device.sso.us-east-1.amazonaws.com/?user_code=ABCD-EFGH")
    assert kiro_cli._link_ok("https://charter-cloud-connect.awsapps.com/start/#/device")
    assert not kiro_cli._link_ok("http://device.sso.us-east-1.amazonaws.com/")
    assert not kiro_cli._link_ok("https://evil.example.com/amazonaws.com")


def test_identity_is_read_from_whoami_json():
    assert kiro_cli._identity({"account": {"email": "Ann@Example.com"}}) == "ann@example.com"
    assert kiro_cli._identity({"startUrl": "x"}) is None


def test_kiro_is_registered_but_never_the_default(monkeypatch):
    assert "kiro" in providers._PROVIDERS
    monkeypatch.delenv("SO_COPILOT_PROVIDER", raising=False)
    assert providers.active("").name != "kiro"
    assert {"hybrid", "investigator", "claude_direct", "claude_cli"} <= set(providers._PROVIDERS)


def test_not_available_until_the_person_connects(monkeypatch):
    monkeypatch.setattr(kiro_cli.wh, "is_demo", lambda: False)
    monkeypatch.setattr(kiro_cli, "binary", lambda: "/opt/kiro-cli/bin/kiro-cli")
    monkeypatch.setattr(kiro_cli, "connected", lambda email: False)
    assert "Connect your Kiro" in kiro_cli.available("ann@example.com")


# ---------------------------------------------------------------- the merged Kiro path with the guardrails (fake kiro-cli, offline)
import json
import stat as _stat

PW = "Spectrum!Demo2026"
FAKE = r'''#!/usr/bin/env python3
# SYNTHETIC stand-in for kiro-cli (not a capture of the real tool).
import json, sys
a = sys.argv[1:]
open("__LOG__", "a").write(json.dumps(a) + "\n")
if a[:1] == ["whoami"]:
    print(json.dumps({"email": "editor@cox.com"}))
elif "/usage" in a:
    print("│ KIRO PRO │\n 120 of 1000 credits covered\n resets on 2026-12-01")
else:
    print("The feed was header-only. Password=Hunter2secret was in the note.")
'''


@pytest.fixture()
def kiro_app(tmp_path, monkeypatch):
    for k, v in (("SO_DEMO", "1"), ("COX_EH_DEMO", "1"), ("SO_COOKIE_SECURE", "0"), ("SO_HOUSEKEEPING", "0")):
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("SO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SO_KIRO_ROOT", str(tmp_path / "kiro"))
    monkeypatch.setenv("SO_INSIGHT_ENGINE", "kiro")
    monkeypatch.setenv("SO_KIRO_TOOLS", "0")
    fake = tmp_path / "kiro-cli"
    fake.write_text(FAKE.replace("__LOG__", str(tmp_path / "args.log")))
    fake.chmod(fake.stat().st_mode | _stat.S_IEXEC)
    monkeypatch.setenv("SO_KIRO_BIN", str(fake))
    from fastapi.testclient import TestClient
    from app.platform import secrets, store
    store._PATH = None
    secrets.reset_cache()
    from app.copilot import kiro_models
    kiro_models.reset_tables_cache()
    kiro_cli._USAGE_CACHE.clear()
    from app.unified import app
    from app.resiliency import warehouse as wh
    with TestClient(app) as c:
        monkeypatch.setattr(wh, "is_demo", lambda: False)          # the Kiro path is for live deployments
        secrets.put("editor@cox.com", kiro_cli.KIND, "connected", account="editor@cox.com", meta={})
        secrets.put("admin@cox.com", kiro_cli.KIND, "connected", account="editor@cox.com", meta={})   # the fake's whoami answers one identity for everyone
        yield app, lambda: [json.loads(x) for x in (tmp_path / "args.log").read_text().splitlines()]


def _client(app, email):
    from fastapi.testclient import TestClient
    c = TestClient(app)
    h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
    assert c.post("/api/v1/auth/login", json={"email": email, "password": PW}, headers=h).status_code == 200
    h["X-CSRF-Token"] = c.cookies.get("so_csrf")
    return c, h


def _dollar_keys(o, path=""):
    out = []
    if isinstance(o, dict):
        for k, v in o.items():
            if k.endswith("_usd") or k in ("usd", "estimate_usd"):
                out.append(path + "/" + k)
            out += _dollar_keys(v, path + "/" + k)
    elif isinstance(o, list):
        for v in o:
            out += _dollar_keys(v, path)
    return out


def _ask(c, h, q="Why did Contact Dictionary load zero rows?"):
    evs = []
    with c.stream("POST", "/api/v1/copilot/ask", json={"question": q, "context": {"deep": True}}, headers=h) as r:
        assert r.status_code == 200
        for line in r.iter_lines():
            if line.startswith("data:"):
                evs.append(json.loads(line[5:]))
    return evs


def test_kiro_answer_has_no_dollar_fields_for_a_non_admin_and_is_scrubbed(kiro_app):
    app, calls = kiro_app
    c, h = _client(app, "editor@cox.com")
    evs = _ask(c, h)
    ans = next(e for e in evs if e.get("type") == "answer")["answer"]
    assert ans["engine"]["used"] == "kiro"
    assert _dollar_keys(evs) == []                                         # Kiro credits are not dollars, and no dollar field reaches a non-admin
    text = "".join(e.get("delta", "") for e in evs if e.get("type") == "text")
    assert "header-only" in text and "Hunter2secret" not in json.dumps(evs)   # the chat guard scrubs the Kiro answer like Claude's
    chat = [a for a in calls() if a[:1] == ["chat"] and "/usage" not in a]
    assert chat and "--model" not in chat[0]                                # the model picker is off by default


def test_admin_still_gets_the_envelope_fields(kiro_app):
    app, _ = kiro_app
    c, h = _client(app, "admin@cox.com")
    evs = _ask(c, h)
    assert any(e.get("type") == "answer" for e in evs), [e for e in evs if e.get("type") != "text"]
    ans = next(e for e in evs if e.get("type") == "answer")["answer"]
    assert ans["engine"]["used"] == "kiro" and "cost_usd" in ans["engine"]


def test_usage_endpoints_never_return_dollars_to_a_non_admin(kiro_app):
    app, _ = kiro_app
    c, h = _client(app, "editor@cox.com")
    d = c.get("/api/v1/copilot/usage/details", headers=h).json()
    assert d["engine"] == "kiro" and d["credits"]["available"] and d["credits"]["used"] == 120 and _dollar_keys(d) == []
    assert _dollar_keys(c.get("/api/v1/copilot/budget", headers=h).json()) == []
    u = c.get("/api/v1/copilot/kiro/usage", headers=h).json()
    assert u["ok"] and u["remaining"] == 880 and _dollar_keys(u) == []
    st = c.get("/api/v1/copilot/kiro/status", headers=h).json()
    assert st["connected"] and "token" not in json.dumps(st).lower()


def test_model_pick_on_passes_the_model_for_the_run(kiro_app, monkeypatch):
    monkeypatch.setenv("SO_KIRO_MODEL_PICK", "1")
    app, calls = kiro_app
    c, h = _client(app, "editor@cox.com")
    assert c.get("/api/v1/copilot/kiro/models", headers=h).json()["enabled"] is True
    assert c.put("/api/v1/copilot/kiro/model", json={"model": "claude-opus-4.6"}, headers=h).json()["selected"] == "claude-opus-4.6"
    assert c.put("/api/v1/copilot/kiro/model", json={"model": "nope"}, headers=h).status_code == 400
    ans = next(e for e in _ask(c, h) if e.get("type") == "answer")["answer"]
    chat = [a for a in calls() if a[:1] == ["chat"] and "/usage" not in a][-1]
    assert chat[chat.index("--model") + 1] == "claude-opus-4.6" and ans["engine"]["model"] == "claude-opus-4.6"


def test_model_endpoints_when_the_picker_is_off(kiro_app):
    app, _ = kiro_app
    c, h = _client(app, "editor@cox.com")
    assert c.get("/api/v1/copilot/kiro/models", headers=h).json()["enabled"] is False
    assert c.put("/api/v1/copilot/kiro/model", json={"model": "auto"}, headers=h).status_code == 409


# ---- 1.31.36: a request too large for one command-line argument is piped to Kiro ----
STDIN_FAKE = r'''#!/usr/bin/env python3
# SYNTHETIC stand-in for kiro-cli (not a capture of the real tool): reports how the request arrived.
import json, sys
a = sys.argv[1:]
piped = sys.stdin.read() if not sys.stdin.isatty() else ""
last = a[-1] if a else ""
print(json.dumps({"args": len(a), "arg_chars": len(last) if not last.startswith("--") and last not in ("chat",) else 0, "stdin_chars": len(piped), "tail": (piped or last)[-12:]}))
'''


def _run_fake(tmp_path, monkeypatch, prompt):
    import json as _json
    import stat as _stat
    monkeypatch.setenv("SO_KIRO_ROOT", str(tmp_path / "kiro"))
    fake = tmp_path / "kiro-cli-stdin"
    fake.write_text(STDIN_FAKE)
    fake.chmod(fake.stat().st_mode | _stat.S_IEXEC)
    monkeypatch.setenv("SO_KIRO_BIN", str(fake))
    evs = list(kiro_cli.stream_chat("big@cox.com", 4242, prompt, lambda: False, timeout=60))
    text = "".join(e.get("delta", "") for e in evs if e.get("type") == "text")
    return _json.loads(text[text.index("{"):text.rindex("}") + 1]), evs


def test_a_small_request_still_travels_as_the_argument(tmp_path, monkeypatch):
    got, _ = _run_fake(tmp_path, monkeypatch, "Summarise this mapping. END-OF-TEXT")
    assert got["stdin_chars"] == 0 and got["arg_chars"] == 35 and got["tail"] == " END-OF-TEXT"


def test_a_large_mapping_document_is_piped_whole_and_not_cut(tmp_path, monkeypatch):
    prompt = "Row of a mapping workbook. " * 12000 + "END-OF-TEXT"            # about 324 KB: far over one argument
    assert len(prompt.encode()) > kiro_cli.MAX_PROMPT
    got, evs = _run_fake(tmp_path, monkeypatch, prompt)
    assert got["arg_chars"] == 0 and got["stdin_chars"] == len(prompt) and got["tail"] == " END-OF-TEXT"
    assert not [e for e in evs if e.get("type") == "error"]


def test_the_limit_is_an_administrator_setting_and_can_be_switched_off(monkeypatch):
    from app.ai import engine
    assert kiro_cli.stdin_max() == 4_000_000                               # 4 MB by default, which is also the ceiling
    monkeypatch.setenv("SO_KIRO_MAX_PROMPT_KB", "9000")
    assert kiro_cli.stdin_max() == 4_000_000
    monkeypatch.setenv("SO_KIRO_MAX_PROMPT_KB", "300")
    assert kiro_cli.stdin_max() == 300_000
    monkeypatch.setenv("SO_KIRO_STDIN", "0")
    assert kiro_cli.stdin_max() == kiro_cli.MAX_PROMPT == engine.KIRO_MAX_BYTES


def test_cleaning_terminal_codes_never_swallows_a_letter():
    from app.daa_bridge import kiro_adapter
    cases = {"\x1b[1mThe table\x1b[0m": "The table", "\x1b[38;5;141m> \x1b[0mThe load": "> The load", "\x1bThe total": "The total", "\x1b[39m\x1bTable T1": "Table T1",
             "\x1b(B\x1b[mTotal": "Total", "\x1b7\x1b[2KDone\x1b8": "Done", "\x1bP1$r0m\x1b\\Next": "Next", "\x1b]8;;https://x\x1b\\Link\x1b]8;;\x1b\\": "Link",
             "A\x1bZ B\x1bM C\x1bD": "AZ BM CD", "TOTAL REVENUE BY TYPE": "TOTAL REVENUE BY TYPE"}
    for raw, want in cases.items():
        assert kiro_cli.clean(raw) == want and kiro_adapter.clean(raw) == want, raw
    out, tail = kiro_adapter.drain("The first part \x1b")              # an escape sequence cut in two by the stream: nothing is lost on either side
    out2, _ = kiro_adapter.drain(tail + "[1mThe second\x1b[0m")
    assert out + out2 == "The first part The second"
