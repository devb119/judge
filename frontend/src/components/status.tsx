import {
  CircleCheck,
  CircleDashed,
  CircleOff,
  CircleX,
  Radio,
  RefreshCw,
  TriangleAlert,
} from 'lucide-react'
import type { ComponentStatus, RunStatus } from '../api/types'
import type { ConnectionStatus } from '../features/courtroom/runEvents'
import { roleMeta } from '../lib/roles'
import { RUN_STATUS } from '../lib/workflow'
import { Badge, cx, type Tone } from './ui'

export function RunStatusBadge({ status }: { status: RunStatus | string }) {
  const meta = RUN_STATUS[status as RunStatus]
  if (!meta) return <Badge>{status}</Badge>
  return (
    <Badge tone={meta.tone} title={meta.description}>
      {meta.label}
    </Badge>
  )
}

const COMPONENT_TONE: Record<ComponentStatus['status'], Tone> = {
  ok: 'success',
  degraded: 'warning',
  unavailable: 'danger',
  disabled: 'neutral',
  unknown: 'neutral',
}

const COMPONENT_LABEL: Record<ComponentStatus['status'], string> = {
  ok: 'OK',
  degraded: 'Degraded',
  unavailable: 'Unavailable',
  disabled: 'Disabled',
  unknown: 'Unknown',
}

export function ComponentBadge({
  status,
}: {
  status: ComponentStatus['status']
}) {
  const Icon =
    status === 'ok'
      ? CircleCheck
      : status === 'unavailable'
        ? CircleX
        : status === 'degraded'
          ? TriangleAlert
          : status === 'disabled'
            ? CircleOff
            : CircleDashed
  return (
    <Badge tone={COMPONENT_TONE[status]}>
      <Icon aria-hidden className="size-3" />
      {COMPONENT_LABEL[status]}
    </Badge>
  )
}

const CONNECTION: Record<
  ConnectionStatus,
  { label: string; tone: Tone; description: string }
> = {
  connecting: {
    label: 'Connecting',
    tone: 'neutral',
    description: 'Loading persisted events and opening the live stream.',
  },
  live: {
    label: 'Live',
    tone: 'success',
    description: 'Receiving events from the server stream.',
  },
  reconnecting: {
    label: 'Reconnecting',
    tone: 'warning',
    description: 'The stream dropped; resuming from the last received event.',
  },
  polling: {
    label: 'Polling',
    tone: 'warning',
    description: 'The stream is unavailable; refreshing persisted events.',
  },
  disconnected: {
    label: 'Disconnected',
    tone: 'danger',
    description: 'Live updates stopped. Persisted records may be out of date.',
  },
  finished: {
    label: 'Complete history',
    tone: 'neutral',
    description: 'The run has finished and every persisted event is loaded.',
  },
}

export function ConnectionIndicator({
  status,
  attempt,
}: {
  status: ConnectionStatus
  attempt?: number
}) {
  const meta = CONNECTION[status]
  const Icon =
    status === 'live'
      ? Radio
      : status === 'reconnecting' || status === 'polling'
        ? RefreshCw
        : status === 'disconnected'
          ? CircleX
          : CircleDashed
  return (
    <span role="status" aria-live="polite" title={meta.description}>
      <Badge tone={meta.tone}>
        <Icon aria-hidden className="size-3" />
        {meta.label}
        {status === 'reconnecting' && attempt ? ` (attempt ${attempt})` : ''}
      </Badge>
      <span className="sr-only">. {meta.description}</span>
    </span>
  )
}

export function RoleBadge({
  role,
  className,
}: {
  role: string | null | undefined
  className?: string
}) {
  const meta = roleMeta(role)
  if (!meta)
    return <Badge className={className}>{role ?? 'Orchestrator'}</Badge>
  return (
    <span
      className={cx(
        'inline-flex items-center gap-1 rounded border-l-[3px] bg-sunken px-1.5 py-0.5 text-xs font-medium whitespace-nowrap',
        meta.border,
        meta.text,
        className,
      )}
    >
      {meta.label}
    </span>
  )
}
