import { describe, expect, it } from 'vitest'
import samplesRaw from '../../mocks/fixtures/samples.json?raw'
import {
  dossierFormSchema,
  dossierToForm,
  emptyDossier,
  emptyEvidence,
  formToRevision,
  parseImportedDossier,
} from './dossierForm'

const samples = JSON.parse(samplesRaw) as Record<
  string,
  Parameters<typeof dossierToForm>[0]
>

describe('dossier form', () => {
  it('round-trips every fictional sample without changing the dossier', () => {
    for (const [name, sample] of Object.entries(samples)) {
      const form = dossierToForm(sample)
      expect(dossierFormSchema.safeParse(form).success, name).toBe(true)
      const { dossier } = formToRevision(form, sample.kind ?? 'fictional')
      expect(dossier.evidence).toEqual(sample.evidence)
      expect(dossier.charges?.map((c) => c.id)).toEqual(
        sample.charges?.map((c) => c.id),
      )
      expect(dossier.legal_questions).toEqual(sample.legal_questions ?? [])
    }
  })

  it('rejects duplicate IDs, bad patterns and disputes citing missing evidence', () => {
    const form = emptyDossier('ref')
    form.evidence = [
      { ...emptyEvidence([]), label: 'L', source: 'S', excerpt: 'X' },
      { ...emptyEvidence([]), label: 'L', source: 'S', excerpt: 'X' },
      {
        ...emptyEvidence([]),
        id: 'bad id',
        label: 'L',
        source: 'S',
        excerpt: 'X',
      },
    ]
    form.disputed_claims = [
      { issue: 'Issue', supporting: 'E-001, E-999', contradicting: '' },
    ]
    form.charges = [
      { id: 'C-1', allegation: 'A', act: '', section: '391', schedule: '' },
    ]
    const result = dossierFormSchema.safeParse(form)
    expect(result.success).toBe(false)
    const messages = result.error!.issues.map(
      (i) => `${i.path.join('.')}: ${i.message}`,
    )
    expect(messages).toContain('evidence.1.id: Duplicate of evidence item 1.')
    expect(messages.some((m) => m.startsWith('evidence.2.id'))).toBe(true)
    expect(messages).toContain(
      'disputed_claims.0.supporting: Not in this dossier: E-999.',
    )
    expect(messages).toContain('charges.0.act: A section needs an Act.')
  })

  it('stores source dates as evidence metadata and keeps provenance', () => {
    const form = emptyDossier('ref')
    form.evidence = [
      {
        id: 'E-1',
        kind: 'document',
        label: 'L',
        source: 'S',
        excerpt: 'X',
        source_date: '2026-01-02',
      },
    ]
    const { evidence_metadata } = formToRevision(form, 'fictional', {
      'E-1': { provenance: { collected_by: 'clerk' } },
    })
    expect(evidence_metadata).toEqual({
      'E-1': {
        source_date: '2026-01-02',
        provenance: { collected_by: 'clerk' },
      },
    })
  })

  it('imports a bare dossier or a revision wrapper and rejects other JSON', () => {
    const sample = Object.values(samples)[0]
    expect(parseImportedDossier(JSON.stringify(sample)).dossier.case_id).toBe(
      sample.case_id,
    )
    const wrapped = parseImportedDossier(
      JSON.stringify({
        dossier: sample,
        evidence_metadata: { 'E-001': { source_date: null } },
      }),
    )
    expect(wrapped.metadata).toHaveProperty('E-001')
    expect(() => parseImportedDossier('{nope')).toThrow('not valid JSON')
    expect(() => parseImportedDossier('[1,2]')).toThrow('JSON object')
    expect(() => parseImportedDossier('{"title":"x"}')).toThrow(
      'No dossier found',
    )
  })
})
