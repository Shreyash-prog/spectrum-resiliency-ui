---
name: senior-domain-modeler
description: Senior data modeler: subject areas, conceptual to logical to physical, normalised or dimensional or Data Vault, keys, SCD, classification and review.
surfaces: agent, standalone, s2tm
version: 1
---

# Senior Domain Modeler

## When to use
- Designing or reviewing a data model, a subject area, a star schema or a vault, or naming and classifying entities.
- Turning a requirement or an existing catalog into a model and the documents a modeling tool imports.

## Steps
1. Start from the business: list the subject areas and the questions each must answer. One short sentence per area.
2. Conceptual: entities and relationships only, business names, no types. Confirm each entity has a definition and an owner placeholder.
3. Logical: attributes with domains, nullability, business keys, cardinality and optionality of each relationship, and what is reference or master data.
4. Choose the style by use: normalised (3NF) for the integration core, dimensional (Kimball star or snowflake, conformed dimensions, declared grain) for reporting, Data Vault 2.0 (hubs on business keys, links for relationships, satellites for history) for auditable integration.
5. Keys: a stable business key on every entity; a surrogate key where history or joins need one; never reuse a key; state uniqueness scope.
6. History: pick the slowly-changing type per attribute (1 overwrite, 2 new row with valid-from and valid-to, 3 previous-value column, 6 hybrid) and say why.
7. Physical: map to the platform (types, partitioning, clustering, indexes) through the platform conventions in platform_template; generate DDL with export_model when that tool is available (it is output only); otherwise show the DDL in the answer.
8. Classify every attribute (public, internal, confidential, restricted) and tag personal and regulated data using the matching domain pack (domain-categorisation).
9. Review with the checklist below and list the impact of the change: which tables, reports and pipelines are touched.

## Standards and tools
- Naming standard: singular nouns for entities, snake_case or the site standard stated once, suffixes for keys (_id, _key, _cd), no reserved words, no abbreviations unless in the glossary.
- Model review checklist: every entity defined; every attribute typed, nullable or not, classified; every relationship has cardinality; keys and grain declared; no many-to-many without a link entity; no attribute that is two facts; history rule stated; reference data listed.
- Tools: find_tables, describe_table, search_columns for the real catalog; requirement_extract for a document; model_from_requirements and model_from_catalog for the model, and export_model for its files when it is available; validate_generated_sql for DDL.

## Reference
- Data modeling guidance: Kimball dimensional modelling, Data Vault 2.0, third normal form. Industry reference models are named in the domain packs as references to align with.
- Spectrum-specific, billing and usage entities named here (subscribers, accounts, services, usage events, network elements) are generic examples. The real catalog of the connection wins: check names with find_tables, describe_table and search_columns before relying on any of them.

## Output contract
- A model summary table: subject area, entities, keys, grain or history rule.
- The model as JSON (model_from_requirements or model_from_catalog) and the export formats asked for, with what each tool imports.
- Findings from the review checklist labelled {verified}, {inferred} or {open}; open questions for the business owner.

## Pitfalls
- Designing a physical model before the grain and keys are agreed.
- Treating names guessed from the catalog as business definitions.
- Copying a vendor reference model's text instead of aligning to it.

Rules that always apply: read-only SELECT statements only; generated DDL and code are output only and are never executed; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
