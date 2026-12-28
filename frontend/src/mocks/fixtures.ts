/**
 * Demo Mode fixtures, captured from the real FastAPI application with the
 * deterministic mock provider and the local Queensland corpus by
 * backend/scripts/capture_demo_fixtures.py. Nothing here was written by
 * hand. Raw imports keep TypeScript from inferring types for megabytes of
 * JSON; the shapes are the generated API contract types.
 */
import casesRaw from './fixtures/cases.json?raw'
import configRaw from './fixtures/config.json?raw'
import legislationRaw from './fixtures/legislation.json?raw'
import runsRaw from './fixtures/runs.json?raw'
import type {
  Capabilities,
  CaseDetail,
  DocumentPage,
  EvidenceRecord,
  ExecutionDetail,
  InfoResponse,
  LookupRequest,
  ProviderInfo,
  ProvisionPage,
  ReportEnvelope,
  RetrievalStatus,
  RevisionDetail,
  RunDetail,
  SearchRequest,
  SearchResponse,
  SubmissionEntry,
  SystemStatus,
  VersionPage,
  WorkflowEvent,
  WorkflowProfile,
} from '../api/types'

export type CapturedCase = {
  case: CaseDetail
  revisions: RevisionDetail[]
  evidence: Record<string, EvidenceRecord[]>
}

export type CapturedRun = {
  detail: RunDetail
  agents: ExecutionDetail[]
  submissions: SubmissionEntry[]
  events: WorkflowEvent[]
  report: ReportEnvelope | null
  markdown: string | null
  markdown_sha256: string | null
  bundle: unknown
}

export type CapturedConfig = {
  profiles: WorkflowProfile[]
  providers: ProviderInfo[]
  capabilities: Capabilities
  info: InfoResponse
  system_status: SystemStatus
}

export type CapturedLegislation = {
  documents: DocumentPage
  versions: Record<string, VersionPage>
  provisions: Record<string, ProvisionPage>
  retrieval_status: RetrievalStatus
  searches: { request: SearchRequest; response: SearchResponse }[]
  lookups: { request: LookupRequest; response: SearchResponse }[]
}

export const capturedCases = JSON.parse(casesRaw) as CapturedCase[]
export const capturedRuns = JSON.parse(runsRaw) as CapturedRun[]
export const capturedConfig = JSON.parse(configRaw) as CapturedConfig
export const capturedLegislation = JSON.parse(
  legislationRaw,
) as CapturedLegislation
