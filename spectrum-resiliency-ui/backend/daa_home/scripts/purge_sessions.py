#!/usr/bin/env python3
"""Delete expired login sessions (cron fallback if the DBMS_SCHEDULER job is not allowed)."""
from _bootstrap import start
from daa import auth


def main() -> None:
    start(quiet=True)
    print(f"Purged {auth.purge_expired_sessions()} expired sessions")


if __name__ == "__main__":
    main()
