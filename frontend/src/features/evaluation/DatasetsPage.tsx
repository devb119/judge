import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import { useApi } from '../../app/mode'
import {
  Badge,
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
import { formatNumber, humanise } from '../../lib/format'
import { DemoEvaluationNotice, Hash } from './shared'

export default function DatasetsPage() {
  const api = useApi()
  const datasets = useQuery({
    queryKey: ['evaluation', 'datasets'],
    queryFn: ({ signal }) => api.listDatasets(signal),
  })
  return (
    <div className="space-y-5">
      <PageHeader
        title="Benchmark datasets"
        description="Versioned, fingerprinted scenario sets. Inputs and reference labels are stored separately, and workflow agents never receive labels."
      />
      <DemoEvaluationNotice />
      <Notice tone="warning" role="note">
        All scenarios are invented. Draft and source-checked labels are not
        expert ground truth.
      </Notice>
      <Section>
        {datasets.isPending ? (
          <Loading label="Loading datasets…" />
        ) : datasets.isError ? (
          <ErrorState
            error={datasets.error}
            onRetry={() => datasets.refetch()}
          />
        ) : datasets.data.length === 0 ? (
          <EmptyState title="No benchmark datasets found" />
        ) : (
          <Table caption="Benchmark datasets">
            <thead>
              <tr>
                <th className={th}>Dataset</th>
                <th className={th}>Cases</th>
                <th className={th}>Splits</th>
                <th className={th}>Annotation status</th>
                <th className={th}>Frozen</th>
                <th className={th}>Fingerprint</th>
              </tr>
            </thead>
            <tbody>
              {datasets.data.map((d) => (
                <tr key={`${d.dataset_id}@${d.version}`}>
                  <td className={td}>
                    <Link
                      to={`/evaluation/datasets/${encodeURIComponent(d.dataset_id)}?version=${encodeURIComponent(d.version)}`}
                      className="font-medium text-accent hover:underline"
                    >
                      {d.title}
                    </Link>
                    <span className="mono block text-xs text-muted">
                      {d.dataset_id}@{d.version} · {humanise(d.purpose)}
                    </span>
                  </td>
                  <td className={td}>
                    {formatNumber(d.cases)}
                    <span className="block text-xs text-muted">
                      {formatNumber(d.families)} families
                    </span>
                  </td>
                  <td className={td}>
                    {Object.entries(d.by_split)
                      .map(([k, v]) => `${humanise(k)} ${v}`)
                      .join(', ')}
                  </td>
                  <td className={td}>
                    <div className="flex flex-wrap gap-1">
                      {Object.entries(d.annotation_status).map(([k, v]) => (
                        <Badge
                          key={k}
                          tone={k === 'draft' ? 'warning' : 'neutral'}
                        >
                          {v} {humanise(k)}
                        </Badge>
                      ))}
                    </div>
                  </td>
                  <td className={td}>{d.frozen ? 'Yes' : 'No'}</td>
                  <td className={td}>
                    <Hash value={d.dataset_fingerprint} />
                  </td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Section>
    </div>
  )
}
