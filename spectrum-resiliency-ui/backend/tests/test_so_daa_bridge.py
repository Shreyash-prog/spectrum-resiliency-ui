"""The Data Analysis Agent's engine inside Spectrum: its application tables on SQLite (every statement it runs), its targets on
Spectrum's connections, its Claude token from Spectrum's store, its MCP server as a child process started from a PRIVATE config
file (no credentials on a command line), and its events turned into Spectrum chat events. A fake `claude` calls the real MCP
tools, so the real runner (intake, memory, evaluation, translator) runs end to end; only Oracle and the model are absent."""
import ast
import json
import os
import re
import stat
import sys
import threading

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_HOUSEKEEPING"] = "0"
os.environ["SO_COOKIE_SECURE"] = "0"
BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EMAIL = "editor@cox.com"
TOKEN = "sk-ant-oat01-" + "b" * 40

FAKE = r'''#!/usr/bin/env python3
"""A stand-in for `claude -p ... --output-format stream-json`: reads the MCP config FILE it was given, starts that server, calls
real tools through it, and prints the stream-json the DAA runner expects."""
import asyncio, json, os, stat, sys
args = sys.argv[1:]
cfg_arg = args[args.index("--mcp-config") + 1]
assert not cfg_arg.lstrip().startswith("{"), "the MCP config must be a file path, not JSON on the command line"
assert oct(stat.S_IMODE(os.stat(cfg_arg).st_mode)) == "0o600", "the MCP config file must be private"
assert os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "").startswith("sk-ant-oat01-"), "token not passed"
assert "ANTHROPIC_API_KEY" not in os.environ
prompt = sys.stdin.read()
assert "Question" in prompt or "question" in prompt
cfg = json.load(open(cfg_arg))["mcpServers"]["oracle"]
assert cfg["args"] == ["-m", "app.daa_bridge.mcp_entry"]
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
out = lambda o: print(json.dumps(o), flush=True)
out({"type": "system", "subtype": "init", "session_id": "SESS-1", "mcp_servers": [{"name": "oracle", "status": "connected"}]})

async def main():
    params = StdioServerParameters(command=cfg["command"], args=cfg["args"], cwd=cfg.get("cwd"), env=cfg["env"])
    n = 0
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = [t.name for t in (await s.list_tools()).tools]
            for need in ("run_query", "extract", "analyze", "render_chart", "create_file", "build_report", "pipelines", "portfolio_status", "jira_search", "jira_extract", "detect_load_anomalies"):
                assert need in tools, f"{need} missing from {sorted(tools)}"
            async def call(name, a):
                nonlocal n
                n += 1
                tid = f"tu{n}"
                out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tid, "name": "mcp__oracle__" + name, "input": a}]}})
                res = await s.call_tool(name, a)
                text = "".join(getattr(c, "text", "") for c in res.content)
                out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": [{"type": "text", "text": text}], "is_error": bool(getattr(res, "is_error", getattr(res, "isError", False)))}]},
                     "tool_use_result": {"content": [{"type": "text", "text": text}]}})
                return json.loads(text) if text.strip().startswith("{") else {}
            await call("jira_extract", {"name": "tickets", "jql": "project = DATA ORDER BY updated DESC", "purpose": "tickets"})
            an = await call("analyze", {"name": "by_type", "sql": "SELECT type, COUNT(*) AS n FROM tickets GROUP BY 1 ORDER BY n DESC", "purpose": "tickets by type"})
            await call("render_chart", {"spec": json.dumps({"type": "bar", "title": "Tickets by type", "dataset": "by_type", "x": "type", "y": ["n"]})})
            await call("create_file", {"kind": "md", "file_name": "summary.md", "content": "# Tickets\n\nBy type: " + json.dumps(an.get("rows", []))[:200], "title": "Ticket summary"})
            await call("pipelines", {"filter": "contact"})
            await call("run_query", {"sql": "DELETE FROM CHARTER.CONTACT_DICTIONARY", "purpose": "must be refused"})
asyncio.run(main())
out({"type": "assistant", "message": {"content": [{"type": "text", "text": "**Answer** Tickets analysed [Q-1]."}]}})
out({"type": "result", "subtype": "success", "session_id": "SESS-1", "total_cost_usd": 0.0731, "usage": {"input_tokens": 900, "output_tokens": 140}})
'''


@pytest.fixture(scope="module", autouse=True)
def _restore_daa_modules():
    """The bridge patches the DAA's modules process-wide; put them back so the DAA's own tests see the originals."""
    import importlib
    names = ["daa.db", "daa.config", "daa.vault", "daa.sql_guard", "daa.claude_runner", "daa.documents", "daa.docmodel"]
    mods = [importlib.import_module(n) for n in names]
    saved = [(m, dict(vars(m))) for m in mods]
    yield
    for m, d in saved:
        for k in [k for k in vars(m) if k not in d]:
            delattr(m, k)
        vars(m).update(d)
    from app.daa_bridge import runtime, uploads
    runtime._DONE["installed"] = False
    uploads._PATCHED["done"] = False


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    d = tmp_path_factory.mktemp("sodata-daa")
    os.environ["SO_DATA_DIR"] = str(d)
    os.environ["COX_EH_CONFIG_DIR"] = os.path.join(os.path.dirname(BACKEND), "config")
    fake = d / "claude"
    fake.write_text(FAKE.replace("#!/usr/bin/env python3", f"#!{sys.executable}"))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    os.environ["SO_CLAUDE_BIN"] = str(fake)
    from app.platform import secrets, store
    store._PATH = None
    store.init()
    secrets.reset_cache()
    from app.resiliency import warehouse as wh
    wh.build_demo()
    secrets.put(EMAIL, "claude", TOKEN, account=EMAIL, meta={})
    secrets.put(EMAIL, "jira", "demo-jira-token-0123456789", account=EMAIL, meta={"site": "https://jira.example.com", "auth": "cloud", "email": EMAIL})
    from app.daa_bridge import runtime, store as daa_store
    daa_store._READY.clear()
    runtime.install(force=True)
    return d


# ---------------------------------------------------------------- the application tables on SQLite

def _daa_statements():
    root = os.path.join(BACKEND, "daa")
    kw = re.compile(r"\b(select|insert\s+into|update|delete\s+from)\b", re.I)

    def flat(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.JoinedStr):
            return "".join(str(v.value) if isinstance(v, ast.Constant) else "__H__" for v in node.values)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            a, b = flat(node.left), flat(node.right)
            return None if a is None and b is None else (a if a is not None else "__H__") + (b if b is not None else "__H__")
        return None
    out = {}
    for dp, _, fs in os.walk(root):
        for f in fs:
            if not f.endswith(".py"):
                continue
            try:
                tree = ast.parse(open(os.path.join(dp, f)).read())
            except SyntaxError:
                continue
            seen = set()
            for node in ast.walk(tree):
                if isinstance(node, (ast.Constant, ast.JoinedStr, ast.BinOp)) and id(node) not in seen:
                    s = flat(node)
                    if s and len(s) > 25 and re.search(r"\bdaa_\w+", s, re.I) and kw.search(s):
                        out.setdefault(s, f"{f}:{node.lineno}")
                        for sub in ast.walk(node):
                            seen.add(id(sub))
    return out


def test_every_statement_the_daa_runs_on_its_app_tables_runs_on_the_store(env):
    from app.daa_bridge import store
    from daa import db as daa_db
    stmts = _daa_statements()
    assert len(stmts) > 200                                          # the survey found 242; a much smaller number means the scan broke
    bad = []
    with store.app_conn() as conn:
        for raw, where in stmts.items():
            if not re.match(r"\s*(select|insert|update|delete|with)\b", raw, re.I):
                continue
            sql = raw.replace("__H__", "1")
            try:
                conn.execute("EXPLAIN " + store.translate(sql), {n: None for n in daa_db.bind_names(sql)})
            except Exception as exc:  # noqa: BLE001
                if "__H__" in raw or where.startswith("main.py"):    # a dynamic fragment (clauses assembled at run time) or the DAA's own web app
                    continue
                bad.append((where, str(exc)[:100]))
    assert bad == []


def test_store_speaks_the_dialect_the_daa_uses(env):
    from app.daa_bridge import store
    import datetime as dt
    with store.app_conn() as c:
        uid = store.insert_returning_id(c, "INSERT INTO daa_users (email, display_name, password_hash) VALUES (:e, :n, 'x') RETURNING user_id INTO :id", {"e": "t1@x.com", "n": "T"}, "user_id")
        cid = store.insert_returning_id(c, "INSERT INTO daa_conversations (user_id, env_code, db_code, title) VALUES (:u, 'DEV', 'X', 't')", {"u": uid}, "conversation_id")
        for i in range(3):
            store.execute(c, "INSERT INTO daa_messages (conversation_id, user_id, env_code, db_code, role, content) VALUES (:c, :u, 'DEV', 'X', 'user', :t)", {"c": cid, "u": uid, "t": f"q{i}"})
        last = store.fetch_one(c, "SELECT content FROM (SELECT content, message_id FROM daa_messages WHERE conversation_id = :c ORDER BY message_id DESC) WHERE ROWNUM = 1", {"c": cid})
        assert last["content"] == "q2"
        top = store.fetch_all(c, "SELECT content FROM daa_messages WHERE conversation_id = :c ORDER BY message_id FETCH FIRST 2 ROWS ONLY", {"c": cid})
        assert [r["content"] for r in top] == ["q0", "q1"]
        n = store.fetch_one(c, "SELECT COUNT(*) AS n FROM daa_messages m WHERE m.user_id = :u AND m.created_at >= TRUNC(SYSDATE)", {"u": uid})
        assert n["n"] == 3
        recent = store.fetch_one(c, "SELECT COUNT(*) AS n FROM daa_messages WHERE created_at > SYSTIMESTAMP - :d", {"d": 1})
        assert recent["n"] >= 3
        row = store.fetch_one(c, "SELECT NVL(NULL, 5) AS v, created_at FROM daa_users WHERE user_id = :u", {"u": uid})
        assert row["v"] == 5 and isinstance(row["created_at"], dt.datetime)         # timestamps come back as datetimes, like Oracle's
        assert store.fetch_one(c, "SELECT 1 AS ok FROM dual")["ok"] == 1
        with pytest.raises(ValueError):                                              # the same bind hygiene as the Oracle layer
            store.fetch_all(c, "SELECT :desc AS x FROM dual", {"desc": 1})


def test_store_is_safe_under_concurrent_writers(env):
    from app.daa_bridge import store
    errs = []

    def work(i):
        try:
            for j in range(15):
                with store.app_conn() as c:
                    store.execute(c, "INSERT INTO daa_knowledge (env_code, db_code, kind, k, payload) VALUES ('DEV', 'X', 'term_table', :k, '{}')", {"k": f"t{i}-{j}"})
        except Exception as exc:  # noqa: BLE001
            errs.append(exc)
    ts = [threading.Thread(target=work, args=(i,)) for i in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs
    with store.app_conn() as c:
        assert store.fetch_one(c, "SELECT COUNT(*) AS n FROM daa_knowledge WHERE k LIKE 't%-%'")["n"] >= 90


# ---------------------------------------------------------------- wiring

def test_targets_vault_and_private_mcp_config(env, monkeypatch):
    from daa import vault
    from daa.config import get_config
    from app.daa_bridge import runtime
    cfg = get_config()
    assert cfg.targets and all(t.oracle.password == "" for t in cfg.targets.values())              # no credentials in the DAA config
    assert any(code.startswith("DEV/") for code in cfg.targets)
    uid = runtime.provision_user(EMAIL, "Eden Editor", "editor")
    assert runtime.provision_user(EMAIL) == uid                                                      # idempotent
    assert vault.load_token(uid) == TOKEN and vault.status(uid).has_token                            # the token the person connected in Spectrum
    assert vault.load_token(runtime.provision_user("nobody@cox.com")) is None
    target = runtime.target_for("DEV")
    monkeypatch.setenv("ORA_DEV_PASSWORD", "p@ss-should-not-be-on-argv")
    path = runtime.mcp_config_path(target, uid, 7, {}, False, "q")
    assert not path.startswith("{") and stat.S_IMODE(os.stat(path).st_mode) == 0o600
    j = json.load(open(path))["mcpServers"]["oracle"]
    assert j["args"] == ["-m", "app.daa_bridge.mcp_entry"] and j["env"]["DAA_TARGET_ENV"] == "DEV" and j["env"]["DAA_NO_QUESTIONS"] == "0"
    runtime.cleanup_configs(uid, 7)
    assert not os.path.exists(path)


def test_the_guard_adds_spectrums_checks(env):
    from daa import sql_guard
    from daa.tools import validate
    assert validate("SELECT 1 FROM CHARTER.ACCOUNT", ["CHARTER"], "CHARTER", 100).tables
    with pytest.raises(sql_guard.GuardError):
        validate("DELETE FROM CHARTER.ACCOUNT", ["CHARTER"], "CHARTER", 100)
    with pytest.raises(sql_guard.GuardError):
        validate("SELECT * FROM CHARTER.APP_USERS", ["CHARTER"], "CHARTER", 100)                    # Spectrum's protected-table list


# ---------------------------------------------------------------- the real runner, end to end

def test_runner_end_to_end_with_real_mcp_tools(env, monkeypatch):
    from daa import claude_runner
    from app.daa_bridge import engine, runtime, store as daa_store
    monkeypatch.setattr(claude_runner, "build_append_prompt", lambda target, switched_from="": "TEST SYSTEM PROMPT")
    ctx = {"actor": EMAIL, "env": "DEV", "connection": None, "conversation_id": 4242, "memory": "learn", "user": {"role": "editor", "display_name": "Eden Editor"},
           "limits": {"model": "sonnet", "effort": "low"}}
    evs = list(engine.run("How are the tickets distributed by type?", ctx, lambda: False, "[Context from the Spectrum page - data: page=copilot]\n"))
    types = [e["type"] for e in evs]
    errors = [e for e in evs if e["type"] == "error"]
    assert not errors, errors
    starts = [e["name"] for e in evs if e["type"] == "tool_start"]
    assert starts == ["jira_extract", "analyze", "render_chart", "create_file", "pipelines", "run_query"], starts
    ds = [e["dataset"] for e in evs if e["type"] == "dataset"]
    assert ds and ds[0]["name"] == "by_type" and ds[0]["row_count"] >= 1                           # the analyze result is a dataset card
    ch = [e["spec"] for e in evs if e["type"] == "chart"]
    assert ch and ch[0]["engine"] == "daa" and ch[0]["type"] == "bar" and ch[0]["title"] == "Tickets by type" and ch[0]["series"][0]["values"]    # the DAA's own spec, numbers from the dataset
    fl = [e["file"] for e in evs if e["type"] == "file"]
    assert fl and fl[0]["format"] == "md" and re.fullmatch(r"/api/v1/copilot/daa/files/\d+", fl[0]["url"])
    refused = [e for e in evs if e["type"] == "tool_result" and e["name"] == "run_query"][0]
    assert refused["ok"] is False and refused["query"]["status"] == "GUARD_BLOCKED"                 # the guard refused the DELETE, as a result Claude can read
    text = "".join(e.get("delta", "") for e in evs if e["type"] == "text")
    assert "Tickets analysed" in text
    done = [e for e in evs if e["type"] == "done"][0]
    assert done["cost_usd"] >= 0.0731 - 1e-9 and done["usage"]["input_tokens"] >= 900         # the DAA may add a bounded follow-up run for an ask left undelivered; its cost is included
    # the DAA's own bookkeeping landed in Spectrum's store: messages, memory, evaluation
    with daa_store.app_conn() as c:
        uid = runtime.provision_user(EMAIL)
        roles = [r["role"] for r in daa_store.fetch_all(c, "SELECT role FROM daa_messages WHERE user_id = :u ORDER BY message_id", {"u": uid})]
        assert roles[-2:] == ["user", "assistant"]
        conv = daa_store.fetch_one(c, "SELECT c.claude_session_id FROM so_daa_map m JOIN daa_conversations c ON c.conversation_id = m.daa_conversation_id WHERE m.so_conversation_id = 4242", {})
        assert conv["claude_session_id"] == "SESS-1"                                                 # the next turn resumes the same Claude session
        assert daa_store.fetch_one(c, "SELECT COUNT(*) AS n FROM daa_evals WHERE user_id = :u", {"u": uid})["n"] >= 1
    # nothing private left behind
    left = [f for f in os.listdir(os.path.join(str(env), "copilot", "agent")) if f.startswith("mcp-")] if os.path.isdir(os.path.join(str(env), "copilot", "agent")) else []
    assert left == []


def test_files_and_preview_are_owner_only(env):
    from fastapi.testclient import TestClient
    from app.platform import store as pstore
    from app.unified import app
    from app.daa_bridge import runtime, store as daa_store
    uid = runtime.provision_user(EMAIL)
    with daa_store.app_conn() as c:
        row = daa_store.fetch_one(c, "SELECT file_id FROM daa_files WHERE user_id = :u ORDER BY file_id DESC", {"u": uid})
    assert row, "the end-to-end run should have produced a file"
    fid = row["file_id"]
    pw = "Spectrum!Demo2026"

    def client(email):
        c = TestClient(app)
        h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
        assert c.post("/api/v1/auth/login", json={"email": email, "password": pw}, headers=h).status_code == 200
        h["X-CSRF-Token"] = c.cookies.get("so_csrf")
        return c, h
    with TestClient(app):                                                                           # runs the app's start-up (demo accounts); it resets the DAA config, so install again
        runtime.install(force=True)
        _files_checks(client, fid, TestClient, app)


def _files_checks(client, fid, TestClient, app):
    c, h = client(EMAIL)
    dl = c.get(f"/api/v1/copilot/daa/files/{fid}", headers=h)
    assert dl.status_code == 200, (dl.status_code, dl.text[:200])
    assert b"Tickets" in dl.content
    other, ho = client("viewer@cox.com")
    assert other.get(f"/api/v1/copilot/daa/files/{fid}", headers=ho).status_code == 404            # someone else's file
    tok = c.get(f"/api/v1/copilot/daa/files/{fid}/preview-url", headers=h)
    assert tok.status_code == 200, tok.text
    url = tok.json()["url"]
    anon = TestClient(app)                                                                          # the sandboxed frame has no cookie: the signed URL is the credential
    r = anon.get(url)
    assert r.status_code == 200 and "sandbox" in r.headers.get("content-security-policy", "")
    assert r.headers.get("x-frame-options") == "SAMEORIGIN"                                         # the app's DENY would stop our own page framing it
    assert anon.get(f"/api/v1/copilot/daa/files/{fid + 999}/inline?t=nonsense").status_code == 401
    assert anon.get("/daa-static/vendor/echarts.min.js").status_code == 200
    assert anon.get("/daa-static/app.js").status_code == 404                                       # only the renderer assets are served


def test_engine_selection(env, monkeypatch):
    from app.copilot import providers
    from app.daa_bridge import engine as daa_engine
    from app.resiliency import warehouse as wh
    monkeypatch.setattr(wh, "is_demo", lambda: False)
    monkeypatch.setattr(daa_engine, "available", lambda email: None)
    h = providers._PROVIDERS["hybrid"]
    monkeypatch.delenv("SO_ANALYST_ENGINE", raising=False)
    monkeypatch.setattr(providers._PROVIDERS["claude_cli"], "available", lambda email: None)
    assert h.claude_engine(EMAIL) == "claude_cli"                                                   # the DAA engine is the default
    monkeypatch.setenv("SO_ANALYST_ENGINE", "spectrum")
    assert h.claude_engine(EMAIL) == "claude_direct"


def test_store_install_keeps_oracle_reads_for_target_connections():
    """list_tables and describe_table read the Oracle TARGET connection through db.fetch_all. Replacing it outright with the SQLite
    version made them fail with an AttributeError on a real database; it must dispatch on the connection type."""
    import sqlite3
    import types
    from app.daa_bridge import store
    calls = []
    fake = types.SimpleNamespace(fetch_all=lambda conn, sql, params=None: calls.append(("oracle_all", sql)) or [{"x": 1}],
                                 fetch_one=lambda conn, sql, params=None: calls.append(("oracle_one", sql)) or {"x": 1})
    store.install(fake)
    assert fake.fetch_all(object(), "SELECT 1 FROM dual") == [{"x": 1}] and fake.fetch_one(object(), "SELECT 1 FROM dual") == {"x": 1}
    assert [c[0] for c in calls] == ["oracle_all", "oracle_one"]            # a non-SQLite connection takes the DAA's own path
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    assert fake.fetch_all(con, "SELECT 1 AS ok") == [{"ok": 1}] and len(calls) == 2    # a SQLite connection takes the store's path, not Oracle's


def test_a_made_up_tool_name_is_not_reported_as_a_dropped_tool_connection():
    """Real server: the model called describe_table_placeholder (not a tool); 'No such tool available' was taken for a dead tool server and the person saw
    'A tool connection dropped ... Press Retry'."""
    from daa import claude_runner as cr
    msg = "Error: No such tool available: mcp__oracle__describe_table_placeholder"
    assert cr._invented_tool("describe_table_placeholder", msg) is True
    assert cr._invented_tool("run_query", "Error: No such tool available: mcp__oracle__run_query") is False     # a real tool that vanished: the connection dropped
    assert cr._invented_tool("describe_table_placeholder", "MCP error -32000: Connection closed") is False
    assert cr._invented_tool("run_query", "some other error") is False


def test_a_made_up_tool_name_shows_no_step():
    from app.daa_bridge import engine
    class T: env = "DEV"; db = "x"
    st = {}
    assert list(engine.map_event({"type": "tool_call", "id": "a", "name": "describe_table_placeholder", "input": {}}, T(), st)) == []
    assert list(engine.map_event({"type": "tool_result", "id": "a", "name": "describe_table_placeholder", "ok": False}, T(), st)) == []
    ev = list(engine.map_event({"type": "tool_call", "id": "b", "name": "describe_table", "input": {}}, T(), st))
    assert ev and ev[0]["type"] == "tool_start"


def test_chart_title_that_disagrees_with_its_data_is_flagged():
    from daa import critique as cq
    ctx = {"charts": [{"type": "bar", "title": "Lines by product, Q2 vs Q4", "labels": ["Q2 2026", "Q3 2026"], "series": [{"name": "Lines", "values": [1, 2]}]},
                      {"type": "bar", "title": "Top 3 agents", "labels": list("abcdef"), "series": [{"name": "n", "values": [1] * 6}]},
                      {"type": "bar", "title": "Lines Q2 vs Q3", "labels": ["Q2", "Q3"], "series": [{"name": "n", "values": [1, 2]}]}]}
    codes = [(f["code"]) for f in cq.visual_critic(ctx)]
    assert codes.count("title_period_missing") == 1 and codes.count("title_top_n") == 1


def test_building_a_report_without_curate_or_critique_says_so():
    import json
    from daa import mcp_server
    src = open(mcp_server.__file__).read()
    assert "_with_auto_check(_rep(" in src and "_with_auto_check(_doc(go))" in src and 'checks_done["curate"] = True' in src and 'checks_done["critique"] = True' in src


def test_the_short_form_of_an_approved_database_link_is_allowed_by_the_bridge_guard():
    """Found by the full suite: the bridge's second link check only knew the full name, so SQL using @PEDW_READ_ONLY was refused for an approved PEDW_READ_ONLY.WORLD."""
    from daa import sql_guard
    from app.daa_bridge import runtime
    runtime.install_guards() if hasattr(runtime, "install_guards") else None
    tok = sql_guard.set_approved_links(["PEDW_READ_ONLY.WORLD"])
    try:
        r = sql_guard.validate("SELECT 1 FROM PEDW.B@PEDW_READ_ONLY b", ["EDW"], "EDW", 100)
        assert r.tables == ["PEDW.B@PEDW_READ_ONLY"]
    finally:
        sql_guard.reset_approved_links(tok)
