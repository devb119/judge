import { describe, expect, it } from 'vitest'
import { ApiClient } from '../api/client'
import { createApi } from '../api/endpoints'
import { ApiError } from '../api/errors'
import { SseParser } from '../api/sse'
import { DemoBackend } from './demoBackend'
import { capturedCases, capturedRuns } from './fixtures'

/**
 * Demo Mode mirrors backend contracts closely enough to exercise the UI. These
 * are adapter tests over recorded fixtures, not database integration tests.
 */
function setup() {
  let now = Date.parse('2026-12-28T00:00:00Z')
  const backend = new DemoBackend({
    storage: null,
    now: () => now,
    pace: 100,
    heartbeatMs: 50,
  })
  const api = createApi(new ApiClient({ fetch: backend.fetch }))
  return { backend, api, advance: (ms: number) => (now += ms) }
}

const riverside = capturedCases.find((c) =>
  c.case.title.toLowerCase().includes('riverside'),
)!

async function rejection(promise: Promise<unknown>): Promise<ApiError> {
  const error = await promise.catch((e: unknown) => e)
  expect(error).toBeInstanceOf(ApiError)
  return error as ApiError
}

describe('DemoBackend', () => {
  it('serves the recorded cases, runs and configuration', async () => {
    const { api } = setup()
    const cases = await api.listCases()
    expect(cases.total).toBe(capturedCases.length)
    const runs = await api.listRuns({ limit: 100 })
    expect(runs.total).toBe(capturedRuns.length)
    const providers = await api.providers()
    expect(providers.find((p) => p.name === 'openai')?.enabled).toBe(false)
  })

  it('rejects stale revisions and reports identical content as not created', async () => {
    const { api } = setup()
    const detail = await api.getCase(riverside.case.id)
    const current = await api.getRevision(
      riverside.case.id,
      detail.current_revision_id!,
    )
    const same = await api.createRevision(riverside.case.id, {
      dossier: current.dossier,
      base_revision_id: current.id,
      evidence_metadata: current.evidence_metadata as never,
    })
    expect(same.created).toBe(false)
    expect(same.revision.id).toBe(current.id)

    const edited = {
      ...current.dossier,
      legal_questions: [
        ...(current.dossier.legal_questions ?? []),
        'A new question?',
      ],
    }
    const created = await api.createRevision(riverside.case.id, {
      dossier: edited,
      base_revision_id: current.id,
    })
    expect(created.created).toBe(true)
    expect(created.revision.number).toBe(current.number + 1)
    expect(created.revision.changes.fields_changed).toContain('legal_questions')

    const stale = await rejection(
      api.createRevision(riverside.case.id, {
        dossier: current.dossier,
        base_revision_id: current.id,
      }),
    )
    expect(stale.status).toBe(409)
    expect(stale.code).toBe('stale_revision')
    expect(stale.context.current_revision_id).toBe(created.revision.id)
  })

  it('edits evidence through new revisions only', async () => {
    const { api } = setup()
    const detail = await api.getCase(riverside.case.id)
    const base = detail.current_revision_id!
    const added = await api.addEvidence(riverside.case.id, {
      base_revision_id: base,
      item: {
        id: 'E-900',
        kind: 'document',
        label: 'Invented receipt',
        source: 'Fictional shop',
        excerpt: 'Receipt text.',
      },
    })
    expect(added.created).toBe(true)
    const records = await api.listEvidence(riverside.case.id, added.revision.id)
    expect(records.find((r) => r.evidence_id === 'E-900')?.change).toBe('added')
    const original = await api.listEvidence(riverside.case.id, base)
    expect(original.some((r) => r.evidence_id === 'E-900')).toBe(false)
  })

  it('replays a start with the same idempotency key and refuses key reuse', async () => {
    const { api } = setup()
    const body = { config: { profile: 'single-agent' as const } }
    const first = await api.startRun(riverside.case.id, body, 'key-1')
    expect(first.created).toBe(true)
    const again = await api.startRun(riverside.case.id, body, 'key-1')
    expect(again.replayed).toBe(true)
    expect(again.data.id).toBe(first.data.id)
    const conflict = await rejection(
      api.startRun(
        riverside.case.id,
        { config: { profile: 'judge-centric' } },
        'key-1',
      ),
    )
    expect(conflict.code).toBe('idempotency_conflict')
  })

  it('never contacts remote providers', async () => {
    const { api } = setup()
    const denied = await rejection(
      api.startRun(
        riverside.case.id,
        { config: { provider: 'openai', consent_remote_generation: true } },
        'key-remote',
      ),
    )
    expect(denied.status).toBe(403)
    expect(denied.code).toBe('execution_denied')
  })

  it('replays recorded events over time and confirms cancellation through events', async () => {
    const { api, advance } = setup()
    const started = await api.startRun(
      riverside.case.id,
      { config: { profile: 'judge-centric' } },
      'key-2',
    )
    advance(450)
    const partway = await api.getRun(started.data.id)
    expect(['queued', 'running']).toContain(partway.status)
    const cancel = await api.cancelRun(started.data.id)
    expect(['requested', 'cancelled']).toContain(cancel.outcome)
    advance(60_000)
    const page = await api.listEvents(started.data.id, 0, 500)
    const types = page.items.map((e) => e.type)
    expect(types).toContain('workflow.cancellation_requested')
    expect(types.at(-1)).toBe('workflow.cancelled')
    expect(page.terminal).toBe(true)
    // Sequences are contiguous from 1.
    expect(page.items.map((e) => e.sequence)).toEqual(
      page.items.map((_, i) => i + 1),
    )
    const final = await api.getRun(started.data.id)
    expect(final.status).toBe('cancelled')
  })

  it('streams persisted events as SSE and ends with the named end event', async () => {
    const { api, advance } = setup()
    const recorded = capturedRuns.find((r) => r.detail.status === 'completed')!
    advance(1)
    const response = await api.client.stream(
      `/runs/${recorded.detail.id}/stream`,
      { lastEventId: '3' },
    )
    const reader = response.body!.getReader()
    const parser = new SseParser()
    const decoder = new TextDecoder()
    const ids: string[] = []
    let ended = false
    while (!ended) {
      const { value, done } = await reader.read()
      if (done) break
      for (const message of parser.feed(
        decoder.decode(value, { stream: true }),
      )) {
        if (
          message.type === 'event' &&
          message.event === 'message' &&
          message.id
        )
          ids.push(message.id)
        if (message.type === 'event' && message.event === 'end') ended = true
      }
    }
    expect(ended).toBe(true)
    expect(ids[0]).toBe('4')
    expect(ids.at(-1)).toBe(String(recorded.events.length))
  })

  it('serves stored reports with their recorded hashes', async () => {
    const { api } = setup()
    const recorded = capturedRuns.find((r) => r.report)!
    const envelope = await api.getReport(recorded.detail.id)
    expect(envelope.report_sha256).toBe(recorded.report!.report_sha256)
    const file = await api.download(
      `/runs/${recorded.detail.id}/report.md`,
      'x.md',
    )
    expect(file.sha256).toBe(recorded.report!.markdown_sha256)
  })
})
