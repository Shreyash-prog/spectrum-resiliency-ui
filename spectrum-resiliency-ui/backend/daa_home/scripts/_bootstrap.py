"""Shared setup for the admin scripts: put the app on sys.path, load config, open pools."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daa import db  # noqa: E402
from daa.config import get_config  # noqa: E402


def start(quiet: bool = False):
    logging.basicConfig(level=logging.WARNING if quiet else logging.INFO,
                        format="%(levelname)s %(name)s: %(message)s")
    cfg = get_config()
    db.init_app_pool(cfg)
    return cfg
