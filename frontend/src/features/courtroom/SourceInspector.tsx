/* eslint-disable react-refresh/only-export-components */
import { useQuery } from '@tanstack/react-query'
import { BookOpen, FileText } from 'lucide-react'
import {
  createContext,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import { Link } from 'react-router'
import type { AuthorityLocator } from '../../api/types'
import { useApi } from '../../app/mode'
import {
  CitationDetails,
  citationLabel,
  LocatorStatusBadge,
} from '../../components/legal'
import { Dialog, ErrorState, Loading, Notice } from '../../components/ui'
import { EvidenceCard } from '../cases/EvidenceWorkspace'

type Target =
  { type: 'evidence'; id: string } | { type: 'authority'; id: string }

type Inspector = {
  openEvidence(id: string): void
  openAuthority(id: string): void
  locator(id: string): AuthorityLocator | undefined
}

const InspectorContext = createContext<Inspector | null>(null)

export function useSourceInspector(): Inspector | null {
  return useContext(InspectorContext)
}

function EvidencePanel({
  caseId,
  revisionId,
  id,
}: {
  caseId: string
  revisionId: string
  id: string
}) {
  const api = useApi()
  // The exact revision the run used, never the case's current revision.
  const evidence = useQuery({
    queryKey: ['evidence', caseId, revisionId],
    queryFn: ({ signal }) => api.listEvidence(caseId, revisionId, signal),
    staleTime: Infinity,
  })
  if (evidence.isPending) return <Loading />
  if (evidence.isError) return <ErrorState error={evidence.error} />
  const record = evidence.data.find((e) => e.evidence_id === id)
  if (!record)
    return (
      <Notice tone="warning">
        {id} is not in the revision this run used. The reference does not
        resolve.
      </Notice>
    )
  return (
    <div className="space-y-2">
      <p className="text-xs text-muted">
        Shown from the revision this run used. Later edits do not change it.
      </p>
      <EvidenceCard record={record} />
    </div>
  )
}

function AuthorityPanel({
  locator,
  id,
}: {
  locator?: AuthorityLocator
  id: string
}) {
  const api = useApi()
  // Locators without an embedded citation are looked up by their exact
  // version and provision path; no URL is ever constructed here.
  const lookup = useQuery({
    queryKey: ['lookup', locator?.version_id, locator?.provision_path],
    queryFn: ({ signal }) =>
      api.lookup(
        {
          version_id: locator!.version_id,
          path: locator!.provision_path,
          top_k: 1,
        },
        signal,
      ),
    enabled: Boolean(locator && !locator.citation),
    staleTime: Infinity,
  })
  if (!locator)
    return (
      <Notice tone="warning">
        Authority {id} is not among this run's recorded locators.
      </Notice>
    )
  const citation = locator.citation ?? lookup.data?.hits?.[0]?.citation ?? null
  const passage = lookup.data?.hits?.[0]?.passage
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <LocatorStatusBadge status={locator.status} />
        <span className="mono text-xs text-subtle">{locator.id}</span>
      </div>
      <p className="text-xs text-muted">
        Reference status concerns identity only: whether the locator matched a
        provision in the cited version. It does not mean the provision supports
        the claim.
      </p>
      {citation ? (
        <CitationDetails citation={citation} />
      ) : lookup.isPending && !locator.citation ? (
        <Loading label="Looking up the cited version…" />
      ) : lookup.isError ? (
        <ErrorState error={lookup.error} context="Lookup failed" />
      ) : (
        <Notice tone="warning">
          No stored citation for version {locator.version_id}, path{' '}
          {locator.provision_path}.
        </Notice>
      )}
      {passage && (
        <blockquote className="max-h-64 overflow-y-auto border-l-2 border-rule-strong pl-3 font-serif text-sm whitespace-pre-wrap">
          {passage}
        </blockquote>
      )}
      <Link
        to={`/legislation?version=${encodeURIComponent(locator.version_id)}&path=${encodeURIComponent(locator.provision_path)}`}
        className="inline-flex items-center gap-1 text-sm font-medium text-accent hover:underline"
      >
        <BookOpen aria-hidden className="size-4" />
        Open in the legal library
      </Link>
    </div>
  )
}

export function SourceInspectorProvider({
  caseId,
  revisionId,
  locators,
  children,
}: {
  caseId: string
  revisionId: string
  locators: AuthorityLocator[]
  children: ReactNode
}) {
  const [target, setTarget] = useState<Target | null>(null)
  const byId = useMemo(
    () => new Map(locators.map((l) => [l.id, l])),
    [locators],
  )
  const value = useMemo<Inspector>(
    () => ({
      openEvidence: (id) => setTarget({ type: 'evidence', id }),
      openAuthority: (id) => setTarget({ type: 'authority', id }),
      locator: (id) => byId.get(id),
    }),
    [byId],
  )
  const locator = target?.type === 'authority' ? byId.get(target.id) : undefined
  return (
    <InspectorContext.Provider value={value}>
      {children}
      <Dialog
        open={Boolean(target)}
        onClose={() => setTarget(null)}
        wide
        title={
          target?.type === 'evidence'
            ? `Evidence ${target.id}`
            : locator?.citation
              ? citationLabel(locator.citation)
              : `Authority ${target?.id ?? ''}`
        }
      >
        {target?.type === 'evidence' && (
          <EvidencePanel
            caseId={caseId}
            revisionId={revisionId}
            id={target.id}
          />
        )}
        {target?.type === 'authority' && (
          <AuthorityPanel locator={locator} id={target.id} />
        )}
      </Dialog>
    </InspectorContext.Provider>
  )
}

/** A clickable evidence or authority identifier. */
export function SourceChip({
  kind,
  id,
}: {
  kind: 'evidence' | 'authority'
  id: string
}) {
  const inspector = useSourceInspector()
  const locator = kind === 'authority' ? inspector?.locator(id) : undefined
  const label =
    kind === 'authority'
      ? locator?.citation
        ? citationLabel(locator.citation)
        : locator
          ? locator.provision_path
          : id.slice(0, 10)
      : id
  const Icon = kind === 'evidence' ? FileText : BookOpen
  const classes =
    'inline-flex items-center gap-1 rounded border border-rule bg-sunken px-1.5 py-0.5 text-xs text-ink'
  if (!inspector) return <span className={classes}>{label}</span>
  return (
    <button
      type="button"
      className={`${classes} hover:border-accent hover:text-accent`}
      onClick={() =>
        kind === 'evidence'
          ? inspector.openEvidence(id)
          : inspector.openAuthority(id)
      }
      aria-label={`Inspect ${kind} ${label}`}
    >
      <Icon aria-hidden className="size-3" />
      {label}
    </button>
  )
}

export function SourceChips({
  kind,
  ids,
  label,
}: {
  kind: 'evidence' | 'authority'
  ids: readonly string[] | undefined
  label: string
}) {
  if (!ids?.length) return null
  return (
    <div className="flex flex-wrap items-center gap-1">
      <span className="text-xs text-muted">{label}:</span>
      {ids.map((id) => (
        <SourceChip key={id} kind={kind} id={id} />
      ))}
    </div>
  )
}
