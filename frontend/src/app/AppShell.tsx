import { useQuery } from '@tanstack/react-query'
import {
  BookOpen,
  ChevronRight,
  FlaskConical,
  FolderOpen,
  Gauge,
  Menu,
  PlayCircle,
  Scale,
  Settings,
  X,
} from 'lucide-react'
import { Suspense, useEffect, useState, type ReactNode } from 'react'
import {
  Link,
  NavLink,
  Outlet,
  useLocation,
  useMatches,
  useParams,
  type Params,
} from 'react-router'
import { asApiError } from '../api/errors'
import { Badge, cx, Loading, type Tone } from '../components/ui'
import { useExecutionToken } from '../lib/token'
import { useMode } from './mode'

const NAV = [
  { to: '/', label: 'Dashboard', icon: Gauge, end: true },
  { to: '/cases', label: 'Cases', icon: FolderOpen, end: false },
  { to: '/runs', label: 'Runs', icon: PlayCircle, end: false },
  { to: '/legislation', label: 'Legal library', icon: BookOpen, end: false },
  { to: '/evaluation', label: 'Evaluation', icon: FlaskConical, end: false },
  { to: '/settings', label: 'Settings and status', icon: Settings, end: false },
]

export type Crumb = string | ((params: Params) => string)
export type RouteHandle = { crumb?: Crumb; title?: Crumb }

function resolve(crumb: Crumb, params: Params): string {
  return typeof crumb === 'function' ? crumb(params) : crumb
}

function Breadcrumbs() {
  const matches = useMatches()
  const params = useParams()
  const crumbs = matches
    .map((match) => ({
      path: match.pathname,
      crumb: (match.handle as RouteHandle | undefined)?.crumb,
    }))
    .filter((item): item is { path: string; crumb: Crumb } =>
      Boolean(item.crumb),
    )
  const title = [...matches]
    .reverse()
    .map((match) => (match.handle as RouteHandle | undefined)?.title)
    .find(Boolean)
  useEffect(() => {
    const last = crumbs.at(-1)
    const label = title
      ? resolve(title, params)
      : last
        ? resolve(last.crumb, params)
        : 'Dashboard'
    document.title = `${label} · JUDGE`
  }, [crumbs, title, params])
  if (crumbs.length <= 1) return null
  return (
    <nav aria-label="Breadcrumb" className="mb-4">
      <ol className="flex flex-wrap items-center gap-1 text-sm text-muted">
        {crumbs.map((item, index) => {
          const last = index === crumbs.length - 1
          return (
            <li key={item.path} className="flex items-center gap-1">
              {index > 0 && <ChevronRight aria-hidden className="size-3.5" />}
              {last ? (
                <span aria-current="page" className="font-medium text-ink">
                  {resolve(item.crumb, params)}
                </span>
              ) : (
                <Link to={item.path} className="hover:text-ink hover:underline">
                  {resolve(item.crumb, params)}
                </Link>
              )}
            </li>
          )
        })}
      </ol>
    </nav>
  )
}

const OVERALL: Record<string, { label: string; tone: Tone }> = {
  operational: { label: 'Operational', tone: 'success' },
  degraded: { label: 'Degraded', tone: 'warning' },
  unavailable: { label: 'Unavailable', tone: 'danger' },
}

/** Header status: from the composite status endpoint, never from liveness alone. */
export function SystemIndicator() {
  const { api, mode } = useMode()
  const status = useQuery({
    queryKey: ['system-status'],
    queryFn: ({ signal }) => api.systemStatus(signal),
    refetchInterval: 30_000,
    retry: false,
  })
  let label = 'Checking status'
  let tone: Tone = 'neutral'
  if (status.isError) {
    const kind = asApiError(status.error).kind
    label =
      kind === 'network' || kind === 'timeout'
        ? 'API unreachable'
        : 'Unavailable'
    tone = 'danger'
  } else if (status.data) {
    const meta = OVERALL[status.data.status]
    label = meta?.label ?? status.data.status
    tone = meta?.tone ?? 'neutral'
  }
  return (
    <Link
      to="/settings"
      className="rounded focus-visible:outline-offset-1"
      aria-label={`System status: ${label}${mode === 'demo' ? ' (recorded demo status)' : ''}. Open settings and status.`}
    >
      <span role="status">
        <Badge tone={tone}>System: {label}</Badge>
      </span>
    </Link>
  )
}

function ModeBadge() {
  const { mode } = useMode()
  const token = useExecutionToken()
  return (
    <div className="flex items-center gap-2">
      {mode === 'demo' ? (
        <Badge tone="warning">Demo Mode</Badge>
      ) : (
        <Badge tone="info">Connected</Badge>
      )}
      {mode === 'connected' && token && (
        <Badge title="An execution token is held in memory for this tab.">
          Token in memory
        </Badge>
      )}
    </div>
  )
}

function DemoBanner() {
  return (
    <div
      role="note"
      className="border-b border-warn/30 bg-warn-soft px-4 py-2 text-sm text-ink"
    >
      <strong>Demo Mode.</strong> Recorded outputs from the offline mock
      provider and the local Queensland corpus, replayed in this browser. Not a
      live model, and nothing is sent to the backend.{' '}
      <Link to="/settings" className="font-medium text-accent underline">
        Switch mode
      </Link>
    </div>
  )
}

function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <nav aria-label="Primary" className="flex flex-1 flex-col gap-1 p-3">
      {NAV.map(({ to, label, icon: Icon, end }) => (
        <NavLink
          key={to}
          to={to}
          end={end}
          onClick={onNavigate}
          className={({ isActive }) =>
            cx(
              'flex items-center gap-2.5 rounded-md px-3 py-2 text-sm font-medium',
              isActive
                ? 'bg-white/12 text-white'
                : 'text-slate-300 hover:bg-white/6 hover:text-white',
            )
          }
        >
          <Icon aria-hidden className="size-4" />
          {label}
        </NavLink>
      ))}
    </nav>
  )
}

function Brand() {
  return (
    <Link to="/" className="flex items-center gap-2.5 px-5 py-4 text-white">
      <Scale aria-hidden className="size-5" />
      <span>
        <span className="block text-base font-semibold tracking-wide">
          JUDGE
        </span>
        <span className="block text-xs text-slate-300">
          Courtroom research workspace
        </span>
      </span>
    </Link>
  )
}

export function AppShell({ children }: { children?: ReactNode }) {
  const { mode } = useMode()
  const location = useLocation()
  // The menu belongs to the page it was opened on, so navigating closes it.
  const [menuPath, setMenuPath] = useState<string | null>(null)
  const menuOpen = menuPath === location.pathname
  const setMenuOpen = (open: boolean) =>
    setMenuPath(open ? location.pathname : null)

  return (
    <div className="flex min-h-screen">
      <a href="#main" className="skip-link">
        Skip to main content
      </a>
      <aside className="hidden w-60 shrink-0 flex-col bg-navy lg:flex">
        <Brand />
        <Sidebar />
        <p className="px-5 pb-4 text-xs leading-relaxed text-slate-400">
          Research prototype. Decisions remain with judicial officers.
        </p>
      </aside>

      {menuOpen && (
        <div className="fixed inset-0 z-40 lg:hidden" role="presentation">
          <div
            className="absolute inset-0 bg-ink/40"
            onClick={() => setMenuOpen(false)}
          />
          <div
            id="mobile-nav"
            className="relative flex h-full w-64 flex-col bg-navy"
          >
            <div className="flex items-center justify-between">
              <Brand />
              <button
                type="button"
                onClick={() => setMenuOpen(false)}
                className="mr-3 rounded p-1.5 text-slate-200 hover:bg-white/10"
                aria-label="Close navigation"
              >
                <X aria-hidden className="size-5" />
              </button>
            </div>
            <Sidebar onNavigate={() => setMenuOpen(false)} />
          </div>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        {mode === 'demo' && <DemoBanner />}
        <header className="flex items-center justify-between gap-3 border-b border-rule bg-panel px-4 py-2.5 sm:px-6">
          <button
            type="button"
            className="rounded p-1.5 text-ink hover:bg-sunken lg:hidden"
            aria-label="Open navigation"
            aria-expanded={menuOpen}
            aria-controls="mobile-nav"
            onClick={() => setMenuOpen(true)}
          >
            <Menu aria-hidden className="size-5" />
          </button>
          <span className="hidden text-sm text-muted sm:block">
            Queensland legislation research · human review required
          </span>
          <div className="ml-auto flex items-center gap-2">
            <ModeBadge />
            <SystemIndicator />
          </div>
        </header>
        <main
          id="main"
          tabIndex={-1}
          className="flex-1 px-4 py-6 sm:px-6 lg:px-8"
        >
          <div className="mx-auto max-w-[96rem]">
            <Breadcrumbs />
            <Suspense fallback={<Loading />}>{children ?? <Outlet />}</Suspense>
          </div>
        </main>
      </div>
    </div>
  )
}
