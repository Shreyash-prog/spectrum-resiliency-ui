"""Tokens per answer, by route and by Memory mode, for the last N days.  `bin/so tokens-report [--days 14]`

Read-only: one SELECT group over so_llm_usage in the local store. Counts only, no questions, no people.
  route  = how the answer was produced: local (playbook, no Claude), reused (an earlier answer, no Claude), claude:fast | claude:auto | claude:deep
  memory = the run's Memory mode: off | use | learn   (rows from before 1.31.19 have none: shown as "(not recorded)")
"Tokens per answer" is input + output; cached input is shown apart because it is billed far lower.
"""
from __future__ import annotations

import argparse
import sys
import time
from typing import Any, Dict, List, Optional


def collect(days: int = 14, now: Optional[float] = None) -> Dict[str, List[Dict[str, Any]]]:
    from ..platform import store
    if getattr(store, "_PATH", None) is None:
        store.init()
    since = (now or time.time()) - days * 86400
    base = ("SELECT {g} AS grp, COUNT(*) AS answers, COALESCE(SUM(input_tokens),0) AS i, COALESCE(SUM(output_tokens),0) AS o, COALESCE(SUM(cache_read_tokens),0) AS c, "
            "COALESCE(SUM(cost_usd),0) AS usd FROM so_llm_usage WHERE at >= ? GROUP BY grp ORDER BY answers DESC")
    out = {}
    for key, expr in (("route", "COALESCE(route, engine, '(not recorded)')"), ("memory", "COALESCE(memory, '(not recorded)')"),
                      ("route_memory", "COALESCE(route, engine, '(not recorded)') || ' / ' || COALESCE(memory, '(not recorded)')")):
        out[key] = [dict(r) for r in store.rows(base.format(g=expr), (since,))]
    return out


def _table(title: str, rows: List[Dict[str, Any]]) -> str:
    if not rows:
        return f"{title}\n  (no rows)\n"
    w = max(len(str(r["grp"])) for r in rows + [{"grp": title}])
    lines = [title, f"  {'':<{w}}  {'answers':>8} {'in+out / answer':>16} {'in / answer':>12} {'out / answer':>13} {'cached in':>11} {'cost USD':>9}"]
    for r in rows:
        n = max(int(r["answers"]), 1)
        lines.append(f"  {str(r['grp']):<{w}}  {int(r['answers']):>8} {int((r['i'] + r['o']) / n):>16,} {int(r['i'] / n):>12,} {int(r['o'] / n):>13,} {int(r['c']):>11,} {float(r['usd']):>9.2f}")
    return "\n".join(lines) + "\n"


def render(data: Dict[str, List[Dict[str, Any]]], days: int) -> str:
    total = sum(int(r["answers"]) for r in data["route"])
    head = f"Tokens per answer, last {days} days ({total} answers recorded)\n"
    if not total:
        return head + "\nNothing recorded yet: usage rows are written as answers are produced.\n"
    note = ("\nreused and local answers cost 0 tokens: every one is a Claude run that did not happen. "
            "Rows without a memory mode were recorded before 1.31.19.\n")
    return head + "\n" + _table("By route", data["route"]) + "\n" + _table("By memory mode", data["memory"]) + "\n" + _table("By route and memory mode", data["route_memory"]) + note


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="bin/so tokens-report")
    ap.add_argument("--days", type=int, default=14)
    a = ap.parse_args(argv)
    print(render(collect(max(a.days, 1)), max(a.days, 1)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
