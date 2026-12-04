"""Per-user secrets (for example a personal Jira token), encrypted at rest with Fernet (AES-128-CBC + HMAC).

* The key comes from SO_SECRET_KEY (a Fernet key) or, if unset, from $SO_DATA_DIR/secret.key, created once with
  0600 permissions so tokens survive restarts. Rotate by setting SO_SECRET_KEY; old tokens then need reconnecting.
* Secrets are only ever decrypted inside the server, for the owning user's own requests. API responses carry a
  status (connected, account, last characters) and never the secret. Nothing here logs a secret.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

from cryptography.fernet import Fernet, InvalidToken

from . import store

_FERNET: Optional[Fernet] = None


def _key() -> bytes:
    env = os.environ.get("SO_SECRET_KEY", "").strip()
    if env:
        return env.encode()
    path = Path(os.environ.get("SO_DATA_DIR") or store.data_dir()) / "secret.key"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(Fernet.generate_key())
    return path.read_bytes().strip()


def _fernet() -> Fernet:
    global _FERNET
    if _FERNET is None:
        _FERNET = Fernet(_key())
    return _FERNET


def reset_cache() -> None:   # tests switch data directories
    global _FERNET
    _FERNET = None


def put(owner: str, kind: str, secret: str, *, account: str = "", meta: Optional[Dict[str, Any]] = None) -> None:
    enc = _fernet().encrypt(secret.encode())
    hint = f"…{secret[-4:]}" if len(secret) >= 12 else "…"
    store.exec_("INSERT INTO so_user_secrets (owner, kind, secret_enc, hint, account, meta, created_at, verified_at) VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(owner, kind) DO UPDATE SET secret_enc=excluded.secret_enc, hint=excluded.hint, account=excluded.account, "
                "meta=excluded.meta, created_at=excluded.created_at, verified_at=excluded.verified_at",
                (owner.lower(), kind, enc, hint, account, store.jdump(meta or {}), time.time(), time.time()))


def get(owner: str, kind: str) -> Optional[str]:
    """Server-internal: the decrypted secret for the owner's own request, or None."""
    r = store.one("SELECT secret_enc FROM so_user_secrets WHERE owner = ? AND kind = ?", (owner.lower(), kind))
    if not r:
        return None
    try:
        return _fernet().decrypt(bytes(r["secret_enc"])).decode()
    except InvalidToken:
        return None          # key rotated: treated as not connected


def status(owner: str, kind: str) -> Dict[str, Any]:
    r = store.one("SELECT hint, account, meta, created_at, verified_at FROM so_user_secrets WHERE owner = ? AND kind = ?", (owner.lower(), kind))
    if not r:
        return {"connected": False}
    return {"connected": get(owner, kind) is not None, "hint": r["hint"], "account": r["account"], "meta": store.jload(r["meta"]) or {},
            "connected_at": r["created_at"], "verified_at": r["verified_at"]}


def delete(owner: str, kind: str) -> bool:
    return bool(store.exec_("DELETE FROM so_user_secrets WHERE owner = ? AND kind = ?", (owner.lower(), kind)))
