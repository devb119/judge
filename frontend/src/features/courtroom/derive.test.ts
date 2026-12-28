import { describe, expect, it } from 'vitest'
import type { SubmissionEntry, WorkflowEvent } from '../../api/types'
import { capturedRuns } from '../../mocks/fixtures'
import {
  agentViews,
  authorityUses,
  diffClaims,
  latestBudget,
  plannedStages,
  stageStates,
} from './derive'

let seq = 0
function ev(partial: Partial<WorkflowEvent> & { type: string }): WorkflowEvent {
  seq += 1
  return {
    event_id: `e${seq}`,
    run_id: 'r',
    sequence: seq,
    timestamp: '2026-01-01T00:00:00Z',
    stage: 'pending',
    role: null,
    round: null,
    record_ids: [],
    data: {},
    ...partial,
  }
}

describe('stages', () => {
  const events = [
    ev({
      type: 'workflow.started',
      data: {
        stages: ['pending', 'case_preparation', 'party_submissions', 'report'],
      },
    }),
    ev({ type: 'stage.started', stage: 'case_preparation' }),
    ev({ type: 'stage.completed', stage: 'case_preparation' }),
    ev({ type: 'stage.started', stage: 'party_submissions' }),
  ]

  it('uses the recorded plan and reports each stage without a percentage', () => {
    const planned = plannedStages(events)
    expect(planned).toEqual(['case_preparation', 'party_submissions', 'report'])
    expect(stageStates(events, planned, false)).toEqual([
      { stage: 'case_preparation', state: 'done' },
      { stage: 'party_submissions', state: 'active' },
      { stage: 'report', state: 'pending' },
    ])
  })

  it('marks interrupted and unreached stages once the run is terminal', () => {
    expect(
      stageStates(events, plannedStages(events), true).map((s) => s.state),
    ).toEqual(['done', 'stopped', 'not-reached'])
  })
})

describe('agentViews', () => {
  it('tracks running, completed, failed and cancelled executions per role', () => {
    const events = [
      ev({
        type: 'agent.started',
        role: 'prosecution',
        record_ids: ['x1'],
        data: { task: 'initial' },
      }),
      ev({
        type: 'agent.started',
        role: 'defence',
        record_ids: ['x2'],
        data: { task: 'initial' },
      }),
      ev({ type: 'agent.completed', role: 'prosecution', record_ids: ['x1'] }),
      ev({
        type: 'submission.created',
        role: 'prosecution',
        record_ids: ['s1'],
      }),
      ev({
        type: 'agent.started',
        role: 'judge',
        record_ids: ['x3'],
        data: { task: 'preliminary' },
      }),
      ev({
        type: 'agent.failed',
        role: 'judge',
        record_ids: ['x3'],
        data: { status: 'cancelled' },
      }),
    ]
    const views = agentViews(events)
    expect(views.prosecution).toMatchObject({
      state: 'completed',
      completed: 1,
      submissions: 1,
    })
    expect(views.defence.state).toBe('running')
    expect(views.judge).toMatchObject({
      state: 'cancelled',
      cancelled: 1,
      lastTask: 'preliminary',
    })
    expect(views.verification.state).toBe('idle')
  })

  it('derives a consistent view from a recorded run', () => {
    const run = capturedRuns.find(
      (r) => r.detail.status === 'completed_with_limitations',
    )!
    const views = agentViews(run.events)
    const completed = Object.values(views).reduce((n, v) => n + v.completed, 0)
    expect(completed).toBe(
      run.agents.filter((a) => a.status === 'completed').length,
    )
    expect(Object.values(views).every((v) => v.state !== 'running')).toBe(true)
    expect(latestBudget(run.events)?.agent_executions).toBe(
      run.detail.agent_executions,
    )
  })
})

describe('claims and authorities', () => {
  const run = capturedRuns.find((r) =>
    r.submissions.some((s) => s.submission.authority_locators.length),
  )!

  it('collects each cited authority once with the submissions that cite it', () => {
    const uses = authorityUses(run.submissions)
    const ids = uses.map((u) => u.locator.id)
    expect(new Set(ids).size).toBe(ids.length)
    expect(uses.every((u) => u.citedBy.length > 0)).toBe(true)
  })

  it('compares two submissions by statement text', () => {
    const make = (statements: string[]) =>
      ({
        submission: {
          facts: statements.map((statement, i) => ({
            statement,
            id: `K-${i}`,
          })),
          legal_claims: [],
        },
      }) as unknown as SubmissionEntry
    expect(diffClaims(make(['a', 'b']), make(['b', 'c']))).toEqual({
      added: ['c'],
      removed: ['a'],
      kept: ['b'],
    })
  })
})
