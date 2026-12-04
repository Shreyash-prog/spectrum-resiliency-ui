"""
Load-time clean-up of CONFIG_JSON: one key per meaning.

Older configs (and the old form) carried the same setting under two names. The
framework reads only one of each pair, so the Studio keeps that one and migrates
the other on load (and again on save, so it is never written back):

  EH      DQ_SQL                      -> dq_sql
          source.additional_filter_sql-> source.extra_where
  Ora2S3  source.select_columns       -> source.select_list      (the select list is the single source of columns)
          source.additional_filter_sql-> source.extra_where
          source.order_by_sql         -> source.order_by

``order_by`` and ``extra_where`` stay: the framework catalog marks both as read by the code
(tools/catalog/ora2s3_catalog.json, code_ref L3025 / L3043) - only their alias spellings go.

A value already present under the surviving key always wins; the duplicate is dropped.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional, Tuple

_EMPTY = (None, "", [], {})

# (duplicate, survivor) relative to the block that holds them
_EH_ROOT: List[Tuple[str, str]] = [("DQ_SQL", "dq_sql")]
_EH_SOURCE: List[Tuple[str, str]] = [("additional_filter_sql", "extra_where")]
_S3_SOURCE: List[Tuple[str, str]] = [
    ("select_columns", "select_list"),
    ("additional_filter_sql", "extra_where"),
    ("order_by_sql", "order_by"),
]
_ENC_KEYS = ("gpg_bin", "gpg_home", "recipient")


def _move(d: Dict[str, Any], dup: str, keep: str) -> bool:
    if dup not in d:
        return False
    val = d.pop(dup)
    if d.get(keep) in _EMPTY and val not in _EMPTY:
        d[keep] = val
    return True


def _is_s3(cfg: Dict[str, Any]) -> bool:
    return bool(cfg.get("mode")) or "table_to_s3_config" in cfg or "s3_to_s3_config" in cfg


def normalize_config(cfg: Any, framework: Optional[str] = None) -> Any:
    """Return a cleaned deep copy (the input is never mutated). Non-dict input comes back unchanged."""
    if not isinstance(cfg, dict):
        return cfg
    out = copy.deepcopy(cfg)
    s3 = (framework == "s3") if framework else _is_s3(out)
    if not s3:
        for dup, keep in _EH_ROOT:
            _move(out, dup, keep)
        src = out.get("source")
        if isinstance(src, dict):
            for dup, keep in _EH_SOURCE:
                _move(src, dup, keep)
        return out
    for block_name in ("table_to_s3_config", "s3_to_s3_config"):
        block = out.get(block_name)
        if not isinstance(block, dict):
            continue
        src = block.get("source")
        if isinstance(src, dict):
            for dup, keep in _S3_SOURCE:
                _move(src, dup, keep)
        enc = block.get("encryption")
        # Encryption off => the key settings are not required and not emitted unless somebody set them.
        if isinstance(enc, dict) and enc.get("enabled") is False:
            for k in _ENC_KEYS:
                if enc.get(k) in ("", None):
                    enc.pop(k, None)
    return out


def duplicates_in(cfg: Any) -> List[str]:
    """Paths of alias keys still present (for tests and the lint info line)."""
    found: List[str] = []
    if not isinstance(cfg, dict):
        return found
    for dup, _ in _EH_ROOT:
        if dup in cfg:
            found.append(dup)
    src = cfg.get("source")
    if isinstance(src, dict):
        found += [f"source.{d}" for d, _ in _EH_SOURCE if d in src]
    for b in ("table_to_s3_config", "s3_to_s3_config"):
        s = (cfg.get(b) or {}).get("source") if isinstance(cfg.get(b), dict) else None
        if isinstance(s, dict):
            found += [f"{b}.source.{d}" for d, _ in _S3_SOURCE if d in s]
    return found
