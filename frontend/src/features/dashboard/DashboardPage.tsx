import { useQuery } from '@tanstack/react-query'
import { BookOpen, FilePlus2, PlayCircle } from 'lucide-react'
import { Link } from 'react-router'
import type { Overview, SystemStatus } from '../../api/types'
import { useApi, useMode } from '../../app/mode'
import { ComponentBadge } from '../../components/status'
import {
  EmptyState,
  ErrorState,
  LinkButton,
  Loading,
  Notice,
  PageHeader,
  Section,
} from '../../components/ui'
import { formatDateTime, formatNumber, humanise } from '../../lib/format'
import { ACTIVE_STATUSES, RUN_STATUS } from '../../lib/workflow'
import { RunTable, useCaseTitles } from '../runs/shared'

function Counts({ overview }: { overview: Overview }) {
  const sum = (record: Record<string, number>) =>
    Object.values(record).reduce((a, b) => a + b, 0)
  const active = ACTIVE_STATUSES.reduce(
    (total, status) => total + (overview.runs_by_status[status] ?? 0),
    0,
  )
  const tiles = [
    {
      label: 'Active cases',
      value: overview.cases_by_status.active ?? 0,
      to: '/cases',
    },
    {
      label: 'Archived cases',
      value: overview.cases_by_status.archived ?? 0,
      to: '/cases?status=archived',
    },
    { label: 'Runs in progress', value: active, to: '/runs' },
    {
      label: 'Runs recorded',
      value: sum(overview.runs_by_status),
      to: '/runs',
    },
    { label: 'Reports stored', value: overview.reports, to: '/runs' },
  ]
  return (
    <ul className="grid grid-cols-2 gap-3 md:grid-cols-5">
      {tiles.map((tile) => (
        <li key={tile.label}>
          <Link
            to={tile.to}
            className="card block px-4 py-3 hover:border-rule-strong"
          >
            <span className="block text-xs text-muted">{tile.label}</span>
            <span className="mt-1 block text-2xl font-semibold tabular-nums">
              {formatNumber(tile.value)}
            </span>
          </Link>
        </li>
      ))}
    </ul>
  )
}

function RunBreakdown({ overview }: { overview: Overview }) {
  const entries = Object.entries(overview.runs_by_status).filter(
    ([, n]) => n > 0,
  )
  const classes = Object.entries(overview.cases_by_classification).filter(
    ([, n]) => n > 0,
  )
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <div>
        <h3 className="mb-2 text-sm font-medium text-muted">Runs by status</h3>
        {entries.length === 0 ? (
          <p className="text-sm text-muted">No runs recorded.</p>
        ) : (
          <ul className="space-y-1 text-sm">
            {entries.map(([status, n]) => (
              <li key={status} className="flex justify-between gap-2">
                <span>
                  {RUN_STATUS[status as keyof typeof RUN_STATUS]?.label ??
                    status}
                </span>
                <span className="tabular-nums">{formatNumber(n)}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
      <div>
        <h3 className="mb-2 text-sm font-medium text-muted">
          Cases by classification
        </h3>
        {classes.length === 0 ? (
          <p className="text-sm text-muted">No cases recorded.</p>
        ) : (
          <ul className="space-y-1 text-sm">
            {classes.map(([kind, n]) => (
              <li key={kind} className="flex justify-between gap-2">
                <span>{humanise(kind)}</span>
                <span className="tabular-nums">{formatNumber(n)}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}

function StatusSummary({ status }: { status: SystemStatus }) {
  return (
    <ul className="divide-y divide-rule">
      {status.components.map((component) => (
        <li
          key={component.name}
          className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm"
        >
          <span className="font-medium">{humanise(component.name)}</span>
          <span className="flex min-w-0 items-center gap-2">
            <span className="truncate text-muted">{component.summary}</span>
            <ComponentBadge status={component.status} />
          </span>
        </li>
      ))}
    </ul>
  )
}

export default function DashboardPage() {
  const api = useApi()
  const { mode } = useMode()
  const titles = useCaseTitles()
  const status = useQuery({
    queryKey: ['system-status'],
    queryFn: ({ signal }) => api.systemStatus(signal),
    retry: false,
  })
  const overview = useQuery({
    queryKey: ['overview'],
    queryFn: ({ signal }) => api.overview(signal),
    refetchInterval: 15_000,
  })
  const recent = useQuery({
    queryKey: ['runs', 'recent'],
    queryFn: ({ signal }) => api.listRuns({ limit: 8 }, signal),
    refetchInterval: 10_000,
  })

  return (
    <div className="space-y-6">
      <PageHeader
        title="Dashboard"
        description="Counts and statuses below come from the API. Nothing is estimated or invented."
        actions={
          <>
            <LinkButton
              to="/cases/new"
              variant="primary"
              icon={<FilePlus2 aria-hidden className="size-4" />}
            >
              New case
            </LinkButton>
            <LinkButton
              to="/runs"
              icon={<PlayCircle aria-hidden className="size-4" />}
            >
              Runs
            </LinkButton>
            <LinkButton
              to="/legislation"
              icon={<BookOpen aria-hidden className="size-4" />}
            >
              Legal library
            </LinkButton>
          </>
        }
      />

      <Notice tone="neutral" role="note">
        JUDGE is a research prototype for human-centred judicial decision
        support. Outputs need review by a judicial officer and are never
        decisions. The corpus holds three Queensland Acts only: no case law or
        precedent.
      </Notice>

      {overview.isPending ? (
        <Loading label="Loading case and run counts…" />
      ) : overview.isError ? (
        <ErrorState
          error={overview.error}
          context="Counts unavailable"
          onRetry={() => void overview.refetch()}
        />
      ) : (
        <Counts overview={overview.data} />
      )}

      <div className="grid gap-6 2xl:grid-cols-[minmax(0,2fr)_minmax(22rem,1fr)]">
        <Section
          title="Recent runs"
          actions={
            <Link
              to="/runs"
              className="text-sm font-medium text-accent hover:underline"
            >
              All runs
            </Link>
          }
        >
          {recent.isPending ? (
            <Loading />
          ) : recent.isError ? (
            <ErrorState
              error={recent.error}
              onRetry={() => void recent.refetch()}
            />
          ) : recent.data.items.length === 0 ? (
            <EmptyState
              title="No runs yet"
              action={
                <LinkButton to="/cases" variant="primary">
                  Choose a case to run
                </LinkButton>
              }
            >
              Start a workflow from a case.
            </EmptyState>
          ) : (
            <RunTable
              runs={recent.data.items}
              caption="Recent runs"
              caseTitles={titles}
            />
          )}
        </Section>

        <div className="space-y-6">
          <Section
            title="System status"
            description={
              status.data
                ? `Checked ${formatDateTime(status.data.checked_at)}${mode === 'demo' ? ' (recorded during fixture capture)' : ''}`
                : undefined
            }
            actions={
              <Link
                to="/settings"
                className="text-sm font-medium text-accent hover:underline"
              >
                Details
              </Link>
            }
          >
            {status.isPending ? (
              <Loading label="Checking components…" />
            ) : status.isError ? (
              <ErrorState
                error={status.error}
                context="Status unavailable"
                onRetry={() => void status.refetch()}
              />
            ) : (
              <StatusSummary status={status.data} />
            )}
          </Section>
          {overview.data && (
            <Section title="Breakdown">
              <RunBreakdown overview={overview.data} />
            </Section>
          )}
        </div>
      </div>
    </div>
  )
}
