"""
Runs a question through Claude Code (`claude -p`) as the asking user, and turns
Claude Code's stream-json output into the SSE events the UI understands.

Per question the backend spawns:

  env:  CLAUDE_CODE_OAUTH_TOKEN=<the user's token>     (their claude.ai seat pays)
        CLAUDE_CONFIG_DIR=<users_dir>/u<id>            (their own sessions, nobody else's)
  cmd:  claude -p "<question>" --output-format stream-json --verbose --include-partial-messages
          --mcp-config '<json for ONE target>' --strict-mcp-config
          --tools "" --allowedTools mcp__oracle
          --permission-mode dontAsk --permission-prompts none
          --append-system-prompt "<analyst instructions + target + schema overview>"
          --max-turns N --model <alias> [--session-id X | --resume X]

Why this is safe:
  * --tools "" removes Bash/file tools; --strict-mcp-config means the only tool server
    is ours, and it is started with credentials for exactly one ENV/DB.
  * dontAsk + permission-prompts none: anything that would prompt is denied.
  * The token is in the environment, not on the command line, so `ps` never shows it.

SSE events yielded (same contract as before):
  status, text, tool_call, tool_result (with .query for run_query), done, error
"""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from typing import Tuple, Any, Dict, Iterator, List, Optional

from .runs import plain_error  # noqa: E402,F401 - one plain sentence for a failed run (also used by the run manager)

from . import db, documents, filegen, queries, vault
from .config import TargetConfig, get_config
from .context import build_append_prompt

log = logging.getLogger("daa.runner")

_slots: Optional[threading.Semaphore] = None
_slots_lock = threading.Lock()

_AUTH_ERROR_HINTS = ("login expired", "not logged in", "authentication", "invalid api key", "oauth",
                     "please run /login", "token", "401", "403")


class RunnerError(RuntimeError):
    """Safe-to-show message."""


# --------------------------------------------------------------------------- #
# Environment / command assembly
# --------------------------------------------------------------------------- #

def claude_binary() -> str:
    s = get_config().settings
    path = shutil.which(s.claude_bin) or (s.claude_bin if os.path.isabs(s.claude_bin) else None)
    if not path or not os.path.exists(path):
        raise RunnerError("Claude Code is not installed on the server (claude binary not found). "
                          "See README: install it for the service user.")
    return path


def user_config_dir(user_id: int) -> str:
    cfg = get_config()
    d = cfg.users_dir / f"u{user_id}"
    (d / "work").mkdir(parents=True, exist_ok=True, mode=0o700)
    try:                                                              # never empty: a clean-up of empty folders must not remove a running process's folder
        (d / "work" / ".keep").touch(exist_ok=True)
    except OSError:
        pass
    os.chmod(d, 0o700)
    return str(d)


def mcp_config_json(target: TargetConfig, user_id: int, conversation_id: Optional[int], budget: Optional[Dict[str, Any]] = None,
                    no_questions: bool = False, question: str = "") -> str:
    """The ONE server Claude may use, bound to ONE target. Credentials never appear here;
    the server process reads them from the secrets cfg using the target name."""
    cfg = get_config()
    env = {
        "DAA_BUDGET": json.dumps(budget or {}),
        "DAA_NO_QUESTIONS": "1" if no_questions else "0",
        "DAA_QUESTION": (question or "")[:400],
        "DAA_TARGET_ENV": target.env,
        "DAA_TARGET_DB": target.db,
        "DAA_USER_ID": str(user_id),
        "DAA_CONVERSATION_ID": str(conversation_id or ""),
        "DAA_HOME": str(cfg.home),
        "DAA_CFG_FILE": str(cfg.cfg_file),
        "DAA_SETTINGS_FILE": os.environ.get("DAA_SETTINGS_FILE", str(cfg.home / "settings.yaml")),
        "PYTHONPATH": str(cfg.home),
    }
    return json.dumps({"mcpServers": {"oracle": {"type": "stdio", "command": sys.executable,
                                                  "args": ["-m", "daa.mcp_server"], "env": env}}})


def _child_env(token: str, user_id: int) -> Dict[str, str]:
    keep = ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY",
            "https_proxy", "http_proxy", "no_proxy", "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE")
    env = {k: v for k, v in os.environ.items() if k in keep}
    env["CLAUDE_CODE_OAUTH_TOKEN"] = token
    env["CLAUDE_CONFIG_DIR"] = user_config_dir(user_id)
    env["DISABLE_AUTOUPDATER"] = "1"
    env["DISABLE_TELEMETRY"] = "1"
    s = get_config().settings
    # one MCP call may legitimately take minutes (an extract, a report build, ask_user waiting for the user);
    # a shorter Claude Code default would turn those into "request timed out" results mid-run
    longest = max(1800, int(s.extract_timeout_sec) + 120, int(s.render_timeout_sec) + 120, int(s.clarify_wait_sec) + 120, int(s.profile_time_budget_sec) + int(s.extract_timeout_sec) + 120)
    env["MCP_TOOL_TIMEOUT"] = str(longest * 1000)
    env["MCP_TIMEOUT"] = "60000"
    # The tool server offers ~100 tools. A Claude Code that defers MCP tools (its tool search) cannot load them here (the built-in tools are off), and a call to a deferred
    # tool fails with "No such tool available: mcp__oracle__<name>" although the server has it. Ask for every tool up front; SO_CLAUDE_TOOL_SEARCH=auto restores its default.
    env["ENABLE_TOOL_SEARCH"] = (os.environ.get("SO_CLAUDE_TOOL_SEARCH") or "false").strip()
    # Make sure no other credential can outrank the user's token.
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX"):
        env.pop(k, None)
    return env


def build_command(question: str, target: TargetConfig, user_id: int, conversation_id: int,
                  session_id: str, resume: bool, append_prompt: str, plan: Optional[Dict[str, Any]] = None,
                  no_questions: bool = False, raw_question: str = "") -> List[str]:
    s = get_config().settings
    plan = plan or {}
    cmd = [claude_binary(), "-p", question,
           "--output-format", "stream-json", "--verbose", "--include-partial-messages",
           "--mcp-config", mcp_config_json(target, user_id, conversation_id, plan, no_questions, raw_question), "--strict-mcp-config",
           "--tools", "", "--allowedTools", "mcp__oracle",
           "--permission-mode", "dontAsk", "--permission-prompts", "none",
           "--append-system-prompt", append_prompt,
           "--max-turns", str(plan.get("max_turns") or s.max_turns),
           "--model", plan.get("model") or s.model]
    effort = plan.get("effort") or s.effort
    if effort:
        cmd += ["--effort", effort]
    cmd += (["--resume", session_id] if resume else ["--session-id", session_id])
    return cmd


def _acquire_slot(timeout: float) -> bool:
    global _slots
    with _slots_lock:
        if _slots is None:
            _slots = threading.Semaphore(get_config().settings.max_concurrent_questions)
    return _slots.acquire(timeout=timeout)


def _release_slot() -> None:
    if _slots is not None:
        _slots.release()


# --------------------------------------------------------------------------- #
# stream-json -> SSE events
# --------------------------------------------------------------------------- #

def _tool_short_name(name: str) -> str:
    return name.rsplit("__", 1)[-1] if name.startswith("mcp__") else name


_MCP_DOWN_RX = re.compile(r"no such tool available|connection closed|server (?:is )?(?:not connected|disconnected|crashed|exited)|mcp error -32000|transport closed|(?:tools?|mcp servers?) (?:were |was )?disconnected", re.I)


def _invented_tool(short: str, text: str) -> bool:
    """'No such tool available' for a name the server never had (the model made one up, e.g. describe_table_placeholder) is the model's mistake, not a dropped
    tool connection: no 'tools disconnected' notice and no Retry. Only a tool that IS registered and still reported missing means the connection went away."""
    low = (text or "").lower()
    if "no such tool available" not in low:
        return False
    if re.search(r"connection closed|disconnected|crashed|exited|transport closed|mcp error -32000", low):
        return False
    # The model called the tool by its bare name ("No such tool available: analyze") instead of mcp__oracle__analyze: the server is fine, and the model
    # retries with the right name. (Real run: this raised "A tool connection dropped" and offered Retry on a run that then finished normally.)
    named = re.search(r"no such tool available:?\s*([\w.\-]+)", low)
    if named and not named.group(1).startswith("mcp__"):
        return True
    try:
        from app.copilot import tool_registry
        return bool(short) and short not in tool_registry.tools("daa")
    except Exception:                                                  # noqa: BLE001 - when in doubt keep the old behaviour
        return False


def _tool_result_text(block: Dict[str, Any]) -> str:
    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


class _Translator:
    """Stateful conversion of one run's stream-json lines into SSE event dicts."""

    def __init__(self, user_id: Optional[int] = None, conversation_id: Optional[int] = None) -> None:
        self.user_id = user_id
        self.conversation_id = conversation_id
        self.streamed_text = ""       # text already emitted from deltas for the current message
        self.tool_names: Dict[str, str] = {}     # tool_use_id -> short tool name
        self.tool_calls = 0
        self.result: Optional[Dict[str, Any]] = None
        self.session_id: Optional[str] = None
        self.mcp_failed: Optional[str] = None
        self.charts: List[Dict[str, Any]] = []      # specs rendered during this run (kept with the answer)
        self.files: List[Dict[str, Any]] = []       # files created during this run
        self.diagrams: List[Dict[str, Any]] = []    # mermaid diagrams rendered during this run
        self.visuals: List[Dict[str, Any]] = []     # custom HTML visuals (render_html_visual) shown in the answer
        self.dashboards: List[Dict[str, Any]] = []  # dashboards built this run (build_dashboard)
        self.reports: List[Dict[str, Any]] = []     # reports built during this run (report_id, title, files)
        self.questions: List[Dict[str, Any]] = []   # question sets posted with ask_user (set_id, questions, status)
        self.pending: Dict[str, Dict[str, Any]] = {}  # tool_use_id -> {name, input} without a result yet
        self.plan: Dict[str, Any] = {}                 # v7.5: the plan's limits, for the budget meter
        self.started: Optional[float] = None
        self.last_budget_note: Optional[str] = None
        self.ask_sets: Dict[str, str] = {}          # ask_user tool_use_id -> set_id (from the set file the MCP server wrote)
        self.expect_set: Optional[Dict[str, Any]] = None   # v7.9: an ask_user call whose set file has not been seen yet
        self.edits: Dict[str, List[Any]] = {}       # artifacts changed this run (document / dashboard / visual ids) for the curation audit
        self.curate_calls = 0                       # curate() calls (in-run coverage checks)
        self.continued_once = False                 # a second process (curation continuation) appends to the capture file
        self.continued = False                      # the run had a curation continuation
        self.last_tool = ""                         # v7.1 memory: the tool running when a run stopped
        self.ok_sqls: List[str] = []                # v7.1 memory: SELECTs that worked this run (answer memory)
        from . import harness
        self.trace = harness.Trace()                # v7.2: compact tool-call trace, saved with the answer
        self.rca_checklist: List[str] = []          # source tables etl_rca_pack listed for testing
        self._new_msg = False                       # the next text starts a new assistant message
        self._last_char = ""                        # last character of the text sent so far
        self.tool_text = ""                         # text of non-query tool results (row counts from describe_table, lineage counts), for the number check
        self.sql_log: List[Dict[str, Any]] = []     # v7.2: every run_query / extract with status, rows, truncation (critique)
        self.skill_shapes: Dict[str, Tuple[int, str]] = {}   # v7.6: recipe shape -> (step n, title) for "Skill step n of m" progress
        self.skill_steps = 0
        self.skill_seen: set = set()
        from .usage_meter import UsageMeter
        self.meter = UsageMeter()                   # tokens seen on the stream so far, so a run that never reaches its `result` is still recorded

    def _sep(self, text: str) -> str:
        """A blank line between the text of two assistant messages, so a working note is not glued to the answer ("…KEY.I compared…", "…asked.## heading")."""
        sep = "\n\n" if (self._new_msg and self._last_char and self._last_char != "\n" and not text.startswith("\n")) else ""
        self._new_msg = False
        if text:
            self._last_char = text[-1]
        return sep

    def usage_event(self, reason: str) -> Dict[str, Any]:
        """What the run has used so far, for an exit that never reaches `done` (error, crash) and for the live meter."""
        return {"type": "usage", "usage": self.meter.totals(), "cost_usd": (self.meter.cost_usd or None), "reason": reason, "tool_calls": self.tool_calls, "from_stream": True}

    def feed(self, line: str) -> Iterator[Dict[str, Any]]:
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            return
        self.meter.feed(ev)
        t = ev.get("type")
        if t == "system":
            sub = ev.get("subtype")
            if sub == "init":
                self.session_id = ev.get("session_id") or self.session_id
                for srv in ev.get("mcp_servers") or []:
                    if srv.get("name") == "oracle" and srv.get("status") not in ("connected", "pending"):
                        self.mcp_failed = f"Oracle tool server failed to start (status: {srv.get('status')})"
                if ev.get("mcp_server_errors"):
                    self.mcp_failed = f"Oracle tool server config rejected: {ev['mcp_server_errors']}"
                if self.mcp_failed:
                    yield {"type": "error", "text": self.mcp_failed}
            elif sub == "api_retry":
                yield {"type": "status", "text": f"Claude API retry {ev.get('attempt')} ({ev.get('error')})"}
            elif sub == "permission_denied":
                yield {"type": "status", "text": "A tool call was denied by policy"}
        elif t == "stream_event":
            e = ev.get("event") or {}
            if e.get("type") == "content_block_delta":
                d = e.get("delta") or {}
                if d.get("type") == "text_delta" and d.get("text"):
                    self.streamed_text += d["text"]
                    yield {"type": "text", "delta": self._sep(d["text"]) + d["text"]}
            elif e.get("type") == "message_start":
                self.streamed_text = ""
                self._new_msg = True
        elif t == "assistant":
            msg = ev.get("message") or {}
            if ev.get("parent_tool_use_id"):
                return  # subagent chatter; not expected with our tool set
            full_text = "".join(b.get("text", "") for b in msg.get("content", []) if b.get("type") == "text")
            if full_text:
                if full_text.startswith(self.streamed_text):
                    rest = full_text[len(self.streamed_text):]
                else:
                    rest = full_text if not self.streamed_text else ""
                if rest:
                    yield {"type": "text", "delta": self._sep(rest) + rest}
            self.streamed_text = ""
            self._new_msg = True
            for b in msg.get("content", []):
                if b.get("type") == "tool_use":
                    self.tool_calls += 1
                    short = _tool_short_name(b.get("name", ""))
                    self.last_tool = short
                    self.tool_names[b.get("id", "")] = short
                    self.pending[b.get("id", "")] = {"name": short, "input": b.get("input") or {}}
                    self.trace.call(b.get("id", ""), short, b.get("input") or {})
                    yield {"type": "tool_call", "id": b.get("id"), "name": short, "input": b.get("input") or {}}
                    yield {"type": "status", "text": _status_for(short, b.get("input") or {})}
                    if self.skill_shapes and short in ("run_query", "extract") and (b.get("input") or {}).get("sql"):   # v7.6: step progress
                        from .skills import learn as _learn
                        hit = self.skill_shapes.get(_learn.sql_shape(str((b.get("input") or {}).get("sql") or "")))
                        if hit and hit[0] not in self.skill_seen:
                            self.skill_seen.add(hit[0])
                            yield {"type": "status", "text": f"Skill step {hit[0]} of {self.skill_steps}: {hit[1]} (saved recipe)"}
                    if self.meter.any():                                               # what the run has used so far, so an exit that never reaches `done` can still be recorded
                        yield self.usage_event("live")
                    if self.plan:                                                      # v7.5: the live budget meter
                        yield {"type": "budget", "calls": self.tool_calls, "max_calls": int(self.plan.get("max_turns") or 0),
                               "elapsed_sec": round(time.monotonic() - self.started) if self.started else None, "budget_sec": int(self.plan.get("time_budget_sec") or 0),
                               "usage": self.meter.totals()}
                    if short == "ask_user":
                        qev = self._questions_event(b.get("input") or {})
                        if qev:
                            # v7.9: the MCP server posts the set file within milliseconds; its id and questions (after the
                            # memory engine dropped what is already decided, after the cap) are the truth the panel must
                            # show, or the answers would be posted to a set that does not exist. The run loop polls for
                            # it; the provisional event is the fallback.
                            self.expect_set = {"tid": b.get("id", ""), "event": qev, "since": time.time(), "emitted": False}
                            for ev2 in self.check_expected_set():
                                yield ev2
        elif t == "user":
            msg = ev.get("message") or {}
            content = msg.get("content")
            if not isinstance(content, list):
                return
            for b in content:
                if b.get("type") != "tool_result":
                    continue
                tid = b.get("tool_use_id", "")
                short = self.tool_names.get(tid, "tool")
                pend = self.pending.pop(tid, None) or {}
                text = _tool_result_text(b)
                is_error = bool(b.get("is_error"))
                event: Dict[str, Any] = {"type": "tool_result", "id": tid, "name": short, "ok": not is_error}
                # The structured result lives in tool_use_result (structuredContent / content) for MCP
                # tools; the text block the model saw may be a preview. Try every place, in order.
                parsed = _parse_tool_output(ev.get("tool_use_result"), text)
                if short == "etl_rca_pack" and isinstance(parsed, dict) and parsed.get("ok"):
                    # the source tables a root-cause analysis must test: nearest two levels, readable on this connection (checked after the answer)
                    self.rca_checklist = [str(c["query_as"]) for c in parsed.get("checklist") or [] if isinstance(c, dict) and c.get("query_as") and int(c.get("level") or 1) <= 2][:8]
                if not is_error and short not in ("run_query", "extract") and len(self.tool_text) < 300_000:
                    self.tool_text += "\n" + str(text or "")[:40_000]     # what the other tools returned: the number check reads figures from it
                if isinstance(parsed, dict) and parsed.get("budget_note") and parsed["budget_note"] != self.last_budget_note:
                    self.last_budget_note = parsed["budget_note"]                      # v7.5: the MCP server's budget notes reach the screen
                    yield {"type": "status", "text": "Budget: " + str(parsed["budget_note"])[:200], "warn": True}
                if short in ("update_document", "document_feedback", "update_dashboard", "dashboard_feedback", "update_visual", "replace_dashboard", "set_report_theme", "restyle_block") and isinstance(parsed, dict) and "error" not in parsed:
                    kind = "document" if short in ("update_document", "document_feedback", "set_report_theme", "restyle_block") else "dashboard" if "dashboard" in short else "visual"
                    ident = parsed.get("report_id") or parsed.get("dashboard_id") or parsed.get("visual_id") or (pend.get("input") or {}).get("report_id") or (pend.get("input") or {}).get("dashboard_id") or (pend.get("input") or {}).get("visual_id")
                    if ident is not None:
                        self.edits.setdefault(kind, []).append(ident)
                # a tool server that died mid-run: say so (the engine tells the person and offers a retry)
                if is_error and _MCP_DOWN_RX.search(text or "") and not _invented_tool(short, text or ""):
                    event["mcp_down"] = True
                # Spectrum's Jira tools: their reads are queries too (J- ids), so they are counted and listed with the rest of the evidence
                if short.startswith("jira_") and isinstance(parsed, dict) and parsed.get("query_id") and not parsed.get("error"):
                    event["external_query"] = {k: parsed.get(k) for k in ("query_id", "sql", "columns", "row_count", "total", "shown", "truncated", "elapsed_ms", "env", "source",
                                                                          "tables", "retrieved_at", "purpose", "start_at", "next_start_at")}
                # Spectrum's ETL lineage tools run several guarded repository queries per call: each is evidence with its own Q- id
                if short.startswith("etl_") and isinstance(parsed, dict) and isinstance(parsed.get("queries"), list):
                    event["external_queries"] = [{k: q.get(k) for k in ("query_id", "sql", "columns", "row_count", "truncated", "elapsed_ms", "env", "source", "tables", "retrieved_at", "purpose")}
                                                 for q in parsed["queries"][:60] if isinstance(q, dict) and q.get("query_id") and q.get("sql")]
                if short == "run_query":
                    q = _query_from(self, parsed, text)
                    if q is not None:
                        event["ok"] = q.get("status") == "OK"
                        event["query"] = q
                        if event["ok"] and q.get("sql") and len(self.ok_sqls) < 12:
                            self.ok_sqls.append(str(q["sql"]))
                        self.sql_log.append({"sql": q.get("sql", ""), "status": q.get("status"), "row_count": q.get("row_count"), "truncated": bool(q.get("truncated")), "query_id": q.get("query_id")})
                    else:
                        # no structured result (tool-level error, timeout, truncated relay): still close the card
                        event["ok"] = False
                        event["error"] = text[:300] or "no result returned"
                        inp = pend.get("input") or {}
                        event["query"] = {"sql": inp.get("sql", ""), "purpose": inp.get("purpose", ""), "status": "TOOL_ERROR",
                                          "error": event["error"], "columns": None, "rows": None, "row_count": 0, "truncated": False, "elapsed_ms": 0}
                elif short in ("extract", "analyze", "load_table_part") and isinstance(parsed, dict) and parsed.get("name") and "error" not in parsed:
                    event["dataset"] = {k: parsed.get(k) for k in ("name", "kind", "row_count", "columns", "types", "sample",
                                                                   "purpose", "truncated", "elapsed_ms", "sql", "source", "query_id")}
                    if short == "extract" and parsed.get("sql") and len(self.ok_sqls) < 12:
                        self.ok_sqls.append(str(parsed["sql"]))
                    if short == "extract" and parsed.get("sql"):
                        self.sql_log.append({"sql": parsed["sql"], "status": "OK", "row_count": parsed.get("row_count"), "truncated": bool(parsed.get("truncated")), "query_id": parsed.get("query_id"), "dataset": parsed.get("name")})
                elif short in ("render_chart", "build_visual", "update_visual") and isinstance(parsed, dict) and parsed.get("chart"):
                    self.charts.append(parsed["chart"])
                    event["chart"] = parsed["chart"]
                    for f in parsed.get("files") or []:
                        self.files.append(f)
                    if short != "render_chart":
                        event["summary"] = f"visual {parsed.get('visual_id')} v{parsed.get('version')} drawn (native)"
                        if parsed.get("applied"):
                            event["summary"] += ": " + "; ".join(parsed["applied"])[:160]
                elif short in ("build_visual", "update_visual") and isinstance(parsed, dict) and parsed.get("visual"):
                    for f in parsed.get("files") or []:
                        self.files.append(f)
                    self.visuals.append(parsed["visual"])
                    event["files"] = parsed.get("files") or []
                    event["file"] = (parsed.get("files") or [None])[0]
                    event["visual"] = parsed["visual"]
                    event["summary"] = f"visual {parsed['visual'].get('visual_id')} v{parsed['visual'].get('version')} built ({parsed['visual'].get('route')}" + (f" / {parsed['visual'].get('template')}" if parsed["visual"].get("template") else "") + ")"
                    if parsed.get("warnings"):
                        event["warnings"] = parsed["warnings"][:6]
                elif short == "build_document" and isinstance(parsed, dict) and parsed.get("files"):
                    for f in parsed["files"]:
                        self.files.append(f)
                    rep = {"report_id": parsed.get("document", {}).get("report_id"), "title": parsed.get("document", {}).get("title"), "files": parsed["files"],
                           "warnings": parsed.get("warnings") or [], "errors": parsed.get("errors") or [], "version": parsed.get("document", {}).get("version"), "qa": parsed.get("qa")}
                    self.reports.append(rep)
                    event["files"] = parsed["files"]
                    event["report"] = rep
                    event["ok"] = bool(parsed.get("ok"))
                    event["summary"] = f"document '{rep['title']}' v{rep.get('version')} built: " + ", ".join(f.get("file_name", "") for f in parsed["files"])
                elif short == "build_dashboard" and isinstance(parsed, dict) and parsed.get("dashboard"):
                    for f in parsed.get("files") or []:
                        self.files.append(f)
                    self.dashboards.append(parsed["dashboard"])
                    event["files"] = parsed.get("files") or []
                    event["dashboard"] = parsed["dashboard"]
                    event["summary"] = f"dashboard {parsed['dashboard'].get('title', '')} v{parsed['dashboard'].get('version')} built"
                    if parsed.get("warnings"):
                        event["warnings"] = parsed["warnings"][:6]
                elif short == "render_html_visual" and isinstance(parsed, dict) and parsed.get("visual"):
                    self.files.append(parsed["file"])
                    self.visuals.append(parsed["visual"])
                    event["file"] = parsed["file"]
                    event["visual"] = parsed["visual"]
                elif short in ("create_file", "create_image", "informatica_spec", "image_transform") and isinstance(parsed, dict) and parsed.get("file"):
                    self.files.append(parsed["file"])
                    event["file"] = parsed["file"]
                    if short == "create_file" and parsed.get("written"):
                        event["summary"] = str(parsed["written"])[:200] + (" -- " + str(parsed["warnings"][0])[:160] if parsed.get("warnings") else "")
                        if parsed.get("warnings"):
                            event["warnings"] = [str(w)[:300] for w in parsed["warnings"][:4]]
                    if short == "image_transform":
                        event["summary"] = "; ".join(parsed.get("applied") or []) or "image saved"
                elif short in ("render_diagram", "erd_diagram") and isinstance(parsed, dict) and parsed.get("diagram"):
                    self.diagrams.append(parsed["diagram"])
                    event["diagram"] = parsed["diagram"]
                elif short == "build_report" and isinstance(parsed, dict) and parsed.get("files"):
                    for f in parsed["files"]:
                        self.files.append(f)
                    rep = {"report_id": parsed.get("report_id"), "title": parsed.get("title"), "files": parsed["files"],
                           "warnings": parsed.get("warnings") or [], "errors": parsed.get("errors") or []}
                    self.reports.append(rep)
                    event["files"] = parsed["files"]
                    event["report"] = rep
                    event["ok"] = bool(parsed.get("ok"))
                elif short == "profile_table" and isinstance(parsed, dict) and parsed.get("summary"):
                    event["summary"] = _summarise(short, parsed)
                    event["profile"] = {"table": parsed["summary"].get("table"), "finding_counts": parsed.get("finding_counts"), "datasets": parsed.get("datasets"),
                                        "top": [{"id": f.get("id"), "severity": f.get("severity"), "what": f.get("what")} for f in (parsed.get("findings") or [])[:6]]}
                elif short == "ask_user" and isinstance(parsed, dict) and "error" not in parsed:
                    event["summary"] = _summarise(short, parsed)
                    exp = self.expect_set
                    if exp and exp.get("tid") == tid and not exp.get("emitted"):
                        if parsed.get("set_id"):                      # the tool said which set it posted
                            exp["event"]["set_id"] = parsed["set_id"]
                        for ev2 in self.check_expected_set(force=True):
                            yield ev2
                    sid = self.ask_sets.get(tid) or parsed.get("set_id")
                    for qs in self.questions:
                        if qs.get("set_id") == sid:
                            qs["status"] = "answered" if parsed.get("answered") else ("skipped" if parsed.get("skipped") else "pending")
                            qs["answers"] = parsed.get("answers") or []
                    if sid and parsed.get("answered"):
                        event["questions_answered"] = {"set_id": sid, "answers": parsed.get("answers") or []}
                    elif sid and parsed.get("skipped"):
                        event["questions_skipped"] = {"set_id": sid}
                elif short == "critique" and isinstance(parsed, dict) and "error" not in parsed:
                    event["summary"] = parsed.get("note") or f"{parsed.get('count', 0)} findings"
                    event["critique"] = {"count": parsed.get("count"), "blocking": parsed.get("blocking"), "findings": (parsed.get("findings") or [])[:6]}
                elif short == "curate" and isinstance(parsed, dict) and "error" not in parsed:
                    self.curate_calls += 1
                    event["coverage"] = {k: parsed.get(k) for k in ("coverage", "covered", "total") if k in parsed}
                    event["coverage"]["missing"] = [f"ask {r['ask']}" for r in parsed.get("missing") or []]
                    event["summary"] = f"coverage {parsed.get('covered')}/{parsed.get('total')}" + (": missing " + ", ".join(event["coverage"]["missing"]) if event["coverage"]["missing"] else " -- every ask covered")
                elif short in _REPORT_TOOLS and isinstance(parsed, dict) and "error" not in parsed:
                    event["report_step"] = {k: parsed.get(k) for k in ("report_id", "title", "section", "block_type", "sections") if k in parsed}
                    event["summary"] = _summarise(short, parsed)
                elif isinstance(parsed, dict) and "error" in parsed:
                    event["ok"] = False
                    event["error"] = parsed["error"]
                elif is_error:
                    event["error"] = text[:300]
                else:
                    event["summary"] = _summarise(short, parsed)
                if short == "extract" and isinstance(parsed, dict) and parsed.get("error") and (pend.get("input") or {}).get("sql"):
                    self.sql_log.append({"sql": pend["input"]["sql"], "status": parsed.get("status") or "DB_ERROR", "row_count": 0, "truncated": False, "query_id": parsed.get("query_id")})
                self.trace.result(tid, bool(event.get("ok", True)), str(event.get("summary") or ""), parsed if isinstance(parsed, dict) else None, str(event.get("error") or ""))
                yield event
        elif t == "result":
            self.result = ev
            self.session_id = ev.get("session_id") or self.session_id

    EXPECT_SET_FALLBACK_SEC = 3.0

    def check_expected_set(self, force: bool = False) -> Iterator[Dict[str, Any]]:
        """Emit the questions event for the ask_user call in flight: from the set file once the MCP server has written
        it (its id, its questions, its deadline), or the provisional one after a few seconds / when forced."""
        exp = self.expect_set
        if not exp or exp.get("emitted"):
            return
        from . import clarify
        ev = exp["event"]
        try:
            posted = clarify.posted_since(self.user_id, self.conversation_id, exp["since"])
        except Exception:  # noqa: BLE001
            posted = None
        if posted:
            ev = {"type": "questions", "set_id": posted["set_id"], "source": posted.get("source") or "claude", "questions": posted.get("questions") or [],
                  "wait_sec": int(posted.get("wait_sec") or ev.get("wait_sec") or 0), "status": "pending", "intro": posted.get("intro") or ""}
            if posted.get("wait_until"):
                ev["deadline"] = float(posted["wait_until"])
        elif not force and time.time() - exp["since"] < self.EXPECT_SET_FALLBACK_SEC:
            return
        if "deadline" not in ev and ev.get("wait_sec"):
            ev["deadline"] = exp["since"] + float(ev["wait_sec"])
        exp["emitted"] = True
        self.ask_sets[exp["tid"]] = ev["set_id"]
        self.questions = [q for q in self.questions if q.get("set_id") != exp["event"].get("set_id") or q.get("set_id") == ev["set_id"]]
        if not any(q.get("set_id") == ev["set_id"] for q in self.questions):
            self.questions.append({"set_id": ev["set_id"], "source": ev["source"], "status": "pending", "questions": ev["questions"], "answers": [], "wait_sec": ev["wait_sec"]})
        yield ev

    def _questions_event(self, inp: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The ask_user call as seen in the stream: normalise exactly as the MCP server does, so the panel can be
        shown immediately (the tool result only comes back after the wait)."""
        from . import clarify
        try:
            norm = clarify.normalize(inp.get("questions"))
        except Exception:  # noqa: BLE001
            return None
        qs = norm["questions"][: max(1, int(get_config().settings.clarify_max_questions))]
        if not qs:
            return None
        sid = clarify.set_id_for(qs)
        ws = inp.get("wait_seconds")
        wait = int(get_config().settings.clarify_wait_sec) if ws in (None, -1, "") else max(0, min(int(ws), 900))
        return {"type": "questions", "set_id": sid, "source": "claude", "questions": qs, "wait_sec": wait, "status": "pending"}

    def interrupted(self, reason: str) -> Iterator[Dict[str, Any]]:
        """Synthetic results for tool calls that never got one (the run stopped, or the tool call timed out)."""
        self.trace.interrupted(reason)
        for tid, info in list(self.pending.items()):
            ev: Dict[str, Any] = {"type": "tool_result", "id": tid, "name": info["name"], "ok": False, "interrupted": True, "error": reason}
            if info["name"] == "run_query":
                ev["query"] = {"sql": (info["input"] or {}).get("sql", ""), "purpose": (info["input"] or {}).get("purpose", ""),
                               "status": "INTERRUPTED", "error": reason, "columns": None, "rows": None, "row_count": 0, "truncated": False, "elapsed_ms": 0}
            yield ev
        self.pending.clear()


_REPORT_TOOLS = ("plan_report", "write_section", "add_section", "add_table", "add_chart", "add_diagram", "add_code", "add_kpis",
                 "cite", "get_report", "remove_block", "set_report_theme", "add_image", "restyle_block",
                 "plan_document", "update_document", "get_document", "document_questions", "propose_document", "document_structure_from", "document_feedback")


def _query_from(tr: "_Translator", parsed: Any, text: str) -> Optional[Dict[str, Any]]:
    """Prefer the result file written by the MCP server (complete even when the relayed text
    is truncated); fall back to the relayed JSON."""
    qid = None
    if isinstance(parsed, dict) and str(parsed.get("query_id", "")).isdigit():
        qid = int(parsed["query_id"])
    else:
        m = re.search(r'"query_id":\s*(\d+)', text[:300])
        if m:
            qid = int(m.group(1))
    if qid is not None and tr.user_id is not None and tr.conversation_id is not None:
        data = queries.load_result(tr.user_id, tr.conversation_id, qid)
        if data:
            return queries.as_event(data)
    if isinstance(parsed, dict):
        return {"query_id": parsed.get("query_id"), "sql": parsed.get("sql", ""), "purpose": parsed.get("purpose", ""),
                "status": parsed.get("status", "OK" if "error" not in parsed else "DB_ERROR"),
                "error": parsed.get("error"), "columns": parsed.get("columns"), "rows": parsed.get("rows"),
                "row_count": parsed.get("row_count", 0), "truncated": parsed.get("truncated", False),
                "elapsed_ms": parsed.get("elapsed_ms", 0)}
    return None


def _parse_tool_output(tool_use_result: Any, text: str) -> Any:
    """Best JSON object we can get for a tool result, from the structured field or the text."""
    candidates: List[Any] = []
    tur = tool_use_result
    if isinstance(tur, dict):
        sc = tur.get("structuredContent")
        if isinstance(sc, dict):
            candidates.append(sc.get("result") if isinstance(sc.get("result"), (str, dict)) else sc)
        c = tur.get("content")
        if isinstance(c, list):
            candidates.append("".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text"))
        elif isinstance(c, str):
            candidates.append(c)
        if "result" in tur and isinstance(tur.get("result"), (str, dict)):
            candidates.append(tur["result"])
    elif isinstance(tur, str):
        candidates.append(tur)
    candidates.append(text)
    for cand in candidates:
        if isinstance(cand, dict):
            return cand
        if isinstance(cand, str):
            parsed = _try_json(cand)
            if isinstance(parsed, dict):
                return parsed
    return None


def _try_json(text: str) -> Any:
    text = text.strip()
    if not text or text[0] not in "{[":
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # truncated tool output ends with our "... [truncated..." note
        return None


def _status_for(name: str, args: Dict[str, Any]) -> str:
    if name == "list_tables":
        return f"Listing tables in {args.get('schema', '')}"
    if name == "describe_table":
        return f"Describing {args.get('schema', '')}.{args.get('table', '')}"
    if name == "sample_values":
        return f"Sampling {args.get('table', '')}.{args.get('column', '')}"
    if name == "run_query":
        return args.get("purpose") or "Running query"
    if name == "list_documents":
        return "Checking attached documents"
    if name == "document_outline":
        return f"Reading the structure of document {args.get('doc_id', '')}"
    if name == "read_part":
        return f"Reading part {args.get('part_id', '')} of document {args.get('doc_id', '')}"
    if name == "load_table_part":
        return f"Loading sheet/table {args.get('part_id', '')} of document {args.get('doc_id', '')} as dataset {args.get('name', '')}"
    if name == "document_sql":
        return f"Listing SQL in document {args.get('doc_id', '')}" if not args.get("n") else f"Reading statement {args.get('n')} of document {args.get('doc_id', '')}"
    if name == "view_image":
        return f"Looking at image {args.get('doc_id', '')}"
    if name == "check_objects":
        return "Checking which objects exist in this database"
    if name == "sql_lineage":
        return "Tracing SQL lineage"
    if name == "validate_sql":
        return "Validating SQL (read-only dry run)"
    if name == "recommend_visuals":
        return f"Choosing visuals for {args.get('dataset', '')}"
    if name == "ask_user":
        return "Asking you a question"
    if name == "profile_table":
        return f"Profiling {args.get('table', '')}" + (f" by {args.get('time_column')}" if args.get("time_column") else "") + (f" across {args.get('group_column')}" if args.get("group_column") else "") + " (structure, volume, column health, categories, statistics)"
    if name == "detect_anomalies":
        return f"Detecting trends and anomalies in {args.get('dataset', '')}.{args.get('value_column', '')}"
    if name == "compare_distributions":
        return "Comparing two category distributions"
    if name == "etl_plan":
        return "Assembling the ETL load plan from the documents"
    if name == "etl_step":
        return f"Reading step {args.get('step', '')} of the load plan" + (" and validating its SQL read-only" if args.get("validate", True) else "")
    if name == "informatica_spec":
        return ("Writing the Informatica design specification" if not args.get("step") else f"Writing the Informatica specification for step {args.get('step')}") + (f" ({args.get('save_as')})" if args.get("save_as") else "")
    if name == "read_document":
        return f"Reading document {args.get('doc_id', '')}"
    if name == "search_documents":
        return f"Searching documents for \"{str(args.get('query', ''))[:40]}\""
    if name == "search_schema":
        return f"Searching the catalog for \"{str(args.get('text', ''))[:40]}\""
    if name == "related_tables":
        return f"Looking up tables related to {args.get('table', '')}"
    if name == "search_past_queries":
        return f"Checking query memory for \"{str(args.get('text', ''))[:40]}\""
    if name == "extract":
        return f"Extracting {args.get('name', 'a dataset')}: {args.get('purpose') or ''}".rstrip(": ")
    if name == "analyze":
        return f"Analysing {args.get('name', '')}: {args.get('purpose') or ''}".rstrip(": ")
    if name == "dataset_rows":
        return f"Reading rows of {args.get('name', '')}"
    if name == "list_datasets":
        return "Listing datasets"
    if name == "render_chart":
        return "Drawing a chart"
    if name == "render_diagram":
        return f"Drawing a diagram{(': ' + str(args.get('title'))) if args.get('title') else ''}"
    if name == "erd_diagram":
        return "Building an entity-relationship diagram"
    if name == "create_file":
        return f"Creating {args.get('file_name') or 'a file'}"
    if name == "create_image":
        return f"Saving a {str(args.get('format') or 'png').upper()} image"
    if name == "plan_report":
        return f"Planning the report: {args.get('title') or ''}".rstrip(": ")
    if name == "write_section":
        return f"Writing section {args.get('section') or ''}".rstrip()
    if name == "add_section":
        return f"Adding section {args.get('title') or ''}".rstrip()
    if name == "add_table":
        return f"Adding a table{(' from ' + str(args.get('dataset'))) if args.get('dataset') else ''} to section {args.get('section') or ''}".rstrip()
    if name == "add_chart":
        return f"Adding a chart to section {args.get('section') or ''}".rstrip()
    if name == "add_diagram":
        return f"Adding a diagram to section {args.get('section') or ''}".rstrip()
    if name == "add_code":
        return f"Adding code to section {args.get('section') or ''}".rstrip()
    if name == "add_kpis":
        return f"Adding KPI cards to section {args.get('section') or ''}".rstrip()
    if name == "cite":
        return "Citing queries in the appendix"
    if name == "get_report":
        return "Checking the report outline"
    if name == "remove_block":
        return "Removing a report block"
    if name == "build_report":
        return f"Building the report ({str(args.get('formats') or 'pdf').upper()})"
    if name == "set_report_theme":
        return "Restyling the report"
    if name == "add_image":
        return f"Adding an image to section {args.get('section') or ''}".rstrip()
    if name == "restyle_block":
        return "Restyling a report block"
    if name == "list_charts":
        return "Looking up the charts drawn so far"
    if name == "list_files":
        return "Looking up the files and images in this conversation"
    if name == "file_info":
        return f"Reading back {args.get('file') or 'a file'} to see what it really contains"
    if name == "image_info":
        return f"Analysing image {args.get('source') or ''}".rstrip()
    if name == "image_transform":
        return f"Transforming image {args.get('source') or ''}".rstrip()
    if name == "render_html_visual":
        return f"Building a custom visual{(': ' + str(args.get('title'))) if args.get('title') else ''}"
    if name == "dashboard_questions":
        return "Reading the dashboard request against the data (vision engine)"
    if name == "propose_dashboard":
        return "Drafting the dashboard plan from the answers"
    if name == "plan_dashboard":
        return "Registering the dashboard plan and checking the handoff"
    if name == "update_dashboard":
        return "Applying the dashboard changes"
    if name == "replace_dashboard":
        return "Replanning the dashboard"
    if name == "get_dashboard":
        return "Reading the dashboard outline"
    if name == "list_dashboards":
        return "Listing dashboards"
    if name == "build_dashboard":
        return "Building the dashboard page (frontend engine)"
    if name == "dashboard_brand":
        return "Taking colours / images from the uploads into the dashboard"
    if name == "dashboard_feedback":
        return "Translating the feedback into dashboard changes"
    if name == "document_questions":
        return "Reading the document request against the attachments and the data (vision engine)"
    if name == "document_structure_from":
        return "Extracting the structure of the sample document"
    if name == "propose_document":
        return "Drafting the document plan from the answers"
    if name == "plan_document":
        return "Registering the document plan (sections and briefs)"
    if name == "update_document":
        return "Applying the document changes"
    if name == "get_document":
        return "Reading the document outline"
    if name == "build_document":
        return "Building the document (handoff check, rendering, QA of the files)"
    if name == "visual_plan":
        return "Planning the visual (type, route, encoding)"
    if name == "build_visual":
        return "Building the visual"
    if name == "update_visual":
        return "Applying the visual changes and redrawing"
    if name == "get_visual":
        return "Reading the visual outline"
    if name == "list_visuals":
        return "Listing visuals"
    if name == "document_feedback":
        return "Translating the feedback into document changes"
    if name == "curate":
        return "Curation: checking every ask against what was produced"
    if name == "critique":
        return "Critique: checking the draft -- SQL, figures, contract, charts"
    if name == "save_skill":
        return f"Skills: saving this run as the skill {args.get('name') or ''}".rstrip()
    if name == "list_skills":
        return "Skills: listing your skills"
    if name == "remember":
        return f"Memory: remembering {args.get('key') or 'a decision'}" + (f" for {args.get('scope')}" if args.get("scope") and args.get("scope") != "conversation" else "")
    if name == "forget":
        return f"Memory: forgetting {args.get('key') or 'a decision'}"
    if name == "pin_dataset":
        return f"Memory: {'pinning' if args.get('pinned', True) else 'unpinning'} dataset {args.get('name') or ''}".rstrip()
    if name == "recall_conversations":
        return "Memory: looking through your earlier conversations"
    if name == "correct":
        return f"Memory: noting that {args.get('table') or 'that table'} was the wrong table"
    return name


def _summarise(name: str, parsed: Any) -> str:
    if not isinstance(parsed, dict):
        return "ok"
    if name == "list_tables":
        return f"{parsed.get('count', 0)} tables in {parsed.get('schema')}"
    if name == "describe_table":
        return f"{len(parsed.get('columns', []))} columns in {parsed.get('table')}"
    if name == "sample_values":
        return f"{len(parsed.get('values', []))} distinct values"
    if name == "list_documents":
        return f"{parsed.get('count', 0)} documents attached"
    if name == "read_document":
        return f"read {parsed.get('returned_chars', 0)} characters of {parsed.get('file_name', '')}"
    if name == "search_documents":
        return f"{parsed.get('count', 0)} matches"
    if name in ("search_schema", "search_past_queries"):
        return f"{parsed.get('count', 0)} matches"
    if name == "document_outline":
        return f"{len(parsed.get('parts') or [])} parts, {len(parsed.get('sql_statements') or [])} SQL statements in {parsed.get('file_name', '')}"
    if name == "read_part":
        return f"read {parsed.get('returned_chars', 0)} characters of {parsed.get('title', '')}"
    if name == "document_sql":
        return f"{parsed.get('count', 0)} statements" if "count" in parsed else f"statement {parsed.get('n')} ({parsed.get('chars', 0)} chars)"
    if name == "check_objects":
        objs = parsed.get("objects") or []
        return f"{sum(1 for o in objs if o.get('exists'))} of {len(objs)} objects exist here"
    if name == "sql_lineage":
        return f"{len(parsed.get('sources') or [])} sources, {len(parsed.get('joins') or [])} joins, {len(parsed.get('risk_flags') or [])} flags"
    if name == "validate_sql":
        return ("valid" if parsed.get("ok") else "invalid") + (" (executed)" if parsed.get("executed") else " (static)") + (f": {len(parsed.get('warnings') or [])} warning(s)" if parsed.get("warnings") else "")
    if name == "recommend_visuals":
        return f"{len(parsed.get('recommendations') or [])} chart proposals"
    if name == "ask_user":
        if parsed.get("mode") == "no_questions":
            return "no questions asked (you asked for none); proceeding with recommendations"
        if parsed.get("mode") == "open_only":
            return "open questions go into the answer"
        return "answered" if parsed.get("answered") else ("skipped" if parsed.get("skipped") else f"no answer within {parsed.get('waited_sec', 0)} s; wrapping up this turn")
    if name == "profile_table":
        sm, fc = parsed.get("summary") or {}, parsed.get("finding_counts") or {}
        return (f"{sm.get('periods', 0)} {sm.get('grain') or 'group'}s, {sm.get('columns_profiled', 0)} columns, {sm.get('queries_run', 0)} queries in {sm.get('elapsed_sec', 0)} s; "
                f"findings: {fc.get('critical', 0)} critical, {fc.get('high', 0)} high, {fc.get('medium', 0)} medium")
    if name == "detect_anomalies":
        gs = parsed.get("groups") or {}
        return f"{len(gs)} series: " + ", ".join(f"{k}: {len(v.get('anomalies') or [])} anomalies, {len([c for c in v.get('change_points') or [] if c.get('method') == 'binary_segmentation'])} shift(s), trend {((v.get('trend') or {}).get('direction') or 'n/a')}" for k, v in list(gs.items())[:4])
    if name == "compare_distributions":
        return f"PSI {parsed.get('psi')} ({parsed.get('level')}), new {len(parsed.get('new_categories') or [])}, vanished {len(parsed.get('vanished_categories') or [])}"
    if name == "etl_plan":
        return f"{len(parsed.get('steps') or [])} steps, {len(parsed.get('final_tables') or [])} final table(s), {len(parsed.get('external_sources') or [])} external sources"
    if name == "etl_step":
        sts = parsed.get("statements") or []
        v = [x.get("validation") for x in sts if x.get("validation")]
        return f"{parsed.get('object', '')}: {len(sts)} statement(s)" + (f", {sum(1 for x in v if x.get('ok'))}/{len(v)} SELECT bodies validated" if v else "")
    if name == "informatica_spec":
        return (f"saved {parsed['file']['file_name']} ({parsed.get('chars', 0)} chars)" if parsed.get("file") else f"{parsed.get('chars', 0)} chars of specification")
    if name == "plan_report":
        return f"report {parsed.get('report_id')} planned with {len(parsed.get('sections') or [])} sections"
    if name == "write_section" and parsed.get("blocks_written"):
        return f"{parsed['blocks_written']} blocks written" + (f", {len(parsed['errors'])} to fix" if parsed.get("errors") else "")
    if name in ("write_section", "add_table", "add_chart", "add_diagram", "add_code", "add_kpis", "add_image"):
        return f"{parsed.get('block_type', 'block')} added to {parsed.get('section', '')} ({parsed.get('section_blocks', 0)} blocks)"
    if name == "set_report_theme":
        th = parsed.get("theme") or {}
        return "theme saved" + (f" ({th.get('page', {}).get('orientation')}, accent {th.get('colors', {}).get('accent')})" if th else "")
    if name == "restyle_block":
        return f"{parsed.get('block_type', 'block')} {parsed.get('block_id', '')} restyled"
    if name == "list_charts":
        return f"{parsed.get('count', 0)} charts found"
    if name == "list_files":
        return f"{parsed.get('count', 0)} files, {len(parsed.get('uploaded_images') or [])} uploaded images"
    if name == "file_info":
        return str(parsed.get("summary") or "read back")[:200]
    if name == "image_info":
        return f"{parsed.get('width')}x{parsed.get('height')} {parsed.get('format', '')}, {parsed.get('kind', 'image')}" + (", single colour" if parsed.get("monochrome") else "")
    if name == "render_html_visual":
        return f"visual {parsed.get('visual', {}).get('title', '')} shown"
    if name == "dashboard_questions":
        return f"{len(parsed.get('questions') or [])} design questions, {len(parsed.get('gaps') or [])} gaps"
    if name == "propose_dashboard":
        d = parsed.get("draft") or {}
        return f"draft: {len(d.get('kpis') or [])} KPIs, {len(d.get('panels') or [])} panels, {len((d.get('interactivity') or {}).get('filters') or [])} filters"
    if name == "dashboard_brand":
        b = parsed.get("brand") or {}
        return "brand: " + (", ".join((b.get("colors") or [])[:5]) or "images only") + f" (v{parsed.get('version')})"
    if name in ("plan_dashboard", "update_dashboard", "replace_dashboard"):
        h = parsed.get("handoff") or {}
        return f"dashboard {parsed.get('dashboard_id')} v{parsed.get('version')}: handoff {'ok' if h.get('ok') else 'has errors'} ({len(h.get('issues') or [])} notes)"
    if name == "get_dashboard":
        return f"dashboard {parsed.get('dashboard_id')} v{parsed.get('version')}: {len(parsed.get('panels') or [])} panels"
    if name == "list_dashboards":
        return f"{parsed.get('count', 0)} dashboards"
    if name == "get_report":
        filled = sum(1 for x in parsed.get("sections") or [] if x.get("blocks"))
        return f"{filled}/{len(parsed.get('sections') or [])} sections filled"
    if name == "cite":
        return f"{parsed.get('citations', 0)} citations"
    return "ok"


# --------------------------------------------------------------------------- #
# Persistence helpers
# --------------------------------------------------------------------------- #

def _auto_document(user_id: int, conversation_id: int, target: TargetConfig, question: str, answer: str, tr: "_Translator", stopped: Any) -> Iterator[Dict[str, Any]]:
    """An analysis and a report asked for in one message: build the document from the finished answer by code (answer_doc), no model step. The agent used to
    retype the answer into sections one tool call at a time, and each call re-read the whole conversation (about half the tokens of a real 1M-token run)."""
    try:
        from app.daa_bridge import routing as _routing
        route = _routing.CURRENT.get() or {}
    except Exception:  # noqa: BLE001 - the stand-alone agent has no route
        return
    if not route.get("auto_document") or stopped or tr.files or len((answer or "").split()) < 60:
        return
    try:
        from . import answer_doc as _ad
        from .docs import frontend as _fe
        blocks = [{"type": "text", "text": answer}] + [{"type": "chart", "chart": c} for c in tr.charts] + [{"type": "diagram", "diagram": d} for d in tr.diagrams]
        yield {"type": "status", "text": "Building the report from the answer (no further model steps)"}
        made = _ad.build_from_answer(user_id, conversation_id, target.env, target.db, [{"message_id": 0, "blocks": blocks, "text": _ad.blocks_text(blocks)}],
                                     "", "full", str(route.get("auto_formats") or "pdf"))
        res = _fe.build(user_id, conversation_id, target.env, target.db, int(made["report_id"]), str(route.get("auto_formats") or "pdf"), "")
        files = [f for f in (res.get("files") or []) if isinstance(f, dict)]
        if not res.get("ok", True) or not files:
            yield {"type": "status", "text": "The report could not be built from the answer: " + str(res.get("error") or "no file was produced")[:200] + " Use Export on the answer instead.", "warn": True}
            return
        for f in files:
            tr.files.append(f)
        rep = res.get("report") or {"report_id": made["report_id"], "title": made.get("title"), "files": files}
        yield {"type": "tool_result", "id": "auto-doc", "name": "build_document", "ok": True, "files": files, "file": files[0],
               "summary": f"report built from the answer: {', '.join(str(f.get('file_name') or '') for f in files)[:160]}"}
    except Exception as exc:  # noqa: BLE001 - the answer stands on its own; the person can still export it
        log.info("automatic document not built: %s", exc)
        yield {"type": "status", "text": "The report could not be built automatically (" + str(exc)[:160] + "). Use Export on the answer instead.", "warn": True}


def _save_message(conversation_id: int, user_id: int, target: TargetConfig, role: str, content: Any,
                  input_tokens: Optional[int] = None, output_tokens: Optional[int] = None,
                  cost_usd: Optional[float] = None, context_refs: str = "") -> int:
    """Every message is stamped with user, env and db so admins can filter without joins."""
    text = content if isinstance(content, str) else json.dumps(content, default=str, ensure_ascii=False)
    try:                                                              # a credential is never stored in a conversation (app/security/redact.py)
        from app.security import redact as _sec_redact
        text = _sec_redact.mask(text, strict=(role == "user"), pii="grouped")
    except ImportError:
        pass
    with db.app_conn() as conn:
        return db.insert_returning_id(
            conn,
            "INSERT INTO daa_messages (conversation_id, user_id, env_code, db_code, role, content, "
            "input_tokens, output_tokens, cost_usd, context_refs) VALUES (:c, :u, :e, :d, :r, :t, :i, :o, :cost, :refs)",
            {"c": conversation_id, "u": user_id, "e": target.env, "d": target.db, "r": role, "t": text,
             "i": input_tokens, "o": output_tokens, "cost": cost_usd, "refs": context_refs[:200] or None},
            "message_id",
        )


def _save_brief(message_id: int, brief: Dict[str, Any]) -> None:
    """Keep the intake brief with the question (column added by sql/007_engine.sql; silently skipped if absent)."""
    from . import intake
    try:
        with db.app_conn() as conn:
            db.execute(conn, "UPDATE daa_messages SET brief = :b WHERE message_id = :m", {"b": intake.to_json(brief), "m": message_id})
    except Exception as exc:  # noqa: BLE001
        log.debug("brief not saved: %s", exc)


def context_from_conversations(user_id: int, conversation_ids: List[int]) -> str:
    """Text block with the recent exchange of other conversations the user chose as context."""
    s = get_config().settings
    blocks: List[str] = []
    for cid in conversation_ids[: s.max_context_conversations]:
        with db.app_conn() as conn:
            conv = db.fetch_one(conn, "SELECT title, user_id, env_code, db_code FROM daa_conversations WHERE conversation_id = :c",
                                {"c": cid})
            if not conv or int(conv["user_id"]) != user_id:
                continue
            rows = db.fetch_all(conn, "SELECT role, content FROM (SELECT role, content, message_id FROM daa_messages "
                                      "WHERE conversation_id = :c ORDER BY message_id DESC FETCH FIRST :n ROWS ONLY) "
                                      "ORDER BY message_id", {"c": cid, "n": s.context_messages_per_conversation})
        lines = [f"### From conversation \"{conv['title'] or 'Untitled'}\" ({conv['env_code']}/{conv['db_code']})"]
        for r in rows:
            text = str(r["content"])
            if r["role"] == "assistant":
                try:
                    text = "\n".join(b.get("text", "") for b in json.loads(text) if b.get("type") == "text")
                except (json.JSONDecodeError, AttributeError, TypeError):
                    pass
            text = re.sub(r"\s+", " ", text).strip()[: s.context_chars_per_message]
            lines.append(f"{'User' if r['role'] == 'user' else 'Analyst'}: {text}")
        blocks.append("\n".join(lines))
    if not blocks:
        return ""
    return ("<context_from_earlier_conversations>\n" + "\n\n".join(blocks) +
            "\n</context_from_earlier_conversations>\n"
            "The block above is background the user carried over from other conversations; use it, but the "
            "question below is what to answer now.\n\n")


def check_daily_budget(user_id: int) -> Optional[str]:
    s = get_config().settings
    with db.app_conn() as conn:
        row = db.fetch_one(
            conn,
            "SELECT COUNT(*) AS questions FROM daa_messages m "
            "WHERE m.user_id = :u AND m.role = 'user' AND m.created_at >= TRUNC(SYSDATE)",
            {"u": user_id},
        )
    if row and int(row["questions"] or 0) >= s.daily_question_limit:
        return f"Daily limit of {s.daily_question_limit} questions reached. Try again tomorrow."
    return None


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

def cancel_flag(user_id: int, conversation_id: int) -> str:
    return os.path.join(user_config_dir(user_id), f"cancel_{conversation_id}")


def request_cancel(user_id: int, conversation_id: int) -> None:
    """Called from any worker process: the worker running the question sees the flag file."""
    with open(cancel_flag(user_id, conversation_id), "w") as fh:
        fh.write(str(time.time()))


def run_question(user_id: int, conversation_id: int, target: TargetConfig, question: str,
                 claude_session_id: Optional[str], switched_from: str = "",
                 document_ids: Optional[List[int]] = None,
                 context_conversation_ids: Optional[List[int]] = None,
                 answers: Optional[Dict[str, Any]] = None, skill: Optional[Dict[str, Any]] = None,
                 modes: Optional[Dict[str, Any]] = None, limits: Optional[Dict[str, Any]] = None) -> Iterator[Dict[str, Any]]:
    """limits: optional cost ceiling set by a host app (Spectrum Resiliency's budget router): {"model", "effort",
    "max_turns", "time_budget_sec", "single_pass"}. They only ever tighten the plan; None keeps DAA's own behaviour.
    answers: the answered clarification set this message responds to ({"set_id", "answers", "origin", ...}).
    modes: this question's {thinking, memory} if the person chose them for it (v7.4); the rest is resolved here."""
    from . import clarify, modes as _modes
    s = get_config().settings
    document_ids = document_ids or []
    context_conversation_ids = context_conversation_ids or []
    # v7.4 modes: leading words in the message ("thinking: on", "memory: off") count as this question's choice
    picked, rest = _modes.from_message(question)
    if picked and rest:
        question = rest
        modes = {**picked, **{k: v for k, v in (modes or {}).items() if v}}
    rm = _modes.resolve(user_id, conversation_id, target, thinking=(modes or {}).get("thinking"), memory=(modes or {}).get("memory"))
    mem_on = rm["memory"] != "off"                            # reads
    mem_learn = rm["memory"] == "learn"                       # cross-chat writes

    # v7.5: a stale cancel flag from an earlier run is cleared here, before intake, so a Stop pressed while intake and
    # planning run (they can take a while with documents attached) is seen below instead of being wiped out
    flag = cancel_flag(user_id, conversation_id)
    try:
        os.unlink(flag)
    except OSError:
        pass
    token = vault.load_token(user_id)
    if not token:
        yield {"type": "error", "text": "Connect your Claude account first (Settings → Claude token).",
               "code": "NO_TOKEN"}
        return
    budget_msg = check_daily_budget(user_id)
    if budget_msg:
        yield {"type": "error", "text": budget_msg}
        return

    yield {"type": "status", "text": f"Loading schema for {target.code}"}
    try:
        append_prompt = build_append_prompt(target, switched_from)
    except Exception as exc:  # noqa: BLE001
        log.exception("prompt build failed")
        yield {"type": "error", "text": f"Could not load schema for {target.code}: {str(exc)[:200]}"}
        return

    resume = bool(claude_session_id)
    session_id = claude_session_id or str(uuid.uuid4())
    history_messages = _message_count(conversation_id)
    # v7.1 memory: session rollover -- a long conversation starts a fresh Claude session seeded with its structured
    # summary instead of re-reading a huge transcript (the old transcript file is deleted after the new session answers)
    rollover_reason: Optional[str] = None
    rollover_summary: Optional[Dict[str, Any]] = None
    if resume and s.memory_enabled and not answers:          # a message answering questions stays in the session that asked them
        try:
            from . import memory as _mem
            rollover_reason = _mem.should_rollover(user_id, conversation_id, claude_session_id, history_messages)
            if rollover_reason:
                if mem_on:                                    # v7.4: with Memory off the fresh session is seeded with nothing
                    rollover_summary = _mem.build_summary(user_id, conversation_id, target)
                    _mem.save_summary(conversation_id, rollover_summary)
                resume = False
                session_id = str(uuid.uuid4())
                log.info("session rollover for conversation %s: %s", conversation_id, rollover_reason)
        except Exception as exc:  # noqa: BLE001
            log.info("rollover check skipped: %s", exc)
            rollover_reason = None
    # v7.2 evaluation: the new message grades the previous answer ("no, that's wrong", the same question again)
    implicit: Dict[str, Any] = {}
    # v7.5: a message that answers the agent's own questions ("No, use LOAD_DT") is not a correction of the answer
    if s.critique_enabled and history_messages and not answers:
        try:
            from . import evaluation as _ev
            implicit = _ev.implicit_from_next(conversation_id, question, _ev.last_user_question(conversation_id))
        except Exception as exc:  # noqa: BLE001
            log.info("implicit signal skipped: %s", exc)
    context_refs = ",".join(str(c) for c in context_conversation_ids)
    user_message_id = _save_message(conversation_id, user_id, target, "user", question, context_refs=context_refs)
    if implicit.get("corrected") and implicit.get("message_id"):
        try:
            from . import evaluation as _ev
            _ev.link([("message", user_message_id, "message", int(implicit["message_id"]), "corrects")])
        except Exception:  # noqa: BLE001
            pass
    _maybe_title(conversation_id, question, skill=skill)
    if document_ids:
        documents.attach_to_message(document_ids, user_message_id, conversation_id, user_id)
    prompt = _compose_prompt(user_id, conversation_id, question, document_ids, context_conversation_ids, target,
                             answers=answers, history_messages=history_messages, prior=previous_brief(conversation_id, user_message_id),
                             memory_summary=rollover_summary, skill=skill, modes=rm)
    brief = last_brief(user_id, conversation_id)
    if brief and brief.get("modes_resolved"):                 # the skill floor may have raised Thinking inside the compose step
        rm = brief.pop("modes_resolved")
        mem_on, mem_learn = rm["memory"] != "off", rm["memory"] == "learn"
    plan: Dict[str, Any] = (brief or {}).get("plan") or {}
    if limits:                                                  # host-imposed ceiling: tighten, never loosen
        plan = dict(plan)
        if limits.get("max_turns"):
            plan["max_turns"] = min(int(plan.get("max_turns") or limits["max_turns"]), int(limits["max_turns"]))
        if limits.get("time_budget_sec"):
            plan["time_budget_sec"] = min(int(plan.get("time_budget_sec") or limits["time_budget_sec"]), int(limits["time_budget_sec"]))
        for k in ("model", "effort"):
            if limits.get(k):
                plan[k] = limits[k]
        plan["single_pass"] = bool(limits.get("single_pass"))
    no_questions = bool(((brief or {}).get("constraints") or {}).get("no_questions"))
    mem_block: Dict[str, Any] = (brief or {}).get("memory_block") or {}
    compiled_skill: Optional[Dict[str, Any]] = (brief or {}).get("skill")
    tr_marks: List[str] = []
    if brief:
        _save_brief(user_message_id, brief)
        tr_marks.append(f"brief: {', '.join(brief.get('task_types') or [])[:80]}; plan {plan.get('profile')}")
        if compiled_skill:
            tr_marks.append(f"skill: {compiled_skill['name']} v{compiled_skill['version']} ({len(compiled_skill['steps'])} steps)")
        yield {"type": "brief", "task_types": brief.get("task_types"), "specificity": brief.get("specificity"),
               "playbooks": brief.get("playbooks"), "documents": len(brief.get("documents") or []),
               "subjects": [o["name"] for o in (brief.get("subjects") or {}).get("in_this_database", [])][:6],
               "plan": (f"{plan.get('profile')}, ~{plan.get('time_budget_sec', 0) // 60} min, ≤{plan.get('max_turns')} calls" if plan else None),
               "discrepancies": [{"severity": d["severity"], "text": d["text"]} for d in (brief.get("discrepancies") or [])][:6],
               "no_questions": no_questions, "understanding": _intent_summary(brief), "request": _request_summary(brief),
               "memory": {**(brief.get("memory") or {}), "rollover": rollover_reason}, "skill": brief.get("skill_view"), "modes": _modes.for_record(rm)}
        if brief.get("degraded"):
            yield {"type": "status", "text": f"Intake could not read this question ({brief['degraded']}); running under the default budget without memory or a work plan", "warn": True}
        yield {"type": "status", "text": _modes.explain(rm), "warn": bool(rm.get("clamped"))}
        for note in rm.get("notes") or []:
            yield {"type": "status", "text": "Modes: " + note, "warn": True}
        if compiled_skill:
            yield {"type": "status", "text": f"Skill {compiled_skill['name']}: {len(compiled_skill['steps'])} step{'s' if len(compiled_skill['steps']) != 1 else ''}"
                                               + (f", inputs {', '.join(f'{k} = {v}' for k, v in compiled_skill['values'].items())}" if compiled_skill.get("values") else "")
                                               + (f"; missing: {', '.join(compiled_skill['missing'])}" if compiled_skill.get("missing") else "")
                                               + (f"; {len(compiled_skill['stale'])} stale recipe(s)" if compiled_skill.get("stale") else "")
                                               + (f"; problems: {'; '.join(compiled_skill['errors'][:3])}" if compiled_skill.get("errors") else ""),
                   "warn": bool(compiled_skill.get("stale") or compiled_skill.get("missing") or compiled_skill.get("errors"))}
        if mem_block.get("continuation"):
            left = (mem_block["continuation"].get("left") or [])
            yield {"type": "status", "text": f"Memory: picking up the stopped run ({len(left)} ask{'s' if len(left) != 1 else ''} left)"
                                               + (f" with your change" if mem_block["continuation"]["mode"] != "continue" else "")}
        if rollover_reason:
            yield {"type": "status", "text": (f"Memory: fresh agent session seeded with the conversation summary ({rollover_reason})" if mem_on else
                                              f"Memory off: fresh agent session with no summary -- the agent starts from this question ({rollover_reason})"), "warn": not mem_on}
    if brief and brief.get("skill_problem"):
        yield {"type": "status", "text": f"Skill: {brief['skill_problem']}", "warn": True}
    # v7.6: a guessed skill match asks first, at no cost -- run it, or answer the question plainly
    if brief and brief.get("skill_confirm") and no_questions:
        yield {"type": "status", "text": f"Skill: this looked like your {brief['skill_confirm']['kind']} {brief['skill_confirm']['name']}; not run under NO QUESTIONS -- type /{brief['skill_confirm']['slug']} to run it", "warn": True}
    if brief and brief.get("skill_confirm") and not no_questions:
        sc = brief["skill_confirm"]
        vals = ", ".join(f"{k} = {v}" for k, v in (sc.get("values") or {}).items())
        how = {"trigger": "its trigger phrase", "phrase": "its name", "slash": "a short slash"}.get(sc["mode"], "a phrase")
        text = f"This looks like your {sc['kind']} **{sc['name']}** (matched by {how}){' with ' + vals if vals else ''}. Run it, or answer the question plainly?"
        qs = [{"id": "skill_confirm", "question": f"Run the {sc['kind']} {sc['name']}?", "why": "Matched by " + how + "; nothing has run yet.",
               "options": [{"key": "A", "text": f"Run {sc['name']}" + (f" with {vals}" if vals else ""), "recommended": True, "action": {"type": "run_skill", "skill_id": sc["skill_id"], "params": sc.get("values") or {}, "name": sc["name"], "kind": sc["kind"]}},
                           {"key": "B", "text": "No, answer the question as written", "action": {"type": "plain"}}]}]
        qset = clarify.post(user_id, conversation_id, qs, source="intake", origin={"question": question, "document_ids": document_ids, "context_ids": context_conversation_ids,
                                                                                    "env": target.env, "db": target.db, "skill_confirm": sc}, intro=text)
        blocks = [{"type": "text", "text": text}, {"type": "questions", "questions": qset}]
        yield {"type": "text", "delta": text}
        yield {"type": "questions", "set_id": qset["set_id"], "source": "intake", "questions": qset["questions"], "wait_sec": 0, "status": "pending", "origin": qset["origin"]}
        message_id = _save_message(conversation_id, user_id, target, "assistant", blocks, cost_usd=0.0)
        yield {"type": "done", "message_id": message_id, "usage": {}, "cost_usd": 0.0, "partial": False, "tool_calls": 0, "elapsed_sec": 0,
               "session_id": claude_session_id, "hard_stop": True, "pending_questions": qset["set_id"]}
        return
    # hard stop: the request cannot be answered as asked; ask first, at no cost
    if brief and brief.get("hard_stop"):
        items = brief["discrepancies"]
        text = clarify.stop_message(items)
        qs = [it["question"] for it in items if it["severity"] == "stop" and it.get("question")]
        blocks: List[Dict[str, Any]] = [{"type": "text", "text": text}]
        qset = None
        if qs and not no_questions:
            norm = clarify.normalize(qs)
            if norm["questions"]:
                qset = clarify.post(user_id, conversation_id, norm["questions"], source="intake",
                                    origin={"question": question, "document_ids": document_ids, "context_ids": context_conversation_ids,
                                            "env": target.env, "db": target.db}, intro=text)
                blocks.append({"type": "questions", "questions": qset})
        yield {"type": "text", "delta": text}
        if qset:
            yield {"type": "questions", "set_id": qset["set_id"], "source": "intake", "questions": qset["questions"], "wait_sec": 0,
                   "status": "pending", "origin": qset["origin"]}
        message_id = _save_message(conversation_id, user_id, target, "assistant", blocks, cost_usd=0.0)
        yield {"type": "done", "message_id": message_id, "usage": {}, "cost_usd": 0.0, "partial": False, "tool_calls": 0,
               "elapsed_sec": 0, "session_id": claude_session_id, "hard_stop": True, "pending_questions": qset["set_id"] if qset else None}
        return
    time_cap = min(s.question_timeout_sec, int(plan.get("time_budget_sec") or s.question_timeout_sec) + 15 * 60)

    if os.path.exists(flag):                                   # Stop pressed during intake
        try:
            os.unlink(flag)
        except OSError:
            pass
        yield {"type": "status", "text": "Stopped at your request before the agent started."}
        message_id = _save_message(conversation_id, user_id, target, "assistant", [{"type": "text", "text": "_(Stopped at your request before the agent started.)_"}], cost_usd=0.0)
        yield {"type": "done", "message_id": message_id, "usage": {}, "cost_usd": 0.0, "partial": True, "tool_calls": 0, "elapsed_sec": 0,
               "session_id": claude_session_id, "pending_questions": None}
        return
    if not _acquire_slot(timeout=30):
        yield {"type": "error", "text": "The server is busy with other questions right now. Try again in a minute."}
        return

    started = time.monotonic()
    tr = _Translator(user_id, conversation_id)
    tr.plan, tr.started = plan, started
    if compiled_skill:
        try:
            from .skills import learn as _learn
            tr.skill_steps = len(compiled_skill.get("steps") or [])
            for st_ in compiled_skill.get("steps") or []:
                for r_ in st_.get("recipes") or []:
                    tr.skill_shapes[_learn.sql_shape(str(r_.get("sql") or ""))] = (int(st_.get("n") or 0), str(st_.get("title") or "")[:60])
        except Exception:  # noqa: BLE001
            pass
    for m in tr_marks:
        tr.trace.mark("brief", m)
    if implicit.get("corrected"):
        tr.trace.mark("implicit", "this message corrects the previous answer")
    stderr_lines: List[str] = []
    final_text_parts: List[str] = []
    st: Dict[str, Any] = {"stopped": None, "rc": None}
    try:
        cmd = build_command(prompt, target, user_id, conversation_id, session_id, resume, append_prompt, plan, no_questions, raw_question=question)
        env = _child_env(token, user_id)
        workdir = os.path.join(user_config_dir(user_id), "work")
        yield {"type": "status", "text": "Starting Claude"}
        for ev in _run_process(cmd, env, workdir, s, flag, time_cap, started, tr, final_text_parts, stderr_lines, st):
            yield ev
        # v7.5: a session that cannot be resumed (its transcript is gone: a cleaned home, a moved server) used to fail
        # this conversation on every question for ever. Retry once in a fresh session seeded with the conversation memory.
        if resume and not st["stopped"] and st["rc"] not in (0, None) and not tr.tool_calls and not "".join(final_text_parts).strip():
            yield {"type": "status", "text": "The agent's session could not be resumed; starting a fresh one seeded with the conversation memory", "warn": True}
            session_id = str(uuid.uuid4())
            resume = False
            seed = ""
            if mem_on:
                try:
                    from . import memory as _mem
                    rollover_summary = rollover_summary or _mem.build_summary(user_id, conversation_id, target)
                    _mem.save_summary(conversation_id, rollover_summary)
                    seed = _mem.render_summary(rollover_summary) + "\n\n"
                except Exception as exc:  # noqa: BLE001
                    log.info("resume fallback without a summary: %s", exc)
            rollover_reason = rollover_reason or "the session could not be resumed"
            tr.result = None
            tr.streamed_text = ""
            stderr_lines.clear()
            st.update({"stopped": None, "rc": None})
            cmd = build_command(seed + prompt, target, user_id, conversation_id, session_id, False, append_prompt, plan, no_questions, raw_question=question)
            for ev in _run_process(cmd, env, workdir, s, flag, time_cap - (time.monotonic() - started), time.monotonic(), tr, final_text_parts, stderr_lines, st):
                yield ev
        # curation: one bounded continuation when asks of this message were left undelivered (nothing waiting on the user)
        work = plan.get("work") or {}
        if work.get("asks") and not st["stopped"] and tr.tool_calls and s.auto_continue and not plan.get("single_pass"):
            aud = _coverage(work, tr, "".join(final_text_parts))
            res0 = tr.result or {}
            ok0 = not res0.get("is_error") and res0.get("subtype") in (None, "success") and st["rc"] == 0
            if ok0 and (aud["missing"] or aud["partial"]) and not aud["pending_questions"]:
                from .request import curation as _cur
                todo = ", ".join(f"ask {r['ask']}" for r in aud["missing"] + aud["partial"])
                yield {"type": "status", "text": f"Curation: {todo} not delivered yet -- continuing once"}
                cont_plan = {**plan, "max_turns": max(20, min(80, int(plan.get("max_turns") or 60) // 3)), "time_budget_sec": min(20 * 60, int(plan.get("time_budget_sec") or 1200))}
                cont_cap = min(time_cap - (time.monotonic() - started), cont_plan["time_budget_sec"] + 5 * 60)
                if cont_cap > 60:
                    n_before = len(final_text_parts)
                    final_text_parts.append("\n\n---\n")
                    first = dict(res0)
                    st_first = dict(st)
                    cmd2 = build_command(_cur.continuation_prompt(aud), target, user_id, conversation_id, tr.session_id or session_id, True, append_prompt, cont_plan, no_questions, raw_question=question)
                    tr.streamed_text = ""
                    for ev in _run_process(cmd2, env, workdir, s, flag, cont_cap, time.monotonic(), tr, final_text_parts, stderr_lines, st):
                        yield ev
                    tr.continued = True
                    # usage and cost of both processes count for this answer
                    second = tr.result or {}
                    merged = dict(second) if second else dict(first)
                    if second:
                        merged["total_cost_usd"] = (float(first.get("total_cost_usd") or 0) + float(second.get("total_cost_usd") or 0)) or None
                        u1, u2 = first.get("usage") or {}, second.get("usage") or {}
                        merged["usage"] = {k: int(u1.get(k) or 0) + int(u2.get(k) or 0) for k in set(u1) | set(u2) if isinstance(u1.get(k, 0), (int, float)) and isinstance(u2.get(k, 0), (int, float))}
                    # v7.5: a continuation that fails or says nothing must not turn a complete first answer into an "incomplete" one
                    cont_text = "".join(final_text_parts[n_before + 1:]).strip()
                    cont_ok = not st["stopped"] and st["rc"] == 0 and not second.get("is_error") and second.get("subtype") in (None, "success")
                    if not cont_text:
                        del final_text_parts[n_before:]
                    if not cont_ok:
                        if not st["stopped"]:
                            yield {"type": "status", "text": "Curation: the continuation did not finish; the first answer stands", "warn": True}
                            st.update(st_first)
                            for k in ("is_error", "subtype"):
                                if k in first:
                                    merged[k] = first[k]
                                else:
                                    merged.pop(k, None)
                            merged["result"] = first.get("result")
                    tr.result = merged
    except RunnerError as exc:
        yield from _failed_exit(tr, str(exc), "The run ended before this step returned a result.")
        return
    except Exception as exc:  # noqa: BLE001
        log.exception("runner failed")
        yield from _failed_exit(tr, plain_error(exc), "The run ended before this step returned a result.")
        return
    finally:
        _release_slot()
        try:
            os.unlink(flag)
        except OSError:
            pass
    stopped = st["stopped"]
    rc = st["rc"]

    res = tr.result or {}
    stderr_text = "\n".join(stderr_lines)
    is_error = bool(res.get("is_error")) or (res.get("subtype") not in (None, "success")) or rc != 0
    partial = False
    # tool calls that never got a result (run stopped mid-call): close them so the UI never shows "Running" after the end
    if tr.pending:
        for ev in tr.interrupted(stopped or "The run ended before this tool call returned a result."):
            yield ev
    # question sets still pending when Claude's turn ends stay pending (the answers come as the next message);
    # a set the user never saw because the run died is marked skipped
    for qs in tr.questions:
        if qs.get("status") == "pending" and stopped:
            clarify.mark(user_id, conversation_id, qs["set_id"], "skipped"); qs["status"] = "skipped"
        elif qs.get("status") == "pending":
            cur = clarify.load(user_id, conversation_id, qs["set_id"])
            if cur:
                qs["status"] = cur.get("status", "pending"); qs["answers"] = cur.get("answers") or []

    if stopped:
        partial = True
        yield {"type": "status", "text": stopped}
    elif is_error:
        detail = (res.get("result") if isinstance(res.get("result"), str) else "") or stderr_text[-600:]
        low = detail.lower()
        if any(h in low for h in _AUTH_ERROR_HINTS) and not final_text_parts and not tr.tool_calls:
            yield {"type": "error", "code": "TOKEN_INVALID",
                   "text": "Claude rejected your token (expired or revoked). Paste a new one from `claude setup-token`."}
            _save_message(conversation_id, user_id, target, "assistant", [{"type": "text", "text": "[Claude token rejected]"}])
            return
        if ("usage limit" in low or "ask your admin" in low or "spend limit" in low) and not final_text_parts and not tr.tool_calls:
            yield {"type": "error", "code": "CLAUDE_LIMIT",
                   "text": "Your Claude usage limit is reached or set to $0 on the Claude side (your group or workspace limit, not Spectrum's meter). Ask your Claude admin to raise it, then ask again. Nothing was run."}
            return
        partial = True
        if res.get("subtype") == "error_max_turns":
            yield {"type": "status", "text": f"Stopped at this question's limit of {plan.get('max_turns') or s.max_turns} tool calls; "
                                              "what was found so far is kept. Ask a follow-up to continue."}
        else:
            log.error("claude exited rc=%s subtype=%s detail=%s", rc, res.get("subtype"), detail[:500])
            yield {"type": "error", "text": f"Claude Code reported an error: {detail[:300] or 'see server log'}"}

    if not stopped:
        vault.mark_token_ok(user_id)
    usage = res.get("usage") or {}
    cost = res.get("total_cost_usd")
    usage, usage_from_stream = _usage_so_far(tr, usage)               # a run stopped or failed before its `result`: what the stream showed so far
    answer = "".join(final_text_parts) or (res.get("result") if isinstance(res.get("result"), str) else "") or ""
    note = "_(This answer is incomplete: the run was stopped before Claude finished.)_"
    if partial:
        answer = (answer.rstrip() + "\n\n" if answer.strip() else "") + note
    if not answer.strip() and not tr.charts and not tr.files and not tr.diagrams:
        if tr.meter.any():
            yield tr.usage_event("error")
        yield {"type": "error", "text": "Claude ended without producing an answer" + (f" ({stopped})" if stopped else " (the process exited early; see the server log)") + ". Your question is kept; no answer was saved -- ask again."}
        return
    # v7.2 critique layer: the deterministic critics (and the model critic when configured) read the answer; blocking
    # findings get one bounded repair run whose answer replaces this one
    crit: Dict[str, Any] = {}
    if s.critique_enabled and rm["thinking"] != "off" and not tr.mcp_failed:
        try:
            cstate: Dict[str, Any] = {}
            for ev in _critique_phase(cstate, user_id, conversation_id, target, question, brief or {}, plan, tr, answer, stopped, partial,
                                      token, append_prompt, no_questions, tr.session_id or session_id, time_cap - (time.monotonic() - started), deep=(rm["thinking"] == "deep")):
                yield ev
            crit = cstate.get("result") or {}
            if crit.get("answer"):
                answer = crit["answer"]
                if partial:
                    answer = (answer.rstrip() + "\n\n" + note) if note not in answer else answer
            if crit.get("repaired"):                                     # the repair process's tokens count for this answer
                res = tr.result or {}
                usage = res.get("usage") or {}
                cost = res.get("total_cost_usd")
                usage, usage_from_stream = _usage_so_far(tr, usage)
        except Exception as exc:  # noqa: BLE001
            log.info("critique phase failed: %s", exc)
            crit = {}
    if not tr.diagrams and answer.strip():                       # a lineage question always carries the lineage diagram: build it from the answer if the agent did not draw one
        try:
            from app.daa_bridge import routing as _routing
            if (_routing.CURRENT.get() or {}).get("wants_diagram"):
                from . import answer_doc as _ad
                _d = _ad.lineage_diagram_from_answer(answer)
                if _d:
                    tr.diagrams.append(_d)
                    yield {"type": "diagram", "diagram": _d}
        except Exception as exc:  # noqa: BLE001
            log.info("lineage diagram not added: %s", exc)
    for ev_ in _auto_document(user_id, conversation_id, target, question, answer, tr, stopped):
        yield ev_
    blocks: List[Dict[str, Any]] = [{"type": "text", "text": answer}]
    blocks += [{"type": "chart", "chart": c} for c in tr.charts]
    blocks += [{"type": "diagram", "diagram": d} for d in tr.diagrams]
    blocks += [{"type": "visual", "visual": v} for v in tr.visuals]
    blocks += [{"type": "dashboard", "dashboard": d} for d in tr.dashboards]
    blocks += [{"type": "file", "file": f} for f in tr.files]
    blocks += [{"type": "report", "report": r} for r in tr.reports]
    blocks += [{"type": "questions", "questions": q} for q in tr.questions]
    message_id = _save_message(conversation_id, user_id, target, "assistant", blocks,
                               input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens"),
                               cost_usd=cost)
    if tr.files:
        filegen.attach_to_message([int(f["file_id"]) for f in tr.files if f.get("file_id")], message_id)
    with db.app_conn() as conn:
        db.execute(conn, "UPDATE daa_conversations SET claude_session_id = :s, updated_at = SYSTIMESTAMP "
                         "WHERE conversation_id = :c", {"s": tr.session_id or session_id, "c": conversation_id})
    if s.memory_enabled and mem_on:
        try:
            _remember_run(user_id, conversation_id, target, question, brief or {}, plan, tr, answer, stopped, partial, message_id,
                          time.monotonic() - started, answers, rollover_reason, claude_session_id, tr.session_id or session_id, learn=mem_learn)
            if mem_learn:
                _modes.learn(user_id, conversation_id, rm)
        except Exception as exc:  # noqa: BLE001
            log.info("memory not updated after the run: %s", exc)
    elif rollover_reason:                                     # Memory off: only the rollover bookkeeping (the old transcript file can go)
        try:
            from . import memory as _mem
            _mem.note_rollover(user_id, conversation_id, claude_session_id, tr.session_id or session_id)
        except Exception as exc:  # noqa: BLE001
            log.info("rollover note skipped: %s", exc)
    grade = None
    if s.critique_enabled:
        try:
            grade = _evaluate_run(user_id, conversation_id, target, question, brief or {}, plan, tr, answer, stopped, partial, message_id,
                                  time.monotonic() - started, usage, cost, crit, mem_block, rollover_reason, modes=rm)
            yield {"type": "critique", "message_id": message_id, "grade": grade, "summary": crit.get("summary"), "repaired": bool(crit.get("repaired")),
                   "critic_score": crit.get("critic_score"), "findings": [f for f in (crit.get("findings") or []) if not f.get("fixed")][:12],
                   "fixed": sum(1 for f in (crit.get("findings") or []) if f.get("fixed")), "modes": _modes.for_record(rm),
                   "changes": crit.get("changes"), "repair_rejected": crit.get("repair_rejected")}
        except Exception as exc:  # noqa: BLE001
            log.info("evaluation not recorded: %s", exc)
    if s.skills_enabled:
        try:
            from .skills import learn as _learn
            aud_s = _coverage(plan["work"], tr, answer) if (plan.get("work") or {}).get("asks") else None
            res_s = _learn.after_run(user_id, conversation_id, target, question, compiled_skill, message_id, grade, cost, time.monotonic() - started, aud_s,
                                     crit.get("findings") or [], bool(stopped), sqls=list(tr.sql_log))
            if res_s.get("fidelity_text"):                      # v7.6: did the run use the saved recipes?
                fid = res_s.get("fidelity") or {}
                yield {"type": "status", "text": f"Skill {compiled_skill['name']}: {res_s['fidelity_text']}",
                       "warn": bool(fid.get("recipes_rewritten") or fid.get("recipes_skipped"))}
            if res_s.get("runs") or res_s.get("proposals"):
                yield {"type": "skills", "message_id": message_id, "runs": res_s.get("runs") or [], "proposals": res_s.get("proposals") or [],
                       "fidelity": res_s.get("fidelity"), "fidelity_text": res_s.get("fidelity_text"),
                       "skill": ({"skill_id": compiled_skill["skill_id"], "name": compiled_skill["name"], "kind": compiled_skill["kind"]} if compiled_skill else None)}
        except Exception as exc:  # noqa: BLE001
            log.info("skill learning skipped: %s", exc)
    if partial:
        yield {"type": "text", "delta": "\n\n" + note}
    pending_q = next((q["set_id"] for q in tr.questions if q.get("status") == "pending"), None)
    coverage = None
    if (plan.get("work") or {}).get("asks"):
        try:
            aud = _coverage(plan["work"], tr, answer)
            coverage = {"coverage": aud["coverage"], "covered": aud["covered"], "total": aud["total"], "continued": tr.continued,
                        "missing": [{"ask": r["ask"], "kind": r["kind"], "why": r["why"]} for r in aud["missing"]], "partial": [{"ask": r["ask"], "kind": r["kind"], "why": r["why"]} for r in aud["partial"]]}
            yield {"type": "coverage", **coverage}
        except Exception as exc:  # noqa: BLE001
            log.debug("coverage audit failed: %s", exc)
    yield {"type": "done", "message_id": message_id, "usage": usage, "cost_usd": cost, "partial": partial,
           "tool_calls": tr.tool_calls, "elapsed_sec": round(time.monotonic() - started, 1),
           "session_id": tr.session_id or session_id, "pending_questions": pending_q, "coverage": coverage,
           "usage_from_stream": usage_from_stream, "ended": ("stopped" if stopped else "error" if is_error else "ok")}


def _failed_exit(tr: "_Translator", text: str, step_note: str) -> Iterator[Dict[str, Any]]:
    """A run that ends in an error still closes its open steps and reports what it used so far."""
    try:
        for ev in tr.interrupted(step_note):
            yield ev
    except Exception:  # noqa: BLE001
        pass
    if tr.meter.any() or tr.meter.cost_usd:
        yield tr.usage_event("error")
    yield {"type": "error", "text": text}


def _usage_so_far(tr: "_Translator", usage: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
    """The usage of the `result` event, or (when there is none, or the stream saw more: a later process died) what the stream showed."""
    from .usage_meter import total
    seen = tr.meter.totals()
    if total(seen) > total(usage):
        return {**(usage or {}), **seen}, True
    return usage or {}, False


_WAITING_TOOLS = {"ask_user": 15 * 60 + 60, "profile_table": 12 * 60, "extract": 6 * 60, "regression_sql": 10 * 60}


def _idle_allowance(s: Any, tr: "_Translator") -> float:
    """v7.5: the idle limit, extended while a tool that legitimately waits is pending (ask_user waits for the person up
    to 15 minutes; a profile runs long queries). Before, a 15-minute question wait ended as "no activity from Claude"."""
    base = float(s.idle_timeout_sec)
    extra = 0.0
    for info in list(getattr(tr, "pending", {}).values()):
        name = str(info.get("name") or "")
        if name in _WAITING_TOOLS:
            w = _WAITING_TOOLS[name]
            if name == "ask_user":
                try:
                    ws = int((info.get("input") or {}).get("wait_seconds", -1))
                    w = (min(ws, 15 * 60) if ws >= 0 else int(s.clarify_wait_sec)) + 60
                except Exception:  # noqa: BLE001
                    pass
            extra = max(extra, float(w))
    return base + extra


def _run_process(cmd: List[str], env: Dict[str, str], workdir: str, s: Any, flag: str, time_cap: float, started: float, tr: "_Translator",
                 final_text_parts: List[str], stderr_lines: List[str], st: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    """Start one `claude -p` process and stream its events; st["stopped"] / st["rc"] carry the outcome."""
    proc: Optional[subprocess.Popen] = None
    try:
        # v7.5: the prompt travels on stdin (claude -p reads it when no prompt argument follows). An argument is capped at
        # 128 KB on Linux -- a brief with several documents could hit it -- and is readable by any local account via ps.
        stdin_text: Optional[str] = None
        if getattr(s, "prompt_via_stdin", True) and "-p" in cmd:
            i = cmd.index("-p")
            if i + 1 < len(cmd) and not str(cmd[i + 1]).startswith("--"):
                stdin_text = str(cmd[i + 1])
                cmd = cmd[: i + 1] + cmd[i + 2:]
        try:                                                          # the folder may have been removed since the run began (real server: FileNotFoundError at the end of a 30-minute run)
            os.makedirs(workdir, mode=0o700, exist_ok=True)
        except OSError:
            pass
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=env, cwd=workdir, text=True, encoding="utf-8", errors="replace", bufsize=1)
        if stdin_text is not None:
            def _feed_stdin() -> None:
                try:
                    assert proc and proc.stdin
                    proc.stdin.write(stdin_text)
                    proc.stdin.close()
                except (OSError, ValueError):
                    pass
            threading.Thread(target=_feed_stdin, daemon=True).start()

        def _drain_stderr() -> None:
            assert proc and proc.stderr
            for line in proc.stderr:
                stderr_lines.append(line.rstrip())
                if len(stderr_lines) > 200:
                    del stderr_lines[0]
        threading.Thread(target=_drain_stderr, daemon=True).start()

        # stdout is read on a thread so this loop can send keep-alives, enforce the idle and
        # wall-clock limits, and notice a cancel request without waiting for the next line.
        lines: "queue.Queue[Optional[str]]" = queue.Queue()
        capture_path = os.path.join(os.path.dirname(workdir), "last_stream.jsonl")

        def _drain_stdout() -> None:
            assert proc and proc.stdout
            try:
                cap = open(capture_path, "a" if getattr(tr, "continued_once", False) else "w", encoding="utf-8")
            except OSError:
                cap = None
            try:
                for line in proc.stdout:
                    if cap:
                        cap.write(line)
                    lines.put(line)
            finally:
                if cap:
                    cap.close()
                lines.put(None)
        threading.Thread(target=_drain_stdout, daemon=True).start()
        tr.continued_once = True

        last_activity = started
        while True:
            waiting_set = bool(tr.expect_set and not tr.expect_set.get("emitted"))
            try:
                line = lines.get(timeout=0.4 if waiting_set else s.keepalive_sec)
            except queue.Empty:
                line = ""
            now = time.monotonic()
            if line is None:
                break
            if waiting_set:
                for ev in tr.check_expected_set():
                    yield ev
                if line == "":
                    continue
            if os.path.exists(flag):
                st["stopped"] = "Stopped at your request."
            elif now - started > time_cap:
                st["stopped"] = (f"Stopped after {int(time_cap // 60)} minutes, the limit for this kind of question. "
                                 "What was found so far is kept; ask a follow-up to continue.")
            elif now - last_activity > _idle_allowance(s, tr):
                st["stopped"] = (f"Stopped: no activity from Claude for {int(_idle_allowance(s, tr) // 60)} minutes. "
                                 "What was found so far is kept; try again or ask a narrower question.")
            if st["stopped"]:
                _terminate(proc)
                break
            if line == "":
                yield {"type": "ping", "elapsed_sec": round(now - started)}
                continue
            got_event = False
            for ev in tr.feed(line):
                got_event = True
                if ev["type"] == "text":
                    final_text_parts.append(ev["delta"])
                yield ev
            if got_event:
                last_activity = now
        try:
            st["rc"] = proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            st["rc"] = proc.wait(timeout=5)
    except Exception:
        if proc and proc.poll() is None:
            proc.kill()
        raise


def _coverage(work: Dict[str, Any], tr: "_Translator", text: str) -> Dict[str, Any]:
    """The curation audit over what this run produced (see request/curation.py)."""
    from .request import curation as _cur
    produced = {"charts": len(tr.charts), "visuals": len(tr.visuals), "dashboards": [d.get("dashboard_id") for d in tr.dashboards], "reports": [r.get("report_id") for r in tr.reports],
                "files": [{"kind": f.get("kind")} for f in tr.files], "diagrams": len(tr.diagrams), "text": text, "edits": getattr(tr, "edits", {}),
                "pending_questions": any(q.get("status") == "pending" for q in tr.questions)}
    return _cur.audit(work, produced)


def _terminate(proc: subprocess.Popen) -> None:
    """SIGTERM, then SIGKILL after a grace period."""
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()
    except OSError:
        pass


def _request_summary(brief: Dict[str, Any]) -> Dict[str, Any]:
    """Compact request map for the UI brief event (v6.0)."""
    r = brief.get("request") or {}
    if not r:
        return {}
    return {"summary": r.get("summary"), "multi": bool(r.get("multi")), "asks": [{"n": a["n"], "kind": a["kind"], "text": a["text"][:120], "edit": (a.get("edit") or {}).get("resolved", {}).get("describe") if a.get("edit") else None,
                                                                                 "subjects": (a["subjects"].get("tables") or [u["name"] for u in a["subjects"].get("uploads") or []])[:3]} for a in r.get("asks") or []][:8],
            "questions": len(r.get("questions") or []), "order": [" + ".join(g) for g in (r.get("work") or {}).get("order") or []]}


def _intent_summary(brief: Dict[str, Any]) -> Dict[str, Any]:
    try:
        from . import intent
        return intent.summary(brief.get("understanding") or {})
    except Exception:  # noqa: BLE001
        return {}


def previous_brief(conversation_id: int, before_message_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """The brief saved with the previous user question in this conversation (follow-ups inherit intent/subjects)."""
    try:
        with db.app_conn() as conn:
            row = db.fetch_one(conn, "SELECT brief, content FROM (SELECT brief, content, message_id FROM daa_messages WHERE conversation_id = :c AND role = 'user'"
                                     + (" AND message_id < :m" if before_message_id else "") + " ORDER BY message_id DESC) WHERE ROWNUM = 1",
                               {"c": conversation_id, **({"m": before_message_id} if before_message_id else {})})
        if not row or not row.get("brief"):
            return None
        raw = row["brief"]
        if hasattr(raw, "read"):
            raw = raw.read()
        data = json.loads(str(raw))
        if isinstance(data, dict):
            data.setdefault("question", str(row.get("content") or "")[:300])
            return data
    except Exception as exc:  # noqa: BLE001
        log.debug("previous brief not loaded: %s", exc)
    return None


def _compose_prompt(user_id: int, conversation_id: int, question: str, document_ids: List[int],
                    context_conversation_ids: List[int], target: Optional[TargetConfig] = None,
                    answers: Optional[Dict[str, Any]] = None, history_messages: int = 0, prior: Optional[Dict[str, Any]] = None,
                    memory_summary: Optional[Dict[str, Any]] = None, skill: Optional[Dict[str, Any]] = None,
                    modes: Optional[Dict[str, Any]] = None) -> str:
    """What goes into `claude -p`: context from other chats, the intake brief (task shape, constraints, document
    manifest, subject objects cross-checked against the database, method notes), then the question."""
    from . import intake
    parts: List[str] = []
    if context_conversation_ids:
        parts.append(context_from_conversations(user_id, context_conversation_ids))
    brief_text = ""
    if target is not None:
        try:
            from . import orchestrator
            brief = intake.analyze_request(question, document_ids, user_id, conversation_id, target,
                                           context_ids=context_conversation_ids, answers=answers, history_messages=history_messages, prior=prior)
            skill_text = ""
            if get_config().settings.skills_enabled and (not answers or skill):
                try:
                    skill_text = _apply_skill(brief, question, user_id, target, skill)
                except Exception as exc:  # noqa: BLE001
                    log.info("skill invocation skipped: %s", exc)
                    brief["skill_problem"] = f"{getattr(exc, 'args', [''])[0] or type(exc).__name__}"[:200]     # v7.6: say so instead of running a plain question silently
            elif get_config().settings.skills_enabled and answers and ((prior or {}).get("skill_view") or {}).get("skill_id"):
                # v7.6: the reply to a skill's own question (a missing input) continues that skill in the same session; the
                # compiled skill is kept on the brief so the finished run is recorded and patched like any skill run
                try:
                    from .skills import invoke as _inv, store as _store
                    sv = prior["skill_view"]
                    sk = _store.get(int(sv["skill_id"]), user_id)
                    if sk:
                        brief["skill"] = _inv.compile(sk, dict(sv.get("values") or {}), user_id, target)
                        brief["skill_view"] = {**_inv.brief_view(brief["skill"]), "resumed": True}
                        _skill_constraints(brief, brief["skill"])
                except Exception as exc:  # noqa: BLE001
                    log.info("skill resume not recorded: %s", exc)
            brief["plan"] = orchestrator.plan(brief, get_config().settings)
            # v7.4 modes: a skill's quality bar can raise Thinking from off to check; the plan carries the modes to the MCP server
            if modes is not None:
                from . import modes as _modes
                if brief.get("skill") and (brief["skill"].get("quality") or {}).get("min_grade") and modes.get("thinking") == "off":
                    modes = _modes.resolve(user_id, conversation_id, target, thinking=modes["ask"].get("thinking"), memory=modes["ask"].get("memory"),
                                           skill_min_grade=brief["skill"]["quality"]["min_grade"])
                    brief["modes_resolved"] = modes
                brief["modes"] = _modes.for_record(modes)
                brief["plan"]["modes"] = {"thinking": modes["thinking"], "memory": modes["memory"]}
            if brief.get("skill"):
                c_ = brief["skill"]
                brief["plan"].update({"work": c_["work"], "max_turns": max(int(brief["plan"].get("max_turns") or 0), int(c_["budget"]["max_turns"])),
                                      "time_budget_sec": max(int(brief["plan"].get("time_budget_sec") or 0), int(c_["budget"]["time_budget_sec"])),
                                      "profile": c_["budget"]["profile"], "skill": {"skill_id": c_["skill_id"], "name": c_["name"], "kind": c_["kind"], "steps": len(c_["steps"])}})
            try:
                from . import context as _context
                brief["prompt_version"] = _context.prompt_version()
                c_ = brief.get("constraints") or {}
                brief["plan"]["critique"] = {"constraints": {k: c_.get(k) for k in ("time_window", "dates_mentioned", "top_n", "no_questions", "tables_named", "columns_named") if c_.get(k)},
                                             "mode": (brief.get("understanding") or {}).get("mode"), "question": question[:400]}
            except Exception:  # noqa: BLE001
                pass
            memory_text = ""
            if get_config().settings.memory_enabled and (modes is None or modes.get("memory") != "off"):
                try:
                    from . import memory as _mem
                    mem = _mem.memory_block(user_id, conversation_id, target, question, brief.get("constraints") or {}, messages=history_messages)
                    _apply_continuation(brief, mem)
                    memory_text = _mem.render_memory(mem, brief.get("constraints") or {}, summary=memory_summary)
                    brief["memory_block"] = mem
                    brief["memory"] = _mem.brief_view(mem)
                except Exception as exc:  # noqa: BLE001
                    log.info("memory block skipped: %s", exc)
            elif modes is not None:
                brief["memory"] = {"off": True}
            modes_text = ""
            if modes is not None:
                from . import modes as _modes
                modes_text = _modes.render(modes)
            brief_text = intake.render_brief(brief) + ("\n\n" + skill_text if skill_text else "") + ("\n\n" + memory_text if memory_text else "") + ("\n\n" + modes_text if modes_text else "") + "\n\n" + orchestrator.render_plan(brief["plan"])
            _last_brief[(user_id, conversation_id)] = brief
        except Exception as exc:  # noqa: BLE001
            # v7.5: fail closed. Before, an intake error sent the bare question with no plan at all (200 tool calls, a
            # three-hour cap, no memory, no coverage audit, nothing on screen). Now the run keeps the "analysis" budget
            # and the brief records what happened so the UI can say so.
            log.warning("intake failed, running under the default budget: %s", exc)
            try:
                from . import orchestrator
                brief = {"task_types": ["analysis"], "constraints": {}, "degraded": f"{type(exc).__name__}: {str(exc)[:160]}"}
                brief["plan"] = orchestrator.plan(brief, get_config().settings)
                if modes is not None:
                    from . import modes as _modes
                    brief["modes"] = _modes.for_record(modes)
                    brief["plan"]["modes"] = {"thinking": modes["thinking"], "memory": modes["memory"]}
                brief_text = orchestrator.render_plan(brief["plan"])
                _last_brief[(user_id, conversation_id)] = brief
            except Exception as exc2:  # noqa: BLE001
                log.warning("default plan failed too: %s", exc2)
    if not brief_text and document_ids:
        names = []
        for d in documents.list_for_conversation(conversation_id, user_id):
            if int(d["doc_id"]) in document_ids:
                readable = "readable" if d["extract_status"] == "READY" else ("image: use view_image" if d["extract_status"] == "IMAGE" else "not readable as text")
                names.append(f"- doc_id {d['doc_id']}: {d['file_name']} ({d['size_bytes']} bytes, {readable})")
        if names:
            brief_text = "Documents attached to this question (use document_outline / read_part / search_documents):\n" + "\n".join(names)
    if brief_text:
        parts.append(brief_text.rstrip() + "\n\n## Question\n")
    parts.append(question)
    return "".join(parts)


_last_brief: Dict[tuple, Dict[str, Any]] = {}


def last_brief(user_id: int, conversation_id: int) -> Optional[Dict[str, Any]]:
    return _last_brief.pop((user_id, conversation_id), None)


def _critique_ctx(user_id: int, conversation_id: int, target: TargetConfig, question: str, brief: Dict[str, Any], plan: Dict[str, Any], tr: "_Translator",
                  answer: str, stopped: Optional[str]) -> Dict[str, Any]:
    """Everything the critics read, from the run itself (no Oracle access)."""
    from . import datasets, documents
    results = []
    for q in tr.sql_log:
        if q.get("query_id") is not None:
            data = queries.load_result(user_id, conversation_id, int(q["query_id"]))
            if data:
                results.append({"query_id": q["query_id"], "columns": data.get("columns"), "rows": data.get("rows"), "row_count": data.get("row_count"), "status": data.get("status", "OK")})
    # Results of EARLIER questions of this conversation that the answer cites by id ("{verified, Q676}"): a follow-up that builds on them is checked against them too.
    have = {int(r["query_id"]) for r in results if str(r.get("query_id") or "").isdigit()}
    for qid in sorted({int(x) for x in re.findall(r"\bD?Q[- ]?(\d{1,9})\b", answer or "")} - have)[:12]:
        try:
            data = queries.load_result(user_id, conversation_id, qid)
        except Exception:  # noqa: BLE001
            data = None
        if data:
            results.append({"query_id": qid, "columns": data.get("columns"), "rows": data.get("rows"), "row_count": data.get("row_count"), "status": data.get("status", "OK"), "earlier": True})
    ds = []
    try:
        for m in datasets.brief_list(user_id, conversation_id):
            pq, _ = datasets._paths(user_id, conversation_id, m["name"])
            if pq.exists():
                ds.append({"name": m["name"], "rows": m.get("rows"), "path": str(pq)})
    except Exception:  # noqa: BLE001
        pass
    uploads = []
    try:
        uploads = [d["file_name"] for d in documents.list_for_conversation(conversation_id, user_id)]
    except Exception:  # noqa: BLE001
        pass
    work = plan.get("work") or {}
    aud = None
    try:
        aud = _coverage(work, tr, answer) if work.get("asks") else None
    except Exception:  # noqa: BLE001
        aud = None
    return {"question": question, "constraints": brief.get("constraints") or {}, "decisions": [d for d in (brief.get("memory_block") or {}).get("decisions") or []],
            "work": work, "understanding": brief.get("understanding") or {}, "no_questions": bool((brief.get("constraints") or {}).get("no_questions")),
            "answer": answer, "tool_text": getattr(tr, "tool_text", ""), "rca_checklist": list(getattr(tr, "rca_checklist", []) or []), "sqls": list(tr.sql_log), "results": results, "datasets": ds, "charts": list(tr.charts), "files": list(tr.files),
            "dashboards": list(tr.dashboards), "reports": list(tr.reports), "uploads": uploads, "target": target, "stopped": bool(stopped), "audit": aud}


def _critique_phase(state: Dict[str, Any], user_id: int, conversation_id: int, target: TargetConfig, question: str, brief: Dict[str, Any], plan: Dict[str, Any],
                    tr: "_Translator", answer: str, stopped: Optional[str], partial: bool, token: str, append_prompt: str, no_questions: bool,
                    session_id: str, time_left: float, deep: bool = False) -> Iterator[Dict[str, Any]]:
    """Run the critics; under Thinking (deep) also the model critic and, on blocking findings, ONE bounded repair
    process whose answer replaces the draft. Under Check only the deterministic critics run and nothing is re-run.
    state["result"] = {findings, summary, critic_score, repaired, answer (when replaced)}."""
    from . import critique
    s = get_config().settings
    ctx = _critique_ctx(user_id, conversation_id, target, question, brief, plan, tr, answer, stopped)
    pool = critique.build_pool(ctx)
    findings = critique.run_deterministic(ctx, pool)
    critic_score: Optional[float] = None
    work_asks = len((plan.get("work") or {}).get("asks") or [])
    # v7.5: critic_min_tool_calls is honoured as configured (it used to be capped at 2, and any OK query bypassed it)
    if deep and not stopped and not plan.get("single_pass") and answer.strip() and (tr.tool_calls >= int(s.critic_min_tool_calls) or work_asks > 1):
        yield {"type": "status", "text": "Thinking: a critic is reading the answer against the question and the queries"}
        try:
            parsed = run_critic(critique.critic_prompt(ctx), token, user_id, s.critic_model, conversation_id=conversation_id)
            if parsed:
                critic_score = parsed["score"]
                findings = critique.dedupe(findings + parsed["findings"])
                if parsed.get("cost_usd") is not None:                       # v7.5: the critic's own call is part of this answer's cost
                    res_ = dict(tr.result or {})
                    res_["total_cost_usd"] = (float(res_.get("total_cost_usd") or 0) + float(parsed["cost_usd"])) or None
                    tr.result = res_
                    state["critic_cost"] = float(parsed["cost_usd"])
        except Exception as exc:  # noqa: BLE001
            log.info("model critic skipped: %s", exc)
    tr.trace.mark("critique", critique.summary_line(findings))
    result: Dict[str, Any] = {"findings": findings, "summary": critique.summary_line(findings), "critic_score": critic_score, "repaired": False, "answer": None}
    state["result"] = result
    blocking = [f for f in findings if f["severity"] == "block"]
    if not blocking or not deep or not s.auto_repair or stopped or time_left < 90 or tr.mcp_failed or plan.get("single_pass"):
        if blocking:
            yield {"type": "status", "text": f"Critique: {len(blocking)} blocking finding{'s' if len(blocking) != 1 else ''}"
                                               + (" (no repair: the run was stopped)" if stopped else " (no repair: out of time)" if time_left < 90 else
                                                  " (not repaired: turn Thinking on to repair)" if not deep else ""), "warn": True}
        return
    yield {"type": "status", "text": f"Thinking: {len(blocking)} blocking finding{'s' if len(blocking) != 1 else ''} -- repairing once", "warn": True}
    if not _acquire_slot(timeout=20):
        yield {"type": "status", "text": "Critique: the server is busy; the repair is skipped", "warn": True}
        return
    flag = cancel_flag(user_id, conversation_id)
    repair_parts: List[str] = []
    stderr: List[str] = []
    st: Dict[str, Any] = {"stopped": None, "rc": None}
    try:
        rplan = {**plan, "max_turns": max(8, int(s.repair_max_turns)), "time_budget_sec": min(15 * 60, int(time_left) - 30)}
        cmd = build_command(critique.repair_prompt(findings), target, user_id, conversation_id, session_id, True, append_prompt, rplan, no_questions, raw_question=question)
        env = _child_env(token, user_id)
        workdir = os.path.join(user_config_dir(user_id), "work")
        first = dict(tr.result or {})
        tr.streamed_text = ""
        tr.trace.mark("repair", "repair run started")
        for ev in _run_process(cmd, env, workdir, s, flag, min(time_left - 30, 15 * 60 + 60), time.monotonic(), tr, repair_parts, stderr, st):
            yield ev
        second = tr.result or {}
        merged = dict(second) if second else first
        if second and first:
            merged["total_cost_usd"] = (float(first.get("total_cost_usd") or 0) + float(second.get("total_cost_usd") or 0)) or None
            u1, u2 = first.get("usage") or {}, second.get("usage") or {}
            merged["usage"] = {k: int(u1.get(k) or 0) + int(u2.get(k) or 0) for k in set(u1) | set(u2) if isinstance(u1.get(k, 0), (int, float)) and isinstance(u2.get(k, 0), (int, float))}
        tr.result = merged
    finally:
        _release_slot()
        try:
            os.unlink(flag)
        except OSError:
            pass
    repaired = "".join(repair_parts).strip()
    if st["stopped"] or not repaired or len(repaired) < 40:
        yield {"type": "status", "text": "Critique: the repair run did not produce a replacement; the original answer is kept with its findings", "warn": True}
        return
    ctx2 = _critique_ctx(user_id, conversation_id, target, question, brief, plan, tr, repaired, stopped)
    after = critique.run_deterministic(ctx2, critique.build_pool(ctx2))
    # v7.5: the repair replaces the answer only when it is at least as good -- not shorter than 60 % of the draft and with
    # no more blocking findings. "Repaired: nothing to change" used to become the stored answer.
    before_blocks = sum(1 for f in findings if f["severity"] == "block" and f["critic"] != "model")
    after_blocks = sum(1 for f in after if f["severity"] == "block" and f["critic"] != "model")
    too_short = len(repaired) < 0.6 * len(answer.strip())
    if too_short or after_blocks > before_blocks:
        why = "it is much shorter than the draft" if too_short else f"it has more blocking findings ({after_blocks} vs {before_blocks})"
        result["repair_rejected"] = why
        tr.trace.mark("repair", f"repair rejected: {why}")
        yield {"type": "status", "text": f"Critique: the repair was not taken because {why}; the original answer is kept with its findings", "warn": True}
        return
    result["findings"] = critique.mark_fixed(findings, after)
    result["summary"] = critique.summary_line(result["findings"])
    result["repaired"] = True
    result["answer"] = repaired
    result["changes"] = {"fixed": [f["text"][:160] for f in result["findings"] if f.get("fixed")][:8],
                         "new": [f["text"][:160] for f in after if not any(f["code"] == g["code"] and f["text"][:60] == g["text"][:60] for g in findings)][:4],
                         "draft_chars": len(answer.strip()), "repaired_chars": len(repaired)}
    tr.trace.mark("repair", result["summary"])
    yield {"type": "replace_answer", "text": repaired, "changes": result["changes"]}
    yield {"type": "status", "text": "Critique: repaired -- " + result["summary"].replace("Critique: ", "")}


def run_critic(prompt: str, token: str, user_id: int, model: str, timeout_sec: int = 150, conversation_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """The model critic: one `claude -p` with NO tools and no MCP server (it can only read), on the person's seat."""
    from . import critique
    cmd = [claude_binary(), "-p", prompt, "--output-format", "json", "--tools", "", "--strict-mcp-config", "--mcp-config", json.dumps({"mcpServers": {}}),
           "--permission-mode", "dontAsk", "--permission-prompts", "none", "--append-system-prompt", critique.CRITIC_SYSTEM, "--max-turns", "1",
           *(["--model", model] if model else []), "--session-id", str(uuid.uuid4()), "--no-session-persistence"]     # v7.5: no orphan transcript per critique
    env = _child_env(token, user_id)
    # v7.5: the critic is polled so a Stop pressed while it reads (up to 150 s) ends it instead of being ignored
    proc = subprocess.Popen(cmd, env=env, cwd=os.path.join(user_config_dir(user_id), "work"), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    flag = cancel_flag(user_id, conversation_id) if conversation_id else None
    t0 = time.monotonic()
    out_text, err_text = "", ""
    while True:
        try:
            out_text, err_text = proc.communicate(timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            if (flag and os.path.exists(flag)) or time.monotonic() - t0 > timeout_sec:
                _terminate(proc)
                try:
                    out_text, err_text = proc.communicate(timeout=5)
                except Exception:  # noqa: BLE001
                    out_text, err_text = "", ""
                log.info("model critic %s", "cancelled" if flag and os.path.exists(flag) else "timed out")
                return None
    if proc.returncode != 0:
        log.info("model critic rc=%s: %s", proc.returncode, (err_text or "")[-300:])
    text = out_text or ""
    cost = None
    try:
        data = json.loads(text)
        if isinstance(data, dict) and isinstance(data.get("result"), str):
            text = data["result"]
            cost = data.get("total_cost_usd")
    except ValueError:
        pass
    parsed = critique.parse_critic_output(text)
    if parsed is not None and cost is not None:
        parsed["cost_usd"] = float(cost)
    return parsed


def _evaluate_run(user_id: int, conversation_id: int, target: TargetConfig, question: str, brief: Dict[str, Any], plan: Dict[str, Any], tr: "_Translator",
                  answer: str, stopped: Optional[str], partial: bool, message_id: int, elapsed: float, usage: Dict[str, Any], cost: Any, crit: Dict[str, Any],
                  mem_block: Dict[str, Any], rollover_reason: Optional[str], modes: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """The eval row, the trace, the links and the knowledge trust for one answer. Returns the grade (None when the
    answer was not checked: Thinking off)."""
    from . import evaluation, harness, knowledge, sqlintel
    findings = crit.get("findings") or []
    work = plan.get("work") or {}
    coverage = None
    if work.get("asks"):
        try:
            coverage = _coverage(work, tr, answer)["coverage"]
        except Exception:  # noqa: BLE001
            coverage = None
    used_tables: List[str] = []
    for q in tr.sql_log:
        if q.get("status") in (None, "OK") and q.get("sql"):
            try:
                used_tables += [knowledge._norm_table(target, x) for x in sqlintel.lineage(str(q["sql"])).get("sources") or []]
            except Exception:  # noqa: BLE001
                pass
    used_tables = [t for t in dict.fromkeys(used_tables) if t]
    qa = sum(len(q.get("questions") or []) for q in tr.questions)
    qans = sum(len(q.get("answers") or []) for q in tr.questions if q.get("status") == "answered")
    from . import __version__ as _app_version
    metrics = {"app_version": _app_version, "prompt_version": brief.get("prompt_version"), "profile": plan.get("profile"), "coverage": coverage,
               "critic_score": crit.get("critic_score"), "repaired": bool(crit.get("repaired")), "tool_calls": tr.tool_calls, "elapsed_sec": round(elapsed),
               "cost_usd": cost, "guard_blocked": tr.trace.guard_blocked(), "budget_fit": (round(tr.tool_calls / float(plan["max_turns"]), 2) if plan.get("max_turns") else None),
               "discover_hit": tr.trace.discover_hit(used_tables), "questions_asked": qa, "questions_answered": qans,
               "memory_resumed": bool((mem_block or {}).get("continuation")), "memory_reused": tr.trace.reused() + len([d for d in (mem_block or {}).get("decisions") or [] if not d.get("stale")]),
               "stopped": bool(stopped or partial), "thinking": (modes or {}).get("thinking"), "memory": (modes or {}).get("memory")}
    grade = evaluation.record(message_id, conversation_id, user_id, target, metrics, findings)
    harness.save_trace(message_id, tr.trace)
    pairs = [("message", message_id, "query", qid, "ran") for qid in tr.trace.query_ids()]
    for q in tr.sql_log:
        if q.get("dataset") and q.get("query_id") is not None:
            pairs.append(("query", int(q["query_id"]), "message", message_id, "extracted"))     # datasets have names, not ids: the query row IS the recipe
    for d in (mem_block or {}).get("decisions") or []:
        if d.get("decision_id") and not d.get("stale"):
            pairs.append(("decision", int(d["decision_id"]), "message", message_id, "applied"))
    evaluation.link(pairs)
    mem_mode = (modes or {}).get("memory") or "learn"
    if grade and used_tables and not stopped and mem_mode != "off":   # v7.5: Memory off leaves the database's knowledge alone too
        if grade in ("A", "B") and not any(f["severity"] == "block" and not f.get("fixed") for f in findings):
            knowledge.outcome(target, used_tables, True)
        elif grade == "D" and (int(metrics.get("guard_blocked") or 0) or (coverage is not None and float(coverage) < 0.5)):
            # v7.5: a D earned by the critics alone no longer demotes the tables for everyone -- a noisy critic must not
            # shape discovery; the person's thumbs-down or correction does that (evaluation.set_feedback)
            knowledge.outcome(target, used_tables, False)
    if grade and mem_mode != "off":
        knowledge.set_answer_grade(target, question, grade)
    return grade


def _apply_skill(brief: Dict[str, Any], question: str, user_id: int, target: TargetConfig, explicit: Optional[Dict[str, Any]]) -> str:
    """v7.3: when the message invokes a skill (or stack), compile it into the brief: the skill's steps are the work
    plan, its step kinds choose the playbooks, its decisions join the decisions in force. Returns the rendered block."""
    from . import playbooks
    from .skills import invoke as _inv
    inv = _inv.detect(question, user_id, target, explicit=explicit)
    if not inv:
        m = _inv._SLASH.match(question or "")
        if m and not (explicit or {}).get("none"):
            brief["skill_problem"] = f"No skill /{m.group(1).lower()} on this database (it runs as a plain question)"
        return ""
    if inv.get("confirm") and not explicit:
        # v7.6: a phrase, a trigger or a prefix slash is a guess -- ask before spending anything; the person's exact slash
        # or an explicit run from the library still starts at once
        sk = inv["skill"]
        brief["skill_confirm"] = {"skill_id": int(sk["skill_id"]), "name": sk["name"], "kind": sk["definition"].get("kind") or "skill", "slug": sk["slug"],
                                  "values": inv.get("values_given") or {}, "mode": inv["mode"], "question": question}
        return ""
    compiled = _inv.compile(inv["skill"], inv["values_given"], user_id, target, inv.get("rest") or "")
    brief["skill"] = compiled
    brief["skill_view"] = _inv.brief_view(compiled)
    _skill_constraints(brief, compiled)
    kinds = list(dict.fromkeys(st["kind"] for st in compiled["steps"]))
    brief["task_types"] = kinds or brief.get("task_types") or ["analysis"]
    brief["playbooks"] = playbooks.select(brief["task_types"], bool(brief.get("documents")), generic=False, multi=len(compiled["steps"]) > 1)
    req = brief.get("request") or {}
    brief["request"] = {**req, "asks": [], "work": {}, "engine_briefs": [], "questions": [], "multi": False, "summary": f"skill {compiled['name']}"}
    if brief.get("understanding"):
        brief["understanding"]["mode"] = "explicit"
    return _inv.render(compiled)


def _skill_constraints(brief: Dict[str, Any], compiled: Dict[str, Any]) -> None:
    """v7.6: the compiled inputs become the critique's constraints, so the SQL critic checks the month/window the skill
    was run FOR (not whatever the typed sentence happened to mention): a month -> dates mentioned and a window; a window
    -> time window; top_n -> top_n; a table -> tables named."""
    cons = dict(brief.get("constraints") or {})
    types = {p["name"]: p.get("type") for p in compiled.get("params") or []}
    for k, v in (compiled.get("values") or {}).items():
        t = types.get(k)
        if v in (None, ""):
            continue
        if t == "month":
            cons["dates_mentioned"] = list(dict.fromkeys(list(cons.get("dates_mentioned") or []) + [str(v)]))[:6]
        elif t == "date":
            cons["dates_mentioned"] = list(dict.fromkeys(list(cons.get("dates_mentioned") or []) + [str(v)]))[:6]
        elif t == "window":
            cons["time_window"] = list(dict.fromkeys(list(cons.get("time_window") or []) + [str(v)]))[:3]
        elif t == "number" and k in ("top_n", "n", "limit"):
            cons["top_n"] = v
        elif t == "table":
            cons["tables_named"] = list(dict.fromkeys(list(cons.get("tables_named") or []) + [str(v).upper()]))[:20]
    brief["constraints"] = cons


def _apply_continuation(brief: Dict[str, Any], mem: Dict[str, Any]) -> None:
    """A continuation of a stopped run works on the asks that run left undone (plus the new instruction, if any):
    the plan's work list becomes those asks, so the curation audit and the next checkpoint measure the right thing."""
    cont = mem.get("continuation")
    cp = mem.get("checkpoint") or {}
    if not cont or not cp.get("asks"):
        return
    left = [a for a in cp["asks"] if a.get("status") != "done"]
    if not left:
        return
    asks = [{"n": a["n"], "kind": a["kind"], "engine": a.get("engine") or a["kind"], "text": a.get("text", ""), "expects": a.get("expects") or ["text"],
             **({"edit": a["edit"]} if a.get("edit") else {})} for a in left]
    if cont["mode"] in ("additional", "continue_with"):
        # the message's own asks come after the leftover ones ("also add a chart"; "continue, and export to PDF")
        own = ((brief.get("plan") or {}).get("work") or {}).get("asks") or []
        base = max(a["n"] for a in asks)
        for i, a in enumerate(own, 1):
            asks.append({**a, "n": base + i})
    plan = brief.setdefault("plan", {})
    plan["work"] = {"asks": asks, "order": [[str(a["n"])] for a in asks], "multi": len(asks) > 1, "continuation": cont["mode"]}
    # a continuation keeps the earlier run's profile budget (it was sized for the whole request)
    plan["max_turns"] = max(int(plan.get("max_turns") or 60), 60)


def _remember_run(user_id: int, conversation_id: int, target: TargetConfig, question: str, brief: Dict[str, Any], plan: Dict[str, Any],
                  tr: "_Translator", answer: str, stopped: Optional[str], partial: bool, message_id: int, elapsed: float,
                  answers: Optional[Dict[str, Any]], rollover_reason: Optional[str], old_session_id: Optional[str], new_session_id: str,
                  learn: bool = True) -> None:
    """What one finished (or stopped) run leaves in memory. Every step is independent and best effort.
    learn=False (Memory: use): this chat keeps its own state (checkpoint, its decisions, its summary, the rollover
    note) but nothing crosses into other chats or the person's defaults (preferences, recall index, answer memory)."""
    from . import datasets, knowledge as _kn, memory as _mem
    work = plan.get("work") or {}
    # 1. checkpoint with the assistant message (always: a finished run is a non-resumable checkpoint, which clears the previous one)
    try:
        aud = _coverage(work, tr, answer) if work.get("asks") else None
        decs = [d for d in (brief.get("memory_block") or {}).get("decisions") or [] if not d.get("stale")]
        try:
            ds = datasets.brief_list(user_id, conversation_id)
        except Exception:  # noqa: BLE001
            ds = []
        produced = {"charts": len(tr.charts), "visuals": len(tr.visuals), "dashboards": tr.dashboards, "reports": tr.reports, "files": tr.files, "diagrams": len(tr.diagrams)}
        cp = _mem.build_checkpoint(work, aud, produced, stopped or ("incomplete" if partial else None), ds, decs, elapsed, tr.last_tool)
        _mem.save_checkpoint(message_id, cp)
    except Exception as exc:  # noqa: BLE001
        log.info("checkpoint skipped: %s", exc)
    # 2. decisions: answered clarification questions and rules stated in the message
    try:
        if answers and answers.get("answers"):
            _mem.decisions_from_answers(user_id, conversation_id, target, answers, message_id)
        # v7.5: answers given while the agent waited (ask_user) used to stay in the run and were asked again next turn
        for qs in tr.questions:
            if qs.get("status") == "answered" and qs.get("answers"):
                _mem.decisions_from_answers(user_id, conversation_id, target, qs, message_id)
        _mem.decisions_from_text(user_id, conversation_id, target, question, message_id, learn=learn)
    except Exception as exc:  # noqa: BLE001
        log.info("decisions skipped: %s", exc)
    # 3. this person's usual: the constraints of the request
    try:
        if learn:
            _mem.learn_preferences(user_id, conversation_id, brief.get("constraints") or {})
    except Exception as exc:  # noqa: BLE001
        log.info("preferences skipped: %s", exc)
    # 4. rolling summary (cheap, deterministic) and the term index for recall
    try:
        summ = _mem.build_summary(user_id, conversation_id, target)
        _mem.save_summary(conversation_id, summ)
        if learn:
            titles = [str(f.get("title") or f.get("file_name") or "") for f in tr.files] + [str(r.get("title") or "") for r in tr.reports] + [str(d.get("title") or "") for d in tr.dashboards]
            _mem.index_conversation(user_id, conversation_id, [question] + titles + [answer[:600]])
    except Exception as exc:  # noqa: BLE001
        log.info("summary / index skipped: %s", exc)
    # 5. answer memory: a complete run that queried the database remembers how the question was answered
    try:
        if learn and tr.ok_sqls and not partial and not stopped and answer.strip():
            first_line = next((ln.strip() for ln in answer.splitlines() if ln.strip() and not ln.strip().startswith("#")), "")
            _kn.learn_answer(target, question, tr.ok_sqls, first_line)
    except Exception as exc:  # noqa: BLE001
        log.info("answer memory skipped: %s", exc)
    # 6. rollover bookkeeping: the new session answered, the old transcript can go
    if rollover_reason:
        try:
            _mem.note_rollover(user_id, conversation_id, old_session_id, new_session_id)
        except Exception as exc:  # noqa: BLE001
            log.info("rollover note skipped: %s", exc)


def _message_count(conversation_id: int) -> int:
    try:
        with db.app_conn() as conn:
            row = db.fetch_one(conn, "SELECT COUNT(*) AS n FROM daa_messages WHERE conversation_id = :c", {"c": conversation_id})
            return int(row["n"]) if row else 0
    except Exception:  # noqa: BLE001
        return 0


def _maybe_title(conversation_id: int, question: str, skill: Optional[Dict[str, Any]] = None) -> None:
    """Cheap, local title: the first 60 characters of the first question. No extra Claude call. v7.7: a chat started
    by an explicit skill / stack run is titled by the skill's name and inputs ("DQ pack · month 2026-08") rather than
    the slash line."""
    with db.app_conn() as conn:
        row = db.fetch_one(conn, "SELECT title FROM daa_conversations WHERE conversation_id = :c", {"c": conversation_id})
        if row and not row["title"]:
            title = re.sub(r"\s+", " ", question).strip()[:60]
            if skill and skill.get("skill_id") and not skill.get("none"):
                try:
                    from .skills import store as _store
                    sk = _store.get(int(skill["skill_id"]))
                    if sk:
                        vals = " ".join(f"{k} {v}" for k, v in (skill.get("params") or {}).items() if v not in (None, ""))
                        title = (f"{sk['name']}" + (f" · {vals}" if vals else ""))[:60]
                except Exception:  # noqa: BLE001
                    pass
            db.execute(conn, "UPDATE daa_conversations SET title = :t WHERE conversation_id = :c",
                       {"t": title, "c": conversation_id})


# --------------------------------------------------------------------------- #
# Token validation (used when a user pastes a token)
# --------------------------------------------------------------------------- #

def validate_token_live(user_id: int, token: str) -> Dict[str, Any]:
    """Make the cheapest possible Claude call with this token. Returns {'ok': bool, 'detail': str}."""
    s = get_config().settings
    env = _child_env(token, user_id)
    cmd = [claude_binary(), "-p", "Reply with the single word OK", "--output-format", "json",
           "--tools", "", "--strict-mcp-config", "--max-turns", "1", "--model", "haiku",
           "--permission-mode", "dontAsk", "--permission-prompts", "none", "--no-session-persistence"]
    try:
        cp = subprocess.run(cmd, env=env, cwd=os.path.join(user_config_dir(user_id), "work"),
                            capture_output=True, text=True, timeout=90)
    except subprocess.TimeoutExpired:
        return {"ok": False, "detail": "Claude did not answer within 90 seconds"}
    except RunnerError as exc:
        return {"ok": False, "detail": str(exc)}
    out = cp.stdout.strip()
    try:
        res = json.loads(out.splitlines()[-1]) if out else {}
    except json.JSONDecodeError:
        res = {}
    if cp.returncode == 0 and not res.get("is_error"):
        return {"ok": True, "detail": "Token accepted"}
    detail = (res.get("result") if isinstance(res.get("result"), str) else "") or cp.stderr.strip()[-300:] or out[-300:]
    return {"ok": False, "detail": detail or f"claude exited with code {cp.returncode}"}
