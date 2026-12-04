"""
Runs the Data Analysis Agent's engine inside Spectrum.

install() points the DAA package at Spectrum instead of its own Oracle app schema and cfg file:
  * its application tables -> data/daa/app.db (store.py): no Oracle DDL, no DBA step
  * its database TARGETS    -> Spectrum's connections (config/databases.yaml, passwords from the environment variables the
                               file names), each opened READ ONLY through the same pools the rest of the app uses
  * its per-user Claude token vault -> the token the person connected in Insight Agent (encrypted in Spectrum's secrets store)
  * its SQL guard           -> plus Spectrum's SELECT-only and protected-table checks
  * the MCP server it starts for Claude -> app.daa_bridge.mcp_entry, which applies the same settings in that process and adds
                               Spectrum's pipeline-status and Jira tools to the DAA's own tools
  * the MCP config handed to `claude`   -> a private 0600 file, never command-line text (a command line is visible to every
                               user on the server)
Nothing in the DAA package is edited; everything here is applied at run time.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterator, Optional

log = logging.getLogger("so.daa")
_LOCK = threading.Lock()
_DONE = {"installed": False}
BACKEND = Path(__file__).resolve().parents[2]


def enabled() -> bool:
    """The DAA engine on Spectrum's own store is the default in live mode; SO_DAA_BRIDGE=0 turns it off."""
    from ..resiliency import warehouse as wh
    return not wh.is_demo() and (os.environ.get("SO_DAA_BRIDGE") or "1").strip().lower() not in ("0", "off", "no", "false")


# ------------------------------------------------------------------ config

def default_connection(env: str) -> str:
    from ..database import list_connections
    conns = list_connections(env, resolve=False)
    return next((c["name"] for c in conns if c.get("is_metadata")), conns[0]["name"] if conns else "")


def build_config():
    """A daa.config.Config whose targets are Spectrum's connections (no credentials in it: connections are opened by name)."""
    from cryptography.fernet import Fernet
    from daa.config import Config, OracleTarget, Settings, TargetConfig
    from ..database import settings as db_settings
    from ..platform import secrets
    from ..resiliency import guarded_sql
    from .. import schema_scope
    from ..copilot import budget, modes
    data = Path(os.environ.get("SO_DATA_DIR") or ".") / "daa"
    (data / "users").mkdir(parents=True, exist_ok=True, mode=0o700)
    (data / "uploads").mkdir(parents=True, exist_ok=True, mode=0o700)
    lim = budget.limits()
    st = Settings(
        claude_bin=os.environ.get("SO_CLAUDE_BIN") or "claude", model=os.environ.get("SO_DAA_MODEL") or lim["model"], effort=lim["effort"] or "high",
        max_turns=int(os.environ.get("SO_DAA_MAX_TURNS") or 200), max_turns_cap=int(os.environ.get("SO_DAA_MAX_TURNS_CAP") or 320),
        clarify_wait_sec=int(os.environ.get("SO_DAA_CLARIFY_WAIT_SEC") or 0),       # the chat has no live answer channel into a running turn: post the questions, end the turn, the answers come as the next message
        question_timeout_sec=int(os.environ.get("SO_DAA_QUESTION_SEC") or 3600), memory_default=modes.default_memory(),
        thinking_default=modes.default_thinking(), cookie_secure=False, users_dir=str(data / "users"), uploads_dir=str(data / "uploads"),
        extract_max_rows=int(os.environ.get("SO_EXTRACT_MAX_ROWS") or 100_000), daily_question_limit=int(os.environ.get("SO_DAA_DAILY_LIMIT") or 500),
        use_chromium=(os.environ.get("SO_DAA_CHROMIUM") or "1") != "0", chromium_path=os.environ.get("SO_DAA_CHROMIUM_PATH") or "",
        upload_max_mb=int(os.environ.get("SO_UPLOAD_MAX_MB") or 25), max_docs_per_message=int(os.environ.get("SO_UPLOAD_MAX_FILES") or 10),
        log_dir=str(data / "logs"))
    targets: Dict[str, Any] = {}
    n = 0
    for env in list(db_settings.databases):
        for c in guarded_sql.connections_for(env, resolve=False):
            n += 1
            pol = guarded_sql.policy(env, c)
            allowed = list(pol["allowed_schemas"])
            code = f"{env.upper()}/{c['name'].upper()}"
            resolver = None
            if c.get("all_schemas"):                       # a service account ('*'): its schemas are read from the dictionary when needed (cached, fails closed)
                resolver = (lambda e=env, nm=c["name"]: (schema_scope.resolve(e, nm), schema_scope.default_schema(e, nm)))
            targets[code] = TargetConfig(env=env.upper(), db=c["name"].upper(), display_name=f"{c.get('label') or c['name']} ({env.upper()})", oracle=OracleTarget("", "", ""),
                                         allowed_schemas=allowed, default_schema=pol["default_schema"], row_cap=pol["row_cap"], timeout_sec=pol["timeout_sec"], sort_order=n,
                                         schema_resolver=resolver, catalog_limit=schema_scope.catalog_limit() if resolver else 0)
    key = base64.urlsafe_b64encode(hashlib.sha256(secrets._key()).digest())            # only used by the DAA's own vault, which is replaced below
    return Config(home=BACKEND, cfg_file=data / "none.cfg", app_db=OracleTarget("", "", ""), token_key=key, targets=targets, settings=st)


# ------------------------------------------------------------------ pieces

@contextmanager
def _target_conn(target) -> Iterator[Any]:
    """A READ ONLY connection to one Spectrum connection (the DAA's `target`): same pools, same read-only transaction."""
    from ..database import get_connection
    from .. import storage_policy
    with get_connection(target.env, target.db) as raw:
        conn = storage_policy.guard_connection(raw, target.env)      # QA and PROD: any statement that is not a read is refused here too
        cur = conn.cursor()
        try:
            cur.execute("SET TRANSACTION READ ONLY")
        finally:
            cur.close()
        try:
            yield conn
        finally:
            try:
                raw.rollback()
            except Exception:  # noqa: BLE001
                pass


def _email_of(uid: int) -> Optional[str]:
    from . import store
    with store.app_conn() as c:
        row = store.fetch_one(c, "SELECT email FROM daa_users WHERE user_id = :u", {"u": uid})
    return row["email"] if row else None


def _vault_patch() -> None:
    from daa import vault
    from ..platform import secrets

    def load_token(user_id: int) -> Optional[str]:
        from . import kiro_driver
        if kiro_driver.active():                              # this run is driven by the person's own Kiro sign-in: no Claude token is needed or read
            return "kiro"
        email = _email_of(user_id)
        return secrets.get(email, "claude") if email else None

    def status(user_id: int):
        email = _email_of(user_id)
        st = secrets.status(email, "claude") if email else {}
        if not st.get("connected"):
            return vault.TokenStatus(False, None, None, None, None, False)
        added = datetime.fromtimestamp(st["connected_at"]) if st.get("connected_at") else None
        ok = datetime.fromtimestamp(st["verified_at"]) if st.get("verified_at") else None
        expires = added + timedelta(days=vault.TOKEN_LIFETIME_DAYS) if added else None
        left = (expires - datetime.now()).days if expires else None
        return vault.TokenStatus(True, added, ok, expires, left, left is not None and left <= 30)

    vault.load_token = load_token
    vault.status = status
    vault.mark_token_ok = lambda user_id: None


def _guard_patch() -> None:
    """The DAA's SQL guard, plus Spectrum's own checks: SELECT-only and the protected-table list."""
    from daa import sql_guard, tools
    from ..services import sql_safety
    orig = sql_guard.validate

    def validate(sql, allowed_schemas, default_schema, row_cap):
        res = orig(sql, allowed_schemas, default_schema, row_cap)
        try:
            ok = set(sql_guard.approved_links())
            ok |= {x.split(".")[0] for x in ok if "." in x}        # Oracle's short form of an approved name.WORLD link (PEDW_READ_ONLY for PEDW_READ_ONLY.WORLD) is the same link
            sql_safety.guard_select_only(res.original_sql, sorted(ok))
        except Exception as exc:  # noqa: BLE001 - SqlSafetyError / HTTPException variants
            raise sql_guard.GuardError(str(getattr(exc, "detail", None) or exc))
        for t in res.tables:
            sch, _, tab = t.partition("@")[0].partition(".")
            if sql_safety.is_sensitive_table(sch, tab):
                raise sql_guard.GuardError(f"{t} is a protected table and cannot be queried here")
        return res
    sql_guard.validate = validate
    tools.validate = validate


def _runner_patch() -> None:
    from daa import claude_runner
    claude_runner.mcp_config_json = mcp_config_path


def sql_guard_links():
    from daa import sql_guard
    return sql_guard.approved_links()


def mcp_server_env(target, user_id: int, conversation_id, budget=None, no_questions: bool = False, question: str = "") -> Dict[str, str]:
    """The environment of the tool server for one run: the run's plan, the ONE target it is bound to, the person, and the password variable of that
    target only. Every engine that starts the server gets it from the one place below (Claude through the config file mcp_config_path writes, Kiro
    through kiro_driver), so both have the same binding and nothing more."""
    return mcp_config_path(target, user_id, conversation_id, budget, no_questions, question, _env_only=True)


def mcp_config_path(target, user_id: int, conversation_id, budget=None, no_questions: bool = False, question: str = "", _env_only: bool = False):
    """What `claude --mcp-config` receives: the PATH of a private file holding the server definition. The DAA put the definition
    on the command line; here it also carries the one database password variable the target needs, so it must not be in argv.
    (_env_only=True returns the server's environment instead of writing the file: see mcp_server_env.)"""
    from daa.config import get_config
    cfg = get_config()
    env = {
        "DAA_BUDGET": json.dumps(budget or {}), "DAA_NO_QUESTIONS": "1" if (no_questions or os.environ.get("SO_DAA_QUESTIONS") == "0") else "0", "DAA_QUESTION": (question or "")[:400],
        "DAA_TARGET_ENV": target.env, "DAA_TARGET_DB": target.db, "DAA_USER_ID": str(user_id), "DAA_CONVERSATION_ID": str(conversation_id or ""),
        "DAA_HOME": str(cfg.home), "PYTHONPATH": str(BACKEND), "SO_DATA_DIR": os.environ.get("SO_DATA_DIR", ""), "SO_DAA_BRIDGE": "1",
        "COX_EH_CONFIG_DIR": os.environ.get("COX_EH_CONFIG_DIR", ""), "PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", ""),
        "SO_SECRET_KEY": "", "SO_APPROVED_DBLINKS": ",".join(sorted(sql_guard_links())), "SO_MCP_ACTOR": _email_of(user_id) or "", "SO_MCP_ENV": target.env, "SO_MCP_CONNECTION": target.db,
    }
    for k in ("SO_DEMO", "COX_EH_DEMO", "SO_CLAUDE_BIN", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SO_JIRA_HOSTS", "SO_JIRA_URL", "SO_JIRA_AUTH", "SO_EH_SCHEMA", "SO_REAL_MODE", "SO_EVIDENCE_SCHEMA",
              "SO_EXTRACT_MAX_ROWS", "TNS_ADMIN", "LD_LIBRARY_PATH", "ORACLE_HOME"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    # the secrets key for the Jira tools (they decrypt the person's Jira token): the key file lives under SO_DATA_DIR already
    if os.environ.get("SO_SECRET_KEY"):
        env["SO_SECRET_KEY"] = os.environ["SO_SECRET_KEY"]
    else:
        env.pop("SO_SECRET_KEY", None)
    # the password variable of THIS target connection only (named in config/databases.yaml, never the others)
    try:
        from ..database import _connections_of
        pw_env = (_connections_of(target.env).get(target.db) or {}).get("password_env")
        if pw_env and os.environ.get(pw_env):
            env[pw_env] = os.environ[pw_env]
    except Exception:  # noqa: BLE001
        pass
    if _env_only:
        return env
    from ..copilot import mcp_server
    path = mcp_server.write_config({"mcpServers": {"oracle": {"type": "stdio", "command": sys.executable, "args": ["-m", "app.daa_bridge.mcp_entry"], "cwd": str(BACKEND), "env": env}}},
                                   _email_of(user_id) or "daa")
    _CONFIG_FILES.setdefault((user_id, conversation_id), []).append(path)
    return path


_CONFIG_FILES: Dict[Any, list] = {}


def cleanup_configs(user_id: int, conversation_id) -> None:
    for p in _CONFIG_FILES.pop((user_id, conversation_id), []):
        try:
            os.remove(p)
        except OSError:
            pass


def install(force: bool = False) -> None:
    """Idempotent. Called in the backend (first use) and in the MCP child process (mcp_entry)."""
    with _LOCK:
        if _DONE["installed"] and not force:
            return
        from daa import config as daa_config, db as daa_db
        from . import store
        store.install(daa_db)
        daa_db.target_conn = _target_conn
        daa_config.set_config(build_config())
        _vault_patch()
        _guard_patch()
        _runner_patch()
        from . import routing
        routing.install()
        from . import uploads
        uploads.install()
        from . import kiro_driver
        kiro_driver.install()                                 # last: when a run is driven by Kiro it takes the place of the Claude command line entirely
        _DONE["installed"] = True
        log.info("DAA engine bridged to Spectrum (store %s, %d targets)", store.db_path(), len(daa_config.get_config().targets))


# ------------------------------------------------------------------ accounts and targets

def provision_user(email: str, display_name: str = "", role: str = "") -> int:
    """The DAA account of a Spectrum user (created on first use; no password, no separate sign-in)."""
    from . import store
    email = email.strip().lower()
    with store.app_conn() as c:
        row = store.fetch_one(c, "SELECT user_id FROM daa_users WHERE email = :e", {"e": email})
        if row:
            return int(row["user_id"])
        return store.insert_returning_id(c, "INSERT INTO daa_users (email, display_name, password_hash, is_active, status, role) VALUES (:e, :n, '-', 'Y', 'APPROVED', :r)",
                                         {"e": email, "n": (display_name or email.split("@")[0])[:100], "r": "ADMIN" if str(role).lower() == "admin" else "ANALYST"}, "user_id")


def target_for(env: str, connection: Optional[str] = None):
    from daa.config import get_config
    name = (connection or default_connection(env)).upper()
    return get_config().target(env.upper(), name)


def conversation_has_document(user_id: int, daa_conversation_id: int) -> bool:
    """Has the Data Analysis Agent already built a report or document in this conversation? (Then its edit tools stay open for follow-ups.)"""
    try:
        from . import store
        with store.app_conn() as c:
            row = store.fetch_one(c, "SELECT report_id FROM daa_reports WHERE user_id = :u AND conversation_id = :c FETCH FIRST 1 ROWS ONLY", {"u": user_id, "c": daa_conversation_id})
            return bool(row)
    except Exception:                                                  # noqa: BLE001
        return False


def conversation_for(user_id: int, spectrum_conversation_id: int, target, title: str = "") -> Dict[str, Any]:
    """The DAA conversation that carries one Spectrum chat (linked in so_daa_map; created on first use)."""
    from . import store
    with store.app_conn() as c:
        row = store.fetch_one(c, "SELECT c.conversation_id, c.claude_session_id, c.title FROM so_daa_map m JOIN daa_conversations c ON c.conversation_id = m.daa_conversation_id "
                                 "WHERE m.user_id = :u AND m.so_conversation_id = :s", {"u": user_id, "s": spectrum_conversation_id})
        if row:
            return row
        cid = store.insert_returning_id(c, "INSERT INTO daa_conversations (user_id, env_code, db_code, title) VALUES (:u, :e, :d, :t)",
                                        {"u": user_id, "e": target.env, "d": target.db, "t": (title or "")[:200]}, "conversation_id")
        store.execute(c, "INSERT INTO so_daa_map (user_id, so_conversation_id, daa_conversation_id) VALUES (:u, :s, :c)", {"u": user_id, "s": spectrum_conversation_id, "c": cid})
        return {"conversation_id": cid, "claude_session_id": None, "title": title}
