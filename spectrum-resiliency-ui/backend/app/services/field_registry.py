"""
Field registry = curated YAML (config/field_registry.yaml, under version
control) + overlay (state/field_registry_overlay.json, written by the
scanner and by admins from the UI).

The overlay holds:
  fields_added     {fw: {path: field}}      new keys discovered by the scanner
  field_overrides  {fw: {path: {...}}}      status/label/tier/section edits
  scans            [report, ...]            last 30 scan reports (summaries)

Writes go through ``exclusive()`` (fcntl file lock) so the two uvicorn
workers and the daily scheduler never clobber each other.
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import yaml

from ..config import CONFIG_DIR
from ..utils.logger import get_logger

log = get_logger("field_registry")

_MEM_LOCK = threading.RLock()
_CACHE: Dict[str, Any] = {"key": None, "data": None}
EDITABLE = {"label", "tier", "section", "help", "status", "hidden", "default", "derive", "enum",
            "required", "visible_when", "widget", "placeholder"}


def state_dir() -> Path:
    d = Path(os.environ.get("COX_EH_STATE_DIR") or (CONFIG_DIR.parent / "state"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _registry_path() -> Path:
    return Path(os.environ.get("COX_EH_FIELD_REGISTRY") or (CONFIG_DIR / "field_registry.yaml"))


def _overlay_path() -> Path:
    return state_dir() / "field_registry_overlay.json"


@contextlib.contextmanager
def exclusive(name: str = "registry", blocking: bool = True) -> Iterator[bool]:
    """Cross-process lock. Yields True when acquired (False if non-blocking and busy)."""
    path = state_dir() / f".{name}.lock"
    fh = open(path, "a+")
    got = False
    try:
        try:
            import fcntl
            flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
            fcntl.flock(fh.fileno(), flags)
            got = True
        except (ImportError, OSError):
            got = blocking            # no fcntl (Windows dev box): best effort
        # flock locks belong to the open file description, so this also
        # serialises threads of the same process (each call opens its own fd).
        yield got
    finally:
        if got:
            try:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except (ImportError, OSError):
                pass
        fh.close()


def _read_overlay() -> Dict[str, Any]:
    p = _overlay_path()
    if not p.exists():
        return {"fields_added": {}, "field_overrides": {}, "scans": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("overlay unreadable (%s) - starting fresh", exc)
        data = {}
    data.setdefault("fields_added", {})
    data.setdefault("field_overrides", {})
    data.setdefault("scans", [])
    return data


def _write_overlay(data: Dict[str, Any]) -> None:
    p = _overlay_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, p)
    with _MEM_LOCK:
        _CACHE["key"] = None


def load() -> Dict[str, Any]:
    """Merged registry (cached until either file changes)."""
    rp, op = _registry_path(), _overlay_path()
    key = (rp.stat().st_mtime if rp.exists() else 0, op.stat().st_mtime if op.exists() else 0)
    with _MEM_LOCK:
        if _CACHE["key"] == key and _CACHE["data"] is not None:
            return _CACHE["data"]
    base = yaml.safe_load(rp.read_text(encoding="utf-8")) if rp.exists() else {"frameworks": {}}
    overlay = _read_overlay()
    reg = copy.deepcopy(base)
    for fw, block in reg.get("frameworks", {}).items():
        fields = block.setdefault("fields", [])
        by_path = {f["path"]: f for f in fields}
        for path, f in (overlay["fields_added"].get(fw) or {}).items():
            if path not in by_path:
                nf = {"tier": "advanced", "section": _section_guess(block, path), **f, "origin": "scanner"}
                fields.append(nf)
                by_path[path] = nf
        for path, ov in (overlay["field_overrides"].get(fw) or {}).items():
            if path in by_path:
                if by_path[path].get("derive_locked"):
                    # environment-driven defaults (GPG keyring/recipient): a learned lookup must not replace them
                    ov = {k: v for k, v in ov.items() if k not in ("derive", "derive_origin", "learned_pairs")}
                by_path[path].update(ov)
    reg["last_scan"] = overlay["scans"][0] if overlay["scans"] else None
    with _MEM_LOCK:
        _CACHE.update({"key": key, "data": reg})
    return reg


def _section_guess(block: Dict[str, Any], path: str) -> str:
    """Put a discovered key in the section of its closest known sibling."""
    parent = path.rsplit(".", 1)[0] if "." in path else ""
    best = None
    for f in block.get("fields", []):
        if parent and f["path"].startswith(parent + "."):
            best = f.get("section")
            break
    return best or (block.get("sections") or [{"id": "runtime"}])[-1]["id"]


def apply_scan(report: Dict[str, Any], actor: str) -> None:
    with exclusive():
        ov = _read_overlay()
        now = datetime.now().isoformat(timespec="seconds")
        for fw, d in report.get("frameworks", {}).items():
            added = ov["fields_added"].setdefault(fw, {})
            overrides = ov["field_overrides"].setdefault(fw, {})
            for a in d.get("added", []):
                leaf = a["path"].split(".")[-1].replace("[]", "")
                added[a["path"]] = {
                    "path": a["path"], "label": leaf.replace("_", " ").capitalize(),
                    "type": a.get("type", "string"), "status": a.get("status", "available"),
                    "usage_pct": a.get("usage_pct"), "examples": a.get("examples"),
                    "help": ("Discovered in framework code by the scanner" if a["source"].startswith("code")
                             else "Found in stored configs but not in the field registry"),
                    "discovered_at": now, "discovered_by": actor,
                }
            for r in d.get("retired", []):
                overrides.setdefault(r["path"], {}).update(
                    {"status": "deprecated", "deprecated_by": "scanner", "deprecated_at": now,
                     "help": "Retired: no longer read by the framework code (scanner)."})
            for r in d.get("revived", []):
                overrides.setdefault(r["path"], {}).update({"status": "active", "deprecated_by": None})
        _write_overlay(ov)


def apply_learned(learned: Dict[str, Dict[str, Dict[str, Any]]]) -> None:
    """Store derivations learned from stored configs; an admin-set derive always wins."""
    with exclusive():
        ov = _read_overlay()
        for fw, maps in learned.items():
            overrides = ov["field_overrides"].setdefault(fw, {})
            for path, o in overrides.items():
                if o.get("derive_origin") == "learned" and path not in maps:
                    for k in ("derive", "derive_origin", "learned_pairs"):
                        o.pop(k, None)
            for path, m in maps.items():
                cur = overrides.setdefault(path, {})
                if "derive" in cur and cur.get("derive_origin") != "learned":
                    continue
                cur.update(m)
        _write_overlay(ov)


def record_scan(report: Dict[str, Any]) -> None:
    summary = {k: report.get(k) for k in ("started_at", "triggered_by", "env", "changes", "applied",
                                          "duration_ms", "errors")}
    summary["frameworks"] = {
        fw: {"added": d["added"][:200], "retired": d["retired"][:200], "revived": d["revived"],
             "configs_scanned": d.get("configs_scanned"), "code_scanned": d.get("code_scanned"),
             "code_keys": d.get("code_keys"), "learned": sorted(d.get("learned") or {})}
        for fw, d in report.get("frameworks", {}).items()}
    with exclusive():
        ov = _read_overlay()
        ov["scans"] = [summary] + ov["scans"][:29]
        _write_overlay(ov)


def last_scan() -> Optional[Dict[str, Any]]:
    scans = _read_overlay()["scans"]
    return scans[0] if scans else None


def scan_history() -> List[Dict[str, Any]]:
    return _read_overlay()["scans"]


def update_field(fw: str, path: str, changes: Dict[str, Any], actor: str) -> Dict[str, Any]:
    reg = load()
    if fw not in reg["frameworks"]:
        raise KeyError(f"unknown framework {fw}")
    if not any(f["path"] == path for f in reg["frameworks"][fw]["fields"]):
        raise KeyError(f"unknown field {path}")
    clean = {k: v for k, v in changes.items() if k in EDITABLE}
    if "tier" in clean and clean["tier"] not in ("major", "advanced"):
        raise ValueError("tier must be major or advanced")
    if "status" in clean and clean["status"] not in ("active", "available", "deprecated", "orphan"):
        raise ValueError("invalid status")
    with exclusive():
        ov = _read_overlay()
        entry = ov["field_overrides"].setdefault(fw, {}).setdefault(path, {})
        entry.update(clean)
        if "derive" in clean:
            entry["derive_origin"] = "admin"
            entry.pop("learned_pairs", None)
        entry["edited_by"] = actor
        entry["edited_at"] = datetime.now().isoformat(timespec="seconds")
        _write_overlay(ov)
    return next(f for f in load()["frameworks"][fw]["fields"] if f["path"] == path)


def reset_field(fw: str, path: str) -> None:
    with exclusive():
        ov = _read_overlay()
        (ov["field_overrides"].get(fw) or {}).pop(path, None)
        _write_overlay(ov)
