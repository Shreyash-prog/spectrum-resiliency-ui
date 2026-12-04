"""
Usage analytics + unified audit trail (usage-analytics-v1).

Usage is measured from *activity* (every authenticated API request, see
``activity_log``), not from sign-in / sign-out events:

* a working session is a burst of activity; more than 30 minutes without a
  request ends it (a new sign-in inside that gap does not start a new one);
* a session lasts from its first to its last active minute (+1 minute), so
  a single request counts as one active minute;
* "active now" = a request in the last 5 minutes; "active today" = since
  local midnight (the browser's UTC offset is passed as ``tz`` minutes);
* the frontend's /auth/me refresh, /health and static files are never
  recorded, so an idle open tab does not look like work.

The audit trail merges every event source into one list:
config changes (audit.log, with before/after for diffs), sign-in / account /
user-admin events (APP_AUDIT_LOG), field-registry edits and scans (registry
overlay), and write requests that failed (activity log).
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .activity_log import STORE, feature_for, is_failure, is_write

SESSION_GAP_S = 30 * 60
ACTIVE_NOW_S = 5 * 60
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

Bucket = Tuple[str, int, str, str, str, int, int, int, int]


# =========================================================================== helpers

def _iso(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _local(ts: float, tz: int) -> datetime:
    """Naive datetime in the viewer's local time (tz = minutes east of UTC)."""
    return datetime.fromtimestamp(ts, tz=timezone.utc).replace(tzinfo=None) + timedelta(minutes=tz)


def _local_midnight(now: float, tz: int) -> float:
    d = _local(now, tz)
    mid = d.replace(hour=0, minute=0, second=0, microsecond=0)
    return now - (d - mid).total_seconds()


def _to_epoch(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, datetime):
        return v.timestamp()                       # naive = server-local (Oracle / demo)
    s = str(v).strip()
    try:
        if s.endswith("Z"):
            return datetime.fromisoformat(s[:-1]).replace(tzinfo=timezone.utc).timestamp()
        dt = datetime.fromisoformat(s.replace(" ", "T"))
        return dt.timestamp()
    except ValueError:
        return None


def _pct(a: float, b: float) -> float:
    return round(100.0 * a / b, 1) if b else 0.0


def _change(cur: float, prev: float) -> Optional[float]:
    if not prev:
        return None
    return round(100.0 * (cur - prev) / prev, 1)


def browser_of(ua: str) -> str:
    ua = ua or ""
    for rx, name in ((r"Edg/", "Edge"), (r"OPR/|Opera", "Opera"), (r"Firefox/", "Firefox"),
                     (r"Chrome/", "Chrome"), (r"Safari/", "Safari"), (r"python|curl|httpx|testclient", "Script")):
        if re.search(rx, ua, re.I):
            os_ = "Windows" if "Windows" in ua else "macOS" if "Mac OS" in ua else "Linux" if "Linux" in ua else ""
            return f"{name}{' on ' + os_ if os_ else ''}"
    return ua[:40] or "-"


# =========================================================================== sessions

def derive_sessions(buckets: Iterable[Bucket], gap_s: int = SESSION_GAP_S) -> List[Dict[str, Any]]:
    """Bursts of activity for ONE user's buckets, oldest first."""
    rows = sorted(buckets, key=lambda b: b[1])
    out: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    for b in rows:
        _, minute, feat, env, sid, req, w, f, ms = b
        if cur is None or minute - cur["_last"] > gap_s:
            cur = {"start": minute, "_last": minute, "requests": 0, "writes": 0, "failures": 0,
                   "_features": Counter(), "_envs": Counter(), "_sids": set(), "_minutes": set()}
            out.append(cur)
        cur["_last"] = max(cur["_last"], minute)
        cur["requests"] += req
        cur["writes"] += w
        cur["failures"] += f
        cur["_features"][feat] += req
        cur["_envs"][env] += req
        cur["_sids"].add(sid)
        cur["_minutes"].add(minute)
    for s in out:
        s["end"] = s.pop("_last") + 60
        s["minutes"] = int((s["end"] - s["start"]) // 60)
        s["active_minutes"] = len(s.pop("_minutes"))
        s["features"] = [f for f, _ in s.pop("_features").most_common()]
        s["envs"] = [e for e, _ in s.pop("_envs").most_common() if e]
        s["sign_ins"] = len([x for x in s.pop("_sids") if x]) or 1
    return out


def presence(last_ts: Optional[float], now: float, tz: int = 0) -> str:
    if last_ts is None:
        return "never"
    if now - last_ts <= ACTIVE_NOW_S:
        return "now"
    if last_ts >= _local_midnight(now, tz):
        return "today"
    if now - last_ts <= 7 * 86400:
        return "week"
    return "idle"


def _by_user(buckets: Iterable[Bucket]) -> Dict[str, List[Bucket]]:
    d: Dict[str, List[Bucket]] = defaultdict(list)
    for b in buckets:
        d[b[0]].append(b)
    return d


def _directory() -> Dict[str, Dict[str, Any]]:
    """email -> {name, role, status, last_login} from the user store (best effort)."""
    try:
        from .. import auth_db
        return {u["email"].lower(): u for u in auth_db.list_users()}
    except Exception:                                             # noqa: BLE001
        return {}


def _window_stats(buckets: List[Bucket]) -> Dict[str, Any]:
    users = _by_user(buckets)
    sessions = [s for bs in users.values() for s in derive_sessions(bs)]
    req = sum(b[5] for b in buckets)
    w = sum(b[6] for b in buckets)
    f = sum(b[7] for b in buckets)
    mins = sum(s["minutes"] for s in sessions)
    return {"users": len(users), "sessions": len(sessions), "active_minutes": mins,
            "active_hours": round(mins / 60.0, 1), "requests": req, "writes": w,
            "failures": f, "failure_rate": _pct(f, req),
            "avg_session_minutes": round(mins / len(sessions), 1) if sessions else 0.0}


# =========================================================================== overview

def overview(days: int = 30, tz: int = 0, now: Optional[float] = None) -> Dict[str, Any]:
    now = now or time.time()
    since = now - days * 86400
    all_b = STORE.buckets(since - days * 86400)
    cur_b = [b for b in all_b if b[1] >= since]
    prev_b = [b for b in all_b if b[1] < since]
    cur, prev = _window_stats(cur_b), _window_stats(prev_b)

    last = STORE.last_seen()
    midnight = _local_midnight(now, tz)
    active_now = sorted(u for u, r in last.items() if now - r["ts"] <= ACTIVE_NOW_S)
    active_today = sorted(u for u, r in last.items() if r["ts"] >= midnight)
    week_users = {b[0] for b in all_b if b[1] >= now - 7 * 86400}

    # heatmap of active user-minutes by local weekday x hour
    heat = [[0] * 24 for _ in range(7)]
    um = {(b[0], b[1]) for b in cur_b}
    for _, minute in um:
        d = _local(minute, tz)
        heat[d.weekday()][d.hour] += 1

    # daily trend
    users_sessions = {u: derive_sessions(bs) for u, bs in _by_user(cur_b).items()}
    daily: Dict[str, Dict[str, Any]] = {}
    start_day = _local(since, tz).date()
    for i in range(days + 1):
        k = (start_day + timedelta(days=i)).isoformat()
        daily[k] = {"date": k, "users": set(), "active_minutes": 0, "sessions": 0,
                    "requests": 0, "writes": 0, "failures": 0}
    for b in cur_b:
        k = _local(b[1], tz).date().isoformat()
        if k in daily:
            dd = daily[k]
            dd["users"].add(b[0])
            dd["requests"] += b[5]
            dd["writes"] += b[6]
            dd["failures"] += b[7]
    for u, ss in users_sessions.items():
        for s in ss:
            k = _local(s["start"], tz).date().isoformat()
            if k in daily:
                daily[k]["active_minutes"] += s["minutes"]
                daily[k]["sessions"] += 1
    daily_list = [{**d, "users": len(d["users"])} for d in daily.values()]

    # features / envs
    feat: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"requests": 0, "writes": 0, "failures": 0,
                                                            "_users": set(), "_um": set()})
    envs: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"requests": 0, "writes": 0, "failures": 0,
                                                            "_users": set(), "_um": set()})
    for b in cur_b:
        for agg, k in ((feat, b[2]), (envs, b[3] or "-")):
            a = agg[k]
            a["requests"] += b[5]
            a["writes"] += b[6]
            a["failures"] += b[7]
            a["_users"].add(b[0])
            a["_um"].add((b[0], b[1]))

    def _flat(agg, name):
        rows = [{name: k, "requests": v["requests"], "writes": v["writes"], "failures": v["failures"],
                 "users": len(v["_users"]), "active_minutes": len(v["_um"])} for k, v in agg.items()]
        rows.sort(key=lambda r: (r["active_minutes"], r["requests"]), reverse=True)
        tot = sum(r["active_minutes"] for r in rows) or 1
        for r in rows:
            r["share"] = _pct(r["active_minutes"], tot)
        return rows

    features, env_rows = _flat(feat, "feature"), _flat(envs, "env")

    # audit-derived counts
    audit = [e for e in audit_entries() if e["epoch"] >= since]
    logins = sum(1 for e in audit if e["action"] in ("LOGIN_SUCCESS", "LEGACY_LOGIN_OK"))
    failed_logins = [e for e in audit if e["category"] == "Failed sign-in"]
    config_changes = [e for e in audit if e["category"] in ("Config change", "Bulk operation")]

    directory = _directory()
    kpis = {
        "active_now": {"value": len(active_now), "users": active_now},
        "active_today": {"value": len(active_today), "users": active_today},
        "weekly_active": {"value": len(week_users),
                          "of": len([u for u in directory.values() if u.get("status") == "active"]) or None},
        "active_hours": {"value": cur["active_hours"], "prev": prev["active_hours"],
                         "change_pct": _change(cur["active_hours"], prev["active_hours"]),
                         "avg_session_minutes": cur["avg_session_minutes"], "sessions": cur["sessions"]},
        "writes": {"value": cur["writes"], "prev": prev["writes"], "change_pct": _change(cur["writes"], prev["writes"]),
                   "config_rows_changed": len(config_changes), "reads": cur["requests"] - cur["writes"]},
        "failure_rate": {"value": cur["failure_rate"], "prev": prev["failure_rate"],
                         "failures": cur["failures"], "requests": cur["requests"],
                         "failed_sign_ins": len(failed_logins)},
        "users_in_window": cur["users"],
        "sign_ins": logins,
    }
    peak = max(((d, h, heat[d][h]) for d in range(7) for h in range(24)), key=lambda x: x[2], default=None)
    return {
        "window_days": days, "generated_at": _iso(now), "tz": tz,
        "kpis": kpis,
        "heatmap": {"days": WEEKDAYS, "matrix": heat,
                    "peak": {"day": WEEKDAYS[peak[0]], "hour": peak[1], "minutes": peak[2]} if peak and peak[2] else None},
        "daily": daily_list,
        "features": features,
        "envs": env_rows,
        "insights": _insights(cur_b, cur, prev, features, env_rows, heat, failed_logins,
                              config_changes, directory, last, now, days),
        "definitions": {
            "session_gap_minutes": SESSION_GAP_S // 60, "active_now_minutes": ACTIVE_NOW_S // 60,
            "ignored": ["/auth/me session refresh", "/health", "static files", "unauthenticated requests"],
        },
    }


def _insights(cur_b, cur, prev, features, envs, heat, failed_logins, config_changes,
              directory, last, now, days) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    if not cur_b:
        return [{"severity": "info", "title": "No activity recorded yet",
                 "body": "Usage appears here as soon as people use the Studio. Sign-in alone is not counted."}]
    # trend
    ch = _change(cur["active_hours"], prev["active_hours"])
    if ch is not None and abs(ch) >= 10 and prev["active_hours"] >= 1 and abs(ch) < 500:
        out.append({"severity": "healthy" if ch > 0 else "warning",
                    "title": f"Active time {'up' if ch > 0 else 'down'} {abs(ch):.0f}% on the previous {days} days",
                    "body": f"{cur['active_hours']} hours across {cur['sessions']} sessions, against "
                            f"{prev['active_hours']} hours before. Average session is {cur['avg_session_minutes']} minutes."})
    # peak time
    tot = sum(map(sum, heat)) or 1
    d, h = max(((d, h) for d in range(7) for h in range(24)), key=lambda x: heat[x[0]][x[1]])
    if heat[d][h]:
        out.append({"severity": "info", "title": f"Busiest hour: {WEEKDAYS[d]} {h:02d}:00–{(h + 1) % 24:02d}:00",
                    "body": f"{_pct(heat[d][h], tot)}% of all active minutes fall in that hour. "
                            "Schedule maintenance and deployments away from it."})
    # feature mix
    real = [f for f in features if f["feature"] not in ("Metadata lookups", "Account", "Other")]
    if real:
        top = real[0]
        out.append({"severity": "info", "title": f"{top['feature']} is where most time goes",
                    "body": f"{top['share']}% of active time, used by {top['users']} "
                            f"{'person' if top['users'] == 1 else 'people'}."
                            + (f" Least used: {real[-1]['feature']} ({real[-1]['share']}%)." if len(real) > 2 else "")})
    # failures
    if cur["requests"]:
        fr = cur["failure_rate"]
        by_user = Counter()
        by_feat = Counter()
        for b in cur_b:
            by_user[b[0]] += b[7]
            by_feat[b[2]] += b[7]
        if fr >= 5:
            u, n = by_user.most_common(1)[0]
            fe, fn = by_feat.most_common(1)[0]
            out.append({"severity": "critical" if fr >= 15 else "warning",
                        "title": f"{fr}% of requests failed",
                        "body": f"Most failures come from {u} ({n}) and the {fe} feature ({fn}). "
                                "Open the Audit trail filtered to failures to see the exact requests."})
        else:
            out.append({"severity": "healthy", "title": f"Only {fr}% of requests failed",
                        "body": f"{cur['failures']} of {cur['requests']:,} requests returned an error "
                                "(expired sessions are not counted)."})
    # PROD writes
    prod = next((e for e in envs if e["env"] == "PROD"), None)
    if prod and prod["writes"]:
        out.append({"severity": "warning" if prod["writes"] > 20 else "info",
                    "title": f"{prod['writes']} change requests went to PROD",
                    "body": f"Made by {prod['users']} {'person' if prod['users'] == 1 else 'people'}. "
                            "Each one is listed in the Audit trail with its diff."})
    # failed sign-ins
    if failed_logins:
        per = Counter(e["user"] or "(unknown)" for e in failed_logins)
        u, n = per.most_common(1)[0]
        out.append({"severity": "warning" if n >= 3 else "info",
                    "title": f"{len(failed_logins)} failed sign-in attempt{'s' if len(failed_logins) != 1 else ''}",
                    "body": f"Most from {u} ({n}). Five in a row locks an account for 15 minutes."})
    # concentration of changes
    if len(config_changes) >= 5:
        per = Counter(e["user"] for e in config_changes)
        u, n = per.most_common(1)[0]
        if n / len(config_changes) >= 0.6 and len(per) >= 1:
            out.append({"severity": "info", "title": "Most config changes come from one person",
                        "body": f"{u} made {_pct(n, len(config_changes))}% of {len(config_changes)} changes. "
                                "Worth spreading the knowledge so work doesn't stall when they are away."})
    # dormant accounts
    dormant = [e for e, u in directory.items() if u.get("status") == "active"
               and (e not in last or now - last[e]["ts"] > 14 * 86400)]
    if dormant:
        out.append({"severity": "info",
                    "title": f"{len(dormant)} active account{'s' if len(dormant) != 1 else ''} unused for 14+ days",
                    "body": ", ".join(sorted(dormant)[:5]) + (" and others" if len(dormant) > 5 else "")
                            + ". Consider disabling accounts that are no longer needed."})
    return out


# =========================================================================== people

def _person_row(email: str, bs: List[Bucket], info: Dict[str, Any], last: Optional[Dict[str, Any]],
                now: float, tz: int) -> Dict[str, Any]:
    b7 = [b for b in bs if b[1] >= now - 7 * 86400]
    s30 = derive_sessions(bs)
    s7 = derive_sessions(b7)
    req = sum(b[5] for b in bs)
    fails = sum(b[7] for b in bs)
    feats = Counter()
    envs = Counter()
    for b in bs:
        feats[b[2]] += 1
        envs[b[3]] += b[5]
    top = [f for f, _ in feats.most_common() if f not in ("Metadata lookups", "Account")] or [f for f, _ in feats.most_common()]
    return {
        "email": email,
        "name": info.get("display_name") or email.split("@")[0].replace(".", " ").title(),
        "role": (info.get("role") or "").lower() or None,
        "account_status": info.get("status") or ("unknown" if not info else None),
        "presence": presence(last["ts"] if last else None, now, tz),
        "last_seen": _iso(last["ts"]) if last else None,
        "last_feature": last.get("feature") if last else None,
        "last_env": last.get("env") if last else None,
        "last_login": _iso(_to_epoch(info.get("last_login"))) if info.get("last_login") else None,
        "active_minutes_7d": sum(s["minutes"] for s in s7),
        "active_minutes_30d": sum(s["minutes"] for s in s30),
        "sessions_30d": len(s30),
        "requests_30d": req,
        "writes_30d": sum(b[6] for b in bs),
        "failures_30d": fails,
        "error_rate": _pct(fails, req),
        "top_feature": top[0] if top else None,
        "envs": dict(envs.most_common()),
        "days_active_30d": len({_local(b[1], tz).date() for b in bs}),
    }


def people(days: int = 30, tz: int = 0, now: Optional[float] = None) -> Dict[str, Any]:
    now = now or time.time()
    bs = _by_user(STORE.buckets(now - days * 86400))
    last = STORE.last_seen()
    directory = _directory()
    emails = set(directory) | set(bs)
    rows = [_person_row(e, bs.get(e, []), directory.get(e, {}), last.get(e), now, tz) for e in emails]
    order = {"now": 0, "today": 1, "week": 2, "idle": 3, "never": 4}
    rows.sort(key=lambda r: (order[r["presence"]], -(r["active_minutes_30d"] or 0), r["email"]))
    return {"window_days": days, "generated_at": _iso(now), "users": rows,
            "counts": dict(Counter(r["presence"] for r in rows))}


def person(email: str, days: int = 30, tz: int = 0, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    now = now or time.time()
    email = email.lower()
    since = now - days * 86400
    bs = [b for b in STORE.buckets(since) if b[0] == email]
    directory = _directory()
    last = STORE.last_seen().get(email)
    if not bs and email not in directory and not last:
        return None
    summary = _person_row(email, bs, directory.get(email, {}), last, now, tz)
    raw = STORE.raw_for_user(email, since, limit=400)
    sess = derive_sessions(bs)
    # attach network / browser details from raw events to each session
    for s in sess:
        inside = [r for r in raw if s["start"] <= r["ts"] < s["end"]]
        s["ip"] = inside[0].get("ip") if inside else None
        s["browser"] = browser_of(inside[0].get("ua", "")) if inside else None
        s["start"], s["end"] = _iso(s["start"]), _iso(s["end"])
    sess.reverse()
    daily: Dict[str, Dict[str, int]] = {}
    start_day = _local(since, tz).date()
    for i in range(days + 1):
        k = (start_day + timedelta(days=i)).isoformat()
        daily[k] = {"date": k, "active_minutes": 0, "requests": 0, "writes": 0}
    for b in bs:
        k = _local(b[1], tz).date().isoformat()
        if k in daily:
            daily[k]["requests"] += b[5]
            daily[k]["writes"] += b[6]
    for s in derive_sessions(bs):
        k = _local(s["start"], tz).date().isoformat()
        if k in daily:
            daily[k]["active_minutes"] += s["minutes"]
    feats = Counter()
    for b in bs:
        feats[b[2]] += 1
    tot = sum(feats.values()) or 1
    timeline = [{
        "ts": _iso(r["ts"]), "method": r.get("method"), "route": r.get("route"), "page": r.get("page"),
        "feature": r.get("feature") or feature_for(r.get("route", ""), r.get("page")),
        "env": r.get("env"), "status": r.get("status"), "ms": r.get("ms"),
        "write": is_write(r.get("method", "GET"), r.get("route", "")),
        "failed": is_failure(r.get("status", 200)),
    } for r in raw[:200]]
    audit = [_public(e, with_diff=False) for e in audit_entries() if (e["user"] or "").lower() == email][:25]
    return {"user": summary, "sessions": sess[:60], "daily": list(daily.values()),
            "features": [{"feature": f, "active_minutes": n, "share": _pct(n, tot)} for f, n in feats.most_common()],
            "timeline": timeline, "audit": audit, "window_days": days}


def active(tz: int = 0, now: Optional[float] = None) -> Dict[str, Any]:
    now = now or time.time()
    last = STORE.last_seen()
    directory = _directory()
    midnight = _local_midnight(now, tz)
    today_b = _by_user(STORE.buckets(midnight))

    def row(u, r):
        ss = derive_sessions(today_b.get(u, []))
        cur = ss[-1] if ss else None
        return {"email": u, "name": (directory.get(u) or {}).get("display_name") or u,
                "last_seen": _iso(r["ts"]), "feature": r.get("feature"), "env": r.get("env"),
                "session_minutes": cur["minutes"] if cur else 0,
                "minutes_today": sum(s["minutes"] for s in ss)}

    now_rows = [row(u, r) for u, r in last.items() if now - r["ts"] <= ACTIVE_NOW_S]
    today_rows = [row(u, r) for u, r in last.items() if r["ts"] >= midnight]
    now_rows.sort(key=lambda r: r["last_seen"], reverse=True)
    today_rows.sort(key=lambda r: r["last_seen"], reverse=True)
    return {"now": now_rows, "today": today_rows, "window_minutes": ACTIVE_NOW_S // 60,
            "generated_at": _iso(now)}


# =========================================================================== audit trail

ACTION_LABELS = {
    "CREATE": "Created config", "UPDATE": "Updated config", "DELETE": "Deleted config",
    "CREATE_S3": "Created S3 config", "UPDATE_S3": "Updated S3 config", "DELETE_S3": "Deleted S3 config",
    "STUDIO_INSERT": "Created config", "STUDIO_CREATE": "Created config", "STUDIO_UPDATE": "Updated config",
    "STUDIO_PATCH": "Bulk-updated config", "STUDIO_DELETE": "Deleted config",
    "LOGIN_SUCCESS": "Signed in", "LEGACY_LOGIN_OK": "Signed in (email only)", "LOGOUT": "Signed out",
    "LOGIN_FAILURE": "Wrong password", "LOGIN_BLOCKED": "Sign-in blocked (locked out)",
    "LOGIN_PENDING": "Sign-in while awaiting approval", "LOGIN_DISABLED": "Sign-in to a disabled account",
    "LOGIN_NO_SUCH_USER": "Sign-in with an unknown email", "LOGIN_ACTIVATION_PENDING": "Sign-in before activation",
    "LEGACY_LOGIN_DENIED": "Email-only sign-in refused",
    "SIGNUP": "Requested an account", "SIGNUP_DUPLICATE": "Sign-up with an existing email",
    "PASSWORD_CHANGED": "Changed password", "PASSWORD_CHANGE_BAD_CURRENT": "Password change with wrong current password",
    "RESET_REQUESTED": "Asked for a password reset", "RESET_REQUEST_UNKNOWN": "Reset asked for an unknown email",
    "RESET_BAD_TOKEN": "Used an invalid reset link", "PASSWORD_RESET_VIA_TOKEN": "Reset password with a link",
    "PASSWORD_RESET_SELF": "Reset own password",
    "USER_APPROVED": "Approved a user", "ROLE_CHANGED": "Changed a role", "STATUS_CHANGED": "Changed account status",
    "RESET_LINK_ISSUED": "Issued a reset link", "ENV_ROLES_CHANGED": "Changed environment access",
    "USER_ONBOARDED_LEGACY": "Onboarded a legacy user",
    "REGISTRY_EDIT": "Edited a registry field", "SCAN": "Ran a framework scan", "SCAN_APPLIED": "Applied a scan",
    "REQUEST_FAILED": "Request failed",
}
_FAIL_RE = re.compile(r"FAILURE|DENIED|BLOCKED|BAD_|_BAD|UNKNOWN|DUPLICATE|INVALID|NO_SUCH|"
                      r"^LOGIN_(PENDING|DISABLED|ACTIVATION_PENDING)$|SELF_RESET_|FAILED")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


def category_of(action: str, extra: Optional[Dict[str, Any]] = None) -> str:
    a = (action or "").upper()
    if a in ("STUDIO_PATCH",) or (a.startswith("STUDIO_") and a != "STUDIO_DELETE"
                                  and int((extra or {}).get("bulk") or 1) > 1):
        return "Bulk operation"
    if a in ("CREATE", "UPDATE", "DELETE") or a.endswith("_S3") or a.startswith("STUDIO_"):
        return "Config change"
    if a.startswith(("LOGIN_", "LEGACY_LOGIN")) and _FAIL_RE.search(a):
        return "Failed sign-in"
    if a in ("LOGIN_SUCCESS", "LEGACY_LOGIN_OK", "LOGOUT"):
        return "Sign-in"
    if a in ("USER_APPROVED", "ROLE_CHANGED", "STATUS_CHANGED", "RESET_LINK_ISSUED",
             "ENV_ROLES_CHANGED", "USER_ONBOARDED_LEGACY"):
        return "User admin"
    if a.startswith("REGISTRY"):
        return "Registry"
    if a.startswith("SCAN"):
        return "Scan"
    if a == "REQUEST_FAILED":
        return "Failed request"
    return "Account"


def outcome_of(action: str, extra: Optional[Dict[str, Any]] = None) -> str:
    if (extra or {}).get("errors"):
        return "failure"
    return "failure" if _FAIL_RE.search((action or "").upper()) else "success"


def _cfg(v: Any) -> Any:
    if isinstance(v, dict) and "config_json" in v:
        return v.get("config_json")
    return v


def _config_details(e: Dict[str, Any]) -> str:
    ex = e.get("extra") or {}
    bits = []
    if ex.get("ops"):
        ops = ex["ops"]
        bits.append("; ".join(f"{o.get('op', 'set')} {o.get('path', '')}"
                              + (f" = {o.get('value')!r}" if o.get("value") is not None else "")
                              for o in ops[:4] if isinstance(o, dict)) + (" …" if len(ops) > 4 else ""))
    if ex.get("bulk") and int(ex["bulk"]) > 1:
        bits.append(f"part of a batch of {ex['bulk']}")
    if ex.get("connection"):
        bits.append(f"connection {ex['connection']}")
    return " · ".join(b for b in bits if b)


_CACHE: Dict[str, Any] = {"at": 0.0, "rows": []}
_CACHE_LOCK = threading.Lock()
CACHE_TTL = 10.0


def invalidate_cache() -> None:
    with _CACHE_LOCK:
        _CACHE["at"] = 0.0


def _collect() -> List[Dict[str, Any]]:
    from ..demo import is_demo
    rows: List[Dict[str, Any]] = []

    # 1) config changes (audit.log, plus the demo seed)
    cfg_events: List[Dict[str, Any]] = []
    try:
        from . import audit_logger
        cfg_events.extend(audit_logger.read_recent(limit=5000))
    except Exception:                                             # noqa: BLE001
        pass
    if is_demo():
        from ..demo import usage_seed
        cfg_events.extend(usage_seed.CONFIG_AUDIT)
    for e in cfg_events:
        key = e.get("key") or {}
        ex = e.get("extra") or {}
        before, after = _cfg(e.get("before")), _cfg(e.get("after"))
        rows.append({
            "source": "studio", "epoch": _to_epoch(e.get("ts")) or 0.0, "user": (e.get("user") or "").lower(),
            "action": e.get("action") or "", "category": category_of(e.get("action"), ex),
            "outcome": outcome_of(e.get("action"), ex), "env": ex.get("env"),
            "target": {k: key.get(k) for k in ("workflow_nm", "mapping_nm", "job_nm")} if key else None,
            "details": _config_details(e), "ip": None,
            "before": before, "after": after, "has_diff": bool(before or after),
        })

    # 2) sign-in / account / user admin (APP_AUDIT_LOG)
    try:
        from .. import auth_db
        auth_events = auth_db.list_audit(5000)
    except Exception:                                             # noqa: BLE001
        auth_events = []
    for e in auth_events:
        user = (e.get("email") or "").lower()
        details = str(e.get("details") or "")
        if not user:
            m = _EMAIL_RE.search(details)
            user = m.group(0).lower() if m else ""
        tgt = re.search(r"target=([\w.+-]+@[\w.-]+)", details)
        rows.append({
            "source": "auth", "epoch": _to_epoch(e.get("ts")) or 0.0, "user": user,
            "action": e.get("action") or "", "category": category_of(e.get("action")),
            "outcome": outcome_of(e.get("action")), "env": None,
            "target": {"user": tgt.group(1)} if tgt else None, "details": details,
            "ip": e.get("ip_address"), "before": None, "after": None, "has_diff": False,
        })

    # 3) registry edits + scans
    try:
        from . import field_registry
        ov = field_registry._read_overlay()
        for fw, fields in (ov.get("field_overrides") or {}).items():
            for path, o in (fields or {}).items():
                if o.get("edited_by") and o.get("edited_at"):
                    changed = sorted(k for k in o if k not in ("edited_by", "edited_at", "derive_origin", "learned_pairs"))
                    rows.append({
                        "source": "registry", "epoch": _to_epoch(o["edited_at"]) or 0.0,
                        "user": str(o["edited_by"]).lower(), "action": "REGISTRY_EDIT", "category": "Registry",
                        "outcome": "success", "env": None, "target": {"field": f"{fw}:{path}"},
                        "details": "changed " + ", ".join(changed) if changed else "", "ip": None,
                        "before": None, "after": {k: o[k] for k in changed}, "has_diff": False,
                    })
        for s in ov.get("scans") or []:
            trig = str(s.get("triggered_by") or "scheduler")
            applied = trig.startswith("apply:")
            rows.append({
                "source": "scan", "epoch": _to_epoch(s.get("started_at")) or 0.0,
                "user": trig.split(":", 1)[1].lower() if applied else (trig.lower() if "@" in trig else trig),
                "action": "SCAN_APPLIED" if applied else "SCAN", "category": "Scan",
                "outcome": "failure" if s.get("errors") else "success", "env": s.get("env"),
                "target": None,
                "details": f"{s.get('changes') or 0} change(s)" + (", applied" if s.get("applied") else "")
                           + (f", {len(s['errors'])} error(s)" if s.get("errors") else ""),
                "ip": None, "before": None, "after": None, "has_diff": False,
            })
    except Exception:                                             # noqa: BLE001
        pass

    # 4) failed write requests (activity log)
    for r in STORE.failed_writes():
        rows.append({
            "source": "activity", "epoch": float(r["ts"]), "user": r.get("user") or "",
            "action": "REQUEST_FAILED", "category": "Failed request", "outcome": "failure",
            "env": r.get("env"), "target": None,
            "details": f"{r.get('method')} {r.get('route')} returned {r.get('status')} ({r.get('feature')})",
            "ip": r.get("ip"), "before": None, "after": None, "has_diff": False,
        })

    seen: Counter = Counter()
    for r in rows:
        t = r["target"] or {}
        r["target_text"] = " / ".join(str(v) for v in t.values() if v)
        r["label"] = ACTION_LABELS.get(r["action"].upper(), r["action"].replace("_", " ").capitalize())
        h = hashlib.sha1(f"{r['source']}|{r['epoch']:.3f}|{r['user']}|{r['action']}|{r['target_text']}|{r['details']}"
                         .encode()).hexdigest()[:14]
        seen[h] += 1
        r["id"] = h if seen[h] == 1 else f"{h}-{seen[h]}"
    rows.sort(key=lambda r: r["epoch"], reverse=True)
    return rows


def audit_entries() -> List[Dict[str, Any]]:
    with _CACHE_LOCK:
        if time.time() - _CACHE["at"] < CACHE_TTL:
            return _CACHE["rows"]
    rows = _collect()
    with _CACHE_LOCK:
        _CACHE.update(at=time.time(), rows=rows)
    return rows


def _public(e: Dict[str, Any], with_diff: bool = True) -> Dict[str, Any]:
    out = {k: v for k, v in e.items() if k not in ("epoch", "before", "after")}
    out["ts"] = _iso(e["epoch"])
    if with_diff and (e["has_diff"] or e["after"]):
        out["before"], out["after"] = e["before"], e["after"]
    return out


def _split(v: Optional[Sequence[str] | str]) -> List[str]:
    if not v:
        return []
    items = [v] if isinstance(v, str) else list(v)
    return [x.strip() for it in items for x in str(it).split(",") if x.strip()]


def _day_bound(s: Optional[str], tz: int, end: bool) -> Optional[float]:
    if not s:
        return None
    s = s.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        d = datetime.fromisoformat(s) + (timedelta(days=1) if end else timedelta())
        return d.replace(tzinfo=timezone.utc).timestamp() - tz * 60
    return _to_epoch(s)


def filter_audit(*, users=None, actions=None, categories=None, envs=None, q: Optional[str] = None,
                 outcome: Optional[str] = None, start: Optional[str] = None, end: Optional[str] = None,
                 tz: int = 0) -> List[Dict[str, Any]]:
    us, acts, cats, es = (set(x.lower() for x in _split(users)), set(x.upper() for x in _split(actions)),
                          set(_split(categories)), set(x.upper() for x in _split(envs)))
    lo, hi = _day_bound(start, tz, False), _day_bound(end, tz, True)
    ql = (q or "").strip().lower()
    out = []
    for e in audit_entries():
        if us and (e["user"] or "").lower() not in us:
            continue
        if acts and e["action"].upper() not in acts:
            continue
        if cats and e["category"] not in cats:
            continue
        if es and (e["env"] or "-").upper() not in es:
            continue
        if outcome in ("success", "failure") and e["outcome"] != outcome:
            continue
        if lo is not None and e["epoch"] < lo:
            continue
        if hi is not None and e["epoch"] >= hi:
            continue
        if ql and ql not in f"{e['target_text']} {e['details']} {e['label']} {e['user']}".lower():
            continue
        out.append(e)
    return out


def audit_page(*, page: int = 1, page_size: int = 10, **filters) -> Dict[str, Any]:
    rows = filter_audit(**filters)
    page_size = max(1, min(200, page_size))
    pages = max(1, -(-len(rows) // page_size))
    page = max(1, min(page, pages))
    allrows = audit_entries()

    def facet(key):
        c = Counter((e[key] or "-") for e in allrows)
        return [{"value": k, "count": n} for k, n in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))]

    actions = Counter(e["action"] for e in allrows)
    return {
        "items": [_public(e) for e in rows[(page - 1) * page_size: page * page_size]],
        "total": len(rows), "page": page, "page_size": page_size, "pages": pages,
        "summary": {"failures": sum(1 for e in rows if e["outcome"] == "failure"),
                    "users": len({e["user"] for e in rows if e["user"]}),
                    "by_category": dict(Counter(e["category"] for e in rows).most_common())},
        "facets": {
            "users": facet("user"), "categories": facet("category"), "envs": facet("env"),
            "actions": [{"value": a, "label": ACTION_LABELS.get(a.upper(), a), "count": n}
                        for a, n in actions.most_common()],
        },
    }


CSV_COLUMNS = ["ts", "user", "category", "action", "label", "outcome", "env", "workflow_nm",
               "mapping_nm", "job_nm", "target", "details", "ip", "source", "has_diff"]


def _csv_safe(v: Any) -> Any:
    """Neutralise spreadsheet formulas (CSV injection)."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def audit_csv(**filters) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_COLUMNS)
    for e in filter_audit(**filters)[:50000]:
        t = e["target"] or {}
        w.writerow([_csv_safe(v) for v in (
            _iso(e["epoch"]), e["user"], e["category"], e["action"], e["label"], e["outcome"],
            e["env"] or "", t.get("workflow_nm") or "", t.get("mapping_nm") or "", t.get("job_nm") or "",
            e["target_text"], e["details"], e["ip"] or "", e["source"], "yes" if e["has_diff"] else "no")])
    return buf.getvalue()


# =========================================================================== one day (usage-day-v1)
# "Is this person actually using the Studio?" - a day at a time, in plain words.

_DESCRIBE: List[Tuple[str, str, str, bool]] = [
    # (method or *, route regex, sentence, background)
    ("POST", r"^/auth/login", "Signed in", False),
    ("POST", r"^/auth/logout", "Signed out", False),
    ("POST", r"^/auth/change-password", "Changed their password", False),
    ("GET", r"^/studio/configs/one", "Opened a config", False),
    ("GET", r"^/studio/configs$", "Browsed the config list", False),
    ("POST", r"^/studio/configs/bulk", "Saved configs", False),
    ("POST", r"^/studio/configs/patch", "Bulk-updated configs", False),
    ("POST", r"^/studio/configs/delete", "Deleted configs", False),
    ("POST", r"^/studio/configs/test", "Ran a config test", False),
    ("POST", r"^/studio/configs/fetch", "Loaded configs into a tool", False),
    ("POST", r"^/studio/dq/(parse|build)", "Worked on DQ checks", False),
    ("POST", r"^/studio/scan", "Ran a field-registry scan", False),
    ("PATCH", r"^/studio/registry", "Edited the field registry", False),
    ("GET", r"^/dq-trending/series", "Looked at a DQ trend", False),
    ("GET", r"^/dq-trending/sample", "Opened rejected sample rows", False),
    ("GET", r"^/load-trending/series", "Looked at a load trend", False),
    ("GET", r"^/load-trending/export", "Exported a load trend", False),
    ("GET", r"^/audit-insights/", "Looked at audit insights", False),
    ("*", r"^/ai-reliability/(evaluate|run)", "Ran AI reliability tests", False),
    ("*", r"^/ai-reliability/(discover|profile)", "Profiled a table for AI tests", False),
    ("*", r"^/ai-reliability/(save|decisions)", "Saved AI test decisions", False),
    ("*", r"^/ai-reliability", "Used AI data reliability", False),
    ("*", r"^/s2tm", "Used the S2TM test builder", False),
    ("*", r"^/admin/users", "Managed users and access", False),
    ("GET", r"^/usage/", "Looked at usage and audit", False),
    ("GET", r"^/audit", "Looked at the audit log", False),
    ("POST", r"^/dq-sample", "Ran DQ checks on a sample", False),
    # supporting calls a page makes on its own - folded away
    ("*", r"^/studio/lint", "Config checks (automatic)", True),
    ("*", r"^/studio/registry", "Loaded field definitions", True),
    ("*", r"^/metadata", "Looked up tables and columns", True),
    ("*", r"^/studio/overview", "Loaded the dashboard", True),
    ("*", r"^/dq-trending/", "Loaded DQ trending options", True),
    ("*", r"^/load-trending/", "Loaded load trending options", True),
    ("*", r"^/auth/", "Session check", True),
]
_DESCRIBE_RX = [(m, re.compile(rx), s, bg) for m, rx, s, bg in _DESCRIBE]


def describe(method: str, route: str, page: Optional[str] = None) -> Tuple[str, bool]:
    route = route or ""
    for m, rx, s, bg in _DESCRIBE_RX:
        if (m == "*" or m == method) and rx.search(route):
            return s, bg
    if method == "GET":
        return (f"Viewed {feature_for(route, page)}", True)
    return (f"{method} {route}", False)


def classify(active_minutes: int, requests: int, writes: int, meaningful: int) -> Dict[str, str]:
    if requests == 0:
        return {"level": "none", "label": "Didn't use it", "tone": "neutral"}
    if writes >= 3 or active_minutes >= 30:
        return {"level": "engaged", "label": "Worked in the Studio", "tone": "ok"}
    if writes > 0 or active_minutes >= 5 or meaningful >= 5:
        return {"level": "active", "label": "Used it", "tone": "brand"}
    return {"level": "light", "label": "Looked in briefly", "tone": "warn"}


def _day_window(date: str, tz: int) -> Tuple[float, float]:
    d = datetime.strptime(date, "%Y-%m-%d")
    start = d.replace(tzinfo=timezone.utc).timestamp() - tz * 60
    return start, start + 86400


def _hours(bs: List[Bucket], tz: int) -> List[int]:
    h = [0] * 24
    for b in bs:
        h[_local(b[1], tz).hour] += 1
    return h


def day_users(date: str, tz: int = 0) -> Dict[str, Any]:
    """Everyone's use of the Studio on one local day."""
    start, end = _day_window(date, tz)
    bs = [b for b in STORE.buckets(start) if b[1] < end]
    by = _by_user(bs)
    directory = _directory()
    rows = []
    for email in sorted(set(by) | set(directory)):
        ub = by.get(email, [])
        sess = derive_sessions(ub)
        req, w, f = sum(b[5] for b in ub), sum(b[6] for b in ub), sum(b[7] for b in ub)
        mins = sum(s["minutes"] for s in sess)
        feats = Counter()
        for b in ub:
            feats[b[2]] += b[5]
        info = directory.get(email, {})
        meaningful = sum(n for ft, n in feats.items() if ft not in ("Metadata lookups", "Account"))
        rows.append({
            "email": email, "name": info.get("display_name") or email.split("@")[0].replace(".", " ").title(),
            "role": (info.get("role") or "").lower() or None, "account_status": info.get("status"),
            "first_seen": _iso(min(b[1] for b in ub)) if ub else None,
            "last_seen": _iso(max(b[1] for b in ub) + 59) if ub else None,
            "active_minutes": mins, "sessions": len(sess), "requests": req, "writes": w, "failures": f,
            "features": [ft for ft, _ in feats.most_common(4)], "hours": _hours(ub, tz),
            **{"usage": classify(mins, req, w, meaningful)},
        })
    rows.sort(key=lambda r: (-r["active_minutes"], -r["requests"], r["email"]))
    counts = Counter(r["usage"]["level"] for r in rows)
    return {"date": date, "tz": tz, "users": rows,
            "summary": {"engaged": counts["engaged"], "active": counts["active"], "light": counts["light"],
                        "none": counts["none"], "people": len(rows),
                        "active_minutes": sum(r["active_minutes"] for r in rows),
                        "writes": sum(r["writes"] for r in rows)}}


def person_day(email: str, date: str, tz: int = 0) -> Optional[Dict[str, Any]]:
    """What one person did on one local day, as a readable timeline."""
    email = email.lower()
    start, end = _day_window(date, tz)
    directory = _directory()
    ub = [b for b in STORE.buckets(start) if b[0] == email and b[1] < end]
    raw = [r for r in STORE.raw_for_user(email, start, limit=5000) if r.get("ts", 0) < end]
    if not ub and not raw and email not in directory:
        return None
    raw.sort(key=lambda r: r["ts"])
    sess = derive_sessions(ub)
    for s in sess:
        s["start"], s["end"] = _iso(s["start"]), _iso(s["end"])
    req, w, f = sum(b[5] for b in ub), sum(b[6] for b in ub), sum(b[7] for b in ub)
    mins = sum(s["minutes"] for s in sess)

    events: List[Dict[str, Any]] = []
    background = Counter()
    for r in raw:
        text, bg = describe(r.get("method", "GET"), r.get("route", ""), r.get("page"))
        feat = r.get("feature") or feature_for(r.get("route", ""), r.get("page"))
        failed = is_failure(r.get("status", 200))
        if bg and not failed:
            background[text] += 1
            continue
        last = events[-1] if events else None
        if last and last["text"] == text and last["feature"] == feat and not failed and not last["failed"] \
                and r["ts"] - last["_end"] <= 600:
            last["count"] += 1
            last["_end"] = r["ts"]
            last["end"] = _iso(r["ts"])
            continue
        events.append({"ts": _iso(r["ts"]), "end": None, "_end": r["ts"], "text": text, "feature": feat,
                       "page": r.get("page"), "env": r.get("env"), "status": r.get("status"),
                       "write": is_write(r.get("method", "GET"), r.get("route", "")), "failed": failed,
                       "route": f'{r.get("method")} {r.get("route")}', "count": 1})
    for e in events:
        e.pop("_end", None)
    audit = [_public(e, with_diff=False) for e in audit_entries()
             if (e["user"] or "").lower() == email and start <= (e.get("epoch") or 0) < end]
    feats = Counter()
    for b in ub:
        feats[b[2]] += b[5]
    meaningful = len(events)
    usage = classify(mins, req, w, meaningful)
    info = directory.get(email, {})
    if req:
        first, lastt = _local(min(b[1] for b in ub), tz), _local(max(b[1] for b in ub) + 59, tz)
        verdict = (f"{usage['label']}: {mins} active minute{'s' if mins != 1 else ''} across {len(sess)} "
                   f"session{'s' if len(sess) != 1 else ''} between {first:%H:%M} and {lastt:%H:%M}, "
                   f"{len(events)} meaningful action{'s' if len(events) != 1 else ''}"
                   f"{f' including {w} change' + ('s' if w != 1 else '') if w else ''}.")
    else:
        verdict = "No activity recorded on this day."
    # the 5 weeks around the day, for the calendar strip
    cal_start = start - 34 * 86400
    cal_b = [b for b in STORE.buckets(cal_start) if b[0] == email and b[1] < end]
    per_day: Dict[str, List[Bucket]] = defaultdict(list)
    for b in cal_b:
        per_day[_local(b[1], tz).date().isoformat()].append(b)
    d0 = datetime.strptime(date, "%Y-%m-%d").date()
    calendar = []
    for i in range(34, -1, -1):
        k = (d0 - timedelta(days=i)).isoformat()
        dbs = per_day.get(k, [])
        calendar.append({"date": k, "active_minutes": sum(s["minutes"] for s in derive_sessions(dbs)),
                         "writes": sum(b[6] for b in dbs), "requests": sum(b[5] for b in dbs)})
    return {
        "date": date, "tz": tz,
        "user": {"email": email, "name": info.get("display_name") or email.split("@")[0].replace(".", " ").title(),
                 "role": (info.get("role") or "").lower() or None, "account_status": info.get("status")},
        "usage": usage, "verdict": verdict,
        "summary": {"active_minutes": mins, "sessions": len(sess), "requests": req, "writes": w, "failures": f,
                    "actions": len(events), "first_seen": _iso(min(b[1] for b in ub)) if ub else None,
                    "last_seen": _iso(max(b[1] for b in ub) + 59) if ub else None,
                    "features": [{"feature": ft, "requests": n} for ft, n in feats.most_common()]},
        "hours": _hours(ub, tz), "sessions": sess, "events": events,
        "background": [{"text": t, "count": n} for t, n in background.most_common()],
        "audit": audit, "calendar": calendar,
    }
