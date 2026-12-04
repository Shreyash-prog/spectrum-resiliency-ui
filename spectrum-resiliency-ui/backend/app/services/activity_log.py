"""
Per-request activity log for usage analytics (usage-analytics-v1).

Every authenticated API request is recorded as one small JSON line:

    {"ts": 1729680000.123, "user": "a@cox.com", "method": "POST",
     "route": "/studio/configs/bulk", "page": "/studio/multi-create",
     "env": "DEV", "status": 200, "ms": 41, "sid": "<jwt jti>",
     "ip": "10.1.2.3", "ua": "Mozilla/5.0 ..."}

Storage
-------
* Normal mode: append-only JSONL files ``<state_dir>/activity/activity-YYYY-MM-DD.jsonl``
  (one per UTC day). Lines are written with a single ``os.write`` on an
  ``O_APPEND`` descriptor, so the uvicorn workers can share the files without
  locking. Files older than ``COX_EH_ACTIVITY_RETENTION_DAYS`` (default 90)
  are deleted once a day.
* Demo mode (``COX_EH_DEMO=1``): an in-memory list only (seeded with ~30 days
  of activity by ``app.demo.usage_seed``).

Reading
-------
Analytics never re-parse everything. Files are read incrementally (per-file
byte offset) and folded into per-minute buckets keyed by
``(user, minute, feature, env, session_id)``; that keeps memory bounded
(a user contributes at most one bucket per active minute) while still
allowing sessions, heatmaps, feature and env splits to be derived. Raw lines
are only re-read for one user's timeline.

Nothing here touches the database; recording a request costs one JWT
signature check and one small file append.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Deque, Dict, Iterable, List, Optional, Tuple

log = logging.getLogger("cox_eh.activity")

# ----------------------------------------------------------------- classification

# Requests that never count as activity (not even recorded).
IGNORED_ROUTES = {"/auth/me", "/auth/login", "/auth/signup", "/auth/forgot-password",
                  "/auth/reset-password", "/auth/self-reset-password", "/auth/password-strength"}
IGNORED_PATHS = {"/health", "/", "/docs", "/redoc", "/openapi.json", "/favicon.ico"}

# Non-GET requests that only read (previews, lint, fetch by key...).
READ_POST_SUFFIXES = ("/fetch", "/lint", "/preview", "/validate", "/parse", "/build", "/exec-sql",
                      "/password-strength", "/summarize", "/discover", "/build-prompt", "/export",
                      "/test-connection", "/infer-select", "/start", "/switch-environment", "/dq-sample")

# SPA page (from the Referer header) -> feature. First match wins.
PAGE_FEATURES: List[Tuple[str, str]] = [
    (r"^/studio/multi-create", "Multi-create"),
    (r"^/studio/sql", "SQL studio"),
    (r"^/studio/bulk-update", "Bulk update"),
    (r"^/configs/[^/]+/(new|edit)", "Config editor"),
    (r"^/(eh|s3)?/?(create|update)$", "Config editor"),
    (r"^/configs", "Config list"),
    (r"^/dq/trending", "DQ trending"),
    (r"^/dq/load", "Load trending"),
    (r"^/dq/insights", "Audit insights"),
    (r"^/ai/s2tm", "S2TM"),
    (r"^/ai/reliability", "AI reliability"),
    (r"^/admin/registry", "Field registry"),
    (r"^/admin", "Admin"),
    (r"^/dashboard", "Dashboard"),
    (r"^/change-password", "Account"),
]
# API route (prefix stripped) -> feature, used when there is no usable Referer.
ROUTE_FEATURES: List[Tuple[str, str]] = [
    (r"^/studio/configs/patch", "Bulk update"),
    (r"^/studio/configs/bulk", "Config editor"),
    (r"^/studio/configs/(one|fetch)", "Config editor"),
    (r"^/studio/dq/", "Config editor"),
    (r"^/studio/(registry|scan)", "Field registry"),
    (r"^/studio/", "Config list"),
    (r"^/configs/(preview|validate)", "Config editor"),
    (r"^/configs", "Config editor"),
    (r"^/s3-configs", "Config editor"),
    (r"^/dq-trending", "DQ trending"),
    (r"^/dq-sample", "DQ trending"),
    (r"^/load-trending", "Load trending"),
    (r"^/audit-insights", "Audit insights"),
    (r"^/ai-reliability/s2tm", "S2TM"),
    (r"^/(ai-reliability|exec-sql)", "AI reliability"),
    (r"^/(admin|usage|audit)", "Admin"),
    (r"^/dashboard", "Dashboard"),
    (r"^/metadata", "Metadata lookups"),
    (r"^/auth", "Account"),
]
_PAGE_RE = [(re.compile(p), f) for p, f in PAGE_FEATURES]
_ROUTE_RE = [(re.compile(p), f) for p, f in ROUTE_FEATURES]


def feature_for(route: str, page: Optional[str] = None) -> str:
    if page:
        for rx, f in _PAGE_RE:
            if rx.search(page):
                return f
    for rx, f in _ROUTE_RE:
        if rx.search(route or ""):
            return f
    return "Other"


def is_write(method: str, route: str) -> bool:
    m = (method or "GET").upper()
    if m in ("GET", "HEAD", "OPTIONS"):
        return False
    if m == "POST" and (route or "").endswith(READ_POST_SUFFIXES):
        return False
    return True


def is_failure(status: int) -> bool:
    # 401 = expired session / sign-in noise, not something the user did wrong
    return int(status or 0) >= 400 and int(status or 0) != 401


# ----------------------------------------------------------------- config

def enabled() -> bool:
    return os.environ.get("COX_EH_ACTIVITY", "1").strip().lower() not in ("0", "false", "no", "off")


def retention_days() -> int:
    try:
        return max(7, int(os.environ.get("COX_EH_ACTIVITY_RETENTION_DAYS", "90")))
    except ValueError:
        return 90


def _activity_dir() -> Path:
    from .field_registry import state_dir
    d = state_dir() / "activity"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


# ----------------------------------------------------------------- aggregation

# bucket key: (user, minute_epoch, feature, env, sid) -> [requests, writes, failures, ms_sum]
BucketKey = Tuple[str, int, str, str, str]


class _Agg:
    """Per-minute buckets + per-user last event + recent failed writes."""

    def __init__(self) -> None:
        self.buckets: Dict[BucketKey, List[int]] = {}
        self.last: Dict[str, Dict[str, Any]] = {}
        self.failed: Deque[Dict[str, Any]] = deque(maxlen=5000)

    def add(self, r: Dict[str, Any]) -> None:
        try:
            ts = float(r["ts"])
            user = r["user"]
        except (KeyError, TypeError, ValueError):
            return
        route = r.get("route") or ""
        feat = r.get("feature") or feature_for(route, r.get("page"))
        key = (user, int(ts // 60) * 60, feat, r.get("env") or "", r.get("sid") or "")
        b = self.buckets.get(key)
        if b is None:
            b = self.buckets[key] = [0, 0, 0, 0]
        w = is_write(r.get("method", "GET"), route)
        f = is_failure(r.get("status", 200))
        b[0] += 1
        b[1] += 1 if w else 0
        b[2] += 1 if f else 0
        b[3] += int(r.get("ms") or 0)
        cur = self.last.get(user)
        if cur is None or cur["ts"] <= ts:
            self.last[user] = {**r, "feature": feat}
        if w and f:
            self.failed.append({**r, "feature": feat})

    def prune(self, before: float) -> None:
        cut = int(before)
        for k in [k for k in self.buckets if k[1] < cut]:
            del self.buckets[k]


class ActivityStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.memory = False
        self._agg = _Agg()
        self._raw: Deque[Dict[str, Any]] = deque(maxlen=60000)   # memory mode only
        self._offsets: Dict[str, int] = {}
        self._fd: Optional[int] = None
        self._fd_day: Optional[str] = None
        self._last_refresh = 0.0
        self._last_prune_day: Optional[str] = None

    # ---------------------------------------------------------- lifecycle
    def use_memory(self, memory: bool = True) -> None:
        with self._lock:
            self.memory = memory
            self.reset()

    def reset(self) -> None:
        with self._lock:
            self._agg = _Agg()
            self._raw.clear()
            self._offsets.clear()
            self._last_refresh = 0.0
            if self._fd is not None:
                try:
                    os.close(self._fd)
                except OSError:
                    pass
            self._fd, self._fd_day = None, None

    # ---------------------------------------------------------- write
    def append(self, rec: Dict[str, Any]) -> None:
        if self.memory:
            with self._lock:
                self._raw.append(rec)
                self._agg.add(rec)
            return
        line = (json.dumps(rec, separators=(",", ":"), default=str) + "\n").encode("utf-8")
        day = _day(rec["ts"])
        try:
            with self._lock:
                if self._fd_day != day or self._fd is None:
                    if self._fd is not None:
                        os.close(self._fd)
                    self._fd = os.open(str(_activity_dir() / f"activity-{day}.jsonl"),
                                       os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
                    self._fd_day = day
                os.write(self._fd, line)
        except OSError as exc:                                   # never break a request
            log.warning("activity append failed: %s", exc)
            self._fd, self._fd_day = None, None

    def extend_memory(self, recs: Iterable[Dict[str, Any]]) -> None:
        """Bulk load (demo seed)."""
        with self._lock:
            for r in recs:
                self._raw.append(r)
                self._agg.add(r)

    # ---------------------------------------------------------- read
    def _refresh(self) -> None:
        """Fold any new lines from the day files into the buckets."""
        if self.memory:
            return
        now = time.time()
        with self._lock:
            if now - self._last_refresh < 2.0:
                return
            self._last_refresh = now
            d = _activity_dir()
            keep_from = _day(now - retention_days() * 86400)
            today = _day(now)
            if self._last_prune_day != today:
                for p in d.glob("activity-*.jsonl"):
                    if p.stem[len("activity-"):] < keep_from:
                        try:
                            p.unlink()
                        except OSError:
                            pass
                        self._offsets.pop(p.name, None)
                self._agg.prune(now - retention_days() * 86400)
                self._last_prune_day = today
            for p in sorted(d.glob("activity-*.jsonl")):
                off = self._offsets.get(p.name, 0)
                try:
                    size = p.stat().st_size
                    if size < off:            # truncated / replaced
                        off = 0
                    if size == off:
                        continue
                    with open(p, "rb") as fh:
                        fh.seek(off)
                        chunk = fh.read(size - off)
                except OSError:
                    continue
                end = chunk.rfind(b"\n")
                if end < 0:
                    continue
                for raw in chunk[: end + 1].splitlines():
                    try:
                        self._agg.add(json.loads(raw))
                    except (ValueError, TypeError):
                        continue
                self._offsets[p.name] = off + end + 1

    def buckets(self, since: float = 0.0) -> List[Tuple[str, int, str, str, str, int, int, int, int]]:
        """Flat list of (user, minute, feature, env, sid, requests, writes, failures, ms)."""
        self._refresh()
        with self._lock:
            return [(*k, *v) for k, v in self._agg.buckets.items() if k[1] >= since]

    def last_seen(self) -> Dict[str, Dict[str, Any]]:
        self._refresh()
        with self._lock:
            return {u: dict(r) for u, r in self._agg.last.items()}

    def failed_writes(self, since: float = 0.0) -> List[Dict[str, Any]]:
        self._refresh()
        with self._lock:
            return [dict(r) for r in self._agg.failed if r.get("ts", 0) >= since]

    def raw_for_user(self, email: str, since: float, limit: int = 300) -> List[Dict[str, Any]]:
        """Newest-first raw events of one user."""
        email = (email or "").lower()
        if self.memory:
            with self._lock:
                rows = [dict(r) for r in self._raw if r.get("user") == email and r.get("ts", 0) >= since]
            rows.sort(key=lambda r: r["ts"], reverse=True)
            return rows[:limit]
        needle = f'"user":{json.dumps(email)}'
        out: List[Dict[str, Any]] = []
        d = _activity_dir()
        start_day = _day(since)
        for p in sorted(d.glob("activity-*.jsonl"), reverse=True):
            if p.stem[len("activity-"):] < start_day:
                break
            try:
                with open(p, "r", encoding="utf-8", errors="ignore") as fh:
                    lines = [ln for ln in fh if needle in ln]
            except OSError:
                continue
            for ln in reversed(lines):
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                if r.get("ts", 0) >= since:
                    out.append(r)
                if len(out) >= limit:
                    return out
        return out


STORE = ActivityStore()


# ----------------------------------------------------------------- middleware

def _client_ip(headers: Dict[str, str], client) -> str:
    fwd = headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[-1].strip()       # last hop = our own proxy
    return client[0] if client else ""


def _page_from_referer(ref: str) -> Optional[str]:
    if not ref:
        return None
    m = re.match(r"^[a-z]+://[^/]+(/[^?#]*)", ref)
    path = m.group(1) if m else ref.split("?")[0]
    return path[:120] if path.startswith("/") else None


class ActivityMiddleware:
    """Pure ASGI middleware: records authenticated API requests after they finish."""

    def __init__(self, app, api_prefix: str = "/api/v1") -> None:
        self.app = app
        self.prefix = api_prefix.rstrip("/")

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or not enabled():
            return await self.app(scope, receive, send)
        path = scope.get("path") or ""
        method = scope.get("method", "GET")
        if (method == "OPTIONS" or path in IGNORED_PATHS or not path.startswith(self.prefix + "/")):
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
        auth = headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            return await self.app(scope, receive, send)

        t0 = time.perf_counter()
        status_holder = {"status": 500}

        async def _send(message):
            if message.get("type") == "http.response.start":
                status_holder["status"] = int(message.get("status", 500))
            await send(message)

        try:
            await self.app(scope, receive, _send)
        finally:
            try:
                self._record(scope, headers, auth, path, method, status_holder["status"],
                             (time.perf_counter() - t0) * 1000.0)
            except Exception as exc:                              # noqa: BLE001
                log.debug("activity record skipped: %s", exc)

    def _record(self, scope, headers, auth, path, method, status, ms) -> None:
        route_obj = scope.get("route")
        route = getattr(route_obj, "path", None) or path
        if route.startswith(self.prefix):
            route = route[len(self.prefix):] or "/"
        if route in IGNORED_ROUTES:
            return
        from ..auth import decode_token
        try:
            claims = decode_token(auth.split(None, 1)[1].strip())
        except Exception:                                         # noqa: BLE001
            return                                                # anonymous / expired: not activity
        from ..config import settings
        env = (headers.get("x-eh-env") or headers.get("x-env") or "").strip().upper()
        if env not in settings.databases:
            env = settings.default_db
        page = _page_from_referer(headers.get("referer", ""))
        STORE.append({
            "ts": round(time.time(), 3),
            "user": str(claims.get("sub", "")).lower(),
            "method": method,
            "route": route if route_obj is not None else "(unmatched)",
            "page": page,
            "env": env,
            "status": int(status),
            "ms": int(ms),
            "sid": str(claims.get("jti") or "")[:32],
            "ip": _client_ip(headers, scope.get("client"))[:64],
            "ua": headers.get("user-agent", "")[:160],
        })
