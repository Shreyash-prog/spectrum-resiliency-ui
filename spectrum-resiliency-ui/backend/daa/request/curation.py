"""
Curation: the contract for the answer and the audit that enforces it.

  contract  what each ask must leave behind (a dashboard, a document version, a chart, a .sql file, a number in the
            text ...), and how the answer is grouped (one heading per ask, in the order asked, then assumptions)
  audit     produced artifacts vs. the contract -> covered / partial / missing per ask with the reason, a coverage
            ratio and the answer outline. Runs twice: inside the run through the `curate` MCP tool (Claude calls it
            before writing the answer and delivers what is missing), and in the runner after the run, which starts
            ONE bounded continuation (same session) when an ask was left undelivered and nothing is waiting on the user.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

HEADINGS = {"dashboard": "Dashboard", "report": "Document", "visualize": "Visual", "file": "File", "qa_sql": "QA SQL", "etl_build": "Load SQL and Informatica design", "sql_review": "SQL review",
            "change_impact": "Change impact", "profile": "Data profile", "lineage": "Lineage", "compare": "Comparison", "analysis": "Analysis", "lookup": "Answer", "explain": "Explanation", "sql_write": "Query"}


def contract(inf: Dict[str, Any], work: Dict[str, Any]) -> Dict[str, Any]:
    exp: List[Dict[str, Any]] = []
    for a in inf["asks"]:
        pk = next((p for p in work["packages"] if a["n"] in p["asks"] and p["type"] in ("build", "edit")), None)
        expects = list((pk or {}).get("expects") or ["text"])
        heading = ("Change: " + a["edit"]["resolved"]["describe"].split(" (")[0]) if a.get("edit") else HEADINGS.get(a["kind"], a["kind"].replace("_", " ").title())
        subj = ", ".join(a["subjects"].get("tables") or []) or ", ".join(u["name"] for u in a["subjects"].get("uploads") or [])
        exp.append({"ask": a["n"], "kind": a["kind"], "expects": expects, "heading": heading + (f" -- {subj}" if subj and not a.get("edit") else ""), "edit": bool(a.get("edit"))})
    outline = [f"{e['ask']}. {e['heading']}: " + _expect_text(e["expects"]) for e in exp]
    rules = ["The first line says what was delivered for EACH ask (one clause per ask) and, for a generic ask, how it was read.",
             "Then one section per ask in the order asked (headings above); an ask that could not be delivered gets its own line saying why and what would unblock it -- never silently dropped.",
             "Assumptions (window, grain, format, reference taken) under 'Assumptions' at the end; discrepancies under 'Discrepancies'.",
             "Call curate() after the last build and before writing the answer: it lists what is still missing against this contract."]
    if not inf.get("multi"):
        rules = rules[:1] + rules[2:3]
    return {"expected": exp, "answer_outline": outline, "rules": rules}


def _expect_text(expects: List[str]) -> str:
    names = {"dashboard": "a built dashboard (build_dashboard)", "report": "a built document version (build_document)", "chart": "a chart / visual in the answer", "file": "a downloadable file",
             "file:sql|code": "a .sql file (or the SQL in code blocks)", "file:md|text": "the design text (file or inline)", "code": "the SQL in a code block", "diagram|text": "a diagram or the edge table in text", "text": "the finding in the text with its numbers"}
    return ", ".join(names.get(e, e) for e in expects)


def render(con: Dict[str, Any], multi: bool) -> str:
    if not con.get("expected"):
        return ""
    lines = ["## Answer contract (curation)"]
    if multi:
        lines.append("Every ask must leave an artifact behind:")
        lines += ["- " + o for o in con["answer_outline"]]
    else:
        lines.append("Expected: " + con["answer_outline"][0])
    lines += ["- " + r for r in con.get("rules") or []]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Audit
# --------------------------------------------------------------------------- #

def audit(work: Dict[str, Any], produced: Dict[str, Any]) -> Dict[str, Any]:
    """work: the compact plan (planning.compact) -- asks with expects (+ edit target); produced: counts and ids
    (charts, visuals, dashboards, reports, files [{kind}], diagrams, text, edits {kind: [ids]}, pending_questions)."""
    asks = work.get("asks") or []
    text = str(produced.get("text") or "")
    files = [str(f.get("kind") or "").lower() for f in produced.get("files") or [] if isinstance(f, dict)]
    code_blocks = len(re.findall(r"```(?:sql)?\s*(?:select|with|create|insert|merge|update|delete|--)", text, flags=re.I))
    have = {"dashboard": len(produced.get("dashboards") or []), "report": len(produced.get("reports") or []), "chart": int(produced.get("charts") or 0) + int(produced.get("visuals") or 0),
            "diagram": int(produced.get("diagrams") or 0), "file": len(files), "code": code_blocks, "text": 1 if len(text.strip()) >= 20 else 0}
    used = {"dashboard": 0, "report": 0, "chart": 0, "file": 0}
    results: List[Dict[str, Any]] = []
    for a in asks:
        status, why = "covered", []
        if a.get("edit"):
            tk, tid = a["edit"]["kind"], a["edit"]["id"]
            edits = produced.get("edits") or {}
            built = {"document": produced.get("reports") or [], "dashboard": produced.get("dashboards") or []}.get(tk, [])
            touched = str(tid) in [str(x) for x in edits.get(tk, [])] or str(tid) in [str(x) for x in built]
            if tk in ("chart", "visual"):
                touched = have["chart"] > 0 or bool(edits.get("visual"))
            if tk == "file":
                touched = have["file"] > 0 or bool(edits.get("document"))
            if not touched:
                status, why = "missing", [f"the {tk} {tid} was not changed / rebuilt"]
            elif tk in ("document", "dashboard") and str(tid) not in [str(x) for x in built]:
                status, why = "partial", [f"{tk} {tid} was updated but not rebuilt (build_{'document' if tk == 'document' else 'dashboard'})"]
        else:
            for e in a.get("expects") or ["text"]:
                alts = e.split("|")
                ok = False
                for alt in alts:
                    if alt.startswith("file:"):
                        want = alt.split(":", 1)[1]
                        ok = ok or (want in files)
                    elif alt in ("dashboard", "report", "chart", "file"):
                        ok = ok or (have[alt] - used[alt] > 0)
                    elif alt == "text":
                        # v7.5: a text ask is covered by text ABOUT it -- a heading or the ask's own words in the answer --
                        # not by any 20 characters of prose (a three-ask analysis answering one ask prose-wise scored 1.0)
                        ok = ok or (have["text"] > 0 and (len(asks) == 1 or _text_mentions(text, a)))
                    else:
                        ok = ok or (have.get(alt, 0) > 0)
                    if ok:
                        break
                if ok:
                    for alt in alts:
                        if alt in used and have[alt] - used[alt] > 0:
                            used[alt] += 1; break
                else:
                    status = "missing" if status != "partial" and not why else "partial"
                    why.append(f"no {_expect_text([e])}")
            if why and len(why) < len(a.get("expects") or ["text"]):
                status = "partial"
        results.append({"ask": a["n"], "kind": a["kind"], "text": a.get("text", ""), "status": status, "why": why})
    covered = sum(1 for r in results if r["status"] == "covered")
    missing = [r for r in results if r["status"] == "missing"]
    partial = [r for r in results if r["status"] == "partial"]
    return {"coverage": round(covered / len(results), 2) if results else 1.0, "covered": covered, "total": len(results), "missing": missing, "partial": partial, "results": results,
            "have": have, "pending_questions": bool(produced.get("pending_questions")),
            "answer_outline": [f"{a['n']}. {HEADINGS.get(a['kind'], a['kind'])}: {a.get('text', '')[:80]}" for a in asks]}


def _text_mentions(text: str, ask: Dict[str, Any]) -> bool:
    """Does the answer carry a section for this ask: its heading, "ask n", or at least two of its content words?"""
    low = (text or "").lower()
    if not low.strip():
        return False
    head = HEADINGS.get(ask.get("kind"), "").lower()
    n = ask.get("n")
    if head and head in low:
        return True
    if n is not None and re.search(rf"\b(ask|section)\s*{n}\b|^\s*#+\s*{n}[.)]", low, re.M):
        return True
    words = {w for w in re.findall(r"[a-z][a-z0-9_]{3,}", str(ask.get("text") or "").lower()) if w not in _ASK_STOP}
    if len(words) < 2:
        return True                                      # too little to match on ("count"): be lenient
    hits = sum(1 for w in words if w in low)
    return hits >= 2


_ASK_STOP = {"with", "that", "this", "from", "into", "then", "also", "please", "show", "give", "want", "need", "about", "which", "what", "their", "there",
             "them", "have", "make", "build", "write", "list", "each", "every", "over", "last", "first", "same", "like", "using", "based"}


def continuation_prompt(aud: Dict[str, Any]) -> str:
    """The prompt for the one bounded follow-up run when asks were left undelivered."""
    todo = aud["missing"] + aud["partial"]
    lines = ["## Continuation (curation): the previous turn ended with asks of the same message not delivered. The session is resumed: datasets, documents, plans and versions are still there -- do not redo discovery, do not re-ask.",
             "Deliver now, in this order:"]
    for r in todo:
        lines.append(f"- ask {r['ask']} ({r['kind'].replace('_', ' ')}): \"{r['text'][:140]}\" -- " + "; ".join(r["why"]))
    lines.append("If an ask truly cannot be delivered (data not here, object not visible, needs a decision from the user), say so in ONE line for that ask with what would unblock it. "
                 "Then write the answer for these asks only (headings per ask); the earlier answer stays as it is.")
    return "\n".join(lines)
