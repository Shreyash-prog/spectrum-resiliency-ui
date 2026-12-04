"""What the Usage details view shows: credits first, tokens second, and for every figure either a real number or the reason it is not available.

Nothing here is estimated. Kiro reports credits (its own `/usage` report, read per person); Claude is metered in tokens and in dollars, with a monthly
cap in dollars. A figure that cannot be computed exactly (tokens left, for either engine) is returned as None with a reason, and the page says so.
"""
from __future__ import annotations

import datetime as dt
import re
import time
from typing import Any, Dict, Optional

from . import budget, kiro_cli

_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def next_month_start(month: str) -> Optional[str]:
    """'2026-11' -> '2026-12-01' (the Claude cap is counted per calendar month, in UTC, see budget.month)."""
    try:
        y, m = (int(x) for x in month.split("-"))
        return dt.date(y + (m == 12), 1 if m == 12 else m + 1, 1).isoformat()
    except (ValueError, AttributeError):
        return None


def _kiro_credits(email: str, refresh: bool) -> Dict[str, Any]:
    if not kiro_cli.connected(email):
        return {"available": False, "reason": "Connect your Kiro account to see credits."}
    u = kiro_cli.usage(email, force=refresh)
    if not u.get("ok"):
        return {"available": False, "reason": u.get("reason") or "Kiro did not report credits."}
    out = {"available": True, "used": u["used"], "limit": u["limit"], "remaining": u["remaining"], "percent": u["percent"],
           "plan": u.get("plan"), "limit_source": u.get("limit_source"), "approximate": bool(u.get("approximate")), "bonus": u.get("bonus"),
           "checked_at": u.get("checked_at")}
    r = u.get("resets_on")
    out["resets_on"] = r if r else None
    out["resets_note"] = None if r else "Kiro did not report a reset date."
    return out


def build(email: str, admin: bool = False, refresh: bool = False) -> Dict[str, Any]:
    engine = kiro_cli.engine_for(email)
    b = budget.summary(email, admin=admin)
    out: Dict[str, Any] = {"engine": engine, "generated_at": time.time()}
    if engine == "kiro":
        out["credits"] = _kiro_credits(email, refresh)
        out["spectrum"] = kiro_cli.activity(email) if kiro_cli.connected(email) else None
        out["tokens"] = {"available": False, "used": None, "remaining": None, "limit": None,
                         "reason": "Kiro meters usage in credits and does not report tokens."}
        out["claude"] = None
        return out
    tk = (b.get("tokens") or {})
    out["credits"] = {"available": False, "reason": "Credits apply to Kiro. Your AI engine is Claude, which is metered in tokens and dollars."}
    out["spectrum"] = None
    out["tokens"] = {"available": True, "used": int(tk.get("total") or 0), "input": int(tk.get("input") or 0), "output": int(tk.get("output") or 0),
                     "cache_read": int(tk.get("cache_read") or 0), "remaining": None, "limit": None,
                     "reason": "The monthly limit is set in dollars, so tokens remaining cannot be computed exactly.",
                     "scope": b.get("scope")}
    out["claude"] = {"month": b.get("month"), "budget_usd": b.get("budget_usd"), "spent_usd": b.get("spent_usd"), "remaining_usd": b.get("remaining_usd"),
                     "percent": b.get("percent"), "blocked": b.get("blocked"), "resets_on": next_month_start(b.get("month") or ""), "scope": b.get("scope")}
    return out

