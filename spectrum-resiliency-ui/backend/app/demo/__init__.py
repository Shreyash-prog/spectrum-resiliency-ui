"""
Demo / test mode (COX_EH_DEMO=1).

Swaps Oracle-backed stores for in-memory fakes seeded with realistic data so
the whole application can be run, demoed and regression-tested (pytest +
Playwright) on a laptop or CI box with no database. Never enable in a real
environment: the backend logs a loud warning at startup when it is on.
"""

from __future__ import annotations

import os


def is_demo() -> bool:
    return os.environ.get("COX_EH_DEMO", "").strip() == "1"
