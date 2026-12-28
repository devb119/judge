import { useQuery } from '@tanstack/react-query'
import { PlayCircle } from 'lucide-react'
import { Link, useParams } from 'react-router'
import { useApi } from '../../app/mode'
import {
  EmptyState,
  ErrorState,
  KeyValues,
  LinkButton,
  Loading,
  Notice,
  PageHeader,
  Section,
} from '../../components/ui'
import { formatDate, formatDateTime, humanise } from '../../lib/format'
import { RunTable } from '../runs/shared'
import { EvidenceCard } from './EvidenceWorkspace'
import { ChangeSummary } from './RevisionHistory'

export default function RevisionPage() {
  const { caseId = '', revisionId = '' } = useParams()
  const api = useApi()
  const caseQuery = useQuery({
    queryKey: ['case', caseId],
    queryFn: ({ signal }) => api.getCase(caseId, signal),
  })
  const revision = useQuery({
    queryKey: ['revision', caseId, revisionId],
    queryFn: ({ signal }) => api.getRevision(caseId, revisionId, signal),
    staleTime: Infinity, // revisions are immutable
  })
  const evidence = useQuery({
    queryKey: ['evidence', caseId, revisionId],
    queryFn: ({ signal }) => api.listEvidence(caseId, revisionId, signal),
    staleTime: Infinity,
  })
  const runs = useQuery({
    queryKey: ['runs', { case_id: caseId }],
    queryFn: ({ signal }) =>
      api.listRuns({ case_id: caseId, limit: 100 }, signal),
  })

  if (revision.isPending) return <Loading label="Loading revision…" />
  if (revision.isError) return <ErrorState error={revision.error} />
  const r = revision.data
  const current = caseQuery.data?.current_revision_id === r.id
  const active = caseQuery.data?.status === 'active'
  const linkedRuns = (runs.data?.items ?? []).filter(
    (run) => run.revision_id === r.id,
  )

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow={caseQuery.data?.title ?? 'Case'}
        title={`Revision ${r.number}`}
        description={r.summary || 'No revision note.'}
        actions={
          active && (
            <LinkButton
              to={`/cases/${caseId}/runs/new?revision=${r.id}`}
              variant="primary"
              icon={<PlayCircle aria-hidden className="size-4" />}
            >
              Run on this revision
            </LinkButton>
          )
        }
      />
      {current ? (
        <Notice tone="success">
          This is the current revision. Edit evidence from the{' '}
          <Link
            to={`/cases/${caseId}?tab=evidence`}
            className="font-medium underline"
          >
            case evidence workspace
          </Link>
          ; saving creates a new revision.
        </Notice>
      ) : (
        <Notice tone="neutral">
          Historical revision: read-only. Revisions are immutable, so runs that
          used this revision always refer to exactly this content.
        </Notice>
      )}

      <div className="grid gap-5 lg:grid-cols-2">
        <Section title="Revision">
          <KeyValues
            items={[
              ['Created', formatDateTime(r.created_at)],
              ['Source', humanise(r.source)],
              [
                'Parent',
                r.changes.parent_revision_number
                  ? `Revision ${r.changes.parent_revision_number}`
                  : 'None',
              ],
              ['Changes', <ChangeSummary key="c" changes={r.changes} />],
              [
                'Dossier reference',
                <span key="d" className="mono">
                  {r.dossier_case_ref}
                </span>,
              ],
              ['Kind', humanise(r.kind)],
              ['Public research', r.public_research ? 'Yes' : 'No'],
              ['Benchmark authorised', r.benchmark_authorised ? 'Yes' : 'No'],
              ['As-of date', formatDate(r.as_of_date)],
              ['Schema', r.schema_version],
              [
                'Fingerprint',
                <span key="f" className="mono break-all">
                  {r.dossier_fingerprint}
                </span>,
              ],
            ]}
          />
        </Section>
        <Section title="Charges and questions">
          {r.charges.length === 0 ? (
            <p className="text-sm text-muted">No charges.</p>
          ) : (
            <ul className="space-y-1.5 text-sm">
              {r.charges.map((charge) => (
                <li key={charge.id}>
                  <span className="mono mr-2 text-accent">{charge.id}</span>
                  {charge.allegation}
                  {charge.act && (
                    <span className="block text-xs text-muted">
                      {charge.act}
                      {charge.section ? ` s ${charge.section}` : ''}
                      {charge.schedule ? `, schedule ${charge.schedule}` : ''}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
          {r.legal_questions.length > 0 && (
            <>
              <h3 className="mt-4 mb-1 text-sm font-medium text-muted">
                Legal questions
              </h3>
              <ol className="list-decimal space-y-1 pl-5 text-sm">
                {r.legal_questions.map((q) => (
                  <li key={q}>{q}</li>
                ))}
              </ol>
            </>
          )}
        </Section>
      </div>

      <Section title="Disputed claims">
        {r.disputed_claims.length === 0 ? (
          <p className="text-sm text-muted">No disputed claims.</p>
        ) : (
          <ul className="space-y-2 text-sm">
            {r.disputed_claims.map((dispute, index) => (
              <li key={index} className="rounded-md border border-rule p-2.5">
                <p className="font-medium">{dispute.issue}</p>
                <p className="mt-1 text-xs text-muted">
                  Supporting: {dispute.supporting.join(', ') || 'none'} ·
                  Contradicting: {dispute.contradicting.join(', ') || 'none'}
                </p>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section
        title="Evidence"
        description={`As supplied in revision ${r.number}.`}
      >
        {evidence.isPending ? (
          <Loading />
        ) : evidence.isError ? (
          <ErrorState error={evidence.error} />
        ) : evidence.data.length === 0 ? (
          <EmptyState title="No evidence" />
        ) : (
          <div className="space-y-3">
            {evidence.data.map((record) => (
              <EvidenceCard key={record.evidence_id} record={record} />
            ))}
          </div>
        )}
      </Section>

      <Section title="Runs on this revision">
        {linkedRuns.length === 0 ? (
          <p className="text-sm text-muted">No runs used this revision.</p>
        ) : (
          <RunTable
            runs={linkedRuns}
            caption="Runs on this revision"
            showCase={false}
          />
        )}
      </Section>
    </div>
  )
}
