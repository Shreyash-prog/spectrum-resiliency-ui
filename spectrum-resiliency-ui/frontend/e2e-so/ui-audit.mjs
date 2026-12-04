// UI audit across both themes: axe (WCAG 2.2 AA incl. contrast), horizontal overflow, layout shift (CLS, a proxy for
// jumps/flicker), long main-thread tasks while the scene animates, and reduced-motion. Writes ui-audit.json.
// Usage: BASE=http://127.0.0.1:8100 OUT=../docs/screenshots-v16 PW_CHROMIUM=/opt/pw-browsers/chromium node e2e-so/ui-audit.mjs
import fs from 'node:fs'
import { chromium } from 'playwright'
import AxeBuilder from '@axe-core/playwright'

const BASE = process.env.BASE || 'http://127.0.0.1:8100'
const OUT = process.env.OUT || 'ui-audit'
fs.mkdirSync(OUT, { recursive: true })
const b = await chromium.launch({ ...(process.env.PW_CHROMIUM ? { executablePath: process.env.PW_CHROMIUM } : {}) })
const PAGES = [['cards', '/'], ['status', '/horizon'], ['incidents', '/incidents'], ['agent', '/intelligence/analyst'], ['volumes', '/monitor/volumes'], ['audit', '/govern/audit'], ['s2tm', '/ai/s2tm']]
const results = []

async function session(opts = {}) {
  const ctx = await b.newContext({ viewport: { width: 1440, height: 900 }, ...opts })
  await ctx.request.post(`${BASE}/api/v1/auth/login`, { data: { email: 'admin@cox.com', password: 'Spectrum!Demo2026' }, headers: { 'X-SO-Client': 'web', 'X-EH-Env': 'DEV' } })
  const p = await ctx.newPage()
  await p.addInitScript(() => {
    window.__cls = 0; window.__long = []
    new PerformanceObserver((l) => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.__cls += e.value }).observe({ type: 'layout-shift', buffered: true })
    new PerformanceObserver((l) => { for (const e of l.getEntries()) window.__long.push(Math.round(e.duration)) }).observe({ type: 'longtask', buffered: true })
  })
  return { ctx, p }
}

for (const theme of ['dark', 'light']) {
  const { ctx, p } = await session()
  await p.goto(`${BASE}/`); await p.evaluate((t) => localStorage.setItem('rs_theme', t), theme)
  for (const [name, url] of PAGES) {
    await p.goto(BASE + url); await p.waitForTimeout(1200)
    await p.evaluate(() => { window.__cls = 0; window.__long = [] })       // measure steady state, after the entrance
    await p.waitForTimeout(3500)
    const m = await p.evaluate(() => ({ cls: Math.round(window.__cls * 1000) / 1000, long: window.__long.filter((d) => d > 100), overflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth }))
    const axe = await new AxeBuilder({ page: p }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']).analyze()
    const bad = axe.violations.filter((v) => ['serious', 'critical'].includes(v.impact)).map((v) => ({ id: v.id, n: v.nodes.length, ex: v.nodes.slice(0, 3).map((n) => `${n.target.join(' ')} | ${(n.any[0]?.message || n.failureSummary || '').slice(0, 120)}`) }))
    // axe cannot judge text over gradients or images ("incomplete"): sample the rendered pixels behind each such text
    const maybe = (axe.incomplete.find((v) => v.id === 'color-contrast')?.nodes || []).slice(0, 60)
    const pixelFails = []
    for (const n of maybe) {
      const el = p.locator(n.target.join(' ')).first()
      const box = await el.boundingBox().catch(() => null)
      if (!box || box.width < 4 || box.height < 4 || box.y >= 896 || box.y < 0 || box.x >= 1436) continue
      const info = await el.evaluate((e) => {
        const cs = getComputedStyle(e), r = e.getBoundingClientRect()
        // skip what a person cannot see or that is decorative: aria-hidden art, card backs turned away, covered text, gradient-filled display type
        const hidden = !!e.closest('[aria-hidden="true"]') || cs.webkitTextFillColor === 'rgba(0, 0, 0, 0)' || cs.color === 'rgba(0, 0, 0, 0)'
        const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)
        const covered = !top || !(e === top || e.contains(top) || top.contains(e))
        return { hidden, covered, color: cs.color, size: parseFloat(cs.fontSize), weight: Number(cs.fontWeight), text: (e.textContent || '').trim().slice(0, 50) }
      }).catch(() => null)
      if (!info || !info.text || info.hidden || info.covered) continue
      const clip = { x: Math.max(0, box.x), y: Math.max(0, box.y), width: Math.min(box.width, 1440 - box.x), height: Math.min(box.height, 900 - box.y) }
      const png = (await p.screenshot({ clip })).toString('base64')
      const ratio = await p.evaluate(async ({ png, color }) => {
        const img = new Image(); img.src = 'data:image/png;base64,' + png; await img.decode()
        const c = document.createElement('canvas'); c.width = img.width; c.height = img.height; const g = c.getContext('2d'); g.drawImage(img, 0, 0)
        const d = g.getImageData(0, 0, c.width, c.height).data
        const fg = color.match(/[\d.]+/g).map(Number)
        const lum = (r, gg, b) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }; return 0.2126 * f(r) + 0.7152 * f(gg) + 0.0722 * f(b) }
        const L1 = lum(fg[0], fg[1], fg[2])
        // background = the dominant colour among pixels clearly unlike the text (anti-aliased edges are rarer than the background)
        const buckets = new Map()
        for (let i = 0; i < d.length; i += 4) {
          if (Math.abs(d[i] - fg[0]) + Math.abs(d[i + 1] - fg[1]) + Math.abs(d[i + 2] - fg[2]) < 60) continue
          const k = ((d[i] >> 4) << 8) | ((d[i + 1] >> 4) << 4) | (d[i + 2] >> 4)
          const e = buckets.get(k) || { n: 0, r: 0, g: 0, b: 0 }; e.n++; e.r += d[i]; e.g += d[i + 1]; e.b += d[i + 2]; buckets.set(k, e)
        }
        if (!buckets.size) return null
        const top = [...buckets.values()].sort((x, y) => y.n - x.n)[0]
        const L2 = lum(top.r / top.n, top.g / top.n, top.b / top.n)
        return Math.round(((Math.max(L1, L2) + 0.05) / (Math.min(L1, L2) + 0.05)) * 100) / 100
      }, { png, color: info.color })
      const large = info.size >= 24 || (info.size >= 18.66 && info.weight >= 700)
      if (ratio != null && ratio < (large ? 3 : 4.5)) pixelFails.push(`${ratio}:1 "${info.text}" (${info.size}px)`)
    }
    if (pixelFails.length) { bad.push({ id: 'pixel-contrast', n: pixelFails.length, ex: pixelFails.slice(0, 8) }) }
    await p.screenshot({ path: `${OUT}/audit-${name}-${theme}.png` })
    results.push({ theme, page: name, ...m, axe_serious: bad })
    console.log(`${theme.padEnd(5)} ${name.padEnd(9)} cls=${m.cls} overflowX=${m.overflowX} longTasks>100ms=${m.long.length} axe=${bad.map((x) => `${x.id}(${x.n})`).join(',') || 'clean'}`)
    for (const x of bad) for (const e of x.ex) console.log('      ', e)
  }
  await ctx.close()
}

// reduced motion: the scene paints one still frame and the cards stop floating
{
  const { ctx, p } = await session({ reducedMotion: 'reduce' })
  await p.goto(`${BASE}/`); await p.waitForTimeout(1500)
  const a = await p.evaluate(() => getComputedStyle(document.querySelector('.ws-slot .tilt')).animationName)
  // the backdrop canvas paints one frame and then stays still
  const a1 = await p.evaluate(() => document.querySelector('[data-testid=cards-backdrop] canvas')?.toDataURL().length || 0)
  await p.waitForTimeout(800)
  const a2 = await p.evaluate(() => document.querySelector('[data-testid=cards-backdrop] canvas')?.toDataURL().length || 0)
  const still = a1 > 0 && a1 === a2
  results.push({ check: 'reduced-motion', floatAnimation: a, backgroundStill: still })
  console.log(`reduced-motion: card float=${a} background still poster=${still}`)
  await ctx.close()
}
fs.writeFileSync(`${OUT}/ui-audit.json`, JSON.stringify(results, null, 2))
await b.close()
