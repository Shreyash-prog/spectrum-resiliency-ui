---
name: requirement-change-log
description: Update a requirement document and show exactly what changed.
surfaces: s2tm, agent
version: 1
---

# Requirement Change Log

## When to use
- An attached document and an instruction to change it.

## Steps
1. Turn the instruction into exact edits: where, before, after, why. Docx edits are find and replace, insert, delete; workbook edits are cell or header changes.
2. If an instruction is ambiguous or matches several places, ask that one question and stop.
3. Apply to a NEW file; the original is never changed. Edits are tracked in a document, shaded with a Changes sheet in a workbook.
4. Re-read the new file and confirm each edit landed once.
5. Reply with a change table and the download link, and list edits you did not make and why.

## Output contract
- A table: where, before, after, why. The file link.

## Pitfalls
- Editing the original.
- Guessing which of two matches was meant.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
