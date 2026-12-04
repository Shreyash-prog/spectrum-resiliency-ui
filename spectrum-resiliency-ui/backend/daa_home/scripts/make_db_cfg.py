#!/usr/bin/env python3
"""
Create the three Data Analysis Agent credential files, one per environment,
containing ONLY the EDW and ODS database credentials:

    /opt/app/Informatica/sql1/daa_db_DEV.cfg
    /opt/app/Informatica/sql1/daa_db_UAT.cfg
    /opt/app/Informatica/sql1/daa_db_PROD.cfg

Two ways to fill them:

  1. From the existing Horizon variable files (one-time copy, then the app never
     reads the Horizon files again):
        python scripts/make_db_cfg.py --from-horizon
     Reads biday1rpt_horizon_variables_{DEV,QA,PROD}_version.cfg in the same
     directory (QA -> UAT), takes ORA_USER / ORA_PASSWORD / ORA_DSN from the EDW)
     and ODS) arms, and writes the three files with mode 600.

  2. Empty templates to fill by hand:
        python scripts/make_db_cfg.py --template

Existing files are never overwritten unless --force is given. Nothing secret is
printed; the summary shows user names and DSN hosts only.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from daa.config import ConfigError, read_flat_cfg  # noqa: E402

ENVS = ("DEV", "UAT", "PROD")
HORIZON_FILES = {"DEV": "biday1rpt_horizon_variables_DEV_version.cfg",
                 "UAT": "biday1rpt_horizon_variables_QA_version.cfg",
                 "PROD": "biday1rpt_horizon_variables_PROD_version.cfg"}
DBS = ("EDW", "ODS")

HEADER = """# ---------------------------------------------------------------------------
# Data Analysis Agent - {env} database credentials
#
# ONLY database credentials live here, nothing else. One [section] per
# database the UI may query in this environment. To add a database, add a
# section and a matching [target:{env}/<NAME>] in data_analysis_agent.cfg.
#
# Must be mode 640 or stricter (the app refuses world-readable files).
# Values are taken literally: no $ expansion, no inline comments on value
# lines. Wrap passwords in single quotes.
# ---------------------------------------------------------------------------
"""


def _q(v: str) -> str:
    """Quote a value for the env file. The importer strips one pair of matching quotes."""
    return '"' + v + '"' if "'" in v else "'" + v + "'"


def render(env: str, creds: dict) -> str:
    out = [HEADER.format(env=env)]
    for dbn in DBS:
        c = creds.get(dbn)
        out.append(f"\n[{dbn}]")
        if c:
            out.append(f"user = {c['user']}")
            out.append(f"password = {_q(c['password'])}")
            out.append(f"dsn = {_q(c['dsn'])}")
        else:
            out.append("user = REPLACE_ME")
            out.append("password = 'REPLACE_ME'")
            out.append("dsn = 'host:1521/service'")
    return "\n".join(out) + "\n"


def from_horizon(src_dir: Path, env: str) -> dict:
    path = src_dir / HORIZON_FILES[env]
    flat = read_flat_cfg(path)
    creds = {}
    for dbn in DBS:
        try:
            creds[dbn] = {"user": flat[f"{dbn}.ORA_USER"], "password": flat[f"{dbn}.ORA_PASSWORD"],
                          "dsn": flat[f"{dbn}.ORA_DSN"]}
        except KeyError as exc:
            raise ConfigError(f"{path.name}: missing {exc} in the {dbn}) block")
    return creds


def host_of(dsn: str) -> str:
    if dsn.startswith("("):
        import re
        m = re.search(r"HOST\s*=\s*([^)]+)\)", dsn, re.IGNORECASE)
        return (m.group(1).strip() if m else "descriptor") + " (TNS descriptor)"
    return dsn.split("/")[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="/opt/app/Informatica/sql1", help="where the daa_db_*.cfg files go")
    ap.add_argument("--from-horizon", action="store_true", help="fill from the Horizon variable files in --horizon-dir")
    ap.add_argument("--horizon-dir", default=None, help="directory of the Horizon files (default: same as --dir)")
    ap.add_argument("--template", action="store_true", help="write empty templates")
    ap.add_argument("--force", action="store_true", help="overwrite existing files")
    args = ap.parse_args()
    if args.from_horizon == args.template:
        ap.error("choose exactly one of --from-horizon or --template")

    out_dir = Path(args.dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    src_dir = Path(args.horizon_dir) if args.horizon_dir else out_dir
    rc = 0
    for env in ENVS:
        target = out_dir / f"daa_db_{env}.cfg"
        if target.exists() and not args.force:
            print(f"  [skip] {target} exists (use --force to overwrite)")
            continue
        try:
            creds = from_horizon(src_dir, env) if args.from_horizon else {}
        except ConfigError as exc:
            print(f"  [FAIL] {env}: {exc}")
            rc = 1
            continue
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(render(env, creds))
        os.chmod(target, 0o600)
        if creds:
            desc = "; ".join(f"{d}: {creds[d]['user']} @ {host_of(creds[d]['dsn'])}" for d in DBS)
        else:
            desc = "template, fill in by hand"
        print(f"  [ok] {target}  ({desc})")
    print("\nNext: chmod 640 and chgrp <service group> on these files if the service user is not the owner,")
    print("then run scripts/check_setup.py.")
    return rc


if __name__ == "__main__":
    sys.exit(main())
