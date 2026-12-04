// Transition smoothness check: sign-in -> cards, cards -> workspace, workspace -> cards, under 4x CPU throttling.
// Records, for each transition, the worst frame gap (requestAnimationFrame deltas), how many frames took longer than 50 ms,
// and the long tasks / long animation frames the browser reported. Prints a table; with --assert it fails when a number is
// above a generous ceiling (the ceilings are for a loaded CI sandbox, not the target feel: the printed numbers are the point).
//
//   BASE=http://127.0.0.1:5192 node e2e-so/transition-perf.mjs [--assert] [--json out.json]
import { chromium } from '/opt/node22/lib/node_modules/playwright/index.mjs'
import fs from 'node:fs'

const BASE = process.env.BASE || 'http://127.0.0.1:5192'
const ASSERT = process.argv.includes('--assert')
const JSON_OUT = (() => { const i = process.argv.indexOf('--json'); return i > 0 ? process.argv[i + 1] : '' })()
const THROTTLE = Number(process.env.THROTTLE || 4)
const SIZES = (process.env.SIZES || '1440x900,390x844').split(',').map((s) => s.split('x').map(Number))
const THEMES = (process.env.THEMES || 'light,dark').split(',')
// ceilings (ms / counts) per transition, generous on purpose
const LIMIT = { worst: 400, slow: 14, longTask: 700 }

const probe = () => {
  const w = window
  if (w.__perf) return
  const p = { frames: [], long: [], loaf: [], on: false, last: 0 }
  w.__perf = p
  const tick = (t) => { if (p.on) { if (p.last) p.frames.push(t - p.last); p.last = t } else p.last = 0; requestAnimationFrame(tick) }
  requestAnimationFrame(tick)
  try { new PerformanceObserver((l) => { if (p.on) for (const e of l.getEntries()) p.long.push(e.duration) }).observe({ entryTypes: ['longtask'] }) } catch { /* */ }
  try { new PerformanceObserver((l) => { if (p.on) for (const e of l.getEntries()) p.loaf.push(e.duration) }).observe({ entryTypes: ['long-animation-frame'] }) } catch { /* */ }
}
const start = (page) => page.evaluate(() => { const p = window.__perf; p.frames = []; p.long = []; p.loaf = []; p.last = 0; p.on = true })
const stop = (page) => page.evaluate(() => {
  const p = window.__perf; p.on = false
  const f = p.frames.slice(2)
  return { frames: f.length, worst: Math.round(Math.max(0, ...f)), slow: f.filter((d) => d > 50).length, over100: f.filter((d) => d > 100).length,
    longTasks: p.long.length, longTaskMax: Math.round(Math.max(0, ...p.long)), loafMax: Math.round(Math.max(0, ...p.loaf)) }
})

const rows = []
const browser = await chromium.launch({ executablePath: '/opt/pw-browsers/chromium', args: ['--no-sandbox', '--autoplay-policy=no-user-gesture-required'] })
for (const [w, h] of SIZES) for (const theme of THEMES) {
  const ctx = await browser.newContext({ viewport: { width: w, height: h } })
  await ctx.addInitScript((t) => { try { localStorage.setItem('rs_theme', t) } catch { /* */ } }, theme)
  await ctx.addInitScript(probe)
  if (process.env.NOVIDEO) await ctx.route('**/*.mp4', (r) => r.abort())
  const page = await ctx.newPage()
  const cdp = await ctx.newCDPSession(page)
  const errs = []; page.on('pageerror', (e) => errs.push(String(e).slice(0, 100)))
  const tag = `${w}x${h} ${theme}`
  // warm the app (chunks, fonts) once at full speed so the first measurement is about the transition, not the cold network
  await page.goto(BASE + '/login'); await page.waitForSelector('#si-email')
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: THROTTLE })
  await page.fill('#si-email', 'admin@cox.com'); await page.fill('#si-pass', 'Spectrum!Demo2026')
  await page.waitForTimeout(800)

  await start(page)
  await page.click('#si-go')
  await page.waitForSelector('[data-testid=workspaces]', { timeout: 30000 })
  await page.waitForFunction(() => document.querySelectorAll('.ws-slot.in').length >= 3, null, { timeout: 15000 }).catch(() => undefined)
  await page.waitForTimeout(1800)
  rows.push({ tag, step: 'sign-in -> cards', ...(await stop(page)) })

  // open the centred card the way a person does: rest on it (it turns over), then press its Open button
  await page.waitForTimeout(600)
  const slot = page.locator('.ws-slot[tabindex="0"]')
  if (process.env.OPEN !== 'key') await slot.hover().catch(() => undefined)   // OPEN=key: press Enter on the card without resting on it first
  await page.waitForTimeout(900)
  await start(page)
  const btn = slot.locator('button.open')
  if (process.env.OPEN !== 'key' && await btn.count() && await btn.first().isVisible().catch(() => false)) await btn.first().click({ force: true }).catch(() => undefined)
  else await page.evaluate(() => { const c = document.querySelector('.ws-slot[tabindex="0"]'); c && c.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })) })
  const entered = await page.waitForSelector('[data-testid=area-shell]', { timeout: 2500 }).then(() => true).catch(() => false)
  if (!entered) await page.evaluate(() => { const c = document.querySelector('.ws-slot[tabindex="0"]'); c && c.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })) })   // a phone-size card: the button was not reachable, use the keyboard path
  await page.waitForSelector('[data-testid=area-shell]', { timeout: 30000 })
  await page.waitForTimeout(1600)
  rows.push({ tag, step: 'cards -> workspace', ...(await stop(page)) })
  await page.screenshot({ path: `/tmp/claude-0/tp-${w}-${theme}-area.png` })

  await start(page)
  await page.click('a.ws-brand, [aria-label^="Spectrum, all workspaces"]').catch(() => page.goto(BASE + '/'))
  await page.waitForSelector('[data-testid=workspaces]', { timeout: 30000 })
  await page.waitForTimeout(1600)
  rows.push({ tag, step: 'workspace -> cards', ...(await stop(page)) })
  if (errs.length) console.log(tag, 'page errors:', errs)
  await ctx.close()
}
await browser.close()

const pad = (s, n) => String(s).padEnd(n)
console.log(`\nCPU throttle ${THROTTLE}x  (frames over 50 ms / worst frame / long tasks)`)
console.log(pad('size theme', 16) + pad('transition', 22) + pad('frames', 8) + pad('worst', 8) + pad('>50ms', 8) + pad('>100ms', 8) + pad('longTasks', 10) + pad('ltMax', 7) + 'loafMax')
for (const r of rows) console.log(pad(r.tag, 16) + pad(r.step, 22) + pad(r.frames, 8) + pad(r.worst, 8) + pad(r.slow, 8) + pad(r.over100, 8) + pad(r.longTasks, 10) + pad(r.longTaskMax, 7) + r.loafMax)
if (JSON_OUT) fs.writeFileSync(JSON_OUT, JSON.stringify(rows, null, 1))
if (ASSERT) {
  const bad = rows.filter((r) => r.worst > LIMIT.worst || r.slow > LIMIT.slow || r.longTaskMax > LIMIT.longTask)
  if (bad.length) { console.log('\nFAIL: over the ceiling', LIMIT); bad.forEach((r) => console.log(' ', r.tag, r.step, `worst=${r.worst} slow=${r.slow} longTaskMax=${r.longTaskMax}`)); process.exit(1) }
  console.log('\nPASS: every transition is under the ceiling', LIMIT)
}
