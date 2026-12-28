import { expect, test, type Page } from '@playwright/test'

/**
 * Connected Mode against a real local backend: FastAPI, PostgreSQL and the
 * in-process worker with the offline mock provider. Start the backend first
 * (see docs/FRONTEND.md). The run is written to the local database.
 */
test.setTimeout(300_000)
test.use({ actionTimeout: 15_000 })
expect.configure({ timeout: 15_000 })

async function chooseOption(page: Page, label: string, optionText: RegExp) {
  const select = page.getByLabel(label)
  await expect(select.locator('option').nth(1)).toBeAttached()
  const options = await select.locator('option').evaluateAll((nodes) =>
    nodes.map((n) => ({
      value: (n as HTMLOptionElement).value,
      text: n.textContent ?? '',
    })),
  )
  const match = options.find((o) => optionText.test(o.text))
  if (!match) throw new Error(`No option matching ${optionText}`)
  await select.selectOption(match.value)
}

test('connected: create a fictional case and complete a mock run', async ({
  page,
}) => {
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  // Dev mode reports React warnings as console errors; treat them as failures.
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text())
  })
  const title = `E2E connected ${Date.now()}`

  await test.step('the shell reports the real system status', async () => {
    await page.goto('/')
    await expect(page.getByText('Demo Mode')).toHaveCount(0)
    await expect(
      page.getByRole('link', { name: /System status: Operational/ }),
    ).toBeVisible()
  })

  await test.step('create a case from a fictional sample', async () => {
    await page.goto('/cases/new')
    await chooseOption(page, 'Fictional sample', /^Example/)
    await page.getByRole('textbox', { name: 'Title', exact: true }).fill(title)
    await page.getByRole('button', { name: 'Create case' }).click()
    await expect(
      page.getByRole('heading', { name: title, level: 1 }),
    ).toBeVisible()
  })

  await test.step('configure and start a Judge-centric mock run', async () => {
    await page.getByRole('link', { name: 'Configure run' }).click()
    await page.getByRole('radio', { name: /Judge-centric/ }).check()
    await expect(
      page.getByRole('radio', { name: /Mock provider/ }),
    ).toBeChecked()
    await page.getByRole('button', { name: 'Start run' }).click()
    await expect(
      page.getByRole('heading', { name: /^Run [0-9a-f]{8}$/ }),
    ).toBeVisible()
  })

  await test.step('stream events from the backend until the run ends', async () => {
    await expect(page.getByText('Complete history').first()).toBeVisible({
      timeout: 240_000,
    })
    await expect(
      page.getByText(/^(Completed|Completed with limitations)$/).first(),
    ).toBeVisible()
    // The mock run can finish in about a second; the full event log holds it all.
    await page.getByRole('tab', { name: /^Events/ }).click()
    await expect(page.getByText('Workflow started').first()).toBeVisible()
  })

  await test.step('read the report and export it', async () => {
    await page.getByRole('link', { name: 'Report' }).click()
    await expect(
      page.getByRole('heading', { name: 'Workflow report' }),
    ).toBeVisible()
    await expect(page.getByText('Neutral assistance report')).toBeVisible()
    const download = page.waitForEvent('download')
    await page.getByRole('button', { name: 'Report JSON' }).click()
    expect((await download).suggestedFilename()).toMatch(/\.json$/)
  })

  expect(errors).toEqual([])
})
