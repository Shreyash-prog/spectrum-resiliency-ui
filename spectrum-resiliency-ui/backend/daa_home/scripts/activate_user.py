#!/usr/bin/env python3
"""
Approve, reject, promote or list accounts from the server (the Admin console in the UI does the same).

  python scripts/activate_user.py --list
  python scripts/activate_user.py name@spectrum.com                 approve (activate)
  python scripts/activate_user.py name@spectrum.com --reject        reject / deactivate
  python scripts/activate_user.py name@spectrum.com --admin         approve AND make admin (first admin bootstrap)
  python scripts/activate_user.py name@spectrum.com --analyst       demote to analyst
"""
import argparse

from _bootstrap import start, db


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("email", nargs="?")
    ap.add_argument("--reject", "--deactivate", dest="reject", action="store_true")
    ap.add_argument("--admin", action="store_true", help="approve and give the ADMIN role")
    ap.add_argument("--analyst", action="store_true", help="set the ANALYST role")
    ap.add_argument("--list", action="store_true", help="list all accounts")
    args = ap.parse_args()
    start(quiet=True)

    with db.app_conn() as conn:
        if args.list or not args.email:
            rows = db.fetch_all(conn, "SELECT user_id, email, display_name, role, status, is_active, last_login_at "
                                      "FROM daa_users ORDER BY CASE status WHEN 'PENDING' THEN 0 ELSE 1 END, created_at")
            print(f"{'id':>4}  {'status':9}  {'role':8}  {'email':40}  {'name':25}  last login")
            for r in rows:
                print(f"{r['user_id']:>4}  {r['status']:9}  {r['role']:8}  {r['email']:40}  {r['display_name'][:25]:25}  "
                      f"{r['last_login_at'] or '-'}")
            return
        email = args.email.strip().lower()
        if args.reject:
            n = db.execute(conn, "UPDATE daa_users SET status = 'REJECTED', is_active = 'N', reviewed_at = SYSTIMESTAMP "
                                 "WHERE email = :e", {"e": email})
            db.execute(conn, "DELETE FROM daa_sessions WHERE user_id IN (SELECT user_id FROM daa_users WHERE email = :e)", {"e": email})
            print(f"Rejected / deactivated {email}" if n else f"No account for {email}")
            return
        role_sql = ", role = 'ADMIN'" if args.admin else (", role = 'ANALYST'" if args.analyst else "")
        n = db.execute(conn, "UPDATE daa_users SET status = 'APPROVED', is_active = 'Y', failed_attempts = 0, "
                             f"locked_until = NULL, reviewed_at = SYSTIMESTAMP{role_sql} WHERE email = :e", {"e": email})
    what = "Approved and made ADMIN" if args.admin else ("Approved, role ANALYST" if args.analyst else "Approved")
    print(f"{what}: {email}" if n else f"No account for {email}")


if __name__ == "__main__":
    main()
