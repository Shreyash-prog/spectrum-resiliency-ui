"""
Evaluation layer (v7.2): scores and trends across answers, engines and versions.

  record()        one DAA_EVALS row per answer: the critics' counts, the run's economics, coverage, memory use, the
                  deterministic grade (grade_of) and the itemised findings (JSON)
  implicit        the next message grades the previous answer without anyone pressing a button: "no, that's wrong"
                  (corrected), the same question again within the hour (re-asked), a Stop
  set_feedback()  the thumbs land on the eval row too; a thumbs-up on a clean grade-A answer promotes it to a golden case
  scorecard()     the engine scorecard, computed on request from DAA_EVALS (+ query log): grade distribution, issues
                  per answer, discover hit@5, question rates, guard blocks per 100 answers, budget fit, memory use,
                  feedback, cost -- overall and per prompt version
  cases           the golden set the tool builds from its own good answers (expected_from / promote / retire) and the
                  comparison a regression run applies (compare)
  runs            regression runs started by an admin (never on a schedule): run_cases() drives the normal runner on
                  the admin's own seat in throw-away conversations, with a cost ceiling, and records DAA_EVAL_RUNS
  links           DAA_LINKS: message -> query, query -> dataset, decision -> message, message corrects message,
                  message -> case; blame() maps findings to the engine that owns them

Nothing here is typed in by a person; every row is derived from runs. Writes are best effort.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import db
from .config import TargetConfig, get_config

log = logging.getLogger("daa.evaluation")

CORRECTION = re.compile(r"^\s*(no[,.!\s]|nope|that'?s (wrong|not right|incorrect|not it)|wrong[,.!\s]|not (what|that)|actually[,\s]|i meant|you (used|picked|chose|took) the wrong|"
                        r"this is (wrong|incorrect)|incorrect|that is not|not correct|the (number|figure|total)s? (is|are) (wrong|off)|should (be|have been)|you (missed|forgot))", re.I)
GRADES = (("A", 85), ("B", 70), ("C", 50))


# --------------------------------------------------------------------------- #
# grade
# --------------------------------------------------------------------------- #

def grade_of(m: Dict[str, Any]) -> Tuple[str, int]:
    """Deterministic, documented. Returns (grade, score 0..100)."""
    s = 100.0
    s -= 25 * int(m.get("blocking") or 0)
    s -= min(24, 8 * int(m.get("sql_issues") or 0))
    s -= min(30, 10 * int(m.get("number_issues") or 0))
    s -= min(15, 5 * int(m.get("contract_issues") or 0))
    s -= min(15, 5 * int(m.get("visual_issues") or 0))
    cov = m.get("coverage")
    if cov is not None:
        s -= 30 * (1 - float(cov))
    s -= min(15, 5 * int(m.get("guard_blocked") or 0))
    if m.get("stopped"):
        s -= 20
    if m.get("critic_score") is not None:
        s -= 30 * (1 - float(m["critic_score"]))
    fb = m.get("feedback")
    if fb is not None:
        s += 10 if int(fb) > 0 else -30
    if m.get("corrected"):
        s -= 30
    if m.get("reasked"):
        s -= 15
    if m.get("repaired"):
        s += 10                                          # the blocking findings were fixed in the repair run
    s = max(0, min(100, round(s)))
    for g, floor in GRADES:
        if s >= floor:
            return g, int(s)
    return "D", int(s)


# --------------------------------------------------------------------------- #
# record
# --------------------------------------------------------------------------- #

def record(message_id: int, conversation_id: int, user_id: int, target: TargetConfig, metrics: Dict[str, Any], findings: List[Dict[str, Any]]) -> Optional[str]:
    from . import critique
    c = critique.counts(findings)
    row = {"message_id": message_id, "conversation_id": conversation_id, "user_id": user_id, "env_code": target.env, "db_code": target.db,
           "app_version": str(metrics.get("app_version") or "")[:20], "prompt_version": str(metrics.get("prompt_version") or "")[:16], "profile": str(metrics.get("profile") or "")[:30],
           "coverage": metrics.get("coverage"), "sql_issues": c["sql"], "number_issues": c["numbers"], "contract_issues": c["contract"], "visual_issues": c["visual"],
           "blocking": c["block"], "critic_score": metrics.get("critic_score"), "repaired": "Y" if metrics.get("repaired") else "N",
           "tool_calls": metrics.get("tool_calls"), "elapsed_sec": metrics.get("elapsed_sec"), "cost_usd": metrics.get("cost_usd"), "guard_blocked": int(metrics.get("guard_blocked") or 0),
           "budget_fit": metrics.get("budget_fit"), "discover_hit": metrics.get("discover_hit"), "questions_asked": int(metrics.get("questions_asked") or 0),
           "questions_answered": int(metrics.get("questions_answered") or 0), "memory_resumed": "Y" if metrics.get("memory_resumed") else "N", "memory_reused": int(metrics.get("memory_reused") or 0),
           "stopped": "Y" if metrics.get("stopped") else "N", "feedback": None, "corrected": "N", "reasked": "N", "implicit": None,
           "thinking": (str(metrics.get("thinking") or "")[:8] or None), "memory": (str(metrics.get("memory") or "")[:8] or None)}
    if row["thinking"] == "off":                                 # v7.4: not checked -> no grade; the row still counts the answer
        grade = None
    else:
        grade, score = grade_of({**row, "stopped": bool(metrics.get("stopped")), "repaired": bool(metrics.get("repaired")), "corrected": False, "reasked": False})
    row["grade"] = grade
    row["findings"] = json.dumps(findings, default=str)[:60000]
    try:
        with db.app_conn() as conn:
            db.execute(conn, "INSERT INTO daa_evals (message_id, conversation_id, user_id, env_code, db_code, app_version, prompt_version, profile, coverage, sql_issues, "
                             "number_issues, contract_issues, visual_issues, blocking, critic_score, repaired, tool_calls, elapsed_sec, cost_usd, guard_blocked, budget_fit, "
                             "discover_hit, questions_asked, questions_answered, memory_resumed, memory_reused, stopped, grade, findings, thinking, memory) VALUES (:message_id, :conversation_id, "
                             ":user_id, :env_code, :db_code, :app_version, :prompt_version, :profile, :coverage, :sql_issues, :number_issues, :contract_issues, :visual_issues, "
                             ":blocking, :critic_score, :repaired, :tool_calls, :elapsed_sec, :cost_usd, :guard_blocked, :budget_fit, :discover_hit, :questions_asked, "
                             ":questions_answered, :memory_resumed, :memory_reused, :stopped, :grade, :findings, :thinking, :memory)",
                       {k: v for k, v in row.items() if k not in ("feedback", "corrected", "reasked", "implicit")})
    except Exception as exc:  # noqa: BLE001
        log.info("eval not recorded: %s", exc)
        return None
    return grade


def explain(ev: Dict[str, Any]) -> Dict[str, Any]:
    """v7.5: the grade as a list of its terms -- what cost points and why -- from the eval row (no recomputation of the
    findings; the stored counts are the ones the grade used)."""
    if not ev or not ev.get("grade"):
        return {"grade": None, "score": None, "terms": [], "note": "not checked (Thinking was off for this answer)"}
    m = {**ev, "stopped": ev.get("stopped") == "Y", "corrected": ev.get("corrected") == "Y", "reasked": ev.get("reasked") == "Y", "repaired": ev.get("repaired") == "Y"}
    terms: List[Dict[str, Any]] = []
    def t(label: str, points: float, why: str) -> None:
        if points:
            terms.append({"term": label, "points": round(points), "why": why})
    b = int(m.get("blocking") or 0); t("blocking findings", -25 * b, f"{b} blocking finding{'s' if b != 1 else ''} (25 each)")
    sq = int(m.get("sql_issues") or 0); t("SQL critic", -min(24, 8 * sq), f"{sq} SQL issue{'s' if sq != 1 else ''} (8 each, at most 24)")
    nm = int(m.get("number_issues") or 0); t("number critic", -min(30, 10 * nm), f"{nm} unsupported figure{'s' if nm != 1 else ''} (10 each, at most 30)")
    ct = int(m.get("contract_issues") or 0); t("contract critic", -min(15, 5 * ct), f"{ct} contract issue{'s' if ct != 1 else ''} (5 each, at most 15)")
    vi = int(m.get("visual_issues") or 0); t("visual critic", -min(15, 5 * vi), f"{vi} visual issue{'s' if vi != 1 else ''} (5 each, at most 15)")
    cov = m.get("coverage")
    if cov is not None and float(cov) < 1:
        t("coverage", -30 * (1 - float(cov)), f"{int(round(float(cov) * 100))}% of the asks delivered")
    gb = int(m.get("guard_blocked") or 0); t("guard", -min(15, 5 * gb), f"{gb} statement{'s' if gb != 1 else ''} rejected by the SQL guard")
    if m.get("stopped"):
        t("stopped", -20, "the run was stopped or left incomplete")
    if m.get("critic_score") is not None:
        t("model critic", -30 * (1 - float(m["critic_score"])), f"the model critic scored the answer {int(round(float(m['critic_score']) * 100))}%")
    fb = m.get("feedback")
    if fb is not None:
        t("your feedback", 10 if int(fb) > 0 else -30, "thumbs up" if int(fb) > 0 else "thumbs down")
    if m.get("corrected"):
        t("corrected", -30, "your next message corrected this answer")
    if m.get("reasked"):
        t("re-asked", -15, "you asked the same question again within the hour")
    if m.get("repaired"):
        t("repaired", 10, "the blocking findings were fixed in the repair run")
    score = 100 + sum(x["points"] for x in terms)
    return {"grade": m.get("grade"), "score": max(0, min(100, int(round(score)))), "terms": terms,
            "scale": "A 85+, B 70+, C 50+, D below", "disputed": sum(1 for f in (ev.get("findings") or []) if isinstance(f, dict) and f.get("disputed"))}


def dispute_finding(message_id: int, code: str, text: str = "") -> Optional[Dict[str, Any]]:
    """v7.5: the person says a finding is wrong. The finding is marked disputed on the eval row, the issue counts are
    recomputed without it, and the grade follows. Returns the new counts and grade (None when there is no eval row)."""
    from . import critique
    try:
        with db.app_conn() as conn:
            row = db.fetch_one(conn, "SELECT findings, thinking FROM daa_evals WHERE message_id = :m", {"m": message_id})
            if not row:
                return None
            raw = row.get("findings")
            try:
                findings = json.loads(raw.read() if hasattr(raw, "read") else str(raw or "[]"))
            except ValueError:
                findings = []
            hit = 0
            for f in findings:
                if isinstance(f, dict) and f.get("code") == code and (not text or str(f.get("text", ""))[:60] == text[:60]) and not f.get("disputed"):
                    f["disputed"] = True
                    hit += 1
                    if text:
                        break
            if not hit:
                return {"disputed": 0}
            live = [f for f in findings if isinstance(f, dict) and not f.get("disputed")]
            c = critique.counts(live)
            db.execute(conn, "UPDATE daa_evals SET findings = :f, sql_issues = :s, number_issues = :n, contract_issues = :c, visual_issues = :v, blocking = :b, updated_at = SYSTIMESTAMP WHERE message_id = :m",
                       {"f": json.dumps(findings, default=str)[:60000], "s": c["sql"], "n": c["numbers"], "c": c["contract"], "v": c["visual"], "b": c["block"], "m": message_id})
            _recompute(conn, message_id)
            g = db.fetch_one(conn, "SELECT grade FROM daa_evals WHERE message_id = :m", {"m": message_id})
            return {"disputed": hit, "grade": (g or {}).get("grade"), "counts": c}
    except Exception as exc:  # noqa: BLE001
        log.info("dispute not applied: %s", exc)
        return None


def get(message_id: int) -> Optional[Dict[str, Any]]:
    try:
        with db.app_conn() as conn:
            row = db.fetch_one(conn, "SELECT * FROM daa_evals WHERE message_id = :m", {"m": message_id})
    except Exception as exc:  # noqa: BLE001
        log.info("eval unavailable: %s", exc)
        return None
    if not row:
        return None
    raw = row.get("findings")
    try:
        row["findings"] = json.loads(raw.read() if hasattr(raw, "read") else str(raw or "[]"))
    except ValueError:
        row["findings"] = []
    for k in ("created_at", "updated_at"):
        if row.get(k) is not None:
            row[k] = str(row[k])[:19]
    return row


def for_conversation(conversation_id: int) -> Dict[int, Dict[str, Any]]:
    """{message_id: {grade, blocking, warn, info, repaired, findings}} for the answers of a conversation (one query)."""
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT message_id, grade, blocking, sql_issues, number_issues, contract_issues, visual_issues, critic_score, repaired, feedback, corrected, findings, thinking, memory "
                                      "FROM daa_evals WHERE conversation_id = :c", {"c": conversation_id})
    except Exception as exc:  # noqa: BLE001
        log.info("evals unavailable: %s", exc)
        return {}
    out = {}
    for r in rows:
        raw = r.get("findings")
        try:
            f = json.loads(raw.read() if hasattr(raw, "read") else str(raw or "[]"))
        except ValueError:
            f = []
        out[int(r["message_id"])] = {"grade": r.get("grade"), "blocking": int(r.get("blocking") or 0), "repaired": r.get("repaired") == "Y", "critic_score": r.get("critic_score"),
                                     "corrected": r.get("corrected") == "Y", "findings": f, "thinking": r.get("thinking"), "memory": r.get("memory")}
    return out


def _recompute(conn: Any, message_id: int) -> None:
    row = db.fetch_one(conn, "SELECT blocking, sql_issues, number_issues, contract_issues, visual_issues, coverage, guard_blocked, stopped, critic_score, feedback, corrected, reasked, repaired, thinking "
                             "FROM daa_evals WHERE message_id = :m", {"m": message_id})
    if not row:
        return
    if row.get("thinking") == "off":                                 # v7.4: the thumbs and the implicit signals are kept, but an unchecked answer stays ungraded
        g = None
    else:
        g, _ = grade_of({**row, "stopped": row.get("stopped") == "Y", "corrected": row.get("corrected") == "Y", "reasked": row.get("reasked") == "Y", "repaired": row.get("repaired") == "Y"})
    implicit = 1.0
    if row.get("corrected") == "Y":
        implicit = 0.0
    elif row.get("reasked") == "Y":
        implicit = 0.3
    elif row.get("stopped") == "Y":
        implicit = 0.5
    db.execute(conn, "UPDATE daa_evals SET grade = :g, implicit = :i, updated_at = SYSTIMESTAMP WHERE message_id = :m", {"g": g, "i": implicit, "m": message_id})


def set_feedback(message_id: int, rating: int) -> Optional[str]:
    """The thumbs: stored on the eval row, the grade recomputed. Returns the new grade (None when no eval row)."""
    try:
        with db.app_conn() as conn:
            n = db.execute(conn, "UPDATE daa_evals SET feedback = :r WHERE message_id = :m", {"r": int(rating), "m": message_id})
            if not n:
                return None
            _recompute(conn, message_id)
            row = db.fetch_one(conn, "SELECT grade FROM daa_evals WHERE message_id = :m", {"m": message_id})
            return row["grade"] if row else None
    except Exception as exc:  # noqa: BLE001
        log.info("feedback not applied to the eval: %s", exc)
        return None


def implicit_from_next(conversation_id: int, question: str, prev_question: Optional[str] = None) -> Dict[str, Any]:
    """Called when a new question arrives: grade the previous answer of the conversation from what the person wrote.
    corrected: the message starts like a correction; reasked: same fingerprint as the previous question within an hour."""
    out = {"corrected": False, "reasked": False, "message_id": None}
    try:
        with db.app_conn() as conn:
            prev = db.fetch_one(conn, "SELECT message_id, created_at FROM (SELECT message_id, created_at FROM daa_messages WHERE conversation_id = :c AND role = 'assistant' "
                                      "ORDER BY message_id DESC) WHERE ROWNUM = 1", {"c": conversation_id})
            if not prev:
                return out
            mid = int(prev["message_id"])
            out["message_id"] = mid
            corrected = bool(CORRECTION.search(question or ""))
            reasked = False
            if prev_question:
                from . import knowledge
                a, b = knowledge.question_fingerprint(question), knowledge.question_fingerprint(prev_question)
                reasked = bool(a) and a == b
                if reasked:                                 # v7.5: "within an hour", as documented -- a monthly re-run is not a complaint
                    try:
                        import datetime as _dt
                        ts = prev.get("created_at")
                        when = ts if isinstance(ts, _dt.datetime) else _dt.datetime.fromisoformat(str(ts)[:19])
                        reasked = (_dt.datetime.now() - when).total_seconds() <= 3600
                    except Exception:  # noqa: BLE001
                        pass
            if corrected or reasked:
                n = db.execute(conn, "UPDATE daa_evals SET corrected = CASE WHEN :c = 1 THEN 'Y' ELSE corrected END, reasked = CASE WHEN :r = 1 THEN 'Y' ELSE reasked END "
                                     "WHERE message_id = :m", {"c": 1 if corrected else 0, "r": 1 if reasked else 0, "m": mid})
                if n:
                    _recompute(conn, mid)
                out["corrected"], out["reasked"] = corrected, reasked
    except Exception as exc:  # noqa: BLE001
        log.info("implicit signal not applied: %s", exc)
    return out


def last_user_question(conversation_id: int) -> Optional[str]:
    try:
        with db.app_conn() as conn:
            row = db.fetch_one(conn, "SELECT content FROM (SELECT content, message_id FROM daa_messages WHERE conversation_id = :c AND role = 'user' ORDER BY message_id DESC) WHERE ROWNUM = 1",
                               {"c": conversation_id})
        if row and row.get("content") is not None:
            c = row["content"]
            return str(c.read() if hasattr(c, "read") else c)[:4000]
    except Exception as exc:  # noqa: BLE001
        log.info("previous question unavailable: %s", exc)
    return None


# --------------------------------------------------------------------------- #
# links and blame
# --------------------------------------------------------------------------- #

def link(pairs: Iterable[Tuple[str, int, str, int, str]]) -> int:
    n = 0
    try:
        with db.app_conn() as conn:
            for fk, fid, tk, tid, rel in pairs:
                if fid is None or tid is None:
                    continue
                try:
                    db.execute(conn, "INSERT INTO daa_links (from_kind, from_id, to_kind, to_id, rel) VALUES (:fk, :fi, :tk, :ti, :r)",
                               {"fk": fk[:12], "fi": int(fid), "tk": tk[:12], "ti": int(tid), "r": rel[:20]})
                    n += 1
                except Exception:  # noqa: BLE001   duplicate edge: fine
                    pass
    except Exception as exc:  # noqa: BLE001
        log.info("links not written: %s", exc)
    return n


def links_of(kind: str, ident: int) -> List[Dict[str, Any]]:
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT from_kind, from_id, to_kind, to_id, rel FROM daa_links WHERE (from_kind = :k AND from_id = :i) OR (to_kind = :k AND to_id = :i)", {"k": kind, "i": ident})
        return [{k: (int(v) if k.endswith("_id") else v) for k, v in r.items()} for r in rows]
    except Exception as exc:  # noqa: BLE001
        log.info("links unavailable: %s", exc)
        return []


def blame(findings: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    """Findings by the engine that owns them (the scorecard's 'where the problems come from')."""
    from . import critique
    out: Dict[str, int] = defaultdict(int)
    for f in findings:
        if f.get("fixed"):
            continue
        code = f.get("code", "")
        if f["critic"] == "sql":
            eng = "discovery" if code in ("decided_date_column_unused", "grain_mismatch", "advice") else ("memory" if code.startswith("decided_") else "agent")
        elif f["critic"] == "visual":
            eng = "presentation"
        elif f["critic"] == "contract":
            eng = "communication" if code in ("ask_heading_missing", "reading_missing", "assumptions_missing") else ("curation" if code == "ask_missing" else "agent")
        else:
            eng = critique.ENGINE_OF.get(f["critic"], "agent").split(" ")[0]
        out[eng] += 1
    return dict(out)


# --------------------------------------------------------------------------- #
# scorecard
# --------------------------------------------------------------------------- #

def scorecard(days: int = 30, env: Optional[str] = None, dbc: Optional[str] = None) -> Dict[str, Any]:
    """Everything the admin page shows, from DAA_EVALS (one scan over the window) plus a few joins."""
    days = max(1, min(int(days or 30), 365))
    # v7.5: the regression harness's throw-away conversations ("[eval ...]") are not the office's answers
    where = "created_at > SYSTIMESTAMP - :d AND conversation_id NOT IN (SELECT conversation_id FROM daa_conversations WHERE title LIKE '[eval%')"
    params: Dict[str, Any] = {"d": days}
    if env and dbc:
        where += " AND env_code = :e AND db_code = :b"
        params.update({"e": env, "b": dbc})
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, f"SELECT message_id, env_code, db_code, prompt_version, profile, coverage, sql_issues, number_issues, contract_issues, visual_issues, blocking, "
                                      f"critic_score, repaired, tool_calls, elapsed_sec, cost_usd, guard_blocked, budget_fit, discover_hit, questions_asked, questions_answered, "
                                      f"memory_resumed, memory_reused, stopped, feedback, corrected, reasked, grade, findings, thinking, memory FROM daa_evals WHERE {where}", params)
            runs = db.fetch_all(conn, "SELECT run_id, kind, status, env_code, db_code, cases, passed, failed, skipped, cost_usd, started_at, finished_at, app_version, prompt_version "
                                      "FROM daa_eval_runs ORDER BY run_id DESC FETCH FIRST 10 ROWS ONLY")
            cases = db.fetch_one(conn, "SELECT SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END) AS active, SUM(CASE WHEN status = 'retired' THEN 1 ELSE 0 END) AS retired FROM daa_eval_cases")
    except Exception as exc:  # noqa: BLE001
        return {"error": f"evaluation tables not available: {str(exc)[:160]}", "answers": 0}
    n = len(rows)
    if not n:
        return {"days": days, "answers": 0, "grades": {}, "engines": {}, "by_prompt_version": [], "by_target": [], "by_mode": [], "blame": {}, "runs": _runs_out(runs), "cases": cases or {}}
    grades: Dict[str, int] = defaultdict(int)
    blame_all: Dict[str, int] = defaultdict(int)
    codes_all: Dict[str, int] = defaultdict(int)                     # v7.5: which finding codes dominate (critic noise shows here)
    disputed_all: Dict[str, int] = defaultdict(int)                  # v7.5: ... and which ones people called wrong
    by_pv: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_tg: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_mode: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    from . import critique
    for r in rows:
        grades[r.get("grade") or ("not checked" if r.get("thinking") == "off" else "?")] += 1
        by_pv[str(r.get("prompt_version") or "?")].append(r)
        by_tg[f"{r.get('env_code')}/{r.get('db_code')}"].append(r)
        by_mode[f"{r.get('thinking') or 'check'}/{r.get('memory') or 'learn'}"].append(r)
        raw = r.get("findings")
        try:
            f = json.loads(raw.read() if hasattr(raw, "read") else str(raw or "[]"))
        except ValueError:
            f = []
        for k, v in blame(f).items():
            blame_all[k] += v
        for x in f if isinstance(f, list) else []:
            if isinstance(x, dict) and x.get("code") and not x.get("fixed"):
                codes_all[f"{x.get('critic', '?')}:{x['code']}"] += 1
                if x.get("disputed"):
                    disputed_all[f"{x.get('critic', '?')}:{x['code']}"] += 1
    def agg(rs: List[Dict[str, Any]]) -> Dict[str, Any]:
        m = len(rs)
        def mean(key: str, only_present: bool = True) -> Optional[float]:
            vals = [float(r[key]) for r in rs if r.get(key) is not None]
            return round(sum(vals) / len(vals), 3) if vals else None
        def rate(key: str, yes: str = "Y") -> float:
            return round(sum(1 for r in rs if r.get(key) == yes) / m, 3)
        disc = [int(r["discover_hit"]) for r in rs if r.get("discover_hit") is not None]
        fb_up = sum(1 for r in rs if r.get("feedback") == 1); fb_down = sum(1 for r in rs if r.get("feedback") == -1)
        graded = [r for r in rs if r.get("grade")]
        chk = [r for r in rs if r.get("thinking") != "off"] or rs        # v7.5: issue rates over the answers that were checked
        c = len(chk)
        return {"answers": m, "graded": len(graded), "checked": len(chk) if any(r.get("thinking") != "off" for r in rs) else 0, "grade_a_rate": (round(sum(1 for r in graded if r.get("grade") == "A") / len(graded), 3) if graded else None), "mean_coverage": mean("coverage"),
                "sql_issues_per_answer": round(sum(int(r.get("sql_issues") or 0) for r in chk) / c, 2), "number_issues_per_answer": round(sum(int(r.get("number_issues") or 0) for r in chk) / c, 2),
                "contract_issues_per_answer": round(sum(int(r.get("contract_issues") or 0) for r in chk) / c, 2), "visual_issues_per_answer": round(sum(int(r.get("visual_issues") or 0) for r in chk) / c, 2),
                "blocking_rate": round(sum(1 for r in chk if int(r.get("blocking") or 0) > 0) / c, 3), "repaired_rate": rate("repaired"), "critic_mean": mean("critic_score"),
                "discover_hit_rate": (round(sum(disc) / len(disc), 3) if disc else None), "discover_called_rate": round(len(disc) / m, 3),
                "questions_per_answer": round(sum(int(r.get("questions_asked") or 0) for r in rs) / m, 2),
                "questions_answered_rate": (round(sum(int(r.get("questions_answered") or 0) for r in rs) / max(1, sum(int(r.get("questions_asked") or 0) for r in rs)), 3) if any(int(r.get("questions_asked") or 0) for r in rs) else None),
                "guard_blocked_per_100": round(100 * sum(int(r.get("guard_blocked") or 0) for r in rs) / m, 1), "budget_fit_mean": mean("budget_fit"),
                "overrun_rate": round(sum(1 for r in rs if r.get("budget_fit") is not None and float(r["budget_fit"]) > 1.0) / m, 3),
                "memory_resumed": sum(1 for r in rs if r.get("memory_resumed") == "Y"), "memory_reused_per_answer": round(sum(int(r.get("memory_reused") or 0) for r in rs) / m, 2),
                "stopped_rate": rate("stopped"), "corrected_rate": rate("corrected"), "reasked_rate": rate("reasked"),
                "feedback_up": fb_up, "feedback_down": fb_down, "cost_mean": mean("cost_usd"), "elapsed_mean": mean("elapsed_sec"), "tool_calls_mean": mean("tool_calls")}
    overall = agg(rows)
    return {"days": days, "answers": n, "grades": dict(grades), "engines": overall, "blame": dict(blame_all),
            "codes": [{"code": k, "count": v, "disputed": disputed_all.get(k, 0)} for k, v in sorted(codes_all.items(), key=lambda kv: -kv[1])[:20]],
            "by_prompt_version": [{"prompt_version": pv, **agg(rs)} for pv, rs in sorted(by_pv.items(), key=lambda kv: -len(kv[1]))[:8]],
            "by_target": [{"target": tg, **agg(rs)} for tg, rs in sorted(by_tg.items())],
            "by_mode": [{"mode": md, "thinking": md.split("/")[0], "memory": md.split("/")[1], **agg(rs)} for md, rs in sorted(by_mode.items(), key=lambda kv: -len(kv[1]))],
            "runs": _runs_out(runs), "cases": {k: int(v or 0) for k, v in (cases or {}).items()}}


def _runs_out(runs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{**r, "started_at": str(r.get("started_at"))[:19], "finished_at": (str(r.get("finished_at"))[:19] if r.get("finished_at") else None)} for r in runs]


# --------------------------------------------------------------------------- #
# golden cases
# --------------------------------------------------------------------------- #

def expected_from(question: str, answer: str, sqls: List[Dict[str, Any]], artifacts: Dict[str, Any], decisions: List[Dict[str, Any]], target: TargetConfig) -> Dict[str, Any]:
    """What a good answer looked like, in shape: tables, SQL fingerprints, artifact kinds, key figures, decisions."""
    from . import critique, knowledge, queries, sqlintel
    tables: List[str] = []
    fps: List[str] = []
    for q in sqls:
        if q.get("status") not in (None, "OK") or not q.get("sql"):
            continue
        try:
            for s in sqlintel.lineage(str(q["sql"])).get("sources") or []:
                t = knowledge._norm_table(target, s)
                if t and t not in tables:
                    tables.append(t)
        except Exception:  # noqa: BLE001
            pass
        fps.append(queries.sql_fingerprint(str(q["sql"])))
    figures = [n["value"] for n in critique.numbers_in(answer)][:10]
    kinds = {"charts": int(artifacts.get("charts") or 0), "files": sorted({str(f.get("kind") or "").lower() for f in artifacts.get("files") or [] if f.get("kind")}),
             "dashboards": len(artifacts.get("dashboards") or []), "reports": len(artifacts.get("reports") or []), "diagrams": int(artifacts.get("diagrams") or 0)}
    return {"v": 1, "tables": tables[:12], "sql_fingerprints": list(dict.fromkeys(fps))[:12], "artifacts": kinds, "figures": figures,
            "decisions": [{"k": d["k"], "v": d["v"]} for d in decisions if not d.get("stale")][:10], "answer_head": re.sub(r"\s+", " ", answer or "")[:300]}


def promote(message_id: int, user_id: int, origin: str = "auto") -> Optional[int]:
    """Make the answer a golden case (idempotent per target + question fingerprint). Returns the case id."""
    from . import knowledge, memory, queries, sqlintel
    try:
        with db.app_conn() as conn:
            msg = db.fetch_one(conn, "SELECT m.conversation_id, m.user_id, m.env_code, m.db_code, m.content, m.message_id FROM daa_messages m WHERE m.message_id = :m AND m.role = 'assistant'", {"m": message_id})
            if not msg or int(msg["user_id"]) != user_id:
                return None
            q = db.fetch_one(conn, "SELECT content FROM (SELECT content, message_id FROM daa_messages WHERE conversation_id = :c AND role = 'user' AND message_id < :m ORDER BY message_id DESC) WHERE ROWNUM = 1",
                             {"c": msg["conversation_id"], "m": message_id})
            if not q:
                return None
            question = str(q["content"].read() if hasattr(q["content"], "read") else q["content"])
            links = db.fetch_all(conn, "SELECT to_id FROM daa_links WHERE from_kind = 'message' AND from_id = :m AND to_kind = 'query' AND rel = 'ran'", {"m": message_id})
            qids = [int(r["to_id"]) for r in links]
            sqls = db.fetch_all(conn, "SELECT query_id, sql_text, status FROM daa_query_log WHERE query_id IN (" + ", ".join(f":q{i}" for i in range(len(qids))) + ")",
                                {f"q{i}": v for i, v in enumerate(qids)}) if qids else []
        target = get_config().target(msg["env_code"], msg["db_code"])
        content = str(msg["content"].read() if hasattr(msg["content"], "read") else msg["content"])
        try:
            blocks = json.loads(content)
        except ValueError:
            blocks = [{"type": "text", "text": content}]
        answer = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
        artifacts = {"charts": sum(1 for b in blocks if b.get("type") == "chart"), "files": [b["file"] for b in blocks if b.get("type") == "file"],
                     "dashboards": [b for b in blocks if b.get("type") == "dashboard"], "reports": [b for b in blocks if b.get("type") == "report"], "diagrams": sum(1 for b in blocks if b.get("type") == "diagram")}
        decisions = memory.active_decisions(user_id, int(msg["conversation_id"]), target)
        expected = expected_from(question, answer, [{"sql": (s["sql_text"].read() if hasattr(s["sql_text"], "read") else s["sql_text"]), "status": s["status"]} for s in sqls], artifacts, decisions, target)
        fp = knowledge.question_fingerprint(question)
        if not fp or len(fp.split()) < 2:
            return None
        with db.app_conn() as conn:
            row = db.fetch_one(conn, "SELECT case_id FROM daa_eval_cases WHERE env_code = :e AND db_code = :d AND fingerprint = :f", {"e": target.env, "d": target.db, "f": fp})
            if row:
                db.execute(conn, "UPDATE daa_eval_cases SET expected = :x, source_message_id = :m, status = 'active', retired_why = NULL, origin = :o WHERE case_id = :i",
                           {"x": json.dumps(expected, default=str), "m": message_id, "o": origin, "i": row["case_id"]})
                cid = int(row["case_id"])
            else:
                cid = db.insert_returning_id(conn, "INSERT INTO daa_eval_cases (env_code, db_code, user_id, question, fingerprint, source_message_id, expected, origin) "
                                                   "VALUES (:e, :d, :u, :q, :f, :m, :x, :o)",
                                             {"e": target.env, "d": target.db, "u": user_id, "q": question[:4000], "f": fp, "m": message_id, "x": json.dumps(expected, default=str), "o": origin}, "case_id")
        link([("message", message_id, "case", cid, "promoted")])
        return cid
    except Exception as exc:  # noqa: BLE001
        log.info("case not promoted: %s", exc)
        return None


def maybe_promote(message_id: int, user_id: int) -> Optional[int]:
    """Auto-promotion rule: thumbs-up AND grade A AND no blocking/warn findings AND at least one query ran."""
    ev = get(message_id)
    if not ev or ev.get("grade") != "A" or ev.get("feedback") != 1 or int(ev.get("blocking") or 0):
        return None
    if any(f.get("severity") == "warn" and not f.get("fixed") for f in ev.get("findings") or []):
        return None
    if not any(l["to_kind"] == "query" for l in links_of("message", message_id)):
        return None
    return promote(message_id, user_id, "auto")


def list_cases(env: Optional[str] = None, dbc: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT case_id, env_code, db_code, user_id, question, origin, status, retired_why, last_result, last_run_id, last_run_at, created_at FROM daa_eval_cases "
                                      + (" WHERE env_code = :e AND db_code = :d" if env and dbc else "") + " ORDER BY case_id DESC FETCH FIRST :n ROWS ONLY",
                                {**({"e": env, "d": dbc} if env and dbc else {}), "n": limit})
        return [{**r, "question": str(r.get("question") or "")[:300], "last_run_at": (str(r["last_run_at"])[:19] if r.get("last_run_at") else None), "created_at": str(r.get("created_at"))[:19]} for r in rows]
    except Exception as exc:  # noqa: BLE001
        log.info("cases unavailable: %s", exc)
        return []


def retire(case_id: int, why: str) -> int:
    try:
        with db.app_conn() as conn:
            return db.execute(conn, "UPDATE daa_eval_cases SET status = 'retired', retired_why = :w WHERE case_id = :i", {"w": why[:200], "i": case_id})
    except Exception as exc:  # noqa: BLE001
        log.info("case not retired: %s", exc)
        return 0


def retire_stale_cases(target: TargetConfig) -> int:
    """A case whose tables left the catalog is retired automatically (never run against a changed database)."""
    try:
        from . import catalog
        cat = catalog.get(target)
    except Exception:  # noqa: BLE001
        cat = None
    if not cat:
        return 0
    have = {f"{t['schema']}.{t['table']}".upper() for t in cat.get("tables", [])}
    n = 0
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT case_id, expected FROM daa_eval_cases WHERE env_code = :e AND db_code = :d AND status = 'active'", {"e": target.env, "d": target.db})
        for r in rows:
            raw = r["expected"]
            try:
                exp = json.loads(raw.read() if hasattr(raw, "read") else str(raw))
            except ValueError:
                continue
            gone = [t for t in exp.get("tables") or [] if t.upper() not in have]
            if gone and exp.get("tables") and len(gone) == len(exp["tables"]):
                n += retire(int(r["case_id"]), "tables no longer in the catalog: " + ", ".join(gone[:3]))
    except Exception as exc:  # noqa: BLE001
        log.info("stale-case check skipped: %s", exc)
    return n


def compare(expected: Dict[str, Any], actual: Dict[str, Any]) -> Dict[str, Any]:
    """Shape comparison (data moves, so figures are not compared raw): tables overlap >= 0.5, every expected artifact kind
    present, no blocking findings, coverage not lower. Figures: informational -- how many of the expected key figures
    appear in the new answer."""
    et = {t.upper() for t in expected.get("tables") or []}
    at = {t.upper() for t in actual.get("tables") or []}
    jac = (len(et & at) / len(et | at)) if (et | at) else 1.0
    checks = {"tables": jac >= 0.5 or not et, "tables_jaccard": round(jac, 2)}
    ea, aa = expected.get("artifacts") or {}, actual.get("artifacts") or {}
    checks["charts"] = int(aa.get("charts") or 0) >= min(1, int(ea.get("charts") or 0))
    checks["files"] = set(ea.get("files") or []) <= set(aa.get("files") or [])
    checks["dashboards"] = int(aa.get("dashboards") or 0) >= min(1, int(ea.get("dashboards") or 0))
    checks["reports"] = int(aa.get("reports") or 0) >= min(1, int(ea.get("reports") or 0))
    checks["no_blocking"] = int(actual.get("blocking") or 0) == 0
    checks["coverage"] = actual.get("coverage") is None or float(actual["coverage"]) >= 0.99
    ef = expected.get("figures") or []
    af = actual.get("figures") or []
    hit = sum(1 for x in ef if any(abs(float(x) - float(y)) <= max(abs(float(x)) * 0.02, 0.5) for y in af))
    checks["figures_matched"] = f"{hit}/{len(ef)}"
    passed = all(v for k, v in checks.items() if isinstance(v, bool))
    return {"pass": passed, "checks": checks}


# --------------------------------------------------------------------------- #
# manual regression runs (started by an admin; never on a schedule)
# --------------------------------------------------------------------------- #

_RUNNING: Dict[str, Any] = {"thread": None, "run_id": None, "stop": False, "progress": {}}
_LOCK = threading.Lock()


def run_status() -> Dict[str, Any]:
    t = _RUNNING.get("thread")
    return {"running": bool(t and t.is_alive()), "run_id": _RUNNING.get("run_id"), "progress": dict(_RUNNING.get("progress") or {})}


def stop_run() -> bool:
    _RUNNING["stop"] = True
    return run_status()["running"]


def start_run(user_id: int, env: str, dbc: str, case_ids: Optional[List[int]] = None, max_cost_usd: Optional[float] = None, max_cases: Optional[int] = None) -> Dict[str, Any]:
    """Start the regression in a background thread on the caller's seat. One run at a time."""
    with _LOCK:
        if run_status()["running"]:
            return {"error": "a regression run is already in progress", **run_status()}
        s = get_config().settings
        target = get_config().target(env, dbc)
        retire_stale_cases(target)
        cases = [c for c in list_cases(env, dbc) if c["status"] == "active" and (not case_ids or int(c["case_id"]) in set(case_ids))]
        cases = cases[: int(max_cases or s.eval_max_cases)]
        if not cases:
            return {"error": "no active cases for this target"}
        try:
            with db.app_conn() as conn:
                from . import __version__, context
                run_id = db.insert_returning_id(conn, "INSERT INTO daa_eval_runs (started_by, kind, env_code, db_code, app_version, prompt_version, cases) VALUES (:u, 'manual', :e, :d, :v, :p, :n)",
                                                {"u": user_id, "e": env, "d": dbc, "v": __version__, "p": context.prompt_version(), "n": len(cases)}, "run_id")
        except Exception as exc:  # noqa: BLE001
            return {"error": f"could not record the run: {str(exc)[:160]}"}
        _RUNNING.update({"run_id": run_id, "stop": False, "progress": {"done": 0, "total": len(cases), "passed": 0, "failed": 0, "skipped": 0, "cost_usd": 0.0, "current": None}})
        t = threading.Thread(target=_run_cases, args=(run_id, user_id, target, cases, float(max_cost_usd or s.eval_max_cost_usd)), name=f"eval-run-{run_id}", daemon=True)
        _RUNNING["thread"] = t
        t.start()
        return {"ok": True, "run_id": run_id, "cases": len(cases)}


def _run_cases(run_id: int, user_id: int, target: TargetConfig, cases: List[Dict[str, Any]], max_cost: float) -> None:
    from . import claude_runner
    results: List[Dict[str, Any]] = []
    cost = 0.0
    status = "done"
    p = _RUNNING["progress"]
    for c in cases:
        if _RUNNING.get("stop"):
            status = "stopped"; break
        if cost >= max_cost:
            status = "stopped"
            results.append({"case_id": c["case_id"], "result": "skipped", "why": f"cost ceiling ${max_cost:.2f} reached"}); p["skipped"] += 1
            continue
        p["current"] = c["case_id"]
        try:
            with db.app_conn() as conn:
                row = db.fetch_one(conn, "SELECT question, expected FROM daa_eval_cases WHERE case_id = :i", {"i": c["case_id"]})
                raw = row["expected"]
                expected = json.loads(raw.read() if hasattr(raw, "read") else str(raw))
                question = str(row["question"].read() if hasattr(row["question"], "read") else row["question"])
                conv_id = db.insert_returning_id(conn, "INSERT INTO daa_conversations (user_id, env_code, db_code, title) VALUES (:u, :e, :d, :t)",
                                                 {"u": user_id, "e": target.env, "d": target.db, "t": f"[eval {run_id}] {question[:60]}"}, "conversation_id")
            done: Optional[Dict[str, Any]] = None
            # v7.5: regression runs are pinned to Check / Use so the admin's own mode defaults cannot change what a case measures
            for ev in claude_runner.run_question(user_id, conv_id, target, question, None, modes={"thinking": "check", "memory": "use"}):
                if ev.get("type") == "done":
                    done = ev
                elif ev.get("type") == "error" and done is None:
                    done = {"error": ev.get("text")}
            if not done or done.get("error"):
                results.append({"case_id": c["case_id"], "result": "fail", "why": (done or {}).get("error") or "no answer"}); p["failed"] += 1
                _mark_case(c["case_id"], "fail", run_id)
            else:
                cost += float(done.get("cost_usd") or 0)
                p["cost_usd"] = round(cost, 4)
                actual = actual_of(int(done["message_id"]), target)
                cmp = compare(expected, actual)
                res = "pass" if cmp["pass"] else "fail"
                results.append({"case_id": c["case_id"], "result": res, "checks": cmp["checks"], "message_id": done["message_id"], "grade": actual.get("grade"), "cost_usd": done.get("cost_usd")})
                p["passed" if cmp["pass"] else "failed"] += 1
                _mark_case(c["case_id"], res, run_id)
            # the throw-away conversation goes; its eval row and trace were already captured in results
            try:
                from . import main as _main
                _main._delete_conversation(conv_id, user_id)
            except Exception as exc:  # noqa: BLE001
                log.info("eval conversation not deleted: %s", exc)
        except Exception as exc:  # noqa: BLE001
            log.exception("eval case failed")
            results.append({"case_id": c["case_id"], "result": "fail", "why": f"{type(exc).__name__}: {str(exc)[:160]}"}); p["failed"] += 1
        p["done"] += 1
    try:
        with db.app_conn() as conn:
            db.execute(conn, "UPDATE daa_eval_runs SET status = :s, passed = :p, failed = :f, skipped = :k, cost_usd = :c, finished_at = SYSTIMESTAMP, summary = :m WHERE run_id = :r",
                       {"s": status, "p": p["passed"], "f": p["failed"], "k": p["skipped"], "c": round(cost, 4), "m": json.dumps({"results": results}, default=str)[:60000], "r": run_id})
    except Exception as exc:  # noqa: BLE001
        log.info("eval run not closed: %s", exc)
    p["current"] = None


def _mark_case(case_id: int, result: str, run_id: int) -> None:
    try:
        with db.app_conn() as conn:
            db.execute(conn, "UPDATE daa_eval_cases SET last_result = :r, last_run_id = :i, last_run_at = SYSTIMESTAMP WHERE case_id = :c", {"r": result, "i": run_id, "c": case_id})
    except Exception as exc:  # noqa: BLE001
        log.info("case result not recorded: %s", exc)


def actual_of(message_id: int, target: TargetConfig) -> Dict[str, Any]:
    """The shape of an answer that just ran (from its eval row, links and content), for compare()."""
    from . import critique, knowledge, sqlintel
    ev = get(message_id) or {}
    out: Dict[str, Any] = {"grade": ev.get("grade"), "blocking": ev.get("blocking"), "coverage": ev.get("coverage"), "tables": [], "artifacts": {}, "figures": []}
    try:
        with db.app_conn() as conn:
            msg = db.fetch_one(conn, "SELECT content FROM daa_messages WHERE message_id = :m", {"m": message_id})
            qids = [int(r["to_id"]) for r in db.fetch_all(conn, "SELECT to_id FROM daa_links WHERE from_kind = 'message' AND from_id = :m AND to_kind = 'query'", {"m": message_id})]
            sqls = db.fetch_all(conn, "SELECT sql_text, status FROM daa_query_log WHERE query_id IN (" + ", ".join(f":q{i}" for i in range(len(qids))) + ")", {f"q{i}": v for i, v in enumerate(qids)}) if qids else []
        for s in sqls:
            if s["status"] != "OK":
                continue
            txt = s["sql_text"].read() if hasattr(s["sql_text"], "read") else s["sql_text"]
            for src in sqlintel.lineage(str(txt)).get("sources") or []:
                t = knowledge._norm_table(target, src)
                if t and t not in out["tables"]:
                    out["tables"].append(t)
        content = str(msg["content"].read() if hasattr(msg["content"], "read") else msg["content"]) if msg else ""
        try:
            blocks = json.loads(content)
        except ValueError:
            blocks = [{"type": "text", "text": content}]
        answer = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
        out["figures"] = [n["value"] for n in critique.numbers_in(answer)][:30]
        out["artifacts"] = {"charts": sum(1 for b in blocks if b.get("type") == "chart"), "files": sorted({str(b["file"].get("kind") or "").lower() for b in blocks if b.get("type") == "file" and b.get("file")}),
                            "dashboards": sum(1 for b in blocks if b.get("type") == "dashboard"), "reports": sum(1 for b in blocks if b.get("type") == "report"), "diagrams": sum(1 for b in blocks if b.get("type") == "diagram")}
    except Exception as exc:  # noqa: BLE001
        log.info("actual shape incomplete: %s", exc)
    return out


def record_replay(user_id: int, env: Optional[str], dbc: Optional[str], summary: Dict[str, Any]) -> Optional[int]:
    """A deterministic replay (scripts/replay.py) leaves a row too, so replays and manual runs sit in one history."""
    try:
        with db.app_conn() as conn:
            from . import __version__, context
            return db.insert_returning_id(conn, "INSERT INTO daa_eval_runs (started_by, kind, env_code, db_code, app_version, prompt_version, status, cases, passed, failed, finished_at, summary) "
                                                "VALUES (:u, 'replay', :e, :d, :v, :p, 'done', :n, :ok, :bad, SYSTIMESTAMP, :s)",
                                          {"u": user_id, "e": env, "d": dbc, "v": __version__, "p": context.prompt_version(), "n": int(summary.get("questions") or 0),
                                           "ok": int(summary.get("agree") or 0), "bad": int(summary.get("changed") or 0), "s": json.dumps(summary, default=str)[:60000]}, "run_id")
    except Exception as exc:  # noqa: BLE001
        log.info("replay not recorded: %s", exc)
        return None
