import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import { useApi, useMode } from '../../app/mode'
import {
  EmptyState,
  ErrorState,
  LinkButton,
  Loading,
  PageHeader,
  Section,
  Table,
  td,
  th,
} from '../../components/ui'
import { formatDateTime, formatNumber, humanise } from '../../lib/format'
import {
  DemoEvaluationNotice,
  ExperimentStatusBadge,
  ProviderLabel,
} from './shared'

export default function ExperimentsPage() {
  const api = useApi()
  const { mode } = useMode()
  const experiments = useQuery({
    queryKey: ['evaluation', 'experiments', { limit: 200 }],
    queryFn: ({ signal }) => api.listExperiments({ limit: 200 }, signal),
    refetchInterval: (q) =>
      q.state.data?.items.some((e) =>
        ['running', 'cancel_requested'].includes(e.status),
      )
        ? 5000
        : false,
  })
  return (
    <div className="space-y-5">
      <PageHeader
        title="Experiments"
        description="Each experiment has an immutable specification, manifest and observation list. Failed and unscheduled observations stay in the record."
        actions={
          mode === 'connected' && (
            <LinkButton to="/evaluation/experiments/new" variant="primary">
              Plan an experiment
            </LinkButton>
          )
        }
      />
      <DemoEvaluationNotice />
      <Section>
        {experiments.isPending ? (
          <Loading label="Loading experiments…" />
        ) : experiments.isError ? (
          <ErrorState
            error={experiments.error}
            onRetry={() => experiments.refetch()}
          />
        ) : experiments.data.items.length === 0 ? (
          <EmptyState title="No experiments recorded">
            Plan one here or with{' '}
            <code className="mono">python -m judge_api.evaluation.cli</code>.
          </EmptyState>
        ) : (
          <Table caption="Experiments">
            <thead>
              <tr>
                <th className={th}>Experiment</th>
                <th className={th}>Stage</th>
                <th className={th}>Status</th>
                <th className={th}>Provider</th>
                <th className={th}>Observations</th>
                <th className={th}>Dataset</th>
                <th className={th}>Created</th>
              </tr>
            </thead>
            <tbody>
              {experiments.data.items.map((e) => (
                <tr key={e.id}>
                  <td className={td}>
                    <Link
                      to={`/evaluation/experiments/${e.id}`}
                      className="font-medium text-accent hover:underline"
                    >
                      {e.name}
                    </Link>
                    <span className="mono block text-xs text-muted">
                      {e.experiment_key}
                    </span>
                  </td>
                  <td className={td}>{humanise(e.stage)}</td>
                  <td className={td}>
                    <ExperimentStatusBadge status={e.status} />
                  </td>
                  <td className={td}>
                    <ProviderLabel provider={e.provider} paid={e.paid} />
                  </td>
                  <td className={td}>
                    {formatNumber(e.observations)}
                    <span className="block text-xs text-muted">
                      {Object.entries(e.by_status)
                        .map(([k, v]) => `${v} ${humanise(k).toLowerCase()}`)
                        .join(', ')}
                      {e.excluded > 0 && `, ${e.excluded} excluded`}
                    </span>
                  </td>
                  <td className={td}>
                    <span className="mono text-xs">
                      {e.dataset_id}@{e.dataset_version}
                    </span>
                  </td>
                  <td className={td}>{formatDateTime(e.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Section>
    </div>
  )
}
