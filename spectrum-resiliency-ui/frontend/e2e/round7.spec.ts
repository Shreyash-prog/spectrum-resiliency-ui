import { expect, test } from '@playwright/test'
import { login, watchErrors } from './helpers'

test.describe('Running state, thresholds, selects and the dark band', () => {
  test('DQ trending: a re-run shows it is running over the old chart; thresholds take any value', async ({ page }) => {
    const errors = watchErrors(page)
    await login(page)
    await page.goto('/dq/trending')
    await expect(page.getByTestId('dq-trend-chart')).toBeVisible()
    await expect(page.getByTestId('stage')).toBeVisible()

    // slow the next series call down so the running state can be seen
    const seen: string[] = []
    await page.route('**/dq-trending/series**', async (route) => {
      seen.push(route.request().url())
      await new Promise((r) => setTimeout(r, 1500))
      await route.continue()
    })
    await page.getByTestId('dq-k-input').fill('4.2')
    await page.getByTestId('dq-k-input').press('Enter')
    await expect(page.getByTestId('busy-overlay')).toBeVisible()
    await expect(page.getByTestId('busy-overlay').getByTestId('query-clock')).toContainText('Running query')
    await expect(page.getByTestId('dq-trend-chart')).toBeVisible()              // the old chart stays, dimmed
    await expect(page.getByTestId('busy-overlay')).toHaveCount(0, { timeout: 10_000 })
    expect(seen.some((u) => /[?&]k=4\.2/.test(u))).toBe(true)

    // out of range: refused before any query
    const before = seen.length
    await page.getByTestId('dq-k-input').fill('42')
    await expect(page.getByTestId('dq-k')).toContainText('Use a number from 0.5 to 10')
    await page.waitForTimeout(900)
    expect(seen.length).toBe(before)

    // the critical reject % is settable from the page
    await page.getByTestId('dq-alert-input').fill('0.5')
    await page.getByTestId('dq-alert-input').press('Enter')
    await expect.poll(() => seen.some((u) => /alert_pct=0\.5/.test(u))).toBe(true)
    await expect(page.getByText(/0\.5% reject threshold/)).toBeVisible({ timeout: 10_000 })
    expect(errors).toEqual([])
  })

  test('selects open an animated list and pick a value; Load trending band width is settable', async ({ page }) => {
    const errors = watchErrors(page)
    await login(page)
    await page.goto('/dq/trending')
    await expect(page.getByTestId('dq-trend-chart')).toBeVisible()
    await page.getByLabel('Detection method').locator('xpath=following-sibling::button').click()
    const list = page.getByRole('listbox')
    await expect(list).toBeVisible()
    await list.getByRole('option', { name: /Percent change/ }).click()
    await expect(page.getByTestId('dq-method-select')).toHaveValue('pct_change')
    await expect(page.getByTestId('dq-pct')).toBeVisible()
    // keyboard: the real select still works
    await page.getByTestId('dq-method-select').focus()
    await page.keyboard.press('Enter')
    await expect(page.getByRole('listbox')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.getByRole('listbox')).toHaveCount(0)

    await page.goto('/dq/load')
    await page.getByPlaceholder('Pick a table').click()
    await page.getByRole('listbox').getByRole('option', { name: /LABOR_SNAPSHOT_INT/ }).first().click()
    await expect(page.getByTestId('lt-band')).toBeVisible()
    const urls: string[] = []
    page.on('request', (r) => { if (r.url().includes('/load-trending/series')) urls.push(r.url()) })
    await page.getByTestId('lt-band').getByRole('radio', { name: '±3σ' }).click()
    await expect.poll(() => urls.some((u) => /band_k=3/.test(u))).toBe(true)
    expect(errors).toEqual([])
  })

  test('per column: shows progress while profiling; the move threshold is settable', async ({ page }) => {
    await login(page)
    await page.goto('/dq/load')
    await page.getByPlaceholder('Pick a table').click()
    await page.getByRole('listbox').getByRole('option', { name: /LABOR_SNAPSHOT_INT/ }).first().click()
    await page.getByRole('radio', { name: 'Per column' }).click()
    await expect(page.getByTestId('per-column')).toBeVisible()
    await page.route('**/load-trending/column-series**', async (route) => { await new Promise((r) => setTimeout(r, 1200)); await route.continue() })
    await page.getByRole('radio', { name: 'Distinct' }).click()
    await expect(page.getByText(/Profiling \d+ columns?/).first()).toBeVisible()
    await expect(page.getByTestId('pc-move')).toContainText('drops more than')
    await page.getByTestId('pc-move').getByRole('radio', { name: '10%' }).click()
    await expect(page.getByTestId('pc-move').getByRole('radio', { name: '10%' })).toHaveAttribute('aria-checked', 'true')
  })
})
