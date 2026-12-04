"""
Ora2S3 — extract a minimal S3ConfigPayload from a stored CONFIG_JSON.

When the Update form loads an existing config, it needs to undo the
expansion that s3_config_builder did on Create:

  - Pull workflow/mapping/job + identity from the row's flat columns
  - Pull source / load / file from the table_to_s3_config envelope
  - DON'T blank user overrides: if the saved output_dir / file_name_template
    differs from what the builder would have generated, surface it as an
    explicit field on the payload so it stays the same on round-trip.

The result is a dict matching S3ConfigPayload's shape (not the model itself
— the router wraps it).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def _short_table(fq_table: str) -> str:
    parts = (fq_table or "").split(".")
    return parts[-1].lower() if parts else ""


def _expected_file_template(load_type: str, granularity: str, short: str) -> str:
    """Mirrors s3_config_builder._file_name_template — for diff detection."""
    if load_type == "M" and granularity == "monthly":
        return f"{short}_daily_hist_{{yyyymmdd_start}}_{{yyyymmdd_end}}.txt"
    if load_type == "M":
        return f"{short}_daily_hist_{{yyyymmdd}}.txt"
    return f"{short}_daily_{{yyyymmdd}}.txt"


def _expected_output_dir(short: str) -> str:
    return f"/opt/app/Informatica/pc/server/infa_shared/TgtFiles/{short}/"


def _expected_log_dir(short: str) -> str:
    return f"/opt/app/Informatica/logs/biday1rpt_horizon_wrapper_logs/{short}"


def _is_default_destinations(dests: List[Dict[str, Any]],
                             load_type: str, short: str) -> bool:
    """True if dests look like the auto-templated cx-prod + ct-prod pair."""
    if not dests or len(dests) != 2:
        return False
    from . import env_defaults
    names = {d.get("name") for d in dests}
    paths = {d.get("s3_path") for d in dests}
    # the pair is "default" when it matches the auto-templated pair of ANY environment
    return names == {"cx-prod", "ct-prod"} and any(
        env_defaults.s3_path(e, "cx-prod", short, load_type) in paths
        and env_defaults.s3_path(e, "ct-prod", short, load_type) in paths
        for e in env_defaults.ENVS)


def extract_s3_payload(row: Dict[str, Any]) -> Dict[str, Any]:
    """
    `row` is what repository.get_config returned — a dict with workflow_nm,
    mapping_nm, job_nm, subject_area, is_active, start_time, end_time, and
    config_json (a parsed dict).

    Returns a dict that can be fed straight back into S3ConfigPayload.
    """
    cfg = row.get("config_json") or {}
    if not isinstance(cfg, dict):
        cfg = {}
    ts  = (cfg.get("table_to_s3_config") or {}) if isinstance(cfg, dict) else {}

    src    = ts.get("source")    or {}
    load   = ts.get("load")      or {}
    fileg  = ts.get("file")      or {}
    fmt    = fileg.get("format") or {}
    split  = fileg.get("split")  or {}
    enc    = ts.get("encryption")or {}
    aws    = ts.get("aws_creds") or {}
    done   = ts.get("done_file") or {}
    target = ts.get("target")    or {}
    runtime = ts.get("runtime")  or {}
    retry  = ts.get("retry_policy") or {}
    purge  = (cfg.get("purge") or {}) if isinstance(cfg, dict) else {}

    fq_table   = src.get("table") or ""
    short      = _short_table(fq_table)
    load_type  = load.get("type") or "A"
    gran       = load.get("granularity") or "daily"

    # ---- detect overrides — only surface if they DON'T match the template ----
    saved_template = fileg.get("name_template") or ""
    expected_tpl   = _expected_file_template(load_type, gran, short)
    file_name_template = saved_template if saved_template and saved_template != expected_tpl else None

    saved_outdir   = fileg.get("output_dir") or ""
    expected_out   = _expected_output_dir(short)
    output_dir     = saved_outdir if saved_outdir and saved_outdir != expected_out else None

    saved_logdir   = runtime.get("log_dir") or ""
    expected_log   = _expected_log_dir(short)
    log_dir        = saved_logdir if saved_logdir and saved_logdir != expected_log else None

    saved_done_tpl = done.get("name_template") or ""
    expected_done  = f"{expected_tpl}.done"
    done_file_name_template = saved_done_tpl if saved_done_tpl and saved_done_tpl != expected_done else None

    # Destinations — only carry into payload if they're NOT the default pair
    dests = target.get("destinations") or []
    use_defaults = _is_default_destinations(dests, load_type, short)
    custom_destinations = None if use_defaults else [
        {
            "name": d.get("name") or "",
            "s3_path": d.get("s3_path") or "",
            "aws_profile": d.get("aws_profile") or "",
            "upload_variant": d.get("upload_variant") or "COMPRESSED",
            "key_template": d.get("key_template"),
            "exists_behavior": d.get("exists_behavior") or "overwrite",
        } for d in dests
    ]

    # Select list — strip internal hints, keep just expr/alias
    select_list = [
        {"expr": c.get("expr") or "", "alias": c.get("alias") or ""}
        for c in (src.get("select_list") or [])
    ]

    payload: Dict[str, Any] = {
        # Identity
        "workflow_nm":   row.get("workflow_nm") or "",
        "mapping_nm":    row.get("mapping_nm") or "",
        "job_nm":        row.get("job_nm") or "",
        "subject_area":  row.get("subject_area") or "CHARTER",
        "is_active":     row.get("is_active") or "Y",
        "start_time":    row.get("start_time"),
        "end_time":      row.get("end_time"),
        # Source
        "source_table":      fq_table,
        "watermark_column":  src.get("watermark_column") or "SNAPSHOT_DT",
        "fetch_size":        src.get("fetch_size") or 1_000_000,
        "extra_where":       src.get("extra_where"),
        "select_list":       select_list,
        # Load
        "load_type":   load_type,
        "granularity": gran,
        "load_start":  load.get("start") or "",
        "load_end":    load.get("end") or "",
        # File
        "file_format_delimiter": fmt.get("delimiter") or "|",
        "file_format_header":    bool(fmt.get("header", True)),
        "file_format_null":      fmt.get("null_value") or "",
        "file_format_quoting":   fmt.get("quoting") or "minimal",
        "file_split_size":       split.get("size") or "1 GB",
        "file_split_enabled":    bool(split.get("enabled", True)),
        # Templated paths — only set when overridden
        "output_dir":              output_dir,
        "file_name_template":      file_name_template,
        "done_file_name_template": done_file_name_template,
        "done_file_output_dir":    done.get("output_dir") if done.get("output_dir")
                                   and not done.get("output_dir", "").endswith("/encrypted") else None,
        # Compression / encryption
        "compression_enabled": bool((ts.get("compression") or {}).get("enabled", True)),
        "encryption_enabled":  bool(enc.get("enabled", True)),
        "gpg_recipient":       enc.get("recipient") or "",
        "gpg_bin":             enc.get("gpg_bin") or "/usr/bin/gpg",
        "gpg_home":            enc.get("gpg_home") or "",
        # AWS
        "aws_creds_path":      aws.get("file_path") or "",
        # Destinations
        "destinations":              custom_destinations,
        "destinations_use_defaults": use_defaults,
        # Runtime
        "log_dir":                log_dir,
        "log_file_name_template": runtime.get("log_file_name_template")
                                  or "{workflow_nm}__{mapping_nm}__{job_nm}__{run_id}__{log_ts}.log",
        "on_error":               runtime.get("on_error") or "stop",
        # Retry
        "retry_max":          retry.get("max_retries") or 3,
        "retry_backoff_base": retry.get("backoff_base_sec") or 2,
        "retry_backoff_max":  retry.get("backoff_max_sec") or 30,
        # Purge — pull older_than_days from the first rule (they're all the same)
        "purge_enabled":         bool(purge.get("enabled", True)),
        "purge_when":            purge.get("when") or "on_success",
        "purge_older_than_days": (purge.get("rules") or [{}])[0].get("older_than_days") or 200,
    }

    # Strip None values from optional fields so Pydantic uses its defaults
    return {k: v for k, v in payload.items() if v is not None}
