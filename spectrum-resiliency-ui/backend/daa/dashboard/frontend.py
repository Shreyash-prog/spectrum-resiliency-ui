"""
The look-and-feel engine: a build manifest -> one self-contained HTML dashboard.

Everything the page needs is inlined (ECharts, the chart spec helper the chat uses, D3 for anything custom, the
dashboard runtime, the manifest as JSON), so the file opens offline, in a new tab, in the side viewer and inside the
chat card, and prints cleanly. Five themes (spectrum, dark, minimal, executive, paper), two densities, a 12-column
responsive grid, a KPI strip, a filter bar, cross-filter chip, drill modal, per-panel PNG/CSV, print stylesheet.
render_png() takes a screenshot with Chromium for the chat preview / report use when a browser is available.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional

from .. import images

log = logging.getLogger("daa.dashboard.frontend")
from .._paths import STATIC, static_path

CSS = r"""
:root{--accent:#0076BC;--font:-apple-system,BlinkMacSystemFont,"SF Pro Text",Inter,"Segoe UI Variable Text","Segoe UI",system-ui,Helvetica,Arial,sans-serif;
  --bg:#F5F5F7;--panel:#FFFFFF;--ink:#1D1D1F;--muted:#6E6E73;--line:#E5E5EA;--navy:#1D1D1F;--good:#1B8A3C;--bad:#C7271C;--warn:#B35C00;--chip:#F2F2F7;--shadow:0 1px 2px rgba(0,0,0,.04),0 1px 1px rgba(0,0,0,.02);--radius:12px;--r-inner:8px;--gap:14px;--pad:16px}
html.dark{--bg:#000000;--panel:#1C1C1E;--ink:#F5F5F7;--muted:#98989D;--line:#3A3A3C;--navy:#F5F5F7;--good:#30D158;--bad:#FF6961;--warn:#FFB340;--chip:#2C2C2E;--shadow:0 1px 2px rgba(0,0,0,.3)}
html.theme-minimal{--bg:#FFFFFF;--panel:#FFFFFF;--line:#E5E5EA;--shadow:none;--radius:8px;--r-inner:6px}
html.theme-minimal .panel{border:1px solid var(--line)}
html.theme-executive{--bg:#F6F7F9;--navy:#0B1E3A;--radius:12px}
html.theme-executive .kpi-value{font-size:38px}
html.theme-executive header.top{background:linear-gradient(120deg,#0B1E3A,var(--accent));color:#fff}
html.theme-executive header.top h1,html.theme-executive header.top .sub,html.theme-executive header.top .meta{color:#fff}
html.theme-paper{--bg:#FBF8F2;--panel:#FFFDF8;--ink:#2B2A28;--muted:#6E6A63;--line:#E7E0D3;--navy:#2B2A28;--font:Georgia,"Times New Roman",serif}
html.corners-square{--radius:2px}
html.density-compact{--gap:8px;--pad:10px}
html.density-compact .kpi-value{font-size:24px}
*{box-sizing:border-box}html,body{margin:0;background:var(--bg);color:var(--ink);font-family:var(--font);font-size:14px;line-height:1.45;-webkit-font-smoothing:antialiased}
a{color:var(--accent)}
.wrap{max-width:1600px;margin:0 auto;padding:var(--gap) calc(var(--gap) + 4px) 40px}
header.top{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;padding:6px 2px 12px}
header.top .brand{display:flex;align-items:center;gap:12px}
header.top img.logo{max-height:38px;max-width:180px}
header.top h1{margin:0;font-size:22px;font-weight:700;letter-spacing:-.015em;color:var(--navy);line-height:1.2}
header.top .sub{margin:2px 0 0;color:var(--muted);font-size:13.5px}
header.top .meta{color:var(--muted);font-size:12px;margin-top:4px}
header.top.compact h1{font-size:17px}header.top.compact .sub{display:none}
.top-actions{display:flex;gap:6px;align-items:center;flex-wrap:wrap;justify-content:flex-end}
.btn{border:0;background:var(--chip);color:var(--ink);border-radius:var(--r-inner);padding:6px 11px;font-size:12.5px;font-weight:500;cursor:pointer;font-family:inherit}
.btn:hover{background:var(--line)}.btn.ghost{background:transparent}
.ib{border:0;background:transparent;color:var(--muted);border-radius:6px;padding:2px 7px;font-size:11.5px;cursor:pointer;line-height:1.4;font-family:inherit}
.ib:hover{color:var(--ink);background:var(--chip)}
.filters{display:flex;flex-wrap:wrap;gap:10px 14px;align-items:flex-end;background:var(--panel);border-radius:var(--radius);padding:10px 14px;margin-bottom:var(--gap);box-shadow:var(--shadow)}
.filters:empty{display:none}
.filter{display:flex;flex-direction:column;gap:3px;font-size:12px;color:var(--muted)}.filter .frow{display:flex;align-items:center;gap:6px}
.filter select,.filter input{font:inherit;color:var(--ink);background:var(--chip);border:1px solid transparent;border-radius:var(--r-inner);padding:5px 8px;min-width:140px}
.filter select:focus,.filter input:focus{outline:none;border-color:var(--accent);box-shadow:0 0 0 3px rgba(0,113,227,.25)}
.filter .flabel{font-weight:500;font-size:11.5px}
#cross-chip{background:var(--accent);color:#fff;border-color:transparent}
.kpis{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:var(--gap);margin-bottom:var(--gap)}
.kpi{background:var(--panel);border-radius:var(--radius);padding:14px var(--pad) 10px;box-shadow:var(--shadow);min-height:118px;display:flex;flex-direction:column;position:relative;overflow:hidden}
.kpi::before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;background:var(--accent);opacity:.9;display:none}
.kpi-label{font-size:12.5px;color:var(--muted);font-weight:500;display:flex;justify-content:space-between;align-items:center}
.kpi-value{font-size:30px;font-weight:700;letter-spacing:-.02em;color:var(--navy);line-height:1.15;margin:4px 0 2px;font-variant-numeric:tabular-nums}
.kpi-delta{font-size:12px;color:var(--muted);min-height:18px}
.chip{display:inline-block;border-radius:999px;padding:1px 8px;font-weight:600;font-size:11.5px;background:var(--chip);color:var(--ink)}
.chip.good{background:rgba(52,199,89,.14);color:var(--good)}.chip.bad{background:rgba(255,59,48,.12);color:var(--bad)}.chip.neutral{background:var(--chip)}
.kpi-spark{margin-top:auto;height:36px}.kpi-spark svg{width:100%;height:36px;display:block}
.info{display:inline-block;width:16px;height:16px;border-radius:50%;border:1px solid var(--line);font-size:10px;text-align:center;line-height:14px;color:var(--muted);cursor:help;font-style:italic;font-family:Georgia,serif}
.grid{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:var(--gap);grid-auto-rows:minmax(calc(var(--row) * 1px),auto)}
.panel{background:var(--panel);border-radius:var(--radius);box-shadow:var(--shadow);display:flex;flex-direction:column;min-width:0;grid-row:span var(--h,1);min-height:calc(var(--row) * var(--h,1) * 1px)}
.panel-head{display:flex;align-items:flex-start;justify-content:space-between;gap:8px;padding:12px var(--pad) 4px}
.panel-head h3{margin:0;font-size:14px;font-weight:600;letter-spacing:-.005em;color:var(--navy)}
.panel-sub{margin:1px 0 0;font-size:12px;color:var(--muted)}
.panel-actions{display:flex;gap:2px;opacity:.55;transition:opacity .15s}.panel:hover .panel-actions{opacity:1}
.panel-body{flex:1;min-height:0;display:flex;flex-direction:column;padding:0 6px 4px}
.panel-body .chart{flex:1;min-height:200px;width:100%}
.panel-body.text{padding:4px var(--pad) 14px;overflow:auto;font-size:13.5px}
.panel-body.text h3,.panel-body.text h4,.panel-body.text h5{color:var(--navy);margin:8px 0 4px}.panel-body.text p{margin:6px 0}.panel-body.text code{background:var(--chip);padding:1px 4px;border-radius:3px}
.panel-foot{padding:2px var(--pad) 10px;font-size:11px;color:var(--muted)}
.panel.max{position:fixed;inset:12px;z-index:50;grid-row:auto}
body.has-max::after{content:"";position:fixed;inset:0;background:rgba(3,10,20,.45);z-index:40}
.tbl-bar{display:flex;gap:10px;align-items:center;padding:4px var(--pad) 6px;font-size:12px}
.tbl-bar input{flex:1;font:inherit;color:var(--ink);background:var(--chip);border:1px solid transparent;border-radius:var(--r-inner);padding:5px 8px;min-width:120px}
.tbl-scroll{overflow:auto;flex:1;min-height:0;padding:0 8px}
table.data{border-collapse:collapse;width:100%;font-size:12.5px;font-variant-numeric:tabular-nums}
table.data th{position:sticky;top:0;background:var(--panel);color:var(--muted);font-weight:600;font-size:12px;text-align:left;padding:6px 8px;cursor:pointer;white-space:nowrap;border-bottom:1px solid var(--line);box-shadow:0 1px 0 var(--line)}
table.data tbody tr:nth-child(even) td{background:var(--chip)}
table.data td{padding:4px 8px;border-bottom:1px solid var(--line);white-space:nowrap;max-width:360px;overflow:hidden;text-overflow:ellipsis}
table.data td.num,table.data th.num{text-align:right}table.data tbody tr:hover{background:var(--chip)}
.pager{display:flex;justify-content:flex-end;gap:4px;padding:4px var(--pad) 8px}
footer.foot{margin-top:24px;color:var(--muted);font-size:12px;display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap}
details.sources{margin-top:10px;font-size:12px;color:var(--muted)}details.sources summary{cursor:pointer}details.sources pre{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:8px 10px;overflow:auto;font-size:11.5px;color:var(--ink)}
.page-nav{display:inline-flex;gap:2px;margin:0 0 var(--gap);background:var(--chip);border-radius:var(--r-inner);padding:2px;flex-wrap:wrap}
.page-nav .tab{border:0;background:transparent;color:var(--muted);padding:5px 14px;font:inherit;font-weight:500;font-size:13px;cursor:pointer;border-radius:6px}
.page-nav .tab:hover{color:var(--ink)}.page-nav .tab.on{color:var(--ink);font-weight:600;background:var(--panel);box-shadow:0 1px 2px rgba(0,0,0,.12)}
.page{display:none}.page.active{display:block}body.printing .page{display:block;break-before:page}body.printing .page:first-of-type{break-before:auto}
.page-title{margin:0 0 6px;font-size:17px;color:var(--navy)}.page-note{margin:0 0 10px;color:var(--muted);font-size:13px}
header.top img.brand-img{max-height:var(--hi,44px);max-width:240px;display:block}
.header-band{display:flex;justify-content:center;padding:6px 0 10px}.header-band img{max-height:var(--hi,56px);max-width:420px}
footer.foot img.brand-img{max-height:var(--hi,28px);max-width:200px;display:block}
body.watermark::before{content:"";position:fixed;inset:0;background:var(--wm) center/min(60vw,520px) no-repeat;opacity:var(--wm-opacity,.06);pointer-events:none;z-index:0}
.wrap{position:relative;z-index:1}
@media print{.page-nav{display:none !important}.page{display:block;break-before:page}.page:first-of-type{break-before:auto}body.watermark::before{position:absolute}}
.modal{position:fixed;inset:0;background:rgba(3,10,20,.55);display:flex;align-items:center;justify-content:center;z-index:60;padding:24px}
.modal.hidden,.hidden{display:none}
.modal-card{background:var(--panel);color:var(--ink);border-radius:var(--radius);max-width:1100px;width:100%;max-height:85vh;display:flex;flex-direction:column;box-shadow:var(--shadow)}
.modal-head{display:flex;justify-content:space-between;align-items:center;padding:12px 16px;border-bottom:1px solid var(--line);font-weight:600;color:var(--navy)}
.modal{backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px)}
.modal-body{overflow:auto;padding:8px 16px 16px}
.muted{color:var(--muted)}
html.kpi-plain .kpi{box-shadow:none;background:transparent;padding-left:0}html.kpi-plain .kpi::before{display:none}
html.kpi-accent .kpi{background:var(--accent);color:#fff}html.kpi-accent .kpi::before{display:none}html.kpi-accent .kpi-label,html.kpi-accent .kpi-delta,html.kpi-accent .kpi-value{color:#fff}html.kpi-accent .chip{background:rgba(255,255,255,.18);color:#fff}
html.kpi-bars .kpi{border-top:4px solid var(--accent)}html.kpi-bars .kpi::before{display:none}
html.kpi-stripe .kpi::before{display:block}
.kpi.tone-bad::before,.kpi.tone-warn::before,.kpi.tone-good::before{display:block}.kpi.tone-bad::before{background:var(--bad)}.kpi.tone-warn::before{background:#FF9500}.kpi.tone-good::before{background:var(--good)}
.kpi .kpi-flag{font-size:11px;font-weight:600;border-radius:999px;padding:1px 7px;margin-left:6px}.kpi .kpi-flag.bad{background:rgba(255,59,48,.14);color:var(--bad)}.kpi .kpi-flag.warn{background:rgba(255,149,0,.18);color:var(--warn)}.kpi .kpi-flag.good{background:rgba(52,199,89,.14);color:var(--good)}
.kpis.cols-2{grid-template-columns:repeat(2,1fr)}.kpis.cols-3{grid-template-columns:repeat(3,1fr)}.kpis.cols-4{grid-template-columns:repeat(4,1fr)}.kpis.cols-5{grid-template-columns:repeat(5,1fr)}.kpis.cols-6{grid-template-columns:repeat(6,1fr)}
header.top img.title-mark{max-height:var(--tm,28px);margin-right:4px}
body.bg-image::after{content:"";position:fixed;inset:0;background:var(--bgimg) center/var(--bgfit) no-repeat;pointer-events:none;z-index:0}
.panel-num{display:inline-block;min-width:18px;height:18px;border-radius:9px;background:var(--chip);color:var(--navy);font-size:11px;text-align:center;line-height:18px;margin-right:6px;font-weight:700}
.panel.standalone{min-height:0;grid-row:auto;margin-bottom:var(--gap)}.panel.divider{background:transparent;box-shadow:none;min-height:0;grid-row:auto}.grid+.grid{margin-top:var(--gap)}.grid:empty{display:none}.panel.divider .panel-head{padding:14px 2px 2px;border-bottom:2px solid var(--accent)}.panel.divider .panel-head h3{font-size:16px}.panel.divider .panel-body{padding:4px 2px 0}
.panel.highlights .panel-body{padding:4px var(--pad) 12px}.panel.highlights li{margin:4px 0}
.breadcrumb{display:flex;gap:6px;align-items:center;font-size:12px;color:var(--muted);padding:0 var(--pad) 2px;flex-wrap:wrap}.breadcrumb button{border:0;background:var(--chip);color:var(--navy);border-radius:999px;padding:1px 8px;font-size:11.5px;cursor:pointer}
table.data td.heat{color:var(--ink)}table.data tr.totals td{font-weight:700;border-top:2px solid var(--line);background:var(--chip)}
table.data td.neg{color:var(--bad)}table.data td.pos{color:var(--good)}
.kpi-value .pre,.kpi-value .suf{font-size:.6em;font-weight:600;color:var(--muted);margin:0 2px}
@media (max-width:900px){.grid{grid-template-columns:repeat(6,minmax(0,1fr))}.panel{grid-column:span 6 !important}}
@media (max-width:600px){.grid{grid-template-columns:1fr}.panel{grid-column:span 1 !important}.kpis{grid-template-columns:repeat(2,1fr)}header.top{flex-direction:column}}
@media print{html{--bg:#fff;--shadow:none}.wrap{max-width:none;padding:0}.filters,.top-actions,.panel-actions,.pager,.tbl-bar,#cross-chip{display:none !important}.panel,.kpi{break-inside:avoid;border:1px solid var(--line)}.grid{grid-auto-rows:auto}.panel-body .chart{min-height:260px}}
"""

TEMPLATE = """<!doctype html>
<html lang="en" style="--row:{row_height}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>{favicon}
<style>{css}</style>{theme_css}
<script>{echarts}</script>
<script>{spec_js}</script>
{d3}
<script>window.__DAA_DASHBOARD__ = {manifest};</script>
</head><body{body_attrs}>
<div class="wrap">
{header_band}<header class="top {header_class}">
  <div class="brand">{logo}<div><h1>{title_mark}{title}</h1>{subtitle}<div class="meta">{meta}</div></div></div>
  <div class="top-actions">{header_image_right}<span id="filter-count" class="muted"></span><button id="cross-chip" class="btn hidden" type="button" title="Clear the cross-filter"></button>
    <button id="theme-toggle" class="btn ghost" type="button">Dark</button><button id="print" class="btn ghost" type="button">Print</button></div>
</header>
<div id="filters" class="filters"></div>
<nav id="page-nav" class="page-nav"></nav>
<div id="pages"></div>
<footer class="foot">{footer_image_left}<span>{footer}</span><span>{generated}</span>{footer_image_right}</footer>
{sources}
</div>
<div id="modal" class="modal hidden"><div class="modal-card"><div class="modal-head"><span id="modal-title"></span><button class="btn ghost" type="button" data-close>Close</button></div><div id="modal-body" class="modal-body"></div></div></div>
<script>{runtime}</script>
</body></html>
"""


def _vendor(name: str) -> str:
    return static_path("vendor", name).read_text(encoding="utf-8")


def render_html(manifest: Dict[str, Any], user_id: int = 0, conversation_id: int = 0, with_d3: bool = False) -> bytes:
    d = manifest["dashboard"]
    th = d.get("theme") or {}
    lay = d.get("layout") or {}
    logo = ""
    if th.get("logo_data_url"):
        logo = f'<img class="logo" src="{th["logo_data_url"]}" alt="logo">'
    elif th.get("logo") and user_id and not th.get("header_image"):
        try:
            data, ext = images.resolve(user_id, conversation_id, th["logo"])
            logo = f'<img class="logo" src="{images.data_url(data, ext)}" alt="logo">'
        except Exception as exc:  # noqa: BLE001
            log.info("dashboard logo not loaded: %s", exc)
    header_band = header_right = footer_left = footer_right = ""
    hi = th.get("header_image") or {}
    if hi.get("data_url"):
        tag = f'<img class="brand-img" style="--hi:{int(hi.get("height") or 44)}px" src="{hi["data_url"]}" alt="brand">'
        if hi.get("position") == "left" and not logo:
            logo = tag
        elif hi.get("position") == "center":
            header_band = f'<div class="header-band">{tag}</div>'
        else:
            header_right = tag
    fi = th.get("footer_image") or {}
    if fi.get("data_url"):
        tag = f'<img class="brand-img" style="--hi:{int(fi.get("height") or 28)}px" src="{fi["data_url"]}" alt="brand">'
        if fi.get("position") == "right":
            footer_right = tag
        else:
            footer_left = tag
    wm = th.get("watermark") or {}
    body_attrs = ""
    body_classes, body_styles = [], []
    if wm.get("data_url"):
        body_classes.append("watermark"); body_styles.append(f"--wm:url({wm['data_url']});--wm-opacity:{float(wm.get('opacity') or 0.06)}")
    bgi = th.get("background_image") or {}
    if bgi.get("data_url"):
        body_classes.append("bg-image"); body_styles.append(f"--bgimg:url({bgi['data_url']});--bgfit:{'cover' if bgi.get('fit') == 'cover' else 'contain'}")
    if body_classes:
        body_attrs = f' class="{" ".join(body_classes)}" style="{";".join(body_styles)}"'
    footer_image_left, footer_image_right = footer_left, footer_right
    meta_bits = [f"{d.get('env', '')} / {d.get('db', '')}".strip(" /"), d.get("audience") or "", "interactive" if (d.get("interactivity") or {}).get("mode") != "static" else "snapshot"]
    if th.get("header_text"):
        meta_bits = [th["header_text"]]
    tm = th.get("title_mark") or {}
    title_mark = f'<img class="title-mark" style="--tm:{int(tm.get("height") or 28)}px" src="{tm["data_url"]}" alt="">' if tm.get("data_url") else ""
    fav = th.get("favicon") or {}
    favicon = f'<link rel="icon" href="{fav["data_url"]}">' if fav.get("data_url") else ""
    theme_css = theme_overrides(th, lay)
    srcs = manifest.get("sources") or []
    sources_html = ""
    if srcs and lay.get("footer", True) and lay.get("sources", True):
        items = "".join(f"<p><strong>{html.escape(s['dataset'])}</strong> · {html.escape(str(s.get('rows') or 0))} rows"
                        + (f" · query {s['query_id']}" if s.get("query_id") else "") + (f" · {html.escape(s.get('purpose') or '')}" if s.get("purpose") else "")
                        + (f"<pre>{html.escape(s['sql'][:3000])}</pre>" if s.get("sql") else "") + "</p>" for s in srcs)
        sources_html = f'<details class="sources"><summary>Data sources ({len(srcs)}) — every number traces to these extracts</summary>{items}</details>'
    header_class = {"compact": "compact", "none": "hidden"}.get(lay.get("header", "full"), "")
    manifest_json = json.dumps(manifest, default=str, ensure_ascii=False).replace("</", "<\\/")
    page = TEMPLATE.format(
        row_height=int(lay.get("row_height") or 300), title=html.escape(d.get("title") or "Dashboard"), css=CSS, echarts=_vendor("echarts.min.js"),
        spec_js=(STATIC / "echarts-spec.js").read_text(encoding="utf-8"), d3=(f"<script>{_vendor('d3.min.js')}</script>" if with_d3 and (STATIC / 'vendor' / 'd3.min.js').exists() else ""),
        manifest=manifest_json, header_class=header_class, logo=logo, header_band=header_band, header_image_right=header_right,
        footer_image_left=footer_image_left, footer_image_right=footer_image_right, body_attrs=body_attrs,
        subtitle=(f'<p class="sub">{html.escape(d["subtitle"])}</p>' if d.get("subtitle") else ""), meta="  ·  ".join(b for b in meta_bits if b),
        footer=html.escape(th.get("footer_text") or d.get("notes") or d.get("purpose") or "Spectrum Data Analysis Agent"), title_mark=title_mark, favicon=favicon, theme_css=theme_css,
        generated="Built " + dt.datetime.now().strftime("%d %b %Y %H:%M") + f" · v{d.get('version', 1)}" + (" · data as extracted (snapshot)" if (d.get("interactivity") or {}).get("mode") == "static" else ""),
        sources=sources_html, runtime=(STATIC / "dashboard-runtime.js").read_text(encoding="utf-8"))
    return page.encode("utf-8")


def theme_overrides(th: Dict[str, Any], lay: Dict[str, Any]) -> str:
    """A <style> block for the v5.9 theme keys (colours, type scale, fonts) and the user's extra CSS."""
    rules = []
    root = []
    if th.get("background"):
        root.append(f"--bg:{th['background']}")
    if th.get("panel_bg"):
        root.append(f"--panel:{th['panel_bg']}")
    if th.get("text_color"):
        root.append(f"--ink:{th['text_color']}")
    if th.get("heading_color"):
        root.append(f"--navy:{th['heading_color']}")
    if root:
        rules.append("html{" + ";".join(root) + "}")
    if th.get("font_scale"):
        fs = float(th["font_scale"])
        rules.append(f"html,body{{font-size:{14 * fs:.1f}px}}.kpi-value{{font-size:{30 * fs:.0f}px}}header.top h1{{font-size:{22 * fs:.0f}px}}.panel-head h3{{font-size:{14 * fs:.1f}px}}")
    if th.get("heading_font"):
        hf = json.dumps(str(th["heading_font"])[:60])
        rules.append(f"header.top h1,.panel-head h3,.page-title,.kpi-value{{font-family:{hf},var(--font)}}")
    if th.get("custom_css"):
        rules.append(str(th["custom_css"]))
    return ("<style>" + "\n".join(rules) + "</style>") if rules else ""


def render_xlsx(manifest: Dict[str, Any]) -> bytes:
    """The data behind the dashboard: one sheet per panel (its cube, aggregated as the page shows it) and per KPI,
    plus a Sources sheet with the SQL. XlsxWriter, no formulas, nothing executed."""
    import io
    import xlsxwriter
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    head = wb.add_format({"bold": True, "bg_color": "#E8F1F9", "font_color": "#032A50", "border": 1, "border_color": "#D7E3EF"})
    num = wb.add_format({"num_format": "#,##0.##"})
    used: set = set()

    def name(s: str) -> str:
        n = "".join(ch for ch in str(s) if ch not in "[]:*?/\\")[:28] or "sheet"
        base, i = n, 2
        while n.lower() in used:
            n = f"{base[:25]}_{i}"; i += 1
        used.add(n.lower())
        return n
    ws = wb.add_worksheet(name("KPIs"))
    ws.write_row(0, 0, ["KPI", "Value", "Previous", "Delta", "Delta %", "Note"], head)
    for i, k in enumerate(manifest.get("kpis") or [], start=1):
        ws.write(i, 0, k.get("label", "")); ws.write(i, 1, k.get("value"), num); ws.write(i, 2, k.get("previous"), num); ws.write(i, 3, k.get("delta"), num); ws.write(i, 4, k.get("delta_pct"), num); ws.write(i, 5, k.get("compare_note") or k.get("value_note") or "")
    ws.set_column(0, 0, 28); ws.set_column(1, 4, 14); ws.set_column(5, 5, 40)
    for p in manifest.get("panels") or []:
        cube = p.get("cube")
        if not cube or not cube.get("rows"):
            continue
        ws = wb.add_worksheet(name(p.get("title") or p["id"]))
        cols = cube.get("show") or cube["columns"]
        idx = [cube["columns"].index(c) for c in cols]
        ws.write_row(0, 0, cols, head)
        for r_i, r in enumerate(cube["rows"][:100000], start=1):
            for c_i, i in enumerate(idx):
                v = r[i]
                if isinstance(v, (int, float)):
                    ws.write_number(r_i, c_i, v, num)
                else:
                    ws.write(r_i, c_i, "" if v is None else str(v))
        ws.autofilter(0, 0, max(1, min(len(cube["rows"]), 100000)), max(0, len(cols) - 1))
        ws.freeze_panes(1, 0)
        ws.set_column(0, len(cols), 16)
    ws = wb.add_worksheet(name("Sources"))
    ws.write_row(0, 0, ["Dataset", "Rows", "Query id", "Purpose", "SQL"], head)
    for i, src in enumerate(manifest.get("sources") or [], start=1):
        ws.write(i, 0, src.get("dataset", "")); ws.write(i, 1, src.get("rows")); ws.write(i, 2, src.get("query_id")); ws.write(i, 3, src.get("purpose", "")); ws.write(i, 4, (src.get("sql") or "")[:32000])
    ws.set_column(0, 0, 24); ws.set_column(3, 3, 40); ws.set_column(4, 4, 90)
    wb.close()
    return buf.getvalue()


def qa_render(page_html: bytes) -> Dict[str, Any]:
    """Open the built page in Chromium: every panel drawn (a canvas/table with a size), KPI tiles present, no script
    errors. {'checked': False} when no browser is available."""
    try:
        from .. import browser
        if not browser.available():
            return {"checked": False, "reason": "no Chromium on the server"}
    except Exception as exc:  # noqa: BLE001
        return {"checked": False, "reason": str(exc)[:120]}
    probe = ("<script>window.__DAA_ERRORS__=[];window.addEventListener('error',function(e){window.__DAA_ERRORS__.push(String(e.message||e).slice(0,200));});"
             "(function(c){var o=c.error;c.error=function(){try{window.__DAA_ERRORS__.push(Array.prototype.map.call(arguments,String).join(' ').slice(0,200));}catch(x){}o.apply(c,arguments);};})(console);</script>")
    doc = page_html.decode("utf-8", "ignore").replace("<head>", "<head>" + probe, 1)

    def fn(page):
        page.wait_for_function("window.__daaDashboardReady === true", timeout=20000)
        page.wait_for_timeout(600)
        return page.evaluate("""() => {
            const panels = Array.from(document.querySelectorAll('.panel:not(.divider)'));
            const drawn = panels.filter(p => { const c = p.querySelector('canvas, table, .panel-body.text'); if (!c) return false; const r = c.getBoundingClientRect(); return r.width > 20 && r.height > 20; });
            const empty = panels.filter(p => !drawn.includes(p)).map(p => p.dataset.id);
            return {panels: panels.length, drawn: drawn.length, empty: empty, kpis: document.querySelectorAll('.kpi').length,
                    kpi_blank: Array.from(document.querySelectorAll('.kpi-value')).filter(v => v.textContent.trim() === '–' || !v.textContent.trim()).length,
                    filters: document.querySelectorAll('#filters .filter').length, pages: document.querySelectorAll('.page').length, errors: (window.__DAA_ERRORS__ || []).slice(0, 8)};
        }""")
    try:
        from .. import browser
        res = browser._run(fn, doc, 1400, 900, timeout_ms=40000)
    except Exception as exc:  # noqa: BLE001
        return {"checked": False, "reason": f"{type(exc).__name__}: {str(exc)[:160]}"}
    res["checked"] = True
    res["ok"] = not res.get("errors") and res.get("drawn", 0) == res.get("panels", 0)
    return res


def render_png(page_html: bytes, width: int = 1400) -> Optional[bytes]:
    """Screenshot of the dashboard (first screen + full page) when Chromium is available; None otherwise."""
    try:
        from .. import browser
        if not browser.available():
            return None

        def shoot(page):
            page.wait_for_function("window.__daaDashboardReady === true", timeout=20000)
            page.wait_for_timeout(700)
            return page.screenshot(type="png", full_page=True)
        return browser._run(shoot, page_html.decode("utf-8"), width, 900, timeout_ms=40000)
    except Exception as exc:  # noqa: BLE001
        log.info("dashboard screenshot failed: %s", exc)
        return None


def render_pdf(page_html: bytes, landscape: bool = True) -> Optional[bytes]:
    try:
        from .. import browser
        if not browser.available():
            return None
        return browser.print_html_pdf(page_html.decode("utf-8"), landscape=landscape)
    except Exception as exc:  # noqa: BLE001
        log.info("dashboard pdf failed: %s", exc)
        return None
