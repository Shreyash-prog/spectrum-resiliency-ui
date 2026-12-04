# Skills for the Insight Agent, the S2TM review and the standalone tools

A skill is a short playbook (steps, an output contract, pitfalls) that Claude loads when a task matches. They live in this repository as plain files, `backend/app/copilot/skills/<name>/SKILL.md`, and are versioned with the code.

Registry version: changes whenever any skill changes (shown by `GET /api/v1/copilot/skills` and written to every run's trace line as `skill_version`). 19 skills today.

## How Claude gets them

- **Insight Agent (both engines):** the system prompt carries a compact index (name and one line each, at most 25 lines) and one rule: *when a task matches a skill, load it first and follow its output contract*. The router also suggests the skills that suit the message. Claude reads a skill with the `load_skill` tool; `list_skills` lists them. The Claude CLI runs with its own Skill tool switched off, so these two guarded tools are the only way in.
- **S2TM review, Verity Loop and reliability tests:** these send one prompt with no tools, so the builders add one to three short excerpts (steps only, at most about 3,000 characters) chosen by role.
- `load_skill` accepts only a name from the registry (lowercase letters, digits, dashes). Paths, dots, upper case and unknown names are refused. Text is capped at 9,000 characters. The tool counts loads and refusals in the trace counters.

## The skills

### Insight Agent

- **adversarial-critic**: A second look that tries to break your own answer before it is shown. (also: standalone)
- **jira-solution**: Read a Jira issue in depth and give options, one recommendation, design and code. Jira is read-only.
- **lineage-trace**: Answer where a column or table comes from, with sheet, row and SQL cell citations, as a table and not a document. (also: s2tm)
- **oracle-error-triage**: Turn an ORA error or a wrong SQL result into the smallest confirmed cause using read-only probes. (also: standalone)
- **qa-evidence-report**: Check an answer or report before it goes out: every figure traceable, window stated, cross-checked, caveats written. (also: standalone)
- **rca-investigation**: Find the cause of a data change: pin the change, rule out measurement, split it, line it up against what changed, name cause and alternative. (also: standalone)
- **requirement-change-log**: Update a requirement document and show exactly what changed. (also: s2tm)
- **requirement-to-etl-code**: Turn a requirement into logic SQL and platform code (Informatica, dbt, Databricks, GCP, AWS, Snowflake, Oracle) that is checked but never run. (also: standalone)
- **source-target-reconciliation**: Prove that a target matches its source: totals, then by day, then by key, classified and quantified. (also: s2tm, standalone)
- **sql-conversion-review**: Convert SQL between dialects and finish every construct the converter could not. (also: standalone)
- **sql-review-optimisation**: Review an Oracle SELECT for correctness first, then speed. (also: standalone)
- **time-series-anomaly**: Read a trend: same-weekday baseline, a band not a previous day, level shift versus spike versus drift versus gap. (also: standalone)

### S2TM review

- **data-quality-contracts**: Write down what a table promises: keys, types, nulls, domains, freshness, reconciliation. (also: standalone)
- **lineage-trace**: Answer where a column or table comes from, with sheet, row and SQL cell citations, as a table and not a document. (also: agent)
- **mapping-review-checklist**: Review a source-to-target mapping row by row for what automatic checks cannot see.
- **requirement-change-log**: Update a requirement document and show exactly what changed. (also: agent)
- **s2t-recon-sql-patterns**: Read-only SQL patterns for proving a mapping rule holds in the target. (also: standalone)
- **source-target-reconciliation**: Prove that a target matches its source: totals, then by day, then by key, classified and quantified. (also: agent, standalone)
- **type-length-nullability-rules**: Rules for deciding whether a source type, length and nullability fit a target column. (also: standalone)
- **uat-signoff**: Turn test results into an acceptance record a named person can sign. (also: standalone)
- **verity-profiling-to-tests**: Turn a table profile into a set of tests that cover what the profile says, with evidence for each. (also: standalone)

### Standalone (Verity Loop, reliability tests, SQL analysis)

- **adversarial-critic**: A second look that tries to break your own answer before it is shown. (also: agent)
- **data-quality-contracts**: Write down what a table promises: keys, types, nulls, domains, freshness, reconciliation. (also: s2tm)
- **oracle-error-triage**: Turn an ORA error or a wrong SQL result into the smallest confirmed cause using read-only probes. (also: agent)
- **qa-evidence-report**: Check an answer or report before it goes out: every figure traceable, window stated, cross-checked, caveats written. (also: agent)
- **rca-investigation**: Find the cause of a data change: pin the change, rule out measurement, split it, line it up against what changed, name cause and alternative. (also: agent)
- **reliability-test-design**: Choose the right kind of test and a sensible threshold.
- **requirement-to-etl-code**: Turn a requirement into logic SQL and platform code (Informatica, dbt, Databricks, GCP, AWS, Snowflake, Oracle) that is checked but never run. (also: agent)
- **s2t-recon-sql-patterns**: Read-only SQL patterns for proving a mapping rule holds in the target. (also: s2tm)
- **source-target-reconciliation**: Prove that a target matches its source: totals, then by day, then by key, classified and quantified. (also: agent, s2tm)
- **sql-conversion-review**: Convert SQL between dialects and finish every construct the converter could not. (also: agent)
- **sql-review-optimisation**: Review an Oracle SELECT for correctness first, then speed. (also: agent)
- **time-series-anomaly**: Read a trend: same-weekday baseline, a band not a previous day, level shift versus spike versus drift versus gap. (also: agent)
- **type-length-nullability-rules**: Rules for deciding whether a source type, length and nullability fit a target column. (also: s2tm)
- **uat-signoff**: Turn test results into an acceptance record a named person can sign. (also: s2tm)
- **verity-profiling-to-tests**: Turn a table profile into a set of tests that cover what the profile says, with evidence for each. (also: s2tm)

## Data modeling and domain categorisation

Three persona skills and five domain skills sit beside the task skills: **senior-domain-modeler**, **senior-data-engineer**, **senior-data-scientist**, **domain-telco**, **domain-financial-services**, **domain-insurance**, **domain-healthcare** and **domain-categorisation**. The domain packs list subject areas, example entities and keys, reference data, KPIs, privacy and regulatory notes, and the industry reference models to align with (TM Forum SID, eTOM and Open APIs; BIAN and FIBO; ACORD; HL7 FHIR, OMOP and CDISC). They name those references and reproduce none of their text. The entities in them (subscribers, accounts, services, usage events, network elements) are generic examples: the connection's real catalog wins.

### Tools (both engines)

- `model_from_requirements(doc_id or text, name, domain)`: a logical model from an attached document or a pasted requirement (the target tables of the mapping become entities).
- `model_from_catalog(schema, tables or words, domain)`: a logical model plus a domain and sensitivity categorisation from catalog metadata only (names, types, comments, keys). No data values are read. Subject areas and sensitivity carry evidence words, a confidence and a label (`verified` only when a comment states it, otherwise `inferred`, unknown is `open`).
- `export_model(format, dialect, deliver)`: the files below. The model from the last build in the run is used. Text formats come back inline; documents and packs are a download that goes through the same file store as reports, so the 2-day retention applies. Nothing is written to disk on the default text path.
- Chat intents: `model_design` and `domain_categorise` (the `/model` and `/categorise` entries are exported from `app/copilot/modeling/__init__.py` as `SLASH_ENTRIES`).

### What each tool imports

DDL and the other files are output only: they are never run, and the DDL is parsed in the target dialect (sqlglot) before it is returned.

| Tool | Reliable route | What was generated | What you must do or verify |
|---|---|---|---|
| SAP PowerDesigner | Reverse Engineer Database from the DDL script (Physical Data Model), then derive Logical or Conceptual | DDL, CSV lists, an Excel template with Entities, Attributes and Relationships sheets, a README | **No native .cdm, .ldm or .pdm file is generated**: those formats are proprietary and their structure could not be verified here. The Excel layout is generic, not PowerDesigner's own import contract: map its columns in the tool's Excel import step. Check entity and attribute counts and every relationship marked inferred. |
| erwin Data Modeler | Reverse Engineer from the DDL file | Same pack | No native erwin file. Use the CSV files for dictionaries and bulk edits. |
| ER/Studio | Import File, From SQL File | Same pack | No native file. |
| Toad Data Modeler | Reverse Engineer, SQL script | Same pack | No native file. |
| dbdiagram.io | Paste or import `model.dbml` | DBML with tables, keys and references | Check references (inferred ones are guesses from key names). |
| Mermaid (docs, wikis) | Paste `model.mmd` | `erDiagram` with attributes, keys and cardinality | Types are shown as one word (NUMBER_10). |
| PlantUML | Render `model.puml` | Entity diagram with keys and cardinality | None. |
| dbt | Put `sources.yml` in the project | Sources with not_null, unique and relationships tests from keys | Inferred relationship tests need confirming. |
| API design tools | `openapi_components.json` or `model.schema.json` | Components only (OpenAPI 3.0), JSON Schema 2020-12 | No paths are generated. |
| Excel | `data_dictionary.xlsx` | Subject areas, entities, attributes, relationships, glossary, source to target, open questions; owner columns left to fill in | Owners and definitions marked inferred need a person. |
| Word | `data_model_specification.docx` | Purpose, scope, subject areas, conceptual and logical diagrams as images, entity tables, naming standards, assumptions, open questions, change log | Review before sharing. |
| PDF or HTML | `data_model_overview.pdf` or `.html` | Overview with the diagram drawn natively (no external service) | None. |
| S2TM review | `model_mapping.xlsx` | A mapping workbook in the layout the S2TM review reads | Fill in source columns and transformations, then upload it in S2TM testing. |

Exports are capped (2 MB per file, 10 MB per bundle, 40 entities drawn in a diagram) and spreadsheet and CSV cells that start with `=`, `+`, `-` or `@` are stored as text.

## Adding a skill

1. Create `backend/app/copilot/skills/<name>/SKILL.md` where `<name>` is lowercase letters, digits and dashes and matches the folder.
2. Front matter: `name`, `description` (one line, 240 characters at most), `surfaces` (any of `agent`, `s2tm`, `standalone`), `version`.
3. Sections, in order: *When to use*, *Steps*, *Output contract*, *Pitfalls*. At most 120 lines. Oracle-first, SELECT-only, no statement that writes, no credentials, no connection strings.
4. Optionally map it to an intent, a role or trigger words in `backend/app/copilot/skills.py` (`INTENT_SKILLS`, `ROLE_SKILLS`, `WORD_SKILLS`).
5. Run `pytest tests/test_so_skills.py`: it parses every file, checks size, sections, banned words, secrets and write statements.

## Why outside skills are not installed automatically

The agent sees enterprise data and writes SQL and code. A third-party skill is instructions from someone else entering that agent, and installing one (`npx skills add`, a plugin, a git clone) is an installation and an external transfer. So nothing is fetched or installed by the application or by this change. A skill is added only by a person who has read it and committed it here, where it goes through review and the tests above.

## Categories of public skills worth a manual review (nothing installed)

If you later approve a review, these are the kinds of public skills that overlap with this product. Read the text, check the maintainer and repository, and rewrite what you keep as an in-house skill:

- SQL review and optimisation (explain-plan reading, anti-patterns)
- dbt and analytics-engineering conventions (models, tests, incremental patterns)
- Data-quality and contract testing frameworks
- Incident and root-cause methods (5-why, fishbone, is/is-not)
- Document and spreadsheet editing with tracked changes
- Cloud data-platform guides (AWS Glue and Redshift, BigQuery, Databricks, Snowflake)
- Lineage and data-governance practice
