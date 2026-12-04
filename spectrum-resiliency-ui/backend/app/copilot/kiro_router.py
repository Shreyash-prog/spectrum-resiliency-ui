"""Kiro connection API: the AI-provider choice (Claude or Kiro), the person's own Kiro API key (write-only, encrypted, never returned),
the model picker and the usage in Kiro's own unit. Mirrors the Claude connect endpoints in router.py."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..platform import secrets, store
from ..resiliency import warehouse as wh
from ..resiliency.router import require_cap
from . import claude_direct, kiro_direct, kiro_models

router = APIRouter(prefix="/copilot", tags=["copilot-kiro"])


class KiroKeyBody(BaseModel):
    token: str = Field(min_length=20, max_length=300)


class ProviderBody(BaseModel):
    provider: str = Field(pattern="^(claude|kiro)$")


class ModelBody(BaseModel):
    model: str = Field(min_length=1, max_length=100)


def _status(email: str) -> Dict[str, Any]:
    return {**kiro_direct.status(email), "reason": kiro_direct.available(email), "models": _models(email)}


def _models(email: str) -> Dict[str, Any]:
    cat = kiro_models.catalogue(email)
    p = kiro_direct.prefs(email)
    return {"items": cat["models"], "source": cat["source"], "selected": p["kiro_model"], "auto": kiro_models.AUTO,
            "note": ("Live list from your Kiro key." if cat["source"] == "kiro-cli" else "Fallback list from config/kiro_models.yaml (not verified against your Kiro account). Press Refresh models once your key is connected.")}


@router.get("/ai-provider")
def ai_provider(user=Depends(require_cap("analysis.run"))):
    """Which AI the Analyst uses for this person, and whether each is connected (never a key)."""
    email = user["email"]
    p = kiro_direct.prefs(email)
    kiro_on = bool(secrets.get(email, kiro_direct.KIND))
    return {"provider": p["provider"], "effective": "kiro" if kiro_direct.wants_kiro(email) else "claude", "claude_connected": bool(secrets.get(email, claude_direct.KIND)),
            "kiro_connected": kiro_on, "kiro_installed": bool(kiro_direct.binary()), "kiro_model": p["kiro_model"]}


@router.put("/ai-provider")
def set_ai_provider(body: ProviderBody, user=Depends(require_cap("analysis.run"))):
    email = user["email"]
    if body.provider == "kiro" and not secrets.get(email, kiro_direct.KIND):
        raise HTTPException(400, detail="Connect your Kiro API key first, then switch to Kiro.")
    kiro_direct.set_prefs(email, provider=body.provider)
    store.audit("copilot", "AI_PROVIDER_SET", actor=email, env=user["env"], detail={"provider": body.provider})
    return ai_provider(user)


@router.get("/kiro/status")
def kiro_status(user=Depends(require_cap("analysis.run"))):
    return _status(user["email"])


@router.put("/kiro/token")
def kiro_set_token(body: KiroKeyBody, user=Depends(require_cap("analysis.run"))):
    """Check the key's shape and that the Kiro CLI starts with it and lists models, then store it encrypted. Write-only."""
    email = user["email"]
    try:
        tok = kiro_direct.validate_shape(body.token)
        if not wh.is_demo():
            kiro_direct.verify(tok, email)
    except kiro_direct.KiroError as exc:
        store.audit("copilot", "KIRO_KEY_REJECTED", actor=email, env=user["env"], outcome="DENIED", detail={"reason": kiro_direct.safe(exc, body.token)[:200]})
        raise HTTPException(400, detail=kiro_direct.safe(exc, body.token))
    secrets.put(email, kiro_direct.KIND, tok, account="Kiro API key", meta={})
    store.audit("copilot", "KIRO_KEY_SET", actor=email, env=user["env"])
    return _status(email)


@router.post("/kiro/test")
def kiro_test(user=Depends(require_cap("analysis.run"))):
    """One tiny prompt on the smallest model; the response shows what it cost in Kiro's unit (or that Kiro did not report it)."""
    email = user["email"]
    tok = secrets.get(email, kiro_direct.KIND)
    if not tok:
        raise HTTPException(400, detail="No Kiro API key connected")
    if wh.is_demo():
        return {"ok": True, "demo": True, "usage": {"unit": "credits", "amount": None}}
    try:
        return kiro_direct.test_prompt(tok, email)
    except kiro_direct.KiroError as exc:
        raise HTTPException(400, detail=kiro_direct.safe(exc, tok))


@router.delete("/kiro/token")
def kiro_remove_token(user=Depends(require_cap("analysis.run"))):
    """Disconnect: the encrypted key is deleted, the choice falls back to Claude, the cached model list is dropped."""
    email = user["email"]
    gone = secrets.delete(email, kiro_direct.KIND)
    kiro_direct.set_prefs(email, provider="claude")
    kiro_models.forget_live(email)
    store.audit("copilot", "KIRO_KEY_REMOVED", actor=email, env=user["env"], detail={"existed": gone})
    return _status(email)


@router.get("/kiro/models")
def kiro_list_models(user=Depends(require_cap("analysis.run"))):
    return _models(user["email"])


@router.post("/kiro/models/refresh")
def kiro_refresh_models(user=Depends(require_cap("analysis.run"))):
    email = user["email"]
    tok = secrets.get(email, kiro_direct.KIND)
    if not tok:
        raise HTTPException(400, detail="No Kiro API key connected")
    if not wh.is_demo():
        try:
            if not kiro_direct.list_models(tok, email):
                raise HTTPException(502, detail="Kiro returned no models in a format Spectrum can read. The configured fallback list is shown.")
        except kiro_direct.KiroError as exc:
            raise HTTPException(400, detail=kiro_direct.safe(exc, tok))
    return _models(email)


@router.put("/kiro/model")
def kiro_set_model(body: ModelBody, user=Depends(require_cap("analysis.run"))):
    """'auto' (default) lets Spectrum pick per request; otherwise the id must be in the list shown to this person."""
    email = user["email"]
    mid = kiro_models.clean_id(body.model)
    ids = {m["id"] for m in kiro_models.catalogue(email)["models"]}
    if not mid or (mid != kiro_models.AUTO and mid not in ids):
        raise HTTPException(400, detail="That model is not in your Kiro model list.")
    kiro_direct.set_prefs(email, model=mid)
    return _models(email)


@router.get("/kiro/routing")
def kiro_routing(user=Depends(require_cap("analysis.run"))):
    """The Auto routing table (read-only here; edit config/kiro_models.yaml)."""
    return {**kiro_models.routing_table(), "editable_in": "config/kiro_models.yaml"}


@router.get("/kiro/usage")
def kiro_usage(user=Depends(require_cap("analysis.run"))):
    """This month's Kiro usage in the unit Kiro reports (credits); runs where Kiro reported nothing are counted separately, not as zero."""
    return kiro_direct.usage_summary(user["email"])
