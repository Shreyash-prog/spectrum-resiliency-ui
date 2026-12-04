---
name: sql-conversion-review
description: Convert SQL between dialects and finish every construct the converter could not.
surfaces: agent, standalone
version: 1
---

# Sql Conversion Review

## When to use
- Convert, migrate or port SQL, for example Oracle to BigQuery, Snowflake, Databricks, Redshift or Postgres.

## Steps
1. convert_sql does the mechanical part and lists what it could not convert. Treat that list as your to-do list.
2. Rewrite hierarchical queries as recursive CTEs, outer-join markers as joins, ROWNUM as a window function or limit, and replace package calls with the platform equivalent or flag them.
3. Check NULL against empty string, date arithmetic, integer division, and case sensitivity of identifiers.
4. validate_generated_sql on the final text in the target dialect.
5. Offer read-only row-count comparisons for the source side only.

## Output contract
- Converted SQL, then a table: construct, action taken, confidence, what to test.

## Pitfalls
- Dropping a hint or function silently.
- Assuming the same rounding rules.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
