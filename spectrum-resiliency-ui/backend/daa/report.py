"""
Report model: a structured document Claude assembles step by step, then builds into PDF / Excel / HTML / Markdown.

Storage: one JSON file per report, <uploads_dir>/u<user>/c<conversation>/reports/<report_id>.json, plus a row in
daa_reports (id, title, status) so the Reports page can list them. Built files are ordinary daa_files rows
tagged with report_id.

Model
-----
{
  "report_id": 7, "title": "...", "subtitle": "...", "audience": "...", "author": "...",
  "env": "UAT", "db": "EDW", "created_at": ..., "updated_at": ..., "status": "DRAFT" | "BUILT",
  "sections": [{"id": "s1", "title": "Executive summary", "blocks": [block, ...]}, ...],
  "citations": [{"query_id": 12, "note": "..."}],          # extra citations beyond dataset lineage
  "builds": [{"built_at": ..., "formats": [...], "files": [...], "warnings": [...]}]
}
Blocks (each has "type" and may have "caption"):
  markdown   {"text": "..."}                                   light markdown; [[chart:N]] not used here
  table      {"dataset": "name", "columns": [..], "max_rows": N} | {"columns": [..], "rows": [[..]]}
  chart      {"spec": <validated chart spec>, "dataset": "name"?}   spec already resolved from the dataset
  diagram    {"code": "<mermaid>"}
  code       {"language": "sql", "code": "..."}
  kpis       {"items": [{"label": "...", "value": "...", "delta": "+4.2%", "tone": "good|bad|neutral"}]}
  image      {"source": "file:12" | "doc:3", "width": "60%", "align": "left|center|right"}  (a generated image or an uploaded one)
Theme: rep["theme"] (render/theme.py normalised) drives page size/orientation, fonts, colours, logo, cover/toc for every format.

Lineage: every table/chart block that came from a dataset records the dataset's query ids (extract query_id and,
for analyze results, the inputs' query ids recursively). build_report puts every cited query in an appendix.
"""
from __future__ import annotations

import json
import contextlib
import threading
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import datasets, db, filegen
from .config import get_config

log = logging.getLogger("daa.report")

BLOCK_TYPES = ("markdown", "table", "chart", "diagram", "code", "kpis", "image")
FORMATS = ("pdf", "docx", "xlsx", "html", "md")
MAX_SECTIONS = 40
MAX_BLOCKS_PER_SECTION = 60


class ReportError(ValueError):
    pass


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #

def _dir(user_id: int, conversation_id: int) -> Path:
    d = get_config().uploads_dir / f"u{user_id}" / f"c{conversation_id}" / "reports"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


_HELD = threading.local()
_PROC_LOCKS: Dict[str, Any] = {}
_PROC_GUARD = threading.Lock()
LOCK_WAIT_SEC, LOCK_STALE_SEC = 120, 180


def _file_lock(d: Path):
    """A lock other processes respect, held until the returned function is called. flock where the file system has it; where it does not (some NFS
    mounts refuse it) a lock file created with O_EXCL, taken over when its holder is gone for LOCK_STALE_SEC. None when neither can be had."""
    try:
        import fcntl
        fh = open(d / ".lock", "a+")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        except OSError:
            fh.close()
            raise

        def release() -> None:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            finally:
                fh.close()
        return release
    except Exception:                                                  # noqa: BLE001
        pass
    mark = d / ".lock.busy"
    end = time.time() + LOCK_WAIT_SEC
    while True:
        try:
            fd = os.open(mark, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.write(fd, str(os.getpid()).encode()); os.close(fd)
            return lambda: mark.unlink(missing_ok=True)
        except FileExistsError:
            try:
                if time.time() - mark.stat().st_mtime > LOCK_STALE_SEC:
                    mark.unlink(missing_ok=True)
                    continue
            except OSError:
                continue
            if time.time() > end:
                return None
            time.sleep(0.05)
        except OSError:
            return None


@contextlib.contextmanager
def locked(user_id: int, conversation_id: int):
    """One report change at a time per conversation, across threads and processes. Every change is read-modify-write of one JSON file: two at once
    lose one of them (a section or chart that was "added" is then missing from the built document). Re-entrant within a thread."""
    if getattr(_HELD, "n", 0):
        _HELD.n += 1
        try:
            yield
        finally:
            _HELD.n -= 1
        return
    key = f"{user_id}|{conversation_id}"
    with _PROC_GUARD:
        mine = _PROC_LOCKS.setdefault(key, threading.Lock())
    with mine:                                                         # threads of this process, whatever the file system can do
        release = None
        try:
            release = _file_lock(_dir(user_id, conversation_id))
        except Exception:                                              # noqa: BLE001
            release = None
        _HELD.n = 1
        try:
            yield
        finally:
            _HELD.n = 0
            if release:
                try:
                    release()
                except Exception:                                      # noqa: BLE001
                    pass


def _path(user_id: int, conversation_id: int, report_id: int) -> Path:
    return _dir(user_id, conversation_id) / f"{int(report_id)}.json"


def _new_id(user_id: int, conversation_id: int, env: str, dbn: str, title: str) -> int:
    with db.app_conn() as conn:
        return db.insert_returning_id(
            conn, "INSERT INTO daa_reports (user_id, conversation_id, env_code, db_code, title, status, storage_path) "
                  "VALUES (:u, :c, :e, :d, :t, 'DRAFT', 'pending')",
            {"u": user_id, "c": conversation_id, "e": env, "d": dbn, "t": title[:200]}, "report_id")


def _db_update(report_id: int, **cols: Any) -> None:
    if not cols:
        return
    sets = ", ".join(f"{k} = :{k}" for k in cols)
    try:
        with db.app_conn() as conn:
            db.execute(conn, f"UPDATE daa_reports SET {sets}, updated_at = SYSTIMESTAMP WHERE report_id = :rid", {**cols, "rid": report_id})
    except Exception as exc:  # noqa: BLE001
        log.warning("daa_reports update failed for %s: %s", report_id, exc)


def save(user_id: int, conversation_id: int, rep: Dict[str, Any], change: str = "") -> None:
    """Write the model; when `change` is given this is a new version (v5.8: versions are kept on disk so the user can
    go back -- "undo that", "version 2 was better")."""
    if change:
        rep["version"] = int(rep.get("version") or 0) + 1
        rep.setdefault("history", []).append({"version": rep["version"], "at": time.time(), "change": str(change)[:300]})
        rep["history"] = rep["history"][-60:]
    rep["updated_at"] = time.time()
    path = _path(user_id, conversation_id, rep["report_id"])
    # a temporary name of this writer's own: two tool calls landing together (Kiro sends several at once) each used "<id>.tmp", and the slower one failed on the rename
    tmp = path.with_name(f"{path.stem}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(rep, fh, default=str, ensure_ascii=False)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    if change:
        vdir = path.parent / f"{rep['report_id']}_versions"
        vdir.mkdir(exist_ok=True, mode=0o700)
        (vdir / f"v{rep['version']}.json").write_text(json.dumps(rep, default=str, ensure_ascii=False), encoding="utf-8")


def load(user_id: int, conversation_id: int, report_id: int, version: Optional[int] = None) -> Dict[str, Any]:
    path = _path(user_id, conversation_id, report_id)
    if version:
        path = path.parent / f"{int(report_id)}_versions" / f"v{int(version)}.json"
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError, ValueError):
        raise ReportError(f"No report with id {report_id}" + (f" version {version}" if version else "") + " in this conversation (plan_report first)")


def list_for_conversation(user_id: int, conversation_id: int) -> List[Dict[str, Any]]:
    out = []
    d = get_config().uploads_dir / f"u{user_id}" / f"c{conversation_id}" / "reports"
    if not d.exists():
        return out
    for p in sorted(d.glob("*.json"), key=lambda x: x.stat().st_mtime):
        try:
            rep = json.loads(p.read_text(encoding="utf-8"))
            out.append(outline(rep))
        except (OSError, json.JSONDecodeError):
            continue
    return out


# --------------------------------------------------------------------------- #
# Building the model
# --------------------------------------------------------------------------- #

def plan(user_id: int, conversation_id: int, env: str, dbn: str, title: str, sections: Any,
         subtitle: str = "", audience: str = "", author: str = "", theme: Any = None) -> Dict[str, Any]:
    title = (title or "").strip()
    if not title:
        raise ReportError("title is required")
    secs = _section_list(sections)
    if not secs:
        raise ReportError('sections must be a JSON list of section titles, e.g. ["Executive summary", "Trends", "Appendix"]')
    report_id = _new_id(user_id, conversation_id, env, dbn, title)
    rep = {"report_id": report_id, "title": title[:200], "subtitle": (subtitle or "")[:300], "audience": (audience or "")[:200],
           "author": (author or "")[:120], "env": env, "db": dbn, "status": "DRAFT", "created_at": time.time(),
           "sections": [{"id": f"s{i + 1}", "title": t, "blocks": []} for i, t in enumerate(secs)],
           "citations": [], "builds": [], "version": 0, "history": []}
    if theme:
        rep["theme"] = _theme_for(user_id, conversation_id, theme, None)
    save(user_id, conversation_id, rep, "planned")
    _db_update(report_id, storage_path=str(_path(user_id, conversation_id, report_id)))
    return outline(rep)


def _theme_for(user_id: int, conversation_id: int, raw: Any, current: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Normalise a theme request on top of the report's current theme (so 'make it landscape' keeps the colours)."""
    from .render import theme as _theme
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip().startswith("{") else {"preset": raw}
        except json.JSONDecodeError:
            raise ReportError("theme is not valid JSON")
    if not isinstance(raw, dict):
        raise ReportError("theme must be a JSON object, e.g. {\"orientation\": \"landscape\", \"accent\": \"#0076BC\", \"logo\": \"doc:3\"}")
    merged = _theme.merge(current, raw) if current else raw
    th = _theme.normalize(merged)
    if th.get("logo"):
        try:
            from . import images
            images.load_source(user_id, conversation_id, th["logo"]["source"])
        except ValueError as exc:
            raise ReportError(f"logo: {exc}")
    return th


def set_theme(user_id: int, conversation_id: int, report_id: int, theme: Any, title: str = "", subtitle: str = "") -> Dict[str, Any]:
    rep = load(user_id, conversation_id, report_id)
    rep["theme"] = _theme_for(user_id, conversation_id, theme, rep.get("theme"))
    if title:
        rep["title"] = str(title).strip()[:200]
    if subtitle is not None and subtitle != "":
        rep["subtitle"] = str(subtitle).strip()[:300]
    rep["status"] = "DRAFT"
    save(user_id, conversation_id, rep, "theme changed")
    _db_update(report_id, title=rep["title"])
    out = outline(rep)
    out["theme"] = rep["theme"]
    out["message"] = "Theme saved; build_report again to produce the restyled files."
    return out


def retitle_block(user_id: int, conversation_id: int, report_id: int, block_id: str, caption: Optional[str] = None,
                  spec_patch: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Change a block's caption and/or (for charts) merge presentation keys into its spec."""
    rep = load(user_id, conversation_id, report_id)
    for sec in rep["sections"]:
        for b in sec["blocks"]:
            if b.get("id") == block_id:
                if caption is not None:
                    b["caption"] = str(caption)[:300]
                if spec_patch and b["type"] == "chart":
                    merged = dict(b["spec"]); merged.update(spec_patch)
                    b["spec"] = filegen.validate_chart(merged)
                    if not filegen.chart_has_data(b["spec"]):
                        raise ReportError("That change would leave the chart with no values to draw, so it was not applied.")
                rep["status"] = "DRAFT"
                save(user_id, conversation_id, rep, f"restyled block {block_id}")
                return {"ok": True, "block_id": block_id, "block_type": b["type"]}
    raise ReportError(f"No block {block_id}")


def _section_list(sections: Any) -> List[str]:
    if isinstance(sections, str):
        s = sections.strip()
        if s.startswith("["):
            try:
                sections = json.loads(s)
            except json.JSONDecodeError:
                raise ReportError("sections is not valid JSON")
        else:
            sections = [x.strip() for x in re.split(r"[,\n;]+", s) if x.strip()]
    if not isinstance(sections, list):
        raise ReportError("sections must be a list")
    out = []
    for x in sections[:MAX_SECTIONS]:
        t = str(x.get("title") if isinstance(x, dict) else x).strip()
        if t:
            out.append(t[:120])
    return out


def find_section(rep: Dict[str, Any], section: Any) -> Dict[str, Any]:
    """section may be an id ("s2"), a 1-based index, or a title (case-insensitive, prefix allowed)."""
    secs = rep["sections"]
    key = str(section or "").strip()
    if not key:
        raise ReportError("section is required (id like s1, its number, or its title)")
    if key.isdigit() and 1 <= int(key) <= len(secs):
        return secs[int(key) - 1]
    for s in secs:
        if s["id"] == key:
            return s
    low = key.lower()
    for s in secs:
        if s["title"].lower() == low:
            return s
    for s in secs:
        if s["title"].lower().startswith(low):
            return s
    raise ReportError(f"No section {key!r}. Sections: " + ", ".join(f'{s["id"]} "{s["title"]}"' for s in secs))


def add_section(user_id: int, conversation_id: int, report_id: int, title: str, after: Any = None) -> Dict[str, Any]:
    rep = load(user_id, conversation_id, report_id)
    if len(rep["sections"]) >= MAX_SECTIONS:
        raise ReportError(f"At most {MAX_SECTIONS} sections")
    n = 1 + max([int(s["id"][1:]) for s in rep["sections"]] or [0])
    sec = {"id": f"s{n}", "title": (title or "").strip()[:120] or f"Section {n}", "blocks": []}
    if after:
        idx = rep["sections"].index(find_section(rep, after)) + 1
        rep["sections"].insert(idx, sec)
    else:
        rep["sections"].append(sec)
    save(user_id, conversation_id, rep, f"added section {sec['title']}")
    return outline(rep)


def add_block(user_id: int, conversation_id: int, report_id: int, section: Any, block: Dict[str, Any],
              replace: bool = False) -> Dict[str, Any]:
    rep = load(user_id, conversation_id, report_id)
    sec = find_section(rep, section)
    blk = _validate_block(user_id, conversation_id, block)
    parts = expand_blocks(blk)                                    # a markdown block that holds a table or a mermaid fence becomes real table / diagram blocks
    if replace:
        sec["blocks"] = [b for b in sec["blocks"] if b["type"] != blk["type"]] if blk["type"] == "markdown" else sec["blocks"]
    if len(sec["blocks"]) + len(parts) > MAX_BLOCKS_PER_SECTION:
        raise ReportError(f"Section {sec['id']} already has {MAX_BLOCKS_PER_SECTION} blocks")
    for i, part in enumerate(parts):
        part["id"] = f"b{int(time.time() * 1000) % 100000000}{len(sec['blocks'])}"
        sec["blocks"].append(part)
    blk = parts[0]
    rep["status"] = "DRAFT"
    save(user_id, conversation_id, rep, f"{'replaced' if replace else 'added'} {blk['type']} in {sec['id']}")
    return {"ok": True, "report_id": rep["report_id"], "section": sec["id"], "block_id": blk["id"], "block_type": blk["type"],
            "section_blocks": len(sec["blocks"]),
            **({"split_into": [p["type"] for p in parts]} if len(parts) > 1 else {}),
            **({"lineage_query_ids": blk["query_ids"]} if blk.get("query_ids") else {})}


def remove_block(user_id: int, conversation_id: int, report_id: int, block_id: str) -> Dict[str, Any]:
    rep = load(user_id, conversation_id, report_id)
    for sec in rep["sections"]:
        before = len(sec["blocks"])
        sec["blocks"] = [b for b in sec["blocks"] if b.get("id") != block_id]
        if len(sec["blocks"]) != before:
            rep["status"] = "DRAFT"
            save(user_id, conversation_id, rep, f"removed block {block_id}")
            return {"ok": True, "removed": block_id}
    raise ReportError(f"No block {block_id}")


def cite(user_id: int, conversation_id: int, report_id: int, query_ids: Any, note: str = "") -> Dict[str, Any]:
    rep = load(user_id, conversation_id, report_id)
    ids = _int_list(query_ids)
    if not ids:
        raise ReportError("query_ids must be a list of query ids (from run_query / extract results)")
    known = {c["query_id"] for c in rep["citations"]}
    for q in ids:
        if q not in known:
            rep["citations"].append({"query_id": q, "note": (note or "")[:300]})
    save(user_id, conversation_id, rep, "cited queries")
    return {"ok": True, "citations": len(rep["citations"])}


def _int_list(v: Any) -> List[int]:
    if isinstance(v, str):
        v = v.strip()
        if v.startswith("["):
            try:
                v = json.loads(v)
            except json.JSONDecodeError:
                v = []
        else:
            v = re.split(r"[,\s]+", v)
    if isinstance(v, (int, float)):
        v = [v]
    out = []
    for x in v or []:
        try:
            out.append(int(x))
        except (TypeError, ValueError):
            continue
    return out



# The words a model plausibly uses for a block's content and type. A block that is clearly a diagram but carries `mermaid` (or `source`, `text`...) instead of `code`
# is a diagram, not an error: normalise first, then validate, and when something is really missing say which key was expected and show an example.
_TYPE_ALIASES = {
    "mermaid": "diagram", "flowchart": "diagram", "erd": "diagram", "sequence": "diagram",
    "text": "markdown", "md": "markdown", "paragraph": "markdown", "narrative": "markdown", "prose": "markdown", "section": "markdown",
    "sql": "code", "query": "code", "snippet": "code", "script": "code",
    "kpi": "kpis", "metrics": "kpis", "stats": "kpis", "cards": "kpis",
    "figure": "chart", "graph": "chart", "plot": "chart",
    "grid": "table", "dataset_table": "table", "dataframe": "table",
}
_BLOCK_EXAMPLES = {
    "markdown": '{"type": "markdown", "text": "## Finding\\nThe surcharge stopped in Sep 2026."}',
    "table": '{"type": "table", "caption": "...", "dataset": "name"}  or  {"type": "table", "columns": ["A", "B"], "rows": [[1, 2]]}',
    "chart": '{"type": "chart", "caption": "...", "spec": {"type": "bar", "title": "...", "labels": ["Jan"], "series": [{"name": "N", "values": [3]}]}}',
    "diagram": '{"type": "diagram", "caption": "...", "code": "flowchart LR\\nA[Source] --> B[Target]"}  (the Mermaid text may also be sent as `mermaid`)',
    "code": '{"type": "code", "language": "sql", "code": "SELECT 1 FROM DUAL"}',
    "kpis": '{"type": "kpis", "items": [{"label": "Rows", "value": "12,480", "tone": "good"}]}',
    "image": '{"type": "image", "source": "file:12", "caption": "..."}',
}


def _first(block: Dict[str, Any], *keys: str) -> Any:
    for k in keys:
        v = block.get(k)
        if v is not None and (not isinstance(v, str) or v.strip()) and v != []:
            return v
    return None


def _unfence(text: str) -> str:
    t = (text or "").strip()
    m = re.match(r"^```[a-zA-Z0-9_-]*\s*\n(.*?)\n?```\s*$", t, re.S)
    return (m.group(1) if m else t).strip()


def _normalise_block(block: Any) -> Dict[str, Any]:
    """Accept what a model plausibly sends: a JSON string, aliases for the type and for the content key, rows as a list of objects, fenced code."""
    if isinstance(block, str):
        try:
            block = json.loads(block)
        except json.JSONDecodeError:
            raise ReportError('block must be a JSON object, e.g. ' + _BLOCK_EXAMPLES["markdown"])
    if not isinstance(block, dict):
        raise ReportError("block must be a JSON object, e.g. " + _BLOCK_EXAMPLES["markdown"])
    b = dict(block)
    t = str(b.get("type") or b.get("kind") or "").strip().lower()
    t = _TYPE_ALIASES.get(t, t)
    if not t:                                                     # no type: infer it from what the block carries
        if _first(b, "mermaid", "diagram"):
            t = "diagram"
        elif _first(b, "spec", "chart"):
            t = "chart"
        elif _first(b, "dataset", "rows", "columns", "records"):
            t = "table"
        elif _first(b, "items", "kpis", "metrics"):
            t = "kpis"
        elif _first(b, "code", "sql"):
            t = "code"
        elif _first(b, "text", "markdown", "md", "content", "body"):
            t = "markdown"
    b["type"] = t
    if b.get("caption") is None and isinstance(b.get("title"), str) and t in ("table", "diagram", "code", "image"):
        b["caption"] = b["title"]
    if t == "diagram":
        code = _first(b, "code", "mermaid", "source", "diagram", "definition", "mermaid_code", "text", "content", "body", "markdown")
        if isinstance(code, str):
            b["code"] = _unfence(code)
    elif t == "code":
        code = _first(b, "code", "source", "sql", "query", "text", "content", "body")
        if isinstance(code, str):
            b["code"] = _unfence(code)
        if not b.get("language"):
            b["language"] = b.get("lang") or ("sql" if (block.get("type") or "").lower() in ("sql", "query") or b.get("sql") else "sql")
    elif t == "markdown":
        text = _first(b, "text", "markdown", "md", "content", "body", "paragraph", "narrative")
        if isinstance(text, str):
            b["text"] = text
    elif t == "chart":
        spec = _first(b, "spec", "chart", "config", "options", "figure")
        if spec is not None:
            b["spec"] = spec
    elif t == "table":
        data = _first(b, "data", "table", "records")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError:
                data = None
        if isinstance(data, dict) and not b.get("rows"):
            b.setdefault("columns", data.get("columns"))
            b["rows"] = data.get("rows")
        elif isinstance(data, list) and not b.get("rows"):
            b["rows"] = data
        rows = b.get("rows")
        if isinstance(rows, str):
            try:
                rows = json.loads(rows)
            except json.JSONDecodeError:
                rows = None
        if isinstance(rows, list) and rows and all(isinstance(r, dict) for r in rows):      # a list of objects: columns from the keys
            cols = _str_list(b.get("columns")) or list(rows[0].keys())
            b["columns"] = cols
            b["rows"] = [[r.get(c) for c in cols] for r in rows]
        elif rows is not None:
            b["rows"] = rows
    elif t == "kpis":
        items = _first(b, "items", "kpis", "metrics", "cards")
        if items is not None:
            b["items"] = items
    return b


def _validate_block(user_id: int, conversation_id: int, block: Dict[str, Any]) -> Dict[str, Any]:
    block = _normalise_block(block)
    if block.get("type") not in BLOCK_TYPES:
        raise ReportError(f"block type must be one of {', '.join(BLOCK_TYPES)}; got {block.get('type')!r}. Examples: " + _BLOCK_EXAMPLES['markdown'] + " | " + _BLOCK_EXAMPLES['diagram'])
    t = block["type"]
    out: Dict[str, Any] = {"type": t}
    if block.get("caption"):
        out["caption"] = str(block["caption"])[:300]
    if t == "markdown":
        text = str(block.get("text") or "").strip()
        if not text:
            raise ReportError("markdown block needs \"text\" (also accepted: markdown, content). Example: " + _BLOCK_EXAMPLES["markdown"])
        out["text"] = text[:60000]
    elif t == "table":
        if block.get("dataset"):
            meta = datasets.get_meta(user_id, conversation_id, block["dataset"])
            if not meta:
                raise ReportError(f"No dataset named {block['dataset']!r} in this conversation")
            out["dataset"] = meta["name"]
            cols = block.get("columns")
            if cols:
                cols = _str_list(cols)
                missing = [c for c in cols if c not in meta["columns"]]
                if missing:
                    raise ReportError(f"Columns not in dataset {meta['name']}: {', '.join(missing)}. Available: {', '.join(meta['columns'])}")
                out["columns"] = cols
            if block.get("max_rows"):
                out["max_rows"] = max(1, min(int(block["max_rows"]), 100000))
            out["query_ids"] = lineage(user_id, conversation_id, meta["name"])
        else:
            cols = _str_list(block.get("columns"))
            rows = block.get("rows")
            if not cols or not isinstance(rows, list):
                raise ReportError('table needs "dataset" (a dataset name) or "columns" + "rows" (rows may also be a list of objects). Example: ' + _BLOCK_EXAMPLES["table"])
            out["columns"] = cols
            out["rows"] = [list(r)[: len(cols)] if isinstance(r, (list, tuple)) else [r] for r in rows[:5000]]
            br = block.get("bold_rows")
            if isinstance(br, list):
                out["bold_rows"] = [int(i) for i in br if isinstance(i, (int, float)) and 0 <= int(i) < len(out["rows"])][:50]
    elif t == "chart":
        spec = block.get("spec")
        if isinstance(spec, str):
            try:
                spec = json.loads(spec)
            except json.JSONDecodeError:
                raise ReportError("chart spec is not valid JSON")
        if not isinstance(spec, dict):
            raise ReportError("chart block needs \"spec\" (an object). Example: " + _BLOCK_EXAMPLES["chart"])
        ds = spec.get("dataset")
        if ds:
            spec = datasets.chart_data(user_id, conversation_id, spec)
            out["dataset"] = datasets.clean_name(ds)
            out["query_ids"] = lineage(user_id, conversation_id, out["dataset"])
        out["spec"] = filegen.validate_chart(spec)
        if not filegen.chart_has_data(out["spec"]):
            raise ReportError("This chart has no values to draw (every series is empty). An empty chart is not added to the report: "
                              "check the dataset or the column names, or pass labels and series values directly.")
    elif t == "diagram":
        code = str(block.get("code") or "").strip()
        if not code:
            raise ReportError("diagram block needs the Mermaid text in \"code\" (also accepted: mermaid, source, diagram). Example: " + _BLOCK_EXAMPLES["diagram"])
        out["code"] = code[:20000]
    elif t == "code":
        code = str(block.get("code") or "")
        if not code.strip():
            raise ReportError("code block needs \"code\" (also accepted: source, sql). Example: " + _BLOCK_EXAMPLES["code"])
        out["code"] = code[:40000]
        out["language"] = str(block.get("language") or "sql").lower()[:20]
    elif t == "kpis":
        items = block.get("items")
        if isinstance(items, str):
            try:
                items = json.loads(items)
            except json.JSONDecodeError:
                raise ReportError("kpis items is not valid JSON")
        if not isinstance(items, list) or not items:
            raise ReportError('kpis block needs "items": [{"label", "value", "delta"?, "tone"?}]. Example: ' + _BLOCK_EXAMPLES["kpis"])
        out["items"] = [{"label": str(i.get("label", ""))[:60], "value": str(i.get("value", ""))[:40],
                         "delta": str(i.get("delta", ""))[:30], "tone": i.get("tone") if i.get("tone") in ("good", "bad", "neutral") else "neutral"}
                        for i in items[:12] if isinstance(i, dict)]
    elif t == "image":
        from . import images
        from .render import common as _common
        src = block.get("source") or (f"file:{block['file_id']}" if block.get("file_id") is not None else "") or \
            (f"doc:{block['doc_id']}" if block.get("doc_id") is not None else "")
        src = str(src).strip()
        if src.isdigit():
            src = f"file:{src}"
        try:
            data, ext = images.load_source(user_id, conversation_id, src)
        except ValueError as exc:
            raise ReportError(f'image needs "source": "file:<id>" (a png/jpeg/svg from create_image or image_transform) or '
                              f'"doc:<id>" (an uploaded image): {exc}')
        out["source"] = src.lower()
        if src.lower().startswith("file:"):
            out["file_id"] = int(src.split(":", 1)[1])
            info = filegen.get_file(out["file_id"], user_id)
            out["file_name"] = info["file_name"] if info else ""
        else:
            out["doc_id"] = int(src.split(":", 1)[1])
        out["format"] = ext
        w = _common.normalise_width(block.get("width"))
        if w:
            out["width"] = w
        al = str(block.get("align") or "").lower()
        if al in ("left", "right", "center", "centre"):
            out["align"] = "center" if al == "centre" else al
    return out


def expand_blocks(blk: Dict[str, Any]) -> List[Dict[str, Any]]:
    """One validated block as the blocks it really holds (markdown tables -> table blocks, mermaid fences -> diagram blocks). Other types: unchanged."""
    if blk.get("type") != "markdown":
        return [blk]
    try:
        from . import answer_doc
        out = answer_doc.expand_markdown(blk)
    except Exception:  # noqa: BLE001
        return [blk]
    res = []
    for b in out:
        try:
            res.append(b if b is blk else {**b, **{k: v for k, v in _validate_light(b).items()}})
        except ReportError:
            res.append(b)
    return res or [blk]


def _validate_light(b: Dict[str, Any]) -> Dict[str, Any]:
    """Shape-check an expanded block (no dataset lookups needed)."""
    t = b.get("type")
    if t == "table":
        cols = _str_list(b.get("columns"))
        return {"type": "table", "caption": str(b.get("caption") or "")[:300], "columns": cols, "rows": [list(r)[: len(cols)] for r in (b.get("rows") or [])[:5000]]}
    if t == "diagram":
        return {"type": "diagram", "code": str(b.get("code") or "")[:20000], "caption": str(b.get("caption") or "")[:300]}
    return b


def _str_list(v: Any) -> List[str]:
    if isinstance(v, str):
        s = v.strip()
        if s.startswith("["):
            try:
                v = json.loads(s)
            except json.JSONDecodeError:
                v = [s]
        else:
            v = [x.strip() for x in s.split(",") if x.strip()]
    return [str(x) for x in (v or [])]


def lineage(user_id: int, conversation_id: int, name: str, _seen: Optional[set] = None) -> List[int]:
    """Oracle query ids behind a dataset (extract -> query_id; analyze -> inputs' lineage)."""
    _seen = _seen if _seen is not None else set()
    meta = datasets.get_meta(user_id, conversation_id, name)
    if not meta or name in _seen:
        return []
    _seen.add(name)
    out: List[int] = []
    if meta.get("kind") == "extract" and meta.get("query_id"):
        out.append(int(meta["query_id"]))
    for inp in meta.get("inputs") or []:
        for q in lineage(user_id, conversation_id, inp, _seen):
            if q not in out:
                out.append(q)
    return out


# --------------------------------------------------------------------------- #
# Views
# --------------------------------------------------------------------------- #

def outline(rep: Dict[str, Any]) -> Dict[str, Any]:
    secs = []
    for s in rep["sections"]:
        kinds: Dict[str, int] = {}
        for b in s["blocks"]:
            kinds[b["type"]] = kinds.get(b["type"], 0) + 1
        secs.append({"id": s["id"], "title": s["title"], "blocks": len(s["blocks"]), "block_types": kinds,
                     "block_ids": [b.get("id") for b in s["blocks"]], **({"brief": s["brief"]} if s.get("brief") else {})})
    last = rep["builds"][-1] if rep.get("builds") else None
    return {"report_id": rep["report_id"], "title": rep["title"], "subtitle": rep.get("subtitle", ""), "status": rep.get("status"),
            "version": rep.get("version"), "kind": rep.get("kind"), "formats": rep.get("formats"), "audience": rep.get("audience", ""),
            "env": rep.get("env"), "db": rep.get("db"), "sections": secs, "citations": len(rep.get("citations", [])),
            "history": (rep.get("history") or [])[-6:],
            "created_at": rep.get("created_at"), "updated_at": rep.get("updated_at"),
            "last_build": {"built_at": last["built_at"], "files": last["files"], "warnings": last.get("warnings", [])} if last else None,
            "theme": {k: v for k, v in (rep.get("theme") or {}).items() if k in ("page", "colors", "logo", "cover", "toc")} if rep.get("theme") else None,
            "usage": "write_section / add_table / add_chart / add_diagram / add_code / add_kpis / add_image fill sections; set_report_theme styles it; "
                     "build_report renders pdf, docx, xlsx, html, md."}


def auto_cite(user_id: int, conversation_id: int, rep: Dict[str, Any]) -> int:
    """A report that cites no query, built in a conversation where queries ran, cites those queries: the appendix lists them (id, purpose, SQL, rows, time) without the
    model having to remember `cite`. Explicit citations always win: nothing is added when the report already cites a query. In memory; the next save keeps it."""
    if all_query_ids(rep):
        return 0
    try:
        from . import queries as _queries
        ids = _queries.list_ok_ids(user_id, conversation_id)
    except Exception:  # noqa: BLE001
        return 0
    for q in ids:
        rep.setdefault("citations", []).append({"query_id": q, "note": "cited automatically: ran in this conversation"})
    return len(ids)


_SQLISH = re.compile(r"^\s*(select|with)\b", re.I | re.M)


def gates(user_id: int, conversation_id: int, rep: Dict[str, Any]) -> List[str]:
    """Quality checks before a build; returned to Claude as warnings (the build still proceeds)."""
    warn: List[str] = []
    auto_cite(user_id, conversation_id, rep)
    try:
        from . import answer_doc
        warn += answer_doc.fidelity_warnings(user_id, conversation_id, rep)          # never silently build a thinner document than the analysis it renders
    except Exception:  # noqa: BLE001
        log.exception("fidelity check failed")
    empty = [s["title"] for s in rep["sections"] if not s["blocks"]]
    if empty:
        warn.append("Empty sections (write them or they are dropped from the output): " + ", ".join(empty))
    for s in rep["sections"]:
        for b in s["blocks"]:
            if b["type"] in ("table", "chart") and b.get("dataset") and not datasets.get_meta(user_id, conversation_id, b["dataset"]):
                warn.append(f"Section {s['id']}: dataset {b['dataset']} no longer exists (block {b.get('id')})")
            if b["type"] == "chart" and not b["spec"].get("title"):
                warn.append(f"Section {s['id']}: a chart has no title")
            if b["type"] in ("table", "chart") and not b.get("caption"):
                warn.append(f"Section {s['id']}: {b['type']} {b.get('id')} has no caption")
    if not any(b["type"] == "markdown" for s in rep["sections"] for b in s["blocks"]):
        warn.append("The report has no narrative text; add write_section blocks that explain the findings")
    has_sql_block = any(b["type"] == "code" and _SQLISH.search(b.get("code") or "") for s in rep["sections"] for b in s["blocks"])
    if not all_query_ids(rep) and not has_sql_block:
        warn.append("No queries are cited (tables/charts from datasets cite automatically; run_query results are cited automatically when the conversation ran queries; "
                    "otherwise use cite, or add the SQL as a code block)")
    return warn


def all_query_ids(rep: Dict[str, Any]) -> List[int]:
    out: List[int] = []
    for s in rep["sections"]:
        for b in s["blocks"]:
            for q in b.get("query_ids") or []:
                if q not in out:
                    out.append(q)
    for c in rep.get("citations", []):
        if c["query_id"] not in out:
            out.append(c["query_id"])
    return out


def record_build(user_id: int, conversation_id: int, rep: Dict[str, Any], files: List[Dict[str, Any]], warnings: List[str]) -> None:
    rep["builds"].append({"built_at": time.time(), "formats": [f["kind"] for f in files], "files": files, "warnings": warnings})
    rep["status"] = "BUILT"
    save(user_id, conversation_id, rep)
    _db_update(rep["report_id"], status="BUILT")
    try:
        with db.app_conn() as conn:
            db.execute(conn, "UPDATE daa_reports SET built_at = SYSTIMESTAMP WHERE report_id = :r", {"r": rep["report_id"]})
            for f in files:
                db.execute(conn, "UPDATE daa_files SET report_id = :r WHERE file_id = :f", {"r": rep["report_id"], "f": f["file_id"]})
    except Exception as exc:  # noqa: BLE001
        log.warning("Could not tag report files: %s", exc)


def delete_all(user_id: int, conversation_id: int) -> None:
    d = get_config().uploads_dir / f"u{user_id}" / f"c{conversation_id}" / "reports"
    if d.exists():
        for p in d.glob("*"):
            try:
                p.unlink()
            except OSError:
                pass
        try:
            d.rmdir()
        except OSError:
            pass
