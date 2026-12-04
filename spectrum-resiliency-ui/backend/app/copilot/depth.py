"""Answer length: Summary and Detailed. ONE source for every engine (Spectrum's own Claude agent, the Data Analysis Agent engine, Kiro).

  SUMMARY_NOTE / DETAILED_NOTE   what the model is told. Summary is unchanged (tests pin it byte for byte). Detailed asks for a long, sectioned analysis and for more
                                 investigation inside the limits the run already has.
  note(depth)                    the note for a depth (agent_space.depth_note calls this).
  detailed_findings(answer)      the deterministic check of a Detailed answer: sections present, no thin section without a reason, findings carry a number and a
                                 query reference. Severity "warn": it tells the person and the model, it never blocks or rewrites an answer.

What is prompt and what is code. The note is an instruction: a model can still write less than it asks for. The check is code: it runs on the finished text and
reports what is missing. Nothing here names a tool, so the note is true for every engine and every message (tests/test_so_tool_consistency.py rule).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

SUMMARY_NOTE = "Depth: SUMMARY. Lead with the answer and the three or four numbers that matter, then one line on caveats. Offer the detail as a follow-up; do not paste it."

DETAILED_NOTE = """Depth: DETAILED. The person chose the long form: write an in-depth, well-organised analysis, not a short reply. This replaces any shorter answer layout or word limit given elsewhere in your instructions; the limits on tool calls, time and spend stay exactly as they are.

HOW TO INVESTIGATE IN DETAILED (inside the limits you already have)
- Look at the data before you conclude: row counts, the date range actually present, nulls and duplicates in the columns you rely on.
- Compare every headline number with a baseline (the previous period, the same weekday, or the normal range) and state the base next to the number.
- Test at least one alternative explanation for each main finding and say what the test showed.
- Before you send the answer, run the draft-checking step you have on the complete draft and fix what it reports.
- If a limit stops you first (few tool calls, no tools at all, no access), do not shorten the structure: write every section from what was established and list the rest under "What could not be verified".

SECTIONS OF A DETAILED ANSWER (Markdown headings, in this order)
1. "## Executive summary": 3 to 6 sentences with the headline numbers (units and comparison base) and the conclusion.
2. "## Scope": the first line reads "Scope - reading this as: <the request in one sentence>". Then the tables, the filters, the date range and the environment used. (This one line is wanted in Detailed; the general rule against announcing how you read the request does not apply to it.)
3. One "## <topic>" section for each thing the person asked. For every finding in it, cover in prose:
   - What the data shows: the numbers with units and the base they are compared with.
   - How it was measured: the query id (for example Q-12) and what that query counted.
   - Why it matters: who or what is affected and how much.
   - What could explain it: the hypotheses in order of likelihood, each ending with {verified}, {inferred} or {open} and the evidence for that label.
   - What was ruled out: the alternatives you checked and the result that excluded them.
4. "## Method and data quality": how the work was done, row counts, null and duplicate checks, incomplete periods (a day or month still loading), known caveats.
5. "## What could not be verified": each open point and what would unblock it (an access, a table, a time window, a person to ask).
6. "## Recommendations": ordered by impact; for each, the kind of owner (for example data engineering, source team, analyst) and the effort (small, medium, large).

HOW TO WRITE IT
- No one-line sections. When there is little to say in a section, say why (for example "Nothing was ruled out here because only one source feeds this table").
- Plain professional prose in full sentences, with a Markdown table where several items are compared. Define a term the first time it is used. Use the data's own words (its table, column and status names). No filler, no repetition of the question, no praise.
- Every figure comes from a result of this run or from the evidence you were given; say "about" when you round.
- Do the work the depth implies: when a further query would turn an {inferred} or {open} explanation into a verified or excluded one and you can run it now, run it before you write. Offer a next step only for what you cannot do in this run.
- A short follow-up on an earlier Detailed answer gets a full section for what is new or changed and points to the earlier sections for the rest; it does not repeat them.
- A request that is not an analysis (write code, convert SQL, edit a document, answer a question you asked) keeps the natural shape of that deliverable; add the method, the checks made and what was not verified.
- If a document is built for this message, it carries the same depth: the same sections, the method and data-quality section, and an appendix that lists every query (id, purpose, row count). Do not condense."""


# For the one place where the note travels inside the question text (the original Data Analysis Agent deployment, SO_DAA_LIVE=1): one line, so the
# long standard is not read as part of what the person asked.
DETAILED_ONE_LINE = ("Depth: DETAILED. Write the long form: an executive summary with the headline numbers, the scope, one section per ask (what the data shows, how it was measured, "
                     "why it matters, the explanations ranked and marked verified / inferred / open, what was ruled out), method and data quality, what could not be verified, "
                     "and recommendations by impact. No one-line sections.")


def note(depth: Optional[str]) -> str:
    return DETAILED_NOTE if depth == "detailed" else SUMMARY_NOTE


def is_detailed(depth: Any) -> bool:
    return str(depth or "").strip().lower() == "detailed"


# ---------------------------------------------------------------- the deterministic check of a Detailed answer

MIN_WORDS_ANSWER = 250            # a Detailed answer shorter than this is a short reply, whatever its headings
MIN_WORDS_SECTION = 25            # a section under this needs a reason ("... because ...", "nothing further to ...")
MIN_SENTENCES_SUMMARY = 3
# intents whose answer is an analysis; code, document-edit and report-build turns keep their own shape, and a short follow-up opens with what is new
ANALYSIS_INTENTS = ("lookup", "why", "changed", "compare", "lineage", "")

_HEAD = re.compile(r"^\s{0,3}(?:#{1,6}\s+(?P<h>.+?)\s*#*\s*$|\*\*(?P<b>[^*\n]{2,90})\*\*\s*:?\s*$|(?P<n>\d{1,2}[.)]\s+\*\*[^*\n]{2,90}\*\*)\s*:?\s*$)")
_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_REQUIRED: List[Tuple[str, str, "re.Pattern[str]"]] = [
    ("summary", "Executive summary", re.compile(r"\b(executive summary|summary|headline|overview|answer)\b", re.I)),
    ("scope", "Scope", re.compile(r"\b(scope|reading this as)\b", re.I)),
    ("method", "Method and data quality", re.compile(r"\b(method|methodology|data[- ]quality|how (?:this|it) was (?:done|measured))\b", re.I)),
    ("unverified", "What could not be verified", re.compile(r"\b(not (?:be )?verif\w+|unverified|not established|open (?:points|questions|items)|could not (?:be )?(?:verified|checked|confirmed))\b", re.I)),
    ("recommendations", "Recommendations", re.compile(r"\b(recommend\w*|next|actions?)\b", re.I)),
]
_WHY_LITTLE = re.compile(r"\b(because|since|as (?:there|no|only)|so there (?:is|was)|nothing (?:more|further|else|to|was)|not applicable|no (?:further|other|additional)|only one|did not need)\b", re.I)
_CITE = re.compile(r"\b(?:DQ|Q|J)-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*\b|\b(?:DQ|Q)\d{1,9}\b")          # Q-12, DQ-676, and the short form the full engine writes: Q676
_NUMBER = re.compile(r"(?<![A-Za-z_\-])\d[\d,]*(?:\.\d+)?\s?(?:%|[kKmMbB]\b)?")
_LABEL = re.compile(r"\{(?:verified|inferred|open)[^{}\n]{0,60}\}|\b(?:verified|inferred|open)\b\s*[:)\]]|\((?:verified|inferred|open)\)", re.I)   # {verified}, {verified, Q676}
_WORD = re.compile(r"[A-Za-z0-9_%$.]+")


def _words(text: str) -> int:
    return len([w for w in _WORD.findall(text or "") if re.search(r"[A-Za-z0-9]", w)])


def sections(answer: str) -> List[Dict[str, Any]]:
    """The answer cut at its headings ('## x', a line that is only '**x**', or '1. **x**'). Lines inside code fences are never headings.
    The text before the first heading is returned with an empty title."""
    out: List[Dict[str, Any]] = [{"title": "", "lines": []}]
    fence = ""
    for ln in (answer or "").split("\n"):
        f = _FENCE.match(ln)
        if fence:
            if f and f.group(1) == fence:
                fence = ""
            out[-1]["lines"].append(ln)
            continue
        if f:
            fence = f.group(1)
            out[-1]["lines"].append(ln)
            continue
        m = _HEAD.match(ln)
        if m:
            title = re.sub(r"[*_`#]", "", m.group("h") or m.group("b") or m.group("n") or "").strip()
            out.append({"title": re.sub(r"^\d{1,2}[.)]\s*", "", title), "lines": []})
        else:
            out[-1]["lines"].append(ln)
    for s in out:
        s["body"] = "\n".join(s.pop("lines")).strip()
        s["words"] = _words(s["body"])
    return [s for s in out if s["title"] or s["body"]]


def _kind(title: str) -> str:
    for key, _label, rx in _REQUIRED:
        if rx.search(title or ""):
            return key
    return "finding" if title else "preamble"


def _finding(code: str, text: str, section: str = "") -> Dict[str, Any]:
    return {"critic": "contract", "severity": "warn", "code": code, "text": text, **({"section": section} if section else {})}


def detailed_findings(answer: str) -> List[Dict[str, Any]]:
    """What a Detailed answer is missing. Empty for an answer that meets the standard. Every finding is severity 'warn'.

      detailed_too_short            the whole answer is under MIN_WORDS_ANSWER words
      detailed_section_missing      one of the fixed sections, or any section for what was asked, is absent
      detailed_section_thin         a section under MIN_WORDS_SECTION words that does not say why there is little to say; a summary under three sentences
      detailed_finding_no_number    a section about what was asked holds no figure
      detailed_finding_no_query     a section about what was asked cites no query id (Q-..., DQ-..., J-...)
      detailed_no_trust_labels      no hypothesis or finding is marked verified / inferred / open
    """
    text = str(answer or "")
    out: List[Dict[str, Any]] = []
    total = _words(text)
    if total < MIN_WORDS_ANSWER:
        out.append(_finding("detailed_too_short", f"the Detailed answer is {total} words; an in-depth analysis with its sections is expected to be at least {MIN_WORDS_ANSWER}"))
    secs = sections(text)
    kinds = [(_kind(s["title"]), s) for s in secs]
    have = {k for k, _ in kinds}
    for key, label, _rx in _REQUIRED:
        if key not in have:
            out.append(_finding("detailed_section_missing", f"the section \"{label}\" is missing"))
    asked = [s for k, s in kinds if k == "finding"]
    if not asked:
        out.append(_finding("detailed_section_missing", "there is no section for what was asked (one headed section per ask, with its findings)"))
    for k, s in kinds:
        if k == "preamble":
            continue
        if s["words"] < MIN_WORDS_SECTION and not _WHY_LITTLE.search(s["body"]):
            out.append(_finding("detailed_section_thin", f"the section \"{s['title']}\" is {s['words']} words and does not say why there is little to say", s["title"]))
        elif k == "summary" and len([x for x in re.split(r"(?<=[.!?])\s+", s["body"]) if _words(x) >= 3]) < MIN_SENTENCES_SUMMARY:
            out.append(_finding("detailed_section_thin", f"the section \"{s['title']}\" has fewer than {MIN_SENTENCES_SUMMARY} sentences; the executive summary is 3 to 6 sentences with the headline numbers", s["title"]))
    for s in asked:
        body = re.sub(r"`[^`\n]*`", " ", s["body"])
        cites = _CITE.findall(body)
        plain = _CITE.sub(" ", body)
        if not _NUMBER.search(plain):
            out.append(_finding("detailed_finding_no_number", f"the section \"{s['title']}\" states findings without a figure", s["title"]))
        if not cites:
            out.append(_finding("detailed_finding_no_query", f"the section \"{s['title']}\" states findings without a query reference (Q-...)", s["title"]))
    if asked and not any(_LABEL.search(s["body"]) for s in asked):
        out.append(_finding("detailed_no_trust_labels", "no finding or hypothesis is marked verified, inferred or open"))
    return out


def applies(depth: Any, intent: str = "", *, asked: bool = False, built_file: bool = False, failed: bool = False, stopped: bool = False) -> bool:
    """Whether the Detailed check should run for this turn: Detailed was chosen, the turn produced an analysis (not a clarifying question, a document build,
    code, or a short follow-up), and it finished."""
    if not is_detailed(depth) or asked or built_file or failed or stopped:
        return False
    return (intent or "") in ANALYSIS_INTENTS


def summary_line(findings: List[Dict[str, Any]]) -> str:
    """One or two sentences for the person, from the findings. Empty when there are none."""
    if not findings:
        return ""
    by: Dict[str, List[Dict[str, Any]]] = {}
    for f in findings:
        by.setdefault(f["code"], []).append(f)

    def names(code: str) -> str:
        got = list(dict.fromkeys(f.get("section") or "" for f in by.get(code, []) if f.get("section")))
        return ", ".join(f'"{n}"' for n in got[:3]) + (f" and {len(got) - 3} more" if len(got) > 3 else "")
    parts: List[str] = []
    if "detailed_too_short" in by:
        parts.append(re.sub(r";.*$", "", by["detailed_too_short"][0]["text"]).replace("the Detailed answer is", "it is"))
    if "detailed_section_missing" in by:
        miss = [re.sub(r'^the section "(.+)" is missing$', r"\1", f["text"]) for f in by["detailed_section_missing"]]
        parts.append("missing: " + ", ".join(m if not m.startswith("there is no section") else "a section for what was asked" for m in miss))
    if "detailed_section_thin" in by:
        parts.append("too short without a reason: " + names("detailed_section_thin"))
    if "detailed_finding_no_number" in by:
        parts.append("no figure in " + names("detailed_finding_no_number"))
    if "detailed_finding_no_query" in by:
        parts.append("no query reference in " + names("detailed_finding_no_query"))
    if "detailed_no_trust_labels" in by:
        parts.append("nothing is marked verified, inferred or open")
    return "Detailed check: this answer is thinner than the Detailed standard (" + "; ".join(parts) + "). Ask to expand the thin parts to have them written out."


def notice(answer: str, depth: Any, intent: str = "", **flags: Any) -> Optional[Dict[str, Any]]:
    """The notice event for a finished turn, or None. Used by Spectrum's own Claude agent and by Kiro; the Data Analysis Agent engine reports the same
    findings through its critique layer (app/daa_bridge/routing.py)."""
    if not applies(depth, intent, **flags):
        return None
    f = detailed_findings(answer)
    if not f:
        return None
    return {"type": "notice", "level": "warn", "code": "detailed_thin", "text": summary_line(f), "findings": [{"code": x["code"], "text": x["text"]} for x in f[:12]]}
