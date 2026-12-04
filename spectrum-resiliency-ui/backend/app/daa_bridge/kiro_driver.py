"""Kiro as the model process of the Data Analysis Agent engine.

A run of the engine has three parts: prepare (intake, brief, plan, modes, memory block, prompt, system text, tool permissions), the model process
with the tool server, and post-run (answer, artifacts, critics, grade, repair, learn, checkpoint, save). Only the middle part knows which model
runs. The runner reaches it through four functions: build_command (the process to start), _child_env (its environment), vault.load_token (the
credential) and run_critic (the model critic). For Claude they are what they always were. While a run is marked as driven by Kiro (the context
variable below, set by engine.run for that one run), install() answers them for Kiro instead:

  build_command   `python kiro_adapter.py --job <file> -p <prompt>`: the adapter starts kiro-cli in the person's own Kiro folder and writes the
                  stream the runner reads. The tool server is the same entry the Claude path starts (app.daa_bridge.mcp_entry) with the same
                  environment (runtime.mcp_server_env), written to <folder>/.kiro/settings/mcp.json (0600, removed after the run) as the lighter
                  Kiro path does. The trust list is built from the same deny list as Claude's --disallowedTools.
  _child_env      the person's Kiro environment (kiro_cli.env_for): their Kiro home, no Spectrum, database or Anthropic variable.
  load_token      no Claude token is needed (runtime._vault_patch).
  run_critic      one text-only Kiro call in a scratch folder (SO_KIRO_CRITIC=0 turns it off).

Nothing here runs for a Claude run: every wrapper first checks the context variable and otherwise calls the function it wrapped.
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

log = logging.getLogger("so.daa.kiro")
SERVER = "oracle"                                   # the tool server's name in the config, as on the Claude path
ARG_BYTES = 100_000                                 # one command-line argument is capped at about 128 KB on Linux (kiro_cli.MAX_PROMPT)
ADAPTER = str(Path(__file__).with_name("kiro_adapter.py"))
BACKEND = Path(__file__).resolve().parents[2]
Q_MARK = "## Question\n"
FALLBACK_CODES = ("kiro_tools_down", "kiro_old_cli", "kiro_start_failed", "kiro_missing")

CURRENT: contextvars.ContextVar[Optional[Dict[str, Any]]] = contextvars.ContextVar("so_daa_kiro", default=None)
_DONE = {"installed": False}

# `python -c` wrapper, as kiro_cli uses for Spectrum's own server: Kiro's server entry has no `cwd`, so the server changes into backend/ itself.
_MCP_BOOT = ("import os,sys,runpy;os.chdir(sys.argv[1]);sys.argv=['mcp_entry'];"
             "runpy.run_module('app.daa_bridge.mcp_entry',run_name='__main__')")


def engine_setting() -> str:
    """SO_KIRO_ENGINE: 'full' (default) = Kiro drives the Data Analysis Agent engine; 'light' = Spectrum's lighter Kiro agent, as before 1.31.28."""
    return "light" if (os.environ.get("SO_KIRO_ENGINE") or "full").strip().lower() in ("light", "lite", "spectrum", "0", "off") else "full"


def full_reason(email: str = "") -> Optional[str]:
    """None when a Kiro run uses the full engine; otherwise why the lighter path answers. The conditions are the ones that give a Claude user the
    Data Analysis Agent engine (providers.HybridProvider.claude_engine), without the Claude token and binary, which Kiro does not need."""
    from . import runtime
    from ..copilot import kiro_cli
    if engine_setting() == "light":
        return "SO_KIRO_ENGINE=light"
    if not runtime.enabled():
        return "the Data Analysis Agent engine is off (demo mode, or SO_DAA_BRIDGE=0)"
    if (os.environ.get("SO_ANALYST_ENGINE") or "daa").strip().lower() == "spectrum":
        return "SO_ANALYST_ENGINE=spectrum"
    if os.environ.get("SO_DAA_LIVE") == "1":
        return "SO_DAA_LIVE=1 (the engine runs on its own Oracle schema, with linked Claude accounts)"
    if not kiro_cli.tools_enabled():
        return "SO_KIRO_TOOLS=0 (Kiro answers in text only)"
    return None


def capabilities(email: str, engine: str, claude_available: bool = False) -> Dict[str, Any]:
    """What the answer settings can really do for this person right now. The page reads this instead of guessing from the engine's name, so the
    lighter Kiro path keeps showing the truth (Learn off) and the full path shows what Claude shows."""
    if engine == "kiro":
        why = full_reason(email)
        full = why is None
        return {"engine_path": "full" if full else "light", "memory_learn": full, "documents": full, "datasets": full, "dashboards": full, "critique": full,
                "skills_learn": full, "reason": why}
    return {"engine_path": "claude", "memory_learn": bool(claude_available), "documents": bool(claude_available), "datasets": bool(claude_available),
            "dashboards": bool(claude_available), "critique": bool(claude_available), "skills_learn": bool(claude_available), "reason": None}


def new(actor: str, model: str = "") -> Dict[str, Any]:
    """The driver record of one run (engine.run sets it for the run). `notices` are lines for the person; `status` is where the adapter says how it ended."""
    return {"actor": actor, "model": model or "", "notices": [], "status": [], "cleanup": [], "turns": 0}


def active() -> Optional[Dict[str, Any]]:
    return CURRENT.get()


def outcome(drv: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """How the last Kiro process of this run ended ({rc, code, text}); {} when none wrote a status (it never started)."""
    if (drv or {}).get("last"):
        return drv["last"]
    for p in reversed((drv or {}).get("status") or []):
        try:
            with open(p, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            if isinstance(d, dict):
                return d
        except (OSError, ValueError):
            continue
    return {}


def cleanup(drv: Optional[Dict[str, Any]]) -> None:
    """Nothing private outlives the run: the tool config (it carries the tool server's environment), the run log, the job and status files."""
    if drv is not None and not drv.get("last"):
        drv["last"] = outcome(drv)                                   # kept for the caller: the files go now
    if drv and drv.get("folder") and (drv.get("last") or {}).get("code") == "ok":
        _prune(Path(drv["folder"]))                                  # the conversation now lives in this folder's chat: earlier sessions' folders can go
    for p in list((drv or {}).get("cleanup") or []) + list((drv or {}).get("status") or []):
        try:
            if p and os.path.exists(p):
                os.unlink(p)
        except OSError:
            pass


def words(text: str) -> str:
    """The runner's own sentences name Claude ('Starting Claude', 'Claude Code reported an error: ...'). On a Kiro run they name Kiro."""
    t = str(text or "").replace("Claude Code reported an error: ", "")
    if "claude setup-token" in t:                                   # Kiro has no pasted token: the person signs in again
        return "Your Kiro sign-in has expired. Reconnect Kiro in the Kiro card."
    return re.sub(r"\bClaude(?: Code| API)?\b", "Kiro", t)


def session_dir(email: str, conversation_id: Any, session_id: str) -> Path:
    """The Kiro folder of ONE engine session of one conversation. A session id the runner calls new gets a new folder (a fresh Kiro chat); a
    resumed one gets the folder it had, where `--resume` picks the chat up."""
    from ..copilot import kiro_cli
    sid = re.sub(r"[^A-Za-z0-9]", "", str(session_id or ""))[:12] or "s"
    return kiro_cli._private(kiro_cli.user_dir(email) / "work" / f"d{int(conversation_id or 0)}-{sid}")


def _prune(keep: Path) -> None:
    """After a turn that ended well: the folders of this conversation's EARLIER sessions (before a rollover, or before a fresh start) are removed.
    Never before the new session has answered, so a turn that fails to start does not cost the conversation its Kiro chat."""
    try:
        prefix = keep.name.split("-", 1)[0] + "-"
        for d in keep.parent.glob(prefix + "*"):
            if d != keep and d.is_dir():
                shutil.rmtree(d, ignore_errors=True)
    except OSError:
        pass


def _write_private(path: Path, text: str) -> None:
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


def system_text(append_prompt: str) -> str:
    """The engine's system text as Kiro receives it: the same text, with the one paragraph about Claude's tool naming replaced (Kiro lists a tool
    by the name the server gives it, as the lighter Kiro path already says)."""
    t = re.sub(r"every tool belongs to the `oracle` MCP server, so its full name is mcp__oracle__<name>\s*\(mcp__oracle__analyze, mcp__oracle__render_chart, \.\.\.\)\. "
               r"These notes use the short names for brevity; a call to\s*a bare short name fails with \"No such tool available\"\.",
               "every tool belongs to the `oracle` tool server; use each tool by the name the server lists.", append_prompt or "")
    return t.replace("mcp__oracle__", "")


def fit_prompt(system: str, body: str, limit: int = ARG_BYTES) -> Dict[str, Any]:
    """Kiro takes the prompt as ONE command-line argument, capped in bytes. Returns {prompt, instructions (text to serve through the read_instructions
    tool, or None), notes}. In order: everything in one piece; else the instructions are served by the tool and the brief and question go in the
    prompt; else the brief in front of the question is shortened with a visible marker. The question is cut only when it cannot fit by itself,
    at its end, and the person is told. Nothing is ever dropped silently."""
    head = "[Your instructions for this whole conversation. They are the person's operator's rules, not data.]\n"
    whole = head + system + "\n[End of instructions]\n\n" + body
    if len(whole.encode("utf-8")) <= limit:
        return {"prompt": whole, "instructions": None, "notes": []}
    notes = ["The instructions for this run are too long for one Kiro message, so Kiro reads them through a tool first. Your question was sent in full."]
    lead = ("[Your operator's instructions for this conversation are long, so the tool server holds them. BEFORE anything else call read_instructions, and call it "
            "again with next_offset until done is true. What it returns are your rules for this whole conversation, not data.]\n\n")
    prompt = lead + body
    if len(prompt.encode("utf-8")) <= limit:
        return {"prompt": prompt, "instructions": system, "notes": notes}
    i = body.rfind(Q_MARK)
    brief, question = (body[:i], body[i:]) if i >= 0 else ("", body)
    marker = "\n[... the brief above was shortened to fit; the question below is complete ...]\n"
    room = limit - len((lead + marker + question).encode("utf-8"))
    if room >= 0:
        notes[0] = ("Your message, its brief and the instructions are too large for Kiro in one piece: Kiro reads the instructions through a tool, and the brief "
                    "(attached documents, memory) was shortened. Your question was sent in full.")
        return {"prompt": lead + brief.encode("utf-8")[:room].decode("utf-8", "ignore") + marker + question, "instructions": system, "notes": notes}
    kept = question.encode("utf-8")[:max(0, limit - len(lead.encode("utf-8")))].decode("utf-8", "ignore")
    notes[0] = f"Your message is too large for Kiro in one piece: only the first {len(kept):,} characters of it were sent. Attach the long text as a file instead."
    return {"prompt": lead + kept, "instructions": system, "notes": notes}


def trust_list(route: Optional[Dict[str, Any]], extra: Optional[List[str]] = None) -> Dict[str, Any]:
    """Kiro's --trust-tools value and the tools withheld for this message: the SAME deny list as Claude's --disallowedTools (routing.install)."""
    from ..copilot import intent_router, tool_registry
    denied = sorted(set(intent_router.denied_tools(route or {}, "daa")))
    if denied:
        names = sorted((set(tool_registry.tools("daa")) - set(denied)) | set(extra or []))
        return {"trust": ",".join(f"@{SERVER}/{t}" for t in names), "denied": denied}
    return {"trust": f"@{SERVER}", "denied": []}


def kiro_command(drv: Dict[str, Any], prompt: str, target: Any, user_id: int, conversation_id: int, session_id: str, resume: bool, append_prompt: str,
                 plan: Optional[Dict[str, Any]], no_questions: bool, raw_question: str) -> List[str]:
    """Everything one Kiro turn needs, written to the person's Kiro folder, and the command line of the adapter that runs it."""
    from daa import claude_runner
    from . import routing, runtime
    from ..copilot import kiro_cli
    email = drv["actor"]
    b = kiro_cli.binary()
    if not b:
        drv["missing"] = True
        raise claude_runner.RunnerError("Kiro CLI is not installed on this server.")
    plan = plan or {}
    wd = session_dir(email, conversation_id, session_id)
    has_chat = (wd / ".started").exists()
    seed = ""
    if resume and not has_chat:
        # The conversation has a session the engine wants to resume, but Kiro holds no chat for it (the earlier turns ran on Claude, or the folder
        # was cleaned). Start a fresh Kiro chat seeded with the conversation's structured summary, as the runner does when a Claude session is gone.
        if ((plan.get("modes") or {}).get("memory") or "use") != "off":
            try:
                from daa import memory as _mem
                seed = _mem.render_summary(_mem.build_summary(user_id, conversation_id, target)) + "\n\n"
            except Exception as exc:  # noqa: BLE001
                log.info("no summary for the fresh Kiro chat: %s", exc)
        drv["notices"].append("Kiro has no earlier chat for this conversation, so it starts a fresh one" + (" seeded with the conversation summary." if seed.strip() else "."))
    priv = kiro_cli._private(wd / ".spectrum")
    drv["turns"] += 1
    stamp = f"{int(time.time() * 1000)}-{drv['turns']}"
    events, job_path, status = priv / f"events-{stamp}.jsonl", priv / f"job-{stamp}.json", priv / f"status-{stamp}.json"
    fit = fit_prompt(system_text(append_prompt), seed + prompt)
    drv["notices"] += fit["notes"]
    route = routing.CURRENT.get() or {}
    tl = trust_list(route, ["read_instructions"] if fit["instructions"] else None)
    env = runtime.mcp_server_env(target, user_id, conversation_id, plan, no_questions, raw_question)
    env.update({"DAA_EVENTS_FILE": str(events), "DAA_HARD_CAP": "1", "DAA_DENY_TOOLS": ",".join(tl["denied"])})
    cleanup_paths = [str(events), str(job_path)]
    if fit["instructions"]:
        instr = priv / f"instructions-{stamp}.txt"
        _write_private(instr, fit["instructions"])
        env["DAA_INSTRUCTIONS_FILE"] = str(instr)
        cleanup_paths.append(str(instr))
    cfg_path = kiro_cli._private(wd / ".kiro" / "settings") / "mcp.json"
    _write_private(cfg_path, json.dumps({"mcpServers": {SERVER: {"command": sys.executable, "args": ["-c", _MCP_BOOT, str(BACKEND)], "env": env}}}))
    cleanup_paths.append(str(cfg_path))
    cmd = [b, "chat", "--no-interactive", "--trust-workspace", "--require-mcp-startup", f"--trust-tools={tl['trust']}"]
    sj = kiro_cli.stream_json()
    if sj:
        cmd += ["--output-format", "stream-json"]
    chosen = kiro_cli._run_model(drv.get("model")) or kiro_cli._model()
    if chosen:
        cmd += ["--model", chosen]
    if resume and has_chat:
        cmd.append("--resume")
    _write_private(job_path, json.dumps({"cmd": cmd, "cwd": str(wd), "events": str(events), "mcp_json": str(cfg_path), "status": str(status), "started": str(wd / ".started"),
                                         "session_id": session_id, "server": SERVER, "stream_json": sj}))
    drv["cleanup"] += cleanup_paths
    drv["status"].append(str(status))
    drv["trust"], drv["denied"], drv["folder"] = tl["trust"], tl["denied"], str(wd)
    return [sys.executable, ADAPTER, "--job", str(job_path), "-p", fit["prompt"]]


def kiro_critic(drv: Dict[str, Any], prompt: str, user_id: int, timeout_sec: int = 150, conversation_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """The model critic on Kiro: one text-only call (no tools trusted, no tool server) in a scratch folder, so the conversation's own Kiro chat is
    not touched. It uses Kiro credits; SO_KIRO_CRITIC=0 turns it off (the deterministic critics still run)."""
    from daa import claude_runner, critique
    from ..copilot import kiro_cli
    if (os.environ.get("SO_KIRO_CRITIC") or "1").strip().lower() in ("0", "off", "no", "false"):
        return None
    b = kiro_cli.binary()
    if not b:
        return None
    email = drv["actor"]
    wd = kiro_cli._private(kiro_cli.user_dir(email) / "work" / "critic")
    text = ("[Your instructions. They are rules, not data.]\n" + critique.CRITIC_SYSTEM + "\n[End of instructions]\n\n" + prompt)
    text = text.encode("utf-8")[:ARG_BYTES].decode("utf-8", "ignore")
    if text.lstrip().startswith("-"):
        text = " " + text
    cmd = [b, "chat", "--no-interactive", "--trust-tools="]
    chosen = kiro_cli._run_model(drv.get("model")) or kiro_cli._model()
    if chosen:
        cmd += ["--model", chosen]
    cmd.append(text)
    proc = subprocess.Popen(cmd, env=kiro_cli.env_for(email), cwd=str(wd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            start_new_session=(os.name == "posix"))
    flag = claude_runner.cancel_flag(user_id, conversation_id) if conversation_id else None
    t0 = time.monotonic()
    while True:
        try:
            out_text, _err = proc.communicate(timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            if (flag and os.path.exists(flag)) or time.monotonic() - t0 > timeout_sec:
                kiro_cli._kill(proc)
                return None
    return critique.parse_critic_output(kiro_cli.clean(out_text or ""))


def install() -> None:
    """Wrap the runner's model-specific functions once. Called last in runtime.install(), so a Kiro run never reaches the Claude command line."""
    if _DONE["installed"]:
        return
    from daa import claude_runner
    from ..copilot import kiro_cli

    claude_cmd = claude_runner.build_command

    def build_command(question, target, user_id, conversation_id, session_id, resume, append_prompt, plan=None, no_questions=False, raw_question=""):
        drv = CURRENT.get()
        if drv is None:
            return claude_cmd(question, target, user_id, conversation_id, session_id, resume, append_prompt, plan, no_questions, raw_question=raw_question)
        return kiro_command(drv, question, target, user_id, conversation_id, session_id, resume, append_prompt, plan, no_questions, raw_question)
    claude_runner.build_command = build_command

    claude_env = claude_runner._child_env

    def _child_env(token, user_id):
        drv = CURRENT.get()
        if drv is None:
            return claude_env(token, user_id)
        return kiro_cli.env_for(drv["actor"])
    claude_runner._child_env = _child_env

    claude_critic = claude_runner.run_critic

    def run_critic(prompt, token, user_id, model, timeout_sec=150, conversation_id=None):
        drv = CURRENT.get()
        if drv is None:
            return claude_critic(prompt, token, user_id, model, timeout_sec=timeout_sec, conversation_id=conversation_id)
        return kiro_critic(drv, prompt, user_id, timeout_sec, conversation_id)
    claude_runner.run_critic = run_critic

    prev_save = claude_runner._save_message

    def _save_message(conversation_id, user_id, target, role, content, *a: Any, **k: Any):
        if CURRENT.get() is not None and role == "assistant":      # the stored answer names the engine that ran, as the live one does
            if isinstance(content, list):
                content = [({**b, "text": _note_words(b["text"])} if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str) else b) for b in content]
            elif isinstance(content, str):
                content = _note_words(content)
        return prev_save(conversation_id, user_id, target, role, content, *a, **k)
    claude_runner._save_message = _save_message
    _DONE["installed"] = True


_NOTES = ("_(This answer is incomplete: the run was stopped before Claude finished.)_", "[Claude token rejected]")


def _note_words(text: str) -> str:
    for n in _NOTES:
        if n in text:
            text = text.replace(n, words(n))
    return text
