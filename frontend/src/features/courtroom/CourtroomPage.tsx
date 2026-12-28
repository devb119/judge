import { useQuery, useQueryClient } from '@tanstack/react-query'
import { FileText, GitCompareArrows } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useLocation, useParams, useSearchParams } from 'react-router'
import type { AuthorityLocator, Role, WorkflowEvent } from '../../api/types'
import { useApi, useMode } from '../../app/mode'
import { ConnectionIndicator, RunStatusBadge } from '../../components/status'
import {
  Button,
  ErrorState,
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
  formatDateTime,
  humanise,
  plural,
  shortHash,
  shortId,
} from '../../lib/format'
import {
  PROFILE_LABELS,
  RUN_STATUS,
  describeEvent,
  isActive,
} from '../../lib/workflow'
import { ReplayNotice } from '../../components/ReplayNotice'
import { evidenceRevisionOf, replayOfRun } from '../../lib/replay'
import { ModeBadge, ProviderBadge } from '../runs/shared'
import { AuthoritiesView, DeliberationView, VerificationView } from './analysis'
import {
  agentViews,
  announceable,
  latestBudget,
  plannedStages,
  stageStates,
} from './derive'
import { ExecutionsView } from './ExecutionsView'
import { AgentBoard, RunMetrics, StageProgress } from './panels'
import { CancelRunButton, RerunButton } from './RunActions'
import { SourceInspectorProvider } from './SourceInspector'
import { SubmissionInspector } from './SubmissionInspector'
import { Timeline } from './Timeline'
import { useNewEvents, useRunEvents } from './useRunEvents'

const TABS = [
  'courtroom',
  'submissions',
  'deliberation',
  'verification',
  'authorities',
  'executions',
  'events',
] as const
type Tab = (typeof TABS)[number]

function useNow(active: boolean) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [active])
  return now
}

export default function CourtroomPage() {
  const { runId = '' } = useParams()
  const api = useApi()
  const { mode } = useMode()
  const queryClient = useQueryClient()
  const location = useLocation()
  const [params, setParams] = useSearchParams()
  const tab = (
    TABS.includes(params.get('tab') as Tab) ? params.get('tab') : 'courtroom'
  ) as Tab
  const [roleFilter, setRoleFilter] = useState('')
  const [announcement, setAnnouncement] = useState('')

  const run = useQuery({
    queryKey: ['run', runId],
    queryFn: ({ signal }) => api.getRun(runId, signal),
    refetchInterval: (query) =>
      isActive(query.state.data?.status) ? 5000 : false,
  })
  const { snapshot, store } = useRunEvents(runId)
  const active = isActive(run.data?.status)
  const now = useNow(active)

  const agents = useQuery({
    queryKey: ['agents', runId],
    queryFn: ({ signal }) => api.listAgents(runId, signal),
  })
  const submissions = useQuery({
    queryKey: ['submissions', runId],
    queryFn: ({ signal }) => api.listSubmissions(runId, { limit: 500 }, signal),
  })
  const report = useQuery({
    queryKey: ['report', runId],
    queryFn: ({ signal }) => api.getReport(runId, signal),
    enabled: Boolean(run.data?.report_available),
    staleTime: Infinity,
  })
  const caseQuery = useQuery({
    queryKey: ['case', run.data?.case_id],
    queryFn: ({ signal }) => api.getCase(run.data!.case_id, signal),
    enabled: Boolean(run.data?.case_id),
  })
  const profiles = useQuery({
    queryKey: ['profiles'],
    queryFn: ({ signal }) => api.profiles(signal),
    staleTime: 60_000,
  })

  // New events refresh the records they announce. The store batches events,
  // so each batch causes at most one refetch per record type.
  const lastAnnounced = useRef(0)
  const onEvents = useCallback(
    (batch: WorkflowEvent[]) => {
      const types = new Set(batch.map((e) => e.type.split('.')[0]))
      if (types.has('workflow') || types.has('stage'))
        void queryClient.invalidateQueries({ queryKey: ['run', runId] })
      if (types.has('agent'))
        void queryClient.invalidateQueries({ queryKey: ['agents', runId] })
      if (
        types.has('submission') ||
        types.has('clarification') ||
        types.has('rebuttal')
      )
        void queryClient.invalidateQueries({ queryKey: ['submissions', runId] })
      const latest = [...batch].reverse().find(announceable)
      if (latest && latest.sequence > lastAnnounced.current) {
        lastAnnounced.current = latest.sequence
        setAnnouncement(describeEvent(latest))
      }
    },
    [queryClient, runId],
  )
  useNewEvents(store, onEvents)

  // The stream saw a terminal event: confirm the final state from the API.
  useEffect(() => {
    if (snapshot.terminal && active) {
      void queryClient.invalidateQueries({ queryKey: ['run', runId] })
      void queryClient.invalidateQueries({ queryKey: ['agents', runId] })
      void queryClient.invalidateQueries({ queryKey: ['submissions', runId] })
    }
  }, [snapshot.terminal, active, queryClient, runId])

  const events = snapshot.events
  const entries = useMemo(
    () => submissions.data?.items ?? [],
    [submissions.data],
  )
  const locators = useMemo(() => {
    const map = new Map<string, AuthorityLocator>()
    for (const e of entries)
      for (const l of e.submission.authority_locators ?? [])
        if (!map.has(l.id) || (!map.get(l.id)!.citation && l.citation))
          map.set(l.id, l)
    return [...map.values()]
  }, [entries])

  if (run.isPending) return <Loading label="Loading run…" />
  if (run.isError)
    return <ErrorState error={run.error} onRetry={() => void run.refetch()} />
  const r = run.data
  const profileStages =
    profiles.data?.find((p) => p.name === r.profile)?.stages ?? []
  const planned = plannedStages(events, profileStages)
  const stages = stageStates(events, planned, !active)
  const views = agentViews(events)
  const budget = latestBudget(events)
  const finalReport = report.data?.report ?? null
  const replayed = (location.state as { replayed?: boolean } | null)?.replayed
  const replay = replayOfRun(r)
  const evidenceSource = evidenceRevisionOf(r)

  return (
    <SourceInspectorProvider
      caseId={evidenceSource.caseId}
      revisionId={evidenceSource.revisionId}
      locators={locators}
    >
      <div className="space-y-5">
        <PageHeader
          eyebrow={
            <Link to={`/cases/${r.case_id}`} className="hover:underline">
              {caseQuery.data?.title ?? `Case ${shortId(r.case_id)}`}
            </Link>
          }
          title={`Run ${shortId(r.id)}`}
          description={
            <span className="flex flex-wrap items-center gap-2">
              <RunStatusBadge status={r.status} />
              <span>{PROFILE_LABELS[r.profile] ?? r.profile}</span>
              <ModeBadge mode={r.mode} />
              <ProviderBadge provider={r.provider} model={r.model} />
              <Link
                to={`/cases/${r.case_id}/revisions/${r.revision_id}`}
                className="text-accent hover:underline"
              >
                Revision {r.revision_number}
              </Link>
              <ConnectionIndicator
                status={snapshot.status}
                attempt={snapshot.reconnectAttempt}
              />
            </span>
          }
          actions={
            <>
              {r.report_available && (
                <LinkButton
                  to={`/runs/${r.id}/report`}
                  variant="primary"
                  icon={<FileText aria-hidden className="size-4" />}
                >
                  Report
                </LinkButton>
              )}
              <CancelRunButton run={r} />
              {!active && (
                <RerunButton
                  run={r}
                  currentRevisionId={caseQuery.data?.current_revision_id}
                />
              )}
              {!active && (
                <LinkButton
                  to={`/runs/compare?runs=${r.id}`}
                  icon={<GitCompareArrows aria-hidden className="size-4" />}
                >
                  Compare
                </LinkButton>
              )}
            </>
          }
        />

        <div aria-live="polite" className="sr-only">
          {announcement}
        </div>

        {replayed && (
          <Notice tone="neutral" role="status">
            The server returned the run already created for this request, so no
            duplicate run was started.
          </Notice>
        )}
        {replay ? (
          <ReplayNotice replay={replay} />
        ) : (
          mode === 'demo' && (
            <Notice tone="warning">
              Recorded run captured from the real backend with the offline mock
              provider. Event timing is simulated in the browser; content is the
              recorded output.
            </Notice>
          )
        )}
        <Notice tone="neutral">
          {RUN_STATUS[r.status]?.description} Outputs are research material for
          human review, never decisions.
          {r.mode === 'assistance' &&
            ' Neutral assistance mode: no finding is simulated.'}
        </Notice>
        {r.status === 'cancellation_requested' && (
          <Notice tone="warning" role="status">
            Cancellation requested at {formatDateTime(r.cancel_requested_at)}.
            The run is not cancelled until the worker confirms it.
          </Notice>
        )}
        {r.error_code && (
          <Notice tone="danger" title={humanise(r.error_code)}>
            {r.error_message ?? 'The run reported an error.'}
          </Notice>
        )}
        {snapshot.error && snapshot.status === 'disconnected' && (
          <div className="flex flex-wrap items-center gap-3">
            <ErrorState error={snapshot.error} context="Live updates stopped" />
            <Button onClick={() => store?.retry()}>Reconnect</Button>
          </div>
        )}
        {snapshot.status === 'polling' && (
          <Notice tone="warning" role="status">
            The live stream is unavailable, so persisted events are refreshed
            periodically instead.
          </Notice>
        )}
        {snapshot.serverWarning && (
          <Notice tone="warning">{snapshot.serverWarning}</Notice>
        )}

        <Section title="Stages">
          <StageProgress stages={stages} />
        </Section>

        <Tabs
          label="Run sections"
          value={tab}
          onChange={(id) => {
            const next = new URLSearchParams(params)
            next.set('tab', id)
            setParams(next, { replace: true })
          }}
          tabs={[
            { id: 'courtroom', label: 'Courtroom' },
            { id: 'submissions', label: 'Submissions', count: entries.length },
            { id: 'deliberation', label: 'Deliberation' },
            { id: 'verification', label: 'Verification' },
            { id: 'authorities', label: 'Authorities', count: locators.length },
            {
              id: 'executions',
              label: 'Executions',
              count: agents.data?.length,
            },
            { id: 'events', label: 'Events', count: events.length },
          ]}
        />

        <TabPanel id="courtroom" active={tab === 'courtroom'}>
          <div className="grid gap-5 xl:grid-cols-[1fr_24rem]">
            <AgentBoard
              views={views}
              selected={roleFilter}
              onSelect={(role: Role) => {
                setRoleFilter(role)
                const next = new URLSearchParams(params)
                next.set('tab', 'submissions')
                setParams(next, { replace: true })
              }}
            />
            <div className="space-y-5">
              <Section title="Usage">
                <RunMetrics run={r} budget={budget} now={now} />
              </Section>
              <Section
                title="Latest events"
                actions={
                  <button
                    type="button"
                    className="text-sm font-medium text-accent hover:underline"
                    onClick={() => {
                      const next = new URLSearchParams(params)
                      next.set('tab', 'events')
                      setParams(next, { replace: true })
                    }}
                  >
                    All events
                  </button>
                }
              >
                {!snapshot.historyLoaded ? (
                  <Loading label="Loading event history…" />
                ) : (
                  <Timeline events={events} compact />
                )}
              </Section>
            </div>
          </div>
        </TabPanel>

        <TabPanel id="submissions" active={tab === 'submissions'}>
          {submissions.isPending ? (
            <Loading />
          ) : submissions.isError ? (
            <ErrorState
              error={submissions.error}
              onRetry={() => void submissions.refetch()}
            />
          ) : (
            <SubmissionInspector
              submissions={entries}
              roleFilter={roleFilter}
              onRoleFilter={setRoleFilter}
            />
          )}
        </TabPanel>

        <TabPanel id="deliberation" active={tab === 'deliberation'}>
          <DeliberationView
            report={finalReport}
            submissions={entries}
            events={events}
          />
        </TabPanel>

        <TabPanel id="verification" active={tab === 'verification'}>
          <VerificationView
            report={finalReport}
            submissions={entries}
            events={events}
          />
        </TabPanel>

        <TabPanel id="authorities" active={tab === 'authorities'}>
          <AuthoritiesView submissions={entries} report={finalReport} />
        </TabPanel>

        <TabPanel id="executions" active={tab === 'executions'}>
          <ExecutionsView
            runId={r.id}
            executions={agents.data ?? []}
            isPending={agents.isPending}
            error={agents.error}
          />
        </TabPanel>

        <TabPanel id="events" active={tab === 'events'}>
          <Section>
            <div className="mb-3 flex flex-wrap items-center gap-3 text-sm text-muted">
              <ConnectionIndicator
                status={snapshot.status}
                attempt={snapshot.reconnectAttempt}
              />
              <span>Last sequence {snapshot.lastSequence}</span>
              {snapshot.gapsRecovered > 0 && (
                <span>
                  {plural(snapshot.gapsRecovered, 'sequence gap')} recovered
                  from persisted history
                </span>
              )}
            </div>
            <Timeline events={events} />
          </Section>
        </TabPanel>

        <Section title="Run record">
          <KeyValues
            items={[
              [
                'Run ID',
                <span key="id" className="mono">
                  {r.id}
                </span>,
              ],
              ['Created', formatDateTime(r.created_at)],
              ['Started', formatDateTime(r.started_at)],
              ['Finished', formatDateTime(r.finished_at)],
              ['Termination', humanise(r.termination_reason)],
              ['Retrieval', humanise(r.retrieval_mode)],
              ['Config version', r.config_version],
              ['Prompt version', r.prompt_version],
              [
                'Dossier fingerprint',
                <span key="f" className="mono" title={r.dossier_fingerprint}>
                  {shortHash(r.dossier_fingerprint)}
                </span>,
              ],
              ...(r.rerun_of
                ? ([
                    [
                      'Rerun of',
                      <Link
                        key="rr"
                        to={`/runs/${r.rerun_of}`}
                        className="mono text-accent hover:underline"
                      >
                        {shortId(r.rerun_of)}
                      </Link>,
                    ],
                  ] as [string, React.ReactNode][])
                : []),
            ]}
          />
        </Section>
      </div>
    </SourceInspectorProvider>
  )
}
