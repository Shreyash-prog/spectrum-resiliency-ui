// Answer-level actions in demo mode: ask 3 questions and, under each answer, build every format (PDF report, Excel, Word, PowerPoint, HTML) from the
// answer itself. Also checks that a file asked for in words ("send me an Excel of ...") comes back as a download card without a second click, and that
// no console error is raised (the ux-event call used to answer 403 on every page).
// BASE=http://127.0.0.1:8145 node e2e-so/answer-actions.mjs
import { chromium } from '/opt/node22/lib/node_modules/playwright/index.mjs'
import fs from 'node:fs'
const BASE = process.env.BASE || 'http://127.0.0.1:8100'
const OUT = process.env.OUT || '/home/user/spectrum-one/docs/screenshots-final/answer-actions'
fs.mkdirSync(OUT, { recursive: true })
let pass = 0, fail = 0
const ok = (n, c, d = '') => { c ? pass++ : fail++; console.log(`${c ? 'PASS' : 'FAIL'}  ${n}${d ? '  -- ' + d : ''}`) }
const SIG = { pdf: (b) => b.slice(0, 4).toString() === '%PDF', xlsx: (b) => b[0] === 0x50 && b[1] === 0x4b, docx: (b) => b[0] === 0x50 && b[1] === 0x4b, pptx: (b) => b[0] === 0x50 && b[1] === 0x4b, html: (b) => /<html|<!doctype/i.test(b.slice(0, 400).toString()) }
const browser = await chromium.launch({ executablePath: '/opt/pw-browsers/chromium', args: ['--no-sandbox'] })
for (const theme of ['light', 'dark']) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, acceptDownloads: true })
  await ctx.addInitScript((t) => { try { localStorage.setItem('rs_theme', t); localStorage.setItem('rs_motion', 'off') } catch {} }, theme)
  const p = await ctx.newPage()
  const errs = [], bad = []
  p.on('console', (m) => { if (m.type() === 'error' && !/status of 401/.test(m.text())) errs.push(m.text().slice(0, 140)) })
  p.on('response', (r) => { if (r.status() >= 400 && r.url().includes('/api/v1/') && !r.url().includes('/auth/me')) bad.push(`${r.status()} ${r.url().replace(BASE, '').slice(0, 80)}`) })
  await p.goto(BASE + '/login'); await p.fill('#si-email', 'admin@cox.com'); await p.fill('#si-pass', 'Spectrum!Demo2026'); await p.click('#si-go'); await p.waitForURL(BASE + '/')
  await p.goto(BASE + '/intelligence/analyst'); await p.waitForSelector('textarea[aria-label="Ask the agent"]', { timeout: 20000 })
  const ask = async (q) => {
    await p.fill('textarea[aria-label="Ask the agent"]', q); await p.keyboard.press('Enter')
    await p.waitForSelector('[data-testid=copilot] button[aria-label="Send"]', { timeout: 60000 }); await p.waitForTimeout(600)
  }
  // 1. a plain question, then every format under the answer
  await ask('Give me today\'s health summary')
  const turn = () => p.locator('[data-testid=assistant-turn]').last()
  ok(`${theme}: the answer shows PDF report and Excel buttons`, (await turn().locator('[data-testid=report-pdf]').count()) === 1 && (await turn().locator('[data-testid=report-xlsx]').count()) === 1)
  await p.screenshot({ path: `${OUT}/answer-${theme}.png` })
  for (const [id, testid] of [['pdf', 'report-pdf'], ['xlsx', 'report-xlsx'], ['docx', 'report-docx'], ['pptx', 'report-pptx'], ['html', 'report-html']]) {
    if (id === 'docx' || id === 'pptx' || id === 'html') await turn().locator('[data-testid=report-more]').click()
    const dl = p.waitForEvent('download', { timeout: 60000 })
    await turn().locator(`[data-testid=${testid}]`).click()
    let buf = null, name = ''
    try { const d = await dl; name = d.suggestedFilename(); const path = await d.path(); buf = fs.readFileSync(path) } catch (e) { name = 'no download: ' + String(e).slice(0, 80) }
    ok(`${theme}: ${id} is built from the answer and is a real ${id} file`, !!buf && buf.length > 1500 && SIG[id](buf), `${name} ${buf ? buf.length + ' bytes' : ''}`)
    await p.waitForTimeout(400)
  }
  ok(`${theme}: a download card stays in the chat after exporting`, (await p.locator('[data-testid=export-card]').count()) >= 1)
  const hasRefusal = (await p.locator('text=/couldn.t find a table/i').count()) > 0
  ok(`${theme}: no "couldn't find a table" answer`, !hasRefusal)
  // 2. a file asked for in words: the card appears by itself
  const before = await p.locator('[data-testid=export-card], [data-testid=assistant-turn] a[download]').count()
  await ask('send me an Excel of the late products')
  await p.waitForTimeout(2500)
  const after = await p.locator('[data-testid=export-card], [data-testid=assistant-turn] a[download]').count()
  ok(`${theme}: "send me an Excel ..." returns a file card without a second click`, after > before, `${before} -> ${after}`)
  await ask('give me a document I can download')
  await p.waitForTimeout(2500)
  const after2 = await p.locator('[data-testid=export-card], [data-testid=assistant-turn] a[download]').count()
  ok(`${theme}: "give me a document I can download" returns a file card`, after2 > after, `${after} -> ${after2}`)
  await p.screenshot({ path: `${OUT}/cards-${theme}.png` })
  ok(`${theme}: no console errors (ux-event 403 is gone)`, errs.length === 0, [...new Set(errs)].slice(0, 3).join(' | ') + ` (${errs.length})`)
  ok(`${theme}: no failed API calls`, bad.length === 0, bad.slice(0, 4).join(' | '))
  await ctx.close()
}
await browser.close()
console.log(`answer-actions: ${pass} PASS, ${fail} FAIL`)
process.exit(fail ? 1 : 0)
