import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useParams } from 'react-router'
import type { ObservationRecord } from '../../api/types'
import { useApi, useMode } from '../../app/mode'
import {
  Button,
  Dialog,
  ErrorState,
  Field,
  JsonBlock,
  KeyValues,
  LinkButton,
  Loading,
  Notice,
  PageHeader,
  Section,
  Table,
  td,
  th,
} from '../../components/ui'
import {
  formatDateTime,
  formatNumber,
  humanise,
  shortId,
} from '../../lib/format'
import { saveBlob } from '../../lib/links'
import {
  DemoEvaluationNotice,
  ExperimentStatusBadge,
  Hash,
  ObservationStatusBadge,
  ProviderLabel,
} from './shared'

const ACTIVE = new Set(['running', 'cancel_requested'])

export default function ExperimentDetailPage() {
  const api = useApi()
  const { mode } = useMode()
  const queryClient = useQueryClient()
  const { experimentId = '' } = useParams()
  const [excluding, setExcluding] = useState<ObservationRecord | null>(null)
  const [confirmSha, setConfirmSha] = useState('')

  const view = useQuery({
    queryKey: ['evaluation', 'experiment', experimentId],
    queryFn: ({ signal }) => api.getExperiment(experimentId, signal),
    refetchInterval: (q) =>
      q.state.data && ACTIVE.has(q.state.data.experiment.status) ? 3000 : false,
  })
  const observations = useQuery({
    queryKey: ['evaluation', 'observations', experimentId],
    queryFn: ({ signal }) => api.listObservations(experimentId, signal),
    refetchInterval: () =>
      view.data && ACTIVE.has(view.data.experiment.status) ? 3000 : false,
  })
  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: ['evaluation'] })

  const start = useMutation({
    mutationFn: (sha: string | null) => api.startExperiment(experimentId, sha),
    onSuccess: refresh,
  })
  const cancel = useMutation({
    mutationFn: () => api.cancelExperiment(experimentId),
    onSuccess: refresh,
  })
  const score = useMutation({
    mutationFn: () => api.scoreExperiment(experimentId),
    onSuccess: refresh,
  })
  const exporter = useMutation({
    mutationFn: () => api.exportExperiment(experimentId),
    onSuccess: (download) => saveBlob(download.blob, download.filename),
  })

  if (view.isPending) return <Loading label="Loading experiment…" />
  if (view.isError)
    return <ErrorState error={view.error} onRetry={() => view.refetch()} />
  const { experiment: e, usage } = view.data
  const canStart =
    mode === 'connected' &&
    ['planned', 'running', 'budget_exhausted', 'halted'].includes(e.status)
  const needsPaid = e.paid && !e.paid_confirmed_at
  const terminal = !ACTIVE.has(e.status) && e.status !== 'planned'

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow={<span className="mono">{e.experiment_key}</span>}
        title={e.name}
        description={String(e.spec.research_question ?? '')}
        actions={
          <>
            <LinkButton to={`/evaluation/experiments/${e.id}/results`}>
              Results
            </LinkButton>
            {mode === 'connected' && (
              <Button
                onClick={() => exporter.mutate()}
                busy={exporter.isPending}
              >
                Export bundle
              </Button>
            )}
          </>
        }
      />
      <DemoEvaluationNotice />
      {e.provider === 'mock' && (
        <Notice tone="warning" role="note">
          Mock-provider runs validate the pipeline only. Their scores are not
          evidence about legal reasoning quality.
        </Notice>
      )}
      {e.status_note && (
        <Notice
          tone={e.status === 'halted' ? 'danger' : 'neutral'}
          title={humanise(e.status)}
        >
          {e.status_note}
        </Notice>
      )}
      {exporter.isError && <ErrorState error={exporter.error} />}

      <div className="grid gap-5 lg:grid-cols-2">
        <Section title="Experiment">
          <KeyValues
            items={[
              ['Status', <ExperimentStatusBadge key="s" status={e.status} />],
              ['Stage', humanise(e.stage)],
              [
                'Provider',
                <ProviderLabel key="p" provider={e.provider} paid={e.paid} />,
              ],
              [
                'Dataset',
                <span key="d" className="mono">
                  {e.dataset_id}@{e.dataset_version}
                </span>,
              ],
              [
                'Dataset fingerprint',
                <Hash key="df" value={e.dataset_fingerprint} />,
              ],
              [
                'Corpus fingerprint',
                <Hash key="cf" value={e.corpus_fingerprint} />,
              ],
              [
                'Specification SHA-256',
                <Hash key="ss" value={e.spec_sha256} />,
              ],
              ['Created', formatDateTime(e.created_at)],
              ['Started', formatDateTime(e.started_at)],
              ['Finished', formatDateTime(e.finished_at)],
              ...(e.paid
                ? ([
                    [
                      'Paid confirmation',
                      e.paid_confirmed_at
                        ? formatDateTime(e.paid_confirmed_at)
                        : 'Not confirmed',
                    ],
                  ] as [string, string][])
                : []),
            ]}
          />
        </Section>
        <Section
          title="Usage"
          description="Finished runs count at recorded usage; runs in flight count at their caps."
        >
          <KeyValues
            items={[
              [
                'Runs',
                `${formatNumber(usage.runs)} (${formatNumber(usage.finished_runs)} finished, ${formatNumber(usage.in_flight_runs)} in flight)`,
              ],
              [
                'Reported input tokens',
                formatNumber(usage.reported_input_tokens),
              ],
              [
                'Reported output tokens',
                formatNumber(usage.reported_output_tokens),
              ],
              [
                'Estimated input tokens',
                formatNumber(usage.estimated_input_tokens),
              ],
              [
                'Estimated output tokens',
                formatNumber(usage.estimated_output_tokens),
              ],
              [
                'Runs with unknown usage',
                formatNumber(usage.unknown_usage_runs),
              ],
              [
                'Cost',
                e.provider === 'mock'
                  ? 'No charge (offline)'
                  : usage.estimated_cost_usd === null ||
                      usage.estimated_cost_usd === undefined
                    ? 'Unknown (no pricing table)'
                    : `USD ${usage.estimated_cost_usd.toFixed(4)} (estimate)`,
              ],
            ]}
          />
        </Section>
      </div>

      {mode === 'connected' && (
        <Section title="Actions">
          <div className="flex flex-wrap items-end gap-3">
            {canStart && needsPaid && (
              <Field
                label="Confirm paid execution: specification SHA-256"
                htmlFor="confirm-sha"
                hint="Paste the specification hash shown above. The execution token is also required."
              >
                <input
                  id="confirm-sha"
                  className="field-input mono w-[34rem] max-w-full"
                  value={confirmSha}
                  onChange={(ev) => setConfirmSha(ev.target.value.trim())}
                />
              </Field>
            )}
            {canStart && (
              <Button
                variant="primary"
                busy={start.isPending}
                disabled={needsPaid && confirmSha !== e.spec_sha256}
                onClick={() => start.mutate(needsPaid ? confirmSha : null)}
              >
                {e.status === 'planned' ? 'Start' : 'Resume scheduling'}
              </Button>
            )}
            {ACTIVE.has(e.status) && (
              <Button
                variant="danger"
                busy={cancel.isPending}
                onClick={() => cancel.mutate()}
              >
                Cancel experiment
              </Button>
            )}
            {terminal && (
              <Button busy={score.isPending} onClick={() => score.mutate()}>
                Score observations
              </Button>
            )}
          </div>
          {ACTIVE.has(e.status) && (
            <p className="mt-2 text-sm text-muted">
              Cancelling stops scheduling and cancels queued or running runs.
              Provider requests already sent may still be charged.
            </p>
          )}
          {start.isError && <ErrorState error={start.error} />}
          {cancel.isError && <ErrorState error={cancel.error} />}
          {score.isError && <ErrorState error={score.error} />}
          {score.isSuccess && (
            <p role="status" className="mt-2 text-sm">
              Scored.{' '}
              <Link
                to={`/evaluation/experiments/${e.id}/results`}
                className="text-accent hover:underline"
              >
                View results
              </Link>
            </p>
          )}
        </Section>
      )}

      <Section
        title="Observations"
        description="Every planned observation, including failed, cancelled, excluded and unscheduled ones."
      >
        {observations.isPending ? (
          <Loading label="Loading observations…" />
        ) : observations.isError ? (
          <ErrorState error={observations.error} />
        ) : (
          <Table caption="Observations">
            <thead>
              <tr>
                <th className={th}>#</th>
                <th className={th}>Case</th>
                <th className={th}>Condition</th>
                <th className={th}>Repetition</th>
                <th className={th}>Status</th>
                <th className={th}>Run</th>
                <th className={th}>Exclusion</th>
              </tr>
            </thead>
            <tbody>
              {observations.data.map((o) => (
                <tr key={o.id}>
                  <td className={td}>{o.position}</td>
                  <td className={td}>
                    <span className="mono text-xs">{o.benchmark_case_id}</span>
                    <span className="block text-xs text-muted">{o.family}</span>
                  </td>
                  <td className={td}>{o.condition}</td>
                  <td className={td}>{o.repetition}</td>
                  <td className={td}>
                    <ObservationStatusBadge status={o.status} />
                    {o.status_note && (
                      <span className="block text-xs text-muted">
                        {o.status_note}
                      </span>
                    )}
                  </td>
                  <td className={td}>
                    {o.run_id ? (
                      mode === 'connected' ? (
                        <Link
                          to={`/runs/${o.run_id}`}
                          className="mono text-accent hover:underline"
                        >
                          {shortId(o.run_id)}
                        </Link>
                      ) : (
                        <span className="mono">{shortId(o.run_id)}</span>
                      )
                    ) : (
                      '—'
                    )}
                  </td>
                  <td className={td}>
                    {o.excluded ? (
                      <span className="text-sm">
                        Excluded: {o.exclusion_reason}
                      </span>
                    ) : mode === 'connected' ? (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setExcluding(o)}
                      >
                        Exclude
                        <span className="sr-only">
                          {' '}
                          observation {o.observation_key}
                        </span>
                      </Button>
                    ) : (
                      '—'
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Section>

      <Section title="Specification">
        <JsonBlock value={e.spec} />
      </Section>
      <Section
        title="Manifest"
        description="Software, database, corpus, prompts, conditions and limitations recorded when the experiment was created."
      >
        <details>
          <summary className="cursor-pointer text-sm text-accent">
            Show manifest
          </summary>
          <JsonBlock value={e.manifest} />
        </details>
      </Section>

      <ExclusionDialog
        experimentId={e.id}
        observation={excluding}
        onClose={() => setExcluding(null)}
        onDone={refresh}
      />
    </div>
  )
}

function ExclusionDialog({
  experimentId,
  observation,
  onClose,
  onDone,
}: {
  experimentId: string
  observation: ObservationRecord | null
  onClose(): void
  onDone(): void
}) {
  const api = useApi()
  const [reason, setReason] = useState('')
  const [decidedBy, setDecidedBy] = useState('')
  const exclude = useMutation({
    mutationFn: () =>
      api.excludeObservation(experimentId, observation!.id, {
        reason,
        decided_by: decidedBy,
      }),
    onSuccess: () => {
      setReason('')
      setDecidedBy('')
      onDone()
      onClose()
    },
  })
  return (
    <Dialog
      open={Boolean(observation)}
      onClose={onClose}
      title="Exclude an observation"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="danger"
            busy={exclude.isPending}
            disabled={reason.trim().length < 10 || decidedBy.trim().length < 2}
            onClick={() => exclude.mutate()}
          >
            Record exclusion
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <p className="text-sm text-muted">
          Exclusions are recorded permanently with their reason and stay listed
          in every analysis and export. The observation is not deleted.
        </p>
        {observation && (
          <p className="mono text-sm">{observation.observation_key}</p>
        )}
        <Field
          label="Reason (at least 10 characters)"
          htmlFor="ex-reason"
          required
        >
          <textarea
            id="ex-reason"
            rows={3}
            className="field-input"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </Field>
        <Field
          label="Decided by"
          htmlFor="ex-by"
          required
          hint="A role or initials; this is not authenticated."
        >
          <input
            id="ex-by"
            className="field-input"
            value={decidedBy}
            onChange={(e) => setDecidedBy(e.target.value)}
          />
        </Field>
        {exclude.isError && <ErrorState error={exclude.error} />}
      </div>
    </Dialog>
  )
}
