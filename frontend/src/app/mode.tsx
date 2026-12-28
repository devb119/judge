/* eslint-disable react-refresh/only-export-components */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import { ApiClient, type FetchLike } from '../api/client'
import { createApi, type JudgeApi } from '../api/endpoints'
import { ApiError } from '../api/errors'
import { getExecutionToken } from '../lib/token'

/**
 * Connected Mode talks to the FastAPI backend. Demo Mode is chosen explicitly
 * and served by an in-browser adapter over recorded fixtures. The app never
 * switches from connected to demo on its own, and each mode gets a separate
 * query cache so records never mix.
 */
export type DataMode = 'connected' | 'demo'

const STORAGE_KEY = 'judge.mode'

export function initialMode(): DataMode {
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY)
    if (stored === 'connected' || stored === 'demo') return stored
  } catch {
    // Storage may be unavailable; fall back to the build default.
  }
  return import.meta.env.MODE === 'demo' ? 'demo' : 'connected'
}

type ModeValue = {
  mode: DataMode
  setMode(mode: DataMode): void
  api: JudgeApi
}

const ModeContext = createContext<ModeValue | null>(null)

export function useMode(): ModeValue {
  const value = useContext(ModeContext)
  if (!value) throw new Error('useMode outside ModeProvider')
  return value
}

export function useApi(): JudgeApi {
  return useMode().api
}

export function newQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 10_000,
        refetchOnWindowFocus: false,
        retry: (failures, error) =>
          failures < 2 &&
          error instanceof ApiError &&
          (error.kind === 'network' || error.kind === 'timeout'),
      },
      mutations: { retry: false },
    },
  })
}

export function ModeProvider({
  children,
  mode: forcedMode,
  fetchImpl,
  queryClient,
}: {
  children: ReactNode
  /** Tests inject a mode and fetch implementation. */
  mode?: DataMode
  fetchImpl?: FetchLike
  queryClient?: QueryClient
}) {
  const [mode, setModeState] = useState<DataMode>(forcedMode ?? initialMode)
  const [demoFetch, setDemoFetch] = useState<FetchLike | null>(null)

  useEffect(() => {
    if (mode !== 'demo' || fetchImpl || demoFetch) return
    let cancelled = false
    void import('../mocks/demoBackend').then((module) => {
      if (!cancelled) setDemoFetch(() => module.demoFetch)
    })
    return () => {
      cancelled = true
    }
  }, [mode, fetchImpl, demoFetch])

  const setMode = useCallback((next: DataMode) => {
    try {
      window.localStorage.setItem(STORAGE_KEY, next)
    } catch {
      // Ignore unavailable storage; the choice still applies to this tab.
    }
    setModeState(next)
  }, [])

  const api = useMemo(() => {
    const base = import.meta.env.VITE_API_BASE_URL
    const impl: FetchLike | undefined =
      fetchImpl ?? (mode === 'demo' ? (demoFetch ?? undefined) : undefined)
    return createApi(
      new ApiClient({
        baseUrl: mode === 'demo' ? '/api/v1' : base,
        fetch: impl,
        getToken: getExecutionToken,
      }),
    )
  }, [mode, fetchImpl, demoFetch])

  // A fresh cache per mode: demo and connected records never share entries.
  const client = useMemo(
    () => queryClient ?? newQueryClient(),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [mode, queryClient],
  )

  const value = useMemo(() => ({ mode, setMode, api }), [mode, setMode, api])

  if (mode === 'demo' && !fetchImpl && !demoFetch) {
    return (
      <p role="status" className="p-8 text-sm text-muted">
        Loading Demo Mode fixtures…
      </p>
    )
  }

  return (
    <ModeContext.Provider value={value}>
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    </ModeContext.Provider>
  )
}
