// Standalone, branded HTML reports (one file, no external assets) plus CSV.
// Every downloadable report in the Studio is built from these blocks so they
// read the same way: verdict first, then numbers, then reasoning, then detail.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { downloadText, stamp } from './utils'
import { CSV_BOM, csvRows } from './csv'

export type Tone = 'ok' | 'warn' | 'bad' | 'brand' | 'neutral'
export type Kpi = { label: string; value: string | number; hint?: string; tone?: Tone }
export type Cell = string | number | null | undefined | { text: string | number; tone?: Tone; mono?: boolean }
export type ChartPoint = { label: string; value: number; tone?: Tone; glyph?: string; lower?: number | null; upper?: number | null; expected?: number | null; muted?: boolean }
export type Block =
  | { type: 'text'; text: string }
  | { type: 'bullets'; items: string[]; tone?: Tone }
  | { type: 'callout'; tone: Tone; title: string; body?: string }
  | { type: 'kpis'; items: Kpi[] }
  | { type: 'table'; columns: string[]; rows: Cell[][]; caption?: string; numeric?: number[] }
  | { type: 'bars'; items: { label: string; value: number; display?: string; tone?: Tone; note?: string }[] }
  | { type: 'chart'; points: ChartPoint[]; unit?: string; caption?: string }
  | { type: 'heatmap'; rows: string[]; cols: string[]; matrix: number[][]; caption?: string }
  | { type: 'steps'; items: { title: string; detail?: string; status: 'pass' | 'warn' | 'fail' | 'skip'; note?: string; meta?: string }[] }
  | { type: 'legend'; items: { tone: Tone; label: string; glyph?: string; band?: boolean; dash?: boolean }[] }
  | { type: 'code'; text: string }
  | { type: 'grid'; blocks: Block[] }
export type Section = { title: string; intro?: string; blocks: Block[] }
export type Report = {
  title: string
  subtitle?: string
  kind: string
  env?: string
  author?: string
  verdict?: { tone: Tone; label: string; headline: string; score?: number; detail?: string }
  kpis?: Kpi[]
  sections: Section[]
}

const TONE: Record<Tone, string> = { ok: '#0E9F6E', warn: '#D97706', bad: '#DC2626', brand: '#0073D1', neutral: '#64748B' }
const esc = (v: unknown) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]!))
const fmt = (n: number) => (Math.abs(n) >= 1000 ? Math.round(n).toLocaleString('en-US') : String(Math.round(n * 100) / 100))
const ICON: Record<string, string> = { pass: '✓', warn: '!', fail: '✕', skip: '–' }

function ring(score: number, tone: Tone) {
  const r = 30, c = 2 * Math.PI * r
  return `<svg class="ring" viewBox="0 0 76 76" role="img" aria-label="Score ${score} of 100"><circle cx="38" cy="38" r="${r}" fill="none" stroke="var(--line)" stroke-width="7"/><circle cx="38" cy="38" r="${r}" fill="none" stroke="${TONE[tone]}" stroke-width="7" stroke-linecap="round" stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - Math.max(0, Math.min(100, score)) / 100)}" transform="rotate(-90 38 38)"/><text x="38" y="44" text-anchor="middle" font-size="19" font-weight="800" fill="var(--ink)">${score}</text></svg>`
}

function chart(points: ChartPoint[], unit = '') {
  if (!points.length) return '<p class="muted">No data.</p>'
  const W = 960, H = 260, L = 56, B = 30, T = 14, n = points.length
  const max = Math.max(1, ...points.map((p) => Math.max(p.value, p.upper ?? 0, p.expected ?? 0))) * 1.08
  const bw = (W - L - 8) / n
  const y = (v: number) => T + (H - T - B) * (1 - v / max)
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => max * f)
  let band = ''
  const hasBand = points.some((p) => p.upper != null)
  if (hasBand) {
    const top = points.map((p, i) => `${L + i * bw + bw / 2},${y(p.upper ?? p.value)}`)
    const bot = points.map((p, i) => `${L + i * bw + bw / 2},${y(Math.max(0, p.lower ?? 0))}`).reverse()
    band = `<polygon points="${[...top, ...bot].join(' ')}" fill="${TONE.brand}" fill-opacity=".10"/>`
  }
  const exp = points.some((p) => p.expected != null)
    ? `<polyline fill="none" stroke="var(--ink3)" stroke-width="1.5" stroke-dasharray="5 4" points="${points.map((p, i) => `${L + i * bw + bw / 2},${y(p.expected ?? 0)}`).join(' ')}"/>` : ''
  const bars = points.map((p, i) => {
    const x = L + i * bw + bw * 0.15, h = Math.max(1, H - B - y(p.value))
    const col = TONE[p.tone || 'brand']
    return `<rect x="${x}" y="${y(p.value)}" width="${bw * 0.7}" height="${h}" rx="2" fill="${col}" fill-opacity="${p.muted ? 0.35 : 0.9}"><title>${esc(p.label)}: ${esc(fmt(p.value))}${esc(unit)}</title></rect>${p.glyph ? `<text x="${x + bw * 0.35}" y="${y(p.value) - 4}" text-anchor="middle" font-size="10" fill="${col}">${esc(p.glyph)}</text>` : ''}`
  }).join('')
  const every = Math.max(1, Math.ceil(n / 10))
  const xl = points.map((p, i) => (i % every === 0 ? `<text x="${L + i * bw + bw / 2}" y="${H - 10}" text-anchor="middle" font-size="10" fill="var(--ink3)">${esc(p.label.slice(5) || p.label)}</text>` : '')).join('')
  const yl = ticks.map((t) => `<line x1="${L}" x2="${W - 4}" y1="${y(t)}" y2="${y(t)}" stroke="var(--line)"/><text x="${L - 6}" y="${y(t) + 3}" text-anchor="end" font-size="10" fill="var(--ink3)">${esc(fmt(t))}</text>`).join('')
  return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Chart">${yl}${band}${exp}${bars}${xl}</svg>`
}

function heatmap(rows: string[], cols: string[], m: number[][]) {
  const max = Math.max(1, ...m.flat())
  return `<table class="heat"><thead><tr><th></th>${cols.map((c, i) => `<th>${i % 3 === 0 ? esc(c) : ''}</th>`).join('')}</tr></thead><tbody>${rows.map((r, ri) => `<tr><th>${esc(r)}</th>${(m[ri] || []).map((v, ci) => `<td title="${esc(r)} ${esc(cols[ci])}: ${v}" style="background:${v ? `rgb(0 115 209 / ${(0.12 + 0.85 * v / max).toFixed(2)})` : 'var(--sunken)'}"></td>`).join('')}</tr>`).join('')}</tbody></table>`
}

function cell(c: Cell, numeric: boolean) {
  if (c && typeof c === 'object') return `<td class="${numeric ? 'num' : ''}${c.mono ? ' mono' : ''}">${c.tone ? `<span class="pill" style="--t:${TONE[c.tone]}">${esc(c.text)}</span>` : esc(c.text)}</td>`
  return `<td class="${numeric ? 'num' : ''}">${esc(typeof c === 'number' ? c.toLocaleString('en-US') : c ?? '')}</td>`
}

function block(b: Block): string {
  switch (b.type) {
    case 'text': return `<p>${esc(b.text)}</p>`
    case 'bullets': return `<ul class="bullets"${b.tone ? ` style="--t:${TONE[b.tone]}"` : ''}>${b.items.map((i) => `<li>${esc(i)}</li>`).join('')}</ul>`
    case 'callout': return `<div class="callout" style="--t:${TONE[b.tone]}"><b>${esc(b.title)}</b>${b.body ? `<p>${esc(b.body)}</p>` : ''}</div>`
    case 'kpis': return `<div class="kpis">${b.items.map(kpi).join('')}</div>`
    case 'table': return `<div class="tablewrap"><table class="data">${b.caption ? `<caption>${esc(b.caption)}</caption>` : ''}<thead><tr>${b.columns.map((c, i) => `<th class="${b.numeric?.includes(i) ? 'num' : ''}">${esc(c)}</th>`).join('')}</tr></thead><tbody>${b.rows.map((r) => `<tr>${r.map((c, i) => cell(c, !!b.numeric?.includes(i))).join('')}</tr>`).join('')}</tbody></table></div>${b.rows.length ? '' : '<p class="muted">Nothing to show.</p>'}`
    case 'bars': {
      const max = Math.max(1, ...b.items.map((i) => i.value))
      return `<div class="hbars">${b.items.map((i) => `<div class="hbar"><div class="hl"><span>${esc(i.label)}</span><span class="muted">${esc(i.display ?? fmt(i.value))}${i.note ? ` · ${esc(i.note)}` : ''}</span></div><div class="track"><i style="width:${(100 * i.value / max).toFixed(1)}%;background:${TONE[i.tone || 'brand']}"></i></div></div>`).join('')}</div>`
    }
    case 'chart': return `${chart(b.points, b.unit)}${b.caption ? `<p class="muted small">${esc(b.caption)}</p>` : ''}`
    case 'heatmap': return `${heatmap(b.rows, b.cols, b.matrix)}${b.caption ? `<p class="muted small">${esc(b.caption)}</p>` : ''}`
    case 'steps': return `<ol class="steps">${b.items.map((s) => `<li class="st-${s.status}"><span class="dot">${ICON[s.status]}</span><div><div class="st-h"><b>${esc(s.title)}</b>${s.meta ? `<span class="muted small">${esc(s.meta)}</span>` : ''}</div>${s.detail ? `<p class="small">${esc(s.detail)}</p>` : ''}${s.note ? `<p class="note">${esc(s.note)}</p>` : ''}</div></li>`).join('')}</ol>`
    case 'legend': return `<div class="legend">${b.items.map((l) => `<span><i style="background:${l.band ? `${TONE[l.tone]}22` : l.dash ? 'transparent' : TONE[l.tone]};${l.dash ? `border-top:2px dashed ${TONE[l.tone]};height:0;` : ''}"></i>${l.glyph ? `<b style="color:${TONE[l.tone]}">${esc(l.glyph)}</b> ` : ''}${esc(l.label)}</span>`).join('')}</div>`
    case 'code': return `<pre>${esc(b.text)}</pre>`
    case 'grid': return `<div class="grid">${b.blocks.map((x) => `<div>${block(x)}</div>`).join('')}</div>`
  }
}

function kpi(k: Kpi) {
  return `<div class="kpi" style="--t:${TONE[k.tone || 'brand']}"><div class="kl">${esc(k.label)}</div><div class="kv">${esc(typeof k.value === 'number' ? k.value.toLocaleString('en-US') : k.value)}</div>${k.hint ? `<div class="kh">${esc(k.hint)}</div>` : ''}</div>`
}

const CSS = `
:root{--bg:#F3F6FA;--card:#fff;--ink:#0F1B2D;--ink2:#46556B;--ink3:#7A889C;--line:#DCE3EC;--sunken:#EEF2F7;--navy:#0B1F3A}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#0A1424;--card:#101D31;--ink:#E8EEF6;--ink2:#B3C0D1;--ink3:#7F8FA6;--line:#22324A;--sunken:#16263D}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
.wrap{max-width:1080px;margin:0 auto;padding:0 20px 48px}
header.top{background:var(--navy);color:#fff;padding:22px 0 26px;margin-bottom:22px}
header.top .wrap{padding-bottom:0;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
.brand{display:flex;gap:10px;align-items:center}.brand b{font-size:16px;display:block}.brand small{color:rgb(255 255 255/.6);font-size:12px}
.meta{margin-left:auto;text-align:right;font-size:12px;color:rgb(255 255 255/.7)}
h1{font-size:26px;margin:20px 0 4px;letter-spacing:-.02em}.sub{color:var(--ink2);margin:0 0 18px}
.verdict{display:flex;gap:18px;align-items:center;background:var(--card);border:1px solid var(--line);border-left:6px solid var(--t);border-radius:16px;padding:16px 20px;margin-bottom:16px}
.verdict .vl{color:var(--t);font-weight:800;font-size:14px}.verdict .vh{font-size:17px;font-weight:700;margin:2px 0}.ring{width:76px;height:76px;flex:none}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:0 0 16px}
.kpi{background:var(--card);border:1px solid var(--line);border-top:3px solid var(--t);border-radius:12px;padding:12px 14px}
.kl{font-size:12px;color:var(--ink3)}.kv{font-size:22px;font-weight:800;letter-spacing:-.01em}.kh{font-size:12px;color:var(--ink2)}
nav.toc{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 16px}nav.toc a{font-size:12.5px;color:var(--ink2);text-decoration:none;border:1px solid var(--line);border-radius:999px;padding:3px 10px;background:var(--card)}
section{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:18px 20px;margin:0 0 14px;break-inside:avoid-page}
section h2{font-size:17px;margin:0 0 4px}section .intro{color:var(--ink2);margin:0 0 12px}
p{margin:6px 0}.muted{color:var(--ink3)}.small{font-size:12.5px}.mono,pre{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px}
pre{background:var(--sunken);padding:12px;border-radius:10px;white-space:pre-wrap;overflow-wrap:anywhere}
.callout{border:1px solid color-mix(in srgb,var(--t) 35%,transparent);background:color-mix(in srgb,var(--t) 9%,transparent);border-radius:12px;padding:10px 14px;margin:8px 0}
.callout b{color:var(--t)}.bullets{margin:6px 0;padding-left:18px}.bullets li{margin:3px 0}.bullets li::marker{color:var(--t,var(--ink3))}
.tablewrap{overflow-x:auto}table.data{width:100%;border-collapse:collapse;font-size:13px}table.data caption{text-align:left;color:var(--ink3);padding-bottom:6px}
table.data th{text-align:left;font-weight:600;color:var(--ink3);border-bottom:1px solid var(--line);padding:7px 8px;white-space:nowrap}
table.data td{border-bottom:1px solid var(--line);padding:7px 8px;vertical-align:top;overflow-wrap:anywhere}.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}table.data td:first-child{white-space:nowrap}
.pill{display:inline-block;border-radius:999px;padding:1px 9px;font-size:12px;font-weight:700;color:var(--t);background:color-mix(in srgb,var(--t) 12%,transparent);white-space:nowrap}
.hbars{display:grid;gap:8px}.hl{display:flex;justify-content:space-between;gap:10px;font-size:13px}.track{height:7px;background:var(--sunken);border-radius:9px;overflow:hidden}.track i{display:block;height:100%;border-radius:9px}
.chart{width:100%;height:auto;display:block}.heat{border-collapse:separate;border-spacing:2px;width:100%;table-layout:fixed;font-size:12px}.heat th{color:var(--ink3);font-weight:600}.heat td{height:16px;border-radius:3px}
.steps{list-style:none;margin:0;padding:0}.steps li{display:flex;gap:12px;padding:8px 0;border-bottom:1px dashed var(--line)}.steps li:last-child{border:0}.steps li>div{flex:1;min-width:0}
.dot{flex:none;width:24px;height:24px;border-radius:50%;display:grid;place-items:center;font-size:12px;font-weight:800;color:#fff}
.st-pass .dot{background:${TONE.ok}}.st-warn .dot{background:${TONE.warn}}.st-fail .dot{background:${TONE.bad}}.st-skip .dot{background:${TONE.neutral}}
.st-h{display:flex;gap:10px;justify-content:space-between}.steps p.small{white-space:pre-line;overflow-wrap:anywhere}.note{font-size:12.5px;border-radius:8px;padding:4px 8px;background:var(--sunken)}
.st-fail .note{color:${TONE.bad}}.st-warn .note{color:${TONE.warn}}
.legend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:12.5px;color:var(--ink2);margin:8px 0}.legend span{display:inline-flex;align-items:center;gap:6px}.legend i{width:12px;height:12px;border-radius:3px;display:inline-block}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:16px}
.actions{position:fixed;right:18px;bottom:18px}.actions button{background:#0073D1;color:#fff;border:0;border-radius:10px;padding:10px 16px;font:600 14px system-ui;cursor:pointer;box-shadow:0 6px 20px -6px rgb(0 0 0/.35)}
footer{color:var(--ink3);font-size:12px;text-align:center;margin-top:24px}
@media print{:root{--bg:#fff}body{background:#fff}.actions{display:none}header.top{-webkit-print-color-adjust:exact;print-color-adjust:exact}section,.kpi,.verdict{break-inside:avoid}@page{size:A4;margin:12mm}}
`

const LOGO = `<svg viewBox="0 0 32 32" width="34" height="34" aria-hidden="true"><rect width="32" height="32" rx="8" fill="rgb(255 255 255 / .1)"/><path d="M9.5 9 19.5 16 9.5 23z" fill="#1A8BEA"/><g fill="none" stroke="#38A0F0" stroke-width="1.8" stroke-linecap="round"><path d="M22 13.2a4 4 0 0 1 0 5.6"/><path d="M24.6 10.6a7.6 7.6 0 0 1 0 10.8"/></g></svg>`

export function renderReport(r: Report): string {
  const when = new Date().toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
  const id = (i: number) => `s${i + 1}`
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${esc(r.title)}</title><style>${CSS}</style></head><body>
<header class="top"><div class="wrap"><div class="brand">${LOGO}<div><b>Spectrum Resiliency Studio</b><small>${esc(r.kind)}</small></div></div>
<div class="meta">${r.env ? `Environment <b>${esc(r.env)}</b><br>` : ''}Generated ${esc(when)}${r.author ? `<br>by ${esc(r.author)}` : ''}</div></div></header>
<main class="wrap">
<h1>${esc(r.title)}</h1>${r.subtitle ? `<p class="sub">${esc(r.subtitle)}</p>` : ''}
${r.verdict ? `<div class="verdict" style="--t:${TONE[r.verdict.tone]}">${r.verdict.score != null ? ring(r.verdict.score, r.verdict.tone) : ''}<div><div class="vl">${esc(r.verdict.label)}</div><div class="vh">${esc(r.verdict.headline)}</div>${r.verdict.detail ? `<div class="muted small">${esc(r.verdict.detail)}</div>` : ''}</div></div>` : ''}
${r.kpis?.length ? `<div class="kpis">${r.kpis.map(kpi).join('')}</div>` : ''}
${r.sections.length > 2 ? `<nav class="toc">${r.sections.map((s, i) => `<a href="#${id(i)}">${esc(s.title)}</a>`).join('')}</nav>` : ''}
${r.sections.map((s, i) => `<section id="${id(i)}"><h2>${esc(s.title)}</h2>${s.intro ? `<p class="intro">${esc(s.intro)}</p>` : ''}${s.blocks.map(block).join('')}</section>`).join('\n')}
<footer>Spectrum Resiliency Studio · ${esc(r.kind)} · ${esc(when)}. Figures reflect the data at generation time.</footer>
</main><div class="actions"><button onclick="window.print()">Print or save as PDF</button></div></body></html>`
}

export function slug(s: string) { return s.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '').slice(0, 60) }

/** Downloads the report. With `keep` (the page it came from, e.g. "DQ trending") a private copy is also saved, so it
 *  is listed under Quality > Reports; saving never blocks or fails the download. */
export function downloadReport(r: Report, name?: string, opts?: { keep?: string }) {
  const html = renderReport(r)
  downloadText(`${name || slug(r.title)}_${stamp()}.html`, html, 'text/html')
  if (opts?.keep) {
    import('./api').then(({ api }) => api('/so/reports/saved', { body: { title: r.title, source: opts.keep, html } })).catch(() => undefined)
  }
}

/** CSV with spreadsheet-formula escaping. */
export function toCsv(columns: string[], rows: unknown[][]): string { return csvRows([columns, ...rows]) }

export function downloadCsv(name: string, columns: string[], rows: unknown[][]) {
  downloadText(`${name}_${stamp()}.csv`, CSV_BOM + toCsv(columns, rows), 'text/csv')
}

export const statusTone = (s: string): Tone => (s === 'pass' || s === 'ok' ? 'ok' : s === 'warn' ? 'warn' : s === 'fail' || s === 'bad' || s === 'error' ? 'bad' : 'neutral')
