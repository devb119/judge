/* eslint-disable react-refresh/only-export-components */
import type { ReactNode } from 'react'
import type {
  Analysis,
  ExperimentStatus,
  ExperimentSummary,
  MetricSummary,
} from '../../api/types'
import { useMode } from '../../app/mode'
import { Badge, Notice, type Tone } from '../../components/ui'
import { humanise } from '../../lib/format'

export const EXPERIMENT_STATUS: Record<
  ExperimentStatus,
  { label: string; tone: Tone }
> = {
  planned: { label: 'Planned', tone: 'neutral' },
  running: { label: 'Running', tone: 'info' },
  cancel_requested: { label: 'Cancelling', tone: 'warning' },
  cancelled: { label: 'Cancelled', tone: 'warning' },
  completed: { label: 'Completed', tone: 'neutral' },
  budget_exhausted: { label: 'Budget exhausted', tone: 'warning' },
  halted: { label: 'Halted', tone: 'danger' },
}

export function ExperimentStatusBadge({ status }: { status: string }) {
  const meta = EXPERIMENT_STATUS[status as ExperimentStatus]
  return (
    <Badge tone={meta?.tone ?? 'neutral'}>
      {meta?.label ?? humanise(status)}
    </Badge>
  )
}

export const OBSERVATION_TONE: Record<string, Tone> = {
  pending: 'neutral',
  queued: 'info',
  running: 'info',
  completed: 'neutral',
  completed_with_limitations: 'warning',
  partial: 'warning',
  failed: 'danger',
  interrupted: 'danger',
  cancelled: 'warning',
  budget_exhausted: 'warning',
  not_run: 'warning',
}

export function ObservationStatusBadge({ status }: { status: string }) {
  return (
    <Badge tone={OBSERVATION_TONE[status] ?? 'neutral'}>
      {humanise(status)}
    </Badge>
  )
}

export function ProviderLabel({
  provider,
  paid,
}: Pick<ExperimentSummary, 'provider' | 'paid'>) {
  return provider === 'mock' ? (
    <Badge tone="neutral" title="Deterministic fixtures; no legal analysis">
      Mock provider (offline)
    </Badge>
  ) : (
    <Badge tone="warning">
      {paid ? 'Live provider (paid)' : 'Live provider'}
    </Badge>
  )
}

const EVIDENCE: Record<string, { label: string; tone: Tone; text: string }> = {
  'engineering-validation': {
    label: 'Engineering validation',
    tone: 'warning',
    text: 'These results validate the evaluation pipeline. They say nothing about the quality of legal reasoning.',
  },
  exploratory: {
    label: 'Exploratory',
    tone: 'warning',
    text: 'Exploratory results generate hypotheses. They are not confirmatory evidence.',
  },
  'confirmatory-requirements-not-met': {
    label: 'Confirmatory requirements not met',
    tone: 'warning',
    text: 'The experiment was planned as confirmatory but does not meet the protocol requirements. Treat it as exploratory.',
  },
  confirmatory: {
    label: 'Confirmatory (protocol requirements met)',
    tone: 'info',
    text: 'Meeting the protocol requirements does not establish legal correctness. Results still need human review.',
  },
}

export function EvidenceLabelNotice({ analysis }: { analysis: Analysis }) {
  const meta = EVIDENCE[analysis.evidence_label] ?? {
    label: humanise(analysis.evidence_label),
    tone: 'warning' as Tone,
    text: '',
  }
  return (
    <Notice
      tone={meta.tone}
      title={`Evidence level: ${meta.label}`}
      role="note"
    >
      <p>{meta.text}</p>
      {analysis.evidence_label_reasons.length > 0 && (
        <ul className="mt-1 list-disc pl-5">
          {analysis.evidence_label_reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      )}
      {analysis.weakest_annotation_status && (
        <p className="mt-1">
          Weakest benchmark annotation status:{' '}
          <strong>{humanise(analysis.weakest_annotation_status)}</strong>
          {analysis.weakest_annotation_status !== 'expert-reviewed' &&
            ' — reference labels have not been reviewed by legal experts.'}
        </p>
      )}
    </Notice>
  )
}

/** Shown on every evaluation page in Demo Mode. */
export function DemoEvaluationNotice() {
  const { mode } = useMode()
  if (mode !== 'demo') return null
  return (
    <Notice
      tone="warning"
      title="Demo Mode: recorded evaluation data"
      role="note"
    >
      These records were captured from a connected backend running the offline
      mock provider. They are read-only. Demo Mode cannot plan, start, score or
      export experiments, and recorded outputs are never used as experimental
      observations.
    </Notice>
  )
}

export const METRIC_LABELS: Record<string, string> = {
  invalid_reference_rate: 'Invalid reference rate',
  issue_recall_automatic: 'Issue recall (automatic, lexical)',
  completed: 'Completed',
  uncertainty_disclosed: 'Uncertainty disclosed',
  authority_resolution_rate: 'Authority resolution rate',
  wrong_version_rate: 'Wrong-version citation rate',
  expected_authority_recall: 'Expected authority recall',
  labelled_authority_precision: 'Labelled authority precision',
  intermediate_evidence_id_validity: 'Intermediate evidence ID validity',
  final_evidence_id_validity: 'Final evidence ID validity',
}

/** Metrics where a lower value is the desirable direction. */
export const LOWER_IS_BETTER = new Set([
  'invalid_reference_rate',
  'wrong_version_rate',
  'forbidden_output',
  'unsourced_fact_rate',
])

export const metricLabel = (key: string) => METRIC_LABELS[key] ?? humanise(key)

export function formatValue(value: unknown, digits = 3): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'number')
    return Number.isInteger(value) ? String(value) : value.toFixed(digits)
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  return String(value)
}

export function formatP(value: number | null | undefined): string {
  if (value === null || value === undefined) return 'Not computed'
  return value < 0.001 ? '< 0.001' : value.toFixed(3)
}

/* Charts: hand-rolled SVG with text equivalents. */

const PALETTE = [
  '#1f4e79',
  '#a15c00',
  '#3d7a4a',
  '#6b4c9a',
  '#8a3b3b',
  '#2f6f73',
]

export function conditionColour(index: number) {
  return PALETTE[index % PALETTE.length]
}

/**
 * Median with interquartile range and min–max whiskers for each condition on
 * one 0–1 metric. Points are descriptive; no condition is highlighted.
 */
export function RangeChart({
  metric,
  rows,
}: {
  metric: string
  rows: { condition: string; summary: MetricSummary | undefined }[]
}) {
  const width = 560
  const rowHeight = 30
  const left = 190
  const right = 24
  const top = 22
  const height = top + rows.length * rowHeight + 24
  const x = (v: number) =>
    left + Math.max(0, Math.min(1, v)) * (width - left - right)
  const ticks = [0, 0.25, 0.5, 0.75, 1]
  const titleId = `chart-${metric}`
  return (
    <figure className="overflow-x-auto">
      <svg
        role="img"
        aria-labelledby={titleId}
        viewBox={`0 0 ${width} ${height}`}
        className="w-full max-w-2xl"
      >
        <title id={titleId}>
          {`${metricLabel(metric)}: median, interquartile range and range per condition`}
        </title>
        {ticks.map((t) => (
          <g key={t}>
            <line
              x1={x(t)}
              x2={x(t)}
              y1={top - 6}
              y2={height - 20}
              stroke="#d8dbe0"
            />
            <text
              x={x(t)}
              y={height - 6}
              textAnchor="middle"
              fontSize="11"
              fill="#5b6270"
            >
              {t}
            </text>
          </g>
        ))}
        {rows.map(({ condition, summary }, i) => {
          const y = top + i * rowHeight + rowHeight / 2
          const has = summary && summary.median !== null && summary.n > 0
          return (
            <g key={condition}>
              <text
                x={left - 8}
                y={y + 4}
                textAnchor="end"
                fontSize="12"
                fill="#1c2430"
              >
                {condition}
              </text>
              {has ? (
                <>
                  <line
                    x1={x(summary.minimum ?? 0)}
                    x2={x(summary.maximum ?? 0)}
                    y1={y}
                    y2={y}
                    stroke={conditionColour(i)}
                    strokeWidth="1.5"
                  />
                  <rect
                    x={x(summary.q1 ?? 0)}
                    y={y - 7}
                    width={Math.max(2, x(summary.q3 ?? 0) - x(summary.q1 ?? 0))}
                    height={14}
                    fill={conditionColour(i)}
                    fillOpacity="0.25"
                    stroke={conditionColour(i)}
                  />
                  <circle
                    cx={x(summary.median ?? 0)}
                    cy={y}
                    r={4}
                    fill={conditionColour(i)}
                  />
                </>
              ) : (
                <text x={left + 4} y={y + 4} fontSize="11" fill="#5b6270">
                  No observations with this metric
                </text>
              )}
            </g>
          )
        })}
      </svg>
      <figcaption className="mt-1 text-xs text-muted">
        Dot: median; box: interquartile range; line: minimum to maximum. n and
        missing counts are in the table. No condition is ranked.
      </figcaption>
    </figure>
  )
}

/** Usage against a quality metric, one point per condition. Higher usage is
 *  not assumed to be better or worse. */
export function UsageScatter({
  points,
  metric,
}: {
  points: { condition: string; tokens: number | null; value: number | null }[]
  metric: string
}) {
  const valid = points.filter(
    (p): p is { condition: string; tokens: number; value: number } =>
      p.tokens !== null && p.value !== null,
  )
  if (valid.length === 0)
    return <p className="text-sm text-muted">No points to plot.</p>
  const width = 560
  const height = 260
  const pad = { l: 56, r: 20, t: 16, b: 40 }
  const maxT = Math.max(...valid.map((p) => p.tokens)) * 1.1 || 1
  const x = (t: number) => pad.l + (t / maxT) * (width - pad.l - pad.r)
  const y = (v: number) =>
    height - pad.b - Math.max(0, Math.min(1, v)) * (height - pad.t - pad.b)
  const titleId = `scatter-${metric}`
  return (
    <figure className="overflow-x-auto">
      <svg
        role="img"
        aria-labelledby={titleId}
        viewBox={`0 0 ${width} ${height}`}
        className="w-full max-w-2xl"
      >
        <title id={titleId}>
          {`Mean input tokens against ${metricLabel(metric)} per condition`}
        </title>
        <line
          x1={pad.l}
          x2={width - pad.r}
          y1={height - pad.b}
          y2={height - pad.b}
          stroke="#8b93a1"
        />
        <line
          x1={pad.l}
          x2={pad.l}
          y1={pad.t}
          y2={height - pad.b}
          stroke="#8b93a1"
        />
        {[0, 0.5, 1].map((v) => (
          <text
            key={v}
            x={pad.l - 6}
            y={y(v) + 4}
            textAnchor="end"
            fontSize="11"
            fill="#5b6270"
          >
            {v}
          </text>
        ))}
        <text
          x={(width + pad.l) / 2}
          y={height - 8}
          textAnchor="middle"
          fontSize="11"
          fill="#5b6270"
        >
          Mean input tokens per run
        </text>
        {valid.map((p, i) => (
          <g key={p.condition}>
            <circle
              cx={x(p.tokens)}
              cy={y(p.value)}
              r={5}
              fill={conditionColour(i)}
            />
            <text
              x={x(p.tokens) + 8}
              y={y(p.value) - 6}
              fontSize="11"
              fill="#1c2430"
            >
              {p.condition}
            </text>
          </g>
        ))}
      </svg>
      <figcaption className="mt-1 text-xs text-muted">
        Higher token use does not imply better legal analysis.
      </figcaption>
    </figure>
  )
}

export function Hash({
  value,
}: {
  value: string | null | undefined
}): ReactNode {
  if (!value) return '—'
  return (
    <span className="mono break-all" title={value}>
      {value.slice(0, 16)}…
    </span>
  )
}
