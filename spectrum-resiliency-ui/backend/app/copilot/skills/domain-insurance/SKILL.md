---
name: domain-insurance
description: Insurance domain pack: policy, claims, billing and reinsurance subject areas, entities, KPIs, regulation notes, ACORD references.
surfaces: agent, standalone, s2tm
version: 1
---

# Domain Insurance

## When to use
- A property and casualty, life or health insurance model, mapping, categorisation or KPI question.

## Steps
1. Find the real tables first; map them to the areas below; mark unknowns {open}.
2. Decide the temporal rules early: policy versions, effective and expiry dates, earned versus written, claim development over time.
3. Tag sensitive columns, especially health and financial data, using the notes below.

## Subject areas
- Party (insured, claimant, agent); policy and coverage; underwriting and rating; billing and collections; claims and reserves; payments and recoveries; reinsurance; products and rating factors; agents and commissions; finance and regulatory reporting.

## Core entities and keys (generic examples)
- Party (party id), policy (policy number and version), coverage (coverage id), insured object (object id), claim (claim number), claim line or reserve (claim id and line), payment, billing charge transaction, agent, reinsurance treaty.
- Reference data: line of business, coverage type, cause of loss, status codes, jurisdiction, currency, rating class.

## KPIs
- Written and earned charges for cover (the amount billed and the part earned so far), loss ratio, combined ratio, claim frequency and severity, reserve adequacy, retention and renewal rate, time to settle, expense ratio.

## Regulatory and privacy notes
- Solvency II (capital and reporting, in Europe) and IFRS 17 (insurance contract accounting) shape reserves and measurement data; state privacy laws and, for health data, health-privacy rules apply.
- Tag: health and claim details about a person as restricted; identity and contact as restricted; charge and reserve amounts as confidential.

## Industry reference models to align with
- ACORD data standards and reference architecture. Reference only; nothing here reproduces their text.
- Spectrum-specific, billing and usage entities named here (subscribers, accounts, services, usage events, network elements) are generic examples. The real catalog of the connection wins: check names with find_tables, describe_table and search_columns before relying on any of them.

## Output contract
- A subject-area matrix with temporal rule per area.
- Entities and relationships as a model with classification.
- Questions for actuarial, claims and finance owners as {open}.

## Pitfalls
- Overwriting a policy instead of versioning it.
- Mixing written and earned amounts in one measure.

Rules that always apply: read-only SELECT statements only; generated DDL and code are output only and are never executed; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
