"""Interactive data-lineage viewer: one self-contained HTML file (no network, no libraries).

  build_html(data) -> bytes    the page: the stylesheet, the lineage data as JSON, then the viewer script

The stylesheet and the script are put into the page VERBATIM. app.security.files shields shipped assets from the credential scan only when their text
appears in the page byte for byte, so nothing here may template, trim or minify them.
"""
from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any, Dict

_ASSETS = Path(__file__).parent / "assets"


def _asset(name: str) -> str:
    return (_ASSETS / name).read_text(encoding="utf-8")


def _json_for_script(data: Dict[str, Any]) -> str:
    """JSON that is safe inside a <script> element: no way to close the element, open a comment, or break a line in old script parsers."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)
    return text.replace("</", "<\\/").replace("<!--", "\\u003c!--").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def build_html(data: dict) -> bytes:
    data = data if isinstance(data, dict) else {}
    title = str(data.get("title") or "Data lineage")
    parts = [
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n',
        f"<title>{html.escape(title)}</title>\n",
        "<style>", _asset("lineage_view.css"), "</style>\n</head>\n<body>\n",
        '<div id="lineage-app"></div>\n<noscript><p style="padding:20px">This lineage view needs JavaScript to draw the graph.</p></noscript>\n',
        '<script type="application/json" id="lineage-data">', _json_for_script(data), "</script>\n",
        "<script>", _asset("lineage_view.js"), "</script>\n</body>\n</html>\n",
    ]
    return "".join(parts).encode("utf-8")
