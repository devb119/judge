import { expect, test, type Page } from '@playwright/test'
import {
  collectErrors,
  expectNoForbiddenClaims,
  expectPage,
  shot,
} from './audit.ts'

/**
 * Phase 10 connected audit: every route against a real local backend
 * (FastAPI, PostgreSQL, the in-process worker and the offline mock provider).
 * Start the backend first (docs/LOCAL_SETUP.md). The journey writes one
 * fictional case and two mock runs to the local database; it plans an
 * experiment with a dry run but never creates or starts one.
 */
test.setTimeout(600_000)
test.use({ actionTimeout: 15_000 })
expect.configure({ timeout: 15_000 })

const MODE = 'connected'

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

async function startRun(page: Page, caseUrl: string, profile: RegExp) {
  await page.goto(caseUrl)
  await page.getByRole('link', { name: 'Configure run' }).click()
  await page.getByRole('radio', { name: profile }).check()
  await expect(page.getByRole('radio', { name: /Mock provider/ })).toBeChecked()
  await page.getByRole('button', { name: 'Start run' }).click()
  await expect(
    page.getByRole('heading', { name: /^Run [0-9a-f]{8}$/ }),
  ).toBeVisible()
  await expect(page.getByText('Complete history').first()).toBeVisible({
    timeout: 240_000,
  })
  await expect(
    page.getByText(/^(Completed|Completed with limitations)$/).first(),
  ).toBeVisible()
  const id = new URL(page.url()).pathname.split('/')[2]
  expect(id).toMatch(/^[0-9a-f-]{36}$/)
  return id
}

test('connected audit: every route and the research journey', async ({
  page,
}) => {
  const errors = collectErrors(page, MODE)
  const title = `E2E audit ${Date.now()}`
  let caseUrl = ''
  const runIds: string[] = []

  await test.step('1. dashboard is in Connected Mode', async () => {
    await page.goto('/')
    await expectPage(page, 'Dashboard')
    await expect(page.getByText('Demo Mode')).toHaveCount(0)
    await shot(page, MODE, 'dashboard')
  })
  await test.step('2. shell reports the real system status', async () => {
    await expect(
      page.getByRole('link', { name: /System status: Operational/ }),
    ).toBeVisible()
  })
  await test.step('3. settings and status page', async () => {
    await page.goto('/settings')
    await expectPage(page, 'Settings and status')
    await shot(page, MODE, 'settings')
  })
  await test.step('4. legal library lists the ingested Acts', async () => {
    await page.goto('/legislation')
    await expectPage(page, 'Legal library')
    await expect(page.getByText('No legislation ingested')).toHaveCount(0)
    await shot(page, MODE, 'legislation')
  })
  await test.step('5. case list', async () => {
    await page.goto('/cases')
    await expectPage(page, 'Cases')
  })
  await test.step('6. create a case from a fictional sample', async () => {
    await page.goto('/cases/new')
    await expectPage(page, 'New case')
    await chooseOption(page, 'Fictional sample', /^Example/)
    await page.getByRole('textbox', { name: 'Title', exact: true }).fill(title)
    await shot(page, MODE, 'new-case')
    await page.getByRole('button', { name: 'Create case' }).click()
    await expectPage(page, title)
    caseUrl = new URL(page.url()).pathname
    await shot(page, MODE, 'case-detail')
  })
  await test.step('7. the new case appears in the case list', async () => {
    await page.goto('/cases')
    await expect(page.getByRole('link', { name: title })).toBeVisible()
  })
  await test.step('8. run a single-agent mock run', async () => {
    runIds.push(await startRun(page, caseUrl, /^Single agent/))
  })
  await test.step('9. run a Judge-centric mock run', async () => {
    runIds.push(await startRun(page, caseUrl, /^Judge-centric/))
    await shot(page, MODE, 'courtroom')
  })
  await test.step('10. every run tab renders', async () => {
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
      await expectNoForbiddenClaims(page)
    }
    await expect(page.getByText('Workflow started').first()).toBeVisible()
  })
  await test.step('11. report is neutral assistance', async () => {
    await page.getByRole('link', { name: 'Report' }).click()
    await expect(
      page.getByRole('heading', { name: 'Workflow report' }),
    ).toBeVisible()
    await expect(page.getByText('Neutral assistance report')).toBeVisible()
    await expectNoForbiddenClaims(page)
    await shot(page, MODE, 'report')
  })
  await test.step('12. report exports as JSON', async () => {
    const download = page.waitForEvent('download')
    await page.getByRole('button', { name: 'Report JSON' }).click()
    expect((await download).suggestedFilename()).toMatch(/\.json$/)
  })
  await test.step('13. run history lists both runs', async () => {
    await page.goto(`/runs?case=${caseUrl.split('/')[2]}`)
    await expectPage(page, 'Runs')
    for (const id of runIds)
      await expect(
        page.getByRole('link', { name: id.slice(0, 8), exact: true }),
      ).toBeVisible()
    await shot(page, MODE, 'runs')
  })
  await test.step('14. compare the two runs', async () => {
    await page.goto(`/runs/compare?runs=${runIds.join(',')}`)
    await expect(
      page.getByText('Recorded run (not a replay)').first(),
    ).toBeVisible()
    await expectNoForbiddenClaims(page)
  })
  await test.step('15. the comparability check flags the profile change', async () => {
    const panel = page.getByRole('region', { name: 'Comparability' })
    await expect(
      panel.getByRole('columnheader', { name: 'Dimension' }),
    ).toBeVisible()
    await expect(
      panel.getByRole('rowheader', { name: 'Workflow profile' }),
    ).toBeVisible()
    await expect(panel.getByText(/Confounded/).first()).toBeVisible()
    await shot(page, MODE, 'compare')
  })
  await test.step('16. evaluation overview', async () => {
    await page.goto('/evaluation')
    await expectPage(page, 'Scientific evaluation')
    await expectNoForbiddenClaims(page)
    await shot(page, MODE, 'evaluation')
  })
  await test.step('17. benchmark datasets', async () => {
    await page.goto('/evaluation/datasets')
    await expectPage(page, 'Benchmark datasets')
    await shot(page, MODE, 'datasets')
  })
  await test.step('18. dataset detail with fingerprints', async () => {
    await page
      .getByRole('main')
      .getByRole('link', { name: /judge/i })
      .first()
      .click()
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
    await expect(
      page.getByRole('heading', { name: 'Fingerprints and corpus' }),
    ).toBeVisible()
    await shot(page, MODE, 'dataset-detail')
  })
  await test.step('19. experiments list', async () => {
    await page.goto('/evaluation/experiments')
    await expectPage(page, 'Experiments')
    await shot(page, MODE, 'experiments')
  })
  await test.step('20. experiment detail with observations', async () => {
    await page
      .getByRole('main')
      .getByRole('link', { name: /pilot/i })
      .first()
      .click()
    await expect(
      page.getByRole('heading', { name: 'Observations' }),
    ).toBeVisible()
    await expect(page.getByText(/Mock provider|mock/i).first()).toBeVisible()
    await expectNoForbiddenClaims(page)
    await shot(page, MODE, 'experiment-detail')
  })
  await test.step('21. results are descriptive and labelled', async () => {
    await page
      .getByRole('link', { name: 'Results', exact: true })
      .first()
      .click()
    await expectPage(page, 'Results')
    await expect(
      page.getByText(/engineering validation/i).first(),
    ).toBeVisible()
    await expectNoForbiddenClaims(page)
    await shot(page, MODE, 'results')
  })
  await test.step('22. human annotation reports no completed review', async () => {
    await page.goto('/evaluation/annotations')
    await expectPage(page, 'Human annotation')
    await expect(
      page.getByText('No human evaluation has been completed'),
    ).toBeVisible()
    await shot(page, MODE, 'annotations')
  })
  await test.step('23. plan an experiment with a dry run only', async () => {
    await page.goto('/evaluation/experiments/new')
    await expectPage(page, 'Plan an experiment')
    await page.getByLabel('Experiment ID').fill(`e2e-dry-run-${Date.now()}`)
    await page.getByLabel('Name').fill('E2E dry run (not created)')
    await page.getByLabel('Research question').fill('Engineering check only.')
    await page.getByRole('checkbox').first().check()
    await page.getByRole('button', { name: 'Dry run' }).click()
    await expect(
      page.getByRole('heading', { name: 'Dry-run plan' }),
    ).toBeVisible()
    await shot(page, MODE, 'new-experiment-dry-run')
  })
  await test.step('24. unknown routes show a not-found page', async () => {
    await page.goto('/no-such-page')
    await expectPage(page, 'Page not found')
  })
  await test.step('25. no page or server errors were seen', async () => {
    expect(errors).toEqual([])
  })
})
