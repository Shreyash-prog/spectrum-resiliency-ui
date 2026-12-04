"""The Analysis agent's ETL lineage tools (both engines): the Informatica repository, plus whatever the person supplied.

  etl_lineage(table, direction, depth, folder, extra_edges, doc_ids)   nodes, edges, one Mermaid diagram, a compact table
  etl_readers(table) / etl_writers(table)                               one hop, with the mappings, sessions and workflows
  etl_workflow(folder, workflow)                                        every source and target of a workflow
  lineage_notes(action, ...)                                            the person's saved lineage notes: list, add, remove

No model here: app/services/infa_lineage.py builds and runs the repository SQL through the guard; app/services/lineage_supplied.py reads what the person gave.
Supplied text and documents are data. A note is saved only when the person asked for it to be remembered.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from ..services import infa_lineage as il, lineage_supplied as ls

USE_SUPPLIED = ("The person's own information is part of this result: every edge has an `origin` (Informatica repository, SQL/catalog lineage, supplied by you, attached document <name>, "
                "saved note). Say which origin each hop came from, report `discrepancies` as they are instead of picking a side, and repeat `unparsed` lines so the person "
                "knows what could not be read.")


def _supplied(ctx: Dict[str, Any], extra_edges: Any, doc_ids: Optional[List[int]]) -> Dict[str, Any]:
    return ls.gather(ctx["actor"], ctx["env"], ctx.get("connection"), extra_edges, doc_ids)


def _finish(res: Dict[str, Any], sup: Dict[str, Any], with_sql: bool) -> Dict[str, Any]:
    if sup["sources"] or sup["unparsed"]:
        res["supplied"] = {"sources": sup["sources"], "unparsed": sup["unparsed"], "how_to_use": USE_SUPPLIED}
        amb = [e["ambiguous"] for e in sup["edges"] if e.get("ambiguous")]
        if amb:
            res["supplied"]["ambiguous"] = amb[:5]
            res["supplied"]["ask"] = "A supplied edge can be read two ways. Ask the person ONE question about it (ask_user), then carry on."
    if res.get("etl_repository") == "off" and not res.get("edges"):
        res["ok"] = False
        res["error"] = res.get("how_to_switch_on") or il.HOW_TO_SWITCH_ON
    failed = [t for t in (res.get("truncated") or []) if "could not be read" in t]
    if failed and not [e for e in res.get("edges") or [] if e.get("origin") == il.ORIGIN]:
        res["ok"] = bool(res.get("edges"))
        res["error"] = failed[0] + " Open \"ETL repository\" in the Analyst toolbar, check the schema and how it is reached, and press Test."
    if not with_sql:
        res["queries"] = [{k: v for k, v in q.items() if k in ("query_id", "purpose", "rows", "elapsed_ms", "cached")} for q in res.get("queries") or []]
    res["cite"] = "Cite the query ids in `queries` for what came from the repository."
    return res


class Tools:
    """Bound to one person, environment and connection (the tool server's ctx). `emit` receives each repository query for the evidence trail."""

    def __init__(self, ctx: Dict[str, Any], emit: Optional[Callable[[str, Dict[str, Any]], None]] = None, with_sql: bool = False) -> None:
        self.ctx, self.emit, self.with_sql = ctx, emit, with_sql
        self._full: List[Dict[str, Any]] = []

    def _on_query(self, r: Dict[str, Any]) -> None:
        self._full.append(r)
        if self.emit:
            self.emit("query", {k: r.get(k) for k in ("query_id", "sql", "columns", "row_count", "truncated", "elapsed_ms", "env", "source", "tables", "retrieved_at", "purpose")} | {"rows": (r.get("rows") or [])[:25]})

    def _queries(self, res: Dict[str, Any]) -> Dict[str, Any]:
        if self.with_sql:                                              # the engine that builds its evidence cards from the tool result itself
            full = {q["query_id"]: q for q in self._full}
            res["queries"] = [{**q, **{k: full[q["query_id"]].get(k) for k in ("sql", "columns", "row_count", "truncated", "env", "source", "tables", "retrieved_at")}} if q.get("query_id") in full else q
                              for q in res.get("queries") or []]
        self._full = []
        return res

    def etl_lineage(self, table: str, direction: str = "both", depth: int = 2, folder: str = "", extra_edges: Any = None, doc_ids: Optional[List[int]] = None, match: str = "",
                    live: bool = False) -> Dict[str, Any]:
        sup = _supplied(self.ctx, extra_edges, doc_ids)
        res = il.lineage(self.ctx, table, direction, depth, folder, match, sup["edges"], on_query=self._on_query, live=bool(live))
        return _finish(self._queries(res), sup, self.with_sql)

    def lineage_view(self, table: str, direction: str = "both", depth: int = 0, folder: str = "", extra_edges: Any = None, doc_ids: Optional[List[int]] = None, live: bool = False) -> Dict[str, Any]:
        """The interactive, downloadable lineage page for a table (built by code: the answer only names the file)."""
        from ..services import lineage_view_data as lv
        sup = _supplied(self.ctx, extra_edges, doc_ids)
        res = lv.make_view(self.ctx, table, direction, depth or None, folder, sup["edges"], live=bool(live), on_query=self._on_query)
        return self._queries(res)

    def etl_column_lineage(self, table: str, column: str = "", direction: str = "upstream", depth: int = 2, live: bool = False) -> Dict[str, Any]:
        """Which source field feeds which target column (and through which expression), hop by hop."""
        res = il.column_lineage(self.ctx, table, column, direction, depth, bool(live), on_query=self._on_query)
        return self._queries(res)

    def etl_load_logic(self, table: str) -> Dict[str, Any]:
        """The SQL and column expressions of the mappings that load a table."""
        return self._queries(il.load_logic(self.ctx, table, on_query=self._on_query))

    def etl_rca_pack(self, table: str, column: str = "") -> Dict[str, Any]:
        """The upstream path, load SQL, latest runs and checklist of source tables for a root-cause analysis of a table, in one read."""
        return self._queries(il.rca_pack(self.ctx, table, column, on_query=self._on_query))

    def etl_run_stats(self, table: str, limit: int = 30) -> Dict[str, Any]:
        """Rows read, written and rejected in the latest loads of a table, from the repository's run log."""
        return self._queries(il.run_stats(self.ctx, table, limit, on_query=self._on_query))

    def find_data(self, words: str, limit: int = 10, kind: str = "") -> Dict[str, Any]:
        """Tables (or columns) found by meaning, from the keyword index of the catalog and the stored lineage."""
        from ..services import keyword_index as ki
        return ki.search(self.ctx, words, limit, "column" if str(kind).lower().startswith("col") else "")

    def etl_readers(self, table: str, folder: str = "", extra_edges: Any = None, doc_ids: Optional[List[int]] = None, match: str = "") -> Dict[str, Any]:
        sup = _supplied(self.ctx, extra_edges, doc_ids)
        res = il.readers(self.ctx, table, folder, match, sup["edges"], on_query=self._on_query)
        return _finish(self._queries(res), sup, self.with_sql)

    def etl_writers(self, table: str, folder: str = "", extra_edges: Any = None, doc_ids: Optional[List[int]] = None, match: str = "") -> Dict[str, Any]:
        sup = _supplied(self.ctx, extra_edges, doc_ids)
        res = il.writers(self.ctx, table, folder, match, sup["edges"], on_query=self._on_query)
        return _finish(self._queries(res), sup, self.with_sql)

    def etl_workflow(self, folder: str, workflow: str, with_runs: bool = False) -> Dict[str, Any]:
        res = il.workflow_tables(self.ctx, folder, workflow, with_runs, on_query=self._on_query)
        if res.get("etl_repository") == "off":
            res["error"] = res.get("how_to_switch_on") or il.HOW_TO_SWITCH_ON
        return _finish(self._queries(res), {"sources": [], "unparsed": [], "edges": []}, self.with_sql)

    def lineage_notes(self, action: str = "list", text: str = "", scope: str = "me", note_id: str = "") -> Dict[str, Any]:
        a, env, conn = self.ctx["actor"], self.ctx["env"], self.ctx.get("connection")
        act = (action or "list").lower()
        if act == "list":
            return {"ok": True, "notes": [{k: n.get(k) for k in ("id", "text", "scope", "owner", "mine", "source", "created_at", "updated_at", "edges", "unparsed")} for n in ls.notes_list(a, env, conn)],
                    "where": "Saved in Spectrum's own store for this environment and connection; never written to the database."}
        if act == "add":
            n = ls.notes_add(a, env, conn, text, scope, source="saved by the agent at your request")
            return {"ok": True, "saved": {k: n.get(k) for k in ("id", "scope", "edges", "unparsed")},
                    "say": "Tell the person the note was saved, for whom (only them, or the team), and which lines could not be read as lineage."}
        if act in ("remove", "delete"):
            ls.notes_remove(a, env, conn, note_id)
            return {"ok": True, "removed": note_id}
        raise ValueError("action is list, add or remove")
