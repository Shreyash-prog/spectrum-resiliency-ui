"""
Oracle MCP server (stdio). One process = one ENV/DB target.

Claude Code starts this process for each question with these environment variables:
  DAA_TARGET_ENV=UAT  DAA_TARGET_DB=EDW         which database to serve (nothing else is reachable)
  DAA_USER_ID=12      DAA_CONVERSATION_ID=34    who is asking, for the query log

Because the target is fixed at process start, a conversation can never cross from
one environment to another: the tools simply have no credentials for anything else.

Tools: list_tables, describe_table, sample_values, run_query  (Oracle, read-only)
       search_schema, related_tables, search_past_queries         (catalog and query memory)
       extract, analyze, dataset_rows, list_datasets, delete_dataset (datasets: Oracle -> Parquet -> DuckDB)
       list_documents, document_outline, read_document, read_part, load_table_part, document_sql, view_image,
       search_documents                                           (files the user attached, incl. zip members and images)
       check_objects, sql_lineage, validate_sql, recommend_visuals (SQL intelligence and chart proposals; read-only)
       render_chart, render_diagram, erd_diagram                  (charts / Mermaid diagrams shown in the answer)
       create_file, create_image                                  (pdf/xlsx/csv/txt/md/sql/json/html, png/jpeg/svg)
       plan_report, write_section, add_table, add_chart, add_diagram, add_code, add_kpis, cite, get_report,
       remove_block, build_report                                 (multi-section reports -> pdf/xlsx/html/md)

Run by hand for a self-test (no Claude needed):
  DAA_TARGET_ENV=SANDBOX DAA_TARGET_DB=EDW python -m app.mcp_server --selftest
"""
from __future__ import annotations

import json
import logging
import os
import sys
import re
import time
from typing import Any, Dict, List, Optional

from . import catalog, datasets, db, documents, filegen, queries, report, sqlintel, tools, viz
from .config import ConfigError, TargetConfig, get_config

log = logging.getLogger("daa.mcp")

SERVER_NAME = "oracle"


def _instructions(target: TargetConfig) -> str:
    return (
        f"Read-only access to Oracle database {target.db} in environment {target.env}. "
        f"Allowed schemas: {target.schemas_text()}. Unqualified table names default to "
        f"{target.default_schema}. Results are capped at {target.row_cap} rows and {target.timeout_sec} seconds. "
        "Always describe a table before querying it; never guess column names. Only SELECT statements run. "
        "Documents the user attached are available through list_documents / read_document / search_documents. "
        "Use render_chart / render_diagram for anything visual in the answer, create_file / create_image for single "
        "downloadable files (pdf, docx, xlsx, html, ...), and plan_report ... build_report for multi-section reports (PDF, Word, Excel, HTML, Markdown). "
        "Design changes: list_charts / list_files find what was already produced; chart specs take legend/title_style/axes/series_style/options; "
        "create_file and set_report_theme take a theme (orientation, paper, colours, fonts, logo); render_html_visual draws custom D3/ECharts; "
        "image_info / image_transform understand and adapt uploaded images (recolour, trim, background). "
        "Dashboards: dashboard_questions -> ask_user(max_questions=5) -> propose_dashboard -> plan_dashboard -> build_dashboard; "
        "update_dashboard / dashboard_feedback apply the user's feedback as a new version; document_feedback does the same for documents. "
        "Words: name things the way the subject area and the person's ask do, and the way the data does (its column and table names): sales rows are sales, lines, orders; "
        "tickets are tickets; do not bring in a generic word such as agents, channels or customers unless the data or the ask uses it. "
        "Several asks in one message: follow the work plan in the brief (data once per subject, ONE ask_user round, builds back to back) and call curate() before the answer. "
        "For 'build the load / give me the SQL to load the final table' from attached mapping documents use etl_plan, "
        "etl_step and informatica_spec (Informatica design); they produce text for the developer and execute nothing. "
        "ask_user puts multiple-choice questions in front of the user (once, batched, only when the answer changes the "
        "result); never when the brief says NO QUESTIONS. profile_table / detect_anomalies / compare_distributions are the "
        "data-quality and trend engine: statistics first, then your judgement on whether a finding is a defect or a business event."
    )


def _resolve_target() -> TargetConfig:
    env = os.environ.get("DAA_TARGET_ENV", "").strip()
    dbn = os.environ.get("DAA_TARGET_DB", "").strip()
    if not env or not dbn:
        raise ConfigError("DAA_TARGET_ENV and DAA_TARGET_DB must be set")
    return get_config().target(env, dbn)


def _ids() -> Dict[str, Optional[int]]:
    def num(name: str) -> Optional[int]:
        v = os.environ.get(name, "").strip()
        return int(v) if v.isdigit() else None
    return {"user_id": num("DAA_USER_ID"), "conversation_id": num("DAA_CONVERSATION_ID")}


def _log_query(target: TargetConfig, qr: tools.QueryResult, purpose: str) -> Optional[int]:
    """Write the audit row and keep the result rows on disk so the UI can show them later
    (and even if Claude Code truncates the tool result it relays). Returns the query_id."""
    ids = _ids()
    if ids["user_id"] is None:
        return None
    query_id = datasets.log_query(ids["user_id"], ids["conversation_id"], target, qr, purpose, kind="QUERY")
    if query_id is not None and ids["conversation_id"] is not None:
        try:
            queries.save_result(ids["user_id"], ids["conversation_id"], query_id, target, qr, purpose)
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not save query result %s: %s", query_id, exc)
    return query_id


def _recent_result(target: TargetConfig, sql: str) -> Optional[Dict[str, Any]]:
    ids = _ids()
    s = get_config().settings
    if ids["user_id"] is None or ids["conversation_id"] is None or not s.query_reuse_sec:
        return None
    try:
        return queries.find_recent(ids["user_id"], ids["conversation_id"], target, sql, s.query_reuse_sec)
    except Exception as exc:  # noqa: BLE001
        log.info("result reuse lookup failed: %s", exc)
        return None


def _advice(target: TargetConfig, sql: str) -> List[Dict[str, str]]:
    try:
        return sqlintel.advise(target, sql)
    except Exception as exc:  # noqa: BLE001
        log.info("advisor failed: %s", exc)
        return []


def _learn(target: TargetConfig, query_id: Optional[int], sql: str, purpose: str) -> None:
    if not get_config().settings.knowledge_learning:
        return
    try:
        from . import knowledge
        knowledge.learn_from_query(target, query_id, sql, purpose, os.environ.get("DAA_QUESTION", ""))
    except Exception as exc:  # noqa: BLE001
        log.info("knowledge learning skipped: %s", exc)


def build_server(target: TargetConfig):
    from mcp.server.mcpserver import MCPServer  # mcp >= 2

    server = MCPServer(SERVER_NAME, instructions=_instructions(target), log_level="WARNING")

    # Every tool answers a failure as JSON with an actionable message. An exception that escaped a tool used to reach the model as an opaque
    # "Error executing tool X" (nothing to correct); now it names the tool, the exception and what to check.
    _register = server.tool

    def _tool_error(name: str, exc: Exception) -> str:
        m = str(exc).strip()[:240]
        if isinstance(exc, (ValueError, TypeError)) and re.search(r"(int|float)\(\)|invalid literal|must be (a )?(number|int)", m):
            what = "an argument that must be a number was not a number (" + m + ")"
        elif isinstance(exc, KeyError):
            what = f"a required key is missing: {m}"
        else:
            what = f"{type(exc).__name__}: {m}" if m else type(exc).__name__
        return f"{name} could not run: {what}. Check the argument types and values against the tool description, fix them and call it again."

    def _safe_tool(*targs: Any, **tkw: Any):
        decorate = _register(*targs, **tkw)

        def register(fn):
            import functools

            @functools.wraps(fn)
            def safe(*a: Any, **k: Any):
                try:
                    return fn(*a, **k)
                except Exception as exc:  # noqa: BLE001
                    if os.environ.get("DAA_STRICT_CONTRACTS") == "1":
                        raise                                           # strict mode (tests, canaries) surfaces a violation as a tool error
                    log.exception("tool %s failed", fn.__name__)
                    return out({"error": _tool_error(fn.__name__, exc)}, fn.__name__)
            if not _run_log["on"]:
                return decorate(safe)                                   # the Claude path: exactly the wrapper above, nothing added
            public = str(tkw.get("name") or fn.__name__)

            @functools.wraps(fn)
            def logged(*a: Any, **k: Any):
                return _logged_call(public, safe, a, k)
            return decorate(logged)
        return register
    server.tool = _safe_tool

    # ---- the run log (DAA_EVENTS_FILE) -------------------------------------------------------------------------------------------------
    # An engine whose own output carries no tool events (Kiro prints text) still needs every step, query card, dataset, chart and file. So this
    # server, which runs the tools, is the source of truth: one JSON line when a tool starts and one with the exact text the model was given when
    # it returns. The file is private (0600), sits in the person's own work folder and is removed by the runner after the run. The same switch
    # carries the two limits such an engine cannot enforce itself: tools withheld for this message (DAA_DENY_TOOLS) are refused here, and the
    # plan's tool-call cap (DAA_HARD_CAP=1) refuses further calls with a plain "answer now" result. Unset (the Claude path): none of this runs.
    _run_log: Dict[str, Any] = {"on": bool(os.environ.get("DAA_EVENTS_FILE")), "path": os.environ.get("DAA_EVENTS_FILE") or "", "n": 0, "refused": 0,
                                "deny": {x.strip() for x in (os.environ.get("DAA_DENY_TOOLS") or "").split(",") if x.strip()},
                                "cap": os.environ.get("DAA_HARD_CAP") == "1"}

    def _run_event(obj: Dict[str, Any]) -> None:
        try:
            fd = os.open(_run_log["path"], os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(obj, default=str, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001 - the log never fails a tool
            pass

    def _logged_call(name: str, fn: Any, a: tuple, k: Dict[str, Any]) -> Any:
        _run_log["n"] += 1
        tid = f"k{os.getpid()}-{_run_log['n']}"
        inp = {kk: (vv if not isinstance(vv, str) or len(vv) <= 20000 else vv[:20000]) for kk, vv in k.items()}
        denied = name in _run_log["deny"]
        limit = bool(not denied and _run_log["cap"] and budget.total and _run_log["n"] > budget.total)
        _run_event({"ev": "start", "id": tid, "name": name, "input": inp, "at": time.time(), **({"limit": True} if limit else {})})
        if denied:
            text = tools.to_tool_json({"error": f"{name} is not available for this message (withheld for this kind of request). Carry on without it; do not call it again."}, max_chars)
        elif limit:
            _run_log["refused"] += 1
            text = tools.to_tool_json({"error": f"Tool-call limit reached ({budget.total} calls for this question): no further tool call will run in this turn. "
                                                "Write your answer NOW from what you already have and say plainly what is unfinished.",
                                       "limit_reached": True, "budget_note": f"the limit of {budget.total} tool calls for this question is reached"}, max_chars)
        else:
            try:
                text = fn(*a, **k)
            except Exception as exc:  # noqa: BLE001 - strict mode re-raises: the log still closes the step
                _run_event({"ev": "result", "id": tid, "name": name, "text": f"{type(exc).__name__}: {str(exc)[:300]}", "is_error": True, "at": time.time()})
                raise
        _run_event({"ev": "result", "id": tid, "name": name, "text": text if isinstance(text, str) else "", "is_error": False, "at": time.time(),
                    **({"limit": True, "refused": _run_log["refused"]} if limit else {}), **({} if isinstance(text, str) else {"non_text": type(text).__name__})})
        return text
    max_chars = get_config().settings.tool_result_max_chars
    from . import orchestrator
    budget = orchestrator.Budget.from_env()

    def _modes() -> Dict[str, str]:
        """v7.4: the run's modes travel in the plan (DAA_BUDGET); absent = the defaults."""
        m = (budget.spec or {}).get("modes") or {}
        return {"thinking": str(m.get("thinking") or "check"), "memory": str(m.get("memory") or "learn")}

    MEMORY_OFF_NOTE = "Memory is off for this run (the person's choice): nothing is remembered or recalled. Carry on from the question alone."
    MEMORY_USE_NOTE = "Memory is in use-only mode for this run (the person's choice): nothing is learned across chats."
    datasets.REHYDRATE_TARGET = target          # v7.1: an expired dataset is re-extracted from its SQL recipe when asked for

    # what this run produced, for the curation audit (curate tool); mirrors what the runner collects from the stream
    produced: Dict[str, Any] = {"charts": 0, "visuals": 0, "dashboards": [], "reports": [], "files": [], "diagrams": 0, "edits": {}, "text": "", "sqls": [], "chart_specs": []}

    def _track(tool: str, result: Dict[str, Any]) -> None:
        if not tool or not isinstance(result, dict):
            return
        if tool in ("run_query", "extract") and result.get("sql"):            # v7.2: the critique tool reads the run's statements
            produced["sqls"].append({"sql": result.get("sql"), "status": result.get("status") or ("OK" if "error" not in result else "DB_ERROR"), "row_count": result.get("row_count"),
                                     "truncated": bool(result.get("truncated")), "query_id": result.get("query_id"), "dataset": result.get("name") if tool == "extract" else None})
            produced["sqls"] = produced["sqls"][-60:]
        if result.get("error"):
            return
        if tool in ("render_chart", "build_visual", "update_visual") and isinstance(result.get("chart"), dict):
            produced["chart_specs"].append(result["chart"])
        if tool == "render_chart" and result.get("chart"):
            produced["charts"] += 1
        elif tool in ("build_visual", "update_visual") and (result.get("visual") or result.get("chart")):
            produced["visuals"] += 1
            if tool == "update_visual":
                produced["edits"].setdefault("visual", []).append(result.get("visual_id") or (result.get("visual") or {}).get("visual_id"))
        elif tool == "render_html_visual" and result.get("visual"):
            produced["visuals"] += 1
        elif tool == "build_dashboard" and result.get("dashboard"):
            produced["dashboards"].append(result["dashboard"].get("dashboard_id"))
        elif tool in ("build_document", "build_report") and result.get("files"):
            produced["reports"].append((result.get("document") or {}).get("report_id") or result.get("report_id"))
        elif tool in ("render_diagram", "erd_diagram") and result.get("diagram"):
            produced["diagrams"] += 1
        elif tool in ("update_document", "document_feedback") and result.get("applied"):
            produced["edits"].setdefault("document", []).append(result.get("report_id"))
        elif tool in ("set_report_theme", "restyle_block") and result.get("report_id"):
            produced["edits"].setdefault("document", []).append(result.get("report_id"))
        elif tool in ("update_dashboard", "dashboard_feedback", "replace_dashboard") and result.get("dashboard_id") and (tool != "dashboard_feedback" or result.get("applied")):
            produced["edits"].setdefault("dashboard", []).append(result.get("dashboard_id"))
        for f in ([result["file"]] if isinstance(result.get("file"), dict) else []) + [f for f in (result.get("files") or []) if isinstance(f, dict)]:
            if f.get("kind") and tool not in ("list_files",):
                produced["files"].append({"kind": f.get("kind"), "file_id": f.get("file_id"), "file_name": f.get("file_name"), "size_bytes": f.get("size_bytes")})

    def _guard(tool: str, result: Any) -> Any:
        """Outside text is fenced and flagged, secrets are masked, personal data is masked by column name (PROD). Never raises."""
        try:
            from app.copilot import redact, untrusted
            from app.security import chat_guard
            result = chat_guard.guard_tool_result(tool, result, str(os.environ.get("SO_MCP_ACTOR") or ""))      # every tool result: secrets masked, credential columns withheld; fails closed
            if isinstance(result, dict) and tool in untrusted.UNTRUSTED_TOOLS:
                result = redact.mask_obj(result, where=tool)
            result = untrusted.guard_result(tool, result)
            if tool in ("run_query", "extract", "dataset_rows", "sample_values") and isinstance(result, dict) and isinstance(result.get("rows"), list) and result.get("columns"):
                cols = [c.get("name") if isinstance(c, dict) else c for c in result["columns"]]
                rows, hit = redact.mask_pii_rows(cols, result["rows"], str(getattr(target, "env", "") or ""), actor="", sql=result.get("sql") if isinstance(result.get("sql"), str) else None)
                if hit:
                    result = {**result, "rows": rows, "pii_masked": hit}
        except Exception:  # noqa: BLE001
            pass
        return result

    def out(result: Dict[str, Any], tool: str = "") -> str:
        tool = tool or _caller_tool()
        note = budget.note_for(tool) if tool else None
        try:
            _track(tool, result)
        except Exception:  # noqa: BLE001
            pass
        try:                                                              # v7.2 harness: tool contracts
            from . import harness
            bad = harness.check_contract(tool, result)
            if bad:
                if harness.strict_contracts():
                    raise AssertionError(f"tool contract violated by {tool}: {bad}")
                log.warning("tool contract: %s %s", tool, bad)
        except AssertionError:
            raise
        except Exception:  # noqa: BLE001
            pass
        if note and isinstance(result, dict):
            result = {**result, "budget_note": note}
        result = _guard(tool, result)
        return tools.to_tool_json(result, max_chars)

    def _caller_tool() -> str:
        import inspect
        f = inspect.currentframe()
        try:
            fr = f.f_back.f_back if f and f.f_back else None     # out() <- tool function
            while fr is not None:
                name = fr.f_code.co_name
                if name in orchestrator.PHASE_OF:
                    return name
                fr = fr.f_back
        finally:
            del f
        return ""

    @server.tool(description=tools.TOOL_DEFINITIONS[0]["description"])
    def list_tables(schema: str, name_filter: Optional[str] = None) -> str:
        """List tables and views in a schema with comments and approximate row counts."""
        result, _ = tools.dispatch(target, "list_tables", {"schema": schema, "name_filter": name_filter})
        return out(result)

    @server.tool(description=tools.TOOL_DEFINITIONS[1]["description"])
    def describe_table(schema: str, table: str) -> str:
        """Columns, types, comments, primary and foreign keys of one table."""
        result, _ = tools.dispatch(target, "describe_table", {"schema": schema, "table": table})
        return out(result)

    @server.tool(description=tools.TOOL_DEFINITIONS[2]["description"])
    def sample_values(schema: str, table: str, column: str) -> str:
        """Up to 20 distinct values of one column with counts."""
        result, _ = tools.dispatch(target, "sample_values", {"schema": schema, "table": table, "column": column})
        return out(result)

    @server.tool(description=tools.TOOL_DEFINITIONS[3]["description"])
    def run_query(sql: str, purpose: str = "") -> str:
        """Run one read-only Oracle SELECT; results are capped."""
        reused = _recent_result(target, sql)
        if reused is not None:
            r = queries.as_event(reused)
            return out({"query_id": r["query_id"], "columns": r["columns"], "rows": r["rows"], "row_count": r["row_count"], "truncated": r["truncated"],
                        "elapsed_ms": 0, "sql": r["sql"], "purpose": purpose or r["purpose"], "status": "OK", "reused": True,
                        "note": f"identical statement answered {reused.get('age_sec', 0)} s ago in this conversation: result reused, Oracle not queried again"})
        result, qr = tools.dispatch(target, "run_query", {"sql": sql, "purpose": purpose})
        if qr is not None:
            query_id = _log_query(target, qr, purpose)
            # query_id first so the runner can find it even in a truncated relay of this text.
            result = {"query_id": query_id, **result, "sql": qr.sql, "purpose": purpose, "status": qr.status}
            advice = _advice(target, qr.sql)
            if advice:
                result["advice"] = advice
            if qr.status == "OK":
                if _modes()["memory"] != "off":                   # v7.5: Memory off learns nothing, not even which tables answered
                    _learn(target, query_id, qr.sql, purpose)
        return out(result)

    # ---- finding things: catalog and query memory ----------------------------
    @server.tool(description="Search this database's catalog (table names, comments, column names and comments, "
                             "keys) for business or technical terms, e.g. 'sales channel', 'activation date', "
                             "'customer contact'. Returns candidate tables with the matching columns. Use it before "
                             "guessing table names; then describe_table the ones you pick.")
    def search_schema(text: str) -> str:
        from . import discovery, knowledge
        try:
            boosts = knowledge.recall(target, discovery.tokens(text)).get("term_tables") or {}
        except Exception:  # noqa: BLE001
            boosts = {}
        return out(discovery.search(target, text, boosts=boosts))

    @server.tool(description="Tables linked by foreign keys to the given table (both directions), from the catalog. "
                             "Useful to find dimension tables and join paths.")
    def related_tables(table: str) -> str:
        return out(catalog.related(target, table))

    # ---- discovery engine (v7): one call from a question to tables, roles, joins and a SQL skeleton ----
    @server.tool(description="START HERE for any question about data you have not located yet. From the question (or a few business "
                             "terms) returns the best candidate tables ranked with reasons, each with its column roles (time / load date / "
                             "partition key / key / measure / dimension / flag), primary key, partitioning, indexed columns, the join paths "
                             "between the candidates with ON clauses, joins / date axes / filters that worked before on this database, "
                             "matching past queries and a SQL skeleton. with_freshness=true also runs MAX(date) on the top two tables. "
                             "Replaces most list_tables / search_schema / describe_table / related_tables rounds.")
    def discover(question: str, max_tables: int = 5, with_freshness: bool = False) -> str:
        from . import discovery, harness
        res = discovery.discover(target, question, max_tables=max(1, min(10, int(max_tables or 5))), with_freshness=bool(with_freshness),
                                 answered=_modes()["memory"] != "off")
        if "error" not in res:
            try:                                                          # v7.2 shadow engines: logged into the trace, never used
                sh = harness.shadow_discovery(target, question, [t["table"] for t in res.get("tables") or []])
                if sh:
                    res["shadow"] = sh
            except Exception as exc:  # noqa: BLE001
                log.info("shadow discovery skipped: %s", exc)
        return out(res)

    @server.tool(description="Shortest join path between two tables (declared foreign keys first, then inferred key matches with a "
                             "confidence), as JOIN ... ON SQL. Use it instead of guessing join columns.")
    def join_path(table_a: str, table_b: str, max_hops: int = 3) -> str:
        from . import discovery
        return out(discovery.join_path(target, table_a, table_b, max_hops=max(1, min(4, int(max_hops or 3)))))

    @server.tool(description="How current a table is: rows estimate, last analyzed, partitions, and MAX() of its load-date / time columns "
                             "(one guarded query). Use it to choose the date window and to say 'as of' in the answer.")
    def table_freshness(table: str) -> str:
        from . import discovery
        return out(discovery.table_freshness(target, table))

    @server.tool(description="Which columns hold a given literal value ('South', 'ACTIVE', an id)? Checks the low-cardinality text "
                             "columns of the given tables (or of the best-matching tables) with guarded COUNT queries. "
                             "tables: optional comma-separated list.")
    def find_values(value: str, tables: str = "") -> str:
        from . import discovery
        tabs = [t.strip() for t in str(tables or "").replace(";", ",").split(",") if t.strip()] or None
        return out(discovery.find_values(target, value, tabs))

    @server.tool(description="What this database's knowledge engine learned from queries that worked: for the given terms, which tables "
                             "answered them; for the given tables, proven joins with ON clauses, the date columns used to slice them, "
                             "columns filtered on and columns aggregated. Empty terms and tables: the most used facts overall.")
    def recall(terms: str = "", tables: str = "") -> str:
        from . import discovery, knowledge
        tl = discovery.tokens(terms) if terms else []
        tabs = [t.strip() for t in str(tables or "").replace(";", ",").split(",") if t.strip()]
        if not tl and not tabs:
            return out(knowledge.summary(target))
        return out(knowledge.recall(target, tl, tables=tabs or None))

    # ---- memory engine (v7.1) ------------------------------------------------
    @server.tool(description="Memory engine: record a decision so it is applied for the rest of this conversation (scope=conversation, "
                             "default), for everything this person asks (scope=user, only when they said 'from now on' / 'always'), or "
                             "for you on this database in every chat (scope=target, only for facts about the data such as 'LOAD_DT is the load "
                             "date of S.T'). key: short name ('date column', 'exclusions', 'fiscal year start'); value: the decision in "
                             "words. Call it when the person states a rule, answers a question in free text, or corrects you. Never store "
                             "data rows, passwords or personal details.")
    def remember(key: str, value: str, scope: str = "conversation") -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        from . import memory
        sc = str(scope or "conversation").strip().lower()
        if sc not in ("conversation", "user", "target"):
            return out({"error": "scope must be conversation, user or target"})
        mm = _modes()["memory"]
        if mm == "off":
            return out({"remembered": False, "disabled": MEMORY_OFF_NOTE})
        if mm == "use" and sc != "conversation":
            return out({"remembered": False, "disabled": MEMORY_USE_NOTE + " Only scope=conversation is accepted now; apply the rule for this answer and do not promise to keep it."})
        if len(str(value or "")) > 2000:
            return out({"error": "value too long (2000 chars): remember the rule, not the data"})
        did = memory.decide(ids["user_id"], ids["conversation_id"], target, key, value, "remember", scope=sc)
        return out({"remembered": bool(did), "decision_id": did, "scope": sc, "key": memory._norm_key(key), "value": value,
                    "instruction": "Mention in the answer that this is now remembered (one short line)." if did else "Memory unavailable; carry on without it."})

    @server.tool(description="Memory engine: drop a remembered decision (by key) when the person says to forget it or changes their mind. "
                             "scope: '' (default) looks in this conversation first, then in the person's standing rules; 'user' or 'target' "
                             "drops the rule that applies to all their chats ('stop giving me Excel every time'). To replace a decision, "
                             "call remember with the new value instead.")
    def forget(key: str, scope: str = "") -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        from . import memory
        if _modes()["memory"] == "off":
            return out({"forgotten": 0, "disabled": MEMORY_OFF_NOTE})
        sc = str(scope or "").strip().lower()
        if sc in ("user", "target"):
            n = memory.forget(ids["user_id"], key=key, scope=sc)
        else:
            n = memory.forget(ids["user_id"], conversation_id=ids["conversation_id"], key=key)
        return out({"forgotten": n, "key": memory._norm_key(key), "scope": sc or "conversation, then standing rules"})

    @server.tool(description="Memory engine: keep a dataset's rows for 7 days instead of 24 h (the person wants to come back to it). Its "
                             "SQL recipe is kept regardless and the rows are re-extracted automatically when a dataset has expired.")
    def pin_dataset(name: str, pinned: bool = True) -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        return out(datasets.pin(ids["user_id"], ids["conversation_id"], name, bool(pinned)))

    @server.tool(description="Memory engine: this person's OWN earlier conversations that match some words ('the churn dashboard from "
                             "last month'): title, target, matched terms and each one's structured summary (tables, decisions, artifacts, "
                             "last answer). Use it when the question refers to earlier work; then reuse its decisions, tables and SQL and "
                             "say which conversation they came from. Never shows other people's conversations.")
    def recall_conversations(text: str, limit: int = 3) -> str:
        ids = _ids()
        if ids["user_id"] is None:
            return out({"error": "No conversation context"})
        from . import memory
        if _modes()["memory"] == "off":
            return out({"matches": [], "count": 0, "disabled": MEMORY_OFF_NOTE})
        hits = memory.recall_conversations(ids["user_id"], text, exclude=ids["conversation_id"], limit=max(1, min(int(limit or 3), 5)))
        return out({"matches": hits, "count": len(hits)})

    @server.tool(description="Memory engine (negative memory): the person said a table you picked was the wrong one. Record it with the "
                             "reason so the discovery engine ranks that table down on this database from now on and says why. Only when "
                             "the person corrected you, never on your own doubt.")
    def correct(table: str, reason: str) -> str:
        from . import knowledge
        mm = _modes()["memory"]
        if mm != "learn":
            return out({"recorded": False, "table": knowledge._norm_table(target, table), "disabled": (MEMORY_OFF_NOTE if mm == "off" else MEMORY_USE_NOTE) + " Use the right table for this answer and say so."})
        ok = knowledge.avoid(target, table, reason)
        return out({"recorded": ok, "table": knowledge._norm_table(target, table), "reason": reason[:160],
                    "effect": "ranked down (x0.4) in discover / search_schema on this database, with the reason shown" if ok else "memory unavailable"})

    @server.tool(description="Query memory: SQL that worked on this database before (yours and other users'), ranked "
                             "by how well its purpose and text match your words. Reuse proven joins and filters "
                             "instead of rediscovering them; re-check tables with describe_table before running.")
    def search_past_queries(text: str) -> str:
        return out(datasets.search_past_queries(target, text))

    # ---- datasets: extract from Oracle, analyze locally -------------------------
    @server.tool(description="Run a read-only Oracle SELECT and store the FULL result on the server as a named "
                             "dataset (up to extract_max_rows). Returns a profile (columns, types, row count, sample, "
                             "per-column stats), not the rows. Use this instead of run_query whenever the result "
                             "feeds a chart, a file, a report, or further analysis. name: letters/digits/underscore.")
    def extract(name: str, sql: str, purpose: str, max_rows: int = 0) -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        try:
            res = datasets.extract(ids["user_id"], ids["conversation_id"], target, name, sql, purpose, max_rows or None)
        except datasets.DatasetError as exc:
            return out({"error": str(exc)})
        if isinstance(res, dict) and "error" not in res:
            adv = _advice(target, sql)
            if adv:
                res["advice"] = adv
            if _modes()["memory"] != "off":
                _learn(target, res.get("query_id"), sql, purpose)
        return out(res)

    @server.tool(description="Run DuckDB SQL over this conversation's datasets (each dataset is a table with its "
                             "name; columns as in its profile). Aggregate, pivot, join, compute period-over-period "
                             "changes, top-N, shares, without touching Oracle again. The result is stored as a new "
                             "dataset `name` and its profile is returned. DuckDB SQL: date_trunc('month', col), "
                             "lag() over(), quantile_cont, pivot. Read-only.")
    def analyze(name: str, sql: str, purpose: str = "") -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        try:
            return out(datasets.analyze(ids["user_id"], ids["conversation_id"], name, sql, purpose))
        except datasets.DatasetError as exc:
            return out({"error": str(exc)})

    @server.tool(description="Page through a dataset's rows when you need to read actual values (limit up to 500). "
                             "Prefer analyze for aggregates; the profile already shows a sample.")
    def dataset_rows(name: str, offset: int = 0, limit: int = 100) -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        return out(datasets.rows(ids["user_id"], ids["conversation_id"], name, offset, limit))

    @server.tool(description="Datasets available in this conversation (name, rows, columns, purpose).")
    def list_datasets() -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"datasets": [], "count": 0})
        items = datasets.brief_list(ids["user_id"], ids["conversation_id"])
        return out({"datasets": items, "count": len(items)})

    @server.tool(description="Delete a dataset you no longer need (frees the per-conversation storage budget).")
    def delete_dataset(name: str) -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        return out({"ok": datasets.delete(ids["user_id"], ids["conversation_id"], name)})

    # ---- documents the user attached -------------------------------------
    @server.tool(description="List the documents the user attached to this conversation (id, name, kind, size, parts, "
                             "whether it came from a zip). Call this when the question mentions a file, report, "
                             "spreadsheet, document, diagram or change request; then document_outline for structure.")
    def list_documents() -> str:
        ids = _ids()
        if ids["conversation_id"] is None:
            return out({"documents": [], "count": 0})
        docs = documents.list_for_conversation(ids["conversation_id"], ids["user_id"])
        items = []
        for d in docs:
            src = str(d.get("mime_type") or "")
            items.append({"doc_id": d["doc_id"], "file_name": d["file_name"], "size_bytes": d["size_bytes"], "text_chars": d["text_chars"],
                          "status": d["extract_status"], "readable": d["extract_status"] == "READY", "image": d["extract_status"] == "IMAGE",
                          "from_archive": src[4:] if src.startswith("zip:") else None})
        return out({"documents": items, "count": len(items)})

    @server.tool(description="Structure of one document: its parts (sheets, sections, tables, SQL scripts, images) with ids and "
                             "sizes, the schema.table names it mentions, change/CR ids, versions, and every SQL statement with "
                             "the tables it reads/writes. Start here before reading a large document.")
    def document_outline(doc_id: int) -> str:
        ids = _ids()
        if ids["user_id"] is None:
            return out({"error": "No user context"})
        return out(documents.outline(int(doc_id), ids["user_id"]))

    @server.tool(description="Read the text of an attached document in chunks. offset is a character position, "
                             "length up to 60000. Check has_more and continue with offset + returned_chars. "
                             "Prefer read_part for one sheet/section of a structured document.")
    def read_document(doc_id: int, offset: int = 0, length: int = 20000) -> str:
        ids = _ids()
        if ids["user_id"] is None:
            return out({"error": "No user context"})
        return out(documents.read_text(int(doc_id), ids["user_id"], offset, length))

    @server.tool(description="Read one part of a document (a sheet, a Word section, a table, a SQL script) by part id from "
                             "document_outline, in chunks (offset/length, length up to 60000).")
    def read_part(doc_id: int, part_id: str, offset: int = 0, length: int = 20000) -> str:
        ids = _ids()
        if ids["user_id"] is None:
            return out({"error": "No user context"})
        return out(documents.read_part(int(doc_id), ids["user_id"], part_id, offset, length))

    @server.tool(description="Turn a table part of a document (a spreadsheet sheet, a CSV, a Word table) into a dataset named "
                             "`name`, so you can analyze it with DuckDB SQL, join it to other datasets, chart it or export it. "
                             "Returns the dataset profile.")
    def load_table_part(doc_id: int, part_id: str, name: str) -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        table, err = documents.table_part(int(doc_id), ids["user_id"], part_id)
        if err:
            return out({"error": err})
        try:
            prof = datasets.from_rows(ids["user_id"], ids["conversation_id"], name, table["columns"], table["rows"],
                                      purpose=f"document {doc_id} part {part_id}", source=f"doc:{doc_id}:{part_id}")
        except datasets.DatasetError as exc:
            return out({"error": str(exc)})
        return out(prof)

    @server.tool(description="SQL statements found in a document (DDL files, SQL sheets of a mapping workbook): kind "
                             "(select/insert/create_view/...), target object, source tables, where it is (part id). "
                             "With part_id and n, returns that statement's full text (chunked by offset/length).")
    def document_sql(doc_id: int, part_id: str = "", n: int = 0, offset: int = 0, length: int = 20000) -> str:
        ids = _ids()
        if ids["user_id"] is None:
            return out({"error": "No user context"})
        o = documents.outline(int(doc_id), ids["user_id"])
        if "error" in o:
            return out(o)
        stmts = o.get("sql_statements", [])
        if not part_id or not n:
            return out({"doc_id": doc_id, "file_name": o["file_name"], "count": len(stmts), "statements": stmts,
                        "usage": "document_sql(doc_id, part_id, n) returns one statement's text; sql_lineage(sql) traces it."})
        text = documents.read_part(int(doc_id), ids["user_id"], part_id, 0, 400000).get("text", "")
        from .docmodel import split_statements
        pieces = split_statements(text)
        k = int(n) - 1
        # statements are numbered across the document; recover this part's slice
        mine = [st for st in stmts if st["part"] == part_id]
        if not mine:
            return out({"error": f"No statements in part {part_id}"})
        first_n = mine[0]["n"]
        idx = int(n) - first_n
        if idx < 0 or idx >= len(pieces):
            return out({"error": f"Statement {n} is not in part {part_id} (it has {mine[0]['n']}..{mine[-1]['n']})"})
        stmt = pieces[idx].strip()
        offset = max(0, int(offset)); length = max(1, min(int(length), 60000))
        return out({"doc_id": doc_id, "part_id": part_id, "n": n, "chars": len(stmt), "offset": offset, "has_more": offset + length < len(stmt),
                    "sql": stmt[offset:offset + length]})

    @server.tool(description="Look at an attached image (diagram, screenshot, ER model). Returns the picture so you can read it.")
    def view_image(doc_id: int):
        from mcp.server.mcpserver import Image
        ids = _ids()
        if ids["user_id"] is None:
            return out({"error": "No user context"})
        data, fmt, err = documents.image_bytes(int(doc_id), ids["user_id"])
        if err:
            return out({"error": err})
        if len(data) > 8 * 1024 * 1024:
            try:
                import io as _io
                from PIL import Image as PILImage
                im = PILImage.open(_io.BytesIO(data)); im.thumbnail((2400, 2400))
                buf = _io.BytesIO(); im.convert("RGB").save(buf, "JPEG", quality=85); data, fmt = buf.getvalue(), "jpeg"
            except Exception:  # noqa: BLE001
                return out({"error": "Image is too large to show"})
        return Image(data=data, format=fmt)

    @server.tool(description="Ranked search across all attached documents (best matches first): returns chunk_id, doc, part, snippet and score. "
                             "Cite the chunk_id of anything you take from a document; read_part(doc_id, part) gives the whole part. Falls back to a plain phrase search.")
    def search_documents(query: str) -> str:
        ids = _ids()
        if ids["conversation_id"] is None:
            return out({"hits": [], "count": 0})
        try:                                                          # ranked and chunk-cited (FTS5 or BM25); the substring scan stays as the fallback
            from app.copilot import doc_search
            res = doc_search.search_conversation(ids["conversation_id"], ids["user_id"], query)
            if res.get("hits") or res.get("error"):
                return out(res)
        except Exception:  # noqa: BLE001
            pass
        return out(documents.search_text(ids["conversation_id"], ids["user_id"], query))

    # ---- SQL intelligence (read-only) -----------------------------------------
    @server.tool(description="Do these schema.table names exist in THIS database, how big are they, and may you query them? "
                             "names: JSON list or comma-separated. Use it to separate objects you can measure here from "
                             "upstream/other-database objects you can only describe from documents.")
    def check_objects(names: str) -> str:
        raw = names
        if isinstance(raw, str):
            t = raw.strip()
            try:
                raw = json.loads(t) if t.startswith("[") else [x for x in t.replace(";", ",").split(",")]
            except json.JSONDecodeError:
                raw = [x for x in t.split(",")]
        return out(sqlintel.check_objects(target, [str(x) for x in raw if str(x).strip()]))

    @server.tool(description="Trace a SQL statement without running it: kind, target object, source tables, CTEs, joins with "
                             "their ON clauses, filters, output columns and risk flags (SELECT *, cartesian joins, hard-coded "
                             "dates, defaults). Works for SELECT, INSERT, CREATE VIEW/TABLE from documents.")
    def sql_lineage(sql: str) -> str:
        return out(sqlintel.lineage(sql))

    @server.tool(description="Validate a SQL statement read-only: static checks (parses, referenced objects and columns exist "
                             "here, risk flags) and, for a SELECT, a guarded 1-row dry run in this database. INSERT/CREATE/"
                             "other statements are analysed but never executed. Use it on every QA query you write.")
    def validate_sql(sql: str, dry_run: bool = True) -> str:
        return out(sqlintel.validate(target, sql, bool(dry_run)))

    # ---- metadata exploration, trending, anomaly detection --------------------
    @server.tool(description="Profile a table over time: structure and partitioning, rows per period (day/week/month, chosen from the "
                             "data span unless given), per column and period the null / zero / negative / sentinel counts, distinct "
                             "counts and mean/min/max for measures, category mix for low-cardinality columns; then statistics on every "
                             "series (seasonality-aware robust z, IQR, EWMA, CUSUM, change points, Theil-Sen trend, PSI drift, Wilson "
                             "intervals for rates, Isolation Forest as an extra voter) with the method tier chosen from how much data "
                             "there is. Returns ranked findings (severity, evidence, agreeing methods, calendar notes such as weekend/"
                             "holiday, business leads, a drill-down SELECT), datasets (<table>_volume, _health, _categories) and "
                             "chart specs (volume with expected band and marks, null-% heatmap, category mix) for render_chart. "
                             "time_column: the date/yyyymmdd column to profile by (default: partition key or a load/snapshot date); "
                             "group_column: profile across groups instead of time (e.g. a list-partition key); window: '90d', '26w', "
                             "'12m'; grain: auto|day|week|month; columns: comma-separated subset; sensitivity: low|medium|high. "
                             "Runs ~3 + (columns/12) + categorical queries; each is a guarded read-only SELECT with the extract timeout.")
    def profile_table(table: str, time_column: str = "", group_column: str = "", window: str = "", grain: str = "auto", columns: str = "",
                      max_columns: int = 60, max_categorical: int = 8, sensitivity: str = "medium") -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        from . import profiler
        cols = [c.strip() for c in str(columns).replace(";", ",").split(",") if c.strip()] if columns else None
        try:
            res = profiler.explore(target, ids["user_id"], ids["conversation_id"], table, time_column=time_column, group_column=group_column, window=window,
                                   grain=grain, columns=cols, max_columns=max(1, min(int(max_columns), 200)), max_categorical=max(0, min(int(max_categorical), 20)),
                                   sensitivity=sensitivity)
        except profiler.ProfileError as exc:
            return out({"error": str(exc)})
        except tools.ToolError as exc:
            return out({"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            log.exception("profile_table failed")
            return out({"error": f"profile failed: {type(exc).__name__}: {str(exc)[:200]}"})
        return out(res)

    @server.tool(description="Trend and anomaly detection on a dataset series (from extract, analyze or profile_table): value_column over "
                             "time_column (ordered), per group_column if given; with denominator_column the value is treated as a rate "
                             "(numerator/denominator) with binomial significance. kind: auto|count|rate|metric; seasonality: auto|none|"
                             "<period>; sensitivity: low|medium|high. Returns per group: tier and methods used, baseline, anomalies "
                             "(expected value, band, deviation, agreeing methods, severity, calendar notes), change points, trend "
                             "(Theil-Sen slope, Mann-Kendall p), gaps, assumptions, and a chart spec with band and marks for render_chart. "
                             "Use it on any series you built yourself (e.g. revenue by month from an extract).")
    def detect_anomalies(dataset: str, value_column: str, time_column: str = "", group_column: str = "", denominator_column: str = "",
                         kind: str = "auto", sensitivity: str = "medium", seasonality: str = "auto") -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        from . import profiler
        sea: Any = seasonality
        if str(seasonality).isdigit():
            sea = int(seasonality)
        try:
            return out(profiler.detect_on_dataset(ids["user_id"], ids["conversation_id"], dataset, value_column, time_column, group_column,
                                                  kind=kind, sensitivity=sensitivity, seasonality=sea, denominator_column=denominator_column))
        except Exception as exc:  # noqa: BLE001
            log.exception("detect_anomalies failed")
            return out({"error": f"detect_anomalies failed: {type(exc).__name__}: {str(exc)[:200]}"})

    @server.tool(description="Compare two categorical distributions given as JSON objects {category: count}: PSI (0.1 moderate, 0.25 "
                             "major), Jensen-Shannon distance, chi-square p, new and vanished categories, significant movers "
                             "(two-proportion z). Use it for before/after a change, this month vs last, one source vs another.")
    def compare_distributions(baseline: str, current: str, sensitivity: str = "medium") -> str:
        from . import anomaly
        try:
            b = json.loads(baseline) if isinstance(baseline, str) else baseline
            c = json.loads(current) if isinstance(current, str) else current
            if not isinstance(b, dict) or not isinstance(c, dict):
                return out({"error": "baseline and current must be JSON objects {category: count}"})
            return out(anomaly.compare_distributions({str(k): float(v) for k, v in b.items()}, {str(k): float(v) for k, v in c.items()}, sensitivity))
        except (json.JSONDecodeError, TypeError, ValueError) as exc:
            return out({"error": f"invalid input: {exc}"})

    # ---- clarification questions to the user ---------------------------------
    @server.tool(description="Ask the user open questions whose answers change the result (call it ONCE with all of them, "
                             "at most 4). questions: JSON list of {\"id\", \"question\", \"why\", \"options\": [{\"text\", "
                             "\"recommended\": true|false}, ...], \"multi\": false, \"allow_other\": true, \"recommendation\": "
                             "\"what you would do if unanswered\"}. Questions WITH options are shown as a multiple-choice panel above "
                             "the chat bar; questions WITHOUT options are not shown -- put them in your answer under 'Open "
                             "questions'. The call waits up to wait_seconds (default from settings) for the answers: if they "
                             "arrive, continue with them; if not, the result tells you to finish the turn with interim findings "
                             "and the questions, and the answers come as the next message. If the brief says NO QUESTIONS, do "
                             "not call this: decide and state your assumptions. Never ask what you can look up.")
    def ask_user(questions: str, wait_seconds: int = -1, max_questions: int = 0) -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        from . import clarify
        s_ = get_config().settings
        norm = clarify.normalize(questions)
        if not norm["questions"] and not norm["open"]:
            return out({"error": "; ".join(norm["errors"]) or "no questions given"})
        cap = max(1, int(s_.clarify_max_questions))
        if int(max_questions or 0) > cap:
            cap = min(int(max_questions), clarify.MAX_QUESTIONS)          # dashboard design sets go to 5; one multi-ask round to 6
        norm["questions"] = norm["questions"][:cap]
        # v7.1 memory: a question the conversation (or the person) already settled is not asked again
        decided_now: List[Dict[str, Any]] = []
        try:
            from . import memory
            decs = memory.active_decisions(ids["user_id"], ids["conversation_id"], target) if _modes()["memory"] != "off" else []
            keep = []
            for q in norm["questions"]:
                d = memory.covers_question(decs, q.get("question", ""))
                if d:
                    decided_now.append({"question": q.get("question"), "decided": f"{d['k']}: {d['v']}", "scope": d["scope"]})
                else:
                    keep.append(q)
            norm["questions"] = keep
        except Exception as exc:  # noqa: BLE001
            log.info("decision check skipped: %s", exc)
        if decided_now and not norm["questions"] and not norm["open"]:
            return out({"posted": False, "mode": "already_decided", "decided": decided_now,
                        "instruction": "Every question here was already settled earlier in this conversation (memory engine): apply the decisions shown and carry on without asking."})
        if os.environ.get("DAA_NO_QUESTIONS") == "1":
            return out({"posted": False, "mode": "no_questions", "questions": [q["question"] for q in norm["questions"] + norm["open"]],
                        "instruction": clarify.tool_instruction({}, False, no_questions=True)})
        if not norm["questions"]:
            return out({"posted": False, "mode": "open_only", "open_questions": [q["question"] for q in norm["open"]], "decided": decided_now,
                        "instruction": "None of these can be shown as multiple choice. Finish the turn with what you have and list them under "
                                       "'Open questions', each with the default you would take; the user answers in the next message."})
        qset = clarify.post(ids["user_id"], ids["conversation_id"], norm["questions"], source="claude")
        if decided_now:
            qset["decided"] = decided_now
        wait = int(s_.clarify_wait_sec) if int(wait_seconds) < 0 else max(0, min(int(wait_seconds), 15 * 60))
        import time as _t
        clarify.set_flags(ids["user_id"], ids["conversation_id"], qset["set_id"], wait_sec=wait, wait_until=_t.time() + wait)
        answered = clarify.wait_for_answers(ids["user_id"], ids["conversation_id"], qset["set_id"], wait) if wait else None
        if not answered:
            clarify.set_flags(ids["user_id"], ids["conversation_id"], qset["set_id"], deferred=True)       # late answers go in as the next message
        if answered and answered.get("status") == "answered":
            clarify.set_flags(ids["user_id"], ids["conversation_id"], qset["set_id"], delivered=True)
            return out({"posted": True, "set_id": qset["set_id"], "answered": True, "answers": answered["answers"],
                        "answers_text": clarify.answers_text(answered), "instruction": clarify.tool_instruction(answered, True),
                        **({"warnings": norm["errors"]} if norm["errors"] else {})})
        if answered and answered.get("status") == "skipped":
            return out({"posted": True, "set_id": qset["set_id"], "answered": False, "skipped": True,
                        "instruction": "The user skipped the questions: proceed with your recommended option for each and list the assumptions under 'Assumptions'."})
        return out({"posted": True, "set_id": qset["set_id"], "answered": False, "waited_sec": wait,
                    "instruction": clarify.tool_instruction(qset, False, open_count=len(norm["open"])),
                    **({"warnings": norm["errors"]} if norm["errors"] else {})})

    # ---- ETL build (from the attached documents; Informatica) ----------------
    @server.tool(description="ETL load plan assembled from the attached documents (mapping workbook SQL sheets, DDL, blueprint): "
                             "every object the scripts create or load (views, stage tables, the final table) in dependency order, "
                             "with per step the actions and where their SQL is, load type, the table-level rules / data-quality "
                             "rules / SQL-logic notes that name the object, external sources, job-control markers, risk flags, "
                             "validation hints, and a Mermaid lineage diagram. A final table that is both created (DDL) and loaded "
                             "appears as two steps (create, load). Start here for 'give me the SQL to load the final table', "
                             "'what staging tables do I need', 'build the ETL/mapping'. doc_ids: comma-separated to restrict. "
                             "Nothing is executed.")
    def etl_plan(doc_ids: str = "") -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        from . import etlplan
        dl = [int(x) for x in str(doc_ids).replace(";", ",").split(",") if x.strip().isdigit()] if doc_ids else None
        plan = etlplan.build(ids["user_id"], ids["conversation_id"], dl)
        if plan.get("error"):
            return out(plan)
        # keep the result compact: the full rules live in etl_step / informatica_spec
        slim = dict(plan)
        slim["steps"] = [{k: v for k, v in s.items() if k not in ("logic_notes", "dq_checks", "rules", "rule")}
                         | {"rules": [f"{r.get('Rule #', r.get('Rule#', '?'))}: {r.get('Task', '')}" for r in (s.get("rules") or [])][:8],
                            "dq_checks": len(s.get("dq_checks") or []), "logic_notes": len(s.get("logic_notes") or [])} for s in plan["steps"]]
        slim["rules"] = [{k: (v[:160] if isinstance(v, str) else v) for k, v in r.items() if k not in ("doc_id", "part_id")} for r in plan["rules"][:12]]
        slim.pop("dq_rules", None)
        return out(slim)

    @server.tool(description="One step of the ETL plan with its full SQL (drop/create/insert statements as written in the documents, "
                             "job-control markers listed) plus the rules, data-quality checks and SQL-logic notes for that object. "
                             "validate=true (default) also runs the read-only static + 1-row dry-run validation on the SELECT body of "
                             "each CREATE VIEW / CREATE TABLE AS / INSERT ... SELECT here, so the developer learns which referenced "
                             "objects exist in this database; the statements themselves are never executed. sql_offset/sql_length "
                             "chunk long statements.")
    def etl_step(step: int, validate: bool = True, doc_ids: str = "", sql_offset: int = 0, sql_length: int = 30000) -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        from . import etlplan
        dl = [int(x) for x in str(doc_ids).replace(";", ",").split(",") if x.strip().isdigit()] if doc_ids else None
        plan = etlplan.build(ids["user_id"], ids["conversation_id"], dl)
        if plan.get("error"):
            return out(plan)
        res = etlplan.step_sql(ids["user_id"], ids["conversation_id"], plan, int(step))
        if res.get("error"):
            return out(res)
        st = next(s for s in plan["steps"] if s["step"] == int(step))
        res.update({"stage": st.get("stage"), "depends_on": st["depends_on"], "reads_external": st["reads_external"], "load_type": st["load_type"],
                    "rules": st.get("rules"), "dq_checks": st.get("dq_checks"), "logic_notes": st.get("logic_notes"),
                    "validation_hints": st.get("validation"), "primary_key": st.get("primary_key"), "ddl_columns": st.get("ddl_columns")})
        off = max(0, int(sql_offset)); ln = max(500, min(int(sql_length), 60000))
        for s_ in res["statements"]:
            full = s_["sql"]
            if validate and s_["action"] in ("create view", "create table as", "insert", "merge"):
                body = etlplan.select_body(full)
                if body:
                    v = sqlintel.validate(target, body, True)
                    s_["validation"] = {k: v.get(k) for k in ("ok", "errors", "warnings", "executed", "columns", "elapsed_ms") if k in v}
                    if v.get("columns"):
                        s_["validation"]["columns"] = f"{len(v['columns'])} columns"
            s_["chars"] = len(full)
            s_["sql"] = full[off:off + ln]
            s_["has_more"] = off + ln < len(full)
        return out(res)

    @server.tool(description="Informatica design specification generated from the ETL plan, as Markdown. step=0: the project "
                             "specification (approach, DDL to deploy, lineage + load order table and diagram, workflow / taskflow "
                             "sequence with parallel groups, parameters and parameter file, mapping/session summaries, validation "
                             "checkpoints, reuse candidates, open points). step=N: the detailed mapping + session (+ IDMC mapping task) "
                             "specification of one step with its SQL override ($$JOB_CONTROL_DT substituted), rules, DQ checks, "
                             "column mapping and read-only validation SQL. platform: both (default), powercenter or idmc. "
                             "save_as: a file name -> the Markdown is saved as a downloadable .md file for the user and only a "
                             "summary is returned (use this for the deliverable instead of pasting the text).")
    def informatica_spec(step: int = 0, platform: str = "both", save_as: str = "", doc_ids: str = "") -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        from . import informatica
        dl = [int(x) for x in str(doc_ids).replace(";", ",").split(",") if x.strip().isdigit()] if doc_ids else None
        res = informatica.spec(ids["user_id"], ids["conversation_id"], int(step), platform, dl)
        if res.get("error"):
            return out(res)
        if save_as:
            try:
                info = filegen.create_file(ids["user_id"], ids["conversation_id"], target.env, target.db, "md", save_as, res["markdown"], None, None)
            except filegen.FileError as exc:
                return out({"error": str(exc)})
            heads = [ln.strip("# ").strip() for ln in res["markdown"].splitlines() if ln.startswith("#")][:30]
            return out({"ok": True, "file": info, "project": res.get("project"), "step": res.get("step", 0), "names": res.get("names"),
                        "sections": heads, "chars": res["chars"],
                        "message": f"Specification saved as {info['file_name']} ({res['chars']} chars); it appears in the answer with preview and download. "
                                   "Summarise its key decisions in the answer; do not paste the file."})
        return out(res)

    @server.tool(description="Data-driven chart proposals for a dataset when the user has not said how they want it shown: "
                             "1-3 ready specs with the reason for each (time -> line, few categories -> bar, two dimensions -> "
                             "heatmap, two measures -> scatter...). Adjust titles to the question, then render_chart.")
    def recommend_visuals(dataset: str, max_charts: int = 3) -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        return out(viz.recommend(ids["user_id"], ids["conversation_id"], dataset, max(1, min(int(max_charts), 4))))

    # ---- charts and files ----------------------------------------------------
    @server.tool(description="Draw an interactive chart in the answer (zoom, tooltips, PNG download). spec is a JSON object: "
                             '{"type": ..., "title": str, "labels": [x categories], "series": [{"name": str, "values": [numbers]}], '
                             '"x_label", "y_label", "stacked": bool, "note": str}. Types and their value shapes: '
                             "bar, horizontal_bar, stacked_bar, line, area, mixed (each series has type bar|line), radar, pie, doughnut, funnel: "
                             "labels + series values; scatter: values are [x, y] pairs, no labels; histogram: raw numbers in one series "
                             '(+ "bins"); boxplot: series values is a list of raw-number groups, one per label; candlestick: values '
                             '[open, close, low, high] per label; heatmap: "labels" (x), "y_labels", series[0].values = matrix rows; '
                             'gauge: {"value", "min", "max", "unit"}; treemap / sunburst: "data": [{"name", "value" | "children": [...]}]; '
                             'sankey: "nodes": [names], "links": [{"source", "target", "value"}]. '
                             'FROM A DATASET (preferred): {"type": "line", "title": str, "dataset": "monthly_orders", "x": "ORDER_MONTH", '
                             '"y": ["ORDERS", "REVENUE"]} or "series_by": "CHANNEL" with a single "y" for one series per channel '
                             "(dataset must have at most 2000 rows: aggregate first). Pick the type that fits: trends -> line/area, "
                             "composition -> stacked_bar/treemap/pie, flows -> sankey, distribution -> histogram/boxplot, "
                             "two measures -> scatter, matrix of two dimensions -> heatmap, one KPI vs target -> gauge. "
                             'LOOK: "colors": [hex...] or "palette": "purple|blue|green|orange|teal|grey|spectrum" (shades of one hue); '
                             '"style": [..] from dark, minimal, pastel, vivid, monochrome, colorblind, no_gridlines, no_legend, labels, '
                             "smooth, gradient, percent, large_fonts, sorted, horizontal, stacked, thin_lines, thick_lines, no_markers, "
                             "transparent -- use them whenever the user describes how the chart should look. "
                             'FINE CONTROL (specific design requests): "legend": {"position": "top|bottom|left|right", "bold": true, '
                             '"font_size": 13, "color": "#.."}; "title_style": {"font_size", "bold", "color", "align"}; "x_axis"/"y_axis": '
                             '{"label", "rotate": 45, "font_size", "min", "max", "format": "percent|thousands|currency", "hide": bool}; '
                             '"font": {"family", "size"}; "background": "#fff"; "series_style": {"<series name>": {"color", "width", '
                             '"dashed": true, "type": "line|bar", "area": true}}; "image": {"source": "doc:3" | "file:12", "position": '
                             '"top-right", "width": 90, "opacity": 0.9} overlays a logo; "options": {...} is merged into the final Apache '
                             'ECharts option for anything else (e.g. {"legend": {"textStyle": {"fontWeight": "bold"}}}). "type": "custom" '
                             'with "option": {...} draws a full ECharts option you wrote (no functions; formatter strings allowed). '
                             "To change an existing chart, call list_charts, copy its spec, apply the change and render_chart again.")
    def render_chart(spec: str) -> str:
        ids = _ids()
        try:
            raw = json.loads(spec) if isinstance(spec, str) else spec
            if isinstance(raw, dict) and raw.get("dataset"):
                raw = datasets.chart_data(ids["user_id"], ids["conversation_id"], raw)
            normalised = filegen.validate_chart(raw)
            filegen.resolve_chart_images(ids["user_id"], ids["conversation_id"], [normalised])
        except (filegen.FileError, datasets.DatasetError, json.JSONDecodeError) as exc:
            return out({"error": str(exc)})
        res = {"ok": True, "chart": normalised,
               "message": "Chart rendered in the answer; refer to it by its title, do not repeat the data as a table."}
        if normalised.get("image") and not normalised["image"].get("data_url"):
            res["warning"] = f"image {normalised['image'].get('source')} could not be loaded (image_info to check it); chart drawn without it"
        return out(res)

    @server.tool(description="Draw a diagram in the answer from Mermaid text: flowchart TD/LR, erDiagram, sequenceDiagram, "
                             "gantt, stateDiagram-v2, pie, mindmap, timeline. Use it for data flows, join paths, process "
                             "steps, lineage. For a database ERD prefer erd_diagram. The user sees it rendered and can "
                             "download it as PNG/SVG.")
    def render_diagram(mermaid: str, title: str = "") -> str:
        code = (mermaid or "").strip()
        if not code:
            return out({"error": "mermaid text is empty"})
        if len(code) > 20000:
            return out({"error": "diagram is too long (20000 chars max)"})
        return out({"ok": True, "diagram": {"code": code, "title": (title or "")[:120]},
                    "message": "Diagram rendered in the answer; refer to it by its title."})

    @server.tool(description="Build an entity-relationship diagram (Mermaid erDiagram) for the given tables from the catalog: "
                             "primary/foreign keys and the relationships between them. tables: JSON list or comma-separated "
                             "names (schema optional). include_columns: keys (default) | all | none. The diagram is shown in "
                             "the answer; pass the returned mermaid to add_diagram to put it in a report.")
    def erd_diagram(tables: str, include_columns: str = "keys", title: str = "") -> str:
        raw = tables
        if isinstance(raw, str):
            t = raw.strip()
            try:
                raw = json.loads(t) if t.startswith("[") else [x for x in t.replace(";", ",").split(",")]
            except json.JSONDecodeError:
                raw = [x for x in t.split(",")]
        res = catalog.erd(target, [str(x) for x in raw if str(x).strip()], include_columns if include_columns in ("keys", "all", "none") else "keys")
        if "error" in res:
            return out(res)
        res["diagram"] = {"code": res["mermaid"], "title": title or "Entity relationships: " + ", ".join(t.split(".")[-1] for t in res["tables"][:4])}
        res["ok"] = True
        return out(res)

    @server.tool(description="Create a downloadable file for the user. kind: pdf, docx (Word), xlsx, csv, txt, md, sql, json, html. "
                             'For csv/xlsx pass content as JSON {"columns": [...], "rows": [[...]]} (xlsx also accepts '
                             '{"sheets": [{"name", "columns", "rows"}]}), or reference datasets: {"dataset": "orders"} / '
                             '{"sheets": [{"name": "Orders", "dataset": "orders"}, {"name": "By month", "dataset": "monthly"}]} '
                             "(full rows are written). xlsx gets styled Excel tables and NATIVE Excel charts. "
                             "For pdf, docx and html pass light markdown (# headings, paragraphs, - bullets, 1. lists, | pipe | tables |, "
                             "```sql fences```, > quotes, [[image:doc:3 | width=40% | align=left | caption]] to place an uploaded or "
                             "generated image) and a title; pdf is typeset with page numbers, docx is an editable Word document with "
                             "real headings/tables/TOC, html is a self-contained interactive page (live charts, sortable tables). "
                             "html also accepts complete HTML you wrote (libs: comma-separated echarts, d3, mermaid to inline those "
                             "libraries for your own script; the page runs sandboxed and offline, so nothing else loads). "
                             'THEME (design requests): theme JSON {"orientation": "landscape", "paper": "letter", "accent": "#0076BC", '
                             '"brand": "#hex" (derives heading/table colours), "font": {"family": "Calibri", "size": 11}, "logo": '
                             '{"source": "doc:3", "position": "cover|header|both", "width_mm": 30}, "cover": false, "toc": true, '
                             '"number_headings": true, "brand_line": "...", "header_text", "footer_text", "margins_mm": 15, '
                             '"wide_tables": "landscape|shrink", "table_font_pt": 8, "chart_style": ["minimal"], "preset": "minimal|dark"}. '

                             'For sql pass the SQL text, or {"query_ids": [12, 15]} to export logged queries with their purposes, '
                             "formatted and documented. For txt pass text. "
                             "CHARTS: pass charts as a JSON list of chart specs (same format as render_chart, dataset references "
                             "allowed); put [[chart:1]], [[chart:2]] on their own lines in pdf/html markdown where each belongs "
                             "(unplaced ones go at the end); in xlsx they become native charts on a Charts sheet. "
                             "For a multi-section report with an appendix of the queries, use plan_report/build_report instead.")
    def create_file(kind: str, file_name: str, content: str, title: str = "", charts: str = "", theme: str = "", libs: str = "") -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context; files cannot be created here"})
        try:
            raw_content = content
            content = _resolve_datasets(ids, content)
            problems: List[str] = []
            chart_specs = _chart_list(ids, charts, problems)
            asked = len(chart_specs) + len(problems)
            info = filegen.create_file(ids["user_id"], ids["conversation_id"], target.env, target.db, kind, file_name,
                                       content, title or None, chart_specs or None, theme or None, libs or None,
                                       chart_problems=problems, charts_requested=asked, raw_content=raw_content)
        except json.JSONDecodeError as exc:
            return out({"error": f"charts is not valid JSON: {exc}"})
        except (datasets.DatasetError, filegen.FileError) as exc:
            return out({"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            log.exception("create_file failed")
            return out({"error": f"Could not create the file: {type(exc).__name__}: {str(exc)[:200]}"})
        man = info.get("manifest") if isinstance(info.get("manifest"), dict) else None
        res: Dict[str, Any] = {"ok": True, "file": info,
                               "message": f"File {info['file_name']} is ready; it appears in the answer with a download button. "
                                          "Mention it by name, do not paste its contents."}
        if man:                                                      # the truth about what was written, read back from the stored file
            from . import manifest as _manifest
            res["written"] = _manifest.summary(man)
            res["message"] += (" `file.manifest` lists what the file REALLY contains (read back from disk): describe the file only from it."
                               " file_info reads it back again at any time.")
            if man.get("warnings"):
                res["warnings"] = man["warnings"]
                res["message"] = "File " + info["file_name"] + " was written, but NOT everything that was asked for is in it; read `warnings`. " + res["message"]
        return out(res)

    @server.tool(description="Read back a file this conversation produced and say what it REALLY contains (read from the stored file, not from the request "
                             "that built it). file: a file id (12 or file:12) or its name (see list_files). xlsx: every sheet with rows x columns, formulas, "
                             "native charts (with titles) and conditional formats; docx / pptx / pdf / html: headings or slides or pages, tables, images, charts. "
                             "Use it before you describe a file's sheets or charts, and after a rebuild to confirm the change.")
    def file_info(file: str) -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        try:
            return out({"ok": True, **filegen.file_info(ids["user_id"], ids["conversation_id"], file)})
        except filegen.FileError as exc:
            return out({"error": str(exc)})

    @server.tool(description="Save a chart as a standalone image file: format png (default), jpeg or svg (vector). spec is "
                             "the same JSON as render_chart (dataset references allowed). width/height in pixels "
                             "(default 1200x650). Use when the user asks for an image, a slide-ready graphic or a picture "
                             "to paste; render_chart alone already lets them download a PNG from the answer.")
    def create_image(spec: str, format: str = "png", file_name: str = "", width: int = 1200, height: int = 650) -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        try:
            raw = json.loads(spec) if isinstance(spec, str) else spec
            if isinstance(raw, dict) and raw.get("dataset"):
                raw = datasets.chart_data(ids["user_id"], ids["conversation_id"], raw)
            info = filegen.create_image(ids["user_id"], ids["conversation_id"], target.env, target.db, raw, format, file_name, width, height)
        except json.JSONDecodeError as exc:
            return out({"error": f"spec is not valid JSON: {exc}"})
        except (datasets.DatasetError, filegen.FileError) as exc:
            return out({"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            log.exception("create_image failed")
            return out({"error": f"Could not create the image: {type(exc).__name__}: {str(exc)[:200]}"})
        return out({"ok": True, "file": info, "message": f"Image {info['file_name']} is ready (download button in the answer)."})

    @server.tool(description="Charts already drawn in this conversation (most recent first) with their full specs, so a "
                             "design change ('make the legend bold', 'use our blue', 'switch to a bar chart') can be applied "
                             "to the right one: copy the spec, change what was asked, render_chart it again (or add_chart / "
                             "create_image). Also lists charts inside built reports.")
    def list_charts(limit: int = 10) -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        return out(_recent_charts(ids["user_id"], ids["conversation_id"], max(1, min(int(limit or 10), 40))))

    @server.tool(description="Files generated in this conversation (ids, names, kinds, sizes, when) and uploaded images, "
                             "so an existing file can be restyled or an image reused: pass file:<id> / doc:<id> as an image "
                             "source. kind filter: image | document | all.")
    def list_files(kind: str = "all", limit: int = 30) -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        return out(_recent_files(ids["user_id"], ids["conversation_id"], (kind or "all").lower(), max(1, min(int(limit or 30), 100))))

    @server.tool(description="Understand an image before using it: size, format, transparency, DPI, dominant colours, whether it "
                             "is a single-colour mark (logo), its background colour, and what kind of image it looks like "
                             "(logo, photo, chart, screenshot, diagram). source: doc:<id> (uploaded image, see list_documents) or "
                             "file:<id> (generated image). Use the answer to decide on recolouring, background removal or placement.")
    def image_info(source: str) -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        from . import images as _images
        try:
            data, ext = _images.load_source(ids["user_id"], ids["conversation_id"], source)
            info = _images.info(data, ext)
        except ValueError as exc:
            return out({"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            return out({"error": f"could not read the image: {type(exc).__name__}: {str(exc)[:200]}"})
        info["source"] = source
        info["usage"] = ("Place it with [[image:%s | width=40%% | caption]] in create_file markdown, add_image in a report, "
                         '"image": {"source": "%s"} on a chart, or theme logo {"source": "%s"}. image_transform recolours / '
                         "trims / removes the background / resizes." % (source, source, source))
        return out(info)

    @server.tool(description="Transform an uploaded or generated image and save the result as a new file (png by default). "
                             'ops: JSON list applied in order, e.g. [{"op": "remove_background"}, {"op": "trim"}, '
                             '{"op": "recolor", "to": "#0076BC"}] (recolour a one-colour logo to the report accent: "to" may be '
                             'a hex, a named colour or "accent"), {"op": "tint", "to": "#..", "strength": 0.6} (blend a photo or '
                             'multi-colour image toward a colour), {"op": "resize", "width": 800} / {"max": 1600}, '
                             '{"op": "crop", "box": [left, top, right, bottom]} or {"op": "crop", "aspect": "16:9"}, '
                             '{"op": "grayscale"}, {"op": "invert"}, {"op": "opacity", "value": 0.5}, {"op": "pad", "px": 20, '
                             '"color": "#fff"}, {"op": "rotate", "degrees": 90}, {"op": "flip", "axis": "h|v"}, '
                             '{"op": "convert", "to": "png|jpeg"}. SVG sources support recolor and convert. Returns the new '
                             "file (file:<id>) to use anywhere an image source is accepted. Very large images are handled; "
                             "downscale with resize when a document does not need the full resolution.")
    def image_transform(source: str, ops: str, file_name: str = "", format: str = "") -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        from . import images as _images
        try:
            op_list = json.loads(ops) if isinstance(ops, str) else ops
            if isinstance(op_list, dict):
                op_list = [op_list]
            if not isinstance(op_list, list) or not op_list:
                return out({"error": 'ops must be a JSON list like [{"op": "recolor", "to": "#0076BC"}]'})
            if format:
                op_list = op_list + [{"op": "convert", "to": format}]
            data, ext = _images.load_source(ids["user_id"], ids["conversation_id"], source)
            new, new_ext, notes = _images.transform(data, op_list, ext, "#0076BC")
        except json.JSONDecodeError as exc:
            return out({"error": f"ops is not valid JSON: {exc}"})
        except ValueError as exc:
            return out({"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            log.exception("image_transform failed")
            return out({"error": f"could not transform the image: {type(exc).__name__}: {str(exc)[:200]}"})
        kind = "jpeg" if new_ext == "jpg" else new_ext
        base = (file_name or "").strip() or f"image_{str(source).replace(':', '_')}"
        info = filegen.store_file(ids["user_id"], ids["conversation_id"], target.env, target.db, kind, base, new)
        after = _images.info(new, kind)
        return out({"ok": True, "file": info, "source": f"file:{info['file_id']}", "applied": notes,
                    "result": {k: after.get(k) for k in ("width", "height", "format", "has_alpha", "dominant_colors", "monochrome")},
                    "message": f"Image saved as {info['file_name']} (file:{info['file_id']}); use that source in documents, charts or a theme logo."})

    def _with_query_appendix(body: str, user_id: int, conversation_id: int) -> str:
        """A hand-written page cites the queries behind it: a 'Queries used' section (id, purpose, rows, time, SQL; all escaped) is appended from this conversation's
        queries unless the page already has one."""
        import html as _html
        if re.search(r"queries used|query appendix|<h\d[^>]*>\s*queries", body, re.I):
            return body
        try:
            from . import queries as _q
            ids_ = _q.list_ok_ids(user_id, conversation_id, 20)
        except Exception:  # noqa: BLE001
            return body
        items = []
        for qid in ids_:
            r = _q.load_result(user_id, conversation_id, qid) or {}
            items.append("<details><summary>Q%d &middot; %s &middot; %s rows &middot; %s ms</summary><pre style='white-space:pre-wrap;font-size:12px'>%s</pre></details>" % (
                qid, _html.escape(str(r.get("purpose") or "query")[:120]), _html.escape(str(r.get("row_count"))), _html.escape(str(r.get("elapsed_ms"))), _html.escape(str(r.get("sql") or ""))))
        if not items:
            return body
        sec = "<section class='daa-queries' style='margin-top:24px;font-family:inherit'><h2 style='font-size:16px'>Queries used</h2>" + "".join(items) + "</section>"
        return body.replace("</body>", sec + "</body>", 1) if "</body>" in body.lower() else body + sec

    @server.tool(description="Show a custom interactive visual written in HTML/JS directly in the answer (and save it as an html "
                             "file). Use it when render_chart's spec cannot express what the user wants: bespoke D3 or ECharts "
                             "scripting, small dashboards, animated or linked views, custom legends/annotations. Write a complete "
                             "fragment or page; set libs to inline the libraries you use (echarts, d3, mermaid -- nothing else "
                             "can load: the page runs sandboxed and offline, so no CDN script tags, no fetch, no images by URL; "
                             "use [[image:doc:N]] placeholders or data URLs for pictures and put the data inline as JSON). "
                             "height: pixels for the frame in the chat (default 480). The user gets Expand / Open in new tab / "
                             "download. Prefer render_chart for ordinary charts; it is cheaper and prints in reports.")
    def render_html_visual(html: str, title: str = "", height: int = 480, libs: str = "echarts", file_name: str = "") -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        body = (html or "").strip()
        if not body:
            return out({"error": "html is empty"})
        if len(body) > 600_000:
            return out({"error": "html is too long (600000 chars max); put the data in a dataset and summarise it"})
        try:
            body = _with_query_appendix(body, ids["user_id"], ids["conversation_id"])
            data = filegen.render("html", body, title or None, None, target.env, target.db, ids["user_id"], ids["conversation_id"], None, libs)
            name = (file_name or "").strip() or re.sub(r"[^\w-]+", "_", title or "visual").strip("_") or "visual"
            info = filegen.store_file(ids["user_id"], ids["conversation_id"], target.env, target.db, "html", name, data)
        except Exception as exc:  # noqa: BLE001
            log.exception("render_html_visual failed")
            return out({"error": f"could not build the visual: {type(exc).__name__}: {str(exc)[:200]}"})
        visual = {"file_id": info["file_id"], "title": (title or info["file_name"])[:160], "height": max(200, min(int(height or 480), 2000)),
                  "file_name": info["file_name"]}
        return out({"ok": True, "file": info, "visual": visual, "hand_written": True,
                    "message": f"Visual shown in the answer and saved as {info['file_name']}; refer to it by its title.",
                    "note": "This page is hand-written HTML: it did NOT go through the document quality check (captions, charts with data, narrative, cited queries). "
                            "A 'Queries used' section was added from this conversation's queries. For a report people will rely on, use plan_document -> write_section / add_chart / "
                            "add_table -> build_document (format html) instead, and say in the answer when you fell back to a hand-written page."})

    # ---- dashboards ----------------------------------------------------------
    def _dash(fn):
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        from .dashboard import spec as dspec
        try:
            return out(fn(ids["user_id"], ids["conversation_id"]))
        except (dspec.DashboardError, datasets.DatasetError, filegen.FileError) as exc:
            return out({"error": str(exc)})
        except json.JSONDecodeError as exc:
            return out({"error": f"invalid JSON: {exc}"})
        except Exception as exc:  # noqa: BLE001
            log.exception("dashboard tool failed")
            return out({"error": f"{type(exc).__name__}: {str(exc)[:200]}"})

    @server.tool(description="STEP 1 of a dashboard (always, before building): the vision engine reads the request and the datasets "
                             "of this conversation (measures, dimensions, time axes) and returns (a) the VISION: purpose, audience, "
                             "what each dataset offers, suggested KPIs/panels/filters, gaps to fix first (e.g. no dataset yet, no time "
                             "column, data too large) and (b) the multiple-choice QUESTIONS to put to the user with ask_user "
                             "(purpose, data scope / measures / window, content & layout, look & feel, interactive or static), each with "
                             "the recommended option marked; what the request already settles is skipped. Extract the data FIRST "
                             "(one dataset per subject at the grain the panels need), then call this, then ask_user(max_questions=5), "
                             "then propose_dashboard with the answers. dataset_names: comma-separated to restrict.")
    def dashboard_questions(request: str, dataset_names: str = "") -> str:
        def go(u, c):
            from .dashboard import planner
            names = [x.strip() for x in (dataset_names or "").split(",") if x.strip()] or None
            vision = planner.analyze(request, u, c, None, names)
            qs = planner.questions(vision, {})
            res = {"vision": vision, "questions": qs["questions"], "skipped": qs["skipped"], "gaps": qs["gaps"]}
            if os.environ.get("DAA_NO_QUESTIONS") == "1":
                res["instruction"] = "NO QUESTIONS is set: take the recommended option of each question, state them under 'Assumptions', and go on to propose_dashboard."
            elif qs["questions"]:
                res["instruction"] = (f"Call ask_user ONCE with these {len(qs['questions'])} questions (pass them as given, max_questions=5), then propose_dashboard "
                                      "with the answers. Fix the gaps first if any are listed; do not build before the user has answered or the wait has elapsed.")
            else:
                res["instruction"] = "Everything is settled by the request; go on to propose_dashboard."
            return res
        return _dash(go)

    @server.tool(description="STEP 2: turn the vision + the user's answers into a dashboard spec draft (title, theme, layout, interactivity, "
                             "KPIs, panels, filters) that you then review, adjust and pass to plan_dashboard. answers: JSON object keyed "
                             "by question id -> chosen option text(s) (from ask_user's answers; {} takes every recommended option). "
                             'overrides: optional JSON merged into the draft (e.g. {"title": "...", "theme": {"accent": "#1B7F4F"}}).')
    def propose_dashboard(request: str, answers: str = "", title: str = "", overrides: str = "", dataset_names: str = "") -> str:
        def go(u, c):
            from .dashboard import planner
            names = [x.strip() for x in (dataset_names or "").split(",") if x.strip()] or None
            vision = planner.analyze(request, u, c, None, names)
            ans = json.loads(answers) if isinstance(answers, str) and answers.strip() else (answers or {})
            if isinstance(ans, list):                                    # ask_user's answers list -> {id: choices}
                ans = {a.get("id"): (a.get("choice") or a.get("choices") or a.get("other") or a.get("text")) for a in ans if isinstance(a, dict)}
            ov = json.loads(overrides) if isinstance(overrides, str) and overrides.strip() else (overrides or {})
            draft = planner.plan_from(vision, ans if isinstance(ans, dict) else {}, title, ov if isinstance(ov, dict) else {})
            return {"draft": draft, "gaps": vision.get("gaps"), "message": "Review the draft (titles, which measure per panel, filters), adjust it, then plan_dashboard(spec=<json>) and build_dashboard."}
        return _dash(go)

    @server.tool(description="STEP 3: register the dashboard spec (JSON; see propose_dashboard for the shape: title, subtitle, purpose, audience, "
                             'theme {preset: spectrum|dark|minimal|executive|paper, accent, palette, font, density, logo}, layout {columns, kpi_row, row_height, header}, '
                             'interactivity {mode: interactive|static, cross_filter, drill, filters: [{label, column, type: select|multiselect|daterange|search|range}]}, '
                             'time {column, grain, window}, kpis [{label, dataset, measure, agg, format, compare, target, good_when}], '
                             'panels [{id, title, type: bar|horizontal_bar|stacked_bar|line|area|pie|doughnut|heatmap|treemap|scatter|funnel|histogram|boxplot|table|text, '
                             'dataset, x, y: [measures], series_by, agg, sort, limit, w (1-12), h (1-3), chart {style, colors, legend...}, note, filter}]). '
                             "Returns the outline and the HANDOFF check (the communicator resolves every panel/KPI/filter against the data and lists "
                             "issues: fix errors with update_dashboard before build_dashboard).")
    def plan_dashboard(spec: str) -> str:
        def go(u, c):
            from .dashboard import spec as dspec, handoff
            d = dspec.create(u, c, spec, target.env, target.db)
            man = handoff.prepare(u, c, d)
            handoff.record(u, c, d, man)
            o = dspec.outline(d)
            o["handoff"] = {"ok": man["ok"], "issues": man["issues"], "stats": man["stats"]}
            o["message"] = ("Handoff clean: build_dashboard(dashboard_id) renders it." if man["ok"] else
                            "Handoff has errors: " + handoff.issues_text(man)[:800] + " -- fix with update_dashboard, then build_dashboard.")
            return o
        return _dash(go)

    @server.tool(description="The feedback loop: change an existing dashboard with patch ops (new version; old versions kept). ops: JSON list of "
                             '{"op": ...}: set {title, subtitle, purpose, notes} | add_panel {panel} | remove_panel {id} | replace_panel {id, panel} | '
                             'update_panel {id, ...fields or patch{}} | move_panel {id, to|after|before} | resize_panel {id, w, h} | reorder {order:[ids]} | add_kpi/update_kpi/remove_kpi | '
                             'add_filter {label, column, type} | remove_filter {column} | set_theme {preset|accent|palette|font|density|corners|logo|palette_from|header_image|footer_image|watermark| '
                             'background|panel_bg|text_color|heading_color|font_scale|heading_font|kpi_style: cards|plain|accent|bars|number_format|title_mark|favicon|background_image|header_text|footer_text|custom_css} | '
                             'set_layout / set_grid {row_height, kpi_columns, header: full|compact|none, footer, sources, panel_numbers, per_row: 1-4} | set_mode {mode: static|interactive} | '
                             'set_interactivity {cross_filter, drill} | set_time / set_window {column, grain, window: "last 90 days"|"year to date"|"current month"} | brand {sources, use} | '
                             'PANELS: set_panel_look {ids|all, style: [labels, no_legend, horizontal, smooth, large_fonts, percent, ...], legend, colors, x_axis, y_axis} | set_panel_type {ids, type, x?, y_dim?} | '
                             'set_panel_measure {ids, y, agg?} | set_panel_dimension {ids, x?, series_by?, limit?, sort?} | annotate {ids, type: line|band|point, value|stat: avg|median|max|min, from, to, x, label, color, style} | '
                             'remove_annotations {ids} | set_compare {ids?, compare: previous_period|none} (previous-window overlay on time panels) | set_drill {ids, path: [REGION, CHANNEL]} (click-through hierarchy with breadcrumb) | '
                             'set_format {ids?, format: number|compact|percent|currency|decimal, decimals, kpis} | duplicate_panel {id, patch} | swap_panels {a, b} | set_panel_note {ids, title|subtitle|note} | '
                             'hero {id} (full-width first panel) | auto_layout {per_row} | add_text {text, title, divider} | add_table {dataset, columns, totals, heat} | add_highlights {position} (computed findings panel) | '
                             'KPIS: set_kpi_target {id, target, good_when} | set_kpi_thresholds {id, bad_below, warn_below, warn_above, bad_above} | reorder_kpis {order} | set_default_filter {column, value} | '
                             'PAGES: split_pages {by: dataset|type|count:N} | merge_pages | add_page | remove_page | rename_page | move_to_page | set_pages | '
                             'POLISH: apply_preset {preset: executive|presentation|print|ops|minimal|mobile} | tidy | rename_all {map} | revert {version} | undo. '
                             "Panels/KPIs/pages are addressed by id, number or title; ids may be 'all' or 'type:bar'. Re-runs the handoff check and returns the diff; then build_dashboard again. "
                             "For plain feedback in the user's words use dashboard_feedback first.")
    def update_dashboard(dashboard_id: int, ops: str, change: str = "") -> str:
        def go(u, c):
            from .dashboard import spec as dspec, handoff
            d, notes = dspec.apply_ops(u, c, int(dashboard_id), ops, change)
            man = handoff.prepare(u, c, d)
            handoff.record(u, c, d, man)
            o = dspec.outline(d)
            o["applied"] = notes
            o["handoff"] = {"ok": man["ok"], "issues": man["issues"], "stats": man["stats"]}
            o["message"] = ("Version %d ready: build_dashboard(%d) renders it." % (d["version"], d["dashboard_id"])) if man["ok"] else ("Handoff errors: " + handoff.issues_text(man)[:800])
            return o
        return _dash(go)

    @server.tool(description="Brand a dashboard from uploaded images: palette (accent + chart colours derived from the images' colours, "
                             "greys/white ignored), header image/logo (position left|right|center), footer image, watermark. sources: comma-separated "
                             "doc:<id> (uploaded, see list_documents/list_files) or file:<id> (e.g. after image_transform). use: comma-separated "
                             "subset of palette, header, footer, watermark (default palette). Returns the derived colours so you can describe them; "
                             "new version -- then build_dashboard. 'use the colours of this image' -> use=palette; 'put this logo in the header "
                             "and footer' -> use=header,footer. Works at planning time too: propose_dashboard(overrides={\"brand\": {...}}).")
    def dashboard_brand(dashboard_id: int, sources: str, use: str = "palette", header_position: str = "right", footer_position: str = "left", opacity: float = 0.06) -> str:
        def go(u, c):
            from .dashboard import spec as dspec, handoff
            d, notes = dspec.apply_ops(u, c, int(dashboard_id), [{"op": "brand", "sources": sources, "use": use, "header_position": header_position, "footer_position": footer_position, "opacity": opacity}],
                                       f"brand from {sources} ({use})")
            man = handoff.prepare(u, c, d)
            handoff.record(u, c, d, man)
            o = dspec.outline(d)
            o["applied"] = notes
            o["brand"] = (man["dashboard"].get("theme") or {}).get("brand")
            o["images"] = {k: bool((man["dashboard"].get("theme") or {}).get(k, {}) and (man["dashboard"]["theme"].get(k) or {}).get("data_url")) for k in ("header_image", "footer_image", "watermark")}
            o["handoff"] = {"ok": man["ok"], "issues": man["issues"]}
            o["message"] = "Brand applied (version %d): build_dashboard(%d) renders it. Tell the user which colours were taken from the image(s)." % (d["version"], d["dashboard_id"])
            return o
        return _dash(go)

    @server.tool(description="FEEDBACK IN THE USER'S WORDS: pass what the user said about an existing dashboard (\"make it dark, drop the pie, add a target line "
                             "at 500 on the activations chart, two per row, show the previous period, drill from region into channel, undo\") and the planner "
                             "translates it into ops, applies them (apply=true, new version), re-runs the handoff and returns: ops applied, the diff, what could NOT "
                             "be mapped (compose those with update_dashboard or ask one question), handoff issues. Then build_dashboard. apply=false only previews the ops.")
    def dashboard_feedback(dashboard_id: int, text: str, apply: bool = True) -> str:
        def go(u, c):
            from .dashboard import spec as dspec, handoff, planner
            d = dspec.load(u, c, int(dashboard_id))
            cols: list = []
            for name in {p.get("dataset") for p in d.get("panels", []) if p.get("dataset")} | {k.get("dataset") for k in d.get("kpis", []) if k.get("dataset")}:
                meta = datasets.get_meta(u, c, name)
                if meta:
                    cols += [x for x in meta.get("columns") or [] if x not in cols]
            imgs = []
            try:
                for doc in documents.list_for_conversation(c, u):
                    if str(doc.get("mime_type") or "").startswith("image/") or str(doc.get("file_name") or "").lower().endswith((".png", ".jpg", ".jpeg", ".svg", ".webp")):
                        imgs.append(f"doc:{doc['doc_id']}")
            except Exception:  # noqa: BLE001
                pass
            res = planner.interpret_feedback(text, d, cols, imgs)
            out_: Dict[str, Any] = {"ops": res["ops"], "understood": res["understood"], "unclear": res["unclear"], "dashboard_id": d["dashboard_id"]}
            if not res["ops"]:
                out_["message"] = "Nothing could be mapped to an op" + (": " + "; ".join(res["unclear"]) if res["unclear"] else "") + ". Compose update_dashboard ops yourself (see its description) or ask the user one question."
                return out_
            if not apply:
                out_["message"] = "Preview only; call again with apply=true or pass these ops to update_dashboard."
                return out_
            nd, notes = dspec.apply_ops(u, c, int(dashboard_id), res["ops"], ("feedback: " + text)[:300])
            man = handoff.prepare(u, c, nd)
            handoff.record(u, c, nd, man)
            o = dspec.outline(nd)
            o.update(out_)
            o["applied"] = notes
            o["diff"] = dspec.diff(d, nd)
            o["handoff"] = {"ok": man["ok"], "issues": [i for i in man["issues"] if i["level"] != "info"], "stats": man["stats"]}
            o["message"] = (("Version %d ready: build_dashboard(%d). " % (nd["version"], nd["dashboard_id"])) if man["ok"] else ("Handoff errors: " + handoff.issues_text(man)[:600] + " ")) + \
                           (("NOT mapped (handle these): " + "; ".join(res["unclear"])) if res["unclear"] else "Everything in the feedback was mapped.")
            return o
        return _dash(go)

    @server.tool(description="Replace a dashboard's whole spec (keeps its id and history; new version). Use update_dashboard for small changes.")
    def replace_dashboard(dashboard_id: int, spec: str, change: str = "replanned") -> str:
        def go(u, c):
            from .dashboard import spec as dspec, handoff
            d = dspec.replace(u, c, int(dashboard_id), spec, change)
            man = handoff.prepare(u, c, d)
            handoff.record(u, c, d, man)
            o = dspec.outline(d); o["handoff"] = {"ok": man["ok"], "issues": man["issues"], "stats": man["stats"]}
            return o
        return _dash(go)

    @server.tool(description="Outline of a dashboard (panels, KPIs, filters, theme, annotations, drill paths, versions, last build + QA, handoff issues); "
                             "version=N reads an older version; compare_to=N adds the diff between that version and the one read.")
    def get_dashboard(dashboard_id: int, version: int = 0, compare_to: int = 0) -> str:
        def go(u, c):
            from .dashboard import spec as dspec
            d = dspec.load(u, c, int(dashboard_id), int(version) or None)
            o = dspec.outline(d)
            o["handoffs"] = (d.get("handoffs") or [])[-3:]
            if compare_to:
                other = dspec.load(u, c, int(dashboard_id), int(compare_to))
                o["diff_from_v%d" % int(compare_to)] = dspec.diff(other, d)
            return o
        return _dash(go)

    @server.tool(description="Dashboards planned/built in this conversation (ids, titles, versions, files).")
    def list_dashboards() -> str:
        def go(u, c):
            from .dashboard import spec as dspec
            items = dspec.list_for_conversation(u, c)
            return {"dashboards": items, "count": len(items)}
        return _dash(go)

    @server.tool(description="STEP 4: build the dashboard: the frontend engine renders one self-contained interactive HTML page (ECharts + the "
                             "dashboard runtime: KPI tiles with sparklines and deltas, charts, global filters, click-to-cross-filter, drill tables, "
                             "light/dark, per-panel PNG/CSV, print, annotations, previous-period overlays, drill-through, highlights) from the handoff manifest, "
                             "saves it as an html file and shows it in the answer (the user can expand it, open it in a new tab, download it). formats: html (default) "
                             "plus optional xlsx (the data behind every panel and KPI, one sheet each), png (screenshot) and pdf (print layout) when Chromium is available. "
                             "Returns QA (panels drawn, script errors -- when Chromium exists), what_changed since the previous build, notes. Build only after the user's "
                             "answers (or NO QUESTIONS) and a clean handoff.")
    def build_dashboard(dashboard_id: int, formats: str = "html", file_name: str = "") -> str:
        def go(u, c):
            from .dashboard import spec as dspec, handoff, frontend
            import time as _time
            d = dspec.load(u, c, int(dashboard_id))
            man = handoff.prepare(u, c, d)
            handoff.record(u, c, d, man)
            if not man["ok"]:
                return {"error": "handoff has errors; fix them first: " + handoff.issues_text(man)[:800], "issues": man["issues"]}
            fmts = [f.strip().lower() for f in re.split(r"[,\s]+", formats or "html") if f.strip()] or ["html"]
            if (d.get("interactivity") or {}).get("mode") == "static" and "png" not in fmts:
                fmts.append("png")                                   # a snapshot dashboard ships with its picture (when Chromium is there)
            base = re.sub(r"[^\w-]+", "_", (file_name or d["title"]).replace(".html", "")).strip("_")[:80] or f"dashboard_{d['dashboard_id']}"
            html_bytes = frontend.render_html(man, u, c)
            files = [filegen.store_file(u, c, target.env, target.db, "html", f"{base}.html", html_bytes)]
            warnings = [f"{i['where']}: {i['text']}" for i in man["issues"] if i["level"] == "warning"]
            notes = [i["text"] for i in man["issues"] if i["level"] == "info"]
            qa = frontend.qa_render(html_bytes)
            if qa.get("checked") and not qa.get("ok"):
                warnings.append("QA: " + ("; ".join(qa.get("errors") or []) or f"{len(qa.get('empty') or [])} panel(s) drew nothing: {', '.join(qa.get('empty') or [])}"))
            if "xlsx" in fmts or "excel" in fmts:
                try:
                    files.append(filegen.store_file(u, c, target.env, target.db, "xlsx", f"{base}_data.xlsx", frontend.render_xlsx(man)))
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"xlsx: {type(exc).__name__}: {str(exc)[:120]}")
            prev_build = (d.get("builds") or [None])[-1]
            what_changed = []
            if prev_build and prev_build.get("version") and prev_build["version"] != d["version"]:
                try:
                    what_changed = dspec.diff(dspec.load(u, c, int(dashboard_id), int(prev_build["version"])), d)
                except Exception:  # noqa: BLE001
                    what_changed = []
            png = None
            if "png" in fmts or "pdf" in fmts:
                png = frontend.render_png(html_bytes)
                if png and "png" in fmts:
                    files.append(filegen.store_file(u, c, target.env, target.db, "png", f"{base}.png", png))
                elif "png" in fmts:
                    warnings.append("png: no Chromium on the server, screenshot skipped")
                if "pdf" in fmts:
                    pdf = frontend.render_pdf(html_bytes)
                    if pdf:
                        files.append(filegen.store_file(u, c, target.env, target.db, "pdf", f"{base}.pdf", pdf))
                    else:
                        warnings.append("pdf: no Chromium on the server, print layout skipped")
            d.setdefault("builds", []).append({"version": d["version"], "at": _time.time(), "file": files[0], "files": files, "warnings": warnings, "qa": qa, "what_changed": what_changed})
            d["builds"] = d["builds"][-20:]
            d["status"] = "BUILT"
            dspec.save(u, c, d)
            dashboard = {"dashboard_id": d["dashboard_id"], "version": d["version"], "title": d["title"], "file_id": files[0]["file_id"], "file_name": files[0]["file_name"],
                         "height": 640 if len(man["panels"]) <= 3 else 820, "panels": len(man["panels"]), "kpis": len(man["kpis"]), "mode": (d.get("interactivity") or {}).get("mode"),
                         "pages": len(man.get("pages") or [])}
            hl = next((p.get("highlight_lines") for p in man["panels"] if p.get("highlights")), None)
            return {"ok": True, "files": files, "dashboard": dashboard, "warnings": warnings, "notes": notes, "stats": man["stats"], "qa": qa, "what_changed": what_changed,
                    **({"highlights": hl} if hl else {}), "window": (d.get("time") or {}).get("window") or "",
                    "message": f"Dashboard '{d['title']}' v{d['version']} is shown in the answer and saved as {files[0]['file_name']}. Describe what it shows in 2-4 lines"
                               + (" (what_changed lists the differences from the previous build: say them)" if what_changed else "") + ", list the assumptions and the notes, "
                               "and invite changes ('make it dark', 'add a target line at 500', 'show the previous period', 'drill from region into channel', 'two per row', 'undo')."}
        return _dash(go)

    # ---- Document Studio (v5.8) ---------------------------------------------
    def _doc(fn):
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        try:
            with report.locked(ids["user_id"], ids["conversation_id"]):     # report tools run one at a time for a conversation, however the model sends them
                return out(fn(ids["user_id"], ids["conversation_id"]))
        except (report.ReportError, datasets.DatasetError, filegen.FileError) as exc:
            return out({"error": str(exc)})
        except json.JSONDecodeError as exc:
            return out({"error": f"invalid JSON: {exc}"})
        except Exception as exc:  # noqa: BLE001
            log.exception("document tool failed")
            return out({"error": f"{type(exc).__name__}: {str(exc)[:200]}"})

    def _answers(answers: Any) -> Dict[str, Any]:
        ans = json.loads(answers) if isinstance(answers, str) and answers.strip() else (answers or {})
        if isinstance(ans, list):
            ans = {a.get("id"): (a.get("choice") or a.get("choices") or a.get("other") or a.get("text")) for a in ans if isinstance(a, dict)}
        return ans if isinstance(ans, dict) else {}

    @server.tool(description="STEP 1 of any document (report, brief, memo, runbook, spec, data dictionary, release notes, test plan, README, "
                             "proposal, post-mortem ...): the vision engine reads the request, the attachments (a sample document whose structure "
                             "must be followed; images for the brand) and the datasets, and returns (a) the VISION: kind, audience, tone, depth, "
                             "formats, the structure to follow (request / sample document / standard outline) with a brief per section, brand asks "
                             "(palette from an image, watermark, header / footer / heading pictures, logo), gaps; (b) the multiple-choice QUESTIONS "
                             "for ask_user (kind, structure, depth, look & brand, formats) with the recommended option marked -- what the request "
                             "settles is skipped. sample_doc: doc:<id> of an uploaded template to follow (optional; detected from the wording too). "
                             "Then ask_user(max_questions=5) -> propose_document -> plan_document -> write the sections -> build_document.")
    def document_questions(request: str, sample_doc: str = "") -> str:
        def go(u, c):
            from .docs import planner
            vision = planner.analyze(request, u, c, None, sample_doc or None)
            qs = planner.questions(vision)
            res = {"vision": vision, "questions": qs["questions"], "skipped": qs["skipped"], "gaps": qs["gaps"]}
            if os.environ.get("DAA_NO_QUESTIONS") == "1":
                res["instruction"] = "NO QUESTIONS is set: take the recommended option of each question, state them under 'Assumptions', and go on to propose_document."
            elif qs["questions"]:
                res["instruction"] = (f"Call ask_user ONCE with these {len(qs['questions'])} questions (max_questions=5), then propose_document with the answers. "
                                      "Fix the gaps first if any are listed (extract the data the document needs).")
            else:
                res["instruction"] = "Everything is settled by the request; go on to propose_document."
            return res
        return _doc(go)

    @server.tool(description="Headings and structure of an uploaded sample / template document (doc:<id> from list_documents): sections in order, "
                             "sub-headings, numbering. Use it when the user says 'follow this structure / template / format', then pass the sections "
                             "to plan_document(structure=...) or update_document([{\"op\": \"apply_structure\", \"sections\": [...]}]).")
    def document_structure_from(doc_id: str) -> str:
        def go(u, c):
            from .docs import planner
            return planner.structure_from(u, c, int(str(doc_id).replace("doc:", "")))
        return _doc(go)

    @server.tool(description="STEP 2: the vision + the user's answers -> a document spec draft: title, kind, audience, tone, depth, formats, theme "
                             "(brand assets included), sections with a brief each. answers: JSON object keyed by question id -> chosen option text(s) "
                             "({} takes every recommended option). overrides: JSON merged into the draft (e.g. {\"title\": \"...\", \"theme\": {\"watermark\": "
                             "{\"text\": \"DRAFT\"}}, \"sections\": [...]}). Review the draft (section briefs = what each section must say), then plan_document.")
    def propose_document(request: str, answers: str = "", title: str = "", overrides: str = "", sample_doc: str = "") -> str:
        def go(u, c):
            from .docs import planner
            vision = planner.analyze(request, u, c, None, sample_doc or None)
            ov = json.loads(overrides) if isinstance(overrides, str) and overrides.strip() else (overrides or {})
            draft = planner.plan_from(vision, _answers(answers), title, ov if isinstance(ov, dict) else {})
            return {"draft": draft, "gaps": vision.get("gaps"), "message": "Review the draft, adjust titles / briefs / theme, then plan_document(spec=<json>). Then write every section (write_section + add_table / add_chart / add_kpis ...) and build_document."}
        return _doc(go)

    @server.tool(description="STEP 3: register the document plan. spec JSON: {title, subtitle, kind, audience, purpose, depth: short|standard|long, "
                             "formats: [pdf|docx|md|html|xlsx], theme: {... as set_report_theme, plus palette_from: [doc:N], watermark: {source|text, opacity, angle}, "
                             "cover_image: {source, position: top|center|bottom|full, width_mm}, header_image / footer_image: {source, position: left|right|center, height_mm}, "
                             "heading_image: {source, height_mm}, number_headings}, structure: {source: 'doc:3' | 'request' | 'kind_default'}, "
                             "sections: [{title, brief}] (order = the document order)}. Returns the report_id and the section ids; fill the sections with "
                             "write_section / add_table / add_chart / add_kpis / add_diagram / add_code / add_image (same tools as reports), then build_document. "
                             "Also accepts a plain sections list of titles.")
    def plan_document(spec: str) -> str:
        def go(u, c):
            from .docs import spec as dspec
            raw = json.loads(spec) if isinstance(spec, str) else spec
            if not isinstance(raw, dict):
                raise report.ReportError("spec must be a JSON object (see propose_document)")
            secs = raw.get("sections") or []
            titles = [s.get("title") if isinstance(s, dict) else s for s in secs]
            rep_o = report.plan(u, c, target.env, target.db, raw.get("title") or "", titles, raw.get("subtitle") or "", raw.get("audience") or "", theme=raw.get("theme") or None)
            rep = report.load(u, c, rep_o["report_id"])
            rep["kind"] = str(raw.get("kind") or "report").lower() if str(raw.get("kind") or "report").lower() in dspec.KINDS else "other"
            rep["formats"] = dspec._formats(raw.get("formats")) or ["pdf"]
            rep["purpose"] = str(raw.get("purpose") or "")[:300]
            rep["depth"] = str(raw.get("depth") or "standard")[:12]
            rep["tone"] = str(raw.get("tone") or "")[:20]
            st = raw.get("structure") if isinstance(raw.get("structure"), dict) else {}
            rep["structure"] = {"source": str(st.get("source") or "request")[:40], "sections": [str(t)[:120] for t in titles if t], **({"file_name": st["file_name"]} if st.get("file_name") else {})}
            for s, src in zip(rep["sections"], secs):
                if isinstance(src, dict) and src.get("brief"):
                    s["brief"] = str(src["brief"])[:600]
            import time as _time
            rep["planning"] = {"kind": rep["kind"], "depth": rep["depth"], "formats": rep["formats"], "planned_at": _time.time()}
            report.save(u, c, rep, "document planned")
            o = dspec.outline(rep)
            o["message"] = ("Document planned (version %d). Write EVERY section against its brief (write_section: finding, number, comparison, meaning; add_table / add_chart / add_kpis for the evidence), "
                            "then build_document(report_id). Formats: %s." % (rep["version"], ", ".join(rep["formats"])))
            return o
        return _doc(go)

    @server.tool(description="USE THIS when the person asks for a report / PDF / Word / HTML / Excel / deck 'of this analysis', 'of the answer', 'with all the answers', "
                             "'detailed': it builds the document FROM the earlier answer(s) of this conversation without you rewriting anything: every heading becomes a "
                             "section in the same order, paragraphs and lists become text, markdown tables become real tables, SQL and code become code blocks, "
                             "{verified, Qn} / Inferred / Open labels become visible badges, charts become chart blocks, a mermaid block or an arrow edge list becomes a "
                             "diagram plus an edge table, and every query the answer cites (Qn) goes into the Queries appendix. Numbers and identifiers are copied, never "
                             "retyped. last: how many of the newest analysis answers to use (default 1); message_ids: JSON list or comma-separated ids instead; "
                             "detail: full (default; keep everything) | summary (the person chose Summary: you may condense). Returns the document outline and what was "
                             "reproduced. Then add at most an executive summary (add_section before s1 / write_section) and a theme, and build_document(report_id). "
                             "Do NOT rewrite or shorten the body: build_document warns when the document holds less than the answer.")
    def report_from_answer(last: int = 1, message_ids: str = "", title: str = "", detail: str = "", formats: str = "pdf") -> str:
        def go(u, c):
            from . import answer_doc
            ids = report._int_list(message_ids) if message_ids else None
            msgs = answer_doc.assistant_messages(u, c, int(last or 1), ids)
            return answer_doc.build_from_answer(u, c, target.env, target.db, msgs, title, str(detail or "").lower(), formats)
        return _doc(go)

    @server.tool(description="The feedback loop for documents (new version, old versions kept): ops JSON list of {\"op\": ...}: "
                             "set {title, subtitle, audience, purpose, kind} | set_theme {theme keys as set_report_theme} | "
                             "brand {sources: 'doc:3[,doc:4]', use: 'palette,watermark,header,footer,heading,cover,logo', header_position, footer_position, opacity, cover_position} | "
                             "apply_structure {sections: [titles | {title, brief}], source: 'doc:3'} (re-shape to a template; existing content kept by matching titles) | "
                             "add_section {title, brief, after|before|position} | remove_section {section, move_blocks_to?} | rename_section {section, title} | "
                             "move_section {section, to|after|before} | set_brief {section, brief} | write_section {section, markdown, replace: true} | "
                             "add_block {section, block: {type, ...}} | update_block {id, text|caption|spec_patch|items|code|width|align} | remove_block {id} | "
                             "move_block {id, section, to|after|before} | set_outputs {formats, file_name} | revert {version}. "
                             "Sections are addressed by id, number or title. Returns the outline + the handoff check; then build_document again.")
    def update_document(report_id: int, ops: str, change: str = "") -> str:
        def go(u, c):
            from .docs import spec as dspec, handoff
            rep, notes = dspec.apply_ops(u, c, int(report_id), ops, change)
            man = handoff.prepare(u, c, rep, list(rep.get("formats") or ["pdf"]))
            handoff.record(u, c, rep, man)
            o = dspec.outline(rep)
            failed = [n[len("FAILED "):] for n in notes if n.startswith("FAILED ")]
            o["applied"] = [n for n in notes if not n.startswith("FAILED ")]
            if failed:
                o["failed"] = failed                          # the other ops in the batch WERE applied; only these need to be sent again, corrected
            o["handoff"] = {"ok": man["ok"], "issues": [i for i in man["issues"] if i["level"] != "info"], "stats": man["stats"]}
            o["message"] = (("Version %d ready: build_document(%d) renders it." % (rep["version"], rep["report_id"])) if man["ok"] else ("Handoff errors: " + handoff.issues_text(man, ("error",))[:800])) \
                + ((" %d of the ops were NOT applied (see failed): fix those and send only them again." % len(failed)) if failed else "")
            return o
        return _doc(go)

    def _document_suggestions(rep: Dict[str, Any], man: Dict[str, Any]) -> List[str]:
        """Concrete next steps for a document, from what it holds and what the quality check says."""
        blocks = [b for sec in rep["sections"] for b in sec["blocks"]]
        kinds = {k: sum(1 for b in blocks if b["type"] == k) for k in ("markdown", "table", "chart", "diagram", "code", "kpis")}
        sug: List[str] = []
        empty = [sec["title"] for sec in rep["sections"] if not sec["blocks"]]
        if empty:
            sug.append("write_section for the empty sections: " + ", ".join(empty[:6]))
        if not kinds["chart"]:
            sug.append("add_chart: a trend or breakdown chart makes the findings visible (spec {type, title, labels, series}); give it a caption that says what to notice")
        if not kinds["table"]:
            sug.append("add_table: the evidence rows behind the numbers (dataset name, or columns + rows)")
        if not kinds["diagram"] and any("lineage" in (sec["title"] or "").lower() or "flow" in (sec["title"] or "").lower() for sec in rep["sections"]):
            sug.append("add_diagram: a Mermaid flowchart for the lineage section (the text goes in `code`, `mermaid` also works)")
        if not report.all_query_ids(rep) and not any(b["type"] == "code" for b in blocks):
            sug.append("cite(report_id, query_ids): list the run_query ids behind the numbers (build_document also cites the conversation's queries automatically when none are cited)")
        for i in man.get("issues", []):
            if i["level"] in ("error", "warning") and i.get("fix"):
                sug.append(f"{i['where']}: {i['text']} -> {i['fix']}")
        sug.append("build_document(%d) renders the document when it reads right" % rep["report_id"])
        return sug[:10]

    @server.tool(description="The feedback interpreter for documents (v6.0): the user's words ('rename the findings section to Key results', 'move the method after the "
                             "appendix', 'add a section on returns', 'shorten the summary', 'landscape with navy headings', 'number the headings', 'also as Word', "
                             "'drop the pdf, markdown only', 'put the logo in the header', 'use its colours', 'watermark DRAFT', 'go back to version 2', 'undo') -> "
                             "update_document ops, applied as a new version (apply=false previews). Returns ops, understood, unclear (handle those yourself with "
                             "update_document or ask once), needs_writing (sections whose text you must now rewrite with write_section against the revised brief), "
                             "the outline and the handoff check; then build_document.")
    def document_feedback(report_id: int, text: str, apply: bool = True) -> str:
        def go(u, c):
            from .docs import planner as _dplanner, spec as dspec, handoff
            rep = report.load(u, c, int(report_id))
            imgs = []
            try:
                for doc in documents.list_for_conversation(c, u):
                    if str(doc.get("mime_type") or "").startswith("image/") or str(doc.get("file_name") or "").lower().endswith((".png", ".jpg", ".jpeg", ".svg", ".webp")):
                        imgs.append(f"doc:{doc['doc_id']}")
            except Exception:  # noqa: BLE001
                pass
            res = _dplanner.interpret_feedback(text, rep, imgs)
            out_: Dict[str, Any] = {"ops": res["ops"], "understood": res["understood"], "unclear": res["unclear"], "needs_writing": res["needs_writing"], "report_id": rep["report_id"]}
            if not res["ops"]:
                man0 = handoff.prepare(u, c, rep, list(rep.get("formats") or ["pdf"]))
                out_["handoff"] = {"ok": man0["ok"], "issues": [x for x in man0["issues"] if x["level"] != "info"], "stats": man0["stats"]}
                out_["suggestions"] = _document_suggestions(rep, man0)
                out_["message"] = ("Nothing in the text maps to an edit" + (" (" + "; ".join(res["unclear"]) + ")" if res["unclear"] else "") + ". The document is at version %d with %d section(s); "
                                   "build_document(%d) renders it as is. What the quality check found and what to do next is in suggestions and handoff; "
                                   "for an edit compose update_document ops yourself (see its description) or ask the user once." % (rep.get("version", 1), len(rep["sections"]), rep["report_id"]))
                return out_
            if not apply:
                out_["message"] = "Preview only; call again with apply=true or pass these ops to update_document."
                return out_
            nrep, notes = dspec.apply_ops(u, c, int(report_id), res["ops"], ("feedback: " + text)[:300])
            man = handoff.prepare(u, c, nrep, list(nrep.get("formats") or ["pdf"]))
            handoff.record(u, c, nrep, man)
            o = dspec.outline(nrep)
            o.update(out_)
            o["applied"] = [n for n in notes if not n.startswith("FAILED ")]
            if any(n.startswith("FAILED ") for n in notes):
                o["failed"] = [n[len("FAILED "):] for n in notes if n.startswith("FAILED ")]
            o["handoff"] = {"ok": man["ok"], "issues": [i for i in man["issues"] if i["level"] != "info"], "stats": man["stats"]}
            todo = []
            if res["needs_writing"]:
                todo.append("write_section for: " + "; ".join(f"{w['section']} ({w['why']})" for w in res["needs_writing"][:6]))
            if res["unclear"]:
                todo.append("NOT mapped (handle these): " + "; ".join(res["unclear"]))
            o["message"] = (("Version %d ready: %sbuild_document(%d). " % (nrep["version"], ("after the writing, " if res["needs_writing"] else ""), nrep["report_id"])) if man["ok"]
                            else ("Handoff errors: " + handoff.issues_text(man, ("error",))[:600] + " ")) + (" ".join(todo) if todo else "Everything in the feedback was mapped.")
            return o
        return _doc(go)

    @server.tool(description="Outline of a planned document: sections (blocks, briefs, status), structure, theme / brand, formats, versions, "
                             "last handoff and build with its QA; version=N reads an older version (revert with update_document).")
    def get_document(report_id: int, version: int = 0) -> str:
        def go(u, c):
            from .docs import spec as dspec
            rep = report.load(u, c, int(report_id), int(version) or None)
            o = dspec.outline(rep)
            if rep.get("builds"):
                o["last_build"] = rep["builds"][-1]
            return o
        return _doc(go)

    @server.tool(description="STEP 4: build the document: the communicator checks every section against its brief, the data, the images and the theme "
                             "and states what each format cannot show (capability matrix: Markdown has no watermark ...); errors stop the build "
                             "(fix with update_document / write_section), then the frontend renders the formats (default: the planned ones) and "
                             "re-opens each file to report what is inside (pages, headings, tables, pictures, header/footer/watermark present). "
                             "formats: comma-separated subset of pdf, docx, md, html, xlsx (optional).")
    def build_document(report_id: int, formats: str = "", file_name: str = "") -> str:
        def go(u, c):
            from .docs import frontend
            return frontend.build(u, c, target.env, target.db, int(report_id), formats, file_name)
        return _with_auto_check(_doc(go))

    # ---- Visual Studio (v5.8) ------------------------------------------------
    def _vis(fn):
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        from .visuals import spec as vspec
        try:
            return out(fn(ids["user_id"], ids["conversation_id"]))
        except (vspec.VisualError, datasets.DatasetError, filegen.FileError) as exc:
            return out({"error": str(exc)})
        except json.JSONDecodeError as exc:
            return out({"error": f"invalid JSON: {exc}"})
        except Exception as exc:  # noqa: BLE001
            log.exception("visual tool failed")
            return out({"error": f"{type(exc).__name__}: {str(exc)[:200]}"})

    def _render_visual(u, c, v, formats: str = ""):
        from .visuals import spec as vspec, handoff, frontend
        import time as _time
        man = handoff.prepare(u, c, v)
        handoff.record(u, c, v, man)
        if not man["ok"]:
            return {"error": "handoff has errors; fix with update_visual: " + handoff.issues_text(man)[:800], "issues": man["issues"], "visual_id": v["visual_id"], "version": v["version"]}
        fmts = [f.strip().lower() for f in re.split(r"[,\s]+", formats or "") if f.strip()]
        res: Dict[str, Any] = {"ok": True, "visual_id": v["visual_id"], "version": v["version"], "title": v.get("title"), "route": v["route"], "warnings": [f"{i['where']}: {i['text']}" for i in man["issues"] if i["level"] == "warning"],
                               "notes": [i["text"] for i in man["issues"] if i["level"] == "info"], "stats": man.get("stats")}
        files: list = []
        if v["route"] == "native":
            res["chart"] = man["chart"]
            if "png" in fmts:
                from .render import common as rcommon
                png = rcommon.chart_png(man["chart"])
                files.append(filegen.store_file(u, c, target.env, target.db, "png", re.sub(r"[^\w-]+", "_", v.get("title") or "chart")[:60] + ".png", png))
            res["message"] = f"Chart '{v.get('title')}' (visual {v['visual_id']} v{v['version']}) drawn in the answer; refer to it by its title. Changes: update_visual(ops)."
        else:
            html_bytes = frontend.render_scripted(man) if v["route"] == "scripted" else frontend.render_custom(man, u, c)
            qa = handoff.qa_render(html_bytes, int((v.get("size") or {}).get("height") or 480))
            res["qa"] = qa
            if qa.get("checked") and not qa.get("ok"):
                res["warnings"].append("QA: " + ("; ".join(qa.get("errors") or []) or "nothing was drawn (no svg/canvas with a size)"))
                if v["route"] == "custom":
                    res["instruction"] = "The custom script failed in Chromium (see qa.errors): fix the html and update_visual([{\"op\": \"set_html\", \"html\": ...}]) before showing it."
            name = re.sub(r"[^\w-]+", "_", v.get("title") or f"visual_{v['visual_id']}").strip("_")[:60] or f"visual_{v['visual_id']}"
            info = filegen.store_file(u, c, target.env, target.db, "html", f"{name}.html", html_bytes)
            files.append(info)
            if "png" in fmts or (v.get("planning") or {}).get("medium") == "png":
                png = frontend.render_png(html_bytes, int((v.get("size") or {}).get("height") or 480))
                if png:
                    files.append(filegen.store_file(u, c, target.env, target.db, "png", f"{name}.png", png))
                else:
                    res["warnings"].append("png: no Chromium on the server, snapshot skipped")
            res["visual"] = {"file_id": info["file_id"], "title": (v.get("title") or info["file_name"])[:160], "height": int((v.get("size") or {}).get("height") or 480) + 60, "file_name": info["file_name"],
                             "visual_id": v["visual_id"], "version": v["version"], "route": v["route"], "template": v.get("template")}
            res["message"] = (f"Visual '{v.get('title')}' ({v['route']}" + (f" / {v.get('template')}" if v.get("template") else "") + f", visual {v['visual_id']} v{v['version']}) is shown in the answer and saved as {info['file_name']}; "
                              "describe what it shows in 1-3 lines and invite changes ('horizontal', 'use the logo colours', 'top 10 only').")
        res["files"] = files
        v.setdefault("builds", []).append({"version": v["version"], "at": _time.time(), "files": files, "warnings": res["warnings"], "qa": res.get("qa")})
        v["status"] = "BUILT"
        vspec.save(u, c, v)
        return res

    @server.tool(description="STEP 1 of a chart / visual in the chat (not a dashboard): the planning engine reads the request and the dataset and "
                             "returns the recommended visual and its ROUTE -- native (render_chart type: bar, line, area, scatter, pie, heatmap, treemap, "
                             "sunburst, sankey, funnel, gauge, histogram, boxplot, candlestick, radar, mixed), scripted (a D3 template: waterfall, bullet, "
                             "calendar_heatmap, bump, slope, dumbbell, lollipop, small_multiples, network, chord, gantt, radial_bar, beeswarm, streamgraph, "
                             "violin, ridgeline, arc, marimekko) when native types cannot express it, or custom (your own HTML/JS against "
                             "window.__DAA_DATA__) when neither can -- plus the column encoding (x, y, series_by), alternatives, gaps, and QUESTIONS only when "
                             "a real choice is open (which measure, which reading of 'distribution', picture vs interactive for a document). "
                             "dataset: name (default: the newest). Then build_visual(spec) (ask_user first if questions came back).")
    def visual_plan(request: str, dataset: str = "", answers: str = "", title: str = "") -> str:
        def go(u, c):
            from .visuals import planner
            vision = planner.analyze(request, u, c, dataset)
            draft = planner.plan_from(vision, _answers(answers), title)
            res = {"vision": {k: vision[k] for k in ("dataset", "profile", "recommendation", "reasons", "encoding", "alternatives", "gaps")}, "questions": vision["questions"], "draft": draft}
            if vision["questions"] and not _answers(answers):
                res["instruction"] = ("Ask the user ONCE (ask_user, these questions) unless NO QUESTIONS is set or the recommended choice is obviously right; then build_visual(spec=<draft with the answers applied>)."
                                      if os.environ.get("DAA_NO_QUESTIONS") != "1" else "NO QUESTIONS: take the recommended options (the draft already does) and build_visual(spec=<draft>).")
            else:
                res["instruction"] = "build_visual(spec=<draft>) draws it; adjust the title / encoding / options first if needed. For route=custom write the html first."
            return res
        return _vis(go)

    @server.tool(description="STEP 2: register and draw a visual. spec JSON: {title, route: native|scripted|custom, "
                             "native: spec {render_chart spec; dataset references allowed}; scripted: template, data {dataset, x, y: [col], series_by, value, source, target, "
                             "start, end, target_value, limit, sort, agg} or data {rows: [...]} , options {per template: format compact|percent|number, top, columns, kind, sort, offset, group}; "
                             "custom: html (fragment or page; window.__DAA_DATA__ = {columns, rows, theme, title} is injected before it; libs d3|echarts|mermaid), data {dataset, columns, limit}; "
                             "theme {accent, colors, palette, palette_from: [doc:N], dark, font, style: [labels, large_fonts, colorblind, monochrome, ...]}, size {height}}. "
                             "The communicator prepares the data (aggregation, caps, column checks), renders, and for scripted/custom runs a Chromium QA pass "
                             "(script errors, something drawn) -- fix and re-run on errors. formats: 'png' to also save a snapshot (for documents). "
                             "Native charts appear in the answer like render_chart; scripted/custom ones as an interactive frame (expand / new tab / download).")
    def build_visual(spec: str, formats: str = "") -> str:
        def go(u, c):
            from .visuals import spec as vspec
            raw = json.loads(spec) if isinstance(spec, str) else spec
            planning = {"medium": raw.pop("medium", "")} if isinstance(raw, dict) and raw.get("medium") else {}
            v = vspec.create(u, c, raw, target.env, target.db, planning)
            return _render_visual(u, c, v, formats)
        return _vis(go)

    @server.tool(description="The feedback loop for a visual (new version, re-rendered): ops JSON list of {\"op\": ...}: set {title, subtitle, note} | "
                             "set_type {type} (native type or template) | set_spec {spec patch for native} | set_template {template, options} | set_data {dataset, x, y, series_by, ...} | "
                             "set_options {options patch} | set_theme {accent, colors, palette, dark, font} | brand {sources: 'doc:3'} (colours from an image) | "
                             "restyle {style: ['horizontal', 'labels', 'dark', 'large_fonts', 'no_legend', ...]} | set_size {height} | set_route {route} | set_html {html, libs} | "
                             "replace {spec} | revert {version}. Example: 'make it horizontal with values' -> [{\"op\": \"restyle\", \"style\": [\"horizontal\", \"labels\"]}].")
    def update_visual(visual_id: int, ops: str, change: str = "", formats: str = "") -> str:
        def go(u, c):
            from .visuals import spec as vspec
            v, notes = vspec.apply_ops(u, c, int(visual_id), ops, change)
            res = _render_visual(u, c, v, formats)
            res["applied"] = notes
            return res
        return _vis(go)

    @server.tool(description="Outline of a visual (route, spec / template + data binding, theme, versions, last build and QA); version=N reads an older version.")
    def get_visual(visual_id: int, version: int = 0) -> str:
        def go(u, c):
            from .visuals import spec as vspec
            return vspec.outline(vspec.load(u, c, int(visual_id), int(version) or None))
        return _vis(go)

    @server.tool(description="Visuals planned / drawn in this conversation through visual_plan / build_visual (ids, titles, routes, versions).")
    def list_visuals() -> str:
        def go(u, c):
            from .visuals import spec as vspec
            items = vspec.list_for_conversation(u, c)
            return {"visuals": items, "count": len(items)}
        return _vis(go)

    # ---- reports -------------------------------------------------------------
    def _rep(fn):
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        try:
            return out(fn(ids["user_id"], ids["conversation_id"]))
        except (report.ReportError, datasets.DatasetError, filegen.FileError) as exc:
            return out({"error": str(exc)})
        except json.JSONDecodeError as exc:
            return out({"error": f"invalid JSON: {exc}"})
        except Exception as exc:  # noqa: BLE001
            log.exception("report tool failed")
            return out({"error": f"{type(exc).__name__}: {str(exc)[:200]}"})

    checks_done: Dict[str, bool] = {"curate": False, "critique": False}

    def _with_auto_check(raw: str) -> str:
        """A document/report build ends the run's work, so the checks that guard its quality run here if the model skipped them (it often does): the chart and SQL
        critics read the run's charts and queries (no model, no tokens) and the result says which of curate()/critique() are still owed. A failure here never
        breaks the build."""
        try:
            res = json.loads(raw)
            if not isinstance(res, dict) or res.get("error"):
                return raw
            owed = [k for k in ("curate", "critique") if not checks_done[k]]
            if not owed:
                return raw
            from . import critique as _cq
            ctx = {"question": os.environ.get("DAA_QUESTION", ""), "constraints": (budget.spec.get("critique") or {}).get("constraints") or {}, "decisions": [],
                   "work": {}, "understanding": {}, "answer": "", "sqls": list(produced["sqls"]), "results": [], "datasets": [], "charts": list(produced["chart_specs"]),
                   "files": [], "dashboards": [], "reports": [], "target": target, "stopped": False}
            found = []
            for fn in (_cq.visual_critic,):
                found.extend(fn(ctx))
            shown = [{k: v for k, v in f.items() if k in ("severity", "code", "text")} for f in found if f["severity"] != "info"][:8]
            res["checks_owed"] = owed
            res["auto_check"] = {"findings": shown, "message": ("You have not called " + " and ".join(o + "()" for o in owed) + " yet: call them now, before the answer. " +
                                  ("These chart problems were found automatically; fix them and rebuild: " + "; ".join(f["text"] for f in shown) if shown else "No chart problems found automatically."))}
            return json.dumps(res, default=str)
        except Exception:  # noqa: BLE001
            return raw

    @server.tool(description="Start a multi-section report. sections: JSON list of section titles in order (e.g. "
                             '["Executive summary", "Key metrics", "Trend analysis", "Regional detail", "Method and caveats"]). '
                             "Returns report_id and section ids. Then fill sections with write_section (narrative markdown), "
                             "add_kpis, add_table, add_chart, add_diagram, add_code, and finish with build_report. "
                             "Typical flow: extract/analyze the data first, then plan, then write each section, then build. "
                             "Use this whenever the user asks for a report, deck-style summary, briefing, or a PDF/Excel with "
                             "several parts; use create_file for a single quick file.")
    def plan_report(title: str, sections: str, subtitle: str = "", audience: str = "", theme: str = "") -> str:
        return _rep(lambda u, c: report.plan(u, c, target.env, target.db, title, sections, subtitle, audience, theme=theme or None))

    @server.tool(description="Set or change the look of a report (then build_report again): theme JSON as in create_file "
                             '({"orientation": "landscape", "paper": "letter", "accent"/"brand": "#hex", "font": {"family", "size"}, '
                             '"logo": {"source": "doc:3" | "file:12", "position": "cover|header|both", "width_mm"}, "cover", "toc", '
                             '"number_headings", "brand_line", "header_text", "footer_text", "margins_mm", "wide_tables", "table_font_pt", '
                             '"chart_style": [...], "preset": "minimal|dark"}). Keys you leave out keep their current values, so '
                             "'make it landscape' is just {\"orientation\": \"landscape\"}. title/subtitle can be changed here too.")
    def set_report_theme(report_id: int, theme: str, title: str = "", subtitle: str = "") -> str:
        return _rep(lambda u, c: report.set_theme(u, c, int(report_id), theme, title, subtitle))

    @server.tool(description="Add an uploaded or generated image to a section: source doc:<id> (uploaded, see list_documents / "
                             "image_info) or file:<id> (create_image / image_transform output). width like '60%', align left|center|right. "
                             "Always give a caption. Recolour or trim the image first with image_transform when it should match the report.")
    def add_image(report_id: int, section: str, source: str, caption: str = "", width: str = "", align: str = "center") -> str:
        return _rep(lambda u, c: report.add_block(u, c, int(report_id), section, {"type": "image", "source": source, "caption": caption,
                                                                                  "width": width, "align": align}))

    @server.tool(description="Change an existing report block in place: a new caption and/or, for charts, presentation keys merged "
                             'into its spec (spec_patch JSON, e.g. {"legend": {"bold": true}, "palette": "blue"}). block_id from '
                             "get_report / add_* results. For content changes remove_block and add again.")
    def restyle_block(report_id: int, block_id: str, caption: str = "", spec_patch: str = "") -> str:
        def go(u, c):
            patch = json.loads(spec_patch) if isinstance(spec_patch, str) and spec_patch.strip() else (spec_patch or None)
            return report.retitle_block(u, c, int(report_id), block_id, caption if caption else None, patch if isinstance(patch, dict) else None)
        return _rep(go)

    @server.tool(description="Add narrative text to a section (light markdown: ## sub-headings, paragraphs, - bullets, "
                             "**bold**, | pipe | tables |). section = section id (s1), number, or title. Each call appends a "
                             "block; replace=true replaces the section's existing text blocks. Write like an analyst: state "
                             "the finding, the number, the comparison, and what it means. Every number must come from a query or dataset. "
                             "WRITE THE WHOLE REPORT IN ONE CALL: give the first section here and every other block in `more`, a JSON list in "
                             "reading order. Each item has `section` and ONE of: `markdown` (text); `table` {caption, dataset, columns?, max_rows?} "
                             "or {caption, columns, rows}; `chart` {spec, caption}; `diagram` {mermaid, caption}; `code` {code, language?, caption?}. "
                             "One call for the report, then build_document: a call per section re-reads the whole conversation each time and "
                             "multiplies the cost of the run. Use single calls only to change a report that already exists.")
    def write_section(report_id: int, section: str, markdown: str, replace: bool = False, more: str = "") -> str:
        def go(u, c):
            res = report.add_block(u, c, int(report_id), section, {"type": "markdown", "text": markdown}, replace)
            items = json.loads(more) if isinstance(more, str) and more.strip() else (more or [])
            if not items:
                return res
            if not isinstance(items, list):
                raise report.ReportError("`more` must be a JSON list of blocks")
            written, errors = 1, []
            for i, it in enumerate(items[:80], 1):
                try:
                    if not isinstance(it, dict) or not it.get("section"):
                        raise report.ReportError("each item needs a section")
                    if it.get("markdown") is not None:
                        blk: Dict[str, Any] = {"type": "markdown", "text": str(it["markdown"])}
                    elif isinstance(it.get("table"), dict):
                        t = it["table"]
                        blk = {"type": "table", "caption": t.get("caption") or ""}
                        if t.get("dataset"):
                            blk["dataset"] = t["dataset"]
                            if t.get("columns"):
                                blk["columns"] = t["columns"] if isinstance(t["columns"], str) else json.dumps(t["columns"])
                            if t.get("max_rows"):
                                blk["max_rows"] = int(t["max_rows"])
                        else:
                            blk["columns"], blk["rows"] = t.get("columns"), t.get("rows")
                    elif isinstance(it.get("chart"), dict):
                        sp = it["chart"].get("spec")
                        blk = {"type": "chart", "spec": sp if isinstance(sp, str) else json.dumps(sp), "caption": it["chart"].get("caption") or ""}
                    elif isinstance(it.get("diagram"), dict):
                        blk = {"type": "diagram", "code": it["diagram"].get("mermaid") or it["diagram"].get("code") or "", "caption": it["diagram"].get("caption") or ""}
                    elif isinstance(it.get("code"), dict):
                        blk = {"type": "code", "code": it["code"].get("code") or "", "language": it["code"].get("language") or "sql", "caption": it["code"].get("caption") or ""}
                    else:
                        raise report.ReportError("give one of markdown, table, chart, diagram, code")
                    res = report.add_block(u, c, int(report_id), it["section"], blk)
                    written += 1
                except (report.ReportError, datasets.DatasetError, filegen.FileError, ValueError, TypeError) as exc:
                    errors.append({"item": i, "section": (it or {}).get("section") if isinstance(it, dict) else None, "error": str(exc)[:240]})
            out_ = {**res, "blocks_written": written, "next": "build_document"}
            if errors:
                out_["errors"] = errors
                out_["next"] = "Fix only the items listed in errors (one more write_section call with those in `more`), then build_document."
            return out_
        return _rep(go)

    @server.tool(description="Add a new section (optionally after an existing one) to a planned report.")
    def add_section(report_id: int, title: str, after: str = "") -> str:
        return _rep(lambda u, c: report.add_section(u, c, int(report_id), title, after or None))

    @server.tool(description="Add a data table to a section from a dataset (preferred: full rows are written, the SQL behind it is "
                             "cited automatically) or from inline JSON columns/rows. columns: optional JSON list to pick/order "
                             "columns. max_rows: cap for the PDF/HTML view (Excel gets all rows). Always give a caption.")
    def add_table(report_id: int, section: str, caption: str, dataset: str = "", columns: str = "", max_rows: int = 0, rows_json: str = "") -> str:
        def go(u, c):
            blk: Dict[str, Any] = {"type": "table", "caption": caption}
            if dataset:
                blk["dataset"] = dataset
                if columns:
                    blk["columns"] = columns
                if max_rows:
                    blk["max_rows"] = int(max_rows)
            else:
                data = json.loads(rows_json) if isinstance(rows_json, str) else rows_json
                if not isinstance(data, dict):
                    raise report.ReportError('rows_json must be {"columns": [...], "rows": [[...]]}')
                blk["columns"] = data.get("columns"); blk["rows"] = data.get("rows")
            return report.add_block(u, c, int(report_id), section, blk)
        return _rep(go)

    @server.tool(description="Add a chart to a section. spec: same JSON as render_chart (dataset references preferred). "
                             "The chart is drawn live in the HTML report, as a picture in the PDF and as a native Excel chart. "
                             "Always give a caption that says what the reader should notice.")
    def add_chart(report_id: int, section: str, spec: str, caption: str = "") -> str:
        return _rep(lambda u, c: report.add_block(u, c, int(report_id), section, {"type": "chart", "spec": spec, "caption": caption}))

    @server.tool(description="Add a Mermaid diagram (flowchart, erDiagram from erd_diagram, sequence, gantt...) to a section.")
    def add_diagram(report_id: int, section: str, mermaid: str, caption: str = "") -> str:
        return _rep(lambda u, c: report.add_block(u, c, int(report_id), section, {"type": "diagram", "code": mermaid, "caption": caption}))

    @server.tool(description="Add a code block (default language sql) to a section, e.g. the key query for a method section. "
                             "Queries behind datasets are already listed in the appendix automatically.")
    def add_code(report_id: int, section: str, code: str, language: str = "sql", caption: str = "") -> str:
        return _rep(lambda u, c: report.add_block(u, c, int(report_id), section, {"type": "code", "code": code, "language": language, "caption": caption}))

    @server.tool(description='Add headline KPI cards to a section. items: JSON list [{"label": "Gross adds", "value": "12,480", '
                             '"delta": "+4.2% QoQ", "tone": "good|bad|neutral"}] (up to 12).')
    def add_kpis(report_id: int, section: str, items: str) -> str:
        return _rep(lambda u, c: report.add_block(u, c, int(report_id), section, {"type": "kpis", "items": items}))

    @server.tool(description="Cite run_query results in the report appendix (tables/charts from datasets are cited automatically). "
                             "query_ids: JSON list or comma-separated ids from run_query results.")
    def cite(report_id: int, query_ids: str, note: str = "") -> str:
        return _rep(lambda u, c: report.cite(u, c, int(report_id), query_ids, note))

    @server.tool(description="Outline of a report: sections, block counts and ids, citations, last build. Use it to check "
                             "what is still empty before build_report.")
    def get_report(report_id: int) -> str:
        return _rep(lambda u, c: report.outline(report.load(u, c, int(report_id))))

    @server.tool(description="Remove a block from a report by its block_id (from add_* results or get_report).")
    def remove_block(report_id: int, block_id: str) -> str:
        return _rep(lambda u, c: report.remove_block(u, c, int(report_id), block_id))

    @server.tool(description="Render the report. formats: comma-separated subset of pdf, docx, xlsx, html, md (default pdf). "
                             "Runs quality gates (empty sections, missing captions, no citations) and returns warnings plus "
                             "the files, each with a download button in the answer. The PDF has a cover, contents, page "
                             "numbers and an appendix with every query; docx is the same document as editable Word; Excel has one "
                             "sheet per table, native charts and a Queries sheet; HTML is a single interactive file. Build only the "
                             "formats the user asked for; after set_report_theme or restyle_block build again to apply the change.")
    def build_report(report_id: int, formats: str = "pdf", file_name: str = "") -> str:
        from .render import build as _build
        return _with_auto_check(_rep(lambda u, c: _build.build(u, c, target.env, target.db, int(report_id), formats, file_name)))

    # ---- Curation (v6.0) -------------------------------------------------------
    @server.tool(description="Curation check (v6.0): compares what this run has produced (charts, visuals, dashboards, document builds, files, diagrams, "
                             "edits) with the asks of the message (from the brief's work plan) and returns per ask: covered / partial / missing with the reason, "
                             "the coverage ratio and the answer outline (one heading per ask). Call it after the last build and BEFORE writing the answer; "
                             "deliver what is missing, then answer grouped by ask. With one ask it simply confirms the expected artifact exists. "
                             "answer_draft (optional): the text you are about to send, so inline SQL code blocks and findings count.")
    def curate(answer_draft: str = "") -> str:
        from .request import curation as _cur
        checks_done["curate"] = True
        work = budget.spec.get("work") or {}
        if not work.get("asks"):
            return out({"coverage": 1.0, "covered": 0, "total": 0, "missing": [], "partial": [], "message": "No work plan for this message (single implicit ask); make sure the answer contains the deliverable and its numbers."})
        aud = _cur.audit(work, {**produced, "text": answer_draft or ""})
        aud["produced"] = {k: (v if not isinstance(v, list) else len(v)) for k, v in produced.items() if k not in ("text", "edits")}
        aud["produced"]["edits"] = {k: len(v) for k, v in produced["edits"].items()}
        if aud["missing"] or aud["partial"]:
            aud["message"] = ("NOT yet delivered: " + "; ".join(f"ask {r['ask']} ({r['kind']}): {'; '.join(r['why'])}" for r in aud["missing"] + aud["partial"]) +
                              ". Deliver these now (the datasets, documents and plans are in place), or say in the answer -- one line per ask -- why not and what would unblock it.")
        else:
            aud["message"] = "Every ask is covered. Write the answer: first line = what was delivered per ask; then one section per ask in the order asked; assumptions at the end."
        return out(aud, "curate")

    # ---- Skills (v7.3) ---------------------------------------------------------
    @server.tool(description="Skills: save what this run did as a reusable skill, ONLY when the person asked for it in the message ('make this a skill', "
                             "'save this as a skill called ...'). The skill is drafted from this run: the question becomes the steps (one per ask), the SELECTs that "
                             "worked become recipes, the dates / windows / top-N / quoted names in the question become typed inputs, the decisions in force are kept. "
                             "steps: optional JSON list of step sentences to use instead of the asks. Returns the saved skill (id, name, inputs, steps); "
                             "tell the person it is on the Skills page and how to run it (/slug or by name).")
    def save_skill(name: str, description: str = "", steps: str = "") -> str:
        ids = _ids()
        if ids["user_id"] is None or ids["conversation_id"] is None:
            return out({"error": "No conversation context"})
        from . import memory
        from .skills import author, model as _sm, store as _ss
        try:
            steps_list = [str(x) for x in json.loads(steps)] if steps and steps.strip().startswith("[") else ([x.strip() for x in steps.split("\n") if x.strip()] if steps else None)
        except ValueError:
            steps_list = None
        try:
            decisions = memory.active_decisions(ids["user_id"], ids["conversation_id"], target) if _modes()["memory"] != "off" else []
        except Exception:  # noqa: BLE001
            decisions = []
        artifacts = {"charts": [{"type": "x"}] * int(produced["charts"] or 0), "files": list(produced["files"]), "dashboards": list(produced["dashboards"]), "reports": list(produced["reports"]), "diagrams": produced["diagrams"]}
        try:
            d = author.draft_from_live(name, description, os.environ.get("DAA_QUESTION", ""), budget.spec.get("work") or {}, list(produced["sqls"]), decisions, artifacts, target, steps_list)
            sk = _ss.create(ids["user_id"], target, d, note="saved from the chat")
        except _sm.SkillError as exc:
            return out({"error": str(exc)})
        return out({"saved": True, "skill_id": sk["skill_id"], "name": sk["name"], "slug": sk["slug"], "version": sk["version"],
                    "inputs": [f"{p['name']} ({p['type']})" for p in sk["definition"].get("params") or []], "steps": [f"{st['n']}. {st['title']}" for st in sk["definition"].get("steps") or []],
                    "how_to_run": f"/{sk['slug']} <inputs>, or 'run {sk['name']} for ...', or the Skills page"}, "save_skill")

    @server.tool(description="Skills: the person's own, team and standard skills on this database (name, slug, inputs, steps), optionally filtered by words. "
                             "Use it when they ask what skills exist or refer to one by a name you do not recognise. Running a skill is done by the person "
                             "(/slug in the chat or the Skills page), not by you.")
    def list_skills(text: str = "") -> str:
        ids = _ids()
        if ids["user_id"] is None:
            return out({"error": "No conversation context"})
        from .skills import store as _ss
        items = _ss.list_for(ids["user_id"], target, text or "")
        return out({"skills": [{"skill_id": i["skill_id"], "name": i["name"], "slug": i["slug"], "kind": i["kind"], "scope": i["scope"], "mine": i["mine"], "description": i.get("description"),
                                "inputs": [p["name"] for p in (i.get("summary") or {}).get("params") or []], "steps": [st["title"] for st in (i.get("summary") or {}).get("steps") or []],
                                "runs": i.get("runs"), "mean_grade": i.get("mean_grade")} for i in items[:40]], "count": len(items)}, "list_skills")

    # ---- Critique (v7.2) -------------------------------------------------------
    @server.tool(description="Critique check (v7.2): runs the deterministic critics on your DRAFT answer before you send it -- every SELECT of this run "
                             "against the question's time window, the decisions in force (date column, exclusions) and the row cap; every figure in the draft "
                             "against the query results and datasets of this run; the answer contract (a section per ask, 'Reading this as', assumptions, "
                             "truncation mentioned, files named exist); the chart specs. Returns the findings (block / warn / info) with what to fix. Call it "
                             "once, after curate() and before writing the final answer; fix the blocking and warning findings, then answer.")
    def critique(answer_draft: str) -> str:
        from . import critique as _cq, memory
        checks_done["critique"] = True
        ids = _ids()
        spec = budget.spec or {}
        cq = spec.get("critique") or {}
        if _modes()["thinking"] == "off":
            return out({"findings": [], "disabled": "Thinking is off for this run (the person's choice): no critic reads the draft. Check your own figures against the query results and answer."})
        decisions: List[Dict[str, Any]] = []
        if ids["user_id"] is not None and ids["conversation_id"] is not None and _modes()["memory"] != "off":
            try:
                decisions = memory.active_decisions(ids["user_id"], ids["conversation_id"], target)
            except Exception:  # noqa: BLE001
                decisions = []
        results = []
        if ids["user_id"] is not None and ids["conversation_id"] is not None:
            for q in produced["sqls"]:
                if q.get("query_id") is not None:
                    data = queries.load_result(ids["user_id"], ids["conversation_id"], int(q["query_id"]))
                    if data:
                        results.append({"query_id": q["query_id"], "columns": data.get("columns"), "rows": data.get("rows"), "row_count": data.get("row_count"), "status": data.get("status", "OK")})
        ds = []
        if ids["user_id"] is not None and ids["conversation_id"] is not None:
            try:
                for m in datasets.brief_list(ids["user_id"], ids["conversation_id"]):
                    pq, _ = datasets._paths(ids["user_id"], ids["conversation_id"], m["name"])
                    if pq.exists():
                        ds.append({"name": m["name"], "rows": m.get("rows"), "path": str(pq)})
            except Exception:  # noqa: BLE001
                pass
        ctx = {"question": cq.get("question") or os.environ.get("DAA_QUESTION", ""), "constraints": cq.get("constraints") or {}, "decisions": decisions,
               "work": spec.get("work") or {}, "understanding": {"mode": cq.get("mode")}, "no_questions": os.environ.get("DAA_NO_QUESTIONS") == "1",
               "answer": answer_draft or "", "sqls": list(produced["sqls"]), "results": results, "datasets": ds, "charts": list(produced["chart_specs"]),
               "files": list(produced["files"]),
               # v7.5: the critics read dicts; the tracker keeps ids (the contract critic used to crash on them and vanish silently)
               "dashboards": [{"dashboard_id": d} for d in produced["dashboards"]], "reports": [{"report_id": r, "title": "", "errors": []} for r in produced["reports"]],
               "target": target, "stopped": False}
        findings = _cq.run_deterministic(ctx)
        shown = [{k: v for k, v in f.items() if k in ("critic", "severity", "code", "text", "ask")} for f in findings if f["severity"] != "info" or f["code"] != "advice"][:16]
        blocking = [f for f in shown if f["severity"] == "block"]
        msg = ("FIX BEFORE ANSWERING: " + "; ".join(f["text"] for f in blocking) if blocking else
               ("Worth fixing: " + "; ".join(f["text"] for f in shown if f["severity"] == "warn") if any(f["severity"] == "warn" for f in shown) else "No findings: send the answer."))
        return out({"findings": shown, "count": len(findings), "blocking": len(blocking), "message": msg, "note": _cq.summary_line(findings)}, "critique")

    return server


def _recent_charts(user_id: int, conversation_id: int, limit: int) -> Dict[str, Any]:
    """Chart specs from this conversation's saved assistant messages (newest first) and from report blocks."""
    items: List[Dict[str, Any]] = []
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT message_id, content FROM (SELECT message_id, content FROM daa_messages WHERE conversation_id = :c "
                                      "AND user_id = :u AND role = 'assistant' ORDER BY message_id DESC FETCH FIRST 40 ROWS ONLY) ORDER BY message_id DESC",
                                {"c": conversation_id, "u": user_id})
    except Exception as exc:  # noqa: BLE001
        return {"error": f"could not read the conversation: {str(exc)[:200]}"}
    for r in rows:
        try:
            blocks = json.loads(str(r["content"]))
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(blocks, list):
            continue
        n = 0
        for b in blocks:
            if isinstance(b, dict) and b.get("type") == "chart" and isinstance(b.get("chart"), dict):
                n += 1
                sp = dict(b["chart"])
                if isinstance(sp.get("image"), dict) and sp["image"].get("data_url"):
                    sp["image"] = {k: v for k, v in sp["image"].items() if k != "data_url"}
                items.append({"ref": f"m{r['message_id']}#{n}", "message_id": int(r["message_id"]), "title": sp.get("title", ""), "type": sp.get("type"), "spec": sp})
            elif isinstance(b, dict) and b.get("type") == "visual" and isinstance(b.get("visual"), dict):
                items.append({"ref": f"m{r['message_id']}#visual", "message_id": int(r["message_id"]), "title": b["visual"].get("title", ""), "type": "html_visual",
                              "file_id": b["visual"].get("file_id"), "note": "custom HTML visual; rewrite it with render_html_visual"})
            if len(items) >= limit:
                break
        if len(items) >= limit:
            break
    for rep_ in report.list_for_conversation(user_id, conversation_id)[-5:]:
        try:
            full = report.load(user_id, conversation_id, rep_["report_id"])
        except report.ReportError:
            continue
        for sec in full["sections"]:
            for b in sec["blocks"]:
                if b["type"] == "chart":
                    sp = dict(b["spec"])
                    if isinstance(sp.get("image"), dict) and sp["image"].get("data_url"):
                        sp["image"] = {k: v for k, v in sp["image"].items() if k != "data_url"}
                    items.append({"ref": f"report{full['report_id']}:{b.get('id')}", "report_id": full["report_id"], "block_id": b.get("id"), "section": sec["id"],
                                  "title": sp.get("title", ""), "type": sp.get("type"), "spec": sp})
    return {"charts": items[: limit + 10], "count": len(items),
            "usage": "Copy a spec, apply the requested change (style words, legend/title_style/axes/series_style/options, colors, type) and "
                     "render_chart again; for a report chart use restyle_block with spec_patch then build_report."}


def _recent_files(user_id: int, conversation_id: int, kind: str, limit: int) -> Dict[str, Any]:
    files: List[Dict[str, Any]] = []
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT file_id, file_name, kind, size_bytes, created_at, report_id FROM (SELECT file_id, file_name, kind, size_bytes, "
                                      "created_at, report_id FROM daa_files WHERE conversation_id = :c AND user_id = :u ORDER BY file_id DESC "
                                      "FETCH FIRST :n ROWS ONLY) ORDER BY file_id DESC", {"c": conversation_id, "u": user_id, "n": limit})
    except Exception as exc:  # noqa: BLE001
        return {"error": f"could not list files: {str(exc)[:200]}"}
    image_kinds = ("png", "jpeg", "jpg", "svg", "webp", "gif")
    for r in rows:
        k = str(r["kind"])
        if kind == "image" and k not in image_kinds:
            continue
        if kind == "document" and k in image_kinds:
            continue
        files.append({"file_id": int(r["file_id"]), "file_name": r["file_name"], "kind": k, "size_bytes": r.get("size_bytes"),
                      "created_at": str(r.get("created_at") or "")[:19], "report_id": r.get("report_id"),
                      **({"source": f"file:{r['file_id']}"} if k in image_kinds else {})})
    uploads: List[Dict[str, Any]] = []
    if kind in ("all", "image"):
        try:
            for d in documents.list_for_conversation(conversation_id, user_id):
                if d.get("extract_status") == "IMAGE" or str(d.get("file_name", "")).lower().endswith(image_kinds):
                    uploads.append({"doc_id": int(d["doc_id"]), "file_name": d["file_name"], "source": f"doc:{d['doc_id']}", "size_bytes": d.get("size_bytes")})
        except Exception as exc:  # noqa: BLE001
            log.debug("uploads not listed: %s", exc)
    return {"files": files, "uploaded_images": uploads, "count": len(files),
            "usage": "Images: use the source (file:N / doc:N) in [[image:...]] placeholders, add_image, chart image overlays or a theme logo. "
                     "To restyle a generated document, create it again with the changed theme/content (files are immutable)."}


def _chart_list(ids: Dict[str, Optional[int]], charts: Any, problems: Optional[List[str]] = None) -> list:
    """Chart specs for create_file: JSON list; dataset references resolved to inline data. With `problems` (a list), a chart whose dataset or column
    does not exist is left out and named there, so the file is still built and the result says which chart is missing; without it the error is raised."""
    if not charts:
        return []
    raw = json.loads(charts) if isinstance(charts, str) else charts
    specs = []
    for i, c in enumerate(raw if isinstance(raw, list) else [raw]):
        if isinstance(c, dict) and c.get("dataset"):
            try:
                specs.append(datasets.chart_data(ids["user_id"], ids["conversation_id"], c))
            except datasets.DatasetError as exc:
                if problems is None:
                    raise
                problems.append(f"Chart {i + 1} ({c.get('title') or c.get('type') or 'untitled'}) was NOT written: {str(exc)[:200]}. list_datasets shows the datasets that exist; "
                                "extract or analyze first, then build the file again.")
        else:
            specs.append(c)
    return specs


def _resolve_datasets(ids: Dict[str, Optional[int]], content: Any) -> Any:
    """Replace {"dataset": name} references in file content with the dataset's columns and rows."""
    data = content
    if isinstance(content, str):
        t = content.strip()
        if not t.startswith("{"):
            return content
        try:
            data = json.loads(t)
        except json.JSONDecodeError:
            return content
    if not isinstance(data, dict):
        return content
    uid, cid = ids["user_id"], ids["conversation_id"]
    if data.get("dataset"):
        cols, rows_ = datasets.columns_rows(uid, cid, data["dataset"])
        return {"columns": cols, "rows": rows_}
    if isinstance(data.get("sheets"), list):
        sheets = []
        for sh in data["sheets"]:
            if isinstance(sh, dict) and sh.get("dataset"):
                cols, rows_ = datasets.columns_rows(uid, cid, sh["dataset"])
                sheets.append({"name": sh.get("name") or sh["dataset"], "columns": cols, "rows": rows_})
            else:
                sheets.append(sh)
        return {"sheets": sheets}
    return data


def selftest(target: TargetConfig) -> int:
    """Exercise every tool directly, without MCP or Claude."""
    print(f"Target {target.code} as {target.oracle.user} -> {target.oracle.dsn}")
    schema = target.default_schema
    r, _ = tools.dispatch(target, "list_tables", {"schema": schema})
    if "error" in r:
        print("  [FAIL] list_tables:", r["error"]); return 1
    print(f"  [ok] list_tables({schema}): {r['count']} tables/views")
    if r["count"]:
        t = r["tables"][0]["table"]
        d, _ = tools.dispatch(target, "describe_table", {"schema": schema, "table": t})
        print(f"  [ok] describe_table({t}): {len(d.get('columns', []))} columns" if "error" not in d else f"  [FAIL] {d['error']}")
        if d.get("columns"):
            c = d["columns"][0]["name"]
            s, _ = tools.dispatch(target, "sample_values", {"schema": schema, "table": t, "column": c})
            print(f"  [ok] sample_values({t}.{c}): {len(s.get('values', []))} values" if "error" not in s else f"  [FAIL] {s['error']}")
        q, qr = tools.dispatch(target, "run_query", {"sql": f"SELECT COUNT(*) AS n FROM {schema}.{t}", "purpose": "selftest"})
        print(f"  [ok] run_query COUNT(*): {q.get('rows')}" if "error" not in q else f"  [FAIL] run_query: {q['error']}")
    bad, qr = tools.dispatch(target, "run_query", {"sql": f"DELETE FROM {schema}.x"})
    print("  [ok] guard rejects DELETE" if qr and qr.status == "GUARD_BLOCKED" else "  [FAIL] guard did not reject DELETE")
    return 0


def main() -> None:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    try:
        target = _resolve_target()
    except ConfigError as exc:
        print(f"oracle-mcp: {exc}", file=sys.stderr)
        sys.exit(2)
    if "--selftest" in sys.argv:
        sys.exit(selftest(target))
    server = build_server(target)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
