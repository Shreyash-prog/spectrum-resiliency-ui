"""The interactive lineage view: the data it is drawn from, and the file. Built by code from the lineage result and the data dictionary; no model
writes any of it, so a view costs no tokens beyond the short tool result that names the file.

  details(ctx, names)                       columns (type, nullable, definition) and the table comment for the tables this connection can describe
  view_data(ctx, res)                       a lineage result (infa_lineage.lineage) -> the viewer's data contract (daa/render/lineage_view.py)
  make_view(ctx, table, direction, depth)   trace, describe, render, store as a downloadable HTML file -> {report_id, url, ..., objects, links}
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

from ..resiliency import guarded_sql, warehouse as wh

MAX_DESCRIBED = 150            # tables whose columns are read for one view
COMMENT_MAX = 4000             # an Oracle table or column comment is at most 4000 characters: shown whole, never cut mid-sentence
MAX_COLUMNS = 400              # columns shown per table
SNAPSHOT_VIEW_CAP = 5000       # objects in one view when the stored snapshot answers: the page keeps them all and draws a slice (see lineage_view.js), so a lineage of a thousand is whole
VIEW_NODE_CAP = 400            # objects in one view (live or stored). A hub table such as a customer dimension feeds some 250 tables; the mini-map and search make that navigable


def _type(dt: Any, length: Any, prec: Any, scale: Any) -> str:
    t = str(dt or "").upper()
    if t in ("NUMBER", "DECIMAL", "NUMERIC") and prec not in (None, ""):
        return f"{t}({int(prec)}" + (f",{int(scale)})" if scale not in (None, "", 0) else ")")
    if ("CHAR" in t or t == "RAW") and length not in (None, "", 0) and "(" not in t:
        return f"{t}({int(length)})"
    return t


def details(ctx: Dict[str, Any], names: List[str]) -> Dict[str, Dict[str, Any]]:
    """{TABLE: {schema, comment, columns: [{name, type, nullable, comment}]}} for the names found in the schemas open on this connection. Fixed SQL, bound
    values, the data dictionary only. A table that is elsewhere (another database, behind a link) is simply not in the result."""
    names = sorted(list(dict.fromkeys(str(n).upper() for n in names if n))[:MAX_DESCRIBED])     # the first MAX_DESCRIBED as given: callers put the objects nearest the root first
    out: Dict[str, Dict[str, Any]] = {}
    if not names:
        return out
    try:
        conn = guarded_sql.resolve_connection(ctx["env"], ctx.get("connection"))
        allowed = [s.upper() for s in guarded_sql.policy(ctx["env"], conn)["allowed_schemas"]]
        ex = wh.executor_for(ctx["env"], conn["name"] if conn else None)
    except Exception:                                                   # noqa: BLE001
        return out
    if not allowed:
        return out
    am = ", ".join("?" * len(allowed))
    for i in range(0, len(names), 100):
        grp = names[i:i + 100]
        nm = ", ".join("?" * len(grp))
        try:
            if wh.is_demo():
                rows = ex.query("SELECT UPPER(table_schema), UPPER(table_name), UPPER(column_name), UPPER(data_type), NULL, NULL, NULL, CASE WHEN is_nullable = 'NO' THEN 'N' ELSE 'Y' END, NULL "
                                f"FROM information_schema.columns WHERE UPPER(table_schema) IN ({am}) AND UPPER(table_name) IN ({nm}) ORDER BY 1, 2, ordinal_position", allowed + grp)[1]
                tabs: List[List[Any]] = []
            else:
                rows = ex.query("SELECT c.OWNER, c.TABLE_NAME, c.COLUMN_NAME, c.DATA_TYPE, c.DATA_LENGTH, c.DATA_PRECISION, c.DATA_SCALE, c.NULLABLE, m.COMMENTS "
                                "FROM ALL_TAB_COLUMNS c LEFT JOIN ALL_COL_COMMENTS m ON m.OWNER = c.OWNER AND m.TABLE_NAME = c.TABLE_NAME AND m.COLUMN_NAME = c.COLUMN_NAME "
                                f"WHERE c.OWNER IN ({am}) AND c.TABLE_NAME IN ({nm}) ORDER BY c.OWNER, c.TABLE_NAME, c.COLUMN_ID", allowed + grp)[1]
                tabs = ex.query(f"SELECT OWNER, TABLE_NAME, COMMENTS FROM ALL_TAB_COMMENTS WHERE OWNER IN ({am}) AND TABLE_NAME IN ({nm})", allowed + grp)[1]
        except Exception:                                               # noqa: BLE001 - the view is still drawn; these tables just have no column list
            continue
        for owner, table, col, dt, ln, pr, sc, nullable, comment in rows:
            d = out.setdefault(str(table).upper(), {"schema": str(owner).upper(), "comment": None, "columns": []})
            if d["schema"] == str(owner).upper() and len(d["columns"]) < MAX_COLUMNS:      # the first schema (in the allowed order) that has the name
                d["columns"].append({"name": str(col), "type": _type(dt, ln, pr, sc), "nullable": str(nullable or "Y").upper() != "N", "comment": (str(comment).strip()[:COMMENT_MAX] if comment else None)})
        for owner, table, comment in tabs:
            d = out.get(str(table).upper())
            if d and d["schema"] == str(owner).upper() and comment:
                d["comment"] = str(comment).strip()[:COMMENT_MAX]
    return out


def field_links(ctx: Dict[str, Any], names: List[str], live: bool = False, on_query: Any = None) -> List[Dict[str, Any]]:
    """Field-to-field links for the tables of a view: from the stored snapshot when it has them, else one statement on the repository. [] when there are none
    or the repository's field-level view cannot be read (the view is still drawn, without the 'Fed by' column)."""
    from . import infa_lineage as il, lineage_snapshot as snap
    names = sorted(list(dict.fromkeys(il.bare(n) for n in names if n))[:MAX_DESCRIBED])
    try:
        cfg = il.settings(ctx["actor"], ctx["env"], ctx.get("connection"))
        if not names or not cfg.get("enabled") or not il.columns_on():
            return []
        g = None if live else snap.graph(ctx, cfg)
        if g is not None and g.has_fields():
            return g.fields(names, "target")
        if g is not None and str(g.meta.get("column_lineage") or "").startswith("not available"):
            return []                                                   # the last snapshot build already found the view unreadable: do not ask again per view
        return il._client(ctx, cfg, None, on_query).field_links(names, "target")        # noqa: SLF001
    except Exception:                                                   # noqa: BLE001
        return []


_FULL: Dict[str, Dict[str, Any]] = {}


def full_links(report_id: str) -> Dict[str, Any]:
    return _FULL.pop(report_id, None) or {}


def repository_columns(ctx: Dict[str, Any], names: List[str], on_query: Any = None) -> Dict[str, List[Dict[str, Any]]]:
    """Columns from the ETL repository's own source and target definitions, for the objects this connection's catalog cannot describe. {} when the repository
    is off or its definition views cannot be read (the view is drawn all the same)."""
    from . import infa_lineage as il
    names = sorted(list(dict.fromkeys(il.bare(n) for n in names if n))[:MAX_DESCRIBED])
    try:
        cfg = il.settings(ctx["actor"], ctx["env"], ctx.get("connection"))
        if not names or not cfg.get("enabled"):
            return {}
        return il._client(ctx, cfg, None, on_query, time_cap=il.repo_timeout()).definition_columns(names)      # noqa: SLF001
    except Exception:                                                   # noqa: BLE001
        return {}


def flow_levels(nodes: List[Dict[str, Any]], edges: List[Dict[str, Any]], roots: set, idle: Optional[set] = None) -> None:
    """Number the levels in the order the data flows: the LONGEST way to the root, not the shortest. The trace finds each object by its shortest way, so a step
    that also has a shortcut (LINE_SALES step 07 once loaded the staging table directly, through a mapping nothing runs any more) was numbered next to step 09
    instead of two steps before it. Links of mappings no session runs do not count, and neither does a read-back from the root. Changes `level` in place."""
    idle = idle or set()
    side = {n["id"]: (0 if n["id"] in roots else -1 if (n.get("level") or 0) < 0 else 1 if (n.get("level") or 0) > 0 else None) for n in nodes}
    use = [e for e in edges if e.get("mapping") not in idle and e["source"] != e["target"]]
    for sgn in (-1, 1):
        # upstream: from an object forward to the root; downstream: from the root forward to the object. Only links between objects of this side (and the root).
        nxt: Dict[str, List[str]] = {}
        for e in use:
            a, b = (e["source"], e["target"]) if sgn < 0 else (e["target"], e["source"])       # walk towards the root
            if side.get(a) == sgn and side.get(b) in (sgn, 0):
                nxt.setdefault(a, []).append(b)
        memo: Dict[str, int] = {}

        def far(v: str, path: frozenset) -> int:
            if v in roots:
                return 0
            if v in memo:
                return memo[v]
            best = 0
            for w in nxt.get(v, []):
                if w in path:                               # a loop inside one side: that link does not lengthen the way
                    continue
                d = far(w, path | {v})
                if w in roots or d > 0:
                    best = max(best, d + 1)
            memo[v] = best
            return best
        import sys
        lim = sys.getrecursionlimit()
        sys.setrecursionlimit(max(lim, 20000))
        try:
            for n in nodes:
                if side.get(n["id"]) == sgn:
                    d = far(n["id"], frozenset())
                    if d > 0:
                        n["level"] = sgn * d
        finally:
            sys.setrecursionlimit(lim)


def view_data(ctx: Dict[str, Any], res: Dict[str, Any], describe: bool = True, fields: Optional[List[Dict[str, Any]]] = None,
              repo_columns: Optional[Dict[str, List[Dict[str, Any]]]] = None) -> Dict[str, Any]:
    from . import lineage_supplied as ls
    names = [n["name"] for n in res.get("nodes") or []]
    det = details(ctx, [ls.key(n) for n in names]) if describe else {}
    for t, cols in (repo_columns or {}).items():                        # only where the catalog gave nothing: the catalog is the better description
        if not (det.get(t) or {}).get("columns"):
            det[t] = {"schema": (det.get(t) or {}).get("schema"), "comment": "Columns as defined in the ETL repository (this connection's catalog does not describe the object).",
                      "columns": [{"name": c["name"], "type": c.get("type") or "", "nullable": None, "comment": None} for c in cols[:MAX_COLUMNS]]}
    fed: Dict[str, Dict[str, List[str]]] = {}
    for f in fields or []:
        src = (f"{f['source']}.{f['source_column']}" if f.get("source") else "") or "(expression only)"
        expr = str(f.get("expression") or "").strip()
        text = src + (f" via {f['mapping']}" if f.get("mapping") else "") + (f": {expr[:160]}" if expr and expr.upper() != str(f.get("source_column") or "").upper() else "")
        lst = fed.setdefault(str(f["target"]).upper(), {}).setdefault(str(f["target_column"]).upper(), [])
        if text not in lst and len(lst) < 8:
            lst.append(text)
    for t, cols in fed.items():                                         # catalog columns get their feeders; a table the catalog cannot describe gets the columns the repository knows
        d = det.setdefault(t, {"schema": None, "comment": None, "columns": []})
        have = {str(c["name"]).upper(): c for c in d["columns"]}
        for c, lst in cols.items():
            if c in have:
                have[c]["fed_by"] = lst
            elif len(d["columns"]) < MAX_COLUMNS:
                d["columns"].append({"name": c, "type": "", "nullable": None, "comment": None, "fed_by": lst})
    ext: Dict[str, Dict[str, bool]] = {}
    for x in ((res.get("extend") or {}).get("objects") or []):
        ext.setdefault(ls.key(x["table"]), {})[x["direction"]] = True
    nodes = []
    loop: List[str] = []
    # A table on both sides of the root (the root is read back by steps that feed it: LINE_SALES is looked up by its own steps 07, 08 and 09) is drawn ONCE, on
    # the upstream side where it does its work, and the read-back is a link running back from the root. Two copies of every such table hid the order of the chain.
    for n in res.get("nodes") or []:
        k = ls.key(n["name"])
        d = det.get(k) or {}
        lvl, also = n.get("level", 0), n.get("also_level")
        if also and lvl and (also < 0) != (lvl < 0):
            lvl = min(lvl, also)
            loop.append(n["name"])
        nodes.append({"id": k, "name": n["name"], "schema": d.get("schema"), "level": lvl, "kind": n.get("kind") or "table", "origins": n.get("origins") or [],
                      "comment": d.get("comment"), "columns": d.get("columns") or None, **({"loop": True} if n["name"] in loop else {}),
                      "can_extend": {"upstream": bool(ext.get(k, {}).get("upstream")), "downstream": bool(ext.get(k, {}).get("downstream"))}})
    twin = bool(loop)

    # A mapping no session runs is still in the repository and still draws a link; nothing moves data along it. Real case: m_line_sales_inc_load_old.
    idle = sorted({str(e["mapping"]) for e in res.get("edges") or [] if e.get("mapping") and not e.get("session") and not e.get("workflow")
                   and str(e.get("origin") or "").startswith("Informatica")})

    def how(e: Dict[str, Any]) -> Any:
        return (str(e.get("how") or "link") + " \u00b7 no session runs this mapping") if e.get("mapping") in idle else e.get("how")
    edges, seen_e = [], set()
    for e in res.get("edges") or []:                                    # a link found from both directions is one link
        rec = {"source": ls.key(e["source"]), "target": ls.key(e["target"]), "origin": e.get("origin") or "Informatica repository", "how": how(e), "folder": e.get("folder"),
               "workflow": e.get("workflow"), "worklet": e.get("worklet"), "session": e.get("session"), "mapping": e.get("mapping"), "instance": e.get("instance")}
        sig = (rec["source"], rec["target"], rec["origin"], rec["mapping"], rec["how"], rec["instance"], rec["folder"])
        if sig not in seen_e:
            seen_e.add(sig)
            edges.append(rec)
    flow_levels(nodes, edges, {ls.key(x) for x in (res.get("roots") or [res.get("table") or ""])}, set(idle))
    lvl_of = {n["id"]: n.get("level") or 0 for n in nodes}
    rk = {ls.key(x) for x in (res.get("roots") or [res.get("table") or ""])}
    for rec in edges:                                                   # the root read back by a step that feeds it: the page draws this link running backwards
        if rec["source"] in rk and lvl_of.get(rec["target"], 0) < 0:
            rec["back"] = True
    notes = [t for t in (res.get("truncated") or []) if isinstance(t, str)][:6]
    if idle:
        notes.insert(0, f"No session runs {', '.join(idle[:6])}{' and others' if len(idle) > 6 else ''}: the mapping{'s are' if len(idle) > 1 else ' is'} in the repository and "
                        "the link is drawn, but nothing moves data along it. Its links are marked \"no session runs this mapping\".")
    if twin:
        names_ = sorted(loop)
        notes.insert(0, f"Loop: {', '.join(names_[:8])}{' and others' if len(names_) > 8 else ''} {'feeds' if len(names_) == 1 else 'feed'} the root and "
                        f"{'reads' if len(names_) == 1 else 'read'} it back. Each is drawn once, where it feeds the root; the read-back is the link that runs back from the root.")
    return {"title": res.get("title") or f"Lineage of {res.get('table')}", "root": [ls.key(x) for x in (res.get("roots") or [res.get("table") or ""])], "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "meta": {"repository": res.get("repository"), "source": res.get("source") or "", "env": ctx.get("env"), "connection": ctx.get("connection") or "default",
                     "direction": res.get("direction"), "depth": res.get("depth"), "notes": notes},
            "nodes": nodes, "edges": edges, "cannot_tell": list(res.get("cannot_tell") or [])[:6]}


def make_view(ctx: Dict[str, Any], table: str, direction: str = "both", depth: Optional[int] = None, folder: str = "", supplied: Optional[List[Dict[str, Any]]] = None,
              live: bool = False, on_query: Any = None) -> Dict[str, Any]:
    """Trace the lineage, read the column definitions, render the interactive page and store it as a file the person can open and download."""
    from daa.render import lineage_view as page
    from ..copilot import deliver
    from . import infa_lineage as il, lineage_snapshot as snap
    cfg = il.settings(ctx["actor"], ctx["env"], ctx.get("connection"))
    stored = (not live) and cfg.get("enabled") and snap.graph(ctx, cfg) is not None
    d = int(depth) if depth else (il.SNAPSHOT_MAX_DEPTH if stored else il.LIVE_DEEP_MAX)    # the whole chain: free from the snapshot; live, for as long as it stays narrow
    res = il.lineage(ctx, table, direction, d, folder, "", supplied or [], on_query=on_query, live=live, node_cap=VIEW_NODE_CAP, snapshot_cap=SNAPSHOT_VIEW_CAP,
                     narrow_after=(il.DEFAULT_DEPTH if not depth else None if int(depth) <= il.MAX_DEPTH else il.MAX_DEPTH), pipeline_from_snapshot=not depth)       # the view draws up to 160 objects, live or stored; what does not fit is counted and named
    if not res.get("edges"):
        # "nothing found" must never hide a read that did not finish: a statement that ran out of time is said, by direction
        unread = [t for t in (res.get("truncated") or []) if isinstance(t, str) and ("could not be read" in t or "time limit" in t or "was not read" in t)]
        why = (" Part of the repository was NOT read, so this is not a confirmed 'nothing': " + " | ".join(unread[:3]) + " Ask again, or ask for one direction.") if unread else ""
        return {"ok": False, "error": (res.get("empty") or res.get("how_to_switch_on") or f"No lineage was found for {table}.") + why, "not_read": res.get("not_read"), "etl_repository": res.get("etl_repository"),
                "queries": res.get("queries") or []}
    # How each table in the view is loaded, shown when it is clicked: the mapping, where it runs, every transformation with the logic it holds, and the SQL.
    # Read live in a few statements for the root and the objects nearest to it (SQL text is not kept in the snapshot). A read that failed says that it failed.
    from . import lineage_supplied as _lsq
    near = sorted((n for n in res.get("nodes") or [] if _lsq.is_table(n["name"])), key=lambda n: (abs(int(n.get("level") or 0)), n["name"]))
    logic = il.load_logic_many(ctx, [n["name"] for n in near], on_query=on_query)
    return finish_view(ctx, res, table, live=live, on_query=on_query, root_logic=logic)


def finish_view(ctx: Dict[str, Any], res: Dict[str, Any], table: str, live: bool = False, on_query: Any = None, root_logic: Optional[Dict[str, List[Dict[str, Any]]]] = None) -> Dict[str, Any]:
    """A lineage result (one table, several tables merged, or the path between two) -> described, rendered, stored as a file; the short account of it."""
    from daa.render import lineage_view as page
    from ..copilot import deliver
    # nearest the root first: columns and field links are read for the first MAX_DESCRIBED objects, and in a lineage of a thousand those are the ones opened first
    node_names = [n["name"] for n in sorted(res.get("nodes") or [], key=lambda n: (abs(int(n.get("level") or 0)), str(n.get("name") or "")))]
    from . import lineage_supplied as _ls
    described_now = details(ctx, [_ls.key(n) for n in node_names])
    missing = [n for n in node_names if not (described_now.get(_ls.key(n)) or {}).get("columns") and _ls.is_table(n)]
    data = view_data(ctx, res, fields=field_links(ctx, node_names, live=live, on_query=on_query),
                     repo_columns=repository_columns(ctx, missing, on_query=on_query) if missing else None)
    logic_tables = 0
    if root_logic:
        from . import infa_lineage as _ilx, lineage_supplied as _lsx
        rk = _lsx.key(res.get("table") or table)
        failed = root_logic.get("__failed__") or {}
        # A step the framework config states (EH: staging into the final table) has no mapping to read: its load logic is the config row itself.
        stated: Dict[str, List[Dict[str, Any]]] = {}
        for e in res.get("edges") or []:
            if str(e.get("origin") or "") == "Framework config":
                head = "\n".join(x for x in [f"-- {e.get('how')}", f"-- From {e.get('source')} into {e.get('target')}", f"-- Workflow: {e.get('workflow')}" if e.get("workflow") else "",
                                             f"-- Command task: {e.get('session')}" if e.get("session") else "", f"-- Job: {e.get('mapping')}" if e.get("mapping") else "",
                                             "-- Read from INFA_PROCESS_METADATA_CFG"] if x)
                lst = stated.setdefault(_lsx.key(e["target"]), [])
                if not any(b_["mapping"] == (e.get("mapping") or "") for b_ in lst):
                    lst.append({"mapping": e.get("mapping") or "", "folder": None, "instance": "", "kind": "Framework config", "sql": head})
                    if e.get("logic"):
                        lst.append({"mapping": e.get("mapping") or "", "folder": None, "instance": e.get("session") or "", "kind": "EH check SQL (dq_sql)", "sql": _ilx._whole(e["logic"])})   # noqa: SLF001
        for n in data["nodes"]:
            blocks = root_logic.get(_ilx.bare(n["name"])) or []
            blocks = list(blocks) + stated.get(n["id"], [])
            why = failed.get(_ilx.bare(n["name"]))
            if why and not root_logic.get(_ilx.bare(n["name"])):          # this table's read did not finish: say so on the table itself, and how to get it
                blocks.append({"mapping": "", "folder": None, "instance": "", "kind": "Mapping logic not read",
                               "sql": f"-- The mappings that load {n['name']} could not be read for this page: {str(why)[:300]}\n-- Ask: how is {n['name']} loaded"})
            if blocks:
                n["logic"] = blocks
                logic_tables += 1
    html = page.build_html(data)
    f = deliver._register(ctx["actor"], ctx["env"], data["title"], "html", html, {"lineage_view": True, "table": res.get("table"), "direction": res.get("direction"), "depth": res.get("depth")})   # noqa: SLF001
    described = sum(1 for n in data["nodes"] if n.get("columns"))
    by_level: Dict[str, Dict[str, int]] = {"upstream": {}, "downstream": {}}
    for n in data["nodes"]:
        lv_ = int(n.get("level") or 0)
        if lv_:
            side_ = by_level["upstream" if lv_ < 0 else "downstream"]
            side_[str(abs(lv_))] = side_.get(str(abs(lv_)), 0) + 1
    shown = {"objects": len(data["nodes"]), "upstream": sum(by_level["upstream"].values()), "downstream": sum(by_level["downstream"].values()), "by_level": by_level,
             "more_at_the_edge": {k: sum(1 for x in ((res.get("extend") or {}).get("objects") or []) if x.get("direction") == k) + int(((res.get("extend") or {}).get("not_listed") or {}).get(k) or 0)
                                  for k in ("upstream", "downstream")},
             "node_limit_reached": bool(res.get("left_out")), "left_out": res.get("left_out"), "too_wide": res.get("too_wide"),
             "depth_limited": res.get("depth_limited")}
    # how much exists in all, so the person knows whether to ask for more: exact from the stored snapshot; unknown from a live read beyond the levels it covered
    totals = None
    try:
        from . import infa_lineage as _il, lineage_snapshot as _snap
        _cfg = _il.settings(ctx["actor"], ctx["env"], ctx.get("connection"))
        _g = None if live else (_snap.graph(ctx, _cfg) if _cfg.get("enabled") else None)
        if _g is not None and not res.get("roots"):
            _root = _il.bare(res.get("table") or table)
            totals = {"upstream": _g.closure(_root, "upstream"), "downstream": _g.closure(_root, "downstream"), "from": _g.label()}
    except Exception:                                                   # noqa: BLE001
        totals = None
    shown["totals"] = totals
    cap_bits = [f"{shown['objects']} objects shown"]
    if totals:
        cap_bits.append(f"upstream {shown['upstream']} of {totals['upstream']['objects']}")
        cap_bits.append(f"downstream {shown['downstream']} of {totals['downstream']['objects']}")
    else:
        cap_bits.append(f"upstream {shown['upstream']}, downstream {shown['downstream']} (totals are known once the stored snapshot is built)")
    if res.get("left_out"):
        cap_bits.append(f"{res['left_out']['upstream'] + res['left_out']['downstream']} more found, not shown")
    caption = " · ".join(cap_bits)
    column_links = sum(len(c.get("fed_by") or []) for n in data["nodes"] for c in (n.get("columns") or []))
    root = str(res.get("table") or table).upper()
    short = root.split(".")[-1]

    def _is_root(name: Any) -> bool:
        n = str(name or "").upper()
        return n == root or n.split(".")[-1] == short

    def _hop(e: Dict[str, Any], other: str) -> Dict[str, Any]:
        return {k: v for k, v in {"table": e.get(other), "folder": e.get("folder"), "workflow": e.get("workflow"), "session": e.get("session"),
                                  "mapping": e.get("mapping"), "origin": e.get("origin")}.items() if v}

    def _group(side: str, other: str) -> List[Dict[str, Any]]:
        """One entry per table on the other side, with the mappings that link it (a table linked by five mappings is one line, not five)."""
        by: Dict[str, Dict[str, Any]] = {}
        for e in res["edges"]:
            if not _is_root(e.get(side)) or _is_root(e.get(other)):
                continue
            h = _hop(e, other)
            g = by.setdefault(str(h.get("table")).upper(), {"table": h.get("table"), "mappings": [], "workflows": [], "folders": [], "origin": h.get("origin")})
            for k, lst in (("mapping", "mappings"), ("workflow", "workflows"), ("folder", "folders")):
                if h.get(k) and h[k] not in g[lst]:
                    g[lst].append(h[k])
            g.setdefault("session", h.get("session"))
        for g in by.values():                                           # the tool result stays short: the full list is in the view
            g["mappings"], g["workflows"], g["folders"] = g["mappings"][:6], g["workflows"][:4], g["folders"][:3]
        return sorted(by.values(), key=lambda g: (-len(g["mappings"]), str(g["table"])))

    loaded_all, read_all = _group("target", "source"), _group("source", "target")
    loaded_by, read_by = loaded_all[:8], read_all[:8]
    full = {"loaded_by": [{"table": g["table"], "mappings": g["mappings"], "workflows": g["workflows"], "folders": g["folders"], "session": g.get("session")} for g in loaded_all[:300]],
            "read_by": [{"table": g["table"], "mappings": g["mappings"], "workflows": g["workflows"], "folders": g["folders"], "session": g.get("session")} for g in read_all[:300]]}
    both_sides_count = len({str(g["table"]).upper() for g in loaded_all} & {str(g["table"]).upper() for g in read_all})
    self_maps = sorted({str(e.get("mapping")) for e in res["edges"] if _is_root(e.get("source")) and _is_root(e.get("target")) and e.get("mapping")})
    _FULL[f["report_id"]] = full                                       # every direct link, for the table in the answer; kept out of the tool result so that stays short
    return {"ok": True, **{k: f[k] for k in ("report_id", "url", "title", "format", "bytes")}, "view_url": f["url"] + "/view", "caption": caption, "objects": len(data["nodes"]), "links": len(data["edges"]), "described": described, "column_links": column_links, "shown": shown, "load_logic_tables": logic_tables, "inferred": res.get("inferred"), "schema": ({k: v for k, v in res["schema"].items() if k != "left_out_other_schema"} if res.get("schema") else None),
            "depth": res.get("depth"), "direction": res.get("direction"), "source": res.get("source"), "repository": res.get("repository"),
            "headline": {"table": res.get("table") or table, "loaded_by": loaded_by, "read_by": read_by, "searched": res.get("searched"),
                         "loaded_by_count": len(loaded_all), "read_by_count": len(read_all), "reads_and_writes_itself": self_maps[:12] or None, "both_sides_count": both_sides_count, "not_read": res.get("not_read") or None,
                         "note": "Enough for the headline of the answer: what loads the table directly and what reads it directly. No second lineage call is needed for it."},
            "extend": [{"table": x["table"], "direction": x["direction"]} for x in ((res.get("extend") or {}).get("objects") or [])][:10],
            "queries": res.get("queries") or [], "truncated": res.get("truncated") or False,
            "say": "The interactive lineage view is attached as a file: it opens in any browser, has light and dark mode, and clicking an object lights up everything that feeds it "
                   "and everything it feeds. Do not describe the whole graph in the answer: give the headline (what loads the table, what reads it), name the file, and list the "
                   "objects in `extend` as places the person can go further."}


def merged(results: List[Dict[str, Any]], title: str) -> Dict[str, Any]:
    """Several lineage results as one graph (one view): every table asked for is a root; an object seen from two roots is drawn once."""
    from . import lineage_supplied as ls
    roots = [r.get("table") for r in results if r.get("table")]
    root_keys = {ls.key(x) for x in roots}
    nodes: Dict[str, Dict[str, Any]] = {}
    edges, seen, trunc, queries, ext = [], set(), [], [], []
    for r in results:
        for n in r.get("nodes") or []:
            k = ls.key(n["name"])
            cur = nodes.get(k)
            lvl = 0 if k in root_keys else int(n.get("level") or 0)
            if cur is None or abs(lvl) < abs(int(cur.get("level") or 0)):
                nodes[k] = {**n, "level": lvl, "origins": sorted(set((cur or {}).get("origins") or []) | set(n.get("origins") or []))}
        for e in r.get("edges") or []:
            k = (ls.key(e["source"]), ls.key(e["target"]), e.get("mapping"), e.get("folder"), e.get("how"), e.get("instance"))
            if k not in seen:
                seen.add(k)
                edges.append(e)
        trunc += [t for t in (r.get("truncated") or []) if isinstance(t, str) and t not in trunc]
        queries += r.get("queries") or []
        ext += [x for x in ((r.get("extend") or {}).get("objects") or []) if ls.key(x["table"]) not in root_keys]
    first = results[0] if results else {}
    return {"ok": True, "table": ", ".join(str(x) for x in roots), "roots": roots, "title": title, "direction": first.get("direction"), "depth": max([int(r.get("depth") or 0) for r in results] or [0]),
            "nodes": sorted(nodes.values(), key=lambda n: (n["level"], n["name"])), "edges": edges, "truncated": trunc or False, "queries": queries,
            "source": first.get("source"), "repository": first.get("repository"), "extend": {"objects": ext[:12]} if ext else None,
            "not_read": {k: v for r in results for k, v in (r.get("not_read") or {}).items()} or None}


def relation(ctx: Dict[str, Any], a: str, b: str, depth: Optional[int] = None, on_query: Any = None) -> Dict[str, Any]:
    """How two tables are related in the lineage: a path from one to the other (either way), else what they share upstream or downstream, within the levels read.
    Read by code from the snapshot (up to 12 levels) or the repository (up to 4). Returns the facts and a merged result to draw."""
    from collections import deque
    from . import infa_lineage as il, lineage_supplied as ls
    d = int(depth or il.SNAPSHOT_MAX_DEPTH)
    ra = il.lineage(ctx, a, "both", d, on_query=on_query, node_cap=VIEW_NODE_CAP, snapshot_cap=SNAPSHOT_VIEW_CAP)
    ka, kb = ls.key(ra.get("table") or a), ls.key(il.bare(b))
    out: Dict[str, Any] = {"a": ra.get("table") or il.bare(a), "b": il.bare(b), "depth": ra.get("depth"), "source": ra.get("source"), "kind": "none", "path": [], "results": [ra]}

    def path(edges: List[Dict[str, Any]], src: str, dst: str) -> List[Dict[str, Any]]:
        adj: Dict[str, List[Dict[str, Any]]] = {}
        for e in edges:
            adj.setdefault(ls.key(e["source"]), []).append(e)
        prev: Dict[str, Any] = {src: None}
        q = deque([src])
        while q:
            cur = q.popleft()
            if cur == dst:
                break
            for e in adj.get(cur, []):
                t = ls.key(e["target"])
                if t not in prev:
                    prev[t] = e
                    q.append(t)
        if dst not in prev:
            return []
        steps, cur = [], dst
        while prev[cur] is not None:
            steps.append(prev[cur])
            cur = ls.key(prev[cur]["source"])
        return list(reversed(steps))
    fwd, back = path(ra.get("edges") or [], ka, kb), path(ra.get("edges") or [], kb, ka)
    if fwd or back:
        out.update(kind="feeds" if fwd else "fed_by", path=fwd or back)
        return out
    rb = il.lineage(ctx, b, "both", d, on_query=on_query, node_cap=VIEW_NODE_CAP, snapshot_cap=SNAPSHOT_VIEW_CAP)
    out["results"].append(rb)
    la = {ls.key(n["name"]): int(n.get("level") or 0) for n in ra.get("nodes") or []}
    lb = {ls.key(n["name"]): int(n.get("level") or 0) for n in rb.get("nodes") or []}
    name = {ls.key(n["name"]): n["name"] for n in (ra.get("nodes") or []) + (rb.get("nodes") or [])}
    both = (set(la) & set(lb)) - {ka, kb}
    up = sorted((abs(la[k]) + abs(lb[k]), name[k]) for k in both if la[k] < 0 and lb[k] < 0)
    down = sorted((abs(la[k]) + abs(lb[k]), name[k]) for k in both if la[k] > 0 and lb[k] > 0)
    if up or down:
        out.update(kind="shared", shared_upstream=[n for _, n in up][:12], shared_downstream=[n for _, n in down][:12])
    out["not_found"] = [x for x, r in ((out["a"], ra), (out["b"], rb)) if not r.get("edges")]
    return out
