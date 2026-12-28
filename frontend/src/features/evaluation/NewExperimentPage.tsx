import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router'
import type { ExperimentPlan } from '../../api/endpoints'
import type { ExperimentSpec } from '../../api/types'
import { useApi, useMode } from '../../app/mode'
import {
  Button,
  Checkbox,
  ErrorState,
  Field,
  KeyValues,
  Loading,
  Notice,
  PageHeader,
  Section,
} from '../../components/ui'
import { formatNumber, humanise } from '../../lib/format'
import { DemoEvaluationNotice } from './shared'

type Split = ExperimentSpec['dataset']['split']
type Stage = ExperimentSpec['stage']
type Order = NonNullable<ExperimentSpec['order']>

const SLUG = /^[a-z0-9][a-z0-9-]{1,62}$/

/**
 * Plans an offline (mock-provider) experiment. Live experiments are prepared
 * as specification files and started from the CLI with an explicit paid
 * confirmation, so the browser never launches paid work.
 */
export default function NewExperimentPage() {
  const api = useApi()
  const { mode } = useMode()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const datasets = useQuery({
    queryKey: ['evaluation', 'datasets'],
    queryFn: ({ signal }) => api.listDatasets(signal),
  })
  const catalogue = useQuery({
    queryKey: ['evaluation', 'conditions'],
    queryFn: ({ signal }) => api.evaluationConditions(signal),
  })

  const [experimentId, setExperimentId] = useState('')
  const [name, setName] = useState('')
  const [question, setQuestion] = useState('')
  const [stage, setStage] = useState<Stage>('engineering-pilot')
  const [dataset, setDataset] = useState('')
  const [split, setSplit] = useState<Split>('development')
  const [maxCases, setMaxCases] = useState('5')
  const [conditions, setConditions] = useState<string[]>([])
  const [repetitions, setRepetitions] = useState('1')
  const [seed, setSeed] = useState('20261228')
  const [order, setOrder] = useState<Order>('randomised')
  const [plan, setPlan] = useState<ExperimentPlan | null>(null)

  const selected =
    dataset ||
    (datasets.data?.[0]
      ? `${datasets.data[0].dataset_id}@${datasets.data[0].version}`
      : '')
  const [datasetId, version] = selected.split('@')

  const spec = useMemo<ExperimentSpec | null>(() => {
    const cases = Number(maxCases)
    const reps = Number(repetitions)
    if (!datasetId || conditions.length === 0) return null
    return {
      experiment_id: experimentId,
      name,
      research_question: question,
      hypotheses: [],
      stage,
      dataset: {
        dataset_id: datasetId,
        version,
        split,
        max_cases: Number.isFinite(cases) && cases > 0 ? cases : null,
      },
      conditions,
      base: {
        provider: 'mock',
        retrieval_mode: 'lexical',
        assisted_verification: true,
      },
      repetitions: reps,
      seed: Number(seed),
      order,
      concurrency: 1,
      total_budget: { max_runs: Math.max(1, cases * conditions.length * reps) },
      notes: ['Planned in the research workspace with the mock provider.'],
    } as ExperimentSpec
  }, [
    datasetId,
    version,
    split,
    maxCases,
    conditions,
    repetitions,
    seed,
    order,
    experimentId,
    name,
    question,
    stage,
  ])

  const idError =
    experimentId && !SLUG.test(experimentId)
      ? 'Use lowercase letters, digits and hyphens (2–63 characters).'
      : undefined

  const dryRun = useMutation({
    mutationFn: (s: ExperimentSpec) => api.planExperiment(s),
    onSuccess: setPlan,
  })
  const create = useMutation({
    mutationFn: (s: ExperimentSpec) => api.createExperiment(s),
    onSuccess: async (experiment) => {
      await queryClient.invalidateQueries({
        queryKey: ['evaluation', 'experiments'],
      })
      navigate(`/evaluation/experiments/${experiment.id}`)
    },
  })

  if (datasets.isPending || catalogue.isPending)
    return <Loading label="Loading datasets and conditions…" />
  if (datasets.isError) return <ErrorState error={datasets.error} />
  if (catalogue.isError) return <ErrorState error={catalogue.error} />

  const ready = Boolean(
    spec &&
    experimentId &&
    !idError &&
    name.length >= 3 &&
    question.length >= 3,
  )
  const toggle = (id: string, on: boolean) => {
    setPlan(null)
    setConditions((c) => (on ? [...c, id] : c.filter((x) => x !== id)))
  }

  return (
    <div className="space-y-5">
      <PageHeader
        title="Plan an experiment"
        description="Offline experiments use the deterministic mock provider. A dry run validates the dataset against the corpus and lists every planned observation before anything is created."
      />
      <DemoEvaluationNotice />
      <Notice tone="info" role="note" title="Live experiments">
        Experiments with a remote provider are written as specification files
        and started from the CLI with{' '}
        <code className="mono">--confirm-paid</code> and the specification hash,
        after an offline dry run. The browser never starts paid work.
      </Notice>
      {mode === 'demo' ? null : (
        <form
          className="space-y-5"
          onSubmit={(event) => {
            event.preventDefault()
            if (spec && ready) dryRun.mutate(spec)
          }}
        >
          <Section title="Description">
            <div className="grid gap-4 md:grid-cols-2">
              <Field
                label="Experiment ID"
                htmlFor="exp-id"
                required
                error={idError}
                hint="Unique slug, e.g. pilot-ablation-2"
              >
                <input
                  id="exp-id"
                  className="field-input"
                  value={experimentId}
                  onChange={(e) => {
                    setPlan(null)
                    setExperimentId(e.target.value)
                  }}
                  aria-invalid={Boolean(idError)}
                />
              </Field>
              <Field label="Name" htmlFor="exp-name" required>
                <input
                  id="exp-name"
                  className="field-input"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              </Field>
              <Field
                label="Research question"
                htmlFor="exp-q"
                required
                className="md:col-span-2"
              >
                <textarea
                  id="exp-q"
                  rows={2}
                  className="field-input"
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                />
              </Field>
              <Field
                label="Stage"
                htmlFor="exp-stage"
                hint="Mock-provider results are engineering validation whatever the stage."
              >
                <select
                  id="exp-stage"
                  className="field-input"
                  value={stage}
                  onChange={(e) => setStage(e.target.value as Stage)}
                >
                  {(['engineering-pilot', 'pilot', 'exploratory'] as const).map(
                    (s) => (
                      <option key={s} value={s}>
                        {humanise(s)}
                      </option>
                    ),
                  )}
                </select>
              </Field>
            </div>
          </Section>

          <Section title="Cases">
            <div className="grid gap-4 md:grid-cols-3">
              <Field label="Dataset" htmlFor="exp-ds">
                <select
                  id="exp-ds"
                  className="field-input"
                  value={selected}
                  onChange={(e) => {
                    setPlan(null)
                    setDataset(e.target.value)
                  }}
                >
                  {datasets.data.map((d) => (
                    <option
                      key={`${d.dataset_id}@${d.version}`}
                      value={`${d.dataset_id}@${d.version}`}
                    >
                      {d.title} ({d.version})
                    </option>
                  ))}
                </select>
              </Field>
              <Field
                label="Split"
                htmlFor="exp-split"
                hint="The held-out test split is reserved for confirmatory work."
              >
                <select
                  id="exp-split"
                  className="field-input"
                  value={split}
                  onChange={(e) => {
                    setPlan(null)
                    setSplit(e.target.value as Split)
                  }}
                >
                  {(['development', 'validation', 'all'] as const).map((s) => (
                    <option key={s} value={s}>
                      {humanise(s)}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Maximum cases" htmlFor="exp-max">
                <input
                  id="exp-max"
                  type="number"
                  min={1}
                  max={200}
                  className="field-input"
                  value={maxCases}
                  onChange={(e) => {
                    setPlan(null)
                    setMaxCases(e.target.value)
                  }}
                />
              </Field>
            </div>
          </Section>

          <Section
            title="Conditions"
            description="Ablations change one factor of the Judge-centric profile. Mandatory safety, provenance and output checks always run."
          >
            <fieldset>
              <legend className="sr-only">Conditions</legend>
              <div className="grid gap-3 md:grid-cols-2">
                {catalogue.data.conditions.map((c) => (
                  <Checkbox
                    key={c.id}
                    id={`cond-${c.id}`}
                    label={`${c.label} (${c.kind})`}
                    description={c.description}
                    checked={conditions.includes(c.id)}
                    onChange={(on) => toggle(c.id, on)}
                  />
                ))}
              </div>
            </fieldset>
            {Object.keys(catalogue.data.not_implemented).length > 0 && (
              <details className="mt-3 text-sm">
                <summary className="cursor-pointer text-accent">
                  Ablations not implemented, and why
                </summary>
                <ul className="mt-1 list-disc pl-5 text-muted">
                  {Object.entries(catalogue.data.not_implemented).map(
                    ([k, v]) => (
                      <li key={k}>
                        <span className="mono">{k}</span>: {v}
                      </li>
                    ),
                  )}
                </ul>
              </details>
            )}
          </Section>

          <Section title="Schedule">
            <div className="grid gap-4 md:grid-cols-3">
              <Field
                label="Repetitions"
                htmlFor="exp-reps"
                hint="Mock outputs are deterministic, so repetitions mainly test the pipeline."
              >
                <input
                  id="exp-reps"
                  type="number"
                  min={1}
                  max={10}
                  className="field-input"
                  value={repetitions}
                  onChange={(e) => {
                    setPlan(null)
                    setRepetitions(e.target.value)
                  }}
                />
              </Field>
              <Field
                label="Seed"
                htmlFor="exp-seed"
                hint="Fixes the run order. It does not make model outputs identical."
              >
                <input
                  id="exp-seed"
                  type="number"
                  min={0}
                  className="field-input"
                  value={seed}
                  onChange={(e) => {
                    setPlan(null)
                    setSeed(e.target.value)
                  }}
                />
              </Field>
              <Field label="Order" htmlFor="exp-order">
                <select
                  id="exp-order"
                  className="field-input"
                  value={order}
                  onChange={(e) => {
                    setPlan(null)
                    setOrder(e.target.value as Order)
                  }}
                >
                  {(['randomised', 'case-blocked', 'as-listed'] as const).map(
                    (o) => (
                      <option key={o} value={o}>
                        {humanise(o)}
                      </option>
                    ),
                  )}
                </select>
              </Field>
            </div>
          </Section>

          <div className="flex flex-wrap gap-2">
            <Button
              type="submit"
              variant="secondary"
              disabled={!ready}
              busy={dryRun.isPending}
            >
              Dry run
            </Button>
            <Button
              variant="primary"
              disabled={!plan || plan.problems.length > 0 || !spec}
              busy={create.isPending}
              onClick={() => spec && create.mutate(spec)}
            >
              Create experiment
            </Button>
          </div>
          {!ready && (
            <p className="text-sm text-muted" role="status">
              Enter an ID, name and research question, and choose at least one
              condition.
            </p>
          )}
          {dryRun.isError && <ErrorState error={dryRun.error} />}
          {create.isError && <ErrorState error={create.error} />}
          {plan && <PlanSummary plan={plan} />}
        </form>
      )}
    </div>
  )
}

function PlanSummary({ plan }: { plan: ExperimentPlan }) {
  const byCondition = plan.observations.reduce<Record<string, number>>(
    (acc, o) => {
      acc[o.condition] = (acc[o.condition] ?? 0) + 1
      return acc
    },
    {},
  )
  return (
    <Section
      title="Dry-run plan"
      description="Nothing has been written and no workflow has run."
    >
      <div role="status" className="space-y-3">
        {plan.problems.length > 0 ? (
          <Notice tone="danger" title="The plan cannot be created">
            <ul className="list-disc pl-5">
              {plan.problems.map((p) => (
                <li key={p}>{p}</li>
              ))}
            </ul>
          </Notice>
        ) : (
          <Notice tone="neutral">The plan passed validation.</Notice>
        )}
        {plan.warnings.length > 0 && (
          <Notice tone="warning" title="Warnings">
            <ul className="list-disc pl-5">
              {plan.warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          </Notice>
        )}
        <KeyValues
          items={[
            ['Observations', formatNumber(plan.observations.length)],
            ...Object.entries(byCondition).map(
              ([k, v]) =>
                [`Condition ${k}`, formatNumber(v)] as [string, string],
            ),
            [
              'Specification SHA-256',
              <span key="sha" className="mono break-all">
                {plan.spec_sha256}
              </span>,
            ],
            [
              'Worst-case input tokens',
              formatNumber(plan.worst_case.max_input_tokens),
            ],
            [
              'Worst-case output tokens',
              formatNumber(plan.worst_case.max_output_tokens),
            ],
            [
              'Worst-case agent executions',
              formatNumber(plan.worst_case.max_agent_executions),
            ],
            [
              'Cost',
              plan.worst_case.cost.basis === 'offline-no-charge'
                ? 'No charge (offline mock provider)'
                : plan.worst_case.cost.amount === null
                  ? `Unknown — ${plan.worst_case.cost.note}`
                  : `${plan.worst_case.cost.amount} ${plan.worst_case.cost.currency ?? ''} (estimate)`,
            ],
          ]}
        />
      </div>
    </Section>
  )
}
