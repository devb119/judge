import { useQueries, useQuery } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router'
import type { Comparability, FinalReport, RunDetail } from '../../api/types'
import { useApi, useMode } from '../../app/mode'
import { RunStatusBadge } from '../../components/status'
import {
  Badge,
  Checkbox,
  EmptyState,
  ErrorState,
  Loading,
  Notice,
  PageHeader,
  Section,
  Table,
  td,
  th,
} from '../../components/ui'
import {
  elapsedMs,
  formatCost,
  formatDuration,
  formatNumber,
  humanise,
  shortId,
} from '../../lib/format'
import { replayOfRun } from '../../lib/replay'
import { PROFILE_LABELS } from '../../lib/workflow'
import { ModeBadge, ProviderBadge, ReplayBadge, useCaseTitles } from './shared'

type Row = [string, (run: RunDetail, report: FinalReport | null) => ReactNode]

const count = (value: unknown[] | undefined) =>
  value ? formatNumber(value.length) : '—'

const ROWS: Row[] = [
  ['Status', (r) => <RunStatusBadge status={r.status} />],
  [
    'Provenance',
    (r) => {
      const replay = replayOfRun(r)
      return replay ? (
        <span>
          <ReplayBadge />
          <span className="mt-0.5 block text-xs text-muted">
            Outputs of recorded run {shortId(replay.source.run_id)}
            {replay.dossier_matches_source
              ? ''
              : '; the dossier differs from the recording'}
          </span>
        </span>
      ) : (
        'Recorded run (not a replay)'
      )
    },
  ],
  [
    'Revision',
    (r) => (
      <Link
        to={`/cases/${r.case_id}/revisions/${r.revision_id}`}
        className="text-accent hover:underline"
      >
        Revision {r.revision_number}
      </Link>
    ),
  ],
  ['Profile', (r) => PROFILE_LABELS[r.profile] ?? r.profile],
  ['Mode', (r) => <ModeBadge mode={r.mode} />],
  ['Provider', (r) => <ProviderBadge provider={r.provider} model={r.model} />],
  ['Retrieval', (r) => humanise(r.retrieval_mode)],
  ['Termination', (r) => humanise(r.termination_reason)],
  ['Agent executions', (r) => formatNumber(r.agent_executions)],
  ['Tool calls', (r) => formatNumber(r.tool_calls)],
  [
    'Input tokens',
    (r) =>
      r.input_tokens !== null
        ? `${formatNumber(r.input_tokens)} reported`
        : `${formatNumber(r.estimated_input_tokens)} estimated`,
  ],
  ['Duration', (r) => formatDuration(elapsedMs(r.started_at, r.finished_at))],
  ['Cost', (r) => formatCost(r.estimated_cost_usd, r.cost_basis)],
  [
    'Final analysis',
    (_, rep) =>
      rep
        ? rep.final_analysis.status === 'verified-structure'
          ? 'Structure checked'
          : humanise(rep.final_analysis.status)
        : 'No report',
  ],
  ['Clarification requests', (_, rep) => count(rep?.clarifications)],
  ['Rebuttals', (_, rep) => count(rep?.rebuttals)],
  ['Recorded disagreements', (_, rep) => count(rep?.disagreements)],
  ['Unresolved issues', (_, rep) => count(rep?.unresolved_issues)],
  [
    'Verification findings',
    (_, rep) => {
      if (!rep) return '—'
      const by = rep.verification_findings.reduce<Record<string, number>>(
        (acc, f) => {
          acc[f.severity] = (acc[f.severity] ?? 0) + 1
          return acc
        },
        {},
      )
      const parts = Object.entries(by).map(([k, v]) => `${v} ${k}`)
      return parts.length ? parts.join(', ') : 'None'
    },
  ],
  ['Limitations', (_, rep) => count(rep?.limitations)],
  ['Authorities cited', (_, rep) => count(rep?.authorities)],
  [
    'Simulated finding',
    (r, rep) =>
      r.mode !== 'research'
        ? 'Not produced (assistance)'
        : rep?.simulated_finding
          ? rep.simulated_finding.permitted
            ? humanise(rep.simulated_finding.value)
            : 'Withheld'
          : '—',
  ],
]

export default function ComparePage() {
  const api = useApi()
  const titles = useCaseTitles()
  const [params, setParams] = useSearchParams()
  const ids = (params.get('runs') ?? '').split(',').filter(Boolean).slice(0, 4)

  const runs = useQueries({
    queries: ids.map((id) => ({
      queryKey: ['run', id],
      queryFn: ({ signal }: { signal: AbortSignal }) => api.getRun(id, signal),
    })),
  })
  const reports = useQueries({
    queries: ids.map((id, index) => ({
      queryKey: ['report', id],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        api.getReport(id, signal),
      enabled: Boolean(runs[index]?.data?.report_available),
      staleTime: Infinity,
    })),
  })
  const firstCase = runs[0]?.data?.case_id
  const candidates = useQuery({
    queryKey: ['runs', { case_id: firstCase, compare: true }],
    queryFn: ({ signal }) =>
      api.listRuns({ case_id: firstCase, limit: 100 }, signal),
    enabled: Boolean(firstCase) && ids.length < 4,
  })

  const setIds = (next: string[]) =>
    setParams({ runs: next.join(',') }, { replace: true })

  if (ids.length === 0)
    return (
      <EmptyState title="No runs selected">
        Select runs from the{' '}
        <Link to="/runs" className="text-accent underline">
          run history
        </Link>{' '}
        to compare.
      </EmptyState>
    )
  if (runs.some((q) => q.isPending)) return <Loading label="Loading runs…" />
  const failed = runs.find((q) => q.isError)
  if (failed) return <ErrorState error={failed.error} />
  const details = runs.map((q) => q.data!)
  const sameCase = new Set(details.map((r) => r.case_id)).size === 1
  const available = (candidates.data?.items ?? []).filter(
    (r) => !ids.includes(r.id),
  )

  return (
    <div className="space-y-5">
      <PageHeader
        title="Compare runs"
        description="Recorded configuration, usage and outcome records side by side."
      />
      <Notice tone="neutral">
        Differences describe what each run recorded. A longer, more expensive or
        more elaborate workflow is not assumed to be more accurate, and no run
        is ranked.
      </Notice>
      {!sameCase && (
        <Notice tone="warning">These runs belong to different cases.</Notice>
      )}
      {details.some((r) => replayOfRun(r)) && (
        <Notice tone="warning">
          At least one run is a demo replay of recorded outputs. Replays are not
          independent observations and say nothing about how the configuration
          would behave.
        </Notice>
      )}
      {ids.length >= 2 && <ComparabilityPanel ids={ids} />}
      <Section>
        <Table caption="Run comparison">
          <thead>
            <tr>
              <th className={th}>Attribute</th>
              {details.map((r) => (
                <th key={r.id} className={th}>
                  <Link
                    to={`/runs/${r.id}`}
                    className="mono text-accent hover:underline"
                  >
                    {shortId(r.id)}
                  </Link>
                  <span className="block font-normal text-muted">
                    {titles.get(r.case_id) ?? shortId(r.case_id)}
                  </span>
                  <button
                    type="button"
                    className="mt-1 text-xs font-normal text-accent hover:underline"
                    onClick={() => setIds(ids.filter((id) => id !== r.id))}
                  >
                    Remove<span className="sr-only"> run {shortId(r.id)}</span>
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {ROWS.map(([label, render]) => (
              <tr key={label}>
                <th scope="row" className={`${td} font-medium text-muted`}>
                  {label}
                </th>
                {details.map((r, i) => (
                  <td key={r.id} className={td}>
                    {render(r, reports[i]?.data?.report ?? null)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </Table>
      </Section>
      {ids.length < 4 && available.length > 0 && (
        <Section title="Add a run from this case">
          <div className="flex flex-wrap items-end gap-2">
            <label htmlFor="add-run" className="sr-only">
              Run to add
            </label>
            <select
              id="add-run"
              className="field-input w-96"
              defaultValue=""
              onChange={(event) => {
                if (event.target.value) setIds([...ids, event.target.value])
              }}
            >
              <option value="">Choose a run…</option>
              {available.map((r) => (
                <option key={r.id} value={r.id}>
                  {shortId(r.id)} — r{r.revision_number},{' '}
                  {PROFILE_LABELS[r.profile]}, {humanise(r.status)}
                </option>
              ))}
            </select>
          </div>
        </Section>
      )}
    </div>
  )
}

const VERDICT: Record<
  Comparability['verdict'],
  { label: string; tone: 'neutral' | 'warning' | 'danger' }
> = {
  'identical-configuration': {
    label: 'Identical recorded configuration',
    tone: 'neutral',
  },
  'differs-only-in-intended': {
    label: 'Differs only in the intended dimensions',
    tone: 'neutral',
  },
  confounded: { label: 'Confounded', tone: 'warning' },
  'not-comparable': { label: 'Not comparable', tone: 'danger' },
}

/**
 * The backend comparability check: which recorded dimensions differ, and
 * whether each difference was intended. Sharing a case is never enough.
 */
function ComparabilityPanel({ ids }: { ids: string[] }) {
  const api = useApi()
  const { mode } = useMode()
  const [intended, setIntended] = useState<string[]>([])
  const catalogue = useQuery({
    queryKey: ['evaluation', 'conditions'],
    queryFn: ({ signal }) => api.evaluationConditions(signal),
    enabled: mode === 'connected',
    staleTime: Infinity,
  })
  const check = useQuery({
    queryKey: ['comparability', ids, intended],
    queryFn: ({ signal }) =>
      api.comparability({ run_ids: ids, intended }, signal),
    enabled: mode === 'connected',
  })
  if (mode === 'demo')
    return (
      <Notice tone="neutral" title="Comparability check">
        The comparability check runs on the backend and is available in
        Connected Mode. Sharing a case does not make runs comparable.
      </Notice>
    )
  const result = check.data
  return (
    <Section
      title="Comparability"
      description="Recorded dimensions that differ between these runs. Mark the dimensions you meant to vary; every other difference is a confound."
    >
      {catalogue.data && (
        <details className="mb-3">
          <summary className="cursor-pointer text-sm text-accent">
            Intended differences ({intended.length})
          </summary>
          <fieldset className="mt-2 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
            <legend className="sr-only">Intended differences</legend>
            {catalogue.data.comparability_dimensions.map((d) => (
              <Checkbox
                key={d}
                id={`intended-${d}`}
                label={humanise(d)}
                checked={intended.includes(d)}
                onChange={(on) =>
                  setIntended((x) =>
                    on ? [...x, d] : x.filter((y) => y !== d),
                  )
                }
              />
            ))}
          </fieldset>
        </details>
      )}
      {check.isPending ? (
        <Loading label="Checking comparability…" />
      ) : check.isError ? (
        <ErrorState error={check.error} onRetry={() => check.refetch()} />
      ) : result ? (
        <div className="space-y-3" role="status">
          <p className="text-sm">
            <Badge tone={VERDICT[result.verdict].tone}>
              {VERDICT[result.verdict].label}
            </Badge>{' '}
            {result.summary}
          </p>
          {result.differences.length > 0 && (
            <Table caption="Differences between runs">
              <thead>
                <tr>
                  <th className={th}>Dimension</th>
                  <th className={th}>Group</th>
                  <th className={th}>Classification</th>
                  <th className={th}>Values</th>
                </tr>
              </thead>
              <tbody>
                {result.differences.map((d) => (
                  <tr key={d.dimension}>
                    <th scope="row" className={`${td} font-medium`}>
                      {d.label}
                    </th>
                    <td className={td}>{humanise(d.group)}</td>
                    <td className={td}>
                      <Badge
                        tone={
                          d.classification === 'intended'
                            ? 'neutral'
                            : 'warning'
                        }
                      >
                        {humanise(d.classification)}
                      </Badge>
                    </td>
                    <td className={`${td} mono text-xs break-all`}>
                      {d.values
                        .map((v) =>
                          typeof v === 'string' ? v : JSON.stringify(v),
                        )
                        .join(' | ')}
                    </td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
          {(result.notes ?? []).length > 0 && (
            <ul className="list-disc pl-5 text-sm text-muted">
              {(result.notes ?? []).map((n) => (
                <li key={n}>{n}</li>
              ))}
            </ul>
          )}
        </div>
      ) : null}
    </Section>
  )
}
