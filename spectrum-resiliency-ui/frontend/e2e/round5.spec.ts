import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test } from '@playwright/test'
import { login, watchErrors } from './helpers'

const shot = async (page: import('@playwright/test').Page, name: string) => { if (process.env.SHOTS) await page.screenshot({ path: path.join(process.env.SHOTS, name + '.png'), fullPage: true }) }

test.describe('S2TM requirement review and Data compare', () => {
  test('S2TM: four steps - upload, findings queue, SQL with access and date filters, approve, run job, report', async ({ page }) => {
    test.setTimeout(120_000)
    const errors = watchErrors(page)
    await login(page)
    await page.goto('/ai/s2tm')
    await expect(page.getByTestId('s2tm-review')).toBeVisible()
    const stepper = page.getByTestId('s2tm-stepper')
    await expect(stepper).toContainText('Upload and connect')
    await expect(stepper).toContainText('Review findings')
    await expect(stepper).toContainText('Review SQL and approve')
    await expect(stepper).toContainText('Run and report')
    await expect(page.getByTestId('s2tm-next')).toBeDisabled()
    await page.getByTestId('s2tm-file').setInputFiles(path.join(path.dirname(fileURLToPath(import.meta.url)), 'fixtures', 's2tm_requirements.xlsx'))
    await page.getByTestId('s2tm-analyze').click()
    await expect(page.getByTestId('coverage-headline')).toContainText('tables reachable', { timeout: 30_000 })
    await expect(page.getByTestId('s2tm-inventory')).toBeVisible()
    await shot(page, 's2tm-step1')
    await page.getByTestId('s2tm-next').click()

    // step 2: the work queue
    await expect(page.getByTestId('resolved-counter')).toContainText(/\d+ of \d+ resolved/)
    await page.getByTestId('finding').first().getByRole('button').first().click()
    await expect(page.getByTestId('finding-panel')).toContainText('Why it matters')
    await page.getByRole('button', { name: 'Apply fix', exact: true }).first().click()
    await expect(page.getByTestId('resolved-counter')).toContainText(/^1 of/)
    await page.route('**/s2tm/glean-parse', async (r) => { await new Promise((ok) => setTimeout(ok, 800)); await r.continue() })
    await page.getByTestId('s2tm-ask-glean').click()
    await expect(page.getByTestId('s2tm-logic')).toBeVisible({ timeout: 30_000 })
    await page.locator('[data-testid^="accept-"]:not([disabled])').first().click()
    await expect(page.getByTestId('s2tm-logic')).toContainText('applied')
    await shot(page, 's2tm-step2')
    await page.getByTestId('s2tm-next').click()

    // step 3: SQL
    await page.getByTestId('s2tm-generate').click()
    await expect(page.getByTestId('s2tm-tests')).toContainText('MINUS', { timeout: 30_000 })
    await page.getByTestId('s2tm-validate').click()
    await expect(page.getByTestId('s2tm-approve')).toBeEnabled({ timeout: 30_000 })
    await page.getByLabel('Review note').fill('Checked keys')
    await page.getByTestId('s2tm-approve').click()
    await expect(page.getByTestId('s2tm-approved')).toContainText('approved')
    await shot(page, 's2tm-step3')
    await page.getByTestId('s2tm-next').click()

    // step 4: run as a job, report
    await page.getByTestId('s2tm-run').click()
    const results = page.getByTestId('s2tm-results')
    await expect(results).toContainText(/PASS|FAIL/, { timeout: 60_000 })
    await expect(results).toContainText('SELECT')
    await expect(page.getByTestId('s2tm-ask-analyst')).toBeVisible()
    await shot(page, 's2tm-step4')
    const [dl] = await Promise.all([page.waitForEvent('download'), page.getByTestId('s2tm-dl-html').click()])
    expect(dl.suggestedFilename()).toMatch(/^s2tm_.*\.html$/)
    expect(errors).toEqual([])
  })

  test('S2TM: editing approved SQL cancels the approval', async ({ page }) => {
    test.setTimeout(90_000)
    await login(page)
    await page.goto('/ai/s2tm')
    await page.getByTestId('s2tm-file').setInputFiles(path.join(path.dirname(fileURLToPath(import.meta.url)), 'fixtures', 's2tm_requirements.xlsx'))
    await page.getByTestId('s2tm-analyze').click()
    await expect(page.getByTestId('coverage-headline')).toContainText('tables reachable', { timeout: 30_000 })
    await page.getByTestId('s2tm-next').click()
    await page.getByTestId('s2tm-next').click()
    await page.getByTestId('s2tm-generate').click()
    await expect(page.getByTestId('s2tm-tests')).toBeVisible({ timeout: 30_000 })
    await page.getByTestId('s2tm-validate').click()
    await expect(page.getByTestId('s2tm-approve')).toBeEnabled({ timeout: 30_000 })
    await page.getByTestId('s2tm-approve').click()
    await expect(page.getByTestId('s2tm-approved')).toBeVisible()
    const sql = page.locator('textarea[aria-label^="SQL for"]').first()
    await sql.fill(`${await sql.inputValue()} `)
    await expect(page.getByTestId('s2tm-approved')).toHaveCount(0)
    await expect(page.getByTestId('s2tm-approve')).toBeDisabled()
  })

  test('Data compare: two environments, notes, only differences, downloads; single profile', async ({ page }) => {
    test.setTimeout(90_000)
    const errors = watchErrors(page)
    await login(page)
    await page.goto('/dq/compare')
    // every connection of each side's environment is offered (metadata ones included, marked)
    const envs = (await (await page.request.get('/api/v1/metadata/environments', { headers: { Authorization: `Bearer ${await page.evaluate(() => localStorage.getItem('cox_eh_token') || '')}` } })).json()).environments
    for (const idx of [0, 1]) {
      const env = await page.getByTestId(`side-${idx}-env`).inputValue()
      const names: string[] = (envs?.[env]?.connections || []).map((c: any) => c.name)
      const opts = await page.getByTestId(`side-${idx}-connection`).locator('option').allTextContents()
      for (const n of names) expect(opts.some((o) => o.startsWith(n))).toBe(true)
      expect(opts.length).toBe(names.length + 1)                                        // + Default
    }
    await page.getByTestId('side-0-schema').fill('CHARTER')
    await page.getByTestId('side-0-table').fill('LABOR_SNAPSHOT_INT')
    await page.getByTestId('preset-envs').click()
    await expect(page.getByTestId('side-1-table')).toHaveValue('LABOR_SNAPSHOT_INT')
    await page.getByTestId('compare-run').click()
    await expect(page.getByTestId('compare-results')).toBeVisible({ timeout: 30_000 })
    await expect(page.getByTestId('compare-summary')).toBeVisible()
    await expect(page.getByTestId('compare-notes')).not.toBeEmpty()
    await expect(page.getByTestId('compare-profile')).toBeVisible()
    await shot(page, 'compare')
    await page.getByTestId('only-diffs').click()
    for (const fmt of ['html', 'xlsx']) {
      const [dl] = await Promise.all([page.waitForEvent('download'), page.getByTestId(`cmp-dl-${fmt}`).click()])
      expect(dl.suggestedFilename()).toMatch(new RegExp(`\\.${fmt}$`))
    }
    await page.getByRole('radio', { name: 'Profile one' }).click()
    await page.getByTestId('compare-run').click()
    await expect(page.getByTestId('compare-results')).toBeVisible({ timeout: 30_000 })
    await shot(page, 'profile')
    expect(errors).toEqual([])
  })
})
