"""
Inference: every ask in one message, with its subject, its constraints, the artifact it refers back to and what it
depends on.

One message can carry several asks in one breath -- "QA check SQLs, load logic SQLs for the SALES_A extract and a
dashboard for the other extract; also make the title of the PDF from earlier bold" -- and each of them is for a
different engine with a different subject. The intent engine (intent.py) reads the message as a whole and picks the
primary intent; this module segments the message into clauses, classifies each clause on its own (keywords +
paraphrases from intent.py plus a few ask-specific patterns), finds its subject (tables named, uploads matched by
name, business words), and resolves the artifacts it refers back to -- named ("the PDF", "that dashboard", "the
second chart") or not ("add a section on returns" can only mean the document) -- against the conversation ledger.

Confidence is explicit; when a reference or a subject cannot be settled from what is there, the ask carries a
multiple-choice question (asked once, together with the engines' own questions) instead of a guess.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from . import ledger as _ledger

# --------------------------------------------------------------------------- #
# Vocabulary
# --------------------------------------------------------------------------- #

# ask-specific patterns intake.TASK_WORDS does not cover (plural / compound forms people use when listing asks)
ASK_PATTERNS: Dict[str, List[str]] = {
    "qa_sql": [r"\bqa\b[^.;]{0,20}\bsqls?\b", r"\bqa (?:checks?|scripts?|queries|cases?)\b", r"\b(?:test|validation|acceptance|check) (?:sqls?|scripts?|queries)\b", r"\bchecks? sqls?\b", r"\bqa\b"],
    "etl_build": [r"\bload(?:ing)? (?:logic|sqls?|scripts?|code|statements?|plan|steps?)\b", r"\betl\b", r"\bload(?:ing)? (?:the |into the )?(?:final|target|fact|dim(?:ension)?) tables?\b", r"\binformatica\b", r"\bmappings? (?:sql|logic|design)\b"],
    "dashboard": [r"\bdash-?boards?\b"],
    "report": [r"\b(?:reports?|documents?|pdfs?|word docs?|docx|memos?|briefs?|write-?ups?|one-?pagers?|runbooks?|specs?|data dictionar(?:y|ies)|release notes|test plans?|readmes?|proposals?|post-?mortems?|minutes|faqs?)\b"],
    "visualize": [r"\b(?:charts?|graphs?|plots?|visuals?|visuali[sz]ations?|heat ?maps?|tree ?maps?|waterfalls?|sankeys?|bump charts?|trend ?lines?|scatter|histograms?|sunbursts?|gauges?|funnels?)\b"],
    "file": [r"\b(?:excel|xlsx|csv|spreadsheets?|workbooks?|sql files?|\.sql\b|exports?|downloads?|text files?|json files?)\b"],
    "compare": [r"\bcompar(?:e|ison)\b", r"\breconcil", r"\b(?:side by side|side-by-side)\b", r"\bdiff(?:erence)?s? between\b"],
    "profile": [r"\bprofil(?:e|ing)\b", r"\bdata quality\b", r"\bhealth check\b", r"\banomal"],
    "lineage": [r"\blineage\b", r"\bupstream\b", r"\bdownstream\b", r"\bwhere .{0,40} comes? from\b"],
    "change_impact": [r"\bimpact\b", r"\baffected\b", r"\bblast radius\b"],
    "sql_review": [r"\breview (?:the |this |these )?(?:sql|logic|mapping|queries)\b", r"\bmake sense\b", r"\bcode review\b", r"\b(?:fix|check|debug|correct) (?:the |this |my )?(?:join|joins|sql|query|logic|bug|where clause|filter)\b",
                   r"\b(?:wrong|broken|buggy|incorrect) (?:join|sql|query|logic)\b"],
    "sql_write": [r"\b(?:write|draft|give me|create) (?:me )?(?:a |an |the |some )?(?:sql|query|queries|select)\b", r"\bquery (?:that|to|which|for)\b"],
    "explain": [r"\bexplain\b", r"\bwalk me through\b", r"\bwhat (?:is|does|are)\b"],
    "lookup": [r"\bhow many\b", r"\bcount of\b", r"\blist (?:all|the)\b", r"\bwhich\b"],
    "analysis": [r"\bwhy\b", r"\banaly[sz]", r"\bbreak ?down\b", r"\btrend\b", r"\bby (?:region|month|week|day|channel|product|market|segment)\b"],
}
PRIO = ["etl_build", "change_impact", "sql_review", "qa_sql", "profile", "dashboard", "report", "compare", "lineage", "file", "visualize", "sql_write", "analysis", "explain", "lookup"]
ENGINE_OF = {"dashboard": "dashboard", "report": "document", "visualize": "visual", "file": "file"}
INTENT_LABEL = {"report": "document", "visualize": "visual"}
OUTPUT_KINDS = {"dashboard", "report", "visualize", "file"}

# how a clause refers back to something produced
EDIT_VERBS = re.compile(r"\b(edit|update|change|modify|tweak|adjust|fix|revise|rework|redo|regenerate|rebuild|re-?render|re-?create|rename|recolou?r|restyle|reformat|move|swap|remove|drop|delete|hide|"
                        r"add|insert|append|put|replace|shorten|lengthen|expand|extend|trim|resize|enlarge|shrink|rotate|bold|italici[sz]e|underline|revert|undo|go back|roll back|undo|make|turn|convert|"
                        r"split|merge|combine|reorder|sort|widen|narrow|darken|lighten|brand|re-?brand|polish|clean up|tidy|correct|amend)\b")
DEFINITE = re.compile(r"\b(the|that|this|those|these|my|our|your|previous|earlier|last|latest|existing|current|same|generated|created|built|above|first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|old|original)\b")
INDEFINITE = re.compile(r"\b(a|an|another|a new|one more|new|additional|separate|extra|fresh)\s+(?:\w+\s+){0,3}(?:dash-?boards?|reports?|documents?|pdfs?|charts?|graphs?|visuals?|files?|excels?|spreadsheets?|workbooks?|memos?|briefs?|write-?ups?|one-?pagers?|decks?|pictures?|plots?|heat ?maps?|queries|sqls?)\b")
PRONOUN_REF = re.compile(r"\b(it|that|this|them|those|these|the (?:one|ones|thing))\b")
# artifact nouns -> ledger domain (+ format hint)
ARTIFACT_NOUNS: List[Tuple[str, str, Optional[str]]] = [
    (r"\bpdfs?\b", "document", "pdf"), (r"\bword docs?\b|\bdocx\b|\bword (?:document|file|version)\b", "document", "docx"), (r"\bmarkdown\b|\.md\b", "document", "md"),
    (r"\b(?:reports?|documents?|docs?|memos?|briefs?|write-?ups?|one-?pagers?|runbooks?|specs?|data dictionar(?:y|ies)|release notes|test plans?|readmes?|proposals?|post-?mortems?|minutes|papers?|decks?)\b", "document", None),
    (r"\bdash-?boards?\b", "dashboard", None),
    (r"\b(?:charts?|graphs?|plots?|visuals?|visuali[sz]ations?|pictures?|figures?|heat ?maps?|tree ?maps?|waterfalls?|sankeys?|scatter(?: plots?)?|histograms?|gauges?|funnels?|bump charts?|slope charts?|timelines?)\b", "chart", None),
    (r"\b(?:excel|xlsx|spreadsheets?|workbooks?)\b", "file", "xlsx"), (r"\bcsv\b", "file", "csv"), (r"\bsql files?\b|\.sql\b|\b(?:the|that|those) (?:sqls?|queries|scripts?)\b", "file", "sql"),
    (r"\b(?:images?|pngs?|jpe?gs?|logos?|icons?|pictures? (?:i|we) (?:uploaded|attached|sent))\b", "image", None),
]
# object nouns that only exist inside one kind of artifact (an unnamed reference: "add a section on returns")
PART_NOUNS: List[Tuple[str, str]] = [
    (r"\b(?:sections?|chapters?|appendix|appendices|pages?|paragraphs?|executive summary|cover(?: page)?|table of contents|toc|headings?|footnotes?|citations?|conclusion|introduction|methodology|preface|foreword)\b", "document"),
    (r"\b(?:panels?|kpis?|tiles?|filters?|widgets?|cross-?filter|drill|scorecard|cards?|strip)\b", "dashboard"),
    (r"\b(?:legend|axis|axes|series|markers?|grid ?lines?|data labels?|tooltips?|x-axis|y-axis|colou?r scheme)\b", "chart"),
    (r"\b(?:sheets?|tabs?|workbook|column headers?|freeze panes?|cells?)\b", "file"),
]
DOMAIN_KINDS = {"document": ("document",), "dashboard": ("dashboard",), "chart": ("visual", "chart"), "file": ("file", "document"), "image": ("upload", "file")}
ORDINALS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5}
RECENCY = re.compile(r"\b(previous|earlier|last|latest|most recent|recent|existing|current|above|that|this|same|generated|created|built|you (?:made|built|created|generated|produced|gave))\b")
DEPENDS = re.compile(r"\b(from (?:that|those|these|the above|the same)|using (?:that|those|the above|the same|it|them)|based on (?:that|those|it|them|the above)|of the same|for the same|with (?:that|those|these|the) (?:data|results?|numbers|datasets?|extract)|"
                     r"out of (?:it|that|them)|on top of (?:it|that)|and then|after that|once (?:that|it)(?:'s| is) done|the results? of|those results|that result|them both|both of them|all of them|compare them|compare those)\b")
EXTRACT_NOUN = re.compile(r"\b(extracts?|mappings?|specs?|documents?|files?|sheets?|workbooks?|spreadsheets?|uploads?|attachments?|feeds?|tables?|datasets?|sources?)\b")
OTHER_SUBJECT = re.compile(r"\b(another|the other|the second|the 2nd|the first|the 1st|the third|the 3rd|the remaining|the next|each|both|every|all (?:the|of the)) (?:\w+ )?(extracts?|mappings?|specs?|documents?|files?|sheets?|workbooks?|spreadsheets?|uploads?|attachments?|tables?|datasets?)\b")
CONNECTOR_START = re.compile(r"^(?:and|also|then|plus|but|next|finally|lastly|additionally|as well as|afterwards|after that|on top of that|oh and|&)\b[,\s]*", re.I)

ASK_WORD_RE = re.compile("|".join(p for pats in ASK_PATTERNS.values() for p in pats))


# --------------------------------------------------------------------------- #
# Segmentation
# --------------------------------------------------------------------------- #

def segment(text: str) -> List[Dict[str, Any]]:
    """Clauses of the message, each {"text", "sentence": n, "pos": n}. Splits on sentence ends, list items and
    coordinations between two ask-bearing fragments; never on 'and' inside a plain noun list."""
    raw = re.sub(r"[ \t]+", " ", str(text or "")).strip()
    if not raw:
        return []
    # list items and line breaks are sentence boundaries
    raw = re.sub(r"\s*\n\s*(?:\d{1,2}[.)]|[-*•]|\(\d\))\s+", ". ", raw)
    raw = re.sub(r"(?:^|\s)(?:\d{1,2}[.)])\s+(?=[a-zA-Z])", ". ", raw)
    raw = re.sub(r"\s*\n+\s*", ". ", raw)
    sentences = [s.strip() for s in re.split(r"(?<=[.?!;])\s+", raw) if s.strip()]
    clauses: List[Dict[str, Any]] = []
    for si, sent in enumerate(sentences):
        for frag in _split_coordinations(sent):
            m = CONNECTOR_START.match(frag)
            connector = m.group(0).strip(" ,").lower() if m else ""
            frag = CONNECTOR_START.sub("", frag).strip(" ,;.")
            if not frag:
                continue
            if len(frag.split()) < 2 and not ASK_WORD_RE.search(frag.lower()):
                if clauses and clauses[-1]["sentence"] == si:
                    clauses[-1]["text"] += " " + frag
                continue
            clauses.append({"text": frag, "sentence": si, "pos": len(clauses), "connector": connector})
    return clauses or [{"text": raw, "sentence": 0, "pos": 0}]


_COORD = re.compile(r"\s*(?:,\s*(?:and\s+)?(?:also\s+|then\s+|finally\s+|lastly\s+)?|\s+and\s+(?:also\s+|then\s+)?|\s+(?:also|then|plus|as well as|afterwards|after that|additionally|on top of that)\s+|\s*;\s*)", re.I)


def _split_coordinations(sentence: str) -> List[str]:
    parts = _COORD.split(sentence)
    seps = _COORD.findall(sentence)
    if len(parts) <= 1:
        return [sentence]
    out: List[str] = [parts[0]]
    for sep, frag in zip(seps, parts[1:]):
        prev_low, frag_low = out[-1].lower(), frag.lower()
        strong_sep = bool(re.search(r"\b(also|then|plus|as well as|afterwards|after that|additionally|on top of that)\b|;", sep, re.I))
        both_asks = bool(ASK_WORD_RE.search(frag_low)) and bool(ASK_WORD_RE.search(prev_low)) and len(frag.split()) >= 2
        verb_start = bool(re.match(r"\s*(?:build|create|make|generate|write|give|produce|prepare|put|add|edit|update|change|fix|rename|remove|drop|show|draw|export|compare|profile|check|explain|list|tell|send|turn|convert|revise)\b", frag_low))
        # "a bar and line chart", "pdf and excel": chart types / formats joined by 'and' are one ask's outputs
        prev_last = prev_low.split()[-1] if prev_low.split() else ""
        frag_first = frag_low.split()[0] if frag_low.split() else ""
        joined_outputs = (prev_last in _TYPE_WORDS and frag_first in _TYPE_WORDS) or (prev_last in _FORMAT_WORDS and frag_first in _FORMAT_WORDS)
        # "... with null counts and a heatmap": a bare output noun phrase is an output of the ask before it, not an ask
        bare_output = len(frag.split()) <= 3 and bool(re.fullmatch(r"(?:an? |the |one |two |three )?(?:\w+ )?(?:charts?|graphs?|plots?|heat ?maps?|tree ?maps?|visuals?|pdfs?|excel|xlsx|csv|spreadsheets?|workbooks?|tables?|diagrams?|pictures?)", frag_low.strip(" .,")))
        # "a detailed analysis and conclusion with report": a part of the same deliverable named without a verb is a section of it, not a second ask
        # (real run: this built two PDFs of the same analysis)
        section_noun = (not verb_start and not strong_sep
                        and bool(re.match(r"\s*(?:an? |the |its |a short |a brief |final )?(?:conclusions?|summary|recommendations?|findings|next steps|key points|takeaways?|root cause)\b", frag_low)))
        if not joined_outputs and not bare_output and not section_noun and (strong_sep or both_asks or (verb_start and len(frag.split()) >= 3)):
            out.append(frag)
        else:
            out[-1] = out[-1] + sep + frag
    return [p.strip() for p in out if p.strip()]


_TYPE_WORDS = {"bar", "bars", "line", "lines", "area", "scatter", "pie", "doughnut", "donut", "column", "columns", "stacked", "heatmap", "treemap", "histogram", "gauge", "radar", "funnel", "waterfall", "table", "kpi", "kpis"}
_FORMAT_WORDS = {"pdf", "excel", "xlsx", "csv", "word", "docx", "markdown", "md", "html", "png", "svg", "json", "sql", "txt"}
_GENERIC_WORDS = {"sql", "sqls", "query", "queries", "script", "scripts", "logic", "check", "checks", "data", "numbers", "results", "result", "output", "outputs", "version",
                  "build", "create", "make", "give", "show", "export", "file", "files", "update", "edit", "fix", "change", "send", "redo", "rebuild", "differences", "difference",
                  "title", "bold", "earlier", "dark", "theme", "typo", "second", "first", "third", "recolour", "recolor", "colour", "color", "load", "loads", "loading", "extract", "extracts"}


def _content_words(terms: List[str]) -> List[str]:
    out = []
    for t in terms:
        ws = [w for w in t.split() if not ASK_WORD_RE.search(w) and w not in _TYPE_WORDS and w not in _FORMAT_WORDS and w not in _GENERIC_WORDS]
        if ws:
            out.append(" ".join(ws))
    return out


# --------------------------------------------------------------------------- #
# Classification
# --------------------------------------------------------------------------- #

def classify(clause_low: str) -> Dict[str, Any]:
    """{kind, also: [...], scores: {...}, evidence: [...]} for one clause."""
    from .. import intent
    scores: Dict[str, float] = {}
    ev: Dict[str, List[str]] = {}

    def add(k: str, w: float, why: str) -> None:
        scores[k] = scores.get(k, 0.0) + w
        ev.setdefault(k, []).append(why)

    for t, h in intent.lexical_hits(clause_low).items():
        if t in PRIO:
            add(t, 4.0 if h["strong"] else 1.5, "keyword: " + ", ".join(h["words"][:2]))
    for t, (v, e) in intent._score_paraphrases(clause_low).items():
        if t in PRIO:
            add(t, min(v, 4.0), "phrase: " + "; ".join(e[:2]))
    for t, pats in ASK_PATTERNS.items():
        for i, p in enumerate(pats):
            m = re.search(p, clause_low)
            if m:
                add(t, 3.5 if i == 0 else 2.5 if t in OUTPUT_KINDS else 1.5, "ask word: " + m.group(0)[:30])
                break
    if "report" in scores and re.search(r"\b(?:the|that|this|from the|in the|of the) (?:attached|uploaded|mapping|spec|source)? ?(?:documents?|docs?|spreadsheets?)\b", clause_low) \
            and not re.search(r"\b(?:build|create|make|write|prepare|produce|generate|draft|put together|need|want|turn .{0,30} into)\b[^.?!]{0,30}\b(?:reports?|documents?|pdfs?|memos?|briefs?)\b", clause_low):
        scores["report"] *= 0.3                                           # "from the document" is an input, not the ask
        ev.setdefault("report", []).append("document word reads as an input")
    if "file" in scores and re.search(r"\b(?:attached|uploaded|this|the attached|from the|in the) (?:\w+ )?(?:excel|spreadsheet|workbook|csv|file)s?\b", clause_low) \
            and not re.search(r"\b(?:as|into|to|in) (?:a |an )?(?:new )?(?:excel|spreadsheet|workbook|csv|file)\b|\b(?:excel|csv|file) (?:of|with|containing)\b|\bexport\b", clause_low):
        scores["file"] *= 0.3
        ev.setdefault("file", []).append("file word reads as an input")
    # "dashboard for another extract" vs "the numbers on the dashboard"
    if "dashboard" in scores:
        from ..dashboard import planner as _dp
        sig = _dp.dashboard_signal(clause_low)
        if not sig.get("explicit") and not sig.get("implied") and re.search(r"\b(?:on|in|from|of|behind|under) the dash-?board\b", clause_low):
            scores["dashboard"] *= 0.3
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    kind = None
    if ranked:
        top = ranked[0][1]
        contenders = [k for k, v in ranked if v >= 0.6 * top and v >= 2.0] or [ranked[0][0]]
        kind = next((p for p in PRIO if p in contenders), ranked[0][0])
    else:
        kind = "lookup" if ("?" in clause_low and len(clause_low.split()) <= 12) else "analysis"
    also = [k for k, v in ranked if k != kind and v >= 2.5 and k in OUTPUT_KINDS][:2]
    if kind == "report" and "file" in also and not re.search(r"\b(?:excel|xlsx|csv|spreadsheet|workbook|sql file|\.sql|json file|text file)\b", clause_low):
        also.remove("file")                                                 # "pdf" is the document's format, not a second file
    if kind == "dashboard" and "visualize" in also:
        also.remove("visualize")
    return {"kind": kind, "also": also, "scores": {k: round(v, 1) for k, v in ranked[:5]}, "evidence": ev.get(kind, [])[:3]}


# --------------------------------------------------------------------------- #
# Subjects
# --------------------------------------------------------------------------- #

def _subjects(clause: str, clause_low: str, uploads: List[Dict[str, Any]], all_uploads: List[Dict[str, Any]]) -> Dict[str, Any]:
    tables = sorted({m.lower() for m in re.findall(r"\b([A-Za-z_][\w$]*\.[A-Za-z_][\w$]*)\b", clause) if not m.lower().endswith((".xlsx", ".docx", ".pdf", ".csv", ".sql", ".zip", ".txt", ".md", ".png", ".jpg", ".json", ".html"))})
    idents = [c for c in re.findall(r"\b([A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+)\b", clause) if len(c) <= 40]
    words = set(_ledger.tokens(clause_low))
    matched: List[Dict[str, Any]] = []
    pool = uploads or all_uploads
    for up in pool:
        if up.get("doc_kind") == "image":
            continue
        toks = set(up.get("tokens") or [])
        overlap = words & toks
        ident_hit = any(i.lower() in str(up.get("title", "")).lower() for i in idents)
        table_hit = any(t.split(".")[-1] in " ".join(up.get("tables") or []) for t in tables) if tables else False
        if ident_hit or table_hit or (overlap and (len(overlap) >= 2 or len(toks) <= 2 or any(len(w) >= 5 for w in overlap))):
            matched.append({"doc_id": up["id"], "name": up["title"], "why": "name match: " + ", ".join(sorted(overlap)[:3]) if overlap else ("identifier in the name" if ident_hit else "names the same table"),
                            "score": len(overlap) + (2 if ident_hit else 0) + (1 if table_hit else 0)})
    matched.sort(key=lambda m: -m["score"])
    other = OTHER_SUBJECT.search(clause_low)
    placeholder = None
    if other and not matched:
        placeholder = other.group(1)
    terms: List[str] = []
    if not tables and not matched and not placeholder:
        from .. import intent
        terms = _content_words(intent._search_terms(clause, clause_low, {"tables_named": []}))[:3]
    return {"tables": tables[:8], "identifiers": idents[:8], "uploads": matched[:3], "placeholder": placeholder, "terms": terms}


def _fill_placeholders(asks: List[Dict[str, Any]], pool: List[Dict[str, Any]], questions: List[Dict[str, Any]]) -> None:
    """'another extract' / 'the other extract' -> the upload no other ask took, when that is unambiguous."""
    non_image = [u for u in pool if u.get("doc_kind") != "image"]
    taken = {m["doc_id"] for a in asks for m in a["subjects"].get("uploads") or []}
    for a in asks:
        ph = a["subjects"].get("placeholder")
        if not ph:
            continue
        m = re.match(r"(the first|the 1st|the second|the 2nd|the third|the 3rd)", ph)
        chosen: Optional[Dict[str, Any]] = None
        why = ""
        if m:
            idx = ORDINALS.get(m.group(1).split()[-1], 0)
            ordered = sorted(non_image, key=lambda u: (str(u.get("when") or ""), u["id"]))
            if 0 < idx <= len(ordered):
                chosen, why = ordered[idx - 1], f"{m.group(1)} attachment"
        elif ph.startswith(("another", "the other", "the remaining", "the next")):
            free = [u for u in non_image if u["id"] not in taken]
            if len(free) == 1:
                chosen, why = free[0], "the only attachment no other ask is about"
            elif len(non_image) == 2 and len(taken) == 1:
                chosen = next((u for u in non_image if u["id"] not in taken), None); why = "the other of the two attachments"
        elif ph.startswith(("each", "both", "every", "all")):
            a["subjects"]["uploads"] = [{"doc_id": u["id"], "name": u["title"], "why": ph, "score": 1} for u in non_image[:6]]
            a["subjects"]["placeholder"] = None
            continue
        if chosen:
            a["subjects"]["uploads"] = [{"doc_id": chosen["id"], "name": chosen["title"], "why": why, "score": 1}]
            a["subjects"]["placeholder"] = None
            taken.add(chosen["id"])
        elif non_image:
            opts = [{"text": f"{u['title']} (doc_id {u['id']})", "recommended": i == 0} for i, u in enumerate([u for u in non_image if u["id"] not in taken][:3] or non_image[:3])]
            if len(opts) > 1:
                questions.append({"id": f"subject_{a['n']}", "question": f"Ask {a['n']} ('{a['text'][:60]}'): which attachment is it about?", "why": f"'{ph}' does not settle it.",
                                  "options": opts + [{"text": "All of them"}]})
                a["subjects"]["unresolved"] = ph


# --------------------------------------------------------------------------- #
# References
# --------------------------------------------------------------------------- #

def _reference(clause_low: str, kind: str, led: Dict[str, Any], has_history: bool) -> Optional[Dict[str, Any]]:
    """What the clause refers back to, if anything: {"domain", "format", "nouns", "ordinal", "explicit"}."""
    indefinite = INDEFINITE.search(clause_low)
    domain = fmt = None
    nouns: List[str] = []
    for pat, dom, f in ARTIFACT_NOUNS:
        m = re.search(pat, clause_low)
        if m:
            # the noun must be definite ("the pdf", "that chart") or governed by an edit verb without an article
            span = clause_low[max(0, m.start() - 60):m.start()]
            if indefinite and indefinite.end() >= m.start() and indefinite.start() <= m.start():
                continue
            if re.search(r"\b(?:in|into|as|to|per)\s+$", span):
                continue                                                 # "put it in excel", "as pdf": an output format, not a reference
            # definite word right before the noun (one adjective / title word allowed: "the previous pdf", "the activations dashboard")
            definite = re.search(r"\b(?:the|that|this|those|these|my|our|your)\s+(?:(?:previous|earlier|last|latest|existing|current|same|generated|created|built|above|first|second|third|fourth|fifth|old|original|updated|revised|new|other)\s+)*(?:[\w'-]+\s+)?$", span)
            verb_only = re.search(r"\b(?:edit|update|change|modify|tweak|adjust|fix|revise|rework|redo|regenerate|rebuild|re-?render|rename|recolou?r|restyle|reformat|revert|undo|polish|re-?brand)\s+(?:(?:the|that|this|my|our)\s+)?(?:\w+\s+)?$", span)
            if definite or verb_only:
                domain, fmt, nouns = dom, f, [m.group(0)]
                break
    explicit = bool(domain)
    if not domain and indefinite:
        return None                                                      # "a bar chart of ...", "a new dashboard": new work, whatever else the clause says
    if not domain:
        for pat, dom in PART_NOUNS:
            m = re.search(pat, clause_low)
            if m and EDIT_VERBS.search(clause_low):
                domain, nouns = dom, [m.group(0)]
                break
    if not domain and has_history and EDIT_VERBS.search(clause_low) and PRONOUN_REF.search(clause_low) and not indefinite \
            and not re.search(r"\b(?:how many|count|which|why|select)\b", clause_low):
        domain = "any"
    if not domain:
        return None
    ordinal = next((n for w, n in ORDINALS.items() if re.search(r"\b" + w + r"\b", clause_low)), None)
    if ordinal and indefinite and indefinite.group(1) in ("second", "third"):
        ordinal = None
    return {"domain": domain, "format": fmt, "nouns": nouns, "ordinal": ordinal, "explicit": explicit, "recency": bool(RECENCY.search(clause_low))}


def _resolve(ref: Dict[str, Any], clause_low: str, led: Dict[str, Any], ask_n: int, questions: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    kinds = ("document", "dashboard", "visual", "chart", "file") if ref["domain"] == "any" else DOMAIN_KINDS.get(ref["domain"], ())
    cands = _ledger.by_kind(led, *kinds)
    if ref["domain"] == "image":
        cands = [c for c in cands if (c["kind"] == "upload" and c.get("doc_kind") == "image") or (c["kind"] == "file" and c.get("file_kind") in ("png", "jpeg", "jpg", "svg"))]
    if ref.get("format"):
        f = ref["format"]
        narrowed = [c for c in cands if (c["kind"] == "document" and (f in (c.get("formats") or []) or not c.get("formats"))) or (c["kind"] == "file" and c.get("file_kind") == f)]
        if narrowed:
            cands = narrowed
    # a built file that belongs to a document is the document (that is where edits go)
    seen_docs = {c["id"] for c in cands if c["kind"] == "document"}
    cands = [c for c in cands if not (c["kind"] == "file" and c.get("report_id") and int(c["report_id"]) in seen_docs)]
    if ref["domain"] == "file":
        cands = [c for c in cands if c["kind"] == "file" or "xlsx" in (c.get("formats") or [])]
    if not cands:
        return {"domain": ref["domain"], "resolved": None, "confidence": "none", "why": f"nothing of that kind ({ref['domain']}) exists in this conversation yet", "candidates": []}
    words = set(_ledger.tokens(clause_low)) - {n.strip() for n in ref["nouns"]}
    scored = []
    type_words = {w for w in re.findall(r"[a-z_]+", clause_low) if w in _TYPE_WORDS or w in _FORMAT_WORDS}
    for c in cands:
        overlap = words & set(c.get("tokens") or [])
        # dataset / panel / section names count too
        extra = words & set(t for name in (c.get("datasets") or []) + (c.get("sections") or []) + (c.get("panel_titles") or []) for t in _ledger.tokens(str(name)))
        # "the pie chart" -> the pie; "the excel" -> the xlsx
        typed = 1 if (str(c.get("chart_type") or "").replace("_bar", "").replace("horizontal", "bar") in type_words or str(c.get("file_kind") or "") in type_words
                      or any(f in type_words for f in (c.get("formats") or []))) else 0
        scored.append((len(overlap) * 2 + len(extra) + typed * 2, c, len(overlap) + len(extra)))
    best = max(s for s, _, _ in scored)
    if best > 0:
        top = [(c, o) for s, c, o in scored if s == best]
        if len(top) == 1:
            c0, o0 = top[0]
            why = "its title matches the words of the request" if o0 else f"the only {', '.join(sorted(type_words))} among the {ref['domain']}s" if len(cands) > 1 else "the only one of its kind in this conversation"
            return {"domain": ref["domain"], "resolved": _ref_item(c0), "confidence": "high", "why": why, "candidates": [_ref_item(c) for _, c, _ in scored[:4]]}
        cands = [c for c, _ in top]
    if ref.get("ordinal"):
        ordered = sorted(cands, key=lambda c: (str(c.get("when") or ""), str(c["id"])))
        if ref["ordinal"] <= len(ordered):
            return {"domain": ref["domain"], "resolved": _ref_item(ordered[ref["ordinal"] - 1]), "confidence": "high", "why": f"the {ref['ordinal']}. one produced", "candidates": [_ref_item(c) for c in ordered[:4]]}
    newest = sorted(cands, key=lambda c: (c.get("order", 0), c["kind"]))[0]
    if len(cands) == 1:
        return {"domain": ref["domain"], "resolved": _ref_item(newest), "confidence": "high", "why": "the only one of its kind in this conversation", "candidates": [_ref_item(newest)]}
    kinds_present = {c["kind"] for c in cands}
    if ref.get("recency") and (ref["domain"] != "any" or len(kinds_present) == 1):
        return {"domain": ref["domain"], "resolved": _ref_item(newest), "confidence": "medium", "why": "the most recent one (the wording points at the latest)", "candidates": [_ref_item(c) for c in cands[:4]]}
    # one kind, and the newest is alone in the latest answer: that is the one people mean ("the chart" after one chart)
    if len(kinds_present) == 1 and ref["domain"] != "any":
        same_turn = [c for c in cands if c.get("message_id") is not None and c.get("message_id") == newest.get("message_id")] if newest.get("message_id") is not None else [newest]
        if len(same_turn) == 1:
            return {"domain": ref["domain"], "resolved": _ref_item(newest), "confidence": "medium", "why": "the latest one; the other candidates are listed in case another was meant", "candidates": [_ref_item(c) for c in cands[:4]]}
    opts = [{"text": _ledger.describe(c)[:90], "recommended": i == 0} for i, c in enumerate(sorted(cands, key=lambda c: (c.get("order", 0), c["kind"]))[:4])]
    questions.append({"id": f"ref_{ask_n}", "question": f"Ask {ask_n} ('{clause_low[:60]}'): which one do you mean?", "why": f"{len(cands)} {ref['domain'] if ref['domain'] != 'any' else 'artifacts'} exist in this conversation and the words do not single one out.",
                      "options": opts})
    return {"domain": ref["domain"], "resolved": _ref_item(newest), "confidence": "low", "why": "several candidates; the newest is taken unless the user picks another (question posted)", "candidates": [_ref_item(c) for c in cands[:4]]}


def _ref_item(c: Dict[str, Any]) -> Dict[str, Any]:
    out = {"kind": c["kind"], "id": c["id"], "title": (c.get("title") or "")[:100], "describe": _ledger.describe(c)}
    for k in ("version", "formats", "route", "chart_type", "file_kind", "doc_kind", "report_id", "message_id", "file_id", "datasets", "built"):
        if c.get(k) is not None:
            out[k] = c[k]
    return out


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def infer(question: str, understanding: Optional[Dict[str, Any]], constraints: Dict[str, Any], task_types: List[str],
          docs: List[Dict[str, Any]], led: Dict[str, Any], prior: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from .. import intake, intent
    clauses = segment(question)
    has_history = bool(led.get("turns")) or bool(led.get("items"))
    attached = [x for x in _ledger.by_kind(led, "upload") if any(int(d.get("doc_id", -1)) == x["id"] for d in docs)] if docs else []
    all_uploads = _ledger.by_kind(led, "upload")
    questions: List[Dict[str, Any]] = []
    asks: List[Dict[str, Any]] = []
    msg_low = question.lower()
    msg_window = intent._window(msg_low, constraints)
    for cl in clauses:
        low = cl["text"].lower()
        cls = classify(low)
        c_cons = intake._constraints(cl["text"], low)
        ref = _reference(low, cls["kind"], led, has_history)
        edit = _resolve(ref, low, led, len(asks) + 1, questions) if ref else None
        kind = cls["kind"]
        if edit and edit.get("resolved"):
            dom = edit["resolved"]["kind"]
            kind = {"document": "report", "dashboard": "dashboard", "visual": "visualize", "chart": "visualize", "file": "file", "upload": kind}.get(dom, kind)
            if kind == "report" and edit["resolved"].get("formats") == ["xlsx"]:
                kind = "file"
        elif edit and ref["explicit"]:
            # refers to something that does not exist yet: build it new and say so
            kind = {"document": "report", "dashboard": "dashboard", "chart": "visualize", "file": "file", "image": kind}.get(ref["domain"], kind)
        subj = _subjects(cl["text"], low, attached, all_uploads)
        if c_cons.get("columns_named") and subj.get("uploads"):           # SALES_A in "the SALES_A extract" names the attachment, not a column
            names = " ".join(u["name"].lower() for u in subj["uploads"])
            c_cons["columns_named"] = [x for x in c_cons["columns_named"] if x.lower() not in names]
        ask = {"n": len(asks) + 1, "text": cl["text"], "sentence": cl["sentence"], "kind": kind, "engine": ENGINE_OF.get(kind, "data"), "also": cls["also"],
               "task_types": list(dict.fromkeys(intent.INTENT_TO_TASK.get(kind, [kind]) + [t for a in cls["also"] for t in intent.INTENT_TO_TASK.get(a, [a])])),
               "subjects": subj, "constraints": {k: v for k, v in c_cons.items() if v and k in ("chart_types", "colors", "shades", "style", "formats", "top_n", "sort", "time_window", "dates_mentioned", "columns_named")},
               "window": intent._window(low, c_cons) or None, "edit": edit if edit and edit.get("resolved") else None,
               "missing_reference": (edit if edit and not edit.get("resolved") else None), "depends_on": [], "confidence": _confidence(cls, edit), "evidence": cls["evidence"]}
        sequential = cl.get("connector", "") in ("then", "after that", "afterwards", "next", "finally", "lastly") or bool(re.search(r"\b(the (?:differences?|diff|comparison|findings?|results?|numbers|output|answer|list))\b", low))
        if (DEPENDS.search(low) or sequential) and asks:
            ask["depends_on"] = [asks[-1]["n"]] if not re.search(r"\b(them both|both of them|all of them|compare them|compare those|those results)\b", low) else [a["n"] for a in asks]
        asks.append(ask)
    asks = _merge_same_edits(asks, questions)
    _fill_placeholders(asks, attached or all_uploads, questions)
    _inherit_subjects(asks, constraints, understanding, docs, prior)
    # message-level window / formats / look apply to every ask that has none of its own
    for a in asks:
        if not a["window"] and msg_window:
            a["window"] = msg_window
        if len(asks) == 1:
            for k in ("chart_types", "colors", "shades", "style", "formats", "top_n", "sort", "columns_named"):
                if constraints.get(k) and not a["constraints"].get(k):
                    a["constraints"][k] = constraints[k]
    # a single clause follows the intent engine's reading (it weighs the whole message, context and documents)
    if len(asks) == 1 and understanding and understanding.get("primary") in PRIO and not asks[0]["edit"]:
        a = asks[0]
        if understanding.get("mode") in ("explicit", "inferred", "follow_up") or a["kind"] in ("lookup", "analysis", "explain"):
            a["kind"] = understanding["primary"]; a["engine"] = ENGINE_OF.get(a["kind"], "data")
            a["task_types"] = list(dict.fromkeys(intent.INTENT_TO_TASK.get(a["kind"], [a["kind"]]) + [t for s in understanding.get("secondary") or [] for t in intent.INTENT_TO_TASK.get(s, [s])]))
            a["also"] = list(understanding.get("secondary") or [])
    shared = _shared(asks)
    return {"asks": asks, "multi": len(asks) > 1, "shared": shared, "questions": questions[:3],
            "unresolved": [{"ask": a["n"], "what": a["missing_reference"]["why"]} for a in asks if a.get("missing_reference")] + [{"ask": a["n"], "what": f"subject '{a['subjects']['unresolved']}' not settled"} for a in asks if a["subjects"].get("unresolved")],
            "summary": summarize(asks)}


def fallback(question: str, understanding: Optional[Dict[str, Any]], constraints: Dict[str, Any], task_types: List[str], docs: List[Dict[str, Any]]) -> Dict[str, Any]:
    kind = (understanding or {}).get("primary") or next((t for t in PRIO if t in task_types), "analysis")
    ask = {"n": 1, "text": question.strip()[:300], "sentence": 0, "kind": kind, "engine": ENGINE_OF.get(kind, "data"), "also": list((understanding or {}).get("secondary") or []),
           "task_types": list(task_types), "subjects": {"tables": list(constraints.get("tables_named") or []), "identifiers": [], "uploads": [{"doc_id": d["doc_id"], "name": d["file_name"]} for d in docs[:3]], "placeholder": None, "terms": []},
           "constraints": {k: v for k, v in constraints.items() if v and k in ("chart_types", "colors", "formats", "top_n", "time_window")}, "window": (understanding or {}).get("window"),
           "edit": None, "missing_reference": None, "depends_on": [], "confidence": 0.5, "evidence": ["fallback: one ask from the intent engine"]}
    return {"asks": [ask], "multi": False, "shared": {"data_groups": [{"group": 1, "asks": [1], "subjects": ask["subjects"]}]}, "questions": [], "unresolved": [], "summary": summarize([ask])}


def _merge_same_edits(asks: List[Dict[str, Any]], questions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """'update the dashboard: drop the pie and add a filter' is one feedback round on one artifact, not two asks."""
    out: List[Dict[str, Any]] = []
    for a in asks:
        prev = out[-1] if out else None
        if prev and prev.get("edit") and a.get("edit") and prev["edit"]["resolved"]["kind"] == a["edit"]["resolved"]["kind"] and prev["edit"]["resolved"]["id"] == a["edit"]["resolved"]["id"]:
            prev["text"] = prev["text"] + "; " + a["text"]
            prev["confidence"] = max(prev["confidence"], a["confidence"])
            for k, v in a["constraints"].items():
                prev["constraints"].setdefault(k, v)
            # a question posted for the merged clause is dropped (the first clause settled the target)
            questions[:] = [q for q in questions if q["id"] != f"ref_{a['n']}"]
            continue
        out.append(a)
    for i, a in enumerate(out, 1):
        for q in questions:
            if q["id"] == f"ref_{a['n']}" or q["id"] == f"subject_{a['n']}":
                q["id"] = q["id"].split("_")[0] + f"_{i}"
        a["n"] = i
    return out


def _confidence(cls: Dict[str, Any], edit: Optional[Dict[str, Any]]) -> float:
    sc = cls.get("scores") or {}
    top = max(sc.values()) if sc else 0.0
    base = 0.9 if top >= 6 else 0.75 if top >= 3.5 else 0.55 if top >= 2 else 0.4
    if edit and edit.get("resolved"):
        base = min(base, {"high": 0.9, "medium": 0.7, "low": 0.5}.get(edit.get("confidence"), 0.6))
    return round(base, 2)


def _inherit_subjects(asks: List[Dict[str, Any]], constraints: Dict[str, Any], understanding: Optional[Dict[str, Any]], docs: List[Dict[str, Any]], prior: Optional[Dict[str, Any]]) -> None:
    def has(a: Dict[str, Any]) -> bool:
        s = a["subjects"]
        return bool(s.get("tables") or s.get("uploads") or s.get("placeholder") or s.get("unresolved"))

    for i, a in enumerate(asks):
        if has(a) or a.get("edit"):
            continue
        own_words = _content_words(a["subjects"].get("terms") or [])
        same_ref = bool(re.search(r"\b(same|those|them|it|that data|the data|the above|the results?)\b", a["text"].lower()))
        donor = None
        # forward inside the same sentence ("QA SQLs, load SQLs for extract A"), then backwards, then forward anywhere --
        # but an ask with business words of its own ("a dashboard for activations by region") keeps its own subject
        if not own_words or same_ref:
            for b in asks[i + 1:]:
                if b["sentence"] == a["sentence"] and has(b):
                    donor = b; break
            if donor is None:
                for b in reversed(asks[:i]):
                    if has(b) or (b.get("edit") and same_ref):
                        donor = b; break
            if donor is None:
                donor = next((b for b in asks[i + 1:] if has(b)), None)
        if donor is not None:
            src = donor["subjects"] if has(donor) else {"tables": [], "uploads": [], "from_edit": donor["edit"]["resolved"]["describe"] if donor.get("edit") else None}
            a["subjects"] = {**a["subjects"], "tables": list(src.get("tables") or []), "uploads": list(src.get("uploads") or []), "inherited_from": donor["n"],
                             **({"from_edit": src["from_edit"]} if src.get("from_edit") else {})}
            if a["subjects"].get("terms") and (a["subjects"]["tables"] or a["subjects"]["uploads"]):
                a["subjects"]["terms"] = []
            continue
        # nothing in the message: the message-level subjects (named tables, attached documents, the previous question's)
        tables = list(constraints.get("tables_named") or [])
        if not tables and understanding:
            tables = [s for s in (understanding.get("subjects") or []) if "." in str(s)]
        ups = [{"doc_id": int(d["doc_id"]), "name": d["file_name"], "why": "attached to this message", "score": 0} for d in docs if d.get("kind") != "image"][:4]
        if not tables and not ups and prior:
            tables = [o["name"] for o in ((prior.get("subjects") or {}).get("in_this_database") or [])][:4] or list(((prior.get("constraints") or {}).get("tables_named") or []))
            if tables:
                a["subjects"]["inherited_from"] = "previous question"
        a["subjects"]["tables"] = tables[:8]
        a["subjects"]["uploads"] = ups
        if a["subjects"].get("terms") and (tables or ups):
            a["subjects"]["terms"] = []


def _shared(asks: List[Dict[str, Any]]) -> Dict[str, Any]:
    groups: List[Dict[str, Any]] = []
    for a in asks:
        if a.get("edit") and a["engine"] != "data":
            continue
        key = tuple(sorted(a["subjects"].get("tables") or [])) + tuple(sorted(str(u["doc_id"]) for u in a["subjects"].get("uploads") or []))
        g = next((g for g in groups if g["key"] == key), None)
        if g is None:
            g = {"key": key, "group": len(groups) + 1, "asks": [], "subjects": {"tables": a["subjects"].get("tables") or [], "uploads": a["subjects"].get("uploads") or [], "terms": a["subjects"].get("terms") or []}}
            groups.append(g)
        g["asks"].append(a["n"])
    for g in groups:
        g.pop("key", None)
    return {"data_groups": groups, "reused_data": sum(1 for g in groups if len(g["asks"]) > 1)}


def summarize(asks: List[Dict[str, Any]]) -> str:
    bits = []
    for a in asks:
        label = INTENT_LABEL.get(a["kind"], a["kind"]).replace("_", " ")
        subj = ", ".join(a["subjects"].get("tables") or []) or ", ".join(u["name"] for u in a["subjects"].get("uploads") or []) or (a["subjects"].get("placeholder") or "")
        if a.get("edit"):
            bits.append(f"{a['n']}. change to {a['edit']['resolved']['describe'].split(' (')[0]}")
        else:
            bits.append(f"{a['n']}. {label}" + (f" for {subj}" if subj else ""))
    return f"{len(asks)} ask{'s' if len(asks) != 1 else ''}: " + "; ".join(bits)
