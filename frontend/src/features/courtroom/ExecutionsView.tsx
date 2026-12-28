import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import type { ExecutionSummary } from '../../api/types'
import { useApi } from '../../app/mode'
import { RoleBadge } from '../../components/status'
import {
  Badge,
  Dialog,
  EmptyState,
  ErrorState,
  KeyValues,
  Loading,
  Table,
  td,
  th,
} from '../../components/ui'
import {
  formatDateTime,
  formatDuration,
  formatNumber,
  humanise,
} from '../../lib/format'
import { taskLabel } from '../../lib/roles'
import { stageLabel } from '../../lib/workflow'

function ExecutionDetailPanel({
  runId,
  executionId,
}: {
  runId: string
  executionId: string
}) {
  const api = useApi()
  const detail = useQuery({
    queryKey: ['execution', runId, executionId],
    queryFn: ({ signal }) => api.getAgent(runId, executionId, signal),
    staleTime: Infinity,
  })
  if (detail.isPending) return <Loading />
  if (detail.isError) return <ErrorState error={detail.error} />
  const r = detail.data.record
  return (
    <div className="space-y-4">
      <KeyValues
        items={[
          ['Role', <RoleBadge key="r" role={r.role} />],
          [
            'Task',
            `${taskLabel(r.task)}${r.round ? `, round ${r.round}` : ''}`,
          ],
          ['Stage', stageLabel(r.stage)],
          ['Status', humanise(r.status)],
          ['Attempt', r.attempt ?? 1],
          ['Critical', r.critical ? 'Yes' : 'No'],
          ['Provider', `${r.provider ?? '—'}${r.model ? ` · ${r.model}` : ''}`],
          ['Prompt version', r.prompt_version ?? '—'],
          ['Duration', formatDuration(r.duration_ms)],
          ['Usage basis', humanise(r.usage_basis ?? 'unknown')],
          ['Started', formatDateTime(r.started_at)],
          ['Finished', formatDateTime(r.finished_at)],
          ...(r.error_code
            ? ([
                [
                  'Error',
                  `${humanise(r.error_code)}${r.error_message ? `: ${r.error_message}` : ''}`,
                ],
              ] as [string, string][])
            : []),
        ]}
      />
      {(r.tools ?? []).length > 0 && (
        <section>
          <h3 className="mb-1 text-sm font-semibold">Tools (read-only)</h3>
          <ul className="text-sm">
            {(r.tools ?? []).map((tool) => (
              <li key={tool.name}>
                <span className="mono">{tool.name}</span>: {tool.ok ?? 0}{' '}
                succeeded
                {tool.error ? `, ${tool.error} failed` : ''}
              </li>
            ))}
          </ul>
        </section>
      )}
      {r.context && (
        <section>
          <h3 className="mb-1 text-sm font-semibold">Context supplied</h3>
          <p className="text-sm text-muted">
            {r.context.included_submission_ids?.length ?? 0} earlier
            submissions, {r.context.included_finding_ids?.length ?? 0}{' '}
            verification findings, about{' '}
            {formatNumber(r.context.estimated_tokens)} of{' '}
            {formatNumber(r.context.budget_tokens)} tokens
            {(r.context.omitted ?? []).length
              ? `; ${(r.context.omitted ?? []).length} items omitted for budget`
              : ''}
            .
          </p>
        </section>
      )}
      {((r.warnings ?? []).length > 0 ||
        (r.coverage_codes ?? []).length > 0) && (
        <section>
          <h3 className="mb-1 text-sm font-semibold">Warnings and coverage</h3>
          <ul className="list-disc pl-5 text-sm">
            {(r.coverage_codes ?? []).map((c) => (
              <li key={c} className="mono text-xs">
                {c}
              </li>
            ))}
            {(r.warnings ?? []).map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </section>
      )}
      <p className="text-xs text-muted">
        Prompts and private reasoning are not stored or shown; only the
        structured output and its checks are recorded.
      </p>
    </div>
  )
}

export function ExecutionsView({
  runId,
  executions,
  isPending,
  error,
}: {
  runId: string
  executions: ExecutionSummary[]
  isPending: boolean
  error: unknown
}) {
  const [selected, setSelected] = useState<ExecutionSummary | null>(null)
  if (isPending) return <Loading />
  if (error) return <ErrorState error={error} />
  if (executions.length === 0)
    return <EmptyState title="No agent executions yet" />
  return (
    <>
      <Table caption="Agent executions in order">
        <thead>
          <tr>
            <th className={th}>#</th>
            <th className={th}>Role</th>
            <th className={th}>Task</th>
            <th className={th}>Stage</th>
            <th className={th}>Status</th>
            <th className={th}>Duration</th>
            <th className={th}>Tokens</th>
            <th className={th}>
              <span className="sr-only">Details</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {[...executions]
            .sort((a, b) => a.ordinal - b.ordinal)
            .map((e) => (
              <tr key={e.id}>
                <td className={`${td} tabular-nums text-muted`}>{e.ordinal}</td>
                <td className={td}>
                  <RoleBadge role={e.role} />
                </td>
                <td className={td}>
                  {taskLabel(e.task)}
                  {e.round ? ` (round ${e.round})` : ''}
                  {e.attempt > 1 && (
                    <Badge className="ml-1">Attempt {e.attempt}</Badge>
                  )}
                </td>
                <td className={`${td} text-muted`}>{stageLabel(e.stage)}</td>
                <td className={td}>
                  <Badge
                    tone={
                      e.status === 'completed'
                        ? 'neutral'
                        : e.status === 'failed'
                          ? 'danger'
                          : 'warning'
                    }
                  >
                    {humanise(e.status)}
                  </Badge>
                  {e.error_code && (
                    <span className="mt-0.5 block text-xs text-danger">
                      {humanise(e.error_code)}
                    </span>
                  )}
                </td>
                <td className={`${td} tabular-nums`}>
                  {formatDuration(e.duration_ms)}
                </td>
                <td className={`${td} text-xs text-muted`}>
                  {e.input_tokens !== null
                    ? `${formatNumber(e.input_tokens)} in`
                    : humanise(e.usage_basis)}
                </td>
                <td className={td}>
                  <button
                    type="button"
                    className="text-sm font-medium text-accent hover:underline"
                    onClick={() => setSelected(e)}
                  >
                    Details
                    <span className="sr-only"> for execution {e.ordinal}</span>
                  </button>
                </td>
              </tr>
            ))}
        </tbody>
      </Table>
      <Dialog
        open={Boolean(selected)}
        onClose={() => setSelected(null)}
        wide
        title={
          selected
            ? `Execution ${selected.ordinal}: ${humanise(selected.role)}`
            : ''
        }
      >
        {selected && (
          <ExecutionDetailPanel runId={runId} executionId={selected.id} />
        )}
      </Dialog>
    </>
  )
}
