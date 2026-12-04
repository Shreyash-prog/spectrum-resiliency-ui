"""Server-Timing for the slow pages: one header the person can copy from DevTools (Network, the request, Timing) and send back.

    t = Timer(); t.mark("db"); ...; t.mark("lint"); response.headers["Server-Timing"] = t.header(source="cache-hit")

Only durations and a source word are sent: no names, no SQL, no values.
"""
from __future__ import annotations

import time
from typing import Dict, Optional


class Timer:
    def __init__(self) -> None:
        self.t0 = self.last = time.perf_counter()
        self.parts: Dict[str, float] = {}

    def mark(self, name: str) -> None:
        now = time.perf_counter()
        self.parts[name] = self.parts.get(name, 0.0) + (now - self.last) * 1000
        self.last = now

    def total_ms(self) -> float:
        return (time.perf_counter() - self.t0) * 1000

    def header(self, source: Optional[str] = None) -> str:
        items = [f"{k};dur={v:.1f}" for k, v in self.parts.items()]
        items.append(f"total;dur={self.total_ms():.1f}")
        if source:
            items.append(f'source;desc="{source}"')
        return ", ".join(items)
