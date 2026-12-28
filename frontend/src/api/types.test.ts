import { describe, expect, it } from 'vitest'
import { splitEvidenceSummary } from './types'

describe('splitEvidenceSummary', () => {
  it('separates the Evidence agent row from dossier evidence', () => {
    const { evidence, inconsistencies } = splitEvidenceSummary([
      {
        evidence_id: 'E-001',
        kind: 'document',
        label: 'Register',
        cited_by: [],
      },
      {
        evidence_agent_inconsistencies: [
          { topic: 'Permission', question_for_review: 'What resolves it?' },
        ],
      },
      null,
      { unexpected: true },
    ])
    expect(evidence.map((e) => e.evidence_id)).toEqual(['E-001'])
    expect(inconsistencies).toEqual([
      { topic: 'Permission', question_for_review: 'What resolves it?' },
    ])
  })
})
