import { GitCompareArrows } from 'lucide-react'
import { useMemo, useState } from 'react'
import type {
  IdentifiedFact,
  IdentifiedIssue,
  IdentifiedLegalClaim,
  SubmissionEntry,
} from '../../api/types'
import {
  ClaimBasisBadge,
  FactClassBadge,
  ReferenceStatusBadge,
  SupportStatusBadge,
} from '../../components/legal'
import { RoleBadge } from '../../components/status'
import {
  Badge,
  Button,
  cx,
  Disclosure,
  EmptyState,
  Notice,
} from '../../components/ui'
import { formatDateTime, humanise, shortHash, shortId } from '../../lib/format'
import { ROLE_ORDER, taskLabel } from '../../lib/roles'
import { diffClaims } from './derive'
import { SourceChip, SourceChips } from './SourceInspector'

const SKIP_OUTPUT_KEYS = new Set(['facts', 'legal_claims', 'issues'])

/**
 * Renders structured output as text only. Provider output is never treated as
 * HTML or Markdown, and depth is bounded.
 */
export function OutputValue({
  value,
  depth = 0,
}: {
  value: unknown
  depth?: number
}) {
  if (value === null || value === undefined || value === '')
    return <span className="text-subtle">—</span>
  if (typeof value === 'string') {
    if (/^E-[A-Za-z0-9_-]{1,40}$/.test(value))
      return <SourceChip kind="evidence" id={value} />
    if (/^A-[a-f0-9]{32}$/.test(value))
      return <SourceChip kind="authority" id={value} />
    return <span className="whitespace-pre-wrap">{value}</span>
  }
  if (typeof value === 'number' || typeof value === 'boolean')
    return <span>{String(value)}</span>
  if (depth > 4)
    return <span className="mono text-xs">{JSON.stringify(value)}</span>
  if (Array.isArray(value)) {
    if (value.length === 0) return <span className="text-subtle">None</span>
    if (value.every((v) => typeof v === 'string' && /^[EA]-/.test(v)))
      return (
        <span className="flex flex-wrap gap-1">
          {value.map((v) => (
            <OutputValue key={String(v)} value={v} depth={depth + 1} />
          ))}
        </span>
      )
    return (
      <ul className="list-disc space-y-1 pl-5">
        {value.map((item, index) => (
          <li key={index}>
            <OutputValue value={item} depth={depth + 1} />
          </li>
        ))}
      </ul>
    )
  }
  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>)
    return (
      <dl className="space-y-1">
        {entries.map(([key, v]) => (
          <div key={key}>
            <dt className="text-xs font-medium text-muted">{humanise(key)}</dt>
            <dd className="text-sm">
              <OutputValue value={v} depth={depth + 1} />
            </dd>
          </div>
        ))}
      </dl>
    )
  }
  return null
}

function FactItem({ fact }: { fact: IdentifiedFact }) {
  return (
    <li className="rounded-md border border-rule p-2.5" id={`claim-${fact.id}`}>
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="mono text-xs text-subtle">{fact.id}</span>
        <FactClassBadge value={fact.classification} />
        <ReferenceStatusBadge status={fact.reference_status} />
      </div>
      <p className="mt-1 text-sm">{fact.statement}</p>
      {fact.quote && (
        <blockquote className="mt-1 border-l-2 border-rule-strong pl-2 font-serif text-sm text-muted">
          “{fact.quote.text}”{' '}
          <SourceChip
            kind={
              fact.quote.source_id.startsWith('A-') ? 'authority' : 'evidence'
            }
            id={fact.quote.source_id}
          />
        </blockquote>
      )}
      <div className="mt-1.5 space-y-1">
        <SourceChips kind="evidence" ids={fact.evidence_ids} label="Evidence" />
        <SourceChips
          kind="evidence"
          ids={fact.contradicted_by}
          label="Contradicted by"
        />
      </div>
    </li>
  )
}

function ClaimItem({ claim }: { claim: IdentifiedLegalClaim }) {
  return (
    <li
      className="rounded-md border border-rule p-2.5"
      id={`claim-${claim.id}`}
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="mono text-xs text-subtle">{claim.id}</span>
        <ClaimBasisBadge basis={claim.basis} />
        <ReferenceStatusBadge status={claim.reference_status} />
        <SupportStatusBadge status={claim.support_status} />
      </div>
      <p className="mt-1 text-sm">{claim.statement}</p>
      {claim.quote && (
        <blockquote className="mt-1 border-l-2 border-rule-strong pl-2 font-serif text-sm text-muted">
          “{claim.quote.text}”
        </blockquote>
      )}
      <div className="mt-1.5 space-y-1">
        <SourceChips
          kind="authority"
          ids={claim.authority_ids}
          label="Authorities"
        />
        <SourceChips
          kind="evidence"
          ids={claim.evidence_ids}
          label="Evidence"
        />
        <SourceChips
          kind="evidence"
          ids={claim.contradicted_by}
          label="Contradicted by"
        />
      </div>
    </li>
  )
}

function IssueItem({ issue }: { issue: IdentifiedIssue }) {
  return (
    <li className="rounded-md border border-rule p-2.5">
      <p className="text-sm font-medium">{issue.topic}</p>
      <p className="text-sm text-muted">{issue.question_for_review}</p>
    </li>
  )
}

export function SubmissionDetail({ entry }: { entry: SubmissionEntry }) {
  const s = entry.submission
  const output = Object.fromEntries(
    Object.entries((s.output ?? {}) as Record<string, unknown>).filter(
      ([key]) => !SKIP_OUTPUT_KEYS.has(key),
    ),
  )
  return (
    <article
      className="space-y-4"
      aria-label={`${humanise(entry.role)} ${taskLabel(entry.kind)}`}
    >
      <header className="flex flex-wrap items-center gap-2">
        <RoleBadge role={entry.role} />
        <span className="font-semibold">{taskLabel(entry.kind)}</span>
        {entry.round > 0 && <Badge>Round {entry.round}</Badge>}
        {s.disposition === 'abstained' ? (
          <Badge tone="warning">Abstained</Badge>
        ) : (
          <Badge>For review</Badge>
        )}
        <span className="text-xs text-muted">
          {formatDateTime(entry.created_at)}
        </span>
      </header>
      <dl className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
        <div>
          <dt className="inline">Submission </dt>
          <dd className="mono inline">{shortId(s.submission_id)}</dd>
        </div>
        <div>
          <dt className="inline">Provider </dt>
          <dd className="inline">
            {s.provider}
            {s.model ? ` · ${s.model}` : ''}
          </dd>
        </div>
        <div>
          <dt className="inline">Prompt </dt>
          <dd className="inline">{s.prompt_version}</dd>
        </div>
        <div>
          <dt className="inline">Digest </dt>
          <dd className="mono inline" title={s.digest}>
            {shortHash(s.digest)}
          </dd>
        </div>
        {s.question_id && (
          <div>
            <dt className="inline">Answers </dt>
            <dd className="mono inline">{s.question_id}</dd>
          </div>
        )}
        {s.reviewed_submission_ids && s.reviewed_submission_ids.length > 0 && (
          <div>
            <dt className="inline">Reviewed </dt>
            <dd className="inline">
              {s.reviewed_submission_ids.map((id) => shortId(id)).join(', ')}
            </dd>
          </div>
        )}
      </dl>
      {s.provider === 'mock' && (
        <p className="text-xs text-muted">
          Produced by the deterministic offline mock provider, not a language
          model.
        </p>
      )}

      {(s.coverage ?? []).length > 0 && (
        <Notice tone="warning" title="Coverage notices">
          <ul className="list-disc pl-5">
            {(s.coverage ?? []).map((c, index) => (
              <li key={index}>
                <span className="mono text-xs">{c.code}</span>: {c.message}
              </li>
            ))}
          </ul>
        </Notice>
      )}
      {(s.warnings ?? []).length > 0 && (
        <Notice tone="warning" title="Warnings">
          <ul className="list-disc pl-5">
            {(s.warnings ?? []).map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </Notice>
      )}

      <section>
        <h3 className="mb-2 text-sm font-semibold">Facts ({s.facts.length})</h3>
        {s.facts.length === 0 ? (
          <p className="text-sm text-muted">No facts identified.</p>
        ) : (
          <ul className="space-y-2">
            {s.facts.map((fact) => (
              <FactItem key={fact.id} fact={fact} />
            ))}
          </ul>
        )}
      </section>
      <section>
        <h3 className="mb-2 text-sm font-semibold">
          Legal claims ({s.legal_claims.length})
        </h3>
        {s.legal_claims.length === 0 ? (
          <p className="text-sm text-muted">No legal claims.</p>
        ) : (
          <ul className="space-y-2">
            {s.legal_claims.map((claim) => (
              <ClaimItem key={claim.id} claim={claim} />
            ))}
          </ul>
        )}
      </section>
      {(s.issues ?? []).length > 0 && (
        <section>
          <h3 className="mb-2 text-sm font-semibold">Issues for review</h3>
          <ul className="space-y-2">
            {(s.issues ?? []).map((issue) => (
              <IssueItem key={issue.id} issue={issue} />
            ))}
          </ul>
        </section>
      )}
      {Object.keys(output).length > 0 && (
        <Disclosure
          summary={`Role-specific output (${s.output_schema})`}
          defaultOpen
        >
          <OutputValue value={output} />
        </Disclosure>
      )}
      {(s.checks ?? []).length > 0 && (
        <Disclosure summary={`Reference checks (${(s.checks ?? []).length})`}>
          <p className="mb-2 text-xs text-muted">
            Deterministic checks of identifiers, quotations and structure. They
            do not assess whether the law supports a claim.
          </p>
          <ul className="space-y-1 text-sm">
            {(s.checks ?? []).map((check, index) => (
              <li key={index} className="flex flex-wrap items-center gap-2">
                <Badge
                  tone={
                    check.status === 'valid'
                      ? 'info'
                      : check.status === 'invalid'
                        ? 'danger'
                        : 'warning'
                  }
                >
                  {humanise(check.status)}
                </Badge>
                <span className="text-xs text-muted">
                  {humanise(check.aspect ?? 'identity')}
                </span>
                <span className="mono text-xs">{check.target}</span>
                <span className="text-muted">{check.detail}</span>
              </li>
            ))}
          </ul>
        </Disclosure>
      )}
    </article>
  )
}

function CompareView({ a, b }: { a: SubmissionEntry; b: SubmissionEntry }) {
  const diff = diffClaims(a, b)
  return (
    <div className="space-y-4">
      <Notice tone="neutral">
        Comparing statements by text. A change shows how an interpretation moved
        between submissions; it does not say which is right.
      </Notice>
      <div className="grid gap-3 text-sm md:grid-cols-3">
        <div>
          <h3 className="mb-1 font-semibold">
            Only in the later submission ({diff.added.length})
          </h3>
          <ul className="list-disc space-y-1 pl-5">
            {diff.added.map((t) => (
              <li key={t}>{t}</li>
            ))}
          </ul>
        </div>
        <div>
          <h3 className="mb-1 font-semibold">
            Only in the earlier submission ({diff.removed.length})
          </h3>
          <ul className="list-disc space-y-1 pl-5">
            {diff.removed.map((t) => (
              <li key={t}>{t}</li>
            ))}
          </ul>
        </div>
        <div>
          <h3 className="mb-1 font-semibold">In both ({diff.kept.length})</h3>
          <ul className="list-disc space-y-1 pl-5 text-muted">
            {diff.kept.map((t) => (
              <li key={t}>{t}</li>
            ))}
          </ul>
        </div>
      </div>
      <div className="grid gap-5 lg:grid-cols-2">
        <div className="rounded-md border border-rule p-3">
          <SubmissionDetail entry={a} />
        </div>
        <div className="rounded-md border border-rule p-3">
          <SubmissionDetail entry={b} />
        </div>
      </div>
    </div>
  )
}

function entryLabel(entry: SubmissionEntry) {
  return `${humanise(entry.role)} · ${taskLabel(entry.kind)}${entry.round ? ` r${entry.round}` : ''}`
}

export function SubmissionInspector({
  submissions,
  roleFilter,
  onRoleFilter,
}: {
  submissions: SubmissionEntry[]
  roleFilter: string
  onRoleFilter(role: string): void
}) {
  const visible = useMemo(
    () =>
      [...submissions]
        .filter((s) => !roleFilter || s.role === roleFilter)
        .sort((x, y) => x.ordinal - y.ordinal),
    [submissions, roleFilter],
  )
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [compareId, setCompareId] = useState<string | null>(null)
  const [comparing, setComparing] = useState(false)
  const selected =
    visible.find((s) => s.id === selectedId) ??
    visible[visible.length - 1] ??
    null
  const sameRole = selected
    ? submissions.filter(
        (s) => s.role === selected.role && s.id !== selected.id,
      )
    : []
  const other = sameRole.find((s) => s.id === compareId) ?? sameRole[0]

  if (submissions.length === 0)
    return (
      <EmptyState title="No submissions yet">
        Submissions appear here as each agent completes.
      </EmptyState>
    )

  return (
    <div className="grid gap-4 lg:grid-cols-[18rem_1fr]">
      <div className="space-y-3">
        <div className="flex flex-col gap-1">
          <label htmlFor="submission-role" className="text-sm font-medium">
            Role
          </label>
          <select
            id="submission-role"
            className="field-input"
            value={roleFilter}
            onChange={(event) => onRoleFilter(event.target.value)}
          >
            <option value="">All roles</option>
            {ROLE_ORDER.map((role) => (
              <option key={role} value={role}>
                {humanise(role)}
              </option>
            ))}
          </select>
        </div>
        <ul
          className="max-h-[32rem] space-y-1 overflow-y-auto"
          aria-label="Submissions"
        >
          {visible.map((entry) => (
            <li key={entry.id}>
              <button
                type="button"
                onClick={() => {
                  setSelectedId(entry.id)
                  setComparing(false)
                }}
                aria-current={selected?.id === entry.id ? 'true' : undefined}
                className={cx(
                  'w-full rounded-md border px-2.5 py-2 text-left text-sm',
                  selected?.id === entry.id
                    ? 'border-navy bg-info-soft/50'
                    : 'border-rule hover:bg-sunken',
                )}
              >
                <RoleBadge role={entry.role} />
                <span className="mt-1 block font-medium">
                  {taskLabel(entry.kind)}
                  {entry.round ? ` · round ${entry.round}` : ''}
                </span>
                <span className="block text-xs text-muted">
                  {entry.claim_ids.length} claims · {entry.disposition}
                </span>
              </button>
            </li>
          ))}
          {visible.length === 0 && (
            <li className="text-sm text-muted">
              No submissions for this role.
            </li>
          )}
        </ul>
      </div>
      <div className="min-w-0">
        {selected && (
          <>
            <div className="mb-3 flex flex-wrap items-end gap-2">
              {sameRole.length > 0 && (
                <>
                  <div className="flex flex-col gap-1">
                    <label
                      htmlFor="compare-with"
                      className="text-xs font-medium text-muted"
                    >
                      Compare with another{' '}
                      {humanise(selected.role).toLowerCase()} submission
                    </label>
                    <select
                      id="compare-with"
                      className="field-input w-72"
                      value={other?.id ?? ''}
                      onChange={(event) => setCompareId(event.target.value)}
                    >
                      {sameRole.map((s) => (
                        <option key={s.id} value={s.id}>
                          {entryLabel(s)}
                        </option>
                      ))}
                    </select>
                  </div>
                  <Button
                    size="sm"
                    icon={<GitCompareArrows aria-hidden className="size-3.5" />}
                    aria-pressed={comparing}
                    onClick={() => setComparing((v) => !v)}
                  >
                    {comparing ? 'Stop comparing' : 'Compare'}
                  </Button>
                </>
              )}
            </div>
            {comparing && other ? (
              <CompareView
                a={other.ordinal < selected.ordinal ? other : selected}
                b={other.ordinal < selected.ordinal ? selected : other}
              />
            ) : (
              <SubmissionDetail entry={selected} />
            )}
          </>
        )}
      </div>
    </div>
  )
}
