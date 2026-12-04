// Records a paced, captioned walkthrough of the whole Resiliency UI (for people, not for assertions).
// Usage (fresh demo data): BASE=http://127.0.0.1:8100 VIDEO=dir PW_CHROMIUM=/opt/pw-browsers/chromium node e2e-so/tour.mjs
import { chromium } from 'playwright'

const BASE = process.env.BASE || 'http://127.0.0.1:8100'
const PW = 'Spectrum!Demo2026'
const b = await chromium.launch({ ...(process.env.PW_CHROMIUM ? { executablePath: process.env.PW_CHROMIUM } : {}), args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--autoplay-policy=no-user-gesture-required'] })
const ctx = await b.newContext({ viewport: { width: 1440, height: 900 }, bypassCSP: true, recordVideo: { dir: process.env.VIDEO || 'video', size: { width: 1440, height: 900 } } })
const p = await ctx.newPage()
const T0 = Date.now()
const wait = (ms) => p.waitForTimeout(ms)
const glide = async (pts, steps = 28, pause = 250) => { for (const [x, y] of pts) { await p.mouse.move(x, y, { steps }); await wait(pause) } }
const type = async (sel, text, delay = 38) => { await p.click(sel); await p.keyboard.type(text, { delay }) }
const idle = () => p.waitForSelector('[data-testid=copilot] button[aria-label="Send"]', { timeout: 40000 })
const smooth = async (dy, ms = 1400) => { await p.evaluate((d) => { const el = document.querySelector('[data-testid=area-stage]') || document.scrollingElement; el.scrollBy({ top: d, behavior: 'smooth' }) }, dy); await wait(ms) }
const rail = async (href) => { await p.click(`[data-testid=area-rail] a[href="${href}"]`); await wait(900) }
const back = async () => { await p.click('[data-testid=back-to-cards]'); await p.waitForSelector('[data-testid=workspaces] .ws-slot.in'); await wait(1600) }
const enter = async (id) => { await p.hover(`[data-testid=card-${id}]`); await wait(900); await p.hover(`[data-testid=open-${id}]`); await wait(300); await p.click(`[data-testid=open-${id}]`); await p.waitForSelector('[data-testid=area-shell]'); await wait(1800) }

// lower-third caption, re-created after any navigation
async function cap(step, title, sub = '') {
  console.log(`[${((Date.now() - T0) / 1000).toFixed(0)}s] ${step} · ${title}`)
  await p.evaluate(([step, title, sub]) => {
    let el = document.getElementById('tour-cap')
    if (!el) {
      el = document.createElement('div'); el.id = 'tour-cap'
      el.style.cssText = 'position:fixed;left:50%;bottom:22px;transform:translateX(-50%);z-index:2147483647;pointer-events:none;max-width:1000px;width:max-content;' +
        'padding:12px 20px;border-radius:14px;background:rgba(6,14,34,.86);backdrop-filter:blur(10px);border:1px solid rgba(120,170,255,.35);' +
        'box-shadow:0 12px 40px rgba(0,0,0,.45);color:#fff;font:600 17px/1.35 Inter,system-ui,sans-serif;transition:opacity .35s;opacity:0'
      document.body.appendChild(el)
    }
    el.innerHTML = `<span style="display:inline-block;margin-right:10px;padding:2px 9px;border-radius:999px;background:#1677ff;font-size:12.5px;letter-spacing:.04em;vertical-align:2px">${step}</span>${title}` +
      (sub ? `<div style="margin-top:4px;font-weight:450;font-size:14px;color:#c9dbff">${sub}</div>` : '')
    requestAnimationFrame(() => { el.style.opacity = '1' })
  }, [step, title, sub])
  await wait(300)
}

async function scene(name, fn) {
  try { await fn() } catch (e) { console.log(`scene "${name}" skipped part: ${String(e.message).split('\n').slice(0, 3).join(' | ')}`); await p.goto(`${BASE}/`).catch(() => undefined); await p.waitForTimeout(1500); await p.screenshot({ path: `${process.env.VIDEO || 'video'}/fail-${name}.png` }).catch(() => undefined) }
}

// ---------------------------------------------------------------- 1. sign-in
// (fields are filled, not typed: the animated sign-in scene makes per-key typing very slow under software rendering)
await scene('sign-in', async () => {
  await p.goto(`${BASE}/login`); await p.waitForSelector('[data-testid=demo-personas]'); await wait(2500)
  await cap('1 · Sign in', 'Spectrum Resiliency UI', 'Your guide reacts to the real sign-in result.')
  await wait(2500)
  await p.fill('#si-email', 'admin@cox.com'); await p.fill('#si-pass', PW); await wait(800)
  await cap('1 · Sign in', 'Signed in as an administrator', 'The session is an HttpOnly cookie; no token is kept in the browser.')
  await p.click('#si-go'); await p.waitForSelector('.si-root.st-ok'); await wait(1500)
  await p.waitForURL(`${BASE}/`, { timeout: 20000 })
})

// ---------------------------------------------------------------- 2. workspace cards
await scene('cards', async () => {
  await p.waitForSelector('[data-testid=workspaces] .ws-slot.in'); await wait(2200)
  await cap('2 · Workspaces', 'Six workspaces, one at a time', 'Administrators also see Control Room. Each card back shows live counts from the server.')
  await wait(1800)
  for (const id of ['config', 'dq', 'agent', 'rel', 'ctrl', 'health']) { await p.hover(`[data-testid=card-${id}]`); await wait(1500) }
  await p.mouse.move(720, 120, { steps: 20 }); await wait(800)
})

// ---------------------------------------------------------------- 3. Pipeline Health
await scene('health', async () => {
  await enter('health')
  await cap('3 · Pipeline Health', 'Status', 'Every data product judged against its SLO: late, failed, zero volume, not started and more.')
  await glide([[800, 360], [1100, 300], [1200, 430]], 26, 450)
  await smooth(700, 1800); await smooth(-700, 1200)
  await rail('/monitor/exports'); await cap('3 · Pipeline Health', 'File transfers', 'S3 parts, done files and header-excluded counts against the source.'); await wait(2600)
  await rail('/products'); await cap('3 · Pipeline Health', 'Data products', 'Owners, tiers, schedules and contracts.'); await wait(2400)
  await rail('/incidents'); await cap('3 · Pipeline Health', 'Incidents', 'Informational: what happened, the evidence and the impact. Nothing is run from the app.'); await wait(2200)
  await p.click('text=Contact Dictionary: zero rows loaded'); await p.waitForSelector('[data-testid=timeline]'); await wait(1600)
  await cap('3 · Pipeline Health', 'Incident: Contact Dictionary loaded 0 rows', 'Load audit, the header-only upstream file, the expected band, downstream impact and runbook.')
  await smooth(520, 1800); await smooth(-520, 900)
  await p.click('[data-testid=ack]'); await wait(900); await p.click('[data-testid=investigate]'); await wait(1000)
  await cap('3 · Pipeline Health', 'Ask why', 'The agent streams a cited answer. Every number links to the read-only query behind it.')
  await p.click('[data-testid=ask-why]')
  await p.waitForSelector('[data-testid=assistant-turn] >> text=How was this determined?', { timeout: 40000 }); await wait(1600)
  await p.click('text=How was this determined?'); await wait(1400)
  await p.locator('[data-testid=copilot] .scroll-thin').first().evaluate((el) => el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })); await wait(2600)
  await p.click('button[aria-label="Close Analyst"]'); await wait(700)
  await back()
})

// ---------------------------------------------------------------- 4. Data Quality
await scene('dq', async () => {
  await enter('dq')
  await cap('4 · Data Quality', 'Error handling flow', 'Where rows were rejected, and why.')
  await p.waitForSelector('[aria-label^="Contact Dictionary:"]', { timeout: 30000 }).catch(() => undefined); await wait(2200)
  await p.click('[aria-label^="Contact Dictionary:"]').catch(() => undefined); await wait(2600); await p.keyboard.press('Escape'); await wait(500)
  await rail('/monitor/volumes'); await cap('4 · Data Quality', 'Volume trending', 'The anomaly engine flags unusual days against a robust baseline.')
  await p.waitForSelector('text=Anomalies found', { timeout: 20000 }).catch(() => undefined); await wait(2000)
  await p.locator('section[aria-labelledby=anlist] button').first().click().catch(() => undefined); await wait(2600)
  await rail('/dq/trending'); await cap('4 · Data Quality', 'DQ trending', 'Reject trends by rule, product and source.'); await wait(2800)
  await rail('/intelligence/reports')
  await cap('4 · Data Quality', 'Reports', 'The executive report and every trending report you produce, in one place.')
  await p.click('[data-testid=gen-pdf]'); await p.waitForSelector('[data-testid=report-download]', { timeout: 30000 }).catch(() => undefined); await wait(2400)
  await back()
})

// ---------------------------------------------------------------- 5. Insight Agent
await scene('agent', async () => {
  await enter('agent')
  if (!p.url().includes('/intelligence/analyst')) await rail('/intelligence/analyst')
  await p.waitForSelector('[data-testid=jira-card]'); await wait(800)
  await cap('5 · Insight Agent', 'Read-only by design', 'Pick a database an administrator onboarded. Every query is checked by the server and runs read-only.')
  await p.click('[data-testid=connection-picker-trigger]'); await wait(1800); await p.keyboard.press('Escape'); await wait(400)
  await cap('5 · Insight Agent', 'Connect Jira with your own token', 'Checked against Jira, then encrypted. Only the last four characters are ever shown back.')
  await p.click('[data-testid=jira-connect]'); await wait(700); await type('[data-testid=jira-token]', 'my-personal-jira-token-4821', 30); await wait(500)
  await p.click('[data-testid=jira-save]'); await p.waitForSelector('[data-testid=jira-connected]'); await wait(1800)
  await cap('5 · Insight Agent', 'Jira analysis', 'Search and issue reads only, each cited with a J- id. No ticket is ever changed.')
  await type('textarea[aria-label="Ask the agent"]', 'Which Jira tickets are open?'); await p.keyboard.press('Enter'); await idle(); await wait(2600)
  await type('textarea[aria-label="Ask the agent"]', 'Summarise DATA-412'); await p.keyboard.press('Enter'); await idle(); await wait(2800)
  await cap('5 · Insight Agent', 'Claude only where it adds something', 'Each answer shows its engine and cost. These came from the evidence engine: $0.')
  await p.hover('[data-testid=engine-badge] >> nth=-1').catch(() => undefined); await wait(2600)
  await cap('5 · Insight Agent', 'Your own Claude cap', 'Raise or lower your monthly cap, up to the ceiling an administrator set.')
  await p.click('[data-testid=claude-cap-change]'); await wait(600)
  await p.fill('[data-testid=claude-cap-input]', ''); await type('[data-testid=claude-cap-input]', '40', 120); await wait(700)
  await p.click('[data-testid=claude-cap-save]'); await wait(2400)
  await cap('5 · Insight Agent', 'Switch the database: still read-only', 'The HR store only exposes CHARTER_HR, so a query on CHARTER is refused by the guard.')
  await p.click('[data-testid=connection-picker-trigger]'); await wait(700); await p.click('[data-testid=connection-picker-opt-CHARTER_HR_DODS]'); await wait(900)
  await type('textarea[aria-label="Ask the agent"]', 'SELECT * FROM CHARTER.ACCOUNT', 30); await p.keyboard.press('Enter'); await idle(); await wait(3000)
  await p.focus('[data-testid=connection-picker-trigger]'); await p.keyboard.press('Enter'); await wait(400); await p.keyboard.press('Home'); await p.keyboard.press('Enter'); await wait(500)
  await back()
})

// ---------------------------------------------------------------- 6. Data Reliability
await scene('rel', async () => {
  await enter('rel')
  await cap('6 · Data Reliability', 'S2TM testing', 'Source-to-target mapping tests, run on their own.'); await wait(2800)
  await rail('/ai/reliability'); await cap('6 · Data Reliability', 'Test and validate', 'Discover, evaluate and report on reliability scenarios.'); await wait(3000)
  await rail('/investigate/sql')
  await cap('6 · Data Reliability', 'SQL analysis', 'One SELECT, allowed schemas, row cap and timeout. Every run is logged.')
  await p.click('[data-testid=run-sql]'); await p.waitForSelector('text=rows', { timeout: 20000 }); await wait(2200)
  await p.click('text=Try a blocked statement'); await p.click('[data-testid=run-sql]'); await p.waitForSelector('[role=alert]'); await wait(2600)
  await back()
})

// ---------------------------------------------------------------- 7. Configurator
await scene('config', async () => {
  await enter('config')
  await cap('7 · Configurator', 'EH configurations', 'The error-handling framework configuration, with the existing studio tools.'); await wait(2600)
  await rail('/studio/pipeline'); await cap('7 · Configurator', 'Pipeline builder'); await wait(2400)
  await rail('/studio/compare'); await cap('7 · Configurator', 'Config comparison', 'Compare configurations across environments.'); await wait(2400)
  await back()
})

// ---------------------------------------------------------------- 8. Control Room (admin)
await scene('ctrl', async () => {
  await enter('ctrl')
  await cap('8 · Control Room (administrators)', 'Audit trail', 'Every sign-in, query, Jira read, token change and Claude cap change.'); await wait(3000)
  await rail('/admin/connections'); await cap('8 · Control Room (administrators)', 'Connections', 'The databases an administrator onboards. The agent can use only these.'); await wait(2600)
  await rail('/govern/health'); await cap('8 · Control Room (administrators)', 'System health', 'Component checks and the active analysis engine.'); await wait(2600)
  await back()
})

// ---------------------------------------------------------------- 9. light mode and close
await scene('theme', async () => {
  await cap('9 · Light and dark', 'The new theme spreads out from the switch', 'Each workspace keeps its colour in both themes.')
  await p.click('[data-testid=theme-switch]'); await wait(2600)
  for (const id of ['health', 'agent']) { await p.hover(`[data-testid=card-${id}]`); await wait(1300) }
  await enter('health')
  await cap('9 · Light and dark', 'The workspace colour holds in both themes', 'Clean pages; the card colour carries the identity.'); await wait(2400)
  await p.click('[data-testid=theme-switch]'); await wait(2600)
  await back()
  await cap('Spectrum Resiliency UI', 'Health, quality, reliability, configuration and analysis in one place', 'Read-only analysis · cited evidence · Claude only where it adds something')
  await wait(4500)
})

await ctx.close(); await b.close()
console.log('recorded')
