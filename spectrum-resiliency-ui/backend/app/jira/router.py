"""Per-user Jira connection for the Insight Agent. The token is write-only from the browser's point of view:
it can be set, tested and removed, never read back."""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..platform import secrets, store
from ..resiliency import warehouse as wh
from ..resiliency.router import require_cap
from . import service
from .client import JiraError, allowed_hosts, check_site, config, guess_auth

router = APIRouter(prefix="/jira", tags=["jira"])


class TokenBody(BaseModel):
    token: str = Field(min_length=8, max_length=512)
    email: Optional[str] = Field(default=None, max_length=254)      # Atlassian Cloud only
    site: Optional[str] = Field(default=None, max_length=300)       # the person's own Jira address (https)
    auth: Optional[Literal["cloud", "server"]] = None              # guessed from the address when not given


def _status(email: str):
    cfg = config()
    s = secrets.status(email, service.KIND)
    s.pop("meta", None)
    mine = service.site_for(email)
    return {**s, "demo": wh.is_demo(), "configured": True,          # anyone can connect their own Jira; no administrator step
            "site": "synthetic demo Jira" if wh.is_demo() else (mine["site"] or None), "default_site": cfg["url"] or None,
            "auth": "demo" if wh.is_demo() else (mine["auth"] if mine["site"] else None), "allowed_hosts": allowed_hosts(), "read_only": True}


@router.get("/status")
def status(user=Depends(require_cap("analysis.run"))):
    return _status(user["email"])


@router.put("/token")
def set_token(body: TokenBody, user=Depends(require_cap("analysis.run"))):
    tok = body.token.strip()
    try:
        site = "" if wh.is_demo() else check_site(body.site or config()["url"] or service.site_for(user["email"])["site"] or "")
        auth = body.auth or (guess_auth(site) if site else "cloud")
        me = service.verify(tok, (body.email or "").strip(), site, auth)
    except JiraError as exc:
        store.audit("jira", "TOKEN_REJECTED", actor=user["email"], env=user["env"], outcome="DENIED", detail={"reason": str(exc)[:200]})
        raise HTTPException(400, detail=str(exc))
    secrets.put(user["email"], service.KIND, tok, account=me.get("name", ""), meta={"email": (body.email or "").strip(), "site": site, "auth": auth})
    store.audit("jira", "TOKEN_SET", actor=user["email"], env=user["env"], detail={"account": me.get("name", ""), "site": site, "auth": auth})
    return _status(user["email"])


@router.post("/test")
def test(user=Depends(require_cap("analysis.run"))):
    try:
        me = service.client_for(user["email"]).myself()
    except JiraError as exc:
        raise HTTPException(400, detail=str(exc))
    return {"ok": True, "account": me.get("name", "")}


@router.delete("/token")
def remove(user=Depends(require_cap("analysis.run"))):
    gone = secrets.delete(user["email"], service.KIND)
    store.audit("jira", "TOKEN_REMOVED", actor=user["email"], env=user["env"], detail={"existed": gone})
    return _status(user["email"])
