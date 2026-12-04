"""Kiro model picker and the "Auto" router. OPTIONAL and OFF by default (SO_KIRO_MODEL_PICK=1 turns it on).

* config/kiro_models.yaml is the one place the model catalogue, the tiers and the routing table live (editable, no code change).
* The model list is the configured FALLBACK list. `kiro-cli chat --list-models --format json` is reported by third-party pages only and has NOT been
  verified against this server's Kiro, so it is never called; the UI says the list is not verified. (parse_models / remember_live stay for the day it is verified.)
* Auto is a deterministic rule table: request kind (from intent_router) + composer mode + input size -> a tier -> a model id.
  No extra model call, so choosing costs nothing. A tier that cannot be resolved passes no model flag (Kiro's own default).
* The per-person choice is stored server side (table so_kiro_prefs). The model reaches Kiro only as `--model <id>` on a single run,
  and only when SO_KIRO_MODEL_PICK=1 (see kiro_cli.stream_chat(model=...)). With the switch off, nothing here changes the command line.
"""
from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..platform import store

AUTO = "auto"
_LOCK = threading.Lock()
_CFG: Dict[str, Any] = {}
_CFG_MTIME: float = 0.0

_DEFAULT: Dict[str, Any] = {
    "tiers": {"small": {"label": "Fast and light", "match": ["haiku"], "id": ""}, "standard": {"label": "Balanced", "match": ["sonnet"], "id": ""},
              "strong": {"label": "Strongest", "match": ["opus"], "id": ""}, "long": {"label": "Large context", "match": ["1m"], "id": ""}},
    "models": [{"id": AUTO, "label": "Auto (Kiro chooses)", "tier": AUTO, "credit_multiplier": 1.0, "verified": True}],
    "routing": {"default_tier": "standard", "intent_tier": {"lookup": "small", "followup": "small", "why": "strong", "report": "strong"},
                "long_input_chars": 60000, "mode_shift": {"fast": -1, "deep": 1}, "tier_order": ["small", "standard", "strong"]},
}


def config_path() -> Path:
    d = os.environ.get("COX_EH_CONFIG_DIR")
    if d and (Path(d) / "kiro_models.yaml").exists():
        return Path(d) / "kiro_models.yaml"
    return Path(__file__).resolve().parents[3] / "config" / "kiro_models.yaml"


def _merge(base: Dict[str, Any], over: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def config() -> Dict[str, Any]:
    """The merged config, re-read when the file changes."""
    global _CFG, _CFG_MTIME
    p = config_path()
    try:
        mt = p.stat().st_mtime
    except OSError:
        mt = -1.0
    with _LOCK:
        if _CFG and mt == _CFG_MTIME:
            return _CFG
        loaded: Dict[str, Any] = {}
        if mt >= 0:
            try:
                import yaml
                loaded = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            except Exception:  # noqa: BLE001 - a broken file must not take the app down; the defaults apply
                loaded = {}
        _CFG, _CFG_MTIME = _merge(_DEFAULT, loaded if isinstance(loaded, dict) else {}), mt
        return _CFG


# ---------------------------------------------------------------- the model list
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-]{0,99}$")


def clean_id(raw: Any) -> str:
    s = str(raw or "").strip()
    return s if _ID.match(s) else ""


def parse_models(text: str) -> List[Dict[str, Any]]:
    """Tolerant parse of `--list-models --format json` output (its exact shape is not documented): a JSON list or an object holding a list,
    entries as strings or objects with id / name / model_id / modelId, optional label, credit multiplier and context window."""
    t = (text or "").strip()
    if not t:
        return []
    data: Any = None
    for cand in (t, t[t.find("["):] if "[" in t else "", t[t.find("{"):] if "{" in t else ""):
        if not cand:
            continue
        try:
            data = json.loads(cand)
            break
        except ValueError:
            continue
    if isinstance(data, dict):
        for k in ("models", "available_models", "availableModels", "items", "data"):
            if isinstance(data.get(k), list):
                data = data[k]
                break
    if not isinstance(data, list):
        return []
    out: List[Dict[str, Any]] = []
    seen = set()
    for e in data:
        if isinstance(e, str):
            mid, e = clean_id(e), {}
        elif isinstance(e, dict):
            mid = clean_id(e.get("id") or e.get("model_id") or e.get("modelId") or e.get("name"))
        else:
            continue
        if not mid or mid in seen:
            continue
        seen.add(mid)
        mult = next((e.get(k) for k in ("credit_multiplier", "creditMultiplier", "rate_multiplier", "multiplier") if isinstance(e.get(k), (int, float))), None)
        ctx = next((e.get(k) for k in ("context_window", "contextWindow", "context_length", "max_tokens") if isinstance(e.get(k), (int, float))), None)
        out.append({"id": mid, "label": str(e.get("label") or e.get("display_name") or e.get("displayName") or mid)[:80], "credit_multiplier": mult,
                    "context": int(ctx) if ctx else None, "verified": True})
    return out


def fallback_models() -> List[Dict[str, Any]]:
    out = []
    for m in config().get("models") or []:
        mid = clean_id(m.get("id"))
        if mid:
            out.append({"id": mid, "label": str(m.get("label") or mid)[:80], "credit_multiplier": m.get("credit_multiplier"), "context": m.get("context"),
                        "verified": bool(m.get("verified")), "tier": m.get("tier")})
    if not any(m["id"] == AUTO for m in out):
        out.insert(0, {"id": AUTO, "label": "Auto (Kiro chooses)", "credit_multiplier": 1.0, "context": None, "verified": True, "tier": AUTO})
    return out


_LIVE: Dict[str, Dict[str, Any]] = {}              # owner -> {"at", "models"}
_LIVE_TTL = 3600


def remember_live(owner: str, models: List[Dict[str, Any]]) -> None:
    with _LOCK:
        _LIVE[owner.lower()] = {"at": time.time(), "models": models}


def forget_live(owner: str) -> None:
    with _LOCK:
        _LIVE.pop(owner.lower(), None)


def catalogue(owner: str = "") -> Dict[str, Any]:
    """The models to offer this person, Auto first: the live list when we have one, else the configured fallback."""
    with _LOCK:
        live = _LIVE.get(owner.lower())
    if live and time.time() - live["at"] < _LIVE_TTL and live["models"]:
        models, source = list(live["models"]), "kiro-cli"
        if not any(m["id"] == AUTO for m in models):
            models.insert(0, {"id": AUTO, "label": "Auto (Kiro chooses)", "credit_multiplier": 1.0, "context": None, "verified": True})
    else:
        models, source = fallback_models(), "config"
    return {"models": models, "source": source, "fetched_at": (live or {}).get("at")}


# ---------------------------------------------------------------- routing
def _resolve_tier(tier: str, models: List[Dict[str, Any]]) -> str:
    """A model id for a tier: live ids matched by the tier's substrings, else the configured id (only if it is in the list we are showing), else ''."""
    spec = (config().get("tiers") or {}).get(tier) or {}
    ids = [m["id"] for m in models if m["id"] != AUTO]
    for needle in spec.get("match") or []:
        hits = [i for i in ids if str(needle).lower() in i.lower()]
        if tier != "long":
            hits = [i for i in hits if "1m" not in i.lower()] or hits          # the normal tiers prefer the standard-context model
        if hits:
            return sorted(hits)[-1]                                              # the highest version string
    want = clean_id(spec.get("id"))
    return want if want and want in ids else ""


def route(*, intent: str = "", mode: str = "", prompt_chars: int = 0, selected: str = AUTO, owner: str = "") -> Dict[str, Any]:
    """Pick the model for ONE request. `selected` is the person's choice: a concrete id is honoured as is; Auto runs the table.
    Returns {model, tier, auto, reason}; model '' means "pass no model flag" (Kiro's own Auto)."""
    cat = catalogue(owner)["models"]
    sel = clean_id(selected) or AUTO
    if sel != AUTO:
        if any(m["id"] == sel for m in cat):
            return {"model": sel, "tier": "chosen", "auto": False, "reason": "You chose this model"}
        sel = AUTO                                                               # a model that is no longer offered: fall back to Auto, say so
        note = " (your chosen model is not in Kiro's list any more)"
    else:
        note = ""
    r = config().get("routing") or {}
    order = [t for t in (r.get("tier_order") or ["small", "standard", "strong"])]
    tier = (r.get("intent_tier") or {}).get(intent) or r.get("default_tier") or "standard"
    why = f"{intent or 'general'} question -> {tier}"
    if tier in order:
        shift = int(((r.get("mode_shift") or {}).get(mode or "")) or 0)
        if shift:
            i = max(0, min(len(order) - 1, order.index(tier) + shift))
            if order[i] != tier:
                why += f"; {mode} mode -> {order[i]}"
                tier = order[i]
    if prompt_chars >= int(r.get("long_input_chars") or 0) > 0:
        tier, why = "long", f"long input ({prompt_chars:,} characters) -> long"
    mid = _resolve_tier(tier, cat)
    if not mid and tier == "long":
        tier, mid = "strong", _resolve_tier("strong", cat)
        why += "; no large-context model listed -> strong"
    if not mid:
        return {"model": "", "tier": tier, "auto": True, "reason": f"{why}; no matching model listed, Kiro's own Auto decides{note}"}
    return {"model": mid, "tier": tier, "auto": True, "reason": why + note}


def routing_table() -> Dict[str, Any]:
    """The table as data, for the card and the docs."""
    c = config()
    r = c.get("routing") or {}
    return {"intent_tier": r.get("intent_tier") or {}, "default_tier": r.get("default_tier"), "long_input_chars": r.get("long_input_chars"),
            "mode_shift": r.get("mode_shift") or {}, "tiers": {k: {"label": v.get("label"), "match": v.get("match") or [], "id": v.get("id") or ""} for k, v in (c.get("tiers") or {}).items()}}


# ---------------------------------------------------------------- per-person choice (server side) and the per-run pick
def pick_enabled() -> bool:
    """SO_KIRO_MODEL_PICK=1: the person's model choice (or Auto) is passed to Kiro per run. Off by default: the command line is then exactly what it was."""
    return (os.environ.get("SO_KIRO_MODEL_PICK") or "").strip().lower() in ("1", "true", "yes", "on")


_PREFS_READY = False


def _prefs_table() -> None:
    global _PREFS_READY
    if not _PREFS_READY:
        store.exec_("CREATE TABLE IF NOT EXISTS so_kiro_prefs (owner TEXT PRIMARY KEY, model TEXT NOT NULL DEFAULT 'auto', updated_at REAL)")
        _PREFS_READY = True


def reset_tables_cache() -> None:        # tests switch data directories
    global _PREFS_READY
    _PREFS_READY = False


def selected(email: str) -> str:
    """The person's saved choice: 'auto' (the default) or a model id."""
    if not email:
        return AUTO
    try:
        _prefs_table()
        r = store.one("SELECT model FROM so_kiro_prefs WHERE owner = ?", (email.lower(),))
    except Exception:  # noqa: BLE001 - a store problem must never break a Kiro run
        return AUTO
    return clean_id((r or {}).get("model")) or AUTO


def set_selected(email: str, model: str) -> str:
    """Save the choice. 'auto' or an id from the list shown to this person; anything else is refused with ValueError."""
    mid = clean_id(model)
    if not mid or (mid != AUTO and mid not in {m["id"] for m in catalogue(email)["models"]}):
        raise ValueError("That model is not in the list.")
    _prefs_table()
    store.exec_("INSERT INTO so_kiro_prefs (owner, model, updated_at) VALUES (?,?,?) ON CONFLICT(owner) DO UPDATE SET model=excluded.model, updated_at=excluded.updated_at",
                (email.lower(), mid, time.time()))
    return mid


def view(email: str) -> Dict[str, Any]:
    """What the picker shows: whether the feature is on, the list, the choice, and the honest note about where the list came from."""
    cat = catalogue(email)
    return {"enabled": pick_enabled(), "items": cat["models"], "source": cat["source"], "selected": selected(email), "auto": AUTO,
            "verified": cat["source"] == "kiro-cli",
            "note": ("Model list from your Kiro." if cat["source"] == "kiro-cli" else
                     "Configured list (config/kiro_models.yaml), not verified against your Kiro account. If a run fails with a model error, choose Auto.")}


def pick_for_run(email: str, *, intent: str = "", mode: str = "", prompt_chars: int = 0) -> Dict[str, Any]:
    """The model to pass to Kiro for ONE run. {'model': ''} (pass nothing) when the picker is off or Kiro's own default applies."""
    if not pick_enabled():
        return {"model": "", "tier": "", "auto": False, "reason": ""}
    return route(intent=intent, mode=mode, prompt_chars=prompt_chars, selected=selected(email), owner=email)
