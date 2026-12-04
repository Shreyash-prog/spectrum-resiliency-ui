"""Shared fixtures: an in-memory Config with two targets and no database."""
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from daa.config import Config, OracleTarget, Settings, TargetConfig, set_config


def make_config(tmp_path: Path, **settings_overrides) -> Config:
    targets = {
        "UAT/EDW": TargetConfig(env="UAT", db="EDW", display_name="UAT - EDW", oracle=OracleTarget("RO", "x", "h:1521/edw"),
                                allowed_schemas=["EDW_DW", "EDW_STG"], default_schema="EDW_DW", sort_order=20),
        "UAT/ODS": TargetConfig(env="UAT", db="ODS", display_name="UAT - ODS", oracle=OracleTarget("RO", "x", "h:1521/ods"),
                                allowed_schemas=["ODS_CORE"], default_schema="ODS_CORE", sort_order=21),
        "DEV/EDW": TargetConfig(env="DEV", db="EDW", display_name="DEV - EDW", oracle=OracleTarget("RO", "x", "h:1521/dedw"),
                                allowed_schemas=["EDW_DW"], default_schema="EDW_DW", sort_order=10),
        "PROD/EDW": TargetConfig(env="PROD", db="EDW", display_name="PROD - EDW", oracle=OracleTarget("", "", ""),
                                 allowed_schemas=["EDW_DW"], default_schema="EDW_DW", sort_order=30, enabled=False),
    }
    cfg = Config(home=tmp_path, cfg_file=tmp_path / "x.cfg", app_db=OracleTarget("APP", "x", "h:1521/app"),
                 token_key=Fernet.generate_key(), targets=targets,
                 settings=Settings(cookie_secure=False, users_dir=str(tmp_path / "users"), **settings_overrides))
    set_config(cfg)
    return cfg


@pytest.fixture
def cfg(tmp_path):
    return make_config(tmp_path)


@pytest.fixture(autouse=True)
def _stock_critic():
    """The Spectrum bridge wraps the contract critic once installed; the DAA unit tests check the stock one."""
    from daa import critique
    saved = critique.contract_critic
    critique.contract_critic = getattr(saved, "__wrapped__", saved)
    yield
    critique.contract_critic = saved


@pytest.fixture(autouse=True, scope="module")
def _pristine_daa_db():
    """Spectrum's bridge swaps daa.db's helpers for its SQLite store when a chat run starts (app/daa_bridge/store.install), for the whole process. These
    tests are about the DAA's own Oracle helpers, so each module starts from the module as shipped, whichever tests ran before it."""
    import importlib
    try:
        from daa import db as daa_db
        importlib.reload(daa_db)
    except Exception:                                   # noqa: BLE001
        pass
    try:                                                # the bridge also wraps the contract critic for the whole process
        from daa import critique as _cq
        while getattr(_cq.contract_critic, "__wrapped__", None) is not None:
            _cq.contract_critic = _cq.contract_critic.__wrapped__
    except Exception:                                   # noqa: BLE001
        pass
    yield
