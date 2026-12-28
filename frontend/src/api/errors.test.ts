import { describe, expect, it } from 'vitest'
import {
  ApiError,
  describeError,
  errorFromResponse,
  networkError,
} from './errors'

const response = (
  status: number,
  body: unknown,
  headers: Record<string, string> = {},
) =>
  new Response(body === null ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  })

describe('errorFromResponse', () => {
  it.each([
    [401, 'token_required', 'access'],
    [403, 'local_only', 'access'],
    [404, 'not_found', 'not_found'],
    [409, 'stale_revision', 'conflict'],
    [413, 'too_large', 'too_large'],
    [429, 'capacity_exceeded', 'capacity'],
    [503, 'unavailable', 'unavailable'],
    [500, 'internal_error', 'server'],
  ])('maps %s with code %s', async (status, code, kind) => {
    const error = await errorFromResponse(
      response(status, { detail: 'Message.', code }),
    )
    expect(error).toBeInstanceOf(ApiError)
    expect(error.status).toBe(status)
    expect(error.code).toBe(code)
    expect(error.kind).toBe(kind)
    expect(error.message).toBe('Message.')
  })

  it('keeps validation locations but never adds submitted values', async () => {
    const error = await errorFromResponse(
      response(422, {
        code: 'validation_error',
        detail: [
          {
            loc: ['body', 'title'],
            msg: 'Invalid value.',
            type: 'string_too_long',
          },
        ],
      }),
    )
    expect(error.kind).toBe('validation')
    expect(error.fields).toEqual([
      {
        loc: ['body', 'title'],
        msg: 'Invalid value.',
        type: 'string_too_long',
      },
    ])
    expect(JSON.stringify(error)).not.toContain('secret evidence text')
  })

  it('reads Retry-After and context, and tolerates empty bodies', async () => {
    const capacity = await errorFromResponse(
      response(
        429,
        { detail: 'Full.', code: 'capacity_exceeded' },
        { 'Retry-After': '5' },
      ),
    )
    expect(capacity.retryAfter).toBe(5)
    expect(capacity.retryable).toBe(true)
    const stale = await errorFromResponse(
      response(409, {
        detail: 'Stale.',
        code: 'stale_revision',
        context: { current_revision_id: 'rev-2' },
      }),
    )
    expect(stale.context.current_revision_id).toBe('rev-2')
    const empty = await errorFromResponse(new Response(null, { status: 502 }))
    expect(empty.kind).toBe('server')
    expect(empty.message).toBeTruthy()
  })
})

describe('networkError', () => {
  it('distinguishes timeouts, aborts and unreachable servers', () => {
    expect(networkError(new DOMException('t', 'TimeoutError')).kind).toBe(
      'timeout',
    )
    expect(networkError(new DOMException('a', 'AbortError')).kind).toBe(
      'aborted',
    )
    const offline = networkError(new TypeError('Failed to fetch'))
    expect(offline.kind).toBe('network')
    expect(offline.uncertain).toBe(true)
  })
})

describe('describeError', () => {
  it('gives actionable text and never suggests demo data as a fallback', () => {
    const offline = describeError(
      networkError(new TypeError('Failed to fetch')),
    )
    expect(offline.title).toBe('API unreachable')
    expect(offline.hint).toMatch(/never falls back to demo data/)
    const token = describeError(
      new ApiError({
        status: 401,
        code: 'token_required',
        message: 'Token required.',
      }),
    )
    expect(token.title).toBe('Execution token required')
    expect(token.hint).toMatch(/memory only/)
    expect(token.code).toBe('token_required')
  })
})
