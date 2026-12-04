"""
The vision / planning engine for documents.

Reads the request, the attachments (a sample document whose structure must be followed, images for the brand) and
the datasets of the conversation, and produces
  * a VISION: kind of document, audience, tone/depth, formats, the structure to follow (from the request, from a
    sample document, or the default outline of the kind), the brand asks (palette from an image, watermark, header /
    footer / heading pictures, logo), what the data offers, gaps
  * the QUESTIONS to settle before writing (multiple choice, recommended option marked, skipped when the request
    already settles them): purpose/kind, structure, depth & length, look & brand, output formats
  * a PLAN: a document spec for plan_document (title, kind, audience, formats, theme, sections with a brief each)
No model calls, no database calls: everything here is deterministic.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .. import datasets

KINDS: Dict[str, Dict[str, Any]] = {
    "report": {"label": "Analytical report: findings with numbers, charts and tables, method and caveats", "formats": ["pdf"],
               "sections": [("Executive summary", "The 3-5 findings that matter, each with its number and what it means"), ("Scope and data", "What was analysed, the window, the sources, how the numbers were produced"),
                            ("Key metrics", "Headline KPIs with comparisons"), ("Findings", "One sub-heading per finding: the number, the comparison, the meaning, the chart or table that shows it"),
                            ("Detail", "Breakdown tables by the dimensions that matter"), ("Method and caveats", "Definitions, filters, assumptions, data-quality notes"), ("Recommendations / next steps", "What to do, who, when")],
               "tone": "technical", "words": (r"\b(report|analysis report|write[- ]?up|study)\b",)},
    "brief": {"label": "Executive brief / one-pager: the decision, the few numbers behind it, the ask", "formats": ["pdf"],
              "sections": [("Summary", "Two or three sentences: the situation and the recommendation"), ("Key numbers", "3-5 KPIs with comparison"), ("What is happening", "The facts, with one chart"), ("Recommendation", "What to decide and why"), ("Risks and open points", "")],
              "tone": "executive", "words": (r"\b(brief(?:ing)?|one[- ]?pager|exec(?:utive)? summary|leadership summary|board (?:paper|note))\b",)},
    "memo": {"label": "Memo / note: short, to a named audience, with a clear ask", "formats": ["docx"],
             "sections": [("Purpose", "Why this memo exists, in one paragraph"), ("Background", ""), ("Findings", "Facts and numbers"), ("Recommendation", ""), ("Next steps", "Owners and dates")],
             "tone": "executive", "words": (r"\b(memo|memorandum|note to|cover note)\b",)},
    "runbook": {"label": "Runbook / operating procedure: steps, checks, what to do when it fails", "formats": ["md", "docx"],
                "sections": [("Overview", "What the process does, when it runs, who owns it"), ("Prerequisites", "Access, environments, parameters"), ("Procedure", "Numbered steps with the exact commands / queries"),
                             ("Validation", "How to confirm it worked (queries, expected counts)"), ("Troubleshooting", "Symptoms, causes, fixes"), ("Rollback", ""), ("Contacts and escalation", "")],
                "tone": "operational", "words": (r"\b(run ?book|sop|operating procedure|operations guide|how[- ]to guide|playbook)\b",)},
    "spec": {"label": "Technical / design specification: objects, mappings, rules, interfaces", "formats": ["docx", "md"],
             "sections": [("Purpose and scope", ""), ("Source and target objects", "Tables, grain, keys, volumes"), ("Mapping and transformation rules", "Column by column or rule by rule"),
                          ("Load / processing design", "Order, dependencies, incremental logic, parameters"), ("Data quality and validation", "Checks and expected results"), ("Assumptions and open questions", ""), ("Appendix", "SQL, lineage, references")],
             "tone": "technical", "words": (r"\b(spec(?:ification)?|design doc(?:ument)?|technical design|mapping document|solution design|low[- ]level design|hld|lld|tdd)\b",)},
    "data_dictionary": {"label": "Data dictionary / catalogue: every column with meaning, type, rules, sample values", "formats": ["xlsx", "docx"],
                        "sections": [("Overview", "What the objects are for and how they relate"), ("Tables", "One sub-heading per table: grain, keys, row counts"), ("Columns", "Name, type, meaning, nullability, sample values, rules"), ("Relationships", "Keys and joins"), ("Known issues", "")],
                        "tone": "technical", "words": (r"\b(data dictionary|data catalog(?:ue)?|column (?:reference|glossary)|schema documentation|field (?:list|definitions))\b",)},
    "release_notes": {"label": "Release notes / change summary: what changed, impact, how to verify", "formats": ["md", "docx"],
                      "sections": [("Summary", ""), ("Changes", "Grouped by object / feature; each with the why"), ("Impact", "Who and what is affected"), ("Verification", "Queries / checks to run"), ("Known issues", ""), ("Rollback", "")],
                      "tone": "technical", "words": (r"\b(release notes?|change (?:summary|log|notes?)|what changed|deployment notes?)\b",)},
    "test_plan": {"label": "Test / QA plan: cases, expected results, evidence", "formats": ["xlsx", "docx"],
                  "sections": [("Scope", ""), ("Approach", "Levels, environments, data"), ("Test cases", "Id, condition, steps, expected result, query"), ("Control totals", "Before / after checks"), ("Sign-off", "")],
                  "tone": "technical", "words": (r"\b(test plan|qa plan|test cases?|validation plan|acceptance (?:criteria|tests?)|uat plan)\b",)},
    "readme": {"label": "README / guide: what it is, how to use it, examples", "formats": ["md"],
               "sections": [("What this is", ""), ("Getting started", ""), ("Usage", "Examples"), ("Reference", ""), ("FAQ", "")],
               "tone": "technical", "words": (r"\b(readme|user guide|getting started|usage guide|documentation for)\b",)},
    "proposal": {"label": "Proposal / business case: problem, options, recommendation, cost and benefit", "formats": ["docx", "pdf"],
                 "sections": [("Summary", ""), ("Problem", "With the numbers that show it"), ("Options", "Each with pros, cons, effort"), ("Recommendation", ""), ("Plan and timeline", ""), ("Risks", "")],
                 "tone": "executive", "words": (r"\b(proposal|business case|options? paper|recommendation paper)\b",)},
    "postmortem": {"label": "Incident post-mortem: timeline, impact, root cause, actions", "formats": ["docx", "md"],
                   "sections": [("Summary", ""), ("Impact", "What, who, how much, for how long"), ("Timeline", "Timestamps and events"), ("Root cause", ""), ("What went well / badly", ""), ("Actions", "Owner, due date")],
                   "tone": "operational", "words": (r"\b(post[- ]?mortem|incident (?:report|review)|rca|root cause analysis|retrospective)\b",)},
    "minutes": {"label": "Meeting minutes / decision log", "formats": ["docx", "md"],
                "sections": [("Attendees", ""), ("Decisions", ""), ("Discussion", ""), ("Actions", "Owner, due date")],
                "tone": "operational", "words": (r"\b(minutes|meeting notes|decision log)\b",)},
    "faq": {"label": "FAQ / Q&A", "formats": ["md", "docx"], "sections": [("Overview", ""), ("Questions and answers", "One sub-heading per question")],
            "tone": "operational", "words": (r"\b(faq|q&a|questions and answers)\b",)},
}
FORMAT_WORDS = {"pdf": r"\bpdf\b", "docx": r"\b(word|docx|\.doc|word doc(?:ument)?)\b", "md": r"\b(markdown|\.md|md file|readme)\b", "html": r"\b(html|web page|webpage|interactive (?:report|document|page))\b", "xlsx": r"\b(excel|xlsx|spreadsheet|workbook)\b"}
LOOKS = {"spectrum": "Spectrum corporate look (blue accents, white pages, cover and contents)", "brand": "Brand from the uploaded image(s): colours taken from them, logo / pictures in the page furniture",
         "minimal": "Minimal: no cover, no contents, plain headings", "formal": "Formal: numbered headings, serif body, letter-size, cover page", "dark": "Dark accents (navy headings, strong rules)"}
DEPTHS = {"short": "Short: one or two pages, the essentials only", "standard": "Standard: 4-10 pages, every section written out with a chart or table where it helps",
          "long": "Comprehensive: everything that was found, detailed tables, appendix with the queries"}


# --------------------------------------------------------------------------- #
# Vision
# --------------------------------------------------------------------------- #

def document_signal(low: str) -> Dict[str, Any]:
    """Which kind of document the wording asks for (explicit when a kind word is present)."""
    for k, meta in KINDS.items():
        for pat in meta["words"]:
            m = re.search(pat, low)
            if m:
                return {"explicit": True, "kind": k, "evidence": m.group(0)}
    if re.search(r"\b(document|doc|write[- ]?up|paper|deliverable|hand ?out)\b", low) and re.search(r"\b(write|draft|prepare|produce|create|make|build|put together|generate)\b", low):
        return {"explicit": True, "kind": "report", "evidence": "document wording"}
    return {"explicit": False, "kind": "", "evidence": ""}


def _formats_from(low: str) -> List[str]:
    out = []
    for f, pat in FORMAT_WORDS.items():
        if re.search(pat, low):
            out.append(f)
    return out


def _audience(low: str) -> str:
    m = re.search(r"\b(?:for|to) (?:my |the |our |a )?(manager|boss|director|vp|leadership|leaders|stakeholders?|team|exec(?:utive)?s?|cio|cfo|the business|business users?|ops team|operations|analysts?|developers?|engineers?|auditors?|client|customer|vendor|steerco|board|new joiners?|support team)\b", low)
    return m.group(1) if m else ""


def _tone(low: str, kind: str) -> str:
    if re.search(r"\b(exec|executive|leadership|board|cfo|cio|non[- ]technical|plain english|business language)\b", low):
        return "executive"
    if re.search(r"\b(technical|developer|engineer|sql|dba|detailed design)\b", low):
        return "technical"
    return KINDS.get(kind, KINDS["report"])["tone"]


def _depth(low: str) -> str:
    if re.search(r"\b(one[- ]?pager|short|brief|quick|summary only|a page|two pages|concise|tight)\b", low):
        return "short"
    if re.search(r"\b(comprehensive|detailed|thorough|exhaustive|in[- ]depth|full|complete|everything|long[- ]form|deep)\b", low):
        return "long"
    return ""


def _look(low: str) -> str:
    if re.search(r"\b(colou?rs? (?:of|from|in) (?:this|the|that|attached|uploaded)|palette (?:of|from|in)|match (?:the|our) brand|brand colou?rs?|our colou?rs?|(?:this|the) logo)\b", low):
        return "brand"
    if re.search(r"\b(minimal|plain|simple|no cover|no frills|clean)\b", low):
        return "minimal"
    if re.search(r"\b(formal|numbered (?:headings|sections)|official|letter[- ]size|serif)\b", low):
        return "formal"
    if re.search(r"\bdark\b", low):
        return "dark"
    if re.search(r"\b(spectrum|corporate|cox|charter)\b", low):
        return "spectrum"
    return ""


def _brand_asks(low: str, images: List[Dict[str, Any]]) -> Dict[str, Any]:
    """What the wording asks to do with the uploaded images."""
    asks: Dict[str, Any] = {}
    if not images:
        return asks
    srcs = [f"doc:{d['doc_id']}" for d in images]
    first = srcs[0]
    if re.search(r"\b(colou?rs?|palette|tones?|shades?)\b.*\b(image|logo|picture|png|jpg|jpeg|attached|uploaded|this|it)\b|\b(image|logo|picture)\b.*\b(colou?rs?|palette)\b", low):
        asks["palette_from"] = srcs[:3]
    if re.search(r"\bwater ?mark", low):
        asks["watermark"] = {"source": first}
    m = re.search(r"\b(header|heading|top of (?:each|every) page)\b", low)
    if m and re.search(r"\b(logo|image|picture|it)\b", low):
        if m.group(1) == "heading":
            asks["heading_image"] = {"source": first}
        else:
            asks["header_image"] = {"source": first, "position": "left" if re.search(r"\b(top[- ]left|left)\b", low) else "center" if re.search(r"\bcent(?:er|re)\b", low) else "right"}
    if re.search(r"\b(footer|bottom of (?:each|every) page)\b", low) and re.search(r"\b(logo|image|picture|it)\b", low):
        asks["footer_image"] = {"source": first, "position": "right" if re.search(r"\b(bottom[- ]right|right)\b", low) else "center" if re.search(r"\bcent(?:er|re)\b", low) else "left"}
    if re.search(r"\b(cover|title page|front page)\b", low) and re.search(r"\b(logo|image|picture|photo|it)\b", low):
        asks["cover_image"] = {"source": first, "position": "full" if re.search(r"\b(full[- ]?(?:page|bleed)|background)\b", low) else "top"}
    if re.search(r"\blogo\b", low) and not asks:
        asks["logo"] = {"source": first, "position": "both"}
    return asks


def _explicit_sections(request: str) -> List[str]:
    """'with sections for A, B and C' / 'sections: A; B; C' / a numbered list in the request."""
    m = re.search(r"\bsections?\s*(?::|for|covering|on|-)\s*(.+?)(?:\.\s|$)", request, re.I | re.S)
    if m:
        raw = re.split(r"\s*(?:,|;|\band\b|\n|\d+[.)]\s)\s*", m.group(1))
        out = [x.strip(" .-\"'") for x in raw if 2 < len(x.strip(" .-\"'")) < 80]
        if len(out) >= 2:
            return out[:20]
    lines = [ln.strip() for ln in request.split("\n")]
    numbered = [re.sub(r"^\s*(?:\d+[.)]|[-*•])\s*", "", ln) for ln in lines if re.match(r"^\s*(?:\d+[.)]|[-*•])\s+\S", ln)]
    if len(numbered) >= 3 and all(len(x) < 90 for x in numbered):
        return numbered[:20]
    return []


def structure_from(user_id: int, conversation_id: int, doc_id: int) -> Dict[str, Any]:
    """Headings (title, level, a short brief from the text under them) of an uploaded sample / template document:
    markdown and text by '#' / numbering / underlines, Word and PDF through the document model parts."""
    from .. import documents
    row = documents.get_doc(int(doc_id), user_id)
    if not row:
        return {"error": f"No document with id {doc_id} in this conversation"}
    name = str(row["file_name"]).lower()
    secs: List[Dict[str, Any]] = []
    numbering = False
    if name.endswith((".md", ".markdown", ".txt", ".rst")):
        txt = documents.read_text(int(doc_id), user_id, 0, 60000)
        if "error" in txt:
            return txt
        secs, numbering = _headings_from_text(txt["text"])
    else:
        o = documents.outline(int(doc_id), user_id)
        if "error" in o:
            return o
        for p in o.get("parts") or []:
            title = str(p.get("title") or "").strip()
            if not title or p.get("kind") == "image":
                continue
            lvl = 1
            m = re.match(r"^(\d+(?:\.\d+)*)[.)]?\s+", title)
            if m:
                numbering = True
                lvl = min(3, m.group(1).count(".") + 1)
            secs.append({"title": re.sub(r"^(\d+(?:\.\d+)*)[.)]?\s+", "", title)[:120], "level": lvl, "brief": str(p.get("preview") or "")[:160], "kind": p.get("kind")})
        if not secs and row.get("extract_status") == "READY":
            txt = documents.read_text(int(doc_id), user_id, 0, 60000)
            if "text" in txt:
                secs, numbering = _headings_from_text(txt["text"])
    # top-level sections, with their sub-headings as the brief
    top: List[Dict[str, Any]] = []
    for s in secs:
        if s["level"] <= 1 or not top:
            top.append({"title": s["title"], "brief": s.get("brief", ""), "subsections": []})
        else:
            top[-1]["subsections"].append(s["title"])
    for t in top:
        if t["subsections"]:
            t["brief"] = ("Sub-headings: " + "; ".join(t["subsections"][:8]) + (". " if t["brief"] else "") + t["brief"])[:600]
    return {"doc_id": int(doc_id), "file_name": row["file_name"], "sections": top[:40], "headings": secs[:120], "numbered": numbering,
            "note": "Apply with plan_document(structure=<these sections>) or update_document([{\"op\": \"apply_structure\", \"sections\": [...], \"source\": \"doc:%d\"}])." % int(doc_id)}


def _headings_from_text(text: str):
    secs: List[Dict[str, Any]] = []
    numbering = False
    lines = text.split("\n")
    for i, ln in enumerate(lines):
        s = ln.rstrip()
        m = re.match(r"^(#{1,4})\s+(.+?)\s*#*$", s)
        if m:
            secs.append({"title": m.group(2).strip()[:120], "level": len(m.group(1)), "brief": _next_text(lines, i)})
            continue
        m = re.match(r"^(\d+(?:\.\d+)*)[.)]?\s+([A-Z][^\n]{2,80})$", s)
        if m and (i + 1 >= len(lines) or not lines[i + 1].strip() or len(s) < 60):
            numbering = True
            secs.append({"title": m.group(2).strip()[:120], "level": min(3, m.group(1).count(".") + 1), "brief": _next_text(lines, i)})
            continue
        if i + 1 < len(lines) and re.match(r"^(=+|-+)\s*$", lines[i + 1]) and 2 < len(s) < 90:
            secs.append({"title": s.strip()[:120], "level": 1 if lines[i + 1].startswith("=") else 2, "brief": _next_text(lines, i + 1)})
    for s in secs:
        s["title"] = re.sub(r"^(\d+(?:\.\d+)*)[.)]?\s+", "", s["title"])
    return secs, numbering


def _next_text(lines: List[str], i: int) -> str:
    for ln in lines[i + 1:i + 6]:
        t = ln.strip()
        if t and not t.startswith("#") and not re.match(r"^(=+|-+)$", t):
            return t[:160]
    return ""


def _images(user_id: int, conversation_id: int) -> List[Dict[str, Any]]:
    from .. import documents
    out = []
    try:
        for d in documents.list_for_conversation(conversation_id, user_id):
            if str(d.get("mime_type") or "").startswith("image/") or str(d.get("file_name") or "").lower().endswith((".png", ".jpg", ".jpeg", ".svg", ".webp", ".gif")):
                out.append({"doc_id": d["doc_id"], "file_name": d["file_name"]})
    except Exception:  # noqa: BLE001
        return []
    return out


def _text_docs(user_id: int, conversation_id: int) -> List[Dict[str, Any]]:
    from .. import documents
    out = []
    try:
        for d in documents.list_for_conversation(conversation_id, user_id):
            n = str(d.get("file_name") or "").lower()
            if n.endswith((".md", ".markdown", ".txt", ".docx", ".doc", ".pdf", ".rst", ".html")):
                out.append({"doc_id": d["doc_id"], "file_name": d["file_name"]})
    except Exception:  # noqa: BLE001
        return []
    return out


def analyze(request: str, user_id: int, conversation_id: int, understanding: Optional[Dict[str, Any]] = None, sample_doc: Any = None) -> Dict[str, Any]:
    low = (request or "").lower()
    sig = document_signal(low)
    kind = sig["kind"] or ("report" if (understanding or {}).get("primary") in ("report", "analysis", "profile") else "report")
    formats = _formats_from(low)
    images = _images(user_id, conversation_id)
    text_docs = _text_docs(user_id, conversation_id)
    structure: Dict[str, Any] = {"source": "kind_default", "sections": [{"title": t, "brief": b} for t, b in KINDS[kind]["sections"]]}
    explicit = _explicit_sections(request or "")
    if explicit:
        structure = {"source": "request", "sections": [{"title": t, "brief": ""} for t in explicit]}
    sample_id = None
    if sample_doc not in (None, "", 0):
        sample_id = int(str(sample_doc).replace("doc:", ""))
    elif text_docs and re.search(r"\b(like|follow|same|match|mirror|based on|according to|using) (?:the |this |that |our )?(?:attached |uploaded |sample |existing )?(?:structure|template|format|layout|outline|document|doc|example|sample)\b|\b(?:structure|template|outline|format) (?:of|from|in) (?:the |this |that )?(?:attached|uploaded|sample|document|file)\b", low):
        sample_id = text_docs[-1]["doc_id"]
    if sample_id:
        st = structure_from(user_id, conversation_id, sample_id)
        if st.get("sections"):
            structure = {"source": f"doc:{sample_id}", "file_name": st.get("file_name"), "sections": [{"title": s["title"], "brief": s.get("brief", "")} for s in st["sections"]], "numbered": st.get("numbered")}
        else:
            structure["sample_issue"] = st.get("error") or f"no headings found in {st.get('file_name')}"
    metas = datasets.list_all(user_id, conversation_id)
    ds = [{"name": m["name"], "rows": m.get("row_count"), "purpose": m.get("purpose", ""), "columns": (m.get("columns") or [])[:12]} for m in metas]
    gaps = []
    if kind in ("report", "brief", "proposal") and not ds:
        gaps.append("No datasets yet: extract the data the document reports on before writing (tables and charts come from datasets).")
    if _look(low) == "brand" and not images:
        gaps.append("The request refers to brand colours / a logo but no image is attached: ask for it or use the default look.")
    vision = {"request": (request or "")[:600], "kind": kind, "kind_explicit": bool(sig["explicit"]), "kind_evidence": sig["evidence"], "formats": formats or KINDS[kind]["formats"],
              "formats_explicit": bool(formats), "audience": _audience(low) or (understanding or {}).get("audience") or "", "tone": _tone(low, kind), "depth": _depth(low),
              "look": _look(low), "brand": _brand_asks(low, images), "images": images, "sample_docs": text_docs, "structure": structure, "datasets": ds,
              "title_hint": _title_hint(request or "", kind), "gaps": gaps}
    return vision


def _title_hint(req: str, kind: str) -> str:
    m = re.search(r"(?:report|document|memo|brief|runbook|spec(?:ification)?|dictionary|notes|plan|readme|proposal|post[- ]?mortem) (?:on|about|for|of|covering) (.{4,70}?)(?:[.,;]| for | to |$)", req, re.I)
    if m:
        t = m.group(1).strip()
        return (t[0].upper() + t[1:])[:90]
    return ""


# --------------------------------------------------------------------------- #
# Questions
# --------------------------------------------------------------------------- #

def questions(vision: Dict[str, Any], max_questions: int = 5) -> Dict[str, Any]:
    qs: List[Dict[str, Any]] = []
    skipped: List[str] = []
    kind = vision.get("kind") or "report"
    if not vision.get("kind_explicit"):
        keys = ["report", "brief", "memo", "spec", "runbook", "data_dictionary"]
        qs.append({"id": "kind", "question": "What kind of document is this? (it sets the structure, the tone and the default format)", "why": "A report, a one-page brief, a memo and a specification are written and laid out differently.",
                   "options": [{"text": KINDS[k]["label"], "recommended": k == kind} for k in keys[:5]]})
    else:
        skipped.append(f"kind: {kind} ({vision.get('kind_evidence')})")
    st = vision.get("structure") or {}
    src = st.get("source", "kind_default")
    opts = []
    if src.startswith("doc:"):
        opts.append({"text": f"Follow the attached {st.get('file_name') or 'document'} ({len(st.get('sections') or [])} sections, same order and headings)", "recommended": True})
        opts.append({"text": "Use the standard outline for a " + kind.replace("_", " ") + ": " + ", ".join(t for t, _ in KINDS[kind]["sections"][:5]) + "…"})
    elif src == "request":
        skipped.append("structure: the sections named in the request")
    else:
        opts.append({"text": "Standard outline: " + ", ".join(t for t, _ in KINDS[kind]["sections"][:6]), "recommended": True})
        if vision.get("sample_docs"):
            opts.append({"text": f"Follow the structure of the attached {vision['sample_docs'][-1]['file_name']}"})
        opts.append({"text": "Fewer sections: summary, findings, next steps"})
    if opts:
        opts.append({"text": "A different outline (I will list the sections in my reply)"})
        qs.append({"id": "structure", "question": "Which structure should the document follow?", "why": "Sections are planned before writing so nothing is missed and the order is right.", "options": opts})
    if not vision.get("depth"):
        rec = "short" if kind in ("brief", "memo", "minutes") else "standard"
        qs.append({"id": "depth", "question": "How long and how deep?", "why": "It decides how much detail goes into each section and whether an appendix is added.",
                   "options": [{"text": DEPTHS[k], "recommended": k == rec} for k in ("short", "standard", "long")]})
    else:
        skipped.append(f"depth: {vision['depth']} (from the wording)")
    look = vision.get("look")
    if not look or (look == "brand" and not vision.get("brand")):
        keys = ["spectrum"] + (["brand"] if vision.get("images") else []) + ["minimal", "formal"]
        rec = "brand" if (look == "brand" and vision.get("images")) else ("formal" if kind in ("spec", "proposal") else "spectrum")
        qs.append({"id": "look", "question": "Look and brand?", "why": "Colours, cover, contents, page furniture; uploaded images can supply the palette, a logo, a watermark or header/footer pictures.",
                   "options": [{"text": LOOKS[k], "recommended": k == rec} for k in keys]})
    else:
        skipped.append(f"look: {look} (from the wording)")
    if not vision.get("formats_explicit"):
        fm = vision.get("formats") or ["pdf"]
        names = {"pdf": "PDF (fixed layout, cover, page numbers)", "docx": "Word (editable; same layout)", "md": "Markdown (for wikis / Confluence / git)", "html": "HTML (one interactive file: live charts, sortable tables)", "xlsx": "Excel (tables as sheets, native charts)"}
        order = [f for f in fm] + [f for f in ("pdf", "docx", "md", "html", "xlsx") if f not in fm]
        qs.append({"id": "formats", "question": "Which output formats?", "why": "Each format has its strengths; several can be built from the same content.", "multi": True,
                   "options": [{"text": names[f], "recommended": f in fm} for f in order[:5]]})
    else:
        skipped.append("formats: " + ", ".join(vision.get("formats") or []) + " (from the wording)")
    return {"questions": qs[:max_questions], "skipped": skipped, "gaps": vision.get("gaps") or []}


# --------------------------------------------------------------------------- #
# Answers -> plan
# --------------------------------------------------------------------------- #

def _pick(answers: Dict[str, Any], qid: str) -> List[str]:
    v = answers.get(qid)
    if v is None:
        return []
    if isinstance(v, dict):
        v = v.get("choice") or v.get("choices") or v.get("text") or v.get("other") or []
    if isinstance(v, str):
        return [v]
    return [str(x) for x in v]


def plan_from(vision: Dict[str, Any], answers: Optional[Dict[str, Any]] = None, title: str = "", overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    a = answers or {}
    kind = vision.get("kind") or "report"
    for k, meta in KINDS.items():
        if any(meta["label"].split(":")[0].lower() in x.lower() for x in _pick(a, "kind")):
            kind = k
    structure = dict(vision.get("structure") or {})
    for x in _pick(a, "structure"):
        xl = x.lower()
        if xl.startswith("standard outline") or xl.startswith("use the standard"):
            structure = {"source": "kind_default", "sections": [{"title": t, "brief": b} for t, b in KINDS[kind]["sections"]]}
        elif xl.startswith("fewer sections"):
            structure = {"source": "answer", "sections": [{"title": "Summary", "brief": "The findings that matter, with numbers"}, {"title": "Findings", "brief": "One sub-heading per finding"}, {"title": "Next steps", "brief": ""}]}
        elif xl.startswith("a different outline") or xl.startswith("other"):
            structure["pending"] = "the user will list the sections"
        elif "follow the structure" in xl or "follow the attached" in xl:
            pass                                                   # already the sample structure when one was detected
    if structure.get("source") == "kind_default" and kind != vision.get("kind"):
        structure = {"source": "kind_default", "sections": [{"title": t, "brief": b} for t, b in KINDS[kind]["sections"]]}
    depth = vision.get("depth") or ("short" if kind in ("brief", "memo", "minutes") else "standard")
    for x in _pick(a, "depth"):
        for k, lab in DEPTHS.items():
            if lab.split(":")[0].lower() in x.lower():
                depth = k
    if depth == "short":
        structure["sections"] = structure["sections"][:5]
    look = vision.get("look") or ""
    for x in _pick(a, "look"):
        for k, lab in LOOKS.items():
            if lab.split(":")[0].split(" (")[0].lower() in x.lower():
                look = k
    look = look or ("formal" if kind in ("spec", "proposal") else "spectrum")
    formats = list(vision.get("formats") or []) if vision.get("formats_explicit") or kind == vision.get("kind") else list(KINDS[kind]["formats"])
    picked = []
    for x in _pick(a, "formats"):
        for f in ("pdf", "docx", "md", "html", "xlsx"):
            if x.lower().startswith(f) or x.lower().startswith({"docx": "word", "md": "markdown", "xlsx": "excel"}.get(f, f)):
                picked.append(f)
    if picked:
        formats = picked
    theme: Dict[str, Any] = {}
    if look == "minimal":
        theme = {"preset": "minimal"}
    elif look == "formal":
        theme = {"number_headings": True, "paper": "letter", "font": {"family": "Liberation Serif"}, "cover": True, "toc": True}
    elif look == "dark":
        theme = {"preset": "dark"}
    if look == "brand" or vision.get("brand"):
        brand = dict(vision.get("brand") or {})
        if not brand and vision.get("images"):
            brand = {"palette_from": [f"doc:{vision['images'][0]['doc_id']}"], "logo": {"source": f"doc:{vision['images'][0]['doc_id']}", "position": "both"}}
        theme.update(brand)
    if structure.get("numbered"):
        theme["number_headings"] = True
    if depth == "long":
        theme.setdefault("toc", True)
    sections = [{"title": s["title"], "brief": (s.get("brief") or "")} for s in (structure.get("sections") or [])][:40]
    if depth == "long" and kind == "report" and not any("appendix" in s["title"].lower() for s in sections):
        sections.append({"title": "Appendix", "brief": "Detailed tables; the queries are added automatically"})
    plan = {"title": title or vision.get("title_hint") or _default_title(kind, vision), "subtitle": "", "kind": kind, "audience": vision.get("audience") or "", "purpose": (vision.get("request") or "")[:300],
            "tone": vision.get("tone") or KINDS[kind]["tone"], "depth": depth, "formats": formats or KINDS[kind]["formats"], "theme": theme,
            "structure": {"source": structure.get("source", "kind_default"), **({"file_name": structure["file_name"]} if structure.get("file_name") else {}), **({"pending": structure["pending"]} if structure.get("pending") else {})},
            "sections": sections}
    for k, v in (overrides or {}).items():
        if isinstance(v, dict) and isinstance(plan.get(k), dict):
            plan[k].update(v)
        else:
            plan[k] = v
    return plan


def _default_title(kind: str, vision: Dict[str, Any]) -> str:
    ds = vision.get("datasets") or []
    base = ds[0]["name"].replace("_", " ").title() if ds else "Data analysis"
    return {"report": f"{base} report", "brief": f"{base}: executive brief", "memo": f"Memo: {base}", "runbook": f"{base} runbook", "spec": f"{base} specification",
            "data_dictionary": f"{base} data dictionary", "release_notes": "Release notes", "test_plan": f"{base} test plan", "readme": "README", "proposal": f"{base} proposal",
            "postmortem": "Incident post-mortem", "minutes": "Meeting minutes", "faq": "FAQ"}.get(kind, f"{base} document")


# --------------------------------------------------------------------------- #
# Feedback interpreter (v6.0): the user's words -> update_document ops
# --------------------------------------------------------------------------- #

_ORD = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5, "sixth": 6, "6th": 6, "last": -1, "final": -1}
_COLORS = {"blue": "#0076BC", "navy": "#032A50", "green": "#2E8B57", "orange": "#E67E22", "red": "#C0392B", "teal": "#008080", "purple": "#6A3D9A", "violet": "#6A3D9A", "grey": "#5B6B82", "gray": "#5B6B82",
           "black": "#111111", "gold": "#C9A227", "yellow": "#D4A017", "pink": "#C2185B", "magenta": "#C2185B"}
_FMT_WORDS = [("pdf", r"\bpdf\b"), ("docx", r"\b(?:word|docx|word doc(?:ument)?)\b"), ("md", r"\b(?:markdown|\.md|md file)\b"), ("html", r"\b(?:html|web page|webpage)\b"), ("xlsx", r"\b(?:excel|xlsx|spreadsheet|workbook)\b")]


def _fb_clauses(text: str) -> List[str]:
    parts = re.split(r"(?<=[.;!?])\s+|\n+|,\s+(?=(?:and\s+)?(?:also\s+)?(?:rename|move|add|insert|remove|drop|delete|rewrite|shorten|expand|make|put|change|call|title|retitle|use|number|switch|turn|revert|undo|go back|set|include|keep|swap)\b)|\s+and\s+(?=(?:also\s+)?(?:rename|move|add|insert|remove|drop|delete|rewrite|shorten|expand|make|put|change|call|retitle|use|number|switch|turn|revert|undo|set|include|keep|swap|as|in|also)\b)", text.strip())
    return [re.sub(r"^(?:and|also|then|please|pls|now|next)\s+", "", p.strip(" ,;."), flags=re.I) for p in parts if p and p.strip(" ,;.")]


def _section_ref(clause: str, rep: Dict[str, Any], skip: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The section a clause talks about: by id (s2), ordinal ('the second section'), 'the <title> section', or a title word."""
    low = clause.lower()
    secs = rep.get("sections") or []
    m = re.search(r"\b(s\d{1,2})\b", low)
    if m and any(s["id"] == m.group(1) for s in secs):
        return next(s for s in secs if s["id"] == m.group(1))
    m = re.search(r"\b(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|sixth|6th|last|final) (?:section|chapter|part)\b", low)
    if m:
        i = _ORD[m.group(1)]
        return secs[i - 1] if 0 < i <= len(secs) else (secs[-1] if i == -1 and secs else None)
    m = re.search(r"\b(?:the|that|this) [\"“']?([a-z0-9][\w &/-]{1,50}?)[\"”']? (?:section|chapter|part)\b", low)
    cands = [m.group(1)] if m else []
    cands += [q for q in re.findall(r"[\"“']([^\"”']{2,60})[\"”']", clause) if q.lower() != (skip or "").lower()]
    best, best_score = None, 0
    for s in secs:
        st = re.sub(r"[^a-z0-9 ]+", " ", s["title"].lower()).split()
        for c in cands:
            ct = re.sub(r"[^a-z0-9 ]+", " ", c.lower()).split()
            sc = len(set(st) & set(ct))
            if sc > best_score or (sc == best_score and sc and c == cands[0]):
                best, best_score = s, sc
        if not cands:
            words = [w for w in st if len(w) > 3 and w not in ("section", "summary", "overview")]
            sc = sum(1 for w in words if re.search(r"\b" + re.escape(w) + r"\b", low))
            if sc > best_score:
                best, best_score = s, sc
    return best if best_score else None


def interpret_feedback(text: str, rep: Dict[str, Any], images: Optional[List[str]] = None) -> Dict[str, Any]:
    """The user's words about a planned document -> {ops, understood, unclear, needs_writing}. Ops are applied by
    docs.spec.apply_ops; `needs_writing` lists sections whose text must be rewritten with write_section afterwards."""
    ops: List[Dict[str, Any]] = []
    understood: List[str] = []
    unclear: List[str] = []
    needs_writing: List[Dict[str, str]] = []
    images = images or []
    low_all = text.lower()
    for clause in _fb_clauses(text):
        low = clause.lower()
        before = len(ops) + len(needs_writing)
        # versions
        m = re.search(r"\b(?:revert|go back|roll back|return) (?:it |this )?to (?:version |v)(\d+)\b", low)
        if m:
            ops.append({"op": "revert", "version": int(m.group(1))}); understood.append(f"revert to v{m.group(1)}"); continue
        if re.search(r"\b(undo|revert|go back|roll back)\b", low) and not re.search(r"\bversion\b", low):
            v = int(rep.get("version") or 1) - 1
            if v >= 1:
                ops.append({"op": "revert", "version": v}); understood.append(f"undo -> v{v}")
            else:
                unclear.append(clause + " (no earlier version)")
            continue
        # title / subtitle / kind / audience
        m = re.search(r"\b(?:(?:re)?title|rename|call) (?:the |this |it |the document |the report )?(?:document|report|it|this)?\s*(?:to|as)?\s*[\"“']([^\"”']{2,120})[\"”']", low) if not re.search(r"\bsection|chapter\b", low) else None
        if m or re.search(r"\b(?:document|report) title (?:to|=|:|should be)\b", low):
            t = m.group(1) if m else (re.search(r"[\"“']([^\"”']{2,120})[\"”']", clause) or [None, None])[1]
            if t:
                ops.append({"op": "set", "title": _case_from(clause, t)}); understood.append(f"title -> {t}"); continue
        m = re.search(r"\bsubtitle (?:to|=|:|should be|of)?\s*[\"“']([^\"”']{2,160})[\"”']", low)
        if m:
            ops.append({"op": "set", "subtitle": _case_from(clause, m.group(1))}); understood.append("subtitle"); continue
        m = re.search(r"\b(?:make it|turn it into|as|convert (?:it )?to|should be) (?:a |an )?(memo|brief|runbook|spec|data dictionary|release notes|test plan|readme|proposal|post-?mortem|minutes|faq|report)\b", low)
        if m:
            ops.append({"op": "set", "kind": m.group(1).replace(" ", "_").replace("-", "")}); understood.append(f"kind -> {m.group(1)}"); continue
        m = re.search(r"\b(?:for|audience|aimed at|written for) (?:the )?(business|executives?|leadership|developers?|auditors?|engineers?|managers?|analysts?|stakeholders?|the team|technical readers?)\b", low)
        if m and re.search(r"\b(audience|rewrite|tone|write it|pitch)\b", low):
            ops.append({"op": "set", "audience": m.group(1)}); understood.append(f"audience -> {m.group(1)}")
            for s in rep.get("sections") or []:
                needs_writing.append({"section": s["id"], "why": f"re-pitch for {m.group(1)}"})
            continue
        # outputs
        fm = [f for f, pat in _FMT_WORDS if re.search(pat, low)]
        if fm and re.search(r"\b(also|too|as well|and|in|as|format|output|export|build|produce|give me|instead|only|just|drop|remove|no more|not)\b", low) and not re.search(r"\b(section|chapter|logo|image|picture|table|chart)\b", low):
            cur = list(rep.get("formats") or ["pdf"])
            new = list(cur)
            for piece in re.split(r",\s*|\s+and\s+|;\s*", low):
                pf = [f for f, pat in _FMT_WORDS if re.search(pat, piece)]
                if not pf:
                    continue
                if re.search(r"\b(drop|remove|no more|not|without|skip)\b", piece):
                    new = [f for f in new if f not in pf]
                elif re.search(r"\b(instead|only|just|replace)\b", piece):
                    new = pf
                else:
                    new += [f for f in pf if f not in new]
            if new and new != cur:
                ops.append({"op": "set_outputs", "formats": new}); understood.append("formats -> " + ", ".join(new)); continue
        # structure: add / remove / rename / move sections
        m = re.search(r"\b(?:add|insert|include|put in|create) (?:a |an |one |another )?(?:new |short |brief |small )?(?:section|chapter|part|appendix|page)(?: (?:on|about|for|covering|called|titled|named))?\s*[\"“']?([^\"”',.;]{2,80}?)[\"”']?(?:\s+(?:after|before|at|as)\b.*)?$", low)
        if m and not re.search(r"\b(?:to|into|in) the [\"“']?[\w &-]+[\"”']? (?:section|chapter)\b", low):
            title = _case_from(clause, m.group(1).strip())
            op: Dict[str, Any] = {"op": "add_section", "title": title[:120], "brief": f"Added on request: {clause[:200]}"}
            pos = re.search(r"\b(after|before) (?:the )?[\"“']?([\w &/-]{2,50}?)[\"”']?(?: section| chapter)?\s*$", low)
            if pos:
                ref = _section_ref(pos.group(2) + " section", rep)
                if ref:
                    op[pos.group(1)] = ref["id"]
            elif re.search(r"\b(at the (?:start|beginning|top)|as the first|first)\b", low):
                op["position"] = 1
            elif re.search(r"\b(?:after|below) the (?:executive )?summary\b", low):
                ref = _section_ref("summary section", rep)
                if ref:
                    op["after"] = ref["id"]
            ops.append(op); understood.append(f"add section '{title}'"); needs_writing.append({"section": "new:" + title, "why": "new section to write"}); continue
        if re.search(r"\b(remove|drop|delete|take out|cut|get rid of)\b", low) and re.search(r"\b(section|chapter|part|appendix)\b", low):
            ref = _section_ref(clause, rep)
            if ref:
                ops.append({"op": "remove_section", "section": ref["id"]}); understood.append(f"remove '{ref['title']}'"); continue
            unclear.append(clause + " (which section?)"); continue
        m = re.search(r"\b(?:rename|retitle|call|relabel)\b.*?\b(?:to|as|->|:)\s*[\"“']([^\"”']{2,120})[\"”']", low) or re.search(r"\b(?:rename|retitle|call|relabel)\b.*?\b(?:to|as)\s+([a-z][\w &/-]{2,60})$", low)
        if m and re.search(r"\b(section|chapter|part|heading|appendix|s\d)\b", low):
            ref = _section_ref(clause, rep, skip=m.group(1))
            if ref:
                ops.append({"op": "rename_section", "section": ref["id"], "title": _case_from(clause, m.group(1))}); understood.append(f"rename '{ref['title']}' -> '{m.group(1)}'"); continue
            unclear.append(clause + " (which section?)"); continue
        if re.search(r"\b(move|put|place|shift|bring|swap)\b", low) and re.search(r"\b(section|chapter|part|appendix|summary|findings|method|conclusion|s\d)\b", low):
            ref = _section_ref(re.split(r"\b(?:after|before|to the|to position|up|down|first|last)\b", low)[0], rep)
            if ref:
                op = {"op": "move_section", "section": ref["id"]}
                pos = re.search(r"\b(after|before) (?:the )?[\"“']?([\w &/-]{2,50}?)[\"”']?(?: section| chapter)?\s*$", low)
                if pos:
                    tgt = _section_ref(pos.group(2) + " section", rep)
                    if tgt:
                        op[pos.group(1)] = tgt["id"]
                elif re.search(r"\b(to the (?:top|start|beginning|front)|first)\b", low):
                    op["to"] = 1
                elif re.search(r"\b(to the (?:end|bottom|back)|last)\b", low):
                    op["to"] = "end"
                elif re.search(r"\bup\b", low):
                    op["to"] = max(1, [s["id"] for s in rep["sections"]].index(ref["id"]))
                elif re.search(r"\bdown\b", low):
                    op["to"] = min(len(rep["sections"]), [s["id"] for s in rep["sections"]].index(ref["id"]) + 2)
                if len(op) > 2:
                    ops.append(op); understood.append(f"move '{ref['title']}'"); continue
            unclear.append(clause + " (move where?)"); continue
        # rewriting: shorter / longer / plainer / more detail -> brief + write_section
        if re.search(r"\b(rewrite|shorten|shorter|tighten|condense|expand|longer|more detail|elaborate|plain(?:er)? (?:english|language)|simpler|less technical|more technical|tone|wording|reword|rephrase|cut (?:it|the text) down)\b", low):
            ref = _section_ref(clause, rep)
            targets = [ref] if ref else list(rep.get("sections") or [])
            how = "shorter" if re.search(r"\b(shorten|shorter|tighten|condense|cut)\b", low) else "longer / more detail" if re.search(r"\b(expand|longer|more detail|elaborate)\b", low) else "plainer language" if re.search(r"\b(plain|simpler|less technical)\b", low) else "reworded: " + clause[:80]
            for s in targets:
                ops.append({"op": "set_brief", "section": s["id"], "brief": (s.get("brief") or "")[:400] + f" | revision: {how}"})
                needs_writing.append({"section": s["id"], "why": how})
            understood.append(("rewrite " + (f"'{ref['title']}'" if ref else "every section")) + f" ({how})"); continue
        # look & feel
        th: Dict[str, Any] = {}
        if re.search(r"\blandscape\b", low):
            th["orientation"] = "landscape"
        if re.search(r"\bportrait\b", low):
            th["orientation"] = "portrait"
        m = re.search(r"\b(a4|letter|legal|a3)\b", low)
        if m and re.search(r"\b(page|paper|size|format)\b", low):
            th["paper"] = m.group(1)
        if re.search(r"\b(number(?:ed)? (?:the )?(?:headings|sections)|heading numbers|numbered headings|section numbers)\b", low):
            th["number_headings"] = not re.search(r"\b(no|remove|without|un-?number)\b", low)
        if re.search(r"\b(table of contents|toc|contents page)\b", low):
            th["toc"] = not re.search(r"\b(no|remove|without|drop|skip)\b", low)
        if re.search(r"\bcover( page)?\b", low) and not re.search(r"\bcover (?:image|picture|photo)\b", low):
            th["cover"] = not re.search(r"\b(no|remove|without|drop|skip)\b", low)
        if re.search(r"\b(dark (?:theme|mode|look)|dark)\b", low) and re.search(r"\b(theme|mode|look|background|style|make it)\b", low):
            th["preset"] = "dark"
        if re.search(r"\b(minimal|clean|plain) (?:look|style|theme)\b", low):
            th["preset"] = "minimal"
        cols = [c for c in _COLORS if re.search(r"\b" + c + r"\b", low)]
        if cols and re.search(r"\b(colou?rs?|accent|headings?|theme|palette|shades?|tone|branding|brand)\b", low):
            th["accent"] = _COLORS[cols[0]]
            if len(cols) > 1:
                th["heading"] = _COLORS[cols[1]]
        m = re.search(r"\b(?:font|typeface) (?:to |of |= |: )?([a-z][a-z ]{2,30}?)(?:\s*$|,)", low)
        if m and re.search(r"\bfont|typeface\b", low):
            th["font"] = m.group(1).strip().title()
        m = re.search(r"\b(bigger|larger|smaller) (?:font|text|type)\b|\b(?:font|text) (?:size )?(bigger|larger|smaller)\b", low)
        if m:
            th["font_size_pt"] = 12 if (m.group(1) or m.group(2)) in ("bigger", "larger") else 9
        m = re.search(r"\b(?:header text|running header|footer text|footer) (?:to |of |= |: |should (?:say|read) )?[\"“']([^\"”']{2,120})[\"”']", low)
        if m:
            th["footer_text" if "footer" in low else "header_text"] = m.group(1)
        if re.search(r"\bwatermark\b", low):
            m2 = re.search(r"watermark (?:saying |with |text |of |= |: )?[\"“']([^\"”']{1,40})[\"”']", low) or re.search(r"\b(draft|confidential|internal|sample|preliminary|final)\b", low)
            if re.search(r"\b(no|remove|without|drop)\b", low):
                th["watermark"] = None
            elif m2:
                th["watermark"] = {"text": m2.group(1).upper() if m2.re.pattern.startswith("\\b(draft") else m2.group(1)}
            elif images:
                ops.append({"op": "brand", "sources": images[0], "use": "watermark"}); understood.append("image watermark")
        # brand from images
        if images and re.search(r"\b(logo|image|picture|png|jpe?g|icon|brand(?:ing)?|colou?rs? (?:of|from) the (?:image|logo|picture)|its colou?rs?|their colou?rs?)\b", low) and not re.search(r"\bwatermark\b", low):
            uses = []
            if re.search(r"\b(palette|colou?rs?)\b", low):
                uses.append("palette")
            if re.search(r"\bheader\b", low):
                uses.append("header")
            if re.search(r"\bfooter\b", low):
                uses.append("footer")
            if re.search(r"\bcover\b", low):
                uses.append("cover")
            if re.search(r"\bheadings?\b", low):
                uses.append("heading")
            if re.search(r"\blogo\b", low) or not uses:
                uses.append("logo")
            op = {"op": "brand", "sources": ",".join(images[:2]), "use": ",".join(dict.fromkeys(uses))}
            pos = re.search(r"\b(top[- ]?left|top[- ]?right|left|right|cent(?:er|re))\b", low)
            if pos and "header" in uses:
                op["header_position"] = pos.group(1).replace("top-", "").replace("top ", "")
            ops.append(op); understood.append("brand from " + op["sources"] + " (" + op["use"] + ")")
        if th:
            ops.append({"op": "set_theme", "theme": th}); understood.append("theme: " + ", ".join(th.keys()))
        if len(ops) + len(needs_writing) == before:
            unclear.append(clause)
    return {"ops": ops[:40], "understood": understood, "unclear": unclear, "needs_writing": needs_writing[:20]}


def _case_from(clause: str, low_text: str) -> str:
    """Recover the user's capitalisation of a quoted / matched phrase from the original clause."""
    i = clause.lower().find(low_text.lower())
    return clause[i:i + len(low_text)].strip() if i >= 0 else low_text.strip().capitalize()
