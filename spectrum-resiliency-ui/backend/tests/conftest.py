import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("COX_EH_CONFIG_DIR", str(ROOT.parent / "config"))


import pytest


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """The public auth endpoints are rate limited per process; every test starts with empty windows."""
    try:
        from app import rate_limit
        rate_limit.reset()
    except Exception:                                   # noqa: BLE001
        pass
    yield


@pytest.fixture(autouse=True)
def _no_state_between_tests():
    """Per-process state that a chat run leaves behind must not reach the next test: the run's approved database links (a context variable the ask
    handler sets for the run) and the links found to work this session."""
    try:
        from daa import sql_guard
        sql_guard._LINKS.set(None)
        sql_guard._ETL_REPO.set(None)                     # and the run's ETL repository schema (the "ETL repository" setting)
        os.environ.pop("SO_ETL_REPO_SCHEMA", None)
    except Exception:                                   # noqa: BLE001
        pass
    try:
        from app.services import agent_dblinks
        agent_dblinks._SESSION.clear()
    except Exception:                                   # noqa: BLE001
        pass
    yield
