"""
Logging setup with rotating file handlers.

Two loggers are configured:
  - 'cox_eh'        -> general app log
  - 'cox_eh.audit'  -> audit log (insert/update/delete events)

Both use rotating handlers driven by app_config.yaml.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
from pathlib import Path
from typing import Optional

from ..config import settings


_initialized = False


def init_logging() -> None:
    global _initialized
    if _initialized:
        return

    log_cfg = settings.logging
    log_dir = log_dir_path()
    log_dir.mkdir(parents=True, exist_ok=True)

    fmt = logging.Formatter(log_cfg.get(
        "format",
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
    ))

    max_bytes = int(log_cfg.get("max_bytes", 10 * 1024 * 1024))
    backups = int(log_cfg.get("backup_count", 10))

    # ---- main app logger ----
    app_logger = logging.getLogger("cox_eh")
    app_logger.setLevel(logging.INFO)
    if not app_logger.handlers:
        app_handler = logging.handlers.RotatingFileHandler(
            log_dir / log_cfg.get("log_file", "app.log"),
            maxBytes=max_bytes, backupCount=backups, encoding="utf-8"
        )
        app_handler.setFormatter(fmt)
        app_logger.addHandler(app_handler)

        console = logging.StreamHandler()
        console.setFormatter(fmt)
        app_logger.addHandler(console)

    # ---- audit logger (separate file, no console) ----
    audit_logger = logging.getLogger("cox_eh.audit")
    audit_logger.setLevel(logging.INFO)
    audit_logger.propagate = False
    if not audit_logger.handlers:
        audit_handler = logging.handlers.RotatingFileHandler(
            log_dir / log_cfg.get("audit_file", "audit.log"),
            maxBytes=max_bytes, backupCount=backups, encoding="utf-8"
        )
        audit_handler.setFormatter(fmt)
        audit_logger.addHandler(audit_handler)

    try:                                                              # every record loses credentials before it reaches a file or the console (app/security/logs.py)
        from ..security import logs as _sec_logs
        _sec_logs.install()
    except Exception:                                                  # noqa: BLE001
        pass
    _initialized = True


def get_logger(name: Optional[str] = None) -> logging.Logger:
    init_logging()
    return logging.getLogger("cox_eh" + (f".{name}" if name else ""))


def log_dir_path() -> Path:
    """Single source of truth for the log directory (writer and reader).

    audit-path-fix-v1: the audit reader used to resolve relative log_dir one
    level higher than the writer, so the Audit page was always empty.
    """
    from ..config import settings
    log_dir = Path(settings.logging.get("log_dir", "logs"))
    if not log_dir.is_absolute():
        log_dir = Path(__file__).resolve().parent.parent / log_dir
    return log_dir


def get_audit_logger() -> logging.Logger:
    init_logging()
    return logging.getLogger("cox_eh.audit")
