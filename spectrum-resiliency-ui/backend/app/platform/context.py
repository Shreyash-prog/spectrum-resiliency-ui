"""Per-request correlation id (one id across logs, audit rows, query log and Copilot runs)."""
from __future__ import annotations

import uuid
from contextvars import ContextVar
from typing import Optional

_cid: ContextVar[Optional[str]] = ContextVar("so_correlation_id", default=None)


def correlation_id() -> Optional[str]:
    return _cid.get()


def set_correlation_id(v: Optional[str]):
    return _cid.set(v)


def reset(token) -> None:
    _cid.reset(token)


def new_cid() -> str:
    return "c-" + uuid.uuid4().hex[:16]
