---
name: domain-healthcare
description: Healthcare and life sciences domain pack: clinical, claims and trial subject areas, entities, KPIs, HIPAA, PHI and GxP notes, HL7 FHIR, OMOP and CDISC references.
surfaces: agent, standalone, s2tm
version: 1
---

# Domain Healthcare

## When to use
- A provider, payer or life-sciences model, mapping, categorisation or cohort question.

## Steps
1. Find the real tables first; map them to the areas below; mark unknowns {open}.
2. Identify the minimum necessary data for the question; prefer aggregates and de-identified views.
3. Tag protected health information first; say which columns would need masking before any extract.

## Subject areas
- Patient and member; encounters and visits; diagnoses and procedures; medications and orders; labs and observations; claims and eligibility; providers and facilities; clinical trials (subjects, visits, measurements); devices and manufacturing quality.

## Core entities and keys (generic examples)
- Patient or member (person id), encounter (encounter id), condition, procedure, drug exposure, observation or measurement, claim (claim id), provider (provider id), facility, study, subject, visit.
- Reference data: diagnosis and procedure code sets, drug vocabularies, lab codes, place of service, unit of measure.

## KPIs
- Admissions and length of stay, readmission rate, claim turnaround and denial rate, medication adherence, cohort sizes, trial enrolment and visit compliance, data completeness and timeliness.

## Regulatory and privacy notes
- HIPAA protects PHI: names, dates tied to a person, contact details, record numbers and other direct identifiers are PHI. De-identify or limit data to the minimum necessary. GxP rules apply to regulated life-science records: keep an audit trail and change control.
- Tag: direct identifiers as restricted PHI; clinical facts tied to a person as restricted; aggregated counts as internal.

## Industry reference models to align with
- HL7 FHIR (exchange resources), OMOP Common Data Model (observational research) and CDISC (clinical-trial standards). Reference only; nothing here reproduces their text.
- Spectrum-specific, billing and usage entities named here (subscribers, accounts, services, usage events, network elements) are generic examples. The real catalog of the connection wins: check names with find_tables, describe_table and search_columns before relying on any of them.

## Output contract
- A subject-area matrix with PHI flags.
- Entities and relationships as a model with classification and the standard each aligns to.
- A note on minimum necessary use and masking.

## Pitfalls
- Joining identifiers across sources without a stated, approved purpose.
- Treating free text as free of PHI.

Rules that always apply: read-only SELECT statements only; generated DDL and code are output only and are never executed; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
