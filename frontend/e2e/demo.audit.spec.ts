import { expect, test } from '@playwright/test'
import {
  collectErrors,
  expectNoForbiddenClaims,
  expectPage,
  shot,
} from './audit.ts'

/**
 * Demo Mode route audit: an interface test over recorded fixtures, not a
 * database integration test. Every page must label itself as Demo Mode and
 * the evaluation workspace must stay read-only.
 */
const MODE = 'demo'

test('demo audit: every route renders, is labelled and makes no forbidden claims', async ({
  page,
}) => {
  const errors = collectErrors(page, MODE)

  for (const [path, heading, name] of [
    ['/', 'Dashboard', 'dashboard'],
    ['/cases', 'Cases', 'cases'],
    ['/cases/new', 'New case', 'new-case'],
    ['/runs', 'Runs', 'runs'],
    ['/legislation', 'Legal library', 'legislation'],
    ['/settings', 'Settings and status', 'settings'],
    ['/evaluation', 'Scientific evaluation', 'evaluation'],
    ['/evaluation/datasets', 'Benchmark datasets', 'datasets'],
    ['/evaluation/experiments', 'Experiments', 'experiments'],
    ['/evaluation/annotations', 'Human annotation', 'annotations'],
  ] as const) {
    await test.step(path, async () => {
      await page.goto(path)
      await expectPage(page, heading)
      await expect(
        page.getByText('Demo Mode', { exact: false }).first(),
      ).toBeVisible()
      await expectNoForbiddenClaims(page)
      await shot(page, MODE, name)
    })
  }

  await test.step('recorded run and report', async () => {
    await page.goto('/runs')
    await page
      .getByRole('link', { name: /^[0-9a-f]{8}$/ })
      .first()
      .click()
    await expect(
      page.getByRole('heading', { name: /^Run [0-9a-f]{8}$/ }),
    ).toBeVisible()
    await expectNoForbiddenClaims(page)
    await shot(page, MODE, 'courtroom')
    await page.getByRole('link', { name: 'Report' }).click()
    await expect(
      page.getByRole('heading', { name: 'Workflow report' }),
    ).toBeVisible()
    await expectNoForbiddenClaims(page)
    await shot(page, MODE, 'report')
  })

  await test.step('captured experiment, results and dataset', async () => {
    await page.goto('/evaluation/experiments')
    await page
      .getByRole('main')
      .getByRole('link', { name: /pilot/i })
      .first()
      .click()
    await expect(
      page.getByRole('heading', { name: 'Observations' }),
    ).toBeVisible()
    // Demo Mode offers no start, cancel, score or exclusion controls.
    for (const action of [
      'Start',
      'Resume',
      'Cancel experiment',
      'Score',
      'Exclude',
      'Export bundle',
    ])
      await expect(
        page.getByRole('button', { name: new RegExp(`^${action}`) }),
      ).toHaveCount(0)
    await shot(page, MODE, 'experiment-detail')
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
    await page.goto('/evaluation/datasets')
    await page
      .getByRole('main')
      .getByRole('link', { name: /judge/i })
      .first()
      .click()
    await expect(
      page.getByRole('heading', { name: 'Fingerprints and corpus' }),
    ).toBeVisible()
    await shot(page, MODE, 'dataset-detail')
  })

  await test.step('planning a new experiment is not offered', async () => {
    await page.goto('/evaluation/experiments/new')
    await expect(
      page.getByRole('button', { name: 'Create experiment' }),
    ).toHaveCount(0)
    await shot(page, MODE, 'new-experiment')
  })

  expect(errors).toEqual([])
})
