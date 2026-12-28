/**
 * Which run options the server will accept, with the reason for each refusal.
 *
 * This mirrors `check_permissions` in backend/judge_api/runs/config.py so the
 * form can explain disabled options before submission. The server remains the
 * authority: it re-checks everything, and nothing here can widen access.
 */
import type {
  Capabilities,
  CaseDetail,
  Dossier,
  ProfileName,
  ProviderInfo,
  WorkflowConfig,
} from '../api/types'

export type Option = { allowed: boolean; reason: string | null }

export type RunOptions = {
  execution: Option
  profiles: Record<ProfileName, Option>
  research: Option
  providers: Record<'mock' | 'openai', Option>
  remoteEmbedding: Option
  tokenRequiredForRemote: boolean
}

const ok: Option = { allowed: true, reason: null }
const no = (reason: string): Option => ({ allowed: false, reason })

export function evaluateRunOptions(input: {
  caseDetail: Pick<CaseDetail, 'classification' | 'research_use' | 'status'>
  dossier: Pick<Dossier, 'kind' | 'public_research' | 'benchmark_authorised'>
  capabilities: Pick<Capabilities, 'permissions'>
  providers: ProviderInfo[]
}): RunOptions {
  const { caseDetail, dossier, capabilities, providers } = input
  const permissions = capabilities.permissions
  const real = caseDetail.classification === 'real'

  let execution = ok
  if (!permissions.execution_enabled) {
    execution = no('Workflow execution is disabled on this server.')
  } else if (caseDetail.status !== 'active') {
    execution = no('Archived cases cannot start runs. Restore the case first.')
  } else if (dossier.kind !== caseDetail.classification) {
    execution = no(
      'The selected revision does not match the case classification.',
    )
  }

  const adversarial = real
    ? no(
        'Real cases may only use the single-agent assistance profile. Adversarial simulation needs a fictional or authorised benchmark case.',
      )
    : ok
  const profiles: Record<ProfileName, Option> = {
    'single-agent': ok,
    independent: adversarial,
    'judge-centric': adversarial,
  }

  let research = ok
  if (!permissions.research_mode) {
    research = no('Research mode is disabled on this server.')
  } else if (real || caseDetail.research_use === 'restricted') {
    research = no(
      'Research mode is restricted to fictional or authorised offline benchmark cases.',
    )
  } else if (
    caseDetail.classification === 'offline-benchmark' &&
    !(
      permissions.benchmark_research &&
      caseDetail.research_use === 'authorised-benchmark' &&
      dossier.benchmark_authorised
    )
  ) {
    research = no(
      'Benchmark research needs server authorisation and an authorised benchmark case and dossier.',
    )
  }

  const openai = providers.find((p) => p.name === 'openai')
  let remote = ok
  if (!openai || !permissions.remote_generation || !openai.enabled) {
    remote = no('Remote generation is disabled on this server.')
  } else if (!openai.configured) {
    remote = no('The remote provider has no server-side key configured.')
  } else if (!(
    caseDetail.classification === 'fictional' &&
    caseDetail.research_use === 'public-research' &&
    dossier.public_research
  )) {
    remote = no(
      'Remote generation is limited to fictional public-research cases with a public dossier.',
    )
  }

  let remoteEmbedding = ok
  if (!permissions.remote_embedding) {
    remoteEmbedding = no('Remote embedding is disabled on this server.')
  } else if (caseDetail.research_use !== 'public-research') {
    remoteEmbedding = no(
      'Remote embedding is limited to public research cases.',
    )
  }

  return {
    execution,
    profiles,
    research,
    providers: { mock: ok, openai: remote },
    remoteEmbedding,
    tokenRequiredForRemote: true,
  }
}

/** Problems with a concrete config, in the order the server checks them. */
export function configProblems(
  config: WorkflowConfig,
  options: RunOptions,
  tokenPresent: boolean,
): string[] {
  const problems: string[] = []
  if (!options.execution.allowed && options.execution.reason) {
    problems.push(options.execution.reason)
  }
  const profile = config.profile ?? 'judge-centric'
  const profileOption = options.profiles[profile]
  if (!profileOption.allowed && profileOption.reason) {
    problems.push(profileOption.reason)
  }
  if (config.mode === 'research') {
    if (!options.research.allowed && options.research.reason) {
      problems.push(options.research.reason)
    }
    if (!config.research_authorised) {
      problems.push('Research mode needs explicit authorisation for this run.')
    }
  }
  if (config.provider === 'openai') {
    if (!options.providers.openai.allowed && options.providers.openai.reason) {
      problems.push(options.providers.openai.reason)
    }
    if (!config.consent_remote_generation) {
      problems.push('Remote generation needs its own explicit consent.')
    }
  }
  if (config.consent_remote_embedding && !options.remoteEmbedding.allowed) {
    problems.push(options.remoteEmbedding.reason ?? 'Remote embedding refused.')
  }
  if (
    (config.provider === 'openai' || config.consent_remote_embedding) &&
    !tokenPresent
  ) {
    problems.push(
      'Paid remote execution needs the server execution token (Settings). It is kept in memory only.',
    )
  }
  return problems
}
