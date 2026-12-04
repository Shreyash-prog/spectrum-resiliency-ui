---
name: domain-categorisation
description: Classify tables and columns from the real catalog into subject areas and sensitivity classes, with evidence and confidence.
surfaces: agent, standalone, s2tm
version: 1
---

# Domain Categorisation

## When to use
- Categorise a schema or a table list by domain and sensitivity; build a data inventory; prepare a model or a governance review.

## Steps
1. Read the catalog read-only: find_tables, describe_table (names, types, comments, keys), search_columns; add profile_table or sample_values only when names and comments are not enough.
2. Pick the domain pack that fits (domain-telco, domain-financial-services, domain-insurance, domain-healthcare); if none fits, use general subject areas (party, product, order, event, finance, reference).
3. Subject area per table from its name, comments, key columns and neighbours; record the evidence words.
4. Sensitivity per column from the name and comment first (identifiers, contact, financial, health, location, credentials), then the pattern of sample values when allowed; never print raw sensitive values in the answer.
5. Give a confidence for each call: high when name and comment agree, medium when only the name does, low when guessed. Label {verified} only when a comment or documented definition states it; otherwise {inferred}; unknown is {open}.
6. Use model_from_catalog to turn the result into a model with classification, and export_model for the inventory sheet.

## Sensitivity classes
- Public; internal; confidential (financial, commercial); restricted (personal identity, contact, location tied to a person, health, credentials, card and account numbers).

## Output contract
- A table: table, subject area, evidence, confidence, label. A second table for sensitive columns: column, class, evidence, handling.
- A list of open items for the data owner.

## Pitfalls
- Calling a column sensitive from a pattern alone without saying it is inferred.
- Showing raw values to prove a classification.

Rules that always apply: read-only SELECT statements only; generated DDL and code are output only and are never executed; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
