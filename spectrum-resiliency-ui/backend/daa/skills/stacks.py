"""
Stacks: skills in sequence. A stack is a skill of kind 'stack' whose definition holds `items`:
  [{skill_id, version (pinned or None = current), condition always|if_previous_produced, wiring {need: produced-by}, params {name: value}}]

  wire(items, user_id)       automatic wiring: what each skill needs (datasets, charts) is matched to what an earlier
                             skill produces, by kind; shown to the person, changeable per item
  validate_stack(...)        every item exists and is visible, no stack inside a stack, limits
  compile(...)               one combined plan: the skills' steps renumbered in sequence, parameters propagated by name
                             (the stack's values win, then the item's own, then the skill's defaults), decisions
                             composed (later skill wins for its own steps), budget summed, stale checks per skill
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from ..config import TargetConfig
from . import model, params as _params, store

log = logging.getLogger("daa.skills.stacks")


def _items_resolved(items: List[Dict[str, Any]], user_id: int, target: Optional[TargetConfig] = None, active_only: bool = True) -> List[Dict[str, Any]]:
    """v7.6: an archived skill is refused (the stack would run stale work silently); a private skill of another database
    is refused when a target is given (a private skill never crosses databases)."""
    out = []
    for it in items:
        sk = store.get(int(it["skill_id"]), user_id, active_only=False)
        if not sk:
            raise model.SkillError(f"skill {it['skill_id']} is not available to you (private to someone else, or deleted)")
        if active_only and sk.get("status") == "archived":
            raise model.SkillError(f"\"{sk['name']}\" is archived; restore it or remove it from the stack")
        if target is not None and sk.get("scope") == "private" and (sk.get("env_code"), sk.get("db_code")) != (target.env, target.db):
            raise model.SkillError(f"\"{sk['name']}\" is private to {sk.get('env_code')}/{sk.get('db_code')} and cannot run on {target.env}/{target.db}")
        if sk["definition"].get("kind") == "stack":
            raise model.SkillError(f"\"{sk['name']}\" is a stack; stacks hold skills, not other stacks")
        d = sk["definition"]
        pinned_ok = True
        if it.get("version") and int(it["version"]) != int(sk["version"]):
            pinned = store.version_definition(int(it["skill_id"]), int(it["version"]))
            if pinned:
                d = pinned
            else:
                pinned_ok = False                               # v7.6: a pruned pin falls back to the current version, and says so
        out.append({**it, "skill": sk, "definition": d, "pinned_ok": pinned_ok, "runs_version": int(it["version"]) if it.get("version") and pinned_ok else int(sk["version"])})
    return out


def wire(items: List[Dict[str, Any]], user_id: int) -> List[Dict[str, Any]]:
    """Fill each item's wiring: for every kind a skill's steps need, the latest earlier skill that produces it."""
    res = _items_resolved(items, user_id, active_only=False)
    produced_by: Dict[str, str] = {}
    out = []
    for it in res:
        needs = sorted({n for s in it["definition"].get("steps") or [] for n in (s.get("needs") or [])})
        wiring = dict(it.get("wiring") or {})
        unmet = []
        for n in needs:
            if n in wiring:
                continue
            if n in produced_by:
                wiring[n] = produced_by[n]
            else:
                unmet.append(n)
        for s in it["definition"].get("steps") or []:
            for p in s.get("produces") or []:
                produced_by[p] = it["skill"]["slug"]
        out.append({"skill_id": int(it["skill_id"]), "version": it.get("version"), "condition": it.get("condition") or "always", "wiring": wiring, "params": it.get("params") or {},
                    "name": it["skill"]["name"], "slug": it["skill"]["slug"], "needs": needs, "unmet": unmet, "pinned_ok": it.get("pinned_ok", True), "runs_version": it.get("runs_version"),
                    "archived": it["skill"].get("status") == "archived",
                    "produces": sorted({p for s in it["definition"].get("steps") or [] for p in (s.get("produces") or [])}),
                    "params_of_skill": [p["name"] for p in it["definition"].get("params") or []]})
    return out


def validate_stack(definition: Dict[str, Any], user_id: int) -> Dict[str, Any]:
    d = model.validate({**definition, "kind": "stack"})
    _items_resolved(d["items"], user_id)                        # raises on an archived or unavailable skill
    # the stack's own inputs: the union of the skills' inputs (same name = same input), unless already declared
    declared = {p["name"] for p in d.get("params") or []}
    merged = list(d.get("params") or [])
    for it in _items_resolved(d["items"], user_id):
        for p in it["definition"].get("params") or []:
            if p["name"] not in declared:
                merged.append(p); declared.add(p["name"])
    d["params"] = merged[: model.MAX_PARAMS]
    return d


def compile(stack: Dict[str, Any], values_given: Dict[str, Any], user_id: int, target: TargetConfig, rest_text: str = "") -> Dict[str, Any]:
    from . import invoke
    d = stack["definition"]
    items = wire(d.get("items") or [], user_id)
    res = {it["skill_id"]: r for it, r in zip(items, _items_resolved(d.get("items") or [], user_id, target=target, active_only=True))}
    prm = d.get("params") or []
    stack_values, missing_stack, errors = _params.resolve(prm, values_given)
    problems: List[str] = []
    steps_all: List[Dict[str, Any]] = []
    asks: List[Dict[str, Any]] = []
    stale: List[str] = []
    decisions: List[Dict[str, Any]] = []
    missing: List[str] = []
    turns = 10; seconds = 120
    out_items = []
    n = 0
    for it in items:
        r = res[it["skill_id"]]
        sk = {**r["skill"], "definition": r["definition"]}
        # v7.6: the item's saved values are its defaults; what the person typed for THIS run wins over them
        typed = {k: v for k, v in (values_given or {}).items() if k in stack_values}
        given = {**(it.get("params") or {}), **{k: v for k, v in stack_values.items() if k not in (it.get("params") or {})}, **typed}
        c = invoke.compile(sk, given, user_id, target)
        if c.get("errors"):
            problems += [f"{sk['name']}: {e}" for e in c["errors"]]
        if not r.get("pinned_ok", True):
            problems.append(f"{sk['name']}: pinned version {it.get('version')} no longer exists; running the current version {sk['version']}")
        first = n + 1
        for s, a in zip(c["steps"], c["work"]["asks"]):
            n += 1
            cond = s.get("condition") or "always"
            if first == n and it.get("condition") == "if_previous_produced" and out_items:
                cond = "if_previous_produced"
            needs_txt = ""
            if s.get("needs"):
                src = [f"{x} from {it['wiring'].get(x, 'an earlier skill')}" for x in s["needs"]]
                needs_txt = " (needs " + ", ".join(src) + ")"
            steps_all.append({**s, "n": n, "title": f"{sk['name']}: {s['title']}", "text": s["text"] + needs_txt, "condition": cond, "skill_name": sk["name"], "skill_step": s["n"]})
            asks.append({**a, "n": n, "text": (sk["name"] + ": " + a["text"])[:140], "condition": cond, "skill_id": int(sk["skill_id"]), "step": s["n"]})
        stale += [f"{sk['name']} -- {x}" for x in c["stale"]]
        missing += [m for m in c["missing"] if m not in missing]
        for dd in c["decisions"]:
            decisions = [x for x in decisions if x["k"] != dd["k"]] + [{**dd, "from": sk["name"]}]
        turns += c["budget"]["max_turns"]; seconds += c["budget"]["time_budget_sec"]
        out_items.append({"skill_id": int(sk["skill_id"]), "name": sk["name"], "version": int(r.get("runs_version") or sk["version"]), "steps": [a["n"] for a in asks if a["skill_id"] == int(sk["skill_id"])],
                          "condition": it.get("condition") or "always", "wiring": it["wiring"], "unmet": it["unmet"]})
    from ..config import get_config
    s = get_config().settings
    kinds = [st["kind"] for st in steps_all]
    from .. import orchestrator
    primary = next((p for p in orchestrator.PRIORITY if p in kinds), "analysis")
    return {"kind": "stack", "skill_id": int(stack["skill_id"]), "name": stack["name"], "slug": stack["slug"], "version": int(stack["version"]), "scope": stack.get("scope"),
            "params": prm, "values": stack_values, "missing": [m for m in missing if m not in stack_values], "errors": errors + problems, "steps": steps_all, "decisions": decisions,
            "contract": d.get("contract") or {}, "quality": d.get("quality") or {}, "stale": stale, "rest": (rest_text or "").strip()[:400],
            "budget": {"max_turns": min(int(s.max_turns_cap), turns), "time_budget_sec": min(int(s.question_timeout_sec), seconds), "profile": primary if primary in orchestrator.PROFILES else "analysis", "effort": "high"},
            "work": {"asks": asks, "order": [[str(a["n"])] for a in asks], "multi": len(asks) > 1, "skill": stack["name"]}, "estimate": store.estimate(int(stack["skill_id"])), "items": out_items}
