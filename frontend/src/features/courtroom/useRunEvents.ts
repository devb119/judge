import { useCallback, useEffect, useSyncExternalStore } from 'react'
import type { WorkflowEvent } from '../../api/types'
import { useMode } from '../../app/mode'
import {
  acquireRunEvents,
  peekRunEvents,
  releaseRunEvents,
  type RunEventsSnapshot,
  type RunEventStore,
} from './runEvents'

const IDLE: RunEventsSnapshot = {
  runId: '',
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

/**
 * Subscribe to one run's ordered event history and live stream.
 *
 * Subscribing acquires the shared store for (mode, run) and unsubscribing
 * releases it. Stores tear down after a short delay, so Strict Mode's
 * subscribe/unsubscribe/subscribe and several panels on one page share one
 * connection, while switching runs releases the previous one.
 */
export function useRunEvents(runId: string | undefined): {
  snapshot: RunEventsSnapshot
  store: RunEventStore | null
} {
  const { mode, api } = useMode()
  const key = runId ? `${mode}:${runId}` : null

  const subscribe = useCallback(
    (listener: () => void) => {
      if (!key || !runId) return () => {}
      const store = acquireRunEvents(key, runId, api)
      const unsubscribe = store.subscribe(listener)
      // The store may have been created by this call: report its snapshot.
      listener()
      return () => {
        unsubscribe()
        releaseRunEvents(key)
      }
    },
    [key, runId, api],
  )
  const getSnapshot = useCallback(
    () => (key ? (peekRunEvents(key)?.getSnapshot() ?? IDLE) : IDLE),
    [key],
  )
  const snapshot = useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
  const store = key && snapshot !== IDLE ? (peekRunEvents(key) ?? null) : null
  return { snapshot, store }
}

/** Call `listener` with each batch of newly applied events. */
export function useNewEvents(
  store: RunEventStore | null,
  listener: (events: WorkflowEvent[]) => void,
) {
  useEffect(() => {
    if (!store) return
    return store.onEvents(listener)
  }, [store, listener])
}
