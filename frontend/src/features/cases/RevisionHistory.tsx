import { Link } from 'react-router'
import type { RevisionChanges, RevisionSummary } from '../../api/types'
import { Badge, Table, td, th } from '../../components/ui'
import {
  formatDate,
  formatDateTime,
  humanise,
  shortHash,
} from '../../lib/format'

export function ChangeSummary({ changes }: { changes: RevisionChanges }) {
  const parts: string[] = []
  if (changes.evidence_added?.length)
    parts.push(`added ${changes.evidence_added.join(', ')}`)
  if (changes.evidence_modified?.length)
    parts.push(`modified ${changes.evidence_modified.join(', ')}`)
  if (changes.evidence_removed?.length)
    parts.push(`removed ${changes.evidence_removed.join(', ')}`)
  if (changes.fields_changed?.length)
    parts.push(
      `changed ${changes.fields_changed.map(humanise).join(', ').toLowerCase()}`,
    )
  if (!parts.length)
    return (
      <span className="text-muted">
        {changes.parent_revision_number
          ? 'No content changes recorded'
          : 'Initial revision'}
      </span>
    )
  return <span>Evidence and fields: {parts.join('; ')}</span>
}

export function RevisionHistory({
  caseId,
  revisions,
  currentId,
}: {
  caseId: string
  revisions: RevisionSummary[]
  currentId: string | null
}) {
  const ordered = [...revisions].sort((a, b) => b.number - a.number)
  return (
    <Table caption="Revision history, newest first">
      <thead>
        <tr>
          <th className={th}>Revision</th>
          <th className={th}>Created</th>
          <th className={th}>Source</th>
          <th className={th}>Note</th>
          <th className={th}>Changes</th>
          <th className={th}>As-of date</th>
          <th className={th}>Fingerprint</th>
        </tr>
      </thead>
      <tbody>
        {ordered.map((revision) => (
          <tr key={revision.id}>
            <td className={td}>
              <Link
                to={`/cases/${caseId}/revisions/${revision.id}`}
                className="font-medium text-accent hover:underline"
              >
                Revision {revision.number}
              </Link>
              {revision.id === currentId && (
                <Badge tone="success" className="ml-2">
                  Current
                </Badge>
              )}
            </td>
            <td className={`${td} whitespace-nowrap text-muted`}>
              {formatDateTime(revision.created_at)}
            </td>
            <td className={td}>{humanise(revision.source)}</td>
            <td className={td}>{revision.summary || '—'}</td>
            <td className={`${td} max-w-sm`}>
              <ChangeSummary changes={revision.changes} />
            </td>
            <td className={td}>{formatDate(revision.as_of_date)}</td>
            <td className={`${td} mono`} title={revision.dossier_fingerprint}>
              {shortHash(revision.dossier_fingerprint)}
            </td>
          </tr>
        ))}
      </tbody>
    </Table>
  )
}
