/* eslint-disable react-refresh/only-export-components */
import { ExternalLink } from 'lucide-react'
import type { ReactNode } from 'react'
import type { AuthorityLocator, Citation } from '../api/types'
import { formatDate } from '../lib/format'
import { safeExternalUrl } from '../lib/links'
import { Badge, KeyValues, type Tone } from './ui'

/**
 * Reference status describes identity only: whether a locator matched one
 * provision in one stored version. It never says the legal claim is correct.
 */
const LOCATOR_STATUS: Record<
  NonNullable<AuthorityLocator['status']>,
  { label: string; tone: Tone; description: string }
> = {
  resolved: {
    label: 'Reference resolved',
    tone: 'info',
    description:
      'The locator matched one provision in the cited stored version. Whether the provision supports the claim is not assessed.',
  },
  candidate: {
    label: 'Candidate reference',
    tone: 'neutral',
    description:
      'A possible match that has not been confirmed as the intended provision.',
  },
  ambiguous: {
    label: 'Ambiguous reference',
    tone: 'warning',
    description: 'The locator matched more than one provision or version.',
  },
  unavailable: {
    label: 'Reference unavailable',
    tone: 'danger',
    description: 'The locator did not match a provision in the local corpus.',
  },
}

export function LocatorStatusBadge({
  status,
}: {
  status: AuthorityLocator['status'] | string | null | undefined
}) {
  const meta =
    LOCATOR_STATUS[(status ?? 'candidate') as keyof typeof LOCATOR_STATUS]
  if (!meta) return <Badge>{String(status)}</Badge>
  return (
    <Badge tone={meta.tone} title={meta.description}>
      {meta.label}
    </Badge>
  )
}

const REFERENCE_STATUS: Record<
  string,
  { label: string; tone: Tone; hint: string }
> = {
  valid: {
    label: 'References resolve',
    tone: 'info',
    hint: 'Every cited evidence and authority identifier exists. Substantive support is not assessed.',
  },
  unresolved: {
    label: 'References unresolved',
    tone: 'warning',
    hint: 'At least one cited identifier could not be matched.',
  },
  invalid: {
    label: 'Invalid reference',
    tone: 'danger',
    hint: 'A cited identifier does not exist in the dossier or corpus.',
  },
}

export function ReferenceStatusBadge({ status }: { status?: string | null }) {
  if (!status) return null
  const meta = REFERENCE_STATUS[status]
  return (
    <Badge tone={meta?.tone ?? 'neutral'} title={meta?.hint}>
      {meta?.label ?? status}
    </Badge>
  )
}

export function SupportStatusBadge({ status }: { status?: string | null }) {
  if (!status) return null
  if (status === 'questioned')
    return (
      <Badge
        tone="warning"
        title="A party or the verifier questioned whether the cited material supports this claim."
      >
        Support questioned
      </Badge>
    )
  return (
    <Badge title="Whether the cited material supports this claim has not been assessed.">
      Support unassessed
    </Badge>
  )
}

export function ClaimBasisBadge({ basis }: { basis?: string | null }) {
  if (basis === 'unsupported')
    return (
      <Badge tone="warning" title="The claim cites no authority.">
        No authority cited
      </Badge>
    )
  if (basis === 'source-linked')
    return (
      <Badge title="The claim cites at least one authority.">
        Source-linked
      </Badge>
    )
  return null
}

const FACT_CLASS: Record<string, string> = {
  documented: 'Documented',
  testimony: 'Testimony',
  allegation: 'Allegation',
  inference: 'Inference',
  assumption: 'Assumption',
  unresolved: 'Unresolved',
}

export function FactClassBadge({ value }: { value?: string | null }) {
  if (!value) return null
  const tone: Tone =
    value === 'assumption' || value === 'unresolved'
      ? 'warning'
      : value === 'inference'
        ? 'neutral'
        : 'info'
  return <Badge tone={tone}>{FACT_CLASS[value] ?? value}</Badge>
}

/** A backend-supplied URL as a link, or plain text if it is not http(s). */
export function SourceLink({
  href,
  children,
}: {
  href: string | null | undefined
  children: ReactNode
}) {
  const safe = safeExternalUrl(href)
  if (!safe) return <span>{children}</span>
  return (
    <a
      href={safe}
      target="_blank"
      rel="noopener noreferrer"
      className="inline-flex items-center gap-1 text-accent underline decoration-accent/40 underline-offset-2 hover:decoration-accent"
    >
      {children}
      <ExternalLink aria-hidden className="size-3" />
      <span className="sr-only">(opens official source in a new tab)</span>
    </a>
  )
}

export function citationLabel(
  c: Pick<
    Citation,
    | 'act_title'
    | 'section_number'
    | 'provision_path'
    | 'heading'
    | 'section_heading'
  >,
): string {
  const section = c.section_number ? `s ${c.section_number}` : c.provision_path
  return `${c.act_title} ${section}`
}

export function validityText(from?: string | null, to?: string | null): string {
  if (!from && !to) return 'Validity dates unknown'
  return `In force ${from ? formatDate(from) : 'unknown'} to ${to ? formatDate(to) : 'current'}`
}

export function CitationDetails({ citation }: { citation: Citation }) {
  return (
    <div className="space-y-2">
      <KeyValues
        items={[
          ['Act', citation.act_title],
          [
            'Provision',
            <span key="p">
              {citation.provision_type} {citation.provision_number ?? ''}
              {citation.heading ? ` — ${citation.heading}` : ''}
              <span className="mono ml-2 text-subtle">
                {citation.provision_path}
              </span>
            </span>,
          ],
          ['Provision status', citation.provision_status],
          [
            'Version',
            <span key="v" className="mono">
              {citation.official_version_id ?? citation.version_id}
            </span>,
          ],
          [
            'Validity',
            validityText(citation.effective_from, citation.effective_to),
          ],
          ['Downloaded', formatDate(citation.downloaded_on)],
          [
            'Official source',
            <SourceLink key="s" href={citation.citation_url}>
              View on the official source
            </SourceLink>,
          ],
          ['Attribution', citation.attribution],
          [
            'Licence',
            <SourceLink key="l" href={citation.licence_url}>
              {citation.copyright}
            </SourceLink>,
          ],
        ]}
      />
      {citation.warnings.length > 0 && (
        <ul className="list-disc pl-5 text-xs text-warn">
          {citation.warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      )}
    </div>
  )
}
