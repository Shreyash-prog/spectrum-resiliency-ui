import { expect, type Page } from '@playwright/test'

export const PASSWORD = 'Spectrum!Demo2026'

/** Collect uncaught page errors so every test can assert a clean console. */
export function watchErrors(page: Page) {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => {
    if (m.type() === 'error' && !/Failed to load resource|status of 4\d\d/.test(m.text())) errors.push(m.text())
  })
  return errors
}

export async function login(page: Page, email = 'admin@cox.com', password = PASSWORD) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/dashboard/)
}

export const tableRows = (page: Page) => page.locator('table[aria-label="Configs"] tbody tr')

/** Full text of a CodeMirror editor (it only renders visible lines into the DOM). */
export async function editorText(page: Page, testId: string): Promise<string> {
  return page.getByTestId(testId).locator('textarea[data-editor-value]').inputValue()
}
