"""The skill definition: shape, validation, limits, rendering for the brief."""
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Optional, Tuple

MAX_STEPS = 8
MAX_STACK_ITEMS = 6
MAX_PARAMS = 8
MAX_RECIPES_PER_STEP = 3
MAX_TRIGGERS = 6
SCOPES = ("private", "team", "standard")
KINDS = ("skill", "stack")
STEP_KINDS = ("profile", "analysis", "lookup", "visualize", "dashboard", "report", "file", "qa_sql", "etl_build", "sql_review", "change_impact", "compare", "lineage", "sql_write", "explain")
ENGINE_OF = {"dashboard": "dashboard", "report": "document", "visualize": "visual", "file": "file", "profile": "analysis", "analysis": "analysis", "lookup": "data",
             "qa_sql": "sql", "etl_build": "etl", "sql_review": "sql", "change_impact": "sql", "compare": "analysis", "lineage": "catalog", "sql_write": "sql", "explain": "documents"}
PRODUCES = {"profile": ["chart", "text"], "analysis": ["dataset", "text"], "lookup": ["text"], "visualize": ["chart"], "dashboard": ["dashboard"], "report": ["report"], "file": ["file"],
            "qa_sql": ["code"], "etl_build": ["file", "code"], "sql_review": ["text"], "change_impact": ["text"], "compare": ["text"], "lineage": ["diagram"], "sql_write": ["code"], "explain": ["text"]}
NEEDS = {"visualize": ["dataset"], "dashboard": ["dataset"], "report": ["dataset", "chart"], "file": ["dataset"], "compare": ["dataset"]}
CONDITIONS = ("always", "if_previous_produced")
GRADE_ORDER = {"A": 4, "B": 3, "C": 2, "D": 1}


class SkillError(ValueError):
    pass


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")
    return s[:60] or "skill"


def new_definition(name: str, description: str = "", kind: str = "skill") -> Dict[str, Any]:
    return {"v": 1, "kind": kind, "name": (name or "").strip()[:120], "slug": slugify(name), "description": (description or "").strip()[:600],
            "triggers": [], "params": [], "steps": [], "decisions": [], "contract": {"order": "steps", "sections": True}, "quality": {"min_grade": None},
            "items": [], "notes": ""}


def validate(d: Dict[str, Any]) -> Dict[str, Any]:
    """Normalise and check a definition; raises SkillError with a plain sentence. Returns the clean copy."""
    if not isinstance(d, dict):
        raise SkillError("the skill definition must be an object")
    out = copy.deepcopy(d)
    out["v"] = 1
    out["kind"] = out.get("kind") or "skill"
    if out["kind"] not in KINDS:
        raise SkillError(f"kind must be one of {', '.join(KINDS)}")
    out["name"] = str(out.get("name") or "").strip()[:120]
    if len(out["name"]) < 2:
        raise SkillError("give the skill a name (2 to 120 characters)")
    out["slug"] = slugify(out.get("slug") or out["name"])
    out["description"] = str(out.get("description") or "").strip()[:600]
    trig = [re.sub(r"\s+", " ", str(t)).strip().lower()[:60] for t in out.get("triggers") or [] if str(t).strip()]
    out["triggers"] = list(dict.fromkeys(trig))[:MAX_TRIGGERS]
    from . import params as _p
    out["params"] = [_p.normalize_param(p) for p in (out.get("params") or [])[:MAX_PARAMS]]
    names = [p["name"] for p in out["params"]]
    if len(set(names)) != len(names):
        raise SkillError("two inputs have the same name")
    if out["kind"] == "skill":
        steps = out.get("steps") or []
        if not steps:
            raise SkillError("a skill needs at least one step")
        if len(steps) > MAX_STEPS:
            raise SkillError(f"a skill has at most {MAX_STEPS} steps")
        out["steps"] = [normalize_step(s, i + 1) for i, s in enumerate(steps)]
        out["items"] = []
    else:
        items = out.get("items") or []
        if not items:
            raise SkillError("a stack needs at least one skill")
        if len(items) > MAX_STACK_ITEMS:
            raise SkillError(f"a stack has at most {MAX_STACK_ITEMS} skills")
        clean = []
        for i, it in enumerate(items):
            if not isinstance(it, dict) or not it.get("skill_id"):
                raise SkillError(f"stack item {i + 1} has no skill")
            cond = str(it.get("condition") or "always")
            if cond not in CONDITIONS:
                raise SkillError(f"stack item {i + 1}: condition must be {' or '.join(CONDITIONS)}")
            clean.append({"skill_id": int(it["skill_id"]), "version": (int(it["version"]) if it.get("version") else None), "condition": cond,
                          "wiring": {str(k)[:40]: str(v)[:40] for k, v in (it.get("wiring") or {}).items()}, "params": {str(k)[:40]: v for k, v in (it.get("params") or {}).items()}})
        out["items"] = clean
        out["steps"] = []
    decs = []
    for dd in out.get("decisions") or []:
        if isinstance(dd, dict) and dd.get("k") and dd.get("v"):
            decs.append({"k": str(dd["k"]).strip().lower()[:200], "v": str(dd["v"]).strip()[:2000]})
    out["decisions"] = decs[:12]
    q = out.get("quality") or {}
    # v7.6: a skill carries a quality bar only when the author set one (no silent Thinking floor on every skill)
    mg = str(q.get("min_grade") or "").upper()
    out["quality"] = {"min_grade": mg if mg in GRADE_ORDER else None}
    out["contract"] = {"order": "steps", "sections": bool((out.get("contract") or {}).get("sections", True)),
                       **({"format": str((out.get("contract") or {}).get("format"))[:40]} if (out.get("contract") or {}).get("format") else {})}
    out["notes"] = str(out.get("notes") or "")[:1000]
    out.pop("meta", None)                                       # drafting metadata never reaches the store
    # placeholders in steps must name declared inputs (or the derived forms of one)
    declared = set(names)
    for s in out["steps"]:
        for ph in placeholders(s["text"]) | {ph for r in s["recipes"] for ph in placeholders(r["sql"])}:
            if ph.split(".")[0] not in declared:
                raise SkillError(f"step {s['n']} uses {{{{{ph}}}}} but there is no input named {ph.split('.')[0]} -- add the input back or replace the placeholder")
    return out


def steps_using(d: Dict[str, Any], name: str) -> List[int]:
    """Step numbers whose text or recipes reference input `name` (or a derived form of it)."""
    out = []
    for i, s in enumerate(d.get("steps") or []):
        refs = placeholders(s.get("text") or "") | {ph for r in s.get("recipes") or [] for ph in placeholders((r.get("sql") if isinstance(r, dict) else r) or "")}
        if any(ph.split(".")[0] == name for ph in refs):
            out.append(int(s.get("n") or i + 1))
    return out


def lint(d: Dict[str, Any]) -> List[str]:
    """Plain-sentence warnings about a valid definition (nothing here stops a save): inputs no step uses, required
    inputs with neither default nor example, recipes still holding a literal that looks like a month or a date,
    steps that query data without a recipe."""
    out: List[str] = []
    if d.get("kind") != "skill":
        return out
    steps = d.get("steps") or []
    for p in d.get("params") or []:
        if not steps_using(d, p["name"]):
            out.append(f"input {p['name']} is not used by any step (remove it or reference {{{{{p['name']}}}}} in a step or recipe)")
        elif p.get("required") and p.get("default") is None and not p.get("example") and p.get("type") not in ("month", "date", "window"):
            out.append(f"input {p['name']} is required but has no default or example; the skill will ask for it every run")
    for s in steps:
        for r in s.get("recipes") or []:
            sql = (r.get("sql") if isinstance(r, dict) else r) or ""
            lits = set(re.findall(r"'(\d{4}-\d{2}(?:-\d{2})?)'", sql))
            if lits and not placeholders(sql):
                out.append(f"step {s.get('n')}: a recipe still has the literal {sorted(lits)[0]!r}; make it an input so the skill does not always report that period")
        if s.get("kind") in ("profile", "analysis", "lookup", "visualize", "compare") and not s.get("recipes"):
            out.append(f"step {s.get('n')} ({s.get('kind')}) has no recipe; the agent will write the query from the description")
    return out[:12]


def guard_recipes(d: Dict[str, Any], target: Any) -> List[str]:
    """Each recipe, with the inputs' defaults/examples substituted, must pass the SQL guard for the target (SELECT only,
    allowed schemas). Returns problems as plain sentences; the caller decides whether they block a save. Nothing is
    executed."""
    from .. import sql_guard
    from . import params as _p
    probs: List[str] = []
    if d.get("kind") != "skill" or target is None:
        return probs
    values: Dict[str, Any] = {}
    for p in d.get("params") or []:
        v = p.get("default") if p.get("default") is not None else p.get("example")
        if v is not None and str(v) != "":
            values[p["name"]] = v
    try:
        vals, _missing, _errs = _p.resolve(d.get("params") or [], values)
    except Exception:  # noqa: BLE001
        vals = dict(values)
    for p in d.get("params") or []:                             # unknown values: a harmless stand-in so the guard can parse
        if p["name"] not in vals or vals[p["name"]] in (None, ""):
            vals[p["name"]] = {"number": 1, "table": (getattr(target, "default_schema", None) or "X") + ".T", "month": "2000-01", "date": "2000-01-01", "window": "30 days"}.get(p.get("type"), "x")
    for s in d.get("steps") or []:
        for i, r in enumerate(s.get("recipes") or []):
            sql = (r.get("sql") if isinstance(r, dict) else r) or ""
            try:
                filled = _p.substitute(sql, d.get("params") or [], vals, sql=True)
                sql_guard.validate(filled, getattr(target, "allowed_schemas", []) or [], getattr(target, "default_schema", None), int(getattr(target, "row_cap", 1000) or 1000))
            except Exception as e:  # noqa: BLE001
                probs.append(f"step {s.get('n')} recipe {i + 1} would be refused by the SQL guard: {str(e)[:160]}")
    return probs[:12]


def normalize_step(s: Any, n: int) -> Dict[str, Any]:
    if isinstance(s, str):
        s = {"text": s}
    if not isinstance(s, dict):
        raise SkillError(f"step {n} must be text or an object")
    text = re.sub(r"[ \t]+", " ", str(s.get("text") or "")).strip()
    if len(text) < 3:
        raise SkillError(f"step {n} needs a description")
    kind = str(s.get("kind") or guess_kind(text))
    if kind not in STEP_KINDS:
        kind = "analysis"
    recipes = []
    for r in (s.get("recipes") or [])[:MAX_RECIPES_PER_STEP]:
        if isinstance(r, str):
            r = {"sql": r}
        sql = str(r.get("sql") or "").strip()
        if not sql:
            continue
        if not re.match(r"^\s*(select|with)\b", sql, re.I):
            raise SkillError(f"step {n}: a recipe must be a SELECT (or WITH ... SELECT)")
        if ";" in sql.rstrip(";"):
            raise SkillError(f"step {n}: a recipe holds one statement only")
        recipes.append({"sql": sql[:6000], "tables": [str(t).upper() for t in (r.get("tables") or [])][:12], "purpose": str(r.get("purpose") or "")[:200],
                        "fingerprint": str(r.get("fingerprint") or "")[:64]})
    produces = [str(x) for x in (s.get("produces") or PRODUCES.get(kind, ["text"]))][:4]
    needs = [str(x) for x in (s.get("needs") or NEEDS.get(kind, []))][:4]
    return {"n": n, "title": str(s.get("title") or title_of(text))[:80], "text": text[:1200], "kind": kind, "engine": ENGINE_OF.get(kind, "data"),
            "expects": list(s.get("expects") or expects_for(kind)), "recipes": recipes, "produces": produces, "needs": needs,
            "condition": str(s.get("condition") or "always") if str(s.get("condition") or "always") in CONDITIONS else "always"}


def expects_for(kind: str) -> List[str]:
    from ..request import planning
    return list(planning.EXPECTS.get(kind, ["text"]))


_KIND_WORDS = [("dashboard", r"\bdashboards?\b"), ("report", r"\b(reports?|documents?|pdf|word doc|memo|briefs?|write-?ups?|decks?|summary document)\b"),
               ("profile", r"\b(profil\w*|data quality|dq\b|anomal\w*|null rates?|freshness|drift|outliers?|data checks?)"),
               ("qa_sql", r"\b(qa sql|validation sql|validat\w* the (load|mapping)|qa quer\w*)"), ("etl_build", r"\b(load sql|informatica|etl|mapping build|staging)\b"), ("change_impact", r"\b(impact|cr\b|change request)\b"),
               ("sql_review", r"\breview\w* (the )?(sql|mapping|logic)\b"), ("lineage", r"\blineage\b"), ("compare", r"\b(compar\w*|reconcil\w*|versus|vs\.?|difference between)\b"),
               ("file", r"\b(excel|xlsx|csv|export\w*|download\w*|spreadsheets?)\b"), ("visualize", r"\b(charts?|graphs?|plots?|visuals?|visualiz\w*|trend line|bar chart|pie)\b"), ("sql_write", r"\b(write (a |the )?(sql|query)|give me (a |the )?(sql|query))\b"),
               ("lookup", r"\b(how many|what is|which|lists?|count of|total)\b"), ("analysis", r"\b(analy\w*|break ?downs?|by region|by channel|per\b|top \d+|trends?|extract\w*)\b")]


def guess_kind(text: str) -> str:
    low = (text or "").lower()
    for kind, rx in _KIND_WORDS:
        if re.search(rx, low):
            return kind
    return "analysis"


def title_of(text: str) -> str:
    t = re.sub(r"\{\{[^}]+\}\}", "…", text or "").strip()
    t = re.split(r"[.;:\n]", t)[0]
    return (t[:1].upper() + t[1:])[:80]


def placeholders(text: str) -> set:
    return {m.group(1).strip() for m in re.finditer(r"\{\{\s*([a-zA-Z_][\w.]*)\s*\}\}", text or "")}


def summary(d: Dict[str, Any]) -> Dict[str, Any]:
    """The compact card shape for lists."""
    return {"name": d.get("name"), "slug": d.get("slug"), "kind": d.get("kind"), "description": d.get("description"), "triggers": d.get("triggers") or [],
            "params": [{"name": p["name"], "type": p["type"], "label": p.get("label"), "required": p.get("required", True), "default": p.get("default")} for p in d.get("params") or []],
            "steps": [{"n": s["n"], "title": s["title"], "kind": s["kind"], "produces": s.get("produces")} for s in d.get("steps") or []],
            "items": d.get("items") or [], "decisions": d.get("decisions") or [], "quality": d.get("quality")}


def diff_versions(a: Dict[str, Any], b: Dict[str, Any]) -> List[str]:
    """Plain-English lines describing what changed from a to b."""
    out: List[str] = []
    if a.get("name") != b.get("name"):
        out.append(f"renamed from \"{a.get('name')}\" to \"{b.get('name')}\"")
    if a.get("description") != b.get("description"):
        out.append("description changed")
    pa = {p["name"]: p for p in a.get("params") or []}; pb = {p["name"]: p for p in b.get("params") or []}
    for n in pb.keys() - pa.keys():
        out.append(f"input {n} added")
    for n in pa.keys() - pb.keys():
        out.append(f"input {n} removed")
    for n in pa.keys() & pb.keys():
        if pa[n].get("default") != pb[n].get("default"):
            out.append(f"default of {n}: {pa[n].get('default')} → {pb[n].get('default')}")
    sa, sb = a.get("steps") or [], b.get("steps") or []
    for i in range(max(len(sa), len(sb))):
        x = sa[i] if i < len(sa) else None; y = sb[i] if i < len(sb) else None
        if x and not y:
            out.append(f"step {i + 1} removed")
        elif y and not x:
            out.append(f"step {i + 1} added: {y['title']}")
        elif x and y and x.get("text") != y.get("text"):
            out.append(f"step {i + 1} changed: {y['title']}")
    if (a.get("decisions") or []) != (b.get("decisions") or []):
        out.append("decisions changed")
    qa, qb = (a.get("quality") or {}).get("min_grade"), (b.get("quality") or {}).get("min_grade")
    if qa != qb:
        out.append(f"quality bar: {qa or 'none'} → {qb or 'none'}")
    if (a.get("triggers") or []) != (b.get("triggers") or []):
        out.append("triggers changed")
    ra = [r.get("sql") for st in a.get("steps") or [] for r in st.get("recipes") or []]
    rb = [r.get("sql") for st in b.get("steps") or [] for r in st.get("recipes") or []]
    if ra != rb:
        out.append("recipes changed")
    if (a.get("items") or []) != (b.get("items") or []):
        out.append("stack order / wiring changed")
    return out or ["no visible change"]
