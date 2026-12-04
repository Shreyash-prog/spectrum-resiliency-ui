"""
Self-contained interactive HTML (one file, works offline, nothing loaded from the network):
  * sticky table of contents, KPI cards, narrative, captions
  * live ECharts charts (zoom, tooltips, save-as-PNG) from the same spec the chat uses (echarts-spec.js inlined)
  * Mermaid diagrams rendered client side (library inlined only when the report has diagrams)
  * tables that sort on header click and filter with a search box; big tables page client-side
  * SQL appendix in collapsible blocks, print stylesheet (charts stay as canvases, so Ctrl+P works)

The file is Claude-free HTML built by a Jinja2 template with autoescape, so report text cannot inject script.
For create_file kind=html (HTML Claude wrote itself) see wrap_authored_html: served/previewed only sandboxed.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import filegen
from ..config import get_config
from . import common, normalise

log = logging.getLogger("daa.render.html")
from .._paths import STATIC, static_path


def _vendor(name: str) -> str:
    return static_path("vendor", name).read_text(encoding="utf-8")


CSS = """
:root{--navy:#032A50;--blue:#0076BC;--sky:#3FA9F5;--ink:#1D1D1F;--muted:#6E6E73;--line:#E5E5EA;--panel:#F5F5F7;--bg:#fff}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text",Inter,"Segoe UI Variable Text","Segoe UI",system-ui,Helvetica,Arial,sans-serif;color:var(--ink);background:#F5F5F7;line-height:1.55;-webkit-font-smoothing:antialiased}
a{color:var(--blue)}
.wrap{display:grid;grid-template-columns:260px minmax(0,1fr);gap:28px;max-width:1360px;margin:0 auto;padding:24px}
nav.toc{position:sticky;top:16px;align-self:start;background:#fff;border:1px solid var(--line);border-radius:12px;padding:16px;max-height:calc(100vh - 32px);overflow:auto}
nav.toc .brand{font-size:11px;letter-spacing:.12em;font-weight:700;color:var(--blue);margin-bottom:8px}
nav.toc h2{font-size:14px;margin:0 0 10px;color:var(--navy)}
nav.toc a{display:block;padding:4px 8px;border-radius:6px;font-size:13px;color:var(--ink);text-decoration:none}
nav.toc a:hover,nav.toc a.active{background:var(--panel);color:var(--navy)}
main{min-width:0}
header.cover{background:linear-gradient(135deg,var(--navy),var(--blue));color:#fff;border-radius:14px;padding:32px 36px;margin-bottom:22px;box-shadow:0 10px 30px rgba(3,42,80,.18)}
header.cover .brand{font-size:11px;letter-spacing:.14em;font-weight:700;opacity:.85}
header.cover h1{margin:8px 0 4px;font-size:30px;line-height:1.2}
header.cover .sub{font-size:16px;opacity:.9}
header.cover .meta{margin-top:14px;font-size:12.5px;opacity:.8}
section.sec{background:#fff;border:1px solid var(--line);border-radius:12px;padding:22px 26px;margin-bottom:18px}
section.sec>h2{margin:0 0 14px;font-size:21px;color:var(--navy);padding-bottom:8px;border-bottom:2px solid var(--blue)}
.md h1,.md h2,.md h3,.md h4{color:var(--navy);margin:16px 0 6px}.md h1{font-size:19px}.md h2{font-size:17px}.md h3{font-size:15px;color:var(--blue)}.md h4{font-size:14px}
.md p{margin:8px 0}.md ul,.md ol{margin:6px 0 6px 22px}.md blockquote{margin:10px 0;padding:6px 12px;border-left:3px solid var(--blue);color:var(--muted);background:var(--panel)}
.md code,.code code{font-family:Consolas,"DejaVu Sans Mono",monospace;font-size:12.5px;background:#EEF3F8;padding:1px 4px;border-radius:3px}
.md hr{border:0;border-top:1px solid var(--line);margin:14px 0}
pre.code{background:#F3F7FB;color:#16233A;border:1px solid #D7E3EF;padding:12px 14px;border-radius:8px;overflow:auto;font-size:12.5px;line-height:1.45;margin:8px 0}
pre.code .k{color:#005A94;font-weight:600}pre.code .s{color:#1B7A3E}pre.code .n{color:#A04A00}pre.code .c{color:#5B6B82;font-style:italic}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]) pre.code{background:#1E2A3A;color:#E3ECF6;border-color:#33465C}:root:not([data-theme="light"]) pre.code .k{color:#8CCBFF}:root:not([data-theme="light"]) pre.code .s{color:#9FE0A8}:root:not([data-theme="light"]) pre.code .n{color:#FFC48A}:root:not([data-theme="light"]) pre.code .c{color:#A3B4C8}}
[data-theme="dark"] pre.code{background:#1E2A3A;color:#E3ECF6;border-color:#33465C}[data-theme="dark"] pre.code .k{color:#8CCBFF}[data-theme="dark"] pre.code .s{color:#9FE0A8}[data-theme="dark"] pre.code .n{color:#FFC48A}[data-theme="dark"] pre.code .c{color:#A3B4C8}
figure{margin:14px 0}figcaption{font-size:12.5px;color:var(--muted);font-style:italic;margin-top:6px}
.chart{width:100%;height:420px;background:#fff;border:1px solid var(--line);border-radius:10px}
.diagram{background:#fff;border:1px solid var(--line);border-radius:10px;padding:14px;overflow:auto;text-align:center}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:10px 0 14px}
.kpi{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.kpi .l{font-size:12px;color:var(--muted)}.kpi .v{font-size:24px;font-weight:700;color:var(--navy);line-height:1.2;margin:4px 0}
.kpi .d{font-size:12px}.kpi .d.good{color:#1B7F4F}.kpi .d.bad{color:#B3261E}.kpi .d.neutral{color:var(--muted)}
.tbl-wrap{border:1px solid var(--line);border-radius:10px;overflow:hidden;background:#fff}
.tbl-bar{display:flex;gap:10px;align-items:center;padding:8px 10px;background:var(--panel);border-bottom:1px solid var(--line);font-size:12.5px;color:var(--muted);flex-wrap:wrap}
.tbl-bar input{flex:1;min-width:160px;padding:6px 9px;border:1px solid var(--line);border-radius:6px;font-size:13px}
.tbl-bar button{border:1px solid var(--line);background:#fff;border-radius:6px;padding:5px 9px;cursor:pointer;font-size:12px;color:var(--navy)}
.tbl-scroll{overflow:auto;max-height:520px}
table.data{border-collapse:collapse;width:100%;font-size:12.8px;font-variant-numeric:tabular-nums}
.badge{display:inline-block;padding:0 7px;border-radius:999px;font-size:11px;font-weight:700;line-height:18px;letter-spacing:.02em;color:#fff;vertical-align:1px;white-space:nowrap}
.b-verified{background:#0b6b3a}.b-inferred{background:#9a4a06}.b-open{background:#1e3a8a}
@media (prefers-color-scheme: dark){.b-verified{background:#4ade80;color:#052e16}.b-inferred{background:#fbbf24;color:#3b1d00}.b-open{background:#93c5fd;color:#0b1f4a}}
[data-theme="dark"] .b-verified{background:#4ade80;color:#052e16}[data-theme="dark"] .b-inferred{background:#fbbf24;color:#3b1d00}[data-theme="dark"] .b-open{background:#93c5fd;color:#0b1f4a}
table.data th{position:sticky;top:0;background:var(--navy);color:#fff;text-align:left;padding:7px 9px;cursor:pointer;white-space:nowrap;user-select:none}
table.data th .arr{opacity:.6;font-size:10px;margin-left:4px}
table.data td{padding:5px 9px;border-bottom:1px solid #EEF3F8;white-space:nowrap;max-width:420px;overflow:hidden;text-overflow:ellipsis}
table.data td.num,table.data th.num{text-align:right}
table.data tr.tot td{font-weight:700;background:color-mix(in srgb,var(--blue) 11%,transparent);border-top:1.5px solid color-mix(in srgb,var(--blue) 45%,transparent)}
table.data tbody tr:nth-child(even){background:#FAFCFE}table.data tbody tr:hover{background:#EEF5FB}
.pager{display:flex;gap:8px;align-items:center;justify-content:flex-end;padding:6px 10px;font-size:12px;color:var(--muted);border-top:1px solid var(--line)}
details.q{border:1px solid var(--line);border-radius:8px;margin:8px 0;background:#fff}details.q summary{padding:9px 12px;cursor:pointer;font-weight:600;color:var(--navy);font-size:13.5px}
details.q .qm{padding:0 12px 4px;font-size:12px;color:var(--muted)}details.q pre{margin:0 12px 12px}
footer{font-size:12px;color:var(--muted);text-align:center;padding:14px}
nav.toc img.logo{max-height:34px;max-width:160px;display:block;margin-bottom:8px}
header.cover{position:relative}header.cover.full{background-size:cover;background-position:center}
header.cover .hdr-img{position:absolute;top:16px;max-height:40px;max-width:40%;object-fit:contain;background:rgba(255,255,255,.92);border-radius:6px;padding:4px}
header.cover .hdr-img.pos-right{right:20px}header.cover .hdr-img.pos-left{left:20px}header.cover .hdr-img.pos-center{left:50%;transform:translateX(-50%)}
header.cover .hdr-img.pos-left ~ .brand,header.cover .hdr-img.pos-left ~ h1,header.cover .hdr-img.pos-left ~ img.logo{margin-left:0}header.cover .hdr-img.pos-left ~ .brand{padding-top:40px}
header.cover .cover-img{display:block;max-height:260px;object-fit:contain;border-radius:8px;margin:10px 0;background:#fff;padding:4px}
footer{display:flex;gap:12px;align-items:center;justify-content:center}footer.pos-left{justify-content:flex-start}footer.pos-right{justify-content:flex-end;flex-direction:row-reverse}footer .ftr-img{max-height:28px;object-fit:contain}
.watermark{position:fixed;inset:0;display:flex;align-items:center;justify-content:center;pointer-events:none;z-index:0}.watermark img{max-width:70vw}
.wrap{position:relative;z-index:1}section.sec{background:rgba(255,255,255,.92)}header.cover img.logo{max-height:44px;max-width:220px;display:block;margin-bottom:10px;background:#fff;border-radius:6px;padding:4px}
@media (max-width:900px){.wrap{grid-template-columns:1fr}nav.toc{position:static;max-height:none}}
@media print{body{background:#fff}.watermark{position:fixed}.wrap{display:block;padding:0}nav.toc,.tbl-bar,.pager{display:none}section.sec{border:0;padding:0 0 12px;break-inside:avoid-page}header.cover{border-radius:0;-webkit-print-color-adjust:exact;print-color-adjust:exact}.tbl-scroll{max-height:none;overflow:visible}.chart{height:360px;break-inside:avoid}}

/* v1.25: a report people want to read: numbered colour-coded sections, coloured KPI tiles, readable callouts, status pills */
:root{--c1:#2F6FED;--c2:#14A38B;--c3:#E8795A;--c4:#D99A1C}
main{counter-reset:sec}
section.sec{--sc:var(--c1);border-left:6px solid var(--sc);background:linear-gradient(180deg,color-mix(in srgb,var(--sc) 7%,#fff),#fff 140px);box-shadow:0 8px 24px -16px rgba(3,42,80,.35)}
section.sec:nth-of-type(4n+2){--sc:var(--c2)}section.sec:nth-of-type(4n+3){--sc:var(--c3)}section.sec:nth-of-type(4n+4){--sc:var(--c4)}
section.sec>h2{display:flex;align-items:center;gap:12px;border-bottom:2px solid color-mix(in srgb,var(--sc) 55%,#fff)}
section.sec>h2::before{counter-increment:sec;content:counter(sec);flex:none;display:inline-grid;place-items:center;width:32px;height:32px;border-radius:10px;background:var(--sc);color:#fff;font-size:15px;font-weight:700;box-shadow:0 4px 10px -2px color-mix(in srgb,var(--sc) 60%,transparent),inset 1px 1px 0 rgba(255,255,255,.4)}
.md strong{color:var(--navy)}.md h3::before{content:"";display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--sc,var(--blue));margin-right:8px;vertical-align:middle}
.md blockquote{border-left:4px solid var(--sc,var(--blue));background:color-mix(in srgb,var(--sc,var(--blue)) 9%,#fff);color:var(--ink);border-radius:0 10px 10px 0;padding:10px 14px}
.md table{border-collapse:collapse;margin:10px 0;font-size:13px}.md table th{background:var(--navy);color:#fff;padding:6px 10px;text-align:left}.md table td{padding:5px 10px;border-bottom:1px solid #E5EDF6}
header.cover{background:linear-gradient(135deg,var(--navy) 0%,var(--blue) 62%,#14A38B 135%);overflow:hidden}
header.cover::after{content:"";position:absolute;right:-60px;top:-60px;width:220px;height:220px;border-radius:50%;background:rgba(255,255,255,.08)}
.kpi{border-top:4px solid var(--c1);box-shadow:0 8px 20px -14px rgba(3,42,80,.4);background:linear-gradient(180deg,color-mix(in srgb,var(--c1) 8%,#fff),#fff)}
.kpi:nth-child(4n+2){border-top-color:var(--c2);background:linear-gradient(180deg,color-mix(in srgb,var(--c2) 8%,#fff),#fff)}
.kpi:nth-child(4n+3){border-top-color:var(--c3);background:linear-gradient(180deg,color-mix(in srgb,var(--c3) 8%,#fff),#fff)}
.kpi:nth-child(4n+4){border-top-color:var(--c4);background:linear-gradient(180deg,color-mix(in srgb,var(--c4) 8%,#fff),#fff)}
.kpi .v{font-size:28px}.kpi .d{display:inline-block;margin-top:2px;padding:1px 9px;border-radius:999px;font-weight:700;background:#EEF3F8}
.kpi .d.good{background:#1B7F4F;color:#fff}.kpi .d.bad{background:#C0302F;color:#fff}
table.data th{background:linear-gradient(var(--navy),color-mix(in srgb,var(--navy) 80%,var(--blue)));border-bottom:3px solid var(--c2)}
table.data tbody tr:nth-child(even){background:#F3F8FD}
.pill{display:inline-block;padding:1px 10px;border-radius:999px;font-weight:700;font-size:12px;color:#fff;background:#546175}
.pill.good{background:#1B7F4F;box-shadow:0 0 10px rgba(27,127,79,.45)}.pill.warn{background:#A85A08;box-shadow:0 0 10px rgba(168,90,8,.45)}.pill.bad{background:#C0302F;box-shadow:0 0 10px rgba(192,48,47,.45)}.pill.info{background:#2C5896;box-shadow:0 0 10px rgba(44,88,150,.4)}
figcaption{font-style:normal;background:#F3F8FD;border-radius:8px;padding:6px 10px}
@media print{.pill,.kpi,section.sec>h2::before{-webkit-print-color-adjust:exact;print-color-adjust:exact}section.sec{box-shadow:none}}

/* v1.31.28: text that fits. One type scale from a phone to a wide screen, nothing clipped, nothing wider than the page. */
html{-webkit-text-size-adjust:100%}body{overflow-wrap:break-word}
.wrap{padding:clamp(12px,2.4vw,24px);gap:clamp(14px,2vw,28px)}
.wrap.single{grid-template-columns:minmax(0,1fr);max-width:1120px}
header.cover{padding:clamp(20px,3.2vw,32px) clamp(18px,3.6vw,36px)}
header.cover h1{font-size:clamp(21px,1.1vw + 17px,30px);line-height:1.22;overflow-wrap:anywhere;text-wrap:balance;max-width:36em}
header.cover .sub{font-size:clamp(14px,.4vw + 12.5px,16px);overflow-wrap:anywhere;max-width:48em}
header.cover .brand,header.cover h1,header.cover .sub,header.cover .meta{position:relative;z-index:1}
section.sec{padding:clamp(14px,2.4vw,22px) clamp(14px,2.8vw,26px)}
section.sec>h2{font-size:clamp(17px,.6vw + 15px,21px);line-height:1.25;overflow-wrap:anywhere}
section.sec.plain>h2::before{content:none}
section.sec.plain.untitled{padding-top:clamp(12px,2vw,18px)}
nav.toc h2,nav.toc a{overflow-wrap:anywhere}
figure{min-width:0}figcaption{overflow-wrap:anywhere}
.chart{min-height:260px;max-height:88vh}
.md{overflow-wrap:anywhere}.md code{overflow-wrap:anywhere}
.kpi .l,.kpi .v,.kpi .d{overflow-wrap:anywhere}.kpi .v{font-size:clamp(22px,1vw + 18px,28px)}
details.q summary{overflow-wrap:anywhere}
/* tables: long text wraps instead of being cut, numbers stay on one line and right-aligned, a wide table scrolls inside its own frame */
table.data td{white-space:normal;overflow:visible;text-overflow:clip;overflow-wrap:break-word;vertical-align:top;max-width:460px}
table.data td.num{white-space:nowrap}table.data td.long{min-width:220px}
table.data th{white-space:normal;vertical-align:bottom;overflow-wrap:break-word}table.data th.num{white-space:nowrap}
.tbl-scroll{overflow:auto;max-width:100%;-webkit-overflow-scrolling:touch}
@media (max-width:640px){
  header.cover{border-radius:12px;margin-bottom:14px}header.cover::after{width:150px;height:150px}
  .kpis{grid-template-columns:repeat(auto-fit,minmax(128px,1fr));gap:8px}
  table.data{font-size:12px}table.data td{max-width:260px;padding:5px 7px}table.data td.long{min-width:170px}table.data th{padding:6px 7px}
  .tbl-bar input{min-width:110px}footer{flex-wrap:wrap;padding:12px 4px}
  .md ul,.md ol{margin-left:18px}
}
@media print{.chart{max-height:none}h2,h3,h4{break-after:avoid-page}figure,table.data tr{break-inside:avoid}.tbl-scroll{overflow:visible}}
"""

JS = """
(function(){
  var charts = window.__DAA_CHARTS__ || [];
  function drawCharts(){
    if (typeof echarts === 'undefined' || typeof daaChartOption !== 'function') return;
    charts.forEach(function(c){ var el = document.getElementById(c.id); if(!el) return;
      var ch = echarts.init(el, null, {renderer:'canvas'}); var sp = c.spec; if (c.hide_title) { sp = JSON.parse(JSON.stringify(sp)); sp.title = ''; }
      try { ch.setOption(daaChartOption(sp, {width: el.clientWidth, height: el.clientHeight})); el.__chart = ch; }
      catch (e) { try { ch.dispose(); } catch (e2) {} el.innerHTML = '<p style="padding:16px;font-size:13px">This chart could not be drawn. Use View data for its numbers.</p>'; } });
    window.addEventListener('resize', function(){ charts.forEach(function(c){ var el=document.getElementById(c.id); if(el&&el.__chart) el.__chart.resize(); }); });
    window.addEventListener('beforeprint', function(){ charts.forEach(function(c){ var el=document.getElementById(c.id); if(el&&el.__chart) el.__chart.resize({width:700,height:360}); }); });
    window.addEventListener('afterprint', function(){ charts.forEach(function(c){ var el=document.getElementById(c.id); if(el&&el.__chart) el.__chart.resize({width:'auto',height:'auto'}); }); });
  }
  function tables(){
    document.querySelectorAll('.tbl-wrap').forEach(function(w){
      var data = JSON.parse(w.querySelector('script[type="application/json"]').textContent);
      var cols = data.columns, rows = data.rows, numeric = data.numeric, page = 0, size = 100, sortCol = -1, sortDir = 1, filtered = rows;
      var tbody = w.querySelector('tbody'), info = w.querySelector('.info'), pager = w.querySelector('.pager span'), input = w.querySelector('input');
      function fmt(v,ci){ if(v===null||v===undefined) return ''; if(numeric[ci] && typeof v==='number') return Number.isInteger(v)?v.toLocaleString():v.toLocaleString(undefined,{maximumFractionDigits:4}); return String(v); }
      function esc(s){ return String(s).replace(/[&<>"]/g, function(c){ return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]; }); }
      var GOOD=/^(ok|completed|healthy|success|succeeded|pass|passed|normal|low|fall|recovered|verified|closed|met)$/i, WARN=/^(warning|warn|elevated|medium|spike|zero volume|in progress|recovering|partial|late|open|detected)$/i, BAD=/^(critical|high|failed|fail|error|aborted|drop|rise|breached|missed)$/i;
      var flagCol = cols.map(function(c){ return /status|risk|severity|result|state|flag|outcome|verdict/i.test(c); });
      function cell(v,ci){ var t = esc(fmt(v,ci)); if(!flagCol[ci] || v==null) return t; var w=String(v).trim(); var k = BAD.test(w)?'bad':WARN.test(w)?'warn':GOOD.test(w)?'good':''; return k ? '<span class="pill '+k+'">'+t+'</span>' : t; }
      var boldRows = new Set((data.bold||[]).map(function(i){ return rows[i]; }));
      function render(){
        var start = page*size, slice = filtered.slice(start, start+size), h = '';
        slice.forEach(function(r){ h += (boldRows.has(r) ? '<tr class="tot">' : '<tr>') + r.map(function(v,ci){ var t = fmt(v,ci); return '<td class="'+(numeric[ci]?'num':(t.length>48?'long':''))+'" title="'+esc(t)+'">'+cell(v,ci)+'</td>'; }).join('') + '</tr>'; });
        tbody.innerHTML = h;
        info.textContent = filtered.length.toLocaleString() + ' rows' + (filtered.length !== rows.length ? ' (of ' + rows.length.toLocaleString() + ')' : '') + (data.truncated ? ' · first ' + rows.length.toLocaleString() + ' of ' + data.total.toLocaleString() + ' in the data' : '');
        pager.textContent = 'page ' + (page+1) + ' / ' + Math.max(1, Math.ceil(filtered.length/size));
      }
      w.querySelectorAll('th').forEach(function(th, ci){ th.addEventListener('click', function(){
        sortDir = sortCol === ci ? -sortDir : 1; sortCol = ci;
        filtered = filtered.slice().sort(function(a,b){ var x=a[ci], y=b[ci]; if(x==null) return 1; if(y==null) return -1; if(typeof x==='number'&&typeof y==='number') return (x-y)*sortDir; return String(x).localeCompare(String(y))*sortDir; });
        w.querySelectorAll('th .arr').forEach(function(a){ a.textContent=''; }); th.querySelector('.arr').textContent = sortDir>0?'▲':'▼'; page = 0; render(); }); });
      input.addEventListener('input', function(){ var q = input.value.toLowerCase(); filtered = q ? rows.filter(function(r){ return r.some(function(v){ return v!=null && String(v).toLowerCase().indexOf(q)>=0; }); }) : rows; page = 0; render(); });
      w.querySelector('.prev').addEventListener('click', function(){ if(page>0){page--; render();} });
      w.querySelector('.next').addEventListener('click', function(){ if((page+1)*size<filtered.length){page++; render();} });
      w.querySelector('.csv').addEventListener('click', function(){ var lines=[cols.join(',')].concat(filtered.map(function(r){ return r.map(function(v){ v=v==null?'':String(v); return /[",\\n]/.test(v)?'"'+v.replace(/"/g,'""')+'"':v; }).join(','); }));
        var a=document.createElement('a'); a.href=URL.createObjectURL(new Blob([lines.join('\\n')],{type:'text/csv'})); a.download=(data.name||'table')+'.csv'; a.click(); });
      render();
    });
  }
  function toc(){ var links = document.querySelectorAll('nav.toc a'), secs = document.querySelectorAll('section.sec');
    if (!('IntersectionObserver' in window)) return;
    var io = new IntersectionObserver(function(es){ es.forEach(function(e){ if(e.isIntersecting){ links.forEach(function(l){ l.classList.toggle('active', l.getAttribute('href') === '#' + e.target.id); }); } }); }, {rootMargin:'-20% 0px -70% 0px'});
    secs.forEach(function(s){ io.observe(s); }); }
  function diagrams(){ if (typeof mermaid === 'undefined') return; mermaid.initialize({startOnLoad:false, securityLevel:'strict', theme:'base', fontFamily:'-apple-system, BlinkMacSystemFont, Inter, Segoe UI, Helvetica, Arial, sans-serif', themeVariables:{primaryColor:'#E5F1FD', primaryBorderColor:'#0071E3', primaryTextColor:'#1D1D1F', lineColor:'#8E8E93', secondaryColor:'#F2F2F7', tertiaryColor:'#FFFFFF', fontSize:'13px'}});
    document.querySelectorAll('.diagram[data-code]').forEach(function(el, i){ mermaid.render('dg'+i, el.getAttribute('data-code')).then(function(r){ el.innerHTML = r.svg; }).catch(function(e){ el.innerHTML = '<pre class="code">'+String(el.getAttribute('data-code')).replace(/</g,'&lt;')+'</pre>'; }); }); }
  document.addEventListener('DOMContentLoaded', function(){ drawCharts(); tables(); toc(); diagrams(); });
})();
"""

TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{ rep.title }}</title>
<style>{{ css|safe }}</style>{% if theme_css %}<style>{{ theme_css|safe }}</style>{% endif %}
</head><body>
<div class="wrap{% if single %} single{% endif %}">
{% if not single %}<nav class="toc" aria-label="Contents">{% if logo_url %}<img class="logo" src="{{ logo_url }}" alt="logo">{% endif %}{% if brand %}<div class="brand">{{ brand }}</div>{% endif %}<h2>{{ rep.title }}</h2>
{% for s in sections %}<a href="#{{ s.id }}">{{ s.title }}</a>{% endfor %}
{% if appendix %}<a href="#appendix">Appendix: queries</a>{% endif %}
</nav>{% endif %}
<main>
<header class="cover{% if ba.cover_pos == 'full' %} full{% endif %}"{% if ba.cover_pos == 'full' %} style="background-image:linear-gradient(135deg,rgba(3,42,80,.72),rgba(0,118,188,.62)),url('{{ ba.cover_img }}')"{% endif %}>
{% if ba.header_img %}<img class="hdr-img pos-{{ ba.header_pos }}" src="{{ ba.header_img }}" alt="">{% endif %}
{% if ba.cover_img and ba.cover_pos == 'top' %}<img class="cover-img" src="{{ ba.cover_img }}" alt="" style="max-width:{{ ba.cover_w }}">{% endif %}
{% if logo_url %}<img class="logo" src="{{ logo_url }}" alt="logo">{% endif %}{% if brand %}<div class="brand">{{ brand }}</div>{% endif %}<h1>{{ rep.title }}</h1>
{% if rep.subtitle or auto_subtitle %}<div class="sub">{{ rep.subtitle or auto_subtitle }}</div>{% endif %}
{% if ba.cover_img and ba.cover_pos == 'center' %}<img class="cover-img" src="{{ ba.cover_img }}" alt="" style="max-width:{{ ba.cover_w }}">{% endif %}
<div class="meta">{{ meta_line }}</div>
{% if ba.cover_img and ba.cover_pos == 'bottom' %}<img class="cover-img" src="{{ ba.cover_img }}" alt="" style="max-width:{{ ba.cover_w }}">{% endif %}
</header>
{% for s in sections %}
<section class="sec{% if single %} plain{% endif %}{% if s.hide_title %} untitled{% endif %}" id="{{ s.id }}"><h2{% if s.hide_title %} class="sr-only"{% endif %}>{{ s.title }}</h2>
{% for b in s.blocks %}{{ b|safe }}{% endfor %}
</section>
{% endfor %}
{% if appendix %}
<section class="sec" id="appendix"><h2>Appendix: queries behind this report</h2>
<p class="md">Every Oracle query and local analysis step that produced the numbers above.</p>
{% for q in appendix %}
<details class="q"><summary>Query {{ q.query_id }}{% if q.purpose %} — {{ q.purpose }}{% endif %}</summary>
<div class="qm">{{ q.env }}/{{ q.db }}{% if q.row_count is not none %} · {{ "{:,}".format(q.row_count|int) }} rows{% endif %}{% if q.elapsed_ms %} · {{ q.elapsed_ms }} ms{% endif %}{% if q.executed_at %} · {{ q.executed_at }}{% endif %}</div>
<pre class="code">{{ q.sql_html|safe }}</pre></details>
{% endfor %}
</section>
{% endif %}
<footer class="pos-{{ ba.footer_pos or 'left' }}">{% if ba.footer_img %}<img class="ftr-img" src="{{ ba.footer_img }}" alt="">{% endif %}<span>{{ footer_text or "Generated by the Spectrum Data Analysis Agent" }} · {{ generated }}</span></footer>
{% if ba.watermark %}<div class="watermark" aria-hidden="true"><img src="{{ ba.watermark }}" alt="" style="width:{{ ba.wm_w }};transform:rotate({{ ba.wm_angle }}deg)"></div>{% endif %}
</main></div>
{% if charts %}<script>{{ echarts|safe }}</script><script>{{ spec_js|safe }}</script>
<script>window.__DAA_CHARTS__ = {{ charts_json|safe }};</script>{% endif %}
{% if has_diagrams %}<script>{{ mermaid|safe }}</script>{% endif %}
<script>{{ js|safe }}</script>
</body></html>
"""

_SQL_KW = re.compile(r"\b(SELECT|FROM|WHERE|GROUP BY|ORDER BY|HAVING|JOIN|LEFT|RIGHT|INNER|OUTER|FULL|ON|AS|AND|OR|NOT|IN|IS|NULL|CASE|WHEN|THEN|ELSE|END|WITH|UNION|ALL|DISTINCT|COUNT|SUM|AVG|MIN|MAX|OVER|PARTITION BY|ROWS|BETWEEN|LIKE|EXISTS|FETCH|FIRST|NEXT|ONLY|LIMIT|OFFSET|TRUNC|TO_CHAR|TO_DATE|NVL|COALESCE|CAST|LAG|LEAD|ROW_NUMBER|RANK|DENSE_RANK|DATE_TRUNC|PIVOT|UNPIVOT|QUALIFY|CREATE|TABLE|VIEW|INSERT|UPDATE|DELETE)\b", re.I)


def sql_html(sql: str) -> str:
    """Escaped SQL with light keyword / string / number / comment highlighting."""
    out = []
    for line in (sql or "").split("\n"):
        if line.strip().startswith("--"):
            out.append(f'<span class="c">{html.escape(line)}</span>'); continue
        parts = re.split(r"('(?:[^']|'')*')", line)
        seg = []
        for i, p in enumerate(parts):
            if i % 2 == 1:
                seg.append(f'<span class="s">{html.escape(p)}</span>')
            else:
                e = html.escape(p)
                e = _SQL_KW.sub(lambda m: f'<span class="k">{m.group(0).upper()}</span>', e)
                e = re.sub(r"(?<![\w.])(\d+(?:\.\d+)?)(?![\w])", r'<span class="n">\1</span>', e)
                seg.append(e)
        out.append("".join(seg))
    return "\n".join(out)


def _inline_html(text: str) -> str:
    parts = []
    for kind, t in common.inline_runs(text):
        if kind == "bold":
            parts.append(f"<strong>{html.escape(t)}</strong>")
        elif kind == "italic":
            parts.append(f"<em>{html.escape(t)}</em>")
        elif kind == "code":
            parts.append(f"<code>{html.escape(t)}</code>")
        elif kind == "badge":
            word, _, extra = t.partition("\t")
            glyph = {"Verified": "\u2713", "Inferred": "~", "Open": "?"}.get(word, "")
            parts.append(f'<span class="badge b-{html.escape(word.lower())}"><span aria-hidden="true">{glyph}</span> {html.escape(word)}' + (f" &middot; {html.escape(extra)}" if extra else "") + "</span>")
        elif kind == "link":
            label, url = t.split("\t", 1)
            if url.startswith(("http://", "https://", "mailto:")):
                parts.append(f'<a href="{html.escape(url, quote=True)}" rel="noopener noreferrer" target="_blank">{html.escape(label)}</a>')
            else:
                parts.append(html.escape(label))
        else:
            parts.append(html.escape(t))
    return "".join(parts)


def markdown_html(text: str, image_html=None) -> str:
    """image_html(node) renders [[image:...]] nodes (None = skipped)."""
    out = ['<div class="md">']
    for node in common.parse_markdown(text):
        t = node["type"]
        if t == "heading":
            lvl = min(4, node["level"] + 1)
            out.append(f"<h{lvl}>{_inline_html(node['text'])}</h{lvl}>")
        elif t == "para":
            out.append(f"<p>{_inline_html(node['text'])}</p>")
        elif t in ("bullets", "numbered"):
            tag = "ol" if t == "numbered" else "ul"
            out.append(f"<{tag}>" + "".join(f"<li>{_inline_html(i)}</li>" for i in node["items"]) + f"</{tag}>")
        elif t == "table":
            out.append(_small_table(node["columns"], node["rows"]))
        elif t == "code":
            body = sql_html(node["code"]) if node["language"] in ("sql", "") else html.escape(node["code"])
            out.append(f'<pre class="code">{body}</pre>')
        elif t == "quote":
            out.append(f"<blockquote>{_inline_html(node['text'])}</blockquote>")
        elif t == "rule":
            out.append("<hr>")
        elif t == "imageref" and image_html:
            out.append(image_html(node))
    out.append("</div>")
    from . import html_export
    return html_export.trust_chips("".join(out))


def _small_table(cols: List[str], rows: List[List[Any]]) -> str:
    """A table written in the narrative: inline markup in a cell is rendered (never shown as ** or backticks), numbers are right-aligned
    with thousands separators, long text wraps."""
    numeric = set(common.numeric_columns({"columns": cols, "rows": rows}))
    group = {i for i in numeric if normalise.groupable(cols[i], [r[i] for r in rows if i < len(r)])}

    def cell(v: Any, i: int) -> str:
        t = str("" if v is None else v)
        if i in numeric:
            t = normalise.clean_text(t, glue=False, lead=False)
            return html.escape(normalise.group_digits(t) if i in group else t)
        return _inline_html(t)
    h = "".join(f'<th class="{"num" if i in numeric else ""}">{html.escape(normalise.clean_text(c, glue=False))}</th>' for i, c in enumerate(cols))
    b = "".join("<tr>" + "".join(f'<td class="{"num" if i in numeric else ("long" if len(str(v)) > 48 else "")}">{cell(v, i)}</td>' for i, v in enumerate(r)) + "</tr>" for r in rows[:500])
    return f'<div class="tbl-scroll" style="margin:8px 0"><table class="data"><thead><tr>{h}</tr></thead><tbody>{b}</tbody></table></div>'


def table_html(name: str, table: Dict[str, Any], caption: str = "") -> str:
    numeric = set(common.numeric_columns(table))
    payload = {"name": re.sub(r"[^\w-]+", "_", name or "table")[:60], "columns": table["columns"], "rows": table["rows"],
               "numeric": [i in numeric for i in range(len(table["columns"]))], "truncated": bool(table.get("truncated")),
               "total": int(table.get("total_rows", len(table["rows"]))), "bold": [i for i in (table.get("bold_rows") or []) if isinstance(i, int)]}
    table = {**table, "columns": [normalise.clean_text(c, glue=False) for c in table["columns"]], "rows": [[normalise.clean_cell(v) for v in r] for r in table["rows"]]}
    payload["columns"], payload["rows"] = table["columns"], table["rows"]
    caption = normalise.caption_for(caption, name)
    heads = "".join(f'<th class="{"num" if i in numeric else ""}">{html.escape(str(c))}<span class="arr"></span></th>' for i, c in enumerate(table["columns"]))
    from . import html_export
    data_json = html_export.safe_json(payload)
    cap = f"<figcaption>{html.escape(caption)}</figcaption>" if caption else ""
    bold = set(table.get("bold_rows") or [])
    static = "".join(("<tr class=\"tot\">" if ri in bold else "<tr>") + "".join(f'<td class="{"num" if i in numeric else ("long" if len(str(v)) > 48 else "")}">{html.escape(common.fmt_value(v) if common.is_number(v) else str("" if v is None else v))}</td>' for i, v in enumerate(r)) + "</tr>" for ri, r in enumerate(table["rows"][:100]))   # readable without JavaScript, in print and to a screen reader; the script re-renders the same rows
    return (f'<figure><div class="tbl-wrap"><div class="tbl-bar"><input type="search" placeholder="Filter rows…"><span class="info"></span>'
            f'<button class="csv" type="button">CSV</button></div><div class="tbl-scroll"><table class="data"><thead><tr>{heads}</tr></thead><tbody>{static}</tbody></table></div>'
            f'<div class="pager"><button class="prev" type="button">‹</button><span></span><button class="next" type="button">›</button></div>'
            f'<script type="application/json">{data_json}</script></div>{cap}</figure>')


def kpis_html(items: List[Dict[str, Any]]) -> str:
    cards = "".join(f'<div class="kpi"><div class="l">{html.escape(normalise.clean_text(i["label"], glue=False))}</div><div class="v">{html.escape(normalise.clean_text(i["value"], glue=False))}</div>'
                    + (f'<div class="d {html.escape(i.get("tone", "neutral"))}">{html.escape(normalise.clean_text(i.get("delta", ""), glue=False))}</div>' if str(i.get("delta") or "").strip() else "") + "</div>" for i in items)
    return f'<div class="kpis">{cards}</div>'


class _Ctx:
    def __init__(self, user_id: int = 0, conversation_id: int = 0, image_refs: Optional[Dict[str, tuple]] = None, theme: Optional[Dict[str, Any]] = None) -> None:
        self.charts: List[Dict[str, Any]] = []
        self.has_diagrams = False
        self.user_id, self.conversation_id = user_id, conversation_id
        self.image_refs: Dict[str, tuple] = dict(image_refs or {})
        self.theme = theme or {}

    def load_image(self, source: str) -> Optional[tuple]:
        src = str(source or "").strip()
        if src.isdigit():
            src = f"file:{src}"
        hit = self.image_refs.get(src) or self.image_refs.get(src.lower())
        if hit:
            return hit
        if not self.user_id:
            return None
        try:
            from .. import images
            got = images.load_source(self.user_id, self.conversation_id, src)
            self.image_refs[src] = got
            return got
        except Exception as exc:  # noqa: BLE001
            log.info("image %s not loaded: %s", src, exc)
            return None

    def image(self, source: str, caption: str = "", width: str = "", align: str = "center") -> str:
        got = self.load_image(source)
        if not got:
            return f'<p class="md"><em>[image {html.escape(str(source))} not available]</em></p>'
        from .. import images
        data, ext = images.embed_ready(got[0], got[1])
        style = "max-width:100%;border:1px solid var(--line);border-radius:10px"
        if width:
            style += f";width:{html.escape(width)}"
        fig_style = {"left": "text-align:left", "right": "text-align:right", "center": "text-align:center"}.get(align or "center", "")
        cap = f"<figcaption>{html.escape(caption)}</figcaption>" if caption else ""
        return f'<figure style="{fig_style}"><img style="{style}" src="{images.data_url(data, ext)}" alt="{html.escape(caption or str(source))}">{cap}</figure>'

    def image_node(self, node: Dict[str, Any]) -> str:
        return self.image(node["source"], node.get("caption", ""), node.get("width", ""), node.get("align", "center"))

    def chart(self, spec: Dict[str, Any], caption: str = "") -> str:
        from .. import filegen
        if not filegen.chart_has_data(spec):                              # never an empty white box: say what happened
            return (f'<figure><p class="md"><em>This chart has no data to draw{(": " + html.escape(str(spec.get("title")))) if spec.get("title") else ""}. '
                    'The dataset behind it was empty when the chart was added.</em></p></figure>')
        cid = f"ch{len(self.charts) + 1}"
        self.charts.append({"id": cid, "spec": spec})
        caption = normalise.caption_for(caption, spec.get("title"))      # the chart already prints its title: a caption that says it again is dropped
        cap = f"<figcaption>{html.escape(caption)}</figcaption>" if caption else ""
        return f'<figure><div class="chart" id="{cid}" style="height:{chart_height(spec)}px"></div>{cap}</figure>'

    def diagram(self, code: str, caption: str = "") -> str:
        self.has_diagrams = True
        cap = f"<figcaption>{html.escape(caption)}</figcaption>" if caption else ""
        return f'<figure><div class="diagram" data-code="{html.escape(code, quote=True)}"><pre class="code">{html.escape(code)}</pre></div>{cap}</figure>'


def chart_height(spec: Dict[str, Any]) -> int:
    """The height of a chart on the page: rows need room for two-line labels, a heatmap for its rows; never taller than the screen (CSS caps it)."""
    labels = spec.get("labels") or []
    if spec.get("height"):
        return int(max(260, min(900, int(spec["height"]))))
    if spec.get("horizontal") and labels:
        per = 34 if (len(spec.get("series") or []) <= 1 or spec.get("stacked")) else max(34, 14 * len(spec["series"]) + 12)
        return int(max(340, min(760, 130 + per * len(labels))))
    if spec.get("type") == "heatmap":
        return int(max(360, min(720, 150 + 30 * len(spec.get("y_labels") or []))))
    return 420


def page_layout(title: str, subtitle: str, sections: List[Dict[str, Any]], appendix: Any, charts: List[Dict[str, Any]]) -> Dict[str, Any]:
    """What the template needs to lay the page out: one column without the contents card when there is a single section; the section heading is
    kept for screen readers only when it repeats the page title or is the automatic "Charts" heading; a page that is one chart shows the chart's
    title once (the headline) and what its axes show as the line under it."""
    single = len(sections) == 1 and not appendix
    auto_subtitle = ""
    if single:
        sec = sections[0]
        sec["hide_title"] = bool(sec.get("auto")) or normalise.same_text(sec.get("title"), title)
        if len(charts) == 1 and normalise.same_text(charts[0]["spec"].get("title"), title):
            only_chart = sum(1 for b in sec["blocks"] if b.strip()) == 1
            charts[0]["hide_title"] = True                       # the headline above already says it
            if only_chart:
                sec["hide_title"] = True
                if not subtitle:
                    auto_subtitle = normalise.axis_subtitle(charts[0]["spec"])
    return {"single": single, "auto_subtitle": auto_subtitle}


def _block_html(ctx: _Ctx, user_id: int, conversation_id: int, b: Dict[str, Any], max_rows: int) -> str:
    t = b["type"]; cap = b.get("caption", "")
    if t == "markdown":
        return markdown_html(b["text"], ctx.image_node)
    if t == "table":
        try:
            table = common.materialise_table(user_id, conversation_id, b, max(max_rows, min(int(b.get("max_rows") or 0), 5000)) if b.get("max_rows") else max_rows)
        except Exception as exc:  # noqa: BLE001
            return f'<p class="md"><em>[table unavailable: {html.escape(str(exc))}]</em></p>'
        return table_html(b.get("dataset") or cap or "table", table, cap)
    if t == "chart":
        return ctx.chart(b["spec"], cap)
    if t == "diagram":
        return ctx.diagram(b["code"], cap)
    if t == "code":
        body = sql_html(b["code"]) if b.get("language", "sql") in ("sql", "") else html.escape(b["code"])
        return (f'<p class="md">{html.escape(cap)}</p>' if cap else "") + f'<pre class="code">{body}</pre>'
    if t == "kpis":
        return kpis_html(b["items"])
    if t == "image":
        return ctx.image(b.get("source") or f"file:{b.get('file_id')}", cap, b.get("width", ""), b.get("align", "center"))
    return ""


def theme_css(theme: Optional[Dict[str, Any]]) -> str:
    """CSS variable overrides for a normalised theme (see render/theme.py); '' for the default look."""
    if not theme:
        return ""
    from . import theme as _theme
    f = _theme.flat(theme)
    d = _theme.flat(None)
    rules = []
    var_map = {"accent": "--blue", "heading": "--navy", "text": "--ink", "muted": "--muted", "rule": "--line", "table_header_bg": "--panel"}
    changed = [f"{var}:{f[k]}" for k, var in var_map.items() if f[k] != d[k]]
    if changed:
        rules.append(":root{" + ";".join(changed) + "}")
    def _font(name: str) -> str:                       # the CSS is emitted unescaped: no markup, no quotes from the name itself
        return json.dumps(re.sub(r"[<>\"'\\;{}]", "", str(name))[:60])
    if f.get("font_family"):
        rules.append("body{font-family:%s,\"Segoe UI\",system-ui,sans-serif}" % _font(f["font_family"]))
    if f.get("font_size") and float(f["font_size"]) != 10:
        rules.append("body{font-size:%.1fpx}" % (float(f["font_size"]) * 1.45))
    if f.get("heading_family") and f["heading_family"] != f.get("font_family"):
        rules.append("h1,h2,h3,h4{font-family:%s,\"Segoe UI\",system-ui,sans-serif}" % _font(f["heading_family"]))
    if f["heading"] != d["heading"] or f["accent"] != d["accent"]:
        rules.append("table.data th{background:%s}" % f["heading"])
    if f["table_zebra"] != d["table_zebra"]:
        rules.append("table.data tbody tr:nth-child(even){background:%s}" % f["table_zebra"])
    if not f.get("toc", True):
        rules.append("nav.toc{display:none}.wrap{grid-template-columns:1fr}")
    if not f.get("cover", True):
        rules.append("header.cover{background:#fff;color:var(--navy);box-shadow:none;border:1px solid var(--line)}header.cover .brand{color:var(--blue)}")
    return "\n".join(rules)


def _theme_bits(user_id: int, conversation_id: int, theme: Optional[Dict[str, Any]], logo: Optional[tuple] = None,
                assets: Optional[Dict[str, tuple]] = None) -> Dict[str, Any]:
    """Template variables for the theme: CSS overrides, brand line, logo and the brand assets (header / footer / cover
    images, watermark, heading mark) as data URLs. `assets` pre-resolved (create_file) or resolved here (build_report)."""
    from . import theme as _theme
    from .. import images
    resolved = None
    if theme and assets is None and user_id:
        resolved = _theme.resolve_assets(user_id, conversation_id, theme)
        theme, assets = resolved["theme"], resolved["assets"]
    f = _theme.flat(theme) if theme else _theme.flat(None)
    assets = assets or {}
    logo_url = ""
    lg = logo or assets.get("logo") or (_theme.resolve_logo(user_id, conversation_id, theme) if theme and user_id and not resolved else None)
    if lg:
        data, ext = images.embed_ready(lg[0], lg[1])
        logo_url = images.data_url(data, ext)
    ba: Dict[str, Any] = {}
    if assets.get("header_image"):
        ba["header_img"] = images.data_url(*assets["header_image"]); ba["header_pos"] = (f.get("header_image") or {}).get("position") or "right"
    if assets.get("footer_image"):
        ba["footer_img"] = images.data_url(*assets["footer_image"]); ba["footer_pos"] = (f.get("footer_image") or {}).get("position") or "left"
    if assets.get("cover_image") and f.get("cover", True):
        ci = f.get("cover_image") or {}
        ba["cover_img"] = images.data_url(*assets["cover_image"]); ba["cover_pos"] = ci.get("position") or "top"
        ba["cover_w"] = f"{min(float(ci.get('width_mm') or 90) * 3.78, 900):.0f}px"
    if assets.get("watermark"):
        wm = f.get("watermark") or {}
        ba["watermark"] = images.data_url(*assets["watermark"]); ba["wm_w"] = f"{min(float(wm.get('width_mm') or 120) * 3.78, 1100):.0f}px"
        ba["wm_angle"] = 0 if (wm.get("text") and not wm.get("source")) else float(wm.get("angle") or -30)
    extra_css = ""
    if assets.get("heading_image"):
        hm = f.get("heading_image") or {}
        h_px = float(hm.get("height_mm") or 8) * 3.78
        try:
            info = images.info(*assets["heading_image"])
            ratio = (info.get("width") or 1) / max(1, info.get("height") or 1)
        except Exception:  # noqa: BLE001
            ratio = 1.0
        extra_css = (f"section.sec>h2::before{{content:'';display:inline-block;height:{h_px:.0f}px;width:{h_px * ratio:.0f}px;margin-right:10px;vertical-align:middle;"
                     f"background:url('{images.data_url(*assets['heading_image'])}') no-repeat center/contain}}")
    css = theme_css(theme)
    return {"theme_css": (css + "\n" + extra_css).strip(), "brand": f.get("brand_line", "") if theme else "SPECTRUM DATA ANALYSIS AGENT",
            "logo_url": logo_url, "footer_text": f.get("footer_text", "") if theme else "", "ba": ba}


def _safe_json(obj: Any) -> str:
    from . import html_export
    return html_export.safe_json(obj)


def _interactive(page: str) -> bytes:
    """Every report page this product renders ships with light/dark mode, palettes and chart tools (see html_export.enhance)."""
    from . import html_export
    return html_export.enhance(page)


def render_report_html(user_id: int, conversation_id: int, rep: Dict[str, Any], appendix: List[Dict[str, Any]]) -> bytes:
    from jinja2 import Environment, BaseLoader, select_autoescape
    s = get_config().settings
    ctx = _Ctx(user_id, conversation_id, theme=rep.get("theme"))
    sections = []
    for sec in rep["sections"]:
        if not sec["blocks"]:
            continue
        sections.append({"id": sec["id"], "title": sec["title"],
                         "blocks": [_block_html(ctx, user_id, conversation_id, b, s.report_table_max_rows) for b in sec["blocks"]]})
    env = Environment(loader=BaseLoader(), autoescape=select_autoescape(default=True, default_for_string=True))
    tpl = env.from_string(TEMPLATE)
    app = [{**q, "sql_html": sql_html(q.get("sql", ""))} for q in appendix]
    meta_bits = [f"{rep.get('env', '')} / {rep.get('db', '')}".strip(" /"), dt.datetime.now().strftime("%d %b %Y %H:%M"), rep.get("audience", "")]
    lay = page_layout(rep.get("title", ""), rep.get("subtitle", ""), sections, app, ctx.charts)
    out = tpl.render(rep=rep, sections=sections, appendix=app, css=CSS, js=JS, charts=ctx.charts, **lay,
                     charts_json=_safe_json(ctx.charts),
                     echarts=_vendor("echarts.min.js") if ctx.charts else "", spec_js=(STATIC / "echarts-spec.js").read_text(encoding="utf-8") if ctx.charts else "",
                     mermaid=_vendor("mermaid.min.js") if ctx.has_diagrams else "", has_diagrams=ctx.has_diagrams,
                     meta_line="  ·  ".join(b for b in meta_bits if b), generated=dt.datetime.now().strftime("%d %b %Y %H:%M"),
                     **_theme_bits(user_id, conversation_id, rep.get("theme")))
    return _interactive(out)


def render_markdown_html(content: str, title: Optional[str], charts: Optional[List[Dict[str, Any]]], env: str = "", dbn: str = "",
                        theme: Optional[Dict[str, Any]] = None, logo: Optional[tuple] = None, images: Optional[Dict[str, tuple]] = None,
                        user_id: int = 0, conversation_id: int = 0, assets: Optional[Dict[str, tuple]] = None) -> bytes:
    """A standalone HTML page from light markdown + chart specs (create_file kind=html when content is markdown).
    [[image:source]] placeholders resolve through `images` (pre-loaded) or the user's uploads/files."""
    rep = {"title": title or "Report", "subtitle": "", "env": env, "db": dbn, "audience": "",
           "sections": [{"id": "s1", "title": title or "Report", "blocks": [{"type": "markdown", "text": content}]}]}
    ctx = _Ctx(user_id, conversation_id, images, theme)
    blocks: List[str] = []
    placed: set = set()
    for node in common.parse_markdown(content):
        if node["type"] == "chartref" and charts and 0 <= node["index"] < len(charts):
            placed.add(node["index"]); blocks.append(ctx.chart(charts[node["index"]], charts[node["index"]].get("title", "")))
        elif node["type"] == "imageref":
            blocks.append(ctx.image_node(node))
        else:
            blocks.append(markdown_html(_node_md(node)))
    for i, c in enumerate(charts or []):
        if i not in placed:
            blocks.append(ctx.chart(c, c.get("title", "")))
    from jinja2 import Environment, BaseLoader, select_autoescape
    env_ = Environment(loader=BaseLoader(), autoescape=select_autoescape(default=True, default_for_string=True))
    secs = [{"id": "s1", "title": title or "Report", "blocks": blocks}]
    lay = page_layout(rep["title"], "", secs, [], ctx.charts)
    out = env_.from_string(TEMPLATE).render(rep=rep, sections=secs, appendix=[], css=CSS, js=JS, **lay,
                                            charts=ctx.charts, charts_json=_safe_json(ctx.charts),
                                            echarts=_vendor("echarts.min.js") if ctx.charts else "", spec_js=(STATIC / "echarts-spec.js").read_text(encoding="utf-8") if ctx.charts else "",
                                            mermaid="", has_diagrams=False, meta_line=f"{env} / {dbn}".strip(" /"), generated=dt.datetime.now().strftime("%d %b %Y %H:%M"),
                                            **_theme_bits(user_id, conversation_id, theme, logo, assets))
    return _interactive(out)


def _node_md(node: Dict[str, Any]) -> str:
    """Re-serialise one parsed node to markdown (so markdown_html can render it alone)."""
    t = node["type"]
    if t == "heading":
        return "#" * node["level"] + " " + node["text"]
    if t == "para":
        return node["text"]
    if t == "bullets":
        return "\n".join("- " + i for i in node["items"])
    if t == "numbered":
        return "\n".join(f"{k + 1}. {i}" for k, i in enumerate(node["items"]))
    if t == "table":
        return "| " + " | ".join(node["columns"]) + " |\n|" + "---|" * len(node["columns"]) + "\n" + "\n".join("| " + " | ".join(r) + " |" for r in node["rows"])
    if t == "code":
        return f"```{node['language']}\n{node['code']}\n```"
    if t == "quote":
        return "> " + node["text"]
    if t == "rule":
        return "---"
    return ""


def wrap_authored_html(content: str, charts: Optional[List[Dict[str, Any]]] = None, theme: Optional[Dict[str, Any]] = None,
                       images: Optional[Dict[str, tuple]] = None, user_id: int = 0, conversation_id: int = 0, libs: Optional[List[str]] = None) -> bytes:
    """create_file kind=html with HTML Claude wrote: keep it as is, but make it self-contained for charts.
    [[chart:N]] placeholders become live ECharts; a <script src> to echarts is replaced by the inline copy;
    [[image:source]] placeholders become embedded <img> tags; `libs` (echarts, d3, mermaid) are inlined from static/vendor.
    The file is only ever served with a sandbox CSP (see main.py), so authored script cannot reach the app."""
    doc = content or ""
    if "<html" not in doc.lower():
        tcss = theme_css(theme)
        doc = (f"<!doctype html><html><head><meta charset='utf-8'><title>Report</title><style>{CSS}</style>"
               f"{'<style>' + tcss + '</style>' if tcss else ''}</head><body><div class='wrap' style='display:block;max-width:1100px'><main>{doc}</main></div></body></html>")
    elif theme and theme_css(theme) and "</head>" in doc:
        doc = doc.replace("</head>", f"<style>{theme_css(theme)}</style></head>", 1)
    if "[[image:" in doc:
        ctx = _Ctx(user_id, conversation_id, images, theme)
        def _img(m: "re.Match[str]") -> str:
            node = common._imageref(m.group(1), m.group(2) or "")
            return ctx.image_node(node)
        doc = re.sub(r"\[\[image:([^\]|]+?)(?:\|([^\]]*))?\]\]", _img, doc)
    for lib in libs or []:
        name = {"echarts": "echarts.min.js", "d3": "d3.min.js", "mermaid": "mermaid.min.js"}.get(str(lib).lower())
        if not name or not static_path("vendor", name).exists():
            continue
        tag = f"<script>{_vendor(name)}</script>"
        if name == "echarts.min.js":
            # the spec helper (daaChartOption) plus a resize hook so authored charts follow the frame (chat card -> viewer -> new tab)
            tag += (f"<script>{(STATIC / 'echarts-spec.js').read_text(encoding='utf-8')}</script>"
                    "<script>window.addEventListener('resize',function(){document.querySelectorAll('div,section,article').forEach(function(d){"
                    "var i=window.echarts&&echarts.getInstanceByDom(d);if(i)i.resize();});});</script>")
        # before any authored script so the library is defined when the page's own code runs
        doc = doc.replace("</head>", tag + "</head>", 1) if "</head>" in doc else tag + doc
    charts = charts or []
    if charts:
        pieces = []
        for i, spec in enumerate(charts):
            pieces.append(f'<figure><div class="chart" id="daa_ch{i + 1}" style="width:100%;height:{chart_height(spec)}px"></div></figure>')   # the chart prints its own title: no caption repeating it
        for i, p in enumerate(pieces):
            doc = re.sub(r"\[\[chart:%d\]\]" % (i + 1), lambda m, p=p: p, doc)
        unplaced = [p for i, p in enumerate(pieces) if f'id="daa_ch{i + 1}"' not in doc]
        if unplaced:
            doc = doc.replace("</body>", "".join(unplaced) + "</body>") if "</body>" in doc else doc + "".join(unplaced)
        specs = json.dumps([{"id": f"daa_ch{i + 1}", "spec": c} for i, c in enumerate(charts)], default=str).replace("</", "<\\/")
        boot = (f"<script>{_vendor('echarts.min.js')}</script><script>{(STATIC / 'echarts-spec.js').read_text(encoding='utf-8')}</script>"
                f"<script>(function(){{var cs={specs};function go(){{cs.forEach(function(c){{var el=document.getElementById(c.id);if(!el)return;var ch=echarts.init(el);ch.setOption(daaChartOption(c.spec,{{width:el.clientWidth,height:el.clientHeight}}));window.addEventListener('resize',function(){{ch.resize();}});}});}}"
                f"if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',go);else go();}})();</script>")
        doc = doc.replace("</body>", boot + "</body>") if "</body>" in doc else doc + boot
    # external script/link tags cannot load offline or under the sandbox; strip them
    doc = re.sub(r"<script[^>]+src=[^>]*>\s*</script>", "", doc, flags=re.I)
    doc = re.sub(r"<link[^>]+rel=[\"']?stylesheet[^>]*>", "", doc, flags=re.I)
    return doc.encode("utf-8")
