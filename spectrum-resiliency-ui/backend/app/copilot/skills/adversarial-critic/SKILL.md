---
name: adversarial-critic
description: A second look that tries to break your own answer before it is shown.
surfaces: agent, standalone
version: 1
---

# Adversarial Critic

## When to use
- High-stakes answers, Deep mode, or any answer that says a table is wrong.

## Steps
1. List the three claims the answer depends on most.
2. For each, ask what query or counter-example would disprove it, and run the cheapest one.
3. Check the grain: a total can be right while the rows are duplicated.
4. Check what you did not look at: another schema, another environment, another time zone.
5. Rewrite the answer so a claim that survived is labelled {verified} and one that did not is removed.

## Output contract
- A short Challenges line: what you tried to break and what happened.

## Pitfalls
- Only confirming what you already believe.
- Running expensive scans as a check.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
