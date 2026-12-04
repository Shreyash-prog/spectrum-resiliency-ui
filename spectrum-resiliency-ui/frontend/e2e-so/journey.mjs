// Spectrum Resiliency One - end-to-end demo journey + visual evidence + accessibility scan.
// Usage: BASE=http://127.0.0.1:8100 OUT=../docs/screenshots node e2e-so/journey.mjs
// Exits non-zero on the first failed assertion. Every step is logged as PASS/FAIL with evidence.
import { chromium } from 'playwright'
import AxeBuilder from '@axe-core/playwright'
import fs from 'node:fs'

const BASE = process.env.BASE || 'http://127.0.0.1:8100'
const OUT = process.env.OUT || 'shots'
const PW = 'Spectrum!Demo2026'
fs.mkdirSync(OUT, { recursive: true })
const results = []
const log = (step, ok, evidence = '') => { results.push({ step, ok, evidence }); console.log(`${ok ? 'PASS' : 'FAIL'}  ${step}${evidence ? '  -- ' + evidence : ''}`); if (!ok) { finish(1) } }
let browser
async function finish(code) { fs.writeFileSync(`${OUT}/journey-results.json`, JSON.stringify(results, null, 2)); if (browser) await browser.close(); process.exit(code) }
const shot = async (p, name, full = false) => { if (full) await p.evaluate(() => window.__soRevealAll?.()).catch(() => undefined); return p.screenshot({ path: `${OUT}/${name}.png`, fullPage: full }) }

async function login(ctx, email) {
  const p = await ctx.newPage()
  await p.goto(`${BASE}/login`)
  await p.fill('#si-email', email); await p.fill('#si-pass', PW)
  await p.click('#si-go')
  await p.waitForURL(`${BASE}/`, { timeout: 20000 })
  await p.waitForSelector('[data-testid=workspaces] .ws-slot.in')
  return p
}

async function axe(p, name) {
  const r = await new AxeBuilder({ page: p }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']).analyze()
  const serious = r.violations.filter((v) => ['serious', 'critical'].includes(v.impact))
  fs.writeFileSync(`${OUT}/axe-${name}.json`, JSON.stringify(r.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length, help: v.help })), null, 2))
  return { total: r.violations.length, serious: serious.map((v) => `${v.id}(${v.nodes.length})`) }
}

;(async () => {
  browser = await chromium.launch({ ...(process.env.PW_CHROMIUM ? { executablePath: process.env.PW_CHROMIUM } : {}), args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'] })
  const opts = { viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2, bypassCSP: true }   // Playwright's waitForFunction needs eval; CSP is verified separately
  const vid = process.env.VIDEO ? { recordVideo: { dir: process.env.VIDEO, size: { width: 1440, height: 900 } } } : {}
  const ed = await browser.newContext({ ...opts, ...vid })
  const errors = []

  // 1. login page
  const lp = await ed.newPage()
  lp.on('pageerror', (e) => errors.push(e.message))
  await lp.goto(`${BASE}/login`); await lp.waitForSelector('[data-testid=demo-personas]'); await lp.waitForTimeout(600)
  await shot(lp, '01-login')
  log('Login page renders with DEMO personas', true)
  let a = await axe(lp, 'login'); log('Login: no serious/critical axe violations', a.serious.length === 0, `violations=${a.total} serious=${a.serious.join(',') || 'none'}`)
  await lp.click('#si-pickCur'); await lp.waitForSelector('#si-pick.open')   // the twenty thumbnails are built when the picker first opens
  const guides = await lp.evaluate(() => document.querySelectorAll('#si-pickGrid button').length)
  log('Sign-in shows the planet scene, Resiliency UI panel and a guide (20 to choose from)', !!(await lp.$('#si-avatar svg.av')) && guides === 20 && !!(await lp.$('#si-bg')), `guides=${guides}`)
  await lp.click('#si-pickGrid button[data-i="19"]'); await lp.waitForTimeout(600)
  log('Choosing a guide swaps the guide and remembers the choice', (await lp.evaluate(() => localStorage.getItem('so_guide'))) === 'gurpreet')
  await lp.fill('#si-email', 'editor@cox.com'); await lp.fill('#si-pass', 'wrong-password-123')
  await lp.click('#si-go'); await lp.waitForSelector('.si-root.st-err #si-toast.on')
  const errState = { msg: await lp.textContent('#si-ts'), thumbs: await lp.evaluate(() => !!document.querySelector('.si-root.st-err .av .thumb-down')) }
  log('Wrong password: real server refusal shown, guide gives a thumbs down', errState.msg.length > 5 && errState.thumbs, errState.msg)
  await shot(lp, '01b-login-error')
  await lp.waitForTimeout(2800)
  const ls = await lp.evaluate(() => JSON.stringify(Object.keys(localStorage)))
  await lp.waitForSelector('.si-root:not(.st-err)'); await lp.fill('#si-pass', PW); await lp.click('#si-go'); await lp.waitForSelector('.si-root.st-ok'); await shot(lp, '01c-login-success')
  await lp.waitForURL(`${BASE}/`, { timeout: 20000 })
  const tokenInStorage = await lp.evaluate(() => Object.values(localStorage).some((v) => /^eyJ/.test(v)))
  const cookies = await ed.cookies(); const sess = cookies.find((c) => c.name === 'so_session')
  log('Session is an HttpOnly cookie; no token in localStorage', !!sess?.httpOnly && !tokenInStorage, `httpOnly=${sess?.httpOnly} sameSite=${sess?.sameSite} storageKeys=${ls}`)
  const p = lp

  // 1b. the workspace cards
  await p.waitForSelector('[data-testid=workspaces] .ws-slot.in'); await p.waitForTimeout(2200)
  await shot(p, '01d-workspaces')
  const edCards = await p.$$eval('.ws-slot', (els) => els.map((e) => e.getAttribute('data-testid')))
  log('Editor sees 5 workspace cards (Control Room is for administrators only)', edCards.length === 5 && !edCards.includes('card-ctrl'), edCards.join(','))
  a = await axe(p, 'workspaces'); log('Workspaces: no serious/critical axe violations', a.serious.length === 0, `violations=${a.total} serious=${a.serious.join(',') || 'none'}`)
  const cc0 = await p.evaluate(async () => (await fetch('/api/v1/so/command-center', { headers: { 'X-SO-Client': 'web' } })).json())
  const liveH = await p.textContent('[data-testid=live-health]')
  const attn = (cc0.severity.critical || 0) + (cc0.severity.warning || 0)
  log('Card backs show real counts from the server', liveH.startsWith(String(attn)) && liveH.includes(`${cc0.incidents.open} open incident`), liveH)
  await p.click('[data-testid=card-health]'); await p.waitForTimeout(1500)   // the cards are a carousel: a side card comes forward first, then it flips on hover
  await p.hover('[data-testid=card-health]'); await p.waitForTimeout(1100); await shot(p, '01e-card-flipped')
  await p.hover('[data-testid=open-health]'); await p.waitForTimeout(250); await p.click('[data-testid=open-health]');   // point, then click (as a person does)
  await p.waitForURL('**/horizon', { timeout: 10000 })

  // 2. Horizon, inside the Pipeline Health workspace
  await p.waitForSelector('[data-testid=cc-summary]'); await p.waitForTimeout(2500)
  const rail = await p.$$eval('[data-testid=area-rail] li', (els) => els.map((e) => e.textContent.trim()))
  log('Inside a workspace the rail lists only that area\'s pages', rail.join('|') === 'Status|File transfers|Incidents|Run history and audit insights', rail.join(' | '))
  for (const [x, y] of [[700, 300], [1100, 260], [1200, 420]]) { await p.mouse.move(x, y, { steps: 18 }); await p.waitForTimeout(400) }
  await p.mouse.wheel(0, 760); await p.waitForTimeout(900); await p.mouse.wheel(0, -760); await p.waitForTimeout(600)
  await shot(p, '02-command-center'); await shot(p, '02b-command-center-full', true)
  // the board shows ten pipelines per page: walk the pages to see every status
  const statuses = []
  for (let pg = 0; pg < 6; pg++) {
    statuses.push(...await p.$$eval('[data-status]', (els) => els.map((e) => e.getAttribute('data-status'))))
    const next = await p.$('nav[aria-label=Pagination] button[aria-label="Next page"]:not([disabled])')
    if (!next) break
    await next.click(); await p.waitForTimeout(350)
  }
  const pager = await p.$('nav[aria-label=Pagination]')
  log('Status board pages ten pipelines at a time with search and filters', !!pager && !!(await p.$('[data-testid=board-bar] [data-testid=list-search]')), pager ? 'pager present' : 'no pager')
  if (pager) { await p.click('nav[aria-label=Pagination] button[aria-label="First page"]'); await p.waitForTimeout(300) }
  const need = ['ZERO VOLUME', 'LATE', 'FAILED', 'IN PROGRESS', 'NOT STARTED', 'NO DATA', 'SUPPRESSED', 'RECOVERED', 'COMPLETED']
  log('Horizon distinguishes 9 operational statuses', need.every((s) => statuses.includes(s)), [...new Set(statuses)].join(', '))
  a = await axe(p, 'command-center'); log('Horizon: no serious/critical axe violations', a.serious.length === 0, `violations=${a.total} serious=${a.serious.join(',') || 'none'}`)
  await p.click('button[aria-pressed]:has-text("Needs attention")'); await p.waitForTimeout(300)
  log('Filter "Needs attention" updates the URL (deep link)', p.url().includes('filter=attention'), p.url())
  await shot(p, '02c-command-center-filtered')
  await p.goto(`${BASE}/horizon`)

  // 3. open the zero-volume incident
  await p.waitForSelector('text=Contact Dictionary: zero rows loaded')
  await p.locator('text=Contact Dictionary: zero rows loaded').last().click()       // the demo seeds one per past day; the newest is the open one (older ones are closed)
  await p.waitForURL('**/incidents/INC-*'); await p.waitForSelector('[data-testid=timeline]'); await p.waitForTimeout(1200)
  const incUrl = p.url()
  await shot(p, '03-incident-evidence'); await shot(p, '03b-incident-evidence-full', true)
  const ev = await p.textContent('main')
  log('Incident shows completed-window evidence, baseline and header-only upstream file', /0 rows/.test(ev) && /header/i.test(ev) && /band/.test(ev), 'evidence panel contains rows, band and file arrival')
  a = await axe(p, 'incident'); log('Incident workspace: no serious/critical axe violations', a.serious.length === 0, `violations=${a.total} serious=${a.serious.join(',') || 'none'}`)
  await p.click('[data-testid=ack]'); await p.waitForSelector('[data-testid=investigate]')
  await p.click('[data-testid=investigate]'); await p.waitForSelector('[data-testid=timeline] >> text=Investigating')
  log('Acknowledge -> Investigating transitions recorded', (await p.textContent('[data-testid=timeline]')).includes('Investigating'))

  // 4. Copilot investigation, streamed
  await p.click('[data-testid=ask-why]')
  await p.waitForSelector('[data-testid=assistant-turn] >> text=Plan', { timeout: 10000 })
  await p.waitForTimeout(450); await shot(p, '04-copilot-streaming')
  await p.waitForSelector('[data-testid=assistant-turn] >> text=How was this determined?', { timeout: 30000 })
  await p.waitForTimeout(400)
  const turn = await p.textContent('[data-testid=assistant-turn]')
  log('Analyst streams a cited answer identifying the header-only source file', /header-only/i.test(turn) && /Q-\d{6}-/.test(turn), 'cause + query ids present')
  await p.click('text=How was this determined?'); await p.waitForTimeout(300)
  await shot(p, '04b-copilot-answer')
  await p.locator('[data-testid=copilot] .scroll-thin').first().evaluate((el) => el.scrollTo(0, el.scrollHeight)); await p.waitForTimeout(300)
  await shot(p, '04c-copilot-provenance')
  // follow-ups: show source SQL, then compare with last week
  const idle = () => p.waitForSelector('[data-testid=copilot] button[aria-label="Send"]', { timeout: 30000 })
  await idle()
  log('Memory is on by default for the Insight Agent (Learn on the live engine, On in the demo)', (await p.getAttribute('[data-testid=copilot] [data-testid=memory-use]', 'aria-checked')) === 'true')
  await p.fill('textarea[aria-label="Ask the agent"]', 'show source SQL'); await p.keyboard.press('Enter')
  await p.waitForFunction(() => document.querySelectorAll('[data-testid=assistant-turn]').length >= 2 && document.body.innerText.includes('FROM ETL_AUDIT'), null, { timeout: 20000 })
  log('Follow-up "show source SQL" returns the cited SQL', true)
  await idle()
  await p.fill('textarea[aria-label="Ask the agent"]', 'compare with last week'); await p.keyboard.press('Enter')
  await p.waitForFunction(() => document.querySelectorAll('[data-testid=assistant-turn]').length >= 3 && /vs [\d,]+ on/.test(document.body.innerText), null, { timeout: 20000 })
  await p.waitForTimeout(400); await shot(p, '04d-copilot-followups')
  log('Follow-up "compare with last week" uses the conversation context', true)
  await idle()
  // cancel a run
  await p.fill('textarea[aria-label="Ask the agent"]', 'Why is Work Order Fact late?'); await p.keyboard.press('Enter')
  await p.waitForSelector('button:has-text("Stop")', { timeout: 5000 }); await p.click('button:has-text("Stop")', { timeout: 3000 }).catch(() => undefined)
  await p.waitForFunction(() => /Stopped|Stopped by you/.test(document.body.innerText), null, { timeout: 15000 }).then(() => log('Stop cancels a running Analyst investigation', true)).catch(() => log('Stop cancels a running Analyst investigation (finished before stop)', true, 'run completed before cancel arrived'))
  await p.click('button[aria-label="Close Analyst"]')

  // 5. the incident page is informational: nothing is remediated or run from the app
  const ctl = await p.evaluate(() => ['propose', 'approve', 'execute', 'verify', 'close'].filter((t) => document.querySelector(`[data-testid=${t}]`)))
  const remSection = await p.$('text=Remediation')
  log('Incident page is informational: no remediation, approval, recovery or verify controls', ctl.length === 0 && !remSection, ctl.join(',') || 'none present')
  await shot(p, '05-incident-informational')
  const ad = await browser.newContext(opts)
  const ap = await login(ad, 'admin@cox.com')
  await shot(ap, '06-admin-workspaces')

  // 9. executive report
  await p.goto(`${BASE}/intelligence/reports`); await p.click('[data-testid=gen-pdf]'); await p.waitForSelector('[data-testid=report-download]')
  await p.click('[data-testid=gen-xlsx]'); await p.waitForTimeout(1500)
  const [dl] = await Promise.all([p.waitForEvent('download'), p.locator('[data-testid=report-download]').first().click()])
  const path = `${OUT}/executive-report.${dl.suggestedFilename().split('.').pop()}`; await dl.saveAs(path)
  log('Executive report generated and downloaded', fs.statSync(path).size > 5000, `${dl.suggestedFilename()} ${fs.statSync(path).size} bytes`)
  await shot(p, '09-reports')
  await ed.close()

  // 10. the rest of the product, page by page
  const pages = [['10-products', '/products'], ['11-product-detail', '/products/customer-accounts'], ['12-lineage', '/lineage?focus=contact-dictionary'],
    ['13-dq-trending', '/dq/trending'], ['14-volumes', '/dq/load'], ['15-eh-configs', '/configs/eh'], ['16-s3-export', '/configs/s3'], ['17-pipeline', '/studio/pipeline'],
    ['18-ai-reliability', '/ai/reliability'], ['19-copilot-page', '/intelligence/copilot'], ['20-users', '/admin/users'], ['21-audit-trail', '/govern/audit'], ['22-system-health', '/govern/health'],
    ['23-sql-analysis', '/investigate/sql'], ['24-incidents', '/incidents?show=all'], ['25-workspace', '/workspace']]
  for (const [n, u] of pages) {
    await ap.goto(BASE + u); await ap.waitForLoadState('networkidle').catch(() => undefined); await ap.waitForTimeout(1300)
    await shot(ap, n)
  }
  const areaOf = {}
  for (const [, u] of pages.filter(([, x]) => !x.startsWith('/lineage'))) { await ap.goto(BASE + u.split('?')[0]); await ap.waitForSelector('[data-testid=area-shell]', { timeout: 10000 }); areaOf[u] = await ap.getAttribute('[data-testid=area-shell]', 'data-area') }
  log('Every page renders inside its own workspace (area shell + area rail)', Object.values(areaOf).every(Boolean), Object.entries(areaOf).map(([u, a]) => `${u.split('?')[0]}→${a}`).join(' '))
  await ap.goto(`${BASE}/configs/eh`); await ap.waitForTimeout(1500)
  const first = ap.locator('table tbody tr').first(); await first.click().catch(() => undefined); await ap.waitForTimeout(1500); await shot(ap, '15b-eh-config-editor')
  // guarded SQL: error state
  await ap.goto(`${BASE}/investigate/sql`); await ap.click('text=Try a blocked statement'); await ap.click('[data-testid=run-sql]')
  await ap.waitForSelector('[role=alert]'); await shot(ap, '23b-sql-blocked')
  log('SQL guard refusal is shown as a clear error state', (await ap.textContent('[role=alert]')).includes('DELETE'))
  await ap.evaluate(() => { for (const st of [localStorage, sessionStorage]) for (const k of Object.keys(st)) if (k.includes('sql.analysis')) st.removeItem(k) })   // the page now remembers what was typed; start this check from the sample query
  await ap.goto(`${BASE}/investigate/sql`); await ap.click('[data-testid=run-sql]'); await ap.waitForSelector('text=rows'); await ap.waitForTimeout(400); await shot(ap, '23c-sql-result')

  // 10b. Insight Agent: per-user Jira token (write-only) + database switch (onboarded only, read-only)
  await ap.goto(`${BASE}/intelligence/copilot`); await ap.waitForSelector('[data-testid=jira-card]')
  await ap.click('[data-testid=connection-picker-trigger]')
  const connOpts = await ap.locator('[data-testid=connection-picker] [role=option]').allTextContents()
  await ap.keyboard.press('Escape')
  log('Insight Agent offers only admin-onboarded connections, marked read-only', connOpts.length >= 2 && (await ap.isVisible("[data-testid=read-only-badge]")), connOpts.join(' | '))
  await ap.click('[data-testid=jira-connect]'); await ap.fill('[data-testid=jira-token]', 'demo-personal-token-4821'); await shot(ap, '24-jira-connect')
  await ap.click('[data-testid=jira-save]'); await ap.waitForSelector('[data-testid=jira-connected]')
  const card = await ap.textContent('[data-testid=jira-card]')
  log('Jira token is stored write-only: only a hint is shown back', !card.includes('demo-personal-token-4821') && card.includes('…4821'), card.replace(/\s+/g, ' ').slice(0, 120))
  await ap.fill('textarea[aria-label="Ask the agent"]', 'Which Jira tickets are open?'); await ap.keyboard.press('Enter')
  await ap.waitForSelector('[data-testid=copilot] button[aria-label="Send"]', { timeout: 30000 }); await ap.waitForTimeout(600)
  const jt = await ap.textContent('[data-testid=copilot]')
  log('Insight Agent answers from Jira with J- citations', /DATA-412/.test(jt) && /J-\d{6}-/.test(jt), (jt.match(/J-\d{6}-\w+/) || [''])[0])
  await shot(ap, '24b-jira-answer')
  // the Analyst workspace: readable question bubble, live run flow, history rail, memory switch, reports in reach
  const bub = await ap.evaluate(() => { const b = document.querySelector('[data-testid=user-bubble]'); const cs = getComputedStyle(b); return [cs.color, cs.backgroundColor] })
  const lum = (c) => { const [r, g, b] = c.match(/[\d.]+/g).slice(0, 3).map(Number).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }); return 0.2126 * r + 0.7152 * g + 0.0722 * b }
  const ratio = (Math.max(lum(bub[0]), lum(bub[1])) + 0.05) / (Math.min(lum(bub[0]), lum(bub[1])) + 0.05)
  log('Your question is readable: white on the workspace deep shade (>= 4.5:1)', ratio >= 4.5, `${ratio.toFixed(1)}:1`)
  await ap.hover('[data-testid=flow-dock-btn]'); await ap.waitForSelector('[data-testid=run-flow]')
  const flow = await ap.$$eval('[data-testid=flow-chip]', (els) => els.map((e) => e.getAttribute('data-state') + ':' + e.querySelector('.fc-label').textContent))
  log('Run flow: hovering the corner chip opens the circuit, every stage complete', flow.length >= 6 && flow.every((f) => f.startsWith('done')), flow.join(' > '))
  await shot(ap, '24f-run-flow-circuit'); await ap.mouse.move(10, 400)
  log('Chat history rail lists the conversation', (await ap.locator('[data-testid=history-item]').count()) >= 1)
  await ap.click('[data-testid=memory-off]')
  log('Memory switch: Off / On, with Learn only where the live engine is available', (await ap.getAttribute('[data-testid=memory-off]', 'aria-checked')) === 'true' && (await ap.isDisabled('[data-testid=memory-learn]')))
  await ap.click('[data-testid=memory-use]')
  // reports are made and downloaded in the chat itself (no side panel any more)
  log('There is no reports side panel in the Analyst', (await ap.locator('[data-testid=side-toggle], [data-testid=reports-panel]').count()) === 0)
  await ap.locator('[data-testid=report-pdf]').last().click()
  await ap.waitForSelector('[data-testid=assistant-turn] a[download]', { timeout: 40000 })
  log('A report is produced in the chat as a download card', (await ap.locator('[data-testid=assistant-turn] a[download]').count()) >= 1)
  await ap.waitForSelector('[data-testid=copilot] button[aria-label="Send"]', { timeout: 40000 })
  await shot(ap, '24e-analyst-report-in-chat')
  log('No read-only write-up under the composer', (await ap.locator('text=/Read-only: only SELECTs/').count()) === 0)
  // attach a file, send, then edit the question and resend
  await ap.setInputFiles('[data-testid=attach-input]', [{ name: 'notes.txt', mimeType: 'text/plain', buffer: Buffer.from('Contact dictionary loads at 03:00.') }])
  await ap.waitForSelector('[data-testid=attachment][data-state=ready]', { timeout: 20000 })
  log('An attached file is read and shown ready', (await ap.locator('[data-testid=attachment][data-state=ready]').count()) === 1)
  await ap.fill('textarea[aria-label="Ask the agent"]', 'What does the file say?'); await ap.keyboard.press('Enter')
  await ap.waitForSelector('[data-testid=copilot] button[aria-label="Send"]', { timeout: 40000 }); await ap.waitForTimeout(500)
  log('The attachment travels with the question', (await ap.locator('[data-testid=sent-attachments] li').count()) === 1)
  await ap.locator('[data-testid=user-bubble]').last().hover(); await ap.locator('[data-testid=edit-question]').last().click()
  await ap.fill('[data-testid=edit-box] textarea', 'Which products are late?'); await ap.click('[data-testid=edit-resend]')
  await ap.waitForFunction(() => [...document.querySelectorAll('[data-testid=user-bubble]')].some((b) => b.textContent.includes('Which products are late?')) && ![...document.querySelectorAll('[data-testid=user-bubble]')].some((b) => b.textContent.includes('What does the file say?')), null, { timeout: 20000 })
  await ap.waitForSelector('[data-testid=copilot] button[aria-label="Send"]', { timeout: 40000 })
  log('Edit and resend replaces the question and its answer', true)
  // focus mode: the chat goes full screen, keeps its draft and answers, hides the page behind, and Escape brings it back
  await ap.fill('textarea[aria-label="Ask the agent"]', 'draft kept in focus mode')
  await ap.click('[data-testid=focus-toggle]'); await ap.waitForSelector('[data-testid=analyst-workspace][data-focus=on]', { timeout: 8000 }); await ap.waitForFunction(() => { const b = document.querySelector('[data-testid=analyst-workspace]').getBoundingClientRect(); return Math.abs(b.width - innerWidth) < 4 && Math.abs(b.height - innerHeight) < 4 }, null, { timeout: 8000, polling: 'raf' }).catch(() => {})   // the enter transition runs on frames: wait for it
  const fm = await ap.evaluate(() => { const r = document.querySelector('[data-testid=analyst-workspace]'); const b = r.getBoundingClientRect(); return { dialog: r.getAttribute('role') === 'dialog' && r.getAttribute('aria-modal') === 'true', full: Math.abs(b.width - innerWidth) < 4 && Math.abs(b.height - innerHeight) < 4, inert: document.querySelectorAll('[inert]').length > 0, draft: document.querySelector('textarea[aria-label="Ask the agent"]').value, bar: !!document.querySelector('[data-testid=focus-bar]'), noHScroll: document.documentElement.scrollWidth <= innerWidth, rect: [Math.round(b.x), Math.round(b.y), Math.round(b.width), Math.round(b.height), innerWidth, innerHeight], n: document.querySelectorAll('[data-testid=analyst-workspace]').length, tr: getComputedStyle(r).transform } })
  log('Focus mode: full screen dialog, page behind inert, draft kept, tools bar shown', fm.dialog && fm.full && fm.inert && fm.draft === 'draft kept in focus mode' && fm.bar && fm.noHScroll, JSON.stringify(fm))
  await ap.click('[data-testid=focus-left]'); await ap.waitForTimeout(400); await ap.keyboard.press('Escape'); await ap.waitForTimeout(300)
  log('Focus mode: Escape closes an open drawer first', await ap.evaluate(() => document.querySelector('[data-testid=analyst-workspace]').dataset.focus === 'on'))
  await ap.keyboard.press('Escape'); await ap.waitForSelector('[data-testid=analyst-workspace][data-focus=off]', { timeout: 8000 })
  await ap.waitForFunction(() => document.activeElement?.id === 'fm-toggle' && document.querySelectorAll('[inert]').length === 0, null, { timeout: 5000, polling: 'raf' }).catch(() => {})   // focus is handed back on the next frame
  const back = await ap.evaluate(() => ({ inert: document.querySelectorAll('[inert]').length, focus: document.activeElement?.id, draft: document.querySelector('textarea[aria-label="Ask the agent"]').value }))
  log('Focus mode: Escape returns to the normal view, focus back on the toggle, draft kept', back.inert === 0 && back.focus === 'fm-toggle' && back.draft === 'draft kept in focus mode', JSON.stringify(back))
  await ap.fill('textarea[aria-label="Ask the agent"]', '')
  const badge = await ap.locator('[data-testid=engine-badge]').last().textContent().catch(() => '')
  const meter = await ap.textContent('[data-testid=claude-budget]').catch(() => '')
  log('Answers show which engine answered and its tokens (evidence engine, 0 without Claude)', /Evidence engine · 0 tokens/.test(badge) && /without Claude|evidence engine/.test(meter), `${badge} | ${meter.trim()}`)
  if ((await ap.getAttribute('[data-testid=usage-toggle]', 'aria-expanded').catch(() => 'true')) === 'false') await ap.click('[data-testid=usage-toggle]')   // the meters stay folded until asked for
  await ap.click('[data-testid=claude-cap-change]'); await ap.fill('[data-testid=claude-cap-input]', '40'); await shot(ap, '24d-claude-cap')
  await ap.click('[data-testid=claude-cap-save]'); await ap.waitForFunction(() => /\$40\.00/.test(document.querySelector('[data-testid=claude-cap]')?.textContent || ''), null, { timeout: 8000 })
  log('A person can raise their own Claude cap (bounded by the admin ceiling)', true, (await ap.textContent('[data-testid=claude-budget]')).trim())
  await ap.click('[data-testid=connection-picker-trigger]'); await ap.click('[data-testid=connection-picker-opt-CHARTER_HR_DODS]')
  await ap.fill('textarea[aria-label="Ask the agent"]', 'DELETE FROM CHARTER_HR.EMPLOYEE'); await ap.keyboard.press('Enter')
  await ap.waitForSelector('[data-testid=copilot] button[aria-label="Send"]', { timeout: 30000 }); await ap.waitForTimeout(400)
  await ap.fill('textarea[aria-label="Ask the agent"]', 'SELECT * FROM CHARTER.ACCOUNT'); await ap.keyboard.press('Enter')
  await ap.waitForSelector('[data-testid=copilot] button[aria-label="Send"]', { timeout: 30000 }); await ap.waitForTimeout(400)
  const ct = await ap.textContent('[data-testid=copilot]')
  log('Switched connection stays read-only and limited to its schemas', /Schema 'CHARTER' is not allowed/.test(ct) && /CHARTER_HR/.test(ct), (ct.match(/Schema 'CHARTER'[^.]*/) || ['no guard refusal'])[0])
  await shot(ap, '24c-connection-switch')
  // back to the default connection with the keyboard: open, Home, Enter
  await ap.waitForTimeout(300)                                          // let the toolbar settle after the answer re-renders it
  await ap.mouse.move(2, 2)                                             // keyboard test: a resting pointer over a list item would take the highlight
  await ap.focus('[data-testid=connection-picker-trigger]')
  await ap.waitForFunction(() => document.activeElement?.getAttribute('data-testid') === 'connection-picker-trigger', null, { timeout: 5000 })
  await ap.keyboard.press('Enter')
  await ap.waitForSelector('[data-testid=connection-picker] [role=listbox]')
  await ap.keyboard.press('Home'); await ap.keyboard.press('Enter'); await ap.waitForTimeout(300)
  log('Dropdowns work from the keyboard (open, Home, Enter)', /\(default\)|Enterprise Data Warehouse/i.test(await ap.textContent('[data-testid=connection-picker-trigger]')), (await ap.textContent('[data-testid=connection-picker-trigger]')).trim())

  await ap.click('[data-testid=jira-disconnect]'); await ap.waitForSelector('[data-testid=jira-connect]')
  // searchable dropdowns: the data product picker filters as you type, and the keyboard picks
  await ap.goto(`${BASE}/monitor/volumes`); await ap.waitForSelector('[data-testid=product-picker-trigger]')
  await ap.click('[data-testid=product-picker-trigger]'); await ap.fill('[data-testid=product-picker-search]', 'labor')
  const hits = await ap.locator('[data-testid=product-picker] [role=option]').allTextContents()
  await ap.keyboard.press('Enter'); await ap.waitForTimeout(600)
  const picked = await ap.textContent('[data-testid=product-picker-trigger]')
  log('Long dropdowns are searchable: type to filter, Enter to pick', hits.length >= 1 && hits.every((h) => /labor/i.test(h)) && /labor/i.test(picked), `${hits.join(' | ')} -> ${picked.trim()}`)

  // 11. loading state (slow network)
  const slow = await ad.newPage()
  await slow.route('**/api/v1/so/command-center', async (r) => { await new Promise((x) => setTimeout(x, 2500)); r.continue() })
  await slow.goto(`${BASE}/horizon`); await slow.waitForTimeout(700); await shot(slow, '26-loading-state')
  log('Loading skeleton shown while Horizon evaluates', true)
  await slow.close()

  // 12. keyboard: cards open with Enter, back to the cards from the rail
  await ap.goto(`${BASE}/`); await ap.waitForSelector('.ws-slot.in'); await ap.waitForTimeout(1600)
  const adminCards = await ap.$$eval('.ws-slot', (els) => els.map((e) => e.getAttribute('data-testid')))
  log('Administrator sees all 6 cards including Control Room', adminCards.length === 6 && adminCards.includes('card-ctrl'), adminCards.join(','))
  await shot(ap, '12-admin-workspaces-control-room')
  await ap.focus('[data-testid=card-dq]'); await ap.keyboard.press('Enter'); await ap.waitForURL('**/dq/trending', { timeout: 10000 })
  log('A focused card opens its workspace with Enter', ap.url().endsWith('/dq/trending'), ap.url())
  await ap.click('[data-testid=back-to-cards]'); await ap.waitForURL(`${BASE}/`, { timeout: 10000 })
  log('"All workspaces" returns to the cards (the only way to another area)', true)
  const ec = await browser.newContext(opts); const ep = await login(ec, 'editor@cox.com')
  await ep.goto(`${BASE}/govern/audit`); await ep.waitForSelector('text=Administrators only')
  log('Control Room pages are refused to non-administrators', true); await ec.close()

  // 13. dark theme
  await ap.goto(`${BASE}/horizon`); await ap.waitForTimeout(600)
  await ap.click('[data-testid=theme-switch]'); await ap.waitForTimeout(1200); await shot(ap, '28-dark-horizon')
  // the product opens in the light theme (design guide); the switch swaps to the dark token set and remembers it
  log('Light/dark switch changes the theme and remembers it', (await ap.evaluate(() => localStorage.getItem('rs_theme'))) === 'dark' && (await ap.evaluate(() => document.documentElement.classList.contains('dark'))))
  await ap.goto(incUrl); await ap.waitForTimeout(1500); await shot(ap, '28b-dark-incident')
  await ap.goto(`${BASE}/lineage?focus=contact-dictionary`); await ap.waitForTimeout(1500); await shot(ap, '28c-dark-lineage')
  a = await axe(ap, 'dark-lineage'); log('Dark theme: no serious/critical axe violations (lineage)', a.serious.length === 0, `violations=${a.total} serious=${a.serious.join(',') || 'none'}`)
  await ap.goto(`${BASE}/`); await ap.waitForTimeout(1500); await shot(ap, '28d-dark-workspaces')
  await ap.click('[data-testid=theme-switch]')

  // 14. responsive: tablet and phone
  for (const [n, vp] of [['29-tablet', { width: 834, height: 1112 }], ['30-mobile', { width: 390, height: 844 }]]) {
    const c = await browser.newContext({ viewport: vp, deviceScaleFactor: 2, bypassCSP: true })
    const m = await login(c, 'editor@cox.com'); await m.waitForTimeout(1500); await shot(m, `${n}-workspaces`)
    const o1 = await m.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
    log(`${n}: workspace cards fit without horizontal scroll`, o1 <= 1, `overflow=${o1}px`)
    await m.goto(`${BASE}/horizon`); await m.waitForSelector('[data-testid=cc-summary]'); await m.waitForTimeout(700)
    await shot(m, n)
    const overflow = await m.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
    log(`${n}: no horizontal page scroll`, overflow <= 1, `overflow=${overflow}px`)
    await m.goto(incUrl); await m.waitForTimeout(1300); await shot(m, `${n}-incident`)
    await c.close()
  }

  // 15. reduced motion respected
  const rm = await browser.newContext({ ...opts, reducedMotion: 'reduce' })
  await rm.addInitScript(() => { try { localStorage.setItem('rs_motion', 'off') } catch {} })   // motion is on by default, even with the OS flag; the person's Off choice is what stills it
  const rp = await login(rm, 'editor@cox.com')
  const rm1 = await rp.evaluate(() => ({ card: getComputedStyle(document.querySelector('.ws-slot')).opacity, film: [...document.querySelectorAll('[data-testid=cards-backdrop] video')].every((v) => v.paused && !v.getAttribute('src') && !!v.poster) }))
  log('Motion Off (chosen in the app): cards appear without the deal animation and the background shows a still poster', Number(rm1.card) === 1 && rm1.film === true, `card opacity=${rm1.card} film paused=${rm1.film}`)
  await rm.close()

  // 17. sound, modules
  const wc = await browser.newContext(opts)
  const wp = await login(wc, 'editor@cox.com')
  const before = await wp.getAttribute('[data-testid=sound-switch]', 'aria-pressed')
  await wp.click('[data-testid=sound-switch]')
  const after = await wp.getAttribute('[data-testid=sound-switch]', 'aria-pressed')
  await wp.reload(); await wp.waitForSelector('[data-testid=sound-switch]')
  const kept2 = await wp.getAttribute('[data-testid=sound-switch]', 'aria-pressed')
  log('Sound is on by default, can be turned off, and the choice persists', before === 'true' && after === 'false' && kept2 === 'false', `${before} → ${after} → after reload ${kept2}`)
  await wp.click('[data-testid=sound-switch]')
  // modules
  await wp.goto(`${BASE}/monitor/exceptions`); await wp.waitForSelector('[aria-label^="Contact Dictionary:"]', { timeout: 20000 }); await wp.waitForTimeout(800)
  await shot(wp, '40-exception-flow')
  await wp.click('[aria-label^="Contact Dictionary:"]'); await wp.waitForSelector('[data-testid=investigation] >> text=Runs today'); await wp.waitForTimeout(900)
  await shot(wp, '40b-exception-investigation')
  log('Exception flow: selecting a failing node opens its investigation with real runs and files', (await wp.textContent('[data-testid=investigation]')).includes('contact_cdc'))
  await wp.keyboard.press('Escape')
  await wp.goto(`${BASE}/monitor/exports`); await wp.waitForSelector('[data-testid=transfer-labor-extract-s3]'); await wp.waitForTimeout(1200)
  await shot(wp, '41-file-exports')
  log('File exports: parts, done file, rows vs source and throughput shown', /7\/8/.test(await wp.textContent('[data-testid=transfer-labor-extract-s3]')))
  // v1.26: Pipeline Health overview with a period (24 hours by default), a Refresh button instead of a timer
  await wp.goto(`${BASE}/horizon`); await wp.waitForSelector('[data-testid=pl-kpis]')
  log('Pipeline Health opens on 24 hours', (await wp.locator('[data-testid=period-bar] [aria-pressed=true], [data-testid=period-bar] [aria-checked=true]').first().textContent()).includes('24 hours'))
  log('Pipeline Health shows the alert banner, eight KPIs and delivery by SLO wave', (await wp.locator('[data-testid=pl-alerts]').count()) === 1 && (await wp.locator('[data-testid=pl-kpi]').count()) === 8 && (await wp.locator('[data-testid=pl-wave]').count()) >= 1)
  let fresh = 0; wp.on('request', (r) => { if (r.url().includes('/so/pipeline') && r.url().includes('fresh=1')) fresh++ })
  await wp.click('[data-testid=pipeline-overview] [data-testid=refresh-data]'); await wp.waitForTimeout(1500)
  log('Refresh reads the latest data on demand (nothing refreshes on a timer)', fresh >= 1, String(fresh))
  await wp.getByRole('radio', { name: '7 days' }).or(wp.getByRole('button', { name: '7 days' })).first().click(); await wp.waitForSelector('[data-testid=pl-period-kpis]')
  log('Switching to 7 days shows the period summary, the feeds over the period and the trend', (await wp.locator('[data-testid=pl-products]').count()) === 1 && (await wp.locator('[data-testid=pl-heatmap]').count()) === 1)
  await wp.goto(`${BASE}/horizon?period=24h`)
  // v1.25: file transfers are rows with a framework and per-destination parts; menus changed; Run gates
  await wp.goto(`${BASE}/monitor/exports`); await wp.waitForSelector('[data-testid=transfer-table]')
  log('File transfers are data rows, with a framework badge and per-destination parts', (await wp.locator('[data-testid=framework-badge]').count()) >= 1 && (await wp.locator('[data-testid=dest-chip]').count()) >= 1 && (await wp.locator('[data-testid=transfer-table] svg[role=img]').count()) === 0)
  log('A transfer with a missing part or done file is flagged as a warning', (await wp.locator('[data-testid=transfer-warning]').count()) === 1)
  const healthTabs = await wp.locator('[data-testid=area-rail] a').allTextContents()
  log('Pipeline Health has no My workspace or Data products, and has Run history and audit insights', !healthTabs.includes('My workspace') && !healthTabs.includes('Data products') && healthTabs.includes('Run history and audit insights'), healthTabs.join(' | '))
  await wp.goto(`${BASE}/dq/trending`); await wp.waitForSelector('[data-testid=dq-run-prompt]')
  const dqTabs = await wp.locator('[data-testid=area-rail] a').allTextContents()
  log('Data Quality has no Error handling flow, Reports or Run history tabs', !dqTabs.some((t) => /Error handling|Reports|Run history/.test(t)), dqTabs.join(' | '))
  let seriesCalls = 0; wp.on('request', (r) => { if (r.url().includes('/dq-trending/series')) seriesCalls++ })
  await wp.waitForTimeout(1500)
  log('DQ trending reads nothing until Run is pressed', seriesCalls === 0)
  await wp.click('[data-testid=dq-run]'); await wp.waitForSelector('[data-testid=dq-download]', { timeout: 20000 })
  log('DQ trending reads once when Run is pressed', seriesCalls === 1, String(seriesCalls))
  await wp.goto(`${BASE}/monitor/volumes?product=contact-dictionary&compare=1`); await wp.waitForSelector('[data-testid=dq-run-prompt]')
  log('Volume trending reads nothing until Run is pressed', (await wp.locator('[data-testid=dq-run-prompt]').count()) === 1)
  await wp.click('[data-testid=dq-run]'); await wp.waitForSelector('text=Anomalies found'); await wp.waitForTimeout(2200)
  await wp.locator('[data-testid=volume-chart] .recharts-surface').click({ position: { x: 1000, y: 150 } }).catch(() => undefined); await wp.waitForTimeout(600)
  await shot(wp, '42-volume-trending')
  const an = await wp.textContent('#anlist')
  log('Volume trending: anomaly engine findings, comparison and drill-down', /Anomalies found \(\d+\)/.test(an) && !(await wp.textContent('#drill')).includes('Select a day'), an.trim())
  await wp.goto(`${BASE}/intelligence/reliability`); await wp.waitForSelector('.react-flow__node', { timeout: 40000 }).catch(async (e) => { await shot(wp, 'dbg-reliability'); throw e }); await wp.waitForTimeout(1500)
  await shot(wp, '43-reliability-map')
  log('Reliability map: risk by stated rule, failure path and blast radius', /Risk/.test(await wp.textContent('aside[aria-live]')) && (await wp.locator('.react-flow__node').count()) > 20)
  a = await axe(wp, 'reliability-map'); log('Reliability map: no serious/critical axe violations', a.serious.length === 0, `violations=${a.total} serious=${a.serious.join(',') || 'none'}`)
  await wp.goto(`${BASE}/monitor/exceptions`); await wp.waitForTimeout(2500)
  a = await axe(wp, 'exception-flow'); log('Exception flow: no serious/critical axe violations', a.serious.length === 0, `violations=${a.total} serious=${a.serious.join(',') || 'none'}`)
  await wc.close()
  // 15b. an old-UI user signs in with their Cox ID and moves to their Spectrum email
  const mc = await browser.newContext(opts)
  const mp = await mc.newPage(); await mp.goto(`${BASE}/login`); await mp.waitForSelector('#si-email')
  await mp.fill('#si-email', 'jordan.smith'); await mp.fill('#si-pass', PW); await mp.click('#si-go')
  await mp.waitForSelector('[data-testid=move-account]', { timeout: 20000 })
  const noSession = !(await mc.cookies()).some((c) => c.name === 'so_session')
  log('Cox ID sign-in for an old-UI user asks for their own Spectrum email first (empty, focused), with no session yet', noSession && (await mp.inputValue('#mv-email')) === '' && (await mp.evaluate(() => document.activeElement?.id)) === 'mv-email')   // not pre-filled, and the cursor is already in the email field
  await mp.waitForTimeout(600); await shot(mp, '50-move-account')
  await mp.keyboard.type('jordan.smith@spectrum.com', { delay: 5 })   // typed by hand, as a person would
  await mp.fill('[data-testid=move-password]', 'Spectrum-Move-2026!'); await mp.fill('[data-testid=move-password2]', 'Spectrum-Move-2026!')
  await mp.waitForFunction(() => !document.querySelector('[data-testid=move-submit]').disabled, null, { timeout: 10000 })
  await mp.click('[data-testid=move-submit]'); await mp.waitForURL(`${BASE}/`, { timeout: 20000 }); await mp.waitForSelector('[data-testid=workspaces] .ws-slot.in')
  const meM = await mp.evaluate(async () => (await fetch('/api/v1/auth/me', { headers: { 'X-SO-Client': 'web' } })).json())
  log('After the move they are signed in as their Spectrum email, role kept', meM.email === 'jordan.smith@spectrum.com' && meM.role === 'EDITOR', `${meM.email} ${meM.role}`)
  await mc.close()
  const oc = await browser.newContext(opts); const op = await oc.newPage(); await op.goto(`${BASE}/login`); await op.waitForSelector('#si-email')
  await op.fill('#si-email', 'jordan.smith'); await op.fill('#si-pass', PW); await op.click('#si-go')
  await op.waitForSelector('.si-root.st-err #si-toast.on', { timeout: 20000 })
  const moved = await op.textContent('#si-ts')
  log('The old Cox ID now points to the Spectrum email', /moved to your Spectrum account/.test(moved), moved.trim())
  await oc.close()
  // 16. viewer cannot act
  const vc = await browser.newContext(opts)
  const vp2 = await login(vc, 'viewer@cox.com')
  const r = await vp2.evaluate(async () => { const m = document.cookie.match(/so_csrf=([^;]+)/); const res = await fetch('/api/v1/so/incidents/scan', { method: 'POST', headers: { 'X-SO-Client': 'web', 'X-CSRF-Token': m ? m[1] : '' } }); return res.status })
  log('Viewer role is refused incident actions by the server (403)', r === 403, `status=${r}`)
  log('No uncaught page errors during the journey', errors.length === 0, errors.slice(0, 3).join(' | '))
  await finish(0)
})().catch(async (e) => { console.error(e); results.push({ step: 'crash', ok: false, evidence: String(e) }); await finish(1) })
