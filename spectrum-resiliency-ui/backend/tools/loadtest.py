"""Load test for Spectrum Resiliency One: N people sign in (ramped) and browse like real users, with M of them holding the live status stream.

    python backend/tools/loadtest.py --base http://127.0.0.1:8100 --users 200 --live 150 --seconds 60

Each virtual person signs in with one of the demo accounts, then loops: pick a page action (status, data products, incidents, a product's detail,
who-am-I, a page-view event), wait 1-4 s like a person reading, repeat. Prints p50/p95/p99 and error counts per action and overall, plus how long
sign-in took under the burst. Read-only against the product (demo accounts, GETs and one audit-only POST). Exit code 1 if the targets are missed:
p95 under --p95-ms (default 1500) and under 1 % errors."""
from __future__ import annotations

import argparse
import asyncio
import random
import statistics
import time
from collections import defaultdict
from typing import Dict, List

import httpx

ACCOUNTS = ["editor@cox.com", "admin@cox.com", "viewer@cox.com"]
PASSWORD = "Spectrum!Demo2026"
lat: Dict[str, List[float]] = defaultdict(list)
err: Dict[str, int] = defaultdict(int)
why: Dict[str, int] = defaultdict(int)
live_events = {"n": 0, "connected": 0, "failed": 0}


def pct(xs: List[float], p: float) -> float:
    if not xs:
        return 0.0
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


async def timed(c: httpx.AsyncClient, name: str, method: str, url: str, **kw) -> httpx.Response | None:
    t = time.perf_counter()
    try:
        r = await c.request(method, url, **kw)
        lat[name].append((time.perf_counter() - t) * 1000)
        if r.status_code >= 400:
            err[name] += 1
            why[f"{name}: HTTP {r.status_code} {r.text[:60]!r}"] += 1
        return r
    except Exception as e:  # noqa: BLE001
        lat[name].append((time.perf_counter() - t) * 1000)
        err[name] += 1
        why[f"{name}: {type(e).__name__} {str(e)[:60]!r}"] += 1
        return None


async def user(i: int, base: str, seconds: float, start_delay: float, want_live: bool, stop_at: float) -> None:
    await asyncio.sleep(start_delay)
    h = {"X-SO-Client": "web", "X-EH-Env": "DEV"}
    async with httpx.AsyncClient(base_url=base, timeout=60, limits=httpx.Limits(max_connections=4)) as c:
        r = await timed(c, "sign-in", "POST", "/api/v1/auth/login", json={"email": ACCOUNTS[i % len(ACCOUNTS)], "password": PASSWORD}, headers=h)
        if r is None or r.status_code != 200:
            return
        csrf = c.cookies.get("so_csrf")
        if csrf:
            h["X-CSRF-Token"] = csrf
        live_task = asyncio.create_task(live(c, h, stop_at)) if want_live else None
        pids: List[str] = []
        while time.time() < stop_at:
            roll = random.random()
            if roll < 0.32:
                await timed(c, "status page", "GET", "/api/v1/so/command-center", headers=h)
            elif roll < 0.57:
                r = await timed(c, "data products", "GET", "/api/v1/so/products", headers=h)
                if r is not None and r.status_code == 200 and not pids:
                    pids = [p["id"] for p in r.json().get("items", [])][:8]
            elif roll < 0.72:
                await timed(c, "incidents", "GET", "/api/v1/so/incidents", headers=h)
            elif roll < 0.84 and pids:
                await timed(c, "product detail", "GET", f"/api/v1/so/products/{random.choice(pids)}", headers=h)
            elif roll < 0.92:
                await timed(c, "who am I", "GET", "/api/v1/auth/me", headers=h)
            else:
                await timed(c, "page-view event", "POST", "/api/v1/so/ux-event", json={"name": "page_view", "path": "/products"}, headers=h)
            await asyncio.sleep(random.uniform(1.0, 4.0))
        if live_task:
            live_task.cancel()


async def live(c: httpx.AsyncClient, h: dict, stop_at: float) -> None:
    try:
        async with c.stream("GET", "/api/v1/so/live", headers=h, timeout=None) as r:
            if r.status_code != 200:
                live_events["failed"] += 1
                return
            live_events["connected"] += 1
            async for line in r.aiter_lines():
                if line.startswith("event: status"):
                    live_events["n"] += 1
                if time.time() > stop_at:
                    return
    except asyncio.CancelledError:
        return
    except Exception:  # noqa: BLE001
        live_events["failed"] += 1


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8100")
    ap.add_argument("--users", type=int, default=200)
    ap.add_argument("--live", type=int, default=150)
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--ramp", type=float, default=15, help="seconds over which people arrive")
    ap.add_argument("--p95-ms", type=float, default=1500)
    a = ap.parse_args()
    t0 = time.time()
    stop_at = t0 + a.ramp + a.seconds
    await asyncio.gather(*[user(i, a.base, a.seconds, random.uniform(0, a.ramp), i < a.live, stop_at) for i in range(a.users)])
    total = sum(len(v) for v in lat.values())
    bad = sum(err.values())
    print(f"\n{a.users} people, {a.live} live streams, {total} requests in {time.time() - t0:.0f}s ({total / (time.time() - t0):.1f} req/s)")
    print(f"{'action':<18}{'n':>7}{'p50 ms':>9}{'p95 ms':>9}{'p99 ms':>9}{'max ms':>9}{'errors':>8}")
    allv: List[float] = []
    for k in sorted(lat):
        v = lat[k]
        if k != "sign-in":
            allv += v
        print(f"{k:<18}{len(v):>7}{pct(v, 50):>9.0f}{pct(v, 95):>9.0f}{pct(v, 99):>9.0f}{max(v):>9.0f}{err[k]:>8}")
    print(f"{'ALL (excl. sign-in)':<18}{len(allv):>7}{pct(allv, 50):>9.0f}{pct(allv, 95):>9.0f}{pct(allv, 99):>9.0f}{max(allv) if allv else 0:>9.0f}{sum(v for k, v in err.items() if k != 'sign-in'):>8}")
    for k, n in sorted(why.items(), key=lambda kv: -kv[1])[:6]:
        print(f"  error x{n}: {k}")
    print(f"live streams: {live_events['connected']} connected, {live_events['failed']} failed, {live_events['n']} events received")
    ok = pct(allv, 95) <= a.p95_ms and bad <= max(1, 0.01 * total) and live_events["failed"] == 0
    print("RESULT:", "PASS" if ok else "FAIL", f"(p95 target {a.p95_ms:.0f} ms, errors {bad}/{total})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
