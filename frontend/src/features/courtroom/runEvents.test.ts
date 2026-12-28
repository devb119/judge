import { describe, expect, it, vi } from 'vitest'
import type { JudgeApi } from '../../api/endpoints'
import type { EventPage, WorkflowEvent } from '../../api/types'
import {
  acquireRunEvents,
  peekRunEvents,
  releaseRunEvents,
  RunEventStore,
} from './runEvents'

const RUN = 'run-1'

function ev(sequence: number, type = 'stage.started'): WorkflowEvent {
  return {
    event_id: `event-${sequence}`,
    run_id: RUN,
    sequence,
    timestamp: new Date(2026, 0, 1, 0, 0, sequence).toISOString(),
    type,
    stage: 'case_preparation',
    role: null,
    round: null,
    record_ids: [],
    data: {},
  }
}

function sseFrames(
  events: WorkflowEvent[],
  end?: { status: string; last_sequence: number },
) {
  const lines = events.map(
    (e) => `id: ${e.sequence}\ndata: ${JSON.stringify(e)}\n\n`,
  )
  if (end) lines.push(`event: end\ndata: ${JSON.stringify(end)}\n\n`)
  const encoder = new TextEncoder()
  return new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        for (const line of lines) controller.enqueue(encoder.encode(line))
        controller.close()
      },
    }),
  )
}

type Persisted = {
  events: WorkflowEvent[]
  terminal: boolean
  status: EventPage['run_status']
}

function fakeApi(
  persisted: Persisted,
  stream: (lastEventId: string | null) => Promise<Response>,
) {
  const listEvents = vi.fn(
    async (_run: string, after: number, limit: number): Promise<EventPage> => {
      const items = persisted.events
        .filter((e) => e.sequence > after)
        .slice(0, limit)
      const next = items.length ? items[items.length - 1].sequence : after
      return {
        run_id: RUN,
        items,
        next_after: next,
        has_more: persisted.events.some((e) => e.sequence > next),
        run_status: persisted.status,
        terminal: persisted.terminal,
      } as EventPage
    },
  )
  const streamFn = vi.fn(
    (_path: string, options: { lastEventId?: string | null }) =>
      stream(options.lastEventId ?? null),
  )
  const api = {
    listEvents,
    client: { stream: streamFn },
  } as unknown as JudgeApi
  return { api, listEvents, stream: streamFn }
}

async function until(store: RunEventStore, predicate: () => boolean) {
  await vi.waitFor(() => {
    if (!predicate())
      throw new Error(`waiting; status ${store.getSnapshot().status}`)
  })
}

const fast = { notifyMs: 1, initialRetryMs: 1, pollMs: 5, teardownMs: 20 }

describe('RunEventStore', () => {
  it('rebuilds a finished run from persisted history without opening a stream', async () => {
    const { api, stream, listEvents } = fakeApi(
      {
        events: [1, 2, 3].map((n) => ev(n)),
        terminal: true,
        status: 'completed',
      },
      async () => sseFrames([]),
    )
    const store = new RunEventStore(RUN, api, { ...fast, pageSize: 2 })
    store.start()
    await until(store, () => store.getSnapshot().status === 'finished')
    expect(store.getSnapshot().events.map((e) => e.sequence)).toEqual([1, 2, 3])
    expect(listEvents).toHaveBeenCalledTimes(2) // paged
    expect(stream).not.toHaveBeenCalled()
    store.stop()
  })

  it('resumes the stream after history, ignores duplicates and recovers gaps', async () => {
    const persisted: Persisted = {
      events: [ev(1), ev(2)],
      terminal: false,
      status: 'running',
    }
    const { api, stream, listEvents } = fakeApi(
      persisted,
      async (lastEventId) => {
        expect(lastEventId).toBe('2')
        // Event 3 is persisted but missing from the stream (a gap); 2 repeats.
        persisted.events.push(ev(3), ev(4), ev(5, 'workflow.completed'))
        persisted.terminal = true
        persisted.status = 'completed'
        return sseFrames([ev(2), ev(4), ev(4), ev(5, 'workflow.completed')], {
          status: 'completed',
          last_sequence: 5,
        })
      },
    )
    const store = new RunEventStore(RUN, api, fast)
    const batches: number[][] = []
    store.onEvents((events) => batches.push(events.map((e) => e.sequence)))
    store.start()
    await until(store, () => store.getSnapshot().status === 'finished')
    const snapshot = store.getSnapshot()
    expect(snapshot.events.map((e) => e.sequence)).toEqual([1, 2, 3, 4, 5])
    expect(snapshot.gapsRecovered).toBe(1)
    expect(snapshot.terminal).toBe(true)
    expect(snapshot.runStatus).toBe('completed')
    expect(stream).toHaveBeenCalledTimes(1)
    expect(listEvents.mock.calls.length).toBeGreaterThanOrEqual(2)
    expect(batches.flat()).toEqual([1, 2, 3, 4, 5])
    store.stop()
  })

  it('falls back to polling persisted events when the stream keeps failing', async () => {
    const persisted: Persisted = {
      events: [ev(1)],
      terminal: false,
      status: 'running',
    }
    const { api } = fakeApi(persisted, async () => {
      throw new TypeError('Failed to fetch')
    })
    const store = new RunEventStore(RUN, api, { ...fast, maxAttempts: 1 })
    store.start()
    await until(store, () => store.getSnapshot().status === 'polling')
    persisted.events.push(ev(2, 'workflow.completed'))
    persisted.terminal = true
    await until(store, () => store.getSnapshot().status === 'finished')
    expect(store.getSnapshot().events.map((e) => e.sequence)).toEqual([1, 2])
    store.stop()
  })

  it('reports a fatal stream error as disconnected', async () => {
    const { api } = fakeApi(
      { events: [], terminal: false, status: 'queued' },
      async () => {
        throw Object.assign(new Error('x'), { name: 'ApiError' })
      },
    )
    const notFound = {
      ...api,
      client: {
        stream: async () =>
          Promise.reject(
            new (await import('../../api/errors')).ApiError({
              status: 404,
              code: 'not_found',
              message: 'Run not found.',
            }),
          ),
      },
    } as unknown as JudgeApi
    const store = new RunEventStore(RUN, notFound, fast)
    store.start()
    await until(store, () => store.getSnapshot().status === 'disconnected')
    expect(store.getSnapshot().error?.code).toBe('not_found')
    store.stop()
  })
})

describe('run event registry', () => {
  it('shares one store across Strict Mode remounts and tears down after release', async () => {
    const { api, listEvents } = fakeApi(
      { events: [ev(1)], terminal: true, status: 'completed' },
      async () => sseFrames([]),
    )
    const first = acquireRunEvents('demo:run-1', RUN, api, fast)
    releaseRunEvents('demo:run-1') // Strict Mode unmount
    const second = acquireRunEvents('demo:run-1', RUN, api, fast) // remount
    expect(second).toBe(first)
    await until(second, () => second.getSnapshot().status === 'finished')
    expect(listEvents).toHaveBeenCalledTimes(1)
    releaseRunEvents('demo:run-1')
    expect(peekRunEvents('demo:run-1')).toBe(first)
    await vi.waitFor(() => expect(peekRunEvents('demo:run-1')).toBeUndefined())
  })

  it('keeps separate stores per mode and run', () => {
    const { api } = fakeApi(
      { events: [], terminal: true, status: 'completed' },
      async () => sseFrames([]),
    )
    const a = acquireRunEvents('demo:run-1', RUN, api, fast)
    const b = acquireRunEvents('connected:run-1', RUN, api, fast)
    expect(a).not.toBe(b)
  })
})
