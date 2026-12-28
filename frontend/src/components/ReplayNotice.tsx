import { Link } from 'react-router'
import { shortId } from '../lib/format'
import type { ReplayInfo } from '../lib/replay'
import { Notice } from './ui'

/** Explains exactly what a demo replay is and how it differs from the request. */
export function ReplayNotice({ replay }: { replay: ReplayInfo }) {
  const { source, requested } = replay
  return (
    <Notice tone="warning" title="Demo replay: recorded outputs">
      <p>
        These are the unchanged outputs of recorded run{' '}
        <span className="mono">{shortId(source.run_id)}</span>, produced by the
        offline mock provider from{' '}
        <Link
          to={`/cases/${source.case_id}/revisions/${source.revision_id}`}
          className="underline"
        >
          recorded revision {source.revision_number}
        </Link>{' '}
        (fingerprint{' '}
        <span className="mono">{source.dossier_fingerprint.slice(0, 12)}</span>
        ). Cited evidence opens from that recorded revision.
      </p>
      {replay.dossier_matches_source ? (
        <p className="mt-1">
          The requested revision {requested.revision_number} has the same
          dossier fingerprint as the recording.
        </p>
      ) : (
        <p className="mt-1 font-medium">
          The requested revision {requested.revision_number} (fingerprint{' '}
          <span className="mono">
            {requested.dossier_fingerprint.slice(0, 12)}
          </span>
          ) differs from the recorded dossier. These outputs were not produced
          from it.
        </p>
      )}
      {replay.differences.length > 0 && (
        <ul className="mt-1 list-disc pl-5">
          {replay.differences.map((d) => (
            <li key={d}>{d}</li>
          ))}
        </ul>
      )}
      <p className="mt-1 text-xs">
        Replays are not independent observations and are excluded from
        scientific evaluation.
      </p>
    </Notice>
  )
}
