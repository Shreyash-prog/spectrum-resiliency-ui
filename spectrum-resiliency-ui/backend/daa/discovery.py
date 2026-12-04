"""
Discovery engine (v7): how the agent finds its way around a database it has never seen, in one or two tool calls
instead of ten.

Everything here works on the catalog (catalog.py: the data dictionary, read once per target per day) and on what
the knowledge engine learned from earlier successful queries (knowledge.py). The only statements that reach Oracle
are the guarded SELECTs behind table_freshness() and find_values() -- through tools.run_query, so the SQL guard,
the row cap and the timeout apply exactly as for the agent's own queries.

What it does:
  * a lexicon: identifiers are split (snake_case, camelCase, digits), abbreviations expanded (a seed list of warehouse
    conventions PLUS abbreviations mined automatically from the dictionary's own column comments -- ACCT_NBR with
    the comment "Account number" teaches ACCT=account, NBR=number), plurals folded, synonyms applied;
  * ranked search: BM25-style scoring over table name / comment / column names / column comments with inverse
    document frequency, fuzzy (trigram) credit for near-misses, a boost for tables the knowledge engine has seen used
    for the same terms, a boost for big fact tables when the question asks for counts or amounts;
  * column roles: time axis, load date, measure, key, dimension, flag, free text, partition key -- from types,
    names and the optimizer's distinct/null counts;
  * a join graph: declared foreign keys plus inferred joins (a column that is another table's primary/unique key,
    FACT.X_KEY -> DIM_X.X_KEY naming) with a confidence; shortest join path between any two tables with ON clauses;
  * discover(question): the whole pipeline -- terms -> ranked tables -> roles, keys, partitioning, indexed columns,
    freshness -> join paths among the candidates -> proven joins / date axes / filters from knowledge -> SQL skeleton.
"""
from __future__ import annotations

import logging
import math
import re
import time
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

from . import catalog
from .config import TargetConfig

log = logging.getLogger("daa.discovery")

# --------------------------------------------------------------------------- #
# Lexicon
# --------------------------------------------------------------------------- #

# warehouse naming conventions (seed; the catalog's own comments extend it, see mine_abbreviations)
ABBREV: Dict[str, str] = {
    "acct": "account", "acc": "account", "actv": "activation", "act": "activation", "addr": "address", "adj": "adjustment",
    "amt": "amount", "avg": "average", "bal": "balance", "btch": "batch", "cat": "category", "catg": "category", "cd": "code",
    "chnl": "channel", "chan": "channel", "cnt": "count", "cntry": "country", "ctry": "country", "crt": "create", "cust": "customer",
    "cty": "city", "cur": "current", "curr": "current", "dept": "department", "desc": "description", "descr": "description",
    "dim": "dimension", "dsc": "discount", "dt": "date", "dtm": "datetime", "eff": "effective", "emp": "employee", "end": "end",
    "eqp": "equipment", "exp": "expiry", "fct": "fact", "flg": "flag", "freq": "frequency", "grp": "group", "hist": "history",
    "id": "identifier", "ind": "indicator", "inv": "invoice", "key": "key", "lvl": "level", "loc": "location", "mgr": "manager",
    "mkt": "market", "mo": "month", "mth": "month", "mtd": "month to date", "nbr": "number", "no": "number", "num": "number",
    "ord": "order", "org": "organization", "orig": "original", "pct": "percent", "ph": "phone", "prod": "product", "prev": "previous",
    "pri": "primary", "prm": "promotion", "promo": "promotion", "qty": "quantity", "qtr": "quarter", "rec": "record", "ref": "reference",
    "reg": "region", "rgn": "region", "rev": "revenue", "rsn": "reason", "sk": "surrogate key", "src": "source", "srvc": "service",
    "svc": "service", "st": "status", "stat": "status", "stg": "staging", "strt": "start", "sub": "subscriber", "subscr": "subscriber",
    "sum": "total", "tgt": "target", "tot": "total", "trans": "transaction", "txn": "transaction", "ts": "timestamp", "typ": "type",
    "upd": "update", "usr": "user", "val": "value", "vol": "volume", "wk": "week", "yr": "year", "ytd": "year to date", "zip": "zip code",
    "ins": "install", "instl": "install", "disc": "disconnect", "discon": "disconnect", "tech": "technician", "wo": "work order",
    "acq": "acquisition", "chg": "charge", "cr": "credit", "dr": "debit", "pmt": "payment", "pymt": "payment", "bill": "billing",
    "eqpt": "equipment", "sls": "sales", "perf": "performance", "mstr": "master", "xref": "cross reference", "tmp": "temporary",
}
SYNONYMS: Dict[str, List[str]] = {
    "customer": ["subscriber", "account", "client", "consumer"], "revenue": ["amount", "sales", "billing", "charge"],
    "date": ["day", "time", "timestamp", "period"], "count": ["number", "volume", "total"], "activation": ["activate", "install", "connect"],
    "region": ["area", "market", "territory", "zone", "division"], "channel": ["source", "medium"], "product": ["offer", "sku", "service", "plan"],
    "status": ["state", "flag", "indicator"], "order": ["request", "work order"], "transaction": ["event", "activity"],
    "employee": ["technician", "rep", "agent", "user"], "load": ["etl", "batch", "insert"], "disconnect": ["churn", "cancel", "deactivation"],
    "exception": ["error", "reject", "failure", "issue"], "partition": ["load date", "day"],
}
_STOP = {"the", "a", "an", "of", "for", "by", "and", "or", "in", "on", "to", "with", "from", "table", "tables", "column", "columns",
         "data", "which", "what", "where", "how", "many", "per", "each", "all", "show", "me", "give", "list", "find", "get", "is", "are",
         "that", "this", "these", "those", "as", "at", "it", "be", "do", "does", "last", "first", "top", "chart", "bar", "line", "pie",
         "report", "dashboard", "file", "excel", "pdf", "query", "sql", "please", "want", "need", "about", "into", "than", "then", "vs"}
_MEASURE_WORDS = {"count", "number", "total", "sum", "amount", "revenue", "volume", "average", "how many", "rows"}
_TIME_NAMES = ("_dt", "_date", "_ts", "_time", "_tms", "_datetime", "_timestamp", "_day", "_month", "_week", "_year", "_period")
_LOAD_NAMES = ("load_dt", "load_date", "etl_load", "insert_dt", "insert_date", "create_dt", "created_dt", "dw_load", "ins_dt",
               "upd_dt", "update_dt", "snapshot_dt", "as_of", "asof", "batch_dt", "run_dt", "process_dt", "extract_dt", "etl_dt", "row_insert")
_FLAG_NAMES = ("_flg", "_flag", "_ind", "_indicator", "is_", "has_", "_yn")
_KEY_NAMES = ("_key", "_id", "_sk", "_nbr", "_num", "_no", "_code", "_cd")


def split_identifier(name: str) -> List[str]:
    s = re.sub(r"([a-z])([A-Z])", r"\1_\2", str(name or ""))
    s = re.sub(r"([A-Za-z])(\d)", r"\1_\2", s)
    return [p for p in re.split(r"[^A-Za-z0-9]+", s.lower()) if p]


def _singular(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("ses"):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss") and not w.endswith("us"):
        return w[:-1]
    return w


def expand(token: str, lexicon: Optional[Dict[str, str]] = None) -> List[str]:
    """One identifier token -> the words it stands for (itself, its expansion, its singular)."""
    t = token.lower()
    out = [t]
    exp_ = (lexicon or {}).get(t) or ABBREV.get(t)
    if exp_:
        out.extend(exp_.split())
    out.append(_singular(t))
    return list(dict.fromkeys(w for w in out if w and w not in _STOP))


def tokens(text: str, lexicon: Optional[Dict[str, str]] = None) -> List[str]:
    """Tokens of free text or identifiers, expanded and singularised, stop words dropped."""
    out: List[str] = []
    for raw in split_identifier(text):
        if raw in _STOP or (len(raw) < 2 and not raw.isdigit()):
            continue
        out.extend(expand(raw, lexicon))
    return list(dict.fromkeys(out))


def query_terms(question: str, lexicon: Optional[Dict[str, str]] = None) -> Dict[str, float]:
    """Weighted search terms from a question: the words, their expansions, their synonyms (at half weight)."""
    terms: Dict[str, float] = {}
    for w in tokens(question, lexicon):
        terms[w] = max(terms.get(w, 0), 1.0)
        for syn in SYNONYMS.get(w, []):
            for s2 in syn.split():
                terms[s2] = max(terms.get(s2, 0), 0.5)
    # bigrams such as "work order", "load date" appear as single concepts in comments
    ws = [w for w in re.findall(r"[a-z]+", (question or "").lower()) if w not in _STOP]
    for a, b in zip(ws, ws[1:]):
        terms[f"{a} {b}"] = 0.8
    return terms


def mine_abbreviations(cat: Dict[str, Any], min_count: int = 3) -> Dict[str, str]:
    """Learn abbreviations from the dictionary's own comments: a name token that is a subsequence of a comment word
    (ACCT -> "account", NBR -> "number") seen consistently at least min_count times becomes an expansion."""
    votes: Dict[str, Counter] = defaultdict(Counter)
    for t in cat.get("tables", []):
        for c in t.get("columns", []):
            comment = (c.get("comment") or "").lower()
            if not comment:
                continue
            words = [w for w in re.findall(r"[a-z]{4,}", comment) if w not in _STOP]
            for tok in split_identifier(c["name"]):
                if len(tok) < 2 or len(tok) > 5 or tok.isdigit() or tok in words:
                    continue
                for w in words:
                    if w.startswith(tok[0]) and len(w) > len(tok) and _is_subsequence(tok, w):
                        votes[tok][w] += 1
                        break
    out: Dict[str, str] = {}
    for tok, cnt in votes.items():
        word, n = cnt.most_common(1)[0]
        if n >= min_count and n / sum(cnt.values()) >= 0.6:
            out[tok] = word
    return out


def _is_subsequence(small: str, big: str) -> bool:
    it = iter(big)
    return all(ch in it for ch in small)


def _trigrams(s: str) -> Set[str]:
    s = f"  {s} "
    return {s[i:i + 3] for i in range(len(s) - 2)}


def similarity(a: str, b: str) -> float:
    ta, tb = _trigrams(a.lower()), _trigrams(b.lower())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


# --------------------------------------------------------------------------- #
# Column roles
# --------------------------------------------------------------------------- #

def column_role(col: Dict[str, Any], table: Dict[str, Any]) -> str:
    """time | load_date | partition_key | key | measure | flag | dimension | text | other."""
    name = col["name"].lower()
    typ = (col.get("type") or "").upper()
    pk = set(table.get("pk") or [])
    fk = {f["column"] for f in table.get("fks") or []}
    part = set((table.get("partition") or {}).get("columns") or [])
    if col["name"] in part:
        return "partition_key"
    if any(k in name for k in _LOAD_NAMES):
        return "load_date"
    if typ.startswith(("DATE", "TIMESTAMP")) or name.endswith(_TIME_NAMES):
        return "time"
    if col["name"] in pk or col["name"] in fk or name.endswith(("_key", "_sk", "_id")) or name == "id":
        return "key"
    distinct = col.get("distinct")
    rows = table.get("rows") or 0
    if typ.startswith(("NUMBER", "FLOAT", "BINARY")) :
        if name.endswith(_KEY_NAMES) and not name.endswith(("_amt", "_cnt")):
            return "key" if (distinct is None or rows == 0 or distinct > max(50, rows * 0.2)) else "dimension"
        if re.search(r"(amt|amount|qty|quantity|cnt|count|total|sum|revenue|price|cost|charge|balance|rate|pct|percent|score|value|units?|hours?|minutes?|days)$", name):
            return "measure"
        if "(" in typ and "," in typ and not typ.endswith(",0)"):
            return "measure"
        if distinct is not None and rows and distinct <= 200:
            return "dimension"
        return "measure"
    if typ.startswith(("VARCHAR", "CHAR", "NVARCHAR", "NCHAR")):
        if name.endswith(_FLAG_NAMES) or name.startswith(("is_", "has_")) or typ in ("CHAR(1)", "VARCHAR2(1)"):
            return "flag"
        if distinct is not None and distinct <= 500:
            return "dimension"
        if name.endswith(("_desc", "_description", "_name", "_txt", "_text", "comment", "comments", "note", "notes")):
            return "text" if (distinct is None or distinct > 2000) else "dimension"
        if name.endswith(_KEY_NAMES):
            return "key"
        return "text" if distinct is None or distinct > 2000 else "dimension"
    if typ.startswith(("CLOB", "BLOB", "LONG")):
        return "text"
    return "other"


def roles_of(table: Dict[str, Any]) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = defaultdict(list)
    for c in table.get("columns") or []:
        out[column_role(c, table)].append(c["name"])
    return dict(out)


# --------------------------------------------------------------------------- #
# Index and ranked search
# --------------------------------------------------------------------------- #

_FIELD_WEIGHT = {"name": 6.0, "comment": 3.0, "col": 2.0, "colcomment": 1.0}


class _Index:
    def __init__(self, cat: Dict[str, Any]):
        self.lexicon = cat.get("lexicon") or {}
        self.docs: List[Dict[str, Any]] = []
        df: Counter = Counter()
        for t in cat.get("tables", []):
            fields = {"name": Counter(tokens(t["table"], self.lexicon)),
                      "comment": Counter(tokens(t.get("comment") or "", self.lexicon)),
                      "col": Counter(), "colcomment": Counter()}
            col_terms: Dict[str, Set[str]] = {}
            for c in t.get("columns") or []:
                ct = tokens(c["name"], self.lexicon)
                fields["col"].update(ct)
                cc = tokens(c.get("comment") or "", self.lexicon)
                fields["colcomment"].update(cc)
                col_terms[c["name"]] = set(ct) | set(cc)
            name_phrase = " ".join(tokens(t["table"], self.lexicon))
            comment_l = (t.get("comment") or "").lower()
            allterms = set().union(*[set(f) for f in fields.values()])
            for term in allterms:
                df[term] += 1
            self.docs.append({"t": t, "fields": fields, "col_terms": col_terms, "name_phrase": name_phrase, "comment": comment_l})
        self.n = max(1, len(self.docs))
        self.idf = {term: math.log(1 + (self.n - d + 0.5) / (d + 0.5)) for term, d in df.items()}
        self.name_tokens = {d["t"]["table"]: tokens(d["t"]["table"], self.lexicon) for d in self.docs}

    def score(self, terms: Dict[str, float], boosts: Dict[str, float], wants_measure: bool) -> List[Tuple[float, Dict[str, Any], List[Dict[str, Any]], List[str]]]:
        hits = []
        for d in self.docs:
            t = d["t"]
            score = 0.0
            why: List[str] = []
            matched_cols: Dict[str, float] = {}
            for term, w in terms.items():
                idf = self.idf.get(term, math.log(1 + self.n))
                if " " in term:                                            # bigram: comments only
                    if term in d["comment"]:
                        score += w * 3.0 * idf; why.append(f'"{term}" in comment')
                    continue
                for field, weight in _FIELD_WEIGHT.items():
                    tf = d["fields"][field].get(term, 0)
                    if tf:
                        score += w * weight * idf * (1 + math.log(tf))
                        if field == "name":
                            why.append(f"{term} in table name")
                        elif field == "comment":
                            why.append(f"{term} in table comment")
                if not d["fields"]["name"].get(term):                      # fuzzy credit on the table name tokens
                    best = max((similarity(term, nt) for nt in self.name_tokens[t["table"]]), default=0.0)
                    if best >= 0.5:
                        score += w * 2.0 * idf * best
                        why.append(f"{term} ~ table name")
                for cname, cterms in d["col_terms"].items():
                    if term in cterms:
                        matched_cols[cname] = matched_cols.get(cname, 0) + w * idf
            if not score:
                continue
            full = f"{t['schema']}.{t['table']}"
            if full in boosts:
                score *= 1.0 + min(3.0, boosts[full]); why.insert(0, "used before for these terms")
            if wants_measure and (t.get("rows") or 0) > 1_000_000 and t["table"].upper().startswith(("FACT", "F_", "AGG", "SUM")):
                score *= 1.15
            if t.get("kind") == "VIEW":
                score *= 0.9
            cols = sorted(matched_cols.items(), key=lambda kv: -kv[1])[:10]
            hits.append((score, t, [{"name": n, "score": round(s, 2)} for n, s in cols], list(dict.fromkeys(why))[:4]))
        hits.sort(key=lambda h: (-h[0], -(h[1].get("rows") or 0)))
        return hits


_index_cache: Dict[str, Tuple[float, _Index]] = {}


def index_for(target: TargetConfig, cat: Dict[str, Any]) -> _Index:
    key = target.code
    built_at = float(cat.get("built_at") or 0)
    hit = _index_cache.get(key)
    if hit and hit[0] == built_at:
        return hit[1]
    idx = _Index(cat)
    _index_cache[key] = (built_at, idx)
    return idx


AVOID_FACTOR = 0.4   # v7.1: a table the person corrected keeps this share of its score


def search_variant(target: TargetConfig, text: str, variant: str, limit: int = 5) -> Dict[str, Any]:
    """v7.2 shadow engine: the same ranking with one ingredient switched off, for agreement comparison in the trace.
    no_knowledge: no knowledge boosts, no trust weights; no_lexicon: identifiers split but not expanded."""
    if variant == "no_knowledge":
        return search(target, text, limit=limit, boosts={})
    if variant == "no_lexicon":
        cat = catalog.get(target)
        if cat is None:
            return {"error": "no catalog"}
        idx = index_for(target, cat)
        terms = {t: 1.0 for t in tokens(text, {}) if t}
        hits = idx.score(terms, {}, False)
        return {"query": text, "matches": [{"table": f"{t['schema']}.{t['table']}", "score": round(sc, 1)} for sc, t, _c, _w in hits[:limit]], "count": min(limit, len(hits))}
    return {"error": f"unknown variant {variant}"}


def search(target: TargetConfig, text: str, limit: int = 10, boosts: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
    cat = catalog.get(target)
    if cat is None:
        return {"error": "The catalog for this database is being built for the first time (a minute or two); try again shortly."}
    idx = index_for(target, cat)
    terms = query_terms(text, idx.lexicon)
    if not terms:
        return {"error": "Give a few words to search for (table, column or business terms)"}
    wants_measure = any(w in (text or "").lower() for w in _MEASURE_WORDS)
    hits = idx.score(terms, boosts or {}, wants_measure)
    from . import knowledge
    avoided = knowledge.avoid_list(target)
    if avoided:                                                            # negative memory: corrected tables rank down, with the reason
        penalised = []
        for score, t, cols, why in hits:
            full = f"{t['schema']}.{t['table']}".upper()
            if full in avoided:
                score *= AVOID_FACTOR
                why = [f"corrected before: {avoided[full]['reason']}"] + list(why)
            penalised.append((score, t, cols, why[:4]))
        penalised.sort(key=lambda h: (-h[0], -(h[1].get("rows") or 0)))
        hits = penalised
    out = []
    for score, t, cols, why in hits[:limit]:
        colmap = {c["name"]: c for c in t.get("columns") or []}
        out.append({"table": f"{t['schema']}.{t['table']}", "kind": t.get("kind"), "rows": t.get("rows"), "comment": t.get("comment"),
                    "score": round(score, 1), "why": why,
                    "matched_columns": [{"name": c["name"], "type": colmap.get(c["name"], {}).get("type"), "comment": colmap.get(c["name"], {}).get("comment"),
                                         "role": column_role(colmap[c["name"]], t) if c["name"] in colmap else None} for c in cols],
                    "column_count": len(t.get("columns") or []), "pk": t.get("pk"), "partition": t.get("partition"),
                    "last_analyzed": t.get("last_analyzed")})
    return {"query": text, "terms": sorted(terms, key=lambda k: -terms[k])[:12], "matches": out, "count": len(out),
            "catalog_tables": cat.get("table_count"), "catalog_age_min": int((time.time() - cat.get("built_at", 0)) / 60)}


# --------------------------------------------------------------------------- #
# Join graph
# --------------------------------------------------------------------------- #

def _by_name(cat: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {f"{t['schema']}.{t['table']}".upper(): t for t in cat.get("tables", [])}


def join_graph(cat: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """Adjacency: table -> [{to, on: [(col_here, col_there)], kind: fk|inferred, confidence}]. Cached on the catalog."""
    if "_graph" in cat:
        return cat["_graph"]
    by = _by_name(cat)
    adj: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    def add(a: str, b: str, pairs: List[Tuple[str, str]], kind: str, conf: float) -> None:
        for frm, to, pr in ((a, b, pairs), (b, a, [(y, x) for x, y in pairs])):
            if any(e["to"] == to and e["on"] == pr for e in adj[frm]):
                continue
            adj[frm].append({"to": to, "on": pr, "kind": kind, "confidence": conf})

    # declared foreign keys (the referenced column is the target's primary key)
    for full, t in by.items():
        for fk in t.get("fks") or []:
            ref = fk["ref"].upper()
            rt = by.get(ref)
            if rt is None:
                continue
            ref_col = (rt.get("pk") or [fk["column"]])[0]
            add(full, ref, [(fk["column"], ref_col)], "fk", 1.0)
    # inferred: a single-column primary/unique key of table B that appears by the same name in table A
    key_owners: Dict[str, List[str]] = defaultdict(list)
    for full, t in by.items():
        keys = [k for k in [t.get("pk") or []] + list(t.get("unique") or []) if len(k) == 1]
        for k in keys:
            key_owners[k[0].upper()].append(full)
    for full, t in by.items():
        colnames = {c["name"].upper() for c in t.get("columns") or []}
        for col in colnames:
            if not col.endswith(("_KEY", "_ID", "_SK", "_CD", "_CODE", "_NBR", "_NUM")):
                continue
            for owner in key_owners.get(col, []):
                if owner != full and (by[owner].get("pk") or [""])[0].upper() == col:
                    add(full, owner, [(col, col)], "inferred", 0.8)
    # naming: FACT.X_KEY -> any table named *X* (DIM_X, X_DIM, X) whose key is X_KEY, when not already linked
    for full, t in by.items():
        for c in t.get("columns") or []:
            cu = c["name"].upper()
            if not cu.endswith(("_KEY", "_SK")):
                continue
            stem = cu.rsplit("_", 1)[0]
            for cand, ct in by.items():
                if cand == full or stem not in cand.split(".", 1)[1]:
                    continue
                ccols = {x["name"].upper() for x in ct.get("columns") or []}
                if cu in ccols and not any(e["to"] == cand for e in adj[full]):
                    add(full, cand, [(cu, cu)], "inferred", 0.6)
    cat["_graph"] = dict(adj)
    return cat["_graph"]


def join_path(target: TargetConfig, a: str, b: str, max_hops: int = 3) -> Dict[str, Any]:
    cat = catalog.get(target)
    if cat is None:
        return {"error": "Catalog not built yet"}
    by = _by_name(cat)
    ka, kb = _full(target, a), _full(target, b)
    if ka not in by or kb not in by:
        return {"error": f"Unknown table: {a if ka not in by else b}", "hint": "use search_schema for exact names"}
    g = join_graph(cat)
    # BFS, preferring declared keys
    from collections import deque
    prev: Dict[str, Tuple[str, Dict[str, Any]]] = {}
    seen = {ka}
    dq = deque([(ka, 0)])
    found = False
    while dq:
        cur, d = dq.popleft()
        if cur == kb:
            found = True; break
        if d >= max_hops:
            continue
        for e in sorted(g.get(cur, []), key=lambda e: -e["confidence"]):
            if e["to"] in seen:
                continue
            seen.add(e["to"]); prev[e["to"]] = (cur, e); dq.append((e["to"], d + 1))
    if not found:
        return {"from": ka, "to": kb, "path": None, "note": f"no join path within {max_hops} hops (declared or inferred keys); "
                                                            "look for a shared column name with describe_table"}
    steps = []
    cur = kb
    while cur != ka:
        p, e = prev[cur]
        steps.append({"from": p, "to": cur, "on": " AND ".join(f"{_alias(p)}.{x} = {_alias(cur)}.{y}" for x, y in e["on"]), "kind": e["kind"], "confidence": e["confidence"]})
        cur = p
    steps.reverse()
    sql = f"FROM {ka} {_alias(ka)}\n" + "\n".join(f"JOIN {s['to']} {_alias(s['to'])} ON {s['on']}" for s in steps)
    return {"from": ka, "to": kb, "hops": len(steps), "path": steps, "sql": sql,
            "confidence": round(min(s["confidence"] for s in steps), 2),
            "note": "inferred joins (confidence < 1) come from matching key names, not declared constraints -- verify with sample_values" if any(s["kind"] != "fk" for s in steps) else None}


def _alias(full: str) -> str:
    name = full.split(".", 1)[-1]
    parts = [p for p in name.split("_") if p]
    return ("".join(p[0] for p in parts) or name[:3]).lower()


def _full(target: TargetConfig, name: str) -> str:
    key = (name or "").strip().strip('"').upper()
    return key if "." in key else f"{target.default_schema.upper()}.{key}"


# --------------------------------------------------------------------------- #
# Freshness and value search (guarded SELECTs)
# --------------------------------------------------------------------------- #

def table_freshness(target: TargetConfig, table: str) -> Dict[str, Any]:
    """Latest load / event date of a table: dictionary facts (rows, last analyzed, partitions) plus MAX() of the load-date
    and time columns through the SQL guard. Cached for metadata_cache_ttl_sec."""
    from . import tools
    from .config import get_config
    cat = catalog.get(target)
    if cat is None:
        return {"error": "Catalog not built yet"}
    full = _full(target, table)
    t = _by_name(cat).get(full)
    if t is None:
        return {"error": f"Unknown table {full}"}
    roles = roles_of(t)
    cands = (roles.get("load_date") or []) + (roles.get("partition_key") or []) + (roles.get("time") or [])
    cands = list(dict.fromkeys(cands))[:4]

    def build() -> Dict[str, Any]:
        out: Dict[str, Any] = {"table": full, "rows_estimate": t.get("rows"), "last_analyzed": t.get("last_analyzed"),
                               "partition": t.get("partition"), "date_columns": cands, "latest": {}}
        if cands:
            sel = ", ".join(f'MAX("{c}") AS "{c}"' for c in cands)
            qr = tools.run_query(target, f'SELECT {sel} FROM {full}', purpose="table freshness", timeout_sec=min(60, target.timeout_sec))
            if qr.error:
                out["latest_error"] = qr.error
            elif qr.rows:
                out["latest"] = {c: v for c, v in zip(qr.columns, qr.rows[0])}
        return out
    return tools._cached(target, f"fresh:{full}", get_config().settings.metadata_cache_ttl_sec, build)


def find_values(target: TargetConfig, value: str, tables: Optional[List[str]] = None, max_columns: int = 12) -> Dict[str, Any]:
    """Which columns hold a literal (a region name, a status code, an id)? Candidates are text columns of the given
    (or best-matching) tables with a bounded distinct count; each is checked with one guarded COUNT query."""
    from . import tools
    cat = catalog.get(target)
    if cat is None:
        return {"error": "Catalog not built yet"}
    v = (value or "").strip()
    if not v or len(v) > 200:
        return {"error": "Give the value to look for (up to 200 characters)"}
    by = _by_name(cat)
    pool: List[Dict[str, Any]] = []
    if tables:
        pool = [by[k] for k in (_full(target, x) for x in tables) if k in by]
    if not pool:
        hits = index_for(target, cat).score(query_terms(v, cat.get("lexicon")), {}, False)
        pool = [h[1] for h in hits[:6]] or sorted(cat.get("tables", []), key=lambda x: -(x.get("rows") or 0))[:6]
    cands: List[Tuple[str, str, int]] = []
    numeric = re.fullmatch(r"-?\d+(\.\d+)?", v) is not None
    for t in pool:
        full = f"{t['schema']}.{t['table']}"
        for c in t.get("columns") or []:
            typ = (c.get("type") or "").upper()
            is_text = typ.startswith(("VARCHAR", "CHAR", "NVARCHAR", "NCHAR"))
            if not (is_text or (numeric and typ.startswith("NUMBER"))):
                continue
            d = c.get("distinct")
            if d is not None and d > 20000:
                continue
            cands.append((full, c["name"], d if d is not None else 10**9))
    cands.sort(key=lambda x: x[2])
    checked, found = [], []
    for full, col, _ in cands[:max_columns]:
        cond = f'"{col}" = {float(v) if "." in v else int(v)}' if numeric else f'UPPER("{col}") = UPPER(\'{v.replace(chr(39), chr(39) * 2)}\')'
        qr = tools.run_query(target, f'SELECT COUNT(*) AS n FROM {full} WHERE {cond}', purpose=f"find value in {col}",
                             timeout_sec=min(30, target.timeout_sec))
        checked.append(f"{full}.{col}")
        if not qr.error and qr.rows and qr.rows[0][0]:
            found.append({"table": full, "column": col, "rows": qr.rows[0][0]})
    return {"value": v, "found": found, "checked": checked, "note": "exact, case-insensitive match; widen with LIKE in your own query if needed"}


# --------------------------------------------------------------------------- #
# The whole pipeline
# --------------------------------------------------------------------------- #

def discover(target: TargetConfig, question: str, max_tables: int = 5, with_freshness: bool = False, answered: bool = True) -> Dict[str, Any]:
    """From a question to a plan: ranked tables with roles, keys and partitioning, join paths among them, proven joins /
    date axes / filters from the knowledge engine, past queries, and a SQL skeleton."""
    cat = catalog.get(target)
    if cat is None:
        catalog._refresh_async(target)
        return {"error": "The catalog for this database is being built for the first time (a minute or two); use list_tables meanwhile."}
    from . import knowledge
    idx = index_for(target, cat)
    terms = query_terms(question, idx.lexicon)
    if not terms:
        return {"error": "Give a question or a few business terms"}
    known = knowledge.recall(target, list(terms))
    boosts = known.get("term_tables") or {}
    res = search(target, question, limit=max_tables, boosts=boosts)
    if "error" in res:
        return res
    by = _by_name(cat)
    picked = []
    for m in res["matches"]:
        t = by[m["table"].upper()]
        roles = roles_of(t)
        picked.append({"table": m["table"], "kind": m["kind"], "rows": m["rows"], "comment": m["comment"], "score": m["score"], "why": m["why"],
                       "matched_columns": m["matched_columns"], "pk": t.get("pk"), "partition": t.get("partition"),
                       "indexed_columns": (t.get("indexed") or [])[:12], "last_analyzed": t.get("last_analyzed"),
                       "roles": {k: v[:12] for k, v in roles.items()}, "column_count": len(t.get("columns") or [])})
        if with_freshness and len(picked) <= 2:
            try:
                picked[-1]["freshness"] = table_freshness(target, m["table"]).get("latest")
            except Exception as exc:  # noqa: BLE001
                picked[-1]["freshness_error"] = str(exc)[:120]
    names = [p["table"] for p in picked]
    paths = []
    for i in range(len(names)):
        for j in range(i + 1, min(len(names), i + 4)):
            jp = join_path(target, names[i], names[j], max_hops=2)
            if jp.get("path"):
                paths.append({"between": [names[i], names[j]], "hops": jp["hops"], "sql": jp["sql"], "confidence": jp["confidence"]})
    proven = knowledge.recall(target, list(terms), tables=names)
    skeleton = _skeleton(picked, paths, proven, question)
    from . import datasets
    past = datasets.search_past_queries(target, question, limit=3)
    answers = knowledge.recall_answers(target, question) if answered else []      # v7.4: Memory off -> no answered-before
    return {"question": question, "terms": res["terms"], "tables": picked, "join_paths": paths[:8],
            "proven": {k: v for k, v in proven.items() if k != "term_tables" and v},
            "answered_before": answers, "past_queries": past.get("matches", [])[:3], "sql_skeleton": skeleton,
            "next": (("ANSWERED BEFORE: this question (or one nearly identical) was answered on this target; start from that SQL and the "
                      "same tables unless the data or the request changed, and say you reused it. " if answers else "") +
                     "describe_table only for columns you still need; sample_values for codes; then extract/run_query. "
                     "Say which table and date column you used."),
            "catalog_age_min": res["catalog_age_min"]}


def _skeleton(picked: List[Dict[str, Any]], paths: List[Dict[str, Any]], proven: Dict[str, Any], question: str) -> Optional[str]:
    if not picked:
        return None
    main = picked[0]
    roles = main.get("roles") or {}
    date_col = None
    axes = (proven.get("date_axes") or {}).get(main["table"]) or {}
    if axes:
        date_col = max(axes.items(), key=lambda kv: kv[1])[0]
    for k in ("load_date", "partition_key", "time"):
        if not date_col and roles.get(k):
            date_col = roles[k][0]
    measure = (roles.get("measure") or [None])[0]
    dim = (roles.get("dimension") or [None])[0]
    alias = _alias(main["table"])
    lines = ["SELECT " + ", ".join(x for x in [f"TRUNC({alias}.{date_col}) AS day" if date_col else None, f"{alias}.{dim}" if dim else None,
                                               f"SUM({alias}.{measure}) AS total_{measure.lower()}" if measure else "COUNT(*) AS rows_"] if x),
             f"  FROM {main['table']} {alias}"]
    for p in paths:
        if p["between"][0] == main["table"]:
            lines.append("  " + p["sql"].split("\n", 1)[1].replace("\n", "\n  ") if "\n" in p["sql"] else "")
            break
    if date_col:
        lines.append(f" WHERE {alias}.{date_col} >= TRUNC(SYSDATE) - 90")
    lines.append(" GROUP BY " + ", ".join(x for x in [f"TRUNC({alias}.{date_col})" if date_col else None, f"{alias}.{dim}" if dim else None] if x) if (date_col or dim) else "")
    lines.append(" ORDER BY 1")
    return "\n".join(l for l in lines if l.strip()) + "\n-- skeleton from the catalog roles: verify columns with describe_table before running"
