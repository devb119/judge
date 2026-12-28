/**
 * Ordered, deduplicated workflow events for one run.
 *
 * 1. Persisted history loads page by page from `/events`, so a refreshed
 *    page rebuilds from PostgreSQL rather than from memory.
 * 2. The SSE stream then resumes with Last-Event-ID set to the last applied
 *    sequence. The server replays anything emitted in between, so loading
 *    history and opening the stream cannot race.
 * 3. A sequence that skips ahead triggers a REST replay of the gap before
 *    the event is applied; repeated sequences are ignored (at-least-once).
 * 4. After repeated transport failures the store polls `/events` and says so.
 *
 * Stores are shared per (mode, run) with reference counting and a delayed
 * teardown, so React Strict Mode's mount/unmount/mount opens one connection.
 */
import type { JudgeApi } from '../../api/endpoints'
import type { ApiError } from '../../api/errors'
import { asApiError } from '../../api/errors'
import { runEventStream } from '../../api/streaming'
import type { RunStatus, WorkflowEvent } from '../../api/types'

export type ConnectionStatus =
  | 'connecting'
  | 'live'
  | 'reconnecting'
  | 'polling'
  | 'disconnected'
  | 'finished'

export type RunEventsSnapshot = {
  runId: string
  events: readonly WorkflowEvent[]
  lastSequence: number
  status: ConnectionStatus
  historyLoaded: boolean
  runStatus: RunStatus | null
  terminal: boolean
  error: ApiError | null
  serverWarning: string | null
  reconnectAttempt: number
  /** Events recovered over REST after a detected sequence gap. */
  gapsRecovered: number
}

export type StoreOptions = {
  pageSize?: number
  pollMs?: number
  teardownMs?: number
  maxAttempts?: number
  initialRetryMs?: number
  notifyMs?: number
}

const TERMINAL: ReadonlySet<string> = new Set([
  'completed',
  'completed_with_limitations',
  'partial',
  'failed',
  'cancelled',
  'budget_exhausted',
  'interrupted',
])

export function isTerminalStatus(status: string | null | undefined): boolean {
  return status != null && TERMINAL.has(status)
}

function isWorkflowEvent(value: unknown): value is WorkflowEvent {
  if (typeof value !== 'object' || value === null) return false
  const v = value as Record<string, unknown>
  return (
    typeof v.event_id === 'string' &&
    typeof v.run_id === 'string' &&
    typeof v.sequence === 'number' &&
    typeof v.type === 'string'
  )
}

export class RunEventStore {
  readonly runId: string
  private readonly api: JudgeApi
  private readonly options: Required<StoreOptions>
  private events: WorkflowEvent[] = []
  private ids = new Set<string>()
  private snapshot: RunEventsSnapshot
  private listeners = new Set<() => void>()
  private controller: AbortController | null = null
  private queue: Promise<void> = Promise.resolve()
  private notifyTimer: ReturnType<typeof setTimeout> | null = null
  private pollTimer: ReturnType<typeof setTimeout> | null = null
  private eventListeners = new Set<(events: WorkflowEvent[]) => void>()
  private pendingNew: WorkflowEvent[] = []
  refs = 0
  teardownTimer: ReturnType<typeof setTimeout> | null = null

  constructor(runId: string, api: JudgeApi, options: StoreOptions = {}) {
    this.runId = runId
    this.api = api
    this.options = {
      pageSize: options.pageSize ?? 500,
      pollMs: options.pollMs ?? 3000,
      teardownMs: options.teardownMs ?? 1000,
      maxAttempts: options.maxAttempts ?? 6,
      initialRetryMs: options.initialRetryMs ?? 3000,
      notifyMs: options.notifyMs ?? 60,
    }
    this.snapshot = {
      runId,
      events: [],
      lastSequence: 0,
      status: 'connecting',
      historyLoaded: false,
      runStatus: null,
      terminal: false,
      error: null,
      serverWarning: null,
      reconnectAttempt: 0,
      gapsRecovered: 0,
    }
  }

  get teardownDelay(): number {
    return this.options.teardownMs
  }

  getSnapshot = (): RunEventsSnapshot => this.snapshot

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  /** Receive newly applied events in batches (for cache invalidation). */
  onEvents(listener: (events: WorkflowEvent[]) => void): () => void {
    this.eventListeners.add(listener)
    return () => this.eventListeners.delete(listener)
  }

  private update(patch: Partial<RunEventsSnapshot>, immediate = false) {
    this.snapshot = {
      ...this.snapshot,
      ...patch,
      events: this.events.slice(),
      lastSequence: this.lastSequence,
    }
    if (immediate) return this.flush()
    if (this.notifyTimer) return
    this.notifyTimer = setTimeout(() => this.flush(), this.options.notifyMs)
  }

  private flush() {
    if (this.notifyTimer) clearTimeout(this.notifyTimer)
    this.notifyTimer = null
    const fresh = this.pendingNew
    this.pendingNew = []
    for (const listener of this.listeners) listener()
    if (fresh.length)
      for (const listener of this.eventListeners) listener(fresh)
  }

  get lastSequence(): number {
    return this.events.length ? this.events[this.events.length - 1].sequence : 0
  }

  /** Apply events in order; returns false if a gap remains. */
  private apply(incoming: WorkflowEvent[]): boolean {
    const sorted = incoming
      .filter((e) => e.run_id === this.runId)
      .sort((a, b) => a.sequence - b.sequence)
    for (const event of sorted) {
      if (event.sequence <= this.lastSequence || this.ids.has(event.event_id)) {
        continue
      }
      if (event.sequence !== this.lastSequence + 1) return false
      this.events.push(event)
      this.ids.add(event.event_id)
      this.pendingNew.push(event)
    }
    return true
  }

  private async loadAfter(signal: AbortSignal): Promise<{
    terminal: boolean
    runStatus: RunStatus
  }> {
    let after = this.lastSequence
    for (;;) {
      const page = await this.api.listEvents(
        this.runId,
        after,
        this.options.pageSize,
        signal,
      )
      this.apply(page.items)
      after = page.next_after
      if (!page.has_more) {
        return { terminal: page.terminal, runStatus: page.run_status }
      }
    }
  }

  start() {
    if (this.controller) return
    const controller = new AbortController()
    this.controller = controller
    void this.run(controller.signal)
  }

  stop() {
    this.controller?.abort()
    this.controller = null
    if (this.pollTimer) clearTimeout(this.pollTimer)
    this.pollTimer = null
    if (this.notifyTimer) clearTimeout(this.notifyTimer)
    this.notifyTimer = null
  }

  /** Re-open after a disconnect (user action). */
  retry() {
    this.stop()
    this.update({ error: null, status: 'connecting' }, true)
    this.start()
  }

  private async run(signal: AbortSignal) {
    try {
      const history = await this.loadAfter(signal)
      if (signal.aborted) return
      this.update(
        {
          historyLoaded: true,
          runStatus: history.runStatus,
          terminal: history.terminal,
          status: history.terminal ? 'finished' : 'connecting',
          error: null,
        },
        true,
      )
      if (history.terminal) return
    } catch (cause) {
      if (signal.aborted) return
      this.update(
        {
          status: 'disconnected',
          error: asApiError(cause),
          historyLoaded: true,
        },
        true,
      )
      return
    }

    const outcome = await runEventStream({
      signal,
      maxAttempts: this.options.maxAttempts,
      initialRetryMs: this.options.initialRetryMs,
      open: (lastEventId, s) =>
        this.api.client.stream(
          `/runs/${encodeURIComponent(this.runId)}/stream`,
          {
            signal: s,
            lastEventId,
          },
        ),
      handlers: {
        lastEventId: () => String(this.lastSequence),
        onState: (state, attempt) =>
          this.update({ status: state, reconnectAttempt: attempt }),
        onHeartbeat: () => undefined,
        onServerError: (payload) =>
          this.update({
            serverWarning:
              payload.code === 'unavailable'
                ? 'The server cannot reach the database; it keeps retrying.'
                : `The server reported a stream error (${payload.code ?? 'unknown'}).`,
          }),
        onMessage: (data) => {
          if (!isWorkflowEvent(data)) return
          this.enqueue(signal, data)
        },
        onEnd: (payload) => {
          this.queue = this.queue.then(async () => {
            if (
              typeof payload.last_sequence === 'number' &&
              payload.last_sequence > this.lastSequence
            ) {
              await this.recover(signal)
            }
            this.update(
              {
                status: 'finished',
                terminal: true,
                runStatus:
                  (payload.status as RunStatus) ?? this.snapshot.runStatus,
                serverWarning: null,
              },
              true,
            )
          })
        },
      },
    })
    await this.queue
    if (outcome.kind === 'failed' && !signal.aborted) {
      if (outcome.fatal) {
        this.update({ status: 'disconnected', error: outcome.error }, true)
      } else {
        this.update({ status: 'polling', error: outcome.error }, true)
        this.poll(signal)
      }
    }
  }

  private enqueue(signal: AbortSignal, event: WorkflowEvent) {
    this.queue = this.queue.then(async () => {
      if (signal.aborted) return
      if (this.apply([event])) {
        this.update({ serverWarning: null })
        return
      }
      // A sequence gap: replay persisted events, then apply this one.
      await this.recover(signal)
      this.apply([event])
      this.update({ gapsRecovered: this.snapshot.gapsRecovered + 1 })
    })
  }

  private async recover(signal: AbortSignal) {
    try {
      const result = await this.loadAfter(signal)
      this.update({ runStatus: result.runStatus })
    } catch (cause) {
      if (!signal.aborted) this.update({ error: asApiError(cause) })
    }
  }

  private poll(signal: AbortSignal) {
    const tick = async () => {
      if (signal.aborted) return
      try {
        const result = await this.loadAfter(signal)
        this.update({ runStatus: result.runStatus, error: null })
        if (result.terminal) {
          this.update({ status: 'finished', terminal: true }, true)
          return
        }
      } catch (cause) {
        if (signal.aborted) return
        this.update({ error: asApiError(cause) })
      }
      this.pollTimer = setTimeout(() => void tick(), this.options.pollMs)
    }
    this.pollTimer = setTimeout(() => void tick(), this.options.pollMs)
  }
}

const registry = new Map<string, RunEventStore>()

export function acquireRunEvents(
  key: string,
  runId: string,
  api: JudgeApi,
  options?: StoreOptions,
): RunEventStore {
  let store = registry.get(key)
  if (!store) {
    store = new RunEventStore(runId, api, options)
    registry.set(key, store)
  }
  if (store.teardownTimer) {
    clearTimeout(store.teardownTimer)
    store.teardownTimer = null
  }
  store.refs += 1
  store.start()
  return store
}

export function releaseRunEvents(key: string) {
  const store = registry.get(key)
  if (!store) return
  store.refs = Math.max(0, store.refs - 1)
  if (store.refs > 0 || store.teardownTimer) return
  store.teardownTimer = setTimeout(() => {
    store.teardownTimer = null
    if (store.refs === 0) {
      store.stop()
      registry.delete(key)
    }
  }, store.teardownDelay)
}

/** For tests: drop every store immediately. */
export function resetRunEventRegistry() {
  for (const store of registry.values()) store.stop()
  registry.clear()
}

export function peekRunEvents(key: string): RunEventStore | undefined {
  return registry.get(key)
}
