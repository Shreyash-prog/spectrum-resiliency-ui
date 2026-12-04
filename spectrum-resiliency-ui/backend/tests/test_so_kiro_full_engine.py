"""Kiro on the Data Analysis Agent engine (the default from 1.31.28; SO_KIRO_ENGINE=light keeps the lighter agent).

A SYNTHETIC kiro-cli (a small script, NOT a capture of the real tool) behaves the way the full path needs Kiro to behave: it reads
<cwd>/.kiro/settings/mcp.json, starts THAT tool server over stdio, makes the tool calls a small script file lists, and prints an answer as plain
text. So the REAL tool server (app.daa_bridge.mcp_entry), the real run log, the real adapter, the real runner (intake, plan, translator, critics,
grade, memory, save) and the real provider run end to end. Only the model and Oracle are absent. Nothing here proves how a real Kiro behaves.
"""
import json
import os
import stat
import sys
import time

import pytest

os.environ["SO_DEMO"] = "1"
os.environ["COX_EH_DEMO"] = "1"
os.environ["SO_HOUSEKEEPING"] = "0"
os.environ["SO_COOKIE_SECURE"] = "0"
BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EMAIL = "editor@cox.com"
TOKEN = "sk-ant-oat01-" + "b" * 40

FAKE_KIRO = r'''#!/usr/bin/env python3
# SYNTHETIC stand-in for kiro-cli (not a capture of the real tool): it drives the configured MCP server from a scripted plan, then prints text.
import asyncio, json, os, stat, sys, time
a = sys.argv[1:]
LOG, SCRIPT = "__LOG__", "__SCRIPT__"
if a[:1] == ["whoami"]:
    print(json.dumps({"email": "editor@cox.com"})); sys.exit(0)
if "/usage" in a:
    print("│ KIRO PRO │\n 120 of 1000 credits covered\n resets on 2026-12-01"); sys.exit(0)
plan = json.load(open(SCRIPT)) if os.path.exists(SCRIPT) else {}
prompt = a[-1]
cfg_path = os.path.join(os.getcwd(), ".kiro", "settings", "mcp.json")
has_cfg = os.path.exists(cfg_path)
servers = json.load(open(cfg_path))["mcpServers"] if has_cfg else {}
rec = {"argv": a[:-1], "prompt": prompt, "cwd": os.getcwd(), "servers": sorted(servers), "pid": os.getpid(), "home": os.environ.get("HOME"),
       "env_leak": sorted(k for k in os.environ if k.startswith(("SO_", "DAA_", "ORA_", "ANTHROPIC", "CLAUDE"))),
       "cfg_mode": oct(stat.S_IMODE(os.stat(cfg_path).st_mode)) if has_cfg else None, "kind": "repair" if "REPAIR" in prompt or "repair" in prompt[:400].lower() else "turn"}
open(LOG, "a").write(json.dumps(rec) + "\n")
if "oracle" not in servers:                       # the lighter path (Spectrum's own server) or a text-only call: just answer
    print(plan.get("light_answer") or "Light answer from the evidence.")
    sys.exit(0)
if plan.get("exit"):                              # e.g. 3 = the tool server did not start (--require-mcp-startup)
    sys.stderr.write(plan.get("stderr") or "mcp server failed to start")
    sys.exit(int(plan["exit"]))
trust = next((x.split("=", 1)[1] for x in a if x.startswith("--trust-tools=")), "")
trusted = None if trust == "@oracle" else {t.split("/", 1)[1] for t in trust.split(",") if "/" in t}
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
srv = servers["oracle"]
calls = plan.get("repair_calls", []) if rec["kind"] == "repair" else plan.get("calls", [])

async def main():
    params = StdioServerParameters(command=srv["command"], args=srv["args"], env=srv["env"])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            names = [t.name for t in (await s.list_tools()).tools]
            open(LOG + ".tools", "w").write(json.dumps(names))
            for c in calls:
                if trusted is not None and c["tool"] not in trusted and not c.get("force"):
                    continue                       # an untrusted tool cannot run in a non-interactive session
                if not plan.get("quiet"):
                    print("Working on it. ", end="", flush=True)
                await s.call_tool(c["tool"], c.get("args") or {})
                if c.get("sleep"):
                    time.sleep(float(c["sleep"]))
asyncio.run(main())
if plan.get("sleep"):
    time.sleep(float(plan["sleep"]))
if plan.get("credits"):                            # what Kiro's V2 engine writes as the turn ends (kiro_cli.run_credits reads it)
    d = os.path.join(os.environ["HOME"], ".kiro", "sessions", "cli")
    os.makedirs(d, exist_ok=True)
    ts = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() + 1)) + ".000000000Z"
    json.dump({"session_state": {"conversation_metadata": {"user_turn_metadatas": [{"end_timestamp": ts, "metering_usage": [{"value": plan["credits"]}]}]}}}, open(os.path.join(d, "s1.json"), "w"))
print(plan.get("repair_answer", "Repaired answer.") if rec["kind"] == "repair" else plan.get("answer", "Done."))
'''

SEQUENCE = [
    {"tool": "jira_extract", "args": {"name": "tickets", "jql": "project = DATA ORDER BY updated DESC", "purpose": "tickets"}},
    {"tool": "analyze", "args": {"name": "by_type", "sql": "SELECT type, COUNT(*) AS n FROM tickets GROUP BY 1 ORDER BY n DESC", "purpose": "tickets by type"}},
    {"tool": "render_chart", "args": {"spec": json.dumps({"type": "bar", "title": "Tickets by type", "dataset": "by_type", "x": "type", "y": ["n"]})}},
    {"tool": "create_file", "args": {"kind": "md", "file_name": "summary.md", "content": "# Tickets\n\nBy type.", "title": "Ticket summary"}},
    {"tool": "pipelines", "args": {"filter": "contact"}},
    {"tool": "run_query", "args": {"sql": "DELETE FROM CHARTER.CONTACT_DICTIONARY", "purpose": "must be refused"}},
]
ANSWER = "**Answer** Tickets analysed [Q-1]."
QUESTION = "Build a markdown report on tickets by type"


@pytest.fixture(scope="module", autouse=True)
def _restore_daa_modules():
    """The bridge patches the DAA's modules process-wide; put them back so the DAA's own tests see the originals."""
    import importlib
    names = ["daa.db", "daa.config", "daa.vault", "daa.sql_guard", "daa.claude_runner", "daa.documents", "daa.docmodel", "daa.critique", "daa.playbooks"]
    mods = [importlib.import_module(n) for n in names]
    saved = [(m, dict(vars(m))) for m in mods]
    yield
    for m, d in saved:
        for k in [k for k in vars(m) if k not in d]:
            delattr(m, k)
        vars(m).update(d)
    from app.daa_bridge import kiro_driver, routing, runtime, uploads
    runtime._DONE["installed"] = False
    uploads._PATCHED["done"] = False
    routing._DONE["installed"] = False
    kiro_driver._DONE["installed"] = False


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    d = tmp_path_factory.mktemp("sodata-kiro-full")
    mp = pytest.MonkeyPatch()
    mp.setenv("SO_DATA_DIR", str(d))
    mp.setenv("COX_EH_CONFIG_DIR", os.path.join(os.path.dirname(BACKEND), "config"))
    mp.setenv("SO_KIRO_ROOT", str(d / "kiro"))
    for k in ("SO_KIRO_ENGINE", "SO_KIRO_MODEL", "SO_KIRO_MODEL_PICK", "SO_KIRO_STREAM", "SO_ANALYST_ENGINE", "SO_DAA_LIVE", "SO_KIRO_TOOLS", "SO_DAA_THINKING", "SO_KIRO_CRITIC"):
        mp.delenv(k, raising=False)
    from test_so_daa_bridge import FAKE as FAKE_CLAUDE
    claude = d / "claude"
    claude.write_text(FAKE_CLAUDE.replace("#!/usr/bin/env python3", f"#!{sys.executable}"))
    claude.chmod(claude.stat().st_mode | stat.S_IEXEC)
    mp.setenv("SO_CLAUDE_BIN", str(claude))
    kiro = d / "kiro-cli"
    kiro.write_text(FAKE_KIRO.replace("#!/usr/bin/env python3", f"#!{sys.executable}").replace("__LOG__", str(d / "kiro.log")).replace("__SCRIPT__", str(d / "script.json")))
    kiro.chmod(kiro.stat().st_mode | stat.S_IEXEC)
    mp.setenv("SO_KIRO_BIN", str(kiro))
    from app.platform import secrets, store
    store._PATH = None
    store.init()
    secrets.reset_cache()
    from app.resiliency import warehouse as wh
    wh.build_demo()
    from app.copilot import kiro_cli
    kiro_cli.reset_engine_cache()
    kiro_cli._USAGE_CACHE.clear()
    secrets.put(EMAIL, "claude", TOKEN, account=EMAIL, meta={})
    secrets.put(EMAIL, kiro_cli.KIND, "connected", account=EMAIL, meta={})
    secrets.put(EMAIL, "jira", "demo-jira-token-0123456789", account=EMAIL, meta={"site": "https://jira.example.com", "auth": "cloud", "email": EMAIL})
    from daa import claude_runner
    from app.daa_bridge import kiro_driver, routing, runtime, store as daa_store
    if claude_runner.build_command.__module__ == "daa.claude_runner":       # an earlier module restored the originals: the wrappers go on again, once
        routing._DONE["installed"] = False
        kiro_driver._DONE["installed"] = False
    daa_store._READY.clear()
    runtime.install(force=True)
    mp.setattr(claude_runner, "build_append_prompt", lambda target, switched_from="": "TEST SYSTEM PROMPT")
    from daa.config import get_config
    get_config().settings.keepalive_sec = 1                                  # Stop is polled at this pace; the default (15 s) only makes the test slow

    def script(**kw):
        (d / "script.json").write_text(json.dumps(kw))

    def log():
        p = d / "kiro.log"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    def chats():
        return [r for r in log() if r["argv"][:1] == ["chat"] and "oracle" in r["servers"]]

    def clear():
        (d / "kiro.log").unlink(missing_ok=True)
    yield {"dir": d, "script": script, "log": log, "chats": chats, "clear": clear, "mp": mp}
    mp.undo()


def _ctx(cid, **kw):
    return {"actor": EMAIL, "env": "DEV", "connection": None, "conversation_id": cid, "memory": "use", "user": {"role": "editor", "display_name": "Eden Editor"},
            "limits": {}, "recent_turns": [], "attachments": [], **kw}


def _run(env, cid, question=QUESTION, cancelled=lambda: False, **kw):
    from app.daa_bridge import engine, kiro_driver
    drv = kiro_driver.new(EMAIL)
    evs = list(engine.run(question, _ctx(cid, **kw), cancelled, "[Context from the Spectrum page - data: page=copilot]\n", driver=drv))
    return evs, drv


def _shape(evs):
    """What the page builds its steps, cards and evidence trail from, without ids and timings."""
    out = []
    for e in evs:
        t = e["type"]
        if t == "tool_start":
            out.append(("tool_start", e["name"]))
        elif t == "tool_result":
            q = e.get("query") or {}
            out.append(("tool_result", e["name"], e["ok"], q.get("status"), bool(q.get("sql"))))
        elif t == "dataset":
            out.append(("dataset", e["dataset"]["name"], e["dataset"]["row_count"], tuple(c if isinstance(c, str) else c.get("name") for c in e["dataset"]["columns"])))
        elif t == "chart":
            out.append(("chart", e["spec"]["engine"], e["spec"]["type"], e["spec"]["title"], len(e["spec"]["series"][0]["values"])))
        elif t == "file":
            out.append(("file", e["file"]["format"], e["file"]["title"], e["file"]["origin"], e["file"]["url"].rsplit("/", 1)[0]))
    return out


# ---------------------------------------------------------------- the same events as a Claude run

def test_a_kiro_run_yields_the_same_events_as_a_claude_run_for_the_same_tool_sequence(env):
    from app.daa_bridge import engine
    claude = list(engine.run(QUESTION, _ctx(7001, memory="off"), lambda: False, "[Context from the Spectrum page - data: page=copilot]\n"))
    env["clear"]()
    env["script"](calls=SEQUENCE, answer=ANSWER)
    kiro, drv = _run(env, 7002, memory="off")
    assert not [e for e in kiro if e["type"] == "error"], [e for e in kiro if e["type"] == "error"]
    a, b = _shape(claude), _shape(kiro)
    first = lambda s: s[:s.index(("tool_result", "run_query", False, "GUARD_BLOCKED", True)) + 1]     # the first process of each run (a later bounded follow-up may add calls)
    assert first(a) == first(b), (first(a), first(b))
    kinds = {x[0] for x in first(b)}
    assert kinds == {"tool_start", "tool_result", "dataset", "chart", "file"}
    assert [x[1] for x in first(b) if x[0] == "tool_start"] == [c["tool"] for c in SEQUENCE]
    text = "".join(e.get("delta", "") for e in kiro if e["type"] == "text")
    assert "Tickets analysed" in text
    done = [e for e in kiro if e["type"] == "done"][0]
    assert done["cost_usd"] == 0 and done["ended"] == "ok"                       # no dollars on Kiro
    assert not any("Claude" in str(e.get("text") or "") for e in kiro if e["type"] in ("status", "error"))
    assert any(e.get("text") == "Starting Kiro" for e in kiro if e["type"] == "status")


def test_the_kiro_command_line_folder_and_private_files(env):
    env["clear"]()
    env["script"](calls=SEQUENCE[:2], answer=ANSWER)
    evs, drv = _run(env, 7003, memory="off")
    rec = env["chats"]()[0]
    argv = rec["argv"]
    assert argv[:4] == ["chat", "--no-interactive", "--trust-workspace", "--require-mcp-startup"] and argv[4].startswith("--trust-tools=@oracle")
    assert "--resume" not in argv                                                 # the first turn of this conversation
    assert rec["cfg_mode"] == "0o600" and rec["servers"] == ["oracle"]
    assert rec["env_leak"] == [], rec["env_leak"]                               # Kiro's own process gets no Spectrum, database, Claude or Anthropic variable
    assert rec["home"].startswith(str(env["dir"] / "kiro" / "users")) and rec["cwd"].startswith(str(env["dir"] / "kiro" / "users"))
    assert rec["prompt"].startswith("[Your instructions for this whole conversation.") and "TEST SYSTEM PROMPT" in rec["prompt"] and QUESTION in rec["prompt"]
    assert "mcp__oracle__" not in rec["prompt"]
    # nothing private is left: the tool config (it holds the tool server's environment), the run log, the job and status files
    left = [os.path.join(dp, f) for dp, _, fs in os.walk(rec["cwd"]) for f in fs if f != ".started"]
    assert left == [], left
    assert os.path.exists(os.path.join(rec["cwd"], ".started"))
    # the next message of the same conversation resumes the same Kiro chat, in the same folder
    env["script"](calls=[], answer="Second answer about the tickets by type.")
    _run(env, 7003, question="And which type has the most tickets?", memory="off")
    again = env["chats"]()[-1]
    assert again["cwd"] == rec["cwd"] and "--resume" in again["argv"]


def test_a_fresh_session_gets_a_fresh_folder_and_the_old_one_goes_only_after_it_answered(env):
    from app.daa_bridge import kiro_driver
    a = kiro_driver.session_dir(EMAIL, 77, "aaaaaaaa-1111")
    b = kiro_driver.session_dir(EMAIL, 77, "bbbbbbbb-2222")
    other = kiro_driver.session_dir(EMAIL, 778, "cccccccc-3333")
    assert a != b and a.parent == b.parent and a.name.startswith("d77-")
    kiro_driver.cleanup({"folder": str(b), "last": {"code": "kiro_tools_down"}, "cleanup": [], "status": []})
    assert a.is_dir()                                                             # the new session did not answer: the earlier chat is kept
    kiro_driver.cleanup({"folder": str(b), "last": {"code": "ok"}, "cleanup": [], "status": []})
    assert not a.exists() and b.is_dir() and other.is_dir()                      # only this conversation's earlier folders go


def test_with_so_kiro_stream_json_the_text_comes_from_the_stream_and_tool_facts_still_from_the_run_log(env):
    env["clear"]()
    env["mp"].setenv("SO_KIRO_STREAM", "json")
    try:
        env["script"](calls=SEQUENCE[:2], quiet=True, answer=json.dumps({"params": {"update": {"sessionUpdate": "agent_message_chunk", "content": {"text": "Counted from the stream."}}}})
                      + "\n" + json.dumps({"params": {"update": {"sessionUpdate": "tool_call", "toolCallId": "x1", "title": "analyze"}}}))
        evs, _ = _run(env, 7004, memory="off", thinking="off")
    finally:
        env["mp"].delenv("SO_KIRO_STREAM")
    argv = env["chats"]()[0]["argv"]
    assert argv[argv.index("--output-format") + 1] == "stream-json"
    assert [e["name"] for e in evs if e["type"] == "tool_start"][:2] == ["jira_extract", "analyze"]     # from the tool server, not from the stream's tool_call
    text = "".join(e.get("delta", "") for e in evs if e["type"] == "text")
    assert "Counted from the stream." in text and "sessionUpdate" not in text


def test_the_tool_server_env_is_the_one_the_claude_path_writes(env):
    from app.daa_bridge import runtime
    target = runtime.target_for("DEV")
    uid = runtime.provision_user(EMAIL)
    path = runtime.mcp_config_path(target, uid, 1, {"max_turns": 5}, False, "q")
    try:
        cfg = json.load(open(path))["mcpServers"]["oracle"]
    finally:
        runtime.cleanup_configs(uid, 1)
    assert cfg["env"] == runtime.mcp_server_env(target, uid, 1, {"max_turns": 5}, False, "q")
    assert cfg["args"] == ["-m", "app.daa_bridge.mcp_entry"] and not any(k.startswith(("DAA_EVENTS", "DAA_HARD", "DAA_DENY")) for k in cfg["env"])


# ---------------------------------------------------------------- memory: Learn writes, Off does not

def _knowledge():
    from app.daa_bridge import store as daa_store
    with daa_store.app_conn() as c:
        return daa_store.fetch_one(c, "SELECT COUNT(*) AS n FROM daa_knowledge", {})["n"]


def _work():
    """Tool calls that really run here (Jira demo data and DuckDB over the dataset). Oracle is not reachable in this sandbox, so no SELECT against
    the warehouse can succeed; the tool server's per-query learning (knowledge.learn_from_query) is therefore not exercised by these tests."""
    return [SEQUENCE[0], SEQUENCE[1]]


def _count(table):
    from app.daa_bridge import store as daa_store
    with daa_store.app_conn() as c:
        return daa_store.fetch_one(c, f"SELECT COUNT(*) AS n FROM {table}", {})["n"]


def test_memory_learn_records_what_was_learned_and_memory_off_records_nothing(env):
    """The run's Memory mode reaches the tool server (the plan in its environment) and the runner's after-run learning, exactly as on Claude."""
    rule = {"tool": "remember", "args": {"key": "ticket date column", "value": "use the created date for ticket trends", "scope": "target"}}
    q = "From now on use the created date for ticket trends. How are the tickets distributed by type?"
    env["script"](calls=[rule] + _work(), answer="Tickets were counted by type from the dataset.")
    before = (_count("daa_decisions"), _count("daa_memory_terms"))
    off, _ = _run(env, 7010, question=q, memory="off")
    res = [e for e in off if e["type"] == "tool_result" and e["name"] == "remember"]
    assert res, [e for e in off if e["type"] == "tool_result"]
    assert (_count("daa_decisions"), _count("daa_memory_terms")) == before      # Off: nothing is written by the tool server or after the run
    assert not any(e["type"] == "error" for e in off)
    learn, _ = _run(env, 7011, question=q, memory="learn")
    assert not any(e["type"] == "error" for e in learn)
    after = (_count("daa_decisions"), _count("daa_memory_terms"))
    assert after[0] > before[0] and after[1] > before[1], (before, after)     # Learn: the decision is stored (tool server) and the chat is indexed for recall (after the run)


# ---------------------------------------------------------------- critics, findings, one repair

def test_the_critics_run_and_their_findings_are_shown(env):
    env["script"](calls=[*_work()], answer="The contact dictionary holds 987,654,321 rows, which is 73.25% more than last week [Q-1].")
    evs, _ = _run(env, 7020, question="How many rows does the contact dictionary hold?", thinking="check")
    assert any(e["type"] == "status" and str(e.get("text", "")).startswith("Checked the answer: grade") for e in evs), [e for e in evs if e["type"] == "status"]
    found = [e for e in evs if e["type"] == "findings"]
    assert found and found[0]["engine"] == "daa" and found[0]["items"], found
    assert len([r for r in env["chats"]() if r["kind"] == "repair"]) == 0     # Check reports; only Deep repairs


def test_thinking_off_runs_no_critics(env):
    env["script"](calls=[*_work()], answer="The contact dictionary holds 987,654,321 rows [Q-1].")
    evs, _ = _run(env, 7021, question="How many rows does the contact dictionary hold?", thinking="off")
    assert not [e for e in evs if e["type"] == "findings"]


def test_deep_runs_at_most_one_repair_turn_in_the_same_kiro_chat(env):
    from daa import critique
    RUN_DET, REPAIR = critique.run_deterministic, critique.repair_prompt
    env["clear"]()
    env["mp"].setenv("SO_KIRO_CRITIC", "0")                                      # the model critic is covered below; here only the repair is counted
    env["mp"].setattr(critique, "run_deterministic", lambda ctx, pool: [{"critic": "number", "severity": "block", "code": "number_untraceable", "text": "987,654,321 is in no result of this run",
                                                                         "ask": None, "sql_index": None, "fixed": False}] if "987,654,321" in ctx["answer"] else [])
    env["mp"].setattr(critique, "repair_prompt", lambda findings: "REPAIR: correct the figures the checks could not trace.")
    try:
        env["script"](calls=[*_work()], answer="The contact dictionary holds 987,654,321 rows [Q-1]. " + "It is the table every contact lookup reads. " * 3,
                      repair_calls=[*_work()], repair_answer="The contact dictionary row count was measured again and is reported from the query result [Q-1]. " + "It is the table every contact lookup reads. " * 3)
        evs, _ = _run(env, 7022, question="How many rows does the contact dictionary hold?", thinking="deep")
    finally:
        import importlib
        env["mp"].setattr(critique, "run_deterministic", RUN_DET)
        env["mp"].setattr(critique, "repair_prompt", REPAIR)
    repairs = [r for r in env["chats"]() if r["kind"] == "repair"]
    assert len(repairs) == 1, [r["kind"] for r in env["chats"]()]
    first = env["chats"]()[0]
    assert repairs[0]["cwd"] == first["cwd"] and "--resume" in repairs[0]["argv"]            # the same Kiro chat
    rep = [e for e in evs if e["type"] == "replace_text"]
    assert rep and "measured again" in rep[0]["text"]
    fin = [e for e in evs if e["type"] == "findings"]
    assert not fin or fin[0].get("repaired")


def test_the_model_critic_on_kiro_is_a_text_only_call_outside_the_conversation_chat(env):
    from app.daa_bridge import kiro_driver
    env["clear"]()
    env["mp"].delenv("SO_KIRO_CRITIC", raising=False)
    env["script"](light_answer='{"score": 0.9, "findings": []}')
    kiro_driver.kiro_critic(kiro_driver.new(EMAIL), "QUESTION: q\nANSWER: a", 1, timeout_sec=30)
    rec = env["log"]()[-1]
    assert rec["argv"] == ["chat", "--no-interactive", "--trust-tools="] and rec["servers"] == [] and rec["cwd"].endswith("/work/critic")
    env["mp"].setenv("SO_KIRO_CRITIC", "0")
    env["clear"]()
    assert kiro_driver.kiro_critic(kiro_driver.new(EMAIL), "x", 1) is None and env["log"]() == []


# ---------------------------------------------------------------- tools withheld for the message, the tool-call limit, Stop

def test_a_withheld_tool_is_not_trusted_and_a_call_to_it_is_refused_by_the_tool_server(env):
    from app.copilot import intent_router
    env["clear"]()
    q = "Why did the contact dictionary load drop this week?"
    route = intent_router.classify(q, has_history=False, has_report=False, has_attachment=False, engine="daa")
    denied = intent_router.denied_tools(route, "daa")
    assert "build_document" in denied
    env["script"](calls=[{"tool": "build_document", "args": {"report_id": 1}, "force": True}, {"tool": "build_document", "args": {"report_id": 1}}, *_work()],
                  answer="The load was measured.")
    evs, drv = _run(env, 7030, question=q)
    trust = next(x for x in env["chats"]()[0]["argv"] if x.startswith("--trust-tools=")).split("=", 1)[1].split(",")
    assert trust and all(t.startswith("@oracle/") for t in trust)
    assert not {f"@oracle/{t}" for t in denied} & set(trust) and "@oracle/run_query" in trust and "@oracle/analyze" in trust
    res = [e for e in evs if e["type"] == "tool_result"]
    assert [(e["name"], e["ok"]) for e in res] == [("build_document", False), ("jira_extract", True), ("analyze", True)]          # the forced call reached the server and was refused there; the untrusted one never ran
    assert "not available for this message" in res[0]["error"]
    assert not [e for e in evs if e["type"] == "file"]


def test_the_tool_call_limit_stops_a_runaway_script(env):
    env["clear"]()
    env["script"](calls=[{"tool": "list_datasets", "args": {}}] * 25, answer="never printed")
    t0 = time.time()
    evs, drv = _run(env, 7040, question="How many rows does the contact dictionary hold?", limits={"max_turns": 3}, thinking="off")
    res = [e for e in evs if e["type"] == "tool_result"]
    assert [e["ok"] for e in res] == [True, True, True, False], res             # three ran, the fourth was refused and shown once
    assert "limit reached" in res[3]["error"].lower()
    assert any(e["type"] == "status" and "limit of 3 tool calls" in str(e.get("text")) for e in evs), [e.get("text") for e in evs if e["type"] == "status"]
    assert "never printed" not in "".join(e.get("delta", "") for e in evs if e["type"] == "text")       # Kiro was stopped; it did not run the other 21 calls
    assert time.time() - t0 < 60


def test_stop_kills_kiro_and_the_tool_server(env):
    env["clear"]()
    env["script"](calls=[{"tool": "list_datasets", "args": {}, "sleep": 60}], answer="never printed")
    seen = {"n": 0}

    def cancelled():
        return seen["n"] >= 1
    from app.daa_bridge import engine, kiro_driver
    drv = kiro_driver.new(EMAIL)
    t0 = time.time()
    evs = []
    for e in engine.run("How many rows does the contact dictionary hold?", _ctx(7050, thinking="off"), cancelled, "", driver=drv):
        evs.append(e)
        if e["type"] == "tool_start":
            seen["n"] += 1
    assert time.time() - t0 < 40
    assert evs[-1]["type"] == "cancelled"
    pid = env["chats"]()[-1]["pid"]
    time.sleep(0.5)
    with pytest.raises(OSError):
        os.kill(pid, 0)                                                           # the Kiro process is gone
    assert not os.path.exists(os.path.join(env["chats"]()[-1]["cwd"], ".kiro", "settings", "mcp.json"))


# ---------------------------------------------------------------- the provider: default path, usage row, credits, the light switch, the fallback

def _provider_run(env, cid, monkeypatch, question=QUESTION, **kw):
    from app.copilot import kiro_cli, providers
    kiro_cli._USAGE_CACHE.clear()
    ctx = _ctx(cid, pick={"mode": "deep", "asked": "deep", "model": "sonnet", "auto_reason": ""}, depth="summary", attachment_text="", **kw)
    return list(providers._PROVIDERS["kiro"]._kiro_full(question, ctx, lambda: False, {"engine": "claude", "reason": "test", "skip_local": True}))


def _usage_rows(cid):
    from app.platform import store
    return store.rows("SELECT engine, route, memory, cost_usd FROM so_llm_usage WHERE conversation_id = ? ORDER BY at", (cid,))


def test_the_provider_records_a_usage_row_with_credits_and_no_dollars(env, monkeypatch):
    env["clear"]()
    env["script"](calls=SEQUENCE[:3], answer=ANSWER, credits=2.5)
    evs = _provider_run(env, 7060, monkeypatch, memory="learn")
    assert not [e for e in evs if e["type"] == "stopped"], [e for e in evs if e["type"] == "stopped"]
    eng = [e for e in evs if e["type"] == "answer"][0]["answer"]["engine"]
    assert eng["used"] == "kiro" and eng["path"] == "full" and eng["cost_usd"] == 0.0 and eng["memory"] == "learn"
    assert eng["credits"]["used_run"] == 2.5 and eng["credits"]["limit"] == 1000
    rows = _usage_rows(7060)
    assert [(r["engine"], r["route"], r["memory"], r["cost_usd"]) for r in rows] == [("kiro", "kiro:deep", "learn", 0.0)]
    assert any(e["type"] == "dataset" for e in evs) and any(e["type"] == "chart" for e in evs)
    assert any(e["type"] == "status" and "Data Analysis Agent (Kiro" in e["text"] for e in evs)


def test_credits_that_kiro_did_not_report_are_not_shown_as_zero(env, monkeypatch):
    for f in (env["dir"] / "kiro").rglob("s1.json"):
        f.unlink()
    env["script"](calls=[], answer="A short answer about the tickets.")
    monkeypatch.setattr(time, "sleep", lambda s: None)
    evs = _provider_run(env, 7061, monkeypatch, memory="use")
    eng = [e for e in evs if e["type"] == "answer"][0]["answer"]["engine"]
    assert "used_run" not in (eng["credits"] or {})                              # the page says "not reported"; a number we do not know is never 0
    assert _usage_rows(7061)[0]["route"] == "kiro:deep"


def test_a_failed_run_is_recorded_and_said_once_in_kiro_words(env, monkeypatch):
    env["clear"]()
    env["script"](exit=1, stderr="something unexpected happened inside the model service")
    evs = _provider_run(env, 7062, monkeypatch)
    stops = [e for e in evs if e["type"] == "stopped"]
    assert len(stops) == 1 and stops[0]["who"] == "Kiro" and "Claude" not in stops[0]["text"] and "exit 1" in stops[0]["text"]
    assert not [e for e in evs if e.get("code") == "kiro_full_fallback"]         # a failure that is not a start failure is not retried on the other path
    assert [r["route"] for r in _usage_rows(7062)] == ["kiro:deep(error)"]


def test_when_the_tool_server_does_not_start_the_lighter_path_answers_with_a_notice(env, monkeypatch):
    from app.copilot import providers
    env["clear"]()
    env["script"](exit=3, stderr="mcp server oracle failed to start", light_answer="The lighter agent answered from the evidence.")
    monkeypatch.setenv("SO_KIRO_TOOLS", "0")                                     # the lighter path in its text form: enough to show which path answered
    monkeypatch.setenv("SO_KIRO_REUSE", "0")
    evs = _provider_run(env, 7063, monkeypatch)
    note = [e for e in evs if e.get("code") == "kiro_full_fallback"]
    assert len(note) == 1 and note[0]["level"] == "warn" and "lighter Kiro agent" in note[0]["text"] and "could not start" in note[0]["text"]
    assert not [e for e in evs if e["type"] == "stopped"]                         # the start failure itself is not shown as a failed answer
    text = "".join(e.get("delta", "") for e in evs if e["type"] == "text")
    assert "The lighter agent answered" in text
    eng = [e for e in evs if e["type"] == "answer"][0]["answer"]["engine"]
    assert eng["used"] == "kiro" and "path" not in eng
    assert evs.index(note[0]) < next(i for i, e in enumerate(evs) if e["type"] == "text" and "lighter agent answered" in e.get("delta", ""))


def test_an_old_kiro_cli_that_rejects_an_option_falls_back_too(env, monkeypatch):
    env["script"](exit=2, stderr="error: unexpected argument '--require-mcp-startup' found", light_answer="The lighter agent answered.")
    monkeypatch.setenv("SO_KIRO_TOOLS", "0")
    monkeypatch.setenv("SO_KIRO_REUSE", "0")
    evs = _provider_run(env, 7064, monkeypatch)
    note = [e for e in evs if e.get("code") == "kiro_full_fallback"]
    assert len(note) == 1 and "does not accept an option" in note[0]["text"]


def test_full_is_the_default_and_so_kiro_engine_light_returns_to_the_lighter_path(env, monkeypatch):
    from app.copilot import kiro_cli, providers
    from app.daa_bridge import kiro_driver, runtime
    p = providers._PROVIDERS["kiro"]
    assert kiro_driver.full_reason(EMAIL) is not None                            # DEMO: the engine is off, so the lighter path answers (existing tests run this way)
    monkeypatch.setattr(runtime, "enabled", lambda: True)
    assert kiro_driver.engine_setting() == "full" and kiro_driver.full_reason(EMAIL) is None
    called = []
    monkeypatch.setattr(providers, "route", lambda q, ctx: {"engine": "claude", "reason": "test", "skip_local": True})
    monkeypatch.setattr(p, "available", lambda email: None)
    monkeypatch.setattr(p, "_kiro_full", lambda q, ctx, c, r: iter(called.append("full") or [{"type": "answer", "answer": {}}]))
    monkeypatch.setattr(p, "_kiro", lambda q, ctx, c, r: iter(called.append("light") or [{"type": "answer", "answer": {}}]))
    list(p.answer("Why did the load drop?", _ctx(7070), lambda: False))
    for name, value in (("SO_KIRO_ENGINE", "light"), ("SO_ANALYST_ENGINE", "spectrum"), ("SO_KIRO_TOOLS", "0"), ("SO_DAA_LIVE", "1")):
        monkeypatch.setenv(name, value)
        assert kiro_driver.full_reason(EMAIL) is not None, name
        list(p.answer("Why did the load drop?", _ctx(7070), lambda: False))
        monkeypatch.delenv(name)
    assert called == ["full", "light", "light", "light", "light"]
    monkeypatch.setenv("SO_KIRO_ENGINE", "full")
    assert kiro_driver.full_reason(EMAIL) is None
    assert kiro_cli._engine_path(EMAIL) == {"path": "full", "setting": "full", "reason": None}


def test_capability_flags_tell_the_page_what_the_settings_can_do(env, monkeypatch):
    from app.daa_bridge import kiro_driver, runtime
    monkeypatch.setattr(runtime, "enabled", lambda: True)
    full = kiro_driver.capabilities(EMAIL, "kiro")
    assert full["engine_path"] == "full" and full["memory_learn"] and full["documents"] and full["datasets"] and full["critique"] and full["reason"] is None
    monkeypatch.setenv("SO_KIRO_ENGINE", "light")
    light = kiro_driver.capabilities(EMAIL, "kiro")
    assert light["engine_path"] == "light" and not light["memory_learn"] and not light["documents"] and light["reason"] == "SO_KIRO_ENGINE=light"
    assert kiro_driver.capabilities(EMAIL, "claude", claude_available=True)["memory_learn"] is True
    assert kiro_driver.capabilities(EMAIL, "claude", claude_available=False)["memory_learn"] is False


# ---------------------------------------------------------------- the prompt: one command-line argument, never cut silently

def test_a_prompt_that_fits_goes_in_one_piece_and_the_tool_naming_paragraph_is_kiros():
    from daa import context
    from app.daa_bridge import kiro_driver
    sys_text = kiro_driver.system_text(context.PREAMBLE if hasattr(context, "PREAMBLE") else open(os.path.join(BACKEND, "daa", "context.py")).read())
    assert "mcp__oracle__" not in sys_text and "use each tool by the name the server lists" in sys_text
    fit = kiro_driver.fit_prompt("RULES", "brief\n\n## Question\nWhy?")
    assert fit["instructions"] is None and fit["notes"] == [] and fit["prompt"].endswith("## Question\nWhy?") and "RULES" in fit["prompt"]


def test_instructions_too_long_for_one_argument_are_served_by_a_tool_and_the_person_is_told():
    from app.daa_bridge import kiro_driver
    big = "R" * 150_000
    fit = kiro_driver.fit_prompt(big, "brief\n\n## Question\nWhy did it drop?")
    assert fit["instructions"] == big and len(fit["prompt"].encode()) <= kiro_driver.ARG_BYTES
    assert "read_instructions" in fit["prompt"] and fit["prompt"].endswith("## Question\nWhy did it drop?") and len(fit["notes"]) == 1
    # a brief that is too long as well: the brief gives way with a visible marker, the question is whole
    fit = kiro_driver.fit_prompt(big, "B" * 150_000 + "\n\n## Question\nWhy did it drop?")
    assert len(fit["prompt"].encode()) <= kiro_driver.ARG_BYTES and fit["prompt"].endswith("## Question\nWhy did it drop?")
    assert "the brief above was shortened" in fit["prompt"] and "shortened" in fit["notes"][0] and "sent in full" in fit["notes"][0]
    # only a question that cannot fit by itself is cut, and the note says so
    fit = kiro_driver.fit_prompt("R", "## Question\n" + "Q" * 250_000)
    assert len(fit["prompt"].encode()) <= kiro_driver.ARG_BYTES and "only the first" in fit["notes"][0]


def test_long_instructions_reach_kiro_through_the_tool_end_to_end(env):
    from daa import claude_runner
    env["clear"]()
    env["mp"].setattr(claude_runner, "build_append_prompt", lambda target, switched_from="": "LONG RULE. " * 12_000)
    try:
        env["script"](calls=[{"tool": "read_instructions", "args": {"offset": 0}}, *_work()], answer="Counted.")
        evs, drv = _run(env, 7080, question="How many rows does the contact dictionary hold?", thinking="off")
    finally:
        env["mp"].setattr(claude_runner, "build_append_prompt", lambda target, switched_from="": "TEST SYSTEM PROMPT")
    rec = env["chats"]()[0]
    assert len(rec["prompt"].encode()) <= 100_000 and "LONG RULE" not in rec["prompt"] and "read_instructions" in rec["prompt"]
    assert "read_instructions" in json.load(open(str(env["dir"] / "kiro.log") + ".tools"))
    assert any(e["type"] == "status" and "reads them through a tool" in e["text"] for e in evs)
    assert [e["name"] for e in evs if e["type"] == "tool_start"] == ["jira_extract", "analyze"]            # the instruction read is plumbing, not a step of the analysis
    assert not [e for e in evs if e["type"] == "error"]


# ---------------------------------------------------------------- the tool server's run log is off unless asked for

def test_the_run_log_and_the_limits_exist_only_when_the_run_asks_for_them():
    src = open(os.path.join(BACKEND, "daa", "mcp_server.py")).read()
    assert 'if not _run_log["on"]:\n                return decorate(safe)' in src      # the Claude path registers exactly the wrapper it always had
    assert '"on": bool(os.environ.get("DAA_EVENTS_FILE"))' in src


def test_a_rejected_sign_in_on_a_kiro_run_never_points_at_the_claude_token():
    from app.daa_bridge import kiro_driver
    out = kiro_driver.words("Claude rejected your token (expired or revoked). Paste a new one from `claude setup-token`.")
    assert "claude" not in out.lower() and "Reconnect Kiro" in out
