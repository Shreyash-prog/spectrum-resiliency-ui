import { defineConfig, devices } from '@playwright/test'

// End-to-end regression suite. Starts a fresh demo backend (in-memory
// Oracle stand-in, seeded with sanitized real configs) and the built UI.
// PY = python with backend requirements installed.
const PY = process.env.PY || 'python3'
const BACKEND_PORT = 8100
const UI_PORT = 4273

export default defineConfig({
  testDir: './e2e',
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list'], ['html', { open: 'never' }]],
  use: {
    baseURL: `http://localhost:${UI_PORT}`,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    launchOptions: process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : undefined,
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } } }],
  webServer: [
    {
      command: `${PY} -m uvicorn app.main:app --port ${BACKEND_PORT}`,
      cwd: '../backend',
      url: `http://127.0.0.1:${BACKEND_PORT}/health`,
      env: { COX_EH_VERITY_SCAN_LIMIT: '1000000', COX_EH_DEMO: '1', COX_EH_DEMO_TODAY: '2026-10-23', COX_EH_CONFIG_DIR: '../config', COX_EH_STATE_DIR: './.e2e-state', COX_EH_JWT_SECRET: 'e2e-secret-0123456789abcdef0123456789' },
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      // always test the current source, never a stale dist/
      command: `npx vite build && npx vite preview --port ${UI_PORT} --strictPort`,
      url: `http://localhost:${UI_PORT}/login`,
      env: { VITE_API_TARGET: `http://127.0.0.1:${BACKEND_PORT}` },
      reuseExistingServer: false,
      timeout: 180_000,
    },
  ],
})
