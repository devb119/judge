import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import { useApi, useMode } from '../../app/mode'
import {
  ErrorState,
  LinkButton,
  Loading,
  Notice,
  PageHeader,
  Section,
  Table,
  td,
  th,
} from '../../components/ui'
import { formatDateTime, formatNumber } from '../../lib/format'
import {
  DemoEvaluationNotice,
  ExperimentStatusBadge,
  ProviderLabel,
} from './shared'

export default function EvaluationPage() {
  const api = useApi()
  const { mode } = useMode()
  const datasets = useQuery({
    queryKey: ['evaluation', 'datasets'],
    queryFn: ({ signal }) => api.listDatasets(signal),
  })
  const experiments = useQuery({
    queryKey: ['evaluation', 'experiments', { limit: 5 }],
    queryFn: ({ signal }) => api.listExperiments({ limit: 5 }, signal),
  })

  return (
    <div className="space-y-5">
      <PageHeader
        title="Scientific evaluation"
        description="Benchmark datasets, controlled experiments, scored results and human annotation for research on the courtroom workflow."
        actions={
          mode === 'connected' && (
            <LinkButton to="/evaluation/experiments/new" variant="primary">
              Plan an experiment
            </LinkButton>
          )
        }
      />
      <DemoEvaluationNotice />
      <Notice tone="neutral" role="note" title="What this workspace is for">
        <p>
          Evaluation measures recorded behaviour against draft benchmark labels:
          reference identity, evidence grounding, issue coverage, disclosure of
          uncertainty and efficiency. Valid references do not establish legal
          correctness, and no condition is declared a winner. The benchmark is
          invented and is not representative of Queensland criminal cases. Human
          evaluation has not been carried out.
        </p>
      </Notice>

      <div className="grid gap-5 lg:grid-cols-2">
        <Section
          title="Benchmark datasets"
          actions={
            <Link
              to="/evaluation/datasets"
              className="text-sm text-accent hover:underline"
            >
              All datasets
            </Link>
          }
        >
          {datasets.isPending ? (
            <Loading label="Loading datasets…" />
          ) : datasets.isError ? (
            <ErrorState
              error={datasets.error}
              onRetry={() => datasets.refetch()}
            />
          ) : (
            <ul className="space-y-2 text-sm">
              {datasets.data.map((d) => (
                <li key={`${d.dataset_id}@${d.version}`}>
                  <Link
                    to={`/evaluation/datasets/${encodeURIComponent(d.dataset_id)}?version=${encodeURIComponent(d.version)}`}
                    className="font-medium text-accent hover:underline"
                  >
                    {d.title} ({d.version})
                  </Link>
                  <span className="block text-muted">
                    {formatNumber(d.cases)} cases in {formatNumber(d.families)}{' '}
                    families · {formatNumber(d.expert_reviewed_cases)} expert
                    reviewed
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Section>

        <Section
          title="Recent experiments"
          actions={
            <Link
              to="/evaluation/experiments"
              className="text-sm text-accent hover:underline"
            >
              All experiments
            </Link>
          }
        >
          {experiments.isPending ? (
            <Loading label="Loading experiments…" />
          ) : experiments.isError ? (
            <ErrorState
              error={experiments.error}
              onRetry={() => experiments.refetch()}
            />
          ) : experiments.data.items.length === 0 ? (
            <p className="text-sm text-muted">No experiments recorded.</p>
          ) : (
            <Table caption="Recent experiments">
              <thead>
                <tr>
                  <th className={th}>Experiment</th>
                  <th className={th}>Status</th>
                  <th className={th}>Provider</th>
                  <th className={th}>Created</th>
                </tr>
              </thead>
              <tbody>
                {experiments.data.items.map((e) => (
                  <tr key={e.id}>
                    <td className={td}>
                      <Link
                        to={`/evaluation/experiments/${e.id}`}
                        className="text-accent hover:underline"
                      >
                        {e.name}
                      </Link>
                    </td>
                    <td className={td}>
                      <ExperimentStatusBadge status={e.status} />
                    </td>
                    <td className={td}>
                      <ProviderLabel provider={e.provider} paid={e.paid} />
                    </td>
                    <td className={td}>{formatDateTime(e.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </Section>
      </div>

      <Section title="Human annotation">
        <p className="text-sm text-muted">
          Blinded annotation packages, the rubric and inter-rater agreement are
          on the{' '}
          <Link
            to="/evaluation/annotations"
            className="text-accent hover:underline"
          >
            annotations page
          </Link>
          . Human and automatic scores are always reported separately.
        </p>
      </Section>
    </div>
  )
}
