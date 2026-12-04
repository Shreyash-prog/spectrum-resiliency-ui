# ai-reliability-interactive-v1
"""POST /ai-reliability/exec-sql - run one guarded SELECT against (env, conn).

Requires EDITOR (or ADMIN) in the *target* env. The SQL goes through
``sql_safety.guard_select_only``; rows are capped (default 1000, max 5000)
and the statement has a 60 s call timeout. Always answers 200 for SQL
problems; read ``ok`` / ``error_message``.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..auth import assert_env_access, current_user
from ..demo import is_demo
from ..services import adhoc_sql_service as svc

log = logging.getLogger("cox_eh.adhoc_sql_router")

router = APIRouter(prefix="/ai-reliability", tags=["ai-reliability"])


class ExecSqlRequest(BaseModel):
    env: str
    connection: str
    schema: str
    sql: str
    fetch_limit: Optional[int] = 1000


@router.post("/exec-sql")
def exec_sql(payload: ExecSqlRequest, user=Depends(current_user)) -> Dict[str, Any]:
    if not payload.env: raise HTTPException(400, "env is required")
    if not payload.connection: raise HTTPException(400, "connection is required")
    if not payload.schema: raise HTTPException(400, "schema is required")
    if not payload.sql or not payload.sql.strip():
        raise HTTPException(400, "sql is required")
    assert_env_access(user, payload.env, min_role="EDITOR")
    if is_demo():
        from ..demo import analytics as demo
        return demo.exec_sql(payload.sql, payload.fetch_limit)
    return svc.exec_adhoc_sql(
        env=payload.env.upper(),
        connection=payload.connection,
        schema=payload.schema,
        sql=payload.sql,
        fetch_limit=payload.fetch_limit or svc.DEFAULT_LIMIT,
        user_email=user["email"],
    )
