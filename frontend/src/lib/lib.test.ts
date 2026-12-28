import { describe, expect, it } from 'vitest'
import type {
  Capabilities,
  CaseDetail,
  ProviderInfo,
  WorkflowConfig,
} from '../api/types'
import { formatCost, formatDate, formatNumber } from './format'
import { safeExternalUrl } from './links'
import { configProblems, evaluateRunOptions } from './permissions'
import { getExecutionToken, setExecutionToken } from './token'
import { describeEvent } from './workflow'

const capabilities = (overrides: Record<string, boolean> = {}) =>
  ({
    permissions: {
      execution_enabled: true,
      remote_generation: true,
      remote_embedding: false,
      research_mode: true,
      benchmark_research: false,
      case_deletion: true,
      ...overrides,
    },
  }) as unknown as Capabilities

const providers: ProviderInfo[] = [
  {
    name: 'mock',
    remote: false,
    configured: true,
    enabled: true,
    requires_execution_token: false,
    default_model: null,
    note: '',
  },
  {
    name: 'openai',
    remote: true,
    configured: true,
    enabled: true,
    requires_execution_token: true,
    default_model: 'm',
    note: '',
  },
]

const caseOf = (
  classification: CaseDetail['classification'],
  research_use: CaseDetail['research_use'],
) => ({ classification, research_use, status: 'active' }) as CaseDetail

describe('evaluateRunOptions', () => {
  it('restricts real cases to single-agent assistance with the mock provider', () => {
    const options = evaluateRunOptions({
      caseDetail: caseOf('real', 'restricted'),
      dossier: {
        kind: 'real',
        public_research: false,
        benchmark_authorised: false,
      },
      capabilities: capabilities(),
      providers,
    })
    expect(options.profiles['single-agent'].allowed).toBe(true)
    expect(options.profiles['judge-centric'].allowed).toBe(false)
    expect(options.profiles.independent.allowed).toBe(false)
    expect(options.research.allowed).toBe(false)
    expect(options.providers.openai.allowed).toBe(false)
  })

  it('allows remote generation only for fictional public research', () => {
    const local = evaluateRunOptions({
      caseDetail: caseOf('fictional', 'local-research'),
      dossier: {
        kind: 'fictional',
        public_research: false,
        benchmark_authorised: false,
      },
      capabilities: capabilities(),
      providers,
    })
    expect(local.providers.openai.allowed).toBe(false)
    const open = evaluateRunOptions({
      caseDetail: caseOf('fictional', 'public-research'),
      dossier: {
        kind: 'fictional',
        public_research: true,
        benchmark_authorised: false,
      },
      capabilities: capabilities(),
      providers,
    })
    expect(open.providers.openai.allowed).toBe(true)
  })

  it('requires separate consent and the token for paid execution', () => {
    const options = evaluateRunOptions({
      caseDetail: caseOf('fictional', 'public-research'),
      dossier: {
        kind: 'fictional',
        public_research: true,
        benchmark_authorised: false,
      },
      capabilities: capabilities(),
      providers,
    })
    const config: WorkflowConfig = {
      provider: 'openai',
      consent_remote_generation: false,
    }
    const problems = configProblems(config, options, false)
    expect(problems).toContain(
      'Remote generation needs its own explicit consent.',
    )
    expect(problems.some((p) => p.includes('execution token'))).toBe(true)
    expect(
      configProblems(
        { provider: 'openai', consent_remote_generation: true },
        options,
        true,
      ),
    ).toEqual([])
    expect(configProblems({ mode: 'research' }, options, false)).toContain(
      'Research mode needs explicit authorisation for this run.',
    )
  })

  it('refuses remote embedding unless the server enables it', () => {
    const options = evaluateRunOptions({
      caseDetail: caseOf('fictional', 'public-research'),
      dossier: {
        kind: 'fictional',
        public_research: true,
        benchmark_authorised: false,
      },
      capabilities: capabilities({ remote_embedding: false }),
      providers,
    })
    expect(
      configProblems({ consent_remote_embedding: true }, options, true),
    ).toContain('Remote embedding is disabled on this server.')
  })
})

describe('presentation helpers', () => {
  it('keeps legal calendar dates on the stated day', () => {
    expect(formatDate('2026-12-14')).toBe('14 Dec 2026')
  })

  it('shows unknown values as unknown, not zero', () => {
    expect(formatNumber(null)).toBe('Unknown')
    expect(formatCost(null, 'unknown')).toBe('Unknown (unknown)')
    expect(formatCost(0, 'offline-no-charge')).toBe('No charge (offline)')
  })

  it('renders only http(s) URLs as links', () => {
    expect(
      safeExternalUrl('https://www.legislation.qld.gov.au/view/html'),
    ).toBe('https://www.legislation.qld.gov.au/view/html')
    expect(safeExternalUrl('javascript:alert(1)')).toBeNull()
    expect(safeExternalUrl('data:text/html,x')).toBeNull()
    expect(safeExternalUrl('not a url')).toBeNull()
  })

  it('describes events from recorded data only', () => {
    expect(
      describeEvent({
        event_id: 'e',
        run_id: 'r',
        sequence: 1,
        timestamp: '',
        type: 'clarification.rejected',
        stage: 'clarification',
        role: 'evidence',
        round: 2,
        data: { reasons: ['repeated_question'] },
      }),
    ).toBe(
      'Orchestrator rejected a clarification request (round 2): Repeated question.',
    )
  })
})

describe('execution token', () => {
  it('is held in memory only', () => {
    setExecutionToken('  secret-token  ')
    expect(getExecutionToken()).toBe('secret-token')
    expect(JSON.stringify({ ...window.localStorage })).not.toContain(
      'secret-token',
    )
    expect(JSON.stringify({ ...window.sessionStorage })).not.toContain(
      'secret-token',
    )
    expect(document.cookie).not.toContain('secret-token')
    setExecutionToken('')
    expect(getExecutionToken()).toBeNull()
  })
})
