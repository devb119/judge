import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { PlayCircle } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router'
import type {
  Capabilities,
  ProfileName,
  ProviderInfo,
  RetrievalMode,
  WorkflowConfig,
  WorkflowProfile,
} from '../../api/types'
import { useApi, useMode } from '../../app/mode'
import {
  Badge,
  Button,
  Checkbox,
  cx,
  Disclosure,
  ErrorState,
  Field,
  Loading,
  Notice,
  PageHeader,
  Section,
} from '../../components/ui'
import { formatDate, humanise } from '../../lib/format'
import { newIdempotencyKey } from '../../lib/links'
import {
  configProblems,
  evaluateRunOptions,
  type Option,
} from '../../lib/permissions'
import { useExecutionToken } from '../../lib/token'
import { PROFILE_LABELS } from '../../lib/workflow'
import { ClassificationBadge } from '../cases/shared'

type Budgets = {
  max_agent_executions: number
  max_concurrency: number
  max_tool_calls: number
  max_wall_seconds: number
  agent_timeout_seconds: number
}
type Policy = {
  max_clarification_rounds: number
  max_questions_per_round: number
  rebuttal_rounds: number
}

function Reason({ option }: { option: Option }) {
  if (option.allowed || !option.reason) return null
  return <span className="block text-xs text-warn">{option.reason}</span>
}

function NumberField({
  id,
  label,
  value,
  min,
  max,
  step = 1,
  onChange,
  hint,
}: {
  id: string
  label: string
  value: number
  min: number
  max: number
  step?: number
  onChange(value: number): void
  hint?: string
}) {
  return (
    <Field
      label={label}
      htmlFor={id}
      hint={hint ?? `Between ${min} and ${max}.`}
    >
      <input
        id={id}
        type="number"
        className="field-input w-36"
        min={min}
        max={max}
        step={step}
        value={value}
        aria-describedby={`${id}-hint`}
        onChange={(event) => {
          const next = Number(event.target.value)
          if (Number.isFinite(next))
            onChange(Math.min(max, Math.max(min, next)))
        }}
      />
    </Field>
  )
}

function DemoTemplatePicker({
  value,
  onChange,
}: {
  value: string
  onChange(value: string): void
}) {
  const templates = useQuery({
    queryKey: ['demo-templates'],
    queryFn: async () =>
      (await import('../../mocks/demoBackend')).getDemoBackend().templates(),
    staleTime: Infinity,
  })
  return (
    <Field
      label="Recorded run to replay"
      htmlFor="demo-template"
      hint="Demo Mode replays a run recorded with the offline mock provider. Automatic picks the closest recording for this case and profile."
    >
      <select
        id="demo-template"
        className="field-input max-w-xl"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        aria-describedby="demo-template-hint"
      >
        <option value="">Automatic</option>
        {(templates.data ?? []).map((t) => (
          <option key={t.id} value={t.id}>
            {t.label} — {PROFILE_LABELS[t.profile] ?? t.profile},{' '}
            {humanise(t.mode)}, {humanise(t.status)}
          </option>
        ))}
      </select>
    </Field>
  )
}

export default function NewRunPage() {
  const { caseId = '' } = useParams()
  const [params] = useSearchParams()
  const api = useApi()
  const { mode: dataMode } = useMode()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const token = useExecutionToken()

  const caseQuery = useQuery({
    queryKey: ['case', caseId],
    queryFn: ({ signal }) => api.getCase(caseId, signal),
  })
  const revisions = useQuery({
    queryKey: ['revisions', caseId],
    queryFn: ({ signal }) => api.listRevisions(caseId, signal),
  })
  const profiles = useQuery({
    queryKey: ['profiles'],
    queryFn: ({ signal }) => api.profiles(signal),
    staleTime: 60_000,
  })
  const providers = useQuery({
    queryKey: ['providers'],
    queryFn: ({ signal }) => api.providers(signal),
    staleTime: 60_000,
  })
  const capabilities = useQuery({
    queryKey: ['capabilities'],
    queryFn: ({ signal }) => api.capabilities(signal),
    staleTime: 60_000,
  })

  const [revisionId, setRevisionId] = useState(params.get('revision') ?? '')
  const effectiveRevision =
    revisionId || caseQuery.data?.current_revision_id || ''
  const revision = useQuery({
    queryKey: ['revision', caseId, effectiveRevision],
    queryFn: ({ signal }) => api.getRevision(caseId, effectiveRevision, signal),
    enabled: Boolean(effectiveRevision),
    staleTime: Infinity,
  })

  const [profileChoice, setProfile] = useState<ProfileName | null>(null)
  const [runMode, setRunMode] = useState<'assistance' | 'research'>(
    'assistance',
  )
  const [researchAuthorised, setResearchAuthorised] = useState(false)
  const [provider, setProvider] = useState<'mock' | 'openai'>('mock')
  const [model, setModel] = useState('')
  const [consentGeneration, setConsentGeneration] = useState(false)
  const [consentEmbedding, setConsentEmbedding] = useState(false)
  const [retrieval, setRetrieval] = useState<RetrievalMode | ''>('')
  const [lexicalFallback, setLexicalFallback] = useState(true)
  const [assistedVerification, setAssistedVerification] = useState(false)
  const [demoTemplate, setDemoTemplate] = useState('')
  const [budgetEdits, setBudgets] = useState<Budgets | null>(null)
  const [policyEdits, setPolicy] = useState<Policy | null>(null)

  const caps = capabilities.data as Capabilities | undefined
  const defaults =
    (caps?.budgets as Record<string, Record<string, number>> | undefined) ?? {}
  const serverMax = defaults.server_maximum ?? {}

  // Server defaults until the person edits a value.
  const d = defaults.defaults ?? {}
  const pd = defaults.policy_defaults ?? {}
  const budgets: Budgets | null =
    budgetEdits ??
    (caps
      ? {
          max_agent_executions: d.max_agent_executions ?? 24,
          max_concurrency: d.max_concurrency ?? 2,
          max_tool_calls: d.max_tool_calls ?? 150,
          max_wall_seconds: d.max_wall_seconds ?? 900,
          agent_timeout_seconds: d.agent_timeout_seconds ?? 60,
        }
      : null)
  const policy: Policy | null =
    policyEdits ??
    (caps
      ? {
          max_clarification_rounds: pd.max_clarification_rounds ?? 2,
          max_questions_per_round: pd.max_questions_per_round ?? 4,
          rebuttal_rounds: pd.rebuttal_rounds ?? 1,
        }
      : null)

  const options = useMemo(() => {
    if (!caseQuery.data || !revision.data || !caps || !providers.data)
      return null
    return evaluateRunOptions({
      caseDetail: caseQuery.data,
      dossier: revision.data.dossier,
      capabilities: caps,
      providers: providers.data,
    })
  }, [caseQuery.data, revision.data, caps, providers.data])
  // The server's default profile, if this case permits it, until one is chosen.
  const preferred = profiles.data?.find((p) => p.default)?.name as
    ProfileName | undefined
  const profile: ProfileName =
    profileChoice ??
    (preferred && options?.profiles[preferred]?.allowed
      ? preferred
      : 'single-agent')

  const openai = providers.data?.find((p) => p.name === 'openai') as
    ProviderInfo | undefined

  const config: WorkflowConfig = {
    profile,
    mode: runMode,
    research_authorised: runMode === 'research' && researchAuthorised,
    provider,
    model:
      provider === 'openai'
        ? model.trim() || openai?.default_model || null
        : null,
    consent_remote_generation: provider === 'openai' && consentGeneration,
    consent_remote_embedding: consentEmbedding,
    retrieval_mode: retrieval || null,
    lexical_fallback: lexicalFallback,
    assisted_verification: assistedVerification,
    ...(budgets ? { budgets } : {}),
    ...(policy ? { policy } : {}),
  }
  const body = { revision_id: effectiveRevision || null, config }
  const bodyKey = JSON.stringify(body)
  // One key per distinct request body: a retry of the same start reuses it, so
  // the server replays the original run instead of creating a second one.
  const idempotencyKey = useMemo(() => newIdempotencyKey('run'), [bodyKey]) // eslint-disable-line react-hooks/exhaustive-deps

  const problems = options
    ? configProblems(config, options, Boolean(token))
    : []

  const start = useMutation({
    mutationFn: async () => {
      if (dataMode === 'demo') {
        const demo = await import('../../mocks/demoBackend')
        demo.getDemoBackend().setNextTemplate(demoTemplate || null)
      }
      return api.startRun(caseId, body, idempotencyKey)
    },
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: ['runs'] })
      void queryClient.invalidateQueries({ queryKey: ['overview'] })
      void queryClient.invalidateQueries({ queryKey: ['case', caseId] })
      navigate(`/runs/${result.data.id}`, {
        state: { replayed: result.replayed || !result.created },
      })
    },
  })

  if (
    caseQuery.isPending ||
    capabilities.isPending ||
    providers.isPending ||
    profiles.isPending
  )
    return <Loading label="Loading run configuration…" />
  const loadError =
    caseQuery.error ?? capabilities.error ?? providers.error ?? profiles.error
  if (loadError)
    return <ErrorState error={loadError} context="Configuration unavailable" />
  const c = caseQuery.data!

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow={c.title}
        title="Configure run"
        description="Options come from the server's profiles, providers and capabilities. The server re-checks every permission when the run starts; nothing chosen here can widen access."
      />
      <Notice tone="neutral">{caps?.disclaimer}</Notice>

      <Section title="Case and revision">
        <div className="flex flex-wrap items-end gap-4">
          <Field label="Revision" htmlFor="revision">
            <select
              id="revision"
              className="field-input w-80"
              value={effectiveRevision}
              onChange={(event) => setRevisionId(event.target.value)}
            >
              {(revisions.data ?? [])
                .slice()
                .sort((a, b) => b.number - a.number)
                .map((r) => (
                  <option key={r.id} value={r.id}>
                    Revision {r.number}
                    {r.id === c.current_revision_id ? ' (current)' : ''} —{' '}
                    {r.evidence_count} evidence, as of{' '}
                    {formatDate(r.as_of_date)}
                  </option>
                ))}
            </select>
          </Field>
          <div className="flex items-center gap-2 pb-1.5 text-sm">
            <ClassificationBadge value={c.classification} />
            <span className="text-muted">
              Research use: {humanise(c.research_use)}
            </span>
          </div>
        </div>
        {c.classification === 'real' && (
          <Notice tone="warning" className="mt-3">
            Real case: only single-agent assistance with the local mock provider
            is permitted, and no outcome recommendation is produced.
          </Notice>
        )}
      </Section>

      {!options ? (
        revision.isError ? (
          <ErrorState error={revision.error} />
        ) : (
          <Loading />
        )
      ) : (
        <>
          {!options.execution.allowed && (
            <Notice tone="danger" role="alert">
              {options.execution.reason}
            </Notice>
          )}
          <Section
            title="Workflow profile"
            description="Longer workflows are not assumed to be more accurate."
          >
            <fieldset>
              <legend className="sr-only">Workflow profile</legend>
              <div className="grid gap-3 md:grid-cols-3">
                {(profiles.data as WorkflowProfile[]).map((p) => {
                  const name = p.name as ProfileName
                  const option = options.profiles[name] ?? {
                    allowed: true,
                    reason: null,
                  }
                  const selected = profile === name
                  return (
                    <label
                      key={p.name}
                      className={cx(
                        'flex cursor-pointer flex-col gap-1 rounded-md border p-3 text-sm',
                        selected
                          ? 'border-navy bg-info-soft/50'
                          : 'border-rule',
                        !option.allowed && 'cursor-not-allowed opacity-70',
                      )}
                    >
                      <span className="flex items-center gap-2">
                        <input
                          type="radio"
                          name="profile"
                          value={p.name}
                          className="accent-navy"
                          checked={selected}
                          disabled={!option.allowed}
                          onChange={() => setProfile(name)}
                        />
                        <span className="font-semibold">
                          {PROFILE_LABELS[p.name] ?? p.name}
                        </span>
                        {p.default && <Badge>Server default</Badge>}
                      </span>
                      <span className="text-muted">{p.description}</span>
                      <span className="text-xs text-subtle">
                        Stages: {p.stages.map(humanise).join(' → ')}
                      </span>
                      <Reason option={option} />
                    </label>
                  )
                })}
              </div>
            </fieldset>
          </Section>

          <Section title="Operating mode">
            <fieldset className="space-y-3">
              <legend className="sr-only">Operating mode</legend>
              <label className="flex items-start gap-2 text-sm">
                <input
                  type="radio"
                  name="mode"
                  className="mt-0.5 accent-navy"
                  checked={runMode === 'assistance'}
                  onChange={() => setRunMode('assistance')}
                />
                <span>
                  <span className="font-medium">Neutral assistance</span>{' '}
                  (default)
                  <span className="block text-xs text-muted">
                    Organises evidence, authorities and competing submissions.
                    No simulated finding is produced.
                  </span>
                </span>
              </label>
              <label
                className={cx(
                  'flex items-start gap-2 text-sm',
                  !options.research.allowed && 'opacity-70',
                )}
              >
                <input
                  type="radio"
                  name="mode"
                  className="mt-0.5 accent-navy"
                  checked={runMode === 'research'}
                  disabled={!options.research.allowed}
                  onChange={() => setRunMode('research')}
                />
                <span>
                  <span className="font-medium">Research mode</span>
                  <span className="block text-xs text-muted">
                    Fictional or authorised offline benchmark cases only. A
                    simulated finding may be recorded, and is withheld while
                    material questions remain unresolved.
                  </span>
                  <Reason option={options.research} />
                </span>
              </label>
              {runMode === 'research' && (
                <div className="ml-6">
                  <Checkbox
                    id="research-authorised"
                    checked={researchAuthorised}
                    onChange={setResearchAuthorised}
                    label="I confirm this run is authorised research on fictional or benchmark material"
                    description="Required for every research run. Simulated findings are research artefacts, never decisions."
                  />
                </div>
              )}
            </fieldset>
          </Section>

          <Section title="Provider and consent">
            <fieldset className="space-y-3">
              <legend className="sr-only">Generation provider</legend>
              <label className="flex items-start gap-2 text-sm">
                <input
                  type="radio"
                  name="provider"
                  className="mt-0.5 accent-navy"
                  checked={provider === 'mock'}
                  onChange={() => setProvider('mock')}
                />
                <span>
                  <span className="font-medium">Mock provider (offline)</span>
                  <span className="block text-xs text-muted">
                    Deterministic structured outputs; no model is called and
                    there is no charge.
                  </span>
                </span>
              </label>
              <label
                className={cx(
                  'flex items-start gap-2 text-sm',
                  !options.providers.openai.allowed && 'opacity-70',
                )}
              >
                <input
                  type="radio"
                  name="provider"
                  className="mt-0.5 accent-navy"
                  checked={provider === 'openai'}
                  disabled={!options.providers.openai.allowed}
                  onChange={() => setProvider('openai')}
                />
                <span>
                  <span className="font-medium">OpenAI (remote, paid)</span>
                  <span className="block text-xs text-muted">
                    {openai?.note ?? 'Remote generation.'} Keys stay on the
                    server.
                  </span>
                  <Reason option={options.providers.openai} />
                </span>
              </label>
              {provider === 'openai' && (
                <div className="ml-6 space-y-3">
                  <Field
                    label="Model"
                    htmlFor="model"
                    hint={`Leave blank for the server default (${openai?.default_model ?? 'unset'}).`}
                  >
                    <input
                      id="model"
                      className="field-input w-72"
                      value={model}
                      maxLength={100}
                      onChange={(event) => setModel(event.target.value)}
                      aria-describedby="model-hint"
                    />
                  </Field>
                  <Checkbox
                    id="consent-generation"
                    checked={consentGeneration}
                    onChange={setConsentGeneration}
                    label="I consent to sending this fictional public dossier to the remote generation provider"
                    description="Requests may be charged. Cancelling does not reverse charges already incurred."
                  />
                  {!token && (
                    <Notice tone="warning">
                      Remote execution needs the server execution token. Enter
                      it in Settings; it is kept in this tab's memory only.
                    </Notice>
                  )}
                </div>
              )}
            </fieldset>
          </Section>

          <Section title="Retrieval">
            <div className="flex flex-wrap items-end gap-4">
              <Field
                label="Retrieval mode"
                htmlFor="retrieval"
                hint="Lexical search runs locally. Semantic and hybrid search need a built embedding index."
              >
                <select
                  id="retrieval"
                  className="field-input w-64"
                  value={retrieval}
                  onChange={(event) =>
                    setRetrieval(event.target.value as RetrievalMode | '')
                  }
                  aria-describedby="retrieval-hint"
                >
                  <option value="">Server default</option>
                  <option value="lexical">Lexical</option>
                  <option value="semantic">Semantic</option>
                  <option value="hybrid">Hybrid</option>
                </select>
              </Field>
            </div>
            <div className="mt-3 space-y-3">
              <Checkbox
                id="lexical-fallback"
                checked={lexicalFallback}
                onChange={setLexicalFallback}
                label="Fall back to lexical search when the semantic index is unavailable"
                description="The fallback is recorded as a limitation in the report."
              />
              <Checkbox
                id="consent-embedding"
                checked={consentEmbedding}
                onChange={setConsentEmbedding}
                disabled={!options.remoteEmbedding.allowed}
                label="I consent to remote embedding of queries for this run"
                description={
                  options.remoteEmbedding.allowed
                    ? 'Separate from generation consent. Queries are sent to the embedding provider.'
                    : (options.remoteEmbedding.reason ?? undefined)
                }
              />
            </div>
          </Section>

          {budgets && policy && (
            <Disclosure summary="Budgets and deliberation limits">
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                <NumberField
                  id="b-exec"
                  label="Maximum agent executions"
                  value={budgets.max_agent_executions}
                  min={1}
                  max={serverMax.max_agent_executions ?? 60}
                  onChange={(v) =>
                    setBudgets({ ...budgets, max_agent_executions: v })
                  }
                />
                <NumberField
                  id="b-conc"
                  label="Maximum concurrency"
                  value={budgets.max_concurrency}
                  min={1}
                  max={serverMax.max_concurrency ?? 6}
                  onChange={(v) =>
                    setBudgets({ ...budgets, max_concurrency: v })
                  }
                />
                <NumberField
                  id="b-tools"
                  label="Maximum tool calls"
                  value={budgets.max_tool_calls}
                  min={0}
                  max={500}
                  onChange={(v) =>
                    setBudgets({ ...budgets, max_tool_calls: v })
                  }
                />
                <NumberField
                  id="b-wall"
                  label="Wall-clock limit (seconds)"
                  value={budgets.max_wall_seconds}
                  min={1}
                  max={serverMax.max_wall_seconds ?? 7200}
                  onChange={(v) =>
                    setBudgets({ ...budgets, max_wall_seconds: v })
                  }
                />
                <NumberField
                  id="b-timeout"
                  label="Agent timeout (seconds)"
                  value={budgets.agent_timeout_seconds}
                  min={1}
                  max={600}
                  onChange={(v) =>
                    setBudgets({ ...budgets, agent_timeout_seconds: v })
                  }
                />
                <NumberField
                  id="p-rounds"
                  label="Clarification rounds"
                  value={policy.max_clarification_rounds}
                  min={0}
                  max={5}
                  onChange={(v) =>
                    setPolicy({ ...policy, max_clarification_rounds: v })
                  }
                />
                <NumberField
                  id="p-questions"
                  label="Questions per round"
                  value={policy.max_questions_per_round}
                  min={1}
                  max={8}
                  onChange={(v) =>
                    setPolicy({ ...policy, max_questions_per_round: v })
                  }
                />
                <NumberField
                  id="p-rebuttal"
                  label="Rebuttal rounds"
                  value={policy.rebuttal_rounds}
                  min={0}
                  max={2}
                  onChange={(v) => setPolicy({ ...policy, rebuttal_rounds: v })}
                />
              </div>
              <div className="mt-4">
                <Checkbox
                  id="assisted-verification"
                  checked={assistedVerification}
                  onChange={setAssistedVerification}
                  label="Add advisory model-assisted verification"
                  description="Advisory findings are labelled separately from deterministic checks."
                />
              </div>
            </Disclosure>
          )}

          {dataMode === 'demo' && (
            <Section title="Demo replay">
              <DemoTemplatePicker
                value={demoTemplate}
                onChange={setDemoTemplate}
              />
            </Section>
          )}

          <Section title="Start">
            {problems.length > 0 ? (
              <Notice
                tone="warning"
                title="The server would refuse this configuration"
              >
                <ul className="list-disc pl-5">
                  {problems.map((p) => (
                    <li key={p}>{p}</li>
                  ))}
                </ul>
              </Notice>
            ) : (
              <p className="text-sm text-muted">
                The run is queued for the background worker. Progress is shown
                live on the run page; leaving the page does not stop the run.
              </p>
            )}
            {start.isError && (
              <div className="mt-3">
                <ErrorState
                  error={start.error}
                  context="The run was not started"
                  onRetry={() => start.mutate()}
                />
                <p className="mt-1 text-xs text-muted">
                  Retrying reuses the same request key, so a run the server
                  already accepted is returned rather than started twice.
                </p>
              </div>
            )}
            <div className="mt-4 flex gap-2">
              <Button
                variant="primary"
                icon={<PlayCircle aria-hidden className="size-4" />}
                busy={start.isPending}
                disabled={problems.length > 0}
                onClick={() => start.mutate()}
              >
                Start run
              </Button>
              <Button onClick={() => navigate(`/cases/${caseId}`)}>
                Cancel
              </Button>
            </div>
          </Section>
        </>
      )}
    </div>
  )
}
