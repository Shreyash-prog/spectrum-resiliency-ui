"""Secrets cfg loading: targets, credential import from external cfg files, permissions."""
import os
import textwrap
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from daa.config import ConfigError, load_config, read_flat_cfg
from conftest import make_config

KEY = Fernet.generate_key().decode()


def write(path: Path, body: str, mode: int = 0o600) -> Path:
    path.write_text(textwrap.dedent(body))
    os.chmod(path, mode)
    return path


def test_read_flat_cfg_variants(tmp_path):
    p = write(tmp_path / "uat.cfg", """
        # Informatica UAT connections
        EDW_USER=edw_ro
        EDW_PASSWORD = "p@ss=word"     # trailing comment
        export EDW_DSN='uat-edw.cox.com:1521/EDWUAT'
        [ODS]
        USER=ods_ro
        PASSWORD=secret;with;semis
        DSN=uat-ods.cox.com:1521/ODSUAT
    """)
    flat = read_flat_cfg(p)
    assert flat["EDW_USER"] == "edw_ro"
    assert flat["EDW_PASSWORD"] == "p@ss=word"
    assert flat["EDW_DSN"] == "uat-edw.cox.com:1521/EDWUAT"
    assert flat["ODS.USER"] == "ods_ro" and flat["USER"] == "ods_ro"
    assert flat["ODS.PASSWORD"] == "secret;with;semis"


def test_targets_with_imported_credentials(tmp_path):
    write(tmp_path / "uat.cfg", """
        EDW_USER=edw_ro
        EDW_PASSWORD=pw1
        EDW_HOST=uat-edw.cox.com
        EDW_PORT=1522
        EDW_SERVICE=EDWUAT
        ODS_USER=ods_ro
        ODS_PASSWORD=pw2
        ODS_DSN=uat-ods.cox.com:1521/ODSUAT
    """)
    cfg_path = write(tmp_path / "daa.cfg", f"""
        [security]
        token_encryption_key = {KEY}
        [app_db]
        user = NLQ_APP
        password = p
        dsn = h:1521/app
        [target:UAT/EDW]
        source = uat.cfg
        user_key = edw_user
        password_key = EDW_PASSWORD
        host_key = EDW_HOST
        port_key = EDW_PORT
        service_key = EDW_SERVICE
        allowed_schemas = EDW_DW, edw_stg
        [target:UAT/ODS]
        source = {tmp_path / 'uat.cfg'}
        user_key = ODS_USER
        password_key = ODS_PASSWORD
        dsn_key = ODS_DSN
        allowed_schemas = ODS_CORE
        sort_order = 5
        [target:PROD/EDW]
        enabled = false
        allowed_schemas = EDW_DW
    """)
    cfg = load_config(cfg_path, tmp_path / "missing.yaml", tmp_path)
    edw = cfg.target("uat", "edw")
    assert edw.oracle.user == "edw_ro" and edw.oracle.password == "pw1"
    assert edw.oracle.dsn == "uat-edw.cox.com:1522/EDWUAT"
    assert edw.allowed_schemas == ["EDW_DW", "EDW_STG"] and edw.default_schema == "EDW_DW"
    ods = cfg.target("UAT", "ODS")
    assert ods.oracle.dsn == "uat-ods.cox.com:1521/ODSUAT"
    assert cfg.environments() == ["UAT"]                         # PROD disabled
    assert [t.db for t in cfg.databases("UAT")] == ["ODS", "EDW"]  # sort_order
    with pytest.raises(ConfigError):
        cfg.target("PROD", "EDW")
    with pytest.raises(ConfigError):
        cfg.target("UAT", "NOPE")


def test_world_readable_source_refused(tmp_path):
    write(tmp_path / "dev.cfg", "U=a\nP=b\nD=c\n", mode=0o644)
    cfg_path = write(tmp_path / "daa.cfg", f"""
        [security]
        token_encryption_key = {KEY}
        [app_db]
        user = a
        password = b
        dsn = c
        [target:DEV/EDW]
        source = dev.cfg
        user_key = U
        password_key = P
        dsn_key = D
        allowed_schemas = X
    """)
    with pytest.raises(ConfigError, match="readable"):
        load_config(cfg_path, tmp_path / "s.yaml", tmp_path)


def test_missing_key_named(tmp_path):
    write(tmp_path / "dev.cfg", "U=a\nP=b\n")
    cfg_path = write(tmp_path / "daa.cfg", f"""
        [security]
        token_encryption_key = {KEY}
        [app_db]
        user = a
        password = b
        dsn = c
        [target:DEV/EDW]
        source = dev.cfg
        user_key = U
        password_key = P
        dsn_key = D
        allowed_schemas = X
    """)
    with pytest.raises(ConfigError, match="'D' not found"):
        load_config(cfg_path, tmp_path / "s.yaml", tmp_path)


def test_bad_fernet_key(tmp_path):
    cfg_path = write(tmp_path / "daa.cfg", """
        [security]
        token_encryption_key = short
        [app_db]
        user = a
        password = b
        dsn = c
        [target:DEV/EDW]
        user = a
        password = b
        dsn = c
        allowed_schemas = X
    """)
    with pytest.raises(ConfigError, match="Fernet"):
        load_config(cfg_path, tmp_path / "s.yaml", tmp_path)


HORIZON_FILE = """
# ----------------------------
# CDM Horizon Variables  (DEV)
# ----------------------------
export PYTHON_BIN="python3"
CONN_TYPE=${CONN_TYPE:-EDW}
echo "Using connection type: $CONN_TYPE"
case "$CONN_TYPE" in

  EDW)
    export ORA_DSN="dedw.corp.cox.com:1521/dedw_adhoc_service.world"
    export ORA_USER="CHARTER"
    export ORA_PASSWORD='Rt#ea_18'
    export CFG_TABLE="CHARTER.INFA_PROCESS_METADATA_CFG"
    ;;

  ODS)
    export ORA_DSN="(DESCRIPTION_LIST=(LOAD_BALANCE=off)(FAILOVER=on)(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST=pods-1.corp.cox.com)(PORT=1521))(CONNECT_DATA = (SERVER = DEDICATED) (SERVICE_NAME = PODS_ETL_SVC.WORLD))))"
    export ORA_USER="CHARTER_HR"
    export ORA_PASSWORD='Ab1c$D2$efg'
    ;;

  *)
    echo "ERROR: Invalid CONN_TYPE: $CONN_TYPE"
    exit 1
    ;;
esac
export NR_API_KEY="not-a-db-key"
export HZN_SMTP_HOST="142.136.234.140"
"""


def test_horizon_case_file_layout(tmp_path):
    p = write(tmp_path / "biday1rpt_horizon_variables_DEV_version.cfg", HORIZON_FILE)
    flat = read_flat_cfg(p)
    assert flat["EDW.ORA_USER"] == "CHARTER"
    assert flat["EDW.ORA_PASSWORD"] == "Rt#ea_18"                      # '#' inside quotes kept
    assert flat["EDW.ORA_DSN"] == "dedw.corp.cox.com:1521/dedw_adhoc_service.world"
    assert flat["ODS.ORA_USER"] == "CHARTER_HR"
    assert flat["ODS.ORA_PASSWORD"] == "Ab1c$D2$efg"                   # '$' not expanded
    assert flat["ODS.ORA_DSN"].startswith("(DESCRIPTION_LIST=") and flat["ODS.ORA_DSN"].endswith("))))")
    assert "(SERVER = DEDICATED)" in flat["ODS.ORA_DSN"]                # spaces inside quotes kept
    assert flat["HZN_SMTP_HOST"] == "142.136.234.140"
    assert "CONN_TYPE" not in flat or flat["CONN_TYPE"] == "${CONN_TYPE:-EDW}"


def test_targets_from_horizon_files(tmp_path):
    write(tmp_path / "biday1rpt_horizon_variables_DEV_version.cfg", HORIZON_FILE)
    cfg_path = write(tmp_path / "daa.cfg", f"""
        [security]
        token_encryption_key = {KEY}
        [app_db]
        source = biday1rpt_horizon_variables_DEV_version.cfg
        user_key = EDW.ORA_USER
        password_key = EDW.ORA_PASSWORD
        dsn_key = EDW.ORA_DSN
        [target:DEV/EDW]
        source = biday1rpt_horizon_variables_DEV_version.cfg
        user_key = EDW.ORA_USER
        password_key = EDW.ORA_PASSWORD
        dsn_key = EDW.ORA_DSN
        allowed_schemas = CHARTER
        [target:DEV/ODS]
        source = biday1rpt_horizon_variables_DEV_version.cfg
        user_key = ODS.ORA_USER
        password_key = ODS.ORA_PASSWORD
        dsn_key = ODS.ORA_DSN
        allowed_schemas = CHARTER_HR
    """)
    cfg = load_config(cfg_path, tmp_path / "s.yaml", tmp_path)
    assert cfg.app_db.user == "CHARTER" and cfg.app_db.dsn.startswith("dedw.")
    assert cfg.target("DEV", "ODS").oracle.password == "Ab1c$D2$efg"
    assert cfg.target("DEV", "ODS").oracle.user == "CHARTER_HR"
    assert cfg.target("DEV", "EDW").allowed_schemas == ["CHARTER"]


def test_daa_db_env_file_roundtrip(tmp_path):
    """make_db_cfg.render() output must be readable by the importer with the EDW.user / EDW.password keys."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("make_db_cfg", Path(__file__).resolve().parent.parent / "daa_home" / "scripts" / "make_db_cfg.py")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    creds = {"EDW": {"user": "CHARTER", "password": "Ab1c$D2$efg", "dsn": "dedw.corp.cox.com:1521/dedw_adhoc_service.world"},
             "ODS": {"user": "CHARTER_HR", "password": "it's#odd ;yes", "dsn": "(DESCRIPTION=(ADDRESS=(HOST=x)(PORT=1521))(CONNECT_DATA=(SERVICE_NAME=S)))"}}
    p = write(tmp_path / "daa_db_DEV.cfg", mod.render("DEV", creds))
    flat = read_flat_cfg(p)
    assert flat["EDW.user"] == "CHARTER" and flat["EDW.password"] == "Ab1c$D2$efg"
    assert flat["ODS.password"] == "it's#odd ;yes"                 # quotes, '#', ';' and spaces survive
    assert flat["ODS.dsn"].startswith("(DESCRIPTION=")
    cfg_path = write(tmp_path / "daa.cfg", f"""
        [security]
        token_encryption_key = {KEY}
        [app_db]
        source = daa_db_DEV.cfg
        user_key = EDW.user
        password_key = EDW.password
        dsn_key = EDW.dsn
        [target:DEV/ODS]
        source = daa_db_DEV.cfg
        user_key = ODS.user
        password_key = ODS.password
        dsn_key = ODS.dsn
        allowed_schemas = CHARTER_HR
    """)
    cfg = load_config(cfg_path, tmp_path / "s.yaml", tmp_path)
    assert cfg.target("DEV", "ODS").oracle.password == "it's#odd ;yes"


def test_data_dirs_default_outside_code_tree(tmp_path, monkeypatch):
    """v6.0.1: with the standard home the data root is the sibling daa_data folder; an ad-hoc home keeps it inside."""
    from daa import config as _c
    cfg = make_config(tmp_path)
    assert cfg.uploads_dir == tmp_path / "uploads" and cfg.data_inside_code_tree() == ["uploads_dir=" + str(tmp_path / "uploads"), "users_dir=" + str(tmp_path / "users")]
    cfg.settings.uploads_dir = str(tmp_path.parent / "elsewhere" / "uploads"); cfg.settings.users_dir = str(tmp_path.parent / "elsewhere" / "users")
    assert cfg.data_inside_code_tree() == []
    std = _c.Config(home=_c.DEFAULT_HOME, cfg_file=tmp_path / "x.cfg", app_db=cfg.app_db, token_key=cfg.token_key, targets=cfg.targets, settings=_c.Settings(cookie_secure=False))
    assert std.uploads_dir == _c.DEFAULT_DATA_DIR / "uploads" and std.users_dir == _c.DEFAULT_DATA_DIR / "users"
    assert not str(std.uploads_dir).startswith(str(_c.DEFAULT_HOME))
    _c.set_config(cfg)
