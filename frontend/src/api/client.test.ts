import { describe, expect, it, vi } from 'vitest'
import { ApiClient, TOKEN_HEADER } from './client'
import { createApi } from './endpoints'
import { ApiError } from './errors'

function recorder(
  response: () => Response = () => Response.json({ ok: true }),
) {
  const calls: { url: string; init: RequestInit }[] = []
  const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), init: init ?? {} })
    return response()
  })
  return { fetch, calls }
}

const headersOf = (init: RequestInit) => init.headers as Record<string, string>

describe('ApiClient', () => {
  it('sends the execution token as a header only, never in the URL', async () => {
    const { fetch, calls } = recorder()
    const client = new ApiClient({
      baseUrl: '/api/v1/',
      fetch,
      getToken: () => 'tok-123',
    })
    await client.get('/runs', {
      query: { status: 'running', empty: '', none: null },
    })
    expect(calls[0].url).toBe('/api/v1/runs?status=running')
    expect(calls[0].url).not.toContain('tok-123')
    expect(headersOf(calls[0].init)[TOKEN_HEADER]).toBe('tok-123')
    expect(calls[0].init.cache).toBe('no-store')
  })

  it('omits the token header when no token is held', async () => {
    const { fetch, calls } = recorder()
    await new ApiClient({ fetch }).get('/health')
    expect(headersOf(calls[0].init)[TOKEN_HEADER]).toBeUndefined()
  })

  it('sends JSON bodies and idempotency keys', async () => {
    const { fetch, calls } = recorder(() =>
      Response.json({ id: 'r1' }, { status: 202 }),
    )
    const api = createApi(new ApiClient({ fetch }))
    const result = await api.startRun(
      'case-1',
      { config: { profile: 'single-agent' } },
      'key-1',
    )
    const headers = headersOf(calls[0].init)
    expect(calls[0].init.method).toBe('POST')
    expect(headers['Idempotency-Key']).toBe('key-1')
    expect(headers['Content-Type']).toBe('application/json')
    expect(JSON.parse(String(calls[0].init.body))).toEqual({
      config: { profile: 'single-agent' },
    })
    expect(result).toEqual({
      data: { id: 'r1' },
      created: true,
      replayed: false,
    })
  })

  it('reports idempotent replays', async () => {
    const { fetch } = recorder(
      () =>
        new Response(JSON.stringify({ id: 'r1' }), {
          status: 200,
          headers: {
            'Content-Type': 'application/json',
            'Idempotent-Replayed': 'true',
          },
        }),
    )
    const result = await createApi(new ApiClient({ fetch })).startRun(
      'c',
      {},
      'k',
    )
    expect(result.created).toBe(false)
    expect(result.replayed).toBe(true)
  })

  it('maps HTTP errors and network failures to ApiError', async () => {
    const failing = new ApiClient({
      fetch: async () =>
        Response.json({ detail: 'Gone.', code: 'not_found' }, { status: 404 }),
    })
    await expect(failing.get('/runs/x')).rejects.toMatchObject({
      kind: 'not_found',
      code: 'not_found',
    })
    const offline = new ApiClient({
      fetch: async () => {
        throw new TypeError('Failed to fetch')
      },
    })
    const error = await offline.get('/health').catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).kind).toBe('network')
  })

  it('times out slow requests', async () => {
    const client = new ApiClient({
      fetch: (_input, init) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () =>
            reject(init.signal?.reason),
          )
        }),
    })
    await expect(client.get('/slow', { timeoutMs: 20 })).rejects.toMatchObject({
      kind: 'timeout',
    })
  })

  it('downloads files with the server filename and report hash', async () => {
    const { fetch, calls } = recorder(
      () =>
        new Response('# Report', {
          headers: {
            'Content-Disposition': 'attachment; filename="run-1-report.md"',
            'X-Report-SHA256': 'abc',
            'Content-Type': 'text/markdown',
          },
        }),
    )
    const file = await new ApiClient({ fetch, getToken: () => 't' }).download(
      '/runs/1/report.md',
      'fallback.md',
    )
    expect(file.filename).toBe('run-1-report.md')
    expect(file.sha256).toBe('abc')
    expect(await file.blob.text()).toBe('# Report')
    expect(headersOf(calls[0].init)[TOKEN_HEADER]).toBe('t')
  })

  it('opens streams with Last-Event-ID and no timeout', async () => {
    const { fetch, calls } = recorder(
      () =>
        new Response('', { headers: { 'Content-Type': 'text/event-stream' } }),
    )
    await new ApiClient({ fetch }).stream('/runs/1/stream', {
      lastEventId: '42',
    })
    const headers = headersOf(calls[0].init)
    expect(headers['Last-Event-ID']).toBe('42')
    expect(headers.Accept).toBe('text/event-stream')
    expect(calls[0].url).toBe('/api/v1/runs/1/stream')
  })
})
