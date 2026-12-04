"""Access requests from new Spectrum users, kept in Spectrum's own store when the accounts database cannot take them.

A new person asks for access with their Spectrum email and a password. Normally that becomes a `pending` row in CHARTER.APP_USERS and an
administrator approves it. If that insert fails (the accounts database is unreachable, the table refuses the row, the account has no
INSERT privilege ...), the request is queued here instead so it still reaches an administrator: Admin > Users > Pending lists both.
Approving a queued request creates the active account in CHARTER.APP_USERS (the same kind of INSERT as onboarding); if that also fails the
administrator is shown the Oracle error code and the request stays pending.

The password is stored only as a bcrypt hash, exactly as in APP_USERS, and is never logged or returned.
"""
from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

from .platform import store

_ORA = re.compile(r"\b(ORA|DPY|DPI)-\d{4,5}\b")


def ora_code(exc: BaseException) -> str:
    """'ORA-01031' from an Oracle error (or '' when it has none). Only the code: never the message, which can name objects or hosts."""
    m = _ORA.search(f"{exc}")
    return m.group(0) if m else ""


def queue(email: str, display_name: str, password_hash: str, oracle_error: str = "") -> int:
    e = email.strip().lower()
    existing = pending_for(e)
    if existing:
        store.exec_("UPDATE so_access_requests SET display_name = ?, password_hash = ?, created_at = ?, oracle_error = ? WHERE id = ?",
                    ((display_name or e.split("@")[0])[:200], password_hash, time.time(), oracle_error[:40], existing["id"]))
        return int(existing["id"])
    store.exec_("INSERT INTO so_access_requests (email, display_name, password_hash, created_at, status, oracle_error) VALUES (?,?,?,?, 'pending', ?)",
                (e, (display_name or e.split("@")[0])[:200], password_hash, time.time(), oracle_error[:40]))
    r = store.one("SELECT id FROM so_access_requests WHERE email = ? ORDER BY id DESC LIMIT 1", (e,))
    return int(r["id"])


def pending_for(email: str) -> Optional[Dict[str, Any]]:
    return store.one("SELECT * FROM so_access_requests WHERE email = ? AND status = 'pending' ORDER BY id DESC LIMIT 1", (email.strip().lower(),))


def list_pending() -> List[Dict[str, Any]]:
    out = []
    for r in store.rows("SELECT id, email, display_name, created_at, oracle_error FROM so_access_requests WHERE status = 'pending' ORDER BY created_at"):
        out.append({"email": r["email"], "display_name": r["display_name"], "role": "viewer", "status": "pending", "source": "queued",
                    "queued_id": r["id"], "created_at": datetime.fromtimestamp(r["created_at"]), "oracle_error": r.get("oracle_error") or ""})
    return out


def decide(email: str, status: str, by: str, reason: str = "") -> int:
    return store.exec_("UPDATE so_access_requests SET status = ?, decided_by = ?, decided_at = ?, reason = ? WHERE email = ? AND status = 'pending'",
                       (status, by[:200], time.time(), reason[:500], email.strip().lower()))


def refuse_reason(email: str) -> str:
    """'' when a request may be queued; otherwise why not: 'recently-decided' (this address was turned down in the last 24 hours: asking again changes
    nothing) or 'queue-full' (SO_ACCESS_QUEUE_MAX pending requests, default 500, or 3 requests from this address in 24 hours)."""
    import os
    e = email.strip().lower()
    day = time.time() - 86400
    if store.one("SELECT 1 AS x FROM so_access_requests WHERE email = ? AND status = 'rejected' AND decided_at > ?", (e, day)):
        return "recently-decided"
    try:
        cap = int(os.environ.get("SO_ACCESS_QUEUE_MAX") or 500)
    except ValueError:
        cap = 500
    n = store.one("SELECT COUNT(*) AS n FROM so_access_requests WHERE status = 'pending'")["n"]
    mine = store.one("SELECT COUNT(*) AS n FROM so_access_requests WHERE email = ? AND created_at > ?", (e, day))["n"]
    if mine >= 3 and not pending_for(e):
        return "recently-decided"                                      # asked three times today already: the same answer as a turned-down address, so nothing is given away
    return "queue-full" if n >= cap and not pending_for(e) else ""
