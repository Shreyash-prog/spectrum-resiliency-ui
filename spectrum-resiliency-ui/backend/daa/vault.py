"""
Per-user Claude token vault.

A user's Claude Code OAuth token (from `claude setup-token`, valid one year) is:
  * encrypted with Fernet (AES-128-CBC + HMAC) using the key in the secrets cfg,
  * stored only in DAA_USERS.CLAUDE_TOKEN_ENC,
  * decrypted only inside the process that spawns `claude` for that user, and
    handed to it through the CLAUDE_CODE_OAUTH_TOKEN environment variable
    (never on the command line, so it is not visible in `ps`),
  * never returned by any API route, never logged, never shown in the UI.

What the UI can see: whether a token exists, when it was added, when it last worked.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

from . import db
from .config import get_config

log = logging.getLogger("daa.vault")

TOKEN_LIFETIME_DAYS = 365
# setup-token prints a token like sk-ant-oat01-... ; accept that shape and be lenient on length.
_TOKEN_SHAPE = re.compile(r"^sk-ant-[A-Za-z0-9_\-]{20,}$")


class VaultError(ValueError):
    """Safe-to-show message."""


@dataclass
class TokenStatus:
    has_token: bool
    added_at: Optional[datetime]
    last_ok_at: Optional[datetime]
    expires_at: Optional[datetime]
    days_left: Optional[int]
    needs_renewal: bool


def _fernet() -> Fernet:
    return Fernet(get_config().token_key)


def validate_shape(token: str) -> str:
    token = (token or "").strip()
    if not _TOKEN_SHAPE.match(token):
        raise VaultError("That does not look like a Claude Code token. Run `claude setup-token` on your "
                         "laptop and paste the whole value starting with sk-ant-.")
    return token


def store_token(user_id: int, token: str) -> None:
    token = validate_shape(token)
    enc = _fernet().encrypt(token.encode("utf-8")).decode("ascii")
    with db.app_conn() as conn:
        db.execute(conn, "UPDATE daa_users SET claude_token_enc = :t, token_added_at = SYSTIMESTAMP, "
                         "token_last_ok_at = NULL WHERE user_id = :u", {"t": enc, "u": user_id})
    log.info("Stored Claude token for user %s", user_id)


def delete_token(user_id: int) -> None:
    with db.app_conn() as conn:
        db.execute(conn, "UPDATE daa_users SET claude_token_enc = NULL, token_added_at = NULL, "
                         "token_last_ok_at = NULL WHERE user_id = :u", {"u": user_id})


def mark_token_ok(user_id: int) -> None:
    with db.app_conn() as conn:
        db.execute(conn, "UPDATE daa_users SET token_last_ok_at = SYSTIMESTAMP WHERE user_id = :u", {"u": user_id})


def load_token(user_id: int) -> Optional[str]:
    """Decrypt the user's token. Only the runner calls this."""
    with db.app_conn() as conn:
        row = db.fetch_one(conn, "SELECT claude_token_enc FROM daa_users WHERE user_id = :u", {"u": user_id})
    if not row or not row["claude_token_enc"]:
        return None
    try:
        return _fernet().decrypt(str(row["claude_token_enc"]).encode("ascii")).decode("utf-8")
    except InvalidToken:
        log.error("Token for user %s cannot be decrypted (key changed?)", user_id)
        return None


def status(user_id: int) -> TokenStatus:
    with db.app_conn() as conn:
        row = db.fetch_one(conn, "SELECT claude_token_enc, token_added_at, token_last_ok_at FROM daa_users "
                                 "WHERE user_id = :u", {"u": user_id})
    if not row or not row["claude_token_enc"]:
        return TokenStatus(False, None, None, None, None, False)
    added = row["token_added_at"]
    expires = added + timedelta(days=TOKEN_LIFETIME_DAYS) if added else None
    days_left = (expires - datetime.now()).days if expires else None
    warn_days = get_config().settings.token_renewal_warning_days
    return TokenStatus(True, added, row["token_last_ok_at"], expires, days_left,
                       days_left is not None and days_left <= warn_days)
