"""The skill library: DAA_SKILLS / DAA_SKILL_VERSIONS / DAA_SKILL_RUNS / DAA_SKILL_PROPOSALS."""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

from .. import db
from ..config import TargetConfig
from . import model

log = logging.getLogger("daa.skills.store")


def _load(raw: Any) -> Dict[str, Any]:
    try:
        return json.loads(raw.read() if hasattr(raw, "read") else str(raw or "{}"))
    except ValueError:
        return {}


def _row(r: Dict[str, Any], with_definition: bool = True) -> Dict[str, Any]:
    out = {k: v for k, v in r.items() if k != "definition"}
    for k in ("created_at", "updated_at", "last_run_at"):
        if out.get(k) is not None:
            out[k] = str(out[k])[:19]
    for k in ("skill_id", "owner_user_id", "version", "runs", "source_message_id", "forked_from"):
        if out.get(k) is not None:
            out[k] = int(out[k])
    out["mean_grade"] = (round(float(r.get("grade_points") or 0) / int(r["runs"]), 2) if int(r.get("runs") or 0) else None)
    if with_definition:
        out["definition"] = _load(r.get("definition"))
    return out


def _unique_slug(conn: Any, user_id: int, target: TargetConfig, slug: str, skill_id: Optional[int] = None) -> str:
    base = slug or "skill"
    cand = base
    for i in range(2, 50):
        row = db.fetch_one(conn, "SELECT skill_id FROM daa_skills WHERE owner_user_id = :u AND env_code = :e AND db_code = :d AND slug = :s", {"u": user_id, "e": target.env, "d": target.db, "s": cand})
        if not row or (skill_id and int(row["skill_id"]) == skill_id):
            return cand
        cand = f"{base[:55]}-{i}"
    return f"{base[:50]}-{abs(hash(base)) % 10000}"


def create(user_id: int, target: TargetConfig, definition: Dict[str, Any], source_message_id: Optional[int] = None, forked_from: Optional[int] = None,
           note: str = "", scope: str = "private") -> Dict[str, Any]:
    d = model.validate(definition)
    if scope not in model.SCOPES:
        scope = "private"
    try:                                                              # a skill never carries a credential (app/security/redact.py)
        from app.security import redact as _sec_redact
        if _sec_redact.contains_secret(json.dumps(d, default=str), strict=False):
            raise model.SkillError("the skill contains something that looks like a credential. Remove it (use an input the person fills in at run time) and try again")
    except ImportError:
        pass
    with db.app_conn() as conn:
        d["slug"] = _unique_slug(conn, user_id, target, d["slug"])
        text = json.dumps(d, default=str)
        sid = db.insert_returning_id(conn, "INSERT INTO daa_skills (owner_user_id, env_code, db_code, kind, slug, name, description, scope, version, definition, source_message_id, forked_from) "
                                           "VALUES (:u, :e, :d, :k, :s, :n, :dsc, :sc, 1, :def, :m, :f)",
                                     {"u": user_id, "e": target.env, "d": target.db, "k": d["kind"], "s": d["slug"], "n": d["name"], "dsc": d["description"], "sc": scope, "def": text,
                                      "m": source_message_id, "f": forked_from}, "skill_id")
        db.execute(conn, "INSERT INTO daa_skill_versions (skill_id, version, definition, changed_by, change_kind, note) VALUES (:s, 1, :d, :u, :k, :n)",
                   {"s": sid, "d": text, "u": user_id, "k": "forked" if forked_from else "created", "n": note[:400]})
    return get(sid, user_id) or {"skill_id": sid}


def get(skill_id: int, user_id: Optional[int] = None, target: Optional[TargetConfig] = None, active_only: bool = False) -> Optional[Dict[str, Any]]:
    """The skill when the person may see it: own, team-shared on any target, or standard. v7.6: active_only refuses an
    archived skill (stack items and explicit runs); `target` is informational -- callers decide what crossing a
    target means (a private skill never runs on another database; a shared one runs with its stale check)."""
    try:
        with db.app_conn() as conn:
            r = db.fetch_one(conn, "SELECT * FROM daa_skills WHERE skill_id = :i", {"i": skill_id})
    except Exception as exc:  # noqa: BLE001
        log.info("skill unavailable: %s", exc)
        return None
    if not r:
        return None
    if user_id is not None and int(r["owner_user_id"]) != user_id and r["scope"] == "private":
        return None
    if active_only and r.get("status") == "archived":
        return None
    out = _row(r)
    out["mine"] = user_id is not None and int(r["owner_user_id"]) == user_id
    if user_id is not None and not out["mine"]:                 # v7.6: another person sees the shared view (no drafting notes, no raw question)
        out["definition"] = shared_view(out["definition"])
        out["description"] = out["definition"].get("description") or ""
    return out


def list_for(user_id: int, target: Optional[TargetConfig] = None, text: str = "", include_archived: bool = False, kind: Optional[str] = None) -> List[Dict[str, Any]]:
    """Own skills on the target + team / standard skills on the target, newest first. `text` filters name / description / triggers."""
    where = ["(s.owner_user_id = :u OR s.scope IN ('team', 'standard'))"]
    params: Dict[str, Any] = {"u": user_id}
    if target is not None:
        where.append("s.env_code = :e AND s.db_code = :d")
        params.update({"e": target.env, "d": target.db})
    if not include_archived:
        where.append("s.status = 'active'")
    if kind in model.KINDS:
        where.append("s.kind = :k")
        params["k"] = kind
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT s.*, (SELECT u.display_name FROM daa_users u WHERE u.user_id = s.owner_user_id) AS owner_name FROM daa_skills s WHERE " + " AND ".join(where) +
                                " ORDER BY CASE s.scope WHEN 'standard' THEN 0 WHEN 'team' THEN 1 ELSE 2 END, s.updated_at DESC FETCH FIRST 300 ROWS ONLY", params)
    except Exception as exc:  # noqa: BLE001
        log.info("skills unavailable: %s", exc)
        return []
    out = []
    t = (text or "").strip().lower()
    defs = []
    for r in rows:
        d = _load(r.get("definition"))
        hay = " ".join([str(r.get("name") or ""), str(r.get("description") or ""), " ".join(d.get("triggers") or []), str(r.get("slug") or "")]).lower()
        if t and t not in hay:
            continue
        item = _row(r, with_definition=False)
        item["mine"] = int(r["owner_user_id"]) == user_id
        if not item["mine"]:
            item["description"] = shared_view({"description": r.get("description") or ""}).get("description") or ""
        item["summary"] = model.summary(d)
        out.append(item); defs.append(d)
    # v7.7: a stack's card names the skills it runs (one lookup for every item of every stack in the list)
    want = sorted({int(it["skill_id"]) for d in defs if d.get("kind") == "stack" for it in d.get("items") or [] if it.get("skill_id")})
    names: Dict[int, Dict[str, Any]] = {}
    if want:
        try:
            with db.app_conn() as conn:
                for i in range(0, len(want), 100):
                    chunk = want[i:i + 100]
                    for r in db.fetch_all(conn, "SELECT skill_id, name, slug, status FROM daa_skills WHERE skill_id IN (" + ", ".join(f":i{k}" for k in range(len(chunk))) + ")", {f"i{k}": v for k, v in enumerate(chunk)}):
                        names[int(r["skill_id"])] = {"name": r["name"], "slug": r["slug"], "status": r["status"]}
        except Exception as exc:  # noqa: BLE001
            log.info("stack item names unavailable: %s", exc)
    for item, d in zip(out, defs):
        if d.get("kind") == "stack":
            item["summary"]["items"] = [{**it, **names.get(int(it["skill_id"]), {"name": f"skill {it['skill_id']}", "slug": "", "status": "missing"})} for it in d.get("items") or []]
    return out


def update_definition(skill_id: int, user_id: int, definition: Dict[str, Any], change_kind: str = "edited", note: str = "") -> Optional[Dict[str, Any]]:
    """A new version (owner only; admins use their own copy via fork). Returns the skill or None when not allowed."""
    d = model.validate(definition)
    with db.app_conn() as conn:
        r = db.fetch_one(conn, "SELECT owner_user_id, version, env_code, db_code, definition FROM daa_skills WHERE skill_id = :i", {"i": skill_id})
        if not r or int(r["owner_user_id"]) != user_id:
            return None
        from ..config import get_config
        target = get_config().target(r["env_code"], r["db_code"])
        d["slug"] = _unique_slug(conn, user_id, target, d["slug"], skill_id)
        old = _load(r["definition"])
        if old == d:
            return get(skill_id, user_id)
        ver = int(r["version"]) + 1
        text = json.dumps(d, default=str)
        db.execute(conn, "UPDATE daa_skills SET version = :v, definition = :d, name = :n, slug = :s, description = :dsc, kind = :k, updated_at = SYSTIMESTAMP WHERE skill_id = :i",
                   {"v": ver, "d": text, "n": d["name"], "s": d["slug"], "dsc": d["description"], "k": d["kind"], "i": skill_id})
        db.execute(conn, "INSERT INTO daa_skill_versions (skill_id, version, definition, changed_by, change_kind, note) VALUES (:s, :v, :d, :u, :k, :n)",
                   {"s": skill_id, "v": ver, "d": text, "u": user_id, "k": change_kind if change_kind in ("created", "edited", "patched", "restored", "forked") else "edited",
                    "n": (note or "; ".join(model.diff_versions(old, d)))[:400]})
        prune_versions(conn, skill_id)
    return get(skill_id, user_id)


MAX_VERSIONS = 30
PROPOSAL_DAYS = 60


def prune_versions(conn: Any, skill_id: int, keep: int = MAX_VERSIONS) -> int:
    """v7.6: bounded history -- the newest `keep` versions stay, plus version 1 and the versions a restore or a fork
    pointed at (change_kind restored/forked), so the trail of where a skill came from survives. No scheduler: runs
    when a version is written."""
    try:
        rows = db.fetch_all(conn, "SELECT version, change_kind FROM daa_skill_versions WHERE skill_id = :s ORDER BY version DESC", {"s": skill_id})
    except Exception:  # noqa: BLE001
        return 0
    if len(rows) <= keep:
        return 0
    doomed = [int(r["version"]) for r in rows[keep:] if int(r["version"]) != 1 and r.get("change_kind") not in ("restored", "forked")]
    n = 0
    for v in doomed:
        n += int(db.execute(conn, "DELETE FROM daa_skill_versions WHERE skill_id = :s AND version = :v", {"s": skill_id, "v": v}) or 0)
    return n


def _note_version(conn: Any, skill_id: int, user_id: int, note: str) -> None:
    """A version row that records an action on the skill (scope changed, archived, restored) without changing its
    definition -- so an admin's action on someone's skill is on the record the owner sees."""
    r = db.fetch_one(conn, "SELECT version, definition FROM daa_skills WHERE skill_id = :i", {"i": skill_id})
    if not r:
        return
    ver = int(r["version"]) + 1
    db.execute(conn, "UPDATE daa_skills SET version = :v, updated_at = SYSTIMESTAMP WHERE skill_id = :i", {"v": ver, "i": skill_id})
    db.execute(conn, "INSERT INTO daa_skill_versions (skill_id, version, definition, changed_by, change_kind, note) VALUES (:s, :v, :d, :u, 'edited', :n)",
               {"s": skill_id, "v": ver, "d": _text_of(r["definition"]), "u": user_id, "n": note[:400]})
    prune_versions(conn, skill_id)


def _text_of(raw: Any) -> str:
    if hasattr(raw, "read"):
        raw = raw.read()
    return raw if isinstance(raw, str) else json.dumps(_load(raw), default=str)


def versions(skill_id: int, user_id: int) -> List[Dict[str, Any]]:
    if not get(skill_id, user_id):
        return []
    with db.app_conn() as conn:
        rows = db.fetch_all(conn, "SELECT version, changed_by, change_kind, note, created_at FROM daa_skill_versions WHERE skill_id = :s ORDER BY version DESC", {"s": skill_id})
    return [{**r, "version": int(r["version"]), "created_at": str(r["created_at"])[:19]} for r in rows]


def version_definition(skill_id: int, version: int) -> Optional[Dict[str, Any]]:
    with db.app_conn() as conn:
        r = db.fetch_one(conn, "SELECT definition FROM daa_skill_versions WHERE skill_id = :s AND version = :v", {"s": skill_id, "v": version})
    return _load(r["definition"]) if r else None


def restore(skill_id: int, user_id: int, version: int) -> Optional[Dict[str, Any]]:
    d = version_definition(skill_id, version)
    if not d:
        return None
    return update_definition(skill_id, user_id, d, "restored", f"restored version {version}")


def set_scope(skill_id: int, user_id: int, scope: str, is_admin: bool = False) -> bool:
    if scope not in model.SCOPES or (scope == "standard" and not is_admin):
        return False
    with db.app_conn() as conn:
        r = db.fetch_one(conn, "SELECT owner_user_id, scope FROM daa_skills WHERE skill_id = :i", {"i": skill_id})
        if not r or (int(r["owner_user_id"]) != user_id and not is_admin):
            return False
        if r["scope"] == scope:
            return True
        n = db.execute(conn, "UPDATE daa_skills SET scope = :sc, updated_at = SYSTIMESTAMP WHERE skill_id = :i", {"sc": scope, "i": skill_id})
        if n and int(r["owner_user_id"]) != user_id:            # v7.6: an admin's action on someone's skill is on its record (a version row)
            _note_version(conn, skill_id, user_id, f"scope {r['scope']} -> {scope} by admin (user {user_id})")
    return bool(n)


def archive(skill_id: int, user_id: int, archived: bool = True, is_admin: bool = False) -> bool:
    with db.app_conn() as conn:
        r = db.fetch_one(conn, "SELECT owner_user_id, status FROM daa_skills WHERE skill_id = :i", {"i": skill_id})
        if not r or (int(r["owner_user_id"]) != user_id and not is_admin):
            return False
        st = "archived" if archived else "active"
        if r["status"] == st:
            return True
        n = db.execute(conn, "UPDATE daa_skills SET status = :st, updated_at = SYSTIMESTAMP WHERE skill_id = :i", {"st": st, "i": skill_id})
        if n and int(r["owner_user_id"]) != user_id:
            _note_version(conn, skill_id, user_id, f"{'archived' if archived else 'restored from archive'} by admin (user {user_id})")
    return bool(n)


def fork(skill_id: int, user_id: int, target: TargetConfig, new_name: Optional[str] = None) -> Optional[Dict[str, Any]]:
    src = get(skill_id, user_id)
    if not src:
        return None
    d = dict(src["definition"])
    d["name"] = (new_name or f"{src['name']} (copy)")[:120]
    d["slug"] = model.slugify(d["name"])
    return create(user_id, target, d, source_message_id=src.get("source_message_id"), forked_from=skill_id, note=f"forked from skill {skill_id} v{src['version']}")


def find_by_slug(user_id: int, target: TargetConfig, slug: str) -> Optional[Dict[str, Any]]:
    """Own skill first, then team / standard skills with that slug on the target."""
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT * FROM daa_skills WHERE env_code = :e AND db_code = :d AND slug = :s AND status = 'active' AND (owner_user_id = :u OR scope IN ('team', 'standard')) "
                                      "ORDER BY CASE WHEN owner_user_id = :u THEN 0 WHEN scope = 'standard' THEN 1 ELSE 2 END", {"e": target.env, "d": target.db, "s": slug, "u": user_id})
    except Exception as exc:  # noqa: BLE001
        log.info("skill lookup failed: %s", exc)
        return None
    if not rows:
        return None
    out = _row(rows[0]); out["mine"] = int(rows[0]["owner_user_id"]) == user_id
    return out


def candidates(user_id: int, target: TargetConfig) -> List[Dict[str, Any]]:
    """Name, slug and triggers of every usable skill on the target (for invocation matching)."""
    try:
        with db.app_conn() as conn:
            # v7.6: own -> standard -> team, newest first, so a slug the person owns wins over a teammate's (the order used to be the table's)
            rows = db.fetch_all(conn, "SELECT skill_id, kind, name, slug, scope, owner_user_id, definition FROM daa_skills WHERE env_code = :e AND db_code = :d AND status = 'active' "
                                      "AND (owner_user_id = :u OR scope IN ('team', 'standard')) "
                                      "ORDER BY CASE WHEN owner_user_id = :u THEN 0 WHEN scope = 'standard' THEN 1 ELSE 2 END, skill_id DESC", {"e": target.env, "d": target.db, "u": user_id})
    except Exception as exc:  # noqa: BLE001
        log.info("skill candidates unavailable: %s", exc)
        return []
    out = []
    for r in rows:
        d = _load(r.get("definition"))
        out.append({"skill_id": int(r["skill_id"]), "kind": r["kind"], "name": r["name"], "slug": r["slug"], "scope": r["scope"], "mine": int(r["owner_user_id"]) == user_id,
                    "triggers": d.get("triggers") or [], "params": d.get("params") or []})
    return out


# --------------------------------------------------------------------------- #
# runs and proposals
# --------------------------------------------------------------------------- #

def record_run(skill_id: int, version: int, user_id: int, conversation_id: Optional[int], message_id: Optional[int], params: Dict[str, Any], grade: Optional[str],
               cost_usd: Any, elapsed_sec: Any, steps: int, steps_done: int, stack_id: Optional[int] = None) -> Optional[int]:
    try:
        with db.app_conn() as conn:
            rid = db.insert_returning_id(conn, "INSERT INTO daa_skill_runs (skill_id, version, stack_id, user_id, conversation_id, message_id, params, grade, cost_usd, elapsed_sec, steps, steps_done) "
                                               "VALUES (:s, :v, :st, :u, :c, :m, :p, :g, :cost, :el, :n, :d)",
                                         {"s": skill_id, "v": version, "st": stack_id, "u": user_id, "c": conversation_id, "m": message_id, "p": json.dumps(params, default=str)[:2000],
                                          "g": grade, "cost": cost_usd, "el": elapsed_sec, "n": steps, "d": steps_done}, "run_id")
            db.execute(conn, "UPDATE daa_skills SET runs = runs + 1, grade_points = grade_points + :gp, cost_total = cost_total + :c, last_run_at = SYSTIMESTAMP, last_grade = :g WHERE skill_id = :i",
                       {"gp": model.GRADE_ORDER.get(grade or "", 0), "c": float(cost_usd or 0), "g": grade, "i": skill_id})
            return int(rid)
    except Exception as exc:  # noqa: BLE001
        log.info("skill run not recorded: %s", exc)
        return None


def runs_of(skill_id: int, user_id: int, limit: int = 30) -> List[Dict[str, Any]]:
    """v7.6: a shared skill's run history shows the viewer their OWN runs (another person's inputs and chats are theirs)."""
    sk = get(skill_id, user_id)
    if not sk:
        return []
    mine_only = not sk.get("mine")
    with db.app_conn() as conn:
        rows = db.fetch_all(conn, "SELECT run_id, version, stack_id, user_id, conversation_id, message_id, params, grade, cost_usd, elapsed_sec, steps, steps_done, created_at FROM daa_skill_runs "
                                  "WHERE skill_id = :s" + (" AND user_id = :u" if mine_only else "") + " ORDER BY run_id DESC FETCH FIRST :n ROWS ONLY",
                            {"s": skill_id, "n": limit, **({"u": user_id} if mine_only else {})})
    out = []
    for r in rows:
        item = {k: (int(v) if k.endswith("_id") and v is not None else v) for k, v in r.items()}
        item["params"] = _load(r.get("params"))
        item["created_at"] = str(r["created_at"])[:19]
        out.append(item)
    return out


def estimate(skill_id: int) -> Dict[str, Any]:
    """Typical cost / time / grade from the run history (for the card and the confirmation before a run)."""
    try:
        with db.app_conn() as conn:
            # v7.6: standalone runs only -- a run inside a stack carries the whole stack's cost and time
            r = db.fetch_one(conn, "SELECT COUNT(*) AS n, AVG(cost_usd) AS cost, AVG(elapsed_sec) AS sec, SUM(CASE WHEN grade IN ('A', 'B') THEN 1 ELSE 0 END) AS good FROM "
                                   "(SELECT cost_usd, elapsed_sec, grade FROM daa_skill_runs WHERE skill_id = :s AND stack_id IS NULL AND cost_usd IS NOT NULL ORDER BY run_id DESC FETCH FIRST 10 ROWS ONLY)", {"s": skill_id})
    except Exception as exc:  # noqa: BLE001
        log.info("estimate unavailable: %s", exc)
        return {"runs": 0}
    n = int((r or {}).get("n") or 0)
    if not n:
        return {"runs": 0}
    return {"runs": n, "cost_usd": round(float(r.get("cost") or 0), 3), "elapsed_sec": int(float(r.get("sec") or 0)), "good_rate": round(int(r.get("good") or 0) / n, 2)}


def add_proposal(user_id: int, kind: str, message_id: int, payload: Dict[str, Any], skill_id: Optional[int] = None) -> Optional[int]:
    try:
        with db.app_conn() as conn:
            dups = db.fetch_all(conn, "SELECT proposal_id, payload FROM daa_skill_proposals WHERE user_id = :u AND kind = :k AND message_id = :m AND status = 'pending'", {"u": user_id, "k": kind, "m": message_id})
            for dup in dups:
                if kind == "save":
                    return int(dup["proposal_id"])
                old = _load(dup.get("payload"))
                if (old.get("skill_id"), old.get("step"), old.get("code")) == (payload.get("skill_id"), payload.get("step"), payload.get("code")):
                    return int(dup["proposal_id"])
            return int(db.insert_returning_id(conn, "INSERT INTO daa_skill_proposals (user_id, kind, skill_id, message_id, payload) VALUES (:u, :k, :s, :m, :p)",
                                              {"u": user_id, "k": kind, "s": skill_id, "m": message_id, "p": json.dumps(payload, default=str)[:60000]}, "proposal_id"))
    except Exception as exc:  # noqa: BLE001
        log.info("proposal not saved: %s", exc)
        return None


def expire_proposals(conn: Any, user_id: int, days: int = PROPOSAL_DAYS) -> int:
    """v7.6: a proposal nobody answered for `days` is dismissed (not deleted), when the person's proposals are listed."""
    try:
        return int(db.execute(conn, "UPDATE daa_skill_proposals SET status = 'dismissed' WHERE user_id = :u AND status = 'pending' AND created_at < SYSTIMESTAMP - :d", {"u": user_id, "d": int(days)}) or 0)
    except Exception as exc:  # noqa: BLE001
        log.info("proposal expiry skipped: %s", exc)
        return 0


def proposals(user_id: int, message_id: Optional[int] = None, status: str = "pending") -> List[Dict[str, Any]]:
    try:
        with db.app_conn() as conn:
            if status == "pending" and not message_id:
                expire_proposals(conn, user_id)
            rows = db.fetch_all(conn, "SELECT proposal_id, kind, skill_id, message_id, payload, status, created_at FROM daa_skill_proposals WHERE user_id = :u AND status = :st"
                                      + (" AND message_id = :m" if message_id else "") + " ORDER BY proposal_id DESC FETCH FIRST 50 ROWS ONLY",
                                {"u": user_id, "st": status, **({"m": message_id} if message_id else {})})
    except Exception as exc:  # noqa: BLE001
        log.info("proposals unavailable: %s", exc)
        return []
    return [{"proposal_id": int(r["proposal_id"]), "kind": r["kind"], "skill_id": (int(r["skill_id"]) if r.get("skill_id") else None), "message_id": int(r["message_id"]),
             "payload": _load(r.get("payload")), "status": r["status"], "created_at": str(r["created_at"])[:19]} for r in rows]


def set_proposal(proposal_id: int, user_id: int, status: str) -> bool:
    with db.app_conn() as conn:
        return bool(db.execute(conn, "UPDATE daa_skill_proposals SET status = :s WHERE proposal_id = :p AND user_id = :u AND status = 'pending'", {"s": status, "p": proposal_id, "u": user_id}))


_PERIOD_WORDS = {"january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december",
                 "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec", "last", "this", "previous", "current", "month", "week", "year", "quarter",
                 "today", "yesterday", "ytd", "mtd", "qtd", "q1", "q2", "q3", "q4"}


def period_blind(fingerprint: str) -> str:
    """v7.6: the fingerprint without its period -- 'activations september 2026' and 'activations october 2026' are the
    same recurring question; small numbers (top 10) stay, years and month names go."""
    out = []
    for w in (fingerprint or "").split():
        if w in _PERIOD_WORDS or re.fullmatch(r"(19|20)\d{2}(-\d{2}){0,2}", w) or re.fullmatch(r"\d{4,}", w):
            continue
        out.append(w)
    return " ".join(out)


def recurrence(user_id: int, target: TargetConfig, fingerprint: str) -> int:
    """How often this person asked a question of this shape on this target, period-blind (the month changes, the
    question does not), from their own user messages."""
    from .. import knowledge
    if not fingerprint:
        return 0
    want = period_blind(fingerprint)
    if len(want.split()) < 2:
        return 0
    try:
        with db.app_conn() as conn:
            rows = db.fetch_all(conn, "SELECT DBMS_LOB.SUBSTR(m.content, 1000, 1) AS q FROM daa_messages m WHERE m.user_id = :u AND m.role = 'user' AND m.env_code = :e AND m.db_code = :d "
                                      "ORDER BY m.message_id DESC FETCH FIRST 300 ROWS ONLY", {"u": user_id, "e": target.env, "d": target.db})
    except Exception as exc:  # noqa: BLE001
        log.info("recurrence unavailable: %s", exc)
        return 0
    return sum(1 for r in rows if period_blind(knowledge.question_fingerprint(str(r.get("q") or ""))) == want)


def has_pending_save(user_id: int, fingerprint: str) -> bool:
    """A pending 'save as skill' proposal for the same shape of question already waits (so the banner is not repeated
    on every further ask)."""
    want = period_blind(fingerprint)
    try:
        for p in proposals(user_id):
            if p["kind"] != "save":
                continue
            fp = str((p.get("payload") or {}).get("fingerprint") or "")
            if fp and period_blind(fp) == want:
                return True
    except Exception:  # noqa: BLE001
        return False
    return False


def is_skill_question(message_id: int) -> bool:
    try:
        with db.app_conn() as conn:
            return bool(db.fetch_one(conn, "SELECT run_id FROM daa_skill_runs WHERE message_id = :m", {"m": message_id}))
    except Exception:  # noqa: BLE001
        return False


# --------------------------------------------------------------------------- #
# v7.6: what a shared skill shows other people
# --------------------------------------------------------------------------- #
PRIVATE_KEYS = ("notes",)


def shared_view(definition: Dict[str, Any]) -> Dict[str, Any]:
    """The definition as a team/standard reader sees it: drafting notes ("learned from message 812") and the raw
    question in the description are stripped; recipes, inputs, steps and decisions stay, since that is the skill."""
    d = json.loads(json.dumps(definition))
    for k in PRIVATE_KEYS:
        d[k] = ""
    desc = str(d.get("description") or "")
    if re.match(r"^learned from", desc, re.I):
        d["description"] = ""
    return d


def share_preview(skill_id: int, user_id: int) -> Optional[Dict[str, Any]]:
    """Before sharing: what others will see, and what they will not; plus the things worth a look (decisions that
    read like one person's habit, inputs with no example, recipes that reference a schema the target does not list)."""
    sk = get(skill_id, user_id)
    if not sk:
        return None
    d = sk["definition"]
    view = shared_view(d)
    hidden = []
    if d.get("notes"):
        hidden.append("your drafting notes")
    if (d.get("description") or "") != (view.get("description") or ""):
        hidden.append("the original question in the description")
    hidden.append("your run history and the inputs you used")
    look = []
    for dec in d.get("decisions") or []:
        if re.search(r"\b(always|never|my|me|i prefer|prefer)\b", str(dec.get("v") or ""), re.I):
            look.append(f"decision '{dec.get('k')}' reads like a personal habit: {str(dec.get('v'))[:80]}")
    for p in d.get("params") or []:
        if p.get("default") is None and not p.get("example"):
            look.append(f"input {p['name']} has no default or example; others will have to guess its form")
    from .. import knowledge
    return {"skill_id": skill_id, "name": sk["name"], "scope": sk["scope"], "view": view, "hidden": hidden, "look": look[:8],
            "visible": ["name, description, inputs and their examples", "every step and its SQL recipe", "the decisions and the quality bar", "who made it (you) and the version"]}
