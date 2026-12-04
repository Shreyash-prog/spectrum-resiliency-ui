"""Find tables and columns by what they MEAN, not only by their exact name: a keyword index of the catalog and the stored ETL lineage.

Where:      <data dir>/search_index/<env>__<connection>.sqlite  -- the app's own folder on the server. Nothing is written to Oracle and nothing leaves the server.
What:       one entry per table and one per column of the schemas this connection allows: names, the words the names abbreviate (CUST -> customer,
            DISCO -> disconnect), table and column comments, and, when a lineage snapshot exists, the folder, workflow and mapping that load the table and
            the tables it is loaded from. Metadata only: no data rows, no credentials, no documents.
How:        SQLite full-text search (FTS5) when this Python has it; a plain word match when it does not. No model, no outside service.
Refresh:    rebuilt when it is missing, older than SO_SEARCH_INDEX_HOURS (168 by default, as the lineage snapshot) or older than the lineage snapshot.
            SO_SEARCH_INDEX=0 switches it off. One file per environment and connection, replaced in place: it does not grow over time.

  search(ctx, text, limit, kind)   ranked tables (and the columns that matched)
  status(ctx)                      exists, age, entries, size, which search method is in use
  build(ctx)                       read the catalog and store the index (all or nothing)
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..utils.logger import get_logger

log = get_logger("cox_eh.keyword_index")
FOLDER = "search_index"
_LOCK = threading.Lock()
_FTS: Optional[bool] = None

# What the short forms in table and column names stand for. Added to the index next to the name, so a question in plain words finds the abbreviated name.
ABBR: Dict[str, str] = {
    "ACCT": "account", "ACT": "account activity", "ADDR": "address", "ADJ": "adjustment", "AMT": "amount", "AR": "receivable", "AVG": "average", "BAL": "balance",
    "BILL": "billing bill invoice", "BUS": "business commercial", "CAT": "category", "CD": "code", "CHG": "charge change", "CHNL": "channel", "CNT": "count", "CNCL": "cancel",
    "COLL": "collection collections", "COMM": "commercial business", "CONN": "connect connection", "CRT": "created", "CREAT": "created", "CTRY": "country", "CUST": "customer",
    "DEPT": "department", "DESC": "description", "DIM": "dimension", "DISC": "disconnect discount churn", "DISCO": "disconnect churn", "DIV": "division", "DLQ": "delinquent delinquency",
    "DT": "date", "DTTM": "date time timestamp", "DUE": "due", "EFF": "effective", "EML": "email", "EMP": "employee", "EQUIP": "equipment", "EQP": "equipment", "ERR": "error reject",
    "EXP": "expiry expiration", "FCT": "fact", "FLG": "flag indicator", "GRP": "group", "HH": "household", "HSD": "internet broadband data", "IND": "indicator flag",
    "INS": "inserted", "INV": "invoice inventory", "LD": "load", "LOC": "location", "LVL": "level", "MKT": "market", "MRC": "monthly recurring charge revenue", "MRR": "monthly recurring revenue",
    "MTH": "month", "MON": "month", "NBR": "number", "NM": "name", "NRC": "non recurring charge", "NUM": "number", "ORD": "order", "ORG": "organisation organization",
    "PCT": "percent percentage", "PH": "phone", "PHN": "phone", "PMT": "payment", "PYMT": "payment", "PREV": "previous", "PROD": "product", "PROMO": "promotion", "QTR": "quarter",
    "QTY": "quantity", "RECON": "reconciliation", "REJ": "reject rejected", "RES": "residential", "RESI": "residential", "REV": "revenue", "RGN": "region", "SEQ": "sequence",
    "SLS": "sales", "SRC": "source", "STAT": "status", "STS": "status", "STG": "staging", "STRT": "start", "SUB": "subscriber", "SUBS": "subscriber subscribers", "SVC": "service",
    "SERV": "service", "TARG": "target", "TGT": "target", "TKT": "ticket", "TRANS": "transaction", "TXN": "transaction", "TYP": "type", "UPD": "updated", "USG": "usage",
    "VID": "video", "VOL": "volume", "WK": "week", "WO": "work order", "WRK": "work", "XFER": "transfer", "YR": "year", "ZIP": "postal code",
}
# Words people use for which the catalog uses another word.
SYNONYM: Dict[str, str] = {
    "churn": "disconnect", "attrition": "disconnect", "cancellation": "cancel disconnect", "client": "customer", "clients": "customer", "income": "revenue", "earnings": "revenue",
    "staff": "employee", "worker": "employee", "bill": "invoice billing", "arrears": "delinquent", "overdue": "delinquent due", "broadband": "internet", "tv": "video",
    "signup": "connect", "signups": "connect", "install": "connect work order", "outage": "ticket", "refund": "adjustment payment", "debt": "collection balance",
}
_STOP = {"the", "a", "an", "of", "for", "to", "in", "on", "by", "and", "or", "with", "from", "is", "are", "which", "what", "where", "table", "tables", "column", "columns",
         "data", "show", "me", "find", "give", "list", "all", "any", "that", "this", "have", "has", "about", "per", "do", "we", "our", "i", "need", "want", "hold", "holds", "stored"}


def enabled() -> bool:
    return (os.environ.get("SO_SEARCH_INDEX") or "1").strip().lower() not in ("0", "off", "false", "no")


def max_age_hours() -> float:
    try:
        return max(1.0, min(float(os.environ.get("SO_SEARCH_INDEX_HOURS") or 168), 24.0 * 60))
    except ValueError:
        return 168.0


def has_fts() -> bool:
    """Does this Python's SQLite carry full-text search? Checked once."""
    global _FTS
    if _FTS is None:
        try:
            c = sqlite3.connect(":memory:")
            c.execute("CREATE VIRTUAL TABLE t USING fts5(a, tokenize='porter unicode61')")
            c.close()
            _FTS = True
        except sqlite3.Error:
            _FTS = False
    return _FTS


def _dir() -> Path:
    from ..platform import store
    d = store.data_dir() / FOLDER
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def _canon(ctx: Dict[str, Any]) -> str:
    from . import conn_key
    return conn_key.canon(ctx.get("env"), ctx.get("connection"))


def path_for(ctx: Dict[str, Any]) -> Path:
    slug = "__".join(re.sub(r"[^A-Za-z0-9_.-]+", "_", str(p or "default")).strip("_")[:60] or "default" for p in (ctx.get("env"), _canon(ctx)))
    return _dir() / (slug + ".sqlite")


def words_of(name: str) -> str:
    """CUST_DISCO_DT -> 'cust disco dt customer disconnect churn date': the name's parts and what they stand for."""
    parts = [p for p in re.split(r"[^A-Za-z0-9]+", str(name or "")) if p]
    out: List[str] = [p.lower() for p in parts]
    for p in parts:
        full = ABBR.get(p.upper())
        if full:
            out.append(full)
    return " ".join(out)


def _meta(p: Path) -> Dict[str, Any]:
    if not p.exists():
        return {}
    try:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        try:
            return {k: json.loads(v) for k, v in con.execute("SELECT k, v FROM meta")}
        finally:
            con.close()
    except (sqlite3.Error, ValueError):
        return {}


def _snapshot(ctx: Dict[str, Any]) -> Any:
    try:
        from . import infa_lineage as il, lineage_snapshot as snap
        cfg = il.settings(ctx["actor"], ctx["env"], ctx.get("connection"))
        return snap.graph(ctx, cfg) if cfg.get("enabled") else None
    except Exception:                                                   # noqa: BLE001
        return None


def status(ctx: Dict[str, Any]) -> Dict[str, Any]:
    p = path_for(ctx)
    m = _meta(p)
    age = (time.time() - float(m["built_at"])) / 3600.0 if m.get("built_at") else None
    g = _snapshot(ctx)
    behind = bool(m and g is not None and float(g.meta.get("built_at") or 0) > float(m.get("built_at") or 0))
    return {"enabled": enabled(), "exists": bool(m), "built_at": m.get("built_at"), "age_hours": round(age, 1) if age is not None else None, "tables": m.get("tables"),
            "columns": m.get("columns"), "with_lineage": m.get("with_lineage"), "method": m.get("method"), "seconds": m.get("seconds"), "refresh_hours": max_age_hours(),
            "due": enabled() and (age is None or age >= max_age_hours() or behind), "stored_in": f"{FOLDER}/{p.name}",
            "size_kb": round(p.stat().st_size / 1024) if p.exists() else 0, "notes": m.get("notes") or []}


# ------------------------------------------------------------------ reading the catalog
def _catalog(ctx: Dict[str, Any]) -> Tuple[List[Tuple[str, str, str]], List[Tuple[str, str, str, str, str]], List[str]]:
    """(tables [(schema, table, comment)], columns [(schema, table, column, type, comment)], notes) for the schemas this connection allows. Trusted metadata reads."""
    from ..copilot import tools as T
    from ..resiliency import warehouse as wh
    allowed, ex = T._allowed(ctx)                                       # noqa: SLF001
    tables: List[Tuple[str, str, str]] = []
    cols: List[Tuple[str, str, str, str, str]] = []
    notes: List[str] = []
    for sch in allowed:
        try:
            if wh.is_demo():
                rows = ex.query("SELECT UPPER(c.table_schema), UPPER(c.table_name), UPPER(c.column_name), UPPER(c.data_type), d.comment FROM information_schema.columns c "
                                "LEFT JOIN duckdb_columns() d ON UPPER(d.schema_name) = UPPER(c.table_schema) AND UPPER(d.table_name) = UPPER(c.table_name) "
                                "AND UPPER(d.column_name) = UPPER(c.column_name) WHERE UPPER(c.table_schema) = ? ORDER BY 2, c.ordinal_position", [sch])[1]
                tcm: List[List[Any]] = []
            else:
                rows = ex.query("SELECT c.OWNER, c.TABLE_NAME, c.COLUMN_NAME, c.DATA_TYPE, cc.COMMENTS FROM ALL_TAB_COLUMNS c "
                                "LEFT JOIN ALL_COL_COMMENTS cc ON cc.OWNER = c.OWNER AND cc.TABLE_NAME = c.TABLE_NAME AND cc.COLUMN_NAME = c.COLUMN_NAME "
                                "WHERE c.OWNER = ? ORDER BY c.TABLE_NAME, c.COLUMN_ID", [sch])[1]
                tcm = T._try(ex, "SELECT TABLE_NAME, COMMENTS FROM ALL_TAB_COMMENTS WHERE OWNER = ? AND COMMENTS IS NOT NULL", [sch])     # noqa: SLF001
        except Exception as exc:                                        # noqa: BLE001 - one unreadable schema must not lose the others
            notes.append(f"{sch}: the catalog could not be read ({type(exc).__name__})")
            continue
        comment = {str(t).upper(): str(c or "") for t, c in tcm}
        seen = set()
        for s, t, c, ty, cm in rows:
            s, t, c = str(s).upper(), str(t).upper(), str(c).upper()
            if (s, t) not in seen:
                seen.add((s, t))
                tables.append((s, t, comment.get(t, "")))
            cols.append((s, t, c, str(ty or ""), str(cm or "")))
    return tables, cols, notes


def _also_runs_in(edges: List[Dict[str, Any]]) -> set:
    """Every workflow, worklet and session a mapping runs in, not only the first one named on the link (a reusable session runs in several workflows)."""
    out = set()
    for e in edges:
        for r in e.get("runs_in") or []:
            if isinstance(r, dict):
                out |= {str(r[k]) for k in ("workflow", "worklet", "session", "folder") if r.get(k)}
            elif r:
                out.add(str(r))
    return out


def build(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Read the catalog (and the stored lineage, when there is one) and write the index. The old index stays until the new one is complete."""
    p = path_for(ctx)
    with _LOCK:
        t0 = time.time()
        tables, cols, notes = _catalog(ctx)
        g = _snapshot(ctx)
        fts = has_fts()
        tmp = p.with_name(p.name + f".{os.getpid()}.{int(t0)}.building")
        try:
            con = sqlite3.connect(tmp)
            if fts:
                con.execute("CREATE VIRTUAL TABLE doc USING fts5(kind UNINDEXED, schema_name UNINDEXED, table_name UNINDEXED, column_name UNINDEXED, name, words, comment, lineage, "
                            "tokenize='porter unicode61')")
            else:
                con.execute("CREATE TABLE doc (kind TEXT, schema_name TEXT, table_name TEXT, column_name TEXT, name TEXT, words TEXT, comment TEXT, lineage TEXT)")
            con.execute("CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
            by_table: Dict[Tuple[str, str], List[str]] = {}
            for s, t, c, _, _ in cols:
                by_table.setdefault((s, t), []).append(c)
            with_lin = 0
            rows = []
            for s, t, cm in tables:
                lin = ""
                if g is not None:
                    ups = g.up.get(t) or []
                    downs = g.down.get(t) or []
                    if ups or downs:
                        with_lin += 1
                        bits = sorted({str(e.get(k)) for e in ups for k in ("folder", "workflow", "session", "mapping") if e.get(k)} | _also_runs_in(ups))
                        lin = " ".join(bits + sorted({str(e.get("source")) for e in ups})[:20] + sorted({str(e.get("target")) for e in downs})[:20])
                        lin = lin + " " + words_of(lin)
                names = by_table.get((s, t), [])
                rows.append(("table", s, t, "", f"{s} {t}", words_of(t) + " " + " ".join(words_of(c) for c in names[:400]), cm, lin))
            for s, t, c, ty, cm in cols:
                rows.append(("column", s, t, c, c, words_of(c), cm, ty))
            if g is not None:                                           # objects the repository knows that are not in the schemas this connection allows
                known = {t for _, t, _ in tables}
                for n in g.names:
                    if n in known:
                        continue
                    es = (g.up.get(n) or []) + (g.down.get(n) or [])
                    bits = sorted({str(e.get(k)) for e in es for k in ("folder", "workflow", "session", "mapping") if e.get(k)} | _also_runs_in(es))
                    lin = " ".join(bits)
                    rows.append(("table", "", n, "", n, words_of(n), "Known from the ETL repository only (not in the schemas this connection reads).", lin + " " + words_of(lin)))
                    with_lin += 1
            con.executemany("INSERT INTO doc (kind, schema_name, table_name, column_name, name, words, comment, lineage) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
            meta = {"built_at": time.time(), "built_by": ctx.get("actor"), "tables": len(tables), "columns": len(cols), "with_lineage": with_lin,
                    "method": "full-text search" if fts else "plain word match (this Python's SQLite has no full-text search)", "seconds": round(time.time() - t0, 1),
                    "env": ctx.get("env"), "connection": ctx.get("connection"), "notes": notes[:10]}
            con.executemany("INSERT INTO meta VALUES (?, ?)", [(k, json.dumps(v)) for k, v in meta.items()])
            con.commit()
            con.close()
            os.chmod(tmp, 0o600)
            os.replace(tmp, p)
            log.info("keyword index built: %s tables, %s columns, %.1f s", len(tables), len(cols), time.time() - t0)
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
    return status(ctx)


def ensure(ctx: Dict[str, Any]) -> Dict[str, Any]:
    st = status(ctx)
    if st["enabled"] and st["due"]:
        try:
            st = build(ctx)
        except Exception as exc:                                        # noqa: BLE001 - an old index is better than none
            log.warning("keyword index build failed: %s", type(exc).__name__)
            if not st["exists"]:
                raise
    return st


# ------------------------------------------------------------------ searching
def terms(text: str) -> List[str]:
    """The words to look for: the question's own words, what its short forms stand for and the catalog's word for an everyday one."""
    out: List[str] = []
    for w in re.findall(r"[A-Za-z0-9]+", str(text or "").lower()):
        if w in _STOP or (len(w) < 2 and not w.isdigit()):
            continue
        for x in [w] + SYNONYM.get(w, "").split() + ABBR.get(w.upper(), "").split():
            if x and x not in out:
                out.append(x)
    return out[:24]


def groups(text: str) -> List[List[str]]:
    """One list per word of the question: the word and what it may be called in the catalog. A table that covers more of the question's words ranks higher."""
    out: List[List[str]] = []
    for w in re.findall(r"[A-Za-z0-9]+", str(text or "").lower()):
        if w in _STOP or (len(w) < 2 and not w.isdigit()):
            continue
        g = [w[:-1] if len(w) > 4 and w.endswith("s") else w] + SYNONYM.get(w, "").split() + ABBR.get(w.upper(), "").split()
        if g not in out:
            out.append(g)
    return out[:12]


def search(ctx: Dict[str, Any], text: str, limit: int = 10, kind: str = "") -> Dict[str, Any]:
    """Tables ranked by how well their name, columns, comments and lineage match the words. `kind` 'column' returns matching columns instead."""
    if not enabled():
        return {"ok": False, "error": "The keyword index is switched off (SO_SEARCH_INDEX=0). Use find_tables or search_columns."}
    ws = terms(text)
    gs = groups(text)
    idents = re.findall(r"[a-z0-9$#]+(?:_[a-z0-9$#]+)+", str(text or "").lower())
    if not ws:
        return {"ok": False, "error": "Give one or more words that describe the data, for example 'customer disconnect date'."}
    st = ensure(ctx)
    p = path_for(ctx)
    limit = max(1, min(int(limit or 10), 40))
    con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    try:
        fts = str(st.get("method") or "").startswith("full-text search")
        hits: List[Tuple[float, str, str, str, str, str, str]] = []
        if fts:
            q = " OR ".join(f'"{w}"*' for w in ws)
            for r in con.execute("SELECT kind, schema_name, table_name, column_name, comment, lineage, bm25(doc, 0, 0, 0, 0, 6.0, 3.0, 2.0, 1.0), name, words FROM doc WHERE doc MATCH ? "
                                 "ORDER BY 7 LIMIT 600", (q,)):
                own, lin = f"{r[7]} {r[8]} {r[4] or ''}".lower(), str(r[5] or "").lower()
                cover = sum(1.0 if any(x in own for x in g) else (0.4 if any(x in lin for x in g) else 0.0) for g in gs)   # the table's own words count more than its jobs' names
                cover += sum(4.0 for i_ in idents if i_ in own or i_ in lin)                                               # an exact name typed in full (wf_hr_daily) is the strongest signal
                hits.append((-float(r[6]) * (1 + cover), r[0], r[1], r[2], r[3], r[4] or "", r[5] or ""))
            hits.sort(key=lambda h: -h[0])
        else:
            cond = " OR ".join("(name LIKE ? OR words LIKE ? OR comment LIKE ? OR lineage LIKE ?)" for _ in ws)
            args = [f"%{w}%" for w in ws for _ in range(4)]
            for r in con.execute(f"SELECT kind, schema_name, table_name, column_name, comment, lineage, name, words FROM doc WHERE {cond} LIMIT 5000", args):
                blob_name, blob = f"{r[6]} {r[7]}".lower(), f"{r[4] or ''} {r[5] or ''}".lower()
                score = sum(3.0 for w in ws if w in blob_name) + sum(1.0 for w in ws if w in blob) + sum(12.0 for i_ in idents if i_ in blob_name or i_ in blob)
                hits.append((score, r[0], r[1], r[2], r[3], r[4] or "", r[5] or ""))
            hits.sort(key=lambda h: -h[0])
    finally:
        con.close()
    if kind == "column":
        cols = [{"schema": h[2], "table": h[3], "column": h[4], "type": h[6], "comment": h[5][:200] or None, "score": round(h[0], 2)} for h in hits if h[1] == "column"][:limit]
        return {"ok": True, "words": ws, "columns": cols, "method": st.get("method"), "indexed_at": st.get("built_at")}
    agg: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for score, k, s, t, c, cm, lin in hits:
        a = agg.setdefault((s, t), {"schema": s, "table": t, "score": 0.0, "comment": None, "matched_columns": [], "has_lineage": False})
        if k == "table":
            a["score"] += score * 1.5
            a["comment"] = cm[:240] or None
            a["has_lineage"] = bool(lin)
        else:
            a["score"] += score / (1 + len(a["matched_columns"]))        # many weak column hits do not outrank one table that is about the subject
            if len(a["matched_columns"]) < 6:
                a["matched_columns"].append(c + (f" ({cm[:80]})" if cm else ""))
    ranked = sorted(agg.values(), key=lambda a: -a["score"])[:limit]
    for a in ranked:
        a["score"] = round(a["score"], 2)
    return {"ok": True, "words": ws, "tables": ranked, "method": st.get("method"), "indexed_at": st.get("built_at"), "tables_indexed": st.get("tables"),
            "note": "Ranked by name, columns, comments and stored lineage. These are candidates: describe_table the one you pick before using it, and say which you chose and why."
                    + ("" if ranked else " Nothing matched: try other words, or find_tables with part of the name.")}
