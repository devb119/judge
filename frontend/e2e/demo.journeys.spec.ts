import { expect, test, type Page } from '@playwright/test'

/**
 * Journeys 1–13 in Demo Mode. The demo adapter replays outputs recorded from
 * the real backend with the offline mock provider. These journeys test the
 * interface end to end; they are not database integration tests.
 */
test.describe.configure({ mode: 'serial' })
test.setTimeout(240_000)
test.use({ actionTimeout: 15_000 })
expect.configure({ timeout: 15_000 })

async function chooseOption(
  page: Page,
  selectLabel: string | RegExp,
  optionText: RegExp,
) {
  const select = page.getByLabel(selectLabel)
  await expect(select.locator('option').nth(1)).toBeAttached()
  const options = await select.locator('option').evaluateAll((nodes) =>
    nodes.map((n) => ({
      value: (n as HTMLOptionElement).value,
      text: n.textContent ?? '',
    })),
  )
  const match = options.find((o) => optionText.test(o.text))
  if (!match)
    throw new Error(
      `No option matching ${optionText}: ${options.map((o) => o.text).join(' | ')}`,
    )
  await select.selectOption(match.value)
}

test('demo journeys 1–13', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))

  let caseUrl = ''
  let runUrl = ''

  await test.step('1. create a case from a fictional sample', async () => {
    await page.goto('/cases/new')
    await chooseOption(page, 'Fictional sample', /^Example/)
    await expect(page.getByText(/Loaded from fictional sample/)).toBeVisible()
    await page
      .getByRole('textbox', { name: 'Title', exact: true })
      .fill('Journey: riverside exhibit')
    await page.getByRole('button', { name: 'Create case' }).click()
    await expect(
      page.getByRole('heading', {
        name: 'Journey: riverside exhibit',
        level: 1,
      }),
    ).toBeVisible()
    caseUrl = new URL(page.url()).pathname
  })

  await test.step('2. add evidence', async () => {
    await page.getByRole('tab', { name: /^Evidence/ }).click()
    await page.getByRole('button', { name: 'Add evidence' }).click()
    const dialog = page.getByRole('dialog', { name: 'Add evidence' })
    await dialog
      .getByRole('textbox', { name: 'Label', exact: true })
      .fill('Invented loan note')
    await dialog
      .getByRole('textbox', { name: 'Source', exact: true })
      .fill('Fictional handwritten note')
    await dialog
      .getByLabel('Excerpt')
      .fill('You may borrow the model until five o’clock.')
    await dialog.getByLabel('Source date').fill('2026-12-13')
    await dialog.getByRole('button', { name: 'Save as new revision' }).click()
    await expect(page.getByText(/Saved as revision 2/)).toBeVisible()
    await expect(page.getByText('Added in this revision')).toBeVisible()
  })

  await test.step('3. review revisions and a read-only historical revision', async () => {
    await page.getByRole('tab', { name: /^Revisions/ }).click()
    await expect(
      page.getByRole('row', { name: /Revision 2.*Current/ }),
    ).toBeVisible()
    await page.getByRole('link', { name: 'Revision 1' }).click()
    await expect(page.getByText(/Historical revision: read-only/)).toBeVisible()
    await page.goto(caseUrl)
  })

  await test.step('4. configure a mock run', async () => {
    await page.getByRole('link', { name: 'Configure run' }).click()
    await expect(
      page.getByRole('heading', { name: 'Configure run' }),
    ).toBeVisible()
    await page.getByRole('radio', { name: /Judge-centric/ }).check()
    await expect(
      page.getByRole('radio', { name: /Mock provider/ }),
    ).toBeChecked()
    await expect(page.getByRole('radio', { name: /OpenAI/ })).toBeDisabled()
    await chooseOption(
      page,
      'Recorded run to replay',
      /Judge-centric, Assistance/,
    )
  })

  await test.step('5. start the run', async () => {
    await page.getByRole('button', { name: 'Start run' }).click()
    await expect(
      page.getByRole('heading', { name: /^Run [0-9a-f]{8}$/ }),
    ).toBeVisible()
    runUrl = new URL(page.url()).pathname
  })

  await test.step('6. observe live events until the run finishes', async () => {
    await expect(
      page.getByText(/Live|Connecting|Reconnecting/).first(),
    ).toBeVisible()
    await expect(
      page.getByText('Workflow started', { exact: false }).first(),
    ).toBeVisible({ timeout: 30_000 })
    await expect(page.getByText('Complete history').first()).toBeVisible({
      timeout: 120_000,
    })
    await expect(
      page.getByText('Completed with limitations').first(),
    ).toBeVisible()
  })

  await test.step('7. inspect submissions', async () => {
    await page.getByRole('button', { name: /^Prosecution/ }).click()
    await expect(
      page.getByRole('tab', { name: /^Submissions/ }),
    ).toHaveAttribute('aria-selected', 'true')
    await expect(page.getByRole('heading', { name: /^Facts/ })).toBeVisible()
    await expect(
      page.getByText('Produced by the deterministic offline mock provider'),
    ).toBeVisible()
  })

  await test.step('8. inspect authorities', async () => {
    await page.getByRole('tab', { name: /^Authorities/ }).click()
    await expect(page.getByText(/Reference resolved/).first()).toBeVisible()
    await page
      .getByRole('button', { name: /^Inspect authority/ })
      .first()
      .click()
    const dialog = page.getByRole('dialog')
    await expect(dialog.getByText(/concerns identity only/)).toBeVisible()
    const official = dialog.getByRole('link', {
      name: /^View on the official source/,
    })
    await expect(official).toHaveAttribute(
      'href',
      /^https:\/\/www\.legislation\.qld\.gov\.au\//,
    )
    await expect(official).toHaveAttribute('rel', /noopener/)
    await dialog.getByRole('button', { name: 'Close dialog' }).click()
  })

  await test.step('9. review the report', async () => {
    await page.getByRole('link', { name: 'Report' }).click()
    await expect(
      page.getByRole('heading', { name: 'Workflow report' }),
    ).toBeVisible()
    await expect(page.getByText('Neutral assistance report')).toBeVisible()
    await expect(
      page.getByText(/no simulated finding is produced/),
    ).toBeVisible()
    await expect(
      page.getByRole('heading', {
        name: 'Inconsistencies noted by the Evidence agent',
      }),
    ).toBeVisible()
  })

  await test.step('10. export the report', async () => {
    const download = page.waitForEvent('download')
    await page.getByRole('button', { name: 'Report Markdown' }).click()
    expect((await download).suggestedFilename()).toMatch(/^run-.*-report\.md$/)
    const bundle = page.waitForEvent('download')
    await page.getByRole('button', { name: 'Events JSONL' }).click()
    expect((await bundle).suggestedFilename()).toMatch(/events\.jsonl$/)
  })

  await test.step('11. edit the dossier through a new revision', async () => {
    await page.goto(`${caseUrl}?tab=dossier`)
    await page.getByRole('button', { name: 'Add question' }).click()
    await page
      .getByLabel(/^Question \d+$/)
      .last()
      .fill('Did the steward’s account change after the note was found?')
    await page
      .getByLabel('Revision note')
      .fill('Added a question about the loan note')
    await page.getByRole('button', { name: 'Save as new revision' }).click()
    await expect(page.getByText(/Saved as revision 3/)).toBeVisible()
  })

  await test.step('12. rerun on the current revision', async () => {
    await page.goto(runUrl)
    await page.getByRole('button', { name: 'Rerun' }).click()
    const dialog = page.getByRole('dialog', { name: /Rerun/ })
    await dialog.getByRole('radio', { name: /current revision/ }).check()
    await dialog.getByRole('button', { name: 'Start rerun' }).click()
    await expect(page).not.toHaveURL(runUrl)
    await expect(page.getByText(/rerun of|Rerun of/).first()).toBeVisible()
  })

  await test.step('13. compare the two runs', async () => {
    await page.goto('/runs')
    const boxes = page.getByRole('checkbox', {
      name: /Select run .* for comparison/,
    })
    await boxes.nth(0).check()
    await boxes.nth(1).check()
    await page.getByRole('button', { name: /Compare selected \(2\)/ }).click()
    await expect(
      page.getByRole('heading', { name: 'Compare runs' }),
    ).toBeVisible()
    await expect(
      page.getByRole('table', { name: 'Run comparison' }),
    ).toBeVisible()
    await expect(
      page.getByText(/not assumed to be more accurate/),
    ).toBeVisible()
  })

  expect(errors).toEqual([])
})
