import type { RunStatus, WorkflowEvent } from '../api/types'
import { humanise } from './format'
import { roleLabel, taskLabel } from './roles'

export const STAGE_LABELS: Record<string, string> = {
  pending: 'Queued',
  case_preparation: 'Case preparation',
  independent_research: 'Independent research',
  party_submissions: 'Party submissions',
  preliminary_analysis: 'Preliminary analysis',
  clarification: 'Clarification',
  rebuttal: 'Rebuttal',
  verification: 'Verification',
  final_synthesis: 'Final synthesis',
  final_verification: 'Final verification',
  report: 'Report',
  finished: 'Finished',
}

export function stageLabel(stage: string | null | undefined): string {
  return (stage && STAGE_LABELS[stage]) || humanise(stage)
}

export type StatusTone = 'neutral' | 'info' | 'success' | 'warning' | 'danger'

export const RUN_STATUS: Record<
  RunStatus,
  { label: string; tone: StatusTone; description: string }
> = {
  queued: {
    label: 'Queued',
    tone: 'neutral',
    description: 'Waiting for the background worker.',
  },
  running: {
    label: 'Running',
    tone: 'info',
    description: 'Agents are executing.',
  },
  cancellation_requested: {
    label: 'Cancellation requested',
    tone: 'warning',
    description:
      'Cancellation was requested. The worker stops at its next checkpoint; the run is not yet cancelled.',
  },
  completed: {
    label: 'Completed',
    tone: 'success',
    description: 'All stages ran. Review is still required.',
  },
  completed_with_limitations: {
    label: 'Completed with limitations',
    tone: 'warning',
    description: 'All required stages ran, with recorded limitations.',
  },
  partial: {
    label: 'Partial',
    tone: 'warning',
    description: 'Some agents failed; available records are preserved.',
  },
  failed: {
    label: 'Failed',
    tone: 'danger',
    description: 'The run could not complete.',
  },
  cancelled: {
    label: 'Cancelled',
    tone: 'neutral',
    description: 'The run was cancelled; completed records are preserved.',
  },
  budget_exhausted: {
    label: 'Budget exhausted',
    tone: 'warning',
    description: 'A budget limit stopped the run.',
  },
  interrupted: {
    label: 'Interrupted',
    tone: 'danger',
    description: 'The worker stopped; the run was not resumed or repeated.',
  },
}

export const ACTIVE_STATUSES: RunStatus[] = [
  'queued',
  'running',
  'cancellation_requested',
]

export function isActive(status: string | null | undefined): boolean {
  return ACTIVE_STATUSES.includes(status as RunStatus)
}

export const PROFILE_LABELS: Record<string, string> = {
  'single-agent': 'Single agent',
  independent: 'Independent',
  'judge-centric': 'Judge-centric',
}

export type EventCategory =
  | 'lifecycle'
  | 'stage'
  | 'agent'
  | 'submission'
  | 'deliberation'
  | 'verification'
  | 'budget'
  | 'warning'

export function eventCategory(type: string): EventCategory {
  if (type.startsWith('workflow.warning')) return 'warning'
  if (type.startsWith('workflow.')) return 'lifecycle'
  if (type.startsWith('stage.')) return 'stage'
  if (type.startsWith('agent.')) return 'agent'
  if (type.startsWith('submission.')) return 'submission'
  if (type.startsWith('clarification.') || type.startsWith('rebuttal.'))
    return 'deliberation'
  if (type.startsWith('verification.')) return 'verification'
  if (type.startsWith('budget.')) return 'budget'
  return 'lifecycle'
}

function data(event: WorkflowEvent): Record<string, unknown> {
  return (event.data ?? {}) as Record<string, unknown>
}

function count(value: unknown): number | null {
  if (typeof value === 'number') return value
  if (Array.isArray(value)) return value.length
  return null
}

/**
 * A readable sentence for each observable event. The text is built only from
 * identifiers, counts and statuses the event carries: no reasoning is shown
 * or implied.
 */
export function describeEvent(event: WorkflowEvent): string {
  const d = data(event)
  const role = roleLabel(event.role)
  const round = event.round ? ` (round ${event.round})` : ''
  const stage = stageLabel(event.stage)
  switch (event.type) {
    case 'workflow.queued':
      return `Run queued for revision ${String(d.revision_number ?? '?')} with the ${String(d.profile ?? '')} profile${d.rerun_of ? ' (rerun)' : ''}.`
    case 'workflow.started':
      return `Workflow started (${humanise(String(d.mode ?? ''))} mode, ${String(d.provider ?? '')} provider).`
    case 'workflow.cancellation_requested':
      return 'Cancellation requested. Running agents stop at their next checkpoint.'
    case 'workflow.completed':
      return `Workflow finished: ${humanise(String(d.status ?? 'completed'))} (${humanise(String(d.termination ?? ''))}).`
    case 'workflow.cancelled':
      return 'Workflow cancelled. Completed records are preserved.'
    case 'workflow.failed':
      return `Workflow failed (${humanise(String(d.termination ?? d.error_code ?? 'error'))}).`
    case 'workflow.interrupted':
      return 'Workflow interrupted: the worker stopped. The run was not resumed or repeated.'
    case 'workflow.warning':
      return `Warning: ${humanise(String(d.code ?? d.message ?? 'see metadata'))}.`
    case 'stage.started':
      return `${stage} started.`
    case 'stage.completed':
      return `${stage} completed.`
    case 'stage.prepared':
      return `Case prepared: ${count(d.charges) ?? '?'} charge(s), ${count(d.evidence) ?? '?'} evidence item(s), ${count(d.disputes) ?? '?'} disputed claim(s).`
    case 'stage.independence':
      return 'Prosecution and Defence received the same shared inputs and neither saw the other.'
    case 'stage.deliberation':
      return `Deliberation ended: ${humanise(String(d.termination ?? ''))}.`
    case 'agent.started':
      return `${role} started: ${taskLabel(String(d.task ?? ''))}${round}.`
    case 'agent.completed':
      return `${role} completed: ${taskLabel(String(d.task ?? ''))}${round}.`
    case 'agent.failed':
      return `${role} ${d.status === 'cancelled' ? 'was cancelled' : 'failed'}: ${taskLabel(String(d.task ?? ''))}${round}${d.error_code ? ` (${humanise(String(d.error_code))})` : ''}.`
    case 'submission.created':
      return `${role} submission recorded: ${taskLabel(String(d.kind ?? ''))}, ${count(d.claim_ids) ?? 0} claim(s)${d.disposition === 'abstained' ? ', abstained' : ''}.`
    case 'clarification.requested':
      return `Judge asked ${role} for clarification${round}.`
    case 'clarification.rejected':
      return `Orchestrator rejected a clarification request${round}: ${(Array.isArray(d.reasons) ? d.reasons : []).map((r) => humanise(String(r))).join(', ') || 'see metadata'}.`
    case 'clarification.completed':
      return `${role} clarification ${humanise(String(d.status ?? ''))}; resolution: ${humanise(String(d.resolution ?? 'not recorded'))}.`
    case 'rebuttal.completed':
      return `${role} rebuttal ${humanise(String(d.status ?? ''))}: ${count(d.challenges) ?? 0} challenge(s), ${count(d.disagreements) ?? 0} disagreement(s).`
    case 'verification.completed':
      return `${stage}: ${verificationSummary(d)}`
    case 'budget.updated':
      return `Budget: ${String(d.agent_executions ?? '?')} execution(s), ${String(d.tool_calls ?? '?')} tool call(s)${Array.isArray(d.exhausted) && d.exhausted.length ? `; exhausted: ${d.exhausted.join(', ')}` : ''}.`
    default:
      return humanise(event.type)
  }
}

function verificationSummary(d: Record<string, unknown>): string {
  const severity = (d.by_severity ?? {}) as Record<string, number>
  const parts = Object.entries(severity).map(([k, v]) => `${v} ${k}`)
  const final = d.final_status ? `final status ${String(d.final_status)}` : ''
  return [parts.length ? `findings ${parts.join(', ')}` : 'no findings', final]
    .filter(Boolean)
    .join('; ')
    .concat('.')
}

export function isBudgetWarning(event: WorkflowEvent): boolean {
  const d = data(event)
  return (
    event.type === 'budget.updated' &&
    Array.isArray(d.exhausted) &&
    d.exhausted.length > 0
  )
}
