"""What a file Spectrum's own agent built REALLY contains, read back from the stored file (daa/manifest.py does the reading; it is pure and shared by both engines).

  for_bytes(kind, data, ...)     the manifest of freshly built bytes, with charts_requested / charts_written and plain-word warnings
  of_report(actor, ref)          the manifest of a stored file of this person, by report id (RPT-...) or by its title, read from disk
  for_card(actor, card)          a file card of this run with its manifest attached (for the checks that run after an answer)

Nothing here trusts the request: every count comes from the file itself.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from ..platform import store


def _m():
    from daa import manifest
    return manifest


def for_bytes(kind: str, data: bytes, charts_requested: int = 0, chart_problems: Optional[List[str]] = None, content: Any = None) -> Dict[str, Any]:
    m = _m()
    return m.with_request(m.manifest(kind, data), kind, content, charts_requested, chart_problems)


def summary(man: Dict[str, Any]) -> str:
    return _m().summary(man)


def of_report(actor: str, ref: Any) -> Dict[str, Any]:
    """{report_id, title, format, bytes, manifest, summary} for one of this person's stored files. Raises ValueError (safe to show) when there is none."""
    ref_s = str(ref if ref is not None else "").strip()
    if not ref_s:
        raise ValueError("Say which file: its id (RPT-...) or its title.")
    row = store.one("SELECT report_id, owner, title, kind, path FROM so_reports WHERE report_id = ?", (ref_s,))
    if row and str(row["owner"]).lower() != str(actor).lower():
        row = None
    if not row:
        want = re.sub(r"\.[a-z0-9]{1,5}$", "", ref_s.lower())
        rows = store.rows("SELECT report_id, owner, title, kind, path FROM so_reports WHERE owner = ? ORDER BY created_at DESC LIMIT 200", (actor,))
        row = next((r for r in rows if str(r["title"]).lower() == ref_s.lower()), None) or next((r for r in rows if re.sub(r"\.[a-z0-9]{1,5}$", "", str(r["title"]).lower()) == want), None)
    if not row:
        raise ValueError(f"No file {ref_s!r} of yours was found. Use the report_id the build returned (RPT-...) or its exact title.")
    man = _m().manifest_of_path(str(row["path"] or ""), str(row["kind"] or ""))
    return {"report_id": row["report_id"], "title": row["title"], "format": row["kind"], "bytes": man.get("size_bytes"), "manifest": man, "summary": summary(man)}


def for_card(actor: str, card: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """{file_name, manifest} for a file card of this run (a Spectrum report id), or None when it cannot be read. Never raises."""
    try:
        rid = str((card or {}).get("report_id") or "")
        if not rid or rid.startswith("daa-"):
            return None
        if isinstance(card.get("manifest"), dict):
            return {"file_name": card.get("title") or rid, "manifest": card["manifest"]}
        r = of_report(actor, rid)
        return {"file_name": r["title"], "manifest": r["manifest"]}
    except Exception:  # noqa: BLE001
        return None
