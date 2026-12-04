#!/usr/bin/env python3
"""
Replay the deterministic engines over stored questions and compare with what was recorded (v7.2 harness).
No model call, no Oracle target access: it reads the app tables and the cached catalog only. Run it before a deploy
that changes the lexicon, the ranking, a playbook or a critic, to see what would change on real questions.

  python scripts/replay.py --target UAT/EDW                       # discovery, intent, critics over the last 30 days
  python scripts/replay.py --target UAT/EDW --engines discovery --days 90 --limit 500
  python scripts/replay.py --target UAT/EDW --json                 # machine-readable
  python scripts/replay.py --target UAT/EDW --record               # also keep a DAA_EVAL_RUNS row (kind=replay)
"""
import argparse
import json

from _bootstrap import start


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", required=True, help="ENV/DB, e.g. UAT/EDW")
    ap.add_argument("--engines", default="discovery,intent,critics")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--record", action="store_true", help="write a DAA_EVAL_RUNS row (kind=replay)")
    args = ap.parse_args()
    start(quiet=True)
    from daa import evaluation, harness
    env, dbc = args.target.split("/", 1)
    rep = harness.replay(env, dbc, tuple(e.strip() for e in args.engines.split(",") if e.strip()), args.days, args.limit)
    if args.record:
        rep["run_id"] = evaluation.record_replay(0, env, dbc, rep)
    print(json.dumps(rep, indent=2, default=str) if args.json else harness.render_replay(rep))


if __name__ == "__main__":
    main()
