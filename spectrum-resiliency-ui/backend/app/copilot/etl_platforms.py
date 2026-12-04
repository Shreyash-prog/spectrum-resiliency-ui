"""The platforms the Insight Agent writes pipeline code for, and what a deliverable for each one contains.

Output only: nothing here runs anywhere. Each entry says the SQL dialect (a sqlglot dialect, used to check and convert), the file layout a project for that
platform has, the files that are required, the conventions the code follows, and how each file is checked before it is handed over.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

# kind -> how a file is checked: sql (parsed in the platform dialect), yaml, json, python (compiled, never executed), text (not checked)
PLATFORMS: Dict[str, Dict[str, Any]] = {
    "informatica": {
        "name": "Informatica (PowerCenter / IICS)", "dialect": "oracle", "aliases": ["informatica", "powercenter", "iics", "idmc", "idq", "cloud data integration"],
        "layout": {"spec/mapping_spec.md": "text", "sql/source_qualifier_override.sql": "sql", "sql/expressions.sql": "sql", "ddl/target.sql": "sql", "params/job_control.par": "text"},
        "required": ["spec/mapping_spec.md", "sql/source_qualifier_override.sql"],
        "conventions": ["One mapping per load step; the SELECT goes in the Source Qualifier SQL override and the logic stays in SQL, not in many transformations.",
                        "Port expressions are written in Informatica expression language where a transformation is needed (IIF, DECODE, TO_DATE), next to the SQL equivalent.",
                        "Use mapping parameters / $$JOB_CONTROL_DT style variables for dates; no hard-coded dates.",
                        "State the session properties that matter: truncate-before-load or incremental, commit interval, reject file, pre/post SQL."]},
    "dbt": {
        "name": "dbt", "dialect": "snowflake", "aliases": ["dbt", "data build tool"],
        "layout": {"models/staging/stg_{name}.sql": "sql", "models/marts/{name}.sql": "sql", "models/sources.yml": "yaml", "models/schema.yml": "yaml", "dbt_project.yml": "yaml"},
        "required": ["models/marts/{name}.sql", "models/schema.yml"],
        "conventions": ["Staging models rename and cast only; business logic lives in marts. Reference sources with source() and models with ref().",
                        "Every model has unique and not_null tests on its key in schema.yml; add accepted_values / relationships where the requirement implies them.",
                        "Use config(materialized='incremental', unique_key=...) with is_incremental() for large facts, snapshots for slowly changing history.",
                        "The adapter dialect follows the warehouse the person names (Snowflake, BigQuery, Databricks, Redshift, Postgres)."]},
    "databricks": {
        "name": "Databricks", "dialect": "databricks", "aliases": ["databricks", "delta lake", "delta", "spark sql", "pyspark", "unity catalog", "lakehouse"],
        "layout": {"sql/{name}.sql": "sql", "notebooks/{name}.py": "python", "jobs/{name}_workflow.json": "json", "tests/{name}_checks.sql": "sql"},
        "required": ["sql/{name}.sql", "jobs/{name}_workflow.json"],
        "conventions": ["Delta tables; MERGE INTO for upserts keyed on the business key; CREATE OR REPLACE for full refresh.",
                        "Three-level names catalog.schema.table (Unity Catalog) unless the person says otherwise.",
                        "The Workflows job JSON lists tasks, dependencies, cluster or serverless compute and a schedule; parameters through widgets / job parameters.",
                        "PySpark only where SQL cannot express the logic."]},
    "bigquery": {
        "name": "Google BigQuery / GCP", "dialect": "bigquery", "aliases": ["bigquery", "big query", "gcp", "google cloud", "dataform", "dataflow", "composer", "cloud composer"],
        "layout": {"sql/{name}.sql": "sql", "dataform/definitions/{name}.sqlx": "text", "dags/{name}_dag.py": "python", "tests/{name}_checks.sql": "sql"},
        "required": ["sql/{name}.sql"],
        "conventions": ["Standard SQL with `project.dataset.table` names; partition by date and cluster on the filter or join keys for large tables.",
                        "MERGE for upserts; scripting (DECLARE / BEGIN) for multi-step loads.",
                        "A Composer (Airflow) DAG or a Dataform definition schedules it; the DAG uses BigQueryInsertJobOperator and has retries and an SLA.",
                        "Parameters through @named query parameters."]},
    "redshift": {
        "name": "AWS Redshift / Athena", "dialect": "redshift", "aliases": ["redshift", "athena", "aws sql"],
        "layout": {"sql/{name}.sql": "sql", "ddl/{name}_ddl.sql": "sql", "tests/{name}_checks.sql": "sql"}, "required": ["sql/{name}.sql"],
        "conventions": ["Choose DISTKEY and SORTKEY for the target table and say why; load with staging table + MERGE or delete-insert in one transaction.",
                        "Athena: Presto/Trino SQL over Glue Catalog tables, partition projection or partitions by date, columnar formats (Parquet).",
                        "No unsupported Postgres features (no CREATE INDEX, limited arrays)."]},
    "glue": {
        "name": "AWS Glue / Step Functions / MWAA", "dialect": "spark", "aliases": ["glue", "aws glue", "step functions", "mwaa", "airflow on aws", "emr"],
        "layout": {"glue/{name}_job.py": "python", "orchestration/{name}_state_machine.json": "json", "dags/{name}_dag.py": "python", "sql/{name}.sql": "sql"},
        "required": ["glue/{name}_job.py"],
        "conventions": ["Glue PySpark job with GlueContext, job bookmarks on, arguments through getResolvedOptions; read from the Glue Data Catalog.",
                        "Write Parquet partitioned by load date; commit with job.commit().",
                        "Step Functions state machine (or an MWAA DAG) with retry, catch and a failure notification."]},
    "airflow": {
        "name": "Apache Airflow", "dialect": "ansi", "aliases": ["airflow", "dag"],
        "layout": {"dags/{name}_dag.py": "python", "sql/{name}.sql": "sql"}, "required": ["dags/{name}_dag.py"],
        "conventions": ["Idempotent tasks, retries with backoff, an SLA, templated dates ({{ ds }}), no top-level heavy imports."]},
    "snowflake": {
        "name": "Snowflake", "dialect": "snowflake", "aliases": ["snowflake", "snowpark", "snowpipe"],
        "layout": {"sql/{name}.sql": "sql", "sql/{name}_tasks.sql": "sql", "tests/{name}_checks.sql": "sql"}, "required": ["sql/{name}.sql"],
        "conventions": ["MERGE for upserts; streams + tasks for incremental loads; clustering keys only where the table is large and filtered.",
                        "Database.schema.table names; use QUALIFY for de-duplication."]},
    "oracle": {
        "name": "Oracle PL/SQL", "dialect": "oracle", "aliases": ["oracle", "pl/sql", "plsql", "pl sql", "oracle sql"],
        "layout": {"sql/{name}.sql": "sql", "plsql/{name}_pkg.sql": "text", "tests/{name}_checks.sql": "sql"}, "required": ["sql/{name}.sql"],
        "conventions": ["MERGE for upserts; bulk collect / FORALL for row-by-row work, with a LIMIT; commit once per batch, not per row.",
                        "Exceptions are logged to an error table, never swallowed.", "Use bind variables, not concatenated literals."]},
    "ansi": {
        "name": "Plain ANSI SQL", "dialect": "", "aliases": ["ansi", "ansi sql", "standard sql", "plain sql", "generic sql"],
        "layout": {"sql/{name}.sql": "sql"}, "required": ["sql/{name}.sql"],
        "conventions": ["Standard joins and CTEs, no vendor functions; say which assumptions a specific engine would need changed."]},
}

# the dialects convert_sql accepts, with the common spellings people use
DIALECTS: Dict[str, str] = {"oracle": "oracle", "bigquery": "bigquery", "snowflake": "snowflake", "databricks": "databricks", "spark": "spark", "redshift": "redshift",
                            "postgres": "postgres", "postgresql": "postgres", "mysql": "mysql", "tsql": "tsql", "sqlserver": "tsql", "sql server": "tsql", "athena": "trino",
                            "trino": "trino", "presto": "presto", "teradata": "teradata", "hive": "hive", "duckdb": "duckdb", "sqlite": "sqlite", "ansi": ""}


def dialect_of(name: Optional[str]) -> Optional[str]:
    """A sqlglot dialect for a spoken name ('BigQuery', 'sql server', 'Athena'); None when it is not one we know."""
    k = re.sub(r"[^a-z0-9 ]", "", (name or "").lower()).strip()
    return DIALECTS.get(k) if k in DIALECTS else None


def get(platform: str) -> Optional[Dict[str, Any]]:
    p = (platform or "").lower().strip()
    if p in PLATFORMS:
        return PLATFORMS[p]
    for k, v in PLATFORMS.items():
        if p in v["aliases"]:
            return v
    return None


def key_of(platform: str) -> Optional[str]:
    p = (platform or "").lower().strip()
    if p in PLATFORMS:
        return p
    for k, v in PLATFORMS.items():
        if p in v["aliases"]:
            return k
    return None


def detect(text: str) -> List[str]:
    """The platforms a message names, in the order they are first mentioned."""
    low = " " + (text or "").lower() + " "
    hits = []
    for k, v in PLATFORMS.items():
        pos = [low.find(" " + a) for a in v["aliases"] if re.search(r"(?<![a-z0-9])" + re.escape(a) + r"(?![a-z0-9])", low)]
        pos = [p for p in pos if p >= 0]
        if pos:
            hits.append((min(pos), k))
    return [k for _, k in sorted(hits)]


def layout(platform: str, name: str = "target") -> Dict[str, str]:
    """{path: kind} for a project on this platform, with the object name filled in."""
    p = get(platform)
    if not p:
        raise KeyError(platform)
    n = re.sub(r"[^a-z0-9_]", "_", (name or "target").lower()).strip("_") or "target"
    return {path.replace("{name}", n): kind for path, kind in p["layout"].items()}


def required(platform: str, name: str = "target") -> List[str]:
    p = get(platform)
    if not p:
        raise KeyError(platform)
    n = re.sub(r"[^a-z0-9_]", "_", (name or "target").lower()).strip("_") or "target"
    return [r.replace("{name}", n) for r in p["required"]]


def template(platform: str, name: str = "target") -> Dict[str, Any]:
    """What to produce: layout, required files, conventions, and the checks that will be run on the result."""
    p = get(platform)
    if not p:
        raise KeyError(platform)
    return {"platform": key_of(platform), "name": p["name"], "dialect": p["dialect"] or "ansi", "files": layout(platform, name), "required": required(platform, name),
            "conventions": p["conventions"], "checks": {"sql": "parsed in the " + (p["dialect"] or "ANSI") + " dialect", "yaml": "parsed", "json": "parsed", "python": "compiled, never executed"},
            "note": "Output only. Nothing is run against a database or deployed."}


def check_file(platform: str, path: str, content: str) -> Dict[str, Any]:
    """Check one generated file by its kind. Returns {ok, kind, problems[]}; python is compiled, never executed."""
    p = get(platform)
    kind = "text"
    if p:
        for pat, k in p["layout"].items():
            rx = "^" + re.escape(pat).replace(r"\{name\}", r"[a-z0-9_]+") + "$"
            if re.match(rx, path):
                kind = k
                break
    problems: List[str] = []
    if kind == "json":
        import json
        try:
            json.loads(content)
        except ValueError as exc:
            problems.append(f"JSON does not parse: {exc}")
    elif kind == "yaml":
        try:
            import yaml
            list(yaml.safe_load_all(content))
        except Exception as exc:                                       # noqa: BLE001
            problems.append(f"YAML does not parse: {str(exc)[:160]}")
    elif kind == "python":
        try:
            compile(content, path, "exec")
        except SyntaxError as exc:
            problems.append(f"Python does not compile: line {exc.lineno}: {exc.msg}")
    elif kind == "sql":
        from . import sql_tools
        r = sql_tools.validate(_strip_jinja(content), (p or {}).get("dialect") or None)
        problems += r["problems"]
    return {"path": path, "kind": kind, "ok": not problems, "problems": problems}


def _strip_jinja(sql: str) -> str:
    """dbt models carry {{ ref() }} / {% if %}; swap them for plain names so the SQL around them can be parsed."""
    s = re.sub(r"\{%-?\s*else\s*-?%\}.*?\{%-?\s*endif\s*-?%\}", " ", sql, flags=re.S)       # keep the `if` branch only
    s = re.sub(r"\{%-?.*?-?%\}", " ", s, flags=re.S)
    s = re.sub(r"\{#.*?#\}", " ", s, flags=re.S)
    s = re.sub(r"\{\{\s*(?:ref|source)\(\s*'([^']+)'\s*(?:,\s*'([^']+)'\s*)?\)\s*\}\}", lambda m: (m.group(2) or m.group(1)), s)
    s = re.sub(r"\{\{.*?\}\}", "1", s, flags=re.S)
    return s


def check_project(platform: str, files: Dict[str, str], name: str = "target") -> Dict[str, Any]:
    """Every file checked, and every required file present. A missing required file is a problem, not a warning."""
    results = [check_file(platform, p, c) for p, c in files.items()]
    missing = [r for r in required(platform, name) if r not in files]
    return {"ok": all(r["ok"] for r in results) and not missing, "files": results, "missing_required": missing}
