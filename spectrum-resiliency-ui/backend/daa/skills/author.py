"""
The authoring engine: how a skill comes into being without anyone writing a format.

  draft_from_run(message_id, user_id)       one click under an answer: the question, the brief's asks, the SQL that
                                            ran (via DAA_LINKS), the decisions and the artifacts become a draft --
                                            steps with recipes, typed inputs with the values of that run as defaults,
                                            decisions baked in, the output contract
  draft_from_description(text, ...)         "create a skill that ..." -> steps split from the sentence, kinds guessed,
                                            inputs detected; saved only after a dry run (the API / UI does the run)
  draft_from_live(...)                      the `save_skill` MCP tool, inside a run: the same from the live state
  apply_edit(definition, instruction)       plain-English edits: "change step 2 to ...", "add a step ...",
                                            "remove step 3", "rename to ...", "use LOAD_DT as the date column",
                                            "set default of month to last month", "ask for region", "forget the
                                            date column decision", "drop the sql from step 2"...
  v7.3.1 -- scope and refinement
  turns_of(message_id, user_id)             the turns of the conversation up to that answer (question, what ran, what
                                            was produced, the decisions each made) so the person can choose what the
                                            skill is learned from
  draft_from_run(..., include=[...])        a draft from several answers of one conversation, in order: one group of
                                            steps per turn, each turn's SQL on its own steps, inputs detected across
                                            the questions, decisions tagged with the turn that made them
  literals_of(definition)                   values still hard-coded in the recipes (dates, names, top-N, windows,
                                            tables) that could become inputs
  make_input / drop_recipe / drop_decision  one refinement each on a draft, returning the validated result
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from .. import db
from ..config import TargetConfig
from . import model, params as _params

log = logging.getLogger("daa.skills.author")


# --------------------------------------------------------------------------- #
# from a run
# --------------------------------------------------------------------------- #

def _text(v: Any) -> str:
    return v.read() if hasattr(v, "read") else ("" if v is None else str(v))


def _answer_parts(content: Any) -> Tuple[str, Dict[str, Any]]:
    try:
        blocks = json.loads(_text(content))
    except ValueError:
        blocks = [{"type": "text", "text": _text(content)}]
    if not isinstance(blocks, list):
        blocks = [{"type": "text", "text": _text(content)}]
    answer = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
    bl = [b for b in blocks if isinstance(b, dict)]
    artifacts = {"charts": [b["chart"] for b in bl if b.get("type") == "chart" and b.get("chart")], "files": [b["file"] for b in bl if b.get("type") == "file" and b.get("file")],
                 "dashboards": [b["dashboard"] for b in bl if b.get("type") == "dashboard"], "reports": [b["report"] for b in bl if b.get("type") == "report"],
                 "diagrams": sum(1 for b in bl if b.get("type") == "diagram")}
    return answer, artifacts


def _turn(conn: Any, msg: Dict[str, Any]) -> Dict[str, Any]:
    """One turn: the assistant message row, the user question right before it, its brief, the OK SQL linked to it."""
    mid = int(msg["message_id"])
    q = db.fetch_one(conn, "SELECT message_id, content, brief FROM (SELECT message_id, content, brief FROM daa_messages WHERE conversation_id = :c AND role = 'user' AND message_id < :m "
                           "ORDER BY message_id DESC) WHERE ROWNUM = 1", {"c": msg["conversation_id"], "m": mid})
    qids = [int(r["to_id"]) for r in db.fetch_all(conn, "SELECT to_id FROM daa_links WHERE from_kind = 'message' AND from_id = :m AND to_kind = 'query' AND rel = 'ran' ORDER BY to_id", {"m": mid})]
    sqls = db.fetch_all(conn, "SELECT query_id, sql_text, status, purpose, kind, dataset_name FROM daa_query_log WHERE query_id IN (" + ", ".join(f":q{i}" for i in range(len(qids))) + ") ORDER BY query_id",
                        {f"q{i}": v for i, v in enumerate(qids)}) if qids else []
    linked = bool(sqls)
    brief: Dict[str, Any] = {}
    if q and q.get("brief"):
        try:
            brief = json.loads(_text(q["brief"]))
        except ValueError:
            brief = {}
    answer, artifacts = _answer_parts(msg["content"])
    return {"message_id": mid, "question_id": int(q["message_id"]) if q else None, "question": _text((q or {}).get("content")), "brief": brief if isinstance(brief, dict) else {},
            "answer": answer, "artifacts": artifacts, "linked": linked,
            "sqls": [{"query_id": int(r["query_id"]), "sql": _text(r["sql_text"]), "status": r["status"], "purpose": r.get("purpose") or "", "kind": r.get("kind"), "dataset": r.get("dataset_name")} for r in sqls]}


def _conversation_decisions(user_id: int, conversation_id: int, target: TargetConfig, include_user: bool = False) -> List[Dict[str, Any]]:
    """The active decisions a draft may carry. User-scope decisions (the person's standing habits, "always xlsx") are
    left out of drafts by default -- a shared skill must not carry one person's habits; the scope picker lists them."""
    from .. import memory
    decs = [d for d in memory.active_decisions(user_id, conversation_id, target) if not d.get("stale") and (include_user or d.get("scope") != "user")]
    try:                                                        # which answer made each one (DAA_DECISIONS.message_id)
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT decision_id, message_id FROM daa_decisions WHERE user_id = :u AND conversation_id = :c AND active = 'Y'", {"u": user_id, "c": conversation_id})
        made = {int(r["decision_id"]): (int(r["message_id"]) if r.get("message_id") else None) for r in rows}
    except Exception:  # noqa: BLE001
        made = {}
    for d in decs:
        d["message_id"] = made.get(int(d["decision_id"])) if d.get("decision_id") else None
    return decs


def turns_of(message_id: int, user_id: int, limit: int = 12) -> Optional[Dict[str, Any]]:
    """The answers of the conversation up to (and including) this one, oldest first, with what each did -- for the
    scope picker. None when the answer is not the person's."""
    with db.app_conn() as conn:
        anchor = db.fetch_one(conn, "SELECT message_id, conversation_id, user_id, env_code, db_code, content, role FROM daa_messages WHERE message_id = :m", {"m": message_id})
        if not anchor or int(anchor["user_id"]) != user_id or anchor["role"] != "assistant":
            return None
        rows = db.fetch_all(conn, "SELECT message_id, conversation_id, user_id, env_code, db_code, content, role FROM daa_messages WHERE conversation_id = :c AND role = 'assistant' AND message_id <= :m "
                                  "ORDER BY message_id DESC FETCH FIRST :n ROWS ONLY", {"c": anchor["conversation_id"], "m": message_id, "n": limit})
        turns = [_turn(conn, r) for r in rows][::-1]
    from ..config import get_config
    target = get_config().target(anchor["env_code"], anchor["db_code"])
    decs = _conversation_decisions(user_id, int(anchor["conversation_id"]), target, include_user=True)
    out = []
    for t in turns:
        if not t["question"]:
            continue
        a = t["artifacts"]
        produced = []
        if a["charts"]:
            produced.append(f"{len(a['charts'])} chart{'s' if len(a['charts']) != 1 else ''}")
        if a["files"]:
            produced.append(", ".join(sorted({str(f.get('kind') or 'file').lower() for f in a["files"] if isinstance(f, dict)})) or "file")
        if a["dashboards"]:
            produced.append("dashboard")
        if a["reports"]:
            produced.append("document")
        asks = ((t["brief"].get("request") or {}).get("asks") or [])
        out.append({"message_id": t["message_id"], "question": t["question"][:240], "asks": len(asks), "sql": sum(1 for s in t["sqls"] if s["status"] in (None, "OK")),
                    "produced": produced, "decisions": [{"k": d["k"], "v": d["v"]} for d in decs if d.get("message_id") == t["message_id"]],
                    "anchor": t["message_id"] == int(message_id), "linked": t["linked"]})
    return {"conversation_id": int(anchor["conversation_id"]), "turns": out, "more": len(rows) >= limit,
            "earlier_decisions": [{"k": d["k"], "v": d["v"]} for d in decs if d.get("message_id") is None or d.get("message_id") not in {t["message_id"] for t in out}]}


def _message_bundle(message_id: int, user_id: int, include: Optional[List[int]] = None) -> Optional[Dict[str, Any]]:
    """The turns a skill is learned from: the anchor answer and any earlier answers of the same conversation asked for
    in `include` (oldest first). None when the anchor is not the person's answer."""
    from ..config import get_config
    with db.app_conn() as conn:
        anchor = db.fetch_one(conn, "SELECT message_id, conversation_id, user_id, env_code, db_code, content, role FROM daa_messages WHERE message_id = :m", {"m": message_id})
        if not anchor or int(anchor["user_id"]) != user_id or anchor["role"] != "assistant":
            return None
        want = sorted({int(message_id)} | {int(x) for x in (include or []) if x})
        rows = db.fetch_all(conn, "SELECT message_id, conversation_id, user_id, env_code, db_code, content, role FROM daa_messages WHERE conversation_id = :c AND role = 'assistant' AND message_id <= :m "
                                  "AND message_id IN (" + ", ".join(f":i{i}" for i in range(len(want))) + ") ORDER BY message_id",
                            {"c": anchor["conversation_id"], "m": message_id, **{f"i{i}": v for i, v in enumerate(want)}})
        turns = [_turn(conn, r) for r in rows]
        # v7.6: no conversation-wide SQL fallback -- a recipe must come from the answer it is learned from (the links),
        # otherwise another turn's query would be saved as this step's recipe; such a draft is flagged instead
    turns = [t for t in turns if t["question"]] or turns
    target = get_config().target(anchor["env_code"], anchor["db_code"])
    decisions = _conversation_decisions(user_id, int(anchor["conversation_id"]), target)
    last = turns[-1]
    return {"question": last["question"], "brief": last["brief"], "answer": last["answer"], "artifacts": last["artifacts"], "target": target, "conversation_id": int(anchor["conversation_id"]),
            "sqls": last["sqls"], "decisions": decisions, "turns": turns, "unlinked": [t["message_id"] for t in turns if not t["linked"]]}


def _values_of(prm: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The value each detected input had in the run: its default when one is set (numbers, windows), else the example
    the run used (months, dates, tables -- which carry no default so the skill asks or resolves them at run time)."""
    out: Dict[str, Any] = {}
    for p in prm:
        v = p.get("default") if p.get("default") is not None else p.get("example")
        if v is not None and str(v) != "":
            out[p["name"]] = v
    return out


def _merge_params(union: List[Dict[str, Any]], prm: List[Dict[str, Any]]) -> None:
    """Union of detected inputs by name (first turn's definition wins; an example fills a missing one)."""
    have = {p["name"]: p for p in union}
    for p in prm:
        if p["name"] in have:
            if not have[p["name"]].get("example") and p.get("example"):
                have[p["name"]]["example"] = p["example"]
            continue
        if len(union) >= model.MAX_PARAMS:
            continue
        union.append(p); have[p["name"]] = p


def _steps_from_asks(asks: List[Dict[str, Any]], question: str, task_types: List[str], artifacts: Dict[str, Any]) -> List[Dict[str, Any]]:
    steps: List[Dict[str, Any]] = []
    if asks:
        for a in asks:
            kind = a.get("kind") if a.get("kind") in model.STEP_KINDS else model.guess_kind(a.get("text") or "")
            steps.append({"text": a.get("text") or question, "kind": kind})
    else:
        kinds = [t for t in task_types if t in model.STEP_KINDS] or [model.guess_kind(question)]
        steps.append({"text": question, "kind": kinds[0]})
    have = {s["kind"] for s in steps}
    # artifacts the run produced that no step asks for become their own steps, so the skill asks for them again
    if artifacts.get("charts") and not have & {"visualize", "profile", "dashboard"}:
        steps.append({"text": "Draw the chart(s) that show the result", "kind": "visualize"})
    if artifacts.get("files") and "file" not in have and "etl_build" not in have and "qa_sql" not in have:
        kinds_f = sorted({str(f.get("kind") or "").lower() for f in artifacts["files"] if isinstance(f, dict) and f.get("kind")})
        steps.append({"text": "Export the result as " + (", ".join(kinds_f) if kinds_f else "a file"), "kind": "file"})
    if artifacts.get("dashboards") and "dashboard" not in have:
        steps.append({"text": "Build the dashboard from the datasets", "kind": "dashboard"})
    if artifacts.get("reports") and "report" not in have:
        steps.append({"text": "Build the document from the results", "kind": "report"})
    return steps[: model.MAX_STEPS]


def _assign_recipes(steps: List[Dict[str, Any]], sqls: List[Dict[str, Any]], target: TargetConfig, prm: List[Dict[str, Any]], values: Dict[str, Any]) -> None:
    """The OK SELECTs of the run go to the steps that query data (extracts first), in order, at most 3 per step."""
    from .. import knowledge, queries, sqlintel
    ok = [s for s in sqls if s.get("status") in (None, "OK") and re.match(r"^\s*(select|with)\b", s.get("sql") or "", re.I) and "ALL_TAB" not in (s.get("sql") or "").upper()]
    data_steps = [s for s in steps if s["kind"] in ("profile", "analysis", "lookup", "visualize", "dashboard", "report", "file", "compare", "qa_sql", "sql_write")] or steps
    if not ok or not data_steps:
        return
    per = max(1, min(model.MAX_RECIPES_PER_STEP, (len(ok) + len(data_steps) - 1) // len(data_steps)))
    i = 0
    for st in data_steps:
        chunk = ok[i:i + per]
        i += per
        for s in chunk:
            try:
                tables = [knowledge._norm_table(target, x) for x in sqlintel.lineage(s["sql"]).get("sources") or []]
            except Exception:  # noqa: BLE001
                tables = []
            st.setdefault("recipes", []).append({"sql": _params.templatize_sql(s["sql"], prm, values), "tables": [t for t in tables if t][:12], "purpose": s.get("purpose") or "",
                                                 "fingerprint": queries.sql_fingerprint(s["sql"])})
        if i >= len(ok):
            break


def draft_from_run(message_id: int, user_id: int, name: Optional[str] = None, description: Optional[str] = None,
                   include: Optional[List[int]] = None) -> Optional[Dict[str, Any]]:
    """A validated draft definition from an answer (not saved) -- or from several answers of the same conversation
    when `include` names earlier ones: their steps follow in conversation order, each turn's SQL stays on its own
    steps, inputs are detected across all the questions. None when the message is not the person's answer.
    The draft carries `meta` (turns used, steps dropped, which turn each step and decision came from) for the UI;
    model.validate() ignores it."""
    b = _message_bundle(message_id, user_id, include)
    if not b:
        return None
    turns = b["turns"]
    questions = [t["question"] for t in turns]
    # inputs are detected per turn, so each turn's recipes are templatized with the values THAT turn used (a month
    # asked twice with two values becomes one input, not a literal left behind); the skill's inputs are the union
    per_turn_prm: List[List[Dict[str, Any]]] = []
    prm: List[Dict[str, Any]] = []
    for t in turns:
        tp = _params.detect(t["question"], t["brief"].get("constraints") or {})
        per_turn_prm.append(tp)
        _merge_params(prm, tp)
    # steps per turn; when several turns overflow the limit, each turn collapses to one step (its question)
    per_turn: List[List[Dict[str, Any]]] = []
    for t in turns:
        asks = ((t["brief"].get("request") or {}).get("asks") or [])
        st = _steps_from_asks(asks, t["question"], t["brief"].get("task_types") or [], t["artifacts"])
        for x in st:
            x["from_message_id"] = t["message_id"]
        per_turn.append(st)
    if sum(len(x) for x in per_turn) > model.MAX_STEPS and len(turns) > 1:
        per_turn = [[{"text": t["question"], "kind": (([k for k in (t["brief"].get("task_types") or []) if k in model.STEP_KINDS] or [model.guess_kind(t["question"])])[0]),
                      "from_message_id": t["message_id"]}] for t in turns]
    dropped = max(0, sum(len(x) for x in per_turn) - model.MAX_STEPS)
    steps: List[Dict[str, Any]] = []
    carry: Dict[str, Any] = {}                                  # a value set by an earlier turn carries forward ("that month" again)
    for t, st, tp in zip(turns, per_turn, per_turn_prm):
        carry.update(_values_of(tp))
        values = dict(carry)
        tprm = [u for u in prm if u["name"] in values]            # this turn's templating uses every input with a known value so far
        for x in st:
            x["text"] = templatize_text(x["text"], tprm, values)
        _assign_recipes(st, t["sqls"], b["target"], tprm, values)
        steps.extend(st)
    steps = steps[: model.MAX_STEPS]
    first_q = questions[0] if len(turns) > 1 else b["question"]
    d = model.new_definition(name or model.title_of(b["question"])[:60], description or (f"Learned from: {b['question'][:200]}" if len(turns) == 1 else
                                                                                           f"Learned from {len(turns)} turns, from \"{first_q[:80]}\" to \"{b['question'][:80]}\""))
    d["params"] = prm
    d["steps"] = steps
    d["decisions"] = [{"k": x["k"], "v": x["v"]} for x in b["decisions"]][:12]
    d["triggers"] = suggest_triggers(d["name"], b["question"] if len(turns) == 1 else "")
    d["notes"] = f"learned from message {message_id}" + (f" and {len(turns) - 1} earlier turn{'s' if len(turns) > 2 else ''}" if len(turns) > 1 else "")
    fmt = sorted({str(f.get("kind") or "").lower() for t in turns for f in t["artifacts"].get("files") or [] if isinstance(f, dict) and f.get("kind")})
    if fmt:
        d["contract"]["format"] = ", ".join(fmt)
    out = model.validate(d)
    out["meta"] = {"turns": [t["message_id"] for t in turns], "dropped_steps": dropped, "target": {"env": b["target"].env, "db": b["target"].db},
                   "no_recipes": [m for m in b.get("unlinked") or []], "warnings": model.lint(out),
                   "step_from": [x.get("from_message_id") for x in steps],
                   "decision_from": [x.get("message_id") for x in b["decisions"]][:12],
                   "literals": literals_of(out)}
    return out


# --------------------------------------------------------------------------- #
# refining a draft (v7.3.1): what is still hard-coded, make it an input, drop a recipe or a decision
# --------------------------------------------------------------------------- #

def literals_of(definition: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Values still hard-coded in the recipes that could become inputs, per step and recipe. A value that matches an
    existing input's default is not offered (the templating already missed it on purpose or it is derived)."""
    out: List[Dict[str, Any]] = []
    have = {(p["type"], str(p.get("default"))) for p in definition.get("params") or []}
    taken = {p["name"] for p in definition.get("params") or []}
    for s in definition.get("steps") or []:
        for i, r in enumerate(s.get("recipes") or []):
            for lit in _params.find_literals(r.get("sql") or ""):
                if (lit["kind"], lit["value"]) in have:
                    continue
                nm = lit["name"]
                n = 1
                while nm in taken:
                    n += 1
                    nm = f"{lit['name']}{n}"
                out.append({"step": int(s.get("n") or 0), "recipe": i, **lit, "name": nm})
    # the same value in several recipes is one offer
    seen: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for lit in out:
        key = (lit["kind"], lit["value"])
        if key in seen:
            seen[key]["count"] += lit["count"]
            seen[key]["where"].append({"step": lit["step"], "recipe": lit["recipe"]})
        else:
            lit["where"] = [{"step": lit["step"], "recipe": lit["recipe"]}]
            seen[key] = lit
    return list(seen.values())[:24]


def make_input(definition: Dict[str, Any], literal: Dict[str, Any], name: Optional[str] = None, typ: Optional[str] = None) -> Dict[str, Any]:
    """Turn a hard-coded value into an input: adds the typed input with that value as its default and example, and
    replaces the value in every recipe (and, when it reads the same, in the step text) by the placeholder."""
    d = json.loads(json.dumps(definition))
    kind = str(literal.get("kind") or typ or "text")
    value = str(literal.get("value") or "")
    if not value:
        raise model.SkillError("there is no value to turn into an input")
    typ = (typ or kind).lower()
    if typ not in _params.TYPES:
        raise model.SkillError(f"type must be one of {', '.join(_params.TYPES)}")
    nm = re.sub(r"[^a-z0-9_]", "_", str(name or literal.get("name") or "value").strip().lower())[:40].strip("_") or "value"
    if nm[0].isdigit():
        nm = "v_" + nm
    if any(p["name"] == nm for p in d.get("params") or []):
        raise model.SkillError(f"there is already an input named {nm}")
    if len(d.get("params") or []) >= model.MAX_PARAMS:
        raise model.SkillError(f"a skill has at most {model.MAX_PARAMS} inputs")
    p = _params.normalize_param({"name": nm, "type": typ, "label": nm.replace("_", " "), "default": value, "example": value, "required": True})
    d.setdefault("params", []).append(p)
    lit = {"kind": kind, "value": value}
    touched = 0
    for s in d.get("steps") or []:
        for r in s.get("recipes") or []:
            new = _params.templatize_literal(r.get("sql") or "", lit, nm)
            if new != r.get("sql"):
                touched += 1
                r["sql"] = new
        if kind in ("text", "table", "number", "date", "month"):
            s["text"] = re.sub(r"(?<![\w{])" + re.escape(value) + r"(?![\w}])", "{{%s}}" % nm, s.get("text") or "", flags=re.I)
    if not touched and kind != "text":
        raise model.SkillError(f"{value} was not found in any recipe")
    return model.validate(d)


def drop_recipe(definition: Dict[str, Any], step_n: int, index: int) -> Dict[str, Any]:
    d = json.loads(json.dumps(definition))
    steps = d.get("steps") or []
    if not 1 <= int(step_n) <= len(steps):
        raise model.SkillError(f"there is no step {step_n}")
    rec = steps[int(step_n) - 1].get("recipes") or []
    if not 0 <= int(index) < len(rec):
        raise model.SkillError(f"step {step_n} has no recipe {int(index) + 1}")
    rec.pop(int(index))
    steps[int(step_n) - 1]["recipes"] = rec
    return model.validate(d)


def drop_decision(definition: Dict[str, Any], key: str) -> Dict[str, Any]:
    d = json.loads(json.dumps(definition))
    k = re.sub(r"\s+", " ", str(key or "")).strip().lower()
    before = len(d.get("decisions") or [])
    d["decisions"] = [x for x in d.get("decisions") or [] if x.get("k") != k and k not in str(x.get("v") or "").lower()]
    if len(d["decisions"]) == before:
        raise model.SkillError(f"there is no decision about {key}")
    return model.validate(d)


def templatize_text(text: str, prm: List[Dict[str, Any]], values: Dict[str, Any]) -> str:
    """The step text with the run's parameter values replaced by placeholders (so the skill reads generally)."""
    out = text or ""
    for p in prm:
        v = values.get(p["name"])
        if v is None:
            continue
        if p["type"] == "month":
            y, mo = int(str(v)[:4]), int(str(v)[5:7])
            import calendar
            for s in (f"{calendar.month_name[mo]} {y}", f"{calendar.month_abbr[mo]} {y}", f"{calendar.month_name[mo]}, {y}", str(v), calendar.month_name[mo]):
                out = re.sub(re.escape(s), "{{%s}}" % p["name"], out, flags=re.I)
        elif p["type"] == "window":
            n, unit = str(v).split(" ")
            out = re.sub(r"\b(last|past|previous|trailing)\s+" + n + r"\s+" + unit[:-1] + r"s?\b", "{{%s}}" % p["name"], out, flags=re.I)
        elif p["type"] == "number":
            out = re.sub(r"\btop\s+" + re.escape(str(v)) + r"\b", "top {{%s}}" % p["name"], out, flags=re.I)
        else:
            out = re.sub(r"(?<![\w{])" + re.escape(str(v)) + r"(?![\w}])", "{{%s}}" % p["name"], out)
    return out


def suggest_triggers(name: str, question: str = "") -> List[str]:
    """v7.6: triggers are the skill's name (two words or more) -- the source question's first clause is no longer a
    trigger, and a one-word name is not one either: both used to capture ordinary questions ("activations by region
    last month" ran the "Activations" skill). Triggers fire only for the person's own skills, and ask first."""
    out: List[str] = []
    words = [w for w in re.findall(r"[a-z][a-z0-9]+", name.lower()) if w not in ("the", "a", "an", "of", "for", "my", "and")]
    if len(words) >= 2:
        out.append(name.lower())
        out.append(" ".join(words[:3]))
    return list(dict.fromkeys(out))[: model.MAX_TRIGGERS]


# --------------------------------------------------------------------------- #
# from a description
# --------------------------------------------------------------------------- #

_SPLIT = re.compile(r"\s*(?:(?:^|\s)\d+[.)]\s+|[;\n]+\s*|,?\s+(?:and\s+)?then\s+|,?\s+(?:next|after that|afterwards|finally|lastly)\s*,?\s+|\.\s+(?=[A-Z]))", re.I)


def draft_from_description(text: str, name: Optional[str] = None) -> Dict[str, Any]:
    """Steps split from a plain description; inputs detected; validated draft (not saved; run once first)."""
    t = (text or "").strip()
    body = t
    m = re.match(r"^\s*(?:create|make|build|define|add)\s+(?:a\s+|me\s+a\s+)?(?:new\s+)?skill\s+(?:called|named)\s+[\"“']?([^\"”':]+?)[\"”']?\s*(?:that|which|:|to)\s+(.*)$", t, re.I | re.S)
    if m:
        name = name or m.group(1).strip()
        body = m.group(2).strip()
    else:
        m2 = re.match(r"^\s*(?:create|make|build|define|add)\s+(?:a\s+|me\s+a\s+)?(?:new\s+)?skill\s+(?:that|which|to)\s+(.*)$", t, re.I | re.S)
        if m2:
            body = m2.group(1).strip()
    parts = [re.sub(r"^(?:then|next|after that|afterwards|finally|lastly|also|and)\s+", "", p.strip(" ,."), flags=re.I) for p in _SPLIT.split(body) if p and p.strip(" ,.")]
    if not parts:
        parts = [body]
    parts = [p for p in parts if len(p) > 3][: model.MAX_STEPS] or [body[:300]]
    if len(parts) == 1 and len(parts[0]) > 160:
        from ..request import inference
        try:
            segs = inference.segment(parts[0])
            cand = [s.get("text") or s.get("sentence") for s in segs if (s.get("text") or s.get("sentence"))]
            if 1 < len(cand) <= model.MAX_STEPS:
                parts = cand
        except Exception:  # noqa: BLE001
            pass
    prm = _params.detect(body)
    values = _values_of(prm)
    steps = [{"text": templatize_text(p[:1].upper() + p[1:], prm, values), "kind": model.guess_kind(p)} for p in parts]
    d = model.new_definition(name or model.title_of(body)[:60], body[:600])
    d["params"] = prm
    d["steps"] = steps
    d["triggers"] = suggest_triggers(d["name"])
    d["notes"] = "written from a description; saved after its first run"
    return model.validate(d)


def draft_from_live(name: str, description: str, question: str, work: Dict[str, Any], sqls: List[Dict[str, Any]], decisions: List[Dict[str, Any]], artifacts: Dict[str, Any],
                    target: TargetConfig, steps_text: Optional[List[str]] = None) -> Dict[str, Any]:
    """Inside a run (the save_skill tool): from the question, the work plan, the statements so far and what was produced."""
    prm = _params.detect(question)
    values = _values_of(prm)
    if steps_text:
        steps = [{"text": templatize_text(s, prm, values), "kind": model.guess_kind(s)} for s in steps_text[: model.MAX_STEPS]]
    else:
        steps = _steps_from_asks(work.get("asks") or [], question, [], artifacts)
        for s in steps:
            s["text"] = templatize_text(s["text"], prm, values)
    _assign_recipes(steps, sqls, target, prm, values)
    d = model.new_definition(name, description or f"Learned from: {question[:200]}")
    d["params"] = prm
    d["steps"] = steps
    d["decisions"] = [{"k": x["k"], "v": x["v"]} for x in decisions if not x.get("stale")][:12]
    d["triggers"] = suggest_triggers(d["name"], question)
    return model.validate(d)


# --------------------------------------------------------------------------- #
# plain-English edits
# --------------------------------------------------------------------------- #

_EDITS = [
    ("rename", re.compile(r"^(?:rename(?: it| the skill)?(?: to)?|call it|name it)\s+[\"“']?(.+?)[\"”']?$", re.I)),
    ("describe", re.compile(r"^(?:describe it as|set (?:the )?description(?: to)?|description:)\s+(.+)$", re.I)),
    ("step_change", re.compile(r"^(?:change|edit|update|rewrite|replace|make)\s+step\s+(\d+)\s+(?:to|so that|with|:)\s+(.+)$", re.I | re.S)),
    ("step_add_after", re.compile(r"^(?:add|insert)\s+(?:a\s+)?(?:new\s+)?step\s+after\s+(?:step\s+)?(\d+)\s*(?:that|which|to|:)?\s*(.+)$", re.I | re.S)),
    ("step_add", re.compile(r"^(?:add|append|insert)\s+(?:a\s+)?(?:new\s+)?(?:final\s+|last\s+)?step\s*(?:that|which|to|:)?\s*(.+)$", re.I | re.S)),
    ("step_remove", re.compile(r"^(?:remove|delete|drop)\s+step\s+(\d+)\s*$", re.I)),
    ("step_move", re.compile(r"^move\s+step\s+(\d+)\s+(?:to\s+(?:position\s+)?|before\s+step\s+|up to\s+)(\d+)\s*$", re.I)),
    ("step_condition", re.compile(r"^(?:run\s+)?step\s+(\d+)\s+only\s+if\s+(?:the\s+)?previous\s+step\s+(?:produced|found|returned)\s+(?:something|anything|results?)\s*$", re.I)),
    ("step_always", re.compile(r"^(?:run\s+)?step\s+(\d+)\s+always\s*$", re.I)),
    ("decide", re.compile(r"^(?:use|treat|take)\s+([A-Za-z][\w.]*)\s+as\s+(?:the\s+)?(date column|load date|measure|key|business key|time axis)\s*$", re.I)),
    ("decide_kv", re.compile(r"^(?:remember|decide|set decision)\s*:?\s*([^=:]{2,60})\s*[=:]\s*(.+)$", re.I)),
    ("exclude", re.compile(r"^(?:always\s+)?exclude\s+(.+)$", re.I)),
    ("default", re.compile(r"^(?:set\s+)?(?:the\s+)?default\s+(?:of|for)\s+(\w+)\s+(?:to|=)\s+(.+)$", re.I)),
    ("param_add", re.compile(r"^(?:ask for|add (?:an? )?input|add (?:a )?parameter)\s+(?:a\s+|an\s+|the\s+)?(\w+)(?:\s+\((\w+)\))?(?:\s+(?:as|of type|type)\s+(\w+))?\s*$", re.I)),
    ("param_remove", re.compile(r"^(?:remove|drop|delete)\s+(?:the\s+)?(?:input|parameter)\s+(\w+)\s*$", re.I)),
    ("param_optional", re.compile(r"^(?:make|set)\s+(\w+)\s+optional\s*$", re.I)),
    ("trigger", re.compile(r"^(?:trigger(?:s)? (?:on|with)|also (?:answer|respond) to|add trigger)\s+[\"“']?(.+?)[\"”']?$", re.I)),
    ("format", re.compile(r"^(?:output|deliver|export)\s+(?:as|to|in)\s+(.+)$", re.I)),
    ("min_grade", re.compile(r"^(?:require|minimum|min)\s+grade\s+([A-Da-d])\s*$", re.I)),
    ("recipes_clear", re.compile(r"^(?:drop|remove|delete|clear|forget)\s+(?:the\s+|all\s+)?(?:sql|recipes?|quer(?:y|ies))\s+(?:from|of|in|on)\s+step\s+(\d+)\s*$", re.I)),
    ("forget", re.compile(r"^(?:forget|drop|remove|delete|clear)\s+(?:the\s+)?(?:decision\s+(?:about|on|for)?\s*|about\s+)?(.+?)(?:\s+decision)?\s*$", re.I)),
]


def apply_edit(definition: Dict[str, Any], instruction: str) -> Tuple[Dict[str, Any], str]:
    """Apply one plain-English instruction (several may be separated by newlines or ' and then '). Returns the new
    validated definition and a sentence saying what changed; raises SkillError when the instruction is not understood."""
    d = json.loads(json.dumps(definition))
    done: List[str] = []
    parts = [p.strip(" .") for p in re.split(r"\n+|;\s+|\s+and then\s+", instruction or "") if p.strip(" .")]
    if not parts:
        raise model.SkillError("say what to change, e.g. \"change step 2 to use LOAD_DT\"")
    for part in parts:
        kind, m = next(((k, rx.match(part)) for k, rx in _EDITS if rx.match(part)), (None, None))
        if not m:
            raise model.SkillError(f"I did not understand \"{part[:80]}\". Try: change step N to …, add a step …, remove step N, rename to …, set default of X to …, use COL as the date column, exclude …, forget the date column decision, drop the sql from step N")
        steps = d.get("steps") or []
        if kind == "rename":
            d["name"] = m.group(1).strip()[:120]; d["slug"] = model.slugify(d["name"]); done.append(f"renamed to \"{d['name']}\"")
        elif kind == "describe":
            d["description"] = m.group(1).strip()[:600]; done.append("description updated")
        elif kind == "step_change":
            i = int(m.group(1)) - 1
            if not 0 <= i < len(steps):
                raise model.SkillError(f"there is no step {i + 1}")
            new_text = m.group(2).strip()
            if re.match(r"^use\s+[A-Za-z][\w.]*\s+as\b", new_text, re.I) or len(new_text) < 25 and not re.search(r"\b(profile|chart|export|build|list|count|compare|extract|analy)", new_text, re.I):
                steps[i]["text"] = (steps[i]["text"].rstrip(".") + ". " + new_text[:1].upper() + new_text[1:]).strip()
            else:
                steps[i]["text"] = new_text; steps[i]["title"] = model.title_of(new_text); steps[i]["kind"] = model.guess_kind(new_text)
            done.append(f"step {i + 1} changed")
        elif kind in ("step_add", "step_add_after"):
            if len(steps) >= model.MAX_STEPS:
                raise model.SkillError(f"a skill has at most {model.MAX_STEPS} steps")
            text = (m.group(2) if kind == "step_add_after" else m.group(1)).strip()
            pos = int(m.group(1)) if kind == "step_add_after" else len(steps)
            text = text[:1].upper() + text[1:]
            steps.insert(min(pos, len(steps)), {"text": text, "kind": model.guess_kind(text)}); done.append(f"step added at position {min(pos, len(steps) - 1) + 1}")
        elif kind == "step_remove":
            i = int(m.group(1)) - 1
            if not 0 <= i < len(steps):
                raise model.SkillError(f"there is no step {i + 1}")
            steps.pop(i); done.append(f"step {i + 1} removed")
        elif kind == "step_move":
            i, j = int(m.group(1)) - 1, int(m.group(2)) - 1
            if not (0 <= i < len(steps) and 0 <= j < len(steps)):
                raise model.SkillError("no such step")
            steps.insert(j, steps.pop(i)); done.append(f"step {i + 1} moved to {j + 1}")
        elif kind in ("step_condition", "step_always"):
            i = int(m.group(1)) - 1
            if not 0 <= i < len(steps):
                raise model.SkillError(f"there is no step {i + 1}")
            steps[i]["condition"] = "if_previous_produced" if kind == "step_condition" else "always"; done.append(f"step {i + 1} condition set")
        elif kind == "decide":
            key = {"date column": "date column", "load date": "load date", "time axis": "date column"}.get(m.group(2).lower(), m.group(2).lower())
            d["decisions"] = [x for x in d.get("decisions") or [] if x["k"] != key] + [{"k": key, "v": m.group(1).upper()}]; done.append(f"decision: {key} = {m.group(1).upper()}")
        elif kind == "decide_kv":
            key = m.group(1).strip().lower()
            d["decisions"] = [x for x in d.get("decisions") or [] if x["k"] != key] + [{"k": key, "v": m.group(2).strip()}]; done.append(f"decision: {key}")
        elif kind == "exclude":
            d["decisions"] = [x for x in d.get("decisions") or [] if x["k"] != "exclusions"] + [{"k": "exclusions", "v": "exclude " + m.group(1).strip()}]; done.append("exclusion added")
        elif kind == "default":
            name, val = m.group(1).lower(), m.group(2).strip().strip("\"'")
            p = next((p for p in d.get("params") or [] if p["name"] == name), None)
            if not p:
                raise model.SkillError(f"there is no input named {name}")
            v, err = _params.coerce(p, val)
            if err:
                raise model.SkillError(f"{name} {err}")
            p["default"] = v; done.append(f"default of {name} = {v}")
        elif kind == "param_add":
            name = m.group(1).lower(); typ = (m.group(3) or m.group(2) or "").lower() or {"month": "month", "date": "date", "window": "window", "table": "table", "region": "text", "top_n": "number", "n": "number"}.get(name, "text")
            if any(p["name"] == name for p in d.get("params") or []):
                raise model.SkillError(f"there is already an input named {name}")
            d.setdefault("params", []).append({"name": name, "type": typ if typ in _params.TYPES else "text", "label": name.replace("_", " "), "required": True})
            done.append(f"input {name} ({typ}) added")
        elif kind == "param_remove":
            name = m.group(1).lower()
            before = len(d.get("params") or [])
            if not any(p["name"] == name for p in d.get("params") or []):
                raise model.SkillError(f"there is no input named {name}")
            used = model.steps_using(d, name)
            if used:
                raise model.SkillError(f"{name} is still used by step{'s' if len(used) > 1 else ''} {', '.join(str(n) for n in used)}; "
                                       f"replace {{{{{name}}}}} there first (or set a default and make it optional)")
            d["params"] = [p for p in d.get("params") or [] if p["name"] != name]
            done.append(f"input {name} removed")
        elif kind == "param_optional":
            p = next((p for p in d.get("params") or [] if p["name"] == m.group(1).lower()), None)
            if not p:
                raise model.SkillError(f"there is no input named {m.group(1)}")
            p["required"] = False; done.append(f"{p['name']} is optional")
        elif kind == "trigger":
            d["triggers"] = list(dict.fromkeys((d.get("triggers") or []) + [m.group(1).strip().lower()]))[: model.MAX_TRIGGERS]; done.append("trigger added")
        elif kind == "format":
            d.setdefault("contract", {})["format"] = m.group(1).strip()[:40]; done.append(f"output format: {m.group(1).strip()}")
        elif kind == "min_grade":
            d.setdefault("quality", {})["min_grade"] = m.group(1).upper(); done.append(f"minimum grade {m.group(1).upper()}")
        elif kind == "recipes_clear":
            i = int(m.group(1)) - 1
            if not 0 <= i < len(steps):
                raise model.SkillError(f"there is no step {i + 1}")
            n_rec = len(steps[i].get("recipes") or [])
            steps[i]["recipes"] = []; done.append(f"step {i + 1}: {n_rec} recipe{'s' if n_rec != 1 else ''} dropped")
        elif kind == "forget":
            key = re.sub(r"\s+", " ", m.group(1)).strip().lower()
            key = {"time axis": "date column", "the date column": "date column"}.get(key, key)
            before = len(d.get("decisions") or [])
            d["decisions"] = [x for x in d.get("decisions") or [] if x.get("k") != key and key not in str(x.get("v") or "").lower() and key not in str(x.get("k") or "")]
            if len(d["decisions"]) == before:
                raise model.SkillError(f"there is no decision about {m.group(1).strip()}; the skill decides: " + (", ".join(sorted(x["k"] for x in d.get("decisions") or [])) or "nothing"))
            done.append(f"decision about {key} forgotten")
        d["steps"] = steps
    return model.validate(d), "; ".join(done)
