"""A Jira search result small enough for a chat tool: one short row per issue, a total, a way to page, and a hint when the query is too broad.

The agent only needs to SEE which issues matched (key, summary, status, owner, dates). Descriptions, comments and custom fields come from
jira_issue for the few that matter, and big pulls go through jira_extract (a dataset), never through the chat result.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

DEFAULT_PAGE = 25
MAX_PAGE = 50
MAX_CHARS = 12_000                  # under the tool-result cap (mcp_server.MAX_CHARS = 14,000) with room for the envelope

_NARROWERS = re.compile(r"\b(project|status|statuscategory|assignee|reporter|created|updated|resolved|resolution|key|issuekey|sprint|fixversion|component|labels?|priority|issuetype|type)\b\s*(=|!=|in|not in|>=|<=|>|<|~|is|was|changed)", re.I)
_TEXT = re.compile(r"\btext\s*~", re.I)


def broad_hint(jql: str, total: Optional[int] = None) -> Optional[str]:
    """A sentence when the query will match far more than the person means: free text with nothing to narrow it, or a very large total."""
    j = jql or ""
    has_narrow = bool(_NARROWERS.search(re.sub(r'"[^"]*"', '""', j)))
    if _TEXT.search(j) and not has_narrow:
        return ("Broad query: free text on its own matches every issue that mentions a word. Add project = KEY, a status or a date window "
                "(updated >= -30d), and join exact strings with AND (an error code AND the workflow or table name).")
    if total is not None and total > 200:
        return (f"{total} matches is too many to read. Narrow it: add project = KEY, updated >= -30d, a status, or AND another exact string; "
                "never search on a common column name alone. Page with start_at if you really need more.")
    return None


def _row(i: Dict[str, Any], browse: str) -> Dict[str, Any]:
    return {"key": i.get("key", ""), "summary": str(i.get("summary") or "")[:160], "status": i.get("status") or "", "assignee": i.get("assignee") or "",
            "priority": i.get("priority") or "", "type": i.get("type") or "", "created": str(i.get("created") or "")[:10], "updated": str(i.get("updated") or "")[:10],
            "resolution": i.get("resolution") or "", **({"url": browse + i["key"]} if browse and i.get("key") else {})}


def compact_search(res: Any, jql: str, start_at: int, browse: str = "", max_chars: int = MAX_CHARS) -> Dict[str, Any]:
    """`res` is the QueryResult from jira.search (its .jira holds {total, issues}). Returns the envelope the agent reads."""
    j = getattr(res, "jira", None) or {}
    issues: List[Dict[str, Any]] = list(j.get("issues") or [])
    total = int(j.get("total") or len(issues))
    rows = [_row(i, browse) for i in issues[:MAX_PAGE]]
    env = {"query_id": res.query_id, "sql": res.sql, "source": res.source, "tables": res.tables, "columns": ["KEY", "SUMMARY", "STATUS", "ASSIGNEE", "UPDATED"],
           "env": res.env, "elapsed_ms": res.elapsed_ms, "retrieved_at": res.retrieved_at, "purpose": res.purpose, "total": total, "start_at": int(start_at or 0), "browse_url": browse}
    room = max_chars - 900                                           # the note and the hint are added after the rows are chosen
    while rows and len(json.dumps({**env, "issues": rows}, ensure_ascii=False, default=str)) > room:
        rows.pop()
    shown = len(rows)
    nxt = int(start_at or 0) + shown
    more = nxt < total
    env.update(issues=rows, shown=shown, row_count=shown, truncated=more, next_start_at=nxt if more else None)
    msg = f"showing {shown} of {total}" + ("; narrow the JQL, or page with start_at=%d" % nxt if more else "")
    env["note"] = msg
    h = broad_hint(jql, total)
    if h:
        env["hint"] = h
    return env
