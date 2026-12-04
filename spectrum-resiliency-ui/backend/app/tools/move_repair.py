"""Finish a Cox ID -> Spectrum email move whose Spectrum-side data (chats, reports, saved queries, Claude token, usage) did not follow.

  bin/so move-repair                 list moves that are not finished
  bin/so move-repair <old-email>     finish that one (idempotent: safe to run twice)

The account itself moved in the accounts database; this only moves what Spectrum keeps in its own store. It is also done automatically at the person's
next sign-in. Read-only toward Oracle apart from one SELECT per move (to settle a move whose outcome was unknown).
"""
import os
import sys
from pathlib import Path

HOME = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(HOME / "backend"))
os.environ.setdefault("COX_EH_CONFIG_DIR", str(HOME / "config"))


def main(argv: list) -> int:
    from app import auth_migration as am
    from app.platform import store
    store.init()
    rows = am.pending_moves()
    if not argv:
        if not rows:
            print("No unfinished moves.")
            return 0
        for r in rows:
            print(f"  {r['old_email']} -> {r['new_email']}  state={r['state']} attempts={r['attempts']} last_error={r['last_error'] or '-'}")
        print("Finish one with: bin/so move-repair <old-email>")
        return 0
    old = am.normalize_login_id(argv[0])
    row = next((r for r in rows if r["old_email"] == old), None)
    if not row:
        print(f"No unfinished move from {old}.")
        return 1
    if row["state"] == "started":
        outcome = am.reconcile(row)
        print(f"  the accounts database says: {outcome}")
        if outcome != "moved":
            return 0 if outcome == "not-moved" else 2
    res = am.run_data_move(row["old_email"], row["new_email"])
    if res["ok"]:
        moved = ", ".join(f"{k}={v}" for k, v in sorted(res["moved"].items())) or "nothing left to move"
        print(f"  done: {moved}")
        return 0
    print("  the Spectrum data could not be moved; see the server log (so_move_pending.last_error has the error type)")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
