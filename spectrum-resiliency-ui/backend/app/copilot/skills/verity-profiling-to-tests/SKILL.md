---
name: verity-profiling-to-tests
description: Turn a table profile into a set of tests that cover what the profile says, with evidence for each.
surfaces: standalone, s2tm
version: 1
---

# Verity Profiling To Tests

## When to use
- Designing reliability tests for a table from its metadata and profile.

## Steps
1. Read the profile: row count, key candidates, null share, distinct counts, date range, rows per day, sample values.
2. Write a test for each risk the profile shows: a documented NOT NULL contradicted by nulls, a key that is not unique, a domain contradicted by samples, a gap in daily rows.
3. Add the standard set where evidence supports it: freshness, completeness, uniqueness, referential links, value domain, volume band.
4. Each test: one SELECT, a date window, an expected result stated as a number or a rule, a severity and a one-line why.
5. List discrepancies the profile reveals even when no test covers them.

## Output contract
- Tests as the output contract requires; a discrepancy list with the evidence column and numbers.

## Pitfalls
- Tests that cannot fail.
- Thresholds with no basis in the table's own history.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
