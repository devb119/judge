import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { FetchLike } from '../../api/client'
import { capturedEvaluation, capturedRuns } from '../../mocks/fixtures'
import { demoBackend, renderApp } from '../../test/renderApp'

const experiment = capturedEvaluation.experiments[0]
const observations = capturedEvaluation.observations[experiment.id]

/**
 * Interface tests over the recorded evaluation fixture (Demo Mode) and a
 * scripted connected backend. They are not database integration tests.
 */
describe('evaluation workspace', () => {
  it('labels mock pilot results as engineering validation and never ranks conditions', async () => {
    const { backend } = demoBackend()
    renderApp(`/evaluation/experiments/${experiment.id}/results`, {
      fetchImpl: backend.fetch,
    })
    expect(
      await screen.findByText(/Evidence level: Engineering validation/),
    ).toBeInTheDocument()
    expect(
      screen.getByText(/Demo Mode: recorded evaluation data/),
    ).toBeInTheDocument()
    expect(screen.getByText(/No winner is declared/)).toBeInTheDocument()
    const accounting = screen
      .getByRole('heading', { name: 'Observation accounting' })
      .closest('section')!
    expect(
      within(accounting).getByText('Planned').nextSibling,
    ).toHaveTextContent(String(observations.length))
    const text = document.body.textContent ?? ''
    expect(text).not.toMatch(
      /winner:|best condition|outperform|significantly better/i,
    )
    expect(
      screen.getByText(/draft/i, { selector: 'strong' }),
    ).toBeInTheDocument()
  })

  it('lists every observation read-only in Demo Mode', async () => {
    const { backend } = demoBackend()
    renderApp(`/evaluation/experiments/${experiment.id}`, {
      fetchImpl: backend.fetch,
    })
    const table = await screen.findByRole('table', { name: 'Observations' })
    expect(within(table).getAllByRole('row')).toHaveLength(
      observations.length + 1,
    )
    expect(screen.queryByRole('button', { name: /^Start|Resume/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /^Exclude/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /Export bundle/ })).toBeNull()
    expect(
      screen.getByText(/Mock-provider runs validate the pipeline only/),
    ).toBeInTheDocument()
  })

  it('does not offer experiment planning in Demo Mode', async () => {
    const { backend } = demoBackend()
    renderApp('/evaluation/experiments/new', { fetchImpl: backend.fetch })
    expect(
      await screen.findByRole('heading', { name: 'Plan an experiment' }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Dry run' })).toBeNull()
    expect(
      screen.getByText(/The browser never starts paid work/),
    ).toBeInTheDocument()
  })

  it('states that no human evaluation has been completed', async () => {
    const { backend } = demoBackend()
    renderApp('/evaluation/annotations', { fetchImpl: backend.fetch })
    expect(
      await screen.findByText(/No human evaluation has been completed/),
    ).toBeInTheDocument()
    expect(
      await screen.findByText(/0 human and 0 synthetic/),
    ).toBeInTheDocument()
  })

  it('shows datasets with their draft annotation status', async () => {
    const { backend } = demoBackend()
    const dataset = capturedEvaluation.datasets[0]
    renderApp(
      `/evaluation/datasets/${dataset.dataset_id}?version=${dataset.version}`,
      { fetchImpl: backend.fetch },
    )
    expect(
      await screen.findByRole('heading', { name: dataset.title }),
    ).toBeInTheDocument()
    expect(screen.getByText(/Not representative/)).toBeInTheDocument()
    const table = screen.getByRole('table', { name: /Benchmark cases/ })
    expect(within(table).getAllByRole('row')).toHaveLength(dataset.cases + 1)
  })
})

describe('run comparison', () => {
  const pair = capturedRuns.slice(0, 2).map((r) => r.detail.id)

  it('shows the backend comparability verdict in Connected Mode', async () => {
    const { backend } = demoBackend()
    const requests: string[] = []
    const fetchImpl: FetchLike = async (input, init) => {
      const url = String(input)
      if (url.includes('/evaluation/comparability')) {
        requests.push(String(init?.body))
        return new Response(
          JSON.stringify(capturedEvaluation.comparability_example),
          { headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.includes('/evaluation/conditions'))
        return new Response(JSON.stringify(capturedEvaluation.conditions), {
          headers: { 'Content-Type': 'application/json' },
        })
      return backend.fetch(input, init)
    }
    renderApp(`/runs/compare?runs=${pair.join(',')}`, {
      mode: 'connected',
      fetchImpl,
    })
    const panel = (
      await screen.findByRole('heading', { name: 'Comparability' })
    ).closest('section')!
    await waitFor(() =>
      expect(within(panel).getByText('Confounded')).toBeInTheDocument(),
    )
    expect(within(panel).getAllByText('Confounding').length).toBeGreaterThan(0)
    expect(JSON.parse(requests[0]).run_ids).toEqual(pair)
  })

  it('explains that comparability needs Connected Mode in Demo Mode', async () => {
    const { backend } = demoBackend()
    renderApp(`/runs/compare?runs=${pair.join(',')}`, {
      fetchImpl: backend.fetch,
    })
    expect(
      await screen.findByText(/comparability check runs on the backend/i),
    ).toBeInTheDocument()
  })

  it('marks demo replays in run lists and comparisons', async () => {
    const { backend, api } = demoBackend()
    const recorded = capturedRuns[0].detail
    const started = await api.startRun(
      recorded.case_id,
      { config: { profile: recorded.profile } },
      'replay-marker',
    )
    renderApp(`/runs/compare?runs=${recorded.id},${started.data.id}`, {
      fetchImpl: backend.fetch,
    })
    const table = await screen.findByRole('table', { name: 'Run comparison' })
    expect(within(table).getByText('Demo replay')).toBeInTheDocument()
    expect(
      within(table).getByText('Recorded run (not a replay)'),
    ).toBeInTheDocument()
    expect(
      screen.getByText(/At least one run is a demo replay/),
    ).toBeInTheDocument()
  })
})
