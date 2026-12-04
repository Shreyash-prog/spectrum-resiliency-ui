"""
Cross-environment config compare (read-only).

PROD releases are verified by comparing the QA config with the PROD one. This
module loads one config from each of two environments - with SELECTs only,
through ``repository.get_config`` under the existing per-request environment
binding and role check - and returns a key-by-key diff:

    added     only on the right
    removed   only on the left
    changed   on both sides, different value
    same      identical

Keys that are *meant* to differ between environments (bucket names / s3 paths,
GPG keyring and recipient) are flagged ``env_expected`` so the UI can hide them
with the "ignore expected environment differences" option. Both sides go through
``config_normalize`` first, so a legacy alias spelling never shows as a difference.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from . import env_defaults, repository
from .config_normalize import normalize_config


def flatten(cfg: Any, prefix: str = "") -> Dict[str, Any]:
    """Leaf path -> value. Lists flatten by index (``destinations[0].s3_path``); empty containers are leaves."""
    out: Dict[str, Any] = {}
    if isinstance(cfg, dict) and cfg:
        for k, v in cfg.items():
            out.update(flatten(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(cfg, list) and cfg:
        for i, v in enumerate(cfg):
            out.update(flatten(v, f"{prefix}[{i}]"))
    else:
        out[prefix] = cfg
    return out


def diff_configs(left: Any, right: Any) -> Dict[str, Any]:
    a, b = flatten(left), flatten(right)
    rows: List[Dict[str, Any]] = []
    for path in sorted(set(a) | set(b)):
        in_a, in_b = path in a, path in b
        if in_a and not in_b:
            status = "removed"
        elif in_b and not in_a:
            status = "added"
        elif a[path] == b[path]:
            status = "same"
        else:
            status = "changed"
        row = {"path": path, "status": status, "left": a.get(path), "right": b.get(path),
               "env_expected": status != "same" and env_defaults.is_expected_env_difference(path, a.get(path), b.get(path))}
        rows.append(row)
    n = lambda st, env=None: sum(1 for r in rows if r["status"] == st and (env is None or r["env_expected"] == env))  # noqa: E731
    differ = sum(1 for r in rows if r["status"] != "same")
    expected = sum(1 for r in rows if r["status"] != "same" and r["env_expected"])
    return {
        "rows": rows,
        "summary": {"total": len(rows), "same": n("same"), "added": n("added"), "removed": n("removed"),
                    "changed": n("changed"), "differ": differ, "env_expected": expected,
                    "differ_excluding_env": differ - expected},
    }


def _load_side(env: str, key: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    from ..request_context import reset_request_env, set_request_env
    token = set_request_env(env)
    try:
        return repository.get_config(key["workflow_nm"], key["mapping_nm"], key["job_nm"],
                                     connection=key.get("connection"))
    finally:
        reset_request_env(token)


def compare_envs(left: Dict[str, Any], right: Dict[str, Any]) -> Dict[str, Any]:
    """``left`` / ``right`` = {env, workflow_nm, mapping_nm, job_nm, [connection]}. Raises LookupError(side) if missing."""
    sides = {}
    for name, spec in (("left", left), ("right", right)):
        env = str(spec["env"]).strip().upper()
        row = _load_side(env, spec)
        if not row:
            raise LookupError(name)
        cfg = row.get("config_json") if isinstance(row.get("config_json"), dict) else {}
        sides[name] = {"env": env, "key": {k: spec[k] for k in ("workflow_nm", "mapping_nm", "job_nm")},
                       "connection": row.get("_source_db") or spec.get("connection"),
                       "last_upd": str(row.get("last_upd_dttm") or ""), "config": normalize_config(cfg)}
    d = diff_configs(sides["left"]["config"], sides["right"]["config"])
    return {"left": {k: v for k, v in sides["left"].items() if k != "config"},
            "right": {k: v for k, v in sides["right"].items() if k != "config"}, **d}
