import { Plus, Trash2 } from 'lucide-react'
import {
  useFieldArray,
  type FieldError,
  type UseFormReturn,
} from 'react-hook-form'
import type { CaseClassification } from '../../api/types'
import { Button, describedBy, Field } from '../../components/ui'
import { humanise } from '../../lib/format'
import {
  emptyEvidence,
  EVIDENCE_KINDS,
  LIMITS,
  type DossierForm,
} from './dossierForm'

type Props = {
  form: UseFormReturn<DossierForm>
  classification: CaseClassification
  disabled?: boolean
}

function err(error: unknown): string | undefined {
  return (error as FieldError | undefined)?.message
}

function Group({
  title,
  description,
  count,
  max,
  onAdd,
  addLabel,
  disabled,
  children,
}: {
  title: string
  description?: string
  count: number
  max: number
  onAdd(): void
  addLabel: string
  disabled?: boolean
  children: React.ReactNode
}) {
  return (
    <fieldset className="space-y-3 rounded-lg border border-rule bg-panel p-4">
      <legend className="px-1 text-sm font-semibold text-ink">
        {title}{' '}
        <span className="font-normal text-muted">
          ({count} of {max})
        </span>
      </legend>
      {description && <p className="text-xs text-muted">{description}</p>}
      {children}
      <Button
        size="sm"
        onClick={onAdd}
        disabled={disabled || count >= max}
        icon={<Plus aria-hidden className="size-3.5" />}
      >
        {addLabel}
      </Button>
    </fieldset>
  )
}

export function DossierEditor({ form, classification, disabled }: Props) {
  const {
    register,
    control,
    formState: { errors },
    getValues,
  } = form
  const charges = useFieldArray({ control, name: 'charges' })
  const evidence = useFieldArray({ control, name: 'evidence' })
  const disputes = useFieldArray({ control, name: 'disputed_claims' })
  const questions = useFieldArray({ control, name: 'legal_questions' })

  const input = 'field-input'
  const inputProps = (id: string, error?: unknown, hint?: unknown) => ({
    id,
    className: input,
    disabled,
    'aria-invalid': error ? true : undefined,
    'aria-describedby': describedBy(id, hint, error),
  })

  return (
    <div className="space-y-5">
      <fieldset className="grid gap-4 rounded-lg border border-rule bg-panel p-4 md:grid-cols-2">
        <legend className="px-1 text-sm font-semibold text-ink">Dossier</legend>
        <Field
          label="Dossier reference"
          htmlFor="dossier-ref"
          required
          hint="A short reference stored with the dossier, such as fictional-riverside."
          error={err(errors.case_id)}
        >
          <input
            {...register('case_id')}
            {...inputProps('dossier-ref', errors.case_id, true)}
          />
        </Field>
        <Field
          label="Legal as-of date"
          htmlFor="as-of"
          hint="The date the alleged conduct is assessed against. Historical retrieval needs evidence of the version in force on that date."
          error={err(errors.as_of_date)}
        >
          <input
            type="date"
            {...register('as_of_date')}
            {...inputProps('as-of', errors.as_of_date, true)}
          />
        </Field>
        <div className="space-y-2 md:col-span-2">
          <p className="text-sm text-muted">
            Kind:{' '}
            <strong className="text-ink">{humanise(classification)}</strong>{' '}
            (taken from the case classification)
          </p>
          {classification === 'fictional' && (
            <label className="flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                className="mt-0.5 size-4 accent-navy"
                disabled={disabled}
                {...register('public_research')}
              />
              <span>
                <span className="font-medium">Public research dossier</span>
                <span className="block text-xs text-muted">
                  Marks the content as public fictional material. Remote
                  processing still needs server permission and separate consent.
                </span>
              </span>
            </label>
          )}
          {classification === 'offline-benchmark' && (
            <label className="flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                className="mt-0.5 size-4 accent-navy"
                disabled={disabled}
                {...register('benchmark_authorised')}
              />
              <span>
                <span className="font-medium">Benchmark authorised</span>
                <span className="block text-xs text-muted">
                  Records that this benchmark dossier is authorised for offline
                  research. The server does not treat this label as proof.
                </span>
              </span>
            </label>
          )}
          {classification === 'real' && (
            <p className="rounded-md border border-warn/30 bg-warn-soft px-3 py-2 text-xs text-ink">
              Real cases stay local: single-agent assistance with the mock
              provider only, and never outcome recommendations.
            </p>
          )}
        </div>
      </fieldset>

      <Group
        title="Alleged charges"
        count={charges.fields.length}
        max={LIMITS.charges}
        addLabel="Add charge"
        disabled={disabled}
        onAdd={() =>
          charges.append({
            id: `C-${charges.fields.length + 1}`,
            allegation: '',
            act: '',
            section: '',
            schedule: '',
          })
        }
      >
        {charges.fields.map((field, index) => {
          const e = errors.charges?.[index]
          const id = (name: string) => `charge-${index}-${name}`
          return (
            <div
              key={field.id}
              className="grid gap-3 rounded-md border border-rule p-3 md:grid-cols-6"
            >
              <Field label="ID" htmlFor={id('id')} error={err(e?.id)}>
                <input
                  {...register(`charges.${index}.id`)}
                  {...inputProps(id('id'), e?.id)}
                />
              </Field>
              <Field
                label="Allegation"
                htmlFor={id('allegation')}
                error={err(e?.allegation)}
                className="md:col-span-5"
              >
                <input
                  {...register(`charges.${index}.allegation`)}
                  {...inputProps(id('allegation'), e?.allegation)}
                />
              </Field>
              <Field
                label="Act"
                htmlFor={id('act')}
                error={err(e?.act)}
                className="md:col-span-3"
              >
                <input
                  {...register(`charges.${index}.act`)}
                  {...inputProps(id('act'), e?.act)}
                  placeholder="Criminal Code Act 1899"
                />
              </Field>
              <Field
                label="Section"
                htmlFor={id('section')}
                error={err(e?.section)}
              >
                <input
                  {...register(`charges.${index}.section`)}
                  {...inputProps(id('section'), e?.section)}
                />
              </Field>
              <Field
                label="Schedule"
                htmlFor={id('schedule')}
                error={err(e?.schedule)}
              >
                <input
                  {...register(`charges.${index}.schedule`)}
                  {...inputProps(id('schedule'), e?.schedule)}
                />
              </Field>
              <div className="flex items-end">
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={disabled}
                  onClick={() => charges.remove(index)}
                  icon={<Trash2 aria-hidden className="size-3.5" />}
                  aria-label={`Remove charge ${index + 1}`}
                >
                  Remove
                </Button>
              </div>
            </div>
          )
        })}
      </Group>

      <Group
        title="Evidence"
        description={`Each excerpt is at most ${LIMITS.text} characters. Evidence is supplied material, not a finding.`}
        count={evidence.fields.length}
        max={LIMITS.evidence}
        addLabel="Add evidence"
        disabled={disabled}
        onAdd={() => evidence.append(emptyEvidence(getValues('evidence')))}
      >
        {evidence.fields.map((field, index) => {
          const e = errors.evidence?.[index]
          const id = (name: string) => `evidence-${index}-${name}`
          return (
            <div
              key={field.id}
              className="grid gap-3 rounded-md border border-rule p-3 md:grid-cols-6"
            >
              <Field label="ID" htmlFor={id('id')} error={err(e?.id)}>
                <input
                  {...register(`evidence.${index}.id`)}
                  {...inputProps(id('id'), e?.id)}
                />
              </Field>
              <Field label="Kind" htmlFor={id('kind')} error={err(e?.kind)}>
                <select
                  {...register(`evidence.${index}.kind`)}
                  {...inputProps(id('kind'), e?.kind)}
                >
                  {EVIDENCE_KINDS.map((kind) => (
                    <option key={kind} value={kind}>
                      {humanise(kind)}
                    </option>
                  ))}
                </select>
              </Field>
              <Field
                label="Label"
                htmlFor={id('label')}
                error={err(e?.label)}
                className="md:col-span-2"
              >
                <input
                  {...register(`evidence.${index}.label`)}
                  {...inputProps(id('label'), e?.label)}
                />
              </Field>
              <Field
                label="Source date"
                htmlFor={id('date')}
                error={err(e?.source_date)}
                className="md:col-span-2"
              >
                <input
                  type="date"
                  {...register(`evidence.${index}.source_date`)}
                  {...inputProps(id('date'), e?.source_date)}
                />
              </Field>
              <Field
                label="Source"
                htmlFor={id('source')}
                error={err(e?.source)}
                className="md:col-span-6"
              >
                <input
                  {...register(`evidence.${index}.source`)}
                  {...inputProps(id('source'), e?.source)}
                />
              </Field>
              <Field
                label="Excerpt"
                htmlFor={id('excerpt')}
                error={err(e?.excerpt)}
                className="md:col-span-6"
              >
                <textarea
                  rows={3}
                  maxLength={LIMITS.text}
                  {...register(`evidence.${index}.excerpt`)}
                  {...inputProps(id('excerpt'), e?.excerpt)}
                />
              </Field>
              <div className="md:col-span-6">
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={disabled}
                  onClick={() => evidence.remove(index)}
                  icon={<Trash2 aria-hidden className="size-3.5" />}
                  aria-label={`Remove evidence ${index + 1}`}
                >
                  Remove
                </Button>
              </div>
            </div>
          )
        })}
      </Group>

      <Group
        title="Disputed claims"
        description="List the evidence IDs that support and contradict each issue, separated by commas."
        count={disputes.fields.length}
        max={LIMITS.disputes}
        addLabel="Add disputed claim"
        disabled={disabled}
        onAdd={() =>
          disputes.append({ issue: '', supporting: '', contradicting: '' })
        }
      >
        {disputes.fields.map((field, index) => {
          const e = errors.disputed_claims?.[index]
          const id = (name: string) => `dispute-${index}-${name}`
          return (
            <div
              key={field.id}
              className="grid gap-3 rounded-md border border-rule p-3 md:grid-cols-2"
            >
              <Field
                label="Issue"
                htmlFor={id('issue')}
                error={err(e?.issue)}
                className="md:col-span-2"
              >
                <input
                  {...register(`disputed_claims.${index}.issue`)}
                  {...inputProps(id('issue'), e?.issue)}
                />
              </Field>
              <Field
                label="Supporting evidence"
                htmlFor={id('sup')}
                error={err(e?.supporting)}
              >
                <input
                  {...register(`disputed_claims.${index}.supporting`)}
                  {...inputProps(id('sup'), e?.supporting)}
                  placeholder="E-001, E-002"
                />
              </Field>
              <Field
                label="Contradicting evidence"
                htmlFor={id('con')}
                error={err(e?.contradicting)}
              >
                <input
                  {...register(`disputed_claims.${index}.contradicting`)}
                  {...inputProps(id('con'), e?.contradicting)}
                />
              </Field>
              <div>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={disabled}
                  onClick={() => disputes.remove(index)}
                  icon={<Trash2 aria-hidden className="size-3.5" />}
                  aria-label={`Remove disputed claim ${index + 1}`}
                >
                  Remove
                </Button>
              </div>
            </div>
          )
        })}
      </Group>

      <Group
        title="Legal questions"
        count={questions.fields.length}
        max={LIMITS.questions}
        addLabel="Add question"
        disabled={disabled}
        onAdd={() => questions.append({ text: '' })}
      >
        {questions.fields.map((field, index) => {
          const e = errors.legal_questions?.[index]
          const id = `question-${index}`
          return (
            <div key={field.id} className="flex items-start gap-2">
              <Field
                label={`Question ${index + 1}`}
                htmlFor={id}
                error={err(e?.text)}
                className="flex-1"
              >
                <input
                  {...register(`legal_questions.${index}.text`)}
                  {...inputProps(id, e?.text)}
                />
              </Field>
              <Button
                size="sm"
                variant="ghost"
                className="mt-6"
                disabled={disabled}
                onClick={() => questions.remove(index)}
                aria-label={`Remove question ${index + 1}`}
                icon={<Trash2 aria-hidden className="size-3.5" />}
              />
            </div>
          )
        })}
      </Group>
    </div>
  )
}
