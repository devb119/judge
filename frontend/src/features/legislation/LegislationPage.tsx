import { useMutation, useQuery } from '@tanstack/react-query'
import { Search } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router'
import type {
  LookupRequest,
  RankedPassage,
  SearchRequest,
  SearchResponse,
} from '../../api/types'
import { useApi } from '../../app/mode'
import {
  CitationDetails,
  citationLabel,
  SourceLink,
  validityText,
} from '../../components/legal'
import {
  Badge,
  Button,
  Checkbox,
  cx,
  Disclosure,
  EmptyState,
  ErrorState,
  Field,
  KeyValues,
  Loading,
  Notice,
  PageHeader,
  Section,
  TabPanel,
  Tabs,
} from '../../components/ui'
import { formatDate, formatNumber, humanise } from '../../lib/format'

const PROVISION_PAGE = 60

function Hit({ hit }: { hit: RankedPassage }) {
  const c = hit.citation
  return (
    <li className="rounded-md border border-rule p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="font-semibold">{citationLabel(c)}</p>
          <p className="text-xs text-muted">
            {c.heading ?? c.section_heading ?? ''} ·{' '}
            {validityText(c.effective_from, c.effective_to)} · version{' '}
            <span className="mono">
              {c.official_version_id ?? c.version_id.slice(0, 12)}
            </span>
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge>Rank {hit.rank}</Badge>
          <Badge>{humanise(hit.strategy)}</Badge>
          {c.provision_status !== 'present' && (
            <Badge tone="warning">{humanise(c.provision_status)}</Badge>
          )}
          {hit.truncated && <Badge tone="warning">Truncated</Badge>}
        </div>
      </div>
      {hit.hierarchy && (
        <p className="mt-1 text-xs text-subtle">{hit.hierarchy}</p>
      )}
      <blockquote className="mt-2 max-h-56 overflow-y-auto border-l-2 border-rule-strong pl-3 font-serif text-sm whitespace-pre-wrap">
        {hit.passage}
      </blockquote>
      <div className="mt-2 flex flex-wrap items-center gap-3 text-sm">
        <SourceLink href={c.citation_url}>Official text</SourceLink>
        <Disclosure summary="Citation details" className="w-full">
          <CitationDetails citation={c} />
        </Disclosure>
      </div>
    </li>
  )
}

function Results({ result }: { result: SearchResponse }) {
  const hits = result.hits ?? []
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-sm text-muted">
        <span role="status">{hits.length} passages</span>
        <span>
          · requested {humanise(result.requested_mode)}, ran{' '}
          {humanise(result.actual_mode)}
        </span>
        {result.ambiguous && <Badge tone="warning">Ambiguous reference</Badge>}
      </div>
      {result.requested_mode !== result.actual_mode && (
        <Notice tone="warning">
          The search ran in {result.actual_mode} mode instead of{' '}
          {result.requested_mode}.
        </Notice>
      )}
      {(result.coverage ?? []).length > 0 && (
        <Notice tone="warning" title="Coverage">
          <ul className="list-disc pl-5">
            {(result.coverage ?? []).map((c, i) => (
              <li key={i}>{c.message}</li>
            ))}
          </ul>
        </Notice>
      )}
      {(result.warnings ?? []).length > 0 && (
        <ul className="list-disc pl-5 text-sm text-warn">
          {(result.warnings ?? []).map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}
      {hits.length === 0 ? (
        <EmptyState title="No passages found">
          The corpus holds three Queensland Acts. A missing result is not
          evidence that no law applies.
        </EmptyState>
      ) : (
        <ol className="space-y-3">
          {hits.map((hit) => (
            <Hit
              key={`${hit.citation.version_id}:${hit.citation.provision_path}:${hit.rank}`}
              hit={hit}
            />
          ))}
        </ol>
      )}
    </div>
  )
}

function Browse({ initialDocument }: { initialDocument?: string }) {
  const api = useApi()
  const documents = useQuery({
    queryKey: ['legislation'],
    queryFn: ({ signal }) => api.listDocuments(signal),
    staleTime: 300_000,
  })
  const [documentId, setDocumentId] = useState(initialDocument ?? '')
  const [versionId, setVersionId] = useState('')
  const [offset, setOffset] = useState(0)
  const docId = documentId || documents.data?.items[0]?.id || ''
  const versions = useQuery({
    queryKey: ['versions', docId],
    queryFn: ({ signal }) => api.listVersions(docId, signal),
    enabled: Boolean(docId),
    staleTime: 300_000,
  })
  const verId = versionId || versions.data?.items[0]?.id || ''
  const version = versions.data?.items.find((v) => v.id === verId)
  const provisions = useQuery({
    queryKey: ['provisions', docId, verId, offset],
    queryFn: ({ signal }) =>
      api.listProvisions(docId, verId, offset, PROVISION_PAGE, signal),
    enabled: Boolean(docId && verId),
    staleTime: Infinity,
  })

  if (documents.isPending) return <Loading />
  if (documents.isError) return <ErrorState error={documents.error} />
  if (documents.data.items.length === 0)
    return (
      <EmptyState title="No legislation ingested">
        Run the ingestion CLI on the server to download the approved Queensland
        Acts.
      </EmptyState>
    )
  return (
    <div className="grid gap-5 lg:grid-cols-[18rem_1fr]">
      <div className="space-y-4">
        <ul className="space-y-1" aria-label="Acts">
          {documents.data.items.map((doc) => (
            <li key={doc.id}>
              <button
                type="button"
                aria-current={doc.id === docId ? 'true' : undefined}
                onClick={() => {
                  setDocumentId(doc.id)
                  setVersionId('')
                  setOffset(0)
                }}
                className={cx(
                  'w-full rounded-md border px-3 py-2 text-left text-sm',
                  doc.id === docId
                    ? 'border-navy bg-info-soft/50'
                    : 'border-rule hover:bg-sunken',
                )}
              >
                <span className="font-medium">{doc.title}</span>
                <span className="block text-xs text-muted">
                  {doc.official_id} · {humanise(doc.document_type)}
                </span>
              </button>
            </li>
          ))}
        </ul>
        {versions.data && (
          <Field label="Version" htmlFor="version">
            <select
              id="version"
              className="field-input"
              value={verId}
              onChange={(event) => {
                setVersionId(event.target.value)
                setOffset(0)
              }}
            >
              {versions.data.items.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.official_version_id ?? v.id.slice(0, 8)} —{' '}
                  {validityText(v.effective_from, v.effective_to)}
                </option>
              ))}
            </select>
          </Field>
        )}
        {version && (
          <KeyValues
            className="text-xs"
            items={[
              [
                'Validity',
                validityText(version.effective_from, version.effective_to),
              ],
              ['Downloaded', formatDate(version.downloaded_on)],
              ['Status', humanise(version.status)],
              [
                'Source',
                <SourceLink key="s" href={version.citation_url}>
                  Official source
                </SourceLink>,
              ],
              ['Attribution', version.attribution],
              [
                'Licence',
                <SourceLink key="l" href={version.licence_url}>
                  {version.copyright ?? 'Licence'}
                </SourceLink>,
              ],
            ]}
          />
        )}
        {version && version.warnings.length > 0 && (
          <Notice tone="warning" title="Ingestion warnings">
            <ul className="list-disc pl-5">
              {version.warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          </Notice>
        )}
      </div>
      <div className="min-w-0">
        {provisions.isPending ? (
          <Loading label="Loading provisions…" />
        ) : provisions.isError ? (
          <ErrorState error={provisions.error} />
        ) : (
          <>
            <ol className="space-y-2">
              {provisions.data.items.map((p) => (
                <li
                  key={p.path}
                  className="rounded-md border border-rule bg-panel p-3"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold">
                      {humanise(p.kind)} {p.number ?? ''}{' '}
                      {p.heading ? `— ${p.heading}` : ''}
                    </span>
                    {p.status !== 'present' && (
                      <Badge tone="warning">{humanise(p.status)}</Badge>
                    )}
                    <span className="mono text-xs text-subtle">{p.path}</span>
                  </div>
                  {p.text && (
                    <p className="mt-1 font-serif text-sm whitespace-pre-wrap">
                      {p.text}
                    </p>
                  )}
                </li>
              ))}
            </ol>
            <div className="mt-3 flex items-center justify-between text-sm text-muted">
              <span>
                Provisions {offset + 1}–{offset + provisions.data.items.length}
              </span>
              <div className="flex gap-2">
                <Button
                  size="sm"
                  disabled={offset === 0}
                  onClick={() =>
                    setOffset(Math.max(0, offset - PROVISION_PAGE))
                  }
                >
                  Previous
                </Button>
                <Button
                  size="sm"
                  disabled={provisions.data.next_offset === null}
                  onClick={() =>
                    setOffset(provisions.data.next_offset ?? offset)
                  }
                >
                  Next
                </Button>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  )
}

function SearchPanel({ remoteAllowed }: { remoteAllowed: boolean }) {
  const api = useApi()
  const [query, setQuery] = useState('')
  const [mode, setMode] =
    useState<NonNullable<SearchRequest['mode']>>('lexical')
  const [asOf, setAsOf] = useState('')
  const [topK, setTopK] = useState(5)
  const [allowRemote, setAllowRemote] = useState(false)
  const search = useMutation({
    mutationFn: (body: SearchRequest) => api.search(body),
  })
  return (
    <div className="space-y-4">
      <form
        role="search"
        className="flex flex-wrap items-end gap-3"
        onSubmit={(event) => {
          event.preventDefault()
          if (!query.trim()) return
          search.mutate({
            query: query.trim(),
            mode,
            top_k: topK,
            as_of_date: asOf || null,
            allow_remote: mode !== 'lexical' && allowRemote,
          })
        }}
      >
        <Field
          label="Search the corpus"
          htmlFor="search-q"
          className="min-w-64 flex-1"
        >
          <input
            id="search-q"
            className="field-input"
            value={query}
            maxLength={500}
            onChange={(e) => setQuery(e.target.value)}
          />
        </Field>
        <Field label="Mode" htmlFor="search-mode">
          <select
            id="search-mode"
            className="field-input"
            value={mode}
            onChange={(e) => setMode(e.target.value as typeof mode)}
          >
            <option value="lexical">Lexical (local)</option>
            <option value="semantic">Semantic</option>
            <option value="hybrid">Hybrid</option>
          </select>
        </Field>
        <Field label="In force on" htmlFor="search-date">
          <input
            id="search-date"
            type="date"
            className="field-input"
            value={asOf}
            onChange={(e) => setAsOf(e.target.value)}
          />
        </Field>
        <Field label="Results" htmlFor="search-k">
          <input
            id="search-k"
            type="number"
            min={1}
            max={20}
            className="field-input w-20"
            value={topK}
            onChange={(e) =>
              setTopK(Math.min(20, Math.max(1, Number(e.target.value) || 5)))
            }
          />
        </Field>
        <Button
          type="submit"
          variant="primary"
          busy={search.isPending}
          icon={<Search aria-hidden className="size-4" />}
        >
          Search
        </Button>
      </form>
      {mode !== 'lexical' && (
        <Checkbox
          id="allow-remote"
          checked={allowRemote}
          onChange={setAllowRemote}
          disabled={!remoteAllowed}
          label="Allow remote embedding of this query"
          description={
            remoteAllowed
              ? 'The query text is sent to the embedding provider. Leave unticked to use only local indexes.'
              : 'Remote embedding is disabled on this server; semantic search uses local indexes only, if built.'
          }
        />
      )}
      {search.isError && (
        <ErrorState error={search.error} context="Search failed" />
      )}
      {search.data && <Results result={search.data} />}
    </div>
  )
}

function LookupPanel({
  initial,
}: {
  initial: { version?: string; path?: string }
}) {
  const api = useApi()
  const [act, setAct] = useState('Criminal Code Act 1899')
  const [section, setSection] = useState('')
  const [schedule, setSchedule] = useState('')
  const [asOf, setAsOf] = useState('')
  const lookup = useMutation({
    mutationFn: (body: LookupRequest) => api.lookup(body),
  })
  const { mutate } = lookup
  useEffect(() => {
    if (initial.version && initial.path)
      mutate({ version_id: initial.version, path: initial.path, top_k: 1 })
  }, [initial.version, initial.path, mutate])
  return (
    <div className="space-y-4">
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(event) => {
          event.preventDefault()
          lookup.mutate({
            act: act.trim() || null,
            section: section.trim() || null,
            schedule: schedule.trim() || null,
            as_of_date: asOf || null,
            top_k: 3,
          })
        }}
      >
        <Field label="Act" htmlFor="lookup-act" className="min-w-64">
          <input
            id="lookup-act"
            className="field-input"
            value={act}
            onChange={(e) => setAct(e.target.value)}
          />
        </Field>
        <Field label="Section" htmlFor="lookup-section">
          <input
            id="lookup-section"
            className="field-input w-28"
            value={section}
            onChange={(e) => setSection(e.target.value)}
          />
        </Field>
        <Field label="Schedule" htmlFor="lookup-schedule">
          <input
            id="lookup-schedule"
            className="field-input w-24"
            value={schedule}
            onChange={(e) => setSchedule(e.target.value)}
          />
        </Field>
        <Field label="In force on" htmlFor="lookup-date">
          <input
            id="lookup-date"
            type="date"
            className="field-input"
            value={asOf}
            onChange={(e) => setAsOf(e.target.value)}
          />
        </Field>
        <Button type="submit" variant="primary" busy={lookup.isPending}>
          Look up
        </Button>
      </form>
      <p className="text-xs text-muted">
        The Criminal Code is Schedule 1 to the Criminal Code Act 1899: enter
        schedule 1 for Code sections.
      </p>
      {lookup.isError && (
        <ErrorState error={lookup.error} context="Lookup failed" />
      )}
      {lookup.data && <Results result={lookup.data} />}
    </div>
  )
}

export default function LegislationPage() {
  const api = useApi()
  const [params, setParams] = useSearchParams()
  const initialVersion = params.get('version') ?? undefined
  const initialPath = params.get('path') ?? undefined
  const tab = params.get('tab') ?? (initialVersion ? 'lookup' : 'browse')
  const status = useQuery({
    queryKey: ['retrieval-status'],
    queryFn: ({ signal }) => api.retrievalStatus(signal),
    staleTime: 60_000,
  })
  const capabilities = useQuery({
    queryKey: ['capabilities'],
    queryFn: ({ signal }) => api.capabilities(signal),
    staleTime: 60_000,
  })
  const remoteAllowed = Boolean(
    (capabilities.data?.permissions as Record<string, boolean> | undefined)
      ?.remote_embedding,
  )
  return (
    <div className="space-y-5">
      <PageHeader
        title="Legal library"
        description="Versioned Queensland legislation stored locally from the official source, with validity dates kept separate from download dates."
      />
      <Notice tone="neutral">
        {capabilities.data?.corpus_note ??
          'The corpus covers a small set of Queensland Acts. It has no case law or precedent coverage.'}
      </Notice>
      {status.data && (
        <p className="text-sm text-muted">
          {formatNumber(status.data.documents)} Acts ·{' '}
          {formatNumber(status.data.corpus_versions)} versions ·{' '}
          {formatNumber(status.data.chunks)} retrieval chunks (
          {status.data.strategy}) ·{' '}
          {status.data.embedding_spaces.length
            ? `${status.data.embedding_spaces.length} embedding index(es)`
            : 'no embedding index built; lexical search only'}
        </p>
      )}
      {status.isError && (
        <ErrorState
          error={status.error}
          context="Retrieval status unavailable"
        />
      )}
      <Tabs
        label="Library sections"
        value={tab}
        onChange={(id) => setParams({ tab: id }, { replace: true })}
        tabs={[
          { id: 'browse', label: 'Browse' },
          { id: 'search', label: 'Search' },
          { id: 'lookup', label: 'Look up a provision' },
        ]}
      />
      <TabPanel id="browse" active={tab === 'browse'}>
        <Section>
          <Browse />
        </Section>
      </TabPanel>
      <TabPanel id="search" active={tab === 'search'}>
        <Section>
          <SearchPanel remoteAllowed={remoteAllowed} />
        </Section>
      </TabPanel>
      <TabPanel id="lookup" active={tab === 'lookup'}>
        <Section>
          <LookupPanel
            initial={{ version: initialVersion, path: initialPath }}
          />
        </Section>
      </TabPanel>
    </div>
  )
}
