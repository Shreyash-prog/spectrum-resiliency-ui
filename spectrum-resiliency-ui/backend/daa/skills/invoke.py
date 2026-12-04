"""
The invocation engine: recognising that a question means "run this skill", and compiling the skill into the brief.

  detect(question, user_id, target)   `/dq-pack month=2026-09`, "run my dq pack for September", "use the churn stack on
                                      UAT", or a trigger phrase at the start of the question -> {skill, values, mode}
  compile(skill, values, ...)         the compiled plan the runner puts in the brief: the work plan (one ask per step,
                                      skill / step markers kept for checkpoints and the stepper), the recipes with
                                      the parameters substituted, the decisions, the contract, the budget (from the
                                      profiles of the step kinds and the run history), stale checks against the
                                      catalog, and what to do about inputs that are missing
  render(compiled)                    the "## Skill" block of the brief
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from ..config import TargetConfig, get_config
from . import model, params as _params, store

log = logging.getLogger("daa.skills.invoke")

_SLASH = re.compile(r"^\s*/([a-z0-9][a-z0-9\-]{0,59})\b(.*)$", re.I | re.S)
# v7.6: "do" / "use" / "start" alone fired on ordinary questions ("Do the monthly dq numbers look off?"); they count
# only when the message says skill / stack explicitly
_RUN = re.compile(r"^\s*(?:please\s+)?(?:run|execute|apply|launch|trigger|kick off|(?:do|use|start)\s+(?=(?:my\s+|the\s+|our\s+)?(?:skill|stack)\s))\s*(?:my\s+|the\s+|our\s+)?(?:skill\s+|stack\s+)?(.*)$", re.I | re.S)
MIN_SLASH_PREFIX = 3


def detect(question: str, user_id: int, target: TargetConfig, explicit: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """The skill a message invokes, with the parameter values found in it. `explicit` = {skill_id, params} from the UI,
    or {"none": True} when the person said "answer plainly" to a confirmation (v7.6).

    v7.6 matching rules: a slash matches a slug exactly or as a unique prefix of at least 3 characters; a trigger
    phrase must end at a word boundary and only the person's OWN skills fire by trigger (team and standard skills
    are reached by slash, by name, or from the library); candidates come own -> standard -> team, so a slug the
    person owns wins over a teammate's. Phrase / trigger matches and prefix slashes carry `confirm: True` -- the
    runner asks before spending anything; exact slashes and explicit runs do not."""
    q = question or ""
    if explicit and explicit.get("none"):
        return None
    if explicit and explicit.get("skill_id"):
        sk = store.get(int(explicit["skill_id"]), user_id, target=target)
        if not sk or sk.get("status") == "archived":
            return None
        if (sk.get("env_code"), sk.get("db_code")) != (target.env, target.db) and sk.get("scope") == "private":
            return None
        given = dict(explicit.get("params") or {})
        return {"skill": sk, "values_given": given, "mode": "explicit", "rest": q, "confirm": False}
    cands = store.candidates(user_id, target)
    if not cands:
        return None
    m = _SLASH.match(q)
    if m:
        slug = m.group(1).lower()
        exact = [c for c in cands if c["slug"] == slug]
        hit = exact[0] if exact else None
        by_prefix = False
        if hit is None and len(slug) >= MIN_SLASH_PREFIX:
            pref = [c for c in cands if c["slug"].startswith(slug)]
            if len({c["skill_id"] for c in pref}) == 1:
                hit, by_prefix = pref[0], True
        if hit:
            sk = store.get(hit["skill_id"], user_id)
            if sk:
                return {"skill": sk, "values_given": _params.extract(m.group(2), sk["definition"].get("params") or []), "mode": "slash", "rest": m.group(2).strip(), "confirm": by_prefix}
        return None
    low = q.lower()
    m = _RUN.match(q)
    if m:
        tail = m.group(1).strip().strip("\"“”'")
        words = tail.split()
        # an exact name anywhere in the leading words wins over a fuzzy match of a longer phrase (v7.6); exact runs at
        # once, fuzzy asks first
        for fuzzy in (False, True):
            for k in range(min(6, len(words)), 0, -1):                    # the longest leading phrase that names a skill
                name = re.sub(r"\s+", " ", " ".join(words[:k])).strip(" ,.:;\"'“”").lower()
                name = re.sub(r"\s+(skill|stack)$", "", name)
                hit = _match_name(name, cands, fuzzy=(fuzzy and k >= 2))
                if hit:
                    sk = store.get(hit["skill_id"], user_id)
                    if sk:
                        rest = " ".join(words[k:])
                        rest = re.sub(r"^(skill|stack)\b\s*", "", rest, flags=re.I)
                        return {"skill": sk, "values_given": _params.extract(rest, sk["definition"].get("params") or []), "mode": "phrase", "rest": rest.strip(), "confirm": fuzzy}
    # a trigger phrase at the start of the question ("dq pack for september") -- own skills only, whole words only
    best = None
    for c in cands:
        if not c.get("mine"):
            continue
        for t in c.get("triggers") or []:
            if t and len(t) >= 4 and re.match(re.escape(t.lower()) + r"(?![a-z0-9])", low) and (best is None or len(t) > best[0]):
                best = (len(t), c, t)
    if best:
        sk = store.get(best[1]["skill_id"], user_id)
        if sk:
            rest = q[len(best[2]):]
            return {"skill": sk, "values_given": _params.extract(rest, sk["definition"].get("params") or []), "mode": "trigger", "rest": rest.strip(), "confirm": True}
    return None


def _match_name(name: str, cands: List[Dict[str, Any]], fuzzy: bool = True) -> Optional[Dict[str, Any]]:
    slug = model.slugify(name)
    if not slug:
        return None
    for c in cands:                                          # exact slug / name / trigger
        if c["slug"] == slug or c["name"].lower() == name or name in (c.get("triggers") or []):
            return c
    if not fuzzy:
        return None
    for c in cands:                                          # the name typed is the skill name minus a word or two
        if c["slug"].startswith(slug + "-") and len(slug) >= 4:
            return c
    words = set(re.findall(r"[a-z0-9]+", name))
    scored = []
    for c in cands:
        cw = set(re.findall(r"[a-z0-9]+", c["name"].lower()))
        if cw and len(words & cw) / len(words | cw) >= 0.6:
            scored.append((len(words & cw), c))
    return max(scored, key=lambda x: x[0])[1] if scored else None


# --------------------------------------------------------------------------- #
# compile
# --------------------------------------------------------------------------- #

def compile(skill: Dict[str, Any], values_given: Dict[str, Any], user_id: int, target: TargetConfig, rest_text: str = "") -> Dict[str, Any]:
    """The compiled plan of a skill or a stack for one run."""
    d = skill["definition"]
    if d.get("kind") == "stack":
        from . import stacks
        return stacks.compile(skill, values_given, user_id, target, rest_text)
    prm = d.get("params") or []
    values, missing, errors = _params.resolve(prm, values_given)
    steps_out: List[Dict[str, Any]] = []
    asks: List[Dict[str, Any]] = []
    stale: List[str] = []
    cat_tables = _catalog_tables(target)
    for s in d.get("steps") or []:
        text = _params.substitute(s["text"], prm, values, sql=False)
        recipes = []
        for r in s.get("recipes") or []:
            sql = _params.substitute(r["sql"], prm, values, sql=True)
            gone = [t for t in r.get("tables") or [] if cat_tables and t.upper() not in cat_tables and t.split(".")[-1] not in {x.split(".")[-1] for x in cat_tables}]
            if gone:
                stale.append(f"step {s['n']}: {', '.join(gone[:3])} not in this database's catalog")
            recipes.append({"sql": sql, "template": r["sql"], "tables": r.get("tables") or [], "purpose": r.get("purpose") or "", "stale": bool(gone), "has_placeholders": bool(model.placeholders(sql))})
        steps_out.append({**s, "text": text, "recipes": recipes})
        asks.append({"n": s["n"], "kind": s["kind"], "engine": s["engine"], "text": text[:140], "expects": list(s.get("expects") or ["text"]), "skill_id": int(skill["skill_id"]),
                     "step": s["n"], "condition": s.get("condition") or "always"})
    budget = _budget(steps_out, skill)
    return {"kind": "skill", "skill_id": int(skill["skill_id"]), "name": skill["name"], "slug": skill["slug"], "version": int(skill["version"]), "scope": skill.get("scope"),
            "params": prm, "values": values, "missing": missing, "errors": errors, "steps": steps_out, "decisions": d.get("decisions") or [],
            "contract": d.get("contract") or {}, "quality": d.get("quality") or {}, "stale": stale, "budget": budget, "rest": (rest_text or "").strip()[:400],
            "work": {"asks": asks, "order": [[str(a["n"])] for a in asks], "multi": len(asks) > 1, "skill": skill["name"]}, "estimate": store.estimate(int(skill["skill_id"])),
            "items": [{"skill_id": int(skill["skill_id"]), "name": skill["name"], "steps": [a["n"] for a in asks]}]}


def _catalog_tables(target: TargetConfig) -> set:
    try:
        from .. import catalog
        cat = catalog.get(target)
    except Exception:  # noqa: BLE001
        cat = None
    if not cat:
        return set()
    return {f"{t['schema']}.{t['table']}".upper() for t in cat.get("tables", [])}


def _budget(steps: List[Dict[str, Any]], skill: Dict[str, Any]) -> Dict[str, Any]:
    """Tool calls and minutes from the orchestrator profiles of the step kinds (one profile's worth per distinct kind,
    plus a per-step allowance), then the run history when it says more."""
    from .. import orchestrator
    s = get_config().settings
    kinds = [st["kind"] for st in steps]
    turns, minutes = 10, 2
    seen = set()
    for k in kinds:
        prof = orchestrator.PROFILES.get(k) or orchestrator.PROFILES.get("analysis")
        if k not in seen:
            turns += int(prof["max_turns"] * 0.5); minutes += int(prof["minutes"] * 0.5); seen.add(k)
        else:
            turns += 12; minutes += 4
    turns = max(30, turns); minutes = max(5, minutes)
    est = store.estimate(int(skill["skill_id"]))
    if est.get("runs"):
        minutes = max(minutes, int(est["elapsed_sec"] * 1.5 // 60) + 2)
    primary = next((p for p in orchestrator.PRIORITY if p in kinds), kinds[0] if kinds else "analysis")
    return {"max_turns": min(int(s.max_turns_cap), turns), "time_budget_sec": min(int(s.question_timeout_sec), minutes * 60), "profile": primary if primary in orchestrator.PROFILES else "analysis",
            "effort": "high"}


# --------------------------------------------------------------------------- #
# render for the brief
# --------------------------------------------------------------------------- #

def render(c: Dict[str, Any]) -> str:
    lines = [f"## Skill: {c['name']} (v{c['version']}; {len(c['steps'])} step{'s' if len(c['steps']) != 1 else ''}; {c['kind']})"]
    lines.append("This message runs a saved skill. Follow its steps IN ORDER; each step is an ask of the work plan and gets its own section of the answer, in order, titled by the step. "
                 "A recipe is the SELECT that worked for that step last time, with this run's inputs already substituted: start from it; adapt only if the data or the catalog changed, and say so. "
                 "Never change a recipe into anything but a single SELECT.")
    if c.get("values"):
        lines.append("Inputs: " + "; ".join(f"{k} = {v}" for k, v in c["values"].items()))
    if c.get("missing"):
        lines.append("Inputs NOT given and without a default: " + ", ".join(c["missing"]) + ". Ask ONCE with ask_user (offer sensible options: the last complete month, the last 90 days, the values find_values shows), "
                     "unless the brief says NO QUESTIONS -- then take the most recent complete period / the most common value and state the assumption.")
    if c.get("errors"):
        lines.append("Input problems: " + "; ".join(c["errors"]) + " -- ask once or use the default and say so.")
    if c.get("rest"):
        lines.append(f"Also in the message (apply it to the whole run): \"{c['rest']}\"")
    if c.get("decisions"):
        lines.append("Decisions baked into the skill: " + "; ".join(f"{d['k']} = {d['v']}" for d in c["decisions"]))
    if c.get("stale"):
        lines.append("STALE on this database (check the catalog with discover before using these recipes; say what does not transfer): " + "; ".join(c["stale"]))
    for s in c["steps"]:
        cond = " [only if the previous step produced something]" if s.get("condition") == "if_previous_produced" else ""
        lines.append(f"\nStep {s['n']} [{s['kind']}]{cond}: {s['text']}")
        if s.get("needs"):
            lines.append(f"  needs: {', '.join(s['needs'])} from the earlier steps")
        for i, r in enumerate(s.get("recipes") or []):
            flag = " (STALE: table missing here)" if r.get("stale") else (" (has unresolved {{placeholders}}: fill them from the inputs or ask)" if r.get("has_placeholders") else "")
            lines.append(f"  recipe {i + 1}{flag}" + (f" -- {r['purpose']}" if r.get("purpose") else "") + ":\n    " + re.sub(r"\s+", " ", r["sql"])[:900])
    if c.get("contract", {}).get("format"):
        lines.append(f"\nOutput format the skill delivers: {c['contract']['format']}")
    q = c.get("quality") or {}
    if q.get("min_grade"):
        lines.append(f"Quality bar: grade {q['min_grade']} or better (the critique layer checks figures against results; call critique(draft) before answering).")
    if c["kind"] == "stack":
        lines.append("\nThis is a STACK: the skills above run one after the other in one answer; an output named in 'needs' comes from the previous skill's datasets / charts (reuse them by name; "
                     "do not re-extract what the previous skill extracted). Where a later skill's decision differs from an earlier one's, the later skill's decision applies to its own steps; say so.")
    lines.append(f"\nBudget for this skill run: about {c['budget']['time_budget_sec'] // 60} minutes, at most {c['budget']['max_turns']} tool calls. End with one line per step: done / partial / skipped and why.")
    return "\n".join(lines)


def brief_view(c: Dict[str, Any]) -> Dict[str, Any]:
    return {"skill_id": c["skill_id"], "name": c["name"], "kind": c["kind"], "version": c["version"], "steps": len(c["steps"]), "values": c.get("values") or {}, "missing": c.get("missing") or [],
            "stale": len(c.get("stale") or []), "items": [{"skill_id": it["skill_id"], "name": it["name"], "steps": it["steps"]} for it in c.get("items") or []], "estimate": c.get("estimate") or {}}
