#!/usr/bin/env python3
"""
Set a temporary password for an account; the user must change it on next login.

  python scripts/reset_password.py name@cox.com
  (prompts for the new password; never pass it on the command line, it would land in shell history)
"""
import argparse
import getpass

from _bootstrap import start, db
from daa import auth


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("email")
    args = ap.parse_args()
    start(quiet=True)

    pwd = getpass.getpass("New temporary password: ")
    again = getpass.getpass("Repeat: ")
    if pwd != again:
        raise SystemExit("Passwords do not match")
    auth.validate_new_password(pwd)
    email = args.email.strip().lower()
    with db.app_conn() as conn:
        n = db.execute(conn, "UPDATE daa_users SET password_hash = :h, must_change_pwd = 'Y', "
                             "failed_attempts = 0, locked_until = NULL WHERE email = :e",
                       {"h": auth.hash_password(pwd), "e": email})
        db.execute(conn, "DELETE FROM daa_sessions WHERE user_id IN (SELECT user_id FROM daa_users WHERE email = :e)",
                   {"e": email})
    print("Password reset; all sessions cleared." if n else f"No account for {email}")


if __name__ == "__main__":
    main()
