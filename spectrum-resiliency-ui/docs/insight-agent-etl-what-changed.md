# Insight Agent: requirement to code, SQL conversion, document updates, Jira solutions

**What you can ask now**

| Ask | What you get |
|---|---|
| "Generate the dbt model and tests for the attached S2T mapping, on Snowflake" | SQL and project files laid out for that platform, checked for syntax, as one zip. Each part cites the sheet and row it implements. |
| "Convert this Oracle SQL to BigQuery" | The converted SQL, plus a table of everything that was not converted mechanically (CONNECT BY, `(+)` joins, ROWNUM, hints, packages, unknown functions) and how each was handled. Nothing is dropped silently. |
| "Update the attached requirement document: change the target schema of CUSTOMER to EDW" | A new Word or Excel file. Word edits are tracked changes with a "What changed" table on top; Excel edits are shaded cells with a Changes sheet. Your original is never touched. If the instruction is ambiguous, the agent asks one question instead of guessing. |
| "Give me a full solution for DATA-412 on Databricks" | The ticket and the tickets it links to, read in depth; options with trade-offs; one recommendation; the design; the code; a test plan; risks; open questions. Findings are labelled Verified, Inferred or Open. |

Type `/pipeline`, `/convert`, `/update` or `/solution` in the chat box to start one.

**Platforms:** Informatica (PowerCenter, IICS), dbt, Databricks, Google BigQuery (Dataform, Composer), AWS Redshift and Athena, AWS Glue (Step Functions, MWAA), Airflow, Snowflake, Oracle PL/SQL, plain ANSI SQL. Conversion also covers Postgres, MySQL, SQL Server, Teradata, Hive, Trino.

**What it will not do**
- It never runs generated code against a database or deploys it. Every zip says so in its README. Checks are syntax only: SQL parsed in the platform's dialect, JSON and YAML parsed, Python compiled.
- It never creates, edits or comments on Jira issues.
- Analysis queries still go through the SELECT-only guard.
- Word edits keep the first run's formatting in the changed paragraph; check the tracked changes in Word before accepting.
