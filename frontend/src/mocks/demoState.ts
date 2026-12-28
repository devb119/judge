/**
 * Demo Mode state: recorded fixtures plus the changes made in this browser
 * tab. Changes are kept in sessionStorage (never sent anywhere) so a refresh
 * keeps demo records; closing the tab discards them. Connected Mode never
 * reads this state.
 */
import type {
  CaseDetail,
  EvidenceRecord,
  RevisionDetail,
  RunDetail,
} from '../api/types'
import {
  capturedCases,
  capturedRuns,
  type CapturedCase,
  type CapturedRun,
} from './fixtures'
import type { ReplayRun } from './replay'

export type CaseState = {
  detail: CaseDetail
  revisions: RevisionDetail[]
  evidence: Record<string, EvidenceRecord[]>
}

type Persisted = {
  version: 2
  cases: Record<string, CaseState>
  deleted: string[]
  replays: ReplayRun[]
}

// Version 2 separates replay requests from recorded execution provenance.
const KEY = 'judge.demo.v2'

function fromCapture(capture: CapturedCase): CaseState {
  return {
    detail: capture.case,
    // Fixtures list revisions newest first; the adapter keeps them oldest first.
    revisions: [...capture.revisions].sort((a, b) => a.number - b.number),
    evidence: capture.evidence,
  }
}

export class DemoState {
  cases = new Map<string, CaseState>()
  captured = new Map<string, CapturedRun>()
  /**
   * Immutable recorded runs and source revisions. Replays and source
   * inspection resolve against these even after a demo case is edited or
   * deleted, because recorded outputs belong to the recorded snapshot.
   */
  readonly sources = new Map<string, CapturedRun>()
  readonly sourceRevisions = new Map<
    string,
    { caseId: string; revision: RevisionDetail; evidence: EvidenceRecord[] }
  >()
  replays = new Map<string, ReplayRun>()
  idempotency = new Map<string, string>()
  nextTemplate: string | null = null
  private changed = new Set<string>()
  private deleted = new Set<string>()
  private storage: Storage | null

  constructor(storage: Storage | null = safeSession()) {
    this.storage = storage
    for (const capture of capturedCases) {
      this.cases.set(capture.case.id, fromCapture(capture))
    }
    for (const run of capturedRuns) {
      this.captured.set(run.detail.id, run)
      this.sources.set(run.detail.id, run)
    }
    for (const capture of capturedCases) {
      for (const revision of capture.revisions) {
        this.sourceRevisions.set(revision.id, {
          caseId: capture.case.id,
          revision,
          evidence: capture.evidence[revision.id] ?? [],
        })
      }
    }
    this.load()
  }

  private load() {
    if (!this.storage) return
    try {
      const raw = this.storage.getItem(KEY)
      if (!raw) return
      const data = JSON.parse(raw) as Persisted
      if (data.version !== 2) return
      for (const id of data.deleted) {
        this.cases.delete(id)
        this.deleted.add(id)
      }
      for (const [id, state] of Object.entries(data.cases)) {
        this.cases.set(id, state)
        this.changed.add(id)
      }
      for (const replay of data.replays) {
        this.replays.set(replay.id, replay)
        if (replay.idempotencyKey) {
          this.idempotency.set(
            `${replay.caseId}:${replay.idempotencyKey}`,
            replay.id,
          )
        }
      }
    } catch {
      // Corrupt demo state is discarded rather than trusted.
      this.storage.removeItem(KEY)
    }
  }

  save() {
    if (!this.storage) return
    const data: Persisted = {
      version: 2,
      cases: Object.fromEntries(
        [...this.changed]
          .filter((id) => this.cases.has(id))
          .map((id) => [id, this.cases.get(id)!]),
      ),
      deleted: [...this.deleted],
      replays: [...this.replays.values()],
    }
    try {
      this.storage.setItem(KEY, JSON.stringify(data))
    } catch {
      // Storage quota: keep the in-memory state for this session.
    }
  }

  touch(caseId: string) {
    this.changed.add(caseId)
  }

  remove(caseId: string) {
    this.cases.delete(caseId)
    this.changed.delete(caseId)
    this.deleted.add(caseId)
    for (const [id, replay] of this.replays) {
      if (replay.caseId === caseId) this.replays.delete(id)
    }
    for (const [id, run] of this.captured) {
      if (run.detail.case_id === caseId) this.captured.delete(id)
    }
  }

  capturedFor(caseId: string): RunDetail[] {
    return [...this.captured.values()]
      .filter((run) => run.detail.case_id === caseId)
      .map((run) => run.detail)
  }

  reset() {
    this.storage?.removeItem(KEY)
  }
}

function safeSession(): Storage | null {
  try {
    return typeof window !== 'undefined' ? window.sessionStorage : null
  } catch {
    return null
  }
}
