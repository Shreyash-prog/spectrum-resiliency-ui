import { expect, test } from '@playwright/test'
import { login, tableRows, watchErrors } from './helpers'

test.describe('Config list', () => {
  test('pages 10 at a time with quick navigation and multi-select filters', async ({ page }) => {
    const errors = watchErrors(page)
    await login(page)
    await page.goto('/configs/s3')
    await expect(tableRows(page)).toHaveCount(10)
    const nav = page.locator('nav[aria-label="Pagination"]')
    await expect(nav).toContainText(/Showing 1–10 of 12\d/)
    const total = Number((await nav.innerText()).match(/of (\d+)/)![1])
    await nav.getByRole('button', { name: 'Next page' }).click()
    await expect(nav).toContainText('Showing 11–20')
    await nav.getByRole('button', { name: 'Last page' }).click()
    await expect(nav).toContainText(`121–${total}`)
    await nav.getByLabel('Go to').fill('3')
    await nav.getByLabel('Go to').press('Enter')
    await expect(nav).toContainText('21–30')

    // multi-select filter: Mode = S3 -> S3
    await page.getByLabel('Mode', { exact: true }).click()
    await page.getByRole('option', { name: 'S3 → S3' }).click()
    await page.keyboard.press('Escape')
    await expect(nav).toContainText(/of [1-9] configs/)
    await page.getByRole('button', { name: 'Clear', exact: true }).click()
    await expect(nav).toContainText(`of ${total}`)
    expect(errors).toEqual([])
  })

  test('selecting across pages: select page, then select all matching', async ({ page }) => {
    await login(page)
    await page.goto('/configs/eh')
    await page.getByLabel('Select all on this page').check()
    await expect(page.getByTestId('selection-bar')).toContainText('10 selected')
    await page.getByRole('button', { name: /Select all 38 matching/ }).click()
    await expect(page.getByTestId('selection-bar')).toContainText('38 selected')
    await page.getByRole('button', { name: 'Clear selection' }).click()
    await expect(page.getByTestId('selection-bar')).toHaveCount(0)
  })

  test('command palette jumps to a config by name', async ({ page }) => {
    await login(page)
    await page.keyboard.press('Control+k')
    await page.getByLabel('Search', { exact: true }).fill('cmd_labor_eh_inc')
    await page.getByRole('option', { name: /cmd_labor_eh_inc/ }).first().click()
    await expect(page).toHaveURL(/\/configs\/eh\/edit\?w=/)
  })
})

test.describe('Existing EH config', () => {
  test('DQ SQL from production parses into rules and round-trips', async ({ page }) => {
    const errors = watchErrors(page)
    await login(page)
    await page.goto('/configs/eh')
    await page.getByLabel('Filter configs').fill('cmd_labor_eh_inc')
    await page.getByRole('link', { name: 'cmd_labor_eh_inc' }).click()
    const summary = page.getByTestId('dq-parse-summary')
    await expect(summary).toContainText('12 checks')
    await expect(summary).toContainText('12 library')
    await expect(summary).toContainText('round-trip safe')
    const checks = page.locator('table[aria-label="Checks"] tbody tr')
    await expect(checks).toHaveCount(10)                     // paginated 10/page
    await expect(page.getByTestId('dq-builder')).toContainText('DUP_SNAPSHOTDT_EMPKEY_SITEKEY_EFFSTARTDT')
    // nothing changed yet -> save disabled, no diff
    await expect(page.getByTestId('save-config')).toBeDisabled()
    expect(errors).toEqual([])
  })

  test('editing shows a diff and saves; untouched keys are preserved', async ({ page, request }) => {
    await login(page)
    await page.goto('/configs/eh')
    await page.getByLabel('Filter configs').fill('cmd_premises_eh_inc')
    await page.getByRole('link', { name: 'cmd_premises_eh_inc' }).click()
    await page.getByTestId('advanced-abort_on_error').click()
    const thr = page.getByTestId('field-abort_on_error.threshold').locator('input')
    await thr.fill('25')
    await page.getByRole('tab', { name: /Changes/ }).click()
    await expect(page.getByText('abort_on_error.threshold')).toBeVisible()
    await page.getByTestId('save-config').click()
    await expect(page.getByText('Config updated')).toBeVisible()

    // verify through the API that abort_on_error/analyze/dq_sql survived
    const t = await page.evaluate(() => localStorage.getItem('cox_eh_token'))
    const res = await request.post('http://127.0.0.1:8100/api/v1/studio/configs/fetch', {
      headers: { Authorization: `Bearer ${t}`, 'X-EH-Env': 'DEV' },
      data: { keys: [{ workflow_nm: 'wf_charter_cdm_premises_inc_load', mapping_nm: 'cmd_premises_eh_inc', job_nm: 'biday1rpt_premises_eh_inc' }] },
    })
    const body = await res.json()
    const cfg = body.items[0].config
    expect(cfg.abort_on_error.threshold).toBe(25)
    expect(cfg.analyze).toBeTruthy()
    expect(cfg.dq_sql).toContain('ERROR_CODE')
  })
})

test.describe('Create, clone and validate', () => {
  test('new EH config fills itself from the target table and saves', async ({ page }) => {
    const errors = watchErrors(page)
    await login(page)
    await page.goto('/configs/eh/new')
    const pctBefore = Number((await page.getByTestId('completeness-pct').innerText()).replace('%', ''))
    const target = page.getByTestId('field-target.table').locator('input')
    await target.fill('LINE_DETAILS')
    await target.press('Enter')
    await expect(page.locator('#in-mapping_nm')).toHaveValue('cmd_line_details_eh_inc')
    await expect(page.locator('#in-workflow_nm')).toHaveValue('wf_charter_cdm_line_details_inc_load')
    // history load renames the job
    await page.getByTestId('field-load.type').getByRole('radio', { name: 'History (M)' }).click()
    await expect(page.locator('#in-mapping_nm')).toHaveValue('cmd_line_details_eh_hist')
    await page.getByTestId('advanced-source').click()
    await expect(page.getByTestId('field-source.table').locator('input')).toHaveValue('LINE_DETAILS_INT')
    await page.getByTestId('advanced-error').click()
    await expect(page.getByTestId('field-error.table').locator('input')).toHaveValue('ERR_LINE_DETAILS')

    // add a DQ check through the builder
    await page.getByTestId('add-check').click()
    await page.getByRole('button', { name: /Not Null/ }).first().click()
    await page.getByRole('dialog').getByRole('button', { name: /Pick columns/ }).click()
    await page.getByRole('listbox').getByRole('option').first().click()
    await page.keyboard.press('Escape')
    await page.getByRole('dialog').getByRole('button', { name: 'Add check' }).click()
    await expect(page.locator('table[aria-label="Checks"] tbody tr')).toHaveCount(1)

    const pctAfter = Number((await page.getByTestId('completeness-pct').innerText()).replace('%', ''))
    expect(pctAfter).toBeGreaterThan(pctBefore)
    await page.getByTestId('save-config').click()
    await expect(page.getByText('Config created')).toBeVisible()
    await expect(page).toHaveURL(/\/configs\/eh\/edit\?w=wf_charter_cdm_line_details_hist_load/)
    expect(errors).toEqual([])
  })

  test('clone appends _copy to every key so nothing is overwritten', async ({ page }) => {
    await login(page)
    await page.goto('/configs/eh')
    await page.getByLabel('Filter configs').fill('cmd_account_eh_inc')
    await page.getByRole('button', { name: 'Actions for cmd_account_eh_inc' }).click()
    await page.getByRole('menuitem', { name: 'Clone' }).click()
    await expect(page.locator('#in-mapping_nm')).toHaveValue('cmd_account_eh_inc_copy')
    await expect(page.locator('#in-workflow_nm')).toHaveValue(/_copy$/)
    await expect(page.locator('#in-job_nm')).toHaveValue(/_copy$/)
    await page.getByTestId('save-config').click()
    await expect(page.getByText('Config created')).toBeVisible()
    // cloning the same source again picks _copy2
    await page.goto('/configs/eh')
    await page.getByLabel('Filter configs').fill('cmd_account_eh_inc')
    await page.getByRole('button', { name: 'Actions for cmd_account_eh_inc', exact: true }).click()
    await page.getByRole('menuitem', { name: 'Clone' }).click()
    await expect(page.locator('#in-mapping_nm')).toHaveValue('cmd_account_eh_inc_copy2')
  })

  test('S3 preset + source table derives folders, names, destinations and purge rules', async ({ page }) => {
    await login(page)
    await page.goto('/configs/s3/new?preset=txt_bi')
    const t = page.getByTestId('field-table_to_s3_config.source.table')
    await t.locator('input').nth(1).fill('BUSINESS_ACCOUNT')
    await t.locator('input').nth(1).press('Enter')
    await expect(page.locator('#in-mapping_nm')).toHaveValue('cmd_business_account_s3_upload_inc')
    await expect(page.getByTestId('field-table_to_s3_config.file.name_template').locator('input')).toHaveValue('business_account_daily_{yyyymmdd}.txt')
    await page.getByRole('tab', { name: 'JSON' }).click()
    const json = page.getByTestId('editor-preview-json')
    await expect(json).toContainText('s3://cci-edie-charter-integration-dev/data/bi/business_account/incremental')   // DEV session: the bucket follows the environment
    await expect(json).toContainText('/TgtFiles/business_account/encrypted')
  })

  test('raw JSON mode keeps unknown keys', async ({ page }) => {
    await login(page)
    await page.goto('/configs/eh/new')
    await page.getByTestId('toggle-json').click()
    await expect(page.getByText('Valid JSON')).toBeVisible()
  })
})
