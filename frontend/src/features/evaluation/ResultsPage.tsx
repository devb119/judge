import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useParams } from 'react-router'
import type { Analysis } from '../../api/types'
import { useApi } from '../../app/mode'
import {
  EmptyState,
  ErrorState,
  KeyValues,
  Loading,
  Notice,
  PageHeader,
  Section,
  Table,
  td,
  th,
} from '../../components/ui'
import { formatDateTime, formatNumber, humanise } from '../../lib/format'
import {
  DemoEvaluationNotice,
  EvidenceLabelNotice,
  formatP,
  formatValue,
  Hash,
  LOWER_IS_BETTER,
  metricLabel,
  RangeChart,
  UsageScatter,
} from './shared'

const PRIMARY = [
  'invalid_reference_rate',
  'issue_recall_automatic',
  'completed',
  'uncertainty_disclosed',
]

export default function ResultsPage() {
  const api = useApi()
  const { experimentId = '' } = useParams()
  const results = useQuery({
    queryKey: ['evaluation', 'results', experimentId],
    queryFn: ({ signal }) => api.experimentResults(experimentId, signal),
  })
  const view = useQuery({
    queryKey: ['evaluation', 'experiment', experimentId],
    queryFn: ({ signal }) => api.getExperiment(experimentId, signal),
  })

  if (results.isPending || view.isPending)
    return <Loading label="Loading results…" />
  if (results.isError) return <ErrorState error={results.error} />
  if (view.isError) return <ErrorState error={view.error} />
  const experiment = view.data.experiment
  const analysis = results.data.analysis as Analysis | null

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow={
          <Link
            to={`/evaluation/experiments/${experiment.id}`}
            className="text-accent hover:underline"
          >
            {experiment.name}
          </Link>
        }
        title="Results"
        description="Descriptive summaries per condition and paired comparisons at the case level. No condition is declared better overall."
      />
      <DemoEvaluationNotice />
      {!analysis ? (
        <EmptyState title="Not scored yet">
          Score the experiment once scheduling has finished.
        </EmptyState>
      ) : (
        <AnalysisView
          analysis={analysis}
          scoreSet={results.data.score_set_id}
          scoredAt={results.data.scored_at}
          contentSha={results.data.content_sha256}
          metricsVersion={results.data.metrics_version}
        />
      )}
    </div>
  )
}

function AnalysisView({
  analysis,
  scoreSet,
  scoredAt,
  contentSha,
  metricsVersion,
}: {
  analysis: Analysis
  scoreSet: string | null
  scoredAt: string | null
  contentSha: string | null
  metricsVersion: string | null
}) {
  const conditions = Object.keys(analysis.conditions)
  const metrics = Array.from(
    new Set(
      conditions.flatMap((c) =>
        Object.keys(analysis.conditions[c]?.metrics ?? {}),
      ),
    ),
  )
  const [metric, setMetric] = useState(PRIMARY[0])
  const acc = analysis.accounting

  return (
    <>
      <EvidenceLabelNotice analysis={analysis} />
      <div className="grid gap-5 lg:grid-cols-2">
        <Section title="Score set">
          <KeyValues
            items={[
              ['Score set', <Hash key="s" value={scoreSet} />],
              ['Content SHA-256', <Hash key="c" value={contentSha} />],
              ['Metrics version', metricsVersion ?? '—'],
              ['Analysis version', analysis.analysis_version],
              ['Scored', formatDateTime(scoredAt)],
              ['Unit of analysis', analysis.unit_of_analysis],
            ]}
          />
        </Section>
        <Section
          title="Observation accounting"
          description="Nothing is dropped silently: every planned observation is counted here."
        >
          <KeyValues
            items={[
              ['Planned', formatNumber(acc.planned)],
              ...Object.entries(acc.by_status).map(
                ([k, v]) => [humanise(k), formatNumber(v)] as [string, string],
              ),
              ['Excluded', formatNumber(acc.excluded.length)],
              ['Not run', formatNumber(acc.not_run.length)],
              ['Without a report', formatNumber(acc.without_report.length)],
            ]}
          />
          {acc.excluded.length > 0 && (
            <ul className="mt-2 list-disc pl-5 text-sm">
              {acc.excluded.map((x) => (
                <li key={x.observation_key}>
                  <span className="mono">{x.observation_key}</span>: {x.reason}
                </li>
              ))}
            </ul>
          )}
        </Section>
      </div>

      <Section
        title="Metric by condition"
        description="Case-level values (repetitions averaged)."
        actions={
          <div className="flex items-center gap-2">
            <label htmlFor="metric" className="text-sm text-muted">
              Metric
            </label>
            <select
              id="metric"
              className="field-input"
              value={metric}
              onChange={(e) => setMetric(e.target.value)}
            >
              {metrics.map((m) => (
                <option key={m} value={m}>
                  {metricLabel(m)}
                  {PRIMARY.includes(m) ? ' (primary)' : ''}
                </option>
              ))}
            </select>
          </div>
        }
      >
        <p className="mb-2 text-sm text-muted">
          {LOWER_IS_BETTER.has(metric)
            ? 'Lower values are the desirable direction for this metric.'
            : 'Higher values are the desirable direction for this metric.'}
        </p>
        <RangeChart
          metric={metric}
          rows={conditions.map((c) => ({
            condition: c,
            summary: analysis.conditions[c]?.metrics[metric],
          }))}
        />
        <Table caption={`${metricLabel(metric)} by condition`} className="mt-3">
          <thead>
            <tr>
              <th className={th}>Condition</th>
              <th className={th}>n</th>
              <th className={th}>Missing</th>
              <th className={th}>Mean</th>
              <th className={th}>Median</th>
              <th className={th}>IQR</th>
              <th className={th}>Pooled</th>
            </tr>
          </thead>
          <tbody>
            {conditions.map((c) => {
              const s = analysis.conditions[c]?.metrics[metric]
              return (
                <tr key={c}>
                  <th scope="row" className={`${td} font-medium`}>
                    {c}
                  </th>
                  <td className={td}>{s ? s.n : '—'}</td>
                  <td className={td}>{s ? s.missing : '—'}</td>
                  <td className={td}>{formatValue(s?.mean)}</td>
                  <td className={td}>{formatValue(s?.median)}</td>
                  <td className={td}>
                    {s && s.q1 !== null
                      ? `${formatValue(s.q1)}–${formatValue(s.q3)}`
                      : '—'}
                  </td>
                  <td className={td}>
                    {s?.pooled
                      ? `${s.pooled.numerator}/${s.pooled.denominator}`
                      : '—'}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </Table>
      </Section>

      <Section
        title="Paired comparisons"
        description="Differences are condition B minus condition A. p-values need at least 6 paired cases in 2 or more families; Holm correction applies to the primary family."
      >
        {analysis.comparisons.length === 0 ? (
          <p className="text-sm text-muted">No comparisons were specified.</p>
        ) : (
          <Table caption="Paired comparisons">
            <thead>
              <tr>
                <th className={th}>Metric</th>
                <th className={th}>A → B</th>
                <th className={th}>Pairs</th>
                <th className={th}>Mean difference</th>
                <th className={th}>95% CI (cluster bootstrap)</th>
                <th className={th}>Permutation p</th>
                <th className={th}>Holm p</th>
                <th className={th}>Note</th>
              </tr>
            </thead>
            <tbody>
              {analysis.comparisons.map((c) => (
                <tr key={`${c.metric}-${c.condition_a}-${c.condition_b}`}>
                  <td className={td}>
                    {metricLabel(c.metric)}
                    {c.family === 'primary' && (
                      <span className="block text-xs text-muted">Primary</span>
                    )}
                  </td>
                  <td className={td}>
                    {c.condition_a} → {c.condition_b}
                  </td>
                  <td className={td}>
                    {c.n_pairs}
                    <span className="block text-xs text-muted">
                      {c.n_clusters} families
                    </span>
                  </td>
                  <td className={td}>{formatValue(c.mean_difference)}</td>
                  <td className={td}>
                    {c.ci_low === null
                      ? 'Not computed'
                      : `${formatValue(c.ci_low)} to ${formatValue(c.ci_high)}`}
                  </td>
                  <td className={td}>{formatP(c.permutation_p)}</td>
                  <td className={td}>
                    {c.family === 'primary'
                      ? formatP(c.holm_p)
                      : 'Not in family'}
                  </td>
                  <td className={`${td} text-xs text-muted`}>{c.note ?? ''}</td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Section>

      {(analysis.manipulation_checks ?? []).length > 0 && (
        <Section
          title="Ablation manipulation checks"
          description="Whether each ablation changed any recorded workflow fact (executions, rounds, rebuttals, tool calls, tokens, blocking findings) relative to its reference."
        >
          <ul className="space-y-1 text-sm">
            {(analysis.manipulation_checks ?? []).map((c) => (
              <li key={c.condition}>
                <span className="font-medium">{c.condition}</span> vs{' '}
                {c.reference}:{' '}
                {c.effective === false ? (
                  <strong className="text-warn">
                    no observable effect — the comparison is uninformative
                  </strong>
                ) : c.effective ? (
                  'changed the workflow'
                ) : (
                  'not assessable'
                )}{' '}
                ({c.cases_with_workflow_change}/{c.paired_cases} paired cases)
              </li>
            ))}
          </ul>
        </Section>
      )}

      <Section
        title="Usage and outcomes"
        description="Mean input tokens per run against the selected metric."
      >
        <UsageScatter
          metric={metric}
          points={analysis.pareto.map((p) => ({
            condition: String(p.condition),
            tokens:
              typeof p.mean_input_tokens === 'number'
                ? p.mean_input_tokens
                : null,
            value:
              typeof p[`mean_${metric}`] === 'number'
                ? (p[`mean_${metric}`] as number)
                : null,
          }))}
        />
        <p className="mt-1 text-xs text-muted">
          Token basis:{' '}
          {Array.from(
            new Set(analysis.pareto.map((p) => String(p.token_basis))),
          ).join(', ')}
          . Only primary metrics are plotted.
        </p>
      </Section>

      <Notice tone="neutral" title="Notes" role="note">
        <ul className="list-disc pl-5">
          {analysis.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      </Notice>
    </>
  )
}
