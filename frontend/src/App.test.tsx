import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import App from './App'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('requests health and displays a connected status', async () => {
  const fetchHealth = vi.fn().mockResolvedValue(Response.json({ status: 'ok' }))
  vi.stubGlobal('fetch', fetchHealth)

  render(<App />)

  const status = within(screen.getByRole('status'))
  expect(status.getByText('Checking connection')).toBeTruthy()
  expect(await status.findByText('Backend connected')).toBeTruthy()
  expect(fetchHealth).toHaveBeenCalledWith(
    expect.stringMatching(/\/health$/),
    expect.objectContaining({ headers: { Accept: 'application/json' } }),
  )
})

it('displays an unavailable status for an HTTP error and can retry', async () => {
  const fetchHealth = vi
    .fn()
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockResolvedValueOnce(Response.json({ status: 'ok' }))
  vi.stubGlobal('fetch', fetchHealth)

  render(<App />)

  const status = within(screen.getByRole('status'))
  expect(await status.findByText('Backend unavailable')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Check again' }))
  expect(await status.findByText('Backend connected')).toBeTruthy()
})

it('displays an unavailable status for a malformed health response', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(Response.json({ service: 'JUDGE' })),
  )

  render(<App />)

  expect(
    await within(screen.getByRole('status')).findByText('Backend unavailable'),
  ).toBeTruthy()
})
