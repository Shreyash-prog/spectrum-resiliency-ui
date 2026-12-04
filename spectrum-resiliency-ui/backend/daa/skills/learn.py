"""
After a run: what the skill engine learns and proposes. All of it happens at the end of the run that just finished,
in the runner, and is shown with that answer; nothing runs later on its own.

  after_run(...)          when the run was a skill (or stack): the run record (grade, cost, steps done) per skill;
                          patch proposals from the critique findings (a decided column not used, a truncated sample,
                          a missing date filter, an unmentioned cap) -> "change step N to ..."; when the run was a
                          plain question: a "save as skill" proposal when the person has asked this shape of question
                          three times, or when a multi-step answer got a thumbs-up (maybe_propose_on_feedback)
  accept(proposal)        apply it: save the draft as a skill, or write the patched step as a new version
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from ..config import TargetConfig
from . import author, model, store

log = logging.getLogger("daa.skills.learn")

RECUR_THRESHOLD = 3


def steps_done(asks: List[Dict[str, Any]], audit: Optional[Dict[str, Any]]) -> int:
    if not audit:
        return len(asks)
    bad = {r["ask"] for r in (audit.get("missing") or []) + (audit.get("partial") or [])}
    return sum(1 for a in asks if a["n"] not in bad)


# --------------------------------------------------------------------------- #
# v7.6: recipe fidelity -- did the run use the saved SQL?
# --------------------------------------------------------------------------- #
_SHAPE_LIT = re.compile(r"'(?:[^']|'')*'|\b\d+(?:\.\d+)?\b")
_SHAPE_WS = re.compile(r"\s+")
_SHAPE_COMMENT = re.compile(r"--[^\n]*|/\*.*?\*/", re.S)


def sql_shape(sql: str) -> str:
    """The statement with literals and numbers replaced by ?, comments dropped, whitespace and case normalised: two
    statements with the same shape are the same query asked with other values (which is what a recipe is)."""
    s = _SHAPE_COMMENT.sub(" ", sql or "")
    s = _SHAPE_LIT.sub("?", s)
    s = _SHAPE_WS.sub(" ", s).strip().rstrip(";").strip().upper()
    s = re.sub(r"\s*([(),=<>])\s*", r"\1", s)
    return s


def _tables_of(sql: str) -> set:
    from .. import sqlintel
    try:
        return {str(t).upper().split(".")[-1] for t in (sqlintel.lineage(sql).get("sources") or [])}
    except Exception:  # noqa: BLE001
        return set()


def recipe_fidelity(compiled: Dict[str, Any], sqls: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Per recipe of the compiled skill: ran as saved (same shape), rewritten (a query on the same tables ran instead),
    or skipped. `sqls` are the run's queries (status, sql). Returns totals and a per-step list; nothing is executed."""
    ok = [str(q.get("sql") or "") for q in sqls or [] if q.get("status") in (None, "OK") and re.match(r"^\s*(select|with)\b", str(q.get("sql") or ""), re.I)]
    ran = [{"sql": x, "shape": sql_shape(x), "tables": _tables_of(x), "taken": False} for x in ok]
    recipes = [(st.get("n"), i, str(r.get("sql") or "")) for st in compiled.get("steps") or [] for i, r in enumerate(st.get("recipes") or [])]
    result: Dict[Tuple[Any, int], Dict[str, Any]] = {}
    # pass 1: the same shape ran (the recipe as saved, whatever the values) -- each ran query answers for one recipe
    for n, i, sql in recipes:
        sh = sql_shape(sql)
        hit = next((q for q in ran if not q["taken"] and q["shape"] == sh), None)
        if hit:
            hit["taken"] = True
            result[(n, i)] = {"step": n, "recipe": i, "status": "ran"}
    # pass 2: a query on exactly the recipe's tables ran instead (rewritten); pass 3: on some of them
    for strict in (True, False):
        for n, i, sql in recipes:
            if (n, i) in result:
                continue
            want = _tables_of(sql)
            if not want:
                continue
            hit = next((q for q in ran if not q["taken"] and q["tables"] and (q["tables"] == want if strict else bool(q["tables"] & want))), None)
            if hit:
                hit["taken"] = True
                result[(n, i)] = {"step": n, "recipe": i, "status": "rewritten", "ran_sql": hit["sql"][:6000]}
    steps_out = [result.get((n, i)) or {"step": n, "recipe": i, "status": "skipped"} for n, i, _ in recipes]
    used = sum(1 for x in steps_out if x["status"] == "ran")
    rewritten = sum(1 for x in steps_out if x["status"] == "rewritten")
    total = len(steps_out)
    return {"recipes_total": total, "recipes_used": used, "recipes_rewritten": rewritten, "recipes_skipped": total - used - rewritten, "detail": steps_out}


def fidelity_text(fid: Dict[str, Any]) -> str:
    t = int(fid.get("recipes_total") or 0)
    if not t:
        return ""
    u, rw = int(fid.get("recipes_used") or 0), int(fid.get("recipes_rewritten") or 0)
    s = f"ran {u} of {t} saved recipe{'s' if t != 1 else ''} as saved"
    if rw:
        s += f", {rw} rewritten"
    sk = t - u - rw
    if sk:
        s += f", {sk} not run"
    return s


def recipe_patches(compiled: Dict[str, Any], fid: Dict[str, Any], grade: Optional[str]) -> List[Dict[str, Any]]:
    """When a good run (A/B) rewrote a recipe, propose replacing the saved SQL by what actually ran -- templatized
    with the run's inputs so the placeholders come back. The person accepts or dismisses; nothing changes on its own."""
    if grade not in ("A", "B") or compiled.get("kind") == "stack":
        return []
    from . import params as _params
    prm = compiled.get("params") or []
    values = compiled.get("values") or {}
    out = []
    seen = set()
    for d in fid.get("detail") or []:
        if d.get("status") != "rewritten" or not d.get("ran_sql"):
            continue
        key = (d["step"], d["recipe"])
        if key in seen:
            continue
        seen.add(key)
        try:
            new_sql = _params.templatize_sql(d["ran_sql"], prm, values)
        except Exception:  # noqa: BLE001
            new_sql = d["ran_sql"]
        # a replacement must still name every input the saved recipe named (else the skill silently loses an input)
        st = next((x for x in compiled.get("steps") or [] if x.get("n") == d["step"]), None)
        recs = (st or {}).get("recipes") or []
        saved = str((recs[d["recipe"]].get("template") or recs[d["recipe"]].get("sql") or "") if 0 <= d["recipe"] < len(recs) else "")
        old_ph = {ph.split(".")[0] for ph in model.placeholders(saved)}
        new_ph = {ph.split(".")[0] for ph in model.placeholders(new_sql)}
        if old_ph - new_ph:
            continue
        out.append({"skill_id": int(compiled["skill_id"]), "step": int(d["step"]), "recipe": int(d["recipe"]), "code": "recipe_rewritten", "to": new_sql[:6000],
                    "why": "the run wrote its own query for this step instead of the saved recipe; the answer graded " + str(grade),
                    "add": "replace the saved recipe with the query the run used"})
    return out[:3]


def after_run(user_id: int, conversation_id: int, target: TargetConfig, question: str, compiled: Optional[Dict[str, Any]], message_id: int, grade: Optional[str],
              cost_usd: Any, elapsed_sec: float, audit: Optional[Dict[str, Any]], findings: List[Dict[str, Any]], stopped: bool,
              sqls: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {"runs": [], "proposals": []}
    if compiled:
        asks = (compiled.get("work") or {}).get("asks") or []
        done = steps_done(asks, audit)
        stack_id = int(compiled["skill_id"]) if compiled.get("kind") == "stack" else None
        fid = recipe_fidelity(compiled, sqls or []) if sqls is not None else {}
        out["fidelity"] = {k: v for k, v in fid.items() if k != "detail"}
        out["fidelity_text"] = fidelity_text(fid)
        rec = {**(compiled.get("values") or {})}
        if fid.get("recipes_total"):
            rec["_recipes"] = {"used": fid["recipes_used"], "total": fid["recipes_total"], "rewritten": fid["recipes_rewritten"]}
        if stopped:
            rec["_stopped"] = True
        items = compiled.get("items") or []
        for it in items:
            own = [a for a in asks if a.get("skill_id") == it["skill_id"]]
            own_done = steps_done(own, audit)
            # v7.6 honest records: inside a stack the cost and time belong to the whole run; an item's row says so (NULL)
            # rather than claiming the whole amount for each skill
            it_cost = None if stack_id else cost_usd
            it_sec = None if stack_id else round(elapsed_sec)
            rid = store.record_run(int(it["skill_id"]), int(it.get("version") or compiled.get("version") or 1), user_id, conversation_id, message_id, rec, grade,
                                   it_cost, it_sec, len(own), own_done, stack_id=stack_id)
            out["runs"].append({"skill_id": it["skill_id"], "run_id": rid, "steps": len(own), "done": own_done})
        if stack_id:
            rid = store.record_run(stack_id, int(compiled.get("version") or 1), user_id, conversation_id, message_id, rec, grade, cost_usd, round(elapsed_sec), len(asks), done)
            out["runs"].append({"skill_id": stack_id, "run_id": rid, "steps": len(asks), "done": done})
        if not stopped:
            for p in patches_from_findings(compiled, findings, user_id) + recipe_patches(compiled, fid, grade):
                pid = store.add_proposal(user_id, "patch", message_id, p, skill_id=p["skill_id"])
                if pid:
                    out["proposals"].append({"proposal_id": pid, "kind": "patch", **p})
        return out
    # a plain question: propose saving it when it keeps coming back
    try:
        from .. import knowledge
        fp = knowledge.question_fingerprint(question)
        from ..config import get_config
        thr = int(getattr(get_config().settings, "skill_recurrence", RECUR_THRESHOLD) or RECUR_THRESHOLD)
        if fp and len(fp.split()) >= 3 and not stopped and grade in (None, "A", "B") and thr > 0 and not store.is_skill_question(message_id):
            n = store.recurrence(user_id, target, fp)
            if n >= thr and not _already_a_skill(user_id, target, question) and not store.has_pending_save(user_id, fp):
                draft = author.draft_from_run(message_id, user_id)
                if draft:
                    pid = store.add_proposal(user_id, "save", message_id, {"why": f"you have asked this {n} times", "draft": draft, "count": n, "fingerprint": fp})
                    if pid:
                        out["proposals"].append({"proposal_id": pid, "kind": "save", "why": f"you have asked this {n} times", "name": draft["name"], "steps": len(draft["steps"])})
    except Exception as exc:  # noqa: BLE001
        log.info("save proposal skipped: %s", exc)
    return out


def maybe_propose_on_feedback(user_id: int, message_id: int) -> Optional[Dict[str, Any]]:
    """A thumbs-up on a multi-step answer (several asks, or artifacts beyond text) is worth keeping as a skill."""
    try:
        if store.is_skill_question(message_id):
            return None
        draft = author.draft_from_run(message_id, user_id)
        if not draft or len(draft["steps"]) < 2:
            return None
        pid = store.add_proposal(user_id, "save", message_id, {"why": "you liked this multi-step answer", "draft": draft})
        return {"proposal_id": pid, "kind": "save", "why": "you liked this multi-step answer", "name": draft["name"], "steps": len(draft["steps"])} if pid else None
    except Exception as exc:  # noqa: BLE001
        log.info("feedback proposal skipped: %s", exc)
        return None


def _already_a_skill(user_id: int, target: TargetConfig, question: str) -> bool:
    from . import invoke
    try:
        return invoke.detect(question, user_id, target) is not None
    except Exception:  # noqa: BLE001
        return False


_PATCH_RULES = [
    ("decided_date_column_unused", lambda f, dec: ("use the decided date column (" + ", ".join(sorted(dec.get("date") or [])) + ") for the date filter and the time axis") if dec.get("date") else None),
    ("decided_exclusion_missing", lambda f, dec: ("apply the exclusion: " + "; ".join(d["v"] for d in dec.get("raw") or [] if d["k"] == "exclusions")) if dec.get("raw") else None),
    ("date_filter_missing", lambda f, dec: "filter on the date column for the requested window ({{window}} / {{month}}) in the query"),
    ("truncated_sample", lambda f, dec: "aggregate in SQL (GROUP BY) instead of reading raw rows, so the row cap does not truncate the result"),
    ("truncation_unmentioned", lambda f, dec: "say in the answer when a query hit the row cap"),
    ("grain_mismatch", lambda f, dec: "group by exactly the grain the step asks for"),
    ("pie_over_time", lambda f, dec: "draw the trend over time as a line or bar chart, not a pie"),
    ("figures_untraceable", lambda f, dec: "quote only figures that come from a query result or a dataset; re-derive any rounded figure with analyze"),
    ("file_mentioned_missing", lambda f, dec: "create the file named in the answer with create_file before mentioning it"),
    ("empty_file", lambda f, dec: "check the dataset is not empty before exporting it"),
]


def patches_from_findings(compiled: Dict[str, Any], findings: List[Dict[str, Any]], user_id: int) -> List[Dict[str, Any]]:
    """Critique findings on a skill run become proposed step patches (one per step and rule, warnings and blocks only)."""
    if not findings or compiled.get("kind") == "stack" and not compiled.get("items"):
        return []
    from .. import critique
    asks = (compiled.get("work") or {}).get("asks") or []
    by_ask = {a["n"]: a for a in asks}
    dec_cols = critique.decision_columns([{"k": d["k"], "v": d["v"]} for d in compiled.get("decisions") or []])
    dec = {"date": dec_cols.get("date"), "exclude": dec_cols.get("exclude"), "raw": compiled.get("decisions") or []}
    out: List[Dict[str, Any]] = []
    seen = set()
    for f in findings:
        if f.get("fixed") or f.get("severity") not in ("warn", "block"):
            continue
        rule = next((r for r in _PATCH_RULES if r[0] == f.get("code")), None)
        if not rule:
            continue
        text = rule[1](f, dec)
        if not text:
            continue
        # which step: the ask the finding names, else the step whose recipe index matches, else the first data step
        n = f.get("ask")
        if n is None and f.get("sql_index") is not None:
            data_asks = [a for a in asks if a["kind"] in ("profile", "analysis", "lookup", "visualize", "dashboard", "report", "file", "compare", "qa_sql", "sql_write")]
            n = (data_asks[min(int(f["sql_index"]), len(data_asks) - 1)]["n"] if data_asks else (asks[0]["n"] if asks else None))
        if n is None:
            n = asks[0]["n"] if asks else None
        a = by_ask.get(n)
        if not a:
            continue
        key = (a.get("skill_id"), a.get("step"), f.get("code"))
        if key in seen:
            continue
        seen.add(key)
        out.append({"skill_id": int(a["skill_id"]), "step": int(a.get("step") or n), "code": f.get("code"), "why": f.get("text"), "add": text})
    return out[:6]


def accept(proposal_id: int, user_id: int, target: TargetConfig, name: Optional[str] = None) -> Dict[str, Any]:
    """Apply a pending proposal. save -> the draft becomes a skill; patch -> the step text gains the instruction (new version)."""
    props = [p for p in store.proposals(user_id) if p["proposal_id"] == proposal_id]
    if not props:
        return {"error": "that proposal is no longer pending"}
    p = props[0]
    if p["kind"] == "save":
        draft = dict(p["payload"].get("draft") or {})
        if name:
            draft["name"] = name; draft["slug"] = model.slugify(name)
        try:
            sk = store.create(user_id, target, draft, source_message_id=p["message_id"], note=p["payload"].get("why") or "from a proposal")
        except model.SkillError as exc:
            return {"error": str(exc)}
        store.set_proposal(proposal_id, user_id, "accepted")
        return {"ok": True, "skill": sk}
    sk = store.get(int(p["skill_id"]), user_id) if p.get("skill_id") else None
    if not sk or not sk.get("mine"):
        return {"error": "the skill is not yours to change (fork it first)"}
    d = sk["definition"]
    step = int(p["payload"].get("step") or 1)
    steps = d.get("steps") or []
    if not 1 <= step <= len(steps):
        return {"error": f"the skill no longer has a step {step}"}
    add = str(p["payload"].get("add") or "").strip()
    if p["payload"].get("code") == "recipe_rewritten" and p["payload"].get("to"):
        i = int(p["payload"].get("recipe") or 0)
        recs = steps[step - 1].get("recipes") or []
        if not 0 <= i < len(recs):
            return {"error": f"step {step} no longer has that recipe"}
        from .. import queries
        recs[i] = {**recs[i], "sql": str(p["payload"]["to"])[:6000], "fingerprint": queries.sql_fingerprint(str(p["payload"]["to"]))}
        note = f"step {step}: recipe {i + 1} replaced by the query a graded run used"
    else:
        if add and add.lower() not in steps[step - 1]["text"].lower():
            steps[step - 1]["text"] = (steps[step - 1]["text"].rstrip(".") + ". " + add[:1].upper() + add[1:] + ".")[:1200]
        note = f"step {step}: {add[:120]} (from a critique finding)"
    try:
        new = store.update_definition(int(sk["skill_id"]), user_id, d, "patched", note)
    except model.SkillError as exc:
        return {"error": str(exc)}
    store.set_proposal(proposal_id, user_id, "accepted")
    return {"ok": True, "skill": new}
