/**
 * One error type for every API failure, keeping the backend's machine-readable
 * code. Messages shown to people never include submitted values: the backend
 * omits them from validation errors and this module does not add them back.
 */

export type FieldError = { loc: string[]; msg: string; type: string }

export type ErrorKind =
  | 'network'
  | 'timeout'
  | 'aborted'
  | 'access'
  | 'not_found'
  | 'conflict'
  | 'too_large'
  | 'validation'
  | 'capacity'
  | 'unavailable'
  | 'server'
  | 'unexpected'

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly kind: ErrorKind
  readonly fields: FieldError[]
  readonly context: Record<string, unknown>
  readonly retryAfter: number | null

  constructor(options: {
    status: number
    code: string
    message: string
    kind?: ErrorKind
    fields?: FieldError[]
    context?: Record<string, unknown>
    retryAfter?: number | null
  }) {
    super(options.message)
    this.name = 'ApiError'
    this.status = options.status
    this.code = options.code
    this.kind = options.kind ?? kindForStatus(options.status)
    this.fields = options.fields ?? []
    this.context = options.context ?? {}
    this.retryAfter = options.retryAfter ?? null
  }

  /** Whether repeating the identical request could succeed. */
  get retryable(): boolean {
    return (
      this.kind === 'network' ||
      this.kind === 'timeout' ||
      this.kind === 'unavailable' ||
      this.kind === 'capacity'
    )
  }

  /** Network or timeout: the server may or may not have acted. */
  get uncertain(): boolean {
    return this.kind === 'network' || this.kind === 'timeout'
  }
}

export function kindForStatus(status: number): ErrorKind {
  if (status === 0) return 'network'
  if (status === 401 || status === 403) return 'access'
  if (status === 404) return 'not_found'
  if (status === 409) return 'conflict'
  if (status === 413) return 'too_large'
  if (status === 422 || status === 400) return 'validation'
  if (status === 429) return 'capacity'
  if (status === 503) return 'unavailable'
  if (status >= 500) return 'server'
  return 'unexpected'
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function parseFields(detail: unknown): FieldError[] {
  if (!Array.isArray(detail)) return []
  return detail.filter(isRecord).map((item) => ({
    loc: Array.isArray(item.loc) ? item.loc.map(String) : [],
    msg: typeof item.msg === 'string' ? item.msg : 'Invalid value.',
    type: typeof item.type === 'string' ? item.type : 'invalid',
  }))
}

const FALLBACK: Record<ErrorKind, string> = {
  network: 'The API could not be reached.',
  timeout: 'The request timed out.',
  aborted: 'The request was cancelled.',
  access: 'Access to this resource was refused.',
  not_found: 'The record was not found.',
  conflict: 'The request conflicts with the current state.',
  too_large: 'The request is too large.',
  validation: 'Some values are invalid.',
  capacity: 'The workflow queue is full.',
  unavailable: 'A required service is unavailable.',
  server: 'The server reported an unexpected error.',
  unexpected: 'The request failed.',
}

/** Build an ApiError from an HTTP response with a JSON or empty body. */
export async function errorFromResponse(response: Response): Promise<ApiError> {
  let body: unknown
  try {
    const text = await response.text()
    body = text ? JSON.parse(text) : null
  } catch {
    body = null
  }
  const kind = kindForStatus(response.status)
  const record = isRecord(body) ? body : {}
  const fields = parseFields(record.detail)
  const message =
    typeof record.detail === 'string'
      ? record.detail
      : fields.length
        ? FALLBACK.validation
        : FALLBACK[kind]
  const retry = Number(response.headers.get('Retry-After'))
  return new ApiError({
    status: response.status,
    code:
      typeof record.code === 'string' ? record.code : `http_${response.status}`,
    message,
    kind,
    fields,
    context: isRecord(record.context) ? record.context : {},
    retryAfter: Number.isFinite(retry) && retry > 0 ? retry : null,
  })
}

export function networkError(cause: unknown): ApiError {
  if (cause instanceof ApiError) return cause
  // DOMException is not an Error subclass in every runtime: read the name.
  const name =
    typeof cause === 'object' && cause !== null && 'name' in cause
      ? String((cause as { name: unknown }).name)
      : ''
  if (name === 'TimeoutError') {
    return new ApiError({
      status: 0,
      code: 'timeout',
      message: FALLBACK.timeout,
      kind: 'timeout',
    })
  }
  if (name === 'AbortError') {
    return new ApiError({
      status: 0,
      code: 'aborted',
      message: FALLBACK.aborted,
      kind: 'aborted',
    })
  }
  return new ApiError({
    status: 0,
    code: 'network_error',
    message: FALLBACK.network,
    kind: 'network',
  })
}

export function asApiError(error: unknown): ApiError {
  return error instanceof ApiError ? error : networkError(error)
}

/** A short, actionable explanation for people, keyed by code and kind. */
export function describeError(error: unknown): {
  title: string
  message: string
  hint?: string
  code?: string
} {
  const e = asApiError(error)
  const known: Record<string, { title: string; hint?: string }> = {
    token_required: {
      title: 'Execution token required',
      hint: 'Enter the server execution token in Settings. It is kept in memory only.',
    },
    local_only: {
      title: 'Local access only',
      hint: 'Case and workflow endpoints accept local clients or the execution token.',
    },
    host_not_allowed: {
      title: 'Host not allowed',
      hint: 'Open JUDGE through an allowed host name, such as localhost.',
    },
    origin_not_allowed: {
      title: 'Origin not allowed',
      hint: 'Add this frontend origin to JUDGE_CORS_ORIGINS on the server.',
    },
    execution_denied: { title: 'Execution not permitted' },
    deletion_disabled: { title: 'Deletion disabled' },
    stale_revision: {
      title: 'A newer revision exists',
      hint: 'Reload the current revision before saving again.',
    },
    version_conflict: {
      title: 'The case changed',
      hint: 'Reload the case and apply your change again.',
    },
    idempotency_conflict: { title: 'Duplicate request key' },
    duplicate_active_run: { title: 'An identical run is already active' },
    active_runs: { title: 'Runs are still active' },
    case_archived: {
      title: 'Case archived',
      hint: 'Restore it to make changes.',
    },
    capacity_exceeded: {
      title: 'Workflow queue full',
      hint: 'Wait for queued runs to finish, then try again.',
    },
    too_large: {
      title: 'Request too large',
      hint: 'Reduce the dossier size or split the evidence.',
    },
    revision_rejected: { title: 'Revision rejected' },
    validation_error: { title: 'Invalid values' },
    unavailable: {
      title: 'Service unavailable',
      hint: 'Check the database and system status. No demo data is substituted.',
    },
    internal_error: { title: 'Server error' },
  }
  const byKind: Record<ErrorKind, string> = {
    network: 'API unreachable',
    timeout: 'Request timed out',
    aborted: 'Request cancelled',
    access: 'Access refused',
    not_found: 'Not found',
    conflict: 'Conflict',
    too_large: 'Request too large',
    validation: 'Invalid values',
    capacity: 'Queue full',
    unavailable: 'Service unavailable',
    server: 'Server error',
    unexpected: 'Request failed',
  }
  const entry = known[e.code]
  return {
    title: entry?.title ?? byKind[e.kind],
    message: e.message,
    code: e.code,
    hint:
      entry?.hint ??
      (e.kind === 'network'
        ? 'Check that the backend is running. Connected mode never falls back to demo data.'
        : undefined),
  }
}
