#!/usr/bin/env python3
"""
Ask one question from the terminal through the real pipeline (Claude Code + MCP server),
as an existing UI user who has a token on file.

  python scripts/ask_cli.py --user name@cox.com --env UAT --db EDW "How many tables are in EDW_DW?"
  python scripts/ask_cli.py --user name@cox.com --conversation 12 "Break that down by month"
"""
import argparse
import sys

from _bootstrap import start, db
from daa import claude_runner


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("question")
    ap.add_argument("--user", required=True, help="email of an active account with a Claude token on file")
    ap.add_argument("--env")
    ap.add_argument("--db")
    ap.add_argument("--conversation", type=int, help="continue an existing conversation id")
    args = ap.parse_args()
    cfg = start(quiet=True)

    with db.app_conn() as conn:
        row = db.fetch_one(conn, "SELECT user_id FROM daa_users WHERE email = :e AND is_active = 'Y'",
                           {"e": args.user.lower()})
        if not row:
            print("No active account with that email."); return 1
        user_id = int(row["user_id"])
        if args.conversation:
            conv = db.fetch_one(conn, "SELECT env_code, db_code, claude_session_id FROM daa_conversations "
                                      "WHERE conversation_id = :c AND user_id = :u", {"c": args.conversation, "u": user_id})
            if not conv:
                print("No such conversation for that user."); return 1
            cid, env, dbn, sess = args.conversation, conv["env_code"], conv["db_code"], conv["claude_session_id"]
        else:
            if not (args.env and args.db):
                print("--env and --db are required for a new conversation"); return 1
            target = cfg.target(args.env, args.db)
            cid = db.insert_returning_id(conn, "INSERT INTO daa_conversations (user_id, env_code, db_code) VALUES (:u, :e, :d)",
                                         {"u": user_id, "e": target.env, "d": target.db}, "conversation_id")
            env, dbn, sess = target.env, target.db, None
    target = cfg.target(env, dbn)

    print(f"[conversation {cid} on {target.code}]")
    for ev in claude_runner.run_question(user_id, cid, target, args.question, sess):
        t = ev["type"]
        if t == "status":
            print(f"\n  … {ev['text']}", file=sys.stderr)
        elif t == "text":
            sys.stdout.write(ev["delta"]); sys.stdout.flush()
        elif t == "tool_call":
            print(f"\n  -> {ev['name']} {ev['input']}", file=sys.stderr)
        elif t == "tool_result":
            q = ev.get("query")
            if q:
                print(f"  <- {q['status']} rows={q['row_count']} {q['elapsed_ms']}ms" + (f" error={q['error']}" if q.get("error") else ""), file=sys.stderr)
            else:
                print(f"  <- {'ok' if ev['ok'] else ev.get('error')}: {ev.get('summary', '')}", file=sys.stderr)
        elif t == "error":
            print(f"\nERROR: {ev['text']}")
        elif t == "done":
            print(f"\n\n[done: {ev['tool_calls']} tool calls, {ev['elapsed_sec']}s, cost ~${ev.get('cost_usd')}, "
                  f"session {ev.get('session_id')}]")
    db.close_pools()
    return 0


if __name__ == "__main__":
    sys.exit(main())
