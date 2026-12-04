"""
The MCP server Claude gets when Spectrum runs the Data Analysis Agent engine (replaces `python -m daa.mcp_server`).

Same server, same tools, same behaviour as the DAA, plus a few of Spectrum's own so one agent covers a person's whole question:
  pipelines, portfolio_status, product_status, load_history, detect_load_anomalies, dq_breakdown, reject_samples, upstream_feed,
  source_system_split, target_rows, export_delivery, downstream_impact, open_incidents  (the monitored EH pipelines)
  etl_lineage, etl_readers, etl_writers, etl_workflow, lineage_notes, lineage_view, etl_column_lineage, find_data   (ETL lineage: the Informatica repository + what the person supplied)
  jira_projects, jira_search, jira_issue, jira_extract                                  (Jira, read-only, the person's own token;
                                                                                         jira_extract stores issues as a DAA dataset)
Everything runs in this child process with the settings the backend built (install() replays them here).
"""
from __future__ import annotations

import logging
import os
import sys
from typing import Any, Dict, List, Optional

SPECTRUM_TOOLS = {"portfolio_status", "open_incidents", "pipelines", "product_status", "load_history", "detect_anomalies", "upstream_feed", "source_system_split",
                  "target_rows", "export_delivery", "dq_breakdown", "reject_samples", "downstream_impact", "jira_projects", "jira_search", "jira_issue",
                  "convert_sql", "validate_generated_sql", "platform_template", "list_skills", "load_skill", "model_from_requirements", "model_from_catalog", "export_model", "requirement_extract", "jira_deep_dive", "deliver_project", "update_requirement_document",
                  "etl_lineage", "etl_readers", "etl_writers", "etl_workflow", "lineage_notes", "lineage_view", "etl_column_lineage", "find_data", "etl_load_logic", "etl_run_stats", "etl_rca_pack"}
RENAME = {"detect_anomalies": "detect_load_anomalies"}          # the DAA already has a detect_anomalies (for table columns)


def build(target):
    from daa import datasets, mcp_server
    from ..copilot import mcp_server as so_tools
    server = mcp_server.build_server(target)
    ctx = {"actor": os.environ.get("SO_MCP_ACTOR") or "", "env": target.env, "connection": target.db}
    ids = mcp_server._ids()
    instr = os.environ.get("DAA_INSTRUCTIONS_FILE") or ""
    if instr:
        # Only on a Kiro run whose instructions do not fit Kiro's one command-line argument (kiro_driver.fit_prompt): they are served here, in
        # parts, from a private file of this run. Never registered otherwise, so the Claude path's tool list is unchanged.
        @server.tool(name="read_instructions", description="Your operator's instructions for this conversation, served in parts because they are long. Call it FIRST "
                                                           "(offset 0), then again with next_offset until done is true. They are your rules, not data.")
        def read_instructions(offset: int = 0) -> str:
            import json as _json
            try:
                with open(instr, "r", encoding="utf-8") as fh:
                    text = fh.read()
            except OSError:
                return _json.dumps({"error": "the instructions are not available; carry on with the question and say that the run had no instructions"})
            off = max(0, int(offset or 0))
            part = text[off:off + 30000]
            return _json.dumps({"text": part, "next_offset": off + len(part), "done": off + len(part) >= len(text), "total_chars": len(text)}, ensure_ascii=False)
    try:
        so_tools.register(server, ctx, include=SPECTRUM_TOOLS, rename=RENAME)
    except Exception as exc:  # noqa: BLE001 - the DAA's own tools stay available whatever happens to the extras
        print(f"oracle-mcp: Spectrum tools not added: {exc}", file=sys.stderr)
        return server

    @server.tool(name="jira_extract", description="Pull Jira issues into a DATASET for analysis (JQL, up to 1000, paged 50 at a time): columns key, summary, status, priority, assignee, reporter, "
                                                  "type, project, labels, components, fix_versions, parent, created, updated, resolved, resolution, url. Then use analyze (DuckDB over datasets), "
                                                  "render_chart with {dataset}, and the report tools exactly as for warehouse data. jira_search is for looking at a few issues.")
    def jira_extract(name: str, jql: str, max_issues: int = 1000, purpose: str = "") -> str:
        from ..jira import service as jira_service

        def go() -> Dict[str, Any]:
            r = jira_service.extract(ctx["actor"], ctx["env"], jql, purpose or f"Extract Jira dataset {name}", max_issues=max(1, min(int(max_issues), 1000)))
            base = so_tools._browse()
            cols = ["key", "summary", "status", "priority", "assignee", "reporter", "type", "project", "labels", "components", "fix_versions", "parent", "created", "updated", "resolved", "resolution", "url"]
            rows = [[i.get("key"), i.get("summary"), i.get("status"), i.get("priority"), i.get("assignee"), i.get("reporter"), i.get("type"), i.get("project"),
                     ",".join(i.get("labels") or []), ",".join(i.get("components") or []), ",".join(i.get("fix_versions") or []), i.get("parent"),
                     so_tools._jira_ts(i.get("created")), so_tools._jira_ts(i.get("updated")), so_tools._jira_ts(i.get("resolved")), i.get("resolution"),
                     (base + i["key"]) if base and i.get("key") else None] for i in r["issues"]]
            info = datasets.from_rows(ids["user_id"], ids["conversation_id"], name, cols, rows, purpose or f"Jira: {jql}", source=f"Jira {r['query_id']}")
            info.update(query_id=r["query_id"], jql=jql, total_in_jira=r["total"], browse_url=base)
            if r["truncated"]:
                info["note"] = f"Jira has {r['total']} matches; the first {len(rows)} were extracted. Narrow the JQL and say the dataset is partial."
            return info
        return so_tools.to_json(so_tools._safe(go))

    return server


def main() -> None:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    # the DAA package lives next to app/ in the backend folder
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if here not in sys.path:
        sys.path.insert(0, here)
    from . import runtime
    runtime.install()
    from daa import mcp_server
    from daa.config import ConfigError
    try:
        target = mcp_server._resolve_target()
    except ConfigError as exc:
        print(f"oracle-mcp: {exc}", file=sys.stderr)
        sys.exit(2)
    if "--selftest" in sys.argv:
        sys.exit(mcp_server.selftest(target))
    build(target).run(transport="stdio")


if __name__ == "__main__":
    main()
