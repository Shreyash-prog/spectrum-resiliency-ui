---
name: sql-review-optimisation
description: Review an Oracle SELECT for correctness first, then speed.
surfaces: standalone, agent
version: 1
---

# Sql Review Optimisation

## When to use
- Reviewing, explaining or tuning a SQL statement.

## Steps
1. Correctness: grain, join keys (duplicates multiply rows), outer joins turned inner by a WHERE predicate, date boundaries, NULL handling in comparisons.
2. Safety: one SELECT, allowed schemas, a row cap, a date window.
3. Speed: filter early on the partition or date column, avoid functions on indexed columns in predicates, select only needed columns, prefer aggregates over row listings.
4. Explain what you would check in the plan (full scans, cardinality estimates versus actual) and ask for the plan rather than guessing.
5. Show the revised SELECT and what changed in two lines.

## Output contract
- Findings ranked by risk to the result, then by cost; the revised statement.

## Pitfalls
- Optimising before proving the result is right.
- Rewriting working SQL for style.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
