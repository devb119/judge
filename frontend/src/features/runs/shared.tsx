/* eslint-disable react-refresh/only-export-components */
import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import type { RunSummary } from '../../api/types'
import { useApi } from '../../app/mode'
import { RunStatusBadge } from '../../components/status'
import { Badge, Table, td, th } from '../../components/ui'
import { formatDateTime, shortId } from '../../lib/format'
import { PROFILE_LABELS, stageLabel } from '../../lib/workflow'

/** Case titles for labelling runs (one page of the newest 500 cases). */
export function useCaseTitles(): Map<string, string> {
  const api = useApi()
  const query = useQuery({
    queryKey: ['cases', 'titles'],
    queryFn: ({ signal }) => api.listCases({ limit: 500 }, signal),
    staleTime: 30_000,
  })
  return new Map((query.data?.items ?? []).map((c) => [c.id, c.title]))
}

export function ModeBadge({ mode }: { mode: string }) {
  return mode === 'research' ? (
    <Badge
      tone="warning"
      title="Simulated research mode on fictional or authorised benchmark cases."
    >
      Research
    </Badge>
  ) : (
    <Badge title="Neutral assistance: no simulated findings.">Assistance</Badge>
  )
}

export function ProviderBadge({
  provider,
  model,
}: {
  provider: string
  model?: string | null
}) {
  return provider === 'mock' ? (
    <Badge title="Deterministic offline provider: no model was called.">
      Mock (offline)
    </Badge>
  ) : (
    <Badge tone="info" title={model ?? undefined}>
      {provider}
      {model ? ` · ${model}` : ''}
    </Badge>
  )
}

export function RunTable({
  runs,
  caption,
  caseTitles,
  showCase = true,
  selectable,
  actions,
}: {
  runs: RunSummary[]
  caption: string
  caseTitles?: Map<string, string>
  showCase?: boolean
  selectable?: {
    selected: string[]
    toggle(id: string): void
    max: number
  }
  actions?: (run: RunSummary) => ReactNode
}) {
  return (
    <Table caption={caption}>
      <thead>
        <tr>
          {selectable && (
            <th className={th}>
              <span className="sr-only">Select for comparison</span>
            </th>
          )}
          <th className={th}>Run</th>
          {showCase && <th className={th}>Case</th>}
          <th className={th}>Revision</th>
          <th className={th}>Profile</th>
          <th className={th}>Mode</th>
          <th className={th}>Provider</th>
          <th className={th}>Status</th>
          <th className={th}>Stage</th>
          <th className={th}>Created</th>
          {actions && (
            <th className={th}>
              <span className="sr-only">Actions</span>
            </th>
          )}
        </tr>
      </thead>
      <tbody>
        {runs.map((run) => {
          const checked = selectable?.selected.includes(run.id) ?? false
          return (
            <tr key={run.id} className="hover:bg-sunken/60">
              {selectable && (
                <td className={td}>
                  <input
                    type="checkbox"
                    className="size-4 accent-navy"
                    checked={checked}
                    disabled={
                      !checked && selectable.selected.length >= selectable.max
                    }
                    onChange={() => selectable.toggle(run.id)}
                    aria-label={`Select run ${shortId(run.id)} for comparison`}
                  />
                </td>
              )}
              <td className={td}>
                <Link
                  to={`/runs/${run.id}`}
                  className="mono font-medium text-accent hover:underline"
                >
                  {shortId(run.id)}
                </Link>
                {run.rerun_of && (
                  <span className="block text-xs text-subtle">
                    rerun of {shortId(run.rerun_of)}
                  </span>
                )}
              </td>
              {showCase && (
                <td className={td}>
                  <Link
                    to={`/cases/${run.case_id}`}
                    className="text-ink hover:underline"
                  >
                    {caseTitles?.get(run.case_id) ?? shortId(run.case_id)}
                  </Link>
                </td>
              )}
              <td className={td}>
                <Link
                  to={`/cases/${run.case_id}/revisions/${run.revision_id}`}
                  className="hover:underline"
                >
                  r{run.revision_number}
                </Link>
              </td>
              <td className={td}>
                {PROFILE_LABELS[run.profile] ?? run.profile}
              </td>
              <td className={td}>
                <ModeBadge mode={run.mode} />
              </td>
              <td className={td}>
                <ProviderBadge provider={run.provider} model={run.model} />
              </td>
              <td className={td}>
                <RunStatusBadge status={run.status} />
              </td>
              <td className={`${td} text-muted`}>{stageLabel(run.stage)}</td>
              <td className={`${td} whitespace-nowrap text-muted`}>
                {formatDateTime(run.created_at)}
              </td>
              {actions && <td className={td}>{actions(run)}</td>}
            </tr>
          )
        })}
      </tbody>
    </Table>
  )
}
