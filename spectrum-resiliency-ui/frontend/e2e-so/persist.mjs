import { chromium } from 'playwright'
import fs from 'node:fs'
// Work survives navigation: S2TM scan, a running job in the header marker (cancel from another page), SQL analysis result, sign-out clears everything.
// Run against a demo backend:  BASE=http://127.0.0.1:8100 node e2e-so/persist.mjs   (OUT defaults to docs/screenshots-final/persist)
import path from 'node:path'
import { fileURLToPath } from 'node:url'
const HERE = path.dirname(fileURLToPath(import.meta.url))
const BASE = process.env.BASE || 'http://127.0.0.1:8100', OUT = process.env.OUT || path.join(HERE, '..', '..', 'docs', 'screenshots-final', 'persist')
const MAP = path.join(HERE, 'fixtures', 's2tm-map.xlsx')
fs.mkdirSync(OUT, { recursive: true })
const out = []
const ok = (name, pass, info = '') => { out.push({ name, pass }); console.log(pass ? 'PASS' : 'FAIL', name, info) }
const browser = await chromium.launch({ executablePath: '/opt/pw-browsers/chromium', args: ['--no-sandbox'] })
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } })
const p = await ctx.newPage()
const errs = []; p.on('pageerror', (e) => errs.push(String(e).slice(0, 160)))
const spa = async (path) => { await p.evaluate((x) => { history.pushState({}, '', x); window.dispatchEvent(new PopStateEvent('popstate')) }, path); await p.waitForTimeout(900) }
await p.goto(BASE + '/login'); await p.fill('#si-email', 'admin@cox.com'); await p.fill('#si-pass', 'Spectrum!Demo2026'); await p.click('#si-go'); await p.waitForURL(BASE + '/')

for (const theme of ['light', 'dark']) {
  await p.evaluate((t) => localStorage.setItem('rs_theme', t), theme)
  // ---------------- S2TM: scan, leave, come back
  await p.goto(BASE + '/ai/s2tm'); await p.waitForSelector('[data-testid=s2tm-file]')
  if (await p.locator('[data-testid=start-over]').count()) { p.once('dialog', (d) => d.accept()); await p.click('[data-testid=start-over]'); await p.waitForTimeout(600) }
  await p.setInputFiles('[data-testid=s2tm-file]', MAP); await p.click('[data-testid=s2tm-analyze]')
  await p.waitForSelector('[data-testid=coverage-headline]', { timeout: 30000 }); await p.waitForTimeout(2500)
  const head1 = (await p.textContent('[data-testid=coverage-headline]')).trim()
  await p.screenshot({ path: `${OUT}/s2tm-before-${theme}.png` })
  await spa('/monitor/health'); await spa('/ai/s2tm')
  ok(`${theme}: S2TM scan is still there after leaving the page and coming back`, (await p.locator('[data-testid=coverage-headline]').count()) === 1 && (await p.locator('[data-testid=restored-banner]').count()) === 1, head1.slice(0, 60))
  await p.screenshot({ path: `${OUT}/s2tm-after-nav-${theme}.png` })
  await p.reload(); await p.waitForTimeout(2500)
  ok(`${theme}: S2TM scan is still there after a full reload`, (await p.locator('[data-testid=coverage-headline]').count()) === 1, '')
  await p.screenshot({ path: `${OUT}/s2tm-after-reload-${theme}.png` })

  // ---------------- a running job shows in the header marker and can be cancelled from another page
  const started = await p.evaluate(async () => {
    const csrf = (document.cookie.match(/(?:^|;\s*)so_csrf=([^;]+)/) || [])[1] || ''
    const r = await fetch('/api/v1/ai-reliability/profile-job', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': decodeURIComponent(csrf), 'X-EH-Env': 'DEV' }, body: JSON.stringify({ env: 'DEV', schema_name: 'EDW', table: 'LABOR_SNAPSHOT_INT', sample_size: 50 }) })
    return r.status
  })
  ok(`${theme}: a server job could be started for the marker check`, started === 200, String(started))
  await spa('/monitor/health'); await p.waitForTimeout(1500)
  const marker = p.locator('[data-testid=running-job-marker]')
  ok(`${theme}: the running-job marker shows on another page`, (await marker.count()) === 1)
  if (await marker.count()) {
    await marker.click(); await p.waitForTimeout(400)
    await p.screenshot({ path: `${OUT}/marker-open-${theme}.png` })
    ok(`${theme}: the marker list names the job and offers Cancel`, (await p.locator('[data-testid=running-job-cancel]').count()) >= 1)
    if (await p.locator('[data-testid=running-job-cancel]').count()) { await p.click('[data-testid=running-job-cancel]'); await p.waitForTimeout(4500) }
    ok(`${theme}: cancelling from the marker clears it`, (await p.locator('[data-testid=running-job-marker]').count()) === 0 || (await p.locator('[data-testid=running-job-cancel]').count()) === 0)
  }

  // ---------------- SQL analysis: query + result survive
  await p.goto(BASE + '/investigate/sql'); await p.waitForSelector('[data-testid=run-sql]')
  await p.click('[data-testid=run-sql]'); await p.waitForSelector('#res', { timeout: 20000 })
  const title1 = (await p.textContent('#res')).slice(0, 40)
  await spa('/monitor/health'); await spa('/investigate/sql')
  ok(`${theme}: SQL analysis result is still shown after leaving and coming back`, (await p.locator('#res').count()) === 1, title1)
  await p.screenshot({ path: `${OUT}/sql-after-nav-${theme}.png` })
  await p.reload(); await p.waitForTimeout(1800)
  ok(`${theme}: SQL analysis result survives a reload`, (await p.locator('#res').count()) === 1)
  await p.click('[data-testid=sql-clear]'); await p.waitForTimeout(600)
  ok(`${theme}: Clear result removes it`, (await p.locator('#res').count()) === 0)
}

// ---------------- sign-out removes everything
await p.goto(BASE + '/ai/s2tm'); await p.waitForTimeout(1500)
const before = await p.evaluate(() => Object.keys(localStorage).filter((k) => k.startsWith('so_ps:')).length)
// use the real UI path for logout so the client-side clean-up runs
await p.click('[data-testid=user-menu], .ws-user, button[aria-label*="account" i]').catch(() => undefined)
const logoutBtn = p.getByRole('menuitem', { name: /sign out|log out/i }).or(p.getByRole('button', { name: /sign out|log out/i })).first()
if (await logoutBtn.count()) await logoutBtn.click().catch(() => undefined)
await p.waitForTimeout(1500)
const leftKeys = await p.evaluate(() => Object.keys(localStorage).filter((k) => k.startsWith('so_ps:')))
const after = leftKeys.length
ok('sign-out removes every kept page state', before > 0 && after === 0, `before=${before} after=${after}`)
ok('no page errors', errs.length === 0, errs.join(' | '))
await browser.close()
console.log(out.filter((x) => !x.pass).length ? 'SOME FAILED' : 'ALL PASSED')
process.exit(out.every((x) => x.pass) ? 0 : 1)
