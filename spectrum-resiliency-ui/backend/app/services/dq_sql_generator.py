"""
Dynamic DQ SQL Generator.

Given a list of user-built rules (from the rule builder UI) plus source/target
metadata, build an Oracle SQL exactly matching the pattern observed in the
existing CHARTER.INFA_PROCESS_METADATA_CFG records. Pattern:

    SELECT <alias_dq>.*,
           CASE WHEN <alias_dq>.ERROR_CODE IS NOT NULL THEN 'F' ELSE 'S' END AS DQ_STATUS
    FROM (
        SELECT <src>.*,
               NULLIF(TRIM(BOTH '|' FROM (
                  (CASE WHEN <check> THEN '<code>|' END)
                  || (CASE WHEN <check> THEN '<code>|' END)
                  ...
               )), '') AS ERROR_CODE,
               NULLIF(TRIM(BOTH '|' FROM (
                  (CASE WHEN <check> THEN '<msg>|' END)
                  ...
               )), '') AS ERROR_MSG
        FROM <source_schema>.<source_table> <src>
        WHERE <src>.SNAPSHOT_DT >= :window_start
          AND <src>.SNAPSHOT_DT <  :window_end
    ) <alias_dq>
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from ..config import settings


# --------------------------------------------------------------- helpers

def _fq(schema: Optional[str], table: str) -> str:
    """SCHEMA.TABLE, or bare TABLE when the legacy SQL had no schema."""
    return f"{schema.upper()}.{table.upper()}" if schema else table.upper()

def _safe_alias(name: str) -> str:
    """Generate a 2-3 char outer alias from the source table name (e.g. ACCOUNT_INT -> AI)."""
    parts = re.findall(r"[A-Z]+", name.upper())
    if not parts:
        return "T"
    return "".join(p[0] for p in parts)[:3] or "T"


def _values_token(values: List[Any]) -> str:
    """Build short token like '0_1' from value list."""
    return "_".join(str(v) for v in values)


def _columns_token(columns: List[str]) -> str:
    """Build a DUP_ token like 'SITEID_ACCOUNTNBR' from a column list (sample-style)."""
    return "_".join(c.replace("_", "") for c in columns)


def _qualified_columns(alias: str, columns: List[str]) -> str:
    return ", ".join(f"{alias}.{c.upper()}" for c in columns)


def _format_values_for_sql(values: List[Any]) -> str:
    """Render values list as SQL-safe IN list."""
    out: List[str] = []
    for v in values:
        if isinstance(v, (int, float)):
            out.append(str(v))
        else:
            sv = str(v).replace("'", "''")
            out.append(f"'{sv}'")
    return ", ".join(out)


# --------------------------------------------------------------- per-rule builder

def _render_rule(rule: Dict[str, Any], rule_def: Dict[str, Any], alias: str) -> Tuple[str, str, str]:
    """
    Returns (sql_predicate, error_code_string, error_msg_string).
    Each is a raw string suitable for direct inclusion in a CASE WHEN clause.
    """
    rule_id = rule_def["id"]
    column = (rule.get("column") or "").upper()
    columns = [c.upper() for c in (rule.get("columns") or [])]
    values = rule.get("values") or []
    values_sql = _format_values_for_sql(values) if values else ""
    values_tok = _values_token(values) if values else ""
    col_tok = _columns_token(columns) if columns else column

    # Replacement context.
    ctx = {
        "alias": alias,
        "column": column,
        "column_b": (rule.get("column_b") or "").upper(),
        "columns": ", ".join(columns) if columns else column,
        "columns_qualified": _qualified_columns(alias, columns) if columns else f"{alias}.{column}",
        "values": values_sql,
        "values_token": values_tok,
        "values_tok": values_tok,
        "col_token": col_tok,
        "min": rule.get("min"),
        "max": rule.get("max"),
        "length": rule.get("length"),
        "precision": rule.get("precision"),
        "scale": rule.get("scale"),
        "min_date": rule.get("min_date") or "1900-01-01",
        "max_date": rule.get("max_date") or "9999-12-31",
        "regex": (rule.get("regex") or "").replace("'", "''"),
        "expression": rule.get("expression") or "",
        "error_code": rule.get("error_code") or "",
        "error_msg": (rule.get("error_msg") or "").replace("'", "''"),
        "ref_schema": (rule.get("ref_schema") or "").upper(),
        "ref_table": (rule.get("ref_table") or "").upper(),
        "ref_column": (rule.get("ref_column") or "").upper(),
    }

    # format_map with a forgiving dict: a template placeholder the context
    # does not know (e.g. a rule added to the YAML with a new param) renders
    # as the rule's own value or "" instead of raising KeyError.
    fm = _SafeCtx({**{k: v for k, v in rule.items() if isinstance(v, (str, int, float))}, **ctx})
    sql_pred = rule_def["sql_check"].format_map(fm)
    code_str = rule_def["error_code"].format_map(fm)
    msg_str = rule_def["error_msg"].format_map(fm)
    return sql_pred, code_str, msg_str


class _SafeCtx(dict):
    def __missing__(self, key):
        return ""


# --------------------------------------------------------------- main API

def _resolve_auto_rule(rule: Dict[str, Any],
                       target_columns: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """
    Resolve a DATATYPE_AUTO rule against the target table's column metadata,
    returning a regular rule dict whose `rule_id` is the actual datatype check
    to apply. Falls back to DATATYPE_LENGTH_FIT for unknown types.

    target_columns is keyed by upper-case column name and each value is the
    dict returned by oracle_metadata.get_columns():
        {"data_type": "NUMBER", "data_length": ..., "data_precision": 10,
         "data_scale": 2, ...}
    """
    cols = rule.get("columns") or ([rule["column"]] if rule.get("column") else [])
    if not cols:
        return {**rule, "rule_id": "DATATYPE_LENGTH_FIT"}   # nothing to resolve to

    # All columns in a multi-apply rule are treated independently downstream,
    # so resolution per individual column happens at expansion time.
    # Here we just attach a hint for the expander: target_columns_meta map.
    return {**rule, "_target_meta": target_columns}


def _datatype_for_target(col_meta: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    """Pick the right datatype rule + extra params based on a target column's type."""
    dtype = (col_meta.get("data_type") or "").upper()
    extra: Dict[str, Any] = {}

    if dtype in ("NUMBER", "FLOAT", "BINARY_FLOAT", "BINARY_DOUBLE"):
        prec = col_meta.get("data_precision")
        scale = col_meta.get("data_scale") or 0
        if prec:
            extra = {"precision": prec, "scale": scale}
            return "DATATYPE_PRECISION_FIT", extra
        return "DATATYPE_DECIMAL_CHECK", extra

    if dtype in ("INTEGER", "INT", "SMALLINT"):
        return "DATATYPE_INTEGER_CHECK", extra

    if dtype == "DATE":
        return "DATATYPE_DATE_CHECK", extra

    if dtype.startswith("TIMESTAMP"):
        return "DATATYPE_TIMESTAMP_CHECK", extra

    if dtype in ("VARCHAR2", "VARCHAR", "NVARCHAR2", "NVARCHAR"):
        length = col_meta.get("data_length")
        if length:
            extra = {"length": length}
        return "DATATYPE_LENGTH_FIT", extra

    if dtype in ("CHAR", "NCHAR"):
        length = col_meta.get("data_length")
        if length:
            extra = {"length": length}
        return "DATATYPE_CHAR_FIT", extra

    if dtype in ("CLOB", "NCLOB"):
        return "DATATYPE_CLOB_SIZE_CHECK", {"max": 1_000_000}

    if dtype == "RAW" or dtype == "BLOB":
        return "DATATYPE_RAW_HEX_CHECK", extra

    if "INTERVAL DAY" in dtype:
        return "DATATYPE_INTERVAL_DAY_CHECK", extra
    if "INTERVAL YEAR" in dtype:
        return "DATATYPE_INTERVAL_YEAR_CHECK", extra

    # Unknown / proprietary type — fall back to a length check
    return "DATATYPE_LENGTH_FIT", {"length": col_meta.get("data_length") or 4000}


def generate_dq_sql(
    *,
    source_schema: str,
    source_table: str,
    src_alias: str,
    rules: List[Dict[str, Any]],
    window_column: str = "SNAPSHOT_DT",
    outer_alias: str | None = None,
    target_columns: Optional[Dict[str, Dict[str, Any]]] = None,
    extra_where: Optional[str] = None,
    honor_overrides: bool = False,
) -> str:
    """
    Build the full DQ SQL string. Designed to be safe to embed in CONFIG_JSON.dq_sql
    exactly like the existing rows in INFA_PROCESS_METADATA_CFG.

    `target_columns` (optional) is a {COLUMN_NAME: column_meta} map used to
    resolve DATATYPE_AUTO rules into concrete sub-rules at SQL-gen time.
    """
    extra_sql = f" AND {extra_where}" if extra_where else ""
    if not rules:
        # No rules -> trivial DQ SQL that always succeeds.
        return (
            f"SELECT B.*, 'S' AS DQ_STATUS, NULL AS ERROR_CODE, NULL AS ERROR_MSG "
            f"FROM {_fq(source_schema, source_table)} B "
            f"WHERE B.{window_column} >= :window_start AND B.{window_column} < :window_end"
            f"{extra_sql}"
        )

    src = (src_alias or "B").strip().upper()
    outer = (outer_alias or _safe_alias(source_table) + "DQ").upper()

    code_parts: List[str] = []
    msg_parts: List[str] = []

    for rule in rules:
        rule_def = settings.find_rule(rule.get("rule_id", ""))
        if not rule_def:
            continue

        # ---- DATATYPE_AUTO resolution --------------------------------------
        # The meta-rule looks up the target column's declared type and emits
        # the matching concrete check (DATATYPE_PRECISION_FIT for NUMBER(p,s),
        # DATATYPE_DATE_CHECK for DATE, DATATYPE_LENGTH_FIT for VARCHAR2(n),
        # etc.). One AUTO rule on N columns → N independent CASE branches,
        # each pipe-concatenated into ERROR_CODE just like every other rule.
        if rule_def.get("resolves_to_target_type"):
            cols = rule.get("columns") or ([rule["column"]] if rule.get("column") else [])
            tcols = target_columns or {}
            for col in cols:
                col_u = col.upper()
                meta = tcols.get(col_u)
                if not meta:
                    # No metadata → safe fallback: simple length cap @ 4000
                    sub_id, extra = "DATATYPE_LENGTH_FIT", {"length": 4000}
                else:
                    sub_id, extra = _datatype_for_target(meta)
                sub_def = settings.find_rule(sub_id)
                if not sub_def:
                    continue
                synth = {**rule, **extra, "column": col_u, "columns": [],
                         "rule_id": sub_id}
                sql_pred, code_str, msg_str = _render_rule(synth, sub_def, src)
                code_str = code_str.replace("'", "''")
                msg_str  = msg_str.replace("'", "''")
                code_parts.append(f"(CASE WHEN {sql_pred} THEN '{code_str}|' END)")
                msg_parts.append(f"(CASE WHEN {sql_pred} THEN '{msg_str}|' END)")
            continue

        # ---- Multi-column expansion ----------------------------------------
        # If the rule definition is flagged `expand_columns: true` AND the
        # user picked multiple columns, render the rule once per column —
        # each becomes its own (CASE WHEN <pred> THEN '<code>|' END) entry,
        # all of them appended to code_parts/msg_parts so the existing
        # NULLIF(TRIM(BOTH '|' FROM ( … || … )) accumulator pipe-concatenates
        # every failure into ERROR_CODE / ERROR_MSG just like single-column rules.
        cols_for_expand = rule.get("columns") or []
        if rule_def.get("expand_columns") and cols_for_expand:
            for col in cols_for_expand:
                col_u = col.upper()
                # Synthesize a single-column copy of this rule for rendering.
                synth = {**rule, "column": col_u, "columns": []}
                sql_pred, code_str, msg_str = _render_rule(synth, rule_def, src)
                code_str = code_str.replace("'", "''")
                msg_str  = msg_str.replace("'", "''")
                code_parts.append(f"(CASE WHEN {sql_pred} THEN '{code_str}|' END)")
                msg_parts.append(f"(CASE WHEN {sql_pred} THEN '{msg_str}|' END)")
            continue

        # ---- Single-column / set-level rule (unchanged path) ---------------
        sql_pred, code_str, msg_str = _render_rule(rule, rule_def, src)
        # Rules parsed from legacy SQL carry their original code/message;
        # keep them so parse -> regenerate is lossless.
        if honor_overrides or rule.get("_keep_codes"):
            if rule.get("error_code"):
                code_str = rule["error_code"]
            if rule.get("error_msg"):
                msg_str = rule["error_msg"]

        # Escape any single quotes that slipped in.
        code_str = code_str.replace("'", "''")
        msg_str = msg_str.replace("'", "''")

        code_parts.append(f"(CASE WHEN {sql_pred} THEN '{code_str}|' END)")
        msg_parts.append(f"(CASE WHEN {sql_pred} THEN '{msg_str}|' END)")

    error_code_expr = "NULLIF(TRIM(BOTH '|' FROM (" + " || ".join(code_parts) + ")), '')"
    error_msg_expr = "NULLIF(TRIM(BOTH '|' FROM (" + " || ".join(msg_parts) + ")), '')"

    sql = (
        f"SELECT {outer}.*, "
        f"CASE WHEN {outer}.ERROR_CODE IS NOT NULL THEN 'F' ELSE 'S' END AS DQ_STATUS "
        f"FROM ("
        f"SELECT {src}.*, "
        f"{error_code_expr} AS ERROR_CODE, "
        f"{error_msg_expr} AS ERROR_MSG "
        f"FROM {_fq(source_schema, source_table)} {src} "
        f"WHERE {src}.{window_column} >= :window_start "
        f"AND {src}.{window_column} < :window_end"
        f"{extra_sql}"
        f") {outer}"
    )
    return sql
