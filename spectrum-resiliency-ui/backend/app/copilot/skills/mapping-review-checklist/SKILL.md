---
name: mapping-review-checklist
description: Review a source-to-target mapping row by row for what automatic checks cannot see.
surfaces: s2tm
version: 1
---

# Mapping Review Checklist

## When to use
- Reviewing a source-to-target mapping or requirement workbook.

## Steps
1. Refer to rows only by id. Use only names that appear in the mapping.
2. Per target table: is there a key, is it mapped, is it unique in the source; are mandatory columns mapped and defaulted.
3. Per row: type and length fit, null handling stated, transformation present and testable, source column exists.
4. Per table: the same source mapped twice, a target column fed by two sources, columns with no source and no default.
5. Mark each finding as a defect (wrong), a risk (suspicious) or a note (unusual). Rank by rows and consumers affected.
6. Do not repeat findings already listed; do not invent rules, values or thresholds.

## Output contract
- Findings as rows: id list, type, severity, message, recommendation. Document-level improvements as a short list.

## Pitfalls
- Inventing a business rule to close a gap.
- Rating everything high.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
