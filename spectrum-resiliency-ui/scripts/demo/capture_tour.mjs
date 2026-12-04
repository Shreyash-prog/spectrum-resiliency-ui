// Captures the screens for the demo tour from a running demo (COX_EH_DEMO=1).
//   node scripts/demo/capture_tour.mjs <base-url> <out-dir> [chromium-path]
import { mkdirSync } from 'node:fs'
import { createRequire } from 'node:module'

const require = createRequire(new URL('../../frontend/package.json', import.meta.url))
const { chromium } = require('playwright')
const [base = 'http://localhost:8090', out = 'demo-shots', exe] = process.argv.slice(2)
mkdirSync(out, { recursive: true })

const browser = await chromium.launch(exe ? { executablePath: exe } : {})
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 })
const wait = (ms) => page.waitForTimeout(ms)
const shot = (name) => page.screenshot({ path: `${out}/${name}.jpg`, type: 'jpeg', quality: 78 })
const step = async (name, fn) => { try { await fn(); await shot(name); console.log('ok', name) } catch (e) { console.log('skip', name, e.message.split('\n')[0]) } }

await step('01-login', async () => { await page.goto(`${base}/login`); await wait(1600) })
await page.fill('#email', 'admin@cox.com'); await page.fill('#password', 'Spectrum!Demo2026')
await page.click('button[type=submit]'); await page.waitForURL('**/dashboard')
await step('02-dashboard', async () => { await wait(1800) })
await step('03-list', async () => { await page.goto(`${base}/configs/eh`); await wait(1600) })
await step('04-new', async () => {
  await page.goto(`${base}/configs/eh/new`); await wait(1400)
  const t = page.getByTestId('field-target.table').locator('input'); await t.fill('ACCOUNT'); await t.press('Enter'); await wait(900)
})
await step('05-dq', async () => {
  await page.goto(`${base}/configs/eh/edit?w=wf_charter_cdm_labor_inc&m=cmd_labor_eh_inc&j=biday1rpt_labor_eh_inc`); await wait(1800)
  await page.getByTestId('toggle-preview').click().catch(() => {})
  await page.getByTestId('dq-builder').scrollIntoViewIfNeeded(); await page.mouse.wheel(0, -160); await wait(500)
})
await step('06-testrun', async () => {
  await page.getByTestId('toggle-preview').click().catch(() => {})
  await page.getByTestId('open-testrun').click(); await wait(400)
  await page.getByRole('radio', { name: 'Mock + live checks' }).click()
  await page.getByTestId('testrun-start').click(); await wait(4200)
})
await step('07-pipeline', async () => {
  await page.goto(`${base}/studio/pipeline`); await wait(1000)
  await page.getByTestId('pipeline-tables').fill('AGENT_CONTACT_TRANS_CHAT\nRESI_SUBSCR_ACTIVITY_SE'); await page.getByTestId('pipeline-build').click(); await wait(3500)
  await page.mouse.wheel(0, 380); await wait(600)
})
await step('08-compare', async () => {
  await page.goto(`${base}/configs/eh`); await wait(1400)
  const rows = page.locator('table[aria-label="Configs"] tbody tr')
  for (const i of [0, 1, 2]) await rows.nth(i).getByRole('checkbox').check()
  await page.getByTestId('selection-bar').getByRole('button', { name: 'Compare' }).click(); await wait(1800)
})
await step('09-multi', async () => {
  await page.goto(`${base}/studio/multi-create?fw=s3`); await wait(1200)
  await page.getByTestId('tables-input').fill('CHARTER.ACCOUNT\nCHARTER.PREMISES\nCHARTER.ORDERS_NEW')
  await page.getByTestId('draft-configs').click(); await wait(1200); await page.getByTestId('validate-all').click(); await wait(1500)
})
await step('10-sql', async () => {
  await page.goto(`${base}/studio/sql`); await wait(1200)
  await page.getByLabel('Find jobs').fill('line')
  const r = page.locator('table[aria-label="Jobs"] tbody tr input'); await r.first().check(); await r.nth(1).check()
  await page.getByTestId('picker-confirm').click(); await wait(1500)
})
await step('11-dq-trending', async () => { await page.goto(`${base}/dq/trending`); await wait(2400) })
await step('12-dq-found', async () => { await page.getByTestId('dq-trend-summary').scrollIntoViewIfNeeded(); await wait(500) })
await step('13-load', async () => {
  await page.goto(`${base}/dq/load`); await wait(1200)
  await page.getByPlaceholder('Pick a table').click(); await page.getByRole('listbox').getByRole('option').nth(2).click(); await wait(1600)
})
await step('14-ai', async () => {
  const { readFileSync } = await import('node:fs')
  await page.goto(`${base}/ai/reliability`); await wait(1200)
  const schema = page.getByPlaceholder('SCHEMA').first(); await schema.fill('CHARTER'); await schema.press('Enter')
  const table = page.getByPlaceholder('TABLE_NAME'); await table.fill('LABOR_SNAPSHOT_INT'); await table.press('Enter')
  await page.getByTestId('discover').click(); await page.getByText('Generate tests').waitFor()
  await page.getByLabel(/AI response/).fill(readFileSync(new URL('../../frontend/e2e/fixtures/glean_answer.md', import.meta.url), 'utf8'))
  await page.getByRole('button', { name: 'Read tests from response' }).click(); await wait(600)
  await page.getByRole('button', { name: 'Run tests and report' }).click()
  await page.getByTestId('reliability-report').first().waitFor({ timeout: 20000 }); await wait(1200)
  await page.getByTestId('reliability-report').first().scrollIntoViewIfNeeded(); await wait(500)
})
await step('15-audit', async () => { await page.goto(`${base}/admin/audit`); await wait(2200) })
await step('16-people', async () => { await page.goto(`${base}/admin/audit?tab=people`); await wait(1800) })
await step('17-trail', async () => { await page.goto(`${base}/admin/audit?tab=trail`); await wait(1800) })
await step('18-registry', async () => { await page.goto(`${base}/admin/registry`); await wait(1800) })
await step('19-help', async () => { await page.goto(`${base}/studio/pipeline`); await wait(900); await page.getByTestId('open-help').click(); await wait(700) })
await step('20-dark', async () => {
  await page.evaluate(() => { document.documentElement.classList.add('dark'); localStorage.setItem('rs_theme', 'dark') })
  await page.goto(`${base}/dq/trending`); await wait(2200)
})
await browser.close()
