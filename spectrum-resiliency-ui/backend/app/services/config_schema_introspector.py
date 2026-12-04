"""
CONFIG_JSON schema introspector.

Reads the most recent N configs from CHARTER.INFA_PROCESS_METADATA_CFG and
synthesises a JSON-schema-like description of every leaf path it finds. The
front-end uses this to render input controls for fields that nobody has
written form code for yet — when the EH framework adds a new attribute, the
first config that uses it teaches the form to support it.

Output shape:

    {
        "configs_sampled": 123,
        "schema": {
            "load.type":                  {"type":"string","values":["A","M"], "frequency": 0.98, ...},
            "compliance.classification":  {"type":"string","values":["INTERNAL","RESTRICTED"], "frequency": 0.34, ...},
            "retention.days":             {"type":"number","min":30,"max":3650, "frequency": 0.34, ...},
            "tags":                       {"type":"array<string>","enum_values":["pii","ops"], "frequency": 0.12, ...},
            ...
        }
    }
"""

from __future__ import annotations

import json
import re
import time
import threading
from typing import Any, Dict, List, Optional, Tuple

from ..config import settings
from ..database import get_connection
from ..utils.logger import get_logger


log = get_logger("config_schema")

# 60-second TTL so the form loads fast and we don't hammer Oracle on every keystroke
_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None, "key": None}
_CACHE_LOCK = threading.Lock()
_CACHE_TTL = 60.0

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?)?$")


# --------------------------------------------------------------- type inference

def _scalar_type(v: Any) -> str:
    if v is None:                                    return "null"
    if isinstance(v, bool):                          return "boolean"
    if isinstance(v, (int, float)):                  return "number"
    if isinstance(v, str):
        if _DATE_RE.match(v):                        return "date"
        return "string"
    if isinstance(v, list):                          return "array"
    if isinstance(v, dict):                          return "object"
    return "unknown"


def _walk(obj: Any, prefix: str, leaves: Dict[str, List[Any]],
          mapping_seen: Optional[Dict[str, set]] = None,
          mapping_nm: Optional[str] = None) -> None:
    """
    Walk obj and emit (path, observed-value) pairs into `leaves`.
    Lists of scalars/dicts are kept as a single leaf at their parent path
    so the UI can render them as multi-selects or array editors.

    v40 — also accumulates the source MAPPING_NM (string) per path into
    `mapping_seen`, so the aggregator can later report which mapping-suffix
    groups (_eh, _s3, etc.) each field was observed in.
    """
    if isinstance(obj, dict):
        for k, v in obj.items():
            path = f"{prefix}.{k}" if prefix else k
            _walk(v, path, leaves, mapping_seen, mapping_nm)
    else:
        leaves.setdefault(prefix, []).append(obj)
        if mapping_seen is not None and mapping_nm:
            mapping_seen.setdefault(prefix, set()).add(mapping_nm)


# --------------------------------------------------------------- aggregation

def _aggregate(observations: Dict[str, List[Any]],
               total: int,
               mapping_seen: Optional[Dict[str, set]] = None,   # v40
               ) -> Dict[str, Dict[str, Any]]:
    """Turn lists of observed values per path into a typed schema entry.

    v40 — frameworks per field. If `mapping_seen` is provided, each output
    entry gets a `frameworks: ["eh"|"s3"|"other"]` field showing which
    mapping-suffix groups it was observed in. Frontend uses this to
    filter the panel based on the form's framework.
    """
    out: Dict[str, Dict[str, Any]] = {}
    for path, vals in observations.items():
        if total <= 0:
            continue
        non_null = [v for v in vals if v is not None]
        types = {_scalar_type(v) for v in non_null} or {"null"}
        # Normalise: if every observed value is the same type, surface that.
        # If mixed, prefer non-null types.
        types.discard("null")
        primary = next(iter(types)) if len(types) == 1 else "mixed"

        entry: Dict[str, Any] = {
            "path":      path,
            "type":      primary,
            "frequency": round(len(non_null) / total, 3),
            "samples":   total,
            "examples":  non_null[:3],
        }

        if primary == "string" or primary == "date":
            distinct = sorted({str(v) for v in non_null})
            if len(distinct) <= 20:
                entry["enum_values"] = distinct       # render as dropdown
            entry["max_length"] = max((len(str(v)) for v in non_null), default=0)

        elif primary == "number":
            nums = [v for v in non_null if isinstance(v, (int, float))]
            if nums:
                entry["min"] = min(nums)
                entry["max"] = max(nums)
                # Keep dropdown if low cardinality (e.g. partition_id 0..7)
                distinct = sorted(set(nums))
                if len(distinct) <= 12:
                    entry["enum_values"] = distinct

        elif primary == "boolean":
            entry["enum_values"] = [True, False]

        elif primary == "array":
            # Inspect array element types and union the values seen
            elem_types: set = set()
            union_vals: set = set()
            list_lens: List[int] = []
            arrays: List[list] = [v for v in non_null if isinstance(v, list)]
            for arr in arrays:
                list_lens.append(len(arr))
                for el in arr:
                    elem_types.add(_scalar_type(el))
                    if isinstance(el, (str, int, float, bool)):
                        union_vals.add(el)
            elem_types.discard("null")
            elem_type = next(iter(elem_types)) if len(elem_types) == 1 else "mixed"
            entry["type"]    = f"array<{elem_type}>"
            entry["max_len"] = max(list_lens) if list_lens else 0
            if union_vals and len(union_vals) <= 30:
                # Sort numerically when possible, else lexically
                try:
                    entry["enum_values"] = sorted(union_vals)
                except TypeError:
                    entry["enum_values"] = sorted(map(str, union_vals))

        # v40 — frameworks per field: classify the mappings this path was
        # seen in by their suffix pattern. Multiple suffixes possible per
        # path (a field could appear in both _eh and _s3 configs).
        if mapping_seen is not None:
            mappings = mapping_seen.get(path, set())
            fw_set = set()
            for nm in mappings:
                n = (nm or "").lower()
                if "_eh" in n:
                    fw_set.add("eh")
                if "_s3" in n:
                    fw_set.add("s3")
            if not fw_set and mappings:
                fw_set.add("other")
            entry["frameworks"] = sorted(fw_set)

        out[path] = entry
    return out


# --------------------------------------------------------------- public API

def introspect_config_schema(limit: int = 200,
                             force: bool = False, framework: str | None = None) -> Dict[str, Any]:
    """
    Read up to `limit` recent CONFIG_JSON rows and return an inferred schema.
    Cached for 60s; pass `force=True` to bypass.
    """
    # v39 — framework filter in SQL + cache key.
    # framework='eh'  → only mappings whose name contains '_eh'
    # framework='s3'  → only mappings whose name contains '_s3'
    # framework=None  → all configs (legacy behavior)
    fw = (framework or "").strip().lower() or None
    if fw not in (None, "eh", "s3"):
        fw = None                              # ignore garbage values
    cache_key = f"limit={limit}|fw={fw or 'all'}"
    with _CACHE_LOCK:
        if (not force
                and _CACHE["data"]
                and _CACHE["key"] == cache_key
                and time.time() - _CACHE["ts"] < _CACHE_TTL):
            return _CACHE["data"]

    tt = settings.target_table
    # v39 — Oracle 11g-safe: ORDER BY in a subquery, ROWNUM outside.
    # WHERE clause goes inside the inner SELECT so ORDER BY + LIMIT compose
    # correctly. LOWER() on both sides for case-insensitive match.
    if fw == "eh":
        where_clause = " WHERE LOWER(MAPPING_NM) LIKE '%_eh%'"
    elif fw == "s3":
        where_clause = " WHERE LOWER(MAPPING_NM) LIKE '%_s3%'"
    else:
        where_clause = ""
    # v40 — fetch MAPPING_NM alongside CONFIG_JSON so we can record per-path
    # mapping-suffix observations. The frontend uses these to filter by
    # framework regardless of any backend WHERE clause.
    where_clause = ""    # v40 — kept for compat; SQL filter is no longer
                         # the source of truth — frontend filters by per-path
                         # `frameworks` metadata instead.
    sql = (
        f"SELECT CONFIG_JSON, MAPPING_NM FROM ("
        f"  SELECT CONFIG_JSON, MAPPING_NM FROM {tt['schema']}.{tt['table']}"
        f"  ORDER BY LAST_UPD_DTTM DESC"
        f") WHERE ROWNUM <= :n"
    )

    observations: Dict[str, List[Any]] = {}
    sampled = 0

    try:
        with get_connection() as conn, conn.cursor() as cur:
            cur.execute(sql, {"n": int(limit)})
            mapping_seen: Dict[str, set] = {}    # v40 — per-path mapping_nm tracker
            for raw, mapping_nm in cur:
                if raw is None:
                    continue
                if hasattr(raw, "read"):
                    try:
                        raw = raw.read()
                    except Exception:                 # noqa: BLE001
                        continue
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8", errors="replace")
                if not isinstance(raw, str) or not raw.strip():
                    continue
                try:
                    cfg = json.loads(raw)
                except Exception:                     # noqa: BLE001
                    # Try the malformed-JSON repair from repository._coerce_config_json
                    repaired = raw.replace("\\'", "'")
                    try:
                        cfg = json.loads(repaired)
                    except Exception:                 # noqa: BLE001
                        continue
                if not isinstance(cfg, dict):
                    continue
                sampled += 1
                _walk(cfg, "", observations, mapping_seen, mapping_nm)   # v40 — frameworks per field
    except Exception as exc:                          # noqa: BLE001
        log.warning("Schema introspection query failed: %s", exc)
        return {"configs_sampled": 0, "schema": {}, "error": str(exc)}

    schema = _aggregate(observations, sampled, mapping_seen=mapping_seen)   # v40
    result = {
        "configs_sampled": sampled,
        "schema": schema,
    }
    with _CACHE_LOCK:
        _CACHE.update({"ts": time.time(), "data": result, "key": cache_key})
    return result


def invalidate_cache() -> None:
    """Force the next call to re-query Oracle. Hooked into config save handlers."""
    with _CACHE_LOCK:
        _CACHE.update({"ts": 0.0, "data": None, "key": None})
