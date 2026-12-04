"""
Build config/field_registry.yaml from the framework key catalogs.

The catalogs (tools/catalog/*.json) list every CONFIG_JSON key the EH and
Ora2S3 frameworks read, with defaults, enums, usage frequency and code
references. This script merges them with the curated UI layer below
(labels, sections, major/advanced tier, derivation templates, presets) and
writes the registry the Studio serves to the UI.

After the initial build, the registry is maintained by the scanner
(services/config_scanner.py): new keys found in framework code or stored
configs are added automatically and keys removed from code are retired.
Re-run this script only to reset the curated layer:

    python tools/build_field_registry.py > ../config/field_registry.yaml

Template language (evaluated in the UI, see frontend/src/lib/derive.ts):
    {path.to.key}            value at that CONFIG_JSON path
    {$var}                   registry variable (computed first)
    {@workflow_nm}           identity column value
    {item.key}               field of the current list item (object lists)
    {x|lower|strip_suffix:_INT|map:A=inc,M=hist|default:foo|rstrip:/|after_dot}
    {{ and }}                literal braces (e.g. {{yyyymmdd}} placeholders)
A derivation whose referenced values are empty yields nothing.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
LOG_ROOT = "/opt/app/Informatica/logs/biday1rpt_horizon_wrapper_logs"
TGT_ROOT = "/opt/app/Informatica/pc/server/infa_shared/TgtFiles"

T = "table_to_s3_config"
S = "s3_to_s3_config"

# --------------------------------------------------------------------- EH
EH_SECTIONS = [
    ("identity", "Job identity", "fingerprint", "Workflow, mapping and job names plus run window columns"),
    ("load", "Load window", "calendar-range", "Incremental (A) or history (M) window"),
    ("source", "Source", "database", "Staging table the DQ SQL reads"),
    ("target", "Target", "target", "Final table and partitioning"),
    ("error", "Error table", "triangle-alert", "Rows that fail DQ land here"),
    ("dq", "Data quality rules", "shield-check", "DQ SQL with error codes and messages"),
    ("alerts", "Alerts & email", "bell-ring", "DQ alert and notification recipients"),
    ("abort_on_error", "Abort threshold", "octagon-x", "Fail the run when too many rows are rejected"),
    ("sp_load", "Load engine", "cpu", "Stored-procedure load mode and parallelism"),
    ("analyze", "Statistics", "chart-column", "DBMS_STATS gathering after load"),
    ("retry", "Retry policy", "rotate-cw", "Back-off on transient Oracle errors"),
    ("runtime", "Logs & locks", "folder-cog", "Log and lock directories"),
    ("monitoring", "Monitoring", "activity", "New Relic events"),
    ("volume_check", "Volume check", "gauge", "Row-count anomaly guard (supported, not used yet)"),
]

EH_SECTION_OF = {
    "load": "load", "source": "source", "target": "target", "error": "error",
    "dq_sql": "dq", "DQ_SQL": "dq", "dq_alert": "alerts", "email": "alerts",
    "abort_on_error": "abort_on_error", "sp_load": "sp_load", "analyze": "analyze",
    "retry": "retry", "logging": "runtime", "lock": "runtime", "newrelic": "monitoring",
    "volume_check": "volume_check",
}

EH_OVERRIDES = {
    "load.type": dict(label="Load type", tier="major", widget="segmented",
                      enum=[{"value": "A", "label": "Incremental (A)"}, {"value": "M", "label": "History (M)"}],
                      default="A", help="A runs the automated daily window; M replays load.start → load.end."),
    "load.granularity": dict(label="Granularity", tier="major", default="daily"),
    "load.timezone": dict(label="Timezone", default="America/New_York",
                          enum=["America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles", "UTC"]),
    "load.start": dict(label="Window start", tier="major", type="date", default="$today", required=True),
    "load.end": dict(label="Window end", tier="major", type="date", default="$today", required=True),
    "load.monthly_automation": dict(label="Monthly history automation", visible_when="load.type == 'M'"),
    "load.boundary": dict(label="Automation boundary date", visible_when="load.monthly_automation == 'Y'", required=False),
    "load.monthly_batch_size": dict(label="Months per batch", visible_when="load.monthly_automation == 'Y'"),
    "source.schema": dict(label="Source schema", derive="{target.schema}"),
    "source.table": dict(label="Source table", derive="{target.table}_INT",
                         help="Staging table. Usually the target table + _INT.", widget="table"),
    "source.system": dict(label="Source system", default="PEDW"),
    "target.schema": dict(label="Target schema", tier="major", default="CHARTER", widget="schema"),
    "target.table": dict(label="Target table", tier="major", widget="table", anchor=True,
                         help="Start here - source, error table, log folders and job names are filled from it."),
    "target.partition_key": dict(label="Partition key", tier="major", default="SNAPSHOT_DT", widget="column",
                                 help="Also drives the DQ SQL window predicate."),
    "target.partition_mode": dict(label="Partition mode", enum=["AUTO", "MANUAL", "NONE"], default="AUTO"),
    "target.partition_name_template": dict(label="Partition name template", default="P_{YYYYMMDD}",
                                           enum=["P_{YYYYMMDD}", "P_{YYYYMM}", "P_{YYYY}"]),
    "error.schema": dict(label="Error schema", derive="{target.schema}"),
    "error.table": dict(label="Error table", derive="ERR_{target.table}", widget="table"),
    "dq_sql": dict(label="DQ SQL", tier="major", type="sql", widget="dq_builder", required=True),
    "dq_alert.enabled": dict(label="DQ alert email", default=True, bool_style="json"),
    "dq_alert.subject_prefix": dict(label="Alert subject prefix", default="Horizon - B1 Day1 Reporting - EH Alert"),
    "dq_alert.error_code": dict(label="Include error codes", default="Y"),
    "dq_alert.send_records": dict(label="Attach failed records", default="N"),
    "dq_alert.top_n": dict(label="Top N (legacy key)", status="deprecated",
                           help="Not read by the framework - it reads dq_alert.send_records.top_n."),
    "email.from": dict(label="From", tier="major", type="email", default="Resiliency_Team_DQ_Automation@cox.com"),
    "email.to": dict(label="To", tier="major", type="email_csv", default="$email_defaults.to", required=True),
    "email.cc": dict(label="Cc", type="email_csv", default="$email_defaults.cc"),
    "email.bcc": dict(label="Bcc", type="email_csv", default=""),
    "abort_on_error.enabled": dict(label="Abort on error threshold", default=True, bool_style="json",
                                   help="Framework matches the text 'true' - always stored as a JSON boolean."),
    "abort_on_error.mode": dict(label="Threshold mode", enum=["PERCENT", "COUNT"], default="PERCENT"),
    "abort_on_error.threshold": dict(label="Threshold", default=10),
    "abort_on_error.action": dict(label="Action", enum=["fail", "warn"], default="fail"),
    "abort_on_error.email.enabled": dict(label="Threshold email", default=True, bool_style="json"),
    "abort_on_error.email.subject": dict(label="Threshold email subject",
                                         default="Horizon - B1 Day1 Reporting - Threshold Alert"),
    "abort_on_error.email.error_code": dict(label="Include error codes", default="Y"),
    "abort_on_error.email.from": dict(label="From", derive="{email.from}", type="email"),
    "abort_on_error.email.to": dict(label="To", derive="{email.to}", type="email_csv"),
    "abort_on_error.email.cc": dict(label="Cc", derive="{email.cc}", type="email_csv"),
    "abort_on_error.email.bcc": dict(label="Bcc", derive="{email.bcc}", type="email_csv"),
    "sp_load.mode": dict(label="Load mode", enum=["BULK", "SET", "ROW"], default="BULK"),
    "sp_load.chunk_size": dict(label="Chunk size", default=1000000),
    "sp_load.parallel_level": dict(label="Parallel level", default=8),
    "sp_load.src_alias": dict(label="Source alias", default="a"),
    "retry.retry_no": dict(label="Retries", default=3),
    "retry.backoff_base_seconds": dict(label="Back-off base (s)", default=2),
    "retry.backoff_max_seconds": dict(label="Back-off max (s)", default=30),
    "retry.retryable_oracle_errors": dict(label="Retryable ORA codes", default=[54, 60, 4021, 4068, 3135, 12541, 12514]),
    "logging.log_dir": dict(label="Log directory", derive="{$log_root}/{$entity}", type="path"),
    "lock.lock_dir": dict(label="Lock directory", derive="{logging.log_dir}", type="path"),
    "newrelic.enabled": dict(label="Send New Relic events", default=True, bool_style="json"),
    "analyze.enabled": dict(label="Gather stats", default="Y"),
    "analyze.scope": dict(label="Scope", default="A"),
    "analyze.source": dict(label="Source", default="AUTO"),
    "analyze.on_failure": dict(label="On failure", enum=["WARN", "FAIL"], default="WARN"),
    "analyze.estimate_percent": dict(label="Estimate %", default=0.1),
    "analyze.audit": dict(label="Audit", default="Y"),
}

EH_IDENTITY = {
    "workflow_nm": "wf_charter_cdm_{$entity}_{load.type|map:A=inc_load,M=hist_load}",
    "mapping_nm": "cmd_{$entity}_eh_{load.type|map:A=inc,M=hist}",
    "job_nm": "biday1rpt_{$entity}_eh_{load.type|map:A=inc,M=hist}",
    "subject_area": "{target.schema}",
}

# --------------------------------------------------------------------- ORA2S3
S3_SECTIONS = [
    ("identity", "Job identity", "fingerprint", "Workflow, mapping and job names"),
    ("mode", "Pipeline", "workflow", "Table → S3 export or S3 → S3 copy"),
    ("load", "Load window", "calendar-range", "Incremental (A) or history (M) window"),
    ("source", "Source table", "database", "Table, watermark and projected columns"),
    ("source_s3", "Source bucket", "cloud-download", "S3 location to copy from"),
    ("file", "Extract file", "file-text", "Output folder, naming, format and splitting"),
    ("security", "Compression & encryption", "lock-keyhole", "gzip and GPG"),
    ("done_file", "Done marker", "file-check", "Trigger file and its upload"),
    ("target", "Destinations", "cloud-upload", "S3 buckets, keys and upload variants"),
    ("routing", "File routing", "git-fork", "S3 → S3 routing rules"),
    ("validation", "Validation", "badge-check", "File size and zero-record checks"),
    ("runtime", "Runtime", "folder-cog", "Logs, locks, retries, credentials"),
    ("purge", "Housekeeping", "trash-2", "Purge old local files after success"),
]


def s3_section(path: str) -> str:
    if path in ("mode",):
        return "mode"
    if path.startswith("purge"):
        return "purge"
    sub = path.split(".", 2)[1] if "." in path else ""
    return {
        "load": "load", "source": "source", "source_s3": "source_s3", "file": "file",
        "compression": "security", "encryption": "security", "done_file": "done_file",
        "target": "target", "file_routing": "routing", "datetime": "routing",
        "file_size": "validation", "validate_file_count": "validation", "data_reprocess": "validation",
        "runtime": "runtime", "retry_policy": "runtime", "aws_creds": "runtime",
        "newrelic": "runtime", "watermark": "runtime", "size_unit_map": "file",
    }.get(sub, "runtime")


def _both(suffix: str, **kw):
    return {f"{T}.{suffix}": dict(kw), f"{S}.{suffix}": dict(kw)}


S3_OVERRIDES = {
    "mode": dict(label="Pipeline mode", tier="major", widget="segmented", default="TABLE_TO_S3",
                 enum=[{"value": "TABLE_TO_S3", "label": "Table → S3"}, {"value": "S3_TO_S3", "label": "S3 → S3"}]),
    **_both("load.type", label="Load type", tier="major", widget="segmented", default="A",
            enum=[{"value": "A", "label": "Incremental (A)"}, {"value": "M", "label": "History (M)"}]),
    **_both("load.granularity", label="Granularity", tier="major", default="daily"),
    **_both("load.start", label="Window start", tier="major", type="date", default="$today"),
    **_both("load.end", label="Window end", tier="major", type="date", default="$today"),
    f"{T}.load.manual_stage": dict(label="Manual start stage", default="ALL_STAGES",
                                   enum=["ALL_STAGES", "EXTRACT", "SPLIT", "COMPRESS", "ENCRYPT", "UPLOAD"]),
    f"{T}.source.table": dict(label="Source table (SCHEMA.TABLE)", tier="major", widget="fq_table", anchor=True,
                              help="Start here - folders, file names, S3 paths and job names are filled from it."),
    f"{T}.source.watermark_column": dict(label="Watermark column", tier="major", default="SNAPSHOT_DT", widget="column"),
    f"{T}.source.select_list": dict(label="Columns to export", tier="major", widget="select_list",
                                    help="Inferred from the table; dates are wrapped in TO_CHAR(..., 'YYYY-MM-DD')."),
    f"{T}.source.extra_where": dict(label="Extra WHERE predicate", type="sql_short",
                                    visible_when=f"{T}.load.type == 'M'"),
    f"{T}.source.fetch_size": dict(label="Fetch size", default=1000000),
    f"{T}.file.output_dir": dict(label="Output folder", derive="{$tgt_root}/{$entity}/", type="path"),
    f"{T}.file.name_template": dict(label="File name template", tier="major",
                                    derive="{$entity}_{" + T + ".load.type|map:A=daily,M=daily_hist}_{{yyyymmdd}}.txt"),
    f"{T}.file.format.delimiter": dict(label="Delimiter", default="|"),
    f"{T}.file.format.header": dict(label="Header row", default=True),
    f"{T}.file.format.null_value": dict(label="NULL as", default=""),
    f"{T}.file.format.quoting": dict(label="Quoting", default="minimal", enum=["minimal", "all", "none"]),
    f"{T}.file.format.quotechar": dict(label="Quote char", default='"'),
    f"{T}.file.format.escapechar": dict(label="Escape char", default="\\"),
    f"{T}.file.format.encoding": dict(label="Encoding", default="utf-8"),
    f"{T}.file.format.line_ending": dict(label="Line ending", default="\n"),
    f"{T}.file.split.enabled": dict(label="Split large files", default=True),
    f"{T}.file.split.size": dict(label="Split size", default="1 GB"),
    f"{T}.file.split.include_header_in_parts": dict(label="Header in every part", default=True),
    f"{T}.file.split.first_part_ind": dict(label="Suffix first part", default=True),
    f"{T}.compression.enabled": dict(label="gzip compress", tier="major", default=True),
    f"{T}.compression.type": dict(label="Compression", default="gzip"),
    **_both("encryption.enabled", label="GPG encrypt", tier="major", default=True),
    **_both("encryption.gpg_bin", label="gpg binary", default="/usr/bin/gpg"),
    **_both("encryption.gpg_home", label="GPG home (keyring)", default="/opt/app/Informatica/scripts/biday1rpt_horizon/.gnupg_prd"),
    **_both("encryption.recipient", label="Recipient fingerprint", visible_when="encryption.enabled"),
    **_both("encryption.type", label="Encryption type (legacy key)", status="deprecated",
            help="Not read by the framework (always gpg)."),
    f"{T}.done_file.enabled": dict(label="Write .done marker", default=True),
    f"{T}.done_file.name_template": dict(label="Done file name", derive="{" + T + ".file.name_template}.done"),
    f"{T}.done_file.output_dir": dict(label="Done file folder",
                                      derive="{" + T + ".file.output_dir|rstrip:/}/{" + T + ".encryption.enabled|map:true=encrypted,false=compressed}"),
    f"{T}.done_file.upload.enabled": dict(label="Upload done marker", default=True),
    f"{T}.done_file.upload.key_template": dict(label="Done key template", default="snapshot_dt={yyyymmdd}/{filename}"),
    f"{T}.done_file.upload.exists_behavior": dict(label="If exists", default="overwrite", enum=["overwrite", "skip", "fail"]),
    **_both("target.destinations", label="Destinations", tier="major", widget="destinations"),
    f"{T}.target.execution_type": dict(label="Upload order", default="sequence", enum=["sequence", "parallel"]),
    **_both("target.audit_targetname_template", label="Audit target name", default="{dest}:{filename}"),
    **_both("runtime.log_dir", label="Log directory", derive="{$log_root}/{$entity}", type="path"),
    **_both("runtime.lock_dir", label="Lock directory", derive="{runtime_log_dir}", type="path"),
    **_both("runtime.log_file_name_template", label="Log file name",
            default="{workflow_nm}__{mapping_nm}__{job_nm}__{run_id}__{log_ts}.log"),
    **_both("runtime.on_error", label="On error", default="stop", enum=["stop", "continue", "rollback"]),
    f"{S}.runtime.work_dir": dict(label="Work directory", tier="major", derive="{$tgt_root}/{$entity}"),
    **_both("retry_policy.max_retries", label="Retries", default=3),
    **_both("retry_policy.backoff_base_sec", label="Back-off base (s)", default=2),
    **_both("retry_policy.backoff_max_sec", label="Back-off max (s)", default=30),
    **_both("aws_creds.file_path", label="AWS credentials file",
            default="/export/home/infa/.aws/cci_charter/aws_profiles.json"),
    f"{S}.source_s3.s3_path": dict(label="Source S3 path", tier="major", type="s3"),
    f"{S}.source_s3.aws_profile": dict(label="Source AWS profile", tier="major", default="cx-prod"),
    f"{S}.source_s3.include_globs": dict(label="Include globs", default=["*.txt.gz", "*.txt.done"]),
    f"{S}.source_s3.key_template": dict(label="Source key template", default="snapshot_dt={yyyymmdd}/{filename}"),
    "purge.enabled": dict(label="Purge after run", default=True),
    "purge.when": dict(label="When", default="on_success", enum=["on_success", "on_failure", "always"]),
    "purge.rules": dict(label="Purge rules", widget="purge_rules", derive_fn="purge_rules"),
    f"{T}.validate_file_count.enabled": dict(label="Zero-record check",
                                             help="When the block is absent the framework still runs this check (WARN)."),
}
# Conditionally-required / legacy keys: keep them out of the major view.
for _p in ("load.boundary", "data_reprocess.scope", "target.s3_path", "target.key_template",
           "target.exists_behavior", "target.audit_status_on_skip"):
    for _pfx in (T, S):
        S3_OVERRIDES.setdefault(f"{_pfx}.{_p}", {}).update(tier="advanced", required=False)
# The scanner learns recipient-by-keyring from stored configs (1:1 in practice).
S3_OVERRIDES[f"{T}.encryption.recipient"].update(tier="advanced", learn_from=f"{T}.encryption.gpg_home")
S3_OVERRIDES[f"{S}.encryption.recipient"].update(tier="advanced", learn_from=f"{S}.encryption.gpg_home")
S3_OVERRIDES[f"{S}.encryption.enabled"]["tier"] = "advanced"
for _p in ("load.lag_days", "analyze.since_days", "load.boundary"):
    EH_OVERRIDES.setdefault(_p, {}).update(tier="advanced", required=False, required_with_parent=False)
# start/end are only mandatory for history (M) loads - the linter checks that
EH_OVERRIDES["load.start"]["required"] = False
EH_OVERRIDES["load.end"]["required"] = False
S3_OVERRIDES[f"{T}.file.format.null_value"]["required"] = False
EH_OVERRIDES["load.boundary"]["visible_when"] = "load.monthly_automation == 'Y'"

# runtime.lock_dir derives from its own sibling log_dir
for pfx in (T, S):
    S3_OVERRIDES[f"{pfx}.runtime.lock_dir"]["derive"] = "{" + pfx + ".runtime.log_dir}"

S3_IDENTITY = {
    "workflow_nm": "wf_charter_cdm_{$entity}_{$load_type|map:A=inc_load,M=history_load}",
    "mapping_nm": "cmd_{$entity}_s3_upload{$load_type|map:A=_inc,M=_hist}",
    "job_nm": "biday1rpt_{$entity}_s3_upload{$load_type|map:A=_inc,M=_hist}",
    "subject_area": "CHARTER",
}

S3_PRESETS = [
    {"id": "txt_bi", "label": "BI text extract (.txt, cx-prod + ct-prod)", "share": "75% of exports",
     "description": "Pipe-delimited .txt, gzip + GPG, snapshot_dt= keys, done marker in /encrypted",
     "config": {"mode": "TABLE_TO_S3", T: {
         "file": {"format": {"delimiter": "|", "header": True}, "split": {"enabled": True, "size": "1 GB",
                  "include_header_in_parts": True, "first_part_ind": True}},
         "compression": {"enabled": True, "type": "gzip"},
         "encryption": {"enabled": True, "type": "gpg"},
         "done_file": {"enabled": True, "upload": {"enabled": True,
                       "key_template": "snapshot_dt={yyyymmdd}/{filename}", "exists_behavior": "overwrite"}},
         "target": {"execution_type": "sequence", "audit_targetname_template": "{dest}:{filename}",
                    "destinations": [
                        {"name": "cx-prod", "aws_profile": "cx-prod", "upload_variant": "COMPRESSED",
                         "exists_behavior": "overwrite"},
                        {"name": "ct-prod", "aws_profile": "ct-prod", "upload_variant": "COMPRESSED_ENCRYPTED",
                         "exists_behavior": "overwrite"}]}}}},
    {"id": "csv_payments", "label": "Payments / DES CSV extract", "share": "25% of exports",
     "description": "CSV files, compressed only, dt= keys, done marker in /compressed, file-size in done file",
     "config": {"mode": "TABLE_TO_S3", T: {
         "file": {"format": {"delimiter": "|", "header": True}, "split": {"enabled": True, "size": "1 GB",
                  "include_header_in_parts": True, "first_part_ind": False}},
         "compression": {"enabled": True, "type": "gzip"},
         "encryption": {"enabled": False, "type": "gpg"},
         "done_file": {"enabled": True, "upload": {"enabled": True,
                       "key_template": "dt={yyyymmdd}/{filename}", "exists_behavior": "overwrite"}},
         "file_size": {"enabled": True, "unit": "BYTES", "include_in_done": "Y"},
         "target": {"execution_type": "sequence", "audit_targetname_template": "{dest}:{filename}",
                    "destinations": [{"name": "cx-prod", "aws_profile": "cx-prod", "upload_variant": "COMPRESSED",
                                      "exists_behavior": "overwrite"}]}}}},
    {"id": "s3_copy", "label": "S3 → S3 copy (history replay)", "share": "8 configs",
     "description": "Copy gz + done files from cx-prod to ct-prod with routing rules",
     "config": {"mode": "S3_TO_S3", S: {"load": {"type": "M", "granularity": "daily"},
                "source_s3": {"aws_profile": "cx-prod", "include_globs": ["*.txt.gz", "*.txt.done"],
                              "key_template": "snapshot_dt={yyyymmdd}/{filename}"},
                "file_routing": {"unmatched_files": "SKIP"},
                "runtime": {"recovery": {"enabled": True, "resume_mode": "SKIP_SUCCESS", "scope": "SAME_RUN"}}}}},
]

EH_PRESETS = [
    {"id": "eh_inc", "label": "Daily incremental load", "share": "26 configs",
     "description": "Load type A, daily window, standard Horizon alerting", "config": {"load": {"type": "A", "granularity": "daily"}}},
    {"id": "eh_hist", "label": "History backfill", "share": "11 configs",
     "description": "Load type M replaying a date range", "config": {"load": {"type": "M", "granularity": "daily"}}},
]

# --------------------------------------------------------------------- conversion

TYPE_MAP = [
    ("string(date", "date"), ("string(SQL predicate)", "sql_short"), ("string(SQL expr)", "string"),
    ("string(SQL)", "sql"), ("string(path)", "path"), ("string(s3 uri)", "s3"),
    ("string(csv emails)", "email_csv"), ("string(email)", "email"), ("string(Y/N)", "yn"),
    ("string(regex)", "string"), ("string(1 char)", "string"), ("string(0-1 char)", "string"),
    ("array<string>", "string_list"), ("array<integer>", "int_list"), ("array<object>", "object_list"),
    ("boolean", "boolean"), ("integer", "integer"), ("number", "number"), ("string", "string"),
]
STATUS_MAP = {"used": "active", "read_by_code_absent_in_configs": "available",
              "dead_in_config": "deprecated", "config_only": "orphan"}


def _type(t: str, enum) -> str:
    for prefix, name in TYPE_MAP:
        if t.startswith(prefix):
            if name == "string" and enum:
                return "enum"
            return name
    return "json" if t.startswith("object") else "string"


def _label(path: str) -> str:
    leaf = path.replace("[]", "").split(".")[-1]
    return leaf.replace("_", " ").capitalize()


def convert(catalog, overrides, section_fn):
    fields = []
    by_path = {e["path"]: e for e in catalog}
    for e in catalog:
        path = e["path"]
        if e["type"].startswith("object") and not path.endswith("]"):
            continue                                   # containers become sections
        if "[]." in path:
            continue                                   # list item fields handled below
        enum = e.get("enum")
        f = {
            "path": path,
            "label": _label(path),
            "section": section_fn(path),
            "type": _type(e["type"], enum),
            "tier": {"required": "major", "basic": "major", "advanced": "advanced",
                     "hidden": "advanced"}.get(e.get("ui_tier"), "advanced"),
            "status": STATUS_MAP.get(e.get("status"), "active"),
        }
        if e.get("required"):
            # Required only when its optional parent block is present
            # (e.g. volume_check.mode): enforced by the linter, not the form.
            parent = path.rsplit(".", 1)[0] if "." in path else ""
            pe = by_path.get(parent)
            if parent and pe and not pe.get("required"):
                f["required_with_parent"] = True
            else:
                f["required"] = True
        if enum:
            f["enum"] = enum
        if e.get("default") not in (None, "", {}, []):
            f["default"] = e["default"]
        if e.get("description"):
            f["help"] = e["description"]
        if e.get("code_ref"):
            f["code_ref"] = e["code_ref"]
        freq = (e.get("frequency") or {}).get("pct_of_mode_rows")
        if freq is not None:
            f["usage_pct"] = freq
        if e.get("modes"):
            f["modes"] = e["modes"]
        if f["type"] == "object_list":
            items = []
            for sub in catalog:
                if sub["path"].startswith(path + "[]."):
                    leaf = sub["path"][len(path) + 3:]
                    if "." in leaf or sub["type"].startswith("object"):
                        continue
                    it = {"key": leaf, "label": _label(leaf), "type": _type(sub["type"], sub.get("enum"))}
                    if sub.get("enum"):
                        it["enum"] = sub["enum"]
                    if sub.get("required") and leaf not in ("execution_type", "audit_status_on_skip", "enabled"):
                        it["required"] = True
                    if sub.get("default") not in (None, "", {}, []):
                        it["default"] = sub["default"]
                    items.append(it)
            f["item_fields"] = items
        ov = overrides.get(path) or {}
        f.update(ov)
        if "tier" not in ov:
            # Major = what a person must decide. Anything with a default or a
            # derivation is pre-filled and lives under Advanced.
            auto = any(k in f for k in ("default", "derive", "derive_fn"))
            f["tier"] = "major" if f.get("required") and not auto else "advanced"
        if f.get("status") == "deprecated":
            f["tier"] = "advanced"
        fields.append(f)
    # overrides for paths missing from the catalog
    known = {f["path"] for f in fields}
    for path, ov in overrides.items():
        if path not in known and path not in by_path:
            fields.append({"path": path, "label": _label(path), "section": section_fn(path),
                           "type": ov.get("type", "string"), "tier": "advanced", "status": "active", **ov})
    return fields


def main():
    eh = json.loads((HERE / "catalog" / "eh_catalog.json").read_text())
    s3 = json.loads((HERE / "catalog" / "ora2s3_catalog.json").read_text())
    reg = {
        "version": 1,
        "generated_from": "tools/build_field_registry.py + tools/catalog/*.json",
        "constants": {"log_root": LOG_ROOT, "tgt_root": TGT_ROOT},
        "frameworks": {
            "eh": {
                "label": "Exception Handling",
                "short": "EH",
                "description": "Validates staging data with DQ SQL, loads the target, quarantines failures.",
                "detect": "no_mode",
                "variables": {"entity": "{target.table|lower|strip_suffix:_int}"},
                "identity": EH_IDENTITY,
                "sections": [dict(zip(("id", "label", "icon", "description"), s)) for s in EH_SECTIONS],
                "presets": EH_PRESETS,
                "fields": convert(eh, EH_OVERRIDES, lambda p: EH_SECTION_OF.get(p.split(".")[0], "runtime")),
            },
            "s3": {
                "label": "Charter Files Export",
                "short": "S3",
                "description": "Extracts tables to files and ships them to S3 (Ora2S3), or copies between buckets.",
                "detect": "mode",
                "mode_blocks": {"TABLE_TO_S3": T, "S3_TO_S3": S},
                "variables": {
                    "load_type": "{" + T + ".load.type}{" + S + ".load.type}",   # only one block exists
                    "entity": "{" + T + ".source.table|after_dot|lower}",
                    "kind": "{$load_type|map:A=incremental,M=history}",
                },
                "identity": S3_IDENTITY,
                "sections": [dict(zip(("id", "label", "icon", "description"), s)) for s in S3_SECTIONS],
                "presets": S3_PRESETS,
                "fields": convert(s3, S3_OVERRIDES, s3_section),
            },
        },
    }
    # destination item-level derivations
    for f in reg["frameworks"]["s3"]["fields"]:
        if f["path"].endswith("target.destinations"):
            for it in f.get("item_fields", []):
                if it["key"] == "s3_path":
                    # per environment: the registry endpoint supplies constants s3_base_cx_prod / s3_base_ct_prod
                    it["derive"] = "{item.name|s3base}/{$entity}/{$kind}"
                if it["key"] == "name":
                    it["suggest"] = ["cx-prod", "ct-prod"]
                if it["key"] == "exists_behavior":
                    it["default"] = "overwrite"
                if it["key"] == "aws_profile":
                    it["derive"] = "{item.name}"
                if it["key"] == "key_template" and f["path"].startswith(T):
                    it["derive"] = "{" + T + ".done_file.upload.key_template}"
    studio_overrides(reg)
    yaml.safe_dump(reg, sys.stdout, sort_keys=False, allow_unicode=True, width=120)


DUPLICATE_KEYS = {          # framework -> {alias path: why}; kept as deprecated so the scanner does not re-add them
    "eh": {"DQ_SQL": "Duplicate of dq_sql - migrated to dq_sql on load and never written.",
           "source.additional_filter_sql": "Duplicate of source.extra_where - migrated on load and never written."},
    "s3": {"table_to_s3_config.source.select_columns": "Duplicate of the select list (source.select_list) - migrated on load and never written.",
           "table_to_s3_config.source.additional_filter_sql": "Duplicate of source.extra_where - migrated on load and never written.",
           "table_to_s3_config.source.order_by_sql": "Duplicate of source.order_by - migrated on load and never written."},
}
ENV_DERIVED = {"gpg_bin": "gpg_bin", "gpg_home": "gpg_home", "recipient": "gpg_recipient"}


def studio_overrides(reg):
    """Studio-level rules applied on top of the catalog (mirrors config/field_registry.yaml)."""
    for fw, paths in DUPLICATE_KEYS.items():
        for f in reg["frameworks"][fw]["fields"]:
            if f["path"] in paths:
                f["status"] = "deprecated"
                f["help"] = paths[f["path"]]
    for f in reg["frameworks"]["s3"]["fields"]:
        leaf = f["path"].rsplit(".", 1)[-1]
        if ".encryption." in f["path"] and leaf in ENV_DERIVED:
            f.pop("default", None)
            f.pop("learn_from", None)
            f["visible_when"] = "encryption.enabled"      # encryption off => not required, not emitted
            f["derive"] = "{$%s}" % ENV_DERIVED[leaf]       # per environment, constants come from the registry endpoint
            f["derive_locked"] = True


if __name__ == "__main__":
    main()
