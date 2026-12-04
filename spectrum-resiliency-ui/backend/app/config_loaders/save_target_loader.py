# SENTINEL: EH_SAVE_TO_DEV_V1
"""
Loads Save-Decisions service-account credentials from /export/home/infa/cox-eh/config/save_target.yml.

The Save Decisions feature writes test scenarios to a fixed environment (DEV) using a dedicated
service account, regardless of which env the user is browsing. Credentials live in a YAML file
outside the codebase so they can be rotated independently.

YAML format:
    host:         <Oracle host>
    port:         1521
    service_name: <service>
    username:     <service account>
    password:     <plain or ${ENV_VAR_NAME} reference>
    target_env_label: DEV
    target_connection_name: <optional - what to write into CONNECTION_NAME column>

If `password` is of the form ${VAR}, the value is resolved from process env at load time.
"""
import os
import re
import threading
from pathlib import Path

# Default path. Override with SAVE_TARGET_YML env var for tests.
DEFAULT_YML_PATH = "/export/home/infa/cox-eh/config/save_target.yml"

_cache_lock = threading.Lock()
_cache: dict | None = None
_cache_mtime: float | None = None


class SaveTargetConfigError(RuntimeError):
    """Raised when save_target.yml is missing, unreadable, or incomplete."""
    pass


def _resolve_env_refs(s: str) -> str:
    """Replace ${VAR} with os.environ[VAR]. Leave non-matching strings alone."""
    if not isinstance(s, str):
        return s
    m = re.fullmatch(r"\$\{([A-Z_][A-Z0-9_]*)\}", s.strip())
    if not m:
        return s
    var = m.group(1)
    if var not in os.environ:
        raise SaveTargetConfigError(
            f"save_target.yml references ${{{var}}} but env var is not set"
        )
    return os.environ[var]


def _parse_yaml_minimal(text: str) -> dict:
    """
    Tiny YAML reader for flat key:value files. Avoids adding PyYAML as a dependency.

    Comment handling:
      - Whole-line comments (line starts with #) are skipped.
      - For unquoted values, '#' introduces an inline comment only when preceded
        by whitespace (YAML-compliant). 'pw#hash' is part of the value,
        'pw #foo' has value 'pw'.
      - Quoted values preserve '#' literally.
    """
    import re as _re
    out: dict = {}
    for lineno, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ":" not in raw:
            raise SaveTargetConfigError(
                f"save_target.yml line {lineno}: expected 'key: value', got {raw!r}"
            )
        key, _, value = raw.partition(":")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        else:
            m = _re.search(r"\s+#", value)
            if m:
                value = value[:m.start()].rstrip()
        if isinstance(value, str) and (value.isdigit() or (value.startswith("-") and value[1:].isdigit())):
            try:
                value = int(value)
            except ValueError:
                pass
        out[key] = value
    return out

REQUIRED_KEYS = ("host", "port", "service_name", "username", "password")


def load_save_target(path: str | None = None, *, force_reload: bool = False) -> dict:
    """
    Return the validated save-target config dict.

    Behaviour:
        - Caches the parsed result, but re-reads if the file mtime changed.
        - Resolves ${VAR} refs in any string value at every load.
        - Raises SaveTargetConfigError with a clear message on any problem.
          (Caller should map this to a 503 HTTP response with the message.)
    """
    global _cache, _cache_mtime
    target_path = path or os.environ.get("SAVE_TARGET_YML") or DEFAULT_YML_PATH
    p = Path(target_path)
    if not p.exists():
        raise SaveTargetConfigError(
            f"save_target.yml not configured (looked at {target_path}). "
            f"Save Decisions is disabled until this file is created. "
            f"Copy save_target.yml.example, fill in credentials, chmod 600."
        )
    try:
        st = p.stat()
    except OSError as e:
        raise SaveTargetConfigError(f"cannot stat {target_path}: {e}") from e

    with _cache_lock:
        if (
            not force_reload
            and _cache is not None
            and _cache_mtime == st.st_mtime
        ):
            return _cache

        try:
            text = p.read_text(encoding="utf-8")
        except OSError as e:
            raise SaveTargetConfigError(f"cannot read {target_path}: {e}") from e

        cfg = _parse_yaml_minimal(text)

        # Resolve env-var refs first so an empty ${VAR} fails validation here,
        # not later at connect time.
        for k, v in list(cfg.items()):
            if isinstance(v, str):
                cfg[k] = _resolve_env_refs(v)

        required = ("username", "password") if cfg.get("dsn") else REQUIRED_KEYS
        missing = [k for k in required if not cfg.get(k)]
        if missing:
            raise SaveTargetConfigError(
                f"save_target.yml is missing required keys: {', '.join(missing)}"
            )

        # Defaults
        cfg.setdefault("target_env_label", "DEV")
        cfg.setdefault("target_connection_name", None)
        try:
            cfg["port"] = int(cfg["port"]) if cfg.get("port") not in (None, "") else None
        except (TypeError, ValueError) as e:
            raise SaveTargetConfigError(f"save_target.yml: port must be an integer ({e})")

        _cache = cfg
        _cache_mtime = st.st_mtime
        return cfg


def build_dsn(cfg: dict) -> str:
    """Build the Oracle DSN string from cfg. Caller uses this with oracledb.connect."""
    if cfg.get("dsn"):                       # full DSN / TNS alias override
        return str(cfg["dsn"])
    return f"{cfg['host']}:{cfg['port']}/{cfg['service_name']}"


__all__ = [
    "load_save_target",
    "build_dsn",
    "SaveTargetConfigError",
    "DEFAULT_YML_PATH",
]
