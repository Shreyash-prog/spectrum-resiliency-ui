---
name: standalone-report-from-prior-analysis
description: Turn part of an earlier analysis into its own new document, without re-querying and without the parts the person excluded.
surfaces: agent
version: 1
---

# Standalone Report From Prior Analysis

## When to use
- The conversation already holds an analysis or a built document, and the person asks for "the document / PDF for X" or says "no need to relate it with Y", "only the X part", "without the Y section", "a separate report for X".
- Nothing needs attaching: the source is your own earlier work in this conversation.

## Steps
1. Find the earlier material: the last answer text, the document you built (get_document, if you have that tool), its datasets, charts and queries. Do not ask for an attachment.
2. Decide the scope from the person's words: which topic is IN (for example the Athena workflow failure) and which is OUT (for example the premises blank-hub analysis). If the words leave it unclear which parts to keep, ask ONE short question naming the sections you found.
3. Build a NEW document. With the document tools (plan_document or propose_document, then build_document) it gets a new id; if you only have write_report, write the subset with it. Leave the earlier document untouched. If no document tool is open for this message, say so in one sentence and answer in chat.
4. Keep only the in-scope sections and evidence. Do not mention the excluded topic except, if it really changes the reading, one line under caveats.
5. Reuse existing evidence; run new queries only if an in-scope figure has no source. Say which figures were reused and the date the evidence was read.
6. Title the document for the subset, not for the original report.

## Output contract
- The new document's id, title and download link.
- Sections kept and sections dropped, as two short lists.
- Evidence reused (query ids) versus anything newly measured.
- Diagnosis versus measurement: label what was measured by a query {verified} and what is reasoning from error text or logs {inferred}.
- A Not established line.

## Pitfalls
- Asking whether a file is attached when the source is the earlier analysis.
- Editing or overwriting the earlier document.
- Carrying in-scope text that quietly depends on an excluded section (for example a number defined there): restate it or drop it.
- Inventing causes: use only what the evidence shows (for example an error string, a file path, a date); mark everything else as a hypothesis.
