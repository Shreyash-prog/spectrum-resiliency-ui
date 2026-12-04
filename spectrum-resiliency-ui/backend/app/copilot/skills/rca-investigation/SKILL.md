---
name: rca-investigation
description: Find the cause of a data change: pin the change, rule out measurement, split it, line it up against what changed, name cause and alternative.
surfaces: agent, standalone
version: 1
---

# Rca Investigation

## When to use
- A question starting with why, what happened, dropped, spiked, late, missing or short.
- A number, row count or delivery that is not what people expected.

## Steps
1. State the change as measure, grain, from, to, and the first bad day (not the day it was noticed).
2. Rule out measurement: partial day, late arrival, changed filter or calendar, a re-run that doubled or dropped rows. Query each, one at a time.
3. Split the change by source, schema, status, day, owner or job. Pull the split once, then analyse it; find the slice that carries most of the change.
4. Line that slice up against events in this order: loads and their times, upstream feeds, rejects and quality codes, tickets and deployments (Jira, read-only).
   When ETL repository lineage is on, start step 4 by tracing the table upstream (etl_lineage) and work through the objects that feed it nearest first: the origin is the furthest-upstream object where the problem first shows. Trace downstream the same way to say what the problem reaches.
5. Write the most likely cause and one alternative, and the single observation that would tell them apart.
6. Add who or what is affected downstream and the safest next step.

## Output contract
- Cause in one sentence, labelled {verified}, {inferred} or {open}; every {verified} line cites its Q-id or Jira key on the same line.
- A small table of the split with the share each slice carries.
- A line called Not established, listing what the data could not show.

## Pitfalls
- Naming a cause from the first anomaly without ruling out a partial day.
- Quoting percentages without the row counts next to them.
- Stopping at the table that is slow instead of the one that is wrong.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
