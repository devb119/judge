import { useQuery, useQueryClient } from '@tanstack/react-query'
import { KeyRound, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import type { ComponentStatus } from '../../api/types'
import { useApi, useMode, type DataMode } from '../../app/mode'
import { ComponentBadge } from '../../components/status'
import {
  Badge,
  Button,
  cx,
  Dialog,
  ErrorState,
  Field,
  KeyValues,
  Loading,
  Notice,
  PageHeader,
  Section,
  Table,
  td,
  th,
} from '../../components/ui'
import { formatDateTime, humanise } from '../../lib/format'
import { setExecutionToken, useExecutionToken } from '../../lib/token'

function detailText(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (Array.isArray(value)) return value.map(detailText).join(', ') || '—'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function ComponentRow({ component }: { component: ComponentStatus }) {
  const details = Object.entries(component.details ?? {})
  return (
    <tr>
      <th scope="row" className={`${td} font-medium`}>
        {humanise(component.name)}
      </th>
      <td className={td}>
        <ComponentBadge status={component.status} />
      </td>
      <td className={td}>
        {component.summary}
        {details.length > 0 && (
          <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-3 text-xs text-muted">
            {details.map(([key, value]) => (
              <div key={key} className="contents">
                <dt>{humanise(key)}</dt>
                <dd className="break-words">{detailText(value)}</dd>
              </div>
            ))}
          </dl>
        )}
      </td>
    </tr>
  )
}

function ModeSection() {
  const { mode, setMode } = useMode()
  const queryClient = useQueryClient()
  const [confirmReset, setConfirmReset] = useState(false)
  const choose = (next: DataMode) => {
    if (next !== mode) setMode(next)
  }
  return (
    <Section
      title="Data mode"
      description="The app never switches modes on its own. If the API is unreachable in Connected Mode, it says so rather than showing demo data."
    >
      <fieldset className="grid gap-3 md:grid-cols-2">
        <legend className="sr-only">Data mode</legend>
        {(
          [
            [
              'connected',
              'Connected Mode',
              'Uses the FastAPI backend and PostgreSQL. Runs execute on the server worker under its permissions.',
            ],
            [
              'demo',
              'Demo Mode',
              'Replays outputs recorded from the backend with the offline mock provider and the local corpus. Runs entirely in this browser; edits stay in this tab.',
            ],
          ] as const
        ).map(([value, label, description]) => (
          <label
            key={value}
            className={cx(
              'flex cursor-pointer gap-2 rounded-md border p-3 text-sm',
              mode === value ? 'border-navy bg-info-soft/50' : 'border-rule',
            )}
          >
            <input
              type="radio"
              name="data-mode"
              className="mt-0.5 accent-navy"
              checked={mode === value}
              onChange={() => choose(value)}
            />
            <span>
              <span className="font-semibold">{label}</span>
              <span className="block text-muted">{description}</span>
            </span>
          </label>
        ))}
      </fieldset>
      {mode === 'demo' && (
        <div className="mt-4">
          <Button onClick={() => setConfirmReset(true)}>Reset demo data</Button>
          <Dialog
            open={confirmReset}
            onClose={() => setConfirmReset(false)}
            title="Reset demo data?"
            footer={
              <>
                <Button onClick={() => setConfirmReset(false)}>Cancel</Button>
                <Button
                  variant="primary"
                  onClick={async () => {
                    const demo = await import('../../mocks/demoBackend')
                    demo.resetDemoBackend()
                    queryClient.clear()
                    setConfirmReset(false)
                  }}
                >
                  Reset
                </Button>
              </>
            }
          >
            Cases, revisions and replayed runs created in this tab are
            discarded, and the recorded fixtures are restored. Connected data is
            not affected.
          </Dialog>
        </div>
      )}
    </Section>
  )
}

function TokenSection() {
  const token = useExecutionToken()
  const [draft, setDraft] = useState('')
  return (
    <Section
      title="Execution token"
      description="Needed when the server requires a token for non-local access or for paid remote execution."
    >
      <Notice tone="neutral">
        The token is held in this tab's memory only. It is never written to
        storage, cookies or URLs, and reloading the page forgets it. Provider
        API keys stay on the server and cannot be entered here.
      </Notice>
      <form
        className="mt-3 flex flex-wrap items-end gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          setExecutionToken(draft)
          setDraft('')
        }}
      >
        <Field label="Token" htmlFor="token">
          <input
            id="token"
            type="password"
            autoComplete="off"
            spellCheck={false}
            className="field-input w-80"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
          />
        </Field>
        <Button
          type="submit"
          icon={<KeyRound aria-hidden className="size-4" />}
          disabled={!draft.trim()}
        >
          Use for this tab
        </Button>
        {token && (
          <Button variant="ghost" onClick={() => setExecutionToken(null)}>
            Forget token
          </Button>
        )}
      </form>
      <p role="status" className="mt-2 text-sm text-muted">
        {token ? 'A token is held in memory for this tab.' : 'No token is set.'}
      </p>
    </Section>
  )
}

export default function SettingsPage() {
  const api = useApi()
  const { mode } = useMode()
  const status = useQuery({
    queryKey: ['system-status'],
    queryFn: ({ signal }) => api.systemStatus(signal),
    retry: false,
  })
  const health = useQuery({
    queryKey: ['health'],
    queryFn: ({ signal }) => api.health(signal),
    retry: false,
  })
  const capabilities = useQuery({
    queryKey: ['capabilities'],
    queryFn: ({ signal }) => api.capabilities(signal),
    staleTime: 60_000,
  })
  const providers = useQuery({
    queryKey: ['providers'],
    queryFn: ({ signal }) => api.providers(signal),
    staleTime: 60_000,
  })
  const info = useQuery({
    queryKey: ['info'],
    queryFn: ({ signal }) => api.info(signal),
    staleTime: 300_000,
  })
  const caps = capabilities.data
  const permissions = (caps?.permissions ?? {}) as Record<string, boolean>
  const access = (caps?.access ?? {}) as Record<string, unknown>
  const worker = (caps?.worker ?? {}) as Record<string, unknown>
  const limits = (caps?.limits ?? {}) as Record<string, number>

  return (
    <div className="space-y-5">
      <PageHeader title="Settings and status" />
      <ModeSection />

      <Section
        title="System status"
        description={
          status.data
            ? `Overall: ${humanise(status.data.status)} · checked ${formatDateTime(status.data.checked_at)} · version ${status.data.version} · ${status.data.environment}${mode === 'demo' ? ' · recorded during fixture capture' : ''}`
            : 'A responding API process alone does not mean the system is operational.'
        }
        actions={
          <Button
            size="sm"
            icon={<RefreshCw aria-hidden className="size-3.5" />}
            onClick={() => {
              void status.refetch()
              void health.refetch()
            }}
            busy={status.isFetching}
          >
            Refresh
          </Button>
        }
      >
        <p className="mb-3 text-sm">
          API process:{' '}
          {health.isPending ? (
            'checking…'
          ) : health.isError ? (
            <Badge tone="danger">Not responding</Badge>
          ) : (
            <Badge tone="success">Responding</Badge>
          )}
        </p>
        {status.isPending ? (
          <Loading label="Checking components…" />
        ) : status.isError ? (
          <ErrorState
            error={status.error}
            context="Status unavailable"
            onRetry={() => void status.refetch()}
          />
        ) : (
          <Table caption="Component status">
            <thead>
              <tr>
                <th className={th}>Component</th>
                <th className={th}>Status</th>
                <th className={th}>Details</th>
              </tr>
            </thead>
            <tbody>
              {status.data.components.map((c) => (
                <ComponentRow key={c.name} component={c} />
              ))}
            </tbody>
          </Table>
        )}
      </Section>

      <TokenSection />

      <Section
        title="Server execution policy"
        description="Read from /config/capabilities. These settings belong to the server; nothing in the browser can override them."
      >
        {capabilities.isPending ? (
          <Loading />
        ) : capabilities.isError ? (
          <ErrorState error={capabilities.error} />
        ) : (
          <div className="grid gap-5 lg:grid-cols-2">
            <div>
              <h3 className="mb-2 text-sm font-semibold">Permissions</h3>
              <ul className="space-y-1 text-sm">
                {Object.entries(permissions).map(([key, value]) => (
                  <li
                    key={key}
                    className="flex items-center justify-between gap-2"
                  >
                    <span>{humanise(key)}</span>
                    <Badge tone={value ? 'info' : 'neutral'}>
                      {value ? 'Enabled' : 'Disabled'}
                    </Badge>
                  </li>
                ))}
              </ul>
            </div>
            <div className="space-y-4">
              <div>
                <h3 className="mb-2 text-sm font-semibold">Access boundary</h3>
                <KeyValues
                  items={[
                    ['Boundary', String(access.boundary ?? '—')],
                    ['Allowed networks', detailText(access.allowed_networks)],
                    [
                      'Token configured',
                      access.execution_token_configured ? 'Yes' : 'No',
                    ],
                  ]}
                />
                {access.production_ready === false && (
                  <Notice tone="warning" className="mt-2">
                    Local research deployment only. A shared or public
                    deployment needs real user authentication, which JUDGE does
                    not yet provide.
                  </Notice>
                )}
              </div>
              <div>
                <h3 className="mb-2 text-sm font-semibold">
                  Worker and limits
                </h3>
                <KeyValues
                  items={[
                    [
                      'Worker',
                      worker.enabled
                        ? worker.running
                          ? 'Running'
                          : 'Enabled, not running'
                        : 'Disabled',
                    ],
                    ['Concurrent runs', detailText(worker.max_concurrent_runs)],
                    ['Queue limit', detailText(worker.max_queued_runs)],
                    ['Evidence items', detailText(limits.max_evidence_items)],
                    [
                      'Characters per excerpt',
                      detailText(limits.max_evidence_characters),
                    ],
                    [
                      'Request size',
                      limits.max_request_bytes
                        ? `${Math.round(limits.max_request_bytes / 1024)} KiB`
                        : '—',
                    ],
                  ]}
                />
              </div>
            </div>
          </div>
        )}
      </Section>

      <Section
        title="Providers"
        description="Provider keys are configured on the server only."
      >
        {providers.isPending ? (
          <Loading />
        ) : providers.isError ? (
          <ErrorState error={providers.error} />
        ) : (
          <ul className="space-y-2">
            {providers.data.map((p) => (
              <li
                key={p.name}
                className="rounded-md border border-rule p-3 text-sm"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold">{p.name}</span>
                  <Badge>{p.remote ? 'Remote' : 'Local'}</Badge>
                  <Badge tone={p.enabled ? 'info' : 'neutral'}>
                    {p.enabled ? 'Enabled' : 'Disabled'}
                  </Badge>
                  <Badge tone={p.configured ? 'info' : 'neutral'}>
                    {p.configured ? 'Configured' : 'Not configured'}
                  </Badge>
                  {p.requires_execution_token && (
                    <Badge>Needs execution token</Badge>
                  )}
                </div>
                <p className="mt-1 text-muted">{p.note}</p>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title="About">
        {info.data ? (
          <KeyValues
            items={[
              ['Name', info.data.name],
              ['Version', info.data.version],
              ['API version', info.data.api_version],
              ['Jurisdiction', info.data.jurisdiction],
              ['Purpose', info.data.purpose],
            ]}
          />
        ) : info.isError ? (
          <ErrorState error={info.error} />
        ) : (
          <Loading />
        )}
        <p className="mt-3 text-xs text-muted">
          Motion follows your operating system's reduced-motion setting. Dates
          use Australian English formatting.
        </p>
      </Section>
    </div>
  )
}
