"""Skills as small markdown files: the format, the checks, and the conversion to and from the skill definition.

The format is documented in docs/skills-md.md. In short:

    ---
    name: Weekly load check
    description: One line saying what the skill is for.
    inputs: table:table, days:number=7        (optional; name[:type][=default], comma separated)
    ---
    ## Rules
    - A rule the agent must keep on every run.
    ## Steps
    1. What to do first. Use {{table}} to place an input.
    2. What to do next.

`parse(text)` returns a definition that `model.validate` accepts (so the store, /slug and the brief work unchanged); `render(definition)` writes it back.
Nothing here runs SQL: a markdown skill carries instructions only, and the agent's own guarded tools still decide what may be read.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

from . import model, params as _params

MAX_BYTES = 20 * 1024
SECRET_PATTERNS: List[Tuple[str, "re.Pattern[str]"]] = [
    ("a password", re.compile(r"\b(pass(?:word|wd)?|pwd)\s*[:=]\s*\S{3,}", re.I)),
    ("an API key or token", re.compile(r"\b(api[_-]?key|secret[_-]?key|access[_-]?key|client[_-]?secret|auth[_-]?token|token)\s*[:=]\s*(?=[A-Za-z0-9_\-./+=]*\d)[A-Za-z0-9_\-./+=]{8,}", re.I)),
    ("a bearer token", re.compile(r"\bbearer\s+[A-Za-z0-9_\-.=]{16,}", re.I)),
    ("an AWS access key", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{12,}\b")),
    ("a private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("a connection string with a password", re.compile(r"\b\w+/[^\s/@]{3,}@[\w.\-]+(?::\d+)?[/\w.\-]*|\b[a-z][a-z0-9+.\-]*://[^\s/:@]+:[^\s/@]+@", re.I)),
    ("a long secret-looking string", re.compile(r"\b(?:sk|pk|ghp|gho|xox[bap])[-_][A-Za-z0-9_\-]{20,}\b")),
]


def _front(text: str) -> Tuple[Dict[str, str], str]:
    m = re.match(r"^﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n(.*))?$", text, re.S)
    if not m:
        raise model.SkillError("a skill file starts with a front matter block: a line of ---, name: and description: lines, then a closing ---")
    meta: Dict[str, str] = {}
    for ln in m.group(1).splitlines():
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        if ":" not in ln:
            raise model.SkillError(f"front matter line {ln.strip()[:40]!r} is not 'key: value'")
        k, v = ln.split(":", 1)
        meta[k.strip().lower()] = v.strip().strip('"').strip("'")
    return meta, (m.group(2) or "")


def check_text(text: str) -> None:
    """Size and content checks that apply to any skill text (upload, paste, API)."""
    if not isinstance(text, str) or not text.strip():
        raise model.SkillError("the skill file is empty")
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise model.SkillError(f"a skill file is at most {MAX_BYTES // 1024} KB")
    if "\x00" in text:
        raise model.SkillError("a skill file is plain text")
    for what, rx in SECRET_PATTERNS:
        if rx.search(text):
            raise model.SkillError(f"the file looks like it contains {what}. Remove it (use an input the person fills in at run time) and try again")


def _inputs(spec: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for part in [p.strip() for p in spec.split(",") if p.strip()]:
        default = None
        if "=" in part:
            part, default = [x.strip() for x in part.split("=", 1)]
        name, _, typ = part.partition(":")
        p: Dict[str, Any] = {"name": name.strip(), "type": (typ.strip().lower() or "text")}
        if default not in (None, ""):
            p["default"] = default
            p["required"] = False
        if p["type"] == "choice":
            raise model.SkillError("an input of type choice cannot be written in the inputs line; use text, number, month, date, table or window")
        out.append(p)
    return out


_ITEM = re.compile(r"^\s*(?:\d+[.)]|[-*+])\s+(.*\S)\s*$")


def _items(block: str) -> List[str]:
    """List items of a block; a line that continues an item (indented, no bullet) is joined to it. A block with no list is one item."""
    items: List[str] = []
    for ln in block.splitlines():
        m = _ITEM.match(ln)
        if m:
            items.append(m.group(1).strip())
        elif ln.strip() and items and ln[:1] in " \t":
            items[-1] += " " + ln.strip()
    if not items and block.strip():
        items = [re.sub(r"\s+", " ", block.strip())]
    return items


def _sections(body: str) -> Dict[str, str]:
    parts = re.split(r"(?m)^#{1,3}[ \t]+(.+?)[ \t]*$", body)
    out = {"": parts[0]}
    for i in range(1, len(parts), 2):
        out[parts[i].strip().lower()] = parts[i + 1]
    return out


def parse(text: str) -> Dict[str, Any]:
    """Markdown text -> a validated skill definition. Raises model.SkillError with a plain sentence."""
    check_text(text)
    meta, body = _front(text)
    name = meta.get("name", "")
    if len(name) < 2:
        raise model.SkillError("front matter needs name: (2 to 120 characters)")
    desc = meta.get("description", "")
    if not desc:
        raise model.SkillError("front matter needs description: (one line saying what the skill is for)")
    secs = _sections(body)
    rules = _items(secs.get("rules", "") or secs.get("rule", ""))
    steps_src = secs.get("steps", "") or secs.get("step", "")
    steps = _items(steps_src) if steps_src.strip() else _items(secs.get("", ""))
    if not steps:
        raise model.SkillError("the body needs a '## Steps' section with at least one step (a numbered or bulleted list)")
    if len(steps) > model.MAX_STEPS:
        raise model.SkillError(f"a skill has at most {model.MAX_STEPS} steps; this one has {len(steps)}")
    if len(rules) > 12:
        raise model.SkillError("a skill has at most 12 rules")
    d = model.new_definition(name, desc)
    d["params"] = _inputs(meta.get("inputs", ""))
    d["steps"] = [{"text": s} for s in steps]
    d["decisions"] = [{"k": f"rule {i + 1}", "v": r} for i, r in enumerate(rules)]
    trig = meta.get("triggers", "")
    if trig:
        d["triggers"] = [t.strip() for t in trig.split(",") if t.strip()]
    d["source"] = "markdown"
    d["markdown"] = text.replace("\r\n", "\n")
    return model.validate(d)


def render(d: Dict[str, Any]) -> str:
    """The markdown for a definition: the original file when the skill came from one, otherwise generated from its fields."""
    if d.get("source") == "markdown" and d.get("markdown"):
        return str(d["markdown"])
    lines = ["---", f"name: {d.get('name', '')}", f"description: {d.get('description', '')}"]
    ins = []
    for p in d.get("params") or []:
        s = f"{p['name']}:{p.get('type', 'text')}"
        if p.get("default") not in (None, ""):
            s += f"={p['default']}"
        ins.append(s)
    if ins:
        lines.append("inputs: " + ", ".join(ins))
    lines += ["---", ""]
    rules = [x for x in d.get("decisions") or [] if str(x.get("k", "")).startswith("rule")]
    if rules:
        lines += ["## Rules"] + [f"- {x['v']}" for x in rules] + [""]
    lines += ["## Steps"] + [f"{i + 1}. {s['text']}" for i, s in enumerate(d.get("steps") or [])]
    return "\n".join(lines) + "\n"
