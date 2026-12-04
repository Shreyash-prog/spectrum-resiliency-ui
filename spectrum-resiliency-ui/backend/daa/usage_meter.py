"""A running total of the tokens a Claude Code run has used, kept from the stream itself.

`claude -p --output-format stream-json` reports usage on every assistant message and once more, summed, on the final `result` event. A run that dies
before its `result` (a crash, Stop, a timeout, a lost working folder) used to be recorded with no tokens at all ("Claude sonnet - 0 tokens", the month
meter unmoved). The meter keeps what the stream has shown so far, so every exit path can record it.

Pure: feed() takes one parsed stream-json event; totals() is the usage so far in the API's own key names. Used by the Data Analysis Agent's runner and by
Spectrum's own Claude agent (app/copilot/claude_direct.py).
"""
from __future__ import annotations

from typing import Any, Dict, Optional

KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


def total(usage: Optional[Dict[str, Any]]) -> int:
    u = usage or {}
    return sum(int(u.get(k) or 0) for k in KEYS if isinstance(u.get(k) or 0, (int, float)))


class UsageMeter:
    def __init__(self) -> None:
        self._open: Dict[str, Dict[str, int]] = {}       # message id -> the largest counts seen for it (one message arrives in several events)
        self._closed: Dict[str, int] = {}                # the summed usage of processes that ended with a `result`
        self._cur: Optional[str] = None
        self.cost_usd: float = 0.0                       # the summed total_cost_usd of the `result` events seen
        self.results = 0

    def _note(self, mid: Optional[str], u: Any) -> None:
        if not isinstance(u, dict):
            return
        slot = self._open.setdefault(str(mid or f"m{len(self._open)}"), {})
        for k in KEYS:
            v = u.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v > slot.get(k, 0):
                slot[k] = int(v)

    def feed(self, ev: Any) -> None:
        if not isinstance(ev, dict):
            return
        t = ev.get("type")
        if t == "assistant":
            msg = ev.get("message") or {}
            if isinstance(msg, dict):
                self._note(msg.get("id") or self._cur, msg.get("usage"))
        elif t == "stream_event":
            e = ev.get("event") or {}
            if e.get("type") == "message_start":
                m = e.get("message") or {}
                self._cur = m.get("id") or f"s{len(self._open)}"
                self._note(self._cur, m.get("usage"))
            elif e.get("type") == "message_delta":
                self._note(self._cur, e.get("usage"))
        elif t == "result":
            u = ev.get("usage")
            if isinstance(u, dict) and total(u) > 0:      # the process's own sum replaces the per-message counts kept for it
                for k in KEYS:
                    self._closed[k] = self._closed.get(k, 0) + int(u.get(k) or 0)
                self._open.clear()
            try:
                self.cost_usd += float(ev.get("total_cost_usd") or 0)
            except (TypeError, ValueError):
                pass
            self.results += 1
            self._cur = None

    def totals(self) -> Dict[str, int]:
        out = dict(self._closed)
        for slot in self._open.values():
            for k, v in slot.items():
                out[k] = out.get(k, 0) + v
        return {k: out[k] for k in KEYS if out.get(k)}

    def any(self) -> bool:
        return total(self.totals()) > 0
