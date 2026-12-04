"""
Demo-mode seed for usage analytics (usage-analytics-v1).

Generates ~60 days (so 30-day windows have a previous period to compare with) of believable activity for the demo users, plus the
audit events that go with it (sign-ins, failed sign-ins, user admin and
config changes with real before/after diffs). Deterministic (fixed random
seed) relative to "now", so screenshots and tests are stable.

* admin@cox.com          - active right now (session in progress)
* editor@cox.com         - heaviest user; was active earlier today
* viewer@cox.com         - reads DQ dashboards a few days a week
* qa.editor@spectrum.com - afternoons; higher error rate (QA is view-only for them)
* disabled.user@cox.com  - stopped ~18 days ago when the account was disabled
"""

from __future__ import annotations

import copy
import random
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Tuple

# config change events with diffs, read by usage_analytics in demo mode
CONFIG_AUDIT: List[Dict[str, Any]] = []

UAS = {
    "chrome_win": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
    "edge_win": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36 Edg/129.0.0.0",
    "chrome_mac": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
    "firefox_win": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:131.0) Gecko/20100101 Firefox/131.0",
}

# feature -> (page, [(method, route, weight)])
FEATURES: Dict[str, Tuple[str, List[Tuple[str, str, int]]]] = {
    "Config editor": ("/configs/eh/edit", [("GET", "/studio/configs/one", 5), ("POST", "/studio/lint", 4),
                                           ("POST", "/studio/dq/parse", 2), ("GET", "/metadata/columns", 2),
                                           ("POST", "/studio/configs/bulk", 2)]),
    "Multi-create": ("/studio/multi-create", [("POST", "/studio/lint", 4), ("GET", "/metadata/tables", 2),
                                              ("POST", "/studio/configs/bulk", 2)]),
    "Bulk update": ("/studio/bulk-update", [("GET", "/studio/configs", 3), ("POST", "/studio/configs/patch", 2)]),
    "SQL studio": ("/studio/sql", [("POST", "/studio/dq/parse", 4), ("POST", "/studio/dq/build", 3),
                                   ("POST", "/studio/configs/bulk", 1)]),
    "Config list": ("/configs/eh", [("GET", "/studio/configs", 6), ("GET", "/studio/overview", 2),
                                    ("POST", "/studio/configs/delete", 0)]),
    "Dashboard": ("/dashboard", [("GET", "/dashboard/kpis", 3), ("GET", "/studio/overview", 2)]),
    "DQ trending": ("/dq/trending", [("GET", "/dq-trending/series", 4), ("GET", "/dq-trending/err-tables", 2),
                                     ("GET", "/dq-trending/error-codes", 2)]),
    "Load trending": ("/dq/load", [("GET", "/load-trending/series", 4), ("GET", "/load-trending/tables", 2)]),
    "Audit insights": ("/dq/insights", [("GET", "/audit-insights/overview", 3), ("GET", "/audit-insights/scorecard", 3)]),
    "AI reliability": ("/ai/reliability", [("GET", "/ai-reliability/scenarios", 3), ("POST", "/ai-reliability/runs", 1)]),
    "Admin": ("/admin/users", [("GET", "/admin/users", 4), ("GET", "/usage/overview", 3),
                               ("PATCH", "/admin/users/{email}/role", 1)]),
    "Field registry": ("/admin/registry", [("GET", "/studio/registry", 4),
                                           ("PATCH", "/studio/registry/{framework}/field", 1)]),
}

PROFILES = {
    "admin@cox.com": dict(days=0.9, sessions=(1, 3), start=(8, 10), length=(15, 80), err=0.02, ua="edge_win",
                          ip="10.20.4.17", envs={"DEV": 5, "QA": 2, "PROD": 3},
                          feats={"Admin": 25, "Config list": 15, "Dashboard": 10, "Field registry": 8,
                                 "Config editor": 12, "DQ trending": 8, "Audit insights": 10, "SQL studio": 4,
                                 "AI reliability": 3}),
    "editor@cox.com": dict(days=0.95, sessions=(2, 3), start=(8, 11), length=(25, 110), err=0.04, ua="chrome_win",
                           ip="10.20.7.88", envs={"DEV": 7, "QA": 2, "PROD": 1},
                           feats={"Config editor": 35, "Multi-create": 18, "Bulk update": 9, "SQL studio": 14,
                                  "Config list": 16, "DQ trending": 5, "Dashboard": 3}),
    "viewer@cox.com": dict(days=0.5, sessions=(1, 1), start=(9, 15), length=(10, 40), err=0.01, ua="chrome_mac",
                           ip="10.31.2.5", envs={"PROD": 6, "DEV": 4},
                           feats={"DQ trending": 35, "Load trending": 20, "Audit insights": 25, "Dashboard": 15,
                                  "Config list": 5}),
    "qa.editor@spectrum.com": dict(days=0.7, sessions=(1, 2), start=(13, 16), length=(15, 70), err=0.09,
                                   ua="firefox_win", ip="10.44.9.131", envs={"DEV": 6, "QA": 4},
                                   feats={"Config editor": 30, "Multi-create": 10, "Config list": 25,
                                          "DQ trending": 20, "SQL studio": 15}),
    "disabled.user@cox.com": dict(days=0.6, sessions=(1, 2), start=(9, 14), length=(10, 50), err=0.03,
                                  ua="chrome_win", ip="10.20.5.40", envs={"DEV": 8, "QA": 2},
                                  feats={"Config list": 30, "Config editor": 30, "DQ trending": 20, "Dashboard": 20},
                                  until_days_ago=18),
}

_READ_ONLY = {"viewer@cox.com"}


def _pick(rng: random.Random, weights: Dict[str, int]) -> str:
    keys = list(weights)
    return rng.choices(keys, weights=[weights[k] for k in keys])[0]


def _mutate(cfg: Any, rng: random.Random) -> Any:
    """A small, plausible edit to a config (for diffs)."""
    after = copy.deepcopy(cfg) if isinstance(cfg, dict) else {}
    scalars = [(k, v) for k, v in after.items() if isinstance(v, (str, int, float, bool)) and k != "mode"]
    nested = [(k, v) for k, v in after.items() if isinstance(v, dict)]
    choice = rng.random()
    if nested and choice < 0.6:
        k, blk = rng.choice(nested)
        inner = [(ik, iv) for ik, iv in blk.items() if isinstance(iv, (str, int, float, bool))]
        if inner:
            ik, iv = rng.choice(inner)
            blk[ik] = (not iv) if isinstance(iv, bool) else (iv + rng.choice([1, 5, 10])) if isinstance(iv, (int, float)) \
                else (iv + "_V2" if not iv.endswith("_V2") else iv[:-3])
            return after
    if scalars and choice < 0.85:
        k, v = rng.choice(scalars)
        after[k] = (not v) if isinstance(v, bool) else (v + 1) if isinstance(v, (int, float)) else \
            (v.upper() if v != v.upper() else v.lower())
        return after
    after["notification_email"] = rng.choice(["dq-alerts@cox.com", "data-eng@cox.com", "charter-dq@cox.com"])
    return after


def seed(now: datetime | None = None) -> None:
    from ..services.activity_log import STORE
    from . import store

    rng = random.Random(20261023)
    now = now or datetime.now().replace(microsecond=0)
    now_ts = now.timestamp()
    events: List[Dict[str, Any]] = []
    auth: List[Dict[str, Any]] = []
    CONFIG_AUDIT.clear()

    keys_by_env: Dict[str, List[Tuple[tuple, Dict[str, Any]]]] = {}
    for (env, _conn), rows in store.CONFIGS.items():
        keys_by_env.setdefault(env, []).extend(rows.items())

    def config_change(user: str, env: str, ts: float, kind: str, n: int = 1) -> None:
        pool = keys_by_env.get(env) or keys_by_env.get("DEV") or []
        if not pool:
            return
        for _ in range(n):
            key, row = rng.choice(pool)
            try:
                import json as _json
                before = _json.loads(row["config_text"])
            except Exception:                                     # noqa: BLE001
                before = {}
            action = {"bulk": "STUDIO_UPDATE", "patch": "STUDIO_PATCH", "create": "STUDIO_INSERT"}[kind]
            after = _mutate(before, rng)
            extra: Dict[str, Any] = {"env": env}
            if kind == "create":
                key = (key[0], key[1] + "_NEW", key[2])
                extra["bulk"] = n
                before_out = None
            elif kind == "patch":
                changed = [k for k in after if after.get(k) != before.get(k)]
                extra["ops"] = [{"op": "set", "path": changed[0] if changed else "notification_email",
                                 "value": after.get(changed[0]) if changed else None}]
                before_out = before
            else:
                extra["bulk"] = n
                before_out = before
            CONFIG_AUDIT.append({
                "ts": datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "user": user, "action": action,
                "key": {"workflow_nm": key[0], "mapping_nm": key[1], "job_nm": key[2]},
                "before": before_out, "after": after, "extra": extra,
            })

    def run_session(user: str, prof: Dict[str, Any], start: datetime, minutes: int, sid: str) -> float:
        t = start.timestamp()
        end = t + minutes * 60
        feat = _pick(rng, prof["feats"])
        env = _pick(rng, prof["envs"])
        last = t
        while t < end and t < now_ts:
            if rng.random() < 0.25:
                feat = _pick(rng, prof["feats"])
            if rng.random() < 0.05:
                env = _pick(rng, prof["envs"])
            page, ops = FEATURES[feat]
            method, route, _w = rng.choices(ops, weights=[max(o[2], 0.3) for o in ops])[0]
            write = method != "GET" and not route.endswith(("/lint", "/parse", "/build", "/fetch"))
            if write and (user in _READ_ONLY or rng.random() < 0.5):
                method, route = "GET", ops[0][1] if ops[0][0] == "GET" else "/studio/configs"
                write = False
            status = 200
            if rng.random() < prof["err"]:
                status = rng.choice([400, 403, 409, 422, 500] if write else [404, 403, 500, 400])
            if user == "qa.editor@spectrum.com" and env == "QA" and write:
                status = 403                                    # viewer in QA: denied
            events.append({
                "ts": round(t, 3), "user": user, "method": method, "route": route, "page": page,
                "env": env, "status": status, "ms": int(rng.lognormvariate(4.2, 0.7)), "sid": sid,
                "ip": prof["ip"], "ua": UAS[prof["ua"]], "feature": feat,
            })
            if write and status == 200:
                if route == "/studio/configs/bulk":
                    multi = feat == "Multi-create"
                    config_change(user, env, t, "create" if multi else "bulk", rng.randint(2, 5) if multi else 1)
                elif route == "/studio/configs/patch":
                    config_change(user, env, t, "patch", rng.randint(2, 4))
            last = t
            t += rng.choice([15, 25, 40, 60, 90, 120, 180, 240])
        return last

    for user, prof in PROFILES.items():
        last_login = -1e18
        sid = uuid.UUID(int=rng.getrandbits(128)).hex
        for back in range(60, 0, -1):                          # whole past days; today handled below
            day = (now - timedelta(days=back)).replace(hour=0, minute=0, second=0)
            if prof.get("until_days_ago") and back < prof["until_days_ago"]:
                continue
            weekend = day.weekday() >= 5
            if rng.random() > (prof["days"] * (0.12 if weekend else 1.0)):
                continue
            n = rng.randint(*prof["sessions"])
            cursor = day + timedelta(hours=rng.randint(*prof["start"]), minutes=rng.randint(0, 59))
            for _ in range(n):
                minutes = rng.randint(*prof["length"])
                if cursor.timestamp() - last_login > 6 * 3600 - 600:
                    if user == "qa.editor@spectrum.com" and rng.random() < 0.15:
                        auth.append({"ts": cursor - timedelta(seconds=40), "email": user, "action": "LOGIN_FAILURE",
                                     "ip_address": prof["ip"], "user_agent": UAS[prof["ua"]][:120], "details": "bad_password"})
                    sid = uuid.UUID(int=rng.getrandbits(128)).hex
                    auth.append({"ts": cursor - timedelta(seconds=10), "email": user, "action": "LOGIN_SUCCESS",
                                 "ip_address": prof["ip"], "user_agent": UAS[prof["ua"]][:120], "details": ""})
                    last_login = cursor.timestamp()
                end_ts = run_session(user, prof, cursor, minutes, sid)
                if rng.random() < 0.25:
                    auth.append({"ts": datetime.fromtimestamp(end_ts + 30), "email": user, "action": "LOGOUT",
                                 "ip_address": prof["ip"], "user_agent": UAS[prof["ua"]][:120], "details": ""})
                    last_login = -1e18
                cursor += timedelta(minutes=minutes + rng.randint(45, 150))
                if cursor.hour >= 19:
                    break

    # today: admin is in a session right now, editor was active this morning
    def today_session(user: str, start: datetime, minutes: int) -> None:
        prof = PROFILES[user]
        sid = uuid.UUID(int=rng.getrandbits(128)).hex
        auth.append({"ts": start - timedelta(seconds=10), "email": user, "action": "LOGIN_SUCCESS",
                     "ip_address": prof["ip"], "user_agent": UAS[prof["ua"]][:120], "details": ""})
        run_session(user, prof, start, minutes, sid)

    midnight = now.replace(hour=0, minute=0, second=0)
    ed_start = max(midnight + timedelta(minutes=5), now - timedelta(hours=3, minutes=10))
    if ed_start < now - timedelta(minutes=40):
        today_session("editor@cox.com", ed_start, 35)
    today_session("admin@cox.com", now - timedelta(minutes=24), 23)
    # make sure the admin's last request is within the "active now" window
    events.append({"ts": round(now_ts - 75, 3), "user": "admin@cox.com", "method": "GET", "route": "/usage/overview",
                   "page": "/admin/audit", "env": "DEV", "status": 200, "ms": 38, "sid": "seed-now",
                   "ip": PROFILES["admin@cox.com"]["ip"], "ua": UAS["edge_win"], "feature": "Admin"})

    # user administration + odd sign-in attempts
    def admin_ev(days_ago: float, action: str, details: str, email: str = "admin@cox.com") -> None:
        auth.append({"ts": now - timedelta(days=days_ago), "email": email, "action": action,
                     "ip_address": PROFILES["admin@cox.com"]["ip"], "user_agent": UAS["edge_win"][:120],
                     "details": details})

    admin_ev(27.2, "USER_APPROVED", "target=qa.editor@spectrum.com role=editor")
    admin_ev(27.1, "ENV_ROLES_CHANGED", "target=qa.editor@spectrum.com from=None to='DEV:EDITOR,QA:VIEWER'")
    admin_ev(21.6, "ROLE_CHANGED", "target=viewer@cox.com from=editor to=viewer")
    admin_ev(17.9, "STATUS_CHANGED", "target=disabled.user@cox.com from=active to=disabled")
    admin_ev(9.3, "RESET_LINK_ISSUED", "target=editor@cox.com")
    admin_ev(9.2, "PASSWORD_RESET_VIA_TOKEN", "", email="editor@cox.com")
    for d in (16.5, 12.1, 4.4):
        auth.append({"ts": now - timedelta(days=d), "email": "disabled.user@cox.com", "action": "LOGIN_DISABLED",
                     "ip_address": PROFILES["disabled.user@cox.com"]["ip"], "user_agent": UAS["chrome_win"][:120],
                     "details": ""})
    for d in (11.3, 3.7):
        auth.append({"ts": now - timedelta(days=d), "email": None, "action": "LOGIN_NO_SUCH_USER",
                     "ip_address": "10.99.0.12", "user_agent": UAS["chrome_win"][:120], "details": "jdoe@cox.com"})
    auth.append({"ts": now - timedelta(days=2.2), "email": "pending.user@cox.com", "action": "SIGNUP",
                 "ip_address": "10.31.8.20", "user_agent": UAS["chrome_mac"][:120], "details": ""})

    for a in auth:
        if isinstance(a["ts"], datetime):
            a["ts"] = a["ts"].replace(microsecond=0)
    auth = [a for a in auth if a["ts"].timestamp() <= now_ts]
    auth.sort(key=lambda a: a["ts"], reverse=True)
    with store._LOCK:
        store.AUDIT[:] = (auth + store.AUDIT)[:2000]
        for email, usr in store.USERS.items():
            mine = next((a["ts"] for a in auth if a["email"] == email and a["action"] == "LOGIN_SUCCESS"), None)
            if mine:
                usr["last_login"] = mine

    CONFIG_AUDIT.sort(key=lambda e: e["ts"], reverse=True)
    events = [e for e in events if e["ts"] <= now_ts]
    events.sort(key=lambda e: e["ts"])
    STORE.use_memory(True)
    STORE.extend_memory(events)
    try:
        from ..services import usage_analytics
        usage_analytics.invalidate_cache()
    except Exception:                                             # noqa: BLE001
        pass
