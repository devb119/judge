import { expect, test } from '@playwright/test'

/** Every top-level route renders in Demo Mode without page errors. */
test('demo routes render without errors', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(`pageerror: ${error.message}`))
  page.on('response', (response) => {
    if (response.status() >= 400)
      errors.push(
        `http ${response.status()}: ${new URL(response.url()).pathname}`,
      )
  })
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(`console: ${message.text()}`)
  })

  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()
  await expect(
    page.getByText('Demo Mode.', { exact: false }).first(),
  ).toBeVisible()

  for (const [path, heading] of [
    ['/cases', 'Cases'],
    ['/cases/new', 'New case'],
    ['/runs', 'Runs'],
    ['/legislation', 'Legal library'],
    ['/settings', 'Settings and status'],
  ] as const) {
    await page.goto(path)
    await expect(
      page.getByRole('heading', { name: heading, level: 1 }),
    ).toBeVisible()
  }

  // A recorded run and its report.
  await page.goto('/runs')
  await page
    .getByRole('link', { name: /^[0-9a-f]{8}$/ })
    .first()
    .click()
  await expect(
    page.getByRole('heading', { name: /^Run [0-9a-f]{8}$/ }),
  ).toBeVisible()
  for (const tab of [
    'Submissions',
    'Deliberation',
    'Verification',
    'Authorities',
    'Executions',
    'Events',
  ]) {
    await page.getByRole('tab', { name: new RegExp(`^${tab}`) }).click()
    await expect(page.getByRole('tabpanel')).toBeVisible()
  }
  expect(errors).toEqual([])
})
