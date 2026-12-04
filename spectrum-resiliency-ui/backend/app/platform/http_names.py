"""File names that go into a Content-Disposition header: whatever a person typed (a report title, an uploaded file name) is made safe first."""
from __future__ import annotations

import re

_BAD = re.compile(r'[\x00-\x1f\x7f"\\/:*?<>|;]+')


def safe_filename(name: object, default: str = "download", limit: int = 120) -> str:
    """No quotes, slashes, control characters (CR/LF included), no leading dots; at most `limit` characters; never empty."""
    s = _BAD.sub("_", str(name or "")).strip().strip(".").strip()
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"_{2,}", "_", s)
    return (s[:limit].rstrip(" ._") or default)
