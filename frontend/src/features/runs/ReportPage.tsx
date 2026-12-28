import { useMutation, useQuery } from '@tanstack/react-query'
import { Download } from 'lucide-react'
import { Link, useParams } from 'react-router'
import type {
  FinalReport,
  ReportExecution,
  ReportIssue,
  SubmissionDigest,
} from '../../api/types'
import { splitEvidenceSummary } from '../../api/types'
import { ReplayNotice } from '../../components/ReplayNotice'
import { replayOfEnvelope } from '../../lib/replay'
import { useApi, useMode } from '../../app/mode'
import { RoleBadge, RunStatusBadge } from '../../components/status'
import {
  Badge,
  Button,
  Disclosure,
  EmptyState,
  ErrorState,
  KeyValues,
  Loading,
  Notice,
  PageHeader,
  Section,
  Table,
  td,
  th,
} from '../../components/ui'
import {
  formatDate,
  formatDateTime,
  formatDuration,
  formatNumber,
  humanise,
  shortHash,
  shortId,
} from '../../lib/format'
import { saveBlob } from '../../lib/links'
import { taskLabel } from '../../lib/roles'
import { PROFILE_LABELS } from '../../lib/workflow'
import {
  AuthoritiesView,
  DeliberationView,
  VerificationView,
} from '../courtroom/analysis'
import {
  SourceChips,
  SourceInspectorProvider,
} from '../courtroom/SourceInspector'
import { OutputValue } from '../courtroom/SubmissionInspector'
import { ModeBadge, ProviderBadge } from './shared'

const SECTIONS = [
  ['notice', 'Use limitations'],
  ['metadata', 'Run metadata'],
  ['charges', 'Charges and evidence'],
  ['parties', 'Party submissions'],
  ['deliberation', 'Deliberation'],
  ['verification', 'Verification'],
  ['issues', 'Unresolved issues'],
  ['analysis', 'Final analysis'],
  ['authorities', 'Authorities'],
  ['usage', 'Executions and usage'],
] as const

function ExportButtons({ runId }: { runId: string }) {
  const api = useApi()
  const exportFile = useMutation({
    mutationFn: async ({ path, name }: { path: string; name: string }) => {
      const file = await api.download(path, name)
      saveBlob(file.blob, file.filename)
      return file
    },
  })
  const items: [string, string, string][] = [
    ['Report JSON', `/runs/${runId}/report`, `run-${runId}-report.json`],
    ['Report Markdown', `/runs/${runId}/report.md`, `run-${runId}-report.md`],
    [
      'Events JSONL',
      `/runs/${runId}/events.jsonl`,
      `run-${runId}-events.jsonl`,
    ],
    ['Research bundle', `/runs/${runId}/bundle`, `run-${runId}-bundle.json`],
  ]
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        {items.map(([label, path, name]) => (
          <Button
            key={label}
            size="sm"
            icon={<Download aria-hidden className="size-3.5" />}
            busy={exportFile.isPending && exportFile.variables?.path === path}
            onClick={() => exportFile.mutate({ path, name })}
          >
            {label}
          </Button>
        ))}
      </div>
      <p className="text-xs text-muted">
        Exports are the stored records, downloaded through the API client. The
        report is never regenerated.
      </p>
      {exportFile.isSuccess && (
        <p role="status" className="text-xs text-muted">
          Saved {exportFile.data.filename}
          {exportFile.data.sha256
            ? ` (SHA-256 ${shortHash(exportFile.data.sha256)})`
            : ''}
          .
        </p>
      )}
      {exportFile.isError && (
        <ErrorState error={exportFile.error} context="Export failed" />
      )}
    </div>
  )
}

function Digest({
  digest,
  role,
}: {
  digest: SubmissionDigest | null
  role: 'prosecution' | 'defence'
}) {
  return (
    <section
      className="rounded-md border border-rule p-3"
      aria-label={`${humanise(role)} submission`}
    >
      <RoleBadge role={role} />
      {!digest ? (
        <p className="mt-2 text-sm text-muted">No submission was recorded.</p>
      ) : (
        <div className="mt-2 space-y-3 text-sm">
          <p className="text-xs text-muted">
            {taskLabel(digest.kind)} · {humanise(digest.disposition)}
          </p>
          {(digest.facts ?? []).length > 0 && (
            <div>
              <h4 className="text-xs font-semibold text-muted">Facts</h4>
              <ul className="mt-1 list-disc space-y-1 pl-5">
                {(
                  digest.facts as {
                    statement?: string
                    evidence_ids?: string[]
                  }[]
                ).map((f, i) => (
                  <li key={i}>
                    {f.statement}
                    <SourceChips
                      kind="evidence"
                      ids={f.evidence_ids}
                      label="Evidence"
                    />
                  </li>
                ))}
              </ul>
            </div>
          )}
          {(digest.legal_claims ?? []).length > 0 && (
            <div>
              <h4 className="text-xs font-semibold text-muted">Legal claims</h4>
              <ul className="mt-1 list-disc space-y-1 pl-5">
                {(
                  digest.legal_claims as {
                    statement?: string
                    authority_ids?: string[]
                  }[]
                ).map((c, i) => (
                  <li key={i}>
                    {c.statement}
                    <SourceChips
                      kind="authority"
                      ids={c.authority_ids}
                      label="Authorities"
                    />
                  </li>
                ))}
              </ul>
            </div>
          )}
          {digest.role_specific &&
            Object.keys(digest.role_specific).length > 0 && (
              <Disclosure summary="Role-specific output">
                <OutputValue value={digest.role_specific} />
              </Disclosure>
            )}
          {(digest.coverage_codes ?? []).length > 0 && (
            <p className="text-xs text-warn">
              Coverage: {(digest.coverage_codes ?? []).join(', ')}
            </p>
          )}
        </div>
      )}
    </section>
  )
}

function SimulatedFindingSection({ report }: { report: FinalReport }) {
  const finding = report.simulated_finding
  if (report.metadata.mode !== 'research' || !finding) {
    return (
      <p className="text-sm text-muted">
        Neutral assistance mode: no simulated finding is produced.
      </p>
    )
  }
  return (
    <div className="space-y-2 rounded-md border border-warn/40 bg-warn-soft/60 p-3 text-sm">
      <p className="font-semibold">Simulated research finding</p>
      {finding.permitted ? (
        <p>
          {finding.label ?? humanise(finding.value)}. This is a simulated
          research artefact on fictional or authorised material, not a decision
          or a prediction.
        </p>
      ) : (
        <>
          <p>
            Withheld ({humanise(finding.value)}). The orchestrator withholds a
            simulated finding while material questions remain unresolved or
            checks fail.
          </p>
          {(finding.gating_reasons ?? []).length > 0 && (
            <ul className="list-disc pl-5">
              {(finding.gating_reasons ?? []).map((r) => (
                <li key={r}>{humanise(r)}</li>
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  )
}

export default function ReportPage() {
  const { runId = '' } = useParams()
  const api = useApi()
  const { mode } = useMode()
  const run = useQuery({
    queryKey: ['run', runId],
    queryFn: ({ signal }) => api.getRun(runId, signal),
  })
  const envelope = useQuery({
    queryKey: ['report', runId],
    queryFn: ({ signal }) => api.getReport(runId, signal),
    enabled: Boolean(run.data?.report_available),
    staleTime: Infinity,
  })
  const submissions = useQuery({
    queryKey: ['submissions', runId],
    queryFn: ({ signal }) => api.listSubmissions(runId, { limit: 500 }, signal),
    enabled: Boolean(run.data?.report_available),
  })

  if (run.isPending) return <Loading label="Loading report…" />
  if (run.isError) return <ErrorState error={run.error} />
  if (!run.data.report_available)
    return (
      <EmptyState
        title="No report for this run"
        action={
          <Link
            to={`/runs/${runId}`}
            className="text-sm font-medium text-accent underline"
          >
            Back to the run
          </Link>
        }
      >
        Reports are stored when a run finishes. Cancelled or failed runs may not
        have one.
      </EmptyState>
    )
  if (envelope.isPending) return <Loading label="Loading report…" />
  if (envelope.isError) return <ErrorState error={envelope.error} />
  const e = envelope.data
  const report = e.report
  const m = report.metadata
  const entries = submissions.data?.items ?? []
  const locators = entries.flatMap((s) => s.submission.authority_locators ?? [])
  const { evidence, inconsistencies } = splitEvidenceSummary(
    report.evidence_summary,
  )
  const issues = report.unresolved_issues as ReportIssue[]
  const executions = report.executions as ReportExecution[]
  const replay = replayOfEnvelope(e)

  return (
    <SourceInspectorProvider
      caseId={e.case_id}
      revisionId={e.revision_id}
      locators={locators}
    >
      <div className="space-y-5">
        <PageHeader
          eyebrow={`Run ${shortId(runId)}`}
          title="Workflow report"
          description={
            <span className="flex flex-wrap items-center gap-2">
              <RunStatusBadge status={run.data.status} />
              <span>{PROFILE_LABELS[m.profile] ?? m.profile}</span>
              <ModeBadge mode={m.mode} />
              <ProviderBadge provider={m.provider} model={m.model} />
            </span>
          }
        />
        <div className="grid gap-5 lg:grid-cols-[14rem_1fr]">
          <nav
            aria-label="Report sections"
            className="lg:sticky lg:top-4 lg:self-start"
          >
            <ol className="space-y-1 text-sm">
              {SECTIONS.map(([id, label]) => (
                <li key={id}>
                  <a href={`#${id}`} className="text-accent hover:underline">
                    {label}
                  </a>
                </li>
              ))}
            </ol>
          </nav>
          <div className="min-w-0 space-y-5">
            {replay && <ReplayNotice replay={replay} />}
            <Section id="notice" title="Use limitations">
              <Notice
                tone="warning"
                title={
                  m.mode === 'assistance'
                    ? 'Neutral assistance report'
                    : 'Research report'
                }
              >
                This report organises evidence, authorities and competing
                submissions for review by a judicial officer. It is not a
                decision, and responsibility for any decision remains with the
                judicial officer.
              </Notice>
              {mode === 'demo' && (
                <p className="mt-2 text-sm text-muted">
                  Demo Mode: recorded from the offline mock provider, not a live
                  model.
                </p>
              )}
              <ul className="mt-3 list-disc space-y-1 pl-5 text-sm">
                {report.use_limitations.map((l) => (
                  <li key={l}>{l}</li>
                ))}
              </ul>
              <div className="mt-4">
                <ExportButtons runId={runId} />
              </div>
            </Section>

            <Section id="metadata" title="Run metadata">
              <KeyValues
                items={[
                  [
                    'Case',
                    <Link
                      key="c"
                      to={`/cases/${e.case_id}`}
                      className="text-accent hover:underline"
                    >
                      {shortId(e.case_id)}
                    </Link>,
                  ],
                  [
                    'Revision',
                    <Link
                      key="r"
                      to={`/cases/${e.case_id}/revisions/${e.revision_id}`}
                      className="text-accent hover:underline"
                    >
                      {shortId(e.revision_id)}
                    </Link>,
                  ],
                  ['Dossier kind', humanise(m.dossier_kind)],
                  ['Jurisdiction', m.jurisdiction],
                  ['As-of date', formatDate(m.as_of_date)],
                  ['Workflow status', humanise(m.status)],
                  ['Termination', humanise(m.termination_reason)],
                  ['Analysis status', humanise(m.analysis_status)],
                  ['Prompt version', m.prompt_version],
                  ['Started', formatDateTime(m.started_at)],
                  ['Finished', formatDateTime(m.finished_at)],
                  ['Report version', e.report_version],
                  [
                    'Report SHA-256',
                    <span key="h" className="mono break-all">
                      {e.report_sha256}
                    </span>,
                  ],
                  [
                    'Dossier fingerprint',
                    <span key="f" className="mono break-all">
                      {e.dossier_fingerprint}
                    </span>,
                  ],
                ]}
              />
            </Section>

            <Section id="charges" title="Charges and evidence">
              <ul className="space-y-1 text-sm">
                {report.charges.map((c) => (
                  <li key={c.id}>
                    <span className="mono mr-2 text-accent">{c.id}</span>
                    {c.allegation}
                    {c.act && (
                      <span className="text-muted">
                        {' '}
                        ({c.act}
                        {c.section ? ` s ${c.section}` : ''})
                      </span>
                    )}
                  </li>
                ))}
              </ul>
              <Table caption="Evidence summary" className="mt-4">
                <thead>
                  <tr>
                    <th className={th}>Evidence</th>
                    <th className={th}>Kind</th>
                    <th className={th}>Source</th>
                    <th className={th}>Cited by</th>
                  </tr>
                </thead>
                <tbody>
                  {evidence.map((item) => (
                    <tr key={item.evidence_id}>
                      <td className={td}>
                        <SourceChips
                          kind="evidence"
                          ids={item.evidence_id ? [item.evidence_id] : []}
                          label={item.label ?? ''}
                        />
                      </td>
                      <td className={td}>{humanise(item.kind)}</td>
                      <td className={`${td} text-muted`}>{item.source}</td>
                      <td className={`${td} text-xs text-muted`}>
                        {(item.cited_by ?? []).length} claims
                      </td>
                    </tr>
                  ))}
                </tbody>
              </Table>
              {inconsistencies.length > 0 && (
                <div className="mt-4">
                  <h3 className="text-sm font-semibold">
                    Inconsistencies noted by the Evidence agent
                  </h3>
                  <p className="text-xs text-muted">
                    Points for review, not findings of fact.
                  </p>
                  <ul className="mt-2 space-y-2">
                    {inconsistencies.map((item, i) => (
                      <li
                        key={i}
                        className="rounded-md border border-rule p-2.5 text-sm"
                      >
                        {item.topic && (
                          <p className="font-medium">{item.topic}</p>
                        )}
                        {item.question_for_review && (
                          <p className="text-muted">
                            {item.question_for_review}
                          </p>
                        )}
                        {!item.topic && !item.question_for_review && (
                          <OutputValue value={item} />
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </Section>

            <Section
              id="parties"
              title="Party submissions"
              description="Shown side by side with equal weight. No party is scored."
            >
              <div className="grid gap-4 md:grid-cols-2">
                <Digest digest={report.prosecution} role="prosecution" />
                <Digest digest={report.defence} role="defence" />
              </div>
            </Section>

            <Section id="deliberation" title="Deliberation">
              <DeliberationView
                report={report}
                submissions={entries}
                events={[]}
              />
            </Section>

            <Section id="verification" title="Verification">
              <VerificationView
                report={report}
                submissions={entries}
                events={[]}
              />
            </Section>

            <Section id="issues" title="Unresolved issues for review">
              {issues.length === 0 ? (
                <p className="text-sm text-muted">
                  No unresolved issues were recorded. This does not mean none
                  exist.
                </p>
              ) : (
                <ul className="space-y-2">
                  {issues.map((issue, i) => (
                    <li
                      key={issue.issue_id ?? i}
                      className="rounded-md border border-rule p-2.5 text-sm"
                    >
                      <p className="font-medium">{issue.topic}</p>
                      <p className="text-muted">{issue.question_for_review}</p>
                      {issue.source && (
                        <p className="mt-0.5 text-xs text-subtle">
                          Raised by: {humanise(issue.source)}
                        </p>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </Section>

            <Section id="analysis" title="Final analysis">
              <div className="mb-3 flex flex-wrap items-center gap-2">
                <Badge
                  tone={
                    report.final_analysis.status === 'rejected'
                      ? 'danger'
                      : report.final_analysis.status === 'verified-structure'
                        ? 'info'
                        : 'neutral'
                  }
                >
                  {report.final_analysis.status === 'verified-structure'
                    ? 'Structure checked (not legal correctness)'
                    : humanise(report.final_analysis.status)}
                </Badge>
              </div>
              {report.final_analysis.output ? (
                <OutputValue value={report.final_analysis.output} />
              ) : (
                <p className="text-sm text-muted">
                  No final analysis is included.
                </p>
              )}
              <div className="mt-4">
                <SimulatedFindingSection report={report} />
              </div>
            </Section>

            <Section id="authorities" title="Authorities">
              <AuthoritiesView submissions={entries} report={report} />
            </Section>

            <Section id="usage" title="Executions and usage">
              <KeyValues
                items={[
                  [
                    'Agent executions',
                    `${formatNumber(report.budget.agent_executions)} of at most ${formatNumber(report.budget.max_agent_executions)}`,
                  ],
                  [
                    'Tool calls',
                    `${formatNumber(report.budget.tool_calls)} of at most ${formatNumber(report.budget.max_tool_calls)}`,
                  ],
                  [
                    'Input tokens',
                    `${formatNumber(report.budget.reported_input_tokens)} reported, ${formatNumber(report.budget.estimated_input_tokens)} estimated`,
                  ],
                  [
                    'Output tokens',
                    `${formatNumber(report.budget.reported_output_tokens)} reported, ${formatNumber(report.budget.estimated_output_tokens)} estimated`,
                  ],
                  [
                    'Generative requests',
                    formatNumber(report.budget.generative_requests),
                  ],
                  [
                    'Embedding requests',
                    formatNumber(report.budget.embedding_requests),
                  ],
                  ['Cost basis', humanise(report.budget.cost_basis)],
                  ['Profile note', report.profile_summary.note ?? '—'],
                ]}
              />
              <Table caption="Executions" className="mt-4">
                <thead>
                  <tr>
                    <th className={th}>Role</th>
                    <th className={th}>Task</th>
                    <th className={th}>Status</th>
                    <th className={th}>Tool calls</th>
                    <th className={th}>Duration</th>
                  </tr>
                </thead>
                <tbody>
                  {executions.map((x, i) => (
                    <tr key={x.execution_id ?? i}>
                      <td className={td}>
                        <RoleBadge role={x.role} />
                      </td>
                      <td className={td}>
                        {taskLabel(x.task)}
                        {x.round ? ` (round ${x.round})` : ''}
                      </td>
                      <td className={td}>
                        {humanise(x.status)}
                        {x.error_code ? ` · ${humanise(x.error_code)}` : ''}
                      </td>
                      <td className={`${td} tabular-nums`}>
                        {formatNumber(x.tool_calls)}
                      </td>
                      <td className={`${td} tabular-nums`}>
                        {formatDuration(x.duration_ms)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </Table>
            </Section>
          </div>
        </div>
      </div>
    </SourceInspectorProvider>
  )
}
