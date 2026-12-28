/**
 * Pure views over persisted workflow events and records. Everything here is
 * derived from data the backend recorded; nothing estimates progress, scores
 * a party or infers correctness.
 */
import type {
  AuthorityLocator,
  Role,
  SubmissionEntry,
  WorkflowEvent,
} from '../../api/types'
import { ROLE_ORDER } from '../../lib/roles'

export type StageState =
  'pending' | 'active' | 'done' | 'stopped' | 'not-reached'

export type StageView = { stage: string; state: StageState }

function eventData(event: WorkflowEvent): Record<string, unknown> {
  return (event.data ?? {}) as Record<string, unknown>
}

/** The planned stages, from workflow.started or else the fallback list. */
export function plannedStages(
  events: readonly WorkflowEvent[],
  fallback: readonly string[] = [],
): string[] {
  const started = events.find((e) => e.type === 'workflow.started')
  const stages = started ? eventData(started).stages : null
  const list = Array.isArray(stages) ? stages.map(String) : [...fallback]
  return list.filter((s) => s !== 'pending' && s !== 'finished')
}

export function stageStates(
  events: readonly WorkflowEvent[],
  planned: readonly string[],
  terminal: boolean,
): StageView[] {
  const started = new Set<string>()
  const completed = new Set<string>()
  for (const event of events) {
    if (event.type === 'stage.started') started.add(event.stage)
    if (event.type === 'stage.completed') completed.add(event.stage)
  }
  return planned.map((stage) => {
    let state: StageState = 'pending'
    if (completed.has(stage)) state = 'done'
    else if (started.has(stage)) state = terminal ? 'stopped' : 'active'
    else if (terminal) state = 'not-reached'
    return { stage, state }
  })
}

export type AgentState =
  'idle' | 'running' | 'completed' | 'failed' | 'cancelled'

export type AgentView = {
  role: Role
  state: AgentState
  started: number
  completed: number
  failed: number
  cancelled: number
  submissions: number
  lastTask: string | null
  lastRound: number | null
  lastSequence: number | null
}

/** Per-role activity, keyed by execution ID so retries and rounds stay distinct. */
export function agentViews(
  events: readonly WorkflowEvent[],
): Record<Role, AgentView> {
  const views = Object.fromEntries(
    ROLE_ORDER.map((role) => [
      role,
      {
        role,
        state: 'idle',
        started: 0,
        completed: 0,
        failed: 0,
        cancelled: 0,
        submissions: 0,
        lastTask: null,
        lastRound: null,
        lastSequence: null,
      } satisfies AgentView,
    ]),
  ) as Record<Role, AgentView>
  const running = new Map<string, Role>()
  for (const event of events) {
    const role = event.role as Role | null | undefined
    if (!role || !(role in views)) continue
    const view = views[role]
    const key = event.record_ids?.[0] ?? `${role}:${event.sequence}`
    const data = eventData(event)
    if (event.type === 'agent.started') {
      view.started += 1
      running.set(key, role)
      view.lastTask = typeof data.task === 'string' ? data.task : view.lastTask
      view.lastRound = event.round ?? null
      view.lastSequence = event.sequence
    } else if (
      event.type === 'agent.completed' ||
      event.type === 'agent.failed'
    ) {
      running.delete(key)
      if (event.type === 'agent.completed') view.completed += 1
      else if (data.status === 'cancelled') view.cancelled += 1
      else view.failed += 1
      view.lastSequence = event.sequence
    } else if (event.type === 'submission.created') {
      view.submissions += 1
    }
  }
  for (const role of ROLE_ORDER) {
    const view = views[role]
    const active = [...running.values()].filter((r) => r === role).length
    if (active > 0) view.state = 'running'
    else if (view.started === 0) view.state = 'idle'
    else if (view.failed > 0 && view.completed === 0) view.state = 'failed'
    else if (view.cancelled > 0 && view.completed === 0)
      view.state = 'cancelled'
    else if (view.failed > 0) view.state = 'failed'
    else view.state = 'completed'
  }
  return views
}

export type LatestBudget = {
  agent_executions?: number
  tool_calls?: number
  estimated_input_tokens?: number
  reported_input_tokens?: number
  exhausted?: string[]
}

export function latestBudget(
  events: readonly WorkflowEvent[],
): LatestBudget | null {
  for (let i = events.length - 1; i >= 0; i -= 1) {
    if (events[i].type === 'budget.updated')
      return eventData(events[i]) as LatestBudget
  }
  return null
}

/** Unique authority locators across submissions, with who cited each. */
export type AuthorityUse = {
  locator: AuthorityLocator
  citedBy: {
    submissionId: string
    role: string
    kind: string
    claimIds: string[]
  }[]
}

export function authorityUses(
  submissions: readonly SubmissionEntry[],
): AuthorityUse[] {
  const map = new Map<string, AuthorityUse>()
  for (const entry of submissions) {
    const sub = entry.submission
    for (const locator of sub.authority_locators ?? []) {
      const existing = map.get(locator.id)
      const use = existing ?? { locator, citedBy: [] }
      // Prefer a locator that carries a resolved citation.
      if (!use.locator.citation && locator.citation) use.locator = locator
      const claimIds = (sub.legal_claims ?? [])
        .filter((claim) => claim.authority_ids.includes(locator.id))
        .map((claim) => claim.id)
      use.citedBy.push({
        submissionId: sub.submission_id,
        role: entry.role,
        kind: entry.kind,
        claimIds,
      })
      map.set(locator.id, use)
    }
  }
  return [...map.values()].sort((a, b) =>
    (a.locator.citation?.act_title ?? a.locator.provision_path).localeCompare(
      b.locator.citation?.act_title ?? b.locator.provision_path,
    ),
  )
}

export type ClaimDiff = { added: string[]; removed: string[]; kept: string[] }

/** Compare two submissions' claims by statement text (IDs are content-derived). */
export function diffClaims(
  before: SubmissionEntry | undefined,
  after: SubmissionEntry | undefined,
): ClaimDiff {
  const texts = (entry?: SubmissionEntry) =>
    new Set([
      ...(entry?.submission.facts ?? []).map((f) => f.statement),
      ...(entry?.submission.legal_claims ?? []).map((c) => c.statement),
    ])
  const a = texts(before)
  const b = texts(after)
  return {
    added: [...b].filter((t) => !a.has(t)),
    removed: [...a].filter((t) => !b.has(t)),
    kept: [...b].filter((t) => a.has(t)),
  }
}

/** Throttle-free summary for screen readers: the newest meaningful event. */
export function announceable(event: WorkflowEvent): boolean {
  return (
    event.type.startsWith('workflow.') ||
    event.type === 'stage.started' ||
    event.type === 'agent.failed' ||
    event.type === 'clarification.requested'
  )
}
