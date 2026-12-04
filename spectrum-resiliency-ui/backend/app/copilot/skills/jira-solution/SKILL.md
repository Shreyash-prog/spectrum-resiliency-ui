---
name: jira-solution
description: Read a Jira issue in depth and give options, one recommendation, design and code. Jira is read-only.
surfaces: agent
version: 1
---

# Jira Solution

## When to use
- A Jira key with a request for a solution, design or recommendation.

## Steps
1. jira_deep_dive: the issue, comments, history and linked issues. Quote acceptance criteria exactly.
2. Restate the need in your words; list unknowns and what you assumed.
3. Check the data it touches with describe_table, find_tables and profile_table.
4. Give at least two options where a real choice exists, with trade-offs; then one recommendation and why.
5. Design the tables, keys, load pattern, error handling and volumes; then SQL or code for the platform (requirement-to-etl-code).
6. Add a test plan, risks and open questions.

## Output contract
- Understanding, assumptions, options, recommendation, design, code, tests, risks, questions. Every finding labelled {verified}, {inferred} or {open}.

## Pitfalls
- Creating, editing or commenting on an issue: never.
- A broad search that returns hundreds of issues is not a result: load the jira-triage-search skill and narrow with exact strings joined by AND and a date window.
- Designing before reading the comments.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
