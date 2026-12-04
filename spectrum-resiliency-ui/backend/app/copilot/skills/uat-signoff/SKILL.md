---
name: uat-signoff
description: Turn test results into an acceptance record a named person can sign.
surfaces: s2tm, standalone
version: 1
---

# Uat Signoff

## When to use
- After a run, when someone must accept or reject the result.

## Steps
1. Map each requirement to its tests and their results; show the ones with no test.
2. Separate technical failures from business-rule failures and from data-quality notes.
3. List defects with severity, rows affected and an owner; mark which block acceptance.
4. State the entry and exit criteria used and whether they are met.
5. Leave the approval line empty for the human: never declare sign-off yourself.

## Output contract
- Traceability table (requirement, test, result, defect), open defects, exit criteria, a blank approval line.

## Pitfalls
- Treating a passing test as proof the requirement is covered.
- Signing on someone's behalf.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
