"""
Configuration loading.

Two files:
  1. The secrets CFG (INI), default /opt/app/Informatica/sql1/data_analysis_agent.cfg
     Holds the app-schema credentials, the token-encryption key, and the database
     TARGETS. Must not be readable by "other" (mode 640 or stricter) or the app
     refuses to start.
  2. settings.yaml next to the code, default
     /opt/app/Informatica/scripts/data_analysis_agent/settings.yaml
     Non-secret tunables (model, limits, allowed email domains).

A TARGET is one database in one environment, e.g. UAT/EDW. Each target is a
[target:ENV/DB] section. Credentials can be written inline, or imported from an
existing cfg file (e.g. the Informatica DEV/UAT/PROD cfg files) by naming the
file and the keys to read, so the real passwords live in exactly one place.

Overrides: DAA_CFG_FILE, DAA_SETTINGS_FILE, DAA_HOME environment variables.
"""
from __future__ import annotations

import configparser
import logging
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import yaml

log = logging.getLogger("daa.config")

DEFAULT_HOME = Path(os.environ.get("DAA_HOME", "/opt/app/Informatica/scripts/data_analysis_agent"))
DEFAULT_CFG_FILE = Path(os.environ.get("DAA_CFG_FILE", "/opt/app/Informatica/sql1/data_analysis_agent.cfg"))
DEFAULT_SETTINGS_FILE = Path(os.environ.get("DAA_SETTINGS_FILE", str(DEFAULT_HOME / "settings.yaml")))
# Data (uploads, generated files, datasets, dashboards, Claude sessions) lives OUTSIDE the code tree, so a code deploy
# that replaces the application folder can never take the data with it (v6.0.1).
DEFAULT_DATA_DIR = Path(os.environ.get("DAA_DATA_DIR", "/opt/app/Informatica/scripts/daa_data"))

_TARGET_RE = re.compile(r"^target:([A-Za-z0-9_]+)/([A-Za-z0-9_]+)$", re.IGNORECASE)


class ConfigError(RuntimeError):
    pass


@dataclass
class OracleTarget:
    user: str
    password: str
    dsn: str


@dataclass
class TargetConfig:
    """One database in one environment, e.g. env=UAT, db=EDW, code='UAT/EDW'."""
    env: str
    db: str
    display_name: str
    oracle: OracleTarget
    allowed_schemas: List[str]
    default_schema: str
    row_cap: int = 500
    timeout_sec: int = 30
    pool_min: int = 1
    pool_max: int = 4
    sort_order: int = 100
    enabled: bool = True
    # A service-account connection ('*' in available_schemas): the list of schemas is worked out when it is needed (app/schema_scope.py: read-only
    # data dictionary, cached, fails closed) instead of being written down. `schema_resolver` returns (allowed, default); `catalog_schemas` is how many
    # of them the start-of-question catalog and overview cover.
    schema_resolver: Optional[Callable[[], Tuple[List[str], str]]] = None
    catalog_limit: int = 0

    def __getattribute__(self, name: str):
        if name in ("allowed_schemas", "default_schema"):
            r = object.__getattribute__(self, "schema_resolver")
            if r is not None:
                allowed, default = r()
                return allowed if name == "allowed_schemas" else default
        return object.__getattribute__(self, name)

    @property
    def catalog_schemas(self) -> List[str]:
        """The schemas the catalog and the schema overview walk: all of them, or for a '*' connection the account's own schema first and then the
        first few (the guard still accepts every schema in `allowed_schemas`; tools take any of them by name)."""
        allowed = list(self.allowed_schemas)
        if self.schema_resolver is None or not self.catalog_limit:
            return allowed
        d = self.default_schema
        ordered = ([d] if d in allowed else []) + [s for s in allowed if s != d]
        return ordered[: self.catalog_limit]

    def schemas_text(self, limit: int = 40) -> str:
        """The allowed schemas for a prompt: all of them, or the first `limit` and a count when a service account can read very many."""
        allowed = list(self.allowed_schemas)
        if len(allowed) <= limit:
            return ", ".join(allowed)
        d = self.default_schema
        head = ([d] if d in allowed else []) + [x for x in allowed if x != d]
        return ", ".join(head[:limit]) + f" and {len(allowed) - limit} more (any schema the account can read; name it in list_tables / describe_table)"

    def __repr__(self) -> str:                      # never resolves the schema list (that may read the database)
        return f"TargetConfig({self.env}/{self.db})"

    @property
    def code(self) -> str:
        return f"{self.env}/{self.db}"


@dataclass
class Settings:
    # Claude Code
    claude_bin: str = "claude"                 # path or name of the Claude Code binary
    model: str = "opus"                        # alias (opus/sonnet/haiku) or full model id
    effort: str = "high"                       # "", low, medium, high
    max_turns: int = 200                       # default tool-call rounds per question (the orchestrator sets per profile)
    max_turns_cap: int = 320                   # hard ceiling for any profile
    question_timeout_sec: int = 10800          # wall-clock cap per question (3 h); runs survive browser disconnects
    idle_timeout_sec: int = 900                # stop if Claude produces nothing for this long
    keepalive_sec: int = 15                    # SSE ping interval while waiting
    prompt_via_stdin: bool = True              # v7.5: the question prompt goes to `claude -p` on stdin, not as an argument (argv is 128 KB-capped and visible in `ps`)
    query_result_keep_days: int = 14           # v7.5: per-query result files under uploads/.../q are removed after this many days (the rows stay in the answer)
    clarify_wait_sec: int = 120                # how long ask_user waits for the user's answers before the turn wraps up
    clarify_max_questions: int = 4             # multiple-choice questions per ask_user call
    profile_time_budget_sec: int = 600         # profile_table stops issuing new queries after this (what it has is analysed)
    max_concurrent_questions: int = 6
    query_reuse_sec: int = 600                 # v7: an identical SELECT in the same conversation within this window is answered from the saved result
    knowledge_learning: bool = True            # v7: learn joins / date axes / term->table facts from successful queries (DAA_KNOWLEDGE)
    memory_enabled: bool = True                # v7.1: checkpoints, decisions, summaries, user defaults, recall (all in DAA_* tables)
    session_rollover_messages: int = 40        # v7.1: start a fresh Claude session seeded with the summary after this many messages ...
    session_rollover_mb: float = 6.0           # ... or when the session transcript file grows past this (the old transcript is deleted)
    session_rollover_tokens: int = 80_000      # ... or when one step of the session already reads this many tokens of context (SO_SESSION_ROLLOVER_TOKENS; 0 = off)
    pin_days: int = 7                          # v7.1: a pinned dataset's rows are kept this long (its SQL recipe is kept regardless)
    critique_enabled: bool = True              # v7.2: deterministic critics on every answer (SQL, numbers, contract, visuals) + the eval row
    critic_model: str = ""                     # v7.2: "" = no model critic; "haiku" / "sonnet" / a model id = one no-tools call per qualifying answer
    critic_min_tool_calls: int = 6             # v7.2: the model critic runs only for answers that used at least this many tool calls (or several asks)
    auto_repair: bool = True                   # v7.2: one bounded repair run when the critics find something blocking
    repair_max_turns: int = 20
    shadow_engines: List[str] = field(default_factory=list)   # v7.2: e.g. ["discovery:no_knowledge"] -- candidate variants logged into the trace, never used
    eval_max_cost_usd: float = 2.0             # v7.2: ceiling for one manual regression run (admin button)
    eval_max_cases: int = 20
    journal_keep_sec: int = 1800               # v7.2: run journals (reconnect files) are deleted this long after a run ended
    skills_enabled: bool = True                # v7.3: skills -- saved ways of answering, run by name, stacked in sequence (DAA_SKILLS)
    skill_recurrence: int = 3                  # v7.3: propose "save as skill" when the same question shape was asked this many times
    thinking_default: str = "off"              # v7.4: off | check | deep -- what the critique layer does after an answer unless the person chose otherwise (v7.8: off)
    thinking_max: Dict[str, str] = field(default_factory=dict)   # v7.4: ceiling per target, e.g. {"PROD": "check", "PROD/EDW": "off"}; "" = no ceiling
    memory_default: str = "off"                # v7.4: off | use | learn -- what the memory engine does unless the person chose otherwise (v7.8: off)
    mode_learning: bool = True                 # v7.4: a mode picked 3 times in 2 conversations becomes the person's default (memory engine)
    auto_continue: bool = True                 # v6.0 curation: one bounded follow-up run when an ask of the message was left undelivered
    # Datasets (extract / analyze) and the auto-catalog
    extract_max_rows: int = 100_000
    extract_timeout_sec: int = 120
    analyze_timeout_sec: int = 60
    dataset_max_total_mb: int = 500            # per conversation
    dataset_ttl_hours: int = 24                # working datasets are deleted after this much inactivity
    catalog_ttl_hours: int = 24
    tool_result_max_chars: int = 50_000
    sample_values_limit: int = 20
    schema_overview_max_tables: int = 150
    schema_overview_ttl_sec: int = 3600
    metadata_cache_ttl_sec: int = 600
    # Accounts
    session_hours: int = 8
    allowed_email_domains: List[str] = field(default_factory=lambda: ["spectrum.com"])
    min_password_length: int = 12
    lockout_attempts: int = 5
    lockout_minutes: int = 15
    daily_question_limit: int = 200
    max_question_chars: int = 4000
    cookie_secure: bool = True
    token_renewal_warning_days: int = 30     # warn this many days before the 1-year token expiry
    max_conversations_per_user: int = 500
    max_context_conversations: int = 3       # earlier chats a question may pull context from
    context_messages_per_conversation: int = 6
    context_chars_per_message: int = 1500
    # Documents and generated files
    upload_max_mb: int = 20
    max_docs_per_message: int = 10
    max_docs_per_conversation: int = 100
    document_text_max_chars: int = 300_000
    generated_file_max_mb: int = 25
    uploads_dir: str = ""                      # default <home>/uploads (mode 700)
    # Reports and rendering (v4)
    chromium_path: str = ""                    # headless Chromium for pixel-exact charts/diagrams/PDF; "" = auto-detect
    use_chromium: bool = True                  # set false to force matplotlib / Typst-only rendering
    chromium_args: str = ""                    # extra/override launch flags, space separated ("" = try the built-in profiles in order)
    report_table_max_rows: int = 500           # rows per table inside PDF / HTML reports (full data goes to Excel)
    excel_sheet_max_rows: int = 200_000
    render_timeout_sec: int = 180              # build_report wall clock
    # Paths
    users_dir: str = ""                        # per-user CLAUDE_CONFIG_DIR root; default <home>/users
    log_dir: str = "/var/log/data_analysis_agent"


@dataclass
class Config:
    home: Path
    cfg_file: Path
    app_db: OracleTarget
    token_key: bytes                           # Fernet key for Claude tokens at rest
    targets: Dict[str, TargetConfig]           # keyed by "ENV/DB"
    settings: Settings

    @property
    def data_dir(self) -> Path:
        """Root for the data folders when settings.yaml does not name them: the sibling daa_data folder of the standard
        install; the home itself for ad-hoc / test homes."""
        return DEFAULT_DATA_DIR if self.home == DEFAULT_HOME else self.home

    @property
    def users_dir(self) -> Path:
        return Path(self.settings.users_dir) if self.settings.users_dir else self.data_dir / "users"

    @property
    def uploads_dir(self) -> Path:
        return Path(self.settings.uploads_dir) if self.settings.uploads_dir else self.data_dir / "uploads"

    def data_inside_code_tree(self) -> List[str]:
        """Data folders that sit inside the application folder (a folder swap on deploy would delete them)."""
        bad = []
        for name, d in (("uploads_dir", self.uploads_dir), ("users_dir", self.users_dir)):
            try:
                if d.resolve().is_relative_to(self.home.resolve()):
                    bad.append(f"{name}={d}")
            except (OSError, ValueError):
                pass
        return bad

    def target(self, env: str, db: str) -> TargetConfig:
        code = f"{env.strip().upper()}/{db.strip().upper()}"
        t = self.targets.get(code)
        if t is None or not t.enabled:
            raise ConfigError(f"Unknown or disabled target '{code}'. Known: {', '.join(self.enabled_codes())}")
        return t

    def enabled_codes(self) -> List[str]:
        return [c for c, t in self.targets.items() if t.enabled]

    def environments(self) -> List[str]:
        seen: List[str] = []
        for t in sorted(self.targets.values(), key=lambda t: (t.sort_order, t.env)):
            if t.enabled and t.env not in seen:
                seen.append(t.env)
        return seen

    def databases(self, env: str) -> List[TargetConfig]:
        return sorted([t for t in self.targets.values() if t.enabled and t.env == env.upper()],
                      key=lambda t: (t.sort_order, t.db))


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _check_secret_file_mode(path: Path) -> None:
    if not path.exists():
        raise ConfigError(f"Secrets file not found: {path}")
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & (stat.S_IROTH | stat.S_IWOTH):
        raise ConfigError(f"Secrets file {path} is readable by other users (mode {oct(mode)}). Run: chmod 640 {path}")


def _parse_ini(path: Path) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    with open(path, "r", encoding="utf-8") as fh:
        parser.read_file(fh)
    return parser


def _split_list(value: str) -> List[str]:
    return [v.strip().upper() for v in value.replace("\n", ",").split(",") if v.strip()]


_CASE_ARM = re.compile(r"^([A-Za-z0-9_]+)\)\s*$")          # bash:  EDW)
_INI_SECTION = re.compile(r"^\[(.+?)\]$")                   # ini:   [EDW]
_ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")


def read_flat_cfg(path: Path) -> Dict[str, str]:
    """
    Read the credential files the Informatica jobs use (and most other cfg shapes).

    Handles:
      * KEY=VALUE, KEY = VALUE, export KEY=VALUE
      * single- or double-quoted values (quotes removed, nothing inside expanded,
        so a password like 'Ab1c$D2$efg' is read literally)
      * '#' comments, blank lines
      * [section] headers (ini)            -> keys inside become SECTION.KEY
      * bash `case` arms:  EDW) ... ;;     -> keys inside become EDW.KEY
    A key is also stored bare (KEY) the first time it is seen, so files without
    blocks keep working. Lookups by the caller are case-insensitive.
    """
    if not path.exists():
        raise ConfigError(f"Credential file not found: {path}")
    _check_secret_file_mode(path)
    out: Dict[str, str] = {}
    block = ""
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line == ";;":                       # end of a bash case arm
                block = ""
                continue
            m = _INI_SECTION.match(line) or _CASE_ARM.match(line)
            if m:
                block = m.group(1).strip()
                continue
            if line.lower().startswith("export "):
                line = line[7:].strip()
            m = _ASSIGN.match(line)
            if not m:
                continue                           # echo, case, esac, exit, etc.
            key, val = m.group(1), m.group(2).strip()
            if val[:1] in "\"'":
                q = val[0]
                end = val.find(q, 1)
                val = val[1:end] if end > 0 else val[1:]
            else:
                val = re.sub(r"\s+#.*$", "", val)  # unquoted value: drop trailing comment
            if block:
                out[f"{block}.{key}"] = val
            out.setdefault(key, val)
    return out


def _lookup(flat: Dict[str, str], key: str, path: Path) -> str:
    for k, v in flat.items():
        if k.lower() == key.lower():
            return v
    raise ConfigError(f"Key '{key}' not found in {path}")


def _oracle_from_section(sec: configparser.SectionProxy, name: str, base_dir: Path) -> OracleTarget:
    """
    Inline:     user = / password = / dsn =
    Imported:   source = /path/to/dev.cfg   (+ user_key =, password_key =, dsn_key =,
                or host_key = / port_key = / service_key = to assemble the DSN)
    Inline values override imported ones.
    """
    user = sec.get("user", "").strip()
    password = sec.get("password", "").strip()
    dsn = sec.get("dsn", "").strip()

    source = sec.get("source", "").strip()
    if source:
        src_path = Path(source)
        if not src_path.is_absolute():
            src_path = base_dir / src_path
        flat = read_flat_cfg(src_path)
        if not user and sec.get("user_key"):
            user = _lookup(flat, sec["user_key"], src_path)
        if not password and sec.get("password_key"):
            password = _lookup(flat, sec["password_key"], src_path)
        if not dsn:
            if sec.get("dsn_key"):
                dsn = _lookup(flat, sec["dsn_key"], src_path)
            elif sec.get("host_key") and sec.get("service_key"):
                host = _lookup(flat, sec["host_key"], src_path)
                port = _lookup(flat, sec["port_key"], src_path) if sec.get("port_key") else "1521"
                svc = _lookup(flat, sec["service_key"], src_path)
                dsn = f"{host}:{port}/{svc}"
    missing = [k for k, v in (("user", user), ("password", password), ("dsn", dsn)) if not v]
    if missing:
        raise ConfigError(f"[{name}] is missing: {', '.join(missing)} (set them inline or via *_key with source=)")
    return OracleTarget(user=user, password=password, dsn=dsn)


def load_settings(path: Path) -> Settings:
    data = {}
    if path.exists():
        with open(path, "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
    else:
        log.warning("settings.yaml not found at %s; using defaults", path)
    known = set(Settings.__dataclass_fields__)
    unknown = set(data) - known
    if unknown:
        log.warning("Ignoring unknown settings keys: %s", ", ".join(sorted(unknown)))
    return Settings(**{k: v for k, v in data.items() if k in known})


# --------------------------------------------------------------------------- #
# Main loader
# --------------------------------------------------------------------------- #

def load_config(cfg_file: Path = DEFAULT_CFG_FILE,
                settings_file: Path = DEFAULT_SETTINGS_FILE,
                home: Path = DEFAULT_HOME,
                check_mode: bool = True) -> Config:
    if check_mode:
        _check_secret_file_mode(cfg_file)
    parser = _parse_ini(cfg_file)
    base_dir = cfg_file.parent

    if "app_db" not in parser:
        raise ConfigError("[app_db] section is missing from the secrets file")
    app_db = _oracle_from_section(parser["app_db"], "app_db", base_dir)

    if "security" not in parser or not parser["security"].get("token_encryption_key"):
        raise ConfigError("[security] token_encryption_key is missing. Generate one with: "
                          "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\"")
    token_key = parser["security"]["token_encryption_key"].strip().encode()
    if len(token_key) != 44:
        raise ConfigError("[security] token_encryption_key must be a 44-character Fernet key")

    targets: Dict[str, TargetConfig] = {}
    for section_name in parser.sections():
        m = _TARGET_RE.match(section_name)
        if not m:
            continue
        env, db = m.group(1).upper(), m.group(2).upper()
        sec = parser[section_name]
        enabled = sec.get("enabled", "true").strip().lower() not in ("false", "no", "0", "n")
        schemas = _split_list(sec.get("allowed_schemas", ""))
        if not schemas:
            raise ConfigError(f"[{section_name}] allowed_schemas must list at least one schema")
        wild = "*" in schemas
        default_schema = (sec.get("default_schema") or schemas[0]).strip().upper()
        if wild:
            raise ConfigError(f"[{section_name}] allowed_schemas '*' (every schema a service account can read) is only supported through Spectrum's config/databases.yaml")
        if default_schema not in schemas:
            raise ConfigError(f"[{section_name}] default_schema {default_schema} is not in allowed_schemas")
        oracle = _oracle_from_section(sec, section_name, base_dir) if enabled else OracleTarget("", "", "")
        targets[f"{env}/{db}"] = TargetConfig(
            env=env, db=db,
            display_name=sec.get("display_name", f"{env} {db}"),
            oracle=oracle,
            allowed_schemas=schemas,
            default_schema=default_schema,
            row_cap=int(sec.get("row_cap", 500)),
            timeout_sec=int(sec.get("timeout_sec", 30)),
            pool_min=int(sec.get("pool_min", 1)),
            pool_max=int(sec.get("pool_max", 4)),
            sort_order=int(sec.get("sort_order", 100)),
            enabled=enabled,
        )
    if not any(t.enabled for t in targets.values()):
        raise ConfigError("No enabled [target:ENV/DB] sections found in the secrets file")

    settings = load_settings(settings_file)
    return Config(home=home, cfg_file=cfg_file, app_db=app_db, token_key=token_key,
                  targets=targets, settings=settings)


_CONFIG: Optional[Config] = None


def get_config() -> Config:
    global _CONFIG
    if _CONFIG is None:
        _CONFIG = load_config()
    return _CONFIG


def set_config(cfg: Config) -> None:
    global _CONFIG
    _CONFIG = cfg
