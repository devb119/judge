/**
 * In-browser Demo Mode API.
 *
 * A fetch implementation that answers the same /api/v1 routes as FastAPI,
 * with the same status codes, error codes and headers, over recorded
 * fixtures. It never contacts a server. It applies the backend's revision
 * rules (base revision, identical content, evidence identity) and its run
 * rules (idempotency, duplicates, permissions, cancellation), and serves the
 * SSE protocol (retry, id/data frames, heartbeats, `end`).
 *
 * Demo runs replay recorded mock-provider runs. They do not analyse edited
 * dossiers, and the interface labels them as replays.
 */
import type {
  CaseCreate,
  CaseDetail,
  CaseSummary,
  CaseUpdate,
  Dossier,
  EvidenceItem,
  EvidenceMetadata,
  EvidenceRecord,
  EvidenceUpsert,
  RevisionCreate,
  RevisionDetail,
  RevisionSummary,
  RunCreate,
  RunDetail,
  RunRerun,
  RunSummary,
  SearchRequest,
  SearchResponse,
  WorkflowConfig,
  WorkflowEvent,
} from '../api/types'
import { evaluateRunOptions, configProblems } from '../lib/permissions'
import {
  capturedConfig,
  capturedEvaluation,
  capturedLegislation,
  type CapturedRun,
} from './fixtures'
import { canonical, sha256Hex, uuid } from './hashing'
import { DemoState, type CaseState } from './demoState'
import {
  DEFAULT_PACE_MS,
  materialise,
  type Materialised,
  type ReplayRun,
} from './replay'

type Handler = (ctx: Ctx) => Promise<Response> | Response
type Ctx = {
  method: string
  path: string[]
  query: URLSearchParams
  headers: Headers
  body: unknown
  signal: AbortSignal | null
}

const PREFIX = '/api/v1'
const TERMINAL = new Set([
  'completed',
  'completed_with_limitations',
  'partial',
  'failed',
  'cancelled',
  'budget_exhausted',
  'interrupted',
])
const ACTIVE = new Set(['queued', 'running', 'cancellation_requested'])
const ALLOWED_USE: Record<string, string[]> = {
  fictional: ['local-research', 'public-research'],
  'offline-benchmark': ['restricted', 'authorised-benchmark'],
  real: ['restricted'],
}
const DEFAULT_USE: Record<string, string> = {
  fictional: 'local-research',
  'offline-benchmark': 'restricted',
  real: 'restricted',
}
const COMPARED = [
  'case_id',
  'public_research',
  'benchmark_authorised',
  'as_of_date',
  'charges',
  'disputed_claims',
  'legal_questions',
] as const
const EVIDENCE_ID = /^E-[A-Za-z0-9_-]{1,40}$/

export type DemoOptions = {
  now?: () => number
  pace?: number
  storage?: Storage | null
  heartbeatMs?: number
}

class HttpError extends Error {
  status: number
  body: Record<string, unknown>
  headers: Record<string, string>
  constructor(
    status: number,
    code: string,
    detail: unknown,
    extra: Record<string, unknown> = {},
    headers: Record<string, string> = {},
  ) {
    super(typeof detail === 'string' ? detail : code)
    this.status = status
    this.body = { detail, code, ...extra }
    this.headers = headers
  }
}

function json(
  data: unknown,
  status = 200,
  headers: Record<string, string> = {},
) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  })
}

function invalid(loc: string[], msg: string, type = 'value_error'): HttpError {
  return new HttpError(422, 'validation_error', [{ loc, msg, type }])
}

function rejected(message: string): HttpError {
  return new HttpError(422, 'revision_rejected', message)
}

function page<T>(items: T[], query: URLSearchParams, max = 100) {
  const limit = Math.min(Number(query.get('limit') ?? 50) || 50, max)
  const offset = Number(query.get('offset') ?? 0) || 0
  return {
    items: items.slice(offset, offset + limit),
    total: items.length,
    limit,
    offset,
  }
}

function validateDossier(
  value: unknown,
  loc: string[] = ['body', 'dossier'],
): Dossier {
  if (typeof value !== 'object' || value === null) {
    throw invalid(loc, 'Input should be a valid dictionary', 'dict_type')
  }
  const d = value as Dossier
  const errors: { loc: string[]; msg: string; type: string }[] = []
  const req = (
    cond: boolean,
    path: string[],
    msg: string,
    type = 'value_error',
  ) => {
    if (!cond) errors.push({ loc: [...loc, ...path], msg, type })
  }
  req(
    typeof d.case_id === 'string' && d.case_id.length > 0,
    ['case_id'],
    'Field required',
    'missing',
  )
  req(
    ['fictional', 'offline-benchmark', 'real'].includes(d.kind),
    ['kind'],
    'Invalid value.',
    'literal_error',
  )
  const evidence = d.evidence ?? []
  const charges = d.charges ?? []
  const disputes = d.disputed_claims ?? []
  const questions = d.legal_questions ?? []
  req(
    evidence.length <= 18,
    ['evidence'],
    'List should have at most 18 items',
    'too_long',
  )
  req(
    charges.length <= 6,
    ['charges'],
    'List should have at most 6 items',
    'too_long',
  )
  req(
    disputes.length <= 12,
    ['disputed_claims'],
    'List should have at most 12 items',
    'too_long',
  )
  req(
    questions.length <= 6,
    ['legal_questions'],
    'List should have at most 6 items',
    'too_long',
  )
  evidence.forEach((item, i) => {
    req(
      EVIDENCE_ID.test(item.id ?? ''),
      ['evidence', String(i), 'id'],
      'Invalid value.',
      'string_pattern_mismatch',
    )
    for (const field of ['label', 'source', 'excerpt'] as const) {
      const text = item[field] ?? ''
      req(
        text.length >= 1,
        ['evidence', String(i), field],
        'String should have at least 1 character',
        'string_too_short',
      )
      req(
        text.length <= 1600,
        ['evidence', String(i), field],
        'String should have at most 1600 characters',
        'string_too_long',
      )
    }
  })
  if (errors.length) throw new HttpError(422, 'validation_error', errors)
  const ids = new Set(evidence.map((e) => e.id))
  if (
    ids.size !== evidence.length ||
    new Set(charges.map((c) => c.id)).size !== charges.length
  ) {
    throw new HttpError(422, 'validation_error', [
      {
        loc,
        msg: 'Value error, Evidence and charge IDs must be unique.',
        type: 'value_error',
      },
    ])
  }
  if (
    disputes.some((x) =>
      [...x.supporting, ...x.contradicting].some((id) => !ids.has(id)),
    )
  ) {
    throw new HttpError(422, 'validation_error', [
      {
        loc,
        msg: 'Value error, A disputed claim references unsupplied evidence.',
        type: 'value_error',
      },
    ])
  }
  return d
}

/** The dossier as the backend stores it: model defaults filled in. */
function normaliseDossier(dossier: Dossier): Dossier {
  return {
    case_id: dossier.case_id,
    kind: dossier.kind,
    public_research: Boolean(dossier.public_research),
    benchmark_authorised: Boolean(dossier.benchmark_authorised),
    as_of_date: dossier.as_of_date ?? null,
    charges: (dossier.charges ?? []).map((c) => ({
      id: c.id,
      allegation: c.allegation,
      act: c.act ?? null,
      section: c.section ?? null,
      schedule: c.schedule ?? null,
    })),
    evidence: (dossier.evidence ?? []).map((e) => ({
      id: e.id,
      kind: e.kind,
      label: e.label,
      source: e.source,
      excerpt: e.excerpt,
    })),
    disputed_claims: (dossier.disputed_claims ?? []).map((d) => ({
      issue: d.issue,
      supporting: [...d.supporting],
      contradicting: [...d.contradicting],
    })),
    legal_questions: [...(dossier.legal_questions ?? [])],
  }
}

function normaliseMetadata(value: EvidenceMetadata): EvidenceMetadata {
  return {
    source_date: value?.source_date ?? null,
    provenance: { ...(value?.provenance ?? {}) },
  }
}

function compatibility(detail: CaseDetail, dossier: Dossier) {
  if (dossier.kind !== detail.classification) {
    throw rejected(
      `The dossier kind '${dossier.kind}' does not match the case classification '${detail.classification}'.`,
    )
  }
  if (dossier.public_research && detail.research_use !== 'public-research') {
    throw rejected(
      "A public-research dossier needs a case with research use 'public-research'.",
    )
  }
  if (
    dossier.benchmark_authorised &&
    detail.research_use !== 'authorised-benchmark'
  ) {
    throw rejected(
      "An authorised benchmark dossier needs a case with research use 'authorised-benchmark'.",
    )
  }
}

function summaryOf(revision: RevisionDetail): RevisionSummary {
  const {
    dossier: _dossier,
    charges: _charges,
    disputed_claims: _disputes,
    legal_questions: _questions,
    evidence_metadata: _metadata,
    ...rest
  } = revision
  void _dossier
  void _charges
  void _disputes
  void _questions
  void _metadata
  return rest
}

function caseSummary(detail: CaseDetail): CaseSummary {
  const {
    description: _description,
    jurisdiction: _jurisdiction,
    current_revision: _current,
    ...rest
  } = detail
  void _description
  void _jurisdiction
  void _current
  return rest
}

function runSummary(detail: RunDetail): RunSummary {
  return {
    id: detail.id,
    case_id: detail.case_id,
    revision_id: detail.revision_id,
    revision_number: detail.revision_number,
    rerun_of: detail.rerun_of,
    status: detail.status,
    stage: detail.stage,
    profile: detail.profile,
    mode: detail.mode,
    provider: detail.provider,
    model: detail.model,
    retrieval_mode: detail.retrieval_mode,
    termination_reason: detail.termination_reason,
    agent_executions: detail.agent_executions,
    tool_calls: detail.tool_calls,
    input_tokens: detail.input_tokens,
    output_tokens: detail.output_tokens,
    estimated_input_tokens: detail.estimated_input_tokens,
    estimated_output_tokens: detail.estimated_output_tokens,
    estimated_cost_usd: detail.estimated_cost_usd,
    cost_basis: detail.cost_basis,
    created_at: detail.created_at,
    started_at: detail.started_at,
    finished_at: detail.finished_at,
  }
}

export class DemoBackend {
  readonly state: DemoState
  private readonly now: () => number
  private readonly pace: number
  private readonly heartbeatMs: number

  constructor(options: DemoOptions = {}) {
    this.state = new DemoState(
      options.storage === undefined ? undefined : options.storage,
    )
    this.now = options.now ?? (() => Date.now())
    this.pace = options.pace ?? DEFAULT_PACE_MS
    this.heartbeatMs = options.heartbeatMs ?? 15_000
  }

  fetch = async (
    input: RequestInfo | URL,
    init: RequestInit = {},
  ): Promise<Response> => {
    const url = new URL(
      typeof input === 'string' ? input : input.toString(),
      'http://demo.local',
    )
    const method = (init.method ?? 'GET').toUpperCase()
    if (init.signal?.aborted) throw new DOMException('Aborted', 'AbortError')
    let body: unknown
    if (typeof init.body === 'string' && init.body) {
      try {
        body = JSON.parse(init.body)
      } catch {
        return json(
          {
            detail: [
              { loc: ['body'], msg: 'JSON decode error', type: 'json_invalid' },
            ],
            code: 'validation_error',
          },
          422,
        )
      }
    }
    if (!url.pathname.startsWith(PREFIX)) {
      return json({ detail: 'Not Found', code: 'not_found' }, 404)
    }
    const path = url.pathname
      .slice(PREFIX.length)
      .split('/')
      .filter(Boolean)
      .map(decodeURIComponent)
    const ctx: Ctx = {
      method,
      path,
      query: url.searchParams,
      headers: new Headers(init.headers),
      body,
      signal: init.signal ?? null,
    }
    try {
      return await this.route(ctx)
    } catch (error) {
      if (error instanceof HttpError)
        return json(error.body, error.status, error.headers)
      throw error
    }
  }

  private route(ctx: Ctx): Promise<Response> | Response {
    const [a, b, c, d, e] = ctx.path
    const m = ctx.method
    const table: [boolean, Handler][] = [
      [m === 'GET' && a === 'health' && !b, () => json({ status: 'ok' })],
      [m === 'GET' && a === 'ready' && !b, () => json({ status: 'ready' })],
      [m === 'GET' && a === 'info' && !b, () => json(capturedConfig.info)],
      [
        m === 'GET' && a === 'system' && b === 'status',
        () => json(capturedConfig.system_status),
      ],
      [m === 'GET' && a === 'overview', () => this.overview()],
      [
        m === 'GET' && a === 'config' && b === 'workflow-profiles',
        () => json(capturedConfig.profiles),
      ],
      [
        m === 'GET' && a === 'config' && b === 'providers',
        () => json(capturedConfig.providers),
      ],
      [
        m === 'GET' && a === 'config' && b === 'capabilities',
        () => json(capturedConfig.capabilities),
      ],
      [a === 'cases' && !b && m === 'GET', (x) => this.listCases(x)],
      [a === 'cases' && !b && m === 'POST', (x) => this.createCase(x)],
      [
        a === 'cases' && !!b && !c && m === 'GET',
        () => json(this.caseDetail(b)),
      ],
      [
        a === 'cases' && !!b && !c && m === 'PATCH',
        (x) => this.updateCase(b, x),
      ],
      [
        a === 'cases' && !!b && !c && m === 'DELETE',
        (x) => this.deleteCase(b, x),
      ],
      [
        a === 'cases' && c === 'archive' && m === 'POST',
        () => this.archive(b, true),
      ],
      [
        a === 'cases' && c === 'restore' && m === 'POST',
        () => this.archive(b, false),
      ],
      [
        a === 'cases' && c === 'revisions' && !d && m === 'GET',
        () => json(this.caseState(b).revisions.map(summaryOf).reverse()),
      ],
      [
        a === 'cases' && c === 'revisions' && !d && m === 'POST',
        (x) => this.createRevision(b, x.body as RevisionCreate, 'api'),
      ],
      [
        a === 'cases' && c === 'revisions' && !!d && !e && m === 'GET',
        () => json(this.revision(b, d)),
      ],
      [
        a === 'cases' && c === 'revisions' && e === 'evidence' && m === 'GET',
        (x) => this.evidence(b, d, x.path[5]),
      ],
      [
        a === 'cases' && c === 'evidence' && !d && m === 'POST',
        (x) => this.upsertEvidence(b, x.body as EvidenceUpsert, null),
      ],
      [
        a === 'cases' && c === 'evidence' && !!d && !e && m === 'PUT',
        (x) => this.upsertEvidence(b, x.body as EvidenceUpsert, d),
      ],
      [
        a === 'cases' && c === 'evidence' && e === 'remove' && m === 'POST',
        (x) =>
          this.removeEvidence(
            b,
            d,
            x.body as { base_revision_id: string; summary?: string },
          ),
      ],
      [
        a === 'cases' && c === 'runs' && m === 'POST',
        (x) => this.startRun(b, x),
      ],
      [
        a === 'cases' && c === 'runs' && m === 'GET',
        (x) => this.listRuns(x, b),
      ],
      [a === 'runs' && !b && m === 'GET', (x) => this.listRuns(x)],
      [
        a === 'runs' && !!b && !c && m === 'GET',
        () => json(this.run(b).detail),
      ],
      [a === 'runs' && c === 'cancel' && m === 'POST', () => this.cancel(b)],
      [a === 'runs' && c === 'rerun' && m === 'POST', (x) => this.rerun(b, x)],
      [
        a === 'runs' && c === 'agents' && !d && m === 'GET',
        () =>
          json(
            this.run(b).agents.map(
              ({ record: _r, ...rest }) => (void _r, rest),
            ),
          ),
      ],
      [
        a === 'runs' && c === 'agents' && !!d && m === 'GET',
        () => this.agent(b, d),
      ],
      [
        a === 'runs' && c === 'submissions' && m === 'GET',
        (x) => this.submissions(b, x),
      ],
      [a === 'runs' && c === 'events' && m === 'GET', (x) => this.events(b, x)],
      [
        a === 'runs' && c === 'events.jsonl' && m === 'GET',
        () => this.eventsJsonl(b),
      ],
      [a === 'runs' && c === 'stream' && m === 'GET', (x) => this.stream(b, x)],
      [a === 'runs' && c === 'report' && m === 'GET', () => this.report(b)],
      [
        a === 'runs' && c === 'report.md' && m === 'GET',
        () => this.markdown(b),
      ],
      [a === 'runs' && c === 'bundle' && m === 'GET', () => this.bundle(b)],
      [
        a === 'legislation' && !b && m === 'GET',
        () => json(capturedLegislation.documents),
      ],
      [
        a === 'legislation' && c === 'versions' && !d && m === 'GET',
        () => this.versions(b),
      ],
      [
        a === 'legislation' && e === 'provisions' && m === 'GET',
        (x) => this.provisions(d, x),
      ],
      [
        a === 'retrieval' && b === 'search' && m === 'POST',
        (x) => this.search(x.body as SearchRequest),
      ],
      [
        a === 'retrieval' && b === 'lookup' && m === 'POST',
        (x) => this.lookup(x.body as Record<string, unknown>),
      ],
      [
        a === 'retrieval' && b === 'status' && m === 'GET',
        () => json(capturedLegislation.retrieval_status),
      ],
      [
        a === 'retrieval' && b === 'hierarchy' && m === 'POST',
        () => {
          throw new HttpError(
            503,
            'demo_unavailable',
            'Hierarchy expansion is not recorded in Demo Mode. Use Connected Mode with a corpus.',
          )
        },
      ],
      [a === 'evaluation', (x) => this.evaluation(x)],
    ]
    for (const [match, handler] of table) if (match) return handler(ctx)
    throw new HttpError(404, 'not_found', 'Not Found')
  }

  /* Evaluation: recorded, read-only. Demo Mode never plans, schedules,
     scores or exports experiments, and recorded outputs are never used as
     experimental observations. */

  private evaluation(ctx: Ctx): Response {
    const [, b, c, d, e] = ctx.path
    const ev = capturedEvaluation
    const notFound = () => {
      throw new HttpError(404, 'not_found', 'Not recorded in Demo Mode.')
    }
    if (ctx.method !== 'GET')
      throw new HttpError(
        403,
        'demo_read_only',
        b === 'comparability'
          ? 'The comparability check runs on the backend. Use Connected Mode.'
          : 'Demo Mode shows recorded evaluation data only. Planning, starting, scoring, exclusion and export need Connected Mode.',
      )
    if (b === 'datasets' && !c) return json(ev.datasets)
    if (b === 'datasets' && c && d)
      return json(
        ev.dataset_details.find((x) => x.dataset_id === c && x.version === d) ??
          notFound(),
      )
    if (b === 'conditions') return json(ev.conditions)
    if (b === 'experiments' && !c)
      return json({
        items: ev.experiments,
        total: ev.experiments.length,
        limit: Number(ctx.query.get('limit') ?? 50),
        offset: 0,
      })
    if (b === 'experiments' && c) {
      if (!ev.views[c]) notFound()
      if (!d) return json(ev.views[c])
      if (d === 'observations') return json(ev.observations[c] ?? [])
      if (d === 'results') return json(ev.results[c])
      if (d === 'annotations' && e === 'agreement') return json(ev.agreement[c])
      if (d === 'export')
        throw new HttpError(
          403,
          'demo_read_only',
          'Export bundles are built by the backend. Use Connected Mode.',
        )
    }
    return notFound()
  }

  /* Cases */

  private caseState(caseId: string): CaseState {
    const state = this.state.cases.get(caseId)
    if (!state) throw new HttpError(404, 'not_found', 'Case not found.')
    return state
  }

  private caseDetail(caseId: string): CaseDetail {
    const state = this.caseState(caseId)
    const current = state.revisions[state.revisions.length - 1]
    return {
      ...state.detail,
      run_count: this.runsFor(caseId).length,
      current_revision: current ? summaryOf(current) : null,
    }
  }

  private listCases(ctx: Ctx) {
    const q = (ctx.query.get('q') ?? '').toLowerCase()
    const status = ctx.query.get('status')
    const classification = ctx.query.get('classification')
    const items = [...this.state.cases.keys()]
      .map((id) => caseSummary(this.caseDetail(id)))
      .filter(
        (c) =>
          (!q || c.title.toLowerCase().includes(q)) &&
          (!status || c.status === status) &&
          (!classification || c.classification === classification),
      )
      .sort((x, y) => y.created_at.localeCompare(x.created_at))
    return json(page(items, ctx.query, 500))
  }

  private async createCase(ctx: Ctx) {
    const body = (ctx.body ?? {}) as CaseCreate
    if (!body.title || !body.title.trim())
      throw invalid(
        ['body', 'title'],
        'String should have at least 1 character',
        'string_too_short',
      )
    const classification = body.classification ?? 'fictional'
    const researchUse = body.research_use ?? DEFAULT_USE[classification]
    if (!ALLOWED_USE[classification].includes(researchUse)) {
      throw invalid(
        ['body'],
        `Value error, Research use '${researchUse}' is not permitted for ${classification} cases (allowed: ${ALLOWED_USE[classification].join(', ')}).`,
      )
    }
    const now = new Date(this.now()).toISOString()
    const detail: CaseDetail = {
      id: uuid(),
      title: body.title.trim(),
      description: (body.description ?? '').trim(),
      classification,
      research_use: researchUse as CaseDetail['research_use'],
      status: 'active',
      current_revision_id: null,
      revision_count: 0,
      run_count: 0,
      version: 1,
      created_at: now,
      updated_at: now,
      archived_at: null,
      jurisdiction: 'Queensland, Australia',
      current_revision: null,
    }
    const state: CaseState = { detail, revisions: [], evidence: {} }
    if (body.initial_revision) {
      validateDossier(body.initial_revision.dossier, [
        'body',
        'initial_revision',
        'dossier',
      ])
      compatibility(detail, body.initial_revision.dossier)
    }
    this.state.cases.set(detail.id, state)
    this.state.touch(detail.id)
    if (body.initial_revision) {
      await this.addRevision(
        state,
        { ...body.initial_revision, base_revision_id: null },
        'import',
      )
    }
    this.state.save()
    return json(this.caseDetail(detail.id), 201, {
      Location: `${PREFIX}/cases/${detail.id}`,
    })
  }

  private updateCase(caseId: string, ctx: Ctx) {
    const state = this.caseState(caseId)
    const body = (ctx.body ?? {}) as CaseUpdate
    if (body.version !== state.detail.version) {
      throw new HttpError(
        409,
        'version_conflict',
        'The case changed since it was read.',
        { context: { current_version: state.detail.version } },
      )
    }
    if (state.detail.status !== 'active')
      throw new HttpError(
        409,
        'case_archived',
        'Restore the case before editing it.',
        { context: {} },
      )
    if (
      body.classification &&
      body.classification !== state.detail.classification &&
      state.detail.revision_count > 0
    ) {
      throw new HttpError(
        409,
        'classification_fixed',
        'The classification is fixed once revisions exist.',
        { context: {} },
      )
    }
    const classification = body.classification ?? state.detail.classification
    const researchUse = body.research_use ?? state.detail.research_use
    if (!ALLOWED_USE[classification].includes(researchUse)) {
      throw invalid(
        ['body'],
        `Value error, Research use '${researchUse}' is not permitted for ${classification} cases.`,
      )
    }
    state.detail = {
      ...state.detail,
      title: body.title?.trim() || state.detail.title,
      description: body.description ?? state.detail.description,
      classification,
      research_use: researchUse,
      version: state.detail.version + 1,
      updated_at: new Date(this.now()).toISOString(),
    }
    this.state.touch(caseId)
    this.state.save()
    return json(this.caseDetail(caseId))
  }

  private archive(caseId: string, archive: boolean) {
    const state = this.caseState(caseId)
    if (archive && this.runsFor(caseId).some((r) => ACTIVE.has(r.status))) {
      throw new HttpError(409, 'active_runs', 'The case has active runs.', {
        context: {},
      })
    }
    const now = new Date(this.now()).toISOString()
    if (archive !== (state.detail.status === 'archived')) {
      state.detail = {
        ...state.detail,
        status: archive ? 'archived' : 'active',
        archived_at: archive ? now : null,
        version: state.detail.version + 1,
        updated_at: now,
      }
      this.state.touch(caseId)
      this.state.save()
    }
    return json(this.caseDetail(caseId))
  }

  private deleteCase(caseId: string, ctx: Ctx) {
    if (!capturedConfig.capabilities.permissions.case_deletion) {
      throw new HttpError(
        403,
        'deletion_disabled',
        'Case deletion is disabled. Archive the case.',
      )
    }
    const state = this.caseState(caseId)
    if (state.detail.status !== 'archived')
      throw new HttpError(
        409,
        'not_archived',
        'Archive the case before deleting it.',
        { context: {} },
      )
    if (state.detail.classification !== 'fictional')
      throw new HttpError(
        409,
        'not_eligible',
        'Only fictional development cases can be deleted.',
        { context: {} },
      )
    const runs = this.runsFor(caseId)
    if (runs.length && ctx.query.get('delete_runs') !== 'true') {
      throw new HttpError(
        409,
        'runs_exist',
        'The case has workflow runs. Deleting it would delete their research results; confirm with delete_runs=true.',
        { context: { runs: runs.length } },
      )
    }
    const revisions = state.detail.revision_count
    this.state.remove(caseId)
    this.state.save()
    return json({
      case_id: caseId,
      deleted_revisions: revisions,
      deleted_runs: runs.length,
    })
  }

  /* Revisions and evidence */

  /** A recorded source revision, frozen at capture time. */
  private sourceRevision(caseId: string, revisionId: string) {
    const source = this.state.sourceRevisions.get(revisionId)
    return source && source.caseId === caseId ? source : null
  }

  private revision(caseId: string, revisionId: string): RevisionDetail {
    const found = this.state.cases
      .get(caseId)
      ?.revisions.find((r) => r.id === revisionId)
    if (found) return found
    // Recorded outputs cite their source revision; it stays resolvable.
    const source = this.sourceRevision(caseId, revisionId)
    if (source) return source.revision
    if (!this.state.cases.has(caseId))
      throw new HttpError(404, 'not_found', 'Case not found.')
    throw new HttpError(404, 'not_found', 'Revision not found.')
  }

  private evidence(caseId: string, revisionId: string, evidenceId?: string) {
    this.revision(caseId, revisionId)
    const records =
      this.state.cases.get(caseId)?.evidence[revisionId] ??
      this.sourceRevision(caseId, revisionId)?.evidence ??
      []
    if (!evidenceId) return json(records)
    const record = records.find((r) => r.evidence_id === evidenceId)
    if (!record) throw new HttpError(404, 'not_found', 'Evidence not found.')
    return json(record)
  }

  private async createRevision(
    caseId: string,
    body: RevisionCreate,
    source: RevisionDetail['source'],
  ) {
    const state = this.caseState(caseId)
    if (!body || typeof body !== 'object')
      throw invalid(['body'], 'Field required', 'missing')
    if ('dossier_fingerprint' in (body as Record<string, unknown>)) {
      throw invalid(
        ['body', 'dossier_fingerprint'],
        'Extra inputs are not permitted',
        'extra_forbidden',
      )
    }
    validateDossier(body.dossier)
    const { revision, created } = await this.addRevision(state, body, source)
    this.state.save()
    return json({ revision, created }, created ? 201 : 200, {
      Location: `${PREFIX}/cases/${caseId}/revisions/${revision.id}`,
    })
  }

  private async addRevision(
    state: CaseState,
    body: RevisionCreate,
    source: RevisionDetail['source'],
  ) {
    const detail = state.detail
    if (detail.status !== 'active')
      throw new HttpError(
        409,
        'case_archived',
        'Restore the case before adding revisions.',
        { context: {} },
      )
    const parent = state.revisions[state.revisions.length - 1] ?? null
    if ((body.base_revision_id ?? null) !== (parent?.id ?? null)) {
      throw new HttpError(
        409,
        'stale_revision',
        "The base revision is not the case's current revision.",
        {
          context: { current_revision_id: parent?.id ?? null },
        },
      )
    }
    const dossier = normaliseDossier(body.dossier)
    compatibility(detail, dossier)
    const metadata = (body.evidence_metadata ?? {}) as Record<
      string,
      EvidenceMetadata
    >
    for (const key of Object.keys(metadata)) {
      if (!dossier.evidence?.some((e) => e.id === key)) {
        throw rejected(
          `Evidence metadata refers to ${key}, which is not in the dossier.`,
        )
      }
    }
    const parentRecords = parent ? (state.evidence[parent.id] ?? []) : []
    // As in the backend: supplied metadata, plus the parent's metadata for
    // identities that remain and were not replaced. Nothing else is invented.
    const carried: Record<string, EvidenceMetadata> = {}
    for (const [key, value] of Object.entries(metadata))
      carried[key] = normaliseMetadata(value)
    const parentMetadata = (parent?.evidence_metadata ?? {}) as Record<
      string,
      EvidenceMetadata
    >
    for (const [key, value] of Object.entries(parentMetadata)) {
      if (dossier.evidence?.some((e) => e.id === key) && !(key in carried))
        carried[key] = normaliseMetadata(value)
    }
    const fingerprint = await sha256Hex(canonical(dossier))
    const digest = await sha256Hex(
      canonical({ fingerprint, evidence_metadata: carried }),
    )
    if (parent) {
      const parentNormalised = Object.fromEntries(
        Object.entries(parentMetadata).map(([k, v]) => [
          k,
          normaliseMetadata(v),
        ]),
      )
      const parentDigest = await sha256Hex(
        canonical({
          fingerprint: parent.dossier_fingerprint,
          evidence_metadata: parentNormalised,
        }),
      )
      if (parentDigest === digest) return { revision: parent, created: false }
    }
    const number = (parent?.number ?? 0) + 1
    const id = uuid()
    const records: EvidenceRecord[] = []
    const added: string[] = []
    const modified: string[] = []
    const unchanged: string[] = []
    for (const [position, item] of (dossier.evidence ?? []).entries()) {
      const { id: evidenceId, ...content } = item
      const hash = await sha256Hex(canonical(content))
      const prior = parentRecords.find((r) => r.evidence_id === evidenceId)
      const change: EvidenceRecord['change'] = !prior
        ? 'added'
        : prior.content_sha256 === hash
          ? 'unchanged'
          : 'modified'
      ;({ added, modified, unchanged })[change].push(evidenceId)
      records.push({
        evidence_id: evidenceId,
        case_id: detail.id,
        revision_id: id,
        position,
        kind: item.kind,
        label: item.label,
        source: item.source,
        excerpt: item.excerpt,
        content_sha256: hash,
        source_date: carried[evidenceId]?.source_date ?? null,
        provenance: (carried[evidenceId]?.provenance ?? {}) as Record<
          string,
          string
        >,
        origin: 'supplied',
        first_revision_number: prior ? prior.first_revision_number : number,
        content_revision_number:
          change === 'unchanged' && prior
            ? prior.content_revision_number
            : number,
        change,
      })
    }
    const removed = parentRecords
      .map((r) => r.evidence_id)
      .filter((x) => !records.some((r) => r.evidence_id === x))
    const fields = parent
      ? COMPARED.filter(
          (name) =>
            canonical(parent.dossier[name] ?? null) !==
            canonical(dossier[name] ?? null),
        ).map(String)
      : []
    if (
      parent &&
      canonical(parent.dossier.evidence?.map((x) => x.id)) !==
        canonical(dossier.evidence?.map((x) => x.id))
    ) {
      fields.push('evidence_order')
    }
    const revision: RevisionDetail = {
      id,
      case_id: detail.id,
      number,
      parent_revision_id: parent?.id ?? null,
      schema_version: 'dossier-1.0',
      dossier_fingerprint: fingerprint,
      dossier_case_ref: dossier.case_id,
      kind: dossier.kind,
      public_research: Boolean(dossier.public_research),
      benchmark_authorised: Boolean(dossier.benchmark_authorised),
      as_of_date: dossier.as_of_date ?? null,
      evidence_count: dossier.evidence?.length ?? 0,
      charge_count: dossier.charges?.length ?? 0,
      dispute_count: dossier.disputed_claims?.length ?? 0,
      question_count: dossier.legal_questions?.length ?? 0,
      source,
      summary: (body.summary ?? '').trim(),
      changes: {
        parent_revision_number: parent?.number ?? null,
        evidence_added: added,
        evidence_modified: modified,
        evidence_removed: removed,
        evidence_unchanged: unchanged,
        fields_changed: fields,
      },
      created_at: new Date(this.now()).toISOString(),
      dossier,
      charges: dossier.charges ?? [],
      disputed_claims: dossier.disputed_claims ?? [],
      legal_questions: dossier.legal_questions ?? [],
      evidence_metadata: carried,
    }
    state.revisions.push(revision)
    state.evidence[id] = records
    state.detail = {
      ...detail,
      current_revision_id: id,
      revision_count: number,
      updated_at: revision.created_at,
    }
    this.state.touch(detail.id)
    return { revision, created: true }
  }

  private current(state: CaseState, base: string): RevisionDetail {
    const current = state.revisions[state.revisions.length - 1]
    if (!current || current.id !== base) {
      throw new HttpError(
        409,
        'stale_revision',
        "The base revision is not the case's current revision.",
        {
          context: { current_revision_id: current?.id ?? null },
        },
      )
    }
    return current
  }

  private async upsertEvidence(
    caseId: string,
    body: EvidenceUpsert,
    pathId: string | null,
  ) {
    const state = this.caseState(caseId)
    if (!body?.item)
      throw invalid(['body', 'item'], 'Field required', 'missing')
    if (pathId && body.item.id !== pathId)
      throw new HttpError(
        422,
        'validation_error',
        'The evidence ID in the path and body differ.',
      )
    const base = this.current(state, body.base_revision_id)
    const evidence = [...(base.dossier.evidence ?? [])]
    const index = evidence.findIndex((x) => x.id === body.item.id)
    if (pathId && index === -1)
      throw rejected(`Evidence ${body.item.id} is not in the base revision.`)
    if (!pathId && index !== -1)
      throw rejected(`Evidence ${body.item.id} already exists.`)
    const item: EvidenceItem = body.item
    if (index === -1) evidence.push(item)
    else evidence[index] = item
    const dossier = validateDossier({ ...base.dossier, evidence })
    const metadata = body.metadata ? { [item.id]: body.metadata } : {}
    const result = await this.addRevision(
      state,
      {
        dossier,
        base_revision_id: base.id,
        evidence_metadata: metadata,
        summary: body.summary,
      },
      'evidence-edit',
    )
    this.state.save()
    return json(result, result.created ? 201 : 200)
  }

  private async removeEvidence(
    caseId: string,
    evidenceId: string,
    body: { base_revision_id: string; summary?: string },
  ) {
    const state = this.caseState(caseId)
    const base = this.current(state, body?.base_revision_id)
    const evidence = base.dossier.evidence ?? []
    if (!evidence.some((x) => x.id === evidenceId))
      throw rejected(`Evidence ${evidenceId} is not in the base revision.`)
    if (
      (base.dossier.disputed_claims ?? []).some((d) =>
        [...d.supporting, ...d.contradicting].includes(evidenceId),
      )
    ) {
      throw rejected(
        `Evidence ${evidenceId} is referenced by a disputed claim. Update the disputed claims in a full revision first.`,
      )
    }
    const dossier = {
      ...base.dossier,
      evidence: evidence.filter((x) => x.id !== evidenceId),
    }
    const result = await this.addRevision(
      state,
      { dossier, base_revision_id: base.id, summary: body.summary },
      'evidence-edit',
    )
    this.state.save()
    return json(result, result.created ? 201 : 200)
  }

  /* Runs */

  private replayState(replay: ReplayRun): Materialised {
    const template = this.state.sources.get(replay.template)
    if (!template) throw new HttpError(404, 'not_found', 'Run not found.')
    return materialise(template, replay, this.now(), this.pace)
  }

  run(
    runId: string,
  ): CapturedRun & { terminal: boolean; replay: Materialised | null } {
    const captured = this.state.captured.get(runId)
    if (captured) return { ...captured, terminal: true, replay: null }
    const replay = this.state.replays.get(runId)
    if (!replay) throw new HttpError(404, 'not_found', 'Run not found.')
    const m = this.replayState(replay)
    return {
      detail: m.detail,
      agents: m.agents,
      submissions: m.submissions,
      events: m.events,
      report: m.detail.report_available ? m.template.report : null,
      markdown: m.detail.report_available ? m.template.markdown : null,
      markdown_sha256: m.detail.report_available
        ? m.template.markdown_sha256
        : null,
      bundle: m.detail.report_available ? m.template.bundle : null,
      terminal: m.terminal,
      replay: m,
    }
  }

  private runsFor(caseId?: string): RunDetail[] {
    const details = [
      ...[...this.state.captured.values()].map((r) => r.detail),
      ...[...this.state.replays.values()].map(
        (r) => this.replayState(r).detail,
      ),
    ]
    return details.filter((d) => !caseId || d.case_id === caseId)
  }

  private listRuns(ctx: Ctx, caseId?: string) {
    const q = ctx.query
    const filters = ['status', 'profile', 'mode', 'provider'] as const
    const from = q.get('created_from')
    const to = q.get('created_to')
    const items = this.runsFor(caseId ?? q.get('case_id') ?? undefined)
      .filter((r) => filters.every((f) => !q.get(f) || r[f] === q.get(f)))
      .filter(
        (r) => (!from || r.created_at >= from) && (!to || r.created_at < to),
      )
      .sort((x, y) => y.created_at.localeCompare(x.created_at))
      .map(runSummary)
    return json(page(items, q, 500))
  }

  private overview() {
    const cases = [...this.state.cases.values()].map((s) => s.detail)
    const runs = this.runsFor()
    const byStatus: Record<string, number> = {}
    for (const s of [
      'queued',
      'running',
      'cancellation_requested',
      'completed',
      'completed_with_limitations',
      'partial',
      'failed',
      'cancelled',
      'budget_exhausted',
      'interrupted',
    ]) {
      byStatus[s] = runs.filter((r) => r.status === s).length
    }
    return json({
      cases_by_status: {
        active: cases.filter((c) => c.status === 'active').length,
        archived: cases.filter((c) => c.status === 'archived').length,
      },
      cases_by_classification: {
        fictional: cases.filter((c) => c.classification === 'fictional').length,
        'offline-benchmark': cases.filter(
          (c) => c.classification === 'offline-benchmark',
        ).length,
        real: cases.filter((c) => c.classification === 'real').length,
      },
      runs_by_status: byStatus,
      reports: runs.filter((r) => r.report_available).length,
    })
  }

  /** Demo-only: choose which recorded run the next start replays. */
  setNextTemplate(templateId: string | null) {
    this.state.nextTemplate = templateId
  }

  templates(): {
    id: string
    label: string
    profile: string
    mode: string
    status: string
  }[] {
    return [...this.state.captured.values()].map((run) => {
      const caseTitle =
        this.state.cases.get(run.detail.case_id)?.detail.title ??
        'Recorded case'
      return {
        id: run.detail.id,
        label: caseTitle,
        profile: run.detail.profile,
        mode: run.detail.mode,
        status: run.detail.status,
      }
    })
  }

  private chooseTemplate(
    revision: RevisionDetail,
    config: WorkflowConfig,
  ): CapturedRun {
    const runs = [...this.state.captured.values()]
    if (this.state.nextTemplate) {
      const chosen = this.state.captured.get(this.state.nextTemplate)
      this.state.nextTemplate = null
      if (chosen) return chosen
    }
    const refOf = (run: CapturedRun) => {
      for (const state of this.state.cases.values()) {
        const rev = state.revisions.find((r) => r.id === run.detail.revision_id)
        if (rev) return rev.dossier_case_ref
      }
      return null
    }
    const profile = config.profile ?? 'judge-centric'
    const mode = config.mode ?? 'assistance'
    const healthy = (r: CapturedRun) =>
      !['cancelled', 'partial', 'failed'].includes(r.detail.status)
    const ranked = [
      (r: CapturedRun) =>
        healthy(r) &&
        refOf(r) === revision.dossier_case_ref &&
        r.detail.profile === profile &&
        r.detail.mode === mode,
      (r: CapturedRun) =>
        healthy(r) && r.detail.profile === profile && r.detail.mode === mode,
      (r: CapturedRun) => healthy(r) && r.detail.profile === profile,
      (r: CapturedRun) => healthy(r),
    ]
    for (const test of ranked) {
      const found = runs.find(test)
      if (found) return found
    }
    return runs[0]
  }

  private async startRun(
    caseId: string,
    ctx: Ctx,
    rerunOf: string | null = null,
    override?: RunCreate,
  ) {
    const state = this.caseState(caseId)
    const body = (override ?? ctx.body ?? {}) as RunCreate
    const config: WorkflowConfig = {
      profile: 'judge-centric',
      mode: 'assistance',
      provider: 'mock',
      ...(body.config ?? {}),
    }
    if (config.run_id)
      throw invalid(
        ['body', 'config', 'run_id'],
        'Value error, run_id is assigned by the server.',
      )
    const revisionId = body.revision_id ?? state.detail.current_revision_id
    if (!revisionId)
      throw new HttpError(409, 'no_revision', 'The case has no revision yet.', {
        context: {},
      })
    const revision = this.revision(caseId, revisionId)
    const key = ctx.headers.get('Idempotency-Key')
    const digest = await sha256Hex(canonical({ revisionId, config }))
    if (key) {
      const existing = this.state.idempotency.get(`${caseId}:${key}`)
      if (existing) {
        const replay = this.state.replays.get(existing)
        if (replay && replay.digest !== digest) {
          throw new HttpError(
            409,
            'idempotency_conflict',
            'The idempotency key was used for a different request.',
            { context: { run_id: existing } },
          )
        }
        return json(this.run(existing).detail, 200, {
          'Idempotent-Replayed': 'true',
          Location: `${PREFIX}/runs/${existing}`,
        })
      }
    } else {
      const duplicate = [...this.state.replays.values()].find(
        (r) =>
          r.caseId === caseId &&
          r.digest === digest &&
          ACTIVE.has(this.replayState(r).detail.status),
      )
      if (duplicate) {
        throw new HttpError(
          409,
          'duplicate_active_run',
          'An identical run is already queued or running.',
          { context: { run_id: duplicate.id } },
        )
      }
    }
    if (state.detail.status !== 'active')
      throw new HttpError(
        409,
        'case_archived',
        'Archived cases cannot start workflow runs.',
        { context: {} },
      )
    const options = evaluateRunOptions({
      caseDetail: state.detail,
      dossier: revision.dossier,
      capabilities: capturedConfig.capabilities,
      providers: capturedConfig.providers,
    })
    if (config.provider === 'openai') {
      throw new HttpError(
        403,
        'execution_denied',
        'Demo Mode never contacts remote providers.',
      )
    }
    const problems = configProblems(config, options, false).filter(
      (p) => !p.startsWith('Paid remote'),
    )
    if (problems.length)
      throw new HttpError(403, 'execution_denied', problems[0])
    const queued = [...this.state.replays.values()].filter(
      (r) => this.replayState(r).detail.status === 'queued',
    ).length
    if (
      queued >= Number(capturedConfig.capabilities.worker.max_queued_runs ?? 20)
    ) {
      throw new HttpError(
        429,
        'capacity_exceeded',
        'The workflow queue is full.',
        {},
        { 'Retry-After': '30' },
      )
    }
    const template = this.chooseTemplate(revision, config)
    const replay: ReplayRun = {
      id: uuid(),
      template: template.detail.id,
      caseId,
      revisionId,
      revisionNumber: revision.number,
      requestedFingerprint: revision.dossier_fingerprint,
      requestedConfig: config,
      createdAt: this.now(),
      cancelAt: null,
      rerunOf,
      idempotencyKey: key,
      digest,
    }
    this.state.replays.set(replay.id, replay)
    if (key) this.state.idempotency.set(`${caseId}:${key}`, replay.id)
    this.state.save()
    return json(this.run(replay.id).detail, 202, {
      Location: `${PREFIX}/runs/${replay.id}`,
    })
  }

  private async rerun(runId: string, ctx: Ctx) {
    const source = this.run(runId).detail
    if (!TERMINAL.has(source.status))
      throw new HttpError(
        409,
        'run_active',
        'Only finished runs can be rerun.',
        { context: {} },
      )
    const body = (ctx.body ?? {}) as RunRerun
    const state = this.caseState(source.case_id)
    const revisionId = body.use_current_revision
      ? state.detail.current_revision_id
      : source.revision_id
    return this.startRun(source.case_id, ctx, runId, {
      revision_id: revisionId,
      config: body.config ?? { ...source.config, run_id: null },
    })
  }

  private cancel(runId: string) {
    const notes =
      'Cancellation is cooperative. Demo Mode makes no remote requests, so nothing is charged.'
    if (this.state.captured.has(runId)) {
      return json({
        outcome: 'terminal',
        note: notes,
        run: this.run(runId).detail,
      })
    }
    const replay = this.state.replays.get(runId)
    if (!replay) throw new HttpError(404, 'not_found', 'Run not found.')
    const before = this.replayState(replay).detail
    if (TERMINAL.has(before.status))
      return json({ outcome: 'terminal', note: notes, run: before })
    if (replay.cancelAt !== null)
      return json(
        { outcome: 'already_requested', note: notes, run: before },
        202,
      )
    replay.cancelAt = this.now()
    this.state.save()
    const after = this.replayState(replay).detail
    const outcome = before.status === 'queued' ? 'cancelled' : 'requested'
    return json(
      { outcome, note: notes, run: after },
      outcome === 'cancelled' ? 200 : 202,
    )
  }

  private agent(runId: string, executionId: string) {
    const agent = this.run(runId).agents.find((a) => a.id === executionId)
    if (!agent)
      throw new HttpError(404, 'not_found', 'Agent execution not found.')
    return json(agent)
  }

  private submissions(runId: string, ctx: Ctx) {
    const role = ctx.query.get('role')
    const kind = ctx.query.get('kind')
    const items = this.run(runId).submissions.filter(
      (s) => (!role || s.role === role) && (!kind || s.kind === kind),
    )
    return json(page(items, ctx.query, 500))
  }

  private events(runId: string, ctx: Ctx) {
    const run = this.run(runId)
    const after = Number(ctx.query.get('after') ?? 0) || 0
    const limit = Math.min(Number(ctx.query.get('limit') ?? 200) || 200, 500)
    const rest = run.events.filter((e) => e.sequence > after)
    const items = rest.slice(0, limit)
    return json({
      run_id: runId,
      items,
      next_after: items.length ? items[items.length - 1].sequence : after,
      has_more: rest.length > items.length,
      run_status: run.detail.status,
      terminal: TERMINAL.has(run.detail.status) && rest.length <= items.length,
    })
  }

  private eventsJsonl(runId: string) {
    const run = this.run(runId)
    // A replay export starts with its provenance so it is never mistaken for
    // the recorded run's own event log.
    const lines = run.events.map((e) => JSON.stringify(e))
    if (run.replay)
      lines.unshift(JSON.stringify({ demo_replay: run.replay.provenance }))
    const text = lines.join('\n') + '\n'
    return new Response(text, {
      headers: {
        'Content-Type': 'application/x-ndjson',
        'Content-Disposition': `attachment; filename="run-${runId}-events.jsonl"`,
      },
    })
  }

  private report(runId: string) {
    const run = this.run(runId)
    if (!run.report)
      throw new HttpError(404, 'not_found', 'The run has no report.')
    if (!run.replay) return json(run.report)
    // The report body is the recorded one, unchanged, so report_sha256 still
    // describes it. The envelope names the source run and the replay.
    const source = run.replay.provenance.source
    return json({
      ...run.report,
      case_id: source.case_id,
      revision_id: source.revision_id,
      dossier_fingerprint: source.dossier_fingerprint,
      demo_replay: run.replay.provenance,
    })
  }

  private async markdown(runId: string) {
    const run = this.run(runId)
    if (!run.markdown)
      throw new HttpError(404, 'not_found', 'The run has no report.')
    let body = run.markdown
    let sha = run.markdown_sha256 ?? ''
    if (run.replay) {
      // The recorded Markdown follows an explicit replay header. The header
      // changes the bytes, so the hash sent is of this transformed file and
      // the recorded hash is quoted separately.
      const p = run.replay.provenance
      body = [
        '<!-- DEMO MODE REPLAY ARTIFACT -->',
        '> **Demo Mode replay artifact.** The report below is the unchanged recorded report of source run',
        `> \`${p.source.run_id}\` (dossier fingerprint \`${p.source.dossier_fingerprint}\`), produced by the offline mock provider.`,
        `> Recorded Markdown SHA-256: \`${p.source.markdown_sha256 ?? 'not recorded'}\`. This file, with this header, has a different hash.`,
        p.dossier_matches_source
          ? '> The requested revision has the same dossier fingerprint as the recorded run.'
          : `> The requested revision (\`${p.requested.dossier_fingerprint}\`) differs from the recorded dossier: these outputs were not produced from it.`,
        '> Not an independent observation; excluded from scientific evaluation.',
        '',
        run.markdown,
      ].join('\n')
      sha = await sha256Hex(body)
    }
    return new Response(body, {
      headers: {
        'Content-Type': 'text/markdown; charset=utf-8',
        'Content-Disposition': `attachment; filename="run-${runId}-report.md"`,
        'X-Report-SHA256': sha,
      },
    })
  }

  private bundle(runId: string) {
    const run = this.run(runId)
    if (!run.bundle) {
      throw new HttpError(
        404,
        'demo_unavailable',
        'Demo Mode has no recorded bundle for a replay that did not finish.',
      )
    }
    const payload = run.replay
      ? {
          demo_replay: run.replay.provenance,
          recorded_bundle: run.bundle,
        }
      : run.bundle
    return new Response(JSON.stringify(payload, null, 2), {
      headers: {
        'Content-Type': 'application/json',
        'Content-Disposition': `attachment; filename="run-${runId}-bundle.json"`,
      },
    })
  }

  /** The Phase 7 SSE protocol over the replay clock. */
  private stream(runId: string, ctx: Ctx) {
    this.run(runId)
    const header =
      ctx.headers.get('Last-Event-ID') ?? ctx.query.get('after') ?? '0'
    let after = Number(header)
    if (!Number.isFinite(after)) {
      const match = this.run(runId).events.find((e) => e.event_id === header)
      if (!match)
        throw new HttpError(400, 'bad_request', 'Unknown Last-Event-ID.')
      after = match.sequence
    }
    const encoder = new TextEncoder()
    const signal = ctx.signal
    let timer: ReturnType<typeof setTimeout> | null = null
    let lastSent = this.now()
    const body = new ReadableStream<Uint8Array>({
      start: (controller) => {
        controller.enqueue(encoder.encode('retry: 3000\n\n'))
        const close = () => {
          if (timer) clearTimeout(timer)
          try {
            controller.close()
          } catch {
            // Already closed.
          }
        }
        signal?.addEventListener('abort', close, { once: true })
        const tick = () => {
          if (signal?.aborted) return
          let run
          try {
            run = this.run(runId)
          } catch {
            return close()
          }
          const fresh = run.events.filter(
            (e: WorkflowEvent) => e.sequence > after,
          )
          for (const event of fresh) {
            controller.enqueue(
              encoder.encode(
                `id: ${event.sequence}\ndata: ${JSON.stringify(event)}\n\n`,
              ),
            )
            after = event.sequence
            lastSent = this.now()
          }
          if (run.terminal && TERMINAL.has(run.detail.status)) {
            controller.enqueue(
              encoder.encode(
                `event: end\ndata: ${JSON.stringify({ run_id: runId, status: run.detail.status, last_sequence: after })}\n\n`,
              ),
            )
            return close()
          }
          if (this.now() - lastSent >= this.heartbeatMs) {
            controller.enqueue(encoder.encode(': heartbeat\n\n'))
            lastSent = this.now()
          }
          timer = setTimeout(tick, Math.max(20, this.pace / 3))
        }
        tick()
      },
      cancel: () => {
        if (timer) clearTimeout(timer)
      },
    })
    return new Response(body, {
      headers: {
        'Content-Type': 'text/event-stream',
        'Cache-Control': 'no-cache',
      },
    })
  }

  /* Legislation */

  private versions(documentId: string) {
    const versions = capturedLegislation.versions[documentId]
    if (!versions)
      throw new HttpError(404, 'not_found', 'Legislation document not found')
    return json(versions)
  }

  private provisions(versionId: string, ctx: Ctx) {
    const recorded = capturedLegislation.provisions[versionId]
    if (!recorded)
      throw new HttpError(404, 'not_found', 'Legislation version not found')
    const offset = Number(ctx.query.get('offset') ?? 0) || 0
    if (offset === 0) return json({ ...recorded, next_offset: null })
    return json({ ...recorded, items: [], next_offset: null })
  }

  private emptyResponse(mode: string, warning: string): SearchResponse {
    const sample = capturedLegislation.searches[0]?.response
    return {
      requested_mode: mode as SearchResponse['requested_mode'],
      actual_mode: 'lexical',
      hits: [],
      warnings: [warning],
      ambiguous: false,
      coverage: [],
      context: sample
        ? { ...sample.context, ...{ excerpts: [] } }
        : (undefined as never),
    }
  }

  private search(body: SearchRequest) {
    const query = (body?.query ?? '').trim().toLowerCase()
    const mode = body?.mode ?? 'hybrid'
    const recorded = capturedLegislation.searches.find(
      (s) => s.request.query.toLowerCase() === query,
    )
    if (!recorded) {
      const known = capturedLegislation.searches
        .map((s) => `"${s.request.query}"`)
        .join(', ')
      return json(
        this.emptyResponse(
          mode,
          `Demo Mode has recorded lexical results only for: ${known}.`,
        ),
      )
    }
    if (mode !== 'lexical') {
      return json({
        ...recorded.response,
        requested_mode: mode,
        warnings: [
          ...(recorded.response.warnings ?? []),
          'Demo Mode: recorded lexical results; no embedding index is used.',
        ],
      })
    }
    return json(recorded.response)
  }

  private lookup(body: Record<string, unknown>) {
    const versionId = body?.version_id
    const path = body?.path
    if (versionId && path) {
      for (const entry of [
        ...capturedLegislation.lookups,
        ...capturedLegislation.searches,
      ]) {
        const hit = entry.response.hits?.find(
          (h) =>
            h.citation.version_id === versionId &&
            h.citation.provision_path === path,
        )
        if (hit) return json({ ...entry.response, hits: [hit] })
      }
      throw new HttpError(
        404,
        'demo_unavailable',
        'This provision was not recorded for Demo Mode.',
      )
    }
    const act = String(body?.act ?? '').toLowerCase()
    const section = String(body?.section ?? '')
    const recorded = capturedLegislation.lookups.find(
      (l) =>
        String(l.request.act ?? '').toLowerCase() === act &&
        String(l.request.section ?? '') === section,
    )
    if (recorded) return json(recorded.response)
    const known = capturedLegislation.lookups
      .map((l) => `${l.request.act} s ${l.request.section}`)
      .join('; ')
    return json(
      this.emptyResponse(
        'exact',
        `Demo Mode has recorded lookups only for: ${known}.`,
      ),
    )
  }
}

let shared: DemoBackend | null = null

export function getDemoBackend(): DemoBackend {
  shared ??= new DemoBackend()
  return shared
}

export const demoFetch: typeof fetch = (input, init) =>
  getDemoBackend().fetch(input as RequestInfo, init)

/** Discard this tab's demo changes and start again from the recorded fixtures. */
export function resetDemoBackend() {
  getDemoBackend().state.reset()
  shared = new DemoBackend()
}
