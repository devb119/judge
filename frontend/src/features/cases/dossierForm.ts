/**
 * Form model for dossiers, mirroring backend/judge_api/agents/schemas.py.
 * The server re-validates everything; these rules only catch mistakes early.
 */
import { z } from 'zod'
import type {
  CaseClassification,
  Dossier,
  EvidenceMetadata,
  RevisionCreate,
} from '../../api/types'

export const LIMITS = {
  text: 1600,
  evidence: 18,
  charges: 6,
  disputes: 12,
  questions: 6,
  disputeRefs: 10,
  title: 200,
  description: 4000,
}

export const EVIDENCE_ID = /^E-[A-Za-z0-9_-]{1,40}$/
const SECTION = /^[0-9]+[A-Za-z]*$/
const DATE = /^\d{4}-\d{2}-\d{2}$/

const text = (label: string) =>
  z
    .string()
    .trim()
    .min(1, `${label} is required.`)
    .max(LIMITS.text, `${label} must be at most ${LIMITS.text} characters.`)

const optionalText = z
  .string()
  .trim()
  .max(LIMITS.text, `At most ${LIMITS.text} characters.`)

const optionalDate = z
  .string()
  .trim()
  .refine((v) => v === '' || DATE.test(v), 'Use the format YYYY-MM-DD.')

const idList = z
  .string()
  .trim()
  .refine(
    (v) => splitIds(v).every((id) => EVIDENCE_ID.test(id)),
    'Use evidence IDs such as E-001, separated by commas.',
  )
  .refine(
    (v) => splitIds(v).length <= LIMITS.disputeRefs,
    `At most ${LIMITS.disputeRefs} references.`,
  )

export const EVIDENCE_KINDS = [
  'document',
  'testimony',
  'allegation',
  'physical_record',
] as const

export const evidenceSchema = z.object({
  id: z
    .string()
    .trim()
    .regex(EVIDENCE_ID, 'Use an ID such as E-001 (letters, digits, - or _).'),
  kind: z.enum(EVIDENCE_KINDS),
  label: text('Label'),
  source: text('Source'),
  excerpt: text('Excerpt'),
  source_date: optionalDate,
})

export const chargeSchema = z
  .object({
    id: text('Charge ID'),
    allegation: text('Allegation'),
    act: optionalText,
    section: z
      .string()
      .trim()
      .refine((v) => v === '' || (SECTION.test(v) && v.length <= 24), {
        message: 'Use a section number such as 391 or 408C.',
      }),
    schedule: optionalText,
  })
  .superRefine((charge, ctx) => {
    if (charge.section && !charge.act)
      ctx.addIssue({
        code: 'custom',
        path: ['act'],
        message: 'A section needs an Act.',
      })
    if (charge.schedule && !charge.section)
      ctx.addIssue({
        code: 'custom',
        path: ['section'],
        message: 'A schedule needs a section.',
      })
  })

export const disputeSchema = z.object({
  issue: text('Issue'),
  supporting: idList,
  contradicting: idList,
})

export const dossierFormSchema = z
  .object({
    case_id: text('Dossier reference'),
    as_of_date: optionalDate,
    public_research: z.boolean(),
    benchmark_authorised: z.boolean(),
    charges: z.array(chargeSchema).max(LIMITS.charges),
    evidence: z.array(evidenceSchema).max(LIMITS.evidence),
    disputed_claims: z.array(disputeSchema).max(LIMITS.disputes),
    legal_questions: z
      .array(z.object({ text: text('Question') }))
      .max(LIMITS.questions),
  })
  .superRefine((form, ctx) => {
    const seen = new Map<string, number>()
    form.evidence.forEach((item, index) => {
      const previous = seen.get(item.id)
      if (previous !== undefined)
        ctx.addIssue({
          code: 'custom',
          path: ['evidence', index, 'id'],
          message: `Duplicate of evidence item ${previous + 1}.`,
        })
      else seen.set(item.id, index)
    })
    const charges = new Set<string>()
    form.charges.forEach((charge, index) => {
      if (charges.has(charge.id))
        ctx.addIssue({
          code: 'custom',
          path: ['charges', index, 'id'],
          message: 'Charge IDs must be unique.',
        })
      charges.add(charge.id)
    })
    form.disputed_claims.forEach((dispute, index) => {
      for (const field of ['supporting', 'contradicting'] as const) {
        const missing = splitIds(dispute[field]).filter((id) => !seen.has(id))
        if (missing.length)
          ctx.addIssue({
            code: 'custom',
            path: ['disputed_claims', index, field],
            message: `Not in this dossier: ${missing.join(', ')}.`,
          })
      }
    })
  })

export type DossierForm = z.input<typeof dossierFormSchema>
export type EvidenceForm = z.input<typeof evidenceSchema>

export function splitIds(value: string): string[] {
  return value
    .split(/[\s,]+/)
    .map((v) => v.trim())
    .filter(Boolean)
}

export function emptyEvidence(existing: { id: string }[]): EvidenceForm {
  let n = existing.length + 1
  const ids = new Set(existing.map((e) => e.id))
  while (ids.has(`E-${String(n).padStart(3, '0')}`)) n += 1
  return {
    id: `E-${String(n).padStart(3, '0')}`,
    kind: 'document',
    label: '',
    source: '',
    excerpt: '',
    source_date: '',
  }
}

export function emptyDossier(reference = ''): DossierForm {
  return {
    case_id: reference,
    as_of_date: '',
    public_research: false,
    benchmark_authorised: false,
    charges: [],
    evidence: [],
    disputed_claims: [],
    legal_questions: [],
  }
}

export function dossierToForm(
  dossier: Partial<Dossier>,
  metadata: Record<string, EvidenceMetadata | undefined> = {},
): DossierForm {
  return {
    case_id: dossier.case_id ?? '',
    as_of_date: dossier.as_of_date ?? '',
    public_research: Boolean(dossier.public_research),
    benchmark_authorised: Boolean(dossier.benchmark_authorised),
    charges: (dossier.charges ?? []).map((c) => ({
      id: c.id,
      allegation: c.allegation,
      act: c.act ?? '',
      section: c.section ?? '',
      schedule: c.schedule ?? '',
    })),
    evidence: (dossier.evidence ?? []).map((e) => ({
      id: e.id,
      kind: e.kind,
      label: e.label,
      source: e.source,
      excerpt: e.excerpt,
      source_date: metadata[e.id]?.source_date ?? '',
    })),
    disputed_claims: (dossier.disputed_claims ?? []).map((d) => ({
      issue: d.issue,
      supporting: d.supporting.join(', '),
      contradicting: d.contradicting.join(', '),
    })),
    legal_questions: (dossier.legal_questions ?? []).map((q) => ({ text: q })),
  }
}

const orNull = (value: string | undefined) => {
  const trimmed = (value ?? '').trim()
  return trimmed ? trimmed : null
}

export function formToRevision(
  form: DossierForm,
  kind: CaseClassification,
  previousMetadata: Record<string, EvidenceMetadata | undefined> = {},
): Pick<RevisionCreate, 'dossier' | 'evidence_metadata'> {
  const evidence_metadata: Record<string, EvidenceMetadata> = {}
  for (const item of form.evidence) {
    const previous = previousMetadata[item.id]
    const sourceDate = orNull(item.source_date)
    if (
      sourceDate ||
      (previous?.provenance && Object.keys(previous.provenance).length)
    ) {
      evidence_metadata[item.id.trim()] = {
        source_date: sourceDate,
        provenance: previous?.provenance ?? {},
      }
    }
  }
  return {
    dossier: {
      case_id: form.case_id.trim(),
      kind,
      public_research: form.public_research,
      benchmark_authorised: form.benchmark_authorised,
      as_of_date: orNull(form.as_of_date),
      charges: form.charges.map((c) => ({
        id: c.id.trim(),
        allegation: c.allegation.trim(),
        act: orNull(c.act),
        section: orNull(c.section),
        schedule: orNull(c.schedule),
      })),
      evidence: form.evidence.map((e) => ({
        id: e.id.trim(),
        kind: e.kind,
        label: e.label.trim(),
        source: e.source.trim(),
        excerpt: e.excerpt.trim(),
      })),
      disputed_claims: form.disputed_claims.map((d) => ({
        issue: d.issue.trim(),
        supporting: splitIds(d.supporting),
        contradicting: splitIds(d.contradicting),
      })),
      legal_questions: form.legal_questions.map((q) => q.text.trim()),
    },
    evidence_metadata,
  }
}

/** Parse imported JSON: a bare dossier or a RevisionCreate-like wrapper. */
export function parseImportedDossier(raw: string): {
  dossier: Partial<Dossier>
  metadata: Record<string, EvidenceMetadata>
} {
  let value: unknown
  try {
    value = JSON.parse(raw)
  } catch {
    throw new Error('The file is not valid JSON.')
  }
  if (typeof value !== 'object' || value === null || Array.isArray(value))
    throw new Error('Expected a JSON object containing a dossier.')
  const record = value as Record<string, unknown>
  const dossier = (
    typeof record.dossier === 'object' && record.dossier !== null
      ? record.dossier
      : record
  ) as Record<string, unknown>
  if (!Array.isArray(dossier.evidence) && !Array.isArray(dossier.charges))
    throw new Error(
      'No dossier found: expected "evidence" or "charges" arrays.',
    )
  const metadata =
    typeof record.evidence_metadata === 'object' && record.evidence_metadata
      ? (record.evidence_metadata as Record<string, EvidenceMetadata>)
      : {}
  return { dossier: dossier as Partial<Dossier>, metadata }
}
