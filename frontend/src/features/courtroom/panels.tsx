import {
  CheckCircle2,
  Circle,
  CircleDashed,
  CircleSlash,
  Loader2,
  OctagonX,
} from 'lucide-react'
import type { Role, RunDetail } from '../../api/types'
import { RoleBadge } from '../../components/status'
import { cx, KeyValues } from '../../components/ui'
import {
  elapsedMs,
  formatCost,
  formatDuration,
  formatNumber,
} from '../../lib/format'
import { ROLES, taskLabel } from '../../lib/roles'
import { stageLabel } from '../../lib/workflow'
import type { AgentView, LatestBudget, StageView } from './derive'

const STAGE_ICON = {
  pending: Circle,
  active: Loader2,
  done: CheckCircle2,
  stopped: OctagonX,
  'not-reached': CircleSlash,
}

const STAGE_TEXT = {
  pending: 'Not started',
  active: 'In progress',
  done: 'Completed',
  stopped: 'Stopped before completion',
  'not-reached': 'Not reached',
}

/** Ordered stages with their recorded state. No percentage is implied. */
export function StageProgress({ stages }: { stages: StageView[] }) {
  if (stages.length === 0)
    return (
      <p className="text-sm text-muted">
        Stages appear when the worker starts the run.
      </p>
    )
  return (
    <ol className="flex flex-wrap gap-x-1 gap-y-2" aria-label="Workflow stages">
      {stages.map(({ stage, state }, index) => {
        const Icon = STAGE_ICON[state]
        return (
          <li key={stage} className="flex items-center gap-1">
            <span
              className={cx(
                'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium',
                state === 'done' && 'border-ok/30 bg-ok-soft text-ok',
                state === 'active' && 'border-info/40 bg-info-soft text-info',
                state === 'stopped' && 'border-warn/40 bg-warn-soft text-warn',
                (state === 'pending' || state === 'not-reached') &&
                  'border-rule bg-panel text-subtle',
              )}
              aria-current={state === 'active' ? 'step' : undefined}
            >
              <Icon
                aria-hidden
                className={cx('size-3.5', state === 'active' && 'animate-spin')}
              />
              {stageLabel(stage)}
              <span className="sr-only">: {STAGE_TEXT[state]}</span>
            </span>
            {index < stages.length - 1 && (
              <span aria-hidden className="text-rule-strong">
                ›
              </span>
            )}
          </li>
        )
      })}
    </ol>
  )
}

const STATE_LABEL: Record<AgentView['state'], string> = {
  idle: 'Not yet run',
  running: 'Running',
  completed: 'Completed',
  failed: 'Failed',
  cancelled: 'Cancelled',
}

function AgentCard({
  view,
  selected,
  onSelect,
  central,
}: {
  view: AgentView
  selected: boolean
  onSelect(role: Role): void
  central?: boolean
}) {
  const meta = ROLES[view.role]
  const Icon =
    view.state === 'running'
      ? Loader2
      : view.state === 'completed'
        ? CheckCircle2
        : view.state === 'failed'
          ? OctagonX
          : view.state === 'cancelled'
            ? CircleSlash
            : CircleDashed
  return (
    <button
      type="button"
      onClick={() => onSelect(view.role)}
      aria-pressed={selected}
      className={cx(
        'flex h-full w-full flex-col gap-1.5 rounded-lg border border-t-4 bg-panel p-3 text-left transition-colors',
        meta.border,
        selected ? 'ring-2 ring-focus/60' : 'hover:bg-sunken/60',
        central && 'lg:py-4',
      )}
    >
      <span className="flex items-center justify-between gap-2">
        <span className={cx('font-semibold', meta.text, central && 'text-lg')}>
          {meta.label}
        </span>
        <span
          className={cx(
            'inline-flex items-center gap-1 text-xs',
            view.state === 'failed' ? 'text-danger' : 'text-muted',
          )}
        >
          <Icon
            aria-hidden
            className={cx(
              'size-3.5',
              view.state === 'running' && 'animate-spin',
            )}
          />
          {STATE_LABEL[view.state]}
        </span>
      </span>
      <span className="text-xs text-muted">{meta.description}</span>
      <span className="mt-auto text-xs text-ink">
        {view.lastTask
          ? `Latest: ${taskLabel(view.lastTask)}${view.lastRound ? ` (round ${view.lastRound})` : ''}`
          : 'No executions yet'}
      </span>
      <span className="text-xs text-subtle">
        {view.completed} completed
        {view.failed ? ` · ${view.failed} failed` : ''}
        {view.cancelled ? ` · ${view.cancelled} cancelled` : ''} ·{' '}
        {view.submissions} submissions
      </span>
    </button>
  )
}

/**
 * The Judge sits centrally between Prosecution and Defence, which have equal
 * size and weight; supporting roles share the row below.
 */
export function AgentBoard({
  views,
  selected,
  onSelect,
}: {
  views: Record<Role, AgentView>
  selected: string
  onSelect(role: Role): void
}) {
  const card = (role: Role, central = false) => (
    <AgentCard
      view={views[role]}
      selected={selected === role}
      onSelect={onSelect}
      central={central}
    />
  )
  return (
    <div className="space-y-3" role="group" aria-label="Agents">
      <div className="grid gap-3 md:grid-cols-[1fr_1.15fr_1fr]">
        <div className="order-2 md:order-1">{card('prosecution')}</div>
        <div className="order-1 md:order-2">{card('judge', true)}</div>
        <div className="order-3">{card('defence')}</div>
      </div>
      <div className="grid gap-3 md:grid-cols-3">
        {card('evidence')}
        {card('legal-research')}
        {card('verification')}
      </div>
      <p className="text-xs text-muted">
        Select an agent to filter submissions. Colours identify roles only.
      </p>
    </div>
  )
}

export function RunMetrics({
  run,
  budget,
  now,
}: {
  run: RunDetail
  budget: LatestBudget | null
  now: number
}) {
  const max = run.config.budgets
  const executions = budget?.agent_executions ?? run.agent_executions
  const tools = budget?.tool_calls ?? run.tool_calls
  const reportedIn = run.input_tokens
  return (
    <KeyValues
      items={[
        [
          'Agent executions',
          `${formatNumber(executions)}${max?.max_agent_executions ? ` of at most ${formatNumber(max.max_agent_executions)}` : ''}`,
        ],
        [
          'Tool calls',
          `${formatNumber(tools)}${max?.max_tool_calls !== undefined ? ` of at most ${formatNumber(max.max_tool_calls)}` : ''}`,
        ],
        [
          'Input tokens',
          reportedIn !== null
            ? `${formatNumber(reportedIn)} reported`
            : `${formatNumber(budget?.estimated_input_tokens ?? run.estimated_input_tokens)} estimated (not reported by the provider)`,
        ],
        [
          'Output tokens',
          run.output_tokens !== null
            ? `${formatNumber(run.output_tokens)} reported`
            : `${formatNumber(run.estimated_output_tokens)} estimated`,
        ],
        [
          'Elapsed',
          formatDuration(elapsedMs(run.started_at, run.finished_at, now)),
        ],
        ['Cost', formatCost(run.estimated_cost_usd, run.cost_basis)],
        ...(budget?.exhausted?.length
          ? ([['Exhausted budgets', budget.exhausted.join(', ')]] as [
              string,
              string,
            ][])
          : []),
      ]}
    />
  )
}

export function RoleLegend() {
  return (
    <div className="flex flex-wrap gap-1.5">
      {(Object.keys(ROLES) as Role[]).map((role) => (
        <RoleBadge key={role} role={role} />
      ))}
    </div>
  )
}
