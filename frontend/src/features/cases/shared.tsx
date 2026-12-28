import { Badge } from '../../components/ui'
import { humanise } from '../../lib/format'

export function ClassificationBadge({ value }: { value: string }) {
  const tone =
    value === 'real' ? 'warning' : value === 'fictional' ? 'info' : 'neutral'
  return <Badge tone={tone}>{humanise(value)}</Badge>
}

export function CaseStatusBadge({ status }: { status: string }) {
  return status === 'archived' ? (
    <Badge>Archived</Badge>
  ) : (
    <Badge tone="success">Active</Badge>
  )
}
