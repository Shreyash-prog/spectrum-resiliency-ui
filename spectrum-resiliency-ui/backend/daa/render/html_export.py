"""Self-contained interactive HTML: the report template plus a layer that adds light/dark mode, colour palettes, per-chart tools and table heat.

* enhance(html) turns any report page this product renders into the interactive page: a content-security policy that blocks every remote load
  (nothing is fetched; a script runs only with this file's nonce), the top bar, the layer's CSS and script, and the palette data.
* render_export(model) builds a standalone page from an export model (charts, tables, KPIs, narrative, query appendix, what changed).
Everything is inlined, so the file works offline. Model output and data are escaped before they reach the page; JSON embedded in script tags
has < > & and the line separators escaped so no payload can close the tag or open a comment.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import secrets
from pathlib import Path
from typing import Any, Dict, List, Optional

from .._paths import STATIC
from . import common, export_model, html_report, normalise, palettes

ASSETS = Path(__file__).parent / "assets"
_CACHE: Dict[str, str] = {}


def _asset(name: str) -> str:
    if name not in _CACHE:
        _CACHE[name] = (ASSETS / name).read_text(encoding="utf-8")
    return _CACHE[name]


def safe_json(obj: Any) -> str:
    """JSON that is safe inside <script>: nothing in it can end the element, start an HTML comment or break a JS string."""
    s = json.dumps(obj, default=str, ensure_ascii=False)
    return (s.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


_TRUST = re.compile(r"\{(verified|inferred|open)\}", re.I)
_TRUST_CLASS = {"verified": ("v", "Verified"), "inferred": ("i", "Inferred"), "open": ("o", "Open")}


def trust_chips(markup: str) -> str:
    """{verified} / {inferred} / {open} in already-escaped report HTML become labelled chips (code blocks are left alone)."""
    parts = re.split(r"(<pre\b.*?</pre>|<script\b.*?</script>)", markup, flags=re.S | re.I)
    for i in range(0, len(parts), 2):
        parts[i] = _TRUST.sub(lambda m: f'<span class="trust {_TRUST_CLASS[m.group(1).lower()][0]}">{_TRUST_CLASS[m.group(1).lower()][1]}</span>', parts[i])
    return "".join(parts)


TOOLBAR = ('<div class="dx-bar" role="toolbar" aria-label="Display options"><span class="dx-title">Display</span>'
           '<button id="dx-theme" type="button" aria-pressed="false"><span class="dx-tl">Dark mode</span></button>'
           '<label><span class="dx-lbl">Colours</span> <select id="dx-palette" aria-label="Chart colours"></select></label><span id="dx-swatches" aria-hidden="true"></span>'
           '<p id="dx-note"></p><div id="dx-live" class="sr-only" role="status" aria-live="polite"></div></div>')

_EARLY = ("var t=null;try{t=localStorage.getItem('daa-theme')}catch(e){}"
          "if(t!=='dark'&&t!=='light')t=window.__DAA_DEFAULT_THEME__||((window.matchMedia&&matchMedia('(prefers-color-scheme: dark)').matches)?'dark':'light');"
          "document.documentElement.setAttribute('data-theme',t);")


def csp(nonce: str) -> str:
    return (f"default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:; script-src 'nonce-{nonce}'; "
            "base-uri 'none'; form-action 'none'")


def palette_payload() -> List[Dict[str, Any]]:
    return [{k: p[k] for k in ("id", "name", "note", "patterns", "light", "dark", "status")} for p in palettes.PALETTES]


def build_stamp() -> str:
    """Which code built this file: the release at the top of the changelog and whether the chart builder is the current one. Shown when a chart cannot be drawn."""
    ver = "?"
    try:
        from pathlib import Path
        for line in (Path(__file__).resolve().parents[3] / "docs" / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()[:12]:
            m = re.match(r"^##\s+(\d+\.\d+\.\d+)", line)
            if m:
                ver = m.group(1)
                break
    except Exception:  # noqa: BLE001
        pass
    try:
        from .._paths import STATIC as _st, BUNDLED_STATIC as _bs
        spec = (_st / "echarts-spec.js").read_text(encoding="utf-8")
        ver += "; chart builder " + ("current" if "function repair(" in spec else "OLD") + ("" if _st == _bs else f" from {_st}")
    except Exception:  # noqa: BLE001
        ver += "; chart builder unreadable"
    return ver


def enhance(doc: Any, default_palette: str = palettes.DEFAULT, theme: Optional[str] = None) -> bytes:
    """Add the interactive layer and the remote-load-blocking policy to a rendered report page."""
    s = doc.decode("utf-8") if isinstance(doc, (bytes, bytearray)) else str(doc)
    nonce = secrets.token_urlsafe(18)
    s = re.sub(r'<script(?![^>]*\btype="application/json")(?![^>]*\bnonce=)', f'<script nonce="{nonce}"', s)
    dflt = f"window.__DAA_DEFAULT_THEME__={safe_json(theme)};" if theme in ("light", "dark") else ""
    head = (f'<meta http-equiv="Content-Security-Policy" content="{csp(nonce)}">'
            f'<script nonce="{nonce}">{dflt}{_EARLY}</script>')
    s = s.replace("<head>", "<head>" + head, 1) if "<head>" in s else head + s
    style = f"<style>{_asset('interactive.css')}</style>"
    s = s.replace("</head>", style + "</head>", 1) if "</head>" in s else style + s
    s = s.replace("<body>", "<body>" + TOOLBAR, 1) if "<body>" in s else TOOLBAR + s
    boot = (f'<script nonce="{nonce}">window.__DAA_BUILD__={safe_json(build_stamp())};</script>'
            f'<script nonce="{nonce}">window.__DAA_PALETTES__={safe_json(palette_payload())};window.__DAA_DEFAULT_PALETTE__={safe_json(default_palette)};</script>'
            f'<script nonce="{nonce}">{_asset("interactive.js")}</script>')
    k = s.rfind("</body>")                      # the LAST one: the inlined chart library itself contains the text "</body>"
    s = s[:k] + boot + s[k:] if k >= 0 else s + boot
    return s.encode("utf-8")


def _query_html(q: Dict[str, Any]) -> str:
    bits = [b for b in (f"{q['env']}/{q['db']}".strip("/"), f"{q['row_count']:,} rows" if q.get("row_count") is not None else "",
                        f"{q['elapsed_ms']} ms" if q.get("elapsed_ms") else "", q.get("executed_at", "")) if b]
    head = html.escape(f"Query {q['query_id']}" + (f" — {q['purpose']}" if q.get("purpose") else ""))
    return (f'<details class="q"><summary>{head}</summary><div class="qm">{html.escape(" · ".join(bits))}</div>'
            f'<pre class="code">{html_report.sql_html(q.get("sql", ""))}</pre></details>')


def render_export(m: "export_model.Model") -> bytes:
    from jinja2 import BaseLoader, Environment, select_autoescape
    ctx = html_report._Ctx()
    sections: List[Dict[str, Any]] = []
    sid = 0

    def add(title: str, blocks: List[str], cls: str = "", auto: bool = False) -> None:
        nonlocal sid
        if blocks:
            sid += 1
            sections.append({"id": f"s{sid}", "title": normalise.clean_text(title), "blocks": blocks, "auto": auto})

    if m.what_changed.strip():
        add("What changed", [html_report.markdown_html(m.what_changed)])
    if m.kpis:
        add("Key figures", [html_report.kpis_html(m.kpis)])
    body: List[str] = []
    placed: set = set()
    for node in common.parse_markdown(m.markdown):
        if node["type"] == "chartref" and 0 <= node["index"] < len(m.charts):
            placed.add(node["index"]); body.append(ctx.chart(m.charts[node["index"]], m.charts[node["index"]].get("title", "")))
        elif node["type"] == "imageref":
            continue
        else:
            body.append(html_report.markdown_html(html_report._node_md(node)))
    rest = [c for i, c in enumerate(m.charts) if i not in placed]
    add("Summary" if m.markdown.strip() else ("Chart" if len(rest) == 1 else "Charts"), body + [ctx.chart(c, c.get("title", "")) for c in rest], auto=not m.markdown.strip())
    for t in m.tables:
        add(t["name"], [html_report.table_html(t["name"], t, t.get("caption", ""))])
    if m.queries:
        add("Queries behind this", ['<p class="md">Every query that produced the numbers above.</p>'] + [_query_html(q) for q in m.queries])
    rep = {"title": m.title, "subtitle": m.subtitle, "env": m.env, "db": m.db, "audience": "", "sections": sections}
    env_ = Environment(loader=BaseLoader(), autoescape=select_autoescape(default=True, default_for_string=True))
    lay = html_report.page_layout(m.title, m.subtitle, sections, [], ctx.charts)
    out = env_.from_string(html_report.TEMPLATE).render(
        rep=rep, sections=sections, appendix=[], **lay, css=html_report.CSS, js=html_report.JS, charts=ctx.charts, charts_json=safe_json(ctx.charts),
        echarts=html_report._vendor("echarts.min.js") if ctx.charts else "",
        spec_js=(STATIC / "echarts-spec.js").read_text(encoding="utf-8") if ctx.charts else "", mermaid="", has_diagrams=False,
        meta_line="  ·  ".join(b for b in (f"{m.env} / {m.db}".strip(" /"), dt.datetime.now().strftime("%d %b %Y %H:%M")) if b),
        generated=dt.datetime.now().strftime("%d %b %Y %H:%M"), **html_report._theme_bits(0, 0, None))
    return enhance(out, default_palette=m.palette["id"], theme=m.theme)
