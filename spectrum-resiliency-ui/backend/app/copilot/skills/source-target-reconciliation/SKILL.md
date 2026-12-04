---
name: source-target-reconciliation
description: Prove that a target matches its source: totals, then by day, then by key, classified and quantified.
surfaces: agent, s2tm, standalone
version: 1
---

# Source Target Reconciliation

## When to use
- Compare, reconcile, match, source to target, S2T, or a mismatch between two systems.

## Steps
1. Pin both sides: table, filter, date window, time zone, and whether headers or rejects are counted.
2. Compare totals first, then by day, then by key. Stop at the first level where they differ.
3. Classify every difference: missing in target, extra in target, same key with different values, duplicates.
4. For each class take a sample of keys and the rule or load that explains it; quantify what stays unexplained.
5. Say the tolerance you used and whether the gap sits inside it.

## Output contract
- A table: class, row count, share, sample keys, explanation.
- The tolerance, stated once.
- The queries behind each number (Q-ids).

## Pitfalls
- Comparing different time zones or cut-off times.
- Counting a run that was reloaded twice.
- Calling a gap small without a tolerance.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
