---
name: requirement-to-etl-code
description: Turn a requirement into logic SQL and platform code (Informatica, dbt, Databricks, GCP, AWS, Snowflake, Oracle) that is checked but never run.
surfaces: agent, standalone
version: 1
---

# Requirement To Etl Code

## When to use
- Generate the pipeline or logic for an attached document, a pasted requirement or a Jira key.

## Steps
1. requirement_extract gives mapping rows, rules, tables and defects with sheet and row. For Jira use jira_deep_dive.
2. Ask ONE question if the platform is not named. Then platform_template gives the layout and conventions.
3. Check source and target tables and columns with describe_table before logic depends on them; list those you could not check.
4. Write logic SQL first, then the platform pieces: mapping spec and expression overrides, models with tests, merge and job definitions, orchestration. Parameterise dates and environments.
5. validate_generated_sql on every SQL file in the target dialect; fix what it reports. deliver_project zips and checks the files.
6. Credentials, hosts and secrets never appear in generated files; use the platform's parameter or secret mechanism by name.

## Output contract
- What was built, the requirement rows each part implements (sheet and row), assumptions, open questions.
- A sentence saying the code was not run.

## Pitfalls
- Hard-coded dates or schemas.
- Silent type conversions.
- Claiming the code works because it parses.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
