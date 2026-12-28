import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import type { ApiError } from '../../api/errors'
import type {
  CaseDetail,
  EvidenceMetadata,
  RevisionDetail,
} from '../../api/types'
import { useApi } from '../../app/mode'
import { UnsavedChanges } from '../../components/UnsavedChanges'
import { Button, ErrorState, Field, Notice } from '../../components/ui'
import { DossierEditor } from './DossierEditor'
import {
  dossierFormSchema,
  dossierToForm,
  formToRevision,
  type DossierForm,
} from './dossierForm'
import {
  isStale,
  revisionOutcome,
  type RevisionOutcome,
  StaleRevisionDialog,
  useRevisionRefresh,
} from './revisionSupport'

/**
 * Edit the whole dossier; saving creates one new immutable revision. Render
 * with `key={revision.id}` so a new current revision starts a fresh form.
 */
export function DossierRevisionEditor({
  caseDetail,
  revision,
  onOutcome,
}: {
  caseDetail: CaseDetail
  revision: RevisionDetail
  /** Kept by the case page so it survives the remount a new revision causes. */
  onOutcome: (outcome: RevisionOutcome | null) => void
}) {
  const api = useApi()
  const refresh = useRevisionRefresh(caseDetail.id)
  const metadata = revision.evidence_metadata as Record<
    string,
    EvidenceMetadata
  >
  const form = useForm<DossierForm>({
    resolver: zodResolver(dossierFormSchema),
    defaultValues: dossierToForm(revision.dossier, metadata),
  })
  const [summary, setSummary] = useState('')
  const [stale, setStale] = useState<ApiError | null>(null)
  const [base, setBase] = useState(revision.id)

  const save = useMutation({
    mutationFn: ({ values, baseId }: { values: DossierForm; baseId: string }) =>
      api.createRevision(caseDetail.id, {
        ...formToRevision(values, caseDetail.classification, metadata),
        base_revision_id: baseId,
        summary: summary.trim() || 'Dossier edited',
      }),
    onSuccess: async (result) => {
      onOutcome(revisionOutcome(result))
      setSummary('')
      form.reset(form.getValues())
      await refresh()
    },
    onError: (error) => {
      if (isStale(error)) setStale(error)
    },
  })

  const submit = form.handleSubmit((values) => {
    onOutcome(null)
    save.mutate({ values, baseId: base })
  })

  return (
    <form onSubmit={submit} noValidate className="space-y-4">
      <UnsavedChanges when={form.formState.isDirty} />
      <Notice tone="neutral">
        Editing revision {revision.number}. Saving creates a new revision; the
        server rejects the save if another revision was created in the meantime.
      </Notice>
      <DossierEditor form={form} classification={caseDetail.classification} />
      <Field
        label="Revision note"
        htmlFor="revision-summary"
        hint="Optional. Recorded with the new revision."
      >
        <input
          id="revision-summary"
          className="field-input max-w-xl"
          maxLength={500}
          value={summary}
          onChange={(event) => setSummary(event.target.value)}
          aria-describedby="revision-summary-hint"
        />
      </Field>
      {save.isError && !isStale(save.error) && (
        <ErrorState error={save.error} context="Not saved" />
      )}
      {Object.keys(form.formState.errors).length > 0 && (
        <Notice tone="danger" role="alert">
          Some fields need attention. Errors are shown next to each field.
        </Notice>
      )}
      <div className="flex gap-2">
        <Button
          type="submit"
          variant="primary"
          busy={save.isPending}
          disabled={!form.formState.isDirty}
        >
          Save as new revision
        </Button>
        <Button
          disabled={!form.formState.isDirty}
          onClick={() => form.reset(dossierToForm(revision.dossier, metadata))}
        >
          Discard edits
        </Button>
      </div>
      <StaleRevisionDialog
        error={stale}
        onClose={() => setStale(null)}
        onDiscard={() => {
          setStale(null)
          form.reset(dossierToForm(revision.dossier, metadata))
          void refresh()
        }}
        onRebase={(current) => {
          setStale(null)
          setBase(current)
          save.mutate({ values: form.getValues(), baseId: current })
        }}
      />
    </form>
  )
}
