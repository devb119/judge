import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { FilePlus2, Search } from 'lucide-react'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import type { CaseSummary } from '../../api/types'
import { useApi } from '../../app/mode'
import {
  Button,
  EmptyState,
  ErrorState,
  LinkButton,
  Loading,
  PageHeader,
  Section,
  Table,
  td,
  th,
} from '../../components/ui'
import { formatDateTime, humanise, plural } from '../../lib/format'
import { CaseStatusBadge, ClassificationBadge } from './shared'

const PAGE = 25

function CaseRows({ items }: { items: CaseSummary[] }) {
  return (
    <Table caption="Cases">
      <thead>
        <tr>
          <th className={th}>Title</th>
          <th className={th}>Classification</th>
          <th className={th}>Research use</th>
          <th className={th}>Status</th>
          <th className={th}>Revisions</th>
          <th className={th}>Runs</th>
          <th className={th}>Updated</th>
        </tr>
      </thead>
      <tbody>
        {items.map((c) => (
          <tr key={c.id} className="hover:bg-sunken/60">
            <td className={td}>
              <Link
                to={`/cases/${c.id}`}
                className="font-medium text-accent hover:underline"
              >
                {c.title}
              </Link>
            </td>
            <td className={td}>
              <ClassificationBadge value={c.classification} />
            </td>
            <td className={`${td} text-muted`}>{humanise(c.research_use)}</td>
            <td className={td}>
              <CaseStatusBadge status={c.status} />
            </td>
            <td className={`${td} tabular-nums`}>{c.revision_count}</td>
            <td className={`${td} tabular-nums`}>{c.run_count}</td>
            <td className={`${td} whitespace-nowrap text-muted`}>
              {formatDateTime(c.updated_at)}
            </td>
          </tr>
        ))}
      </tbody>
    </Table>
  )
}

export default function CasesPage() {
  const api = useApi()
  const [params, setParams] = useSearchParams()
  const status = params.get('status') ?? 'active'
  const classification = params.get('classification') ?? ''
  const q = params.get('q') ?? ''
  const offset = Number(params.get('offset') ?? 0) || 0
  const [draft, setDraft] = useState(q)

  const update = (changes: Record<string, string>) => {
    const next = new URLSearchParams(params)
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value)
      else next.delete(key)
    }
    if (!('offset' in changes)) next.delete('offset')
    setParams(next, { replace: true })
  }

  const query = useQuery({
    queryKey: ['cases', { status, classification, q, offset }],
    queryFn: ({ signal }) =>
      api.listCases(
        {
          status:
            status === 'all' ? undefined : (status as 'active' | 'archived'),
          classification: (classification || undefined) as
            CaseSummary['classification'] | undefined,
          q: q || undefined,
          limit: PAGE,
          offset,
        },
        signal,
      ),
    placeholderData: keepPreviousData,
  })

  return (
    <div className="space-y-5">
      <PageHeader
        title="Cases"
        description="Each case holds immutable dossier revisions. Edits create new revisions; earlier revisions and runs stay unchanged."
        actions={
          <LinkButton
            to="/cases/new"
            variant="primary"
            icon={<FilePlus2 aria-hidden className="size-4" />}
          >
            New case
          </LinkButton>
        }
      />
      <Section>
        <form
          role="search"
          className="mb-4 flex flex-wrap items-end gap-3"
          onSubmit={(event) => {
            event.preventDefault()
            update({ q: draft.trim() })
          }}
        >
          <div className="flex flex-col gap-1">
            <label htmlFor="case-q" className="text-sm font-medium">
              Search titles
            </label>
            <div className="flex gap-2">
              <input
                id="case-q"
                className="field-input w-64"
                value={draft}
                maxLength={100}
                onChange={(event) => setDraft(event.target.value)}
              />
              <Button
                type="submit"
                icon={<Search aria-hidden className="size-4" />}
              >
                Search
              </Button>
            </div>
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor="case-status" className="text-sm font-medium">
              Status
            </label>
            <select
              id="case-status"
              className="field-input"
              value={status}
              onChange={(event) => update({ status: event.target.value })}
            >
              <option value="active">Active</option>
              <option value="archived">Archived</option>
              <option value="all">All</option>
            </select>
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor="case-class" className="text-sm font-medium">
              Classification
            </label>
            <select
              id="case-class"
              className="field-input"
              value={classification}
              onChange={(event) =>
                update({ classification: event.target.value })
              }
            >
              <option value="">All</option>
              <option value="fictional">Fictional</option>
              <option value="offline-benchmark">Offline benchmark</option>
              <option value="real">Real</option>
            </select>
          </div>
        </form>

        {query.isPending ? (
          <Loading label="Loading cases…" />
        ) : query.isError ? (
          <ErrorState
            error={query.error}
            onRetry={() => void query.refetch()}
          />
        ) : query.data.items.length === 0 ? (
          <EmptyState
            title={
              q || classification || status !== 'active'
                ? 'No matching cases'
                : 'No cases yet'
            }
            action={
              <LinkButton to="/cases/new" variant="primary">
                Create a case
              </LinkButton>
            }
          >
            Create a case manually, import a dossier JSON file or start from a
            fictional sample.
          </EmptyState>
        ) : (
          <>
            <CaseRows items={query.data.items} />
            <div className="mt-3 flex items-center justify-between text-sm text-muted">
              <span role="status">
                {plural(query.data.total, 'case')}
                {query.data.total > PAGE &&
                  ` · showing ${offset + 1}–${Math.min(offset + PAGE, query.data.total)}`}
              </span>
              <div className="flex gap-2">
                <Button
                  size="sm"
                  disabled={offset === 0}
                  onClick={() =>
                    update({ offset: String(Math.max(0, offset - PAGE)) })
                  }
                >
                  Previous
                </Button>
                <Button
                  size="sm"
                  disabled={offset + PAGE >= query.data.total}
                  onClick={() => update({ offset: String(offset + PAGE) })}
                >
                  Next
                </Button>
              </div>
            </div>
          </>
        )}
      </Section>
    </div>
  )
}
