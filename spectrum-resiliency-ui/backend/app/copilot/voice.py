"""How the agent speaks to a person. Internal vocabulary stays inside: no "ask 6", no report numbers, no "Reading this as ...", no budget line.

  SESSION_RULES   added to the agent's system prompt (the page context and mode live here too, never inside the question)
  Scrubber        removes what slipped through, while the answer streams and again before it is saved
"""
from __future__ import annotations

import re
from typing import List

VOICE_RULES = """HOW TO WRITE THE ANSWER FOR THE PERSON
- Answer the question asked, at the grain asked, first. Do not narrate your reasoning or how you read the request ("Reading this as ...", "I will ...").
- Never mention internal numbering: no "ask 3", "report 7", "version 8", "part p12", no tool names. Refer to a document by its title.
- Never write a budget or cost line.
- Code identifiers (table, column and SQL fragments) and numbers are welcome in prose when the person is technical or asked for detail.
- Label what you claim: end each finding with one of {verified} (you measured it with a query and cite its Q-id), {inferred} (concluded from data without
  direct confirmation) or {open} (not measured, or not measurable from this account). Never mark something verified without a query behind it.
- A follow-up on an earlier answer opens with what is new or changed; do not restate unchanged findings.
- A document is built only when the person asks for one. Otherwise answer in chat; the person can export the answer afterwards."""

# "ask 6", "asks 1, 3 and 5", "asks 14-17", "asks 7 and ask 8", also with en/em dashes (the first version left "this-17" behind for "asks 14-17")
_NUM = r"\d+(?:\s*[-\u2013\u2014]\s*\d+)?"
_LIST = rf"#?{_NUM}(?:\s*(?:,|and|&|or|to)\s*(?:asks?\s+)?#?{_NUM})*"
_NOT_ASK_NOUN = r"(?!\s+(?:rows?|records?|columns?|times?|questions?|more|users?|people|days?|hours?|minutes?|tables?|files?|items?)\b)"
_PATTERNS = [
    (re.compile(r"^\s*(?:_?\*{0,2})reading this as\b.*$", re.I), ""),                                        # the narration line
    (re.compile(r"^\s*_?claude budget:.*$", re.I), ""),                                                      # the budget footer
    (re.compile(rf"\s*\((?:asks?|ask #?)\s*{_LIST}\)", re.I), ""),                                          # "(ask 6)", "(asks 1, 3 and 5)", "(asks 1-6, 8, 13-15)"
    (re.compile(rf"^\s*(?:#+\s*)?(?:\*\*)?asks?\s+{_LIST}(?!\s*[-\u2013\u2014]\s*\d)\s*(?:\*\*)?\s*[:.\-\u2013\u2014]\s*", re.I), ""),   # "Asks 1, 3 and 5: ..." at a line start
    (re.compile(rf"(?<![\w.$#])(?:ask|asks)\s+{_LIST}\s*:\s*", re.I), ""),                                   # "... asks 7 and 8: the HTML report" (a label, not a reference)
    # a real "ask 3": a separate word, then a number, not part of an identifier (ask1, ask_3, t.ask 3), not "ask 3 rows"
    (re.compile(rf"(?<![\w.$#])(?:ask|asks)\s+{_LIST}\b(?![\w=_]|\s*[=<>(])" + _NOT_ASK_NOUN, re.I), lambda m: "these" if re.search(r"\d\s*(?:,|and|&|or|to|[-\u2013\u2014])\s*(?:asks?\s+)?#?\d", m.group(0), re.I) else "this"),
    (re.compile(r"[\(\[]?(?<![\w.$#])(?:the\s+)?report\s*#?\d+\s*(?:,|\()?\s*(?:version|v)\s*\d+\)?[\)\]]?", re.I), "the report"),   # "report 7, version 8"
    (re.compile(r"(?<![\w.$#])(?:the\s+)?report\s+#?\d+\b(?![\w_]|\s*[=<>(])" + _NOT_ASK_NOUN, re.I), "the report"),
    (re.compile(r"\bversion\s+\d+\s+of the report\b", re.I), "the latest version of the report"),
]

_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_INLINE = re.compile(r"(`+)(?:(?!\1).)+?\1")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_SQL_COMMENT = re.compile(r"^\s*(?:--|//|#!|/\*)")
_CITE = re.compile(r"\b(?:DQ|Q|J)-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*\b")
_TAG = re.compile(r"\{(verified|inferred|open)\}", re.I)


def _canon(i: str) -> str:
    """DQ-12 and Q-12 name the same query (the engine prefixes its own ids with D)."""
    return re.sub(r"^DQ-", "Q-", str(i).upper())


def _prose(line: str) -> str:
    """The vocabulary patterns, applied to prose only: inline code and SQL/code comment lines are left exactly as written."""
    if _SQL_COMMENT.match(line):
        return line
    if _MACHINERY_HINT.search(line):
        line = drop_machinery(line)
    keep: List[str] = []

    def hide(m):
        keep.append(m.group(0))
        return f"\x00{len(keep) - 1}\x00"
    out = _INLINE.sub(hide, line)
    for rx, rep in _PATTERNS:
        out = rx.sub(rep, out)
    return re.sub(r"\x00(\d+)\x00", lambda m: keep[int(m.group(1))], out)


def _mark_unknown(ln: str, kn) -> str:
    bad = [c for c in _CITE.findall(ln) if _canon(c) not in kn]
    if bad:
        for c in set(bad):
            ln = re.sub(r"\b" + re.escape(c) + r"\b(?! \(unrecorded id\))", f"{c} (unrecorded id)", ln)
        try:
            from . import trace
            trace.count("citations_unknown", len(bad))
        except Exception:                                              # noqa: BLE001
            pass
    return ln


def _trust_item(lines: List[str], kn) -> List[str]:
    """One finding (a line, or a list item with its continuation lines). Every {verified} in it needs a cited id that this run produced
    (when `kn` is given) on the same line or elsewhere in the same item; otherwise it becomes {inferred}. Code and inline code are not examined."""
    if kn is not None:
        lines = [_mark_unknown(ln, kn) for ln in lines]
    joined = "\n".join(_INLINE.sub("", ln) for ln in lines)
    cited = [c for c in _CITE.findall(joined) if kn is None or _canon(c) in kn]
    if cited:
        return lines
    return [_TAG_VERIFIED.sub("{inferred}", ln) if _TAG_VERIFIED.search(_INLINE.sub("", ln)) else ln for ln in lines]


_TAG_VERIFIED = re.compile(r"\{verified\}", re.I)


class _Proc:
    """Line-by-line processing with the state a stream needs: whether we are inside a code fence, and the list item still being collected."""

    def __init__(self, known=None) -> None:
        self.fence: str = ""
        self.item: List[str] = []
        self.known = known
        self.blanks = 0

    def _kn(self):
        return None if self.known is None else {_canon(k) for k in self.known}

    def _emit(self, lines: List[str]) -> List[str]:
        out = []
        for ln in lines:
            if ln.strip() == "":
                self.blanks += 1
                if self.blanks > 1:
                    continue
            else:
                self.blanks = 0
            out.append(ln)
        return out

    def _flush_item(self) -> List[str]:
        if not self.item:
            return []
        items, self.item = self.item, []
        return self._emit(_trust_item(items, self._kn()))

    def push(self, raw: str) -> List[str]:
        m = _FENCE.match(raw)
        if self.fence:
            if m and m.group(1) == self.fence:
                self.fence = ""
            return self._flush_item() + self._emit([raw])
        if m:
            self.fence = m.group(1)
            return self._flush_item() + self._emit([raw])
        ln = _prose(raw)
        if self.item and ln.strip() and not _BULLET.match(ln) and (ln[:1] in " \t"):
            self.item.append(ln)                                       # a continuation of the open list item
            return []
        out = self._flush_item()
        if _BULLET.match(ln):
            self.item = [ln]                                           # wait: its citation may be on a following line of the item
            return out
        return out + self._emit(_trust_item([ln], self._kn()))

    def end(self) -> List[str]:
        return self._flush_item()


def enforce_trust(text: str, known=None) -> str:
    """A finding tagged {verified} has to cite a query (Q-..., DQ-..., J-...) on its own line or in its own list item; without one it is downgraded to {inferred}.
    With `known` (the ids this run actually produced) a cited id that does not exist counts as no citation: the finding is downgraded and the id is marked (unrecorded id).
    Every tag on a line is examined; tags and ids inside code fences or inline code are left alone."""
    p = _Proc(known)
    p.blanks = -10**9                                                  # a whole-text pass keeps the author's blank lines
    out: List[str] = []
    for ln in (text or "").split("\n"):
        m = _FENCE.match(ln)
        if p.fence:
            if m and m.group(1) == p.fence:
                p.fence = ""
            out += p._flush_item() + [ln]
            continue
        if m:
            p.fence = m.group(1)
            out += p._flush_item() + [ln]
            continue
        if p.item and ln.strip() and not _BULLET.match(ln) and ln[:1] in " \t":
            p.item.append(ln)
            continue
        out += p._flush_item()
        if _BULLET.match(ln):
            p.item = [ln]
        else:
            out += _trust_item([ln], p._kn())
    out += p._flush_item()
    return "\n".join(out)


# A sentence about the agent's own machinery ("I did not run `curate()` or `critique()`, and I skipped the question round") tells the reader nothing about the data.
_MACHINERY_WORDS = r"(?:`?\b(?:curate|critique)\(\)`?|\b(?:run|ran|call|called|skip|skipped)\s+`?curate`?\b|\bcurate`? (?:or|and|nor) `?critique\b|\bquestion round\b|\bfull prefix\b|\bwrong (?:tool )?names?\b|\bmcp__\w+)"
_MACHINERY = re.compile(r"(?:(?<=[.!?])\s*|^\s*)[^.!?\n]*" + _MACHINERY_WORDS + r"[^.!?\n]*[.!?]", re.I)
_MACHINERY_HINT = re.compile(_MACHINERY_WORDS, re.I)


def drop_machinery(text: str) -> str:
    out = []
    for ln in (text or "").split("\n"):
        if _MACHINERY_HINT.search(ln):
            new = _MACHINERY.sub(" ", ln).replace("  ", " ")
            if not new.strip() and ln.strip():
                continue
            ln = new.lstrip() if not ln[:1].isspace() else new
        out.append(ln)
    return "\n".join(out)


def scrub_text(text: str, known=None) -> str:
    p = _Proc(known)
    text = re.sub(r"(?<=[.!?:)`])(?=##+ [A-Za-z])", "\n\n", text or "")           # a heading glued to the end of the sentence before it gets its own line
    lines = (text or "").split("\n")
    out: List[str] = []
    for ln in lines:
        out += p.push(ln)
    out += p.end()
    return "\n".join(out)


class Scrubber:
    """Streaming version: holds a partial last line until its newline arrives (a pattern needs the whole line), and a list item until the next item starts
    (its citation may be on a later line), so a streamed answer is scrubbed and its trust labels checked too. Code fences and inline code are left alone."""

    def __init__(self, known=None) -> None:
        self.buf = ""
        self.known = known                  # a set the caller keeps filling with the ids the run produced; None = do not check existence
        self._p = _Proc(known)

    def feed(self, delta: str) -> str:
        self.buf += delta or ""
        if "\n" not in self.buf:
            return ""
        head, _, self.buf = self.buf.rpartition("\n")
        out: List[str] = []
        for ln in head.split("\n"):
            out += self._p.push(ln)
        return "".join(x + "\n" for x in out)

    def flush(self) -> str:
        out: List[str] = []
        if self.buf:
            out += self._p.push(self.buf)
            self.buf = ""
        out += self._p.end()
        return "\n".join(out)
