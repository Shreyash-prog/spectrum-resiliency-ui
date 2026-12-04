---
name: oracle-error-triage
description: Turn an ORA error or a wrong SQL result into the smallest confirmed cause using read-only probes.
surfaces: agent, standalone
version: 1
---

# Oracle Error Triage

## When to use
- A tool result that returned an ORA code, an empty set that should not be empty, or row counts that grow after a join.

## Steps
1. Copy the full error and the statement. Read the code: 00904 invalid identifier, 00942 object missing, 01427 multi-row subquery, 00979 not a group-by expression, 01722 bad number, 01843 bad month.
2. For 00904 and 00942 check names with describe_table, find_tables and search_columns before changing anything. A table in another schema may need a database link the person supplied.
3. For 00979 list every non-aggregated select item and add it to GROUP BY or aggregate it.
4. For row growth, count rows and distinct business keys before and after each join; the first step where they diverge is the fan-out.
5. For empty results, drop predicates one at a time (dates first) to find which one removes the rows.
6. Retry once with the fix; if it fails again, report the error and what you tried.

## Output contract
- Cause, evidence query id, the corrected SELECT, and what the first failing statement was.

## Pitfalls
- Guessing column names.
- Adding DISTINCT to hide a fan-out instead of finding the duplicate key.
- Any statement that is not a single SELECT.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
