"""
Harness (v7.2): the machinery that makes engines and agents observable and repeatable -- without anything running
when the product is not in use.

  Trace           the compact tool-call trace of a run (tool, args hash, ms, ok, summary, query / dataset ids, shadow
                  results), built by the stream translator and saved to DAA_MESSAGES.trace; capped. With it the run
                  journal files (users/u<id>/runs/) are deleted once a run is no longer attachable: purge_journals().
  shadow          a candidate engine variant runs next to the live one inside a live request, its result is logged
                  into the trace, the live result is what the agent sees. settings.shadow_engines lists the variants:
                  "discovery:no_knowledge" (ranking without the knowledge boosts), "discovery:no_lexicon" (plain tokens).
  contracts       every MCP tool result is checked against a small contract (keys a successful result must carry);
                  violations are logged, and raise in tests (DAA_STRICT_CONTRACTS=1).
  replay          deterministic engines re-run over stored questions, compared with what was recorded:
                  discovery hit@5, intent task types, the deterministic critics. scripts/replay.py is the CLI.
  prompt version  context.prompt_version(): a hash of the instructions and playbooks, kept with every eval row, so
                  grades can be compared across instruction changes.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

log = logging.getLogger("daa.harness")

TRACE_MAX_CHARS = 200_000
TRACE_MAX_CALLS = 600


# --------------------------------------------------------------------------- #
# Trace
# --------------------------------------------------------------------------- #

def args_hash(args: Any) -> str:
    try:
        return hashlib.sha1(json.dumps(args, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:10]
    except Exception:  # noqa: BLE001
        return "?"


def args_brief(tool: str, args: Dict[str, Any]) -> str:
    """The one argument worth seeing in a trace line, shortened."""
    for k in ("sql", "purpose", "question", "text", "name", "table", "title", "key", "value", "doc_id", "dataset", "file_name"):
        v = args.get(k)
        if v not in (None, "", {}, []):
            return f"{k}={re.sub(chr(10), ' ', str(v))[:120]}"
    return ""


class Trace:
    def __init__(self) -> None:
        self.t0 = time.monotonic()
        self.calls: List[Dict[str, Any]] = []
        self._open: Dict[str, int] = {}          # tool_use_id -> index
        self.marks: List[Dict[str, Any]] = []
        self.shadow: List[Dict[str, Any]] = []
        self.discover_tables: List[str] = []     # top tables of the first discover() call (for hit@5)
        self.dropped = 0

    def ms(self) -> int:
        return int((time.monotonic() - self.t0) * 1000)

    def mark(self, kind: str, text: str = "") -> None:
        self.marks.append({"t": self.ms(), "kind": kind, "text": text[:160]})

    def call(self, tool_use_id: str, tool: str, args: Dict[str, Any]) -> None:
        if len(self.calls) >= TRACE_MAX_CALLS:
            self.dropped += 1
            return
        self.calls.append({"i": len(self.calls) + 1, "t": self.ms(), "tool": tool, "h": args_hash(args), "a": args_brief(tool, args or {})})
        self._open[tool_use_id] = len(self.calls) - 1

    def result(self, tool_use_id: str, ok: bool, summary: str = "", parsed: Any = None, error: str = "") -> None:
        i = self._open.pop(tool_use_id, None)
        if i is None:
            return
        c = self.calls[i]
        c["ms"] = self.ms() - c["t"]
        c["ok"] = bool(ok)
        if summary:
            c["s"] = str(summary)[:160]
        if error:
            c["e"] = str(error)[:160]
        if isinstance(parsed, dict):
            if parsed.get("query_id") is not None:
                c["q"] = parsed.get("query_id")
            if parsed.get("status"):
                c["st"] = parsed["status"]
            if parsed.get("row_count") is not None:
                c["rows"] = parsed["row_count"]
            if parsed.get("reused"):
                c["reused"] = True
            if c["tool"] in ("extract", "analyze", "load_table_part") and parsed.get("name"):
                c["ds"] = parsed["name"]
            if c["tool"] == "discover" and parsed.get("tables") and not self.discover_tables:
                self.discover_tables = [str(t.get("table") or "").upper() for t in parsed["tables"][:5]]
            if parsed.get("answered_before"):
                c["ab"] = len(parsed["answered_before"])
            if parsed.get("shadow"):
                self.shadow.append({"i": c["i"], **parsed["shadow"]})
            if parsed.get("decided"):
                c["decided"] = len(parsed["decided"])

    def interrupted(self, reason: str) -> None:
        for tid, i in list(self._open.items()):
            c = self.calls[i]
            c["ms"] = self.ms() - c["t"]; c["ok"] = False; c["e"] = ("interrupted: " + reason)[:160]
        self._open.clear()

    def to_json(self) -> str:
        data = {"v": 1, "calls": self.calls, "marks": self.marks[:60], "shadow": self.shadow[:40], "discover_top": self.discover_tables, "dropped": self.dropped, "total_ms": self.ms()}
        text = json.dumps(data, default=str, separators=(",", ":"))
        if len(text) > TRACE_MAX_CHARS:                       # trim the argument briefs, then the summaries, then the tail
            for c in data["calls"]:
                c.pop("a", None)
            text = json.dumps(data, default=str, separators=(",", ":"))
        if len(text) > TRACE_MAX_CHARS:
            for c in data["calls"]:
                c.pop("s", None); c.pop("e", None)
            text = json.dumps(data, default=str, separators=(",", ":"))
        while len(text) > TRACE_MAX_CHARS and data["calls"]:
            data["calls"] = data["calls"][: max(1, len(data["calls"]) * 3 // 4)]
            data["dropped"] = self.dropped + (len(self.calls) - len(data["calls"]))
            text = json.dumps(data, default=str, separators=(",", ":"))
        return text

    # derived metrics for the eval row
    def query_ids(self) -> List[int]:
        return [int(c["q"]) for c in self.calls if isinstance(c.get("q"), int) or (isinstance(c.get("q"), str) and c["q"].isdigit())]

    def datasets(self) -> List[str]:
        return list(dict.fromkeys(str(c["ds"]) for c in self.calls if c.get("ds")))

    def guard_blocked(self) -> int:
        return sum(1 for c in self.calls if c.get("st") == "GUARD_BLOCKED")

    def reused(self) -> int:
        return sum(1 for c in self.calls if c.get("reused")) + sum(int(c.get("ab") or 0) for c in self.calls) + sum(int(c.get("decided") or 0) for c in self.calls)

    def discover_hit(self, used_tables: Iterable[str]) -> Optional[int]:
        if not self.discover_tables:
            return None
        used = {t.upper() for t in used_tables}
        if not used:
            return None
        top = set(self.discover_tables)
        return 1 if any(u in top or u.split(".")[-1] in {t.split(".")[-1] for t in top} for u in used) else 0


def save_trace(message_id: int, trace: "Trace") -> None:
    from . import db
    try:
        with db.app_conn() as conn:
            db.execute(conn, "UPDATE daa_messages SET trace = :t WHERE message_id = :m", {"t": trace.to_json(), "m": message_id})
    except Exception as exc:  # noqa: BLE001
        log.info("trace not saved: %s", exc)


def load_trace(message_id: int) -> Optional[Dict[str, Any]]:
    from . import db
    try:
        with db.app_conn() as conn:
            row = db.fetch_one(conn, "SELECT trace FROM daa_messages WHERE message_id = :m", {"m": message_id})
        if row and row.get("trace"):
            raw = row["trace"]
            return json.loads(raw.read() if hasattr(raw, "read") else str(raw))
    except Exception as exc:  # noqa: BLE001
        log.info("trace not loaded: %s", exc)
    return None


# --------------------------------------------------------------------------- #
# run journals: deleted once no longer attachable
# --------------------------------------------------------------------------- #

def purge_journals(user_id: int, keep_sec: float, now: Optional[float] = None) -> int:
    """Delete c<conv>.jsonl / .meta.json of finished runs older than keep_sec (and orphans without a meta file).
    Live runs (meta not done, recent heartbeat) are never touched."""
    from .config import get_config
    d = get_config().users_dir / f"u{user_id}" / "runs"
    if not d.is_dir():
        return 0
    t = now or time.time()
    removed = 0
    for meta in list(d.glob("c*.meta.json")):
        try:
            m = json.loads(meta.read_text())
            finished = m.get("finished_at") or (meta.stat().st_mtime if m.get("done") else None)
            if m.get("done") and finished and t - float(finished) > keep_sec:
                for p in (meta, meta.with_name(meta.name.replace(".meta.json", ".jsonl")), meta.with_suffix(".tmp")):
                    try:
                        p.unlink(); removed += 1
                    except OSError:
                        pass
            elif not m.get("done") and t - meta.stat().st_mtime > keep_sec + 3600:      # a run that died without finishing, long ago
                for p in (meta, meta.with_name(meta.name.replace(".meta.json", ".jsonl"))):
                    try:
                        p.unlink(); removed += 1
                    except OSError:
                        pass
        except (OSError, ValueError):
            continue
    for j in d.glob("c*.jsonl"):
        if not j.with_name(j.name.replace(".jsonl", ".meta.json")).exists():
            try:
                if t - j.stat().st_mtime > keep_sec:
                    j.unlink(); removed += 1
            except OSError:
                pass
    return removed


# --------------------------------------------------------------------------- #
# shadow engines
# --------------------------------------------------------------------------- #

def shadow_variants() -> List[str]:
    from .config import get_config
    try:
        return [str(v) for v in (get_config().settings.shadow_engines or [])]
    except Exception:  # noqa: BLE001
        return []


def shadow_discovery(target: Any, question: str, live_tables: Sequence[str]) -> Optional[Dict[str, Any]]:
    """Run the configured discovery variants next to the live ranking; report agreement@5 per variant."""
    variants = [v.split(":", 1)[1] for v in shadow_variants() if v.startswith("discovery:")]
    if not variants:
        return None
    from . import discovery
    live = [str(t).upper() for t in live_tables[:5]]
    out: Dict[str, Any] = {"engine": "discovery", "variants": {}}
    for v in variants[:3]:
        try:
            t0 = time.monotonic()
            res = discovery.search_variant(target, question, v, limit=5)
            if res.get("error"):
                out["variants"][v] = {"error": str(res["error"])[:120]}
                continue
            cand = [str(m["table"]).upper() for m in res.get("matches") or []]
            inter = len(set(live) & set(cand))
            out["variants"][v] = {"top": cand, "agree": round(inter / max(1, len(set(live) | set(cand))), 2), "same_first": bool(live and cand and live[0] == cand[0]), "ms": int((time.monotonic() - t0) * 1000)}
        except Exception as exc:  # noqa: BLE001
            out["variants"][v] = {"error": str(exc)[:120]}
    return out


# --------------------------------------------------------------------------- #
# tool contracts
# --------------------------------------------------------------------------- #

# keys a SUCCESSFUL result of the tool must carry (a result with "error" is always allowed)
TOOL_CONTRACTS: Dict[str, Sequence[str]] = {
    "run_query": ("query_id", "columns", "rows", "row_count", "status", "sql"), "extract": ("name", "row_count", "columns"), "analyze": ("name", "row_count", "columns"),
    "discover": ("question", "tables", "next"), "search_schema": ("matches", "count"), "describe_table": ("table", "columns"), "list_tables": ("count",),
    "join_path": ("path", "hops") , "table_freshness": ("table",), "find_values": ("value",), "recall": ("facts",) , "recall_conversations": ("matches", "count"),
    "remember": ("remembered",), "forget": ("forgotten",), "pin_dataset": ("name", "pinned"), "correct": ("recorded",), "critique": ("findings", "count", "message"),
    "curate": ("coverage", "covered", "total", "missing", "partial"), "render_chart": ("chart",), "create_file": ("file",), "ask_user": ("posted",), "sql_lineage": ("sources",),
    "validate_sql": ("ok",), "dataset_rows": ("name", "columns"), "list_datasets": ("datasets",), "search_past_queries": ("matches",),
    "save_skill": ("saved", "skill_id", "name"), "list_skills": ("skills", "count"),
}
_ALT_KEYS = {"recall": (("facts",), ("term_tables",)), "join_path": (("path",), ("error",), ("note",)), "find_values": (("value",), ("hits",), ("matches",))}


def check_contract(tool: str, result: Any) -> Optional[str]:
    """None when the result satisfies the tool's contract; otherwise what is missing."""
    if not isinstance(result, dict):
        return "result is not an object"
    if "error" in result:
        return None
    need = TOOL_CONTRACTS.get(tool)
    if not need:
        return None
    alts = _ALT_KEYS.get(tool)
    if alts and any(all(k in result for k in group) for group in alts):
        return None
    missing = [k for k in need if k not in result]
    return ("missing " + ", ".join(missing)) if missing else None


def strict_contracts() -> bool:
    return os.environ.get("DAA_STRICT_CONTRACTS") == "1"


# --------------------------------------------------------------------------- #
# replay of deterministic engines over stored questions
# --------------------------------------------------------------------------- #

def _turns(env: str, dbc: str, since_days: int, limit: int) -> List[Dict[str, Any]]:
    """(question, brief, assistant message id, trace, used tables) per stored turn of the target, newest first."""
    from . import db
    with db.app_conn() as conn:
        rows = db.fetch_all(conn, "SELECT u.message_id AS user_mid, u.conversation_id, DBMS_LOB.SUBSTR(u.content, 2000, 1) AS question, u.brief, "
                                  "(SELECT MIN(a.message_id) FROM daa_messages a WHERE a.conversation_id = u.conversation_id AND a.role = 'assistant' AND a.message_id > u.message_id) AS answer_mid "
                                  "FROM daa_messages u WHERE u.role = 'user' AND u.env_code = :e AND u.db_code = :d AND u.created_at > SYSTIMESTAMP - :s "
                                  "ORDER BY u.message_id DESC FETCH FIRST :n ROWS ONLY", {"e": env, "d": dbc, "s": since_days, "n": limit})
        out = []
        for r in rows:
            brief = None
            if r.get("brief"):
                raw = r["brief"]
                try:
                    brief = json.loads(raw.read() if hasattr(raw, "read") else str(raw))
                except ValueError:
                    brief = None
            used: List[str] = []
            trace = None
            ev = None
            if r.get("answer_mid"):
                trace = load_trace(int(r["answer_mid"]))
                qrows = db.fetch_all(conn, "SELECT DBMS_LOB.SUBSTR(sql_text, 2000, 1) AS sql_text FROM daa_query_log q JOIN daa_links l ON l.to_kind = 'query' AND l.to_id = q.query_id "
                                           "WHERE l.from_kind = 'message' AND l.from_id = :m AND q.status = 'OK'", {"m": int(r["answer_mid"])})
                from . import sqlintel
                for q in qrows:
                    try:
                        used += [s.upper() for s in sqlintel.lineage(str(q["sql_text"] or "")).get("sources") or []]
                    except Exception:  # noqa: BLE001
                        pass
                evrow = db.fetch_one(conn, "SELECT grade, discover_hit, sql_issues, number_issues, contract_issues, visual_issues, findings FROM daa_evals WHERE message_id = :m", {"m": int(r["answer_mid"])})
                if evrow:
                    ev = dict(evrow)
            out.append({"question": str(r.get("question") or ""), "brief": brief, "conversation_id": int(r["conversation_id"]), "answer_mid": r.get("answer_mid"),
                        "trace": trace, "used": list(dict.fromkeys(used)), "eval": ev})
    return out


def replay(env: str, dbc: str, engines: Sequence[str] = ("discovery", "intent", "critics"), since_days: int = 30, limit: int = 200) -> Dict[str, Any]:
    """Re-run the deterministic engines on stored questions and compare with what was recorded. Reads only the app
    tables and the cached catalog; never runs SQL on a target."""
    from .config import get_config
    target = get_config().target(env, dbc)
    turns = _turns(env, dbc, since_days, limit)
    out: Dict[str, Any] = {"target": f"{env}/{dbc}", "questions": len(turns), "engines": {}, "changed": 0, "agree": 0}
    if "discovery" in engines:
        from . import discovery
        hits_now = hits_rec = called = 0
        changed: List[Dict[str, Any]] = []
        for t in turns:
            if not t["used"]:
                continue
            try:
                res = discovery.search(target, t["question"], limit=5)
            except Exception:  # noqa: BLE001
                continue
            if "error" in res:
                continue
            called += 1
            top = {str(m["table"]).upper() for m in res.get("matches") or []}
            tails = {x.split(".")[-1] for x in top}
            hit_now = 1 if any(u in top or u.split(".")[-1] in tails for u in t["used"]) else 0
            hits_now += hit_now
            rec = (t["eval"] or {}).get("discover_hit")
            if rec is not None:
                hits_rec += int(rec)
                if int(rec) != hit_now:
                    changed.append({"question": t["question"][:120], "recorded": int(rec), "now": hit_now, "used": t["used"][:3], "top": sorted(top)[:5]})
        out["engines"]["discovery"] = {"questions_with_queries": called, "hit_at_5_now": (round(hits_now / called, 3) if called else None),
                                       "hit_at_5_recorded": (round(hits_rec / called, 3) if called else None), "changed": changed[:30]}
        out["changed"] += len(changed)
    if "intent" in engines:
        from . import intake
        same = diff = 0
        changed = []
        for t in turns:
            b = t["brief"]
            if not b or not b.get("task_types"):
                continue
            try:
                now_types = intake._task_types(t["question"].lower())
            except Exception:  # noqa: BLE001
                continue
            rec = [x for x in b["task_types"] if x in intake.TASK_WORDS]
            now = [x for x in now_types if x in intake.TASK_WORDS]
            if set(rec) == set(now) or (set(rec) <= set(now)):
                same += 1
            else:
                diff += 1
                changed.append({"question": t["question"][:120], "recorded": rec, "now": now})
        out["engines"]["intent"] = {"questions": same + diff, "agree_rate": (round(same / (same + diff), 3) if same + diff else None), "changed": changed[:30]}
        out["changed"] += diff
        out["agree"] += same
    if "critics" in engines:
        from . import critique
        tot_rec = tot_now = n = 0
        changed = []
        for t in turns:
            ev = t["eval"]
            if not ev or not t["answer_mid"]:
                continue
            try:
                rec_f = json.loads(ev["findings"].read() if hasattr(ev["findings"], "read") else str(ev["findings"] or "[]"))
            except ValueError:
                rec_f = []
            ctx = replay_context(int(t["answer_mid"]), t["question"], t["brief"], target)
            if ctx is None:
                continue
            now_f = [f for f in critique.run_deterministic(ctx) if f["critic"] != "numbers"]       # numbers need the saved rows; replayed when present
            rec_cnt = sum(1 for f in rec_f if f.get("critic") != "numbers" and f.get("critic") != "model")
            n += 1; tot_rec += rec_cnt; tot_now += len(now_f)
            if rec_cnt != len(now_f):
                changed.append({"question": t["question"][:120], "recorded": rec_cnt, "now": len(now_f), "codes_now": sorted({f["code"] for f in now_f})[:6]})
        out["engines"]["critics"] = {"answers": n, "findings_per_answer_recorded": (round(tot_rec / n, 2) if n else None), "findings_per_answer_now": (round(tot_now / n, 2) if n else None), "changed": changed[:30]}
        out["changed"] += len(changed)
    return out


def replay_context(message_id: int, question: str, brief: Optional[Dict[str, Any]], target: Any) -> Optional[Dict[str, Any]]:
    """The critique context of a stored answer, rebuilt from the message, its links and the query log."""
    from . import db, memory
    try:
        with db.app_conn() as conn:
            msg = db.fetch_one(conn, "SELECT conversation_id, user_id, content FROM daa_messages WHERE message_id = :m", {"m": message_id})
            if not msg:
                return None
            qids = [int(r["to_id"]) for r in db.fetch_all(conn, "SELECT to_id FROM daa_links WHERE from_kind = 'message' AND from_id = :m AND to_kind = 'query' AND rel = 'ran'", {"m": message_id})]
            sqls = db.fetch_all(conn, "SELECT query_id, sql_text, status, row_count, truncated FROM daa_query_log WHERE query_id IN (" + ", ".join(f":q{i}" for i in range(len(qids))) + ") ORDER BY query_id",
                                {f"q{i}": v for i, v in enumerate(qids)}) if qids else []
        content = str(msg["content"].read() if hasattr(msg["content"], "read") else msg["content"])
        try:
            blocks = json.loads(content)
        except ValueError:
            blocks = [{"type": "text", "text": content}]
        answer = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
        decisions = memory.active_decisions(int(msg["user_id"]), int(msg["conversation_id"]), target)
        return {"question": question, "constraints": (brief or {}).get("constraints") or {}, "decisions": decisions, "work": ((brief or {}).get("plan") or {}).get("work") or {},
                "understanding": (brief or {}).get("understanding") or {}, "no_questions": bool(((brief or {}).get("constraints") or {}).get("no_questions")), "answer": answer,
                "sqls": [{"sql": (s["sql_text"].read() if hasattr(s["sql_text"], "read") else s["sql_text"]), "status": s["status"], "row_count": s.get("row_count"), "truncated": s.get("truncated") == "Y", "query_id": s["query_id"]} for s in sqls],
                "results": [], "datasets": [], "charts": [b["chart"] for b in blocks if b.get("type") == "chart" and b.get("chart")],
                "files": [b["file"] for b in blocks if b.get("type") == "file" and b.get("file")], "dashboards": [b["dashboard"] for b in blocks if b.get("type") == "dashboard"],
                "reports": [b["report"] for b in blocks if b.get("type") == "report"], "target": target, "stopped": False}
    except Exception as exc:  # noqa: BLE001
        log.info("replay context failed: %s", exc)
        return None


def render_replay(rep: Dict[str, Any]) -> str:
    lines = [f"Replay on {rep['target']}: {rep['questions']} stored questions"]
    for name, m in (rep.get("engines") or {}).items():
        bits = [f"{k}={v}" for k, v in m.items() if k != "changed"]
        lines.append(f"- {name}: " + ", ".join(bits) + (f"; {len(m.get('changed') or [])} changed" if m.get("changed") else ""))
        for c in (m.get("changed") or [])[:10]:
            lines.append("    · " + json.dumps(c, default=str)[:200])
    return "\n".join(lines)
