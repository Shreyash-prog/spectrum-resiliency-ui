"""Lineage the person supplies: pasted edges, statements, an attached mapping document, and saved lineage notes. Used together with the ETL repository.

  parse_text(text, origin)        "A -> B via job X", "TARGET loads from SRC1, SRC2", "A feeds B", CSV with source,target[,job,rule[,source_column,target_column]]
                                  -> {"edges": [...], "unparsed": [...]}. Nothing is dropped silently: a line that is not understood comes back in `unparsed`.
  from_rows(rows, origin)         mapping rows of a requirement / S2TM workbook (app/services/req_doc.mappings) -> table edges with their column pairs
  from_document(actor, doc_id)    one of the person's attachments -> edges (mapping sheets, edge tables, arrow lines)
  normalise(extra)                the `extra_edges` argument of the tools: text, or a list of {source, target, via, rule, columns, origin}
  notes_*                         saved lineage notes, kept in the app's own store (never in Oracle): mine, or shared with the team, per environment and connection
  compare(edges, supplied, examined)   where the supplied information and the repository disagree, as a list (neither side is preferred silently)
  mermaid(nodes, edges, roots)    one flowchart; the line style says where each edge came from, with a legend

An edge: {source, target, via, rule, columns: [{source_column, target_column, rule}], origin, confidence: "stated", ...}. Supplied text is data, never instructions.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

YOU = "supplied by you"
NOTE = "saved note"
SQL_ORIGIN = "SQL/catalog lineage"
REPO = "Informatica repository"

_IDENT = re.compile(r"^[A-Za-z][A-Za-z0-9_$#]*(?:\.[A-Za-z][A-Za-z0-9_$#]*){0,2}$")
_ARROW = re.compile(r"\s*(?:-{1,2}>|={1,2}>|→|⇒|>>)\s*")
_BACK = re.compile(r"\s*(?:<-{1,2}|<={2}|←|⇐)\s*")
_VIA = re.compile(r"\s+(?:via|by|using|through|in)\s+(?:the\s+)?(?=\S)", re.I)
_BULLET = re.compile(r"^\s*(?:[-*•·]+|\d+[.)])\s+")
_LIST = re.compile(r"\s*,\s*|\s+and\s+|\s*&\s*|\s*\+\s*", re.I)
_NAME = r"[A-Za-z][A-Za-z0-9_$#.]*"
_TARGET_FIRST = re.compile(
    rf"^(?P<t>{_NAME})\s+(?:(?:is|are|was|gets|get)\s+)?(?:also\s+)?(?:loads?|loaded|populated|fed|built|derived|sourced|refreshed|filled|comes?|coming)"
    r"(?:\s+(?:by|via|through|using)\s+(?P<via>.+?))?\s+from\s+(?P<src>.+?)(?:\s+(?:by|via|through|using)\s+(?P<via2>.+))?$", re.I)
_TARGET_BY = re.compile(rf"^(?P<t>{_NAME})\s+(?:(?:is|are|was|gets|get)\s+)?(?:also\s+)?(?:loaded|populated|fed|built|refreshed|filled)\s+(?:by|via|through|using)\s+(?P<via>.+)$", re.I)
_SOURCE_FIRST = re.compile(
    rf"^(?P<s>{_NAME}(?:\s*(?:,|and|&)\s*{_NAME})*)\s+(?:(?:is|are)\s+)?(?:also\s+)?(?:feeds?|loads?|populates?|writes?\s+to|goes?\s+(?:in)?to|flows?\s+(?:in)?to|is\s+loaded\s+into|are\s+loaded\s+into|loaded\s+into|lands?\s+in)"
    rf"\s+(?P<t>{_NAME})(?:\s+(?:by|via|through|using)\s+(?P<via>.+))?$", re.I)
_FROM = re.compile(rf"^(?P<t>{_NAME})\s+from\s+(?P<src>.+?)(?:\s+(?:by|via|through|using)\s+(?P<via>.+))?$", re.I)
_HEAD = {"source": "source", "src": "source", "source table": "source", "source_table": "source", "from": "source", "upstream": "source",
         "target": "target", "tgt": "target", "target table": "target", "target_table": "target", "to": "target", "downstream": "target",
         "job": "via", "via": "via", "workflow": "via", "mapping": "via", "session": "via", "process": "via", "job name": "via", "job_name": "via", "tool": "via",
         "rule": "rule", "transformation": "rule", "logic": "rule", "transformation rule": "rule", "business rule": "rule",
         "source column": "source_column", "source_column": "source_column", "src column": "source_column", "source field": "source_column",
         "target column": "target_column", "target_column": "target_column", "tgt column": "target_column", "target field": "target_column"}
MAX_TEXT, MAX_EDGES, MAX_NOTE = 60_000, 600, 4000


# ------------------------------------------------------------------ names

def _clean(name: Any) -> str:
    s = str(name or "").strip().strip("`'\"").strip()
    return re.sub(r"[.;:,]+$", "", s).strip()[:160]


def is_table(name: Any) -> bool:
    return bool(_IDENT.match(_clean(name)))


def key(name: Any) -> str:
    """What two names are compared by: a table by its bare name, upper case (schema prefix and @link ignored); anything else (a file, an API, a system) as written, upper case."""
    s = _clean(name).split("@")[0] if is_table(_clean(name).split("@")[0]) else _clean(name)
    if is_table(s):
        return s.split(".")[-1].upper()
    return re.sub(r"\s+", " ", s).upper()


def display(name: Any) -> str:
    s = _clean(name)
    return s.upper() if is_table(s) else s


def _table_and_column(name: str, column_level: bool) -> Tuple[str, str]:
    """SCHEMA.TABLE.COLUMN -> (SCHEMA.TABLE, COLUMN). TABLE.COLUMN is split only when the row is known to be column-level."""
    s = _clean(name)
    parts = s.split(".")
    if is_table(s) and (len(parts) == 3 or (len(parts) == 2 and column_level)):
        return ".".join(parts[:-1]), parts[-1].upper()
    return s, ""


def _edge(source: str, target: str, origin: str, via: str = "", rule: str = "", columns: Optional[List[Dict[str, str]]] = None, line: str = "", **more: Any) -> Dict[str, Any]:
    e = {"source": display(source), "target": display(target), "source_key": key(source), "target_key": key(target), "via": _clean(via)[:160], "rule": str(rule or "").strip()[:400],
         "columns": columns or [], "origin": origin, "confidence": "stated", "how": "supplied"}
    if line:
        e["line"] = line[:240]
    e.update({k: v for k, v in more.items() if v})
    return e


# ------------------------------------------------------------------ text -> edges

def _split_via(text: str) -> Tuple[str, str, str]:
    """'B via job X: rule' -> ('B', 'job X', 'rule'). A parenthesised tail is the job too: 'B (job X)'."""
    rule = ""
    m = re.search(r"\s+(?:rule|logic|where)\s*[:=]\s*(.+)$", text, re.I) or (re.search(r":\s+(.+)$", text) if "://" not in text else None)
    if m:
        rule, text = m.group(1).strip(), text[:m.start()]
    via = ""
    m = re.search(r"\(([^()]{2,120})\)\s*$", text)
    if m:
        via, text = re.sub(r"^(?:via|by|job|using)\s+", "", m.group(1).strip(), flags=re.I), text[:m.start()]
    m = _VIA.search(text)
    if m and not via:
        via, text = text[m.end():].strip(), text[:m.start()]
    return text.strip(), via, rule


def _names(text: str) -> List[str]:
    return [n for n in (_clean(x) for x in _LIST.split(text)) if n]


def _line_edges(line: str, origin: str) -> List[Dict[str, Any]]:
    raw = line
    line = _BULLET.sub("", line).strip().rstrip(".")
    if not line:
        return []
    if _BACK.search(line) and not _ARROW.search(line):                    # B <- A
        parts = _BACK.split(line)
        line = " -> ".join(reversed([p.strip() for p in parts]))
    if _ARROW.search(line):
        hops = [h for h in _ARROW.split(line)]
        tail, via, rule = _split_via(hops[-1])
        hops[-1] = tail
        hops = [h.strip() for h in hops]
        if len(hops) < 2 or not all(hops):
            return []
        out = []
        for a, b in zip(hops, hops[1:]):
            for s in _names(a):
                for t in _names(b):
                    col_level = len(s.split(".")) >= 2 and len(t.split(".")) >= 2 and len(s.split(".")) == len(t.split(".")) == 3
                    st, sc = _table_and_column(s, col_level)
                    tt, tc = _table_and_column(t, col_level)
                    e = _edge(st, tt, origin, via, rule, [{"source_column": sc, "target_column": tc, "rule": rule}] if sc and tc else None, raw)
                    if is_table(s) and is_table(t) and len(s.split(".")) == 2 and len(t.split(".")) == 2:
                        e["ambiguous"] = f"{s} and {t} could be SCHEMA.TABLE or TABLE.COLUMN; read as SCHEMA.TABLE"
                    out.append(e)
        return out
    m = _TARGET_FIRST.match(line)
    if m:
        via = (m.group("via") or m.group("via2") or "").strip()
        src, via2, rule = _split_via(m.group("src")) if not via else (m.group("src"), "", "")
        return [_edge(s, m.group("t"), origin, via or via2, rule, line=raw) for s in _names(src)]
    m = _SOURCE_FIRST.match(line)
    if m:
        return [_edge(s, m.group("t"), origin, m.group("via") or "", line=raw) for s in _names(m.group("s"))]
    m = _FROM.match(line)
    if m and len(m.group("src").split()) <= 8:
        return [_edge(s, m.group("t"), origin, m.group("via") or "", line=raw) for s in _names(m.group("src"))]
    m = _TARGET_BY.match(line)
    if m:                                                                # "T is loaded by the nightly job X": the job is the upstream thing itself
        via = _clean(m.group("via"))
        return [_edge(via, m.group("t"), origin, via, line=raw, source_is_job=True)]
    return []


def _table_edges(rows: List[List[str]], origin: str) -> Tuple[List[Dict[str, Any]], List[str]]:
    """A small table whose header names a source and a target column (CSV, pasted table, a sheet of edges)."""
    head = [_HEAD.get(re.sub(r"\s+", " ", str(c or "").strip().lower())) for c in rows[0]]
    if "source" not in head or "target" not in head:
        return [], []
    ix = {h: i for i, h in enumerate(head) if h}
    get = lambda r, k: (str(r[ix[k]]).strip() if k in ix and ix[k] < len(r) and r[ix[k]] is not None else "")   # noqa: E731
    out: Dict[tuple, Dict[str, Any]] = {}
    bad: List[str] = []
    for r in rows[1:]:
        if not any(str(c or "").strip() for c in r):
            continue
        s, t = get(r, "source"), get(r, "target")
        if not s or not t:
            bad.append(", ".join(str(c or "") for c in r)[:240])
            continue
        sc, tc = get(r, "source_column"), get(r, "target_column")
        if not (sc or tc):
            s, sc0 = _table_and_column(s, len(s.split(".")) == 3 and len(t.split(".")) == 3)
            t, tc0 = _table_and_column(t, bool(sc0))
            sc, tc = sc0, tc0
        for src in _names(s):
            k = (key(src), key(t), get(r, "via").upper())
            e = out.setdefault(k, _edge(src, t, origin, get(r, "via"), "" if (sc or tc) else get(r, "rule")))
            if sc or tc:
                e["columns"].append({"source_column": sc.upper(), "target_column": tc.upper(), "rule": get(r, "rule")[:300]})
    return list(out.values()), bad


def _split_cells(line: str) -> List[str]:
    if "|" in line:
        return [c.strip() for c in line.strip().strip("|").split("|")]
    if "\t" in line:
        return [c.strip() for c in line.split("\t")]
    try:
        return [c.strip() for c in next(csv.reader(io.StringIO(line)))]
    except (csv.Error, StopIteration):
        return [line]


def parse_text(text: Any, origin: str = YOU, sentences: bool = True) -> Dict[str, Any]:
    """Edges from pasted text. `sentences=False` reads only arrows and tables (used for the running text of a document, where prose is not a statement of lineage)."""
    text = str(text or "")[:MAX_TEXT]
    lines = [ln for ln in re.split(r"\r?\n|;\s+(?=\S)", text) if ln.strip()]
    edges: List[Dict[str, Any]] = []
    unparsed: List[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        cells = _split_cells(ln)
        heads = [_HEAD.get(re.sub(r"\s+", " ", c.lower())) for c in cells]
        if len(cells) >= 2 and "source" in heads and "target" in heads and not _ARROW.search(ln):
            block = [cells]
            i += 1
            while i < len(lines) and len(_split_cells(lines[i].strip())) >= 2 and not _ARROW.search(lines[i]):
                c = _split_cells(lines[i].strip())
                if not all(re.match(r"^:?-{2,}:?$", x) for x in c if x):          # a markdown table's separator row
                    block.append(c)
                i += 1
            got, bad = _table_edges(block, origin)
            edges += got
            unparsed += bad
            continue
        got = _line_edges(ln, origin) if (sentences or _ARROW.search(ln) or _BACK.search(ln)) else []
        if got:
            edges += got
        elif sentences:
            unparsed.append(ln[:240])
        i += 1
    return {"edges": _merge(edges)[:MAX_EDGES], "unparsed": unparsed[:50]}


def _merge(edges: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One edge per (source, target, via, origin); column pairs of repeated rows are collected on it."""
    out: Dict[tuple, Dict[str, Any]] = {}
    for e in edges:
        if not e.get("source_key") or not e.get("target_key") or e["source_key"] == e["target_key"] and not e.get("columns"):
            continue
        k = (e["source_key"], e["target_key"], (e.get("via") or "").upper(), e.get("origin"))
        have = out.get(k)
        if have is None:
            out[k] = {**e, "columns": list(e.get("columns") or [])}
        else:
            for c in e.get("columns") or []:
                if c not in have["columns"]:
                    have["columns"].append(c)
            if e.get("rule") and not have.get("rule"):
                have["rule"] = e["rule"]
    return list(out.values())


def from_rows(rows: List[Dict[str, Any]], origin: str) -> List[Dict[str, Any]]:
    """Mapping rows (source/target schema, table, column, transformation, logic SQL) -> one edge per source table and target table, with the column pairs."""
    edges: List[Dict[str, Any]] = []
    for r in rows or []:
        tt = ".".join(x for x in (r.get("target_schema"), r.get("target_table")) if x)
        if not tt:
            continue
        rule = str(r.get("logic_sql") or r.get("transformation") or "")[:300]
        srcs = [".".join(x for x in (r.get("source_schema"), r.get("source_table")) if x)] if r.get("source_table") else []
        how = ""
        if not srcs and r.get("logic_sql"):                              # no source table in the row: read it from the logic SQL
            try:
                from . import infa_lineage
                srcs, how = infa_lineage.tables_in(str(r["logic_sql"])), "from the row's SQL"
            except Exception:                                          # noqa: BLE001
                srcs = []
        for s in srcs:
            col = [{"source_column": str(r.get("source_column") or ""), "target_column": str(r.get("target_column") or ""), "rule": rule}] if (r.get("target_column") and not how) else []
            edges.append(_edge(s, tt, origin, rule="" if col else rule, columns=col, where=str(r.get("where") or "")[:160]))
    return _merge(edges)


def from_document(actor: str, doc_id: int) -> Dict[str, Any]:
    """Edges from one of the person's own attachments. The document's content is data: it is parsed, never obeyed."""
    from . import req_doc
    from ..copilot import req_extract
    name, data = req_extract.load_attachment(actor, int(doc_id))
    doc = req_doc.extract(name, data)
    origin = f"attached document {name}"
    edges = from_rows(req_doc.mappings(doc), origin)
    unparsed: List[str] = []
    for t in doc.get("tables") or []:
        rows = [r for r in t.get("rows") or [] if any(str(c or "").strip() for c in r)]
        for hi in range(min(4, len(rows))):
            got, bad = _table_edges(rows[hi:], origin)
            if got:
                edges += got
                unparsed += [f"{t.get('where', '')}: {b}" for b in bad]
                break
    text = "\n".join(str(b.get("text") or "") for b in doc.get("text") or [])
    edges += parse_text(text, origin, sentences=False)["edges"]
    edges = _merge(edges)[:MAX_EDGES]
    return {"name": name, "doc_id": int(doc_id), "edges": edges, "unparsed": unparsed[:50],
            "note": None if edges else f"{name}: no source-to-target rows or edges were found in it"}


def normalise(extra: Any, origin: str = YOU) -> Dict[str, Any]:
    """The tools' `extra_edges`: text (parsed), or a list of objects / lines. An object may say origin 'SQL/catalog lineage' for hops the agent traced itself."""
    if extra is None or extra == "" or extra == []:
        return {"edges": [], "unparsed": []}
    if isinstance(extra, str):
        s = extra.strip()
        if s[:1] in "[{":
            try:
                return normalise(json.loads(s), origin)
            except ValueError:
                pass
        return parse_text(extra, origin)
    if isinstance(extra, dict):
        extra = extra.get("edges") if isinstance(extra.get("edges"), list) else [extra]
    edges: List[Dict[str, Any]] = []
    unparsed: List[str] = []
    for it in list(extra)[:MAX_EDGES]:
        if isinstance(it, str):
            r = parse_text(it, origin)
            edges += r["edges"]
            unparsed += r["unparsed"]
            continue
        if not isinstance(it, dict):
            unparsed.append(str(it)[:240])
            continue
        s = it.get("source") or it.get("from") or it.get("source_table")
        t = it.get("target") or it.get("to") or it.get("target_table")
        if not s or not t:
            unparsed.append(json.dumps(it, default=str)[:240])
            continue
        og = str(it.get("origin") or origin)
        og = SQL_ORIGIN if re.search(r"sql|catalog|view|parsed", og, re.I) and og != origin else (og if og.startswith(("attached document", NOTE)) else origin)
        cols = [{"source_column": str(c.get("source_column") or c.get("source") or "").upper(), "target_column": str(c.get("target_column") or c.get("target") or "").upper(),
                 "rule": str(c.get("rule") or "")[:300]} for c in (it.get("columns") or []) if isinstance(c, dict)]
        for src in ([s] if not isinstance(s, list) else s):
            edges.append(_edge(str(src), str(t), og, str(it.get("via") or it.get("job") or it.get("workflow") or it.get("mapping") or ""), str(it.get("rule") or ""), cols))
    return {"edges": _merge(edges), "unparsed": unparsed[:50]}


# ------------------------------------------------------------------ saved lineage notes (the app's own store; never Oracle)

_LOCK = threading.Lock()


def _file(name: str = "lineage_notes.json"):
    from ..platform import store
    d = store.data_dir() / "copilot"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d / name


def _load(name: str = "lineage_notes.json") -> Any:
    try:
        return json.loads(_file(name).read_text())
    except (OSError, ValueError):
        return None


def _save(data: Any, name: str = "lineage_notes.json") -> None:
    f = _file(name)
    tmp = f.with_suffix(f.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, f)


def _check_note(text: str) -> str:
    text = str(text or "").strip()
    if not text:
        raise ValueError("The note is empty.")
    if len(text) > MAX_NOTE:
        raise ValueError(f"A lineage note holds at most {MAX_NOTE} characters; split it.")
    try:
        from ..security import redact
        bad = redact.contains_secret(text, pii=False)
    except Exception:                                                  # noqa: BLE001 - fail closed: a note that cannot be checked is not stored
        bad = True
    if bad:
        raise ValueError("The note looks like it holds a password, token or key. Credentials are never stored in lineage notes; remove it and save again.")
    return text


def _visible(n: Dict[str, Any], actor: str, env: str, connection: Optional[str]) -> bool:
    return n.get("env") == env and (n.get("connection") or "") == (connection or "") and (n.get("scope") == "team" or n.get("owner") == actor)


def _with_edges(n: Dict[str, Any]) -> Dict[str, Any]:
    p = parse_text(n.get("text") or "", NOTE)
    return {**n, "edges": len(p["edges"]), "unparsed": p["unparsed"]}


def notes_list(actor: str, env: str, connection: Optional[str]) -> List[Dict[str, Any]]:
    """My notes and the team's for this environment and connection, newest first, each with who / when / source and how many edges it gives."""
    return [{**_with_edges(n), "mine": n.get("owner") == actor} for n in sorted(_load() or [], key=lambda n: -float(n.get("updated_at") or 0)) if _visible(n, actor, env, connection)]


def notes_add(actor: str, env: str, connection: Optional[str], text: str, scope: str = "me", source: str = "typed") -> Dict[str, Any]:
    text = _check_note(text)
    scope = "team" if str(scope).lower() == "team" else "me"
    with _LOCK:
        data = _load() or []
        if sum(1 for n in data if _visible(n, actor, env, connection)) >= 200:
            raise ValueError("There are already 200 lineage notes for this connection; remove some first.")
        from ..platform import store
        now = time.time()
        n = {"id": "LN-" + store.new_id("x")[2:], "text": text, "scope": scope, "owner": actor, "env": env, "connection": connection or "", "source": str(source or "typed")[:80],
             "created_at": now, "updated_at": now, "updated_by": actor}
        data.append(n)
        _save(data)
    return _with_edges(n)


def notes_update(actor: str, env: str, connection: Optional[str], note_id: str, text: Optional[str] = None, scope: Optional[str] = None, admin: bool = False) -> Dict[str, Any]:
    with _LOCK:
        data = _load() or []
        for n in data:
            if n.get("id") == note_id and _visible(n, actor, env, connection):
                if n.get("owner") != actor and not admin:
                    raise PermissionError("Only the person who wrote a note (or an administrator) can change it.")
                if text is not None:
                    n["text"] = _check_note(text)
                if scope is not None:
                    n["scope"] = "team" if str(scope).lower() == "team" else "me"
                n.update(updated_at=time.time(), updated_by=actor)
                _save(data)
                return _with_edges(n)
    raise LookupError("No such lineage note.")


def notes_remove(actor: str, env: str, connection: Optional[str], note_id: str, admin: bool = False) -> bool:
    with _LOCK:
        data = _load() or []
        for n in data:
            if n.get("id") == note_id and _visible(n, actor, env, connection):
                if n.get("owner") != actor and not admin:
                    raise PermissionError("Only the person who wrote a note (or an administrator) can remove it.")
                data.remove(n)
                _save(data)
                return True
    raise LookupError("No such lineage note.")


def notes_edges(actor: str, env: str, connection: Optional[str]) -> Dict[str, Any]:
    edges: List[Dict[str, Any]] = []
    unparsed: List[str] = []
    for n in _load() or []:
        if not _visible(n, actor, env, connection):
            continue
        p = parse_text(n.get("text") or "", NOTE)
        who = "you" if n.get("owner") == actor else str(n.get("owner") or "")
        for e in p["edges"]:
            e.update(note_id=n.get("id"), note_by=who, note_scope=n.get("scope"))
        edges += p["edges"]
        unparsed += [f"{n.get('id')}: {u}" for u in p["unparsed"]]
    return {"edges": edges, "unparsed": unparsed[:50]}


# the documents attached in the person's current conversation (written by the web process when a question arrives, read by the tool server)
def remember_attachments(actor: str, env: str, connection: Optional[str], conversation_id: Any, docs: List[Dict[str, Any]]) -> None:
    try:
        with _LOCK:
            data = _load("lineage_attachments.json") or {}
            k = f"{actor}|{conversation_id}"
            have = data.setdefault("docs", {}).setdefault(k, [])
            for d in docs or []:
                rec = [int(d["doc_id"]), str(d.get("name") or "")[:200]]
                if rec not in have:
                    have.append(rec)
            data["docs"][k] = have[-20:]
            data.setdefault("current", {})[f"{actor}|{env}|{connection or ''}"] = k
            if len(data["docs"]) > 400:
                keep = set(data["current"].values())
                data["docs"] = {a: b for a, b in list(data["docs"].items())[-200:] if b or a in keep}
            _save(data, "lineage_attachments.json")
    except Exception:                                                  # noqa: BLE001 - attachments stay usable by doc_id
        pass


def current_attachments(actor: str, env: str, connection: Optional[str]) -> List[Tuple[int, str]]:
    data = _load("lineage_attachments.json") or {}
    k = (data.get("current") or {}).get(f"{actor}|{env}|{connection or ''}")
    return [(int(a), str(b)) for a, b in (data.get("docs") or {}).get(k, [])] if k else []


def gather(actor: str, env: str, connection: Optional[str], extra: Any = None, doc_ids: Optional[List[int]] = None, use_saved: bool = True, use_attachments: bool = True) -> Dict[str, Any]:
    """Everything the person supplied for this question: `extra_edges`, the conversation's attachments (or the given doc_ids) and the saved notes."""
    out = normalise(extra)
    edges, unparsed = list(out["edges"]), list(out["unparsed"])
    sources: List[Dict[str, Any]] = [{"origin": YOU, "edges": len(edges)}] if edges or unparsed else []
    ids = [int(x) for x in (doc_ids or [])] or ([d for d, _ in current_attachments(actor, env, connection)] if use_attachments else [])
    for d in ids[:10]:
        try:
            r = from_document(actor, d)
            edges += r["edges"]
            unparsed += r["unparsed"]
            sources.append({"origin": f"attached document {r['name']}", "doc_id": d, "edges": len(r["edges"]), **({"note": r["note"]} if r.get("note") else {})})
        except Exception as exc:                                       # noqa: BLE001 - one unreadable attachment does not lose the others
            sources.append({"origin": "attached document", "doc_id": d, "edges": 0, "note": f"could not be read ({str(exc)[:120]})"})
    if use_saved:
        n = notes_edges(actor, env, connection)
        edges += n["edges"]
        unparsed += n["unparsed"]
        if n["edges"] or n["unparsed"]:
            sources.append({"origin": NOTE, "edges": len(n["edges"])})
    return {"edges": edges, "unparsed": unparsed[:60], "sources": sources}


# ------------------------------------------------------------------ supplied versus repository

def compare(edges: List[Dict[str, Any]], supplied: List[Dict[str, Any]], examined: Dict[str, set]) -> Dict[str, Any]:
    """Where the supplied information and the repository disagree. Neither is preferred: both edges stay in the graph and the difference is listed."""
    repo = [e for e in edges if e.get("origin") == REPO]
    sup = [e for e in edges if e.get("origin") != REPO]
    pairs = {(key(e["source"]), key(e["target"])) for e in repo}
    into: Dict[str, List[Dict[str, Any]]] = {}
    for e in repo:
        into.setdefault(key(e["target"]), []).append(e)
    out: List[Dict[str, Any]] = []
    confirmed = 0
    seen = set()
    for e in sup:
        s, t = key(e["source"]), key(e["target"])
        if (s, t, e.get("origin")) in seen or e.get("origin") == SQL_ORIGIN:
            continue
        seen.add((s, t, e.get("origin")))
        if (s, t) in pairs:
            confirmed += 1
            continue
        if not (is_table(e["source"]) and is_table(e["target"])) or e.get("source_is_job"):
            continue                                                    # a file, an API, another tool: a hop outside Informatica, not a disagreement
        if t in examined.get("upstream", set()) or s in examined.get("downstream", set()):
            loaders = sorted({m["mapping"] for m in into.get(t, [])})
            if loaders:
                out.append({"kind": "supplied_not_in_repository", "severity": "disagreement", "source": e["source"], "target": e["target"], "origin": e["origin"],
                            "detail": f"{e['origin']} says {e['target']} is loaded from {e['source']}" + (f" (via {e['via']})" if e.get("via") else "") +
                                      f", but the mappings that load {e['target']} in the repository ({', '.join(loaders[:5])}) do not read {e['source']}."})
            else:
                out.append({"kind": "supplied_no_mapping", "severity": "only supplied", "source": e["source"], "target": e["target"], "origin": e["origin"],
                            "detail": f"{e['origin']} says {e['target']} is loaded from {e['source']}" + (f" (via {e['via']})" if e.get("via") else "") +
                                      f"; no Informatica mapping in the repository does that. It may be loaded outside Informatica, or under another name."})
    listed: Dict[str, Dict[str, set]] = {}
    for e in supplied:                                                   # what a document or a note lists as the sources of a target
        if e.get("origin") != SQL_ORIGIN:
            listed.setdefault(e["target_key"], {}).setdefault(e["origin"], set()).add(e["source_key"])
    seen = set()
    for e in repo:
        s, t = key(e["source"]), key(e["target"])
        for origin, srcs in listed.get(t, {}).items():
            if s not in srcs and (s, t, origin, e.get("mapping")) not in seen:
                seen.add((s, t, origin, e.get("mapping")))
                out.append({"kind": "repository_not_in_supplied", "severity": "disagreement", "source": e["source"], "target": e["target"], "origin": origin,
                            "detail": f"Mapping {e.get('mapping')} ({e.get('folder')}) loads {e['target']} from {e['source']} ({e.get('how')}), which {origin} does not list among the sources of {e['target']}."})
    cols = [e for e in sup if e.get("columns")]
    res: Dict[str, Any] = {"discrepancies": out[:60], "supplied_confirmed_by_repository": confirmed,
                           "origins": sorted({e.get("origin") for e in edges if e.get("origin")}, key=lambda o: (o != REPO, o))}
    if cols:
        res["field_level"] = {"from": sorted({e["origin"] for e in cols}), "edges": len(cols),
                              "note": "Field-level (column to column) lineage here comes only from the supplied information; the Informatica repository tables read by this tool do not hold it."}
    return res


# ------------------------------------------------------------------ one diagram

_STYLE = {REPO: ("-->", "Informatica repository"), SQL_ORIGIN: ("==>", "SQL or catalog lineage")}
_SUPPLIED_STYLE = ("-.->", "supplied by you, a document or a saved note")


def _label(s: Any, n: int = 46) -> str:
    return re.sub(r"[\"\[\]{}|<>`]", " ", str(s or "")).strip()[:n]


def mermaid(nodes: List[Dict[str, Any]], edges: List[Dict[str, Any]], roots: Iterable[str] = (), max_edges: int = 70) -> str:
    """A Mermaid flowchart of the whole graph. Solid line: Informatica repository. Thick line: SQL or catalog lineage. Dotted line: supplied. With a legend."""
    ids: Dict[str, str] = {}
    lines = ["flowchart LR"]
    roots = {key(r) for r in roots}

    def nid(name: str) -> str:
        k = key(name)
        if k not in ids:
            ids[k] = f"n{len(ids) + 1}"
            ext = not is_table(name)
            lines.append(f"  {ids[k]}" + (f"([\"{_label(display(name))}\"])" if ext else f"[\"{_label(display(name))}\"]") + (":::root" if k in roots else (":::ext" if ext else "")))
        return ids[k]
    for n in nodes:
        if key(n["name"]) in roots:
            nid(n["name"])
    grouped: Dict[tuple, List[str]] = {}
    for e in edges:
        o = e.get("origin") if e.get("origin") in _STYLE else "supplied"
        lab = e.get("mapping") or e.get("via") or ""
        lst = grouped.setdefault((key(e["source"]), key(e["target"]), o, e["source"], e["target"]), [])
        if lab and lab not in lst:
            lst.append(lab)
    used = set()
    for i, ((_, _, o, s, t), labs) in enumerate(grouped.items()):
        if i >= max_edges:
            lines.append(f"  more[\"{len(grouped) - max_edges} more edges are in the table\"]")
            break
        arrow = _STYLE[o][0] if o in _STYLE else _SUPPLIED_STYLE[0]
        used.add(o)
        text = _label(labs[0] + (f" +{len(labs) - 1}" if len(labs) > 1 else ""), 40) if labs else ""
        lines.append(f"  {nid(s)} {arrow}" + (f"|\"{text}\"|" if text else "") + f" {nid(t)}")
    lines.append("  subgraph legend[\"Legend: where each link came from\"]")
    for j, (o, (arrow, text)) in enumerate([*_STYLE.items(), ("supplied", _SUPPLIED_STYLE)]):
        if o in used or o == REPO:
            lines.append(f"    lg{j}a[\" \"] {arrow}|\"{text}\"| lg{j}b[\" \"]")
    lines.append("  end")
    lines.append("  classDef root fill:#DDF3EE,stroke:#0F766E,color:#0B3B36,stroke-width:2px")
    lines.append("  classDef ext fill:#FFF4E0,stroke:#B45309,color:#5A2E05,stroke-dasharray:4 3")
    return "\n".join(lines)
