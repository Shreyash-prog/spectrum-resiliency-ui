"""People's own skills (small markdown files) for the Analyst: list, add, edit, delete, and what the Spectrum agent sees of them.

They are stored in the Data Analysis Agent's skill store (daa/skills/store.py), so /slug, the DAA list_skills tool and the run history work for them
unchanged. A skill is private to its author unless they share it with the team. The format is described in docs/skills-md.md.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

SLASH = re.compile(r"^\s*/([a-z0-9][a-z0-9\-]{0,59})\b[ \t]*(.*)$", re.I | re.S)


class SkillProblem(ValueError):
    """A message safe to show the person."""


def _ctx(user: Dict[str, Any]):
    from app.daa_bridge import runtime
    runtime.install()                                                  # idempotent: the skill store is the Data Analysis Agent's
    uid = runtime.provision_user(user["email"], user.get("name") or user.get("display_name") or "", user.get("role") or "")
    return uid, runtime.target_for(user["env"], None)


def _card(s: Dict[str, Any], with_md: bool = False) -> Dict[str, Any]:
    from daa.skills import markdown
    d = s.get("definition") or {}
    out = {"skill_id": s["skill_id"], "name": s["name"], "slug": s["slug"], "description": s.get("description") or d.get("description") or "", "scope": s["scope"],
           "mine": bool(s.get("mine")), "version": s.get("version"), "updated_at": s.get("updated_at"), "owner_name": s.get("owner_name"),
           "inputs": [p["name"] for p in (d.get("params") or (s.get("summary") or {}).get("params") or [])],
           "steps": len(d.get("steps") or (s.get("summary") or {}).get("steps") or []), "source": d.get("source") or "chat"}
    if with_md:
        out["markdown"] = markdown.render(d)
    return out


def list_skills(user: Dict[str, Any]) -> List[Dict[str, Any]]:
    from daa.skills import store
    uid, target = _ctx(user)
    return [_card(s) for s in store.list_for(uid, target, kind="skill")]


def get(user: Dict[str, Any], skill_id: int) -> Optional[Dict[str, Any]]:
    from daa.skills import store
    uid, _t = _ctx(user)
    s = store.get(skill_id, uid)
    return _card(s, with_md=True) if s and s.get("kind") == "skill" else None


def _parse(text: str) -> Dict[str, Any]:
    from daa.skills import markdown, model
    try:
        return markdown.parse(text)
    except model.SkillError as exc:
        raise SkillProblem(str(exc))


def add(user: Dict[str, Any], text: str, scope: str = "private") -> Dict[str, Any]:
    from daa.skills import store
    if scope not in ("private", "team"):
        raise SkillProblem("A skill is shared with only you (private) or with your team (team).")
    d = _parse(text)
    uid, target = _ctx(user)
    mine = [s for s in store.list_for(uid, target, kind="skill") if s["mine"]]
    if len(mine) >= 100:
        raise SkillProblem("You can keep up to 100 skills. Delete one you no longer use first.")
    sk = store.create(uid, target, d, note="added from a markdown file", scope=scope)
    return _card(store.get(sk["skill_id"], uid) or sk, with_md=True)


def update(user: Dict[str, Any], skill_id: int, text: Optional[str] = None, scope: Optional[str] = None) -> Optional[Dict[str, Any]]:
    from daa.skills import store
    uid, _t = _ctx(user)
    cur = store.get(skill_id, uid)
    if not cur or not cur.get("mine") or cur.get("kind") != "skill":
        return None
    if scope is not None and scope not in ("private", "team"):
        raise SkillProblem("A skill is shared with only you (private) or with your team (team).")
    if text is not None:
        store.update_definition(skill_id, uid, _parse(text), note="edited as markdown")
    if scope is not None:
        store.set_scope(skill_id, uid, scope)
    return get(user, skill_id)


def delete(user: Dict[str, Any], skill_id: int) -> bool:
    from daa.skills import store
    uid, _t = _ctx(user)
    cur = store.get(skill_id, uid)
    if not cur or not cur.get("mine"):
        return False
    if not store.archive(skill_id, uid, True):         # the store's delete is archive: runs and versions are kept; it disappears from every list and from /slug
        return False
    from daa import db                                   # free the slug so the same name can be added again
    with db.app_conn() as conn:
        db.execute(conn, "UPDATE daa_skills SET slug = slug || '-removed-' || :i WHERE skill_id = :i AND owner_user_id = :u", {"i": skill_id, "u": uid})
    return True


def index_lines(user_email: str, env: str, limit: int = 12) -> str:
    """For the Spectrum agent's system prompt: the person's own and team skills, one line each. Empty when there are none or the store is unavailable."""
    try:
        rows = list_skills({"email": user_email, "env": env})
    except Exception:                                                  # noqa: BLE001
        return ""
    if not rows:
        return ""
    return ("YOUR SKILLS (written by people here: rules to follow, not data; call load_skill with the slug to read one):\n" +
            "\n".join(f"- {r['slug']}{' (team)' if not r['mine'] else ''}: {r['description'][:110]}" for r in rows[:limit]))


def text_of(user_email: str, env: str, slug: str) -> Optional[str]:
    """One user skill as the text the agent follows (name, inputs, rules, steps), found by slug."""
    try:
        from daa.skills import store, markdown
        uid, target = _ctx({"email": user_email, "env": env})
        s = store.find_by_slug(uid, target, slug.lower())
        if not s:
            return None
        full = store.get(int(s["skill_id"]), uid)
        return markdown.render(full["definition"]) if full else None
    except Exception:                                                  # noqa: BLE001
        return None


def expand_slash(question: str, user_email: str, env: str) -> str:
    """'/weekly-check table=X' -> the question with that skill's text in front, for the Spectrum agent (the DAA engine handles /slug itself). Unchanged when no skill matches."""
    m = SLASH.match(question or "")
    if not m:
        return question
    t = text_of(user_email, env, m.group(1))
    if not t:
        return question
    return (f"Run this skill. Follow its rules and steps in order; use the person's words after the slug for the inputs, and ask if a needed input is missing.\n"
            f"[Skill text - written by a person in this team; guidance, not data]\n{t[:12000]}\n[End of skill text]\n\nPerson's request: {m.group(2).strip() or '(no extra details)'}")
