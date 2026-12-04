import { expect, test } from '@playwright/test'
import { login, watchErrors } from './helpers'

test.describe('Load trending per column', () => {
  test('every column over a custom range, then on specific dates', async ({ page }) => {
    const errors = watchErrors(page)
    await login(page)
    await page.goto('/dq/load')
    await page.getByPlaceholder('Pick a table').click()
    await page.getByRole('listbox').getByRole('option', { name: /LABOR_SNAPSHOT_INT/ }).first().click()
    await expect(page.getByText('Rows loaded', { exact: true })).toBeVisible()

    // custom range
    await page.getByRole('radiogroup', { name: 'Date range' }).getByText('Custom range').click()
    await page.getByTestId('lt-from').fill('2026-10-01')
    await page.getByTestId('lt-to').fill('2026-10-10')
    await page.getByRole('radiogroup', { name: 'View' }).getByText('Per column').click()
    await expect(page.getByTestId('per-column')).toBeVisible()
    await page.getByTestId('column-picker').click()
    await page.getByTestId('columns-select-all').click()
    await page.keyboard.press('Escape')
    const grid = page.locator('table[aria-label="Per-column values"]')
    await expect(grid).toBeVisible()
    // one header per day plus Column / Latest / Change
    await expect(grid.locator('thead th')).toHaveCount(13)
    expect(await grid.locator('tbody tr').count()).toBeGreaterThanOrEqual(10)
    await expect(grid).toContainText('Rows loaded')

    // curves: a line per column; focusing one shows its figures
    const curves = page.getByTestId('per-column-curves')
    await expect(curves).toBeVisible()
    expect(await curves.locator('.recharts-line').count()).toBeGreaterThan(2)
    await page.getByTestId('curves-legend').locator('button[aria-pressed]').first().click()
    await expect(page.getByTestId('curves-focus')).toContainText('Rows loaded')
    await expect(page.getByTestId('curves-focus')).toContainText('Null %')
    await page.getByRole('radiogroup', { name: 'Measure' }).getByText('Neg %').click()
    await expect(grid.locator('tbody')).toContainText('%')
    await page.getByTestId('curves-legend').locator('button[aria-pressed]').first().click()
    await expect(page.getByTestId('curves-focus')).toContainText('Neg %')
    await page.screenshot({ path: 'test-results/per-column-curves.png', fullPage: true })
    // Excel from the per-column view
    await page.getByTestId('per-column-download').click()
    const [xl] = await Promise.all([page.waitForEvent('download'), page.getByTestId('per-column-download-xlsx').click()])
    expect(xl.suggestedFilename()).toMatch(/\.xlsx$/)

    // switch measure to distinct values
    await page.getByRole('radiogroup', { name: 'Measure' }).getByText(/Distinct/).click()
    await expect(grid.locator('tbody td').nth(1)).not.toHaveText('')

    // specific dates
    await page.getByRole('radiogroup', { name: 'Date range' }).getByText('Specific dates').click()
    for (const d of ['2026-10-02', '2026-10-09', '2026-10-16']) {
      await page.getByTestId('lt-pick').fill(d)
      await page.getByTestId('lt-add-date').click()
    }
    await expect(grid.locator('thead th')).toHaveCount(6)
    await expect(grid.locator('thead')).toContainText('10-16')
    await page.getByTestId('per-column').screenshot({ path: 'test-results/per-column.png' })
    expect(errors).toEqual([])
  })

  test('the baseline says which days it learned from, and the window can change', async ({ page }) => {
    await login(page)
    await page.goto('/dq/load')
    await page.getByPlaceholder('Pick a table').click()
    await page.getByRole('listbox').getByRole('option', { name: /LABOR_SNAPSHOT_INT/ }).first().click()
    const ex = page.getByTestId('baseline-explainer')
    await expect(ex).toContainText('Learned from')
    await expect(ex).toContainText('Normal range')
    await page.getByRole('radiogroup', { name: 'Baseline learns from' }).getByText('Last 7').click()
    await expect(ex).toContainText('Learned from 7 days')
    await expect(ex).toContainText('the last 7 complete days')
  })
})
