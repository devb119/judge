/**
 * Fetch-based SSE transport for the Phase 7 run stream.
 *
 * Native EventSource cannot send the execution token header, so this client
 * uses fetch with an AbortController, parses frames incrementally, resumes
 * with Last-Event-ID, honours the server's retry interval with bounded
 * exponential backoff, and stops on the named `end` event. Tokens are sent
 * as headers only, never in the URL.
 */
import { ApiError, asApiError } from './errors'
import { SseParser } from './sse'

export type EndPayload = {
  run_id?: string
  status?: string
  last_sequence?: number
}

export type ServerErrorPayload = { code?: string; retry?: boolean }

export type TransportState = 'connecting' | 'live' | 'reconnecting'

export type StreamHandlers = {
  /** Unnamed messages: the WorkflowEvent JSON with its SSE id. */
  onMessage(data: unknown, id: string | null): void
  onEnd(payload: EndPayload): void
  onServerError(payload: ServerErrorPayload): void
  onHeartbeat?(): void
  onState(state: TransportState, attempt: number): void
  /** The last sequence the consumer has applied, for Last-Event-ID. */
  lastEventId(): string | null
}

export type StreamOptions = {
  open(lastEventId: string | null, signal: AbortSignal): Promise<Response>
  handlers: StreamHandlers
  signal: AbortSignal
  /** Consecutive failed connections before giving up (then poll). */
  maxAttempts?: number
  initialRetryMs?: number
  maxRetryMs?: number
  sleep?(ms: number, signal: AbortSignal): Promise<void>
}

export type StreamOutcome =
  | { kind: 'ended' }
  | { kind: 'aborted' }
  | { kind: 'failed'; error: ApiError; fatal: boolean }

export const DEFAULT_RETRY_MS = 3000

export function backoffDelay(
  retryMs: number,
  attempt: number,
  maxMs: number,
): number {
  return Math.min(maxMs, retryMs * 2 ** Math.max(0, attempt - 1))
}

function abortableSleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) return resolve()
    const timer = setTimeout(done, ms)
    signal.addEventListener('abort', done, { once: true })
    function done() {
      clearTimeout(timer)
      signal.removeEventListener('abort', done)
      resolve()
    }
  })
}

/** Errors that reconnecting cannot fix: access, missing run, bad request. */
function fatal(error: ApiError): boolean {
  return (
    error.kind === 'access' ||
    error.kind === 'not_found' ||
    error.kind === 'validation'
  )
}

export async function runEventStream(
  options: StreamOptions,
): Promise<StreamOutcome> {
  const {
    open,
    handlers,
    signal,
    maxAttempts = 6,
    maxRetryMs = 30_000,
    sleep = abortableSleep,
  } = options
  let retryMs = options.initialRetryMs ?? DEFAULT_RETRY_MS
  let failures = 0
  let lastError: ApiError

  while (!signal.aborted) {
    handlers.onState(failures === 0 ? 'connecting' : 'reconnecting', failures)
    let ended = false
    try {
      const response = await open(handlers.lastEventId(), signal)
      if (!response.body) {
        return {
          kind: 'failed',
          error: new ApiError({
            status: 0,
            code: 'stream_unsupported',
            message: 'This browser cannot read streaming responses.',
            kind: 'unexpected',
          }),
          fatal: true,
        }
      }
      handlers.onState('live', failures)
      failures = 0
      const reader = response.body.getReader()
      const decoder = new TextDecoder('utf-8')
      const parser = new SseParser()
      const abort = () => void reader.cancel().catch(() => undefined)
      signal.addEventListener('abort', abort, { once: true })
      try {
        while (!ended) {
          const { value, done } = await reader.read()
          if (done) break
          const text = decoder.decode(value, { stream: true })
          for (const message of parser.feed(text)) {
            if (message.type === 'retry') {
              retryMs = message.ms
            } else if (message.type === 'comment') {
              handlers.onHeartbeat?.()
            } else if (message.event === 'message') {
              let data: unknown
              try {
                data = JSON.parse(message.data)
              } catch {
                continue
              }
              handlers.onMessage(data, message.id)
            } else if (message.event === 'end') {
              let payload: EndPayload = {}
              try {
                payload = JSON.parse(message.data) as EndPayload
              } catch {
                payload = {}
              }
              ended = true
              handlers.onEnd(payload)
              break
            } else if (message.event === 'error') {
              let payload: ServerErrorPayload = {}
              try {
                payload = JSON.parse(message.data) as ServerErrorPayload
              } catch {
                payload = {}
              }
              handlers.onServerError(payload)
            }
          }
        }
      } finally {
        signal.removeEventListener('abort', abort)
        if (ended) void reader.cancel().catch(() => undefined)
      }
      if (ended) return { kind: 'ended' }
      if (signal.aborted) return { kind: 'aborted' }
      // The connection closed without `end`: reconnect and resume.
      lastError = new ApiError({
        status: 0,
        code: 'stream_closed',
        message: 'The event stream closed before the run finished.',
        kind: 'network',
      })
    } catch (cause) {
      if (signal.aborted) return { kind: 'aborted' }
      const error = asApiError(cause)
      if (error.kind === 'aborted') return { kind: 'aborted' }
      if (fatal(error)) return { kind: 'failed', error, fatal: true }
      lastError = error
    }
    failures += 1
    if (failures > maxAttempts) {
      return {
        kind: 'failed',
        error: lastError,
        fatal: false,
      }
    }
    handlers.onState('reconnecting', failures)
    await sleep(backoffDelay(retryMs, failures, maxRetryMs), signal)
  }
  return { kind: 'aborted' }
}
