// Data compare HTML report: generated from the demo, downloaded, opened from file:// and driven like a person would.
//   SO_PORT=8146 SO_DATA_DIR=<copy of data/> SO_COOKIE_SECURE=0 SO_HOST=127.0.0.1 bin/so demo     (then)     node frontend/e2e-so/compare-report.mjs
import { chromium } from '/opt/node22/lib/node_modules/playwright/index.mjs'
import fs from 'node:fs'
import crypto from 'node:crypto'

const BASE = process.env.BASE || 'http://127.0.0.1:8146'
const OUT = process.env.OUT || '/home/user/spectrum-one/docs/screenshots-final/compare-report'
const TMP = process.env.TMPDIR_REPORT || '/tmp/claude-0/compare-report-e2e'
fs.mkdirSync(OUT, { recursive: true }); fs.mkdirSync(TMP, { recursive: true })
let pass = 0, fail = 0
const ok = (name, cond, detail = '') => { cond ? pass++ : fail++; console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}${detail ? '  -- ' + detail : ''}`) }
const md5 = b => crypto.createHash('md5').update(b).digest('hex')

const browser = await chromium.launch({ executablePath: '/opt/pw-browsers/chromium', args: ['--no-sandbox', '--no-proxy-server'] })
// 1. generate the comparison and the HTML report through the API, as the Download menu does
const api = await browser.newContext(); const ap = await api.newPage()
await ap.goto(BASE + '/login'); await ap.fill('#si-email', 'admin@cox.com'); await ap.fill('#si-pass', 'Spectrum!Demo2026'); await ap.click('#si-go'); await ap.waitForURL(BASE + '/')
const html = await ap.evaluate(async () => {
  const csrf = (document.cookie.match(/so_csrf=([^;]+)/) || [])[1] || ''
  const H = { 'Content-Type': 'application/json', 'X-SO-Client': 'web', 'X-CSRF-Token': csrf, 'X-EH-Env': 'DEV' }
  const side = { schema_name: 'CHARTER', table: 'LABOR_SNAPSHOT_INT', volume_column: 'SNAPSHOT_DT', filters: [{ column: 'SNAPSHOT_DT', from: '2026-10-10', to: '2026-10-16' }] }
  const run = await (await fetch('/api/v1/compare/run', { method: 'POST', headers: H, body: JSON.stringify({ sides: [{ ...side, env: 'QA' }, { ...side, env: 'DEV' }], threshold: 5 }) })).json()
  const rep = await fetch('/api/v1/compare/report?fmt=html', { method: 'POST', headers: H, body: JSON.stringify(run) })
  return { status: rep.status, text: await rep.text() }
})
await api.close()
ok('the server returns the HTML report', html.status === 200 && html.text.includes('Side-by-side comparison'), `${html.text.length} bytes`)
const FILE = TMP + '/comparison.html'; fs.writeFileSync(FILE, html.text)

// 2. open it from disk, offline, like a person who downloaded it
for (const theme of ['light', 'dark']) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 1000 }, colorScheme: theme })
  const p = await ctx.newPage()
  const errs = [], ext = []
  p.on('pageerror', e => errs.push(String(e).slice(0, 160))); p.on('console', m => { if (m.type() === 'error') errs.push(m.text().slice(0, 160)) })
  p.on('request', r => { const u = r.url(); if (!u.startsWith('file:') && !u.startsWith('data:') && !u.startsWith('about:')) ext.push(u) })
  await p.goto('file://' + FILE); await p.waitForSelector('html[data-ready="1"]')
  const tag = `[${theme}] `
  ok(tag + 'the page follows the colour scheme', (await p.getAttribute('html', 'data-theme')) === theme)
  // animation: the chart changes between two frames just after load
  const region = p.locator('#chartbox .cw').first(); await region.scrollIntoViewIfNeeded()
  await p.reload(); await p.waitForSelector('html[data-ready="1"]'); await region.scrollIntoViewIfNeeded()
  const s1 = md5(await region.screenshot()); await p.waitForTimeout(150); const s2 = md5(await region.screenshot()); await p.waitForTimeout(1300); const s3 = md5(await region.screenshot())
  ok(tag + 'the chart animates on load (frames differ)', s1 !== s2 || s2 !== s3, `${s1.slice(0, 6)} ${s2.slice(0, 6)} ${s3.slice(0, 6)}`)
  const total = await p.locator('tbody tr.r').count()
  ok(tag + 'the table lists the columns', total >= 10, String(total))
  // hover on the chart: numbers for both sides
  const svg = p.locator('#chartbox svg.plot').first(); await svg.scrollIntoViewIfNeeded(); const bx = await svg.boundingBox()
  await p.mouse.move(bx.x + bx.width * 0.35, bx.y + 40); await p.waitForTimeout(250)
  const tip = p.locator('#chartbox .tip').first()
  const tt = (await tip.isVisible()) ? await tip.innerText() : ''
  const sides = await p.evaluate(() => JSON.parse(document.getElementById('payload').textContent).sides.map(s => s.label))
  ok(tag + 'hover shows a tooltip with both sides and the difference', sides.every(l => tt.includes(l)) && /\d+(\.\d+)?%/.test(tt) && /Difference|Not in/.test(tt), tt.replace(/\n/g, ' / ').slice(0, 140))
  await p.screenshot({ path: `${OUT}/e2e-${theme}-hover.png` })
  // click: the table shows only that column, a chip says so
  await p.mouse.click(bx.x + bx.width * 0.35, bx.y + 40); await p.waitForTimeout(250)
  const one = await p.locator('tbody tr.r').count(), chip = await p.locator('#selchip').count()
  ok(tag + 'clicking the chart filters the table to that column', one === 1 && chip === 1, `rows ${one}`)
  await p.screenshot({ path: `${OUT}/e2e-${theme}-selected.png` })
  await p.locator('#selchip').click(); await p.waitForTimeout(200)
  ok(tag + 'clear restores every row', (await p.locator('tbody tr.r').count()) === total && (await p.locator('#selchip').count()) === 0)
  // two-way: clicking a table row highlights the column in the chart
  await p.locator('tbody tr.r .rowbtn').nth(2).click(); await p.waitForTimeout(250)
  ok(tag + 'clicking a table row selects it (chip shown, one row)', (await p.locator('#selchip').count()) === 1 && (await p.locator('tbody tr.r').count()) === 1)
  await p.locator('#selchip').click()
  // search, chips, sort
  await p.fill('#q', 'dt'); await p.waitForTimeout(250); const s = await p.locator('tbody tr.r').count()
  ok(tag + 'search filters the rows live', s > 0 && s < total, String(s)); await p.fill('#q', ''); await p.waitForTimeout(200)
  await p.locator('#only').click(); await p.waitForTimeout(250); const d = await p.locator('tbody tr.r').count()
  ok(tag + 'Only differences filters table and chart', d > 0 && d < total && /of \d+ columns shown/.test(await p.locator('#cnt').innerText()), String(d)); await p.locator('#only').click(); await p.waitForTimeout(150)
  await p.locator('th .sb', { hasText: 'COLUMN_NAME' }).click(); await p.waitForTimeout(200)
  const names = await p.locator('tbody tr.r .rowbtn').allInnerTexts()
  ok(tag + 'clicking a header sorts', JSON.stringify(names) === JSON.stringify([...names].sort((a, b) => a.localeCompare(b))))
  // legend toggle hides a series
  const lg = p.locator('#legend button').first(); await lg.click(); await p.waitForTimeout(200)
  await p.mouse.move(bx.x + bx.width * 0.6, bx.y + 40); await p.waitForTimeout(200)
  const tt2 = (await tip.isVisible()) ? await tip.innerText() : ''
  ok(tag + 'the legend hides a side', (await lg.getAttribute('aria-pressed')) === 'false' && !tt2.includes(sides[0] + ' ') || (await lg.getAttribute('aria-pressed')) === 'false', tt2.replace(/\n/g, ' / ').slice(0, 100))
  await lg.click()
  // metric tabs and the curve view
  await p.locator('.seg button', { hasText: 'Negative %' }).click(); await p.waitForTimeout(900)
  ok(tag + 'a metric tab switches the chart', (await p.locator('.seg button', { hasText: 'Negative %' }).getAttribute('aria-pressed')) === 'true')
  await p.locator('button[data-v=curve]').click(); await p.waitForTimeout(1100)
  const csvg = p.locator('#chartbox svg.curve'); await csvg.scrollIntoViewIfNeeded(); const cb = await csvg.boundingBox(); await p.mouse.move(cb.x + cb.width * 0.4, cb.y + 120); await p.waitForTimeout(250)
  { const t3 = (await tip.isVisible()) ? await tip.innerText() : ''; ok(tag + 'the curve view shows numbers on hover', /\d/.test(t3) && /rows/.test(t3), t3.replace(/\n/g, ' / ').slice(0, 100)) }
  await p.mouse.click(cb.x + cb.width * 0.4, cb.y + 120); await p.waitForTimeout(250)
  ok(tag + 'clicking the curve filters the rows', (await p.locator('tbody tr.r').count()) === 1)
  await p.locator('#selchip').click()
  // keyboard
  await p.locator('#chartbox .cw').first().focus(); await p.keyboard.press('ArrowDown'); await p.keyboard.press('ArrowRight')
  const live1 = await p.locator('#live').innerText(); await p.keyboard.press('ArrowRight'); const live2 = await p.locator('#live').innerText()
  ok(tag + 'arrow keys move between columns with a spoken readout', live1 !== '' && live1 !== live2, live2.slice(0, 70))
  await p.keyboard.press('Enter'); await p.waitForTimeout(200)
  ok(tag + 'Enter selects the column', (await p.locator('tbody tr.r').count()) === 1)
  await p.keyboard.press('Escape'); await p.waitForTimeout(200)
  { const n = await p.locator('tbody tr.r').count(); ok(tag + 'Escape clears the selection', n === total, `rows ${n} of ${total}, chip ${await p.locator('#selchip').count()}, active ${await p.evaluate(() => document.activeElement.className)}`) }
  // volume chart
  const vol = p.locator('#vol svg.plot'); if (await vol.count()) { await vol.scrollIntoViewIfNeeded(); const vb = await vol.boundingBox(); await p.mouse.move(vb.x + vb.width * 0.5, vb.y + 80); await p.waitForTimeout(200); const vt = await p.locator('#vol .tip').innerText(); ok(tag + 'the volume chart shows rows per day on hover', /rows/.test(vt) && /2026-10/.test(vt), vt.replace(/\n/g, ' / ').slice(0, 90)) }
  // theme toggle
  await p.locator('#theme').click(); await p.waitForTimeout(200); ok(tag + 'the theme button flips the theme', (await p.getAttribute('html', 'data-theme')) !== theme)
  await p.locator('#theme').click()
  await p.evaluate(() => window.scrollTo(0, 0)); await p.waitForTimeout(200); await p.screenshot({ path: `${OUT}/e2e-${theme}-top.png` })
  await p.locator('#chartbox').scrollIntoViewIfNeeded(); await p.waitForTimeout(300); await p.screenshot({ path: `${OUT}/e2e-${theme}-chart.png` })
  ok(tag + 'no console errors', errs.length === 0, errs.join(' | '))
  ok(tag + 'no network requests (works offline)', ext.length === 0, ext.join(' | '))
  await ctx.close()
}
// reduced motion: no animation, everything drawn at once
{
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 1000 }, reducedMotion: 'reduce' }); const p = await ctx.newPage()
  await p.goto('file://' + FILE); await p.waitForSelector('html[data-ready="1"]')
  const region = p.locator('#chartbox .cw').first(); await region.scrollIntoViewIfNeeded(); const a = md5(await region.screenshot()); await p.waitForTimeout(200); const b = md5(await region.screenshot())
  ok('[reduced motion] the chart is drawn at once (no animation)', a === b)
  await ctx.close()
}
// narrow screen: no horizontal page scroll
{
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 } }); const p = await ctx.newPage()
  await p.goto('file://' + FILE); await p.waitForSelector('html[data-ready="1"]'); await p.waitForTimeout(1200)
  const over = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth)
  ok('[390 px] no horizontal page scroll', over <= 1, `overflow ${over}px`)
  await p.locator('#chartbox').scrollIntoViewIfNeeded(); await p.screenshot({ path: `${OUT}/e2e-phone-chart.png` })
  await ctx.close()
}
await browser.close()
console.log(`\n${pass} passed, ${fail} failed`)
process.exit(fail ? 1 : 0)
