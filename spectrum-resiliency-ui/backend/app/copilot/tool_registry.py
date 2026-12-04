"""Which tools each engine really has, and which of them a message may use. Read from the two MCP server sources (no server needs to run), cached.

  tools(engine)                 every tool name an engine's MCP server registers ("daa": the Data Analysis Agent's server with Spectrum's tools added under their
                                bridge names; "spectrum": Spectrum's own agent)
  exposed(route, engine)        those minus what the intent router withholds for this message
  unavailable_mentions(text, route, engine)
                                tool names that `text` tells the model to use but that this message cannot call (so a prompt never promises a tool the harness refuses)

The prompts, skills and playbooks are written for both engines; the harness enforces the per-message deny list with --disallowedTools, and a withheld tool fails with
"No such tool available". `tests/test_so_tool_consistency.py` asserts that no prompt the model sees names a tool it cannot call.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional

from . import intent_router

_ROOT = Path(__file__).resolve().parent.parent.parent            # backend/
_CACHE: Dict[str, FrozenSet[str]] = {}


def _decorated(rel: str) -> set:
    out = set()
    try:
        tree = ast.parse((_ROOT / rel).read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return out
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(".tool" in ast.unparse(d) for d in n.decorator_list):
            out.add(n.name)
    return out


def tools(engine: str = "daa") -> FrozenSet[str]:
    key = "daa" if engine == "daa" else "spectrum"
    if key not in _CACHE:
        spec = _decorated("app/copilot/mcp_server.py")
        if key == "spectrum":
            _CACHE[key] = frozenset(spec)
        else:
            from ..daa_bridge import mcp_entry
            daa = _decorated("daa/mcp_server.py")
            bridged = {mcp_entry.RENAME.get(t, t) for t in mcp_entry.SPECTRUM_TOOLS if t in spec}
            _CACHE[key] = frozenset(daa | bridged | {"jira_extract"})
    return _CACHE[key]


def every_tool() -> FrozenSet[str]:
    return tools("daa") | tools("spectrum")


def exposed(route: Optional[Dict[str, Any]], engine: str = "daa") -> FrozenSet[str]:
    return frozenset(tools(engine) - set(intent_router.denied_tools(route, engine)))


def mentions(text: str) -> List[str]:
    """Tool names (of either engine) that `text` names as words."""
    everything = every_tool()
    return sorted(t for t in everything if len(t) > 4 and re.search(r"(?<![A-Za-z0-9_])" + re.escape(t) + r"(?![A-Za-z0-9_])", text or ""))


def unavailable_mentions(text: str, route: Optional[Dict[str, Any]], engine: str = "daa") -> List[str]:
    have = exposed(route, engine)
    return [t for t in mentions(text) if t not in have]


# Spectrum-authored text (skills, playbooks) names Spectrum's tools. The Data Analysis Agent engine has the same capabilities under other names.
_ALIASES = {"daa": {"detect_anomalies": "detect_load_anomalies"}, "spectrum": {"detect_load_anomalies": "detect_anomalies"}}


def localise(text: str, engine: Optional[str]) -> str:
    """Rewrite tool names in Spectrum-authored guidance to the names this engine has (find_tables / search_columns are search_schema in the Data Analysis Agent)."""
    if not text or not engine:
        return text
    out = text
    if engine == "daa":
        out = re.sub(r"\bfind_tables\b(?:\s*(?:,|/|and|or)\s*)\bsearch_columns\b", "search_schema", out)
        out = re.sub(r"\bsearch_columns\b(?:\s*(?:,|/|and|or)\s*)\bfind_tables\b", "search_schema", out)
        out = re.sub(r"\b(?:find_tables|search_columns)\b", "search_schema", out)
        out = re.sub(r"(search_schema)(?:\s*(?:,|/|and|or)\s*search_schema)+", r"\1", out)
    for old, new in _ALIASES.get(engine, {}).items():
        out = re.sub(r"(?<![A-Za-z0-9_])" + re.escape(old) + r"(?![A-Za-z0-9_])", new, out)
    return out


def none_available(text: str, route: Optional[Dict[str, Any]], engine: Optional[str]) -> bool:
    """True when the text names tools and not one of them can be called in this message by this engine (a playbook that cannot be followed)."""
    if not engine:
        return False
    names = mentions(localise(text, engine))
    if not names:
        return False
    have = exposed(route, engine)
    return not any(n in have for n in names)
