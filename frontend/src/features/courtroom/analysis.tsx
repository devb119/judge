import type {
  Check,
  FinalReport,
  RebuttalRecord,
  ReportClarification,
  ReportDisagreement,
  SubmissionEntry,
  VerificationFinding,
  WorkflowEvent,
} from '../../api/types'
import {
  LocatorStatusBadge,
  SourceLink,
  validityText,
} from '../../components/legal'
import { RoleBadge } from '../../components/status'
import {
  Badge,
  Button,
  EmptyState,
  Notice,
  Table,
  td,
  th,
  type Tone,
} from '../../components/ui'
import { humanise } from '../../lib/format'
import { taskLabel } from '../../lib/roles'
import { describeEvent } from '../../lib/workflow'
import { authorityUses } from './derive'
import { SourceChip, SourceChips, useSourceInspector } from './SourceInspector'
import { OutputValue } from './SubmissionInspector'

/* Deliberation */

function ClarificationItem({ item }: { item: ReportClarification }) {
  const response = item.response
  return (
    <li className="rounded-md border border-rule p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="mono text-xs text-subtle">{item.question_id}</span>
        <Badge>Round {item.round}</Badge>
        <span className="text-xs text-muted">Judge asked</span>
        <RoleBadge role={item.target_role} />
        <Badge tone={item.status === 'rejected' ? 'warning' : 'neutral'}>
          {humanise(item.status)}
        </Badge>
      </div>
      <p className="mt-1.5 text-sm font-medium">{item.question}</p>
      {item.reason && (
        <p className="text-sm text-muted">Reason: {item.reason}</p>
      )}
      {(item.rejection_reasons ?? []).length > 0 && (
        <p className="mt-1 text-sm text-warn">
          The orchestrator did not schedule this request:{' '}
          {(item.rejection_reasons ?? []).map(humanise).join(', ')}.
        </p>
      )}
      {response && (
        <div className="mt-2 border-l-2 border-rule-strong pl-3 text-sm">
          <p className="text-xs font-medium text-muted">
            Response · resolution:{' '}
            {humanise(response.resolution ?? 'not recorded')}
          </p>
          {response.answer && <p className="mt-0.5">{response.answer}</p>}
          {response.revised_interpretation && (
            <p className="mt-1">
              <span className="text-xs font-medium text-muted">
                Revised interpretation:{' '}
              </span>
              {response.revised_interpretation}
            </p>
          )}
          {(response.remaining_uncertainty ?? []).length > 0 && (
            <ul className="mt-1 list-disc pl-5 text-muted">
              {(response.remaining_uncertainty ?? []).map((u, index) => (
                <li key={index}>
                  {u.topic}: {u.question_for_review}
                </li>
              ))}
            </ul>
          )}
          <div className="mt-1 space-y-1">
            <SourceChips
              kind="evidence"
              ids={response.evidence_ids}
              label="Evidence"
            />
            <SourceChips
              kind="authority"
              ids={response.authority_ids}
              label="Authorities"
            />
          </div>
        </div>
      )}
    </li>
  )
}

function RebuttalColumn({
  role,
  records,
}: {
  role: 'prosecution' | 'defence'
  records: RebuttalRecord[]
}) {
  return (
    <section aria-label={`${humanise(role)} rebuttals`} className="space-y-2">
      <RoleBadge role={role} />
      {records.length === 0 ? (
        <p className="text-sm text-muted">No rebuttal recorded.</p>
      ) : (
        records.map((record, index) => (
          <div
            key={index}
            className="rounded-md border border-rule p-3 text-sm"
          >
            <p className="text-xs text-muted">
              Round {record.round} · {humanise(record.status)}
            </p>
            {(record.challenges ?? []).length > 0 && (
              <ul className="mt-2 space-y-2">
                {(record.challenges ?? []).map((challenge, i) => (
                  <li key={i}>
                    <span className="flex flex-wrap items-center gap-1.5">
                      <Badge>{humanise(challenge.kind)}</Badge>
                      <span className="mono text-xs text-subtle">
                        {challenge.target_claim_id}
                      </span>
                    </span>
                    <p className="mt-0.5">{challenge.explanation}</p>
                    <div className="mt-1 space-y-1">
                      <SourceChips
                        kind="evidence"
                        ids={challenge.evidence_ids}
                        label="Evidence"
                      />
                      <SourceChips
                        kind="authority"
                        ids={challenge.authority_ids}
                        label="Authorities"
                      />
                    </div>
                  </li>
                ))}
              </ul>
            )}
            {(record.disagreements ?? []).length > 0 && (
              <div className="mt-2">
                <p className="text-xs font-medium text-muted">Disagreements</p>
                <ul className="list-disc pl-5">
                  {(record.disagreements ?? []).map((d, i) => (
                    <li key={i}>
                      {d.topic}: {d.question_for_review}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        ))
      )}
    </section>
  )
}

function DisagreementItem({ item }: { item: ReportDisagreement }) {
  if (item.disputed_fact)
    return (
      <li>
        <span className="text-xs font-medium text-muted">Disputed fact: </span>
        {item.disputed_fact.statement}
        <div className="mt-1 space-y-1">
          <SourceChips
            kind="evidence"
            ids={item.disputed_fact.evidence_ids}
            label="Evidence"
          />
          <SourceChips
            kind="evidence"
            ids={item.disputed_fact.contradicted_by}
            label="Contradicted by"
          />
        </div>
      </li>
    )
  if (item.rebuttal_disagreement)
    return (
      <li>
        <span className="text-xs font-medium text-muted">
          Raised in {humanise(item.role ?? 'a')} rebuttal:{' '}
        </span>
        {item.rebuttal_disagreement.topic}:{' '}
        {item.rebuttal_disagreement.question_for_review}
      </li>
    )
  if (item.competing_interpretation)
    return (
      <li>
        <span className="text-xs font-medium text-muted">
          Competing interpretation:{' '}
        </span>
        <OutputValue value={item.competing_interpretation} />
      </li>
    )
  return null
}

export function DeliberationView({
  report,
  submissions,
  events,
}: {
  report: FinalReport | null
  submissions: SubmissionEntry[]
  events: readonly WorkflowEvent[]
}) {
  const deliberationEvents = events.filter(
    (e) =>
      e.type.startsWith('clarification.') ||
      e.type.startsWith('rebuttal.') ||
      e.type === 'stage.deliberation',
  )
  if (!report) {
    const rebuttals = submissions.filter((s) => s.kind === 'rebuttal')
    return (
      <div className="space-y-4">
        <Notice tone="neutral">
          The full deliberation record (questions, responses and disagreements)
          is assembled in the report when the run finishes. Recorded steps so
          far:
        </Notice>
        {deliberationEvents.length === 0 ? (
          <EmptyState title="No deliberation steps yet" />
        ) : (
          <ol className="space-y-1 text-sm">
            {deliberationEvents.map((e) => (
              <li
                key={e.event_id}
                className="flex flex-wrap items-center gap-2"
              >
                <span className="mono text-xs text-subtle">#{e.sequence}</span>
                {e.role && <RoleBadge role={e.role} />}
                {describeEvent(e)}
              </li>
            ))}
          </ol>
        )}
        {rebuttals.length > 0 && (
          <div className="grid gap-4 md:grid-cols-2">
            {(['prosecution', 'defence'] as const).map((role) => (
              <section key={role} className="space-y-2">
                <RoleBadge role={role} />
                {rebuttals
                  .filter((s) => s.role === role)
                  .map((s) => (
                    <div
                      key={s.id}
                      className="rounded-md border border-rule p-3 text-sm"
                    >
                      <p className="text-xs text-muted">{taskLabel(s.kind)}</p>
                      <OutputValue value={s.submission.output} />
                    </div>
                  ))}
              </section>
            ))}
          </div>
        )}
      </div>
    )
  }
  const clarifications = report.clarifications as ReportClarification[]
  const disagreements = report.disagreements as ReportDisagreement[]
  const agreements = report.agreements as {
    statement?: string
    evidence_ids?: string[]
  }[]
  const termination = report.metadata.termination_reason
  return (
    <div className="space-y-6">
      <Notice tone="neutral">
        Deliberation is shown symmetrically. No side is scored and no winner is
        recorded; disagreements are preserved for human review.
      </Notice>
      <section>
        <h3 className="mb-2 text-sm font-semibold">
          Clarification{' '}
          <span className="font-normal text-muted">
            (ended: {humanise(termination)})
          </span>
        </h3>
        {clarifications.length === 0 ? (
          <p className="text-sm text-muted">
            No clarification requests were made.
          </p>
        ) : (
          <ul className="space-y-2">
            {clarifications.map((item, index) => (
              <ClarificationItem key={item.question_id ?? index} item={item} />
            ))}
          </ul>
        )}
      </section>
      <section>
        <h3 className="mb-2 text-sm font-semibold">Rebuttals</h3>
        <div className="grid gap-4 md:grid-cols-2">
          <RebuttalColumn
            role="prosecution"
            records={report.rebuttals.filter((r) => r.role === 'prosecution')}
          />
          <RebuttalColumn
            role="defence"
            records={report.rebuttals.filter((r) => r.role === 'defence')}
          />
        </div>
      </section>
      <div className="grid gap-4 md:grid-cols-2">
        <section>
          <h3 className="mb-2 text-sm font-semibold">
            Recorded disagreements ({disagreements.length})
          </h3>
          {disagreements.length === 0 ? (
            <p className="text-sm text-muted">None recorded.</p>
          ) : (
            <ul className="list-disc space-y-2 pl-5 text-sm">
              {disagreements.map((d, i) => (
                <DisagreementItem key={i} item={d} />
              ))}
            </ul>
          )}
        </section>
        <section>
          <h3 className="mb-2 text-sm font-semibold">
            Recorded agreements ({agreements.length})
          </h3>
          {agreements.length === 0 ? (
            <p className="text-sm text-muted">None recorded.</p>
          ) : (
            <ul className="list-disc space-y-2 pl-5 text-sm">
              {agreements.map((a, i) => (
                <li key={i}>
                  {a.statement ?? <OutputValue value={a} />}
                  <SourceChips
                    kind="evidence"
                    ids={a.evidence_ids}
                    label="Evidence"
                  />
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  )
}

/* Verification */

const SEVERITY_TONE: Record<VerificationFinding['severity'], Tone> = {
  critical: 'danger',
  material: 'warning',
  advisory: 'neutral',
}

function FindingList({ findings }: { findings: VerificationFinding[] }) {
  return (
    <ul className="space-y-2">
      {findings.map((finding) => (
        <li
          key={finding.id}
          className="rounded-md border border-rule p-2.5 text-sm"
        >
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge tone={SEVERITY_TONE[finding.severity]}>
              {humanise(finding.severity)}
            </Badge>
            <Badge>{humanise(finding.category)}</Badge>
            <Badge tone={finding.status === 'invalid' ? 'danger' : 'neutral'}>
              {humanise(finding.status)}
            </Badge>
            <span className="mono text-xs text-subtle">{finding.target}</span>
          </div>
          <p className="mt-1">{finding.detail}</p>
          {(finding.claim_ids ?? []).length > 0 && (
            <p className="mt-0.5 text-xs text-muted">
              Claims: {(finding.claim_ids ?? []).join(', ')}
            </p>
          )}
        </li>
      ))}
    </ul>
  )
}

const FINAL_STATUS: Record<
  string,
  { label: string; tone: Tone; text: string }
> = {
  'verified-structure': {
    label: 'Structure checked',
    tone: 'info',
    text: 'The final analysis passed deterministic structural and reference checks. Legal correctness and substantive support were not assessed.',
  },
  rejected: {
    label: 'Final analysis rejected',
    tone: 'danger',
    text: 'The final analysis failed verification and is withheld from the report.',
  },
  absent: {
    label: 'No final analysis',
    tone: 'neutral',
    text: 'No final analysis was produced for this run.',
  },
}

function aggregateChecks(submissions: SubmissionEntry[]) {
  const counts = new Map<string, Record<Check['status'], number>>()
  for (const entry of submissions)
    for (const check of entry.submission.checks ?? []) {
      const aspect = check.aspect ?? 'identity'
      const row = counts.get(aspect) ?? { valid: 0, invalid: 0, unresolved: 0 }
      row[check.status] += 1
      counts.set(aspect, row)
    }
  return [...counts.entries()]
}

export function VerificationView({
  report,
  submissions,
  events,
}: {
  report: FinalReport | null
  submissions: SubmissionEntry[]
  events: readonly WorkflowEvent[]
}) {
  const checks = aggregateChecks(submissions)
  const deterministic =
    report?.verification_findings.filter((f) => f.basis === 'deterministic') ??
    []
  const advisory =
    report?.verification_findings.filter((f) => f.basis === 'advisory') ?? []
  const final = report ? FINAL_STATUS[report.final_analysis.status] : null
  const verificationEvents = events.filter(
    (e) => e.type === 'verification.completed',
  )
  return (
    <div className="space-y-6">
      <Notice tone="neutral" title="What verification covers">
        Deterministic checks confirm that cited evidence and authority
        identifiers exist, quotations match their sources, versions and paths
        resolve and submissions are bound to the dossier fingerprint. They do
        not establish that a legal claim is correct or that a source supports
        it.
      </Notice>
      {final && (
        <div className="flex flex-wrap items-start gap-3 rounded-md border border-rule p-3">
          <Badge tone={final.tone}>{final.label}</Badge>
          <p className="text-sm">{final.text}</p>
        </div>
      )}
      <section>
        <h3 className="mb-2 text-sm font-semibold">
          Reference checks on submissions
        </h3>
        {checks.length === 0 ? (
          <p className="text-sm text-muted">No checks recorded yet.</p>
        ) : (
          <Table caption="Reference checks by aspect">
            <thead>
              <tr>
                <th className={th}>Aspect</th>
                <th className={th}>Resolved</th>
                <th className={th}>Unresolved</th>
                <th className={th}>Invalid</th>
              </tr>
            </thead>
            <tbody>
              {checks.map(([aspect, row]) => (
                <tr key={aspect}>
                  <td className={td}>{humanise(aspect)}</td>
                  <td className={`${td} tabular-nums`}>{row.valid}</td>
                  <td className={`${td} tabular-nums`}>{row.unresolved}</td>
                  <td
                    className={`${td} tabular-nums ${row.invalid ? 'font-semibold text-danger' : ''}`}
                  >
                    {row.invalid}
                  </td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </section>
      {report ? (
        <div className="grid gap-5 lg:grid-cols-2">
          <section>
            <h3 className="mb-2 text-sm font-semibold">
              Deterministic findings ({deterministic.length})
            </h3>
            {deterministic.length === 0 ? (
              <p className="text-sm text-muted">
                No deterministic findings were recorded.
              </p>
            ) : (
              <FindingList findings={deterministic} />
            )}
          </section>
          <section>
            <h3 className="mb-2 text-sm font-semibold">
              Advisory findings ({advisory.length})
            </h3>
            <p className="mb-2 text-xs text-muted">
              Advisory findings come from heuristics or model-assisted review
              and are prompts for human attention, not guarantees.
            </p>
            {advisory.length === 0 ? (
              <p className="text-sm text-muted">
                No advisory findings were recorded.
              </p>
            ) : (
              <FindingList findings={advisory} />
            )}
          </section>
        </div>
      ) : (
        <section>
          <h3 className="mb-2 text-sm font-semibold">Verification stages</h3>
          {verificationEvents.length === 0 ? (
            <p className="text-sm text-muted">Verification has not run yet.</p>
          ) : (
            <ul className="space-y-1 text-sm">
              {verificationEvents.map((e) => (
                <li key={e.event_id}>{describeEvent(e)}</li>
              ))}
            </ul>
          )}
        </section>
      )}
      {report && report.limitations.length > 0 && (
        <section>
          <h3 className="mb-2 text-sm font-semibold">Recorded limitations</h3>
          <ul className="space-y-1.5 text-sm">
            {report.limitations.map((limitation, index) => (
              <li key={index} className="flex flex-wrap items-start gap-2">
                <Badge tone={SEVERITY_TONE[limitation.severity]}>
                  {humanise(limitation.severity)}
                </Badge>
                <span className="mono text-xs text-subtle">
                  {limitation.code}
                </span>
                <span>{limitation.detail}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}

/* Authorities */

export function AuthoritiesView({
  submissions,
  report,
}: {
  submissions: SubmissionEntry[]
  report: FinalReport | null
}) {
  const inspector = useSourceInspector()
  const uses = authorityUses(submissions)
  const reportEntries = new Map(
    (report?.authorities ?? []).map((a) => [a.id, a]),
  )
  if (uses.length === 0)
    return (
      <EmptyState title="No authorities cited yet">
        Authorities appear when legal research or a party cites a provision from
        the local corpus. The corpus covers three Queensland Acts only.
      </EmptyState>
    )
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted">
        Each authority is pinned to the exact stored version that was cited.
        “Reference resolved” means the identifier matched a provision; it does
        not mean the provision supports the claim.
      </p>
      <Table caption="Cited authorities">
        <thead>
          <tr>
            <th className={th}>Provision</th>
            <th className={th}>Version and validity</th>
            <th className={th}>Reference</th>
            <th className={th}>Cited by</th>
            <th className={th}>Source</th>
          </tr>
        </thead>
        <tbody>
          {uses.map(({ locator, citedBy }) => {
            const c = locator.citation
            const entry = reportEntries.get(locator.id)
            return (
              <tr key={locator.id}>
                <td className={td}>
                  <SourceChip kind="authority" id={locator.id} />
                  {c?.heading && (
                    <span className="mt-0.5 block text-xs text-muted">
                      {c.heading}
                    </span>
                  )}
                </td>
                <td className={`${td} text-xs`}>
                  <span className="mono block">
                    {c?.official_version_id ?? locator.version_id.slice(0, 12)}
                  </span>
                  <span className="text-muted">
                    {validityText(c?.effective_from, c?.effective_to)}
                  </span>
                </td>
                <td className={td}>
                  <LocatorStatusBadge status={locator.status} />
                </td>
                <td className={td}>
                  <span className="flex flex-wrap gap-1">
                    {[...new Set(citedBy.map((u) => u.role))].map((role) => (
                      <RoleBadge key={role} role={role} />
                    ))}
                  </span>
                  <span className="mt-0.5 block text-xs text-muted">
                    {citedBy.reduce((n, u) => n + u.claimIds.length, 0)} claims
                    {entry ? ` · ${entry.cited_by.length} in report` : ''}
                  </span>
                </td>
                <td className={td}>
                  {c ? (
                    <SourceLink href={c.citation_url}>Official text</SourceLink>
                  ) : inspector ? (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => inspector.openAuthority(locator.id)}
                    >
                      Look up
                    </Button>
                  ) : null}
                </td>
              </tr>
            )
          })}
        </tbody>
      </Table>
    </div>
  )
}
