import { defineConfig, devices } from '@playwright/test'

/**
 * Two projects:
 * - demo: Demo Mode build served by `vite preview`. Runs entirely in the
 *   browser against recorded fixtures. These are UI journeys, not database
 *   integration tests.
 * - connected: the dev server proxying to a running FastAPI backend with
 *   PostgreSQL (see docs/FRONTEND.md). Start the backend first.
 *
 * Browsers: the installed Chrome is used (channel "chrome"); set
 * JUDGE_E2E_CHANNEL=msedge to use Edge instead.
 */
const connected = process.argv.some((arg) => arg.includes('connected'))
const channel = process.env.JUDGE_E2E_CHANNEL || 'chrome'

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: [['list']],
  outputDir: 'test-results',
  use: {
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    locale: 'en-AU',
    timezoneId: 'Australia/Brisbane',
  },
  projects: [
    {
      name: 'demo',
      testMatch: /demo\..*\.spec\.ts/,
      use: {
        ...devices['Desktop Chrome'],
        channel,
        baseURL: 'http://127.0.0.1:4174',
      },
    },
    {
      name: 'connected',
      testMatch: /connected\..*\.spec\.ts/,
      use: {
        ...devices['Desktop Chrome'],
        channel,
        baseURL: 'http://127.0.0.1:5173',
      },
    },
  ],
  webServer: connected
    ? {
        command: 'npm run dev',
        url: 'http://127.0.0.1:5173',
        reuseExistingServer: true,
        timeout: 60_000,
      }
    : {
        command:
          'npm run build:demo && npx vite preview --mode demo --outDir dist-demo --port 4174',
        url: 'http://127.0.0.1:4174',
        reuseExistingServer: false,
        timeout: 180_000,
      },
})
