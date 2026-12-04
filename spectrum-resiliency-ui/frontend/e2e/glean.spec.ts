import { expect, test } from '@playwright/test'
import { login, watchErrors } from './helpers'

test.describe('Glean: bridge, chat and QA agents', () => {
  test('header shows the AI status and the bridge drawer offers a per-user download', async ({ page }) => {
    await login(page)
    await expect(page.getByTestId('bridge-status')).toHaveAttribute('aria-label', 'AI demo mode')
    await page.getByTestId('bridge-status').click()
    await expect(page.getByTestId('bridge-drawer')).toContainText('Load unpacked')
    const [dl] = await Promise.all([page.waitForEvent('download'), page.getByTestId('bridge-download').click()])
    expect(dl.suggestedFilename()).toBe('glean-bridge.zip')
  })

  test('floating chat: ask, edit and resend, regenerate, delete, conversations', async ({ page }) => {
    const errors = watchErrors(page)
    await login(page)
    await page.getByTestId('chat-open').click()
    const panel = page.getByTestId('chat-panel')
    await page.getByTestId('chat-input').fill('How many rows are in LABOR_SNAPSHOT_INT?')
    await page.getByTestId('chat-send').click()
    await expect(panel.getByTestId('chat-msg-assistant')).toHaveCount(1)
    await expect(panel.getByTestId('chat-msg-assistant')).toContainText('demo mode')
    // edit the question: the answer is replaced, not duplicated
    await panel.getByTestId('chat-msg-user').hover()
    await panel.getByTestId('chat-edit').click()
    await panel.getByLabel('Edit message').fill('Count the rows in CHARTER.LABOR_SNAPSHOT_INT')
    await panel.getByTestId('chat-save-edit').click()
    await expect(panel.getByTestId('chat-msg-user')).toContainText('Count the rows')
    await expect(panel.getByTestId('chat-msg-assistant')).toHaveCount(1)
    await expect(panel.getByTestId('chat-msg-assistant')).toContainText('Count the rows')
    await panel.getByTestId('chat-msg-assistant').hover()
    await panel.getByTestId('chat-regenerate').click()
    await expect(panel.getByTestId('chat-msg-assistant')).toHaveCount(1)
    // delete the question (takes its answer with it)
    await panel.getByTestId('chat-msg-user').hover()
    await panel.getByTestId('chat-msg-user').getByTestId('chat-delete').click()
    await expect(panel.getByTestId('chat-msg-user')).toHaveCount(0)
    await expect(panel.getByTestId('chat-msg-assistant')).toHaveCount(0)
    // conversations survive a reload and can be deleted
    await page.getByTestId('chat-input').fill('Second question')
    await page.getByTestId('chat-send').click()
    await expect(panel.getByTestId('chat-msg-assistant')).toHaveCount(1)
    await page.reload()
    await page.getByTestId('chat-open').click()
    await page.getByLabel('Conversations').click()
    await expect(page.getByTestId('chat-history')).toContainText('Count the rows')
    await page.getByTestId('chat-history').getByTestId('chat-delete-conv').first().click({ force: true })
    expect(errors).toEqual([])
  })

  test('Verity Loop: asks for a date window, catches Glean mistakes, forecasts and reports in four formats', async ({ page }) => {
    const errors = watchErrors(page)
    await login(page)
    await page.goto('/ai/reliability')
    const schema = page.getByPlaceholder('SCHEMA').first()
    await schema.fill('CHARTER'); await schema.press('Enter')
    const table = page.getByPlaceholder('TABLE_NAME')
    await table.fill('LABOR_SNAPSHOT_INT'); await table.press('Enter')
    await expect(page.getByTestId('verity-datecol')).toHaveValue('SNAPSHOT_DT')
    await page.getByTestId('verity-start').click()
    // big table: Scope pauses and asks
    await expect(page.getByTestId('window-ask')).toBeVisible({ timeout: 20_000 })
    await expect(page.getByTestId('station-scope')).toHaveAttribute('data-state', 'waiting')
    await expect(page.getByTestId('sidebar-pulse')).toContainText('date window')
    await expect(page.getByTestId('window-from')).not.toHaveValue('')
    await page.getByTestId('window-auto').click()
    await expect(page.getByTestId('verity-feed')).toContainText("the Studio's choice")
    await page.screenshot({ path: 'test-results/verity-live.png' })
    await expect(page.getByTestId('verity-results')).toBeVisible({ timeout: 60_000 })
    await expect(page.getByTestId('verity-feed')).toContainText('Report ready', { timeout: 45_000 })   // first Forecaster run imports statsmodels/scikit-learn
    for (const st of ['scope', 'planner', 'factcheck', 'author', 'validator', 'guard', 'runner', 'critic', 'forecaster', 'reporter']) {
      await expect(page.getByTestId(`station-${st}`)).toHaveAttribute('data-state', 'done')
    }
    await expect(page.getByTestId('pulse-step')).toContainText('Step 10 of 10')
    await expect(page.getByTestId('validator-card')).toContainText('corrected')
    // Glean's slips are caught: an invented column in a plan, a misspelled column in SQL, an unproven claim
    await expect(page.getByTestId('verity-feed')).toContainText('do not exist (OVERTIME_FLAG)')
    await expect(page.getByTestId('validator-card')).toContainText('invented:')
    await expect(page.getByTestId('verity-feed')).toContainText('Please repair')
    await expect(page.getByTestId('verity-results')).toContainText('Claims no test proved')
    await expect(page.getByTestId('verified-findings')).toContainText('T0')
    await expect(page.getByTestId('forecast-card')).toContainText('Holt-Winters')
    // the number of tests comes from coverage, not from the user
    await expect(page.getByTestId('verity-tests-auto')).toContainText('Decided by coverage')
    await expect(page.getByTestId('verity-feed')).toContainText('areas to cover')
    await expect(page.getByTestId('verity-feed')).toContainText('Asking the Planner for more')          // a gap goes back to Glean
    await expect(page.getByTestId('verity-feed')).toContainText('more check')                          // the Critic's missing checks become tests
    await expect(page.getByTestId('coverage-card')).toContainText('required')
    await expect(page.getByTestId('coverage-card')).toContainText('T0')
    // each test explains itself
    await page.locator('table[aria-label="Verity tests"] tbody tr').first().click()
    await expect(page.locator('[data-testid^="detail-"]').first()).toContainText('How to read the result')
    await page.screenshot({ path: 'test-results/verity-done.png', fullPage: true })
    for (const fmt of ['html', 'pdf', 'xlsx', 'pptx']) {
      const [dl] = await Promise.all([page.waitForEvent('download'), page.getByTestId(`dl-${fmt}`).click()])
      expect(dl.suggestedFilename()).toBe(`verity_charter_labor_snapshot_int.${fmt}`)
      if (process.env.SHOTS) await dl.saveAs(`${process.env.SHOTS}/verity_demo.${fmt}`)
    }
    expect(errors).toEqual([])
  })

  test('Verity Loop: a Glean hiccup is retried, and a Critic that keeps failing does not lose the run', async ({ page }) => {
    test.setTimeout(150_000)
    await login(page)
    let criticCalls = 0
    await page.route('**/api/v1/verity/demo-reply', async (route) => {
      const body = route.request().postDataJSON()
      if (body?.role === 'critic') {
        criticCalls++
        return route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ detail: 'Could not establish connection. Receiving end does not exist.' }) })
      }
      return route.continue()
    })
    await page.goto('/ai/reliability')
    const schema = page.getByPlaceholder('SCHEMA').first()
    await schema.fill('CHARTER'); await schema.press('Enter')
    const table = page.getByPlaceholder('TABLE_NAME')
    await table.fill('LABOR_SNAPSHOT_INT'); await table.press('Enter')
    await expect(page.getByTestId('verity-datecol')).toHaveValue('SNAPSHOT_DT')
    await page.getByTestId('verity-start').click()
    await page.getByTestId('window-auto').click({ timeout: 20_000 })
    await expect(page.getByTestId('verity-feed')).toContainText('Report ready', { timeout: 90_000 })
    expect(criticCalls).toBe(2)                                                        // tried, then retried once
    await expect(page.getByTestId('verity-feed')).toContainText('Trying once more')
    await expect(page.getByTestId('verity-issues')).toContainText('Critic did not finish')
    await expect(page.getByTestId('station-critic')).toHaveAttribute('data-state', 'rejected')
    await expect(page.getByTestId('station-forecaster')).toHaveAttribute('data-state', 'done')      // the run carried on
    await expect(page.getByTestId('station-reporter')).toHaveAttribute('data-state', 'done')
    await expect(page.getByTestId('forecast-card')).toBeVisible()
  })
})
