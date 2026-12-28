import { QueryClient } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router'
import type { FetchLike } from '../api/client'
import { ApiClient } from '../api/client'
import { createApi } from '../api/endpoints'
import { ModeProvider, type DataMode } from '../app/mode'
import { routes } from '../app/router'
import { DemoBackend } from '../mocks/demoBackend'

export function testQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: 0 },
      mutations: { retry: false },
    },
  })
}

/** A fresh in-memory demo backend with fast replay and no storage. */
export function demoBackend(pace = 5) {
  const backend = new DemoBackend({ storage: null, pace, heartbeatMs: 50 })
  const api = createApi(new ApiClient({ fetch: backend.fetch }))
  return { backend, api }
}

export function renderApp(
  path: string,
  { mode = 'demo', fetchImpl }: { mode?: DataMode; fetchImpl: FetchLike },
) {
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  const user = userEvent.setup()
  const view = render(
    <ModeProvider
      mode={mode}
      fetchImpl={fetchImpl}
      queryClient={testQueryClient()}
    >
      <RouterProvider router={router} />
    </ModeProvider>,
  )
  return { ...view, router, user }
}
