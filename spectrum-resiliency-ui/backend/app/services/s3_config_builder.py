"""
Ora2S3 Export Framework — CONFIG_JSON builder.

Takes the minimal S3ConfigPayload and synthesises the full envelope that
matches the production examples. Templating rules are derived from the 8
sample configs supplied during requirements gathering.

  source_table = CHARTER.ACCOUNT  →  table_lower = "account"

Naming conventions:
  output_dir        = /opt/app/Informatica/pc/server/infa_shared/TgtFiles/<table_lower>/
  log_dir           = /opt/app/Informatica/logs/biday1rpt_horizon_wrapper_logs/<table_lower>
  done_file dir     = <output_dir>encrypted
  cx-prod / ct-prod s3_path = per environment, see services/env_defaults.py
                      e.g. PROD s3://cci-edie-charter-integration-prod/data/bi/<table_lower>/<bucket_dir>
  bucket_dir        = "history" if load_type=='M' else "incremental"

File-name patterns:
  load_type=A, daily       →  <table>_daily_{yyyymmdd}.txt
  load_type=M, daily       →  <table>_daily_hist_{yyyymmdd}.txt           ← single-date history
  load_type=M, monthly     →  <table>_daily_hist_{yyyymmdd_start}_{yyyymmdd_end}.txt   ← date-range history
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from ..schemas.s3_schemas import S3ConfigPayload, S3SelectColumn
from . import env_defaults


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _split_table(fully_qualified: str) -> Tuple[str, str]:
    """`CHARTER.ACCOUNT`  →  ('CHARTER', 'ACCOUNT'). Defaults schema to CHARTER."""
    parts = fully_qualified.strip().split(".")
    if len(parts) == 1:
        return ("CHARTER", parts[0].upper())
    return (parts[0].upper(), parts[1].upper())


def _table_short(fully_qualified: str) -> str:
    """Lower-case bare table name — used in directory + S3 path templates."""
    _, t = _split_table(fully_qualified)
    return t.lower()


def _file_name_template(p: S3ConfigPayload) -> str:
    """Pick the right pattern based on (load_type, granularity)."""
    short = _table_short(p.source_table)
    if p.load_type == "M" and p.granularity == "monthly":
        # Date-range filename for monthly history loads
        return f"{short}_daily_hist_{{yyyymmdd_start}}_{{yyyymmdd_end}}.txt"
    if p.load_type == "M":
        # Single-date filename for daily history loads
        return f"{short}_daily_hist_{{yyyymmdd}}.txt"
    # Auto-incremental — always single-date
    return f"{short}_daily_{{yyyymmdd}}.txt"


def _bucket_dir(load_type: str) -> str:
    return "history" if load_type == "M" else "incremental"


def _default_destinations(p: S3ConfigPayload, env: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Default cx-prod + ct-prod pair for the selected environment.
    Path template: s3://<bucket>/data/bi[/<env>]/<table_lower>/<incremental|history>
    """
    short = _table_short(p.source_table)
    return [
        {
            "name":            "cx-prod",
            "s3_path":         env_defaults.s3_path(env, "cx-prod", short, p.load_type),
            "key_template":    "snapshot_dt={yyyymmdd}/{filename}",
            "exists_behavior": env_defaults.DEFAULT_EXISTS_BEHAVIOR,
            "aws_profile":     "cx-prod",
            "upload_variant":  "COMPRESSED",
        },
        {
            "name":            "ct-prod",
            "s3_path":         env_defaults.s3_path(env, "ct-prod", short, p.load_type),
            "key_template":    "snapshot_dt={yyyymmdd}/{filename}",
            "exists_behavior": env_defaults.DEFAULT_EXISTS_BEHAVIOR,
            "aws_profile":     "ct-prod",
            "upload_variant":  "COMPRESSED_ENCRYPTED",
        },
    ]


def _default_purge_rules(p: S3ConfigPayload) -> List[Dict[str, Any]]:
    """Always-five rule set; older_than_days is configurable."""
    short = _table_short(p.source_table)
    base = "/opt/app/Informatica/pc/server/infa_shared/TgtFiles"
    log_base = "/opt/app/Informatica/logs/biday1rpt_horizon_wrapper_logs"
    days = p.purge_older_than_days
    return [
        {"path": f"{base}/{short}/encrypted",
         "include_globs": ["*.gpg", "*.done"], "older_than_days": days},
        {"path": f"{base}/{short}/compressed",
         "include_globs": ["*.gz", "*.done"],  "older_than_days": days},
        {"path": f"{base}/{short}/extract",
         "include_globs": ["*.txt", "*.done"], "older_than_days": days},
        {"path": f"{log_base}/{short}",
         "include_globs": ["*.log"], "older_than_days": days},
        {"path": f"{log_base}/bi_wrapper",
         "include_globs": ["*.log"], "older_than_days": days},
    ]


def _encryption_block(p: S3ConfigPayload, env: Optional[str]) -> Dict[str, Any]:
    """Encryption off => no key settings unless the caller set them; on => the environment's defaults."""
    if not p.encryption_enabled:
        out: Dict[str, Any] = {"enabled": False, "type": "gpg"}
        for k, v in (("gpg_bin", p.gpg_bin), ("recipient", p.gpg_recipient), ("gpg_home", p.gpg_home)):
            if v:
                out[k] = v
        return out
    d = env_defaults.gpg_defaults(env)
    return {"enabled": True, "type": "gpg",
            "gpg_bin": p.gpg_bin or d["gpg_bin"],
            "recipient": p.gpg_recipient or d["recipient"],
            "gpg_home": p.gpg_home or d["gpg_home"]}


def _select_list_to_dict(cols: List[S3SelectColumn]) -> List[Dict[str, str]]:
    """Strip internal hints — only persist {expr, alias} in CONFIG_JSON."""
    return [{"expr": c.expr, "alias": c.alias} for c in cols]


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def build_s3_config_json(p: S3ConfigPayload,
                         inferred_select_list: Optional[List[S3SelectColumn]] = None,
                         env: Optional[str] = None,
                         ) -> Dict[str, Any]:
    """
    Assemble the full CONFIG_JSON envelope. Identical shape to the 8 sample
    configs in production.
    """
    schema, table = _split_table(p.source_table)
    short  = _table_short(p.source_table)

    # Pick the select list (caller-provided > inferred at build > error)
    select_list = p.select_list or inferred_select_list
    if not select_list:
        # Last-resort fallback — let the workflow run without explicit columns
        # (Oracle will use SELECT * effectively via the absence of select_list).
        select_list_dict: List[Dict[str, str]] = []
    else:
        select_list_dict = _select_list_to_dict(select_list)

    # File / done-file output paths — templatable
    output_dir       = p.output_dir or f"/opt/app/Informatica/pc/server/infa_shared/TgtFiles/{short}/"
    file_name_tpl    = p.file_name_template or _file_name_template(p)
    done_name_tpl    = p.done_file_name_template or f"{file_name_tpl}.done"
    done_output_dir  = p.done_file_output_dir or f"{output_dir.rstrip('/')}/encrypted"
    log_dir          = p.log_dir or f"/opt/app/Informatica/logs/biday1rpt_horizon_wrapper_logs/{short}"

    # Destinations: defaults + any user override list
    if p.destinations and not p.destinations_use_defaults:
        destinations = [d.model_dump() for d in p.destinations]
    else:
        destinations = _default_destinations(p, env)
        if p.destinations:                                 # extras to append
            destinations.extend(d.model_dump() for d in p.destinations)

    table_to_s3_config: Dict[str, Any] = {
        "load": {
            "type":          p.load_type,
            "manual_stage":  "ALL_STAGES",
            "granularity":   p.granularity,
            "start":         p.load_start,
            "end":           p.load_end,
        },
        "source": {
            "table":            f"{schema}.{table}",
            "watermark_column": p.watermark_column,
            "fetch_size":       p.fetch_size,
            **({"extra_where": p.extra_where} if p.extra_where else {}),
            "select_list":      select_list_dict,
        },
        "file": {
            "output_dir":    output_dir,
            "name_template": file_name_tpl,
            "format": {
                "delimiter":   p.file_format_delimiter,
                "header":      p.file_format_header,
                "null_value":  p.file_format_null,
                "quoting":     p.file_format_quoting,
                "quotechar":   "\"",
                "escapechar":  "\\",
                "encoding":    "utf-8",
                "line_ending": "\n",
            },
            "split": {
                "enabled":                 p.file_split_enabled,
                "size":                    p.file_split_size,
                "include_header_in_parts": True,
                "first_part_ind":          True,
            },
        },
        "compression": {
            "enabled": p.compression_enabled,
            "type":    "gzip",
        },
        "encryption": _encryption_block(p, env),
        "aws_creds": {
            "file_path": p.aws_creds_path,
        },
        "done_file": {
            "enabled":       True,
            "name_template": done_name_tpl,
            "output_dir":    done_output_dir,
            "upload": {
                "enabled":         True,
                "key_template":    "snapshot_dt={yyyymmdd}/{filename}",
                "exists_behavior": "overwrite",
            },
        },
        "target": {
            "execution_type":            "sequence",
            "audit_targetname_template": "{dest}:{filename}",
            "destinations":              destinations,
        },
        "runtime": {
            "log_dir":                log_dir,
            "log_file_name_template": p.log_file_name_template,
            "lock_dir":               log_dir,
            "on_error":               p.on_error,
        },
        "retry_policy": {
            "max_retries":      p.retry_max,
            "backoff_base_sec": p.retry_backoff_base,
            "backoff_max_sec":  p.retry_backoff_max,
        },
    }

    return {
        "mode":                 "TABLE_TO_S3",
        "table_to_s3_config":   table_to_s3_config,
        "purge": {
            "enabled":    p.purge_enabled,
            "when":       p.purge_when,
            "rules":      _default_purge_rules(p),
        },
    }
