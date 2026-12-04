"""Report versions: what changed since the last build, so a rebuilt report opens with it."""
from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List


def _h(t: str) -> str:
    return hashlib.sha1((t or "").encode()).hexdigest()[:10]


def snapshot(rep: Dict[str, Any]) -> Dict[str, Any]:
    secs = {}
    for s in rep.get("sections", []):
        blocks = []
        for b in s.get("blocks", []):
            t = b.get("type")
            if t == "markdown":
                blocks.append({"t": t, "h": _h(b.get("text", "")), "nums": re.findall(r"-?\d[\d,]*\.?\d*%?", b.get("text", ""))[:40]})
            elif t == "table":
                blocks.append({"t": t, "h": _h(str(b.get("dataset") or b.get("rows") or "")), "rows": len(b.get("rows") or [])})
            else:
                blocks.append({"t": t, "h": _h(str(b.get("spec") or b.get("code") or b.get("dataset") or ""))})
        secs[str(s.get("id"))] = {"title": s.get("title") or "", "blocks": blocks}
    return {"title": rep.get("title") or "", "sections": secs}


def diff(old: Dict[str, Any], new: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    if old.get("title") != new.get("title"):
        out.append(f"Title changed from \"{old.get('title')}\" to \"{new.get('title')}\".")
    o, n = old.get("sections", {}), new.get("sections", {})
    for k, s in n.items():
        if k not in o:
            out.append(f"New section: {s['title']}.")
            continue
        ob, nb = o[k]["blocks"], s["blocks"]
        if len(ob) != len(nb):
            out.append(f"{s['title']}: {abs(len(nb) - len(ob))} {'block added' if len(nb) > len(ob) else 'block removed'}.")
        for a, b in zip(ob, nb):
            if a["h"] == b["h"]:
                continue
            if b["t"] == "markdown":
                moved = [x for x in b["nums"] if x not in a["nums"]]
                out.append(f"{s['title']}: text changed" + (f" (new figures: {', '.join(moved[:4])})." if moved else "."))
            elif b["t"] == "table":
                out.append(f"{s['title']}: table updated" + (f" ({a.get('rows', 0)} → {b.get('rows', 0)} rows)." if a.get("rows") != b.get("rows") else "."))
            else:
                out.append(f"{s['title']}: {b['t']} updated.")
    for k, s in o.items():
        if k not in n:
            out.append(f"Section removed: {s['title']}.")
    return out


def what_changed_block(changes: List[str]) -> Dict[str, Any]:
    body = "\n".join(f"- {c}" for c in changes[:12]) or "- Nothing changed since the last version."
    return {"id": 0, "type": "markdown", "text": body}
