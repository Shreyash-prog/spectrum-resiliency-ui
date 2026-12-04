"""
The document contract and the feedback loop.

A planned document IS a report model (app/report.py: title, sections with blocks, theme, citations, builds) plus the
v5.8 planning fields: kind, audience, purpose, formats (what to build by default), structure (the template the sections
follow and where it came from), a brief per section (what the section should say), version + history.

apply_ops() is the single entry for every change a user asks after the first build ("rename the second section",
"move the method after the findings", "put the logo in the header", "use the colours of this image", "follow the
structure of the attached template", "add a conclusion", "go back to version 2"). Each call is a new version; old
versions stay on disk (report.load(version=N)).
"""
from __future__ import annotations

import copy
import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from .. import report
from ..report import ReportError, find_section

OPS = ("set", "set_theme", "brand", "apply_structure", "add_section", "remove_section", "rename_section", "move_section", "set_brief",
       "write_section", "add_block", "update_block", "remove_block", "move_block", "set_outputs", "revert")
KINDS = ("report", "memo", "brief", "runbook", "spec", "data_dictionary", "release_notes", "test_plan", "readme", "proposal", "postmortem", "minutes", "faq", "other")
FORMATS = ("pdf", "docx", "md", "html", "xlsx")
MAX_FORMATS = 5


def _formats(v: Any) -> List[str]:
    if isinstance(v, str):
        v = re.split(r"[,\s]+", v.strip().strip("[]").replace('"', "").replace("'", ""))
    out: List[str] = []
    for f in v or []:
        f = str(f).lower().strip(". ")
        f = {"doc": "docx", "word": "docx", "excel": "xlsx", "markdown": "md", "htm": "html", "web": "html"}.get(f, f)
        if f in FORMATS and f not in out:
            out.append(f)
    return out[:MAX_FORMATS]


def _ops_list(ops: Any) -> List[Dict[str, Any]]:
    if isinstance(ops, str):
        try:
            ops = json.loads(ops)
        except json.JSONDecodeError as exc:
            raise ReportError(f"ops is not valid JSON: {exc}")
    if isinstance(ops, dict):
        ops = [ops]
    if not isinstance(ops, list) or not ops:
        raise ReportError('ops must be a JSON list of operations, e.g. [{"op": "rename_section", "section": "s2", "title": "Findings"}]')
    return [o for o in ops[:40] if isinstance(o, dict)]


def _find_block(rep: Dict[str, Any], block_id: Any) -> Tuple[Dict[str, Any], int]:
    key = str(block_id or "").strip()
    for sec in rep["sections"]:
        for i, b in enumerate(sec["blocks"]):
            if b.get("id") == key:
                return sec, i
    raise ReportError(f"No block {block_id!r}; block ids come from get_document / add_* results")


def _norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(t or "").lower()).strip()


def _match_section(rep: Dict[str, Any], title: str) -> Optional[Dict[str, Any]]:
    """The existing section whose title is the same / contains / is contained in the wanted title."""
    want = _norm_title(title)
    if not want:
        return None
    for s in rep["sections"]:
        if _norm_title(s["title"]) == want:
            return s
    for s in rep["sections"]:
        have = _norm_title(s["title"])
        if have and (have in want or want in have) and min(len(have), len(want)) >= 4:
            return s
    return None


def apply_ops(user_id: int, conversation_id: int, report_id: int, ops: Any, change: str = "") -> Tuple[Dict[str, Any], List[str]]:
    rep = report.load(user_id, conversation_id, report_id)
    before = copy.deepcopy(rep)
    notes: List[str] = []
    applied = 0
    failed: List[str] = []
    for i, op in enumerate(_ops_list(ops), 1):
        name = str(op.get("op") or op.get("action") or op.get("type") or "").lower()
        name, op = _alias_op(name, op)
        snap = copy.deepcopy(rep)
        try:
            if name not in OPS:
                raise ReportError(f"unknown op {name!r}; ops: {', '.join(OPS)}")
            notes.append(_apply_one(user_id, conversation_id, rep, name, op))
            applied += 1
        except (ReportError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:    # one bad op must not discard the good ones
            rep.clear()
            rep.update(snap)
            msg = f"op {i} ({name or '?'}) not applied: {str(exc)[:400]}"
            failed.append(msg)
            notes.append("FAILED " + msg)
    if not applied:
        raise ReportError("no operation could be applied. " + " | ".join(failed))
    if not rep["sections"]:
        raise ReportError("the document would have no sections left; keep at least one")
    rep["status"] = "DRAFT"
    report.save(user_id, conversation_id, rep, (change or "; ".join(notes))[:300])
    if rep["title"] != before["title"]:
        report._db_update(report_id, title=rep["title"])
    return rep, notes


# Names a model plausibly uses for an op: add_diagram / add_chart / add_code / add_table / add_kpis / add_image are add_block with a type; add_text / append are write_section
_OP_ALIASES = {"add_diagram": "diagram", "add_chart": "chart", "add_code": "code", "add_table": "table", "add_kpis": "kpis", "add_image": "image", "add_markdown": "markdown"}


def _alias_op(name: str, op: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    if name in _OP_ALIASES:
        op = dict(op)
        blk = op.get("block") if isinstance(op.get("block"), (dict, str)) else None
        if isinstance(blk, dict):
            op["block"] = {**blk, "type": blk.get("type") or _OP_ALIASES[name]}
        elif blk is None:
            op.setdefault("type", _OP_ALIASES[name])
        return "add_block", op
    if name in ("add_text", "append_text", "append", "write", "set_text"):
        return "write_section", op
    if name in ("rename", "retitle"):
        return "rename_section", op
    return name, op


def _apply_one(user_id: int, conversation_id: int, rep: Dict[str, Any], name: str, op: Dict[str, Any]) -> str:
    if name == "set":
        done = []
        for k, n in (("title", 200), ("subtitle", 300), ("audience", 200), ("purpose", 300), ("author", 120), ("notes", 2000)):
            if op.get(k) is not None:
                rep[k] = str(op[k]).strip()[:n]; done.append(k)
        if op.get("kind"):
            rep["kind"] = str(op["kind"]).lower() if str(op["kind"]).lower() in KINDS else "other"; done.append("kind")
        return "set " + ", ".join(done) if done else "nothing to set"
    if name == "set_theme":
        raw = op.get("theme") if isinstance(op.get("theme"), (dict, str)) else {k: v for k, v in op.items() if k != "op"}
        rep["theme"] = report._theme_for(user_id, conversation_id, raw, rep.get("theme"))
        return "theme: " + ", ".join(k for k in (raw.keys() if isinstance(raw, dict) else ["preset"]))
    if name == "brand":
        return _brand(user_id, conversation_id, rep, op)
    if name == "apply_structure":
        return _apply_structure(rep, op)
    if name == "add_section":
        if len(rep["sections"]) >= report.MAX_SECTIONS:
            raise ReportError(f"At most {report.MAX_SECTIONS} sections")
        n = 1 + max([int(s["id"][1:]) for s in rep["sections"] if s["id"][1:].isdigit()] or [0])
        sec = {"id": f"s{n}", "title": str(op.get("title") or "").strip()[:120] or f"Section {n}", "blocks": []}
        if op.get("brief"):
            sec["brief"] = str(op["brief"])[:600]
        if op.get("after"):
            rep["sections"].insert(rep["sections"].index(find_section(rep, op["after"])) + 1, sec)
        elif op.get("before"):
            rep["sections"].insert(rep["sections"].index(find_section(rep, op["before"])), sec)
        elif op.get("position") is not None:
            rep["sections"].insert(max(0, min(int(op["position"]) - 1, len(rep["sections"]))), sec)
        else:
            rep["sections"].append(sec)
        return f"added section {sec['id']} \"{sec['title']}\""
    if name == "remove_section":
        sec = find_section(rep, op.get("section") or op.get("id") or op.get("title"))
        if len(rep["sections"]) == 1:
            raise ReportError("cannot remove the only section")
        rep["sections"].remove(sec)
        if sec["blocks"] and not op.get("drop_content"):
            target = find_section(rep, op["move_blocks_to"]) if op.get("move_blocks_to") else rep["sections"][0]
            target["blocks"] = (target["blocks"] + sec["blocks"])[: report.MAX_BLOCKS_PER_SECTION]
            return f"removed section \"{sec['title']}\" (its {len(sec['blocks'])} blocks moved to \"{target['title']}\")"
        return f"removed section \"{sec['title']}\""
    if name == "rename_section":
        sec = find_section(rep, op.get("section") or op.get("id"))
        old = sec["title"]
        sec["title"] = str(op.get("title") or "").strip()[:120] or old
        return f"renamed \"{old}\" -> \"{sec['title']}\""
    if name == "set_brief":
        sec = find_section(rep, op.get("section") or op.get("id"))
        sec["brief"] = str(op.get("brief") or "")[:600]
        return f"brief set for \"{sec['title']}\""
    if name == "move_section":
        sec = find_section(rep, op.get("section") or op.get("id"))
        rep["sections"].remove(sec)
        if op.get("after"):
            rep["sections"].insert(rep["sections"].index(find_section(rep, op["after"])) + 1, sec)
        elif op.get("before"):
            rep["sections"].insert(rep["sections"].index(find_section(rep, op["before"])), sec)
        else:
            to = op.get("to") or op.get("position") or 1
            to = len(rep["sections"]) + 1 if str(to).lower() in ("end", "last") else int(to)
            rep["sections"].insert(max(0, min(to - 1, len(rep["sections"]))), sec)
        return f"moved \"{sec['title']}\" to position {rep['sections'].index(sec) + 1}"
    if name == "write_section":
        sec = find_section(rep, op.get("section") or op.get("id"))
        text = str(op.get("markdown") or op.get("text") or "").strip()
        if not text:
            raise ReportError("write_section needs markdown text")
        blk = report._validate_block(user_id, conversation_id, {"type": "markdown", "text": text})
        parts = report.expand_blocks(blk)                       # tables and mermaid fences in the text become real blocks
        if op.get("replace", True):
            sec["blocks"] = [b for b in sec["blocks"] if b["type"] != "markdown"]
        at = 0 if op.get("replace", True) and op.get("first", True) else len(sec["blocks"])
        for n, part in enumerate(parts):
            part["id"] = _block_id(sec)
            sec["blocks"].insert(at + n, part)
        sec["status"] = "written"
        return f"wrote \"{sec['title']}\" ({len(text)} chars)"
    if name == "add_block":
        sec = find_section(rep, op.get("section"))
        block = op.get("block") or {k: v for k, v in op.items() if k not in ("op", "action", "section", "after", "before")}
        blk = report._validate_block(user_id, conversation_id, block)
        if len(sec["blocks"]) >= report.MAX_BLOCKS_PER_SECTION:
            raise ReportError(f"Section {sec['id']} already has {report.MAX_BLOCKS_PER_SECTION} blocks")
        blk["id"] = _block_id(sec)
        idx = len(sec["blocks"])
        if op.get("after"):
            idx = _find_block(rep, op["after"])[1] + 1
        elif op.get("before"):
            idx = _find_block(rep, op["before"])[1]
        sec["blocks"].insert(idx, blk)
        return f"added {blk['type']} {blk['id']} to \"{sec['title']}\""
    if name == "update_block":
        sec, i = _find_block(rep, op.get("id") or op.get("block_id"))
        b = sec["blocks"][i]
        patch = op.get("patch") if isinstance(op.get("patch"), dict) else {k: v for k, v in op.items() if k not in ("op", "id", "block_id")}
        merged = {**b, **patch}
        if "spec_patch" in patch and b["type"] == "chart":
            sp = dict(b["spec"]); sp.update(patch["spec_patch"] if isinstance(patch["spec_patch"], dict) else json.loads(patch["spec_patch"]))
            merged["spec"] = sp
            merged.pop("spec_patch", None)
        new = report._validate_block(user_id, conversation_id, merged)
        new["id"] = b["id"]
        sec["blocks"][i] = new
        return f"updated {b['type']} {b['id']} (" + ", ".join(k for k in patch.keys()) + ")"
    if name == "remove_block":
        sec, i = _find_block(rep, op.get("id") or op.get("block_id"))
        b = sec["blocks"].pop(i)
        return f"removed {b['type']} {b['id']} from \"{sec['title']}\""
    if name == "move_block":
        sec, i = _find_block(rep, op.get("id") or op.get("block_id"))
        b = sec["blocks"].pop(i)
        target = find_section(rep, op["section"]) if op.get("section") else sec
        idx = len(target["blocks"])
        if op.get("after"):
            idx = _find_block(rep, op["after"])[1] + 1
        elif op.get("before"):
            idx = _find_block(rep, op["before"])[1]
        elif op.get("to") is not None:
            idx = max(0, min(int(op["to"]) - 1, len(target["blocks"])))
        target["blocks"].insert(idx, b)
        return f"moved {b['type']} {b['id']} to \"{target['title']}\" position {idx + 1}"
    if name == "set_outputs":
        fm = _formats(op.get("formats"))
        if fm:
            rep["formats"] = fm
        if op.get("file_name"):
            rep["file_name"] = re.sub(r"[^\w.-]+", "_", str(op["file_name"]))[:80]
        return "outputs: " + ", ".join(rep.get("formats") or []) + (f" as {rep['file_name']}" if rep.get("file_name") else "")
    if name == "revert":
        v = int(op.get("version") or 0)
        if not v:
            raise ReportError("revert needs a version number (see history in get_document)")
        old = report.load(user_id, conversation_id, rep["report_id"], v)
        for k in ("title", "subtitle", "audience", "purpose", "sections", "theme", "citations", "kind", "formats", "structure"):
            if k in old:
                rep[k] = old[k]
            elif k in rep and k not in ("sections", "title"):
                rep.pop(k, None)
        return f"reverted to version {v}"
    raise ReportError(f"unknown op {name}")


def _block_id(sec: Dict[str, Any]) -> str:
    return f"b{int(time.time() * 1000) % 100000000}{len(sec['blocks'])}"


def _brand(user_id: int, conversation_id: int, rep: Dict[str, Any], op: Dict[str, Any]) -> str:
    """{"op": "brand", "sources": "doc:3[,doc:4]", "use": "palette,watermark,header,footer,heading,cover,logo", ...positions}"""
    sources = op.get("sources") or op.get("source") or []
    if isinstance(sources, str):
        sources = [x.strip() for x in sources.replace(";", ",").split(",") if x.strip()]
    sources = [f"file:{s}" if str(s).isdigit() else str(s) for s in sources][:6]
    if not sources:
        raise ReportError("brand needs sources (doc:<id> uploaded image or file:<id>)")
    uses = [u.strip().lower() for u in str(op.get("use") or "palette").replace(";", ",").split(",") if u.strip()]
    raw: Dict[str, Any] = {}
    first = sources[0]
    for u in uses:
        if u in ("palette", "colours", "colors"):
            raw["palette_from"] = sources
        elif u == "watermark":
            raw["watermark"] = {"source": first, "opacity": float(op.get("opacity") or 0.08), "angle": float(op.get("angle") if op.get("angle") is not None else -30), "width_mm": float(op.get("width_mm") or 120)}
        elif u == "header":
            raw["header_image"] = {"source": first, "position": str(op.get("header_position") or "right"), "height_mm": float(op.get("height_mm") or 8)}
        elif u == "footer":
            raw["footer_image"] = {"source": first, "position": str(op.get("footer_position") or "left"), "height_mm": float(op.get("footer_height_mm") or 6)}
        elif u in ("heading", "headings"):
            raw["heading_image"] = {"source": first, "height_mm": float(op.get("heading_height_mm") or 7)}
        elif u == "cover":
            raw["cover_image"] = {"source": first, "position": str(op.get("cover_position") or "top"), "width_mm": float(op.get("cover_width_mm") or 90)}
        elif u == "logo":
            raw["logo"] = {"source": first, "position": str(op.get("logo_position") or "both"), "width_mm": float(op.get("logo_width_mm") or 28)}
        else:
            raise ReportError(f"brand use {u!r} not understood; use: palette, watermark, header, footer, heading, cover, logo")
    rep["theme"] = report._theme_for(user_id, conversation_id, raw, rep.get("theme"))
    return "brand from " + ", ".join(sources) + " (" + ", ".join(uses) + ")"


def _apply_structure(rep: Dict[str, Any], op: Dict[str, Any]) -> str:
    """Re-shape the sections to a template: [{"title", "brief"}] or titles. Existing sections are matched by title
    and kept (content and all) in the template order; template sections not present are added empty with their
    brief; sections outside the template are dropped and their blocks parked in the nearest kept section unless
    drop_content is set."""
    items = op.get("sections") or op.get("structure") or []
    if isinstance(items, str):
        try:
            items = json.loads(items) if items.strip().startswith("[") else [x.strip() for x in re.split(r"[,\n;]+", items) if x.strip()]
        except json.JSONDecodeError:
            raise ReportError("sections is not valid JSON")
    if not isinstance(items, list) or not items:
        raise ReportError("apply_structure needs sections: a JSON list of titles or {title, brief}")
    wanted = []
    for it in items[: report.MAX_SECTIONS]:
        title = str(it.get("title") if isinstance(it, dict) else it).strip()[:120]
        if title:
            wanted.append({"title": title, "brief": str(it.get("brief") or "")[:600] if isinstance(it, dict) else ""})
    used: List[str] = []
    new_secs: List[Dict[str, Any]] = []
    next_n = 1 + max([int(s["id"][1:]) for s in rep["sections"] if s["id"][1:].isdigit()] or [0])
    for w in wanted:
        hit = _match_section(rep, w["title"])
        if hit and hit["id"] not in used:
            used.append(hit["id"])
            hit["title"] = w["title"] if op.get("rename", True) else hit["title"]
            if w["brief"]:
                hit["brief"] = w["brief"]
            new_secs.append(hit)
        else:
            sec = {"id": f"s{next_n}", "title": w["title"], "blocks": []}
            next_n += 1
            if w["brief"]:
                sec["brief"] = w["brief"]
            new_secs.append(sec)
    dropped = [s for s in rep["sections"] if s["id"] not in used]
    parked = 0
    if dropped and not op.get("drop_content"):
        for s in dropped:
            if s["blocks"]:
                target = new_secs[-1] if not any(x["blocks"] for x in new_secs) else next((x for x in new_secs if not x["blocks"]), new_secs[-1])
                target["blocks"] = (target["blocks"] + s["blocks"])[: report.MAX_BLOCKS_PER_SECTION]
                parked += len(s["blocks"])
    rep["sections"] = new_secs
    rep["structure"] = {"source": str(op.get("source") or "request")[:40], "sections": [w["title"] for w in wanted], "applied_at": time.time()}
    return f"structure applied: {len(new_secs)} sections ({len(used)} kept, {len(new_secs) - len(used)} new, {len(dropped)} dropped" + (f", {parked} blocks parked" if parked else "") + ")"


def outline(rep: Dict[str, Any]) -> Dict[str, Any]:
    """The report outline plus the document-studio view: briefs, structure, formats, brand, versions."""
    o = report.outline(rep)
    th = rep.get("theme") or {}
    o["brand"] = {k: th.get(k) for k in ("palette_from", "logo", "watermark", "cover_image", "header_image", "footer_image", "heading_image") if th.get(k)}
    o["structure"] = rep.get("structure")
    o["purpose"] = rep.get("purpose", "")
    o["planning"] = rep.get("planning")
    o["sections"] = [{**s, "status": next((x.get("status") for x in rep["sections"] if x["id"] == s["id"]), None)} for s in o["sections"]]
    o["last_handoff"] = (rep.get("handoffs") or [None])[-1]
    o["usage"] = ("write_section / add_table / add_chart / add_kpis / add_diagram / add_code / add_image fill sections; update_document(ops) changes anything "
                  "(sections, blocks, structure, theme, brand, outputs; revert to a version); build_document renders the formats and checks the files.")
    return o
