import type { ApiClient, Download } from './client'
import type {
  CancelResult,
  Capabilities,
  CaseCreate,
  CaseDeletion,
  CaseDetail,
  CasePage,
  CaseUpdate,
  Comparability,
  ConditionCatalogue,
  DatasetDetail,
  DatasetSummary,
  DocumentPage,
  EventPage,
  EvidenceRecord,
  EvidenceRemoval,
  EvidenceUpsert,
  ExecutionDetail,
  ExecutionSummary,
  ExperimentDetail,
  ExperimentPage,
  ExperimentSpec,
  ExperimentView,
  HierarchyPage,
  HierarchyRequest,
  InfoResponse,
  LookupRequest,
  ObservationRecord,
  Overview,
  ProviderInfo,
  ProvisionPage,
  ReportEnvelope,
  ResultsView,
  RetrievalStatus,
  RevisionCreate,
  RevisionDetail,
  RevisionResult,
  RevisionSummary,
  RunCreate,
  RunDetail,
  RunPage,
  RunRerun,
  SearchRequest,
  SearchResponse,
  SubmissionPage,
  SystemStatus,
  VersionPage,
  WorkflowProfile,
} from './types'
import type { components } from './generated/schema'

type Filters<T> = { [K in keyof T]?: T[K] | null | undefined }

export type CaseListParams = Filters<{
  status: 'active' | 'archived'
  classification: CaseDetail['classification']
  q: string
  created_from: string
  created_to: string
  limit: number
  offset: number
}>

export type RunListParams = Filters<{
  case_id: string
  status: RunDetail['status']
  profile: RunDetail['profile']
  mode: RunDetail['mode']
  provider: RunDetail['provider']
  created_from: string
  created_to: string
  limit: number
  offset: number
}>

export type UsageBound = {
  runs: number
  max_input_tokens: number
  max_output_tokens: number
  max_agent_executions: number
  cost: {
    basis: 'offline-no-charge' | 'estimated-from-pricing' | 'unknown'
    amount: number | null
    currency: string | null
    pricing_version: string | null
    note: string
  }
  basis: string
}

/** Dry-run plan (`POST /evaluation/plan`), declared as a plain object. */
export type ExperimentPlan = {
  experiment_id: string
  observations: {
    position: number
    observation_id: string
    condition: string
    repetition: number
  }[]
  spec_sha256: string
  paid: boolean
  cases: string[]
  worst_case: UsageBound
  calibrated: UsageBound | null
  problems: string[]
  warnings: string[]
  corpus_fingerprint: string
  validation: Record<string, unknown>
  [key: string]: unknown
}

/** Inter-rater agreement; human and synthetic are reported separately. */
export type AnnotationAgreement = {
  annotations: { human: number; synthetic: number }
  [key: string]: unknown
}

export type Created<T> = { data: T; created: boolean; replayed: boolean }

const enc = encodeURIComponent

/** Every backend route the frontend uses, with contract types. */
export function createApi(client: ApiClient) {
  return {
    client,

    health: (signal?: AbortSignal) =>
      client.get<{ status: 'ok' }>('/health', { signal, timeoutMs: 5000 }),
    ready: async (signal?: AbortSignal) => {
      try {
        return await client.get<{ status: 'ready' | 'unavailable' }>('/ready', {
          signal,
          timeoutMs: 8000,
        })
      } catch {
        return { status: 'unavailable' as const }
      }
    },
    info: (signal?: AbortSignal) =>
      client.get<InfoResponse>('/info', { signal }),
    systemStatus: (signal?: AbortSignal) =>
      client.get<SystemStatus>('/system/status', { signal, timeoutMs: 10_000 }),
    overview: (signal?: AbortSignal) =>
      client.get<Overview>('/overview', { signal }),
    profiles: (signal?: AbortSignal) =>
      client.get<WorkflowProfile[]>('/config/workflow-profiles', { signal }),
    providers: (signal?: AbortSignal) =>
      client.get<ProviderInfo[]>('/config/providers', { signal }),
    capabilities: (signal?: AbortSignal) =>
      client.get<Capabilities>('/config/capabilities', { signal }),

    /* Cases */
    listCases: (params: CaseListParams = {}, signal?: AbortSignal) =>
      client.get<CasePage>('/cases', { query: params, signal }),
    getCase: (caseId: string, signal?: AbortSignal) =>
      client.get<CaseDetail>(`/cases/${enc(caseId)}`, { signal }),
    createCase: async (body: CaseCreate) =>
      (await client.post<CaseDetail>('/cases', body)).data,
    updateCase: async (caseId: string, body: CaseUpdate) =>
      (
        await client.json<CaseDetail>('PATCH', `/cases/${enc(caseId)}`, {
          body,
        })
      ).data,
    archiveCase: async (caseId: string) =>
      (await client.post<CaseDetail>(`/cases/${enc(caseId)}/archive`)).data,
    restoreCase: async (caseId: string) =>
      (await client.post<CaseDetail>(`/cases/${enc(caseId)}/restore`)).data,
    deleteCase: async (caseId: string, deleteRuns: boolean) =>
      (
        await client.json<CaseDeletion>('DELETE', `/cases/${enc(caseId)}`, {
          query: { delete_runs: deleteRuns },
        })
      ).data,

    /* Revisions and evidence */
    listRevisions: (caseId: string, signal?: AbortSignal) =>
      client.get<RevisionSummary[]>(`/cases/${enc(caseId)}/revisions`, {
        signal,
      }),
    getRevision: (caseId: string, revisionId: string, signal?: AbortSignal) =>
      client.get<RevisionDetail>(
        `/cases/${enc(caseId)}/revisions/${enc(revisionId)}`,
        { signal },
      ),
    createRevision: async (caseId: string, body: RevisionCreate) => {
      const result = await client.post<RevisionResult>(
        `/cases/${enc(caseId)}/revisions`,
        body,
      )
      return result.data
    },
    listEvidence: (caseId: string, revisionId: string, signal?: AbortSignal) =>
      client.get<EvidenceRecord[]>(
        `/cases/${enc(caseId)}/revisions/${enc(revisionId)}/evidence`,
        { signal },
      ),
    getEvidence: (
      caseId: string,
      revisionId: string,
      evidenceId: string,
      signal?: AbortSignal,
    ) =>
      client.get<EvidenceRecord>(
        `/cases/${enc(caseId)}/revisions/${enc(revisionId)}/evidence/${enc(evidenceId)}`,
        { signal },
      ),
    addEvidence: async (caseId: string, body: EvidenceUpsert) =>
      (
        await client.post<RevisionResult>(
          `/cases/${enc(caseId)}/evidence`,
          body,
        )
      ).data,
    replaceEvidence: async (
      caseId: string,
      evidenceId: string,
      body: EvidenceUpsert,
    ) =>
      (
        await client.json<RevisionResult>(
          'PUT',
          `/cases/${enc(caseId)}/evidence/${enc(evidenceId)}`,
          { body },
        )
      ).data,
    removeEvidence: async (
      caseId: string,
      evidenceId: string,
      body: EvidenceRemoval,
    ) =>
      (
        await client.post<RevisionResult>(
          `/cases/${enc(caseId)}/evidence/${enc(evidenceId)}/remove`,
          body,
        )
      ).data,

    /* Runs */
    startRun: async (
      caseId: string,
      body: RunCreate,
      idempotencyKey: string,
    ): Promise<Created<RunDetail>> => {
      const result = await client.post<RunDetail>(
        `/cases/${enc(caseId)}/runs`,
        body,
        { idempotencyKey },
      )
      return {
        data: result.data,
        created: result.status === 202,
        replayed: result.headers.get('Idempotent-Replayed') === 'true',
      }
    },
    rerun: async (
      runId: string,
      body: RunRerun,
      idempotencyKey: string,
    ): Promise<Created<RunDetail>> => {
      const result = await client.post<RunDetail>(
        `/runs/${enc(runId)}/rerun`,
        body,
        { idempotencyKey },
      )
      return {
        data: result.data,
        created: result.status === 202,
        replayed: result.headers.get('Idempotent-Replayed') === 'true',
      }
    },
    listRuns: (params: RunListParams = {}, signal?: AbortSignal) =>
      client.get<RunPage>('/runs', { query: params, signal }),
    getRun: (runId: string, signal?: AbortSignal) =>
      client.get<RunDetail>(`/runs/${enc(runId)}`, { signal }),
    cancelRun: async (runId: string) =>
      (await client.post<CancelResult>(`/runs/${enc(runId)}/cancel`)).data,
    listAgents: (runId: string, signal?: AbortSignal) =>
      client.get<ExecutionSummary[]>(`/runs/${enc(runId)}/agents`, { signal }),
    getAgent: (runId: string, executionId: string, signal?: AbortSignal) =>
      client.get<ExecutionDetail>(
        `/runs/${enc(runId)}/agents/${enc(executionId)}`,
        { signal },
      ),
    listSubmissions: (
      runId: string,
      params: Filters<{
        role: string
        kind: string
        limit: number
        offset: number
      }> = {},
      signal?: AbortSignal,
    ) =>
      client.get<SubmissionPage>(`/runs/${enc(runId)}/submissions`, {
        query: params,
        signal,
      }),
    listEvents: (
      runId: string,
      after: number,
      limit: number,
      signal?: AbortSignal,
    ) =>
      client.get<EventPage>(`/runs/${enc(runId)}/events`, {
        query: { after, limit },
        signal,
      }),
    getReport: (runId: string, signal?: AbortSignal) =>
      client.get<ReportEnvelope>(`/runs/${enc(runId)}/report`, { signal }),
    getReportMarkdown: (runId: string, signal?: AbortSignal) =>
      client.text(`/runs/${enc(runId)}/report.md`, { signal }),
    download: (path: string, fallbackName: string): Promise<Download> =>
      client.download(path, fallbackName),

    /* Legislation and retrieval */
    listDocuments: (signal?: AbortSignal) =>
      client.get<DocumentPage>('/legislation', {
        query: { limit: 100 },
        signal,
      }),
    listVersions: (documentId: string, signal?: AbortSignal) =>
      client.get<VersionPage>(`/legislation/${enc(documentId)}/versions`, {
        query: { limit: 100 },
        signal,
      }),
    listProvisions: (
      documentId: string,
      versionId: string,
      offset: number,
      limit: number,
      signal?: AbortSignal,
    ) =>
      client.get<ProvisionPage>(
        `/legislation/${enc(documentId)}/versions/${enc(versionId)}/provisions`,
        { query: { offset, limit }, signal },
      ),
    search: async (body: SearchRequest, signal?: AbortSignal) =>
      (
        await client.post<SearchResponse>('/retrieval/search', body, {
          signal,
          timeoutMs: 30_000,
        })
      ).data,
    lookup: async (body: LookupRequest, signal?: AbortSignal) =>
      (await client.post<SearchResponse>('/retrieval/lookup', body, { signal }))
        .data,
    hierarchy: async (body: HierarchyRequest, signal?: AbortSignal) =>
      (
        await client.post<HierarchyPage>('/retrieval/hierarchy', body, {
          signal,
        })
      ).data,
    retrievalStatus: (signal?: AbortSignal) =>
      client.get<RetrievalStatus>('/retrieval/status', { signal }),

    /* Scientific evaluation */
    listDatasets: (signal?: AbortSignal) =>
      client.get<DatasetSummary[]>('/evaluation/datasets', { signal }),
    getDataset: (datasetId: string, version: string, signal?: AbortSignal) =>
      client.get<DatasetDetail>(
        `/evaluation/datasets/${enc(datasetId)}/${enc(version)}`,
        { signal },
      ),
    evaluationConditions: (signal?: AbortSignal) =>
      client.get<ConditionCatalogue>('/evaluation/conditions', { signal }),
    planExperiment: async (spec: ExperimentSpec, signal?: AbortSignal) =>
      (
        await client.post<ExperimentPlan>('/evaluation/plan', spec, {
          signal,
          timeoutMs: 60_000,
        })
      ).data,
    createExperiment: async (spec: ExperimentSpec) =>
      (
        await client.post<ExperimentDetail>('/evaluation/experiments', spec, {
          timeoutMs: 60_000,
        })
      ).data,
    listExperiments: (
      params: { limit?: number; offset?: number } = {},
      signal?: AbortSignal,
    ) =>
      client.get<ExperimentPage>('/evaluation/experiments', {
        query: params,
        signal,
      }),
    getExperiment: (experimentId: string, signal?: AbortSignal) =>
      client.get<ExperimentView>(
        `/evaluation/experiments/${enc(experimentId)}`,
        {
          signal,
        },
      ),
    listObservations: (experimentId: string, signal?: AbortSignal) =>
      client.get<ObservationRecord[]>(
        `/evaluation/experiments/${enc(experimentId)}/observations`,
        { signal },
      ),
    startExperiment: async (
      experimentId: string,
      confirmPaidSpecSha256: string | null = null,
    ) =>
      (
        await client.post<ExperimentDetail>(
          `/evaluation/experiments/${enc(experimentId)}/start`,
          { confirm_paid_spec_sha256: confirmPaidSpecSha256 },
        )
      ).data,
    cancelExperiment: async (experimentId: string) =>
      (
        await client.post<ExperimentDetail>(
          `/evaluation/experiments/${enc(experimentId)}/cancel`,
          {},
        )
      ).data,
    excludeObservation: async (
      experimentId: string,
      observationId: string,
      body: { reason: string; decided_by: string },
    ) =>
      (
        await client.post<ObservationRecord>(
          `/evaluation/experiments/${enc(experimentId)}/observations/${enc(observationId)}/exclusion`,
          body,
        )
      ).data,
    scoreExperiment: async (experimentId: string) =>
      (
        await client.post<ResultsView>(
          `/evaluation/experiments/${enc(experimentId)}/score`,
          {},
          { timeoutMs: 120_000 },
        )
      ).data,
    experimentResults: (experimentId: string, signal?: AbortSignal) =>
      client.get<ResultsView>(
        `/evaluation/experiments/${enc(experimentId)}/results`,
        { signal, timeoutMs: 60_000 },
      ),
    exportExperiment: (experimentId: string) =>
      client.download(
        `/evaluation/experiments/${enc(experimentId)}/export`,
        `judge-experiment-${experimentId}.zip`,
      ),
    annotationAgreement: (experimentId: string, signal?: AbortSignal) =>
      client.get<AnnotationAgreement>(
        `/evaluation/experiments/${enc(experimentId)}/annotations/agreement`,
        { signal },
      ),
    comparability: async (
      body: { run_ids: string[]; intended: string[] },
      signal?: AbortSignal,
    ) =>
      (
        await client.post<Comparability>('/evaluation/comparability', body, {
          signal,
        })
      ).data,
  }
}

export type JudgeApi = ReturnType<typeof createApi>
export type ValidationErrorBody = components['schemas']['HTTPValidationError']
