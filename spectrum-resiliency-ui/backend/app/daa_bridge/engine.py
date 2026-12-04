"""
Spectrum's Analyst on the Data Analysis Agent's engine.

run() drives daa.claude_runner.run_question as the signed-in person (their own Claude token, a DAA conversation linked to the
Spectrum chat, the Spectrum connection as the target) and translates the DAA's events into the events the Spectrum chat renders:

  DAA event                        Spectrum event
  status / brief                   status / plan
  text, replace_answer             text, replace_text
  tool_call, tool_result           tool_start, tool_result (+ the SQL, rows and Q-id of a run_query)
  extract / analyze                dataset
  render_chart / build_visual      chart (the DAA's own chart spec, drawn with the DAA's ECharts renderer)
  build_visual / build_dashboard   visual (an HTML page shown in a sandboxed frame)
  create_file / build_report ...   file (a download card)
  render_diagram / erd_diagram     diagram (Mermaid)
  ask_user                         questions
  done                             done (cost, tokens)
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Callable, Dict, Iterator, List, Optional

log = logging.getLogger("so.daa.engine")
API = "/api/v1/copilot/daa"


def file_card(f: Dict[str, Any]) -> Dict[str, Any]:
    fid = f.get("file_id")
    card = {"report_id": f"daa-{fid}", "title": f.get("file_name") or f"file {fid}", "format": str(f.get("kind") or "").lower(), "bytes": f.get("size_bytes"),
            "url": f"{API}/files/{fid}", "file_id": fid, "previewable": str(f.get("kind") or "").lower() in ("html", "svg", "png", "jpg", "jpeg"),
            "origin": "agent"}                                            # the agent built it with a tool (the card says so; an export of the answer says 'made from this answer')
    man = f.get("manifest")
    if isinstance(man, dict) and man.get("warnings"):
        card["warnings"] = [str(w)[:300] for w in man["warnings"][:3]]
    return card


def visual_card(v: Dict[str, Any], f: Optional[Dict[str, Any]], kind: str = "visual") -> Dict[str, Any]:
    fid = (f or {}).get("file_id") or v.get("file_id")
    return {"kind": kind, "title": v.get("title") or (f or {}).get("file_name") or "Visual", "height": int(v.get("height") or 480), "file_id": fid,
            "preview_url": f"{API}/files/{fid}/preview-url", "download_url": f"{API}/files/{fid}", "route": v.get("route"), "template": v.get("template"),
            "version": v.get("version"), "panels": v.get("panels"), "kpis": v.get("kpis")}


def query_card(q: Dict[str, Any], target) -> Dict[str, Any]:
    return {"query_id": f"DQ-{q.get('query_id')}" if q.get("query_id") is not None else "DQ-?", "sql": q.get("sql") or "", "columns": q.get("columns") or [],
            "rows": (q.get("rows") or [])[:25], "row_count": q.get("row_count") or 0, "truncated": bool(q.get("truncated")), "elapsed_ms": q.get("elapsed_ms") or 0,
            "env": target.env, "source": f"Oracle (live) · {target.db}", "tables": q.get("tables") or [], "retrieved_at": time.time(), "purpose": q.get("purpose") or "",
            "status": q.get("status")}


def external_query_card(q: Dict[str, Any], target) -> Dict[str, Any]:
    """A read by one of Spectrum's own tools in the DAA run (Jira): shown with its own source, the rows shown and the total, not as an Oracle query."""
    return {"query_id": str(q.get("query_id") or "J-?"), "sql": q.get("sql") or "", "columns": q.get("columns") or [], "rows": [], "row_count": q.get("row_count") or 0,
            "total": q.get("total"), "truncated": bool(q.get("truncated")), "elapsed_ms": q.get("elapsed_ms") or 0, "env": q.get("env") or target.env,
            "source": q.get("source") or "Jira", "tables": q.get("tables") or ["JIRA"], "retrieved_at": q.get("retrieved_at") or time.time(), "purpose": q.get("purpose") or "",
            "status": "OK"}


def _not_a_tool(name: Any) -> bool:
    """True for a tool name that exists in neither Spectrum's nor DAA's tool lists (a made-up name), so its failed call is not shown as a step."""
    try:
        from app.copilot import tool_registry
        known = tool_registry.every_tool()
        n = str(name or "")
        return bool(known) and n not in known and n.lower() not in {k.lower() for k in known} and not n.startswith(("Task", "Todo", "Tool", "Web", "mcp__"))
    except Exception:  # noqa: BLE001
        return False


def map_event(ev: Dict[str, Any], target, state: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    from ..copilot import claude_direct
    t = ev.get("type")
    if t == "text":
        state["text"] = True
        yield {"type": "text", "delta": ev.get("delta", "")}
    elif t == "diagram" and isinstance(ev.get("diagram"), dict):
        yield {"type": "diagram", "diagram": ev["diagram"]}
    elif t == "replace_answer":
        yield {"type": "replace_text", "text": ev.get("text", "")}
    elif t == "status":
        yield {"type": "status", "text": ev.get("text", ""), "warn": bool(ev.get("warn"))}
    elif t == "brief":
        req = ev.get("request") or {}
        steps = [str(a.get("text") or "")[:160] for a in (req.get("asks") or []) if a.get("text")]
        und = ev.get("understanding") or {}
        if not steps and (und.get("summary") or und.get("intent")):
            steps = [str(und.get("summary") or und.get("intent"))[:160]]
        if steps:
            yield {"type": "plan", "steps": steps, "assumptions": [], "intent": ", ".join(ev.get("task_types") or [])[:80], "provider": "daa"}
        if ev.get("plan"):
            yield {"type": "status", "text": f"Plan: {ev['plan']}"}
    elif t == "tool_call":
        name = ev.get("name") or "tool"
        if _not_a_tool(name):                                      # the model invented a tool name: no step, no error line for the person to puzzle over
            state.setdefault("hidden_ids", set()).add(ev.get("id"))
            return
        state["calls"] = state.get("calls", 0) + 1
        yield {"type": "tool_start", "id": ev.get("id"), "name": name, "purpose": claude_direct._purpose(name, ev.get("input")), "detail": __import__("app.copilot.step_labels", fromlist=["technical"]).technical(name, ev.get("input"))}
    elif t == "tool_result":
        if ev.get("id") in state.get("hidden_ids", ()):
            return
        out: Dict[str, Any] = {"type": "tool_result", "id": ev.get("id"), "name": ev.get("name"), "ok": bool(ev.get("ok", True)), "ms": 0}
        if ev.get("error"):
            out["error"] = str(ev["error"])[:300]
        if ev.get("summary"):
            out["summary"] = str(ev["summary"])[:300]
        if isinstance(ev.get("query"), dict):
            q = query_card(ev["query"], target)
            out["query"] = q
            if q.get("status") not in (None, "OK"):
                out["ok"] = False
                out["error"] = str(ev["query"].get("error") or q.get("status"))[:300]
            else:
                state.setdefault("queries", []).append(q)
        elif isinstance(ev.get("external_query"), dict):
            q = external_query_card(ev["external_query"], target)
            out["query"] = q
            state.setdefault("queries", []).append(q)
        if isinstance(ev.get("external_queries"), list):               # the ETL lineage tools: several repository queries behind one tool call
            cards = [external_query_card(q, target) for q in ev["external_queries"] if isinstance(q, dict)]
            seen_q = {c.get("query_id") for c in state.get("queries", [])}
            state.setdefault("queries", []).extend(c for c in cards if c.get("query_id") not in seen_q)
            out["query_ids"] = [c["query_id"] for c in cards]
            if cards and "query" not in out:
                out["query"] = cards[0]
        if ev.get("mcp_down") and not state.get("mcp_down"):
            state["mcp_down"] = True
            yield {"type": "notice", "level": "warn", "code": "tools_disconnected",
                   "text": "A tool connection dropped during this run, so some steps may be missing. Press Retry to run the request again with fresh tools."}
        yield out
        if isinstance(ev.get("dataset"), dict):
            yield {"type": "dataset", "dataset": ev["dataset"]}
        if isinstance(ev.get("chart"), dict):
            yield {"type": "chart", "spec": {**ev["chart"], "engine": "daa"}}
        if isinstance(ev.get("diagram"), dict):
            yield {"type": "diagram", "diagram": ev["diagram"]}
        files = [f for f in (ev.get("files") or []) if isinstance(f, dict)]
        if isinstance(ev.get("file"), dict) and ev["file"] not in files:
            files.append(ev["file"])
        main_html = None
        if isinstance(ev.get("visual"), dict):
            main_html = next((f for f in files if str(f.get("kind")).lower() == "html"), files[0] if files else None)
            yield {"type": "visual", "visual": visual_card(ev["visual"], main_html)}
        if isinstance(ev.get("dashboard"), dict):
            main_html = next((f for f in files if str(f.get("kind")).lower() == "html"), files[0] if files else None)
            yield {"type": "visual", "visual": visual_card(ev["dashboard"], main_html, "dashboard")}
        for f in files:
            if main_html is not None and f is main_html and (ev.get("visual") or ev.get("dashboard")):
                continue                                          # the page is shown in its frame; its other files (xlsx, pdf, png) are cards
            card = file_card(f)
            seen_cards = state.setdefault("file_cards", {})                   # one card per file name in a turn: a rebuild replaces the earlier build (v7 then v10 of the same PDF)
            out_ev: Dict[str, Any] = {"type": "file", "file": card}
            prev = seen_cards.get(card["title"])
            if prev and prev != card["report_id"]:
                out_ev["replaces"] = prev
                state["cards"] = [c for c in state.get("cards", []) if c.get("report_id") != prev]
            seen_cards[card["title"]] = card["report_id"]
            state.setdefault("cards", []).append(card)                        # in creation order, for the end-of-run check of what is a deliverable (deliverables.py)
            from ..copilot import deliverables
            if deliverables.is_probe(card["title"]):                          # a trial file (probe.xlsx): no card unless the final answer names it
                state.setdefault("held_cards", {})[card["report_id"]] = out_ev
                continue
            yield out_ev
        if isinstance(ev.get("report"), dict) and ev["report"].get("errors"):
            yield {"type": "status", "text": "Report: " + "; ".join(map(str, ev["report"]["errors"][:3])), "warn": True}
        if isinstance(ev.get("critique"), dict):
            c = ev["critique"]
            yield {"type": "status", "text": f"Critique: {c.get('count', 0)} finding(s)" + (f", {c.get('blocking')} blocking" if c.get("blocking") else "")}
    elif t == "critique":
        yield {"type": "status", "text": f"Checked the answer: grade {ev.get('grade') or '-'}" + (f", {len(ev.get('findings') or [])} finding(s)" if ev.get("findings") else "") + (" (repaired)" if ev.get("repaired") else "")}
        items = [{"critic": f.get("critic"), "severity": f.get("severity"), "code": f.get("code"), "text": str(f.get("text") or "")[:400]} for f in (ev.get("findings") or []) if isinstance(f, dict)][:12]
        if items:                                                          # the findings themselves, shown under the answer
            yield {"type": "findings", "items": items, "summary": ev.get("summary") or "", "grade": ev.get("grade"), "repaired": bool(ev.get("repaired")), "engine": "daa"}
    elif t == "usage":                                                     # what the run used so far: kept for an exit that never reaches `done`
        state["usage"] = ev.get("usage") or state.get("usage") or {}
        yield {"type": "usage", "usage": ev.get("usage") or {}, "cost_usd": ev.get("cost_usd"), "reason": ev.get("reason")}
    elif t == "budget":
        if ev.get("usage"):
            state["usage"] = ev["usage"]
            yield {"type": "usage", "usage": ev["usage"], "cost_usd": None, "reason": "live"}
    elif t == "questions":
        state["questions"] = True
        yield {"type": "questions", "questions": ev}
    elif t == "error":
        yield {"type": "error", "text": str(ev.get("text") or "The run failed")[:400], "code": ev.get("code")}
    elif t == "done":
        state["done"] = ev
        yield {"type": "done", "cost_usd": float(ev.get("cost_usd") or 0), "usage": ev.get("usage") or {}, "elapsed_sec": ev.get("elapsed_sec"), "tools": ev.get("tool_calls"),
               "ended": ev.get("ended") or ("stopped" if ev.get("partial") else "ok"), "usage_from_stream": bool(ev.get("usage_from_stream"))}
    # brief extras, budget, ping, coverage, skills, memory notes: nothing to show


def _settle_files(state: Dict[str, Any], answer: str) -> Iterator[Dict[str, Any]]:
    """At the end of a run: a held trial file the answer names gets its card after all; a file superseded in the run (the answer names a later one of
    the same format and not this one) loses its card. A file the answer names is always shown."""
    from ..copilot import deliverables
    state["files_settled"] = True
    cards = list(state.get("cards") or [])
    held = state.get("held_cards") or {}
    hide = {h["report_id"]: h for h in deliverables.hidden_cards(cards, answer)}
    for rid, ev in held.items():
        if rid not in hide:
            yield ev
    for rid, h in hide.items():
        if rid not in held:
            yield {"type": "file_removed", "report_id": rid, "title": h["title"], "why": h["why"]}
    if hide:
        state["hidden_files"] = [h["title"] for h in hide.values()]


def available(email: str) -> Optional[str]:
    """None when the DAA engine can run for this person, else why not."""
    from . import runtime
    from ..platform import secrets
    from ..copilot import claude_direct
    if not runtime.enabled():
        return "The Data Analysis Agent engine is off (demo mode, or SO_DAA_BRIDGE=0)"
    if not claude_direct.binary():
        return "Claude Code is not installed on this server (SO_CLAUDE_BIN)"
    if not secrets.get(email, "claude"):
        return "Connect your Claude token in Insight Agent → Claude"
    return None


def _paced(gen: Iterator[Dict[str, Any]]) -> Iterator[Optional[Dict[str, Any]]]:
    """The runner's events, with a None every half second while it is quiet (inside a long tool or API call), so Stop is honoured then too and
    not only when the next event happens to arrive. The runner keeps its context variables (the route) on its own thread."""
    import contextvars
    import queue
    import threading
    q: "queue.Queue" = queue.Queue()
    cv = contextvars.copy_context()

    def pump() -> None:
        try:
            for e in gen:
                q.put(("ev", e))
        except BaseException as exc:                                  # noqa: BLE001
            q.put(("err", exc))
        finally:
            q.put(("end", None))
    threading.Thread(target=cv.run, args=(pump,), daemon=True, name="daa-pump").start()
    while True:
        try:
            kind, v = q.get(timeout=0.5)
        except queue.Empty:
            yield None
            continue
        if kind == "end":
            return
        if kind == "err":
            raise v
        yield v


def run(question: str, ctx: Dict[str, Any], cancelled: Callable[[], bool], context_preamble: str = "", driver: Optional[Dict[str, Any]] = None) -> Iterator[Dict[str, Any]]:
    """`driver` is None for Claude (everything below is then exactly the Claude run). A kiro_driver.new(...) record makes Kiro the model process of
    this one run: the same intake, plan, tool server, critics, memory and bookkeeping; only the process that is started differs."""
    if driver is not None:
        yield from _run_kiro(question, ctx, cancelled, context_preamble, driver)
        return
    yield from _run(question, ctx, cancelled, context_preamble)


def _run_kiro(question: str, ctx: Dict[str, Any], cancelled: Callable[[], bool], context_preamble: str, driver: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    """The same run with Kiro as the model process. The driver record is set for this run only; the runner's own sentences that name Claude name Kiro;
    lines the driver has for the person (a fresh chat, a fitted prompt) are shown as they arise; nothing private outlives the run."""
    from . import kiro_driver, runtime
    runtime.install()
    token = kiro_driver.CURRENT.set(driver)
    try:
        for ev in _run(question, ctx, cancelled, context_preamble, modes_extra=({"thinking": str(ctx["thinking"]).lower()} if ctx.get("thinking") else {})):
            while driver["notices"]:
                yield {"type": "status", "text": driver["notices"].pop(0), "warn": True}
            t = ev.get("type")
            if t in ("status", "error") and "Claude" in str(ev.get("text") or ""):
                ev = {**ev, "text": kiro_driver.words(ev["text"])}
            elif t == "text" and "Claude" in str(ev.get("delta") or ""):
                ev = {**ev, "delta": kiro_driver._note_words(ev["delta"])}
            yield ev
    finally:
        try:
            kiro_driver.CURRENT.reset(token)
        except ValueError:                                              # the generator was finished from another context (a closed stream)
            kiro_driver.CURRENT.set(None)
        kiro_driver.cleanup(driver)


def _run(question: str, ctx: Dict[str, Any], cancelled: Callable[[], bool], context_preamble: str = "", modes_extra: Optional[Dict[str, Any]] = None) -> Iterator[Dict[str, Any]]:
    from daa import claude_runner
    from . import runtime
    runtime.install()
    actor = ctx["actor"]
    user = ctx.get("user") or {}
    uid = runtime.provision_user(actor, user.get("display_name") or user.get("name") or "", user.get("role") or "")
    try:
        target = runtime.target_for(ctx["env"], ctx.get("connection"))
    except Exception as exc:  # noqa: BLE001
        yield {"type": "error", "text": f"No database connection for {ctx['env']}: {str(exc)[:200]}"}
        return
    conv = runtime.conversation_for(uid, int(ctx.get("conversation_id") or 0), target, question[:80])
    cid = int(conv["conversation_id"])
    from ..copilot import modes as _modes
    mem = (ctx.get("memory") or _modes.default_memory()).lower()
    modes = {"memory": "learn" if mem == "learn" else ("off" if mem == "off" else "use"), **(modes_extra or {})}
    lim = ctx.get("limits") or {}
    limits = {k: lim[k] for k in (("model", "effort") if modes_extra is None else ("max_turns", "time_budget_sec")) if lim.get(k)}   # the DAA's own turn and time budgets apply (Spectrum's monthly cap still does); a Kiro run takes no Claude model, only an optional ceiling
    state: Dict[str, Any] = {}
    flag = claude_runner.cancel_flag(uid, cid)
    stopped = False
    from . import routing
    from ..copilot import intent_router, voice
    from ..platform import store as _st
    history = bool(ctx.get("recent_turns"))
    has_report = bool(history and (intent_router.history_has_document(ctx.get("recent_turns")) or any("report" in str(t.get("text", "")).lower() for t in (ctx.get("recent_turns") or [])[-6:] if t.get("role") != "user")))
    has_report = has_report or runtime.conversation_has_document(uid, cid)                   # a stored report of this conversation counts, however old
    route = intent_router.classify(question, has_history=history, has_report=has_report, has_attachment=bool(ctx.get("attachments")), engine="daa")
    route = {**route, "depth": str(ctx.get("depth") or "")}                         # the answer-length choice: the Detailed standard and its check read it (copilot/depth.py)
    route_token = routing.set_route(route, (context_preamble + ("\n\n" + ctx["dblink_notes"] if ctx.get("dblink_notes") else "") + ("\n\n" + ctx["attachment_ids_note"] if ctx.get("attachment_ids_note") else "")).strip())             # the page context and mode go to the system prompt, not into the question
    known_ids: set = set()                                                          # ids this run produced: a cited Q-/DQ-/J- id must be one of them
    scrub = voice.Scrubber(known=known_ids)
    finished = False
    said: List[str] = []                                                            # the answer text as shown, for the end-of-run check of which files it names
    try:
        yield {"type": "route", "intent": route["intent"], "build_document": route["build_document"]}
        for ev in _paced(claude_runner.run_question(uid, cid, target, question, conv.get("claude_session_id"), modes=modes, limits=limits or None, document_ids=[int(d) for d in (ctx.get("document_ids") or [])] or None)):
            if ev is None:                                                        # a quiet moment: still honour Stop
                if cancelled() and not stopped:
                    stopped = True
                    try:
                        open(flag, "w").close()
                    except OSError:
                        pass
                continue
            if cancelled() and not stopped:
                stopped = True
                try:
                    open(flag, "w").close()                                           # the runner polls this file and stops claude
                except OSError:
                    pass
            for out in map_event(ev, target, state):
                for _id in (out.get("query_id"), (out.get("query") or {}).get("query_id") if isinstance(out.get("query"), dict) else None, *(out.get("query_ids") or [])):
                    if _id:
                        known_ids.add(str(_id))
                _ds = ev.get("dataset") if isinstance(ev, dict) else None              # an extract ran a query too: its id is citable (real run: "Q-699 (unrecorded id)")
                if isinstance(_ds, dict) and _ds.get("query_id") is not None:
                    known_ids.update({f"DQ-{_ds['query_id']}", f"Q-{_ds['query_id']}"})
                if out.get("type") == "text":                                   # streamed text is scrubbed line by line
                    t = scrub.feed(out.get("delta") or "")
                    if t:
                        said.append(t)
                        yield {**out, "delta": t}
                    continue
                if out.get("type") == "replace_text":                           # a rewritten answer gets the same voice and trust rules as a streamed one
                    out = {**out, "text": voice.scrub_text(out.get("text") or "", known_ids)}
                    said[:] = [out["text"]]
                if out.get("type") in ("answer", "done", "error", "cancelled"):
                    # The held tail of the answer goes out BEFORE an error or the end, never after it: an error line used to land in the middle of the
                    # answer's last list ("..._Claude stopped: ..._- Billing_GP.xlsx").
                    rest = scrub.flush()
                    if rest:
                        said.append(rest)
                        yield {"type": "text", "delta": rest}
                if out.get("type") == "done":
                    yield from _settle_files(state, "".join(said))
                yield out
        rest = scrub.flush()
        if rest:
            said.append(rest)
            yield {"type": "text", "delta": rest}
        if not state.get("files_settled"):
            yield from _settle_files(state, "".join(said))
        if not state.get("cards"):                                                # the answer says it could not build a file and the file tools were withheld: say why, as a notice
            note = intent_router.withheld_file_notice(route, "daa", "".join(said))
            if note:
                yield note
        finished = True
        if state.get("mcp_down") and not stopped:
            yield {"type": "followups", "items": [{"label": "Retry with fresh tools", "question": "The tools disconnected during your last run. Run the last request again; for Jira use narrower searches (project, status, a date window, exact error strings joined with AND) and page with start_at instead of one broad search.",
                                                   "est_queries": 3, "est_seconds": 90, "note": "tools reconnect when the request runs again"}]}
        if stopped:
            yield {"type": "cancelled"}
    finally:
        if not finished and not stopped:                                  # the page went away mid-run: stop the agent, do not let it keep spending
            try:
                open(flag, "w").close()
            except OSError:
                pass
        routing.reset_route(route_token)
        try:                                                                      # one JSONL line per run: ids, counts, labels (no text, no rows)
            from ..copilot import trace
            trace.write({"engine": "daa", "run": f"{cid}", "intent": route.get("intent"), "tools": state.get("calls", 0), "queries": len(state.get("queries") or []),
                         "known_ids": len(known_ids), "stopped": stopped, "cost_usd": round(float((state.get("done") or {}).get("cost_usd") or 0), 4)})
        except Exception:  # noqa: BLE001
            pass
        runtime.cleanup_configs(uid, cid)
        try:
            from ..platform import store
            store.audit("copilot", "DAA_RUN", actor=actor, env=ctx.get("env"), detail={"target": target.code, "tools": state.get("calls", 0), "queries": len(state.get("queries") or []),
                                                                                       "cost_usd": round(float((state.get("done") or {}).get("cost_usd") or 0), 4)})
        except Exception:  # noqa: BLE001
            pass
