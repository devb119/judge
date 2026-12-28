import { useSyncExternalStore } from 'react'

/**
 * The execution token lives in this module's memory only: never in storage,
 * URLs, cookies or the bundle. Reloading the page forgets it.
 */
let token: string | null = null
const listeners = new Set<() => void>()

export function getExecutionToken(): string | null {
  return token
}

export function setExecutionToken(value: string | null) {
  const next = value && value.trim() ? value.trim() : null
  if (next === token) return
  token = next
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function useExecutionToken(): string | null {
  return useSyncExternalStore(subscribe, getExecutionToken, getExecutionToken)
}
