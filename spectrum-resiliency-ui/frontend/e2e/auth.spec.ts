import { expect, test } from '@playwright/test'
import { login, PASSWORD, watchErrors } from './helpers'

test.describe('Sign-in, session and access', () => {
  test('wrong password is rejected with a clear message', async ({ page }) => {
    await page.goto('/login')
    await page.getByLabel('Email').fill('admin@cox.com')
    await page.getByLabel('Password', { exact: true }).fill('not-the-password')
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page.getByRole('alert')).toContainText('Invalid email or password')
    await expect(page).toHaveURL(/\/login/)
  })

  test('pending and disabled accounts are told why', async ({ page }) => {
    await page.goto('/login')
    await page.getByLabel('Email').fill('pending.user@cox.com')
    await page.getByLabel('Password', { exact: true }).fill(PASSWORD)
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page.getByRole('alert')).toContainText('awaiting admin approval')
    await page.getByLabel('Email').fill('disabled.user@cox.com')
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page.getByRole('alert')).toContainText('disabled')
  })

  test('admin signs in, sees the 6-hour session clock, and signs out', async ({ page }) => {
    const errors = watchErrors(page)
    await login(page)
    await expect(page.getByRole('heading', { level: 1 })).toContainText('Avery')
    await expect(page.getByTestId('session-chip')).toContainText(/5h 5\dm left|6h 0m left/)
    await page.getByTestId('user-menu').click()
    await page.getByRole('menuitem', { name: 'Sign out' }).click()
    await expect(page).toHaveURL(/\/login/)
    await page.goto('/configs/eh')
    await expect(page).toHaveURL(/\/login\?next=/)
    expect(errors).toEqual([])
  })

  test('an expired session sends the user back to sign in', async ({ page }) => {
    await login(page)
    // forge an expired token: the API rejects it and the UI signs out with a reason
    await page.evaluate(() => {
      const b64 = (o: object) => btoa(JSON.stringify(o)).replace(/=+$/, '')
      localStorage.setItem('cox_eh_token', `${b64({ alg: 'HS256', typ: 'JWT' })}.${b64({ sub: 'admin@cox.com', exp: 1000 })}.sig`)
    })
    await page.goto('/dashboard')
    await expect(page).toHaveURL(/\/login\?reason=expired/)
    await expect(page.getByText('Sessions last 6 hours')).toBeVisible()
  })

  test('self-service reset by email alone is blocked (account takeover fix)', async ({ request }) => {
    const r = await request.post('http://127.0.0.1:8100/api/v1/auth/self-reset-password', {
      data: { email: 'admin@cox.com', new_password: 'Hijacked!Password123', confirm_password: 'Hijacked!Password123' },
    })
    expect(r.status()).toBe(403)
  })

  test('email-only (legacy) login is off by default', async ({ request }) => {
    const r = await request.post('http://127.0.0.1:8100/api/v1/auth/login', { data: { email: 'legacy.person@cox.com' } })
    expect(r.status()).toBe(410)
  })

  test('viewer can read but sees no create, edit or delete actions', async ({ page }) => {
    await login(page, 'viewer@cox.com')
    await page.goto('/configs/eh')
    await expect(page.locator('table[aria-label="Configs"] tbody tr').first()).toBeVisible()
    await expect(page.getByTestId('new-config')).toHaveCount(0)
    await page.locator('table[aria-label="Configs"] tbody tr').first().click()
    await expect(page.getByText('You have read-only access in DEV')).toBeVisible()
    await expect(page.getByTestId('save-config')).toHaveCount(0)
    await page.goto('/admin/users')
    await expect(page.getByText('Administrators only')).toBeVisible()
  })

  test('old Studio bookmarks redirect to the new pages', async ({ page }) => {
    await login(page)
    await page.goto('/eh/configs')
    await expect(page).toHaveURL(/\/configs\/eh$/)
    await page.goto('/dq-trending/insights')
    await expect(page).toHaveURL(/\/dq\/insights$/)
    await page.goto('/s3/create')
    await expect(page).toHaveURL(/\/configs\/s3\/new$/)
  })
})

test.describe('Environments are per user', () => {
  test('switching env changes only this session and refetches data', async ({ page, browser }) => {
    await login(page)
    await page.goto('/configs/eh')
    const devCount = await page.locator('nav[aria-label="Pagination"]').innerText()
    await page.getByTestId('env-switcher').click()
    await page.getByRole('menuitem', { name: /^QA/ }).click()
    await expect(page.getByTestId('env-switcher')).toContainText('QA')
    await expect(page.locator('nav[aria-label="Pagination"]')).not.toHaveText(devCount)

    // a second user in another browser is still on DEV
    const other = await browser.newPage()
    await login(other, 'editor@cox.com')
    await expect(other.getByTestId('env-switcher')).toContainText('DEV')
    await other.close()
  })

  test('env-scoped user cannot pick PROD and is read-only in QA', async ({ page }) => {
    await login(page, 'qa.editor@spectrum.com')
    await page.getByTestId('env-switcher').click()
    await expect(page.getByRole('menuitem', { name: /^PROD/ })).toBeDisabled()
    await page.getByRole('menuitem', { name: /^QA/ }).click()
    await page.goto('/configs/eh')
    await expect(page.getByTestId('new-config')).toHaveCount(0)
  })

  test('API refuses an env the user has no role in', async ({ request }) => {
    const login = await request.post('http://127.0.0.1:8100/api/v1/auth/login', { data: { email: 'qa.editor@spectrum.com', password: PASSWORD } })
    const { token } = await login.json()
    const r = await request.get('http://127.0.0.1:8100/api/v1/studio/configs', { headers: { Authorization: `Bearer ${token}`, 'X-EH-Env': 'PROD' } })
    expect(r.status()).toBe(403)
    const w = await request.post('http://127.0.0.1:8100/api/v1/studio/configs/delete', {
      headers: { Authorization: `Bearer ${token}`, 'X-EH-Env': 'QA' },
      data: { keys: [{ workflow_nm: 'x', mapping_nm: 'y', job_nm: 'z' }], confirm_text: 'DELETE' },
    })
    expect(w.status()).toBe(403)
  })
})
