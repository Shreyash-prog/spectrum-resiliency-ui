---
name: qa-evidence-report
description: Check an answer or report before it goes out: every figure traceable, window stated, cross-checked, caveats written.
surfaces: agent, standalone
version: 1
---

# Qa Evidence Report

## When to use
- Before any final answer that carries numbers, and before a report is built.

## Steps
1. List each figure and the tool result or Q-id it came from; mark your own arithmetic as calculated.
2. State the window, filters and time zone once, near the top.
3. Cross-check the one number a decision depends on a second way (a different table or grouping).
4. Show sample size beside every percentage.
5. Name one alternative explanation and why you kept or dropped it.
6. Write a Not established line; if the report has charts, check every chart has data, a title and readable axis labels.

## Output contract
- The answer, then a short evidence block: figure, source id.
- A query appendix whenever queries ran.

## Pitfalls
- Charts that quote numbers not in any result.
- Round numbers that hide the real figure.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
