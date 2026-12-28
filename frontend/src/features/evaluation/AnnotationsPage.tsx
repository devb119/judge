import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useApi } from '../../app/mode'
import {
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
import { DemoEvaluationNotice, formatValue } from './shared'

type DimensionAgreement = {
  items: number
  paired_items: number
  krippendorff_alpha_ordinal: number | null
  weighted_kappa_quadratic: number | null
  raw_agreement: number | null
}
type Block = {
  reviewers: number
  dimensions: Record<string, DimensionAgreement>
}

export default function AnnotationsPage() {
  const api = useApi()
  const experiments = useQuery({
    queryKey: ['evaluation', 'experiments', { limit: 200 }],
    queryFn: ({ signal }) => api.listExperiments({ limit: 200 }, signal),
  })
  const [chosen, setChosen] = useState('')
  const experimentId = chosen || experiments.data?.items[0]?.id || ''
  const agreement = useQuery({
    queryKey: ['evaluation', 'agreement', experimentId],
    queryFn: ({ signal }) => api.annotationAgreement(experimentId, signal),
    enabled: Boolean(experimentId),
  })

  return (
    <div className="space-y-5">
      <PageHeader
        title="Human annotation"
        description="Blinded review of anonymised outputs with an anchored rubric, and inter-rater agreement."
      />
      <DemoEvaluationNotice />
      <Notice
        tone="warning"
        role="note"
        title="No human evaluation has been completed"
      >
        Reviewer identities and ratings come only from real reviewers. Test
        annotations are labelled synthetic and are never pooled with human
        ratings. Studies with human participants remain subject to the
        applicable institutional ethics and data-governance requirements.
      </Notice>
      <Section title="Workflow">
        <ol className="list-decimal space-y-1 pl-5 text-sm">
          <li>
            Create a blinded package:{' '}
            <code className="mono">
              python -m judge_api.evaluation.cli annotations EXPERIMENT package
              --out DIR --reviewer R1 --reviewer R2
            </code>
            . Condition names are replaced by codes, and each reviewer gets a
            separately shuffled sheet. Keep the unblinding key away from
            reviewers.
          </li>
          <li>
            Reviewers rate each output from 1 to 5 (or NA) on the rubric in the
            package.
          </li>
          <li>
            Import completed sheets:{' '}
            <code className="mono">
              annotations EXPERIMENT import SHEET.csv --key UNBLINDING_KEY.json
              --reviewer-id R1 --batch B1
            </code>{' '}
            (add <code className="mono">--synthetic</code> only for test data).
          </li>
          <li>
            Agreement is computed separately for human and synthetic ratings.
          </li>
        </ol>
      </Section>
      <Section
        title="Agreement"
        actions={
          experiments.data && experiments.data.items.length > 0 ? (
            <div className="flex items-center gap-2">
              <label htmlFor="ann-exp" className="text-sm text-muted">
                Experiment
              </label>
              <select
                id="ann-exp"
                className="field-input"
                value={experimentId}
                onChange={(e) => setChosen(e.target.value)}
              >
                {experiments.data.items.map((e) => (
                  <option key={e.id} value={e.id}>
                    {e.name}
                  </option>
                ))}
              </select>
            </div>
          ) : undefined
        }
      >
        {experiments.isPending ? (
          <Loading label="Loading experiments…" />
        ) : experiments.isError ? (
          <ErrorState error={experiments.error} />
        ) : !experimentId ? (
          <p className="text-sm text-muted">No experiments recorded.</p>
        ) : agreement.isPending ? (
          <Loading label="Loading agreement…" />
        ) : agreement.isError ? (
          <ErrorState error={agreement.error} />
        ) : (
          <div className="space-y-4">
            <p className="text-sm" role="status">
              {formatNumber(agreement.data.annotations.human)} human and{' '}
              {formatNumber(agreement.data.annotations.synthetic)} synthetic
              annotations recorded.
            </p>
            <AgreementTable
              title="Human reviewers"
              block={agreement.data.human as Block | undefined}
            />
            <AgreementTable
              title="Synthetic (test data, not evidence)"
              block={agreement.data.synthetic as Block | undefined}
            />
          </div>
        )}
      </Section>
    </div>
  )
}

function AgreementTable({
  title,
  block,
}: {
  title: string
  block: Block | undefined
}) {
  if (!block || block.reviewers === 0)
    return (
      <div>
        <h3 className="text-sm font-semibold">{title}</h3>
        <p className="text-sm text-muted">No ratings.</p>
      </div>
    )
  return (
    <div>
      <h3 className="text-sm font-semibold">
        {title} — {block.reviewers} reviewers
      </h3>
      <Table caption={`${title} agreement`}>
        <thead>
          <tr>
            <th className={th}>Dimension</th>
            <th className={th}>Items</th>
            <th className={th}>Krippendorff α (ordinal)</th>
            <th className={th}>Weighted κ (quadratic)</th>
            <th className={th}>Raw agreement</th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(block.dimensions).map(([k, d]) => (
            <tr key={k}>
              <th scope="row" className={`${td} font-medium`}>
                {humanise(k)}
              </th>
              <td className={td}>{d.items}</td>
              <td className={td}>
                {formatValue(d.krippendorff_alpha_ordinal)}
              </td>
              <td className={td}>{formatValue(d.weighted_kappa_quadratic)}</td>
              <td className={td}>{formatValue(d.raw_agreement)}</td>
            </tr>
          ))}
        </tbody>
      </Table>
    </div>
  )
}
