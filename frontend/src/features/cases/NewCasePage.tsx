import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FileUp } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useForm, useWatch } from 'react-hook-form'
import { useNavigate } from 'react-router'
import { z } from 'zod'
import type {
  CaseClassification,
  EvidenceMetadata,
  ResearchUse,
} from '../../api/types'
import { useApi } from '../../app/mode'
import { UnsavedChanges } from '../../components/UnsavedChanges'
import {
  Button,
  describedBy,
  ErrorState,
  Field,
  Notice,
  PageHeader,
  Section,
} from '../../components/ui'
import { humanise } from '../../lib/format'
import samplesRaw from '../../mocks/fixtures/samples.json?raw'
import { DossierEditor } from './DossierEditor'
import {
  dossierFormSchema,
  dossierToForm,
  emptyDossier,
  formToRevision,
  LIMITS,
  parseImportedDossier,
  type DossierForm,
} from './dossierForm'

const SAMPLES = JSON.parse(samplesRaw) as Record<
  string,
  Parameters<typeof dossierToForm>[0]
>

/** Fallback only; the server's /config/capabilities list wins when loaded. */
const RESEARCH_USES: Record<CaseClassification, ResearchUse[]> = {
  fictional: ['local-research', 'public-research'],
  'offline-benchmark': ['restricted', 'authorised-benchmark'],
  real: ['restricted'],
}

const metaSchema = z.object({
  title: z.string().trim().min(1, 'A title is required.').max(LIMITS.title),
  description: z.string().trim().max(LIMITS.description),
  classification: z.enum(['fictional', 'offline-benchmark', 'real']),
  research_use: z.enum([
    'restricted',
    'local-research',
    'public-research',
    'authorised-benchmark',
  ]),
})
type MetaForm = z.input<typeof metaSchema>

const MAX_IMPORT_BYTES = 1_048_576

export default function NewCasePage() {
  const api = useApi()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const fileRef = useRef<HTMLInputElement>(null)
  const [importError, setImportError] = useState<string | null>(null)
  const [importNote, setImportNote] = useState<string | null>(null)
  const [metadata, setMetadata] = useState<Record<string, EvidenceMetadata>>({})

  const capabilities = useQuery({
    queryKey: ['capabilities'],
    queryFn: ({ signal }) => api.capabilities(signal),
    staleTime: 60_000,
  })

  const meta = useForm<MetaForm>({
    resolver: zodResolver(metaSchema),
    defaultValues: {
      title: '',
      description: '',
      classification: 'fictional',
      research_use: 'local-research',
    },
  })
  const dossier = useForm<DossierForm>({
    resolver: zodResolver(dossierFormSchema),
    defaultValues: emptyDossier(),
  })
  const classification = useWatch({
    control: meta.control,
    name: 'classification',
  })
  const serverUses = capabilities.data?.research_uses as
    Record<string, ResearchUse[]> | undefined
  const uses = serverUses?.[classification] ?? RESEARCH_USES[classification]

  const create = useMutation({
    mutationFn: async ({ m, d }: { m: MetaForm; d: DossierForm }) =>
      api.createCase({
        title: m.title.trim(),
        description: m.description.trim(),
        classification: m.classification,
        research_use: m.research_use,
        initial_revision: {
          ...formToRevision(d, m.classification, metadata),
          summary: importNote ?? 'Initial revision',
        },
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['cases'] })
      void queryClient.invalidateQueries({ queryKey: ['overview'] })
    },
  })
  const createdId = create.data?.id
  useEffect(() => {
    // Navigate after the success render, once the unsaved-changes guard is off.
    if (createdId) navigate(`/cases/${createdId}`)
  }, [createdId, navigate])

  const loadDossier = (
    value: Parameters<typeof dossierToForm>[0],
    extra: Record<string, EvidenceMetadata>,
    title: string,
    note: string,
  ) => {
    const kind = (value.kind ?? 'fictional') as CaseClassification
    meta.setValue('classification', kind, { shouldDirty: true })
    const allowed = serverUses?.[kind] ?? RESEARCH_USES[kind]
    const use: ResearchUse =
      kind === 'fictional' && value.public_research
        ? 'public-research'
        : allowed[0]
    meta.setValue('research_use', use, { shouldDirty: true })
    if (!meta.getValues('title'))
      meta.setValue('title', title, { shouldDirty: true })
    dossier.reset(dossierToForm(value, extra), { keepDefaultValues: true })
    setMetadata(extra)
    setImportNote(note)
    setImportError(null)
  }

  const onImport = async (file: File | undefined) => {
    if (!file) return
    if (file.size > MAX_IMPORT_BYTES) {
      setImportError('The file is larger than the 1 MiB request limit.')
      return
    }
    try {
      const parsed = parseImportedDossier(await file.text())
      loadDossier(
        parsed.dossier,
        parsed.metadata,
        humanise(
          String(parsed.dossier.case_id ?? file.name.replace(/\.json$/i, '')),
        ),
        `Imported from ${file.name}`,
      )
    } catch (error) {
      setImportError(error instanceof Error ? error.message : 'Import failed.')
    } finally {
      if (fileRef.current) fileRef.current.value = ''
    }
  }

  const submit = meta.handleSubmit((m) =>
    dossier.handleSubmit((d) => create.mutate({ m, d }))(),
  )
  const dirty =
    (meta.formState.isDirty || dossier.formState.isDirty) && !create.isSuccess
  const err = meta.formState.errors

  return (
    <div className="space-y-5">
      <PageHeader
        title="New case"
        description="The server computes the dossier fingerprint and stores the dossier as revision 1. Nothing is sent to a model when a case is created."
      />
      <UnsavedChanges
        when={dirty}
        message="The new case has not been created."
      />

      <Section
        title="Start from"
        description="Load a fictional sample or import a dossier JSON file, then review it before creating the case."
      >
        <div className="flex flex-wrap items-end gap-3">
          <div className="flex flex-col gap-1">
            <label htmlFor="sample" className="text-sm font-medium">
              Fictional sample
            </label>
            <select
              id="sample"
              className="field-input w-72"
              defaultValue=""
              onChange={(event) => {
                const name = event.target.value
                if (!name) return
                const sample = SAMPLES[name]
                loadDossier(
                  sample,
                  {},
                  humanise(
                    String(sample.case_id ?? name).replace(/^fictional-/, ''),
                  ),
                  `Loaded from fictional sample ${name}`,
                )
              }}
            >
              <option value="">Choose a sample…</option>
              {Object.keys(SAMPLES).map((name) => (
                <option key={name} value={name}>
                  {humanise(name.replace(/\.json$/, ''))} (
                  {String(SAMPLES[name].case_id)})
                </option>
              ))}
            </select>
          </div>
          <div>
            <input
              ref={fileRef}
              id="import-file"
              type="file"
              accept="application/json,.json"
              className="sr-only"
              onChange={(event) => void onImport(event.target.files?.[0])}
            />
            <Button
              icon={<FileUp aria-hidden className="size-4" />}
              onClick={() => fileRef.current?.click()}
            >
              Import dossier JSON
            </Button>
          </div>
        </div>
        {importError && (
          <Notice tone="danger" role="alert" className="mt-3">
            {importError}
          </Notice>
        )}
        {importNote && !importError && (
          <p role="status" className="mt-3 text-sm text-muted">
            {importNote}. Review every field before creating the case.
          </p>
        )}
      </Section>

      <form onSubmit={submit} noValidate className="space-y-5">
        <Section title="Case details">
          <div className="grid gap-4 md:grid-cols-2">
            <Field
              label="Title"
              htmlFor="title"
              required
              error={err.title?.message}
            >
              <input
                id="title"
                className="field-input"
                {...meta.register('title')}
                aria-invalid={err.title ? true : undefined}
                aria-describedby={describedBy('title', false, err.title)}
              />
            </Field>
            <Field
              label="Classification"
              htmlFor="classification"
              hint="Controls which profiles, modes and providers the server permits."
            >
              <select
                id="classification"
                className="field-input"
                {...meta.register('classification', {
                  onChange: (event) => {
                    const kind = event.target.value as CaseClassification
                    meta.setValue(
                      'research_use',
                      (serverUses?.[kind] ?? RESEARCH_USES[kind])[0],
                    )
                  },
                })}
                aria-describedby="classification-hint"
              >
                <option value="fictional">Fictional</option>
                <option value="offline-benchmark">Offline benchmark</option>
                <option value="real">Real (local assistance only)</option>
              </select>
            </Field>
            <Field
              label="Description"
              htmlFor="description"
              error={err.description?.message}
              className="md:col-span-1"
            >
              <textarea
                id="description"
                rows={3}
                className="field-input"
                {...meta.register('description')}
              />
            </Field>
            <Field
              label="Research use"
              htmlFor="research-use"
              hint="Real cases are always restricted. Labels do not prove authorisation in an untrusted deployment."
            >
              <select
                id="research-use"
                className="field-input"
                {...meta.register('research_use')}
                aria-describedby="research-use-hint"
              >
                {uses.map((use) => (
                  <option key={use} value={use}>
                    {humanise(use)}
                  </option>
                ))}
              </select>
            </Field>
          </div>
          {classification === 'real' && (
            <Notice tone="warning" className="mt-4">
              Keep real case material on this machine. Real cases can only use
              single-agent assistance with the mock provider and never receive
              outcome recommendations.
            </Notice>
          )}
        </Section>

        <DossierEditor form={dossier} classification={classification} />

        {create.isError && (
          <ErrorState error={create.error} context="The case was not created" />
        )}
        {(Object.keys(err).length > 0 ||
          Object.keys(dossier.formState.errors).length > 0) && (
          <Notice tone="danger" role="alert">
            Some fields need attention. Errors are shown next to each field.
          </Notice>
        )}
        <div className="flex gap-2">
          <Button type="submit" variant="primary" busy={create.isPending}>
            Create case
          </Button>
          <Button onClick={() => navigate('/cases')}>Cancel</Button>
        </div>
      </form>
    </div>
  )
}
