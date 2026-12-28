/**
 * Demo Mode workflow replay.
 *
 * A demo run replays a run recorded from the real backend (mock provider).
 * Events are revealed at a fixed pace from the run's creation time, so the
 * state is a pure function of the clock: a refreshed page resumes where the
 * replay should be. Records (executions, submissions) appear when the event
 * that announced them is revealed. Cancellation truncates the replay and adds
 * the same lifecycle events the backend emits; a truncated replay has no
 * report because none was recorded for that state.
 */
import type {
  ExecutionDetail,
  RunDetail,
  SubmissionEntry,
  WorkflowConfig,
  WorkflowEvent,
} from '../api/types'
import type { CapturedRun } from './fixtures'

export type ReplayRun = {
  /** The replay's own identifier. It never replaces a recorded identifier. */
  id: string
  /** The recorded run (fixture) whose outputs are replayed. */
  template: string
  /** What the user asked to run. Recorded outputs were not produced from it. */
  caseId: string
  revisionId: string
  revisionNumber: number
  requestedFingerprint: string
  requestedConfig: WorkflowConfig
  createdAt: number
  cancelAt: number | null
  rerunOf: string | null
  idempotencyKey: string | null
  digest: string
}

/** Provenance attached to every replay resource and export. */
export type ReplayProvenance = {
  kind: 'demo-replay'
  note: string
  independent_observation: false
  scientific_use: 'excluded'
  replay_run_id: string
  requested: {
    case_id: string
    revision_id: string
    revision_number: number
    dossier_fingerprint: string
    config: WorkflowConfig
  }
  source: {
    fixture: string
    run_id: string
    case_id: string
    revision_id: string
    revision_number: number
    dossier_fingerprint: string
    config: WorkflowConfig
    provider: string
    model: string | null
    prompt_version: string
    report_sha256: string | null
    markdown_sha256: string | null
  }
  dossier_matches_source: boolean
  config_matches_source: boolean
  /** Human-readable differences between the request and the recorded run. */
  differences: string[]
}

export type Materialised = {
  detail: RunDetail
  events: WorkflowEvent[]
  agents: ExecutionDetail[]
  submissions: SubmissionEntry[]
  terminal: boolean
  cancelledByUser: boolean
  template: CapturedRun
  provenance: ReplayProvenance
}

export const DEFAULT_PACE_MS = 450
export const REPLAY_FIXTURE = 'frontend/src/mocks/fixtures/runs.json'

const TERMINAL_TYPES = new Set([
  'workflow.completed',
  'workflow.cancelled',
  'workflow.failed',
  'workflow.interrupted',
])

function eventId(runId: string, sequence: number): string {
  return `${runId.slice(0, 24)}${sequence.toString(16).padStart(12, '0')}`
}

/** Keys compared between a requested and a recorded configuration. */
const CONFIG_KEYS = [
  'profile',
  'mode',
  'provider',
  'model',
  'research_authorised',
  'assisted_verification',
  'retrieval_mode',
  'lexical_fallback',
  'context_budget_tokens',
  'consent_remote_generation',
  'consent_remote_embedding',
  'policy',
  'budgets',
  'role_limits',
] as const

function stable(value: unknown): string {
  if (value === undefined || value === null) return 'null'
  if (Array.isArray(value)) return `[${value.map(stable).join(',')}]`
  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>)
      .filter(([, v]) => v !== undefined && v !== null)
      .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
    return `{${entries.map(([k, v]) => `${JSON.stringify(k)}:${stable(v)}`).join(',')}}`
  }
  return JSON.stringify(value)
}

/** Configuration keys the request sets differently from the recording. */
export function configDifferences(
  requested: WorkflowConfig,
  recorded: WorkflowConfig,
): string[] {
  const req = requested as Record<string, unknown>
  const rec = recorded as Record<string, unknown>
  return CONFIG_KEYS.filter(
    (key) =>
      key in req &&
      req[key] !== undefined &&
      stable(req[key]) !== stable(rec[key]),
  )
}

export function replayProvenance(
  template: CapturedRun,
  replay: ReplayRun,
): ReplayProvenance {
  const source = template.detail
  const dossierMatches =
    replay.requestedFingerprint === source.dossier_fingerprint
  const configKeys = configDifferences(replay.requestedConfig, source.config)
  const differences = [
    ...(dossierMatches
      ? []
      : [
          'The requested revision has a different dossier fingerprint from the recorded run. The recorded outputs were not produced from the requested dossier.',
        ]),
    ...configKeys.map(
      (key) =>
        `Requested ${key.replace(/_/g, ' ')} differs from the recorded run; the recorded value was used.`,
    ),
  ]
  return {
    kind: 'demo-replay',
    note: 'Demo Mode replay of a run recorded with the offline mock provider. The recorded outputs, identifiers inside them and their hashes belong to the source run. This replay is not an independent observation and is excluded from scientific evaluation.',
    independent_observation: false,
    scientific_use: 'excluded',
    replay_run_id: replay.id,
    requested: {
      case_id: replay.caseId,
      revision_id: replay.revisionId,
      revision_number: replay.revisionNumber,
      dossier_fingerprint: replay.requestedFingerprint,
      config: replay.requestedConfig,
    },
    source: {
      fixture: REPLAY_FIXTURE,
      run_id: source.id,
      case_id: source.case_id,
      revision_id: source.revision_id,
      revision_number: source.revision_number,
      dossier_fingerprint: source.dossier_fingerprint,
      config: source.config,
      provider: source.provider,
      model: source.model,
      prompt_version: source.prompt_version,
      report_sha256: template.report?.report_sha256 ?? null,
      markdown_sha256: template.markdown_sha256 ?? null,
    },
    dossier_matches_source: dossierMatches,
    config_matches_source: configKeys.length === 0,
    differences,
  }
}

const bindCache = new Map<string, CapturedRun>()

/**
 * The template's resource envelopes addressed under the replay's run ID.
 * Only top-level ``run_id`` fields change: recorded content (submissions,
 * report bodies, event data, fingerprints and digests) stays byte-identical,
 * so every recorded hash keeps its meaning.
 */
export function rebind(template: CapturedRun, replay: ReplayRun): CapturedRun {
  const cached = bindCache.get(replay.id)
  if (cached) return cached
  const bound: CapturedRun = {
    ...template,
    events: template.events.map((e) => ({ ...e, run_id: replay.id })),
    agents: template.agents.map((a) => ({ ...a, run_id: replay.id })),
    submissions: template.submissions.map((s) => ({ ...s, run_id: replay.id })),
    report: template.report ? { ...template.report, run_id: replay.id } : null,
  }
  bindCache.set(replay.id, bound)
  return bound
}

export function clearReplayCache() {
  bindCache.clear()
}

function iso(ms: number): string {
  return new Date(ms).toISOString()
}

function budgetFrom(events: WorkflowEvent[]): Record<string, number> {
  for (let i = events.length - 1; i >= 0; i--) {
    if (events[i].type === 'budget.updated') {
      return (events[i].data ?? {}) as Record<string, number>
    }
  }
  return {}
}

export function materialise(
  template: CapturedRun,
  replay: ReplayRun,
  now: number,
  pace = DEFAULT_PACE_MS,
): Materialised {
  const tpl = rebind(template, replay)
  const provenance = replayProvenance(template, replay)
  const timeOf = (index: number) => replay.createdAt + index * pace
  const all = tpl.events.map((event, index) => ({
    ...event,
    event_id: eventId(replay.id, event.sequence),
    timestamp: iso(timeOf(index)),
    data:
      event.type === 'workflow.queued'
        ? {
            ...(event.data ?? {}),
            rerun_of: replay.rerunOf,
            revision_number: replay.revisionNumber,
          }
        : event.data,
  }))
  const revealedAt = (time: number) =>
    Math.min(all.length, Math.floor((time - replay.createdAt) / pace) + 1)

  let events: WorkflowEvent[]
  let cancelledByUser = false
  if (replay.cancelAt !== null && revealedAt(replay.cancelAt) < all.length) {
    cancelledByUser = true
    const k = Math.max(1, revealedAt(replay.cancelAt))
    const before = all.slice(0, k)
    const startedIndex = before.findIndex((e) => e.type === 'workflow.started')
    const extra: WorkflowEvent[] = []
    let sequence = k
    const stage = before[before.length - 1]?.stage ?? 'pending'
    if (startedIndex === -1) {
      // Cancelled while queued: no agents ran.
      extra.push({
        event_id: eventId(replay.id, ++sequence),
        run_id: replay.id,
        sequence,
        timestamp: iso(replay.cancelAt),
        type: 'workflow.cancelled',
        stage: 'finished',
        role: null,
        round: null,
        record_ids: [],
        data: {
          status: 'cancelled',
          executions: 0,
          termination: 'cancelled',
          final_status: 'absent',
        },
      })
    } else {
      extra.push({
        event_id: eventId(replay.id, ++sequence),
        run_id: replay.id,
        sequence,
        timestamp: iso(replay.cancelAt),
        type: 'workflow.cancellation_requested',
        stage,
        role: null,
        round: null,
        record_ids: [],
        data: {},
      })
      const finishedIds = new Set(
        before
          .filter(
            (e) => e.type === 'agent.completed' || e.type === 'agent.failed',
          )
          .flatMap((e) => e.record_ids ?? []),
      )
      for (const started of before.filter((e) => e.type === 'agent.started')) {
        const id = started.record_ids?.[0]
        if (!id || finishedIds.has(id)) continue
        extra.push({
          event_id: eventId(replay.id, ++sequence),
          run_id: replay.id,
          sequence,
          timestamp: iso(replay.cancelAt + pace / 2),
          type: 'agent.failed',
          stage: started.stage,
          role: started.role,
          round: started.round,
          record_ids: [id],
          data: {
            task: (started.data as Record<string, unknown> | undefined)?.task,
            tools: [],
            checks: {},
            status: 'cancelled',
            coverage: [],
            error_code: 'cancelled',
            usage_basis: 'unknown',
          },
        })
      }
      const executions = new Set(
        [...before, ...extra]
          .filter(
            (e) => e.type === 'agent.completed' || e.type === 'agent.failed',
          )
          .flatMap((e) => e.record_ids ?? []),
      ).size
      extra.push({
        event_id: eventId(replay.id, ++sequence),
        run_id: replay.id,
        sequence,
        timestamp: iso(replay.cancelAt + pace),
        type: 'workflow.cancelled',
        stage: 'finished',
        role: null,
        round: null,
        record_ids: [],
        data: {
          status: 'cancelled',
          executions,
          termination: 'cancelled',
          final_status: 'absent',
        },
      })
    }
    events = [...before, ...extra].filter(
      (e) => new Date(e.timestamp).getTime() <= now,
    )
  } else {
    events = all.slice(0, Math.max(1, revealedAt(now)))
  }

  const visibleIds = new Set(events.flatMap((e) => e.record_ids ?? []))
  const failedIds = new Set(
    events
      .filter(
        (e) => e.type === 'agent.failed' && e.data?.status === 'cancelled',
      )
      .flatMap((e) => e.record_ids ?? []),
  )
  const completedIds = new Set(
    events
      .filter((e) => e.type === 'agent.completed' || e.type === 'agent.failed')
      .flatMap((e) => e.record_ids ?? []),
  )
  const agents = tpl.agents
    .filter((a) => completedIds.has(a.id))
    .map((agent) =>
      failedIds.has(agent.id) && cancelledByUser
        ? {
            ...agent,
            status: 'cancelled' as const,
            error_code: 'cancelled',
            submission_id: null,
            usage_basis: 'unknown',
            input_tokens: null,
            output_tokens: null,
            record: {
              ...agent.record,
              status: 'cancelled' as const,
              error_code: 'cancelled',
              submission_id: null,
              usage_basis: 'unknown' as const,
            },
          }
        : agent,
    )
  const submissions = tpl.submissions.filter((s) => visibleIds.has(s.id))

  const last = events[events.length - 1]
  const terminal = TERMINAL_TYPES.has(last.type)
  const started = events.find((e) => e.type === 'workflow.started')
  const cancelEvent = events.find(
    (e) => e.type === 'workflow.cancellation_requested',
  )
  const budget = budgetFrom(events)
  const final = tpl.detail
  let status: RunDetail['status'] = 'queued'
  if (terminal) status = cancelledByUser ? 'cancelled' : final.status
  else if (cancelEvent) status = 'cancellation_requested'
  else if (started) status = 'running'

  const useFinal = terminal && !cancelledByUser
  const detail: RunDetail = {
    ...final,
    id: replay.id,
    case_id: replay.caseId,
    revision_id: replay.revisionId,
    revision_number: replay.revisionNumber,
    rerun_of: replay.rerunOf,
    // Execution provenance: the dossier and configuration that produced the
    // recorded outputs. The request is kept separately in the manifest.
    dossier_fingerprint: final.dossier_fingerprint,
    config: final.config,
    manifest: { ...final.manifest, demo_replay: provenance },
    status,
    stage: last.stage,
    termination_reason: terminal
      ? cancelledByUser
        ? 'cancelled'
        : final.termination_reason
      : null,
    agent_executions: useFinal ? final.agent_executions : agents.length,
    tool_calls: useFinal ? final.tool_calls : (budget.tool_calls ?? 0),
    input_tokens: useFinal ? final.input_tokens : null,
    output_tokens: useFinal ? final.output_tokens : null,
    estimated_input_tokens: useFinal
      ? final.estimated_input_tokens
      : (budget.estimated_input_tokens ?? 0),
    estimated_output_tokens: useFinal ? final.estimated_output_tokens : 0,
    estimated_cost_usd: useFinal ? final.estimated_cost_usd : null,
    created_at: iso(replay.createdAt),
    started_at: started ? started.timestamp : null,
    finished_at: terminal ? last.timestamp : null,
    usage: useFinal ? final.usage : null,
    outcome: useFinal
      ? { ...final.outcome, demo_replay: true }
      : terminal
        ? { cancellation: 'requested_by_user', demo_replay: true }
        : { demo_replay: true },
    error_code: useFinal ? final.error_code : null,
    error_message: useFinal ? final.error_message : null,
    cancel_requested_at: cancelEvent ? cancelEvent.timestamp : null,
    cancel_acknowledged_at: terminal && cancelledByUser ? last.timestamp : null,
    heartbeat_at: terminal ? last.timestamp : iso(now),
    last_sequence: last.sequence,
    report_available: useFinal && tpl.report !== null,
  }
  return {
    detail,
    events,
    agents,
    submissions,
    terminal,
    cancelledByUser,
    template: tpl,
    provenance,
  }
}
