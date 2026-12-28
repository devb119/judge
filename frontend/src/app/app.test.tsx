import { screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { capturedCases } from '../mocks/fixtures'
import { demoBackend, renderApp } from '../test/renderApp'

describe('application shell', () => {
  it('labels Demo Mode clearly and shows recorded cases', async () => {
    const { backend } = demoBackend()
    const { user } = renderApp('/', { fetchImpl: backend.fetch })
    expect(
      await screen.findByRole('heading', { name: 'Dashboard', level: 1 }),
    ).toBeInTheDocument()
    const notes = screen.getAllByRole('note').map((n) => n.textContent ?? '')
    expect(notes.some((t) => /Demo Mode\..*Not a live model/.test(t))).toBe(
      true,
    )
    await user.click(screen.getByRole('link', { name: 'Cases' }))
    expect(
      await screen.findByRole('link', { name: capturedCases[0].case.title }),
    ).toBeInTheDocument()
  })

  it('reports an unreachable API in Connected Mode without substituting demo data', async () => {
    const offline = vi.fn(async () => {
      throw new TypeError('Failed to fetch')
    })
    renderApp('/', { mode: 'connected', fetchImpl: offline })
    expect(
      await screen.findByText('System: API unreachable'),
    ).toBeInTheDocument()
    expect(
      (await screen.findAllByText('API unreachable')).length,
    ).toBeGreaterThan(0)
    expect(
      screen.queryByRole('note', { name: /demo/i }),
    ).not.toBeInTheDocument()
    for (const captured of capturedCases) {
      expect(screen.queryByText(captured.case.title)).not.toBeInTheDocument()
    }
  })

  it('does not call the system operational when only liveness responds', async () => {
    const fetchImpl = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/health')) return Response.json({ status: 'ok' })
      return Response.json(
        { detail: 'Database unavailable.', code: 'unavailable' },
        { status: 503 },
      )
    })
    renderApp('/settings', { mode: 'connected', fetchImpl })
    expect(await screen.findByText('Responding')).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getByText('System: Unavailable')).toBeInTheDocument(),
    )
    expect(screen.queryByText(/System: Operational/)).not.toBeInTheDocument()
  })

  it('renders a not-found page for unknown routes', async () => {
    const { backend } = demoBackend()
    renderApp('/nowhere', { fetchImpl: backend.fetch })
    expect(
      await screen.findByRole('heading', { name: 'Page not found' }),
    ).toBeInTheDocument()
  })
})
