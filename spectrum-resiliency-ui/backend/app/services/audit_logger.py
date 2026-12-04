"""
Audit logging service.

Writes structured records to logs/audit.log for every create/update/delete.
Captures: timestamp, user email, action, key, before/after JSON.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from ..config import settings
from ..utils.logger import get_audit_logger


def _now() -> str:
    return datetime.utcnow().isoformat() + "Z"


def record(*, user: str, action: str,
           workflow_nm: str, mapping_nm: str, job_nm: str,
           before: Optional[Dict[str, Any]] = None,
           after: Optional[Dict[str, Any]] = None,
           extra: Optional[Dict[str, Any]] = None) -> None:
    if not settings.feature_toggles.get("enable_audit_log", True):
        return
    payload = {
        "ts": _now(),
        "user": user,
        "action": action,
        "key": {
            "workflow_nm": workflow_nm,
            "mapping_nm": mapping_nm,
            "job_nm": job_nm,
        },
        "before": before,
        "after": after,
        "extra": extra or {},
    }
    get_audit_logger().info(json.dumps(payload, default=str))


def read_recent(limit: int = 200) -> list[Dict[str, Any]]:
    """Read tail of audit.log and return parsed entries (newest first)."""
    from ..utils.logger import log_dir_path
    path = log_dir_path() / settings.logging.get("audit_file", "audit.log")
    if not path.exists():
        return []

    out: list[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        lines = fh.readlines()
    for raw in reversed(lines[-limit * 4:]):  # over-read; some lines may be malformed
        # log line: 'TS | LEVEL | logger | <json>'
        try:
            json_part = raw.split(" | ", 3)[-1].strip()
            entry = json.loads(json_part)
            out.append(entry)
            if len(out) >= limit:
                break
        except Exception:                            # noqa: BLE001
            continue
    return out
