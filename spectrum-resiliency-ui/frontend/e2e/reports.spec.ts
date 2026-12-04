import { readFileSync } from 'node:fs'
import { expect, test, type Page } from '@playwright/test'
import { login, tableRows, watchErrors } from './helpers'

/** Open a DownloadMenu, pick an item, and return the downloaded file's name and text. */
async function grab(page: Page, menu: string, kind: 'report' | 'csv' | 'json' | 'xlsx', nth = 0) {
  await page.getByTestId(menu).click()
  const [dl] = await Promise.all([page.waitForEvent('download'), page.getByTestId(`${menu}-${kind}`).nth(nth).click()])
  return { name: dl.suggestedFilename(), text: readFileSync((await dl.path())!, 'utf8') }
}

function looksLikeReport(text: string, ...must: string[]) {
  expect(text).toMatch(/^<!doctype html>/)
  expect(text).toContain('Spectrum Resiliency Studio')
  expect(text).toContain('Print or save as PDF')
  expect(text).not.toContain('undefined')
  expect(text).not.toContain('[object Object]')
  for (const m of must) expect(text).toContain(m)
}

test.describe('Downloadable reports', () => {
  test('test run: HTML, CSV and a batch report for selected configs', async ({ page }) => {
    const errors = watchErrors(page)
    await login(page)
    await page.goto('/configs/eh/edit?w=wf_charter_cdm_labor_inc&m=cmd_labor_eh_inc&j=biday1rpt_labor_eh_inc')
    await page.getByTestId('open-testrun').click()
    await page.getByTestId('testrun-start').click()
    await expect(page.getByTestId('testrun-report')).toBeVisible()
    const html = await grab(page, 'testrun-download', 'report')
    expect(html.name).toMatch(/^test_run_cmd_labor_eh_inc_.*\.html$/)
    looksLikeReport(html.text, 'Test run: cmd_labor_eh_inc', 'What the job would do', 'Checks and reasons', 'Run 12 DQ check(s)')
    const csv = await grab(page, 'testrun-download', 'csv')
    expect(csv.text.split('\n')[0]).toContain('config,framework,verdict,score')
    await page.keyboard.press('Escape')

    await page.goto('/configs/eh')
    for (const i of [0, 1, 2]) await tableRows(page).nth(i).getByRole('checkbox').check()
    await page.getByTestId('selection-test').click()
    await page.getByTestId('batch-start').click()
    await expect(page.getByTestId('batch-summary')).toBeVisible()
    await expect(page.locator('table[aria-label="Test results"] tbody tr')).toHaveCount(3)
    const batch = await grab(page, 'batch-download', 'report')
    looksLikeReport(batch.text, 'Batch test run report', 'Summary')
    expect(errors).toEqual([])
  })

  test('DQ trending, load trending and framework runs', async ({ page }) => {
    await login(page)
    await page.goto('/dq/trending')
    await expect(page.getByTestId('dq-trend-chart')).toBeVisible()
    const dq = await grab(page, 'dq-download', 'report')
    looksLikeReport(dq.text, 'DQ trend:', 'What the method found', 'Flagged days', 'Rise: more rejected rows than expected', '<svg class="chart"')
    const dqCsv = await grab(page, 'dq-download', 'csv')
    expect(dqCsv.text).toContain('day,errors,total,err_pct')

    await page.goto('/dq/load')
    await page.getByPlaceholder('Pick a table').click()
    await page.getByRole('listbox').getByRole('option').nth(2).click()
    await expect(page.getByTestId('load-trend-legend')).toBeVisible()
    const load = await grab(page, 'load-download', 'report')
    looksLikeReport(load.text, 'Load trend:', 'Rows loaded', 'Drop - fewer rows than expected')

    await page.goto('/dq/insights')
    await expect(page.getByText('Scorecard')).toBeVisible()
    const runs = await grab(page, 'runs-download', 'report')
    looksLikeReport(runs.text, 'DQ runs report', 'Scorecard', 'Jobs')
  })

  test('usage, a person’s requests, and the filtered audit trail', async ({ page }) => {
    await login(page)
    await page.goto('/admin/audit')
    const usage = await grab(page, 'usage-download', 'report')
    looksLikeReport(usage.text, 'Studio usage: last 30 days', 'What the numbers say', 'When people work', 'People (')
    const people = await grab(page, 'usage-download', 'csv', 0)
    expect(people.text).toContain('email,name,role,presence')

    await page.goto('/admin/audit?tab=people')
    await page.getByText('Eden Editor').first().click()
    const person = await grab(page, 'person-download', 'report')
    looksLikeReport(person.text, 'Activity: Eden Editor', 'Sessions (', 'Recent requests (')
    const reqs = await grab(page, 'person-download', 'csv')
    expect(reqs.text).toContain('timestamp,method,route')
    await page.keyboard.press('Escape')

    await page.goto('/admin/audit?tab=trail')
    await expect(page.getByText(/entries by/)).toBeVisible()
    const trail = await grab(page, 'trail-download', 'report')
    looksLikeReport(trail.text, 'Audit trail report', 'At a glance', 'Entries')
  })
})
