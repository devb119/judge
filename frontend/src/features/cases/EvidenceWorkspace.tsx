import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation, useQuery } from '@tanstack/react-query'
import { Pencil, Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { z } from 'zod'
import type { ApiError } from '../../api/errors'
import type {
  EvidenceRecord,
  RevisionDetail,
  RevisionResult,
} from '../../api/types'
import { useApi } from '../../app/mode'
import {
  Badge,
  Button,
  describedBy,
  Dialog,
  EmptyState,
  ErrorState,
  Field,
  Loading,
  Notice,
} from '../../components/ui'
import { formatDate, humanise, shortHash } from '../../lib/format'
import {
  EVIDENCE_KINDS,
  evidenceSchema,
  emptyEvidence,
  LIMITS,
} from './dossierForm'
import {
  isStale,
  revisionOutcome,
  type RevisionOutcome,
  StaleRevisionDialog,
  useRevisionRefresh,
} from './revisionSupport'

const editSchema = evidenceSchema.extend({
  summary: z.string().trim().max(500),
})
type EditForm = z.input<typeof editSchema>

type Editing = { mode: 'add' } | { mode: 'edit'; record: EvidenceRecord }

export function ChangeBadge({ change }: { change: EvidenceRecord['change'] }) {
  if (change === 'added')
    return <Badge tone="info">Added in this revision</Badge>
  if (change === 'modified')
    return <Badge tone="warning">Modified in this revision</Badge>
  return <Badge>Unchanged</Badge>
}

export function EvidenceCard({
  record,
  actions,
}: {
  record: EvidenceRecord
  actions?: React.ReactNode
}) {
  const provenance = Object.entries(record.provenance ?? {})
  return (
    <article
      id={`evidence-${record.evidence_id}`}
      className="rounded-md border border-rule bg-panel p-3"
      aria-labelledby={`evidence-${record.evidence_id}-title`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3
            id={`evidence-${record.evidence_id}-title`}
            className="text-sm font-semibold"
          >
            <span className="mono mr-2 text-accent">{record.evidence_id}</span>
            {record.label}
          </h3>
          <p className="mt-0.5 text-xs text-muted">
            {humanise(record.kind)} · {record.source}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <ChangeBadge change={record.change} />
          {actions}
        </div>
      </div>
      <blockquote className="mt-2 border-l-2 border-rule-strong pl-3 font-serif text-sm whitespace-pre-wrap text-ink">
        {record.excerpt}
      </blockquote>
      <dl className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
        <div>
          <dt className="inline">Source date: </dt>
          <dd className="inline">{formatDate(record.source_date)}</dd>
        </div>
        <div>
          <dt className="inline">First supplied: </dt>
          <dd className="inline">revision {record.first_revision_number}</dd>
        </div>
        <div>
          <dt className="inline">Content last changed: </dt>
          <dd className="inline">revision {record.content_revision_number}</dd>
        </div>
        <div>
          <dt className="inline">SHA-256: </dt>
          <dd className="mono inline" title={record.content_sha256}>
            {shortHash(record.content_sha256)}
          </dd>
        </div>
        {provenance.map(([key, value]) => (
          <div key={key}>
            <dt className="inline">{humanise(key)}: </dt>
            <dd className="inline">{String(value)}</dd>
          </div>
        ))}
      </dl>
    </article>
  )
}

export function EvidenceWorkspace({
  caseId,
  revision,
  readOnly,
  readOnlyReason,
  onOutcome,
}: {
  caseId: string
  revision: RevisionDetail
  readOnly?: boolean
  readOnlyReason?: string
  /** Kept by the case page so it survives the remount a new revision causes. */
  onOutcome: (outcome: RevisionOutcome | null) => void
}) {
  const api = useApi()
  const refresh = useRevisionRefresh(caseId)
  const [editing, setEditing] = useState<Editing | null>(null)
  const [removing, setRemoving] = useState<EvidenceRecord | null>(null)
  const [removeSummary, setRemoveSummary] = useState('')
  const [stale, setStale] = useState<{
    error: ApiError
    retry: (base: string) => void
  } | null>(null)

  const evidence = useQuery({
    queryKey: ['evidence', caseId, revision.id],
    queryFn: ({ signal }) => api.listEvidence(caseId, revision.id, signal),
  })

  const form = useForm<EditForm>({ resolver: zodResolver(editSchema) })

  const done = async (result: RevisionResult) => {
    onOutcome(revisionOutcome(result))
    setEditing(null)
    setRemoving(null)
    form.reset()
    await refresh()
  }

  const save = useMutation({
    mutationFn: async ({
      values,
      base,
      target,
    }: {
      values: EditForm
      base: string
      target: Editing
    }) => {
      const { summary, source_date, ...item } = values
      const previous = target.mode === 'edit' ? target.record.provenance : {}
      const body = {
        base_revision_id: base,
        item: {
          ...item,
          id: item.id.trim(),
          label: item.label.trim(),
          source: item.source.trim(),
          excerpt: item.excerpt.trim(),
        },
        metadata: {
          source_date: source_date?.trim() ? source_date.trim() : null,
          provenance: (previous ?? {}) as Record<string, string>,
        },
        summary:
          summary.trim() ||
          (target.mode === 'add' ? `Added ${item.id}` : `Edited ${item.id}`),
      }
      return target.mode === 'add'
        ? api.addEvidence(caseId, body)
        : api.replaceEvidence(caseId, target.record.evidence_id, body)
    },
    onSuccess: done,
  })

  const remove = useMutation({
    mutationFn: ({ record, base }: { record: EvidenceRecord; base: string }) =>
      api.removeEvidence(caseId, record.evidence_id, {
        base_revision_id: base,
        summary: removeSummary.trim() || `Removed ${record.evidence_id}`,
      }),
    onSuccess: done,
  })

  const openEditor = (target: Editing) => {
    onOutcome(null)
    save.reset()
    form.reset(
      target.mode === 'add'
        ? {
            ...emptyEvidence(
              (evidence.data ?? []).map((e) => ({ id: e.evidence_id })),
            ),
            summary: '',
          }
        : {
            id: target.record.evidence_id,
            kind: target.record.kind,
            label: target.record.label,
            source: target.record.source,
            excerpt: target.record.excerpt,
            source_date: target.record.source_date ?? '',
            summary: '',
          },
    )
    setEditing(target)
  }

  const closeEditor = () => {
    if (
      form.formState.isDirty &&
      !window.confirm('Discard your unsaved evidence edits?')
    )
      return
    setEditing(null)
  }

  const submitEdit = (base: string) =>
    form.handleSubmit((values) => {
      if (!editing) return
      save.mutate(
        { values, base, target: editing },
        {
          onError: (error) => {
            if (isStale(error))
              setStale({
                error,
                retry: (next) =>
                  save.mutate({ values, base: next, target: editing }),
              })
          },
        },
      )
    })

  const errors = form.formState.errors
  const field = (id: string, error?: { message?: string }) => ({
    id,
    className: 'field-input',
    'aria-invalid': error ? true : undefined,
    'aria-describedby': describedBy(id, false, error),
  })

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted">
          Evidence in revision {revision.number}. Each change creates a new
          revision against this one; existing runs keep the revision they used.
        </p>
        {!readOnly && (
          <Button
            variant="primary"
            icon={<Plus aria-hidden className="size-4" />}
            onClick={() => openEditor({ mode: 'add' })}
            disabled={(evidence.data?.length ?? 0) >= LIMITS.evidence}
          >
            Add evidence
          </Button>
        )}
      </div>
      {readOnly && readOnlyReason && (
        <Notice tone="neutral">{readOnlyReason}</Notice>
      )}
      {evidence.isPending ? (
        <Loading label="Loading evidence…" />
      ) : evidence.isError ? (
        <ErrorState
          error={evidence.error}
          onRetry={() => void evidence.refetch()}
        />
      ) : evidence.data.length === 0 ? (
        <EmptyState title="No evidence in this revision" />
      ) : (
        <div className="space-y-3">
          {evidence.data.map((record) => (
            <EvidenceCard
              key={record.evidence_id}
              record={record}
              actions={
                !readOnly && (
                  <>
                    <Button
                      size="sm"
                      variant="ghost"
                      icon={<Pencil aria-hidden className="size-3.5" />}
                      onClick={() => openEditor({ mode: 'edit', record })}
                      aria-label={`Edit ${record.evidence_id}`}
                    >
                      Edit
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      icon={<Trash2 aria-hidden className="size-3.5" />}
                      onClick={() => {
                        onOutcome(null)
                        remove.reset()
                        setRemoveSummary('')
                        setRemoving(record)
                      }}
                      aria-label={`Remove ${record.evidence_id}`}
                    >
                      Remove
                    </Button>
                  </>
                )
              }
            />
          ))}
        </div>
      )}

      <Dialog
        open={Boolean(editing)}
        onClose={closeEditor}
        wide
        title={
          editing?.mode === 'edit'
            ? `Edit ${editing.record.evidence_id}`
            : 'Add evidence'
        }
        footer={
          <>
            <Button onClick={closeEditor}>Cancel</Button>
            <Button
              variant="primary"
              busy={save.isPending}
              onClick={() => void submitEdit(revision.id)()}
            >
              Save as new revision
            </Button>
          </>
        }
      >
        <form
          className="grid gap-3 md:grid-cols-3"
          onSubmit={(event) => {
            event.preventDefault()
            void submitEdit(revision.id)()
          }}
          noValidate
        >
          <Field label="ID" htmlFor="ev-id" error={errors.id?.message}>
            <input
              {...form.register('id')}
              {...field('ev-id', errors.id)}
              readOnly={editing?.mode === 'edit'}
            />
          </Field>
          <Field label="Kind" htmlFor="ev-kind">
            <select {...form.register('kind')} {...field('ev-kind')}>
              {EVIDENCE_KINDS.map((kind) => (
                <option key={kind} value={kind}>
                  {humanise(kind)}
                </option>
              ))}
            </select>
          </Field>
          <Field
            label="Source date"
            htmlFor="ev-date"
            error={errors.source_date?.message}
          >
            <input
              type="date"
              {...form.register('source_date')}
              {...field('ev-date', errors.source_date)}
            />
          </Field>
          <Field
            label="Label"
            htmlFor="ev-label"
            error={errors.label?.message}
            className="md:col-span-3"
          >
            <input
              {...form.register('label')}
              {...field('ev-label', errors.label)}
            />
          </Field>
          <Field
            label="Source"
            htmlFor="ev-source"
            error={errors.source?.message}
            className="md:col-span-3"
          >
            <input
              {...form.register('source')}
              {...field('ev-source', errors.source)}
            />
          </Field>
          <Field
            label="Excerpt"
            htmlFor="ev-excerpt"
            error={errors.excerpt?.message}
            className="md:col-span-3"
          >
            <textarea
              rows={5}
              maxLength={LIMITS.text}
              {...form.register('excerpt')}
              {...field('ev-excerpt', errors.excerpt)}
            />
          </Field>
          <Field
            label="Revision note"
            htmlFor="ev-summary"
            hint="Optional. Recorded with the new revision."
            className="md:col-span-3"
          >
            <input
              {...form.register('summary')}
              {...field('ev-summary')}
              aria-describedby="ev-summary-hint"
            />
          </Field>
          {save.isError && !isStale(save.error) && (
            <div className="md:col-span-3">
              <ErrorState error={save.error} context="Not saved" />
            </div>
          )}
        </form>
      </Dialog>

      <Dialog
        open={Boolean(removing)}
        onClose={() => setRemoving(null)}
        title={`Remove ${removing?.evidence_id ?? ''}?`}
        footer={
          <>
            <Button onClick={() => setRemoving(null)}>Cancel</Button>
            <Button
              variant="danger"
              busy={remove.isPending}
              onClick={() => {
                if (!removing) return
                const record = removing
                remove.mutate(
                  { record, base: revision.id },
                  {
                    onError: (error) => {
                      if (isStale(error))
                        setStale({
                          error,
                          retry: (next) =>
                            remove.mutate({ record, base: next }),
                        })
                    },
                  },
                )
              }}
            >
              Remove in a new revision
            </Button>
          </>
        }
      >
        <p>
          The evidence is removed from a new revision. Revision{' '}
          {revision.number} and runs that used it keep this item.
        </p>
        <Field label="Revision note" htmlFor="remove-summary" className="mt-3">
          <input
            id="remove-summary"
            className="field-input"
            value={removeSummary}
            maxLength={500}
            onChange={(event) => setRemoveSummary(event.target.value)}
          />
        </Field>
        {remove.isError && !isStale(remove.error) && (
          <div className="mt-3">
            <ErrorState error={remove.error} context="Not removed" />
          </div>
        )}
      </Dialog>

      <StaleRevisionDialog
        error={stale?.error ?? null}
        onClose={() => setStale(null)}
        onDiscard={() => {
          setStale(null)
          setEditing(null)
          setRemoving(null)
          form.reset()
          void refresh()
        }}
        onRebase={(current) => {
          const retry = stale?.retry
          setStale(null)
          retry?.(current)
        }}
      />
    </div>
  )
}
