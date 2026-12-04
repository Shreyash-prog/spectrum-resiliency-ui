"""
Ora2S3 Export Framework — Pydantic schemas.

The user-facing payload is intentionally far smaller than the full
table_to_s3_config envelope. The S3ConfigBuilder takes one of these and
synthesises the full CONFIG_JSON from naming conventions and Oracle
metadata.

Field provenance (matched against 8 sample configs in production):
  - Required (you provide):     workflow / mapping / job / source_table /
                                load_type / dates / watermark_column
  - Templated (we generate):    output_dir / file name pattern / S3 paths /
                                done_file paths / log dir / purge rules
  - Constants (you can override): GPG recipient, GPG home, AWS creds path,
                                  cx-prod / ct-prod destinations, retry policy
"""

from __future__ import annotations


# ---- v23-fix: coerce string CONFIG_JSON → dict on the way out ----------
def _v23_coerce_config_json(v):
    if v is None:
        return {}
    if isinstance(v, dict):
        return v
    if isinstance(v, (bytes, bytearray)):
        try:
            v = v.decode("utf-8")
        except Exception:
            return {}
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return {}
        try:
            import json as _json
            parsed = _json.loads(s)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}
# ------------------------------------------------------------------------
from typing import List, Optional, Literal
from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Per-column expression in the SELECT list. The user can rename columns
# (alias) or wrap them in an Oracle function (expr).
# ---------------------------------------------------------------------------
class S3SelectColumn(BaseModel):
    expr: str = Field(..., description="Oracle expression — column name or function call.")
    alias: str = Field(..., description="Alias used in the file header.")
    # Internal hints (set by inference, not required from caller)
    data_type: Optional[str] = None
    nullable: Optional[bool] = None


class S3DestinationOverride(BaseModel):
    """User can replace the default cx-prod/ct-prod destinations entirely."""
    name: str
    s3_path: str
    aws_profile: str
    upload_variant: Literal["COMPRESSED", "COMPRESSED_ENCRYPTED"] = "COMPRESSED"
    key_template: Optional[str] = None
    exists_behavior: Literal["overwrite", "skip", "fail"] = "overwrite"


# ---------------------------------------------------------------------------
# The minimal-input envelope. Everything has a sensible default.
# ---------------------------------------------------------------------------
class S3ConfigPayload(BaseModel):
    # ---- Identity ----
    workflow_nm: str
    mapping_nm:  str
    job_nm:      str
    subject_area: str = "CHARTER"
    is_active:   Literal["Y", "N"] = "Y"
    start_time:  Optional[str] = None
    end_time:    Optional[str] = None

    # ---- Source ----
    source_table:     str = Field(..., description="Fully-qualified source table, e.g. CHARTER.ACCOUNT.")
    source_connection: Optional[str] = Field(
        None,
        description="Which connection to read from. Defaults to the metadata connection (DEDW).",
    )
    watermark_column: str = "SNAPSHOT_DT"
    fetch_size: int = 1_000_000
    extra_where: Optional[str] = None
    select_list: Optional[List[S3SelectColumn]] = Field(
        None,
        description="Per-column projection. If omitted, the builder calls Oracle and "
                    "auto-generates one (DATE columns wrapped in TO_CHAR(_, 'YYYY-MM-DD')).",
    )

    # ---- Load mode ----
    load_type: Literal["A", "M"] = Field(
        "A",
        description="A = Auto-Incremental (daily) · M = History (manual).",
    )
    granularity: Literal["daily", "monthly"] = "daily"
    load_start: str
    load_end:   str

    # ---- File output ----
    file_format_delimiter: str = "|"
    file_format_header:    bool = True
    file_format_null:      str  = ""
    file_format_quoting:   Literal["minimal", "all", "none"] = "minimal"
    file_split_size:       str  = "1 GB"
    file_split_enabled:    bool = True

    # ---- File naming (auto-templated unless overridden) ----
    output_dir:               Optional[str] = None
    file_name_template:       Optional[str] = None
    done_file_name_template:  Optional[str] = None
    done_file_output_dir:     Optional[str] = None

    # ---- Compression / encryption (defaults baked in) ----
    compression_enabled: bool = True
    encryption_enabled:  bool = True
    # None = the selected environment's default (services/env_defaults.py); only written when encryption is on
    gpg_recipient:       Optional[str] = None
    gpg_bin:             Optional[str] = None
    gpg_home:            Optional[str] = None

    # ---- AWS ----
    aws_creds_path: str = "/export/home/infa/.aws/cci_charter/aws_profiles.json"

    # ---- Destinations (default to the cx-prod + ct-prod pair) ----
    destinations: Optional[List[S3DestinationOverride]] = None
    destinations_use_defaults: bool = True

    # ---- Runtime / logs ----
    log_dir:                 Optional[str] = None
    log_file_name_template:  str = "{workflow_nm}__{mapping_nm}__{job_nm}__{run_id}__{log_ts}.log"
    on_error:                Literal["stop", "continue", "rollback"] = "stop"

    # ---- Retry ----
    retry_max:           int = 3
    retry_backoff_base:  int = 2
    retry_backoff_max:   int = 30

    # ---- Purge ----
    purge_enabled:         bool = True
    purge_when:            Literal["on_success", "on_failure", "always"] = "on_success"
    purge_older_than_days: int = 200


    # length-200-v1: enforce 200-char cap on identity fields
    @field_validator("workflow_nm", "mapping_nm", "job_nm")
    @classmethod
    def _strip_and_cap(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("Required field cannot be empty.")
        if len(v) > 200:
            raise ValueError("Cannot exceed 200 characters.")
        return v

class S3ConfigPreviewResponse(BaseModel):
    """Returned by /s3-configs/preview — shows the generated CONFIG_JSON."""
    config_json: dict
    inferred_select_list: Optional[List[S3SelectColumn]] = None
    warnings: List[str] = Field(default_factory=list)



    # v23-fix coerce on S3ConfigPreviewResponse.config_json
    @field_validator('config_json', mode='before')
    @classmethod
    def _coerce_config_json_v23(cls, v):
        return _v23_coerce_config_json(v)
class S3SelectListResponse(BaseModel):
    """Returned by /s3-configs/infer-select — the auto-generated select list."""
    columns: List[S3SelectColumn]
    table:   str
    schema_name: str = Field(..., alias="schema")

    class Config:
        populate_by_name = True
