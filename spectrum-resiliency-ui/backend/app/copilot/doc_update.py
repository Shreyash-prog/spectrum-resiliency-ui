"""Update a requirement document on instruction: the answer is a NEW file, the original is never touched, and every edit is listed.

  update_xlsx(data, edits)   cell edits and row edits on a copy; a "Changes" sheet lists each one (sheet, cell, before, after, why)
  update_docx(data, edits)   find/replace and insertions as real tracked changes (w:ins / w:del, author "Insight Agent"), plus a "What changed" table at the top
  plan_edits(...)            an edit that is ambiguous (no match, or several matches and no `occurrence`) is not guessed: the result asks one question

Edits are plain dicts, so the agent can pass them straight from the person's instruction:
  xlsx  {"sheet","cell","value","why"}                                   one cell
        {"sheet","match":{"<header>":"<value>"},"set":{"<header>":"<new>"},"why"}   every row where the header equals the value
  docx  {"find","replace","occurrence"?,"why"}                           replace text (occurrence 1-based when the text appears more than once)
        {"after","insert","why"}                                         a new paragraph after the paragraph containing `after`
        {"find","delete":true,"why"}                                     delete text
"""
from __future__ import annotations

import copy
import datetime as dt
import io
import re
import zipfile
from typing import Any, Dict, List, Optional, Tuple

AUTHOR = "Insight Agent"
MAX_EDITS = 200


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _need(question: str, detail: Any = None) -> Dict[str, Any]:
    return {"ok": False, "needs_clarification": question, "detail": detail, "changes": [], "data": None}


# ------------------------------------------------------------------------------------------------------ xlsx
def update_xlsx(data: bytes, edits: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Edit a copy of a workbook. Original bytes are only read. Returns {ok, data, changes, summary} or {needs_clarification}."""
    from openpyxl import load_workbook
    from openpyxl.styles import Font, PatternFill
    if not edits:
        return _need("What should change? Give me the cell or the row and the new wording.")
    if len(edits) > MAX_EDITS:
        return _need(f"That is {len(edits)} edits; give me at most {MAX_EDITS} at a time.")
    wb = load_workbook(io.BytesIO(data))                              # keeps formatting; formulas stay formulas
    changes: List[Dict[str, Any]] = []
    mark = PatternFill("solid", fgColor="FFF2CC")
    for n, e in enumerate(edits, 1):
        sheet = e.get("sheet")
        if sheet not in wb.sheetnames:
            if sheet is None and len(wb.sheetnames) == 1:
                sheet = wb.sheetnames[0]
            else:
                return _need(f"Edit {n}: which sheet? The workbook has {', '.join(wb.sheetnames)}.", wb.sheetnames)
        ws = wb[sheet]
        why = str(e.get("why") or "")[:200]
        if e.get("cell"):
            cell = ws[str(e["cell"]).upper()]
            before = cell.value
            cell.value = e.get("value")
            cell.fill = mark
            changes.append({"n": len(changes) + 1, "sheet": sheet, "cell": cell.coordinate, "before": before, "after": e.get("value"), "why": why})
            continue
        match, setv = e.get("match") or {}, e.get("set") or {}
        if not match or not setv:
            return _need(f"Edit {n}: give either a cell (like B7) or a match (header and value) with the new values.")
        header_row, cols = _find_header(ws, list(match) + list(setv))
        if header_row is None:
            return _need(f"Edit {n}: I could not find a header row with {', '.join(list(match) + list(setv))} on {sheet}.", [c.value for c in ws[1]])
        rows = [r for r in range(header_row + 1, ws.max_row + 1)
                if all(_same(ws.cell(r, cols[h]).value, v) for h, v in match.items())]
        if not rows:
            return _need(f"Edit {n}: no row on {sheet} has {', '.join(f'{h} = {v}' for h, v in match.items())}. Which row did you mean?")
        if len(rows) > 1 and not e.get("all_matches"):
            return _need(f"Edit {n}: {len(rows)} rows on {sheet} match {', '.join(f'{h} = {v}' for h, v in match.items())} (rows {', '.join(map(str, rows[:8]))}). Change all of them, or only one?", rows)
        for r in rows:
            for h, v in setv.items():
                c = ws.cell(r, cols[h])
                before = c.value
                c.value = v
                c.fill = mark
                changes.append({"n": len(changes) + 1, "sheet": sheet, "cell": c.coordinate, "before": before, "after": v, "why": why})
    ch = wb.create_sheet("Changes", 0)
    ch.append(["#", "Sheet", "Cell", "Before", "After", "Why"])
    for c in ch[1]:
        c.font = Font(bold=True)
    for c in changes:
        ch.append([c["n"], c["sheet"], c["cell"], _show(c["before"]), _show(c["after"]), c["why"]])
    for col, w in zip("ABCDEF", (5, 18, 8, 40, 40, 40)):
        ch.column_dimensions[col].width = w
    ch.append([])
    ch.append(["", f"{len(changes)} change(s) by {AUTHOR}, {dt.date.today().isoformat()}. Changed cells are shaded yellow. The original workbook is unchanged."])
    out = io.BytesIO()
    wb.save(out)
    return {"ok": True, "data": out.getvalue(), "changes": changes, "summary": _summary(changes), "ext": "xlsx"}


def _norm(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v if v is not None else "")).strip().lower()


def _same(a: Any, b: Any) -> bool:
    return _norm(a) == _norm(b)


def _show(v: Any) -> Any:
    return "" if v is None else v


def _find_header(ws, wanted: List[str]) -> Tuple[Optional[int], Dict[str, int]]:
    for r in range(1, min(ws.max_row, 12) + 1):
        have = {_norm(c.value): c.column for c in ws[r] if c.value is not None}
        if all(_norm(w) in have for w in wanted):
            return r, {w: have[_norm(w)] for w in wanted}
    return None, {}


def _summary(changes: List[Dict[str, Any]]) -> str:
    return f"{len(changes)} change(s)" + ("" if not changes else ": " + "; ".join(f"{c.get('sheet', '')} {c.get('cell', '')}" if c.get("cell") else str(c.get("what", "")) for c in changes[:6]) + (" ..." if len(changes) > 6 else ""))


# ------------------------------------------------------------------------------------------------------ docx
_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _q(tag: str) -> str:
    return f"{{{_W}}}{tag}"


def _para_text(p) -> str:
    return "".join(t.text or "" for t in p.iter(_q("t")))


def update_docx(data: bytes, edits: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Tracked changes on a copy of a Word document. Returns {ok, data, changes, summary} or {needs_clarification}."""
    import docx
    from lxml import etree
    if not edits:
        return _need("What should change? Tell me the text to find and what it should say instead.")
    if len(edits) > MAX_EDITS:
        return _need(f"That is {len(edits)} edits; give me at most {MAX_EDITS} at a time.")
    d = docx.Document(io.BytesIO(data))
    body = d.element.body
    paras = list(body.iter(_q("p")))
    changes: List[Dict[str, Any]] = []
    rid = [9000]

    def mk(tag: str, **attrs):
        el = etree.SubElement(etree.Element("x"), _q(tag))
        for k, v in attrs.items():
            el.set(_q(k), str(v))
        return el

    def run(text: str, rpr, deleted: bool = False):
        r = mk("r")
        if rpr is not None:
            r.append(copy.deepcopy(rpr))
        t = etree.SubElement(r, _q("delText" if deleted else "t"))
        t.text = text
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        return r

    def tracked(kind: str, text: str, rpr):
        rid[0] += 1
        w = mk(kind, id=rid[0], author=AUTHOR, date=_now())
        w.append(run(text, rpr, deleted=(kind == "del")))
        return w

    for n, e in enumerate(edits, 1):
        why = str(e.get("why") or "")[:200]
        if e.get("after") is not None and e.get("insert") is not None:
            hits = [p for p in paras if _norm(e["after"]) and _norm(e["after"]) in _norm(_para_text(p))]
            if not hits:
                return _need(f"Edit {n}: I could not find the paragraph \"{str(e['after'])[:60]}\". Which paragraph should the new text follow?")
            if len(hits) > 1 and not e.get("occurrence"):
                return _need(f"Edit {n}: \"{str(e['after'])[:60]}\" appears in {len(hits)} paragraphs. After the first, or another one (say which)?", [_para_text(h)[:80] for h in hits[:5]])
            p = hits[(int(e.get("occurrence") or 1)) - 1]
            newp = mk("p")
            ppr = p.find(_q("pPr"))
            if ppr is not None:
                newp.append(copy.deepcopy(ppr))
            rpr0 = next(iter(p.iter(_q("rPr"))), None)
            newp.append(tracked("ins", str(e["insert"]), rpr0))
            p.addnext(newp)
            paras.insert(paras.index(p) + 1, newp)
            changes.append({"n": len(changes) + 1, "what": f"inserted a paragraph after \"{str(e['after'])[:50]}\"", "before": "", "after": str(e["insert"]), "why": why})
            continue
        find = e.get("find")
        if not find:
            return _need(f"Edit {n}: give the text to find (and the replacement), or a paragraph to insert after.")
        hits = [(p, m.start()) for p in paras for m in re.finditer(re.escape(str(find)), _para_text(p))]
        if not hits:
            return _need(f"Edit {n}: I could not find \"{str(find)[:60]}\". Is it worded differently in the document?")
        if len(hits) > 1 and not e.get("occurrence") and not e.get("all_matches"):
            ctx = [_para_text(p)[max(0, i - 30): i + len(str(find)) + 30] for p, i in hits[:5]]
            return _need(f"Edit {n}: \"{str(find)[:60]}\" appears {len(hits)} times. Change all of them, or which one (1 to {len(hits)})?", ctx)
        chosen = hits if e.get("all_matches") else [hits[(int(e.get("occurrence") or 1)) - 1]]
        for p, _ in chosen:
            _tracked_replace(p, str(find), None if e.get("delete") else str(e.get("replace", "")), tracked, run)
            changes.append({"n": len(changes) + 1, "what": f"\"{str(find)[:50]}\" " + ("deleted" if e.get("delete") else f"-> \"{str(e.get('replace', ''))[:50]}\""),
                            "before": str(find), "after": "" if e.get("delete") else str(e.get("replace", "")), "why": why})
    _what_changed_table(d, changes)
    out = io.BytesIO()
    d.save(out)
    return {"ok": True, "data": out.getvalue(), "changes": changes, "summary": _summary(changes), "ext": "docx"}


def _tracked_replace(p, find: str, replace: Optional[str], tracked, run) -> None:
    """Rebuild one paragraph as: text before, deleted text, inserted text, text after. The paragraph's first run's formatting is kept."""
    runs = [r for r in p.findall(_q("r"))]
    full = _para_text(p)
    i = full.find(find)
    rpr = next(iter(p.iter(_q("rPr"))), None)
    before, after = full[:i], full[i + len(find):]
    for child in list(p):
        if child.tag != _q("pPr"):
            p.remove(child)
    if before:
        p.append(run(before, rpr))
    p.append(tracked("del", find, rpr))
    if replace:
        p.append(tracked("ins", replace, rpr))
    if after:
        p.append(run(after, rpr))


def _what_changed_table(d, changes: List[Dict[str, Any]]) -> None:
    """A table of the changes, first in the document, so a reader sees what moved before reading it."""
    if not changes:
        return
    head = d.add_paragraph()
    head.add_run("What changed").bold = True
    t = d.add_table(rows=1, cols=4)
    t.style = "Table Grid" if "Table Grid" in [s.name for s in d.styles] else None
    for c, h in zip(t.rows[0].cells, ("#", "Change", "Why", "By")):
        c.text = h
    for c in changes:
        r = t.add_row().cells
        r[0].text, r[1].text, r[2].text, r[3].text = str(c["n"]), str(c.get("what", "")), str(c.get("why", "")), AUTHOR
    note = d.add_paragraph(f"{len(changes)} tracked change(s) follow in the text. Accept or reject them in Word. The original file is unchanged.")
    body = d.element.body
    first = body[0]
    for el in (head._p, t._tbl, note._p):                             # each goes just before the old first element, so the order ends head, table, note
        body.remove(el)
        first.addprevious(el)


# ------------------------------------------------------------------------------------------------------ files
def update(name: str, data: bytes, edits: List[Dict[str, Any]]) -> Dict[str, Any]:
    ext = (name.rsplit(".", 1)[-1] if "." in name else "").lower()
    if ext in ("xlsx", "xlsm"):
        r = update_xlsx(data, edits)
    elif ext == "docx":
        r = update_docx(data, edits)
    else:
        return _need(f"I can update Word (.docx) and Excel (.xlsx) documents; {name!r} is {ext or 'unknown'}. Attach it as .docx or .xlsx, or ask for a rewritten copy as a new document.")
    if r.get("ok"):
        stem = re.sub(r"\.[^.]+$", "", name)
        r["file_name"] = f"{stem}_updated.{r['ext']}"
    return r


def is_untouched(original: bytes, after_call_original: bytes) -> bool:
    return original == after_call_original


def valid_zip(data: bytes) -> bool:
    try:
        return zipfile.ZipFile(io.BytesIO(data)).testzip() is None
    except zipfile.BadZipFile:
        return False
