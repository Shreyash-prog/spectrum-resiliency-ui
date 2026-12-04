"""
Knowledge engine (v7): what the tool learns, by itself, from every query that worked.

Nobody types knowledge in. After each successful run_query / extract the SQL is traced (sqlintel.lineage) and a few
facts are counted into DAA_KNOWLEDGE, per target (env + db):

  kind        key                 payload (JSON, counts)
  term_table  <question term>     {"tables": {"S.T": n}}       which tables answered which business words
  join        S.A|S.B              {"on": {"<on clause>": n}}   joins that worked, with their ON clauses
  date_axis   S.T                  {"columns": {"LOAD_DT": n}}  the date/time columns used to slice that table
  filter      S.T                  {"columns": {"REGION": n}}   columns used in WHERE on that table
  measure     S.T                  {"columns": {"AMOUNT": n}}   columns aggregated (SUM/AVG/MIN/MAX/COUNT(col))
  answer      <question fingerprint> {"question", "tables", "sql", "line", "uses"}  (v7.1) how a question was answered:
                                   a repeat of the same question starts from the SQL that answered it last time
  avoid       S.T                  {"reasons": {"<why>": n}}    (v7.1) negative memory: a table the person corrected
                                   ("not that one, use ..."); the discovery engine ranks it down and says why

recall() gives these back to the discovery engine (table boosts per term, proven joins, date axes, filters,
measures for the tables under consideration) and to the `recall` MCP tool. Counts grow with use, so the most
proven route ranks first; nothing is ever trusted blindly -- the agent still describes a table before using it.
All writes are best effort: a knowledge failure never breaks a query.
"""
from __future__ import annotations

import json
import logging
import math
import re
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import db
from .config import TargetConfig

log = logging.getLogger("daa.knowledge")

MAX_FACTS_PER_QUERY = 30
MAX_ENTRIES = 40                 # per payload: keep the strongest
PAYLOAD_MAX = 3900

_AGG = re.compile(r"\b(SUM|AVG|MIN|MAX|COUNT|MEDIAN|STDDEV)\s*\(\s*(?:DISTINCT\s+)?(?:[A-Za-z_][\w$#]*\.)?\"?([A-Za-z_][\w$#]*)\"?\s*\)", re.I)


# --------------------------------------------------------------------------- #
# Learning
# --------------------------------------------------------------------------- #

def facts_from_query(target: TargetConfig, sql: str, purpose: str, question: str) -> List[Tuple[str, str, Dict[str, Any]]]:
    """Pure: the (kind, key, increments) facts one successful query teaches. increments: {group: {entry: 1}}."""
    from . import catalog, discovery, sqlintel
    try:
        lin = sqlintel.lineage(sql)
    except Exception as exc:  # noqa: BLE001
        log.info("lineage failed for knowledge: %s", exc)
        return []
    sources = [_norm_table(target, s) for s in lin.get("sources") or []]
    sources = [s for s in dict.fromkeys(sources) if s]
    if not sources:
        return []
    cat = catalog.get(target) or {}
    by = {f"{t['schema']}.{t['table']}".upper(): t for t in cat.get("tables", [])}
    facts: List[Tuple[str, str, Dict[str, Any]]] = []
    # terms -> tables
    text = f"{question or ''} {purpose or ''}"
    terms = [t for t in discovery.tokens(text, cat.get("lexicon")) if len(t) >= 3 and " " not in t][:20]
    for term in terms:
        facts.append(("term_table", term, {"tables": {s: 1 for s in sources[:6]}}))
    # joins
    for j in lin.get("joins") or []:
        jt = _norm_table(target, j.get("table") or "")
        on = (j.get("on") or "").strip()
        if not jt or not on:
            continue
        others = [s for s in sources if s != jt]
        for o in others:
            if o.split(".")[-1].lower() in on.lower() or len(sources) == 2 or _alias_hits(o, on):
                key = "|".join(sorted([o, jt]))
                facts.append(("join", key, {"on": {on[:300]: 1}}))
                break
    # columns per table: date axes, filters, measures
    upper_sql = sql.upper()
    where_text = " ".join(lin.get("where_filters") or lin.get("filters") or []).upper()
    group_text = _clause(upper_sql, "GROUP BY")
    for s in sources:
        t = by.get(s)
        if not t:
            continue
        cols = {c["name"].upper(): c for c in t.get("columns") or []}
        date_cols = {n for n, c in cols.items() if discovery.column_role(c, t) in ("time", "load_date", "partition_key")}
        used = {n for n in cols if re.search(r"\b" + re.escape(n) + r"\b", upper_sql)}
        dates = {n: 1 for n in used & date_cols if re.search(r"\b" + re.escape(n) + r"\b", where_text + " " + group_text)}
        if dates:
            facts.append(("date_axis", s, {"columns": dates}))
        filt = {n: 1 for n in used if re.search(r"\b" + re.escape(n) + r"\b", where_text) and n not in dates}
        if filt:
            facts.append(("filter", s, {"columns": dict(list(filt.items())[:8])}))
        meas = {m.group(2).upper(): 1 for m in _AGG.finditer(sql) if m.group(2).upper() in cols and m.group(1).upper() != "COUNT"}
        if meas:
            facts.append(("measure", s, {"columns": meas}))
    return facts[:MAX_FACTS_PER_QUERY]


def learn_from_query(target: TargetConfig, query_id: Optional[int], sql: str, purpose: str, question: str) -> int:
    """Count the facts of one successful query into DAA_KNOWLEDGE. Returns the number of facts written (0 on any failure)."""
    try:
        facts = facts_from_query(target, sql, purpose, question)
        if not facts:
            return 0
        with db.app_conn() as conn:
            for kind, key, inc in facts:
                _upsert(conn, target, kind, key[:400], inc, query_id)
        return len(facts)
    except Exception as exc:  # noqa: BLE001
        log.info("knowledge not updated: %s", exc)
        return 0


def _upsert(conn: Any, target: TargetConfig, kind: str, key: str, inc: Dict[str, Dict[str, int]], query_id: Optional[int]) -> None:
    row = db.fetch_one(conn, "SELECT payload FROM daa_knowledge WHERE env_code = :e AND db_code = :d AND kind = :k AND k = :key",
                       {"e": target.env, "d": target.db, "k": kind, "key": key})
    payload: Dict[str, Dict[str, int]] = {}
    if row and row.get("payload"):
        try:
            payload = json.loads(str(row["payload"]))
        except ValueError:
            payload = {}
    for group, entries in inc.items():
        g = payload.setdefault(group, {})
        for entry, n in entries.items():
            g[entry] = int(g.get(entry, 0)) + int(n)
        if len(g) > MAX_ENTRIES:
            payload[group] = dict(sorted(g.items(), key=lambda kv: -kv[1])[:MAX_ENTRIES])
    text = json.dumps(payload, separators=(",", ":"))
    while len(text) > PAYLOAD_MAX:                      # shrink the weakest entries until it fits the column
        for group in payload:
            if len(payload[group]) > 3:
                payload[group] = dict(sorted(payload[group].items(), key=lambda kv: -kv[1])[:-1])
        text = json.dumps(payload, separators=(",", ":"))
    if row:
        db.execute(conn, "UPDATE daa_knowledge SET payload = :p, uses = uses + 1, last_used = SYSTIMESTAMP, last_query_id = :q "
                         "WHERE env_code = :e AND db_code = :d AND kind = :k AND k = :key",
                   {"p": text, "q": query_id, "e": target.env, "d": target.db, "k": kind, "key": key})
    else:
        db.execute(conn, "INSERT INTO daa_knowledge (env_code, db_code, kind, k, payload, uses, first_seen, last_used, last_query_id) "
                         "VALUES (:e, :d, :k, :key, :p, 1, SYSTIMESTAMP, SYSTIMESTAMP, :q)",
                   {"e": target.env, "d": target.db, "k": kind, "key": key, "p": text, "q": query_id})


# --------------------------------------------------------------------------- #
# Answer memory and negative memory (v7.1)
# --------------------------------------------------------------------------- #

_Q_STOP = {"the", "a", "an", "of", "for", "in", "on", "by", "to", "and", "or", "me", "please", "show", "give", "get", "can", "you", "i", "want",
           "need", "with", "from", "is", "are", "what", "which", "how", "many", "much", "list", "all", "per", "this", "that", "my", "our"}


def question_fingerprint(question: str) -> str:
    """Order-free fingerprint of a question's content words (singularised), so 'top 10 customers by revenue 2025' and
    'show me the 2025 top-10 customers by revenue' meet. Numbers are kept: 'top 5' and 'top 10' differ."""
    from .discovery import split_identifier, _singular
    words = [_singular(w) for w in split_identifier(question or "") if w not in _Q_STOP and (len(w) >= 3 or w.isdigit())]
    return " ".join(sorted(dict.fromkeys(words)))[:380]


def learn_answer(target: TargetConfig, question: str, sqls: List[str], line: str, query_id: Optional[int] = None) -> bool:
    """Remember how a question was answered on this target: its tables, the SELECTs (bounded) and the first line of the answer."""
    fp = question_fingerprint(question)
    if not fp or len(fp.split()) < 2 or not sqls:
        return False
    from . import sqlintel
    tables: List[str] = []
    for q in sqls:
        try:
            tables += [_norm_table(target, s) for s in sqlintel.lineage(q).get("sources") or []]
        except Exception:  # noqa: BLE001
            pass
    tables = [t for t in dict.fromkeys(tables) if t][:8]
    # v7.5: the first line of the answer is no longer kept -- answer memory is shared per database, and a sentence such
    # as "Q3 churn was 4.2%" would surface in a colleague's discover(). The question and the SQL carry the reuse value.
    payload = {"question": re.sub(r"\s+", " ", question).strip()[:300], "tables": tables, "sql": [re.sub(r"\s+", " ", q).strip()[:900] for q in sqls[:2]],
               "line": ""}
    text = json.dumps(payload, separators=(",", ":"))
    while len(text) > PAYLOAD_MAX and payload["sql"]:
        payload["sql"] = payload["sql"][:-1] if len(payload["sql"]) > 1 else [payload["sql"][0][:400]]
        payload["line"] = payload["line"][:120]
        text = json.dumps(payload, separators=(",", ":"))
    try:
        with db.app_conn() as conn:
            n = db.execute(conn, "UPDATE daa_knowledge SET payload = :p, uses = uses + 1, last_used = SYSTIMESTAMP, last_query_id = :q "
                                 "WHERE env_code = :e AND db_code = :d AND kind = 'answer' AND k = :key",
                           {"p": text, "q": query_id, "e": target.env, "d": target.db, "key": fp})
            if not n:
                db.execute(conn, "INSERT INTO daa_knowledge (env_code, db_code, kind, k, payload, uses, first_seen, last_used, last_query_id) "
                                 "VALUES (:e, :d, 'answer', :key, :p, 1, SYSTIMESTAMP, SYSTIMESTAMP, :q)",
                           {"e": target.env, "d": target.db, "key": fp, "p": text, "q": query_id})
        return True
    except Exception as exc:  # noqa: BLE001
        log.info("answer not remembered: %s", exc)
        return False


def recall_answers(target: TargetConfig, question: str, limit: int = 3) -> List[Dict[str, Any]]:
    """Earlier answers to the same or a very similar question on this target (Jaccard of fingerprints >= 0.6)."""
    fp = question_fingerprint(question)
    words = set(fp.split())
    if len(words) < 2:
        return []
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT k, payload, uses, last_used FROM daa_knowledge WHERE env_code = :e AND db_code = :d AND kind = 'answer' "
                                      "ORDER BY last_used DESC FETCH FIRST 400 ROWS ONLY", {"e": target.env, "d": target.db})
    except Exception as exc:  # noqa: BLE001
        log.info("answer recall unavailable: %s", exc)
        return []
    scored = []
    for r in rows:
        kw = set(str(r["k"]).split())
        if not kw:
            continue
        j = len(words & kw) / len(words | kw)
        if j >= 0.6:
            p = _payload(r)
            if p.get("grade") in ("C", "D"):                                  # v7.2: an answer graded poorly is not offered again
                continue
            scored.append((j, {"similarity": round(j, 2), "question": p.get("question"), "tables": p.get("tables") or [], "sql": p.get("sql") or [],
                               "line": p.get("line"), "uses": int(r["uses"]), "last_used": str(r["last_used"])[:16], "exact": j >= 0.999, "grade": p.get("grade")}))
    scored.sort(key=lambda x: (-x[0], -x[1]["uses"]))
    return [s for _, s in scored[:limit]]


def avoid(target: TargetConfig, table: str, reason: str) -> bool:
    """Negative memory: the person corrected the choice of this table. Counted per reason."""
    t = _norm_table(target, table)
    if not t:
        return False
    why = re.sub(r"\s+", " ", reason or "corrected by the person").strip()[:160]
    try:
        with db.app_conn() as conn:
            _upsert(conn, target, "avoid", t, {"reasons": {why: 1}}, None)
        return True
    except Exception as exc:  # noqa: BLE001
        log.info("avoid not recorded: %s", exc)
        return False


def outcome(target: TargetConfig, tables: Iterable[str], good: bool) -> int:
    """v7.2 evaluation feedback: count a good / bad outcome against the tables an answer used (kind 'trust')."""
    n = 0
    try:
        with db.app_conn() as conn:
            for t in list(dict.fromkeys(_norm_table(target, x) for x in tables))[:12]:
                if t:
                    _upsert(conn, target, "trust", t, {"outcomes": {"good" if good else "bad": 1}}, None)
                    n += 1
    except Exception as exc:  # noqa: BLE001
        log.info("outcome not recorded: %s", exc)
    return n


def trust_weights(target: TargetConfig, tables: List[str]) -> Dict[str, float]:
    """{table: weight} in [0.5, 1.5]: (good + 2) / (good + bad + 4) * 2 -- 1.0 with no history, down with corrections and
    thumbs-down, up with thumbs-up and clean grades. Only tables with a trust row are returned."""
    tabs = [t.upper() for t in tables][:24]
    if not tabs:
        return {}
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT k, payload FROM daa_knowledge WHERE env_code = :e AND db_code = :d AND kind = 'trust' AND k IN (" +
                                ", ".join(f":t{i}" for i in range(len(tabs))) + ")", {"e": target.env, "d": target.db, **{f"t{i}": t for i, t in enumerate(tabs)}})
    except Exception as exc:  # noqa: BLE001
        log.info("trust unavailable: %s", exc)
        return {}
    out = {}
    for r in rows:
        o = _payload(r).get("outcomes") or {}
        good, bad = int(o.get("good", 0)), int(o.get("bad", 0))
        out[str(r["k"]).upper()] = round((good + 2) / (good + bad + 4) * 2, 3)
    return out


def set_answer_grade(target: TargetConfig, question: str, grade: str) -> bool:
    """v7.2: an answer memory carries the grade of the answer it came from; recall_answers skips C / D."""
    fp = question_fingerprint(question)
    if not fp:
        return False
    try:
        with db.app_conn() as conn:
            row = db.fetch_one(conn, "SELECT payload FROM daa_knowledge WHERE env_code = :e AND db_code = :d AND kind = 'answer' AND k = :k", {"e": target.env, "d": target.db, "k": fp})
            if not row:
                return False
            p = _payload(row)
            p["grade"] = grade
            db.execute(conn, "UPDATE daa_knowledge SET payload = :p WHERE env_code = :e AND db_code = :d AND kind = 'answer' AND k = :k",
                       {"p": json.dumps(p, separators=(",", ":"))[:PAYLOAD_MAX], "e": target.env, "d": target.db, "k": fp})
        return True
    except Exception as exc:  # noqa: BLE001
        log.info("answer grade not set: %s", exc)
        return False


def unavoid(target: TargetConfig, table: str) -> int:
    t = _norm_table(target, table)
    try:
        with db.app_conn() as conn:
            return db.execute(conn, "DELETE FROM daa_knowledge WHERE env_code = :e AND db_code = :d AND kind = 'avoid' AND k = :k",
                              {"e": target.env, "d": target.db, "k": t})
    except Exception as exc:  # noqa: BLE001
        log.info("unavoid failed: %s", exc)
        return 0


def avoid_list(target: TargetConfig) -> Dict[str, Dict[str, Any]]:
    """{table: {"reason": most counted reason, "times": n}} for this target."""
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT k, payload, uses FROM daa_knowledge WHERE env_code = :e AND db_code = :d AND kind = 'avoid'",
                                {"e": target.env, "d": target.db})
    except Exception as exc:  # noqa: BLE001
        log.info("avoid list unavailable: %s", exc)
        return {}
    out = {}
    for r in rows:
        reasons = (_payload(r).get("reasons") or {})
        top = max(reasons.items(), key=lambda kv: kv[1])[0] if reasons else "corrected before"
        out[str(r["k"]).upper()] = {"reason": top, "times": int(r["uses"])}
    return out


# --------------------------------------------------------------------------- #
# Recall
# --------------------------------------------------------------------------- #

def recall(target: TargetConfig, terms: Iterable[str], tables: Optional[List[str]] = None) -> Dict[str, Any]:
    """What is known about these terms and tables. term_tables: {table: boost}; joins: [{tables, on, uses}];
    date_axes / filters / measures: {table: {column: uses}}. Empty dicts when nothing is known or the table is absent."""
    out: Dict[str, Any] = {"term_tables": {}, "joins": [], "date_axes": {}, "filters": {}, "measures": {}}
    terms_l = [t for t in dict.fromkeys(str(x).lower() for x in terms) if len(t) >= 3 and " " not in t][:20]
    tabs = [t.upper() for t in (tables or [])][:12]
    try:
        with db.app_conn() as conn:
            if terms_l:
                rows = db.fetch_all(conn, "SELECT k, payload, uses FROM daa_knowledge WHERE env_code = :e AND db_code = :d AND kind = 'term_table' "
                                          "AND k IN (" + ", ".join(f":t{i}" for i in range(len(terms_l))) + ")",
                                    {"e": target.env, "d": target.db, **{f"t{i}": t for i, t in enumerate(terms_l)}})
                boost: Dict[str, float] = defaultdict(float)
                for r in rows:
                    for tab, n in (_payload(r).get("tables") or {}).items():
                        boost[tab] += math.log(1 + n)
                if boost:                                           # v7.2: trust-weighted -- tables with bad outcomes boost less
                    tw = trust_weights(target, list(boost))
                    for tab in list(boost):
                        boost[tab] *= tw.get(tab, 1.0)
                out["term_tables"] = {k: round(v, 2) for k, v in sorted(boost.items(), key=lambda kv: -kv[1])[:12]}
            if tabs:
                rows = db.fetch_all(conn, "SELECT kind, k, payload, uses FROM daa_knowledge WHERE env_code = :e AND db_code = :d "
                                          "AND kind IN ('join', 'date_axis', 'filter', 'measure') AND (k IN (" +
                                    ", ".join(f":t{i}" for i in range(len(tabs))) + ") OR kind = 'join')",
                                    {"e": target.env, "d": target.db, **{f"t{i}": t for i, t in enumerate(tabs)}})
                for r in rows:
                    p = _payload(r)
                    if r["kind"] == "join":
                        a, _, b = str(r["k"]).partition("|")
                        if a in tabs and b in tabs:
                            for on, n in sorted((p.get("on") or {}).items(), key=lambda kv: -kv[1])[:2]:
                                out["joins"].append({"tables": [a, b], "on": on, "uses": n})
                    else:
                        slot = {"date_axis": "date_axes", "filter": "filters", "measure": "measures"}[r["kind"]]
                        out[slot][str(r["k"])] = dict(sorted((p.get("columns") or {}).items(), key=lambda kv: -kv[1])[:6])
    except Exception as exc:  # noqa: BLE001
        log.info("knowledge recall unavailable: %s", exc)
    return out


def summary(target: TargetConfig, limit: int = 20) -> Dict[str, Any]:
    """The most used facts for a target (the `recall` tool without a question)."""
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT kind, k, payload, uses, last_used FROM daa_knowledge WHERE env_code = :e AND db_code = :d "
                                      "ORDER BY uses DESC FETCH FIRST :n ROWS ONLY", {"e": target.env, "d": target.db, "n": limit})
        # v7.5: answer memory (other people's questions) is not part of the open-ended summary; discover() surfaces it per question
        return {"facts": [{"kind": r["kind"], "key": r["k"], "uses": int(r["uses"]), "last_used": str(r["last_used"])[:16],
                           "payload": _payload(r)} for r in rows if r["kind"] != "answer"]}
    except Exception as exc:  # noqa: BLE001
        return {"facts": [], "note": f"knowledge table not available: {str(exc)[:120]}"}


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def _payload(r: Dict[str, Any]) -> Dict[str, Any]:
    try:
        return json.loads(str(r.get("payload") or "{}"))
    except ValueError:
        return {}


def _norm_table(target: TargetConfig, name: str) -> str:
    n = (name or "").strip().strip('"').upper()
    if not n or n == "DUAL":
        return ""
    return n if "." in n else f"{target.default_schema.upper()}.{n}"


def _alias_hits(table: str, on: str) -> bool:
    from .discovery import _alias
    return re.search(r"\b" + re.escape(_alias(table)) + r"\.", on.lower()) is not None


def _clause(upper_sql: str, keyword: str) -> str:
    i = upper_sql.find(keyword)
    if i < 0:
        return ""
    rest = upper_sql[i + len(keyword):]
    for stop in (" ORDER BY", " HAVING", " FETCH", " UNION", ")"):
        j = rest.find(stop)
        if j >= 0:
            rest = rest[:j]
    return rest
