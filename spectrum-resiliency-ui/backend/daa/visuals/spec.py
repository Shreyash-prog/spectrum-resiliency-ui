"""
The visual contract: one chart / visual, versioned, with the operations the feedback loop applies.

{
  "visual_id": 2, "version": 3, "title": "Revenue bridge Q1 -> Q2", "subtitle": "", "note": "", "status": "DRAFT|BUILT",
  "route": "native" | "scripted" | "custom",
  "spec": {... render_chart spec ...}                                        (native)
  "template": "waterfall", "data": {"dataset": "bridge", "x": "STEP", "y": ["DELTA"], "series_by": "", "rows": [...inline alternative...],
              "limit": 0, "sort": ""}, "options": {... template options ...}  (scripted)
  "html": "...", "libs": ["d3"]                                               (custom; data arrives as window.__DAA_DATA__)
  "theme": {"accent": "#0076BC", "colors": [...], "palette_from": ["doc:3"], "dark": false, "font": "", "style": ["labels", ...]},
  "size": {"height": 480, "width": "100%"},
  "sources": [...], "history": [...], "handoffs": [...], "builds": [...]
}
Stored as <uploads_dir>/u<user>/c<conversation>/visuals/<id>.json with the previous versions beside it.
"""
from __future__ import annotations

import copy
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..config import get_config

ROUTES = ("native", "scripted", "custom")
LIBS = ("d3", "echarts", "mermaid")
OPS = ("set", "set_spec", "set_type", "set_template", "set_data", "set_options", "set_theme", "brand", "restyle", "set_size", "set_route", "set_html", "replace", "revert")
MAX_INLINE_ROWS = 5000


class VisualError(ValueError):
    pass


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #

def _dir(user_id: int, conversation_id: int) -> Path:
    d = get_config().uploads_dir / f"u{user_id}" / f"c{conversation_id}" / "visuals"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def _path(user_id: int, conversation_id: int, visual_id: int) -> Path:
    return _dir(user_id, conversation_id) / f"{int(visual_id)}.json"


def new_id(user_id: int, conversation_id: int) -> int:
    ids = [int(p.stem) for p in _dir(user_id, conversation_id).glob("*.json") if p.stem.isdigit()]
    return (max(ids) + 1) if ids else 1


def save(user_id: int, conversation_id: int, v: Dict[str, Any]) -> None:
    v["updated_at"] = time.time()
    path = _path(user_id, conversation_id, v["visual_id"])
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(v, fh, default=str, ensure_ascii=False)
    os.replace(tmp, path)
    vdir = path.parent / f"{v['visual_id']}_versions"
    vdir.mkdir(exist_ok=True, mode=0o700)
    (vdir / f"v{v['version']}.json").write_text(json.dumps(v, default=str, ensure_ascii=False), encoding="utf-8")


def load(user_id: int, conversation_id: int, visual_id: int, version: Optional[int] = None) -> Dict[str, Any]:
    path = _path(user_id, conversation_id, visual_id)
    if version:
        path = path.parent / f"{int(visual_id)}_versions" / f"v{int(version)}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise VisualError(f"No visual with id {visual_id}" + (f" version {version}" if version else "") + " in this conversation (build_visual first)")


def list_for_conversation(user_id: int, conversation_id: int) -> List[Dict[str, Any]]:
    out = []
    d = get_config().uploads_dir / f"u{user_id}" / f"c{conversation_id}" / "visuals"
    if not d.exists():
        return out
    for p in sorted(d.glob("*.json"), key=lambda x: x.stat().st_mtime):
        try:
            out.append(outline(json.loads(p.read_text(encoding="utf-8"))))
        except (OSError, json.JSONDecodeError):
            continue
    return out


# --------------------------------------------------------------------------- #
# Normalisation
# --------------------------------------------------------------------------- #

def _json(v: Any, what: str) -> Any:
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return None
        try:
            return json.loads(s)
        except json.JSONDecodeError as exc:
            raise VisualError(f"{what} is not valid JSON: {exc}")
    return v


def _color(v: Any, default: str) -> str:
    from ..render import theme as _theme
    return _theme.color(v, default)


def _list(v: Any) -> List[str]:
    if v is None or v == "":
        return []
    if isinstance(v, str):
        s = v.strip()
        if s.startswith("["):
            try:
                v = json.loads(s)
            except json.JSONDecodeError:
                v = [s]
        else:
            v = [x.strip() for x in s.split(",") if x.strip()]
    return [str(x) for x in (v if isinstance(v, (list, tuple)) else [v])]


def normalize(raw: Any, existing: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from .. import filegen
    from .planner import TEMPLATES
    raw = _json(raw, "spec")
    if not isinstance(raw, dict):
        raise VisualError("the visual spec must be a JSON object")
    v: Dict[str, Any] = copy.deepcopy(existing) if existing else {}
    v["title"] = str(raw.get("title") or v.get("title") or "")[:160]
    v["subtitle"] = str(raw.get("subtitle") or "")[:200]
    v["note"] = str(raw.get("note") or "")[:600]
    route = str(raw.get("route") or ("custom" if raw.get("html") else "scripted" if raw.get("template") else "native")).lower()
    if route not in ROUTES:
        raise VisualError(f"route must be one of {', '.join(ROUTES)}")
    v["route"] = route
    # theme
    t = raw.get("theme") if isinstance(raw.get("theme"), dict) else {}
    th = {"accent": _color(t.get("accent") or raw.get("accent"), "#0076BC"), "colors": [_color(c, "") for c in _list(t.get("colors") or raw.get("colors")) if _color(c, "")],
          "palette": str(t.get("palette") or raw.get("palette") or "")[:30], "palette_from": [f"file:{s}" if s.isdigit() else s for s in _list(t.get("palette_from") or raw.get("palette_from"))][:4],
          "dark": bool(t.get("dark") or (raw.get("style") and "dark" in _list(raw.get("style")))), "font": str(t.get("font") or "")[:60],
          "style": filegen.chart_style(t.get("style") or raw.get("style") or []), "accent_explicit": bool(t.get("accent") or raw.get("accent"))}
    v["theme"] = th
    sz = raw.get("size") if isinstance(raw.get("size"), dict) else {}
    try:
        h = int(sz.get("height") or raw.get("height") or (v.get("size") or {}).get("height") or 480)
    except (TypeError, ValueError):
        h = 480
    v["size"] = {"height": max(220, min(h, 1600)), "width": str(sz.get("width") or "100%")[:12]}
    if route == "native":
        spec = _json(raw.get("spec"), "spec") if raw.get("spec") is not None else {k: val for k, val in raw.items() if k not in ("route", "theme", "size", "note", "subtitle", "template", "data", "options", "html", "libs")}
        if not isinstance(spec, dict) or not spec.get("type"):
            raise VisualError('a native visual needs "spec": {"type": ..., ...} (render_chart spec, dataset references allowed)')
        if not spec.get("title") and v["title"]:
            spec["title"] = v["title"]
        v["title"] = v["title"] or str(spec.get("title") or "")[:160]
        if th["style"]:
            spec["style"] = sorted(set((spec.get("style") or []) + th["style"]))
        if th["colors"] and not spec.get("colors"):
            spec["colors"] = th["colors"]
        elif th["palette"] and not spec.get("palette") and not spec.get("colors"):
            spec["palette"] = th["palette"]
        v["spec"] = spec
        v.pop("template", None); v.pop("data", None); v.pop("options", None); v.pop("html", None)
    elif route == "scripted":
        tpl = str(raw.get("template") or v.get("template") or "").lower().replace(" ", "_").replace("-", "_")
        if tpl not in TEMPLATES:
            raise VisualError(f"unknown template {tpl!r}; templates: {', '.join(sorted(TEMPLATES))}")
        v["template"] = tpl
        d = _json(raw.get("data"), "data") if raw.get("data") is not None else v.get("data")
        if not isinstance(d, dict):
            raise VisualError('a scripted visual needs "data": {"dataset": name, "x": col, "y": [cols], "series_by": col} or {"rows": [...]}')
        data = {"dataset": str(d.get("dataset") or "")[:120], "x": str(d.get("x") or "")[:120], "y": _list(d.get("y"))[:6], "series_by": str(d.get("series_by") or d.get("group") or "")[:120],
                "value": str(d.get("value") or "")[:120], "source": str(d.get("source") or "")[:120], "target": str(d.get("target") or "")[:120],
                "start": str(d.get("start") or "")[:120], "end": str(d.get("end") or "")[:120], "target_value": str(d.get("target_value") or "")[:120],
                "limit": int(d.get("limit") or 0), "sort": str(d.get("sort") or "")[:20], "agg": str(d.get("agg") or "sum")[:12]}
        if isinstance(d.get("rows"), list):
            data["rows"] = d["rows"][:MAX_INLINE_ROWS]
        if not data["dataset"] and not data.get("rows"):
            raise VisualError('data needs "dataset" (a dataset of this conversation) or inline "rows"')
        v["data"] = data
        o = _json(raw.get("options"), "options") if raw.get("options") is not None else (v.get("options") or {})
        v["options"] = o if isinstance(o, dict) else {}
        v.pop("spec", None); v.pop("html", None)
    else:
        html = str(raw.get("html") or v.get("html") or "")
        if not html.strip():
            raise VisualError('a custom visual needs "html" (a fragment or page; the data arrives as window.__DAA_DATA__)')
        if len(html) > 600_000:
            raise VisualError("html is too long (600000 chars max)")
        v["html"] = html
        v["libs"] = [l for l in _list(raw.get("libs") or v.get("libs") or ["d3"]) if l.lower() in LIBS] or ["d3"]
        d = _json(raw.get("data"), "data") if raw.get("data") is not None else v.get("data")
        if isinstance(d, dict):
            v["data"] = {"dataset": str(d.get("dataset") or "")[:120], "columns": _list(d.get("columns"))[:40], "limit": int(d.get("limit") or 0), **({"rows": d["rows"][:MAX_INLINE_ROWS]} if isinstance(d.get("rows"), list) else {})}
        v.pop("spec", None); v.pop("template", None); v.pop("options", None)
    v["sources"] = _list(raw.get("sources") or v.get("sources") or [])[:20]
    return v


# --------------------------------------------------------------------------- #
# Lifecycle
# --------------------------------------------------------------------------- #

def create(user_id: int, conversation_id: int, raw: Any, env: str, dbn: str, planning: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    v = normalize(raw)
    v.update({"visual_id": new_id(user_id, conversation_id), "version": 1, "status": "DRAFT", "env": env, "db": dbn, "created_at": time.time(),
              "history": [{"version": 1, "at": time.time(), "change": "planned"}], "handoffs": [], "builds": [], "planning": planning or {}})
    save(user_id, conversation_id, v)
    return v


def apply_ops(user_id: int, conversation_id: int, visual_id: int, ops: Any, change: str = "") -> Tuple[Dict[str, Any], List[str]]:
    ops = _json(ops, "ops")
    if isinstance(ops, dict):
        ops = [ops]
    if not isinstance(ops, list) or not ops:
        raise VisualError('ops must be a JSON list, e.g. [{"op": "restyle", "style": ["horizontal", "labels"]}]')
    old = load(user_id, conversation_id, visual_id)
    v = copy.deepcopy(old)
    notes: List[str] = []
    for op in ops[:30]:
        if not isinstance(op, dict):
            continue
        name = str(op.get("op") or op.get("action") or "").lower()
        if name not in OPS:
            raise VisualError(f"unknown op {name!r}; ops: {', '.join(OPS)}")
        notes.append(_apply_one(user_id, conversation_id, v, name, op))
    raw = {k: v[k] for k in ("title", "subtitle", "note", "route", "spec", "template", "data", "options", "html", "libs", "theme", "size", "sources") if k in v}
    nv = normalize(raw, old)
    for k in ("visual_id", "env", "db", "created_at", "history", "handoffs", "builds", "planning"):
        if k in old:
            nv[k] = old[k]
    nv["version"] = int(old.get("version", 1)) + 1
    nv["status"] = "DRAFT"
    nv["history"].append({"version": nv["version"], "at": time.time(), "change": (change or "; ".join(notes))[:300]})
    save(user_id, conversation_id, nv)
    return nv, notes


def _apply_one(user_id: int, conversation_id: int, v: Dict[str, Any], name: str, op: Dict[str, Any]) -> str:
    from .. import filegen
    if name == "set":
        for k in ("title", "subtitle", "note"):
            if k in op:
                v[k] = op[k]
        return "set " + ", ".join(k for k in ("title", "subtitle", "note") if k in op)
    if name == "set_route":
        v["route"] = str(op.get("route") or "").lower()
        return f"route {v['route']}"
    if name == "set_type":
        if v.get("route") == "native":
            v.setdefault("spec", {})["type"] = str(op.get("type") or "")
            return f"type {v['spec']['type']}"
        v["template"] = str(op.get("type") or op.get("template") or ""); v["route"] = "scripted"
        return f"template {v['template']}"
    if name == "set_spec":
        patch = _json(op.get("spec") or op.get("patch"), "spec") or {k: val for k, val in op.items() if k != "op"}
        if v.get("route") != "native":
            v["route"] = "native"; v["spec"] = {}
        v["spec"] = {**(v.get("spec") or {}), **patch}
        return "spec: " + ", ".join(patch.keys())
    if name == "set_template":
        v["template"] = str(op.get("template") or ""); v["route"] = "scripted"
        if op.get("options"):
            v["options"] = _json(op["options"], "options")
        return f"template {v['template']}"
    if name == "set_data":
        patch = _json(op.get("data"), "data") or {k: val for k, val in op.items() if k != "op"}
        v["data"] = {**(v.get("data") or {}), **patch}
        if v.get("route") == "native" and v.get("spec"):
            for k in ("dataset", "x", "y", "series_by"):
                if k in patch:
                    v["spec"][k] = patch[k]
        return "data: " + ", ".join(patch.keys())
    if name == "set_options":
        patch = _json(op.get("options"), "options") or {k: val for k, val in op.items() if k != "op"}
        if v.get("route") == "native":
            v["spec"] = {**(v.get("spec") or {}), **patch}
        else:
            v["options"] = {**(v.get("options") or {}), **patch}
        return "options: " + ", ".join(patch.keys())
    if name == "set_theme":
        patch = _json(op.get("theme"), "theme") or {k: val for k, val in op.items() if k != "op"}
        v["theme"] = {**(v.get("theme") or {}), **patch}
        return "theme: " + ", ".join(patch.keys())
    if name == "brand":
        srcs = _list(op.get("sources") or op.get("source"))
        if not srcs:
            raise VisualError("brand needs sources (doc:<id> or file:<id>)")
        v["theme"] = {**(v.get("theme") or {}), "palette_from": srcs, "accent_explicit": False}
        return "palette from " + ", ".join(srcs)
    if name == "restyle":
        words = filegen.chart_style(op.get("style") or op.get("words") or [])
        th = v.get("theme") or {}
        th["style"] = sorted(set((th.get("style") or []) + words))
        v["theme"] = th
        if v.get("route") == "native":
            sp = v.get("spec") or {}
            sp["style"] = sorted(set((sp.get("style") or []) + words))
            if "horizontal" in words and sp.get("type") == "bar":
                sp["type"] = "horizontal_bar"
            v["spec"] = sp
        return "style: " + ", ".join(words)
    if name == "set_size":
        v["size"] = {**(v.get("size") or {}), **{k: op[k] for k in ("height", "width") if k in op}}
        return "size"
    if name == "set_html":
        v["html"] = str(op.get("html") or ""); v["route"] = "custom"
        if op.get("libs"):
            v["libs"] = _list(op["libs"])
        return "html replaced"
    if name == "replace":
        raw = _json(op.get("spec"), "spec")
        if not isinstance(raw, dict):
            raise VisualError("replace needs spec (the whole visual)")
        for k in ("spec", "template", "data", "options", "html", "libs"):
            v.pop(k, None)
        v.update(raw)
        return "replaced"
    if name == "revert":
        old = load(user_id, conversation_id, v["visual_id"], int(op.get("version") or 0))
        for k in ("title", "subtitle", "note", "route", "spec", "template", "data", "options", "html", "libs", "theme", "size"):
            if k in old:
                v[k] = old[k]
            else:
                v.pop(k, None)
        return f"reverted to version {old.get('version')}"
    raise VisualError(f"unknown op {name}")


def outline(v: Dict[str, Any]) -> Dict[str, Any]:
    last = v["builds"][-1] if v.get("builds") else None
    o = {"visual_id": v["visual_id"], "version": v.get("version"), "title": v.get("title"), "route": v.get("route"), "status": v.get("status"),
         "theme": {k: v.get("theme", {}).get(k) for k in ("accent", "colors", "palette", "palette_from", "dark", "style") if v.get("theme", {}).get(k)},
         "size": v.get("size"), "history": (v.get("history") or [])[-6:], "last_build": last, "created_at": v.get("created_at"), "updated_at": v.get("updated_at")}
    if v.get("route") == "native":
        o["spec"] = v.get("spec")
    elif v.get("route") == "scripted":
        o["template"] = v.get("template"); o["data"] = {k: val for k, val in (v.get("data") or {}).items() if k != "rows"} | ({"inline_rows": len(v["data"]["rows"])} if (v.get("data") or {}).get("rows") else {}); o["options"] = v.get("options")
    else:
        o["libs"] = v.get("libs"); o["html_chars"] = len(v.get("html") or ""); o["data"] = v.get("data")
    o["usage"] = "update_visual(ops) changes it (new version) and re-renders; get_visual(version=N) reads an older version."
    return o
