// Contrast sweep: every page and slide-in panel, both themes. For each visible piece of text (HTML and SVG) it
// measures the contrast actually rendered: background = dominant colour in the text's box, text = the pixel that
// differs most from it. Catches what axe skips (SVG labels, text on glass, faded text). Writes contrast-sweep.json
// and a screenshot per state.
// Usage: BASE=http://127.0.0.1:8100 OUT=../docs/screenshots-v19 PW_CHROMIUM=/opt/pw-browsers/chromium node e2e-so/contrast-sweep.mjs [filter]
import fs from 'node:fs'
import { chromium } from 'playwright'

const BASE = process.env.BASE || 'http://127.0.0.1:8100'
const OUT = process.env.OUT || 'contrast-sweep'
const ONLY = process.argv[2]
fs.mkdirSync(OUT, { recursive: true })
const b = await chromium.launch({ ...(process.env.PW_CHROMIUM ? { executablePath: process.env.PW_CHROMIUM } : {}) })

const ROUTES = ['/', '/horizon', '/products', 'PRODUCT', '/incidents', 'INCIDENT', '/lineage', '/investigate/sql', '/intelligence/analyst', '/intelligence/reports',
  '/govern/approvals', '/govern/audit', '/govern/health', '/monitor/exceptions', '/monitor/exports', '/monitor/volumes', '/intelligence/reliability', '/monitor/health',
  '/configs/eh', '/configs/s3', '/configs/eh/new', '/studio/multi-create', '/studio/sql', '/studio/bulk-update', '/studio/compare', '/studio/pipeline',
  '/dq/trending', '/dq/load', '/dq/compare', '/dq/insights', '/ai/reliability', '/ai/s2tm', '/admin/users', '/admin/registry', '/admin/audit', '/admin/connections']
// panels that slide in over a page
const PANELS = [
  ['/monitor/exceptions', 'investigation', async (p) => { await p.locator('[data-testid=investigation]').count() || await p.getByRole('button', { name: /^Contact Dictionary:/ }).first().click(); await p.waitForSelector('[data-testid=investigation] >> text=Runs today', { timeout: 15000 }) }],
  ['/monitor/exports', 'investigation', async (p) => { await p.getByText('Investigate').first().click(); await p.waitForSelector('[data-testid=investigation]', { timeout: 15000 }) }],
  ['/intelligence/reliability', 'node', async (p) => { await p.waitForSelector('.react-flow__node', { timeout: 30000 }); await p.locator('.react-flow__node').nth(3).click() }],
  ['INCIDENT', 'analyst', async (p) => { await p.click('[data-testid=ask-why]'); await p.waitForSelector('[data-testid=assistant-turn] >> text=How was this determined?', { timeout: 40000 }) }],
]

const scan = async (p) => {
  // positions are taken before and after the screenshot; anything that moved (still animating in) is skipped
  await p.evaluate(() => { window.__r0 = new Map([...document.querySelectorAll('body *')].map((e) => [e, e.getBoundingClientRect()])) })
  const png = (await p.screenshot()).toString('base64')
  return p.evaluate(async (png) => {
    const img = new Image(); img.src = 'data:image/png;base64,' + png; await img.decode()
    const c = document.createElement('canvas'); c.width = img.width; c.height = img.height
    const g = c.getContext('2d', { willReadFrequently: true }); g.drawImage(img, 0, 0)
    const lum = (r, gg, bb) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }; return 0.2126 * f(r) + 0.7152 * f(gg) + 0.0722 * f(bb) }
    const cr = (a, b2) => (Math.max(a, b2) + 0.05) / (Math.min(a, b2) + 0.05)
    const out = []; const seen = new Set()
    const els = [...document.querySelectorAll('body *')].filter((e) => {
      if (e.closest('[aria-hidden="true"], script, style, noscript, canvas, video, .sr-only, [disabled], [aria-disabled="true"]')) return false
      const d = e.closest('details'); if (d && !d.open && !e.closest('summary')) return false      // inside a closed section
      if (e instanceof SVGElement) return e.tagName === 'text' || e.tagName === 'tspan' ? !e.querySelector('tspan') : false
      return [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim().length > 1)
    })
    for (const e of els) {
      const cs = getComputedStyle(e)
      if (cs.visibility === 'hidden' || cs.display === 'none') continue
      let op = 1; for (let x = e; x && x !== document.documentElement; x = x.parentElement) op *= Number(getComputedStyle(x).opacity)
      if (op < 0.05) continue
      let r = e.getBoundingClientRect()
      if (!(e instanceof SVGElement)) {            // sample only where the element's own text is, not the whole cell
        const tn = [...e.childNodes].filter((n) => n.nodeType === 3 && n.textContent.trim())
        const rg = document.createRange(); rg.setStartBefore(tn[0]); rg.setEndAfter(tn[tn.length - 1])
        const tr = rg.getBoundingClientRect(); if (tr.width > 2 && tr.height > 2) r = tr
      }
      const r0 = window.__r0.get(e)
      const rb = e.getBoundingClientRect(); if (!r0 || Math.abs(r0.left - rb.left) > 1 || Math.abs(r0.top - rb.top) > 1) continue
      if (r.width < 6 || r.height < 6 || r.bottom <= 0 || r.right <= 0 || r.top >= innerHeight || r.left >= innerWidth) continue
      const cx = r.left + r.width / 2, cy = r.top + r.height / 2
      const top = document.elementFromPoint(Math.min(innerWidth - 1, Math.max(0, cx)), Math.min(innerHeight - 1, Math.max(0, cy)))
      if (!top || !(e === top || e.contains(top) || top.contains(e) || (e instanceof SVGElement && top instanceof SVGElement))) continue
      if (e instanceof HTMLInputElement || cs.webkitTextFillColor === 'rgba(0, 0, 0, 0)') continue
      const x0 = Math.max(0, Math.floor(r.left)), y0 = Math.max(0, Math.floor(r.top)), w = Math.min(c.width - x0, Math.ceil(r.width)), h = Math.min(c.height - y0, Math.ceil(r.height))
      if (w < 4 || h < 4) continue
      const d = g.getImageData(x0, y0, w, h).data
      const buckets = new Map()
      for (let i = 0; i < d.length; i += 4) { const k = ((d[i] >> 4) << 8) | ((d[i + 1] >> 4) << 4) | (d[i + 2] >> 4); const v = buckets.get(k) || { n: 0, r: 0, g: 0, b: 0 }; v.n++; v.r += d[i]; v.g += d[i + 1]; v.b += d[i + 2]; buckets.set(k, v) }
      const bg = [...buckets.values()].sort((a, b2) => b2.n - a.n)[0]
      const Lb = lum(bg.r / bg.n, bg.g / bg.n, bg.b / bg.n)
      const rs = []; for (let i = 0; i < d.length; i += 4) rs.push(cr(Lb, lum(d[i], d[i + 1], d[i + 2])))
      rs.sort((a, b2) => b2 - a)
      const ratio = rs[Math.min(rs.length - 1, Math.max(2, Math.floor(rs.length * 0.03)))]      // the text's core, ignoring a few stray pixels
      const size = parseFloat(cs.fontSize), weight = Number(cs.fontWeight) || 400
      const need = size >= 24 || (size >= 18.66 && weight >= 700) ? 3 : 4.5
      const text = (e.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 48)
      const key = text + Math.round(r.left) + Math.round(r.top)
      if (seen.has(key)) continue; seen.add(key)
      if (ratio < need) out.push({ ratio: Math.round(ratio * 100) / 100, need, text, tag: e.tagName.toLowerCase(), cls: (e.getAttribute('class') || '').slice(0, 70), at: [Math.round(r.left), Math.round(r.top)] })
    }
    return out.sort((a, b2) => a.ratio - b2.ratio)
  }, png)
}

const ctxFor = async (theme) => {
  const ctx = await b.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' })
  await ctx.request.post(`${BASE}/api/v1/auth/login`, { data: { email: 'admin@cox.com', password: 'Spectrum!Demo2026' }, headers: { 'X-SO-Client': 'web', 'X-EH-Env': 'DEV' } })
  await ctx.addInitScript((t) => { try { localStorage.setItem('rs_theme_v', '2'); localStorage.setItem('rs_theme', t) } catch { /* */ } }, theme)
  return ctx
}

const results = []
for (const theme of ['light', 'dark']) {
  const ctx = await ctxFor(theme)
  const p = await ctx.newPage()
  const h = { 'X-SO-Client': 'web', 'X-EH-Env': 'DEV' }
  const prod = (await (await ctx.request.get(`${BASE}/api/v1/so/products`, { headers: h })).json()).items.find((x) => x.status !== 'COMPLETED')?.id
  const inc = (await (await ctx.request.get(`${BASE}/api/v1/so/incidents`, { headers: h })).json()).items?.[0]?.incident_id
  const real = (r) => (r === 'PRODUCT' ? `/products/${prod}` : r === 'INCIDENT' ? `/incidents/${inc}` : r)
  const states = [...ROUTES.map((r) => [r, null, null]), ...PANELS]
  for (const [r, label, act] of states) {
    const url = real(r), name = (url.replace(/[^a-z0-9]+/gi, '-').replace(/^-|-$/g, '') || 'cards') + (label ? `+${label}` : '')
    if (ONLY && !name.includes(ONLY)) continue
    try {
      await p.goto(BASE + url); await p.waitForTimeout(3800)
      if (act) { await act(p); await p.waitForTimeout(900) }
      const fails = await scan(p)
      await p.screenshot({ path: `${OUT}/cs-${theme}-${name}.png` })
      results.push({ theme, state: name, fails: fails.length, worst: fails.slice(0, 12) })
      console.log(`${theme.padEnd(5)} ${name.padEnd(46)} ${fails.length ? `${fails.length} low-contrast` : 'ok'}`)
      for (const f of fails.slice(0, 6)) console.log(`        ${f.ratio}:1 <${f.tag}> "${f.text}" ${f.cls}`)
    } catch (err) { console.log(`${theme} ${name} ERROR ${String(err).slice(0, 140)}`); results.push({ theme, state: name, error: String(err).slice(0, 300) }) }
  }
  await ctx.close()
}
fs.writeFileSync(`${OUT}/contrast-sweep.json`, JSON.stringify(results, null, 2))
const total = results.reduce((s, x) => s + (x.fails || 0), 0)
console.log(`states=${results.length} low-contrast texts=${total} errors=${results.filter((x) => x.error).length}`)
await b.close()
