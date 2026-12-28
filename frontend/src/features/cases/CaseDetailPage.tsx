import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Archive,
  ArchiveRestore,
  Pencil,
  PlayCircle,
  Trash2,
} from 'lucide-react'
import { useState } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router'
import { ApiError } from '../../api/errors'
import type { CaseDetail, RevisionDetail } from '../../api/types'
import { useApi } from '../../app/mode'
import {
  Button,
  Checkbox,
  Dialog,
  EmptyState,
  ErrorState,
  Field,
  KeyValues,
  LinkButton,
  Loading,
  Notice,
  PageHeader,
  Section,
  TabPanel,
  Tabs,
} from '../../components/ui'
import {
  formatDate,
  formatDateTime,
  humanise,
  plural,
  shortHash,
} from '../../lib/format'
import { RunTable } from '../runs/shared'
import { DossierRevisionEditor } from './DossierRevisionEditor'
import { EvidenceWorkspace } from './EvidenceWorkspace'
import { RevisionHistory } from './RevisionHistory'
import { RevisionOutcomeNotice, type RevisionOutcome } from './revisionSupport'
import { CaseStatusBadge, ClassificationBadge } from './shared'

const TABS = ['overview', 'evidence', 'dossier', 'revisions', 'runs'] as const
type Tab = (typeof TABS)[number]

function MetadataDialog({
  open,
  onClose,
  caseDetail,
}: {
  open: boolean
  onClose(): void
  caseDetail: CaseDetail
}) {
  const api = useApi()
  const queryClient = useQueryClient()
  const [title, setTitle] = useState(caseDetail.title)
  const [description, setDescription] = useState(caseDetail.description)
  const update = useMutation({
    mutationFn: () =>
      api.updateCase(caseDetail.id, {
        version: caseDetail.version,
        ...(title.trim() !== caseDetail.title ? { title: title.trim() } : {}),
        ...(description.trim() !== caseDetail.description
          ? { description: description.trim() }
          : {}),
      }),
    onSuccess: (updated) => {
      queryClient.setQueryData(['case', caseDetail.id], updated)
      void queryClient.invalidateQueries({ queryKey: ['cases'] })
      onClose()
    },
  })
  const unchanged =
    title.trim() === caseDetail.title &&
    description.trim() === caseDetail.description
  const conflict =
    update.error instanceof ApiError && update.error.code === 'version_conflict'
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Edit case details"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            busy={update.isPending}
            disabled={unchanged || !title.trim()}
            onClick={() => update.mutate()}
          >
            Save details
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <p className="text-muted">
          Case details are metadata. They do not change the dossier or create a
          revision.
        </p>
        <Field label="Title" htmlFor="meta-title" required>
          <input
            id="meta-title"
            className="field-input"
            maxLength={200}
            value={title}
            onChange={(event) => setTitle(event.target.value)}
          />
        </Field>
        <Field label="Description" htmlFor="meta-description">
          <textarea
            id="meta-description"
            rows={4}
            maxLength={4000}
            className="field-input"
            value={description}
            onChange={(event) => setDescription(event.target.value)}
          />
        </Field>
        {update.isError && (
          <ErrorState
            error={update.error}
            context="Not saved"
            onRetry={
              conflict
                ? () => {
                    void queryClient.invalidateQueries({
                      queryKey: ['case', caseDetail.id],
                    })
                    onClose()
                  }
                : undefined
            }
          />
        )}
      </div>
    </Dialog>
  )
}

function DeleteDialog({
  open,
  onClose,
  caseDetail,
}: {
  open: boolean
  onClose(): void
  caseDetail: CaseDetail
}) {
  const api = useApi()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [deleteRuns, setDeleteRuns] = useState(false)
  const [confirmText, setConfirmText] = useState('')
  const remove = useMutation({
    mutationFn: () => api.deleteCase(caseDetail.id, deleteRuns),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['cases'] })
      void queryClient.invalidateQueries({ queryKey: ['runs'] })
      void queryClient.invalidateQueries({ queryKey: ['overview'] })
      queryClient.removeQueries({ queryKey: ['case', caseDetail.id] })
      navigate('/cases', { replace: true })
    },
  })
  const needsRuns = caseDetail.run_count > 0
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Delete this case permanently?"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="danger"
            busy={remove.isPending}
            disabled={confirmText !== 'DELETE' || (needsRuns && !deleteRuns)}
            onClick={() => remove.mutate()}
          >
            Delete permanently
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <p>
          Deleting removes the case and all{' '}
          {plural(caseDetail.revision_count, 'revision')}. This cannot be
          undone. Archiving is the reversible alternative.
        </p>
        {needsRuns && (
          <Checkbox
            id="delete-runs"
            checked={deleteRuns}
            onChange={setDeleteRuns}
            label={`Also delete ${plural(caseDetail.run_count, 'run')} and their reports`}
            description="Required: runs reference this case's revisions."
          />
        )}
        <Field label="Type DELETE to confirm" htmlFor="delete-confirm">
          <input
            id="delete-confirm"
            className="field-input"
            value={confirmText}
            onChange={(event) => setConfirmText(event.target.value)}
            autoComplete="off"
          />
        </Field>
        {remove.isError && (
          <ErrorState error={remove.error} context="Not deleted" />
        )}
      </div>
    </Dialog>
  )
}

function Overview({
  caseDetail,
  revision,
}: {
  caseDetail: CaseDetail
  revision: RevisionDetail | undefined
}) {
  return (
    <div className="grid gap-5 lg:grid-cols-2">
      <Section title="Case">
        <KeyValues
          items={[
            [
              'Classification',
              <ClassificationBadge key="c" value={caseDetail.classification} />,
            ],
            ['Research use', humanise(caseDetail.research_use)],
            ['Jurisdiction', caseDetail.jurisdiction],
            ['Status', <CaseStatusBadge key="s" status={caseDetail.status} />],
            ['Created', formatDateTime(caseDetail.created_at)],
            ['Updated', formatDateTime(caseDetail.updated_at)],
            ...(caseDetail.archived_at
              ? ([['Archived', formatDateTime(caseDetail.archived_at)]] as [
                  string,
                  string,
                ][])
              : []),
            ['Description', caseDetail.description || '—'],
          ]}
        />
      </Section>
      <Section
        title={
          revision ? `Current revision ${revision.number}` : 'Current revision'
        }
      >
        {revision ? (
          <div className="space-y-3">
            <KeyValues
              items={[
                [
                  'Dossier reference',
                  <span key="r" className="mono">
                    {revision.dossier_case_ref}
                  </span>,
                ],
                ['As-of date', formatDate(revision.as_of_date)],
                ['Evidence', revision.evidence_count],
                ['Charges', revision.charge_count],
                ['Disputed claims', revision.dispute_count],
                ['Legal questions', revision.question_count],
                [
                  'Fingerprint',
                  <span
                    key="f"
                    className="mono"
                    title={revision.dossier_fingerprint}
                  >
                    {shortHash(revision.dossier_fingerprint)}
                  </span>,
                ],
              ]}
            />
            {revision.charges.length > 0 && (
              <div>
                <h3 className="mb-1 text-sm font-medium text-muted">
                  Alleged charges
                </h3>
                <ul className="space-y-1 text-sm">
                  {revision.charges.map((charge) => (
                    <li key={charge.id}>
                      <span className="mono mr-2 text-accent">{charge.id}</span>
                      {charge.allegation}
                      {charge.act && (
                        <span className="text-muted">
                          {' '}
                          ({charge.act}
                          {charge.section ? ` s ${charge.section}` : ''}
                          {charge.schedule ? `, sch ${charge.schedule}` : ''})
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {revision.legal_questions.length > 0 && (
              <div>
                <h3 className="mb-1 text-sm font-medium text-muted">
                  Legal questions
                </h3>
                <ol className="list-decimal space-y-1 pl-5 text-sm">
                  {revision.legal_questions.map((q) => (
                    <li key={q}>{q}</li>
                  ))}
                </ol>
              </div>
            )}
          </div>
        ) : (
          <p className="text-sm text-muted">
            This case has no dossier revision yet.
          </p>
        )}
      </Section>
    </div>
  )
}

export default function CaseDetailPage() {
  const { caseId = '' } = useParams()
  const api = useApi()
  const queryClient = useQueryClient()
  const [params, setParams] = useSearchParams()
  const tab = (
    TABS.includes(params.get('tab') as Tab) ? params.get('tab') : 'overview'
  ) as Tab
  const [editingMeta, setEditingMeta] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [outcome, setOutcome] = useState<RevisionOutcome | null>(null)

  const caseQuery = useQuery({
    queryKey: ['case', caseId],
    queryFn: ({ signal }) => api.getCase(caseId, signal),
  })
  const currentId = caseQuery.data?.current_revision_id ?? null
  const revision = useQuery({
    queryKey: ['revision', caseId, currentId],
    queryFn: ({ signal }) => api.getRevision(caseId, currentId!, signal),
    enabled: Boolean(currentId),
  })
  const revisions = useQuery({
    queryKey: ['revisions', caseId],
    queryFn: ({ signal }) => api.listRevisions(caseId, signal),
    enabled: tab === 'revisions',
  })
  const runs = useQuery({
    queryKey: ['runs', { case_id: caseId }],
    queryFn: ({ signal }) =>
      api.listRuns({ case_id: caseId, limit: 100 }, signal),
    enabled: tab === 'runs' || tab === 'overview',
  })
  const capabilities = useQuery({
    queryKey: ['capabilities'],
    queryFn: ({ signal }) => api.capabilities(signal),
    staleTime: 60_000,
  })
  const archive = useMutation({
    mutationFn: (restore: boolean) =>
      restore ? api.restoreCase(caseId) : api.archiveCase(caseId),
    onSuccess: (updated) => {
      queryClient.setQueryData(['case', caseId], updated)
      void queryClient.invalidateQueries({ queryKey: ['cases'] })
      void queryClient.invalidateQueries({ queryKey: ['overview'] })
    },
  })

  if (caseQuery.isPending) return <Loading label="Loading case…" />
  if (caseQuery.isError)
    return (
      <ErrorState
        error={caseQuery.error}
        onRetry={() => void caseQuery.refetch()}
      />
    )
  const c = caseQuery.data
  const archived = c.status === 'archived'
  const canDelete = Boolean(
    (capabilities.data?.permissions as Record<string, boolean> | undefined)
      ?.case_deletion,
  )

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Case"
        title={c.title}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <ClassificationBadge value={c.classification} />
            <CaseStatusBadge status={c.status} />
            <span>
              {plural(c.revision_count, 'revision')} ·{' '}
              {plural(c.run_count, 'run')}
            </span>
          </span>
        }
        actions={
          <>
            {!archived && currentId && (
              <LinkButton
                to={`/cases/${c.id}/runs/new`}
                variant="primary"
                icon={<PlayCircle aria-hidden className="size-4" />}
              >
                Configure run
              </LinkButton>
            )}
            <Button
              icon={<Pencil aria-hidden className="size-4" />}
              onClick={() => setEditingMeta(true)}
              disabled={archived}
            >
              Edit details
            </Button>
            <Button
              icon={
                archived ? (
                  <ArchiveRestore aria-hidden className="size-4" />
                ) : (
                  <Archive aria-hidden className="size-4" />
                )
              }
              busy={archive.isPending}
              onClick={() => archive.mutate(archived)}
            >
              {archived ? 'Restore' : 'Archive'}
            </Button>
            {canDelete && (
              <Button
                variant="ghost"
                icon={<Trash2 aria-hidden className="size-4" />}
                onClick={() => setDeleting(true)}
              >
                Delete
              </Button>
            )}
          </>
        }
      />
      {archive.isError && <ErrorState error={archive.error} />}
      {archived && (
        <Notice tone="neutral">
          This case is archived: its revisions and runs are read-only. Restore
          it to edit evidence or start runs.
        </Notice>
      )}

      <Tabs
        label="Case sections"
        value={tab}
        onChange={(id) => setParams({ tab: id }, { replace: true })}
        tabs={[
          { id: 'overview', label: 'Overview' },
          {
            id: 'evidence',
            label: 'Evidence',
            count: revision.data?.evidence_count,
          },
          { id: 'dossier', label: 'Edit dossier' },
          { id: 'revisions', label: 'Revisions', count: c.revision_count },
          { id: 'runs', label: 'Runs', count: c.run_count },
        ]}
      />

      <TabPanel id="overview" active={tab === 'overview'}>
        <Overview caseDetail={c} revision={revision.data} />
        {runs.data && runs.data.items.length > 0 && (
          <Section title="Latest runs" className="mt-5">
            <RunTable
              runs={runs.data.items.slice(0, 5)}
              caption="Latest runs for this case"
              showCase={false}
            />
          </Section>
        )}
      </TabPanel>

      <TabPanel id="evidence" active={tab === 'evidence'}>
        <RevisionOutcomeNotice outcome={outcome} />
        {!currentId ? (
          <EmptyState title="No revision yet" />
        ) : revision.isPending ? (
          <Loading />
        ) : revision.isError ? (
          <ErrorState error={revision.error} />
        ) : (
          <EvidenceWorkspace
            onOutcome={setOutcome}
            caseId={c.id}
            revision={revision.data}
            readOnly={archived}
            readOnlyReason={
              archived ? 'Archived cases cannot be edited.' : undefined
            }
          />
        )}
      </TabPanel>

      <TabPanel id="dossier" active={tab === 'dossier'}>
        <RevisionOutcomeNotice outcome={outcome} />
        {archived ? (
          <Notice tone="neutral">Restore the case to edit its dossier.</Notice>
        ) : !revision.data ? (
          revision.isError ? (
            <ErrorState error={revision.error} />
          ) : (
            <Loading />
          )
        ) : (
          <DossierRevisionEditor
            key={revision.data.id}
            caseDetail={c}
            revision={revision.data}
            onOutcome={setOutcome}
          />
        )}
      </TabPanel>

      <TabPanel id="revisions" active={tab === 'revisions'}>
        {revisions.isPending ? (
          <Loading />
        ) : revisions.isError ? (
          <ErrorState
            error={revisions.error}
            onRetry={() => void revisions.refetch()}
          />
        ) : (
          <Section>
            <RevisionHistory
              caseId={c.id}
              revisions={revisions.data}
              currentId={currentId}
            />
          </Section>
        )}
      </TabPanel>

      <TabPanel id="runs" active={tab === 'runs'}>
        {runs.isPending ? (
          <Loading />
        ) : runs.isError ? (
          <ErrorState error={runs.error} onRetry={() => void runs.refetch()} />
        ) : runs.data.items.length === 0 ? (
          <EmptyState
            title="No runs for this case"
            action={
              !archived && currentId ? (
                <LinkButton to={`/cases/${c.id}/runs/new`} variant="primary">
                  Configure a run
                </LinkButton>
              ) : undefined
            }
          />
        ) : (
          <Section>
            <RunTable
              runs={runs.data.items}
              caption="Runs for this case"
              showCase={false}
            />
          </Section>
        )}
      </TabPanel>

      {editingMeta && (
        <MetadataDialog
          open
          onClose={() => setEditingMeta(false)}
          caseDetail={c}
        />
      )}
      {deleting && (
        <DeleteDialog open onClose={() => setDeleting(false)} caseDetail={c} />
      )}
    </div>
  )
}
