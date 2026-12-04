"""
Pydantic v2 schemas covering API contracts.
The UI only needs to send minimal fields; the backend builds CONFIG_JSON / DQ_SQL.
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
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, EmailStr, Field, field_validator


# ============================================================================ AUTH

class LoginRequest(BaseModel):
    email: str = Field(min_length=1, max_length=254)   # an email, or a bare Cox ID (normalised in the login route)
    password: Optional[str] = None    # phase2a: optional during legacy-coexist window
class LoginResponse(BaseModel):
    email: EmailStr
    name: str
    role: str
    permissions: List[str]
    token: str
    env_roles: Optional[str] = None  # env-role-effective-v1
    must_change_password: Optional[bool] = False  # auth-rotation-v1
    legacy: bool = False                           # auth-hardening-v2
    session_minutes: Optional[int] = None
    env_access: Optional[Dict[str, str]] = None
    data_pending: Optional[bool] = None            # the account moved but the Spectrum data (chats, reports) follows at the next sign-in


# ============================================================================ DQ RULE BUILDER

class DQRule(BaseModel):
    """A single user-built validation rule."""
    rule_id: str = Field(description="Maps to validation_rules.yaml id (e.g. NOT_NULL)")
    column: Optional[str] = None
    column_b: Optional[str] = None      # second column for cross-field rules
    columns: Optional[List[str]] = None
    values: Optional[List[Any]] = None
    min: Optional[float] = None
    max: Optional[float] = None
    length: Optional[int] = None
    regex: Optional[str] = None
    expression: Optional[str] = None
    error_code: Optional[str] = None
    error_msg: Optional[str] = None
    ref_schema: Optional[str] = None
    ref_table: Optional[str] = None
    ref_column: Optional[str] = None


# ============================================================================ NESTED CONFIG SECTIONS

class LoadSection(BaseModel):
    type: Literal["A", "M"] = "A"
    granularity: str = "daily"
    timezone: str = "America/New_York"
    start: str
    end: str


class SourceSection(BaseModel):
    schema_: str = Field(alias="schema")
    table: str
    system: str = "PEDW"

    model_config = {"populate_by_name": True}


class TargetSection(BaseModel):
    schema_: str = Field(alias="schema")
    table: str
    partition_key: str = "SNAPSHOT_DT"
    partition_mode: str = "AUTO"
    partition_name_template: str = "P_{YYYYMMDD}"

    model_config = {"populate_by_name": True}


class ErrorSection(BaseModel):
    schema_: str = Field(alias="schema")
    table: str

    model_config = {"populate_by_name": True}


class RetrySection(BaseModel):
    retry_no: int = 3
    backoff_base_seconds: int = 2
    backoff_max_seconds: int = 30
    retryable_oracle_errors: List[int] = Field(
        default_factory=lambda: [54, 60, 4021, 4068, 3135, 12541, 12514]
    )


class EmailSection(BaseModel):
    to: str = ""
    cc: str = ""
    bcc: str = ""


# ============================================================================ CREATE / UPDATE PAYLOAD

class EHConfigPayload(BaseModel):
    """Minimal info the UI must supply. Everything else is generated."""

    # ----- Basic (table columns) -----
    workflow_nm: str
    mapping_nm: str
    job_nm: str
    subject_area: Optional[str] = "CHARTER"
    is_active: Literal["Y", "N"] = "Y"
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None

    # ----- Load (CONFIG_JSON.load) -----
    load_type: Literal["A", "M"] = "A"
    granularity: str = "daily"
    timezone: str = "America/New_York"
    load_start: str
    load_end: str

    # ----- Source -----
    source_schema: str
    source_table: str
    source_system: str = "PEDW"
    source_connection: Optional[str] = None       # DEDW / DODS / etc.

    # ----- Target -----
    target_schema: str
    target_table: str
    partition_key: str = "SNAPSHOT_DT"
    partition_mode: str = "AUTO"
    partition_name_template: str = "P_{YYYYMMDD}"
    target_connection: Optional[str] = None       # DEDW / DODS / etc.

    # ----- Error -----
    error_schema: Optional[str] = None
    error_table: Optional[str] = None

    # ----- Retry -----
    retry: Optional[RetrySection] = None

    # ----- Email -----
    email_to: Optional[List[EmailStr]] = None
    email_cc: Optional[List[EmailStr]] = None
    email_bcc: Optional[List[EmailStr]] = None

    # ----- DQ Rule Builder -----
    src_alias: str = "a"
    dq_rules: List[DQRule] = Field(default_factory=list)

    # Auto-detected attributes from the introspected config schema. Keys are
    # dotted paths into CONFIG_JSON ("compliance.classification", "tags",
    # "retention.days", etc.) — the builder writes them at those paths.
    extra: Optional[Dict[str, Any]] = None

    # ----- Optional overrides for sp_load -----
    sp_load_mode: str = "BULK"
    chunk_size: int = 1_000_000
    parallel_level: int = 8

    @field_validator("workflow_nm", "mapping_nm", "job_nm")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("Required field cannot be empty.")
        if len(v) > 200:
            raise ValueError("Cannot exceed 200 characters.")  # length-200-v1
        return v


class EHConfigUpdate(EHConfigPayload):
    """Same as create payload — backend uses (workflow_nm, mapping_nm, job_nm) as PK."""
    pass


# ============================================================================ RESPONSES

class EHConfigRow(BaseModel):
    workflow_nm: str
    mapping_nm: str
    job_nm: str
    subject_area: Optional[str] = None
    is_active: str = "Y"
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    run_id: Optional[str] = None
    config_json: Optional[Dict[str, Any]] = None
    create_dttm: Optional[datetime] = None
    last_upd_dttm: Optional[datetime] = None



    # v23-fix coerce on EHConfigRow.config_json
    @field_validator('config_json', mode='before')
    @classmethod
    def _coerce_config_json_v23(cls, v):
        return _v23_coerce_config_json(v)
class EHConfigList(BaseModel):
    total: int
    items: List[EHConfigRow]


class DeleteRequest(BaseModel):
    workflow_nm: str
    mapping_nm: str
    job_nm: str
    confirm_text: str = Field(description='Must equal "DELETE" to proceed')


class GeneratedSqlPreview(BaseModel):
    config_json: Dict[str, Any]
    dq_sql: str



    # v23-fix coerce on GeneratedSqlPreview.config_json
    @field_validator('config_json', mode='before')
    @classmethod
    def _coerce_config_json_v23(cls, v):
        return _v23_coerce_config_json(v)
class ValidationIssue(BaseModel):
    field: str
    severity: Literal["error", "warning", "info"]
    message: str


class ValidationResult(BaseModel):
    is_valid: bool
    issues: List[ValidationIssue] = Field(default_factory=list)


class TableMetadata(BaseModel):
    schema_: str = Field(alias="schema")
    table: str
    columns: List[Dict[str, Any]]
    primary_keys: List[str] = Field(default_factory=list)
    partitions: List[str] = Field(default_factory=list)

    model_config = {"populate_by_name": True}


class DashboardKPI(BaseModel):
    total_configs: int
    active_configs: int
    inactive_configs: int
    recent_inserts_24h: int
    recent_updates_24h: int
    health_score: int                    # 0..100
    by_subject_area: Dict[str, int]
    by_load_type: Dict[str, int]
    recent_activity: List[Dict[str, Any]]

# =============================================================================
# phase2a-schemas -- new auth flows
# =============================================================================
class SignupRequest(BaseModel):
    email: EmailStr
    password: str
    confirm_password: str
    display_name: Optional[str] = None


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str
    confirm_password: str


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str
    confirm_password: str


class PasswordStrengthRequest(BaseModel):
    password: str
    email: Optional[str] = None
    display_name: Optional[str] = None


class ApproveUserRequest(BaseModel):
    role: str  # 'admin' | 'editor' | 'viewer'
    env_roles: Optional[str] = None   # optional 'DEV:EDITOR,QA:VIEWER' set in the same step


class RejectUserRequest(BaseModel):
    reason: str = ''


class RoleChangeRequest(BaseModel):
    role: str  # 'admin' | 'editor' | 'viewer'

class EnvRolesChangeRequest(BaseModel):
    """Per-env role grant for a user. env-roles-phase2

    `env_roles` is a CSV of ENV:ROLE pairs, e.g.
      "DEV:VIEWER,QA:VIEWER" → user is Viewer in DEV+QA, no access in PROD
      None or empty string  → user inherits the global ROLE column (default)

    Valid roles per env (lowercase): admin, editor, viewer.
    """
    env_roles: Optional[str] = None


class StatusChangeRequest(BaseModel):
    status: str  # 'pending' | 'active' | 'disabled'
