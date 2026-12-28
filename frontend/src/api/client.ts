import { ApiError, errorFromResponse, networkError } from './errors'

export const TOKEN_HEADER = 'X-Judge-Execution-Token'
export const DEFAULT_TIMEOUT_MS = 15_000

export type FetchLike = (
  input: RequestInfo | URL,
  init?: RequestInit,
) => Promise<Response>

export type QueryValue = string | number | boolean | null | undefined
export type Query = Record<string, QueryValue | QueryValue[]>

export type RequestOptions = {
  query?: Query
  body?: unknown
  headers?: Record<string, string>
  idempotencyKey?: string
  signal?: AbortSignal
  /** Milliseconds; `null` disables the timeout (event streams). */
  timeoutMs?: number | null
  accept?: string
}

export type JsonResult<T> = { data: T; status: number; headers: Headers }

export type Download = {
  blob: Blob
  filename: string
  contentType: string
  sha256: string | null
}

export type ClientOptions = {
  baseUrl?: string
  fetch?: FetchLike
  /** Read on every request; the token lives in memory only. */
  getToken?: () => string | null
}

export function resolveBaseUrl(value: string | undefined): string {
  return (value || '/api/v1').replace(/\/+$/, '')
}

function queryString(query: Query | undefined): string {
  if (!query) return ''
  const params = new URLSearchParams()
  for (const [key, raw] of Object.entries(query)) {
    const values = Array.isArray(raw) ? raw : [raw]
    for (const value of values) {
      if (value === undefined || value === null || value === '') continue
      params.append(key, String(value))
    }
  }
  const text = params.toString()
  return text ? `?${text}` : ''
}

function filenameFrom(header: string | null, fallback: string): string {
  if (!header) return fallback
  const star = /filename\*=UTF-8''([^;]+)/i.exec(header)
  if (star) {
    try {
      return decodeURIComponent(star[1])
    } catch {
      return fallback
    }
  }
  const plain = /filename="?([^";]+)"?/i.exec(header)
  return plain ? plain[1] : fallback
}

/**
 * Typed access to the JUDGE API. Connected and Demo Mode share this client;
 * only the fetch implementation differs, so requests are built identically.
 */
export class ApiClient {
  readonly baseUrl: string
  private readonly fetchImpl: FetchLike
  private readonly getToken: () => string | null

  constructor(options: ClientOptions = {}) {
    this.baseUrl = resolveBaseUrl(options.baseUrl)
    this.fetchImpl = options.fetch ?? ((input, init) => fetch(input, init))
    this.getToken = options.getToken ?? (() => null)
  }

  url(path: string, query?: Query): string {
    const clean = path.startsWith('/') ? path : `/${path}`
    return `${this.baseUrl}${clean}${queryString(query)}`
  }

  headers(extra: Record<string, string> = {}): Record<string, string> {
    const token = this.getToken()
    return token ? { ...extra, [TOKEN_HEADER]: token } : { ...extra }
  }

  /** Low-level request returning the raw response after error mapping. */
  async send(
    method: string,
    path: string,
    options: RequestOptions = {},
  ): Promise<Response> {
    const headers = this.headers({
      Accept: options.accept ?? 'application/json',
      ...options.headers,
    })
    if (options.body !== undefined) headers['Content-Type'] = 'application/json'
    if (options.idempotencyKey)
      headers['Idempotency-Key'] = options.idempotencyKey
    const timeout =
      options.timeoutMs === null
        ? null
        : AbortSignal.timeout(options.timeoutMs ?? DEFAULT_TIMEOUT_MS)
    const signals = [options.signal, timeout].filter(
      (signal): signal is AbortSignal => Boolean(signal),
    )
    let response: Response
    try {
      response = await this.fetchImpl(this.url(path, options.query), {
        method,
        headers,
        body:
          options.body === undefined ? undefined : JSON.stringify(options.body),
        cache: 'no-store',
        signal: signals.length ? AbortSignal.any(signals) : undefined,
      })
    } catch (cause) {
      throw networkError(cause)
    }
    if (!response.ok) throw await errorFromResponse(response)
    return response
  }

  async json<T>(
    method: string,
    path: string,
    options: RequestOptions = {},
  ): Promise<JsonResult<T>> {
    const response = await this.send(method, path, options)
    let data: T
    try {
      data = (await response.json()) as T
    } catch (cause) {
      if (cause instanceof Error && cause.name === 'AbortError') {
        throw networkError(cause)
      }
      throw new ApiError({
        status: response.status,
        code: 'invalid_response',
        message: 'The API returned a response that is not valid JSON.',
        kind: 'unexpected',
      })
    }
    return { data, status: response.status, headers: response.headers }
  }

  async get<T>(path: string, options: RequestOptions = {}): Promise<T> {
    return (await this.json<T>('GET', path, options)).data
  }

  async post<T>(
    path: string,
    body?: unknown,
    options: RequestOptions = {},
  ): Promise<JsonResult<T>> {
    return this.json<T>('POST', path, { ...options, body })
  }

  async text(path: string, options: RequestOptions = {}) {
    const response = await this.send('GET', path, {
      accept: 'text/plain, text/markdown, */*',
      ...options,
    })
    return { text: await response.text(), headers: response.headers }
  }

  /** Authenticated download through fetch, never by URL with a token. */
  async download(
    path: string,
    fallbackName: string,
    options: RequestOptions = {},
  ): Promise<Download> {
    const response = await this.send('GET', path, {
      accept: '*/*',
      timeoutMs: 60_000,
      ...options,
    })
    return {
      blob: await response.blob(),
      filename: filenameFrom(
        response.headers.get('Content-Disposition'),
        fallbackName,
      ),
      contentType:
        response.headers.get('Content-Type') ?? 'application/octet-stream',
      sha256: response.headers.get('X-Report-SHA256'),
    }
  }

  /** Open a streaming GET (no timeout); the caller reads the body. */
  async stream(
    path: string,
    options: RequestOptions & { lastEventId?: string | null } = {},
  ): Promise<Response> {
    const headers: Record<string, string> = { ...options.headers }
    if (options.lastEventId) headers['Last-Event-ID'] = options.lastEventId
    return this.send('GET', path, {
      ...options,
      headers,
      accept: 'text/event-stream',
      timeoutMs: null,
    })
  }
}
