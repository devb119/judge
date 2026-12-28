import type { Role } from '../api/types'

/**
 * Restrained role accents for identification only. Colour never signals that
 * a party is more correct; Prosecution and Defence share the same weight.
 */
export type RoleMeta = {
  role: Role
  label: string
  short: string
  description: string
  /** Tailwind classes using the theme's role tokens. */
  accent: string
  border: string
  text: string
}

export const ROLES: Record<Role, RoleMeta> = {
  judge: {
    role: 'judge',
    label: 'Judge',
    short: 'JDG',
    description:
      'Neutral analysis: preliminary review, clarification and final synthesis.',
    accent: 'bg-role-judge/10',
    border: 'border-role-judge',
    text: 'text-role-judge',
  },
  prosecution: {
    role: 'prosecution',
    label: 'Prosecution',
    short: 'PRO',
    description: 'Submissions mapping the evidence to the alleged elements.',
    accent: 'bg-role-prosecution/10',
    border: 'border-role-prosecution',
    text: 'text-role-prosecution',
  },
  defence: {
    role: 'defence',
    label: 'Defence',
    short: 'DEF',
    description:
      'Submissions testing the evidence and alternative explanations.',
    accent: 'bg-role-defence/10',
    border: 'border-role-defence',
    text: 'text-role-defence',
  },
  evidence: {
    role: 'evidence',
    label: 'Evidence',
    short: 'EVD',
    description: 'Classifies supplied evidence and records inconsistencies.',
    accent: 'bg-role-evidence/10',
    border: 'border-role-evidence',
    text: 'text-role-evidence',
  },
  'legal-research': {
    role: 'legal-research',
    label: 'Legal research',
    short: 'LEG',
    description:
      'Locates versioned provisions in the local legislation corpus.',
    accent: 'bg-role-legal/10',
    border: 'border-role-legal',
    text: 'text-role-legal',
  },
  verification: {
    role: 'verification',
    label: 'Verification',
    short: 'VER',
    description:
      'Checks references, quotations and integrity; not legal correctness.',
    accent: 'bg-role-verification/10',
    border: 'border-role-verification',
    text: 'text-role-verification',
  },
}

export const ROLE_ORDER: Role[] = [
  'judge',
  'prosecution',
  'defence',
  'evidence',
  'legal-research',
  'verification',
]

export function roleMeta(role: string | null | undefined): RoleMeta | null {
  return role && role in ROLES ? ROLES[role as Role] : null
}

export function roleLabel(role: string | null | undefined): string {
  return roleMeta(role)?.label ?? (role || '—')
}

export const TASK_LABELS: Record<string, string> = {
  initial: 'Initial submission',
  clarification: 'Clarification response',
  rebuttal: 'Rebuttal',
  preliminary: 'Preliminary analysis',
  'clarification-review': 'Clarification review',
  final: 'Final analysis',
}

export function taskLabel(task: string | null | undefined): string {
  return (task && TASK_LABELS[task]) || task || '—'
}
