---
name: s2t-recon-sql-patterns
description: Read-only SQL patterns for proving a mapping rule holds in the target.
surfaces: s2tm, standalone
version: 1
---

# S2T Recon Sql Patterns

## When to use
- Writing tests for a mapping row: counts, keys, values, completeness, reconciliation.

## Steps
1. Row count: source filtered the same way as the load, versus target for the same business date.
2. Key checks: duplicates by business key (GROUP BY key HAVING COUNT(*) > 1), keys in source missing in target (anti-join), keys in target missing in source.
3. Value checks: for a direct map compare source and target values for the same key and report only differing rows, capped.
4. For a transformation, restate the rule as an expression over the source columns and compare it with the target column.
5. Null and default checks: share of nulls in target versus the rule; count of default or unknown keys.
6. Every statement is one SELECT, filtered by the date window, with FETCH FIRST n ROWS ONLY on any row listing; table references use the resolved schema and database link.

## Output contract
- Tests with id, rule, SQL, expected result and severity. Name the table reference exactly as resolved.

## Pitfalls
- Joining on a non-unique key without saying so.
- Unbounded row listings.
- Rewriting the supplied date filter text.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
