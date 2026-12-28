import { useMutation, useQueryClient } from '@tanstack/react-query'
import { RotateCcw, Square } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router'
import type { CancelResult, RunDetail, RunSummary } from '../../api/types'
import { useApi, useMode } from '../../app/mode'
import { Button, Dialog, ErrorState, Notice } from '../../components/ui'
import { newIdempotencyKey } from '../../lib/links'
import { isActive } from '../../lib/workflow'

const OUTCOME_TEXT: Record<CancelResult['outcome'], string> = {
  cancelled: 'The run was still queued and is now cancelled.',
  requested:
    'Cancellation requested. The worker stops at its next checkpoint; the status changes once the server confirms it.',
  already_requested:
    'Cancellation was already requested; waiting for the worker.',
  terminal: 'The run had already finished; nothing was cancelled.',
}

export function CancelRunButton({ run }: { run: RunSummary | RunDetail }) {
  const api = useApi()
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const cancel = useMutation({
    mutationFn: () => api.cancelRun(run.id),
    onSuccess: (result) => {
      queryClient.setQueryData(['run', run.id], result.run)
      void queryClient.invalidateQueries({ queryKey: ['runs'] })
      void queryClient.invalidateQueries({ queryKey: ['overview'] })
    },
  })
  if (!isActive(run.status)) return null
  const requested = run.status === 'cancellation_requested'
  return (
    <>
      <Button
        icon={<Square aria-hidden className="size-4" />}
        onClick={() => {
          cancel.reset()
          setOpen(true)
        }}
        disabled={requested}
        title={requested ? 'Cancellation already requested' : undefined}
      >
        {requested ? 'Cancellation requested' : 'Cancel run'}
      </Button>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title="Cancel this run?"
        footer={
          cancel.isSuccess ? (
            <Button variant="primary" onClick={() => setOpen(false)}>
              Close
            </Button>
          ) : (
            <>
              <Button onClick={() => setOpen(false)}>Keep running</Button>
              <Button
                variant="danger"
                busy={cancel.isPending}
                onClick={() => cancel.mutate()}
              >
                Request cancellation
              </Button>
            </>
          )
        }
      >
        {cancel.isSuccess ? (
          <Notice
            tone={cancel.data.outcome === 'cancelled' ? 'success' : 'neutral'}
            role="status"
          >
            {OUTCOME_TEXT[cancel.data.outcome]}
          </Notice>
        ) : (
          <div className="space-y-2">
            <p>
              A queued run is cancelled immediately. A running run stops at the
              worker's next checkpoint, so agents already executing may finish
              first. Completed records are kept.
            </p>
            <p className="text-muted">
              Cancelling does not reverse charges for remote requests already
              made.
            </p>
            {cancel.isError && (
              <ErrorState error={cancel.error} context="Not cancelled" />
            )}
          </div>
        )}
      </Dialog>
    </>
  )
}

export function RerunButton({
  run,
  currentRevisionId,
}: {
  run: RunSummary | RunDetail
  currentRevisionId?: string | null
}) {
  const api = useApi()
  const { mode } = useMode()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [useCurrent, setUseCurrent] = useState(false)
  const [attempt, setAttempt] = useState(0)
  // A fresh key per dialog opening and choice; retries within it reuse the key.
  const key = useMemo(() => newIdempotencyKey('rerun'), [attempt, useCurrent]) // eslint-disable-line react-hooks/exhaustive-deps
  const rerun = useMutation({
    mutationFn: async () => {
      if (mode === 'demo') {
        const demo = await import('../../mocks/demoBackend')
        demo.getDemoBackend().setNextTemplate(null)
      }
      return api.rerun(
        run.id,
        { use_current_revision: useCurrent, config: null },
        key,
      )
    },
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: ['runs'] })
      void queryClient.invalidateQueries({ queryKey: ['overview'] })
      setOpen(false)
      navigate(`/runs/${result.data.id}`)
    },
  })
  const differs = currentRevisionId && currentRevisionId !== run.revision_id
  return (
    <>
      <Button
        icon={<RotateCcw aria-hidden className="size-4" />}
        onClick={() => {
          rerun.reset()
          setAttempt((n) => n + 1)
          setOpen(true)
        }}
      >
        Rerun
      </Button>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title="Rerun with the same configuration"
        footer={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button
              variant="primary"
              busy={rerun.isPending}
              onClick={() => rerun.mutate()}
            >
              Start rerun
            </Button>
          </>
        }
      >
        <fieldset className="space-y-2">
          <legend className="mb-2 font-medium">Dossier revision</legend>
          <label className="flex items-start gap-2">
            <input
              type="radio"
              name="rerun-revision"
              className="mt-0.5 accent-navy"
              checked={!useCurrent}
              onChange={() => setUseCurrent(false)}
            />
            <span>
              Original revision (r{run.revision_number})
              <span className="block text-xs text-muted">
                Repeats the run on exactly the same dossier.
              </span>
            </span>
          </label>
          <label className="flex items-start gap-2">
            <input
              type="radio"
              name="rerun-revision"
              className="mt-0.5 accent-navy"
              checked={useCurrent}
              onChange={() => setUseCurrent(true)}
            />
            <span>
              Case's current revision
              <span className="block text-xs text-muted">
                {differs
                  ? 'Includes evidence edits made since this run.'
                  : 'Currently the same revision as this run.'}
              </span>
            </span>
          </label>
        </fieldset>
        <p className="mt-3 text-xs text-muted">
          The stored configuration is reused and permissions are checked again.
          Remote providers would need fresh consent and the execution token.
          Outputs of commercial models are not exactly reproducible.
        </p>
        {rerun.isError && (
          <div className="mt-3">
            <ErrorState error={rerun.error} context="Rerun not started" />
          </div>
        )}
      </Dialog>
    </>
  )
}
