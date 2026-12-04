// Motion smoothness probe: frame intervals while the sign-in scene runs, on the cards page, while switching pages and
// while scrolling, with the CPU slowed 4x (a busy laptop). Reports p50 / p95 frame time and the share of frames over
// 25 ms (visible stutter). Usage: BASE=http://127.0.0.1:8100 PW_CHROMIUM=/opt/pw-browsers/chromium node e2e-so/motion-perf.mjs
import { chromium } from 'playwright'

const BASE = process.env.BASE || 'http://127.0.0.1:8100'
const RATE = Number(process.env.CPU || 4)
const b = await chromium.launch({ ...(process.env.PW_CHROMIUM ? { executablePath: process.env.PW_CHROMIUM } : {}), args: ['--enable-gpu-rasterization', '--ignore-gpu-blocklist'] })

async function page(theme = 'light', auth = true) {
  const ctx = await b.newContext({ viewport: { width: 1440, height: 900 } })
  if (auth) await ctx.request.post(`${BASE}/api/v1/auth/login`, { data: { email: 'admin@cox.com', password: 'Spectrum!Demo2026' }, headers: { 'X-SO-Client': 'web', 'X-EH-Env': 'DEV' } })
  await ctx.addInitScript((t) => { try { localStorage.setItem('rs_theme_v', '2'); localStorage.setItem('rs_theme', t) } catch { /* */ } }, theme)
  const p = await ctx.newPage()
  const cdp = await ctx.newCDPSession(p)
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: RATE })
  return { ctx, p }
}
const startRec = (p) => p.evaluate(() => { window.__f = []; let last = performance.now(); const tick = (n) => { window.__f.push(n - last); last = n; if (window.__rec) requestAnimationFrame(tick) }; window.__rec = true; requestAnimationFrame(tick) })
const stopRec = async (p) => { const f = await p.evaluate(() => { window.__rec = false; return window.__f.slice(2) }); const s = [...f].sort((a, b2) => a - b2); const q = (x) => s[Math.min(s.length - 1, Math.floor(s.length * x))] || 0
  return { frames: f.length, p50: +q(0.5).toFixed(1), p95: +q(0.95).toFixed(1), jank: +(100 * f.filter((x) => x > 25).length / Math.max(1, f.length)).toFixed(1) } }
const out = {}
const wiggle = async (p, ms) => { const t0 = Date.now(); let i = 0; while (Date.now() - t0 < ms) { await p.mouse.move(500 + Math.sin(i / 6) * 300, 450 + Math.cos(i / 5) * 200, { steps: 2 }); i++; await p.waitForTimeout(16) } }

{ const { ctx, p } = await page('dark', false)
  await p.goto(`${BASE}/login`); await p.waitForSelector('#si-email'); await p.waitForTimeout(2500)
  await startRec(p); await wiggle(p, 4000); out['sign-in (mouse moving)'] = await stopRec(p)
  await p.click('#si-email'); await startRec(p); await p.keyboard.type('someone.name@spectrum.com', { delay: 70 }); out['sign-in (typing)'] = await stopRec(p)
  await ctx.close() }
for (const theme of ['light', 'dark']) {
  const { ctx, p } = await page(theme)
  await p.goto(`${BASE}/`); await p.waitForSelector('[data-testid=workspaces] .ws-slot.in'); await p.waitForTimeout(2500)
  await startRec(p); await wiggle(p, 3500); out[`${theme} cards (hover)`] = await stopRec(p)
  await p.goto(`${BASE}/monitor/exceptions`); await p.waitForTimeout(3000)
  await startRec(p)
  for (const t of ['DQ trending', 'Volume trending', 'Error handling flow', 'Load trending detail']) { await p.getByRole('link', { name: t }).first().click().catch(() => undefined); await p.waitForTimeout(1300) }
  out[`${theme} page switches`] = await stopRec(p)
  await p.goto(`${BASE}/products`); await p.waitForTimeout(2500)
  await startRec(p); for (let i = 0; i < 24; i++) { await p.mouse.wheel(0, i < 12 ? 120 : -120); await p.waitForTimeout(60) } out[`${theme} scroll`] = await stopRec(p)
  await ctx.close()
}
console.table(out)
await b.close()
