---
name: lineage-trace
description: Answer where a column or table comes from, with sheet, row and SQL cell citations, as a table and not a document.
surfaces: agent, s2tm
version: 1
---

# Lineage Trace

## When to use
- Where does X come from, upstream of, what feeds, derived from, source of.

## Steps
0. When the session notes carry ETL REPOSITORY LINEAGE rules, they come first: use etl_lineage for the chain, and lineage_view when the person asks to see it. The steps below are for lineage read from an attached mapping document.
1. If a workbook is attached use requirement_extract: the mapping rows already give source to target with sheet and row.
2. Follow the chain one hop at a time until the sources stop appearing as targets; stop at 6 hops and say so.
3. For each hop record schema, table, column, the transformation text or logic SQL, and where it is written (workbook, sheet, row).
4. Say plainly that this is what the document says; check the live tables with describe_table before calling a hop confirmed.
5. A document was not asked for: answer in the chat as a table.

## Output contract
- A table: hop, from, to, rule, sheet and row. Then one sentence on the end of the chain.
- Hops confirmed in the database are {verified}; document-only hops are {inferred}.

## Pitfalls
- Mixing column names across schemas that share a table name.
- Presenting document lineage as measured fact.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
