/**
 * Demo replay provenance as it reaches the interface. A replayed run carries
 * a ``demo_replay`` block in its manifest (run detail) or envelope (report).
 * The connected backend never produces one.
 */
export type ReplaySource = {
  fixture: string
  run_id: string
  case_id: string
  revision_id: string
  revision_number: number
  dossier_fingerprint: string
  report_sha256: string | null
  markdown_sha256: string | null
}

export type ReplayInfo = {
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
  }
  source: ReplaySource
  dossier_matches_source: boolean
  config_matches_source: boolean
  differences: string[]
}

function isReplay(value: unknown): value is ReplayInfo {
  if (!value || typeof value !== 'object') return false
  const v = value as Record<string, unknown>
  return (
    v.kind === 'demo-replay' &&
    typeof v.source === 'object' &&
    v.source !== null &&
    typeof v.requested === 'object' &&
    v.requested !== null
  )
}

/** The replay provenance of a run detail, or null for a recorded or real run. */
export function replayOfRun(run: {
  manifest?: Record<string, unknown> | null
}): ReplayInfo | null {
  const value = run.manifest?.demo_replay
  return isReplay(value) ? value : null
}

/** The replay provenance of a report envelope, or null. */
export function replayOfEnvelope(envelope: object): ReplayInfo | null {
  const value = (envelope as Record<string, unknown>).demo_replay
  return isReplay(value) ? value : null
}

/**
 * Where cited evidence for a run must be resolved: the recorded source
 * revision for a replay, otherwise the run's own revision.
 */
export function evidenceRevisionOf(run: {
  case_id: string
  revision_id: string
  manifest?: Record<string, unknown> | null
}): { caseId: string; revisionId: string } {
  const replay = replayOfRun(run)
  return replay
    ? { caseId: replay.source.case_id, revisionId: replay.source.revision_id }
    : { caseId: run.case_id, revisionId: run.revision_id }
}
