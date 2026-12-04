"""
Planning: the work packages that deliver every ask, in the order that is accurate first, fast second, cheap third.

  accuracy  verify the subjects before any work (intake did: existence, row counts, which attachment is which);
            data at the grain the asks need, once per subject, reconciled; every engine's handoff check and QA
            render must pass before an artifact is shown; edits go to the exact artifact and version resolved
  time      ONE question round for everything (the engines' design questions + the open references), data shared
            across the asks on the same subject, independent builds back to back without re-discovery, cheap edits
            of existing artifacts first so the user sees progress
  cost      budgets merged from the profiles of the asks involved, widened by the number of extra builds / edits,
            capped by the settings; nothing is re-extracted, re-planned or re-asked

The plan is rendered into the brief (what Claude follows) and a compact copy travels to the MCP server with the
budget (DAA_BUDGET) so the `curate` tool can audit coverage from inside the run.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

DATA_NEEDS = {
    "qa_sql": "documents", "etl_build": "documents", "sql_review": "documents", "change_impact": "documents", "explain": "documents",
    "dashboard": "extract", "report": "extract", "visualize": "extract", "file": "extract", "analysis": "extract", "compare": "extract",
    "profile": "profile", "lineage": "catalog", "lookup": "query", "sql_write": "catalog",
}
QUESTION_TOOLS = {"dashboard": "dashboard_questions", "report": "document_questions"}
EXPECTS = {
    "dashboard": ["dashboard"], "report": ["report"], "visualize": ["chart"], "file": ["file"],
    "qa_sql": ["file:sql|code"], "etl_build": ["file:sql|code", "file:md|text"], "sql_write": ["code"], "lineage": ["diagram|text"],
    "change_impact": ["text", "diagram|text"], "sql_review": ["text"], "profile": ["chart", "text"], "compare": ["text"], "analysis": ["text"], "lookup": ["text"], "explain": ["text"],
}


def plan(inf: Dict[str, Any], understanding: Optional[Dict[str, Any]], constraints: Dict[str, Any], docs: List[Dict[str, Any]]) -> Dict[str, Any]:
    asks = inf["asks"]
    no_questions = bool(constraints.get("no_questions"))
    packages: List[Dict[str, Any]] = []
    by_ask: Dict[int, Dict[str, Any]] = {}

    # data packages: one per subject group, with the kind of access the asks need
    groups = (inf.get("shared") or {}).get("data_groups") or []
    for g in groups:
        kinds = [a["kind"] for a in asks if a["n"] in g["asks"] and not a.get("edit")]
        if not kinds:
            continue
        needs = sorted({DATA_NEEDS.get(k, "extract") for k in kinds})
        if needs == ["query"] and len(kinds) == 1:
            continue                                   # a lone lookup runs its query inside its own package
        subj = g["subjects"]
        packages.append({"id": f"data:{g['group']}", "type": "data", "asks": list(g["asks"]), "needs": needs, "subjects": subj,
                         "title": "data for " + (", ".join(subj.get("tables") or []) or ", ".join(u["name"] for u in subj.get("uploads") or []) or ", ".join(subj.get("terms") or []) or "the subject of the question"),
                         "once": len(g["asks"]) > 1})
    # one question round
    qs = []
    for a in asks:
        if a.get("edit"):
            continue
        tool = QUESTION_TOOLS.get(a["kind"])
        if tool:
            qs.append({"ask": a["n"], "tool": tool, "what": f"{tool}(request='<ask {a['n']} brief>')"})
    inference_qs = list(inf.get("questions") or [])
    intent_qs = list((understanding or {}).get("questions") or []) if not inf.get("multi") else []
    if qs or inference_qs or intent_qs:
        packages.append({"id": "questions", "type": "questions", "asks": [q["ask"] for q in qs] + [int(str(q["id"]).split("_")[-1]) for q in inference_qs if str(q["id"]).split("_")[-1].isdigit()],
                         "engine_questions": qs, "reference_questions": inference_qs, "intent_questions": intent_qs, "skipped": no_questions,
                         "title": "ONE ask_user round" + (" (NO QUESTIONS is set: take the recommended options and list them as assumptions)" if no_questions else "")})
    # builds and edits
    for a in asks:
        if a.get("edit"):
            pk = {"id": f"edit:{a['n']}", "type": "edit", "asks": [a["n"]], "kind": a["kind"], "engine": a["engine"], "target": a["edit"]["resolved"], "confidence": a["edit"]["confidence"],
                  "title": f"ask {a['n']}: change to " + a["edit"]["resolved"]["describe"].split(" (")[0], "expects": _expects_for_edit(a["edit"]["resolved"])}
        else:
            pk = {"id": f"build:{a['n']}", "type": "build", "asks": [a["n"]], "kind": a["kind"], "engine": a["engine"], "title": f"ask {a['n']}: " + _label(a),
                  "expects": list(EXPECTS.get(a["kind"], ["text"])) + [x for s in a.get("also") or [] for x in EXPECTS.get(s, []) if x not in EXPECTS.get(a["kind"], [])],
                  "formats": list((a.get("constraints") or {}).get("formats") or [])}
        pk["depends_on"] = list(a.get("depends_on") or [])
        packages.append(pk)
        by_ask[a["n"]] = pk
    packages.append({"id": "curate", "type": "curate", "asks": [a["n"] for a in asks], "title": "curation: curate() -> every ask covered, answer grouped by ask"})
    order = _order(packages, asks)
    return {"priority": "accuracy > time > cost", "packages": packages, "order": order, "asks": len(asks), "multi": bool(inf.get("multi")),
            "notes": _notes(inf, packages), "verify": _verify(asks)}


def fallback(inf: Dict[str, Any]) -> Dict[str, Any]:
    a = inf["asks"][0] if inf.get("asks") else {"n": 1, "kind": "analysis", "engine": "data", "text": ""}
    pk = {"id": "build:1", "type": "build", "asks": [1], "kind": a["kind"], "engine": a["engine"], "title": "ask 1: " + _label(a), "expects": list(EXPECTS.get(a["kind"], ["text"])), "depends_on": [], "formats": []}
    return {"priority": "accuracy > time > cost", "packages": [pk, {"id": "curate", "type": "curate", "asks": [1], "title": "curation"}], "order": [["build:1"], ["curate"]], "asks": 1, "multi": False, "notes": [], "verify": []}


def _label(a: Dict[str, Any]) -> str:
    kind = {"report": "document", "visualize": "visual"}.get(a["kind"], a["kind"]).replace("_", " ")
    subj = ", ".join(a["subjects"].get("tables") or []) or ", ".join(u["name"] for u in a["subjects"].get("uploads") or []) or ", ".join(a["subjects"].get("terms") or [])
    return kind + (f" for {subj}" if subj else "") + (" (" + a["text"][:70] + ")" if len(a["text"]) <= 70 else " (" + a["text"][:67] + "...)")


def _expects_for_edit(target: Dict[str, Any]) -> List[str]:
    return {"document": ["report"], "dashboard": ["dashboard"], "visual": ["chart"], "chart": ["chart"], "file": ["file"], "upload": ["file"]}.get(target["kind"], ["text"])


def _order(packages: List[Dict[str, Any]], asks: List[Dict[str, Any]]) -> List[List[str]]:
    """Parallel groups in execution order. Independent edits first (fast, no data), then data, then the question
    round, then builds (independent ones together), then asks that depend on others, then curation."""
    ids = {p["id"]: p for p in packages}
    done: set = set()
    groups: List[List[str]] = []

    def take(pred) -> None:
        g = [p["id"] for p in packages if p["id"] not in done and pred(p)]
        if g:
            groups.append(g); done.update(g)

    def deps_ok(p: Dict[str, Any]) -> bool:
        return all(f"build:{d}" in done or f"edit:{d}" in done for d in p.get("depends_on") or [])

    take(lambda p: p["type"] == "edit" and not p.get("depends_on"))
    take(lambda p: p["type"] == "data")
    take(lambda p: p["type"] == "questions")
    for _ in range(len(packages)):
        before = len(done)
        take(lambda p: p["type"] in ("build", "edit") and deps_ok(p))
        if len(done) == before:
            break
    take(lambda p: p["type"] in ("build", "edit"))          # unresolved dependency cycles still get done
    take(lambda p: p["type"] == "curate")
    return groups


def _notes(inf: Dict[str, Any], packages: List[Dict[str, Any]]) -> List[str]:
    n: List[str] = []
    shared = (inf.get("shared") or {}).get("reused_data") or 0
    if shared:
        n.append(f"{shared} subject group(s) serve more than one ask: read / extract once, reuse the datasets and document parts for every ask on it.")
    builds = [p for p in packages if p["type"] == "build"]
    if len(builds) > 1:
        n.append(f"{len(builds)} builds: do them back to back; nothing from one build has to be re-discovered for the next (same catalog, same datasets, same documents).")
    edits = [p for p in packages if p["type"] == "edit"]
    if edits:
        n.append("Edits go to the exact artifact resolved below (new version, old versions kept); change only what the ask says.")
    if any(p["type"] == "questions" for p in packages):
        n.append("All questions in ONE ask_user call (max_questions=5-6): engine design questions plus the open references; never a second round.")
    if inf.get("unresolved"):
        n.append("Unresolved: " + "; ".join(f"ask {u['ask']}: {u['what']}" for u in inf["unresolved"]) + " -- state the reading taken, or ask in the one round.")
    return n


def _verify(asks: List[Dict[str, Any]]) -> List[str]:
    v: List[str] = []
    for a in asks:
        s = a["subjects"]
        if s.get("tables"):
            v.append(f"ask {a['n']}: {', '.join(s['tables'])} exist and are queryable (see the subject check above); describe_table before any SQL")
        if s.get("uploads"):
            v.append(f"ask {a['n']}: read doc_id {', '.join(str(u['doc_id']) for u in s['uploads'])} (document_outline) before writing anything about it")
        if a.get("edit"):
            v.append(f"ask {a['n']}: the target is {a['edit']['resolved']['describe']} -- get it first (get_document / get_dashboard / get_visual / list_charts), then change only what was asked")
    return v[:10]


# --------------------------------------------------------------------------- #
# Budget and the compact copy for the MCP server
# --------------------------------------------------------------------------- #

def widen(plan_: Dict[str, Any], work: Dict[str, Any], settings: Any, profiles: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Merge the phase budgets of every ask's profile into the orchestrator's plan and widen turns / time for the
    extra builds and edits (cost comes third: the budget must let every ask be delivered)."""
    kinds = [p.get("kind") for p in work.get("packages") or [] if p.get("kind")]
    phases = dict(plan_.get("phases") or {})
    for k in kinds:
        prof = profiles.get({"report": "report", "visualize": "visualize"}.get(k, k))
        if not prof:
            continue
        for ph, n in prof["phases"].items():
            phases[ph] = max(phases.get(ph, 0), n)
    builds = sum(1 for p in work.get("packages") or [] if p["type"] == "build")
    edits = sum(1 for p in work.get("packages") or [] if p["type"] == "edit")
    extra_b, extra_e = max(0, builds - 1), edits if builds else max(0, edits - 1)
    if extra_b or extra_e:
        phases["deliver"] = phases.get("deliver", 10) + 12 * extra_b + 6 * extra_e
        phases["query"] = phases.get("query", 8) + 4 * extra_b
        phases["analyze"] = phases.get("analyze", 8) + 4 * extra_b
        phases["discover"] = phases.get("discover", 10) + 2 * extra_b
    max_turns = min(int(settings.max_turns_cap), max(int(plan_.get("max_turns") or 0), sum(phases.values()) + 10) + 25 * extra_b + 10 * extra_e)
    minutes = min(int(settings.question_timeout_sec // 60), int(plan_.get("time_budget_sec") or 0) // 60 + 20 * extra_b + 8 * extra_e)
    out = dict(plan_)
    out.update({"phases": phases, "max_turns": max_turns, "time_budget_sec": minutes * 60})
    if work.get("multi"):
        out["effort"] = "high"
        out["guidance"] = (f"{work.get('asks')} asks in one message: follow the work plan in the brief (edits first, data once per subject, ONE question round, "
                           f"builds back to back, curate() before the answer). ") + str(plan_.get("guidance") or "")
    return out


def compact(work: Dict[str, Any], asks: List[Dict[str, Any]]) -> Dict[str, Any]:
    """What the MCP server needs for the in-run coverage audit (small: it travels in an environment variable)."""
    return {"asks": [{"n": a["n"], "kind": a["kind"], "engine": a["engine"], "text": a["text"][:140],
                      "expects": next((p.get("expects") for p in work["packages"] if a["n"] in p["asks"] and p["type"] in ("build", "edit")), ["text"]),
                      **({"edit": {"kind": a["edit"]["resolved"]["kind"], "id": a["edit"]["resolved"]["id"]}} if a.get("edit") else {})} for a in asks],
            "order": work.get("order"), "multi": work.get("multi")}


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #

def render(work: Dict[str, Any], asks: List[Dict[str, Any]]) -> str:
    ids = {p["id"]: p for p in work["packages"]}
    lines = [f"## Work plan ({work['asks']} ask{'s' if work['asks'] != 1 else ''}; priority: {work['priority']})"]
    for a in asks:
        subj = ", ".join(a["subjects"].get("tables") or []) or ", ".join(f"{u['name']} (doc_id {u['doc_id']})" for u in a["subjects"].get("uploads") or []) or ", ".join(a["subjects"].get("terms") or [])
        bits = [f"ask {a['n']} [{ {'report': 'document', 'visualize': 'visual'}.get(a['kind'], a['kind']) }]: \"{a['text'][:140]}\""]
        if a.get("edit"):
            bits.append(f"-> change to {a['edit']['resolved']['describe']} (reference confidence {a['edit']['confidence']}: {a['edit']['why']})")
        elif subj:
            bits.append(f"-> subject: {subj}" + (f" (inherited from ask {a['subjects']['inherited_from']})" if a["subjects"].get("inherited_from") else ""))
        elif a["subjects"].get("placeholder") or a["subjects"].get("unresolved"):
            bits.append(f"-> subject not settled ('{a['subjects'].get('unresolved') or a['subjects'].get('placeholder')}'): see the question")
        if a.get("missing_reference"):
            bits.append(f"-> refers to something that does not exist here yet ({a['missing_reference']['why']}): build it new and say so")
        if a.get("window"):
            bits.append(f"window {a['window']}")
        c = a.get("constraints") or {}
        cons = [f"{k.replace('_', ' ')}: {', '.join(map(str, v)) if isinstance(v, list) else v}" for k, v in c.items() if v and k not in ("time_window",)]
        if cons:
            bits.append("constraints: " + "; ".join(cons))
        if a.get("depends_on"):
            bits.append("after ask " + ", ".join(map(str, a["depends_on"])))
        lines.append("- " + " ".join(bits))
    if work.get("verify"):
        lines.append("Verify first: " + " | ".join(work["verify"][:6]))
    lines.append("Order of work (packages in the same step are independent: do them one after another without re-discovery):")
    for i, grp in enumerate(work["order"], 1):
        parts = []
        for pid in grp:
            p = ids[pid]
            if p["type"] == "data":
                parts.append(f"[data] {p['title']} (asks {', '.join(map(str, p['asks']))}; {', '.join(p['needs'])}" + ("; ONCE, reused" if p.get("once") else "") + ")")
            elif p["type"] == "questions":
                parts.append(f"[questions] {p['title']}: " + "; ".join([q["what"] for q in p["engine_questions"]] + [f"reference question for ask {q['id'].split('_')[-1]}" for q in p["reference_questions"]] + (["intent question"] if p.get("intent_questions") else [])))
            elif p["type"] == "curate":
                parts.append("[curate] " + p["title"])
            else:
                parts.append(f"[{p['type']}] {p['title']}")
        lines.append(f"{i}. " + " || ".join(parts))
    for n in work.get("notes") or []:
        lines.append("- " + n)
    return "\n".join(lines)
