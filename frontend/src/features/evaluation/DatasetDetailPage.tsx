import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { useParams, useSearchParams } from 'react-router'
import { useApi } from '../../app/mode'
import {
  Badge,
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
import { formatNumber, humanise } from '../../lib/format'
import { DemoEvaluationNotice, Hash } from './shared'

const SPLITS = ['all', 'development', 'validation', 'test'] as const

export default function DatasetDetailPage() {
  const api = useApi()
  const { datasetId = '' } = useParams()
  const [params] = useSearchParams()
  const [split, setSplit] = useState<(typeof SPLITS)[number]>('all')
  const list = useQuery({
    queryKey: ['evaluation', 'datasets'],
    queryFn: ({ signal }) => api.listDatasets(signal),
    enabled: !params.get('version'),
  })
  const version =
    params.get('version') ??
    list.data
      ?.filter((d) => d.dataset_id === datasetId)
      .map((d) => d.version)
      .sort()
      .at(-1)
  const detail = useQuery({
    queryKey: ['evaluation', 'dataset', datasetId, version],
    queryFn: ({ signal }) => api.getDataset(datasetId, version!, signal),
    enabled: Boolean(version),
  })
  const cases = useMemo(
    () =>
      (detail.data?.case_list ?? []).filter(
        (c) => split === 'all' || c.split === split,
      ),
    [detail.data, split],
  )

  if (!version && list.isPending) return <Loading label="Loading dataset…" />
  if (list.isError) return <ErrorState error={list.error} />
  if (!version) return <EmptyState title={`No dataset named ${datasetId}`} />
  if (detail.isPending) return <Loading label="Loading dataset…" />
  if (detail.isError) return <ErrorState error={detail.error} />
  const d = detail.data
  const errors = d.problems.filter((p) => p.level === 'error')
  const warnings = d.problems.filter((p) => p.level !== 'error')

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow={
          <span className="mono">
            {d.dataset_id}@{d.version}
          </span>
        }
        title={d.title}
        description={d.description}
      />
      <DemoEvaluationNotice />
      <Notice tone="warning" title="Representativeness" role="note">
        {d.representativeness}
      </Notice>
      {errors.length > 0 && (
        <Notice tone="danger" title={`${errors.length} validation errors`}>
          <ul className="list-disc pl-5">
            {errors.map((p, i) => (
              <li key={i}>
                {p.case_id && <span className="mono">{p.case_id}: </span>}
                {p.detail}
              </li>
            ))}
          </ul>
        </Notice>
      )}
      <div className="grid gap-5 lg:grid-cols-2">
        <Section title="Summary">
          <KeyValues
            items={[
              ['Cases', formatNumber(d.cases)],
              ['Scenario families', formatNumber(d.families)],
              [
                'Splits',
                Object.entries(d.by_split)
                  .map(([k, v]) => `${humanise(k)} ${v}`)
                  .join(', '),
              ],
              [
                'Annotation status',
                Object.entries(d.annotation_status)
                  .map(([k, v]) => `${v} ${humanise(k)}`)
                  .join(', '),
              ],
              ['Expert-reviewed cases', formatNumber(d.expert_reviewed_cases)],
              ['Frozen', d.frozen ? 'Yes' : 'No'],
              ['Licence', d.licence],
            ]}
          />
        </Section>
        <Section title="Fingerprints and corpus">
          <KeyValues
            items={[
              ['Dataset', <Hash key="d" value={d.dataset_fingerprint} />],
              ['Inputs', <Hash key="i" value={d.input_fingerprint} />],
              ['Labels', <Hash key="l" value={d.label_fingerprint} />],
            ]}
          />
          <h3 className="mt-4 text-sm font-semibold">Corpus requirements</h3>
          <ul className="mt-1 list-disc pl-5 text-sm">
            {d.corpus_requirements.map((r) => (
              <li key={r} className="mono">
                {r}
              </li>
            ))}
          </ul>
        </Section>
      </div>
      <Section title="Categories">
        <div className="flex flex-wrap gap-1.5">
          {Object.entries(d.by_category).map(([k, v]) => (
            <Badge key={k}>
              {humanise(k)}: {v}
            </Badge>
          ))}
        </div>
      </Section>
      <Section
        title="Cases"
        description="Inputs only. Reference labels are not served to the browser or to the workflow."
        actions={
          <div className="flex items-center gap-2">
            <label htmlFor="split" className="text-sm text-muted">
              Split
            </label>
            <select
              id="split"
              className="field-input"
              value={split}
              onChange={(e) => setSplit(e.target.value as typeof split)}
            >
              {SPLITS.map((s) => (
                <option key={s} value={s}>
                  {humanise(s)}
                </option>
              ))}
            </select>
          </div>
        }
      >
        <p className="sr-only" role="status">
          {cases.length} cases shown
        </p>
        <Table caption={`Benchmark cases (${split})`}>
          <thead>
            <tr>
              <th className={th}>Case</th>
              <th className={th}>Family</th>
              <th className={th}>Split</th>
              <th className={th}>Categories</th>
              <th className={th}>Legal date</th>
              <th className={th}>Annotation</th>
            </tr>
          </thead>
          <tbody>
            {cases.map((c) => (
              <tr key={c.benchmark_case_id}>
                <td className={td}>
                  <span className="mono text-xs">{c.benchmark_case_id}</span>
                  <span className="block">{c.title}</span>
                  {c.perturbation && (
                    <span className="block text-xs text-muted">
                      Perturbation: {humanise(c.perturbation)}
                    </span>
                  )}
                </td>
                <td className={td}>
                  <span className="mono text-xs">{c.family}</span>
                  <span className="block text-xs text-muted">{c.variant}</span>
                </td>
                <td className={td}>{humanise(c.split)}</td>
                <td className={td}>{c.categories.map(humanise).join(', ')}</td>
                <td className={td}>{c.legal_date}</td>
                <td className={td}>
                  <Badge
                    tone={
                      c.annotation_status === 'draft' ? 'warning' : 'neutral'
                    }
                  >
                    {humanise(c.annotation_status ?? 'none')}
                  </Badge>
                </td>
              </tr>
            ))}
          </tbody>
        </Table>
      </Section>
      {warnings.length > 0 && (
        <Section
          title={`Validation notes (${warnings.length})`}
          description={d.problems_note}
        >
          <ul className="list-disc pl-5 text-sm">
            {Object.entries(
              warnings.reduce<Record<string, number>>((acc, p) => {
                acc[p.code] = (acc[p.code] ?? 0) + 1
                return acc
              }, {}),
            ).map(([code, n]) => (
              <li key={code}>
                {humanise(code)}: {n}
              </li>
            ))}
          </ul>
        </Section>
      )}
      {d.changelog.length > 0 && (
        <Section title="Changelog">
          <ul className="list-disc pl-5 text-sm">
            {d.changelog.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        </Section>
      )}
    </div>
  )
}
