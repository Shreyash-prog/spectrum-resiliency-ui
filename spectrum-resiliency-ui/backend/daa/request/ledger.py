"""
The conversation ledger: everything this conversation produced or received, as one flat list of references the
inference can resolve "the PDF", "that dashboard", "the second chart", "the sales extract" or an unnamed "add a
section on returns" against.

Items (newest first inside each kind):
  document   planned documents / reports (report_id, title, kind, formats, version, built files)
  dashboard  dashboards (dashboard_id, title, version, panels, last build)
  visual     Visual Studio visuals (visual_id, title, route, version)
  chart      charts shown in answers (message ref m<id>#<n>, title, type) -- render_chart specs
  file       generated files (file_id, name, kind) -- pdf/xlsx/csv/sql/md/html/png ...
  dataset    extracted datasets (name, rows, purpose)
  upload     files the user attached (doc_id, name, kind, tables) -- the "extracts" asks are usually about
  turn       previous user questions (message_id, text, task types) -- for "the earlier question" / follow-ups

Every item carries: kind, id, title, tokens (for title matching), when (sortable string), order (0 = newest of its
kind), and kind-specific fields. All reads are best effort; a failing source contributes nothing.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

log = logging.getLogger("daa.request.ledger")

TOKEN_STOP = set("the a an of for on in by and or to with from at as is are was were be this that these those it its my our your report document dashboard chart "
                 "visual file pdf excel xlsx csv sql png docx html md data dataset extract version v1 v2 v3 new old".split())


def tokens(text: str) -> List[str]:
    """Lower-case content words of a title / file name ('SALES_PERFORMANCE_v2.xlsx' -> ['sales', 'performance'])."""
    text = re.sub(r"\.(xlsx|docx|pdf|csv|sql|txt|md|html|png|jpe?g|svg|zip|json)$", "", str(text or "").lower())
    text = text.replace("__", " ").replace("_", " ").replace("-", " ")
    return [t for t in re.findall(r"[a-z][a-z0-9]{1,}", text) if t not in TOKEN_STOP][:16]


def collect(user_id: int, conversation_id: int, history_messages: int = 0) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    if user_id is None or conversation_id is None:
        return {"items": items, "turns": []}
    items += _documents(user_id, conversation_id)
    items += _dashboards(user_id, conversation_id)
    items += _visuals(user_id, conversation_id)
    items += _datasets(user_id, conversation_id)
    items += _uploads(user_id, conversation_id)
    msgs = _messages(user_id, conversation_id)
    items += msgs["charts"] + msgs["files"]
    # files without a report, from daa_files, in case the message blocks were trimmed
    items += [f for f in _files(user_id, conversation_id) if not any(x["kind"] == "file" and x["id"] == f["id"] for x in items)]
    for kind in {x["kind"] for x in items}:
        same = [x for x in items if x["kind"] == kind]
        same.sort(key=lambda x: str(x.get("when") or ""), reverse=True)
        for i, x in enumerate(same):
            x["order"] = i
    return {"items": items, "turns": msgs["turns"]}


def summary(led: Dict[str, Any]) -> Dict[str, Any]:
    """Compact form kept in the brief JSON."""
    counts: Dict[str, int] = {}
    for x in led.get("items") or []:
        counts[x["kind"]] = counts.get(x["kind"], 0) + 1
    newest = {}
    for x in led.get("items") or []:
        if x.get("order") == 0:
            newest[x["kind"]] = {"id": x["id"], "title": (x.get("title") or "")[:80]}
    return {"counts": counts, "newest": newest, "turns": len(led.get("turns") or [])}


def by_kind(led: Dict[str, Any], *kinds: str) -> List[Dict[str, Any]]:
    out = [x for x in (led.get("items") or []) if x["kind"] in kinds]
    out.sort(key=lambda x: (x.get("order", 0), x["kind"]))
    return out


def describe(item: Dict[str, Any]) -> str:
    k = item["kind"]
    t = item.get("title") or item.get("name") or ""
    if k == "document":
        return f"document report_id {item['id']} \"{t}\" ({item.get('doc_kind') or 'report'}, v{item.get('version') or 1}, {', '.join(item.get('formats') or []) or 'no format yet'}" + (", built" if item.get("built") else ", not built yet") + ")"
    if k == "dashboard":
        return f"dashboard_id {item['id']} \"{t}\" (v{item.get('version') or 1}, {item.get('panels') or 0} panels" + (", built" if item.get("built") else ", not built yet") + ")"
    if k == "visual":
        return f"visual_id {item['id']} \"{t}\" ({item.get('route')}, v{item.get('version') or 1})"
    if k == "chart":
        return f"chart {item['id']} \"{t}\" ({item.get('chart_type')}; list_charts shows the spec)"
    if k == "file":
        return f"file_id {item['id']} {t} ({item.get('file_kind')})"
    if k == "dataset":
        return f"dataset '{item['id']}' ({item.get('rows')} rows" + (f"; {item.get('purpose')}" if item.get("purpose") else "") + ")"
    if k == "upload":
        return f"doc_id {item['id']} {t} ({item.get('doc_kind') or 'file'}" + (f"; tables: {', '.join(item['tables'][:4])}" if item.get("tables") else "") + ")"
    return f"{k} {item['id']} {t}"


# --------------------------------------------------------------------------- #
# Sources
# --------------------------------------------------------------------------- #

def _documents(u: int, c: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        from .. import report
        for o in report.list_for_conversation(u, c):
            last = o.get("last_build") or {}
            files = last.get("files") or []
            out.append({"kind": "document", "id": int(o["report_id"]), "title": o.get("title") or "", "tokens": tokens(o.get("title") or ""),
                        "when": str(o.get("updated_at") or o.get("created_at") or ""), "version": o.get("version") or 1, "doc_kind": o.get("kind") or "report",
                        "formats": list(o.get("formats") or []) or sorted({str(f.get("kind") or f.get("format") or "") for f in files if isinstance(f, dict)} - {""}),
                        "built": bool(files), "sections": [s.get("title") for s in o.get("sections") or []][:20], "audience": o.get("audience") or "",
                        "file_ids": [int(f["file_id"]) for f in files if isinstance(f, dict) and f.get("file_id")]})
    except Exception as exc:  # noqa: BLE001
        log.debug("ledger documents: %s", exc)
    return out


def _dashboards(u: int, c: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        from ..dashboard import spec as dspec
        for o in dspec.list_for_conversation(u, c):
            out.append({"kind": "dashboard", "id": int(o["dashboard_id"]), "title": o.get("title") or "", "tokens": tokens(o.get("title") or ""),
                        "when": str(o.get("updated_at") or o.get("created_at") or ""), "version": o.get("version") or 1, "panels": len(o.get("panels") or []),
                        "built": bool(o.get("last_build")), "datasets": sorted({p.get("dataset") for p in (o.get("panels") or []) if p.get("dataset")}),
                        "panel_titles": [p.get("title") for p in o.get("panels") or []][:24]})
    except Exception as exc:  # noqa: BLE001
        log.debug("ledger dashboards: %s", exc)
    return out


def _visuals(u: int, c: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        from ..visuals import spec as vspec
        for o in vspec.list_for_conversation(u, c):
            out.append({"kind": "visual", "id": int(o["visual_id"]), "title": o.get("title") or "", "tokens": tokens(o.get("title") or ""),
                        "when": str(o.get("updated_at") or o.get("created_at") or ""), "version": o.get("version") or 1, "route": o.get("route"),
                        "chart_type": (o.get("spec") or {}).get("type") if isinstance(o.get("spec"), dict) else o.get("template")})
    except Exception as exc:  # noqa: BLE001
        log.debug("ledger visuals: %s", exc)
    return out


def _datasets(u: int, c: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        from .. import datasets
        for m in datasets.brief_list(u, c):
            out.append({"kind": "dataset", "id": m["name"], "title": m["name"], "tokens": tokens(m["name"]) + tokens(m.get("purpose") or "")[:6],
                        "when": str(m.get("created_at") or ""), "rows": m.get("rows"), "columns": list(m.get("columns") or [])[:40], "purpose": (m.get("purpose") or "")[:120],
                        "ds_kind": m.get("kind")})
    except Exception as exc:  # noqa: BLE001
        log.debug("ledger datasets: %s", exc)
    return out


def _uploads(u: int, c: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        from .. import documents
        for d in documents.list_for_conversation(c, u)[-24:]:
            name = str(d.get("file_name") or "")
            low = name.lower()
            kind = "image" if d.get("extract_status") == "IMAGE" or low.endswith((".png", ".jpg", ".jpeg", ".svg", ".webp")) else \
                "spreadsheet" if low.endswith((".xlsx", ".xls", ".csv")) else "sql" if low.endswith(".sql") else "document" if low.endswith((".docx", ".pdf", ".md", ".txt")) else "file"
            item = {"kind": "upload", "id": int(d["doc_id"]), "title": name, "tokens": tokens(name.split("__")[-1]), "when": str(d.get("created_at") or d.get("uploaded_at") or ""),
                    "doc_kind": kind, "status": d.get("extract_status"), "tables": [], "message_id": d.get("message_id")}
            try:
                o = documents.outline(int(d["doc_id"]), u)
                ents = (o.get("entities") or {}) if isinstance(o, dict) else {}
                item["tables"] = [str(t).lower() for t in (ents.get("tables") or [])[:12]]
                if o.get("kind"):
                    item["doc_kind"] = o["kind"]
            except Exception:  # noqa: BLE001
                pass
            out.append(item)
    except Exception as exc:  # noqa: BLE001
        log.debug("ledger uploads: %s", exc)
    return out


def _files(u: int, c: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        from .. import db
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT file_id, file_name, kind, created_at, message_id, report_id FROM (SELECT file_id, file_name, kind, created_at, message_id, report_id "
                                      "FROM daa_files WHERE conversation_id = :c AND user_id = :u ORDER BY file_id DESC FETCH FIRST 60 ROWS ONLY) ORDER BY file_id DESC",
                                {"c": c, "u": u})
        for r in rows:
            out.append({"kind": "file", "id": int(r["file_id"]), "title": str(r["file_name"]), "tokens": tokens(str(r["file_name"])), "when": str(r.get("created_at") or ""),
                        "file_kind": str(r.get("kind") or "").lower(), "message_id": r.get("message_id"), "report_id": r.get("report_id")})
    except Exception as exc:  # noqa: BLE001
        log.debug("ledger files: %s", exc)
    return out


def _messages(u: int, c: int) -> Dict[str, List[Dict[str, Any]]]:
    """Charts, visuals and files from the saved assistant messages; previous user questions."""
    res: Dict[str, List[Dict[str, Any]]] = {"charts": [], "files": [], "turns": []}
    try:
        from .. import db
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT message_id, role, content, brief, created_at FROM (SELECT message_id, role, content, brief, created_at FROM daa_messages "
                                      "WHERE conversation_id = :c ORDER BY message_id DESC FETCH FIRST 40 ROWS ONLY) ORDER BY message_id DESC", {"c": c})
    except Exception as exc:  # noqa: BLE001
        log.debug("ledger messages: %s", exc)
        return res
    for r in rows:
        raw = r.get("content")
        if hasattr(raw, "read"):
            raw = raw.read()
        when = str(r.get("created_at") or "") or f"m{int(r['message_id']):012d}"
        if r.get("role") == "user":
            text = str(raw or "")
            if text.startswith("["):
                try:
                    blocks = json.loads(text)
                    text = " ".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
                except (json.JSONDecodeError, TypeError):
                    pass
            brief_raw = r.get("brief")
            if hasattr(brief_raw, "read"):
                brief_raw = brief_raw.read()
            types: List[str] = []
            primary = None
            try:
                b = json.loads(str(brief_raw)) if brief_raw else {}
                types = list(b.get("task_types") or [])[:6]
                primary = (b.get("understanding") or {}).get("primary")
            except (json.JSONDecodeError, TypeError):
                pass
            res["turns"].append({"message_id": int(r["message_id"]), "text": text[:300], "task_types": types, "primary": primary, "when": when})
            continue
        try:
            blocks = json.loads(str(raw or "[]"))
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(blocks, list):
            continue
        n = 0
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "chart" and isinstance(b.get("chart"), dict):
                n += 1
                sp = b["chart"]
                res["charts"].append({"kind": "chart", "id": f"m{r['message_id']}#{n}", "title": sp.get("title") or "", "tokens": tokens(sp.get("title") or ""), "when": when,
                                      "chart_type": sp.get("type"), "message_id": int(r["message_id"]), "dataset": sp.get("dataset")})
            elif b.get("type") == "visual" and isinstance(b.get("visual"), dict) and b["visual"].get("file_id") and not b["visual"].get("visual_id"):
                res["charts"].append({"kind": "chart", "id": f"m{r['message_id']}#visual", "title": b["visual"].get("title") or "", "tokens": tokens(b["visual"].get("title") or ""),
                                      "when": when, "chart_type": "html_visual", "message_id": int(r["message_id"]), "file_id": b["visual"].get("file_id")})
            elif b.get("type") == "file" and isinstance(b.get("file"), dict) and b["file"].get("file_id"):
                f = b["file"]
                res["files"].append({"kind": "file", "id": int(f["file_id"]), "title": str(f.get("file_name") or ""), "tokens": tokens(str(f.get("file_name") or "")), "when": when,
                                     "file_kind": str(f.get("kind") or "").lower(), "message_id": int(r["message_id"]), "report_id": f.get("report_id")})
    return res
