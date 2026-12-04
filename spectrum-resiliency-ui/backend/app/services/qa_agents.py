"""Verity Loop prompts and parsing (qa-agents-v1).

Claude plays three roles that talk to each other through the Studio; the Studio
plays the other three itself, so nothing reaches the database unchecked:

  Planner   (Claude)  reads the table profile, says what could go wrong, plans checks
  QA        (Claude)  writes one read-only Oracle SELECT per planned check
  Guard     (Studio) rejects anything that is not a single SELECT/WITH
  Executor  (Studio) runs the SELECTs with the existing timeout and row cap
  Critic    (Claude)  reviews each test against its result: keep / fix / drop,
                     and names checks that are missing
  QA (fix)  (Claude)  rewrites the tests the Critic sent back; they run again
  Reporter  (Studio) the shareable QA report

Context goes to Claude in labelled JSON blocks (<<<NAME ... NAME>>>) and each
role answers with one JSON object followed by an end marker, so the bridge can
stop reading as soon as the answer is complete.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from . import glean_prompt as gp
from .sql_safety import SqlSafetyError, guard_select_only

VERSION = "1.0.0"
END = {"planner": "===PLANNER_END===", "extend": "===PLANNER_MORE_END===", "qa": "===QA_END===", "critic": "===CRITIC_END===", "fix": "===QA_FIX_END==="}
ROLES = tuple(END)


def _block(name: str, obj: Any) -> str:
    return f"<<<{name}\n{json.dumps(obj, indent=1, default=str)}\n{name}>>>"


_STRICT = [
    "You may use ONLY the columns listed under CONTEXT. A column that is not listed does not exist;"
    " never guess one. The Studio checks every identifier and rejects invented ones.",
    "Any number you quote (counts, percentages, dates) must be copied from CONTEXT exactly. If you"
    " do not see it there, do not write a number.",
    "If you are not sure, say 'insufficient evidence' instead of guessing.",
]


def _header(md: Dict[str, Any], window: Optional[Dict[str, str]] = None) -> List[str]:
    out = [f"TABLE: {gp._ident(md.get('schema'))}.{gp._ident(md.get('table'))}"]                # noqa: SLF001
    if window and window.get("column"):
        out.append(f"DATE WINDOW: {window['column']} from {window['from']} to {window['to']} (inclusive). The table is too large"
                   f" to scan whole: every query that reads it MUST filter {window['column']} >= DATE '{window['from']}'"
                   f" AND {window['column']} < DATE '{window['to']}' + 1.")
    return out + [""]


def _context(md: Dict[str, Any]) -> str:
    return "\n".join(gp._table_context(md, max_cols=120, sample_rows=3))                  # noqa: SLF001


def _bullets(items: List[str]) -> str:
    return "\n".join(f"- {x}" for x in items)


def _test_shape() -> str:
    return ('{"id": "T01", "title": "...", "category": "' + "|".join(gp.CATEGORIES) + '",'
            ' "severity": "critical|high|medium|low", "columns": ["COL"], "sql": "SELECT ...",'
            ' "expected": "0 rows", "rationale": "the fact this test relies on"}')


_PLAN_ITEM = ('{"id": "P01", "title": "...", "category": "' + "|".join(gp.CATEGORIES) + '",'
              ' "severity": "critical|high|medium|low", "columns": ["COL"], "covers": ["A01"], "why": "evidence from CONTEXT"}')


def _coverage_rules(ceiling: int) -> List[str]:
    return [
        "COVERAGE: the Studio has listed the areas this table must be tested on (COVERAGE_JSON). You decide how many"
        " checks that takes - there is no fixed number. Rules:",
        _bullets([
            "Every area with required=true needs at least one check; add checks for the optional areas when the evidence"
            " makes them worth it.",
            "Split an area into several checks when its columns mean different things (e.g. durations vs amounts),"
            " so each check is specific and its result is easy to read.",
            "Add any other check the profile, comments or sample rows suggest, even if no area asks for it.",
            "A check covers an area only if it uses at least one of the area's columns (the Studio verifies this).",
            "Put the area ids each check covers in \"covers\".",
            "There is no limit on the number of checks: write as many as the risks need, one per distinct risk, most important first. Never merge or drop a check only to keep the list short.",
        ]),
    ]


_SKILL_ROLE = {"planner": "planner", "extend": "planner", "qa": "author", "fix": "author", "critic": "critic"}


def _skill_lines(role: str) -> List[str]:
    """1-3 in-house skill excerpts for this role (guidance only; the OUTPUT contract in the prompt still decides the format). Never raises."""
    try:
        from ..copilot import skills
        b = skills.prompt_block(role=_SKILL_ROLE.get(role, ""))
        return ["", b] if b else []
    except Exception:                                                  # noqa: BLE001
        return []


def build_prompt(role: str, md: Dict[str, Any], *, plan: Optional[List[Dict[str, Any]]] = None,
                 tests: Optional[List[Dict[str, Any]]] = None, results: Optional[List[Dict[str, Any]]] = None,
                 focus: str = "", max_tests: int = 12, window: Optional[Dict[str, str]] = None,
                 areas: Optional[List[Dict[str, Any]]] = None, uncovered: Optional[List[Dict[str, Any]]] = None,
                 missing: Optional[List[str]] = None, ceiling: int = 40, next_id: int = 1) -> str:
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    end = END[role]
    head = _header(md, window)
    strict = ["", "NO GUESSING", _bullets(_STRICT), ""]
    if role == "planner":
        body = [
            "ROLE: You are the PLANNER in the Verity Loop, a data QA team (Planner, Author, Critic).",
            "You do not write SQL. You decide what is worth testing in this table and why.",
            "", "GROUNDING", _bullets(gp._GROUNDING), *strict,                              # noqa: SLF001
            "TASK: From CONTEXT, list the main risks and plan the checks a thorough reviewer would run, most important first."
            + (f" The user asked to focus on: {focus}." if focus else ""),
            "", *(_coverage_rules(ceiling) if areas else ["Plan every check a thorough reviewer would run. There is no limit on the number: list as many as the risks need."]),
            "", "OUTPUT: exactly one JSON object, then the end marker on its own line:",
            '{"summary": "two sentences on what this table holds and its biggest risks",'
            ' "risks": ["..."], "plan": [' + _PLAN_ITEM + ']}',
            end, "",
            *([_block("COVERAGE_JSON", areas)] if areas else []),
        ]
        return "\n".join(head + body + _skill_lines(role) + ["", "CONTEXT", _context(md)])
    if role == "extend":
        body = [
            "ROLE: You are the PLANNER again. Your plan is in EXISTING_PLAN_JSON.",
            "Some of what must be tested is not covered yet: areas the Studio found no check for (UNCOVERED_JSON)"
            " and/or checks the Critic said are missing after seeing the results (MISSING_JSON).",
            f"Plan ONLY the additional checks needed for those, with ids starting at P{next_id:02d}. Do not repeat existing checks."
            " Skip a missing item only if CONTEXT shows it cannot be tested on this table, and say why in \"skipped\".",
            "", "GROUNDING", _bullets(gp._GROUNDING), *strict,                              # noqa: SLF001
            "OUTPUT: exactly one JSON object, then the end marker on its own line:",
            '{"plan": [' + _PLAN_ITEM + '], "skipped": [{"item": "...", "why": "..."}]}', end, "",
            _block("EXISTING_PLAN_JSON", [{k: p.get(k) for k in ("id", "title", "category", "columns")} for p in plan or []]),
            _block("UNCOVERED_JSON", uncovered or []), _block("MISSING_JSON", missing or []),
        ]
        return "\n".join(head + body + _skill_lines(role) + ["", "CONTEXT", _context(md)])
    if role == "qa":
        body = [
            "ROLE: You are the AUTHOR in the Verity Loop. The Planner has decided what to test;"
            " you write the SQL. A Critic will review every test against its real result.",
            "", "SQL RULES", _bullets(gp._SQL_RULES), *strict,                                # noqa: SLF001
            "TASK: write exactly one test per PLAN item, keeping its id with P replaced by T (P03 -> T03).",
            "", "OUTPUT: exactly one JSON object, then the end marker on its own line:",
            '{"tests": [' + _test_shape() + "]}", end, "",
            _block("PLAN_JSON", plan or []),
        ]
        return "\n".join(head + body + _skill_lines(role) + ["", "CONTEXT", _context(md)])
    if role == "critic":
        body = [
            "ROLE: You are the CRITIC in the Verity Loop. Be sceptical and specific.",
            "For each test you get its SQL and what actually happened when it ran (status, observed value,"
            " sample rows or the database error).",
            "Decide per test: keep (sound test, result is meaningful), fix (SQL is wrong, errored, checks the"
            " wrong thing, or the expectation is unrealistic for this data) or drop (not useful).",
            "A failing test is not automatically bad: keep it if it found a real data problem, and say so.",
            "Every data_findings item must start with the id of the failing test that proves it (e.g. 'T03: ...')."
            " Do not report a problem no test showed; put suspicions under missing instead.",
            "Then list important checks that are still missing.",
            "", "OUTPUT: exactly one JSON object, then the end marker on its own line:",
            '{"overall": "two sentences: how trustworthy this table looks and how good the tests are",'
            ' "verdicts": [{"id": "T01", "verdict": "keep|fix|drop", "reason": "...", "suggestion": "how to fix, if fix"}],'
            ' "missing": ["..."], "data_findings": ["real data problems the tests proved"]}',
            end, "",
            _block("RESULTS_JSON", results or []),
        ]
        return "\n".join(head + body + _skill_lines(role) + ["", "CONTEXT", _context(md)])
    # fix
    body = [
        "ROLE: You are the AUTHOR again. These tests were sent back with exact reasons: the Critic's review,"
        " the SQL Validator's findings (invalid syntax, columns that do not exist, a missing date-window filter)"
        " or the database's own error. Fix exactly those problems.",
        "Rewrite each one so it is correct for this table. Keep the same id.",
        "", "SQL RULES", _bullets(gp._SQL_RULES), *strict,                                    # noqa: SLF001
        "OUTPUT: exactly one JSON object, then the end marker on its own line:",
        '{"tests": [' + _test_shape() + "]}", end, "",
        _block("TO_FIX_JSON", tests or []),
    ]
    return "\n".join(head + body + _skill_lines(role) + ["", "CONTEXT", _context(md)])


# ----------------------------------------------------------------- parsing
def _json_object(text: str) -> Dict[str, Any]:
    t = text or ""
    for marker in END.values():
        t = t.split(marker)[0]
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.S)
    cand = m.group(1) if m else None
    if not cand:
        start = t.find("{")
        depth, end = 0, -1
        in_str, esc = False, False
        for i in range(start, len(t)) if start >= 0 else []:
            ch = t[i]
            if in_str:
                esc = (ch == "\\") and not esc
                if ch == '"' and not esc:
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = i
                    break
        cand = t[start:end + 1] if start >= 0 and end > start else ""
    if not cand:
        raise ValueError("No JSON object found in the answer")
    return gp._loose_json(cand)                                                           # noqa: SLF001


def parse(role: str, text: str) -> Dict[str, Any]:
    obj = _json_object(text)
    if role in ("planner", "extend"):
        plan = []
        for i, p in enumerate(obj.get("plan") or []):
            plan.append({"id": str(p.get("id") or f"P{i + 1:02d}"), "title": str(p.get("title") or f"Check {i + 1}"),
                         "category": gp.category_of(p.get("category")), "severity": gp._norm_severity(p.get("severity")),   # noqa: SLF001
                         "columns": [c.upper() for c in gp._as_list(p.get("columns"))], "why": str(p.get("why") or ""),   # noqa: SLF001
                         "covers": [str(a).upper() for a in gp._as_list(p.get("covers"))]})                                  # noqa: SLF001
        return {"summary": str(obj.get("summary") or ""), "risks": [str(r) for r in obj.get("risks") or []], "plan": plan,
                "skipped": [{"item": str(x.get("item") or ""), "why": str(x.get("why") or "")} if isinstance(x, dict) else {"item": str(x), "why": ""}
                            for x in obj.get("skipped") or []]}
    if role in ("qa", "fix"):
        tests = [gp._norm_test(t, i) for i, t in enumerate(obj.get("tests") or [])]          # noqa: SLF001
        return {"tests": [t for t in tests if t["sql"]]}
    verdicts = []
    for v in obj.get("verdicts") or []:
        verdict = str(v.get("verdict") or "keep").lower()
        verdicts.append({"id": str(v.get("id") or ""), "verdict": verdict if verdict in ("keep", "fix", "drop") else "keep",
                         "reason": str(v.get("reason") or ""), "suggestion": str(v.get("suggestion") or "")})
    return {"overall": str(obj.get("overall") or ""), "verdicts": verdicts,
            "missing": [str(x) for x in obj.get("missing") or []],
            "data_findings": [str(x) for x in obj.get("data_findings") or []]}


def guard(tests: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for t in tests:
        try:
            guard_select_only(t.get("sql") or "")
            out.append({"id": t.get("id"), "ok": True, "reason": "single read-only SELECT"})
        except SqlSafetyError as exc:
            out.append({"id": t.get("id"), "ok": False, "reason": str(exc)})
    return out


# ----------------------------------------------------------------- demo Claude
def _blocks(prompt: str) -> Dict[str, Any]:
    out = {}
    for name, body in re.findall(r"<<<([A-Z_]+)\n(.*?)\n\1>>>", prompt, re.S):
        try:
            out[name] = json.loads(body)
        except ValueError:
            pass
    return out


def demo_reply(role: str, prompt: str) -> str:
    """Sample answers for demo mode, shaped exactly like Claude's should be."""
    from ..demo import analytics as demo
    if role == "s2tm":
        from .s2tm_glean import demo_reply as s2tm_demo
        return s2tm_demo(prompt)
    m = re.search(r"^TABLE: ([A-Z0-9_$#]+)\.([A-Z0-9_$#]+)", prompt, re.M)
    if role not in ROLES or not m:
        q = prompt.strip().splitlines()[-1] if prompt.strip() else ""
        return (f"Here is what I found for “{q[:160]}”.\n\n"
                "- In demo mode I answer from sample data, not from Claude.\n"
                "- Install the Claude Bridge to get real answers from your company's Claude.\n\n"
                "```sql\nSELECT COUNT(*) AS ROW_CNT FROM CHARTER.LABOR_SNAPSHOT_INT\n```")
    schema, table = m.group(1), m.group(2)
    md = demo.ai_discover(None, None, schema, table, 20)
    cols = [c["column_name"] if isinstance(c, dict) else str(c) for c in md.get("columns") or []]
    types = {c["column_name"]: str(c.get("data_type", "")).upper() for c in md.get("columns") or [] if isinstance(c, dict)}
    fqn = f"{schema}.{table}"
    keys = [c for c in cols if c.endswith("_KEY")] or cols[:1]
    nums = [c for c in cols if types.get(c, "").startswith("NUMBER") and not c.endswith("_KEY")]
    dates = [c for c in cols if "DATE" in types.get(c, "") or c.endswith("_DT")]
    b = _blocks(prompt)
    if role == "planner" and b.get("COVERAGE_JSON"):
        plan = []
        areas = b["COVERAGE_JSON"]
        for a in areas[:-1]:                                    # leaves the last area out, like a real first draft might
            plan.append({"id": f"P{len(plan) + 1:02d}", "title": a["title"], "category": a["category"], "severity": "high" if a.get("required") else "medium",
                         "columns": (a.get("columns") or [])[:6], "covers": [a["id"]], "why": a.get("why", "")})
        plan.append({"id": f"P{len(plan) + 1:02d}", "title": "Overtime flag is Y or N", "category": "validity", "severity": "low", "columns": ["OVERTIME_FLAG"], "why": "flag column"})
        return json.dumps({"summary": f"{fqn} is a daily snapshot keyed by {', '.join(keys[:2])}. The main risks are missing keys and duplicate snapshots.",
                           "risks": ["null dimension keys", "duplicate business keys", "negative quantities"], "plan": plan}, indent=1) + "\n" + END["planner"]
    if role == "extend":
        start = int(re.search(r"ids starting at P(\d+)", prompt).group(1)) if re.search(r"ids starting at P(\d+)", prompt) else 50
        plan = [{"id": f"P{start + i:02d}", "title": a["title"], "category": a["category"], "severity": "medium", "columns": (a.get("columns") or [])[:6],
                 "covers": [a["id"]], "why": a.get("why", "")} for i, a in enumerate(b.get("UNCOVERED_JSON") or [])]
        for m in b.get("MISSING_JSON") or []:
            plan.append({"id": f"P{start + len(plan):02d}", "title": str(m)[:90], "category": "reconciliation" if "volume" in str(m).lower() else "consistency",
                         "severity": "medium", "columns": dates[:1] if "volume" in str(m).lower() else nums[:2], "covers": [], "why": "the Critic asked for it"})
        return json.dumps({"plan": plan, "skipped": []}, indent=1) + "\n" + END["extend"]
    if role == "planner":
        plan = [{"id": "P01", "title": f"{keys[0]} is unique per snapshot", "category": "uniqueness", "severity": "critical", "columns": keys[:1] + dates[:1], "why": f"{keys[0]} is the business key"}]
        plan += [{"id": f"P{i + 2:02d}", "title": f"{k} is always filled", "category": "completeness", "severity": "high", "columns": [k], "why": f"{k} links to a dimension; nulls break joins"} for i, k in enumerate(keys[:3])]
        n = len(plan)
        plan += [{"id": f"P{n + i + 1:02d}", "title": f"{c} is never negative", "category": "validity", "severity": "medium", "columns": [c], "why": f"{c} is a quantity or amount"} for i, c in enumerate(nums[:2])]
        if dates:
            plan.append({"id": f"P{len(plan) + 1:02d}", "title": f"{dates[0]} is recent", "category": "timeliness", "severity": "high", "columns": dates[:1], "why": "daily load"})
        plan.append({"id": f"P{len(plan) + 1:02d}", "title": "Today has rows", "category": "reconciliation", "severity": "medium", "columns": dates[:1], "why": "volume check"})
        # a slip real models make: a plausible column that does not exist (Fact-check removes it)
        plan.append({"id": f"P{len(plan) + 1:02d}", "title": "Overtime flag is Y or N", "category": "validity", "severity": "low", "columns": ["OVERTIME_FLAG"], "why": "flag column"})
        return json.dumps({"summary": f"{fqn} is a daily snapshot keyed by {', '.join(keys[:2])}. The main risks are missing keys and duplicate snapshots.",
                           "risks": ["null dimension keys", "duplicate business keys", "negative quantities"], "plan": plan}, indent=1) + "\n" + END["planner"]
    if role == "qa":
        tests = []
        for p in b.get("PLAN_JSON") or []:
            tid = "T" + str(p["id"])[1:]
            c = (p.get("columns") or keys)[0]
            cat = p.get("category")
            if cat == "uniqueness":
                grp = ", ".join(p.get("columns") or keys[:1])
                sql = f"SELECT {grp}, COUNT(*) AS N FROM {fqn} GROUP BY {grp} HAVING COUNT(*) > 1 FETCH FIRST 200 ROWS ONLY"
                exp = "0 rows"
            elif cat == "completeness":
                # a slip real models make: a misspelled column on the second key (the SQL Validator catches it)
                typo = c[:-1] if c != keys[0] and len(c) > 4 else c
                sql, exp = f"SELECT COUNT(*) AS FAIL_COUNT FROM {fqn} WHERE {typo} IS NULL", "= 0"
            elif cat == "validity" or cat == "referential":
                sql, exp = f"SELECT COUNT(*) AS FAIL_COUNT FROM {fqn} WHERE {c} < 0", "= 0"
            elif cat == "consistency" and len(p.get("columns") or []) >= 2 and all(x in cols for x in p["columns"][:2]):
                a_, b_ = p["columns"][:2]
                sql, exp = f"SELECT COUNT(*) AS FAIL_COUNT FROM {fqn} WHERE {a_} > {b_}", "= 0"
            elif cat == "timeliness":
                sql, exp = f"SELECT MAX({c}) AS LATEST FROM {fqn}", "within 2 days"
            else:
                sql, exp = f"SELECT COUNT(*) AS ROW_CNT FROM {fqn} WHERE {c} >= TRUNC(SYSDATE)" if dates else f"SELECT COUNT(*) AS ROW_CNT FROM {fqn}", ">= 1"
            tests.append({"id": tid, "title": p.get("title"), "category": cat, "severity": p.get("severity"), "columns": p.get("columns") or [c],
                          "sql": sql, "expected": exp, "rationale": p.get("why")})
        return "```json\n" + json.dumps({"tests": tests}, indent=1) + "\n```\n" + END["qa"]
    if role == "critic":
        verdicts, findings = [], []
        for r in b.get("RESULTS_JSON") or []:
            if r.get("status") == "error":
                verdicts.append({"id": r["id"], "verdict": "fix", "reason": f"It did not run: {r.get('error') or 'database error'}.", "suggestion": "Use a column that exists in CONTEXT and keep FAIL_COUNT."})
            elif r.get("status") == "fail" and r.get("category") in ("completeness", "uniqueness"):
                verdicts.append({"id": r["id"], "verdict": "keep", "reason": "Sound test; it found a real problem in the data.", "suggestion": ""})
                findings.append(f"{r['id']}: {r.get('title')} - {r.get('observed')}")
            elif r.get("category") == "reconciliation":
                verdicts.append({"id": r["id"], "verdict": "drop", "reason": "Too weak: one row today says little about completeness.", "suggestion": ""})
            else:
                verdicts.append({"id": r["id"], "verdict": "keep", "reason": "Checks what the plan asked and the result is meaningful.", "suggestion": ""})
        return json.dumps({"overall": f"{fqn} mostly holds up; {len(findings)} test(s) found real data problems. The test set is solid after the fixes below.",
                           "verdicts": verdicts, "missing": ["A day-over-day volume band using the last 30 days", "Cross-check of hours against overtime hours"],
                           "data_findings": findings + ["Overtime hours look inflated on weekends"]}, indent=1) + "\n" + END["critic"]
    fixed = []
    for t in b.get("TO_FIX_JSON") or []:
        c = next((x.upper() for x in t.get("columns") or [] if x.upper() in cols), keys[0])
        fixed.append({**{k: t.get(k) for k in ("id", "title", "category", "severity", "expected", "rationale")},
                      "columns": [c], "sql": f"SELECT COUNT(*) AS FAIL_COUNT FROM {fqn} WHERE {c} IS NULL", "expected": "= 0"})
    return json.dumps({"tests": fixed}, indent=1) + "\n" + END["fix"]
