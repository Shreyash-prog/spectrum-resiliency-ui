"""
CONFIG_JSON Builder.

Translates a minimal EHConfigPayload into the full nested CONFIG_JSON
structure stored in CHARTER.INFA_PROCESS_METADATA_CFG.CONFIG_JSON.

All sensible defaults come from backend/config/dropdowns.yaml (`defaults`)
and email_defaults.yaml so the UI only requires the truly variable fields.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from ..config import settings
from ..schemas.eh_schemas import EHConfigPayload
from .dq_sql_generator import generate_dq_sql


def _logging_dirs(target_table: str) -> Dict[str, str]:
    base = settings.defaults.get(
        "logging_base_dir",
        "/opt/app/Informatica/logs/biday1rpt_horizon_wrapper_logs",
    )
    sub = re.sub(r"_INT$", "", target_table.lower())
    sub = re.sub(r"[^a-z0-9_]", "_", sub)
    return {
        "logging": {"log_dir": f"{base}/{sub}"},
        "lock": {"lock_dir": f"{base}/{sub}"},
    }


def _email_block(payload: EHConfigPayload) -> Dict[str, str]:
    defaults = settings.email_defaults or {}
    to_list = payload.email_to or defaults.get("to", [])
    cc_list = payload.email_cc or defaults.get("cc", [])
    bcc_list = payload.email_bcc or defaults.get("bcc", [])
    return {
        "to": ",".join([str(e) for e in to_list]),
        "cc": ", ".join([str(e) for e in cc_list]),
        "bcc": ", ".join([str(e) for e in bcc_list]),
    }


def _retry_block(payload: EHConfigPayload) -> Dict[str, Any]:
    """Retry block in the keys the EH framework actually reads.

    retry-keys-fix-v1: the framework reads backoff_base_seconds /
    backoff_max_seconds (see parse_runtime); the old retry_interval_seconds /
    retry_duration_seconds keys were silently ignored.
    """
    defaults = settings.defaults.get("retry", {})
    src = payload.retry.model_dump() if payload.retry else {}
    return {
        "retry_no": src.get("retry_no", defaults.get("retry_no", 3)),
        "backoff_base_seconds": src.get("backoff_base_seconds", defaults.get("backoff_base_seconds", 2)),
        "backoff_max_seconds": src.get("backoff_max_seconds", defaults.get("backoff_max_seconds", 30)),
        "retryable_oracle_errors": src.get("retryable_oracle_errors") or defaults.get(
            "retryable_oracle_errors", [54, 60, 4021, 4068, 3135, 12541, 12514]
        ),
    }


def build_config_json(payload: EHConfigPayload) -> Dict[str, Any]:
    """Build the CONFIG_JSON dict that goes into the CLOB column."""
    defaults = settings.defaults

    sp_load_defaults = defaults.get("sp_load", {})
    dq_alert_defaults = defaults.get("dq_alert", {})
    newrelic_defaults = defaults.get("newrelic", {})

    err_schema = payload.error_schema or payload.target_schema
    err_table = payload.error_table or f"ERR_{payload.target_table.upper().replace('_INT', '')}"

    # ---- Generate DQ SQL ----
    # If any rule is DATATYPE_AUTO, fetch the target table's columns so the
    # generator can resolve to the right per-type sub-rule. The fetch happens
    # ONLY when needed — most configs skip this entirely. Re-resolution at
    # every save means the SQL adapts automatically when the target schema
    # changes upstream.
    target_columns_meta: Optional[Dict[str, Dict[str, Any]]] = None
    rules_dump = [r.model_dump() for r in payload.dq_rules]
    has_auto = any(r.get("rule_id") == "DATATYPE_AUTO" for r in rules_dump)
    if has_auto:
        try:
            from . import oracle_metadata
            cols = oracle_metadata.get_columns(
                payload.target_schema,
                payload.target_table,
                connection=getattr(payload, "target_connection", None),
            )
            target_columns_meta = {c["column_name"].upper(): c for c in cols}
        except Exception:                              # noqa: BLE001
            target_columns_meta = {}                   # generator falls back

    dq_sql = generate_dq_sql(
        source_schema=payload.source_schema,
        source_table=payload.source_table,
        src_alias=payload.src_alias,
        rules=rules_dump,
        target_columns=target_columns_meta,
        # The form's Partition Key drives the time-window predicate on the
        # source. Defaults to SNAPSHOT_DT if user left it blank, but for
        # tables partitioned on EFFECTIVE_DT, EVENT_TS, etc. the user's
        # choice now flows through to the WHERE clause.
        window_column=(payload.partition_key or "SNAPSHOT_DT").upper(),
    )

    log_dirs = _logging_dirs(payload.target_table)

    cfg: Dict[str, Any] = {
        "load": {
            "type": payload.load_type,
            "granularity": payload.granularity,
            "timezone": payload.timezone,
            "start": payload.load_start,
            "end": payload.load_end,
        },
        "source": {
            "schema":     payload.source_schema.upper(),
            "table":      payload.source_table.upper(),
            "system":     payload.source_system,
            "connection": (payload.source_connection or "").upper() or None,
        },
        "target": {
            "schema":                  payload.target_schema.upper(),
            "table":                   payload.target_table.upper(),
            "partition_key":           payload.partition_key,
            "partition_mode":          payload.partition_mode,
            "partition_name_template": payload.partition_name_template,
            "connection":              (payload.target_connection or "").upper() or None,
        },
        "error": {
            "schema": err_schema.upper(),
            "table": err_table.upper(),
        },
        "sp_load": {
            "mode": payload.sp_load_mode or sp_load_defaults.get("mode", "BULK"),
            "chunk_size": payload.chunk_size or sp_load_defaults.get("chunk_size", 1_000_000),
            "parallel_level": payload.parallel_level or sp_load_defaults.get("parallel_level", 8),
            "src_alias": payload.src_alias or sp_load_defaults.get("src_alias", "a"),
        },
        "retry": _retry_block(payload),
        "logging": log_dirs["logging"],
        "lock": log_dirs["lock"],
        "newrelic": {"enabled": bool(newrelic_defaults.get("enabled", True))},
        "dq_alert": {
            "enabled": bool(dq_alert_defaults.get("enabled", True)),
            "send_records": dq_alert_defaults.get("send_records", "N"),
            "error_code": dq_alert_defaults.get("error_code", "Y"),
            "subject_prefix": dq_alert_defaults.get(
                "subject_prefix", "Horizon - B1 Day1 Reporting - EH Alert"
            ),
        },
        "email": _email_block(payload),
        "dq_sql": dq_sql,
        # Round-trip metadata: lets the Update page re-populate the DQ Rule
        # Builder with the structured rules instead of just the SQL.
        "dq_rules_meta": [r.model_dump(exclude_none=True) for r in payload.dq_rules],
    }

    # ---- Apply auto-detected extra fields at their dotted paths ----------
    # The introspector exposes paths like "compliance.classification" or
    # "retention.days"; the form writes back into payload.extra under those
    # same keys, and we walk them into the right nested dict here so the
    # framework keeps seeing a normal CONFIG_JSON tree.
    if payload.extra:
        for path, value in payload.extra.items():
            if value in (None, "", [], {}):
                continue
            _set_dotted(cfg, path, value)

    return cfg


def _set_dotted(target: Dict[str, Any], path: str, value: Any) -> None:
    """Write `value` into `target` at the dotted path, creating dicts as needed."""
    parts = [p for p in path.split(".") if p]
    if not parts:
        return
    cursor: Any = target
    for p in parts[:-1]:
        nxt = cursor.get(p) if isinstance(cursor, dict) else None
        if not isinstance(nxt, dict):
            nxt = {}
            cursor[p] = nxt
        cursor = nxt
    cursor[parts[-1]] = value
