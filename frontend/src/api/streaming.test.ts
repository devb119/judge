import { describe, expect, it, vi } from 'vitest'
import { ApiError } from './errors'
import { backoffDelay, runEventStream, type StreamHandlers } from './streaming'

function sse(...chunks: string[]): Response {
  const encoder = new TextEncoder()
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk))
      controller.close()
    },
  })
  return new Response(body, {
    headers: { 'Content-Type': 'text/event-stream' },
  })
}

function handlers(overrides: Partial<StreamHandlers> = {}) {
  let last: string | null = null
  const messages: unknown[] = []
  const h: StreamHandlers = {
    onMessage: (data, id) => {
      messages.push(data)
      last = id
    },
    onEnd: vi.fn(),
    onServerError: vi.fn(),
    onHeartbeat: vi.fn(),
    onState: vi.fn(),
    lastEventId: () => last,
    ...overrides,
  }
  return { h, messages }
}

const noSleep = vi.fn(async () => undefined)

describe('runEventStream', () => {
  it('delivers messages and stops at the end event', async () => {
    const { h, messages } = handlers()
    const outcome = await runEventStream({
      signal: new AbortController().signal,
      handlers: h,
      sleep: noSleep,
      open: async () =>
        sse(
          'retry: 3000\n\n',
          'id: 1\ndata: {"sequence":1}\n\n: heartbeat\n\n',
          'event: end\ndata: {"status":"completed","last_sequence":1}\n\n',
        ),
    })
    expect(outcome).toEqual({ kind: 'ended' })
    expect(messages).toEqual([{ sequence: 1 }])
    expect(h.onHeartbeat).toHaveBeenCalled()
    expect(h.onEnd).toHaveBeenCalledWith({
      status: 'completed',
      last_sequence: 1,
    })
  })

  it('reconnects with Last-Event-ID after the connection drops', async () => {
    const { h } = handlers()
    const opened: (string | null)[] = []
    let call = 0
    const outcome = await runEventStream({
      signal: new AbortController().signal,
      handlers: h,
      sleep: noSleep,
      open: async (lastEventId) => {
        opened.push(lastEventId)
        call += 1
        return call === 1
          ? sse('id: 5\ndata: {"sequence":5}\n\n')
          : sse('event: end\ndata: {}\n\n')
      },
    })
    expect(outcome.kind).toBe('ended')
    expect(opened).toEqual([null, '5'])
    expect(h.onState).toHaveBeenCalledWith('reconnecting', 1)
  })

  it('stops immediately on access and not-found errors', async () => {
    const { h } = handlers()
    const open = vi.fn(async () => {
      throw new ApiError({
        status: 404,
        code: 'not_found',
        message: 'Run not found.',
      })
    })
    const outcome = await runEventStream({
      signal: new AbortController().signal,
      handlers: h,
      open,
      sleep: noSleep,
    })
    expect(outcome).toMatchObject({ kind: 'failed', fatal: true })
    expect(open).toHaveBeenCalledTimes(1)
  })

  it('gives up after repeated transient failures so the caller can poll', async () => {
    const { h } = handlers()
    const open = vi.fn(async () => {
      throw new TypeError('Failed to fetch')
    })
    const outcome = await runEventStream({
      signal: new AbortController().signal,
      handlers: h,
      open,
      sleep: noSleep,
      maxAttempts: 2,
    })
    expect(outcome).toMatchObject({ kind: 'failed', fatal: false })
    expect(open).toHaveBeenCalledTimes(3)
  })

  it('forwards named server errors and aborts cleanly', async () => {
    const controller = new AbortController()
    const { h } = handlers({
      onServerError: vi.fn(() => controller.abort()),
    })
    const outcome = await runEventStream({
      signal: controller.signal,
      handlers: h,
      sleep: noSleep,
      open: async () =>
        sse('event: error\ndata: {"code":"unavailable","retry":true}\n\n'),
    })
    expect(h.onServerError).toHaveBeenCalledWith({
      code: 'unavailable',
      retry: true,
    })
    expect(outcome.kind).toBe('aborted')
  })

  it('bounds exponential backoff', () => {
    expect(backoffDelay(1000, 1, 30_000)).toBe(1000)
    expect(backoffDelay(1000, 3, 30_000)).toBe(4000)
    expect(backoffDelay(1000, 10, 30_000)).toBe(30_000)
  })
})
