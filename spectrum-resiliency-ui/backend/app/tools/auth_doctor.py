"""Why can't this person sign in?  `bin/so doctor first.last@cox.com`

Read-only: every query is a SELECT. Prints no secrets (no passwords, no hashes, no tokens). Optionally asks for the
person's password without echoing it and says only whether it matches.

Checks, in the order a sign-in goes through them:
  1. settings (live vs demo, session secret present, cookie and Cox ID move settings)
  2. which Oracle database holds the accounts, and whether the server can connect to it
  3. CHARTER.APP_USERS: the person's row - status, role, password type, lock-out
  4. the password (optional)
  5. the last sign-in attempts recorded for that email in CHARTER.APP_AUDIT_LOG
and ends with a one-line verdict and what to do.
"""
from __future__ import annotations

import datetime as dt
import getpass
import os
import re
import sys

OK, BAD, WARN = "  ok   ", "  FAIL ", "  note "


def main(argv: list[str]) -> int:
    ask_pw = "--password" in argv
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        print("bin/so doctor: memory and storage (add <email or Cox ID> [--password] to check a sign-in)")
        _memory_report()
        return 0
    from app import auth_migration, auth_db
    email = auth_migration.normalize_login_id(args[0])
    verdict: list[str] = []

    print("\n1. Settings")
    demo = os.environ.get("SO_DEMO") == "1" or os.environ.get("COX_EH_DEMO") == "1"
    print((WARN if demo else OK) + ("DEMO mode: sign-in uses the demo accounts, not Oracle" if demo else "LIVE mode"))
    sec = os.environ.get("COX_EH_JWT_SECRET", "")
    print((OK if len(sec) >= 32 else BAD) + f"session secret COX_EH_JWT_SECRET: {'set' if sec else 'MISSING'}{'' if not sec or len(sec) >= 32 else ' (shorter than 32 characters)'}")
    if len(sec) < 32: verdict.append("Set COX_EH_JWT_SECRET in backend/.env (32+ random characters) and restart.")
    _tls_report()
    _memory_report()

    fd = auth_migration.from_domains()
    raw_fd = os.environ.get("SO_MIGRATE_FROM_DOMAINS")
    shown = "(not set)" if raw_fd is None else ("(set but EMPTY: treated as the default)" if not raw_fd.strip() else repr(raw_fd))
    if fd:
        how = "the default" if not (raw_fd or "").strip() else "SO_MIGRATE_FROM_DOMAINS"
        print(OK + f"Cox ID move is ON for {', '.join(fd)} ({how}): those accounts are asked to move to a Spectrum email at sign-in")
    else:
        why = "SO_MIGRATE_FROM_DOMAINS=none" if (raw_fd or "").strip().lower() in ("none", "off", "no", "false", "0") else "this is the demo, which keeps its sample accounts as they are"
        print(WARN + f"Cox ID move is OFF because {why}: nobody is asked to move to a Spectrum email")
    print(OK + f"SO_MIGRATE_FROM_DOMAINS = {shown}   SO_SPECTRUM_DOMAINS (the new email) = {', '.join(auth_migration.spectrum_domains())}   other non-Spectrum domains also move: {'yes (SO_MIGRATE_OTHER_DOMAINS=1)' if auth_migration.os_env('SO_MIGRATE_OTHER_DOMAINS').strip() == '1' else 'no (only the listed domains; set SO_MIGRATE_OTHER_DOMAINS=1 to include the rest)'}")
    from app import auth_rename
    print(OK + f"move safety: administrator approval {'ON (SO_MOVE_REQUIRES_APPROVAL=1: every move waits for an admin)' if auth_migration.requires_approval() else 'off (a move is recorded under Admin > Users > Recent moves and can be undone)'}; "
          f"audit rows are {'rewritten' if auth_rename.rewrite_audit_enabled() else 'left as they are'} (SO_MOVE_REWRITE_AUDIT)")
    try:
        from app.platform import store as _store
        _store.init()
        _pend = auth_migration.pending_moves()
        print((WARN if _pend else OK) + (f"{len(_pend)} move(s) whose Spectrum data has not followed yet: finish with bin/so move-repair <old-email> (it also happens at the person's next sign-in)" if _pend else "no unfinished moves"))
    except Exception as _e:                                    # noqa: BLE001
        print(WARN + f"could not read the Spectrum store for unfinished moves: {type(_e).__name__}")
    if demo:
        print(WARN + "SO_DEMO / COX_EH_DEMO is set: this is the demo. Remove it from backend/.env on a real server")
    if not demo and not fd:
        verdict.append("The Cox ID move is switched off (SO_MIGRATE_FROM_DOMAINS=none). Remove that line, or set it to cox.com, in backend/.env and restart.")
    legacy = os.environ.get("COX_EH_LEGACY_LOGIN", "0").strip() in ("1", "true", "yes", "on")
    raw_leg = os.environ.get("COX_EH_LEGACY_LOGIN")
    print((WARN if legacy else OK) + f"COX_EH_LEGACY_LOGIN = {('(not set)' if raw_leg is None else repr(raw_leg))}: " + (
        "the legacy email-only path is ON. It never asks for a password, so by itself it would skip the move; it only works for emails with no account row, "
        "and the session gate (any call from an account due to move answers 428 until it moves) covers every account row. Set it to 0 once everyone has moved"
        if legacy else "the legacy email-only path is off, so every sign-in goes through the password step and then the move"))
    log_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "..", "logs", "so.out")
    print(OK + f"server log: {os.path.normpath(log_path)}   (bin/so logs follows it; look there with: grep -nE 'ORA-|signup|Unhandled' {os.path.normpath(log_path)} | tail -30)")
    print(OK + f"looking up: {email}")

    print("\n2. Accounts database")
    try:
        user, host, port, svc, pw = auth_db._resolve_auth_dsn()
        src = "COX_EH_AUTH_* variables" if os.environ.get("COX_EH_AUTH_HOST") else f"config {os.environ.get('COX_EH_CONFIG_DIR', '~/cox-eh/config')}/databases.yaml (DEV, first metadata connection)"
        print(OK + f"{user}@{host}:{port}/{svc}  (from {src}; password: set)")
    except Exception as e:  # noqa: BLE001
        print(BAD + f"cannot work out the accounts database: {e}")
        verdict.append("Point the server at the old UI's database: set ORA_DEV_PASSWORD (and check config/databases.yaml DEV), or COX_EH_AUTH_HOST/_PORT/_SERVICE/_USER/_PASSWORD.")
        return finish(verdict)
    try:
        with auth_db._conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM dual"); cur.fetchone()
        print(OK + "connected")
    except Exception as e:  # noqa: BLE001
        print(BAD + f"cannot connect: {str(e).splitlines()[0][:300]}")
        verdict.append("The server cannot reach the accounts database. Check host, service name, user and ORA_DEV_PASSWORD against the old UI's settings (ORA-01017 = wrong user/password, ORA-12514/12541 = wrong service/host or port).")
        return finish(verdict)

    print("\n3. The account (CHARTER.APP_USERS)")
    try:
        with auth_db._conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT COUNT(*), SUM(CASE WHEN LOWER(status) = 'active' THEN 1 ELSE 0 END) FROM CHARTER.APP_USERS"); n, act = cur.fetchone()
        print(OK + f"table readable: {n} accounts, {act or 0} active")
    except Exception as e:  # noqa: BLE001
        print(BAD + f"cannot read CHARTER.APP_USERS: {str(e).splitlines()[0][:300]}")
        verdict.append("This database has no readable CHARTER.APP_USERS. The old UI's accounts live elsewhere: use the old UI's database settings (COX_EH_AUTH_* or its databases.yaml).")
        return finish(verdict)
    row = auth_db.get_user_by_email(email)
    if not row:
        print(BAD + "no account with this email")
        with auth_db._conn() as conn, conn.cursor() as cur:
            local = email.split("@", 1)[0]
            cur.execute("SELECT email FROM CHARTER.APP_USERS WHERE LOWER(email) LIKE :l AND ROWNUM <= 5", {"l": local + "@%"})
            alt = [r[0] for r in cur.fetchall()]
        if alt: print(WARN + f"same name, other domain: {', '.join(alt)}")
        verdict.append(f"No account for {email}." + (f" Sign in as {alt[0]}." if alt else " Ask an administrator to add or approve it."))
        signup_check(verdict)
        return finish(verdict, email)
    h = row.get("password_hash") or ""
    kind = "bcrypt" if h.startswith(("$2a$", "$2b$", "$2y$")) else ("activation pending (no password yet)" if h == auth_db.ACTIVATION_PENDING_HASH else ("none" if not h else "not bcrypt"))
    lock = row.get("lockout_until")
    locked = bool(lock) and lock > dt.datetime.now(lock.tzinfo) if isinstance(lock, dt.datetime) else False
    st = (row.get("status") or "")
    st = st.strip().lower()
    print((OK if st == "active" else BAD) + f"status: {st or '-'}")
    print(OK + f"role: {row.get('role') or '-'}   environments: {row.get('env_roles') or 'all (by role)'}")
    print((OK if kind == "bcrypt" else BAD) + f"password: {kind}")
    print((BAD if locked else OK) + (f"LOCKED until {lock} after {row.get('failed_login_count')} failed attempts" if locked else f"not locked (failed attempts: {row.get('failed_login_count') or 0})"))
    print(OK + f"last sign-in: {row.get('last_login') or 'never'}   must change password: {row.get('must_change_password') or 'N'}")
    why = auth_migration.migration_reason(row)
    print((OK if why or not fd else WARN) + (f"would be asked to MOVE to a Spectrum email at next sign-in: yes ({why})" if why else "would be asked to move to a Spectrum email: no (not flagged, and its domain is not one that moves)"))
    if st == "pending": verdict.append("The account is waiting for approval: approve it in Control Room > Users and roles (or the old UI).")
    elif st == "disabled": verdict.append("The account is disabled.")
    if kind != "bcrypt": verdict.append("The account has no usable password here. Send the person a reset / activation link, or tell me how the old UI stores passwords.")
    if locked: verdict.append(f"Locked out after failed attempts; it unlocks at {lock}, or an administrator can unlock it.")

    if ask_pw and kind == "bcrypt":
        print("\n4. Password")
        p = getpass.getpass("   password (not shown, not stored): ")
        good = auth_db.verify_password(p, h)
        print((OK if good else BAD) + ("matches" if good else "does not match"))
        if not good: verdict.append("The password does not match the one stored for this account.")

    print("\n5. Environments (switcher)")
    try:
        from app import database
        from app.auth import role_for_env
        from app.resiliency import eh_real
        person = {"role": row.get("role"), "env_roles": row.get("env_roles"), "auth": "password"}
        for env in list(getattr(database.settings, "databases", {}) or {}):
            role = role_for_env(person, env)
            if not role:
                print(WARN + f"{env}: no role for this account -> greyed out in the switcher (give the person a role for {env} in Users and roles)")
                continue
            try:
                with database.get_connection(env) as conn:
                    cur = conn.cursor(); cur.execute("SELECT 1 FROM dual"); cur.fetchone()
                    sch = eh_real.audit_schema(env)
                    try:
                        cur.execute(f"SELECT COUNT(*) FROM {sch}.INFA_PROCESS_METADATA_CFG WHERE UPPER(NVL(IS_ACTIVE, 'Y')) IN ('Y', '1', 'TRUE', 'ACTIVE')"); n = cur.fetchone()[0]
                        eh = f"{n} active pipelines in {sch}.INFA_PROCESS_METADATA_CFG"
                    except Exception as e2:  # noqa: BLE001
                        eh = f"EH tables NOT readable in {sch}: {str(e2).splitlines()[0][:120]}"
                print(OK + f"{env}: role {role}; database answers; {eh}")
            except Exception as e:  # noqa: BLE001
                print(BAD + f"{env}: role {role}; database does NOT answer: {str(e).splitlines()[0][:200]}")
                verdict.append(f"{env}: the connection in config/databases.yaml fails (password variable set? host reachable?). Switching to {env} shows this error.")
    except Exception as e:  # noqa: BLE001
        print(WARN + f"environment check skipped: {str(e)[:200]}")

    schema_scope_check(verdict)
    signup_check(verdict)
    return finish(verdict, email)



def _memory_report() -> None:
    """Memory and Thinking defaults, how many learned rows the local store holds, and where data may be stored. Read only, counts only."""
    print("\nMemory and storage")
    try:
        from app.copilot import modes
        for name, env, val in (("Memory", "SO_DAA_MEMORY", modes.default_memory()), ("Thinking", "SO_DAA_THINKING", modes.default_thinking())):
            raw = (os.environ.get(env) or "").strip()
            print(OK + f"{name} default: {val}   ({env}={raw!r} overrides it)" if raw else OK + f"{name} default: {val}   (the built-in default; {env} overrides it)")
    except Exception as e:                                     # noqa: BLE001
        print(WARN + f"could not read the Memory and Thinking defaults: {type(e).__name__}")
    try:
        import sqlite3
        from app.daa_bridge import store as daa_store
        p = daa_store.db_path()
        if not p.exists():
            print(WARN + f"local store {p} does not exist yet: no learned rows")
        else:
            c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
            try:
                def n(sql):
                    try:
                        return c.execute(sql).fetchone()[0]
                    except sqlite3.Error:
                        return "n/a"
                print(OK + f"learned knowledge rows: {n('SELECT COUNT(*) FROM daa_knowledge')}   (answers {n(chr(83)+'ELECT COUNT(*) FROM daa_knowledge WHERE kind=' + chr(39) + 'answer' + chr(39))}, "
                      f"term/table facts {n('SELECT COUNT(*) FROM daa_knowledge WHERE kind=' + chr(39) + 'term_table' + chr(39))})")
                print(OK + f"memory rows: decisions {n('SELECT COUNT(*) FROM daa_decisions')}, personal preferences {n('SELECT COUNT(*) FROM daa_user_memory')}, recall terms {n('SELECT COUNT(*) FROM daa_memory_terms')}   ({p})")
            finally:
                c.close()
    except Exception as e:                                     # noqa: BLE001
        print(WARN + f"could not read the local store: {type(e).__name__}")
    try:
        from app import storage_policy
        t = storage_policy.assert_dev_only_storage(strict=False)
        print((OK if t.get("ok") else BAD) + f"storage rule: accounts and audit in {t.get('env')}; learned data on this server only; PROD and QA databases are read-only")
    except Exception as e:                                     # noqa: BLE001
        print(WARN + f"could not check the storage rule: {type(e).__name__}")


def _tls_report() -> None:
    """HTTPS: is the UI served encrypted, which certificate, does it cover this host, when does it expire. Read-only; the key is never opened."""
    from pathlib import Path
    data = Path(os.environ.get("SO_DATA_DIR") or ".")
    cert = os.environ.get("SO_SSL_CERT") or ""
    auto = data / "tls" / "so.crt"
    here = Path(__file__).resolve().parents[3] / "data" / "tls" / "so.crt"      # `bin/so cert` in this folder, when backend/.env points SO_DATA_DIR elsewhere
    if not cert and os.environ.get("SO_HTTPS", "1") != "0":
        cert = str(auto) if auto.exists() else (str(here) if here.exists() else "")
    if not cert:
        print(WARN + "HTTPS is OFF: the page and the sign-in travel unencrypted. Make a certificate with `bin/so cert`, then `bin/so restart`.")
        if os.environ.get("SO_COOKIE_SECURE", "1") != "0":
            print(WARN + "SO_COOKIE_SECURE=1 with plain http: the session cookie will not stick. Use https (bin/so cert) or set SO_COOKIE_SECURE=0")
        return
    try:
        from datetime import datetime, timezone
        from cryptography import x509
        c = x509.load_pem_x509_certificate(Path(cert).read_bytes())
        names = []
        try:
            ext = c.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            names = [str(n.value) for n in ext]
        except Exception:                                              # noqa: BLE001
            pass
        left = (c.not_valid_after_utc - datetime.now(timezone.utc)).days if hasattr(c, "not_valid_after_utc") else (c.not_valid_after - datetime.utcnow()).days
        selfsigned = c.issuer == c.subject
        print((OK if left > 30 else (WARN if left > 0 else BAD)) + f"HTTPS is ON: {cert} ({'self-signed' if selfsigned else 'issued by ' + c.issuer.rfc4514_string()}), expires in {left} days")
        print(OK + f"names in the certificate: {', '.join(names) or c.subject.rfc4514_string()}")
        import socket
        host = socket.getfqdn()
        if names and host not in names and host.lower() not in [n.lower() for n in names]:
            print(WARN + f"this server's name {host} is not in the certificate: browsers will report a name mismatch. Make a new one: FORCE=1 bin/so cert {host}")
        if os.environ.get("SO_COOKIE_SECURE", "1") == "0":
            print(WARN + "SO_COOKIE_SECURE=0 is set, but the start script sets it to 1 when https is on")
    except Exception as exc:                                           # noqa: BLE001
        print(BAD + f"HTTPS is configured ({cert}) but the certificate could not be read: {type(exc).__name__}")


def schema_scope_check(verdict: list[str]) -> None:
    """Every connection of every environment and the schemas it may read: explicit list, '*' (a service account) resolved from the dictionary, or '*' ignored."""
    print("\n5b. Schemas each connection may read (config/databases.yaml; read-only)")
    try:
        from app import database, schema_scope
    except Exception as e:  # noqa: BLE001
        print(WARN + f"schema scope check skipped: {str(e)[:160]}"); return
    rows = []
    for env in list(getattr(database.settings, "databases", {}) or {}):
        try:
            conns = database._connections_of(env)
        except Exception as e:  # noqa: BLE001
            print(WARN + f"{env}: {str(e)[:120]}"); continue
        for name, cfg in conns.items():
            d = schema_scope.describe(env, name, cfg)
            if d.get("wildcard"):
                mode = f"wildcard -> {len(d['schemas'])} resolved"
            elif d.get("ignored"):
                mode = f"wildcard ignored -> {len(d['schemas'])} explicit"
            else:
                mode = f"explicit {len(d['schemas'])} schemas"
            rows.append((env, name, cfg.get("user") or "", "yes" if cfg.get("is_metadata") else "", mode, d))
    if not rows:
        print(WARN + "no connections configured"); return
    w = [max(len(str(r[i])) for r in rows + [("ENV", "CONNECTION", "USER", "METADATA", "MODE", None)]) for i in range(5)]
    hdr = ("ENV", "CONNECTION", "USER", "METADATA", "MODE")
    print("         " + "  ".join(h.ljust(w[i]) for i, h in enumerate(hdr)))
    for env, name, user, meta, mode, d in rows:
        print("         " + "  ".join(str(v).ljust(w[i]) for i, v in enumerate((env, name, user, meta, mode))))
    for env, name, user, meta, mode, d in rows:
        if d.get("wildcard"):
            names = d["schemas"]
            print(OK + f"{env}/{name}: {len(names)} schemas the account can read" + (f" (first 40: {', '.join(names[:40])})" if names else ""))
            if d.get("note"):
                print(BAD + f"{env}/{name}: {d['note']} - limited to {', '.join(d['schemas']) or 'nothing'} (fails closed)")
                verdict.append(f"{env}/{name}: {d['note']}.")
            if d.get("privileged"):
                print(WARN + f"{env}/{name}: {d['privileged']}")
        elif d.get("ignored"):
            print(WARN + f"{env}/{name}: {schema_scope.IGNORED_NOTE}")


def email_chk_check(cur, verdict: list[str]) -> None:
    """Read-only: the email check constraint on CHARTER.APP_USERS, and whether Cox / Spectrum / Charter addresses satisfy it."""
    from app import auth_constraint as ac
    try:
        cur.execute("SELECT constraint_name, status, validated FROM all_constraints WHERE owner = 'CHARTER' AND table_name = 'APP_USERS' AND constraint_type = 'C' ORDER BY constraint_name")
        cons = cur.fetchall()
    except Exception as e:  # noqa: BLE001
        print(WARN + f"check constraints not readable: {str(e).splitlines()[0][:160]}"); return
    print(OK + "check constraints on CHARTER.APP_USERS: " + (", ".join(f"{n} ({st}, {v})" for n, st, v in cons) or "none"))
    for n, _st, _v in cons:
        text = None
        for col in ("search_condition_vc", "search_condition"):
            try:
                cur.execute(f"SELECT {col} FROM all_constraints WHERE owner = 'CHARTER' AND table_name = 'APP_USERS' AND constraint_name = :n", {"n": n})
                r = cur.fetchone(); text = str(r[0]) if r and r[0] else None
                break
            except Exception:  # noqa: BLE001
                continue
        if not text or re.fullmatch(r'"?\w+"?\s+IS NOT NULL', text.strip(), re.I):
            continue                                              # the NOT NULL markers are not interesting
        print(OK + f"{n}: {text}")                                # includes the status values the table allows
        if n == ac.CONSTRAINT or re.search(r"\bemail\b", text, re.I):
            res = ac.verdicts(text)
            for em, v in res:
                print((OK if v else (BAD if v is False else WARN)) + f"   {em}: " + ("accepted" if v else ("REJECTED (ORA-02290)" if v is False else "cannot tell from the text above")))
            if any(v is False for _e, v in res if "@cox.com" not in _e):
                print(BAD + f"Spectrum emails are BLOCKED by {n}: sign-up, approval and the Cox ID move all fail with ORA-02290 until a DBA widens it")
                print("         Draft for a DBA to review (NOT run by the application; see docs/auth-email-constraint.md):")
                for line in ac.DRAFT_DDL.splitlines(): print("           " + line)
                verdict.append(f"{n} blocks Spectrum emails (ORA-02290). New requests are queued in Spectrum and the move says so; a DBA must widen the constraint: docs/auth-email-constraint.md.")


def move_fk_check(cur, verdict: list[str]) -> None:
    """Read-only dry run of the Cox ID -> Spectrum move: which tables point at CHARTER.APP_USERS.email (the move must re-point them, because the
    email cannot be changed while child rows exist: ORA-02292). Uses the same dictionary discovery as the move itself."""
    from app import auth_rename
    try:
        p = auth_rename.plan(cur, force=True)
    except auth_rename.MigrationBlocked as e:
        print(BAD + f"move dry run: {e}"); verdict.append(f"The Cox ID move cannot run: {e}"); return
    except Exception as e:  # noqa: BLE001
        print(WARN + f"move dry run: the foreign keys are not readable: {str(e).splitlines()[0][:160]}"); return
    print(OK + f"accounts table columns the move copies: {len(p.columns)}")
    for line in auth_rename.describe(p):
        bad = line.startswith("BLOCKED")
        print((BAD if bad else OK) + f"move dry run: {line}")
    if p.blocker:
        verdict.append(f"The Cox ID move is blocked: {p.blocker}")


def signup_check(verdict: list[str]) -> None:
    """Can a new person's access request be recorded? Read-only: SELECTs on the data dictionary, nothing is written."""
    from app import auth_db
    print("\n6. Can a new access request be recorded? (dry check, nothing is written)")
    supplied = {"EMAIL", "PASSWORD_HASH", "DISPLAY_NAME", "ROLE", "STATUS", "MUST_CHANGE_PASSWORD", "LAST_PASSWORD_CHANGE"}
    try:
        with auth_db._conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT USER FROM dual"); me = cur.fetchone()[0]
            cur.execute("SELECT column_name, nullable, data_default, data_length, data_type FROM all_tab_columns WHERE owner = 'CHARTER' AND table_name = 'APP_USERS' ORDER BY column_id")
            cols = cur.fetchall()
            print(OK + f"connected as {me}; CHARTER.APP_USERS has {len(cols)} columns visible to this user")
            if not cols:
                print(BAD + "no columns visible for CHARTER.APP_USERS to this user"); verdict.append("This database user cannot see CHARTER.APP_USERS (ORA-00942 on any statement)."); return
            missing = [c[0] for c in cols if c[1] == "N" and c[2] is None and c[0] not in supplied and c[0] not in ("APPROVED_AT", "APPROVED_BY")]
            names = {c[0] for c in cols}
            gone = sorted(supplied - names)
            if gone:
                print(BAD + f"columns the sign-up INSERT uses but the table does not have: {', '.join(gone)}   (ORA-00904)"); verdict.append(f"CHARTER.APP_USERS lacks: {', '.join(gone)}.")
            if missing:
                print(BAD + f"NOT NULL columns without a default that the sign-up INSERT does not fill: {', '.join(missing)}   (ORA-01400)"); verdict.append(f"Sign-up cannot insert: NOT NULL column(s) {', '.join(missing)} have no default.")
            nn = [c[0] for c in cols if c[1] == "N" and c[2] is None]
            print(OK + f"NOT NULL columns without a default: {', '.join(nn) or 'none'}")
            if not gone and not missing:
                print(OK + "every one of them is filled by the sign-up INSERT")
            for c in cols:
                if c[0] in ("EMAIL", "DISPLAY_NAME", "PASSWORD_HASH") and c[3]:
                    print(OK + f"{c[0]}: {c[4]}({c[3]})")
            try:
                cur.execute("SELECT privilege, grantee FROM all_tab_privs WHERE table_schema = 'CHARTER' AND table_name = 'APP_USERS' "
                            "AND (grantee = USER OR grantee = 'PUBLIC' OR grantee IN (SELECT granted_role FROM session_roles))")
                got = sorted({f"{r[0]} ({r[1]})" for r in cur.fetchall()})
                privs = {x.split(" ")[0] for x in got}
                cur.execute("SELECT privilege FROM session_privs WHERE privilege IN ('INSERT ANY TABLE','UPDATE ANY TABLE')")
                anyp = sorted({r[0] for r in cur.fetchall()})
                owner_ok = me.upper() == "CHARTER"
                for need in ("INSERT", "UPDATE"):
                    ok_ = owner_ok or need in privs or f"{need} ANY TABLE" in anyp
                    print((OK if ok_ else BAD) + f"{need} on CHARTER.APP_USERS for {me}: {'yes' if ok_ else 'NO'}" + ("" if ok_ else ("   (sign-up fails with ORA-01031 or ORA-00942)" if need == "INSERT" else "   (approving fails with ORA-01031)")))
                    if not ok_:
                        verdict.append(f"{me} has no {need} on CHARTER.APP_USERS. New requests are queued in Spectrum and approved from Users and roles; to store them in Oracle, grant INSERT and UPDATE on CHARTER.APP_USERS to {me} (a DBA step).")
                print(OK + f"grants seen: {', '.join(got + anyp) or 'none (apart from owning the table)'}")
            except Exception as e:  # noqa: BLE001
                print(WARN + f"privileges not readable: {str(e).splitlines()[0][:160]}")
            email_chk_check(cur, verdict)
            move_fk_check(cur, verdict)
    except Exception as e:  # noqa: BLE001
        print(BAD + f"dry check failed: {str(e).splitlines()[0][:300]}")
        verdict.append("The accounts database could not be checked for sign-up (see the line above).")
    try:
        from app import access_requests
        q = access_requests.list_pending()
        print(OK + f"requests queued in Spectrum waiting for an administrator: {len(q)}" + (f" ({', '.join(x['email'] for x in q[:5])})" if q else ""))
    except Exception as e:  # noqa: BLE001
        print(WARN + f"queue not readable: {str(e)[:160]}")


def finish(verdict: list[str], email: str | None = None) -> int:
    if email:
        from app import auth_db
        print("\n5. Recent sign-in attempts for this email (CHARTER.APP_AUDIT_LOG)")
        try:
            with auth_db._conn() as conn, conn.cursor() as cur:
                cur.execute("""SELECT ts, action, details FROM (SELECT ts, action, details FROM CHARTER.APP_AUDIT_LOG
                               WHERE LOWER(email) = :e OR (email IS NULL AND details = :e) ORDER BY audit_id DESC) WHERE ROWNUM <= 8""", {"e": email})
                rows = cur.fetchall()
            for ts, action, details in rows: print(f"         {ts}  {action}  {(details or '')[:120]}")
            if not rows: print("         none recorded (the sign-in may not have reached the server, or this is another database)")
        except Exception as e:  # noqa: BLE001
            print(WARN + f"audit log not readable: {str(e).splitlines()[0][:200]}")
    print("\nVerdict")
    print("  " + (" ".join(verdict) if verdict else "Everything checks out: this account can sign in here with its old UI password."))
    return 1 if verdict else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
