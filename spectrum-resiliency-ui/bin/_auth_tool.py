"""Sign-in rescue tools, run on the server with the install's venv.

  doctor [email]        check the sign-in database and (optionally) one account
  set-password <email>  set a password directly (prompts twice); activates the
                        account and clears any lockout. --role admin|editor|viewer
                        creates the account if it does not exist.
"""
import getpass
import os
import sys
import traceback
from pathlib import Path

HOME = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOME / "backend"))
os.environ.setdefault("COX_EH_CONFIG_DIR", str(HOME / "config"))

OK, BAD, WARN = "\033[32mok\033[0m", "\033[31mFAIL\033[0m", "\033[33m!!\033[0m"


def doctor(email=None):
    if os.environ.get("COX_EH_DEMO", "").strip() == "1":
        print(f"  {WARN}  COX_EH_DEMO=1 is set: the app is using sample data, not Oracle.")
    from app import auth_db
    try:
        user, host, port, svc, _pw = auth_db._resolve_auth_dsn()
        print(f"  {OK}  sign-in database: {user}@{host}:{port}/{svc}")
    except Exception as e:                                   # noqa: BLE001
        print(f"  {BAD}  cannot work out the sign-in database login: {e}")
        print("        The Oracle password comes from an environment variable named by")
        print("        'password_env' in config/databases.yaml (e.g. ORA_DEV_PASSWORD).")
        print(f"        Add it to {HOME}/.env  (ORA_DEV_PASSWORD=...), then restart.")
        return 1
    try:
        with auth_db._conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT COUNT(*), SUM(CASE WHEN LOWER(role)='admin' AND status='active' THEN 1 ELSE 0 END) FROM CHARTER.APP_USERS")
            n, admins = cur.fetchone()
        print(f"  {OK}  connected; CHARTER.APP_USERS has {n} users, {admins or 0} active admins")
    except Exception as e:                                   # noqa: BLE001
        print(f"  {BAD}  cannot query CHARTER.APP_USERS: {e}")
        return 1
    try:
        auth_db.get_user_by_email("nobody@example.com")
        print(f"  {OK}  sign-in query works (all expected columns exist)")
    except Exception as e:                                   # noqa: BLE001
        print(f"  {BAD}  the sign-in query fails: {e}")
        return 1
    if email:
        row = auth_db.get_user_by_email(email)
        if not row:
            print(f"  {BAD}  {email}: no account. Create one with: bin/set_password.sh {email} --role admin")
            return 1
        print(f"  {OK}  {email}: role={row['role']} status={row['status']} failed_logins={row.get('failed_login_count') or 0}")
        if row["status"] != "active":
            print(f"  {WARN}  status is {row['status']} - bin/set_password.sh activates it")
        if not auth_db.has_usable_password(row):
            print(f"  {WARN}  no usable password yet (activation pending) - use bin/set_password.sh")
        if auth_db.is_locked_out(email):
            print(f"  {WARN}  locked out after failed attempts until {row.get('lockout_until')} - bin/set_password.sh clears it")
    print("\n  Sign-in database looks fine.")
    return 0


def set_password(email, role=None):
    from app import auth_db
    email = email.strip().lower()
    row = auth_db.get_user_by_email(email)
    if not row and not role:
        print(f"No account for {email}. Add --role admin (or editor/viewer) to create it.")
        return 1
    pw = getpass.getpass(f"New password for {email}: ")
    if pw != getpass.getpass("Again: "):
        print("Passwords do not match.")
        return 1
    check = auth_db.validate_password_strength(pw, email=email, display_name=(row or {}).get("display_name") or "")
    if not check["ok"]:
        print("Password too weak: " + "; ".join(check.get("issues") or []))
        return 1
    hashed = auth_db.hash_password(pw)
    with auth_db._conn() as conn, conn.cursor() as cur:
        if row:
            cur.execute("""UPDATE CHARTER.APP_USERS SET password_hash = :h, status = 'active',
                             must_change_password = 'N', last_password_change = SYSTIMESTAMP,
                             failed_login_count = 0, lockout_until = NULL
                           WHERE LOWER(email) = :e""", {"h": hashed, "e": email})
        else:
            if role not in auth_db.ROLES:
                print(f"--role must be one of {', '.join(auth_db.ROLES)}")
                return 1
            cur.execute("""INSERT INTO CHARTER.APP_USERS
                             (email, password_hash, display_name, role, status, must_change_password,
                              last_password_change, approved_at, approved_by)
                           VALUES (:e, :h, :n, :r, 'active', 'N', SYSTIMESTAMP, SYSTIMESTAMP, 'set_password.sh')""",
                        {"e": email, "h": hashed, "n": email.split("@")[0], "r": role})
        conn.commit()
    auth_db.audit(email, "PASSWORD_SET_ON_SERVER", details=f"by {getpass.getuser()} on the server")
    print(f"Done. {email} can sign in now{' as ' + role if not row else ''}.")
    return 0


if __name__ == "__main__":
    a = sys.argv[1:]
    try:
        if a[:1] == ["doctor"]:
            sys.exit(doctor(a[1] if len(a) > 1 else None))
        if a[:1] == ["set-password"] and len(a) >= 2:
            role = a[a.index("--role") + 1].lower() if "--role" in a else None
            sys.exit(set_password(a[1], role))
    except Exception:                                        # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
    print(__doc__)
    sys.exit(2)
