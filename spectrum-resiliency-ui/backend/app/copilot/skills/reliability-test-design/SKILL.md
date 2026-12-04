---
name: reliability-test-design
description: Choose the right kind of test and a sensible threshold.
surfaces: standalone
version: 1
---

# Reliability Test Design

## When to use
- Writing or reviewing reliability tests.

## Steps
1. Match the test to the failure: freshness for late loads, volume band for short loads, uniqueness for duplicates, referential for orphans, domain for bad values, reconciliation for drift between systems.
2. Set thresholds from the table's own history (same weekday), not round numbers.
3. Give every test an expected value or rule, so a pass and a fail are both defined.
4. Keep tests independent and cheap: partition-pruned, windowed, capped.
5. Say what a failure would mean and who should look.

## Output contract
- A test matrix: failure, test, threshold and its basis, cost note.

## Pitfalls
- One giant test that checks everything.
- Tests that scan full tables.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
