"""
The frontend engine for visuals.

  native   -> the validated render_chart spec (the chat draws it with ECharts; documents get the matplotlib / Chromium PNG)
  scripted -> one self-contained HTML page: D3 (and ECharts when the template needs it) inlined from static/vendor,
              the template library static/visual-templates.js, the prepared data and options as JSON, the theme as CSS
              variables; the template redraws on resize (chat card -> viewer -> new tab)
  custom   -> Claude's HTML/JS wrapped by html_report.wrap_authored_html (libs inlined, external refs stripped) with
              window.__DAA_DATA__ = {columns, rows, theme, title} injected before the page's own script
Both pages are served sandboxed (main.py CSP) and work offline. render_png() gives a snapshot for documents.
"""
from __future__ import annotations

import html as _html
import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional

log = logging.getLogger("daa.visuals.frontend")
from .._paths import STATIC, static_path


def _vendor(name: str) -> str:
    return static_path("vendor", name).read_text(encoding="utf-8")


def _templates_js() -> str:
    return (STATIC / "visual-templates.js").read_text(encoding="utf-8")


CSS = """
:root{--accent:%(accent)s;--ink:%(ink)s;--muted:%(muted)s;--line:%(line)s;--bg:%(bg)s;--panel:%(panel)s;--font:%(font)s}
*{box-sizing:border-box}html,body{margin:0;height:100%%;background:var(--bg);color:var(--ink);font-family:var(--font)}
.daa-visual{position:relative;width:100%%;height:100%%;min-height:260px;display:flex;flex-direction:column;padding:10px 12px 8px}
.daa-visual .ttl{font-size:15px;font-weight:600;letter-spacing:-.005em;color:var(--ink);margin:0 0 2px;line-height:1.25}
.daa-visual .sub{font-size:12px;color:var(--muted);margin:0 0 6px}
.daa-visual .stage{flex:1;min-height:200px;position:relative}
.daa-visual svg{display:block;font-family:var(--font)}
.daa-visual .note{font-size:11.5px;color:var(--muted);margin-top:6px}
.daa-tip{position:absolute;pointer-events:none;background:var(--panel);color:var(--ink);border:1px solid var(--line);border-radius:10px;padding:7px 10px;font-size:12px;box-shadow:0 10px 30px rgba(0,0,0,.16);opacity:0;transition:opacity .08s;z-index:5;max-width:280px;line-height:1.35;backdrop-filter:saturate(180%%) blur(20px);-webkit-backdrop-filter:saturate(180%%) blur(20px)}
.daa-tip b{color:var(--accent)}
.daa-legend{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:11.5px;color:var(--muted);margin:4px 0 0}
.daa-legend span i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;vertical-align:-1px}
.daa-axis text{fill:var(--muted);font-size:11px}.daa-axis line,.daa-axis path{stroke:var(--line)}
.daa-grid line{stroke:var(--line)}
.daa-err{color:#C7271C;font-size:13px;padding:12px;white-space:pre-wrap}
.daa-toolbar{position:absolute;right:10px;top:8px;display:flex;gap:6px;opacity:.6}.daa-toolbar:hover{opacity:1}
.daa-toolbar button{border:0;background:var(--panel);color:var(--ink);border-radius:6px;font-size:11px;padding:3px 8px;cursor:pointer;font-family:inherit}
@media print{.daa-toolbar{display:none}}
"""


def _theme_css(theme: Dict[str, Any]) -> str:
    dark = bool(theme.get("dark"))
    font = theme.get("font") or ""
    font_css = (json.dumps(font) + ",") if font else ""
    return CSS % {"accent": theme.get("accent") or "#0076BC", "ink": "#F5F5F7" if dark else "#1D1D1F", "muted": "#98989D" if dark else "#6E6E73", "line": "#3A3A3C" if dark else "#E5E5EA",
                  "bg": "#1C1C1E" if dark else "#FFFFFF", "panel": "rgba(44,44,46,.92)" if dark else "rgba(255,255,255,.92)",
                  "font": font_css + '-apple-system,BlinkMacSystemFont,"SF Pro Text",Inter,"Segoe UI",system-ui,Helvetica,Arial,sans-serif'}


def render_scripted(man: Dict[str, Any]) -> bytes:
    payload = {"template": man["template"], "data": man["data"], "options": man.get("options") or {}, "theme": man["theme"], "title": man.get("title", ""), "subtitle": man.get("subtitle", ""), "note": man.get("note", "")}
    data_json = json.dumps(payload, default=str).replace("</", "<\\/")
    libs = "<script>" + _vendor("d3.min.js") + "</script>"
    if man.get("lib") == "echarts":
        libs += "<script>" + _vendor("echarts.min.js") + "</script>"
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_html.escape(man.get('title') or 'Visual')}</title><style>{_theme_css(man['theme'])}</style>{libs}<script>{_templates_js()}</script></head>
<body><div class="daa-visual" id="daa-visual"><div class="ttl">{_html.escape(man.get('title') or '')}</div>{('<div class="sub">' + _html.escape(man['subtitle']) + '</div>') if man.get('subtitle') else ''}
<div class="stage" id="stage"></div>{('<div class="note">' + _html.escape(man['note']) + '</div>') if man.get('note') else ''}</div>
<script>window.__DAA_DATA__ = {data_json};
(function(){{ function go(){{ try {{ DAA_VISUALS.mount(document.getElementById('stage'), window.__DAA_DATA__); }} catch (e) {{ document.getElementById('stage').innerHTML = '<div class="daa-err">' + String(e && e.message || e).replace(/</g,'&lt;') + '</div>'; console.error(e); }} }}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', go); else go(); }})();</script></body></html>"""
    return page.encode("utf-8")


def render_custom(man: Dict[str, Any], user_id: int, conversation_id: int) -> bytes:
    from ..render import html_report
    payload = {"columns": man["data"]["columns"], "rows": man["data"]["rows"], "theme": man["theme"], "title": man.get("title", "")}
    boot = "<script>window.__DAA_DATA__ = " + json.dumps(payload, default=str).replace("</", "<\\/") + ";</script>"
    style = f"<style>{_theme_css(man['theme'])}</style>"
    doc = man["html"]
    if "<html" in doc.lower() and "<head" in doc.lower():
        doc = doc.replace("<head>", "<head>" + style + boot, 1) if "<head>" in doc else doc.replace("</head>", style + boot + "</head>", 1)
    else:
        doc = style + boot + doc
    return html_report.wrap_authored_html(doc, None, theme=None, images=None, user_id=user_id, conversation_id=conversation_id, libs=man.get("libs") or ["d3"])


def render_png(page_html: bytes, height: int = 520, width: int = 1100) -> Optional[bytes]:
    try:
        from .. import browser
        if not browser.available():
            return None
        return browser.html_png(page_html.decode("utf-8", "ignore"), width, max(300, int(height)))
    except Exception as exc:  # noqa: BLE001
        log.info("visual png failed: %s", exc)
        return None
