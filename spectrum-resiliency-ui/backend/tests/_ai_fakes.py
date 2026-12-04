"""SYNTHETIC stand-ins for the `claude` and `kiro-cli` binaries (not captures of the real tools) and one app fixture body for the engine tests.
Each fake logs what it was given to <dir>/<name>.log and answers with the next entry of <dir>/replies.json (the last one repeats);
an entry that starts with "!FAIL" makes the fake exit 1 with that text on stderr."""
import json
import os
import stat

PW = "Spectrum!Demo2026"
TOKEN = "sk-ant-oat01-" + "c" * 40

_COMMON = r'''
import json, os, sys
D = os.path.dirname(os.path.abspath(__file__))
def reply():
    try: replies = json.load(open(os.path.join(D, "replies.json")))
    except Exception: replies = ["OK"]
    n_path = os.path.join(D, "calls.n")
    n = int(open(n_path).read() or 0) if os.path.exists(n_path) else 0
    open(n_path, "w").write(str(n + 1))
    r = replies[min(n, len(replies) - 1)]
    if r.startswith("!FAIL"):
        sys.stderr.write(r[5:].strip() + "\n"); sys.exit(1)
    return r
'''

CLAUDE = "#!/usr/bin/env python3\n# SYNTHETIC stand-in for the claude CLI.\n" + _COMMON + r'''
args = sys.argv[1:]
assert os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "").startswith("sk-ant-oat01-")
assert "--tools" in args and args[args.index("--tools") + 1] == "", "no tools"
prompt = sys.stdin.read()
open(os.path.join(D, "claude.log"), "a").write(json.dumps({"args": args, "prompt": prompt}) + "\n")
text = reply()
res = {"type": "result", "subtype": "success", "is_error": False, "result": text, "total_cost_usd": 0.03, "usage": {"input_tokens": 700, "output_tokens": 300}}
if "stream-json" in args:
    half = len(text) // 2
    for part in (text[:half], text[half:]):
        print(json.dumps({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": part}}}))
print(json.dumps(res))
'''

KIRO = "#!/usr/bin/env python3\n# SYNTHETIC stand-in for kiro-cli.\n" + _COMMON + r'''
a = sys.argv[1:]
open(os.path.join(D, "kiro.log"), "a").write(json.dumps(a) + "\n")
if a[:1] == ["whoami"]:
    print(json.dumps({"email": "editor@cox.com"}))
elif "/usage" in a:
    print("120 of 1000 credits covered")
else:
    print(reply())
'''


def install(d):
    """Write both fakes into `d` and point the server at them."""
    for name, src, var in (("claude", CLAUDE, "SO_CLAUDE_BIN"), ("kiro-cli", KIRO, "SO_KIRO_BIN")):
        f = d / name
        f.write_text(src)
        f.chmod(f.stat().st_mode | stat.S_IEXEC)
        os.environ[var] = str(f)


def set_replies(d, *replies):
    (d / "replies.json").write_text(json.dumps([r if isinstance(r, str) else json.dumps(r) for r in replies]))
    for n in ("calls.n", "claude.log", "kiro.log"):
        if (d / n).exists():
            (d / n).unlink()


def claude_calls(d):
    return [json.loads(x) for x in (d / "claude.log").read_text().splitlines()] if (d / "claude.log").exists() else []


def kiro_chats(d):
    rows = [json.loads(x) for x in (d / "kiro.log").read_text().splitlines()] if (d / "kiro.log").exists() else []
    return [r for r in rows if r[:1] == ["chat"]]


def client(app, email):
    from fastapi.testclient import TestClient
    c = TestClient(app)
    h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
    assert c.post("/api/v1/auth/login", json={"email": email, "password": PW}, headers=h).status_code == 200
    h["X-CSRF-Token"] = c.cookies.get("so_csrf")
    return c, h


def dollar_keys(o, path=""):
    out = []
    if isinstance(o, dict):
        for k, v in o.items():
            if isinstance(k, str) and (k.endswith("_usd") or k in ("usd", "estimate_usd")):
                out.append(f"{path}.{k}")
            out += dollar_keys(v, f"{path}.{k}")
    elif isinstance(o, list):
        for i, v in enumerate(o):
            out += dollar_keys(v, f"{path}[{i}]")
    return out


def start(tmp_path_factory, name):
    """A live (non-demo) engine on top of the demo config store: both fakes installed, both engines connected for editor and admin."""
    import pytest
    mp = pytest.MonkeyPatch()
    d = tmp_path_factory.mktemp(name)
    for k, v in (("SO_DEMO", "1"), ("COX_EH_DEMO", "1"), ("SO_COOKIE_SECURE", "0"), ("SO_HOUSEKEEPING", "0"), ("SO_DATA_DIR", str(d / "data")),
                 ("SO_KIRO_ROOT", str(d / "kiro")), ("COX_EH_STATE_DIR", str(d / "state"))):
        mp.setenv(k, v)
    for k in ("SO_INSIGHT_ENGINE", "SO_INSIGHT_ENGINE_LOCK", "SO_KIRO_MODEL", "SO_KIRO_MODEL_PICK"):
        mp.delenv(k, raising=False)
    install(d)
    from fastapi.testclient import TestClient
    from app.copilot import kiro_cli
    from app.platform import secrets, store
    store._PATH = None
    secrets.reset_cache()
    kiro_cli.reset_engine_cache()
    from app.unified import app
    from app.resiliency import warehouse as wh
    from app.routers import claude_agent
    ctx = TestClient(app)
    ctx.__enter__()
    mp.setattr(wh, "is_demo", lambda: False)
    mp.setattr(claude_agent, "is_demo", lambda: False)
    for who in ("editor@cox.com", "admin@cox.com"):
        secrets.put(who, "claude", TOKEN)
        secrets.put(who, kiro_cli.KIND, "connected", account="editor@cox.com", meta={})
    return {"app": app, "dir": d, "mp": mp, "close": lambda: (ctx.__exit__(None, None, None), mp.undo(), setattr(store, "_PATH", None), kiro_cli.reset_engine_cache())}
