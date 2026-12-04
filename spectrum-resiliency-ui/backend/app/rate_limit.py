"""A small in-memory sliding-window limiter for the public auth endpoints (sign-in, sign-up, the Cox ID move, the strength meter).

The accounts database already locks an ACCOUNT after repeated wrong passwords (COX_EH_LOGIN_RATE_LIMIT / COX_EH_LOGIN_LOCKOUT_MIN). This adds what that
cannot do: a limit per client address and per email on the endpoints that have no account to lock (sign-up, move tickets, the strength meter, unknown
sign-ins). Per process: with several workers the effective limit is a small multiple, which is fine for a brute-force brake.

SO_RATE_LIMIT=off switches it off (tests); SO_RATE_LIMIT_SCALE=2 doubles every limit (a busy shared NAT, say).
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from typing import Deque, Dict, Tuple

from fastapi import HTTPException

_LOCK = threading.Lock()
_HITS: Dict[Tuple[str, str], Deque[float]] = {}
_LAST_SWEEP = 0.0

# bucket -> (limit, window seconds)
POLICY: Dict[str, Tuple[int, int]] = {
    "login.ip": (60, 600), "login.email": (20, 600), "login.unknown": (5, 900),
    "signup.ip": (10, 3600), "signup.email": (5, 3600),
    "migrate.ip": (30, 600), "migrate.who": (10, 600),
    "migrate_start.ip": (30, 600),
    "strength.ip": (120, 60),
    "ask.user": (30, 300),
    "config_ai.user": (20, 600),                              # Configurator "Generate with AI": requests per person (each may make a few model calls)
}


def enabled() -> bool:
    return os.environ.get("SO_RATE_LIMIT", "on").strip().lower() not in ("off", "0", "no", "false")


def _scale() -> float:
    try:
        return max(0.1, float(os.environ.get("SO_RATE_LIMIT_SCALE") or 1))
    except ValueError:
        return 1.0


def reset() -> None:
    with _LOCK:
        _HITS.clear()


def hit(bucket: str, key: str) -> None:
    """Count one request in `bucket` for `key`; raise 429 (with Retry-After) when the window is full."""
    if not enabled() or not key:
        return
    limit, window = POLICY[bucket]
    limit = max(1, int(limit * _scale()))
    now = time.monotonic()
    k = (bucket, key.lower())
    with _LOCK:
        global _LAST_SWEEP
        if now - _LAST_SWEEP > 300:                          # forget keys that have been quiet for a full window
            _LAST_SWEEP = now
            for kk in [kk for kk, q in _HITS.items() if not q or now - q[-1] > POLICY[kk[0]][1]]:
                _HITS.pop(kk, None)
        q = _HITS.setdefault(k, deque())
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            wait = max(1, int(window - (now - q[0])))
            raise HTTPException(429, "Too many attempts. Wait a few minutes and try again.", headers={"Retry-After": str(wait)})
        q.append(now)


def record(bucket: str, key: str) -> None:
    """Count one event without ever raising (used to imitate the account lockout for an email that has no account, so the two look alike)."""
    if not enabled() or not key:
        return
    limit, window = POLICY[bucket]
    now = time.monotonic()
    with _LOCK:
        q = _HITS.setdefault((bucket, key.lower()), deque())
        while q and now - q[0] > window:
            q.popleft()
        q.append(now)


def retry_after(bucket: str, key: str) -> int:
    """Seconds until the window frees up when `key` has used its allowance in `bucket`, else 0."""
    if not enabled() or not key:
        return 0
    limit, window = POLICY[bucket]
    limit = max(1, int(limit * _scale()))
    now = time.monotonic()
    with _LOCK:
        q = _HITS.get((bucket, key.lower()))
        if not q:
            return 0
        while q and now - q[0] > window:
            q.popleft()
        return max(1, int(window - (now - q[0]))) if len(q) >= limit else 0
