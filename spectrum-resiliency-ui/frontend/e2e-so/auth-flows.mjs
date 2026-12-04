// Auth flows in a real browser: (1) a Cox user is taken to the move step and then signs in with the Spectrum email;
// (2) a new person requests access (the demo is told to refuse the Oracle insert, so it is queued), the administrator sees it as
// "queued locally", approves it with a role and environments, and the new person signs in; (3) a second request is rejected.
// BASE is the app (default a throwaway vite on 5194 proxied to a demo server on 8130). Run: node e2e-so/auth-flows.mjs
import { chromium } from '/opt/node22/lib/node_modules/playwright/index.mjs'
import fs from 'node:fs'
const BASE = process.env.BASE || 'http://127.0.0.1:5194'
const OUT = process.env.OUT || '/home/user/spectrum-one/docs/screenshots-final/auth'
fs.mkdirSync(OUT, { recursive: true })
const PW = 'Spectrum!Demo2026', NEW = 'Quartz-Harbor-Lamp-77!'
let fails = 0
const ok = (name, cond, extra = '') => { console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}${extra ? '  -- ' + extra : ''}`); if (!cond) fails++ }
const b = await chromium.launch({ executablePath: '/opt/pw-browsers/chromium', args: ['--no-sandbox'] })

const ALL = [['light', 1440, 900], ['dark', 390, 844]]
for (const [theme, w, h] of ALL.filter(([t]) => !process.env.ONLY || process.env.ONLY === t)) {
  const tag = `${theme}-${w}`
  const mk = async () => {
    const ctx = await b.newContext({ viewport: { width: w, height: h } })
    await ctx.addInitScript((t) => { try { localStorage.setItem('rs_theme', t); localStorage.setItem('rs_motion', 'off') } catch {} }, theme)
    const p = await ctx.newPage(); const errs = []; p.on('pageerror', (e) => errs.push(String(e).slice(0, 120)))
    return { ctx, p, errs }
  }
  // 1. a Cox user moves to the Spectrum email
  {
    const { ctx, p, errs } = await mk()
    const stamp = Date.now().toString(36)
    await p.goto(BASE + '/login'); await p.fill('#si-email', 'jordan.smith@cox.com'); await p.fill('#si-pass', PW); await p.click('#si-go')
    await p.waitForSelector('[data-testid=move-account]', { timeout: 15000 })
    ok(`${tag}: Cox sign-in lands on the move screen`, true)
    await p.screenshot({ path: `${OUT}/move-${tag}.png` })
    await p.fill('#mv-email', `jordan.smith${theme === 'dark' ? '2' : ''}@spectrum.com`)
    await p.fill('[data-testid=move-password]', NEW); await p.fill('[data-testid=move-password2]', NEW)
    await p.waitForSelector('text=Strong password', { timeout: 8000 }).catch(() => undefined)
    await p.screenshot({ path: `${OUT}/move-filled-${tag}.png` })
    const dis = await p.getAttribute('[data-testid=move-submit]', 'disabled')
    ok(`${tag}: move button enabled for a Spectrum email and strong password`, dis === null)
    if (dis === null) { await p.click('[data-testid=move-submit]'); await p.waitForURL((u) => !u.pathname.startsWith('/login'), { timeout: 20000 }).catch(() => undefined) }
    ok(`${tag}: after the move the person is signed in`, !p.url().includes('/login'), p.url().replace(BASE, ''))
    ok(`${tag}: no page errors (move)`, errs.length === 0, errs.join('|'))
    await ctx.close()
    if (theme === 'light') {
      // the old Cox ID now points to the Spectrum email
      const c2 = await mk()
      await c2.p.goto(BASE + '/login'); await c2.p.fill('#si-email', 'jordan.smith@cox.com'); await c2.p.fill('#si-pass', PW); await c2.p.click('#si-go')
      await c2.p.waitForSelector('text=moved to your Spectrum account', { timeout: 10000 }).then(() => ok('old Cox ID points to the Spectrum email', true)).catch(() => ok('old Cox ID points to the Spectrum email', false))
      await c2.ctx.close()
    }
  }
  // 2. a new person requests access; the administrator approves it
  {
    const email = `new.${theme}.${w}@spectrum.com`
    const { ctx, p, errs } = await mk()
    await p.goto(BASE + '/signup')
    await p.fill('#su-email', email); await p.fill('#su-name', 'Nia Newcomer'); await p.fill('#su-pw', NEW); await p.fill('#su-pw2', NEW)
    await p.screenshot({ path: `${OUT}/request-${tag}.png` })
    await p.click('button[type=submit]')
    await p.waitForSelector('text=Request sent', { timeout: 10000 }).then(() => ok(`${tag}: the request is accepted (no dead "unavailable" message)`, true)).catch(async () => { ok(`${tag}: the request is accepted`, false, (await p.textContent('[role=alert]').catch(() => '')) || ''); })
    await p.screenshot({ path: `${OUT}/request-sent-${tag}.png` })
    await ctx.close()
    // before approval: a clear message
    const w1 = await mk()
    await w1.p.goto(BASE + '/login'); await w1.p.fill('#si-email', email); await w1.p.fill('#si-pass', NEW); await w1.p.click('#si-go')
    await w1.p.waitForSelector('text=awaiting admin approval', { timeout: 10000 }).then(() => ok(`${tag}: before approval the person is told it is awaiting approval`, true)).catch(() => ok(`${tag}: awaiting-approval message`, false))
    await w1.ctx.close()
    // the administrator
    const a = await mk()
    await a.p.goto(BASE + '/login'); await a.p.fill('#si-email', 'admin@cox.com'); await a.p.fill('#si-pass', PW); await a.p.click('#si-go')
    await a.p.waitForURL((u) => !u.pathname.startsWith('/login'), { timeout: 20000 })
    await a.p.goto(BASE + '/admin/users'); await a.p.waitForSelector(`text=${email}`, { timeout: 15000 })
    const queued = await a.p.locator('[data-testid=queued-badge]').count()
    ok(`${tag}: the administrator sees the request, marked "queued locally"`, queued >= 1)
    await a.p.screenshot({ path: `${OUT}/admin-pending-${tag}.png` })
    const row = a.p.locator('tr', { hasText: email }).first()
    await row.locator('[data-testid=approve-open]').click()
    await a.p.waitForSelector('[data-testid=decide-confirm]')
    await a.p.getByRole('radio', { name: 'Editor' }).first().click().catch(() => undefined)
    await a.p.waitForTimeout(600)
    await a.p.screenshot({ path: `${OUT}/approve-dialog-${tag}.png` })
    await a.p.click('[data-testid=decide-confirm]')
    await a.p.waitForSelector('[data-testid=decide-confirm]', { state: 'detached', timeout: 10000 }).catch(() => undefined)
    await a.p.waitForTimeout(800)
    const stillQueued = await a.p.locator('tr', { hasText: email }).locator('[data-testid=queued-badge]').count()
    ok(`${tag}: after approval the request is no longer queued`, stillQueued === 0)
    // reject a second request
    await a.ctx.close()
    const e2 = `reject.${theme}.${w}@spectrum.com`
    const r2 = await mk()
    await r2.p.goto(BASE + '/signup'); await r2.p.fill('#su-email', e2); await r2.p.fill('#su-name', 'Rex Reject'); await r2.p.fill('#su-pw', NEW); await r2.p.fill('#su-pw2', NEW); await r2.p.click('button[type=submit]')
    await r2.p.waitForSelector('text=Request sent', { timeout: 10000 }).catch(() => undefined)
    await r2.ctx.close()
    const a2 = await mk()
    await a2.p.goto(BASE + '/login'); await a2.p.fill('#si-email', 'admin@cox.com'); await a2.p.fill('#si-pass', PW); await a2.p.click('#si-go')
    await a2.p.waitForURL((u) => !u.pathname.startsWith('/login'), { timeout: 20000 })
    await a2.p.goto(BASE + '/admin/users'); await a2.p.waitForSelector(`text=${e2}`, { timeout: 15000 })
    await a2.p.locator('tr', { hasText: e2 }).first().locator('[data-testid=reject-open]').click()
    await a2.p.fill('#rej-reason', 'not on the team')
    await a2.p.screenshot({ path: `${OUT}/reject-dialog-${tag}.png` })
    await a2.p.click('[data-testid=decide-confirm]')
    await a2.p.waitForTimeout(1200)
    ok(`${tag}: a rejected request leaves the pending list`, (await a2.p.locator('tr', { hasText: e2 }).locator('[data-testid=queued-badge]').count()) === 0)
    await a2.ctx.close()
    // the approved person signs in
    const n = await mk()
    await n.p.goto(BASE + '/login'); await n.p.fill('#si-email', email); await n.p.fill('#si-pass', NEW); await n.p.click('#si-go')
    await n.p.waitForURL((u) => !u.pathname.startsWith('/login'), { timeout: 20000 }).then(() => ok(`${tag}: the approved person signs in`, true)).catch(() => ok(`${tag}: the approved person signs in`, false, n.p.url()))
    await n.ctx.close()
    ok(`${tag}: no page errors (request)`, errs.length === 0, errs.join('|'))
  }
}
await b.close()
console.log(fails ? `FAILED ${fails}` : 'ALL PASS')
process.exit(fails ? 1 : 0)
