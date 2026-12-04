"""
Ora2S3 — auto-build a SELECT list from a source table's column metadata.

The 8 production samples follow a consistent pattern:
  • DATE / TIMESTAMP columns → wrapped in TO_CHAR(_, 'YYYY-MM-DD')
  • Everything else          → identity (column name as-is, alias = name)

This module returns a list of {expr, alias, data_type, nullable} that the
frontend can render and the user can edit before saving.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


# Oracle data types that need TO_CHAR wrapping for clean text-file output.
_DATE_LIKE = {"DATE", "TIMESTAMP", "TIMESTAMP WITH TIME ZONE",
              "TIMESTAMP(0)", "TIMESTAMP(3)", "TIMESTAMP(6)", "TIMESTAMP(9)"}


def _is_date_like(data_type: str) -> bool:
    if not data_type:
        return False
    dt = data_type.upper()
    if dt in _DATE_LIKE:
        return True
    # Catch parameterised TIMESTAMP types
    return dt.startswith("TIMESTAMP")


def suggest_select_expr(column_name: str, data_type: str) -> str:
    """Return a sensible default expression for one source column."""
    name = column_name.upper()
    if _is_date_like(data_type):
        return f"TO_CHAR({name}, 'YYYY-MM-DD')"
    return name


def build_select_list(columns: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    `columns` is the list returned by oracle_metadata.get_columns():
        [{column_name, data_type, data_length, data_precision, data_scale,
          nullable, is_pk, ...}, ...]

    Returns the per-column SELECT projection in the order they appear in
    the source table — the caller can reorder / filter / rename in the UI.
    """
    out: List[Dict[str, Any]] = []
    for c in columns:
        name = (c.get("column_name") or "").upper()
        if not name:
            continue
        dtype = (c.get("data_type") or "").upper()
        out.append({
            "expr":      suggest_select_expr(name, dtype),
            "alias":     name,
            "data_type": dtype,
            "nullable":  bool(c.get("nullable", True)),
        })
    return out
