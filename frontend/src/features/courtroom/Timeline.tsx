import { useMemo, useState } from 'react'
import type { WorkflowEvent } from '../../api/types'
import { RoleBadge } from '../../components/status'
import { Badge, Button, cx, type Tone } from '../../components/ui'
import { formatTime, humanise } from '../../lib/format'
import { ROLE_ORDER } from '../../lib/roles'
import {
  describeEvent,
  eventCategory,
  isBudgetWarning,
  stageLabel,
  type EventCategory,
} from '../../lib/workflow'

const CATEGORY_TONE: Record<EventCategory, Tone> = {
  lifecycle: 'info',
  stage: 'neutral',
  agent: 'neutral',
  submission: 'neutral',
  deliberation: 'neutral',
  verification: 'neutral',
  budget: 'neutral',
  warning: 'warning',
}

const CATEGORIES: EventCategory[] = [
  'lifecycle',
  'stage',
  'agent',
  'submission',
  'deliberation',
  'verification',
  'budget',
  'warning',
]

const DEFAULT_LIMIT = 150

function toneFor(event: WorkflowEvent): Tone {
  if (event.type === 'agent.failed' || event.type === 'workflow.failed')
    return 'danger'
  if (event.type === 'workflow.interrupted' || isBudgetWarning(event))
    return 'warning'
  if (event.type === 'workflow.cancellation_requested') return 'warning'
  return CATEGORY_TONE[eventCategory(event.type)]
}

/**
 * Ordered event history. Only the newest events render by default so long
 * runs stay responsive; filters apply to the full history.
 */
export function Timeline({
  events,
  compact,
}: {
  events: readonly WorkflowEvent[]
  compact?: boolean
}) {
  const [category, setCategory] = useState<EventCategory | ''>('')
  const [role, setRole] = useState('')
  const [limit, setLimit] = useState(compact ? 12 : DEFAULT_LIMIT)

  const filtered = useMemo(
    () =>
      events.filter(
        (e) =>
          (!category || eventCategory(e.type) === category) &&
          (!role || e.role === role),
      ),
    [events, category, role],
  )
  const shown = filtered.slice(Math.max(0, filtered.length - limit)).reverse()

  return (
    <div className="space-y-3">
      {!compact && (
        <div className="flex flex-wrap items-end gap-3">
          <div className="flex flex-col gap-1">
            <label htmlFor="event-category" className="text-sm font-medium">
              Event type
            </label>
            <select
              id="event-category"
              className="field-input"
              value={category}
              onChange={(event) =>
                setCategory(event.target.value as EventCategory | '')
              }
            >
              <option value="">All</option>
              {CATEGORIES.map((c) => (
                <option key={c} value={c}>
                  {humanise(c)}
                </option>
              ))}
            </select>
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor="event-role" className="text-sm font-medium">
              Role
            </label>
            <select
              id="event-role"
              className="field-input"
              value={role}
              onChange={(event) => setRole(event.target.value)}
            >
              <option value="">All</option>
              {ROLE_ORDER.map((r) => (
                <option key={r} value={r}>
                  {humanise(r)}
                </option>
              ))}
            </select>
          </div>
          <p className="pb-1.5 text-sm text-muted">
            {filtered.length} of {events.length} events
          </p>
        </div>
      )}
      {shown.length === 0 ? (
        <p className="text-sm text-muted">
          No events{category || role ? ' match these filters' : ' yet'}.
        </p>
      ) : (
        <ol className="space-y-1.5" aria-label="Workflow events, newest first">
          {shown.map((event) => {
            const tone = toneFor(event)
            return (
              <li
                key={event.event_id}
                className={cx(
                  'grid grid-cols-[3.5rem_1fr] gap-2 rounded-md border px-2.5 py-1.5 text-sm sm:grid-cols-[3.5rem_5.5rem_1fr]',
                  tone === 'danger'
                    ? 'border-danger/30 bg-danger-soft/50'
                    : tone === 'warning'
                      ? 'border-warn/30 bg-warn-soft/50'
                      : 'border-rule bg-panel',
                )}
              >
                <span
                  className="mono text-xs text-subtle"
                  title={`Sequence ${event.sequence}`}
                >
                  #{event.sequence}
                </span>
                <span className="hidden text-xs text-muted sm:block">
                  {formatTime(event.timestamp)}
                </span>
                <span className="col-span-2 min-w-0 sm:col-span-1">
                  <span className="flex flex-wrap items-center gap-1.5">
                    {event.role && <RoleBadge role={event.role} />}
                    {!compact && (
                      <Badge tone={tone === 'info' ? 'info' : 'neutral'}>
                        {stageLabel(event.stage)}
                      </Badge>
                    )}
                    <span className="text-ink">{describeEvent(event)}</span>
                  </span>
                </span>
              </li>
            )
          })}
        </ol>
      )}
      {filtered.length > limit && (
        <Button size="sm" onClick={() => setLimit((l) => l + DEFAULT_LIMIT)}>
          Show {Math.min(DEFAULT_LIMIT, filtered.length - limit)} earlier events
        </Button>
      )}
    </div>
  )
}
