"""
Validation engine for EH configurations.

Performs:
  - Mandatory field checks
  - Date range sanity (start_time <= end_time, load_start <= load_end)
  - Email format checks
  - Workflow uniqueness check (against the metadata table)
  - Schema / table / column existence in Oracle
  - JSON structure / DQ rule references

Returns ValidationResult so the UI can render inline error/warning indicators.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..config import settings
from ..database import get_connection
from ..schemas.eh_schemas import (
    DQRule,
    EHConfigPayload,
    ValidationIssue,
    ValidationResult,
)
from ..utils.logger import get_logger

log = get_logger("validator")
EMAIL_RE = re.compile(r"^[^@\s,]+@[^@\s,]+\.[^@\s,]+$")


# --------------------------------------------------------------- helpers

def _err(field: str, msg: str) -> ValidationIssue:
    return ValidationIssue(field=field, severity="error", message=msg)


def _warn(field: str, msg: str) -> ValidationIssue:
    return ValidationIssue(field=field, severity="warning", message=msg)


def _check_mandatory(payload: EHConfigPayload, issues: List[ValidationIssue]) -> None:
    base_required: Iterable[Tuple[str, Any]] = [
        ("workflow_nm", payload.workflow_nm),
        ("mapping_nm", payload.mapping_nm),
        ("job_nm", payload.job_nm),
        ("source_schema", payload.source_schema),
        ("source_table", payload.source_table),
        ("target_schema", payload.target_schema),
        ("target_table", payload.target_table),
    ]
    for name, value in base_required:
        if value is None or (isinstance(value, str) and not value.strip()):
            issues.append(_err(name, f"{name} is required"))

    # Conditional based on load_type:
    #   A (Automated)  -> start_time + end_time required
    #   M (History)    -> load_start + load_end required
    if payload.load_type == "A":
        if not payload.start_time:
            issues.append(_err("start_time",
                               "start_time is required for Automated load (load_type=A)"))
        if not payload.end_time:
            issues.append(_err("end_time",
                               "end_time is required for Automated load (load_type=A)"))
    elif payload.load_type == "M":
        if not payload.load_start or not str(payload.load_start).strip():
            issues.append(_err("load_start",
                               "load_start (YYYY-MM-DD) is required for History load (load_type=M)"))
        if not payload.load_end or not str(payload.load_end).strip():
            issues.append(_err("load_end",
                               "load_end (YYYY-MM-DD) is required for History load (load_type=M)"))


def _check_dates(payload: EHConfigPayload, issues: List[ValidationIssue]) -> None:
    # Window dates only required/parsed for History loads
    if payload.load_type == "M":
        try:
            if payload.load_start and payload.load_end:
                ds = datetime.strptime(payload.load_start, "%Y-%m-%d")
                de = datetime.strptime(payload.load_end, "%Y-%m-%d")
                if ds > de:
                    issues.append(_err("load_start", "load_start must be <= load_end"))
        except ValueError:
            issues.append(_err("load_start", "Dates must be in YYYY-MM-DD format"))

    if payload.start_time and payload.end_time and payload.start_time > payload.end_time:
        issues.append(_err("start_time", "start_time must be <= end_time"))


def _check_emails(payload: EHConfigPayload, issues: List[ValidationIssue]) -> None:
    for fld_name, lst in (
        ("email_to", payload.email_to),
        ("email_cc", payload.email_cc),
        ("email_bcc", payload.email_bcc),
    ):
        if not lst:
            continue
        for em in lst:
            if not EMAIL_RE.match(str(em)):
                issues.append(_err(fld_name, f"Invalid email: {em}"))


def _check_retry(payload: EHConfigPayload, issues: List[ValidationIssue]) -> None:
    if payload.retry:
        if payload.retry.retry_no < 0:
            issues.append(_err("retry.retry_no", "retry_no must be >= 0"))
        if payload.retry.backoff_base_seconds < 0:
            issues.append(_err("retry.backoff_base_seconds", "must be >= 0"))
        if payload.retry.backoff_max_seconds < payload.retry.backoff_base_seconds:
            issues.append(_err("retry.backoff_max_seconds", "must be >= backoff_base_seconds"))


def _check_dq_rules(payload: EHConfigPayload, issues: List[ValidationIssue]) -> None:
    for idx, rule in enumerate(payload.dq_rules):
        rule_def = settings.find_rule(rule.rule_id)
        if not rule_def:
            issues.append(_err(f"dq_rules[{idx}].rule_id",
                               f"Unknown rule id: {rule.rule_id}"))
            continue
        for req in rule_def.get("requires", []):
            value: Any = None
            if req == "column":
                # v28 — accept either singular `column` or a non-empty
                # `columns` list. Multi-apply rules (e.g. Not Null) put
                # picks in `columns`; the SQL generator already handles
                # both, the validator should too.
                value = rule.column or rule.columns or None
            elif req == "columns_multi":
                # v28 — accept either plural `columns` or a single `column`.
                value = rule.columns or ([rule.column] if rule.column else None)
            elif req == "values":
                value = rule.values
            elif req == "min":
                value = rule.min
            elif req == "max":
                value = rule.max
            elif req == "length":
                value = rule.length
            elif req == "regex":
                value = rule.regex
            elif req == "expression":
                value = rule.expression
            elif req == "error_code":
                value = rule.error_code
            elif req == "error_msg":
                value = rule.error_msg
            elif req == "ref_schema":
                value = rule.ref_schema
            elif req == "ref_table":
                value = rule.ref_table
            elif req == "ref_column":
                value = rule.ref_column

            if value is None or (isinstance(value, (str, list)) and not value):
                # v28 — friendlier label when either singular or plural form is OK
                _label = req
                if req == "column":
                    _label = "column or columns"
                elif req == "columns_multi":
                    _label = "columns"
                issues.append(_err(
                    f"dq_rules[{idx}].{_label}",
                    f"Rule '{rule_def['label']}' requires '{_label}'",
                ))


# --------------------------------------------------------------- DB lookups

def _query_one(conn, sql: str, params: Dict[str, Any]) -> Optional[Tuple]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def _query_all(conn, sql: str, params: Dict[str, Any]) -> List[Tuple]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def _check_oracle_metadata(payload: EHConfigPayload, issues: List[ValidationIssue]) -> None:
    """Verify schemas/tables/partition keys exist in Oracle. Failures -> warnings."""
    if not settings.feature_toggles.get("enable_oracle_metadata_lookup", True):
        return

    try:
        # validator-routing-v1: route source/target lookups
        _src_conn_name = getattr(payload, "source_connection", None)
        _tgt_conn_name = getattr(payload, "target_connection", None)
        with get_connection(connection=_src_conn_name) as src_conn, \
             get_connection(connection=_tgt_conn_name) as tgt_conn:
            # Source schema/table
            row = _query_one(src_conn,
                "SELECT 1 FROM ALL_TABLES WHERE OWNER = :o AND TABLE_NAME = :t",
                {"o": payload.source_schema.upper(), "t": payload.source_table.upper()})
            if not row:
                issues.append(_warn("source_table",
                                    f"Source table {payload.source_schema}.{payload.source_table} "
                                    f"not visible to current user"))

            # Target schema/table
            row = _query_one(tgt_conn,
                "SELECT 1 FROM ALL_TABLES WHERE OWNER = :o AND TABLE_NAME = :t",
                {"o": payload.target_schema.upper(), "t": payload.target_table.upper()})
            if not row:
                issues.append(_warn("target_table",
                                    f"Target table {payload.target_schema}.{payload.target_table} "
                                    f"not visible to current user"))

            # Partition key column existence
            row = _query_one(tgt_conn,
                "SELECT 1 FROM ALL_TAB_COLUMNS "
                "WHERE OWNER=:o AND TABLE_NAME=:t AND COLUMN_NAME=:c",
                {"o": payload.target_schema.upper(),
                 "t": payload.target_table.upper(),
                 "c": payload.partition_key.upper()})
            if not row:
                issues.append(_warn("partition_key",
                                    f"Partition key '{payload.partition_key}' not found "
                                    f"on {payload.target_schema}.{payload.target_table}"))

            # DQ-rule columns existence on source table
            cols = [c[0] for c in _query_all(src_conn,
                "SELECT COLUMN_NAME FROM ALL_TAB_COLUMNS WHERE OWNER=:o AND TABLE_NAME=:t",
                {"o": payload.source_schema.upper(), "t": payload.source_table.upper()})]
            cols_set = {c.upper() for c in cols}

            for idx, rule in enumerate(payload.dq_rules):
                referenced: List[str] = []
                if rule.column:
                    referenced.append(rule.column)
                if rule.columns:
                    referenced.extend(rule.columns)
                for col in referenced:
                    if col.upper() not in cols_set and cols_set:
                        issues.append(_warn(f"dq_rules[{idx}]",
                                            f"Column '{col}' not found on "
                                            f"{payload.source_schema}.{payload.source_table}"))
    except Exception as exc:                         # noqa: BLE001
        log.warning("Oracle metadata lookup skipped: %s", exc)
        issues.append(_warn("oracle", f"Metadata check skipped: {exc}"))


def _check_workflow_uniqueness(payload: EHConfigPayload, *, is_update: bool,
                               issues: List[ValidationIssue]) -> None:
    tt = settings.target_table
    sql = (f"SELECT 1 FROM {tt['schema']}.{tt['table']} "
           f"WHERE WORKFLOW_NM=:w AND MAPPING_NM=:m AND JOB_NM=:j")
    try:
        # validator-routing-v2: route the uniqueness check via the user's chosen
        # target_connection. repository.get_config already handles per-connection
        # metadata-table routing AND fan-out, so this is correct + robust.
        _uniq_conn_name = getattr(payload, "target_connection", None)
        try:
            from . import repository as _uniq_repo
            row = _uniq_repo.get_config(
                payload.workflow_nm, payload.mapping_nm, payload.job_nm,
                connection=_uniq_conn_name,
            )
        except Exception as _uniq_exc:                       # noqa: BLE001
            log.warning("Uniqueness check (repository) failed: %s", _uniq_exc)
            row = None
        if row and not is_update:
            issues.append(_err(
                "workflow_nm",
                f"A configuration with same WORKFLOW_NM/MAPPING_NM/JOB_NM "
                f"already exists. Use Update instead."
            ))
        if not row and is_update:
            issues.append(_err(
                "workflow_nm",
                "No configuration found to update for the given key."
            ))
    except Exception as exc:                         # noqa: BLE001
        log.warning("Uniqueness check skipped: %s", exc)


# --------------------------------------------------------------- Oracle identifier rules

# Cox EH metadata table CHARTER.INFA_PROCESS_METADATA_CFG declares
# identity columns as VARCHAR2(200 BYTE). Source/target tables and
# schemas live inside CONFIG_JSON (no column-level constraint).
# So 200 is the operational cap. (oracle-200-v1)
_ORACLE_MAX_IDENTIFIER = 200  # oracle-200-v1: VARCHAR2(200) in CHARTER.INFA_PROCESS_METADATA_CFG
_ORACLE_IDENT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_$#]*$")
_ORACLE_RESERVED = {
    "ACCESS", "ADD", "ALL", "ALTER", "AND", "ANY", "AS", "ASC", "AUDIT",
    "BETWEEN", "BY", "CHAR", "CHECK", "CLUSTER", "COLUMN", "COMMENT",
    "COMPRESS", "CONNECT", "CREATE", "CURRENT", "DATE", "DECIMAL",
    "DEFAULT", "DELETE", "DESC", "DISTINCT", "DROP", "ELSE", "EXCLUSIVE",
    "EXISTS", "FILE", "FLOAT", "FOR", "FROM", "GRANT", "GROUP", "HAVING",
    "IDENTIFIED", "IMMEDIATE", "IN", "INCREMENT", "INDEX", "INITIAL",
    "INSERT", "INTEGER", "INTERSECT", "INTO", "IS", "LEVEL", "LIKE",
    "LOCK", "LONG", "MAXEXTENTS", "MINUS", "MLSLABEL", "MODE", "MODIFY",
    "NOAUDIT", "NOCOMPRESS", "NOT", "NOWAIT", "NULL", "NUMBER", "OF",
    "OFFLINE", "ON", "ONLINE", "OPTION", "OR", "ORDER", "PCTFREE",
    "PRIOR", "PRIVILEGES", "PUBLIC", "RAW", "RENAME", "RESOURCE",
    "REVOKE", "ROW", "ROWID", "ROWNUM", "ROWS", "SELECT", "SESSION",
    "SET", "SHARE", "SIZE", "SMALLINT", "START", "SUCCESSFUL", "SYNONYM",
    "SYSDATE", "TABLE", "THEN", "TO", "TRIGGER", "UID", "UNION", "UNIQUE",
    "UPDATE", "USER", "VALIDATE", "VALUES", "VARCHAR", "VARCHAR2",
    "VIEW", "WHENEVER", "WHERE", "WITH",
}


def _check_oracle_identifiers(payload: EHConfigPayload,
                              issues: List[ValidationIssue]) -> None:
    """
    Enforce Oracle 11g identifier rules on every name the framework will
    eventually create or reference:

      • Maximum 200 characters
      • Starts with a letter (A-Z)
      • Only A-Z, 0-9, _, $, # allowed
      • Not a reserved Oracle keyword (warning only)
    """
    fields = [
        ("workflow_nm",   payload.workflow_nm,   "Workflow Name"),
        ("mapping_nm",    payload.mapping_nm,    "Mapping Name"),
        ("job_nm",        payload.job_nm,        "Job Name"),
        ("source_schema", payload.source_schema, "Source Schema"),
        ("source_table",  payload.source_table,  "Source Table"),
        ("target_schema", payload.target_schema, "Target Schema"),
        ("target_table",  payload.target_table,  "Target Table"),
        ("error_table",   payload.error_table,   "Error Table"),
        ("partition_key", payload.partition_key, "Partition Key"),
    ]
    for field, value, label in fields:
        if not value:
            continue
        v = str(value).strip()
        if len(v) > _ORACLE_MAX_IDENTIFIER:
            issues.append(_err(
                field,
                f"{label} '{v}' is {len(v)} chars — exceeds Oracle "
                f"limit of {_ORACLE_MAX_IDENTIFIER} characters."
            ))
        # Schemas can be anything the DBA created; only enforce char rules
        # on names this app would generate or reference syntactically.
        if field in ("workflow_nm", "mapping_nm", "job_nm",
                     "source_table", "target_table",
                     "error_table", "partition_key"):
            if not _ORACLE_IDENT_RE.match(v):
                issues.append(_err(
                    field,
                    f"{label} '{v}' is not a valid Oracle identifier "
                    f"(must start with a letter, use only A-Z, 0-9, _, $, #)."
                ))
            if v.upper() in _ORACLE_RESERVED:
                issues.append(_warn(
                    field,
                    f"{label} '{v}' is an Oracle reserved word — quote it "
                    f"or rename to avoid syntax errors."
                ))

    # ERR_<target_table> is auto-generated; check the combined length too
    if payload.target_table and not payload.error_table:
        derived = f"ERR_{payload.target_table}"
        if len(derived) > _ORACLE_MAX_IDENTIFIER:
            issues.append(_err(
                "error_table",
                f"Auto-derived error table '{derived}' is {len(derived)} chars — "
                f"exceeds Oracle limit of {_ORACLE_MAX_IDENTIFIER}. "
                f"Provide a shorter Error Table override."
            ))


# --------------------------------------------------------------- partition / window sanity

def _check_window(payload: EHConfigPayload, issues: List[ValidationIssue]) -> None:
    """Catch suspicious load windows: too wide for daily, too tight for backfills."""
    if payload.load_type != "M":
        return
    if not (payload.load_start and payload.load_end):
        return
    try:
        ds = datetime.strptime(payload.load_start, "%Y-%m-%d")
        de = datetime.strptime(payload.load_end,   "%Y-%m-%d")
    except ValueError:
        return                              # already flagged by _check_dates
    span = (de - ds).days + 1
    gran = (payload.granularity or "daily").lower()
    if gran == "daily" and span > 366:
        issues.append(_warn(
            "load_end",
            f"History window is {span} days — that's > 1 year for a daily load. "
            f"Confirm this is intentional (consider chunking into smaller runs)."
        ))
    if gran == "hourly" and span > 31:
        issues.append(_warn(
            "load_end",
            f"Hourly granularity over {span} days will fan out to "
            f"{span * 24}+ partitions — confirm intent."
        ))


# --------------------------------------------------------------- name-prefix sanity

def _check_naming_consistency(payload: EHConfigPayload,
                              issues: List[ValidationIssue]) -> None:
    """Soft conventions (warnings) — workflows tend to start with WF_ etc."""
    conventions = [
        ("workflow_nm", payload.workflow_nm, ("WF_", "WORKFLOW_")),
        ("mapping_nm",  payload.mapping_nm,  ("M_", "MAP_", "MAPPING_")),
        ("job_nm",      payload.job_nm,      ("J_", "JOB_")),
    ]
    for field, value, prefixes in conventions:
        if not value:
            continue
        if not any(value.upper().startswith(p) for p in prefixes):
            issues.append(_warn(
                field,
                f"By convention {field} usually starts with one of "
                f"{', '.join(prefixes)} — got '{value}'."
            ))


# --------------------------------------------------------------- main entry

def validate_payload(payload: EHConfigPayload, *, is_update: bool = False) -> ValidationResult:
    issues: List[ValidationIssue] = []
    _check_mandatory(payload, issues)
    _check_dates(payload, issues)
    _check_emails(payload, issues)
    _check_retry(payload, issues)
    _check_dq_rules(payload, issues)
    _check_oracle_identifiers(payload, issues)
    _check_window(payload, issues)
    _check_naming_consistency(payload, issues)

    if settings.feature_toggles.get("strict_validation", True):
        _check_oracle_metadata(payload, issues)
        _check_workflow_uniqueness(payload, is_update=is_update, issues=issues)

    is_valid = not any(i.severity == "error" for i in issues)
    return ValidationResult(is_valid=is_valid, issues=issues)
