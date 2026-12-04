---
name: data-quality-contracts
description: Write down what a table promises: keys, types, nulls, domains, freshness, reconciliation.
surfaces: standalone, s2tm
version: 1
---

# Data Quality Contracts

## When to use
- Defining or checking the contract of a published table.

## Steps
1. Capture required columns, keys and their uniqueness, expected types, allowed nulls, accepted values, freshness and arrival window.
2. Add a reconciliation rule against the source and a tolerance.
3. Turn each clause into a test with a clear pass and fail, and an owner.
4. Mark which clauses were measured and which are only stated.
5. Note changes in the contract over time rather than overwriting history.

## Output contract
- A contract table: clause, test, threshold, owner, measured or stated.

## Pitfalls
- Contracts with no owner.
- Thresholds copied from another table.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
