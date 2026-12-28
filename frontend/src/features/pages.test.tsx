import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { capturedCases, capturedRuns } from '../mocks/fixtures'
import { demoBackend, renderApp } from '../test/renderApp'

const riverside = capturedCases.find((c) => c.case.title.includes('Riverside'))!

describe('run configuration', () => {
  it('restricts a real case to single-agent assistance and explains why', async () => {
    const { backend, api } = demoBackend()
    const real = await api.createCase({
      title: 'Local real matter',
      classification: 'real',
      initial_revision: {
        dossier: {
          case_id: 'local-real',
          kind: 'real',
          evidence: [
            {
              id: 'E-1',
              kind: 'document',
              label: 'L',
              source: 'S',
              excerpt: 'X',
            },
          ],
        },
      },
    })
    renderApp(`/cases/${real.id}/runs/new`, { fetchImpl: backend.fetch })
    expect(
      await screen.findByRole('heading', { name: 'Configure run' }),
    ).toBeInTheDocument()
    const judgeCentric = await screen.findByRole('radio', {
      name: /Judge-centric/,
    })
    expect(judgeCentric).toBeDisabled()
    expect(screen.getByRole('radio', { name: /Single agent/ })).toBeChecked()
    expect(screen.getByRole('radio', { name: /Research mode/ })).toBeDisabled()
    expect(screen.getByRole('radio', { name: /OpenAI/ })).toBeDisabled()
    expect(
      screen.getAllByText(
        /Real cases may only use the single-agent assistance profile/,
      ).length,
    ).toBeGreaterThan(0)
  })

  it('reuses the idempotency key when a start is retried after a network failure', async () => {
    const { backend } = demoBackend()
    const keys: string[] = []
    let failNext = true
    const fetchImpl = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (init?.method === 'POST' && url.endsWith('/runs')) {
          keys.push((init.headers as Record<string, string>)['Idempotency-Key'])
          if (failNext) {
            failNext = false
            // The server accepted the run, but the response was lost.
            await backend.fetch(input as RequestInfo, init)
            throw new TypeError('Failed to fetch')
          }
        }
        return backend.fetch(input as RequestInfo, init)
      },
    )
    const { user, router } = renderApp(`/cases/${riverside.case.id}/runs/new`, {
      fetchImpl,
    })
    const start = await screen.findByRole('button', { name: 'Start run' })
    await waitFor(() => expect(start).toBeEnabled())
    await user.click(start)
    expect(
      await screen.findByText(/The run was not started/),
    ).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() =>
      expect(router.state.location.pathname).toMatch(/^\/runs\/[0-9a-f-]{36}$/),
    )
    expect(keys).toHaveLength(2)
    expect(keys[0]).toBe(keys[1])
    const runs = await backend
      .fetch('/api/v1/runs?limit=100')
      .then((r) => r.json())
    expect(runs.total).toBe(capturedRuns.length + 1) // one run, not two
    expect(
      await screen.findByText(/no duplicate run was started/),
    ).toBeInTheDocument()
  })
})

describe('case editing', () => {
  it('shows the stale-revision dialog instead of overwriting a newer revision', async () => {
    const { backend, api } = demoBackend()
    const { user } = renderApp(`/cases/${riverside.case.id}?tab=evidence`, {
      fetchImpl: backend.fetch,
    })
    await screen.findByRole('button', { name: 'Add evidence' })
    // Another tab saves a newer revision.
    const detail = await api.getCase(riverside.case.id)
    const current = await api.getRevision(
      riverside.case.id,
      detail.current_revision_id!,
    )
    await api.createRevision(riverside.case.id, {
      base_revision_id: current.id,
      dossier: { ...current.dossier, legal_questions: ['Another question?'] },
    })
    await user.click(screen.getByRole('button', { name: 'Add evidence' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add evidence' })
    await user.type(within(dialog).getByLabelText('Label'), 'Invented note')
    await user.type(within(dialog).getByLabelText('Source'), 'Fictional source')
    await user.type(within(dialog).getByLabelText('Excerpt'), 'Fictional text.')
    await user.click(
      within(dialog).getByRole('button', { name: 'Save as new revision' }),
    )
    const stale = await screen.findByRole('dialog', {
      name: 'A newer revision exists',
    })
    expect(stale).toHaveTextContent(/not saved/)
    expect(stale).toHaveTextContent(/nothing was overwritten/)
  })

  it('keeps the save confirmation after the new revision loads', async () => {
    const { backend } = demoBackend()
    const { user } = renderApp(`/cases/${riverside.case.id}?tab=evidence`, {
      fetchImpl: backend.fetch,
    })
    await user.click(
      await screen.findByRole('button', { name: 'Add evidence' }),
    )
    const dialog = await screen.findByRole('dialog', { name: 'Add evidence' })
    await user.type(within(dialog).getByLabelText('Label'), 'Invented note')
    await user.type(within(dialog).getByLabelText('Source'), 'Fictional source')
    await user.type(within(dialog).getByLabelText('Excerpt'), 'Fictional text.')
    await user.click(
      within(dialog).getByRole('button', { name: 'Save as new revision' }),
    )
    // The workspace remounts for the new current revision; the outcome stays.
    expect(
      await screen.findByText(/^Saved as revision \d+\. Earlier revisions/),
    ).toBeInTheDocument()
    expect(await screen.findByText('Invented note')).toBeInTheDocument()
    expect(
      screen.getByText(/^Saved as revision \d+\. Earlier revisions/),
    ).toBeInTheDocument()
  })

  it('reports identical content as no new revision', async () => {
    const { backend } = demoBackend()
    const { user } = renderApp(`/cases/${riverside.case.id}?tab=dossier`, {
      fetchImpl: backend.fetch,
    })
    const question = await screen.findByLabelText('Question 1')
    const original = (question as HTMLInputElement).value
    await user.clear(question)
    await user.type(question, `${original} `) // trailing space is trimmed: same content
    await user.click(
      screen.getByRole('button', { name: 'Save as new revision' }),
    )
    expect(
      await screen.findByText(/No new revision: the content is identical/),
    ).toBeInTheDocument()
  })

  it('warns before leaving with unsaved dossier edits', async () => {
    const { backend } = demoBackend()
    const { user, router } = renderApp(
      `/cases/${riverside.case.id}?tab=dossier`,
      { fetchImpl: backend.fetch },
    )
    const reference = await screen.findByLabelText(/Dossier reference/)
    await user.type(reference, '-edited')
    await user.click(screen.getByRole('link', { name: 'Runs' }))
    expect(
      await screen.findByRole('dialog', { name: 'Leave without saving?' }),
    ).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Keep editing' }))
    expect(router.state.location.pathname).toBe(`/cases/${riverside.case.id}`)
  })
})

describe('courtroom and report', () => {
  const completed = capturedRuns.find(
    (r) => r.detail.status === 'completed_with_limitations',
  )!
  const research = capturedRuns.find((r) => r.detail.mode === 'research')!

  it('rebuilds a finished run from persisted events with symmetric party cards', async () => {
    const { backend } = demoBackend()
    const { user } = renderApp(`/runs/${completed.detail.id}`, {
      fetchImpl: backend.fetch,
    })
    expect(
      await screen.findByRole('heading', { name: /^Run [0-9a-f]{8}$/ }),
    ).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getAllByText('Complete history').length).toBeGreaterThan(0),
    )
    const agents = screen.getByRole('group', { name: 'Agents' })
    for (const role of [
      'Prosecution',
      'Judge',
      'Defence',
      'Evidence',
      'Legal research',
      'Verification',
    ]) {
      expect(
        within(agents).getByRole('button', { name: new RegExp(role) }),
      ).toBeInTheDocument()
    }
    await user.click(screen.getByRole('tab', { name: /^Verification/ }))
    const panel = screen.getByRole('tabpanel')
    expect(within(panel).queryByText(/^Verified$/)).not.toBeInTheDocument()
    expect(
      await within(panel).findByText('Structure checked'),
    ).toBeInTheDocument()
    expect(
      within(panel).getByText(/do not establish that a legal claim is correct/),
    ).toBeInTheDocument()
  })

  it('never presents a winner, score or probability', async () => {
    const { backend } = demoBackend()
    const { user } = renderApp(
      `/runs/${completed.detail.id}?tab=deliberation`,
      { fetchImpl: backend.fetch },
    )
    await screen.findByText(/No side is scored and no winner is recorded/)
    await user.click(screen.getByRole('tab', { name: /^Courtroom/ }))
    const text = document.body.textContent ?? ''
    expect(text).not.toMatch(/winner:|probability|confidence score|%\s*likely/i)
  })

  it('shows simulated findings only for research runs, and withheld when gated', async () => {
    const { backend } = demoBackend()
    renderApp(`/runs/${research.detail.id}/report`, {
      fetchImpl: backend.fetch,
    })
    expect(
      await screen.findByText('Simulated research finding'),
    ).toBeInTheDocument()
    expect(screen.getByText(/Withheld \(Undetermined\)/)).toBeInTheDocument()
  })

  it('states that assistance reports contain no simulated finding', async () => {
    const { backend } = demoBackend()
    renderApp(`/runs/${completed.detail.id}/report`, {
      fetchImpl: backend.fetch,
    })
    expect(
      await screen.findByText(
        /Neutral assistance mode: no simulated finding is produced/,
      ),
    ).toBeInTheDocument()
    expect(
      screen.queryByText('Simulated research finding'),
    ).not.toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Report Markdown' }),
    ).toBeInTheDocument()
  })

  it('opens cited evidence from the exact revision the run used', async () => {
    const { backend } = demoBackend()
    const { user } = renderApp(`/runs/${completed.detail.id}?tab=submissions`, {
      fetchImpl: backend.fetch,
    })
    const chip = (
      await screen.findAllByRole('button', { name: /^Inspect evidence/ })
    )[0]
    await user.click(chip)
    const dialog = await screen.findByRole('dialog', { name: /^Evidence E-/ })
    expect(
      await within(dialog).findByText(/Shown from the revision this run used/),
    ).toBeInTheDocument()
  })
})
