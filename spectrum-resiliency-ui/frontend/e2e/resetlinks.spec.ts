import { expect, test } from '@playwright/test'
import { login, watchErrors } from './helpers'

test('admin creates reset links for several people and the CSV downloads', async ({ page }) => {
  const errors = watchErrors(page)
  await login(page)
  await page.goto('/admin/users')
  await page.getByRole('tab', { name: 'Reset links' }).click()
  const box = page.getByTestId('bulk-reset')
  await expect(box).toBeVisible()
  await box.getByLabel(/Reset link for /).nth(0).check()
  await box.getByLabel(/Reset link for /).nth(1).check()
  await page.getByRole('radiogroup', { name: 'Links last' }).getByText('7 days').click()
  await page.getByTestId('bulk-generate').click()
  const res = page.getByTestId('bulk-results')
  await expect(res).toContainText('2 links, valid for 7 days')
  await expect(res.locator('code')).toHaveCount(2)
  await expect(res.locator('code').first()).toContainText('/reset-password?token=')
  const [dl] = await Promise.all([page.waitForEvent('download'), page.getByTestId('bulk-csv').click()])
  expect(dl.suggestedFilename()).toMatch(/^reset_links_.*\.csv$/)
  expect(errors).toEqual([])
})
