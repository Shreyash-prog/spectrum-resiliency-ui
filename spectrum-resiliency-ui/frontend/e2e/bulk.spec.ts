import { expect, test } from '@playwright/test'
import { editorText, login, tableRows, watchErrors } from './helpers'

test.describe('SQL studio', () => {
  test('selected jobs become an editable, chunked script that downloads', async ({ page }) => {
    const errors = watchErrors(page)
    await login(page)
    await page.goto('/configs/eh')
    await tableRows(page).nth(0).getByRole('checkbox').check()
    await tableRows(page).nth(1).getByRole('checkbox').check()
    await page.getByTestId('selection-bar').getByRole('button', { name: 'Get SQL' }).click()
    await expect(page).toHaveURL(/\/studio\/sql/)
    await expect(page.getByTestId('editor-sql-output')).toContainText('INSERT INTO CHARTER.INFA_PROCESS_METADATA_CFG')
    let sql = await editorText(page, 'editor-sql-output')
    expect(sql).toContain('|| TO_CLOB(')                               // > 4000 chars -> chunks
    expect(sql).toContain('SET DEFINE OFF;')
    for (const m of sql.matchAll(/TO_CLOB\('((?:[^']|'')*)'\)/g)) expect(m[1].length).toBeLessThanOrEqual(3999)
    await page.getByRole('radio', { name: 'Update' }).click()
    await expect(page.getByTestId('editor-sql-output')).toContainText('UPDATE CHARTER.INFA_PROCESS_METADATA_CFG')
    await page.getByRole('radio', { name: 'Delete' }).click()
    sql = await editorText(page, 'editor-sql-output')
    expect(sql).toContain('DELETE FROM')
    const [dl] = await Promise.all([page.waitForEvent('download'), page.getByTestId('download-sql').click()])
    expect(dl.suggestedFilename()).toMatch(/^resiliency_delete_2_DEV_.*\.sql$/)
    expect(errors).toEqual([])
  })

  test('picking jobs inside the studio works without the list page', async ({ page }) => {
    await login(page)
    await page.goto('/studio/sql')
    await page.getByLabel('Find jobs').fill('labor')
    await page.locator('table[aria-label="Jobs"] tbody tr').first().getByRole('checkbox').check()
    await page.getByTestId('picker-confirm').click()
    await expect(page.getByTestId('editor-sql-output')).toContainText('labor')
  })
})

test.describe('Multi-create', () => {
  test('drafts configs from table names, validates, and creates them in one go', async ({ page }) => {
    const errors = watchErrors(page)
    await login(page)
    await page.goto('/studio/multi-create?fw=eh')
    await page.getByTestId('tables-input').fill('WORK_ORDER_NEW\nPAYMENTS_NEW\nCHARGES_NEW')
    await page.getByRole('radio', { name: 'Add later' }).click()
    await page.getByTestId('draft-configs').click()
    await expect(page.getByText('3 draft configs')).toBeVisible()
    await page.getByTestId('validate-all').click()
    // dq_sql was left empty -> required error is reported per row
    await expect(page.locator('table[aria-label="Drafts"]')).toContainText('DQ SQL is required')
    // configs with errors can't be exported as INSERT SQL
    await expect(page.getByTestId('insert-gate')).toBeVisible()
    await expect(page.getByTestId('download-insert')).toBeDisabled()
    await page.getByRole('button', { name: 'Start over' }).click()
    // tables with metadata get suggested DQ checks, so the drafts are valid
    await page.getByTestId('tables-input').fill('AGENT_CONTACT_TRANS_CHAT\nRESI_SUBSCR_ACTIVITY_SE')
    await page.getByRole('radio', { name: 'Suggest from metadata' }).click()
    await page.getByTestId('draft-configs').click()
    await expect(page.getByText('2 draft configs')).toBeVisible()
    const [dl] = await Promise.all([page.waitForEvent('download'), page.getByTestId('download-insert').click()])
    expect(dl.suggestedFilename()).toMatch(/multi_create_insert_2_/)
  })

  test('S3 drafts start from the common pattern and validate clean', async ({ page }) => {
    await login(page)
    await page.goto('/studio/multi-create?fw=s3')
    await page.getByTestId('tables-input').fill('CHARTER.ACCOUNT\nCHARTER.PREMISES')
    await page.getByTestId('draft-configs').click()
    await expect(page.getByText('2 draft configs')).toBeVisible()
    await page.getByTestId('validate-all').click()
    // destinations come from the pattern, the recipient is learned from stored configs
    await expect(page.getByText('All 2 configs are valid')).toBeVisible()
  })

  test('clone all from the list creates _copy configs', async ({ page }) => {
    await login(page)
    await page.goto('/configs/s3')
    await tableRows(page).nth(0).getByRole('checkbox').check()
    await tableRows(page).nth(1).getByRole('checkbox').check()
    await page.getByTestId('selection-bar').getByRole('button', { name: 'Clone all' }).click()
    await expect(page.getByText('2 draft configs')).toBeVisible()
    await expect(page.locator('table[aria-label="Drafts"] input').first()).toHaveValue(/_copy$/)
    await page.getByTestId('validate-all').click()
    await expect(page.getByText('All 2 configs are valid')).toBeVisible()
    await page.getByTestId('create-all').click()
    await page.getByRole('dialog').getByRole('button', { name: 'Create 2 configs' }).click()
    await expect(page.getByText(/Created 2 configs/)).toBeVisible()
  })
})

test.describe('Bulk update and delete', () => {
  test('preview diffs, then apply to several configs', async ({ page }) => {
    const errors = watchErrors(page)
    await login(page)
    await page.goto('/configs/eh')
    for (const i of [0, 1, 2]) await tableRows(page).nth(i).getByRole('checkbox').check()
    await page.getByTestId('selection-bar').getByRole('button', { name: 'Bulk update' }).click()
    await expect(page.getByText('Changes for 3 configs')).toBeVisible()
    const path = page.getByTestId('op-0').getByPlaceholder('e.g. email.cc or @is_active')
    await path.fill('dq_alert.subject_prefix')
    await path.press('Enter')
    await page.getByTestId('op-0').locator('input').last().fill('Spectrum - EH Alert')
    await page.getByTestId('preview-changes').click()
    await expect(page.locator('table[aria-label="Results"]')).toContainText('Spectrum - EH Alert')
    await page.getByTestId('apply-changes').click()
    await page.getByRole('button', { name: 'Apply changes' }).click()
    await expect(page.getByText(/Updated 3 config/)).toBeVisible()
    expect(errors).toEqual([])
  })

  test('deactivate from the selection bar', async ({ page }) => {
    await login(page)
    await page.goto('/configs/eh')
    await tableRows(page).nth(0).getByRole('checkbox').check()
    await page.getByTestId('selection-bar').getByRole('button', { name: 'Deactivate' }).click()
    await expect(page.getByText(/Deactivated 1 config/)).toBeVisible()
  })

  test('delete needs typed confirmation and removes the rows', async ({ page }) => {
    await login(page)
    await page.goto('/configs/s3')                         // copies made by "clone all" above
    await page.getByLabel('Filter configs').fill('_copy')
    await expect(tableRows(page).first()).toBeVisible()
    const before = await tableRows(page).count()
    expect(before).toBeGreaterThan(0)
    await page.getByLabel('Select all on this page').check()
    await page.getByTestId('selection-bar').getByRole('button', { name: 'Delete' }).click()
    const confirm = page.getByRole('button', { name: 'Delete permanently' })
    await expect(confirm).toBeDisabled()
    await page.getByLabel(/Type DELETE to confirm/).fill('DELETE')
    await confirm.click()
    await expect(page.getByText(/Deleted \d+ config/)).toBeVisible()
    await expect(page.getByText('No configs match these filters')).toBeVisible()
  })
})
