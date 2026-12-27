type HealthResponse = { status: 'ok' }

const apiBaseUrl = (import.meta.env.VITE_API_BASE_URL || '/api/v1').replace(
  /\/+$/,
  '',
)

async function getJson(path: string, signal?: AbortSignal): Promise<unknown> {
  const timeout = AbortSignal.timeout(5000)
  const response = await fetch(`${apiBaseUrl}/${path}`, {
    headers: { Accept: 'application/json' },
    cache: 'no-store',
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
  })

  if (!response.ok) {
    throw new Error(`API request failed with HTTP ${response.status}`)
  }

  return response.json()
}

export async function getHealth(signal?: AbortSignal): Promise<HealthResponse> {
  const data = await getJson('health', signal)
  if (
    typeof data === 'object' &&
    data !== null &&
    'status' in data &&
    data.status === 'ok'
  ) {
    return { status: data.status }
  }

  throw new Error('Unexpected health response')
}
