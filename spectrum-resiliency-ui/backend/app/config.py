"""
Centralized configuration loader for the Cox EH Framework Manager backend.

All YAML files under backend/config/ are loaded once at startup and exposed
through the `settings` singleton. Reload supported via settings.reload().
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


CONFIG_DIR = Path(os.environ.get(
    "COX_EH_CONFIG_DIR",
    Path(__file__).resolve().parent.parent / "config"
))


def _load_yaml(filename: str) -> Dict[str, Any]:
    path = CONFIG_DIR / filename
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    with open(path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


class Settings:
    """Thread-safe lazy-loaded settings singleton."""

    _lock = threading.Lock()

    def __init__(self) -> None:
        self._app: Dict[str, Any] = {}
        self._databases: Dict[str, Any] = {}
        self._access: Dict[str, Any] = {}
        self._validation_rules: Dict[str, Any] = {}
        self._dropdowns: Dict[str, Any] = {}
        self._email_defaults: Dict[str, Any] = {}
        self._loaded = False

    # ------------------------------------------------------------------ public

    def load(self) -> None:
        with self._lock:
            self._app = _load_yaml("app_config.yaml")
            self._databases = _load_yaml("databases.yaml")
            self._access = _load_yaml("access_control.yaml")
            self._validation_rules = _load_yaml("validation_rules.yaml")
            self._dropdowns = _load_yaml("dropdowns.yaml")
            self._email_defaults = _load_yaml("email_defaults.yaml")
            self._loaded = True

    def reload(self) -> None:
        """Reload all config files - safe to call at runtime."""
        self.load()

    def _ensure(self) -> None:
        if not self._loaded:
            self.load()

    # ----------------------------------------------------------------- accessors

    @property
    def app(self) -> Dict[str, Any]:
        self._ensure()
        return self._app.get("application", {})

    @property
    def server(self) -> Dict[str, Any]:
        self._ensure()
        return self._app.get("server", {})

    @property
    def logging(self) -> Dict[str, Any]:
        self._ensure()
        return self._app.get("logging", {})

    @property
    def session(self) -> Dict[str, Any]:
        self._ensure()
        return self._app.get("session", {})

    @property
    def target_table(self) -> Dict[str, Any]:
        self._ensure()
        return self._app.get("target_table", {})

    @property
    def feature_toggles(self) -> Dict[str, Any]:
        self._ensure()
        return self._app.get("feature_toggles", {})

    def app_studio(self) -> Dict[str, Any]:
        """Config Studio settings (app_config.yaml -> studio)."""
        self._ensure()
        return self._app.get("studio", {}) or {}

    @property
    def databases(self) -> Dict[str, Any]:
        self._ensure()
        return self._databases.get("databases", {})

    def db_config(self, env: str) -> Dict[str, Any]:
        env = env.upper()
        cfg = self.databases.get(env)
        if not cfg:
            raise KeyError(f"No database configured for environment '{env}'")
        return cfg

    @property
    def access_control(self) -> Dict[str, Any]:
        self._ensure()
        return self._access.get("access_control", {})

    @property
    def validation_rules(self) -> List[Dict[str, Any]]:
        self._ensure()
        return self._validation_rules.get("validation_rules", [])

    def find_rule(self, rule_id: str) -> Optional[Dict[str, Any]]:
        for r in self.validation_rules:
            if r.get("id") == rule_id:
                return r
        return None

    @property
    def dropdowns(self) -> Dict[str, Any]:
        self._ensure()
        return self._dropdowns.get("dropdowns", {})

    @property
    def defaults(self) -> Dict[str, Any]:
        self._ensure()
        return self._dropdowns.get("defaults", {})

    @property
    def email_defaults(self) -> Dict[str, Any]:
        self._ensure()
        return self._email_defaults.get("email_defaults", {})

    @property
    def default_db(self) -> str:
        return os.environ.get("COX_EH_ENV", self.app.get("default_db", "DEV")).upper()


settings = Settings()
