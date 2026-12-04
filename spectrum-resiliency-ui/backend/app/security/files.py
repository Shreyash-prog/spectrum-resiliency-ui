"""Generated files and reports (HTML, PDF, DOCX, XLSX, PPTX, CSV, TXT, MD, SQL, JSON, SVG, images).

  scrub_content(content, where)    the content a builder is about to render: strings, dicts and lists, secrets replaced with [redacted: type]
  scrub_bytes(kind, data, where)   text-based outputs (html, csv, txt, md, sql, json, svg) after rendering: secrets replaced; HTML also loses external
                                   script / image / stylesheet / frame references and gets a no-network Content-Security-Policy when it has none
  safe_filename(name)              a plain file name: no path, no control characters, no leading dots, bounded
Binary formats (PDF, DOCX, XLSX, PPTX, PNG) are protected by scrubbing their INPUT, because the bytes are compressed.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, List, Optional, Tuple

from . import redact as _redact

TEXT_KINDS = {"html", "htm", "csv", "txt", "md", "sql", "json", "svg", "yaml", "yml", "xml"}
_CSP = ("default-src 'none'; img-src data: blob:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; font-src data:; connect-src 'none'; "
        "form-action 'none'; base-uri 'none'; frame-src 'none'; object-src 'none'")
_EXT_TAG = re.compile(r"<(script|img|link|iframe|embed|object|source|video|audio|track|input)\b([^>]*?)\b(src|href|data|poster)\s*=\s*([\"']?)\s*(?:https?:)?//[^\"'\s>]*\4([^>]*)>(?:\s*</\1>)?", re.I | re.S)
_EXT_LINK_OK = re.compile(r"<link\b[^>]*\brel\s*=\s*[\"']?(?:canonical|alternate)", re.I)
_CSS_URL = re.compile(r"url\(\s*[\"']?(?:https?:)?//[^)]*\)", re.I)
_IMPORT = re.compile(r"@import\s+(?:url\()?\s*[\"']?(?:https?:)?//[^;]*;", re.I)


def _audit(where: str, found: list, actor: str) -> None:
    if found:
        try:
            from . import chat_guard
            chat_guard.audit_event(actor, "OUTPUT_REDACTED", f"{where}:{','.join(sorted(set(found)))}")
        except Exception:                                              # noqa: BLE001
            pass


def scrub_content(content: Any, where: str = "file", actor: str = "") -> Any:
    """Never raises: when the scrub itself fails the content is replaced by a short refusal notice (fail closed)."""
    if content is None or isinstance(content, (bytes, bytearray, int, float, bool)):
        return content
    try:
        out, found = _redact.redact_obj(content, pii="grouped")
        _audit(where, found, actor)
        return out
    except Exception:                                                  # noqa: BLE001
        return "[withheld: this content could not be checked for credentials]"


def strip_external(html: str) -> Tuple[str, int]:
    n = 0

    def drop(m: "re.Match[str]") -> str:
        nonlocal n
        if m.group(1).lower() == "link" and _EXT_LINK_OK.match(m.group(0)):
            return m.group(0)
        n += 1
        return "<!-- external resource removed -->"
    html = _EXT_TAG.sub(drop, html)
    html, k1 = _CSS_URL.subn("none", html)
    html, k2 = _IMPORT.subn("", html)
    return html, n + k1 + k2


_SHIPPED: Optional[List[str]] = None


def shipped_scripts() -> List[str]:
    """The exact text of the scripts and styles this product puts inside its own pages (the chart library, the chart builder, the report's interactive
    layer). They are code we ship, not content: scanning them as content rewrote `_placeToken=function(...)` inside the chart library into a redaction
    mark, the library stopped loading and every chart in the HTML report was an empty box."""
    global _SHIPPED
    if _SHIPPED is None:
        out: List[str] = []
        try:
            from daa import _paths
            folders = [_paths.BUNDLED_STATIC / "vendor", _paths.BUNDLED_STATIC, _paths.STATIC / "vendor", _paths.STATIC, Path(_paths.__file__).resolve().parent / "render" / "assets"]
        except Exception:                                              # noqa: BLE001
            folders = []
        seen = set()
        for d in folders:
            try:
                files = sorted(x for x in d.iterdir() if x.suffix in (".js", ".css") and x.is_file())
            except OSError:
                continue
            for f in files:
                try:
                    t = f.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                if len(t) >= 400 and t not in seen:
                    seen.add(t); out.append(t)
        _SHIPPED = sorted(out, key=len, reverse=True)
    return _SHIPPED


def _shield(text: str) -> Tuple[str, List[str]]:
    """Take the shipped scripts out of a page (verbatim matches only) and leave a neutral mark for each; _unshield puts them back untouched."""
    kept: List[str] = []
    for asset in shipped_scripts():
        if asset in text:
            text = text.replace(asset, f"/*@@spectrum-shipped-{len(kept)}@@*/")
            kept.append(asset)
    return text, kept


def _unshield(text: str, kept: List[str]) -> str:
    for i, asset in enumerate(kept):
        text = text.replace(f"/*@@spectrum-shipped-{i}@@*/", asset)
    return text


def scrub_bytes(kind: str, data: bytes, where: str = "file", actor: str = "") -> bytes:
    k = (kind or "").lower().lstrip(".")
    if k not in TEXT_KINDS or not isinstance(data, (bytes, bytearray)):
        return data
    try:
        text = bytes(data).decode("utf-8")
    except UnicodeDecodeError:
        return data
    try:
        kept: List[str] = []
        if k in ("html", "htm"):
            text, kept = _shield(text)                                 # our own library code is not content
        text, found = _redact.redact_text(text, pii="grouped")
        _audit(where, found, actor)
        if k in ("html", "htm"):
            text, _n = strip_external(text)
            if not re.search(r"http-equiv\s*=\s*[\"']?content-security-policy", text, re.I):
                meta = f'<meta http-equiv="Content-Security-Policy" content="{_CSP}">'
                text = re.sub(r"(?i)(<head\b[^>]*>)", lambda m: m.group(1) + meta, text, count=1) if re.search(r"(?i)<head\b", text) else meta + text
            text = _unshield(text, kept)
        return text.encode("utf-8")
    except Exception:                                                  # noqa: BLE001
        return b"[withheld: this file could not be checked for credentials]"


def safe_filename(name: str, default: str = "file") -> str:
    base = os.path.basename(str(name or "").replace("\\", "/"))
    base = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]+", "_", base).strip(" .")
    base = re.sub(r"^\.+", "", base)
    return (base[:120] or default)
