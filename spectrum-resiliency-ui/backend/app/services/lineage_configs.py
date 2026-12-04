"""Lineage the framework configs state: the steps that run outside Informatica mappings and are written down in INFA_PROCESS_METADATA_CFG.

Why:   the ETL repository ends at the staging table. LINE_SALES_INT is loaded by a mapping; the step into LINE_SALES is the EH framework's stored
       procedure, and the files sent to S3 are the export framework's. Neither is in the repository, so the lineage showed the first as "inferred from
       the name" and did not show the second at all. Both are stated in the config rows (checked on the real table, 27 Nov).
What:  EH row            source.table -> target.table                         "EH load"
       TABLE_TO_S3 row   source.table -> "S3 files: <table>"                   "File export"
       with the workflow, the command task (MAPPING_NM) and the job name of the row, and whether the row is active.
Where: read-only, through the same repository code as the Configurations pages, for the environment the lineage is asked in. Nothing is stored;
       the edges are kept in memory for ten minutes. SO_LINEAGE_CONFIGS=0 switches it off.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, List, Tuple

ORIGIN = "Framework config"
TTL = 600
_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_LOCK = threading.Lock()


def enabled() -> bool:
    return (os.environ.get("SO_LINEAGE_CONFIGS") or "1").strip().lower() not in ("0", "off", "false", "no")


def _get(cfg: Any, *path: str) -> Any:
    for k in path:
        if not isinstance(cfg, dict):
            return None
        cfg = cfg.get(k)
    return cfg


def from_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Config rows -> edges in the shape the lineage walk follows (source_key / target_key as lineage_supplied.key gives them)."""
    from . import lineage_supplied as ls
    out: List[Dict[str, Any]] = []
    seen = set()
    for r in rows:
        cfg = r.get("config_json")
        if not isinstance(cfg, dict):
            continue
        src = tgt = how = ""
        mode = str(cfg.get("mode") or "").upper()
        if mode == "TABLE_TO_S3":
            src = str(_get(cfg, "table_to_s3_config", "source", "table") or "")
            tgt = f"S3 files: {src.split('.')[-1].lower()}" if src else ""
            how = "File export to S3 (export framework, outside Informatica mappings)"
        elif not mode:
            src, tgt = str(_get(cfg, "source", "table") or ""), str(_get(cfg, "target", "table") or "")
            how = "EH load: staging table into the final table (stored procedure, outside Informatica mappings)"
        if not src or not tgt or ls.key(src) == ls.key(tgt):
            continue
        active = str(r.get("is_active") or "").upper() != "N"
        k = (ls.key(src), ls.key(tgt), r.get("mapping_nm"))
        if k in seen:
            continue
        seen.add(k)
        out.append({"source": src.split(".")[-1].upper() if ls.is_table(src) else src, "target": tgt.split(".")[-1].upper() if ls.is_table(tgt) else tgt,
                    "source_key": ls.key(src), "target_key": ls.key(tgt), "origin": ORIGIN, "how": how + ("" if active else " · the config row is inactive"),
                    "folder": None, "workflow": r.get("workflow_nm"), "worklet": None, "session": r.get("mapping_nm"), "mapping": r.get("job_nm"),
                    "instance": src.split(".")[-1].upper(), "repository": "INFA_PROCESS_METADATA_CFG",
                    # the statement the EH load runs on the staging table (its checks): shown as this step's load logic. A config never holds a credential here.
                    **({"logic": str(cfg.get("dq_sql") or cfg.get("DQ_SQL"))[:80_000]} if not mode and (cfg.get("dq_sql") or cfg.get("DQ_SQL")) else {})})
    return out


def edges(env: str) -> List[Dict[str, Any]]:
    """The config-stated edges of this environment; [] when switched off or when the metadata table cannot be read."""
    if not enabled():
        return []
    env = str(env or "").upper()
    with _LOCK:
        hit = _CACHE.get(env)
        if hit and time.time() - hit[0] < TTL:
            return hit[1]
    out: List[Dict[str, Any]] = []
    token = None
    try:
        # The repository code reads the environment bound to the request. A lineage is often traced on a worker thread, where nothing is bound and the server
        # default would be read instead: bind the lineage's own environment for this read, so two environments are never mixed.
        from .. import request_context as rc
        from ..database import is_known_env
        if is_known_env(env):
            token = rc.set_request_env(env)
            from . import repository
            out = from_rows(repository.list_all(max_rows=5000))
    except Exception:  # noqa: BLE001 - a help: the lineage is still answered from the ETL repository
        out = []
    finally:
        if token is not None:
            try:
                rc.reset_request_env(token)
            except Exception:  # noqa: BLE001
                pass
    with _LOCK:
        _CACHE[env] = (time.time(), out)
    return out


def forget() -> None:
    with _LOCK:
        _CACHE.clear()
