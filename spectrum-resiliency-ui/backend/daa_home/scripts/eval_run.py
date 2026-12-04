#!/usr/bin/env python3
"""
Run the golden regression cases through the full agent (v7.2 harness) -- from the terminal, when YOU choose.
Equivalent to the Admin Console's "Run regression" button: the cases are asked again on the given admin's own seat
(their Claude token in the vault), one at a time, in throw-away conversations deleted afterwards, under a cost ceiling.
Nothing in the product runs this on a schedule.

  python scripts/eval_run.py --user admin@spectrum.com --target UAT/EDW
  python scripts/eval_run.py --user admin@spectrum.com --target UAT/EDW --cases 12,15 --max-cost 1.0
  python scripts/eval_run.py --list --target UAT/EDW
"""
import argparse
import json
import time

from _bootstrap import start, db


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", required=True, help="ENV/DB")
    ap.add_argument("--user", help="email of the admin whose seat runs the cases")
    ap.add_argument("--cases", help="comma-separated case ids (default: every active case)")
    ap.add_argument("--max-cost", type=float, default=None)
    ap.add_argument("--max-cases", type=int, default=None)
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()
    start(quiet=True)
    from daa import evaluation
    env, dbc = args.target.split("/", 1)
    if args.list:
        for c in evaluation.list_cases(env, dbc):
            print(f"#{c['case_id']:>4} {c['status']:<8} {c['origin']:<9} {c['last_result'] or '-':<8} {c['question'][:100]}")
        return
    if not args.user:
        ap.error("--user is required to run cases")
    with db.app_conn() as conn:
        row = db.fetch_one(conn, "SELECT user_id, role FROM daa_users WHERE LOWER(email) = :e", {"e": args.user.lower()})
    if not row:
        raise SystemExit(f"no account {args.user}")
    if str(row.get("role") or "").upper() != "ADMIN":
        raise SystemExit(f"{args.user} is not an admin")
    ids = [int(x) for x in args.cases.split(",")] if args.cases else None
    res = evaluation.start_run(int(row["user_id"]), env, dbc, ids, args.max_cost, args.max_cases)
    if res.get("error"):
        raise SystemExit(res["error"])
    print(f"run #{res['run_id']}: {res['cases']} cases")
    while evaluation.run_status()["running"]:
        p = evaluation.run_status()["progress"]
        print(f"  {p.get('done', 0)}/{p.get('total', 0)} · passed {p.get('passed', 0)} · failed {p.get('failed', 0)} · ${p.get('cost_usd', 0):.2f}", flush=True)
        time.sleep(10)
    with db.app_conn() as conn:
        run = db.fetch_one(conn, "SELECT status, passed, failed, skipped, cost_usd, summary FROM daa_eval_runs WHERE run_id = :r", {"r": res["run_id"]})
    print(json.dumps({k: (str(v) if k != "summary" else json.loads(str(v or "{}"))) for k, v in (run or {}).items()}, indent=2, default=str))


if __name__ == "__main__":
    main()
