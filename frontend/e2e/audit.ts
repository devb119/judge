import { mkdirSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, type Page } from '@playwright/test'

/**
 * Shared helpers for the route audits. Screenshots are written only when
 * JUDGE_E2E_SCREENSHOTS=1, to docs/screenshots/<mode>-<name>.png, so every
 * file name states whether it shows Demo Mode or Connected Mode.
 */
const SCREENSHOTS = process.env.JUDGE_E2E_SCREENSHOTS === '1'
const OUT = join(
  dirname(fileURLToPath(import.meta.url)),
  '..',
  '..',
  'docs',
  'screenshots',
)

export type Mode = 'demo' | 'connected'

export function collectErrors(page: Page, mode: Mode): string[] {
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(`pageerror: ${error.message}`))
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(`console: ${message.text()}`)
  })
  page.on('response', (response) => {
    const status = response.status()
    // Demo Mode answers writes with 403 demo_read_only by design; those are
    // not exercised here, so any HTTP error is a failure in both modes.
    if (status >= 500 || (mode === 'demo' && status >= 400))
      errors.push(`http ${status}: ${new URL(response.url()).pathname}`)
  })
  return errors
}

export async function shot(page: Page, mode: Mode, name: string) {
  if (!SCREENSHOTS) return
  mkdirSync(OUT, { recursive: true })
  await page.screenshot({
    path: join(OUT, `${mode}-${name}.png`),
    fullPage: true,
  })
}

/** The page rendered its own heading, not the route error boundary. */
export async function expectPage(page: Page, heading: string | RegExp) {
  await expect(
    page.getByRole('heading', { name: heading, level: 1 }),
  ).toBeVisible()
  await expect(
    page.getByRole('heading', { name: 'Something went wrong' }),
  ).toHaveCount(0)
}

/**
 * Wording the interface must never show: winner badges, numerical
 * confidence, or a generic verification badge (AGENTS.md, Phase 8–9).
 */
export async function expectNoForbiddenClaims(page: Page) {
  // Disclaimers such as "no condition is declared a winner" are expected;
  // what must not appear is a badge or a numerical likelihood.
  for (const badge of [
    /^winner$/i,
    /^best$/i,
    /^verified$/i,
    /^guilty$/i,
    /^not guilty$/i,
  ])
    await expect(page.locator('main').getByText(badge)).toHaveCount(0)
  const text = await page.locator('main').innerText()
  expect(text).not.toMatch(
    /\d+(\.\d+)?\s*%\s*(likely|likelihood|probability|chance|confidence)/i,
  )
  expect(text).not.toMatch(/(guilt|conviction) probability\s*[:=]/i)
}
