"""
Usage analytics + unified audit trail (ADMIN only). usage-analytics-v1

    GET /usage/overview?days=30&tz=-300     KPIs, heatmap, daily trend, features, envs, insights
    GET /usage/active?tz=                   who is active now (5 min) / today
    GET /usage/users?days=30&tz=            people table
    GET /usage/users/{email}?days=30&tz=    one person: sessions, daily minutes, timeline, audit
    GET /usage/audit?...                    filterable, server-paginated audit trail
    GET /usage/audit.csv?...                same filters, CSV download

``tz`` is the viewer's offset from UTC in minutes (east positive, i.e.
``-new Date().getTimezoneOffset()``) so days and hours are the viewer's own.
List filters accept repeated params or comma-separated values.
"""

from __future__ import annotations

from datetime import datetime
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from ..auth import require_role
from ..services import usage_analytics as ua

router = APIRouter(prefix="/usage", tags=["usage"])
admin = require_role("ADMIN")

Days = Query(default=30, ge=1, le=90)
Tz = Query(default=0, ge=-14 * 60, le=14 * 60)


@router.get("/overview")
def overview(days: int = Days, tz: int = Tz, user=Depends(admin)):
    return ua.overview(days=days, tz=tz)


@router.get("/active")
def active(tz: int = Tz, user=Depends(admin)):
    return ua.active(tz=tz)


@router.get("/users")
def users(days: int = Days, tz: int = Tz, user=Depends(admin)):
    return ua.people(days=days, tz=tz)


@router.get("/day")
def day(date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"), tz: int = Tz, user=Depends(admin)):
    """Everyone's use of the Studio on one local day."""
    return ua.day_users(date, tz=tz)


@router.get("/users/{email}/day")
def one_user_day(email: str, date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"), tz: int = Tz, user=Depends(admin)):
    """One person's day as a readable timeline."""
    out = ua.person_day(email, date, tz=tz)
    if out is None:
        raise HTTPException(404, detail=f"No user or activity for {email}")
    return out


@router.get("/users/{email}")
def one_user(email: str, days: int = Days, tz: int = Tz, user=Depends(admin)):
    out = ua.person(email, days=days, tz=tz)
    if out is None:
        raise HTTPException(404, detail=f"No user or activity for {email}")
    return out


def _filters(user: Optional[List[str]], action: Optional[List[str]], category: Optional[List[str]],
             env: Optional[List[str]], q: Optional[str], outcome: Optional[str],
             start: Optional[str], end: Optional[str], tz: int):
    return dict(users=user, actions=action, categories=category, envs=env, q=q,
                outcome=outcome, start=start, end=end, tz=tz)


@router.get("/audit")
def audit(user: Optional[List[str]] = Query(default=None),
          action: Optional[List[str]] = Query(default=None),
          category: Optional[List[str]] = Query(default=None),
          env: Optional[List[str]] = Query(default=None),
          q: Optional[str] = Query(default=None, max_length=200),
          outcome: Optional[Literal["success", "failure"]] = None,
          start: Optional[str] = Query(default=None, max_length=40),
          end: Optional[str] = Query(default=None, max_length=40),
          tz: int = Tz,
          page: int = Query(default=1, ge=1),
          page_size: int = Query(default=10, ge=1, le=200),
          me=Depends(admin)):
    return ua.audit_page(page=page, page_size=page_size,
                         **_filters(user, action, category, env, q, outcome, start, end, tz))


@router.get("/audit.csv")
def audit_csv(user: Optional[List[str]] = Query(default=None),
              action: Optional[List[str]] = Query(default=None),
              category: Optional[List[str]] = Query(default=None),
              env: Optional[List[str]] = Query(default=None),
              q: Optional[str] = Query(default=None, max_length=200),
              outcome: Optional[Literal["success", "failure"]] = None,
              start: Optional[str] = Query(default=None, max_length=40),
              end: Optional[str] = Query(default=None, max_length=40),
              tz: int = Tz,
              me=Depends(admin)):
    body = ua.audit_csv(**_filters(user, action, category, env, q, outcome, start, end, tz))
    name = f"audit-trail-{datetime.now().strftime('%Y%m%d-%H%M')}.csv"
    return Response(content=body, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
