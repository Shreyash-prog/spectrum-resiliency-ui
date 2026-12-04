"""
Per-environment defaults for the Configurations editor (EH + Ora2S3).

One place for the values a person would otherwise have to be told ("what should
the S3 path be in QA?"): the S3 destination base per target (cx-prod / ct-prod),
and the GPG keyring / recipient when encryption is on.

The registry endpoint hands these to the UI as derivation constants
(``constants()``), so the form prefills them for the selected environment and the
person can still type over them. The Ora2S3 builder, the config compare ("ignore
expected environment differences") and the tests read the same tables.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

ENVS = ("DEV", "QA", "PROD")

# The user gave ".../bi/dev/..." for QA ct-prod. Implemented as given, in ONE place.
# It may be a typo for "qa" - change this single constant if so.
QA_CT_PROD_ENV_SEGMENT = "dev"

# Destination (target) name -> base up to and including data/bi[/<env segment>].
# The full path is  <base>/<table_name>/<history|incremental>.
S3_BASES: Dict[str, Dict[str, str]] = {
    "DEV": {
        "cx-prod": "s3://cci-edie-charter-integration-dev/data/bi",
        "ct-prod": "s3://ext-pi-cox-bi/data/bi/dev",
    },
    "QA": {
        "cx-prod": "s3://cci-edie-charter-integration-qa/data/bi",
        "ct-prod": f"s3://ext-pi-cox-bi/data/bi/{QA_CT_PROD_ENV_SEGMENT}",
    },
    "PROD": {
        "cx-prod": "s3://cci-edie-charter-integration-prod/data/bi",
        "ct-prod": "s3://ext-pi-cox-bi/data/bi/prd",
    },
}

GPG_BIN = "/usr/bin/gpg"
_GNUPG_ROOT = "/opt/app/Informatica/scripts/biday1rpt_horizon"
# Stored exactly as given (spaces allowed); there is no recipient normalisation elsewhere.
GPG_HOME: Dict[str, str] = {
    "DEV": f"{_GNUPG_ROOT}/.gnupg_dev",
    "QA": f"{_GNUPG_ROOT}/.gnupg_qa",
    "PROD": f"{_GNUPG_ROOT}/.gnupg_prd",
}
_NON_PROD_RECIPIENT = "A32E 5183 FE0C 32A5 7C97 A0FE 3F8D 33A0 32A6 2060"
GPG_RECIPIENT: Dict[str, str] = {
    "DEV": _NON_PROD_RECIPIENT,
    "QA": _NON_PROD_RECIPIENT,
    "PROD": "C051 37B0 AFB7 A26F 0DEB FCD3 D63C 3A7B 61CC 7D96",
}

DEFAULT_EXISTS_BEHAVIOR = "overwrite"


def norm_env(env: Optional[str]) -> str:
    e = (env or "").strip().upper()
    return e if e in S3_BASES else "PROD"


def bucket_dir(load_type: Optional[str]) -> str:
    return "history" if str(load_type or "").upper() == "M" else "incremental"


def s3_base(env: Optional[str], target: str) -> Optional[str]:
    return S3_BASES[norm_env(env)].get(str(target or "").strip().lower())


def s3_path(env: Optional[str], target: str, table: str, load_type: Optional[str] = "A") -> Optional[str]:
    """s3://<bucket>/data/bi[/<env>]/<table_name>/<history|incremental>."""
    base = s3_base(env, target)
    t = str(table or "").strip().split(".")[-1].lower()
    if not base or not t:
        return None
    return f"{base}/{t}/{bucket_dir(load_type)}"


def gpg_defaults(env: Optional[str]) -> Dict[str, str]:
    e = norm_env(env)
    return {"gpg_bin": GPG_BIN, "gpg_home": GPG_HOME[e], "recipient": GPG_RECIPIENT[e]}


def constants(env: Optional[str]) -> Dict[str, str]:
    """Derivation constants for the registry (see frontend lib/derive.ts, filter ``s3base``)."""
    e = norm_env(env)
    d = gpg_defaults(e)
    return {
        "env": e,
        "s3_base_cx_prod": S3_BASES[e]["cx-prod"],
        "s3_base_ct_prod": S3_BASES[e]["ct-prod"],
        "gpg_bin": d["gpg_bin"],
        "gpg_home": d["gpg_home"],
        "gpg_recipient": d["recipient"],
    }


def all_envs() -> Dict[str, Dict[str, Any]]:
    return {e: constants(e) for e in ENVS}


# ---------------------------------------------------------------- expected env differences
# Used by the cross-environment compare: these keys are SUPPOSED to differ between
# DEV / QA / PROD, so the "ignore expected environment differences" option hides them.
_S3_URI = re.compile(r"^s3://", re.I)
ENV_KEY_SUFFIXES = ("encryption.gpg_home", "encryption.recipient")


def is_expected_env_difference(path: str, left: Any, right: Any) -> bool:
    """True when ``path`` is an environment-bound key whose values may legitimately differ."""
    p = str(path)
    if any(p.endswith(s) for s in ENV_KEY_SUFFIXES):
        return True
    for v in (left, right):
        if isinstance(v, str) and _S3_URI.match(v.strip()):
            return True            # bucket names / s3_path values
    last = p.rsplit(".", 1)[-1]
    if last in ("bucket", "s3_bucket"):
        return True
    return False
