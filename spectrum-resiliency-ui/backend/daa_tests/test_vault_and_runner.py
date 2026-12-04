"""Token vault (encryption, shape) and the stream-json -> SSE translator, no DB and no claude."""
import json

import pytest
from cryptography.fernet import Fernet

from daa import claude_runner, vault
from daa.claude_runner import _Translator, build_command, mcp_config_json


# ------------------------------------------------------------------ vault --

def test_token_shape():
    assert vault.validate_shape("  sk-ant-oat01-abcdefghijklmnopqrstuvwxyz0123456789  ").startswith("sk-ant-oat01")
    for bad in ("", "hello", "sk-ant-short", "Bearer sk-ant-oat01-abcdefghijklmnopqrstuvwxyz"):
        with pytest.raises(vault.VaultError):
            vault.validate_shape(bad)


def test_encrypt_roundtrip_and_key_binding(cfg):
    f = Fernet(cfg.token_key)
    token = "sk-ant-oat01-abcdefghijklmnopqrstuvwxyz0123456789"
    enc = f.encrypt(token.encode()).decode()
    assert token not in enc
    assert f.decrypt(enc.encode()).decode() == token
    with pytest.raises(Exception):
        Fernet(Fernet.generate_key()).decrypt(enc.encode())      # a different key cannot read it


# ---------------------------------------------------------- command line --

def test_mcp_config_binds_one_target_and_no_secrets(cfg):
    t = cfg.target("UAT", "EDW")
    j = json.loads(mcp_config_json(t, user_id=7, conversation_id=3))
    srv = j["mcpServers"]["oracle"]
    assert srv["type"] == "stdio" and srv["args"] == ["-m", "daa.mcp_server"]
    assert srv["env"]["DAA_TARGET_ENV"] == "UAT" and srv["env"]["DAA_TARGET_DB"] == "EDW"
    assert srv["env"]["DAA_USER_ID"] == "7" and srv["env"]["DAA_CONVERSATION_ID"] == "3"
    env_text = json.dumps(srv["env"])
    assert "ODS" not in env_text and "h:1521" not in env_text         # no other target, no DSN
    assert "password" not in env_text.lower() and "RO" not in srv["env"].values()


def test_build_command_flags(cfg, monkeypatch):
    monkeypatch.setattr(claude_runner, "claude_binary", lambda: "/usr/bin/claude")
    t = cfg.target("UAT", "ODS")
    cmd = build_command("how many rows?", t, 7, 3, "sess-1", resume=False, append_prompt="PROMPT")
    s = " ".join(cmd)
    for flag in ("--output-format stream-json", "--include-partial-messages", "--strict-mcp-config",
                 "--tools  --allowedTools mcp__oracle", "--permission-mode dontAsk", "--permission-prompts none",
                 "--max-turns 200", "--session-id sess-1", "--append-system-prompt PROMPT"):
        assert flag in s, flag
    assert "sk-ant" not in s                                  # token never on the command line
    cmd2 = build_command("more", t, 7, 3, "sess-1", resume=True, append_prompt="P")
    assert "--resume" in cmd2 and "--session-id" not in cmd2


def test_child_env_isolation(cfg, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-should-be-dropped")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy:8080")
    env = claude_runner._child_env("sk-ant-oat01-token", user_id=5)
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "sk-ant-oat01-token"
    assert "ANTHROPIC_API_KEY" not in env
    assert env["HTTPS_PROXY"] == "http://proxy:8080"
    assert env["CLAUDE_CONFIG_DIR"].endswith("/users/u5")


# ------------------------------------------------------------ translator --

def _lines(*objs):
    return [json.dumps(o) for o in objs]


def test_translator_streams_text_tool_calls_and_query_results():
    tr = _Translator()
    run_query_out = json.dumps({"columns": ["N"], "rows": [[42]], "row_count": 1, "truncated": False,
                                "elapsed_ms": 12, "sql": "SELECT COUNT(*) AS n FROM edw_dw.t", "purpose": "count", "status": "OK"})
    lines = _lines(
        {"type": "system", "subtype": "init", "session_id": "S1", "mcp_servers": [{"name": "oracle", "status": "connected"}]},
        {"type": "stream_event", "event": {"type": "message_start"}},
        {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Let me "}}},
        {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "check."}}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Let me check."},
                                                       {"type": "tool_use", "id": "tu1", "name": "mcp__oracle__run_query",
                                                        "input": {"sql": "SELECT COUNT(*) AS n FROM edw_dw.t", "purpose": "count"}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu1",
                                                  "content": [{"type": "text", "text": run_query_out}]}]}},
        {"type": "stream_event", "event": {"type": "message_start"}},
        {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "There are 42 rows."}}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "There are 42 rows."}]}},
        {"type": "result", "subtype": "success", "is_error": False, "result": "There are 42 rows.", "session_id": "S1",
         "total_cost_usd": 0.0123, "usage": {"input_tokens": 100, "output_tokens": 20}},
    )
    events = [e for line in lines for e in tr.feed(line)]
    texts = "".join(e["delta"] for e in events if e["type"] == "text")
    assert texts == "Let me check.\n\nThere are 42 rows."       # no duplication of streamed text; a blank line between the text of two messages
    calls = [e for e in events if e["type"] == "tool_call"]
    assert calls and calls[0]["name"] == "run_query"
    results = [e for e in events if e["type"] == "tool_result"]
    assert results[0]["ok"] and results[0]["query"]["rows"] == [[42]] and results[0]["query"]["status"] == "OK"
    assert tr.tool_calls == 1 and tr.session_id == "S1" and tr.result["total_cost_usd"] == 0.0123


def test_translator_without_partial_messages_emits_full_text():
    tr = _Translator()
    events = list(tr.feed(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Hello"}]}})))
    assert [e for e in events if e["type"] == "text"][0]["delta"] == "Hello"


def test_translator_reports_mcp_failure_and_guard_block():
    tr = _Translator()
    ev = list(tr.feed(json.dumps({"type": "system", "subtype": "init", "session_id": "S",
                                  "mcp_servers": [{"name": "oracle", "status": "failed"}]})))
    assert ev and ev[0]["type"] == "error" and "failed" in ev[0]["text"]
    tr.tool_names["tu9"] = "run_query"
    blocked = json.dumps({"error": "Rejected by SQL guard: Keyword 'DELETE' is not allowed", "status": "GUARD_BLOCKED",
                          "sql": "DELETE FROM x", "purpose": ""})
    ev = list(tr.feed(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu9",
                                                                             "content": blocked, "is_error": True}]}})))
    assert ev[0]["ok"] is False and ev[0]["query"]["status"] == "GUARD_BLOCKED"


def test_translator_reads_mcp_structured_results():
    """Claude Code puts MCP results in tool_use_result; the text block may be a preview."""
    tr = claude_runner._Translator()
    tr.tool_names["c1"] = "render_chart"; tr.tool_names["f1"] = "create_file"; tr.tool_names["q1"] = "run_query"
    chart = {"type": "bar", "title": "T", "labels": ["a"], "series": [{"name": "s", "values": [1]}]}
    ev_chart = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "c1", "content": [{"type": "text", "text": "[result preview truncated]"}]}]},
                "tool_use_result": {"structuredContent": {"result": json.dumps({"ok": True, "chart": chart})}, "content": [{"type": "text", "text": "x"}]}}
    out = list(tr.feed(json.dumps(ev_chart)))
    assert out and out[0]["chart"] == chart and tr.charts == [chart]
    ev_file = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "f1", "content": "preview"}]},
               "tool_use_result": {"content": [{"type": "text", "text": json.dumps({"ok": True, "file": {"file_id": 9, "file_name": "r.pdf", "kind": "pdf", "size_bytes": 10, "download_url": "/api/files/9"}})}]}}
    out = list(tr.feed(json.dumps(ev_file)))
    assert out[0]["file"]["file_id"] == 9 and tr.files[0]["file_id"] == 9
    qtext = json.dumps({"query_id": 5, "columns": ["A"], "rows": [[1]], "row_count": 1, "truncated": False, "elapsed_ms": 2,
                        "sql": "SELECT 1", "purpose": "p", "status": "OK"})
    ev_q = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "q1",
                                                     "content": [{"type": "text", "text": qtext}]}]}}
    out = list(tr.feed(json.dumps(ev_q)))
    assert out[0]["query"]["rows"] == [[1]] and out[0]["ok"] is True


def test_translator_diagram_and_report_events():
    tr = claude_runner._Translator()
    tr.tool_names["d1"] = "erd_diagram"; tr.tool_names["b1"] = "build_report"; tr.tool_names["p1"] = "plan_report"; tr.tool_names["i1"] = "create_image"
    def ev(tid, payload):
        return json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": "preview"}]},
                           "tool_use_result": {"structuredContent": {"result": json.dumps(payload)}}})
    out = list(tr.feed(ev("d1", {"ok": True, "diagram": {"code": "erDiagram\n A ||--o{ B : x", "title": "ERD"}, "mermaid": "..."})))
    assert out[0]["diagram"]["title"] == "ERD" and tr.diagrams[0]["code"].startswith("erDiagram")
    out = list(tr.feed(ev("p1", {"report_id": 3, "title": "R", "sections": [{"id": "s1", "blocks": 0}]})))
    assert out[0]["report_step"]["report_id"] == 3 and "planned" in out[0]["summary"]
    files = [{"file_id": 1, "file_name": "r.pdf", "kind": "pdf", "size_bytes": 5, "download_url": "/api/files/1"}]
    out = list(tr.feed(ev("b1", {"ok": True, "report_id": 3, "title": "R", "files": files, "warnings": ["w1"], "errors": []})))
    assert out[0]["ok"] and out[0]["report"]["warnings"] == ["w1"] and tr.files == files and tr.reports[0]["report_id"] == 3
    out = list(tr.feed(ev("i1", {"ok": True, "file": {"file_id": 2, "file_name": "c.png", "kind": "png", "size_bytes": 5, "download_url": "/api/files/2"}})))
    assert out[0]["file"]["kind"] == "png" and len(tr.files) == 2
    assert "report" in claude_runner._status_for("build_report", {"formats": "pdf"}).lower()
    assert claude_runner._status_for("add_table", {"dataset": "orders", "section": "s2"}) == "Adding a table from orders to section s2"
