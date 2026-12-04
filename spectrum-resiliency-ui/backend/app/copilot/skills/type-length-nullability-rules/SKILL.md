---
name: type-length-nullability-rules
description: Rules for deciding whether a source type, length and nullability fit a target column.
surfaces: s2tm, standalone
version: 1
---

# Type Length Nullability Rules

## When to use
- Any mapping where source and target types, lengths or null rules differ.

## Steps
1. Same type and length: pass. Longer source text into shorter target: truncation risk, severity by how many source values exceed it (profile if you can).
2. Text into a date or number: needs an explicit conversion with a format; flag an implicit conversion as high.
3. NUMBER precision and scale: the target must hold the source's integer digits and decimals; narrowing rounds or fails.
4. Nullable source into NOT NULL target: a default or a reject path must exist; state which.
5. DATE into TIMESTAMP or the reverse: say what happens to the time part.
6. Oracle VARCHAR2 lengths are bytes unless CHAR is stated; mention it when non-ASCII data is possible.

## Output contract
- For each mismatch: the rule, the risk, and the fix in one line each.

## Pitfalls
- Calling a conversion safe without a format.
- Ignoring byte versus character length.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
