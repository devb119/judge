import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { GitCompareArrows } from 'lucide-react'
import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import type { RunListParams } from '../../api/endpoints'
import { useApi } from '../../app/mode'
import {
  Button,
  EmptyState,
  ErrorState,
  LinkButton,
  Loading,
  PageHeader,
  Section,
} from '../../components/ui'
import { plural } from '../../lib/format'
import { ACTIVE_STATUSES, PROFILE_LABELS, RUN_STATUS } from '../../lib/workflow'
import { CancelRunButton, RerunButton } from '../courtroom/RunActions'
import { RunTable, useCaseTitles } from './shared'

const PAGE = 25

function Select({
  id,
  label,
  value,
  onChange,
  options,
}: {
  id: string
  label: string
  value: string
  onChange(value: string): void
  options: [string, string][]
}) {
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-sm font-medium">
        {label}
      </label>
      <select
        id={id}
        className="field-input"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      >
        <option value="">All</option>
        {options.map(([v, l]) => (
          <option key={v} value={v}>
            {l}
          </option>
        ))}
      </select>
    </div>
  )
}

export default function RunsPage() {
  const api = useApi()
  const navigate = useNavigate()
  const titles = useCaseTitles()
  const [params, setParams] = useSearchParams()
  const [selected, setSelected] = useState<string[]>([])
  const get = (key: string) => params.get(key) ?? ''
  const offset = Number(params.get('offset') ?? 0) || 0
  const update = (key: string, value: string) => {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    if (key !== 'offset') next.delete('offset')
    setParams(next, { replace: true })
  }
  const filters: RunListParams = {
    status: (get('status') || undefined) as RunListParams['status'],
    profile: (get('profile') || undefined) as RunListParams['profile'],
    mode: (get('mode') || undefined) as RunListParams['mode'],
    provider: (get('provider') || undefined) as RunListParams['provider'],
    case_id: get('case') || undefined,
    limit: PAGE,
    offset,
  }
  const runs = useQuery({
    queryKey: ['runs', filters],
    queryFn: ({ signal }) => api.listRuns(filters, signal),
    placeholderData: keepPreviousData,
    refetchInterval: (query) =>
      query.state.data?.items.some((r) => ACTIVE_STATUSES.includes(r.status))
        ? 5000
        : false,
  })

  return (
    <div className="space-y-5">
      <PageHeader
        title="Runs"
        description="Every workflow run, newest first. Runs are immutable records; reruns create new runs."
        actions={
          <Button
            variant="primary"
            icon={<GitCompareArrows aria-hidden className="size-4" />}
            disabled={selected.length < 2}
            onClick={() => navigate(`/runs/compare?runs=${selected.join(',')}`)}
          >
            Compare selected ({selected.length})
          </Button>
        }
      />
      <Section>
        <div className="mb-4 flex flex-wrap items-end gap-3">
          <Select
            id="run-status"
            label="Status"
            value={get('status')}
            onChange={(v) => update('status', v)}
            options={Object.entries(RUN_STATUS).map(([k, v]) => [k, v.label])}
          />
          <Select
            id="run-profile"
            label="Profile"
            value={get('profile')}
            onChange={(v) => update('profile', v)}
            options={Object.entries(PROFILE_LABELS)}
          />
          <Select
            id="run-mode"
            label="Mode"
            value={get('mode')}
            onChange={(v) => update('mode', v)}
            options={[
              ['assistance', 'Assistance'],
              ['research', 'Research'],
            ]}
          />
          <Select
            id="run-provider"
            label="Provider"
            value={get('provider')}
            onChange={(v) => update('provider', v)}
            options={[
              ['mock', 'Mock (offline)'],
              ['openai', 'OpenAI'],
            ]}
          />
          {get('case') && (
            <Button size="sm" onClick={() => update('case', '')}>
              Clear case filter (
              {titles.get(get('case')) ?? get('case').slice(0, 8)})
            </Button>
          )}
        </div>
        <p className="mb-2 text-xs text-muted">
          Select two to four runs to compare their configuration, usage and
          outcomes.
        </p>
        {runs.isPending ? (
          <Loading label="Loading runs…" />
        ) : runs.isError ? (
          <ErrorState error={runs.error} onRetry={() => void runs.refetch()} />
        ) : runs.data.items.length === 0 ? (
          <EmptyState
            title="No runs match"
            action={
              <LinkButton to="/cases" variant="primary">
                Choose a case to run
              </LinkButton>
            }
          />
        ) : (
          <>
            <RunTable
              runs={runs.data.items}
              caption="Workflow runs"
              caseTitles={titles}
              actions={(run) => (
                <div className="flex gap-1">
                  <CancelRunButton run={run} />
                  {!ACTIVE_STATUSES.includes(run.status) && (
                    <RerunButton run={run} />
                  )}
                </div>
              )}
              selectable={{
                selected,
                max: 4,
                toggle: (id) =>
                  setSelected((s) =>
                    s.includes(id) ? s.filter((x) => x !== id) : [...s, id],
                  ),
              }}
            />
            <div className="mt-3 flex items-center justify-between text-sm text-muted">
              <span role="status">{plural(runs.data.total, 'run')}</span>
              <div className="flex gap-2">
                <Button
                  size="sm"
                  disabled={offset === 0}
                  onClick={() =>
                    update('offset', String(Math.max(0, offset - PAGE)))
                  }
                >
                  Previous
                </Button>
                <Button
                  size="sm"
                  disabled={offset + PAGE >= runs.data.total}
                  onClick={() => update('offset', String(offset + PAGE))}
                >
                  Next
                </Button>
              </div>
            </div>
          </>
        )}
      </Section>
    </div>
  )
}
