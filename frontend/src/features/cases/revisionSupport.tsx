/* eslint-disable react-refresh/only-export-components */
import { useQueryClient } from '@tanstack/react-query'
import { useCallback } from 'react'
import { ApiError } from '../../api/errors'
import type { RevisionResult } from '../../api/types'
import { Button, Dialog, Notice } from '../../components/ui'

export function isStale(error: unknown): error is ApiError {
  return error instanceof ApiError && error.code === 'stale_revision'
}

/** Refresh everything that depends on a case's current revision. */
export function useRevisionRefresh(caseId: string) {
  const queryClient = useQueryClient()
  return useCallback(async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['case', caseId] }),
      queryClient.invalidateQueries({ queryKey: ['revisions', caseId] }),
      queryClient.invalidateQueries({ queryKey: ['evidence', caseId] }),
      queryClient.invalidateQueries({ queryKey: ['cases'] }),
    ])
  }, [queryClient, caseId])
}

export type RevisionOutcome = { tone: 'success' | 'neutral'; text: string }

export function RevisionOutcomeNotice({
  outcome,
}: {
  outcome: RevisionOutcome | null
}) {
  if (!outcome) return null
  return (
    <Notice
      tone={outcome.tone === 'success' ? 'success' : 'neutral'}
      role="status"
    >
      {outcome.text}
    </Notice>
  )
}

export function revisionOutcome(result: RevisionResult): RevisionOutcome {
  return result.created
    ? {
        tone: 'success',
        text: `Saved as revision ${result.revision.number}. Earlier revisions and runs are unchanged.`,
      }
    : {
        tone: 'neutral',
        text: `No new revision: the content is identical to revision ${result.revision.number}.`,
      }
}

/**
 * Shown on 409 stale_revision. Nothing was saved; the person decides whether
 * to discard their edits or deliberately apply them on the newer revision.
 */
export function StaleRevisionDialog({
  error,
  onClose,
  onDiscard,
  onRebase,
}: {
  error: ApiError | null
  onClose(): void
  onDiscard(): void
  onRebase?: (currentRevisionId: string) => void
}) {
  const current =
    typeof error?.context.current_revision_id === 'string'
      ? error.context.current_revision_id
      : null
  return (
    <Dialog
      open={Boolean(error)}
      onClose={onClose}
      title="A newer revision exists"
      footer={
        <>
          <Button onClick={onClose}>Keep editing</Button>
          {onRebase && current && (
            <Button onClick={() => onRebase(current)}>
              Apply my edits to the newer revision
            </Button>
          )}
          <Button variant="primary" onClick={onDiscard}>
            Discard my edits and reload
          </Button>
        </>
      }
    >
      <p>
        Someone saved a newer revision of this case after you started editing.
        Your edits were <strong>not saved</strong>, and nothing was overwritten.
      </p>
      <p className="mt-2 text-muted">
        Reload to see the newer revision, or apply your edits on top of it.
        Applying replaces the newer content with your version, so review the
        newer revision first if you are unsure.
      </p>
    </Dialog>
  )
}
