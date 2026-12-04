"""
Query results kept on disk, one JSON file per daa_query_log row:

    <uploads_dir>/u<user>/c<conversation>/q/<query_id>.json

Why: Claude Code relays tool results to the UI through its stream, and large results can be
truncated there; and the UI should show the rows of past conversations, not only the SQL.
The files hold at most row_cap rows (the same cap Claude saw) and are removed with the conversation.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional

from .config import TargetConfig, get_config

log = logging.getLogger("daa.queries")


def _dir(user_id: int, conversation_id: int) -> Path:
    d = get_config().uploads_dir / f"u{user_id}" / f"c{conversation_id}" / "q"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def save_result(user_id: int, conversation_id: int, query_id: int, target: TargetConfig, qr: Any, purpose: str) -> None:
    data = {"query_id": query_id, "env": target.env, "db": target.db, "sql": qr.sql, "purpose": purpose or "",
            "status": qr.status, "error": qr.error, "columns": qr.columns, "rows": qr.rows,
            "row_count": qr.row_count, "truncated": qr.truncated, "elapsed_ms": qr.elapsed_ms,
            "fingerprint": sql_fingerprint(qr.sql)}
    path = _dir(user_id, conversation_id) / f"{query_id}.json"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, default=str, ensure_ascii=False)


def load_result(user_id: int, conversation_id: int, query_id: int) -> Optional[Dict[str, Any]]:
    path = get_config().uploads_dir / f"u{user_id}" / f"c{conversation_id}" / "q" / f"{query_id}.json"
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None


def list_ok_ids(user_id: int, conversation_id: int, limit: int = 40) -> list:
    """Ids of the queries that ran successfully in this conversation (oldest first, the newest `limit`), read from the saved results."""
    d = get_config().uploads_dir / f"u{user_id}" / f"c{conversation_id}" / "q"
    ids = []
    try:
        for f in d.glob("*.json"):
            if not f.stem.isdigit():
                continue
            try:
                with open(f, encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, json.JSONDecodeError):
                continue
            if str(data.get("status") or "OK").upper() in ("OK", "SUCCESS", "SUCCEEDED"):
                ids.append(int(f.stem))
    except OSError:
        return []
    return sorted(ids)[-limit:]


def as_event(data: Dict[str, Any]) -> Dict[str, Any]:
    """Shape the UI's query card expects."""
    return {"query_id": data.get("query_id"), "sql": data.get("sql", ""), "purpose": data.get("purpose", ""),
            "status": data.get("status", "OK"), "error": data.get("error"), "columns": data.get("columns"),
            "rows": data.get("rows"), "row_count": data.get("row_count", 0), "truncated": bool(data.get("truncated")),
            "elapsed_ms": data.get("elapsed_ms", 0)}


# --------------------------------------------------------------------------- #
# Result reuse (v7): the same SELECT asked again in the same conversation within a few minutes (the agent re-reading a
# result, a chart then a file from the same query) is answered from the saved result, not from Oracle.
# --------------------------------------------------------------------------- #

import hashlib
import re as _re
import time as _time


def sql_fingerprint(sql: str) -> str:
    norm = _re.sub(r"\s+", " ", (sql or "").strip().rstrip(";")).strip().upper()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:24]


def find_recent(user_id: int, conversation_id: int, target: TargetConfig, sql: str, max_age_sec: int) -> Optional[Dict[str, Any]]:
    """A saved OK result of the identical statement on the same target, newer than max_age_sec, else None."""
    d = get_config().uploads_dir / f"u{user_id}" / f"c{conversation_id}" / "q"
    if not d.is_dir() or max_age_sec <= 0:
        return None
    fp = sql_fingerprint(sql)
    now = _time.time()
    best: Optional[Dict[str, Any]] = None
    try:
        for p in sorted(d.glob("*.json"), key=lambda x: -x.stat().st_mtime)[:60]:
            if now - p.stat().st_mtime > max_age_sec:
                break
            try:
                with open(p, encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, json.JSONDecodeError):
                continue
            if data.get("status") != "OK" or data.get("env") != target.env or data.get("db") != target.db:
                continue
            if data.get("fingerprint") == fp or sql_fingerprint(data.get("sql", "")) == fp:
                data["age_sec"] = int(now - p.stat().st_mtime)
                best = data
                break
    except OSError:
        return None
    return best
