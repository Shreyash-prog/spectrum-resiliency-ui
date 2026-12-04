"""A document made FROM an answer, not re-written from it.

Why: a person asks 'create a PDF report of this analysis' (Detailed). The chat answer had a dozen labelled sections, tables, a lineage edge list, five numbered checks,
SQL and per-ask coverage; the model built a 4-page, 5-section, 0-table document: it SUMMARISED. Three parts fix that:

  report_from_answer()   deterministic converter: the stored answer (markdown text, charts, diagrams, the queries behind it) becomes the document structure with no model in
                         the loop: headings -> sections in the same order, paragraphs and lists -> text blocks, markdown tables -> real table blocks, code/SQL -> code blocks,
                         {verified} / Inferred / Open labels -> visible badges, charts -> chart blocks, mermaid or an arrow edge list -> a diagram block plus an edge table,
                         every Q id the text mentions -> the Queries appendix. Numbers and identifiers are copied, never retyped. The model then only adds a summary and edits.
  fidelity()             coverage of the source's numbers, identifiers (table/column names, Q ids) and headings by the document, and the words ratio.
  fidelity_warnings()    the gate used by build: below 90% coverage or 70% of the words it lists what is missing and tells the model to add it (never a silent thinner build).

Also here: expand_markdown() turns the tables (and mermaid fences) a model writes through write_section into real table / diagram blocks.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("daa.answer_doc")

_NUMBERED = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,2}){0,3})[.)]?\s+(?=[^\d\s])")
_FIGURE = re.compile(r"^\s*(?:\*\*)?Figure\s+(\d+)\s*[.:]\s*(.+?)(?:\*\*)?\s*$", re.I)
_BOLD_CELL = re.compile(r"^\*\*(.+)\*\*$")
_STANDALONE_NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?%?(?![\w])")
_LINEAGE_TITLE = re.compile(r"lineage|data flow|flow|path|chain|trace|source[- ]to[- ]target|upstream|downstream|pipeline|dependenc", re.I)


def strip_number(title: str) -> str:
    """'3 Key trends' / '2.1 Customers who migrated' -> the heading without the author's number (the document numbers its own sections)."""
    return _NUMBERED.sub("", title or "", count=1).strip()

COVERAGE_MIN = 0.90
WORDS_MIN = 0.70

# --------------------------------------------------------------------------- #
# reading the stored answers
# --------------------------------------------------------------------------- #

_QID = re.compile(r"\b(?:D?Q)-?(\d{1,7})\b")
_LABEL = re.compile(r"\{\s*(verified|inferred|open)\s*(?:[,:;]\s*([^}]*))?\}", re.I)
_LABEL_LINE = re.compile(r"^\s*(Verified|Inferred|Open)\s*$")
_LABEL_LEAD = re.compile(r"^(\s*(?:[-*+]|\d+[.)])?\s*)(Verified|Inferred|Open)\s*[.:]\s+(?=\S)")
_LABEL_PAREN = re.compile(r"\((Verified|Inferred|Open)\)")


def _text_of(v: Any) -> str:
    return v.read() if hasattr(v, "read") else ("" if v is None else str(v))


def parse_content(content: Any) -> List[Dict[str, Any]]:
    """The stored message content (JSON blocks, or plain text) as a list of block dicts, in order."""
    try:
        blocks = json.loads(_text_of(content))
    except ValueError:
        blocks = [{"type": "text", "text": _text_of(content)}]
    if isinstance(blocks, str):
        blocks = [{"type": "text", "text": blocks}]
    if not isinstance(blocks, list):
        blocks = [{"type": "text", "text": _text_of(content)}]
    return [b for b in blocks if isinstance(b, dict)]


def blocks_text(blocks: List[Dict[str, Any]]) -> str:
    return "\n".join(str(b.get("text") or "") for b in blocks if b.get("type") == "text")


def _words(text: str) -> int:
    return len(re.findall(r"\w+", text or ""))


def assistant_messages(user_id: int, conversation_id: int, last: int = 1, message_ids: Optional[List[int]] = None) -> List[Dict[str, Any]]:
    """Assistant answers of this conversation, oldest first: the given ids, or the newest `last` SUBSTANTIVE ones (a one-line 'the PDF is ready' is skipped).
    Each: {message_id, blocks, text}."""
    from . import db
    with db.app_conn() as conn:
        rows = db.fetch_all(conn, "SELECT message_id, content FROM daa_messages WHERE conversation_id = :c AND user_id = :u AND role = 'assistant' ORDER BY message_id",
                            {"c": conversation_id, "u": user_id})
    msgs = []
    for r in rows:
        blocks = parse_content(r["content"])
        msgs.append({"message_id": int(r["message_id"]), "blocks": blocks, "text": blocks_text(blocks)})
    if message_ids:
        want = {int(i) for i in message_ids}
        return [m for m in msgs if m["message_id"] in want]
    subst = [m for m in msgs if _words(m["text"]) >= 150 or "|---" in m["text"].replace(" ", "") or "| ---" in m["text"]]
    return subst[-max(1, int(last or 1)):]


# --------------------------------------------------------------------------- #
# markdown -> elements
# --------------------------------------------------------------------------- #

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*```\s*([A-Za-z0-9_+-]*)\s*$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_ARROW = re.compile(r"\s*(?:→|->|-->|=>)\s*")


def _cells(line: str) -> List[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def label_text(text: str) -> str:
    """{verified, Q64} -> [Verified, Q64];  a line that is just 'Inferred' / 'Open' -> **Inferred:** (visible, copyable, no colour needed)."""
    def badge(m: "re.Match[str]") -> str:
        extra = (m.group(2) or "").strip()
        return "[%s%s]" % (m.group(1).capitalize(), (", " + extra) if extra else "")
    out = []
    for line in (text or "").split("\n"):
        mm = _LABEL_LINE.match(line)
        if mm:
            out.append("[%s]" % mm.group(1))
            continue
        line = _LABEL.sub(badge, line)
        line = _LABEL_LEAD.sub(lambda m: "%s[%s] " % (m.group(1), m.group(2)), line)      # 'Inferred. This customer ...' / 'Open: ...' / '- Inferred. ...'
        line = _LABEL_PAREN.sub(lambda m: "[%s]" % m.group(1), line)                       # 'Likely mechanism (Inferred).'
        out.append(line)
    return "\n".join(out)


def parse_markdown(text: str) -> List[Dict[str, Any]]:
    """Elements in order: {k:'h', level, text} | {k:'md', text} | {k:'table', columns, rows, caption} | {k:'code', language, code} | {k:'diagram', code}."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    els: List[Dict[str, Any]] = []
    buf: List[str] = []

    def flush() -> None:
        t = "\n".join(buf).strip("\n")
        buf.clear()
        if t.strip():
            els.append({"k": "md", "text": t})

    i = 0
    while i < len(lines):
        ln = lines[i]
        fm = _FENCE.match(ln)
        if fm:
            lang = (fm.group(1) or "").lower()
            j = i + 1
            code: List[str] = []
            while j < len(lines) and not _FENCE.match(lines[j]) and not re.match(r"^\s*```\s*$", lines[j]):
                code.append(lines[j]); j += 1
            flush()
            body = "\n".join(code).strip("\n")
            if lang == "mermaid" or re.match(r"^\s*(flowchart|graph|sequenceDiagram|erDiagram|classDiagram|gantt)\b", body):
                els.append({"k": "diagram", "code": body})
            elif body.strip():
                els.append({"k": "code", "language": lang or ("sql" if re.match(r"^\s*(select|with|insert|merge|create)\b", body, re.I) else "text"), "code": body})
            i = j + 1
            continue
        hm = _HEADING.match(ln)
        if hm:
            flush()
            els.append({"k": "h", "level": len(hm.group(1)), "text": hm.group(2).strip()})
            i += 1
            continue
        if ln.strip().startswith("|") and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1]) and "|" in lines[i + 1]:
            cols = _cells(ln)
            rows: List[List[str]] = []
            j = i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                r = _cells(lines[j])
                rows.append((r + [""] * len(cols))[: len(cols)])
                j += 1
            cap = ""
            for k in range(len(buf) - 1, -1, -1):                       # the nearest preceding non-empty line captions the table when it is short (and is not repeated as text)
                if buf[k].strip():
                    cand = re.sub(r"[*_`]+", "", buf[k]).strip().rstrip(":").strip()
                    if 0 < len(cand) <= 110 and not cand.startswith(("-", "*", "|")):
                        cap = cand
                        del buf[k:]
                    break
            flush()
            els.append({"k": "table", "columns": cols, "rows": rows, "caption": cap})
            i = j
            continue
        buf.append(ln)
        i += 1
    flush()
    return els


def expand_markdown(block: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A validated markdown block as the blocks it really holds: text, real table blocks, diagram blocks for a mermaid fence. Anything else stays in the text."""
    text = str(block.get("text") or "")
    if not text.strip():
        return [block]
    els = parse_markdown(text)
    if not any(e["k"] in ("table", "diagram") for e in els):
        return [block]
    out: List[Dict[str, Any]] = []
    first_caption = block.get("caption")
    n_tab = 0
    pending: List[str] = []

    def flush_md() -> None:
        t = "\n\n".join(pending).strip()
        pending.clear()
        if t:
            out.append({"type": "markdown", "text": t[:60000]})

    for e in els:
        if e["k"] == "table":
            flush_md()
            n_tab += 1
            out.append({"type": "table", "caption": (e.get("caption") or (first_caption if n_tab == 1 else "") or f"Table {n_tab}")[:300],
                        "columns": e["columns"], "rows": e["rows"][:5000]})
        elif e["k"] == "diagram":
            flush_md()
            out.append({"type": "diagram", "code": e["code"][:20000], "caption": ""})
        elif e["k"] == "h":
            pending.append("#" * min(6, e["level"]) + " " + e["text"])
        elif e["k"] == "code":
            pending.append("```%s\n%s\n```" % (e["language"], e["code"]))
        else:
            pending.append(e["text"])
    flush_md()
    if out and out[0]["type"] == "markdown" and first_caption:
        out[0]["caption"] = first_caption
    return out or [block]


# --------------------------------------------------------------------------- #
# edges (lineage written as arrows)
# --------------------------------------------------------------------------- #

def _edges(text: str, allow_numbers: bool = False) -> List[Tuple[str, str]]:
    """Arrow-separated pairs 'A -> B'. Without a lineage cue in the section, a side that holds a plain number ('8,524 -> 23,901 lines') is a before/after change, not a
    lineage edge: the first version drew flowcharts of growth figures."""
    edges: List[Tuple[str, str]] = []
    for line in text.split("\n"):
        if not _ARROW.search(line):
            continue
        core = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", line)
        core = re.sub(r"(?<!\w)_+|_+(?!\w)", "", re.sub(r"[*`]+", "", core))        # emphasis marks go; underscores inside identifiers stay
        parts = [p.strip(" .;:,") for p in _ARROW.split(core)]
        parts = [p for p in parts if p and len(p) <= 120]
        if len(parts) < 2:
            continue
        for a, b in zip(parts, parts[1:]):
            if not allow_numbers and (_STANDALONE_NUM.search(a) or _STANDALONE_NUM.search(b)):
                continue
            if (a, b) not in edges:
                edges.append((a, b))
    return edges


def _mermaid(edges: List[Tuple[str, str]]) -> str:
    ids: Dict[str, str] = {}

    def nid(label: str) -> str:
        if label not in ids:
            ids[label] = "n%d" % (len(ids) + 1)
        return ids[label]
    lines = ["flowchart LR"]
    for a, b in edges[:60]:
        la, lb = a.replace('"', "'"), b.replace('"', "'")
        lines.append('%s["%s"] --> %s["%s"]' % (nid(a), la[:70], nid(b), lb[:70]))
    return "\n".join(lines)


_SRC_COL = re.compile(r"source|from|upstream|origin", re.I)
_TGT_COL = re.compile(r"target|\bto\b|downstream|destination", re.I)


def lineage_diagram_from_answer(text: str) -> Optional[Dict[str, str]]:
    """A {code, title} Mermaid diagram built from an answer's own lineage content, or None: a mermaid fence the answer holds, else arrow edges
    ("A -> B -> C"), else a table with Source and Target columns. Used when a lineage question was answered without a diagram."""
    text = text or ""
    title = "Source-to-target lineage"
    m = re.search(r"```\s*mermaid\s*\n(.*?)```", text, re.S | re.I)
    if m and m.group(1).strip():
        return {"code": m.group(1).strip()[:20000], "title": title}
    edges = _edges(text, allow_numbers=True)
    if len(edges) < 1:
        try:
            for e in parse_markdown(text):
                if e.get("k") != "table":
                    continue
                cols = [str(c) for c in e.get("columns") or []]
                si = next((i for i, c in enumerate(cols) if _SRC_COL.search(c)), None)
                ti = next((i for i, c in enumerate(cols) if _TGT_COL.search(c) and i != si), None)
                if si is None or ti is None:
                    continue
                for row in e.get("rows") or []:
                    a, b = re.sub(r"[*_`]+", "", str(row[si])).strip(), re.sub(r"[*_`]+", "", str(row[ti])).strip()
                    if a and b and len(a) <= 120 and len(b) <= 120 and (a, b) not in edges:
                        edges.append((a, b))
                if edges:
                    break
        except Exception:  # noqa: BLE001
            edges = []
    if not edges:
        return None
    return {"code": _mermaid(edges), "title": title}


# --------------------------------------------------------------------------- #
# the converter
# --------------------------------------------------------------------------- #

def _sections_from(blocks: List[Dict[str, Any]], title_hint: str = "") -> Tuple[str, List[Dict[str, Any]], List[int]]:
    """(title, sections[{title, items[...]}], query ids). `items` are report block dicts in order."""
    # every element of every block, in order
    seq: List[Tuple[str, Any]] = []
    qids: List[int] = []
    for b in blocks:
        t = b.get("type")
        if t == "text":
            for e in parse_markdown(label_text(str(b.get("text") or ""))):
                seq.append(("el", e))
        elif t == "chart" and isinstance(b.get("chart") or b.get("spec"), dict):
            seq.append(("chart", b.get("chart") or b.get("spec")))
        elif t == "diagram":
            d = b.get("diagram") if isinstance(b.get("diagram"), dict) else b
            if (d.get("code") or d.get("mermaid")):
                seq.append(("el", {"k": "diagram", "code": str(d.get("code") or d.get("mermaid"))}))
        elif t == "query":
            q = b.get("query") if isinstance(b.get("query"), dict) else b
            if str(q.get("query_id") or "").lstrip("DQ-").isdigit():
                qids.append(int(str(q["query_id"]).lstrip("DQ-")))
    levels = [e["level"] for k, e in seq if k == "el" and e["k"] == "h"]
    title = title_hint
    sec_level = min(levels) if levels else 0
    h1 = [e for k, e in seq if k == "el" and e["k"] == "h" and e["level"] == 1]
    if len(h1) == 1 and any(l == 2 for l in levels):               # one H1 and H2s below it: the H1 is the title, the H2s are the sections
        title = h1[0]["text"]                                         # the answer's own title (a title the person gave is applied by the caller)
        seq = [(k, e) for k, e in seq if not (k == "el" and e["k"] == "h" and e["level"] == 1)]
        sec_level = 2
    sections: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None

    def sec(title_: str) -> Dict[str, Any]:
        s = {"title": title_[:120] or "Summary", "items": []}
        sections.append(s)
        return s
    pending_md: List[str] = []

    def flush_md() -> None:
        nonlocal cur
        t = "\n\n".join(pending_md).strip()
        pending_md.clear()
        if t:
            cur = cur or sec("Summary")
            cur["items"].append({"type": "markdown", "text": t[:60000]})
    for kind, e in seq:
        if kind == "chart":
            flush_md(); cur = cur or sec("Summary")
            cur["items"].append({"type": "chart", "spec": e, "caption": str(e.get("title") or "")[:300]})
            continue
        k = e["k"]
        if k == "h" and e["level"] == sec_level:
            flush_md(); cur = sec(e["text"])
        elif k == "h":
            pending_md.append("#" * min(6, max(2, e["level"])) + " " + e["text"])
        elif k == "md":
            pending_md.append(e["text"])
        elif k == "table":
            flush_md(); cur = cur or sec("Summary")
            cur["items"].append(_table_item(e))
        elif k == "code":
            flush_md(); cur = cur or sec("Summary")
            cur["items"].append({"type": "code", "language": e["language"], "code": e["code"], "caption": ""})
        elif k == "diagram":
            flush_md(); cur = cur or sec("Summary")
            cur["items"].append({"type": "diagram", "code": e["code"], "caption": ""})
    flush_md()
    if len(sections) > 1 and sections[0]["title"] == "Summary" and all(i["type"] == "markdown" and len(i["text"]) < 160 and "\n\n" not in i["text"].strip() and "·" in i["text"] for i in sections[0]["items"]):
        sections = sections[1:]                                       # a 'PROD / EDW · date' byline under the title is the document's meta line, not a section
    sections = _renumber(sections)
    for s_ in sections:
        _attach_figures(s_)
    sections = _frame(sections)
    # arrows written as text become a diagram and an edge table in their own section (the text stays as written)
    for s in sections:
        if any(i["type"] == "diagram" for i in s["items"]):
            continue
        text = "\n".join(i["text"] for i in s["items"] if i["type"] == "markdown")
        edges = _edges(text, allow_numbers=bool(_LINEAGE_TITLE.search(s["title"])))
        if len(edges) >= 2:
            s["items"].append({"type": "diagram", "code": _mermaid(edges), "caption": "Lineage drawn from the edges listed above"})
            s["items"].append({"type": "table", "caption": "Lineage edges", "columns": ["From", "To"], "rows": [[a, b] for a, b in edges[:200]]})
    return title, sections, qids


def _table_item(e: Dict[str, Any]) -> Dict[str, Any]:
    """A table element as a table block. A row written in **bold** (a Total row) keeps its emphasis as `bold_rows`; the markers themselves never reach a cell."""
    rows = []
    bold = []
    for i, r in enumerate(e["rows"]):
        cells = [str(c) for c in r]
        filled = [c for c in cells if c.strip()]
        wrapped = [bool(_BOLD_CELL.match(c.strip())) for c in filled]
        if filled and all(wrapped):
            bold.append(i)
        rows.append([(_BOLD_CELL.sub(r"\1", c.strip()) if _BOLD_CELL.match(c.strip()) else c) for c in cells])
    item: Dict[str, Any] = {"type": "table", "caption": (e.get("caption") or "")[:300], "columns": e["columns"], "rows": rows}
    if bold:
        item["bold_rows"] = bold
    return item


def _renumber(sections: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The answer numbered its own sections ('1 Executive summary', '2.1 Customers ...'). The document numbers sections itself (and adds a summary frame), so two sets of
    numbers would collide ('4  3 Key trends'): when the answer's sections are numbered, drop its numbers from the section titles and from numbered sub-headings."""
    numbered = [s for s in sections if _NUMBERED.match(s["title"])]
    if len(numbered) < 2:
        return sections
    for s in sections:
        s["title"] = strip_number(s["title"]) or s["title"]
        for it in s["items"]:
            if it["type"] == "markdown":
                it["text"] = re.sub(r"^(#{2,6}\s+)\d{1,2}(?:\.\d{1,2})+[.)]?\s+", r"\1", it["text"], flags=re.M)
    return sections


def _attach_figures(section: Dict[str, Any]) -> None:
    """'Figure 1. <action title>' lines introduce the next table: when a chart makes sense for that table (daa/autochart.py) the line becomes the chart's caption and the
    chart is placed before the table; otherwise the line stays exactly where it was."""
    from . import autochart
    new: List[Dict[str, Any]] = []
    pending: Optional[Tuple[int, str, int]] = None            # (figure number, title, where to put the line back)
    for it in section["items"]:
        if it["type"] == "markdown":
            keep: List[str] = []
            for ln in it["text"].split("\n"):
                m = _FIGURE.match(ln)
                if m and pending is None:
                    pending = (int(m.group(1)), m.group(2).strip().rstrip("."), len(new))
                    continue
                keep.append(ln)
            t = "\n".join(keep).strip("\n")
            if t.strip():
                new.append(dict(it, text=t))
            continue
        if it["type"] == "table" and pending:
            n, title, at = pending
            spec = None
            try:
                spec = autochart.chart_from_table(it["columns"], it["rows"], title, it.get("caption") or "")
            except Exception as exc:  # noqa: BLE001
                log.info("auto chart skipped: %s", exc)
            if spec:
                new.append({"type": "chart", "spec": spec, "caption": title[:300]})
            else:
                new.insert(min(at, len(new)), {"type": "markdown", "text": "Figure %d. %s" % (n, title)})
            pending = None
        new.append(it)
    if pending:
        new.insert(min(pending[2], len(new)), {"type": "markdown", "text": "Figure %d. %s" % (pending[0], pending[1])})
    section["items"] = new


_UNVERIFIED = re.compile(r"(\[Open\]|not identified|not traced|not tested|not checked|not proven|unconfirmed|not confirmed|could not|did not (?:test|check|trace|verify)|cannot (?:see|confirm)|not visible|"
                         r"no mapping|is open|open question|need(?:s|ed)? (?:the |a |to )?(?:attach|mapping|etl))", re.I)
_VERIFIED_LINE = re.compile(r"\[Verified(?:, [^\]]*)?\]")


def _first_sentence(t: str, n: int = 240) -> str:
    t = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", t.strip())
    m = re.match(r"(.+?[.!?])(?:\s|$)", t)
    s = (m.group(1) if m else t).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "\u2026"


def _frame(sections: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The reading frame of a report: an Executive summary first (the answer's own opening, the headline verified numbers, the confidence count) and, right after it, a
    prominent 'What we could not verify' (never buried in the body). Both only REPEAT lines of the answer (which stays whole below); nothing is invented."""
    if not sections:
        return sections
    body = [s for s in sections]
    lines: List[Tuple[str, str]] = []                                  # (section title, line)
    for s in body:
        for it in s["items"]:
            if it["type"] == "markdown":
                for ln in it["text"].split("\n"):
                    if ln.strip():
                        lines.append((s["title"], ln))
    verified = [ln for _, ln in lines if _VERIFIED_LINE.search(ln) and re.search(r"\d", ln)]
    inferred = sum(1 for _, ln in lines if re.search(r"\[Inferred\]", ln))
    open_n = sum(1 for _, ln in lines if re.search(r"\[Open\]", ln))
    intro_l = None
    unver = [(t, ln) for t, ln in lines if _UNVERIFIED.search(ln) and not ln.lstrip().startswith("#") and len(ln) < 420 and not ln.lower().startswith(("delivered:", "the exact etl step"))]
    first = body[0]
    intro = ""
    if first["title"].lower() in ("summary", "executive summary", "overview") or not first["title"]:
        intro = "\n\n".join(i["text"] for i in first["items"] if i["type"] == "markdown")
        body = body[1:]
    bullets = []
    for ln in verified[:4]:
        core = _VERIFIED_LINE.sub("", re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", ln)).strip()
        sents = re.split(r"(?<=[.!?])\s+", core)
        pick = next((x for x in sents if re.search(r"\d", x) and len(x) >= 25), sents[0] if sents else core)      # the sentence that carries the number
        bullets.append("- " + re.sub(r"\s+", " ", pick)[:260] + " " + _VERIFIED_LINE.search(ln).group(0))
    conf = "**Confidence:** %d verified finding(s), %d inferred, %d open." % (sum(1 for _, ln in lines if _VERIFIED_LINE.search(ln)), inferred, open_n)
    text = "\n\n".join(x for x in [intro.strip(), ("**Headline numbers**\n" + "\n".join(bullets)) if bullets else "", conf if (verified or inferred or open_n) else ""] if x)
    out = [{"title": "Executive summary", "items": [{"type": "markdown", "text": text}] if text else []}]
    if unver:
        seen = set()
        items = []
        for t, ln in unver:
            key = re.sub(r"\W+", " ", ln.lower()).strip()[:80]
            if key in seen:
                continue
            seen.add(key)
            items.append("- " + re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", ln.strip()) + "  _(section: %s)_" % t)
        out.append({"title": "What we could not verify", "items": [{"type": "markdown", "text": "These are stated in the body below; they are repeated here so they are not missed.\n\n" + "\n".join(items[:12])}]})
    return out + body


def detail_wanted(question: str = "") -> str:
    """'full' | 'summary': the person's answer-length choice reaches the MCP server as the start of the question ('/detailed ...', '/summary ...')."""
    q = (question or os.environ.get("DAA_QUESTION") or "").strip().lower()
    if q.startswith("/summary") or re.search(r"\b(short|brief|one[- ]page|condensed|just the summary|tl;?dr)\b", q[:200]):
        return "summary"
    if q.startswith("/detailed") or re.search(r"\b(detailed|in detail|full|complete|all the answers|every(thing| detail)|whole analysis|as is|verbatim)\b", q[:300]):
        return "full"
    return "full"                                                  # converting an answer into a document defaults to keeping it whole


def build_from_answer(user_id: int, conversation_id: int, env: str, dbn: str, messages: List[Dict[str, Any]], title: str = "", detail: str = "",
                      formats: str = "pdf") -> Dict[str, Any]:
    """Create the planned document (a report model) from stored answers. Returns the outline plus what was reproduced."""
    from . import report
    from .docs import spec as dspec
    if not messages:
        raise report.ReportError("no earlier answer found to build the document from (an analysis with text or tables is needed in this conversation)")
    blocks: List[Dict[str, Any]] = []
    for m in messages:
        blocks += m["blocks"]
    ttl, sections, qids = _sections_from(blocks, title)
    if not sections:
        raise report.ReportError("the earlier answer has no text to build from")
    text_all = "\n".join(m["text"] for m in messages)
    qids += [int(x) for x in _QID.findall(text_all)]
    qids = list(dict.fromkeys(qids))
    plan = report.plan(user_id, conversation_id, env, dbn, (title or ttl or "Analysis report")[:200], [s["title"] for s in sections], "", "")
    rep = report.load(user_id, conversation_id, plan["report_id"])
    skipped: List[str] = []
    for s_model, s_new in zip(rep["sections"], sections):
        for item in s_new["items"]:
            try:
                blk = report._validate_block(user_id, conversation_id, dict(item))
            except Exception as exc:  # noqa: BLE001
                skipped.append(f"{s_new['title']}: {item.get('type')} not reproduced ({str(exc)[:120]})")
                if item.get("type") == "chart":
                    blk = {"type": "markdown", "text": "_A chart was shown here in the chat (%s); it could not be redrawn: %s._" % (item.get("caption") or "untitled", str(exc)[:120])}
                elif item.get("type") == "diagram":
                    blk = {"type": "code", "language": "text", "code": item.get("code") or "", "caption": "Diagram source (could not be drawn)"}
                else:
                    continue
            blk["id"] = dspec._block_id(s_model)
            s_model["blocks"].append(blk)
        s_model["status"] = "written"
    known = {c["query_id"] for c in rep.get("citations", [])}
    cited = []
    try:
        from . import queries as _q
        for q in qids:
            if q not in known and _q.load_result(user_id, conversation_id, q) is not None:
                rep.setdefault("citations", []).append({"query_id": q, "note": "cited in the answer"})
                cited.append(q)
    except Exception:  # noqa: BLE001
        pass
    fm = dspec._formats(formats) or ["pdf"]
    d = detail if detail in ("full", "summary") else detail_wanted()
    if ttl and title and ttl.strip().lower() != title.strip().lower() and not rep.get("subtitle"):
        rep["subtitle"] = ttl[:300]                                  # the answer's own title stays on the document when the person gave another
    rep["kind"] = "report"
    rep["formats"] = fm
    rep["depth"] = "long" if d == "full" else "short"
    rep["source"] = {"message_ids": [m["message_id"] for m in messages], "text": text_all[:200000], "detail": d}
    report.save(user_id, conversation_id, rep, "report from answer")
    out = dspec.outline(rep)
    stats = {"sections": len(rep["sections"]), "tables": sum(1 for s in rep["sections"] for b in s["blocks"] if b["type"] == "table"),
             "charts": sum(1 for s in rep["sections"] for b in s["blocks"] if b["type"] == "chart"),
             "diagrams": sum(1 for s in rep["sections"] for b in s["blocks"] if b["type"] == "diagram"),
             "code_blocks": sum(1 for s in rep["sections"] for b in s["blocks"] if b["type"] == "code"), "queries_cited": len(rep.get("citations", []))}
    fid = fidelity(rep["source"]["text"], rep)
    out.update({"from_answer": {"message_ids": rep["source"]["message_ids"], "detail": d, "stats": stats, "not_reproduced": skipped, "fidelity": _short(fid)},
                "message": ("Document %d planned from %d earlier answer(s) WITHOUT rewriting: %d sections, %d tables, %d charts, %d diagrams, %d queries in the appendix. "
                            "Do NOT rewrite or shorten the body. Add at most an executive summary (add_section before the first section, or write_section) and a theme, then "
                            "build_document(%d). Fidelity %.0f%% (the share of the answer's numbers, identifiers and headings that the document holds)."
                            % (rep["report_id"], len(messages), stats["sections"], stats["tables"], stats["charts"], stats["diagrams"], stats["queries_cited"], rep["report_id"], fid["coverage"] * 100))})
    return out


# --------------------------------------------------------------------------- #
# fidelity: does the document hold what the answer said?
# --------------------------------------------------------------------------- #

_NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?%?(?![\w])")
_IDENT = re.compile(r"\b(?:[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+|[A-Z][A-Z0-9_]{2,}\.[A-Z][A-Z0-9_]*(?:\.[A-Z][A-Z0-9_]*)?|[A-Z]{2,}-\d+|D?Q-?\d{1,7})\b")


def _norm_num(s: str) -> str:
    return s.replace(",", "").rstrip("%").rstrip(".")


def _doc_text(rep: Dict[str, Any]) -> str:
    parts: List[str] = [str(rep.get("title") or ""), str(rep.get("subtitle") or "")]
    for s in rep.get("sections", []):
        parts.append(str(s.get("title") or ""))
        for b in s.get("blocks", []):
            t = b.get("type")
            if t in ("markdown",):
                parts.append(str(b.get("text") or ""))
            elif t in ("code", "diagram"):
                parts.append(str(b.get("code") or ""))
            elif t == "table":
                parts.append(" ".join(str(c) for c in (b.get("columns") or [])))
                parts.extend(" ".join(str(c) for c in r) for r in (b.get("rows") or []))
            elif t == "kpis":
                parts.extend(f"{i.get('label')} {i.get('value')} {i.get('delta')}" for i in b.get("items") or [])
            if b.get("caption"):
                parts.append(str(b["caption"]))
            if t == "chart":
                parts.append(json.dumps(b.get("spec") or {}, default=str))
    # the queries appendix lists the SQL and the Q ids
    for c in rep.get("citations", []) or []:
        parts.append("Q%s" % c.get("query_id"))
    return "\n".join(parts)


def fidelity(source_text: str, rep: Dict[str, Any]) -> Dict[str, Any]:
    """Coverage of the source's numbers, identifiers and headings by the document, and the words ratio."""
    src = label_text(source_text or "")
    doc = _doc_text(rep)
    doc_l = doc.lower()
    doc_nums = {_norm_num(n) for n in _NUM.findall(doc)}
    src_nums = [n for n in dict.fromkeys(_norm_num(x) for x in _NUM.findall(src)) if (len(n) >= 2 or "." in n)]
    miss_num = [n for n in src_nums if n not in doc_nums]
    src_ids = list(dict.fromkeys(m.upper().replace("DQ-", "Q").replace("Q-", "Q") for m in _IDENT.findall(src)))
    doc_ids = {m.upper().replace("DQ-", "Q").replace("Q-", "Q") for m in _IDENT.findall(doc)}
    miss_id = [i for i in src_ids if i not in doc_ids]
    heads = [re.sub(r"[*_`#]+", "", h).strip() for h in re.findall(r"^\s{0,3}#{1,6}\s+(.+?)\s*$", src, re.M)]
    heads = [h for h in dict.fromkeys(heads) if h]
    miss_h = [h for h in heads if h.lower() not in doc_l and strip_number(h).lower() not in doc_l]
    total = len(src_nums) + len(src_ids) + len(heads)
    missing = len(miss_num) + len(miss_id) + len(miss_h)
    cov = 1.0 if not total else (total - missing) / total
    sw, dw = _words(src), _words(doc)
    ratio = 1.0 if not sw else dw / sw
    return {"coverage": cov, "words_ratio": ratio, "source_words": sw, "doc_words": dw, "total_items": total,
            "missing": {"numbers": miss_num, "identifiers": miss_id, "headings": miss_h}}


def _short(f: Dict[str, Any]) -> Dict[str, Any]:
    return {"coverage": round(f["coverage"], 3), "words_ratio": round(f["words_ratio"], 3), "missing_numbers": f["missing"]["numbers"][:20],
            "missing_identifiers": f["missing"]["identifiers"][:20], "missing_headings": f["missing"]["headings"][:20]}


def _source_for(user_id: int, conversation_id: int, rep: Dict[str, Any]) -> Tuple[str, str]:
    """(source text, detail) the document is judged against: the answer it was built from, else, when the person asked for a detailed / full document, the latest
    substantive answer of the conversation."""
    src = rep.get("source")
    if isinstance(src, dict) and src.get("text"):
        return str(src["text"]), str(src.get("detail") or "full")
    if detail_wanted() != "full" or not os.environ.get("DAA_QUESTION"):
        return "", "summary"
    q = os.environ.get("DAA_QUESTION", "").lower()
    if not re.search(r"/detailed|\bdetailed\b|\ball the answers\b|\bfull\b|\bcomplete\b|\bof (this|the) analysis\b|\bthis analysis\b", q):
        return "", "summary"
    try:
        msgs = assistant_messages(user_id, conversation_id, 1)
    except Exception:  # noqa: BLE001
        return "", "summary"
    return (msgs[-1]["text"], "full") if msgs else ("", "summary")


def fidelity_warnings(user_id: int, conversation_id: int, rep: Dict[str, Any]) -> List[str]:
    """Build-time gate: a document made from an analysis (or asked for 'detailed' / 'all the answers') must hold what the analysis said. Empty when it does, or when the
    person chose the condensed (Summary) form."""
    source, detail = _source_for(user_id, conversation_id, rep)
    if not source or detail == "summary" or _words(source) < 80:
        return []
    f = fidelity(source, rep)
    if f["coverage"] >= COVERAGE_MIN and f["words_ratio"] >= WORDS_MIN:
        return []
    miss = f["missing"]
    lines = ["FIDELITY: the document holds %.0f%% of the analysis' numbers, identifiers and headings and %.0f%% of its words (the Detailed setting needs at least %.0f%% and %.0f%%); "
             "it is thinner than the answer it renders. Add what is missing before you build, do not summarise." % (f["coverage"] * 100, f["words_ratio"] * 100, COVERAGE_MIN * 100, WORDS_MIN * 100)]
    if miss["headings"]:
        lines.append("Sections/headings missing: " + "; ".join(miss["headings"][:12]))
    if miss["identifiers"]:
        lines.append("Identifiers missing: " + ", ".join(miss["identifiers"][:25]))
    if miss["numbers"]:
        lines.append("Numbers missing: " + ", ".join(miss["numbers"][:30]))
    lines.append("Fastest fix: report_from_answer() builds the document from the answer itself (tables, labels, SQL, lineage, queries) without rewriting.")
    return [" ".join(lines)]
