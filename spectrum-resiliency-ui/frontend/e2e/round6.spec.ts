import { expect, test } from '@playwright/test'
import { login, watchErrors } from './helpers'

const today = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` }

test.describe('Team feedback round', () => {
  test('multi-create: importing bare CONFIG_JSON objects works (no dq_sql crash), dates default to midnight', async ({ page }) => {
    const errors = watchErrors(page)
    await login(page)
    await page.goto('/studio/multi-create')
    await page.getByTestId('mc-source-import').click()
    const bare = [
      { source: { schema: 'CHARTER', table: 'ACCOUNT_INT' }, target: { schema: 'CHARTER', table: 'ACCOUNT' }, load: { type: 'A' }, email: { to: 'a@cox.com' } },
      { source: { schema: 'CHARTER', table: 'ORDER_INT' }, target: { schema: 'CHARTER', table: 'ORDER' }, load: { type: 'A' }, dq_sql: null },
      'not a config',
    ]
    await page.getByLabel('Upload JSON').setInputFiles({ name: 'configs.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(bare)) })
    await expect(page.getByText('Imported 2 configs')).toBeVisible()
    await expect(page.getByText('Skipped item 3')).toBeVisible()
    await expect(page.getByText('CHARTER.ACCOUNT_INT').first()).toBeVisible()
    await expect(page.getByText('Unexpected Application Error')).toHaveCount(0)
    expect(errors).toEqual([])
  })

  test('new EH config: run window starts at midnight; From offers the team default', async ({ page }) => {
    await login(page)
    await page.goto('/configs/eh/new')
    await expect(page.getByTestId('in-start-time')).toHaveValue(today())
    await expect(page.getByTestId('not-midnight')).toHaveCount(0)
    const from = page.locator('[id="f-email.from"] input[type="email"]').first()
    await expect(from).toBeAttached()
    await from.scrollIntoViewIfNeeded()
    await from.fill('')
    await page.getByTestId('use-default-email.from').click()
    await expect(from).toHaveValue('Resiliency_Team_DQ_Automation@cox.com')
  })

  test('SQL studio: a SELECT picks the configs, a changes file edits them, UPDATE script comes out', async ({ page }) => {
    const errors = watchErrors(page)
    await login(page)
    await page.goto('/studio/sql')
    await page.getByRole('tab', { name: 'Select with SQL + changes file' }).click()
    await page.getByTestId('bq-changes').fill('config_path,value\nemail.from,bulk_test@cox.com\nload.lag_days,4\n')
    await page.getByTestId('bq-preview').click()
    await expect(page.getByTestId('bq-results')).toBeVisible({ timeout: 20_000 })
    await expect(page.getByTestId('bq-results')).toContainText('email.from')
    await page.getByTestId('bq-load').click()
    const script = page.locator('[data-editor-label="sql-output"], textarea[data-editor-value]').last()
    await expect(page.getByText(/configs with the changes applied/)).toBeVisible()
    await expect(page.getByTestId('download-sql')).toBeVisible()
    const text = await page.locator('textarea[data-editor-value]').last().inputValue()
    expect(text).toContain('UPDATE')
    expect(text).toContain('bulk_test@cox.com')
    void script
    expect(errors).toEqual([])
  })

  test('DQ trending shows the query clock; the navigation has stars', async ({ page }) => {
    await login(page)
    await page.goto('/dq/trending')
    await expect(page.getByTestId('query-clock').first()).toBeVisible({ timeout: 20_000 })
    await expect(page.getByTestId('query-clock').first()).toContainText(/Query took|Running query/)
    await expect(page.locator('aside').getByTestId('nav-stars').first()).toBeAttached()
  })
})
