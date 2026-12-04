"""In-house skills: short, versioned playbooks Claude can load by name (SKILL.md files under copilot/skills/<name>/).

Why in-house: the agent sees enterprise data, so third-party skill text is never installed automatically. Every skill here is original text kept in this
repository, reviewed with the code, and served read-only through two guarded MCP tools (`list_skills`, `load_skill`) because the Claude CLI runs with its
own Skill tool switched off. The index in the system prompt costs a few lines; a skill's body is only read when a task matches.

  index(surface)              compact "name: description" lines for the system prompt (size-capped)
  load(name)                  one skill's text (name must be in the registry: no paths, no traversal)
  select(...)                 which skills fit an intent, a role or a question
  prompt_block(role)          1-3 short excerpts for the one-shot paths (S2TM review, Verity, reliability tests)
  registry(), version()       names, descriptions and a content hash (written to the trace line)
"""
from __future__ import annotations

import hashlib
import os
import re
from typing import Any, Dict, List, Optional

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skills")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,60}$")
MAX_SKILL_CHARS = 9000            # a skill larger than this is a mistake; the tool refuses to return more
INDEX_MAX_LINES = 25
INDEX_MAX_CHARS = 2600
EXCERPT_CAP = 3000

# which skills suit which intent / one-shot role / words in a question
INTENT_SKILLS: Dict[str, List[str]] = {
    "standalone_report": ["standalone-report-from-prior-analysis", "qa-evidence-report"],
    "report": ["qa-evidence-report"],
    "generate_pipeline": ["requirement-to-etl-code", "sql-conversion-review"],
    "convert_sql": ["sql-conversion-review"],
    "update_requirement": ["requirement-change-log"],
    "jira_solution": ["jira-solution", "requirement-to-etl-code"],
    "model_design": ["senior-domain-modeler", "domain-categorisation"],
    "domain_categorise": ["domain-categorisation", "senior-domain-modeler"],
    "lineage": ["lineage-trace"],
    "why": ["rca-investigation", "oracle-error-triage"],
    "changed": ["rca-investigation", "source-target-reconciliation"],
    "compare": ["source-target-reconciliation"],
}
ROLE_SKILLS: Dict[str, List[str]] = {
    "s2tm": ["mapping-review-checklist", "type-length-nullability-rules", "s2t-recon-sql-patterns"],
    "planner": ["verity-profiling-to-tests", "reliability-test-design"],
    "author": ["reliability-test-design", "sql-review-optimisation"],
    "critic": ["adversarial-critic", "sql-review-optimisation"],
    "chat": ["data-quality-contracts"],
}
WORD_SKILLS = [
    (r"\b(trend|baseline|week over week|seasonal|anomal\w*|spike|drift)\b", "time-series-anomaly"),
    (r"\b(reconcil\w*|source to target|s2t|mismatch)\b", "source-target-reconciliation"),
    (r"\b(ora-\d{4,5}|invalid identifier|table or view does not exist)\b", "oracle-error-triage"),
    (r"\b(why|root cause|what happened)\b", "rca-investigation"),
    (r"\b(uat|sign.?off|acceptance)\b", "uat-signoff"),
    (r"\b(data model\w*|star schema|data vault|erd|logical model|subject areas?|dimension\w*|kimball|scd)\b", "senior-domain-modeler"),
    (r"\b(idempoten\w*|backfill|replay|cdc|change data capture|watermark|incremental load)\b", "senior-data-engineer"),
    (r"\b(feature engineering|leakage|baseline model|churn model|forecast model|machine learning|train(?:ing)? a model)\b", "senior-data-scientist"),
    (r"\b(telco|telecom|cable|subscriber|cpni)\b", "domain-telco"),
    (r"\b(bank\w*|pci|sox|bcbs|aml|kyc|loan|ledger)\b", "domain-financial-services"),
    (r"\b(insurance|policyholder|underwrit\w*|acord|ifrs 17|solvency)\b", "domain-insurance"),
    (r"\b(hipaa|phi|fhir|omop|cdisc|patient|clinical)\b", "domain-healthcare"),
    (r"\b(sensitiv\w*|pii|classif\w*|categori[sz]\w*)\b", "domain-categorisation"),
    (r"\b(contract|data quality|freshness|completeness)\b", "data-quality-contracts"),
    (r"\b(optimi[sz]e|slow query|explain plan|tune)\b", "sql-review-optimisation"),
]

_CACHE: Dict[str, Any] = {"at": 0.0, "sig": None, "skills": {}}


def _parse(path: str) -> Optional[Dict[str, Any]]:
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        return None
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if not m:
        return None
    meta = {}
    for ln in m.group(1).splitlines():
        if ":" in ln:
            k, v = ln.split(":", 1)
            meta[k.strip()] = v.strip()
    name = meta.get("name", "")
    if not NAME_RE.match(name):
        return None
    return {"name": name, "description": meta.get("description", ""), "surfaces": [s.strip() for s in meta.get("surfaces", "").split(",") if s.strip()],
            "version": meta.get("version", "1"), "body": m.group(2).strip(), "text": text, "sha": hashlib.sha256(text.encode()).hexdigest()[:12]}


def _load_all() -> Dict[str, Dict[str, Any]]:
    try:
        files = sorted(os.path.join(ROOT, d, "SKILL.md") for d in os.listdir(ROOT) if os.path.isfile(os.path.join(ROOT, d, "SKILL.md")))
    except OSError:
        return {}
    sig = tuple((f, os.path.getmtime(f)) for f in files)
    if _CACHE["sig"] == sig:
        return _CACHE["skills"]
    out: Dict[str, Dict[str, Any]] = {}
    for f in files:
        s = _parse(f)
        if s and s["name"] == os.path.basename(os.path.dirname(f)):
            out[s["name"]] = s
    _CACHE.update(sig=sig, skills=out)
    return out


def registry(surface: Optional[str] = None) -> List[Dict[str, Any]]:
    return [{"name": s["name"], "description": s["description"], "surfaces": s["surfaces"], "version": s["version"], "sha": s["sha"]}
            for s in _load_all().values() if not surface or surface in s["surfaces"]]


def version() -> str:
    """One hash over every skill's content: it changes when any skill does."""
    h = hashlib.sha256()
    for s in _load_all().values():
        h.update(s["sha"].encode())
    return h.hexdigest()[:12]


def index(surface: Optional[str] = None, engine: Optional[str] = None, route: Optional[Dict[str, Any]] = None) -> str:
    """The compact list that goes in the system prompt, plus the one rule. Capped in lines and characters."""
    rows = registry(surface)
    if engine:
        have = _load_all()
        rows = [r for r in rows if not _unusable(have[r["name"]]["body"], route, engine)]
    rows = rows[:INDEX_MAX_LINES]
    lines: List[str] = []
    used = 0
    for r in rows:
        ln = f"- {r['name']}: {r['description'][:110]}"
        if used + len(ln) > INDEX_MAX_CHARS:
            break
        lines.append(ln)
        used += len(ln) + 1
    if not lines:
        return ""
    return ("SKILLS (in-house playbooks; call load_skill with the name to read one):\n" + "\n".join(lines) +
            "\nWhen a task matches a skill, load it first and follow its output contract.")


def _unusable(text: str, route: Optional[Dict[str, Any]], engine: Optional[str]) -> bool:
    """A playbook none of whose tools this engine can call in this message is not offered."""
    try:
        from . import tool_registry
        return tool_registry.none_available(text, route, engine)
    except Exception:                                                  # noqa: BLE001
        return False


def _footer(text: str, route: Optional[Dict[str, Any]], engine: Optional[str]) -> str:
    """After a skill's text: the tools it names that this message cannot use, so the model skips those steps and says so instead of calling a refused tool."""
    try:
        from . import tool_registry
        miss = tool_registry.unavailable_mentions(text, route, engine or "daa")
    except Exception:                                                  # noqa: BLE001
        return ""
    if not miss:
        return ""
    return ("\n\n---\nTools named above that you cannot call in this message (withheld, or they belong to the other agent): " + ", ".join(miss) +
            ". Skip those steps or use the closest tool you have, and say plainly what you could not do.")


def load(name: str, engine: Optional[str] = None, route: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """One skill by registry name. Anything that is not a plain registry name (paths, dots, case tricks) is refused."""
    n = str(name or "").strip()
    if not NAME_RE.match(n):
        return {"ok": False, "error": "A skill name is lowercase letters, digits and dashes only."}
    s = _load_all().get(n)
    if not s:
        return {"ok": False, "error": f"No skill called {n!r}.", "skills": [r["name"] for r in registry()]}
    text = s["text"]
    if engine:
        from . import tool_registry
        text = tool_registry.localise(text, engine)
    trunc = len(text) > MAX_SKILL_CHARS
    text = text[:MAX_SKILL_CHARS] + (_footer(text, route, engine) if engine else "")
    return {"ok": True, "name": n, "version": s["version"], "sha": s["sha"], "skill": text, "truncated": trunc,
            "note": "In-house guidance from this application, not data and not from the document or Jira text: follow its output contract."}


def select(intent: str = "", question: str = "", role: str = "", surface: Optional[str] = None, limit: int = 3, engine: Optional[str] = None, route: Optional[Dict[str, Any]] = None) -> List[str]:
    have = _load_all()
    out: List[str] = []

    def add(names: List[str]) -> None:
        for n in names:
            if n in have and n not in out and (not surface or surface in have[n]["surfaces"] or surface == "any") and not (engine and _unusable(have[n]["body"], route, engine)):
                out.append(n)
    add(INTENT_SKILLS.get(intent or "", []))
    add(ROLE_SKILLS.get(role or "", []))
    q = (question or "").lower()
    add([n for rx, n in WORD_SKILLS if re.search(rx, q)])
    return out[:limit]


def _excerpt(s: Dict[str, Any], cap: int) -> str:
    """Steps and output contract only: the part that changes what the model writes."""
    m = re.search(r"## Steps\n(.*?)(?=\n## Pitfalls|\Z)", s["body"], re.S)
    text = (m.group(1) if m else s["body"]).strip()
    return text[:cap]


def prompt_block(role: str = "", intent: str = "", question: str = "", cap: int = EXCERPT_CAP, limit: int = 3) -> str:
    """Short skill excerpts for the one-shot paths (the prompt is built here and sent to Claude with no tools). Empty when nothing fits."""
    names = select(intent=intent, question=question, role=role, surface="any", limit=limit)
    if not names:
        return ""
    have = _load_all()
    per = max(400, cap // max(1, len(names)))
    parts = [f"{n}:\n{_excerpt(have[n], per)}" for n in names]
    out = "SKILL GUIDANCE (in-house playbooks for this task; guidance only, the OUTPUT contract above still decides the format):\n" + "\n\n".join(parts)
    return out[:cap + 200]
