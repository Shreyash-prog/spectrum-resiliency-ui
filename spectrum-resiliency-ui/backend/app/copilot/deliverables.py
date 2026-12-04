"""Which files of a run are deliverables (shown as download cards) and which were only steps on the way.

A real run showed a card for 'probe.xlsx' (the agent's own test of the file tool) next to the real report. The rules, the same for every engine:

  is_probe(name)                  the name says it is a trial: probe, test, tmp, temp, scratch, dummy, debug, try, check (as a whole word of the name)
  hidden_cards(cards, answer)     the cards NOT to show, each with the reason:
                                    - a probe-named file the final answer does not name;
                                    - a file superseded in the same run: the answer names a later file of the same format and does not name this one.
                                  A file the final answer names is always shown. A rebuild under the same name already replaces the earlier card
                                  (app/daa_bridge/engine.py, one card per file name).
  origin_note(card)               who made the file, for the card's subtitle: 'built by the agent' (a tool call) or 'made from this answer' (the export).

Pure: no I/O. The cards are the chat's file cards ({report_id, title, format, ...}) in the order they were created.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

_PROBE = re.compile(r"(?:^|[\s_\-.()\[\]])(?:probe|test|tests|testing|tmp|temp|scratch|dummy|debug|try|trial|check)(?=$|[\s_\-.()\[\]\d])", re.I)
_EXT = re.compile(r"\.[A-Za-z0-9]{1,5}$")
AGENT, EXPORT = "agent", "export"


def stem(name: Any) -> str:
    return _EXT.sub("", str(name or "").strip())


def is_probe(name: Any) -> bool:
    """True when the file's name marks it as a trial (probe.xlsx, test_export.csv, tmp-2.pdf, scratch.xlsx). 'Contest results.xlsx' and
    'Latest.xlsx' are not: the word must stand on its own in the name."""
    return bool(_PROBE.search(stem(name)))


def named_in(answer: str, name: Any) -> bool:
    """The final answer names this file (with or without its extension; spaces, underscores and dashes are the same thing)."""
    def norm(s: str) -> str:
        return re.sub(r"[\s_\-]+", " ", s.lower()).strip()
    a, full, st = norm(answer or ""), norm(str(name or "")), norm(stem(name))
    if not full:
        return False
    if full in a:
        return True
    return len(st) >= 4 and bool(re.search(r"(?<![a-z0-9])" + re.escape(st) + r"(?![a-z0-9])", a))


def hidden_cards(cards: List[Dict[str, Any]], answer: str) -> List[Dict[str, str]]:
    """[{report_id, title, why}] for the cards of this run that are not deliverables. Never hides a file the answer names."""
    out: List[Dict[str, str]] = []
    named = [bool(named_in(answer, c.get("title"))) for c in cards]
    for i, c in enumerate(cards):
        if named[i] or not c.get("report_id"):
            continue
        fmt = str(c.get("format") or "").lower()
        if is_probe(c.get("title")):
            out.append({"report_id": str(c["report_id"]), "title": str(c.get("title") or ""), "why": "a trial file the answer does not mention"})
        elif any(named[j] and str(cards[j].get("format") or "").lower() == fmt for j in range(i + 1, len(cards))):
            out.append({"report_id": str(c["report_id"]), "title": str(c.get("title") or ""), "why": "superseded by a later file of this run"})
    return out


def origin_note(card: Dict[str, Any]) -> str:
    return "made from this answer" if str((card or {}).get("origin") or AGENT) == EXPORT else "built by the agent"
